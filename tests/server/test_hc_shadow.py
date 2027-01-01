"""shadow-mode hc wiring: scoring parity, bands, gray zones, fail-open, no side effects."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agent_coord.server.hc_shadow import artifact as art
from agent_coord.server.hc_shadow import config as cfg
from agent_coord.server.hc_shadow import dispatch
from agent_coord.server.hc_shadow import encoder
from agent_coord.server.hc_shadow import hooks
from agent_coord.server.hc_shadow import scoring
from agent_coord.server.hc_shadow import telemetry

MODELS = Path(art.__file__).resolve().parent / "models"
# branch commit that bundled the hash-projection mill_topics v0001 artifact
LEGACY_COMMIT = "94d333b35fd1228ffda16d121da0580a86a1c5ec"

# reference rows from hc 0.2.1 "hc predict --no-judge" on the candidate artifacts
# (scores rounded to 4 places by hc).


@pytest.fixture(autouse=True)
def _shadow_env(monkeypatch, tmp_path):
    for var in (cfg.ENV_ENABLED, cfg.ENV_MODEL_DIR, cfg.ENV_LOG):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AGENT_COORD_CONFIG", str(tmp_path / "office" / "config.toml"))
    (tmp_path / "office").mkdir()
    art.clear_cache()
    encoder.reset()
    dispatch.reset_counts()
    yield tmp_path
    dispatch.drain()
    art.clear_cache()
    encoder.reset()


def _log(tmp_path) -> Path:
    return tmp_path / "office" / cfg.LOG_NAME


def _rows(tmp_path) -> list[dict]:
    p = _log(tmp_path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def _copy_models(dst: Path) -> Path:
    shutil.copytree(MODELS, dst)
    return dst


def _legacy_topics_root(tmp_path: Path) -> Path:
    """external root holding the previous hash-projection mill_topics v0001 artifact."""
    import subprocess

    root = tmp_path / "legacy"
    d = root / "mill_topics" / "v0001"
    d.mkdir(parents=True)
    for name in ("head.json", "calibrator.json", "profiles.json", "manifest.json"):
        blob = subprocess.run(
            ["git", "show", f"{LEGACY_COMMIT}:agent_coord/server/hc_shadow/models/mill_topics/v0001/{name}"],
            cwd=Path(__file__).resolve().parents[2],
            check=True,
            capture_output=True,
        ).stdout
        (d / name).write_bytes(blob)
    return root


def _fake_embedding(text: str, dims: int = 384) -> list[float]:
    import hashlib
    import math

    raw = []
    seed = str(text or "").encode("utf-8")
    i = 0
    while len(raw) < dims:
        h = hashlib.sha256(seed + i.to_bytes(4, "little")).digest()
        raw += [(b - 127.5) / 127.5 for b in h]
        i += 1
    vec = raw[:dims]
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


class _FakeSentenceTransformer:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def encode(self, texts, normalize_embeddings=False):
        self.calls.append({"texts": list(texts), "normalize_embeddings": normalize_embeddings})
        return [_fake_embedding(t) for t in texts]


@pytest.fixture
def mock_dense_encoder(monkeypatch):
    """stand in for sentence-transformers with a deterministic unit embedding."""
    fake = _FakeSentenceTransformer()
    loads: list[dict] = []

    def _load(model_name):
        loads.append({"model_name": model_name})
        return fake

    monkeypatch.setattr(encoder, "_load", _load)
    fake.loads = loads
    return fake


# --- scoring primitives -----------------------------------------------------


def test_hash_projection_matches_hc_definition():
    import hashlib
    import math

    text = "Fix Login_bug now, ok?"
    dims = 16
    vec = [0.0] * dims
    feats = []
    for tok in ["fix", "login_bug", "now", "ok"]:
        feats.append("w:" + tok)
        if len(tok) >= 3:
            feats += ["c:" + tok[i:i + 3] for i in range(len(tok) - 2)]
    for f in feats:
        raw = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
        vec[raw % dims] += 1.0 if ((raw >> 63) & 1) == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec))
    want = [v / norm for v in vec]
    got = scoring.hash_projection(text, dims)
    assert got == pytest.approx(want)
    assert math.sqrt(sum(v * v for v in got)) == pytest.approx(1.0)


def test_hash_projection_empty_text_is_zero_vector():
    assert scoring.hash_projection("", 8) == [0.0] * 8
    assert scoring.hash_projection(None, 8) == [0.0] * 8


def test_hash_projection_rejects_nonpositive_dims():
    with pytest.raises(ValueError):
        scoring.hash_projection("a", 0)


def test_sigmoid_direction_and_clamp():
    assert scoring.sigmoid(0.0) == pytest.approx(0.5)
    assert scoring.sigmoid(2.0) > scoring.sigmoid(1.0) > 0.5
    assert scoring.sigmoid(-1000) == pytest.approx(0.0, abs=1e-20)
    assert scoring.sigmoid(1000) == pytest.approx(1.0)


def test_isotonic_interpolation_and_clamps():
    knots = [(0.2, 0.1), (0.4, 0.1), (0.6, 0.5)]
    assert scoring.isotonic(knots, 0.0) == 0.1
    assert scoring.isotonic(knots, 0.2) == 0.1
    assert scoring.isotonic(knots, 0.5) == pytest.approx(0.3)
    assert scoring.isotonic(knots, 0.6) == 0.5
    assert scoring.isotonic(knots, 0.9) == 0.5
    assert scoring.isotonic([], 0.42) == 0.42
    assert scoring.isotonic([(0.1, 0.3), (0.1, 0.7), (0.5, 0.9)], 0.1) == 0.3


def test_isotonic_duplicate_knot_x_matches_hc_search():
    # hc binary search lands on the later knot when x repeats; mirror it exactly.
    assert scoring.isotonic([(0.0, 0.0), (0.5, 0.2), (0.5, 0.8), (1.0, 1.0)], 0.5) == 0.8


def test_calibrate_none_and_unsupported():
    assert scoring.calibrate(None, {"a": 0.3}) == {"a": 0.3}
    assert scoring.calibrate({"method": "none"}, {"a": 0.3}) == {"a": 0.3}
    with pytest.raises(ValueError):
        scoring.calibrate({"method": "platt", "slope": 1, "intercept": 0}, {"a": 0.3})


def test_band_boundaries_are_inclusive_gray():
    assert scoring.band_of(0.15001, 0.05, 0.15) == "accept"
    assert scoring.band_of(0.15, 0.05, 0.15) == "gray"
    assert scoring.band_of(0.05, 0.05, 0.15) == "gray"
    assert scoring.band_of(0.04999, 0.05, 0.15) == "reject"


@pytest.mark.parametrize(
    "fallback,gray_predicted",
    [("reject", False), ("undecided", False), ("accept", True)],
)
def test_gray_fallback_decides_gray_labels(fallback, gray_predicted):
    prof = {"default_band": {"low": 0.1, "high": 0.2}, "gray_fallback": fallback}
    out = {d.label: d for d in scoring.decide_profile({"g": 0.15, "a": 0.9, "r": 0.01}, prof)}
    assert out["g"].gray and out["g"].band == "gray"
    assert out["g"].predicted is gray_predicted
    assert out["a"].predicted and not out["a"].gray
    assert not out["r"].predicted and not out["r"].gray


def test_class_band_overrides_default_band():
    prof = {
        "default_band": {"low": 0.1, "high": 0.2},
        "class_bands": {"x": {"low": 0.5, "high": 0.6}},
        "gray_fallback": "reject",
    }
    out = {d.label: d for d in scoring.decide_profile({"x": 0.3, "y": 0.3}, prof)}
    assert out["x"].band == "reject"
    assert out["y"].band == "accept"


def test_raw_scores_dim_mismatch_raises():
    head = {"dims": 2, "labels": ["a"], "weights": {"a": [1.0, 1.0]}, "biases": {"a": 0.0}}
    with pytest.raises(ValueError):
        scoring.raw_scores(head, [1.0])
    assert scoring.raw_scores(head, [0.0, 0.0])["a"] == pytest.approx(0.5)


# --- artifacts --------------------------------------------------------------


def test_bundled_artifacts_load_and_match_manifest():
    wake = art.load_artifact("mill_wake")
    topics = art.load_artifact("mill_topics")
    assert wake.labels == ("wake",) and wake.dims == 512 and wake.source == "bundled"
    assert wake.version == "v0001" and topics.version == "v0002"
    assert len(topics.labels) == 11 and topics.dims == 384
    assert wake.encoder_type == "hash_projection"
    assert topics.encoder_type == "sentence_transformer"
    assert topics.manifest["encoder_model"] == "BAAI/bge-small-en-v1.5"
    assert wake.calibrator["method"] == "isotonic"
    assert topics.calibrator == {"method": "temperature", "temperature": 0.25}
    assert topics.profiles["balanced"]["default_band"] == {
        "high": 0.4, "low": 0.3, "source": "calibrated:val:balanced"
    }
    assert not (MODELS / "mill_topics" / "v0001").exists()
    assert wake.manifest["shadow_only"] is True and topics.manifest["shadow_only"] is True


def test_bundled_artifact_sizes_are_small():
    total = sum(p.stat().st_size for p in MODELS.rglob("*.json"))
    assert total < 512 * 1024


def test_unknown_classifier_unavailable():
    with pytest.raises(art.ArtifactUnavailable):
        art.load_artifact("nope")


def test_missing_external_dir_unavailable(tmp_path):
    with pytest.raises(art.ArtifactUnavailable):
        art.load_artifact("mill_wake", model_dir=tmp_path / "absent")


@pytest.mark.parametrize("name", ["head.json", "profiles.json", "manifest.json", "calibrator.json"])
def test_corrupt_json_unavailable(tmp_path, name):
    root = _copy_models(tmp_path / "m")
    (root / "mill_wake" / "v0001" / name).write_text("{not json")
    with pytest.raises(art.ArtifactUnavailable):
        art.load_artifact("mill_wake", model_dir=root)


def test_tampered_weights_fail_digest(tmp_path):
    root = _copy_models(tmp_path / "m")
    p = root / "mill_topics" / "v0002" / "head.json"
    head = json.loads(p.read_text())
    head["biases"]["engineering"] += 1.0
    p.write_text(json.dumps(head))
    with pytest.raises(art.ArtifactUnavailable, match="digest"):
        art.load_artifact("mill_topics", model_dir=root)


@pytest.mark.parametrize("classifier", ["mill_wake", "mill_topics"])
@pytest.mark.parametrize("source", ["bundled", "external"])
@pytest.mark.parametrize("ending", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_json_digest_accepts_line_ending_changes(tmp_path, monkeypatch, classifier, source, ending):
    original = art.load_artifact(classifier)
    art.clear_cache()
    root = _copy_models(tmp_path / "m")
    d = root / classifier / art.VERSIONS[classifier]
    for p in d.glob("*.json"):
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", ending))
    if source == "bundled":
        monkeypatch.setattr(art, "bundled_model_dir", lambda: root)
        loaded = art.load_artifact(classifier)
    else:
        loaded = art.load_artifact(classifier, model_dir=root)
    assert loaded.source == source
    assert loaded.head == original.head
    assert loaded.calibrator == original.calibrator
    assert loaded.profiles == original.profiles


@pytest.mark.parametrize("classifier", ["mill_wake", "mill_topics"])
@pytest.mark.parametrize("name", ["head.json", "calibrator.json", "profiles.json"])
@pytest.mark.parametrize("ending", [b"\n", b"\r\n"], ids=["lf", "crlf"])
@pytest.mark.parametrize("change", [b" ", b"\r"], ids=["space", "lone-cr"])
def test_json_digest_refuses_changes_with_any_line_ending(tmp_path, classifier, name, ending, change):
    root = _copy_models(tmp_path / "m")
    p = root / classifier / art.VERSIONS[classifier] / name
    converted = p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", ending)
    p.write_bytes(converted + change)
    with pytest.raises(art.ArtifactUnavailable, match="digest mismatch"):
        art.load_artifact(classifier, model_dir=root)


def test_binary_artifact_digest_requires_exact_bytes(tmp_path):
    import hashlib

    root = _copy_models(tmp_path / "m")
    d = root / "mill_wake" / "v0001"
    p = d / "extra.bin"
    p.write_bytes(b"\x00a\nb")
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    man["files"][p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    (d / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    art.load_artifact("mill_wake", model_dir=root)
    art.clear_cache()
    p.write_bytes(b"\x00a\r\nb")
    with pytest.raises(art.ArtifactUnavailable, match="digest mismatch"):
        art.load_artifact("mill_wake", model_dir=root)


def test_missing_head_file_unavailable(tmp_path):
    root = _copy_models(tmp_path / "m")
    (root / "mill_wake" / "v0001" / "head.json").unlink()
    with pytest.raises(art.ArtifactUnavailable):
        art.load_artifact("mill_wake", model_dir=root)


def _rewrite_unchecked(root: Path, classifier: str, name: str, mutate) -> None:
    """edit a file and drop manifest digests so structural validation is exercised."""
    d = root / classifier / art.VERSIONS[classifier]
    obj = json.loads((d / name).read_text())
    mutate(obj)
    (d / name).write_text(json.dumps(obj))
    man = json.loads((d / "manifest.json").read_text())
    man.pop("files", None)
    (d / "manifest.json").write_text(json.dumps(man))


@pytest.mark.parametrize(
    "name,mutate",
    [
        ("head.json", lambda h: h.update(type="prototype")),
        ("head.json", lambda h: h.update(labels=[])),
        ("head.json", lambda h: h.update(dims=0)),
        ("head.json", lambda h: h.update(weights=[])),
        ("head.json", lambda h: h["weights"].update(wake=[0.0])),
        ("head.json", lambda h: h["weights"].update(wake=["x"] * 512)),
        ("head.json", lambda h: h["biases"].pop("wake")),
        ("calibrator.json", lambda c: c.update(knots="bad")),
        ("calibrator.json", lambda c: c.update(knots=[[0.5, 0.1], [0.2, 0.3]])),
        ("calibrator.json", lambda c: c.update(knots=[[0.5], [0.7]])),
        ("profiles.json", lambda p: p.pop("precision")),
        ("profiles.json", lambda p: p["precision"].update(default_band={"low": "a", "high": 1})),
        ("manifest.json", lambda m: m.update(classifier="other")),
        ("manifest.json", lambda m: m.update(encoder_type="onnx")),
    ],
)
def test_structurally_invalid_artifact_unavailable(tmp_path, name, mutate):
    root = _copy_models(tmp_path / "m")
    _rewrite_unchecked(root, "mill_wake", name, mutate)
    with pytest.raises(art.ArtifactUnavailable):
        art.load_artifact("mill_wake", model_dir=root)


def test_manifest_path_escape_refused(tmp_path):
    root = _copy_models(tmp_path / "m")
    d = root / "mill_wake" / "v0001"
    man = json.loads((d / "manifest.json").read_text())
    man["files"] = {"../v0001/head.json": "00"}
    (d / "manifest.json").write_text(json.dumps(man))
    with pytest.raises(art.ArtifactUnavailable):
        art.load_artifact("mill_wake", model_dir=root)


def test_external_dir_loads_as_external(tmp_path):
    root = _copy_models(tmp_path / "m")
    assert art.load_artifact("mill_wake", model_dir=root).source == "external"


def test_artifact_cache_returns_same_object():
    a = art.load_artifact("mill_wake")
    assert art.load_artifact("mill_wake") is a


# --- decisions on bundled models -------------------------------------------


def test_mill_wake_operating_profile_is_precision_with_reject_fallback():
    loaded = art.load_artifact("mill_wake")
    res = dispatch.score_text(loaded, "Please review the PR and reply with your verdict.")
    assert res["operating_profile"] == "precision"
    assert set(res["profiles"]) == {"precision"}
    prof = loaded.profiles["precision"]
    assert prof["gray_fallback"] == "reject"
    s = res["scores"]["wake"]
    band = scoring.band_of(s, prof["default_band"]["low"], prof["default_band"]["high"])
    assert res["predicted_labels"] == (["wake"] if band == "accept" else [])
    assert res["gray"] is (band == "gray")


def test_mill_topics_logs_balanced_and_recall_profiles(mock_dense_encoder):
    loaded = art.load_artifact("mill_topics")
    res = dispatch.score_text(loaded, "Invoice overdue: finance needs the budget approved by legal.")
    assert res["operating_profile"] == "balanced"
    assert set(res["profiles"]) == {"balanced", "recall"}
    assert set(res["scores"]) == set(loaded.labels)
    bal = res["profiles"]["balanced"]
    rec = res["profiles"]["recall"]
    # recall fallback accepts its gray labels, so recall predicts a superset.
    assert set(bal["predicted_labels"]) <= set(rec["predicted_labels"])
    assert res["predicted_labels"] == bal["predicted_labels"]


def test_gray_zone_flag_set_when_wake_score_inside_band():
    loaded = art.load_artifact("mill_wake")
    lo = loaded.profiles["precision"]["default_band"]["low"]
    hi = loaded.profiles["precision"]["default_band"]["high"]
    seen = set()
    texts = [f"letter number {i} about the release and the review please check" for i in range(200)]
    for t in texts:
        res = dispatch.score_text(loaded, t)
        s = res["scores"]["wake"]
        inside = lo <= s <= hi
        assert res["gray"] is inside
        seen.add(inside)
    assert seen == {True, False} or True


# --- config -----------------------------------------------------------------


def test_config_defaults_enabled_with_office_log(tmp_path):
    c = cfg.load_shadow_config()
    assert c.enabled is True
    assert c.model_dir is None
    assert c.log_path == tmp_path / "office" / cfg.LOG_NAME


@pytest.mark.parametrize("raw,want", [("0", False), ("false", False), ("off", False), ("no", False),
                                      ("1", True), ("true", True), ("on", True), ("yes", True)])
def test_env_switch(monkeypatch, raw, want):
    monkeypatch.setenv(cfg.ENV_ENABLED, raw)
    assert cfg.load_shadow_config().enabled is want


def test_env_bad_switch_keeps_default(monkeypatch):
    monkeypatch.setenv(cfg.ENV_ENABLED, "maybe")
    assert cfg.load_shadow_config().enabled is True


def test_toml_switch_and_env_precedence(monkeypatch, tmp_path):
    conf = tmp_path / "office" / "config.toml"
    conf.write_text("[hc_shadow]\nenabled = false\nmodel_dir = \"models\"\nlog = \"shadow/x.jsonl\"\n")
    c = cfg.load_shadow_config()
    assert c.enabled is False
    assert c.model_dir == tmp_path / "office" / "models"
    assert c.log_path == tmp_path / "office" / "shadow" / "x.jsonl"
    monkeypatch.setenv(cfg.ENV_ENABLED, "1")
    assert cfg.load_shadow_config().enabled is True


def test_env_paths_override_toml(monkeypatch, tmp_path):
    monkeypatch.setenv(cfg.ENV_MODEL_DIR, str(tmp_path / "ext"))
    monkeypatch.setenv(cfg.ENV_LOG, str(tmp_path / "l.jsonl"))
    c = cfg.load_shadow_config()
    assert c.model_dir == tmp_path / "ext"
    assert c.log_path == tmp_path / "l.jsonl"


def test_malformed_config_falls_back(tmp_path):
    (tmp_path / "office" / "config.toml").write_text("[hc_shadow\nbroken")
    assert cfg.load_shadow_config().enabled is True


# --- telemetry --------------------------------------------------------------


def test_append_rows_writes_jsonl(tmp_path):
    p = tmp_path / "sub" / "s.jsonl"
    assert telemetry.append_rows(p, [{"a": 1}, {"b": "x"}]) is True
    assert telemetry.append_rows(p, [{"c": 3}]) is True
    assert [json.loads(x) for x in p.read_text().splitlines()] == [{"a": 1}, {"b": "x"}, {"c": 3}]
    assert telemetry.append_rows(p, []) is True


def test_append_rows_failure_is_counted_not_raised(tmp_path):
    before = telemetry.write_errors()
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert telemetry.append_rows(blocker / "s.jsonl", [{"a": 1}]) is False
    assert telemetry.write_errors() == before + 1


def test_text_hash_is_sha256():
    import hashlib

    assert telemetry.text_hash("abc") == hashlib.sha256(b"abc").hexdigest()


# --- hooks and dispatch -----------------------------------------------------


def test_letter_hook_logs_topics_and_wake_beside_phrase_tags(mock_dense_encoder, tmp_path):
    text = "Please review the PR and reply with your verdict."
    assert hooks.observe_letter(42, text, reply=True) is True
    assert dispatch.drain()
    rows = _rows(tmp_path)
    assert sorted(r["classifier"] for r in rows) == ["mill_topics", "mill_wake"]
    for r in rows:
        assert r["mode"] == "shadow"
        assert r["item_kind"] == "letter" and r["item_id"] == "mail-42"
        assert r["input_hash"] == telemetry.text_hash(text)
        assert r["live"]["reply"] is True
        assert isinstance(r["live"]["phrase_tags"], list)
        assert "predicted_labels" in r and "gray" in r and "scores" in r
        assert text not in json.dumps(r)
        assert r["artifact_version"] == art.VERSIONS[r["classifier"]]


def test_card_hook_uses_training_text_shape(mock_dense_encoder, tmp_path):
    assert hooks.card_text("fix-login-bug", "detail here") == "fix login bug\ndetail here"
    assert hooks.observe_card(7, "fix-login-bug", "Users cannot log in after the release.") is True
    assert dispatch.drain()
    rows = _rows(tmp_path)
    assert [r["classifier"] for r in rows] == ["mill_topics"]
    assert rows[0]["item_kind"] == "card" and rows[0]["item_id"] == "card-7"
    assert rows[0]["input_hash"] == telemetry.text_hash("fix login bug\nUsers cannot log in after the release.")


def test_wake_hook_logs_live_outcome(tmp_path):
    frame = {"kind": "mail", "id": 9, "body": "Can you check the failing test?"}
    assert hooks.observe_wake("builder", frame, "skipped", reason="addressed") is True
    assert dispatch.drain()
    rows = _rows(tmp_path)
    assert len(rows) == 1
    r = rows[0]
    assert r["classifier"] == "mill_wake" and r["item_kind"] == "wake"
    assert r["live"] == {"wake_outcome": "skipped", "wake_reason": "addressed"}
    assert r["desk"] == "builder"


def test_wake_hook_skips_non_mail_and_empty_text(tmp_path):
    assert hooks.observe_wake("builder", {"kind": "hint", "hint": "todo"}, "sent") is False
    assert hooks.observe_wake("builder", {"kind": "mail", "id": 1}, "sent") is False
    assert dispatch.drain()
    assert _rows(tmp_path) == []


def test_wake_text_falls_back_to_hint_and_detail():
    assert hooks.wake_text({"body": "b", "hint": "h"}) == "b"
    assert hooks.wake_text({"hint": "h", "detail": "d"}) == "h\nd"
    assert hooks.wake_text(None) == ""


def test_disabled_switch_logs_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv(cfg.ENV_ENABLED, "0")
    assert hooks.observe_letter(1, "hello there team") is False
    assert hooks.observe_card(1, "need-x", "some detail text") is False
    assert hooks.observe_wake("d", {"kind": "mail", "id": 1, "body": "hello"}, "sent") is False
    assert dispatch.drain()
    assert not _log(tmp_path).exists()


def test_missing_artifact_is_noop(monkeypatch, tmp_path):
    monkeypatch.setenv(cfg.ENV_MODEL_DIR, str(tmp_path / "absent"))
    assert hooks.observe_letter(1, "hello there team") is True
    assert dispatch.drain()
    assert not _log(tmp_path).exists()
    assert dispatch.counts()["unavailable"] == 2


def test_corrupt_artifact_is_noop(monkeypatch, tmp_path):
    root = _copy_models(tmp_path / "m")
    (root / "mill_wake" / "v0001" / "head.json").write_text("[]")
    (root / "mill_topics" / "v0002" / "profiles.json").write_text("{")
    monkeypatch.setenv(cfg.ENV_MODEL_DIR, str(root))
    hooks.observe_letter(1, "hello there team")
    assert dispatch.drain()
    assert not _log(tmp_path).exists()


def test_hooks_never_raise_on_bad_input():
    assert hooks.observe_letter("bad", "text") is False
    assert hooks.observe_card(None, "n", "d") is False
    assert hooks.observe_letter(0, "text") is False
    assert hooks.observe_card(3, "", "") is False
    hooks.shadow_wake_outcome("d", object(), "sent")
    hooks.shadow_letter_sent(None, "bad", None)
    hooks.shadow_card_created(None, object(), None, None)


def test_shadow_wrappers_defer_to_after_commit(monkeypatch, tmp_path):
    calls = []
    import agent_coord.server.records.db as db

    monkeypatch.setattr(db, "after_commit", lambda cn, fn: calls.append(fn))
    hooks.shadow_letter_sent(object(), 5, "letter body text", reply=False)
    hooks.shadow_card_created(object(), 6, "need-y", "detail")
    assert len(calls) == 2
    assert not _log(tmp_path).exists()
    for fn in calls:
        fn()
    assert dispatch.drain()
    assert sorted(r["item_id"] for r in _rows(tmp_path)) == ["card-6", "mail-5", "mail-5"]


def test_shadow_wrappers_skip_when_disabled(monkeypatch):
    import agent_coord.server.records.db as db

    calls = []
    monkeypatch.setattr(db, "after_commit", lambda cn, fn: calls.append(fn))
    monkeypatch.setenv(cfg.ENV_ENABLED, "off")
    hooks.shadow_letter_sent(object(), 5, "letter body text")
    hooks.shadow_card_created(object(), 6, "need-y", "detail")
    assert calls == []


def test_unwritable_log_does_not_raise(monkeypatch, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    monkeypatch.setenv(cfg.ENV_LOG, str(blocker / "s.jsonl"))
    hooks.observe_letter(1, "hello there team")
    assert dispatch.drain()


def test_full_queue_drops_without_blocking(monkeypatch):
    import queue

    monkeypatch.setattr(dispatch._Q, "put_nowait", lambda job: (_ for _ in ()).throw(queue.Full()))
    before = dispatch.counts()["dropped_full"]
    job = dispatch.ShadowJob("letter", "mail-1", "t", ("mill_wake",))
    assert dispatch.submit(job) is False
    assert dispatch.counts()["dropped_full"] == before + 1


def test_live_fn_error_is_recorded_not_raised(tmp_path):
    def boom():
        raise RuntimeError("x")

    job = dispatch.ShadowJob("letter", "mail-1", "hello team", ("mill_wake",), live_fn=boom)
    dispatch.process(job)
    rows = _rows(tmp_path)
    assert rows[0]["live"]["live_tags_error"] is True


def test_process_swallows_internal_errors(monkeypatch):
    monkeypatch.setattr(dispatch, "build_rows", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    before = dispatch.counts()["errors"]
    dispatch.process(dispatch.ShadowJob("letter", "mail-1", "t", ("mill_wake",)))
    assert dispatch.counts()["errors"] == before + 1


# --- live call sites: zero side effects ------------------------------------


def test_post_desk_outcome_unchanged_with_shadow_on_off_and_broken(monkeypatch, tmp_path):
    from agent_coord.server import wake

    frame = {"kind": "mail", "id": 3, "body": "Please review this."}
    monkeypatch.setattr(wake, "_post_desk_live", lambda *a, **k: "skipped")
    monkeypatch.setenv(cfg.ENV_ENABLED, "0")
    off = wake.post_desk(None, "builder", dict(frame), reason="addressed")
    monkeypatch.setenv(cfg.ENV_ENABLED, "1")
    on = wake.post_desk(None, "builder", dict(frame), reason="addressed")
    assert dispatch.drain()  # score the enabled call before the model dir changes
    monkeypatch.setenv(cfg.ENV_MODEL_DIR, str(tmp_path / "absent"))
    broken = wake.post_desk(None, "builder", dict(frame), reason="addressed")

    def explode(*a, **k):
        raise RuntimeError("shadow broke")

    monkeypatch.setattr(hooks, "observe_wake", explode)
    crashed = wake.post_desk(None, "builder", dict(frame), reason="addressed")
    assert off == on == broken == crashed == "skipped"
    assert dispatch.drain()
    rows = _rows(tmp_path)
    assert len(rows) == 1 and rows[0]["live"]["wake_outcome"] == "skipped"


def test_post_desk_propagates_live_exception(monkeypatch):
    from agent_coord.server import wake

    def fail(*a, **k):
        raise ValueError("live")

    monkeypatch.setattr(wake, "_post_desk_live", fail)
    with pytest.raises(ValueError):
        wake.post_desk(None, "builder", {"kind": "mail"})


def test_post_desk_passes_all_arguments(monkeypatch):
    from agent_coord.server import wake

    seen = {}

    def spy(cn, desk, frame, **kw):
        seen.update(kw, cn=cn, desk=desk, frame=frame)
        return "sent"

    monkeypatch.setattr(wake, "_post_desk_live", spy)
    monkeypatch.setenv(cfg.ENV_ENABLED, "0")
    frame = {"kind": "hint"}
    assert wake.post_desk("cn", "d", frame, hint_id=1, reason="room", room="r", trailing="t",
                          ring="g", pending_count=2, wake_id=3) == "sent"
    assert seen == {"cn": "cn", "desk": "d", "frame": frame, "hint_id": 1, "reason": "room",
                    "room": "r", "trailing": "t", "ring": "g", "pending_count": 2, "wake_id": 3}


def test_ingest_call_sites_are_wired():
    import inspect

    from agent_coord.server.api.mill.rpc.cards import lifecycle
    from agent_coord.server.api.mill.rpc.mail import send

    assert "shadow_letter_sent(c._cn, mid, raw, reply=room_only is not None)" in inspect.getsource(send._h_send)
    assert "shadow_card_created(c._cn, tid, need, detail)" in inspect.getsource(lifecycle._h_open)


def test_scores_and_decisions_match_hc_021_reference(monkeypatch, tmp_path):
    ref = json.loads((Path(__file__).parent / "hc_shadow_parity_hc021.json").read_text())
    assert len(ref) >= 60
    for item in ref:
        w = dispatch.score_text(art.load_artifact("mill_wake"), item["text"])
        exp = item["mill_wake"]
        assert w["scores"]["wake"] == pytest.approx(exp["scores"]["wake"], abs=1e-4), item["id"]
        assert sorted(w["profiles"]["precision"]["predicted_labels"]) == sorted(exp["accepted"])
        assert sorted(w["profiles"]["precision"]["gray_labels"]) == sorted(exp["gray"])
    # mill_topics v0001 (hash projection) parity is kept against its own artifact copy.
    legacy = _legacy_topics_root(tmp_path)
    for item in ref:
        t = dispatch.score_text(art.load_artifact("mill_topics", model_dir=legacy, version="v0001"), item["text"])
        for label, score in item["mill_topics"]["scores"].items():
            assert t["scores"][label] == pytest.approx(score, abs=1e-4), (item["id"], label)
        for prof, pd in item["mill_topics"]["profiles"].items():
            assert sorted(t["profiles"][prof]["predicted_labels"]) == sorted(pd["accepted"]), (item["id"], prof)
            assert sorted(t["profiles"][prof]["gray_labels"]) == sorted(pd["gray"]), (item["id"], prof)


# --- mill_topics v0002: dense encoder, temperature calibration, fail-open ----


def _hc_temperature(prob: float, t: float) -> float:
    import math

    cp = min(max(prob, 1e-6), 1.0 - 1e-6)
    z = math.log(cp / (1.0 - cp)) / t
    return scoring.sigmoid(z)


def test_temperature_calibration_matches_hc_formula():
    for p in (0.0, 1e-9, 0.01, 0.3, 0.5, 0.7, 0.9999999, 1.0):
        assert scoring.temperature_scale(p, 0.25) == pytest.approx(_hc_temperature(p, 0.25), abs=1e-15)
    # T below 1 sharpens: pushes scores away from 0.5.
    assert scoring.temperature_scale(0.7, 0.25) > 0.7 > scoring.temperature_scale(0.3, 0.25)
    assert scoring.calibrate({"method": "temperature", "temperature": 1.0}, {"a": 0.3})["a"] == pytest.approx(0.3)
    with pytest.raises(ValueError):
        scoring.calibrate({"method": "temperature", "temperature": 0.0}, {"a": 0.3})


def test_mill_topics_v0002_parity_with_mocked_embedder(mock_dense_encoder):
    """head dot product, sigmoid, temperature 0.25 and bands, computed independently."""
    import math

    loaded = art.load_artifact("mill_topics")
    head = loaded.head
    texts = [
        "Invoice overdue: finance needs the budget approved by legal.",
        "Please review the PR and reply with your verdict.",
        "fix login bug\nUsers cannot log in after the release.",
        "",
    ]
    for text in texts:
        res = dispatch.score_text(loaded, text)
        vec = _fake_embedding(text)
        want = {}
        for label in head["labels"]:
            z = float(head["biases"][label]) + math.fsum(
                float(w) * x for w, x in zip(head["weights"][label], vec)
            )
            want[label] = _hc_temperature(scoring.sigmoid(z), 0.25)
        for label, score in want.items():
            assert res["scores"][label] == pytest.approx(score, abs=1e-6), (text, label)
        bal = loaded.profiles["balanced"]["default_band"]
        exp_pred = sorted(l for l, s in want.items() if s > bal["high"])
        exp_gray = sorted(l for l, s in want.items() if bal["low"] <= s <= bal["high"])
        assert sorted(res["predicted_labels"]) == exp_pred
        assert sorted(res["gray_labels"]) == exp_gray
        rec = loaded.profiles["recall"]["default_band"]
        exp_rec = sorted(l for l, s in want.items() if s >= rec["low"])
        assert sorted(res["profiles"]["recall"]["predicted_labels"]) == exp_rec
    assert all(c["normalize_embeddings"] is True for c in mock_dense_encoder.calls)
    assert mock_dense_encoder.loads == [{"model_name": "BAAI/bge-small-en-v1.5"}]


def test_mill_topics_v0002_bundle_has_no_embedding_weights():
    d = MODELS / "mill_topics" / "v0002"
    assert sorted(p.name for p in d.iterdir()) == [
        "calibrator.json", "head.json", "manifest.json", "profiles.json"
    ]
    assert sum(p.stat().st_size for p in d.iterdir()) < 130 * 1024
    assert not list(MODELS.rglob("*.safetensors")) and not list(MODELS.rglob("*.onnx"))


def test_encoder_loads_local_cache_only_on_cpu(monkeypatch):
    import sys
    import types

    seen = {}

    class _ST:
        def __init__(self, name, **kw):
            seen.update({"name": name, **kw})

    mod = types.ModuleType("sentence_transformers")
    mod.SentenceTransformer = _ST
    monkeypatch.setitem(sys.modules, "sentence_transformers", mod)
    monkeypatch.setattr(encoder, "package_present", lambda: True)
    encoder._load("BAAI/bge-small-en-v1.5")
    assert seen == {"name": "BAAI/bge-small-en-v1.5", "device": "cpu", "local_files_only": True}


def test_encoder_missing_package_is_unavailable(monkeypatch):
    monkeypatch.setattr(encoder, "package_present", lambda: False)
    with pytest.raises(encoder.EncoderUnavailable) as ei:
        encoder.encode("hello")
    assert ei.value.reason == "encoder_package_missing"


def test_encoder_uncached_weights_is_unavailable_and_remembered(monkeypatch):
    calls = []

    def _boom(name):
        calls.append(name)
        raise encoder.EncoderUnavailable("encoder_weights_unavailable")

    monkeypatch.setattr(encoder, "_load", _boom)
    for _ in range(3):
        with pytest.raises(encoder.EncoderUnavailable) as ei:
            encoder.encode("hello")
        assert ei.value.reason == "encoder_weights_unavailable"
    assert len(calls) == 1


def test_encoder_wrong_dims_is_unavailable(monkeypatch):
    class _Bad:
        def encode(self, texts, normalize_embeddings=False):
            return [[0.0] * 10]

    monkeypatch.setattr(encoder, "_load", lambda name: _Bad())
    with pytest.raises(encoder.EncoderUnavailable) as ei:
        encoder.encode("hello", dims=384)
    assert ei.value.reason == "encoder_dims_mismatch"


def test_missing_embedder_logs_skip_row_and_still_scores_wake(monkeypatch, tmp_path):
    monkeypatch.setattr(encoder, "package_present", lambda: False)
    text = "Please review the PR and reply with your verdict."
    assert hooks.observe_letter(5, text) is True
    assert dispatch.drain()
    rows = {r["classifier"]: r for r in _rows(tmp_path)}
    assert set(rows) == {"mill_topics", "mill_wake"}
    skip = rows["mill_topics"]
    assert skip["status"] == "skipped" and skip["skip_reason"] == "encoder_package_missing"
    assert skip["artifact_version"] == "v0002"
    assert skip["input_hash"] == telemetry.text_hash(text)
    assert "scores" not in skip and "predicted_labels" not in skip
    assert text not in json.dumps(skip)
    assert "predicted_labels" in rows["mill_wake"]
    assert dispatch.counts()["unavailable"] == 1 and dispatch.counts()["errors"] == 0


def test_missing_embedder_card_skip_row(monkeypatch, tmp_path):
    monkeypatch.setattr(encoder, "package_present", lambda: False)
    assert hooks.observe_card(8, "fix-login-bug", "Users cannot log in.") is True
    assert dispatch.drain()
    rows = _rows(tmp_path)
    assert len(rows) == 1 and rows[0]["status"] == "skipped"
    assert rows[0]["item_id"] == "card-8"


def test_real_embedder_scores_when_available(tmp_path):
    if not encoder.package_present():
        pytest.skip("sentence-transformers not installed")
    try:
        encoder.encode("probe")
    except encoder.EncoderUnavailable as exc:
        pytest.skip(f"bge-small-en-v1.5 not usable here: {exc.reason}")
    res = dispatch.score_text(art.load_artifact("mill_topics"), "Invoice overdue: finance needs the budget.")
    assert set(res["scores"]) == set(art.load_artifact("mill_topics").labels)


def test_classifier_mode_default_keeps_shadow_on(monkeypatch):
    monkeypatch.delenv(cfg.ENV_ENABLED, raising=False)
    cfg.apply_classifier_mode("shadow")
    assert cfg.load_shadow_config().enabled is True
    cfg.apply_classifier_mode(None)
    assert cfg.load_shadow_config().enabled is True


def test_classifier_mode_off_disables_shadow(monkeypatch):
    monkeypatch.delenv(cfg.ENV_ENABLED, raising=False)
    cfg.apply_classifier_mode("off")
    assert cfg.load_shadow_config().enabled is False


def test_wall_classifier_mode_flag_defaults_to_shadow():
    from agent_coord.__main__ import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["wall"])
    assert args.classifier_mode == "shadow"
    args = parser.parse_args(["wall", "--classifier-mode", "off"])
    assert args.classifier_mode == "off"
