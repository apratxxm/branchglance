// Limit windows: state, start, pace and run-out time, as the widget draws them and as setSnapshot hands them to Insights.
process.env.TZ="America/New_York";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { readCss } from "./css_text.mjs";

const app=fs.readFileSync(new URL("../token_tracker/static/app.js",import.meta.url),"utf8");
const MIN=60000,HOUR=60*MIN,DAY=24*HOUR;
const START=Date.parse("2026-12-17T14:52:00-05:00"); // a Thursday
let now=START;
class TestDate extends Date{constructor(...args){super(...(args.length?args:[now]));}static now(){return now;}}

function boot({clock="12"}={}){
  const nodes=new Map(),stored=new Map([["branchglanceClockFormat",clock]]);
  const node=selector=>{
    if(!nodes.has(selector))nodes.set(selector,{innerHTML:"",textContent:"",value:"",hidden:false,title:"",className:"",dataset:{},attributes:{},style:{setProperty(key,value){this[key]=value;}},
      classList:{add(){},remove(){},toggle(){}},querySelector(){return null;},querySelectorAll(){return [];},contains(){return false;},setAttribute(key,value){this.attributes[key]=String(value);},getAttribute(key){return this.attributes[key]??null;},removeAttribute(key){delete this.attributes[key];},
      addEventListener(){},removeEventListener(){},focus(){},blur(){},replaceWith(){},getClientRects(){return [];}});
    return nodes.get(selector);
  };
  const sent=[];
  const context={window:{__TOKEN_TRACKER_TEST__:true,__TOKEN_TRACKER_RUNWAY__:true,__TOKEN_TRACKER_REFINED__:true,__TOKEN_TRACKER_COMPACT__:true,addEventListener(){},
    TokenTrackerDashboard:{setSnapshot:(...args)=>sent.push(args)}},
    document:{body:{dataset:{},classList:{add(){},remove(){},toggle(){}}},querySelector:selector=>selector==="#source-switch"?null:node(selector),querySelectorAll:()=>[],createElement:()=>node("#made"),documentElement:{style:{setProperty(){}}},hidden:false,activeElement:null,addEventListener(){}},
    localStorage:{getItem:key=>stored.get(key)??null,setItem:(key,value)=>stored.set(key,value)},fetch:async()=>({ok:true,json:async()=>({})}),Intl,Date:TestDate,Math,Number,JSON,AbortController,AbortSignal,URLSearchParams,
    setTimeout:()=>1,clearTimeout(){},setInterval:()=>0};
  vm.createContext(context);vm.runInContext(app,context);
  return {T:context.window.__tokenTrackerTest,node,sent};
}
const policy={schemaVersion:1,generation:"g",providers:["Codex","Claude"].map(name=>({name,collect:true,show:true}))};
const iso=ms=>new Date(ms).toISOString();
const band=(percent,resetMs)=>({percent,resetAt:resetMs==null?null:resetMs/1000});
const ABSENT={percent:null,resetAt:null,absent:true};
const row=(name,fiveHour,weekly,{age=0,...extra}={})=>({name,connected:true,identityVerified:true,identityGeneration:"i1",chats:[],fiveHour,weekly,limitsUpdatedAt:iso(now-age),...extra});
const show=(T,...providers)=>{T.state.snapshot={generatedAt:iso(now),providerPolicies:policy,providers};T.state.lastOkAt=now;T.renderLimits(T.state.snapshot);return T.state.snapshot;};
const plain=value=>JSON.parse(JSON.stringify(value));
const okWeek=()=>band(30,now+4*DAY);
const {T,node}=boot();
const five=(item,extra={},name="Codex",weekly=okWeek())=>T.limitWindow(row(name,item,weekly,extra),"fiveHour");
const state=(...args)=>five(...args).state;

// States, in the plan's order.
{
  assert.equal(state(ABSENT),"none");
  assert.equal(state(ABSENT,{stale:true}),"unknown","a saved row says nothing about the plan now");
  assert.equal(state(band(0,null)),"notStarted");
  assert.equal(state(band(0,now+5*HOUR)),"notStarted","Codex moves its reset until the first message");
  assert.equal(state(band(0,now-30*MIN+5*HOUR),{age:30*MIN}),"notStarted","measured from the sample, not from now");
  assert.equal(state(band(0,now+5*HOUR-3*MIN)),"live","over 2 minutes from the moving reset it has begun");
  assert.equal(state(band(0,now+5*HOUR),{},"Claude"),"live","Claude at 0% with a reset has started");
  assert.equal(state(band(41,now)),"ended","a passed reset ends it, however fresh the reading");
  assert.equal(state(band(41,now-MIN),{age:9*HOUR}),"ended");
  assert.equal(state(band(41,null)),"unknown");
  assert.equal(state(null),"unknown");
  assert.equal(state(band(41,now+HOUR),{limitsUpdatedAt:null}),"unknown");
  assert.equal(state(band(100,now+HOUR)),"usedUp");
  assert.equal(state(band(100,now+HOUR),{age:42*MIN}),"usedUp");
  assert.equal(state(band(41,now+HOUR),{age:10*MIN}),"live");
  assert.equal(state(band(41,now+HOUR),{age:10*MIN+1000}),"old");
  assert.equal(state(band(41,now+HOUR),{identityVerified:false},"Claude"),"old");
  for(const item of [ABSENT,band(0,null),band(41,now-MIN),band(41,null)]){
    const view=five(item);assert.equal(view.start,null);assert.equal(view.countedFrom,null);assert.equal(view.ratio,null);assert.equal(view.verdict,null);
  }
}

// Start: the reset is rounded to the minute first, so a wobble at an hour boundary can't move the counted hour.
{
  const noon=Date.parse("2026-12-17T12:00:00-05:00");
  for(const wobble of [-20000,0,20000]){
    const view=five(band(40,noon+5*HOUR+wobble));
    assert.equal(view.start,noon);assert.equal(view.countedFrom,noon);assert.equal(view.reset,noon+5*HOUR);
  }
  assert.equal(five(band(40,noon+5*HOUR-MIN)).countedFrom,noon-HOUR,"a minute earlier really began in the hour before");
  const week=T.limitWindow(row("Codex",null,band(40,noon+3*DAY+12*MIN)),"weekly");
  assert.equal(week.start,noon-4*DAY+12*MIN);assert.equal(week.countedFrom,noon-4*DAY);
}

// Pace bands. Half of the 5 hours is gone.
{
  const half=used=>five(band(used,now+2.5*HOUR));
  for(const [used,verdict,label] of [[49.5,"lasts","On pace"],[50,"lasts","On pace"],[54.5,"close","Close to pace"],[55.5,"fast","Too fast"]]){
    const provider=row("Codex",band(used,now+2.5*HOUR),okWeek()),view=T.limitWindow(provider,"fiveHour");
    assert.equal(view.verdict,verdict,String(view.ratio));assert.ok(Math.abs(view.ratio-used/50)<1e-9);
    assert.match(T.paceHTML(T.resetView(provider,"fiveHour"),"fiveHour"),new RegExp('aria-label="'+label+':'));
    assert.equal(Boolean(T.runOutText(view)),verdict==="fast");
  }
  assert.equal(half(50).runsOutAt,null);assert.ok(half(54.5).runsOutAt);
}

// Arrow and text use the reading's own time, so waiting ten minutes changes neither.
{
  const provider=row("Codex",band(56,now+2.5*HOUR),okWeek()),fresh=T.limitWindow(provider,"fiveHour"),arrow=T.paceHTML(T.resetView(provider,"fiveHour"),"fiveHour"),mark=T.windowGone(T.resetView(provider,"fiveHour"),"fiveHour");
  now+=10*MIN;
  const later=T.limitWindow(provider,"fiveHour");
  assert.equal(later.ratio,fresh.ratio);assert.equal(later.runsOutAt,fresh.runsOutAt);assert.equal(later.verdict,"fast");
  assert.equal(T.paceHTML(T.resetView(provider,"fiveHour"),"fiveHour"),arrow);
  assert.ok(T.windowGone(T.resetView(provider,"fiveHour"),"fiveHour")>mark,"the meter's mark stays on now");
  now=START;
}

// Each window has its own sample time.
{
  const provider={...row("Codex",band(60,now+2.5*HOUR),band(60,now+3.5*DAY)),_quotaWindowObservedAt:{fiveHour:iso(now-8*MIN),weekly:iso(now-42*MIN)}};
  const a=T.limitWindow(provider,"fiveHour"),b=T.limitWindow(provider,"weekly");
  assert.equal(a.sampledAt,now-8*MIN);assert.equal(a.state,"live");
  assert.equal(b.sampledAt,now-42*MIN);assert.equal(b.state,"old");assert.equal(b.verdict,null);
}

// Run-out time: rounded down in local time, soon is measured from now, nothing too early.
{
  const began=Date.parse("2026-12-17T12:12:00-05:00"),view=five(band(62,began+5*HOUR));
  assert.equal(view.runsOutAt,Date.parse("2026-12-17T16:30:00-05:00"),"16:30:03 rounds down to 16:30");
  assert.deepEqual(plain(T.runOutText(view)),{short:"out 4:30",sentence:"At this pace you run out at 4:30 PM."});
  assert.equal(five(band(9,now+4.9*HOUR)).verdict,null,"under 10% used");
  assert.equal(five(band(40,now+4.5*HOUR+MIN)).verdict,null,"under 30 minutes gone");
  assert.equal(five(band(40,now+4.5*HOUR)).verdict,"fast");
  const week=(used,gone)=>T.limitWindow(row("Codex",null,band(used,now+7*DAY-gone)),"weekly").verdict;
  assert.equal(week(40,DAY-MIN),null);assert.equal(week(40,DAY),"fast");
  const edge=used=>five(band(used,now+2.5*HOUR));
  assert.equal(edge(93).soon,false,"11.3 minutes left");assert.equal(edge(94).soon,true,"9.6 minutes left");
  assert.equal(T.runOutText(edge(94)).short,"out soon");
  const provider=row("Codex",band(91,now+2.5*HOUR),okWeek());
  assert.equal(T.limitWindow(provider,"fiveHour").soon,false);
  now+=9*MIN;assert.equal(T.limitWindow(provider,"fiveHour").soon,true,"from now, not from the sample");now=START;
  const near=edge(99.6);assert.equal(near.state,"live");
  assert.equal(T.resetView(row("Codex",band(99.6,now+HOUR),okWeek()),"fiveHour").usedLabel,"99%");
}

// Weekly words: a clock today, a weekday later. A 5-hour run-out past midnight keeps its clock. Both clock settings.
{
  const weekly=used=>T.limitWindow(row("Codex",null,band(used,now+3.5*DAY)),"weekly");
  assert.equal(T.runOutText(weekly(58)).short,"out Sun");
  assert.match(T.runOutText(weekly(58)).sentence,/^At this pace you run out Sunday at \d+ [AP]M\.$/);
  assert.equal(T.runOutText(weekly(95)).short,"out 7 PM","a whole hour says AM or PM");
  now=Date.parse("2026-12-17T23:00:00-05:00");
  assert.equal(T.runOutText(five(band(60,now+2.5*HOUR))).short,"out 12:40");
  now=START;
  const other=boot({clock:"24"}).T,began=Date.parse("2026-12-17T12:12:00-05:00");
  assert.deepEqual(plain(other.runOutText(other.limitWindow(row("Codex",band(62,began+5*HOUR),null),"fiveHour"))),{short:"out 16:30",sentence:"At this pace you run out at 16:30."});
  assert.equal(other.runOutText(other.limitWindow(row("Codex",null,band(95,now+3.5*DAY)),"weekly")).short,"out 19:00");
}

// Rounding is local: a half-hour zone still gives whole local hours.
{
  process.env.TZ="Asia/Kolkata";
  const view=T.limitWindow(row("Codex",null,band(70,now+3.5*DAY)),"weekly");
  assert.equal(new Date(view.runsOutAt).getMinutes(),0);
  process.env.TZ="America/New_York";
}

// Another account's lower use is not a fall, and going back to the first account starts fresh too.
{
  const {T}=boot(),reset=now+2.5*HOUR,read=(used,account)=>{const provider=row("Claude",band(used,reset),okWeek(),{identityGeneration:account});T.noteQuotaFalls([provider]);const view=T.limitWindow(provider,"fiveHour");now+=1000;return view;};
  read(80,"a");assert.equal(read(60,"b").held,false,"account b has not fallen");
  assert.equal(read(50,"b").held,true,"its own fall still counts");
  assert.equal(read(80,"a").held,false);
}
// A fall while the reset stays put: 1 point is noise, 2 hides the run-out until the reset moves.
{
  const {T}=boot(),reset=now+2.5*HOUR,read=(used,at=reset)=>{const provider=row("Codex",band(used,at),okWeek());T.noteQuotaFalls([provider]);const view=T.limitWindow(provider,"fiveHour");now+=1000;return view;};
  assert.equal(read(70).verdict,"fast");
  assert.equal(read(69).verdict,"fast","one point");
  assert.equal(read(68).verdict,"fast","measured against the last reading");
  const fell=read(66,reset+MIN);assert.equal(fell.held,true);assert.equal(fell.verdict,null);assert.equal(fell.state,"live");assert.ok(fell.countedFrom);
  assert.equal(read(75).held,true,"it stays off when use grows again");
  assert.equal(read(75,reset+3*MIN).verdict,"fast","a new reset clears it");
  assert.equal(read(20,reset+2*HOUR).held,false,"a new window starts low");
  // A late, older sample with another reset doesn't start over.
  read(60,reset+2*HOUR);assert.equal(read(50,reset+2*HOUR).held,true);
  const at=now;now-=MIN;read(40,reset);now=at;
  assert.equal(read(55,reset+2*HOUR).held,true,"an older sample is ignored");
  now=START;
}

// The weekly limit used up: a flag on This 5h that never changes its state.
{
  const back=now+3*DAY,full=band(100,back);
  for(const [item,want,counts] of [[band(41,now+2*HOUR),"live",true],[band(41,now-MIN),"ended",false],[band(0,null),"notStarted",false],[ABSENT,"none",false],[null,"unknown",false]]){
    const view=five(item,{},"Codex",full);
    assert.equal(view.state,want);assert.equal(view.weekBackAt,back);assert.equal(view.countedFrom!=null,counts);assert.equal(view.verdict,null);
  }
  assert.equal(five(band(80,now+2.5*HOUR),{},"Codex",full).verdict,null,"never a run-out time while blocked");
  assert.equal(five(band(41,now+2*HOUR),{age:3*HOUR},"Codex",full).weekBackAt,back,"whatever the reading's age");
  assert.equal(five(band(41,now+2*HOUR),{},"Codex",band(100,now)).weekBackAt,null,"off once the weekly reset has passed");
  const week=T.limitWindow(row("Codex",null,full),"weekly");assert.equal(week.state,"usedUp");assert.equal(week.weekBackAt,null);assert.equal(week.reset,back);
}

// A 0% sample with no reset clears the old window's reset.
{
  for(const [name,extra] of [["Claude",{identity_generation:"i1"}],["Codex",{}]]){
    const {T}=boot(),snapshot=show(T,row("Codex",band(41,now+HOUR),okWeek(),{age:5*MIN}),row("Claude",{...band(41,now+HOUR),reset:"1h"},okWeek(),{age:5*MIN})),provider=snapshot.providers.find(item=>item.name===name);
    const sample=percent=>({providers:{[name]:{lastStatus:{...extra,five_hour_percent:percent,reset_at:null,checkedAt:iso(now)}}}});
    T.applyWatcherLimits(sample(42));
    assert.equal(T.limitWindow(provider,"fiveHour").state,"live","a sample above 0% without a reset keeps the known one");
    now+=MIN;T.applyWatcherLimits(sample(0));
    assert.equal(provider.fiveHour.percent,0);assert.equal(provider.fiveHour.resetAt,undefined);assert.equal(provider.fiveHour.reset,undefined);
    assert.equal(T.limitWindow(provider,"fiveHour").state,"notStarted");
    now=START;
  }
}

// Three hours without a refresh: limits go by the real clock, so Insights says "ended" when the widget shows the reset.
{
  const {T,sent}=boot(),state=()=>sent.at(-1)[1].fiveHour[0].state;
  show(T,row("Codex",band(62,now+2.5*HOUR),okWeek()));T.tick();assert.equal(state(),"live");
  now+=3*HOUR;T.tick();assert.equal(state(),"ended");
  // A newer reading that arrives before the next good refresh isn't from the future.
  T.state.snapshot.providers=[row("Codex",band(5,now+4.5*HOUR),okWeek())];T.tick();assert.equal(state(),"live");
  now=START;
}

// What Insights gets.
{
  const {T,sent}=boot();
  const codex=row("Codex",band(62,now+2.5*HOUR),band(58,now+3.5*DAY));
  show(T,codex,row("Claude",ABSENT,ABSENT));T.tick();
  const [snapshot,limits]=sent.at(-1);
  assert.equal(snapshot,T.state.snapshot);
  assert.deepEqual(plain(limits.fiveHour.map(item=>[item.name,item.state,item.otherLimit,item.dropped])),[["Codex","live","read",false],["Claude","none","none",true]],"both limits confirmed absent");
  assert.deepEqual(plain(limits.weekly.map(item=>item.key)),["weekly","weekly"]);
  show(T,codex,{name:"Claude",connected:false,notInstalled:true,chats:[]});T.tick();
  assert.deepEqual(plain(sent.at(-1)[1].fiveHour.map(item=>[item.state,item.otherLimit,item.dropped])),[["live","read",false],["unknown","unread",true]],"never read is not the same as no limit");
  show(T,codex);
  assert.deepEqual(plain(T.limitWindows(T.state.snapshot).weekly.map(item=>[item.name,item.state])),[["Codex","live"],["Claude","unknown"]],"a provider without a row still has an entry");
  T.setProviderDisplay("Claude","hide");
  assert.deepEqual(plain(T.limitWindows(T.state.snapshot).weekly.map(item=>item.name)),["Codex"],"a hidden provider has none");
}

// The widget itself.
{
  show(T,row("Codex",band(62,Date.parse("2026-12-17T17:12:00-05:00")),okWeek()),row("Claude",band(41,now+38*MIN),okWeek()));
  const left=node("#r0-fiveHour-left").innerHTML;
  assert.match(left,/<\/svg><span class="rr-out" aria-hidden="true">out 4:30<\/span><\/span>/);
  assert.match(left,/<span class="sr-only">Codex 5-hour: 62% used, resets in 2h 20m\. At this pace you run out at 4:30 PM\.<\/span>/);
  assert.doesNotMatch(node("#r1-fiveHour-left").innerHTML,/rr-out|run out/);
  show(T,row("Codex",band(62,Date.parse("2026-12-17T17:12:00-05:00")),okWeek(),{age:42*MIN}),row("Claude",band(41,now+38*MIN),okWeek()));
  assert.doesNotMatch(node("#r0-fiveHour-left").innerHTML,/rr-out|run out/,"an old reading gives no run-out time");
}
{
  const css=readCss(new URL("../token_tracker/static/runway_refined.css",import.meta.url));
  assert.match(css,/@container page \(max-width:679px\)\{[^{}]*:has\(\.rr-banked:not\(\[hidden\]\)\) \.rr-out\{display:none\}/,"no room beside a banked reset");
  assert.match(css,/@container page \(max-width:639px\)\{[^{}]*\.rr-out\{display:none\}/,"no room at 150% text");
}
console.log("limit window checks passed");
