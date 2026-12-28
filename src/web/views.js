"use strict";

/* ============================================================================
 * RobotFlow v2.1 · 7 Interactive Workbench Views + Modals
 * ============================================================================ */

function uiTag(text, cls = "") {
  return `<span class="tag ${cls}">${esc(text)}</span>`;
}

function uiBtn(act, text, key = "", cls = "", extra = "") {
  return `<button type="button" class="${cls}" data-act="${act}" data-key="${esc(key)}" ${extra}>${esc(text)}</button>`;
}

function uiPanel(title, body, right = "") {
  return `<section class="panel"><div class="between"><h2>${title}</h2><div class="row">${right}</div></div>${body}</section>`;
}

function uiHeading(title, sub, right = "") {
  return `<div class="heading"><div><h1>${title}</h1><p>${sub}</p></div><div class="row">${right}</div></div>`;
}

function uiField(path, label, kind = "text", extra = "", placeholder = "") {
  const v = getByPath(path);
  if (kind === "json") {
    return `<label class="field">${esc(label)}<textarea class="mono" spellcheck="false" data-path="${path}" data-kind="json" ${extra}>${esc(JSON.stringify(v ?? {}, null, 2))}</textarea></label>`;
  }
  if (kind === "checkbox") {
    return `<label class="check-inline"><input type="checkbox" data-path="${path}" ${v ? "checked" : ""} ${extra}><span>${esc(label)}</span></label>`;
  }
  const val = v == null ? "" : v;
  return `<label class="field">${esc(label)}<input type="${kind}" data-path="${path}" value="${esc(val)}" placeholder="${esc(placeholder)}" ${extra}></label>`;
}

function uiNum(path, label, lo = 0, hi = 100000000, step = "1", allowEmpty = false, placeholder = "") {
  const emptyAttr = allowEmpty ? 'data-nullable="true"' : "";
  return uiField(path, label, "number", `min="${lo}" max="${hi}" step="${step}" ${emptyAttr}`, placeholder);
}

function uiSelect(path, label, opts) {
  const cur = getByPath(path);
  const optionsHtml = opts.map((o) => {
    const val = typeof o === "object" ? o.value : o;
    const text = typeof o === "object" ? o.label : o;
    return `<option value="${esc(val)}" ${String(cur ?? "") === String(val) ? "selected" : ""}>${esc(text)}</option>`;
  }).join("");
  return `<label class="field">${esc(label)}<select data-path="${path}">${optionsHtml}</select></label>`;
}

function armIcon(kind) {
  const one = `<path d="M5 37h25M11 37l-2-6 7-15 16-8 9 12M17 31L22 20l10-6 5 8M10 31h8l6 6M38 21l-4 4 3 4m4-9 4 4-2 5"/><circle cx="18" cy="18" r="4" fill="currentColor"/><circle cx="31" cy="10" r="3"/>`;
  const plugin = `<path d="M14 17h24v7a12 12 0 0 1-24 0zM20 7v10M32 7v10M26 36v6"/><path d="M19 23h14M26 20v6"/>`;
  const mobile = `<rect x="8" y="31" width="36" height="8" rx="3"/><circle cx="16" cy="41" r="3"/><circle cx="36" cy="41" r="3"/><path d="M22 31l4-13 11-7 6 9"/>`;
  let body = one;
  if (kind === "custom") body = plugin;
  else if (kind === "lekiwi") body = mobile;
  else if (["bi_so", "aloha", "humanoid_dual"].includes(kind)) {
    body = `<g transform="translate(0 7) scale(.6 .8)">${one}</g><g transform="translate(52 2) scale(-.6 .8)">${one}</g>`;
  }
  return `<svg viewBox="0 0 52 46" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

/* ---------- 01: Hardware & Execution Environment ---------- */

function hardwareView() {
  const p = STATE.plan;
  const cat = effectiveCatalog(p);
  const hw = currentRobot(p);
  const categories = ["全部", "单臂", "双臂", "移动操作", "工业与人形", "自定义"];
  const filteredHw = cat.hardware.filter(
    (item) => STATE.hwCategoryFilter === "全部" || (item.category || "自定义") === STATE.hwCategoryFilter
  );

  const filterBar = `<div class="tabs">${categories.map((c) =>
    uiBtn("hwFilter", c, c, `pill ${STATE.hwCategoryFilter === c ? "active" : ""}`, `aria-pressed="${STATE.hwCategoryFilter === c}"`)
  ).join("")}</div>`;

  const choices = filteredHw.map((item) => {
    const active = item.key === p.hardware;
    return `<button type="button" data-act="hardware" data-key="${esc(item.key)}" aria-pressed="${active}" class="pick">
      ${armIcon(item.key)}
      <span><strong>${esc(item.title)}</strong>${item._custom ? ` ${uiTag("自定义", "purple")}` : ""}<small>${esc(item.desc || item.role)}</small></span>
      <span class="dot">${active ? "✓" : ""}</span>
    </button>`;
  }).join("");

  let customForm = "";
  if (p.hardware === "custom") {
    customForm = `<div class="stack section">
      <div class="tip">填写已安装并注册的 LeRobot 设备类型。没有遥操主臂时可留空 <code>teacher</code>，改用外部数据集训练。如需长期复用，请前往“07 扩展与参考”保存为独立硬件模板。</div>
      <div class="two">${uiField("custom.robot", "机器人插件名 (robot.type)")}${uiField("custom.teacher", "遥操插件名（可留空）")}</div>
      <div class="three">${uiField("custom.space", "动作空间，如 joint_position")}${uiField("custom.unit", "单位，如 rad / deg")}${uiField("custom.tool", "末端语义，如 gripper_0_100")}</div>
      <div class="two">${uiField("custom.state", "有序状态字段 · JSON 数组", "json")}${uiField("custom.action", "有序动作字段 · JSON 数组", "json")}</div>
      <div class="two">${uiField("custom.robotParams", "机器人额外参数 · JSON 对象", "json")}${uiField("custom.teacherParams", "遥操额外参数 · JSON 对象", "json")}</div>
    </div>`;
  }

  const portHint = hw.bus === "can"
    ? "SocketCAN 接口名（如 can0 / can1）"
    : p.platform === "ubuntu"
    ? "推荐持久化路径 /dev/serial/by-id/... 或 /dev/ttyACM0"
    : "Windows 串口号，如 COM3 / COM4";

  const portsHtml = (hw.portKeys || []).length
    ? (hw.portKeys || []).map((_, i) => `<div class="two fields">
        ${uiField(`ports.${i}`, `${hw.portKeys.length > 1 ? (i ? "右侧" : "左侧") : ""}从臂端口 (${hw.portKeys[i]})`, "text", "", portHint)}
        ${uiField(`leaders.${i}`, `${hw.portKeys.length > 1 ? (i ? "右侧" : "左侧") : ""}主臂端口`, "text", "", portHint)}
      </div>`).join("")
    : `<p class="help section">当前本体模板无固定串口键（通常通过 ROS 2 / Ethernet / 自定义 <code>robotParams</code> 配置通信地址）。</p>`;

  const camerasHtml = p.cameras.map((cam, i) => `<div class="cam-card">
    <div class="between">
      <strong>相机 #${i + 1} · <code>${esc(cam.key)}</code></strong>
      ${uiBtn("dropCam", "移除", i, "small danger")}
    </div>
    <div class="four">
      ${uiField(`cameras.${i}.key`, "视角角色键 (如 front/wrist)")}
      ${uiSelect(`cameras.${i}.type`, "相机驱动类型", [
        { value: "opencv", label: "OpenCV (USB / V4L2)" },
        { value: "intelrealsense", label: "Intel RealSense (RGB-D)" },
        { value: "custom", label: "Custom 插件相机" },
      ])}
      ${uiField(`cameras.${i}.index`, cam.type === "intelrealsense" ? "RealSense 序列号/名称" : "设备索引或 /dev/v4l/by-id|by-path/...")}
      ${uiNum(`cameras.${i}.fps`, "独立 FPS（空=继承全局）", 1, 240, "1", true, String(p.fps))}
    </div>
    <div class="three">
      ${uiNum(`cameras.${i}.width`, "宽度 px", 1, 16384)}
      ${uiNum(`cameras.${i}.height`, "高度 px", 1, 16384)}
      <div style="display:flex;align-items:end;padding-bottom:6px">
        ${cam.type === "intelrealsense"
          ? uiField(`cameras.${i}.useDepth`, "启用深度通道 (use_depth)", "checkbox")
          : cam.type === "opencv"
          ? uiSelect(`cameras.${i}.fourcc`, "像素编码 (fourcc)", [
              { value: "", label: "驱动默认" },
              { value: "MJPG", label: "MJPG（推荐多路 USB 降带宽）" },
              { value: "YUYV", label: "YUYV（未压缩）" },
            ])
          : `<span class="tiny">额外驱动参数可在下方展开</span>`}
      </div>
    </div>
    <details><summary>高级相机参数 (extraParams JSON)</summary>
      ${uiField(`cameras.${i}.extraParams`, "附加参数（custom 类型可用 driver_type 指定驱动名）", "json")}
    </details>
    ${studioCamSnapshotHtml(cam, i)}
  </div>`).join("");

  return uiHeading(
    "01 · 硬件本体与执行环境",
    "先选本体和目标系统，再核对当前设备、动作单位和相机。切换配置时按本体与系统分别保留端口，驱动须在执行机单独安装。",
    uiBtn("json", "导出方案 JSON")
  ) + `<div class="stack">
    ${studioHardwareScanPanel()}
    ${uiPanel("执行平台与实验标识", `
      <div class="row" style="margin-bottom:13px">
        <span class="tiny">目标执行机：</span>
        ${uiBtn("platform", "Ubuntu Linux（推荐）", "ubuntu", `pill ${p.platform === "ubuntu" ? "active" : ""}`, `aria-pressed="${p.platform === "ubuntu"}"`)}
        ${uiBtn("platform", "Windows", "windows", `pill ${p.platform === "windows" ? "active" : ""}`, `aria-pressed="${p.platform === "windows"}"`)}
        ${p.platform === "ubuntu" ? uiTag(`Ubuntu ${p.ubuntu.distro}`, "good") : uiTag("Windows", "warn")}
      </div>
      <div class="four">
        ${uiField("run", "实验编号 (run)")}
        ${uiField("deviceId", "物理设备编号")}
        ${uiField("calibration", "标定版本")}
        ${uiNum("fps", "采集与控制频率 · Hz", 1, 240)}
      </div>`)}
    ${uiPanel("选择或扩展机器人本体", `
      ${filterBar}
      <div class="choices section">${choices}</div>
      ${customForm}
      ${portsHtml}
      <div class="detailrow">
        ${uiTag(`驱动: ${hw.robot || "待定义"}`, "blue")}
        ${uiTag(`遥操: ${hw.teacher || "外部示教"}`)}
        ${uiTag(`总线: ${hw.bus || "custom"}`)}
        ${uiTag(`${hw.state?.length || 0} 维状态 / ${hw.action?.length || 0} 维动作`, "good")}
        ${uiTag(`主单位 · ${hw.unit || "待定义"}`)}
        ${hw.supportLevel === "cli" && !hw._custom ? uiTag("已验证命令解析 · 待实机验收","blue") : hw.supportLevel === "upstream" && !hw._custom ? uiTag("使用上游锁定版 · 待实机验收","warn") : uiTag("外部接口模板 · 需核验驱动","warn")}
        ${hw.requiresPlugin ? uiTag("需安装独立驱动插件", "warn") : ""}
      </div>
      <details class="section">
        <summary>设备身份、标定文件与逐轴单位</summary>
        <div class="two fields">
          ${rigRoles(p).map(({key,port,stable})=>`<label class="field">${esc(key)} · ${esc(port||"厂商驱动")}
            <input data-special="physicalId" data-role="${esc(key)}" value="${esc(p.physicalIds?.[key]||"")}" placeholder="${stable?"已选稳定 by-id 路径":"请填设备标签上的序列号"}"></label>`).join("")}
          ${uiField("calibrationDigest", "从臂标定摘要（SO 系列上机前填写）", "text", 'maxlength="64"', "填写 64 位十六进制摘要")}
        </div>
        <p class="help">当前角色键为 <code>${esc(["robot",...(hw.teacher ? ["teleop"] : [])].flatMap(role => hw.portKeys?.length ? hw.portKeys.map(k=>role+"."+k) : [role]).join("、"))}</code>。为每个角色填写实际序列号，串口也可直接选稳定的 by-id 路径。先固定身份再标定。用 <code>identity</code> 读取 SO 标定文件，把 follower.digest 填入摘要栏后重新导出。</p>
        <div class="detailrow">${[...new Set([...(hw.state || []), ...(hw.action || [])])].map(key=>uiTag(`${key} · ${hw.units?.[key] || hw.unit || "待定义"}`)).join("")}</div>
      </details>
      <details class="section">
        <summary>通用硬件安全保护与既有标定 ID 绑定（按本体能力自动适配）</summary>
        <div class="two fields">
          ${uiField("hardwareSafety.calibrationIdOverride", "复用已有从臂标定 ID（留空=自动哈希生成）", "text", "", "如 my_arm_follower_01")}
          ${uiField("hardwareSafety.leaderCalibrationIdOverride", "复用已有主臂标定 ID（留空=自动哈希生成）", "text", "", "如 my_arm_leader_01")}
        </div>
        <div class="three fields">
          ${(p.hardware === "custom" || (hw.supportedSafetyFlags || []).includes("hold_position_on_connect"))
            ? `<label class="field">连接时保持当前位置 (hold_position_on_connect)<select data-tristate="hardwareSafety.holdPositionOnConnect"><option value="" ${p.hardwareSafety?.holdPositionOnConnect == null ? "selected" : ""}>驱动默认</option><option value="true" ${p.hardwareSafety?.holdPositionOnConnect === true ? "selected" : ""}>开启 (true)</option><option value="false" ${p.hardwareSafety?.holdPositionOnConnect === false ? "selected" : ""}>关闭 (false)</option></select></label>`
            : `<span class="tiny">当前本体未声明 hold_position_on_connect</span>`}
          ${(p.hardware === "custom" || (hw.supportedSafetyFlags || []).includes("disable_torque_on_disconnect"))
            ? `<label class="field">断开时释放力矩 (disable_torque_on_disconnect)<select data-tristate="hardwareSafety.disableTorqueOnDisconnect"><option value="" ${p.hardwareSafety?.disableTorqueOnDisconnect == null ? "selected" : ""}>驱动默认</option><option value="false" ${p.hardwareSafety?.disableTorqueOnDisconnect === false ? "selected" : ""}>保持力矩防坠落 (false)</option><option value="true" ${p.hardwareSafety?.disableTorqueOnDisconnect === true ? "selected" : ""}>断开泄力 (true)</option></select></label>`
            : `<span class="tiny">当前本体未声明 disable_torque_on_disconnect</span>`}
          ${(p.hardware === "custom" || (hw.supportedSafetyFlags || []).includes("max_relative_target"))
            ? uiNum("hardwareSafety.maxRelativeTarget", "单步相对限幅 (max_relative_target)", 0.1, 360, "any", true, "留空=驱动默认")
            : `<span class="tiny">当前本体未声明 max_relative_target</span>`}
        </div>
        <p class="help">安全参数仅对驱动已声明支持的本体（或自定义本体）输出；双臂本体（如 <code>bi_so</code>）会自动同步下发到左右双臂配置。复用既有标定 ID 仍会执行标定文件 SHA-256 校验。</p>
      </details>
      <div class="warning section"><b>现场安全与接口提示：</b>${esc(hw.safetyNotes || "换机前请停机断电，核对标定、限位、夹爪方向与急停。")}</div>
    `, uiTag(hw.role || "本体", "good") + uiBtn("jump", "＋ 新增硬件模板", "6", "small"))}
    ${uiPanel("通用隔离运行环境与离线配置（支持多策略多环境并存）", `
      <div class="two">
        ${uiField("runtime.pythonBin", "默认 Python 解释器路径（留空=使用当前 PATH 中的 lerobot-*）", "text", "", "例如 /path/to/env/bin/python")}
        ${uiField("runtime.extraPath", "附加前置 PATH 目录（例如 rerun-cli 所在 bin）", "text", "", "例如 /path/to/tools/bin")}
      </div>
      <div class="two fields">
        ${uiNum("runtime.numWorkers", "DataLoader 进程数 (num_workers，空=上游默认)", 0, 64, "1", true, "4")}
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("runtime.offlineMode", "强制离线模式 (HF_HUB_OFFLINE=1 / TRANSFORMERS_OFFLINE=1)", "checkbox")}</div>
      </div>
      <p class="help">可在「03 模型与优化」中为单个模型变体单独覆盖 <code>pythonBin</code> 与 <code>extraPath</code>，实现 π0.5、Diffusion、ACT 等在独立虚拟环境中互不污染地运行。</p>
    `, uiTag("可选 · 多环境零污染"))}
    ${uiPanel("多模态相机与传感器配置", `
      <p style="margin-bottom:12px">支持 OpenCV（USB / Ubuntu <code>/dev/v4l/by-id/...</code> 或 <code>/dev/v4l/by-path/...</code>，可选 MJPG 降带宽）、Intel RealSense（可选深度图）与自定义相机插件。</p>
      <div class="stack">${camerasHtml}</div>
    `, uiBtn("newCam", "＋ 添加相机", "", "small primary"))}
  </div>`;
}

/* ---------- 02: Data Collection, Annotation, Cleaning & Audit ---------- */

function dataView() {
  const p = STATE.plan;
  const audit = auditMetadata(p);
  const renameEntries = Object.entries(p.dataPipeline.renameMap || {});
  const eops = p.dataPipeline.editOps;

  const renameHtml = renameEntries.length
    ? renameEntries.map(([srcKey, dstKey], idx) => `<div class="rename-row">
        <input value="${esc(srcKey)}" data-rename-src="${idx}" placeholder="observation.images.front">
        <span class="tiny">→</span>
        <input value="${esc(dstKey)}" data-rename-dst="${idx}" placeholder="observation.images.image">
        ${uiBtn("dropRename", "移除", idx, "small danger")}
      </div>`).join("")
    : `<p class="help">当前未设置全局视角重映射。若数据集视角名（如 <code>up</code>/<code>side</code>）与预训练 VLA（如 GR00T/OpenPI/SmolVLA 期望的 <code>front</code>/<code>wrist</code>/<code>image</code>）不同，点击右上角添加映射即可跨模型复用同一套数据。</p>`;

  let auditHtml = `<div class="empty">选择同一数据集下的 <code>meta/info.json</code>（可同时选 <code>meta/stats.json</code>），或点击上方按钮试用公开 SO 样例。</div>`;
  if (audit) {
    const info = STATE.meta.info || {};
    const vRows = p.variants.map((v) => {
      const sp = policySpec(v.policyId, p);
      const iss = audit.perVariant[v.variantId] || [];
      const badge = audit.common.length ? uiTag("先修复公共问题", "bad") : iss.length ? uiTag("待处理", "warn") : uiTag("字段齐全", "good");
      return `<tr>
        <td><b>${esc(v.label)}</b><small>${esc(v.variantId)} (${esc(v.policyId)})</small></td>
        <td>${esc((sp?.stats || ["自定义"]).join(" / "))}</td>
        <td>${badge}<small>${esc(iss.join("；"))}</small></td>
      </tr>`;
    }).join("");

    const statWarnings = Object.entries(audit.statsSummary || {})
      .filter(([, s]) => s.zeroDims?.length)
      .map(([k, s]) => `${k} 零方差静止关节: ${s.zeroDims.join(", ")}`);

    auditHtml = `<div class="stack section">
      <div><b>${esc(STATE.activeMetaFile)}</b>
        <div class="detailrow">
          ${[info.codebase_version, info.robot_type, `${info.total_episodes ?? "?"} 回合`, `${info.fps ?? "?"} fps`,
             `状态 ${audit.dims["observation.state"] ?? "?"} 维`, `动作 ${audit.dims.action ?? "?"} 维`,
             audit.rawViews.join(" / ") || "无相机"].map((x) => uiTag(x || "缺失")).join("")}
        </div>
      </div>
      ${audit.common.length ? `<div class="error"><b>数据公共问题：</b>${esc(audit.common.join("；"))}</div>` : ""}
      <div class="${audit.hardware.length || audit.common.length ? "warning" : "tip"}">
        <b>${audit.hardware.length || audit.common.length ? "硬件不匹配（仅可离线研究，禁真机回放）" : "硬件字段初检匹配"}：</b>
        ${esc(audit.hardware.join("；") || "仍需人工核对单位、标定版本、夹爪开闭方向与真实相机机位。")}
      </div>
      ${statWarnings.length ? `<div class="warning"><b>统计分布异常提醒：</b>${esc(statWarnings.join("；"))}（可能存在未动关节或传感器掉线，训练归一化时易导致梯度异常）。</div>` : ""}
      ${audit.notes.length ? `<div class="tip"><b>检查提示：</b>${esc(audit.notes.join("；"))}</div>` : ""}
      <div class="tablebox"><table><thead><tr><th>实验变体</th><th>所需统计字段</th><th>训练适配初检</th></tr></thead><tbody>${vRows}</tbody></table></div>
    </div>`;
  }

  const pyName = `RF_${slug(p.run)}_${slug(p.hardware)}_${slug(p.deviceId)}.py`;
  const multiTasksText = (p.collection.multiTasks || []).join("\n");
  const extraColArgsText = (p.collection.extraArgs || []).join("\n");

  return uiHeading(
    "02 · 数据采集、标注清洗与体检",
    "覆盖按键式可视化数采、遥操试手感、现场调优参数、多语言任务轮换、RDS 质量自动打分筛查、隔离清洗与跨模型相机重映射。",
    uiBtn("jump", "前往模型与优化 →", "2", "primary")
  ) + `<div class="stack">
    ${studioRecordDeck()}
    ${uiPanel("采集与数据源配置（支持现场随时修改）", `
      <div class="two">
        ${uiField("dataset", "数据集 ID · owner/name")}
        ${uiField("root", "执行机上的本地数据集根目录")}
      </div>
      <div class="two fields">
        ${uiField("task", "默认主任务指令（用于采集与部署）")}
        ${uiNum("episodes", "计划采集回合数", 1, 100000)}
      </div>
      <div class="four fields">
        ${uiNum("collection.episodeTimeS", "单回合采集时长 · 秒", 1, 86400)}
        ${uiNum("collection.resetTimeS", "回合间复位等待 · 秒", 0, 3600)}
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("collection.displayData", "采集时开启实时可视化预览", "checkbox")}</div>
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("collection.videoEncoding", "自动视频编码保存", "checkbox")}</div>
      </div>
      <div class="two fields">
        <div style="display:flex;align-items:center">${uiField("collection.resume", "🔄 续采已有数据集 (--resume=true，向原目录追加新回合)", "checkbox")}</div>
        <div style="display:flex;align-items:center">${uiField("collection.playSounds", "🔊 语音播报提示 (--play_sounds=true，双手遥操免盯屏)", "checkbox")}</div>
      </div>
      <details class="section">
        <summary>现场高频调优参数（可视化防掉帧 / 流式编码 / 写入线程 / 附加 CLI 参数）</summary>
        <div class="four fields">
          <label class="field">可视化后端 (display_mode)
            <select data-path="collection.displayMode">
              <option value="rerun" ${(p.collection.displayMode || "rerun") === "rerun" ? "selected" : ""}>Rerun（本地 3D / 曲线 / 多摄）</option>
              <option value="foxglove" ${p.collection.displayMode === "foxglove" ? "selected" : ""}>Foxglove（WebSocket 远程）</option>
            </select>
          </label>
          ${uiNum("collection.displayPort", "可视化端口（空=默认）", 1, 65535, "1", true, "9877")}
          ${uiNum("collection.displayFps", "可视化限帧（降渲染防掉帧）", 1, 240, "1", true, "15")}
          <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("collection.displayCompressed", "压缩图预览 (省带宽)", "checkbox")}</div>
        </div>
        <div class="four fields">
          <label class="field">视频编码器 (vcodec)
            <select data-path="ubuntu.vcodec">
              <option value="libsvtav1" ${p.ubuntu.vcodec === "libsvtav1" ? "selected" : ""}>libsvtav1（压缩率高）</option>
              <option value="h264" ${p.ubuntu.vcodec === "h264" ? "selected" : ""}>h264（低延迟通用）</option>
              <option value="hevc" ${p.ubuntu.vcodec === "hevc" ? "selected" : ""}>hevc（H.265）</option>
            </select>
          </label>
          ${uiNum("collection.videoEncodingBatchSize", "批量编码回合数 (≥1)", 1, 1000)}
          ${uiNum("collection.imageWriterThreads", "每相机写图线程（空=4）", 1, 32, "1", true, "4")}
          ${uiNum("collection.imageWriterProcesses", "写图子进程数（空=0）", 0, 32, "1", true, "0")}
        </div>
        <div class="fields">${uiField("collection.streamingEncoding", "⚡ 边采边流式编码 (--dataset.streaming_encoding=true，结束回合免等待)", "checkbox")}</div>
        <label class="field fields">现场附加 CLI 参数（可选，每行一条 <code>--key=value</code>，便于现场临时调整）
          <textarea data-special="collectionExtraArgs" placeholder="--dataset.encoder_threads=4&#10;--dataset.rgb_encoder.crf=23">${esc(extraColArgsText)}</textarea>
        </label>
      </details>
      <label class="field fields">VLA 多语言指令池（每行一条同义/多目标指令，便于多任务分批采集与标注复用）
        <textarea data-special="multiTasks" placeholder="把红色方块放进托盘&#10;将蓝色圆柱移动到右侧盒子">${esc(multiTasksText)}</textarea>
      </label>
      <p class="help">采集时可在上方控制台一键轮换任务，或在命令行用 <code>record --task-index 0</code> 指定。每批新建目录可用上方「🕒 新批次时间戳目录」防覆盖，断点续采请勾选「🔄 续采已有数据集」。</p>
    `)}
    ${uiPanel("数据标注、清洗与格式优化（全部非破坏性写新副本）", `
      <p style="margin-bottom:12px">调用 LeRobot 官方 <code>lerobot-edit-dataset</code> 与 <code>lerobot-dataset-viz</code>。针对 <code>modify_tasks</code> 原生会就地改写的问题，RobotFlow 运行器会<b>先复制独立副本再执行修改</b>，保留原始数据。编辑后请重新检查，划分结果分别位于 train、val 等子目录。</p>
      <div class="two">
        <label class="field">修订任务标注 (modify_tasks · 支持统一文本或分回合 JSON)
          <input data-path="dataPipeline.editOps.modifyTasksText" value="${esc(eops.modifyTasksText)}" placeholder='例如: 抓起红块放入托盘 或 {"0":"抓红块","1":"抓蓝块"}'>
        </label>
        <label class="field">剔除坏回合编号 (delete_episodes · 逗号分隔，从 0 计)
          <input data-path="dataPipeline.editOps.deleteEpisodes" value="${esc(eops.deleteEpisodes)}" placeholder="例如: 2,5,9">
        </label>
      </div>
      <div class="three fields">
        <label class="field">划分比例 (split · train,val 或 train,val,test)
          <input data-path="dataPipeline.editOps.splitRatio" value="${esc(eops.splitRatio)}" placeholder="0.9,0.1">
        </label>
        <label class="field">多批次合并来源 ID (merge · 逗号分隔 ≥2 个)
          <input data-special="mergeRepoIds" value="${esc((eops.mergeRepoIds || []).join(", "))}" placeholder="local/batch1, local/batch2">
        </label>
        <label class="field">裁剪冗余特征名 (remove_features · 逗号分隔)
          <input data-special="removeFeatures" value="${esc((eops.removeFeatures || []).join(", "))}" placeholder="observation.images.aux">
        </label>
      </div>
      <label class="field fields">合并来源的本地路径（可留空，填写时每行一条，顺序与来源 ID 一致）
        <textarea data-special="mergeRoots" placeholder="data/batch1&#10;data/batch2">${esc((eops.mergeRoots||[]).join("\n"))}</textarea>
      </label>
      <div class="tablebox section"><table>
        <thead><tr><th>操作</th><th>作用</th><th>运行器命令（加 <code>--execute</code> 生效）</th><th>Studio 快捷执行</th></tr></thead>
        <tbody>
          <tr><td><b>完整数据核验</b></td><td>校验 Parquet、视频帧、统计与来源凭据</td><td><code>python ${esc(pyName)} check</code></td><td>${uiBtn("studioRunCheck", "▶ 核验", "", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>Rerun 回合检查</b></td><td>逐帧核对多相机与关节曲线同步</td><td><code>python ${esc(pyName)} viz --episode 0</code></td><td>${uiBtn("studioVizEp", "▶ 回看 ep 0", "0", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>修订指令标注</b></td><td>隔离副本后重写 VLA 自然语言任务文本</td><td><code>python ${esc(pyName)} edit-data --op modify_tasks</code></td><td>${uiBtn("studioRunEditOp", "▶ 隔离执行", "modify_tasks", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>清洗失败回合</b></td><td>生成 <code>_cleaned</code> 副本并剔除坏轨迹</td><td><code>python ${esc(pyName)} edit-data --op delete_episodes</code></td><td>${uiBtn("studioRunEditOp", "▶ 隔离执行", "delete_episodes", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>切分训练/验证集</b></td><td>按完整回合划分，防止同轨迹帧泄漏</td><td><code>python ${esc(pyName)} edit-data --op split</code></td><td>${uiBtn("studioRunEditOp", "▶ 隔离执行", "split", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>合并同构批次</b></td><td>合并多批同硬件同标定采集数据</td><td><code>python ${esc(pyName)} edit-data --op merge</code></td><td>${uiBtn("studioRunEditOp", "▶ 隔离执行", "merge", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>补算统计量</b></td><td>生成 <code>_stats</code> 副本（含 π0.5 所需 <code>q01/q99</code>）</td><td><code>python ${esc(pyName)} edit-data --op recompute_stats</code></td><td>${uiBtn("studioRunEditOp", "▶ 隔离执行", "recompute_stats", "small", STUDIO.online ? "" : "disabled")}</td></tr>
          <tr><td><b>裁剪特征 / 转视频</b></td><td>精简通道或按 <code>${esc(p.ubuntu.vcodec)}</code> 重编码</td><td><code>python ${esc(pyName)} edit-data --op remove_features</code> / <code>convert_video</code></td><td><div class="row">${uiBtn("studioRunEditOp", "裁剪", "remove_features", "small", STUDIO.online ? "" : "disabled")}${uiBtn("studioRunEditOp", "转码", "convert_video", "small", STUDIO.online ? "" : "disabled")}</div></td></tr>
        </tbody>
      </table></div>
    `)}
    ${uiPanel("跨模型相机键名重映射 (rename_map)", `
      <div class="stack">${renameHtml}</div>
    `, uiBtn("addRename", "＋ 添加视角映射", "", "small"))}
    ${uiPanel("元数据与统计分布体检", `
      <div class="row">
        ${uiBtn("readMeta", "选择本地 info.json / stats.json", "", "primary")}
        ${uiBtn("sample", "试用公开 SO 样例")}
        ${STATE.meta ? uiBtn("clearMeta", "清空", "", "ghost") : ""}
      </div>
      ${auditHtml}
    `, uiTag("纯浏览器本地解析"))}
    ${studioQualityAuditPanel()}
  </div>`;
}

/* ---------- 03: Model Variants, Hyperparameters & Deterministic Optimizations ---------- */

function trainingView() {
  const p = STATE.plan;
  const cat = effectiveCatalog(p);
  const globalSchedule = checkpointSchedule(p.training.steps, p.training.saveFreq);

  const policyCards = cat.policies.map((m) => {
    const count = p.variants.filter((v) => v.policyId === m.id).length;
    return `<button type="button" class="pick" data-act="addVariantFromPolicy" data-key="${esc(m.id)}" aria-pressed="${count > 0}">
      <span>
        <strong>${esc(m.title)}</strong> ${m._custom ? uiTag("扩展", "purple") : ""}
        <small>${esc(m.kind)} · 建议显存 ~${m.vramHintGb || "?"}GB · 统计 ${(m.stats || []).join("/")}</small>
      </span>
      <span class="tag ${count > 0 ? "good" : ""}">${count > 0 ? `${count} 变体` : "＋ 添加"}</span>
    </button>`;
  }).join("");

  const variantCards = p.variants.map((v, vi) => {
    const sp = policySpec(v.policyId, p);
    const effSteps = effectiveVariantSteps(v, p);
    const effSave = effectiveVariantSaveFreq(v, p);
    const effChunk = v.chunkSize ?? sp?.defaultChunkSize ?? null;
    const effAct = v.policyId === "vqbet" ? null : v.nActionSteps ?? sp?.defaultActionSteps ?? null;
    const chunkSec = effChunk && p.fps ? (effChunk / p.fps).toFixed(2) : null;
    const actSec = effAct && p.fps ? (effAct / p.fps).toFixed(2) : null;
    const ckpts = checkpointSchedule(effSteps, effSave);
    const applicableOpts = cat.optimizations.filter((o) => {
      const app = o.applicablePolicies || ["*"];
      return app.includes("*") || app.includes(v.policyId);
    });

    const optHtml = applicableOpts.map((o) => {
      const entry = variantOptEntry(v, o.id);
      const isOn = Boolean(entry);
      const conflicts = optConflictsOnVariant(v, o.id, p);
      const isDisabled = !isOn && conflicts.length > 0;
      const editableParams = (o.params || []).filter((pd) => !pd.fixed);

      const paramInputs = isOn && editableParams.length
        ? `<div class="two" style="margin-top:6px">${editableParams.map((pd) => {
            const curVal = entry.params?.[pd.key] ?? pd.default;
            if (pd.type === "bool") {
              return `<label class="check-inline"><input type="checkbox" data-opt-v="${vi}" data-opt-id="${esc(o.id)}" data-opt-k="${esc(pd.key)}" data-opt-type="bool" ${curVal ? "checked" : ""}><span>${esc(pd.label)}</span></label>`;
            }
            if (pd.type === "select") {
              return `<label class="field">${esc(pd.label)}<select data-opt-v="${vi}" data-opt-id="${esc(o.id)}" data-opt-k="${esc(pd.key)}" data-opt-type="select">${(pd.options || []).map((op) => `<option value="${esc(op)}" ${String(curVal) === String(op) ? "selected" : ""}>${esc(op)}</option>`).join("")}</select></label>`;
            }
            if (pd.type === "list_str" || pd.type === "json") {
              const txtVal = typeof curVal === "string" ? curVal : JSON.stringify(curVal);
              return `<label class="field">${esc(pd.label)}<input type="text" value="${esc(txtVal)}" data-opt-v="${vi}" data-opt-id="${esc(o.id)}" data-opt-k="${esc(pd.key)}" data-opt-type="${pd.type}"></label>`;
            }
            const inputType = pd.type === "int" || pd.type === "float" ? "number" : "text";
            const stepAttr = pd.type === "float" ? 'step="any"' : 'step="1"';
            return `<label class="field">${esc(pd.label)}<input type="${inputType}" ${stepAttr} value="${esc(curVal)}" data-opt-v="${vi}" data-opt-id="${esc(o.id)}" data-opt-k="${esc(pd.key)}" data-opt-type="${pd.type}"></label>`;
          }).join("")}</div>`
        : "";

      return `<div class="opt-card ${isOn ? "on" : ""} ${isDisabled ? "disabled" : ""}">
        <div class="between">
          <label class="check-inline">
            <input type="checkbox" data-toggle-opt="${vi}" data-opt-id="${esc(o.id)}" ${isOn ? "checked" : ""} ${isDisabled ? "disabled" : ""}>
            <strong>${esc(o.title)}</strong>
          </label>
          ${uiTag(o.stage === "both" ? "训练+推理" : o.stage === "train" ? "训练期" : "推理期", o.stage === "both" ? "purple" : "blue")}
        </div>
        <small class="tiny">${esc(o.summary)}</small>
        ${isDisabled ? `<small style="color:var(--amber)">与已启用的 ${esc(conflicts.map((c) => optTitle(c, p)).join(" / "))} 互斥</small>` : ""}
        ${o.constraints?.forceActionStepsOne && isOn ? `<small style="color:var(--teal)">已自动约束 n_action_steps = 1（ACT 时序集成必需）</small>` : ""}
        ${paramInputs}
      </div>`;
    }).join("");

    const schemaParamsHtml = (sp?.paramsSchema || []).length
      ? `<div class="three">${sp.paramsSchema.map((ps) => {
          const curVal = v.lossConfig?.[ps.key] ?? ps.default;
          if (ps.type === "bool") {
            return `<div style="display:flex;align-items:end;padding-bottom:6px"><label class="check-inline"><input type="checkbox" data-loss-v="${vi}" data-loss-k="${esc(ps.key)}" data-loss-t="bool" ${curVal ? "checked" : ""}><span>${esc(ps.label)} (<code>${esc(ps.key)}</code>)</span></label></div>`;
          }
          const st = ps.type === "float" ? 'step="any"' : 'step="1"';
          return `<label class="field">${esc(ps.label)} (<code>${esc(ps.key)}</code>)<input type="number" ${st} value="${esc(curVal)}" data-loss-v="${vi}" data-loss-k="${esc(ps.key)}" data-loss-t="${ps.type}"></label>`;
        }).join("")}</div>`
      : "";

    return `<div class="variant-card ${(v.optimizations || []).length ? "optimized" : ""}">
      <div class="between">
        <div class="row">
          <h3>${esc(v.label)}</h3>
          ${uiTag(v.policyId, "blue")}
          ${(v.optimizations || []).length ? v.optimizations.map((o) => uiTag(optTitle(o.id, p), "good")).join("") : uiTag("原生基线")}
        </div>
        <div class="row">
          ${uiBtn("cloneVariant", "克隆变体做对照", vi, "small")}
          ${uiBtn("dropVariant", "移除", vi, "small danger")}
        </div>
      </div>
      <div class="four">
        ${uiField(`variants.${vi}.variantId`, "变体唯一 ID（输出目录名）")}
        ${uiField(`variants.${vi}.label`, "展示名称")}
        ${uiNum(`variants.${vi}.batch`, "批大小 (batch_size)", 1, 65536)}
        ${uiField(`variants.${vi}.base`, "基础权重（空=从头训练）")}
      </div>
      <div class="four">
        ${uiNum(`variants.${vi}.steps`, `独立步数（空=${p.training.steps}）`, 1, 1e8, "1", true, String(p.training.steps))}
        ${uiNum(`variants.${vi}.saveFreq`, `保存间隔（空=${p.training.saveFreq}）`, 0, 1e8, "1", true, String(p.training.saveFreq))}
        ${uiNum(`variants.${vi}.chunkSize`, `动作分块 (${sp?.chunkSizeKey || "chunk_size"})`, 1, 4096, "1", true)}
        ${v.policyId === "vqbet" ? `<p class="help">VQ-BeT 由策略内部决定执行步数。</p>` : uiNum(`variants.${vi}.nActionSteps`, "每次执行步数 (n_action_steps)", 1, 4096, "1", true)}
      </div>
      <div class="detailrow">
        ${chunkSec ? uiTag(`预测窗口: ${effChunk} 步 ≈ ${chunkSec} s @ ${p.fps}Hz`) : ""}
        ${actSec ? uiTag(`执行步长: ${effAct} 步 ≈ ${actSec} s`) : ""}
        ${uiTag(`总样本量: ${(effSteps * v.batch).toLocaleString()} samples`)}
        ${uiTag(`检查点预览: ${ckpts.map((s) => formatStepShort(s)).join(" → ")}`, "blue")}
        ${sp?.lossHint ? uiTag(`Loss: ${sp.lossHint}`) : ""}
      </div>
      <div>
        <div class="between" style="margin-bottom:8px">
          <strong style="font-size:13px">确定性优化插件（已按策略过滤 · 自动防冲突）</strong>
          <small class="tiny">来源：huggingface/lerobot & Physical-Intelligence/openpi 官方已核验机制</small>
        </div>
        <div class="opt-grid">${optHtml}</div>
      </div>
      <details>
        <summary>优化器、学习率、Loss 专属超参、视角映射与高级透传</summary>
        <div class="stack">
          <div class="four">
            ${uiSelect(`variants.${vi}.optimizerType`, "优化器", [
              { value: "", label: "策略默认" },
              { value: "adamw", label: "AdamW" },
              { value: "adam", label: "Adam" },
              { value: "sgd", label: "SGD" },
              { value: "xvla-adamw", label: "XVLA AdamW" },
            ])}
            ${uiField(`variants.${vi}.lr`, "学习率 (LR)", "number", 'step="any" data-nullable="true"', "如 0.000025")}
            ${uiField(`variants.${vi}.weightDecay`, "权重衰减 (weight_decay)", "number", 'step="any" data-nullable="true"')}
            ${uiField(`variants.${vi}.gradClipNorm`, "梯度裁剪 (grad_clip_norm)", "number", 'step="any" data-nullable="true"')}
          </div>
          <div class="two">
            ${uiSelect(`variants.${vi}.schedulerType`, "学习率调度器", [{value:"",label:"跟随优化器预设"}, "constant_with_warmup","cosine_annealing_with_warmup","cosine_decay_with_warmup","diffuser"])}
            <div style="display:flex;align-items:end;padding-bottom:6px"><small class="tiny">输出目录：<code>runs/${esc(p.run)}/${esc(p.hardware)}/${esc(p.deviceId)}/${esc(v.variantId)}</code></small></div>
          </div>
          ${schemaParamsHtml}
          <div class="two">
            ${uiField(`variants.${vi}.renameMap`, "本变体视角重映射 (rename_map JSON)", "json")}
            ${uiField(`variants.${vi}.params`, "额外训练 --policy.* 参数 JSON", "json")}
          </div>
          <div class="two">
            ${uiField(`variants.${vi}.runtime.pythonBin`, "本变体独立 Python 路径（空=继承全局）", "text", "", "例如 /path/to/pi05-env/bin/python")}
            ${uiField(`variants.${vi}.runtime.extraPath`, "本变体附加 PATH（空=继承全局）", "text", "", "例如 /path/to/rerun/bin")}
          </div>
          ${uiField(`variants.${vi}.rolloutParams`, "额外推理 rollout 参数 JSON（不可覆盖受管字段）", "json")}
        </div>
      </details>
    </div>`;
  }).join("");

  return uiHeading(
    "03 · 模型变体、训练超参与确定性优化",
    "支持同一模型创建多个对照变体（如 π0.5 原生 vs π0.5 + RTC-Guided vs π0.5 + T-RTC vs π0.5 + LoRA），共享数据与 Checkpoint 节点。",
    uiBtn("jump", "查看运行清单 →", "3", "primary")
  ) + `<div class="stack">
    ${uiPanel("一键构建对照实验矩阵", `
      <p style="margin-bottom:10px">快速生成严格控制变量的消融或跨家族对比组合（可在此基础上继续增删或细调任意参数）：</p>
      <div class="row">
        ${uiBtn("preset", "π0.5 主线全套优化对照 (冻结视觉 / Expert / LoRA+EMA / 相对动作+MEM)", "pi05_full_opt_suite", "primary")}
        ${uiBtn("preset", "π0.5 原生 vs RTC-Guided vs T-RTC vs LoRA", "pi05_rtc_ablation")}
        ${uiBtn("preset", "ACT 原生 vs 时序集成 vs 图像增强", "act_te_ablation")}
        ${uiBtn("preset", "多家族全景基准 (ACT / Diffusion-DDIM / SmolVLA / π0.5 / T-RTC)", "multi_family_bench")}
      </div>
    `)}
    ${uiPanel("模型库（点击追加为新实验变体，同一模型可多次添加）", `
      <div class="models">${policyCards}</div>
      <div class="line row">
        <label class="field" style="flex:1;min-width:180px">
          <span class="tiny">快速添加第三方已注册 LeRobot 策略（或前往“07 扩展与参考”注册完整模板）</span>
          <input id="extraPolicy" placeholder="输入策略标识，例如 my_vla_policy">
        </label>
        ${uiBtn("addCustomPolicyVariant", "＋ 追加为新变体")}
      </div>
    `, uiTag(`${p.variants.length} 个变体`, "good"))}
    ${uiPanel("共享训练日程与 Checkpoint 对比计划", `
      <div class="four">
        ${uiNum("training.steps", "全局训练总步数 (steps)", 1, 1e8)}
        ${uiNum("training.saveFreq", "Checkpoint 保存间隔 (save_freq)", 0, 1e8)}
        ${uiNum("training.logFreq", "Loss 日志频率 (log_freq)", 1, 1e6)}
        ${uiNum("training.evalFreq", "离线验证间隔 (0=关闭)", 0, 1e8)}
      </div>
      <div class="four fields">
        ${uiNum("training.seed", "随机种子 (seed)", 0, 2147483647)}
        ${uiSelect("training.device", "训练/推理设备", ["cuda", "cpu", "mps"])}
        ${uiNum("training.duration", "单次部署上限 · 秒", 1, 3600)}
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("training.resume", "断点续训 (--resume=true)", "checkbox")}</div>
      </div>
      <div class="two fields">
        ${uiNum("training.evalSplit", "留出验证集比例（验证开启时生效）", 0.0001, 0.9999, "any")}
        <p class="help">离线验证使用 <code>eval_steps</code> 和 <code>dataset.eval_split</code>。请预留足够的独立回合，真机成功率需另行记录。续训前会核对原设备、数据及训练配置。</p>
      </div>
      <div class="detailrow">
        <span class="tiny">计划节点预览（最多 16 个，保留终点，可按实际步数核验其他节点）</span>
        ${globalSchedule.map((s) => uiTag(`${formatStepShort(s)} (${formatStepId(s,p.training.steps)})`, "blue")).join("")}
      </div>
    `)}
    ${uiPanel("通用推理交互、安全回位与可视化设置（适用于全部本体与策略）", `
      <div class="three">
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("rollout.interactive", "交互模式 (--interactive=true，待 /start 后运动)", "checkbox")}</div>
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("rollout.returnToInitialPosition", "结束后自动回位 (--return_to_initial_position=true)", "checkbox")}</div>
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("rollout.displayData", "开启实时可视化 (--display_data=true)", "checkbox")}</div>
      </div>
      <div class="three fields">
        ${uiSelect("rollout.displayMode", "可视化前端 (display_mode)", [
          { value: "rerun", label: "Rerun（推荐本地/转发）" },
          { value: "foxglove", label: "Foxglove (WebSocket)" },
        ])}
        ${uiNum("rollout.displayPort", "可视化端口 (display_port)", 1, 65535)}
        ${uiNum("rollout.interpolationMultiplier", "全局动作插值倍数（1=关闭，2=双倍平滑）", 1, 8)}
      </div>
      <p class="help">若某变体同时启用了「π0.5 推理快采样与 2× 插值」插件，则以该插件内的插值倍数为准，避免重复参数冲突。</p>
    `)}
    ${uiPanel("实验变体与优化编排队列", `<div class="stack">${variantCards}</div>`, uiTag(`按顺序独立输出权重`))}
    ${studioPi05MergePanel()}
    ${p.variants.some((v) => v.policyId === "pi0_fast") ? `<div class="warning"><b>π0-FAST 审核提醒：</b>FAST 分词器涉及仓库自定义代码，执行训练或部署前需核对实现并显式传入 <code>--reviewed-fast</code>。</div>` : ""}
  </div>`;
}

/* ---------- 04: Run Checklist & Script Generation ---------- */

function stepsView() {
  const p = STATE.plan;
  const hw = currentRobot(p);
  const errs = validatePlan(p);
  const pyName = `RF_${slug(p.run)}_${slug(p.hardware)}_${slug(p.deviceId)}.py`;
  const confirmToken = "本次核对码";
  const ckptOptions = ["last", ...new Set(p.variants.flatMap((v) => checkpointSchedule(effectiveVariantSteps(v, p), effectiveVariantSaveFreq(v, p))).map(String))];
  if (!ckptOptions.includes(String(STATE.selectedCheckpoint))) {
    STATE.selectedCheckpoint = "last";
  }

  const rows = [
    ["环境与 Ubuntu 深度巡检", "doctor", "检查 Python、LeRobot、11 项 CLI 及 Ubuntu 串口/相机/CAN/CUDA/磁盘。"],
    ["生成 Ubuntu 适配脚本", "ubuntu-setup --out ubuntu_env", "导出 LF 换行的安装脚本、udev 持久规则与 SocketCAN 启动脚本。"],
    ["串口发现", "find-port", "辅助确认物理串口。"],
    ["相机发现", "find-cameras", "辅助确认 V4L2 / RealSense 设备标识。"],
    ["只读设备与标定核对", "identity", "查看缺失的角色编号、SO 标定文件及本次确认码，核对物理标签和接线。"],
    ["标定从臂", "calibrate-robot", "按厂商规程独立标定从臂（需加 --execute --confirm-device）。"],
  ];
  if (hw.teacher) {
    rows.push(
      ["标定主臂", "calibrate-teacher", "隔离保存主臂标定文件。"],
      ["遥操作联调", "teleop", "核对各关节方向、限位、夹爪与多视角实时画面。"],
      ["采集演示数据", "record", `采集 ${p.episodes} 回合，单回合 ${p.collection.episodeTimeS}s，默认关闭 Hub 上传。`]
    );
  }
  rows.push(
    ["Rerun 回合可视化", "viz --episode 0", "本地回看多路相机与关节动作曲线是否同步。"],
    ["完整数据体检", "check", "核对统计量、逐帧数据、时间戳与图像。check --metadata-only 只做快速预览。"],
    ["登记已有数据来源", "bind-data", "只在人工确认原设备和标定后登记，改变数据内容会使凭据失效。"],
    ["数据标注 / 清洗 / 补统计", "edit-data --op recompute_stats", "可选 modify_tasks / delete_episodes / split / merge / remove_features / convert_video。"],
    ["真机轨迹回放验证", "replay --episode 0", "仅在硬件与数据字段完全匹配后执行。"]
  );
  for (const v of p.variants) {
    const optTxt = (v.optimizations || []).map((o) => optTitle(o.id, p)).join(" + ") || "原生基线";
    rows.push([`训练 · ${v.label}`, `train --variant ${v.variantId}`, `策略 ${v.policyId} · ${optTxt} · 输出 runs/.../${v.variantId}`]);
  }
  if (p.variants.length > 1) {
    rows.push(["顺序批量训练全部变体", "train --all", "逐个独立校验并按序训练，任一失败立即停止。"]);
  }
  const ckptArg = STATE.selectedCheckpoint === "last" ? "" : ` --checkpoint ${STATE.selectedCheckpoint}`;
  for (const v of p.variants) {
    if (!isScheduled(v, STATE.selectedCheckpoint, p)) {
      rows.push([`跳过 · ${v.label}`, "—", "此变体未计划保存该步，请改选检查点。"]);
      continue;
    }
    const stepName = formatStepId(STATE.selectedCheckpoint, effectiveVariantSteps(v,p));
    const remote = variantHasOpt(v, "remote_server");
    rows.push([`离线核验 · ${v.label}`, `verify --variant ${v.variantId}${ckptArg}`, `检查 ${stepName} 权重、处理器与训练来源。`]);
    if (remote) {
      rows.push([`远程策略配置 · ${v.label}`, `policy-server --variant ${v.variantId}${ckptArg}${ckptArg ? " --out server_"+v.variantId : ""}`, "导出 JSON。请核对数值步、监听地址及模型路径，单独启动上游服务。"]);
    }
    rows.push([`部署评测 · ${v.label}`, `rollout --variant ${v.variantId}${ckptArg}`, remote
      ? "执行前核对服务端标识并追加 --expected-artifact 和实际值。"
      : `计划检查点 ${stepName}。实机前核对夹爪、限位和急停。`]);
  }

  return uiHeading(
    "04 · 运行清单与独立脚本导出",
    "既可在 Studio 联机模式一键启动训练并实时看 Loss/GPU，也可导出自包含独立 Python 运行器（UTF-8 + LF）拷到任意 Ubuntu 机器执行。",
    uiBtn("json", "导出方案 JSON") + uiBtn("python", "导出独立 Python ↓", "", "primary")
  ) + `<div class="stack">
    ${studioTrainConsolePanel()}
    ${errs.length ? `<div class="error"><b>导出前需修正以下配置问题：</b>${esc(errs.join("；"))}</div>` : `<div class="tip"><b>方案格式通过。</b>共 ${p.variants.length} 个变体满足导出规范。实机和训练命令默认仅预览。检查命令会直接读取本地文件，<code>--out</code> 会写出配置。</div>`}
    ${(rigRoles(p).some(x=>x.missing) || (["so101","so100","bi_so"].includes(p.hardware) && !p.calibrationDigest)) ?
        `<div class="warning"><b>当前可离线规划，实机前仍需核对。</b> ${rigRoles(p).some(x=>x.missing) ? "请在 01 展开设备身份，填写对应角色的序列号或使用稳定的 by-id 串口路径。" : ""}
        ${["so101","so100","bi_so"].includes(p.hardware) && !p.calibrationDigest ? "标定后用 identity 获取从臂摘要并填回 01。" : ""}</div>` : ""}
    ${uiPanel("快速启动与安全确认令牌", `
      <div class="two">
        <div>
          <pre>python3 ${esc(pyName)} doctor
python3 ${esc(pyName)} plan
python3 ${esc(pyName)} identity
python3 ${esc(pyName)} check</pre>
          <p class="help">核对接线、标定、工作区与急停后，使用 <code>--execute --confirm-device ${esc(confirmToken)}</code>。将“本次核对码”换成 <code>identity</code> 输出的 confirm_device。换配置后须重新核对。</p>
        </div>
        <div>
          <label class="field">预览部署目标 Checkpoint 步数（支持多步数对比评测）
            <select data-special="selectedCheckpoint">
              ${ckptOptions.map((c) => `<option value="${esc(c)}" ${String(STATE.selectedCheckpoint) === String(c) ? "selected" : ""}>${c === "last" ? "last（最新检查点）" : `${formatStepShort(c)} 步（${c}）`}</option>`).join("")}
            </select>
          </label>
          <p class="help">可用 <code>--checkpoint 10000</code> 指定已保存的其他步数。导入额外注册表用 <code>--registry my_ext.json</code>。</p>
        </div>
      </div>
    `)}
    ${uiPanel("分阶段执行清单", `
      <div class="tablebox"><table>
        <thead><tr><th>阶段 / 变体</th><th>运行参数（接在 <code>python3 ${esc(pyName)}</code> 后）</th><th>行为说明</th></tr></thead>
        <tbody>${rows.map(([t, cmd, desc]) => `<tr><td><b>${esc(t)}</b></td><td><code>${esc(cmd)}</code></td><td>${esc(desc)}</td></tr>`).join("")}</tbody>
      </table></div>
    `)}
  </div>`;
}

/* ---------- 05: Ubuntu Adaptation & Deployment Center ---------- */

function ubuntuView() {
  const p = STATE.plan;
  const hw = currentRobot(p);
  const extras = requiredExtras(p);
  const files = buildUbuntuFiles(p);
  const tabs = [
    ["ubuntu_setup.sh", "环境与依赖安装脚本"],
    ["99-robotflow.rules", "udev 持久设备规则"],
    ["can_setup.sh", "SocketCAN / CAN FD 启动"],
    ["ubuntu_preflight.sh", "只读系统预检脚本"],
  ];
  const curContent = files[STATE.ubuntuScriptTab] || files["ubuntu_setup.sh"];
  const upstreamReasons = planNeedsUpstreamLerobot(p);
  const seeedMismatchWarn = p.ubuntu.lerobotSource === "seeed_pinned" && upstreamReasons.length > 0;

  return uiHeading(
    "05 · Ubuntu 适配与现场部署中心",
    "针对 Ubuntu 22.04 / 24.04 实机常见痛点（串口与相机重启串号、USB 低延迟、SocketCAN FD、FFmpeg 编码与精准依赖组），一键生成 LF 换行脚本。",
    uiBtn("dlUbuntuScript", `下载 ${STATE.ubuntuScriptTab} ↓`, STATE.ubuntuScriptTab, "primary")
  ) + `<div class="stack">
    ${seeedMismatchWarn ? `<div class="warning"><b>版本兼容性提醒：</b>当前方案包含上游特性（${esc(upstreamReasons.join("、"))}），但源码源已锁定为 Seeed 0.7.1，旧提交可能不支持相关 extras 或 CLI 参数；建议切回“自动匹配”或“Hugging Face 上游锁定版”。</div>` : ""}
    ${uiPanel("Ubuntu 系统参数调控", `
      <div class="four">
        ${uiSelect("ubuntu.distro", "Ubuntu 发行版", [
          { value: "22.04", label: "Ubuntu 22.04 LTS (Jammy)" },
          { value: "24.04", label: "Ubuntu 24.04 LTS (Noble)" },
        ])}
        ${uiSelect("ubuntu.lerobotSource", "LeRobot 仓库源", [
          { value: "auto", label: `自动匹配（当前→${upstreamReasons.length ? "HF 上游" : "Seeed 0.7.1"}）` },
          { value: "huggingface_main", label: "huggingface/lerobot（RTC/PEFT/GR00T）" },
          { value: "seeed_pinned", label: "Seeed 0.7.1 课程锁定版" },
        ])}
        ${uiSelect("ubuntu.videoBackend", "视频解码后端", ["pyav", "torchcodec"])}
        ${uiSelect("ubuntu.vcodec", "采集/转换视频编码器", ["libsvtav1", "h264", "hevc"])}
      </div>
      <div class="four fields">
        ${uiNum("ubuntu.canBitrate", "CAN 仲裁速率 (bps)", 10000, 5000000)}
        ${uiNum("ubuntu.canDbitrate", "CAN FD 数据速率 (bps)", 10000, 12000000)}
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("ubuntu.canFd", `启用 CAN FD${hw.canPreset === "classic" ? "（当前硬件强制经典 CAN）" : ""}`, "checkbox")}</div>
        <div style="display:flex;align-items:end;padding-bottom:6px">${uiField("ubuntu.usbLowLatency", "生成 USB 1ms 低延迟规则", "checkbox")}</div>
      </div>
      <div class="detailrow section">
        <span class="tiny">根据当前硬件、相机、策略与优化自动汇总的 LeRobot extras：</span>
        ${extras.map((ex) => uiTag(ex, "good")).join("")}
      </div>
    `)}
    ${uiPanel("Ubuntu 脚本与规则实时预览（全部强制 UTF-8 + LF）", `
      <div class="between" style="margin-bottom:10px">
        <div class="tabs">${tabs.map(([fname, label]) =>
          uiBtn("ubuntuTab", `${label} (${fname})`, fname, `pill ${STATE.ubuntuScriptTab === fname ? "active" : ""}`, `aria-pressed="${STATE.ubuntuScriptTab === fname}"`)
        ).join("")}</div>
        <div class="row">
          ${uiBtn("dlUbuntuScript", "下载当前文件 ↓", STATE.ubuntuScriptTab, "small primary")}
          ${uiBtn("dlUbuntuScript", "下载预检脚本", "ubuntu_preflight.sh", "small")}
        </div>
      </div>
      <p class="help">安装脚本固定完整提交号。先核对 udev 序列号占位符。只有 CAN 本体会生成总线设置，脚本默认检查，停机并确认接口后才使用 <code>bash can_setup.sh --apply</code>。</p>
      <pre>${esc(curContent)}</pre>
    `)}
    ${uiPanel("Ubuntu 实机高频避坑清单", `
      <div class="two">
        <div class="tip"><b>1. 多相机 USB 带宽与防串号</b><br>运行 <code>lsusb -t</code> 查看 USB Root Hub 分布，将多路相机尽量插到不同物理控制器上；始终使用 <code>/dev/v4l/by-id/...</code> 或上方生成的 <code>/dev/robotflow/cam_*</code> 符号链接，避免重启后 <code>video0/2</code> 错乱。</div>
        <div class="tip"><b>2. 无头 SSH / Rerun 远程查看</b><br>在无显示器的工控机或 GPU 服务器上运行，请在“02 数据与标注”关闭 <code>displayData</code>；需要 Rerun 远程看波形时使用 <code>ssh -L 9876:127.0.0.1:9876 user@ubuntu-host</code> 本地端口转发。</div>
      </div>
    `)}
  </div>`;
}

/* ---------- 06: Multi-Dimensional Evaluation & Visual Comparison ---------- */

function compareView() {
  const p = STATE.plan;
  const showDemo = STATE.compareSource === "demo";
  const results = (p.results || []).filter(r => !!r.isDemo === showDemo);
  const logs = (p.trainingLogs || []).filter(r => !!r.isDemo === showDemo);
  const protocols = ["ALL", ...new Set(results.map((r) => r.protocol).filter(Boolean))];
  if (!protocols.includes(STATE.compareProtocolFilter)) {
    STATE.compareProtocolFilter = "ALL";
  }
  const stepsList = ["ALL", ...[...new Set(results.map((r) => String(r.checkpointStep)))].sort((a, b) => Number(a) - Number(b))];
  if (!stepsList.includes(String(STATE.compareStepFilter))) {
    STATE.compareStepFilter = "ALL";
  }

  const filteredResults = results.filter((r) => {
    if (STATE.compareProtocolFilter !== "ALL" && r.protocol !== STATE.compareProtocolFilter) return false;
    return true;
  });

  const bestRec = trialGroups(filteredResults).reduce((best, rows) => {
    const r = rows[0], rate = poolMetric(rows,"success_rate") / 100;
    if (!best || rate > best.rate) return { label: `${r.variantLabel || r.variantId} (${formatStepShort(r.checkpointStep)})`, rate };
    return best;
  }, null);

  const uniqueVariants = new Set(filteredResults.map((r) => r.variantId));
  const uniqueSteps = new Set(filteredResults.map((r) => String(r.checkpointStep)));

  const kpiStrip = `<div class="metrics-grid">
    <div class="kpi"><small>对照评测记录</small><b>${filteredResults.length} 组</b></div>
    <div class="kpi"><small>参与对比变体</small><b>${uniqueVariants.size} 个</b></div>
    <div class="kpi"><small>覆盖训练步数节点</small><b>${uniqueSteps.size} 个</b></div>
    <div class="kpi"><small>单组最高成功率</small><b style="font-size:16px">${bestRec ? `${(bestRec.rate * 100).toFixed(1)}% · ${esc(bestRec.label)}` : "—"}</b></div>
  </div>`;

  const demoBanner = results.some((r) => r.isDemo) || logs.some((l) => l.isDemo)
    ? `<div class="demo-banner">
        <span><b>演示样例数据已载入：</b>当前只显示演示数据。切回实测即可查看你的记录。</span>
        ${uiBtn("clearDemo", "清空演示数据", "", "small")}
      </div>`
    : "";

  const chartTabs = [
    ["scaling", "① 同模型多步数演化曲线"],
    ["stepbar", "② 同训练步数多模型对比"],
    ["ablation", "③ 原生 vs 优化消融增量"],
    ["loss", "④ 训练 Loss 曲线导入对比"],
  ];

  let activeChartHtml = "";
  if (STATE.compareTab === "scaling") {
    activeChartHtml = renderStepScalingChart(filteredResults, STATE.compareMetric);
  } else if (STATE.compareTab === "stepbar") {
    activeChartHtml = renderStepBarChart(filteredResults, STATE.compareStepFilter, STATE.compareMetric);
  } else if (STATE.compareTab === "ablation") {
    activeChartHtml = renderAblationDiffTable(filteredResults);
  } else {
    activeChartHtml = renderLossCurveChart(logs);
  }

  const allScheduledSteps = [...new Set(p.variants.flatMap((v) => checkpointSchedule(effectiveVariantSteps(v, p), effectiveVariantSaveFreq(v, p))))];
  const datalistHtml = `<datalist id="ckptStepsList">${allScheduledSteps.map((s) => `<option value="${s}">`).join("")}<option value="last"></datalist>`;

  const tableRows = filteredResults.map((r, idx) => {
    const realIdx = p.results.indexOf(r);
    const rate = r.trials > 0 ? ((100 * r.success) / r.trials).toFixed(1) + "%" : "—";
    const optsBadge = (r.optTags || []).length
      ? r.optTags.map((t) => uiTag(optTitle(t, p), "good")).join(" ")
      : uiTag("原生");
    return `<tr>
      <td><b>${esc(r.variantLabel || r.variantId)}</b>${r.isDemo ? ` ${uiTag("演示", "purple")}` : ""}<small>${esc(r.policyId)} · ${optsBadge}</small></td>
      <td><code>${esc(formatStepShort(r.checkpointStep))}</code><small>${esc(r.protocol)} · ${esc(r.deviceId)} · ${esc(r.calibration)}</small></td>
      <td><b>${rate}</b><small>${r.success}/${r.trials}${r.selectAccuracy != null ? ` · 选对 ${r.selectAccuracy}%` : ""}</small></td>
      <td>${r.interventions ?? "—"}<small>${r.smoothnessScore != null ? `平滑 ${r.smoothnessScore}/5` : ""}</small></td>
      <td>${r.delayP95 ?? r.delay ?? "—"}<small>${r.delayP50 != null ? `P50 ${r.delayP50}ms` : ""}</small></td>
      <td>${(r.failureTags || []).map((t) => uiTag(t, "warn")).join(" ") || "—"}<small>${esc(r.notes || "")}</small></td>
      <td>${uiBtn("dropResult", "删除", realIdx, "small danger")}</td>
    </tr>`;
  }).join("");

  const condGroup = new Set(filteredResults.map((r) => JSON.stringify([r.protocol, r.run, r.hardware, r.deviceId, r.task, r.dataset, r.calibration, r.fps, r.cameras, normalizeResultContext(r.setup)])));

  return uiHeading(
    "06 · 真机推理评测与多维度可视化对比中心",
    "支持按键式交互部署与试跑快捷记分，并按同协议汇总步数扩展曲线、变体对比柱状图、消融增量表与 Loss 收敛曲线。",
    uiBtn("loadDemo", "试用演示对照数据", "", "small") +
    uiBtn("importTrainLog", "导入训练日志", "", "small") +
    uiBtn("csv", "导出 CSV ↓", "", "primary")
  ) + `<div class="stack">
    ${studioRolloutDeck()}
    <div class="between">
      <label class="field">对比数据来源
        <select data-special="compareSource">
          <option value="real" ${!showDemo ? "selected" : ""}>实测与导入日志</option>
          <option value="demo" ${showDemo ? "selected" : ""}>演示样例</option>
        </select>
      </label>
      <p class="help">图表和 CSV 分开处理实测与演示。CSV 导出所选来源的全部协议。</p>
    </div>
    ${demoBanner}
    ${kpiStrip}
    ${uiPanel("可视化对比看板（纯离线 SVG，零外网依赖）", `
      <div class="between" style="margin-bottom:12px">
        <div class="tabs">${chartTabs.map(([id, label]) =>
          uiBtn("compareTab", label, id, `pill ${STATE.compareTab === id ? "active" : ""}`, `aria-pressed="${STATE.compareTab === id}"`)
        ).join("")}</div>
        <div class="row">
          ${STATE.compareTab === "scaling" || STATE.compareTab === "stepbar" ? `
            <select data-special="compareMetric" style="width:auto;min-height:32px;padding:4px 10px">
              <option value="success_rate" ${STATE.compareMetric === "success_rate" ? "selected" : ""}>指标：成功率 (%)</option>
              <option value="delayP95" ${STATE.compareMetric === "delayP95" ? "selected" : ""}>指标：各批 P95 延迟均值 (ms)</option>
              <option value="interventions" ${STATE.compareMetric === "interventions" ? "selected" : ""}>指标：每百次试验接管数</option>
              <option value="selectAccuracy" ${STATE.compareMetric === "selectAccuracy" ? "selected" : ""}>指标：语言指令选对率 (%)</option>
              <option value="smoothnessScore" ${STATE.compareMetric === "smoothnessScore" ? "selected" : ""}>指标：轨迹平滑度 (1-5)</option>
            </select>` : ""}
          ${STATE.compareTab === "stepbar" ? `
            <select data-special="compareStepFilter" style="width:auto;min-height:32px;padding:4px 10px">
              ${stepsList.map((s) => `<option value="${esc(s)}" ${String(STATE.compareStepFilter) === String(s) ? "selected" : ""}>${s === "ALL" ? "全部训练步数" : `仅 ${formatStepShort(s)} 步`}</option>`).join("")}
            </select>` : ""}
          <select data-special="compareProtocolFilter" style="width:auto;min-height:32px;padding:4px 10px">
            ${protocols.map((pr) => `<option value="${esc(pr)}" ${STATE.compareProtocolFilter === pr ? "selected" : ""}>${pr === "ALL" ? "全部测试协议" : `协议 · ${esc(pr)}`}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="chart-card">${activeChartHtml}</div>
      <p class="help">相同条件、变体和步数按总成功次数除以总试验次数。接管数按每百次试验折算。其余指标按有值批次取平均，各批 P95 的均值不能作为总体 P95。消融仅匹配数字步数与唯一基线。</p>
    `)}
    ${uiPanel("录入一组实机评测结果", `
      ${datalistHtml}
      <div class="four">
        <label class="field">实验变体
          <select id="res-variant">${p.variants.map((v) => `<option value="${esc(v.variantId)}">${esc(v.label)} (${esc(v.variantId)})</option>`).join("")}</select>
        </label>
        <label class="field">训练步数 / Checkpoint<input id="res-step" list="ckptStepsList" value="${esc(allScheduledSteps[0] || "last")}" placeholder="如 10000 或 last"></label>
        <label class="field">测试协议编号<input id="res-protocol" value="pick_20_unseen"></label>
        <label class="field">总试验次数<input id="res-trials" type="number" min="1" value="20"></label>
      </div>
      <div class="four fields">
        <label class="field">成功次数<input id="res-success" type="number" min="0" placeholder="如 16"></label>
        <label class="field">语言指令选对率 %（VLA）<input id="res-selectAcc" type="number" min="0" max="100" step="any" placeholder="可选"></label>
        <label class="field">人工接管次数<input id="res-interventions" type="number" min="0" value="0"></label>
        <label class="field">轨迹平滑度 1~5（RTC 专项）<input id="res-smooth" type="number" min="1" max="5" step="0.1" placeholder="可选"></label>
      </div>
      <div class="four fields">
        <label class="field">平均成功耗时 · s<input id="res-time" type="number" min="0" step="any" placeholder="可选"></label>
        <label class="field">推理延迟 P50 · ms<input id="res-p50" type="number" min="0" step="any" placeholder="可选"></label>
        <label class="field">推理延迟 P95 · ms<input id="res-p95" type="number" min="0" step="any" placeholder="可选"></label>
        <label class="field">备注<input id="res-notes" placeholder="场景光照、摆位或异常说明"></label>
      </div>
      <div class="fields">
        <span class="tiny">失败原因标签（可多选，用于统计高频失败模式）：</span>
        <div class="detailrow">
          ${FAILURE_TAG_PRESETS.map((t) => `<label class="check-inline"><input type="checkbox" class="res-ftag" value="${esc(t)}"><span>${esc(t)}</span></label>`).join("")}
        </div>
      </div>
      <div class="between section">
        <p>建议在相同摆位、相同测试协议下对多个步数与变体进行交叉评测。</p>
        ${uiBtn("addResult", "＋ 记入评测对比", "", "primary")}
      </div>
    `)}
    ${uiPanel("当前评测明细", `
      ${condGroup.size > 1 ? `<div class="warning" style="margin-bottom:10px">当前明细包含不同设备、协议或数据条件，横向对比时请使用上方协议筛选。</div>` : ""}
      ${filteredResults.length ? `<div class="tablebox"><table><thead><tr><th>变体 / 优化</th><th>步数 / 协议</th><th>成功率</th><th>接管 / 平滑</th><th>延迟 ms</th><th>失败标签 / 备注</th><th>操作</th></tr></thead><tbody>${tableRows}</tbody></table></div>` : `<div class="empty">当前来源和协议暂无记录。可先点击右上角“试用演示对照数据”预览图表，或直接录入实测数据。</div>`}
    `, uiTag(`${filteredResults.length} 条`))}
    ${uiPanel("失败模式频次分布", renderFailureBreakdown(filteredResults), uiTag("数据补采依据", "warn"))}
  </div>`;
}

/* ---------- 07: Extensible Registry Manager & GitHub References ---------- */

function registryView() {
  const p = STATE.plan;
  const cat = effectiveCatalog(p);
  const cc = p.customCatalog;

  let editorBody = "";
  if (STATE.registryTab === "hardware") {
    editorBody = `<div class="stack">
      <div class="three">
        <label class="field">硬件唯一键 (key)<input id="reg-hw-key" placeholder="如 ur5e_lab"></label>
        <label class="field">显示名称<input id="reg-hw-title" placeholder="如 UR5e 工业机械臂"></label>
        <label class="field">类别<select id="reg-hw-cat"><option>单臂</option><option>双臂</option><option>移动操作</option><option>工业与人形</option><option>自定义</option></select></label>
      </div>
      <div class="four">
        <label class="field">LeRobot 驱动名 (robot.type)<input id="reg-hw-robot" placeholder="如 ur5e_follower"></label>
        <label class="field">遥操插件名（可留空）<input id="reg-hw-teacher" placeholder="如 spacemouse_teleop"></label>
        <label class="field">总线类型<select id="reg-hw-bus"><option value="serial">serial</option><option value="can">can</option><option value="ethernet">ethernet</option><option value="ros2">ros2</option><option value="custom">custom</option></select></label>
        <label class="field">pip extra 依赖名（可空）<input id="reg-hw-driver" placeholder="如 feetech"></label>
      </div>
      <div class="three">
        <label class="field">动作空间<input id="reg-hw-space" value="joint_position"></label>
        <label class="field">物理单位<input id="reg-hw-unit" value="rad"></label>
        <label class="field">末端定义<input id="reg-hw-tool" value="gripper_position"></label>
      </div>
      <div class="two">
        <label class="field">状态字段列表（逗号分隔）<input id="reg-hw-state" value="j1.pos, j2.pos, j3.pos, j4.pos, j5.pos, j6.pos, gripper.pos"></label>
        <label class="field">动作字段列表（逗号分隔）<input id="reg-hw-action" value="j1.pos, j2.pos, j3.pos, j4.pos, j5.pos, j6.pos, gripper.pos"></label>
      </div>
      <div class="between">
        <span class="tiny">保存后立即出现在“01 硬件与环境”，并可随扩展包 JSON 导出给命令行 <code>--registry</code> 复用。</span>
        ${uiBtn("saveCustomHw", "＋ 保存到硬件注册表", "", "primary")}
      </div>
      ${cc.hardware.length ? `<div class="tablebox"><table><thead><tr><th>键</th><th>名称</th><th>驱动</th><th>维度</th><th></th></tr></thead><tbody>${cc.hardware.map((h, i) => `<tr><td><code>${esc(h.key)}</code></td><td>${esc(h.title)}</td><td><code>${esc(h.robot)}</code></td><td>${h.state?.length || 0}/${h.action?.length || 0}</td><td>${uiBtn("delCustomHw", "移除", i, "small danger")}</td></tr>`).join("")}</tbody></table></div>` : `<p class="help">尚未添加自定义硬件模板（当前内置 ${BASE_CATALOG.hardware.length} 套硬件）。</p>`}
    </div>`;
  } else if (STATE.registryTab === "policies") {
    editorBody = `<div class="stack">
      <div class="three">
        <label class="field">策略唯一标识 (policy.type)<input id="reg-pol-id" placeholder="如 openvla_oft"></label>
        <label class="field">显示名称<input id="reg-pol-title" placeholder="如 OpenVLA-OFT"></label>
        <label class="field">家族<select id="reg-pol-fam"><option value="vla">视觉语言动作 (VLA)</option><option value="imitation">模仿学习</option></select></label>
      </div>
      <div class="four">
        <label class="field">默认预训练权重（可空）<input id="reg-pol-base" placeholder="如 moojink/openvla-7b-oft"></label>
        <label class="field">默认 Batch<input id="reg-pol-batch" type="number" min="1" value="4"></label>
        <label class="field">统计量要求<select id="reg-pol-stats"><option value="mean,std">mean / std</option><option value="min,max">min / max</option><option value="q01,q99">q01 / q99</option></select></label>
        <label class="field">默认分块长度<input id="reg-pol-chunk" type="number" min="1" value="16"></label>
      </div>
      <div class="between">
        <label class="check-inline"><input type="checkbox" id="reg-pol-lang" checked><span>需要语言任务字段 (task / task_index)</span></label>
        ${uiBtn("saveCustomPol", "＋ 保存到策略注册表", "", "primary")}
      </div>
      ${cc.policies.length ? `<div class="tablebox"><table><thead><tr><th>标识</th><th>名称</th><th>默认权重</th><th>统计</th><th></th></tr></thead><tbody>${cc.policies.map((m, i) => `<tr><td><code>${esc(m.id)}</code></td><td>${esc(m.title)}</td><td><code>${esc(m.base || "从头训练")}</code></td><td>${(m.stats || []).join("/")}</td><td>${uiBtn("delCustomPol", "移除", i, "small danger")}</td></tr>`).join("")}</tbody></table></div>` : `<p class="help">尚未添加自定义策略模板（当前内置 ${BASE_CATALOG.policies.length} 种策略）。</p>`}
    </div>`;
  } else {
    editorBody = `<div class="stack">
      <div class="three">
        <label class="field">优化插件 ID<input id="reg-opt-id" placeholder="如 ema_weights"></label>
        <label class="field">显示名称<input id="reg-opt-title" placeholder="如 EMA 权重平滑"></label>
        <label class="field">生效阶段<select id="reg-opt-stage"><option value="train">训练期 (train)</option><option value="rollout">推理期 (rollout)</option></select></label>
      </div>
      <div class="three">
        <label class="field">适用策略（* 表示全部，或逗号分隔如 pi0,pi05）<input id="reg-opt-app" value="*"></label>
        <label class="field">CLI 参数名（必须以 -- 开头）<input id="reg-opt-flag" placeholder="如 --policy.ema_decay"></label>
        <label class="field">默认值<input id="reg-opt-def" value="0.995"></label>
      </div>
      <div class="two">
        <label class="field">参数键名<input id="reg-opt-pkey" value="value"></label>
        <label class="field">简要说明与 GitHub 来源<input id="reg-opt-sum" placeholder="说明其确定性优化效果与仓库出处"></label>
      </div>
      <div class="between">
        <span class="tiny">添加后立即在“03 模型与优化”的变体卡片中可一键勾选并生成对应 CLI 参数。</span>
        ${uiBtn("saveCustomOpt", "＋ 保存到优化插件注册表", "", "primary")}
      </div>
      ${cc.optimizations.length ? `<div class="tablebox"><table><thead><tr><th>ID</th><th>名称</th><th>阶段</th><th>CLI 映射</th><th></th></tr></thead><tbody>${cc.optimizations.map((o, i) => `<tr><td><code>${esc(o.id)}</code></td><td>${esc(o.title)}</td><td>${esc(o.stage)}</td><td><code>${esc(o.params?.[0]?.cliFlag || "")}</code></td><td>${uiBtn("delCustomOpt", "移除", i, "small danger")}</td></tr>`).join("")}</tbody></table></div>` : `<p class="help">尚未添加自定义优化插件（当前内置 ${BASE_CATALOG.optimizations.length} 项确定性优化）。</p>`}
    </div>`;
  }

  return uiHeading(
    "07 · 可扩展注册表与 GitHub 开源生态",
    "本框架不写死硬件、模型与优化方式：可在此零代码新增模板并导入/导出扩展包 JSON，也可直接编辑源码目录 src/registry/*.json。",
    uiBtn("importRegistry", "导入扩展包 JSON") + uiBtn("exportRegistry", "导出扩展包 JSON ↓", "", "primary")
  ) + `<div class="stack">
    ${uiPanel("自定义扩展注册表编辑器", `
      <div class="tabs" style="margin-bottom:14px">
        ${uiBtn("regTab", `自定义硬件 (+${cc.hardware.length})`, "hardware", `pill ${STATE.registryTab === "hardware" ? "active" : ""}`)}
        ${uiBtn("regTab", `自定义模型策略 (+${cc.policies.length})`, "policies", `pill ${STATE.registryTab === "policies" ? "active" : ""}`)}
        ${uiBtn("regTab", `自定义优化插件 (+${cc.optimizations.length})`, "optimizations", `pill ${STATE.registryTab === "optimizations" ? "active" : ""}`)}
      </div>
      ${editorBody}
    `)}
    ${uiPanel("已集成与参考的 GitHub 开源 VLA 生态", `
      <div class="tablebox"><table>
        <thead><tr><th>项目</th><th>仓库</th><th>参考价值与融合位置</th></tr></thead>
        <tbody>${(cat.references || []).map((r) => `<tr>
          <td><b>${esc(r.title)}</b></td>
          <td><a target="_blank" rel="noopener noreferrer" href="${esc(r.url)}">${esc(r.repo)} ↗</a></td>
          <td>${esc(r.summary)}</td>
        </tr>`).join("")}</tbody>
      </table></div>
      <p class="help section">工作台在本地纯离线生成参数、Ubuntu 规则和独立 Python 调用器，不包含未审核的远程代码执行。</p>
    `)}
  </div>`;
}
