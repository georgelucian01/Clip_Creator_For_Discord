# Clip Creator — Settings Reference

For each setting: a short **tooltip** (one line, suitable for hover text) and a longer **description** (suitable for a help panel or docs page).

---

## Encoder

### Hardware
**Tooltip:** Which encoder family to use. Auto-detect (the default) picks NVENC/AMF/QSV based on what this machine validated as usable.

**Description:** Selects the underlying encoder. Auto-detect picks the hardware family your machine actually supports (NVENC for NVIDIA, AMF for AMD, QSV for Intel). Hardware options are fast and barely touch your CPU, ideal for normal recording-quality clips; CPU encoding (libx264/libx265/libsvtav1) is slower but produces noticeably better quality at low bitrates. The "Encoder quality mode" setting below can automatically switch to CPU when the bitrate is too tight for hardware to look good.

### Codec
**Tooltip:** Video compression format. AV1 = best quality per MB. HEVC = good balance. H.264 = most compatible.

**Description:** Auto prefers AV1, HEVC, then H.264 on supported hardware. AV1 is the most efficient choice for tight size targets. HEVC has broad hardware support, and H.264 works with the widest range of players.

### Container
**Tooltip:** Output file format wrapper. MP4 = most compatible, MKV = flexible, WEBM = web-native.

**Description:** The container holds the encoded video and audio streams. MP4 is universally supported and the safe default for almost all use cases. MKV supports more codecs and multiple audio tracks but isn't playable on every device. WEBM is web-focused and pairs naturally with Opus audio. For Discord uploads, all three work — MP4 is the most predictable.

### Target size (MB)
**Tooltip:** Maximum output file size in megabytes. Set 0 to disable and use constant quality instead.

**Description:** The app calculates a bitrate, measures the finished file, and retries at a lower bitrate if it exceeds the cap. Choose **Use target size** under Export size preset to set a custom cap in decimal megabytes. A target of 0 uses constant-quality encoding (CRF/CQP).

### Encode speed
**Tooltip:** Quality vs speed trade-off. Quality is slowest and best; Fast is quickest. Sets the encoder preset.

**Description:** Controls the encoder's internal preset, trading encoding time against quality. "Quality" is the slowest and best (SVT-AV1 preset 4, NVENC p7 with UHQ tuning for AV1). "Balanced" is a solid middle ground — noticeably faster for a small quality cost. "Fast" is the quickest, for when turnaround matters more than the last few percent of quality. This affects encoding time, not the target file size.

### Hardware-accelerated decoding
**Tooltip:** GPU-decode the input video (-hwaccel auto). Falls back to software silently if unsupported.

**Description:** Uses the GPU to decode the source video before re-encoding (`-hwaccel auto`), which speeds up FULL_ENCODE jobs. If the platform can't hardware-decode a given file it falls back to software automatically. It is skipped on purpose for the AMF AV1 encoder (a known ffmpeg/AMF bug corrupts the output) and while tone-mapping HDR to SDR. Leave on.

### CRF maxrate multiplier
**Tooltip:** CRF mode only: peak-bitrate ceiling multiplier. Stops complex clips ballooning. 1.0-5.0.

**Description:** Only relevant in constant-quality mode (target size 0). CRF keeps quality constant but lets file size float, so a very complex clip can balloon. This multiplier sets a peak-bitrate ceiling (scaled by resolution) that caps the worst case while leaving normal scenes at constant quality. Higher = looser cap. 2.0 is a sensible default.

---

## Smart Pipeline

### Output height
**Tooltip:** Output resolution. Auto picks the best height for your bitrate budget.

**Description:** Source (the default) keeps the original height, which looks sharpest. Auto matches output height to the bitrate, codec and frame rate, lowering it only for tight budgets with AV1. Manual options set a maximum height.

### Encoder quality mode
**Tooltip:** GPU encoding (fast) or CPU encoding (slow, best quality per MB).

**Description:** GPU encodes on the graphics card and uses the CPU only when there is no GPU encoder for the codec or the GPU fails. CPU always uses the software encoder, which takes several times as long and looks somewhat better at the same size.

### Two-pass / hardware analysis
**Tooltip:** Analyze the video to distribute the bitrate more effectively.

**Description:** Enables a separate analysis pass on supported CPU encoders. On supported GPUs, it enables NVENC multipass, AMF pre-analysis or QSV extended bitrate control.

### 10-bit output
**Tooltip:** Higher color precision per pixel. Smoother gradients, less banding. HEVC/AV1 only.

**Description:** Stores each color channel with 1024 levels instead of 256 (8-bit), eliminating visible banding in smooth gradients — particularly noticeable in skies, fog, smoke, dark scenes, and HDR-style lighting. Counterintuitively often produces slightly smaller files at the same quality because the encoder's internal math is more precise. Requires HEVC or AV1. Modern hardware decoders support it; very old devices may not.

### Low-bitrate denoise
**Tooltip:** Cleans up noise before encoding so bits go to real detail. Only active below ~1.5 Mbps.

**Description:** At low bitrates, encoders waste bandwidth trying to preserve random noise (sensor noise, source compression artifacts) instead of real content. A light denoise pass before encoding strips that noise out, letting the encoder focus its budget on edges, textures, and motion. The result is noticeably cleaner output — fewer blocky artifacts, smoother surfaces. Only applies when video bitrate falls below 1.5 Mbps, so it doesn't affect higher-quality encodes.

### Denoise strength
**Tooltip:** Noise-reduction strength used at low bitrates. Stronger = cleaner but softer.

**Description:** Sets how aggressively low-bitrate denoise cleans the picture (`light` / `medium` / `strong`, mapping to `hqdn3d` parameters). Stronger settings remove more noise and compression grain — giving the encoder more budget for real detail — at the cost of a softer image. Only takes effect when Low-bitrate denoise is on and video bitrate is below 1.5 Mbps.

### Frame rate
**Tooltip:** Auto reduces high frame rates when the bitrate is tight.

**Description:** Auto halves 60 fps to 30 (50 to 25) below 1.5 Mbps of video. Fixed and custom settings select a target up to the source rate.

### HDR → SDR tone mapping
**Tooltip:** Tone-map HDR sources to SDR (BT.709) so colors look right on normal displays.

**Description:** HDR sources (PQ/HLG transfer, BT.2020 color) look washed out and wrong on standard displays if encoded as-is. When this is on, an HDR source is detected during probing and tone-mapped to SDR BT.709 with the Hable operator — unless 10-bit output is enabled on HEVC/AV1, in which case the HDR signal is passed through instead. H.264 always tone-maps. Leave on unless you specifically want untouched HDR.

### Frame-accurate cut
**Tooltip:** Cut at exactly the requested frame. Forces re-encoding, disables the lossless fast path.

**Description:** When OFF, cuts on clips with no filters and no size target use stream copy — copying encoded bits directly without re-encoding. This is lossless and near-instant, but the cut snaps to the nearest keyframe (typically within ±1–2 seconds of the requested point). When ON, all cuts go through full re-encoding for exact-frame precision, at the cost of speed and one generation of re-encoding. For size-targeted clips this setting has no effect (re-encode happens regardless). Leave OFF unless you specifically need precision cutting on a clip that wouldn't otherwise be re-encoded.

---

## Audio

### Audio bitrate
**Tooltip:** Audio quality. Auto scales with the size budget to free bits for video.

**Description:** Auto adjusts audio bitrate from 192 down to 48 kbps as the budget tightens. Clips with no audio reserve their full media budget for video.

### Audio codec
**Tooltip:** Audio compression. Opus is far better at low bitrates; AAC is more universally compatible.

**Description:** Opus is significantly more efficient than AAC at low bitrates (under ~96 kbps) and produces clean speech and music even at tight budgets. AAC is the safe choice for MP4. Opus pairs naturally with MKV/WebM and plays in MP4 in desktop browsers; support on iPhones is less certain. Auto switches to Opus below 96 kbps and always for WebM.

### Loudness normalization
**Tooltip:** EBU R128 loudness normalization (-16 LUFS) for consistent volume across clips.

**Description:** Clips recorded from different games arrive at wildly different volumes. EBU R128 normalization (`loudnorm`, target -16 LUFS) brings every clip to a consistent loudness so a channel full of clips doesn't swing between whisper-quiet and ear-splitting. It is a light filter with no meaningful speed cost. On passthrough and stream-copy jobs the video is copied untouched and only the audio is re-encoded.

### Volume boost
**Tooltip:** Boost output loudness on top of normalization. Presets add +3 / +6 / +10 dB; Custom sets an exact dB gain.

**Description:** Applies a fixed gain to the audio *after* loudness normalization, so it can push a clip louder than the -16 LUFS normalization target instead of being flattened back to it. The presets are Low (+3 dB), Medium (+6 dB) and High (+10 dB); Custom takes an exact decibel value (positive boosts, negative attenuates). "None" leaves the level untouched. A positive boost passes through a peak limiter so it does not clip, which means large boosts gain less loudness than their dB value. It can be overridden per-clip from the editor.

---

## Defaults

### Vibrance
**Tooltip:** Color saturation boost (100% = no change). Any value other than 100% forces re-encoding.

**Description:** Multiplies color saturation across the entire clip. 100% leaves the source unchanged and preserves the lossless stream-copy fast path for cut-only operations. Values above 100% boost color intensity (useful for muted-looking gameplay capture); below 100% desaturates. Any deviation from 100% means the clip must be re-encoded even for a simple cut, so leave at 100% by default and adjust per-clip when you actually want a color tweak.

### Stretch to 16:9
**Tooltip:** Detect black bars and stretch footage to a 16:9 frame.

**Description:** Applies automatically to footage wider or narrower than 16:9 when enabled. The per-clip control can force it on or off. Export detects and crops black bars, then stretches the picture to an exact 16:9 frame with square pixels. Footage without black bars also stretches to 16:9.

### FFmpeg path
**Tooltip:** Folder containing ffmpeg.exe and ffprobe.exe. Relative paths resolve from the program directory.

**Description:** Path to the directory holding the ffmpeg and ffprobe binaries. Defaults to `ffmpeg/bin` (bundled with the program). Set to a different absolute path if you have a system-wide ffmpeg installation you want to use instead. Leave blank to fall back to whatever ffmpeg is on your system PATH.

---

## Jobs

### Max concurrent jobs
**Tooltip:** How many clips can encode in parallel. Lower values give each job more resources. Restart to apply.

**Description:** Limits how many encoding jobs run simultaneously; extras wait in a queue. Hardware encoders (AMF/NVENC) handle 2–3 concurrent jobs comfortably. CPU encoding (which Auto mode switches to for tight clips) is core-hungry and usually performs best at 1–2 concurrent jobs so each gets full CPU access. Higher values don't increase throughput — jobs just fight for the same resources. Requires restart to apply.

### DONE button default
**Tooltip:** Default action for the editor's DONE button. Process queues the encode; Process & send also uploads to Discord.

**Description:** Sets what the editor's DONE button does once you finish a clip. "Process" queues the clip for background encoding and loads the next pending file into the editor. "Process & send" does the same and additionally uploads the finished clip to Discord when the job completes. A toggle next to the DONE button overrides this default for an individual clip.

### Auto-cleanup age (days)
**Tooltip:** On startup, delete uploaded and output files older than this many days. 0 = never.

**Description:** On every startup the app deletes plain files in the `uploads/` and `output/` folders whose last-modified time is older than this many days, so the working directories don't grow without bound across sessions. Only files are removed — never folders. Set to 0 to disable automatic cleanup entirely. Default is 14 days.

---

## Discord

### Export size preset
**Tooltip:** Choose a fixed cap or use the target size in Encoder settings.

**Description:** Choose a fixed cap of 20, 50 or 500 MB, or choose **Use target size** to enter your own cap.

### Auto-retry on size reject
**Tooltip:** If Discord rejects the upload as too large, re-encode at 80% size and try again once.

**Description:** If Discord rejects an export with a size error, the app re-encodes at 80% of the exported file size and tries the upload once more.

### Mode
**Tooltip:** How to send to Discord. Webhook = simple URL. Token = your user/bot account.

**Description:** Webhook mode posts to a Discord webhook URL you've created in Server Settings → Integrations → Webhooks — simple, no account auth needed beyond the URL. Token mode uses a Discord user or bot token to post directly to a channel — more flexible (works in DMs, lets you edit messages, etc.) but the token must be kept secret. Most users want Webhook.

### Webhook URL *(webhook mode)*
**Tooltip:** Full Discord webhook URL. Create one under Server Settings → Integrations → Webhooks.

**Description:** The complete webhook URL Discord generated for you. Treat this like a password — anyone with this URL can post to that channel. The tool masks it in the UI after saving so it doesn't leak in screenshots.

### Token *(token mode)*
**Tooltip:** Your Discord user or bot authentication token. Never share this.

**Description:** Used to authenticate uploads in token mode. User tokens give full access to your account — never paste yours into untrusted software. Bot tokens come from the Discord Developer Portal and are restricted to what the bot is allowed to do. The tool masks the token in the UI after saving.

### Token prefix *(token mode)*
**Tooltip:** Auth header prefix. Blank for user tokens, "Bot" for bot tokens, "Bearer" for OAuth.

**Description:** Discord's API expects different prefixes depending on token type. User tokens use no prefix. Bot tokens use `Bot`. OAuth2 access tokens use `Bearer`. If unsure, blank works for user tokens and `Bot` works for bot tokens.

### Channel ID *(token mode)*
**Tooltip:** Numeric ID of the target channel. Right-click channel in Discord → Copy ID (requires Developer Mode).

**Description:** The channel where uploads will be posted in token mode. Enable Developer Mode in Discord (User Settings → Advanced → Developer Mode), then right-click any channel and choose "Copy Channel ID." Paste the numeric string here.
