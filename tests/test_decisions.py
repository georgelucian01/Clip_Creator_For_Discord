"""Exhaustive unit tests for the pure decision logic in app.py.

These touch no ffmpeg and no filesystem - they cover the full combination space
of every classification / picker / filter-builder so the integration tests can
stay a small curated set.
"""
from pathlib import Path

import pytest

import app as a

MB = a.MB


# ---------- normalize_codec ----------
@pytest.mark.parametrize("raw,fam", [
    ("h264", "h264"), ("avc", "h264"), ("avc1", "h264"),
    ("hevc", "hevc"), ("h265", "hevc"),
    ("av1", "av1"), ("", ""), ("vp9", "vp9"), (None, ""),
])
def test_normalize_codec(raw, fam):
    assert a.normalize_codec(raw) == fam


# ---------- normalize_segments ----------
def test_normalize_segments_legacy():
    assert a.normalize_segments({"start": 1, "end": 5}) == [(1.0, 5.0)]


def test_normalize_segments_list():
    item = {"segments": [{"start": 0, "end": 2}, {"start": 4, "end": 7}]}
    assert a.normalize_segments(item) == [(0.0, 2.0), (4.0, 7.0)]


def test_normalize_segments_empty_list():
    with pytest.raises(ValueError):
        a.normalize_segments({"segments": []})


def test_normalize_segments_not_a_list():
    with pytest.raises(ValueError):
        a.normalize_segments({"segments": "nope"})


def test_normalize_segments_missing_keys():
    with pytest.raises((KeyError, TypeError)):
        a.normalize_segments({"segments": [{"start": 0}]})


# ---------- decide_mode ----------
def _info(**kw):
    base = {"duration": 60.0, "codec": "h264", "size": 5 * MB,
            "vbitrate": 800.0, "abitrate": 128.0}
    base.update(kw)
    return base


def _opts(**kw):
    base = {"codec": "h264", "container": "mp4", "targetSizeMb": 0,
            "vibrance": 1.0, "stretch": False, "frameAccurateCut": False}
    base.update(kw)
    return base


def test_decide_mode_multi_segment_always_full_encode():
    mode, reason, _ = a.decide_mode(Path("x.mp4"), _info(), _opts(),
                                    [(0, 10), (20, 30)])
    assert mode == "FULL_ENCODE"
    assert "multi-segment" in reason


def test_decide_mode_passthrough_whole_clip():
    mode, _, _ = a.decide_mode(Path("x.mp4"), _info(), _opts(), [(0, 60)])
    assert mode == "PASSTHROUGH"


def test_decide_mode_passthrough_when_under_target():
    mode, _, _ = a.decide_mode(Path("x.mp4"), _info(size=5 * MB),
                               _opts(targetSizeMb=10), [(0, 60)])
    assert mode == "PASSTHROUGH"


def test_decide_mode_full_encode_when_over_target_no_cut():
    mode, reason, _ = a.decide_mode(Path("x.mp4"), _info(size=50 * MB),
                                    _opts(targetSizeMb=10), [(0, 60)])
    assert mode == "FULL_ENCODE"
    assert "exceeds" in reason


def test_decide_mode_stream_copy_cut():
    mode, _, extra = a.decide_mode(Path("x.mp4"), _info(),
                                   _opts(), [(5, 20)])
    assert mode == "STREAM_COPY_CUT"
    assert "predicted_mb" in extra


def test_decide_mode_frame_accurate_forces_encode():
    mode, reason, _ = a.decide_mode(Path("x.mp4"), _info(),
                                    _opts(frameAccurateCut=True), [(5, 20)])
    assert mode == "FULL_ENCODE"
    assert "frameAccurateCut" in reason


def test_decide_mode_frame_accurate_keeps_short_trims():
    mode, _, _ = a.decide_mode(Path("x.mp4"), _info(),
                               _opts(frameAccurateCut=True), [(0.05, 60)])
    assert mode == "FULL_ENCODE"


@pytest.mark.parametrize("opts_over", [
    {"stretch": True},
    {"vibrance": 1.4},
])
def test_decide_mode_filters_force_encode(opts_over):
    mode, reason, _ = a.decide_mode(Path("x.mp4"), _info(),
                                    _opts(**opts_over), [(0, 60)])
    assert mode == "FULL_ENCODE"
    assert "filter" in reason


def test_decide_mode_codec_change_forces_encode():
    mode, reason, _ = a.decide_mode(Path("x.mp4"), _info(codec="hevc"),
                                    _opts(codec="h264"), [(0, 60)])
    assert mode == "FULL_ENCODE"
    assert "codec change" in reason


def test_decide_mode_container_change_forces_encode():
    mode, reason, _ = a.decide_mode(Path("x.mkv"), _info(),
                                    _opts(container="mp4"), [(0, 60)])
    assert mode == "FULL_ENCODE"
    assert "container change" in reason


def test_decide_mode_cut_predicted_over_target_encodes():
    # huge bitrate so the predicted copy size blows the 1 MB target
    mode, _, _ = a.decide_mode(Path("x.mp4"),
                               _info(vbitrate=20000.0, abitrate=256.0),
                               _opts(targetSizeMb=1), [(5, 40)])
    assert mode == "FULL_ENCODE"


# ---------- pick_resolution ----------
@pytest.mark.parametrize("override,src,expect", [
    ("source", 1440, 1440),
    ("720", 1440, 720),
    ("1080", 720, 720),          # never upscale past source
    ("auto", 1080, 1080),        # auto + no bitrate -> source
])
def test_pick_resolution_overrides(override, src, expect):
    h, _ = a.pick_resolution(None, src, override)
    assert h == expect


@pytest.mark.parametrize("kbps,expect", [
    (8000, 1440), (4000, 1080), (2000, 720), (1200, 540), (600, 480),
])
def test_pick_resolution_auto_bitrate_ladder(kbps, expect):
    h, _ = a.pick_resolution(kbps, 1440, "auto")
    assert h == expect


def test_pick_resolution_caps_at_source():
    h, _ = a.pick_resolution(8000, 720, "auto")
    assert h == 720


# ---------- pick_encoder ----------
def test_pick_encoder_software_always():
    enc, swapped, _ = a.pick_encoder("hevc", "nvidia", "software_always")
    assert enc == "libx265" and swapped is True


def test_pick_encoder_hardware_always():
    enc, swapped, _ = a.pick_encoder("hevc", "amd", "hardware_always")
    assert enc == "hevc_amf" and swapped is False


def test_pick_encoder_auto_stays_on_gpu():
    for codec in ("h264", "av1"):
        enc, swapped, _ = a.pick_encoder(codec, "nvidia", "auto")
        assert enc == f"{codec}_nvenc" and swapped is False


def test_pick_encoder_cpu_hardware_never_swaps():
    enc, swapped, _ = a.pick_encoder("h264", "cpu", "auto")
    assert enc == "libx264" and swapped is False


# ---------- pick_audio_bitrate ----------
@pytest.mark.parametrize("total,expect", [
    (5000, 192), (3000, 128), (1500, 96), (1000, 64), (500, 48), (None, 128),
])
def test_pick_audio_bitrate_auto(total, expect):
    assert a.pick_audio_bitrate(total, "auto") == expect


@pytest.mark.parametrize("mode", [64, "96", 256])
def test_pick_audio_bitrate_explicit(mode):
    assert a.pick_audio_bitrate(1000, mode) == int(mode)


# ---------- resolve_audio_codec ----------
def test_resolve_audio_codec_explicit_opus():
    enc, _ = a.resolve_audio_codec("opus", "mp4", 192)
    assert enc == "libopus"


def test_resolve_audio_codec_webm_forces_opus():
    enc, _ = a.resolve_audio_codec("aac", "webm", 192)
    assert enc == "libopus"


def test_resolve_audio_codec_low_bitrate_forces_opus():
    enc, _ = a.resolve_audio_codec("aac", "mp4", 64)
    assert enc == "libopus"


def test_resolve_audio_codec_normal_aac():
    enc, _ = a.resolve_audio_codec("aac", "mp4", 128)
    assert enc == "aac"


# ---------- speed_preset ----------
@pytest.mark.parametrize("enc", ["libx264", "libx265", "libsvtav1",
                                 "hevc_amf", "h264_nvenc", "av1_qsv"])
@pytest.mark.parametrize("speed", ["quality", "balanced", "fast"])
def test_speed_preset_every_encoder_and_speed(enc, speed):
    assert a.speed_preset(enc, speed)  # non-empty string


def test_speed_preset_unknown_speed_defaults_quality():
    assert a.speed_preset("libx264", "bogus") == a.speed_preset("libx264", "quality")


# ---------- quality_args / bitrate_mode_args ----------
@pytest.mark.parametrize("enc", ["libx264", "libx265", "libsvtav1",
                                 "hevc_amf", "h264_amf", "av1_amf",
                                 "hevc_nvenc", "av1_nvenc", "h264_qsv"])
def test_quality_args_non_empty(enc):
    assert a.quality_args(enc, "balanced")


@pytest.mark.parametrize("enc", ["libx264", "libx265", "libsvtav1",
                                 "hevc_amf", "h264_nvenc", "av1_qsv"])
def test_bitrate_mode_args_non_empty(enc):
    assert a.bitrate_mode_args(enc, "fast")


# ---------- structural_args ----------
def test_structural_args_ten_bit_pixfmt():
    args = a.structural_args("libx265", "hevc", {}, 30, 10, ten_bit=True)
    assert "yuv420p10le" in args


def test_structural_args_eight_bit_pixfmt():
    args = a.structural_args("libx264", "h264", {}, 30, 10, ten_bit=False)
    assert "yuv420p" in args


def test_structural_args_short_clip_single_gop():
    # a <3s clip becomes one GOP: -g equals the total frame count
    args = a.structural_args("libx264", "h264", {}, 30, 2.0)
    gi = args.index("-g")
    assert args[gi + 1] == "60"


def test_structural_args_h264_has_bframes():
    args = a.structural_args("libx264", "h264", {}, 30, 10)
    assert "-bf" in args


# ---------- resolve_target_fps ----------
def test_resolve_target_fps_source_keeps():
    assert a.resolve_target_fps({"fpsMode": "source"}, 60, 5000) == (None, None)


def test_resolve_target_fps_manual_below_source():
    fps, note = a.resolve_target_fps({"fpsMode": "30"}, 60, 5000)
    assert fps == 30 and note


def test_resolve_target_fps_manual_at_or_above_source_keeps():
    fps, _ = a.resolve_target_fps({"fpsMode": "60"}, 60, 5000)
    assert fps is None


def test_resolve_target_fps_custom():
    fps, _ = a.resolve_target_fps({"fpsMode": "custom", "fpsCustom": 40}, 60, 5000)
    assert fps == 40


def test_resolve_target_fps_honors_custom_below_30():
    fps, _ = a.resolve_target_fps({"fpsMode": "custom", "fpsCustom": 24}, 60, 5000)
    assert fps == 24


def test_resolve_target_fps_auto_tight_budget_drops_to_30():
    fps, _ = a.resolve_target_fps({"fpsMode": "auto"}, 60, 800)
    assert fps == 30


def test_resolve_target_fps_auto_adequate_budget_keeps():
    assert a.resolve_target_fps({"fpsMode": "auto"}, 60, 6000) == (None, None)


# ---------- build_filters ----------
def _finfo(**kw):
    base = {"fps": 30.0, "is_hdr": False, "width": 320, "height": 240,
            "detected_crop": None}
    base.update(kw)
    return base


def test_build_filters_hdr_tonemap_applied():
    vf, _ = a.build_filters({"hdrToneMap": True}, _finfo(is_hdr=True),
                            240, 240, None, "hevc", ten_bit=False)
    assert any("tonemap" in f for f in vf)


def test_build_filters_hdr_ten_bit_passthrough_no_tonemap():
    vf, notes = a.build_filters({"hdrToneMap": True}, _finfo(is_hdr=True),
                                240, 240, None, "hevc", ten_bit=True)
    assert not any("tonemap" in f for f in vf)
    assert any("HDR" in n for n in notes)


def test_build_filters_fps_filter():
    vf, _ = a.build_filters({"fpsMode": "30"}, _finfo(fps=60.0),
                            240, 240, 5000, "h264")
    assert "fps=30" in vf


def test_build_filters_vibrance():
    vf, _ = a.build_filters({"vibrance": 1.5}, _finfo(), 240, 240, None, "h264")
    assert any(f.startswith("eq=saturation") for f in vf)


def test_build_filters_downscale():
    vf, _ = a.build_filters({}, _finfo(height=1440), 1440, 720, None, "h264")
    assert any("scale=-2:720" in f for f in vf)


def test_build_filters_stretch_with_detected_crop():
    info = _finfo(width=320, height=240, detected_crop=(280, 180, 20, 30))
    vf, notes = a.build_filters({"stretch": True}, info, 240, 240, None, "h264")
    assert any(f.startswith("crop=280:180:20:30") for f in vf)
    assert any("setsar=1" == f for f in vf)


@pytest.mark.parametrize("width", [640, 1120])
def test_build_filters_stretch_without_bars(width):
    vf, _ = a.build_filters({"stretch": True}, _finfo(width=width, height=480),
                            480, 360, None, "h264")
    assert "scale=640:360:flags=lanczos" in vf
    assert "setsar=1" in vf


def test_size_budget_does_not_charge_for_missing_audio():
    total, audio, video = a.size_budget(10, 60, False, 192)
    assert audio == 0 and video == total
    assert total == pytest.approx(1293.333)


def test_10mb_budget_uses_even_cadence_and_more_bits_per_frame():
    _, _, video = a.size_budget(10, 60, True, "auto")
    fps, _ = a.resolve_target_fps({"fpsMode": "auto"}, 60, video)
    height, _ = a.pick_resolution(video, 1080, "auto", "av1", fps)
    assert fps == 30
    assert height == 1080


@pytest.mark.parametrize("kbps,fps,expect", [
    (9000, 60, 1440), (1600, 60, 1440), (800, 60, 1440), (600, 30, 1440),
    (500, 60, 1080), (450, 30, 1080), (200, 30, 1080), (150, 30, 720),
])
def test_av1_resolution_ladder(kbps, fps, expect):
    assert a.pick_resolution(kbps, 1440, "auto", "av1", fps)[0] == expect


def test_fps_auto_never_picks_48():
    assert a.resolve_target_fps({"fpsMode": "auto"}, 60, 1800) == (None, None)


def test_av1_nvenc_uhq_has_compatible_fallback():
    assert "uhq" in a.bitrate_mode_args("av1_nvenc", "quality")
    assert "uhq" not in a.bitrate_mode_args("av1_nvenc", "quality", enhanced=False)
    assert "uhq" not in a.bitrate_mode_args("hevc_nvenc", "quality")
    assert "-bf" not in a.structural_args("av1_nvenc", "av1", {}, 60, 10)
    assert "-lookahead_level" in a.bitrate_mode_args("av1_nvenc", "balanced")
    for args in (a.bitrate_mode_args("av1_nvenc", "balanced", enhanced=False),
                 a.bitrate_mode_args("hevc_nvenc", "balanced"),
                 a.bitrate_mode_args("av1_nvenc", "quality")):
        assert "-lookahead_level" not in args


def test_auto_codec_prefers_available_gpu_hevc_over_software_av1(monkeypatch):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"hevc_nvenc": True, "libsvtav1": True})
    assert a.resolve_codec({"codec": "auto", "hardware": "auto"}) == "hevc"
    assert a.resolve_codec({"codec": "auto", "hardware": "cpu"}) == "av1"


def test_nvenc_profiles_select_different_multipass_modes():
    assert "fullres" in a.bitrate_mode_args("av1_nvenc", "quality")
    assert "qres" in a.bitrate_mode_args("av1_nvenc", "balanced")
    assert "-multipass" not in a.bitrate_mode_args("av1_nvenc", "quality", multipass=False)


def test_oversized_stream_copy_is_reencoded_and_measured(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    output = tmp_path / "output.mp4"
    staging = tmp_path / "work"
    staging.mkdir()
    calls = []

    def fake_encode(_job_id, cmd, _duration, _progress):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"\0" * (800_000 if len(calls) == 3 else 1_200_000))
        assert not output.exists()

    monkeypatch.setattr(a, "run_ffmpeg_with_progress", fake_encode)
    summary = a.process_clip("test", source, output, [(3, 13)],
                             _opts(targetSizeMb=1, twoPass=False, hardware="cpu",
                                   normalizeAudio=False),
                             _info(vbitrate=500), staging, lambda _: None)
    assert "stream copy exceeded" in summary
    assert "size retry" in summary
    assert output.stat().st_size == 800_000
    assert int(calls[2][calls[2].index("-b:v") + 1][:-1]) < int(calls[1][calls[1].index("-b:v") + 1][:-1])


def test_build_filters_low_bitrate_denoise():
    vf, _ = a.build_filters({"lowBitrateDenoise": True, "denoiseStrength": "medium"},
                            _finfo(), 240, 240, 900, "h264")
    assert any("hqdn3d" in f for f in vf)


def test_build_filters_no_denoise_at_high_bitrate():
    vf, _ = a.build_filters({"lowBitrateDenoise": True}, _finfo(),
                            240, 240, 8000, "h264")
    assert not any("hqdn3d" in f for f in vf)


# ---------- build_video_graph / build_av_graph ----------
def test_build_video_graph_two_segments():
    graph, vmap = a.build_video_graph([(0, 2), (4, 7)], ["scale=320:240"])
    assert "concat=n=2:v=1:a=0" in graph
    assert "trim=0.000:2.000" in graph and "trim=4.000:7.000" in graph
    assert graph.endswith("[vout]")
    assert vmap == ["-map", "[vout]"]


def test_build_video_graph_empty_vfx_uses_null():
    graph, _ = a.build_video_graph([(0, 2), (3, 5)], [])
    assert "[cv]null[vout]" in graph


def test_build_av_graph_with_audio_filters():
    graph, vmap, amap = a.build_av_graph([(0, 2), (4, 6)], [],
                                         ["loudnorm=I=-16:TP=-1.5:LRA=11",
                                          "volume=6.0dB"])
    assert "concat=n=2:v=1:a=1" in graph
    assert "volume=6.0dB" in graph
    assert amap == ["-map", "[aout]"]


def test_build_av_graph_no_audio_filters_maps_concat_directly():
    graph, vmap, amap = a.build_av_graph([(0, 2), (4, 6)], [], [])
    assert amap == ["-map", "[ca]"]
    assert "[aout]" not in graph


# ---------- volume booster (Phase 4) ----------
@pytest.mark.parametrize("val,db", [
    ("none", 0.0), ("off", 0.0), ("", 0.0), (None, 0.0),
    ("low", 3.0), ("medium", 6.0), ("high", 10.0),
    ("8.5", 8.5), (12, 12.0), (-3, -3.0), ("garbage", 0.0),
])
def test_resolve_volume_db(val, db):
    assert a.resolve_volume_db(val) == db


def test_audio_filters_loudnorm_then_volume():
    afx = a.audio_filters(True, 6.0)
    assert afx[0].startswith("loudnorm")
    assert afx[1] == "volume=6.0dB"
    assert afx[-1].startswith("alimiter")


def test_audio_filters_normalize_only():
    assert a.audio_filters(True, 0.0) == ["loudnorm=I=-16:TP=-1.5:LRA=11"]


def test_audio_filters_volume_only():
    assert a.audio_filters(False, 10.0)[0] == "volume=10.0dB"
    assert a.audio_filters(False, -3.0) == ["volume=-3.0dB"]


def test_audio_output_args_downmixes_only_surround():
    assert a.audio_output_args({"channels": 2}) == ["-ar", "48000"]
    assert a.audio_output_args({"channels": 6})[-2:] == ["-ac", "2"]


def test_audio_filters_none():
    assert a.audio_filters(False, 0.0) == []


# ---------- config / migration ----------
def test_default_config_has_phase4_keys():
    assert "volumeBoost" in a.DEFAULT_CONFIG
    assert "cleanupDays" in a.DEFAULT_CONFIG


def test_migrate_config_empty_fills_all_defaults():
    merged, n_new = a.migrate_config({})
    assert merged == a.DEFAULT_CONFIG
    assert n_new == len(a.DEFAULT_CONFIG)


def test_migrate_config_preserves_user_values():
    merged, n_new = a.migrate_config({"codec": "av1", "vibrance": 1.3})
    assert merged["codec"] == "av1" and merged["vibrance"] == 1.3
    assert n_new == len(a.DEFAULT_CONFIG) - 2


def test_migrate_config_ignores_unknown_keys():
    merged, _ = a.migrate_config({"bogusKey": 123})
    assert "bogusKey" not in merged


# ---------- verify_encoder ----------
def test_verify_encoder_cpu_unchanged():
    enc, note = a.verify_encoder("libx264")
    assert enc == "libx264" and note is None


def test_verify_encoder_falls_back_when_unavailable(monkeypatch):
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"av1_amf": False, "libsvtav1": True})
    enc, note = a.verify_encoder("av1_amf")
    assert enc == "libsvtav1" and note


def test_verify_encoder_prefers_another_gpu_over_the_cpu(monkeypatch):
    # hardware=nvidia saved in the config, then the card was swapped for a Radeon
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"av1_nvenc": False, "av1_amf": True})
    enc, note = a.verify_encoder("av1_nvenc")
    assert enc == "av1_amf" and note


@pytest.mark.parametrize("segments,steps", [([(0, 60)], 1), ([(5, 20)], 2)])
def test_copy_paths_normalize_audio_without_touching_video(tmp_path, monkeypatch,
                                                           segments, steps):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"x")
    staging = tmp_path / "work"
    staging.mkdir()
    calls = []

    def fake_encode(_job_id, cmd, _duration, _progress):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")

    monkeypatch.setattr(a, "run_ffmpeg_with_progress", fake_encode)
    a.process_clip("test", source, tmp_path / "out.mp4", segments, _opts(),
                   _info(has_audio=True), staging, lambda _: None)
    assert len(calls) == steps
    last = calls[-1]
    assert last[last.index("-c:v") + 1] == "copy"
    assert "loudnorm" in last[last.index("-af") + 1]


@pytest.mark.parametrize("gpu_bytes,encoders", [
    (900_000, ["av1_nvenc"]), (1_200_000, ["av1_nvenc", "libsvtav1"]),
])
def test_discord_retry_uses_gpu_and_falls_back_when_too_big(tmp_path, monkeypatch,
                                                           gpu_bytes, encoders):
    used = []

    def fake_run(cmd, **_kw):
        used.append(cmd[cmd.index("-c:v") + 1])
        Path(cmd[-1]).write_bytes(b"x" * (gpu_bytes if used[-1] == "av1_nvenc" else 900_000))
        return type("R", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(a.subprocess, "run", fake_run)
    monkeypatch.setattr(a, "probe_video", lambda _p: _info(has_audio=True))
    monkeypatch.setattr(a, "load_config", lambda: {"hardware": "nvidia"})
    monkeypatch.setattr(a, "get_bins", lambda: ("ffmpeg", "ffprobe"))
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"av1_nvenc": True})
    a._shrink_output(tmp_path / "clip.mp4", 1.0)
    assert used == encoders


@pytest.mark.parametrize("hardware,encoder,seconds,peak", [
    ("nvidia", "av1_nvenc", 30, 1), ("nvidia", "av1_nvenc", 90, 2), ("amd", "av1_amf", 30, 2),
])
def test_av1_nvenc_peak_depends_on_clip_length(tmp_path, monkeypatch,
                                               hardware, encoder, seconds, peak):
    staging = tmp_path / "work"
    staging.mkdir()
    calls = []

    def fake_encode(_job_id, cmd, _duration, _progress):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x")

    monkeypatch.setattr(a, "run_ffmpeg_with_progress", fake_encode)
    monkeypatch.setattr(a, "output_decodes_ok", lambda _p: True)
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {encoder: True})
    a.process_clip("test", tmp_path / "in.mp4", tmp_path / "out.mp4", [(0, seconds)],
                   _opts(codec="av1", hardware=hardware, targetSizeMb=20, vibrance=1.2),
                   _info(has_audio=True, duration=120.0), staging, lambda _: None)
    cmd = calls[0]
    assert cmd[cmd.index("-c:v") + 1] == encoder
    rate = int(cmd[cmd.index("-b:v") + 1][:-1])
    assert abs(int(cmd[cmd.index("-maxrate") + 1][:-1]) - rate * peak) <= 1


def test_long_clip_retry_caps_the_peak_at_the_same_rate(tmp_path, monkeypatch):
    staging = tmp_path / "work"
    staging.mkdir()
    calls = []

    def fake_encode(_job_id, cmd, _duration, _progress):
        calls.append(cmd)
        Path(cmd[-1]).write_bytes(b"x" * (21_000_000 if len(calls) == 1 else 19_000_000))

    monkeypatch.setattr(a, "run_ffmpeg_with_progress", fake_encode)
    monkeypatch.setattr(a, "output_decodes_ok", lambda _p: True)
    monkeypatch.setattr(a, "AVAILABLE_ENCODERS", {"av1_nvenc": True})
    a.process_clip("test", tmp_path / "in.mp4", tmp_path / "out.mp4", [(0, 90)],
                   _opts(codec="av1", hardware="nvidia", targetSizeMb=20, vibrance=1.2),
                   _info(has_audio=True, duration=120.0), staging, lambda _: None)
    first, second = ({k: c[c.index(k) + 1] for k in ("-b:v", "-maxrate")} for c in calls)
    assert len(calls) == 2 and second["-b:v"] == first["-b:v"] == second["-maxrate"]
    assert first["-maxrate"] != first["-b:v"]
