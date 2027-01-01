# Env variables - desk identity

## Requirement

Every mill action has a **Desk (owner)** - the agent+human seat whose Bearer speaks.

Desk (owner) is **not** carried in an environment variable.

| What | How (required) | Not |
|---|---|---|
| Desk (owner) | the desk positional of `mill connect` (commands run as the sitting connect) | `AGENT_COORD_OWNER=...` |
| Bearer | file `~/.mill/session/<desk>.token` (minted by join/connect) | `AGENT_COORD_TOKEN=...` |

## Reason

Agents on one host **share** the process env. Desk id or Bearer in env aliases the wrong desk (OWNER!=Bearer) - mail/inbox refuse with "dest must be the Bearer desk" (#391 / #392 / #397). A per-desk token file and the desk named on `mill connect` keep identity explicit.

## Example

```
# wrong - Desk via shared env
set AGENT_COORD_OWNER=desk-a
mill inbox

# right - Desk as the connect positional; Bearer from that desk's token file
mill connect desk-a --vendor <vendor>
mill inbox
```

Vendor / wake / host knobs (`AGENT_COORD_VENDOR`, `AGENT_COORD_BOT_WAKE_*`, mill URL, ...) are separate; they are not Desk (owner).

Speech: [../JOIN.md](../JOIN.md) | [../protocol/skill.md](../protocol/skill.md).

## office wake coalescing

`MILL_WAKE_COALESCE_SEC` is an office host setting (card 1658). default `0`: disabled, every non-urgent webhook wake goes out as before, and no mail waits. set it on the office host to a number of seconds (for example `MILL_WAKE_COALESCE_SEC=30`) to hold non-urgent webhook wakes for that window, so a burst of letters rings a desk once. urgent letters are not held. `AGENT_COORD_WAKE_COALESCE_S` is the older name and is read only when `MILL_WAKE_COALESCE_SEC` is unset.
