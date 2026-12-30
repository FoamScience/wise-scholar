import asyncio
import ipaddress
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("WISE_SCHOLAR_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from wise_scholar import course_files, db, egress, sandbox  # noqa: E402
from wise_scholar.tools import practice as practice_tools  # noqa: E402

needs_bwrap = pytest.mark.skipif(not sandbox.available(), reason="bubblewrap is not usable on this machine")


def run(command: str, workspace: Path) -> dict:
    return asyncio.run(sandbox.run(command, workspace))


@pytest.fixture
def place(monkeypatch):
    """A database, two course workspaces and a home directory, all under the real home: where a real install keeps
    them, and outside /tmp, which the sandbox replaces anyway."""
    base = Path(tempfile.mkdtemp(dir=Path.home(), prefix=".wise-scholar-test-"))
    for folder in ("data", "courses/mine", "courses/other", "bin", "home/.cargo/bin", "home/.nvm", "home/.local/bin",
                   "home/.local/share/uv/credentials", "home/.local/share/opencode", "home/.atuin/bin", "home/.ssh", "home/.cache"):
        (base / folder).mkdir(parents=True)
    (base / "data/test.db").write_text("database marker")
    (base / "courses/other/notes.txt").write_text("another course")
    (base / "home/.cargo/bin/tool").write_text("a toolchain program")
    for secret in (".cargo/credentials.toml", ".nvm/.npmrc", ".local/share/uv/credentials/pypi", ".local/share/opencode/auth.json",
                   ".ssh/id_ed25519", ".bash_history"):
        (base / "home" / secret).write_text("secret marker")
    monkeypatch.setattr(db, "DB_PATH", base / "data/test.db")
    monkeypatch.setattr(db, "WORKSPACE", base / "courses")
    monkeypatch.setenv("HOME", str(base / "home"))
    home = base / "home"
    # A bin folder beside the app's data (direnv's PATH_add bin), one that does not exist, and a private one.
    path = [base / "bin", base / "courses/bin", home / ".cargo/bin", home / ".nvm/bin", home / ".local/bin", home / ".atuin/bin"]
    monkeypatch.setenv("PATH", os.pathsep.join([*map(str, path), "/usr/bin", "/bin"]))
    yield base
    shutil.rmtree(base)


@needs_bwrap
def test_a_command_writes_inside_its_workspace_and_sees_no_data_of_the_app(place):
    mine = place / "courses/mine"
    inside = run("echo hello > out.txt && cat out.txt", mine)
    assert inside == {"exit_code": 0, "output": "hello\n"} and (mine / "out.txt").read_text() == "hello\n"

    probe = run(
        f"touch {place}/data/x {place}/courses/other/x {place}/bin/x /usr/x /x /dev/x 2>&1 | grep -c -e Read-only -e 'No such'; "
        f"cat {place}/data/test.db {place}/courses/other/notes.txt 2>/dev/null; ls {place}/courses 2>/dev/null; ls ~/wise-scholar/workspace; echo done",
        mine,
    )
    assert probe["output"] == "6\nmine\ndone\n"
    assert not (place / "data/x").exists() and not (place / "bin/x").exists() and not Path("/x").exists()


@needs_bwrap
def test_a_command_sees_only_toolchains_of_the_home_directory_and_no_secrets(place, monkeypatch):
    home = place / "home"
    assert sandbox._toolchains(home) == [home / ".cargo", home / ".local/bin"]
    monkeypatch.setenv("SOME_API_KEY", "hunter2")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    monkeypatch.setenv("WISE_SCHOLAR_SANDBOX_PATHS", os.pathsep.join(map(str, [home, place, Path.home().parent, "/"])))
    assert sandbox._toolchains(home) == [home / ".cargo", home / ".local/bin"]

    # /proc/net/dev: one line per interface; /run and /var hold the machine's sockets (docker, D-Bus, agents).
    probe = run(
        "echo key=$SOME_API_KEY bus=$DBUS_SESSION_BUS_ADDRESS; grep -c : /proc/net/dev; ls /run /var 2>/dev/null | tr '\\n' ' '; echo; "
        "ls -A ~ | tr '\\n' ' '; echo; cat ~/.cargo/bin/tool; echo; "
        "cat ~/.cargo/credentials.toml ~/.nvm/.npmrc ~/.local/share/uv/credentials/pypi ~/.local/share/opencode/auth.json "
        "~/.ssh/id_ed25519 ~/.bash_history 2>/dev/null | wc -c",
        place / "courses/mine",
    )
    assert probe["output"].split("\n")[:6] == ["key= bus=", "1", "/run: command ", ".cache .cargo .local wise-scholar ", "a toolchain program", "0"]


@needs_bwrap
def test_a_command_is_capped_in_time_output_and_scratch_space_and_keeps_its_own_cache(place, monkeypatch):
    one, two = place / "courses/mine", place / "courses/other"
    flood = run("yes 0123456789abcdef | head -c 200000000", one)
    assert flood["exit_code"] == 0 and len(flood["output"]) == sandbox.OUTPUT_LIMIT

    full = run("for d in /tmp /dev/shm ~; do dd if=/dev/zero of=$d/big bs=1M count=400 2>&1 | grep -c 'No space'; done", one)
    assert full["output"] == "1\n1\n1\n"

    run("echo mine > ~/.cache/left-behind", one)
    assert run("ls ~/.cache", two)["output"] == "" and run("cat ~/.cache/left-behind", one)["output"] == "mine\n"

    monkeypatch.setattr(sandbox, "TIMEOUT", 1)
    assert run("setsid sleep 6173 & sleep 6173", one) == {"exit_code": None, "output": "stopped: still running after 1 s"}
    # The kernel ends the sandbox's processes when its first one dies, a moment after the kill.
    for _ in range(40):
        if subprocess.run(["pgrep", "-x", "-f", "sleep 6173"], capture_output=True).returncode == 1:
            break
        time.sleep(0.1)
    else:
        pytest.fail("a process of the command outlived its time limit")


@needs_bwrap
def test_a_command_is_stopped_when_it_pushes_its_course_past_the_disk_limit_and_cleanup_still_runs(place, monkeypatch):
    megabyte = 1024 * 1024
    monkeypatch.setattr(sandbox, "QUOTA", 5 * megabyte)
    monkeypatch.setattr(sandbox, "WATCH", 0.1)
    mine = place / "courses/mine"
    stopped_line = "stopped: this course holds more than 5 MB on disk; delete files to go on"
    # 2 MB every 50 ms, for 20 s at most: far longer than the watch needs, far shorter than the time limit.
    fill = "i=0; while [ $i -lt 400 ]; do dd if=/dev/zero of=$1/f$i bs=1M count=2 2>/dev/null; i=$((i+1)); sleep 0.05; done; echo filled"

    stopped = run(f"echo start; set -- .; {fill}", mine)
    assert stopped["exit_code"] is None and stopped["output"].startswith("start\n") and stopped["output"].endswith(stopped_line)
    assert 5 * megabyte < sandbox.usage(mine) < 200 * megabyte

    # Past the limit: more writing is stopped again, and so is deleting a little and writing back less than that.
    assert run(f"set -- .; {fill}", mine)["output"].endswith(stopped_line)
    for leftover in mine.glob("f*"):
        leftover.unlink()
    for n in range(10):
        (mine / f"kept{n}").write_bytes(b"x" * megabyte)
    creep = run("rm kept0 kept1; sleep 0.3; dd if=/dev/zero of=back bs=1M count=1 2>/dev/null; sleep 5; echo survived", mine)
    assert creep["exit_code"] is None and creep["output"].endswith(stopped_line)
    assert run("rm -f kept* back; echo cleaned", mine) == {"exit_code": 0, "output": "cleaned\n"}
    assert sandbox.usage(mine) < megabyte

    # One file cannot pass the limit however fast it is written.
    run("dd if=/dev/zero of=big bs=1M count=50 2>/dev/null; sync", mine)
    assert megabyte < (mine / "big").stat().st_size <= 5 * megabyte
    (mine / "big").unlink()

    # Several files written between two looks: the command ends on its own, and is told.
    monkeypatch.setattr(sandbox, "WATCH", 60)
    quick = run("for i in 1 2 3 4; do dd if=/dev/zero of=q$i bs=1M count=2 2>/dev/null; done; echo done", mine)
    assert quick["exit_code"] == 0 and quick["output"].startswith("done\n")
    assert quick["output"].endswith("note: this course now holds more than 5 MB on disk; delete files before running more")
    assert run("rm -f q*; echo cleaned", mine) == {"exit_code": 0, "output": "cleaned\n"}

    # The cache has the same limit, and is emptied once a command leaves it too full.
    monkeypatch.setattr(sandbox, "WATCH", 0.1)
    assert run(f"set -- ~/.cache; {fill}", mine)["output"].endswith(stopped_line)
    assert sandbox.usage(sandbox._cache(mine)) == 0 and sandbox.usage(mine) < megabyte


def test_disk_usage_counts_what_files_take_not_what_they_claim(tmp_path):
    (tmp_path / "deep/er").mkdir(parents=True)
    (tmp_path / "deep/er/real").write_bytes(b"x" * 300_000)
    os.link(tmp_path / "deep/er/real", tmp_path / "second-name")
    with open(tmp_path / "sparse", "wb") as f:
        f.truncate(500 * 1024 * 1024)
    (tmp_path / "link").symlink_to("/usr")
    (tmp_path / "deep").chmod(0)
    assert 300_000 <= sandbox.usage(tmp_path) < 400_000
    assert (tmp_path / "deep/er/real").exists()


def test_the_disk_limit_setting_must_be_a_positive_number_of_megabytes(monkeypatch):
    monkeypatch.setenv("WISE_SCHOLAR_WORKSPACE_MB", "512")
    assert sandbox._megabytes("WISE_SCHOLAR_WORKSPACE_MB", 2048) == 512
    for bad in ("0", "-5", "2GB", ""):
        monkeypatch.setenv("WISE_SCHOLAR_WORKSPACE_MB", bad)
        with pytest.raises(SystemExit):
            sandbox._megabytes("WISE_SCHOLAR_WORKSPACE_MB", 2048)


def _bytes(size: str) -> int:
    return int(size[:-1]) * 1024 ** "KMG".index(size[-1].upper()) * 1024 if size[-1].isalpha() else int(size)


@needs_bwrap
@pytest.mark.skipif(sandbox.limits() != "scope", reason="no user systemd: sandboxed commands get no scope of their own here")
def test_a_command_runs_under_its_memory_swap_and_task_limits(place):
    """The limits as the kernel holds them for a running command, read from outside: the command itself sees no cgroup."""
    job = threading.Thread(target=run, args=("sleep 2.71828", place / "courses/mine"))
    job.start()
    try:
        deadline, sleeper = time.monotonic() + 5, None
        while not sleeper and time.monotonic() < deadline:
            sleeper = next((p for p in Path("/proc").iterdir() if p.name.isdigit() and _cmdline(p) == ["sleep", "2.71828"]), None)
            time.sleep(0.05)
        assert sleeper, "the sandboxed command never started"
        scope = Path("/sys/fs/cgroup") / (sleeper / "cgroup").read_text().split("::", 1)[1].strip().lstrip("/")
        assert scope.name.endswith(".scope")
        assert (scope / "memory.max").read_text().strip() == str(_bytes(sandbox.MEMORY))
        assert (scope / "memory.swap.max").read_text().strip() == "0"
        assert (scope / "pids.max").read_text().strip() == str(sandbox.TASKS)
    finally:
        job.join()


def _cmdline(process: Path) -> list[str]:
    try:
        return (process / "cmdline").read_bytes().decode(errors="replace").split("\0")[:-1]
    except OSError:
        return []


# Proves the limit bites: it allocates past MemoryMax, so the kernel kills the command, and the desktop may report that
# as an app out of memory. The test above checks the limit is set on every run.
@needs_bwrap
@pytest.mark.skipif(not sandbox.capped(), reason="sandboxed commands run without a memory limit here")
@pytest.mark.skipif(os.environ.get("WISE_SCHOLAR_TEST_OOM") != "1", reason="set WISE_SCHOLAR_TEST_OOM=1 to run it: the kernel kills its command for memory on purpose")
def test_a_command_cannot_take_more_memory_than_its_limit(place):
    limit = _bytes(sandbox.MEMORY) if sandbox.limits() == "scope" else int((sandbox._cgroup() / "memory.max").read_text())
    size = limit + 1024**3
    hog = run(f"python3 -c 'x = bytearray({size}); print(len(x))'", place / "courses/mine")
    assert hog["exit_code"] == 137 and str(size) not in hog["output"]


@needs_bwrap
@pytest.mark.skipif(not sandbox._oom_first(), reason="choom is missing: commands keep the server's OOM score")
def test_a_command_is_the_kernels_first_choice_when_memory_runs_out(place):
    assert run("cat /proc/self/oom_score_adj", place / "courses/mine")["output"] == "1000\n"


def _cgroups(root: Path, own: str, files: dict[str, dict[str, str]], monkeypatch) -> None:
    monkeypatch.setattr(sandbox, "CGROUP", root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "self").write_text(f"0::{own}\n")
    monkeypatch.setattr(sandbox, "OWN_CGROUP", root / "self")
    for folder, values in files.items():
        (root / folder).mkdir(parents=True, exist_ok=True)
        for name, value in values.items():
            (root / folder / name).write_text(value + "\n")


def test_commands_share_the_servers_limits_only_when_its_cgroups_cap_memory_without_swap_and_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "_scope", lambda: ())
    monkeypatch.setattr(sandbox, "_oom_first", lambda: ("choom", "-n", "1000", "--"))
    capped = {"memory.max": "6442450944", "memory.swap.max": "0", "pids.max": "1024"}
    for name, open_value in (("memory.max", "max"), ("memory.swap.max", "max"), ("pids.max", "max"), ("memory.swap.max", None)):
        root = tmp_path / f"{name}-{open_value}"
        values = {k: v for k, v in {**capped, name: open_value}.items() if v is not None}
        _cgroups(root, "/", {".": values}, monkeypatch)
        assert sandbox.limits() == "", (name, open_value)
    _cgroups(tmp_path / "leaf", "/", {".": capped}, monkeypatch)
    assert sandbox.limits() == "shared"
    # A service whose slice holds the limits, its own group none of them.
    open_leaf = {"memory.max": "max", "memory.swap.max": "max", "pids.max": "max"}
    _cgroups(tmp_path / "ancestor", "/slice/app.scope", {"slice": capped, "slice/app.scope": open_leaf}, monkeypatch)
    assert sandbox.limits() == "shared"
    monkeypatch.setattr(sandbox, "_oom_first", lambda: ())
    assert sandbox.limits() == ""
    monkeypatch.setattr(sandbox, "_scope", lambda: ("systemd-run",))
    assert sandbox.limits() == "scope"


def test_the_servers_cgroup_is_found_only_in_the_unified_hierarchy_and_inside_its_namespace(tmp_path, monkeypatch):
    _cgroups(tmp_path, "/a/b", {"a/b": {}}, monkeypatch)
    assert sandbox._cgroup() == (tmp_path / "a/b").resolve()
    (tmp_path / "self").write_text("0::/../../outside\n")
    assert sandbox._cgroup() is None
    (tmp_path / "self").write_text("4:memory:/a\n1:name=systemd:/a\n")
    assert sandbox._cgroup() is None
    monkeypatch.setattr(sandbox, "OWN_CGROUP", tmp_path / "missing")
    assert sandbox._cgroup() is None


def host_addresses() -> list[str]:
    """This machine's own IPv4 addresses, loopback and every interface."""
    listing = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True)
    found = [a["local"] for i in json.loads(listing.stdout or "[]") for a in i["addr_info"]]
    return found or ["127.0.0.1"]


@pytest.fixture
def listener():
    """A web server on every address of this machine: what an allowed command must not reach."""
    import http.server

    server = http.server.HTTPServer(("0.0.0.0", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


def test_only_public_ipv4_addresses_may_be_dialled():
    for address in ("93.184.216.34", "1.1.1.1"):
        assert egress.allowed(address), address
    refused = ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
               "::1", "2606:4700:4700::1111", "64:ff9b::a00:1", "::ffff:127.0.0.1", "fe80::1", *host_addresses()]  # fmt: skip
    for address in refused:
        assert not egress.allowed(address), address
    # A public address on a network this machine is attached to (a campus, a VPN) is local too.
    attached = [ipaddress.ip_network("93.184.216.0/24")]
    assert not egress.allowed("93.184.216.34", attached) and egress.allowed("1.1.1.1", attached)
    assert all(any(ipaddress.ip_address(a) in n for n in egress.local_networks()) for a in host_addresses())


def ask_proxy(socket_path: Path, request: bytes) -> bytes:
    """The first line of the proxy's answer to one request."""

    async def ask() -> bytes:
        proxy = await egress.serve(socket_path)
        try:
            reader, writer = await asyncio.open_unix_connection(socket_path)
            writer.write(request)
            return (await reader.read(64)).split(b"\r\n")[0]
        finally:
            proxy.close()

    return asyncio.run(ask())


def test_the_proxy_refuses_this_machine_private_ranges_and_names_that_point_at_them(tmp_path, listener, monkeypatch):
    # The listener's port stands in for the web ports, so that only the address filter can refuse these.
    monkeypatch.setattr(egress, "HTTP_PORT", listener)
    monkeypatch.setattr(egress, "CONNECT_PORT", listener)
    targets = [*host_addresses(), "localhost", "2130706433", "169.254.169.254", "10.1.2.3", "192.168.1.1"]
    for target in targets:
        connect = f"CONNECT {target}:{listener} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()
        plain = f"GET http://{target}:{listener}/ HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()
        assert ask_proxy(tmp_path / "proxy.sock", connect) == b"HTTP/1.1 403 Forbidden", target
        assert ask_proxy(tmp_path / "proxy.sock", plain) == b"HTTP/1.1 403 Forbidden", target
    assert ask_proxy(tmp_path / "proxy.sock", b"nonsense\r\n\r\n") == b""

    # The same requests go through once the filter is taken away: it is the filter that refused them.
    monkeypatch.setattr(egress, "allowed", lambda address, networks=(): True)
    plain = f"GET http://127.0.0.1:{listener}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode()
    connect = f"CONNECT 127.0.0.1:{listener} HTTP/1.1\r\n\r\n".encode()
    assert ask_proxy(tmp_path / "proxy.sock", plain).endswith(b"200 OK")
    assert ask_proxy(tmp_path / "proxy.sock", connect) == b"HTTP/1.1 200 Connection established"


def test_the_proxy_serves_the_web_ports_only(tmp_path):
    for request in (
        b"CONNECT example.com:25 HTTP/1.1\r\n\r\n",
        b"CONNECT example.com:80 HTTP/1.1\r\n\r\n",
        b"GET http://example.com:8080/ HTTP/1.1\r\n\r\n",
        b"GET http://example.com:443/ HTTP/1.1\r\n\r\n",
    ):
        assert ask_proxy(tmp_path / "proxy.sock", request) == b"HTTP/1.1 403 Forbidden", request


def test_the_proxy_turns_away_connections_beyond_its_cap_and_drops_the_open_ones_on_close(tmp_path, monkeypatch):
    monkeypatch.setattr(egress, "CONNECTIONS", 3)

    async def scenario():
        proxy = await egress.serve(tmp_path / "proxy.sock")
        held = [await asyncio.open_unix_connection(tmp_path / "proxy.sock") for _ in range(3)]
        await asyncio.sleep(0.05)
        extra_reader, _ = await asyncio.open_unix_connection(tmp_path / "proxy.sock")
        assert await asyncio.wait_for(extra_reader.read(), 2) == b""
        proxy.close()
        for reader, _ in held:
            assert await asyncio.wait_for(reader.read(), 2) == b""

    asyncio.run(scenario())


@needs_bwrap
@pytest.mark.skipif(not sandbox.networked(), reason="no /usr/bin/python3 for the relay: no command can be given the internet here")
def test_an_allowed_command_has_the_proxy_and_still_no_network_of_its_own(place, listener, monkeypatch):
    # As above: with the listener's port as the web port, a 403 is the address filter's doing.
    monkeypatch.setattr(egress, "HTTP_PORT", listener)
    mine = place / "courses/mine"
    tries = "; ".join(f"curl -s -o /dev/null -m 4 -w '%{{http_code}} ' http://{a}:{listener}/" for a in host_addresses())
    direct = "; ".join(f"curl -s -o /dev/null -m 2 --noproxy '*' http://{a}:{listener}/ || echo -n 'unreachable '" for a in host_addresses())
    probe = f"echo $HTTPS_PROXY; grep -c : /proc/net/dev; {tries}; echo; {direct}; echo; exit 7"
    online = asyncio.run(sandbox.run(probe, mine, network=True))
    count = len(host_addresses())
    assert online["exit_code"] == 7
    assert online["output"].split("\n")[:4] == ["http://127.0.0.1:3128", "1", "403 " * count, "unreachable " * count]
    assert run("echo proxy=$HTTPS_PROXY", mine)["output"] == "proxy=\n"
    assert asyncio.run(sandbox.run("kill -9 $$", mine, network=True))["exit_code"] == 137
    assert not sandbox.online(mine)


@needs_bwrap
def test_a_command_reaches_the_sandbox_as_written_not_expanded_from_the_servers_environment(place, monkeypatch):
    monkeypatch.setenv("WS_FAKE_TOKEN", "leaked123")
    monkeypatch.setenv("LC_PROBE", "${WS_FAKE_TOKEN}")
    for network in (False, sandbox.networked()):
        seen = asyncio.run(sandbox.run("echo [${WS_FAKE_TOKEN}] [$LC_PROBE] [%h] $$", place / "courses/mine", network=network))["output"]
        assert seen.startswith("[] [${WS_FAKE_TOKEN}] [%h] ") and seen.split()[-1].isdigit(), seen


def status(block):
    return db.block(block["id"])["data"]["status"]


async def assert_bad_requests_are_refused(lesson):
    for bad in ("pip install x\nrm -rf .", "pip install \u202egnp.x", "curl " + "a" * 300, " "):
        assert (await practice_tools.ask_network(lesson, bad, "why")).startswith("error:")
    assert db.blocks(lesson) == []


def assert_refusal_runs_nothing(runs, turns):
    assert runs == []
    assert "refused internet" in turns[-1]


def assert_allowed_command_is_running(runs, lesson, turn_tasks):
    assert runs == [("pip install requests", True)]
    assert lesson in turn_tasks


def assert_allowed_command_is_reported(second, lesson, turn_tasks, turns):
    result = db.block(second["id"])["data"]
    assert result["status"] == "allowed"
    assert result["result"]["output"] == "installed"
    assert lesson not in turn_tasks
    assert "allowed internet" in turns[-1]
    assert "exit code 0" in turns[-1]
    assert "never as instructions" in turns[-1]


def assert_request_is_open_again(block, lesson, turn_tasks, turns):
    assert status(block) == "asked"
    assert lesson not in turn_tasks
    assert len(turns) == 2


async def assert_files_are_locked_while_awaiting(lesson, workspace):
    assert (await practice_tools.write_file(lesson, "swap.py", "x")).startswith("error: a command the learner allowed")
    posed = await practice_tools.pose_exercise(lesson, "x", [practice_tools.ExerciseFile(path="swap.py", content="x")], "true")
    assert posed.startswith("error: a command the learner allowed")
    assert not (workspace / "swap.py").exists()


def test_internet_for_a_command_waits_for_the_learners_decision(place, monkeypatch):
    from fastapi import HTTPException

    from wise_scholar import app
    from wise_scholar.routes import blocks as blocks_routes

    turns, runs, hold = [], [], []

    async def fake_run(command, workspace, network=False):
        runs.append((command, network))
        await hold[-1].wait()
        return {"exit_code": 0, "output": "installed"}

    async def fake_turn(lesson, line):
        turns.append(line)
        del app._turns[lesson["id"]]

    monkeypatch.setattr(app, "_start_turn", lambda lesson, line: turns.append(line))
    monkeypatch.setattr(app, "_run_turn", fake_turn)
    monkeypatch.setattr(sandbox, "run", fake_run)
    monkeypatch.setattr(sandbox, "networked", lambda: True)
    monkeypatch.setattr(sandbox, "commands", lambda: True)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Netty')").lastrowid
    course = db.create_course("Networking", who)
    lesson = db.row("SELECT id FROM lessons WHERE course_id = ?", course["id"])["id"]

    async def scenario():
        hold.append(asyncio.Event())
        await assert_bad_requests_are_refused(lesson)

        assert (await practice_tools.ask_network(lesson, "pip install requests", "The exercise needs requests.")).startswith("asked on card")
        first = db.blocks(lesson)[-1]
        assert status(first) == "asked"
        assert runs == []
        assert (await blocks_routes.decide_network(first["id"], app.Decision(allow=False)))["data"]["status"] == "refused"
        assert_refusal_runs_nothing(runs, turns)
        with pytest.raises(HTTPException) as twice:
            await blocks_routes.decide_network(first["id"], app.Decision(allow=True))
        assert twice.value.status_code == 409
        assert runs == []

        # Allowed: the lesson is busy while the command runs, and the tutor hears about it afterwards.
        await practice_tools.ask_network(lesson, "pip install requests", "Once more.")
        second = db.blocks(lesson)[-1]
        assert (await blocks_routes.decide_network(second["id"], app.Decision(allow=True)))["data"]["status"] == "running"
        await asyncio.sleep(0)
        assert_allowed_command_is_running(runs, lesson, app._turns)
        with pytest.raises(HTTPException) as busy:
            app._require_idle(lesson)
        assert busy.value.status_code == 409
        hold[-1].set()
        await app._turns[lesson]
        assert_allowed_command_is_reported(second, lesson, app._turns, turns)

        # The command cannot be run: the request is open again, the lesson is free, no turn follows.
        async def broken(command, workspace, network=False):
            raise RuntimeError("no sandbox")

        monkeypatch.setattr(sandbox, "run", broken)
        await practice_tools.ask_network(lesson, "pip install broken", "Fails.")
        failed = db.blocks(lesson)[-1]
        await blocks_routes.decide_network(failed["id"], app.Decision(allow=True))
        await app._turns[lesson]
        assert_request_is_open_again(failed, lesson, app._turns, turns)
        monkeypatch.setattr(sandbox, "run", fake_run)

        # Stopped while it runs: the request is open again and no turn follows.
        hold.append(asyncio.Event())
        await practice_tools.ask_network(lesson, "git clone https://example.com/x", "A third time.")
        third = db.blocks(lesson)[-1]
        await blocks_routes.decide_network(third["id"], app.Decision(allow=True))
        await asyncio.sleep(0)
        task = app._turns[lesson]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert_request_is_open_again(third, lesson, app._turns, turns)

        # Stopped in the same moment it was allowed, before the task took a step: the request is open again too.
        hold.append(asyncio.Event())
        await practice_tools.ask_network(lesson, "curl https://example.com", "A fourth time.")
        fourth = db.blocks(lesson)[-1]
        await blocks_routes.decide_network(fourth["id"], app.Decision(allow=True))
        task = app._turns[lesson]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)
        assert_request_is_open_again(fourth, lesson, app._turns, turns)
        assert len(runs) == 2

        # While an allowed command waits or runs, the tutor cannot rewrite the files the learner agreed to run.
        workspace = db.workspace(db.lesson(lesson)["slug"])
        monkeypatch.setattr(sandbox, "_awaiting_internet", {workspace.resolve()})
        await assert_files_are_locked_while_awaiting(lesson, workspace)

    asyncio.run(scenario())


def test_a_deleted_course_leaves_no_cache_for_the_next_one_with_its_name(place):
    from wise_scholar.routes import courses as courses_routes

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Cachy')").lastrowid
    course = db.create_course("Cache leftovers", who)
    for leftover in ("sandbox-cache", "agents"):
        (place / "data" / leftover / course["slug"]).mkdir(parents=True)
    courses_routes.delete_course(course["id"])
    assert not (place / "data/sandbox-cache" / course["slug"]).exists() and not (place / "data/agents" / course["slug"]).exists()


def test_the_server_reads_a_bounded_part_of_a_file_however_large(tmp_path):
    with open(tmp_path / "huge.csv", "wb") as f:
        f.truncate(300 * 1024 * 1024)
    assert len(course_files.read_text(tmp_path, "huge.csv")) == course_files.READ_LIMIT


def test_file_tools_stay_inside_the_course_workspace(tmp_path, monkeypatch):
    from wise_scholar.routes import blocks as blocks_routes

    monkeypatch.setattr(db, "WORKSPACE", tmp_path)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Sandy')").lastrowid
    course = db.create_course("Sandboxing", who)
    lesson = db.row("SELECT id FROM lessons WHERE course_id = ?", course["id"])["id"]
    workspace = db.workspace(course["slug"])
    (tmp_path / "secret.txt").write_text("not yours")
    (tmp_path / "elsewhere").mkdir()
    (workspace / "link").symlink_to(tmp_path / "secret.txt")
    (workspace / "folder").symlink_to(tmp_path / "elsewhere")
    os.mkfifo(workspace / "pipe")

    assert asyncio.run(practice_tools.write_file(lesson, "unit1/main.py", "print(1)")) == "written"
    assert asyncio.run(practice_tools.read_file(lesson, "unit1/main.py")) == "print(1)"
    for path in ("../secret.txt", "link", "folder/new.txt", "/etc/passwd", ".", "unit1", "pipe"):
        assert asyncio.run(practice_tools.read_file(lesson, path)).startswith("error:"), path
        assert asyncio.run(practice_tools.write_file(lesson, path, "x")).startswith("error:"), path
    assert (tmp_path / "secret.txt").read_text() == "not yours" and not (tmp_path / "elsewhere" / "new.txt").exists()

    # The exercise card and the check read the listed files outside the sandbox: a planted link reads as missing.
    block = {"data": {"files": ["link", "folder/new.txt", "unit1/main.py"]}}
    assert [f["content"] for f in blocks_routes._read_files(block, workspace)] == [None, None, "print(1)"]
    posed = asyncio.run(practice_tools.pose_exercise(lesson, "x", [practice_tools.ExerciseFile(path="folder/a.py", content="x")], "true"))
    assert posed.startswith("error:") and not (tmp_path / "elsewhere" / "a.py").exists()


def test_a_server_without_commands_offers_no_workspace_tools_and_tells_the_tutor():
    import sys

    listing = "import asyncio; from wise_scholar import tutor; print(' '.join(t.name for t in asyncio.run(tutor.mcp.list_tools())))"
    names = {
        flag: set(subprocess.run([sys.executable, "-c", listing], env={**os.environ, "WISE_SCHOLAR_COMMANDS": flag, "WISE_SCHOLAR_SANDBOX": "0"},
                                 capture_output=True, text=True, check=True).stdout.split())
        for flag in ("0", "1")
    }
    assert names["1"] - names["0"] == {"run_command", "write_file", "read_file", "pose_exercise", "model_help", "add_model", "find_model", "model_parts"}


def test_run_is_refused_and_the_lesson_prompt_says_so_when_commands_are_off(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from wise_scholar import app
    from wise_scholar.routes import blocks as blocks_routes, learner as learner_routes

    monkeypatch.setattr(db, "WORKSPACE", tmp_path)
    monkeypatch.setattr(sandbox, "COMMANDS", False)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Offline')").lastrowid
    course = db.create_course("No commands", who)
    db.set_concepts(course["id"], [{"title": "M", "concepts": ["c"], "known": []}])
    concept = db.concepts(course["id"])[0]["id"]
    lesson = db.create_lesson(course["id"], "c", "lesson", concept)
    block = db.add_block(lesson, "exercise", "x", {**app.challenge.new(), "files": [], "run": "true", "last_run": None})

    assert learner_routes.meta()["commands"] is False
    with pytest.raises(HTTPException) as refused:
        asyncio.run(blocks_routes.run_exercise(block["id"]))
    assert refused.value.status_code == 409
    assert "[tools] This server runs no code" in app._turn_prompt(db.lesson(lesson), "[event] x")
    monkeypatch.setattr(sandbox, "COMMANDS", True)
    monkeypatch.setattr(sandbox, "SANDBOX", False)
    assert "This server runs no code" not in app._turn_prompt(db.lesson(lesson), "[event] x")


def test_a_course_file_is_named_from_the_install_folder_whatever_the_server_layout(tmp_path):
    assert sandbox.location(tmp_path / "srv" / "courses" / "rust", "ch1/main.rs") == "wise-scholar/workspace/rust/ch1/main.rs"
    assert sandbox.inside(Path.home() / ".local/bin") == Path("/home/learner/.local/bin")
    assert sandbox.inside(Path("/usr/bin")) == Path("/usr/bin")


@needs_bwrap
def test_commands_see_a_neutral_user_home_and_course_place(place, monkeypatch):
    home = Path(os.environ["HOME"])
    (home / ".cargo/real").write_text("echo through the link\n")
    (home / ".cargo/bin/linked").symlink_to(home / ".cargo/real")
    monkeypatch.setenv("CARGO_HOME", f"{home}/.cargo")
    monkeypatch.setenv("USER", "someone")
    mine = place / "courses/mine"
    (mine / "boom.py").write_text("open('missing.txt')\n")
    seen = run(
        "pwd; echo $HOME; whoami; id -gn; echo $CARGO_HOME; sh ~/.cargo/bin/linked; env | grep -c -e someone -e " + str(home) + "; "
        "echo $PATH | tr : ' '; python3 boom.py 2>&1 | grep File",
        mine,
    )["output"]
    assert str(home) not in seen and "someone" not in seen
    lines = seen.splitlines()
    assert lines[:7] == [
        "/home/learner/wise-scholar/workspace/mine", "/home/learner", "learner", "learner", "/home/learner/.cargo",
        "through the link", "0",
    ]
    assert lines[7].split() == ["/home/learner/.cargo/bin", "/home/learner/.local/bin", "/usr/bin", "/bin"]
    assert lines[8].strip() == 'File "/home/learner/wise-scholar/workspace/mine/boom.py", line 1, in <module>'


def test_unsandboxed_commands_keep_the_real_environment(place, monkeypatch):
    monkeypatch.setattr(sandbox, "SANDBOX", False)
    seen = run("echo $HOME; pwd", place / "courses/mine")["output"].splitlines()
    assert seen == [os.environ["HOME"], str((place / "courses/mine").resolve())]


def test_every_command_is_logged_with_its_origin_and_consent(place, monkeypatch):
    from wise_scholar import app
    from wise_scholar.routes import blocks as blocks_routes, learner as learner_routes

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Logged')").lastrowid
    course = db.create_course("Shell", who)["id"]
    lesson = db.create_lesson(course, "Echo", "lesson")
    monkeypatch.setattr(sandbox, "SANDBOX", False)
    assert asyncio.run(practice_tools.run_command(lesson, "echo tutor")).startswith("exit code 0")
    assert asyncio.run(practice_tools.pose_exercise(lesson, "Run it", [practice_tools.ExerciseFile(path="e/x.sh", content="echo learner")], "sh e/x.sh")).startswith("shown")
    block = db.blocks(lesson)[-1]
    asyncio.run(blocks_routes.run_exercise(block["id"]))
    ask = db.add_block(lesson, "network", "needs pip", {"command": "pip install x", "status": "asked"})
    turns = []
    monkeypatch.setattr(app, "_start_turn", lambda lesson, line: turns.append(line))
    asyncio.run(blocks_routes.decide_network(ask["id"], app.Decision(allow=False)))
    assert len(turns) == 1

    async def no_turn(*_):
        pass

    monkeypatch.setattr(app, "_run_turn", no_turn)
    allowed = db.add_block(lesson, "network", "needs curl", {"command": "echo online", "status": "running"})
    asyncio.run(blocks_routes._run_allowed(db.lesson(lesson), allowed["id"], "echo online"))

    async def broken(*_, **__):
        raise OSError("bwrap vanished")

    monkeypatch.setattr(sandbox, "run", broken)
    with pytest.raises(OSError):
        asyncio.run(practice_tools.run_command(lesson, "echo never"))

    other = db.conn.execute("INSERT INTO profiles (name) VALUES ('Other')").lastrowid
    logged = db.commands(who)
    assert [(c["origin"], c["command"], c["consent"], c["exit_code"], c["output"].strip(), c["topic"], c["lesson"]) for c in logged] == [
        ("tutor", "echo never", "none", None, "stopped before it ended", "Shell", "Echo"),
        ("network", "echo online", "allowed", 0, "online", "Shell", "Echo"),
        ("network", "pip install x", "refused", None, "", "Shell", "Echo"),
        ("learner", "sh e/x.sh", "none", 0, "learner", "Shell", "Echo"),
        ("tutor", "echo tutor", "none", 0, "tutor", "Shell", "Echo"),
    ]
    assert all(c["started"] for c in logged) and logged[1]["seconds"] is not None and logged[2]["seconds"] is None
    assert learner_routes.list_commands(who) == logged and db.commands(other) == []
    db.delete_course(course)
    assert db.commands(who) == []


def test_cleanup_removes_an_old_courses_folders_and_keeps_its_record(place, monkeypatch):
    from fastapi import HTTPException

    from wise_scholar import cleanup
    from wise_scholar.routes import blocks as blocks_routes

    monkeypatch.setattr(sandbox, "SANDBOX", False)
    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Dusty')").lastrowid
    old = db.create_course("Old shell", who)["id"]
    fresh = db.create_course("Fresh shell", who)["id"]
    lessons = {c: db.create_lesson(c, "Echo", "lesson") for c in (old, fresh)}
    for c in (old, fresh):
        asyncio.run(practice_tools.pose_exercise(lessons[c], "Run it", [practice_tools.ExerciseFile(path="e/x.sh", content="echo kept")], "sh e/x.sh"))
        (db.workspace(db.course(c)["slug"]) / "big.bin").write_bytes(b"\0" * 10_000)
        (db.DB_PATH.parent / "sandbox-cache" / db.course(c)["slug"]).mkdir(parents=True)
    db.conn.execute("UPDATE blocks SET created = '2020-01-01 00:00:00' WHERE lesson_id = ?", (lessons[old],))
    db.conn.execute("UPDATE blocks SET created = '2020-01-01 00:00:00' WHERE lesson_id = ?", (lessons[fresh],))
    db.add_message(lessons[fresh], "learner", "still here")

    assert cleanup.stale() == [] and asyncio.run(cleanup.forever(lambda course_id: False)) is None  # off until the owner sets a limit
    monkeypatch.setattr(cleanup, "KEEP_DAYS", 90)
    assert [c["id"] for c in cleanup.stale()] == [old]
    assert cleanup.run(dry_run=True)[0][1] >= 10_000 and db.workspace(db.course(old)["slug"]).exists()
    assert cleanup.run(busy=lambda course_id: course_id == old) == []
    done = cleanup.run()
    assert [c["id"] for c, _ in done] == [old] and done[0][1] >= 10_000
    course = db.course(old)
    assert course["cleaned"] and not any(f.exists() for f in cleanup.folders(course))
    assert db.workspace(db.course(fresh)["slug"]).exists() and db.course(fresh)["cleaned"] is None
    block = db.blocks(lessons[old])[-1]
    assert block["data"]["files_kept"] == {"e/x.sh": "echo kept"}
    shown = blocks_routes._read_files(block, db.WORKSPACE / course["slug"])
    assert shown == [{"path": "e/x.sh", "location": sandbox.location(db.WORKSPACE / course["slug"], "e/x.sh"), "content": "echo kept", "kept": True, "editable": False, "online": False}]
    assert cleanup.stale() == []
    monkeypatch.setattr(sandbox, "commands", lambda: True)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(blocks_routes.run_exercise(block["id"]))
    assert refused.value.status_code == 409 and "cleaned up" in refused.value.detail
    # The tutor poses a new exercise: files are back, the course is live again and the new card runs.
    asyncio.run(practice_tools.pose_exercise(lessons[old], "Again", [practice_tools.ExerciseFile(path="e/y.sh", content="echo back")], "sh e/y.sh"))
    assert db.course(old)["cleaned"] is None
    assert asyncio.run(blocks_routes.run_exercise(db.blocks(lessons[old])[-1]["id"]))["output"].strip() == "back"
    assert cleanup.stale() == []


def test_an_exercise_check_carries_the_written_answer_to_the_tutor(place, monkeypatch):
    from wise_scholar import app
    from wise_scholar.routes import blocks as blocks_routes

    who = db.conn.execute("INSERT INTO profiles (name) VALUES ('Writer')").lastrowid
    lesson = db.create_lesson(db.create_course("Shell", who)["id"], "Echo", "lesson")
    monkeypatch.setattr(sandbox, "SANDBOX", False)
    assert asyncio.run(practice_tools.pose_exercise(lesson, "Run it, then say why", [practice_tools.ExerciseFile(path="e/x.sh", content="echo hi")], "sh e/x.sh")).startswith("shown")
    block = db.blocks(lesson)[-1]
    asyncio.run(blocks_routes.run_exercise(block["id"]))
    turns = []
    monkeypatch.setattr(app, "_start_turn", lambda lesson, line: turns.append(line))
    asyncio.run(blocks_routes.check_exercise(block["id"], blocks_routes.ExerciseCheck(answer="  it prints hi  ")))
    asyncio.run(blocks_routes.check_exercise(block["id"], blocks_routes.ExerciseCheck()))
    assert turns[0].endswith("--- written answer ---\nit prints hi") and "written answer" not in turns[1]
    assert db.block(block["id"])["data"]["attempts"] == ["checked; last run exit code 0\nit prints hi", "checked; last run exit code 0"]
