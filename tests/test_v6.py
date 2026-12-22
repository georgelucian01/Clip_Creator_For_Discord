"""v6: GPU detection and GPU-resident encoding, per-part seeking, multi-track
audio, waveform, recordings library and the Windows shell actions."""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

import app as a
import gpu
from conftest import FFMPEG, needs_ffmpeg
from _util import (audio_stream, base_opts, decodes_clean, duration_of, run_job,
                   upload, video_stream)

SRC = {"width": 2560, "height": 1440, "codec": "h264", "pix_fmt": "yuv420p",
       "ten_bit": False, "rotation": 0}


# ---------- vendors ----------
@pytest.mark.parametrize("dev,name,want", [
    (r"PCI\VEN_10DE&DEV_2C05", "", "nvidia"), (r"PCI\VEN_1002&DEV_744C", "", "amd"),
    (r"PCI\VEN_8086&DEV_56A0", "", "intel"), ("", "AMD Radeon RX 7800 XT", "amd"),
    ("", "Parsec Virtual Display", "")])
def test_vendor_of(dev, name, want):
    assert gpu.vendor_of(dev, name) == want


def test_friendly_driver():
    assert gpu.friendly_driver("nvidia", "32.0.15.7680") == "576.80"
    assert gpu.friendly_driver("amd", "32.0.21013.9004") == "32.0.21013.9004"


def test_fingerprint_changes_with_card_and_driver():
    one = [{"name": "A", "driver": "1"}]
    assert gpu.fingerprint(one) != gpu.fingerprint([{"name": "A", "driver": "2"}])
    assert gpu.fingerprint(one) != gpu.fingerprint([{"name": "B", "driver": "1"}])


def test_every_hw_encoder_has_a_vendor():
    assert {gpu.encoder_vendor(e) for e in a.HW_ENCODERS} == set(gpu.VENDORS)
    assert gpu.encoder_vendor("libsvtav1") == ""


# ---------- filter translation ----------
@pytest.mark.parametrize("vendor,name", [("nvidia", "scale_cuda"), ("amd", "vpp_amf"),
                                         ("intel", "vpp_qsv")])
def test_translate_scale(vendor, name):
    out = gpu.translate_filters(["fps=30", "scale=-2:1080:flags=lanczos"], vendor, SRC, True)
    assert out[0] == "fps=30" and out[1].startswith(name + "=")
    assert "1920" in out[1] and "1080" in out[1] and "p010le" in out[1]


@pytest.mark.parametrize("cpu_only", ["crop=100:100:0:0", "hqdn3d=1:1:1:1",
                                      "eq=saturation=1.2", a.HDR_TONEMAP])
def test_translate_refuses_cpu_only_filters(cpu_only):
    assert gpu.translate_filters([cpu_only], "nvidia", SRC, False) is None


def test_translate_converts_depth_only_when_needed():
    assert gpu.translate_filters([], "nvidia", SRC, False) == []
    assert "p010le" in gpu.translate_filters([], "nvidia", SRC, True)[0]


@pytest.mark.parametrize("change", [{"rotation": 90}, {"pix_fmt": "yuv444p"},
                                    {"codec": "prores"}, {"pix_fmt": "yuv420p10le"}])
def test_source_supported_refuses(change):
    assert gpu.source_supported(SRC)
    assert not gpu.source_supported({**SRC, **change})


# ---------- encoder settings ----------
def test_ten_bit_follows_the_probe(monkeypatch):
    monkeypatch.setitem(a.HW_FEATURES, "ten_bit", {"hevc_amf": True, "hevc_qsv": False})
    assert a.supports_ten_bit("hevc_amf")
    assert not a.supports_ten_bit("hevc_qsv")
    assert a.supports_ten_bit("libx265")


def test_nvenc_without_uhq_keeps_the_other_tuning(monkeypatch):
    monkeypatch.setitem(a.HW_FEATURES, "uhq", {"av1_nvenc": False})
    args = a.bitrate_mode_args("av1_nvenc", "quality")
    assert "uhq" not in args and "-lookahead_level" in args and "-temporal-aq" in args


def test_amf_tuning_is_per_codec():
    assert "-vbaq" in a.bitrate_mode_args("hevc_amf", "quality")
    av1 = a.bitrate_mode_args("av1_amf", "quality")
    assert "-aq_mode" in av1 and "-vbaq" not in av1
    assert "-vbaq" not in a.bitrate_mode_args("hevc_amf", "quality", enhanced=False)


def test_cpu_standing_in_for_a_gpu_uses_a_quicker_preset():
    assert int(a.speed_preset("libsvtav1", "quality", standin=True)) > int(
        a.speed_preset("libsvtav1", "quality"))


def test_planned_encoder_explains_cpu_fallback(monkeypatch):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"hevc_amf": True, "libsvtav1": True})
    a._ENCODER_PROBED.set()
    enc, note = a.planned_encoder({"codec": "av1", "hardware": "auto"})
    assert enc == "libsvtav1" and "AV1" in note
    _, note = a.planned_encoder({"codec": "av1", "hardware": "cpu"})
    assert note is None
    assert a.planned_encoder({"codec": "hevc", "hardware": "auto"}) == ("hevc_amf", None)


# ---------- windows ----------
def _absolute(windows, placed):
    return [(round(windows[i][0] + s, 3), round(windows[i][0] + e, 3)) for i, s, e in placed]


@pytest.mark.parametrize("segs", [
    [(0, 2), (100, 105)], [(5, 6), (7, 9), (300, 310)], [(50, 60), (10, 20)],
    [(10, 20), (12, 15)], [(float(i * 10), i * 10 + 2.0) for i in range(30)]])
def test_plan_windows_keeps_every_segment(segs):
    windows, placed = a.plan_windows(segs)
    assert _absolute(windows, placed) == [(float(s), float(e)) for s, e in segs]
    assert len(windows) <= a.MAX_INPUTS


def test_plan_windows_skips_long_gaps_and_joins_short_ones():
    assert len(a.plan_windows([(0, 2), (100, 105)])[0]) == 2
    assert len(a.plan_windows([(0, 2), (3, 5)])[0]) == 1


# ---------- audio tracks ----------
def test_audio_track_indices():
    info = {"has_audio": True, "audio_tracks": [{}, {}, {}]}
    pick = lambda v: a.audio_track_indices({"audioTracks": v}, info)
    assert (pick("first"), pick("all"), pick("2"), pick("7")) == ([0], [0, 1, 2], [1], [0])
    assert a.audio_track_indices({"audioTracks": "all"}, {"has_audio": False}) == []


def test_audio_tracks_config_validation():
    assert a.coerce_config_values({"audioTracks": "ALL"}) == ({"audioTracks": "all"}, [])
    assert a.coerce_config_values({"audioTracks": "9; rm"})[1]


@pytest.fixture(scope="module")
def two_tracks(media_dir):
    """12 s, 2 s GOP: track 1 is silence, track 2 a tone - so which track ended
    up in the output is audible."""
    path = media_dir / "two_tracks.mp4"
    subprocess.run([FFMPEG, "-y", "-v", "error",
                    "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a",
                    "-c:v", "libx264", "-g", "60", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


def _mean_db(name):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(a.OUTPUT_DIR / name),
                        "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    return float(r.stderr.split("mean_volume:")[1].split("dB")[0])


@needs_ffmpeg
@pytest.mark.parametrize("choice,loud", [("first", False), ("2", True), ("all", True)])
@pytest.mark.parametrize("segments", [
    [{"start": 0, "end": 12}],                            # passthrough
    [{"start": 2, "end": 5}],                             # stream copy
    [{"start": 0, "end": 2}, {"start": 9, "end": 11}]])   # join
def test_audio_track_choice_reaches_the_output(client, two_tracks, segments, choice, loud):
    up = upload(client, two_tracks)
    assert len(up["info"]["audio_tracks"]) == 2
    code, job = run_job(client, [{"filename": up["filename"], "segments": segments}],
                        base_opts(audioTracks=choice, normalizeAudio=False))
    assert code == 200 and not job["errors"], job
    assert (_mean_db(job["outputs"][0]) > -40) is loud


# ---------- joining ----------
@needs_ffmpeg
def test_far_apart_join_is_exact(client, two_tracks):
    up = upload(client, two_tracks)
    code, job = run_job(client, [{"filename": up["filename"], "segments": [
        {"start": 1.0, "end": 2.5}, {"start": 8.0, "end": 10.0}]}], base_opts())
    assert code == 200 and not job["errors"], job
    out = job["outputs"][0]
    assert decodes_clean(out)
    assert duration_of(out) == pytest.approx(3.5, abs=0.12)
    assert int(video_stream(out)["nb_frames"]) == pytest.approx(105, abs=2)
    assert audio_stream(out)


@needs_ffmpeg
def test_local_keyframe_lookup_matches_the_full_map(client, two_tracks):
    full = a.probe_keyframes(two_tracks)
    for t in (0.4, 2.0, 3.99, 7.3, 11.5):
        near = a.probe_previous_keyframe(two_tracks, t)
        if near is not None:
            assert near == pytest.approx(max(k for k in full if k <= t + 1e-6))
    assert a.probe_previous_keyframe(two_tracks, 7.3) is not None


# ---------- GPU-resident encode (only where this PC has a working one) ----------
ZC = [v for v, ok in a.HW_FEATURES["zero_copy"].items() if ok]


@needs_ffmpeg
@pytest.mark.parametrize("vendor", ZC)
@pytest.mark.parametrize("over", [{"outputHeight": "360"}, {"tenBit": True},
                                  {"outputHeight": "360", "fpsMode": "30", "tenBit": True}])
def test_gpu_pipeline_output(client, media_dir, vendor, over):
    src = media_dir / "gpu720.mp4"
    if not src.exists():
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=1280x720:r=60:d=4", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(src)], check=True)
    up = upload(client, src)
    code, job = run_job(client, [{"filename": up["filename"],
                                  "segments": [{"start": 1, "end": 3}]}],
                        base_opts(codec="hevc", hardware=vendor, hwaccelDecode=True,
                                  targetSizeMb=5, frameAccurateCut=True, **over))
    assert code == 200 and not job["errors"], job
    assert "GPU pipeline" in job["summaries"][0] and "retry" not in job["summaries"][0]
    v = video_stream(job["outputs"][0])
    assert v["height"] == (360 if "outputHeight" in over else 720)
    assert ("10" in v["pix_fmt"]) is bool(over.get("tenBit"))
    assert decodes_clean(job["outputs"][0])
    assert duration_of(job["outputs"][0]) == pytest.approx(2, abs=0.1)


def test_failed_gpu_pipeline_falls_back(tmp_path, monkeypatch):
    source = tmp_path / "s.mp4"
    source.write_bytes(b"x")
    calls = []

    def fake(_job, cmd, _duration, _progress):
        calls.append(cmd)
        if "-hwaccel_output_format" in cmd:
            raise RuntimeError("surface error")
        with open(cmd[-1], "wb") as f:
            f.write(b"\0" * 1000)

    monkeypatch.setattr(a, "run_ffmpeg_with_progress", fake)
    monkeypatch.setattr(a, "output_decodes_ok", lambda _p: True)
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"hevc_nvenc": True})
    monkeypatch.setitem(a.HW_FEATURES, "zero_copy", {"nvidia": True})
    info = {**SRC, "duration": 10.0, "size": 10**9, "fps": 60.0, "vbitrate": 8e5,
            "abitrate": 0, "has_audio": False}
    summary = a.process_clip("t", source, tmp_path / "o.mp4", [(1, 5)],
                             base_opts(codec="hevc", hardware="nvidia", hwaccelDecode=True,
                                       targetSizeMb=5, frameAccurateCut=True),
                             info, tmp_path, lambda _f: None)
    assert len(calls) == 2 and "cuda" not in calls[1]
    assert "-pix_fmt" not in calls[0] and "-pix_fmt" in calls[1]
    assert "retry without the GPU-only pipeline" in summary and "hevc_nvenc" in summary


@needs_ffmpeg
def test_capabilities_lists_gpus_and_features(client):
    body = client.get("/api/capabilities").get_json()
    assert isinstance(body["gpus"], list)
    assert set(body["features"]) == {"ten_bit", "enhanced", "uhq", "zero_copy"}


def test_swapped_gpu_invalidates_the_encoder_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ENCODER_CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(a, "HW_FEATURES", {k: {} for k in a.HW_FEATURES})
    monkeypatch.setattr(a, "GPUS", [])
    probed = []
    monkeypatch.setattr(a, "_probe_vendor", lambda _f, v, _l: probed.append(v) or {
        "encoders": {}, "ten_bit": {}, "enhanced": {}, "uhq": {}, "zero_copy": {}})
    for driver, runs in (("1", 3), ("1", 3), ("2", 6)):
        monkeypatch.setattr(a.gpu, "list_gpus", lambda d=driver: [{"name": "X", "driver": d}])
        a.probe_encoders()
        assert len(probed) == runs


# ---------- waveform ----------
@needs_ffmpeg
def test_waveform(client, sample, sample_noaudio):
    up = upload(client, sample)
    body = client.get(f"/api/waveform/{up['filename']}").get_json()
    assert 1000 < len(body["peaks"]) <= a.WAVE_POINTS + 1
    assert 5 < max(body["peaks"]) <= 100
    silent = upload(client, sample_noaudio)
    assert client.get(f"/api/waveform/{silent['filename']}").get_json()["peaks"] == []
    assert client.get("/api/waveform/..%2Fconfig.json").status_code == 404


# ---------- library ----------
@pytest.fixture
def library(tmp_path, monkeypatch, sample):
    root = tmp_path / "Videos"
    (root / "Game").mkdir(parents=True)
    (root / "Game" / "clip one.mp4").write_bytes(sample.read_bytes())
    (root / "notes.txt").write_text("not a video")
    (tmp_path / "secret.mp4").write_bytes(b"outside")
    monkeypatch.setattr(a, "library_dir", lambda: root)
    return root


@needs_ffmpeg
def test_library_list_and_import(client, library):
    body = client.get("/api/library").get_json()
    assert [i["path"] for i in body["items"]] == ["Game/clip one.mp4"]
    assert client.get("/api/library?q=nothing").get_json()["total"] == 0
    r = client.post("/api/library/import", json={"path": "Game/clip one.mp4"})
    body = r.get_json()
    assert r.status_code == 200 and body["info"]["duration"] > 5
    # deleting the import must leave the original recording alone
    assert client.delete(f"/api/upload/{body['filename']}").status_code == 200
    assert (library / "Game" / "clip one.mp4").stat().st_size > 1000


@needs_ffmpeg
@pytest.mark.parametrize("bad", ["../secret.mp4", "notes.txt", "", None, "Game"])
def test_library_import_refuses(client, library, bad):
    assert client.post("/api/library/import", json={"path": bad}).status_code == 404


def test_imported_recordings_are_dated_by_import(tmp_path):
    f = tmp_path / f"{int(time.time() * 1000)}_old_ab.mp4"
    f.write_bytes(b"x")
    import os
    os.utime(f, (1, 1))
    assert time.time() - a._stored_at(f) < 60


# ---------- shell actions ----------
@needs_ffmpeg
def test_copy_and_reveal(client, monkeypatch):
    out = a.OUTPUT_DIR / "shell_test.mp4"
    out.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(a.subprocess, "run", lambda c, **k: calls.append((c, k)))
    monkeypatch.setattr(a.subprocess, "Popen", lambda c, **k: calls.append((c, k)))
    try:
        assert client.post("/api/output/shell_test.mp4/copy").status_code == 200
        assert client.post("/api/output/shell_test.mp4/reveal").status_code == 200
        assert calls[0][1]["env"]["CLIP_FILE"] == str(out)
        assert str(out) in calls[1][0]
        assert client.post("/api/output/nope.mp4/copy").status_code == 404
        assert client.post("/api/output/..%2Fconfig.json/reveal").status_code == 404
    finally:
        out.unlink()


# ---------- bitrate planning ----------
def _rate(target="av1", budget=20000.0, kept=10.0, **info):
    base = {"fps": 60.0, "height": 1080, "duration": 10.0, "codec": "h264", "vbitrate": 50000}
    return a.plan_video_rate({**base, **info}, {"outputHeight": "source", "fpsMode": "source"},
                             target, kept, budget)[0]


def test_small_sources_are_not_inflated_to_the_cap():
    assert _rate(vbitrate=4000) == 6000                    # whole file: 1.5x its own rate
    assert _rate(vbitrate=4000, duration=600.0) == 12000   # a cut may be the busy part
    assert _rate(vbitrate=200) == 3000                     # never starve the encoder


def test_rate_cap_leaves_normal_recordings_alone():
    assert _rate() == 20000
    assert _rate(vbitrate=0) == 20000                      # unknown source rate


def test_converting_to_an_older_codec_gets_more_bits():
    assert _rate("h264", vbitrate=4000, budget=99999.0) == 6000
    assert _rate("h264", vbitrate=4000, budget=99999.0,
                 codec="av1") == pytest.approx(4000 * 1.8 * 1.5)


@needs_ffmpeg
def test_predicted_size_matches_a_short_encode(client, sample):
    """A few seconds never fill 20 MB: the editor must not claim they will."""
    up = upload(client, sample)
    item = {"filename": up["filename"], "segments": [{"start": 0, "end": 3}],
            "opts": base_opts(codec="h264", targetSizeMb=20, frameAccurateCut=True)}
    predicted = client.post("/api/predict", json={"items": [item]}).get_json()["items"][0]
    assert predicted["mode"] == "FULL_ENCODE" and predicted["fits"]
    assert predicted["predicted_mb"] < 5


# ---------- FFmpeg builds without SVT-AV1 ----------
CPU_NO_AV1 = {"libsvtav1": False, "libx265": True, "libx264": True}


@pytest.mark.parametrize("gpus,opts,codec,encoder,note", [
    ({}, {}, "hevc", "libx265", "uses HEVC"),
    ({"hevc_amf": True, "av1_amf": False}, {}, "hevc", "hevc_amf", "uses HEVC"),
    ({"h264_qsv": True}, {}, "h264", "h264_qsv", "uses H.264"),
    ({"av1_nvenc": True}, {}, "av1", "av1_nvenc", None),
    # CPU asked for, but only the graphics card can do AV1
    ({"av1_nvenc": True}, {"encoderQualityMode": "software_always"}, "av1", "av1_nvenc",
     "graphics card"),
    ({"av1_nvenc": True}, {"hardware": "cpu"}, "av1", "av1_nvenc", "graphics card"),
    ({}, {"container": "webm"}, "av1", "libsvtav1", "Pick MP4 or MKV"),
    ({}, {"codec": "h264"}, "h264", "libx264", None)])
def test_codec_falls_back_when_av1_cannot_be_encoded(monkeypatch, gpus, opts, codec,
                                                     encoder, note):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {**CPU_NO_AV1, **gpus})
    monkeypatch.setattr(a, "_ENCODER_PROBED", threading.Event())
    opts = {"codec": "av1", "hardware": "auto", "container": "mp4", **opts}
    assert a.resolve_codec(opts) == codec
    got, why = a.planned_encoder(opts)
    assert got == encoder
    assert why is None if note is None else note in why


@pytest.mark.parametrize("probe", [{}, dict.fromkeys(CPU_NO_AV1, False)])
def test_no_probe_result_rules_nothing_out(monkeypatch, probe):
    """Still probing, or the probe failed: keep the codec that was asked for."""
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", probe)
    assert a.resolve_codec({"codec": "av1", "hardware": "auto"}) == "av1"


@needs_ffmpeg
def test_av1_export_still_works_without_an_av1_encoder(client, sample, monkeypatch):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", CPU_NO_AV1)
    up = upload(client, sample)
    item = {"filename": up["filename"], "segments": [{"start": 0, "end": 3}]}
    opts = base_opts(codec="av1", tenBit=True, targetSizeMb=20, vibrance=1.1)
    shown = client.post("/api/predict", json={"items": [{**item, "opts": opts}]}).get_json()
    assert shown["items"][0]["encoder"] == "libx265"
    assert "uses HEVC" in shown["items"][0]["encoder_note"]
    code, job = run_job(client, [item], opts)
    assert code == 200 and job["status"] == "done" and job["outputs"], job
    assert video_stream(job["outputs"][0])["codec_name"] == "hevc"
    assert decodes_clean(job["outputs"][0])
    assert "uses HEVC" in job["summaries"][0] and job["details"]["codec"] == "hevc"


@needs_ffmpeg
def test_webm_without_an_av1_encoder_says_what_to_do(client, sample, monkeypatch):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", CPU_NO_AV1)
    up = upload(client, sample)
    _, job = run_job(client, [{"filename": up["filename"],
                               "segments": [{"start": 0, "end": 3}]}],
                     base_opts(codec="av1", container="webm"))
    assert not job["outputs"] and "Pick MP4 or MKV" in " ".join(job["errors"])


def test_av1_source_is_copied_even_if_av1_cannot_be_encoded(monkeypatch, tmp_path):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", CPU_NO_AV1)
    info = {"duration": 10.0, "size": 5_000_000, "codec": "av1", "fps": 60.0, "height": 1080,
            "has_audio": False, "vbitrate": 4000, "abitrate": 0, "ten_bit": True}
    mode, _, _ = a.decide_mode(tmp_path / "in.mp4", info,
                               {"codec": "av1", "container": "mp4", "targetSizeMb": 20,
                                "fpsMode": "source"}, [(0.0, 10.0)])
    assert mode == "PASSTHROUGH"


@needs_ffmpeg
@pytest.mark.parametrize("cpu,codec", [
    (CPU_NO_AV1, "hevc"), ({**CPU_NO_AV1, "libx265": False}, "h264")])
def test_discord_retry_works_without_an_av1_encoder(sample, tmp_path, monkeypatch, cpu, codec):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", cpu)
    src = tmp_path / "clip.mp4"
    shutil.copy(sample, src)
    out = a._shrink_output(src, 1.0)
    assert video_stream(out)["codec_name"] == codec and decodes_clean(out)


@needs_ffmpeg
def test_job_started_during_the_encoder_tests_waits_for_them(client, sample, monkeypatch):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {})
    monkeypatch.setattr(a, "ENCODER_PROBE_STATE", {"status": "pending", "error": None})

    def finish_probe(force=False):
        a.AVAILABLE_ENCODERS.update(CPU_NO_AV1)
        a.ENCODER_PROBE_STATE["status"] = "ready"
    monkeypatch.setattr(a, "ensure_encoders_probed", finish_probe)
    up = upload(client, sample)
    _, job = run_job(client, [{"filename": up["filename"], "segments": [{"start": 0, "end": 3}]}],
                     base_opts(codec="av1"))
    assert video_stream(job["outputs"][0])["codec_name"] == "hevc", job


def test_gpu_failure_is_reported_when_no_cpu_encoder_can_take_over(tmp_path, monkeypatch):
    def broken(_job, cmd, *_):
        raise RuntimeError("driver crashed in " + cmd[cmd.index("-c:v") + 1])
    monkeypatch.setattr(a, "run_ffmpeg_with_progress", broken)
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {**CPU_NO_AV1, "av1_nvenc": True})
    info = {**SRC, "duration": 60.0, "size": 9_000_000, "fps": 60.0, "has_audio": False,
            "vbitrate": 9000, "abitrate": 0, "hdr": False}
    with pytest.raises(RuntimeError, match="driver crashed in av1_nvenc"):
        a.process_clip("t", tmp_path / "in.mp4", tmp_path / "out.mp4", [(0, 10)],
                       base_opts(codec="av1", hardware="auto", targetSizeMb=20, vibrance=1.2),
                       info, tmp_path, lambda _: None)


# ---------- names people see ----------
@pytest.mark.parametrize("raw,want", [
    ("1797946832142_Ace_on_Mirage_c2a745.mp4", "Ace_on_Mirage"),
    ("1797946832142_clip_1_deface.mkv", "clip_1"),      # our own suffix, even if a word
    ("Ace_on_Mirage_c2a745.mp4", "Ace_on_Mirage_c2a745"),    # not one of our uploads
    ("1797946832142_old_style.mp4", "old_style")])
def test_internal_upload_ids_stay_out_of_clip_names(raw, want):
    assert a.clean_output_stem(raw) == want


def test_jobs_are_named_for_a_reloaded_page():
    view = a._job_view({"items": [{"filename": "1797946832142_Ace_c2a745.mp4"}], "status": "done"})
    assert view == {"label": "Ace.mp4", "status": "done"}
    assert a._job_view({"status": "done"})["label"] == "Clip"


# ---------- page and script stay in step ----------
def test_page_has_every_element_and_setting_the_script_uses(client):
    """A renamed id or setting breaks the page silently: nothing else checks it."""
    html = client.get("/").get_data(as_text=True)
    js = (Path(a.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'\bid="([\w-]+)"', html + js))
    used = set(re.findall(r'\$\("#([\w-]+)"\)', js))
    assert len(used) > 50 and used <= ids, sorted(used - ids)
    names = set(re.findall(r'\bname="(\w+)"', html))
    per_clip_only = {"frameAccurateCut"}
    assert set(a.DEFAULT_CONFIG) - per_clip_only <= names
