// A subagent's question is its parent's to answer: only a chat's own question turns it yellow,
// is counted, jumped to, popped up or moved to the front.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const app=fs.readFileSync(new URL("../token_tracker/static/app.js",import.meta.url),"utf8");
const fixedNow=Date.parse("2026-10-25T13:05:00Z"),ago=minutes=>new Date(fixedNow-minutes*60000).toISOString();

function boot(){
  const nodes=new Map(),timers=new Map();let sequence=0;
  const node=selector=>{
    if(!nodes.has(selector))nodes.set(selector,{innerHTML:"",textContent:"",value:"",hidden:false,inert:false,title:"",className:"",dataset:{},attributes:{},style:{setProperty(key,value){this[key]=value;}},
      classList:{add(){},remove(){},toggle(){},contains(){return false;}},querySelector(){return null;},querySelectorAll(){return [];},contains(){return false;},setAttribute(key,value){this.attributes[key]=String(value);},getAttribute(key){return this.attributes[key]??null;},
      addEventListener(){},removeEventListener(){},focus(){},blur(){},getClientRects(){return [];}});
    return nodes.get(selector);
  };
  class TestDate extends Date{constructor(...args){super(...(args.length?args:[fixedNow]));}static now(){return fixedNow;}}
  const context={window:{__TOKEN_TRACKER_TEST__:true,__TOKEN_TRACKER_RUNWAY__:true,__TOKEN_TRACKER_REFINED__:true,__TOKEN_TRACKER_COMPACT__:true},
    document:{body:{dataset:{},classList:{add(){},remove(){},toggle(){},contains(){return false;}}},querySelector:selector=>selector==="#source-switch"?null:node(selector),querySelectorAll:()=>[],documentElement:{style:{setProperty(){}}},hidden:false,addEventListener(){},activeElement:null},
    localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({ok:true,json:async()=>({})}),Intl,Date:TestDate,Math,Number,JSON,AbortController,AbortSignal,URLSearchParams,
    setTimeout(callback,delay=0){timers.set(++sequence,{callback,delay});return sequence;},clearTimeout(id){timers.delete(id);},setInterval(){return 0;}};
  context.window.addEventListener=()=>{};
  vm.createContext(context);vm.runInContext(app,context);
  return {T:context.window.__tokenTrackerTest,node,context,timers};
}

const policy={schemaVersion:1,generation:"needs",providers:[
  {name:"Codex",collect:true,show:true,send:false,capabilities:{}},
  {name:"Claude",collect:true,show:true,send:false,capabilities:{}}]};
const chat=(id,extra={})=>({id,title:id,model:"claude-opus-5-5",status:"running",statusObservedAt:ago(0),updatedAt:ago(1),activityAt:ago(1),...extra});
const question={status:"needs-input",pendingQuestion:"Which one?",pendingQuestionAt:ago(0),pendingQuestionId:"q1",questionId:"q1"};
const snapshotOf=(...providers)=>({generatedAt:ago(0),providerPolicies:policy,enabledProviders:providers.map(p=>p.name),providers});
const claude=(...chats)=>({name:"Claude",connected:true,activity:[],chats});
// A parent with nothing of its own running, its waiting subagent, a plain working chat and a
// subagent whose parent is not listed.
const family=[chat("lead",{status:"idle",updatedAt:ago(5),activityAt:ago(5)}),chat("asker",{parentId:"lead",...question}),chat("busy"),chat("orphan",{parentId:"gone",...question})];

function painted(chats){
  const booted=boot(),{T}=booted;
  T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=fixedNow;
  T.render(snapshotOf(claude(...chats)));
  const forest=T.state.forest,row=id=>forest.rows.find(item=>item.id===id);
  return {...booted,forest,row};
}

{ // Counts, rows, roll-up, order.
  const {T,node,forest,row}=painted(family);
  const counts=T.runwayCounts(forest);
  assert.equal(counts.waiting,1,"only the orphan's question needs the user");
  assert.match(node("#notch-counts").innerHTML,/aria-label="1 waiting, show the next"/);
  const lead=T.rowHTML(row("lead"));
  assert.match(lead,/runway-refined-status t-live/);
  assert.match(lead,/Agents running/);
  assert.doesNotMatch(lead,/t-attn|runway-waiting-link|runway-title-question|data-child-waiting/);
  const asker=T.runwayTelemetryHTML(row("asker"),true);
  assert.match(asker,/runway-refined-status t-attn/,"the subagent's own row stays yellow");
  assert.match(asker,/data-action="runway-question" data-key="Claude:asker"/,"and still opens its question");
  assert.match(T.rowHTML(row("orphan")),/runway-refined-status t-attn/,"nobody else can answer an unlisted parent's subagent");
  assert.equal(T.rollup(row("lead")).key,"running");
  assert.equal(row("lead").priority,row("busy").priority,"a waiting subagent ranks its parent as working, not as needing the user");
  assert.ok(row("orphan").priority<row("lead").priority);
  const list=node("#chat-list").innerHTML;
  assert.match(list,/class="runway-fold"[^>]*aria-label="1 agent"/);
  assert.doesNotMatch(list,/runway-fold-waiting|1 waiting/);
}
{ // The count's click goes to chats that need the user, never to a subagent of a listed parent.
  const {T,context}=painted(family),opened=[];
  context.document.querySelectorAll=selector=>selector===".runway-waiting-link"?["asker","orphan"].map(id=>({dataset:{key:"Claude:"+id},focus(){},scrollIntoView(){},click(){opened.push(id);}})):[];
  T.jumpToWaiting();T.jumpToWaiting();
  assert.deepEqual(opened,["orphan","orphan"]);
}
for(const [who,pops] of [["asker",false],["lead",true]]){ // Pop-up and the "asked" state.
  const quiet=[chat("lead"),chat("asker",{parentId:"lead"})];
  const {T,timers}=painted(quiet);
  if(T.notch.autoTimer!=null)timers.get(T.notch.autoTimer).callback();
  assert.equal(T.notch.autoExpanded,false);
  T.render(snapshotOf(claude(...quiet.map(item=>item.id===who?{...item,...question}:item))));
  assert.equal(T.notch.workStates.get("Claude:"+who).waiting,pops,who+" waiting");
  assert.equal(T.notch.autoTimer!=null,pops,who+"'s question "+(pops?"pops the widget":"stays quiet"));
  assert.equal(T.notch.autoExpanded,pops);
}
{ // The tab picked on first paint: a subagent's question does not pull its provider forward.
  for(const [parentId,expected] of [["lead","Codex"],[undefined,"Claude"]]){
    const {T}=boot();
    T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=fixedNow;
    T.render(snapshotOf({name:"Codex",connected:true,activity:[],chats:[chat("work",{updatedAt:ago(0),activityAt:ago(0)})]},
      claude(chat("lead",{status:"idle"}),chat("asker",{parentId,...question,activityAt:ago(9),updatedAt:ago(9)}))));
    assert.equal(T.state.source,expected,parentId?"a subagent's question":"a question of its own");
  }
}
console.log("needs-you tests passed");
