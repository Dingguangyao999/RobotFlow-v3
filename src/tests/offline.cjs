// Dependency-free regression checks for our generated offline artifact.
// Executes only the bundled app logic with in-memory element stubs. No browser, network or real user storage.
"use strict";
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const html=fs.readFileSync(path.resolve(__dirname,"../../RobotFlow.html"),"utf8");
const scripts=[...html.matchAll(/<script([^>]*)>([\s\S]*?)<\/script>/g)];
if(scripts.length!==6)throw Error("Incomplete HTML bundle");
const nodes=new Map(),events={},storage=new Map(),saved=new Map();
function node(id){
  if(!nodes.has(id))nodes.set(id,{id,open:false,textContent:"",innerHTML:"",value:"",
    querySelector:()=>null,addEventListener(){},showModal(){this.open=true},close(){this.open=false}});
  return nodes.get(id);
}
for(const [,attrs,body] of scripts.slice(0,-1))node(attrs.match(/id="([^"]+)"/)[1]).textContent=body;
const examples=path.resolve(__dirname,"../../examples");
const plans=fs.readdirSync(examples).filter(f=>f.endsWith(".json") && !f.includes("extension"))
  .map(file=>JSON.parse(fs.readFileSync(path.join(examples,file),"utf8")));
const context=vm.createContext({structuredClone,atob,btoa,TextDecoder,TextEncoder,plans,
 document:{getElementById:node,querySelectorAll:()=>[],addEventListener:(k,fn)=>{events[k]=fn}},
 localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
 window:{scrollTo(){}},events,saved});
vm.runInContext(scripts.at(-1)[2],context,{timeout:7000,filename:"RobotFlow.html"});
async function run(){
  const checks=[];
  const ok=(test,label)=>{if(!test)throw Error(label);checks.push(label)};
  const activate=(act,key="")=>events.click({target:{closest:()=>({dataset:{act,key}})}});
  const input=(special,extra,value)=>events.input({target:{value,dataset:{special,...extra},setAttribute(){},setCustomValidity(){}}});
  const reset=()=>{STATE.page=0;adoptPlan(structuredClone(DEFAULT_EXAMPLE))};
  downloadFile=(name,body)=>saved.set(name,body);
  const guard=(change,label)=>{
    const tmp=structuredClone(DEFAULT_EXAMPLE);
    change(tmp);
    let failed=false;
    try {adoptPlan(tmp)} catch {failed=true}
    ok(failed,label);
  };
  const original=structuredClone(STATE.plan);
  ok(validatePlan().length===0,"default plan");
  for (const sample of plans) {
    adoptPlan(structuredClone(sample));
    ok(!validatePlan().length && currentRobot().key===sample.hardware,"import "+sample.hardware);
    if (sample.run === "pi05_opt_suite_01") {
      ok(STATE.plan.variants.map(v=>v.policyId).join(",")==="pi05,pi05,pi05,pi05,pi05","pi05 optimization suite "+sample.hardware);
    } else {
      ok(STATE.plan.variants.map(v=>v.policyId).join(",")==="act,diffusion,pi05","three models "+sample.hardware);
    }
    for (let i=0;i<7;i++) {STATE.page=i;render();ok($("main").innerHTML.includes("<h1"),"render "+sample.hardware+" "+i)}
  }
  reset();
  for(let n=0;n<7;n++){
    STATE.page=n;render();
    ok($("main").innerHTML.includes("<h1") && !$("main").innerHTML.includes("NaN"),"page "+(n+1));
  }
  reset();
  ok($("main").innerHTML.includes('data-role="robot.port"'),"follower serial input");
  input("physicalId",{role:"robot.port"},"serial-A");
  input("physicalId",{role:"teleop.port"},"serial-B");
  ok(STATE.plan.physicalIds["robot.port"]==="serial-A" && rigRoles().every(r=>!r.missing),"independent serial fields");
  STATE.plan.ports=["/dev/serial/by-id/EXAMPLE"];
  switchHardware("bi_so");switchPlatform("windows");switchHardware("so101");
  ok(STATE.plan.ports[0]==="COM3" && STATE.plan.leaders[0]==="COM4","platform and hardware switch");
  STATE.plan.ports[0]="COM31";switchPlatform("ubuntu");
  ok(STATE.plan.ports[0].endsWith("EXAMPLE") && STATE.plan.physicalIds["robot.port"]==="serial-A","Ubuntu profile restored");
  switchPlatform("windows");
  ok(STATE.plan.ports[0]==="COM31","Windows profile restored");
  reset();
  for(const item of BASE_CATALOG.hardware) {
    switchHardware(item.key);
    ok(currentRobot().key===item.key && $("main").innerHTML.includes("cameras.0"),"switch "+item.key);
  }
  reset();
  const h=structuredClone(BASE_CATALOG.hardware[0]);
  Object.assign(h,{key:"lab_aux",title:"Test rig",robot:"lab_follower"});
  STATE.plan.customCatalog.hardware=[h];STATE.plan.hardware=h.key;
  persistCurrentPlan();reset();activate("pickHardware","0");
  ok(currentRobot().robot==="lab_follower" && !currentRobot().missing,"partial import carries driver definition");
  reset();
  guard(p=>p.hardware="missing_driver","unregistered hardware rejected");
  guard(p=>p.variants[0].lr=-1,"negative learning rate rejected");
  guard(p=>p.training.evalFreq=-1,"invalid evaluation interval rejected");
  guard(p=>p.variants[0].steps=0,"zero steps rejected");
  guard(p=>p.variants[0].params.n_action_steps=2,"duplicate flags rejected");
  guard(p=>p.cameras[1].index="00","ambiguous camera index rejected");
  guard(p=>p.calibrationDigest="old","invalid calibration digest rejected");
  guard(p=>p.results=[{trials:2,success:3}],"invalid success count rejected");
  guard(p=>p.customCatalog.hardware=[{key:"new",robot:"unknown"}],"incomplete extension rejected");
  guard(p=>p.variants[1].renameMap={"observation.images.front":"observation.images.side"},"view collision rejected");
  guard(p=>p.variants=[makeVariantFromPolicy("diffusion",{chunkSize:16,nActionSteps:16})],"diffusion history constrained");
  guard(p=>p.physicalIds={"robot.port":"a","teleop.port":"a"},"duplicate serial rejected");
  const scripts=buildUbuntuFiles();
  ok(!scripts["can_setup.sh"].includes("ip link set"),"serial hardware has no CAN changes");
  const rules=scripts["99-robotflow.rules"].split("\n").filter(l=>l.trim()&&!l.startsWith("#"));
  ok(rules.length===6 && rules.every(l=>l.includes('ATTRS{serial}=="REPLACE_')),"udev serial attribute retained");
  ok(scripts["ubuntu_setup.sh"].includes(BASE_CATALOG.upstreamRef),"installer uses pinned upstream");
  for(const key of ["pi05_full_opt_suite","pi05_rtc_ablation","act_te_ablation","multi_family_bench"]){
    reset();applyPresetBundle(key);
    ok(!validatePlan().length && trainingView().includes("Checkpoint"),"preset "+key);
    STATE.meta=structuredClone(readEmbeddedJson("sample"));
    ok(dataView().includes("相机"),"metadata and preset "+key);
  }
  reset();
  const pi05Suite = plans.find((x)=>x.run==="pi05_opt_suite_01");
  adoptPlan(structuredClone(pi05Suite));
  ok(STATE.plan.variants.length===5 && validatePlan().length===0,"pi05-optimization-suite imported and valid");
  ok(hardwareView().includes("hardwareSafety.calibrationIdOverride") && hardwareView().includes("runtime.pythonBin"),"v2.2 generic hardwareSafety and runtime UI rendered");
  ok(trainingView().includes("rollout.interactive") && trainingView().includes("π0.5 主线全套优化对照"),"v2.2 rollout and pi05 preset UI rendered");
  ok(dataView().includes("按键式可视化数采与现场控制台") && dataView().includes("数据集质量自动体检"),"v3 studio recording deck and RDS audit rendered");
  ok(stepsView().includes("一键训练控制台") && compareView().includes("按键式真机推理与一键打分台"),"v3 studio train console and rollout deck rendered");
  ok(trainingView().includes("Model Arithmetic"),"v3 pi05 weight merger rendered");
  switchHardware("openarm");
  ok(STATE.plan.hardware==="openarm" && validatePlan().length===0,"switching pi05 suite to openarm resets incompatible safety flags cleanly");
  guard(p=>{p.hardware="openarm";p.ports=["can0"];p.leaders=["can1"];p.hardwareSafety={holdPositionOnConnect:true};},"openarm rejects unsupported holdPositionOnConnect");
  guard(p=>{p.variants=[makeVariantFromPolicy("pi05",{optimizations:[{id:"pi05_mem_memory",params:{use_visual_memory:false,use_proprioceptive_memory:false}}]})];},"mem memory requires at least one channel");
  guard(p=>{p.variants=[makeVariantFromPolicy("pi05",{optimizations:[{id:"pi05_freeze_vision",params:{}},{id:"pi05_expert_only",params:{}}]})];},"freeze_vision conflicts with expert_only");
  guard(p=>{p.variants=[makeVariantFromPolicy("pi05",{optimizations:[{id:"photometric_aug",params:{}},{id:"image_aug",params:{}}]})];},"photometric_aug conflicts with image_aug");
  reset();
  for(const model of BASE_CATALOG.policies) {
    const v=makeVariantFromPolicy(model.id);
    STATE.plan.variants=[v];
    ok(validatePlan().length===0 && trainingView().includes("学习率"),"policy "+model.id);
  }
  reset();
  const v=STATE.plan.variants[0];
  v.steps=2000;v.saveFreq=1000;STATE.selectedCheckpoint="10000";
  ok(!stepsView().includes("rollout --variant "+v.variantId+" --checkpoint 10000"),"unavailable checkpoint skipped");
  const schedule=checkpointSchedule(100000000,1);
  ok(schedule.length<=16 && schedule.at(-1)===100000000,"bounded schedule includes last step");
  const log=parseTrainingLog("step,loss\n"+Array.from({length:701},(_,i)=>(i+1)+","+(702-i)).join("\n"),"loss.csv");
  ok(log.points.length===500 && log.points[0].step===1 && log.points.at(-1).step===701,"log endpoints kept");
  ok(parseTrainingLog("step,loss\n1,0.2\n2,\n3,0","data.csv").points.length===2,"blank loss skipped and zero kept");
  const a={trials:1,success:1,interventions:0,variantId:"base",policyId:"act",optTags:[],protocol:"same",deviceId:"a",calibration:"c",checkpointStep:400,setup:"lab",planContext:"act"};
  const b={...a,trials:99,success:0};
  const opt={...a,variantId:"opt",optTags:["image_aug"]};
  ok(poolMetric([a,b],"success_rate")===1 && renderStepBarChart([a,b]).includes("1.0%"),"pooled success rate");
  ok(renderAblationDiffTable([a,b,opt]).includes("99.0 个百分点"),"pooled ablation baseline");
  for (const [key,val] of Object.entries({isDemo:true,hardware:"bi_so",deviceId:"b",task:"move",calibration:"d",protocol:"another",setup:"other",planContext:"other"})){
    ok(!renderAblationDiffTable([a,{...opt,[key]:val}]).includes("<table>"),"ablation separates "+key);
  }
  ok(renderAblationDiffTable([a,{...b,variantId:"other"},opt]).includes("多个原生基线"),"ambiguous baselines skipped");
  reset();STATE.plan.results=[a,b];STATE.plan.trainingLogs=[log];
  loadDemoComparisonData();
  ok(STATE.compareSource==="demo" && compareView().includes("演示样例数据已载入"),"demo is isolated");
  STATE.compareSource="real";
  ok(!compareView().includes("演示样例数据已载入"),"real results omit demo");
  exportComparisonCSV();
  ok([...saved.values()].at(-1).split("\r\n").length===3,"real CSV excludes demo");
  exportPythonRunner();
  const code=[...saved.values()].at(-1);
  const bundle=JSON.parse(decodeBase64Utf8(code.match(/PACKAGE = "([A-Za-z0-9+/=]+)"/)[1]));
  ok(bundle.plan.results.length===0 && bundle.plan.trainingLogs.length===0,"runner omits logs and evaluation history");
  ok(bundle.plan.hardware===original.hardware && code.includes("def identity_report("),"runner contains device checks");
  STATE.plan.ubuntu.vcodec="hevc";
  STATE.plan.collection.displayMode="foxglove";STATE.plan.collection.resume=true;STATE.plan.collection.streamingEncoding=true;
  STATE.plan.collection.extraArgs=["--dataset.encoder_threads=4"];
  ok(validatePlan(STATE.plan).length===0,"extended field collection options and hevc codec validate cleanly");
  STATE.plan.collection.extraArgs=["--manual_episode_control=false"];
  ok(validatePlan(STATE.plan).some(e=>e.includes("白名单")),"non-allowlisted extra collection flag blocked");
  STATE.plan.collection.extraArgs=[];
  STATE.plan.ubuntu.vcodec="libsvtav1";
  const dvHtml=dataView();
  ok(dvHtml.includes("遥操试手感") && dvHtml.includes("新批次时间戳目录") && dvHtml.includes("现场随手标坏回合") && dvHtml.includes("现场高频调优参数"),"expanded field collection controls render in view 02");
  const roHtml=compareView();
  ok(roHtml.includes("/subtask") && roHtml.includes("/stop") && !roHtml.includes("/quit"),"rollout deck matches real LeRobot interactive protocol");
  const scoringPlan=STATE.plan,scoringVariant=scoringPlan.variants[0];
  const dep={sessionId:"test-rollout",variantId:scoringVariant.variantId,variantLabel:scoringVariant.label,policyId:scoringVariant.policyId,
    task:scoringPlan.task,hardware:scoringPlan.hardware,deviceId:scoringPlan.deviceId,dataset:scoringPlan.dataset,calibration:scoringPlan.calibration,
    fps:scoringPlan.fps,cameras:scoringPlan.cameras.map(c=>c.key).join("|"),run:"deployed_run",checkpointStep:" custom-step ",
    setup:'[{"width":640,"fps":30.0}]',planContext:"[1e-05]",optimizationContext:'[{"z":2,"a":1}]'};
  STUDIO.lastDeployedSnapshot=dep;
  scoringPlan.run="edited_run";
  await handleStudioAction("studioQuickScore","1");
  const live=scoringPlan.results[0];
  ok(live.run===dep.run && live.setup===dep.setup && live.planContext===dep.planContext &&
    live.optimizationContext===dep.optimizationContext && live.checkpointStep==="custom-step","Studio score uses deployed context and preserves named checkpoint");
  const manual={...live,setup:'[{"fps":30,"width":640}]',planContext:"[0.00001]",optimizationContext:'[{"a":1,"z":2}]'};
  ok(seriesKey(live,true)===seriesKey(manual,true) && seriesKey(live)!==seriesKey({...manual,planContext:"[0.1]"}),
    "Studio and manual score grouping compares context values");
  // M7: rolloutContext separates differing rollout runtime configs (e.g., interpolationMultiplier 1 vs 2)
  const rc1={...a,rolloutContext:'[{"interpolationMultiplier":1,"returnToInitialPosition":false},{}]'};
  const rc2={...a,rolloutContext:'[{"returnToInitialPosition":false,"interpolationMultiplier":1},{}]'};
  const rcDiff={...a,rolloutContext:'[{"interpolationMultiplier":2,"returnToInitialPosition":false},{}]'};
  ok(seriesKey(rc1)===seriesKey(rc2) && seriesKey(rc1)!==seriesKey(rcDiff),"rolloutContext normalizes equivalent keys and separates differing rollout settings");
  ok(!renderAblationDiffTable([rc1,{...opt,rolloutContext:rcDiff.rolloutContext}]).includes("<table>"),"ablation separates rolloutContext");
  // M8: named checkpoint round-trips through migratePlan() while empty/zero/unsafe-int are rejected and never coerce to 0 in charts
  const namedPlan=structuredClone(DEFAULT_EXAMPLE);
  namedPlan.results=[{...live,checkpointStep:"custom-step"}];
  ok(migratePlan(namedPlan).results[0].checkpointStep==="custom-step","migratePlan preserves safe named checkpointStep");
  for(const badStep of ["","   ","0","-5","1.5","1e5","9007199254740993","../bad"]){
    guard(p=>{p.results=[{...a,checkpointStep:badStep}];},"invalid checkpointStep rejected: "+badStep);
  }
  ok(!renderStepScalingChart([{...a,checkpointStep:""},{...a,checkpointStep:"custom-step"}]).includes("<svg"),"empty or named checkpointStep never coerced to 0 in scaling chart");
  ok(!renderAblationDiffTable([{...a,checkpointStep:""},{...opt,checkpointStep:""}]).includes("<table>"),"empty checkpointStep skipped in ablation table");
  // M9: 200-checkpoint renderStepBarChart completes fast without O(N^2) blowup
  const manyRows=Array.from({length:200},(_,i)=>({...a,variantId:"v_"+(i%10),variantLabel:"Same Title",checkpointStep:100+i,protocol:"p"+(i%4),setup:'[{"width":640,"k":'+i+'}]'}));
  const t0=Date.now();
  const barSvg=renderStepBarChart(manyRows);
  const dt=Date.now()-t0;
  ok(barSvg.includes("<svg") && dt<2000,"200-checkpoint bar chart renders fast ("+dt+"ms)");
  // L2: parseTrainingLog parses LeRobot plain-text .log with ANSI escapes and K suffix
  const lerobotLog=parseTrainingLog("INFO start\n\x1b[32mstep:1K smpl:20 epch:0.5 loss:0.250 lr:1e-4\x1b[0m\nstep:1.5K loss:badval\nstep:2K epch:1.0 loss:0.125 lr:5e-5\n","train.log");
  ok(lerobotLog.points.length===2 && lerobotLog.points[0].step===1000 && lerobotLog.points[1].step===2000 && lerobotLog.points[1].loss===0.125,"parseTrainingLog parses LeRobot plain-text log");
  // L3: normalizeResultContext handles deep nesting safely and does not conflate 1e999 with null
  const deep="[".repeat(500)+"]".repeat(500);
  ok(normalizeResultContext(deep)===deep,"normalizeResultContext handles deeply nested JSON safely");
  ok(normalizeResultContext("[1e999]")!==normalizeResultContext("[null]"),"normalizeResultContext does not conflate 1e999 with null");
  STUDIO.lastDeployedSnapshot={...dep,run:undefined,setup:undefined,planContext:undefined,optimizationContext:undefined,checkpointStep:" 00500 "};
  await handleStudioAction("studioQuickScore","0");
  ok(scoringPlan.results[0].run===scoringPlan.run && scoringPlan.results[0].setup!==dep.setup && scoringPlan.results[0].checkpointStep===500,
    "legacy Studio snapshot falls back to current form and parses numeric checkpoint");
  return checks;
}
async function main(){
  const checks=await vm.runInContext("("+run.toString()+")()",context,{timeout:15000,filename:"offline-assertions.js"});
  const summary={passed:checks.length,checks};
  if(process.argv[2])fs.writeFileSync(process.argv[2],JSON.stringify(summary,null,2)+"\n","utf8");
  if(process.argv[3]){
    const py=[...saved.entries()].find(([n])=>n.endsWith(".py"));
    fs.writeFileSync(process.argv[3],py[1],"utf8");
  }
  console.log("Passed "+checks.length+" checks against the bundled HTML (Node, DOM stubs).");
}
main().catch(error=>{console.error(error);process.exitCode=1});
