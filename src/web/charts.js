"use strict";

/* ============================================================================
 * RobotFlow v2.1 · Pure Native Offline SVG Charts & Ablation Comparison Engine
 * ============================================================================ */

const CHART_PALETTE = [
  "#006b56", // emerald teal
  "#d96b1f", // warm amber
  "#2663a8", // cobalt blue
  "#7b3fa0", // royal purple
  "#c23b45", // crimson
  "#0f8c8c", // cyan
  "#7a8218", // olive
  "#4c5f72", // slate
];

function metricValue(r, metric) {
  if (metric === "success_rate") return r.trials > 0 ? (100 * r.success) / r.trials : null;
  if (metric === "delayP95") return Number.isFinite(r.delayP95) ? r.delayP95 : (Number.isFinite(r.delay) ? r.delay : null);
  if (metric === "interventions") return Number.isFinite(r.interventions) ? r.interventions : null;
  if (metric === "selectAccuracy") return Number.isFinite(r.selectAccuracy) ? r.selectAccuracy : null;
  if (metric === "smoothnessScore") return Number.isFinite(r.smoothnessScore) ? r.smoothnessScore : null;
  return null;
}

const RESULT_CONTEXT_CACHE = new Map();
const MAX_RESULT_CONTEXT_CACHE = 2000;
const MAX_CONTEXT_JSON_DEPTH = 16;

function canonicalizeContextJson(value, depth) {
  if (depth > MAX_CONTEXT_JSON_DEPTH) throw new Error("context nesting too deep");
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new Error("non-finite context number");
    return value;
  }
  if (value === null || typeof value !== "object") return value;
  if (Array.isArray(value)) {
    return value.map((item) => canonicalizeContextJson(item, depth + 1));
  }
  const out = {};
  for (const key of Object.keys(value).sort()) {
    out[key] = canonicalizeContextJson(value[key], depth + 1);
  }
  return out;
}

function normalizeResultContext(encoded) {
  if (typeof encoded !== "string" || !encoded) return encoded ?? "";
  if (RESULT_CONTEXT_CACHE.has(encoded)) return RESULT_CONTEXT_CACHE.get(encoded);
  let result = encoded;
  try {
    const decoded = JSON.parse(encoded);
    if (Array.isArray(decoded)) {
      // Studio and browser recordings can serialize equivalent objects and numbers differently.
      result = JSON.stringify(canonicalizeContextJson(decoded, 0));
    }
  } catch {
    result = encoded;
  }
  if (RESULT_CONTEXT_CACHE.size >= MAX_RESULT_CONTEXT_CACHE) {
    RESULT_CONTEXT_CACHE.clear();
  }
  RESULT_CONTEXT_CACHE.set(encoded, result);
  return result;
}

function numericCheckpointStep(step) {
  const norm = typeof normalizeCheckpointStep === "function" ? normalizeCheckpointStep(step) : step;
  return typeof norm === "number" && Number.isSafeInteger(norm) && norm > 0 ? norm : null;
}

// Compare only repeated trials with the same provenance. Never pool demo and real data.
function comparisonContext(r) {
  return JSON.stringify([!!r.isDemo, r.run, r.hardware, r.deviceId, r.dataset, r.task, r.calibration,
    r.fps, r.cameras, normalizeResultContext(r.setup), r.protocol, r.policyId,
    normalizeResultContext(r.planContext), normalizeResultContext(r.rolloutContext ?? "")]);
}
function seriesKey(r, includeStep = false) {
  return JSON.stringify([comparisonContext(r), r.variantId || r.model, [...(r.optTags || [])].sort(),
    normalizeResultContext(r.optimizationContext), includeStep ? String(r.checkpointStep) : null]);
}
function poolMetric(records, metric) {
  const valid = records.filter(r => Number.isFinite(metricValue(r, metric)));
  if (!valid.length) return null;
  const trials = valid.reduce((n, r) => n + r.trials, 0);
  if (metric === "success_rate") return 100 * valid.reduce((n,r) => n+r.success,0) / trials;
  if (metric === "interventions") return trials ? 100 * valid.reduce((n,r) => n+r.interventions,0) / trials : null;
  return valid.reduce((n,r) => n + metricValue(r,metric), 0) / valid.length;
}
function trialGroups(records) {
  const groups = new Map();
  for (const r of records) {
    const key = seriesKey(r, true);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  return [...groups.values()];
}
function buildSeriesLabeler(rows) {
  const titleToKeyIdx = new Map();
  const rowKeys = new WeakMap();
  const getKey = (r) => {
    if (r && typeof r === "object") {
      if (rowKeys.has(r)) return rowKeys.get(r);
      const k = seriesKey(r);
      rowKeys.set(r, k);
      return k;
    }
    return seriesKey(r);
  };
  for (const x of rows) {
    const title = x.variantLabel || x.variantId || x.model || "未命名";
    const k = getKey(x);
    let idxMap = titleToKeyIdx.get(title);
    if (!idxMap) {
      idxMap = new Map();
      titleToKeyIdx.set(title, idxMap);
    }
    if (!idxMap.has(k)) idxMap.set(k, idxMap.size);
  }
  return (r) => {
    const title = r.variantLabel || r.variantId || r.model || "未命名";
    const idxMap = titleToKeyIdx.get(title);
    if (!idxMap || idxMap.size < 2) return title;
    return `${title} · ${(idxMap.get(getKey(r)) ?? 0) + 1} · ${r.protocol || ""} / ${r.deviceId || ""}`;
  };
}
function seriesLabel(r, rows) {
  return buildSeriesLabeler(rows)(r);
}

function metricMeta(metric) {
  const map = {
    success_rate: { label: "任务成功率", unit: "%", higherBetter: true, maxFixed: 100 },
    delayP95: { label: "各批 P95 延迟均值", unit: "ms", higherBetter: false, maxFixed: null },
    interventions: { label: "每百次试验接管数", unit: "次", higherBetter: false, maxFixed: null },
    selectAccuracy: { label: "语言指令选对率", unit: "%", higherBetter: true, maxFixed: 100 },
    smoothnessScore: { label: "轨迹平滑度", unit: "分", higherBetter: true, maxFixed: 5 },
  };
  return map[metric] || map.success_rate;
}

function formatStepShort(step) {
  if (step === "last") return "last";
  const n = Number(step);
  if (!Number.isFinite(n)) return String(step);
  return n >= 1000 ? `${(n / 1000).toFixed(n % 1000 === 0 ? 0 : 1)}k` : String(n);
}

/**
 * 1. Checkpoint Scaling Line Chart: Same Model / Variants across Training Steps
 */
function renderStepScalingChart(results, metric = "success_rate") {
  const m = metricMeta(metric);
  const numericRows = results.filter((r) => numericCheckpointStep(r.checkpointStep) !== null && metricValue(r, metric) !== null);
  if (!numericRows.length) {
    return `<div class="empty">暂无带数字训练步数（如 5000 / 10000 / 20000）的 ${esc(m.label)} 记录。请录入或载入演示数据。</div>`;
  }

  const labelOf = buildSeriesLabeler(numericRows);
  const byVariant = new Map();
  for (const r of numericRows) {
    const key = seriesKey(r);
    if (!byVariant.has(key)) byVariant.set(key, { label: labelOf(r), points: new Map() });
    const step = numericCheckpointStep(r.checkpointStep);
    const bucket = byVariant.get(key).points.get(step) || [];
    bucket.push(r);
    byVariant.get(key).points.set(step, bucket);
  }

  const allSteps = [...new Set(numericRows.map((r) => numericCheckpointStep(r.checkpointStep)))].sort((a, b) => a - b);
  const series = [...byVariant.entries()].map(([id, obj], idx) => {
    const pts = [...obj.points.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([step, vals]) => ({ step, val: poolMetric(vals, metric) }));
    return { id, label: obj.label, color: CHART_PALETTE[idx % CHART_PALETTE.length], pts };
  });

  const W = 720, H = 268, padL = 56, padR = 24, padT = 20, padB = 42;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const allVals = series.flatMap((s) => s.pts.map((p) => p.val));
  const yMax = m.maxFixed != null ? m.maxFixed : Math.max(1, Math.ceil(Math.max(...allVals) * 1.15));
  const minStep = allSteps[0], maxStep = allSteps[allSteps.length - 1];
  const xPos = (step) => (minStep === maxStep ? padL + plotW / 2 : padL + ((step - minStep) / (maxStep - minStep)) * plotW);
  const yPos = (val) => padT + plotH - (Math.max(0, val) / yMax) * plotH;

  let grid = "";
  for (let i = 0; i <= 4; i++) {
    const yv = (yMax * i) / 4;
    const y = yPos(yv);
    grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#e3eaed" stroke-dasharray="3 3"/>`;
    grid += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="11" fill="#60737c">${yv.toFixed(yMax <= 10 ? 1 : 0)}${m.unit}</text>`;
  }
  for (const st of allSteps.filter((step, i) => i === allSteps.length-1 || i % Math.ceil(allSteps.length / 7) === 0)) {
    const x = xPos(st);
    grid += `<line x1="${x}" y1="${padT}" x2="${x}" y2="${H - padB}" stroke="#edf2f5"/>`;
    grid += `<text x="${x}" y="${H - padB + 18}" text-anchor="middle" font-size="11" fill="#465c66">${formatStepShort(st)} steps</text>`;
  }

  let linesSvg = "";
  for (const s of series) {
    if (s.pts.length >= 2) {
      const d = s.pts.map((pt, i) => `${i === 0 ? "M" : "L"}${xPos(pt.step).toFixed(1)},${yPos(pt.val).toFixed(1)}`).join(" ");
      linesSvg += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>`;
    }
    for (const pt of s.pts) {
      const cx = xPos(pt.step).toFixed(1), cy = yPos(pt.val).toFixed(1);
      linesSvg += `<circle cx="${cx}" cy="${cy}" r="4.5" fill="#fff" stroke="${s.color}" stroke-width="2.5"><title>${esc(s.label)} @ ${pt.step} 步: ${pt.val.toFixed(1)}${m.unit}</title></circle>`;
      linesSvg += `<text x="${cx}" y="${(Number(cy) - 8).toFixed(1)}" text-anchor="middle" font-size="10.5" font-weight="600" fill="${s.color}">${pt.val.toFixed(m.unit === "%" ? 0 : 1)}</text>`;
    }
  }

  const legend = series
    .map((s) => `<span class="legend-item"><i class="legend-swatch" style="background:${s.color}"></i>${esc(s.label)}</span>`)
    .join("");

  return `<div class="chart-svg-wrap"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="同模型多训练步数演化图">
    <rect x="0" y="0" width="${W}" height="${H}" fill="#fcfdfe" rx="8"/>
    ${grid}
    <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#b8c7ce"/>
    <line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#b8c7ce"/>
    ${linesSvg}
  </svg></div><div class="chart-legend">${legend}</div>`;
}

/**
 * 2. Horizontal Bar Chart: Same Training Step across Different Models / Variants
 */
function renderStepBarChart(results, selectedStep = "ALL", metric = "success_rate") {
  const m = metricMeta(metric);
  let filtered = results.filter((r) => metricValue(r, metric) !== null);
  if (selectedStep !== "ALL") {
    filtered = filtered.filter((r) => String(r.checkpointStep) === String(selectedStep));
  }
  if (!filtered.length) {
    return `<div class="empty">当前筛选条件下暂无 ${esc(m.label)} 对比记录。</div>`;
  }

  const labelOf = buildSeriesLabeler(filtered);
  const items = trialGroups(filtered)
    .map(rows => ({
      label: labelOf(rows[0]),
      step: rows[0].checkpointStep,
      isOpt: (rows[0].optTags || []).length > 0,
      val: poolMetric(rows, metric),
    }))
    .sort((a, b) => (m.higherBetter ? b.val - a.val : a.val - b.val));

  const maxVal = m.maxFixed != null ? m.maxFixed : Math.max(1, Math.max(...items.map((x) => x.val)) * 1.15);
  const rowH = 36, padL = 190, padR = 72, padT = 14, padB = 14;
  const W = 720, H = padT + padB + items.length * rowH;
  const barMaxW = W - padL - padR;

  let bars = "";
  items.forEach((item, idx) => {
    const y = padT + idx * rowH;
    const bw = Math.max(0, (Math.max(0, item.val) / maxVal) * barMaxW);
    const color = item.isOpt ? "#006b56" : "#49738c";
    const titleTxt = selectedStep === "ALL" ? `${item.label} (${formatStepShort(item.step)})` : item.label;
    bars += `<text x="${padL - 10}" y="${y + 20}" text-anchor="end" font-size="12" fill="#233842">${esc(titleTxt.slice(0, 26))}</text>`;
    bars += `<rect x="${padL}" y="${y + 6}" width="${barMaxW}" height="20" rx="5" fill="#edf2f5"/>`;
    bars += `<rect x="${padL}" y="${y + 6}" width="${bw.toFixed(1)}" height="20" rx="5" fill="${color}"><title>${esc(titleTxt)}: ${item.val.toFixed(1)}${m.unit}</title></rect>`;
    bars += `<text x="${(padL + bw + 8).toFixed(1)}" y="${y + 20}" font-size="12" font-weight="650" fill="${color}">${item.val.toFixed(1)}${m.unit}</text>`;
  });

  return `<div class="chart-svg-wrap"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="同训练步数多模型横向对比图">
    <rect x="0" y="0" width="${W}" height="${H}" fill="#fcfdfe" rx="8"/>
    ${bars}
  </svg></div>
  <div class="chart-legend">
    <span class="legend-item"><i class="legend-swatch" style="background:#006b56"></i>已启用优化插件（如 RTC / LoRA / TE）</span>
    <span class="legend-item"><i class="legend-swatch" style="background:#49738c"></i>原生模型基线</span>
  </div>`;
}

/**
 * 3. Vanilla vs Optimized Ablation Delta Matrix
 */
function renderAblationDiffTable(results) {
  const bins = new Map();
  for (const rows of trialGroups(results)) {
    const first = rows[0];
    // A moving "last" alias or a legacy record without run conditions cannot identify a control.
    const stepNum = numericCheckpointStep(first.checkpointStep);
    if (stepNum === null || (!first.isDemo && (!first.setup || !first.planContext))) continue;
    const key = JSON.stringify([comparisonContext(first), stepNum]);
    if (!bins.has(key)) bins.set(key, {bases: [], opts: []});
    const group = bins.get(key);
    const summary = {
      ...first,
      success: rows.reduce((s, r) => s + r.success, 0),
      trials: rows.reduce((s, r) => s + r.trials, 0),
      delayP95: poolMetric(rows, "delayP95"),
      interventions: poolMetric(rows, "interventions"),
      smoothnessScore: poolMetric(rows, "smoothnessScore")
    };
    (first.optTags?.length ? group.opts : group.bases).push(summary);
  }
  const pairs = [];
  let ambiguous = 0;
  for (const {bases, opts} of bins.values()) {
    if (bases.length > 1 && opts.length) ambiguous++;
    if (bases.length === 1) for (const opt of opts) pairs.push({base:bases[0], opt});
  }
  const caveat = ambiguous ? `<p class="warning">${ambiguous} 组条件有多个原生基线，已跳过。请细分测试协议。</p>` : "";
  if (!pairs.length) {
    return caveat + `<div class="empty">请在同一设备、标定、任务、数据集和测试协议下，录入相同策略及数字步数的唯一原生基线和优化变体。旧记录缺少配置快照时跳过。</div>`;
  }
  const fmt = value => Number.isFinite(value) ? value.toFixed(1) : "—";

  const fmtDelta = (diff, unit, higherBetter) => {
    if (diff == null || !Number.isFinite(diff)) return `<span class="delta-flat">—</span>`;
    const sign = diff > 0 ? "+" : "";
    const good = higherBetter ? diff > 0 : diff < 0;
    const cls = Math.abs(diff) < 1e-6 ? "delta-flat" : good ? "delta-pos" : "delta-neg";
    return `<span class="${cls}">${sign}${diff.toFixed(1)}${unit}</span>`;
  };

  const rows = pairs.map(({ base, opt }) => {
    const bSucc = (100 * base.success) / base.trials;
    const oSucc = (100 * opt.success) / opt.trials;
    const bP95 = base.delayP95 ?? base.delay ?? null;
    const oP95 = opt.delayP95 ?? opt.delay ?? null;
    const dP95 = bP95 != null && oP95 != null ? oP95 - bP95 : null;
    const dInt = opt.interventions != null && base.interventions != null ? opt.interventions - base.interventions : null;
    const dSmooth = base.smoothnessScore != null && opt.smoothnessScore != null ? opt.smoothnessScore - base.smoothnessScore : null;
    return `<tr>
      <td><b>${esc(policyTitle(opt.policyId))}</b><small>${esc(opt.protocol)} · ${formatStepShort(opt.checkpointStep)} 步</small></td>
      <td>${esc(base.variantLabel || base.variantId)}<small>${bSucc.toFixed(1)}% · ${fmt(bP95)}ms</small></td>
      <td><b>${esc(opt.variantLabel || opt.variantId)}</b><small>${esc(opt.optTags.map((t) => optTitle(t)).join(" + "))}</small></td>
      <td>${oSucc.toFixed(1)}% (${fmtDelta(oSucc - bSucc, " 个百分点", true)})</td>
      <td>${fmt(oP95)}ms (${fmtDelta(dP95, "ms", false)})</td>
      <td>${fmt(opt.interventions)} (${fmtDelta(dInt, "次", false)})</td>
      <td>${fmt(opt.smoothnessScore)} (${fmtDelta(dSmooth, "分", true)})</td>
    </tr>`;
  }).join("");

  return caveat + `<div class="tablebox"><table>
    <thead><tr><th>基础模型 / 步数</th><th>原生基线</th><th>优化变体</th><th>成功率 (Δ)</th><th>批均 P95 (Δ)</th><th>每百次接管 (Δ)</th><th>平滑度 (Δ)</th></tr></thead>
    <tbody>${rows}</tbody>
  </table></div>`;
}

/**
 * 4. Offline Training Loss Curve Chart
 */
function renderLossCurveChart(trainingLogs) {
  if (!trainingLogs || !trainingLogs.length) {
    return `<div class="empty">尚未导入训练日志。可点击上方“导入训练日志”载入 JSON / JSONL / CSV，或先试用演示对比数据。</div>`;
  }
  const W = 720, H = 250, padL = 58, padR = 24, padT = 18, padB = 40;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const allPts = trainingLogs.flatMap((l) => l.points || []);
  const minS = allPts.reduce((v,p)=>Math.min(v,p.step),Infinity);
  const maxS = allPts.reduce((v,p)=>Math.max(v,p.step),-Infinity);
  const maxL = Math.max(0.01, allPts.reduce((v,p)=>Math.max(v,p.loss),0) * 1.1);

  const xPos = (s) => (minS === maxS ? padL + plotW / 2 : padL + ((s - minS) / (maxS - minS)) * plotW);
  const yPos = (l) => padT + plotH - (Math.max(0, l) / maxL) * plotH;

  let grid = "";
  for (let i = 0; i <= 4; i++) {
    const lv = (maxL * i) / 4;
    const y = yPos(lv);
    grid += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#e3eaed" stroke-dasharray="3 3"/>`;
    grid += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="11" fill="#60737c">${lv.toFixed(2)}</text>`;
  }
  for (let i = 0; i <= 4; i++) {
    const sv = minS + ((maxS - minS) * i) / 4;
    const x = xPos(sv);
    grid += `<text x="${x}" y="${H - padB + 18}" text-anchor="middle" font-size="11" fill="#465c66">${formatStepShort(Math.round(sv))}</text>`;
  }

  let paths = "";
  const legend = trainingLogs.map((log, idx) => {
    const color = CHART_PALETTE[idx % CHART_PALETTE.length];
    const pts = log.points || [];
    if (pts.length >= 2) {
      const d = pts.map((pt, i) => `${i === 0 ? "M" : "L"}${xPos(pt.step).toFixed(1)},${yPos(pt.loss).toFixed(1)}`).join(" ");
      paths += `<path d="${d}" fill="none" stroke="${color}" stroke-width="2.4"/>`;
    }
    const last = pts[pts.length - 1];
    if (last) {
      paths += `<circle cx="${xPos(last.step).toFixed(1)}" cy="${yPos(last.loss).toFixed(1)}" r="4" fill="${color}"><title>${esc(log.label)} @ ${last.step}: loss=${last.loss.toFixed(4)}</title></circle>`;
    }
    return `<span class="legend-item"><i class="legend-swatch" style="background:${color}"></i>${esc(log.label)}${log.originalCount > pts.length ? `（${log.originalCount} 点采样为 ${pts.length} 点）` : ""}</span>`;
  }).join("");

  return `<div class="chart-svg-wrap"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="训练 Loss 曲线对比图">
    <rect x="0" y="0" width="${W}" height="${H}" fill="#fcfdfe" rx="8"/>
    ${grid}
    <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#b8c7ce"/>
    <line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#b8c7ce"/>
    ${paths}
  </svg></div>
  <div class="chart-legend">${legend}</div>
  <p class="help">超过 500 点会等距取样并保留首尾。不同算法家族（如 ACT L1+KL 与 π0.5 Flow Matching Loss）的损失量纲不同，不可直接比数值大小，建议结合上方实机成功率曲线综合判断收敛与过拟合拐点。</p>`;
}

/**
 * 5. Failure Tag Breakdown Mini Chart
 */
function renderFailureBreakdown(results) {
  const counts = new Map();
  for (const r of results) {
    for (const tag of r.failureTags || []) {
      counts.set(tag, (counts.get(tag) || 0) + 1);
    }
  }
  if (!counts.size) return `<p class="help">尚无失败原因标签统计。</p>`;
  const items = [...counts.entries()].sort((a, b) => b[1] - a[1]);
  const maxC = items[0][1];
  return `<div class="stack" style="gap:7px">${items.map(([label, cnt]) => {
    const pct = Math.round((cnt / maxC) * 100);
    return `<div><div class="between"><small><b>${esc(label)}</b></small><small>${cnt} 组记录提及</small></div>
      <div style="height:8px;background:#edf2f5;border-radius:4px;overflow:hidden;margin-top:3px">
        <div style="height:100%;width:${pct}%;background:#c23b45;border-radius:4px"></div>
      </div></div>`;
  }).join("")}</div>`;
}
