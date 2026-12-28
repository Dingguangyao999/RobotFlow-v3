"use strict";

/* ============================================================================
 * RobotFlow v2.1 · Controller, Event Delegation, Storage & File Export/Import
 * ============================================================================ */

function showNotice(text = "", bad = false) {
  $("notice").innerHTML = text ? `<div class="${bad ? "error" : "tip"}">${esc(text)}</div>` : "";
}

function downloadFile(name, text, mime) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function fileBaseName() {
  const p = STATE.plan;
  return `RF_${slug(p.run)}_${slug(p.hardware)}_${slug(p.deviceId)}`;
}

function updateSummary() {
  const p = STATE.plan;
  const hw = currentRobot(p);
  $("current").textContent = `${String(STATE.page + 1).padStart(2, "0")} · ${VIEWS[STATE.page]}`;
  $("hint").textContent = `${p.platform.toUpperCase()} / ${p.run} / ${p.deviceId}`;
  const optCount = p.variants.reduce((acc, v) => acc + (v.optimizations?.length || 0), 0);
  $("summary").innerHTML = [
    ["目标系统", p.platform === "ubuntu" ? `Ubuntu ${p.ubuntu.distro}` : "Windows"],
    ["当前本体", `${hw.title} (${hw.action?.length || 0}D)`],
    ["对照变体", `${p.variants.length} 个（含 ${optCount} 项优化）`],
    ["数据集", p.dataset],
  ].map(([k, v]) => `<div>${k}<b>${esc(v)}</b></div>`).join("");
}

function render(clearNotice = true) {
  if (clearNotice) showNotice();
  $("nav").innerHTML = VIEWS.map((t, i) =>
    `<button type="button" data-act="jump" data-key="${i}" ${STATE.page === i ? 'class="on" aria-current="page"' : ""}><span>0${i + 1}</span>${t}</button>`
  ).join("");
  const pages = [hardwareView, dataView, trainingView, stepsView, ubuntuView, compareView, registryView];
  $("main").innerHTML = pages[STATE.page]() + `<div class="next">
    ${STATE.page > 0 ? uiBtn("jump", "← 上一步", STATE.page - 1) : ""}
    ${STATE.page < VIEWS.length - 1 ? uiBtn("jump", `${VIEWS[STATE.page + 1]} →`, STATE.page + 1, "primary") : ""}
  </div>`;
  updateSummary();
}

/* ---------- Browser Local Storage (Recent 25 Snapshots) ---------- */

function storageKey() {
  return "robotflow-plans-v2";
}

function loadSavedPlans() {
  try {
    const v2 = JSON.parse(localStorage.getItem(storageKey()) || "[]");
    if (Array.isArray(v2) && v2.length) return v2;
    // Also read v1 saves seamlessly
    const v1 = JSON.parse(localStorage.getItem("robotflow-plans-v1") || "[]");
    return Array.isArray(v1) ? v1 : [];
  } catch {
    return [];
  }
}

function packPlanForSave() {
  return { ...structuredClone(STATE.plan), hardwareCache: structuredClone(STATE.hardwareCache) };
}

function persistCurrentPlan() {
  const errs = validatePlan(STATE.plan);
  requireOk(!errs.length, errs.join("；"));
  const list = loadSavedPlans();
  const date = new Date().toLocaleString("zh-CN", { hour12: false });
  list.unshift({ date, config: packPlanForSave() });
  try {
    localStorage.setItem(storageKey(), JSON.stringify(list.slice(0, 25)));
    showNotice("当前方案已保存在本浏览器（最近 25 次）。跨机器使用请导出 JSON。");
  } catch {
    showNotice("浏览器本地存储不可用，请导出 JSON 文件保存。", true);
  }
}

function openPlansModal() {
  const list = loadSavedPlans();
  const itemsHtml = list.map((d, i) => {
    const cfg = d.config || {};
    const names = Array.isArray(cfg.variants)
      ? cfg.variants.map((v) => v.label || v.variantId).join("、")
      : (cfg.policies || []).map((m) => policyTitle(m.id)).join("、");
    return `<div class="between saved">
      <div>
        <b>${esc(cfg.run || "未命名")} · ${esc(cfg.hardware || "?")} ${cfg.schema === 1 ? uiTag("v1 兼容", "warn") : uiTag("v2", "good")}</b>
        <p>${esc(d.date)}　${esc(names)}</p>
      </div>
      <div class="row">
        ${uiBtn("pickHardware", "仅本体", i, "small")}
        ${uiBtn("pickData", "仅数据", i, "small")}
        ${uiBtn("pickVariants", "仅变体", i, "small")}
        ${uiBtn("restore", "全部载入", i, "small primary")}
      </div>
    </div>`;
  }).join("") || `<div class="empty">尚无本地保存的方案。</div>`;

  $("modal").innerHTML = `
    <div class="between"><h2>我的方案（支持部分拼装替换）</h2>${uiBtn("close", "关闭", "", "small")}</div>
    <div class="row section">
      ${uiBtn("import", "导入方案 JSON（兼容 v1/v2）", "", "primary")}
      ${uiBtn("json", "导出当前 JSON")}
      ${uiBtn("start", "恢复默认示例")}
    </div>
    <p class="help">可只载入历史方案中的“仅本体”“仅数据”或“仅变体”，快速拼装新的跨硬件/跨模型实验矩阵。</p>
    <div class="section">${itemsHtml}</div>`;
  if (!$("dialog").open) $("dialog").showModal();
}

function adoptPlan(rawPayload) {
  const migrated = migratePlan(rawPayload);
  const errs = validatePlan(migrated);
  requireOk(!errs.length, errs.join("；"));
  const hwCache = migrated.hardwareCache && typeof migrated.hardwareCache === "object" ? migrated.hardwareCache : {};
  delete migrated.hardwareCache;
  STATE.plan = migrated;
  STATE.hardwareCache = hwCache;
  STATE.compareSource = migrated.results?.length && migrated.results.every(r=>r.isDemo) ? "demo" : "real";
  STATE.meta = null;
  STATE.activeMetaFile = "";
  STATE.selectedCheckpoint = "last";
  if (typeof studioInvalidatePlanState === "function") studioInvalidatePlanState("all");
  if ($("dialog").open) $("dialog").close();
  render(false);
  window.scrollTo(0, 0);
}

/* ---------- Hardware / Platform Switching ---------- */

function defaultPortsFor(hw, platform) {
  const isUbuntu = platform === "ubuntu";
  const pList = isUbuntu ? hw.defaultPortsUbuntu : hw.defaultPortsWindows;
  const lList = isUbuntu ? hw.defaultLeadersUbuntu : hw.defaultLeadersWindows;
  if (Array.isArray(pList) && pList.length === (hw.portKeys || []).length) {
    return { ports: [...pList], leaders: [...(lList || pList)] };
  }
  const ports = (hw.portKeys || []).map((_, i) => (isUbuntu ? `/dev/ttyACM${2 * i}` : `COM${3 + 2 * i}`));
  const leaders = (hw.portKeys || []).map((_, i) => (isUbuntu ? `/dev/ttyACM${2 * i + 1}` : `COM${4 + 2 * i}`));
  return { ports, leaders };
}

function rememberRig() {
  const p = STATE.plan;
  STATE.hardwareCache[p.platform+"/"+p.hardware] = structuredClone({
    deviceId:p.deviceId, calibration:p.calibration, ports:p.ports, leaders:p.leaders,
    cameras:p.cameras, fps:p.fps, physicalIds:p.physicalIds||{}, calibrationDigest:p.calibrationDigest||"",
    hardwareSafety:p.hardwareSafety||structuredClone(DEFAULT_HARDWARE_SAFETY),
    canFd:p.ubuntu.canFd,canBitrate:p.ubuntu.canBitrate,canDbitrate:p.ubuntu.canDbitrate
  });
}

function loadRig(hw, changePlatform=false) {
  const p = STATE.plan;
  const previous=STATE.hardwareCache[p.platform+"/"+hw.key];
  const legacy=STATE.hardwareCache[hw.key];
  const compatible=c=>c && Array.isArray(c.ports)&&Array.isArray(c.leaders) &&
    c.ports.length===hw.portKeys.length && c.leaders.length===hw.portKeys.length &&
    Array.isArray(c.cameras) && c.cameras.length && (hw.bus!=="serial" ||
      [...c.ports,...c.leaders].every(x=>p.platform==="ubuntu"?!/^COM\d+$/i.test(x):!/^\/dev\//.test(x)));
  const item = compatible(previous)?previous:compatible(legacy)?legacy:null;
  const def = defaultPortsFor(hw,p.platform);
  if (item) {
    for(const field of ["deviceId","calibration","ports","leaders","cameras","fps","physicalIds","calibrationDigest","hardwareSafety"]){
      if(Object.hasOwn(item,field))p[field]=structuredClone(item[field]);
      else if(field==="physicalIds"||field==="calibrationDigest")p[field]=field==="physicalIds"?{}:"";
      else if(field==="hardwareSafety")p[field]=structuredClone(DEFAULT_HARDWARE_SAFETY);
    }
    for(const field of ["canFd","canBitrate","canDbitrate"])if(item[field]!=null)p.ubuntu[field]=item[field];
  } else {
    Object.assign(p,def);
    if (!changePlatform) {
      p.deviceId=hw.key.slice(0,60)+"_01";
      p.calibration="v1";
      p.physicalIds={};
      p.calibrationDigest="";
      p.hardwareSafety=structuredClone(DEFAULT_HARDWARE_SAFETY);
      p.cameras=structuredClone(hw.cameraDefaults?.length?hw.cameraDefaults:DEFAULT_EXAMPLE.cameras);
      p.ubuntu.canFd=hw.canPreset!=="classic";
      p.ubuntu.canBitrate=DEFAULT_EXAMPLE.ubuntu.canBitrate;
      p.ubuntu.canDbitrate=DEFAULT_EXAMPLE.ubuntu.canDbitrate;
    } else {
      p.cameras.forEach((c,i)=>{
        if(c.type==="opencv" && p.platform==="windows" && String(c.index).startsWith("/dev/")) c.index=String(i);
      });
    }
  }
  p.hardware = hw.key;
}

function switchPlatform(platform) {
  const p=STATE.plan;
  if(p.platform===platform)return;
  rememberRig();
  p.platform=platform;
  loadRig(currentRobot(p),true);
  if (typeof studioInvalidatePlanState === "function") studioInvalidatePlanState("hardware");
  render(false);
  showNotice(`已切换到 ${platform==="ubuntu"?"Ubuntu Linux":"Windows"}。端口和相机按系统与本体分别记忆，请核对现场连接。`);
}

function switchHardware(key) {
  const hw=effectiveCatalog().hardware.find(h=>h.key===key);
  if (!hw||key===STATE.plan.hardware)return;
  rememberRig();
  loadRig(hw);
  if (typeof studioInvalidatePlanState === "function") studioInvalidatePlanState("hardware");
  render(false);
  showNotice(`已切换至 ${hw.title}，保留数据与模型配置。请核对设备身份、标定和数据兼容性。`);
}

/* ---------- Export Python Runner & CSV ---------- */

function exportPythonRunner() {
  const errs = validatePlan(STATE.plan);
  requireOk(!errs.length, errs.join("；"));
  const code = decodeBase64Utf8($("runner").textContent);
  const planPayload = structuredClone(STATE.plan);
  // A standalone runner never needs evaluation history, demo data or imported training logs.
  planPayload.results=[];
  planPayload.trainingLogs=[];
  if (planPayload.hardware !== "custom") {
    planPayload.custom = structuredClone(DEFAULT_EXAMPLE.custom);
  }
  const bundleB64 = encodeUtf8Base64(JSON.stringify({ catalog: effectiveCatalog(STATE.plan), plan: planPayload }));
  requireOk(code.includes('PACKAGE = ""'), "内置 Python 运行器模板异常");
  const finalPy = code.replace('PACKAGE = ""', `PACKAGE = "${bundleB64}"`).replace(/\r\n/g, "\n");
  downloadFile(`${fileBaseName()}.py`, finalPy, "text/x-python;charset=utf-8");
  showNotice(`已导出独立运行器 ${fileBaseName()}.py（UTF-8 + LF）。拷到 Ubuntu 后先运行 doctor 和 plan。`);
}

function exportComparisonCSV() {
  const results = (STATE.plan.results || []).filter(r => !!r.isDemo === (STATE.compareSource === "demo"));
  requireOk(results.length > 0, "请先录入评测结果或载入演示样例后再导出 CSV");
  const keys = [
    "variantId", "variantLabel", "policyId", "optTags", "checkpointStep", "isDemo",
    "run", "hardware", "deviceId", "dataset", "task", "calibration", "fps", "cameras",
    "setup", "planContext", "optimizationContext", "rolloutContext", "protocol", "trials", "success", "success_rate", "selectAccuracy", "interventions",
    "smoothnessScore", "time", "delayP50", "delayP95", "failureTags", "notes",
  ];
  const safeCell = (val) => {
    let t = Array.isArray(val) ? val.join("|") : String(val ?? "");
    if (/^\s*[=+@-]/.test(t)) t = "'" + t;
    return `"${t.replaceAll('"', '""')}"`;
  };
  const lines = [
    keys.join(","),
    ...results.map((r) => keys.map((k) => {
      if (k === "success_rate") return safeCell(r.trials > 0 ? (r.success / r.trials).toFixed(4) : "");
      if (k === "delayP95") return safeCell(r.delayP95 ?? r.delay ?? "");
      return safeCell(r[k]);
    }).join(",")),
  ];
  downloadFile(`${fileBaseName()}_${STATE.compareSource}_comparison.csv`, "\uFEFF" + lines.join("\r\n"), "text/csv;charset=utf-8");
  showNotice("已按当前数据来源导出对比 CSV。");
}

/* ---------- Result Entry & Registry Editors ---------- */

function recordEvaluationResult() {
  const p = STATE.plan;
  const val = (id) => ($(id)?.value ?? "").trim();
  const numOrNull = (id) => (val(id) === "" ? null : Number(val(id)));
  const vid = val("res-variant");
  const v = p.variants.find((x) => x.variantId === vid);
  requireOk(v, "请选择有效的实验变体");
  const stepStr = val("res-step") || "last";
  const stepVal = stepStr === "last" ? "last" : Number(stepStr);
  requireOk(stepVal === "last" || (Number.isInteger(stepVal) && stepVal > 0), "训练步数需为正整数或 last");
  const trials = numOrNull("res-trials");
  const success = numOrNull("res-success");
  const interventions = numOrNull("res-interventions") ?? 0;
  requireOk(
    Number.isInteger(trials) && trials > 0 &&
    Number.isInteger(success) && success >= 0 && success <= trials &&
    Number.isInteger(interventions) && interventions >= 0,
    "请填写有效的总次数、成功次数（≤ 总次数）和接管次数"
  );
  const selectAccuracy = numOrNull("res-selectAcc");
  const smoothnessScore = numOrNull("res-smooth");
  const time = numOrNull("res-time");
  const delayP50 = numOrNull("res-p50");
  const delayP95 = numOrNull("res-p95");
  requireOk(selectAccuracy == null || (Number.isFinite(selectAccuracy) && selectAccuracy >= 0 && selectAccuracy <= 100), "指令选对率需在 0～100 之间");
  requireOk(smoothnessScore == null || (Number.isFinite(smoothnessScore) && smoothnessScore >= 1 && smoothnessScore <= 5), "平滑度评分需在 1～5 之间");
  requireOk([time, delayP50, delayP95].every((x) => x == null || (Number.isFinite(x) && x >= 0)), "耗时与延迟不可为负");
  requireOk(delayP50 == null || delayP95 == null || delayP50 <= delayP95, "P95 延迟应大于或等于 P50");
  const protocol = val("res-protocol");
  requireOk(protocol.length > 0, "请填写测试协议编号");
  const failureTags = [...document.querySelectorAll(".res-ftag:checked")].map((el) => el.value);

  STATE.compareSource = "real";
  p.results.unshift({
    variantId: v.variantId,
    variantLabel: v.label,
    policyId: v.policyId,
    optTags: (v.optimizations || []).map((o) => o.id),
    checkpointStep: stepVal,
    isDemo: false,
    run: p.run,
    hardware: p.hardware,
    deviceId: p.deviceId,
    dataset: p.dataset,
    task: p.task,
    calibration: p.calibration,
    fps: p.fps,
    cameras: p.cameras.map((c) => c.key).join("|"),
    setup:JSON.stringify([p.ports, p.cameras, p.physicalIds||{}, p.calibrationDigest||"",p.training.seed]),
    planContext:JSON.stringify([v.base,v.batch,v.lr,v.weightDecay,v.gradClipNorm,v.chunkSize,v.nActionSteps,v.optimizerType,v.schedulerType,v.params,v.lossConfig,v.renameMap,p.dataPipeline.renameMap,p.training.evalSplit,p.training.evalFreq]),
    optimizationContext: JSON.stringify(v.optimizations || []),
    rolloutContext: JSON.stringify([p.rollout || DEFAULT_ROLLOUT, v.rolloutParams || {}]),
    protocol,
    trials,
    success,
    selectAccuracy,
    interventions,
    smoothnessScore,
    time,
    delayP50,
    delayP95,
    failureTags,
    notes: val("res-notes"),
  });
  render(false);
  showNotice(`已记录 ${v.label} @ ${formatStepShort(stepVal)} 步的评测结果。`);
}

function saveCustomHardwareEntry() {
  const key = $("reg-hw-key").value.trim();
  const title = $("reg-hw-title").value.trim();
  const robot = $("reg-hw-robot").value.trim();
  const teacher = $("reg-hw-teacher").value.trim();
  const bus = $("reg-hw-bus").value;
  const driver = $("reg-hw-driver").value.trim();
  const category = $("reg-hw-cat").value;
  const space = $("reg-hw-space").value.trim();
  const unit = $("reg-hw-unit").value.trim();
  const tool = $("reg-hw-tool").value.trim();
  const state = $("reg-hw-state").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  const action = $("reg-hw-action").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  requireOk(ID_RE.test(key) && key !== "custom", "硬件键需为合法标识符且不能为 custom");
  requireOk(title && ID_RE.test(robot), "请填写硬件名称与合法的机器人驱动名");
  requireOk(!teacher || ID_RE.test(teacher), "遥操插件名格式不合法");
  requireOk(state.length > 0 && action.length > 0 && new Set(state).size === state.length && new Set(action).size === action.length, "状态与动作字段需非空且无重复");

  const portKeys = bus === "serial" || bus === "can" ? ["port"] : [];
  const entry = {
    key,
    title,
    desc: `${category} · ${bus} · ${action.length} 维`,
    category,
    robot,
    teacher,
    driver,
    bus,
    unit: unit || "rad",
    space: space || "joint_position",
    tool: tool || "gripper",
    state,
    action,
    portKeys,
    defaultPortsUbuntu: bus === "can" ? ["can0"] : portKeys.length ? ["/dev/ttyACM0"] : [],
    defaultLeadersUbuntu: bus === "can" ? ["can1"] : portKeys.length ? ["/dev/ttyACM1"] : [],
    defaultPortsWindows: bus === "can" ? ["can0"] : portKeys.length ? ["COM3"] : [],
    defaultLeadersWindows: bus === "can" ? ["can1"] : portKeys.length ? ["COM4"] : [],
    role: `${category} · 扩展`,
    safetyNotes: "用户自定义硬件扩展模板，请结合厂商 SDK 核对标定、限位与急停。",
    cameraDefaults: structuredClone(DEFAULT_EXAMPLE.cameras),
    requiresPlugin: true,
  };
  const arr = STATE.plan.customCatalog.hardware;
  const idx = arr.findIndex((h) => h.key === key);
  if (idx >= 0) arr[idx] = entry;
  else arr.push(entry);
  render(false);
  showNotice(`已将自定义硬件 "${title}" (${key}) 加入注册表，可在“01 硬件与环境”直接选用。`);
}

function saveCustomPolicyEntry() {
  const id = $("reg-pol-id").value.trim();
  const title = $("reg-pol-title").value.trim();
  const family = $("reg-pol-fam").value;
  const base = $("reg-pol-base").value.trim();
  const batch = Number($("reg-pol-batch").value);
  const stats = $("reg-pol-stats").value.split(",");
  const chunk = Number($("reg-pol-chunk").value);
  const language = $("reg-pol-lang").checked;
  requireOk(ID_RE.test(id), "策略标识需为合法标识符");
  requireOk(title && Number.isInteger(batch) && batch >= 1 && Number.isInteger(chunk) && chunk >= 1, "请填写有效名称、批大小和分块长度");
  const entry = {
    id,
    title,
    family,
    kind: family === "vla" ? "视觉语言动作" : "模仿学习",
    hint: "用户自定义扩展策略模板。",
    backend: "lerobot",
    base,
    extra: "",
    stats,
    language,
    maxDim: null,
    defaultBatch: batch,
    defaultSteps: 20000,
    defaultLr: 0.0001,
    defaultChunkSize: chunk,
    defaultActionSteps: chunk,
    defaultOptimizer: "adamw",
    defaultScheduler: "",
    chunkSizeKey: "chunk_size",
    actionStepsKey: "n_action_steps",
    lossHint: "按自定义策略配置核对损失定义",
    vramHintGb: 16,
    expectedCameras: [],
    recommendedOpts: [],
    paramsSchema: [],
  };
  const arr = STATE.plan.customCatalog.policies;
  const idx = arr.findIndex((m) => m.id === id);
  if (idx >= 0) arr[idx] = entry;
  else arr.push(entry);
  render(false);
  showNotice(`已将自定义策略 "${title}" (${id}) 加入注册表，可在“03 模型与优化”直接选用。`);
}

function saveCustomOptEntry() {
  const id = $("reg-opt-id").value.trim();
  const title = $("reg-opt-title").value.trim();
  const stage = $("reg-opt-stage").value;
  const appRaw = $("reg-opt-app").value.trim();
  const flag = $("reg-opt-flag").value.trim();
  const defVal = $("reg-opt-def").value.trim();
  const pkey = $("reg-opt-pkey").value.trim() || "value";
  const summary = $("reg-opt-sum").value.trim() || "用户自定义确定性优化插件。";
  requireOk(ID_RE.test(id), "优化插件 ID 需为合法标识符");
  requireOk(title && flag.startsWith("--") && !flag.includes("="), "请填写名称和合法 CLI 参数名（以 -- 开头，不含 =）");
  requireOk(ID_RE.test(pkey), "参数键名需为合法标识符");
  const applicablePolicies = appRaw === "*" || !appRaw ? ["*"] : appRaw.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  const numDef = Number(defVal);
  const isNum = defVal !== "" && Number.isFinite(numDef);
  const entry = {
    id,
    title,
    category: "custom",
    stage,
    applicablePolicies,
    conflictsWith: [],
    extraDeps: [],
    sourceRepo: "",
    reliability: "custom",
    summary,
    params: [{
      key: pkey,
      label: pkey,
      type: isNum ? (Number.isInteger(numDef) ? "int" : "float") : "string",
      default: isNum ? numDef : defVal,
      min: null,
      max: null,
      options: [],
      cliTarget: stage,
      cliFlag: flag,
    }],
    constraints: {},
  };
  const arr = STATE.plan.customCatalog.optimizations;
  const idx = arr.findIndex((o) => o.id === id);
  if (idx >= 0) arr[idx] = entry;
  else arr.push(entry);
  render(false);
  showNotice(`已将自定义优化插件 "${title}" (${id}) 加入注册表，可在“03 模型与优化”中启用。`);
}

/* ---------- Event Listeners ---------- */

function handleError(e) {
  showNotice(e?.message || "操作失败", true);
  if ($("dialog").open) $("dialog").close();
  window.scrollTo(0, 0);
}

function checkInvalidJsonInputs() {
  const bad = $("main").querySelector('[aria-invalid="true"]');
  requireOk(!bad, "页面中存在格式有误的 JSON 输入框，请先修正后再继续");
}

  document.addEventListener("input", (event) => {
  const t = event.target;
  try {
    if (t.dataset.studio) {
      const k = t.dataset.studio;
      const val = t.type === "checkbox" ? t.checked : t.type === "number" ? Number(t.value) : t.value;
      if (k.startsWith("merge.")) {
        const mk = k.slice(6);
        STUDIO.mergeForm[mk] = mk === "alpha" ? Number(t.value) : val;
      } else {
        STUDIO[k] = val;
      }
      return;
    }
    if (t.dataset.path) {
      let val;
      if (t.type === "checkbox") {
        val = t.checked;
      } else if (t.type === "number") {
        val = t.value === "" && t.dataset.nullable === "true" ? null : t.valueAsNumber;
      } else if (t.dataset.kind === "json") {
        val = JSON.parse(t.value);
        const isArrayField = ["custom.state", "custom.action"].includes(t.dataset.path);
        requireOk(
          isArrayField ? Array.isArray(val) && val.every((x) => typeof x === "string") : val && typeof val === "object" && !Array.isArray(val),
          "JSON 顶层类型不符"
        );
      } else {
        val = t.value;
      }
      setByPath(t.dataset.path, val);
      t.removeAttribute("aria-invalid");
      t.setCustomValidity("");
      if (typeof studioInvalidatePlanState === "function") {
        if (/^(ports|leaders|cameras|hardwareSafety|calibrationDigest|deviceId|calibration|fps)/.test(t.dataset.path)) studioInvalidatePlanState("hardware");
        else if (/^(root|dataset|collection\.)/.test(t.dataset.path)) studioInvalidatePlanState("dataset");
        else if (t.dataset.path === "task") studioInvalidatePlanState("task");
      }
      updateSummary();
      return;
    }

    if(t.dataset.special==="physicalId"){
      const ids=STATE.plan.physicalIds ||= {};
      const role=t.dataset.role;
      requireOk(rigRoles().some(x=>x.key===role),"未识别角色");
      const serial=t.value.trim();
      if (serial) ids[role]=serial;
      else delete ids[role];
      return;
    }
    if (t.dataset.special === "multiTasks") {
      STATE.plan.collection.multiTasks = t.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      if (typeof studioInvalidatePlanState === "function") studioInvalidatePlanState("task");
      return;
    }
    if(t.dataset.special==="mergeRoots") {
      STATE.plan.dataPipeline.editOps.mergeRoots=t.value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
      return;
    }
    if (t.dataset.special === "mergeRepoIds") {
      STATE.plan.dataPipeline.editOps.mergeRepoIds = t.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      return;
    }
    if (t.dataset.special === "collectionExtraArgs") {
      STATE.plan.collection.extraArgs = t.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      return;
    }
    if (t.dataset.special === "removeFeatures") {
      STATE.plan.dataPipeline.editOps.removeFeatures = t.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      return;
    }

    if (t.dataset.tristate) {
      const v = t.value === "" ? null : t.value === "true";
      setByPath(t.dataset.tristate, v);
      return;
    }

    if (t.dataset.optV != null) {
      const v = STATE.plan.variants[Number(t.dataset.optV)];
      const entry = variantOptEntry(v, t.dataset.optId);
      if (entry) {
        entry.params = entry.params || {};
        const typ = t.dataset.optType;
        if (typ === "bool") {
          entry.params[t.dataset.optK] = t.checked;
        } else if (typ === "int" || typ === "float") {
          entry.params[t.dataset.optK] = Number(t.value);
        } else if (typ === "list_str") {
          const raw = t.value.trim();
          entry.params[t.dataset.optK] = raw.startsWith("[")
            ? JSON.parse(raw)
            : raw ? raw.split(",").map((x) => x.trim()).filter(Boolean) : [];
        } else if (typ === "json") {
          entry.params[t.dataset.optK] = JSON.parse(t.value);
        } else {
          entry.params[t.dataset.optK] = t.value;
        }
      }
      return;
    }

    if (t.dataset.lossV != null) {
      const v = STATE.plan.variants[Number(t.dataset.lossV)];
      v.lossConfig = v.lossConfig || {};
      const typ = t.dataset.lossT;
      v.lossConfig[t.dataset.lossK] = typ === "bool" ? t.checked : Number(t.value);
      return;
    }

    if (t.dataset.renameSrc != null || t.dataset.renameDst != null) {
      // Committed on 'change' to avoid index shifts while user clears a key mid-typing
      return;
    }
  } catch {
    t.setAttribute("aria-invalid", "true");
    t.setCustomValidity("JSON 语法或类型有误");
  }
});

document.addEventListener("change", (event) => {
  const t = event.target;
  try {
    if (t.dataset.studio) {
      const k = t.dataset.studio;
      const val = t.type === "checkbox" ? t.checked : t.type === "number" ? Number(t.value) : t.value;
      if (k.startsWith("merge.")) {
        const mk = k.slice(6);
        STUDIO.mergeForm[mk] = mk === "alpha" ? Number(t.value) : val;
      } else {
        STUDIO[k] = val;
        if (k === "recordTaskIdx") STUDIO.recordCustomTask = "";
      }
      if (t.tagName === "SELECT" || t.type === "checkbox" || k === "merge.alpha") render(false);
      return;
    }
    if (t.dataset.tristate) {
      const v = t.value === "" ? null : t.value === "true";
      setByPath(t.dataset.tristate, v);
      if (typeof studioInvalidatePlanState === "function") studioInvalidatePlanState("hardware");
      render(false);
      return;
    }
    if (t.dataset.toggleOpt != null) {
      const v = STATE.plan.variants[Number(t.dataset.toggleOpt)];
      const oid = t.dataset.optId;
      const os = optSpec(oid);
      if (t.checked) {
        const defaults = {};
        for (const pd of os?.params || []) {
          if (!pd.fixed) defaults[pd.key] = pd.default;
        }
        v.optimizations = [...(v.optimizations || []).filter((o) => o.id !== oid), { id: oid, params: defaults }];
        if (os?.constraints?.forceActionStepsOne) {
          v.nActionSteps = 1;
        }
      } else {
        v.optimizations = (v.optimizations || []).filter((o) => o.id !== oid);
      }
      render(false);
      return;
    }
    if (t.dataset.renameSrc != null || t.dataset.renameDst != null) {
      const rows = [...$("main").querySelectorAll(".rename-row")];
      const nextMap = {};
      for (const row of rows) {
        const srcEl = row.querySelector("[data-rename-src]");
        const dstEl = row.querySelector("[data-rename-dst]");
        const sk = (srcEl?.value || "").trim();
        const dk = (dstEl?.value || "").trim();
        if (sk && dk) nextMap[sk] = dk;
      }
      STATE.plan.dataPipeline.renameMap = nextMap;
      render(false);
      return;
    }
    if (/^cameras\.\d+\.type$/.test(t.dataset.path||"")) {
      const cIdx = Number(t.dataset.path.split(".")[1]);
      if (t.value !== "intelrealsense") STATE.plan.cameras[cIdx].useDepth = false;
      if (t.value !== "opencv") STATE.plan.cameras[cIdx].fourcc = "";
      if (typeof studioInvalidatePlanState === "function") studioInvalidatePlanState("hardware");
    }
    if (t.dataset.path && (
      t.tagName === "SELECT" ||
      t.type === "checkbox" ||
      t.type === "number" ||
      /^(variants\.\d+\.(label|variantId)|fps)$/.test(t.dataset.path)
    )) {
      render(false);
      return;
    }
    if(t.dataset.special==="compareSource"){
      STATE.compareSource=t.value;
      render(false);
      return;
    }
    if (t.dataset.special === "selectedCheckpoint") {
      STATE.selectedCheckpoint = t.value;
      render(false);
      return;
    }
    if (t.dataset.special === "compareMetric") {
      STATE.compareMetric = t.value;
      render(false);
      return;
    }
    if (t.dataset.special === "compareStepFilter") {
      STATE.compareStepFilter = t.value;
      render(false);
      return;
    }
    if (t.dataset.special === "compareProtocolFilter") {
      STATE.compareProtocolFilter = t.value;
      render(false);
      return;
    }
  } catch (e) {
    handleError(e);
  }
});

document.addEventListener("click", (event) => {
  const btn = event.target.closest("button[data-act]");
  if (!btn) return;
  const { act, key } = btn.dataset;
  try {
    if (act === "close") {
      $("dialog").close();
      return;
    }
    // Never let an unrelated malformed JSON textarea block urgent safety stop / hold / PTY control buttons!
    const urgentSafetyActs = new Set(["studioStop", "studioForceStop", "studioKey", "studioSendEnter"]);
    if (act && urgentSafetyActs.has(act)) {
      Promise.resolve(handleStudioAction(act, key)).catch((e) => handleError(e));
      return;
    }
    checkInvalidJsonInputs();
    const p = STATE.plan;

    if (act && act.startsWith("studio")) {
      Promise.resolve(handleStudioAction(act, key)).catch((e) => handleError(e));
      return;
    }

    switch (act) {
      case "jump":
        STATE.page = Number(key);
        render();
        window.scrollTo(0, 0);
        break;
      case "platform":
        switchPlatform(key);
        break;
      case "hwFilter":
        STATE.hwCategoryFilter = key;
        render(false);
        break;
      case "hardware":
        switchHardware(key);
        break;
      case "newCam": {
        let idx = 0;
        while (p.cameras.some((c) => String(c.index) === String(idx) || c.key === `view${idx}`)) idx++;
        p.cameras.push({ key: `view${idx}`, type: "opencv", index: String(idx), width: 640, height: 480, fps: null, useDepth: false, extraParams: {} });
        render(false);
        break;
      }
      case "dropCam":
        requireOk(p.cameras.length > 1, "视觉工作流至少保留一台相机");
        p.cameras.splice(Number(key), 1);
        render(false);
        break;
      case "addRename": {
        const srcCam = p.cameras[0]?.key || "front";
        const srcKey = `observation.images.${srcCam}`;
        const k = Object.hasOwn(p.dataPipeline.renameMap, srcKey) ? `observation.images.cam_${Object.keys(p.dataPipeline.renameMap).length}` : srcKey;
        p.dataPipeline.renameMap[k] = "observation.images.image";
        render(false);
        break;
      }
      case "dropRename": {
        const entries = Object.entries(p.dataPipeline.renameMap || {});
        entries.splice(Number(key), 1);
        p.dataPipeline.renameMap = Object.fromEntries(entries);
        render(false);
        break;
      }
      case "readMeta":
        $("loadData").click();
        break;
      case "sample":
        STATE.meta = readEmbeddedJson("sample");
        STATE.activeMetaFile = "公开样例 · lerobot/svla_so101_pickplace · 元数据摘录";
        render(false);
        break;
      case "clearMeta":
        STATE.meta = null;
        STATE.activeMetaFile = "";
        render(false);
        break;
      case "preset":
        applyPresetBundle(key);
        render(false);
        showNotice("已生成对照实验变体组，可继续展开任一卡片微调超参与优化插件。");
        break;
      case "addVariantFromPolicy": {
        const nv = makeVariantFromPolicy(key);
        p.variants.push(nv);
        render(false);
        showNotice(`已追加变体 ${nv.variantId}（基于 ${policyTitle(key)}）。`);
        break;
      }
      case "addCustomPolicyVariant": {
        const pid = $("extraPolicy").value.trim();
        requireOk(ID_RE.test(pid), "请输入合法的策略标识（仅字母/数字/短横线/下划线）");
        const nv = makeVariantFromPolicy(pid, { label: `${pid} 自定义变体` });
        p.variants.push(nv);
        render(false);
        showNotice(`已追加第三方策略变体 ${nv.variantId}。`);
        break;
      }
      case "cloneVariant": {
        const src = p.variants[Number(key)];
        const copy = structuredClone(src);
        copy.variantId = uniqueVariantId(`${src.variantId}_opt`);
        copy.label = `${src.label}（对照副本）`;
        p.variants.splice(Number(key) + 1, 0, copy);
        render(false);
        showNotice(`已克隆对照变体 ${copy.variantId}，可为其勾选 RTC / LoRA 等优化做 A/B 对比。`);
        break;
      }
      case "dropVariant":
        requireOk(p.variants.length > 1, "请至少保留一个实验变体");
        p.variants.splice(Number(key), 1);
        render(false);
        break;
      case "ubuntuTab":
        STATE.ubuntuScriptTab = key;
        render(false);
        break;
      case "dlUbuntuScript": {
        const files = buildUbuntuFiles(p);
        const content = files[key];
        requireOk(content != null, "未找到脚本内容");
        downloadFile(key, content.replace(/\r\n/g, "\n"), "text/plain;charset=utf-8");
        showNotice(`已下载 ${key}（UTF-8 + LF 换行，可直接拷贝至 Ubuntu 执行）。`);
        break;
      }
      case "compareTab":
        STATE.compareTab = key;
        render(false);
        break;
      case "loadDemo":
        loadDemoComparisonData();
        render(false);
        showNotice("已载入演示对照数据（含 5k/10k/20k 多步数 + 原生 vs RTC 消融 + Loss 曲线），实测前可随时清空。");
        break;
      case "clearDemo":
        clearDemoComparisonData();
        render(false);
        showNotice("已清空全部演示样例数据。");
        break;
      case "importTrainLog":
        $("loadTrainLog").click();
        break;
      case "addResult":
        recordEvaluationResult();
        break;
      case "dropResult":
        p.results.splice(Number(key), 1);
        render(false);
        break;
      case "csv":
        exportComparisonCSV();
        break;
      case "regTab":
        STATE.registryTab = key;
        render(false);
        break;
      case "saveCustomHw":
        saveCustomHardwareEntry();
        break;
      case "delCustomHw": {
        const removed = p.customCatalog.hardware.splice(Number(key), 1)[0];
        if (removed && p.hardware === removed.key) {
          switchHardware("so101");
        } else {
          render(false);
        }
        showNotice(`已移除自定义硬件 ${removed?.title || ""}`);
        break;
      }
      case "saveCustomPol":
        saveCustomPolicyEntry();
        break;
      case "delCustomPol": {
        const targetPol = p.customCatalog.policies[Number(key)];
        const inUse = targetPol && p.variants.some((v) => v.policyId === targetPol.id);
        requireOk(!inUse, `策略 ${targetPol?.id} 正被当前实验变体使用，请先在“03 模型与优化”中移除对应变体`);
        p.customCatalog.policies.splice(Number(key), 1);
        render(false);
        showNotice(`已移除自定义策略 ${targetPol?.title || ""}`);
        break;
      }
      case "saveCustomOpt":
        saveCustomOptEntry();
        break;
      case "delCustomOpt": {
        const removedOpt = p.customCatalog.optimizations.splice(Number(key), 1)[0];
        if (removedOpt) {
          for (const v of p.variants) {
            v.optimizations = (v.optimizations || []).filter((o) => o.id !== removedOpt.id);
          }
        }
        render(false);
        showNotice(`已移除自定义优化插件 ${removedOpt?.title || ""}（并从变体中自动解绑）。`);
        break;
      }
      case "exportRegistry":
        downloadFile(
          `RobotFlow_Extension_${slug(p.run)}.json`,
          JSON.stringify(p.customCatalog, null, 2) + "\n",
          "application/json;charset=utf-8"
        );
        showNotice("已导出自定义扩展注册表 JSON，可被本工作台或命令行 --registry 直接复用。");
        break;
      case "importRegistry":
        $("loadRegistry").click();
        break;
      case "python":
        exportPythonRunner();
        break;
      case "json": {
        const errs = validatePlan(p);
        requireOk(!errs.length, errs.join("；"));
        downloadFile(`${fileBaseName()}.json`, JSON.stringify(packPlanForSave(), null, 2) + "\n", "application/json;charset=utf-8");
        showNotice(`已导出方案 ${fileBaseName()}.json。`);
        break;
      }
      case "save":
        persistCurrentPlan();
        break;
      case "open":
        openPlansModal();
        break;
      case "import":
        $("loadFile").click();
        break;
      case "pickHardware":
      case "pickData":
      case "pickVariants": {
        const src = migratePlan(loadSavedPlans()[Number(key)].config);
        const keep = packPlanForSave();
        const keys = act === "pickHardware"
          ? ["platform", "ubuntu", "hardware", "deviceId", "calibration", "ports", "leaders", "cameras", "custom", "fps", "physicalIds", "calibrationDigest", "hardwareSafety"]
          : act === "pickData"
          ? ["dataset", "root", "task", "episodes", "collection", "dataPipeline"]
          : ["training", "variants"];
        if(act==="pickHardware"){
          rememberRig();
          keep.hardwareCache=structuredClone(STATE.hardwareCache);
          const custom=src.customCatalog.hardware.filter(h=>h.key===src.hardware);
          keep.customCatalog.hardware=upsertById(keep.customCatalog.hardware,custom,"key");
        } else if(act==="pickVariants"){
          const ids=new Set(src.variants.map(v=>v.policyId));
          const opts=new Set(src.variants.flatMap(v=>(v.optimizations||[]).map(o=>o.id)));
          keep.customCatalog.policies=upsertById(keep.customCatalog.policies,src.customCatalog.policies.filter(m=>ids.has(m.id)),"id");
          keep.customCatalog.optimizations=upsertById(keep.customCatalog.optimizations,src.customCatalog.optimizations.filter(m=>opts.has(m.id)),"id");
        }
        keys.forEach((k) => { keep[k] = src[k]; });
        const prevMeta = STATE.meta, prevMetaName = STATE.activeMetaFile;
        adoptPlan(keep);
        if (act !== "pickData") {
          STATE.meta = prevMeta;
          STATE.activeMetaFile = prevMetaName;
        }
        STATE.page = act === "pickVariants" ? 2 : act === "pickData" ? 1 : 0;
        render(false);
        showNotice("已仅替换所选模块，其余配置保持不变。");
        break;
      }
      case "restore":
        adoptPlan(loadSavedPlans()[Number(key)].config);
        showNotice("已完整载入历史方案。");
        break;
      case "start":
        adoptPlan(DEFAULT_EXAMPLE);
        showNotice("已重置为 RobotFlow v2.1 默认示例方案。");
        break;
    }
  } catch (e) {
    handleError(e);
  }
});

/* ---------- File Input Handlers ---------- */

async function readSmallJsonFile(file) {
  requireOk(file && file.size < 8_000_000, "仅接受小于 8 MB 的 JSON 文件");
  const parsed = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
  requireOk(parsed && typeof parsed === "object" && !Array.isArray(parsed), "JSON 顶层格式不正确");
  return parsed;
}

$("loadData").addEventListener("change", async (event) => {
  try {
    const files = [...event.target.files];
    if (!files.length) return;
    requireOk(
      files.length <= 2 &&
      files.filter((f) => f.name === "info.json").length === 1 &&
      files.every((f) => ["info.json", "stats.json"].includes(f.name)),
      "请选择同一 meta 目录的 info.json，可同时选 stats.json"
    );
    const info = await readSmallJsonFile(files.find((f) => f.name === "info.json"));
    requireOk(info.features && typeof info.features === "object", "info.json 缺少 features");
    const stats = files.length === 2 ? await readSmallJsonFile(files.find((f) => f.name === "stats.json")) : {};
    STATE.meta = { info, stats };
    STATE.activeMetaFile = "本地 · " + files.map((f) => f.name).join(" + ");
    render(false);
    showNotice("元数据体检已完成。");
  } catch (e) {
    STATE.meta = null;
    STATE.activeMetaFile = "";
    render(false);
    handleError(e);
  } finally {
    event.target.value = "";
  }
});

$("loadFile").addEventListener("change", async (event) => {
  try {
    if (!event.target.files.length) return;
    const raw = await readSmallJsonFile(event.target.files[0]);
    const wasV1 = raw.schema === 1;
    adoptPlan(raw);
    showNotice(wasV1 ? "已迁移 v1 方案。请核对本体、标定与模型字段。" : "已导入 RobotFlow v2.1 方案 JSON。");
  } catch (e) {
    handleError(e);
  } finally {
    event.target.value = "";
  }
});

$("loadRegistry").addEventListener("change", async (event) => {
  try {
    if (!event.target.files.length) return;
    const ext = await readSmallJsonFile(event.target.files[0]);
    checkRegistryEntries(ext);
    const cc = structuredClone(STATE.plan.customCatalog);
    if (Array.isArray(ext.hardware)) cc.hardware = upsertById(cc.hardware, ext.hardware, "key");
    if (Array.isArray(ext.policies)) cc.policies = upsertById(cc.policies, ext.policies, "id");
    if (Array.isArray(ext.optimizations)) cc.optimizations = upsertById(cc.optimizations, ext.optimizations, "id");
    checkRegistryEntries(cc);
    STATE.plan.customCatalog=cc;
    render(false);
    showNotice("已成功合入自定义扩展包！新增硬件、策略与优化插件已实时生效。");
  } catch (e) {
    handleError(e);
  } finally {
    event.target.value = "";
  }
});

$("loadTrainLog").addEventListener("change", async (event) => {
  try {
    const files = [...event.target.files];
    if (!files.length) return;
    const pendingLogs=[];
    for (const f of files) {
      requireOk(f.size < 12_000_000, `${f.name} 超过 12 MB 上限`);
      const parsed = parseTrainingLog(await f.text(), f.name);
      pendingLogs.push(parsed);
    }
    const added=pendingLogs.length;
    STATE.plan.trainingLogs.push(...pendingLogs);
    STATE.compareSource="real";
    STATE.compareTab = "loss";
    render(false);
    showNotice(`已导入 ${added} 份训练日志并绘制 Loss 对比曲线。`);
  } catch (e) {
    handleError(e);
  } finally {
    event.target.value = "";
  }
});

/* ---------- Bootstrap ---------- */
STATE.plan = migratePlan(DEFAULT_EXAMPLE);
render();
studioInit();
