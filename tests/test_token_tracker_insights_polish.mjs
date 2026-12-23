import assert from "node:assert/strict";
import fs from "node:fs";
import { readCss } from "./css_text.mjs";
import vm from "node:vm";
// Visible text of rendered markup (test helper; drops everything between < and >).
const visibleText=(html)=>{let out="",depth=0;for(const ch of String(html)){if(ch==="<")depth+=1;else if(ch===">"&&depth)depth-=1;else if(!depth)out+=ch;}return out;};

const root=new URL("../token_tracker/static/",import.meta.url);
const source=fs.readFileSync(new URL("dashboard.js",root),"utf8");
const css=readCss(new URL("dashboard.css",root));
const values=new Map();
let responseQueue=[];
const localStorage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key)};
const document={querySelector(){return null;},querySelectorAll(){return [];},addEventListener(){}};
const window={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},TokenTrackerFormatModel:({model})=>String(model).replace(/^claude-(opus|sonnet|haiku)-([0-9.]+).*$/i,(_,family,version)=>family[0].toUpperCase()+family.slice(1)+" "+version).replace(/^gpt-([0-9.]+)-([a-z]+).*$/i,(_,version,family)=>"GPT-"+version+" "+family[0].toUpperCase()+family.slice(1))};
const context={window,document,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://127.0.0.1:8765"},requestAnimationFrame:f=>f(),setTimeout:f=>f(),clearTimeout(){},setInterval:()=>1,clearInterval(){},fetch:async url=>String(url).startsWith("/api/ledger")?{ok:false,status:503}:responseQueue.shift()||{ok:false,status:404,json:async()=>({})}};
vm.createContext(context);vm.runInContext(source,context);
const dashboard=window.__tokenTrackerDashboardTest;

// Partial helpers for the metric and model-cap tests.
const today=new Date();today.setHours(12,0,0,0);
const dateOffset=days=>{const d=new Date(today.getTime()-days*86400000);return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;};
const series=tokens=>Array.from({length:30},(_,index)=>({date:dateOffset(29-index),tokens:tokens/30+index,apiEquivalentCost:null}));
const codexUnpriced=()=>({name:"Codex",totals:{tokens:1e9,apiEquivalentCost:31.51,sessions:12,subagentsActive:0,activeHours:0,cacheHitRate:null,costPartial:true,unpricedModels:["gpt-6-luna","gpt-6.1-sol"]},previous:null,series:series(1e9).map(row=>({...row,apiEquivalentCost:31.51/30})),models:[{name:"gpt-6-luna",tokens:0.8e9,apiEquivalentCost:null},{name:"gpt-6.1-sol",tokens:0.16e9,apiEquivalentCost:null},{name:"gpt-6-codex",tokens:0.04e9,apiEquivalentCost:31.51}],limitPeaks:{fiveHour:null,weekly:null}});
const codexMostlyPriced=()=>({...codexUnpriced(),totals:{tokens:1e9,apiEquivalentCost:31.51,sessions:12,subagentsActive:0,activeHours:0,cacheHitRate:null,costPartial:true,unpricedModels:["gpt-6.1-sol"]},models:[{name:"gpt-6-codex",tokens:0.8e9,apiEquivalentCost:31.51},{name:"gpt-6.1-sol",tokens:0.2e9,apiEquivalentCost:null}]});
const payload=providers=>({range:"30d",generatedAt:today.toISOString(),providers});

// (2) Mostly-unpriced ranges default to Tokens; the user can still pick Cost and sees the partial note.
values.clear();
responseQueue=[{ok:true,json:async()=>payload([codexUnpriced()])}];
dashboard.state.metric="cost";dashboard.state.metricExplicit=false;
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"tokens","96% unpriced tokens default the toggle to Tokens");
assert.equal(dashboard.pageView().cost,false,"and the page is drawn in tokens");

dashboard.setMetric("cost");
assert.equal(dashboard.state.metric,"cost","the user can still choose Cost");
responseQueue=[{ok:true,json:async()=>payload([codexUnpriced()])}];
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"cost","an explicit Cost choice survives later loads");
const partial=dashboard.pageView();
assert.equal(partial.cost,true);
assert.ok(partial.M.modelTotals.some(m=>m.usd==null)&&partial.M.facts.some(f=>f.usd>0),"unpriced models stay unknown beside the priced part");

// A reopen with the stored explicit Cost choice keeps Cost.
values.set("branchglanceInsightsMetric","cost");
responseQueue=[{ok:true,json:async()=>payload([codexUnpriced()])},{ok:true,json:async()=>payload([codexUnpriced()])}];
window.TokenTrackerDashboard.open({source:"Codex"});
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"cost");
values.clear();

// Mostly priced ranges keep Cost as the default.
values.clear();
responseQueue=[{ok:true,json:async()=>payload([codexMostlyPriced()])}];
dashboard.state.metric="cost";dashboard.state.metricExplicit=false;
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"cost","unpriced share is under half, so Cost stays the default");

// A refused plan price keeps the stored one; clearing the field removes it.
values.set("branchglancePlanPrice.Claude","40");
dashboard.setPlanPrice("Claude","0");
assert.match(dashboard.state.planError,/at least USD 0\.01/,"a price below the HTML minimum is refused");
assert.equal(values.get("branchglancePlanPrice.Claude"),"40","the stored price is kept when the input is refused");
dashboard.state.planError="";
dashboard.setPlanPrice("Claude","abc");
assert.match(dashboard.state.planError,/at least USD 0\.01/,"a non-number is refused");
assert.equal(values.get("branchglancePlanPrice.Claude"),"40");
dashboard.setPlanPrice("Claude",{value:"",validity:{badInput:true}});
assert.equal(values.get("branchglancePlanPrice.Claude"),"40","an invalid numeric edit cannot clear the saved price");
assert.match(dashboard.state.planError,/valid Claude price/);
dashboard.setPlanPrice("Claude","");
assert.equal(values.has("branchglancePlanPrice.Claude"),false,"an empty input clears the stored price");
assert.equal(dashboard.state.planError,"","clearing clears the plan-price error");
values.clear();

// (4) Insights and Settings never scroll: the shared body is clipped to the fixed panel at every range and on both tabs.
assert.match(css,/\.dashboard-content\{[^}]*overflow:hidden/);
assert.doesNotMatch(css,/\.dashboard-content\{[^}]*overflow:auto/);
assert.doesNotMatch(css,/data-tab="settings"\] \.dashboard-content\{[^}]*overflow:auto/);
assert.match(css,/\.dashboard-view :not\(\.dashboard-content\)\{scrollbar-width:none;\}/);
assert.match(css,/#dashboard-view\{[^}]*--d-right:232px/,"Insights and Settings share the fixed right rail");
assert.match(css,/\.dash-status-line\.error\{[^}]*color:var\(--d-ink\);font-weight:600/,"Insights status errors use strong neutral error styling");
assert.match(css,/\.dash-setting-error\{[^}]*color:var\(--d-ink\)[^}]*font-weight:600/,"Settings errors use strong neutral error styling");

console.log("Insights polish contracts passed");
