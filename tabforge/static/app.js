/* TabForge 本地吉他谱识别、校对与试听前端逻辑 */

(() => {
  "use strict";

  const STRING_NAMES = ["1弦 e", "2弦 B", "3弦 G", "4弦 D", "5弦 A", "6弦 E", "7弦 B", "8弦 F#"];
  const DURATION_OPTIONS = [
    [1, "全音"],
    [2, "二分"],
    [4, "四分"],
    [8, "八分"],
    [16, "十六"],
    [32, "三二"],
  ];
  const STRUM_OPTIONS = [
    ["none", "无扫弦"],
    ["down", "↓ 下扫"],
    ["up", "↑ 上扫"],
    ["arpeggio_down", "↓ 琶音"],
    ["arpeggio_up", "↑ 琶音"],
  ];
  const VLM_PRESETS = {
    ollama: { base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5vl:7b", api_key: "" },
    dashscope: { base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-vl-max" },
    siliconflow: { base_url: "https://api.siliconflow.cn/v1", model: "Qwen/Qwen2.5-VL-72B-Instruct" },
    openai: { base_url: "https://api.openai.com/v1", model: "gpt-4o" },
  };

  const state = {
    sessionId: null,
    files: [],
    pages: [],
    score: null,
    summary: null,
    settings: null,
    activeBar: 0,
    selectedNote: null, // { beatIdx, string }
    detectedModels: [],
    dirty: false,
    alphaApi: null,
    playerReady: false,
    isPlaying: false,
    playingBar: -1,
    pollTimer: null,
    recognizing: false,
    saveTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  const els = {
    metaBar: $("metaBar"),
    metaTitle: $("metaTitle"),
    metaArtist: $("metaArtist"),
    metaTempo: $("metaTempo"),
    metaCapo: $("metaCapo"),
    metaKey: $("metaKey"),
    exportGroup: $("exportGroup"),
    btnOpenLogs: $("btnOpenLogs"),
    btnOpenSettings: $("btnOpenSettings"),
    btnLoadDemo: $("btnLoadDemo"),
    btnImportJson: $("btnImportJson"),
    jsonFileInput: $("jsonFileInput"),
    btnEmptyDemo: $("btnEmptyDemo"),
    btnEmptyUpload: $("btnEmptyUpload"),
    dropzone: $("dropzone"),
    fileInput: $("fileInput"),
    fileQueueWrap: $("fileQueueWrap"),
    fileQueueCount: $("fileQueueCount"),
    fileQueue: $("fileQueue"),
    btnAddMore: $("btnAddMore"),
    btnClearSession: $("btnClearSession"),
    selTabStyle: $("selTabStyle"),
    selEngineMode: $("selEngineMode"),
    vlmInlineStatus: $("vlmInlineStatus"),
    btnRecognize: $("btnRecognize"),
    issuesPanel: $("issuesPanel"),
    issuesBadge: $("issuesBadge"),
    summaryStats: $("summaryStats"),
    issueList: $("issueList"),
    healthStatus: $("healthStatus"),
    emptyState: $("emptyState"),
    workbench: $("workbench"),
    btnPlayPause: $("btnPlayPause"),
    btnStop: $("btnStop"),
    selPlaybackSpeed: $("selPlaybackSpeed"),
    selStaveProfile: $("selStaveProfile"),
    chkMetronome: $("chkMetronome"),
    playerStatus: $("playerStatus"),
    btnSaveRefresh: $("btnSaveRefresh"),
    btnClearScore: $("btnClearScore"),
    splitContainer: $("splitContainer"),
    popScoreHost: $("popScoreHost"),
    alphaTabHost: $("alphaTabHost"),
    btnPrevBar: $("btnPrevBar"),
    btnNextBar: $("btnNextBar"),
    barPills: $("barPills"),
    btnAddBar: $("btnAddBar"),
    btnDeleteBar: $("btnDeleteBar"),
    sliceTitle: $("sliceTitle"),
    btnViewFullPage: $("btnViewFullPage"),
    btnReviewBarVlm: $("btnReviewBarVlm"),
    barSliceImg: $("barSliceImg"),
    sliceEmpty: $("sliceEmpty"),
    barWarningsBox: $("barWarningsBox"),
    beatTally: $("beatTally"),
    selBarMeter: $("selBarMeter"),
    inpBarSection: $("inpBarSection"),
    btnAddBeat: $("btnAddBeat"),
    matrixHead: $("matrixHead"),
    matrixBody: $("matrixBody"),
    matrixFoot: $("matrixFoot"),
    activeNoteLabel: $("activeNoteLabel"),
    techButtons: $("techButtons"),
    settingsModal: $("settingsModal"),
    btnCloseSettings: $("btnCloseSettings"),
    btnCancelSettings: $("btnCancelSettings"),
    btnSaveSettings: $("btnSaveSettings"),
    btnTestVlm: $("btnTestVlm"),
    btnDetectModels: $("btnDetectModels"),
    vlmBaseUrl: $("vlmBaseUrl"),
    vlmApiKey: $("vlmApiKey"),
    vlmModelSelect: $("vlmModelSelect"),
    vlmModelCustom: $("vlmModelCustom"),
    vlmTimeout: $("vlmTimeout"),
    vlmTestResult: $("vlmTestResult"),
    fullPageModal: $("fullPageModal"),
    fullPageTitle: $("fullPageTitle"),
    fullPageImg: $("fullPageImg"),
    btnCloseFullPage: $("btnCloseFullPage"),
    logsModal: $("logsModal"),
    btnCloseLogs: $("btnCloseLogs"),
    btnOkLogs: $("btnOkLogs"),
    btnRefreshLogs: $("btnRefreshLogs"),
    logFilePath: $("logFilePath"),
    logViewer: $("logViewer"),
    toastStack: $("toastStack"),
    busyOverlay: $("busyOverlay"),
    busyText: $("busyText"),
    busyElapsed: $("busyElapsed"),
    progressWrap: $("progressWrap"),
    progressFill: $("progressFill"),
    progressStage: $("progressStage"),
    progressPct: $("progressPct"),
    progressLogs: $("progressLogs"),
    btnCancelRecognize: $("btnCancelRecognize"),
  };

  function toast(message, kind = "") {
    const node = document.createElement("div");
    node.className = "toast" + (kind ? " " + kind : "");
    node.textContent = message;
    els.toastStack.appendChild(node);
    setTimeout(() => node.remove(), 3400);
  }

  function setBusy(visible, message = "正在处理，请稍候…", withProgress = false) {
    els.busyText.textContent = message;
    els.busyOverlay.hidden = !visible;
    els.progressWrap.hidden = !withProgress;
    els.busyElapsed.hidden = !withProgress;
    if (withProgress) {
      els.btnCancelRecognize.disabled = false;
      els.btnCancelRecognize.textContent = "中断识别";
    }
  }

  function updateProgressUi(snap) {
    const pct = Math.max(0, Math.min(100, Number(snap.percent || 0)));
    els.progressFill.style.width = `${pct}%`;
    els.progressPct.textContent = `${pct}%`;
    els.progressStage.textContent = snap.stage_label || "正在识别…";
    const sec = Math.max(0, Math.round(snap.elapsed_sec || 0));
    els.busyElapsed.textContent = `已用时 ${sec}s`;
    const logs = snap.recent_logs || [];
    els.progressLogs.textContent = logs.length ? logs.join("\n") : "正在准备任务…";
    els.progressLogs.scrollTop = els.progressLogs.scrollHeight;
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    if (!resp.ok) {
      let detail = `请求失败（${resp.status}）`;
      try {
        const data = await resp.json();
        if (data && data.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      } catch (_) {}
      throw new Error(detail);
    }
    const ct = resp.headers.get("content-type") || "";
    return ct.includes("application/json") ? resp.json() : resp;
  }

  function formatDurationFraction(dur) {
    let q = (4 / dur.base) * ((dur.tuplet_den || 1) / (dur.tuplet_num || 1));
    if (dur.dots === 1) q *= 1.5;
    if (dur.dots === 2) q *= 1.75;
    return q;
  }

  function barQuarterStats(bar) {
    const expected = (4 * bar.time_numerator) / bar.time_denominator;
    const actual = bar.beats.reduce((sum, b) => sum + formatDurationFraction(b.duration), 0);
    const fmt = (n) => Number(n.toFixed(3)).toString();
    return { expected, actual, mismatch: Math.abs(actual - expected) > 1e-4, text: `${fmt(actual)} / ${fmt(expected)} 拍` };
  }

  function activeTrack() {
    if (!state.score || !state.score.tracks || !state.score.tracks.length) return null;
    return state.score.tracks[0];
  }

  function activeBarObj() {
    const track = activeTrack();
    if (!track || !track.bars.length) return null;
    if (state.activeBar >= track.bars.length) state.activeBar = track.bars.length - 1;
    if (state.activeBar < 0) state.activeBar = 0;
    return track.bars[state.activeBar];
  }

  // ---------- 健康检查与设置 ----------

  async function loadHealthAndSettings() {
    try {
      const health = await apiFetch("/api/health");
      const ocrTxt = health.ocr_available ? "本地 OCR 就绪" : "OCR 降级模板模式";
      const atTxt = health.alphatab_available ? "离线试听就绪" : "缺少 alphaTab";
      els.healthStatus.textContent = `v${health.version} · ${ocrTxt} · ${atTxt}`;
    } catch (err) {
      els.healthStatus.textContent = "无法连接本地服务";
    }

    try {
      state.settings = await apiFetch("/api/settings");
      syncVlmUiFromSettings();
    } catch (err) {
      toast("读取配置失败：" + err.message, "error");
    }
  }

  function populateModelDropdown(models, selectedModel) {
    const unique = [];
    const add = (m) => {
      if (m && !unique.includes(m)) unique.push(m);
    };
    if (selectedModel) add(selectedModel);
    (models || []).forEach(add);

    els.vlmModelSelect.innerHTML = "";
    unique.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      els.vlmModelSelect.appendChild(opt);
    });
    const customOpt = document.createElement("option");
    customOpt.value = "__custom__";
    customOpt.textContent = unique.length ? "手动输入其他模型名…" : "手动输入模型名…";
    els.vlmModelSelect.appendChild(customOpt);

    if (selectedModel && unique.includes(selectedModel)) {
      els.vlmModelSelect.value = selectedModel;
      els.vlmModelCustom.hidden = true;
      els.vlmModelCustom.value = selectedModel;
    } else if (unique.length) {
      els.vlmModelSelect.value = unique[0];
      els.vlmModelCustom.hidden = true;
      els.vlmModelCustom.value = unique[0];
    } else {
      els.vlmModelSelect.value = "__custom__";
      els.vlmModelCustom.hidden = false;
      els.vlmModelCustom.value = selectedModel || "";
    }
  }

  function getSelectedVlmModel() {
    if (els.vlmModelSelect.value === "__custom__") {
      return els.vlmModelCustom.value.trim();
    }
    return els.vlmModelSelect.value.trim();
  }

  function syncVlmUiFromSettings() {
    const vlm = (state.settings && state.settings.vlm) || {};
    els.vlmBaseUrl.value = vlm.base_url || "http://127.0.0.1:11434/v1";
    els.vlmApiKey.value = vlm.api_key || "";
    els.vlmTimeout.value = vlm.timeout_sec || 120;
    populateModelDropdown(state.detectedModels, vlm.model || "qwen2.5vl:7b");
    updateVlmInlineHint();
  }

  function updateVlmInlineHint() {
    const mode = els.selEngineMode.value;
    const vlm = (state.settings && state.settings.vlm) || {};
    if (mode === "cpu") {
      els.vlmInlineStatus.textContent = "本地 CPU 离线运行，文件不上传任何云端";
      els.vlmInlineStatus.classList.remove("active");
    } else {
      const label = mode === "vlm_full" ? "整页视觉识别" : "仅复核异常小节";
      els.vlmInlineStatus.textContent = `${label} · ${vlm.model || "未设模型"} (${vlm.base_url || "未设地址"})`;
      els.vlmInlineStatus.classList.add("active");
    }
  }

  // ---------- 文件上传与队列排序 ----------

  async function handleFilesChosen(fileList) {
    if (!fileList || !fileList.length) return;
    const fd = new FormData();
    for (const file of fileList) {
      fd.append("files", file);
    }
    setBusy(true, "正在导入文件…");
    try {
      let data;
      if (state.sessionId && state.files.length > 0 && !state.score) {
        data = await apiFetch(`/api/sessions/${state.sessionId}/files`, { method: "POST", body: fd });
      } else {
        data = await apiFetch("/api/sessions", { method: "POST", body: fd });
        state.sessionId = data.session_id;
        state.score = null;
        state.pages = [];
        state.summary = null;
      }
      state.files = data.files || [];
      renderFileQueue();
      toast(`已加入 ${fileList.length} 个文件，可调整页序后点击「开始识别乐谱」`, "ok");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      setBusy(false);
      els.fileInput.value = "";
    }
  }

  async function persistFileOrder(nextFiles) {
    if (!state.sessionId) return;
    const ids = nextFiles.map((f) => f.file_id);
    try {
      const data = await apiFetch(`/api/sessions/${state.sessionId}/files/order`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_ids: ids }),
      });
      state.files = data.files || [];
      renderFileQueue();
    } catch (err) {
      toast("更新文件顺序失败：" + err.message, "error");
    }
  }

  function renderFileQueue() {
    const count = state.files.length;
    els.fileQueueWrap.hidden = count === 0;
    els.btnRecognize.disabled = count === 0;
    els.fileQueueCount.textContent = `已添加 ${count} 个文件（按顺序拼为一首）`;
    els.fileQueue.innerHTML = "";
    state.files.forEach((f, idx) => {
      const li = document.createElement("li");
      li.className = "file-item";
      li.innerHTML = `
        <span class="file-idx">${idx + 1}</span>
        <span class="file-name" title="${escapeHtml(f.filename)}">${escapeHtml(f.filename)}</span>
        <span class="file-ops">
          <button type="button" data-op="up" ${idx === 0 ? "disabled" : ""} title="上移">↑</button>
          <button type="button" data-op="down" ${idx === count - 1 ? "disabled" : ""} title="下移">↓</button>
          <button type="button" data-op="del" title="移除">×</button>
        </span>
      `;
      li.querySelector('[data-op="up"]').addEventListener("click", () => {
        const next = state.files.slice();
        [next[idx - 1], next[idx]] = [next[idx], next[idx - 1]];
        persistFileOrder(next);
      });
      li.querySelector('[data-op="down"]').addEventListener("click", () => {
        const next = state.files.slice();
        [next[idx + 1], next[idx]] = [next[idx], next[idx + 1]];
        persistFileOrder(next);
      });
      li.querySelector('[data-op="del"]').addEventListener("click", () => {
        const next = state.files.filter((_, i) => i !== idx);
        persistFileOrder(next);
      });
      els.fileQueue.appendChild(li);
    });
  }

  // ---------- 识别（带实时进度与可中断）与示例 ----------

  function stopStatusPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    state.recognizing = false;
  }

  async function runRecognition() {
    if (!state.sessionId || !state.files.length || state.recognizing) return;
    const engineMode = els.selEngineMode.value;
    const tabStyle = els.selTabStyle.value;
    const sid = state.sessionId;
    state.recognizing = true;
    const title =
      engineMode === "cpu"
        ? "本地 CPU 正在识谱"
        : engineMode === "vlm_hybrid"
          ? "CPU 识谱 + 视觉模型并发复核"
          : "视觉模型按行并发识谱";
    setBusy(true, title, true);
    updateProgressUi({
      percent: 2,
      stage_label: "正在提交识谱任务…",
      elapsed_sec: 0,
      recent_logs: [],
    });

    try {
      const started = await apiFetch(`/api/sessions/${sid}/recognize/start`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tab_style: tabStyle, engine_mode: engineMode, dpi: 220 }),
      });
      updateProgressUi(started);

      const pollOnce = async () => {
        if (!state.recognizing || state.sessionId !== sid) {
          stopStatusPolling();
          return;
        }
        try {
          const snap = await apiFetch(`/api/sessions/${sid}/recognize/status`);
          updateProgressUi(snap);
          if (snap.status === "done" && snap.result) {
            stopStatusPolling();
            setBusy(false);
            loadRecognizedSession(snap.result, true);
            toast(`识别完成：共 ${snap.result.summary.bar_count} 小节`, "ok");
          } else if (snap.status === "cancelled") {
            stopStatusPolling();
            setBusy(false);
            toast("已中断本次识别", "");
          } else if (snap.status === "error") {
            stopStatusPolling();
            setBusy(false);
            toast(snap.error || "识别失败，请查看运行日志", "error");
          }
        } catch (pollErr) {
          stopStatusPolling();
          setBusy(false);
          toast("获取进度失败：" + pollErr.message, "error");
        }
      };

      state.pollTimer = setInterval(pollOnce, 500);
      setTimeout(pollOnce, 250);
    } catch (err) {
      stopStatusPolling();
      setBusy(false);
      toast(err.message, "error");
    }
  }

  async function cancelActiveRecognition() {
    if (!state.sessionId) return;
    els.btnCancelRecognize.disabled = true;
    els.btnCancelRecognize.textContent = "正在中断…";
    try {
      await apiFetch(`/api/sessions/${state.sessionId}/recognize/cancel`, { method: "POST" });
    } catch (err) {
      toast("发送中断请求失败：" + err.message, "error");
    }
  }

  async function loadDemoSession() {
    setBusy(true, "正在载入中文示例谱…");
    try {
      const data = await apiFetch("/api/sessions/demo", { method: "POST" });
      state.sessionId = data.session_id;
      state.files = data.files || [];
      renderFileQueue();
      loadRecognizedSession(data, true);
      toast("已载入中文示例谱，点击上方「播放」可直接试听", "ok");
    } catch (err) {
      toast("载入示例失败：" + err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleJsonImport(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    setBusy(true, "正在导入精修 JSON 并重新校验…");
    try {
      const replaceExisting = Boolean(state.sessionId && state.pages && state.pages.length > 0);
      const url = replaceExisting
        ? `/api/sessions/${state.sessionId}/import-json`
        : "/api/sessions/import-json";
      const data = await apiFetch(url, { method: "POST", body: fd });
      state.sessionId = data.session_id;
      if (!replaceExisting) {
        state.files = data.files || [];
        renderFileQueue();
      }
      loadRecognizedSession(
        {
          ...data,
          pages: data.pages !== undefined ? data.pages : state.pages,
        },
        true
      );
      toast(
        replaceExisting
          ? `已导入 ${file.name} 并保留原图对照，共 ${data.summary.bar_count} 小节`
          : `已导入 ${file.name}，共 ${data.summary.bar_count} 小节，可直接试听或导出 GP`,
        "ok"
      );
    } catch (err) {
      toast("导入 JSON 失败：" + err.message, "error");
    } finally {
      setBusy(false);
      if (els.jsonFileInput) els.jsonFileInput.value = "";
    }
  }

  function loadRecognizedSession(data, autoPickView = false) {
    state.score = data.score;
    state.summary = data.summary || {};
    state.pages = data.pages || [];
    state.activeBar = 0;
    state.playingBar = -1;
    state.selectedNote = null;
    state.dirty = false;
    els.btnSaveRefresh.disabled = true;

    if (autoPickView && els.selStaveProfile) {
      const style = (state.score.metadata && state.score.metadata.tab_style) || "auto";
      const hasPop =
        style === "pop_strum" ||
        style === "mixed" ||
        Object.keys(state.score.chords || {}).length > 0;
      els.selStaveProfile.value = hasPop ? "PopTab" : "Tab";
    }

    els.emptyState.hidden = true;
    els.workbench.hidden = false;
    els.metaBar.hidden = false;
    els.exportGroup.hidden = false;
    els.issuesPanel.hidden = false;

    renderMetadata();
    renderSummaryAndIssues();
    renderBarPills();
    renderActiveBar();
    syncScoreDisplayMode();
    initAndLoadAlphaTab();
  }

  // ---------- 谱面显示切换：新手弹唱清晰视图（和弦图 + ×） & alphaTab ----------

  function syncScoreDisplayMode() {
    const mode = els.selStaveProfile ? els.selStaveProfile.value : "PopTab";
    const isPop = mode === "PopTab";
    els.popScoreHost.hidden = !isPop;
    els.alphaTabHost.classList.toggle("audio-only", isPop);
    if (isPop) {
      renderPopTabView();
    } else if (state.alphaApi && window.alphaTab) {
      state.alphaApi.settings.display.staveProfile =
        window.alphaTab.StaveProfile[mode] ?? window.alphaTab.StaveProfile.Tab;
      state.alphaApi.updateSettings();
      state.alphaApi.render();
    }
  }

  function _svgChordDiagram(cx, topY, name, diagram) {
    const parts = [];
    parts.push(
      `<text x="${cx}" y="${topY + 12}" text-anchor="middle" font-size="13.5" font-weight="700" fill="#4A6294" font-family="var(--font-sans)">${escapeHtml(name)}</text>`
    );
    if (!diagram || !Array.isArray(diagram.frets) || diagram.frets.length < 4) {
      return parts.join("");
    }
    const sc = diagram.frets.length;
    const dx = 8.2;
    const dy = 8.4;
    const gridW = (sc - 1) * dx;
    const gx = cx - gridW / 2;
    const gy = topY + 26;
    const fretRows = 4;
    const baseFret = Math.max(1, diagram.base_fret || 1);
    const offset = baseFret - 1;

    // 顶部禁弹 × 与空弦 ○
    diagram.frets.forEach((f, idx) => {
      const sx = gx + idx * dx;
      const my = gy - 6.5;
      if (f === null || f === undefined || f < 0) {
        parts.push(
          `<path d="M${sx - 2.3} ${my - 2.3}L${sx + 2.3} ${my + 2.3}M${sx + 2.3} ${my - 2.3}L${sx - 2.3} ${my + 2.3}" stroke="#8C96A0" stroke-width="1.15" stroke-linecap="round"/>`
        );
      } else if (f === 0) {
        parts.push(
          `<circle cx="${sx}" cy="${my}" r="2.4" fill="none" stroke="#8C96A0" stroke-width="1.15"/>`
        );
      }
    });

    // 起始品位标号或粗弦枕线
    if (baseFret > 1) {
      parts.push(
        `<text x="${gx - 5}" y="${gy + dy * 0.75}" text-anchor="end" font-size="9.5" font-weight="600" fill="#5C6670" font-family="var(--font-mono)">${baseFret}</text>`
      );
    }

    // 网格横线与竖线
    for (let r = 0; r <= fretRows; r++) {
      const ry = gy + r * dy;
      const sw = r === 0 && baseFret === 1 ? 2.1 : 0.9;
      parts.push(`<line x1="${gx}" y1="${ry}" x2="${gx + gridW}" y2="${ry}" stroke="#444C56" stroke-width="${sw}"/>`);
    }
    for (let c = 0; c < sc; c++) {
      const sx = gx + c * dx;
      parts.push(`<line x1="${sx}" y1="${gy}" x2="${sx}" y2="${gy + fretRows * dy}" stroke="#444C56" stroke-width="0.9"/>`);
    }

    // 横按条
    const barres = Array.isArray(diagram.barres) ? diagram.barres : [];
    barres.forEach((bf) => {
      const rel = bf - offset;
      if (rel < 1 || rel > fretRows) return;
      const cols = [];
      diagram.frets.forEach((f, idx) => {
        if (f === bf) cols.push(idx);
      });
      if (cols.length >= 2) {
        const y = gy + (rel - 0.5) * dy;
        parts.push(
          `<line x1="${gx + cols[0] * dx}" y1="${y}" x2="${gx + cols[cols.length - 1] * dx}" y2="${y}" stroke="#1B242B" stroke-width="5.2" stroke-linecap="round"/>`
        );
      }
    });

    // 按弦黑点
    diagram.frets.forEach((f, idx) => {
      if (f === null || f === undefined || f <= 0) return;
      const rel = f - offset;
      if (rel < 1 || rel > fretRows) return;
      const sx = gx + idx * dx;
      const sy = gy + (rel - 0.5) * dy;
      parts.push(`<circle cx="${sx}" cy="${sy}" r="2.8" fill="#1B242B"/>`);
    });

    return parts.join("");
  }

  function renderPopTabView() {
    if (!state.score || !els.popScoreHost) return;
    const track = activeTrack();
    if (!track || !track.bars.length) {
      els.popScoreHost.innerHTML = "";
      return;
    }

    const meta = state.score.metadata || {};
    const sc = track.string_count || 6;
    const bars = track.bars;
    const barsPerRow = bars.length <= 2 ? bars.length : 4;
    const chordMap = state.score.chords || {};

    const metaParts = [];
    if (meta.artist) metaParts.push(`<span>${escapeHtml(meta.artist)}</span>`);
    if (track.capo > 0) metaParts.push(`<span>变调夹 ${track.capo} 品</span>`);
    if (meta.key_signature) metaParts.push(`<span>选调 ${escapeHtml(meta.key_signature)}</span>`);
    metaParts.push(`<span>♩ = ${meta.tempo || 100}</span>`);
    metaParts.push(`<span>和弦按上方指法 · 谱中 × 为右手拨弦</span>`);

    let html = `
      <div class="pop-header">
        <h3 class="pop-title">${escapeHtml(meta.title || "未命名吉他谱")}</h3>
        <div class="pop-meta">${metaParts.join("")}</div>
      </div>
    `;

    const svgW = 1040;
    const padX = 28;
    const usableW = svgW - padX * 2;
    const chordTop = 6;
    const tabTop = 76;
    const gap = 13.5;
    const tabBottom = tabTop + (sc - 1) * gap;
    const stemBottom = tabBottom + 24;
    const lyricY = stemBottom + 20;
    const svgH = lyricY + 12;

    for (let rowStart = 0; rowStart < bars.length; rowStart += barsPerRow) {
      const rowBars = bars.slice(rowStart, rowStart + barsPerRow);
      const barW = usableW / barsPerRow;
      const gParts = [];

      // 6 根连续弦线
      const rowRight = padX + barW * rowBars.length;
      for (let s = 0; s < sc; s++) {
        const y = tabTop + s * gap;
        gParts.push(`<line x1="${padX}" y1="${y}" x2="${rowRight}" y2="${y}" stroke="#6C757E" stroke-width="1"/>`);
      }

      // 左侧起始粗小节线与小节号
      gParts.push(`<line x1="${padX}" y1="${tabTop}" x2="${padX}" y2="${tabBottom}" stroke="#1B242B" stroke-width="1.8"/>`);
      gParts.push(
        `<text x="${padX}" y="${tabTop - 7}" font-size="10.5" fill="#76808B" font-family="var(--font-mono)">${rowStart + 1}</text>`
      );

      rowBars.forEach((bar, colIdx) => {
        const bx = padX + colIdx * barW;
        const bxEnd = bx + barW;
        const isActive = bar.index === state.activeBar;
        const isPlaying = bar.index === state.playingBar;
        const hitCls =
          "pop-bar-hit" + (isPlaying ? " playing" : "") + (isActive ? " active" : "");

        gParts.push(
          `<rect class="${hitCls}" data-bar="${bar.index}" x="${bx}" y="${chordTop}" width="${barW}" height="${svgH - chordTop - 2}" rx="4"/>`
        );

        // 小节右边界线
        const endW = bar.index === bars.length - 1 ? 2.4 : 1.3;
        gParts.push(`<line x1="${bxEnd}" y1="${tabTop}" x2="${bxEnd}" y2="${tabBottom}" stroke="#1B242B" stroke-width="${endW}"/>`);

        // 段落标签
        if (bar.section) {
          gParts.push(
            `<text x="${bx + 6}" y="${tabTop - 7}" font-size="11" font-weight="600" fill="#1B5E4A">${escapeHtml(bar.section)}</text>`
          );
        }

        const beats = bar.beats || [];
        if (!beats.length) return;

        const innerPad = Math.min(24, barW * 0.11);
        const step = beats.length > 1 ? (barW - innerPad * 2) / (beats.length - 1) : 0;
        const beatXs = beats.map((_, bi) => (beats.length === 1 ? bx + barW / 2 : bx + innerPad + bi * step));

        // 逐拍绘制和弦图、音符、扫弦箭头、符杆、歌词
        beats.forEach((beat, bi) => {
          const cx = beatXs[bi];

          if (beat.chord) {
            const diag = beat.chord_diagram || chordMap[beat.chord] || null;
            const chordX = Math.max(bx + 24, Math.min(bxEnd - 24, cx));
            gParts.push(_svgChordDiagram(chordX, chordTop, beat.chord, diag));
          }

          let lowestString = 1;
          const notes = beat.notes || [];

          if (beat.is_rest || (!notes.length && beat.strum === "none")) {
            const ry = tabTop + (sc - 1) * gap * 0.5;
            gParts.push(`<rect x="${cx - 6}" y="${ry - 7}" width="12" height="14" fill="#FFFFFF"/>`);
            gParts.push(
              `<text x="${cx}" y="${ry + 4}" text-anchor="middle" font-size="12" fill="#8C96A0" font-family="var(--font-mono)">0</text>`
            );
            lowestString = sc;
          } else if (beat.strum && beat.strum !== "none") {
            const activeStrings = notes.length ? notes.map((n) => n.string) : [1, sc];
            const minS = Math.min(...activeStrings);
            const maxS = Math.max(...activeStrings);
            const yTop = tabTop + (minS - 1) * gap - 2;
            const yBot = tabTop + (maxS - 1) * gap + 2;
            const isDown = beat.strum.endsWith("down");
            const isArp = beat.strum.startsWith("arpeggio");
            if (isArp) {
              let path = `M${cx} ${yTop}`;
              for (let y = yTop + 6; y <= yBot; y += 6) {
                const dx = ((y - yTop) / 6) % 2 === 0 ? -2.2 : 2.2;
                path += ` L${cx + dx} ${y}`;
              }
              gParts.push(`<path d="${path}" fill="none" stroke="#1B5E4A" stroke-width="1.6"/>`);
            } else {
              gParts.push(`<line x1="${cx}" y1="${yTop}" x2="${cx}" y2="${yBot}" stroke="#1B5E4A" stroke-width="1.9"/>`);
            }
            // 在中国弹唱谱与 GP 中，下扫（6→1 弦）箭头朝上，上扫（1→6 弦）箭头朝下
            if (isDown) {
              gParts.push(`<polygon points="${cx},${yTop - 4} ${cx - 4.5},${yTop + 4} ${cx + 4.5},${yTop + 4}" fill="#1B5E4A"/>`);
            } else {
              gParts.push(`<polygon points="${cx},${yBot + 4} ${cx - 4.5},${yBot - 4} ${cx + 4.5},${yBot - 4}" fill="#1B5E4A"/>`);
            }
            lowestString = maxS;
          } else {
            notes.forEach((n) => {
              const s = Math.max(1, Math.min(sc, n.string));
              if (s > lowestString) lowestString = s;
              const cy = tabTop + (s - 1) * gap;
              const isPluck = n.source_symbol === "pluck_x";
              const isDead = Boolean(n.technique && n.technique.dead_note);
              const cutW = !isPluck && !isDead && n.fret >= 10 ? 15 : 11;
              gParts.push(`<rect x="${cx - cutW / 2}" y="${cy - 6.2}" width="${cutW}" height="12.4" fill="#FFFFFF"/>`);

              if (isPluck) {
                const r = 4.3;
                gParts.push(
                  `<path d="M${cx - r} ${cy - r}L${cx + r} ${cy + r}M${cx + r} ${cy - r}L${cx - r} ${cy + r}" stroke="#1B242B" stroke-width="1.75" stroke-linecap="round"/>`
                );
              } else if (isDead) {
                const r = 3.5;
                gParts.push(
                  `<path d="M${cx - r} ${cy - r}L${cx + r} ${cy + r}M${cx + r} ${cy - r}L${cx - r} ${cy + r}" stroke="#7C8691" stroke-width="1.4" stroke-linecap="round"/>`
                );
              } else {
                gParts.push(
                  `<text x="${cx}" y="${cy + 4.2}" text-anchor="middle" font-size="12.5" font-weight="700" fill="#1B242B" font-family="var(--font-mono)">${n.fret}</text>`
                );
              }

              const fx = n.technique || {};
              const techTag = fx.hammer_on
                ? "H"
                : fx.pull_off
                  ? "P"
                  : fx.slide && fx.slide !== "none"
                    ? "/"
                    : fx.vibrato
                      ? "~"
                      : fx.bend_semitones > 0
                        ? "B"
                        : "";
              if (techTag) {
                gParts.push(
                  `<text x="${cx + 9}" y="${cy - 3}" font-size="9.5" font-weight="700" fill="#1B5E4A" font-family="var(--font-mono)">${techTag}</text>`
                );
              }
            });
          }

          // 下方节奏符杆（像参考图那样从最下方音符向下延伸）
          const durBase = (beat.duration && beat.duration.base) || 8;
          if (durBase >= 2 && !beat.is_rest) {
            const stemTop =
              beat.strum && beat.strum !== "none"
                ? tabBottom + 5
                : tabTop + (lowestString - 1) * gap + 6.5;
            const thisStemBottom = durBase === 2 ? tabBottom + 14 : stemBottom;
            gParts.push(
              `<line x1="${cx}" y1="${stemTop}" x2="${cx}" y2="${thisStemBottom}" stroke="#1B242B" stroke-width="1.25"/>`
            );
            if (beat.duration && beat.duration.dots > 0) {
              gParts.push(`<circle cx="${cx + 5}" cy="${thisStemBottom - 4}" r="1.7" fill="#1B242B"/>`);
            }
          }

          // 中文歌词
          if (beat.lyric) {
            gParts.push(
              `<text x="${cx}" y="${lyricY}" text-anchor="middle" font-size="12.5" fill="#2A333C" font-family="var(--font-sans)">${escapeHtml(beat.lyric)}</text>`
            );
          }
        });

        // 连续八分 / 十六分音符横连杠（每组最多 4 拍，清晰易扫读）
        let i = 0;
        while (i < beats.length) {
          const b0 = beats[i];
          const base0 = (b0.duration && b0.duration.base) || 8;
          if (b0.is_rest || base0 < 8) {
            i++;
            continue;
          }
          let j = i;
          while (
            j + 1 < beats.length &&
            j - i + 1 < 4 &&
            !beats[j + 1].is_rest &&
            ((beats[j + 1].duration && beats[j + 1].duration.base) || 8) >= 8
          ) {
            j++;
          }
          if (j > i) {
            // 第一层八分横杠
            gParts.push(
              `<line x1="${beatXs[i]}" y1="${stemBottom}" x2="${beatXs[j]}" y2="${stemBottom}" stroke="#1B242B" stroke-width="2.4" stroke-linecap="square"/>`
            );
            // 第二层十六分横杠
            let k = i;
            while (k <= j) {
              const bk = (beats[k].duration && beats[k].duration.base) || 8;
              if (bk >= 16) {
                let m = k;
                while (m + 1 <= j && ((beats[m + 1].duration && beats[m + 1].duration.base) || 8) >= 16) {
                  m++;
                }
                const x1 = beatXs[k];
                const x2 = m > k ? beatXs[m] : k === j ? x1 - 7 : x1 + 7;
                gParts.push(
                  `<line x1="${x1}" y1="${stemBottom - 4.8}" x2="${x2}" y2="${stemBottom - 4.8}" stroke="#1B242B" stroke-width="2.0"/>`
                );
                k = m + 1;
              } else {
                k++;
              }
            }
          } else {
            // 单独八分/十六分拍画短符尾
            gParts.push(
              `<line x1="${beatXs[i]}" y1="${stemBottom}" x2="${beatXs[i] + 7}" y2="${stemBottom - 3.5}" stroke="#1B242B" stroke-width="2.0"/>`
            );
            if (base0 >= 16) {
              gParts.push(
                `<line x1="${beatXs[i]}" y1="${stemBottom - 4.8}" x2="${beatXs[i] + 7}" y2="${stemBottom - 8.3}" stroke="#1B242B" stroke-width="1.8"/>`
              );
            }
          }
          i = j + 1;
        }
      });

      html += `
        <div class="pop-system-wrap">
          <svg class="pop-system-svg" viewBox="0 0 ${svgW} ${svgH}" xmlns="http://www.w3.org/2000/svg">
            ${gParts.join("")}
          </svg>
        </div>
      `;
    }

    els.popScoreHost.innerHTML = html;
    els.popScoreHost.querySelectorAll(".pop-bar-hit").forEach((rect) => {
      rect.addEventListener("click", () => {
        const barIdx = parseInt(rect.dataset.bar, 10);
        if (!Number.isNaN(barIdx)) selectBar(barIdx);
      });
    });
  }

  function updatePopHighlight() {
    if (els.popScoreHost.hidden) return;
    els.popScoreHost.querySelectorAll(".pop-bar-hit").forEach((rect) => {
      const idx = parseInt(rect.dataset.bar, 10);
      rect.classList.toggle("active", idx === state.activeBar);
      rect.classList.toggle("playing", idx === state.playingBar);
    });
  }

  // ---------- alphaTab 渲染与播放 ----------

  function initAndLoadAlphaTab() {
    if (!window.alphaTab) {
      els.playerStatus.textContent = "未加载到 alphaTab 脚本";
      return;
    }
    const previewUrl = `/api/sessions/${state.sessionId}/preview.gp?t=${Date.now()}`;
    if (!state.alphaApi) {
      els.playerStatus.textContent = "正在初始化吉他音色…";
      const mode = els.selStaveProfile ? els.selStaveProfile.value : "PopTab";
      const profileName = mode === "ScoreTab" ? "ScoreTab" : "Tab";
      state.alphaApi = new window.alphaTab.AlphaTabApi(els.alphaTabHost, {
        file: previewUrl,
        core: {
          fontDirectory: "/static/vendor/alphatab/font/",
          useWorkers: false,
        },
        display: {
          scale: 0.88,
          staveProfile: window.alphaTab.StaveProfile[profileName] ?? window.alphaTab.StaveProfile.Tab,
          layoutMode: window.alphaTab.LayoutMode.Page,
        },
        player: {
          enablePlayer: true,
          enableCursor: true,
          enableUserInteraction: true,
          soundFont: "/static/vendor/alphatab/soundfont/sonivox.sf2",
        },
      });
      state.alphaApi.soundFontLoaded.on(() => {
        state.playerReady = true;
        els.btnPlayPause.disabled = false;
        els.btnStop.disabled = false;
        els.playerStatus.textContent = "音源就绪，点击上方播放即可试听";
      });
      state.alphaApi.playerStateChanged.on((e) => {
        state.isPlaying = e.state === 1;
        els.btnPlayPause.textContent = state.isPlaying ? "暂停" : "播放";
        if (!state.isPlaying) {
          state.playingBar = -1;
          updatePopHighlight();
        }
      });
      if (state.alphaApi.playedBeatChanged) {
        state.alphaApi.playedBeatChanged.on((beat) => {
          const barIdx = beat && beat.voice && beat.voice.bar ? beat.voice.bar.index : -1;
          if (barIdx !== state.playingBar) {
            state.playingBar = barIdx;
            updatePopHighlight();
          }
        });
      }
      state.alphaApi.error.on((err) => {
        els.playerStatus.textContent = "谱面渲染警告：" + (err.message || err);
      });
    } else {
      state.alphaApi.load(previewUrl);
    }
  }

  // ---------- 曲目元数据与核对清单 ----------

  function renderMetadata() {
    const meta = state.score.metadata;
    const track = activeTrack();
    els.metaTitle.value = meta.title || "";
    els.metaArtist.value = meta.artist || "";
    els.metaTempo.value = meta.tempo || 100;
    els.metaCapo.value = String(track ? track.capo : 0);
    els.metaKey.value = meta.key_signature || "C";
  }

  function renderSummaryAndIssues() {
    const s = state.summary || {};
    const styleLabels = { numeric: "数字六线谱", pop_strum: "国内弹唱谱", mixed: "混合谱", auto: "自动" };
    els.summaryStats.innerHTML = `
      <span class="stat-tag">${s.page_count || 1} 页</span>
      <span class="stat-tag">${s.bar_count || 0} 小节</span>
      <span class="stat-tag">${styleLabels[s.tab_style] || s.tab_style || "自动"}</span>
      <span class="stat-tag">${escapeHtml(s.recognition_engine || "cpu")}</span>
    `;

    const track = activeTrack();
    const issues = [];
    (state.score.warnings || []).forEach((w) => {
      if (w.severity !== "info") issues.push({ barIndex: null, warning: w });
    });
    if (track) {
      track.bars.forEach((bar) => {
        (bar.warnings || []).forEach((w) => {
          if (w.severity !== "info") issues.push({ barIndex: bar.index, warning: w });
        });
      });
    }

    els.issuesBadge.textContent = String(issues.length);
    els.issuesBadge.classList.toggle("has-warn", issues.length > 0);
    els.issueList.innerHTML = "";

    if (!issues.length) {
      const li = document.createElement("li");
      li.className = "issue-item ok";
      li.textContent = "全部小节拍数与音符校验正常，可直接试听或导出。";
      els.issueList.appendChild(li);
      return;
    }

    issues.forEach(({ barIndex, warning }) => {
      const li = document.createElement("li");
      const isErr = warning.severity === "error" || warning.code === "BEAT_MISMATCH";
      li.className = "issue-item" + (isErr ? " error" : "");
      const prefix = barIndex !== null ? `<span class="issue-item-bar">第 ${barIndex + 1} 小节</span>` : "";
      li.innerHTML = `${prefix}${escapeHtml(warning.message)}`;
      if (barIndex !== null) {
        li.addEventListener("click", () => selectBar(barIndex));
      }
      els.issueList.appendChild(li);
    });
  }

  // ---------- 小节导航与原图切片 ----------

  function renderBarPills() {
    const track = activeTrack();
    els.barPills.innerHTML = "";
    if (!track) return;
    track.bars.forEach((bar, i) => {
      const btn = document.createElement("button");
      btn.type = "button";
      const hasErr = (bar.warnings || []).some((w) => w.severity === "error" || w.code === "BEAT_MISMATCH");
      const hasWarn = (bar.warnings || []).some((w) => w.severity === "warning");
      btn.className = "bar-pill" + (i === state.activeBar ? " active" : hasErr ? " error" : hasWarn ? " warn" : "");
      btn.textContent = String(i + 1);
      btn.addEventListener("click", () => selectBar(i));
      els.barPills.appendChild(btn);
    });
    els.btnPrevBar.disabled = state.activeBar <= 0;
    els.btnNextBar.disabled = !track.bars.length || state.activeBar >= track.bars.length - 1;
    els.btnDeleteBar.disabled = track.bars.length <= 1;
  }

  function selectBar(index) {
    const track = activeTrack();
    if (!track || !track.bars.length) return;
    state.activeBar = Math.max(0, Math.min(track.bars.length - 1, index));
    state.selectedNote = null;
    renderBarPills();
    renderActiveBar();
    updatePopHighlight();
  }

  function renderActiveBar() {
    const bar = activeBarObj();
    const track = activeTrack();
    if (!bar || !track) return;

    els.sliceTitle.textContent = `第 ${bar.index + 1} 小节原图对照`;
    if (bar.source_slice && state.pages.length > bar.source_slice.page) {
      els.barSliceImg.src = `/api/sessions/${state.sessionId}/bars/${bar.index}/slice?t=${Date.now()}`;
      els.barSliceImg.hidden = false;
      els.sliceEmpty.hidden = true;
      els.btnViewFullPage.disabled = false;
      els.btnReviewBarVlm.disabled = false;
    } else {
      els.barSliceImg.hidden = true;
      els.sliceEmpty.hidden = false;
      els.btnViewFullPage.disabled = state.pages.length === 0;
      els.btnReviewBarVlm.disabled = true;
    }

    const activeWarns = (bar.warnings || []).filter((w) => w.severity !== "info");
    if (activeWarns.length) {
      els.barWarningsBox.hidden = false;
      const hasErr = activeWarns.some((w) => w.severity === "error" || w.code === "BEAT_MISMATCH");
      els.barWarningsBox.classList.toggle("has-error", hasErr);
      els.barWarningsBox.innerHTML = activeWarns.map((w) => `<div>• ${escapeHtml(w.message)}</div>`).join("");
    } else {
      els.barWarningsBox.hidden = true;
    }

    const stats = barQuarterStats(bar);
    els.beatTally.textContent = stats.text + (stats.mismatch ? " ⚠" : " ✓");
    els.beatTally.classList.toggle("mismatch", stats.mismatch);
    const meterVal = `${bar.time_numerator}/${bar.time_denominator}`;
    if (!Array.from(els.selBarMeter.options).some((o) => o.value === meterVal)) {
      const opt = document.createElement("option");
      opt.value = meterVal;
      opt.textContent = meterVal;
      els.selBarMeter.appendChild(opt);
    }
    els.selBarMeter.value = meterVal;
    els.inpBarSection.value = bar.section || "";

    renderMatrix(bar, track);
    renderTechniqueBar();
  }

  // ---------- 6 弦 × 拍位矩阵编辑器 ----------

  function renderMatrix(bar, track) {
    const beats = bar.beats;
    const sc = track.string_count || 6;

    // 表头：每拍和弦、扫弦、时值、附点、休止、删除
    els.matrixHead.innerHTML = "";
    const headRow = document.createElement("tr");
    const corner = document.createElement("th");
    corner.className = "row-label";
    corner.textContent = "拍位 / 弦";
    headRow.appendChild(corner);

    beats.forEach((beat, bi) => {
      const th = document.createElement("th");
      th.className = "beat-col-head";
      const durOptionsHtml = DURATION_OPTIONS.map(
        ([val, label]) => `<option value="${val}" ${beat.duration.base === val ? "selected" : ""}>${label}</option>`
      ).join("");
      const strumOptionsHtml = STRUM_OPTIONS.map(
        ([val, label]) => `<option value="${val}" ${beat.strum === val ? "selected" : ""}>${label}</option>`
      ).join("");

      th.innerHTML = `
        <div class="beat-head-top">
          <span>#${bi + 1}</span>
          <button type="button" class="beat-del" title="删除此拍" ${beats.length <= 1 ? "disabled" : ""}>×</button>
        </div>
        <input type="text" class="beat-chord-input" value="${escapeHtml(beat.chord || "")}" placeholder="和弦" />
        <div class="beat-ctrl-row">
          <select class="beat-dur-sel" title="时值">${durOptionsHtml}</select>
          <select class="beat-strum-sel" title="扫弦">${strumOptionsHtml}</select>
        </div>
        <div class="beat-flags">
          <button type="button" class="mini-toggle ${beat.duration.dots ? "active" : ""}" data-flag="dot">附点</button>
          <button type="button" class="mini-toggle ${beat.is_rest ? "active" : ""}" data-flag="rest">休止</button>
        </div>
      `;

      th.querySelector(".beat-del").addEventListener("click", () => {
        bar.beats.splice(bi, 1);
        state.selectedNote = null;
        markDirtyAndRender();
      });
      th.querySelector(".beat-chord-input").addEventListener("change", (e) => {
        const val = e.target.value.trim();
        beat.chord = val || null;
        if (!val) beat.chord_diagram = null;
        markDirtyAndRender(true);
      });
      th.querySelector(".beat-dur-sel").addEventListener("change", (e) => {
        beat.duration.base = parseInt(e.target.value, 10);
        markDirtyAndRender();
      });
      th.querySelector(".beat-strum-sel").addEventListener("change", (e) => {
        beat.strum = e.target.value;
        if (beat.strum !== "none") beat.is_rest = false;
        markDirtyAndRender(true);
      });
      th.querySelector('[data-flag="dot"]').addEventListener("click", () => {
        beat.duration.dots = beat.duration.dots ? 0 : 1;
        markDirtyAndRender();
      });
      th.querySelector('[data-flag="rest"]').addEventListener("click", () => {
        beat.is_rest = !beat.is_rest;
        if (beat.is_rest) {
          beat.notes = [];
          beat.strum = "none";
        }
        markDirtyAndRender();
      });
      headRow.appendChild(th);
    });
    els.matrixHead.appendChild(headRow);

    // 表体：1 弦到 N 弦
    els.matrixBody.innerHTML = "";
    for (let s = 1; s <= sc; s++) {
      const tr = document.createElement("tr");
      const labelTh = document.createElement("th");
      labelTh.className = "row-label";
      labelTh.textContent = STRING_NAMES[s - 1] || `${s}弦`;
      tr.appendChild(labelTh);

      beats.forEach((beat, bi) => {
        const td = document.createElement("td");
        td.className = "fret-cell";
        const note = (beat.notes || []).find((n) => n.string === s);
        if (note && note.confidence < 0.72) td.classList.add("low-conf");
        if (state.selectedNote && state.selectedNote.beatIdx === bi && state.selectedNote.string === s) {
          td.classList.add("selected");
        }

        const inp = document.createElement("input");
        inp.type = "text";
        inp.maxLength = 3;
        inp.className = "fret-input";
        if (note) {
          if (note.technique && note.technique.dead_note) {
            inp.value = "x";
            inp.classList.add("is-dead");
          } else {
            inp.value = String(note.fret);
            if (note.source_symbol === "pluck_x") inp.classList.add("is-pluck");
          }
        }
        inp.addEventListener("focus", () => {
          state.selectedNote = { beatIdx: bi, string: s };
          document.querySelectorAll(".fret-cell.selected").forEach((c) => c.classList.remove("selected"));
          td.classList.add("selected");
          renderTechniqueBar();
          inp.select();
        });
        inp.addEventListener("change", () => {
          applyFretInput(beat, s, inp.value);
        });
        td.appendChild(inp);

        if (note && note.source_symbol === "pluck_x") {
          const tag = document.createElement("span");
          tag.className = "fret-tag";
          tag.title = "由弹唱谱 × 按当前和弦自动换算";
          tag.textContent = "×";
          td.appendChild(tag);
        }
        tr.appendChild(td);
      });
      els.matrixBody.appendChild(tr);
    }

    // 表尾：中文歌词逐字行
    els.matrixFoot.innerHTML = "";
    const footRow = document.createElement("tr");
    const footLabel = document.createElement("th");
    footLabel.className = "row-label";
    footLabel.textContent = "中文歌词";
    footRow.appendChild(footLabel);

    beats.forEach((beat) => {
      const td = document.createElement("td");
      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "beat-lyric-input";
      inp.value = beat.lyric || "";
      inp.placeholder = "词";
      inp.addEventListener("change", () => {
        beat.lyric = inp.value.trim();
        markDirtyAndRender();
      });
      td.appendChild(inp);
      footRow.appendChild(td);
    });
    els.matrixFoot.appendChild(footRow);
  }

  function applyFretInput(beat, stringNo, rawText) {
    const val = rawText.trim().toLowerCase();
    const idx = beat.notes.findIndex((n) => n.string === stringNo);
    if (!val) {
      if (idx >= 0) beat.notes.splice(idx, 1);
      beat.is_rest = beat.notes.length === 0 && beat.strum === "none";
      markDirtyAndRender();
      return;
    }

    let note = idx >= 0 ? beat.notes[idx] : null;
    if (!note) {
      note = {
        string: stringNo,
        fret: 0,
        source_symbol: "manual",
        confidence: 1.0,
        edited: true,
        technique: {
          hammer_on: false,
          pull_off: false,
          slide: "none",
          bend_semitones: 0,
          vibrato: false,
          palm_mute: false,
          harmonic: "none",
          dead_note: false,
          tie_origin: false,
          tie_destination: false,
          ghost: false,
        },
        bbox: null,
      };
      beat.notes.push(note);
    }

    if (val === "*") {
      note.fret = 0;
      note.source_symbol = "pluck_x";
      note.edited = false;
      note.technique.dead_note = false;
      beat.is_rest = false;
      markDirtyAndRender(true);
      return;
    }
    if (val === "x" || val === "×") {
      note.fret = 0;
      note.source_symbol = "dead_x";
      note.edited = true;
      note.confidence = 1.0;
      note.technique.dead_note = true;
      beat.is_rest = false;
      markDirtyAndRender();
      return;
    }
    if (/^\d{1,2}$/.test(val)) {
      const fret = parseInt(val, 10);
      if (fret >= 0 && fret <= 24) {
        note.fret = fret;
        note.source_symbol = "manual";
        note.edited = true;
        note.confidence = 1.0;
        note.technique.dead_note = false;
        beat.is_rest = false;
        markDirtyAndRender();
        return;
      }
    }
    toast("品位请输入 0–24 的数字，或输入 *（按和弦拨弦）、x（闷音）", "error");
    renderActiveBar();
  }

  function renderTechniqueBar() {
    const bar = activeBarObj();
    if (!bar || !state.selectedNote) {
      els.activeNoteLabel.textContent = "点击任意弦品格可输入 0–24（输入 * 为弹唱拨弦，x 为闷音）";
      els.techButtons.hidden = true;
      return;
    }
    const beat = bar.beats[state.selectedNote.beatIdx];
    const note = beat && (beat.notes || []).find((n) => n.string === state.selectedNote.string);
    if (!note) {
      els.activeNoteLabel.textContent = `第 ${state.selectedNote.beatIdx + 1} 拍 · 第 ${state.selectedNote.string} 弦（空位，输入数字添加音符）`;
      els.techButtons.hidden = true;
      return;
    }
    els.activeNoteLabel.textContent = `第 ${state.selectedNote.beatIdx + 1} 拍 · 第 ${note.string} 弦 ${note.fret} 品`;
    els.techButtons.hidden = false;
    const fx = note.technique || {};
    els.techButtons.querySelectorAll(".chip").forEach((btn) => {
      const k = btn.dataset.tech;
      let active = false;
      if (k === "slide") active = fx.slide && fx.slide !== "none";
      else if (k === "bend") active = (fx.bend_semitones || 0) > 0;
      else if (k === "harmonic") active = fx.harmonic && fx.harmonic !== "none";
      else active = Boolean(fx[k]);
      btn.classList.toggle("active", active);
    });
  }

  function toggleTechnique(kind) {
    const bar = activeBarObj();
    if (!bar || !state.selectedNote) return;
    const beat = bar.beats[state.selectedNote.beatIdx];
    const note = beat && (beat.notes || []).find((n) => n.string === state.selectedNote.string);
    if (!note) return;
    const fx = note.technique;
    if (kind === "slide") fx.slide = fx.slide === "none" ? "shift" : "none";
    else if (kind === "bend") fx.bend_semitones = fx.bend_semitones > 0 ? 0 : 2;
    else if (kind === "harmonic") fx.harmonic = fx.harmonic === "none" ? "natural" : "none";
    else fx[kind] = !fx[kind];
    note.edited = true;
    markDirtyAndRender();
  }

  // ---------- 延迟保存与刷新 ----------

  function markDirtyAndRender(immediateSave = false) {
    state.dirty = true;
    els.btnSaveRefresh.disabled = false;
    renderActiveBar();
    clearTimeout(state.saveTimer);
    if (immediateSave) {
      saveScoreToBackend();
    } else {
      state.saveTimer = setTimeout(() => saveScoreToBackend(), 700);
    }
  }

  async function saveScoreToBackend() {
    if (!state.sessionId || !state.score) return;
    clearTimeout(state.saveTimer);
    try {
      const data = await apiFetch(`/api/sessions/${state.sessionId}/score`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.score),
      });
      state.score = data.score;
      state.summary = data.summary;
      state.dirty = false;
      els.btnSaveRefresh.disabled = true;
      renderSummaryAndIssues();
      renderBarPills();
      renderActiveBar();
      renderPopTabView();
      initAndLoadAlphaTab();
    } catch (err) {
      toast("保存修改失败：" + err.message, "error");
    }
  }

  // ---------- 单小节 VLM 复核 ----------

  async function reviewCurrentBarWithVlm() {
    const bar = activeBarObj();
    if (!bar || !state.sessionId) return;
    setBusy(true, `正在调用视觉模型复核第 ${bar.index + 1} 小节…`);
    try {
      const data = await apiFetch(`/api/sessions/${state.sessionId}/bars/${bar.index}/vlm-review`, {
        method: "POST",
      });
      state.score = data.score;
      state.summary = data.summary;
      renderSummaryAndIssues();
      renderBarPills();
      renderActiveBar();
      renderPopTabView();
      initAndLoadAlphaTab();
      toast(data.message, data.reviewed ? "ok" : "");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      setBusy(false);
    }
  }

  async function clearCurrentSession() {
    const oldId = state.sessionId;
    stopStatusPolling();
    clearTimeout(state.saveTimer);
    if (state.alphaApi) {
      try {
        state.alphaApi.stop();
        state.alphaApi.destroy();
      } catch (_) {}
      state.alphaApi = null;
      state.playerReady = false;
      state.isPlaying = false;
    }
    els.alphaTabHost.innerHTML = "";
    els.popScoreHost.innerHTML = "";
    els.btnPlayPause.disabled = true;
    els.btnPlayPause.textContent = "播放";
    els.btnStop.disabled = true;
    els.playerStatus.textContent = "正在加载试听音源…";

    state.sessionId = null;
    state.files = [];
    state.pages = [];
    state.score = null;
    state.summary = null;
    state.activeBar = 0;
    state.selectedNote = null;
    state.dirty = false;
    els.btnSaveRefresh.disabled = true;

    renderFileQueue();
    els.workbench.hidden = true;
    els.metaBar.hidden = true;
    els.exportGroup.hidden = true;
    els.issuesPanel.hidden = true;
    els.emptyState.hidden = false;

    if (oldId) {
      try {
        await apiFetch(`/api/sessions/${oldId}`, { method: "DELETE" });
      } catch (_) {}
    }
    toast("已清空当前谱面", "ok");
  }

  // ---------- 运行日志查看弹窗 ----------

  async function refreshLogsModal() {
    els.logViewer.textContent = "正在读取日志…";
    try {
      const data = await apiFetch("/api/logs?lines=150");
      els.logFilePath.textContent = `日志文件：${data.log_file || ""}`;
      els.logViewer.textContent =
        data.lines && data.lines.length ? data.lines.join("\n") : "暂无运行日志记录";
      els.logViewer.scrollTop = els.logViewer.scrollHeight;
    } catch (err) {
      els.logViewer.textContent = "读取日志失败：" + err.message;
    }
  }

  function openLogsModal() {
    els.logsModal.hidden = false;
    refreshLogsModal();
  }

  // ---------- 视觉模型配置弹窗 ----------

  function openSettingsModal() {
    syncVlmUiFromSettings();
    els.vlmTestResult.hidden = true;
    els.settingsModal.hidden = false;
  }

  function readVlmForm() {
    const prev = (state.settings && state.settings.vlm) || {};
    return {
      enabled: prev.enabled || false,
      base_url: els.vlmBaseUrl.value.trim() || "http://127.0.0.1:11434/v1",
      api_key: els.vlmApiKey.value.trim(),
      model: getSelectedVlmModel() || prev.model || "qwen2.5vl:7b",
      mode: prev.mode || "hybrid",
      timeout_sec: Math.max(20, parseFloat(els.vlmTimeout.value) || 120),
      max_tokens: prev.max_tokens || 16384,
    };
  }

  async function detectOrTestVlm(detectOnly = false) {
    const vlm = readVlmForm();
    if (detectOnly) vlm.model = "";
    els.btnTestVlm.disabled = true;
    els.btnDetectModels.disabled = true;
    els.vlmTestResult.hidden = false;
    els.vlmTestResult.className = "vlm-test-result";
    els.vlmTestResult.textContent = detectOnly ? "正在检测可用模型列表…" : "正在测试接口连接…";
    try {
      const res = await apiFetch("/api/vlm/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(vlm),
      });
      if (res.models && res.models.length) {
        state.detectedModels = res.models;
        const current = getSelectedVlmModel();
        const nextModel = res.models.includes(current) ? current : res.models[0];
        populateModelDropdown(res.models, nextModel);
      }
      els.vlmTestResult.className = "vlm-test-result " + (res.ok ? "ok" : "fail");
      els.vlmTestResult.textContent =
        detectOnly && res.models && res.models.length
          ? `已检测到 ${res.models.length} 个可用模型，请在上方下拉框选择`
          : res.message;
    } catch (err) {
      els.vlmTestResult.className = "vlm-test-result fail";
      els.vlmTestResult.textContent = err.message;
    } finally {
      els.btnTestVlm.disabled = false;
      els.btnDetectModels.disabled = false;
    }
  }

  async function saveSettingsFromModal() {
    const next = Object.assign({}, state.settings || {}, { vlm: readVlmForm() });
    try {
      state.settings = await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      });
      syncVlmUiFromSettings();
      els.settingsModal.hidden = true;
      toast("视觉模型配置已保存", "ok");
    } catch (err) {
      toast("保存配置失败：" + err.message, "error");
    }
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ---------- 事件绑定 ----------

  function bindEvents() {
    els.dropzone.addEventListener("click", () => els.fileInput.click());
    els.dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        els.fileInput.click();
      }
    });
    els.btnAddMore.addEventListener("click", () => els.fileInput.click());
    els.btnEmptyUpload.addEventListener("click", () => els.fileInput.click());
    els.fileInput.addEventListener("change", (e) => handleFilesChosen(e.target.files));

    ["dragenter", "dragover"].forEach((evt) => {
      els.dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        els.dropzone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      els.dropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        els.dropzone.classList.remove("dragover");
      });
    });
    els.dropzone.addEventListener("drop", (e) => {
      if (e.dataTransfer && e.dataTransfer.files) handleFilesChosen(e.dataTransfer.files);
    });

    els.btnRecognize.addEventListener("click", runRecognition);
    els.btnCancelRecognize.addEventListener("click", cancelActiveRecognition);
    els.btnLoadDemo.addEventListener("click", loadDemoSession);
    els.btnEmptyDemo.addEventListener("click", loadDemoSession);
    if (els.btnImportJson && els.jsonFileInput) {
      els.btnImportJson.addEventListener("click", () => els.jsonFileInput.click());
      els.jsonFileInput.addEventListener("change", (e) => {
        if (e.target.files && e.target.files[0]) handleJsonImport(e.target.files[0]);
      });
    }
    els.selEngineMode.addEventListener("change", updateVlmInlineHint);

    // 曲目元信息即时联动
    els.metaTitle.addEventListener("change", () => {
      if (!state.score) return;
      state.score.metadata.title = els.metaTitle.value.trim() || "未命名吉他谱";
      markDirtyAndRender();
    });
    els.metaArtist.addEventListener("change", () => {
      if (!state.score) return;
      state.score.metadata.artist = els.metaArtist.value.trim();
      markDirtyAndRender();
    });
    els.metaTempo.addEventListener("change", () => {
      if (!state.score) return;
      const bpm = Math.max(30, Math.min(280, parseInt(els.metaTempo.value, 10) || 100));
      state.score.metadata.tempo = bpm;
      els.metaTempo.value = bpm;
      markDirtyAndRender();
    });
    els.metaCapo.addEventListener("change", () => {
      const track = activeTrack();
      if (!track) return;
      track.capo = parseInt(els.metaCapo.value, 10) || 0;
      markDirtyAndRender(true);
    });
    els.metaKey.addEventListener("change", () => {
      if (!state.score) return;
      state.score.metadata.key_signature = els.metaKey.value;
      markDirtyAndRender();
    });

    // 导出按钮
    els.exportGroup.querySelectorAll("[data-export]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!state.sessionId) return;
        if (state.dirty) await saveScoreToBackend();
        const fmt = btn.dataset.export;
        window.location.href = `/api/sessions/${state.sessionId}/export/${fmt}`;
      });
    });

    // 播放控制
    els.btnPlayPause.addEventListener("click", () => {
      if (state.alphaApi) state.alphaApi.playPause();
    });
    els.btnStop.addEventListener("click", () => {
      if (state.alphaApi) state.alphaApi.stop();
    });
    els.selPlaybackSpeed.addEventListener("change", () => {
      if (state.alphaApi) state.alphaApi.playbackSpeed = parseFloat(els.selPlaybackSpeed.value) || 1.0;
    });
    els.selStaveProfile.addEventListener("change", () => {
      syncScoreDisplayMode();
    });
    els.chkMetronome.addEventListener("change", () => {
      if (state.alphaApi) state.alphaApi.metronomeVolume = els.chkMetronome.checked ? 1 : 0;
    });

    // 视图切换
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        els.splitContainer.className = "split-container layout-" + btn.dataset.layout;
        if (state.alphaApi && btn.dataset.layout !== "editor") {
          setTimeout(() => state.alphaApi.render(), 50);
        }
      });
    });

    els.btnSaveRefresh.addEventListener("click", () => saveScoreToBackend());
    els.btnClearScore.addEventListener("click", clearCurrentSession);
    els.btnClearSession.addEventListener("click", clearCurrentSession);

    // 小节切换与增删
    els.btnPrevBar.addEventListener("click", () => selectBar(state.activeBar - 1));
    els.btnNextBar.addEventListener("click", () => selectBar(state.activeBar + 1));
    els.btnAddBar.addEventListener("click", () => {
      const track = activeTrack();
      if (!track) return;
      const ref = activeBarObj();
      const idx = track.bars.length;
      track.bars.push({
        index: idx,
        time_numerator: ref ? ref.time_numerator : 4,
        time_denominator: ref ? ref.time_denominator : 4,
        tempo: null,
        section: "",
        repeat_start: false,
        repeat_end: 0,
        is_anacrusis: false,
        beats: [
          {
            id: "b" + Math.random().toString(16).slice(2, 10),
            duration: { base: 1, dots: 0, tuplet_num: 1, tuplet_den: 1 },
            is_rest: true,
            notes: [],
            chord: null,
            chord_diagram: null,
            strum: "none",
            lyric: "",
            text: "",
            dynamic: "f",
            confidence: 1.0,
            bbox: null,
          },
        ],
        source_slice: null,
        system_index: ref ? ref.system_index : 0,
        warnings: [],
      });
      state.activeBar = idx;
      markDirtyAndRender(true);
    });
    els.btnDeleteBar.addEventListener("click", () => {
      const track = activeTrack();
      if (!track || track.bars.length <= 1) return;
      track.bars.splice(state.activeBar, 1);
      track.bars.forEach((b, i) => (b.index = i));
      state.activeBar = Math.max(0, state.activeBar - 1);
      markDirtyAndRender(true);
    });

    els.selBarMeter.addEventListener("change", () => {
      const bar = activeBarObj();
      if (!bar) return;
      const [num, den] = els.selBarMeter.value.split("/").map((v) => parseInt(v, 10));
      bar.time_numerator = num;
      bar.time_denominator = den;
      markDirtyAndRender();
    });
    els.inpBarSection.addEventListener("change", () => {
      const bar = activeBarObj();
      if (!bar) return;
      bar.section = els.inpBarSection.value.trim();
      markDirtyAndRender();
    });
    els.btnAddBeat.addEventListener("click", () => {
      const bar = activeBarObj();
      if (!bar) return;
      const last = bar.beats[bar.beats.length - 1];
      bar.beats.push({
        id: "b" + Math.random().toString(16).slice(2, 10),
        duration: last ? Object.assign({}, last.duration) : { base: 8, dots: 0, tuplet_num: 1, tuplet_den: 1 },
        is_rest: true,
        notes: [],
        chord: null,
        chord_diagram: null,
        strum: "none",
        lyric: "",
        text: "",
        dynamic: "f",
        confidence: 1.0,
        bbox: null,
      });
      markDirtyAndRender();
    });

    els.techButtons.querySelectorAll(".chip").forEach((btn) => {
      btn.addEventListener("click", () => toggleTechnique(btn.dataset.tech));
    });

    els.btnViewFullPage.addEventListener("click", () => {
      const bar = activeBarObj();
      const pageIdx = bar && bar.source_slice ? bar.source_slice.page : 0;
      els.fullPageTitle.textContent = `第 ${pageIdx + 1} 页原图`;
      els.fullPageImg.src = `/api/sessions/${state.sessionId}/pages/${pageIdx}?t=${Date.now()}`;
      els.fullPageModal.hidden = false;
    });
    els.btnCloseFullPage.addEventListener("click", () => (els.fullPageModal.hidden = true));
    els.fullPageModal.addEventListener("click", (e) => {
      if (e.target === els.fullPageModal) els.fullPageModal.hidden = true;
    });

    els.btnReviewBarVlm.addEventListener("click", reviewCurrentBarWithVlm);

    // 日志弹窗
    els.btnOpenLogs.addEventListener("click", openLogsModal);
    els.btnCloseLogs.addEventListener("click", () => (els.logsModal.hidden = true));
    els.btnOkLogs.addEventListener("click", () => (els.logsModal.hidden = true));
    els.btnRefreshLogs.addEventListener("click", refreshLogsModal);

    // 设置弹窗（禁止点击遮罩误关，防止鼠标拖拽全选输入框文字时把弹窗关掉）
    els.btnOpenSettings.addEventListener("click", openSettingsModal);
    els.btnCloseSettings.addEventListener("click", () => (els.settingsModal.hidden = true));
    els.btnCancelSettings.addEventListener("click", () => (els.settingsModal.hidden = true));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!els.fullPageModal.hidden) els.fullPageModal.hidden = true;
        else if (!els.logsModal.hidden) els.logsModal.hidden = true;
        else if (!els.settingsModal.hidden) els.settingsModal.hidden = true;
      }
    });
    els.vlmModelSelect.addEventListener("change", () => {
      const isCustom = els.vlmModelSelect.value === "__custom__";
      els.vlmModelCustom.hidden = !isCustom;
      if (isCustom) els.vlmModelCustom.focus();
    });
    els.btnDetectModels.addEventListener("click", () => detectOrTestVlm(true));
    els.btnTestVlm.addEventListener("click", () => detectOrTestVlm(false));
    els.btnSaveSettings.addEventListener("click", saveSettingsFromModal);
    document.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = VLM_PRESETS[btn.dataset.preset];
        if (!p) return;
        els.vlmBaseUrl.value = p.base_url;
        populateModelDropdown(state.detectedModels, p.model);
        if (typeof p.api_key === "string") els.vlmApiKey.value = p.api_key;
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    loadHealthAndSettings();
  });
})();
