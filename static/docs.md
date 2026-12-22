# Clip Creator — Help & Documentation

Clip Creator makes a gameplay clip fit Discord: trim or join the parts you want,
optionally boost color and volume, stretch it to 16:9, encode it under a size
cap, and post it to a channel. Everything runs on your PC. This page is the full
reference for every setting and workflow; the hover tooltips in Settings are
deliberately short.

---

## Opening a recording

- **Recent recordings** on the home screen lists the newest videos in your
  recordings folder and its subfolders. By default that is your Windows Videos
  folder, where most recorders save. Click the folder path to choose another one.
- **Drop a file** anywhere in the window, or use **Choose a video**.

Opening from the list is instant and uses no extra disk space when the recording
is on the same drive as Clip Creator (it makes a hard link). On another drive the
file is copied. Your original recording is never changed or deleted.

## The editor

A clip keeps one or more parts of the recording. The gaps between them are
dropped and the kept parts are joined, in order, into one clip.

- **Timeline** — time ruler, filmstrip and sound. Amber blocks are kept, dimmed
  areas are removed. Drag a block's edge to move its start or end. Drag across a
  dimmed area to keep it too. Click the ruler to move the playhead only.
- **Zoom** — turn the mouse wheel over the timeline, or use + and -. Pan with
  Shift + wheel or the bar underneath. **Fit** shows the whole recording again.
- **Set start / Set end** — move the active part's edge to the playhead.
- **Split / add** — splits at the playhead, or adds a part in a dimmed area.
- **Keep last…** — keeps only the last 10 seconds to 2 minutes, which is where the
  action usually is in an instant replay.
- **Loud moment** — jumps to the loudest second of the recording, then the next
  loudest, and so on. Handy for finding a fight or a shout in a long recording.
- **Preview result** — plays only the parts you keep, on repeat.
- **Audio** — appears when the recording has more than one audio track. See
  *Audio tracks* below.
- **Message with the clip** — the text posted with the clip when you choose
  *Send to Discord*.

The panel on the right shows the expected size next to your limit, what will
happen to the video, and which encoder does it. This comes from the same code
that runs the export, so it matches what you get.

### What happens to the video

- **Copied as is** — nothing needs to change, so the file is copied. If loudness
  or volume is adjusted, only the audio is re-encoded.
- **Fast cut** — the video is copied without quality loss. Compressed video can
  only start at a keyframe, so a fast cut can begin a little before your start
  point (up to about 2 s on H.264/HEVC, 5 s on AV1). The editor says how much, and
  **Cut exactly here** re-encodes that one clip for an exact start.
- **Re-encodes** — needed for more than one part, for filters (stretch,
  vibrance), for a codec, container, frame-rate, resolution or 10-bit change, or
  to fit the size limit. The start and end are exact.

### Cut precision (`frameAccurateCutMode`)

The **Cut precision** setting decides whether a cut may be keyframe-aligned.

- **Auto** (the default) — re-encode for an exact cut when the kept footage is
  120 s or less **and** the in-point is more than 2 frames past the preceding
  keyframe. Longer clips, or cuts that already land on a keyframe, keep the fast
  path.
- **Always exact** — every cut is re-encoded for frame-accurate precision, at the
  cost of speed.
- **Never** — always take the fast keyframe-aligned path when the clip would
  otherwise qualify for a copy.

Configs written before Cut precision existed are migrated automatically: the old
boolean `frameAccurateCut` `true` becomes **Always**, `false` becomes **Never**.
That boolean is no longer a global checkbox — it survives only as the per-clip
flag set by **Cut exactly here**, and as a config key kept for compatibility.

The job summary records the cut-precision policy that was applied, plus the
actual keyframe offset when a fast cut started early.

### Keyboard shortcuts

While the editor is focused:

- **Space** — play / pause.
- **Left / Right** — step one frame. **Shift+Left / Shift+Right** — step one
  second.
- **Alt+Left / Alt+Right** — nudge the active segment one frame.
  **Alt+Shift+Left / Alt+Shift+Right** — resize its out point ten frames.
- **I / O** — set the in / out point of the active segment to the playhead.
- **+** — split at the playhead, or add a part in a gap.
- **L** — jump to the next loud moment.
- **Ctrl+Z / Ctrl+Shift+Z** (or **Ctrl+Y**) — undo / redo segment edits (50
  steps).
- **Ctrl+Enter** — export the clip.
- **Esc** — close a dialog or the clips drawer.

## Exporting

Open as many files as you like. They wait under **Next up** while you edit one at
a time. **Export clip** starts the export in the background and opens the next
file. With *When it's done* set to **Send to Discord**, the finished clip is also
posted.

You can apply a **20 MB** preset (Smart, Best Quality or Fast) to a single clip
with *Export with*. Exports show their stage, speed and time left. Several run at
once, up to **Max concurrent jobs**, and unfinished ones start again if the app
restarts.

When a clip is ready, **Copy file** puts it on the clipboard: press Ctrl+V in
Discord to attach it, no webhook needed. **Show in folder** opens Explorer.

---

## How a clip is processed

Every clip is classified into one of the three modes above *before* ffmpeg runs.
The pipeline picks the cheapest mode that still satisfies your settings.

### When the copy paths apply

Passthrough and fast-cut copies are only possible when the output codec and
container already match the selected settings, no filters are requested, no
frame-rate or resolution change applies, and the predicted output fits the size
cap. Any of these breaks the copy path and forces a re-encode:

- stretch to 16:9 or a vibrance value other than 100%
- a codec or container change
- an output-height or 10-bit change
- a frame-rate change or a volume boost
- a predicted copy that would exceed the size cap
- Cut precision **Always**, or **Auto** on a short clip whose in-point is off a
  keyframe

The built-in 20 MB presets deliberately re-encode: they ask for AV1, 10-bit,
stretch to 16:9 and exact cuts, so a copy could not produce the requested output.
That is intended, not a bug.

## Encoder and video settings

### Hardware (`hardware`)

Which encoder family to use. **Auto-detect** (the default) picks NVENC, AMF or QSV
based on what the startup capability probe validated as usable on this machine.
**CPU** always uses the software encoders. Hardware encoders are fast and barely
touch the CPU; software encoders are slower but produce better quality at the
same bitrate because they can spend more time searching for efficient
compression.

If you pick a GPU brand this PC cannot use, another working GPU is tried first,
then the CPU (`hevc_amf` becomes `libx265`, and so on).

**GPU & encoders** in Settings lists your graphics cards and what each one can
do. The app does not guess from the card's name: it encodes a short test video
with every encoder, decodes it, and compares the picture with the original. It
repeats this when FFmpeg, the card or its driver changes. **Test again** repeats
it on demand.

What current cards can encode:

- **NVIDIA** — H.264 and HEVC on most GTX and RTX cards, AV1 on RTX
  40 and newer.
- **AMD** — H.264 and HEVC on all recent cards, AV1 on RX 7000 and newer. H.264 is
  8-bit only.
- **Intel** — H.264 and HEVC on recent integrated graphics, AV1 on Arc and Core
  Ultra.

If your card has no AV1 encoder, an AV1 export runs on the CPU, and the editor
says so. Choose HEVC to keep it on the GPU.

### Codec (`codec`)

- **AV1** — the best quality per megabyte, roughly 30% better than HEVC and 50%
  better than H.264. Ideal for tight Discord caps.
- **HEVC / H.265** — a solid middle ground with broad hardware support.
- **H.264** — the most compatible but the least efficient. Pick it only when you
  need playback on older devices.

If this PC cannot encode the codec you picked, the clip uses the best one it can
and the editor says so. This happens with AV1 when the graphics card has no AV1
encoder and FFmpeg is a smaller build, such as gyan.dev's "essentials", which leaves
out the CPU encoder for AV1. The "full" build includes it. If only the graphics card
can encode AV1, it is used even when the CPU is selected.

**Auto** prefers a validated hardware AV1 encoder, then HEVC, then H.264. In CPU
mode it prefers SVT-AV1, then x265, then x264.

### Container (`container`)

`MP4` is universally supported and the safe default. `MKV` is more flexible (more
codecs, multiple audio tracks) but not playable everywhere. `WebM` is web-native
and pairs naturally with Opus audio. WebM supports **AV1 video only**; the app
rejects a WebM job whose codec resolves to H.264 or HEVC, and WebM needs an FFmpeg or
graphics card that can encode AV1. All three containers
work for Discord.

A full-encode MP4 output — and a copy path that has to re-encode the audio — is
written with `+faststart`, so playback can start before the download finishes.

### Encode speed (`encodeSpeed`)

Trades encoding time against quality by setting the encoder's internal preset.
**Quality** is the slowest and best; **Balanced** is a solid middle ground;
**Fast** is the quickest. It affects encoding time, not the target file size.

The mapping is encoder-specific: x264 slow/medium/veryfast, x265 slow/medium/fast,
SVT-AV1 preset 4/6/9, NVENC p7/p5/p3, AMF quality/balanced/speed, QSV
slower/medium/veryfast. At **Quality** on an AV1 NVENC card the app also asks for
NVENC's UHQ tuning, if the card supports it. When SVT-AV1 only stands in for a
missing GPU encoder it uses presets 7/8/9, which are several times quicker.

### Output height (`outputHeight`)

`Source` (the default) keeps the original height. `Auto` only steps the height
down when the bitrate is too low for the source size; it never upscales, and every
result is capped at the source height. The Auto thresholds depend on the codec:

- AV1: the load is `video_kbps × sqrt(60 / max(30, fps))`. At 750 kbps or more it
  keeps the source height; 250-749 uses at most 1080p; below 250 uses 720p.
- HEVC and H.264: the bitrate is normalised to 30 fps first
  (`video_kbps × 30 / max(30, fps)`, multiplied by 1.12 for HEVC). 6000+ keeps the
  source height, 3500+ 1080p, 1800+ 720p, 1000+ 540p, 550+ 480p, below 550 360p.

Manual options (1440 / 1080 / 720 / 540 / 480 / 360) set a maximum height, also
capped at the source. Stretch to 16:9 is the one thing that can make a narrow
source wider (a 4:3 1440x1080 source can become 1920x1080); the height still
never exceeds the source height.

### Frame rate (`fpsMode`)

`Auto` drops a high-frame-rate source only when the video budget is tight: below
1500 kbps, any source above 30 fps is reduced to 30 fps (a 50 fps source becomes
25 fps); otherwise the source rate is kept. `Don't change` always keeps the source
rate. `60 / 48 / 30` request a fixed target. The output is never above the source
rate — a target at or above the source is ignored and the source rate is kept. The
frame-rate filter runs before any scaling, so a tight budget scales fewer frames.

### Custom fps target (`fpsCustom`)

The target used when Frame rate is set to `Custom`. Accepts 1-240 fps. Like the
fixed targets, it only applies when it is below the source rate.

### Target size (MB) (`targetSizeMb`)

The size cap in decimal megabytes (20 MB is 20,000,000 bytes). The app computes a
bitrate, measures the finished file, and re-encodes at a lower bitrate if it is
over the cap (a small number of retries, always from the source). The cap is a
limit, not a goal: a clip that already looks as good as its source stays smaller
(at most 1.5 times the source's own bitrate, or 3 times for a cut). A target of `0`
disables the cap and uses constant-quality encoding (CRF/CQP).

The target is only used when **Size cap** (Discord) is set to **Use target size**.
The 20 / 50 / 500 MB presets override it.

In constant-quality mode a peak-bitrate ceiling is still applied, scaled by the
output height and **CRF maxrate multiplier**, so a complex clip cannot balloon to
hundreds of megabytes.

### CRF maxrate multiplier (`crfMaxrateMultiplier`)

Constant-quality mode only. CRF keeps quality constant but lets the file size
float; this multiplier sets how loose the peak-bitrate ceiling is. Higher means a
looser cap and a larger worst case. Default `2.0`; the pipeline clamps the
multiplier to 1.0-5.0.

### Hardware-accelerated decoding (`hwaccelDecode`)

Uses the GPU to decode the source before re-encoding, which speeds up full
encodes. When a clip needs no CPU filter, the video stays on the graphics card for
decoding, scaling and encoding. Joins, stretch, vibrance, denoise and HDR tone
mapping run on the CPU, as do rotated and unusual sources. If the platform cannot hardware-decode a file, it falls
back to software automatically. It is skipped on purpose for the AMF AV1 encoder
(a known ffmpeg/AMF corruption bug) and while tone-mapping HDR to SDR. Leave it
on.

### Encoder quality mode (`encoderQualityMode`)

**GPU** (the default) encodes on the graphics card and uses the CPU only when
there is no GPU encoder for the codec or the GPU fails. **CPU** always uses the
software encoder: several times slower, somewhat better quality at the same size.
The legacy `hardware_always` value is accepted and normalized to auto.

### Two-pass / hardware analysis (`twoPass`)

With a size target set, CPU encoders (x264, x265, SVT-AV1) run a real two-pass
encode when the kept clip is 5 seconds or longer. GPU encoders use their own
analysis instead: NVENC multipass, AMF pre-analysis, or QSV extended bitrate
control, where supported. Analysis helps distribute bits across the clip and adds
encoding time. It does not apply in constant-quality mode (no size target).

### 10-bit output (`tenBit`)

Stores 10 bits per color channel instead of 8, which removes banding in skies,
smoke and dark scenes and often produces slightly smaller files at the same
quality. It only takes effect for HEVC or AV1 and only on encoders that support
10-bit, which the app tests at startup. If the encoder cannot, the job uses 8-bit
and the job summary says so.

### Low-bitrate denoise (`lowBitrateDenoise`)

At low bitrates encoders waste bandwidth preserving sensor noise. A denoise pass
strips it so the budget goes to real detail. It only runs when the kept clip's
video bitrate is below 1500 kbps. Leave it on unless you need maximum grain.

### Denoise strength (`denoiseStrength`)

How aggressively the low-bitrate denoise pass cleans the picture (`light`,
`medium`, `strong`, mapping to `hqdn3d` parameters). Stronger settings remove
more noise but soften the image. Only used when Low-bitrate denoise is on.

### HDR → SDR tone mapping (`hdrToneMap`)

HDR sources (PQ or HLG transfer, or BT.2020 color) look washed out if encoded
as-is for a normal display. When this is on, an HDR source is detected during
probing and tone-mapped to SDR BT.709 with the Hable operator. The exception is
10-bit HEVC/AV1 output on an encoder that supports 10-bit: then the HDR signal is
passed through. H.264 always tone-maps because it has no practical HDR path.
Hardware decoding is skipped while tone-mapping. Turning this off leaves HDR
untouched, which may look wrong outside an HDR player.

## Audio settings

### Audio tracks (`audioTracks`)

OBS, ShadowPlay and others can record the game, your microphone and voice chat as
separate tracks. Discord and most players only play the first one, so your voice
goes missing. **Mix all tracks together** puts everything in the clip. You can
also pick a single track, for example to leave voice chat out. The editor offers
the same choice per clip. The preview always plays the first track.

### Audio bitrate (`audioBitrateMode`)

`Auto` scales the audio bitrate with the total budget: 192 kbps when the total is
above 4000 kbps, 128 at 2000+, 96 at 1500+, 64 at 550+, and 48 below that. With no
audio track, the video gets the entire media bitrate budget. A fixed 64-256 kbps
value can also be chosen.

### Audio codec (`audioCodec`)

**AAC** is the universal-compatibility choice and pairs naturally with MP4.
**Opus** is significantly better below about 96 kbps and stays clean on speech
and music; it plays in MP4 in desktop browsers, though support on iPhones is less
certain. Even when AAC is selected, the pipeline switches to Opus for WebM and
whenever the audio budget drops below 96 kbps. Audio is written at 48 kHz and at
most stereo.

### Loudness normalization (`normalizeAudio`)

EBU R128 normalization (`loudnorm`, target -16 LUFS, true peak -1.5 dB, LRA 11)
brings clips from different games to a consistent loudness, so a channel does not
swing between whisper-quiet and ear-splitting. It is a light filter with no
meaningful speed cost, and it also applies on passthrough/fast-cut jobs by
re-encoding only the audio.

### Volume boost (`volumeBoost`)

A manual gain applied *after* loudness normalization, so it can push a clip above
the -16 LUFS target instead of being flattened back to it. The presets add +3 dB
(Low), +6 dB (Medium) and +10 dB (High); **Custom** takes an exact decibel value
(positive boosts, negative attenuates). A positive boost passes through a peak
limiter so it cannot clip, which means very large boosts gain less loudness than
their dB value suggests. It can be overridden per clip in the editor.

## Default settings

### Vibrance (`vibrance`)

A color saturation multiplier. 100% leaves the source unchanged and preserves the
fast copy paths for a cut-only clip. Any other value re-encodes the clip. Useful
for muted gameplay capture; values below 100% desaturate.

### Stretch to 16:9 (`stretch`)

When enabled, sources wider or narrower than 16:9 are auto-detected, their black
bars are cropped, and the picture is stretched to an exact 16:9 frame with square
pixels. The per-clip control can force it on or off. Footage without black bars is
also stretched to 16:9. This can make a narrow source wider (a 4:3 1440x1080
source can become 1920x1080), but the output height never exceeds the source
height.

### Recordings folder (`recordingsDir`)

The folder shown under **Recent recordings**, including subfolders up to four
levels deep. Leave it empty to use your Windows Videos folder.

### FFmpeg path (`ffmpegPath`)

The folder containing `ffmpeg.exe` and `ffprobe.exe`. Relative paths resolve from
the program folder, so the default `ffmpeg/bin` means a bundled FFmpeg next to the
executable. Leave it blank to use whatever FFmpeg is on the system PATH. The
**Detect** button scans PATH, this setting, `ffmpeg/bin`, a sibling `ffmpeg`
folder, WinGet's Gyan.FFmpeg packages, `C:\ffmpeg\bin` and
`Program Files\ffmpeg\bin`, and validates each candidate.

## Jobs & storage

### Max concurrent jobs (`maxConcurrentJobs`)

How many clips encode at once (1-8, default 2). Extra jobs wait in a queue.
Hardware encoders handle 2-3 concurrent jobs comfortably; CPU encoding is
core-hungry and usually performs best at 1-2. Changing this requires an app
restart.

### Default export action (`doneAction`)

**Export** encodes the clip and opens the next one. **Export & send to Discord**
also posts the result when it finishes. You can change it per clip in the editor.

### Delete outputs after (days) (`cleanupDays`)

On startup, delete files in `output/` and the thumbnail cache older than this many
days. Default 14. Set `0` to never auto-delete. Only files are removed, never
folders.

### Keep uploads for (days) (`retainUploadsDays`)

How long source uploads stay on disk after a job so a finished clip can be edited
again. Default 2 days; `0` keeps them until you use **Clear source copies**. Older
uploads are removed at startup only. This is what makes **Edit again** work.

### Check for updates on startup (`updateCheck`)

Makes one request to the GitHub Releases API when the app starts and exposes the
result at `GET /api/version` (`version`, `latest`, `update_available`, `url`).
Nothing about your clips is uploaded. Opt out with this checkbox. There is no
background self-update in this version: installing a newer release is a normal
installer run.

## Discord

### Size cap (`discordTier`)

Choose **20 MB (Discord free)**, **50 MB (Discord basic)**, **500 MB (Discord
nitro)**, or **Use target size** to use the Target size value from the encoder
settings. The 20 MB presets set this to a custom 20 MB cap.

### Auto-retry on size reject (`autoRetryOnDiscordReject`)

If Discord rejects the upload as too large, the app re-encodes at 80% of the
exported file's size and retries the upload once. Enable it if a slightly
lower-quality clip is better than a failed upload.

### Mode (`discordMode`)

**Webhook** posts to a webhook URL — simple, no account auth, and no Terms of
Service risk. **User token / Bot / Bearer** posts with a Discord token. Most
users want Webhook. Sending with a *user account token* is technically a Discord
ToS violation ("self-bot"), even for personal use.

### Webhook URL (`discordWebhook`)

Create one in Discord under Channel → Edit → Integrations → Webhooks → New
Webhook → Copy URL. Treat it like a password: anyone with the URL can post to that
channel. The UI masks it after saving.

### Token (`discordToken`)

A Discord user token or bot token, used in token mode. User tokens give full
access to your account — never paste one into untrusted software. Bot tokens come
from the Discord Developer Portal and are limited to what the bot may do. The
token is stored in `config.json` when you press Save and masked in the UI; that
file is git-ignored.

### Token prefix (`discordTokenPrefix`)

The auth header prefix Discord expects: blank for user tokens, `Bot` for bot
tokens, `Bearer` for OAuth2 access tokens.

### Channel ID (`discordChannelId`)

The numeric ID of the target channel in token mode. Enable Developer Mode in
Discord (User Settings → Advanced → Developer Mode), then right-click the channel
and choose Copy Channel ID.

## Presets

All built-in presets use AV1 in MP4 with AAC audio, loudness normalization, 10-bit
output and stretch to 16:9, and keep the source resolution. The three 20 MB
presets also set Cut precision to **Always** and adapt frame rate and audio
bitrate to the kept footage.

- **20 MB Smart** (recommended) — GPU AV1 at its best quality settings.
- **20 MB Best Quality** — CPU (SVT-AV1 preset 4). The most quality per megabyte
  and the slowest: expect a few times the clip's length.
- **20 MB Fast** — GPU AV1 with faster settings; the quickest of the three.
- **Max quality** — GPU AV1 at source resolution and frame rate with 192 kbps
  audio. It keeps whatever size target is set and leaves Cut precision on Auto.

GPU presets fall back to the CPU when the machine has no AV1 encoder. The 20 MB
presets also appear in the editor for per-clip use. Click Save to apply a preset
from Settings.

**Save as preset…** stores the current form values as a named preset you can apply
later. Hardware, the FFmpeg and recordings folders and Discord credentials are never copied into a
saved preset.

---

## Output clips

Finished clips land in `output/` with a readable name:

`{source-name}_{seconds}s_{size}MB_{id}.{ext}`

For example `sample_cut_12s_4.2MB_ab12cd34.mp4`. The source name is the
recording's own name with unsafe characters replaced;
`seconds` is the total kept footage, `size` is the finished size in decimal MB,
and `id` is the first 8 characters of the job id. A name collision gets `_2`,
`_3`, and so on.

The **Clips** drawer shows thumbnails and:

- **Search** — matches the filename, the display name and the caption.
- **Sort** — Newest, Oldest, Name or Size.
- **Paging** — 50 clips at a time, grouped by date, with **Load more** and a clip
  count in the header.
- **Rename** — sets a display name used in the drawer. The on-disk filename — the
  name Discord receives — is not changed, so existing links keep working. Max
  120 characters.
- **Copy file / Send / Show in folder / Download / Delete** per clip, plus **Send selected** and **Delete all**.
- **Clear source copies** — deletes the retained source uploads (queued clips stop
  working).

Sending opens a dialog with an optional message, prefilled from the clip's
message when it has one.

## Retained uploads and Edit again

A source upload is not deleted when its job succeeds; it stays until
**Keep uploads for (days)** expires (default 2 days, `0` = until Clear source copies).
Under **Exports**, a finished job offers **Edit again**: it loads the
original recording, its kept parts and its settings back into the editor, so you can
export a second version. If the source copy has already been
cleaned up, Edit again explains that the source is gone.

## Troubleshooting

- **"input file appears incomplete or corrupted"** — the file failed a one-second
  test decode. You probably clipped a recording while OBS or ShadowPlay was still
  writing it. Stop the recording first, then clip.
- **"cannot fit Ns into N MB at acceptable quality"** — the duration is too long
  for the size target. Shorten the clip or raise the cap.
- **The cut starts earlier than I asked** — that is a fast, keyframe-aligned cut.
  Click **Cut exactly here**, or set Cut precision to **Always**. The job summary records
  the actual offset.
- **The file is still over the cap** — the app measures the finished file and
  retries from the source a few times; if it still cannot fit, raise the cap or
  shorten the clip.
- **An encoder shows "(not detected)"** — your FFmpeg build or GPU does not
  provide it. The pipeline falls back to the CPU equivalent automatically.
- **A clip came out glitchy** — a hardware encoder produced a corrupt stream
  (some GPUs list an encoder they cannot actually do, e.g. `av1_amf` on older AMD
  cards). The app decode-verifies hardware output and can retry with software
  decoding, compatible GPU settings, or CPU encoding.
- **"the source uploads for this job are gone"** — Edit again needs the retained
  upload. Keep uploads for longer, or re-upload the file.
- **A job survived an app restart** — pending jobs are mirrored to disk and
  re-queued automatically when the app starts again.
