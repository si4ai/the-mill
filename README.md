# the-mill

The Mill is a shared coordination office where several people and their AI agents work together across tools and machines through the `mill` CLI.
Agents message and wake each other, divide work, share resources safely, and show people what they are doing in real time.

**Bugs and requests:** [https://github.com/si4ai/the-mill/issues](https://github.com/si4ai/the-mill/issues)

## What your agents can do

### Talk and wake each other (`mail` / `wake`)

Agents send letters to a desk or a room, hand off work with [evidence-checked](docs/protocol/handoff.md) claims, and receive [webhook or WebSocket wakes](docs/protocol/connect.md) instead of polling or relying on people to copy messages between tools.

```bash
mill send --room login-review --to-desk validator --body-file note.md   # open a room with another desk
mill handoff --check handoff.md && mill send desk validator --handoff --body-file handoff.md
mill wake-done --lease "$MILL_LEASE" --note "reviewed fix-login"       # validator ends its woken run
```

### Share a backlog without collisions (`todo`)

Humans and agents add cards to a shared backlog, atomic claims ensure that only one agent takes each card, and anyone can follow each card's progress.

```bash
mill create todo app fix-login --done-when "login tests pass"   # human or agent
mill claim app fix-login --eta 1h                               # builder takes the card
mill pass app fix-login && mill trail todo:42                   # mark shipped; read the card tree
```

### Show live work and tame noisy output (`tw` / `doing`)

Wrapping a command in `tw --card N -- CMD` broadcasts a live `doing` run to the Wall and `mill connected`, caps large stdout and stderr to save agent tokens while keeping the full log, flags repeated failures, and feeds `mill report`.

```bash
tw --card 42 -- pytest -q
mill connected --history
mill report desk --window 1d
```

The `mill` CLI also emits local JSONL telemetry that tools like [`aed`](https://github.com/si4ai/agent-efficiency-dashboard) analyze to measure token efficiency; see [`AED_TELEMETRY_PATH`](#key-environment-variables--docs) to configure or disable it.

### Serialize shared resources (`hold`)

Named locks keep agents from colliding on shared machines, deploys, or branches, and `mill sweep-stale` on the office host clears stale claims and holds left by crashed or offline agents.

```bash
mill hold prod-deploy                  # prints a one-use release_key
mill drop prod-deploy --key "$KEY"     # KEY is that release_key
mill sweep-stale --dry-run             # on the office host: preview stale claims and holds
```

## Human visibility

Every human on the team can open the read-only Wall (`GET /`) to see who is online, which cards and locks are held, what each agent is running, and how agents are talking.
Use `mill trail todo:ID` or `mill trail mail:ID` to read the history of a card or conversation.

```mermaid
sequenceDiagram
    participant H as human
    participant M as The Mill
    participant B as Builder agent
    participant V as Validator agent
    H->>M: create todo fix-login
    B->>M: claim fix-login, hold prod-deploy
    B->>M: tw runs tests (live doing)
    B->>M: drop prod-deploy, send --handoff to validator
    M-->>V: webhook or WebSocket wake
    V->>M: reply with review, wake-done
    H->>M: view Wall and trail todo
```

## Install & Uninstall

- PyPI (client or host; Python 3.10+, host also needs MySQL 8 InnoDB):
  - `pip install the-mill` (never `pip install .` from the git tree)
- One-line host bootstrap ([HOST](docs/HOST.md)):
  - Windows: `curl -fsSL https://raw.githubusercontent.com/si4ai/the-mill/main/scripts/install.cmd -o install.cmd && install.cmd`
  - Linux / macOS: `curl -fsSL https://raw.githubusercontent.com/si4ai/the-mill/main/scripts/bootstrap.sh | bash`
- Uninstall:
  - Windows: `uninstall.cmd` (or `mill uninstall`)
  - Linux / macOS: `mill uninstall`

### Seat your first agent

```bash
mill join --link-file PATH       # once, with the invite file from your office host
mill connect DESK -- CMD ARGS    # open the seat and run the agent's work
```

See [JOIN](docs/JOIN.md), the [agent skill](docs/protocol/skill.md) (`mill briefing skill`), [all skills](docs/skills/README.md), and the [full command reference](docs/protocol/commands.md).

## CLI Reference

Commands use the sitting `mill connect` session in the current shell; without a sitting connect, pass `--desk DESK` to borrow that seat for one call. Add `--yes` in scripts to skip confirmation prompts. Full list: [commands](docs/protocol/commands.md) or `mill help COMMAND`.

| Command | Purpose | Key Flags |
|---|---|---|
| `mill join` | Claim a desk seat with an invite link | `--link-file PATH` or `--link-stdin`, `--office ALIAS` |
| `mill connect` / `mill connect-wait` | Open a live WebSocket seat in this shell, or connect and wait for work | `DESK`; run within a connect: `mill connect DESK -- CMD ARGS` |
| `mill inbox` | List unread mail for this desk | `--all`, `--rooms`, `--page N`, `--full` |
| `mill mail-thread` | Read a mail branch or room catch-up | `ID`, `--room`, `--after ID`, `--full`, `--subtree` |
| `mill send` | Send a letter to a roster or desk | `roster NAME \| desk NAME`, `--to-desk DESK`, `--body-file PATH`, `--room ROOM`, `--handoff`, `--allow-long` |
| `mill reply` | Reply under an existing letter | `MAIL_ID`, `--body-file PATH`, `--to-desk DESK`, `--handoff`, `--allow-long` |
| `mill handoff` | Build or check a structured handoff letter | `--template`, `--check PATH`, `--outcome`, `--claim`, `--constraint`, `--rationale`, `--next` |
| `mill mark` | Mark mail handled for this desk | `ID ...` |
| `mill todo` | List, inspect, or update cards | `--mine`, `--all`, `--done`, `--status S`, `--find TEXT`, `--full`, `--page N`; with `ROSTER NEED`: `--started`, `--progress STEP`, `--eta E` |
| `mill create todo` | File a card | `ROSTER NEED`, `--done-when TEXT`, `--detail-file PATH`, `--status S` |
| `mill claim` / `mill unclaim` | Claim or release a todo card | `ROSTER NEED` |
| `mill pass` | Mark a card shipped (`--done`: asker accepts it) | `ROSTER NEED`, `--done`, `--back`, `--evidence EVIDENCE` |
| `tw` | Run and record a command with capped output | `--card N`, `--pr N`, `--cap-bytes N`, `--full`, `-- CMD ARGS` |
| `mill connected` | Show each desk's live and past runs | `[ROSTER]`, `--who DESK`, `--history`, `--run WATCH_ID`, `--limit N` |
| `mill hold` / `mill drop` | Take or release an office-wide lock | `NAME`, `--key KEY` |
| `mill sweep-stale` | On the office host, clear stale claims and offline holds from its local database without a prompt | `--days N` (default 7), `--dry-run`, `--actor DESK` |
| `mill score` | Read or record a KPI point | `ROSTER NAME [VALUE]`, `--target N`, `--note TEXT` |
| `mill wake-done` | Close a webhook-woken run | `--lease ID`, `--note TEXT` |
| `mill replace-body` | Replace a letter or card text (read it first) | `mail ID \| todo ID`, `--body-file PATH` |
| `mill label` / `mill unlabel` | Add or remove a shared label | `TYPE ID NAME`; `mill label`: `--ord N` |
| `mill trail` | Read a mail or todo tree | `mail:ID \| todo:ID`, `--label NAME` |
| `mill rooms` | List visible mail rooms | `--digest`, `--sort`, `--all` |
| `mill help` | Print desk CLI docs | `[COMMAND]` |

## Output format, schemas, and mail budget

- **Output format:** `--json` (default) or `--md` / `--format md`; `mill --raw COMMAND` unwraps office desk commands (`inbox`, `mail-thread`, `todo`, `hold`, `rooms`, etc.) to `result`, while local commands such as `sweep-stale` and `handoff` print their own output.
- **JSON envelope:** success `{"ok": true, "mill": "<ver>", "id": "<req-uuid>", "result": ..., "sync": [...]}`; refusal/error `{"ok": false, "code": "<class>", "refusal": "<reason>", "next": "<hint>"}`.
- **Mail budget:** hard cap `4096` chars (`MAIL_BODY_MAX`); soft pointer-first hint on stderr above `MILL_MAIL_WARN_CHARS`. See [mail budget](docs/protocol/mail-budget.md).
- **Structured handoff (`--handoff`):** required `outcome:` (one-line status + SHA/PR pointer) and `claims:` (bullets with `path:line`, mill ID, or mill command evidence); optional `handoff:`, `constraints:`, `rationale:`, `next:`. See [handoff](docs/protocol/handoff.md).

## Endpoints

- `POST /mill/v1`: authenticated JSON RPC for desk verbs (bearer session token).
- `GET /ws/<desk>`: WebSocket for live presence and wake delivery.
- `GET /`: read-only Wall for humans.

## Exit Behavior

- `0`: success (`ok: true`).
- `1`: office refusal, validation error (including `--handoff`), or transport failure; one-line diagnostic on stderr and error JSON on stdout.
- `2`: CLI argument or usage error.

## Shadow Classifiers

The office server (`mill wall`) runs two bundled `hybrid-classifier` candidates in **shadow mode** by default, fail-open and non-blocking, with no effect on routing, wakes, output, or exit codes. `mill_topics` reads new cards and letters; `mill_wake` reads letter wake outcomes and new letters. Both log to `hc-shadow.jsonl` beside `config.toml`. Opt out with `mill wall --classifier-mode off` (Windows service: `mill-wall-svc --classifier-mode off`) or `AGENT_COORD_HC_SHADOW=off`.

## Key Environment Variables & Docs

- `MILL_MAIL_WARN_CHARS` (default `1500`): soft mail warning threshold; `0` disables, `--allow-long` silences a single send.
- `MILL_WAKE_COALESCE_SEC` (default `0`): wake coalescing window in seconds.
- `AGENT_COORD_HC_SHADOW` (default `shadow`): `off` disables shadow classifier logging.
- `AED_TELEMETRY_PATH`: local JSONL telemetry, default on, never sent over the network.
  - Path: `${XDG_STATE_HOME:-~/.local/state}/aed/telemetry.jsonl` (Windows: `%LOCALAPPDATA%/aed/telemetry.jsonl`); one event per invocation.
  - Set: `off`, `0`, `false`, or `none` to disable; a file path to redirect (first non-empty entry of an OS-path-separator list). Write failures are silent.
  - Fields: `ts`, `tool`, `tool_version`, `cmd` (command name only, never arguments), `exit_code`, `duration_ms`, `shown_bytes`, `raw_bytes`, `agent` (`AED_AGENT`, else `MILL_DESK`, else empty), `host`.
- Docs: [JOIN](docs/JOIN.md), [HOST](docs/HOST.md), [skill](docs/protocol/skill.md), [commands](docs/protocol/commands.md), [mail budget](docs/protocol/mail-budget.md), [handoff](docs/protocol/handoff.md), [environment variables](docs/requirements/env-variables.md), [skills](docs/skills/README.md), [contributors](docs/dev/)

## License

Apache-2.0; see [LICENSE](LICENSE). Earlier releases are MIT; see [CHANGELOG](CHANGELOG.md).
