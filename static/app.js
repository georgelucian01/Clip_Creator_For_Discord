// Clip Creator — front-end
(() => {
  const $  = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  const API_TOKEN = document.querySelector('meta[name="api-token"]')?.content || "";
  const APP_VERSION = document.querySelector('meta[name="app-version"]')?.content || "";
  const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

  // Every mutating API call carries the per-process token injected into the
  // page. A cross-origin page cannot read it, so it cannot drive the API.
  function apiFetch(url, opts = {}) {
    const method = (opts.method || "GET").toUpperCase();
    const o = { ...opts, headers: { ...(opts.headers || {}) } };
    if (API_TOKEN && MUTATING.has(method)) o.headers["X-Api-Token"] = API_TOKEN;
    return fetch(url, o);
  }

  const DISCORD_TIERS = { free: 20, basic: 50, nitro: 500 };
  const CODEC_LABELS_UI = { auto: "Auto codec", h264: "H.264", hevc: "HEVC", av1: "AV1" };
  const HW_LABELS_UI = {
    auto: "Auto-detect", cpu: "CPU", amd: "AMD", nvidia: "NVENC", intel: "QSV",
  };
  const CUT_LABELS = {
    PASSTHROUGH: ["Passthrough · no re-encode", "pass"],
    STREAM_COPY_CUT: ["Fast cut · keyframe-aligned", "copy"],
    FULL_ENCODE: ["Re-encode · exact cut", "full"],
  };
  const PAGE_SIZE = 50;

  // ---------- inline SVG icons (single set, stroke 2) ----------
  const IC_X_SMALL = '<svg class="ic" viewBox="0 0 24 24" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  const IC_CHECK = '<svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>';
  const IC_PLAY_FILL = '<svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>';
  const IC_PAUSE = '<svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M7 5h4v14H7zM13 5h4v14h-4z"/></svg>';
  const IC_STOP = '<svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>';
  const IC_SUN = '<svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
  const IC_MOON = '<svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
  const IC_CHEV_L = '<svg class="ic" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>';
  const IC_CHEV_R = '<svg class="ic" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';

  // job rows are rebuilt only when their visible state changes (see jobRowSig)
  const jobRowCache = new Map();

  const state = {
    // clip: {id, file, filename, info, segments:[{id,start,end}], activeSegId,
    //        vibrance, stretch, fpsOverride, volumeOverride, doneMode, caption,
    //        frameAccurate, prediction, _ctl}
    pending: [],        // uploaded clips waiting to be edited
    editing: null,      // the one clip currently in the editor slot
    jobs: [],           // tracked background jobs (processing panel)
    jobPoll: null,
    config: null,
    caps: null,
    health: null,
    outputSort: localStorage.getItem("clipOutputSort") || "newest",
    outputQuery: "",
    outputs: { items: [], total: 0, offset: 0, loading: false },
    queueExpanded: localStorage.getItem("clipQueueExpanded") === "1",
    processingExpanded: false,
    confirmResolve: null,
    sendFiles: [],
  };

  // ---------- toast ----------
  const toastEl = $("#toast");
  let toastTimer;
  function toast(msg, kind = "info") {
    toastEl.textContent = msg;
    toastEl.className = `toast show ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toastEl.className = "toast"), 3800);
  }

  // ---------- browser notifications ----------
  function ensureNotifyPermission() {
    if (!("Notification" in window)) return;
    if (Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
  }
  function notify(title, body) {
    try {
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification(title, { body });
      }
    } catch { /* ignore */ }
  }

  // ---------- clipboard ----------
  async function copyText(text) {
    if (!text) return false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch { /* fall through */ }
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch {
      return false;
    }
  }

  // ---------- helpers ----------
  const fmtTime = (s, decimals = 2) => {
    const factor = 10 ** decimals;
    const t = Math.round(Math.max(0, Number(s) || 0) * factor) / factor;
    const m = Math.floor(t / 60);
    const sec = (t - m * 60).toFixed(decimals).padStart(3 + decimals, "0");
    return `${m}:${sec}`;
  };
  const fmtDuration = (sec) => {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    if (sec < 60) return `${sec}s`;
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return s ? `${m}m ${s}s` : `${m}m`;
  };
  const fmtSize = (b) => {
    if (!b) return "0 B";
    const u = ["B", "KB", "MB", "GB"];
    let i = 0;
    while (b >= 1000 && i < u.length - 1) { b /= 1000; i++; }
    return `${b.toFixed(b < 10 && i ? 2 : 1)} ${u[i]}`;
  };
  const fmtMb = (mb) => (mb >= 10 ? mb.toFixed(1) : mb.toFixed(2));
  const uid = () => Math.random().toString(36).slice(2, 9);

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[c]);
  }

  // ---------- theme ----------
  function applyTheme(theme) {
    const light = theme === "light";
    document.body.classList.toggle("light", light);
    $("#btn-theme").innerHTML = light ? IC_MOON : IC_SUN;
    $("#btn-theme").title = light ? "Switch to dark mode" : "Switch to light mode";
  }
  $("#btn-theme").onclick = () => {
    const next = document.body.classList.contains("light") ? "dark" : "light";
    localStorage.setItem("clipTheme", next);
    applyTheme(next);
  };
  (() => {
    const saved = localStorage.getItem("clipTheme");
    if (saved) applyTheme(saved);
    else if (window.matchMedia("(prefers-color-scheme: light)").matches) applyTheme("light");
    else applyTheme("dark");
  })();

  // ---------- modals (S3: dialog semantics + focus trap + restore) ----------
  const modalReturnFocus = new Map();
  const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

  function openModal(id) {
    const el = document.getElementById(id);
    if (!el || el.classList.contains("show")) return;
    modalReturnFocus.set(id, document.activeElement);
    el.classList.add("show");
    el.setAttribute("aria-hidden", "false");
    const preferred = id === "confirm-modal"
      ? el.querySelector("#confirm-ok")
      : el.querySelector(".modal-body " + FOCUSABLE);
    (preferred || el.querySelector(FOCUSABLE) || el).focus({ preventScroll: true });
  }
  function closeModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("show");
    el.setAttribute("aria-hidden", "true");
    const back = modalReturnFocus.get(id);
    modalReturnFocus.delete(id);
    if (back && back.isConnected) {
      try { back.focus({ preventScroll: true }); } catch { /* ignore */ }
    }
  }
  function visibleModal() {
    const modals = $$(".modal.show");
    return modals.length ? modals[modals.length - 1] : null;
  }

  document.addEventListener("click", (e) => {
    const c = e.target.closest("[data-close]");
    if (!c) return;
    if (c.dataset.close === "confirm-modal" && state.confirmResolve) {
      state.confirmResolve(false);
      state.confirmResolve = null;
    }
    closeModal(c.dataset.close);
  });
  document.querySelectorAll(".modal").forEach((m) => {
    m.addEventListener("click", (e) => {
      if (e.target !== m) return;
      if (m.id === "confirm-modal" && state.confirmResolve) {
        state.confirmResolve(false);
        state.confirmResolve = null;
      }
      closeModal(m.id);
    });
  });

  function confirmAction(message, title = "Confirm") {
    return new Promise((resolve) => {
      state.confirmResolve = resolve;
      $("#confirm-title").textContent = title;
      $("#confirm-msg").textContent = message;
      openModal("confirm-modal");
    });
  }
  $("#confirm-ok").onclick = () => {
    closeModal("confirm-modal");
    if (state.confirmResolve) state.confirmResolve(true);
    state.confirmResolve = null;
  };

  $("#btn-shortcuts").onclick = () => openModal("shortcuts-modal");
  $("#btn-add-more").onclick = () => $("#file-input").click();

  $("#btn-queue-expand").onclick = () => {
    state.queueExpanded = !state.queueExpanded;
    localStorage.setItem("clipQueueExpanded", state.queueExpanded ? "1" : "0");
    $("#queue-bar").classList.toggle("expanded", state.queueExpanded);
  };
  if (state.queueExpanded) $("#queue-bar").classList.add("expanded");

  $("#btn-processing-toggle").onclick = () => {
    state.processingExpanded = !state.processingExpanded;
    updateChrome();
  };

  // ---------- chrome / layout ----------
  function hasClipsInFlight() {
    return state.pending.length > 0 || !!state.editing;
  }

  function updateChrome() {
    const hasClips = hasClipsInFlight();
    const editing = !!state.editing;
    document.body.classList.toggle("has-clips", hasClips);
    document.body.classList.toggle("is-editing", editing);

    const compact = $("#upload-compact");
    compact.classList.toggle("hidden", !hasClips);
    if (hasClips) {
      const n = state.pending.length + (state.editing ? 1 : 0);
      $("#upload-compact-hint").textContent =
        editing ? `Editing 1 clip${state.pending.length ? `, ${state.pending.length} queued` : ""}` : "";
    }

    const proc = $("#processing");
    const showCompact = editing && state.jobs.length > 0 && !state.processingExpanded;
    proc.classList.toggle("compact", showCompact);
    proc.classList.toggle("expanded-full", state.processingExpanded);
    $("#btn-processing-toggle").classList.toggle("hidden", !editing || !state.jobs.length);
    renderProcessingCompact();
  }

  function playDoneSound() {
    if (localStorage.getItem("clipSoundOff") === "1") return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      o.connect(g);
      g.connect(ctx.destination);
      o.frequency.value = 880;
      g.gain.setValueAtTime(0.07, ctx.currentTime);
      g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.18);
      o.start();
      o.stop(ctx.currentTime + 0.18);
    } catch { /* ignore */ }
  }

  // ---------- health / FFmpeg setup (O1) ----------
  function renderHealth() {
    const ok = !!state.health?.ffmpeg;
    const chip = $("#health-chip");
    chip.classList.toggle("ok", ok);
    chip.classList.toggle("err", !ok);
    $("#health-label").textContent = ok
      ? "Ready"
      : (state.health ? "FFmpeg missing" : "Server unreachable");
    chip.title = ok
      ? (state.health.ffmpeg_version || "FFmpeg is available")
      : "FFmpeg is required — click for the setup steps";
    document.body.classList.toggle("ffmpeg-missing", !ok);
    $("#dropzone-default").classList.toggle("hidden", !ok);
    $("#setup-card").classList.toggle("hidden", ok);
  }

  async function loadHealth(force = false) {
    try {
      state.health = await fetch(`/api/health${force ? "?force=1" : ""}`).then((r) => r.json());
    } catch {
      state.health = { ffmpeg: false };
    }
    renderHealth();
  }

  $("#health-chip").onclick = () => {
    if (state.health && !state.health.ffmpeg) {
      $("#dropzone").scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    openModal("settings-modal");
  };
  $("#btn-setup-settings").onclick = (e) => { e.stopPropagation(); openModal("settings-modal"); };

  async function detectFfmpeg(targetEl, applyBest = false) {
    if (targetEl) targetEl.innerHTML = '<span class="muted small">Scanning…</span>';
    let data;
    try {
      data = await apiFetch("/api/ffmpeg/detect", { method: "POST" }).then((r) => r.json());
    } catch (e) {
      if (targetEl) targetEl.innerHTML = '<span class="err small">Could not reach the server.</span>';
      return [];
    }
    const candidates = (data.candidates || []).filter((c) => c.valid);
    if (targetEl) {
      targetEl.innerHTML = candidates.length
        ? candidates.map((c, i) => `
            <div class="setup-candidate">
              <div class="setup-candidate-path" title="${escapeHtml(c.path)}">${escapeHtml(c.path)}</div>
              <button type="button" class="btn ghost small" data-apply="${i}">Use this</button>
            </div>`).join("")
        : '<span class="muted small">No FFmpeg found. Install it, or set the path manually in Settings.</span>';
      targetEl.querySelectorAll("[data-apply]").forEach((b) => {
        b.onclick = () => applyFfmpegPath(candidates[Number(b.dataset.apply)].path);
      });
    }
    if (applyBest && candidates.length) await applyFfmpegPath(candidates[0].path);
    return candidates;
  }

  async function applyFfmpegPath(path) {
    try {
      const r = await apiFetch("/api/config", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ffmpegPath: path }),
      }).then((x) => x.json());
      if (r.error) throw new Error(r.error);
      toast("FFmpeg path saved", "ok");
      await loadHealth(true);
      const field = $("#settings-modal [name=ffmpegPath]");
      if (field) field.value = path;
    } catch (e) {
      toast(`Could not save FFmpeg path: ${e.message}`, "err");
    }
  }

  $("#btn-detect-ffmpeg").onclick = (e) => {
    e.stopPropagation();
    detectFfmpeg($("#setup-candidates"));
  };
  $("#btn-detect-inline").onclick = async (e) => {
    e.preventDefault();
    const before = $("#settings-modal [name=ffmpegPath]").value;
    const cands = await detectFfmpeg(null, true);
    if (!cands.length) toast("No FFmpeg found - set the path manually", "info");
    else if ($("#settings-modal [name=ffmpegPath]").value === before) {
      $("#settings-modal [name=ffmpegPath]").value = cands[0].path;
    }
  };

  // ---------- drop zone ----------
  const dz = $("#dropzone");
  const fi = $("#file-input");
  function openFilePicker() {
    if (document.body.classList.contains("ffmpeg-missing")) {
      $("#dropzone").scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    fi.click();
  }
  dz.addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    openFilePicker();
  });
  dz.addEventListener("keydown", (e) => {
    if (e.target !== dz) return;
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openFilePicker(); }
  });
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault(); dz.classList.remove("drag");
    if (document.body.classList.contains("ffmpeg-missing")) return;
    handleFiles(Array.from(e.dataTransfer.files));
  });
  $("#btn-browse").onclick = (e) => { e.stopPropagation(); openFilePicker(); };
  $("#btn-how-it-works").onclick = (e) => { e.stopPropagation(); openDocs(); };
  fi.addEventListener("change", (e) => {
    const picked = Array.from(e.target.files);
    fi.value = "";
    handleFiles(picked);
  });

  async function handleFiles(files) {
    if (state.health && !state.health.ffmpeg) {
      toast("FFmpeg is required before videos can be processed", "err");
      return;
    }
    for (const f of files) {
      if (!f.type.startsWith("video/") && !/\.(mp4|mkv|mov|webm|avi|flv)$/i.test(f.name)) {
        toast(`Skipping non-video: ${f.name}`, "err"); continue;
      }
      const clip = newClip(f.name);
      clip.file = f;
      clip.busyUploading = true;
      clip.uploadProgress = 0;
      state.pending.push(clip);
      renderQueue();
      try {
        const r = await uploadFile(f, (p) => { clip.uploadProgress = p; renderQueueProgress(clip); });
        clip.filename = r.filename;
        clip.info = r.info;
        const full = { id: uid(), start: 0, end: r.info.duration };
        clip.segments = [full];
        clip.activeSegId = full.id;
        clip.busyUploading = false;
        loadNextIntoEditor();
      } catch (err) {
        if (err.message === "ffmpeg_missing") await loadHealth(true);
        toast(`Upload failed: ${f.name} — ${err.message}`, "err");
        state.pending = state.pending.filter((c) => c.id !== clip.id);
        renderQueue();
      }
    }
  }

  function newClip(name) {
    return {
      id: uid(), file: { name }, filename: null, info: null,
      segments: [], activeSegId: null,
      vibrance: state.config?.vibrance ?? 1.0,
      stretch: "default",
      exportPreset: "",
      fpsOverride: "default",
      volumeOverride: "default",
      doneMode: state.config?.doneAction || "process",
      caption: "",
      frameAccurate: false,
      prediction: null, predictionState: "idle", _predSeq: 0,
      busyUploading: false, uploadProgress: 0,
    };
  }

  function uploadFile(file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/upload");
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.setRequestHeader("X-Filename", file.name);
      if (API_TOKEN) xhr.setRequestHeader("X-Api-Token", API_TOKEN);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
      xhr.onload = () => {
        try {
          const j = JSON.parse(xhr.responseText);
          if (xhr.status >= 200 && xhr.status < 300) resolve(j);
          else reject(new Error(j.error === "ffmpeg_missing"
            ? "ffmpeg_missing"
            : (j.detail || j.error || `HTTP ${xhr.status}`)));
        } catch { reject(new Error(`HTTP ${xhr.status}`)); }
      };
      xhr.onerror = () => reject(new Error("network"));
      xhr.send(file);
    });
  }

  // ---------- pending strip + editor slot ----------
  const editorSlot = $("#editor-slot");

  function loadNextIntoEditor() {
    if (!state.editing) {
      const idx = state.pending.findIndex((c) => !c.busyUploading);
      if (idx >= 0) state.editing = state.pending.splice(idx, 1)[0];
    }
    renderQueue();
    renderEditorSlot();
    updateChrome();
  }

  function promotePendingToEditor(id) {
    const clip = state.pending.find((c) => c.id === id);
    if (!clip || clip.busyUploading || state.editing?.submitting) return;
    state.pending = state.pending.filter((c) => c.id !== id);
    if (state.editing) state.pending.unshift(state.editing);
    state.editing = clip;
    renderQueue();
    renderEditorSlot();
    updateChrome();
  }

  function discardEditing() {
    const clip = state.editing;
    if (!clip || clip.submitting) return;
    if (clip.filename) {
      apiFetch(`/api/upload/${encodeURIComponent(clip.filename)}`, { method: "DELETE" }).catch(() => {});
    }
    state.editing = null;
    loadNextIntoEditor();
  }

  function discardPending(id) {
    const clip = state.pending.find((c) => c.id === id);
    if (!clip) return;
    state.pending = state.pending.filter((c) => c.id !== id);
    if (clip.filename) {
      apiFetch(`/api/upload/${encodeURIComponent(clip.filename)}`, { method: "DELETE" }).catch(() => {});
    }
    renderQueue();
    updateChrome();
  }

  function renderEditorSlot() {
    if (state.editing && editorSlot.firstElementChild?.dataset.id === state.editing.id) {
      return;
    }
    if (editorSlot.firstElementChild?.dataset.id) {
      editorSlot.querySelector("video")?.pause();
    }
    editorSlot.innerHTML = "";
    if (!state.editing) {
      const waiting = state.pending.some((c) => c.busyUploading);
      const msg = waiting ? "Uploading…"
        : state.jobs.length ? "Queue clear - all clips sent to processing."
          : document.body.classList.contains("has-clips") ? "Select a queued clip or add more videos."
            : null;
      editorSlot.innerHTML = msg ? `<div class="editor-empty muted">${msg}</div>` : "";
      return;
    }
    editorSlot.appendChild(buildClipCard(state.editing));
  }

  function renderQueue() {
    const bar = $("#queue-bar");
    const strip = $("#queue-strip");
    bar.classList.toggle("hidden", state.pending.length === 0);
    $("#queue-count").textContent = String(state.pending.length);
    strip.innerHTML = "";
    for (const clip of state.pending) {
      const el = document.createElement("div");
      el.className = "queue-item";
      el.dataset.id = clip.id;
      el.tabIndex = clip.busyUploading ? -1 : 0;
      el.title = clip.file?.name || "";
      if (clip.busyUploading) {
        el.innerHTML = `
          <div class="queue-thumb uploading">
            <div class="bar"><div class="upload-fill fill" style="width:${Math.round((clip.uploadProgress || 0) * 100)}%"></div></div>
          </div>
          <div class="queue-name">${escapeHtml(clip.file.name)}</div>`;
      } else {
        el.innerHTML = `
          <div class="queue-thumb" style="background-image:url(/api/upload-thumb/${encodeURIComponent(clip.filename)})"></div>
          <button type="button" class="queue-del" title="Discard"><svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
          <div class="queue-name">${escapeHtml(clip.file.name)}</div>`;
        el.querySelector(".queue-del").onclick = (e) => {
          e.stopPropagation();
          discardPending(clip.id);
        };
        el.onclick = () => promotePendingToEditor(clip.id);
        el.onkeydown = (e) => {
          if (e.target !== el) return;
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            promotePendingToEditor(clip.id);
          }
        };
      }
      strip.appendChild(el);
    }
    updateChrome();
  }

  function renderQueueProgress(clip) {
    const fill = $(`#queue-strip [data-id="${clip.id}"] .upload-fill`);
    if (fill) fill.style.width = `${Math.round((clip.uploadProgress || 0) * 100)}%`;
  }

  function effectiveStretch(clip) {
    if (clip.stretch === "on") return true;
    if (clip.stretch === "off") return false;
    return Boolean(clipSettings(clip).stretch && clip.info?.suggest_stretch);
  }

  function clipSettings(clip) {
    return { ...state.config, ...DISCORD_PRESETS[clip.exportPreset] };
  }

  function effectiveTargetMb(vals) {
    const tier = vals.discordTier;
    if (tier && DISCORD_TIERS[tier] != null) return DISCORD_TIERS[tier];
    return Number(vals.targetSizeMb) || 0;
  }

  // Options sent for this clip - the same object feeds /api/predict and
  // /api/process, so the badge can never disagree with the actual job.
  function clipItemOpts(clip) {
    const opts = { ...(DISCORD_PRESETS[clip.exportPreset] || {}) };
    opts.vibrance = clip.vibrance;
    opts.stretch = effectiveStretch(clip);
    if (clip.frameAccurate) opts.frameAccurateCut = true;
    if (clip.fpsOverride && clip.fpsOverride !== "default") opts.fpsMode = clip.fpsOverride;
    if (clip.volumeOverride && clip.volumeOverride !== "default") opts.volumeBoost = clip.volumeOverride;
    return opts;
  }

  function clipItem(clip) {
    return {
      filename: clip.filename,
      segments: [...clip.segments].sort((a, b) => a.start - b.start)
        .map((s) => ({ start: s.start, end: s.end })),
      caption: clip.caption || undefined,
      opts: clipItemOpts(clip),
    };
  }

  // ---------- server-backed prediction (C3b) ----------
  function queuePrediction(clip) {
    if (!clip || !clip.filename || !state.editing || state.editing.id !== clip.id) return;
    clip.predictionState = "pending";
    const seq = ++clip._predSeq;
    clip._ctl?.renderPrediction();
    clearTimeout(clip._predTimer);
    clip._predTimer = setTimeout(async () => {
      try {
        const body = { items: [clipItem(clip)] };
        const res = await apiFetch("/api/predict", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (seq !== clip._predSeq) return;      // a newer request superseded this one
        if (!res.ok || !data.items?.length) throw new Error(data.error || `HTTP ${res.status}`);
        clip.prediction = data.items[0];
        clip.predictionState = "ok";
      } catch {
        if (seq !== clip._predSeq) return;
        clip.prediction = null;
        clip.predictionState = "error";
      }
      clip._ctl?.renderPrediction();
    }, 250);
  }

  // ---------- editor card ----------
  function buildClipCard(clip) {
    const card = document.createElement("div");
    card.className = "clip";
    card.dataset.id = clip.id;

    const dur = clip.info?.duration || 0;
    const fps = Math.max(1, clip.info?.fps || 30);
    const frame = 1 / fps;
    const hdr = clip.info?.is_hdr ? ` · <span class="tag-hdr">HDR</span>` : "";
    card.innerHTML = `
      <div class="clip-header">
        <div class="clip-name" title="${escapeHtml(clip.file.name)}">${escapeHtml(clip.file.name)}</div>
        <div class="clip-meta">${clip.info.width}×${clip.info.height} · ${escapeHtml(clip.info.codec)} · ${clip.info.fps ? Math.round(clip.info.fps) + "fps · " : ""}${fmtSize(clip.info.size)} · ${fmtTime(dur)}${hdr}</div>
        <button class="btn ghost icon clip-remove" title="Remove" aria-label="Remove clip"><svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </div>
      <div class="clip-body">
        <div class="clip-stage">
          <video preload="metadata" src="/api/preview/${encodeURIComponent(clip.filename)}" controls playsinline></video>
          <div class="preview-status muted small hidden" role="status"></div>
          <div class="editor">
            <div class="timeline">
              <div class="tl-film"></div>
              <div class="tl-gaps"></div>
              <div class="tl-segs"></div>
              <div class="tl-new"></div>
              <div class="tl-playhead"><span class="tl-playhead-idx"></span></div>
            </div>
            <div class="tl-toolbar">
              <button class="btn ghost small tl-play" title="Play / pause (Space)"><svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg><span>Play</span></button>
              <button class="btn ghost small tl-add" title="Split the segment at the playhead, or add a segment in a gap.">+ Add / split</button>
              <button class="btn ghost small tl-loop" title="Loop-play only the kept segments"><svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg><span>Loop preview</span></button>
              <span class="playhead-time muted small" title="Playhead time">0:00.000</span>
              <span class="cut-badge"></span>
              <span class="cut-warning hidden" role="status">
                <span class="cut-warning-text"></span>
                <button type="button" class="btn ghost small make-exact">Make exact</button>
              </span>
              <span class="keep-readout muted small"></span>
              <span class="size-readout muted small" title="Exact size is known after encoding"></span>
            </div>
            <div class="cut-hint muted small hidden">Keyframe-aligned cuts can start up to one keyframe interval before your in-point. <button type="button" class="linkish cut-hint-docs">How cuts work</button></div>
            <div class="seg-list"></div>
            <div class="muted small tl-hint">Space play/pause · ←/→ step one frame · Shift+←/→ step 1s · I/O set in/out · + add or split · Alt+←/→ move · Alt+Shift+←/→ resize</div>
          </div>
        </div>
        <aside class="clip-rail">
          <div class="rail-block">
            <div class="clip-controls">
              <label class="ctl">
                <span>Vibrance <small class="vib-label">${Math.round(clip.vibrance * 100)}%</small><span class="changed-dot hidden"></span></span>
                <input type="range" class="ctl-vibrance" min="50" max="200" step="5" value="${Math.round(clip.vibrance * 100)}">
              </label>
              <label class="ctl fps">
                <span>Frame rate <span class="changed-dot hidden"></span></span>
                <select class="ctl-fps">
                  <option value="default">Default (settings)</option>
                  <option value="source">Source (unchanged)</option>
                  <option value="60">60 fps</option>
                  <option value="48">48 fps</option>
                  <option value="30">30 fps</option>
                </select>
              </label>
              <label class="ctl vol">
                <span>Volume boost <span class="changed-dot hidden"></span></span>
                <select class="ctl-volume">
                  <option value="default">Default (settings)</option>
                  <option value="none">None</option>
                  <option value="low">Low (+3 dB)</option>
                  <option value="medium">Medium (+6 dB)</option>
                  <option value="high">High (+10 dB)</option>
                </select>
              </label>
              <label class="ctl">
                <span>Stretch to 16:9 <span class="changed-dot hidden"></span></span>
                <select class="ctl-stretch">
                  <option value="default">Use settings</option>
                  <option value="on">On</option>
                  <option value="off">Off</option>
                </select>
              </label>
            </div>
            <button type="button" class="btn ghost small ctl-reset hidden">Reset to settings</button>
          </div>
          <div class="rail-block">
            <label class="ctl caption-ctl">
              <span>Title / caption <small>optional</small></span>
              <input type="text" class="clip-caption" maxlength="1000" placeholder="Message posted with the clip" value="${escapeHtml(clip.caption || "")}">
            </label>
          </div>
          <div class="rail-block done-row">
            <select class="clip-export-preset" aria-label="Export preset">
              <option value="">Export with settings</option>
              <option value="smart">20 MB · Smart</option>
              <option value="best">20 MB · Best Quality</option>
              <option value="fast">20 MB · Fast</option>
            </select>
            <select class="done-mode" aria-label="After editing">
              <option value="process">Process</option>
              <option value="process_send">Process &amp; send</option>
            </select>
            <button class="btn primary done-btn" title="Finish this clip (Ctrl+Enter)">DONE <svg class="ic" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg></button>
          </div>
        </aside>
      </div>
    `;

    const video = card.querySelector("video");
    const timeline = card.querySelector(".timeline");
    const playhead = card.querySelector(".tl-playhead");
    const playheadIdx = card.querySelector(".tl-playhead-idx");
    const playheadTime = card.querySelector(".playhead-time");
    const playBtn = card.querySelector(".tl-play");
    const loopBtn = card.querySelector(".tl-loop");
    const previewStatus = card.querySelector(".preview-status");

    function updatePreview() {
      video.classList.toggle("stretch-preview", effectiveStretch(clip));
      video.style.filter = clip.vibrance !== 1 ? `saturate(${clip.vibrance})` : "";
      const status = video.error
        ? "This video could not play in the browser. You can still trim with the filmstrip."
        : effectiveStretch(clip) ? "16:9 preview. Black bars are detected during export." : "";
      previewStatus.textContent = status;
      previewStatus.classList.toggle("hidden", !status);
    }
    video.addEventListener("error", updatePreview);
    video.addEventListener("loadedmetadata", () => {
      video.currentTime = Math.min(video.duration, clip.playhead || 0);
      updatePreview();
    });

    const filmImg = new Image();
    filmImg.onload = () => { card.querySelector(".tl-film").style.backgroundImage = `url(${filmImg.src})`; };
    filmImg.src = `/api/filmstrip/${encodeURIComponent(clip.filename)}`;

    const pct = (t) => (dur ? Math.max(0, Math.min(100, (t / dur) * 100)) : 0);
    const sortedSegs = () => [...clip.segments].sort((a, b) => a.start - b.start);

    // ---------- undo / redo (E3) ----------
    function snapshot() {
      return clip.segments.map((s) => ({ id: s.id, start: s.start, end: s.end }));
    }
    function pushUndo() {
      clip._undo = clip._undo || [];
      clip._undo.push(snapshot());
      if (clip._undo.length > 50) clip._undo.shift();
      clip._redo = [];
    }
    function undo() {
      if (!clip._undo?.length) return;
      clip._redo = clip._redo || [];
      clip._redo.push(snapshot());
      clip.segments = clip._undo.pop();
      clip.activeSegId = clip.segments[0]?.id || null;
      renderEditor();
      queuePrediction(clip);
    }
    function redo() {
      if (!clip._redo?.length) return;
      clip._undo = clip._undo || [];
      clip._undo.push(snapshot());
      clip.segments = clip._redo.pop();
      clip.activeSegId = clip.segments[0]?.id || null;
      renderEditor();
      queuePrediction(clip);
    }

    function setEdge(sid, edge, value) {
      const seg = clip.segments.find((s) => s.id === sid);
      if (!seg) return;
      const segs = sortedSegs();
      const idx = segs.indexOf(seg);
      const prev = segs[idx - 1], next = segs[idx + 1];
      if (edge === "start") {
        seg.start = Math.max(prev ? prev.end : 0, Math.min(value, seg.end - frame));
      } else {
        seg.end = Math.min(next ? next.start : dur, Math.max(value, seg.start + frame));
      }
      try { video.currentTime = edge === "start" ? seg.start : seg.end; } catch { /* ignore */ }
    }

    function setActive(sid) {
      clip.activeSegId = sid;
      card.querySelectorAll(".tl-seg, .seg-row").forEach((el) => {
        el.classList.toggle("active", el.dataset.sid === sid);
      });
    }

    function deleteSeg(sid) {
      pushUndo();
      clip.segments = clip.segments.filter((s) => s.id !== sid);
      if (clip.activeSegId === sid) clip.activeSegId = clip.segments[0] ? clip.segments[0].id : null;
      renderEditor();
      queuePrediction(clip);
    }

    function gapContaining(t) {
      let lo = 0;
      for (const s of sortedSegs()) {
        if (s.end <= t) { lo = Math.max(lo, s.end); continue; }
        if (s.start >= t) return [lo, s.start];
        return null; // t is inside a segment
      }
      return [lo, dur];
    }

    function addSegmentRange(a, b) {
      const t0 = Math.max(0, Math.min(dur, Math.min(a, b)));
      const t1 = Math.max(0, Math.min(dur, Math.max(a, b)));
      const gap = gapContaining(t0);
      if (!gap) { toast("That spot is already inside a segment", "info"); return null; }
      const [lo, hi] = gap;
      const start = Math.max(t0, lo), end = Math.min(t1, hi);
      if (end - start < frame) { toast("No room for a new segment here", "info"); return null; }
      pushUndo();
      const seg = { id: uid(), start, end };
      clip.segments.push(seg);
      clip.activeSegId = seg.id;
      try { video.currentTime = start; } catch { /* ignore */ }
      renderEditor();
      queuePrediction(clip);
      return seg;
    }

    function addSegmentAtPlayhead() {
      const t = Math.max(0, Math.min(dur, video.currentTime));
      if (gapContaining(t) !== null) { addSegmentRange(t, t + 4); return; }
      const seg = clip.segments.find((x) => t >= x.start && t < x.end);
      if (!seg) { toast("No room for a new segment here", "info"); return; }
      if (t - seg.start < frame || seg.end - t < frame) {
        toast("Too close to the segment edge — drag the edge, or step the playhead", "info");
        return;
      }
      pushUndo();
      const right = { id: uid(), start: t, end: seg.end };
      seg.end = t;
      clip.segments.push(right);
      clip.activeSegId = right.id;
      renderEditor();
      queuePrediction(clip);
    }

    function moveActive(deltaSec, resizeOnly) {
      const seg = clip.segments.find((s) => s.id === clip.activeSegId);
      if (!seg) return;
      const segs = sortedSegs();
      const idx = segs.indexOf(seg);
      const prev = segs[idx - 1], next = segs[idx + 1];
      pushUndo();
      if (resizeOnly) {
        seg.end = Math.min(next ? next.start : dur, Math.max(seg.start + frame, seg.end + deltaSec));
      } else {
        const width = seg.end - seg.start;
        const lo = prev ? prev.end : 0;
        const hi = next ? next.start : dur;
        const start = Math.max(lo, Math.min(hi - width, seg.start + deltaSec));
        seg.start = start;
        seg.end = start + width;
      }
      renderEditor();
      queuePrediction(clip);
    }

    function layoutEditor() {
      card.querySelectorAll(".tl-seg").forEach((el) => {
        const s = clip.segments.find((x) => x.id === el.dataset.sid);
        if (!s) return;
        el.style.left = pct(s.start) + "%";
        el.style.width = (pct(s.end) - pct(s.start)) + "%";
      });
      const segs = sortedSegs();
      let g = "", cur = 0;
      for (const s of segs) {
        if (s.start > cur) g += `<div class="tl-gap" style="left:${pct(cur)}%;width:${pct(s.start) - pct(cur)}%"></div>`;
        cur = Math.max(cur, s.end);
      }
      if (cur < dur) g += `<div class="tl-gap" style="left:${pct(cur)}%;width:${100 - pct(cur)}%"></div>`;
      card.querySelector(".tl-gaps").innerHTML = g;
      card.querySelectorAll(".seg-row").forEach((row) => {
        const s = clip.segments.find((x) => x.id === row.dataset.sid);
        if (!s) return;
        const i = row.querySelector(".seg-in"), o = row.querySelector(".seg-out");
        if (document.activeElement !== i) i.value = fmtTime(s.start, 3);
        if (document.activeElement !== o) o.value = fmtTime(s.end, 3);
        row.querySelector(".seg-len").textContent = fmtTime(s.end - s.start);
      });
      const kept = clip.segments.reduce((a, s) => a + (s.end - s.start), 0);
      card.querySelector(".keep-readout").textContent = `Keep ${fmtTime(kept)} of ${fmtTime(dur)}`;
      card.querySelector(".done-btn").disabled = !clip.segments.length || !!clip.submitting;
      updatePlayheadIdx();
    }

    function renderEditor() {
      card.querySelector(".tl-segs").innerHTML = clip.segments.map((s, i) => `
        <div class="tl-seg ${s.id === clip.activeSegId ? "active" : ""}" data-sid="${s.id}"
             tabindex="0" role="button" aria-label="Segment ${i + 1}, ${fmtTime(s.start)} to ${fmtTime(s.end)}"
             style="left:${pct(s.start)}%;width:${pct(s.end) - pct(s.start)}%">
          <div class="tl-seg-h tl-seg-h-l"></div>
          <div class="tl-seg-h tl-seg-h-r"></div>
          <button class="tl-seg-del" title="Delete segment" aria-label="Delete segment"><svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        </div>`).join("");
      card.querySelector(".seg-list").innerHTML = clip.segments.length === 0 ? `
        <div class="seg-empty muted small">Drag across the timeline or press + to add a segment.</div>` : sortedSegs().map((s, i) => `
        <div class="seg-row ${s.id === clip.activeSegId ? "active" : ""}" data-sid="${s.id}">
          <span class="seg-tag">${i + 1}</span>
          <span class="seg-fields">
            <label>In
              <button class="seg-step" data-edge="start" data-dir="-1" title="-1 frame">${IC_CHEV_L}</button>
              <input class="seg-in" value="${fmtTime(s.start, 3)}" aria-label="Segment ${i + 1} in point">
              <button class="seg-step" data-edge="start" data-dir="1" title="+1 frame">${IC_CHEV_R}</button>
            </label>
            <label>Out
              <button class="seg-step" data-edge="end" data-dir="-1" title="-1 frame">${IC_CHEV_L}</button>
              <input class="seg-out" value="${fmtTime(s.end, 3)}" aria-label="Segment ${i + 1} out point">
              <button class="seg-step" data-edge="end" data-dir="1" title="+1 frame">${IC_CHEV_R}</button>
            </label>
          </span>
          <span class="seg-len muted small"></span>
          <button class="btn ghost icon seg-del-row" title="Delete segment" aria-label="Delete segment"><svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        </div>`).join("");
      bindEditorEvents();
      layoutEditor();
    }

    function bindEditorEvents() {
      card.querySelectorAll(".tl-seg-del").forEach((button) => {
        button.onclick = (e) => { e.stopPropagation(); deleteSeg(button.closest(".tl-seg").dataset.sid); };
      });
      card.querySelectorAll(".tl-seg").forEach((el) => {
        el.addEventListener("focus", () => setActive(el.dataset.sid));
        el.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setActive(el.dataset.sid); }
          if (e.key === "Delete" || e.key === "Backspace") {
            e.preventDefault(); deleteSeg(el.dataset.sid);
          }
        });
      });
      card.querySelectorAll(".seg-row").forEach((row) => {
        const sid = row.dataset.sid;
        row.addEventListener("focusin", () => setActive(sid));
        row.addEventListener("click", () => setActive(sid));
        for (const [selector, edge] of [[".seg-in", "start"], [".seg-out", "end"]]) {
          const input = row.querySelector(selector);
          input.addEventListener("change", () => {
            const t = parseTimecode(input.value);
            if (t != null) { pushUndo(); setEdge(sid, edge, t); }
            else toast("Enter seconds or a time such as 1:05.25", "info");
            const seg = clip.segments.find((s) => s.id === sid);
            if (seg) input.value = fmtTime(seg[edge], 3);
            layoutEditor();
            queuePrediction(clip);
          });
          input.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.ctrlKey && !e.metaKey) input.blur();
          });
        }
        row.querySelectorAll(".seg-step").forEach((b) => {
          b.onclick = () => {
            const s = clip.segments.find((x) => x.id === sid);
            if (!s) return;
            pushUndo();
            setEdge(sid, b.dataset.edge, s[b.dataset.edge] + Number(b.dataset.dir) * frame);
            layoutEditor();
            queuePrediction(clip);
          };
        });
        row.querySelector(".seg-del-row").onclick = () => deleteSeg(sid);
      });
    }

    const ghost = timeline.querySelector(".tl-new");
    let drag = null;
    function timelineTime(e) {
      const rect = timeline.getBoundingClientRect();
      return Math.max(0, Math.min(dur, ((e.clientX - rect.left) / rect.width) * dur));
    }
    timeline.addEventListener("pointerdown", (e) => {
      if (drag || e.button !== 0 || e.target.closest(".tl-seg-del")) return;
      const t = timelineTime(e);
      const sid = e.target.closest(".tl-seg")?.dataset.sid;
      const handle = e.target.closest(".tl-seg-h");
      const edge = handle && (handle.classList.contains("tl-seg-h-l") ? "start" : "end");
      if (sid) setActive(sid);
      if (edge) pushUndo();
      drag = { pointer: e.pointerId, x: e.clientX, start: t, sid, edge, gap: sid ? null : gapContaining(t), moved: false };
      timeline.setPointerCapture(e.pointerId);
      if (edge) video.pause();
    });
    timeline.addEventListener("pointermove", (e) => {
      if (drag?.pointer !== e.pointerId) return;
      const t = timelineTime(e);
      if (Math.abs(e.clientX - drag.x) >= 4) drag.moved = true;
      if (drag.edge) {
        setEdge(drag.sid, drag.edge, t);
        layoutEditor();
      } else if (drag.gap && drag.moved) {
        const [lo, hi] = drag.gap;
        const start = Math.max(lo, Math.min(drag.start, t));
        const end = Math.min(hi, Math.max(drag.start, t));
        ghost.style.display = "block";
        ghost.style.left = pct(start) + "%";
        ghost.style.width = (pct(end) - pct(start)) + "%";
      } else if (drag.sid) {
        video.currentTime = t;
      }
    });
    timeline.addEventListener("pointerup", (e) => {
      if (drag?.pointer !== e.pointerId) return;
      const t = timelineTime(e);
      if (!drag.edge) {
        if (drag.gap && drag.moved) {
          const [lo, hi] = drag.gap;
          addSegmentRange(drag.start, Math.max(lo, Math.min(hi, t)));
        } else {
          video.currentTime = t;
        }
      } else {
        queuePrediction(clip);
      }
    });
    timeline.addEventListener("lostpointercapture", () => {
      drag = null;
      ghost.style.display = "none";
    });
    // Double-click empty timeline = add a keep-segment there (README shortcut).
    timeline.addEventListener("dblclick", (e) => {
      if (e.target.closest(".tl-seg")) return;
      const t = timelineTime(e);
      if (gapContaining(t) !== null) addSegmentRange(t, t + 4);
    });

    // playback + loop-preview
    function syncPlayBtn() {
      playBtn.innerHTML = video.paused ? IC_PLAY_FILL + "<span>Play</span>" : IC_PAUSE + "<span>Pause</span>";
    }
    const play = () => video.play().catch(() => updatePreview());
    const playPause = () => video.paused ? play() : video.pause();
    playBtn.onclick = playPause;
    video.addEventListener("play", syncPlayBtn);
    video.addEventListener("pause", syncPlayBtn);

    let looping = false;
    let loopIdx = 0;
    let loopFrame = 0;
    function stopLoop() {
      looping = false;
      loopBtn.classList.remove("on");
      loopBtn.setAttribute("aria-pressed", "false");
      loopBtn.innerHTML = IC_PLAY_FILL + "<span>Loop preview</span>";
      cancelAnimationFrame(loopFrame);
    }
    loopBtn.onclick = () => {
      if (looping) { stopLoop(); video.pause(); return; }
      const segs = sortedSegs();
      if (!segs.length) { toast("Add a keep-segment first", "info"); return; }
      looping = true;
      loopIdx = 0;
      loopBtn.classList.add("on");
      loopBtn.setAttribute("aria-pressed", "true");
      loopBtn.innerHTML = IC_STOP + "<span>Stop loop</span>";
      video.currentTime = segs[0].start;
      if (!video.paused) loopFrame = requestAnimationFrame(tickLoop);
      else video.play().catch(() => { stopLoop(); updatePreview(); });
    };
    function advanceLoop() {
      const segs = sortedSegs();
      if (!segs.length) { stopLoop(); return; }
      loopIdx = (loopIdx + 1) % segs.length;
      video.currentTime = segs[loopIdx].start;
    }
    function tickLoop() {
      if (!looping || video.paused || !card.isConnected) return;
      const segs = sortedSegs();
      if (!segs.length) { stopLoop(); return; }
      loopIdx = Math.min(loopIdx, segs.length - 1);
      if (!video.seeking && video.currentTime >= segs[loopIdx].end) advanceLoop();
      if (looping) loopFrame = requestAnimationFrame(tickLoop);
    }
    video.addEventListener("play", () => { if (looping) loopFrame = requestAnimationFrame(tickLoop); });
    video.addEventListener("pause", () => cancelAnimationFrame(loopFrame));
    video.addEventListener("ended", () => {
      if (!looping) return;
      advanceLoop();
      if (looping) play();
    });

    function updatePlayheadIdx() {
      const t = video.currentTime;
      const i = sortedSegs().findIndex((s) => t >= s.start && t < s.end);
      if (i >= 0) { playheadIdx.textContent = i + 1; playheadIdx.style.display = ""; }
      else { playheadIdx.style.display = "none"; }
    }
    video.addEventListener("timeupdate", () => {
      clip.playhead = video.currentTime;
      playheadTime.textContent = fmtTime(video.currentTime, 3);
      playhead.style.left = pct(video.currentTime) + "%";
      updatePlayheadIdx();
    });

    // ---------- badge + size readout (C2b / F1) ----------
    function renderPrediction() {
      const badge = card.querySelector(".cut-badge");
      const warn = card.querySelector(".cut-warning");
      const sizeEl = card.querySelector(".size-readout");
      const hint = card.querySelector(".cut-hint");
      if (!badge) return;
      if (clip.predictionState === "pending") {
        badge.hidden = false;
        badge.className = "cut-badge pending";
        badge.textContent = "…";
        warn.classList.add("hidden");
        hint.classList.add("hidden");
        sizeEl.textContent = "";
        return;
      }
      const p = clip.prediction;
      if (clip.predictionState !== "ok" || !p) {
        badge.hidden = true;      // never show a guessed state
        warn.classList.add("hidden");
        hint.classList.add("hidden");
        sizeEl.textContent = "";
        return;
      }
      hint.classList.toggle("hidden", p.mode !== "STREAM_COPY_CUT");
      const [label, cls] = CUT_LABELS[p.mode] || ["…", ""];
      badge.hidden = false;
      badge.textContent = label;
      badge.className = `cut-badge ${cls}`;
      const early = p.mode === "STREAM_COPY_CUT" && (p.keyframe_offset_s || 0) > 0.05;
      warn.classList.toggle("hidden", !early);
      if (early) {
        warn.querySelector(".cut-warning-text").textContent =
          `starts up to ${p.keyframe_offset_s.toFixed(2)} s early`;
      }
      if (p.target_mb > 0 && p.predicted_mb != null) {
        sizeEl.textContent = p.fits
          ? `~${fmtMb(p.predicted_mb)} MB · fits ${p.target_mb} MB`
          : `~${fmtMb(p.predicted_mb)} MB · over ${p.target_mb} MB → will re-encode`;
        sizeEl.classList.toggle("over", !p.fits);
      } else if (p.predicted_mb != null) {
        sizeEl.textContent = `~${fmtMb(p.predicted_mb)} MB · no size cap`;
        sizeEl.classList.remove("over");
      } else {
        sizeEl.textContent = "no size cap";
        sizeEl.classList.remove("over");
      }
    }
    card.querySelector(".make-exact").onclick = () => {
      clip.frameAccurate = true;
      queuePrediction(clip);
    };
    card.querySelector(".cut-hint-docs").onclick = () => openDocs();

    // ---------- per-clip controls + changed markers (S5) ----------
    function globalFor(which) {
      const cfg = state.config || {};
      if (which === "vibrance") return Number(cfg.vibrance ?? 1.0);
      if (which === "fps") return String(cfg.fpsMode ?? "auto");
      if (which === "volume") return String(cfg.volumeBoost ?? "none");
      if (which === "stretch") return !!cfg.stretch;
      return null;
    }
    function syncControlMarkers() {
      const rows = [
        [".ctl-vibrance", "vibrance"],
        [".ctl-fps", "fps"],
        [".ctl-volume", "volume"],
        [".ctl-stretch", "stretch"],
      ];
      let any = false;
      for (const [sel, key] of rows) {
        const input = card.querySelector(sel);
        const ctl = input.closest(".ctl");
        const dot = ctl.querySelector(".changed-dot");
        let changed;
        if (key === "vibrance") changed = Math.abs(clip.vibrance - globalFor("vibrance")) > 0.001;
        else if (key === "fps") changed = (clip.fpsOverride || "default") !== "default";
        else if (key === "volume") changed = (clip.volumeOverride || "default") !== "default";
        else changed = (clip.stretch || "default") !== "default";
        any = any || changed;
        dot.classList.toggle("hidden", !changed);
        if (changed) dot.title = `Overrides the settings value (${globalFor(key)})`;
        ctl.classList.toggle("changed", changed);
      }
      card.querySelector(".ctl-reset").classList.toggle("hidden", !any);
    }
    card.querySelector(".ctl-reset").onclick = () => {
      clip.vibrance = globalFor("vibrance");
      clip.fpsOverride = "default";
      clip.volumeOverride = "default";
      clip.stretch = "default";
      card.querySelector(".ctl-vibrance").value = Math.round(clip.vibrance * 100);
      card.querySelector(".vib-label").textContent = `${Math.round(clip.vibrance * 100)}%`;
      card.querySelector(".ctl-fps").value = "default";
      card.querySelector(".ctl-volume").value = "default";
      card.querySelector(".ctl-stretch").value = "default";
      syncControlMarkers();
      updatePreview();
      layoutEditor();
      queuePrediction(clip);
    };

    clip._ctl = {
      playPause,
      addSegment: addSegmentAtPlayhead,
      refresh: () => { updatePreview(); layoutEditor(); syncControlMarkers(); },
      renderPrediction,
      rerender: renderEditor,
      undo,
      redo,
      moveActive,
      step: (frames) => { video.pause(); try { video.currentTime = Math.max(0, Math.min(dur, video.currentTime + frames * frame)); } catch { /* ignore */ } },
      stepSec: (d) => { video.pause(); try { video.currentTime = Math.max(0, Math.min(dur, video.currentTime + d)); } catch { /* ignore */ } },
      setIn: () => { if (clip.activeSegId) { pushUndo(); setEdge(clip.activeSegId, "start", video.currentTime); renderEditor(); queuePrediction(clip); } },
      setOut: () => { if (clip.activeSegId) { pushUndo(); setEdge(clip.activeSegId, "end", video.currentTime); renderEditor(); queuePrediction(clip); } },
      cutFrame: frame,
    };

    // controls
    card.querySelector(".tl-add").onclick = addSegmentAtPlayhead;
    const vibSlider = card.querySelector(".ctl-vibrance");
    const vibLabel = card.querySelector(".vib-label");
    vibSlider.addEventListener("input", () => {
      clip.vibrance = vibSlider.value / 100;
      vibLabel.textContent = `${vibSlider.value}%`;
      updatePreview();
      syncControlMarkers();
    });
    vibSlider.addEventListener("change", () => { layoutEditor(); queuePrediction(clip); });
    const fpsSel = card.querySelector(".ctl-fps");
    fpsSel.value = clip.fpsOverride || "default";
    fpsSel.addEventListener("change", () => { clip.fpsOverride = fpsSel.value; syncControlMarkers(); layoutEditor(); queuePrediction(clip); });
    const volSel = card.querySelector(".ctl-volume");
    volSel.value = clip.volumeOverride || "default";
    volSel.addEventListener("change", () => { clip.volumeOverride = volSel.value; syncControlMarkers(); layoutEditor(); queuePrediction(clip); });
    const stretchSel = card.querySelector(".ctl-stretch");
    stretchSel.value = clip.stretch;
    stretchSel.addEventListener("change", () => {
      clip.stretch = stretchSel.value;
      syncControlMarkers();
      clip._ctl.refresh();
      queuePrediction(clip);
    });

    const captionInput = card.querySelector(".clip-caption");
    captionInput.addEventListener("input", () => { clip.caption = captionInput.value; });

    // DONE row
    const exportSel = card.querySelector(".clip-export-preset");
    exportSel.value = clip.exportPreset;
    exportSel.addEventListener("change", () => {
      clip.exportPreset = exportSel.value;
      clip._ctl.refresh();
      queuePrediction(clip);
    });
    const doneSel = card.querySelector(".done-mode");
    doneSel.value = clip.doneMode || "process";
    doneSel.addEventListener("change", () => { clip.doneMode = doneSel.value; });
    card.querySelector(".done-btn").onclick = () => doneClip(clip);
    card.querySelector(".clip-remove").onclick = () => discardEditing();

    updatePreview();
    renderEditor();
    syncControlMarkers();
    renderPrediction();
    queuePrediction(clip);
    return card;
  }

  function parseTimecode(s) {
    const values = String(s).trim().split(":");
    if (values.some((v) => !/^\d+(\.\d+)?$/.test(v))) return null;
    const parts = values.map(Number);
    if (parts.some((v) => !Number.isFinite(v))) return null;
    if (parts.length === 1) return parts[0];
    if (parts.length === 2) return parts[0] * 60 + parts[1];
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
    return null;
  }

  // ---------- jobs / processing panel ----------
  const STAGE_LABELS = {
    queued: "Queued", probing: "Probing", pass1: "Pass 1", pass2: "Pass 2",
    single_pass: "Encoding", stream_copy: "Stream copy", passthrough: "Passthrough",
    verifying: "Verifying", done: "Done", cancelled: "Cancelled", error: "Error",
  };
  const HW_LABELS = {
    cpu: "CPU", amd: "GPU · AMD AMF",
    nvidia: "GPU · NVIDIA NVENC", intel: "GPU · Intel QSV",
    auto: "Auto-detect",
  };
  const CODEC_LABELS = { h264: "H.264", hevc: "HEVC", av1: "AV1" };

  function jobDetailsLine(d) {
    if (!d) return "";
    const parts = [
      CODEC_LABELS[d.codec] || d.codec,
      (d.container || "").toUpperCase(),
      HW_LABELS[d.hardware] || d.hardware,
      d.targetMb > 0 ? `${d.targetMb} MB` : "no size cap",
    ];
    if (d.segments > 1) parts.push(`${d.segments} segments`);
    return parts.filter(Boolean).join("  ·  ");
  }

  // submit the editing clip as one background job, then advance the queue
  async function doneClip(clip) {
    if (!clip || !clip.filename || clip.submitting) return;
    if (!clip.segments || !clip.segments.length) {
      toast("Add at least one keep-segment first", "err"); return;
    }
    const btn = $("#editor-slot .done-btn");
    clip.submitting = true;
    if (btn) { btn.disabled = true; btn.textContent = "Starting…"; }
    const item = clipItem(clip);
    ensureNotifyPermission();
    try {
      const r = await apiFetch("/api/process", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: [item] }),
      }).then((x) => x.json());
      if (r.error) throw new Error(r.error);
      state.jobs.unshift({
        id: r.job_id, label: clip.file?.name || clip.filename,
        uploadFilename: clip.filename,
        status: "queued", stage: "queued", progress: 0, done: 0, total: 1,
        outputs: [], errors: [], details: null, summaries: [], captions: {},
        autoSend: clip.doneMode === "process_send", caption: clip.caption || "",
        sent: false, startedAt: Date.now(),
      });
      state.editing = null;
      loadNextIntoEditor();
      renderProcessing();
      ensureJobPolling();
    } catch (e) {
      toast(`Could not start processing: ${e.message}`, "err");
      if (btn) btn.innerHTML = "DONE " + IC_CHECK;
    } finally {
      clip.submitting = false;
      clip._ctl?.refresh();
    }
  }

  function ensureJobPolling() {
    if (!state.jobPoll) state.jobPoll = setTimeout(pollJobs, 0);
  }

  async function pollJobs() {
    const active = state.jobs.filter((j) => j.status !== "done" && j.status !== "cancelled");
    if (!active.length) {
      state.jobPoll = null;
      return;
    }
    await Promise.all(active.map(refreshJob));
    renderProcessing();
    state.jobPoll = setTimeout(pollJobs, 800);
  }

  async function refreshJob(j) {
    try {
      const d = await fetch(`/api/job/${j.id}`).then((r) => r.json());
      if (d.error) return;
      const wasFinished = j.status === "done" || j.status === "cancelled";
      Object.assign(j, {
        status: d.status, stage: d.stage, progress: d.progress || 0,
        done: d.done, total: d.total, outputs: d.outputs || [],
        errors: d.errors || [], details: d.details, summaries: d.summaries || [],
        captions: d.captions || {},
      });
      if (!wasFinished && (d.status === "done" || d.status === "cancelled")) {
        onJobFinished(j);
      }
    } catch { /* transient - retried next tick */ }
  }

  function onJobFinished(j) {
    refreshOutputs(true);
    if (j.status === "cancelled") { toast(`${j.label}: cancelled`, "info"); return; }
    if (j.errors.length) {
      toast(`${j.label}: failed - ${j.errors.length} error(s)`, "err");
      notify("Clip Creator", `${j.label} failed`);
      return;
    }
    const out = j.outputs[0] || j.label;
    toast(`Clip ready: ${out}`, "ok");
    notify("Clip Creator", `Clip ready: ${out}`);
    playDoneSound();
    // F3: the source upload is retained (retainUploadsDays) so the clip can be
    // edited again. No auto-delete here.
    if (j.autoSend && j.outputs.length && !j.sent) {
      j.sent = true;
      sendFiles(j.outputs, j.caption || "", { auto: true });
    }
  }

  async function cancelJob(id) {
    try {
      await apiFetch(`/api/job/${id}/cancel`, { method: "POST" });
      toast("Cancelling job…", "info");
    } catch {
      toast("Cancel request failed", "err");
    }
  }

  function dismissJob(id) {
    state.jobs = state.jobs.filter((j) => j.id !== id);
    renderProcessing();
    renderEditorSlot();
  }

  // F3: re-open a finished job's source clips in the editor.
  async function editAgain(id) {
    try {
      const r = await apiFetch(`/api/job/${id}/reopen`, { method: "POST" });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
      for (const item of data.items) {
        const clip = newClip(item.filename);
        clip.filename = item.filename;
        clip.info = item.info || null;
        if (!clip.info) throw new Error("could not read the retained upload");
        clip.segments = (item.segments || []).map((s) => ({ id: uid(), start: s.start, end: s.end }));
        clip.activeSegId = clip.segments[0]?.id || null;
        const o = item.opts || {};
        if (o.vibrance != null) clip.vibrance = o.vibrance;
        if (o.stretch != null) clip.stretch = o.stretch ? "on" : "off";
        if (o.fpsMode) clip.fpsOverride = o.fpsMode;
        if (o.volumeBoost) clip.volumeOverride = o.volumeBoost;
        if (o.frameAccurateCut) clip.frameAccurate = true;
        if (item.caption) clip.caption = item.caption;
        if (state.editing) state.pending.unshift(state.editing);
        state.editing = clip;
        renderQueue();
        renderEditorSlot();
        updateChrome();
      }
      toast("Clip re-opened in the editor", "ok");
      closeModal("job-modal");
    } catch (e) {
      toast(`Cannot re-edit: ${e.message}`, "err");
    }
  }

  function jobEta(j) {
    const p = j.progress || 0;
    if (p < 0.05 || p >= 0.99 || !j.startedAt) return "";
    const elapsed = (Date.now() - j.startedAt) / 1000;
    const rem = elapsed * (1 - p) / p;
    return rem >= 5 ? `~${fmtDuration(rem)} left` : "";
  }

  function jobTimingLine(j) {
    if (!j.startedAt) return j.restored ? "restored" : "";
    const parts = [`${fmtDuration((Date.now() - j.startedAt) / 1000)} elapsed`];
    const eta = jobEta(j);
    if (eta) parts.push(eta);
    if (j.restored) parts.push("restored");
    return parts.join(" · ");
  }

  function renderProcessingCompact() {
    const el = $("#processing-compact");
    const active = state.jobs.find((j) => j.status === "running") ||
      state.jobs.find((j) => j.status === "queued");
    if (!active) {
      el.classList.add("hidden");
      el.innerHTML = "";
      return;
    }
    el.classList.remove("hidden");
    const pct = Math.round((active.progress || 0) * 100);
    const stage = STAGE_LABELS[active.stage] || active.stage || "";
    const timing = jobTimingLine(active);
    el.innerHTML = `
      <span class="processing-compact-meta">${escapeHtml(active.label)} · ${escapeHtml(stage)}${timing ? ` · ${escapeHtml(timing)}` : ""}</span>
      <div class="bar"><div class="fill" style="width:${pct}%"></div></div>`;
  }

  function renderProcessing() {
    const sec = $("#processing");
    sec.classList.toggle("hidden", state.jobs.length === 0);
    const encoding = state.jobs.filter((j) => j.status === "running").length;
    const queued = state.jobs.filter((j) => j.status === "queued").length;
    const bits = [];
    if (encoding) bits.push(`${encoding} encoding`);
    if (queued) bits.push(`${queued} queued`);
    $("#processing-summary").textContent = bits.length ? `— ${bits.join(", ")}` : "";
    const list = $("#processing-list");
    list.innerHTML = "";
    const seen = new Set();
    for (const j of state.jobs) {
      seen.add(j.id);
      const sig = jobRowSig(j);
      const cached = jobRowCache.get(j.id);
      if (cached && cached.sig === sig) {
        const t = cached.el.querySelector(".job-row-timing");
        if (t) t.textContent = jobTimingLine(j);
        list.appendChild(cached.el);
        continue;
      }
      const el = buildJobRow(j);
      jobRowCache.set(j.id, { sig, el });
      list.appendChild(el);
    }
    for (const id of [...jobRowCache.keys()]) {
      if (!seen.has(id)) jobRowCache.delete(id);
    }
    renderProcessingCompact();
    updateChrome();
  }

  function jobRowSig(j) {
    return [
      j.status, j.stage, Math.round((j.progress || 0) * 20), j.done, j.total,
      (j.errors || []).length, (j.outputs || []).join(","), j.label,
      j.details ? JSON.stringify(j.details) : "",
      (j.summaries || []).length, j.restored ? "r" : "",
    ].join("|");
  }

  function buildJobRow(j) {
    const row = document.createElement("div");
    row.className = "job-row";
    const finished = j.status === "done" || j.status === "cancelled";
    const failed = j.status === "done" && j.errors.length;
    const stageLabel = failed ? "Error" : (STAGE_LABELS[j.stage] || j.stage || "");
    row.innerHTML = `
      <div class="job-thumb-wrap">
        ${j.outputs.length
          ? `<img class="job-row-thumb" src="/api/job/${encodeURIComponent(j.id)}/thumbnail" alt="">`
          : `<div class="job-row-thumb empty"></div>`}
      </div>
      <div class="job-row-main">
        <div class="job-row-top">
          <span class="job-row-name" title="${escapeHtml(j.label)}">${escapeHtml(j.label)}</span>
          <span class="stage-pill ${failed ? "error" : escapeHtml(String(j.stage || "").toLowerCase().replace(/[^a-z0-9_-]/g, ""))}">${escapeHtml(stageLabel)}</span>
        </div>
        <div class="bar"><div class="fill" style="width:${Math.round((j.progress || 0) * 100)}%"></div></div>
        <div class="job-row-meta muted small">${escapeHtml(jobDetailsLine(j.details))}</div>
        <div class="job-row-timing muted small">${escapeHtml(jobTimingLine(j))}</div>
        ${j.errors.length ? `<div class="job-row-err">${escapeHtml(j.errors[0])}</div>` : ""}
      </div>
      <div class="job-row-actions"></div>
    `;
    const actions = row.querySelector(".job-row-actions");
    const mkBtn = (label, cls, fn) => {
      const b = document.createElement("button");
      b.className = `btn ${cls} small`;
      b.textContent = label;
      b.onclick = fn;
      return b;
    };
    actions.appendChild(mkBtn("Details", "ghost", () => openJobDetail(j.id)));
    if (!finished) {
      actions.appendChild(mkBtn("Cancel", "danger", () => cancelJob(j.id)));
    } else {
      if (j.outputs.length && !failed) {
        actions.appendChild(mkBtn("Re-send", "ghost", () => promptSend(j.outputs[0])));
        actions.appendChild(mkBtn("Edit again", "ghost", () => editAgain(j.id)));
      }
      actions.appendChild(mkBtn("Dismiss", "ghost", () => dismissJob(j.id)));
    }
    return row;
  }

  // ---------- Discord send (F2/F5) ----------
  function renderSendList() {
    const list = $("#send-list");
    list.innerHTML = state.sendFiles.map((f) => `
      <li class="send-item ${f.state}" data-name="${escapeHtml(f.name)}">
        <span class="send-name" title="${escapeHtml(f.name)}">${escapeHtml(f.display || f.name)}</span>
        <span class="send-state">${escapeHtml(f.state)}</span>
      </li>`).join("");
  }
  function setSendState(name, newState, error) {
    const f = state.sendFiles.find((x) => x.name === name);
    if (!f) return;
    f.state = newState;
    if (error) f.error = error;
    renderSendList();
  }

  async function sendFiles(names, content, opts = {}) {
    const files = names.map((n) => ({ name: n, display: n, state: "queued" }));
    state.sendFiles = files;
    renderSendList();
    let ok = 0, fail = 0;
    for (const f of files) {
      setSendState(f.name, "uploading");
      try {
        const r = await apiFetch("/api/discord", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: f.name, content }),
        }).then((x) => x.json());
        if (r.error) throw new Error(typeof r.error === "string" ? r.error : JSON.stringify(r.error));
        ok++;
        setSendState(f.name, "sent");
      } catch (e) {
        fail++;
        setSendState(f.name, "failed", e.message);
        if (!opts.auto) toast(`Send failed for ${f.name}: ${e.message}`, "err");
      }
    }
    if (opts.auto) {
      if (ok && !fail) toast(`Sent ${ok} clip(s) to Discord`, "ok");
      else if (ok) toast(`Sent ${ok}, failed ${fail}`, "warn");
    } else if (ok && !fail) {
      toast(`Sent ${ok} clip(s) to Discord`, "ok");
      closeModal("send-modal");
    } else if (ok) {
      toast(`Sent ${ok}, failed ${fail}`, "warn");
    }
    return { ok, fail };
  }

  let pendingSend = null;
  function promptSend(filename, caption = "") {
    const names = Array.isArray(filename) ? filename : [filename];
    state.sendFiles = names.map((n) => ({ name: n, display: n, state: "queued" }));
    pendingSend = names;
    const mode = state.config?.discordMode || "webhook";
    const target = mode === "webhook"
      ? `via webhook${state.config?.discordWebhook ? "" : " (not configured)"}`
      : `to channel ${state.config?.discordChannelId || "(none)"}`;
    $("#send-target").textContent = `${names.length} clip(s) → Discord ${target}`;
    $("#send-content").value = caption || "";
    renderSendList();
    openModal("send-modal");
  }
  $("#btn-send-confirm").onclick = async () => {
    if (!pendingSend || !pendingSend.length) return;
    const content = $("#send-content").value;
    const btn = $("#btn-send-confirm");
    btn.disabled = true; btn.textContent = "Sending…";
    try {
      await sendFiles(pendingSend, content);
    } finally {
      btn.disabled = false; btn.textContent = "Send";
      pendingSend = null;
    }
  };

  $("#btn-send-selected").onclick = () => {
    const names = getSelectedOutputs();
    if (!names.length) { toast("Select clips to send", "info"); return; }
    promptSend(names);
  };

  // ---------- job detail modal ----------
  async function openJobDetail(jobId) {
    if (!jobId) return;
    openModal("job-modal");
    const thumb = $("#job-thumb");
    const preview = $("#job-preview");
    const summary = $("#job-summary");
    const logEl = $("#job-log");
    thumb.classList.add("hidden");
    preview.classList.add("hidden");
    preview.removeAttribute("src");
    summary.innerHTML = `<div class="muted small">Loading…</div>`;
    logEl.textContent = "Loading…";
    try {
      const j = await fetch(`/api/job/${jobId}`).then((r) => r.json());
      if (j.error) throw new Error(j.error);
      const rows = [];
      rows.push(`<div class="row">Status: <strong>${escapeHtml(j.status)}</strong> · ${j.done}/${j.total} done</div>`);
      const d = j.details || {};
      rows.push(`<div class="row">${escapeHtml((CODEC_LABELS[d.codec] || d.codec || "") + " / " + (d.container || "").toUpperCase() + " / " + (HW_LABELS[d.hardware] || d.hardware || ""))}</div>`);
      rows.push(`<div class="row">${d.targetMb > 0 ? d.targetMb + " MB target" : "no size cap"}${d.tier ? " · tier " + escapeHtml(d.tier) : ""}</div>`);
      for (const s of (j.summaries || [])) rows.push(`<div class="row">${escapeHtml(s)}</div>`);
      for (const e of (j.errors || [])) rows.push(`<div class="row" style="color:var(--err)">${escapeHtml(e)}</div>`);
      summary.innerHTML = rows.join("");
      if (j.outputs && j.outputs.length) {
        const outFn = j.outputs[0];
        preview.src = `/api/output/${encodeURIComponent(outFn)}`;
        preview.onloadeddata = () => preview.classList.remove("hidden");
        preview.onerror = () => preview.classList.add("hidden");
        thumb.src = `/api/job/${jobId}/thumbnail?t=${Date.now()}`;
        thumb.onload = () => thumb.classList.remove("hidden");
        thumb.onerror = () => thumb.classList.add("hidden");
      }
    } catch (e) {
      summary.innerHTML = `<div class="muted small">Could not load job: ${escapeHtml(e.message)}</div>`;
    }
    try {
      const l = await fetch(`/api/job/${jobId}/log`).then((r) => r.json());
      logEl.textContent = l.log && l.log.trim() ? l.log : "No log output (passthrough / stream-copy job).";
    } catch {
      logEl.textContent = "Could not load log.";
    }
  }

  $("#btn-copy-log").onclick = async () => {
    const ok = await copyText($("#job-log").textContent);
    toast(ok ? "Log copied to clipboard" : "Copy failed", ok ? "ok" : "err");
  };

  // ---------- output drawer (F4) ----------
  function getSelectedOutputs() {
    return $$("#output-list .out-check:checked").map((cb) => cb.value);
  }

  function dateGroup(mtime) {
    const d = new Date(mtime * 1000);
    const now = new Date();
    const same = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
    if (same(d, now)) return "Today";
    const y = new Date(now); y.setDate(now.getDate() - 1);
    if (same(d, y)) return "Yesterday";
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  async function refreshOutputs(reset = true) {
    const list = $("#output-list");
    if (reset) {
      state.outputs = { items: [], total: 0, offset: 0, loading: false };
      list.innerHTML = `<div class="muted small">Loading…</div>`;
    }
    if (state.outputs.loading) return;
    state.outputs.loading = true;
    try {
      const params = new URLSearchParams({
        limit: String(PAGE_SIZE), offset: String(state.outputs.offset),
        sort: state.outputSort,
      });
      if (state.outputQuery) params.set("q", state.outputQuery);
      const data = await fetch(`/api/outputs?${params}`).then((r) => r.json());
      const items = Array.isArray(data) ? data : (data.items || []);
      state.outputs.total = Array.isArray(data) ? items.length : (data.total || 0);
      if (reset) {
        state.outputs.items = items;
        list.innerHTML = "";
      } else {
        state.outputs.items = state.outputs.items.concat(items);
      }
      state.outputs.offset = state.outputs.items.length;
      renderOutputs(reset);
    } catch {
      if (reset) list.innerHTML = `<div class="muted small">Failed to load.</div>`;
    } finally {
      state.outputs.loading = false;
    }
  }

  function renderOutputs(append = false) {
    const list = $("#output-list");
    if (!append) list.innerHTML = "";
    $("#output-count").textContent = state.outputs.total ? `(${state.outputs.total})` : "";
    $("#btn-output-more").classList.toggle(
      "hidden", state.outputs.items.length >= state.outputs.total);
    if (!state.outputs.items.length) {
      list.innerHTML = `<div class="muted small">${state.outputQuery ? "No clips match that search." : "No clips yet."}</div>`;
      return;
    }
    const limit = effectiveTargetMb(state.config || {}) * 1_000_000;
    let lastGroup = null;
    for (const it of state.outputs.items) {
      const group = dateGroup(it.mtime);
      if (group !== lastGroup) {
        const h = document.createElement("div");
        h.className = "out-group";
        h.textContent = group;
        list.appendChild(h);
        lastGroup = group;
      }
      const over = limit > 0 && it.size > limit;
      const row = document.createElement("div");
      row.className = "out-row has-check" + (over ? " over-limit" : "");
      row.innerHTML = `
        <input type="checkbox" class="out-check" value="${escapeHtml(it.filename)}" aria-label="Select ${escapeHtml(it.display_name)}">
        <div class="out-thumb" title="Click to play">
          <img loading="lazy" decoding="async" alt="" src="/api/output-thumb/${encodeURIComponent(it.filename)}">
        </div>
        <div class="out-meta">
          <div class="out-name" title="${escapeHtml(it.filename)}">${escapeHtml(it.display_name)}</div>
          <div class="muted small out-size">${fmtSize(it.size)}${over ? " (above current cap)" : ""}</div>
        </div>
        <div class="out-actions">
          <a class="btn ghost" href="/api/output/${encodeURIComponent(it.filename)}" download>Download</a>
          <button type="button" class="btn ghost" data-send="${escapeHtml(it.filename)}">Send</button>
          <button type="button" class="btn ghost" data-rename="${escapeHtml(it.filename)}" title="Rename">Rename</button>
          <button type="button" class="btn ghost icon" data-del="${escapeHtml(it.filename)}" title="Delete" aria-label="Delete"><svg class="ic" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
        </div>
      `;
      row.querySelector(".out-thumb").onclick = (ev) => {
        const box = ev.currentTarget;
        box.onclick = null;
        box.innerHTML = `<video controls autoplay preload="metadata" src="/api/output/${encodeURIComponent(it.filename)}"></video>`;
      };
      list.appendChild(row);
    }
    list.querySelectorAll("[data-send]").forEach((b) => {
      b.onclick = () => promptSend(b.dataset.send, lookupCaption(b.dataset.send));
    });
    list.querySelectorAll("[data-rename]").forEach((b) => {
      b.onclick = async () => {
        const cur = state.outputs.items.find((x) => x.filename === b.dataset.rename);
        const name = window.prompt("Display name for this clip", cur?.display_name || b.dataset.rename);
        if (name == null) return;
        try {
          const r = await apiFetch(`/api/output/${encodeURIComponent(b.dataset.rename)}/meta`, {
            method: "PATCH", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ display_name: name }),
          }).then((x) => x.json());
          if (r.error) throw new Error(r.error);
          toast("Renamed", "ok");
          refreshOutputs(true);
        } catch (e) { toast(`Rename failed: ${e.message}`, "err"); }
      };
    });
    list.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = async () => {
        if (!await confirmAction(`Delete ${b.dataset.del}?`, "Delete clip")) return;
        await apiFetch(`/api/output/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" });
        refreshOutputs(true);
      };
    });
  }

  function lookupCaption(filename) {
    for (const j of state.jobs) {
      if (j.captions && j.captions[filename]) return j.captions[filename];
    }
    const it = state.outputs.items.find((x) => x.filename === filename);
    return it?.caption || "";
  }

  $("#btn-outputs").onclick = () => {
    refreshOutputs(true);
    $("#output-drawer").classList.toggle("show");
  };
  $("#output-sort").value = state.outputSort;
  $("#output-sort").onchange = () => {
    state.outputSort = $("#output-sort").value;
    localStorage.setItem("clipOutputSort", state.outputSort);
    refreshOutputs(true);
  };
  let searchTimer = null;
  $("#output-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    const q = e.target.value.trim();
    searchTimer = setTimeout(() => {
      state.outputQuery = q;
      refreshOutputs(true);
    }, 200);
  });
  $("#btn-output-more").onclick = () => refreshOutputs(false);

  $("#btn-delete-all").onclick = async () => {
    const total = state.outputs.total || 0;
    if (!total) { toast("Nothing to delete", "info"); return; }
    if (!await confirmAction(`Delete all ${total} output clip(s)? This cannot be undone.`, "Delete all")) return;
    const r = await apiFetch("/api/outputs", { method: "DELETE" }).then((x) => x.json()).catch(() => ({}));
    if (r.deleted != null) toast(`Deleted ${r.deleted} clip(s)`, "ok");
    refreshOutputs(true);
  };

  $("#btn-clear-uploads").onclick = async () => {
    if (!await confirmAction("Delete all retained source uploads? Queued clips will stop working.", "Clear uploads")) return;
    try {
      const r = await apiFetch("/api/uploads", { method: "DELETE" }).then((x) => x.json());
      toast(`Deleted ${r.deleted || 0} upload(s)`, "ok");
    } catch { toast("Could not clear uploads", "err"); }
  };

  // ---------- docs ----------
  let docsLoaded = false;
  async function openDocs() {
    openModal("docs-modal");
    if (docsLoaded) return;
    const el = $("#docs-content");
    try {
      const md = await fetch("/static/docs.md").then((r) => r.text());
      el.innerHTML = renderMarkdown(md);
      docsLoaded = true;
    } catch {
      el.innerHTML = `<p class="muted">Could not load documentation.</p>`;
    }
  }
  $("#btn-docs").onclick = () => openDocs();

  // Minimal markdown renderer — headings, bold, inline code, fenced code,
  // unordered lists, horizontal rules. No external library / CDN (offline app).
  function renderMarkdown(md) {
    const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
    const inline = (s) => esc(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    const lines = md.replace(/\r\n/g, "\n").split("\n");
    let html = "", inCode = false, code = [], listOpen = false, buf = null;
    const flush = () => {
      if (!buf) return;
      html += buf.type === "p" ? `<p>${inline(buf.text)}</p>` : `<li>${inline(buf.text)}</li>`;
      buf = null;
    };
    const closeList = () => { if (listOpen) { html += "</ul>"; listOpen = false; } };
    for (const line of lines) {
      if (line.trim().startsWith("```")) {
        flush();
        if (inCode) { html += `<pre><code>${esc(code.join("\n"))}</code></pre>`; code = []; inCode = false; }
        else { closeList(); inCode = true; }
        continue;
      }
      if (inCode) { code.push(line); continue; }
      const t = line.trim();
      if (t === "") { flush(); closeList(); continue; }
      if (/^#{1,3}\s/.test(t)) {
        flush(); closeList();
        const lvl = t.match(/^#+/)[0].length;
        html += `<h${lvl}>${inline(t.replace(/^#+\s/, ""))}</h${lvl}>`;
        continue;
      }
      if (/^---+$/.test(t)) { flush(); closeList(); html += "<hr>"; continue; }
      if (/^-\s+/.test(t)) {
        flush();
        if (!listOpen) { html += "<ul>"; listOpen = true; }
        buf = { type: "li", text: t.replace(/^-\s+/, "") };
        continue;
      }
      if (/^\s/.test(line) && buf) { buf.text += " " + t; continue; }
      if (buf && buf.type === "p") { buf.text += " " + t; continue; }
      flush(); closeList();
      buf = { type: "p", text: t };
    }
    flush(); closeList();
    if (inCode) html += `<pre><code>${esc(code.join("\n"))}</code></pre>`;
    return html;
  }

  // ---------- settings ----------
  async function loadConfig() {
    try {
      state.config = await fetch("/api/config").then((r) => r.json());
    } catch {
      toast("Could not load settings - using defaults", "err");
      return;
    }
    fillSettingsForm(state.config);
    state.editing?._ctl?.refresh();
    state.editing && queuePrediction(state.editing);
  }

  async function loadCapabilities() {
    try {
      const caps = await fetch("/api/capabilities").then((r) => r.json());
      state.caps = caps;
      applyCapabilities(caps);
    } catch { /* non-fatal */ }
  }

  const HW_ENCODERS = {
    amd: ["hevc_amf", "h264_amf", "av1_amf"],
    nvidia: ["hevc_nvenc", "h264_nvenc", "av1_nvenc"],
    intel: ["hevc_qsv", "h264_qsv", "av1_qsv"],
  };
  function applyCapabilities(caps) {
    if (!caps) return;
    const encoders = caps.encoders || caps;
    // Until the background probe reports, keep every option enabled - the
    // retry ladder covers a wrong guess, and disabling options would be a lie.
    if (caps.status && caps.status !== "ready") return;
    const sel = $("#settings-modal [name=hardware]");
    for (const brand of ["amd", "nvidia", "intel"]) {
      const opt = sel.querySelector(`option[value="${brand}"]`);
      if (!opt) continue;
      const have = HW_ENCODERS[brand].some((e) => encoders[e]);
      opt.disabled = !have;
      const base = opt.textContent.replace(/ \(not detected\)$/, "");
      opt.textContent = have ? base : `${base} (not detected)`;
    }
    const cur = sel.querySelector(`option[value="${sel.value}"]`);
    if (cur && cur.disabled) sel.value = "auto";
  }

  function validateSettingsVals(vals) {
    const warns = [];
    if (vals.container === "webm" && !["auto", "av1"].includes(vals.codec)) {
      warns.push("WebM only supports AV1. Switch codec to AV1 or use MP4/MKV.");
    }
    return warns;
  }

  function updateSettingsUI() {
    const m = $("#settings-modal");
    if (!m.classList.contains("show") && !state.config) return;
    const vals = {
      hardware: m.querySelector("[name=hardware]").value,
      codec: m.querySelector("[name=codec]").value,
      container: m.querySelector("[name=container]").value,
      targetSizeMb: Number(m.querySelector("[name=targetSizeMb]").value) || 0,
      discordTier: m.querySelector("[name=discordTier]").value,
      encodeSpeed: m.querySelector("[name=encodeSpeed]").value,
      frameAccurateCutMode: m.querySelector("[name=frameAccurateCutMode]").value,
      twoPass: m.querySelector("[name=twoPass]").checked,
    };
    const eff = effectiveTargetMb(vals);
    const codec = CODEC_LABELS_UI[vals.codec] || vals.codec;
    const cont = (vals.container || "").toUpperCase();
    const hw = HW_LABELS_UI[vals.hardware] || vals.hardware;
    const tierNote = DISCORD_TIERS[vals.discordTier] ? "Size preset applied" : "";
    m.querySelector("[name=targetSizeMb]").disabled = !!tierNote;
    const cut = { auto: "exact for short cuts", always: "always exact", never: "always fast" }[vals.frameAccurateCutMode] || "";
    $("#settings-summary").innerHTML =
      `<strong>Effective output:</strong> ${codec} · ${cont} · ${hw} · ` +
      (eff > 0 ? `${eff} MB cap` : "no size cap (CRF)") +
      (tierNote ? ` <span class="muted small">(${tierNote})</span>` : "") +
      (cut ? ` · cuts ${cut}` : "");
    const warns = validateSettingsVals(vals);
    const wEl = $("#settings-warnings");
    if (warns.length) {
      wEl.textContent = warns.join(" ");
      wEl.classList.remove("hidden");
    } else {
      wEl.classList.add("hidden");
      wEl.textContent = "";
    }
  }

  function fillSettingsForm(c) {
    const m = $("#settings-modal");
    m.querySelector("[name=hardware]").value = c.hardware || "auto";
    m.querySelector("[name=codec]").value = c.codec || "h264";
    m.querySelector("[name=container]").value = c.container || "mp4";
    m.querySelector("[name=targetSizeMb]").value = c.targetSizeMb ?? 25;
    m.querySelector("[name=discordTier]").value = c.discordTier ?? "free";
    m.querySelector("[name=hwaccelDecode]").checked = c.hwaccelDecode !== false;
    m.querySelector("[name=crfMaxrateMultiplier]").value = c.crfMaxrateMultiplier ?? 2.0;
    const vib = m.querySelector("[name=vibrance]");
    vib.value = Math.round((c.vibrance ?? 1.0) * 100);
    $("#vibrance-label").textContent = `${vib.value}%`;
    m.querySelector("[name=stretch]").checked = !!c.stretch;
    m.querySelector("[name=ffmpegPath]").value = c.ffmpegPath || "";
    m.querySelector("[name=outputHeight]").value = c.outputHeight ?? "auto";
    m.querySelector("[name=encoderQualityMode]").value =
      c.encoderQualityMode === "software_always" ? "software_always" : "auto";
    m.querySelector("[name=encodeSpeed]").value = c.encodeSpeed ?? "quality";
    m.querySelector("[name=denoiseStrength]").value = c.denoiseStrength ?? "light";
    m.querySelector("[name=twoPass]").checked = c.twoPass !== false;
    m.querySelector("[name=tenBit]").checked = !!c.tenBit;
    m.querySelector("[name=lowBitrateDenoise]").checked = c.lowBitrateDenoise !== false;
    m.querySelector("[name=fpsMode]").value = c.fpsMode ?? "auto";
    m.querySelector("[name=fpsCustom]").value = c.fpsCustom ?? 48;
    toggleFpsCustom();
    m.querySelector("[name=hdrToneMap]").checked = c.hdrToneMap !== false;
    m.querySelector("[name=frameAccurateCutMode]").value = c.frameAccurateCutMode ?? "auto";
    m.querySelector("[name=audioBitrateMode]").value = String(c.audioBitrateMode ?? "auto");
    m.querySelector("[name=audioCodec]").value = c.audioCodec ?? "aac";
    m.querySelector("[name=normalizeAudio]").checked = c.normalizeAudio !== false;
    const vb = c.volumeBoost ?? "none";
    const vbPreset = ["none", "low", "medium", "high"].includes(String(vb));
    m.querySelector("[name=volumeBoost]").value = vbPreset ? String(vb) : "custom";
    m.querySelector("[name=volumeBoostDb]").value = vbPreset ? 6 : Number(vb) || 6;
    toggleVolumeCustom();
    m.querySelector("[name=maxConcurrentJobs]").value = c.maxConcurrentJobs ?? 2;
    m.querySelector("[name=doneAction]").value = c.doneAction ?? "process";
    m.querySelector("[name=cleanupDays]").value = c.cleanupDays ?? 14;
    m.querySelector("[name=retainUploadsDays]").value = c.retainUploadsDays ?? 2;
    m.querySelector("[name=updateCheck]").checked = c.updateCheck !== false;
    m.querySelector("[name=autoRetryOnDiscordReject]").checked = !!c.autoRetryOnDiscordReject;
    m.querySelector("[name=discordMode]").value = c.discordMode || "webhook";
    m.querySelector("[name=discordWebhook]").value = c.discordWebhook || "";
    m.querySelector("[name=discordChannelId]").value = c.discordChannelId || "";
    m.querySelector("[name=discordTokenPrefix]").value = c.discordTokenPrefix || "";
    m.querySelector("[name=discordToken]").value = c.discordToken ? "••••••••" : "";
    toggleDiscordMode();
    if (state.caps) applyCapabilities(state.caps);
    applySettingsSearch($("#settings-search")?.value || "");
    updateSettingsUI();
  }

  function readSettingsForm() {
    const m = $("#settings-modal");
    const abm = m.querySelector("[name=audioBitrateMode]").value;
    return {
      hardware: m.querySelector("[name=hardware]").value,
      codec: m.querySelector("[name=codec]").value,
      container: m.querySelector("[name=container]").value,
      targetSizeMb: Number(m.querySelector("[name=targetSizeMb]").value) || 0,
      hwaccelDecode: m.querySelector("[name=hwaccelDecode]").checked,
      crfMaxrateMultiplier: Number(m.querySelector("[name=crfMaxrateMultiplier]").value) || 2.0,
      vibrance: Number(m.querySelector("[name=vibrance]").value) / 100,
      stretch: m.querySelector("[name=stretch]").checked,
      ffmpegPath: m.querySelector("[name=ffmpegPath]").value,
      outputHeight: m.querySelector("[name=outputHeight]").value,
      encoderQualityMode: m.querySelector("[name=encoderQualityMode]").value,
      encodeSpeed: m.querySelector("[name=encodeSpeed]").value,
      denoiseStrength: m.querySelector("[name=denoiseStrength]").value,
      twoPass: m.querySelector("[name=twoPass]").checked,
      tenBit: m.querySelector("[name=tenBit]").checked,
      lowBitrateDenoise: m.querySelector("[name=lowBitrateDenoise]").checked,
      fpsMode: m.querySelector("[name=fpsMode]").value,
      fpsCustom: Number(m.querySelector("[name=fpsCustom]").value) || 48,
      hdrToneMap: m.querySelector("[name=hdrToneMap]").checked,
      frameAccurateCutMode: m.querySelector("[name=frameAccurateCutMode]").value,
      audioBitrateMode: abm === "auto" ? "auto" : Number(abm),
      audioCodec: m.querySelector("[name=audioCodec]").value,
      normalizeAudio: m.querySelector("[name=normalizeAudio]").checked,
      volumeBoost: m.querySelector("[name=volumeBoost]").value === "custom"
        ? (Number(m.querySelector("[name=volumeBoostDb]").value) || 0)
        : m.querySelector("[name=volumeBoost]").value,
      maxConcurrentJobs: Number(m.querySelector("[name=maxConcurrentJobs]").value) || 2,
      doneAction: m.querySelector("[name=doneAction]").value,
      cleanupDays: Number(m.querySelector("[name=cleanupDays]").value) || 0,
      retainUploadsDays: Number(m.querySelector("[name=retainUploadsDays]").value) || 0,
      updateCheck: m.querySelector("[name=updateCheck]").checked,
      discordTier: m.querySelector("[name=discordTier]").value,
      autoRetryOnDiscordReject: m.querySelector("[name=autoRetryOnDiscordReject]").checked,
      discordMode: m.querySelector("[name=discordMode]").value,
      discordWebhook: m.querySelector("[name=discordWebhook]").value,
      discordChannelId: m.querySelector("[name=discordChannelId]").value,
      discordTokenPrefix: m.querySelector("[name=discordTokenPrefix]").value,
      discordToken: m.querySelector("[name=discordToken]").value,
    };
  }

  function toggleDiscordMode() {
    const mode = $("#settings-modal [name=discordMode]").value;
    $$(".webhook-only").forEach((el) => (el.style.display = mode === "webhook" ? "" : "none"));
    $$(".token-only").forEach((el) => (el.style.display = mode === "token" ? "" : "none"));
  }
  function toggleFpsCustom() {
    const custom = $("#settings-modal [name=fpsMode]").value === "custom";
    $("#fps-custom-wrap").style.display = custom ? "" : "none";
  }
  function toggleVolumeCustom() {
    const custom = $("#settings-modal [name=volumeBoost]").value === "custom";
    $("#volume-custom-wrap").style.display = custom ? "" : "none";
  }

  $("#btn-settings").onclick = () => { openModal("settings-modal"); updateSettingsUI(); };
  $("#settings-modal").addEventListener("input", (e) => {
    if (e.target.matches("select, input")) updateSettingsUI();
  });
  $("#settings-modal").addEventListener("change", (e) => {
    if (e.target.matches("select, input")) updateSettingsUI();
  });
  $("#settings-modal [name=discordMode]").addEventListener("change", toggleDiscordMode);
  $("#settings-modal [name=fpsMode]").addEventListener("change", toggleFpsCustom);
  $("#settings-modal [name=volumeBoost]").addEventListener("change", toggleVolumeCustom);
  $("#settings-modal [name=vibrance]").addEventListener("input", (e) => {
    $("#vibrance-label").textContent = `${e.target.value}%`;
  });

  // S1: search across every control in the advanced section.
  function applySettingsSearch(q) {
    const query = (q || "").trim().toLowerCase();
    const adv = $("#advanced-settings");
    // Only Advanced is filtered; the essentials always stay visible.
    for (const label of $$("#advanced-settings .grid-2 > label")) {
      const name = label.querySelector("[name]")?.getAttribute("name") || "";
      const text = label.textContent.toLowerCase();
      const show = !query || text.includes(query) || name.toLowerCase().includes(query);
      label.classList.toggle("search-hidden", !show);
    }
    // group headings follow their labels
    $$("#advanced-settings .adv-group").forEach((h) => {
      let n = h.nextElementSibling;
      let any = false;
      while (n && !n.classList.contains("adv-group")) {
        if (n.classList?.contains("grid-2") && n.querySelector("label:not(.search-hidden)")) any = true;
        n = n.nextElementSibling;
      }
      h.classList.toggle("search-hidden", !any);
    });
    if (query) adv.open = true;
  }
  $("#settings-search").addEventListener("input", (e) => applySettingsSearch(e.target.value));

  // remember whether Advanced was open
  const advEl = $("#advanced-settings");
  if (localStorage.getItem("clipAdvancedOpen") === "1") advEl.open = true;
  advEl.addEventListener("toggle", () => {
    localStorage.setItem("clipAdvancedOpen", advEl.open ? "1" : "0");
  });

  $$("[data-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const field = $(`#settings-modal [name="${btn.dataset.copy}"]`);
      const value = field ? field.value : "";
      if (!value || value.includes("••••••••")) {
        toast("Masked or empty value - enter it first if you want to copy it", "err");
        return;
      }
      const ok = await copyText(value);
      toast(ok ? "Copied to clipboard" : "Nothing to copy", ok ? "ok" : "err");
    });
  });

  function applyPreset(name, values) {
    const m = $("#settings-modal");
    for (const [k, v] of Object.entries(values)) {
      const el = m.querySelector(`[name="${k}"]`);
      if (!el) continue;
      if (el.type === "checkbox") el.checked = !!v;
      else el.value = v;
    }
    toggleDiscordMode();
    toggleFpsCustom();
    toggleVolumeCustom();
    $("#vibrance-label").textContent = `${m.querySelector("[name=vibrance]").value}%`;
    updateSettingsUI();
    toast(`${name} preset applied — review and Save`, "ok");
  }

  const PRESET_EXCLUDED = ["hardware", "ffmpegPath", "discordToken", "discordWebhook",
                           "discordTokenPrefix", "discordChannelId"];

  async function loadCustomPresets() {
    try {
      const data = await fetch("/api/custom-presets").then((r) => r.json());
      renderCustomPresets(data.presets || {});
    } catch {
      renderCustomPresets({});
    }
  }

  function renderCustomPresets(presets) {
    const el = $("#custom-presets");
    el.innerHTML = "";
    const names = Object.keys(presets);
    if (!names.length) return;
    const label = document.createElement("span");
    label.className = "custom-presets-label";
    label.textContent = "My presets:";
    el.appendChild(label);
    for (const name of names) {
      const chip = document.createElement("button");
      chip.className = "custom-chip";
      chip.type = "button";
      chip.title = `Apply "${name}" — review, then Save`;
      const labelSpan = document.createElement("span");
      labelSpan.textContent = name;
      const del = document.createElement("span");
      del.className = "chip-del";
      del.title = `Delete preset "${name}"`;
      del.setAttribute("role", "button");
      del.setAttribute("aria-label", `Delete ${name}`);
      del.innerHTML = IC_X_SMALL;
      del.addEventListener("click", async (e) => {
        e.stopPropagation();
        const ok = await confirmAction(`Delete preset "${name}"?`, "Delete preset");
        if (!ok) return;
        try {
          const r = await apiFetch(`/api/custom-presets/${encodeURIComponent(name)}`, { method: "DELETE" });
          if (!r.ok) throw new Error("delete failed");
          toast(`Preset "${name}" deleted`, "ok");
        } catch {
          toast("Could not delete preset — is the server running?", "err");
        }
        loadCustomPresets();
      });
      chip.appendChild(labelSpan);
      chip.appendChild(del);
      chip.addEventListener("click", () => applyPreset(name, presets[name]));
      el.appendChild(chip);
    }
  }

  $("#btn-save-preset").onclick = () => {
    $("#new-preset-name").value = "";
    openModal("save-preset-modal");
    $("#new-preset-name").focus();
  };
  $("#btn-save-preset-confirm").onclick = async () => {
    const name = $("#new-preset-name").value.trim();
    if (!name) {
      toast("Enter a preset name", "err");
      $("#new-preset-name").focus();
      return;
    }
    const values = readSettingsForm();
    for (const k of PRESET_EXCLUDED) delete values[k];
    let r;
    try {
      r = await apiFetch("/api/custom-presets", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, values }),
      }).then((x) => x.json());
    } catch {
      toast("Could not reach the server - preset not saved", "err");
      return;
    }
    if (r.ok) {
      closeModal("save-preset-modal");
      toast(`Preset "${name}" saved`, "ok");
      loadCustomPresets();
    } else {
      toast(`Save failed: ${r.error || "unknown"}`, "err");
    }
  };
  $("#new-preset-name").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); $("#btn-save-preset-confirm").click(); }
  });

  // Recommended settings from VMAF tests on 1440p60 game clips: AV1 10-bit,
  // source resolution (downscaling looks soft), auto frame rate, no denoise.
  const discordBase = {
    codec: "av1", container: "mp4", targetSizeMb: 20, discordTier: "custom",
    outputHeight: "source", twoPass: true, tenBit: true, lowBitrateDenoise: false,
    denoiseStrength: "light", fpsMode: "auto", fpsCustom: 48,
    hdrToneMap: true, hwaccelDecode: true, normalizeAudio: true,
    frameAccurateCut: false, frameAccurateCutMode: "always", stretch: true,
    audioBitrateMode: "auto", audioCodec: "aac",
  };
  const DISCORD_PRESETS = {
    smart: { ...discordBase, encoderQualityMode: "auto", encodeSpeed: "quality" },
    // the one CPU preset: slower, but the most quality per MB
    best: { ...discordBase, encoderQualityMode: "software_always", encodeSpeed: "quality" },
    fast: { ...discordBase, encoderQualityMode: "auto", encodeSpeed: "balanced" },
  };
  $("#btn-preset-smart").onclick = () => applyPreset("20 MB Smart", DISCORD_PRESETS.smart);
  $("#btn-preset-best").onclick = () => applyPreset("20 MB Best Quality", DISCORD_PRESETS.best);
  $("#btn-preset-speed").onclick = () => applyPreset("20 MB Fast", DISCORD_PRESETS.fast);

  $("#btn-preset-quality").onclick = () => applyPreset("Max quality", {
    codec: "av1", container: "mp4", outputHeight: "source",
    encoderQualityMode: "auto", encodeSpeed: "quality",
    twoPass: true, tenBit: true, lowBitrateDenoise: false,
    denoiseStrength: "light", fpsMode: "source", hdrToneMap: true,
    hwaccelDecode: true, normalizeAudio: true, frameAccurateCut: false,
    frameAccurateCutMode: "auto",
    audioBitrateMode: "192", audioCodec: "aac",
  });

  $("#btn-save-settings").onclick = async () => {
    const body = readSettingsForm();
    let r;
    try {
      r = await apiFetch("/api/config", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }).then((x) => x.json());
    } catch {
      toast("Could not reach the server - settings not saved", "err");
      return;
    }
    if (r.ok) {
      toast("Settings saved", "ok");
      closeModal("settings-modal");
      await loadConfig();
      await loadHealth(true);
    } else {
      toast(`Save failed: ${r.error || "unknown"}`, "err");
    }
  };

  // ---------- keyboard ----------
  function isTyping(e) {
    const tag = (e.target.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target.isContentEditable;
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (state.confirmResolve) {
        state.confirmResolve(false);
        state.confirmResolve = null;
        closeModal("confirm-modal");
        return;
      }
      let closed = false;
      $$(".modal.show").forEach((m) => { closeModal(m.id); closed = true; });
      const drawer = $("#output-drawer");
      if (!closed && drawer.classList.contains("show")) drawer.classList.remove("show");
      return;
    }
    // S3: keep Tab inside the open dialog.
    if (e.key === "Tab") {
      const modal = visibleModal();
      if (!modal) return;
      const focusable = $$(FOCUSABLE, modal).filter((el) => el.offsetParent !== null);
      if (!focusable.length) { e.preventDefault(); modal.focus(); return; }
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      if ($("#send-modal").classList.contains("show")) {
        e.preventDefault(); $("#btn-send-confirm").click(); return;
      }
      if (state.editing && !$(".modal.show")) {
        e.preventDefault();
        document.activeElement?.blur();
        doneClip(state.editing);
      }
      return;
    }
    // E3: undo / redo segment edits
    if ((e.ctrlKey || e.metaKey) && !$(".modal.show") && !isTyping(e)) {
      const k = e.key.toLowerCase();
      if (k === "z") {
        e.preventDefault();
        if (e.shiftKey) state.editing?._ctl?.redo(); else state.editing?._ctl?.undo();
        return;
      }
      if (k === "y") {
        e.preventDefault(); state.editing?._ctl?.redo(); return;
      }
    }
    if (isTyping(e)) return;
    if ($(".modal.show")) return;
    const fc = state.editing;
    if (!fc || !fc._ctl) return;
    const tag = (e.target.tagName || "").toUpperCase();
    if (e.key === " " && tag !== "BUTTON" && tag !== "VIDEO") { e.preventDefault(); fc._ctl.playPause(); }
    else if (e.key === "ArrowLeft" && e.altKey) {
      e.preventDefault();
      const step = (e.shiftKey ? -10 : -1) * fc._ctl.cutFrame;
      fc._ctl.moveActive(step, e.shiftKey);
    }
    else if (e.key === "ArrowRight" && e.altKey) {
      e.preventDefault();
      const step = (e.shiftKey ? 10 : 1) * fc._ctl.cutFrame;
      fc._ctl.moveActive(step, e.shiftKey);
    }
    else if (e.key === "ArrowLeft") { e.preventDefault(); e.shiftKey ? fc._ctl.stepSec(-1) : fc._ctl.step(-1); }
    else if (e.key === "ArrowRight") { e.preventDefault(); e.shiftKey ? fc._ctl.stepSec(1) : fc._ctl.step(1); }
    else if (e.key === "i" || e.key === "I") { e.preventDefault(); fc._ctl.setIn(); }
    else if (e.key === "o" || e.key === "O") { e.preventDefault(); fc._ctl.setOut(); }
    else if (e.key === "+") { e.preventDefault(); fc._ctl.addSegment(); }
  });

  // ---------- init ----------
  async function loadVersion() {
    const el = $("#app-version");
    if (el) el.textContent = APP_VERSION ? `v${APP_VERSION}` : "";
    try {
      const v = await fetch("/api/version").then((r) => r.json());
      if (v.update_available && el) {
        el.textContent = `v${v.version} → ${v.latest} available`;
        el.title = "A newer release is available";
      }
    } catch { /* offline is fine */ }
  }

  async function hydrateJobs() {
    try {
      const data = await fetch("/api/jobs").then((r) => r.json());
      const known = new Set(state.jobs.map((j) => j.id));
      for (const j of (data.jobs || [])) {
        if (known.has(j.id)) continue;
        const finished = j.status === "done" || j.status === "cancelled";
        state.jobs.push({
          ...j,
          restored: true,
          startedAt: j.created ? j.created * 1000 : Date.now(),
          autoSend: false, sent: true,
          _hydratedFinished: finished,
        });
      }
      state.jobs.sort((a, b) => (b.created || 0) - (a.created || 0));
      renderProcessing();
      if (state.jobs.some((j) => j.status === "running" || j.status === "queued")) {
        ensureJobPolling();
      }
    } catch { /* non-fatal */ }
  }

  loadConfig();
  loadCapabilities();
  loadCustomPresets();
  refreshOutputs(true);
  renderQueue();
  renderEditorSlot();
  loadHealth();
  hydrateJobs();
  loadVersion();
  updateChrome();
})();
