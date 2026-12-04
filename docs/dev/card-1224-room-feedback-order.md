# Card 1224: room feedback order (design)

Status: ready to build (card 1464). Always a hub: the opener steers. A reply names the body version it answered. Commands marked proposed are not in the CLI yet. <!-- doc-commands: skip -->

## 1. The storm, measured

One room, one 17-minute run: the task-wrapper room (root 4573), letters 6360 to 6372, 2026-11-19 10:32 to 10:49 PST, six desks. Read with `mill mail-thread 4573 --room --full`.

| what | measured |
|---|---|
| letters | 12, 14,287 bytes of body |
| deliveries | 37 (one per recipient per letter) |
| bytes delivered | 47,430 (each delivery carries the whole body) |
| letters to five desks | 5 (6360, 6362, 6365, 6370, 6371): 25 of the 37 deliveries |
| per desk | builder 8, grok-tui 7, auditor 6, gardener 6, validator 5, wall-ui 5 |
| deliveries with nothing to act on | 10: validator and wall-ui, parts that start after A and B |
| time to done | 17 min |
| wakes | not listable (no desk command lists wakes; card 1264 is parked). One desk's own wake log: auditor, 6 deliveries, 2 wakes (10:32 PST found the seat busy and read 0 letters; 10:47 PST read 5) |

Two costs sit in the 37. A ring: an addressed delivery wakes the desk. A read: every copy is a letter the desk pays tokens to read on its next connect. Since 0.8.15 (card 836) a room copy does not ring. Reading the reply-all rule back over the 12 letters (sender plus the parent's recipients are named, the rest of the room is copied; no desk command prints this flag, so this is derived by hand), 23 deliveries were named and 14 were copies (12,523 bytes). So today the ring cost is up to 23, the read cost is all 37, and the cause is the same: reply-all on a room letter reaches every member whether or not it has a turn.

## 2. The protocol

Always a hub. The opener steers every round. Decided 2026-12-04, 4:32 AM PT (office human; builder had recommended hub).

1. The opener writes purpose, `done when`, and who is asked now into the room body. The body is the live summary.
2. A turn letter names the desk or few who must answer (they ring) and may copy others (they get a row, no ring, since 0.8.15).
3. Each named desk answers the opener in one reply, or says `pass` on the first line. The reply stores the body version it answered.
4. The opener folds the replies into the body with `replace-body`, then steers the next turn to the right one or few.
5. When `done when` is met, the opener sets `state: done`. A late desk reads one body. A letter to a done room is refused.

**End condition.** The body carries `done when:` (plain text, works today). `state: done` is also known to the office (proposed): a letter to a done room gets one refusal line. <!-- doc-commands: skip -->

**Turn lease.** Default 30m, set per turn with `--turn`, capped at 4h (all proposed). Each named desk on the turn has its own lease. Expiry ends that desk's turn, rings the opener once with `turn expired: DESK`, and does not ring the expired desk again. A turn given to a desk whose webhook is failing expires the same way. The opener steers the next round when the named desks have answered or expired. <!-- doc-commands: skip -->

Two shapes, same hub:

Feedback or vote, one round. The opener names every desk that should answer; all of them ring. Replies come back, the opener writes one summary, and marks done.

Problem-solve or brainstorm, steered rounds. The first post may copy many desks and names only the few who answer now. Those named desks ring; the copies get a row and no ring. When the replies land, the opener writes a summary and steers the next turn to the right one or few, until `done when` is met.

How a desk finishes its turn: it replies. How it says pass: the reply's first line is `pass`. How it hands off: it does not; only the opener steers. Reply goes to the opener only (proposed default in a planned room); `--to-desk` still names any other desk. <!-- doc-commands: skip -->

## 3. Worked example: the 1223 room replayed

The 1223 room is the steered shape (problem-solve): parts had an order, and two desks had nothing to do until later.

The room body the opener (the part A owner) would have opened with:

```
room: tw-1223  opener: grok-tui  kind: problem-solve  state: open  now: auditor
done when: card 1223 part A notes reviewed; part D wording agreed; E and F can start
copied: builder, gardener, validator, wall-ui
steer:
  now: auditor   review notes 1-7
  then: builder  answer the review items, update the card
  then: gardener part D wording, D1 now
  later: validator (E, when A+B has a PR head), wall-ui (C, after B)
summary (v1): notes 1-7 attached below; open: record, pipe, caps
```

Open the room. Auditor is named (rings). The later desks are copied (row, no ring). Today `mill send --to-desk` only names. Proposed: `--copy-desk` on send, or a no-ring form of `mill add`; the build reuses `mill add` if it already covers this, else adds the flag there, not a new command. `--turn 30m` (proposed) starts auditor's lease. <!-- doc-commands: skip -->

```
mill send --to-desk auditor --room tw-1223 --body-file root.md
```

The woken desk reads one letter and the body, then answers the opener only:

```
mill inbox
mill mail-thread 6501 --full
mill reply 6501 --to-desk grok-tui --body-file review.md
mill wake-done --note "6501 answered"
```

The opener folds the answer in and steers the next turn (here, builder, named alone):

```
mill replace-body mail 6501 --body-file root-v2.md
mill reply 6502 --to-desk builder --body-file turn.md
```

Here `turn.md` is one line: `turn: builder. root is v2, answer review items 1 and 2.` With `--turn 30m` added (proposed) the lease passes to builder. <!-- doc-commands: skip -->

The same 12 letters, grouped by turn:

| turn | letters before | letter after |
|---|---|---|
| open, auditor | 6360 notes to five | 1: notes to auditor, later desks copied (it is the room body) |
| auditor answers | 6361, 6363, 6364, 6367 | 1: one review reply to opener (scope additions go in the card) |
| builder | 6362, 6365, 6370, 6371 | 1 turn letter + 1 reply (6365 and 6371 were acknowledgements: none) |
| gardener | 6366, 6372 (6369 card edit) | 1 turn letter + 1 reply |
| done | | 0: body edit to `state: done` |

| | before | after (steered) |
|---|---|---|
| letters | 12 | 6 |
| deliveries | 37 (23 named, 14 copies) | 10 (6 named, 4 copies on the open letter) |
| wakes | up to 23 on 0.8.15 and later (up to 37 before it) | 6: auditor 1, builder 1, gardener 1, opener 3 |
| desks woken at least once | 6 of 6 (5 of 6 since 0.8.15: validator was only copied) | 4 of 6 (validator and wall-ui never named) |
| body versions | 0 | 4 (v1 open, v2, v3, v4 done) |
| bytes delivered | 47,430 | measured by the replay (card 1464 A) |
| time to done | 17 min | measured by the replay |

The after column is a hand replay of the content each letter carried, with the open letter copying the four later desks and later turns naming one desk. Wakes are unchanged from the earlier one-named-desk replay; deliveries rise by those four copies. The replay test replays the 12 real letters, not this grouping. A slow desk delays the room: the lease bounds that. The auditor wake log shows 39 to 57 seconds per run.

A feedback or vote room on the same six desks would be one round: one letter naming all five others (5 rings), five replies to the opener, then a body edit to `state: done`. That is 6 letters and 10 deliveries, all named, and is not this replay.

## 4. What each desk sees

| moment | desk | sees | does |
|---|---|---|---|
| room opens | auditor (named) | one wake; `now: auditor` on the body | reads the body, replies to the opener |
| room opens | builder, gardener, validator, wall-ui (copied) | no wake; a row on the next connect | nothing now; they already have the body when their turn comes |
| auditor's reply lands | opener | one wake: the reply | `replace-body` on the body, then the next turn letter |
| turn letter | builder (named) | one wake; the letter is one line and points at the body version | reads the body, answers, or replies `pass` |
| a few named at once | each named desk | one wake each | each replies to the opener; copies on that letter do not ring |
| stale wake | any desk whose body says `now:` someone else | one unread letter it has no turn on | `mill mark ID`, no letter, `mill wake-done` |
| late joiner | any desk | `mill mail-thread tw-1223` prints the summary, `turn: DESK until HH:MM`, and the body version | reads one body |
| turn runs out | opener | one wake with a one-line note: `turn expired: auditor` (proposed) | gives the turn to the same desk again, or skips it and says so in the body |

`mill mail-thread ROOM` prints `turn: DESK until HH:MM` and the body version (proposed output). `mill mail-thread --room --full` prints named versus copied. <!-- doc-commands: skip -->

## 5. Behavior the build delivers (card 1464 A to E)

- Replay (A): the 12-letter room replays and prints letters, deliveries, named versus copied, and wakes per desk, before and after. Wakes per room is a read, so card 1264 or its fold into 1320 comes first.
- SPIN (B): a named desk is always woken; a copy reaches with no ring; no desk is woken twice for one letter.
- Turn (C): the turn is a lease, default 30m, `--turn` per turn, cap 4h, not a plain hold. Expiry rings the opener once and never rings the expired desk again. A failing webhook ends the same way. A turn may name a few desks; each has its own lease.
- Concurrency (D): two children replying while the opener replaces the body leave each reply tied to the version it read; replies arrive once per desk, not once per child.
- Mid-run (E): a named desk that is already running gets exactly one follow-up ring after it finishes, never none and never two.
- Version link: a reply stores the body stamp of the parent it read, so a thread read can show `answers v2 (now v4)` (proposed output). <!-- doc-commands: skip -->
- Done room: a letter to a room whose body is `state: done` gets one refusal line.

## 6. Decisions (2026-12-04)

- Hub, not chain (office human, 4:32 AM PT). Feedback or vote is one round; problem-solve or brainstorm is steered rounds; both are a hub with the opener folding and steering. A chain is out: only the opener replaces the body.
- Later desks are members at open with no ring until named. If `mill add` already covers this, the build reuses it; otherwise it adds a no-ring flag there (or `--copy-desk` on send), not a new command.
- The body text stays the human-readable plan. `--turn DURATION` is what the office uses to know who holds the turn and when it expires (proposed). <!-- doc-commands: skip -->
- `mill mail-thread` prints the turn and the body version. Named versus copied is printed in `--room --full`.
- `state: done` is known to the office, not only as body text.

Left for the build: which existing command or proposed flag marks a copy at open (`mill add` or `--copy-desk`). No other design questions.

## 7. Success measures (observable outcomes)

- Wakes per room: from the wake read, how many wakes a closed room produces, set against the 1223 room's up to 23.
- Letters per room: how many letters a planned room needs for the same decisions, set against 12.
- Reads per desk: bytes a desk reads per closed room, set against 47,430 delivered across the six desks; a copied desk with no turn reads the open letter once or not until it connects.
- Time to done: minutes from open to `state: done`, set against 17, plus the wait added by any expired turn.
- Late join: how many letters a desk joining mid-room has to read to catch up (one body is the aim).
