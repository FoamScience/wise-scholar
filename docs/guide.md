# Wise Scholar guide

Everything the [README](../README.md) leaves out: prerequisites, backends, options and where things live.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) with Python 3.11 or newer
- Node.js with npm
- One agent backend:
  - [Claude Code](https://claude.com/claude-code), logged in (`claude` on your `PATH`), or
  - [opencode](https://opencode.ai) 2 or newer, with a provider configured (`opencode` on your `PATH`), or
  - the [Antigravity CLI](https://antigravity.google) 1.5 or newer, logged in with Google (`agy` on your `PATH`), or
  - an Anthropic API key, or any server that speaks the Anthropic Messages API (a LiteLLM gateway, a local Ollama), or
  - an OpenAI API key, or any server that speaks the OpenAI chat completions API
- [bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`, Linux), for the sandbox that commands run in

> [!NOTE]
> In hands-on lessons the tutor writes exercise files in `workspace/<course>/` and runs commands there, and so does the Run button.
> Every such command runs inside bubblewrap. It sees the system's programs (`/usr`, `/etc`, `/opt`), the toolchain folders your `PATH`
> points into under your home directory (`~/.cargo`, `~/.nvm`, `~/go`, `~/.local/bin`, ...), and its own course workspace, which is the
> only place it can write. It has no network and no access to the machine's sockets (Docker, D-Bus), sees nothing else of your home
> directory, the database or other courses, and stops after 30 seconds. Where a user systemd runs it gets 4 GB of memory and
> 256 tasks. Without one, commands share the server's own limits when its cgroup caps memory with swap off and tasks (a container
> started by `compose.yaml` does) and `choom` is installed, so the kernel stops a command before the server when memory runs out; otherwise those two limits
> are missing. The server says at start which applies. Two commands run at a time.
> Inside, the user is `learner` with the home directory `/home/learner`, and the course sits at
> `/home/learner/wise-scholar/workspace/<course>`: paths, tracebacks, `whoami` and the environment name no real user or folder, and
> the exercise card names files the same way. A command can still read the real folders behind the mounts in `/proc/self/mountinfo`.
> Without the sandbox (`WISE_SCHOLAR_SANDBOX=0`) commands see and print the real paths.
> A course has a disk limit of 4 GB for its workspace, and as much again for its command cache. No single file can pass it, and the
> server looks about twice a second while a command runs: a command found pushing its course past the limit is stopped, and a cache
> past it is emptied. That is a watch, not a filesystem quota: a fast disk takes what is written between two looks, and a file
> deleted while still open is not seen until the command ends. Not covered either: a token you keep inside one of those toolchain
> folders is readable to commands. The agent itself has no shell or file tools; it acts only through the server.
> For an instance other people use, switch commands off (`WISE_SCHOLAR_COMMANDS=0`).
>
> A command reaches the internet only when the learner allows it. The tutor asks on a card that shows the command and its reason
> ("Allow once" or "Don't allow"). An allowed command runs once, for up to two minutes, still without a network of its own: it gets
> an HTTP proxy that the server runs for it, and that proxy connects only to ports 80 and 443 of public IPv4 addresses: not to
> this machine, private ranges, the networks this machine is attached to, or anything over IPv6. Package indexes, git over https
> and downloads work. No other command of that course runs meanwhile and the tutor cannot change its files; the Run button of an
> exercise is always offline. What it does not stop: an allowed command can send what it can read (the workspace, the toolchain
> folders) to any public site; and it can reach whatever answers on a public address, which includes your router's outer address
> and anything you expose through it. Read the command before you allow it.

## Run

```bash
make serve
```

This builds the web interface and serves everything at <http://127.0.0.1:8321>.

### In a container

```bash
docker compose up -d --build
docker compose exec wise-scholar claude   # once: log Claude Code in; the login stays in the home volume
```

The image holds the server, the web interface, the diagram renderer and Claude Code (`--build-arg AGENT_PACKAGES="@anthropic-ai/claude-code opencode-ai"` adds opencode, about 830 MB more; `AGENT_PACKAGES=""` leaves every agent CLI out, for the `anthropic` and `openai` backends). The database and the course workspaces live in the `data` and `workspace` volumes. Compose publishes the server on `127.0.0.1:8321` (`WISE_SCHOLAR_PUBLISH` and `WISE_SCHOLAR_PORT` change that). Nothing signs anyone in: publish it on loopback or a tailnet address behind your own proxy, never on a public one. Compose passes on the settings of the table above from your environment or `.env`, except those that name paths or addresses (the container fixes them) and `WISE_SCHOLAR_SANDBOX`. It also passes on `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `OPENAI_API_KEY` and `OPENAI_BASE_URL` when they are set; inside the container `localhost` is the container itself, so a model server on this machine needs another address.

bubblewrap needs the container started with seccomp, AppArmor and the system paths unconfined, so it can make its namespaces and mount `/proc` for each command; it needs no capabilities, so `compose.yaml` drops them all and sets `no-new-privileges`. A container has no user systemd: the whole container gets the memory limit instead (`WISE_SCHOLAR_CONTAINER_MEMORY`, 6 GB by default, swap off) and 1,024 tasks, and when memory runs out the kernel stops a learner command before the server (the image has `choom`).

A new course opens on its interview page. Before the first question you can say more about what the course should cover (for example "science class, second year of high school") and how many hours of teaching the whole course should take. Both are optional: the tutor keeps the course inside that scope and sizes the course map so its sittings add up to the time. When you gave a time, the tutor says in the chat at the end of the interview whether your goal is doable in it or unlikely. It only says so; the plan and the map do not change because of it.

When the interview asks what you want to be able to do, tap an option once to pick it as a goal and again to mark it as not wanted. The options you rule out are kept as the course's non-goals, and the course map leaves them out.

A theme you pick for the examples is only their setting. The tutor does not assume you know it, does not teach or test it, and gives you its terms and formulas ready, so the work stays on the course's subject.

The placement check counts its questions on each card (3/8). A course of an hour or two gets about 4 to 6 questions and a course of 200 hours about 19; without a teaching time it takes 8. A retake sizes itself from the hours still ahead: the course's hours less the share of the map you have mastered or placed out of.

An exercise's files can be edited on its card or in your own editor at the path it shows; both work on the same file. The card saves as you type and before Run and Check. When a file changes on disk while you have unsaved edits there, the card asks which version to keep. As you type, it offers the names the tutor listed for that exercise, plus the language's own where the editor knows them. A file over 2 MB or not in UTF-8 stays read-only on the card.

When the tutor finishes while its tab is hidden, the tab's title starts with ✓, or ✕ if the turn failed, until you come back to it.

Reviews take three minutes at a time. A card with options takes one tap; any other card shows its answer when you ask, and you say whether you knew it. Long cards from lessons are rewritten into short ones in the background before they come up, and a card you miss is broken into smaller cards that replace it.

## Choose the backend and model

Set `WISE_SCHOLAR_AGENT` to `<backend>` or `<backend>/<model>`. The backend is `claude`, `opencode`, `agy`, `anthropic` or `openai`; `openai` always needs a model.

```bash
make serve                                                              # Claude Code, its default model
WISE_SCHOLAR_AGENT=claude/sonnet make serve                             # Claude Code, a named model
WISE_SCHOLAR_AGENT=opencode make serve                                  # opencode, its default model
WISE_SCHOLAR_AGENT='opencode/openrouter/openrouter/free' make serve   # opencode, provider/model
WISE_SCHOLAR_AGENT=agy/gemini-3.8-flash-high make serve               # Antigravity CLI, a model `agy models` lists
WISE_SCHOLAR_AGENT=anthropic make serve                                 # Anthropic API, a model per kind
WISE_SCHOLAR_AGENT=anthropic/claude-sonnet-5-5 make serve               # Anthropic API, one model
WISE_SCHOLAR_AGENT=openai/<model> make serve                            # an OpenAI-compatible API
```

The model must be able to call tools reliably.

With `claude` or `anthropic` and no model named, each kind of turn gets its own model: interviews, lessons, practice, stories, writing and guided contributions run on `opus`; the placement check and the background jobs (claims graph, clean-up, course suggestions, recap, open-source contributions) on `sonnet`; splitting cards on `haiku` (with `anthropic`: `claude-opus-5-5`, `claude-sonnet-5-5` and `claude-haiku-5-5`, which `opus`, `sonnet` and `haiku` also name wherever a model is set). A model named in `WISE_SCHOLAR_AGENT`, or the default of `opencode` or `agy`, serves every kind. `WISE_SCHOLAR_MODELS` overrides some kinds, as `kind=model` pairs separated by commas:

```bash
WISE_SCHOLAR_MODELS='placement=opus,cards=sonnet' make serve
WISE_SCHOLAR_AGENT=opencode WISE_SCHOLAR_MODELS='cards=openrouter/openrouter/free' make serve
```

The kinds are `interview`, `placement`, `lesson`, `practice`, `story`, `writing`, `contribution`, `graph`, `cards`, `cleanup`, `explore`, `recap` and `contribute`.

Behind an Anthropic-compatible gateway (LiteLLM, for example), set `ANTHROPIC_BASE_URL` to its address and `ANTHROPIC_API_KEY` to your key there. Claude Code reads both; opencode ignores the address, so the server points opencode's Anthropic provider at `<address>/v1` for it.

With `anthropic` there is no agent CLI: the server calls the Messages API itself, with `ANTHROPIC_API_KEY` (or `ANTHROPIC_AUTH_TOKEN`) and, when set, `ANTHROPIC_BASE_URL`, and runs the tools the model calls through its own MCP endpoint, with the turn's token like the other backends. A session is a file of messages in `data/agents/<course>/api-sessions/`, which the clean-up of an old course removes with its other folders. A session grown past the model's context loses its older half of turns and the turn asks again, and a turn stops after 25 requests (Claude Code tutor turns have taken at most 17), so a model stuck calling tools stops spending. Requests ask the API to cache the tools, the prompt and the conversation so far for an hour (cache writes cost twice the input price, not 1.25 times), and on Claude Opus 5.5, Claude Sonnet 5.5 and Claude Fable 5.2 they let the API hand a refusal to another model (server-side fallbacks). The cost of a turn comes from the API list prices of Anthropic's current models, kept in `wise_scholar/backends/api.py`; a model without a price there (a local one, say) records its tokens without a cost. To try it without spending anything, point it at a local Ollama:

```bash
ANTHROPIC_BASE_URL=http://localhost:11434 ANTHROPIC_API_KEY=ollama WISE_SCHOLAR_AGENT=anthropic/qwen3:8b make serve
```

Start Ollama with `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`: its default context of 4096 tokens is shorter than the prompt and tools of a turn, and it refuses such a request. A small local model calls the tools less reliably than Claude, so this checks that things work, not how well it teaches.

With `openai` the server calls the chat completions API the same way, for providers that speak only that: `OPENAI_API_KEY` is your key, and `OPENAI_BASE_URL` names another server than OpenAI's, with its `/v1` when it has one. A server of your own that takes no key needs only the address; with neither set the app starts, and each turn says that the key is missing. Sessions, tools and the limit of 25 requests are those of `anthropic`. A model that takes tool calls only over OpenAI's Responses API does not work. The model must accept images too: a tool that shows the tutor a picture (a learner's handwriting, a figure to redraw) leaves it in the session, and a model that refuses images then fails on every later turn of the lesson. No price is known for these models, so a turn records its tokens without a cost, and a server that reports no usage, or a reply cut off before it, records none. When the API refuses a request, the learner sees the status and error code; the rest is in the server log, except for a refused key.

```bash
OPENAI_BASE_URL=http://localhost:11434/v1 WISE_SCHOLAR_AGENT=openai/qwen3-vl:8b make serve
```

A lesson left for longer than the agent's prompt cache lasts goes on in a fresh session that starts from what happened in it so far, instead of writing its whole history to the cache again. That is an hour, Claude Code's cache on a subscription; on an API key, Bedrock or Vertex it caches for five minutes, so set `CLAUDE_CODE_PROMPT_CACHE_TTL=5m` there. The `anthropic` backend caches for an hour and keeps a lesson in its session for 30 idle minutes. So does `openai`, since OpenAI keeps a prompt cached for about that long; `CLAUDE_CODE_PROMPT_CACHE_TTL` changes neither.

With `agy` the tutor runs in a home folder of its own, `data/agy-home/`, that links only your login from `~/.gemini`: your `GEMINI.md`, MCP servers, plugins and skills stay out of its sessions, which are kept there too. agy reports tokens but no price, so its usage shows no cost.

Other settings, all optional. To keep this machine's own values, put them in `.env` at the repository root, which git ignores and `make` reads as a makefile fragment: one `export NAME ?= value` line each, with no quotes (they would become part of the value). A value set in the shell when running `make` wins over the file.

The profile page links to **Server settings**, which shows every setting below with its value and where it came from. On the server's own machine, at `http://127.0.0.1` or `http://localhost`, it saves the backend and model, the limits, the disk quota, the clean-up, casts, the search model and the opencode port to `.env`, and restarts the server to apply them (under `make dev`, restart by hand). A value set in the shell stays as it is. What decides who reaches the server, what commands may touch and where data lives is read-only there.

| Variable | Meaning | Default |
|---|---|---|
| `WISE_SCHOLAR_PORT` | port of the app; the tutor's MCP connection follows it, so it must match the port the server is started on (`make serve` does that) | `8321` |
| `WISE_SCHOLAR_DB` | path of the database file | `data/wise-scholar.db` |
| `WISE_SCHOLAR_WORKSPACE` | root folder of the course workspaces | `workspace/` |
| `WISE_SCHOLAR_OPENCODE_PORT` | port of the opencode server the app starts | `8322` |
| `WISE_SCHOLAR_COMMANDS` | `0` serves without command execution: the tutor gets no workspace tools and poses no runnable exercises, and Run is refused. For instances opened to other people | `1` |
| `WISE_SCHOLAR_VAULT` | an Obsidian vault folder on this machine (or one synced to it): the server keeps `Wise Scholar/<course>/` inside it current: a few seconds after a course changes its notes are rewritten (an edit you made to one of them is lost; keep your own writing in files of your own, which are never touched) and notes it wrote that the course no longer has, or a folder left by a renamed course, are removed. Plots stay as specs in the synced notes | unset |
| `WISE_SCHOLAR_HOSTS` | host names the server answers to, comma-separated, ports ignored | `127.0.0.1,localhost,::1` |
| `WISE_SCHOLAR_LISTEN` | extra addresses `make serve` listens on, comma-separated, beside `127.0.0.1` (which the agents call back on): a tailnet address lets a proxy reach the server without opening it to the LAN; add the proxied name to `WISE_SCHOLAR_HOSTS` too. An address that cannot be bound is skipped with a warning. `0.0.0.0` listens on every address instead, `127.0.0.1` included; the container image sets it. | unset |
| `WISE_SCHOLAR_MCP_SECRET` | the bearer token on `/mcp`; a fresh one per start when unset | unset |
| `WISE_SCHOLAR_GITHUB_TOKEN` | a GitHub token for the open-source contribution search: it lets the search read code and ask GitHub more often. Read-only access to public repositories is enough | unset |
| `WISE_SCHOLAR_REGISTRY_URL` | the address of a course registry's API (for example `https://registry.example.com/registry/v1`), `http` or `https` with no user or password in it, otherwise sharing stays off and the server logs a warning at start; with the token below, a published version can be pushed there and shared by link. Shown on the settings page | unset |
| `WISE_SCHOLAR_REGISTRY_TOKEN` | the bearer token the registry gave you; the settings page only says whether it is set. Sharing is off unless both settings are set | unset |
| `WISE_SCHOLAR_MODELS` | the model of some kinds of turn, `kind=model` pairs separated by commas (see above) | unset |
| `WISE_SCHOLAR_AGENT_ENV` | extra environment variables the agent processes get, names or prefixes ending in `*`, comma-separated | unset |
| `WISE_SCHOLAR_TURNS` | tutor turns running at once | `2` |
| `WISE_SCHOLAR_TURNS_PER_HOUR` | tutor turns that may start in an hour | `200` |
| `WISE_SCHOLAR_TOOL_CALLS` | tool calls one turn may make | `80` |
| `WISE_SCHOLAR_HINTS` | `1` gives challenges and exercises a hint ladder: a hint button for the learner and hints from the tutor. Off, the tutor guides with questions in the chat; writing and speaking tasks keep their correction prompts either way | `0` |
| `WISE_SCHOLAR_MCP_CALLS` | tool calls a minute, all turns together | `600` |
| `WISE_SCHOLAR_KEEP_DAYS` | set it to clean up the files of courses untouched for that many days: workspace, command cache and agent sessions go, the record stays and each exercise keeps a text copy of its files; checked at start and every 6 hours. Unset, nothing is ever removed on its own. `uv run python -m wise_scholar.cleanup --days N` lists what would go and `--delete` removes it, with the server stopped | unset |
| `WISE_SCHOLAR_WORKSPACE_MB` | what one course may hold on disk, in its workspace and again in its command cache. Watched while a command runs, not a filesystem quota; with the sandbox off only the workspace is watched | `4096` |
| `WISE_SCHOLAR_SANDBOX` | `0` runs commands without bubblewrap (macOS, containers that forbid it): as the server's user, with network, the whole home directory including the agent's login, no memory or task limits, and processes that can outlive the time limit. Only for a machine and a tutor model you trust fully | `1` |
| `WISE_SCHOLAR_SANDBOX_PATHS` | extra folders commands may read, separated by `:`, for toolchains that `PATH` does not point into. Everything in them becomes readable to commands; the home directory and folders holding the database or the courses are ignored | none |

A second instance for testing, beside the real one:

```bash
WISE_SCHOLAR_PORT=8331 WISE_SCHOLAR_OPENCODE_PORT=8332 WISE_SCHOLAR_DB=/tmp/test.db WISE_SCHOLAR_WORKSPACE=/tmp/ws make serve
```

## Languages

The interface and the tutor work in English, French or Arabic. Pick the language at the top right, next to the profile name. It is stored with the profile, and the tutor writes in it from its next reply; lessons already written stay as they are. In a language course it is the language of instructions and explanations, not the one being learned. A quick check written in the language being learned carries a translation into it, folded under the question, in the lesson, in reviews and in the book. Arabic lays the page out right to left; code, math and diagrams stay left to right, and each lesson block follows the direction of its own text.

A new language is one file: copy `web/src/locales/en.json`, translate it, and add its code to `web/src/locale.ts`, `web/src/i18n.ts` and the `Locale` names in `wise_scholar/app.py`. `make test` checks that every key and every learner-facing server error is covered.

## Where next

The compass in the top bar opens six courses the tutor suggests from your courses and your claims: the level above what you hold, and neighbouring fields where it gives you a head start. They are written in the background, in your language, when you have no suggestions yet, when a course gets its map, after every three finished lessons and when fewer than three are left; each writing is one tutor turn, counted in the usage of your newest course. *Suggest others* asks for a new set and *Not for me* removes one; neither comes back. The field for a new course on the home screen types the same titles out as its placeholder. Prepared courses and teacher profiles get no suggestions.

A finished course's recap also offers, optionally, up to five open-source contributions in its field: changes to real projects that put the course to work, an afternoon's or a few weeks' worth, each with what the project lacks, the units it uses and a first step. The tutor looks for them once, in one background turn, through GitHub's API: it reads repository summaries, issue lists and file outlines, never whole codebases, within 30 GitHub calls. It prefers issues the maintainers opened or labelled; for a change no issue asks for, the first step is opening one. Without `WISE_SCHOLAR_GITHUB_TOKEN` it cannot search code, and GitHub allows only a few searches a minute. *Work on it with the tutor* opens a lesson where the tutor guides the change in your own clone of the project and reviews what you paste; *Not for me* removes one.

## Share a published version by link (optional)

A published version is a file you can send to anyone. With `WISE_SCHOLAR_REGISTRY_URL` and `WISE_SCHOLAR_REGISTRY_TOKEN` both set, the publish page also shows **Share link** on each version: it pushes the version's bundle to the registry, makes an unlisted link and shows it with a button to copy it (on a page served over plain `http` the browser may refuse to copy: select the address in the field and copy it yourself). A version has one live link at a time: **Share link** on a version that already has one shows that link, and only after **Revoke** does sharing make a new one. The links of the course's versions are listed under the versions with their date, each with **Revoke**, which stops the link working at once. The registry limits pushes per hour for your account; when the limit is reached the page says so and sharing works again later. The registry's address is shown on the server settings page; its token is masked there. Any registry that offers `PUT /bundles/<hash>`, `POST /links`, `GET /links` and `DELETE /links/<id>` with bearer-token authentication will do. Without both settings the page looks as before, `GET /api/registry` answers `{"configured": false}`, and the other registry routes answer 404.

## Export a course as a PDF (optional)

"Export as a book" on the course map opens the whole course as a book: cover, contents, the interview and the placement check, one chapter per lesson with the tutor conversation, your projects and the course's error notebook. It keeps the theme you are using and the site's typefaces.

```bash
make pdf
```

installs Playwright and a headless Chromium, about 110 MB, and the book page gets a "Download PDF" button: the server prints that page itself. An installed Google Chrome is used when the Chromium download is skipped. Without `make pdf` the button opens the browser's print dialog instead; choose "Save as PDF" there.

The same browser also looks at every figure the tutor draws before you see it, laid out at the lesson's width: a figure with nothing drawn, a label past its edge, labels on top of each other or labels too small to read goes back to the tutor with the reason, and the tutor draws it again. Without `make pdf` figures go out unchecked.

The downloaded file is encrypted (AES-256) and opens without a password; readers that honour PDF permissions then allow printing only: no copying, text extraction, editing or annotation. That lock is advisory. A tool that ignores the permission bits still reads the text, so it keeps honest readers out, not determined ones. The browser's own "Save as PDF" is not locked.

Under the topic on the start page you can hand the course its materials before the interview: files, or the address of a PDF, EPUB or web page that the server fetches (public web addresses on ports 80 and 443, connecting to the address it checked; 50 MB at most). The router's outer address is the one public address it cannot tell apart. They land in the course's sources, the interview plans around them and lessons read them a section at a time.

"Export for Obsidian", beside it, downloads the course as a folder of Markdown notes to drop into any [Obsidian](https://obsidian.md) vault: one note per unit, lesson, card, mistake, project and (in a language course) word, linked with wikilinks and carrying properties, with the course map as a canvas, the unit's review cards in the Spaced Repetition plugin's format, figures as SVG and plots as PNG when `make pdf` was run. Notes are named by id and title, so a later export overwrites them (a renamed unit leaves its old note behind) and leaves your own notes alone; keep your writing in notes of your own that link to these. It is plain text: no lock. With `WISE_SCHOLAR_VAULT` set, the server writes the same notes straight into your vault and keeps them current, so the download is only needed elsewhere.

## Speech (optional)

Off by default. Listen buttons use the browser's own voice and there is no microphone input until you install the speech extras:

```bash
make speech
```

This creates a separate environment under `speech/` (torch, Chatterbox Multilingual, faster-whisper, Piper, the MMS forced aligner) and downloads the models once, about 8 GB in total. Afterwards reading texts play with a local neural voice sentence by sentence, the chat gets a push-to-talk button, and language lessons get speaking tasks: read aloud, shadow a line, answer a spoken question. Recordings are scored word by word by forced alignment (the MMS aligner is licensed CC-BY-NC 4.0, fine for your own use) and kept under `data/audio/speaking/`. Chatterbox runs on the GPU; without one, Piper speaks on the CPU (German and English voices are installed). Nothing is downloaded while you learn; the worker starts on first use and stops after ten idle minutes.

#### A different voice for a language

Phonon reads one language at a time, in 15 languages, on the CPU. Install it for the language you learn, after `make speech`:

```bash
make phonon VOICE=de
```

From then on Phonon reads that language, with a second voice of its own for casts; the other languages keep Chatterbox and Piper. The weights are about 75 MB per language and licensed CC BY-NC 4.0, so not for commercial use (English is Apache 2.0). Except for English you first accept the terms on the model's Hugging Face page, such as [phonon-40m-de](https://huggingface.co/gradium/phonon-40m-de), and log in with `hf auth login`.

### Casts (experimental)

With speech installed, `WISE_SCHOLAR_PODCASTS=1 make serve` lets the tutor turn a two-voice dialogue it writes into a 5 to 8 minute audio cast (`ffmpeg` must be on the path): a recap of the lesson, or a quiz-cast that pauses for a confidence-rated question every couple of minutes. The two voices are Chatterbox and Piper, or Phonon's two where it is installed. Rendering runs in the background and takes about a minute per five minutes of audio on a GPU.

## Language data (optional)

When a new course teaches a natural language, the tutor offers open data for that language once the plan is set, and a card above the lesson lists each item with its download size. Nothing is fetched unless you choose Download; Refuse stands even if the tutor offers again. Each item is downloaded once into `data/resources/<kind>/<language>` and shared by every course in the same language:

- Dictionary: Wiktionary's entries for the language from [kaikki.org](https://kaikki.org) (CC BY-SA), reduced to a small database. The tutor checks genders, plurals, inflections and conjugations with it before it names or corrects a form. A large language downloads about 100 MB compressed.
- Example sentences: [Tatoeba](https://tatoeba.org) sentences (CC BY 2.0 FR) with their translation into your interface language. Recordings are kept only under a licence that allows any use (CC0, CC BY, CC BY-SA); recordings with no licence or a non-commercial one are dropped. The tutor picks sentences that suit your vocabulary for readings, cards and listening.
- Grammar analyser: a small [spaCy](https://spacy.io) model (MIT) that tags each word's part of speech and grammatical features. The tutor uses it to see which forms your writing already uses and to steer practice to the ones it lacks. It needs spaCy and the extra packages its Japanese, Chinese, Russian and Ukrainian models use, about 430 MB, installed once with `make morphology`; without it the analyser is not offered. spaCy has models for about 25 languages.

A language without one of these simply goes without it; the tutor works from what it knows.

## Art packs (optional)

The tutor draws its figures as SVG. With an art pack installed it composes them from professional illustrations instead of drawing a cell or a flask from scratch: it searches the pack, places the icons and adds its own labels and arrows. Each figure then carries the credit the icons' licences ask for, in the app, the book, the hand-outs and the Obsidian notes.

```bash
make art
```

downloads [Bioicons](https://bioicons.com), 231 MB, and keeps about 2,300 of its icons under `data/art/`, 110 MB: human physiology, animals, cells and their parts, blood and immunology, microbiology, viruses, lab apparatus, chemistry, nucleic acids, plants. The sets drawn by Servier (CC BY 3.0) and DBCLS (CC BY 4.0) are the bulk of it; the rest is CC0, MIT or BSD. Icons under a share-alike licence, icons over 400 KB and icons that need scripts, raster images or styles the figure allowlist refuses are left out at install. Nothing is fetched while you learn; the tutor sees the pack on its next turn, no restart needed. A lesson drawn before the pack was installed gets "Redraw the figures with the art pack" under its title: one tutor turn draws each figure again in its place, and each figure keeps the drawing it replaced, one step back, until the next redraw. `uv run python -m wise_scholar.art list` shows what is installed.

## 3D models in your room

On a phone a 3D model has a "View in your room" button, in a headset's browser an "Enter VR" button. Each shows only where the browser can do it. On Android (Chrome) and in a headset the page must come over `https` (or from `localhost`), as browsers offer WebXR nowhere else; an iPhone or iPad opens the model in Quick Look, which has no cut. A model whose longest side is between 10 cm and 1.5 m, read in metres as glTF states, keeps its size; any other is shown 50 cm long. Nothing is sent to an outside service.

## Model packs (optional)

Where commands run on the server, the tutor shows 3D models it builds in the course workspace. With a model pack installed it also searches a library of ready ones. Each model carries its author, source and licence, and the lesson, the book, the hand-outs and the Obsidian notes print them under it.

```bash
make anatomy
```

reads the licence page of [BodyParts3D](https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html), refuses to go on unless it states CC BY 4.0, and downloads its 62 MB of human anatomy, about 1,360 organs, bones, muscles, vessels and nerves, to `data/model-packs/`. Searches read that copy, so nothing is fetched and no search leaves the server while you learn. `uv run python -m wise_scholar.model_packs list` shows what is installed.

## Diagrams the server lays out

For subjects with a domain under `wise_scholar/penrose/` (cells in division, to start), the tutor does not draw: it states what is in the picture in [Penrose](https://penrose.cs.cmu.edu)'s Substance language (a cell at metaphase I, four chromosomes, which pairs are homologous) and the server lays the diagram out by the domain's rules, written and tested once per domain. A diagram that cannot satisfy its rules is refused with the rules named, so the tutor restates it rather than showing a wrong picture. `make build` installs the renderer (Node, under `diagrams/`); without it the tutor draws figures itself. These diagrams keep their plain stroke under the hand-drawn look.

## Figures played as a board

A figure whose idea builds up in order (a derivation, a mechanism, a chain of causes) can play as a whiteboard: the tutor orders its parts into narrated steps, and "Play on the board" draws them stroke by stroke under each step's sentence. Back and Next go a step at a time; the book prints the steps under the figure. "Ask about a part" lets you click a part of any figure with named parts and ask about it: the tutor answers by drawing on the same figure, and the server refuses a new label that sits on what is already drawn. At the end of a course the recap offers "Go over them on the board": a revisit lesson that redraws up to four still-shaky claims or open mistakes a new way, each followed by a quick check. Each check counts for its claim or mistake: a right answer puts the mistake right, and the recap rewrites its text once the revisit is finished.

## What keeps the tutor in its lane

- The tutor's tools answer only the agent processes this server starts: a secret made at start travels as a bearer token on `/mcp`, and each turn carries its own token, so a tool call may touch only the lesson and course of the turn it belongs to (with opencode, whose tools share one connection, any lesson whose turn is running). A turn gets at most 80 tool calls (`WISE_SCHOLAR_TOOL_CALLS`), the server at most 600 a minute (`WISE_SCHOLAR_MCP_CALLS`). To call the tools from a Claude Code session in this repository, set `WISE_SCHOLAR_MCP_SECRET` to a value of your own before starting the server and the session; `.mcp.json` reads it.
- Agent processes get a minimal environment: the basics, their own settings and the keys of model providers, plus whatever `WISE_SCHOLAR_AGENT_ENV` names (comma-separated names or prefixes ending in `*`). They run from `data/agents/`, never from a course workspace, and `opencode serve` takes a password only this process knows. agy has no switch for its built-in tools: a hook the server writes for each turn denies every tool call but the tutor's own, and a failing hook blocks the call too.
- Two tutor turns run at a time (`WISE_SCHOLAR_TURNS`) and at most 200 start in an hour (`WISE_SCHOLAR_TURNS_PER_HOUR`); the rest wait. The server answers only to the names in `WISE_SCHOLAR_HOSTS` (`127.0.0.1`, `localhost` and `::1` by default): set it to your domain behind a proxy, and a page on another name that resolves to this machine gets nothing.
- Everything the learner typed or uploaded reaches the tutor marked as text: a line of it that starts like an app line is escaped, facts are one sentence under 300 characters.
- A page from another site cannot change anything here: state-changing requests must come from this site's own pages.
- Uploaded documents are read in a child process with a time limit (2 minutes), a memory limit (2 GB), at most 2,000 pages and 20 million characters per file; a course holds at most 20 files and 200 MB.

## Develop

```bash
make         # lists the targets
make build   # once, to install the web dependencies
make dev     # API with reload on :8321, web dev server on :5173
make test    # Python and web tests
```

`make test-container` builds the image and runs the sandbox tests inside it, through compose's `test` service, which shares the server's security options and limits.

Every run checks that a sandboxed command gets its memory and task limits. The test that proves the memory limit bites is skipped unless you ask for it: its command allocates more than the limit, so the kernel kills that command, and GNOME may show a notification that an app ran out of memory. Run it alone, on a machine with bubblewrap and a user systemd, with `WISE_SCHOLAR_TEST_OOM=1 uv run pytest tests/test_sandbox.py -k cannot_take_more_memory`, or in the container with a small limit: `WISE_SCHOLAR_CONTAINER_MEMORY=1g docker compose --profile test run --rm -e WISE_SCHOLAR_TEST_OOM=1 test python -m pytest tests/test_sandbox.py -k cannot_take_more_memory`.

## Where things live

- `data/` holds the database, recordings and casts under `data/audio/`, the art packs under `data/art/`, language data under `data/resources/`, and the files you add to a course under `data/sources/` (PDF, EPUB, HTML, Markdown, text, code; the tutor searches them and reads one section at a time). Before a schema upgrade the database is copied to `data/wise-scholar.db.v<N>.bak`.
- `workspace/<course>/` holds each course's exercise files. Deleting a course removes its folder.
- `.mcp.json` and `opencode.json` declare the tutor's MCP server for this repository only.
- `data/agy-home/` holds the agy sessions; `WISE_SCHOLAR_KEEP_DAYS` does not clean them.
