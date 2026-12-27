// Browser end-to-end acceptance checks for RobotFlow v2.1.
// Only exercises the offline workbench locally; never contacts hardware or external hosts.
const pw = require(process.env.PLAYWRIGHT_DIR || "playwright");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const url = require("node:url");

const out = path.resolve(process.argv[2] || require("node:os").tmpdir(), "robotflow-v21-ui-checks");
fs.mkdirSync(out, { recursive: true });
const entry = url.pathToFileURL(path.resolve(__dirname, "..", "..", "RobotFlow.html")).href;
const root = path.resolve(__dirname, "..");

async function main() {
  const opts = { headless: true };
  if (process.env.ROBOTFLOW_BROWSER) opts.executablePath = process.env.ROBOTFLOW_BROWSER;
  const browser = await pw.chromium.launch(opts);
  try {
    const page = await browser.newPage({ viewport: { width: 1360, height: 900 }, offline: true, serviceWorkers: "block", acceptDownloads: true });
    const errors = [];
    const traffic = [];
    page.setDefaultTimeout(7000);
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("request", (r) => {
      if (/^https?:/.test(r.url())) traffic.push(r.url());
    });

    const click = async (act, key) =>
      page.locator(`[data-act="${act}"]${key != null ? `[data-key="${key}"]` : ""}`).first().click();
    const nav = async (idx) => page.locator(`nav [data-key="${idx}"]`).click();
    const read = async () => page.locator("#main").innerText();
    const fill = async (p, val) => page.locator(`[data-path="${p}"]`).fill(String(val));
    const dl = async (act, key, file) => {
      const pending = page.waitForEvent("download");
      await click(act, key);
      const saved = path.join(out, file);
      await (await pending).saveAs(saved);
      return saved;
    };

    // 1. Initial load: Ubuntu + SO-101 default
    await page.goto(entry);
    await page.waitForSelector("main h1");
    assert.match(await read(), /SO-101/);
    assert.equal(await page.locator('[data-path="ports.0"]').inputValue(), "/dev/ttyACM0");
    await page.screenshot({ path: path.join(out, "01_hardware.png"), fullPage: true });

    // Switch platform Windows <-> Ubuntu & switch hardware profiles
    await click("platform", "windows");
    assert.equal(await page.locator('[data-path="ports.0"]').inputValue(), "COM3");
    await click("platform", "ubuntu");
    assert.equal(await page.locator('[data-path="ports.0"]').inputValue(), "/dev/ttyACM0");

    await fill("ports.0", "/dev/serial/by-id/usb-so101-follower");
    await click("hardware", "bi_so");
    assert.match(await read(), /12 维状态/);
    await click("hardware", "openarm");
    assert.equal(await page.locator('[data-path="ports.0"]').inputValue(), "can0");
    assert.match(await read(), /8 维状态/);
    await click("hardware", "humanoid_dual");
    assert.match(await read(), /16 维状态/);
    await click("hardware", "so101");
    assert.equal(await page.locator('[data-path="ports.0"]').inputValue(), "/dev/serial/by-id/usb-so101-follower");

    // Multi-modal camera add & remove
    await click("newCam");
    await page.locator('[data-path="cameras.2.type"]').selectOption("intelrealsense");
    assert.match(await read(), /use_depth/);
    await click("dropCam", 2);

    // 2. Data, annotation, rename_map & metadata audit
    await nav(1);
    await click("addRename");
    await click("sample");
    assert.match(await read(), /q01\/q99/);
    assert.match(await read(), /相机角色/);
    await page.screenshot({ path: path.join(out, "02_data_audit.png"), fullPage: true });
    const sample = JSON.parse(fs.readFileSync(path.join(root, "web/public-example.json"), "utf8"));
    const asFile = (name, data) => ({ name, mimeType: "application/json", buffer: Buffer.from(JSON.stringify(data)) });
    await page.locator("#loadData").setInputFiles([asFile("info.json", sample.info), asFile("stats.json", sample.stats)]);
    await page.getByText(/本地 · info/).waitFor();

    // 3. Model variants, presets, RTC conflict prevention & cloning
    await nav(2);
    await click("preset", "pi05_rtc_ablation");
    const mText = await read();
    assert.match(mText, /π0\.5 原生基线/);
    assert.match(mText, /RTC \(推理引导\)/);
    assert.match(mText, /T-RTC/);
    assert.match(mText, /PEFT LoRA/);
    // Verify conflict disables mutually exclusive RTC option
    const rtcTrainedBoxOnGuided = page.locator('input[data-toggle-opt="1"][data-opt-id="rtc_trained"]');
    assert.equal(await rtcTrainedBoxOnGuided.isDisabled(), true);
    await click("cloneVariant", 0);
    assert.match(await read(), /对照副本/);
    await click("dropVariant", 1);
    await page.screenshot({ path: path.join(out, "03_models_rtc.png"), fullPage: true });

    // 4. Run checklist + checkpoint selector + Python runner export
    await nav(3);
    await page.locator('[data-special="selectedCheckpoint"]').selectOption("10000");
    assert.match(await read(), /--checkpoint 10000/);
    const pyPath = await dl("python", null, "exported_v2.py");
    const pyText = fs.readFileSync(pyPath, "utf8");
    assert.ok(!pyText.includes("\r\n"), "exported Python must use LF endings");
    assert.ok(pyText.includes("PACKAGE = \"") && !pyText.includes('PACKAGE = ""'));
    await page.screenshot({ path: path.join(out, "04_run_checklist.png"), fullPage: true });

    // 5. Ubuntu adaptation + script export (LF check)
    await nav(4);
    await click("ubuntuTab", "99-robotflow.rules");
    assert.match(await read(), /SUBSYSTEM=="tty"/);
    const udevPath = await dl("dlUbuntuScript", "99-robotflow.rules", "99-robotflow.rules");
    assert.ok(!fs.readFileSync(udevPath, "utf8").includes("\r\n"), "udev rules must use LF");
    await click("ubuntuTab", "ubuntu_preflight.sh");
    assert.match(await read(), /RobotFlow Ubuntu 预检/);
    await page.screenshot({ path: path.join(out, "05_ubuntu.png"), fullPage: true });

    // 6. Multi-dimensional visual comparison (all 4 SVG tabs + CSV log import + manual record)
    await nav(5);
    await click("loadDemo");
    assert.match(await read(), /演示样例数据已载入/);
    assert.ok((await page.locator("svg path").count()) >= 2, "Scaling line chart should render SVG paths");
    await page.screenshot({ path: path.join(out, "06_compare_scaling.png"), fullPage: true });

    await click("compareTab", "stepbar");
    await page.locator('[data-special="compareStepFilter"]').selectOption("20000");
    assert.ok((await page.locator(".chart-card svg rect").count()) >= 4, "Step bar chart should render bars");

    await click("compareTab", "ablation");
    assert.match(await read(), /π0\.5 \+ T-RTC/);
    assert.match(await read(), /\+15\.0 个百分点/);

    await click("compareTab", "loss");
    assert.ok((await page.locator(".chart-card svg path").count()) >= 2, "Loss chart should render paths");

    // Import custom CSV training log
    const csvLog = "step,loss,lr\n500,0.62,0.000025\n2000,0.34,0.00002\n5000,0.18,0.00001\n";
    await page.locator("#loadTrainLog").setInputFiles([{ name: "pi05_custom.csv", mimeType: "text/csv", buffer: Buffer.from(csvLog) }]);
    assert.match(await read(), /pi05_custom/);

    // Record real evaluation entry & export CSV
    await page.locator("#res-success").fill("17");
    await page.locator("#res-p95").fill("98");
    await click("addResult");
    assert.match(await read(), /85\.0%/);
    const csvPath = await dl("csv", null, "comparison.csv");
    assert.match(fs.readFileSync(csvPath, "utf8"), /checkpointStep/);
    assert.doesNotMatch(fs.readFileSync(csvPath,"utf8"), /,\x22true\x22,/);
    await page.locator('[data-special="compareSource"]').selectOption("demo");
    assert.match(await read(), /演示样例数据已载入/);
    await click("clearDemo");
    assert.match(await read(), /85\.0%/);

    // 7. Extensible Registry Manager (add custom HW + Policy + Opt + export/import)
    await nav(6);
    await page.locator("#reg-hw-key").fill("ur5e_custom");
    await page.locator("#reg-hw-title").fill("UR5e 实验室臂");
    await page.locator("#reg-hw-robot").fill("ur5e_follower");
    await click("saveCustomHw");
    assert.match(await read(), /ur5e_custom/);

    await click("regTab", "policies");
    await page.locator("#reg-pol-id").fill("openvla_oft");
    await page.locator("#reg-pol-title").fill("OpenVLA-OFT");
    await click("saveCustomPol");
    assert.match(await read(), /openvla_oft/);

    await click("regTab", "optimizations");
    await page.locator("#reg-opt-id").fill("ema_smooth");
    await page.locator("#reg-opt-title").fill("EMA 权重平滑");
    await page.locator("#reg-opt-flag").fill("--policy.ema_decay");
    await click("saveCustomOpt");
    assert.match(await read(), /ema_smooth/);
    await page.screenshot({ path: path.join(out, "07_registry.png"), fullPage: true });

    // Confirm custom hardware immediately appears on View 0
    await nav(0);
    assert.match(await read(), /UR5e 实验室臂/);

    // Export JSON, save, and verify v1 legacy JSON import compatibility
    const jsonPath = await dl("json", null, "saved_v2.json");
    assert.equal(JSON.parse(fs.readFileSync(jsonPath, "utf8")).schema, 2);
    const v1Legacy = {
      schema: 1,
      run: "old_v1_exp",
      hardware: "so101",
      deviceId: "arm01",
      calibration: "v1",
      ports: ["COM3"],
      leaders: ["COM4"],
      custom: { robot: "", teacher: "", robotParams: {}, teacherParams: {}, state: [], action: [], unit: "", space: "", tool: "" },
      cameras: [{ key: "front", index: "0", width: 640, height: 480 }],
      task: "抓取红色方块",
      dataset: "local/v1_demo",
      root: "datasets/v1_demo",
      fps: 30,
      episodes: 10,
      steps: 8000,
      seed: 42,
      device: "cuda",
      duration: 20,
      policies: [{ id: "act", base: "", batch: 8, params: {} }],
    };
    await click("open");
    await page.locator("#loadFile").setInputFiles([{ name: "legacy_v1.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(v1Legacy)) }]);
    await page.waitForFunction(() => !document.querySelector("dialog").open);
    assert.equal(await page.locator('[data-path="run"]').inputValue(), "old_v1_exp");

    // Reload saved v2 JSON
    await click("open");
    await page.locator("#loadFile").setInputFiles(jsonPath);
    await page.waitForFunction(() => !document.querySelector("dialog").open);
    assert.match(await read(), /UR5e 实验室臂/);

    // 8. Responsive layout check: 7 views x 5 widths, zero horizontal overflow
    for (const width of [1360, 1000, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      for (let i = 0; i < 7; i++) {
        await nav(i);
        const metric = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
        assert(metric[0] <= metric[1] + 1, `Horizontal overflow at width=${width}, view=${i}: ${JSON.stringify(metric)}`);
      }
    }

    assert.deepEqual(errors, [], `Page errors: ${errors.join("; ")}`);
    assert.deepEqual(traffic, [], `Unexpected external requests: ${traffic.join("; ")}`);
    console.log("PASS: 7 views x 5 widths, Ubuntu/Windows toggle, 10 HW + custom registry, presets/RTC conflict, multi-step SVG charts, CSV log import, v1 migration, LF exports, zero external traffic.");
  } finally {
    await browser.close();
  }
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
