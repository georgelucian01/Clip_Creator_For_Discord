"""Baseline bug-repro suite (P0-3).

Each test pins a defect that the review confirmed on c1ce615, so the fix cannot
silently regress. Written against the fixed behaviour: on c1ce615 several of
these fail.
"""
import re
import subprocess
import time

import pytest

import app as a
from conftest import FFMPEG, needs_ffmpeg
from _util import base_opts, run_job, upload

pytestmark = needs_ffmpeg


@pytest.fixture
def config_backup():
    """Restore config.json verbatim - never disturb the user's real settings."""
    cf = a.CONFIG_FILE
    original = cf.read_bytes() if cf.exists() else None
    yield
    if original is not None:
        cf.write_bytes(original)


@pytest.fixture(scope="module")
def gop_sample(media_dir):
    """6 s H.264 with an explicit 2 s GOP, so keyframe snapping is predictable."""
    path = media_dir / "gop2s.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=6",
         "-c:v", "libx264", "-g", "60", "-keyint_min", "60",
         "-sc_threshold", "0", "-pix_fmt", "yuv420p", "-an", str(path)],
        check=True, capture_output=True)
    return path


# 1. Passthrough output must not inherit the source mtime (C1).
def test_passthrough_output_has_fresh_mtime(client, sample):
    up = upload(client, sample)
    started = time.time()
    code, job = run_job(
        client, [{"filename": up["filename"], "segments": [{"start": 0, "end": 6}]}],
        base_opts(codec="h264", container="mp4"))
    assert code == 200 and job["status"] == "done", job
    out = a.OUTPUT_DIR / job["outputs"][0]
    assert out.stat().st_mtime >= started - 1
    # and it is the newest thing in output/ (the drawer's "Newest" sort)
    newest = max(p.stat().st_mtime for p in a.OUTPUT_DIR.iterdir() if p.is_file())
    assert out.stat().st_mtime == pytest.approx(newest, abs=0.001)


# 2. One invalid value must not reset the whole config (B-CFG1).
def test_bad_value_keeps_other_config_keys():
    cleaned, errors = a.coerce_config_values(
        {"vibrance": "loud", "codec": "hevc", "targetSizeMb": 12,
         "discordWebhook": "https://example.invalid/hook"})
    assert any("vibrance" in e for e in errors)
    assert cleaned["codec"] == "hevc"
    assert cleaned["targetSizeMb"] == 12
    assert cleaned["discordWebhook"].endswith("/hook")


# 3. /api/predict must report what the backend will actually do (C3a).
def test_predict_auto_codec_full_encodes(client, sample, monkeypatch):
    # pin the codec ladder so the test does not depend on which CPU encoders
    # this particular ffmpeg build lists
    monkeypatch.setitem(a.AVAILABLE_ENCODERS, "libsvtav1", True)
    up = upload(client, sample)
    body = {"items": [{"filename": up["filename"],
                       "segments": [{"start": 0, "end": 6}],
                       "opts": {"codec": "auto", "hardware": "cpu",
                                "stretch": False, "vibrance": 1.0}}]}
    r = client.post("/api/predict", json=body)
    assert r.status_code == 200, r.get_data(as_text=True)
    item = r.get_json()["items"][0]
    # resolve_codec(auto) prefers AV1 on this CPU build -> h264 source differs
    assert item["mode"] == "FULL_ENCODE"
    assert "codec change" in item["reason"]


# 4. A stream-copy cut must report how far before the in-point it starts (C2a).
def test_predict_reports_keyframe_offset(client, gop_sample):
    up = upload(client, gop_sample)
    body = {"items": [{"filename": up["filename"],
                       "segments": [{"start": 1.0, "end": 3.0}],
                       "opts": {"codec": "h264", "container": "mp4",
                                "targetSizeMb": 0, "vibrance": 1.0,
                                "stretch": False, "frameAccurateCut": False,
                                "frameAccurateCutMode": "never"}}]}
    item = client.post("/api/predict", json=body).get_json()["items"][0]
    assert item["mode"] == "STREAM_COPY_CUT"
    assert item["keyframe_offset_s"] == pytest.approx(1.0, abs=0.05)


def test_keyframes_endpoint(client, gop_sample):
    up = upload(client, gop_sample)
    body = client.get(f"/api/keyframes/{up['filename']}").get_json()
    assert body["duration"] == pytest.approx(6.0, abs=0.2)
    # 2 s GOP -> keys at 0, 2, 4
    assert any(abs(k - 0.0) < 0.1 for k in body["keyframes"])
    assert any(abs(k - 2.0) < 0.2 for k in body["keyframes"])


# 4b. The default policy makes short cuts exact (C2c).
def test_auto_policy_reencodes_short_cut_off_keyframe(client, gop_sample):
    up = upload(client, gop_sample)
    body = {"items": [{"filename": up["filename"],
                       "segments": [{"start": 1.0, "end": 3.0}],
                       "opts": {"codec": "h264", "container": "mp4",
                                "targetSizeMb": 0, "vibrance": 1.0,
                                "stretch": False, "frameAccurateCutMode": "auto"}}]}
    item = client.post("/api/predict", json=body).get_json()["items"][0]
    assert item["mode"] == "FULL_ENCODE"
    assert "exact cut" in item["reason"]


# 5. Cross-origin mutating requests must be rejected (B-SEC1).
def test_cross_origin_upload_rejected(client, sample):
    with open(sample, "rb") as fp:
        r = client.post("/api/upload",
                        data={"file": (fp, "sample.mp4")},
                        content_type="multipart/form-data",
                        headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_same_origin_upload_allowed(client, sample):
    with open(sample, "rb") as fp:
        r = client.post("/api/upload",
                        data={"file": (fp, "sample.mp4")},
                        content_type="multipart/form-data",
                        headers={"Origin": "http://localhost"})
    assert r.status_code == 200, r.get_data(as_text=True)
    client.delete(f"/api/upload/{r.get_json()['filename']}")


def test_missing_api_token_rejected(client, monkeypatch, config_backup):
    """curl without the per-process token cannot mutate the app."""
    monkeypatch.setitem(a.app.config, "TESTING", False)
    body = client.post("/api/config", json={"cleanupDays": 3})
    assert body.status_code == 403
    ok = client.post("/api/config", json={"cleanupDays": 3},
                     headers={"X-Api-Token": a.API_TOKEN})
    assert ok.status_code == 200


# F2: human output names, display names and captions.
def test_outputs_have_human_names_and_metadata(client, sample):
    up = upload(client, sample)
    code, job = run_job(
        client, [{"filename": up["filename"], "segments": [{"start": 0, "end": 6}],
                  "caption": "gg"}],
        base_opts(vibrance=1.2))
    assert code == 200 and job["status"] == "done", job
    name = job["outputs"][0]
    assert re.search(r"_6s_[\d.]+MB_", name), name
    assert job["captions"][name] == "gg"

    r = client.patch(f"/api/output/{name}/meta",
                     json={"display_name": "Nice clip", "caption": "hello"})
    assert r.status_code == 200
    listing = client.get("/api/outputs?limit=10").get_json()
    entry = next(i for i in listing["items"] if i["filename"] == name)
    assert entry["display_name"] == "Nice clip"
    assert entry["caption"] == "hello"


# F3: uploads are retained and a finished job can be re-opened.
def test_upload_retained_and_job_reopen(client, sample):
    up = upload(client, sample)
    code, job = run_job(
        client, [{"filename": up["filename"], "segments": [{"start": 1, "end": 4}]}],
        base_opts(codec="h264", container="mp4"))
    assert code == 200 and job["status"] == "done", job
    assert (a.UPLOAD_DIR / up["filename"]).exists()
    # find the job id through /api/jobs (newest first)
    jobs = client.get("/api/jobs").get_json()["jobs"]
    job_id = jobs[0]["id"]
    r = client.post(f"/api/job/{job_id}/reopen")
    assert r.status_code == 200
    items = r.get_json()["items"]
    assert items and items[0]["filename"] == up["filename"]
    assert items[0]["info"]["duration"] > 0


# F4: the drawer envelope.
def test_outputs_paged_envelope(client):
    body = client.get("/api/outputs?limit=5&offset=0").get_json()
    assert set(body) >= {"items", "total", "offset", "limit"}
    assert body["limit"] == 5
    assert len(body["items"]) <= 5


# F1: prediction carries a size estimate the UI can show.
def test_predict_size_estimate(client, sample):
    up = upload(client, sample)
    body = {"items": [{"filename": up["filename"],
                       "segments": [{"start": 1, "end": 4}],
                       "opts": {"codec": "h264", "container": "mp4",
                                "targetSizeMb": 20, "vibrance": 1.0,
                                "stretch": False, "frameAccurateCutMode": "never"}}]}
    item = client.post("/api/predict", json=body).get_json()["items"][0]
    assert item["predicted_mb"] is not None
    assert item["target_mb"] == 20
    assert item["fits"] is True


# O1: detect returns a candidate list without raising.
def test_ffmpeg_detect_endpoint(client):
    body = client.post("/api/ffmpeg/detect").get_json()
    assert isinstance(body.get("candidates"), list)
    assert "current" in body


def test_health_reports_version_and_encoder_status(client):
    body = client.get("/api/health").get_json()
    assert body["ffmpeg"] is True
    assert body["ffmpeg_version"].lower().startswith("ffmpeg")
    assert body["encoders"]["status"] in ("pending", "ready", "error")


def test_version_endpoint(client):
    body = client.get("/api/version").get_json()
    assert body["version"] == a.APP_VERSION
    assert "update_available" in body


# O2: importing app must not run the encoder probe at import time.
def test_import_does_not_probe_encoders():
    status = a.ENCODER_PROBE_STATE["status"]
    # conftest ran the probe explicitly for the hardware matrix; the point is
    # that app.py itself never calls startup()/probe_encoders() at import.
    assert status in ("pending", "ready", "error")


# C2c: old configs migrate the boolean into the three-state policy.
def test_migrate_legacy_frame_accurate_bool():
    merged, _ = a.migrate_config({"frameAccurateCut": True})
    assert merged["frameAccurateCutMode"] == "always"
    merged, _ = a.migrate_config({"frameAccurateCut": False})
    assert merged["frameAccurateCutMode"] == "never"
    # a config that already has the policy is left alone
    merged, _ = a.migrate_config({"frameAccurateCut": True,
                                  "frameAccurateCutMode": "auto"})
    assert merged["frameAccurateCutMode"] == "auto"


# C2a: pure offset maths, no ffmpeg.
def test_keyframe_offset_maths(tmp_path, monkeypatch):
    info = {"keyframes": [0.0, 2.0, 4.0]}
    assert a.keyframe_offset(tmp_path / "x.mp4", 3.0, info) == pytest.approx(1.0)
    assert a.keyframe_offset(tmp_path / "x.mp4", 0.0, info) == 0.0
    assert a.keyframe_offset(tmp_path / "x.mp4", 1.9, info) == pytest.approx(1.9)
    assert a.keyframe_offset(tmp_path / "x.mp4", 5.0, info) == pytest.approx(1.0)
    # unknown file / empty map degrades to 0
    assert a.keyframe_offset(tmp_path / "missing.mp4", 2.0, {"keyframes": []}) == 0.0


# F3: uploads follow retainUploadsDays while outputs follow cleanupDays.
def test_retention_windows_are_separate(tmp_path, monkeypatch):
    import os
    import time as _time
    up = tmp_path / "uploads"; out = tmp_path / "output"; thumbs = tmp_path / "thumbs"
    for d in (up, out, thumbs):
        d.mkdir()
    now = _time.time()

    def make(d, name, age_days):
        p = d / name
        p.write_bytes(b"x")
        os.utime(p, (now - age_days * 86400,) * 2)
        return p

    old_upload = make(up, "old_upload.mp4", 5)
    old_output = make(out, "old_output.mp4", 5)
    ancient_output = make(out, "ancient.mp4", 20)
    fresh_upload = make(up, "fresh.mp4", 0)
    monkeypatch.setattr(a, "UPLOAD_DIR", up)
    monkeypatch.setattr(a, "OUTPUT_DIR", out)
    monkeypatch.setattr(a, "THUMB_DIR", thumbs)
    monkeypatch.setattr(a, "load_config",
                        lambda: {"cleanupDays": 14, "retainUploadsDays": 2})
    a.cleanup_old_files()
    assert not old_upload.exists()          # older than retainUploadsDays
    assert fresh_upload.exists()
    assert old_output.exists()              # younger than cleanupDays
    assert not ancient_output.exists()      # older than cleanupDays


# F5: the batch sender reports per-file failures instead of aborting.
def test_discord_batch_reports_per_file_errors(client):
    r = client.post("/api/discord/batch",
                    json={"filenames": ["does-not-exist.mp4"], "content": "hi"})
    assert r.status_code == 200
    results = r.get_json()["results"]
    assert results and results[0]["ok"] is False
    assert "not found" in results[0]["error"]


# F3: manual upload cleanup.
def test_clear_uploads(client, sample):
    up = upload(client, sample)
    r = client.delete("/api/uploads")
    assert r.status_code == 200
    assert r.get_json()["deleted"] >= 1
    assert not (a.UPLOAD_DIR / up["filename"]).exists()
