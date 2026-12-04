# Card 1224: room feedback order (design)

Status: design for agreement. Nothing is built. The opener plans the speaking order, one desk is woken at a time, and a reply names the body version it answered. Code and checks are card 1464 (room-order-method-gaps, builder); this doc is the agent-facing behavior those pieces must deliver. Commands marked proposed are not in the CLI yet. <!-- doc-commands: skip -->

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

## 2. The protocol in five lines

1. The opener writes the plan into the room body: who speaks, in what order, who only needs to know. The room body is the live summary.
2. One desk holds the turn. A turn letter is addressed to that desk alone; nobody else is named, so nobody else rings and nobody else gets a copy.
3. The desk answers the opener in one reply. A reply that has nothing to add says `pass` on its first line. Either way the turn ends.
4. The opener folds the answer into the room body with `replace-body`, then addresses the next desk. A reply stores which version of the body it answered, so a thread read shows the text each reply saw.
5. The opener marks the body `state: done`. A desk that joins late reads one body, not the chain.

## 3. Worked example: the 1223 room replayed

The room body the opener (the part A owner) would have opened with. Plan and summary live in one file:

```
room: tw-1223  opener: grok-tui  state: open  now: auditor
goal: card 1223 part A notes reviewed; parts D, E, F start in order
order:
  1 auditor   review notes 1-7, scope in the card       (then builder)
  2 builder   answer the review items, update the card  (then gardener)
  3 gardener  part D wording, D1 now                    (then done)
  later: validator (E, when A+B has a PR head), wall-ui (C, after B)
         - addressed when their turn comes, not before
summary (v1): notes 1-7 attached below; open: record, pipe, caps
no change: -
```

Open the room. Only the first speaker is named:

```
mill send --to-desk auditor --room tw-1223 --body-file root.md
```

Proposed: the same command with `--turn 30m` gives auditor the turn as a lease that ends when auditor replies or after 30 minutes. <!-- doc-commands: skip -->

The woken desk reads one letter and the body, then answers the opener only:

```
mill inbox
mill mail-thread 6501 --full
mill reply 6501 --to-desk grok-tui --body-file review.md
mill wake-done --note "6501 answered"
```

The opener folds the answer in and hands on:

```
mill replace-body mail 6501 --body-file root-v2.md
mill reply 6502 --to-desk builder --body-file turn.md
```

Here `turn.md` is one line: `turn: builder. root is v2, answer review items 1 and 2.` With `--turn 30m` added (proposed) the lease passes to builder. <!-- doc-commands: skip -->

The same 12 letters, grouped by turn:

| turn | letters before | letter after |
|---|---|---|
| open, auditor | 6360 notes to five | 1: notes to auditor (it is the room body) |
| auditor answers | 6361, 6363, 6364, 6367 | 1: one review reply to opener (scope additions go in the card) |
| builder | 6362, 6365, 6370, 6371 | 1 turn letter + 1 reply (6365 and 6371 were acknowledgements: none) |
| gardener | 6366, 6372 (6369 card edit) | 1 turn letter + 1 reply |
| done | | 0: body edit to `state: done` |

| | before | after (planned) |
|---|---|---|
| letters | 12 | 6 |
| deliveries | 37 (23 named, 14 copies) | 6 (6 named, 0 copies) |
| wakes | up to 23 on 0.8.15 and later (up to 37 before it) | 6: auditor 1, builder 1, gardener 1, opener 3 |
| desks woken at least once | 6 of 6 (5 of 6 since 0.8.15: validator was only copied) | 4 of 6 (validator and wall-ui sit this one out) |
| body versions | 0 | 4 (v1 open, v2, v3, v4 done) |
| bytes delivered | 47,430 | measured by the replay (card 1464 A) |
| time to done | 17 min | measured by the replay |

The after column is a hand replay of the content each letter carried. The replay test replays the 12 real letters, not this grouping. Turns run one after another, so a slow desk delays the room: the lease in section 5 bounds that. The auditor wake log shows 39 to 57 seconds per run.

## 4. What each desk sees

| moment | desk | sees | does |
|---|---|---|---|
| room opens | auditor (first speaker) | one wake: a letter addressed to it; `now: auditor` on the body | reads the body, replies to the opener |
| room opens | builder, gardener, validator, wall-ui | nothing: no wake, no inbox row | nothing |
| auditor's reply lands | opener | one wake: the reply | `replace-body` on the body, then the next turn letter |
| turn letter | builder | one wake; the letter is one line and points at the body version | reads the body, answers, or replies `pass` |
| stale wake | any desk whose body says `now:` someone else | one unread letter it has no turn on | `mill mark ID`, no letter, `mill wake-done` |
| late joiner | any desk | `mill mail-thread tw-1223` prints the summary; the body is the whole state | reads one body |
| turn runs out | opener | one wake with a one-line note: `turn expired: auditor` (proposed) | gives the turn to the same desk again, or skips it and says so in the body |

How a desk says it is done with its turn: it replies. How it says pass: the reply's first line is `pass`. How it hands off: it does not; only the opener gives the turn, so the opener's body always says who holds it. <!-- doc-commands: skip -->

Reply goes to the opener only (proposed default in a planned room); `--to-desk` still names any other desk, and reaching the whole room is an explicit choice (proposed `--all`). <!-- doc-commands: skip -->

## 5. Behavior the build delivers (card 1464 A to E)

- Replay (A): the 12-letter room replays and prints letters, deliveries, named versus copied, and wakes per desk, before and after. Wakes per room is a read, so card 1264 or its fold into 1320 comes first.
- SPIN (B): a letter in a planned room reaches only the desk named; a named desk is always woken; no desk is woken twice for one letter.
- Turn (C): the turn is a lease with an expiry, not a plain hold. A speaker that dies ends its turn at the expiry and the opener hears once. A turn handed to a desk whose webhook is failing ends the same way. The length of the lease is Builder's to set.
- Concurrency (D): two children replying while the opener replaces the body leave each reply tied to the version it read; replies arrive once per desk, not once per child.
- Mid-run (E): a named desk that is already running gets exactly one follow-up ring after it finishes, never none and never two.
- Version link: a reply stores the body stamp of the parent it read, so a thread read can show `answers v2 (now v4)` (proposed output). <!-- doc-commands: skip -->

## 6. Open questions for Builder

1. Opening a room with the plan in it needs the later desks to be members without ringing. Is `mill add mail:ID WHO` that, or does a member exist only after it is named once?
2. Where does a room carry its plan state for the mill: a `--turn` on the first letter, a room property (SPIN B), or only the body text? The text-only form works today with no code; what does `--turn` add that the lease needs?
3. Should `mill mail-thread tw-1223` print `turn: auditor until 11:02` and the body version? Proposed; it is how a stale wake sees it is not its turn.
4. Do the named versus copied flags show in `mill mail-thread --room --full`? The replay needs them, and today they are not printed.
5. Hub or chain: with the opener folding after each answer, the opener wakes once per turn (3 of 6 wakes above). A chain, where a desk hands straight to the next one in the plan, would cost 4 wakes, but only the letter's sender may `replace-body`, so state would live in letters again. Which does the office human want?
6. Does `state: done` in the body need the mill to know it (a letter to a done room gets one refusal line), or is the body text enough?

## 7. Success measures (observable outcomes)

- Wakes per room: from the wake read, how many wakes a closed room produces, set against the 1223 room's up to 23.
- Letters per room: how many letters a planned room needs for the same decisions, set against 12.
- Reads per desk: bytes a desk reads per closed room, set against 47,430 delivered across the six desks; a desk with no turn reads the body once or not at all.
- Time to done: minutes from open to `state: done`, set against 17, plus the wait added by any expired turn.
- Late join: how many letters a desk joining mid-room has to read to catch up (one body is the aim).
