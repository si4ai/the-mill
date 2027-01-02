# -*- coding: utf-8 -*-
"""pinned wall assets are cached for a year: changed content needs a new pin (#799).

The baseline is checked in, so this test needs no git history, tags or network.
After changing a pinned asset, bump every ?v= reference to it, then run:
  python tests/wall/test_wall_cache_pins.py --update
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).resolve().parent / "cache_pins.json"
SOURCES = {".html", ".js", ".mjs", ".css", ".svg", ".json", ".webmanifest"}
TEXT = SOURCES | {".md", ".txt"}
REFERENCE = re.compile(
    r"""(?P<quote>["'`])(?P<url>[^"'`\s<>?]+)\?v=(?P<pin>[^"'`\s<>&#]*)(?P=quote)"""
)
PIN = re.compile(r"[A-Za-z0-9._-]{1,64}")
COUNTER = re.compile("w" + r"ow(\d+)")

AssetMap = dict[str, Any]


def _resolve(web: Path, url: str) -> Path | None:
    """Resolve a URL in the same order as the server's static index."""
    wall = web / "wall_ui"
    default, components, lib, static = wall / "default", wall / "components", wall / "lib", web / "static"
    rel = url.lstrip("/")
    if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
        return None
    if "/" in rel:
        roots = [lib] if rel.startswith("lib/") else []
        candidates = [(root, rel[len("lib/"):]) for root in roots]
        candidates += [(root, rel) for root in (default, components, lib, static)]
    else:
        candidates = [(root, rel) for root in (static, default, components, lib)]
    for root, name in candidates:
        path = root / name
        if path.is_file():
            return path
    return None


def snapshot(repo: Path = REPO) -> AssetMap:
    web = repo / "agent_coord" / "web"
    assets: AssetMap = {}
    for source in sorted(web.rglob("*")):
        if not source.is_file() or source.suffix not in SOURCES or "node_modules" in source.parts:
            continue
        text = source.read_bytes().decode("utf-8")
        src = source.relative_to(repo).as_posix()
        for n, line in enumerate(text.splitlines(), 1):
            if "?v=" not in line:
                continue
            matches = list(REFERENCE.finditer(line))
            # historical comment naming an old pin; it does not load an asset.
            if len(matches) != line.count("?v=") and not (
                not matches and line.lstrip().startswith(("*", "//", "/*", "<!--"))
            ):
                raise AssertionError(f"{src}:{n}: unrecognized Wall cache pin: {line.strip()}")
            for m in matches:
                url, pin = m.group("url"), m.group("pin")
                if not PIN.fullmatch(pin):
                    raise AssertionError(f"{src}:{n}: invalid cache pin for {url}")
                target = _resolve(web, url)
                if target is None:
                    raise AssertionError(f"{src}:{n}: pinned asset does not exist: {url}")
                name = target.relative_to(repo).as_posix()
                if name not in assets:
                    body = target.read_bytes()
                    if target.suffix in TEXT:
                        body = body.replace(b"\r\n", b"\n")
                    assets[name] = {"sha256": hashlib.sha256(body).hexdigest(), "references": {}}
                key = f"{src} -> {url}"
                assets[name]["references"].setdefault(key, []).append("?v=" + pin)
    for entry in assets.values():
        for pins in entry["references"].values():
            pins.sort()
    return dict(sorted(assets.items()))


def stale(now: AssetMap, base: AssetMap) -> list[str]:
    """Every unchanged pin on an asset whose content changed."""
    errors = []
    for name, entry in now.items():
        old = base.get(name)
        if old is None or old["sha256"] == entry["sha256"]:
            continue
        old_pins = {pin for pins in old["references"].values() for pin in pins}
        for ref, pins in entry["references"].items():
            for pin in pins:
                if pin in old_pins:
                    errors.append(f"{name}: content changed but cache reference {ref}{pin} did not")
    return errors


def _next_pin(now: AssetMap, base: AssetMap) -> str:
    numbers = [
        int(m.group(1))
        for doc in (now, base)
        for entry in doc.values()
        for pins in entry["references"].values()
        for pin in pins
        if (m := COUNTER.fullmatch(pin[3:]))
    ]
    return "w" + "ow" + str(max(numbers, default=0) + 1)


def test_every_changed_wall_asset_has_a_new_cache_pin():
    now = snapshot()
    assert now, "no pinned Wall assets found"
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    errors = stale(now, base)
    assert not errors, (
        "\n".join(errors)
        + f"\nBump every reference with the next pin ({_next_pin(now, base)}), "
        + "then run: python tests/wall/test_wall_cache_pins.py --update"
    )
    changed = sorted(name for name in set(now) | set(base) if now.get(name) != base.get(name))
    assert not changed, (
        "Wall cache-pin baseline is out of date for: "
        + ", ".join(changed)
        + "; run: python tests/wall/test_wall_cache_pins.py --update"
    )


def _fixture(root: Path, body: bytes, first: str, second: str) -> Path:
    wall = root / "agent_coord" / "web" / "wall_ui"
    (wall / "default").mkdir(parents=True, exist_ok=True)
    (wall / "lib").mkdir(parents=True, exist_ok=True)
    asset = wall / "lib" / "sample.js"
    asset.write_bytes(body)
    (wall / "default" / "board.html").write_bytes(
        f'<script src="/lib/sample.js?v={first}"></script>\r\n'.encode("ascii")
    )
    (wall / "lib" / "loader.js").write_bytes(
        f'var src = "/lib/sample.js?v={second}";\n'.encode("ascii")
    )
    return asset


def test_cache_pin_check_detects_stale_pins_in_every_reference(tmp_path: Path):
    before = snapshot(_fixture(tmp_path, b"one\ntwo\n", "a1", "a1").parents[4])
    assert len(before) == 1
    same = snapshot(_fixture(tmp_path, b"one\r\ntwo\r\n", "a1", "a1").parents[4])
    assert same == before
    partial = snapshot(_fixture(tmp_path, b"changed\n", "a2", "a1").parents[4])
    errors = stale(partial, before)
    assert len(errors) == 1 and "loader.js" in errors[0]
    fixed = snapshot(_fixture(tmp_path, b"changed\n", "a2", "a2").parents[4])
    assert stale(fixed, before) == []


def main() -> int:
    if sys.argv[1:] != ["--update"]:
        print("usage: python tests/wall/test_wall_cache_pins.py --update", file=sys.stderr)
        return 2
    now = snapshot()
    if BASELINE.is_file():
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        errors = stale(now, base)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            print(f"Next pin: {_next_pin(now, base)}", file=sys.stderr)
            return 1
    BASELINE.write_bytes((json.dumps(now, indent=2, sort_keys=True) + "\n").encode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
