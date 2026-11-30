# AV1 encoding: benchmarks, comparisons and what we chose

Written for: you, returning to this later to remember why the presets are set the way they are.

Measured on an RTX 5070 Ti with ffmpeg 2026-05 (SVT-AV1 v4.1), using three 1440p60 CS2 and desktop clips. Full tables are in [Benchmark Report.md](Benchmark%20Report.md). Raw data and scripts are in `benchmarks/` (git-ignored). 357 runs, no unresolved failures.

## 1. Encoder settings

Scored with VMAF on 10 s excerpts. "Rate %" is the bitrate needed for the same quality compared with the app's original settings. Negative is better.

| Setting | Rate % | Seconds per 10 s clip | Notes |
|---|---|---|---|
| Original (`base`) | 0 | 3.7 | starting point |
| `uhq` tuning | -11 | 6.2 | slower |
| 5 s keyframes (`g300`) | -5 | 3.5 | free win |
| No temporal AQ | +8 | 3.0 | keep it on |
| 8-bit output | +5 | 3.0 | keep 10-bit |
| Denoise on | +6 | 7.4 | kept off: screen capture has no sensor noise |
| **Quality preset (shipping)** | **-17** | 4.3 | UHQ + 5 s keyframes |
| **Fast preset** | **-15** | 3.2 | lookahead level 3 |
| CPU, SVT-AV1 preset 4 | -34 | 32 | about 7.5x slower than the GPU quality preset |

Conclusion: the GPU quality setting saves 17% and the CPU saves a further ~21%, at 7.5 times the time. Presets use the GPU; CPU is kept as "Best Quality".

## 2. Resolution

First tests were scored at 1080p, which hid the cost of downscaling. Re-tested by scoring at 1440p (what a 1440p screen shows):

| Clip | Extra bitrate 1080p needs for the same score |
|---|---|
| CS2 | +15% |
| Desktop (July) | +85% |
| Desktop (October) | +190% |

Your own viewing agreed: 30 s clips looked the same at 1440p and 1080p, and in the stills 1080p is visibly softer on HUD text. **Presets keep source resolution.**

## 3. Frame rate

30 fps gives a higher per-frame score, but VMAF cannot judge smoothness, and you found 30 fps looked bad. **Presets use 60 fps** and drop to 30 only below 1.5 Mbps of video.

## 4. GPU overshoot and the peak limit

With a 2x peak, the GPU overshot the 20 MB cap by up to 16% and every clip encoded twice. Capping the peak at the target fixed it, at about 6% efficiency cost.

Looser peaks were tested for long clips. They overshoot unpredictably (17% on one 75 s clip), so the one-encode rule was kept for clips up to 60 s. Longer clips may use the 2x peak and encode twice, which you said is fine.

## 5. Comparison videos (your 90 s CS2 clip, 20 MB)

| Video | Size | Notes |
|---|---|---|
| 1440p60 | 19.86 MB | one encode |
| 1080p60 | 19.13 MB | one encode, first try |
| 1440p30 | 18.94 MB | 30 fps |

## 6. Judging by eye

Eight stills from the 90 s clip, shown blind with a hidden copy of the original. Judges: 4 Claude Haiku agents, GPT-6 Luna (Codex), Inkling 2 Mini (local, Basalt). Haiku agent 2 found the hidden copy on 1 of 8 frames, below chance, so it was dropped.

| Judge | Hidden copy found | Notes |
|---|---|---|
| Haiku 1 | 6/8 | |
| Haiku 3 | 6/8 | |
| Haiku 4 | 8/8 | |
| GPT-6 Luna | 7/8 | |
| Inkling | 7/8 | |

Head to head (judgments favouring the first option out of 40):

| Matchup | Result |
|---|---|
| 1440p60 vs 1080p60 | 25 to 1440p60 |
| 1440p30 vs 1080p60 | 25 to 1440p30 |
| 1440p60 vs 1440p30 | 18 to 1440p60, 22 to 1440p30 (near tie) |

All three encodes were clearly below the original, and the winner changed from frame to frame.

**Prism Bonsai 2.5** was also asked, but it has no vision input. Its text-only opinion was to choose 1080p60. It has been excluded from the vote.

## 7. What we chose and why

- **Codec:** AV1 for every preset. Discord accepts it, and it is the most efficient option here.
- **Size cap:** 20 MB, the new free-tier limit.
- **Resolution:** source. Downscaling costs too much bitrate.
- **Frame rate:** 60 fps. 30 fps tested worse to the eye.
- **Encoder:** GPU for Smart and Fast, with CPU only as "Best Quality" and as a fallback when the GPU fails.
- **Peak:** capped at the target for clips up to 60 s, so they encode once.
- **Judging:** 1440p60 kept. It was the joint best by eye and quality score, and it needs no change.

## 8. Limits and open questions

- Eight stills from the centre of one clip is weak evidence. It says nothing about motion.
- Only three source clips were used, and Discord's own playback was not tested.
- The CPU preset was not compared by eye.
- Clips over about 100 s still fall to 30 fps, and nobody has checked whether 60 fps would fit.
- Nothing has been committed.

## Reproducing this

The scripts and how to rerun them are in `benchmarks/README.md`. Results are stored, so reruns only add new cases. Rerun the judges after any encoder change, since they are based on one encoder build.
