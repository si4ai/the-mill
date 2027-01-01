# structured handoff contract

Desk-to-desk handoff letters (for example `builder -> validator`, `validator -> release`, `release -> gardener`) use a compact structured schema so the receiving desk gets outcome, verifiable evidence, constraints, and decision rationale in one read without re-discovering context.

## schema

```markdown
Handoff: <from-role> -> <to-role>
Outcome: <1-line status + pointer (commit sha, PR url, or release version)>
Claims:
- <verifiable claim> (path/to/file.py:10-25)
Constraints:
- <scope lock, non-goal, or invariant; or none>
Rationale:
- <key design trade-off or why alternative was rejected; or none>
Next: <concrete action expected from the receiving desk>
```

### required fields

- `Outcome:` non-empty single-line status with a pointer (commit SHA, PR URL, artifact path, or version).
- `Claims:` at least one bullet (`- ...`) citing verifiable file evidence in `path:line` or `path:start-end` form.

### optional fields

- `Handoff:` `<from-role> -> <to-role>` header.
- `Constraints:` explicit boundaries or invariants (defaults to `none`).
- `Rationale:` decision rationale to prevent downstream reversals (defaults to `none`).
- `Next:` concrete next step for the receiving desk.

Keep handoff letters compact and pointer-first so they stay within the `1500`-char soft mail budget (`4096`-char hard cap; see `docs/protocol/mail-budget.md`).

## CLI usage

Print a ready-to-fill template:

```bash
mill handoff --template --from-role builder --to-role validator
```

Render a structured handoff body from flags (pipe directly to `mill send` or `mill reply`):

```bash
mill handoff --from-role builder --to-role validator \
  --outcome "PR #42 ready for pass (abc1234)" \
  --claim "Added stale sweep (agent_coord/server/records/stale_sweep.py:1-120)" \
  --constraint "No schema or index changes" \
  --rationale "Reused cmd_unclaim (T4) and mill_hold_release_other (H5)" \
  --next "Run validator pass on PR #42"
```

Validate a draft file locally or enforce on send/reply:

```bash
mill handoff --check handoff.md
mill send desk validator --body-file handoff.md --handoff
mill reply 1234 --body-file handoff.md --handoff
```
