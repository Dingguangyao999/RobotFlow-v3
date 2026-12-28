"use strict";

/* ============================================================================
 * RobotFlow v3 · Live Local Studio Client (Hardware Scan, Button Recording Deck,
 * RDS Dataset Quality Audit, π0.5 Weight Merger, Live Train & Rollout Console)
 * Works 100% offline in static mode (zero external requests); activates live
 * controls automatically when served by studio_server.py on 127.0.0.1.
 * ============================================================================ */

const STUDIO = {
  online: false,
  checked: false,
  version: "",
  port: null,
  planRev: 0,
  gpu: { available: false, gpus: [] },
  hwScan: null,
  identityReport: null,
  camSnapshots: {}, // `${cam.type}:${cam.index}` -> { url, ts, error }
  session: {
    sessionId: "",
    lifecycle: "IDLE",
    running: false,
    stage: "",
    mode: "manual",
    variantId: "",
    elapsedS: 0,
    returncode: null,
    seq: 0,
    recordState: {
      status: "idle",
      episodeIndex: null,
      episodeOrdinal: 0,
      savedCount: 0,
      discardedCount: 0,
      homeSet: false,
      keyboardBackend: "unknown",
      episodeElapsedS: 0,
      avgEpisodeS: NoneSafe(),
      manual: true,
    },
    rolloutState: { status: "idle", ready: false, appliedTask: "", completedSegments: 0 },
    deployedSnapshot: null,
    metrics: [],
    tail: [],
    logFile: "",
  },
  lastDeployedSnapshot: null,
  lastScoredSessionId: "",
  recordMode: "manual", // "manual" | "standard"
  recordUnlimited: true,
  recordHotkeys: true,
  recordTaskIdx: "",
  recordCustomTask: "",
  recordPreviewCmd: "",
  datasetDirInfo: null,
  replayEpisode: 0,
  ptyInput: "",
  episodeNotes: [], // [{ ep, bad, note, ts }]
  episodeNoteDraft: "",
  confirmDevice: "",
  trainVariantId: "",
  trainLogPath: "",
  importedTrainMetrics: null, // kept separate from live session.metrics
  rolloutVariantId: "",
  rolloutTaskInput: "",
  rolloutVqaInput: "",
  qualityReport: null,
  qualityFilter: "ALL", // ALL | EXCLUDE | REVIEW | PASS
  mergeForm: { ckptA: "", ckptB: "", outputDir: "", alpha: 0.5 },
  mergeResult: null,
  sse: null,
  pollTimer: null,
  pollBackoffMs: 3500,
};

function NoneSafe() {
  return null;
}

function studioAuthToken() {
  try {
    if (typeof document !== "undefined" && document.querySelector) {
      const m = document.querySelector('meta[name="rf-studio-token"]');
      return m ? (m.getAttribute("content") || "").trim() : "";
    }
  } catch {}
  return "";
}

function studioIsHttpLocal() {
  try {
    const loc = window.location;
    return (
      loc &&
      (loc.protocol === "http:" || loc.protocol === "https:") &&
      ["127.0.0.1", "localhost", "::1"].includes(loc.hostname) &&
      Boolean(studioAuthToken())
    );
  } catch {
    return false;
  }
}

function studioInvalidatePlanState(scope = "all") {
  STUDIO.planRev += 1;
  STUDIO.recordPreviewCmd = "";
  if (scope === "all" || scope === "hardware") {
    STUDIO.confirmDevice = "";
    STUDIO.identityReport = null;
    for (const entry of Object.values(STUDIO.camSnapshots)) {
      if (entry?.url && typeof URL !== "undefined" && URL.revokeObjectURL) {
        try { URL.revokeObjectURL(entry.url); } catch {}
      }
    }
    STUDIO.camSnapshots = {};
  }
  if (scope === "all" || scope === "dataset") {
    STUDIO.datasetDirInfo = null;
    STUDIO.qualityReport = null;
    STUDIO.episodeNotes = [];
  }
  if (scope === "all" || scope === "task") {
    STUDIO.recordTaskIdx = "";
    STUDIO.recordCustomTask = "";
    STUDIO.rolloutTaskInput = "";
  }
}

function studioCamKey(cam) {
  return `${cam?.type || "opencv"}:${String(cam?.index ?? "")}`;
}

async function studioApi(url, opts = {}) {
  const token = studioAuthToken();
  const method = (opts.method || "GET").toUpperCase();
  const headers = { ...(opts.headers || {}) };
  if (token) headers["X-RobotFlow-Token"] = token;
  if (method === "POST" && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(url, { ...opts, method, headers });
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    throw new Error(`服务端返回了非法 JSON (${res.status}): ${text.slice(0, 120)}`);
  }
  if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
  return data;
}

function studioAdoptSessionSnapshot(snap) {
  if (!snap || typeof snap !== "object") return false;
  const cur = STUDIO.session;
  // Never let an older health poll overwrite a newer SSE state for the same session
  if (
    cur &&
    cur.sessionId &&
    snap.sessionId === cur.sessionId &&
    (snap.seq || 0) < (cur.seq || 0) &&
    snap.lifecycle === cur.lifecycle
  ) {
    return false;
  }
  STUDIO.session = snap;
  if (snap.deployedSnapshot && snap.stage === "rollout") {
    STUDIO.lastDeployedSnapshot = {
      ...snap.deployedSnapshot,
      sessionId: snap.sessionId,
      appliedTask: snap.rolloutState?.appliedTask || snap.deployedSnapshot.task,
      completedSegments: snap.rolloutState?.completedSegments || 0,
    };
  }
  return true;
}

function studioIsEditingInput() {
  try {
    const el = document.activeElement;
    if (!el) return false;
    const tag = (el.tagName || "").toUpperCase();
    return ["INPUT", "TEXTAREA", "SELECT"].includes(tag) || Boolean(el.isContentEditable);
  } catch {
    return false;
  }
}

function studioUpdateTopBadge() {
  const el = $("studioStatus");
  if (!el) return;
  if (!STUDIO.online) {
    el.innerHTML = `<span class="tag">离线规划模式</span>`;
    return;
  }
  const g = STUDIO.gpu?.gpus?.[0];
  const gpuTxt = g
    ? `GPU ${Math.round(g.mem_used_mib || 0)}/${Math.round(g.mem_total_mib || 0)} MiB · ${Math.round(g.util_pct || 0)}% · ${Math.round(g.temp_c || 0)}°C`
    : "CPU / 无 GPU";
  const sessTxt = STUDIO.session.running
    ? `<span class="tag good">运行中: ${esc(STUDIO.session.stage)} (${STUDIO.session.elapsedS}s)</span>`
    : `<span class="tag good">Studio v${esc(STUDIO.version || "3.0")} 联机</span>`;
  el.innerHTML = `${sessTxt}<span class="tag blue">${esc(gpuTxt)}</span>`;
}

function studioPatchLiveDom() {
  const box = typeof document !== "undefined" ? document.getElementById("studioLogPre") : null;
  if (box) {
    box.textContent = (STUDIO.session.tail || []).slice(-100).map((x) => x.text).join("\n") || "（尚无会话输出）";
    box.scrollTop = box.scrollHeight;
  }
  const lossHost = typeof document !== "undefined" ? document.getElementById("studioLiveLossHost") : null;
  if (lossHost) {
    const pts = STUDIO.session.stage === "train" && STUDIO.session.metrics?.length
      ? STUDIO.session.metrics
      : (STUDIO.importedTrainMetrics?.points || STUDIO.session.metrics || []);
    lossHost.innerHTML = studioRenderMiniLossSvg(pts);
  }
  studioUpdateTopBadge();
}

function studioConnectSse() {
  if (!STUDIO.online || typeof EventSource === "undefined") return;
  if (STUDIO.sse) {
    try { STUDIO.sse.close(); } catch {}
  }
  const tok = encodeURIComponent(studioAuthToken());
  const es = new EventSource(`/api/session/stream?token=${tok}`);
  es.addEventListener("state", (ev) => {
    try {
      const snap = JSON.parse(ev.data);
      if (studioAdoptSessionSnapshot(snap)) {
        if (studioIsEditingInput()) studioPatchLiveDom();
        else render(false);
      }
    } catch {}
  });
  es.addEventListener("line", (ev) => {
    try {
      const entry = JSON.parse(ev.data);
      if (entry.sessionId && STUDIO.session.sessionId && entry.sessionId !== STUDIO.session.sessionId) return;
      const curTail = STUDIO.session.tail || [];
      if (curTail.length && curTail[curTail.length - 1].seq === entry.seq) return;
      STUDIO.session.tail = [...curTail.slice(-119), entry];
      if (entry.seq) STUDIO.session.seq = Math.max(STUDIO.session.seq || 0, entry.seq);
      studioPatchLiveDom();
    } catch {}
  });
  es.addEventListener("resync", () => {
    try { es.close(); } catch {}
    STUDIO.sse = null;
    studioApi("/api/session/status")
      .then((snap) => {
        studioAdoptSessionSnapshot(snap);
        render(false);
        studioConnectSse();
      })
      .catch(() => {});
  });
  es.onerror = () => {
    // Allow automatic reconnect; next health tick will resync state
  };
  STUDIO.sse = es;
}

async function studioRefreshHealth(quiet = true) {
  if (!studioIsHttpLocal()) {
    STUDIO.online = false;
    STUDIO.checked = true;
    studioUpdateTopBadge();
    return;
  }
  try {
    const h = await studioApi("/api/health");
    const wasOnline = STUDIO.online;
    STUDIO.online = Boolean(h.ok);
    STUDIO.checked = true;
    STUDIO.version = h.studioVersion || "3.0.1";
    STUDIO.port = h.port || null;
    STUDIO.gpu = h.gpu || { available: false, gpus: [] };
    STUDIO.pollBackoffMs = 3500;
    const prevRunning = STUDIO.session.running;
    const prevSeq = STUDIO.session.seq;
    if (h.session) studioAdoptSessionSnapshot(h.session);
    studioUpdateTopBadge();
    if (STUDIO.online && !wasOnline) {
      studioConnectSse();
      render(false);
    } else if (STUDIO.session.running && (prevRunning !== STUDIO.session.running || prevSeq !== STUDIO.session.seq)) {
      if (studioIsEditingInput()) studioPatchLiveDom();
      else render(false);
    }
  } catch (e) {
    STUDIO.online = false;
    STUDIO.checked = true;
    STUDIO.pollBackoffMs = Math.min(15000, Math.round(STUDIO.pollBackoffMs * 1.5));
    studioUpdateTopBadge();
    if (!quiet) showNotice(`Studio 本地服务未连接: ${e.message}`, true);
  }
}

function studioSchedulePoll() {
  if (typeof setTimeout === "undefined" || !studioIsHttpLocal()) return;
  STUDIO.pollTimer = setTimeout(async () => {
    await studioRefreshHealth(true);
    studioSchedulePoll();
  }, STUDIO.pollBackoffMs);
}

function studioInit() {
  if (!studioIsHttpLocal()) {
    STUDIO.checked = true;
    studioUpdateTopBadge();
    return;
  }
  studioRefreshHealth(true).then(() => {
    if (!STUDIO.pollTimer) studioSchedulePoll();
  });
}

/* ---------- Live SVG Mini Loss Curve ---------- */

function studioRenderMiniLossSvg(points) {
  if (!points || points.length < 2) {
    return `<div class="empty">运行训练或载入 train.log 后，此处自动绘制实时 Loss 曲线。</div>`;
  }
  const W = 700, H = 200, padL = 56, padR = 20, padT = 16, padB = 30;
  const xs = points.map((p) => p.step);
  const ys = points.map((p) => p.loss);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const spanX = Math.max(1, maxX - minX);
  const spanY = Math.max(1e-6, maxY - minY);
  const sx = (x) => padL + ((x - minX) / spanX) * (W - padL - padR);
  const sy = (y) => padT + (1 - (y - minY) / spanY) * (H - padT - padB);
  const d = points.map((p, i) => `${i === 0 ? "M" : "L"}${sx(p.step).toFixed(1)},${sy(p.loss).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return `<div class="chart-wrap"><svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="实时训练 Loss 曲线">
    <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#cbd5d8"/>
    <line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#cbd5d8"/>
    <path d="${d}" fill="none" stroke="#1c7a74" stroke-width="2.2"/>
    <circle cx="${sx(last.step).toFixed(1)}" cy="${sy(last.loss).toFixed(1)}" r="4" fill="#0f5d58"/>
    <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" font-size="11" fill="#4f6b6e">${maxY.toFixed(4)}</text>
    <text x="${padL - 6}" y="${H - padB}" text-anchor="end" font-size="11" fill="#4f6b6e">${minY.toFixed(4)}</text>
    <text x="${padL}" y="${H - 8}" font-size="11" fill="#4f6b6e">step ${minX}</text>
    <text x="${W - padR}" y="${H - 8}" text-anchor="end" font-size="11" fill="#4f6b6e">step ${last.step} · loss ${last.loss.toFixed(4)}</text>
  </svg></div>`;
}

/* ---------- Panel Builders for Each Workflow Stage ---------- */

function studioOfflineBanner() {
  if (STUDIO.online) return "";
  return `<div class="tip"><b>离线静态模式：</b>当前可直接规划配置并导出脚本；如需启用<b>按键式数采、实时相机快照、RDS 数据质量体检、一键训练与按键式推理台</b>，请在本机终端运行 <code>bash launch_studio.sh</code> 后用浏览器打开 <code>http://127.0.0.1:8765</code>。</div>`;
}

function studioIdentityStatusHtml() {
  const rep = STUDIO.identityReport;
  if (!rep) return "";
  const issues = [];
  if (rep.missing_ids?.length) issues.push(`未登记物理身份/序列号: ${rep.missing_ids.join(", ")}`);
  if (rep.follower?.issue) issues.push(`从臂标定: ${rep.follower.issue}`);
  if (rep.leader?.issue) issues.push(`主臂标定: ${rep.leader.issue}`);
  if (rep.follower?.digest && !rep.follower_matches) issues.push("从臂标定摘要与当前方案不一致，请核对后同步");
  if (!issues.length) {
    return `<div class="tip section"><b>设备身份与标定核验通过：</b>核对码 <code>${esc(rep.confirm_device)}</code>${rep.follower?.digest ? ` · 从臂标定摘要 <code>${esc(rep.follower.digest.slice(0, 12))}…</code> 已匹配` : ""}。</div>`;
  }
  return `<div class="warning section"><b>实机启动前待处理项（robotflow.py 门禁要求）：</b>${esc(issues.join("；"))}。当前核对码：<code>${esc(rep.confirm_device)}</code></div>`;
}

function studioHardwareScanPanel() {
  const p = STATE.plan;
  const hw = currentRobot(p);
  const s = STUDIO.hwScan;
  const portKeys = hw.portKeys || [];
  const isSerialHw = hw.bus === "serial" && portKeys.length > 0;
  const isCanHw = hw.bus === "can" && portKeys.length > 0;

  const serialAssignBtns = (devPath) => {
    if (!isSerialHw) return `<span class="tiny">当前本体 (${esc(hw.title)}) 不使用串口自动回填</span>`;
    const btns = [];
    portKeys.forEach((pk, idx) => {
      const label = portKeys.length > 1 ? `从臂#${idx + 1}(${pk.split(".")[0]})` : "填从臂";
      btns.push(uiBtn("studioFillPort", label, `${idx}|${devPath}`, "small"));
    });
    if (hw.teacher) {
      portKeys.forEach((pk, idx) => {
        const label = portKeys.length > 1 ? `主臂#${idx + 1}(${pk.split(".")[0]})` : "填主臂";
        btns.push(uiBtn("studioFillLeader", label, `${idx}|${devPath}`, "small"));
      });
    }
    return `<div class="row">${btns.join("")}</div>`;
  };

  const canAssignBtns = (ifaceName) => {
    if (!isCanHw) return "";
    const btns = [];
    portKeys.forEach((pk, idx) => {
      const label = portKeys.length > 1 ? `从臂#${idx + 1}` : "填从臂 CAN";
      btns.push(uiBtn("studioFillPort", label, `${idx}|${ifaceName}`, "small"));
    });
    if (hw.teacher) {
      portKeys.forEach((pk, idx) => {
        const label = portKeys.length > 1 ? `主臂#${idx + 1}` : "填主臂 CAN";
        btns.push(uiBtn("studioFillLeader", label, `${idx}|${ifaceName}`, "small"));
      });
    }
    return `<div class="row">${btns.join("")}</div>`;
  };

  const body = s
    ? `<div class="three">
        <div class="mini-card">
          <strong>串口设备 (/dev/serial/by-id)</strong>
          ${s.serial_by_id.length
            ? s.serial_by_id.map((x) => `<div class="scan-item"><code>${esc(x.path)}</code>${serialAssignBtns(x.path)}</div>`).join("")
            : `<p class="tiny">未检测到 USB 串口设备</p>`}
        </div>
        <div class="mini-card">
          <strong>V4L2 相机设备 (by-path / by-id)</strong>
          ${(s.cameras_by_path.length ? s.cameras_by_path : s.cameras_by_id).length
            ? (s.cameras_by_path.length ? s.cameras_by_path : s.cameras_by_id).map((x) => `<div class="scan-item"><code>${esc(x.path)}</code><div class="row">${p.cameras.map((cam, cIdx) => cam.type === "opencv" ? uiBtn("studioFillCam", `填 ${cam.key}`, `${cIdx}|${x.path}`, "small") : "").join("") || `<span class="tiny">无 OpenCV 相机槽位</span>`}</div></div>`).join("")
            : `<p class="tiny">未检测到 V4L2 相机</p>`}
        </div>
        <div class="mini-card">
          <strong>CAN 总线与 GPU</strong>
          ${s.can_interfaces.length
            ? s.can_interfaces.map((c) => `<div class="scan-item"><code>${esc(c.name)}</code> ${uiTag(c.state)}${canAssignBtns(c.name)}</div>`).join("")
            : `<p class="tiny">未检测到 SocketCAN 接口</p>`}
          ${s.gpu?.gpus?.length
            ? s.gpu.gpus.map((g) => `<div class="scan-item"><b>${esc(g.name)}</b><br><span class="tiny">${Math.round(g.mem_used_mib)}/${Math.round(g.mem_total_mib)} MiB · ${Math.round(g.util_pct)}% · ${Math.round(g.temp_c)}°C</span></div>`).join("")
            : `<p class="tiny">未检测到 NVIDIA GPU</p>`}
        </div>
      </div>`
    : `<p class="help">点击右上角按钮即可只读扫描本机串口、多摄 <code>by-path</code>/<code>by-id</code>、CAN 接口与 GPU 状态，并按当前本体总线与左右臂配置一键回填。</p>`;
  return uiPanel(
    "本机硬件一键扫描与标定核对（借鉴 LeLab / LeStudio / Hibiscus）",
    `${studioOfflineBanner()}${studioIdentityStatusHtml()}${body}`,
    `${uiBtn("studioScanHw", "🔍 扫描本机硬件", "", "small primary", STUDIO.online ? "" : "disabled")}${uiBtn("studioReadIdentity", "🪪 核对设备身份与标定摘要", "", "small", STUDIO.online ? "" : "disabled")}`
  );
}

function studioCamSnapshotHtml(cam, idx) {
  const snap = STUDIO.camSnapshots[studioCamKey(cam)];
  const isOpenCv = cam.type === "opencv";
  return `<div class="row" style="margin-top:8px">
    ${uiBtn("studioCamSnap", isOpenCv ? "📷 网页预览当前画面" : "📷 仅支持 OpenCV 快照", String(idx), "small", STUDIO.online && isOpenCv ? "" : "disabled")}
    ${snap?.error ? `<span class="tiny" style="color:var(--red)">${esc(snap.error)}</span>` : ""}
    ${snap?.ts ? `<span class="tiny">已抓取快照 (${esc(snap.ts)}) · 抓完即释放 V4L2 不占采集</span>` : ""}
  </div>
  ${snap?.url ? `<div class="cam-preview-wrap"><img src="${esc(snap.url)}" alt="相机 #${idx + 1} 实时快照" class="cam-preview"></div>` : ""}`;
}

function studioEffectiveRecordTask(p) {
  const custom = (STUDIO.recordCustomTask || "").trim();
  if (custom) return custom;
  const tasks = [...new Set([p.task, ...(p.collection?.multiTasks || [])].filter(Boolean))];
  if (STUDIO.recordTaskIdx && tasks.includes(STUDIO.recordTaskIdx)) return STUDIO.recordTaskIdx;
  return p.task;
}

function studioRecordDeck() {
  const p = STATE.plan;
  const hw = currentRobot(p);
  const sess = STUDIO.session;
  const activeStage = sess.running ? sess.stage : "";
  const isRecRunning = activeStage === "record";
  const isFieldBusy = ["record", "teleop", "calibrate-robot", "calibrate-teacher", "replay", "viz", "check", "edit-data", "stats"].includes(activeStage);
  const manualSupported = p.hardware === "so101";
  // When actively recording, lock button rendering strictly to immutable running session mode!
  const effectiveRecordMode = isRecRunning ? sess.mode : (manualSupported ? STUDIO.recordMode : "standard");
  const rState = sess.recordState || { status: "idle", episodeIndex: null, episodeOrdinal: 0, savedCount: 0, discardedCount: 0, homeSet: false };
  const tasks = [...new Set([p.task, ...(p.collection?.multiTasks || [])].filter(Boolean))];
  const curTask = studioEffectiveRecordTask(p);
  const isUnlimited = effectiveRecordMode === "manual" && STUDIO.recordUnlimited;
  const targetEps = Math.max(1, Number(p.episodes) || 1);
  const savedCnt = Number(rState.savedCount || 0);
  const displayEp = Math.max(Number(rState.episodeOrdinal || 0), savedCnt);
  const pct = isUnlimited ? 0 : Math.min(100, Math.round((savedCnt / targetEps) * 100));
  const avgS = rState.avgEpisodeS;
  const etaMin = !isUnlimited && avgS && targetEps > savedCnt ? ((targetEps - savedCnt) * avgS / 60).toFixed(1) : null;

  const statusMap = {
    idle: ["待机就绪", ""],
    running: ["采集已启动", "blue"],
    following: ["遥操跟随中", "blue"],
    recording: ["🔴 正在录制回合", "bad"],
    returning: ["↩️ 自动回 Home 中", "warn"],
    holding: ["⏸️ 保持当前位姿", "warn"],
    discarded: ["🗑️ 已丢弃当前回合", "warn"],
    finished: ["采集已结束", "good"],
  };
  const stageMap = {
    record: "按键数采中",
    teleop: "遥操试手感中",
    "calibrate-robot": "从臂标定中",
    "calibrate-teacher": "主臂标定中",
    replay: "真机回放中",
    viz: "Rerun 回看中",
    check: "数据核验中",
    "edit-data": "数据编辑中",
    stats: "重算统计中",
  };
  const [stLabel, stCls] = isRecRunning
    ? (statusMap[rState.status] || [rState.status || "采集中", "blue"])
    : activeStage
      ? [stageMap[activeStage] || `运行中: ${activeStage}`, "blue"]
      : (statusMap[rState.status] || ["待机就绪", ""]);

  const manualButtons = `<div class="deck-grid">
    ${uiBtn("studioKey", "🟢 开始录制 [C]", "start_record", "deck-btn deck-green", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "💾 保存并回 Home [S]", "save_return", "deck-btn deck-teal", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "🗑️ 丢弃重录 [A]", "discard", "deck-btn deck-amber", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "🏠 设为 Home [H]", "set_home", "deck-btn", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "↩️ 一键回 Home [B]", "return_home", "deck-btn", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "🔗 遥操跟随 [T]", "follow", "deck-btn", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "⏸️ 保持力矩 [Esc]", "hold", "deck-btn", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "🛑 安全结束 [Q]", "quit", "deck-btn deck-red", isRecRunning ? "" : "disabled")}
  </div>`;

  const stdButtons = `<div class="deck-grid">
    ${uiBtn("studioKey", "💾 保存并进入下一回合 [N / →]", "save_next", "deck-btn deck-green", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "🗑️ 丢弃并重录本回合 [R / ←]", "discard_rerecord", "deck-btn deck-amber", isRecRunning ? "" : "disabled")}
    ${uiBtn("studioKey", "🛑 安全结束并保存 [Q / Esc]", "stop_quit", "deck-btn deck-red", isRecRunning ? "" : "disabled")}
  </div>`;

  const dirInfo = STUDIO.datasetDirInfo;
  let dirAlertHtml = "";
  if (dirInfo) {
    if (dirInfo.is_symlink) {
      dirAlertHtml = `<div class="error section"><b>安全拒绝：</b>目标目录为符号链接 <code>${esc(dirInfo.path)}</code>，请更换真实目录。</div>`;
    } else if (dirInfo.exists && dirInfo.has_info) {
      dirAlertHtml = `<div class="${p.collection.resume ? "tip" : "warning"} section">
        <b>目录已存在数据集：</b><code>${esc(dirInfo.path)}</code> · 已有 <b>${dirInfo.total_episodes ?? "?"}</b> 回合 / ${dirInfo.total_frames ?? "?"} 帧 (${dirInfo.fps ?? "?"} fps · ${dirInfo.size_mb ?? 0} MB · 视角 ${(dirInfo.cameras || []).join("/") || "—"}) · ${dirInfo.has_source_card ? "含来源凭据" : "无来源凭据（续采需先 bind-data）"}。
        ${p.collection.resume
          ? uiTag("已开启续采模式 (--resume=true)", "good")
          : `<div class="row" style="margin-top:6px">
              ${uiBtn("studioEnableResume", "🔄 切为续采模式 (--resume=true)", "", "small primary")}
              ${uiBtn("studioNewTimestampDir", "🕒 自动生成新时间戳目录", "", "small")}
            </div>`}
      </div>`;
    } else if (dirInfo.exists) {
      dirAlertHtml = `<div class="warning section">
        <b>目录已存在但非完整数据集：</b><code>${esc(dirInfo.path)}</code>（${dirInfo.size_mb ?? 0} MB）。建议更换新目录防止冲突：
        ${uiBtn("studioNewTimestampDir", "🕒 生成新时间戳目录", "", "small")}
      </div>`;
    } else {
      dirAlertHtml = `<div class="tip section"><b>目录检查通过：</b><code>${esc(dirInfo.path)}</code> 尚不存在，可直接新建采集${p.collection.resume ? "（注意：当前勾选了续采，新建目录请取消续采）" : ""}。</div>`;
    }
  }

  const camSnaps = p.cameras.map((c, idx) => ({ cam: c, idx, snap: STUDIO.camSnapshots[studioCamKey(c)] })).filter((x) => x.snap && (x.snap.url || x.snap.error));
  const camStripHtml = camSnaps.length
    ? `<div class="cam-strip section">${camSnaps.map(({ cam, idx, snap }) => `<div class="cam-strip-item">
        <div class="between"><strong>#${idx + 1} ${esc(cam.key)}</strong><span class="tiny">${esc(snap.ts || "")}</span></div>
        ${snap.url ? `<img src="${esc(snap.url)}" alt="${esc(cam.key)} 预览" class="cam-preview">` : `<p class="tiny" style="color:var(--red)">${esc(snap.error)}</p>`}
      </div>`).join("")}</div>`
    : "";

  const badEps = [...new Set(STUDIO.episodeNotes.filter((x) => x.bad).map((x) => x.ep))].sort((a, b) => a - b);
  const notesHtml = STUDIO.episodeNotes.length
    ? `<div class="row section" style="gap:6px">
        ${STUDIO.episodeNotes.slice(0, 20).map((x) => `<span class="flag-pill ${x.bad ? "bad" : "good"}">ep ${x.ep} ${x.bad ? "⚠ 待删" : "★ 良好"}${x.note ? ` · ${esc(x.note)}` : ""}</span>`).join("")}
        ${badEps.length ? uiBtn("studioApplyFlaggedDelete", `🧹 填入待删 (${badEps.join(",")})`, badEps.join(","), "small primary") : ""}
        ${uiBtn("studioClearFlags", "清空备注", "", "small ghost")}
      </div>`
    : "";

  const fieldLogStages = new Set(["record", "teleop", "calibrate-robot", "calibrate-teacher", "replay", "viz", "check", "edit-data", "stats"]);
  const showTail = fieldLogStages.has(sess.stage) ? sess.tail : [];
  const rawInputAllowed = isFieldBusy && ["record", "calibrate-robot", "calibrate-teacher"].includes(activeStage);
  const lekiwiBlocked = p.hardware === "lekiwi";

  const body = `
    ${studioOfflineBanner()}
    ${studioIdentityStatusHtml()}
    ${lekiwiBlocked ? `<div class="warning section"><b>多本体能力提示：</b>LeKiwi 需要 9 通道机械臂+底盘复合控制，当前单臂遥操适配器暂禁实时数采/遥操（仍可用于离线规划、数据体检与模型训练）。</div>` : ""}
    <div class="deck-status-bar">
      <div class="row">
        ${uiTag(stLabel, stCls)}
        ${uiTag(`第 ${displayEp} 条${rState.episodeIndex != null ? ` (索引 ep ${rState.episodeIndex})` : ""} / ${isUnlimited ? "不限" : targetEps}`, "blue")}
        ${effectiveRecordMode === "manual" ? uiTag(rState.homeSet ? "🏠 Home 已设" : "🏠 未设 Home", rState.homeSet ? "good" : "") : ""}
        ${isRecRunning && rState.keyboardBackend === "pynput" ? uiTag("⚠ 键盘由全局 pynput 接管", "warn") : ""}
        ${savedCnt ? uiTag(`本次已存 ${savedCnt}`, "good") : ""}
        ${rState.discardedCount ? uiTag(`重录 ${rState.discardedCount}`, "warn") : ""}
        ${rState.episodeElapsedS ? uiTag(`本条 ${rState.episodeElapsedS}s`, "bad") : ""}
        ${avgS ? uiTag(`均时 ${avgS}s${etaMin ? ` · 预计余 ${etaMin}m` : ""}`) : ""}
        ${uiTag(`会话 ${fieldLogStages.has(sess.stage) ? sess.elapsedS : 0}s`)}
        ${uiTag(p.collection.displayData ? `${(p.collection.displayMode || "rerun").toUpperCase()} 预览开` : "无可视化预览", p.collection.displayData ? "good" : "")}
        ${p.collection.resume ? uiTag("续采模式", "warn") : ""}
        ${p.collection.playSounds ? uiTag("语音播报开", "blue") : ""}
      </div>
      <div class="row">
        ${isFieldBusy
          ? `${uiBtn("studioStop", "⏹ 优雅停止 (SIGINT)", "", "small danger")}${uiBtn("studioForceStop", "⚡ 强停", "", "small ghost")}`
          : uiBtn("studioStartRecord", "▶ 启动按键式数采", "", "primary", STUDIO.online && !lekiwiBlocked ? "" : "disabled")}
      </div>
    </div>
    ${!isUnlimited ? `<div class="progress-track" title="采集进度 ${savedCnt}/${targetEps}"><div class="progress-fill" style="width:${pct}%"></div></div>` : ""}
    <div class="deck-toolbar section">
      ${uiBtn("studioStartTeleop", "🕹️ 遥操试手感", "", "small", STUDIO.online && !isFieldBusy && hw.teacher && !lekiwiBlocked ? "" : "disabled")}
      ${uiBtn("studioCalibrateRobot", "⚖️ 标定从臂", "", "small", STUDIO.online && !isFieldBusy ? "" : "disabled")}
      ${uiBtn("studioCalibrateTeacher", "⚖️ 标定主臂", "", "small", STUDIO.online && !isFieldBusy && hw.teacher ? "" : "disabled")}
      ${uiBtn("studioSnapAllCams", "📷 刷新全部 OpenCV 相机预检", "", "small", STUDIO.online && !isFieldBusy ? "" : "disabled")}
      ${uiBtn("studioInspectDir", "🔎 检查目录状态", "", "small", STUDIO.online ? "" : "disabled")}
      ${uiBtn("studioNewTimestampDir", "🕒 新批次时间戳目录", "", "small")}
      ${uiBtn("studioPreviewRecordCmd", "👁️ 预览实际命令", "", "small", STUDIO.online ? "" : "disabled")}
    </div>
    ${dirAlertHtml}
    ${camStripHtml}
    ${STUDIO.recordPreviewCmd ? `<div class="cmd-preview-box section">
      <div class="between" style="margin-bottom:6px">
        <strong style="font-size:12px">当前现场配置对应的真实 CLI 命令（只读预览，不会自动授权）</strong>
        <div class="row">
          ${uiBtn("studioCopyPreviewCmd", "复制命令", "", "small")}
          ${uiBtn("studioHidePreviewCmd", "收起", "", "small ghost")}
        </div>
      </div>
      <code>${esc(STUDIO.recordPreviewCmd)}</code>
    </div>` : ""}
    <div class="three fields">
      <label class="field">按键控制模式${isRecRunning ? "（采集中已锁定）" : manualSupported ? "" : `（${esc(hw.title)} 自动用通用模式）`}
        <select data-studio="recordMode" ${manualSupported && !isRecRunning ? "" : "disabled"}>
          <option value="manual" ${effectiveRecordMode === "manual" ? "selected" : ""}>SO-ARM 手动按键 + Home 控制 (H/B/T/C/S/A/Q)</option>
          <option value="standard" ${effectiveRecordMode === "standard" ? "selected" : ""}>LeRobot 通用多本体按键 (N/→ 保存 · R/← 重录 · Q/Esc 结束)</option>
        </select>
      </label>
      <label class="field">本批采集任务指令（可下拉选池、轮换或下方直改）
        <div class="row">
          <select data-studio="recordTaskIdx" style="flex:1" ${isRecRunning ? "disabled" : ""}>
            ${tasks.map((t) => `<option value="${esc(t)}" ${(STUDIO.recordTaskIdx || p.task) === t ? "selected" : ""}>${esc(t)}</option>`).join("")}
          </select>
          ${tasks.length > 1 ? uiBtn("studioNextTask", "⏭ 下一条", "", "small", isRecRunning ? "disabled" : "") : ""}
        </div>
      </label>
      <label class="field">设备安全核对码（需先核对身份与标定）
        <div class="row">
          <input data-studio="confirmDevice" value="${esc(STUDIO.confirmDevice)}" placeholder="点右侧核对身份与标定" style="flex:1">
          ${uiBtn("studioReadIdentity", "核对读取", "", "small", STUDIO.online ? "" : "disabled")}
        </div>
      </label>
    </div>
    <div class="three fields">
      <label class="field">临时覆盖任务指令（留空则用上方下拉所选）
        <input data-studio="recordCustomTask" value="${esc(STUDIO.recordCustomTask)}" placeholder="${esc(curTask)}" ${isRecRunning ? "disabled" : ""}>
      </label>
      <label class="field" style="justify-content:end">
        <span class="row" style="padding:8px 0">
          <label class="check"><input type="checkbox" data-studio="recordUnlimited" ${STUDIO.recordUnlimited ? "checked" : ""} ${isRecRunning ? "disabled" : ""}> 手动模式不限回合数 (num_episodes=0)</label>
        </span>
      </label>
      <label class="field" style="justify-content:end">
        <span class="row" style="padding:8px 0">
          <label class="check"><input type="checkbox" data-studio="recordHotkeys" ${STUDIO.recordHotkeys ? "checked" : ""}> 启用本页单键快捷键（忽略 Ctrl/Alt/Cmd 组合键）</label>
        </span>
      </label>
    </div>
    <div class="section">
      <div class="between" style="margin-bottom:8px">
        <strong style="font-size:13px">可视化按键操作区（绑定当前会话 ID 投递 PTY；务必保持独立物理急停可用）</strong>
        <small class="tiny">采集结束会自动调用 robotflow.py 校验并写入来源凭据 robotflow_source.json</small>
      </div>
      ${effectiveRecordMode === "manual" ? manualButtons : stdButtons}
    </div>
    <div class="two section" style="padding:10px 12px;border-radius:10px;background:#f7faf9;border:1px solid var(--line)">
      <div class="stack" style="gap:6px">
        <strong style="font-size:12.5px">采后即时复核（回看曲线 / 经完整校验后真机回放）</strong>
        <div class="row">
          <span class="tiny">0 起回合索引 #</span>
          <input type="number" min="0" max="99999" data-studio="replayEpisode" value="${esc(STUDIO.replayEpisode)}" style="width:82px">
          ${uiBtn("studioVizSelectedEp", "🎬 Rerun 回看", "", "small", STUDIO.online && !isFieldBusy ? "" : "disabled")}
          ${uiBtn("studioReplayEp", "🔁 真机回放", "", "small", STUDIO.online && !isFieldBusy ? "" : "disabled")}
        </div>
      </div>
      <div class="stack" style="gap:6px">
        <strong style="font-size:12.5px">现场随手标坏回合（按 0 起真实数据集索引记录）</strong>
        <div class="row">
          <input data-studio="episodeNoteDraft" value="${esc(STUDIO.episodeNoteDraft)}" placeholder="可选备注，如：滑脱/遮挡/抖动" style="flex:1;min-width:140px">
          ${uiBtn("studioFlagEpisode", "⭐ 良好", "good", "small")}
          ${uiBtn("studioFlagEpisode", "⚠️ 标为待删", "bad", "small danger")}
        </div>
      </div>
    </div>
    ${notesHtml}
    <div class="section">
      <div class="between" style="margin-bottom:6px">
        <strong style="font-size:12.5px">现场交互终端实时回显（含无换行标定提示自动刷新）</strong>
        <span class="tiny">${sess.logFile && fieldLogStages.has(sess.stage) ? esc(sess.logFile) : "未启动现场会话"}</span>
      </div>
      <pre id="studioLogPre" class="live-log">${esc(showTail.slice(-80).map((x) => x.text).join("\n") || "点击上方「🕹️ 遥操试手感」「⚖️ 标定」或「▶ 启动按键式数采」后，此处实时显示交互终端日志。")}</pre>
      <div class="row" style="margin-top:8px">
        <input data-studio="ptyInput" value="${esc(STUDIO.ptyInput)}" placeholder="交互式标定/终端输入（标定提示按回车或 y 时可用）" style="flex:1" ${rawInputAllowed ? "" : "disabled"}>
        ${uiBtn("studioSendEnter", "↵ 发送回车", "", "small", rawInputAllowed ? "" : "disabled")}
        ${uiBtn("studioSendRawLine", "发送文本", "", "small", rawInputAllowed ? "" : "disabled")}
      </div>
    </div>`;

  return uiPanel("🎛️ 按键式可视化数采与现场控制台（借鉴 LeLab / Phosphobot / LeStudio · 全本体通用）", body, uiTag("现场全功能", "purple"));
}

function studioQualityAuditPanel() {
  const rep = STUDIO.qualityReport;
  let body = `<p class="help">借鉴 <b>Robot Data Studio (RDS)</b> 与 <b>LeRobot Dataset Visualizer</b>：纯本地只读流式扫描 LeRobot v3.0 数据集，按特征名自动识别单臂/双臂/夹爪/底盘通道并自适应弧度与角度阈值，检测首尾发呆、跳变毛刺、非有限异常数值与掉帧抖动，绝不修改原数据。</p>`;
  if (rep) {
    const filtered = (rep.episodes || []).filter((e) => STUDIO.qualityFilter === "ALL" || e.status === STUDIO.qualityFilter);
    const sorted = [...filtered].sort((a, b) => a.score - b.score);
    const badgeOf = (st) => st === "PASS" ? uiTag("通过", "good") : st === "REVIEW" ? uiTag("需复核", "warn") : uiTag("建议剔除", "bad");
    body = `
      <div class="metrics-grid">
        <div class="kpi"><small>数据集综合质量分</small><b>${rep.overall_score} / 100</b></div>
        <div class="kpi"><small>通过 (PASS)</small><b style="color:var(--teal)">${rep.counts.PASS} 条</b></div>
        <div class="kpi"><small>需复核 (REVIEW)</small><b style="color:var(--amber)">${rep.counts.REVIEW} 条</b></div>
        <div class="kpi"><small>建议剔除 (EXCLUDE)</small><b style="color:var(--red)">${rep.counts.EXCLUDE} 条</b></div>
      </div>
      <div class="between section">
        <div class="tabs">
          ${[["ALL", "全部"], ["EXCLUDE", "仅看建议剔除"], ["REVIEW", "仅看需复核"], ["PASS", "仅看通过"]].map(([k, lb]) =>
            uiBtn("studioQualFilter", lb, k, `pill ${STUDIO.qualityFilter === k ? "active" : ""}`)
          ).join("")}
        </div>
        <div class="row">
          ${uiTag(`尺度: ${rep.unit_mode || "auto"}`)}
          ${uiTag(`时长中位 ${rep.duration_s.median}s (${rep.duration_s.min}s–${rep.duration_s.max}s)`)}
          ${rep.suggested_delete.length
            ? uiBtn("studioApplyDeleteEps", `🧹 将 ${rep.suggested_delete.length} 条坏回合填入清洗`, rep.suggested_delete.join(","), "small primary")
            : uiTag("无强制剔除回合", "good")}
        </div>
      </div>
      <div class="tablebox section"><table>
        <thead><tr><th>回合</th><th>评分 / 评级</th><th>时长</th><th>首/尾静止占比</th><th>最大步差 / 抖动</th><th>夹爪行程</th><th>异常标签</th><th>操作</th></tr></thead>
        <tbody>${sorted.slice(0, 80).map((e) => `<tr>
          <td><b>ep ${e.episode_index}</b><small>${e.length} 帧</small></td>
          <td><b>${e.score}</b> ${badgeOf(e.status)}</td>
          <td>${e.duration_s}s</td>
          <td>${e.idle_head_ratio != null ? `${Math.round(e.idle_head_ratio * 100)}%` : "—"} / ${e.idle_tail_ratio != null ? `${Math.round(e.idle_tail_ratio * 100)}%` : "—"}</td>
          <td>${e.max_action_step ?? "—"} / ${e.timestamp_max_jitter_s != null ? `${Math.round(e.timestamp_max_jitter_s * 1000)}ms` : "—"}</td>
          <td>${e.gripper_span ?? "—"}</td>
          <td>${(e.flags || []).length ? esc(e.flags.join("；")) : `<span class="tiny">正常</span>`}</td>
          <td>${uiBtn("studioVizEp", "Rerun 回看", String(e.episode_index), "small", STUDIO.online ? "" : "disabled")}</td>
        </tr>`).join("")}</tbody>
      </table></div>`;
  }
  return uiPanel(
    "🩺 数据集质量自动体检与坏回合筛查（RDS 风格 · 纯只读）",
    `${studioOfflineBanner()}${body}`,
    uiBtn("studioAuditQuality", "🩺 扫描当前数据集质量", "", "small primary", STUDIO.online ? "" : "disabled")
  );
}

function studioPi05MergePanel() {
  const mf = STUDIO.mergeForm;
  const res = STUDIO.mergeResult;
  const body = `
    ${studioOfflineBanner()}
    <p style="margin-bottom:10px">借鉴 <b>OpenDriveLab χ₀ Model Arithmetic</b>：仅对主策略/适配器权重分片执行 <code>θ = α·A + (1−α)·B</code>，强制校验完整 <code>config.json</code> 与预处理器/归一化状态字节级一致（绝不错误插值统计量），采用同级暂存目录原子发布到全新目录。</p>
    <div class="two">
      <label class="field">检查点 A（pretrained_model 目录）<input data-studio="merge.ckptA" value="${esc(mf.ckptA)}" placeholder="/path/to/pi05_sceneA/checkpoints/last/pretrained_model"></label>
      <label class="field">检查点 B（pretrained_model 目录）<input data-studio="merge.ckptB" value="${esc(mf.ckptB)}" placeholder="/path/to/pi05_sceneB/checkpoints/last/pretrained_model"></label>
    </div>
    <div class="two fields">
      <label class="field">新融合输出目录（必须尚不存在且不与 A/B 重叠）<input data-studio="merge.outputDir" value="${esc(mf.outputDir)}" placeholder="/path/to/pi05_merged_ab/pretrained_model"></label>
      <label class="field">权重占比 α（A 占 ${Math.round(mf.alpha * 100)}%，B 占 ${Math.round((1 - mf.alpha) * 100)}%）
        <input type="number" min="0.05" max="0.95" step="0.05" data-studio="merge.alpha" value="${esc(mf.alpha)}">
      </label>
    </div>
    <div class="row section">
      ${uiBtn("studioMergePreview", "🔍 预检兼容性与预处理器一致性", "", "small", STUDIO.online ? "" : "disabled")}
      ${uiBtn("studioMergeExec", "🧬 执行实验性安全权重融合", "", "small primary", STUDIO.online ? "" : "disabled")}
    </div>
    ${res ? `<div class="${res.executed ? "tip" : "warning"} section">
      <b>${res.executed ? "实验性融合完成（上机前请先做离线与安全试跑验证）" : "兼容性与预处理器预检通过（尚未写入）"}：</b>
      策略 <code>${esc(res.policy_type)}</code> · ${res.total_tensors} 个主权重张量 (${(res.total_params / 1e6).toFixed(1)}M 参数) · α=${res.alpha} → <code>${esc(res.output_dir)}</code>
      ${res.receipt ? `<br>溯源凭据已写入：<code>${esc(res.receipt)}</code>` : ""}
    </div>` : ""}`;
  return uiPanel("🧬 π0.5 模型权重融合工具（Model Arithmetic · 跨场景能力合并）", body, uiTag("实验进阶", "purple"));
}

function studioTrainConsolePanel() {
  const p = STATE.plan;
  const sess = STUDIO.session;
  const isTrainRunning = sess.running && sess.stage === "train";
  if (!STUDIO.trainVariantId || !p.variants.some((v) => v.variantId === STUDIO.trainVariantId)) {
    STUDIO.trainVariantId = p.variants[0]?.variantId || "";
  }
  const liveMetrics = sess.stage === "train" ? (sess.metrics || []) : [];
  const showImported = !isTrainRunning && STUDIO.importedTrainMetrics?.points?.length;
  const metrics = showImported ? STUDIO.importedTrainMetrics.points : liveMetrics;
  const lastM = metrics[metrics.length - 1];
  const body = `
    ${studioOfflineBanner()}
    <div class="three">
      <label class="field">选择要启动训练的变体（经 robotflow.py 校验并自动签封检查点）
        <select data-studio="trainVariantId">
          ${p.variants.map((v) => `<option value="${esc(v.variantId)}" ${STUDIO.trainVariantId === v.variantId ? "selected" : ""}>${esc(v.label)} (${esc(v.variantId)})</option>`).join("")}
        </select>
      </label>
      <label class="field">或读取已有 train.log 画曲线（只读，不会被轮询覆盖）
        <input data-studio="trainLogPath" value="${esc(STUDIO.trainLogPath)}" placeholder="/path/to/outputs/train.log">
      </label>
      <div class="row" style="align-items:end;padding-bottom:4px">
        ${isTrainRunning
          ? uiBtn("studioStop", "⏹ 停止当前训练", "", "danger")
          : uiBtn("studioStartTrain", "▶ 网页一键启动训练", "", "primary", STUDIO.online ? "" : "disabled")}
        ${uiBtn("studioLoadTrainLog", "📈 载入日志曲线", "", "small", STUDIO.online ? "" : "disabled")}
      </div>
    </div>
    ${lastM ? `<div class="metrics-grid section">
      <div class="kpi"><small>${showImported ? "导入日志步数 / Epoch" : "当前步数 / Epoch"}</small><b>${lastM.step} / ${lastM.epch}</b></div>
      <div class="kpi"><small>最新 Loss</small><b>${lastM.loss.toFixed(4)}</b></div>
      <div class="kpi"><small>学习率 (LR)</small><b>${lastM.lr != null ? lastM.lr.toExponential(1) : "—"}</b></div>
      <div class="kpi"><small>步速 / 显存</small><b>${lastM.step_s != null ? `${lastM.step_s}s` : "—"} · ${lastM.mem_gb != null ? `${lastM.mem_gb}G` : "—"}</b></div>
    </div>` : ""}
    <div id="studioLiveLossHost" class="section">${studioRenderMiniLossSvg(metrics)}</div>
    <pre id="studioLogPre" class="live-log section">${esc((sess.stage === "train" ? sess.tail : []).slice(-80).map((x) => x.text).join("\n") || "点击「▶ 网页一键启动训练」将通过 robotflow.py 校验数据与续训签名，启动后自动签封检查点。")}</pre>`;
  return uiPanel("🚀 一键训练控制台与实时 Loss / GPU 监控（借鉴 Hibiscus / LeForge）", body, uiTag(isTrainRunning ? "训练进行中" : "就绪", isTrainRunning ? "good" : ""));
}

function studioRolloutDeck() {
  const p = STATE.plan;
  const sess = STUDIO.session;
  const isRollRunning = sess.running && sess.stage === "rollout";
  const rState = sess.rolloutState || { status: "idle", ready: false, appliedTask: "", completedSegments: 0 };
  if (!STUDIO.rolloutVariantId || !p.variants.some((v) => v.variantId === STUDIO.rolloutVariantId)) {
    STUDIO.rolloutVariantId = p.variants[0]?.variantId || "";
  }
  const retFlag = Boolean(p.rollout?.returnToInitialPosition);
  const dep = STUDIO.lastDeployedSnapshot;
  const canStartLoop = isRollRunning && rState.ready && rState.status !== "running";
  const canScore = Boolean(dep && dep.sessionId);

  const rollStatusMap = {
    idle: ["待机未启动", ""],
    loading: [`⏳ 正在加载模型 (${sess.elapsedS}s · 加载完成前机械臂保持静止)`, "warn"],
    ready: ["🟢 模型已就绪 (请确认工作区后点开始推理)", "good"],
    running: ["🤖 策略闭环控制中", "blue"],
    holding: ["⏸️ 已停止并保持姿态 (/start 可再运行)", "good"],
    resetting: ["↩️ 正在复位回初始位...", "warn"],
    reset_failed: ["⚠️ 复位失败，请人工检查机械臂位置", "bad"],
    finished: ["推理会话已结束", ""],
  };
  const [roLabel, roCls] = rollStatusMap[isRollRunning ? rState.status : "idle"] || [rState.status || "待机", ""];

  const body = `
    ${studioOfflineBanner()}
    ${studioIdentityStatusHtml()}
    <div class="deck-status-bar">
      <div class="row">
        ${uiTag(roLabel, roCls)}
        ${uiTag(`检查点: ${STATE.selectedCheckpoint}`)}
        ${uiTag("强制交互模式 (--interactive=true)", "blue")}
        ${uiTag(retFlag ? "退出/复位将回初始位 (return_to_initial=true)" : "退出原地保持 (return_to_initial=false)", retFlag ? "warn" : "good")}
      </div>
      <div class="row">
        ${isRollRunning
          ? `${uiBtn("studioKey", "🛑 结束推理会话 (/stop)", "stop", "small danger")}${uiBtn("studioStop", "SIGINT", "", "small ghost")}`
          : uiBtn("studioStartRollout", "🚀 安全加载模型（静止等待 /start）", "", "primary", STUDIO.online ? "" : "disabled")}
      </div>
    </div>
    <div class="three fields">
      <label class="field">部署评测变体（加载前将强制校验检查点与标定凭据）
        <select data-studio="rolloutVariantId" ${isRollRunning ? "disabled" : ""}>
          ${p.variants.map((v) => `<option value="${esc(v.variantId)}" ${STUDIO.rolloutVariantId === v.variantId ? "selected" : ""}>${esc(v.label)} (${esc(v.variantId)})</option>`).join("")}
        </select>
      </label>
      <label class="field">在线切换子任务 (/subtask · 生效以 LeRobot 确认日志为准)
        <div class="row">
          <input data-studio="rolloutTaskInput" value="${esc(STUDIO.rolloutTaskInput || p.task)}" style="flex:1">
          ${uiBtn("studioRolloutTask", "发送 /subtask", "", "small", isRollRunning && rState.ready ? "" : "disabled")}
        </div>
      </label>
      <label class="field">设备安全核对码
        <div class="row">
          <input data-studio="confirmDevice" value="${esc(STUDIO.confirmDevice)}" placeholder="点右侧核对身份与标定" style="flex:1">
          ${uiBtn("studioReadIdentity", "核对读取", "", "small", STUDIO.online ? "" : "disabled")}
        </div>
      </label>
    </div>
    <div class="two fields">
      <div class="tiny" style="align-self:center">LeRobot 已确认当前任务：<code>${esc(rState.appliedTask || "（尚未启动推理）")}</code> · 已完成段数：<b>${rState.completedSegments || 0}</b></div>
      <div class="row">
        <input data-studio="rolloutVqaInput" value="${esc(STUDIO.rolloutVqaInput)}" placeholder="可选：向多模态策略发起视觉问答 (/vqa)" style="flex:1" ${isRollRunning && rState.ready ? "" : "disabled"}>
        ${uiBtn("studioRolloutVqa", "👁️ /vqa", "", "small", isRollRunning && rState.ready ? "" : "disabled")}
      </div>
    </div>
    <div class="deck-grid section">
      ${uiBtn("studioKey", "▶ 开始推理 (/start)", "start", "deck-btn deck-green", canStartLoop ? "" : "disabled")}
      ${uiBtn("studioKey", "↩️ 停止并回初始位 (/reset · 触发运动)", "reset", "deck-btn deck-amber", isRollRunning && rState.ready ? "" : "disabled")}
      ${uiBtn("studioKey", "🛑 结束会话并停机 (/stop)", "stop", "deck-btn deck-red", isRollRunning ? "" : "disabled")}
    </div>
    <div class="between section" style="padding:10px 12px;border-radius:10px;background:#f4f8f7;border:1px solid var(--line)">
      <div>
        <strong>本次真机试跑快捷打分（严格绑定本次已加载模型的不可变快照）</strong><br>
        <span class="tiny">${canScore ? `绑定对象：${esc(dep.variantLabel)} · 检查点 ${esc(dep.checkpointStep)} · 任务「${esc(dep.appliedTask || dep.task)}」` : "请先通过上方按钮加载并运行一次真机推理后启用快捷记分（历史手工补录请使用下方表单）"}</span>
      </div>
      <div class="row">
        ${uiBtn("studioQuickScore", "✅ 本轮成功 (+1)", "1", "small primary", canScore ? "" : "disabled")}
        ${uiBtn("studioQuickScore", "❌ 本轮失败 (+0)", "0", "small danger", canScore ? "" : "disabled")}
      </div>
    </div>
    <pre id="studioLogPre" class="live-log section">${esc((sess.stage === "rollout" ? sess.tail : []).slice(-60).map((x) => x.text).join("\n") || "点击「🚀 安全加载模型」后，将强制开启 --interactive=true 并在模型就绪前保持机械臂静止。")}</pre>`;
  return uiPanel("🎮 按键式真机推理与一键打分台（借鉴 LeLab / LeForge / ALOHA Benchmark）", body, uiTag("交互部署", "blue"));
}

/* ---------- Action Handlers Wired from app.js ---------- */

async function handleStudioAction(act, key) {
  const p = STATE.plan;
  const revAtStart = STUDIO.planRev;
  switch (act) {
    case "studioScanHw": {
      showNotice("正在扫描本机串口、相机、CAN 与 GPU...");
      const res = await studioApi("/api/hardware/scan");
      STUDIO.hwScan = res;
      STUDIO.gpu = res.gpu || STUDIO.gpu;
      render(false);
      showNotice(`扫描完成：串口 ${res.serial_by_id.length} 个 · 相机 ${res.cameras_by_path.length || res.cameras_by_id.length} 路 · CAN ${res.can_interfaces.length} 个。`);
      return true;
    }
    case "studioFillPort": {
      const [idxStr, dev] = String(key).split("|");
      const idx = Number(idxStr);
      if (idx >= 0 && idx < p.ports.length) {
        p.ports[idx] = dev;
        studioInvalidatePlanState("hardware");
        render(false);
        showNotice(`已将从臂端口 #${idx + 1} 填入 ${dev}`);
      }
      return true;
    }
    case "studioFillLeader": {
      const [idxStr, dev] = String(key).split("|");
      const idx = Number(idxStr);
      if (idx >= 0 && idx < p.leaders.length) {
        p.leaders[idx] = dev;
        studioInvalidatePlanState("hardware");
        render(false);
        showNotice(`已将主臂端口 #${idx + 1} 填入 ${dev}`);
      }
      return true;
    }
    case "studioFillCam": {
      const [idxStr, camPath] = String(key).split("|");
      const idx = Number(idxStr);
      const cam = p.cameras[idx];
      if (cam && cam.type === "opencv") {
        cam.index = camPath;
        cam.fourcc = cam.fourcc || "MJPG";
        studioInvalidatePlanState("hardware");
        render(false);
        showNotice(`已将 OpenCV 相机 ${cam.key} 设为 ${camPath} (${cam.fourcc})`);
      }
      return true;
    }
    case "studioReadIdentity": {
      const rep = await studioApi("/api/identity", { method: "POST", body: JSON.stringify({ plan: p }) });
      if (STUDIO.planRev !== revAtStart) return true;
      STUDIO.identityReport = rep;
      STUDIO.confirmDevice = rep.confirm_device || "";
      if (rep.follower?.digest && !p.calibrationDigest) {
        p.calibrationDigest = rep.follower.digest;
        // Re-fetch once because adding calibrationDigest updates device_token!
        const rep2 = await studioApi("/api/identity", { method: "POST", body: JSON.stringify({ plan: p }) });
        if (STUDIO.planRev === revAtStart) {
          STUDIO.identityReport = rep2;
          STUDIO.confirmDevice = rep2.confirm_device || "";
        }
      }
      render(false);
      const warnCnt = (STUDIO.identityReport?.missing_ids?.length || 0) + (STUDIO.identityReport?.follower?.issue ? 1 : 0);
      showNotice(
        warnCnt
          ? `已读取核对码 ${STUDIO.confirmDevice}，但仍有 ${warnCnt} 项身份/标定待补齐（见上方黄色提示）。`
          : `身份与标定核对通过，核对码 ${STUDIO.confirmDevice}。`,
        Boolean(warnCnt)
      );
      return true;
    }
    case "studioCamSnap": {
      const idx = Number(key);
      const cam = p.cameras[idx];
      requireOk(cam, "未找到该相机");
      const camKey = studioCamKey(cam);
      try {
        const token = studioAuthToken();
        const resp = await fetch("/api/camera/snapshot", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { "X-RobotFlow-Token": token } : {}),
          },
          body: JSON.stringify({
            device: String(cam.index),
            cameraType: cam.type || "opencv",
            pythonBin: p.runtime?.pythonBin || "",
            width: cam.width || 640,
            height: cam.height || 480,
            fps: cam.fps || p.fps || null,
            fourcc: cam.fourcc || "",
          }),
        });
        if (!resp.ok) {
          const j = await resp.json().catch(() => ({}));
          throw new Error(j.error || `抓帧失败 (${resp.status})`);
        }
        const blob = await resp.blob();
        if (STUDIO.planRev !== revAtStart) return true;
        if (STUDIO.camSnapshots[camKey]?.url && typeof URL !== "undefined") URL.revokeObjectURL(STUDIO.camSnapshots[camKey].url);
        STUDIO.camSnapshots[camKey] = {
          url: URL.createObjectURL(blob),
          ts: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
          error: "",
        };
      } catch (err) {
        if (STUDIO.planRev === revAtStart) {
          STUDIO.camSnapshots[camKey] = { url: "", ts: "", error: err.message };
        }
      }
      render(false);
      return true;
    }
    case "studioSnapAllCams": {
      const openCvIdx = p.cameras.map((c, i) => (c.type === "opencv" ? i : -1)).filter((i) => i >= 0);
      requireOk(openCvIdx.length > 0, "当前方案中没有 OpenCV/V4L2 相机，RealSense/自定义相机请用遥操 Rerun 预览");
      showNotice(`正在依次抓拍 ${openCvIdx.length} 路 OpenCV 相机快照（抓完立即释放设备）...`);
      let okCnt = 0;
      for (const i of openCvIdx) {
        await handleStudioAction("studioCamSnap", String(i));
        if (STUDIO.camSnapshots[studioCamKey(p.cameras[i])]?.url) okCnt += 1;
      }
      showNotice(`相机预检完成：成功 ${okCnt}/${openCvIdx.length} 路。`);
      return true;
    }
    case "studioInspectDir": {
      const res = await studioApi("/api/dataset/inspect-dir", {
        method: "POST",
        body: JSON.stringify({ datasetRoot: p.root }),
      });
      if (STUDIO.planRev !== revAtStart) return true;
      STUDIO.datasetDirInfo = res;
      render(false);
      showNotice(res.exists ? `目录已存在：${res.path}` : `目录可用（尚不存在）：${res.path}`);
      return true;
    }
    case "studioEnableResume": {
      p.collection.resume = true;
      STUDIO.recordPreviewCmd = "";
      render(false);
      showNotice("已开启续采模式 (--resume=true)，启动前将强制校验历史数据摘要与来源凭据。");
      return true;
    }
    case "studioNewTimestampDir": {
      const now = new Date();
      const pad = (n) => String(n).padStart(2, "0");
      const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
      const stripStamp = (s) => String(s || "").replace(/_\d{8}_\d{6}$/, "");
      p.dataset = `${stripStamp(p.dataset)}_${stamp}`;
      p.root = `${stripStamp(p.root)}_${stamp}`;
      p.collection.resume = false;
      studioInvalidatePlanState("dataset");
      render(false);
      showNotice(`已生成新批次目录与 ID（后缀 _${stamp}），并自动关闭续采开关。`);
      return true;
    }
    case "studioPreviewRecordCmd": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      const useManual = p.hardware === "so101" && STUDIO.recordMode === "manual";
      const res = await studioApi("/api/preview-command", {
        method: "POST",
        body: JSON.stringify({
          plan: p,
          stage: "record",
          manualEpisodeControl: useManual,
          unlimitedManualEpisodes: STUDIO.recordUnlimited,
          taskOverride: studioEffectiveRecordTask(p),
        }),
      });
      if (STUDIO.planRev !== revAtStart) return true;
      STUDIO.recordPreviewCmd = res.shell || "";
      render(false);
      showNotice("已生成最新现场采集命令预览（预览不会自动填入核对码）。");
      return true;
    }
    case "studioCopyPreviewCmd": {
      if (STUDIO.recordPreviewCmd && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(STUDIO.recordPreviewCmd);
        showNotice("已复制采集命令到剪贴板。");
      }
      return true;
    }
    case "studioHidePreviewCmd":
      STUDIO.recordPreviewCmd = "";
      render(false);
      return true;
    case "studioNextTask": {
      const tasks = [...new Set([p.task, ...(p.collection?.multiTasks || [])].filter(Boolean))];
      if (tasks.length > 1) {
        const cur = STUDIO.recordTaskIdx && tasks.includes(STUDIO.recordTaskIdx) ? STUDIO.recordTaskIdx : p.task;
        const idx = tasks.indexOf(cur);
        STUDIO.recordTaskIdx = tasks[(idx + 1) % tasks.length];
        STUDIO.recordCustomTask = "";
        STUDIO.recordPreviewCmd = "";
        render(false);
        showNotice(`已切换至下一条采集任务：${STUDIO.recordTaskIdx}`);
      }
      return true;
    }
    case "studioStartRecord": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      requireOk(STUDIO.confirmDevice.trim(), "请先点击「核对读取」完成设备身份与标定检查");
      const useManual = p.hardware === "so101" && STUDIO.recordMode === "manual";
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          plan: p,
          stage: "record",
          execute: true,
          confirmDevice: STUDIO.confirmDevice.trim(),
          manualEpisodeControl: useManual,
          unlimitedManualEpisodes: STUDIO.recordUnlimited,
          taskOverride: studioEffectiveRecordTask(p),
        }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice("按键式数采已启动！可直接点击按钮或按单键快捷键控制回合。");
      return true;
    }
    case "studioStartTeleop":
    case "studioCalibrateRobot":
    case "studioCalibrateTeacher": {
      const stageOf = {
        studioStartTeleop: "teleop",
        studioCalibrateRobot: "calibrate-robot",
        studioCalibrateTeacher: "calibrate-teacher",
      };
      const labelOf = {
        studioStartTeleop: "遥操试手感",
        studioCalibrateRobot: "从臂标定",
        studioCalibrateTeacher: "主臂标定",
      };
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      requireOk(STUDIO.confirmDevice.trim(), "请先点击「核对读取」确认设备安全核对码");
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          plan: p,
          stage: stageOf[act],
          execute: true,
          confirmDevice: STUDIO.confirmDevice.trim(),
        }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice(`${labelOf[act]}已启动！若出现交互提示可使用底部「↵ 发送回车」或输入框。`);
      return true;
    }
    case "studioVizSelectedEp":
      return handleStudioAction("studioVizEp", String(Math.max(0, Number(STUDIO.replayEpisode) || 0)));
    case "studioReplayEp": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      requireOk(STUDIO.confirmDevice.trim(), "请先点击「核对读取」确认设备身份与标定");
      const ep = Math.max(0, Number(STUDIO.replayEpisode) || 0);
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          plan: p,
          stage: "replay",
          episode: ep,
          execute: true,
          confirmDevice: STUDIO.confirmDevice.trim(),
        }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice(`已通过完整性与来源校验并启动真机回放第 ${ep} 回合，请注意工作区安全。`);
      return true;
    }
    case "studioSendEnter": {
      requireOk(STUDIO.session.sessionId, "当前没有活跃会话");
      await studioApi("/api/session/send-key", {
        method: "POST",
        body: JSON.stringify({ sessionId: STUDIO.session.sessionId, action: "enter" }),
      });
      return true;
    }
    case "studioSendRawLine": {
      requireOk(STUDIO.session.sessionId, "当前没有活跃会话");
      await studioApi("/api/session/send-key", {
        method: "POST",
        body: JSON.stringify({ sessionId: STUDIO.session.sessionId, action: "raw_line", text: STUDIO.ptyInput || "" }),
      });
      STUDIO.ptyInput = "";
      render(false);
      return true;
    }
    case "studioFlagEpisode": {
      const isRecLive = STUDIO.session.running && STUDIO.session.stage === "record";
      const epIdx = isRecLive
        ? (STUDIO.session.recordState?.episodeIndex ?? 0)
        : Math.max(0, Number(STUDIO.replayEpisode) || 0);
      const bad = key === "bad";
      const note = (STUDIO.episodeNoteDraft || "").trim();
      STUDIO.episodeNotes = STUDIO.episodeNotes.filter((x) => x.ep !== epIdx);
      STUDIO.episodeNotes.unshift({
        ep: epIdx,
        bad,
        note,
        ts: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
      });
      STUDIO.episodeNoteDraft = "";
      render(false);
      showNotice(`已按 0 起索引标记 ep ${epIdx} 为${bad ? "⚠️ 待删" : "⭐ 良好"}${note ? `（${note}）` : ""}。`);
      return true;
    }
    case "studioApplyFlaggedDelete": {
      p.dataPipeline.editOps.deleteEpisodes = key;
      render(false);
      showNotice(`已将现场标记的待删回合索引 (${key}) 填入 delete_episodes 清洗框。`);
      return true;
    }
    case "studioClearFlags":
      STUDIO.episodeNotes = [];
      render(false);
      showNotice("已清空现场回合备注。");
      return true;
    case "studioRunCheck": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({ plan: p, stage: "check", execute: true }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice("已启动深度数据集核验 (check)，结果将实时输出在上方终端。");
      return true;
    }
    case "studioRunEditOp": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({ plan: p, stage: "edit-data", op: key, execute: true }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice(`已启动隔离数据编辑 (${key})，原数据集绝不会被改动，进度见上方终端。`);
      return true;
    }
    case "studioStartTrain": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          plan: p,
          stage: "train",
          variantId: STUDIO.trainVariantId,
          execute: true,
        }),
      });
      STUDIO.importedTrainMetrics = null;
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice(`已通过 robotflow.py 启动变体 ${STUDIO.trainVariantId} 训练，实时曲线将在下方自动更新。`);
      return true;
    }
    case "studioLoadTrainLog": {
      const res = await studioApi("/api/train/parse-log", {
        method: "POST",
        body: JSON.stringify({ logPath: STUDIO.trainLogPath }),
      });
      STUDIO.importedTrainMetrics = { logPath: res.log_path, points: res.points || [] };
      render(false);
      showNotice(`已解析训练日志 ${res.log_path}（共 ${res.original_count} 条记录）。`);
      return true;
    }
    case "studioStartRollout": {
      const errs = validatePlan(p);
      requireOk(!errs.length, errs.join("；"));
      requireOk(STUDIO.confirmDevice.trim(), "请先点击「核对读取」完成设备身份与标定检查");
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({
          plan: p,
          stage: "rollout",
          variantId: STUDIO.rolloutVariantId,
          checkpoint: STATE.selectedCheckpoint,
          interactiveRollout: true,
          execute: true,
          confirmDevice: STUDIO.confirmDevice.trim(),
        }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice("已强制启用交互模式加载模型（加载期间机械臂静止），请等待日志提示就绪后再点「▶ 开始推理 (/start)」。");
      return true;
    }
    case "studioRolloutTask": {
      requireOk(STUDIO.session.sessionId, "当前没有运行中的推理会话");
      await studioApi("/api/session/send-key", {
        method: "POST",
        body: JSON.stringify({
          sessionId: STUDIO.session.sessionId,
          action: "set_task",
          text: STUDIO.rolloutTaskInput || p.task,
        }),
      });
      showNotice("已发送 /subtask 请求，请确认终端返回 Task 切换确认后再开始评测。");
      return true;
    }
    case "studioRolloutVqa": {
      requireOk(STUDIO.session.sessionId, "当前没有运行中的推理会话");
      await studioApi("/api/session/send-key", {
        method: "POST",
        body: JSON.stringify({
          sessionId: STUDIO.session.sessionId,
          action: "vqa",
          text: STUDIO.rolloutVqaInput,
        }),
      });
      STUDIO.rolloutVqaInput = "";
      render(false);
      showNotice("已发送 /vqa 视觉问答，请查看终端回复。");
      return true;
    }
    case "studioKey": {
      requireOk(STUDIO.session.sessionId, "当前没有活跃会话");
      await studioApi("/api/session/send-key", {
        method: "POST",
        body: JSON.stringify({ sessionId: STUDIO.session.sessionId, action: key }),
      });
      return true;
    }
    case "studioStop": {
      await studioApi("/api/session/stop", {
        method: "POST",
        body: JSON.stringify({ sessionId: STUDIO.session.sessionId || "", force: false }),
      });
      showNotice("已发送优雅停止信号 (SIGINT)，等待进程安全收尾...");
      return true;
    }
    case "studioForceStop": {
      await studioApi("/api/session/stop", {
        method: "POST",
        body: JSON.stringify({ sessionId: STUDIO.session.sessionId || "", force: true }),
      });
      showNotice("已发送强制停止信号 (SIGKILL)。", true);
      return true;
    }
    case "studioAuditQuality": {
      showNotice("正在本地只读流式扫描数据集 Parquet 质量指标，请稍候...");
      const rep = await studioApi("/api/dataset/audit-quality", {
        method: "POST",
        body: JSON.stringify({
          datasetRoot: p.root,
          pythonBin: p.runtime?.pythonBin || "",
        }),
      });
      if (STUDIO.planRev !== revAtStart) return true;
      STUDIO.qualityReport = rep;
      STUDIO.qualityFilter = "ALL";
      render(false);
      showNotice(`质量体检完成：综合分 ${rep.overall_score}/100（通过 ${rep.counts.PASS} · 复核 ${rep.counts.REVIEW} · 建议剔除 ${rep.counts.EXCLUDE}）。`);
      return true;
    }
    case "studioQualFilter":
      STUDIO.qualityFilter = key;
      render(false);
      return true;
    case "studioApplyDeleteEps":
      p.dataPipeline.editOps.deleteEpisodes = key;
      render(false);
      showNotice(`已将建议剔除回合 (${key}) 填入 delete_episodes，请执行隔离清洗生成新副本。`);
      return true;
    case "studioVizEp": {
      const snap = await studioApi("/api/session/start", {
        method: "POST",
        body: JSON.stringify({ plan: p, stage: "viz", episode: Number(key), execute: true }),
      });
      studioAdoptSessionSnapshot(snap);
      render(false);
      showNotice(`已拉起 Rerun 回看第 ${key} 回合。`);
      return true;
    }
    case "studioMergePreview":
    case "studioMergeExec": {
      const mf = STUDIO.mergeForm;
      const exec = act === "studioMergeExec";
      showNotice(exec ? "正在暂存目录执行实验性权重融合（不修改原检查点）..." : "正在预检配置、预处理器与主权重分片一致性...");
      STUDIO.mergeResult = await studioApi("/api/pi05/merge", {
        method: "POST",
        body: JSON.stringify({
          ckptA: mf.ckptA,
          ckptB: mf.ckptB,
          outputDir: mf.outputDir,
          alpha: Number(mf.alpha),
          execute: exec,
          pythonBin: p.runtime?.pythonBin || "",
        }),
      });
      render(false);
      showNotice(exec ? `实验性权重融合完成，输出至 ${STUDIO.mergeResult.output_dir}` : "预检通过！确认路径后点击「执行实验性安全权重融合」。");
      return true;
    }
    case "studioQuickScore": {
      const dep = STUDIO.lastDeployedSnapshot;
      requireOk(dep && dep.sessionId, "请先通过上方按钮加载并运行一次真机推理后再使用快捷记分");
      const checkpointStep = normalizeCheckpointStep(dep.checkpointStep) ?? "last";
      const isSuccess = key === "1";
      const v = p.variants.find((x) => x.variantId === dep.variantId);
      const protocol = ($("res-protocol")?.value || "studio_live_v1").trim();
      const failureTags = isSuccess ? [] : [...document.querySelectorAll(".res-ftag:checked")].map((el) => el.value);
      STATE.compareSource = "real";
      p.results.unshift({
        variantId: dep.variantId,
        variantLabel: dep.variantLabel,
        policyId: dep.policyId,
        optTags: dep.optTags || [],
        checkpointStep,
        isDemo: false,
        run: dep.run ?? p.run,
        hardware: dep.hardware,
        deviceId: dep.deviceId,
        dataset: dep.dataset,
        task: dep.appliedTask || dep.task,
        calibration: dep.calibration,
        fps: dep.fps,
        cameras: dep.cameras,
        setup: dep.setup ?? JSON.stringify([p.ports, p.cameras, p.physicalIds || {}, p.calibrationDigest || "", p.training.seed]),
        planContext: dep.planContext ?? (v
          ? JSON.stringify([v.base, v.batch, v.lr, v.weightDecay, v.gradClipNorm, v.chunkSize, v.nActionSteps, v.optimizerType, v.schedulerType, v.params, v.lossConfig, v.renameMap, p.dataPipeline.renameMap, p.training.evalSplit, p.training.evalFreq])
          : dep.variantId),
        optimizationContext: dep.optimizationContext ?? JSON.stringify(v?.optimizations || []),
        rolloutContext: dep.rolloutContext ?? JSON.stringify([p.rollout || DEFAULT_ROLLOUT, v?.rolloutParams || {}]),
        protocol,
        trials: 1,
        success: isSuccess ? 1 : 0,
        interventions: 0,
        selectAccuracy: null,
        smoothnessScore: null,
        time: null,
        delayP50: null,
        delayP95: null,
        failureTags,
        notes: `Studio 快捷记分 (session ${dep.sessionId})`,
      });
      render(false);
      showNotice(`已记录 1 次实测：${dep.variantLabel} (ckpt ${dep.checkpointStep}) -> ${isSuccess ? "成功" : "失败"}。`);
      return true;
    }
    default:
      return false;
  }
}

/* ---------- Scoped Safe Keyboard Shortcuts for Active Recording Deck ---------- */
if (typeof document !== "undefined" && document.addEventListener) {
  document.addEventListener("keydown", (ev) => {
    if (!STUDIO.online || !STUDIO.recordHotkeys || !STUDIO.session.running || STUDIO.session.stage !== "record") return;
    // Only active on 02 数据与标注 view, with no modifier keys, no auto-repeat, no IME composition, and no open modal dialog
    if (STATE.page !== 1) return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat || ev.isComposing) return;
    const dlg = $("dialog");
    if (dlg && dlg.open) return;
    const tag = (ev.target?.tagName || "").toUpperCase();
    if (["INPUT", "TEXTAREA", "SELECT"].includes(tag) || ev.target?.isContentEditable) return;

    let action = null;
    if (STUDIO.session.mode === "manual") {
      const k = (ev.key || "").toLowerCase();
      const map = { c: "start_record", s: "save_return", a: "discard", h: "set_home", b: "return_home", t: "follow", q: "quit", escape: "hold" };
      action = map[k] || null;
    } else {
      const k = (ev.key || "").toLowerCase();
      const map = { arrowright: "save_next", n: "save_next", arrowleft: "discard_rerecord", r: "discard_rerecord", escape: "stop_quit", q: "stop_quit" };
      action = map[k] || null;
    }
    if (action) {
      ev.preventDefault();
      handleStudioAction("studioKey", action).catch((err) => showNotice(err.message, true));
    }
  });
}
