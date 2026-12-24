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
const context={window,document,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://127.0.0.1:8765"},requestAnimationFrame:f=>f(),cancelAnimationFrame(){},setTimeout:(f)=>f(),fetch:async url=>String(url).startsWith("/api/ledger")?{ok:false,status:503}:responseQueue.shift()||{ok:false,status:404,json:async()=>({})}};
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
const load=async(...replies)=>{responseQueue=replies.map(value=>value?{ok:true,json:async()=>value}:{ok:false,status:404,json:async()=>({})});await dashboard.loadInsights();return dashboard.pageView();};
const sum=(facts,key,provider)=>facts.filter(f=>!provider||f.p===provider).reduce((total,f)=>total+(f[key]||0),0);
dashboard.state.metric="cost";dashboard.state.range="30d";
let view=await load(livePayload());
assert.equal(dashboard.state.metric,"tokens","unpriced payload switches the toggle to Tokens");

// (1) The page draws tokens, never a fake cost.
assert.equal(view.cost,false);assert.equal(view.M.n,30);assert.equal(view.M.facts.length,60,"one fact per provider per day");
assert.ok(view.M.facts.every(f=>f.usd===null),"no cost is invented");
assert.ok(view.M.buckets.every((bucket,i)=>!i||bucket.date>view.M.buckets[i-1].date),"days run oldest first");
assert.equal(Math.round(sum(view.M.facts,"t","Claude")),Math.round(3.2e9+435));
assert.equal(view.M.modelTotals.map(m=>m.name).join(),"Opus 5.5,GPT-6 Luna");
assert.ok(view.M.modelTotals.every(m=>m.usd===null));
assert.equal(view.M.tagged,false,"without history there are no job results");
assert.equal(view.M.jobs.length,0);

// (2) Priced payload keeps cost; the toggle is not forced to Tokens.
dashboard.state.metric="cost";dashboard.state.metricExplicit=true;
view=await load(livePayload({providers:livePayload().providers.map(p=>({...p,totals:{...p.totals,apiEquivalentCost:12.5},series:p.series.map(r=>({...r,apiEquivalentCost:1}))}))}));
assert.equal(dashboard.state.metric,"cost");assert.equal(view.cost,true);assert.equal(sum(view.M.facts,"usd"),60);

// (3) Partial cost keeps the priced part; the other provider stays unknown.
view=await load(livePayload({providers:livePayload().providers.map((p,i)=>({...p,series:p.series.map((r,j)=>({...r,apiEquivalentCost:i===0&&j===0?1:null}))}))}));
assert.equal(sum(view.M.facts,"usd"),1);
assert.equal(view.M.facts.filter(f=>f.usd===null).length,59);

// (4) Stats-only fallback with a cost-free window still shows tokens and no fake cost.
dashboard.state.metric="cost";dashboard.state.range="24h";dashboard.state.insights=null;
view=await load(null,{generatedAt:today.toISOString(),providers:[{name:"Claude",tracked31Days:1200,cache:{percent:null},activity:[{date:dateOffset(0),value:1200}],modelUsage:[]}]});
assert.equal(sum(view.M.facts,"t"),1200);assert.equal(dashboard.state.metric,"tokens");
assert.match(dashboard.statusText(),/Insights unavailable, daily fallback/,"stats fallback reports Insights unavailable, not a failed refresh");
assert.equal(view.notes.map(n=>n.text).join(),"From recent transcripts,Today only","a daily figure is not called 24 hours");
// Snapshot-only fallback (both endpoints fail) reports the same way; with no snapshot the real failure remains.
dashboard.state.insights=null;dashboard.state.snapshot={generatedAt:today.toISOString(),providers:[{name:"Claude",tracked31Days:900,cache:{percent:null},activity:[{date:dateOffset(0),value:900}],modelUsage:[]}]};
view=await load(null,null);
assert.match(dashboard.statusText(),/Insights unavailable, daily fallback/,"snapshot fallback reports Insights unavailable");
assert.ok(!view.notes.some(n=>n.fail));
dashboard.state.insights=null;dashboard.state.snapshot=null;
await load(null,null);
assert.equal(dashboard.statusText(),"Usage could not be loaded.","no snapshot keeps the real failure");

// Layout: no fixed section heights, so sections flow up instead of leaving blank bands.
for(const selector of ["iw","i-band","i-b"]){
  const rule=css.match(new RegExp(`\\.${selector}\\{[^}]*\\}`))?.[0]||"";
  assert.doesNotMatch(rule,/(^|[;{])height:\d+px/,`.${selector} has no fixed height`);
}

// (5) Toolbar clock width follows the text in every compact notch mode, and loads after the per-mode widths.
const clockRule=css.match(/\[data-notch-mode\]\s+\.compact-toolbar #toolbar-clock\{[^}]*\}/)?.[0]||"";
assert.match(clockRule,/min-width:max-content/);assert.match(clockRule,/width:auto/);assert.match(clockRule,/white-space:nowrap/);
assert.ok(page.indexOf('href="runway_refined.css"')<page.indexOf('href="dashboard.css"'),"dashboard.css loads after the per-mode clock widths");

// 24h: hourly points (date is the local hour start) make 24 hourly buckets.
{
  dashboard.state.range="24h";dashboard.state.insights=null;
  const hours=Array.from({length:24},(_,i)=>({date:`2026-10-06T${String(i).padStart(2,"0")}:00:00+00:00`,tokens:1000*(i+1),apiEquivalentCost:(i+1)/10}));
  const dayView=await load(livePayload({range:"24h",providers:livePayload().providers.map(p=>({...p,series:hours}))}));
  assert.equal(dayView.M.hourly,true);assert.equal(dayView.M.buckets.length,24);assert.equal(dayView.M.facts.length,48);
}

console.log("Insights payload contracts passed");
