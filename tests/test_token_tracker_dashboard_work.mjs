import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// Usage history states: coverage notes, and what the page shows when history is off, starting, paused or stale.
const source=fs.readFileSync(new URL("../token_tracker/static/dashboard.js",import.meta.url),"utf8");
const values=new Map();
const localStorage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value))};
const document={querySelector(){return null;},querySelectorAll(){return [];},addEventListener(){}};
const window={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},TokenTrackerFormatModel:({model})=>String(model).replace(/^claude-(opus|sonnet|haiku)-(\d+)-(\d+)$/i,(_,f,a,b)=>f[0].toUpperCase()+f.slice(1)+" "+a+"."+b)};
let responses=[];
const context={window,document,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://127.0.0.1:8765"},cancelAnimationFrame(){},fetch:async()=>responses.shift()||{ok:false,status:503,json:async()=>({})}};
vm.createContext(context);vm.runInContext(source,context);
const ui=window.__tokenTrackerDashboardTest;
// What the history is doing, what it cannot see, and how far it has read.
const texts=(coverage,state="live")=>Array.from(ui.workNotes({coverage,service:{state}}),n=>n.text);
const ago=ms=>new Date(Date.now()-ms).toISOString(),MIN=60000,HOUR=3600000;
assert.deepEqual(texts({status:"complete"}),[],"nothing to say without a read stamp");
const catchingUp=ui.workNotes({coverage:{status:"catching-up"},service:{}})[0];
assert.equal(catchingUp.text,"Catching up");
assert.equal(catchingUp.title,"Still reading older transcripts; totals will grow.");
assert.deepEqual(texts({status:"partial",unknownUsageRecords:2},"backfilling"),["Catching up","Some history missing"],"a backfilling service is catching up, ahead of the partial causes");
const verifyingStamp=new Date("2026-11-14T10:00:00Z"),verifyingAt=verifyingStamp.toISOString();
// A server without verifyingSince keeps the old note.
const verifying=ui.workNotes({coverage:{status:"verifying",lastIngestedAt:verifyingAt},service:{}})[0];
assert.equal(verifying.text,"Rechecking","verifying status is named Rechecking");
assert.equal(verifying.title,`Some recent usage is waiting for its file to be re-checked. Last read ${verifyingStamp.toLocaleString()}.`,"verifying title preserves its meaning and full locale timestamp");
const realNow=Date.now,fixed=Date.parse("2026-12-23T12:00:00Z");Date.now=()=>fixed;
assert.deepEqual(texts({status:"verifying",verifyingSince:null}),[],"no open re-check");
assert.deepEqual(texts({status:"verifying",verifyingSince:ago(15*MIN)}),[],"15 minutes is not yet over");
assert.deepEqual(texts({status:"verifying",verifyingSince:ago(15*MIN+1000)}),["Rechecking"]);
assert.deepEqual(texts({status:"complete",lastReadFailureAt:ago(24*HOUR),readFailures:1}),["Read failure"],"a failure a day old is still said");
assert.deepEqual(texts({status:"partial",lastReadFailureAt:ago(24*HOUR+1000),readFailures:1}),[],"an older one is not");
assert.deepEqual(texts({status:"partial",lastReadFailureAt:null,readFailures:3}),[]);
Date.now=realNow;
const paused=ui.workNotes({coverage:{status:"complete"},service:{state:"error"}})[0];
assert.equal(paused.text,"Usage history paused");
assert.equal(paused.title,"Usage history hit an error and is retrying; figures are from its last pass.");
for(const status of ["complete","partial","verifying","catching-up","empty"])assert.ok(texts({status,verifyingSince:null,providersNotCollected:["Codex"]}).includes("Codex not collected"),status);
const read=new Date(),time=read.toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit",hour12:true}).replace(/\u202f/g," ");
assert.deepEqual(texts({status:"complete",lastIngestedAt:read.toISOString()}),[`History to ${time}`]);
const missing=ui.workNotes({coverage:{status:"partial",lastIngestedAt:read.toISOString(),gapCount:6,unknownUsageRecords:13,omissions:1,readFailures:2,providersNotCollected:[]},service:{}})[0];
assert.equal(missing.text,`History to ${time}, some missing`);
assert.deepEqual([...missing.tip],["Not counted exactly:","6 gaps","13 turns without usage","1 record left out","2 read failures"]);
assert.match(ui.workNotes({coverage:{status:"complete",lastIngestedAt:"2026-11-14T10:00:00Z"},service:{}})[0].text,/^History to Nov 14, /,"an older read names its day");


// Which data the page is drawn from follows the history state; another range's history is never shown.
const start=Math.floor(Date.now()/3600000)*3600-7*86400;
const breakdown=(extra={})=>({schemaVersion:1,range:{name:"7d",start,localStart:start,end:start+7*86400},coverage:{status:"complete"},service:{state:"live"},tagged:false,pricingVersion:"p",
  models:[["Claude","claude-opus-5-6"]],kinds:["build"],chats:[{id:"a",provider:"Claude",title:"A",group:null}],
  columns:["h","model","kind","chat","past","requests","tokOut","tokNew","tokRead","costOut","costNew","costRead","flags"],
  rows:[[30,0,0,0,0,1,1,2,3,null,null,null,1]],jobColumns:["h","provider","model","kind","chat","result","high","medium","low"],jobs:[],...extra});
const reply=(ok,value)=>({ok,status:ok?200:503,json:async()=>value});
const usage={range:"7d",generatedAt:new Date().toISOString(),providers:[{name:"Claude",totals:{tokens:9},series:[{date:new Date().toISOString().slice(0,10),tokens:9}],models:[]}]};
Object.assign(ui.state,{range:"7d",resultRange:"7d",insights:usage});ui.state.version++;
responses=[reply(true,breakdown())];await ui.loadBreakdown("7d");
assert.equal(ui.pageView().mode,"full");
assert.equal(ui.pageView().M.facts[0].t,6);assert.equal(ui.pageView().M.facts[0].usd,null,"an unpriced row has no cost");
responses=[reply(false,{ok:false,error:"Ledger is starting."})];await ui.loadBreakdown("7d");
assert.equal(ui.pageView().mode,"starting","no accepted history remains once the service restarts");
responses=[reply(false,{ok:false,error:"Ledger is off."})];await ui.loadBreakdown("7d");
assert.equal(ui.pageView().mode,"off");assert.equal(ui.pageView().M.facts[0].t,9,"history off draws the recent transcript totals");
responses=[reply(true,breakdown())];await ui.loadBreakdown("7d");
responses=[reply(false,{ok:false})];await ui.loadBreakdown("7d");
assert.equal(ui.pageView().mode,"full","a failed refresh keeps the accepted history");
assert.ok(ui.pageView().notes.some(n=>n.text==="Usage history paused"),"and says so");
responses=[reply(true,breakdown({rows:[]}))];await ui.loadBreakdown("7d");
assert.equal(ui.pageView().M.facts.length,0,"rows ageing out clear the page");
assert.equal(ui.compactPanel(),true);
ui.state.range="30d";
responses=[reply(true,breakdown())];await ui.loadBreakdown("30d");
assert.equal(ui.pageView().range,"7d","a mismatched range is not accepted as the requested one");
// A page is redrawn for new agents or a re-check that turns old; a newer read stamp alone keeps the decoded page.
ui.state.range="7d";
const load=async extra=>{responses=[reply(true,breakdown(extra))];await ui.loadBreakdown("7d");return ui.state.ledgerVersion;};
const since=new Date(Date.now()-60000).toISOString(),fresh={status:"complete",verifyingSince:since,lastIngestedAt:since};
const version=await load({coverage:fresh});
assert.equal(await load({coverage:{...fresh,lastIngestedAt:new Date().toISOString()}}),version,"a newer stamp is not new data");
assert.equal(ui.state.breakdown.value.coverage.lastIngestedAt>since,true,"but the history line reads it");
assert.equal(await load({coverage:fresh,agents:[[0,0,0,0,[30]]]}),version+1,"agents are");
assert.equal(await load({coverage:{...fresh,verifyingSince:new Date(Date.now()-16*60000).toISOString()},agents:[[0,0,0,0,[30]]]}),version+2,"and so is a re-check now over 15 minutes old");
console.log("dashboard usage history states ok");
