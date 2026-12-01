# Clip Creator — Implementation Plan

**Derived from:** full code review of commit `c1ce615` (`Output drawer: cached thumbnails, bigger cards`)
**Scope:** correctness, onboarding, UX, security, architecture, distribution
**Audience:** human maintainer + multiple implementing agents
**Status of this file:** the plan is frozen. Do not edit it per-task; track task state in PR labels / the orchestrator's board (see §0.6).

Line numbers are anchors as of `c1ce615`; code may move. Locate by function/symbol name when a line no longer matches.

---

## 0. How to use this document

### 0.1 What this plan is (and is not)

- It contains **every finding** from the review, mapped to tasks (§9) or to the deferred list (§10).
- Every task has: ID, lane, dependencies, files, why, steps, acceptance criteria, verification command, complexity, impact.
- It is ordered so that **correctness and trust** land before **features**.
- It is **not** a rewrite mandate. The encoder pipeline, decision model and retry ladder are the best parts of the project and are marked *preserve* — do not refactor them while doing other tasks.

### 0.2 Lanes (one owner per lane at a time)

Multiple agents work in parallel **only across lanes**, never inside one lane. Each lane is a serial queue.

| Lane | Owns (write access) | Never touches |
|---|---|---|
| **B — Backend** | `app.py`, `launcher.py` | `static/`, `templates/`, `tests/` (except its own new test files) |
| **F — Frontend** | `static/app.js`, `static/styles.css`, `templates/index.html`, `static/favicon.svg` | `app.py`, `launcher.py` |
| **D — Docs & packaging** | `README.md`, `static/docs.md`, `settings-descriptions.md`, `clip_creator.spec`, `start.bat`, `requirements*.txt`, `.github/`, `installer/`, `tools/` | `app.py`, `static/app.js`, `templates/` |
| **Q — QA** | shared test modules (`tests/test_api.py`, `test_decisions.py`, `test_integration.py`); no product code | everything else |
| **Orchestrator** | this file, `IMPLEMENTATION_STATUS.md` | all source |

**Rule:** if a task genuinely needs a file from another lane, the orchestrator splits it into two tasks and sequences them (backend contract first, frontend consumption second). Never let two agents edit `app.py` or `static/app.js` concurrently — the conflict cost is larger than the parallelism gain.

**Test-file ownership:** a B/F task adds tests only in a new file named after itself (`tests/test_<ID>.py`). Only Q edits the shared suites. This keeps parallel branches mergeable.

### 0.3 Ground rules for every task

1. **One task = one branch = one PR.** Branch name: `task/<ID>-<short-slug>` (e.g. `task/C1-passthrough-mtime`).
2. **Do not change `DEFAULT_CONFIG` without a migration note** in the PR body (existing `config.json` files must keep working).
3. **Do not touch the preserve list** (§0.7) unless the task explicitly says so.
4. **Every backend task adds at least one unit test** in `tests/`; every frontend task runs the manual UI checks in §0.5 and records a before/after screenshot when a flow changes. No drive-by reformatting of untouched code.
5. **Never commit** `config.json`, `custom_presets.json`, `encoder_cache.json`, `jobs_state.json`, `uploads/`, `output/`, `.venv/`, `build/`, `dist/`, `.playwright-cli/`, or screenshots.
6. **API changes go in `app.py` first**, with the contract in §0.4 updated by the orchestrator before frontend work starts.
7. **A task is not done until** its verification command passes locally and its acceptance criteria are checkable by a reviewer who did not write the code.

### 0.4 Frozen API contract v1 (frontend may build against this)

These are additive; no existing field is removed or renamed.

| Endpoint | Method | Request | Response |
|---|---|---|---|
| `/api/predict` | POST | `{items:[{filename, segments, opts?}], opts?}` | `{items:[{filename, mode, reason, predicted_mb, fits, keyframe_offset_s, target_mb}]}` |
| `/api/jobs` | GET | — | `{jobs:[{id, status, stage, progress, done, total, outputs, errors, details, created}]}` |
| `/api/keyframes/<filename>` | GET | — | `{filename, duration, keyframes:[seconds]}` |
| `/api/health` | GET | — | `{ffmpeg, ffmpeg_path, ffmpeg_version, encoders:{status:"pending"\|"ready", ...}}` |
| `/api/ffmpeg/detect` | POST | — | `{candidates:[{path, valid, version}], current}` |
| `/api/outputs` | GET | `?q=&limit=&offset=&sort=` | `{items:[...], total, offset, limit}` (back-compat: a bare array is acceptable only if `limit` is absent) |
| `/api/output/<name>/meta` | PATCH | `{display_name?, caption?}` | `{ok, filename}` |
| `/api/process` | POST | existing + optional `caption` per item | existing + `outputs` uses final human names |

`mode` is always one of `PASSTHROUGH`, `STREAM_COPY_CUT`, `FULL_ENCODE` — the same strings `decide_mode()` already returns. Do not invent a second vocabulary in the UI.

### 0.5 Verification recipes (Windows / PowerShell)

```powershell
# 0) dev env (P0-1 must be done first)
.\.venv\Scripts\python.exe -m pytest -q

# 1) run the app against this repo (no browser popup)
.\.venv\Scripts\python.exe app.py            # prints http://127.0.0.1:5000/

# 2) health + capabilities
Invoke-RestMethod http://127.0.0.1:5000/api/health | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:5000/api/capabilities | ConvertTo-Json -Compress

# 3) pipeline smoke test (pick any file already in uploads/)
$body = @{ items = @(@{ filename = "<an-upload>.mp4"; segments = @(@{ start = 1.0; end = 3.0 }) }) } | ConvertTo-Json -Depth 6
$j = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/process -ContentType application/json -Body $body
do { Start-Sleep -Milliseconds 400; $s = Invoke-RestMethod "http://127.0.0.1:5000/api/job/$($j.job_id)" } while ($s.status -in 'queued','running')
$s.summaries; $s.errors

# 4) cut-precision check (C2 acceptance): requested 1.0 -> 3.0, actual duration from ffprobe
ffprobe -v error -show_entries format=duration -of default=nw=1 "output\<job output>.mp4"

# 5) UI check: server + a browser at 1280x720 and 1600x1000
#    reload, Settings, editor with one clip, Output drawer open
```

### 0.6 Task state

Do not edit this file to mark progress. The orchestrator maintains `IMPLEMENTATION_STATUS.md`:

```
| ID | State | Branch | PR | Notes |
| C1 | done  | task/C1-passthrough-mtime | #12 | |
```

States: `todo → claimed → in-review → done → blocked`. One line per task, append-only.

### 0.7 Preserve list (do not break)

- `_test_hw_encoder` decode-verification, `verify_encoder` fallback, `output_decodes_ok` ([app.py](app.py#L464-L588)).
- `decide_mode` ordering and its human-readable reasons ([app.py](app.py#L607-L670)).
- `size_budget` / `pick_audio_bitrate` / the overshoot correction loop ([app.py](app.py#L753-L757), [app.py](app.py#L1609-L1618)).
- The retry ladder (hw decode → compatible rate control → CPU → single pass) ([app.py](app.py#L1554-L1618)).
- `safe_inside` path containment, atomic `.tmp` + `os.replace` thumbnails ([app.py](app.py#L1798-L1809), [app.py](app.py#L2236-L2260)).
- Preset credential stripping (`PRESET_EXCLUDED`).
- The quality of `docs.md` and the benchmark narrative.

---

## 1. Task index

| ID | Task | Phase | Lane | Deps | Cx | Impact |
|---|---|---|---|---|---|---|
| P0-1 | Make the test suite runnable by default | 0 | D | — | T | 4 |
| P0-2 | CI workflow (Windows, pytest, build check) | 0 | D | P0-1 | L | 4 |
| P0-3 | Baseline bug-repro suite for the four confirmed defects | 0 | Q | P0-1 | L | 3 |
| C1 | Passthrough output mtime (sort + cleanup bug) | 1 | B | — | T | 4 |
| C2a | Keyframe map + cut-offset in `decide_mode` output | 1 | B | — | M | 4 |
| C2b | Truthful cut-precision UI + "Make exact" | 1 | F | C2a, C3a | M | 5 |
| C2c | Default `frameAccurateCut` policy for short clips | 1 | B | C2a | L | 4 |
| C3a | `POST /api/predict`, remove duplicated decision logic | 1 | B | C2a | M | 4 |
| C3b | Delete `predictMode` and consume `/api/predict` | 1 | F | C3a | M | 3 |
| C4 | Atomic config/preset writes | 1 | B | — | T | 3 |
| C5 | Remove browser token capture (security/ToS) | 1 | B+F+D | — | L | 4 |
| C6 | Normalize legacy `hardware_always`; stop advertising copy paths | 1 | B | — | T | 2 |
| B-CFG1 | Per-key config validation (never reset the whole config) | 1.5 | B | — | L | 3 |
| B-PERF1 | Filmstrip/thumbnail: no full-file decode, single-flight | 1.5 | B | C2a | M | 3 |
| B-PERF2 | Upload without the double disk write | 1.5 | B | — | M | 3 |
| B-SEC1 | Local-origin hardening for the HTTP API | 1.5 | B | B-CFG1 | M | 4 |
| O1 | FFmpeg missing: blocking setup card + detect endpoint | 2 | B+F | — | M | 5 |
| O2 | Non-blocking startup probe | 2 | B | O1 | M | 4 |
| O3 | Empty state / first-run copy | 2 | F | — | T | 3 |
| O4 | `GET /api/jobs` + hydrate restored jobs | 2 | B+F | — | L | 3 |
| F1 | Estimated size + fits readout before DONE | 3 | F | C3a | L | 4 |
| F2 | Human output names + caption → Discord message | 3 | B+F | — | M | 3 |
| F3 | Keep source uploads; allow re-edit | 3 | B+F | O4 | M | 4 |
| F4 | Output drawer at scale (search/group/paging) | 3 | B+F | — | M | 3 |
| F5 | Discord 429/backoff + upload progress | 3 | B+F | — | M | 3 |
| F6 | Rendered preview of the cut (proxy) | 3 | B+F | C3a | H | 4 |
| S1 | Settings Simple/Advanced split + search | 4 | F | — | M | 4 |
| S2 | Frontend quick-win bugs (CSS vars, focus, dead CSS, favicon) | 4 | F | — | T | 2 |
| S3 | Modal accessibility (roles, focus trap, restore) | 4 | F | — | L | 3 |
| S4 | One source of truth for settings docs | 4 | D | — | L | 2 |
| S5 | Per-clip controls: show changed-from-default + reset | 4 | F | — | L | 2 |
| E1 | Editor layout: full-width timeline + right rail | 5 | F | F1 | H | 5 |
| E2 | Timeline zoom, waveform, snapping | 5 | B+F | E1 | H | 4 |
| E3 | Undo/redo for segments | 5 | F | E1 | M | 3 |
| E4 | Touch/keyboard parity for timeline | 5 | F | E1 | M | 3 |
| D1 | Installer + auto-update | 6 | D | O1 | H | 4 |
| D2 | Bundle FFmpeg (license-compliant) | 6 | D | O1 | M | 5 |
| D3 | Positioning/rename pass | 6 | D | — | L | 4 |
| D4 | Watch folder / tray / hotkey | 6 | B+F | F3, O1 | H | 5 |
| D5 | Auto-split / auto-trim to fit (differentiator) | 6 | B+F | C2a, F1, C3a | H | 5 |

Complexity: T < 1 h, L ≈ 1 day, M ≈ 2–4 days, H ≈ 1–2 weeks.

### 1.1 Suggested parallel batch 1 (5 agents, no file overlap)

| Agent | Lane | Tasks | Notes |
|---|---|---|---|
| A1 | B | C1, C4 | Two tiny, isolated `app.py` edits; do them first and merge early |
| A2 | F | S2, O3 | Pure `styles.css` / `index.html` edit; no `app.js` |
| A3 | D | P0-1, P0-2, S4 | Tooling and docs only |
| A4 | Q | P0-3 | Test-only; depends on P0-1 landing |
| A5 | B→F→D | C5 | Sequenced, one file per stage: B deletes routes → F removes the UI → D removes docs |

Everything else waits for the API contract work (C2a, C3a) to land.

---

## 2. Phase 0 — Make the project safe to change

### P0-1 — Make the test suite runnable by default
- **Lane:** D · **Complexity:** T · **Impact:** 4 · **Deps:** —
- **Why:** `python -m pytest` fails today with `No module named pytest`. The 173-test suite is the project's best safety net and it is opt-in, undocumented in CI, and the README's instructions mutate the main venv.
- **Steps:**
  1. Add `requirements-dev.txt` containing `pytest>=8.0` (and nothing else).
  2. Update `README.md` → "Run the tests": two commands, one to install dev deps, one to run.
  3. Add a `test` target to `start.bat`? No — keep `start.bat` for running the app only. Add `tools/test.ps1` that installs dev deps if missing and runs pytest.
  4. Confirm `.gitignore` covers `.pytest_cache/` (it does).
- **Acceptance:** a clean checkout + `.venv` + `tools/test.ps1` produces a pass/skip summary and exit code 0 (skips when ffmpeg is absent).
- **Verify:** `.\.venv\Scripts\python.exe -m pytest -q` after installing.
- **Notes:** the suite imports `app`, which triggers `startup()`, the encoder probe and cleanup at import time (see O2). Do not fix that here; just make it run.

### P0-2 — CI workflow
- **Lane:** D · **Complexity:** L · **Impact:** 4 · **Deps:** P0-1
- **Why:** no `.github/` exists; nothing verifies the suite or that the exe still builds. A single `pytest` on push would have caught C1's category of bug if a test existed.
- **Steps:**
  1. `.github/workflows/ci.yml`: `windows-latest`, setup-python 3.12, `pip install -r requirements.txt -r requirements-dev.txt`, `choco install ffmpeg -y --no-progress` (tests also skip cleanly without it), `python -m pytest -q --maxfail=5`.
  2. Second job (allowed to fail): `pip install pyinstaller && pyinstaller clip_creator.spec --clean --noconfirm` to catch packaging rot.
  3. Cache pip downloads only.
- **Acceptance:** green CI on a PR that touches `app.py`; the build job either passes or is explicitly `continue-on-error: true` with a note.
- **Verify:** open the PR and check the Actions tab.

### P0-3 — Baseline bug-repro suite
- **Lane:** Q · **Complexity:** L · **Impact:** 3 · **Deps:** P0-1
- **Why:** five confirmed defects must be locked down before fixes, so a regression is visible. This is the only test task that is allowed to write failing tests first.
- **Steps:** add `tests/test_regressions.py` with `xfail(strict=False)` or `pytest.mark.xfail` covering:
  1. Passthrough output mtime equals *now*, not the source mtime (C1).
  2. `coerce_config_values` keeps valid keys when one value is invalid (B-CFG1).
  3. `/api/predict` returns `FULL_ENCODE` when `codec=auto` and the source codec differs (C3a).
  4. A stream-copy cut reports `keyframe_offset_s > 0` when no keyframe is at the requested start (C2a).
  5. A cross-origin `POST /api/upload` is rejected once B-SEC1 lands (this test is `skip` until then).
- **Acceptance:** tests fail (or xfail) on `c1ce615`; after the corresponding task they pass and the xfail markers are removed by that task's author.
- **Verify:** `pytest tests/test_regressions.py -q`.

---

## 3. Phase 1 — Correctness and trust (critical)

### C1 — Passthrough outputs inherit the source mtime
- **Lane:** B · **Complexity:** T · **Impact:** 4 · **Deps:** — · **Files:** `app.py` (`process_clip`, passthrough branch, ~[app.py](app.py#L1324-L1329))
- **Why (verified):** `shutil.copy2` preserves the source mtime. Consequences: (a) the Output drawer's "Newest" sort buries a clip just produced; (b) `cleanup_old_files()` deletes by mtime, so a one-minute-old passthrough of a month-old recording can be deleted at the next launch.
- **Steps:**
  1. After `candidate.replace(output_path)` in the copy path, call `os.utime(output_path, None)` (or copy with `shutil.copy` + `shutil.copystat` for perms only).
  2. Apply to both `PASSTHROUGH` and the `STREAM_COPY_CUT` fallback path if it ever takes the copy branch.
  3. Add a unit test asserting `st_mtime >= start_time - 1` after a passthrough run.
- **Acceptance:** passthrough output mtime is within a few seconds of completion; the Output drawer lists it first.
- **Verify:** the §0.5 passthrough smoke run + `(Get-Item output\<name>).LastWriteTime`.
- **Rollback:** revert one line.

### C2a — Keyframe map and cut-offset in the decision
- **Lane:** B · **Complexity:** M · **Impact:** 4 · **Deps:** — · **Files:** `app.py`
- **Why (verified):** a 1.0→3.0 s request produced a **3.09 s** file starting at 0.066 s, silently. The cut precision problem is inherent to `-c copy`; the bug is that the app does not say so. The UI cannot warn without knowing the nearest preceding keyframe.
- **Steps:**
  1. Add `probe_keyframes(path) -> list[float]` using packet flags — no decode:
     ```
     ffprobe -v error -select_streams v:0 -show_packets -show_entries packet=pts_time,flags -of csv=p=0 <file>
     ```
     Keep timestamps whose flags contain `K`. Cache in `probe_video`'s info dict under `keyframes` (cap the stored list at, say, 5,000 entries; for longer files store every Nth keyframe plus exact neighbours — or simply store the raw list, it is small).
  2. Add `keyframe_offset(path, start, info) -> float` returning `start - nearest_keyframe_at_or_before(start)`, or `0.0` if unknown/no keyframe.
  3. `decide_mode()` gains an optional `extra` field `keyframe_offset_s` for the `STREAM_COPY_CUT` branch (do not change its signature; extend the `extra` dict it already returns).
  4. `process_clip()` appends to the summary: `"starts up to {offset:.2f}s before the requested in-point (keyframe-aligned)"` when offset > 0.05 and the mode is `STREAM_COPY_CUT`.
  5. New route `GET /api/keyframes/<filename>` per §0.4.
- **Acceptance:** for a source whose GOP is 2 s, a requested 1.0 s cut reports `keyframe_offset_s ≈ 1.0`; for 0.0 s it reports 0.0; unknown files return `[]` without raising.
- **Verify:** `Invoke-RestMethod http://127.0.0.1:5000/api/keyframes/<upload>` and compare with the actual `-c copy` output duration.
- **Risks:** ffprobe on exotic containers; wrap in try/except and degrade to `[]`. Do not run this on upload if it delays the upload response > ~300 ms — measure on a 10-minute clip and, if slow, compute lazily on first predict.

### C2b — Truthful cut-precision UI and "Make exact"
- **Lane:** F · **Complexity:** M · **Impact:** 5 · **Deps:** C2a, C3a · **Files:** `static/app.js`, `static/styles.css`, `templates/index.html` (only if new markup is needed)
- **Why:** this is the largest trust hazard in the product. Today the badge says "Stream-copy" while the output includes footage the timeline showed as deleted.
- **Steps:**
  1. Badge vocabulary (three states, plain language): `Passthrough · no re-encode`, `Fast cut · keyframe-aligned`, `Re-encode · exact cut`.
  2. When the predicted mode is `STREAM_COPY_CUT` and `keyframe_offset_s > 0.05`, show a warning chip next to the badge: `starts up to 1.2 s early` with a button **Make exact**.
  3. `Make exact` sets `clip.frameAccurate = true` (a new per-clip flag) which is merged into the item opts as `frameAccurateCut: true`; it does not mutate global settings.
  4. Add a visible-but-quiet line under the toolbar: `Keyframe-aligned cuts can include up to 2 s before your in-point.` Link it to the docs anchor.
  5. When `frameAccurateCut` is on, the badge becomes `Re-encode · exact cut` and the warning disappears.
  6. If `/api/predict` fails, hide the badge and the warning — never show a guessed state again.
- **Acceptance:** with the 2 s-GOP sample, requesting 1.0→3.0 shows `starts up to ~1 s early` + **Make exact**; clicking it flips the badge to `Re-encode · exact cut`; the resulting job's summary contains `exact`; the produced duration is within one frame of 2.0 s.
- **Verify:** manual UI run at 1280×720 (screenshot before/after) + the §0.5 duration check.
- **Do not:** add a modal, toast-only warning, or per-render animation.

### C2c — Default cut-precision policy
- **Lane:** B · **Complexity:** L · **Impact:** 4 · **Deps:** C2a · **Files:** `app.py` (`DEFAULT_CONFIG`, `migrate_config`)
- **Why:** precision should be the default for short clips; the current default silently trades correctness for speed.
- **Steps:**
  1. Keep the config key `frameAccurateCut` but add `frameAccurateCutMode: "auto"` as the new default with values `auto | always | never`.
  2. `auto` means: force a full encode when `total_kept_s <= 120` **and** the keyframe offset exceeds 2 frames; otherwise allow stream copy.
  3. Migration: if an existing config has the boolean, map `true → always`, `false → never`. Document in the PR.
  4. Emit the applied policy in the job summary so it is auditable.
- **Acceptance:** a 2 s cut of a 2 s-GOP source is exact by default; a 5-minute cut is still fast; old configs still load and behave as before.
- **Verify:** unit test over the matrix (`auto/always/never` × duration × offset) + one live job per branch.
- **Risk:** processing time for short clips goes up (still seconds on GPU). Confirm on NVENC before merging.

### C3a — `POST /api/predict`; one decision engine
- **Lane:** B · **Complexity:** M · **Impact:** 4 · **Deps:** C2a · **Files:** `app.py`
- **Why (code-confirmed):** the frontend duplicates `decide_mode` and has drifted — with `codec=auto` it reports "Auto codec" while the backend full-encodes.
- **Steps:**
  1. Extract the stitched job-opts builder currently inlined in `api_process` ([app.py](app.py#L2100-L2124)) into `build_job_opts(cfg, data_opts) -> dict`, used by `/api/process` and `/api/predict`.
  2. Add `POST /api/predict` per §0.4; reuse `coerce_config_values`, `probe_video`, `decide_mode`, `size_budget`.
  3. Return `mode`, `reason`, `predicted_mb`, `fits`, `keyframe_offset_s`, `target_mb`. `fits` is `predicted_mb <= target_mb` (or `null` when the target is 0).
  4. Do not persist anything; keep it read-only and cheap (probe is cached; keyframes are cached).
- **Acceptance:** `decode(codec=auto, source=h264)` returns `FULL_ENCODE`; the response matches the mode the job actually uses for the same input; no 500s on unknown filenames (404).
- **Verify:** P0-3 test 3 + a direct call.

### C3b — Delete `predictMode`; consume the endpoint
- **Lane:** F · **Complexity:** M · **Impact:** 3 · **Deps:** C3a · **Files:** `static/app.js`
- **Steps:**
  1. Remove `predictMode` ([app.js](static/app.js#L545-L575)) and the `cut-badge` computation inside `layoutEditor`.
  2. Call `/api/predict` debounced 250 ms on segment change, clip load, and control change; store the result on the clip (`clip.prediction`).
  3. Render the badge only from `clip.prediction`; render `…` while pending; hide on error.
  4. Keep `updatePreview()` (visual preview) independent — it stays client-side.
- **Acceptance:** no remaining client-side mode logic (`grep -n "predictMode" static/app.js` → nothing); the badge matches the job row's stage/summary for the same clip in all three modes.
- **Verify:** manual matrix: whole clip, trim, multi-segment, stretch on, vibrance ≠ 1, target 0.

### C4 — Atomic config/preset writes
- **Lane:** B · **Complexity:** T · **Impact:** 3 · **Deps:** — · **Files:** `app.py` (`save_config`, `save_custom_presets`)
- **Why:** `open(..., "w")` truncates first; a crash/power loss mid-write loses the webhook/token/settings. The thumbnail code already does this correctly ([app.py](app.py#L2256-L2257)) — reuse the pattern.
- **Steps:**
  1. `_atomic_write_text(path, text)`: write `path.with_suffix(path.suffix + ".tmp")`, `os.replace`, best-effort `fsync` on the temp handle.
  2. Use it in `save_config`, `save_custom_presets`, and `_write_state`.
  3. Handle the read-only-directory case with a logged warning, never an exception escaping a request.
- **Acceptance:** killing the process during a save leaves either the old or the new file, never a truncated one; a unit test simulates a write failure and asserts the original is intact.
- **Verify:** unit test + manual kill during a 5 MB config write (temporary test hook).

### C5 — Remove browser token capture
- **Lane:** B then F then D · **Complexity:** L · **Impact:** 4 · **Deps:** — · **Files:** `app.py`, `templates/index.html`, `static/app.js`, `static/docs.md`, `README.md`, `TODO-discord-token-browser-capture.md`
- **Why:** the feature launches the user's real browser profile, scrapes the `Authorization` header from every request, returns the raw token to the page, persists it in plaintext, violates Discord ToS, is unverified end-to-end, and is excluded from the shipped exe anyway. It is also the one thing in the project that could get a user's account actioned.
- **Steps (B):**
  1. Delete `GET /api/browsers`, `POST /api/discord-token-via-browser`, `_fetch_token_via_browser`, `_detect_browsers`, `_zen_default_profile`, `_strip_auth_prefix`.
  2. Keep token *paste* support (`discordMode: token`) — that is a legitimate, user-supplied path.
  3. Keep `/api/config` masking unchanged.
- **Steps (F):**
  4. Remove the browser `<select>`, `#btn-get-token`, `#token-fetch-status`, `loadBrowserChoice`, `detectedBrowsers`, the click handler, and any `playwright` copy.
- **Steps (D):**
  5. Remove the "Get token via browser" paragraphs from README and `docs.md`; delete `TODO-discord-token-browser-capture.md`; remove the optional playwright lines from `requirements.txt` if present.
- **Acceptance:** `grep -ri "playwright\|token-via-browser\|browser-choice\|discord-token-via-browser"` over the repo (excluding `.venv`, `build`, `dist`) returns nothing; Settings in token mode shows only the paste field; `pip install -r requirements.txt` does not pull Playwright.
- **Verify:** start the app, open Settings, switch mode to token, confirm no browser row and Save round-trips the token.

### C6 — Normalize legacy `hardware_always`; stop over-promising the copy paths
- **Lane:** B · **Complexity:** T · **Impact:** 2 · **Deps:** — · **Files:** `app.py`, `README.md`
- **Steps:**
  1. In `coerce_config_values`, map `encoderQualityMode: "hardware_always" → "auto"` on read (accept it, normalize it, keep saving `auto`).
  2. Leave the value out of the `<select>` (already absent).
  3. README: replace the "copies instead of re-encoding whenever it can" headline promise with the accurate version: copy paths apply when the output codec/container already match the settings; the AV1 presets intentionally re-encode. Do this **after** C2b, so the README can describe the new badge vocabulary.
- **Acceptance:** a config containing `hardware_always` loads, runs, and is rewritten as `auto` on next save.
- **Verify:** unit test in `tests/test_decisions.py` config section.

---

## 3A. Phase 1.5 — Backend robustness (parallel with Phase 2)

### B-CFG1 — Per-key config validation
- **Lane:** B · **Complexity:** L · **Impact:** 3 · **Deps:** — · **Files:** `app.py`
- **Why (code-confirmed):** in `api_process`, `coerce_config_values(cfg)` returns `(None, error)` for a single bad value and the caller then throws the **whole** config away (`cfg = DEFAULT_CONFIG.copy()`), silently changing every setting for that job.
- **Steps:**
  1. Change `coerce_config_values` to return `(cleaned, errors: list[str])` — valid keys kept, invalid keys dropped with a message.
  2. Update `/api/config` (reject with a 400 listing the invalid keys) and `/api/process` (log the errors, keep the valid config).
  3. Never fall back to all-defaults silently; if the config file is unreadable, log loudly and use defaults **once**, with a warning surfaced in `/api/health`.
- **Acceptance:** a config with one invalid value (`vibrance: "loud"`) keeps `codec`, `targetSizeMb`, `discordWebhook` intact for the job; `/api/config` POST returns a field-specific error.
- **Verify:** unit test in `tests/test_decisions.py`; live test with a hand-broken `config.json` (restore afterwards).

### B-PERF1 — Filmstrip/thumbnail generation
- **Lane:** B · **Complexity:** M · **Impact:** 3 · **Deps:** C2a · **Files:** `app.py`
- **Why:** `_filmstrip_for()` decodes the entire file to tile 15 frames ([app.py](app.py#L2283-L2313)); a 10-minute 1440p clip blocks a Flask worker for a long time, and concurrent requests for the same file spawn duplicate ffmpeg processes.
- **Steps:**
  1. Build the strip from keyframe/packet seek positions: 15 `-ss <t> -i <file> -frames:v 1` frames tiled via `hstack`, or a single `-skip_frame nokey -vf "select=…,scale=160:-1,tile=15x1"` pass. Measure both on the 10-minute clip and keep the faster.
  2. Add a single-flight map: `{cache_key: threading.Lock}` so the second request waits for the first instead of re-running ffmpeg.
  3. Serve the strip asynchronously (the UI already tolerates a missing background image — `filmImg.onload`).
- **Acceptance:** warm filmstrip < 200 ms; cold filmstrip for a 10-minute 1440p clip < 1.5 s; two simultaneous requests result in one ffmpeg process (`Get-Process ffmpeg` during the test).
- **Verify:** timing script + process count; UI check that the strip still appears.

### B-PERF2 — Upload path
- **Lane:** B · **Complexity:** M · **Impact:** 3 · **Deps:** — · **Files:** `app.py`
- **Why:** Werkzeug spools the request body to a temp file, then `f.save(path)` copies it — a 2 GB upload writes 4 GB.
- **Steps:**
  1. Preflight `shutil.disk_usage(UPLOAD_DIR)` against `request.content_length`; reject with 507 and a clear message when short.
  2. Stream `request.stream` in 1 MB chunks to the final path; on any exception, unlink the partial file.
  3. Keep the existing name-collision scheme and probe behavior.
- **Acceptance:** a large upload writes ≈ input size once (measure free space before/after), and an aborted upload leaves no partial file.
- **Verify:** upload a 500 MB clip, compare disk deltas; kill the request midway and check `uploads/`.

### B-SEC1 — Local-origin hardening
- **Lane:** B · **Complexity:** M · **Impact:** 4 · **Deps:** B-CFG1 · **Files:** `app.py`
- **Why:** no Origin/Host checks; `POST /api/upload` is a cross-origin "simple request" any website can fire at `127.0.0.1:5000`, and `/api/discord`/`/api/config` accept JSON via `force=True`, bypassing the CORS preflight that currently protects them.
- **Steps:**
  1. Reject mutating requests whose `Origin` is present and not in an allowlist of `http://127.0.0.1:<port>` / `http://localhost:<port>`.
  2. Require `request.is_json` on `/api/config`, `/api/discord`, `/api/custom-presets`, `/api/predict`; remove `force=True`.
  3. Add a per-process secret injected into `index.html` (`<meta name="api-token" content="…">`) and require `X-Api-Token` on mutating routes; same-origin JS reads and sends it. This blocks DNS-rebinding reads even if the Origin check is bypassed.
  4. Keep the server bound to `127.0.0.1`; do not add remote access.
- **Acceptance:** a cross-origin form POST to `/api/upload` is rejected; the app's own UI is unaffected; `curl` without the token is rejected with 403.
- **Verify:** `Invoke-WebRequest` with a forged `Origin`; manual UI regression pass.

---

## 4. Phase 2 — First run and onboarding

### O1 — FFmpeg missing: blocking, actionable setup
- **Lane:** B + F · **Complexity:** M · **Impact:** 5 · **Deps:** — · **Files:** `app.py`, `static/app.js`, `templates/index.html`, `static/styles.css`
- **Why:** without FFmpeg the app is dead, yet the only signal is a 9 px dot and the failure text is `probe failed: [WinError 2] The system cannot find the file specified`. This is the top adoption blocker.
- **Steps (B):**
  1. Extend `GET /api/health` per §0.4: `ffmpeg_version` (first line of `-version`), `ffmpeg_path`.
  2. Add `POST /api/ffmpeg/detect`: scan `shutil.which("ffmpeg")`, `BASE_DIR/ffmpeg/bin`, `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*`, `C:\ffmpeg\bin`, `%ProgramFiles%\ffmpeg\bin`; validate each with `-version`; return candidates.
  3. Make uploads fail with a typed error: if `get_bins()` cannot execute, return HTTP 503 with `{"error":"ffmpeg_missing","detail":...}` from `/api/upload`.
- **Steps (F):**
  4. On load, if `!health.ffmpeg`, replace the dropzone content with a setup card: title "FFmpeg is required", one sentence, buttons **Detect folder** (calls `/api/ffmpeg/detect`, lists candidates, applies the chosen path through `POST /api/config`) and **Open Settings**.
  5. Header health dot becomes a labelled chip (`Ready` / `FFmpeg missing`) that opens the card.
  6. Upload failure with `error === "ffmpeg_missing"` opens the same card instead of a toast.
- **Acceptance:** delete/rename `ffmpegPath` so no binary resolves; on reload the dropzone is replaced by the setup card; **Detect folder** finds the WinGet install on this machine and, after applying, a drop uploads and encodes.
- **Verify:** manual, plus `Invoke-RestMethod -Method Post http://127.0.0.1:5000/api/ffmpeg/detect`.
- **Note:** browsers cannot return an arbitrary absolute folder path from a file picker, so "Detect" + a text field is the only viable UX; do not fake a native folder dialog.

### O2 — Non-blocking startup probe
- **Lane:** B · **Complexity:** M · **Impact:** 4 · **Deps:** O1 · **Files:** `app.py`, `launcher.py`
- **Why:** `startup()` runs at import and performs up to nine sequential test encodes before the server binds; first launch on a box with broken GPUs can sit on a blank console for a long time. It also makes every `pytest` run do encoding work.
- **Steps:**
  1. Introduce `create_app()` (Flask app + routes registration) and move `startup()` behind a `main()` entry point; keep a thin `if __name__ == "__main__"` that calls it. Update `launcher.py` and `tests/conftest.py` accordingly.
  2. Split startup into `startup_fast()` (dirs, config migration, cleanup) and a background thread running `probe_encoders()`.
  3. Track probe state in a module dict; `GET /api/capabilities` returns `{"status":"pending"|"ready","encoders":{...}}` (keep the old flat map for back-compat until F is updated, or coordinate the field in the same PR).
  4. Document the interim behavior: until the probe is ready, `verify_encoder` trusts the configured encoder (existing logic) and the retry ladder covers failures.
- **Acceptance:** `time to first HTTP 200 on /` is < 2 s on a cold cache; `/api/capabilities` reports `pending` then `ready`; jobs submitted while pending still complete (or fall back cleanly); `pytest` no longer probes encoders at import (use a `TESTING` env guard).
- **Verify:** delete `encoder_cache.json`, start the app, time the first request, watch the capability endpoint flip.

### O3 — Empty state and first-run copy
- **Lane:** F · **Complexity:** T · **Impact:** 3 · **Deps:** — · **Files:** `templates/index.html`, `static/styles.css`
- **Why:** the landing screen says "Drop videos here" and nothing else. It never mentions Discord, trimming, or what happens next.
- **Steps:**
  1. Replace `.dropzone-inner` with: title `Drop a clip to fit Discord`, sub `Trim it, compress it, post it. Nothing leaves your PC.`, and three quiet bullets: `Cut anywhere in the clip` / `Always fits your size cap` / `Sends straight to your channel`.
  2. Add a secondary row: `Settings` link + `How it works` (opens the docs modal).
  3. Shrink the dropzone (`min-height: 38vh`) so the page does not look empty on a 1080p screen; keep the existing drag/keyboard handlers untouched.
- **Acceptance:** no handler or `id` changes; the dropzone still opens the file picker by click, Enter and Space; copy has no encoder jargon.
- **Verify:** manual at 1280×720 and 1920×1080; screenshot in the PR.

### O4 — `GET /api/jobs` and restored-job hydration
- **Lane:** B then F · **Complexity:** L · **Impact:** 3 · **Deps:** — · **Files:** `app.py`, `static/app.js`
- **Why (code-confirmed):** jobs are persisted and re-queued on restart, but the client only knows about jobs it created in this page session. After a crash the encode runs invisibly and completion produces no notification.
- **Steps (B):**
  1. `GET /api/jobs` per §0.4, using `_job_view` and skipping `proc`/`log`; sort by `created` desc; cap 50 (existing `JOBS_CAP`).
- **Steps (F):**
  2. On init, fetch `/api/jobs`, merge into `state.jobs` (skip ids already present), render, and start polling if any are active.
  3. Mark hydrated rows with a subtle `restored` hint in the timing line.
- **Acceptance:** start a job, kill the server, restart, reload the page → the job appears and progress advances; completion fires the toast/sound/notification path exactly once.
- **Verify:** manual kill/restart with a long two-pass job.

---

## 5. Phase 3 — Feedback loop and output workflow

### F1 — Estimated size and fits readout
- **Lane:** F · **Complexity:** L · **Impact:** 4 · **Deps:** C3a · **Files:** `static/app.js`, `static/styles.css`
- **Why:** users are blind between DONE and completion. `predicted_mb` already exists in the decision `extra`; show it.
- **Steps:**
  1. In the toolbar, next to the keep readout: `~12.4 MB · fits 20 MB` (green) or `~27 MB · over 20 MB → will re-encode` (warn). Use `/api/predict`, never local math.
  2. When the target is 0: `no size cap`.
  3. Show `exact size after encoding` in the tooltip to avoid implying precision.
- **Acceptance:** changing the in/out or the export preset updates the estimate within ~300 ms; the estimate is within ±20% of the finished file on the three test clips.
- **Verify:** manual matrix + compare with job summaries.

### F2 — Human output names and a caption
- **Lane:** B then F · **Complexity:** M · **Impact:** 3 · **Deps:** — · **Files:** `app.py`, `app.js`, `index.html`
- **Why:** outputs are named `Desktop_2026.07.25_-_23.35.20.65.DVR_1_1795880348366_<jobid>.mp4` — unreadable in the drawer, unreadable in Discord.
- **Steps (B):**
  1. After the encode, rename `output_path` to `"{clean_stem}_{kept:g}s_{size_mb:.1f}MB_{job_id}.{container}"`; `clean_stem` = upload stem minus the leading timestamp (reuse the existing regex) and sanitized to `[A-Za-z0-9._- ]`.
  2. Accept an optional `caption` per item; return it in the job dict and use it as the default Discord message for auto-send.
  3. Collision-safe: append `_2`, `_3`.
- **Steps (F):**
  4. Add a one-line "Title/caption" input to the DONE row (collapsed under a `+` to keep the row tight). Store on the clip, send as `caption` in the item.
  5. In the send modal, prefill the message with the caption.
  6. Output rows show the display name from `PATCH /api/output/<name>/meta` if present, else the filename; add a rename action.
- **Acceptance:** new outputs read like `sample_cut_12s_4.2MB_ab12cd34ef.mp4`; auto-send posts the caption as message content; renaming an output updates the drawer without a page reload.
- **Verify:** manual encode + Discord webhook test channel.

### F3 — Keep source uploads; allow re-edit
- **Lane:** B then F · **Complexity:** M · **Impact:** 4 · **Deps:** O4 · **Files:** `app.py`, `static/app.js`
- **Why:** today the source is deleted the moment a job succeeds ([app.js](static/app.js#L1189-L1192)). A bad cut or a second export means re-uploading a multi-GB recording.
- **Steps (B):**
  1. Stop the server-side pressure to delete; rely on `cleanupDays` (default 14) and make `uploads` cleanup respect `retainUploadsDays` (new default 2, `0` = keep until manual cleanup).
  2. Add `POST /api/job/<id>/reopen` that returns the original `items` so the client can re-create the clip. (The upload still exists.)
- **Steps (F):**
  3. Remove the auto-delete call in `onJobFinished`.
  4. Add **Edit again** to a finished job row: builds a clip from `items` (filename + segments) and puts it in the editor.
  5. Add a "Clear uploads" action in the drawer/settings for manual cleanup.
- **Acceptance:** after a successful job the upload still exists; **Edit again** loads the same segments and a second export works; uploads older than `retainUploadsDays` are removed at startup only.
- **Verify:** two consecutive exports from one upload.

### F4 — Output drawer at scale
- **Lane:** B then F · **Complexity:** M · **Impact:** 3 · **Deps:** — · **Files:** `app.py`, `app.js`, `styles.css`, `index.html`
- **Why:** a real machine already has 1,295 files here; the drawer renders them as one undifferentiated scroll wall with truncated names. No search, no grouping, no bulk download.
- **Steps (B):**
  1. Extend `GET /api/outputs` with `q`, `limit` (default 50, max 200), `offset`, `sort`; return `total`. Keep the bare-array response when `limit` is absent for one release.
- **Steps (F):**
  2. Search box (debounced), date-group headers (`Today`, `Yesterday`, `Nov 28`), "Load more" button.
  3. Select-all / bulk download (sequential `fetch` + `blob`, or a zip endpoint if you add one later — do not block this task on zip).
  4. Show a clip count in the drawer header.
- **Acceptance:** opening the drawer with 1,000+ files renders ≤ 50 rows instantly; search narrows to matching names; "Load more" appends.
- **Verify:** manual against the local `output/` folder (it already has enough files).

### F5 — Discord rate limits and upload progress
- **Lane:** B then F · **Complexity:** M · **Impact:** 3 · **Deps:** — · **Files:** `app.py`, `app.js`
- **Why:** batch send is sequential `fetch` with no backoff; a 429 aborts that file and the user sees a generic error. A 20 MB upload blocks the request up to 300 s with only a disabled button.
- **Steps (B):**
  1. Retry on 429/5xx with `Retry-After` (cap 3 attempts, jitter); surface the wait in the error message.
  2. Stream the upload through `requests` (already) — add a per-file progress callback is hard over one request; instead return per-file results from a small batch endpoint `POST /api/discord/batch` so the client can render progress per file.
- **Steps (F):**
  3. Send modal shows per-file state (`queued / uploading / sent / failed`) and a progress list.
- **Acceptance:** force a 429 in testing (route mock) → the client retries and eventually succeeds or shows the wait; batch send of 5 files shows 5 states.
- **Verify:** mocked 429 via `playwright-cli route` against `/api/discord`.

### F6 — Rendered preview of the cut (proxy)
- **Lane:** B + F · **Complexity:** H · **Impact:** 4 · **Deps:** C3a · **Files:** `app.py`, `app.js`
- **Why:** loop preview plays the source, not the joined result; users send clips they have only approximated. This is the difference between "a trimmer" and "an editor you trust".
- **Steps:**
  1. Backend `POST /api/preview-render` builds a 480p, 5 fps, CRF 32 proxy of the exact filtergraph (no audio) into a temp file keyed by a hash of segment tuples + opts that affect pixels; `GET /api/preview/<hash>.mp4` serves it; delete after 1 h.
  2. Frontend button **Preview cut** replaces the source video with the proxy when ready; a spinner with cancel.
  3. Reuse `build_video_graph`/`build_av_graph` — do not write a second filtergraph.
- **Acceptance:** for a 3-segment cut, the proxy duration equals the sum of kept durations ±1 frame and visually matches the output's first/last frames.
- **Verify:** side-by-side frame grabs with ffmpeg; duration check.
- **Risk:** this is the most complex task in Phase 3; if time-boxed out, keep the button hidden behind a feature flag.

---

## 6. Phase 4 — Settings and accessibility

### S1 — Simple/Advanced settings split with search
- **Lane:** F · **Complexity:** M · **Impact:** 4 · **Deps:** — · **Files:** `templates/index.html`, `static/app.js`, `static/styles.css`
- **Why:** 40+ controls, hover-only explanations, and expert labels are the main reason a first-time user bounces.
- **Steps:**
  1. Keep the existing `details.section` blocks (and every `name=` field — `fillSettingsForm`/`readSettingsForm` query by name, so moving markup is safe).
  2. Add a **Simple** panel at the top with the four decisions a first-time user actually makes: target size (`discordTier`), encode speed (`encodeSpeed`), cut precision (`frameAccurateCutMode` from C2c), and where it goes (`discordMode` + webhook/channel). **Move** the canonical inputs into Simple; do not create duplicate inputs — every `name=` must remain unique and is still read by `readSettingsForm`.
  3. Move every other section into a collapsible **Advanced** region, closed by default; persist open state in `localStorage`.
  4. Search input filters sections/fields by their label text and `name`; clear resets.
  5. Presets continue to fill the form; after applying a preset, Simple shows the resulting summary.
- **Acceptance:** a new user can set size + speed + cut + target without opening Advanced; all 40 fields still round-trip through Save; search finds "bitrate", "HDR", "webhook".
- **Verify:** save/reload matrix; check every `name=` in `readSettingsForm` still exists (`grep`).

### S2 — Frontend quick-win bugs
- **Lane:** F · **Complexity:** T · **Impact:** 2 · **Deps:** — · **Files:** `static/styles.css`, `templates/index.html`, `static/favicon.svg`
- **Steps:**
  1. `var(--surface-2)` → `var(--bg-2)` at [styles.css](static/styles.css#L453) and [styles.css](static/styles.css#L465) (the variable is never defined; preset chips and the Save-preset field currently get an invalid background).
  2. Add `:focus-visible` rules for `.btn`, `.custom-chip`, `.tl-seg`, `.out-thumb`, `.queue-item` (the last already has one) with `outline: 2px solid var(--accent); outline-offset: 2px`.
  3. Delete dead CSS: `.trim*` ([styles.css](static/styles.css#L153-L193)), `.processbar*` ([styles.css](static/styles.css#L316-L330)), `.clips` (119), `.special-banner` rules (646, 839).
  4. Add `static/favicon.svg` (play glyph on the dark square) and `<link rel="icon" type="image/svg+xml" href="/static/favicon.svg">` in `<head>` — fixes the 404 console error.
  5. Add `.toast` `role="status"` is already in HTML; verify `aria-live` still works after any toast markup change.
- **Acceptance:** no 404 in the console; no invalid CSS custom property; keyboard focus is visible on every interactive control.
- **Verify:** DevTools console + Tab-through; screenshot.

### S3 — Modal accessibility
- **Lane:** F · **Complexity:** L · **Impact:** 3 · **Deps:** — · **Files:** `templates/index.html`, `static/app.js`
- **Why:** all five modals are plain `div`s: no `role="dialog"`, no `aria-modal`, no accessible name, no focus trap, no focus restore.
- **Steps:**
  1. Add `role="dialog" aria-modal="true" aria-labelledby="<heading id>"` to `#settings-modal`, `#send-modal`, `#docs-modal`, `#job-modal`, `#shortcuts-modal`, `#save-preset-modal`, `#confirm-modal`; give each `<h3>` an id.
  2. Write `openModal(id)`/`closeModal(id)` to store `document.activeElement` on open, focus the first focusable element (or the dialog), trap Tab/Shift+Tab inside, and restore focus on close.
  3. Keep the existing Esc and backdrop-close behavior; ensure backdrop close also restores focus.
  4. Confirm `#confirm-ok` receives initial focus for confirm dialogs, and Cancel for the rest (destructive default is Cancel).
- **Acceptance:** Tab cycles inside the modal only; Esc returns focus to the invoking button; a screen reader announces the dialog title (manual VoiceOver/NVDA pass).
- **Verify:** keyboard-only run through every modal.

### S4 — One source of truth for settings docs
- **Lane:** D · **Complexity:** L · **Impact:** 2 · **Deps:** — · **Files:** `static/docs.md`, `settings-descriptions.md`, `README.md`, `templates/index.html`
- **Why:** the same settings are documented in four places (HTML `title`, `docs.md`, `settings-descriptions.md`, README), and they have already drifted: docs say output height is "never upscaled" (stretch does upscale), "never below 30 fps" (custom fps allows 1), and `Auto` resolution thresholds do not match `pick_resolution`.
- **Steps:**
  1. Keep `static/docs.md` as canonical; delete `settings-descriptions.md` after merging anything unique (tooltip one-liners) into docs.
  2. Fix the three factual drifts above; verify each statement against `app.py`.
  3. README links to `static/docs.md` for the settings reference; keep only the most-used 10-row table.
  4. Make the HTML `title` tooltips short and factual; do not duplicate long explanations.
- **Acceptance:** exactly one settings reference exists; grep for the deleted filename returns nothing; the drift statements now match code.
- **Verify:** `/api/verify` no; just read against the source.

### S5 — Per-clip controls: show what changed, allow reset
- **Lane:** F · **Complexity:** L · **Impact:** 2 · **Deps:** — · **Files:** `static/app.js`, `static/styles.css`
- **Why:** a stale global `vibrance: 0.5` (as found in the live config here) silently desaturates every clip with no indication.
- **Steps:**
  1. Mark the clip control label with a dot when its value differs from the global setting.
  2. Add a small "Reset" per changed control (or one "Reset to defaults" for the row).
  3. Show the global value in the tooltip.
- **Acceptance:** changing vibrance per-clip shows the dot; reset restores the global value and the preview.

---

## 7. Phase 5 — Editor upgrade

These are sequenced; do not start before Phase 3 lands (F1/C3a change the editor's data flow).

### E1 — Layout
- **Lane:** F · **Complexity:** H · **Impact:** 5
- **Steps:** full-width content (drop the 1100 px cap for the editor card), video in a fixed 16:9 stage with a max height, right rail for metadata/In-Out/actions, DONE pinned in a sticky action bar. Keep `#editor-slot` as the mount point.
- **Acceptance:** at 1280×720 the timeline is ≥ 90% of the viewport width, no horizontal scroll, and the DONE button is visible without scrolling.

### E2 — Zoom, waveform, snapping
- **Lane:** B + F · **Complexity:** H · **Impact:** 4
- **Steps:** add a `GET /api/waveform/<filename>` that renders a `showwavespic` PNG cached like the filmstrip; timeline zoom (2–40×) with a viewport offset; snapping to segment edges, playhead and keyframes (C2a); filmstrip re-rendered per zoom via the existing endpoint.

### E3 — Undo/redo
- **Lane:** F · **Complexity:** M · **Impact:** 3
- **Steps:** wrap segment mutations in an action stack (max 50) with `Ctrl+Z` / `Ctrl+Shift+Z`; no server change.

### E4 — Touch and keyboard parity
- **Lane:** F · **Complexity:** M · **Impact:** 3
- **Steps:** larger handles at coarse pointers, `pointer-event` drag threshold, keyboard move/resize for the active segment (`Alt+←/→` to move, `Alt+Shift+←/→` to resize), visible focus on segments.

---

## 8. Phase 6 — Distribution and growth

### D1 — Installer + auto-update
- **Lane:** D · **Complexity:** H · **Impact:** 4
- The current first-run experience is a console window. Ship an Inno Setup script (`installer/clipcreator.iss`) that installs to `%LOCALAPPDATA%`, creates a Start Menu shortcut, optionally bundles FFmpeg (D2), and launches the app.
- Replace the shipped Flask development server with `waitress` in the frozen build (`waitress.serve(app, host="127.0.0.1", port=PORT)`); keep `app.run` for source runs. This is one dependency and removes the "development server" warning from production.
- Auto-update: `GET /api/version` + a GitHub Releases check on startup (opt-out setting), download-and-replace on next launch. Do not build a background updater in v1.

### D2 — Bundle FFmpeg (license-compliant)
- **Lane:** D · **Complexity:** M · **Impact:** 5
- Vendor a GPL build under `ffmpeg/` in the release artifact, include `LICENSE`/`COPYING` and attribution; keep `ffmpegPath` configurable. This removes the single largest adoption blocker. Coordinate with O1 so the setup card is not shown when the bundled build exists.

### D3 — Positioning/rename pass
- **Lane:** D · **Complexity:** L · **Impact:** 4
- README/name/store text: "Clip Creator" says nothing. Test one line: *"Make any gameplay clip fit Discord — trim it, compress it, post it. Local, free, no account."* Remove "Smart Pipeline Edition" phrasing everywhere (keep the technical detail in docs).

### D4 — Watch folder / tray / hotkey
- **Lane:** B + F · **Complexity:** H · **Impact:** 5
- Backend watcher thread polling a configured folder (default: the ShadowPlay/OBS folder), ffprobe on the newest stable file, auto-create a job with a chosen preset; toast when done. Tray icon + global hotkey via a small native helper (or run hidden with a tray). This turns a tool you open into a tool that is always running — the single best retention feature.

### D5 — Auto-split / auto-trim to fit
- **Lane:** B + F · **Complexity:** H · **Impact:** 5
- The differentiator: when a clip cannot fit the cap at the quality floor, don't just error. Offer (a) drop the quietest/lowest-motion stretch, or (b) split into N messages with scene-boundary cuts. Requires C2a (keyframes), C3a (predict), F1 (size estimate). Start with a research spike: `astats`/`signalstats` per second → choose the window to drop; validate against the `VIDEO_FLOOR_KBPS` error path.

---

## 9. Findings ledger (every review observation → where it is handled)

**Verified defects**
| # | Finding | Task |
|---|---|---|
| 1 | Stream-copy cut includes up to ~1 GOP of extra footage, silently (measured 2.0 s request → 3.09 s output) | C2a, C2b, C2c |
| 2 | Passthrough output inherits source mtime → wrong sort and premature cleanup | C1 |
| 3 | Frontend `predictMode` says "Auto codec" when the backend full-encodes | C3a, C3b |
| 4 | `var(--surface-2)` undefined → broken backgrounds on preset chips / save-preset field | S2 |
| 5 | No `:focus-visible` on buttons → invisible keyboard focus | S2 |
| 6 | `favicon.ico` 404 on every load | S2 |
| 7 | 1,295-file Output drawer with no search/paging | F4 |
| 8 | Unreadable output filenames | F2 |

**Code-confirmed issues**
| # | Finding | Task |
|---|---|---|
| 9 | Defaults (`codec=av1`, `auto` resolves to best codec) force a re-encode for nearly every source, contradicting the "copies when it can" claim | C6 + README; C2b vocabulary |
| 10 | `startup()` at import; synchronous 9-encoder probe before serving | O2 |
| 11 | Restored jobs invisible to the UI (no `/api/jobs`) | O4 |
| 12 | Source upload deleted on success; no re-edit | F3 |
| 13 | Config/preset/state writes are non-atomic | C4 |
| 14 | One invalid value resets the entire config for that job | B-CFG1 |
| 15 | `get_bins()` re-reads config from disk on every call | C3a (`build_job_opts` refactor) |
| 16 | Filmstrip decodes the whole file, blocking a request thread | B-PERF1 |
| 17 | No single-flight lock for thumbnail/filmstrip generation | B-PERF1 |
| 18 | Upload spools the body to disk and then copies it (2× write) | B-PERF2 |
| 19 | No CSRF/Origin checks; `/api/upload` is a cross-origin simple request; `/api/discord` accepts `text/plain` via `force=True` | B-SEC1 |
| 20 | Discord 429/Retry-After unhandled; no upload progress | F5 |
| 21 | Browser token capture: ToS risk, plaintext token, unverified | C5 |
| 22 | Plaintext token/webhook in `config.json` | Deferred (DPAPI, Phase 5 — §10) |
| 23 | Dev server (Werkzeug) shipped in the exe | D1 (wrap with `waitress`) |
| 24 | 40+ settings, hover-only explanations | S1, S4 |
| 25 | Modals lack dialog semantics/focus management | S3 |
| 26 | Docs are duplicated 4× and have drifted (upscale, fps floor, Auto thresholds) | S4 |
| 27 | `pytest` not installed by default; no CI | P0-1, P0-2 |
| 28 | `hardware_always` accepted but unselectable in the UI | C6 |
| 29 | Per-clip defaults silently inherit stale global values (vibrance 0.5) | S5 |
| 30 | Dead CSS ~150 lines + `.special-banner` for a non-existent element | S2 |
| 31 | Empty state says nothing about the product | O3 |
| 32 | Stream-copy/passthrough mode badge uses internal vocabulary | C2b |

The four backend-robustness tasks (B-CFG1, B-PERF1, B-PERF2, B-SEC1) were surfaced by the verification pass; their full specs are in §3A.

**UX/UI observations handled by phases**
| Observation | Task |
|---|---|
| Editor is a form in a 1100 px column; dead right column; floating helper text | E1 |
| No size estimate before DONE | F1 |
| No rendered preview of the joined cut | F6 |
| No zoom/waveform/snapping | E2 |
| No undo/redo | E3 |
| Timeline hostile to touch | E4 |
| Mixed icon/text top bar; ambiguous help icon | S2 (follow-up: label or tooltip audit) |
| Output drawer lacks bulk download | F4 |
| DONE row mixes preset, mode and action with no hierarchy | E1 |

**Strategy/positioning items** are not code tasks: see §10 (deferred) and D3/D4/D5.

---

## 10. Deferred, rejected, and explicitly not doing

| Item | Decision | Reason |
|---|---|---|
| Hosted SaaS version | **Deferred** | 20 MB × many users of egress + GPU cost; you would compete with Discord's own compression. Revisit only with a B2B/community angle. |
| Discord bot product | **Deferred** | Interesting business, but it inherits the token/ToS problem and needs infra + moderation. Only after C5. |
| User-token automation in any form | **Rejected** | ToS violation, account risk, security liability. Token *paste* stays. |
| Database / SQLite for jobs | **Rejected** | A single-user local app with a JSON sidecar is proportionate. Revisit if multi-window support is added. |
| Rewriting the frontend in React/Vue | **Rejected for now** | The vanilla IIFE is readable and dependency-free; the risk is duplication, not the framework. Revisit if E1–E3 grow the file past ~4k lines. |
| Electron/Tauri shell | **Deferred** | The browser+localhost model works and keeps the exe small. Revisit only if a native folder picker becomes necessary (O1 works around it). |
| Encrypted credential store | **Deferred (Phase 5)** | Better than plaintext, but Windows DPAPI adds a pywin32/dependency decision. Interim: document the risk, keep the file out of synced folders. *(If done: `win32crypt.CryptProtectData` behind a settings-level abstraction.)* |
| Removing MKV/WebM support | **Rejected** | Cheap to keep, real users use it. |
| Multiple simultaneous editor clips | **Rejected** | The one-at-a-time queue is a deliberate, good design (DONE → next). Keep it. |
| Auto-posting without review | **Rejected** | Destructive default. Keep per-clip choice. |
| Removing the size-target retry ladder | **Rejected** | Core competency. |

---

## 11. Release plan and success metrics

**Release train**

| Release | Contents | Gate |
|---|---|---|
| `v5.0.1` | P0-1..3, C1, C4, S2 | tests + CI green; mtime and CSS fixed |
| `v5.1` | C2a/b/c, C3a/b, C6, C5 | no silent cut mismatch; badge matches backend; token code gone |
| `v5.2` | O1..O4, S1, S3 | first run works without a README; jobs survive restart |
| `v6.0` | F1..F5, S4, S5 | size estimate + names + retained sources + drawer at scale |
| `v6.1` | E1..E4 | new editor layout |
| `v7.0` | D1..D5 | installer, bundled FFmpeg, watch folder, auto-fit |

**Product metrics to instrument (local-only, respect privacy — no telemetry without explicit opt-in):**
- Time from launch to first completed export (target < 3 min on a preconfigured machine, < 6 min first run).
- Percentage of exports where `keyframe_offset_s > 0.05` and the user did not click **Make exact** (should start high, then fall as defaults change).
- Jobs that hit the size-retry path more than twice (pipeline health).
- First-run failures attributable to missing FFmpeg (target: 0 in the bundled build).

**Definition of "exceptional" (the bar this plan is aiming at):**
1. A new user drops a file, gets a clip under the cap and posted to Discord, without opening Settings or reading docs.
2. No cut ever surprises the user: what the timeline shows kept is what the output contains.
3. Nothing is silent: mode, size, precision, and failures are stated in the UI, not only in the log.
4. The tool is running when the user is not looking (watch folder/tray), not only when opened.

---

## 12. Appendix — agent brief template and code sketches

### 12.1 Agent brief template

```
TASK: <ID> — <title>
LANE: <B | F | D | Q>            (you may only edit files owned by this lane)
DEPENDS ON: <IDs, must be merged before you start>
FILES: <explicit list>
WHY: <one paragraph from this plan>
STEPS: <copy the numbered steps>
ACCEPTANCE: <copy the acceptance criteria verbatim>
VERIFY: <copy the commands>
CONSTRAINTS: do not touch the preserve list (§0.7); do not change DEFAULT_CONFIG without a migration note; add/extend tests; no new dependencies unless approved.
DELIVER: one branch `task/<ID>-<slug>`, one PR with a "Before/After" section, the verification output pasted, and a one-line summary for IMPLEMENTATION_STATUS.md.
```

### 12.2 C1 — mtime fix (illustrative)

```python
# app.py, in the copy-based path after candidate.replace(output_path)
shutil.copy2(input_path, candidate)          # existing
# NEW: the output is new, even though its bytes are old
os.utime(candidate, None)                    # before replace, or on output_path after
```
Test: assert `output.stat().st_mtime >= before_ts`.

### 12.3 C4 — atomic write (illustrative)

```python
def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
```

### 12.4 C2a — keyframes without decoding (illustrative)

```python
def probe_keyframes(path: Path) -> list[float]:
    _, ffprobe = get_bins()
    r = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_packets",
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return []
    out = []
    for line in r.stdout.splitlines():
        parts = line.split(",")
        if len(parts) < 2:
            continue
        t, flags = parts[0].strip(), parts[-1].strip()
        if "K" in flags:
            try:
                out.append(float(t))
            except ValueError:
                pass
    return out
```

### 12.5 C3a — predict route shape (illustrative)

```python
@app.post("/api/predict")
def api_predict():
    data = request.get_json(silent=True) or {}
    items = data.get("items") or []
    cfg = coerce_config_values(load_config())[0] or DEFAULT_CONFIG.copy()
    base = build_job_opts(cfg, data.get("opts"))
    out = []
    for it in items:
        p = safe_inside(UPLOAD_DIR, str(it.get("filename", "")))
        if not p or not p.exists():
            return jsonify({"error": "upload not found"}), 404
        info = probe_video(p)
        merged = {**base, **(it.get("opts") or {})}
        segs = normalize_segments(it)
        mode, reason, extra = decide_mode(p, info, merged, segs)
        target = float(merged.get("targetSizeMb") or 0)
        pred = extra.get("predicted_mb")
        out.append({
            "filename": it["filename"], "mode": mode, "reason": reason,
            "predicted_mb": pred, "target_mb": target,
            "fits": (pred <= target) if (pred is not None and target > 0) else None,
            "keyframe_offset_s": extra.get("keyframe_offset_s", 0.0),
        })
    return jsonify({"items": out})
```

### 12.6 Definition of done (all tasks)

- [ ] Branch `task/<ID>-<slug>`; PR title `[<ID>] <summary>`.
- [ ] Acceptance criteria from this document satisfied and demonstrated.
- [ ] Verification command output pasted in the PR.
- [ ] Tests added/updated (backend: unit; frontend: manual checklist + screenshots).
- [ ] Preserve list untouched; no drive-by reformatting.
- [ ] `README`/`docs.md` updated if user-visible behavior changed.
- [ ] `IMPLEMENTATION_STATUS.md` line proposed in the PR description (the orchestrator applies it).
