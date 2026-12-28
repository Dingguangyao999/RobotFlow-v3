"use strict";

/* ============================================================================
 * RobotFlow v2.1 · State, Registry Extension Engine, Migration & Domain Logic
 * ============================================================================ */

const $ = (id) => document.getElementById(id);
const readEmbeddedJson = (id) => JSON.parse($(id).textContent);

const BASE_CATALOG = readEmbeddedJson("catalog");
const DEFAULT_EXAMPLE = readEmbeddedJson("example");

const VIEWS = [
  "硬件与环境",
  "数据与标注",
  "模型与优化",
  "运行清单",
  "Ubuntu 适配",
  "评测与对比",
  "扩展与参考",
];

const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const FIELD_RE = /^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$/;
const REPO_RE = /^[\w-]+\/[\w.-]+$/;
const ENDPOINT_RE = /^(?:tcp:\/\/|tcp\/)?[A-Za-z0-9._-]+:\d{1,5}$/;

const RESERVED_POLICY_KEYS = new Set([
  "path", "pretrained_path", "type", "push_to_hub", "repo_id",
  "trust_remote_code", "device", "normalization_mapping", "use_relative_actions",
  "optimizer_lr","optimizer_weight_decay","optimizer_grad_clip_norm","chunk_size","n_action_steps","horizon","action_chunk_size","base_model_path",
]);
const RESERVED_ROLLOUT_KEYS = new Set([
  "policy", "robot", "teleop", "device", "fps", "task", "duration", "inference", "strategy", "rename_map", "dataset", "resume", "play_sounds", "interactive", "return_to_initial_position",
]);
const RESERVED_SAFETY_KEYS = new Set([
  "hold_position_on_connect", "disable_torque_on_disconnect", "max_relative_target",
  "left_arm_config.hold_position_on_connect", "left_arm_config.disable_torque_on_disconnect", "left_arm_config.max_relative_target",
  "right_arm_config.hold_position_on_connect", "right_arm_config.disable_torque_on_disconnect", "right_arm_config.max_relative_target",
]);
const ALLOWED_COLLECTION_EXTRA_KEYS = new Set([
  "--dataset.encoder_threads",
  "--dataset.encoder_queue_maxsize",
  "--dataset.rgb_encoder.crf",
  "--dataset.rgb_encoder.preset",
  "--dataset.rgb_encoder.g",
  "--dataset.rgb_encoder.pix_fmt",
  "--dataset.rgb_encoder.fast_decode",
  "--dataset.rgb_encoder.video_backend",
  "--dataset.depth_encoder.vcodec",
  "--dataset.depth_encoder.crf",
  "--dataset.depth_encoder.preset",
  "--dataset.depth_encoder.g",
  "--dataset.depth_encoder.pix_fmt",
  "--dataset.depth_encoder.depth_min",
  "--dataset.depth_encoder.depth_max",
  "--dataset.depth_encoder.shift",
  "--dataset.depth_encoder.use_log",
  "--dataset.tags",
  "--dataset.no_stamp",
  "--display_ip",
]);
const DEFAULT_COLLECTION = {
  episodeTimeS: 60,
  resetTimeS: 15,
  displayData: true,
  displayMode: "rerun",
  displayPort: null,
  displayFps: null,
  displayCompressed: false,
  playSounds: false,
  resume: false,
  videoEncoding: true,
  streamingEncoding: false,
  videoEncodingBatchSize: 1,
  imageWriterThreads: null,
  imageWriterProcesses: null,
  multiTasks: [],
  extraArgs: [],
};
const EXTRA_ARG_RE = /^--[A-Za-z_][A-Za-z0-9_.-]*=[^\r\n\0]+$/;
const DEFAULT_ROLLOUT = {
  interactive: false,
  returnToInitialPosition: false,
  displayData: false,
  displayMode: "rerun",
  displayPort: 9877,
  interpolationMultiplier: 1,
};
const DEFAULT_HARDWARE_SAFETY = {
  holdPositionOnConnect: null,
  disableTorqueOnDisconnect: null,
  maxRelativeTarget: null,
  calibrationIdOverride: "",
  leaderCalibrationIdOverride: "",
};
const DEFAULT_RUNTIME = {
  pythonBin: "",
  extraPath: "",
  offlineMode: false,
  numWorkers: null,
};

const FAILURE_TAG_PRESETS = [
  "抓取滑脱",
  "定位偏移",
  "语言指令误判",
  "轨迹抖动/停顿",
  "夹爪时机异常",
  "碰撞/超限中止",
  "超时未完成",
];

const STATE = {
  plan: null,
  page: 0,
  meta: null,
  activeMetaFile: "",
  hardwareCache: {},
  hwCategoryFilter: "全部",
  ubuntuScriptTab: "ubuntu_setup.sh",
  selectedCheckpoint: "last",
  compareTab: "scaling", // scaling | stepbar | ablation | loss
  compareMetric: "success_rate", // success_rate | delayP95 | interventions | selectAccuracy
  compareProtocolFilter: "ALL",
  compareStepFilter: "ALL",
  compareSource: "real",
  registryTab: "hardware", // hardware | policies | optimizations
  hasDemoResults: false,
};

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

function slug(s) {
  return String(s || "").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 64) || "plan";
}

function encodeUtf8Base64(text) {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

function decodeBase64Utf8(b64) {
  const raw = atob(b64.trim());
  const bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0));
  return new TextDecoder("utf-8").decode(bytes);
}

function requireOk(ok, message) {
  if (!ok) throw new Error(message);
}

function getByPath(path, obj = STATE.plan) {
  return path.split(".").reduce((acc, k) => (acc == null ? undefined : acc[k]), obj);
}

function setByPath(path, value, obj = STATE.plan) {
  const keys = path.split(".");
  if (keys.some((k) => ["__proto__", "constructor", "prototype"].includes(k))) {
    throw new Error("无效字段路径");
  }
  const last = keys.pop();
  const target = keys.reduce((acc, k) => acc[k], obj);
  target[last] = value;
}

/* ---------- Effective Catalog (Base + plan.customCatalog) ---------- */

function upsertById(baseArr, extArr, idKey) {
  const out = structuredClone(baseArr || []);
  const index = new Map(out.map((item, i) => [item[idKey], i]));
  for (const item of extArr || []) {
    if (!item || typeof item !== "object" || !item[idKey]) continue;
    const copy = structuredClone(item);
    copy._custom = true;
    if (index.has(item[idKey])) {
      out[index.get(item[idKey])] = copy;
    } else {
      index.set(item[idKey], out.length);
      out.push(copy);
    }
  }
  return out;
}

function effectiveCatalog(plan = STATE.plan) {
  const cc = plan?.customCatalog || {};
  return {
    ...BASE_CATALOG,
    hardware: upsertById(BASE_CATALOG.hardware, cc.hardware, "key"),
    policies: upsertById(BASE_CATALOG.policies, cc.policies, "id"),
    optimizations: upsertById(BASE_CATALOG.optimizations, cc.optimizations, "id"),
    dataOps: BASE_CATALOG.dataOps || [],
    references: BASE_CATALOG.references || [],
  };
}

function checkRegistryEntries(obj) {
  for (const [group,field] of [["hardware","key"],["policies","id"],["optimizations","id"]]) {
    if (obj[group]==null) continue;
    requireOk(Array.isArray(obj[group]), `扩展包 ${group} 必须是数组`);
    const used = new Set();
    for (const item of obj[group]) {
      const id = item?.[field];
      requireOk(typeof id==="string" && ID_RE.test(id) && !used.has(id), `${group} 中标识无效或重复`);
      used.add(id);
      if (group==="hardware") {
        requireOk(typeof item.title==="string" && ID_RE.test(item.robot||"") && (!item.teacher || ID_RE.test(item.teacher)),
          `${id} 缺少有效的本体名称或驱动标识`);
        for (const k of ["state","action","portKeys"]) {
          const fields=item[k];
          requireOk(Array.isArray(fields) && (k==="portKeys" || fields.length) &&
            fields.every(x=>typeof x==="string" && x.trim() && (k!=="portKeys" || FIELD_RE.test(x))) &&
            new Set(fields).size===fields.length, `${id} 请核对 ${k} 的顺序、名称和重复项`);
        }
        if (item.units) requireOk(item.action.every(k=>typeof item.units[k]==="string" && item.units[k].trim()) &&
          Object.keys(item.units).length===item.action.length,`${id} 请完整填写各个动作通道的单位`);
      } else {
        for (const k of ["paramsSchema","params"]) {
          if (item[k]!=null) requireOk(Array.isArray(item[k]) && item[k].every(q=>q&&FIELD_RE.test(q.key||"")),
            `${id} 的参数字段不完整`);
        }
        if(group==="optimizations") requireOk(Array.isArray(item.applicablePolicies) && Array.isArray(item.params),
          `${id} 需要声明适用策略与参数列表`);
      }
    }
  }
}

function rigRoles(plan = STATE.plan) {
  const hw = currentRobot(plan), out=[];
  for (const prefix of (hw.teacher?["robot","teleop"]:["robot"])) {
    const ports = prefix==="robot"?plan.ports:plan.leaders;
    const fields = hw.portKeys?.length ? hw.portKeys : [""];
    fields.forEach((field,i)=>{
      const key=prefix+(field?"."+field:"");
      const stable=plan.platform==="ubuntu" && hw.bus==="serial" && /^\/dev\/serial\/by-id\/[^/]+$/.test(ports[i]||"");
      out.push({key,port:ports[i],stable,missing:!stable && !plan.physicalIds?.[key]});
    });
  }
  return out;
}

function currentRobot(plan = STATE.plan) {
  const cat = effectiveCatalog(plan);
  const customTpl = cat.hardware.find((h) => h.key === "custom") || { key: "custom", portKeys: [] };
  if (plan.hardware === "custom") {
    return { ...customTpl, ...plan.custom, key: "custom", portKeys: [] };
  }
  return cat.hardware.find((h) => h.key === plan.hardware) ||
    { key:plan.hardware, title:"缺少设备模板", portKeys:[], state:[], action:[], missing:true, requiresPlugin:true };
}

function policySpec(id, plan = STATE.plan) {
  return effectiveCatalog(plan).policies.find((m) => m.id === id) || null;
}

function optSpec(id, plan = STATE.plan) {
  return effectiveCatalog(plan).optimizations.find((o) => o.id === id) || null;
}

function policyTitle(id, plan = STATE.plan) {
  return policySpec(id, plan)?.title || id;
}

function optTitle(id, plan = STATE.plan) {
  return optSpec(id, plan)?.title || id;
}

/* ---------- Plan Migration (v1 -> v2) & Normalization ---------- */

function makeVariantFromPolicy(policyId, opts = {}) {
  const spec = policySpec(policyId, opts.plan || STATE.plan);
  const vid = opts.variantId || uniqueVariantId(policyId, opts.plan || STATE.plan);
  return {
    variantId: vid,
    label: opts.label || (spec ? `${spec.title} 原生` : policyId),
    policyId,
    base: opts.base !== undefined ? opts.base : (spec?.base || ""),
    batch: opts.batch !== undefined ? opts.batch : (spec?.defaultBatch || 4),
    steps: opts.steps ?? null,
    saveFreq: opts.saveFreq ?? null,
    lr: opts.lr !== undefined ? opts.lr : (spec?.defaultLr ?? null),
    weightDecay: opts.weightDecay !== undefined ? opts.weightDecay : (spec?.defaultWeightDecay ?? 0.0001),
    gradClipNorm: opts.gradClipNorm !== undefined ? opts.gradClipNorm : (spec?.defaultClip ?? 10),
    optimizerType: opts.optimizerType !== undefined ? opts.optimizerType : (spec?.defaultOptimizer || "adamw"),
    schedulerType: opts.schedulerType !== undefined ? opts.schedulerType : (spec?.defaultScheduler || ""),
    chunkSize: opts.chunkSize !== undefined ? opts.chunkSize : (spec?.defaultChunkSize ?? null),
    nActionSteps: opts.nActionSteps !== undefined ? opts.nActionSteps : (spec?.defaultActionSteps ?? null),
    lossConfig: structuredClone(opts.lossConfig || {}),
    renameMap: structuredClone(opts.renameMap || {}),
    optimizations: structuredClone(opts.optimizations || []),
    params: structuredClone(opts.params || {}),
    rolloutParams: structuredClone(opts.rolloutParams || {}),
    runtime: structuredClone(opts.runtime || {}),
  };
}

function uniqueVariantId(baseId, plan = STATE.plan) {
  const used = new Set((plan?.variants || []).map((v) => v.variantId));
  const cleanBase = slug(baseId).replace(/^_+/, "") || "variant";
  if (!used.has(cleanBase)) return cleanBase;
  let n = 2;
  while (used.has(`${cleanBase}_${n}`)) n++;
  return `${cleanBase}_${n}`;
}

function normalizeCheckpointStep(raw) {
  if (raw == null) return null;
  if (typeof raw === "number") {
    return Number.isSafeInteger(raw) && raw > 0 ? raw : null;
  }
  if (typeof raw !== "string") return null;
  const s = raw.trim();
  if (!s) return null;
  if (s === "last") return "last";
  if (/^\d+$/.test(s)) {
    const n = Number(s);
    return Number.isSafeInteger(n) && n > 0 ? n : null;
  }
  if (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(s) || /^0[xXoObB]/.test(s)) {
    return null;
  }
  if (s.length <= 64 && /^[A-Za-z0-9._-]+$/.test(s) && s !== "." && s !== "..") {
    return s;
  }
  return null;
}

function migratePlan(raw) {
  requireOk(raw && typeof raw === "object" && !Array.isArray(raw), "方案必须为 JSON 对象");
  requireOk(raw.schema === 1 || raw.schema === 2, `不支持的配置版本 schema=${raw.schema}`);
  const data = structuredClone(raw);

  if (data.schema === 1) {
    const ports = [...(data.ports || []), ...(data.leaders || [])];
    const isWin = ports.some((x) => typeof x === "string" && /^COM\d+/i.test(x));
    const isLinux = ports.some((x) => typeof x === "string" && (x.startsWith("/dev/") || x.startsWith("can")));
    data.schema = 2;
    data.platform = isLinux ? "ubuntu" : isWin ? "windows" : "ubuntu";
    data.ubuntu = structuredClone(DEFAULT_EXAMPLE.ubuntu);
    data.customCatalog = { hardware: [], policies: [], optimizations: [] };
    data.collection = { ...structuredClone(DEFAULT_COLLECTION), ...structuredClone(DEFAULT_EXAMPLE.collection) };
    data.dataPipeline = structuredClone(DEFAULT_EXAMPLE.dataPipeline);
    data.training = {
      steps: data.steps ?? 20000,
      saveFreq: 5000,
      logFreq: 100,
      evalFreq: 0,
      seed: data.seed ?? 42,
      device: data.device ?? "cuda",
      duration: data.duration ?? 20,
      resume: false,
    };
    delete data.steps;
    delete data.seed;
    delete data.device;
    delete data.duration;

    const oldPolicies = Array.isArray(data.policies) ? data.policies : [];
    delete data.policies;
    data.variants = oldPolicies.map((m) => {
      const sp = BASE_CATALOG.policies.find((x) => x.id === m.id);
      const params = structuredClone(m.params || {});
      const chunkKey = sp?.chunkSizeKey || "chunk_size", actionKey=sp?.actionStepsKey || "n_action_steps";
      const chunkSize = params[chunkKey] ?? sp?.defaultChunkSize ?? null;
      const nActionSteps = params[actionKey] ?? sp?.defaultActionSteps ?? null;
      delete params[chunkKey];
      delete params[actionKey];
      return {
        variantId: m.id,
        label: sp ? sp.title : m.id,
        policyId: m.id,
        base: typeof m.base === "string" ? m.base : (sp?.base || ""),
        batch: Number.isInteger(m.batch) ? m.batch : (sp?.defaultBatch || 4),
        steps: null,
        saveFreq: null,
        lr: sp?.defaultLr ?? null,
        weightDecay: sp?.defaultWeightDecay ?? null,
        gradClipNorm: sp?.defaultClip ?? null,
        optimizerType: sp?.defaultOptimizer || "adamw",
        schedulerType: sp?.defaultScheduler || "",
        chunkSize,
        nActionSteps,
        lossConfig: {},
        renameMap: {},
        optimizations: [],
        params,
        rolloutParams: {},
      };
    });
    data.cameras = (data.cameras || []).map((c) => ({
      key: c.key,
      type: c.type || "opencv",
      index: String(c.index ?? "0"),
      width: c.width ?? 640,
      height: c.height ?? 480,
      fps: c.fps ?? null,
      useDepth: Boolean(c.useDepth),
      extraParams: c.extraParams && typeof c.extraParams === "object" ? c.extraParams : {},
    }));
    data.results = (data.results || []).map((r) => ({
      ...r,
      variantId: r.variantId || r.model || "",
      variantLabel: r.variantLabel || policyTitle(r.model || ""),
      policyId: r.policyId || r.model || "",
      optTags: Array.isArray(r.optTags) ? r.optTags : [],
      checkpointStep: r.checkpointStep ?? r.steps ?? "last",
      delayP95: r.delayP95 ?? r.delay ?? null,
      delayP50: r.delayP50 ?? null,
      selectAccuracy: r.selectAccuracy ?? null,
      graspRate: r.graspRate ?? null,
      smoothnessScore: r.smoothnessScore ?? null,
      failureTags: Array.isArray(r.failureTags) ? r.failureTags : [],
    }));
    data.trainingLogs = [];
  }

  // Ensure all v2 sections exist
  data.platform = data.platform === "windows" ? "windows" : "ubuntu";
  data.physicalIds = data.physicalIds || {};
  data.calibrationDigest = data.calibrationDigest || "";
  data.ubuntu = { ...structuredClone(DEFAULT_EXAMPLE.ubuntu), ...(data.ubuntu || {}) };
  data.custom = { ...structuredClone(DEFAULT_EXAMPLE.custom), ...(data.custom || {}) };
  data.customCatalog = {
    hardware: Array.isArray(data.customCatalog?.hardware) ? data.customCatalog.hardware : [],
    policies: Array.isArray(data.customCatalog?.policies) ? data.customCatalog.policies : [],
    optimizations: Array.isArray(data.customCatalog?.optimizations) ? data.customCatalog.optimizations : [],
  };
  data.collection = { ...structuredClone(DEFAULT_COLLECTION), ...structuredClone(DEFAULT_EXAMPLE.collection), ...(data.collection || {}) };
  if (!Array.isArray(data.collection.multiTasks)) data.collection.multiTasks = [];
  if (!Array.isArray(data.collection.extraArgs)) data.collection.extraArgs = [];
  data.dataPipeline = {
    renameMap: data.dataPipeline?.renameMap && typeof data.dataPipeline.renameMap === "object" ? data.dataPipeline.renameMap : {},
    editOps: { ...structuredClone(DEFAULT_EXAMPLE.dataPipeline.editOps), ...(data.dataPipeline?.editOps || {}) },
  };
  data.training = { ...structuredClone(DEFAULT_EXAMPLE.training), ...(data.training || {}) };
  data.rollout = { ...structuredClone(DEFAULT_ROLLOUT), ...(data.rollout || {}) };
  data.hardwareSafety = { ...structuredClone(DEFAULT_HARDWARE_SAFETY), ...(data.hardwareSafety || {}) };
  data.runtime = { ...structuredClone(DEFAULT_RUNTIME), ...(data.runtime || {}) };
  data.cameras = (data.cameras || []).map((c) => ({
    key: c.key ?? "front",
    type: c.type || "opencv",
    index: String(c.index ?? "0"),
    width: Number(c.width ?? 640),
    height: Number(c.height ?? 480),
    fps: c.fps === "" || c.fps == null ? null : Number(c.fps),
    useDepth: Boolean(c.useDepth),
    fourcc: typeof c.fourcc === "string" ? c.fourcc : "",
    extraParams: c.extraParams && typeof c.extraParams === "object" ? c.extraParams : {},
  }));
  data.variants = (data.variants || []).map((v) => ({
    variantId: v.variantId,
    label: v.label || v.variantId,
    policyId: v.policyId,
    base: typeof v.base === "string" ? v.base : "",
    batch: v.batch,
    steps: v.steps === "" || v.steps == null ? null : Number(v.steps),
    saveFreq: v.saveFreq === "" || v.saveFreq == null ? null : Number(v.saveFreq),
    lr: v.lr === "" || v.lr == null ? null : Number(v.lr),
    weightDecay: v.weightDecay === "" || v.weightDecay == null ? null : Number(v.weightDecay),
    gradClipNorm: v.gradClipNorm === "" || v.gradClipNorm == null ? null : Number(v.gradClipNorm),
    optimizerType: v.optimizerType || "",
    schedulerType: v.schedulerType || "",
    chunkSize: v.chunkSize === "" || v.chunkSize == null ? null : Number(v.chunkSize),
    nActionSteps: v.nActionSteps === "" || v.nActionSteps == null ? null : Number(v.nActionSteps),
    lossConfig: v.lossConfig && typeof v.lossConfig === "object" ? v.lossConfig : {},
    renameMap: v.renameMap && typeof v.renameMap === "object" ? v.renameMap : {},
    optimizations: Array.isArray(v.optimizations) ? v.optimizations : [],
    params: v.params && typeof v.params === "object" ? v.params : {},
    rolloutParams: v.rolloutParams && typeof v.rolloutParams === "object" ? v.rolloutParams : {},
    runtime: v.runtime && typeof v.runtime === "object" ? v.runtime : {},
  }));
  checkRegistryEntries(data.customCatalog);
  data.results = Array.isArray(data.results) ? data.results : [];
  for(const r of data.results) {
    requireOk(r && Number.isSafeInteger(r.trials) && r.trials>0 && Number.isSafeInteger(r.success)
      && r.success>=0 && r.success<=r.trials, "导入评测的试验数或成功数无效");
    const normStep = normalizeCheckpointStep(r.checkpointStep);
    requireOk(normStep != null, "评测步数无效");
    r.checkpointStep = normStep;
    requireOk(r.isDemo==null || typeof r.isDemo==="boolean", "评测来源标记无效");
    for (const k of ["failureTags","optTags"]) requireOk(r[k]==null || (Array.isArray(r[k]) && r[k].every(x=>typeof x==="string")), "评测标签格式有误");
    for (const k of ["delay","delayP50","delayP95","smoothnessScore","selectAccuracy","interventions","time"]) {
      requireOk(r[k]==null || (Number.isFinite(r[k]) && r[k]>=0), `评测 ${k} 应为非负数值`);
    }
    requireOk(r.delayP50==null || r.delayP95==null || r.delayP50<=r.delayP95,"评测 P95 不应低于 P50");
    requireOk((r.selectAccuracy==null || r.selectAccuracy<=100) && (r.smoothnessScore==null || (r.smoothnessScore>=1 && r.smoothnessScore<=5)), "评测比例或评分超出范围");
  }
  data.trainingLogs = Array.isArray(data.trainingLogs) ? data.trainingLogs : [];
  for(const log of data.trainingLogs) {
    requireOk(log && Array.isArray(log.points) && log.points.length && log.points.every(pt=>pt&&Number.isSafeInteger(pt.step) &&
      pt.step>=0 && Number.isFinite(pt.loss)) && (log.isDemo==null || typeof log.isDemo==="boolean"), "导入日志含无效步数、来源或损失值");
    log.points.sort((a,b)=>a.step-b.step);
    if(log.points.length>500) {
      const all=log.points;
      log.originalCount=all.length;
      log.points=Array.from({length:500},(_,i)=>all[Math.round(i*(all.length-1)/499)]);
    }
  }
  return data;
}

/* ---------- Variant Helpers, Checkpoint Schedule & Validation ---------- */

function effectiveVariantSteps(v, plan = STATE.plan) {
  return v.steps != null && Number.isInteger(v.steps) ? v.steps : plan.training.steps;
}

function effectiveVariantSaveFreq(v, plan = STATE.plan) {
  return v.saveFreq != null && Number.isInteger(v.saveFreq) ? v.saveFreq : plan.training.saveFreq;
}

function checkpointSchedule(steps, saveFreq) {
  if (!Number.isInteger(steps) || steps <= 0) return [];
  if (!Number.isInteger(saveFreq) || saveFreq <= 0) return [steps];
  const count = Math.floor(steps / saveFreq);
  const stride = Math.max(1, Math.ceil(count / 15));
  const pts = [];
  for (let i = 1; i <= count; i += stride) pts.push(i * saveFreq);
  if (pts[pts.length - 1] !== steps) pts.push(steps);
  return pts;
}

function isScheduled(v,step,plan=STATE.plan){
  const total = effectiveVariantSteps(v,plan), every = effectiveVariantSaveFreq(v,plan);
  const n = Number(step);
  return step==="last" || (Number.isInteger(n) && n>0 && n<=total && (n===total || (every>0 && n%every===0)));
}

function formatStepId(step,total=0) {
  if (step === "last" || step == null || step === "") return "last";
  const n=Number(step);
  return Number.isInteger(n) && n>0 ? String(n).padStart(Math.max(6,String(total).length),"0") : String(step);
}

function cameraStreams(plan) {
  const result=[];
  for(const c of plan.cameras) {
    if (c.extraParams?.use_rgb!==false) result.push({...c,channels:3});
    if (c.useDepth) result.push({...c,key:c.key+"_depth",channels:1});
  }
  return result;
}

function variantHasOpt(variant, optId) {
  return (variant.optimizations || []).some((o) => o.id === optId);
}

function variantOptEntry(variant, optId) {
  return (variant.optimizations || []).find((o) => o.id === optId) || null;
}

function optConflictsOnVariant(variant, optId, plan = STATE.plan) {
  const spec = optSpec(optId, plan);
  if (!spec) return [];
  const active = new Set((variant.optimizations || []).map((o) => o.id));
  const conflicts = [];
  for (const c of spec.conflictsWith || []) {
    if (active.has(c)) conflicts.push(c);
  }
  for (const aId of active) {
    if (aId === optId) continue;
    const aSpec = optSpec(aId, plan);
    if ((aSpec?.conflictsWith || []).includes(optId) && !conflicts.includes(aId)) {
      conflicts.push(aId);
    }
  }
  return conflicts;
}

function requiredExtras(plan = STATE.plan) {
  const cat = effectiveCatalog(plan);
  const hw = currentRobot(plan);
  const ubp = cat.ubuntuPresets || {};
  const list = [...(ubp.defaultExtras || ["core_scripts", "training"])];
  if (hw.driver) list.push(hw.driver);
  const camExtras = ubp.cameraExtras || {};
  for (const cam of plan.cameras) {
    const ex = camExtras[cam.type || "opencv"];
    if (ex) list.push(ex);
  }
  for (const v of plan.variants) {
    const sp = policySpec(v.policyId, plan);
    if (sp?.extra) list.push(sp.extra);
    for (const o of v.optimizations || []) {
      const os = optSpec(o.id, plan);
      if (os?.extraDeps) list.push(...os.extraDeps);
    }
  }
  return [...new Set(list.filter(Boolean))];
}

function validatePlan(plan = STATE.plan) {
  const errs = [];
  const cat = effectiveCatalog(plan);
  const hw = currentRobot(plan);
  if (hw.missing) errs.push(`硬件模板 ${plan.hardware} 不存在，请先导入对应扩展包`);
  if ([...plan.ports,...plan.leaders].some(x=>typeof x!=="string" || x.trim()!==x)) errs.push("端口应为不含首尾空格的字符串");
  if (hw.bus==="can" && [...plan.ports,...plan.leaders].some(port=>!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}$/.test(port))) errs.push("CAN 接口名无效");
  if (hw.bus==="serial" && [...plan.ports,...plan.leaders].some(port=>plan.platform==="windows" ? /^\/dev\//i.test(port) : /^COM\d+$/i.test(port))) errs.push("端口与当前系统不符，请检查设备路径");
  if (plan.calibrationDigest && !/^[0-9a-f]{64}$/i.test(plan.calibrationDigest)) errs.push("标定摘要须为 64 位十六进制");
  const serials=plan.physicalIds||{};
  if (typeof serials!=="object" || Array.isArray(serials) || Object.entries(serials).some(([k,v])=>!FIELD_RE.test(k)||typeof v!=="string"||!v.trim()||v.trim()!==v||/[\x00-\x1f\x7f]/.test(v)) ||
      new Set(Object.values(serials)).size!==Object.keys(serials).length) errs.push("物理标识需为角色到唯一设备序列号的键值表");
  if (plan.training.evalFreq>0 && !(plan.training.evalSplit>0 && plan.training.evalSplit<1)) errs.push("留出比例须在 0 和 1 之间");
  if (!["cpu","cuda","mps"].includes(plan.training.device)) errs.push("计算设备应为 cpu、cuda 或 mps");
  const ro = plan.rollout || DEFAULT_ROLLOUT;
  if (!["rerun", "foxglove"].includes(ro.displayMode || "rerun")) errs.push("rollout.displayMode 仅支持 rerun 或 foxglove");
  if (!Number.isInteger(ro.displayPort ?? 9877) || (ro.displayPort ?? 9877) < 1 || (ro.displayPort ?? 9877) > 65535) errs.push("rollout.displayPort 需为 1～65535");
  if (!Number.isInteger(ro.interpolationMultiplier ?? 1) || (ro.interpolationMultiplier ?? 1) < 1 || (ro.interpolationMultiplier ?? 1) > 8) errs.push("rollout.interpolationMultiplier 需为 1～8");
  const hs = plan.hardwareSafety || DEFAULT_HARDWARE_SAFETY;
  const supSafety = new Set(hw.supportedSafetyFlags || []);
  for (const ck of ["calibrationIdOverride", "leaderCalibrationIdOverride"]) {
    if (hs[ck] && !ID_RE.test(String(hs[ck]))) errs.push(`hardwareSafety.${ck} 标识格式无效`);
  }
  if (hs.holdPositionOnConnect != null && plan.hardware !== "custom" && !supSafety.has("hold_position_on_connect")) errs.push(`本体 ${plan.hardware} 不支持 hold_position_on_connect`);
  if (hs.disableTorqueOnDisconnect != null && plan.hardware !== "custom" && !supSafety.has("disable_torque_on_disconnect")) errs.push(`本体 ${plan.hardware} 不支持 disable_torque_on_disconnect`);
  if (hs.maxRelativeTarget != null) {
    if (!Number.isFinite(hs.maxRelativeTarget) || hs.maxRelativeTarget < 0.1 || hs.maxRelativeTarget > 360) errs.push("hardwareSafety.maxRelativeTarget 需在 0.1～360 之间");
    if (plan.hardware !== "custom" && !supSafety.has("max_relative_target")) errs.push(`本体 ${plan.hardware} 不支持 max_relative_target`);
  }
  const col = plan.collection || DEFAULT_COLLECTION;
  if (!["rerun", "foxglove"].includes(col.displayMode || "rerun")) errs.push("collection.displayMode 仅支持 rerun 或 foxglove");
  if (col.displayPort != null && (!Number.isInteger(col.displayPort) || col.displayPort < 1 || col.displayPort > 65535)) errs.push("collection.displayPort 需为 1～65535 的整数");
  if (col.displayFps != null && (!Number.isInteger(col.displayFps) || col.displayFps < 1 || col.displayFps > 240)) errs.push("collection.displayFps 需为 1～240 的整数");
  if (!Number.isInteger(col.videoEncodingBatchSize ?? 1) || (col.videoEncodingBatchSize ?? 1) < 1 || (col.videoEncodingBatchSize ?? 1) > 1000) errs.push("collection.videoEncodingBatchSize 需为 1～1000 的整数");
  if (col.imageWriterThreads != null && (!Number.isInteger(col.imageWriterThreads) || col.imageWriterThreads < 1 || col.imageWriterThreads > 32)) errs.push("collection.imageWriterThreads 需为 1～32 的整数");
  if (col.imageWriterProcesses != null && (!Number.isInteger(col.imageWriterProcesses) || col.imageWriterProcesses < 0 || col.imageWriterProcesses > 32)) errs.push("collection.imageWriterProcesses 需为 0～32 的整数");
  if (!["libsvtav1", "h264", "hevc"].includes(plan.ubuntu?.vcodec || "libsvtav1")) errs.push("ubuntu.vcodec 仅支持 libsvtav1 / h264 / hevc");
  if (Array.isArray(col.extraArgs)) {
    const seenExtra = new Set();
    for (const rawFlag of col.extraArgs) {
      const f = String(rawFlag || "").trim();
      const fk = f.split("=")[0];
      if (!EXTRA_ARG_RE.test(f)) errs.push(`采集附加参数格式无效: ${f}`);
      else if (!ALLOWED_COLLECTION_EXTRA_KEYS.has(fk)) errs.push(`采集附加参数仅允许安全调优白名单字段，拒绝: ${fk}`);
      else if (seenExtra.has(fk)) errs.push(`采集附加参数重复: ${fk}`);
      seenExtra.add(fk);
    }
  }
  if (plan.hardware === "custom") {
    for (const grp of ["robotParams", "teacherParams"]) {
      for (const k of Object.keys(plan.custom?.[grp] || {})) {
        if (RESERVED_SAFETY_KEYS.has(k)) errs.push(`custom.${grp} 禁止覆盖受管安全字段: ${k}`);
      }
    }
  }
  const rt = plan.runtime || DEFAULT_RUNTIME;
  if (rt.numWorkers != null && (!Number.isInteger(rt.numWorkers) || rt.numWorkers < 0 || rt.numWorkers > 64)) errs.push("runtime.numWorkers 需为 0～64 的整数");
  for (const k of ["run", "deviceId", "calibration"]) {
    if (!ID_RE.test(String(plan[k] || ""))) {
      errs.push(`${k} 需为 1～64 个字母、数字、短横线或下划线`);
    }
  }
  for (const [val, label, lo, hi] of [
    [plan.fps, "控制频率 fps", 1, 240],
    [plan.episodes, "采集回合数", 1, 100000],
    [plan.collection.episodeTimeS, "单回合时长", 1, 86400],
    [plan.collection.resetTimeS, "复位时长", 0, 3600],
    [plan.training.steps, "全局训练步数", 1, 1e8],
    [plan.training.saveFreq, "Checkpoint 保存间隔", 0, 1e8],
    [plan.training.logFreq, "日志间隔", 1, 1e6],
    [plan.training.evalFreq, "验证间隔", 0, 1e8],
    [plan.training.seed, "随机种子", 0, 2147483647],
    [plan.training.duration, "部署时长上限", 1, 3600],
  ]) {
    if (!Number.isInteger(val) || val < lo || val > hi) {
      errs.push(`${label} 需为 ${lo}～${hi} 的整数`);
    }
  }
  const ports = [...plan.ports, ...plan.leaders].map((x) => String(x || "").trim().toLowerCase());
  if (
    plan.ports.length !== hw.portKeys.length ||
    plan.leaders.length !== hw.portKeys.length ||
    ports.some((x) => !x) ||
    new Set(ports).size !== ports.length
  ) {
    errs.push("主从臂端口数量与模板不符、为空或存在重复");
  }
  if (
    !plan.cameras.length ||
    plan.cameras.some(
      (c) =>
        !ID_RE.test(c.key) ||
        !String(c.index ?? "").trim() || (typeof c.index!=="string" && !Number.isInteger(c.index)) ||
        String(c.index)!==String(c.index).trim() || /^-\d+$/.test(String(c.index)) ||
        (plan.platform==="windows" && c.type==="opencv" && String(c.index).startsWith("/dev/")) ||
        !["opencv","intelrealsense","custom"].includes(c.type) ||
        (c.useDepth && (c.type !== "intelrealsense" || plan.hardware==="lekiwi")) ||
        (c.fourcc && (c.type !== "opencv" || !/^[A-Za-z0-9]{4}$/.test(c.fourcc))) ||
        (c.extraParams?.use_rgb===false && !c.useDepth) ||
        Object.keys(c.extraParams||{}).some(k=>!FIELD_RE.test(k)||["type","index_or_path","serial_number_or_name","width","height","fps","use_depth","fourcc"].includes(k)) ||
        ![c.width, c.height].every((n) => Number.isInteger(n) && n >= 1 && n <= 16384) ||
        (c.fps != null && (!Number.isInteger(c.fps) || c.fps < 1 || c.fps > 240))
    )
  ) {
    errs.push("相机角色、设备地址、分辨率或帧率配置有误");
  }
  const camKeys = new Set(plan.cameras.map((c) => c.key));
  const camDevs = new Set(plan.cameras.map((c) => {
    const s = String(c.index).trim();
    return c.type + ":" + (c.type!=="intelrealsense" && /^\d+$/.test(s) ? String(Number(s)) : s);
  }));
  const views=cameraStreams(plan).map(c=>"observation.images."+c.key);
  if(new Set(views).size!==views.length) errs.push("相机输出键与深度字段重名");
  if (camKeys.size !== plan.cameras.length || camDevs.size !== plan.cameras.length) {
    errs.push("相机角色或设备地址存在重复");
  }
  if (!String(plan.task || "").trim() || !String(plan.root || "").trim() || !REPO_RE.test(plan.dataset || "") || /\/(?:eval_|\.)/.test(plan.dataset || "")) {
    errs.push("任务指令、数据集 ID（owner/name）或根目录配置不完整");
  }
  if (plan.hardware === "custom") {
    const c = plan.custom;
    if (
      !ID_RE.test(c.robot || "") ||
      (c.teacher && !ID_RE.test(c.teacher)) ||
      ["unit", "tool", "space"].some((k) => !String(c[k] || "").trim()) ||
      ["state", "action"].some((k) => !Array.isArray(c[k]) || !c[k].length || new Set(c[k]).size !== c[k].length)
    ) {
      errs.push("自定义设备需填写插件名、动作空间/单位/末端及无重复有序字段");
    }
  }
  if (!plan.variants.length) {
    errs.push("请至少配置一个模型变体");
  }
  const seenVid = new Set();
  for (const v of plan.variants) {
    if (!ID_RE.test(v.variantId || "") || !ID_RE.test(v.policyId || "")) {
      errs.push(`变体或策略标识非法: ${v.variantId}`);
      continue;
    }
    if (seenVid.has(v.variantId)) errs.push(`变体标识重复: ${v.variantId}`);
    seenVid.add(v.variantId);
    if (!Number.isInteger(v.batch) || v.batch < 1 || v.batch > 65536) {
      errs.push(`${v.variantId} 批大小需为 1～65536`);
    }
    const sp = policySpec(v.policyId, plan);
    for (const [key,lo,hi,whole] of [["steps",1,1e8,true],["saveFreq",0,1e8,true],["lr",1e-9,10],["weightDecay",0,10],["gradClipNorm",0,1e4],["chunkSize",1,4096,true],["nActionSteps",1,4096,true]]) {
      const x=v[key];
      if(x!=null && (!Number.isFinite(x) || (whole && !Number.isInteger(x)) || x<lo || x>hi)) errs.push(`${v.variantId}.${key} 需在 ${lo}～${hi} 范围内`);
    }
    if(!["","adamw","adam","sgd","xvla-adamw"].includes(v.optimizerType||"")) errs.push("优化器未注册");
    if(!["","constant_with_warmup","cosine_annealing_with_warmup","cosine_decay_with_warmup","diffuser"].includes(v.schedulerType||"")) errs.push("学习率调度器未支持，请留空或选择已验证选项");
    if(v.policyId==="groot" && /n1\.5/i.test(v.base||"")) errs.push("GR00T N1.5 需另行迁移，请使用 N1.7");
    if(v.policyId==="xvla" && ("num_inference_steps" in (v.lossConfig||{}) || "domain_id" in (v.lossConfig||{}))) errs.push("X-VLA 请改用 num_denoising_steps 和 domain_feature_key");
    const maps={...(plan.dataPipeline?.renameMap||{}),...(v.renameMap||{})};
    if(Object.entries(maps).some(([k,d])=>!FIELD_RE.test(k)||typeof d!=="string"||!FIELD_RE.test(d))) errs.push("视角映射的字段名格式无效");
    const allKeys = new Set([...views,...Object.keys(maps)]);
    if(new Set([...allKeys].map(k=>maps[k]||k)).size!==allKeys.size) errs.push("映射会使视角重名或丢失");
    if(Object.keys(maps).length && (!v.base || (v.policyId==="groot"&&v.base.startsWith("nvidia/GR00T-"))) && !plan.training.resume) errs.push(`${v.variantId} 的视角映射需要预训练的 LeRobot 检查点，请按变体设置映射`);
    if (sp?.base && !String(v.base || "").trim()) {
      errs.push(`${v.variantId} 需要填写基础预训练权重`);
    }
    const effChunk = v.chunkSize ?? sp?.defaultChunkSize ?? null;
    const effAct = v.nActionSteps ?? sp?.defaultActionSteps ?? null;
    if (v.policyId==="diffusion") {
      const observations=v.lossConfig?.n_obs_steps??v.params?.n_obs_steps??2;
      if(!Number.isInteger(observations)||observations<1||effAct+observations-1>effChunk) errs.push("Diffusion 的执行步数加观察历史减一不可超过 horizon");
      const down=v.params?.down_dims??[512,1024,2048];
      if(!Array.isArray(down)||!down.length||down.length>12||down.some(x=>!Number.isInteger(x)||x<=0)||effChunk%(2**down.length)!==0) errs.push("Diffusion 动作窗口不符合下采样倍数");
    }
    if(v.policyId==="vqbet" && v.nActionSteps!=null && v.nActionSteps!==effChunk) errs.push("VQBeT 没有独立的执行步数字段");
    if (effChunk != null && effAct != null && effAct > effChunk) {
      errs.push(`${v.variantId} 的执行步数 (${effAct}) 不能大于分块长度 (${effChunk})`);
    }
    // Check optimizations
    const activeIds = new Set();
    const managed=new Set(RESERVED_POLICY_KEYS);
    if (sp?.chunkSizeKey && v.chunkSize!=null) managed.add(sp.chunkSizeKey);
    if (sp?.actionStepsKey && v.nActionSteps!=null) managed.add(sp.actionStepsKey);
    for (const o of v.optimizations || []) {
      const os = optSpec(o.id, plan);
      if (!os) {
        errs.push(`${v.variantId} 引用了未注册的优化插件 ${o.id}`);
        continue;
      }
      if (activeIds.has(o.id)) errs.push(`${v.variantId} 重复启用了 ${o.id}`);
      activeIds.add(o.id);
      const app = os.applicablePolicies || ["*"];
      if (!app.includes("*") && !app.includes(v.policyId)) {
        errs.push(`${v.variantId} 的优化插件 ${os.title} 不适用于 ${v.policyId}`);
      }
      for (const cf of os.conflictsWith || []) {
        if ((v.optimizations || []).some((x) => x.id === cf)) {
          errs.push(`${v.variantId} 中 ${os.title} 与 ${optTitle(cf, plan)} 互斥`);
        }
      }
      if (os.constraints?.forceActionStepsOne && v.nActionSteps != null && v.nActionSteps !== 1) {
        errs.push(`${v.variantId} 启用 ${os.title} 时，执行步数 nActionSteps 必须为 1`);
      }
      if (o.id==="rtc_trained") {
        const d=o.params?.rtc_training_max_delay??10, h=o.params?.execution_horizon??10, q=o.params?.queue_threshold??25;
        if(d>q || h<d || h>effChunk-d) errs.push(`${v.variantId} 的 T-RTC 需要 D ≤ H ≤ C − D 且 D ≤ 队列阈值 (${q})`);
      }
      if (o.id==="pi05_mem_memory") {
        const vm = o.params?.use_visual_memory ?? false;
        const pm = o.params?.use_proprioceptive_memory ?? true;
        if (!vm && !pm) errs.push(`${v.variantId} 启用 MEM 记忆时，视觉与本体状态记忆至少开启一项`);
      }
      for (const pdef of os.params || []) {
        const val = o.params?.[pdef.key] ?? pdef.default;
        if (pdef.cliFlag?.startsWith("--policy.")) managed.add(pdef.cliFlag.slice(9));
        if (["int","float"].includes(pdef.type) && (!Number.isFinite(val)||(pdef.type==="int"&&!Number.isInteger(val))||(pdef.min!=null&&val<pdef.min)||(pdef.max!=null&&val>pdef.max))) errs.push(`${o.id}.${pdef.key} 数值越界`);
        if (pdef.type==="select" && !pdef.options?.includes(val)) errs.push(`${o.id}.${pdef.key} 选项无效`);
        if (pdef.type==="list_str" && (!Array.isArray(val) || val.some((x)=>typeof x!=="string" || !x.trim()))) errs.push(`${o.id}.${pdef.key} 需为非空字符串数组`);
        if (pdef.format==="endpoint" && !(Number(String(val).split(":").at(-1))>=1 && Number(String(val).split(":").at(-1))<=65535)) errs.push("服务端端口须在 1～65535 之间");
        if (pdef.format === "endpoint" && !ENDPOINT_RE.test(String(val || ""))) {
          errs.push(`${v.variantId} 的远程地址格式无效: ${val}`);
        }
        if (effChunk != null && (os.constraints?.lteChunkSize || []).includes(pdef.key) && Number(val) > effChunk) {
          errs.push(`${v.variantId}.${pdef.key} (${val}) 不能大于分块长度 (${effChunk})`);
        }
        if (effChunk != null && (os.constraints?.ltChunkSize || []).includes(pdef.key) && Number(val) >= effChunk) {
          errs.push(`${v.variantId}.${pdef.key} (${val}) 必须严格小于分块长度 (${effChunk})`);
        }
      }
    }
    for (const [k,x] of Object.entries(v.lossConfig||{})) {
      if(!FIELD_RE.test(k)||managed.has(k.split(".")[0])||Object.hasOwn(v.params||{},k)) errs.push(`${v.variantId} 损失参数与受管参数重复 ${k}`);
      const field=sp?.paramsSchema?.find(a=>a.key===k);
      if (field && ["int","float"].includes(field.type) && (!Number.isFinite(x)||(field.type==="int"&&!Number.isInteger(x))||(field.min!=null&&x<field.min)||(field.max!=null&&x>field.max))) errs.push(`${v.variantId}.${k} 超出允许值`);
    }
    for (const k of Object.keys(v.params || {})) {
      if (!FIELD_RE.test(k) || managed.has(k.split(".")[0])) {
        errs.push(`${v.variantId} 额外参数不可覆盖受管字段 ${k}`);
      }
    }
    for (const k of Object.keys(v.rolloutParams || {})) {
      if (!FIELD_RE.test(k) || RESERVED_ROLLOUT_KEYS.has(k.split(".")[0])) {
        errs.push(`${v.variantId} 推理参数不可覆盖受管字段 ${k}`);
      }
    }
  }
  return errs;
}

/* ---------- Metadata & Statistical Distribution Audit ---------- */

function auditMetadata(plan = STATE.plan) {
  if (!STATE.meta) return null;
  const hw = currentRobot(plan);
  const info = STATE.meta.info || {};
  const stats = STATE.meta.stats || {};
  const f = info.features || {};
  const common = [];
  const hardware = [];
  const notes = [];
  const perVariant = {};
  const statsSummary = {};

  if (info.codebase_version !== "v3.0") common.push("目标读取器为 LeRobot v3.0，请先导出匹配版本副本");
  if (!Number.isInteger(info.total_episodes) || info.total_episodes < 1 || !Number.isFinite(info.fps) || info.fps <= 0) {
    common.push("回合数或频率无效");
  }
  if (info.fps !== plan.fps) hardware.push(`采集频率 (${info.fps}Hz) 与部署配置 (${plan.fps}Hz) 不一致`);
  const aliases = new Set([hw.robot, ...(hw.robotAliases || []), ...(["so100", "so101"].includes(hw.key) ? ["so_follower"] : [])]);
  if (!aliases.has(info.robot_type)) hardware.push(`robot_type (${info.robot_type}) 与所选本体 (${hw.robot}) 不符`);

  const dims = {};
  for (const [k, expectedNames] of [["observation.state", hw.state], ["action", hw.action]]) {
    const feat = f[k] || {};
    if (!Array.isArray(feat.shape) || feat.shape.length !== 1 || !Number.isInteger(feat.shape[0]) || feat.shape[0] < 1) {
      common.push(`${k} 缺失或非一维向量`);
      continue;
    }
    dims[k] = feat.shape[0];
    let n = feat.names;
    if (n && !Array.isArray(n) && typeof n === "object" && Object.keys(n).length === 1) {
      n = Object.values(n)[0];
    }
    if (expectedNames?.length !== dims[k] || JSON.stringify(n) !== JSON.stringify(expectedNames)) {
      hardware.push(`${k} 的维度或字段顺序不符`);
    }
    const series = stats[k] || {};
    const zeroDims = [];
    const stds = series.std;
    if (Array.isArray(stds) && stds.length === dims[k]) {
      stds.forEach((val, idx) => {
        if (val === 0) zeroDims.push(expectedNames?.[idx] || `dim_${idx}`);
      });
    }
    statsSummary[k] = { dim: dims[k], zeroDims, series };
    if (zeroDims.length) notes.push(`${k} 存在零方差静止维度: ${zeroDims.join(", ")}`);
  }

  const rawViews = Object.keys(f).filter((k) => k.startsWith("observation.images.")).map((k) => k.slice(19)).sort();
  if (!rawViews.length) common.push("没有 observation.images.* 图像特征");
  if (JSON.stringify(rawViews) !== JSON.stringify(cameraStreams(plan).map((c) => c.key).sort())) {
    hardware.push("相机角色与配置不匹配");
  }
  for (const c of cameraStreams(plan)) {
    const got = f["observation.images." + c.key];
    if (got && ![[c.height, c.width, c.channels], [c.channels, c.height, c.width]].some((s) => JSON.stringify(s) === JSON.stringify(got.shape))) {
      hardware.push(`${c.key} 图像分辨率或通道不匹配`);
    }
  }
  if (!Object.keys(stats).length) notes.push("未提供 stats.json，无法检查归一化统计量");

  for (const v of plan.variants) {
    const sp = policySpec(v.policyId, plan);
    const issues = [];
    if (!sp) {
      notes.push(`${v.variantId} (${v.policyId}) 为自定义策略，请单独核对输入与统计量`);
    } else {
      if (sp.language && !("task_index" in f) && !("task" in f)) issues.push("缺少语言任务字段 task_index/task");
      if (sp.maxDim && Object.values(dims).some((n) => n > sp.maxDim)) issues.push(`超出默认 ${sp.maxDim} 维上限`);
      if (v.policyId==="diffusion" && new Set(Object.entries(f).filter(([k])=>k.startsWith("observation.images.")).map(([,d])=>JSON.stringify(d.shape))).size>1) issues.push("Diffusion 需要各相机尺寸及通道数相同");
      const [lo, hi] = sp.stats || [];
      for (const [k, n] of Object.entries(dims)) {
        const limit=k==="action"?sp.maxActionDim:sp.maxStateDim;
        if(limit && n>limit) issues.push(`${k} 超出 ${limit} 维限制`);
        if(!lo || !hi)continue;
        const s = stats[k] || {};
        if (![lo, hi].every((j) => Array.isArray(s[j]) && s[j].length === n && s[j].every(Number.isFinite))) {
          issues.push(`${k} 缺少有效 ${lo}/${hi}`);
        } else if (lo === "mean" ? s[hi].some((x) => x < 0) : s[lo].some((x, idx) => x > s[hi][idx])) {
          issues.push(`${k} 的 ${lo}/${hi} 范围异常`);
        }
      }
      if ((sp.expectedCameras || []).length) {
        const mergedMap = { ...(plan.dataPipeline?.renameMap || {}), ...(v.renameMap || {}) };
        const mappedViews = new Set(
          rawViews.map((vn) => (mergedMap["observation.images." + vn] || ("observation.images." + vn)).replace(/^observation\.images\./, ""))
        );
        const missing = sp.expectedCameras.filter((ec) => !mappedViews.has(ec));
        if (missing.length) notes.push(`${v.variantId} 建议通过 rename_map 映射期望视角: ${missing.join(", ")}`);
      }
    }
    perVariant[v.variantId] = issues;
  }

  return { common, hardware, notes, perVariant, rawViews, dims, statsSummary };
}

/* ---------- Ubuntu Script Generator (Exact Mirror of Python) ---------- */

const UPSTREAM_ONLY_OPTS = new Set(["rtc_guided", "rtc_trained", "peft_lora", "remote_server", "rollout_dagger"]);
const UPSTREAM_ONLY_POLICIES = new Set(["groot", "xvla"]);

function planNeedsUpstreamLerobot(plan = STATE.plan) {
  const reasons = plan.hardware==="lekiwi" ? ["LeKiwi 入口注册"] : [];
  for (const v of plan.variants || []) {
    if (UPSTREAM_ONLY_POLICIES.has(v.policyId)) reasons.push(`策略 ${v.policyId}`);
    for (const o of v.optimizations || []) {
      if (UPSTREAM_ONLY_OPTS.has(o.id)) reasons.push(`优化 ${o.id}`);
    }
  }
  return [...new Set(reasons)];
}

function buildUbuntuFiles(plan = STATE.plan) {
  const cat = effectiveCatalog(plan);
  const hw = currentRobot(plan);
  const ub = plan.ubuntu;
  const ubp = cat.ubuntuPresets || {};
  const pkgs = ubp.distros?.[ub.distro]?.packages || ["git", "ffmpeg", "v4l-utils", "can-utils"];
  const extras = requiredExtras(plan);
  const pinned = cat.ref || "d490e472a5d1a207cfe0255caaaf74b6d66e4656";
  const upstreamReasons = planNeedsUpstreamLerobot(plan);
  const srcMode = ub.lerobotSource || "auto";
  const useUpstream = srcMode === "huggingface_main" || (srcMode === "auto" && upstreamReasons.length > 0);
  const ref = useUpstream ? cat.upstreamRef : pinned;
  requireOk(/^[a-f0-9]{40}$/.test(ref),"安装版本缺少完整提交号");
  requireOk(extras.every(x=>ID_RE.test(x))&&pkgs.every(k=>/^[a-zA-Z0-9][a-zA-Z0-9.+-]*$/.test(k)),"安装依赖名非法");
  requireOk(!/[\r\n]/.test(hw.title||"") && ID_RE.test(plan.run||"") && ID_RE.test(plan.deviceId||"") && ID_RE.test(hw.key||""),"硬件或实验名称无效");
  requireOk([ub.canBitrate,ub.canDbitrate].every(x=>Number.isInteger(x)&&x>0&&x<=12000000),"CAN 速率无效");
  requireOk(plan.cameras.every(c=>ID_RE.test(c.key)),"相机字段无效");
  const repoUrl = useUpstream ? "https://github.com/huggingface/lerobot.git" : "https://github.com/Seeed-Projects/lerobot.git";
  const repoNote = useUpstream
    ? `# 选用上游 huggingface/lerobot（当前方案包含: ${upstreamReasons.join(", ") || "手动指定上游主线"}）`
    : `# 选用 Seeed 0.7.1 课程锁定提交 ${ref}${upstreamReasons.length ? `（警告：方案含 ${upstreamReasons.join(", ")}，旧提交可能不支持，建议改用上游主线）` : ""}`;

  const setup = [
    "#!/usr/bin/env bash",
    `# RobotFlow v2.2 · Ubuntu ${ub.distro} 环境准备脚本 · 实验: ${plan.run} · 硬件: ${hw.title}`,
    repoNote,
    "# 使用前请阅读每一步命令；按实际 GPU/CUDA 版本安装匹配的 PyTorch。",
    "set -euo pipefail",
    "",
    "echo '[1/4] 安装系统基础依赖（FFmpeg / V4L2 / CAN / USB 编译工具）'",
    "sudo apt-get update",
    "sudo apt-get install -y " + pkgs.join(" "),
    "",
    "echo '[2/4] 将当前用户加入 dialout 与 video 组（完成后需重新登录生效）'",
    'sudo usermod -aG dialout,video "$USER"',
    "",
    `echo '[3/4] 准备独立 Python 3.12 环境并安装 ${useUpstream ? "huggingface/lerobot 上游版本" : "Seeed LeRobot 0.7.1"} '`,
    "# 如使用 conda: conda create -y -n robotflow python=3.12 && conda activate robotflow",
    "python3 -c 'import sys; assert sys.version_info >= (3,12), \"请先激活 Python 3.12+ 环境\"'",
    `ref=${ref}`,
    'src="lerobot-${ref:0:12}"',
    'if [ ! -e "$src" ]; then',
    `  git clone --no-checkout ${repoUrl} "$src"`,
    '  git -C "$src" checkout --detach "$ref"',
    "fi",
    'test "$(git -C "$src" rev-parse HEAD)" = "$ref" || { echo "已有目录版本不符，已停止"; exit 2; }',
    'test -z "$(git -C "$src" status --porcelain --untracked-files=no)" || { echo "上游源码有本地改动，请先核对"; exit 2; }',
    'python3 -m venv ".rf-venv-${ref:0:12}"',
    'source ".rf-venv-${ref:0:12}/bin/activate"',
    `python -m pip install -e "./$src[${extras.join(",")}]"`,
    'echo "下次请执行 source .rf-venv-${ref:0:12}/bin/activate"',
    "",
    "echo '[4/4] 检查硬件持久路径与 GPU 状态'",
    "ls -l /dev/serial/by-id/ 2>/dev/null || echo '未检测到串口设备'",
    "ls -l /dev/v4l/by-id/ 2>/dev/null || echo '未检测到 V4L2 by-id 相机'",
    "ls -l /dev/v4l/by-path/ 2>/dev/null || echo '未检测到 V4L2 by-path 相机'",
    "nvidia-smi || echo '未检测到 NVIDIA GPU，纯 CPU/离线规划可忽略'",
    "echo '准备完成。请重新登录后再执行设备标定与采集。'",
    "",
  ].join("\n");

  const udevTpl = ubp.udev || {};
  const fill = (tpl, serial, alias = "") => String(tpl || "").replaceAll("{serial_value}", serial).replaceAll("{alias}", alias);
  const udevLines = [
    `# RobotFlow udev 持久命名规则模板 · 实验 ${plan.run} · 硬件 ${hw.key}`,
    "# 查询序列号: udevadm info -a -n /dev/ttyACM0 | grep -m1 ATTRS{serial}",
    "# 安装: sudo cp 99-robotflow.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules && sudo udevadm trigger",
    "",
  ];
  if (hw.bus === "serial") {
    (hw.portKeys || []).forEach((_, idx) => {
      udevLines.push(fill(udevTpl.serial, `FOLLOWER_${idx}`, `${plan.deviceId}_follower_${idx}`));
      udevLines.push(fill(udevTpl.serial, `LEADER_${idx}`, `${plan.deviceId}_leader_${idx}`));
      if (ub.usbLowLatency) {
        udevLines.push(fill(udevTpl.latency, `FOLLOWER_${idx}`));
        udevLines.push(fill(udevTpl.latency, `LEADER_${idx}`));
      }
    });
  }
  for (const cam of plan.cameras) {
    udevLines.push(fill(udevTpl.camera, `CAM_${cam.key.toUpperCase()}`, `cam_${cam.key}`));
    if (udevTpl.cameraByPath) {
      udevLines.push(fill(udevTpl.cameraByPath, `CAM_${cam.key.toUpperCase()}`, `cam_${cam.key}`));
    }
  }
  udevLines.push("");

  const targets = hw.bus==="can" ? [...plan.ports, ...plan.leaders] : [];
  requireOk(targets.every(x=>/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}$/.test(String(x||""))),"CAN 接口名称非法");
  const useFd = Boolean(ub.canFd) && hw.canPreset !== "classic";
  const canLines = [
    "#!/usr/bin/env bash",
    `# RobotFlow SocketCAN 启动脚本 · 硬件: ${hw.title}`,
    "# 仅在机械臂已停机、急停就绪且确认终端电阻与固件速率后执行。",
    "set -euo pipefail",
    "",
  ];
  if(!targets.length) canLines.push("echo '本体未配置 CAN 接口，未对任何接口作修改。'");
  else {
    for(const iface of targets)canLines.push(`test "$(cat /sys/class/net/${iface}/type)" = 280 || { echo "请核对 CAN 接口 ${iface}"; exit 2; }`);
    canLines.push('test "${1:-}" = "--apply" || { echo "仅检查。确认停机后执行 bash can_setup.sh --apply"; exit 0; }');
  }
  for (const iface of targets) {
    canLines.push(`sudo ip link set ${iface} down`);
    canLines.push(
      useFd
        ? `sudo ip link set ${iface} up type can bitrate ${ub.canBitrate} dbitrate ${ub.canDbitrate} fd on`
        : `sudo ip link set ${iface} up type can bitrate ${ub.canBitrate}`
    );
    canLines.push(`ip -details link show dev ${iface}`);
  }
  canLines.push("");

  return {
    "ubuntu_setup.sh": setup,
    "99-robotflow.rules": udevLines.join("\n"),
    "can_setup.sh": canLines.join("\n"),
    "ubuntu_preflight.sh": decodeBase64Utf8($("preflight").textContent),
  };
}

/* ---------- Preset Comparison Bundles & Demo Comparison Dataset ---------- */

function applyPresetBundle(kind) {
  const p = STATE.plan;
  if (kind === "pi05_full_opt_suite") {
    p.variants = [
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_vanilla",
        label: "π0.5 原生全参基线",
        batch: 4,
        optimizations: [
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
        ],
      }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_opt_v2_trtc",
        label: "π0.5 主力优化 (冻结视觉 + 纯光度 + T-RTC + 快采样)",
        batch: 8,
        optimizations: [
          { id: "pi05_freeze_vision", params: {} },
          { id: "photometric_aug", params: { max_num_transforms: 3 } },
          { id: "rtc_trained", params: { rtc_training_max_delay: 10, execution_horizon: 10, prefix_attention_schedule: "EXP", queue_threshold: 25 } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
          { id: "pi05_rollout_fast", params: { num_inference_steps: 5, interpolation_multiplier: 2 } },
        ],
      }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_expert_trtc",
        label: "π0.5 轻量快训 (仅训 Action Expert + T-RTC)",
        batch: 8,
        optimizations: [
          { id: "pi05_expert_only", params: {} },
          { id: "photometric_aug", params: { max_num_transforms: 3 } },
          { id: "rtc_trained", params: { rtc_training_max_delay: 10, execution_horizon: 10, prefix_attention_schedule: "EXP", queue_threshold: 25 } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
          { id: "pi05_rollout_fast", params: { num_inference_steps: 5, interpolation_multiplier: 2 } },
        ],
      }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_lora_ema",
        label: "π0.5 低显存稳态 (PEFT LoRA + EMA + Guided RTC)",
        batch: 8,
        optimizations: [
          { id: "peft_lora", params: { r: 16, lora_alpha: 32 } },
          { id: "photometric_aug", params: { max_num_transforms: 3 } },
          { id: "ema_weights", params: { type: "constant", decay: 0.999, update_after_step: 100 } },
          { id: "rtc_guided", params: { execution_horizon: 10, max_guidance_weight: 10, prefix_attention_schedule: "EXP", queue_threshold: 25 } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
          { id: "pi05_rollout_fast", params: { num_inference_steps: 5, interpolation_multiplier: 2 } },
        ],
      }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_rel_mem",
        label: "π0.5 跨本体长程进阶 (冻结视觉 + 相对动作 + MEM 记忆)",
        batch: 4,
        optimizations: [
          { id: "pi05_freeze_vision", params: {} },
          { id: "pi05_relative_actions", params: { relative_exclude_joints: ["gripper"] } },
          { id: "pi05_mem_memory", params: { use_visual_memory: false, use_proprioceptive_memory: true, memory_frames: 6, memory_stride: 30 } },
          { id: "photometric_aug", params: { max_num_transforms: 3 } },
          { id: "grad_accum", params: { steps: 2 } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
          { id: "pi05_rollout_fast", params: { num_inference_steps: 5, interpolation_multiplier: 2 } },
        ],
      }),
    ];
  } else if (kind === "pi05_rtc_ablation") {
    p.variants = [
      makeVariantFromPolicy("pi05", { variantId: "pi05_vanilla", label: "π0.5 原生基线" }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_rtc_guided",
        label: "π0.5 + RTC (推理引导)",
        optimizations: [
          { id: "rtc_guided", params: { execution_horizon: 10, max_guidance_weight: 10, prefix_attention_schedule: "EXP" } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
        ],
      }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_rtc_trained",
        label: "π0.5 + T-RTC (训练推理联合)",
        optimizations: [
          { id: "rtc_trained", params: { rtc_training_max_delay: 10, execution_horizon: 10, prefix_attention_schedule: "EXP" } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
        ],
      }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_lora",
        label: "π0.5 + PEFT LoRA (r=16)",
        optimizations: [
          { id: "peft_lora", params: { r: 16, lora_alpha: 32 } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
        ],
      }),
    ];
  } else if (kind === "act_te_ablation") {
    p.variants = [
      makeVariantFromPolicy("act", { variantId: "act_base", label: "ACT 原生基线", lossConfig: { kl_weight: 10 } }),
      makeVariantFromPolicy("act", {
        variantId: "act_te_001",
        label: "ACT + 时序集成 (β=0.01)",
        nActionSteps: 1,
        lossConfig: { kl_weight: 10 },
        optimizations: [{ id: "temporal_ensembling", params: { temporal_ensemble_coeff: 0.01 } }],
      }),
      makeVariantFromPolicy("act", {
        variantId: "act_aug",
        label: "ACT + 在线图像增强",
        lossConfig: { kl_weight: 10 },
        optimizations: [{ id: "image_aug", params: { max_num_transforms: 3 } }],
      }),
    ];
  } else if (kind === "multi_family_bench") {
    p.variants = [
      makeVariantFromPolicy("act", { variantId: "act_base", label: "ACT 原生基线", lossConfig: { kl_weight: 10 } }),
      makeVariantFromPolicy("diffusion", {
        variantId: "diff_ddim16",
        label: "Diffusion + DDIM(16步)",
        optimizations: [{ id: "ddim_fast", params: { num_inference_steps: 16 } }],
      }),
      makeVariantFromPolicy("smolvla", { variantId: "smolvla_base", label: "SmolVLA 原生" }),
      makeVariantFromPolicy("pi05", { variantId: "pi05_vanilla", label: "π0.5 原生" }),
      makeVariantFromPolicy("pi05", {
        variantId: "pi05_rtc_trained",
        label: "π0.5 + T-RTC",
        optimizations: [
          { id: "rtc_trained", params: { rtc_training_max_delay: 10, execution_horizon: 10, prefix_attention_schedule: "EXP" } },
          { id: "train_perf_pack", params: { dtype: "bfloat16", gradient_checkpointing: true, compile_model: false } },
        ],
      }),
    ];
  }
}

function loadDemoComparisonData() {
  const p = STATE.plan;
  const common = {
    run: p.run,
    hardware: p.hardware,
    deviceId: p.deviceId,
    dataset: p.dataset,
    task: p.task,
    calibration: p.calibration,
    fps: p.fps,
    cameras: p.cameras.map((c) => c.key).join("|"),
    protocol: "pick_20_unseen",
    isDemo: true,
  };
  const demoResults = [
    // ACT across 5k / 10k / 20k
    { ...common, variantId: "act_base", variantLabel: "ACT 原生基线", policyId: "act", optTags: [], checkpointStep: 5000, trials: 20, success: 9, selectAccuracy: null, graspRate: 60, interventions: 8, time: 18.4, delayP50: 14, delayP95: 19, smoothnessScore: 3.1, failureTags: ["定位偏移", "抓取滑脱"], notes: "[演示样例] 5k 步早期欠拟合" },
    { ...common, variantId: "act_base", variantLabel: "ACT 原生基线", policyId: "act", optTags: [], checkpointStep: 10000, trials: 20, success: 13, selectAccuracy: null, graspRate: 75, interventions: 5, time: 15.2, delayP50: 14, delayP95: 19, smoothnessScore: 3.4, failureTags: ["定位偏移"], notes: "[演示样例] 10k 步显著改善" },
    { ...common, variantId: "act_base", variantLabel: "ACT 原生基线", policyId: "act", optTags: [], checkpointStep: 20000, trials: 20, success: 14, selectAccuracy: null, graspRate: 80, interventions: 4, time: 14.5, delayP50: 14, delayP95: 19, smoothnessScore: 3.5, failureTags: ["抓取滑脱"], notes: "[演示样例] 20k 步单任务收敛" },
    // π0.5 Vanilla across 5k / 10k / 20k
    { ...common, variantId: "pi05_vanilla", variantLabel: "π0.5 原生", policyId: "pi05", optTags: [], checkpointStep: 5000, trials: 20, success: 10, selectAccuracy: 75, graspRate: 65, interventions: 7, time: 21.6, delayP50: 142, delayP95: 186, smoothnessScore: 2.6, failureTags: ["轨迹抖动/停顿", "抓取滑脱"], notes: "[演示样例] 同步等待分块出现明显停顿" },
    { ...common, variantId: "pi05_vanilla", variantLabel: "π0.5 原生", policyId: "pi05", optTags: [], checkpointStep: 10000, trials: 20, success: 14, selectAccuracy: 85, graspRate: 78, interventions: 4, time: 19.2, delayP50: 140, delayP95: 182, smoothnessScore: 2.9, failureTags: ["轨迹抖动/停顿"], notes: "[演示样例] 语言跟随较好，分块边界仍有顿挫" },
    { ...common, variantId: "pi05_vanilla", variantLabel: "π0.5 原生", policyId: "pi05", optTags: [], checkpointStep: 20000, trials: 20, success: 15, selectAccuracy: 90, graspRate: 82, interventions: 4, time: 18.8, delayP50: 141, delayP95: 184, smoothnessScore: 3.0, failureTags: ["轨迹抖动/停顿", "夹爪时机异常"], notes: "[演示样例] 20k 原生基线" },
    // π0.5 + RTC Guided at 10k / 20k
    { ...common, variantId: "pi05_rtc_guided", variantLabel: "π0.5 + RTC(Guided)", policyId: "pi05", optTags: ["rtc_guided"], checkpointStep: 10000, trials: 20, success: 16, selectAccuracy: 85, graspRate: 84, interventions: 3, time: 15.8, delayP50: 96, delayP95: 128, smoothnessScore: 4.2, failureTags: ["抓取滑脱"], notes: "[演示样例] 推理引导消除块间停顿" },
    { ...common, variantId: "pi05_rtc_guided", variantLabel: "π0.5 + RTC(Guided)", policyId: "pi05", optTags: ["rtc_guided"], checkpointStep: 20000, trials: 20, success: 17, selectAccuracy: 90, graspRate: 88, interventions: 2, time: 14.9, delayP50: 95, delayP95: 126, smoothnessScore: 4.3, failureTags: ["定位偏移"], notes: "[演示样例] 较原生显著更平滑" },
    // π0.5 + T-RTC Trained across 5k / 10k / 20k
    { ...common, variantId: "pi05_rtc_trained", variantLabel: "π0.5 + T-RTC", policyId: "pi05", optTags: ["rtc_trained", "train_perf_pack"], checkpointStep: 5000, trials: 20, success: 12, selectAccuracy: 80, graspRate: 70, interventions: 5, time: 16.5, delayP50: 72, delayP95: 94, smoothnessScore: 4.4, failureTags: ["语言指令误判"], notes: "[演示样例] 5k 步即无明显停顿" },
    { ...common, variantId: "pi05_rtc_trained", variantLabel: "π0.5 + T-RTC", policyId: "pi05", optTags: ["rtc_trained", "train_perf_pack"], checkpointStep: 10000, trials: 20, success: 17, selectAccuracy: 90, graspRate: 88, interventions: 2, time: 13.7, delayP50: 71, delayP95: 92, smoothnessScore: 4.7, failureTags: ["夹爪时机异常"], notes: "[演示样例] 延迟更低、连续性最佳" },
    { ...common, variantId: "pi05_rtc_trained", variantLabel: "π0.5 + T-RTC", policyId: "pi05", optTags: ["rtc_trained", "train_perf_pack"], checkpointStep: 20000, trials: 20, success: 18, selectAccuracy: 95, graspRate: 92, interventions: 1, time: 13.1, delayP50: 70, delayP95: 91, smoothnessScore: 4.8, failureTags: ["抓取滑脱"], notes: "[演示样例] 20k 综合最优" },
  ];

  const demoLogs = [
    {
      variantId: "pi05_vanilla",
      label: "π0.5 原生 [演示]",
      isDemo: true,
      points: [
        { step: 1000, loss: 0.48, lr: 2.5e-5 }, { step: 3000, loss: 0.29, lr: 2.4e-5 },
        { step: 5000, loss: 0.19, lr: 2.2e-5 }, { step: 10000, loss: 0.11, lr: 1.6e-5 },
        { step: 15000, loss: 0.082, lr: 0.9e-5 }, { step: 20000, loss: 0.068, lr: 0.3e-5 },
      ],
    },
    {
      variantId: "pi05_rtc_trained",
      label: "π0.5 + T-RTC [演示]",
      isDemo: true,
      points: [
        { step: 1000, loss: 0.51, lr: 2.5e-5 }, { step: 3000, loss: 0.31, lr: 2.4e-5 },
        { step: 5000, loss: 0.20, lr: 2.2e-5 }, { step: 10000, loss: 0.105, lr: 1.6e-5 },
        { step: 15000, loss: 0.078, lr: 0.9e-5 }, { step: 20000, loss: 0.062, lr: 0.3e-5 },
      ],
    },
    {
      variantId: "act_base",
      label: "ACT 原生基线 [演示]",
      isDemo: true,
      points: [
        { step: 1000, loss: 0.85, lr: 1e-5 }, { step: 3000, loss: 0.44, lr: 1e-5 },
        { step: 5000, loss: 0.28, lr: 1e-5 }, { step: 10000, loss: 0.16, lr: 1e-5 },
        { step: 15000, loss: 0.11, lr: 1e-5 }, { step: 20000, loss: 0.09, lr: 1e-5 },
      ],
    },
  ];

  // Replace previous demo items without wiping real user entries
  p.results = [...demoResults, ...p.results.filter((r) => !r.isDemo)];
  p.trainingLogs = [...demoLogs, ...p.trainingLogs.filter((l) => !l.isDemo)];
  STATE.hasDemoResults = true;
  STATE.compareSource = "demo";
}

function clearDemoComparisonData() {
  STATE.plan.results = STATE.plan.results.filter((r) => !r.isDemo);
  STATE.plan.trainingLogs = STATE.plan.trainingLogs.filter((l) => !l.isDemo);
  STATE.hasDemoResults = false;
  STATE.compareSource = "real";
}

/* ---------- Training Log Parser (JSON / JSONL / CSV) ---------- */

function parseTrainingLog(text, filename) {
  const cleanText = String(text || "").replace(/^\uFEFF/, "").trim();
  requireOk(cleanText.length > 0, "训练日志文件为空");
  const baseName = filename.replace(/\.[^.]+$/, "");
  let points = [];
  const logNumber = x => typeof x === "number" || (typeof x === "string" && x.trim()) ? Number(x) : NaN;

  if (cleanText.startsWith("[") || cleanText.startsWith("{")) {
    try {
      const parsed = JSON.parse(cleanText);
      const arr = Array.isArray(parsed) ? parsed : (parsed.points || parsed.history || parsed.logs || []);
      if (Array.isArray(arr) && arr.length) {
        points = arr.map((row) => ({
          step: logNumber(row.step ?? row.steps ?? row.iter ?? row.iteration),
          loss: logNumber(row.loss ?? row.train_loss ?? row.l1_loss),
          lr: row.lr != null ? Number(row.lr) : null,
        }));
      }
    } catch {
      // Fallback to JSONL
      for (const line of cleanText.split(/\r?\n/)) {
        const s = line.trim();
        if (!s) continue;
        try {
          const row = JSON.parse(s);
          points.push({
            step: logNumber(row.step ?? row.steps ?? row.iter),
            loss: logNumber(row.loss ?? row.train_loss),
            lr: row.lr != null ? Number(row.lr) : null,
          });
        } catch {
          // ignore non-json log line
        }
      }
    }
  } else {
    const lines = cleanText.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const headers = (lines[0] || "").split(",").map((h) => h.trim().toLowerCase());
    const iStep = headers.findIndex((h) => ["step", "steps", "iter", "iteration"].includes(h));
    const iLoss = headers.findIndex((h) => ["loss", "train_loss"].includes(h));
    const iLr = headers.findIndex((h) => ["lr", "learning_rate"].includes(h));
    if (iStep >= 0 && iLoss >= 0) {
      // CSV with header
      requireOk(lines.length >= 2, "CSV 日志至少需要表头和一行数据");
      for (let i = 1; i < lines.length; i++) {
        const cols = lines[i].split(",");
        points.push({
          step: cols[iStep]?.trim() ? Number(cols[iStep]) : NaN,
          loss: cols[iLoss]?.trim() ? Number(cols[iLoss]) : NaN,
          lr: iLr >= 0 && cols[iLr]?.trim() ? Number(cols[iLr]) : null,
        });
      }
    } else {
      // LeRobot plain-text train.log (with optional ANSI escapes and K/M step suffixes)
      const ansiRe = /\x1b\[[0-9;?]*[ -/]*[@-~]/g;
      const stepRe = /\bstep:(\d+(?:\.\d+)?)([kKmM]?)\b/;
      const lossRe = /\bloss:([^\s,;]+)/;
      const lrRe = /\blr:([^\s,;]+)/;
      for (const rawLine of lines) {
        const line = rawLine.replace(ansiRe, "");
        const sm = stepRe.exec(line);
        const lm = lossRe.exec(line);
        if (!sm || !lm) continue;
        const stepBase = Number(sm[1]);
        const mult = sm[2].toLowerCase() === "k" ? 1000 : sm[2].toLowerCase() === "m" ? 1000000 : 1;
        const step = Number.isFinite(stepBase) ? Math.round(stepBase * mult) : NaN;
        const loss = Number(lm[1]);
        const lrm = lrRe.exec(line);
        const lrVal = lrm ? Number(lrm[1]) : null;
        points.push({
          step,
          loss,
          lr: lrVal != null && Number.isFinite(lrVal) ? lrVal : null,
        });
      }
      requireOk(points.length > 0, "未识别到 JSON / JSONL / CSV（含 step,loss 列）或 LeRobot .log（step:... loss:...）格式");
    }
  }

  points = points.filter((pt) => Number.isSafeInteger(pt.step) && pt.step >= 0 && Number.isFinite(pt.loss)).sort((a, b) => a.step - b.step);
  requireOk(points.length >= 2, `${filename} 中有效 (step, loss) 数据点少于 2 条`);
  return {
    variantId: slug(baseName),
    label: baseName,
    isDemo: false,
    originalCount:points.length,
    points: points.length<=500 ? points : Array.from({length:500}, (_,i)=>points[Math.round(i*(points.length-1)/499)]),
  };
}
