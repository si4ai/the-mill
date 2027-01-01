"""Card 936 / F228: CHANGELOG.md uses shared versioned releases, newest first."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHANGELOG = REPO / "CHANGELOG.md"

RELEASE_HEAD = re.compile(
    r"## (?P<version>\d+\.\d+\.\d+(?:\.\d+)?)(?:rc(?P<rc>\d+))? - (?P<date>\d{4}-\d{2}-\d{2})"
)
CATEGORIES = ("added", "changed", "fixed", "security")
PROVENANCE = (
    "rco security scan",
    "scan classifiers",
    "hc / hc-runtime",
    "shipped classifier bundles",
)
LEGACY_HISTORY = ("## New changes", "## Last changes")


def test_changelog_has_dated_releases_newest_first():
    text = CHANGELOG.read_text(encoding="utf-8")
    assert text.startswith("# Changelog\n"), "missing H1"
    parts = re.split(r"(?m)^(?=## )", text)
    assert parts[0].strip() == "# Changelog"
    heads = [part.splitlines()[0] for part in parts[1:]]
    legacy_start = next(
        (i for i, head in enumerate(heads) if head in LEGACY_HISTORY),
        len(heads),
    )
    releases = parts[1 : 1 + legacy_start]
    assert releases, "missing stamped release"
    # Historical versions predating the shared format remain below new releases.
    assert tuple(heads[legacy_start:]) in ((), LEGACY_HISTORY), heads

    versions = []
    dates = []
    for release in releases:
        lines = release.splitlines()
        head = RELEASE_HEAD.fullmatch(lines[0])
        assert head, f"unexpected changelog heading: {lines[0]}"
        version = [int(n) for n in head["version"].split(".")]
        version += [0] * (4 - len(version))
        rc = head["rc"]
        versions.append((*version, 1 if rc is None else 0, int(rc or 0)))
        dates.append(date.fromisoformat(head["date"]))

        sections = re.split(r"(?m)^(?=### )", release)
        assert all(not ln.strip() for ln in sections[0].splitlines()[1:])
        subheads = [section.splitlines()[0] for section in sections[1:]]
        expected = [f"### {name}" for name in CATEGORIES if f"### {name}" in subheads]
        assert expected, f"{lines[0]} has no changes"
        assert subheads == [*expected, "### security & provenance"], subheads
        for section in sections[1:-1]:
            body = [ln for ln in section.splitlines()[1:] if ln.strip()]
            assert body and all(ln.startswith("- ") and ln[2:].strip() for ln in body), section

        provenance = [ln for ln in sections[-1].splitlines()[1:] if ln.strip()]
        assert len(provenance) == len(PROVENANCE), provenance
        for label, line in zip(PROVENANCE, provenance):
            prefix = f"- **{label}:**"
            assert line.startswith(prefix) and line[len(prefix):].strip(), line

    assert versions == sorted(versions, reverse=True), "releases must be newest first"
    assert len(set(versions)) == len(versions), "duplicate release versions"
    assert dates == sorted(dates, reverse=True), "release dates must be newest first"
