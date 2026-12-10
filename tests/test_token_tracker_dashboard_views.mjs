import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// Insights graph controls: view stepping, slice selection, model folding, kind order, and provider switch states.
const source=fs.readFileSync(new URL("../token_tracker/static/dashboard.js",import.meta.url),"utf8");
const values=new Map();
const localStorage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key)};
const fakeDoc={querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){},activeElement:null};
const win={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},innerWidth:800,innerHeight:600};
const context={window:win,document:fakeDoc,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://127.0.0.1:8765"},requestAnimationFrame:f=>f(),setTimeout:f=>f(),clearTimeout(){},setInterval:()=>1,clearInterval(){},fetch:async()=>({ok:false,status:503,json:async()=>({})})};
vm.createContext(context);vm.runInContext(source,context);
const ui=win.__tokenTrackerDashboardTest;
const today=new Date();today.setHours(12,0,0,0);
const dateOffset=days=>{const d=new Date(today.getTime()-days*86400000);return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;};
const provider=(name,models=[])=>({name,totals:{tokens:1e6,apiEquivalentCost:10,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},previous:null,series:[{date:dateOffset(0),tokens:1e6,apiEquivalentCost:10}],models,limitPeaks:{fiveHour:null,weekly:null}});

// stepView: wraps in both directions and persists the chosen graph.
function viewBox(){
  const buttons=["usage","models","work"].map(id=>{const b={dataset:{dashboardView:id},classList:{toggle(name,on){this.on=on;}},setAttribute(k,v){this[k]=v;}};return b;});
  const panes=["usage","models","work"].map(id=>({dataset:{pane:id},inert:false}));
  const box={dataset:{view:"usage"},style:{setProperty(k,v){this[k]=v;}},querySelectorAll:selector=>selector==="[data-dashboard-view]"?buttons:selector===".dash-pane"?panes:[]};
  return {box,buttons,panes};
}
const views=viewBox();
fakeDoc.querySelector=sel=>sel==="#dashboard-insights .dash-views"?views.box:null;
values.set("branchglanceInsightsView","usage");
ui.stepView(-1);
assert.equal(values.get("branchglanceInsightsView"),"work","stepping back from the first graph wraps to the last");
assert.equal(views.box.dataset.view,"work");
ui.stepView(1);
assert.equal(values.get("branchglanceInsightsView"),"usage","stepping forward from the last graph wraps to the first");
ui.stepView(1);
assert.equal(values.get("branchglanceInsightsView"),"models","stepping forward moves to the next graph");
assert.equal(views.box.dataset.view,"models","the chosen graph is shown");
assert.equal(views.panes.find(p=>p.dataset.pane==="models").inert,false,"the shown pane is not inert");
assert.equal(views.panes.find(p=>p.dataset.pane==="usage").inert,true,"hidden panes are inert");
assert.equal(views.buttons.find(b=>b.dataset.dashboardView==="models")["aria-pressed"],"true","the segment reports the shown graph");

// selectSlice: row, arc and detail move together; the choice is remembered per ring.
function ringBox(names){
  const box={dataset:{ring:"models"}};
  const nodes=[];
  names.forEach((name,i)=>{
    [["dash-slice-row",name],["dash-slice",undefined],["dash-slice-detail",undefined]].forEach(([cls,label])=>{
      const set=new Set([cls]),attrs={};
      if(cls==="dash-slice-row")attrs["aria-pressed"]="false";
      if(cls==="dash-slice-detail")attrs["aria-hidden"]="true";
      nodes.push({kind:cls,dataset:{slice:String(i),...(label?{name:label}:{})},attrs,
        classList:{toggle(n,force){if(force)set.add(n);else set.delete(n);},contains:n=>set.has(n)},
        hasAttribute:k=>k in attrs,setAttribute:(k,v)=>{attrs[k]=String(v);},closest:sel=>sel==="[data-ring]"?box:null});
    });
  });
  // Selectors: an optional leading class narrows the list; "[data-slice]" matches every slice node.
  box.querySelectorAll=sel=>{const cls=(sel.match(/^\.([\w-]+)/)||[])[1];return cls?nodes.filter(n=>n.classList.contains(cls)||n.kind===cls):nodes;};
  box.querySelector=sel=>{const m=sel.match(/data-slice="(\d+)"/);return nodes.find(n=>n.kind==="dash-slice-row"&&n.dataset.slice===m[1])||null;};
  return {box,nodes};
}
const ring=ringBox(["Opus 5.5","GPT-6 Luna","Haiku 5.5"]);
const onOf=kind=>ring.nodes.filter(n=>n.kind===kind).map(n=>n.classList.contains("is-on"));
ui.selectSlice(ring.nodes.find(n=>n.kind==="dash-slice-row"&&n.dataset.slice==="2"));
assert.deepEqual(onOf("dash-slice-row"),[false,false,true],"the picked row is on");
assert.deepEqual(onOf("dash-slice"),[false,false,true],"the picked arc is on");
assert.deepEqual(onOf("dash-slice-detail"),[false,false,true],"the picked detail is on");
assert.deepEqual(ring.nodes.filter(n=>n.kind==="dash-slice-row").map(n=>n.attrs["aria-pressed"]),["false","false","true"],"aria-pressed follows the picked row");
assert.equal(ring.nodes.find(n=>n.kind==="dash-slice-detail"&&n.dataset.slice==="2").attrs["aria-hidden"],"false","the picked detail is exposed");
assert.equal(ring.nodes.find(n=>n.kind==="dash-slice-detail"&&n.dataset.slice==="0").attrs["aria-hidden"],"true","other details are hidden");
ui.selectSlice(ring.nodes.find(n=>n.kind==="dash-slice"&&n.dataset.slice==="0"));
assert.deepEqual(onOf("dash-slice-row"),[true,false,false],"pointing at an arc moves the row too");
assert.deepEqual(onOf("dash-slice-detail"),[true,false,false],"and the detail");
assert.equal(ui.state.slices.models,"Opus 5.5","the chosen slice is remembered by name");

// modelSlices: up to six models are listed; past six, the top five and one "more" row.
const modelRows=n=>Array.from({length:n},(_,i)=>({name:`claude-model-${i+1}-0`,tokens:(n-i)*1000,apiEquivalentCost:1}));
ui.state.insights={range:"30d",providers:[provider("Claude",modelRows(6))]};ui.state.range="30d";ui.state.metric="tokens";ui.state.resultValue=null;
let slices=ui.modelSlices(ui.insightsData());
assert.equal(slices.length,6,"six models are all listed");
assert.ok(!slices.some(s=>/ more$/.test(s.name)),"six models do not fold");
ui.state.insights={range:"30d",providers:[provider("Claude",modelRows(7))]};
slices=ui.modelSlices(ui.insightsData());
assert.equal(slices.length,6,"seven models fold to five plus one");
assert.equal(slices[5].name,"2 more","the folded row counts the rest");
assert.equal(slices[5].fact.split(", ").length,2,"the folded row names the two models it holds");

// kindSlices: Other is always last, even when it is the largest kind.
values.set("branchglanceInsightsView","usage");
ui.state.ledger={rows:[
  {provider:"Claude",modelId:"claude-opus-5-5",kind:"build",totalTokens:100,knownCostUsd:0.1,costComplete:true,unpricedTokens:0},
  {provider:"Claude",modelId:"claude-opus-5-5",kind:"review",totalTokens:50,knownCostUsd:0.05,costComplete:true,unpricedTokens:0},
  {provider:"Claude",modelId:"claude-opus-5-5",kind:"debug",totalTokens:1000,knownCostUsd:1,costComplete:true,unpricedTokens:0},
],coverage:{},service:{}};
ui.state.ledgerRange="30d";ui.state.range="30d";ui.state.metric="tokens";
const kinds=ui.kindSlices(ui.workData());
assert.equal(kinds.at(-1).name,"Other","Other is the last kind");
assert.ok(kinds[0].tokens>=kinds[1].tokens||kinds[1].name==="Other","the other kinds are ordered by size");

// Provider switches: a lone visible provider cannot be hidden; a range whose only provider is hidden still offers Show.
ui.state.ledger=null;ui.state.range="30d";ui.state.metric="tokens";
ui.state.insights={range:"30d",providers:[provider("Claude"),provider("Codex")]};
assert.equal(ui.toggleProvider("Codex"),undefined);
assert.match(ui.insightsHTML(),/data-dashboard-provider="Codex" aria-pressed="false"/,"Codex is hidden");
ui.state.insights={range:"30d",providers:[provider("Claude"),provider("Codex")]};
assert.match(ui.insightsHTML(),/data-dashboard-provider="Claude" aria-pressed="true" aria-disabled="true"/,"the only shown provider's switch is disabled");
ui.state.insights={range:"30d",providers:[provider("Codex")]};
assert.match(ui.insightsHTML(),/class="dash-link" data-dashboard-provider="Codex" aria-pressed="false"[^>]*>Show Codex<\/button>/,"a range where every returned provider is hidden still offers Show");
// A partly priced cost is a floor: it rounds down, in the ring lists too.
if(!ui.ringHTML)throw new Error("ringHTML is not exposed");
const floorRing=ui.ringHTML("models",[{name:"m",color:"#fff",value:1,tokens:1,cost:19990,partial:true,parts:[],fact:""},{name:"n",color:"#fff",value:1,tokens:1,cost:19990,partial:false,parts:[],fact:""}]);
assert.match(floorRing,/≥<\/span><span class="sr-only">At least <\/span>\$19\.9k/);assert.match(floorRing,/>\$20k</);
assert.match(ui.ringHTML("models",[{name:"m",color:"#fff",value:0,tokens:5,cost:null,parts:[],fact:""}]),ui.state.metric==="cost"?/No published prices/:/Nothing recorded/);

console.log("dashboard views contracts passed");
