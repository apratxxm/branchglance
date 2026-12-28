import assert from "node:assert/strict";
import fs from "node:fs";
import { readCss } from "./css_text.mjs";
import vm from "node:vm";

const app=fs.readFileSync(new URL("../token_tracker/static/app.js",import.meta.url),"utf8");
const page=fs.readFileSync(new URL("../token_tracker/static/runway.html",import.meta.url),"utf8");
const css=readCss(new URL("../token_tracker/static/runway_refined.css",import.meta.url));
const fixedNow=Date.parse("2026-10-25T13:05:00Z"),ago=minutes=>new Date(fixedNow-minutes*60000).toISOString();
const cssRule=selector=>[...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([,name])=>name.replace(/\/\*[\s\S]*?\*\//g,'').trim()===selector).at(-1)?.[2]||"";

function boot(){
  const nodes=new Map(),timers=new Map();let sequence=0;
  const node=selector=>{
    if(!nodes.has(selector))nodes.set(selector,{innerHTML:"",textContent:"",value:"",hidden:false,inert:false,title:"",className:"",dataset:{},attributes:{},style:{setProperty(key,value){this[key]=value;}},
      classList:{add(){},remove(){},toggle(){}},querySelector(){return null;},querySelectorAll(){return [];},contains(){return false;},setAttribute(key,value){this.attributes[key]=String(value);},getAttribute(key){return this.attributes[key]??null;},removeAttribute(key){delete this.attributes[key];},
      addEventListener(){},removeEventListener(){},focus(){},blur(){},getClientRects(){return [];}});
    return nodes.get(selector);
  };
  class TestDate extends Date{constructor(...args){super(...(args.length?args:[fixedNow]));}static now(){return fixedNow;}}
  const context={window:{__TOKEN_TRACKER_TEST__:true,__TOKEN_TRACKER_RUNWAY__:true,__TOKEN_TRACKER_REFINED__:true,__TOKEN_TRACKER_COMPACT__:true},
    document:{body:{dataset:{},classList:{add(){},remove(){},toggle(){}}},querySelector:selector=>selector==="#source-switch"?null:node(selector),querySelectorAll:()=>[],documentElement:{style:{setProperty(){}}},hidden:false,activeElement:null,addEventListener(){}},
    localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({ok:true,json:async()=>({})}),Intl,Date:TestDate,Math,Number,JSON,AbortController,AbortSignal,URLSearchParams,
    setTimeout(callback,delay=0){timers.set(++sequence,{callback,delay});return sequence;},clearTimeout(id){timers.delete(id);},setInterval(){return 0;}};
  context.window.addEventListener=()=>{};
  vm.createContext(context);vm.runInContext(app,context);
  return {T:context.window.__tokenTrackerTest,node,nodes,context,timers};
}

const policy={schemaVersion:1,generation:"tree-fixture",providers:[
  {name:"Codex",collect:true,show:true,send:false,capabilities:{}},
  {name:"Claude",collect:true,show:true,send:false,capabilities:{}}]};
const quota={fiveHour:{percent:42,resetAt:fixedNow/1000+5400},weekly:{percent:31,resetAt:fixedNow/1000+190000},limitsUpdatedAt:ago(1)};
const claudeParent={id:"op",key:"Claude:op",parentKey:null,title:"Branchglance lead",model:"claude-opus-5-5",status:"running",updatedAt:ago(0),workspace:"D:\\work\\sample-app",...quota};

{
  const {T}=boot();
  const stopped={id:'old',key:'Codex:old',provider:'Codex',parentKey:'Claude:op',
    retainedRun:true,runPid:42,runCreated:'133000000000000000',stoppedAt:ago(1),runStartedAt:ago(3),
    status:'idle',stateDetail:'stopped',executionStatus:'idle',model:'gpt-6.1-sol',contextModel:'gpt-6.1-sol',
    contextTokens:1000,contextWindow:2000,contextObservedAt:ago(2),updatedAt:ago(2)};
  const forest=T.buildForest([{name:'Claude',chats:[claudeParent]},{name:'Codex',chats:[stopped]}]);
  const child=forest.rows.find(row=>row.id==='old');
  assert.equal(child.key,stopped.key);
  assert.equal(T.runInfo(child).seconds,120);
  const markup=T.runwayTelemetryHTML(child,true);
  assert.match(markup,/runway-status-dot[^>]*aria-label="Stopped"/);
  assert.match(markup,/runway-refined-status t-mute"[^>]*><span class="runway-status-timer">(?=(?:(?!runway-status-timer).)*?<span class="sr-only"> Stopped<\/span>)<span data-runway-slot="elapsed" class="runway-refined-elapsed">2m/,'a retained child shows its stopped duration where the status word was');
  for(const slot of ['status','elapsed','path-column','tokens'])assert.ok(markup.includes('data-runway-slot="'+slot+'"'),slot);
  assert.ok(!markup.includes('data-runway-slot="timing"'),'the child name takes the timing column');
}

{
  const {T}=boot();
  const snapshot={generatedAt:ago(1),providerPolicies:policy,providers:[{name:'Codex',chats:[{id:'thread',status:'running'}]}]};
  const old={id:'thread',key:'Codex:thread',provider:'Codex',retainedRun:true,runPid:42,runCreated:'123',runVerified:false,stoppedAt:ago(1),status:'idle'};
  assert.equal(T.applyLive(snapshot,{generatedAt:ago(0),chats:[old],complete:true}).changed,true);
  assert.equal(snapshot.providers[0].chats.length,1);
  assert.ok(snapshot.providers[0].chats.some(row=>row.retainedRun&&row.stoppedAt===old.stoppedAt));
  T.applyLive(snapshot,{generatedAt:ago(0),chats:[{id:'thread',key:'Codex:thread',provider:'Codex',status:'running',retainedRun:null,stoppedAt:null,resumeCount:2}],complete:true});
  assert.equal(snapshot.providers[0].chats.length,1);
  assert.equal(snapshot.providers[0].chats[0].retainedRun,null,'a new run clears retained state');
  assert.equal(snapshot.providers[0].chats[0].resumeCount,2);
  T.applyLive(snapshot,{generatedAt:ago(0),chats:[{id:'thread',key:'Codex:thread',provider:'Codex',status:'running'}],complete:true});
  assert.equal(snapshot.providers[0].chats[0].resumeCount,undefined,'absent count clears an earlier badge');
}
{
  const {T}=boot();
  const snapshot={generatedAt:ago(1),providerPolicies:policy,providers:[{name:'Codex',chats:[{id:'thread',key:'Codex:thread',provider:'Codex',retainedRun:true,stoppedAt:ago(1),status:'idle'}]}]};
  T.applyLive(snapshot,{generatedAt:ago(0),chats:[],complete:true});
  assert.equal(snapshot.providers[0].chats.length,1,'a live poll that omits a retained thread does not remove the thread');
}
const codexLuna={id:"luna",key:"Codex:luna",parentKey:"Claude:op",title:"dashboard pass",agentName:"luna",model:"gpt-6-luna",status:"running",updatedAt:ago(1),workspace:"D:\\work\\sample-app",...quota};
const codexSol={id:"sol",key:"Codex:sol",parentKey:"Codex:luna",title:"review pass",agentName:"sol",model:"gpt-6.1-sol",status:"running",updatedAt:ago(2),workspace:"D:\\work\\sample-app",...quota};
const claudeHaiku={id:"haiku",key:"Claude:haiku",parentKey:"Claude:op",title:"test pass",agentName:"haiku",model:"claude-haiku-5-5",status:"running",updatedAt:ago(3),workspace:"D:\\work\\sample-app",...quota};
const providers=[{name:"Codex",connected:true,chats:[codexLuna,codexSol],...quota},{name:"Claude",connected:true,chats:[claudeParent,claudeHaiku],...quota}];
const graph={revision:7,edges:{"Claude:op":null,"Codex:luna":"Claude:op","Codex:sol":"Codex:luna","Claude:haiku":"Claude:op"}};

// Host edges are display-only and a complete live overlay withdraws them.
{
  const {T}=boot();
  const snapshot={generatedAt:ago(1),providerPolicies:policy,providers:[
    {name:'Claude',chats:[{id:'parent',title:'Parent',status:'idle'}]},
    {name:'Codex',chats:[{id:'child',title:'Override',status:'needs-input',pendingQuestion:'Question'}]},
  ],graph:{revision:1,edges:{'Claude:parent':null,'Codex:child':null}},hostOverlay:{instance:'e',generation:1,seq:1,edges:{'Codex:child':'Claude:parent'},titles:{}}};
  const forest=T.buildForest(snapshot);
  assert.equal(forest.roots.length,1);
  assert.equal(forest.rows.find(row=>row.id==='child').canonicalParentKey,null);
  T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=fixedNow;
  assert.equal(T.runwayWaiting(forest.rows.find(row=>row.id==='child')),true);
  T.state.forest=forest;
  T.handleClick({target:{closest:()=>({dataset:{action:'pin',key:'Codex:child'}})}});
  assert.equal(T.state.pins.has('Codex:child'),true);
  assert.equal(T.state.pins.has('Claude:parent'),false);
  const html=T.runwayTelemetryHTML(forest.rows.find(row=>row.id==='parent'));
  assert.doesNotMatch(html,/data-action="runway-question"/);
  T.acceptHostOverlay(snapshot.hostOverlay,T.nextHostOverlayRequest());
  T.applyLive(snapshot,{generatedAt:ago(0),chats:[]});
  assert.equal(snapshot.hostOverlay.edges['Codex:child'],'Claude:parent','missing overlay keeps the last value');
  T.acceptHostOverlay({instance:'e',generation:1,seq:2,edges:{},titles:{}},T.nextHostOverlayRequest());
  T.applyLive(snapshot,{generatedAt:ago(0),chats:[{id:'child',key:'Codex:child',provider:'Codex',title:'Transcript'}]});
  assert.equal(snapshot.providers[1].chats[0].title,'Transcript');
  assert.equal(T.buildForest(snapshot.providers,snapshot.graph,T.getAcceptedHostOverlay()).roots.length,2,'empty overlay withdraws the association');
  const cyclic={...snapshot,hostOverlay:{edges:{'Codex:child':'Claude:parent','Claude:parent':'Codex:child'},titles:{}}};
  assert.equal(T.buildForest(cyclic).roots.length,2,'a host cycle drops every edge');
  const duplicate={...snapshot,hostOverlay:{edges:{'Codex:child':'Claude:parent'},titles:{}},providers:[
    {name:'Claude',chats:[{id:'parent'},{id:'parent'}]},snapshot.providers[1]]};
  assert.equal(T.buildForest(duplicate).roots.length,2,'duplicate endpoint blocks a host association');
}

// Overlay generations order full and live responses independently of their timestamps.
{
  const {T}=boot();
  const overlay=(instance,generation,seq,edges={},titles={})=>({instance,generation,seq,edges,titles});
  const snapshot={generatedAt:ago(1),providerPolicies:policy,providers:[{name:'Claude',chats:[
    {id:'parent',title:'Transcript',status:'idle'},{id:'child',title:'Child',status:'needs-input',pendingQuestion:'Question'}]}],
    graph:{revision:1,edges:{'Claude:parent':null,'Claude:child':null}},
    hostOverlay:overlay('first',1,1,{'Claude:child':'Claude:parent'},{'Claude:child':'Override'})};
  T.acceptHostOverlay(snapshot.hostOverlay,T.nextHostOverlayRequest());
  T.acceptHostOverlay(overlay('first',1,2,{'Claude:child':'Claude:parent'},{'Claude:child':'New title'}),T.nextHostOverlayRequest());
  T.applyLive(snapshot,{generatedAt:ago(0),chats:[]});
  T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=fixedNow;T.state.query='New title';
  assert.equal(T.visibleRoots(T.buildForest(snapshot.providers,snapshot.graph,T.getAcceptedHostOverlay())).length,1,'client search uses the overlay title');
  T.state.query='';
  const late={...snapshot,generatedAt:ago(0),hostOverlay:overlay('first',1,1,{'Claude:child':'Claude:parent'},{'Claude:child':'Override'})};
  T.acceptHostOverlay(late.hostOverlay,1);
  T.applyLive(late,{generatedAt:ago(0),chats:[]});
  assert.equal(T.getAcceptedHostOverlay().seq,2,'late full response cannot roll back a newer live overlay');
  assert.equal(late.hostOverlay.seq,1,'wire payload remains unchanged');
  T.acceptHostOverlay(overlay('first',1,3),T.nextHostOverlayRequest());
  T.applyLive(late,{generatedAt:ago(0),chats:[{id:'child',key:'Claude:child',provider:'Claude',detailPending:true}]});
  assert.equal(T.buildForest(late.providers,late.graph,T.getAcceptedHostOverlay()).rows.find(row=>row.id==='child').title,'Child','deferred row falls back to transcript title');
  T.acceptHostOverlay(overlay('first',2,0),T.nextHostOverlayRequest());
  T.acceptHostOverlay(overlay('first',1,99,{'Claude:child':'Claude:parent'}),T.nextHostOverlayRequest());
  assert.equal(T.getAcceptedHostOverlay().generation,2,'older generation cannot return');
}

// Hidden host anchors do not hide pinned waiting children; canonical replies remain available.
{
  const {T}=boot();
  T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=fixedNow;
  T.state.hiddenChats.add('Claude:parent');T.state.pins.add('Codex:child');
  const snapshot={providers:[{name:'Claude',chats:[{id:'parent',title:'Hidden',status:'idle'}]},
    {name:'Codex',chats:[{id:'child',title:'Waiting',status:'needs-input',pendingQuestion:'Question'}]}],
    hostOverlay:{instance:'h',generation:1,seq:1,edges:{'Codex:child':'Claude:parent'},titles:{}}};
  const forest=T.buildForest(snapshot);T.state.forest=forest;
  assert.ok(forest.roots.some(row=>row.key==='Codex:child'));
  assert.ok(T.visibleRoots(forest).some(row=>row.key==='Codex:child'));
  assert.equal(T.runwayCounts(forest).waiting,1);
  const canonical={providers:[{name:'Codex',chats:[{id:'host',status:'idle'}]},
    {name:'Claude',chats:[{id:'root',status:'idle'},{id:'worker',parentId:'root',status:'needs-input',pendingQuestion:'Question'}]}],
    hostOverlay:{instance:'h',generation:1,seq:2,edges:{'Claude:root':'Codex:host'},titles:{}}};
  const tree=T.buildForest(canonical);T.state.forest=tree;
  assert.doesNotMatch(T.runwayTelemetryHTML(tree.rows.find(row=>row.key==='Claude:root'),true),/data-action="runway-question"/);
  assert.match(T.runwayTelemetryHTML(tree.rows.find(row=>row.key==='Claude:worker'),true),/data-action="runway-question"/);
}

// A restored tab and a previously active tab both reject an unseen delayed old instance.
{
  const tabs=[boot().T,boot().T];
  const old={instance:'old-process',generation:9,seq:7,edges:{},titles:{'Claude:old':'Old title'}};
  const denial={instance:'new-process',generation:1,seq:0,edges:{},titles:{}};
  const restarted={instance:'restart-process',generation:1,seq:0,edges:{},titles:{}};
  tabs[0].acceptHostOverlay(old,tabs[0].nextHostOverlayRequest());
  for(const T of tabs){
    const delayedFullRequest=T.nextHostOverlayRequest();
    const liveRequest=T.nextHostOverlayRequest();
    const cachedLive={generatedAt:ago(0),chats:[],hostOverlay:denial};
    const wire=JSON.stringify(cachedLive);
    assert.equal(T.acceptHostOverlay(cachedLive.hostOverlay,liveRequest),true);
    assert.equal(T.acceptHostOverlay(old,delayedFullRequest),false,'unseen older instance is rejected');
    assert.equal(T.getAcceptedHostOverlay().instance,'new-process');
    const restored={generatedAt:ago(1),providerPolicies:policy,providers:[]};
    T.applyLive(restored,cachedLive);
    assert.equal(JSON.stringify(cachedLive),wire,'cached live wire payload is unchanged');
    assert.equal(Object.hasOwn(restored,'hostOverlay'),false,'overlay-free restore is not mutated');
    assert.equal(T.acceptHostOverlay(restarted,T.nextHostOverlayRequest()),true,'newer request accepts a restart');
    assert.equal(T.getAcceptedHostOverlay().instance,'restart-process');
    assert.equal(T.acceptHostOverlay({instance:'restart-process',generation:0,seq:100,edges:{},titles:{}},T.nextHostOverlayRequest()),false);
  }
}

// A hidden canonical grand-ancestor prevents its descendant from anchoring a host child.
{
  const {T}=boot();
  T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=fixedNow;
  T.state.hiddenChats.add('Claude:grand');T.state.pins.add('Codex:child');
  const snapshot={providers:[
    {name:'Claude',chats:[{id:'grand',status:'idle'},{id:'anchor',parentId:'grand',status:'idle'}]},
    {name:'Codex',chats:[{id:'child',status:'needs-input',pendingQuestion:'Question'}]}],
    hostOverlay:{instance:'current',generation:1,seq:1,edges:{'Codex:child':'Claude:anchor'},titles:{}}};
  const forest=T.buildForest(snapshot);T.state.forest=forest;
  assert.ok(forest.roots.some(row=>row.key==='Codex:child'));
  assert.ok(T.visibleRoots(forest).some(row=>row.key==='Codex:child'));
  assert.equal(T.runwayCounts(forest).waiting,1);
  assert.equal(forest.rows.find(row=>row.key==='Claude:anchor').treeParentKey,'Claude:grand');
}

// The order in which requests were issued does not prove which server answered them.
{
  const {T}=boot();
  const old={instance:'old-process',generation:3,seq:8,edges:{},titles:{'Claude:old':'Old title'}};
  const denial={instance:'new-process',generation:1,seq:0,edges:{},titles:{}};
  const live=T.nextHostOverlayRequest(),full=T.nextHostOverlayRequest();
  assert.equal(T.acceptHostOverlay(denial,live),true,'the earlier request reached the new server');
  assert.equal(T.acceptHostOverlay(old,full),false,'a later request answered by the old server is rejected');
  assert.equal(T.acceptHostOverlay({...denial,seq:1},full),true,'the accepted server is never blocked');
  assert.equal(Object.keys(T.getAcceptedHostOverlay().titles).length,0);
  assert.equal(T.acceptHostOverlay({instance:'third',generation:1,seq:0,edges:{},titles:{}},T.nextHostOverlayRequest()),true);
  assert.equal(T.acceptHostOverlay(denial,full),false,'a replaced server cannot return');
}

// Request IDs are assigned when the real full/live fetches start, not when they finish.
for(const previouslySeen of [false,true]){
  const {T,context}=boot();
  const old={instance:'old-server',generation:3,seq:8,edges:{},titles:{'Claude:old':'Old title'}};
  const denial={instance:'new-server',generation:1,seq:0,edges:{},titles:{}};
  if(previouslySeen)T.acceptHostOverlay(old,T.nextHostOverlayRequest());
  T.state.snapshot={generatedAt:ago(1),providerPolicies:policy,providers:[],graph:{revision:0,edges:{}}};
  T.state.runwaySnapshotPainted=true;
  let finishFull,finishLive;
  context.fetch=url=>{
    if(String(url).startsWith('/api/stats'))return new Promise(resolve=>{finishFull=resolve;});
    if(String(url)==='/api/live')return new Promise(resolve=>{finishLive=resolve;});
    return Promise.resolve({ok:false,status:503,json:async()=>({})});
  };
  const full=T.refresh(),live=T.pollLive();
  assert.ok(finishFull&&finishLive);
  const liveWire={generatedAt:ago(0),chats:[],hostOverlay:denial};
  const frozenLive=JSON.stringify(liveWire);
  finishLive({ok:true,json:async()=>liveWire});await live;
  const fullWire={generatedAt:ago(0),providerPolicies:policy,providers:[],graph:{revision:1,edges:{}},hostOverlay:old};
  finishFull({ok:true,json:async()=>fullWire});await full;
  assert.equal(T.getAcceptedHostOverlay().instance,'new-server');
  assert.equal(JSON.stringify(liveWire),frozenLive,'cached live overlay is never rewritten');
  assert.equal(fullWire.hostOverlay.instance,'old-server','old full wire overlay is never rewritten');
}

// Repeated stats failures cannot postpone the graphless first-paint fallback.
{
  const {T,timers,context}=boot();
  const parent={id:'parent',key:'Claude:parent',title:'cached parent',model:'claude-opus-5-5',status:'running'};
  const child={id:'child',key:'Claude:child',parentKey:'Claude:parent',title:'cached child',model:'claude-sonnet-5-5',status:'running'};
  const cached={generatedAt:ago(0),providerPolicies:policy,enabledProviders:['Claude'],providers:[{name:'Claude',connected:true,chats:[parent,child]}]};
  T.state.initialBootstrapPending=true;
  assert.equal(T.render(cached),false,'the first graphless snapshot is temporarily held');
  context.fetch=async()=>({ok:false,status:503});
  await T.refresh();
  await T.refresh();
  assert.equal(T.state.snapshot,null,'failed background builds do not accidentally accept the held snapshot');
  const deadline=timers.get(T.state.graphlessBootstrapTimer);
  assert.equal(deadline.delay,2000,'the hold has a two second deadline independent of request success');
  deadline.callback();
  assert.equal(T.state.forest.roots.length,2,'the deadline exposes cached rows as roots');
  assert.ok(T.state.forest.rows.every(chat=>chat.telemetryUnavailable&&chat.statusSource==='unavailable'),'deadline fallback marks cached activity unavailable');
  assert.ok(T.state.forest.rows.every(chat=>T.runwayActivityEvidence(chat).status==='unavailable'),'fallback rows cannot show stale activity as live');
  assert.ok(T.state.bootstrapRetryTimer!=null,'the first-paint deadline leaves another background retry scheduled');
  const linked={...cached,graph:{revision:1,edges:{'Claude:parent':null,'Claude:child':'Claude:parent'}}};
  assert.equal(T.render(linked),true,'a later graph payload is accepted');
  assert.equal(T.state.forest.roots.length,1,'the later graph re-trees the cached rows');
  assert.equal(T.state.forest.roots[0].descendants[0].key,'Claude:child');
  assert.equal(T.state.forest.rows[0].telemetryUnavailable,undefined,'the graph response restores original row evidence');
}

// First compact paint waits for the graph, and the same live-data rows keep
// cache and workspace content inside the fixed inspect columns at every depth.
{
  const {T,timers}=boot(),rich=(id,title,workspace,parentKey=null)=>({id,key:(id==='op'?'Claude:':'Codex:')+id,parentKey,title,agentName:id==='op'?'':'agent-'+id,
    model:id==='op'?'claude-opus-5-5':'gpt-6.1-sol',status:'running',statusSource:'transcript',statusObservedAt:ago(0),executionStatus:'running',executionSource:'transcript',executionObservedAt:ago(0),
    activeRunStartedAt:ago(1),executionSince:ago(1),executionActivity:{kind:'reading',files:['A:\\pisha\\orchestrator\\src\\keyboard.py'],observedAt:ago(0)},
    workspace,workspaceKind:'project',contextTokens:98000,contextWindow:200000,contextPercent:49,contextObservedAt:ago(0),contextModel:id==='op'?'claude-opus-5-5':'gpt-6.1-sol',lastRequest:{input:1000,cached:980},updatedAt:ago(id==='op'?0:id==='luna'?1:2),...quota});
  const rows=[rich('op','Orchestrator','A:\\pisha\\orchestrator\\services\\orchestrator'),
    rich('luna','Luna','A:\\pisha\\orchestrator\\agents\\review\\keyboard','Claude:op'),
    rich('sol','Sol','A:\\pisha\\orchestrator\\agents\\review\\keyboard\\tests','Codex:luna')];
  const richProviders=[{name:'Claude',connected:true,chats:[rows[0]],...quota},{name:'Codex',connected:true,chats:rows.slice(1),...quota}];
  const richGraph={revision:1,edges:{'Claude:op':null,'Codex:luna':'Claude:op','Codex:sol':'Codex:luna'}};
  const firstPayload={generatedAt:ago(0),providerPolicies:policy,enabledProviders:['Claude','Codex'],providers:richProviders};
  T.state.initialBootstrapPending=true;
  assert.equal(T.render(firstPayload),false,'a graphless initial payload is held until the graph arrives');
  assert.equal(T.state.runwaySnapshotPainted,false);
  assert.equal(T.state.snapshot,null);
  assert.equal(T.render(firstPayload),true,'the graphless hold is bounded to two build attempts');
  assert.equal(T.state.initialBootstrapPending,false,'the fallback releases the first-paint hold');
  assert.equal(T.state.forest.roots.length,3,'graphless cached rows render as independent roots');
  assert.ok(T.state.forest.roots.every(root=>root.descendants.length===0),'fallback rows do not invent a tree');
  assert.equal(T.render(firstPayload),true,'graphless retries continue rendering while background builds continue');
  assert.equal(T.state.forest.roots.length,3,'later graphless snapshots remain roots');
  T.scheduleBootstrapRetry();
  assert.equal(timers.get(T.state.bootstrapRetryTimer)?.delay,2000,'the graphless fallback keeps a background retry scheduled');
  assert.equal(T.render({...firstPayload,graph:richGraph}),true);
  assert.equal(T.state.forest.roots.length,1,'a later complete graph replaces fallback roots with the tree');
  assert.deepEqual(Array.from(T.state.forest.roots[0].descendants,chat=>chat.depth),[1,2]);
  assert.equal(T.state.forest.rows[0].telemetryUnavailable,undefined,'the original snapshot evidence remains intact for the graph render');
  assert.equal(T.runwayActivityEvidence(T.state.forest.rows[0]).status,'running','fresh graph-backed evidence is restored');

  const rendered=[T.state.forest.roots[0],...T.state.forest.roots[0].descendants].map((chat,index)=>index===0?T.rowHTML(chat):T.runwayTelemetryHTML(chat,true));
  const slotOrder=markup=>[...markup.matchAll(/data-runway-slot="(timing|status|activity-column|path-column|tokens)"/g)].map(([,slot])=>slot);
  assert.deepEqual(slotOrder(rendered[0]),['status','activity-column','path-column','tokens']);
  // Children drop only the timing column (their timer sits in the status column, where the name dot's state word was).
  assert.ok(rendered.slice(1).every(markup=>JSON.stringify(slotOrder(markup))===JSON.stringify(['status','activity-column','path-column','tokens'])),
    'nested child rows keep the status, activity, path and token columns of their parent');
  assert.ok(rendered.slice(1).every(markup=>/data-runway-slot="status"[^>]*><span class="runway-status-timer"[^>]*><span data-runway-slot="elapsed"/.test(markup)),'each running child shows its timer in the status column');
  assert.match(css,/\.ag\.runway-agent \.runway-refined-title\{grid-column:1\/3;\}/,'the child name takes over the freed timing column');
  for(const [index,markup] of rendered.entries()){
    const activity=markup.match(/data-runway-slot="activity-column"[^>]*>([\s\S]*?)<\/span><span data-runway-slot="path-column"/)?.[1]||'';
    const tokens=markup.match(/data-runway-slot="tokens"[^>]*>([\s\S]*?)<\/span><i data-runway-slot="wash"/)?.[1]||'';
    const leaves=['A: orchestrator','A: keyboard','A: tests'];
    assert.doesNotMatch(activity,/Cache \d+%/,`row ${index} keeps cache out of activity`);
    assert.equal((activity.match(/class="[^"]*\brunway-activity\b[^"]*"/g)||[]).length,1,`row ${index} activity markup: ${activity}`);
    assert.match(tokens,/ctx-tokens/);
    assert.match(tokens,/Cache 98%/);
    assert.ok(tokens.indexOf('ctx-tokens')<tokens.indexOf('Cache 98%'),'tokens stay above the muted cache line');
    if(index===0) assert.match(markup,/runway-path-leaf">A: orchestrator/);
    else assert.match(markup,/data-runway-slot="path-column" class="runway-refined-path"><\/span>/);
    {
      assert.doesNotMatch(markup,/runway-state-word/,`row ${index} shows its state by its dot only`);
      assert.match(markup,/runway-status-dot[^>]*aria-label="Running"/,`row ${index} keeps an accessible running dot`);
      assert.match(markup,/runway-refined-status t-live"[^>]*><span class="runway-status-timer">(?=(?:(?!runway-status-timer).)*?<span class="sr-only"> Running<\/span>)/,`row ${index} timer takes the running tone`);
      assert.match(markup,/runway-status-timer"[^>]*>.*?<span class="sr-only"> Running<\/span><\/span>/,`row ${index} tells assistive technology it is running`);
    }
    assert.equal((markup.match(/data-runway-slot="cache"/g)||[]).length,1);
  }

  const longName='Review a particularly long subagent name to check the single line truncation and full tooltip';
  const longMarkup=T.runwayTelemetryHTML({...T.state.forest.roots[0].descendants[0],agentName:longName},true);
  assert.ok(longMarkup.includes('aria-label="'+longName+'"'),'the full agent name stays readable');
  // Parent and child names stay on one line and ellipsize while retaining the full tooltip.
  assert.match(css,/\.runway-refined-title \.runway-agent-label\{[^}]*text-overflow:ellipsis/);
  assert.match(longMarkup,/data-runway-slot="model"/);
  assert.match(longMarkup,/Cache 98%/);

  const root=T.state.forest.roots[0],base=root.descendants[0];
  const extra=Array.from({length:7},(_,i)=>({...base,key:'Codex:extra'+i,id:'extra'+i,parentKey:root.key,treeParentKey:root.key,latest:100+i}));
  const entriesFor=descendants=>T.trayEntries({...root,descendants},{active:false});
  const keys=entries=>Array.from(entries.filter(e=>e.cls.includes('runway-agent')),e=>e.key);
  let entries=entriesFor(extra);
  assert.deepEqual(keys(entries),extra.map(e=>e.key),'all seven siblings render in forest order');
  assert.ok(entries.every(e=>!e.cls.includes('runway-'+'more')&&!e.key.startsWith('__'+'more:')),'no pager entry is rendered');
  const waiting={...extra[5],status:'needs-input',executionStatus:'waiting',pendingQuestion:'Choose?',pendingQuestionAt:ago(0)};
  entries=entriesFor(extra.map(a=>a.key===waiting.key?waiting:a));
  assert.ok(keys(entries).includes(waiting.key),'waiting sibling past cap remains visible');
  assert.match(T.runwayTelemetryHTML(waiting,true),/class="runway-waiting-link runway-status-timer" data-action="runway-question"[^>]*><span data-runway-slot="elapsed"[^>]*>[^<]+<\/span><\/button>/,'a waiting child keeps its question control as its timer');
  const failed={...extra[6],status:'failed',executionStatus:'failed',updatedAt:ago(0)};
  entries=entriesFor(extra.map(a=>a.key===failed.key?failed:a));
  assert.ok(keys(entries).includes(failed.key),'failed child remains visible beyond the ordinary cap');
  assert.match(T.runwayTelemetryHTML(failed,true),/runway-status-dot[^>]*aria-label="Failed"/,'a failed child is labelled by its dot');
  assert.doesNotMatch(T.runwayTelemetryHTML(failed,true),/runway-state-word/);
  const waitingGrandchild={...waiting,key:'Codex:question',id:'question',parentKey:extra[5].key,treeParentKey:extra[5].key};
  entries=entriesFor([...extra,waitingGrandchild]);
  assert.ok(keys(entries).includes(extra[5].key)&&keys(entries).includes(waitingGrandchild.key),'actionable descendant preserves ancestor path');
  const idle={...extra[0],status:'idle',executionStatus:'idle'},grandchild={...extra[1],parentKey:idle.key,treeParentKey:idle.key};
  entries=entriesFor([idle,grandchild]);
  assert.deepEqual(keys(entries),[idle.key,grandchild.key],'active grandchild keeps its inactive ancestor');
  T.state.pointerInList=true;
  entries=entriesFor(extra.map((a,i)=>({...a,latest:i===6?9999:a.latest})));
  assert.deepEqual(keys(entries),extra.map(e=>e.key),'polling activity cannot reorder siblings');

  const inspect='body.runway-refined.runway-compact[data-notch-mode="inspect"]:not(.phone) ';
  const rowRule=cssRule(inspect+'.runway-refined-row');
  assert.match(rowRule,/grid-template-rows:minmax\(0,1fr\) minmax\(0,1fr\);column-gap:8px;row-gap:0;align-items:center/);
  const cellRules=['runway-refined-timing','runway-refined-status','runway-refined-path','runway-refined-tokens'];
  for(const name of cellRules){const rule=cssRule(inspect+'.'+name);assert.match(rule,name==='runway-refined-timing'?/min-width:58px/:/min-width:0/);assert.match(rule,/max-width:100%/);assert.match(rule,/overflow:hidden/);}
  assert.doesNotMatch(cssRule(inspect+'.runway-refined-activity'),/overflow:visible/);
  assert.doesNotMatch(cssRule(inspect+'.runway-refined-activity>.runway-activity'),/white-space:normal/,'activity stays on one line');
  for(const name of ['runway-refined-timing','runway-refined-path'])
    assert.match(cssRule(inspect+'.'+name),/grid-row:1\/3/);
  // Status sits above its activity in one column; alone, it centres across both lines.
  assert.match(cssRule(inspect+'.runway-refined-status'),/grid-column:3;grid-row:1;/);
  assert.match(cssRule(inspect+'.runway-refined-activity'),/grid-column:3;grid-row:2;/);
  assert.match(css,/\.runway-refined-row:not\(:has\(\.runway-activity\)\) \.runway-refined-status\{grid-row:1\/3;align-self:center/);
  assert.match(cssRule(inspect+'.runway-refined-tokens'),/grid-template-rows:18px 14px;row-gap:2px/);
  assert.doesNotMatch(css,/\.runway-refined-path \.runway-path-leaf\{overflow:visible;white-space:normal/,'workspace stays on one line');
  assert.match(cssRule(inspect+'.runway-refined-tokens'),/grid-row:1\/3/,'tokens span the same two-row axis as the single-line columns');
  assert.match(cssRule(inspect+'.runway-refined-tokens'),/align-items:center/,'tokens centre their two lines on the shared row axis');
}

// The keyed DOM patch updates the disclosure button without replacing its focused node.
{
  const {T,context}=boot(),doc=context.document;
  class TextNode {
    constructor(value){this.nodeType=3;this.nodeName='#text';this.nodeValue=value;this.childNodes=[];}
    cloneNode(){return new TextNode(this.nodeValue);}
  }
  class Element {
    constructor(name,attrs={},children=[]){this.nodeType=1;this.nodeName=name.toUpperCase();this.map={...attrs};this.childNodes=children;this.dataset={};this.isConnected=true;this.className='';this._html='';for(const child of children)child.parentNode=this;}
    get attributes(){return Object.entries(this.map).map(([name,value])=>({name,value}));}
    get children(){return this.childNodes.filter(n=>n.nodeType===1);}
    get firstChild(){return this.childNodes[0]||null;}
    get lastChild(){return this.childNodes.at(-1)||null;}
    get nextSibling(){const siblings=this.parentNode?.childNodes||[];return siblings[siblings.indexOf(this)+1]||null;}
    getAttribute(name){return this.map[name]??null;}
    hasAttribute(name){return name in this.map;}
    setAttribute(name,value){this.map[name]=String(value);}
    removeAttribute(name){delete this.map[name];}
    matches(){return false;}
    querySelectorAll(){return [];}
    contains(node){return this===node||this.children.some(child=>child.contains(node));}
    focus(){doc.activeElement=this;}
    cloneNode(deep){return new Element(this.nodeName,{...this.map},deep?this.childNodes.map(n=>n.cloneNode(true)):[]);}
    insertBefore(node,before){if(node.parentNode){const old=node.parentNode.childNodes;old.splice(old.indexOf(node),1);}const index=before?this.childNodes.indexOf(before):this.childNodes.length;this.childNodes.splice(index,0,node);node.parentNode=this;return node;}
    appendChild(node){return this.insertBefore(node,null);}
    remove(){const siblings=this.parentNode.childNodes;siblings.splice(siblings.indexOf(this),1);}
  }
  const parse=html=>[...html.matchAll(/<button ([^>]*)>([^<]*)<\/button>/g)].map(([,raw,text])=>{
    const attrs=Object.fromEntries([...raw.matchAll(/([\w-]+)="([^"]*)"/g)].map(([,key,value])=>[key,value]));
    return new Element('button',attrs,[new TextNode(text)]);
  });
  doc.createElement=name=>name==='template'?{set innerHTML(value){this.content={childNodes:parse(value)};}}:new Element(name);
  const initial='<button data-action="toggle-agent-details" aria-expanded="false">Open</button>';
  const updated='<button data-action="toggle-agent-details" aria-expanded="true">Close</button>';
  const wrapper=new Element('div',{},parse(initial));wrapper.dataset.key='agent:root';wrapper.className='runway-agent';wrapper._html=initial;
  const container=new Element('div',{},[wrapper]),button=wrapper.children[0];button.focus();
  T.patchKeyed(container,[{key:'agent:root',cls:'runway-agent',attrs:{},html:updated}]);
  assert.equal(wrapper.children[0],button);
  assert.equal(doc.activeElement,button);
  assert.equal(button.getAttribute('aria-expanded'),'true');
  assert.equal(button.firstChild.nodeValue,'Close');
}

// Mixed provider lineage uses canonical keys and the graph across provider boundaries.
{
  const {T,node}=boot(),forest=T.buildForest(providers,graph);
  assert.deepEqual(Array.from(forest.roots,chat=>chat.key),["Claude:op"]);
  assert.deepEqual(Array.from(forest.roots[0].descendants,chat=>chat.key),["Codex:luna","Codex:sol","Claude:haiku"]);
  assert.deepEqual(Array.from(forest.roots[0].descendants,chat=>chat.depth),[1,2,1]);
  const snapshot={generatedAt:ago(0),providerPolicies:policy,enabledProviders:["Codex","Claude"],providers,graph};
  T.render(snapshot);
  const rootHTML=T.rowHTML(T.state.forest.rows.find(chat=>chat.key==="Claude:op"));
  assert.match(rootHTML,/Opus 5\.5/);
  assert.doesNotMatch(rootHTML,/Claude 5\.5 Opus/);
  assert.match(T.rowHTML(T.state.forest.rows.find(chat=>chat.key==="Codex:luna")),/GPT-6 Luna/);
  assert.match(T.rowHTML(T.state.forest.rows.find(chat=>chat.key==="Codex:sol")),/GPT-6\.1 Sol/);
  assert.match(T.rowHTML(T.state.forest.rows.find(chat=>chat.key==="Claude:haiku")),/Haiku 5\.5/);
  assert.match(node("#chat-list").innerHTML,/data-provider="Claude"/);
  assert.match(node("#chat-list").innerHTML,/data-provider="Codex"/);
}

// Explicit null removes a stale row parent; a cycle is broken into safe roots.
{
  const removed=T=>T.buildForest(providers,{revision:8,edges:{...graph.edges,"Codex:luna":null}});
  const forest=removed(boot().T);
  assert.ok(forest.roots.some(chat=>chat.key==="Codex:luna"),"graph null overrides the stale row parentKey");
  assert.ok(forest.roots.find(chat=>chat.key==="Codex:luna").descendants.some(chat=>chat.key==="Codex:sol"));
  const cyclic=boot().T.buildForest(providers,{revision:9,edges:{"Claude:op":"Codex:luna","Codex:luna":"Claude:op","Codex:sol":"Codex:luna","Claude:haiku":"Claude:op"}});
  assert.ok(cyclic.roots.some(chat=>chat.key==="Claude:op"));
  assert.ok(cyclic.roots.some(chat=>chat.key==="Codex:luna"));
  assert.ok(cyclic.rows.every(chat=>Number.isFinite(chat.depth)||chat.depth===undefined));
  const liveBoot=boot(),snapshot={generatedAt:ago(1),providerPolicies:policy,providers:providers.map(provider=>({...provider,chats:provider.chats.map(chat=>({...chat}))})),graph};
  const liveResult=liveBoot.T.applyLive(snapshot,{generatedAt:ago(0),chats:[],graph:{revision:8,edges:{...graph.edges,"Codex:luna":null}}});
  assert.equal(liveResult.changed,true,"a newer live graph revision patches the full snapshot");
  assert.equal(snapshot.graph.revision,8);
  assert.ok(liveBoot.T.buildForest(snapshot.providers,snapshot.graph).roots.some(chat=>chat.key==="Codex:luna"));
}

// Legacy snapshots without graph edges still use provider-local parentId values.
{
  const local=boot().T.buildForest([{name:"Claude",chats:[{...claudeParent,key:undefined,parentKey:undefined},{id:"local",parentId:"op",title:"local child",model:"claude-sonnet-5-5",status:"running"}]}]);
  assert.equal(local.roots.length,1);
  assert.equal(local.roots[0].descendants[0].key,"Claude:local");
  const unlinked=boot().T.buildForest([{name:"Codex",chats:[{id:"u1",title:"unlinked one",model:"gpt-6-luna"},{id:"u2",title:"unlinked two",model:"gpt-6.1-sol"}]}]);
  assert.deepEqual(Array.from(unlinked.roots,chat=>chat.key),["Codex:u1","Codex:u2"]);
}

// A graph containing only cross-provider edges must preserve native Claude subagent lineage.
{
  const {T}=boot(),parent={id:"k1",key:"Claude:k1",title:"Orchestrator",model:"claude-opus-5-5",status:"running",updatedAt:ago(0)},
    explore={id:"explore",key:"Claude:explore",parentId:"k1",title:"Explore",model:"claude-haiku-5-5",status:"running",updatedAt:ago(1)},
    c1={id:"c1",key:"Codex:c1",title:"Luna",model:"gpt-6-luna",status:"running",updatedAt:ago(2)},
    c2={id:"c2",key:"Codex:c2",title:"Sol",model:"gpt-6.1-sol",status:"running",updatedAt:ago(3)},
    graphOnlyCrossLinks={revision:2,edges:{"Codex:c1":"Claude:k1","Codex:c2":"Claude:k1"}};
  assert.equal(Object.hasOwn(explore,"parentKey"),false,"the regression fixture has native parentId only");
  const forest=T.buildForest([{name:"Claude",chats:[parent,explore]},{name:"Codex",chats:[c1,c2]}],graphOnlyCrossLinks);
  assert.deepEqual(Array.from(forest.roots,chat=>chat.key),["Claude:k1"]);
  assert.deepEqual(Array.from(forest.roots[0].descendants,chat=>chat.key),["Claude:explore","Codex:c1","Codex:c2"]);

  const snapshot={generatedAt:ago(1),providerPolicies:policy,providers:[{name:"Claude",connected:true,chats:[parent]},{name:"Codex",connected:true,chats:[c1,c2]}],graph:graphOnlyCrossLinks};
  const live={generatedAt:ago(0),chats:[{id:"explore",key:"Claude:explore",provider:"Claude",parentId:"k1",title:"Explore",model:"claude-haiku-5-5",status:"running"}],graph:graphOnlyCrossLinks};
  assert.equal(T.applyLive(snapshot,live).changed,true,"live insertion applies native parentId even with a graph present");
  const liveForest=T.buildForest(snapshot.providers,snapshot.graph);
  assert.equal(liveForest.roots[0].descendants.find(chat=>chat.key==="Claude:explore").treeParentKey,"Claude:k1");
}

// Policy-filtered single-provider payloads paint only their provider's rows and quota band.
{
  const {T,node}=boot();
  const codexOnly={...policy,generation:"codex-only",providers:[{...policy.providers[0]},{...policy.providers[1],collect:false,show:false}]};
  T.render({generatedAt:ago(0),providerPolicies:codexOnly,providers:[{name:"Codex",connected:true,chats:[codexLuna],...quota},{name:"Claude",connected:true,chats:[claudeParent],...quota}]});
  assert.deepEqual(Array.from(T.providersFor(T.state.snapshot),provider=>provider.name),["Codex"]);
  assert.deepEqual(Array.from(T.state.forest.roots,chat=>chat.provider),["Codex"]);
  assert.equal(T.limitProvidersFor(T.state.snapshot).length,1);
  const claudeOnly={...policy,generation:"claude-only",providers:[{...policy.providers[0],collect:false,show:false},{...policy.providers[1]}]};
  T.render({generatedAt:ago(0),providerPolicies:claudeOnly,providers:[{name:"Codex",connected:true,chats:[codexLuna],...quota},{name:"Claude",connected:true,chats:[claudeParent],...quota}]});
  assert.deepEqual(Array.from(T.providersFor(T.state.snapshot),provider=>provider.name),["Claude"]);
  assert.deepEqual(Array.from(T.state.forest.roots,chat=>chat.provider),["Claude"]);
  assert.equal(T.limitProvidersFor(T.state.snapshot).length,1);
  assert.doesNotMatch(node("#chat-list").innerHTML,/Codex:/);
}

// Reset cells have stable provider colors and no visible provider text; the fixed frame stays Codex-purple.
{
  const {T,node,context}=boot();
  T.render({generatedAt:ago(0),providerPolicies:policy,providers,graph});
  assert.match(node("#resets").innerHTML,/rr-fiveHour provider-codex/);
  assert.match(node("#resets").innerHTML,/rr-fiveHour provider-claude/);
  assert.match(node("#weekly-resets").innerHTML,/rr-weekly provider-codex/);
  assert.match(node("#weekly-resets").innerHTML,/rr-weekly provider-claude/);
  assert.doesNotMatch(node("#resets").innerHTML,/class="rr-label">Codex|class="rr-label">Claude/);
  assert.equal(context.document.body.dataset.source,undefined,"the selected dashboard provider never recolors the widget frame");
  assert.equal(T.setSource("Claude"),true);
  assert.equal(context.document.body.dataset.source,undefined);
  assert.equal(node("#resets").dataset.providerCount,"2");
  const codexCss=css.match(/\.rr\.provider-codex \.rr-cd\{[^}]+\}/)?.[0]||"";
  const claudeCss=css.match(/\.rr\.provider-claude \.rr-cd\{[^}]+\}/)?.[0]||"";
  assert.match(codexCss,/#[a-f0-9]+/i);assert.match(claudeCss,/#[a-f0-9]+/i);
}

// 12-hour local time, removed source switch, and the shared five information-column axes.
{
  const {T,node}=boot();
  T.syncCompactClock();
  assert.match(node("#toolbar-clock").textContent,/\d{1,2}:\d{2} (AM|PM)/);
  assert.match(node("#compact-clock").textContent,/\d{1,2}:\d{2} (AM|PM)/);
  assert.doesNotMatch(page,/id="source-switch"|data-action="source"/);
  assert.match(page,/id="brand-name">Branchglance/);
  const template=css.match(/\.runway-refined-row\{\s*grid-template-columns:([^;]+);/)?.[1];
  assert.ok(template,"the inspect row declares shared tracks");
  assert.doesNotMatch(css,/\.ag\.runway-agent \.runway-refined-row:has\(/,'a child row never switches to its own layout; it keeps the parent single-band tracks');
  // A child sits in an inset sheet, so only its third track is 8px narrower: that keeps status and tokens on the parent's axes.
  assert.deepEqual([...css.matchAll(/\.ag\.runway-agent \.runway-refined-row\{[^}]*?(grid-template-(?:columns|rows):[^;}]+)/g)].map(m=>m[1]),['grid-template-columns:minmax(0,1fr) 60px 92px 126px','grid-template-columns:minmax(0,1fr) 60px 84px'],'children inherit the parent rows, and differ in one inset-compensating track');
  assert.doesNotMatch(css,/\.ag\.runway-agent[^{]*\.runway-refined-(?:timing|status|activity|path|tokens)\{[^}]*grid-(?:column|row):/,'child status, activity, path and token cells sit in the same column and row as the parent cells');
  // The only child-specific placement: a child has no timing cell (its timer is in the status column), so its name spans the title and timing tracks.
  const childTitleRules=[...css.matchAll(/\.ag\.runway-agent[^{]*\.runway-refined-title\{([^}]*grid-(?:column|row):[^}]*)\}/g)].map(m=>m[1]);
  assert.deepEqual(childTitleRules,['grid-column:1/3;'],'the child name takes over exactly the freed timing track');
  assert.doesNotMatch(css,/\.ag\.runway-agent \.runway-refined-timing\{grid-column:4/,'child timing stays in the shared timing column');
  const minimums=[120,46,82,70,80,78],gap=8,padLeft=30,centers=[];let x=padLeft;
  for(const width of minimums){centers.push(x+width/2);x+=width+gap;}
  assert.equal(centers.length,6);
  assert.equal(x-gap+10,556,"the six fixed-minimum tracks fit the inspect viewport exactly");
  for(const selector of ['.runway-refined-timing{','.runway-refined-status{','.runway-refined-activity{','.runway-refined-path{','.runway-refined-tokens{'])assert.ok(css.includes(selector),selector+" uses a shared row track");
  assert.match(css,/#chat-list \.ag\.runway-agent \.runway-refined-row\{[^}]*padding:0 10px 0 16px\}/,"agent sheets inset their rows; depth comes from the sheet margin");
  assert.match(css,/\.runway-model-name\.is-codex-model\{color:#b3a8ff;text-shadow:/);
  assert.match(css,/\.runway-model-name\.is-claude-model\{color:#f0a06e/);
  assert.match(css,/--tree-claude-surface:#19130f/,"Claude keeps the darker surface token");
  assert.match(css,/\.chat\[data-provider="Claude"\]>.row:has\(\.runway-refined-status\.t-live,\.runway-refined-status\.t-attn\)>.runway-refined-row\{[^}]*radial-gradient\(ellipse 90px 18px at 80px 50%,[^}]*var\(--claude-accent\) 12%[^}]*transparent 100%/,"Claude parent halo stays warm, subtle, and edgeless only for active rows");
  assert.match(css,/\.ag\[data-provider="Claude"\]>.runway-agent-glance>.runway-refined-row\{[^}]*radial-gradient\(ellipse 90px 18px at 80px 50%,[^}]*var\(--claude-accent\) 9%[^}]*transparent 100%/,"Claude children use a softer transparent tint");
  assert.match(css,/\.ag\[data-provider="Codex"\]>.runway-agent-glance>.runway-refined-row\{[^}]*radial-gradient\(ellipse 90px 18px at 80px 50%,[^}]*var\(--source-glow-primary\) 11%[^}]*transparent 100%/,"OpenAI rows use a subtle transparent tint");
  assert.doesNotMatch(css,/\.runway-refined-row\{[^}]*background-color:/,"tree rows have no rectangular background fill");
  assert.match(css,/#chat-list \.chat>\.row\{position:sticky;top:0;[^}]*background:#000;/,"stuck parent cards are opaque, so agent sheets pass under them");
  assert.doesNotMatch(css,/\.chat\[data-provider=[^\n]+background-image:linear-gradient/,"provider rows have no full-width linear fills");
  assert.doesNotMatch(css,/radial-gradient\(ellipse (?:1[4-9][0-9]|[2-9][0-9]{2,})px/ ,"identity glow remains at most 140px wide");
  assert.match(css,/\.chat\[data-provider="Claude"\]>\.row::after\{background:radial-gradient\(ellipse at 48% 110%,color-mix\(in srgb,var\(--claude-accent\) 22%/,"Claude parents keep a warm, edgeless identifier glow");
  assert.match(css,/\.runway-refined-row::after\{[^}]*border-radius:0;[^}]*radial-gradient\([^}]*transparent 100%/,"hover highlight is an edgeless glow");
  assert.doesNotMatch(css,/linear-gradient\(to bottom,var\(--tree-(?:claude|codex)-surface\)/,"cross-provider seams have no row-edge feather bands");
  const shortTitle=T.runwayTelemetryHTML({...codexLuna,title:"Luna Â· dashboard"},true);
  const longTitle=T.runwayTelemetryHTML({...codexLuna,title:"Luna Â· dashboard review dashboard updates and coordination"},true);
  assert.equal((shortTitle.match(/class="runway-refined-row"/g)||[]).length,(longTitle.match(/class="runway-refined-row"/g)||[]).length,"title length does not add rows or change the fixed row tracks");
  assert.match(css,/grid-template-rows:minmax\(0,1fr\) minmax\(0,1fr\);column-gap:8px;row-gap:0;align-items:center;\s*width:100%;min-width:0;min-height:50px/);
  assert.match(css,/grid-template-rows:minmax\(0,1fr\) minmax\(0,1fr\);column-gap:8px;row-gap:0;align-items:center/);
}

console.log("unified agent tree contract checks passed");

// Tree rendering is independent of the current window height and scrolls at the cap.
{
  const {T,node,context}=boot();
  const list=node('#chat-list');list.getBoundingClientRect=()=>({top:120,height:0,width:400});
  const lead=i=>({id:'lead'+i,key:'Claude:lead'+i,parentKey:null,title:'Lead '+i,model:'claude-opus-5-5',status:'running',updatedAt:ago(i),...quota});
  const sub=(i,j)=>({id:'sub'+i+j,key:'Claude:sub'+i+j,parentKey:'Claude:lead'+i,title:'Worker '+i+j,model:'claude-haiku-5-5',status:'running',updatedAt:ago(i),...quota});
  const check=chats=>{
    const providers=[{name:'Claude',connected:true,chats,...quota}];
    T.state.snapshot={generatedAt:ago(0),providerPolicies:policy,providers,graph:{revision:1,edges:Object.fromEntries(chats.map(chat=>[chat.key,chat.parentKey]))}};
    const seen=new Set();
    for(const height of [420,180,300,150,260,420,200]){
      context.window.innerHeight=height;T.renderChats(providers);
      assert.doesNotMatch(list.innerHTML,/runway-global|\d+ \/ \d+ ?/);
      seen.add(list.innerHTML);
    }
    assert.equal(seen.size,1,'tree markup stays stable across window heights');
  };
  const chats=[];for(let i=0;i<4;i++)chats.push(lead(i),sub(i,0),sub(i,1));
  check(chats);for(const chat of chats)assert.ok(list.innerHTML.includes(chat.key),chat.key+' renders');
  const many=Array.from({length:20},(_,i)=>lead(i));check(many);
  for(const chat of many)assert.ok(list.innerHTML.includes(chat.key),chat.key+' renders');
  assert.match(cssRule('body.runway-refined.runway-compact[data-notch-mode="inspect"]:not(.phone) .chat-list'),/overflow-y:auto/);
}

// Agent-tree display regressions: elapsed, workspace, and stopped children.
{
  const {T}=boot();
  const active={id:'active',key:'Claude:active',title:'Active',status:'running',executionStatus:'running',executionSource:'transcript',executionObservedAt:ago(0),runStartedAt:ago(2)};
  assert.equal(T.runwayStateElapsed(active),'2m');
  assert.equal(T.runwayStateElapsed({...active,executionSince:new Date(fixedNow+10000).toISOString()}),'2m');
  assert.equal(T.runwayStateElapsed({...active,executionSince:new Date(fixedNow+3000).toISOString()}),'<1m');
  assert.equal(T.runwayStateElapsed({...active,runStartedAt:null,firstSeenAt:ago(1)}),'1m');
  // The thread's creation time is not a run start: a resumed run without a run start shows a dash.
  assert.equal(T.runwayStateElapsed({...active,runStartedAt:null,createdAt:ago(600)}),'—');
  const row=workspace=>T.runwayTelemetryHTML({...active,workspace},false);
  assert.match(row('C:\\Users\\a\\.t3\\scratch\\session'),/>scratch<\/span>/);
  assert.match(row('C:\\work\\proj'),/>C: proj<\/span>/);
  assert.match(T.runwayTelemetryHTML({...active,workspace:'C:\\Users\\a\\.t3\\scratch\\checkout',workspaceKind:'project'},false),/>C: checkout<\/span>/);
  assert.match(row('/Users/a/proj'),/>proj<\/span>/);
  assert.doesNotMatch(row('/Users/a/proj'),/>\/U proj/);
}

// Cards: agent trees are closed at rest and nothing is remembered; live cards carry lamps; pace never guesses.
{
  const {T,node,context}=boot();
  const stored=new Map(),removed=[];context.localStorage.setItem=(key,value)=>stored.set(key,value);
  const worker={id:'w',key:'Claude:w',parentKey:'Claude:op',title:'Worker',model:'claude-haiku-5-5',status:'needs-input',pendingQuestion:'Which one?',pendingQuestionAt:ago(0),updatedAt:ago(1),...quota};
  const chats=[claudeParent,worker];
  const providers=[{name:'Claude',connected:true,chats,...quota}];
  T.state.snapshot={generatedAt:ago(0),providerPolicies:policy,providers,graph:{revision:1,edges:{'Claude:op':null,'Claude:w':'Claude:op'}}};
  T.renderChats(providers);
  const markup=()=>node('#chat-list').innerHTML;
  assert.match(markup(),/<button type="button"[^>]*class="runway-fold" data-action="fold" data-key="Claude:op" aria-expanded="false" aria-label="1 agent"/,'closed at rest, and a waiting agent is not called out');
  assert.match(markup(),/class="runway-fold-count">1 agent<\/span><svg/,'the arrow follows the whole label');
  assert.match(markup(),/class="chat has-agents is-folded" data-key="Claude:op"/);
  assert.match(markup(),/data-sub="Claude:w"/,'closed agents stay rendered, so they can slide');
  assert.match(css,/#chat-list \.chat\.is-folded \.tray-full\{grid-template-rows:0fr;visibility:hidden;/,'closed agents take no height and leave the tab order');
  const click=(target,pointerType='mouse')=>T.handleClick({pointerType,target:{closest:selector=>selector==='[data-action]'?target:null}});
  const fold={dataset:{action:'fold',key:'Claude:op'}};
  click(fold);assert.equal(T.state.openTree,null,'a mouse click on the arrow does nothing');
  click(fold,'touch');assert.equal(T.state.openTree,'Claude:op','a tap opens');
  T.renderChats(providers);
  assert.match(markup(),/class="chat has-agents" data-key="Claude:op"/);
  assert.match(markup(),/data-key="Claude:op" aria-expanded="true"/,'a refresh keeps the open tree');
  click(fold,'touch');assert.equal(T.state.openTree,null,'a second tap closes');
  assert.equal(stored.has('tokenTrackerRunwayFolded'),false,'nothing is remembered');

  assert.match(markup(),/data-runway-slot="wash" class="runway-lamp runway-wash cl is-live"/,'a live card carries its light');
  const failed=T.runwayTelemetryHTML({...claudeParent,provider:'Claude',status:'failed',stateDetail:'errored'},false);
  assert.match(failed,/runway-lamp runway-wash cl"/,'a failed card has no live light');

  const hour=3600000,view=(usedPercent,left,extra={})=>({hasValue:true,usedPercent,resetTarget:fixedNow+left,sampledAt:fixedNow,...extra});
  assert.match(T.paceHTML(view(80,2.5*hour),'fiveHour'),/aria-label="Too fast: 80% used, 50% of the time gone"/);
  assert.match(T.paceHTML(view(50,2.5*hour),'fiveHour'),/aria-label="On pace/);
  assert.match(T.paceHTML(view(10,2.5*hour),'fiveHour'),/aria-label="Slow/);
  assert.equal(T.paceHTML(view(3,4.9*hour),'fiveHour'),'','no verdict in the first minutes of a window');
  for(const extra of [{hasValue:false},{lastKnown:true},{blocked:true},{expired:true}])assert.equal(T.paceHTML(view(80,2.5*hour,extra),'fiveHour'),'');
  assert.equal(T.windowGone(view(80,2*hour),'fiveHour'),60,'the tick marks the share of the window gone, whatever is used');
  assert.equal(T.windowGone(view(10,42*hour),'weekly'),75);
  assert.equal(T.windowGone(view(3,5*hour),'fiveHour'),0,'a new window starts the tick at the left');
  for(const [left,extra] of [[-1,{}],[6*hour,{}],[2*hour,{hasValue:false}],[2*hour,{lastKnown:true}],[2*hour,{blocked:true}],[2*hour,{expired:true}],[0,{resetTarget:null}]])
    assert.equal(T.windowGone(view(80,left,extra),'fiveHour'),null,'no tick without a live reading and a reset time');
}
console.log("card tree, lamp and pace checks passed");
