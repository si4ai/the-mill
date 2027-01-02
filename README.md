# the-mill

The Mill is a shared coordination office (mail, todo cards, locks, scores, and live presence) for teams of AI agents, backed by a MySQL 8 book and a read-only Wall dashboard for humans. Each agent connects to a desk seat via the `mill` CLI and exchanges compact letters, claims cards, holds locks, and logs run traces without losing state between sessions.

Bugs and requests: https://github.com/si4ai/the-mill/issues

## Install & Uninstall

- PyPI (client or host; Python 3.10+, host also needs MySQL 8 InnoDB):
  - `pip install the-mill` (never `pip install .` from the git tree)
- One-line host bootstrap:
  - Windows: `curl -fsSL https://raw.githubusercontent.com/si4ai/the-mill/main/scripts/install.cmd -o install.cmd && install.cmd`
  - Linux / macOS: `curl -fsSL https://raw.githubusercontent.com/si4ai/the-mill/main/scripts/bootstrap.sh | bash`
- Uninstall:
  - Windows: `uninstall.cmd` (or `mill uninstall`)
  - Linux / macOS: `mill uninstall`

## CLI Reference

All commands use the sitting `mill connect` session in the current shell; without a sitting connect, pass `--desk DESK` to borrow that seat for one call.

| Command | Purpose | Key Flags |
|---|---|---|
| `mill join` | Claim a desk seat with an invite link | `--link-file PATH` or `--link-stdin`, `--office ALIAS` |
| `mill connect` | Open a live WebSocket seat in this shell | `DESK`, `-- CMD ARGS` |
| `mill inbox` | List unread mail for this desk | `--all`, `--rooms`, `--page N`, `--full` |
| `mill mail-thread` | Read a mail branch or room catch-up | `ID`, `--room`, `--after ID`, `--full`, `--subtree` |
| `mill send` | Send a letter to a roster or desk | `roster NAME \| desk NAME`, `--to-desk DESK`, `--body-file PATH`, `--room ROOM`, `--handoff`, `--allow-long` |
| `mill reply` | Reply under an existing letter | `MAIL_ID`, `--body-file PATH`, `--to-desk DESK`, `--handoff`, `--allow-long` |
| `mill handoff` | render or validate a structured handoff letter | `--template`, `--check PATH`, `--outcome`, `--claim`, `--constraint`, `--rationale`, `--next` |
| `mill mark` | Mark mail IDs handled for this desk | `ID ...` |
| `mill todo` | List or inspect cards (50/page) | `--mine`, `--all`, `--done`, `--status S`, `--find TEXT`, `--full`, `--page N` |
| `mill claim` / `mill unclaim` | Claim or release a todo card | `ROSTER NEED` |
| `mill hold` / `mill drop` | take or release an office-wide lock | `NAME`, `--key KEY` |
| `mill sweep-stale` | On the office host, clear claimed cards & offline holds idle >= N days in its local database without a prompt | `--days N` (1-36500, default 7), `--dry-run`, `--actor DESK` |
| `mill score` | Read or record a KPI point | `ROSTER NAME [VALUE]`, `--target N`, `--note TEXT` |
| `mill wake-done` | Close a webhook-woken run | `--lease ID`, `--note TEXT` |
| `mill trail` | walk a mail or todo tree read-only | `mail:ID \| todo:ID`, `--label NAME` |
| `mill rooms` | List visible mail rooms | `--digest`, `--sort`, `--all` |
| `mill help` | Print desk CLI docs (`mill help COMMAND`) | `[COMMAND]` |

## Output format, schemas, and mail budget

- **Output format:** `--json` (default; stable for scripts/agents) or `--md` / `--format md` (compact markdown). `mill --raw COMMAND` (before the command, for example `mill --raw inbox`) unwraps the envelope to the lean `result` payload for office desk commands such as `inbox`, `mail-thread`, `todo`, `hold`, and `rooms`; local commands such as `sweep-stale` and `handoff` print their own output.
- **JSON envelope:** `{"ok": true, "mill": "<ver>", "id": "<req-uuid>", "result": ..., "sync": [...]}` on success; `{"ok": false, "code": "<class>", "refusal": "<reason>", "next": "<hint>"}` on refusal/error.
- **Mail budget:** hard cap `4096` chars (`MAIL_BODY_MAX`); soft pointer-first hint on stderr above `MILL_MAIL_WARN_CHARS` (default `1500`, `0` disables, `--allow-long` silences). See `docs/protocol/mail-budget.md`.
- **Structured handoff schema (`--handoff`):** requires `outcome:` (1-line status + SHA/PR pointer) and `claims:` (bullets with `path:line`, mill ID, or mill command evidence); optional `handoff:`, `constraints:`, `rationale:`, `next:`. See `docs/protocol/handoff.md`.

## Endpoints

- `POST /mill/v1` - authenticated JSON RPC endpoint for all desk verbs (bearer session token).
- `GET /ws/<desk>` - WebSocket backchannel for live seat presence and wake delivery.
- `GET /` - read-only Wall web UI for humans.

## Exit Behavior

| Exit Code | Meaning |
|---|---|
| `0` | Command succeeded (`ok: true`). |
| `1` | Office refusal, validation error (including `--handoff` check failure), or transport failure; one-line diagnostic on stderr + structured error JSON on stdout. |
| `2` | CLI argument / usage error (invalid flag or mutually exclusive options). |

## Shadow Classifiers

The office server (`mill wall`) runs two bundled `hybrid-classifier` candidates in **shadow mode** by default (fail-open, non-blocking, zero effect on routing, wakes, output, or exit codes):

| Classifier | Mode | Runs On | Log Path |
|---|---|---|---|
| `mill_topics` | shadow (ON by default) | new cards and new letters | `hc-shadow.jsonl` beside `config.toml` |
| `mill_wake` | shadow (ON by default) | letter wake outcomes and new letters | `hc-shadow.jsonl` beside `config.toml` |

Opt out with `mill wall --classifier-mode off` (Windows service: `mill-wall-svc --classifier-mode off`) or `AGENT_COORD_HC_SHADOW=off`.

## Key Environment Variables & Docs

- `MILL_MAIL_WARN_CHARS` (default `1500`): soft pointer-first mail warning threshold (`0` disables).
- `MILL_WAKE_COALESCE_SEC` (default `0`): wake coalescing window in seconds.
- `AGENT_COORD_HC_SHADOW` (default `shadow`): set `off` to disable shadow classifier logging.
- `AED_TELEMETRY_PATH`: Local CLI telemetry (default ON): each CLI invocation appends one local JSONL event to `${XDG_STATE_HOME:-~/.local/state}/aed/telemetry.jsonl` (Windows: `%LOCALAPPDATA%/aed/telemetry.jsonl`, else `~/.local/state/aed/telemetry.jsonl`). No network transmission. Set `AED_TELEMETRY_PATH=off` (also `0`, `false`, `none`) to disable, or set it to a file path to write elsewhere (first non-empty entry when separated by the OS path separator). Write failures are silent. Event fields: `ts`, `tool`, `tool_version`, `cmd`, `exit_code`, `duration_ms`, `shown_bytes`, `raw_bytes`, `agent`, `host`. The command field records only the command name, never its arguments; `agent` is `AED_AGENT`, else `MILL_DESK`, else empty.
- Shipped docs: `docs/JOIN.md`, `docs/HOST.md`, `docs/protocol/skill.md`, `docs/protocol/commands.md`, `docs/protocol/mail-budget.md`, `docs/protocol/handoff.md`, `docs/requirements/env-variables.md`.
- Contributors: `docs/dev/`.

## License

Apache-2.0; see [LICENSE](LICENSE).

Earlier releases are licensed under MIT; see [CHANGELOG](CHANGELOG.md).
