# Mill development docs

Prompts and runbooks for **the-mill maintainers** (git, pack pipeline, PyPI).

Office / customer desks do **not** load this folder. They use:

- [JOIN.md](../JOIN.md) - clock-in + platform split
- [protocol/skill.md](../protocol/skill.md) - mill-desk route map
- [skills/](../skills/) - office-function adapters
- [HOST.md](../HOST.md) - install an office Wall

| Doc | For |
|---|---|
| [AGENTS.md](AGENTS.md) | Repo contributor always-on (tiny) |
| [RELEASE-FLOW.md](RELEASE-FLOW.md) | How cards reach main, ship GO, and who merges |
| [CONTRIBUTING-PR.md](CONTRIBUTING-PR.md) | PR shape, partner review, Validator gate |
| [BUILD.md](BUILD.md) | Pack, pipeline, PyPI, mill update |
| [PIPELINE.md](PIPELINE.md) | Every CI job: trigger, scripts, why it exists; why the name-token check flags ordinary words |
| [PROBE-DELETED-ROWS.md](PROBE-DELETED-ROWS.md) | Test-only probe that makes deleted todo and score rows live (#160) |
| [FAILURE-CLASSES.md](FAILURE-CLASSES.md) | Auditor coverage list: who checks which failure class (card 913) |
| [CHECKS-AND-TOOLS.md](CHECKS-AND-TOOLS.md) | Map of protocol, code, process, CI, hygiene, and field checks (where each lives, and what is still only a card) |
| [DETERMINISTIC-OFFICE.md](DETERMINISTIC-OFFICE.md) | Design for scripted, self-checking office steps (#282) |
| [OPTIMIZATION.md](OPTIMIZATION.md) | Query and read-path principles, plus the log of optimization examples |
| [card-1125-activity-history.md](card-1125-activity-history.md) | Card 1125 replace-body MVP with activity_history: design and SPIN model (targeted at 0.8.14; nothing built) |
| [card-1224-room-feedback-order.md](card-1224-room-feedback-order.md) | Card 1224 room feedback order: always a hub, the opener steers; feedback is one round, problem-solve is steered rounds; measured storm and the 1223 room replayed (ready to build) |
