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

// Token-size warnings, branch names and the cache line rule (0.5.0).
const claude=(over={})=>({id:'a',key:'Claude:a',provider:'Claude',title:'Chat',model:'claude-opus-5-6',contextModel:'claude-opus-5-6',status:'running',
  executionStatus:'running',executionSource:'hook',executionObservedAt:ago(0),executionSince:ago(5),contextTokens:90000,contextWindow:1000000,contextObservedAt:ago(1),
  usageUpdatedAt:ago(1),cacheTtlSeconds:3600,lastRequest:{input:100,cached:97},updatedAt:ago(0),workspace:'C:/acme-api',descendants:[],...over});
const coldChat=(over={})=>claude({status:'idle',executionStatus:'idle',executionTerminalAt:ago(52),stateDetail:'completed',contextTokens:168000,
  contextObservedAt:ago(52),usageUpdatedAt:ago(52),updatedAt:ago(52),...over});
const snapshot=chats=>({generatedAt:ago(0),providerPolicies:policy,providers:[{name:'Codex',connected:true,chats:[]},{name:'Claude',connected:true,chats,...quota}]});
const cacheText=markup=>markup.match(/data-runway-slot="cache"[^>]*>([^<]*)</)?.[1]??null;

{
  const {T}=boot();assert.equal(T.render(snapshot([claude()])),true);
  const text=(over,agent=false)=>cacheText(T.runwayTelemetryHTML(claude(over),agent));
  const haiku={model:'claude-haiku-5-5',contextModel:'claude-haiku-5-5'},child={treeParentKey:'Claude:root'};
  assert.equal(text({}),'Cache 97%');
  assert.equal(text({contextTokens:200000}),'Cache 97%','the limit itself is not past it');
  assert.equal(text({contextTokens:200001}),'Past 200K');
  assert.equal(text({contextTokens:240000,...child},true),'Cache 97%','subagents are not chats to restart');
  assert.equal(text({...haiku,contextTokens:79999}),'Cache 97%');
  assert.equal(text({...haiku,contextTokens:80000}),'5x at 100K');
  assert.equal(text({...haiku,contextTokens:100000}),'5x at 100K');
  assert.equal(text({...haiku,contextTokens:100001}),'5x price');
  assert.equal(text({...haiku,contextTokens:100001,...child},true),'5x price','subagents pay it too');
  assert.equal(text({model:'claude-haiku-4-5',contextModel:'claude-haiku-4-5',contextTokens:120000,contextWindow:200000}),'60% full','only Haiku 5.5 has the step; past half the window the line says why the count is coloured');
  assert.equal(text({...haiku,contextTokens:120000,lastRequest:null}),'5x price','the warning needs the token count, not the cache share');
  assert.equal(text({contextTokens:240000,provider:'Codex',key:'Codex:a'}),'Cache 97%');
  const red=T.runwayTelemetryHTML(claude({...haiku,contextTokens:100001}));
  assert.match(red,/runway-context-used t-err/);assert.match(red,/runway-refined-cache t-err/);
  // A nearly full window stays red when the warning is only yellow.
  assert.match(T.runwayTelemetryHTML(claude({contextTokens:800000})),/runway-context-used t-err/);
}

{
  const {T}=boot();assert.equal(T.render(snapshot([claude()])),true);
  // No token count: no lone cache share.
  const compacting=T.runwayTelemetryHTML(claude({status:'compacting',executionStatus:'compacting',compactionStartedAt:ago(0),executionCompactionStartedAt:ago(0)}));
  assert.equal(cacheText(compacting),null);assert.match(compacting,/aria-label="The token count returns with the next reply">—/);
  assert.equal(cacheText(T.runwayTelemetryHTML(claude({contextModel:'claude-sonnet-5-6'}))),null);
}

{
  // Cold cache: an idle 1-hour chat comes back for its last ten minutes.
  const {T}=boot(),left=over=>T.coldLeft(coldChat(over));
  assert.equal(T.render(snapshot([coldChat()])),true);
  assert.equal(left({}),8*60000);
  for(const [why,over] of Object.entries({
    'too early':{usageUpdatedAt:ago(49)},'already cold':{usageUpdatedAt:ago(60)},'clock skew':{usageUpdatedAt:ago(-5)},'small chat':{contextTokens:99999},
    'five-minute cache':{cacheTtlSeconds:300},'unknown cache':{cacheTtlSeconds:undefined},'closed chat':{stateDetail:'finished'},'failed':{executionStatus:'failed'},
    'silent tool call':{executionStatus:'running',executionTerminalAt:null,stateDetail:null},'no hooks':{executionStatus:'unavailable',executionSource:'unavailable'},
    'subagent':{treeParentKey:'Claude:root'},'unavailable':{telemetryUnavailable:true}}))assert.equal(left(over),0,why);
  const row=T.runwayTelemetryHTML(coldChat());
  assert.equal(cacheText(row),'Cold in 8m');assert.match(row,/>Idle 52m</);assert.match(row,/runway-refined-status t-mute/);assert.doesNotMatch(row,/runway-state-glyph/);
  assert.equal(T.visibleRoots(T.state.forest).length,1);assert.equal(T.notch.cold,1);assert.equal(T.notch.active,0,'an idle chat is not active work');
  // It never opens the list by itself, but hovering reaches it even when nothing else is running.
  assert.equal(T.notch.autoExpanded,false);assert.equal(T.compactModeForState(),'controls');
  T.notch.inspecting=true;assert.equal(T.compactModeForState(),'inspect');T.notch.inspecting=false;
  // Keep open holds a list that is already open, and still doesn't open one.
  T.keepOpenState.value=true;assert.equal(T.compactModeForState(),'controls');
  T.notch.mode='inspect';assert.equal(T.compactModeForState(),'inspect');T.notch.mode='controls';T.keepOpenState.value=false;
  T.state.query='nothing-matches';assert.equal(T.visibleRoots(T.state.forest).length,0,'search still filters it');T.state.query='';
  T.state.hiddenChats.add('Claude:a');assert.equal(T.visibleRoots(T.state.forest).length,0,'a hidden chat stays hidden');T.state.hiddenChats.clear();
  assert.equal(T.render(snapshot([coldChat({usageUpdatedAt:ago(61)})])),true);
  assert.equal(T.visibleRoots(T.state.forest).length,0);assert.equal(T.notch.cold,0);
}

{
  // The branch replaces the folder; the folder is the fallback and stays in the tooltip.
  const {T}=boot();assert.equal(T.render(snapshot([claude()])),true);
  const leaf=over=>T.runwayTelemetryHTML(claude(over)).match(/runway-path-leaf">((?:[^<]|<wbr>)*)</)?.[1]?.replace(/<wbr>/g,'');
  assert.equal(leaf({branch:'fix/login'}),'fix/login');assert.equal(leaf({branch:null}),'C: acme-api');assert.equal(leaf({}),'C: acme-api');
  assert.equal(leaf({workspace:'C:/scratch'}),'scratch');assert.equal(leaf({workspace:'C:/scratch',branch:'main'}),'main');
  assert.equal(leaf({workspace:null,branch:'main'}),'main');
  assert.match(T.runwayTelemetryHTML(claude({branch:'fix/login'})),/aria-label="Branch: fix\/login\. Workspace: C:\\acme-api"/);
  assert.match(T.runwayTelemetryHTML(claude({provider:'Codex',key:'Codex:a',branch:'x'})),/aria-label="Branch when this session started: x/);
  assert.match(T.runwayTelemetryHTML(claude({branch:'<img>'})),/&lt;img&gt;/);
  assert.equal(T.matchesQuery(claude({branch:'fix/login'}),T.parseQuery('fix/login')),true);
  // A live update changes and clears it; an update that says nothing keeps it.
  const data=snapshot([claude({branch:'one'})]),live=over=>{T.applyLive(data,{generatedAt:ago(0),chats:[{id:'a',key:'Claude:a',provider:'Claude',status:'running',...over}],complete:true});return data.providers[1].chats[0].branch;};
  assert.equal(live({branch:'two'}),'two');assert.equal(live({}),'two');assert.equal(live({branch:null}),null);
}
