# AV1 benchmark results

357 successful runs, 0 unresolved failures. 10 s excerpts of 3 clips, 1440p60 source, VMAF computed at 1080p.

Rate % = bitrate needed for the same quality compared with `base` (the app's old settings); negative is better. Size error % = how far the output landed from the requested bitrate.

## Encoder settings (1080p)

All NVENC AV1, except `cpu_baseline`: SVT-AV1 preset 4, the app's CPU preset.

| variant | VMAF rate % | NEG rate % | PSNR rate % | s/encode | size error % | VMAF @800/1600/4000 | worst 5% @1600 | runs |
|---|---|---|---|---|---|---|---|---|
| base | +0.0 | +0.0 | +0.0 | 3.7 | -3.5 | 75.4 / 87.7 / 93.7 | 79.8 | 9 |
| uhq | -10.8 | -11.0 | -11.1 | 6.2 | -1.5 | 78.9 / 88.5 / 93.9 | 81.9 | 9 |
| uhq_la32 | -11.0 | -11.2 | -11.4 | 7.1 | -1.3 | 79.0 / 88.5 / 93.9 | 82.0 | 9 |
| g300 | -5.2 | -4.9 | -4.9 | 3.5 | -6.5 | 76.1 / 87.6 / 93.7 | 79.3 | 9 |
| g600 | -7.2 | -6.6 | -5.4 | 3.3 | -7.5 | 76.6 / 87.6 / 93.7 | 79.3 | 9 |
| 8bit | +5.2 | +4.9 | +9.5 | 3.0 | -2.7 | 75.0 / 87.4 / 93.4 | 79.8 | 9 |
| la32 | +0.2 | +0.0 | -0.3 | 3.3 | -3.5 | 75.4 / 87.7 / 93.7 | 79.8 | 9 |
| no_taq | +7.8 | +7.3 | +13.1 | 3.0 | -2.7 | 73.9 / 87.2 / 93.5 | 79.7 | 9 |
| no_saq | -7.5 | -7.3 | -7.3 | 2.9 | -5.9 | 76.8 / 88.1 / 93.9 | 80.0 | 9 |
| bf7 | -1.6 | -1.8 | -2.8 | 2.8 | -3.3 | 76.0 / 87.9 / 93.7 | 79.7 | 9 |
| lalevel3 | -8.8 | -9.0 | -7.6 | 3.7 | -1.1 | 78.0 / 88.3 / 93.9 | 82.3 | 9 |
| nomultipass | +1.1 | +1.0 | +0.6 | 2.4 | +4.7 | 76.9 / 88.1 / 93.7 | 80.2 | 9 |
| nocap | +0.3 | +0.2 | +0.5 | 2.7 | -3.9 | 75.2 / 87.6 / 93.7 | 79.9 | 9 |
| cap1.2 | -1.7 | -2.0 | -2.6 | 2.7 | +6.0 | 78.0 / 88.4 / 93.7 | 80.1 | 9 |
| shipping | -16.9 | -16.7 | -18.1 | 4.3 | -4.2 | 80.0 / 88.7 / 94.0 | 81.8 | 9 |
| shipping_balanced | -4.5 | -4.4 | -5.0 | 2.3 | -6.8 | 75.9 / 87.6 / 93.6 | 79.1 | 9 |
| denoise | +5.7 | +5.2 | +6.7 | 7.4 | -3.6 | 74.9 / 87.3 / 93.3 | 79.4 | 9 |
| cpu_baseline | -34.3 | -32.2 | -33.0 | 32.2 | -4.9 | 83.6 / 90.0 / 94.3 | 84.0 | 9 |
| shipping_lalevel3 | -16.9 | -16.7 | -18.1 | 4.3 | -4.2 | 80.0 / 88.7 / 94.0 | 81.8 | 9 |
| balanced_no_saq | -11.9 | -11.6 | -12.3 | 2.3 | -9.0 | 77.7 / 88.0 / 93.8 | 79.1 | 9 |
| balanced_lalevel3 | -15.2 | -15.2 | -15.2 | 3.2 | -5.1 | 79.2 / 88.5 / 93.9 | 81.1 | 9 |

## Resolution ladder (shipping settings)

Cells are VMAF (actual kbps). Compare cells with similar kbps: an encoder that overshoots gets a higher score for free. `app picks` is the current auto choice at that video bitrate.

| encoder | clip | target k | 1440 | 1080 | 720 | 540 | 360 | best at 60fps | app picks |
|---|---|---|---|---|---|---|---|---|---|
| nv | cs2 | 250 |  |  | 33.6 (391k) | 31.0 (304k) | 27.6 (308k) | 720 | 1080 |
| nv | cs2 | 450 |  |  | 47.4 (507k) | 44.4 (539k) | 38.2 (526k) | 720 | 1080 |
| nv | cs2 | 800 | 59.6 (1152k) | 62.6 (1014k) | 60.7 (927k) | 55.7 (914k) |  | 1080 | 1440 |
| nv | cs2 | 1600 | 71.5 (1771k) | 75.6 (1859k) | 72.6 (1840k) | 66.4 (1819k) |  | 1080 | 1440 |
| nv | cs2 | 4500 | 85.5 (4856k) | 88.6 (4913k) | 83.5 (5167k) | 76.0 (5158k) |  | 1080 | 1440 |
| nv | cs2 | 9000 | 91.6 (10139k) | 94.1 (10087k) | 87.7 (10329k) | 79.4 (10167k) |  | 1080 | 1440 |
| nv | desk_jul | 250 |  |  | 75.7 (300k) | 63.0 (192k) | 64.7 (264k) | 720 | 1080 |
| nv | desk_jul | 450 |  |  | 76.6 (311k) | 80.0 (432k) | 71.2 (437k) | 540 | 1080 |
| nv | desk_jul | 800 | 94.0 (1297k) | 88.9 (591k) | 88.4 (714k) | 85.3 (774k) |  | 1440 | 1440 |
| nv | desk_jul | 1600 | 93.1 (1076k) | 95.3 (1367k) | 91.7 (1376k) | 87.9 (1505k) |  | 1080 | 1440 |
| nv | desk_jul | 4500 | 96.6 (3658k) | 97.1 (3869k) | 93.3 (3857k) | 89.0 (3964k) |  | 1080 | 1440 |
| nv | desk_jul | 9000 | 97.1 (7530k) | 97.4 (7465k) | 93.6 (7799k) | 89.2 (6200k) |  | 1080 | 1440 |
| nv | desk_oct | 250 |  |  | 71.5 (279k) | 55.2 (184k) | 53.5 (265k) | 720 | 1080 |
| nv | desk_oct | 450 |  |  | 72.8 (297k) | 70.6 (431k) | 58.8 (447k) | 720 | 1080 |
| nv | desk_oct | 800 | 93.5 (1421k) | 88.6 (599k) | 84.1 (721k) | 75.6 (810k) |  | 1440 | 1440 |
| nv | desk_oct | 1600 | 92.0 (1044k) | 95.2 (1485k) | 87.5 (1458k) | 78.0 (1598k) |  | 1080 | 1440 |
| nv | desk_oct | 4500 | 96.5 (4067k) | 97.4 (4268k) | 89.3 (4219k) | 79.3 (4213k) |  | 1080 | 1440 |
| nv | desk_oct | 9000 | 97.0 (8311k) | 97.9 (8154k) | 89.6 (8425k) | 79.5 (6960k) |  | 1080 | 1440 |

## Downscaling, scored at 1440p

What a 1440p screen shows. A positive percentage means 1080p needs more bits than 1440p for the same score, so downscaling loses.

| clip | target k | 1440p | 1080p |
|---|---|---|---|
| cs2 | 800 | 50.9 (1152k) | 49.5 (1014k) |
| cs2 | 1600 | 63.2 (1771k) | 62.2 (1859k) |
| cs2 | 4500 | 79.3 (4856k) | 76.1 (4913k) |
| cs2 | 9000 | 87.1 (10139k) | 82.8 (10087k) |
| cs2 | **1080p bitrate for equal score** |  | **+15%** |
| desk_jul | 800 | 93.1 (1297k) | 84.3 (591k) |
| desk_jul | 1600 | 91.9 (1076k) | 91.9 (1367k) |
| desk_jul | 4500 | 96.4 (3658k) | 94.1 (3869k) |
| desk_jul | 9000 | 96.9 (7530k) | 94.5 (7465k) |
| desk_jul | **1080p bitrate for equal score** |  | **+85%** |
| desk_oct | 800 | 92.6 (1421k) | 82.6 (599k) |
| desk_oct | 1600 | 90.7 (1044k) | 89.7 (1485k) |
| desk_oct | 4500 | 96.2 (4067k) | 92.3 (4268k) |
| desk_oct | 9000 | 96.9 (8311k) | 92.8 (8154k) |
| desk_oct | **1080p bitrate for equal score** |  | **+190%** |

## Peak-rate limit and size accuracy (1440p, 1.6-19 Mbps)

`max2x` let the GPU burst to twice the target; `max1x` caps the peak at the target.

| variant | VMAF rate % vs max2x | worst under % | worst over % | VMAF @4500 | runs |
|---|---|---|---|---|---|
| quality_max2x | +0.0 | -34.7 | +15.3 | 90.6 | 12 |
| quality_max1x | +6.0 | -27.2 | +0.8 | 89.9 | 12 |
| quality_max1x_buf2 | +3.8 | -18.9 | +2.5 | 90.0 | 12 |
| fast_max2x | +0.0 | -34.1 | +16.4 | 90.4 | 12 |
| fast_max1x | +4.3 | -32.0 | +0.1 | 89.6 | 12 |

## 30 fps vs 60 fps

The 30 fps score is against every second reference frame, so it only shows per-frame sharpness. **VMAF cannot judge smoothness**; the gain does not mean 30 fps looks better.

| encoder | clip | target k | height | 60 fps | 30 fps | per-frame gain at 30 |
|---|---|---|---|---|---|---|
| nv | cs2 | 450 | 720 | 47.4 (507k) | 57.0 (563k) | +9.7 |
| nv | desk_jul | 450 | 720 | 76.6 (311k) | 85.0 (363k) | +8.4 |
| nv | desk_oct | 450 | 720 | 72.8 (297k) | 80.2 (351k) | +7.3 |
| nv | cs2 | 800 | 1080 | 62.6 (1014k) | 69.9 (984k) | +7.4 |
| nv | cs2 | 800 | 720 | 60.7 (927k) | 67.4 (963k) | +6.8 |
| nv | desk_jul | 800 | 1080 | 88.9 (591k) | 94.6 (716k) | +5.7 |
| nv | desk_jul | 800 | 720 | 88.4 (714k) | 91.2 (689k) | +2.8 |
| nv | desk_oct | 800 | 1080 | 88.6 (599k) | 92.6 (673k) | +4.0 |
| nv | desk_oct | 800 | 720 | 84.1 (721k) | 85.9 (687k) | +1.9 |
| nv | cs2 | 1600 | 1080 | 75.6 (1859k) | 81.0 (1856k) | +5.3 |
| nv | cs2 | 1600 | 720 | 72.6 (1840k) | 76.9 (1896k) | +4.2 |
| nv | desk_jul | 1600 | 1080 | 95.3 (1367k) | 97.4 (1367k) | +2.1 |
| nv | desk_jul | 1600 | 720 | 91.7 (1376k) | 94.1 (1451k) | +2.5 |
| nv | desk_oct | 1600 | 1080 | 95.2 (1485k) | 96.4 (1371k) | +1.2 |
| nv | desk_oct | 1600 | 720 | 87.5 (1458k) | 88.8 (1491k) | +1.3 |
