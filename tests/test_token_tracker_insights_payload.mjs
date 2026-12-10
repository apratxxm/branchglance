import assert from "node:assert/strict";
import fs from "node:fs";
import { readCss } from "./css_text.mjs";
import vm from "node:vm";

// Live payload shape from /api/insights (contract): unpriced models, zero sessions, 30-day series.
const root=new URL("../token_tracker/static/",import.meta.url);
const source=fs.readFileSync(new URL("dashboard.js",root),"utf8");
const css=readCss(new URL("dashboard.css",root));
const page=fs.readFileSync(new URL("runway.html",root),"utf8");
const values=new Map();
let responseQueue=[];
const localStorage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value))};
const document={querySelector(){return null;},querySelectorAll(){return [];},addEventListener(){}};
const window={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},TokenTrackerFormatModel:({model})=>String(model).replace(/^claude-(opus|sonnet|haiku)-([0-9.]+).*$/i,(_,family,version)=>family[0].toUpperCase()+family.slice(1)+" "+version).replace(/^gpt-([0-9.]+)-([a-z]+).*$/i,(_,version,family)=>"GPT-"+version+" "+family[0].toUpperCase()+family.slice(1))};
const context={window,document,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://127.0.0.1:8765"},requestAnimationFrame:f=>f(),setTimeout:(f)=>f(),fetch:async url=>String(url).startsWith("/api/ledger")?{ok:false,status:503}:responseQueue.shift()||{ok:false,status:404,json:async()=>({})}};
vm.createContext(context);vm.runInContext(source,context);
const dashboard=window.__tokenTrackerDashboardTest;

const today=new Date();today.setHours(12,0,0,0);
const dateOffset=days=>{const d=new Date(today.getTime()-days*86400000);return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;};
const series=(tokens)=>Array.from({length:30},(_,index)=>({date:dateOffset(29-index),tokens:tokens/30+index,apiEquivalentCost:null}));
const livePayload=(overrides={})=>({range:"30d",generatedAt:today.toISOString(),providers:[
  {name:"Claude",totals:{tokens:3.2e9,apiEquivalentCost:null,sessions:0,subagentsActive:0,activeHours:0,cacheHitRate:null},previous:null,series:series(3.2e9),models:[{name:"claude-opus-5.5",tokens:3.2e9,apiEquivalentCost:null}],limitPeaks:{fiveHour:null,weekly:null}},
  {name:"Codex",totals:{tokens:0.37e9,apiEquivalentCost:null,sessions:0,subagentsActive:0,activeHours:0,cacheHitRate:null},previous:null,series:series(0.37e9),models:[{name:"gpt-6-luna",tokens:0.37e9,apiEquivalentCost:null}],limitPeaks:{fiveHour:null,weekly:null}},
],...overrides});

// Load the payload through the real fetch path so the metric resolves exactly as in the widget.
responseQueue=[{ok:true,json:async()=>livePayload()}];
dashboard.state.metric="cost";dashboard.state.range="30d";
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"tokens","unpriced payload switches the toggle to Tokens");

// (1) Hero shows the tokens headline, never an empty or "not available" cost hero.
let html=dashboard.insightsHTML();
assert.match(html,/class="dash-hero"/);
assert.match(html,/<strong class="dash-hero-number">3\.57<span class="dash-hero-mag">B<\/span><\/strong><span class="sr-only"> tokens<\/span>/);
assert.match(html,/Tokens over 30 days/);
assert.doesNotMatch(html,/not available|dash-hero-currency/);

// (2) Chart renders from series in the active metric.
assert.match(html,/class="dash-chart"/);
assert.match(html,/<rect class="dash-bar claude"/);assert.match(html,/<rect class="dash-bar codex"/);
// Stacked bars: one bar per provider per nonzero day; Codex sits on Claude, and each day's stack stays inside the plot.
{
  const groups=[...html.matchAll(/<g class="dash-point"[^>]*data-index="(\d+)"[^>]*>([\s\S]*?)<rect class="dash-hit"/g)].map(([,,body])=>[...body.matchAll(/<rect class="dash-bar (\w+)" x="[^"]*" y="([\d.]+)" width="[^"]*" height="([\d.]+)"\/>/g)].map(([,key,y,h])=>({key,top:Number(y),height:Number(h)})));
  assert.equal(groups.length,30);
  for(const bars of groups){assert.deepEqual(bars.map(bar=>bar.key),["claude","codex"]);assert.ok(Math.abs(bars[1].top+bars[1].height-bars[0].top)<0.05,"Codex stacks on Claude");for(const bar of bars)assert.ok(bar.top>=0.99&&bar.top+bar.height<=99.01,"bar inside the plot");}
  const heights=groups.map(bars=>bars.reduce((sum,bar)=>sum+bar.height,0));
  // Series days run oldest first. Day i totals 3.57e9/30 + 2i tokens (Claude 3.2e9/30 + i, Codex 0.37e9/30 + i).
  const totals=Array.from({length:30},(_,i)=>3.57e9/30+2*i);
  heights.forEach((height,i)=>assert.ok(Math.abs(height/heights[0]-totals[i]/totals[0])<0.01,"stack height is proportional to the day total"));
}
assert.match(html,/<span data-pane="usage" class="dash-chart-note">[^<]*a day on average, most on [^<]*<\/span>/,"the chart note gives the daily average and the peak day");
assert.equal((html.match(/class="dash-point"/g)||[]).length,30,"one hover point per series day");
assert.equal((html.match(/class="dash-point" tabindex="0"/g)||[]).length,1,"exactly one chart point is in the tab order");
assert.equal((html.match(/class="dash-point" tabindex="-1"/g)||[]).length,29,"the other points are out of the tab order");
const hitRects=markup=>[...markup.matchAll(/class="dash-hit" x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"/g)].map(m=>m.slice(1).map(Number));
function checkHits(markup,count){
  const hits=hitRects(markup);assert.equal(hits.length,count);
  if(!count)return;
  assert.equal(hits[0][0],0);assert.ok(Math.abs(hits.at(-1)[0]+hits.at(-1)[2]-668)<0.2);
  for(const [,y,,height] of hits){assert.equal(y,1);assert.equal(height,98);}
  for(let i=1;i<hits.length;i++)assert.ok(Math.abs(hits[i-1][0]+hits[i-1][2]-hits[i][0])<0.2);
  if(count>1){const step=668/count;for(let i=0;i<count;i++)assert.ok(Math.abs(hits[i][0]+hits[i][2]/2-(i+.5)*step)<0.11,"each day column is centred in its slot");}
}
checkHits(html,30);
for(const count of [1,2,0]){
  const payload=livePayload({providers:livePayload().providers.map(p=>({...p,series:p.series.slice(0,count)}))});
  dashboard.state.insights=payload;checkHits(dashboard.insightsHTML(),count);
}
dashboard.state.insights=livePayload();
assert.match(html,/role="group" aria-label="Daily tokens by provider"/,"the chart is named by its aria-label");

// (3) Reported zero figures stay visible beside non-zero tokens; missing fields stay unavailable.
assert.match(html,/<dt>sessions<\/dt><dd>0<\/dd>.*<dt>subagents<\/dt><dd>0<\/dd>.*<dt>active<\/dt><dd>0h<\/dd>/,"reported zero activity stays visible beside positive tokens");
assert.doesNotMatch(html,/<dt>from cache<\/dt>/,"a missing cache rate is left out, not shown as unavailable");
dashboard.state.insights=livePayload({providers:[{...livePayload().providers[0],totals:{...livePayload().providers[0].totals,tokens:3.2e9,sessions:null,subagentsActive:null,activeHours:null}}]});
const missingActivity=dashboard.insightsHTML();
for(const label of ["sessions","subagents","active"])assert.doesNotMatch(missingActivity,new RegExp(`<dt>${label}<\/dt>`),`${label} is left out when the builder has no source inputs`);
dashboard.state.insights=livePayload();

// (4) Model table shows when rows exist; limit panel hidden when peaks are null.
assert.match(html,/data-dashboard-view="models"[^>]*>Models</);assert.match(html,/Opus 5\.5/);assert.match(html,/GPT-6 Luna/);
assert.match(html,/<span>Tokens<\/span><span>Cost<\/span>/,"the model list has visible Tokens and Cost headers");
assert.equal((html.match(/class="dash-none" role="img" aria-label="No published price">\u2014/g)||[]).length,2,"each unpriced model has a cost placeholder");
assert.doesNotMatch(html,/dash-share/);
assert.equal((html.match(/class="dash-axis-value"/g)||[]).length,3);
assert.doesNotMatch(html,/<text class="dash-(axis-value|date)"/,"chart labels remain undistorted HTML");
assert.match(html,/data-dashboard-provider="Claude"[^>]*><span class="dash-provider-name">Claude<\/span><b>3\.20B<\/b>/);
assert.match(html,/data-dashboard-provider="Codex"[^>]*><span class="dash-provider-name">Codex<\/span><b>370M<\/b>/);
// Provider filtering lives in explicit chips beside the chart heading, not in the split table.
assert.match(html,/<button type="button" class="dash-provider claude" data-dashboard-provider="Claude" aria-pressed="true" title="Hide Claude">/,"the provider switch names the provider");assert.doesNotMatch(html,/dash-legend-toggle|dash-chip/);
// Removed: the "30d vs plan" column (and its sr-only definition) was replaced by the single planStat "plan value" summary item, covered in dashboard tests.
assert.ok(html.indexOf('dash-hero')<html.indexOf('dash-summary')&&html.indexOf('dash-summary')<html.indexOf('dash-views')&&html.indexOf('dash-views')<html.indexOf('data-pane="models"'),"section order: hero, summary, graphs");
assert.doesNotMatch(html,/Peak quota used|Quota used|dash-quota|data-quota-part|Peak \d+% in this range/,"no quota block in Insights");

// Models absent: the model table and empty panels are not rendered at all.
responseQueue=[{ok:true,json:async()=>livePayload({providers:livePayload().providers.map(p=>({...p,models:[]}))})}];
await dashboard.loadInsights();
html=dashboard.insightsHTML();
assert.match(html,/data-pane="models"[\s\S]*?Nothing recorded for this range\./,"with no model rows the Models graph says nothing was recorded");
assert.match(html,/class="dash-summary"/,"the summary stays when model rows are absent");
assert.match(html,/class="dash-chart"/);

// Non-zero sessions are shown.
responseQueue=[{ok:true,json:async()=>livePayload({providers:livePayload().providers.map((p,i)=>i===0?{...p,totals:{...p.totals,sessions:46,subagentsActive:18,activeHours:62}}:p)})}];
await dashboard.loadInsights();
html=dashboard.insightsHTML();
assert.match(html,/<dt>sessions<\/dt><dd>46<\/dd>.*<dt>subagents<\/dt><dd>18<\/dd>.*<dt>active<\/dt><dd>62h<\/dd>/);

// Priced payload keeps cost as the hero and chart metric; the toggle is not forced to Tokens.
responseQueue=[{ok:true,json:async()=>livePayload({providers:livePayload().providers.map(p=>({...p,totals:{...p.totals,apiEquivalentCost:12.5},series:p.series.map(r=>({...r,apiEquivalentCost:1}))}))})}];
dashboard.state.metric="cost";dashboard.state.metricExplicit=true;dashboard.state.range="30d";
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"cost");
html=dashboard.insightsHTML();
assert.match(html,/<strong class="dash-hero-number">\$/);assert.match(html,/role="group" aria-label="Daily API-equivalent cost by provider"/);

// Stats-only fallback with a cost-free window still shows tokens and no fake cost.
responseQueue=[{ok:false,status:404,json:async()=>({})},{ok:true,json:async()=>({generatedAt:today.toISOString(),providers:[{name:"Claude",tracked31Days:1200,cache:{percent:null},activity:[{date:dateOffset(0),value:1200}],modelUsage:[]}]})}];
dashboard.state.metric="cost";dashboard.state.range="24h";dashboard.state.insights=null;
await dashboard.loadInsights();
html=dashboard.insightsHTML();
assert.doesNotMatch(html,/<strong class="dash-hero-number">\$/,"no cost hero without a cost");
assert.match(html,/dash-hero-number">1\.20<span class="dash-hero-mag">K<\/span><\/strong><span class="sr-only"> tokens/);
assert.match(html,/latest recorded date/,"fallback describes daily coverage rather than rolling 24 hours");
assert.match(dashboard.statusText(),/Insights unavailable, daily fallback/,"stats fallback reports Insights unavailable, not a failed refresh");
assert.doesNotMatch(html,/Update failed/);
assert.match(html,/class="dash-views"/,"one recorded day remains inspectable");
// Snapshot-only fallback (both endpoints fail) reports the same way; with no snapshot the real failure remains.
responseQueue=[{ok:false,status:404,json:async()=>({})},{ok:false,status:404,json:async()=>({})}];
dashboard.state.insights=null;dashboard.state.snapshot={generatedAt:today.toISOString(),providers:[{name:"Claude",tracked31Days:900,cache:{percent:null},activity:[{date:dateOffset(0),value:900}],modelUsage:[]}]};
await dashboard.loadInsights();
html=dashboard.insightsHTML();
assert.match(dashboard.statusText(),/Insights unavailable, daily fallback/,"snapshot fallback reports Insights unavailable");
assert.doesNotMatch(html,/Update failed/);
responseQueue=[{ok:false,status:404,json:async()=>({})},{ok:false,status:404,json:async()=>({})}];
dashboard.state.insights=null;dashboard.state.snapshot=null;
await dashboard.loadInsights();
assert.match(dashboard.insightsHTML(),/Usage could not be loaded\./,"no snapshot keeps the real failure");
assert.match(dashboard.insightsHTML(),/dash-status-line error/,"real failure keeps the error class");

// Partial cost: the cost hero stays, with a muted note naming the unpriced models (formatted names).
responseQueue=[{ok:true,json:async()=>livePayload({providers:livePayload().providers.map((p,i)=>({...p,totals:{...p.totals,apiEquivalentCost:i===0?9.25:null,costPartial:i===0,unpricedModels:i===0?["claude-haiku-5.5"]:[]},series:p.series.map((r,j)=>({...r,apiEquivalentCost:i===0&&j===0?1:null}))}))})}];
dashboard.state.metric="cost";dashboard.state.metricExplicit=true;dashboard.state.range="30d";
await dashboard.loadInsights();
html=dashboard.insightsHTML();
assert.match(html,/<strong class="dash-hero-number">\$/);
assert.doesNotMatch(html,/Recorded subtotal \/ estimate/,"the line under the hero figure is removed");
assert.match(html,/estimated, excl\. Codex/,"the unit line names the provider that is excluded from the cost total");
// Complete pricing: no note.
responseQueue=[{ok:true,json:async()=>livePayload({providers:livePayload().providers.map(p=>({...p,totals:{...p.totals,apiEquivalentCost:4,costPartial:false,unpricedModels:[]},series:p.series.map(r=>({...r,apiEquivalentCost:0.1}))}))})}];
await dashboard.loadInsights();
assert.doesNotMatch(dashboard.insightsHTML(),/dash-cost-note/);

// Layout: no fixed section heights, so sections flow up instead of leaving blank bands.
for(const selector of ["dash-hero","dash-views","dash-summary","dash-lower"]){
  const rule=css.match(new RegExp(`\\.${selector}\\{[^}]*\\}`))?.[0]||"";
  assert.doesNotMatch(rule,/(^|[;{])height:\d+px/,`.${selector} has no fixed height`);
}

// (5) Toolbar clock width follows the text in every compact notch mode, and loads after the per-mode widths.
const clockRule=css.match(/\[data-notch-mode\]\s+\.compact-toolbar #toolbar-clock\{[^}]*\}/)?.[0]||"";
assert.match(clockRule,/min-width:max-content/);assert.match(clockRule,/width:auto/);assert.match(clockRule,/white-space:nowrap/);
assert.ok(page.indexOf('href="runway_refined.css"')<page.indexOf('href="dashboard.css"'),"dashboard.css loads after the per-mode clock widths");

// 24h: hourly points (date is the local hour start) draw the chart with hour ticks, "now", chips and the Hourly note.
{
  const hours=Array.from({length:24},(_,i)=>({date:`2026-10-06T${String(i).padStart(2,"0")}:00:00+00:00`,tokens:1000*(i+1),apiEquivalentCost:(i+1)/10}));
  dashboard.state.insights=livePayload({range:"24h",providers:livePayload().providers.map(p=>({...p,series:hours}))});
  values.set("branchglanceClockFormat","24");
  const day=dashboard.insightsHTML();
  assert.match(day,/class="dash-views"/);assert.match(day,/role="group" aria-label="Hourly tokens by provider"/);
  assert.equal((day.match(/class="dash-hit"/g)||[]).length,24);
  for(const label of ["00:00","06:00","12:00","now"])assert.match(day,new RegExp(">"+label+"<"),"24-hour tick "+label);
  assert.match(day,/data-dashboard-provider="Claude" aria-pressed="true"/,"provider switches are available at 24h");
  assert.doesNotMatch(day,/dash-lower is-single is-day|dash-lower is-day/,"the 24h view is no longer chartless");
  values.set("branchglanceClockFormat","12");const twelve=dashboard.insightsHTML();
  for(const label of ["12 AM","6 AM","12 PM"])assert.match(twelve,new RegExp(">"+label+"<"),"12-hour tick "+label);
  values.delete("branchglanceClockFormat");
}

console.log("Insights payload contracts passed");
