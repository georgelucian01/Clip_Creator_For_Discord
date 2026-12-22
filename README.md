# Clip Creator

**Make any gameplay clip fit Discord — trim it, compress it, post it. Local, free, no account.**

[**Download for Windows**](https://github.com/georgelucian01/Clip_Creator_For_Discord/releases/latest) · [What's new](https://github.com/georgelucian01/Clip_Creator_For_Discord/releases) · [All settings](static/docs.md)

![The editor: two parts of a recording marked on the timeline, with the expected size next to the export button](docs/editor.jpg)

Clip Creator is a small local video editor that runs in your browser. Mark the
parts of a recording to keep, join several keep-ranges into one clip, optionally
stretch and boost it, encode it under a size cap, and send it straight to a
Discord channel. Nothing leaves your PC unless you send it.

It is a Flask app for 64-bit Windows, available as an installer or a single
`ClipCreator.exe`.

![The home screen: finished exports and recent recordings](docs/home.jpg)

## Features

- **Recent recordings** — opens clips straight from your Videos folder, and
  instantly when they are on the same drive
- **Timeline with filmstrip, waveform and zoom** — keep several parts of a
  recording, keep just the last N seconds, or jump between its loudest moments
- **All audio tracks** — mix game, microphone and chat tracks into the clip, or
  pick one
- **Copy file** — paste the finished clip straight into Discord with Ctrl+V
- **Expected size and encoder shown before you export** — and whether the video is
  copied, cut losslessly or re-encoded. The copy paths apply
  only when the output codec and container already match your settings, no
  filters are needed, and the predicted result fits the cap. The AV1 presets
  intentionally re-encode.
- **Cut precision** — `Auto` re-encodes short cuts for an exact in-point when the
  keyframe would start too early; `Always` / `Never` override it globally, and
  **Cut exactly here** overrides one clip
- **Work queue** — upload many files, edit one at a time; **Export clip** pushes each
  clip to background processing and loads the next one
- **Stretch to 16:9** with black-bar detection for ultrawide and narrower sources
- **Vibrance** boost and a post-normalization **volume boost**
- **20 MB AV1 presets** (Smart, Best Quality, Fast) at source resolution, with
  adaptive frame rate and audio bitrate. The app measures the result and retries
  oversized exports from the source.
- **Codec / container conversion** — H.264 / HEVC / AV1 in MP4 / MKV / WebM
- **NVIDIA, AMD and Intel GPUs** — every encoder is tested with a real encode
  before it is used, and tested again when the card or driver changes. Clips that
  need no CPU filter are decoded, scaled and encoded entirely on the GPU. Falls
  back to another GPU, then the CPU, then a codec this PC can encode.
- **HDR → SDR tone mapping** and EBU R128 loudness normalization
- **Discord upload** — webhook (recommended) or a user token / Bot / Bearer token
- **Clips drawer** — search, sort, thumbnails, rename, copy, send, show in folder
  and delete; finished jobs keep their sources for **Edit again**
- **Background jobs** with progress polling, cancellation and restart recovery

## Install

**1. Get FFmpeg.** Clip Creator uses it to read and encode video. The quickest way is
this command in a terminal:

```powershell
winget install --id Gyan.FFmpeg --exact
```

Already have FFmpeg, or prefer to unzip it yourself? See [FFmpeg](#ffmpeg).

**2. Get Clip Creator** from the [latest release](https://github.com/georgelucian01/Clip_Creator_For_Discord/releases/latest):

- `ClipCreator-<version>-setup.exe` installs it for your user into
  `%LOCALAPPDATA%\ClipCreator` (no admin prompt), with a Start menu shortcut.
- `ClipCreator.exe` needs no installation. Put it in a folder of its own: your clips
  and settings are stored next to it.

**3. Run it.** Your browser opens at `http://127.0.0.1:5000`. A console window stays
open while the app runs; close it to stop.

The files are not code-signed, so Windows may say "Windows protected your PC". Choose
**More info**, then **Run anyway**, if you downloaded them from this page.

`uploads/`, `output/`, `config.json`, `output_meta.json`, `jobs_state.json` and
`encoder_cache.json` are created in the app's folder on first run. Uninstalling
removes the program, not your clips or settings.

### Updates

Clip Creator makes one request to the GitHub Releases API at startup and reports
whether a newer version exists (`GET /api/version`). It uploads nothing about your
clips, and you can turn it off with **Check for updates on startup** in Settings.

To update, run the new installer, or replace `ClipCreator.exe`. Your settings,
uploads and output stay in place. There is no background self-update.

## Run from source

```cmd
git clone https://github.com/georgelucian01/Clip_Creator_For_Discord.git
cd Clip_Creator_For_Discord
.\start.bat
```

`start.bat` creates a `.venv` next to the project on first run and installs
`requirements.txt` into it. It then starts the server and opens
`http://127.0.0.1:5000` once the server is ready. Later runs skip the install
unless `requirements.txt` changed. Close the window to stop the server.

The system Python 3 is used only to create `.venv`; CI uses Python 3.12. If Python
is missing, `start.bat` says where to get it.

You still need an FFmpeg build in `ffmpeg/bin/` (or set the path in
**Settings → FFmpeg path**).

## Build the .exe yourself

```cmd
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller clip_creator.spec --clean --noconfirm
```

Output: `dist/ClipCreator.exe` (single file, console attached). The spec bundles
`templates/`, `static/` and `waitress`, and excludes FFmpeg — ship that as a
sibling folder.

### Build the installer

The Inno Setup 6 script is [installer/clipcreator.iss](installer/clipcreator.iss):

```cmd
iscc installer\clipcreator.iss
```

Output: `dist/installer/ClipCreator-<version>-setup.exe`. Pass a version with
`iscc /DMyAppVersion=6.0.0 installer\clipcreator.iss`; otherwise the version in
the script is used.

If a repo-level `ffmpeg\` folder exists when the installer is compiled, the
installer offers to copy it into the install folder as a checked component. Put
the licence files that came with that FFmpeg build inside the folder — they are
copied along with the binaries.

## FFmpeg

FFmpeg is a separate program and is not included in the downloads. Clip Creator finds
it on the system PATH, in an `ffmpeg\bin` folder next to the app, or in the folder set
in **Settings → FFmpeg path**. Use a "full" build: the smaller "essentials" build has
no CPU encoder for AV1, so PCs without an AV1 graphics card export HEVC instead.

To keep it next to the app, or to ship it with your own build, use this layout:

```
ClipCreator/
├── ClipCreator.exe
├── LICENSE.txt
└── ffmpeg/
    ├── bin/
    │   ├── ffmpeg.exe
    │   └── ffprobe.exe
    ├── LICENSE
    └── COPYING
```

Pick a "release full" build from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/)
or an official build from [ffmpeg.org](https://ffmpeg.org/download.html), and
keep the `LICENSE` / `COPYING` files that come with it. The bundled FFmpeg is
distributed under the GPL, with its own licence text in that folder; Clip
Creator's own code is MIT (see [LICENSE](LICENSE)). FFmpeg source is available
from the upstream project.

`ffmpegPath` stays configurable: leave it at the default `ffmpeg/bin` for a
bundled build, point it at another folder, or leave it blank to use the system
PATH. **Detect** in Settings scans the usual install locations and validates each
candidate.

## Graphics cards

![The GPU panel in Settings, listing what each encoder can do](docs/gpu.jpg)

| | H.264 | HEVC | AV1 |
|---|---|---|---|
| NVIDIA | most GTX and RTX cards | most GTX and RTX cards | RTX 40 and newer |
| AMD | all recent cards | all recent cards | RX 7000 and newer |
| Intel | recent integrated graphics | recent integrated graphics | Arc and Core Ultra |

**Settings → GPU & encoders** shows what works on your PC. The app tests this with real
encodes. NVIDIA is tested on real hardware during development; AMD and Intel follow the
vendors' published settings, so please
[open an issue](https://github.com/georgelucian01/Clip_Creator_For_Discord/issues) if
something is off. Without a supported card, everything runs on the CPU.

## Using the editor

Clips are edited one at a time on a filmstrip timeline. Each clip keeps one or
more **segments** — the parts of the recording you want to keep; the gaps between
them are removed and the kept parts joined into a single output.

- Drag a block's edges to set its start and end; **Split / add** (or dragging
  across a dimmed area) keeps another part. The mouse wheel zooms.
- **Preview result** plays only the kept parts so you can check the cut.
- The panel on the right shows the expected size and how the clip will be made:
  copied as is, a fast lossless cut (which can start up to one keyframe early), or
  re-encoded with exact cuts. If a fast cut would start early, **Cut exactly
  here** fixes that clip.
- **Export clip** (`Ctrl+Enter`) runs in the background and opens the next pending
  file. *When it's done* decides whether it is also sent to Discord.
- Keyboard: `Space` play/pause, `←/→` step a frame, `Shift+←/→` step a second,
  `Alt+←/→` nudge the active segment, `Alt+Shift+←/→` resize it, `I` / `O` set its
  in/out, `+` split or add a segment, `L` next loud moment, `Ctrl+Z` / `Ctrl+Shift+Z` undo/redo.

Finished clips are named `{name}_{seconds}s_{MB}MB_{id}.{ext}`, for example
`sample_cut_12s_4.2MB_ab12cd34.mp4`. The **Clips** drawer lists them. Renaming changes the
display name only; the file keeps its name.

Source uploads are kept for **Keep uploads for (days)** (default 2, `0` = until
you clear them), so a finished job can be reopened with **Edit again** and
exported again without re-uploading.

## Configure Discord

Open **Settings** in the top-right.

### Webhook (recommended — no ToS risk)

In Discord: **Channel → Edit → Integrations → Webhooks → New Webhook → Copy URL**.
Paste it into Settings, choose mode "Webhook". Done.

### User token / Bearer / Bot

Pick "User token / Bot / Bearer" and paste your token. Set the **Token prefix**
to blank for a user token, `Bot` for a bot token, or `Bearer` for OAuth2.

> **Heads up:** sending messages with a *user account token* is technically a
> Discord ToS violation ("self-bot"), even for personal use. Use a webhook unless
> you specifically need a real user identity on the message.

The token is stored in `config.json` only when you click Save; that file is
git-ignored and the UI masks the value after saving.

The Discord channel ID is the last number in
`https://discord.com/channels/<server>/<channel>`.

## Settings

[static/docs.md](static/docs.md) is the single full settings reference — it is
also the app's in-app **?** help. A few of the most-used keys:

| Key | Default | Notes |
|---|---|---|
| `ffmpegPath` | `ffmpeg/bin` | Folder with `ffmpeg.exe` / `ffprobe.exe`. Empty = system PATH. |
| `hardware` | `auto` | `auto` / `cpu` / `amd` / `nvidia` / `intel` — `auto` picks the best validated family |
| `codec` | `av1` | `auto` / `h264` / `hevc` / `av1`. Auto prefers validated hardware AV1, then HEVC, then H.264. |
| `container` | `mp4` | `mp4` / `mkv` / `webm` (WebM is AV1-only) |
| `targetSizeMb` | `20` | Decimal MB cap, used when `discordTier` is `custom`. `0` = constant-quality mode. |
| `discordTier` | `free` | `custom` uses the target size; `free` = 20 MB, `basic` = 50 MB, `nitro` = 500 MB |
| `frameAccurateCutMode` | `auto` | `auto` / `always` / `never` — see Cut precision |
| `stretch` | `false` | Stretch sources wider or narrower than 16:9. Per-clip overrides exist. |
| `cleanupDays` | `14` | Delete `output/` files and thumbnails older than N days (`0` = never) |
| `retainUploadsDays` | `2` | Keep source uploads for re-editing (`0` = until Clear source copies) |
| `recordingsDir` | empty | Folder for Recent recordings. Empty = the Windows Videos folder. |
| `audioTracks` | `first` | `first` / `all` (mixed) / a track number, for multi-track recordings |

The full list and the exact auto-resolution thresholds live in
[static/docs.md](static/docs.md).

## Run the tests

A dev-only `pytest` suite lives in `tests/` — unit tests for the decision logic
plus real-encode integration and API tests.

```powershell
powershell -ExecutionPolicy Bypass -File tools\test.ps1
```

The script creates `.venv` if needed, installs `requirements.txt` when the
runtime packages are missing, installs `requirements-dev.txt` when pytest is
missing, then runs `python -m pytest -q` and returns pytest's exit code.

To run it by hand:

```cmd
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```

Tests write to `.tmp/test-data`, never to your real `uploads/`, `output/` or
`config.json`. Set `CLIPCREATOR_DATA_DIR` to use another folder, for example to run
several test files at the same time.

Tests skip cleanly when FFmpeg is unavailable; hardware-encoder tests run only
for the encoders the startup probe finds usable on this machine.

## Continuous integration

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on `windows-latest`:
Python 3.12, `requirements.txt` + `requirements-dev.txt`, FFmpeg via Chocolatey (once
with the full build, once with the essentials build, which has no CPU encoder for AV1),
then `python -m pytest -q --maxfail=5`. A second job builds the exe with
PyInstaller; it is allowed to fail so packaging rot is visible without blocking a
merge. That job also builds the installer, installs it, starts the app and checks its
version. Its files are kept for 14 days as the `ClipCreator-<version>` artifact, which is
what gets attached to a release.

## Repository layout

```
app.py                        — Flask backend, FFmpeg pipeline, job system, Discord
gpu.py                        — GPU detection and the NVIDIA / AMD / Intel pipelines
launcher.py                   — Entry point for the bundled exe (browser + server)
clip_creator.spec             — PyInstaller spec (bundles static/, templates/, waitress)
installer/clipcreator.iss     — Inno Setup installer script
templates/index.html          — UI
static/app.js                 — front-end logic
static/styles.css             — dark / light theme
static/docs.md                — in-app help and the single settings reference
static/favicon.svg            — app / browser icon
docs/                         — README screenshots
start.bat                     — creates .venv, installs requirements, runs launcher.py
tools/test.ps1                — creates/uses .venv and runs pytest
.github/workflows/ci.yml      — Windows CI (pytest + allowed-to-fail exe build)
tests/                        — pytest suite (dev-only)
requirements.txt              — runtime deps (Flask, requests, Werkzeug, waitress)
requirements-dev.txt          — dev-only deps (pytest)
config.example.json           — copy to config.json and edit
Benchmark Report.md           — full AV1 benchmark tables (quality, size error, speed)
Benchmark Results Summary.md  — why the AV1 presets are set the way they are
```

`encoder_cache.json`, `jobs_state.json` and `output_meta.json` are generated
sidecar files — safe to delete (they regenerate; deleting `encoder_cache.json`
forces an encoder re-probe, and deleting `output_meta.json` drops output display
names and captions).

## License

Clip Creator's own code is MIT — see [LICENSE](LICENSE). A bundled FFmpeg build
keeps its own GPL licence and attribution in `ffmpeg/`.
