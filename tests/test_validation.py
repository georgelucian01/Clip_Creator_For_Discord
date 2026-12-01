"""Tests for the input-validation layer: path containment, config/opts
coercion, strict booleans, upload filename handling and API-level rejections.
"""
import io
import time

import pytest

import app as a
from conftest import needs_ffmpeg
from _util import base_opts, run_job, upload

pytestmark = needs_ffmpeg


@pytest.fixture
def config_backup():
    """Snapshot config.json and restore it verbatim afterwards - the config
    tests must not disturb the user's real settings or Discord secrets."""
    cf = a.CONFIG_FILE
    original = cf.read_bytes() if cf.exists() else None
    yield
    if original is not None:
        cf.write_bytes(original)


# ---------- safe_inside ----------
def test_safe_inside_plain_file():
    p = a.safe_inside(a.OUTPUT_DIR, "ok.mp4")
    assert p is not None and p.name == "ok.mp4"


def test_safe_inside_blocks_traversal():
    assert a.safe_inside(a.OUTPUT_DIR, "../../config.json") is None
    assert a.safe_inside(a.OUTPUT_DIR, "..\\..\\config.json") is None
    assert a.safe_inside(a.OUTPUT_DIR, "..") is None


def test_safe_inside_base_itself_rejected():
    # resolving the base dir itself must not pass as "inside"
    assert a.safe_inside(a.OUTPUT_DIR, ".") is None


def test_delete_output_traversal_rejected(client):
    # never deletes outside the outputs dir (and definitely never 500s)
    r = client.delete("/api/output/..%2F..%2Fconfig.json")
    assert r.status_code in (400, 404)


# ---------- coerce_config_values ----------
# B-CFG1: returns (cleaned, errors: list[str]); a bad value drops only its own
# key and reports a message instead of discarding the whole dict.
def _has_error(errors, key):
    return any(key in e for e in errors)


def test_coerce_target_size_numeric_string():
    cleaned, errors = a.coerce_config_values({"targetSizeMb": "12.5"})
    assert errors == []
    assert cleaned["targetSizeMb"] == 12.5


def test_coerce_target_size_rejects_garbage():
    _, errors = a.coerce_config_values({"targetSizeMb": "garbage"})
    assert _has_error(errors, "targetSizeMb")


def test_coerce_target_size_bounds():
    assert a.coerce_config_values({"targetSizeMb": -1})[1]
    assert a.coerce_config_values({"targetSizeMb": 99999})[1]


def test_coerce_vibrance_bounds():
    assert a.coerce_config_values({"vibrance": 0.25})[0]["vibrance"] == 0.25
    assert a.coerce_config_values({"vibrance": 0.1})[1]
    assert a.coerce_config_values({"vibrance": 4.0})[1]


def test_coerce_unknown_keys_dropped():
    cleaned, errors = a.coerce_config_values({"notARealKey": 1, "vibrance": 1.2})
    assert errors == []
    assert "notARealKey" not in cleaned
    assert cleaned["vibrance"] == 1.2


def test_coerce_enum_rejected():
    _, errors = a.coerce_config_values({"container": "flv"})
    assert _has_error(errors, "container")
    cleaned, errors = a.coerce_config_values({"container": "mkv"})
    assert errors == [] and cleaned["container"] == "mkv"


def test_coerce_keeps_valid_keys_when_one_value_is_bad():
    """The B-CFG1 defect: one bad value used to reset the whole config."""
    cleaned, errors = a.coerce_config_values(
        {"vibrance": "loud", "codec": "hevc", "targetSizeMb": 12,
         "discordWebhook": "https://example.invalid/hook"})
    assert _has_error(errors, "vibrance")
    assert cleaned["codec"] == "hevc"
    assert cleaned["targetSizeMb"] == 12
    assert cleaned["discordWebhook"].endswith("/hook")
    assert "vibrance" not in cleaned


def test_coerce_strict_bool():
    # real booleans pass through
    assert a.coerce_config_values({"stretch": True})[0]["stretch"] is True
    assert a.coerce_config_values({"stretch": False})[0]["stretch"] is False
    # unambiguous strings normalize
    assert a.coerce_config_values({"stretch": "yes"})[0]["stretch"] is True
    assert a.coerce_config_values({"stretch": "0"})[0]["stretch"] is False
    # anything else is rejected, not silently treated as True
    _, errors = a.coerce_config_values({"stretch": "maybe"})
    assert _has_error(errors, "stretch")


def test_coerce_max_concurrent_bracket():
    assert a.coerce_config_values({"maxConcurrentJobs": 8})[0]["maxConcurrentJobs"] == 8
    assert a.coerce_config_values({"maxConcurrentJobs": 9})[1]


def test_coerce_never_raises_on_junk():
    # attribute access on None / unexpected types must yield an error, not raise
    cleaned, errors = a.coerce_config_values({"targetSizeMb": None})
    assert _has_error(errors, "targetSizeMb")


def test_coerce_normalizes_legacy_hardware_always():
    cleaned, errors = a.coerce_config_values({"encoderQualityMode": "hardware_always"})
    assert errors == [] and cleaned["encoderQualityMode"] == "auto"


def test_coerce_cut_precision_policy():
    assert a.coerce_config_values({"frameAccurateCutMode": "always"})[0][
        "frameAccurateCutMode"] == "always"
    assert a.coerce_config_values({"frameAccurateCutMode": "sometimes"})[1]


# ---------- /api/process validation ----------
def test_process_non_dict_body(client):
    r = client.post("/api/process", data="[1,2,3]",
                    content_type="application/json")
    assert r.status_code == 400
    assert "object" in r.get_json()["error"]


def test_process_non_dict_item(client):
    r = client.post("/api/process", json={"items": ["nope"]})
    assert r.status_code == 400
    assert "object" in r.get_json()["error"]


def test_process_bad_opts(client, sample):
    up = upload(client, sample)
    try:
        code, body = run_job(
            client,
            [{"filename": up["filename"], "segments": [{"start": 0, "end": 6}]}],
            {**base_opts(), "vibrance": "garbage"})
        assert code == 400 and "vibrance" in body["error"]
    finally:
        client.delete(f"/api/upload/{up['filename']}")


def test_process_bad_per_item_opts(client, sample):
    up = upload(client, sample)
    try:
        code, body = run_job(
            client,
            [{"filename": up["filename"],
              "segments": [{"start": 0, "end": 6}],
              "opts": {"stretch": "maybe"}}],
            base_opts())
        assert code == 400 and "stretch" in body["error"]
    finally:
        client.delete(f"/api/upload/{up['filename']}")


def test_process_non_dict_per_item_opts(client, sample):
    up = upload(client, sample)
    try:
        r = client.post("/api/process", json={
            "items": [{"filename": up["filename"],
                       "segments": [{"start": 0, "end": 6}],
                       "opts": "not-a-dict"}],
            "opts": base_opts()})
        assert r.status_code == 400
    finally:
        client.delete(f"/api/upload/{up['filename']}")


# ---------- /api/config validation ----------
def test_config_non_dict_body(client, config_backup):
    r = client.post("/api/config", data="[1,2,3]",
                    content_type="application/json")
    assert r.status_code == 400


def test_config_bad_value_not_persisted(client, config_backup):
    before = a.load_config().get("targetSizeMb")
    r = client.post("/api/config", json={"targetSizeMb": "junk"})
    assert r.status_code == 400
    assert a.load_config().get("targetSizeMb") == before


def test_config_preserves_masked_webhook(client, config_backup):
    r = client.post("/api/config",
                    json={"discordWebhook": "https://discord.com/api/webhooks/123/realtoken"})
    assert r.status_code == 200
    assert a.load_config()["discordWebhook"].endswith("realtoken")
    # sending the masked placeholder must keep the real one
    r = client.post("/api/config",
                    json={"discordWebhook": "https://discord.com/api/webhooks/123/••••••••"})
    assert r.status_code == 200
    assert a.load_config()["discordWebhook"].endswith("realtoken")


def test_config_preserves_masked_token(client, config_backup):
    r = client.post("/api/config", json={"discordToken": "sk-realtoken"})
    assert r.status_code == 200
    r = client.post("/api/config", json={"discordToken": "••••••••"})
    assert r.status_code == 200
    assert a.load_config()["discordToken"] == "sk-realtoken"


def test_config_clears_token_with_empty(client, config_backup):
    # the field is only empty because the user cleared it - it must clear
    r = client.post("/api/config", json={"discordToken": "sk-realtoken"})
    assert r.status_code == 200
    r = client.post("/api/config", json={"discordToken": ""})
    assert r.status_code == 200
    assert a.load_config()["discordToken"] == ""


def test_config_bad_bool_rejected(client, config_backup):
    r = client.post("/api/config", json={"stretch": "maybe"})
    assert r.status_code == 400


# ---------- upload filename handling ----------
def test_upload_invalid_filename_rejected(client):
    r = client.post("/api/upload",
                    data={"file": (io.BytesIO(b"x"), "..")},
                    content_type="multipart/form-data")
    assert r.status_code == 400


def test_upload_same_millisecond_does_not_collide(client, sample, monkeypatch):
    monkeypatch.setattr(a.time, "time", lambda: 1_700_000_000.0)
    f1 = upload(client, sample)
    f2 = upload(client, sample)
    try:
        assert f1["filename"] != f2["filename"]
    finally:
        client.delete(f"/api/upload/{f1['filename']}")
        client.delete(f"/api/upload/{f2['filename']}")


# ---------- auto-detect hardware ----------
def test_resolve_hardware_auto_no_validated_encodings():
    a = __import__("app")
    saved = dict(a.AVAILABLE_ENCODERS)
    try:
        a.AVAILABLE_ENCODERS.clear()
        assert a.resolve_hardware("auto") == "cpu"
    finally:
        a.AVAILABLE_ENCODERS.clear()
        a.AVAILABLE_ENCODERS.update(saved)


def test_resolve_hardware_auto_prefers_validated_family():
    import app as a
    saved = dict(a.AVAILABLE_ENCODERS)
    try:
        a.AVAILABLE_ENCODERS.clear()
        a.AVAILABLE_ENCODERS.update({"h264_nvenc": True, "h264_amf": True})
        assert a.resolve_hardware("auto") == "nvidia"
        a.AVAILABLE_ENCODERS.clear()
        a.AVAILABLE_ENCODERS.update({"h264_amf": True})
        assert a.resolve_hardware("auto") == "amd"
    finally:
        a.AVAILABLE_ENCODERS.clear()
        a.AVAILABLE_ENCODERS.update(saved)


def test_resolve_hardware_passes_through_explicit(monkeypatch):
    import app as a
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {})
    assert a.resolve_hardware("amd") == "amd"
    assert a.resolve_hardware("cpu") == "cpu"
    assert a.resolve_hardware(None) == "cpu"  # falsy -> auto path, nothing validated


def test_pick_encoder_auto_uses_resolved_hardware():
    import app as a
    saved = dict(a.AVAILABLE_ENCODERS)
    try:
        a.AVAILABLE_ENCODERS.clear()
        a.AVAILABLE_ENCODERS.update({"hevc_amf": True})
        enc, _, _ = a.pick_encoder("hevc", "auto", "auto")
        assert enc == "hevc_amf"
    finally:
        a.AVAILABLE_ENCODERS.clear()
        a.AVAILABLE_ENCODERS.update(saved)


def test_process_auto_hardware_resolves_in_job(client, sample, monkeypatch):
    """POST /api/process with hardware=auto -> the job record's details()
    shows the resolved vendor, not the literal 'auto'."""
    import app as a
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"hevc_amf": True, "h264_qsv": True})
    up = upload(client, sample)
    try:
        r = client.post("/api/process", json={
            "items": [{"filename": up["filename"],
                       "segments": [{"start": 0, "end": 2}]}],
            "opts": {**base_opts(), "hardware": "auto"},
        })
        assert r.status_code == 200
        job_id = r.get_json()["job_id"]
        j = client.get(f"/api/job/{job_id}").get_json()
        assert j["details"]["hardware"] == "intel"
        client.post(f"/api/job/{job_id}/cancel")
    finally:
        client.delete(f"/api/upload/{up['filename']}")
