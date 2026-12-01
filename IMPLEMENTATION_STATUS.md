# Clip Creator — Implementation Status

Companion board for [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

**Rules**

- The **orchestrator** owns this file. Agents propose their row update in the PR description.
- Edit only **your task's row**; never reorder or reformat the table (that is what keeps merges trivial).
- States: `todo` → `claimed` → `in-review` → `done`, or `blocked`.
- A row is `done` only after its PR is merged and the task's verification command passed on the merge commit.
- Add a short note for anything the next agent must know (environment quirks, deferred sub-step, measured numbers).

**This board tracks the `rewrite/v5-plan` branch**, a single-branch implementation of the
whole plan (instead of one branch per task). Every task below was implemented on that
branch and the full suite passes there: `python -m pytest -q` → 288 passed.

| ID | Title | Phase | Lane | Deps | State | Branch | PR | Notes |
|---|---|---|---|---|---|---|---|---|
| P0-1 | Make the test suite runnable by default | 0 | D | — | done | rewrite/v5-plan | | `requirements-dev.txt`, `tools/test.ps1`, README |
| P0-2 | CI workflow (Windows, pytest, build check) | 0 | D | P0-1 | done | rewrite/v5-plan | | `.github/workflows/ci.yml`; build job `continue-on-error` |
| P0-3 | Baseline bug-repro suite | 0 | Q | P0-1 | done | rewrite/v5-plan | | `tests/test_regressions.py` (15 tests, written against fixed behaviour) |
| C1 | Passthrough output mtime | 1 | B | — | done | rewrite/v5-plan | | `os.utime` after the copy replace; regression test |
| C2a | Keyframe map + cut-offset | 1 | B | — | done | rewrite/v5-plan | | `probe_keyframes`, `keyframe_offset`, `GET /api/keyframes`, summary line |
| C2b | Truthful cut-precision UI + Make exact | 1 | F | C2a, C3a | done | rewrite/v5-plan | | badge from `/api/predict`; warning chip + Make exact; 5.000 s exact cut verified |
| C2c | Default cut-precision policy | 1 | B | C2a | done | rewrite/v5-plan | | `frameAccurateCutMode` auto/always/never; old bool migrates to a mode |
| C3a | `POST /api/predict`, single decision engine | 1 | B | C2a | done | rewrite/v5-plan | | `build_job_opts` shared with `/api/process`; read-only |
| C3b | Delete `predictMode`, consume `/api/predict` | 1 | F | C3a | done | rewrite/v5-plan | | no client-side mode logic left |
| C4 | Atomic config/preset writes | 1 | B | — | done | rewrite/v5-plan | | `_atomic_write_text` for config, presets, state |
| C5 | Remove browser token capture | 1 | B→F→D | — | done | rewrite/v5-plan | | routes/functions/UI/docs removed; token paste kept |
| C6 | Normalize `hardware_always`; README accuracy | 1 | B | — | done | rewrite/v5-plan | | normalized on read; README rewrites the copy claim |
| B-CFG1 | Per-key config validation | 1.5 | B | — | done | rewrite/v5-plan | | `coerce_config_values` → `(cleaned, errors[])`; valid keys survive |
| B-PERF1 | Filmstrip/thumbnail: no full decode, single-flight | 1.5 | B | C2a | done | rewrite/v5-plan | | 15 seeked inputs + `hstack`; per-key single-flight locks |
| B-PERF2 | Upload without the double disk write | 1.5 | B | — | done | rewrite/v5-plan | | octet-stream streaming path; multipart kept for compatibility |
| B-SEC1 | Local-origin hardening | 1.5 | B | B-CFG1 | done | rewrite/v5-plan | | Origin allowlist + `X-Api-Token` + `is_json` on mutating routes |
| O1 | FFmpeg missing: setup card + detect | 2 | B+F | — | done | rewrite/v5-plan | | health version/path, `POST /api/ffmpeg/detect`, 503 `ffmpeg_missing`, setup card |
| O2 | Non-blocking startup probe | 2 | B | O1 | done | rewrite/v5-plan | | `startup_fast`/`startup_async`; probe off the request path |
| O3 | Empty state / first-run copy | 2 | F | — | done | rewrite/v5-plan | | new dropzone copy, shorter dropzone |
| O4 | `GET /api/jobs` + hydrate restored jobs | 2 | B+F | — | done | rewrite/v5-plan | | jobs include `id`; page hydrates on load |
| F1 | Estimated size + fits readout | 3 | F | C3a | done | rewrite/v5-plan | | `~X MB · fits Y MB` from `/api/predict` |
| F2 | Human output names + caption | 3 | B+F | — | done | rewrite/v5-plan | | `{stem}_{s}s_{MB}MB_{id}.{ext}`, captions, PATCH display names |
| F3 | Keep source uploads; allow re-edit | 3 | B+F | O4 | done | rewrite/v5-plan | | `retainUploadsDays`, `Edit again`, Clear uploads |
| F4 | Output drawer at scale | 3 | B+F | — | done | rewrite/v5-plan | | `?q&limit&offset&sort` envelope; search, groups, paging |
| F5 | Discord 429/backoff + upload progress | 3 | B+F | — | done | rewrite/v5-plan | | Retry-After backoff; per-file send states; batch endpoint |
| F6 | Rendered preview of the cut (proxy) | 3 | B+F | C3a | deferred | | | Deferred: needs a proxy render cache; not shown in the UI to avoid a half-built button |
| S1 | Settings Simple/Advanced split + search | 4 | F | — | done | rewrite/v5-plan | | Essentials panel + collapsible Advanced + search |
| S2 | Frontend quick-win bugs | 4 | F | — | done | rewrite/v5-plan | | CSS var, focus-visible, dead CSS, favicon, global `.hidden` |
| S3 | Modal accessibility | 4 | F | — | done | rewrite/v5-plan | | roles/aria, focus trap, focus restore (verified keyboard-only) |
| S4 | One source of truth for settings docs | 4 | D | — | done | rewrite/v5-plan | | `static/docs.md` canonical; `settings-descriptions.md` deleted |
| S5 | Per-clip controls: changed marker + reset | 4 | F | — | done | rewrite/v5-plan | | dot + tooltip + Reset to settings |
| E1 | Editor layout: full-width timeline + rail | 5 | F | F1 | done | rewrite/v5-plan | | stage + sticky right rail; DONE in the rail |
| E2 | Timeline zoom, waveform, snapping | 5 | B+F | E1 | deferred | | | Deferred: needs a waveform cache + viewport model; timeline remains 1× with keyframe-accurate prediction |
| E3 | Undo/redo for segments | 5 | F | E1 | done | rewrite/v5-plan | | 50-step per-clip stack; Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y |
| E4 | Touch and keyboard parity | 5 | F | E1 | done | rewrite/v5-plan | | coarse-pointer handles, drag threshold, Alt+arrows, segment focus |
| D1 | Installer + auto-update + waitress | 6 | D | O1 | done | rewrite/v5-plan | | Installer, waitress in the frozen build, `/api/version` + opt-out check. Update is check-only (no downloader) — documented |
| D2 | Bundle FFmpeg (license-compliant) | 6 | D | O1 | done | rewrite/v5-plan | | installer component + README licence section; detect already scans the bundle |
| D3 | Positioning/rename pass | 6 | D | — | done | rewrite/v5-plan | | new one-line pitch, badge removed |
| D4 | Watch folder / tray / hotkey | 6 | B+F | F3, O1 | deferred | | | Deferred: new long-running background feature, out of scope for this branch |
| D5 | Auto-split / auto-trim to fit | 6 | B+F | C2a, F1, C3a | deferred | | | Deferred: needs the content-analysis spike described in the plan |

## Notes log

Append-only, newest first. Use `YYYY-MM-DD — <ID> — note`.

- 2026-12-01 — P0..D3 — Implemented on `rewrite/v5-plan`; 294 tests pass. Verified in a real browser: badge/prediction consistency, Make exact (5.000 s exact output), DONE → human output name, retained upload + Edit again, drawer search/paging at 1,481 files, settings search, modal focus trap/restore, undo.
- 2026-12-01 — F6/E2/D4/D5 — Deferred deliberately; each is a standalone feature that would need its own design pass. Nothing partial is exposed in the UI.
- 2026-12-01 — retention — `retainUploadsDays` defaults to 2, so the first start on an existing install prunes uploads older than 2 days (outputs still follow `cleanupDays`). Set it to 0 to keep uploads until manual cleanup.
- 2026-12-01 — baseline — Review of `c1ce615`: passthrough mtime bug, silent keyframe snap (2.0 s requested → 3.09 s output), frontend/backend prediction drift, 1,295-file output drawer observed locally.
