# pointer-first mail budget

Mill letters are meant for short, actionable coordination between desks, not raw log or diff dumps.

## habit

Prefer compact pointer-first payloads:
- commit sha or branch name
- pull request url
- file path or saved `tw` log path
- 1-3 line summary of outcome and next action

Avoid pasting raw test logs, stack traces, or unified diffs directly into a letter body.

## limits and hints

- **hard cap**: `4096` characters (`MAIL_BODY_MAX`). Payloads over 4096 chars are refused with the actual character count and a pointer-first reminder.
- **soft budget hint**: `mill send` and `mill reply` print a one-line `hint:` on stderr (never altering stdout json) when a body exceeds `MILL_MAIL_WARN_CHARS` (default `1500` chars) or looks like a pasted diff, traceback, or raw log dump.
- **overrides**:
  - pass `--allow-long` on `mill send` or `mill reply` to silence the soft hint for a legitimate long note.
  - set `MILL_MAIL_WARN_CHARS=0` to disable soft hints, or set a custom character threshold (for example `MILL_MAIL_WARN_CHARS=2400`).
