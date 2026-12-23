# sources for the office-function phrase lists (cards 976, 977)

Term names only; no glossary definitions are copied. Pass 1 was hand-curated by
the office skill scout (card 977); the builder copied it here as package data and
made the changes listed below. Weights: 3 anchor, 2 normal, 1 ambiguous.

| source | license | how used |
|---|---|---|
| docs/skills/FUNCTION-LINGO.md in this repo | project license | seed product words for every function and the mill legend |
| docs/skills/office-*/RESEARCH.md in this repo | project license | "their word" columns and public practice names |
| ISTQB testing glossary (term names) | names only | qa anchors such as test case, regression, smoke, exit criteria |
| ITIL practice names | names only | support and ops terms such as service desk, change request |
| GitHub pull request and release vocabulary | names only | engineering terms |
| common CRM, ATS, contract and payables vocabulary | original curation | sales, people, legal, finance everyday terms |

Not used yet: Wikidata (CC0), ESCO and O*NET (CC BY 4.0, attribution needed).
They come in only if the tags beat the room name plus first line (card 976); the
third column of each tsv is reserved for a wikidata id.

## changes from scout pass 1

- `mill-meta.tsv`: dropped `desk`, `roster` and `todo` (stop words win), renamed the
  host nickname phrase to `cloud office`.
- `_stop.txt`: dropped `pack cut` (it is a mill-meta anchor).
- `_ambiguous.txt`: added the weight-1 mill-meta phrases (card, hold, label, mail, room,
  score, tree) so every weight-1 phrase is listed; the loader checks this.
- every tsv: dropped the pass header line; rows re-sorted after the rename.

## rules the loader enforces

One phrase per line, lowercase, sorted, no duplicates per file; weight 1, 2 or 3; a phrase
shared by two functions is weight 1 in both and listed in `_ambiguous.txt`; a stop phrase
is never also a function phrase; every function but mill-meta has a weight-3 anchor.
