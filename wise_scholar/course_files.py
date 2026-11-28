"""Reading and writing course workspace files from the server, which runs outside the sandbox."""

import hashlib
import os
import stat
from pathlib import Path

from pydantic import BaseModel, Field

# A command can make a file of any size, also a sparse one that costs it nothing: the server reads only this much.
READ_LIMIT = 2_000_000


class Completion(BaseModel):
    """A name the card's editor offers on an exercise file."""

    label: str = Field(pattern=r"^\.?[^\W\d][\w$]*(\.[^\W\d][\w$]*)*$", max_length=80)
    signature: str = Field(default="", max_length=200)
    doc: str = Field(default="", max_length=300)


def _open(workspace: Path, path: str, write: bool) -> int | None:
    """Open a file of the workspace without following a link anywhere on the way: a command may have planted one,
    and the server reads and writes outside the sandbox."""
    parts = Path(path).parts
    if not parts or Path(path).is_absolute() or ".." in parts:
        return None
    try:
        folder = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        for part in parts[:-1]:
            if write:
                try:
                    os.mkdir(part, dir_fd=folder)
                except FileExistsError:
                    pass
            deeper = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = deeper
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC if write else os.O_RDONLY
        # Non-blocking: opening a named pipe a command left behind must fail, not wait for its other end.
        fd = os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644, dir_fd=folder)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            return fd
        os.close(fd)
        return None
    except OSError:
        return None
    finally:
        os.close(folder)


def read_text(workspace: Path, path: str) -> str | None:
    """The text of a regular file in the workspace, its first READ_LIMIT bytes; None when there is none or the
    path leaves the workspace."""
    fd = _open(workspace, path, write=False)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read(READ_LIMIT).decode(errors="replace")


def read_bytes(workspace: Path, path: str, limit: int) -> bytes | None:
    """The bytes of a regular file in the workspace, up to limit + 1 so a caller sees when it is larger; None when
    there is none or the path leaves the workspace."""
    fd = _open(workspace, path, write=False)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read(limit + 1)


def editable_text(workspace: Path, path: str) -> str | None:
    """The text of a file that survives being edited and saved whole: not cut at READ_LIMIT and valid UTF-8."""
    fd = _open(workspace, path, write=False)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as f:
        raw = f.read(READ_LIMIT + 1)
    if len(raw) > READ_LIMIT:
        return None
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return None


def digest(text: str | None) -> str | None:
    """A file's text as the ws command compares it with its own copy, without fetching it."""
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


def write_text(workspace: Path, path: str, content: str) -> bool:
    """Write a file in the workspace, creating its folders; False when the path leaves the workspace."""
    fd = _open(workspace, path, write=True)
    if fd is None:
        return False
    with os.fdopen(fd, "w") as f:
        f.write(content)
    return True
