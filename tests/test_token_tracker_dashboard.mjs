import assert from "node:assert/strict";
import fs from "node:fs";
import { readCss } from "./css_text.mjs";
import vm from "node:vm";
// Visible text of rendered markup (test helper; drops everything between < and >).
const visibleText=(html)=>{let out="",depth=0;for(const ch of String(html)){if(ch==="<")depth+=1;else if(ch===">"&&depth)depth-=1;else if(!depth)out+=ch;}return out;};

const source=fs.readFileSync(new URL("../token_tracker/static/dashboard.js",import.meta.url),"utf8");
const settingsCss=readCss(new URL("../token_tracker/static/dashboard.css",import.meta.url));
const fixedNow=new Date(2026,10,14,12,0,0,0).getTime();
class TestDate extends Date {constructor(...args){super(...(args.length?args:[fixedNow]));}static now(){return fixedNow;}}
const values=new Map();
let requests=[];
let responseQueue=[];
const localStorage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key)};
const events={},animationFrames=[],flushAnimationFrames=()=>animationFrames.splice(0).forEach(fn=>fn()),tabNodes={"#dashboard-tab-insights":{tabIndex:0,focus(){this.focused=true;document.activeElement=this;},setAttribute(k,v){this[k]=v;},classList:{toggle(){}}},"#dashboard-tab-settings":{tabIndex:-1,focus(){this.focused=true;document.activeElement=this;},setAttribute(k,v){this[k]=v;},classList:{toggle(){}}},"#dashboard-view":{dataset:{},setAttribute(){}}};
const document={activeElement:null,querySelector(selector){return tabNodes[selector]||null;},querySelectorAll(){return [];},addEventListener(name,fn){events[name]=fn;}};
const window={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},dispatchEvent(){},TokenTrackerFormatModel:({model})=>String(model).replace(/^claude-(opus|sonnet|haiku)-([0-9.]+).*$/i,(_,family,version)=>family[0].toUpperCase()+family.slice(1)+" "+version).replace(/^gpt-([0-9.]+)-([a-z]+).*$/i,(_,version,family)=>"GPT-"+version+" "+family[0].toUpperCase()+family.slice(1))};
const context={window,document,Intl,Date:TestDate,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},requestAnimationFrame:fn=>{animationFrames.push(fn);},cancelAnimationFrame(){},setInterval:()=>1,clearInterval(){},setTimeout:()=>1,clearTimeout(){},location:{origin:"http://127.0.0.1:8765"},fetch:async url=>{if(String(url).startsWith("/api/ledger"))return {ok:false,status:503,json:async()=>({})};requests.push(String(url));return responseQueue.shift()||{ok:false,status:404,json:async()=>({})};}};
vm.createContext(context);vm.runInContext(source,context);
const dashboard=window.__tokenTrackerDashboardTest;
{
  const priorSet=context.setTimeout,priorClear=context.clearTimeout;
  context.setTimeout=(callback,delay)=>globalThis.setTimeout(callback,delay);
  context.clearTimeout=timer=>globalThis.clearTimeout(timer);
  await assert.rejects(dashboard.waitForBridge(new Promise(()=>{}),5,"Dashboard bridge timed out."),/Dashboard bridge timed out/);
  context.setTimeout=priorSet;context.clearTimeout=priorClear;
}
const today=new Date(fixedNow);
const dateOffset=days=>{const date=new Date(today.getTime()-days*86400000);return `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;};
const provider=(name,values={})=>({name,totals:{tokens:values.tokens??1000000,apiEquivalentCost:"cost" in values?values.cost:20,sessions:values.sessions??10,subagentsActive:values.subagentsActive??3,activeHours:values.activeHours??12,cacheHitRate:values.cacheHitRate??65},previous:"previous" in values?values.previous:{tokens:900000,apiEquivalentCost:18},series:[0,1,2].map((n)=>({date:dateOffset(n),tokens:(values.tokens??1000000)/(n+1),apiEquivalentCost:"cost" in values?values.cost:(20/(n+1))})),models:values.models??[{name:name==="Claude"?"claude-opus-5.5":"gpt-6-luna",tokens:500000,apiEquivalentCost:12}],limitPeaks:{fiveHour:55,weekly:70}});

// The page is drawn from pageView(); with usage history unavailable it comes from the /api/insights totals.
const usageView=(providers,{range="30d",metric="cost",extra={}}={})=>{
  Object.assign(dashboard.state,{range,metric,history:"unavailable",breakdown:null,lastView:null,resultRange:range,loadError:false,loading:false,insights:{generatedAt:today.toISOString(),range,providers,...extra}});
  dashboard.state.version++;
  return dashboard.pageView();
};
const sumBy=(facts,key,provider)=>facts.filter(f=>!provider||f.p===provider).reduce((sum,f)=>sum+(f[key]||0),0);
let view=usageView([provider("Claude"),provider("Codex")]);
assert.equal(view.mode,"unavailable");assert.equal(view.cost,true);
assert.equal(view.M.facts.length,6,"one fact per provider per recorded day");
assert.equal(Math.round(sumBy(view.M.facts,"t","Claude")),Math.round(1e6+5e5+1e6/3));
assert.equal(Math.round(sumBy(view.M.facts,"usd")*100),7333);
assert.equal(view.M.modelTotals.map(m=>m.name+" "+m.provider).join(),"Opus 5.5 Claude,GPT-6 Luna Codex","model totals are named and keep their provider");
assert.equal(view.notes.map(n=>n.text).join(),"From recent transcripts","the source is disclosed");
view=usageView([provider("Claude",{cost:null,models:[{name:"claude-opus-5.5",tokens:800,apiEquivalentCost:null}]})]);
assert.ok(view.M.facts.every(f=>f.usd===null),"an unknown price stays unknown, never zero");
assert.equal(dashboard.costAvailable(),false);
view=usageView([provider("Claude",{models:[{name:"partial-model",tokens:10,apiEquivalentCost:1.6,unpriced:true}]})]);
assert.equal(view.M.modelTotals[0].partial,true,"a partly priced model total is marked as a lower bound");
const fallback=dashboard.normalizeStats({generatedAt:today.toISOString(),providers:[{name:"Claude",tracked31Days:1200,cache:{apiEquivalentCost:1.2,percent:42},activity:[{date:dateOffset(0),value:1200}],modelUsage:[{model:"claude-haiku-5.5",tokens:1200}]}]});
view=usageView(fallback.providers,{extra:{fallback:true}});
assert.equal(sumBy(view.M.facts,"t"),1200);
assert.equal(view.M.modelTotals[0].usd,null,"a model with no published price has no cost");
view=usageView(fallback.providers,{range:"24h",extra:{fallback:true}});
assert.equal(view.M.modelTotals.length,0,"stats-only fallback hides model totals outside the 31-day window");
view=usageView([provider("Claude")]);
assert.equal(dashboard.compactPanel(),false);
view=usageView([{...provider("Claude"),series:[{date:dateOffset(0),tokens:0}]}],{range:"7d",metric:"tokens"});
dashboard.state.tab="insights";
assert.equal(dashboard.compactPanel(),true,"observed zero takes the short panel");
view=usageView([],{range:"7d"});
assert.equal(view.M.facts.length,0);
view=usageView([provider("Claude")]);dashboard.state.loadError=true;
assert.equal(dashboard.pageView().notes[0].text,"Update failed","a failed refresh is named above the data it still shows");
assert.match(dashboard.pageView().notes[0].detail,/data from/);
dashboard.state.loadError=false;
responseQueue=[{ok:false,status:404,json:async()=>({})},{ok:true,json:async()=>({providers:[{name:"Claude",tracked31Days:1200,cache:{apiEquivalentCost:1.2},activity:[]}]})}];
dashboard.state.insights=null;requests=[];await dashboard.loadInsights();
assert.deepEqual(requests,["/api/insights?range=30d","/api/stats?background=1"]);
assert.equal(dashboard.state.insights.providers[0].name,"Claude");

responseQueue=[{ok:true,json:async()=>({providers:[{name:"Claude",totals:{tokens:5,apiEquivalentCost:null},series:[{date:dateOffset(0),tokens:5,apiEquivalentCost:null}],models:[]}]})}];
dashboard.state.metric="cost";
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"tokens","unpriced payloads default the toggle to Tokens");
dashboard.setMetric("cost");
assert.equal(dashboard.state.metric,"tokens","Cost stays disabled while no pricing is published");

dashboard.setRange("7d");
dashboard.state.insights={providers:[provider("Claude")]};
dashboard.setMetric("cost");dashboard.setMetric("tokens");
assert.equal(values.get("branchglanceInsightsRange"),"7d");
assert.equal(values.get("branchglanceInsightsMetric"),"tokens");
let clockValue=null;window.TokenTrackerSetClockFormat=value=>{clockValue=value;};
assert.equal(dashboard.setClockFormat("24"),true);
assert.equal(values.get("branchglanceClockFormat"),"24");
assert.equal(clockValue,"24");
assert.match(dashboard.settingsHTML(),/aria-label="Clock format"/);
assert.match(dashboard.settingsHTML(),/24-hour/);

dashboard.state.policy={origin:"policy_file",policyFile:"ok",providers:[{name:"Codex",show:true,collect:true,send:false,sendOrigin:"provider_env",capabilities:{greet:true,continue:true}},{name:"Claude",show:true,collect:false,send:false,sendOrigin:"default",capabilities:{greet:true,continue:false}}]};
dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true}];dashboard.state.settingsLoaded=true;
dashboard.state.resetAction={schemaVersion:2,mode:"continue",threadIds:["thread-1"],armed:true,lastRun:{at:"2026-11-21T09:00:00Z"}};dashboard.state.resetActionThreads=[{id:"thread-1",title:"<selected chat>"}];
dashboard.state.identity={version:"1.0.0",build:"abc123"};
const settings=dashboard.settingsHTML();
assert.match(settings,/Continues 1 chat after the next Codex reset/,"an armed continuation is named");assert.doesNotMatch(settings,/selected chat>/,"chat titles stay out of Settings");
dashboard.state.resetAction.armed=false;assert.doesNotMatch(dashboard.settingsHTML(),/after the next Codex reset/,"nothing is said when nothing is scheduled");dashboard.state.resetAction.armed=true;
dashboard.state.resetActionError=true;assert.match(dashboard.settingsHTML(),/Saved reset choice unavailable/);dashboard.state.resetActionError=false;
assert.match(settings,/<span class="dash-h2-note">v1\.0\.0<\/span>/);
dashboard.state.identity={version:"<script>",build:"&"};
assert.match(dashboard.settingsHTML(),/v&lt;script&gt;/,"identity values are escaped");
dashboard.state.identity=null;
assert.match(dashboard.settingsHTML(),/Version unavailable/,"missing identity is described without fabricating a version");
assert.doesNotMatch(settings,/Lock widget|Keep widget open|Recenter/,"toolbar buttons are not repeated in Settings");
assert.match(settings,/<span class="dash-setting-label">Codex<\/span>/);assert.match(settings,/Turned off/,"a provider turned off says so");assert.doesNotMatch(settings,/Collection allowed|Greeting|Center on screen|>Monitor</,"status the user cannot act on stays out");
assert.doesNotMatch(settings,/Launch at startup|Always on top|Quiet hours|Check now|Open logs/,"controls without a backend stay out of the UI");
assert.match(settings,/<span class="dash-setting-label">Codex<\/span>[\s\S]*?<input id="dash-plan-price"[^>]*data-dashboard-plan="Codex"[\s\S]*?<span class="dash-setting-label">Claude<\/span>[\s\S]*?<input(?! id="dash-plan-price")[^>]*data-dashboard-plan="Claude"/,"Codex is first and receives the shared plan input id by provider name");
assert.doesNotMatch(settings,/reset_actions\.html\?embedded=1/,"the parent document does not embed the token-bearing Settings page");assert.equal(settings.split('data-dashboard-action="reset-settings-manage"').length-1,1,"one link opens the protected window");assert.doesNotMatch(settings,/dash-setting-description">Monthly/,"rows are label-only");assert.match(settings,/placeholder="Price"/);assert.match(settings,/aria-label="Codex plan price per month in USD"/);assert.match(settings,/Preview report/);assert.match(settings,/Close<\/button>/);assert.match(settings,/Resets, Claude and history/);assert.match(settings,/No chat text, file paths, account details or tokens\./,"privacy exclusions stay visible inside the report preview");
assert.match(settingsCss,/\.dash-setting-row\+\.dash-setting-row\{border-top:1px solid var\(--d-edge\);\}/,"Settings rows use the hairline edge token");// Removed: the switch control (.dash-toggle) is gone; Settings uses segmented buttons, so the indigo on-switch assertions no longer apply.
assert.match(source,/open_reset_actions/);assert.doesNotMatch(source,/__branchglanceDocumentGeneration/);
assert.doesNotMatch(source,/X-Branchglance-Settings-Token|settingsToken/,"dashboard never reads or stores the Claude settings token");

dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true},{id:"display-2",label:"Desktop",selected:false}];
assert.match(dashboard.settingsHTML(),/<span class="dash-setting-label">Monitor<\/span>/,"two monitors keep the Monitor label");
dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true}];

// "Set plan" in Insights opens the Settings tab.
dashboard.state.tab="insights";
events.click({target:{closest:selector=>selector==="[data-dashboard-action]"?{dataset:{dashboardAction:"set-plan"}}:null}});
assert.equal(dashboard.state.tab,"settings","Set plan switches to the Settings tab");

// Set plan for Codex opens Settings and focuses the Codex input, not the first field.
assert.match(source,/data-dashboard-action="set-plan" data-dashboard-plan-provider="/,"the page offers Set plan price for an unpriced provider");
values.delete("branchglancePlanPrice.Codex");
{
  const codexInput={focus(){this.focused=true;},scrollIntoView(){this.scrolled=true;}},claudeInput={focus(){this.focused=true;},scrollIntoView(){this.scrolled=true;}};
  tabNodes['#dashboard-settings [data-dashboard-plan="Codex"]']=codexInput;tabNodes['#dashboard-settings [data-dashboard-plan="Claude"]']=claudeInput;
  dashboard.state.open=true;dashboard.state.tab="insights";
  events.click({target:{closest:selector=>selector==="[data-dashboard-action]"?{dataset:{dashboardAction:"set-plan",dashboardPlanProvider:"Codex"}}:null}});
  assert.equal(dashboard.state.tab,"settings","Set plan for Codex switches to Settings");
  assert.equal(codexInput.focused,true,"Set plan for Codex focuses the Codex input");
  assert.equal(codexInput.scrolled,true,"the focused input is scrolled into view");
  assert.notEqual(claudeInput.focused,true,"the Claude input is not focused");
}

// Placement actions use the widget's synchronization helpers and refresh the revision before the next write.
{
  const calls=[];let lock={locked:false,expanded:false,revision:10,keepOpen:false,keepOpenRevision:0};
  let monitors=[{id:"display-1",selected:true,label:"Laptop"},{id:"display-2",selected:false,label:"Desktop"}];
  window.pywebview={api:{
    recenter:async()=>{lock={...lock,revision:lock.revision+1};return monitors;},
    get_widget_lock:async()=>lock,get_monitors:async()=>monitors,
    set_widget_lock:async(locked,_expanded,_height,revision)=>{calls.push(["lock",revision]);lock={...lock,locked,revision:revision+1};return lock;},
    select_monitor:async id=>{calls.push(["native-select",id]);monitors=monitors.map(row=>({...row,selected:row.id===id}));return monitors;}
  }};
  let inspectionWidthRefreshes=0;
  window.tokenTrackerRecenter=async()=>{await window.pywebview.api.recenter();return true;};
  window.tokenTrackerSelectMonitor=async id=>{inspectionWidthRefreshes++;return window.pywebview.api.select_monitor(id);};
  dashboard.state.lock=lock;dashboard.state.monitors=monitors;dashboard.state.settingsError=false;
  dashboard.state.lock={...lock,locked:false};
  await dashboard.chooseMonitor("display-2");
  assert.equal(inspectionWidthRefreshes,1,"monitor selection goes through the helper that refreshes inspection layout");
  assert.equal(dashboard.state.monitors.find(row=>row.selected).id,"display-2");
  window.pywebview.api.set_inspection_hotkey=async choice=>({ok:false,choice,status:"unavailable"});
  window.pywebview.api.get_inspection_hotkey=async()=>({choice:"ctrl_alt_t",status:"unavailable"});
  dashboard.state.inspection={choice:"ctrl_shift_t",status:"registered"};
  await dashboard.setInspectionHotkey("ctrl_alt_t");
  assert.deepEqual(dashboard.state.inspection,{choice:"ctrl_alt_t",status:"unavailable"},"shortcut readback reflects the persisted choice after registration failure");
  assert.match(dashboard.settingsHTML(),/data-inspection-hotkey="ctrl_alt_t" aria-pressed="true"/);
  assert.match(dashboard.settingsHTML(),/In use by another app/);
  dashboard.state.monitors=[{id:"display-1",selected:true,label:"Laptop"}];dashboard.state.lock=null;
  delete window.pywebview;delete window.tokenTrackerRecenter;delete window.tokenTrackerSelectMonitor;
}

// Settings > Widget: Hold position writes the widget lock with the revision it read.
{
  const calls=[];let lock={locked:true,expanded:false,revision:7},fail=false;
  window.pywebview={api:{
    get_widget_lock:async()=>lock,select_monitor:async()=>[],
    set_widget_lock:async(locked,expanded,height,revision)=>{calls.push([locked,expanded,height,revision]);if(fail)throw new Error("disk full");lock={locked,expanded,revision:revision+1};return lock;}
  }};
  const pressed=value=>new RegExp(`data-dashboard-lock="${value}" aria-pressed="true"`);
  dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true},{id:"display-2",label:"Desktop",selected:false}];
  dashboard.state.lock=lock;dashboard.state.placementError="";
  assert.match(dashboard.settingsHTML(),pressed("on"),"a lock saved earlier shows as On");
  await dashboard.setHoldPosition(false);
  assert.deepEqual(calls.pop(),[false,false,null,7]);assert.match(dashboard.settingsHTML(),pressed("off"));
  assert.doesNotMatch(dashboard.settingsHTML(),/data-dashboard-action="monitor" disabled/,"off frees the Monitor row");
  await dashboard.setHoldPosition(true);
  assert.deepEqual(calls.pop(),[true,false,null,8]);assert.match(dashboard.settingsHTML(),pressed("on"));
  assert.match(dashboard.settingsHTML(),/data-dashboard-action="monitor" disabled/,"on holds the Monitor row");
  fail=true;await dashboard.setHoldPosition(false);
  assert.match(dashboard.settingsHTML(),/dash-setting-error" role="alert">Hold position could not be saved\./);
  assert.match(dashboard.settingsHTML(),pressed("on"),"a failed save keeps what is saved");
  window.pywebview={api:{}};
  assert.doesNotMatch(dashboard.settingsHTML(),/data-dashboard-lock|Hold position<\/span>/,"no bridge, no row");
  dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true}];dashboard.state.lock=null;dashboard.state.placementError="";
  delete window.pywebview;
}

// Persisted All migrates to the supported 30-day range; provider selection scopes each section.
values.set("branchglanceInsightsRange","all");
assert.equal(dashboard.storedRange(),"30d");assert.equal(values.get("branchglanceInsightsRange"),"30d");
// A locked widget cannot change monitor, and the row says why.
dashboard.state.lock={locked:true};
assert.doesNotMatch(dashboard.settingsHTML(),/data-dashboard-action="monitor"/,"one monitor renders no select");
dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true},{id:"display-2",label:"Desktop",selected:false}];
assert.match(dashboard.settingsHTML(),/data-dashboard-action="monitor" disabled/,"a locked two-monitor layout disables the select");assert.match(dashboard.settingsHTML(),/Turn off Hold position to move it/);
dashboard.state.monitors=[{id:"display-1",label:"Laptop",selected:true}];
dashboard.state.lock=null;
dashboard.state.insights={generatedAt:new Date(fixedNow-120000).toISOString(),providers:[provider("Claude")]};
dashboard.state.loading=false;dashboard.state.loadError=false;
assert.match(dashboard.statusText(),/Updated 2m ago/);

// Tabs use roving focus, arrows/Home/End select the tab, and close restores the opener.
const tabEvent={key:"End",target:{closest:selector=>selector.includes("role=tab")?{dataset:{dashboardTab:"insights"}}:null},preventDefault(){this.prevented=true;}};
events.keydown(tabEvent);
assert.equal(dashboard.state.tab,"settings");assert.equal(tabNodes["#dashboard-tab-settings"].tabIndex,0);
tabEvent.key="Home";tabEvent.target={closest:selector=>selector.includes("role=tab")?{dataset:{dashboardTab:"settings"}}:null};events.keydown(tabEvent);
assert.equal(dashboard.state.tab,"insights");assert.equal(tabNodes["#dashboard-tab-insights"].tabIndex,0);
events.click({target:{closest:selector=>selector==="[data-dashboard-tab]"?{dataset:{dashboardTab:"settings"}}:null}});
assert.equal(dashboard.state.tab,"settings","native Enter/Space button activation reaches the tab click handler");
events.click({target:{closest:selector=>selector==="[data-dashboard-tab]"?{dataset:{dashboardTab:"insights"}}:null}});
const insightsOpener={id:"dashboard-open",focus(){this.restored=true;document.activeElement=this;}},settingsOpener={id:"dashboard-settings-open",focus(){this.restored=true;document.activeElement=this;}};document.activeElement=insightsOpener;
window.TokenTrackerDashboard.open({tab:"insights"});
flushAnimationFrames();
assert.equal(tabNodes["#dashboard-tab-insights"].focused,true);
window.TokenTrackerDashboard.close();assert.notEqual(document.activeElement,insightsOpener,"focus waits for the next animation frame after closing");flushAnimationFrames();assert.equal(document.activeElement,insightsOpener,"the dashboard close control restores the Insights opener");
document.activeElement=settingsOpener;window.TokenTrackerDashboard.open({tab:"settings"});flushAnimationFrames();window.TokenTrackerDashboard.close();assert.notEqual(document.activeElement,settingsOpener,"Escape focus restoration waits for the next animation frame");flushAnimationFrames();assert.equal(document.activeElement,settingsOpener,"closing with Escape restores the Settings opener");
{
  let selections=0;window.pywebview={api:{select_monitor:async id=>{selections++;assert.equal(id,"display-2");return [];}}};
  window.tokenTrackerSelectMonitor=id=>window.pywebview.api.select_monitor(id);
  const select={value:"display-2",dataset:{dashboardAction:"monitor"}};
  events.change({target:select});
  await new Promise(resolve=>globalThis.setImmediate(resolve));
  assert.equal(selections,1,"one Settings monitor change sends exactly one native selection");
  delete window.pywebview;delete window.tokenTrackerSelectMonitor;
}

console.log("Insights and Settings dashboard contracts passed");

// Every Insights attempt has a bounded signal; the header Refresh button retries a failed load.
let timedOptions=null,insightCalls=0;
context.fetch=async(url,options={})=>{if(String(url).startsWith("/api/ledger"))return {ok:false,status:503};if(String(url).startsWith("/api/insights")){timedOptions=options;insightCalls++;return {ok:false,status:503};}return {ok:false,status:503};};
dashboard.state.insights=null;dashboard.state.loadError=false;dashboard.state.range="30d";
await dashboard.loadInsights();
assert.equal(timedOptions.signal.timeout,12000,"Insights fetch uses AbortSignal.timeout");
assert.equal(dashboard.state.loadError,true,"failed initial load is reported");
const callsBeforeRetry=insightCalls;
events.click({target:{closest:selector=>selector==="#dashboard-refresh"?{}:null}});
await new Promise(resolve=>globalThis.setTimeout(resolve,0));
assert.ok(insightCalls>callsBeforeRetry,"Refresh starts a retry after failure");

// A Settings preference update preserves the read-only reset summary and restores focus to its initiating control.
{
  // A minimal DOM: nodes with ordered children, remove/before/after, and a move counter.
  const mk=(name,extra={})=>({name,parentNode:null,childNodes:[],moves:0,...extra,
    remove(){const p=this.parentNode;if(p){p.childNodes.splice(p.childNodes.indexOf(this),1);this.parentNode=null;}},
    insert(at,nodes){for(const n of nodes){n.remove?.();n.parentNode=this.parentNode;n.moves++;this.parentNode.childNodes.splice(at++,0,n);}},
    before(...nodes){this.insert(this.parentNode.childNodes.indexOf(this),nodes);},
    after(...nodes){this.insert(this.parentNode.childNodes.indexOf(this)+1,nodes);}});
  const columns=()=>{const cols=mk("cols"),control={dataset:{dashboardAction:"lock"},focus(){this.focused=true;}},inspection={dataset:{inspectionHotkey:"ctrl_alt_t"},focus(){this.focused=true;}};const nodes=[mk("widget",{control,inspection}),mk("group",{querySelector(){return null;}}),mk("about")];nodes.forEach(n=>{n.parentNode=cols;cols.childNodes.push(n);});return cols;};
  const find=(cols,name)=>cols?.childNodes.find(n=>n.name===name)||null;
  const root={dataset:{},addEventListener(){}};
  const insightPanel=null;
  let cols=null,replaced=0;
  const settings={querySelector(selector){if(selector===".dash-reset-group")return find(cols,"group");if(selector==="iframe.reset-embed")return find(cols,"group")?.frame||null;if(selector.includes("data-dashboard-action"))return find(cols,"widget")?.control||null;if(selector.includes("data-inspection-hotkey"))return find(cols,"widget")?.inspection||null;return null;},replaceChildren(fragment){cols=fragment.cols;replaced++;}};
  const docs={activeElement:{dataset:{dashboardProvider:"Codex"}},querySelector(selector){return selector==="#dashboard-settings"?settings:selector==="#dashboard-insights"?insightPanel:selector==="#dashboard-view"?root:null;},querySelectorAll:()=>[],addEventListener(){}};
  const win={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},dispatchEvent(){}};
  const ctx={window:win,document:docs,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://localhost"},fetch:async()=>({ok:false}),setInterval:()=>1,clearInterval(){},requestAnimationFrame:fn=>fn(),cancelAnimationFrame(){},Event};
  docs.createElement=tag=>{assert.equal(tag,"template");const template={content:null,set innerHTML(_value){const c=columns();template.content={cols:c,querySelector:sel=>sel===".dash-reset-group"?find(c,"group"):null};}};return template;};
  vm.createContext(ctx);vm.runInContext(source,ctx);
  const local=win.__tokenTrackerDashboardTest;local.state.open=true;local.state.range="7d";local.state.insights={range:"7d",providers:[provider("Claude"),provider("Codex")]};
  local.state.tab="settings";local.state.settingsLoaded=true;docs.activeElement={dataset:{dashboardAction:"lock"}};local.state.renderKey="";
  win.TokenTrackerDashboard.render();
  const mountedGroup=find(cols,"group");
  assert.equal(replaced,1,"first Settings render mounts the whole panel");
  docs.activeElement={dataset:{dashboardAction:"lock"}};local.state.lock={locked:true};local.state.settingsRenderKey="";win.TokenTrackerDashboard.render();
  assert.equal(replaced,2,"a preference update rerenders the read-only reset summary");
  assert.notEqual(find(cols,"group"),mountedGroup,"the read-only summary is rendered from current Settings state");
  assert.equal(settings.querySelector("iframe.reset-embed"),null,"the parent Settings panel has no writable reset iframe");
  assert.deepEqual(cols.childNodes.map(n=>n.name),["widget","group","about"],"siblings are replaced in their original order");
  assert.equal(find(cols,"widget").control.focused,true,"settings rerender returns focus to the control that triggered it");
  win.pywebview={api:{get_inspection_hotkey(){},set_inspection_hotkey(){}}};
  docs.activeElement={dataset:{inspectionHotkey:"ctrl_alt_t"}};local.state.inspection={choice:"ctrl_alt_t",status:"unavailable"};local.state.settingsRenderKey="";win.TokenTrackerDashboard.render();
  assert.equal(find(cols,"widget").inspection.focused,true,"inspection shortcut choice keeps focus across the status rerender");
  assert.match(local.settingsHTML(),/In use by another app/,"an unavailable persisted shortcut reports its registration state beside the row");
  local.state.source="Claude";local.state.settingsRenderKey="";win.TokenTrackerDashboard.render();
  assert.equal(replaced,4,"the read-only reset summary stays mounted in the Settings panel");
}

// Accepted data stays labeled with its captured range during a later request.
let resolvePending;
dashboard.state.range="7d";
dashboard.state.metric="tokens";
context.fetch=async url=>String(url).startsWith("/api/ledger")?{ok:false}:String(url).includes("range=7d")?{ok:true,json:async()=>({range:"7d",providers:[provider("Claude")]})}:{ok:false};
await dashboard.loadInsights();
context.fetch=url=>String(url).startsWith("/api/ledger")?Promise.resolve({ok:false}):new Promise(resolve=>{resolvePending=resolve;});
dashboard.state.range="30d";
const pending=dashboard.loadInsights();
assert.equal(dashboard.pageView().range,"7d","the last accepted range stays on screen while the next one loads");
assert.match(dashboard.statusText(),/Updating/);
resolvePending({ok:true,json:async()=>({range:"30d",providers:[provider("Claude")]})});
await pending;
assert.equal(dashboard.pageView().range,"30d");
// A mismatched response cannot be accepted as the requested period.
dashboard.state.range="7d";dashboard.state.insights=null;
let replies=[{ok:true,json:async()=>({range:"30d",providers:[provider("Wrong")]})},{ok:true,json:async()=>({providers:[{name:"Fallback",tracked31Days:5,activity:[{date:dateOffset(0),value:5}]}]})}];
context.fetch=async url=>String(url).startsWith("/api/ledger")?{ok:false}:replies.shift();
await dashboard.loadInsights();
assert.equal(dashboard.state.insights.providers[0].name,"Fallback");
assert.match(dashboard.statusText(),/Insights unavailable, daily fallback/,"the fallback is named in the status line");

// Closing invalidates in-flight requests even if the network responds later.
let late;
context.fetch=url=>String(url).startsWith("/api/ledger")?Promise.resolve({ok:false}):new Promise(resolve=>{late=resolve;});
const inflight=dashboard.loadInsights();
const before=dashboard.state.insights;
window.TokenTrackerDashboard.close();
late({ok:true,json:async()=>({range:"7d",providers:[provider("Late")]})});
await inflight;
assert.equal(dashboard.state.insights,before);

// A provider or a day without a price keeps the priced rest, and the unpriced rows stay unknown.
view=usageView([
  {...provider("Claude"),series:[{date:dateOffset(1),apiEquivalentCost:50},{date:dateOffset(0),apiEquivalentCost:1}]},
  {...provider("Codex"),series:[{date:dateOffset(1),apiEquivalentCost:null},{date:dateOffset(0),apiEquivalentCost:1}]}
],{range:"7d"});
assert.equal(sumBy(view.M.facts,"usd"),52);
assert.equal(view.M.facts.filter(f=>f.usd===null).length,1);
// A failed refresh cannot replace a trusted period with lower-quality fallback data.
dashboard.state.insights={range:"7d",providers:[provider("Trusted")]};
const trusted=dashboard.state.insights;
context.fetch=async()=>({ok:false});
await dashboard.loadInsights();
assert.equal(dashboard.state.insights,trusted);
assert.equal(dashboard.pageView().notes[0].text,"Update failed","the page names the failure above the trusted data");
assert.equal(dashboard.pageView().notes[0].title,"Use Refresh to retry.");
assert.match(dashboard.statusText(),/^Update failed\. Use Refresh to retry\./,"status-line path carries the same retry hint");
// Initial cached snapshot remains visibly marked as fallback after a failed request.
dashboard.state.insights=null;dashboard.state.snapshot={providers:[{name:"Cached",tracked31Days:7,activity:[]}]};
await dashboard.loadInsights();
assert.match(dashboard.statusText(),/Insights unavailable, daily fallback/,"the cached snapshot is marked as fallback in the status line");

// Exercise asynchronous cross-fades and focus/scroll without a browser.
const scheduled=new Map(),frames=[];let nextTimer=0;
const listeners={},classes=new Set(),tipClasses=new Set();
const content={classList:{add:x=>classes.add(x),remove:x=>classes.delete(x)}};
const tip={replaceChildren(){},classList:{add:x=>tipClasses.add(x),remove:x=>tipClasses.delete(x)},style:{},setAttribute(k,v){this[k]=v;},getBoundingClientRect:()=>({width:100,height:40})};
const root={dataset:{},addEventListener:(name,fn)=>{listeners[name]=fn;}};
const docs={querySelector:sel=>({"#dashboard-content":content,"#dashboard-view":root,"#dash-tooltip":tip}[sel]||null),querySelectorAll:()=>[],addEventListener(){},createElement:tag=>({tagName:tag,style:{},classList:{add(){},remove(){}}})};
const winListeners={},win={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener:(name,fn)=>{winListeners[name]=fn;},innerWidth:800,innerHeight:600};
const fake={window:win,document:docs,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://localhost"},fetch:async()=>({ok:false}),setTimeout:fn=>{const id=++nextTimer;scheduled.set(id,fn);return id;},clearTimeout:id=>scheduled.delete(id),setInterval:()=>1,clearInterval(){},requestAnimationFrame:fn=>frames.push(fn),cancelAnimationFrame(){}};
vm.createContext(fake);vm.runInContext(source,fake);
const ui=win.__tokenTrackerDashboardTest;ui.state.open=true;ui.state.range="30d";ui.state.tab="insights";
ui.setRange("7d");ui.setRange("30d");
for(const fn of scheduled.values())fn();scheduled.clear();
assert.equal(ui.state.range,"30d","latest range cancels a pending fade");
win.TokenTrackerDashboard.selectTab("settings");win.TokenTrackerDashboard.selectTab("insights");
for(const fn of scheduled.values())fn();scheduled.clear();
assert.equal(ui.state.tab,"insights","latest tab cancels a pending fade");
// Existing fallback refreshes from a newer stats snapshot, retaining it if the next refresh fails.
dashboard.state.insights=dashboard.normalizeStats({providers:[{name:"Old",tracked31Days:2,activity:[]}]});
dashboard.state.range="30d";
let fallbackResponses=[{ok:false},{ok:true,json:async()=>({providers:[{name:"New",tracked31Days:3,activity:[]}]})}];
context.fetch=async url=>String(url).startsWith("/api/ledger")?{ok:false}:fallbackResponses.shift();
await dashboard.loadInsights();
assert.equal(dashboard.state.insights.providers[0].name,"New");
const latestFallback=dashboard.state.insights;
context.fetch=async()=>({ok:false});
await dashboard.loadInsights();
assert.equal(dashboard.state.insights,latestFallback);
assert.equal(dashboard.state.loadError,true);


// Insights refresh: an identical payload keeps the data the panel was drawn from.
{
  const responses=[];
  const ctx={window:{__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},TokenTrackerFormatModel:({model})=>String(model)},
    document:{querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){}},Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://localhost"},
    setTimeout:fn=>{fn();return 0;},clearTimeout(){},setInterval:()=>1,clearInterval(){},
    fetch:async url=>String(url).startsWith("/api/ledger")?{ok:false,status:503,json:async()=>({})}:responses.shift()||{ok:false,status:404,json:async()=>({})}};
  vm.createContext(ctx);vm.runInContext(source,ctx);
  const ui=ctx.window.__tokenTrackerDashboardTest;
  ui.state.open=true;ui.state.range="30d";ui.state.metric="tokens";ui.state.tab="insights";
  const payload=()=>({range:"30d",generatedAt:"2026-10-30T10:00:00.000Z",providers:[
    {name:"Claude",totals:{tokens:1000,apiEquivalentCost:null},series:[{date:"2026-10-29",tokens:400},{date:"2026-10-30",tokens:600}],models:[]},
    {name:"Codex",totals:{tokens:500,apiEquivalentCost:null},series:[{date:"2026-10-30",tokens:500}],models:[]}]});
  responses.push({ok:true,json:async()=>payload()});
  await ui.loadInsights();
  const drawn=ui.pageView().M,version=ui.state.version;
  responses.push({ok:true,json:async()=>payload()});
  await ui.loadInsights();
  assert.equal(ui.state.version,version,"identical payload is not a new version");
  assert.equal(ui.pageView().M,drawn,"and the page model is reused");
  responses.push({ok:true,json:async()=>({...payload(),generatedAt:"2026-10-30T10:02:00.000Z"})});
  await ui.loadInsights();
  assert.equal(ui.pageView().M,drawn,"a timestamp-only refresh keeps the panel");
  assert.equal(ui.state.insights.generatedAt,"2026-10-30T10:02:00.000Z","freshness stamp is carried forward");
  const changed=payload();changed.providers[0].series[0].tokens+=1;
  responses.push({ok:true,json:async()=>changed});
  await ui.loadInsights();
  assert.notEqual(ui.pageView().M,drawn,"changed payload rebuilds");
}
// Provider permissions do not speculate about how to enable a hidden provider.
{
  dashboard.state.policy={schemaVersion:1,generation:"hidden",origin:"defaults",policyFile:"absent",providers:[{name:"Codex",show:true,collect:true,send:false,sendOrigin:"provider_env",capabilities:{greet:true,continue:true}},{name:"Claude",show:false,collect:false,send:false,sendOrigin:"default",capabilities:{greet:true,continue:false}}]};
  assert.doesNotMatch(dashboard.settingsHTML(),/dash-add-provider|Add Claude to track its agents too/);assert.match(dashboard.settingsHTML(),/Turned off/);
  dashboard.state.policy={schemaVersion:1,generation:"both",origin:"defaults",policyFile:"absent",providers:[{name:"Codex",show:true,collect:true,send:false,sendOrigin:"provider_env",capabilities:{greet:true,continue:true}},{name:"Claude",show:true,collect:true,send:false,sendOrigin:"default",capabilities:{greet:true,continue:false}}]};
  assert.doesNotMatch(dashboard.settingsHTML(),/dash-add-provider/);assert.doesNotMatch(dashboard.settingsHTML(),/Turned off/);
}

console.log("Insights view contracts passed");

// Agent counts: distinct threads under a selection, filtered like the rows.
{
  const core=new Function(source.slice(source.indexOf("/* insights-core:start */"),source.indexOf("/* insights-core:end */"))+";return InsightsCore;")();
  const start=Math.floor(Date.parse("2026-12-20T00:00:00")/1000);
  const payload={range:{name:"7d",start,localStart:start,end:start+3*86400},tagged:true,
    models:[["Claude","opus"],["Claude","sonnet"],["Codex","sol"]],kinds:["lead","review"],
    chats:[{id:null,provider:null,title:null,group:"other"},{id:"a",provider:"Claude",title:"A",group:null},{id:"b",provider:"Claude",title:"B",group:null}],
    columns:["h","model","kind","chat","past","requests","tokOut","tokNew","tokRead","costOut","costNew","costRead","flags"],rows:[],jobColumns:[],jobs:[],
    // agent 0 leads chat a on two models; 1 leads and reviews; 2 reviews from a chat past the cap; 3 reviews in chat b.
    agents:[[0,1,0,0,[1,2,30]],[0,1,1,0,[31]],[1,2,0,0,[1]],[1,2,0,1,[50]],[2,0,2,1,[2]],[3,2,1,1,[30]]]};
  const M=core.decode(payload),hidden=core.decode(payload,{hiddenChats:new Set(["Claude:b"])});
  const count=(sels,model=M)=>core.agentCount(model,sels,list=>core.combine(list,s=>core.weight(s,false)));
  const [day0,day1]=["b:0","b:1"],part=`s:0_${M.agents[0].q}`;
  assert.equal(count(["k:Lead"]),2,"an agent on two models and many hours counts once");
  assert.equal(count(["k:Review"]),3,"one agent counts in each kind it did");
  assert.equal(count([]),4,"so kind counts are not summed");
  assert.equal(count(["m:opus"]),2);assert.equal(count([day0]),3);assert.equal(count([part]),3);assert.equal(count([`q:${M.agents[0].q}`,"k:Lead"]),2);
  assert.equal(count(["r:opus|Review"]),1);assert.equal(count(["c:Claude:a"]),1);assert.equal(count(["p:Codex"]),1);assert.equal(count([`t:${start+3600}`]),2);
  assert.equal(count(["m:sonnet","k:Review"]),1,"two types narrow");
  assert.equal(count(["m:opus","m:sonnet","k:Review"]),2,"one type adds, another narrows");
  assert.equal(count([day1,"c:Claude:a","k:Lead"]),1);
  assert.equal(count(["x:0","k:Lead"]),null,"no count for a part of an answer");
  assert.equal(count(["over100k:1"]),null,"nor for a filter the entries cannot answer");
  assert.equal(count(["c:other"]),1,"a chat past the cap is under Other");
  assert.equal(count(["c:other"],hidden),3,"as is a hidden one");
  assert.equal(count(["c:Claude:b"],hidden),0);
  const {agents,...without}=payload,none=core.decode(without);
  assert.equal(none.agents,null);assert.equal(count(["k:Lead"],none),null,"missing agents is no count, not zero");
  assert.equal(core.agentText("Lead",23),"23 chats");assert.equal(core.agentText("Lead",1),"1 chat");assert.equal(core.agentText("Your chats",2),"2 chats");
  assert.equal(core.agentText("Review",32),"32 agents");assert.equal(core.agentText("Review",1),"1 agent");assert.equal(core.agentText("Review",0),"");assert.equal(core.agentText("Lead",null),"");
}
