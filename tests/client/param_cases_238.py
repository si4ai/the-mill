"""Bad-value cases for every book command and argument (#238).

Each (command, dest) has a kind. The kind picks the cases: missing, empty,
unknown name, bad enum, bad format, over length. Empty is only a case for a
required argument: on an optional one it means the default. The SQL runner
(tests/server/records/test_param_matrix_sql_238.py) runs each case against a
throwaway book and expects a plain refusal, a nonzero exit, and nothing
stored, on that one call. Known gaps are in param_gaps_238.GAPS.
"""
from __future__ import annotations

import argparse

P = "c238"
LONG_NAME = "n" * 600
LONG_TEXT = "t" * 100_000
UNKNOWN = "zz238-nope"

# Base argv per book command. The runner fills placeholders per case:
#   {P} project  {N} open need  {N_CLAIMED} need this desk claimed
#   {N_PARKED} parked need  {NEWN} unused need name  {RES} unused resource
#   {HELD} resource this desk holds  {MAIL} letter to this desk
#   {ME} this desk  {PEER} another desk  {TID} todo id  {TID_LBL} todo id with {LBL}
#   {LBL} live label  {BODY} body file
BOOK = {
    "hold": ["{RES}"],
    "drop": ["{HELD}", "--key", "{KEY}"],
    "send": ["--to-desk", "{PEER}", "--body-file", "{BODY}"],
    "reply": ["{MAIL}", "--body-file", "{BODY}"],
    "mail-thread": ["{MAIL}"],
    "mark": ["{MAIL}"],
    "trail": ["todo:{TID}"],
    "inbox": [],
    "connected": ["{P}"],
    "todo": ["{P}"],
    "create todo": ["{P}", "{NEWN}"],
    "claim": ["{P}", "{N}"],
    "unclaim": ["{P}", "{N_CLAIMED}"],
    "park": ["{P}", "{N}"],
    "unpark": ["{P}", "{N_PARKED}", "--parent-type", "todo", "--parent-id", "{TID}"],
    "assign": ["{P}", "{N}", "{PEER}"],
    "pass": ["{P}", "{N_CLAIMED}"],
    "label": ["todo", "{TID}", "{LBL}"],
    "unlabel": ["todo", "{TID_LBL}", "{LBL}"],
    "watch": ["todo", "{TID}"],
    "add": ["todo:{TID}"],
    "remove": ["todo:{TID}"],
    "score": ["{P}", "c238-kpi"],
    "delete": ["{DEL}", "--yes"],
    "restore": ["{TRASHED_LABEL}", "--yes"],
}

KIND = {
    ("hold", "resource"): "newname",
    ("hold", "label"): "labels",
    ("drop", "label"): "labels",
    ("send", "label"): "labels",
    ("reply", "label"): "labels",
    ("mail-thread", "label"): "labels",
    ("inbox", "label"): "labels",
    ("connected", "label"): "labels",
    ("todo", "label"): "labels",
    ("create todo", "label"): "labels",
    ("claim", "label"): "labels",
    ("unclaim", "label"): "labels",
    ("park", "label"): "labels",
    ("unpark", "label"): "labels",
    ("assign", "label"): "labels",
    ("pass", "label"): "labels",
    ("score", "label"): "labels",
    ("hold", "group_by"): "enum", ("inbox", "group_by"): "enum", ("todo", "group_by"): "enum",
    ("drop", "resource"): "name",
    # Card 1267: the release key is opaque; a wrong one is refused with the hold unchanged.
    ("hold", "key"): "uncapped", ("drop", "key"): "uncapped",
    ("send", "to_desk"): "name", ("send", "body_file"): "name",
    ("send", "roster"): "name", ("send", "name"): "newname", ("send", "to"): "name",
    ("send", "copy_desk"): "name", ("send", "turn"): "text",
    ("reply", "turn"): "text",
    ("reply", "mail_id"): "id",
    ("reply", "to_desk"): "name", ("reply", "body_file"): "name",
    ("reply", "roster"): "name",
    ("mail-thread", "mail_id"): "name", ("mail-thread", "after"): "int",
    ("mark", "ids"): "id",
    ("trail", "node"): "name", ("trail", "label"): "name",
    ("inbox", "limit"): "int", ("inbox", "page"): "int", ("mail-thread", "page"): "int",
    ("connected", "project"): "name", ("connected", "limit"): "int",
    ("todo", "project"): "name", ("todo", "need"): "name", ("todo", "status"): "enum",
    ("todo", "find"): "text", ("todo", "page"): "int",
    ("create todo", "project"): "name", ("create todo", "need"): "newname",
    ("create todo", "detail"): "text", ("create todo", "detail_file"): "name",
    ("create todo", "status"): "enum", ("create todo", "parent_type"): "enum",
    ("create todo", "parent_id"): "id",
    # Card 1125: the card's own fields ride todo ROSTER NEED.
    ("todo", "eta"): "eta", ("todo", "progress"): "text", ("todo", "done_when"): "text",
    ("claim", "project"): "name", ("claim", "need"): "name",
    ("claim", "eta"): "eta", ("claim", "msg"): "text",
    ("unclaim", "project"): "name", ("unclaim", "need"): "name",
    ("park", "project"): "name", ("park", "need"): "name",
    ("unpark", "project"): "name", ("unpark", "need"): "name",
    ("unpark", "parent_type"): "enum", ("unpark", "parent_id"): "id",
    ("assign", "project"): "name", ("assign", "need"): "name", ("assign", "desk"): "name",
    ("pass", "project"): "name", ("pass", "need"): "name", ("pass", "evidence"): "uncapped",
    ("create todo", "done_when"): "text",
    ("label", "type"): "enum", ("label", "id"): "cardref", ("label", "label"): "newname",  # high trust creates on first use
    ("label", "ord"): "int",
    ("unlabel", "type"): "enum", ("unlabel", "id"): "cardref",
    ("unlabel", "label"): "name",
    ("watch", "type"): "enum", ("watch", "target"): "cardref", ("watch", "hint"): "text",
    ("add", "kind"): "target", ("add", "group"): "name", ("add", "desks"): "name", ("add", "hint"): "text",
    ("remove", "kind"): "target", ("remove", "group"): "name", ("remove", "desks"): "name",
    ("score", "project"): "name", ("score", "name"): "name", ("score", "value"): "int",
    ("score", "target"): "int", ("score", "note"): "text",
    ("score", "better"): "enum", ("score", "unit"): "text", ("score", "limit"): "int",
    ("score", "at"): "text",
    ("connected", "desk"): "name", ("connected", "since"): "text", ("connected", "page"): "int", ("connected", "run"): "name",
    ("delete", "kind"): "enum", ("delete", "slug"): "name",
    ("restore", "kind"): "enum", ("restore", "slug"): "name",
    ("purge", "kind"): "enum", ("purge", "slug"): "name",
    ("hold", "output_format"): "enum",  # card 1664: --format md|json
    ("drop", "output_format"): "enum",  # card 1664: --format md|json
    ("send", "output_format"): "enum",  # card 1664: --format md|json
    ("reply", "output_format"): "enum",  # card 1664: --format md|json
    ("mail-thread", "output_format"): "enum",  # card 1664: --format md|json
    ("mark", "output_format"): "enum",  # card 1664: --format md|json
    ("trail", "output_format"): "enum",  # card 1664: --format md|json
    ("inbox", "output_format"): "enum",  # card 1664: --format md|json
    ("connected", "output_format"): "enum",  # card 1664: --format md|json
    ("todo", "output_format"): "enum",  # card 1664: --format md|json
    ("create todo", "output_format"): "enum",  # card 1664: --format md|json
    ("claim", "output_format"): "enum",  # card 1664: --format md|json
    ("unclaim", "output_format"): "enum",  # card 1664: --format md|json
    ("park", "output_format"): "enum",  # card 1664: --format md|json
    ("unpark", "output_format"): "enum",  # card 1664: --format md|json
    ("assign", "output_format"): "enum",  # card 1664: --format md|json
    ("pass", "output_format"): "enum",  # card 1664: --format md|json
    ("label", "output_format"): "enum",  # card 1664: --format md|json
    ("unlabel", "output_format"): "enum",  # card 1664: --format md|json
    ("watch", "output_format"): "enum",  # card 1664: --format md|json
    ("add", "output_format"): "enum",  # card 1664: --format md|json
    ("remove", "output_format"): "enum",  # card 1664: --format md|json
    ("score", "output_format"): "enum",  # card 1664: --format md|json
    ("delete", "output_format"): "enum",  # card 1664: --format md|json
    ("restore", "output_format"): "enum",  # card 1664: --format md|json
}

CASES = {
    "name": ("missing", "empty", "unknown", "over_length"),
    "newname": ("missing", "empty", "over_length"),
    "id": ("missing", "empty", "unknown", "bad_format"),
    # a todo by number or ROSTER/NEED (#274)
    "cardref": ("missing", "empty", "unknown", "unknown_name", "bad_format", "over_length"),
    "target": ("missing", "empty", "unknown", "bad_format", "bad_enum"),
    "int": ("missing", "empty", "bad_format"),
    "enum": ("missing", "empty", "bad_enum"),
    "text": ("missing", "over_length"),
    # card 1207: pass evidence is todo.meta.evidence, a JSON key with no length cap (the owner, 2026-11-13).
    "uncapped": ("missing",),
    "json": ("missing", "bad_format", "over_length"),
    "eta": ("missing", "bad_format", "over_length"),
    # Card 1233: --label is optional and repeatable. A bare flag is a parse refusal.
    # An unknown name warns and the write still happens, so it is not a refusal case.
    "labels": ("missing",),
}


def bad_value(kind: str, case: str) -> str:
    if case == "over_length":
        return LONG_TEXT if kind in ("text", "json", "eta") else LONG_NAME
    if case == "bad_format":
        return {"json": "[not json", "eta": "soonish238"}.get(kind, "abc")
    if kind == "target" and case in ("unknown", "bad_format", "bad_enum"):
        # add/remove TYPE:ID (#265): a bare id, an unknown kind, an unknown id.
        return {"unknown": "todo:987654321", "bad_format": "987654321", "bad_enum": "bogus238:5"}[case]
    if case == "unknown_name":
        return "%s/%s" % (P, UNKNOWN)
    if case == "unknown":
        return "987654321" if kind in ("id", "cardref") else UNKNOWN
    if case == "bad_enum":
        return "bogus238"
    return ""


def actions(parser: argparse.ArgumentParser, command: str) -> list[argparse.Action]:
    sub = parser
    for word in command.split():
        sp = [a for a in sub._actions if isinstance(a, argparse._SubParsersAction)][0]
        sub = sp.choices[word]
    return [a for a in sub._actions if not isinstance(a, argparse._SubParsersAction) and a.dest != "help"]


_SWITCH = (argparse._StoreTrueAction, argparse._StoreFalseAction, argparse._StoreConstAction)


def unclassified(parser: argparse.ArgumentParser) -> list[str]:
    """Book-command arguments with no kind. Must stay empty."""
    out = []
    for command in BOOK:
        for act in actions(parser, command):
            if act.dest in ("office", "sender_desk") or isinstance(act, _SWITCH):
                continue
            if (command, act.dest) not in KIND:
                out.append("%s %s" % (command, act.dest))
    return out


def _lead(base: list[str]) -> list[str]:
    lead: list[str] = []
    for w in base:
        if w.startswith("--"):
            break
        lead.append(w)
    return lead


def _strip_flag(base: list[str], flags: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for w in base:
        if skip:
            skip = False
            continue
        if w in flags:
            skip = True
            continue
        out.append(w)
    return out


def build_cases(parser: argparse.ArgumentParser) -> list[tuple[str, str, str, list[str]]]:
    """(command, dest, case, argv template)."""
    out: list[tuple[str, str, str, list[str]]] = []
    for command, base in BOOK.items():
        acts = actions(parser, command)
        pos = [a for a in acts if not a.option_strings]
        seen: set[tuple[str, str]] = set()
        for act in acts:
            kind = KIND.get((command, act.dest))
            if act.dest == "office" or kind is None or isinstance(act, _SWITCH):
                continue
            for case in CASES[kind]:
                if (act.dest, case) in seen:
                    continue
                # An explicit empty value on an optional argument means its default.
                if case == "empty" and (act.option_strings or act.nargs in ("?", "*")):
                    continue
                if act.option_strings:
                    longs = [f for f in act.option_strings if f.startswith("--")]
                    flag = longs[-1] if longs else act.option_strings[0]
                    argv = _strip_flag(base, act.option_strings)
                    argv = argv + ([flag] if case == "missing" else [flag, bad_value(kind, case)])
                else:
                    idx = pos.index(act)
                    lead = _lead(base)
                    rest = base[len(lead):]
                    if case == "missing":
                        if act.nargs in ("?", "*") or idx >= len(lead):
                            continue
                        argv = lead[:idx] + rest
                    else:
                        filled = list(lead) + [""] * max(0, idx + 1 - len(lead))
                        filled[idx] = bad_value(kind, case)
                        argv = filled + rest
                seen.add((act.dest, case))
                out.append((command, act.dest, case, argv))
    return out


def case_id(command: str, dest: str, case: str) -> str:
    return "%s %s %s" % (command, dest, case)
