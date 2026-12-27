(() => {
  const $=selector=>document.querySelector(selector);
  // The two ranges that follow each provider's own limit window. Usage has no such range: they are cut from a longer one.
  const WINDOW_KEY={"5h":"fiveHour",week:"weekly"},FETCHED={"5h":"24h",week:"30d"},fetchedRange=range=>FETCHED[range]||range;
  const RANGE_DAYS={"5h":1,week:7,"24h":1,"7d":7,"30d":30,all:31};
  const RANGE_NAME={"5h":"the current 5 hours",week:"the current week","24h":"24 hours","7d":"7 days","30d":"30 days",all:"31 days"};
  const state={open:false,opener:null,tab:"insights",source:"Codex",range:"30d",metric:"cost",breakdown:null,history:null,ledgerVersion:0,ledgerKey:"",lastView:null,drawnKey:"",introDue:false,holdUntil:0,holdTimer:null,snapshot:null,statsSnapshot:null,insights:null,version:0,loadToken:0,policy:null,monitors:[],lock:null,keepOpen:null,inspection:null,inspectionMessage:"",placementError:"",manageError:"",resetAction:null,resetActionThreads:[],resetActionError:false,settingsLoaded:false,settingsBusy:false,frame:null,renderKey:"",settingsRenderKey:"",settingsStatus:"",settingsError:false,planError:"",planDraft:{},debugOpener:null,resultRange:null,resultValue:null,loading:false,loadError:false,refreshTimer:null,fadeTimer:null,fadeVersion:0,pendingViewChange:null,focusPlanPrice:false};
  const esc=value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
  const waitForBridge=(promise,timeoutMs=10000,message="Native action timed out.")=>{if(typeof setTimeout!=="function")return Promise.resolve(promise);let timer,registering=true;const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{if(registering)return;reject(new Error(message));},timeoutMs);});registering=false;return Promise.race([Promise.resolve(promise),timeout]).finally(()=>{if(typeof clearTimeout==="function")clearTimeout(timer);});};
  const finite=value=>typeof value==="number"&&Number.isFinite(value)?value:null;
  const isRange=value=>Object.prototype.hasOwnProperty.call(RANGE_DAYS,value);
  const readPref=(key,fallback)=>{try{return localStorage.getItem(key)??fallback;}catch{return fallback;}};
  const writePref=(key,value)=>{try{localStorage.setItem(key,value);return true;}catch{return false;}};
  const clearPref=key=>{try{localStorage.removeItem(key);return true;}catch{return false;}};
  const storedRange=()=>{let value=readPref("branchglanceInsightsRange","30d");if(value==="all"){value="30d";writePref("branchglanceInsightsRange",value);}return isRange(value)?value:"30d";};
  const reducedMotion=()=>window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches===true;
  const nfmt=new Intl.NumberFormat("en",{notation:"compact",minimumSignificantDigits:3,maximumSignificantDigits:3});
  const number=value=>finite(value)==null?"":Math.abs(value)>=1000?nfmt.format(value):new Intl.NumberFormat("en",{maximumFractionDigits:3}).format(value);
  const localDate=date=>`${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;
  const dayLabel=value=>{const text=String(value||""),stamp=text.includes("T"),date=new Date(stamp?text:`${text}T12:00:00`);if(Number.isNaN(date.getTime()))return text;const clock=stamp?(clockPref()==="24"?{hour:"2-digit",minute:"2-digit",hourCycle:"h23"}:{hour:"numeric",hourCycle:"h12"}):{};return new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",...clock}).format(date);};
  const modelName=raw=>String(window.TokenTrackerFormatModel?.({model:raw})||raw||"");
  // Clock format for chart labels: "24" gives 14:00, "12" gives 2 PM, or 2:30 PM where hours start on the half. Read live; the Insights key includes it, so a change re-labels the panel.
  const clockPref=()=>readPref("branchglanceClockFormat","12")==="24"?"24":"12";
  const clockLabel=date=>InsightsCore.clockText(date,clockPref()==="24");
/* insights-core:start */
const InsightsCore=(()=>{
const NS={'24h':24,'7d':7,'30d':30};
const KIND_TAGGED=new Map([['build','Build'],['review','Review'],['check','Check'],['research','Research'],['chore','Chore'],['design','Design'],['explore','Explore'],['lead','Lead']]);
// untagged ranges: kinds are inferred, so the labels say what the work looks like
const KIND_UNTAGGED=new Map([['lead','Your chats'],['research','Research'],['check','Check'],['review','Review'],['build','General']]);
// labels taken from evidence, tagged range or not: "~own" is the user's own chats, "~none" has no label
const KIND_PLAIN=new Map([['~own','Your chats'],['~none','No label']]);
const kindLabel=(id,tagged)=>KIND_PLAIN.get(id)||(tagged?KIND_TAGGED:KIND_UNTAGGED).get(id)||'Other';
const OTHER={key:'other',name:'Other chats',provider:null,group:'other'};
const HEAT=[.3,.55,.75,.9,.97];
const pad2=n=>(n<10?'0':'')+n;
// local calendar date, so bucket keys follow the browser's zone
const ymdOf=d=>d.getFullYear()+'-'+pad2(d.getMonth()+1)+'-'+pad2(d.getDate());
const MON=d=>d.toLocaleDateString('en-US',{month:'short',day:'numeric'});
// "YYYY-MM-DD" is a local midnight; anything else is an instant string
const parseStamp=s=>{if(/^\d{4}-\d{2}-\d{2}$/.test(s)){const[y,m,d]=s.split('-').map(Number);return new Date(y,m-1,d).getTime()}return Date.parse(s)};
const colIndex=cols=>Object.fromEntries((cols||[]).map((c,i)=>[c,i]));
const isNum=x=>typeof x==='number'&&Number.isFinite(x);
const split=sel=>{const c=sel.indexOf(':');return c<0?[sel,'']:[sel.slice(0,c),sel.slice(c+1)]};
// key = modelName(id); a name shared by two providers gets " (Provider)"
function modelKeys(pairs,modelName){
  const bases=pairs.map(([,id])=>modelName(id)),owners=new Map();
  bases.forEach((b,i)=>{if(!owners.has(b))owners.set(b,new Set());owners.get(b).add(pairs[i][0])});
  return bases.map((b,i)=>({key:owners.get(b).size>1?`${b} (${pairs[i][0]})`:b,provider:pairs[i][0]}));
}
// hidden chats fold into "other" and keep no name
function chatEntry(c,hidden){
  if(!c||c.group==='other'||(c.group!=='agents'&&c.id==null))return OTHER;
  if(c.group==='agents'){const key='agents:'+c.provider;return hidden.has(key)?OTHER:{key,name:'Older agents',provider:c.provider,group:'agents'}}
  const key=c.provider+':'+c.id;
  if(hidden.has(key))return OTHER;
  const t=c.title;
  return{key,name:t==null||t===''?null:String(t),provider:c.provider,group:null};
}
// ---- payload -> M (page with history on)
function decode(payload,{hiddenChats=new Set(),modelName=String}={}){
  const rg=payload.range,name=rg.name,n=NS[name];
  if(!n)throw new Error('insights-core: unknown range '+name);
  const hourly=name==='24h',start=+rg.start,ls=+rg.localStart,end=+rg.end,lsMs=ls*1000;
  let buckets,bucket;
  if(hourly){
    // 24 hour buckets ending with the hour that holds end-1; h is whole hours from start
    const first=Math.floor((end-1-start)/3600)-(n-1);
    buckets=Array.from({length:n},(_,i)=>({date:new Date(Math.max(start+(first+i)*3600,ls)*1000)}));
    bucket=h=>Math.min(n-1,Math.max(0,h-first));
  }else{
    // one bucket per local date from localStart's date to end-1's date, last n kept
    const endKey=ymdOf(new Date((end-1)*1000)),s0=new Date(lsMs),days=[];
    for(let k=0;k<400;k++){const d=new Date(s0.getFullYear(),s0.getMonth(),s0.getDate()+k);if(ymdOf(d)>endKey)break;days.push(d)}
    const kept=days.slice(-n),at=new Map(kept.map((d,i)=>[ymdOf(d),i])),firstKey=kept[0]?ymdOf(kept[0]):'';
    buckets=kept.map(d=>({date:d}));
    bucket=(_,dt)=>{const k=ymdOf(dt);return at.has(k)?at.get(k):k<firstKey?0:Math.max(0,kept.length-1)};
  }
  const cols=colIndex(payload.columns),jc=colIndex(payload.jobColumns),kinds=payload.kinds||[],tagged=!!payload.tagged;
  const mods=modelKeys((payload.models||[]),modelName);
  const models=new Map(mods.map(m=>[m.key,{key:m.key,provider:m.provider,name:m.key}]));
  const chatList=(payload.chats||[]).map(c=>chatEntry(c,hiddenChats));
  const chatOf=idx=>chatList[idx]||OTHER;
  const seen=new Map();
  const touch=(info,ms)=>{const e=seen.get(info.key);if(!e)seen.set(info.key,{info,first:ms});else if(ms<e.first)e.first=ms};
  // Who did the work: the user's chats, an agent type by its own name, or agents without one.
  const types=Array.isArray(payload.agentTypes)?payload.agentTypes.map(([p,n,main])=>main?'Your chats':n||(p==='Codex'?'Codex agents':'Unnamed agents')):null;
  const typeOf=i=>types?.[i]??null;
  const facts=[],jobs=[];
  for(const row of payload.rows||[]){
    const h=+row[cols.h],ms=Math.max(start+h*3600,ls)*1000,dt=new Date(ms),chat=chatOf(row[cols.chat]),mod=mods[row[cols.model]];
    if(!mod)throw new Error('insights-core: bad model index');
    touch(chat,ms);
    const tok=[row[cols.tokOut],row[cols.tokNew],row[cols.tokRead]].map(x=>Number(x)||0);
    const raw=[row[cols.costOut],row[cols.costNew],row[cols.costRead]];
    const cost=raw.every(isNum)?raw.map(x=>x/1e6):null;
    facts.push({i:bucket(h,dt),at:start+h*3600,h:dt.getHours(),q:Math.floor(dt.getHours()/6),p:mod.provider,m:mod.key,
      k:kindLabel(kinds[row[cols.kind]],tagged),c:chat.key,tok,cost,t:tok[0]+tok[1]+tok[2],
      usd:cost?cost[0]+cost[1]+cost[2]:null,y:typeOf(row[cols.type]),extra:isNum(row[cols.extra])?row[cols.extra]/1e6:0,flags:Number(row[cols.flags])||0,req:Number(row[cols.requests])||0,
      think:Number(row[cols.thinkTok])||0,thinkOf:Number(row[cols.thinkOf])||0});
  }
  for(const row of payload.jobs||[]){
    const h=+row[jc.h],ms=Math.max(start+h*3600,ls)*1000,dt=new Date(ms),chat=chatOf(row[jc.chat]),mi=row[jc.model];
    const mod=mi==null?null:mods[mi];
    if(mi!=null&&!mod)throw new Error('insights-core: bad model index');
    touch(chat,ms);
    const f=[row[jc.high],row[jc.medium],row[jc.low]];
    jobs.push({at:start+h*3600,i:bucket(h,dt),h:dt.getHours(),q:Math.floor(dt.getHours()/6),p:row[jc.provider],m:mod?mod.key:null,
      k:kindLabel(kinds[row[jc.kind]],tagged),c:chat.key,r:row[jc.result]||null,v:f.every(x=>x==null)?null:f.map(x=>x||0),
      usd:isNum(row[jc.cost])?row[jc.cost]/1e6:null,t:isNum(row[jc.tokens])?row[jc.tokens]:null,flags:Number(row[jc.flags])||0,end:row[jc.end]||null});
  }
  // Old text sent again after a break of over an hour: rows of their own, mapped like the others so a selection filters them alike.
  const bc=colIndex(payload.breaks?.columns),breaks=payload.breaks?{tracked:Number(payload.breaks.tracked)||0,requests:Number(payload.breaks.requests)||0,rows:(payload.breaks.rows||[]).map(row=>{
    const h=+row[bc.h],dt=new Date(Math.max(start+h*3600,ls)*1000),mod=mods[row[bc.model]];
    if(!mod)throw new Error('insights-core: bad model index');
    return{i:bucket(h,dt),at:start+h*3600,h:dt.getHours(),q:Math.floor(dt.getHours()/6),p:mod.provider,m:mod.key,k:kindLabel(kinds[row[bc.kind]],tagged),
      c:chatOf(row[bc.chat]).key,t:Number(row[bc.tokens])||0,usd:isNum(row[bc.cost])?row[bc.cost]/1e6:null,n:Number(row[bc.count])||0};})}:null;
  // One entry per thread and hour it worked in, mapped like a row, so a selection filters both alike. Null when not sent.
  const agents=Array.isArray(payload.agents)?payload.agents.flatMap(([a,ci,mi,ki,hours,ti])=>{
    const mod=mods[mi];
    if(!mod)throw new Error('insights-core: bad model index');
    const c=chatOf(ci).key,k=kindLabel(kinds[ki],tagged);
    return hours.map(h=>{const dt=new Date(Math.max(start+h*3600,ls)*1000);
      return{a,i:bucket(h,dt),at:start+h*3600,h:dt.getHours(),q:Math.floor(dt.getHours()/6),p:mod.provider,m:mod.key,k,y:typeOf(ti),c};});
  }):null;
  // One entry per agent run, whole, in the hour it began.
  const rc=colIndex(payload.runs?.columns),runs=types&&payload.runs?(payload.runs.rows||[]).map(row=>{
    const h=+row[rc.h],ms=Math.max(start+h*3600,ls)*1000,dt=new Date(ms),chat=chatOf(row[rc.chat]),mod=row[rc.model]==null?null:mods[row[rc.model]];
    touch(chat,ms);
    return{at:start+h*3600,i:bucket(h,dt),h:dt.getHours(),q:Math.floor(dt.getHours()/6),p:row[rc.provider],m:mod?mod.key:null,k:kindLabel(kinds[row[rc.kind]],tagged),
      y:typeOf(row[rc.type]),c:chat.key,usd:isNum(row[rc.cost])?row[rc.cost]/1e6:null,t:Number(row[rc.tokens])||0,flags:Number(row[rc.flags])||0,r:row[rc.result]||null,end:row[rc.end]||null};}):[];
  const pv=payload.previous,previous=pv?{complete:pv.complete===true,activeDays:Number(pv.activeDays)||0,by:(pv.byProvider||[]).map(([p,t,c,flags])=>({p,t:Number(t)||0,usd:isNum(c)?c/1e6:null,flags:Number(flags)||0}))}:null;
  const chats=new Map([...seen.values()].map(({info,first})=>{const dt=new Date(first);
    return[info.key,{key:info.key,name:info.name??'Unnamed, '+MON(dt),provider:info.provider,group:info.group,first:dt}]}));
  const obs=payload.coverage?payload.coverage.observedFrom:null;
  const obsMs=obs==null?NaN:typeof obs==='number'?obs*1000:parseStamp(obs);
  const since=obsMs>lsMs?new Date(obsMs):null;
  return{range:name,hourly,n,end,buckets,since,facts,jobs,ends:jc.end!=null,breaks,agents,types:types?[...new Set(types)]:null,runs,previous,chats,models,tagged,coverage:payload.coverage||null,service:payload.service||null,hasKind:true};
}

// ---- This 5h and This week: every provider from its own limit window
// The limits that count: provider -> {from, start}, the whole ledger hour it is counted from (seconds) and the true start (ms).
const counted=limits=>new Map((limits||[]).filter(e=>e.countedFrom!=null).map(e=>[e.name,{from:e.countedFrom/1000,start:e.start}]));
const emptyWindow=range=>({range,window:true,hourly:false,n:0,end:null,buckets:[],since:null,facts:[],jobs:[],ends:false,breaks:null,agents:null,types:null,runs:[],previous:null,chats:new Map(),models:new Map(),tagged:false,coverage:null,service:null,hasKind:true,users:new Set()});
// M cut to those windows. Rows keep their hour, so only the column they stand in is worked out again.
function cut(M,range,limits){
  const from=counted(limits),users=new Set(M.facts.filter(f=>f.t>0).map(f=>f.p));
  if(!from.size)return{...emptyWindow(range),coverage:M.coverage,service:M.service,users};
  const hourly=range==='5h',first=Math.min(...[...from.values()].map(w=>w.from)),buckets=[];
  if(hourly)for(let t=first;!buckets.length||t<M.end;t+=3600)buckets.push({date:new Date(t*1000)});
  else{
    const d0=new Date(first*1000),last=ymdOf(new Date(Math.max(first,M.end-1)*1000));
    for(let k=0;k<40;k++){const d=new Date(d0.getFullYear(),d0.getMonth(),d0.getDate()+k);buckets.push({date:d});if(ymdOf(d)>=last)break}
  }
  const n=buckets.length,at=new Map(buckets.map((b,i)=>[ymdOf(b.date),i]));
  const column=x=>Math.min(n-1,hourly?Math.round((x.at-first)/3600):at.get(ymdOf(new Date(x.at*1000)))??n-1);
  const keep=rows=>rows&&rows.filter(x=>from.has(x.p)&&x.at>=from.get(x.p).from).map(x=>({...x,i:column(x)}));
  const facts=keep(M.facts),runs=keep(M.runs),has=new Set([...facts,...runs].map(x=>x.y));
  return{...M,range,window:true,hourly,n,buckets,users,facts,runs,jobs:keep(M.jobs),agents:keep(M.agents),types:M.types&&M.types.filter(y=>has.has(y)),
    breaks:M.breaks&&{...M.breaks,rows:keep(M.breaks.rows)},previous:null,since:M.since&&[...from.values()].some(w=>+M.since>w.start)?M.since:null};
}
// Limit days inside each provider's week. A day only says that a limit was hit, not when, so the day the window
// began counts only when it began at midnight. Hours have no such marks.
function windowDays(limitDays,range,limits){
  const from=counted(limits);
  if(range!=='week'||!Array.isArray(limitDays))return[];
  return limitDays.filter(e=>{
    if(!e||!from.has(e.provider))return false;
    const d=new Date(from.get(e.provider).start),day=ymdOf(d);
    return e.date>day||(e.date===day&&d.getHours()===0&&d.getMinutes()===0);
  });
}
// ---- times: "2 PM", "2:30 PM", or "14:00" and "14:30" on a 24-hour clock
const clockText=(d,h24)=>{const h=d.getHours(),m=d.getMinutes();return h24?pad2(h)+':'+pad2(m):`${h%12||12}${m?':'+pad2(m):''} ${h<12?'AM':'PM'}`};
// Hour names under up to 8 columns: AM or PM on the first and where it changes, every second column when they would touch.
function hourTicks(dates,slot,h24){
  for(let step=1;;step++){
    const out=[];
    for(let i=0;i<dates.length;i+=step){
      const text=clockText(dates[i],h24),was=i?dates[i-step]:null;
      out.push([i,was&&!h24&&(was.getHours()<12)===(dates[i].getHours()<12)?text.slice(0,-3):text]);
    }
    const wide=s=>s.length*6.6;
    if(step>=dates.length||out.every(([,b],k)=>!k||(wide(out[k-1][1])+wide(b))/2+4<=slot*step))return out;
  }
}
// One provider's line under the total: {text, tone, from}. Words only; app.js decided the state.
const plusDays=(d,n)=>ymdOf(new Date(d.getFullYear(),d.getMonth(),d.getDate()+n));
function dayClock(ms,now,h24){
  const d=new Date(ms),today=new Date(now),day=ymdOf(d),time=clockText(d,h24);
  if(day===ymdOf(today))return time;
  return day>plusDays(today,-6)&&day<plusDays(today,6)?d.toLocaleDateString('en-US',{weekday:'short'})+' '+time:MON(d)+', '+time;
}
const fromText=(e,now,h24)=>e.countedFrom==null?'':e.key==='weekly'?MON(new Date(e.countedFrom))+', '+clockText(new Date(e.countedFrom),h24):dayClock(e.countedFrom,now,h24);
function limitLine(e,now,h24=false){
  const five=e.key==='fiveHour',when=ms=>dayClock(ms,now,h24),today=ms=>ymdOf(new Date(ms))===ymdOf(new Date(now)),at=ms=>(today(ms)?'at ':'')+when(ms);
  const used=(e.used>=100?100:Math.min(99,Math.round(e.used||0)))+'% used',resets=e.reset==null?'':', resets '+when(e.reset);
  const min=Math.max(1,Math.floor((now-e.sampledAt)/60000)),ago=min<60?min+'m':min<2880?Math.floor(min/60)+'h':Math.floor(min/1440)+'d';
  let text,tone='';
  if(e.weekBackAt!=null){text='Weekly limit used up, back '+at(e.weekBackAt);tone='red'}
  else if(e.state==='none')text=`No ${five?'5-hour':'weekly'} limit on this plan, so not counted`;
  else if(e.state==='unknown')text=(e.otherLimit!=='read'?'No limit reading':five?'No 5-hour reading, only weekly':'No weekly reading, only 5-hour')+', so not counted';
  else if(e.state==='notStarted')text='Not started, begins with your next message';
  else if(e.state==='ended')text=`${five?'Those 5 hours':'That week'} ended${e.reset==null?'':' '+at(e.reset)}, waiting for a new reading`;
  else if(e.state==='usedUp'){text=used+(e.reset==null?'':', back '+at(e.reset));tone='red'}
  else if(e.state==='old')text=`${used}${e.sampledAt==null?'':` ${ago} ago`}${resets}`;
  else if(e.verdict==='lasts')text=`${used}, lasts until it resets ${at(e.reset)}`;
  else if(e.verdict==='close'||e.verdict==='fast'){
    const fast=e.verdict==='fast';if(fast)tone='red';
    text=used+(e.soon||e.runsOutAt==null?', about to run out':fast?', at this pace you run out '+at(e.runsOutAt):', may run out early, about '+when(e.runsOutAt));
  }else text=used+resets;
  return{text:text+(e.unverified?', account unverified':''),tone,from:fromText(e,now,h24)};
}

// ---- payload-free usage (history off): /api/insights only, day or hour per point
function decodeUsage(insights,range,{modelName=String,hidden=new Set(),now=new Date()}={}){
  if(!NS[range])throw new Error('insights-core: unknown range '+range);
  // The daily fallback has one figure per day, so 24 hours can only be today, and older days are left out.
  const daily=insights.fallback===true,n=daily&&range==='24h'?1:NS[range];
  const hourly=range==='24h'&&!daily,provs=(insights.providers||[]).filter(p=>!hidden.has(p.name));
  const from=daily?new Date(now.getFullYear(),now.getMonth(),now.getDate()-n+1).getTime():-Infinity;
  const stamps=new Set();
  for(const p of provs)for(const s of p.series||[]){const k=parseStamp(s.date);if(k>=from)stamps.add(k)}
  const sorted=[...stamps].sort((a,b)=>a-b).slice(-n),buckets=sorted.map(k=>({date:new Date(k)}));
  const facts=[];
  for(const p of provs){
    const pts=new Map((p.series||[]).map(s=>[parseStamp(s.date),s]));
    sorted.forEach((k,i)=>{
      const s=pts.get(k);
      const cost=s&&isNum(s.apiEquivalentCost)?s.apiEquivalentCost:null;
      facts.push({i,at:null,h:null,q:null,p:p.name,m:null,k:null,c:null,tok:null,cost:null,t:s&&isNum(s.tokens)?s.tokens:0,
        usd:cost,extra:0,flags:s&&s.costPartial?2:0,req:null});
    });
  }
  const items=[];
  if(!insights.fallback||range==='30d')for(const p of provs)for(const m of p.models||[])items.push({p:p.name,m});
  const mk=modelKeys(items.map(x=>[x.p,x.m.name]),modelName),models=new Map();
  // Two ids can share one name (a model and its long-context rate): one row, and only a floor if either has no price.
  const byName=new Map();
  items.forEach((x,i)=>{
    const t=isNum(x.m.tokens)?x.m.tokens:0,usd=isNum(x.m.apiEquivalentCost)?x.m.apiEquivalentCost:null,partial=!!(x.m.unpriced||x.m.lowerBound);
    const e=byName.get(mk[i].key);
    if(!e){byName.set(mk[i].key,{name:mk[i].key,provider:x.p,t,usd,partial});return}
    e.partial=e.partial||partial||(e.usd==null)!==(usd==null);
    e.usd=e.usd==null?usd:usd==null?e.usd:e.usd+usd;e.t+=t;
  });
  const modelTotals=[...byName.values()];
  for(const x of mk)models.set(x.key,{key:x.key,provider:x.provider,name:x.key});
  modelTotals.sort((a,b)=>b.t-a.t);
  return{range,hourly,n,buckets,since:null,facts,jobs:[],breaks:null,agents:null,types:null,runs:[],previous:null,chats:new Map(),models,tagged:false,coverage:null,service:null,hasKind:false,modelTotals};
}

// Map(bucket index -> providers) for recorded limit hits, by local date
function limitBuckets(limitDays,M){
  const out=new Map();
  if(M.hourly||!Array.isArray(limitDays))return out;
  const at=new Map(M.buckets.map((b,i)=>[ymdOf(b.date),i]));
  for(const e of limitDays){
    if(!e||e.hit!==true||!at.has(e.date))continue;
    const i=at.get(e.date);
    if(!out.has(i))out.set(i,[]);
    out.get(i).push(e.provider);
  }
  return out;
}

const limitName=e=>e.fiveHour>=100?'5-hour':e.weekly>=100?'weekly':'';
// How full a provider's plan weeks get: the median peak of the finished weeks. A week ends when the reading falls by
// 2 points or more, after 7 days without one, or before it would pass 8 days. Null under two weeks with 4+ readings.
function weekPeak(limitDays,provider){
  const weeks=[],dayOf=s=>Math.round(parseStamp(s)/864e5);let cur=null,last=null;
  const list=(limitDays||[]).filter(e=>e&&e.provider===provider&&isNum(e.weekly)).map(e=>({d:dayOf(e.date),v:e.weekly})).sort((a,b)=>a.d-b.d);
  for(const e of list){
    if(!cur||e.v<=last.v-2||e.d-last.d>=7||e.d-cur.from>=8){cur={from:e.d,max:0,n:0};weeks.push(cur)}
    cur.max=Math.max(cur.max,e.v);cur.n++;last=e;
  }
  const done=weeks.slice(0,-1).filter(w=>w.n>=4).map(w=>w.max).sort((a,b)=>a-b),h=done.length>>1;
  return done.length<2?null:Math.round(done.length%2?done[h]:(done[h-1]+done[h])/2);
}
// What the limit notes need besides the days: {read: buckets with a reading, hits: [provider, limit, bucket], today, peaks}
function limitInfo(limitDays,M){
  const list=Array.isArray(limitDays)?limitDays.filter(Boolean):[],at=new Map(M.hourly?[]:M.buckets.map((b,i)=>[ymdOf(b.date),i])),lastDay=M.buckets[M.buckets.length-1]?.date;
  const names=[...new Set(list.map(e=>e.provider))];
  return{read:new Set(list.filter(e=>at.has(e.date)&&(isNum(e.fiveHour)||isNum(e.weekly))).map(e=>at.get(e.date))),
    hits:list.filter(e=>e.hit===true&&at.has(e.date)).map(e=>[e.provider,limitName(e),at.get(e.date)]),
    today:lastDay?list.filter(e=>e.hit===true&&e.date===ymdOf(lastDay)).map(e=>[e.provider,limitName(e)]):[],
    peaks:M.range==='30d'?names.map(p=>[p,weekPeak(list,p)]).filter(x=>x[1]!=null).sort((a,b)=>b[1]-a[1]):[]};
}
// The change from the 30 days before: {by, was, tokens, cause}, by as a share. Cost is compared only where both sides
// are priced alike; else tokens are (tokens: true), and then there is no cause. Null when there is nothing to compare.
function change(M,useCost){
  const prev=M.previous;
  if(M.range!=='30d'||!prev?.complete||prev.activeDays<5)return null;
  const now=new Map(),was=new Map(prev.by.map(e=>[e.p,e]));
  for(const f of M.facts){const e=now.get(f.p)||{t:0,usd:0,flags:0};e.t+=f.t;e.usd+=f.usd||0;e.flags|=f.flags|(f.usd==null&&f.t>0?1:0);now.set(f.p,e)}
  const all=[...now.values(),...prev.by],add=(list,k)=>list.reduce((a,e)=>a+(e[k]||0),0);
  const t1=add([...now.values()],'t'),t0=add(prev.by,'t'),c1=add([...now.values()],'usd'),c0=add(prev.by,'usd');
  const unlike=all.some(e=>e.flags&5)||prev.by.some(e=>e.t>0&&e.usd==null)||[...now.values()].some(e=>e.flags&16)
    ||[...new Set([...now.keys(),...was.keys()])].some(p=>((now.get(p)?.flags||0)^(was.get(p)?.flags||0))&10);
  if(!useCost||unlike)return t0>0&&t1>0?{by:t1/t0-1,was:t0,tokens:true,cause:''}:null;
  if(!(c0>0)||!(c1>0))return null;
  const d=c1-c0,more=t0>0?(t1-t0)*c0/t0:0,mix=t0>0?c1-t1*c0/t0:0;
  const names=d>0?['more tokens','a costlier mix']:['fewer tokens','a cheaper mix'],same=d&&t0>0&&Math.min(more/d,mix/d)>-.01;
  return{by:d/c0,was:c0,tokens:false,cause:!same?'':more/d>=2/3?names[0]:mix/d>=2/3?names[1]:''};
}

// ---- selections
function weight(sel,useCost){
  if(!sel)return()=>1;
  const[t,v]=split(sel),yes=b=>b?1:0;
  switch(t){
    case 'b':return f=>yes(f.i===+v);
    case 's':return f=>yes(f.i+'_'+f.q===v);
    case 'q':return f=>yes(f.q===+v);
    case 'm':return f=>yes(f.m===v);
    case 'k':return f=>yes(f.k===v);
    case 'r':return f=>yes(f.m+'|'+f.k===v);
    case 'y':return f=>yes(f.y===v);
    case 'e':return f=>yes(f.m+'|'+f.y===v);
    case 'c':return f=>yes(f.c===v);
    case 'p':return f=>yes(f.p===v);
    case 'x':{const j=+v;return useCost?f=>(f.cost&&f.usd?f.cost[j]/f.usd:0):f=>(f.t?f.tok[j]/f.t:0)}
    case 't':return f=>yes(f.at<=+v);
    default:return()=>0;
  }
}
function selectionValid(M,sel,useCost=false){
  if(!sel)return M.facts.length>0;
  const[t]=split(sel);
  if(M.hourly&&(t==='s'||t==='q'))return false;
  const w=weight(sel,useCost);
  return M.facts.some(f=>w(f)>0);
}
function jobMatches(job,sel){
  if(!sel)return true;
  const[t]=split(sel);
  return t==='x'||weight(sel,false)(job)>0;
}
// Selections of one dimension add together; different dimensions narrow each other. Days and day parts are one dimension.
const dim=sel=>{const t=split(sel)[0];return t==='s'?'b':t};
// weightOf(sel) gives one selection's weight; the parts of an answer are disjoint, so theirs sum.
function combine(sels,weightOf){
  const dims=new Map();
  for(const s of sels){const d=dim(s);if(!dims.has(d))dims.set(d,[]);dims.get(d).push(weightOf(s))}
  const list=[...dims].map(([d,ws])=>d==='x'?f=>Math.min(1,ws.reduce((a,w)=>a+w(f),0)):f=>ws.reduce((a,w)=>Math.max(a,w(f)),0));
  return f=>{let v=1;for(const g of list){v*=g(f);if(!v)break}return v};
}
const toggle=(sels,s)=>sels.includes(s)?sels.filter(x=>x!==s):[...sels,s];
// Bar widths as shares of 1. A part above the cap is drawn at the cap; the others keep their proportions in the rest.
function drawnShares(values,at=2,cap=.5){
  const all=values.reduce((a,b)=>a+b,0),rest=all-values[at];
  if(!(all>0))return{widths:values.map(()=>0),cut:false};
  if(values[at]/all<=cap||!(rest>0))return{widths:values.map(v=>v/all),cut:false};
  return{widths:values.map((v,i)=>i===at?cap:v/rest*(1-cap)),cut:true};
}
const value=(f,useCost)=>useCost?(f.usd||0):f.t;
// Distinct agents among the entries a weight keeps. A part of an answer (or anything else not known here) has no count: null.
const AGENT_DIMS=new Set(['b','s','q','m','k','r','y','e','c','p','t']);
function agentCount(M,sels,weightOf){
  if(!M.agents||!sels.every(s=>AGENT_DIMS.has(split(s)[0])))return null;
  const w=weightOf(sels),ids=new Set();
  for(const e of M.agents)if(w(e)>0)ids.add(e.a);
  return ids.size;
}
// Lead threads are the user's chats; every other kind is done by agents.
function agentText(kind,n){
  if(!n)return'';
  const noun=kind==='Lead'||kind==='Your chats'?'chat':'agent';
  return n.toLocaleString('en-US')+' '+noun+(n===1?'':'s');
}
// missing: a cost total hides some unknown cost; atLeast / incomplete: some row is a lower bound or has a gap
function totals(facts,useCost){
  let v=0,missing=false,atLeast=false,incomplete=false;
  for(const f of facts){
    v+=value(f,useCost);
    if(useCost&&(f.usd==null||(f.flags&1)))missing=true;
    if(f.flags&2)atLeast=true;
    if(f.flags&12)incomplete=true;
  }
  return{value:v,missing,atLeast,incomplete};
}
const group=(facts,keyFn,valueFn)=>{const m=new Map();for(const f of facts){const v=valueFn(f);if(!v)continue;const k=keyFn(f);m.set(k,(m.get(k)||0)+v)}return m};
const rank=m=>[...m].sort((a,b)=>b[1]-a[1]);
const sum=m=>{let s=0;for(const v of m.values())s+=v;return s};

// A review that asked for changes did its job, so it counts as done. Partial is a job that ended short.
const ended=j=>j.r==='mid'&&(j.end?j.end==='finished':Boolean(j.v))?'ok':j.r;
// What one finished job cost: failed tries are paid for by the jobs that finished. Jobs with no result, or with no
// recorded use, add nothing to the figure, but every result is counted. The value is null when nothing finished or
// nothing is priced.
function perJob(jobs,useCost){
  let v=0,paid=0,done=0,failed=0,none=0,some=false,floor=false;
  for(const j of jobs){
    if(!j.end){none++;continue}
    if(j.end==='finished')done++;else failed++;
    if(j.t==null)continue;
    if(j.end==='finished')paid++;
    if(!useCost){v+=j.t;some=true;continue}
    if(j.usd!=null){v+=j.usd;some=true}
    if(j.usd==null||(j.flags&3))floor=true;
  }
  return{value:some&&paid?v/paid:null,done,failed,none,atLeast:some&&paid>0&&floor};
}
// What went to jobs that ended without finishing, over the ones with a known amount.
function unfinished(jobs,useCost){
  const list=jobs.filter(j=>j.end&&j.end!=='finished'&&j.t!=null&&(!useCost||j.usd!=null));
  return{value:list.reduce((a,j)=>a+(useCost?j.usd:j.t),0),n:list.length,atLeast:useCost&&list.some(j=>j.flags&3)};
}
// The average agent run, whatever its result, over the runs with a known amount.
function perRun(runs,useCost){
  const list=useCost?runs.filter(x=>x.usd!=null):runs;
  return{value:list.length?list.reduce((a,x)=>a+(useCost?x.usd:x.t),0)/list.length:null,n:list.length,of:runs.length,atLeast:useCost&&list.some(x=>x.flags&3)};
}
// Share of the output spent thinking, over the requests that say so.
function thinking(facts){
  let n=0,of=0;
  for(const f of facts){n+=f.think||0;of+=f.thinkOf||0}
  return of>0?n/of:null;
}

// ---- formatting
const usd=v=>v>=10?'$'+Math.round(v).toLocaleString('en-US'):'$'+v.toFixed(2);
const tokens=v=>v>=1e9?(v/1e9).toFixed(v>=1e10?1:2)+'B':v>=999500?Math.round(v/1e6)+'M':v>=1e3?Math.round(v/1e3)+'K':String(Math.round(v));
const pct=s=>s<=0?'0%':s<.01?'under 1%':Math.round(s*100)+'%';
// integers summing to 100; all zeros stay zeros
function r100(a){
  const s=a.reduce((x,y)=>x+y,0);
  if(!(s>0))return a.map(()=>0);
  const q=a.map(v=>v/s*100),o=q.map(Math.floor);
  const rest=100-o.reduce((x,y)=>x+y,0);
  q.map((v,i)=>[v-o[i],i]).sort((x,y)=>y[0]-x[0]).slice(0,Math.max(0,rest)).forEach(([,i])=>o[i]++);
  return o;
}
const nice=v=>{if(!(v>0))return 1;const p=10**Math.floor(Math.log10(v)),m=v/p;return p*([1,1.2,1.6,2,3,4,5,6,8,10].find(x=>x>=m)??10)};
// 0..5 by quantile of the nonzero values (sorted ascending)
function heatLevel(v,sorted){
  const n=sorted.length;
  if(!n)return 0;
  let lo=0,hi=n;
  while(lo<hi){const mid=(lo+hi)>>1;if(sorted[mid]<v)lo=mid+1;else hi=mid}
  const frac=lo/n;
  return HEAT.filter(q=>frac>=q).length;
}
// {times,atLeast}: what the month is worth against its plans. With history or prices missing it is a lower
// bound, so it counts every plan with a price, even one whose usage hasn't been read. A plan without a price
// can't be counted; only then names the ones that were.
function planMultiple(M,prices){
  if(M.range!=='30d'||!M.coverage)return null;
  let total=0,atLeast=M.since!=null||M.coverage.status!=='complete';
  const used=new Set();
  for(const f of M.facts){
    if((f.flags&15)||f.usd==null)atLeast=true;
    // Without its cached count, Codex input is priced as if none was cached: too high for a lower bound.
    if(!(f.p==='Codex'&&(f.flags&4)))total+=f.usd||0;
    if(f.t>0)used.add(f.p);
  }
  let uncounted=false;
  if(atLeast)for(const p in prices||{})if(prices[p]>0)used.add(p);else if(!used.has(p))uncounted=true;
  let plans=0;
  for(const p of used){const x=prices&&prices[p];if(!(x>0))return null;plans+=x}
  return plans>0&&total>0?{times:total/plans,atLeast,...(uncounted&&{only:[...used]})}:null;
}

return{cut,counted,emptyWindow,windowDays,clockText,hourTicks,limitLine,fromText,perJob,unfinished,perRun,ended,change,weekPeak,limitInfo,thinking,decode,decodeUsage,limitBuckets,weight,value,jobMatches,selectionValid,totals,group,rank,sum,
  usd,tokens,pct,r100,nice,planMultiple,heatLevel,dim,combine,toggle,drawnShares,agentCount,agentText};
})();
/* insights-core:end */
/* insights-page:start */
// The Insights page: three panels drawn once per data or size change, then lit by one selection.
// Motion plays over the finished picture, so the resting page never depends on it and costs nothing.
const InsightsPage=(()=>{
  const C=InsightsCore;
  const EO="cubic-bezier(.2,.8,.2,1)";
  const PROVIDERS=["Codex","Claude"];
  const COLOR={Codex:"var(--cx)",Claude:"var(--cl)"},TEXT={Codex:"var(--d-codex-text)",Claude:"var(--d-claude-text)"};
  const colorOf=p=>COLOR[p]||"var(--sub)",textOf=p=>TEXT[p]||"var(--sub)";
  const PART=["Output","New input","Cached input"],PART_FACT=["what the models wrote","text sent the first time","old text again"],PART_COLOR=["#7688c4","#e6ecff","#a9b9e4"],PART_TEXT=["#b3c1f0","#f2f5ff","#d3ddfb"];
  const QUARTER=["Night","Morning","Afternoon","Evening"],HEAT=["#151b36","#26325f","#45578f","#7f94cf","#c3d0f7","#ffffff"];
  // How a job ended: the column's name, its colour, and its right edge within the results.
  const RESULT=["ok","mid","bad"],ENDED=[["Done","grn",30],["Partial","yel",78],["Blocked","red",134]],ENDW=134,JOBW=64,RUNW=72,CAP=5,VIEW=145,PAST=16,OWN={b:"days",s:"days",q:"days",c:"chats"};
  const still=()=>reducedMotion();
  const $=(q,r)=>r.querySelector(q),$$=(q,r)=>[...r.querySelectorAll(q)];
  const shortDate=d=>d.toLocaleDateString("en-US",{month:"short",day:"numeric"});
  const kindOfSel=s=>s.slice(0,s.indexOf(":")),arg=s=>s.slice(s.indexOf(":")+1);

  let drawn=null,host=null,view=null,root=null,pins=[],stamps=new Map(),hourlyPins=false,panels={},facts=[],total=0,cost=true,narrow=false,width=0,lastWidth=0;
  let providers=[],partBase=[0,0,0],play=0,headAt=0,shown=0,countFrame=0,hovered=null,drag=0,downX=0;
  // Where each list was scrolled to, and the range and unit that was for. ours: a scroll made here to show a focused row.
  let lists=new Map(),listsFor="",ours=null;
  // The bottom card's view: work, agents or runs. Empty is the first one on offer.
  let bottom="";
  // The selections a replay runs inside, given back when it ends.
  let kept=[];
  let lights=[],lightFrame=0,lightLast=0,wave=null,pointer=null,observer=null,waiting=null,widthFrame=0;

  const M=()=>view.M;
  const value=f=>cost?(f.usd||0):f.t;
  const fmt=v=>cost?C.usd(v):C.tokens(v);
  // In cost view a group made only of unpriced rows has no known amount; it is never shown as $0.
  const unpriced=rows=>cost&&rows.length>0&&rows.every(f=>f.usd==null);
  // Partly priced: the figure is only a floor. A group with no price at all shows no figure.
  const floor=rows=>{if(!cost||unpriced(rows))return false;const t=C.totals(rows,true);return t.missing||t.atLeast;};
  // Every tooltip has at most two lines: a name and its figure, then up to two facts (already escaped).
  const tipMarkup=(name,figure="",facts=[])=>`<span class="t1"><span class="tn">${esc(name)}</span>${figure?`<b>${esc(figure)}</b>`:""}</span>${facts.length?`<span class="t2">${facts.join(", ")}</span>`:""}`;
  const textTip=text=>{const [first,second]=text.split("\n");return tipMarkup(first,"",second?[esc(second)]:[]);};
  // A row's label replaces its contents for a screen reader, so a floor is said there too.
  const describe=(e,money,more,count="")=>e.setAttribute("aria-label",label(e.dataset.s)+(count?`, ${count}`:"")+(more?`, at least ${money}. Some usage could not be fully priced.`:""));
  const providerOfModel=m=>M().models.get(m)?.provider||null;
  const chatName=key=>M().chats.get(key)?.name||"Other chats",chatProvider=key=>M().chats.get(key)?.provider||null;
  const bucketDate=i=>M().buckets[i]?.date;
  const bucketName=i=>{const d=bucketDate(i);return !d?"":M().hourly?clockLabel(d):shortDate(d);};

  // A selection as a weight per fact (or job).
  // All days that hit a limit are one selection.
  const LIMITS="b:limits",weight=s=>s===LIMITS?f=>view.limits.has(f.i)?1:0:C.weight(s,cost);
  const shows=id=>view.show?.[id]!==false,partChosen=()=>pins.some(p=>kindOfSel(p)==="x");
  // The rows, jobs or runs the selections keep. A part of an answer picks none of its own.
  const kept1=(sels=pins)=>{const g=narrowedBy(sels.filter(p=>kindOfSel(p)!=="x"));return f=>g(f)>0;};
  // What long prompts added to an amount, where a model charges more for them. Null when nothing, or not to be shown.
  const extraOn=()=>cost&&shows("extra")&&!partChosen(),overOf=p=>p==="Codex"?"272K":"100K";
  function extraSaid(o,s){
    if(!extraOn())return null;
    const mine=weight(s),g=narrowedBy(o.sels),v=o.rows.reduce((a,f)=>a+f.extra*mine(f)*g(f),0);
    return v>=.005?fmt(v)+(o.rows.some(f=>f.flags&18)?"+":""):null;
  }
  const narrowedBy=sels=>C.combine(sels,weight);
  // One item's own figure: what the other selections leave of it. Its own dimension never hides it, so a sibling keeps a figure.
  // from: the rows to look through, when the caller already has the item's own.
  function own(s,from=facts){
    const mine=weight(s),skip=["m","k","y"].includes(kindOfSel(s))?[C.dim(s),"r","e"]:[C.dim(s)];
    const read=sels=>{const g=narrowedBy(sels),rows=[];let v=0;for(const f of from){const x=mine(f)*g(f);if(x>0){rows.push(f);v+=value(f)*x;}}return {v,rows};};
    // A part is a share of every row, not a set of rows: with a part chosen, its share would count twice.
    const lit=kindOfSel(s)==="x"?null:read(pins);
    if(lit?.rows.length)return {...lit,sels:pins};
    const sels=pins.filter(p=>!skip.includes(C.dim(p)));
    return {...read(sels),sels};
  }
  // How many agents did one kind of work, under the same selections as its figure.
  function agentsOf(s,o){
    const t=kindOfSel(s);if((t!=="k"&&t!=="y")||!o.rows.length||partChosen())return "";
    const mine=weight(s);
    if(t==="y"&&arg(s)!=="Your chats"){const n=runsOf(s,o.sels).length;return n?`${n.toLocaleString("en-US")} ${n===1?"run":"runs"}`:"";}
    return C.agentText(arg(s),C.agentCount(M(),[...o.sels,s],()=>{const g=narrowedBy(o.sels);return e=>mine(e)*g(e);}));
  }
  const runsOf=(s,sels)=>{const mine=weight(s),on=kept1(sels);return M().runs.filter(x=>mine(x)>0&&on(x));};
  const figure=o=>({money:unpriced(o.rows)?"unpriced":o.rows.length?fmt(o.v):"none",more:o.rows.length>0&&floor(o.rows)});
  function label(s){
    const t=kindOfSel(s),v=arg(s);
    if(s===LIMITS)return `${view.limits.size} limit ${view.limits.size===1?"day":"days"}`;
    if(t==="b")return bucketName(+v);
    if(t==="s"){const[i,q]=v.split("_");return `${bucketName(+i)}, ${QUARTER[+q].toLowerCase()}`;}
    if(t==="q")return QUARTER[+v]+"s";
    if(t==="m")return v;
    if(t==="k"||t==="y")return v;
    if(t==="r"||t==="e"){const[m,k]=v.split("|");return `${m}, ${k}`;}
    if(t==="c")return chatName(v);
    if(t==="x")return PART[+v];
    if(t==="t"){const d=new Date(+v*1000);return "Up to "+(M().hourly?clockLabel(d):shortDate(d));}
    return v;
  }
  const valid=s=>facts.some(f=>weight(s)(f)>0);

  const svg=(inner,w,h)=>`<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${inner}</svg>`;
  const axisLabel=v=>cost?"$"+(v%1?v.toFixed(2):v.toLocaleString("en-US")):v>=1e9?+(v/1e9).toFixed(2)+"B":v>=1e6?+(v/1e6).toFixed(2)+"M":+(v/1e3).toFixed(2)+"K";

  // ---- Each day: bars per bucket, and under each day the part of the day it fell in, on one date axis
  function daysPanel(w){
    const m=M(),hourly=m.hourly,n=m.buckets.length,rows=hourly||view.mode!=="full"?0:4;
    const gx=62,rowH=14,h=rows?80:147,ty=h+7,H=rows?ty+rows*rowH+18:h+18,KEY=rows?15:0,slot=(w-gx)/n,bw=Math.min(slot*.74,34),x=i=>gx+i*slot+(slot-bw)/2;
    const key=f=>f.i+"|"+f.p,base=C.group(facts,key,value),index=[...Array(n).keys()];
    const sumAt=i=>providers.reduce((a,p)=>a+(base.get(i+"|"+p)||0),0);
    const max=C.nice(Math.max(...index.map(sumAt),cost?.01:1)),y=v=>(v||0)/max*(h-9);
    const limits=view.limits,hit=limits.size,cellKey=f=>f.i+"_"+f.q,cells=rows?C.group(facts,cellKey,value):new Map(),sorted=[...cells.values()].sort((a,b)=>a-b);
    const busiest=rows?C.rank(C.group(facts,f=>f.q,value))[0]?.[0]:null;
    let axis="";
    // Up to 8 columns are all named. Days that would touch give the month once.
    const few=n<=8,step=hourly?6:few?1:7,short=few&&((narrow&&n===7)||slot<44),ticks=hourly&&few?C.hourTicks(m.buckets.map(b=>b.date),slot,clockPref()==="24"):[];
    if(!ticks.length)for(let i=hourly||few?0:Math.min(3,n-1);i<n;i+=step){const d=bucketDate(i);ticks.push([i,hourly?clockLabel(d):short&&i&&d.getDate()>1?String(d.getDate()):shortDate(d)]);}
    for(const [i,text] of ticks){
      axis+=`<text class="x mid" x="${gx+i*slot+slot/2}" y="${H-2}">${esc(text)}</text>`;
    }
    const bars=index.map(i=>{
      let used=0,ghost="",lit="";
      providers.forEach(p=>{
        const a=y(base.get(i+"|"+p)),drawn=Math.max(0,a-(used&&a?1.5:0));
        ghost+=`<rect x="${x(i)}" y="${h-used-a}" width="${bw}" height="${drawn}" rx="2.5" fill="${colorOf(p)}"/>`;
        lit+=`<rect class="lt" data-b="${i}|${esc(p)}" x="${x(i)}" width="${bw}" rx="2.5" fill="${colorOf(p)}"/>`;
        used+=a;
      });
      const mark=limits.has(i)?`<rect x="${x(i)}" y="${h-used-6}" width="${bw}" height="3" rx="1.5" class="lm"/>`:"";
      return `<g data-s="b:${i}"><rect x="${gx+i*slot}" width="${slot}" height="${h}" fill="transparent"/><g class="gh">${ghost}</g>${lit}${mark}</g>`;
    }).join("");
    let heat="";
    for(let q=0;q<rows;q++){
      heat+=`<g data-s="q:${q}"><rect y="${ty+q*rowH}" width="${gx-6}" height="${rowH}" fill="transparent"/><text class="x${q===busiest?" top":""}" x="0" y="${ty+q*rowH+11}">${QUARTER[q]}</text></g>`;
      heat+=index.map(i=>`<g data-s="s:${i}_${q}"><rect x="${gx+i*slot}" y="${ty+q*rowH}" width="${slot}" height="${rowH}" fill="transparent"/><rect x="${x(i)}" y="${ty+q*rowH+1}" width="${bw}" height="${rowH-2.5}" rx="2.5" fill="#0d1018"/><rect class="lt" data-c="${i}_${q}" x="${x(i)}" y="${ty+q*rowH+1}" width="${bw}" height="${rowH-2.5}" rx="2.5"/></g>`).join("");
    }
    const grid=[1,.5].map(v=>`<line x1="${gx}" x2="${w}" y1="${h-(h-9)*v}" y2="${h-(h-9)*v}" class="rule"/><text class="x" x="0" y="${h+4-(h-9)*v}">${axisLabel(max*v)}</text>`).join("");
    // Days before the history began count in no average, and today is not over yet.
    const began=m.since?index.findIndex(i=>i===n-1||bucketDate(i+1)>m.since):0,info=view.limitInfo,peaks=shows("weeks")?info.peaks:[];
    const hitBy=i=>info.hits.filter(x=>x[2]===i).map(([p,name])=>name?`${p} ${name}`:p).join(" and ");
    const weekText=p=>{const v=peaks.find(x=>x[0]===p)?.[1];return v==null?"":`weeks ~${v}%`;};
    const noteTip=[...new Set([...info.hits.map(x=>x[0]),...peaks.map(x=>x[0])])].map(p=>{
      const mine=info.hits.filter(x=>x[0]===p),names=new Set(mine.map(x=>x[1]));
      return [p,mine.length?`${names.size===1&&mine[0][1]?mine[0][1]+" ":""}${mine.length} ${mine.length===1?"day":"days"}${weekText(p)?",":""}`:"",weekText(p)].filter(Boolean).join(" ");
    }).slice(0,2).join("\n");
    const picks=shows("limits")&&!hourly;
    const limitNote=hit?`<span class="red" tabindex="0" data-i="limits"${picks?` data-pick="${LIMITS}" role="button"`:""} data-tip="${esc(noteTip)}">hit a limit on ${hit} ${hit>1?"days":"day"}<span class="sr-only">. ${esc(noteTip.replaceAll("\n",". ").replaceAll("~","about "))}. Days Branchglance recorded a limit, earlier ones may be missing</span></span>`
      :hourly&&info.today.length?`<span class="red" tabindex="0" data-i="limits" data-tip="${esc(info.today.map(([p,name])=>`${p} ${name} limit`.replace("  "," ")).slice(0,2).join("\n"))}">hit a limit today</span>`
      :peaks.length?`<span tabindex="0" data-i="limits" data-tip="${esc(`${peaks[0][0]} plan weeks\nusual peak of a finished week`)}">${esc(peaks[0][0])} weeks ${narrow?"":"reach "}about ${peaks[0][1]}%</span>`:"";
    // Average use on the days that hit a limit beside the other days with a reading, under the other selections.
    function limitDaysSaid(){
      if(pins.filter(p=>C.dim(p)==="b").join()!==LIMITS)return "";
      const g=narrowedBy(pins.filter(p=>C.dim(p)!=="b")),past=index.filter(i=>i>=began&&i<n-1),on=past.filter(i=>limits.has(i)),off=past.filter(i=>!limits.has(i)&&info.read.has(i)),blank=past.length-on.length-off.length;
      if(on.length<3||off.length<5)return "";
      const mean=days=>{const set=new Set(days),rows=facts.filter(f=>set.has(f.i)&&g(f)>0);return fmt(rows.reduce((a,f)=>a+value(f)*g(f),0)/days.length)+(floor(rows)?"+":"");};
      return `<span tabindex="0" data-i="limits" data-tip="Average a day, without today${blank?`&#10;${blank} ${blank===1?"day":"days"} had no reading`:""}">Limit days <b>${mean(on)}</b>, ${narrow?"others":"other days"} <b>${mean(off)}</b></span>`;
    }
    return {
      title:hourly?"Each hour":"Each day",cols:n+1,html:svg(grid+bars+heat+axis+(rows?`<text class="x key" x="${gx}" y="${H+KEY-2}">Brighter = more ${cost?"spent":"tokens"}</text>`:""),w,H+KEY),
      say:s=>kindOfSel(s)==="b"&&limits.has(+arg(s))?`, <span class="red">${esc(hitBy(+arg(s)))} limit recorded</span>`:"",
      paint(g,kept){
        const lit=C.group(facts,key,g);
        const used=new Map(),under=new Map();
        for(const r of $$("[data-b]",this.el)){
          const k=r.dataset.b,i=parseInt(k,10),a=y(lit.get(k)),below=used.get(i)||0;
          r.style.y=(h-below-a)+"px";r.style.height=Math.max(0,a-(under.get(i)&&a?1.5:0))+"px";
          used.set(i,below+y(base.get(k)));under.set(i,(under.get(i)||0)+y(base.get(k)));
        }
        const part=rows?C.group(facts,cellKey,g):new Map();
        for(const e of $$("[data-c]",this.el)){const v=part.get(e.dataset.c)||0;e.style.fill=HEAT[C.heatLevel(v,sorted)];e.style.opacity=v?1:0;}
        const top=C.rank(C.group(facts,f=>f.i,g))[0];
        const against=kept&&limitDaysSaid();if(against)return against;
        if(kept)return top?`Most ${hourly?"at":"on"} <b>${esc(bucketName(top[0]))}</b>`:"Nothing";
        // Part of a window has no fair average.
        if(m.window)return limitNote.replace(">hit",">Hit");
        const lead=`<b>${fmt(total/(n-began))}${floor(facts)?"+":""}</b> ${hourly?"an hour":"a day"}`;
        return lead+(limitNote?", "+limitNote:"");
      }};
  }

  // ---- Chats: cost per chat; the pale end is what its long prompts added
  function chatsPanel(){
    const all=C.rank(C.group(facts,f=>f.c,value)),max=all[0]?.[1]||1,whole=new Map(all);
    return {
      title:"Chats",cols:1,html:'<div class="sc" data-sc="chats"></div>',id:null,
      say(s,short){
        // The same rows and selections as the chat's figure.
        const extra=extraSaid(own(s),s);
        return extra?`${short?"":", "}<span class="pe">${extra} extra for long prompts</span>`:"";
      },
      paint(g){
        const lit=C.group(facts,f=>f.c,g),by=narrowedBy(pins),pale=extraOn()?facts.filter(f=>f.extra>0):[],long=C.group(pale,f=>f.c,f=>f.extra),litLong=C.group(pale,f=>f.c,f=>f.extra*by(f));
        const h=narrowedBy(pins.filter(p=>C.dim(p)!=="c")),listed=C.group(facts,f=>f.c,f=>value(f)*h(f)),chosen=pins.filter(p=>kindOfSel(p)==="c").map(arg);
        // Every chat, biggest first. A chosen one stays listed with nothing left of it; the ones without a name come last.
        const ranked=pins.some(p=>C.dim(p)!=="c")?C.rank(listed):all,have=new Set(ranked.map(x=>x[0])),full=[...ranked,...chosen.filter(k=>!have.has(k)).map(k=>[k,0])];
        const top=[...full.filter(x=>x[0]!=="other"),...full.filter(x=>x[0]==="other")];
        const id=JSON.stringify(top.map(x=>x[0]));
        if(this.id!==id){
          this.id=id;
          // Only rows in view move, and none do while a replay steps through.
          const body=$(".sc",this.el),moves=!play&&!still(),inView=()=>{const rows=$$(".li",body),i=Math.floor(body.scrollTop/(rows[0]?.offsetHeight||32));return rows.slice(i,i+7);};
          const was=new Map(moves?inView().map(e=>[e.dataset.s,e.getBoundingClientRect().top]):[]);
          body.innerHTML=top.map(([key])=>`<div class="li" data-s="c:${esc(key)}"><div><span>${esc(chatName(key))}</span><b></b></div><u style="--c:${colorOf(chatProvider(key))}"><i class="gh"></i><i class="gh"></i><i></i><i></i></u></div>`).join("");
          if(!play)body.scrollTop=0;
          roving(this.el);scrolled(body);
          if(was.size)for(const e of inView()){
            const o=was.get(e.dataset.s),now=e.getBoundingClientRect().top;
            if(o===undefined)e.animate?.([{opacity:0,transform:"translateY(8px)"},{}],{duration:260,easing:EO});
            else if(Math.abs(o-now)>1)e.animate?.(o<now?[{transform:`translateY(${o-now}px)`,opacity:1},{opacity:.15,offset:.4},{}]:[{transform:`translateY(${o-now}px)`},{}],{duration:320,easing:EO});
          }
        }
        const mine=new Map();for(const f of facts){const rows=mine.get(f.c);if(rows)rows.push(f);else mine.set(f.c,[f]);}
        $$(".li",this.el).forEach((e,i)=>{
          const key=top[i][0],v=lit.get(key)||0,l=litLong.get(key)||0,v0=whole.get(key)||0,l0=long.get(key)||0,at=n=>n/max*100+"%",bars=$$("u i",e);
          [[0,v0-l0],[v0-l0,l0],[0,v-l],[v-l,l]].forEach(([a,b],q)=>{bars[q].style.left=at(a);bars[q].style.width=at(b);});
          e.classList.toggle("no",!v);
          const {money,more}=figure(own("c:"+key,mine.get(key)||[]));
          $("b",e).textContent=money+(more?"+":"");describe(e,money,more);
        });
        if(!C.sum(lit))return "Nothing";
        return pins.length?`<b>All</b> of ${pins.every(p=>kindOfSel(p)==="p")?pins.map(p=>esc(arg(p))).join(" and "):cost?"this cost":"this use"}`:"";
      }};
  }

  // ---- Models, work and results: which model did which work, and how that work ended
  // One line per model and kind, as thick as its spend. Names and amounts are plain text at its ends.
  const LINE=3,LIGHTS=7,LIGHT_MS=2300,LIGHT_GAP=170,TAIL=120;
  let light=null,lineFrame=0,hoverWork=false,fresh=true,flows=[],span=[0,0];
  // Views of the bottom card that this range can fill. Tagged work comes first; without tags the agents are the work.
  function views(){
    const m=M(),agents=m.types?.some(t=>t!=="Your chats");
    return !m.types||(m.tagged&&!agents)?["work"]:[...(m.tagged?["work"]:[]),"agents",...(m.runs.length||(m.window&&agents)?["runs"]:[])];
  }
  const viewNow=()=>{const all=views();return all.includes(bottom)?bottom:all[0];};
  const tabsHTML=()=>{const all=views(),now=viewNow();return all.length<2?"":`<span class="i-tabs" role="group" aria-label="Show">${all.map(v=>`<button type="button" class="i-tab" data-i="view-${v}" aria-pressed="${v===now}">${v[0].toUpperCase()+v.slice(1)}</button>`).join("")}</span>`;};
  function show(next){
    if(next===viewNow())return;
    bottom=next;
    // Jobs do not say which agent did them, so a chosen agent can't go along to the work.
    if(next==="work"){pins=pins.filter(p=>!["y","e"].includes(kindOfSel(p)));remember();}
    draw(0);
    const box=$('[data-sc="flow"]',root);if(box){box.scrollTop=0;scrolled(box);}
    lists.delete("flow");
  }
  // The biggest runs, one line each. A run is whole, in the hour it began.
  function runsPanel(){
    const amount=x=>cost?x.usd:x.t,NAME={ok:["Done",""],mid:["Partial","yel"],bad:["Blocked","red"]},tagged=M().tagged;
    const began=x=>{const d=new Date(x.at*1000);return M().hourly?clockLabel(d):`${shortDate(d)}, ${clockLabel(d)}`;};
    return {title:"Runs",cols:1,html:`<div class="ru${tagged?"":" nr"}"></div>`,say:()=>"",paint(){
      flows=[];
      const all=M().runs.filter(kept1()).sort((a,b)=>(amount(b)??-1)-(amount(a)??-1)),box=$(".ru",this.el);
      rewrite(box,all.length?`<div class="hd"><span>Agent</span><span>Model</span>${narrow?"":`<span>Chat</span><span>Began</span>${tagged?"<span>Result</span>":""}`}<span class="amt">${cost?"Cost":"Tokens"}</span></div>`+all.slice(0,CAP).map((x,i)=>{
        const v=amount(x),money=v==null?"unpriced":fmt(v)+(cost&&x.flags&3?"+":""),[name,tint]=NAME[C.ended(x)]||["No result","q"],other=cost?`${C.tokens(x.t)} tokens`:x.usd==null?"unpriced":C.usd(x.usd)+(x.flags&3?"+":"");
        const second=narrow?[began(x),other,...(tagged?[name.toLowerCase()]:[])].join(", "):other;
        return `<div tabindex="0" data-i="run-${i}" data-tip="${esc(chatName(x.c)+"\n"+second)}" aria-label="${esc([x.y,x.m,chatName(x.c),began(x),tagged?name:"",other,money].filter(Boolean).join(", "))}"><span>${esc(x.y)}</span><span style="color:${textOf(x.p)}">${esc(x.m||"")}</span>${narrow?"":`<span>${esc(chatName(x.c))}</span><span>${esc(began(x))}</span>${tagged?`<span class="${tint}">${name}</span>`:""}`}<b class="amt">${money}</b></div>`;}).join(""):"");
      if(M().window){
        if(!M().runs.length)return "No runs began in this window";
        const n=all.length.toLocaleString("en-US"),whole=`whole ${all.length===1?"run":"runs"}${narrow?"":all.length===1?", by when it began":", by when they began"}`;
        if(all.length)return all.length>CAP?`${CAP} biggest of ${n} ${whole}`:`${n} ${whole}`;
      }
      return !all.length?"No agent runs here":all.length>CAP?`${CAP} biggest of ${all.length.toLocaleString("en-US")} runs`:`${all.length} ${all.length===1?"run":"runs"}`;
    }};
  }
  // by: "k" for kinds of work, "y" for who did it.
  function workPanel(w,by="k"){
    const agentView=by==="y",edge=agentView?"e":"r";
    const m=M(),jobs=m.jobs,tagged=m.tagged,results=!agentView&&tagged&&jobs.length>=6,few=jobs.length<6,nar=narrow;
    const key=f=>f.m+"|"+f[by],edges=C.group(facts,key,value),byModel=C.group(facts,f=>f.m,value),byKind=C.group(facts,f=>f[by],value);
    // A model or kind whose use is all unpriced has no amount to draw but keeps its block, marked "unpriced".
    for(const f of facts)if(f.t>0)for(const[map,k]of [[byModel,f.m],[byKind,f[by]]])if(!map.has(k))map.set(k,0);
    // By spend; work of no known kind comes last.
    const rest=k=>k==="Other"||k==="No label"||k==="Unnamed agents",order=map=>[...map].sort((a,b)=>rest(a[0])-rest(b[0])||b[1]-a[1]).map(x=>x[0]);
    const mo=order(byModel),ko=order(byKind);
    // Column names stay put above the rows, which scroll once they are more than fit. A model that charged extra for long prompts has a second line.
    const rcol=results&&!nar&&w>=640,rows=Math.max(mo.length,ko.length),HEAD=20,bh=nar?34:22;
    const pastRows=new Map(mo.map(n=>[n,cost&&shows("extra")?facts.reduce((a,f)=>a+(f.m===n?f.extra:0),0):0]).filter(x=>x[1]>=.005)),more=pastRows.size*PAST,fits=!nar&&rows<=CAP&&rows*24+more<=VIEW;
    const pitch=nar?40:fits?Math.min(38,(more?VIEW-more:CAP*27)/rows):24,tall=names=>{const t=names.length*pitch+(names===mo?more:0);return names===mo&&more&&t>VIEW?t+8:t;},H=fits?more?VIEW:CAP*27:Math.max(tall(mo),tall(ko));
    // Agent counts get their own right-hand column; on a narrow page they share the amount's line, if it has room.
    const cw=m.agents&&!nar?84:0,jw=rcol&&jobs.some(j=>j.end&&j.t!=null)?JOBW:0,pr=agentView&&!nar&&m.runs.length>0;
    const lw=nar?Math.max(112,Math.round(w*.3)):162,kw=nar?agentView?Math.max(120,Math.round(w*.38)):Math.max(98,Math.round(w*.26)):(agentView?190:142)+cw,rw=rcol?ENDW+jw:pr?RUNW:0,x1=w-kw-(rw?rw+14:0);
    // The shorter side sits centred against the longer one, or starts level with it when they scroll.
    const spots=new Map([mo,ko].map(names=>{let y=(H>VIEW?0:(H-tall(names))/2)+(pitch-bh)/2;return [names,new Map(names.map(n=>{const at=y;y+=pitch+(names===mo&&pastRows.has(n)?PAST:0);return [n,at];}))];}));
    const top=(names,n)=>spots.get(names).get(n),cy=(list,n)=>top(list,n)+bh/2;
    const providerOf=providerOfModel;
    // Lines leave and arrive in the order of the row at the other end, so they do not cross at a name.
    const list=[...edges].filter(e=>e[1]>0).map(([k,v])=>{const[a,b]=k.split("|");return {k,a,b,v,c:providerOf(a)};}).sort((a,b)=>b.v-a.v),big=list[0]?.v||1;
    const thick=v=>Math.max(.9,v/big*LINE);
    const ports=(end,other,names,far,out)=>{for(const name of names){
      const own=list.filter(e=>e[end]===name).sort((x,y)=>far.indexOf(x[other])-far.indexOf(y[other])),sum=own.reduce((s,e)=>s+thick(e.v),0),gap=own.length>1?Math.min(2.6,(bh-sum)/(own.length-1)):0;
      let y=cy(names,name)-(sum+gap*(own.length-1))/2;
      for(const e of own){const t=thick(e.v);e[out]=+(y+t/2).toFixed(2);y+=t+gap;}
    }};
    ports("a","b",mo,ko,"p");ports("b","a",ko,mo,"q");
    span=[lw,x1];
    const cx=(lw+x1)/2,line=(p,q)=>`M${lw} ${p}C${cx} ${p} ${cx} ${q} ${x1} ${q}`,wires=new Map(list.map(e=>[e.k,{...e,d:line(e.p,e.q)}]));
    // A floor's "+" sits in the gap beside the figures, so digits and names stay put. Without results the kinds end at the edge.
    const hangs=t=>!nar&&(t==="m"||rcol||pr);
    // On a narrow page that second line can be wider than the column, so its row is as wide as its words: 12px text, 6.4px a letter.
    // The amount counts as five letters or more, since a selection can turn "$12" into "$9.84", and a "+" is counted.
    const pastWidth=(n,bw)=>nar?Math.max(bw+20,Math.ceil((Math.max(5,fmt(pastRows.get(n)).length)+`+ extra over ${overOf(providerOf(n))}`.length)*6.4)):bw+10;
    const block=(names,t,x,bw)=>names.map(n=>{
      const y=top(names,n),name=n,own=facts.filter(f=>f[t]===n),tail=t==="m"?0:cw,max=Math.floor((bw-tail-(nar?0:unpriced(own)?72:floor(own)&&!hangs(t)?66:58))/7.2);
      // A narrow column too small for both keeps the count in the tooltip.
      const agents=t!=="m"&&m.agents&&(!nar||bw>=120)?`<text class="ct e2" x="${x+bw}" y="${y+(nar?32:16)}"></text>`:"";
      const tint=t==="m"&&providerOf(n)?` style="fill:${textOf(providerOf(n))}"`:"";
      return `<g class="lb" data-s="${t}:${esc(n)}"><rect class="hit" x="${x}" y="${y}" width="${t==="m"&&pastRows.has(n)?pastWidth(n,bw):bw}" height="${bh+(t==="m"&&pastRows.has(n)?PAST:0)}"/><text class="nn" x="${x}" y="${y+16}"${tint}>${esc(name.length>max?name.slice(0,max-1)+"…":name)}</text><text class="v${nar?"":" e2"}" x="${nar?x:x+bw-tail}" y="${y+(nar?32:16)}"></text>${t==="m"&&pastRows.has(n)?`<text class="x hp" x="${x}" y="${y+(nar?47:32)}"></text>`:""}${agents}</g>`;
    }).join("");
    // Lines soften into the text at both ends.
    const ink=p=>`url(#i-ink-${PROVIDERS.indexOf(p)+1})`;
    const inks=[null,...PROVIDERS].map((p,i)=>`<linearGradient id="i-ink-${i}" gradientUnits="userSpaceOnUse" x1="${lw}" x2="${x1}" y1="0" y2="0">${[[0,.15],[.16,1],[.84,1],[1,.15]].map(([at,o])=>`<stop offset="${at}" style="stop-color:${p?colorOf(p):"#98a3c7"};stop-opacity:${o}"/>`).join("")}</linearGradient>`).join("");
    const heads=nar?"":[[0,"Model",""],[x1+10,agentView?"Agent":"Work",""],...(pr?[[w,"Per run"," e2"]]:[]),...(jw?[[w-rw+jw-14,"Per job"," e2"]]:[]),...(rcol?ENDED.map(([name,,edge])=>[w-ENDW+edge,name," e2"]):[])].map(([x,name,cls])=>`<text class="x${cls}" x="${x}" y="11">${name}</text>`).join("")+(rcol?`<text class="x e2 rh" x="${w}" y="-10">Jobs with a result</text><line class="rule" x1="${w-ENDW}" x2="${w}" y1="-3.5" y2="-3.5"/>`:""),headLine=nar?"":svg(heads,w,HEAD);
    // Small flows are drawn first and fainter, so the big ones read at a glance.
    const flow=svg(`<defs>${inks}</defs>`+[...wires.values()].reverse().map(r=>`<g data-s="${edge}:${esc(r.k)}" style="--o:${Math.max(.07,(r.v/big)**.9).toFixed(2)}"><path class="gh" stroke="${ink(r.c)}" stroke-width="${thick(r.v).toFixed(2)}" d="${r.d}"/><path class="hit" d="${r.d}"/><path class="lt rb" data-r="${esc(r.k)}" stroke="${ink(r.c)}" d="${r.d}"/></g>`).join("")
      +'<g class="i-fl" aria-hidden="true"></g>'+block(mo,"m",0,lw-10)+block(ko,by,x1+10,kw-10),w,H);
    // How each kind's jobs ended, in figures under the column names.
    const count=(k,on)=>RESULT.map(r=>jobs.filter(j=>j.k===k&&C.ended(j)===r&&on(j)).length),tot=a=>a[0]+a[1]+a[2];
    const jobKinds=results?ko.filter(k=>tot(count(k,()=>true))):[];
    const found=on=>jobs.filter(j=>j.v&&on(j)).reduce((a,j)=>a.map((v,i)=>v+j.v[i]),[0,0,0]);
    const resultRows=rcol?jobKinds.map(k=>`<div class="rs" data-s="k:${esc(k)}" style="top:${top(ko,k)}px;width:${rw}px">${ENDED.map(([,color,edge])=>`<b class="${color}" style="right:${ENDW-edge}px"></b>`).join("")}${jw?`<em class="pj" style="right:${ENDW+14}px"></em>`:""}</div>`).join(""):pr?ko.map(k=>`<div class="rs" data-s="y:${esc(k)}" style="top:${top(ko,k)}px;width:${rw}px"><em class="pj" style="right:0"></em></div>`).join(""):"";
    // Parts of an answer do not narrow jobs.
    const matches=sels=>{const g=narrowedBy(sels.filter(p=>kindOfSel(p)!=="x"));return j=>g(j)>0;};
    // A lead never reports a result, so it isn't one that is missing.
    const jobsOf=(k,on)=>jobs.filter(j=>j.k===k&&(j.end||j.k!=="Lead")&&on(j)),each=(k,on)=>C.perJob(jobsOf(k,on),cost),eachText=p=>p.value==null?"unpriced":fmt(p.value)+(p.atLeast?"+":"");
    const jobText=p=>`${p.done} finished, ${p.failed} not${p.none?`, ${p.none} no result`:""}`;
    // A price from under five finished jobs says little, so none is shown.
    const enough=p=>p.done>=5;
    // From 10 jobs with a result, what went to at least 3 that did not finish.
    const lostText=(k,on,p)=>{
      if(!shows("jobs")||p.done+p.failed<10)return "";
      const x=C.unfinished(jobsOf(k,on),cost);
      return x.n<3?"":`${fmt(x.value)}${x.atLeast?"+":""} of the total went to ${x.n} that didn't finish`;
    };
    // Where more than a fifth of the jobs have no result, the figure rests on the others, so the page says so.
    const gaps=p=>p.none>.2*(p.done+p.failed+p.none);
    const SEVERITY=["serious","medium","minor"],problems=n=>n===1?"problem":"problems";
    const reviewText=(v,short)=>`${short?"":"Problems found: "}<span class="red">${v[0]} serious</span>, ${v[1]} medium, ${v[2]} minor`;
    const counts=a=>[[a[0],"grn","done"],[a[1],"yel","partial"],[a[2],"red","blocked"]].filter(x=>x[0]).map(([n,c,t])=>`<span class="${c}">${n} ${t}</span>`).join(", ");
    // Beside the views a narrow line has room for two figures. Each row's tooltip has all three.
    const brief=a=>nar&&views().length>1&&a[1]+a[2]?counts([a[0],0,0])+`${a[0]?", ":""}${a[1]+a[2]} not finished`.replace(a[0]?" finished":"",""):counts(a);
    return {
      tabs:tabsHTML(),title:agentView?"Models and agents":results?nar?w<340?"Work":"Models and work":"Models, work and results":"Models and work",cols:1,html:`${headLine}<div class="sc" data-sc="flow" style="height:${VIEW}px"><div class="wk">${flow}${resultRows}</div></div>`,
      // How far a side moves for each pixel scrolled: the shorter one less, so both reach their ends together.
      speed:(t,box)=>{const view=box.clientHeight,room=box.scrollHeight-view;return room>0?Math.max(0,tall(t===by?ko:mo)-view)/room:0;},
      follow(box){
        const shift=t=>+(box.scrollTop*(1-this.speed(t,box))).toFixed(1),dm=shift("m"),dk=shift(by);
        if(box.scrollHeight<=box.clientHeight||this.at===dm+"|"+dk)return;
        this.at=dm+"|"+dk;
        for(const e of $$(".lb",box))e.setAttribute("transform",`translate(0 ${e.dataset.s[0]==="m"?dm:dk})`);
        for(const e of $$(".rs",box))e.style.transform=`translateY(${dk}px)`;
        for(const r of wires.values())r.d=line(r.p+dm,r.q+dk);
        for(const e of $$(`g[data-s^="${edge}:"]`,box)){const r=wires.get(arg(e.dataset.s));for(const p of $$("path",e))p.setAttribute("d",r.d);}
        for(const r of flows)r.d=wires.get(r.k).d;
        $$(".i-fl>g",box).forEach((e,i)=>{for(const p of $$("path",e))p.setAttribute("d",flows[i].d);});
      },
      say(s,short){
        const t=kindOfSel(s);if(short&&t==="m")return extraSaid(own(s),s)?'<span class="pe">long prompts cost more</span>':"";if(!results||(t!=="k"&&t!=="r"))return "";
        const other=matches(own(s).sels),mine=weight(s),on=j=>other(j)&&mine(j)>0;
        const v=found(on),ended=t==="k"?counts(count(arg(s),other)):"";
        // The tooltip has room for one: the worst finding, or the worst way a job ended.
        if(short){
          // A narrow page has no result columns, so the tooltip has all three.
          if(nar&&ended)return ended;
          const p=t==="k"&&jw?each(arg(s),other):null;
          if(p?.done)return `${p.done} of ${p.done+p.failed} finished`;
          if(arg(s).split("|").pop()==="Review"&&tot(v)){const i=v.findIndex(Boolean);return `<span${i?"":' class="red"'}>${v[i]} ${SEVERITY[i]}</span> ${problems(v[i])}`;}
          if(t!=="k")return "";
          const n=count(arg(s),other),i=[2,1,0].find(x=>n[x]);
          return i===undefined?"":`<span class="${["grn","yel","red"][i]}">${n[i]} ${["done","partial","blocked"][i]}</span>`;
        }
        return arg(s).split("|").pop()==="Review"&&tot(v)?`, found <span class="red">${v[0]} serious</span>, ${v[1]} medium, ${v[2]} minor`:ended&&", "+ended;
      },
      paint(g,kept){
        const lit=C.group(facts,key,g),mm=C.group(facts,f=>f.m,g),kk=C.group(facts,f=>f[by],g);
        // A partly chosen flow lights that share of its thickness, and is as bright as its share of the biggest chosen one.
        const most=Math.max(...lit.values(),1e-9);
        for(const e of $$("[data-r]",this.el)){
          const r=wires.get(e.dataset.r),v=lit.get(e.dataset.r)||0;
          if(kept)e.style.setProperty("--o",Math.max(.07,(v/most)**.9).toFixed(2));else e.style.removeProperty("--o");
          e.style.strokeWidth=(v?Math.min(thick(r.v),Math.max(.9,thick(r.v)*v/r.v)):0).toFixed(2);
        }
        const before=flows.map(r=>r.d).join();
        flows=C.rank(lit).filter(x=>x[1]>0&&wires.has(x[0])).slice(0,LIGHTS).map(([k])=>({...wires.get(k),w:thick(wires.get(k).v)}));
        if(hoverWork&&!play&&before!==flows.map(r=>r.d).join())pulse(Infinity);
        for(const e of $$(".lb",this.el)){
          const id=e.dataset.s,n=arg(id),model=id[0]==="m",v=(model?mm:kk).get(n)||0,all=facts.filter(f=>f[model?"m":by]===n);
          e.classList.toggle("no",!v&&(kept||!unpriced(all)));
          const o=own(id),{money,more}=figure(o),agents=agentsOf(id,o),slot=$(".ct",e);
          $(".v",e).textContent=money+(more?"+":"");$(".v",e).setAttribute("dx",more&&hangs(id[0])?8:0);const p=!model&&jw?each(n,matches(o.sels)):null,run=!model&&pr?C.perRun(runsOf(id,o.sels),cost):null;
          describe(e,money,more,[agents,p&&p.done+p.failed+p.none?`${enough(p)?`${eachText(p)} per finished job, `:""}${jobText(p)}`:"",p&&enough(p)?lostText(n,matches(o.sels),p):"",run?.value!=null?`${eachText(run)} per run`:""].filter(Boolean).join(", "));
          if(slot)slot.textContent=agents;
          const line=$(".hp",e);if(line){const extra=extraSaid(o,id),over=overOf(providerOf(n));line.textContent=extra?`${extra} extra over ${over}`:"";if(extra)e.setAttribute("aria-label",`${e.getAttribute("aria-label")}, ${extra} of it extra, for prompts over ${over} tokens`);}
        }
        const on=matches(pins),ended=RESULT.map(r=>jobs.filter(j=>C.ended(j)===r&&on(j)).length);
        for(const e of $$(".rs",this.el)){
          const k=arg(e.dataset.s),slot=$(".pj",e);
          if(pr){
            const list=runsOf(e.dataset.s,own(e.dataset.s).sels),p=C.perRun(list,cost),said=p.value!=null&&!partChosen();
            slot.textContent=said?eachText(p):"";
            if(said)slot.dataset.tip=`${eachText(p)} per run\n${p.n<p.of?`${p.n.toLocaleString("en-US")} of ${p.of.toLocaleString("en-US")} runs have a price`:"whole runs, by when they began"}`;else delete slot.dataset.tip;
            e.classList.toggle("no",kept&&!kk.get(k));
            continue;
          }
          // The same selections as the row's amount, so a sibling of a chosen kind keeps its results.
          const here=matches(own(e.dataset.s).sels),c=count(k,here);
          e.classList.toggle("no",kept&&!tot(c));
          $$("b",e).forEach((q,i)=>{q.textContent=c[i].toLocaleString("en-US");q.classList.toggle("zero",!c[i]);});
          const p=slot&&each(k,here),priced=p&&enough(p);
          if(slot){
            slot.textContent=priced?eachText(p):"";slot.classList.toggle("part",priced&&gaps(p));
            if(priced)slot.dataset.tip=`${eachText(p)} per finished job\n${lostText(k,here,p)||jobText(p)}`;else delete slot.dataset.tip;
          }
        }
        const a=C.rank(mm)[0],b=C.rank(kk)[0];
        this.el.style.setProperty("--gl",a&&providerOf(a[0])==="Codex"?"108 114 255":"232 129 63");
        if(!a)return "Nothing";
        if(agentView){
          const all=m.runs.filter(kept1()),none=all.filter(x=>!C.ended(x)).length,said=n=>n.toLocaleString("en-US");
          if(all.length)return `${said(all.length)} ${all.length===1?"run":"runs"}${nar||!none?"":none===all.length?", no results recorded":`, ${said(none)} with no result recorded`}`;
        }
        const work=pins.filter(p=>p[0]==="k"||p[0]==="r");
        const v=found(on),reviews=results&&work.length&&work.every(p=>p.endsWith("Review"))&&tot(v)>0;
        // The columns already say how jobs ended, so the head says what the reviews found.
        const told=jobs.filter(j=>j.v&&on(j)).length,asked=jobs.filter(j=>j.v&&j.r==="mid"&&on(j)).length,serious=rcol?v[0]:0,open=rcol&&m.ends?[...new Set(jobs.map(j=>j.k))].map(k=>each(k,on)).filter(gaps).reduce((a,p)=>a+p.none,0):0;
        const said=[reviews?reviewText(v,narrow||open>0):rcol&&(serious||asked)?`<span tabindex="0" data-i="reviews" data-tip="Latest round of each review">${asked?`${asked.toLocaleString("en-US")} of ${told.toLocaleString("en-US")} ${told===1?"review":"reviews"} ${open?"want":"asked for"} changes, `:`${told.toLocaleString("en-US")} ${told===1?"review":"reviews"} found `}${serious?`<span class="red">${serious.toLocaleString("en-US")} serious</span>`:"none serious"}</span>`:"",
          open?`<span tabindex="0" data-i="open-jobs" data-tip="${jw?"Per job leaves them out":"Nothing per job yet"}&#10;Some may still be running">${open.toLocaleString("en-US")} ${open===1?"job has":"jobs have"} no result</span>`:""].filter(Boolean);
        if(said.length)return said.join(", ");
        // The columns already add up to this.
        if(results)return rcol&&tot(ended)?"":brief(ended)||"No finished jobs";
        if(!b)return "";
        if(pins.some(p=>p[0]==="m"))return `Mostly <b>${esc(b[0])}</b>`;
        if(nar)return `Mostly <b>${esc(a[0])}</b>`;
        return `Mostly <b>${esc(a[0])}</b>`;
      }};
  }
  // ---- the light in the lines: a soft streak runs along each of the largest chosen flows, from model to work
  const lightLayer=()=>panels.work?.el&&$(".i-fl",panels.work.el);
  // Lines only ever run rightwards, so a gradient window sliding along x follows every curve.
  function quiet(){light=null;cancelAnimationFrame(lineFrame);lineFrame=0;const layer=lightLayer();if(layer)layer.innerHTML="";}
  function dress(){
    const layer=lightLayer();if(!layer||!light)return;
    layer.innerHTML=flows.map((r,i)=>{
      const c=colorOf(r.c),hot=`color-mix(in srgb,${c} 22%,#fff)`,stop=(at,color,o)=>`<stop offset="${at}" style="stop-color:${color};stop-opacity:${o}"/>`;
      return `<linearGradient id="i-run-${i}" gradientUnits="userSpaceOnUse" x1="-1" x2="0" y1="0" y2="0">${stop(0,c,0)+stop(.5,`color-mix(in srgb,${c} 65%,#fff)`,.45)+stop(.82,hot,1)+stop(1,hot,0)}</linearGradient>`
        +`<g opacity="0">${[[9,.06],[5,.1],[2.4,.16],[.5,1]].map(([wide,o])=>`<path d="${r.d}" stroke="url(#i-run-${i})" stroke-width="${(r.w+wide).toFixed(2)}" stroke-opacity="${o}"/>`).join("")}</g>`;
    }).join("");
  }
  // Nothing moves unless asked: once on opening or a click, and while the pointer rests on the panel.
  function pulse(times=1,wait=0){
    quiet();
    if(still()||document.hidden||!lightLayer()||!flows.length||typeof requestAnimationFrame!=="function")return;
    light={t0:performance.now()+wait,times};dress();lineFrame=requestAnimationFrame(lineStep);
  }
  function lineStep(t){
    lineFrame=0;
    if(!light||!root?.isConnected)return;
    let left=false;
    $$("linearGradient",lightLayer()).forEach((e,i)=>{
      const x=(t-light.t0-i*LIGHT_GAP)/LIGHT_MS,on=x>=0&&x<light.times,f=x-Math.floor(x);
      if(x<light.times)left=true;
      const at=on?span[0]+(f*f*(3-2*f)*.6+f*.4)*(span[1]-span[0]+TAIL):-1;
      e.setAttribute("x1",(at-TAIL).toFixed(1));e.setAttribute("x2",at.toFixed(1));
      // It fades in as it leaves the model and out as it reaches the work.
      e.nextElementSibling.setAttribute("opacity",on?Math.min(1,f*3.5,(1-f)*5).toFixed(2):"0");
    });
    if(left)lineFrame=requestAnimationFrame(lineStep);else quiet();
  }
  // Leaving lets the light already on its way arrive.
  function settle(){if(light)light.times=Math.max(1,Math.ceil((performance.now()-light.t0)/LIGHT_MS));}
  function watch(on){if(on===hoverWork)return;hoverWork=on;if(on)pulse(Infinity);else settle();}

  // ---- history off or starting: day bars stay, chats say how to get them, models show totals only
  function chatsOff(){
    const starting=view.mode==="starting";
    const html=starting?'<div class="i-offer"><p>Reading history. Your chats appear when it is done.</p></div>'
      :view.mode==="unavailable"?'<div class="i-offer"><p>Usage history is unavailable right now.</p></div>'
      :'<div class="i-offer"><p>Usage history adds your chats, what they worked on and when.</p><button type="button" class="i-button" data-dashboard-action="reset-settings-manage">Turn on usage history</button></div>';
    return {title:"Chats",cols:1,html,say:()=>"",paint:()=>""};
  }
  function modelsOff(){
    const list=(M().modelTotals||[]).map(m=>({name:m.name,provider:m.provider,v:cost?m.usd:m.t,partial:m.partial})).filter(m=>m.v==null||m.v>0).sort((a,b)=>(b.v||0)-(a.v||0));
    const max=Math.max(...list.map(m=>m.v||0),1e-9);
    const html=`<div class="sc" data-sc="models" style="height:${VIEW+20}px"${list.length>CAP?' tabindex="0" role="group" aria-label="Models"':""}><div class="i-totals">${list.map(m=>`<div><span style="color:${textOf(m.provider)}">${esc(m.name)}</span><i><u style="width:${(m.v||0)/max*100}%;--c:${colorOf(m.provider)}"></u></i><b>${m.v==null?"unpriced":(cost&&m.partial?"at least ":"")+fmt(m.v)}</b></div>`).join("")}</div></div>`;
    return {title:"Models",cols:1,html,say:()=>"",paint:()=>""};
  }

  // ---- hero line
  // What is missing from the history, two causes to a line. A provider that is not collected has its own note.
  const historyTip=list=>{
    const all=list.slice(1),kept=all.length>2?all.filter(c=>!c.endsWith(" not collected")):all;
    if(!kept.length)return ["Read up to this time"];
    const short=kept.map(c=>c.replace(/records? left out/,"left out").replace("read failure","read error"));
    if(short.length<3)return short.length<2?["Not counted exactly",short[0]]:short;
    // The longest cause has a line to itself.
    const long=short.reduce((a,c)=>c.length>a.length?c:a);
    return [long,short.filter(c=>c!==long).join(", ")];
  };
  // A note's tooltip is the short form; a screen reader is told the whole of it.
  const noteHTML=n=>{
    const lines=n.tip?historyTip(n.tip):n.short,full=n.tip?n.tip.join(", "):n.title;
    const hint=lines?` tabindex="0" data-tip="${esc(lines.filter(Boolean).join("\n"))}"`:"",said=full?`<span class="sr-only">. ${esc(full)}</span>`:"";
    if(n.fail)return `<span class="dash-fail"${hint}>${esc(n.text)}${said}</span>${n.detail?`<span class="dash-fail-time">${esc(n.detail)}</span>`:""}`;
    return lines?`<span class="i-hist"${hint}>${esc(n.text)}${said}</span>`:esc(n.text)+said;
  };
  const note=()=>view.notes.length?`<span class="i-note">${view.notes.map(noteHTML).join(", ")}</span>`:"";
  function planHTML(){
    if(!cost||view.mode!=="full")return "";
    const month=C.planMultiple(M(),view.prices);
    if(month){
      const {times,atLeast,only}=month,plans=only?`your ${only.map(esc).join(" and ")} plan${only.length>1?"s":""}`:narrow?"your plans":"what your plans cost",least=atLeast?"at least ":"",round=atLeast?Math.floor:Math.round;
      if(times<1){const part=atLeast?Math.floor(times*100)/100:times;return part||!atLeast?`<span class="xp">${least}<b>${C.pct(part)}</b> of ${plans}</span>`:"";}
      return `<span class="xp">${least}<b>${round(times).toLocaleString("en-US")}×</b> ${plans}</span>`;
    }
    const m=M();
    if(m.range!=="30d"||!m.coverage)return "";
    const need=[...new Set(facts.filter(f=>f.t>0).map(f=>f.p))].find(p=>PROVIDERS.includes(p)&&!view.prices[p]);
    return need?`<span class="xp"><button type="button" class="i-link" data-dashboard-action="set-plan" data-dashboard-plan-provider="${esc(need)}">Set plan price</button></span>`:"";
  }
  // What the total is, said as carefully as the data allows.
  function unit(rows){
    if(!cost)return "tokens";
    const t=C.totals(rows,true);
    if(t.missing)return narrow?"priced part":"at API prices, priced part only";
    if(t.atLeast)return "at API prices, or more";
    return t.incomplete?"at API prices, incomplete":"at API prices";
  }
  // Whose window the total covers, beside it. One provider is named.
  function windowSaid(){
    if(!M().window)return "";
    const names=[...C.counted(view.wins).keys()];
    return `, ${names.length===1?esc(names[0])+"'s":"each one's"} current ${view.range==="5h"?"5 hours":"week"}`;
  }
  // One line per provider: how full its limit is, how long it lasts and since when it is counted.
  const winLine=e=>C.limitLine(e,Date.now(),clockPref()==="24"),winKey=wins=>JSON.stringify((wins||[]).map(e=>[e.name,e.state,e.countedFrom]));
  const winHTML=()=>view.wins?.length?`<div class="i-win">${view.wins.map(e=>{const l=winLine(e);return `<p><b style="color:${textOf(e.name)}">${esc(e.name)}</b><em class="${l.tone}">${esc(l.text)}</em>${l.from?`<span>counted from ${esc(l.from)}</span>`:""}</p>`;}).join("")}</div>`:"";
  // New readings change the words where they stand. Another state or counted hour is a new drawing (render).
  function lines(wins){
    if(!view?.wins||!drawn||winKey(wins)!==winKey(view.wins))return;
    view.wins=wins;
    const rows=root?$$(".i-win em",root):[];
    wins.forEach((e,i)=>{
      const row=rows[i],l=row&&winLine(e);if(!l)return;
      if(row.textContent!==l.text){row.textContent=l.text;row.className=l.tone;}
      // After midnight "10 PM" needs its weekday.
      const from=l.from&&row.nextElementSibling,said=`counted from ${l.from}`;
      if(from&&from.textContent!==said)from.textContent=said;
    });
  }
  // Over a column that begins before a provider is counted: since when it is.
  const countedSaid=i=>{const d=M().window&&bucketDate(i);return d?view.wins.filter(e=>e.countedFrom>+d).map(e=>`${e.name} counted from ${C.fromText(e,Date.now(),clockPref()==="24")}`).join(", "):"";};
  // How this month compares with the 30 days before, and why when one reason is most of it.
  function changeHTML(){
    const c=shows("change")?C.change(M(),cost):null;if(!c)return "";
    const by=Math.round(Math.abs(c.by)*100),fell=c.by<0,units=cost&&c.tokens;
    const said=by?`${fell?"down":"up"} <b>${by.toLocaleString("en-US")}%</b>${units?narrow?" tokens":" in tokens":""}`:"level with before";
    const tip=`30 days before: ${c.tokens?C.tokens(c.was)+" tokens":C.usd(c.was)}\n${units?"tokens, as some use has no full price":c.tokens?"tokens of every shown provider":"both periods use today's prices"}`;
    return `<span class="chg" tabindex="0" data-i="change" data-tip="${esc(tip)}">, ${said}${c.cause&&by&&!narrow?`<span class="why">, mostly ${c.cause}</span>`:""}</span>`;
  }
  // The notes beside the total come first: the reason goes when they don't fit, then the change.
  function fitChange(hl){
    if(narrow||!$(".chg",hl))return;
    const tight=()=>[hl,...$$(".i-note",hl)].some(e=>e.scrollWidth>e.clientWidth+1);
    for(const q of [".why",".chg"]){if(!tight())return;$(q,hl)?.remove();}
  }
  function count(to,plus){
    const from=shown;
    // A redraw part way through a count keeps counting into the new figure.
    if(countFrame&&from===to)return;
    cancelAnimationFrame(countFrame);countFrame=0;shown=to;
    const first=$(".i-hl>b",root);
    if(still()||play||from===to||!first)return;
    const t0=performance.now();
    const f=t=>{countFrame=0;const b=root&&$(".i-hl>b",root);if(!b)return;const x=Math.max(0,Math.min(1,(t-t0)/420)),e=1-(1-x)**3;b.textContent=fmt(from+(to-from)*e)+plus;if(x<1)countFrame=requestAnimationFrame(f);};
    first.textContent=fmt(from)+plus;countFrame=requestAnimationFrame(f);
  }

  // A section too narrow for its label says less, then nothing: hover and the head still name it.
  function fit(){
    const items=$$(".i-px div",root);
    for(const e of items){
      e.className=e.classList.contains("no")?"no":"";
      for(const cut of ["cut1","cutn","cut2","cut3"]){if(e.firstElementChild.offsetWidth<=e.clientWidth+.5)break;e.classList.add(cut);}
    }
    // Output is usually a sliver: its label runs on over the next bar when that bar's own label leaves room.
    const [out,next,last]=items,free=e=>e.clientWidth-e.firstElementChild.offsetWidth;
    // New input keeps its whole name where the labels beside it leave room for the overhang.
    if(next?.classList.contains("cutn")&&!next.classList.contains("cut2")){
      next.classList.remove("cutn");
      if(-free(next)/2+5>Math.min(free(out),free(last))/2)next.classList.add("cutn");
    }
    // "of cost" may run on over the next bar the same way.
    if(cost&&out?.classList.contains("cut1")&&!out.classList.contains("cutn")&&!next.classList.contains("cut2")){
      out.classList.remove("cut1");out.classList.add("over");
      if(free(out)+free(next)>=7)next.classList.add("end");else{out.classList.remove("over");out.classList.add("cut1");}
    }
    if(!out?.classList.contains("cut2")||next.classList.contains("cut2"))return;
    const cut=out.className;
    out.classList.remove("cut2","cut3");out.classList.add("over");
    if(out.firstElementChild.offsetWidth+10<=out.clientWidth+next.clientWidth-next.firstElementChild.offsetWidth)next.classList.add("end");
    else out.className=cut;
  }
  // Every figure follows the selections together.
  const groupsOf=sels=>{const m=new Map();sels.forEach((p,i)=>{const d=C.dim(p);if(!m.has(d))m.set(d,[]);m.get(d).push([p,i]);});return [...m.values()];};
  // In plain words: "or" within one dimension, "only" before each further one. While replaying there is nothing to remove.
  const chosen=()=>groupsOf(pins).map(g=>g.map(([p,i])=>play?`<span>${esc(label(p))}</span>`:`<button type="button" class="i-chip" data-i="drop" data-drop="${i}" aria-label="Remove ${esc(label(p))}"><span>${esc(label(p))}</span></button>`).join("<em>or</em>")).join("<em>only</em>");
  // What a part's tooltip adds: how much of the output was thinking, and what coming back after a break cost.
  // full: the whole of it, for a screen reader.
  function partSaid(i,full=false){
    const g=narrowedBy(pins.filter(p=>kindOfSel(p)!=="x")),mine=facts.filter(f=>g(f)>0);
    if(i===0){
      const think=C.thinking(mine);if(think==null)return "";
      const said=mine.reduce((a,f)=>a+f.thinkOf,0),out=mine.reduce((a,f)=>a+(f.tok?f.tok[0]:0),0);
      return `${C.pct(think)} thinking${said<out*.995?`, known for ${C.pct(said/out)}${full?" of the output":""}`:""}`;
    }
    const b=M().breaks;if(i!==1||!b)return "";
    const rows=b.rows.filter(f=>g(f)>0),known=rows.filter(f=>!cost||f.usd!=null),v=known.reduce((a,f)=>a+value(f)*g(f),0),share=b.requests?b.tracked/b.requests:0,times=rows.reduce((a,f)=>a+f.n,0);
    // A model with only a base price makes its breaks a floor as well. Until most requests carry the count, so is the figure.
    const base=cost&&rows.some(r=>facts.some(f=>f.m===r.m&&f.flags&2)),plus=share<.8||known.length<rows.length||base;
    return v>0?`${fmt(v)}${plus?"+":""} after breaks over ${full?`1 hour, old text re-sent ${times.toLocaleString("en-US")} ${times===1?"time":"times"}, Claude only${M().window?"":`, ${C.pct(share)} checked`}`:"1h"}`:"";
  }
  // New words for a note keep the focus that was on it.
  function rewrite(el,html){
    const key=el.contains?.(document.activeElement)&&document.activeElement.dataset.i;
    el.innerHTML=html;if(key)$(`[data-i="${key}"]`,el)?.focus();
  }
  function paint(){
    if(!root||!panels.days)return;
    const kept=pins.length>0,one=pins.length===1?pins[0]:null,w=narrowedBy(pins),g=kept?f=>value(f)*w(f):value,lit=C.group(facts,f=>f.p,g),base=C.group(facts,f=>f.p,value),v=C.sum(lit);
    root.classList.toggle("sel",kept);root.classList.toggle("kept",kept);
    const heads={};
    for(const id in panels){const head=panels[id].paint(g,kept);heads[id]=one&&one!==LIMITS&&OWN[kindOfSel(one)]===id?place(one,id):head;}
    const due=!play||performance.now()-headAt>240;if(due)headAt=performance.now();
    if(due)for(const id in heads){panels[id].a=heads[id];head(id);}
    $$(".i-sp i",root).forEach((e,i)=>{$("u",e).style.width=(lit.get(providers[i])||0)/(base.get(providers[i])||1)*100+"%";});
    // Rows left by everything but the parts: a part of an answer picks no rows of its own.
    const whole=narrowedBy(pins.filter(p=>kindOfSel(p)!=="x")),mine=facts.filter(f=>whole(f)>0);
    if(view.mode==="full"){
      const part=PART.map((_,i)=>mine.reduce((a,f)=>a+value(f)*whole(f)*C.weight("x:"+i,cost)(f),0));
      const xs=pins.filter(p=>kindOfSel(p)==="x").map(arg),litPart=part.map((p,i)=>!xs.length||xs.includes(String(i))?p:0);
      $$(".i-sp2 i",root).forEach((e,i)=>{$("u",e).style.width=(partBase[i]?litPart[i]/partBase[i]*100:0)+"%";});
      C.r100(part).forEach((p,i)=>{$$(".i-px b",root)[i].textContent=p+"%";});fit();
      $$(".i-px div",root).forEach((e,i)=>e.classList.toggle("no",!litPart[i]));
    }
    $$(".i-px [data-s]",root).forEach((e,i)=>e.setAttribute("aria-label",[PART[i],partSaid(i,true)].filter(Boolean).join(", ")));
    const me=new Set(pins);
    for(const p of pins){
      if(p[0]==="r"||p[0]==="e"){const[m,k]=arg(p).split("|");me.add("m:"+m);me.add((p[0]==="r"?"k:":"y:")+k);}
      if(p===LIMITS)for(const i of view.limits.keys())me.add("b:"+i);
    }
    $$("[data-s]",root).forEach(e=>e.classList.toggle("me",me.has(e.dataset.s)));
    const shownValues=providers.map(p=>lit.get(p)||0),both=providers.length===2&&cost&&shownValues.every(x=>x>=10);
    $$(".i-pv b",root).forEach((e,i)=>{const p=providers[i],rows=mine.filter(f=>f.p===p);e.textContent=unpriced(rows)?"unpriced":!shownValues[i]?"none":i&&both?C.usd(Math.round(v)-Math.round(shownValues[0])):fmt(shownValues[i]);});
    const hl=$(".i-hl",root);
    const left=kept?facts.filter(f=>w(f)>0):facts,empty=kept&&!left.length,unknown=kept&&unpriced(left),more=!empty&&!unknown&&floor(mine);
    const part=kept&&more?`<span class="i-part">${esc(unit(mine))}</span>`:"",share=empty?"":`<span class="share">${C.pct(total?v/total:0)}</span>`;
    const name=kept?`<span class="nm">${chosen()}</span>`:"";
    const clear=kept&&!play?'<button type="button" class="i-clear" data-i="all">Clear</button>':"";
    const tail=kept
      // A narrow line has no room for the names beside the total, so they and the note go under it.
      ?`${share}${narrow?`<span class="i-sel">${name}${part}</span>`:part+name}${clear}`
      :`<span class="i-unit">${esc(unit(facts))}${windowSaid()}${changeHTML()}</span>${note()}${planHTML()}`;
    hl.innerHTML=`<b>${empty?"No match":unknown?"unpriced":fmt(v)+(more?"+":"")}</b>`+(empty?'<span>No usage has all of these</span>':"")+tail;
    if(!kept)fitChange(hl);
    if(empty){cancelAnimationFrame(countFrame);countFrame=0;shown=0;}else if(!unknown)count(v,more?"+":"");
    // What the pointer is on may be gone, or a price may have nothing left to say.
    if(hovered)hovered.isConnected&&(hovered.dataset.s!=null||hovered.dataset.tip!=null)?tipShow():over(null);
    // With nothing left by the selections there is nothing to replay.
    if(!play)replayButton();
  }
  // A kept item's value is already in the total, so its own panel says where it ranks.
  function place(s,id){
    const t=kindOfSel(s),key={b:f=>f.i,c:f=>f.c,s:f=>f.i+"_"+f.q,q:f=>f.q}[t],ranked=C.rank(C.group(facts,key,value));
    const n=ranked.findIndex(x=>String(x[0])===arg(s))+1;
    if(!n)return "";
    const suffix=n%100>10&&n%100<14?"th":["th","st","nd","rd"][n%10]||"th",what={b:M().hourly?" hour":" day",s:" part of a day",c:" chat",q:" part of the day"}[t],word="sq".includes(t)?"busiest":"biggest";
    const lead=n===1?`<b>${word[0].toUpperCase()+word.slice(1)}</b>`:`<b>${n}${suffix}</b> ${word}`;
    const extra=panels[id].say?.(s)||"";
    return lead+what+(t==="c"&&!narrow?"":extra);
  }
  const head=(id,html)=>{const a=panels[id]?.el&&$(".i-a",panels[id].el);if(a)rewrite(a,html??panels[id].a??"");};
  // The pointer or keyboard preview of one item: its own figures in one small tooltip. Nothing else changes.
  let tipAt=null;
  function tipHTML(item){
    const s=item.dataset.s,o=own(s),{money,more}=figure(o),known=money!=="unpriced"&&money!=="none",part=kindOfSel(s)==="x";
    const extra=(panels[item.closest(".i-p")?.dataset.id]?.say?.(s,true)||"").replace(/^, /,"");
    // A count already beside the row is not said again, and a part of an answer shows its own share.
    const agents=item.classList.contains("rs")||$(".ct",item)?.textContent?"":agentsOf(s,o);
    const said=part?partSaid(+arg(s)):"",name=label(s),figureText=money+(more?"+":""),facts=said?[esc(said)]:[more?"partly priced":"",kindOfSel(s)==="b"?esc(countedSaid(+arg(s))):"",known&&!part?`${C.pct(total?o.v/total:0)} of total`:"",narrow&&kindOfSel(s)==="k"?extra:"",part?PART_FACT[+arg(s)]+($(".sh,.brk",item)?", drawn short":""):"",agents,extra].filter((x,i,all)=>x&&all.indexOf(x)===i).slice(0,2);
    // A tooltip that only says what the item already shows is left out.
    if(!facts.length&&item.textContent.includes(name)&&item.textContent.includes(figureText))return "";
    return tipMarkup(name,figureText,facts);
  }
  function tipShow(){
    const tip=root&&$(".i-tip",root);if(!tip||!hovered)return;
    tip.innerHTML=hovered.dataset.tip!=null?textTip(hovered.dataset.tip):tipHTML(hovered);tip.hidden=!tip.innerHTML;tipPlace();
  }
  // Above the item, else below it, else beside it, so it never covers what it names or leaves the page. A line in
  // the flow spans half the panel, so there it goes by the pointer.
  function tipPlace(){
    const tip=root&&$(".i-tip",root);if(!tip||tip.hidden||!hovered)return;
    const page=root.getBoundingClientRect(),scale=root.offsetWidth?page.width/root.offsetWidth:1,box=hovered.getBoundingClientRect();
    const line=tipAt&&/^[re]:/.test(hovered.dataset.s||""),x=((tipAt?tipAt.x:box.left+box.width/2)-page.left)/scale;
    const top=((line?tipAt.y:box.top)-page.top)/scale,bottom=((line?tipAt.y+12:box.bottom)-page.top)/scale;
    const w=tip.offsetWidth,h=tip.offsetHeight,min=(host.scrollTop||0)-root.offsetTop;
    let left=x-w/2,y=top-h-6;
    if(y<Math.max(0,min)){
      y=bottom+6;
      if(y+h>root.offsetHeight){
        const right=(box.right-page.left)/scale+6;
        left=right+w<=root.offsetWidth?right:(box.left-page.left)/scale-w-6;y=Math.min(root.offsetHeight-h,top);
      }
    }
    tip.style.left=Math.max(0,Math.min(root.offsetWidth-w,left))+"px";
    tip.style.top=Math.max(0,y)+"px";
  }
  function over(el,at=null){
    tipAt=at;
    if(el===hovered){tipPlace();return;}
    hovered=el;
    if(el)tipShow();else{const tip=root&&$(".i-tip",root);if(tip)tip.hidden=true;}
  }
  // A list was scrolled: its fade goes at the end, and the lines follow their rows.
  function scrolled(box){
    box.classList.toggle("end",box.scrollTop+box.clientHeight>=box.scrollHeight-2);
    if(box.dataset.sc==="flow")panels.work?.follow?.(box);
  }
  // Bring a focused row into view, clear of the fade. A line is shown by its model's row.
  function reveal(el){
    const box=el.closest(".sc"),scale=root.offsetWidth?root.getBoundingClientRect().width/root.offsetWidth:1,t=kindOfSel(el.dataset.s);
    const off=(view,e,pad)=>{const a=view.getBoundingClientRect(),b=e.getBoundingClientRect();return (b.top<a.top?b.top-a.top-3:Math.max(0,b.bottom+pad*scale-a.bottom))/scale;};
    if(box){
      const row=t==="r"||t==="e"?$$(".lb",box).find(e=>e.dataset.s==="m:"+arg(el.dataset.s).split("|")[0])||el:el,speed=box.dataset.sc==="flow"?panels.work.speed(t,box):1,by=off(box,row,15);
      if(by&&speed){box.scrollTop+=by/speed;scrolled(box);ours=[box,box.scrollTop];}
    }
    const by=t==="r"||t==="e"?0:off(host,el,4);if(by)host.scrollTop+=by;
  }
  function roving(el){
    $$("[data-s]:not(.rs)",el).forEach((e,i)=>{e.setAttribute("tabindex",i?"-1":"0");e.setAttribute("role","button");e.setAttribute("aria-label",label(e.dataset.s));});
  }

  // ---- motion
  // An opening lasts under INTRO_MS; new data landing inside it picks it up where it was.
  const INTRO_MS=2500,clockNow=()=>typeof performance==="object"?performance.now():0;
  let intro=null,entered=0;
  const animate=(e,from,duration,delay,origin)=>{if(origin)e.style.transformOrigin=origin;const a=e.animate?.([from,{}],{duration,delay,easing:EO,fill:"backwards"});if(a&&entered)a.currentTime=entered;};
  function enter(open,elapsed=0){
    if(still()||!root)return;
    entered=elapsed;
    const k=open?1:.55,at=id=>open?Object.keys(panels).indexOf(id)*55+90:0,all=(id,q,f)=>panels[id]?.el&&$$(q,panels[id].el).forEach(f),n=M().buckets.length;
    if(open)$$(".i-p",root).forEach((e,i)=>animate(e,{opacity:0,transform:"translateY(18px) scale(.975)"},520,i*55,"50% 100%"));
    all("days","[data-b]",(e,i)=>animate(e,{transform:"scaleY(0)"},560*k,at("days")+i*9*k,"50% 100%"));
    all("days",".lm",(e,i)=>animate(e,{opacity:0,transform:"translateY(-7px)"},260,at("days")+(520+i*45)*k));
    all("days","[data-c]",(e,i)=>animate(e,{opacity:0,transform:"scale(.3)"},300,at("days")+(200+(i%n)*18*(30/n)+Math.floor(i/n)*50)*k,"50% 50%"));
    $$(".i-sp u,.i-sp2 u",root).forEach((e,i)=>animate(e,{clipPath:"inset(0 100% 0 0)"},620*k,i*50*k));
    all("chats",".li>u i:not(.gh)",(e,i)=>animate(e,{clipPath:"inset(0 100% 0 0)"},(i%2?320:360)*k,at("chats")+(Math.floor(i/2)*60+(i%2?200:0))*k));
    all("work",".rb",(e,i)=>animate(e,{clipPath:"inset(-4px 100% -4px 0)"},760*k,at("work")+i*35*k));
    all("work",".rs b",(e,i)=>animate(e,{opacity:0},360*k,at("work")+(620+i*25)*k));
  }

  // Replay: the page fills in hour by hour, as if every hour up to now were picked too. The selections stay on
  // and set the time it covers.
  const chosenFacts=()=>{const w=narrowedBy(play?kept:pins);return facts.filter(f=>w(f)>0);};
  const replayable=()=>Boolean(view&&view.mode==="full"&&facts.length&&total&&!still()&&chosenFacts().length);
  const PLAY='<svg width="10" height="10" viewBox="0 0 10 10" fill="currentColor" aria-hidden="true"><path d="M2 .8v8.4a.6.6 0 0 0 .9.5l6.6-4.2a.6.6 0 0 0 0-1L2.9.3A.6.6 0 0 0 2 .8z"/></svg>';
  const STOP='<svg width="10" height="10" viewBox="0 0 10 10" fill="currentColor" aria-hidden="true"><rect x="1" y="1" width="8" height="8" rx="1.5"/></svg>';
  function replayButton(){
    const controls=document.querySelector?.(".dashboard-controls");
    let button=document.getElementById?.("dashboard-replay");
    if(!button&&controls&&document.createElement){
      button=document.createElement("button");button.type="button";button.id="dashboard-replay";
      button.addEventListener("click",()=>{if(play)stop();else replay();});
      controls.insertBefore(button,controls.firstChild);
    }
    if(!button)return;
    button.hidden=!replayable();
    const on=String(Boolean(play));
    if(button.dataset.on!==on){
      button.dataset.on=on;button.innerHTML=(play?STOP:PLAY)+`<span>${play?"Stop":"Replay"}</span>`;
      // A narrow header hides the word, so the tooltip says it there.
      button.dataset.tip=play?"Stop":"Replay";button.dataset.tipIcon="";button.setAttribute?.("aria-label",play?"Stop replay":"Replay this period");
    }
  }
  function stop(){
    if(!play)return;
    cancelAnimationFrame(play);play=0;root?.classList.remove("play");pins=kept;kept=[];
    // Hidden while the next range loads: there is nothing to paint yet.
    if(!M()){replayButton();return;}
    const w=narrowedBy(pins);shown=facts.reduce((a,f)=>a+value(f)*w(f),0);paint();replayButton();
  }
  function replay(){
    if(!replayable())return;
    const ends=rows=>rows.reduce(([a,b],f)=>[Math.min(a,f.at),Math.max(b,f.at)],[Infinity,-Infinity]);
    const mine=chosenFacts(),[start,end]=ends(facts),[first,last]=ends(mine),all={"30d":7000,"7d":5000,"24h":3500,"5h":2500,week:5000}[M().range];
    // Picked days or parts of days play one after another, without the time between them.
    const picked=pins.some(p=>C.dim(p)==="b"||C.dim(p)==="q")?[...new Set(mine.map(f=>f.at))].sort((a,b)=>a-b):null;
    const hours=picked?picked.length:(last-first)/3600+1,ms=Math.max(Math.min(2500,all),all*hours/((end-start)/3600+1));
    let t0=0,was=null;root.classList.add("play");
    const frame=t=>{
      t0=t0||t;const x=(t-t0)/ms;
      if(x>=1){stop();return;}
      play=requestAnimationFrame(frame);
      const step=Math.floor(hours*Math.max(0,x)),hour=picked?picked[step]:first+step*3600;
      if(hour!==was){was=hour;pins=[...kept,"t:"+hour];paint();}
    };
    kept=pins;over(null);play=requestAnimationFrame(frame);replayButton();
  }

  // ---- light: rests on the widest panel, follows the pointer, and stops drawing once it has settled
  function lightStep(t){
    lightFrame=0;
    if(!root?.isConnected)return;
    const dt=Math.min(.05,(t-lightLast)/1000)||.016,f=1-Math.exp(-dt*6.5);lightLast=t;
    let moving=false;
    const scale=host.offsetWidth?host.getBoundingClientRect().width/host.offsetWidth:1;
    for(const s of lights){
      const box=s.el.getBoundingClientRect(),rest=s.el.dataset.id==="work";
      let x=box.width*.5,y=box.height,a=rest?.7:0;
      const near=p=>[Math.max(box.left,Math.min(p.x,box.right)),Math.max(box.top,Math.min(p.y,box.bottom))];
      if(pointer&&!still()){const[cx,cy]=near(pointer),k=Math.exp(-Math.hypot(pointer.x-cx,pointer.y-cy)/45);if(k>.2||!rest){x=cx-box.left;y=cy-box.top;a=k;}}
      if(wave&&!still()){const[cx,cy]=near(wave),q=t-wave.t-Math.hypot(wave.x-cx,wave.y-cy)*.9;if(q>0&&q<260){x=cx-box.left;y=cy-box.top;a=Math.max(a,.85);}if(q<260)moving=true;}
      x/=scale;y/=scale;
      if(still()||s.x===null||s.a<.02){s.x=x;s.y=y;}
      s.x+=(x-s.x)*f;s.y+=(y-s.y)*f;s.a=still()?a:s.a+(a-s.a)*f;
      if(Math.abs(x-s.x)>.5||Math.abs(y-s.y)>.5||Math.abs(a-s.a)>.004)moving=true;
      s.el.style.setProperty("--x",s.x.toFixed(1)+"px");s.el.style.setProperty("--y",s.y.toFixed(1)+"px");s.el.style.setProperty("--al",s.a.toFixed(3));
    }
    if(!moving){wave=null;return;}
    wakeLight();
  }
  function wakeLight(){if(!lightFrame&&root&&typeof requestAnimationFrame==="function")lightFrame=requestAnimationFrame(lightStep);}

  // ---- input
  const relight=()=>pulse(hoverWork?Infinity:1);
  function pick(s,target){
    if(!pins.includes(s)&&!valid(s))return;
    pins=C.toggle(pins,s);remember();
    const box=target?.getBoundingClientRect?.();
    if(box)wave={t:performance.now(),x:box.left+box.width/2,y:box.top+box.height/2};
    const lost=target&&target===document.activeElement;
    paint();wakeLight();relight();
    // The limit note is replaced by its figures, so the focus moves on to the chip.
    if(lost&&!target.isConnected&&(s===LIMITS||!root.contains(document.activeElement)))$(".i-chip",root)?.focus();
  }
  // A kept day stays the same day when the data moves under it. An hour never turns into a day, nor a day into an hour.
  function remember(){hourlyPins=M().hourly;stamps=new Map(pins.filter(p=>C.dim(p)==="b").map(p=>[p,bucketDate(parseInt(arg(p),10))?.getTime()]));}
  // After new data, a selection stays unless its item has gone.
  function restorePins(){
    pins=pins.flatMap(p=>{
      const t=kindOfSel(p);let s=p;
      if(t==="t")return [];
      if(p===LIMITS)return !M().hourly&&view.limits.size&&shows("limits")&&valid(p)?[p]:[];
      if(["y","e"].includes(t)&&viewNow()==="work")return [];
      if(t==="b"||t==="s"){
        const i=hourlyPins!==M().hourly?-1:M().buckets.findIndex(b=>b.date.getTime()===stamps.get(p));
        if(i<0)return [];
        s=t==="b"?"b:"+i:`s:${i}_${arg(p).split("_")[1]}`;
      }
      return (M().hourly&&(t==="s"||t==="q"))||(view.mode!=="full"&&t!=="b"&&t!=="p")||!valid(s)?[]:[s];
    });
    remember();
  }
  const clearPins=()=>{pins=[];stamps=new Map();paint();relight();};
  function drop(i,button){
    const focused=button===document.activeElement;
    pins=pins.filter((_,j)=>j!==i);remember();paint();relight();
    if(focused)($(".i-chip",root)||$("[data-s][tabindex='0']",root))?.focus();
  }
  function bind(el){
    el.addEventListener("click",event=>{
      if(!root||!panels.days)return;
      const all=event.target.closest("[data-i=all]"),chip=event.target.closest("[data-i=drop]");
      const item=event.target.closest("[data-s]"),other=event.target.closest("button"),note=event.target.closest("[data-pick]");
      if(play){stop();if(all||(!other&&!item&&!note))return;}
      if(all){clearPins();return;}
      if(chip){drop(+chip.dataset.drop,chip);return;}
      if(other?.dataset.i?.startsWith("view-")){show(other.dataset.i.slice(5));return;}
      if(other)return;
      if(note){pick(note.dataset.pick,note);return;}
      if(drag===2){drag=0;return;}
      if(item){const s=event.pointerType==="touch"&&item.dataset.s[0]==="s"?"b:"+parseInt(arg(item.dataset.s),10):item.dataset.s;pick(s,item);}
      else if(pins.length&&!event.target.closest(".i-hl"))clearPins();
    });
    el.addEventListener("pointerdown",event=>{drag=event.pointerType==="touch"&&event.target.closest("[data-id=days] svg")?1:0;downX=event.clientX;});
    // Dragging a finger across the days scrubs through them.
    el.addEventListener("pointermove",event=>{
      if(!drag||event.pointerType!=="touch"||play||(drag===1&&Math.abs(event.clientX-downX)<8))return;
      drag=2;
      const box=$("[data-id=days] svg",root).getBoundingClientRect(),n=M().buckets.length,left=62*(box.width/panels.days.el.querySelector("svg").width.baseVal.value);
      const s="b:"+Math.max(0,Math.min(n-1,Math.floor((event.clientX-box.left-left)/(box.width-left)*n)));
      // Scrubbing swaps the chosen time and leaves the other selections.
      if(!pins.includes(s)&&valid(s)){pins=[...pins.filter(p=>C.dim(p)!=="b"),s];remember();paint();}
    });
    el.addEventListener("pointerover",event=>{if(event.pointerType!=="touch"&&root){over(play?null:event.target.closest("[data-s],[data-tip]"),event.clientX==null?null:{x:event.clientX,y:event.clientY});watch(Boolean(event.target.closest("[data-id=work]")));}});
    el.addEventListener("pointermove",event=>{if(hovered&&event.pointerType!=="touch"){tipAt={x:event.clientX,y:event.clientY};tipPlace();}});
    el.addEventListener("pointerleave",()=>{if(root){over(null);watch(false);}});
    // Scrolling moves the item away from its tooltip; the browser reports what is under the pointer afterwards.
    host.addEventListener?.("scroll",()=>{if(hovered)over(null);},{passive:true});
    document.addEventListener?.("visibilitychange",()=>{if(document.hidden&&panels.days)rest();});
    el.addEventListener("focusin",event=>{if(root&&event.target.matches?.("[data-s]:focus-visible,[data-tip]:focus-visible")){if(event.target.dataset.s)reveal(event.target);over(event.target);}});
    el.addEventListener("focusout",()=>{if(root)over(null);});
    el.addEventListener("keydown",event=>{
      const item=event.target.closest("[data-s]"),note=event.target.closest("[data-pick]");
      if(note&&panels.days&&(event.key==="Enter"||event.key===" ")){event.preventDefault();event.stopPropagation();pick(note.dataset.pick,note);return;}
      if(!item||!panels.days)return;
      if(event.key==="Enter"||event.key===" "){event.preventDefault();event.stopPropagation();pick(item.dataset.s,item);return;}
      const group=item.closest(".i-p,.i-hero"),list=$$("[data-s]:not(.rs)",group),i=list.indexOf(item),up=panels[group.dataset.id]?.cols||1;
      const step={ArrowRight:1,ArrowLeft:-1,ArrowDown:up,ArrowUp:-up}[event.key];
      if(!step)return;
      event.preventDefault();event.stopPropagation();
      const next=list[i+step];
      if(next){item.setAttribute("tabindex","-1");next.setAttribute("tabindex","0");next.focus({preventScroll:true});}
    });
    const follow=document.getElementById?.("dashboard-view")||el;
    follow.addEventListener("pointermove",event=>{if(still()||event.pointerType==="touch")return;pointer={x:event.clientX,y:event.clientY};wakeLight();});
    follow.addEventListener("pointerleave",()=>{pointer=null;wakeLight();});
    // Escape clears a selection or ends a replay first; with neither, it is left for the window to close.
    window.addEventListener("keydown",event=>{
      if(event.key!=="Escape"||!el.getClientRects?.().length||!panels.days||(!play&&!pins.length))return;
      event.preventDefault();event.stopPropagation();
      if(play)stop();else clearPins();
    },true);
    if(typeof ResizeObserver==="function"){
      observer=new ResizeObserver(()=>{if(view&&el.clientWidth&&(waiting!==null||el.clientWidth!==lastWidth))draw(waiting||0);});
      observer.observe(el);
    }
  }

  // ---- draw
  // Without usage by the hour a limit window can't be cut out; the lines still stand.
  const NEEDS={off:"This range needs usage history, which is off.",starting:"This range needs usage history, which is still starting.",unavailable:"This range needs usage history, which can't be read right now."};
  const TIPBOX='<div class="i-tip" role="tooltip" aria-hidden="true" hidden></div>';
  const panel=(id,p,full)=>`<section class="i-p${full?" full":""}" data-id="${id}"><div class="i-h">${p.tabs||`<span class="t">${esc(p.title)}</span>`}<span class="i-a"></span></div><div class="i-b">${p.html}</div><span class="glo" aria-hidden="true"><u></u></span><span class="o" aria-hidden="true"></span><span class="e" aria-hidden="true"><u></u></span></section>`;
  function skeleton(){
    const blank=(id,title,full)=>panel(id,{title,html:""},full);
    return `<div class="iw loading" aria-busy="true"><div class="i-hero dash-hero dash-hero-loading"><div class="i-hl"><b class="i-blank" aria-hidden="true"></b></div></div><div class="i-g">${blank("days","Each day")}${blank("chats","Chats")}${blank("work","Models, work and results",true)}</div></div>`;
  }
  function drawWaiting(){if(waiting!==null&&view&&host?.clientWidth)draw(waiting);}
  function draw(how){
    waiting=null;
    if(!host||!view)return;
    const active=host.contains?.(document.activeElement)?document.activeElement:null,focused=active?.dataset?.s,keptButton=active?.dataset?.i,onHint=active?.dataset?.tip;
    hovered=null;ours=null;
    // New data keeps each list where it was; another range or unit starts at the top.
    if(root)for(const box of $$(".sc",root))lists.set(box.dataset.sc,box.scrollTop);
    const listsNow=[view.mode,view.range,cost].join();if(listsNow!==listsFor){lists=new Map();listsFor=listsNow;}
    const glow=new Map(lights.map(s=>[s.el.dataset?.id,s]));
    drawn={M:view.M,key:keyOf(view),frame:keyOf(view,null)};
    lastWidth=host.clientWidth||0;width=(lastWidth||720)-32;narrow=width<600;panels={};lights=[];
    if(!view.M){root=null;facts=[];total=0;host.innerHTML=view.loading?skeleton():"";root=host.firstElementChild||null;replayButton();return;}
    facts=M().facts;total=facts.reduce((a,f)=>a+value(f),0);
    const byProvider=C.group(facts,f=>f.p,f=>f.t);
    providers=[...PROVIDERS.filter(p=>byProvider.has(p)),...[...byProvider.keys()].filter(p=>!PROVIDERS.includes(p))];
    restorePins();
    const state=`iw${narrow?" nar":""}`;
    if(!facts.some(f=>f.t>0)){
      pins=[];
      const more=M().range==="30d"?"":' <button type="button" class="dash-link" data-dashboard-range="30d">Show 30 days</button>';
      host.innerHTML=`<div class="${state} empty"><div class="i-hero dash-hero">${winHTML()}<p class="i-empty">${view.needs?NEEDS[view.needs]:M().window&&!C.counted(view.wins).size&&(!view.wins.length||view.wins.some(e=>e.state==="unknown"))?"Nothing to count until a limit is read.":"No usage in this range."}${more}</p>${note()}</div>${TIPBOX}</div>`;
      root=host.firstElementChild;replayButton();return;
    }
    const full=view.mode==="full",w=width-28,half=narrow?w:width-264-28;
    panels={days:daysPanel(half),chats:full?chatsPanel():chatsOff(),work:!full?modelsOff():viewNow()==="runs"?{...runsPanel(),tabs:tabsHTML()}:workPanel(w,viewNow()==="agents"?"y":"k")};
    const values=C.group(facts,f=>f.p,value);
    partBase=full?PART.map((_,i)=>facts.reduce((a,f)=>a+value(f)*C.weight("x:"+i,cost)(f),0)):[0,0,0];
    const bar=(cls,s,flex,color,extra="")=>`<i ${s?`data-s="${esc(s)}" `:""}style="flex:${flex} 1 0;--c:${color}"><u></u>${extra}</i>`;
    // Cached input is most of every range, so past half the bar it is drawn shorter, marked and said; the figures stay true.
    const drawnPart=C.drawnShares(partBase),widths=drawnPart.widths.map(x=>+(x*100).toFixed(3));
    const hero=`<div class="i-hero dash-hero"><h2 class="sr-only">${cost?"API-equivalent cost":"Tokens"} over ${M().range==="24h"&&!M().hourly?"today":RANGE_NAME[M().range]}</h2><div class="i-hl"></div>`
      +`<div class="i-pv">${providers.map(p=>`<div data-s="p:${esc(p)}"><span style="color:${textOf(p)}">${esc(p)}</span><b></b></div>`).join("")}</div>`
      +`<div class="i-sp">${providers.map(p=>bar("sp","p:"+p,(values.get(p)||0)/(total||1)*100,colorOf(p))).join("")}</div>`
      +(full?`<div class="i-px">${PART.map((_,i)=>`<div data-s="x:${i}" style="color:${PART_TEXT[i]};flex:${widths[i]} 1 0"><span><em>${(narrow&&i===2?"Cached":PART[i]).replace(" input",'<span class="in"> input</span>')} </em><b></b>${narrow||i!==(cost?0:2)?"":`<small> of ${cost?"cost":"tokens"}</small>`}${i===2&&drawnPart.cut?'<u class="sh">, drawn shorter</u>':""}</span></div>`).join("")}</div><div class="i-sp2">${PART.map((_,i)=>bar("sp2","x:"+i,widths[i],PART_COLOR[i],i===2&&drawnPart.cut?'<s class="brk"></s>':"")).join("")}</div>`:"")
      +winHTML()+`</div>`;
    host.innerHTML=`<div class="${state}">${hero}<div class="i-g">${panel("days",panels.days)}${panel("chats",panels.chats)}${panel("work",panels.work,true)}</div>${TIPBOX}</div>`;
    root=host.firstElementChild;
    if(!root)return;
    for(const id in panels){panels[id].el=$(`[data-id=${id}]`,root);if(panels[id].el)roving(panels[id].el);}
    const heroEl=$(".i-hero",root);if(heroEl)roving(heroEl);
    lights=$$(".i-p",root).map(el=>{const was=glow.get(el.dataset?.id);return {el,x:was?.x??null,y:was?.y||0,a:was?.a||0};});
    // The new page starts in its final state: nothing transitions up from unset values.
    root.classList.add("built");
    paint();
    for(const box of $$(".sc",root)){
      box.scrollTop=lists.get(box.dataset.sc)||0;scrolled(box);
      box.addEventListener("scroll",()=>{
        scrolled(box);
        // The row a key moved to keeps its tooltip; any other scroll moves the item away from it.
        if(ours?.[0]===box&&Math.abs(ours[1]-box.scrollTop)<1)tipPlace();else if(hovered&&box.contains(hovered))over(null);
      },{passive:true});
    }
    void root.offsetWidth;root.classList.remove("built");
    if(how)intro={open:how===2,t0:clockNow()};
    if(intro){const at=clockNow()-intro.t0;if(at<INTRO_MS)enter(intro.open,how?0:at);else intro=null;}
    // Every opening runs the light once; a redraw with new data lets it carry on.
    if((how||fresh)&&!document.hidden){pulse(hoverWork?Infinity:1,fresh?450:0);fresh=false;}
    else if(light)dress();
    else if(hoverWork)pulse(Infinity);
    replayButton();wakeLight();
    if(focused!=null)$$("[data-s]",root).find(e=>e.dataset.s===focused)?.focus({preventScroll:true});
    else if(keptButton&&$(`[data-i=${keptButton}]`,root))$(`[data-i=${keptButton}]`,root).focus();
    else if(onHint!=null)refocusHint(onHint);
  }
  // The same note after a redraw; the history line's own words move on with every read.
  const refocusHint=text=>{const all=$$("[data-tip]",root);(all.find(e=>e.dataset.tip===text)||$(".i-hist",root))?.focus();};
  // Everything a drawing depends on besides the decoded model itself.
  const keyOf=(v,notes=v.notes)=>JSON.stringify([v.mode,v.range,v.needs,winKey(v.wins),v.cost,v.loading,notes,v.prices,v.limits,v.limitInfo,v.show,v.clock,host?.clientWidth||0],(k,x)=>x instanceof Map||x instanceof Set?[...x]:x);
  function render(el,next,how=0){
    if(host!==el){host=el;drawn=null;observer?.disconnect?.();bind(el);}
    const metricChanged=cost!==next.cost;
    view=next;cost=next.cost;
    // Nothing moves on a hidden page; it is drawn when it shows again.
    if(el.hidden){rest();return;}
    // The same data is already on screen: leave it, and whatever is moving on it, alone.
    if(!how&&root?.isConnected&&drawn&&drawn.M===next.M){
      if(drawn.key===keyOf(next))return;
      // Only the notes moved (the history time does on every read): the hero line is updated where it is.
      if(next.M&&panels.days&&!play&&drawn.frame===keyOf(next,null)){
        const onHint=host.contains(document.activeElement)?document.activeElement.dataset?.tip:null;
        drawn.key=keyOf(next);paint();
        if(onHint!=null&&!root.contains(document.activeElement))refocusHint(onHint);
        return;
      }
    }
    if(play){cancelAnimationFrame(play);play=0;pins=kept;kept=[];}
    if(metricChanged||how===2)shown=0;
    // Opening asks for the page before it has a width. Drawing it now would only be done again at the real one.
    if(el.clientWidth===0&&typeof requestAnimationFrame==="function"){waiting=Math.max(waiting||0,how);cancelAnimationFrame(widthFrame);widthFrame=requestAnimationFrame(drawWaiting);return;}
    draw(Math.max(waiting||0,how));
  }
  // Hidden or closed: everything stops.
  function rest(){
    stop();quiet();hoverWork=false;intro=null;
    cancelAnimationFrame(lightFrame);lightFrame=0;pointer=null;wave=null;
  }
  // Closing the page forgets the selection; nothing keeps running behind it.
  function reset(){
    waiting=null;cancelAnimationFrame(widthFrame);
    quiet();hoverWork=false;fresh=true;intro=null;drawn=null;lights=[];
    if(play){cancelAnimationFrame(play);play=0;}
    kept=[];
    cancelAnimationFrame(lightFrame);lightFrame=0;cancelAnimationFrame(countFrame);countFrame=0;
    pins=[];bottom="";stamps=new Map();lists=new Map();hovered=null;pointer=null;wave=null;shown=0;
  }
  // ---- the header's and Settings' tooltips: the page's own look, under the control (above when there is no room)
  function chromeTips(view){
    const tip=view?.querySelector&&$("#dash-tooltip",view);
    if(!tip||view.dataset.tips||!view.addEventListener)return;
    view.dataset.tips="1";
    let on=null;
    const hide=()=>{on=null;tip.hidden=true;};
    const show=el=>{
      if(el===on)return;
      hide();
      if(!el||el.closest(".iw"))return;
      // Not when the control's own word is showing.
      if(el.dataset.tipIcon!=null&&(el.querySelector("span")?.offsetWidth||0)>2)return;
      on=el;tip.innerHTML=textTip(el.dataset.tip);tip.hidden=false;
      const page=view.getBoundingClientRect(),scale=view.offsetWidth?page.width/view.offsetWidth:1,box=el.getBoundingClientRect(),w=tip.offsetWidth,h=tip.offsetHeight;
      const x=(box.left+box.width/2-page.left)/scale,below=(box.bottom-page.top)/scale+6;
      tip.style.left=Math.max(4,Math.min(view.offsetWidth-w-4,x-w/2))+"px";
      tip.style.top=Math.max(0,below+h<=view.offsetHeight?below:(box.top-page.top)/scale-h-6)+"px";
    };
    view.addEventListener("pointerover",event=>{if(event.pointerType!=="touch")show(event.target.closest?.("[data-tip]")||null);});
    view.addEventListener("pointerleave",hide);
    view.addEventListener("focusin",event=>{if(event.target.matches?.(":focus-visible"))show(event.target.closest("[data-tip]"));});
    view.addEventListener("focusout",hide);
    view.addEventListener("click",hide);
    view.addEventListener("scroll",hide,true);
    view.addEventListener("keydown",event=>{if(event.key==="Escape")hide();});
  }
  return {render,reset,stop,rest,chromeTips,lines};
})();
/* insights-page:end */
  // Clock-format time of day for a payload stamp ("2:41 PM" or "14:41"); empty when the stamp is missing.
  const clockTime=value=>{const date=value?new Date(value):null;if(!date||Number.isNaN(date.getTime()))return "";return date.toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit",hour12:clockPref()!=="24"}).replace(/\u202f/g," ");};
  // Failure line parts: the name, the time it still shows, and the retry hint. statusText joins them as plain text; statusMarkup colours them.
  const failureParts=()=>{const shownAt=clockTime(state.insights?.generatedAt);return {name:"Update failed",time:shownAt?`, showing data from ${shownAt}.`:".",retry:" Use Refresh to retry."};};
  // Status text for the Insights status line; background refreshes update only this element.
  function statusText(){
    if(!state.insights)return state.loading?"Loading usage…":state.loadError?"Usage could not be loaded.":"";
    const fallbackLabel=state.insights.fallback?(state.insightsUnavailable?"Insights unavailable, daily fallback":"Daily fallback"):"";
    const generated=state.insights.generatedAt?new Date(state.insights.generatedAt).getTime():NaN;
    const age=Number.isFinite(generated)?Math.max(0,Math.floor((Date.now()-generated)/60000)):null;
    const freshness=age==null?"":`Updated ${age<1?"just now":`${age}m ago`}`;
    // A failed refresh with data on screen names the data it still shows; that stamp replaces the freshness line.
    if(state.loadError&&!state.loading){const f=failureParts();return [f.name+f.time+f.retry,fallbackLabel].filter(Boolean).join(" ");}
    return [state.loading?"Updating…":"",fallbackLabel,freshness].filter(Boolean).join(", ");
  }
  const failing=()=>Boolean(state.insights&&state.loadError&&!state.loading);
  // The page's own hero line says a refresh failed; the line below it stays for screen readers.
  const statusLineText=()=>failing()?"":statusText();
  // Failures and fallbacks are notices shown above the content; a plain freshness stamp sits at the end.
  const isNotice=()=>Boolean(state.loadError||state.insightsUnavailable||state.insights?.fallback);
  // The header Refresh button is disabled and busy while Insights loads.
  function syncRefresh(){const button=$("#dashboard-refresh");if(!button)return;const busy=state.loading===true;button.disabled=busy;button.setAttribute("aria-busy",String(busy));const text=busy?"Refreshing…":"Refresh";if(button.dataset)button.dataset.tip=text;if(button.textContent!==text)button.textContent=text;}
  function updateStatusLine(){
    const text=statusLineText(),panel=$("#dashboard-insights");
    if(!panel)return;
    let el=panel.querySelector(".dash-status-line");
    if(!el){if(!text)return;panel.insertAdjacentHTML("beforeend",'<p class="dash-status-line" role="status"></p>');el=panel.querySelector(".dash-status-line");if(!el)return;}
    if(!text){el.remove();return;}
    el.textContent=text;el.classList.toggle("error",!state.insights&&state.loadError===true);el.classList.toggle("is-notice",isNotice());el.classList.toggle("is-freshness",Boolean(state.insights&&!isNotice()&&text.includes("Updated")));
  }
  const PLAN_PROVIDERS=["Codex","Claude"];
  const planPrice=name=>{const raw=Number(readPref(`branchglancePlanPrice.${name}`,""));return Number.isFinite(raw)&&raw>0?raw:null;};
  function setPlanPrice(name,value){
    if(!PLAN_PROVIDERS.includes(name))return;
    const input=value&&typeof value==="object"?value:null,raw=input?input.value:value;
    if(input?.validity?.badInput){state.planDraft[name]=raw;state.planError=`Enter a valid ${name} price or clear the field to remove it.`;state.settingsRenderKey="";render();return;}
    if(String(raw??"").trim()===""){if(!clearPref(`branchglancePlanPrice.${name}`)){state.planDraft[name]="";state.planError=`Could not remove the saved ${name} price.`;state.settingsRenderKey="";render();return;}delete state.planDraft[name];state.planError="";state.settingsRenderKey="";state.renderKey="";render();return;}
    const number=Number(raw);
    if(!Number.isFinite(number)||number<0.01){state.planDraft[name]=raw;state.planError=`${name} plan price must be at least USD 0.01.`;state.settingsRenderKey="";render();return;}
    if(!writePref(`branchglancePlanPrice.${name}`,String(number))){state.planDraft[name]=raw;state.planError=`Could not save the ${name} plan price.`;state.settingsRenderKey="";render();return;}delete state.planDraft[name];state.planError="";state.settingsRenderKey="";state.renderKey="";render();
  }
  const rowHTML=(label,description,control="")=>`<div class="dash-setting-row"><div class="dash-setting-copy"><span class="dash-setting-label">${label}</span><span class="dash-setting-description">${description}</span></div><div class="dash-setting-control">${control}</div></div>`;
  // One line, and only when there is something to know: an armed continuation, or a saved choice that could not be read.
  function resetActionSummary(){
    if(!state.settingsLoaded)return "";
    if(state.resetActionError||!state.resetAction)return "Saved reset choice unavailable";
    const action=state.resetAction,count=Array.isArray(action.threadIds)?action.threadIds.length:0;
    return action.mode==="continue"&&action.armed?`Continues ${count} chat${count===1?"":"s"} after the next Codex reset`:"";
  }
  function settingsHTML(){
    const clock=readPref("branchglanceClockFormat","12")==="24"?"24":"12",policies=Array.isArray(state.policy?.providers)?state.policy.providers:[];
    const error=text=>text?`<p class="dash-setting-error" role="alert">${esc(text)}</p>`:"";
    const segment=(label,buttons)=>`<div class="dash-clock-segment" role="group" aria-label="${esc(label)}">${buttons}</div>`;
    const status=state.settingsStatus?`<p class="dash-status${state.settingsBusy?" sr-only":state.settingsError?" error":""}" role="status">${esc(state.settingsStatus)}</p>`:"";
    const lockReady=Boolean(state.lock&&typeof window.pywebview?.api?.set_widget_lock==="function"),locked=Boolean(state.lock?.locked);
    const monitorRow=state.monitors.length>1?rowHTML("Monitor",locked?"Turn off Hold position to move it":"",`<select class="dash-select" aria-label="Monitor" data-dashboard-action="monitor" ${!lockReady||typeof window.pywebview?.api?.select_monitor!=="function"||locked?"disabled":""}>${state.monitors.map(row=>`<option value="${esc(row.id)}"${row.selected?" selected":""}>${esc(row.label||row.kind||"Monitor")}</option>`).join("")}</select>`):"";
    const clockRow=rowHTML("Clock","",segment("Clock format",[["12","12-hour"],["24","24-hour"]].map(([value,label])=>`<button type="button" data-dashboard-clock="${value}" aria-pressed="${clock===value}">${label}</button>`).join("")));
    const lockBridge=typeof window.pywebview?.api?.get_widget_lock==="function"&&typeof window.pywebview?.api?.set_widget_lock==="function";
    const holdRow=lockBridge?rowHTML("Hold position","",segment("Hold position",[["on","On"],["off","Off"]].map(([value,label])=>`<button type="button" data-dashboard-lock="${value}" aria-pressed="${Boolean(state.lock)&&locked===(value==="on")}" ${state.lock?"":"disabled"}>${label}</button>`).join(""))):"";
    const inspectionStatus={unavailable:"In use by another app",pending:"Shortcut registration is pending",stopping:"The previous shortcut could not be stopped",save_failed:"The shortcut choice could not be saved"}[state.inspection?.status]||"";
    const inspectionRow=typeof window.pywebview?.api?.get_inspection_hotkey==="function"&&typeof window.pywebview?.api?.set_inspection_hotkey==="function"?rowHTML("Open with",esc(state.inspectionMessage||inspectionStatus),segment("Open with",[["ctrl_shift_t","Ctrl+Shift+T"],["ctrl_alt_t","Ctrl+Alt+T"],["off","Off"]].map(([value,label])=>`<button type="button" data-inspection-hotkey="${value}" aria-pressed="${state.inspection?.choice===value}" ${!state.inspection?"disabled":""}>${label}</button>`).join(""))):"";
    const widget=`<section class="dash-settings-group"><h2>Widget</h2>${monitorRow}${clockRow}${holdRow}${inspectionRow}${error(state.placementError)}</section>`;
    const planField=name=>{const price=planPrice(name),value=Object.hasOwn(state.planDraft,name)?state.planDraft[name]:price;return `<label class="dash-plan-field" data-tip="Compared with usage"><span>$</span><input${name==="Codex"?' id="dash-plan-price"':""} type="number" min="0.01" step="any" inputmode="decimal" value="${value==null?"":esc(value)}" placeholder="Plan" aria-label="${esc(name)} plan price per month in USD" aria-description="Insights compares it with your usage" data-dashboard-plan="${esc(name)}"><span>/mo</span></label>`;};
    const providerRow=name=>{
      const row=policies.find(item=>item.name===name),on=row?.collect===true&&row?.show===true,shown=window.tokenTrackerProviderDisplay?.(name)||"auto";
      const choice=on&&typeof window.tokenTrackerSetProviderDisplay==="function"?segment(`Show ${name} in the widget`,[["auto","Auto"],["show","Show"],["hide","Hide"]].map(([value,label])=>`<button type="button" data-dashboard-provider-display="${value}" data-provider-name="${esc(name)}" aria-pressed="${shown===value}"${value==="auto"?' data-tip="Hides missing limits" aria-label="Auto, hides limits your plan doesn\'t have"':""}>${label}</button>`).join("")):"";
      return rowHTML(esc(name),row&&!on?"Turned off":shown==="hide"?"Greetings, if on, keep running":"",choice+(PLAN_PROVIDERS.includes(name)?planField(name):""));
    };
    const names=[...new Set([...PLAN_PROVIDERS,...policies.map(row=>row.name)])];
    const policyNote=state.policy?.policyFile==="malformed"?'<p class="dash-setting-note">Policy file ignored; defaults in use</p>':"";
    const providers=`<section class="dash-settings-group dash-providers-group" aria-label="Providers"><h2>Providers</h2>${names.map(providerRow).join("")}${policyNote}${error(state.planError)}</section>`;
    const insights=`<section class="dash-settings-group" aria-label="Insights"><h2>Insights</h2>${INSIGHT_SWITCHES.map(([id,name])=>rowHTML(name,"",segment(name,[["on","On"],["off","Off"]].map(([value,label])=>`<button type="button" data-dashboard-insight="${id}" data-value="${value}" aria-pressed="${insightOn(id)===(value==="on")}">${label}</button>`).join("")))).join("")}</section>`;
    const versionNote=typeof state.identity?.version==="string"?`v${esc(state.identity.version)}`:state.settingsLoaded?"Version unavailable":"";
    const debugPanel=`<div class="dash-debug-panel"${state.debugReport?"":" hidden"}><p class="dash-setting-note">No chat text, file paths, account details or tokens.</p><textarea class="dash-debug-text" id="dash-debug-report" readonly spellcheck="false" aria-label="Debug report text" rows="12">${esc(state.debugReport||"")}</textarea><div class="dash-debug-actions"><button class="dash-action" data-dashboard-action="debug-copy">Copy</button><button class="dash-action" data-dashboard-action="debug-issue">Open GitHub issue</button><button class="dash-action" data-dashboard-action="debug-close">Close</button></div></div><p class="dash-status${state.debugError?" error":""}" id="dash-debug-status" role="status">${esc(state.debugStatus||"")}</p>`;
    const more=`<section class="dash-settings-group dash-reset-group dash-debug-group" aria-label="More"><h2>More${versionNote?`<span class="dash-h2-note">${versionNote}</span>`:""}</h2>${rowHTML("Resets and tracking",esc(resetActionSummary()),`<button class="dash-action" data-dashboard-action="reset-settings-manage">Open</button>`)}${error(state.manageError)}${rowHTML("Report a bug","",`<button class="dash-action" data-dashboard-action="debug-preview">Preview report</button>`)}${debugPanel}</section>`;
    return `<div class="dash-settings-columns">${status}${widget}${providers}${insights}${more}</div>`;
  }
  const DEBUG_ISSUE_URL="https://github.com/apratxxm/branchglance/issues/new?template=bug_report.yml";
  const DEBUG_TITLE="# Branchglance debug report";
  function setDebugStatus(text,error=false){state.debugStatus=String(text||"");state.debugError=!!error;const node=$("#dash-debug-status");if(node){node.textContent=state.debugStatus;node.classList.toggle("error",state.debugError);}}
  function debugOS(){const platform=String(typeof navigator!=="undefined"?(navigator.userAgentData?.platform||navigator.platform||""):"");return /^win/i.test(platform)?"Windows":/^mac/i.test(platform)?"macOS":/linux/i.test(platform)?"Linux":"unknown";}
  // Only a validated version and the OS enum are prefilled; the report itself is pasted by the user.
  function debugIssueURL(){const version=state.identity?.version;const safeVersion=typeof version==="string"&&/^\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.]+)?$/.test(version)?version:null;return `${DEBUG_ISSUE_URL}${safeVersion?`&version=${encodeURIComponent(safeVersion)}`:""}&os=${debugOS()}`;}
  async function previewDebugReport(){
    setDebugStatus("Building report…");
    try{
      const response=await fetch("/api/debug-report",{cache:"no-store",signal:AbortSignal.timeout(10000)});
      const text=response.ok?await response.text():"";
      if(!text.startsWith(DEBUG_TITLE))throw new Error("unavailable");
      state.debugReport=text;
      const box=$("#dash-debug-report"),panel=$(".dash-debug-panel");
      if(box)box.value=text;
      if(panel)panel.hidden=false;syncSize();
      setDebugStatus("Review the local report before sharing.");
    }catch{state.debugReport="";const box=$("#dash-debug-report"),panel=$(".dash-debug-panel");if(box)box.value="";if(panel)panel.hidden=true;setDebugStatus("Debug report is unavailable.",true);}
  }
  async function copyDebugReport(){
    const text=state.debugReport;
    if(!text){setDebugStatus("Preview the report first.",true);return;}
    try{
      if(!navigator.clipboard?.writeText)throw new Error("no clipboard");
      await navigator.clipboard.writeText(text);
      setDebugStatus("Copied.");
    }catch{
      const box=$("#dash-debug-report");
      if(box&&typeof document.execCommand==="function"){box.focus();box.select();if(document.execCommand("copy")){setDebugStatus("Copied.");return;}}
      setDebugStatus("Copy failed. Select the text and copy it.",true);
    }
  }
  function openDebugIssue(){
    try{window.open(debugIssueURL(),"_blank","noopener,noreferrer");}
    catch{setDebugStatus("Could not open the issue page.",true);}
  }
  function closeDebugPreview(){state.debugReport="";const panel=$(".dash-debug-panel"),box=$("#dash-debug-report"),opener=state.debugOpener;if(panel)panel.hidden=true;if(box)box.value="";state.debugOpener=null;syncSize();opener?.focus?.();}
  async function setInspectionHotkey(choice){const api=window.pywebview?.api;if(typeof api?.set_inspection_hotkey!=="function"||typeof api?.get_inspection_hotkey!=="function")return;let result=null,error=null;try{result=await waitForBridge(api.set_inspection_hotkey(choice),10000,"Shortcut update timed out.");}catch(failure){error=failure;}try{const current=await waitForBridge(api.get_inspection_hotkey(),10000,"Shortcut status timed out.");if(current&&typeof current.choice==="string"&&typeof current.status==="string")state.inspection=current;else throw new Error("Shortcut status is unavailable.");}catch(failure){state.inspection=null;error=error||failure;}if(state.inspection?.choice===choice){state.inspectionMessage=state.inspection.status==="unavailable"?"In use by another app":state.inspection.status==="pending"?"Shortcut registration is pending":state.inspection.status==="stopping"?"The previous shortcut could not be stopped":state.inspection.status==="save_failed"?"The shortcut choice could not be saved":state.inspection.status==="registered"||state.inspection.status==="off"?"":"Shortcut registration status is unavailable.";}else state.inspectionMessage=error?.message||({stopping:"The previous shortcut could not be stopped.",save_failed:"The shortcut choice could not be saved.",invalid:"Shortcut choice is invalid."}[result?.status]||"Shortcut change was not applied.");state.settingsRenderKey="";render();}
  async function openProviderManagement(){try{const api=window.pywebview?.api;if(typeof api?.open_reset_actions!=="function"||await waitForBridge(api.open_reset_actions(),10000,"Settings window could not be opened.")!==true)throw new Error("Provider and history settings could not be opened.");state.manageError="";}catch(error){state.manageError=error?.message||"Provider and history settings could not be opened.";}finally{state.settingsRenderKey="";render();}}
  function cancelFade(){
    state.fadeVersion++;if(state.fadeTimer!=null)clearTimeout(state.fadeTimer);state.fadeTimer=null;$("#dashboard-content")?.classList.remove("is-switching");
    state.pendingViewChange=null;
    const root=$("#dashboard-view");if(root)root.dataset.tab=state.tab;
  }
  function crossFade(change,targetTab){
    cancelFade();const content=$("#dashboard-content"),generation=state.fadeVersion;
    if(targetTab){const root=$("#dashboard-view");if(root)root.dataset.tab=targetTab;}
    if(!content||reducedMotion()){change();return;}
    content.classList.add("is-switching");
    state.fadeTimer=setTimeout(()=>{state.fadeTimer=null;if(generation!==state.fadeVersion||!state.open)return;change();requestAnimationFrame(()=>{if(generation===state.fadeVersion&&state.open)content.classList.remove("is-switching");});},90);
  }
  // ---- what the Insights page shows: usage history when there is any, recent transcripts otherwise
  const DASHBOARD_HEIGHT=583,COMPACT_DASHBOARD_HEIGHT=478;
  const hiddenChats=()=>{try{const value=JSON.parse(localStorage.getItem("tokenTrackerRunwayHiddenChats")||"[]");return Array.isArray(value)?value:[];}catch{return [];}};
  const plainModelName=raw=>modelName(raw).replace(/\s*·\s*long context$/i,"");
  // The figures Insights adds to its totals, each with a switch in Settings. Kept here as well when storage is blocked.
  const INSIGHT_SWITCHES=[["change","Change from the 30 days before"],["weeks","How full plan weeks get"],["limits","Limit days against other days"],["extra","Extra cost of long prompts"],["jobs","Cost of unfinished jobs"]],switched={};
  const insightOn=id=>switched[id]??readPref(`branchglanceInsights.${id}`,"on")!=="off";
  const insightShows=()=>Object.fromEntries(INSIGHT_SWITCHES.map(([id])=>[id,insightOn(id)]));
  function setInsight(id,on){if(!INSIGHT_SWITCHES.some(x=>x[0]===id))return;if(writePref(`branchglanceInsights.${id}`,on?"on":"off"))delete switched[id];else switched[id]=on;state.settingsRenderKey="";render();}
  const planPrices=()=>Object.fromEntries(PLAN_PROVIDERS.map(name=>[name,planPrice(name)]));
  const RECHECK_AFTER=15*60000,READ_FAILURE_SHOWN=24*3600000;
  // A server that does not send verifyingSince keeps the old rule: any open re-check.
  const rechecking=coverage=>coverage.verifyingSince===undefined?coverage.status==="verifying":Date.now()-Date.parse(coverage.verifyingSince)>RECHECK_AFTER;
  const readAt=value=>{const date=value?new Date(value):null;if(!date||Number.isNaN(date.getTime()))return "";const day=localDate(date);return day===localDate(new Date())?clockTime(value):`${dayLabel(day)}, ${clockTime(value)}`;};
  // The notes on usage history: what it is doing now, what it cannot see, and how far it has read.
  function workNotes(work){
    const coverage=work.coverage||{},state=work.service?.state,notes=[];
    if(state==="error")notes.push({text:"Usage history paused",short:["Retrying after an error","figures are from the last pass"],title:"Usage history hit an error and is retrying; figures are from its last pass."});
    else if(state==="backfilling"||coverage.status==="catching-up")notes.push({text:"Catching up",short:["Still reading history","totals will grow"],title:"Still reading older transcripts; totals will grow."});
    else if(rechecking(coverage)){const stamp=coverage.lastIngestedAt?new Date(coverage.lastIngestedAt):null,last=stamp&&!Number.isNaN(stamp.getTime())?stamp.toLocaleString():"time unavailable";notes.push({text:"Rechecking",short:["Files await a re-check",`last read ${readAt(coverage.lastIngestedAt)||"time unavailable"}`],title:`Some recent usage is waiting for its file to be re-checked. Last read ${last}.`});}
    const missing=Array.isArray(coverage.providersNotCollected)&&coverage.providersNotCollected.length?`${coverage.providersNotCollected.join(", ")} not collected`:"";
    if(missing)notes.push({text:missing,title:`${missing} in usage history.`});
    const failedAt=coverage.lastReadFailureAt;
    if(failedAt&&Date.now()-Date.parse(failedAt)<=READ_FAILURE_SHOWN)notes.push({text:"Read failure",short:["A file was unreadable",readAt(failedAt)],title:`Usage history could not read a file at ${readAt(failedAt)}.`});
    const counted=[[coverage.gapCount,"gap","gaps"],[coverage.unknownUsageRecords,"turn without usage","turns without usage"],[coverage.omissions,"record left out","records left out"],[coverage.readFailures,"read failure","read failures"]]
      .map(([count,one,many],i)=>({count:finite(count),lasting:i<3,text:`${number(count)} ${count===1?one:many}`})).filter(c=>c.count>0);
    // An old read failure is listed, but it is not a sign that anything is still missing.
    const lasting=counted.some(c=>c.lasting),to=readAt(coverage.lastIngestedAt);
    const causes=[...counted.map(c=>c.text),...(missing?[missing]:[])];
    if(to||lasting)notes.push({text:to?`History to ${to}${lasting?", some missing":""}`:"Some history missing",tip:causes.length?["Not counted exactly:",...causes]:["Usage history is read up to this time."]});
    return notes;
  }
  // The limit windows a range follows, as app.js last sent them; null for the plain ranges.
  const shownWindows=range=>WINDOW_KEY[range]?state.limits?.[WINDOW_KEY[range]]||[]:null;
  // What a drawing depends on: a new reading alone only changes the words.
  const windowsKey=range=>JSON.stringify((shownWindows(range)||[]).map(e=>[e.name,e.state,e.countedFrom,e.dropped===true]));
  // A provider without either limit gets a line only when it has usage that is being left out.
  const withUse=(limits,M)=>limits.filter(e=>!e.dropped||M.users?.has(e.name));
  // This 5h goes when every shown provider is known to have no 5-hour limit.
  const noFiveHour=()=>{const list=(state.limits?.fiveHour||[]).filter(e=>!e.dropped);return list.length>0&&list.every(e=>e.state==="none");};
  const offeredRange=range=>range==="5h"&&noFiveHour()?"30d":range;
  let modelCache={key:"",M:null};
  function decoded(key,build){
    if(modelCache.key!==key){let M=null;try{M=build();}catch{}modelCache={key,M};}
    return modelCache.M;
  }
  // The view for the chosen range, or the last one drawn while the next range is still loading.
  function pageView(){
    const range=state.range,fetched=fetchedRange(range),limited=shownWindows(range),history=state.history,usageReady=Boolean(state.insights)&&(state.resultRange||state.insights.range)===fetched;
    const hidden=hiddenChats(),options={hiddenChats:new Set(hidden),modelName:plainModelName};
    let M=null,mode="full";
    if((history==="ok"||history==="paused")&&state.breakdown?.range===fetched){
      M=decoded(["full",range,state.ledgerVersion,hidden.join(),windowsKey(range)].join("|"),()=>{const all=InsightsCore.decode(state.breakdown.value,options);return limited?InsightsCore.cut(all,range,limited):all;});
      if(!M)mode="unavailable";
    }else if(history==="off"||history==="starting"||history==="unavailable")mode=history;
    else return state.lastView;
    const needs=!M&&limited&&mode!=="full"?mode:null;
    if(needs)M=decoded(["needs",range,windowsKey(range)].join("|"),()=>InsightsCore.emptyWindow(range));
    if(!M){
      if(mode==="full"||!usageReady)return state.lastView;
      M=decoded(["usage",range,state.version].join("|"),()=>InsightsCore.decodeUsage(state.insights,range,{modelName:plainModelName}));
      if(!M)return state.lastView;
    }
    const notes=[];
    if(state.loadError&&!state.loading&&state.insights){const at=clockTime(state.insights.generatedAt);notes.push({fail:true,text:"Update failed",detail:at?`, data from ${at}`:"",short:["Use Refresh to retry"],title:"Use Refresh to retry."});}
    if(mode==="full"){
      notes.push(...workNotes(history==="paused"?{...state.breakdown.value,service:{state:"error"}}:state.breakdown.value));
      if(M.since)notes.push({text:`${notes.length?"history":"History"} since ${limited?readAt(M.since):dayLabel(localDate(M.since))}`,title:"Usage history starts later than this range."});
    }else if(!needs){
      notes.push({text:mode==="starting"?"Reading history":"From recent transcripts",short:mode==="starting"?["Not from usage history"]:null,title:"These totals come from recent transcripts, not from usage history."});
      if(state.insights.fallback&&range==="24h")notes.push({text:"Today only",short:["Only one figure per day"],title:"The daily fallback has one figure per day, so the last 24 hours can't be shown."});
      if(state.insights.fallback&&M.modelTotals.length)notes.push({text:"Models show 31-day totals",title:"The daily fallback has no model totals for a shorter window."});
    }
    const days=!usageReady?null:limited?InsightsCore.windowDays(state.insights.limitDays,range,limited):state.insights.limitDays,limits=InsightsCore.limitBuckets(days,M),limitInfo=InsightsCore.limitInfo(days,M);
    return state.lastView={M,mode,range,needs,wins:limited&&withUse(limited,M),limits,limitInfo,show:insightShows(),notes,cost:state.metric==="cost",prices:planPrices()};
  }
  // Unknown cost is never shown as zero, so Cost is offered only when something shown carries a price.
  const usedFacts=()=>(pageView()?.M.facts||[]).filter(fact=>fact.t>0);
  const costAvailable=()=>{const used=usedFacts();return !used.length||used.some(fact=>fact.usd!=null);};
  const mostlyUnpriced=()=>{let all=0,unknown=0;const models=pageView()?.M.modelTotals;for(const fact of models?.length?models:usedFacts()){all+=fact.t;if(fact.usd==null)unknown+=fact.t;}return all>0&&unknown>all/2;};
  function checkMetric(){
    if(state.metric==="cost"&&(!costAvailable()||(!state.metricExplicit&&mostlyUnpriced())))state.metric="tokens";
    if(state.metric!==readPref("branchglanceInsightsMetric",null))writePref("branchglanceInsightsMetric",state.metric);
    syncSegments();
  }
  const setInsights=value=>{state.insights=value;state.version++;checkMetric();};
  async function loadBreakdown(range){
    const token=state.ledgerToken=(state.ledgerToken||0)+1;
    let response=null,value=null;
    try{response=await fetch("/api/ledger/breakdown?range="+encodeURIComponent(range),{cache:"no-store",signal:AbortSignal.timeout(10000)});value=await response.json();}catch{}
    if(token!==state.ledgerToken)return;
    const good=response?.ok===true&&value?.schemaVersion===1&&Array.isArray(value.rows)&&(value.range?.name??range)===range;
    let history="ok",key;
    if(good){
      const coverage=value.coverage||{};
      // Compare what the page shows: ingestion stamps move on every read without changing a figure.
      // The window's edges move on every fetch; only a quarter hour can move a bar or a date.
      const rg=value.range||{},edges=[rg.name,rg.start,Math.floor(rg.localStart/900),Math.floor((rg.end-1)/900)];
      key=JSON.stringify([range,edges,value.rows,value.jobs,value.chats,value.models,value.kinds,value.tagged,value.pricingVersion,value.service?.state,coverage.status,coverage.observedFrom,coverage.gapCount,coverage.unknownUsageRecords,coverage.readFailures,coverage.providersNotCollected,value.agents,value.breaks,value.agentTypes,value.runs,value.previous&&{...value.previous,start:0,end:0},rechecking(coverage)]);
      if(value.service?.state==="error")history="paused";
    }else{
      const reason=String(value?.error||"");
      history=/is off/i.test(reason)?"off":/starting/i.test(reason)?"starting":state.breakdown?.range===range?"paused":"unavailable";
      key=history==="paused"?state.ledgerKey:history;
    }
    if(history===state.history&&key===state.ledgerKey){
      // Same figures: keep the newer stamps, and let the page update its history line if that reads differently.
      if(good){state.breakdown={range,value};if(state.open&&state.tab==="insights")drawInsights();}
      return;
    }
    if(good){state.breakdown={range,value};state.ledgerVersion=(state.ledgerVersion||0)+1;}
    else if(history!=="paused")state.breakdown=null;
    state.history=history;state.ledgerKey=key;
    checkMetric();state.renderKey="";render();
  }
  // Empty ranges have one line to show, so the panel is shorter and the window follows (see windowHeight).
  const emptyRange=()=>{const view=pageView();return Boolean(view&&view.range===state.range&&!view.M.facts.some(fact=>fact.t>0));};
  const compactPanel=()=>state.tab==="insights"&&emptyRange();
  // Opening on Settings with an empty range cached still takes the short window.
  const windowHeight=()=>emptyRange()?COMPACT_DASHBOARD_HEIGHT:DASHBOARD_HEIGHT;
  // The opening animation plays in full only the first time Insights is opened on a day.
  function drawInsights(){
    const panel=$("#dashboard-insights");if(!panel)return;
    const view=pageView(),shownKey=view?`${view.range}|${view.cost}`:"";
    let how=state.drawnKey&&shownKey!==state.drawnKey?1:0;
    if(view&&state.introDue&&state.tab==="insights"){
      state.introDue=false;const today=localDate(new Date());
      // The full opening once a day, the shorter one after that.
      if(readPref("branchglanceInsightsIntro",null)!==today){how=2;writePref("branchglanceInsightsIntro",today);}else how=1;
    }
    state.drawnKey=shownKey;
    // With nothing to show yet, the page is loading until a failure says otherwise: the history may still be on its way.
    InsightsPage.chromeTips?.($("#dashboard-view"));
    InsightsPage.render(panel,view?{...view,cost:state.metric==="cost",clock:clockPref()}:{M:null,loading:state.loading||!state.loadError,cost:state.metric==="cost"},how);
    updateStatusLine();
  }
  // The Settings window is as tall as its content: header, then the settings themselves.
  const settingsHeight=()=>{const content=$("#dashboard-settings .dash-settings-columns")?.offsetHeight||0;return content?40+content:0;};
  function syncSize(){
    const size=compactPanel()?"compact":"full",sizeKey=`${size}:${state.tab}:${state.tab==="settings"?settingsHeight():0}`,root=$("#dashboard-view");
    if(root)root.dataset.size=size;
    if(state.sizeKey!==sizeKey){state.sizeKey=sizeKey;if(typeof Event==="function")window.dispatchEvent?.(new Event("dashboard-size"));}
  }
  function syncTabs(){
    const root=$("#dashboard-view");if(root)root.dataset.tab=state.tab;syncSize();
    for(const key of ["insights","settings"]){const button=$("#dashboard-tab-"+key),panel=$("#dashboard-"+key);if(button){button.classList.toggle("is-active",key===state.tab);button.setAttribute("aria-selected",String(key===state.tab));button.tabIndex=key===state.tab?0:-1;}if(panel)panel.hidden=key!==state.tab;}
  }
  function syncSegments(){
    const none=noFiveHour();document.querySelectorAll('[data-dashboard-range="5h"]').forEach(button=>{button.hidden=none;});
    document.querySelectorAll("[data-dashboard-range]").forEach(button=>{const active=button.dataset.dashboardRange===state.range;button.classList.toggle("is-active",active);button.setAttribute("aria-pressed",String(active));});
    const unpriced=state.insights!=null&&!costAvailable();
    document.querySelectorAll("[data-dashboard-metric]").forEach(button=>{const metric=button.dataset.dashboardMetric,active=metric===state.metric,blocked=metric==="cost"&&unpriced;button.classList.toggle("is-active",active);button.classList.toggle("is-unavailable",blocked);button.setAttribute("aria-pressed",String(active));button.setAttribute("aria-disabled",String(blocked));
      if(blocked){if(button.dataset)button.dataset.tip="No priced usage";button.setAttribute("aria-label","Cost, no priced usage for the shown providers");}
      else if(button.dataset?.tip!=null){delete button.dataset.tip;button.removeAttribute?.("aria-label");}});
  }
  // The chosen button's highlight slides from where it was.
  const activePills=()=>[...document.querySelectorAll(".dash-segment button.is-active")].map(button=>[button,button.getBoundingClientRect?.()]);
  function slidePills(before){
    if(reducedMotion())return;
    activePills().forEach(([button,now],i)=>{
      const [was,old]=before[i]||[];
      if(was&&was!==button&&old&&now&&now.width)button.animate?.([{transform:`translateX(${old.left-now.left}px) scaleX(${old.width/now.width})`},{transform:"none"}],{duration:300,easing:"cubic-bezier(.2,.8,.2,1)",pseudoElement:"::before"});
    });
  }
  function selectTab(name){
    if(name!=="insights"&&name!=="settings")return;
    cancelFade();if(name===state.tab){const root=$("#dashboard-view");if(root)root.dataset.tab=name;return;}
    crossFade(()=>{state.tab=name;syncTabs();state.renderKey="";render();if(name==="settings")void loadSettings();},name);
  }
  function setRange(range){
    if(!isRange(range))return;
    // A chosen range is kept even when it is already showing: it may stand in for a stored one that can't be shown.
    writePref("branchglanceInsightsRange",range);
    queueViewChange("range",range);
  }
  function setMetric(metric){
    if(!["tokens","cost"].includes(metric))return;
    if(metric==="cost"&&state.insights&&!costAvailable())return;
    queueViewChange("metric",metric);
  }
  function queueViewChange(key,value){
    const hadPending=state.pendingViewChange!=null;
    if(!hadPending)cancelFade();
    const pending=state.pendingViewChange||{range:state.range,metric:state.metric};pending[key]=value;
    if(pending.range===state.range&&pending.metric===state.metric){cancelFade();return;}
    state.pendingViewChange=pending;
    const content=$("#dashboard-content");
    if(reducedMotion()||!content){if(state.fadeTimer!=null)clearTimeout(state.fadeTimer);state.fadeTimer=null;content?.classList.remove("is-switching");commitViewChange(state.fadeVersion,false);return;}
    if(hadPending&&state.fadeTimer!=null)return;
    const generation=state.fadeVersion;
    content.classList.add("is-switching");
    state.fadeTimer=setTimeout(()=>commitViewChange(generation),90);
  }
  function commitViewChange(generation,requireOpen=true){
    if(generation!==state.fadeVersion||(requireOpen&&!state.open))return;
    state.fadeTimer=null;const pending=state.pendingViewChange;if(!pending)return;state.pendingViewChange=null;
    const rangeChanged=pending.range!==state.range;
    // Data may refresh during the fade. Do not persist Cost if the current data no longer prices it.
    const metric=pending.metric==="cost"&&state.insights&&!costAvailable()?state.metric:pending.metric,metricChanged=metric!==state.metric;
    if(rangeChanged)state.range=pending.range;
    if(metricChanged){state.metricExplicit=true;state.metric=metric;writePref("branchglanceInsightsMetric",state.metric);}
    const pills=activePills();syncSegments();slidePills(pills);syncSize();state.renderKey="";
    releaseHold();
    const reveal=()=>requestAnimationFrame(()=>{if(generation===state.fadeVersion&&state.open)$("#dashboard-content")?.classList.remove("is-switching");});
    // The new range fades in once it is drawn, not over the old one. A slow answer does not keep the page dim.
    if(rangeChanged&&!reducedMotion())void Promise.race([loadInsights(),new Promise(resolve=>setTimeout(resolve,RANGE_WAIT_MS))]).then(reveal,reveal);
    else{if(rangeChanged)void loadInsights();reveal();}
    render();
  }
  async function loadSettings(){
    if(state.settingsBusy)return;state.settingsBusy=true;state.settingsError=false;state.settingsStatus="Loading settings…";render();const api=window.pywebview?.api;
    try{const results=await Promise.allSettled([fetch("/api/provider-policy",{cache:"no-store",signal:AbortSignal.timeout(10000)}),fetch("/api/identity",{cache:"no-store",signal:AbortSignal.timeout(10000)}),Promise.resolve().then(()=>waitForBridge(api?.get_monitors?.(),10000,"Monitor status timed out.")),Promise.resolve().then(()=>waitForBridge(api?.get_widget_lock?.(),10000,"Widget lock status timed out.")),Promise.resolve().then(()=>waitForBridge(api?.get_keep_open?.(),10000,"Keep-open status timed out.")),Promise.resolve().then(()=>waitForBridge(api?.get_inspection_hotkey?.(),10000,"Shortcut status timed out.")),fetch("/api/reset-action",{cache:"no-store",signal:AbortSignal.timeout(10000)})]);
    const [policy,identity,monitors,lock,keep,inspection,resetAction]=results;
    if(policy.status==="fulfilled"&&policy.value?.ok)try{state.policy=await policy.value.json();}catch{state.policy=null;}else state.policy=null;
    if(identity.status==="fulfilled"&&identity.value?.ok)try{state.identity=await identity.value.json();}catch{state.identity=null;}else state.identity=null;
    state.monitors=monitors?.status==="fulfilled"&&Array.isArray(monitors.value)?monitors.value:[];
      state.lock=lock?.status==="fulfilled"?lock.value:null;state.keepOpen=keep?.status==="fulfilled"?keep.value:null;state.inspection=inspection?.status==="fulfilled"?inspection.value:null;if(state.lock)window.tokenTrackerSetWidgetLock?.(state.lock);state.placementError=monitors?.status==="rejected"||lock?.status==="rejected"||keep?.status==="rejected"?"Widget placement status is unavailable.":"";
    state.resetAction=null;state.resetActionThreads=[];state.resetActionError=true;
    if(resetAction.status==="fulfilled"&&resetAction.value?.ok){try{const saved=await resetAction.value.json();if(saved?.ok&&saved.action&&typeof saved.action==="object"){state.resetAction=saved.action;state.resetActionThreads=Array.isArray(saved.threads)?saved.threads:[];state.resetActionError=false;}}catch{}}
    state.settingsLoaded=true;state.settingsError=false;state.settingsStatus=state.policy?"":"Provider policy is unavailable.";
    }catch{state.settingsError=true;state.settingsStatus="Settings could not be loaded.";}
    finally{state.settingsBusy=false;state.settingsRenderKey="";render();state.frame?.contentWindow?.postMessage({type:"dashboard-reset-refresh"},location.origin);}
  }
  async function chooseMonitor(id){
    const api=window.pywebview?.api;if(typeof api?.select_monitor!=="function")return;
    try{const select=window.tokenTrackerSelectMonitor;if(typeof select!=="function")throw new Error("Monitor controls are unavailable.");const result=await waitForBridge(select(id),10000,"Monitor selection timed out."),monitors=await waitForBridge(api.get_monitors(),10000,"Monitor status timed out."),lock=await waitForBridge(api.get_widget_lock(),10000,"Widget lock status timed out.");if(!Array.isArray(result)||!Array.isArray(monitors)||!monitors.some(row=>row.selected&&row.id===id)||!lock||!Number.isSafeInteger(lock.revision))throw new Error("Monitor could not be selected.");state.monitors=monitors;state.lock=lock;window.tokenTrackerSetWidgetLock?.(lock);state.placementError="";}
    catch(error){try{state.lock=await waitForBridge(api.get_widget_lock(),10000,"Widget lock status timed out.");if(state.lock)window.tokenTrackerSetWidgetLock?.(state.lock);}catch{state.lock=null;}state.placementError=error?.message||"Monitor could not be selected.";}
    finally{state.settingsRenderKey="";render();}
  }
  async function setHoldPosition(locked){
    const api=window.pywebview?.api;
    if(state.lockBusy||!state.lock||locked===Boolean(state.lock.locked)||typeof api?.set_widget_lock!=="function"||typeof api?.get_widget_lock!=="function")return;
    state.lockBusy=true;
    try{
      const result=await waitForBridge(api.set_widget_lock(locked,Boolean(state.lock.expanded),null,state.lock.revision),10000,"Widget lock update timed out.");
      if(!Number.isSafeInteger(result?.revision)||result.locked!==locked)throw new Error("not saved");
      state.lock=result;state.placementError="";
    }catch{
      state.placementError="Hold position could not be saved.";
      try{state.lock=await waitForBridge(api.get_widget_lock(),10000,"Widget lock status timed out.");}catch{state.lock=null;}
    }finally{
      state.lockBusy=false;if(state.lock)window.tokenTrackerSetWidgetLock?.(state.lock);state.settingsRenderKey="";render();
    }
  }
  // "Set plan" switches to Settings; render focuses that provider's plan price input once it exists.
  function openPlanPrice(name){state.focusPlanPrice=PLAN_PROVIDERS.includes(name)?name:null;selectTab("settings");}
  function setClockFormat(value){
    value=String(value);if(!["12","24"].includes(value))return false;
    writePref("branchglanceClockFormat",value);window.TokenTrackerSetClockFormat?.(value);state.settingsRenderKey="";render();return true;
  }
  function setProviderDisplay(name,value){
    if(window.tokenTrackerSetProviderDisplay?.(name,value)!==true)return false;
    state.settingsRenderKey="";render();return true;
  }
  const OPENING_HOLD_MS=280,RANGE_WAIT_MS=400;
  function releaseHold(){clearTimeout(state.holdTimer);state.holdTimer=null;state.holdUntil=0;}
  function render(){
    if(!state.open)return;
    // While the window is still growing, new data waits: drawing it then would stall the movement.
    const held=state.holdUntil-Date.now();
    if(held>0&&state.tab==="insights"){if(state.holdTimer==null)state.holdTimer=setTimeout(()=>{releaseHold();render();},held);syncSize();return;}
    const insightsKey=[state.version,state.ledgerVersion,state.history,state.source,state.range,windowsKey(state.range),state.metric,state.tab,clockPref(),JSON.stringify([planPrices(),insightShows()]),hiddenChats().join(),state.loadError,state.insights?"":state.loading].join("|");
    if(insightsKey!==state.renderKey){state.renderKey=insightsKey;drawInsights();}
    const settings=$("#dashboard-settings");
    if(settings&&state.tab==="settings"){
      const settingsKey=[state.source,JSON.stringify(state.policy),state.identity?.version,state.identity?.build,state.settingsLoaded,state.settingsStatus,state.settingsBusy,state.settingsError,state.planError,state.manageError,state.inspectionMessage,state.lock?.revision,state.keepOpen?.keepOpenRevision,state.inspection?.choice,state.inspection?.status,readPref("branchglanceClockFormat","12"),state.monitors.map(m=>`${m.id}:${m.label}:${m.selected}`).join("|")].join("|");
      if(settingsKey!==state.settingsRenderKey){const focus=document.activeElement,selector=focus?.dataset?.dashboardInsight?`[data-dashboard-insight="${focus.dataset.dashboardInsight}"][data-value="${focus.dataset.value}"]`:focus?.dataset?.dashboardAction?`[data-dashboard-action="${focus.dataset.dashboardAction}"]`:focus?.dataset?.dashboardProviderDisplay?`[data-dashboard-provider-display="${focus.dataset.dashboardProviderDisplay}"][data-provider-name="${focus.dataset.providerName}"]`:focus?.dataset?.dashboardClock?`[data-dashboard-clock="${focus.dataset.dashboardClock}"]`:focus?.dataset?.dashboardLock?`[data-dashboard-lock="${focus.dataset.dashboardLock}"]`:focus?.dataset?.dashboardPlan?`[data-dashboard-plan="${focus.dataset.dashboardPlan}"]`:focus?.dataset?.inspectionHotkey?`[data-inspection-hotkey="${focus.dataset.inspectionHotkey}"]`:null,oldGroup=settings.querySelector(".dash-reset-group");state.settingsRenderKey=settingsKey;const template=document.createElement("template");template.innerHTML=settingsHTML();const newGroup=template.content.querySelector(".dash-reset-group"),src=group=>group?.querySelector("iframe.reset-embed")?.getAttribute("src");
        // Moving an iframe in the DOM reloads it, so a mounted reset form stays where it is and only its siblings are replaced.
        if(oldGroup&&newGroup&&src(oldGroup)&&src(oldGroup)===src(newGroup)){const keep=oldGroup.parentNode,nodes=[...newGroup.parentNode.childNodes],at=nodes.indexOf(newGroup);[...keep.childNodes].forEach(node=>{if(node!==oldGroup)node.remove();});oldGroup.before(...nodes.slice(0,at));oldGroup.after(...nodes.slice(at+1));}
        else settings.replaceChildren(template.content);
        state.frame=settings.querySelector("iframe.reset-embed");if(selector)settings.querySelector(selector)?.focus();}
    }
    if(state.focusPlanPrice&&state.tab==="settings"){const input=$(`#dashboard-settings [data-dashboard-plan="${state.focusPlanPrice}"]`);if(input){state.focusPlanPrice=null;input.focus();input.scrollIntoView?.({block:"center"});}}
    syncSize();
  }
  function open({source,tab}={}){
    state.opener=document.activeElement;state.open=true;state.tab=tab==="settings"?"settings":"insights";if(typeof source==="string")state.source=source;
    state.range=offeredRange(storedRange());
    state.metricExplicit=readPref("branchglanceInsightsMetric",null)!==null;state.metric=readPref("branchglanceInsightsMetric","tokens");if(!["tokens","cost"].includes(state.metric))state.metric="tokens";
    const root=$("#dashboard-view");if(root){root.hidden=false;root.inert=false;root.setAttribute("aria-hidden","false");}
    // Only an opening (no refresh timer yet) earns an entrance.
    if(state.refreshTimer==null)state.introDue=true;
    releaseHold();syncTabs();syncSegments();render();if(!reducedMotion())state.holdUntil=Date.now()+OPENING_HOLD_MS;
    const byKey=Date.now()-(state.keyAt||0)<1000,from=state.opener;requestAnimationFrame(()=>{const tab=$("#dashboard-tab-"+state.tab),now=document.activeElement;
      // Focus moved since the opening stays where it was put.
      if(!tab||(now&&now!==from&&now!==document.body))return;if(byKey)tab.focus();else tab.focus({focusVisible:false});});void loadInsights();if(state.tab==="settings")void loadSettings();
    if(state.refreshTimer!=null)clearInterval(state.refreshTimer);
    state.refreshTimer=setInterval(()=>{if(state.open&&!state.loading)void loadInsights();},120000);
  }
  function close(){
    state.open=false;state.loadToken++;state.loading=false;state.fadeVersion++;if(state.fadeTimer!=null)clearTimeout(state.fadeTimer);state.fadeTimer=null;state.pendingViewChange=null;if(state.refreshTimer!=null)clearInterval(state.refreshTimer);state.refreshTimer=null;InsightsPage.reset();state.drawnKey="";state.renderKey="";
    $("#dashboard-content")?.classList.remove("is-switching");const root=$("#dashboard-view");if(root){root.hidden=true;root.inert=true;root.setAttribute("aria-hidden","true");}
    state.frame=null;state.settingsRenderKey="";const opener=state.opener;state.opener=null;requestAnimationFrame(()=>{const valid=opener&&opener.isConnected!==false&&!opener.disabled&&!opener.hidden&&opener.getClientRects?.().length!==0;const target=valid?opener:$("#dashboard-open");target?.focus?.({preventScroll:true,focusVisible:false});});
  }
  function normalizeStats(snapshot){
    const providers=Array.isArray(snapshot?.providers)?snapshot.providers:[];
    return {fallback:true,generatedAt:snapshot?.generatedAt||null,providers:providers.map(row=>{const cache=row?.cache||{};return {name:row?.name,totals:{tokens:finite(row?.tracked31Days),apiEquivalentCost:finite(row?.apiEquivalentCost??cache.apiEquivalentCost),sessions:finite(row?.sessions),subagentsActive:finite(row?.subagentsActive),activeHours:finite(row?.activeHours),cacheHitRate:finite(row?.cacheHitRate??cache.percent)},previous:null,series:(Array.isArray(row?.activity)?row.activity:[]).map(item=>({date:item.date,tokens:finite(item.value??item.tokens),apiEquivalentCost:finite(item.apiEquivalentCost)})).filter(item=>/^\d{4}-\d\d-\d\d$/.test(item.date||"")),models:(Array.isArray(row?.modelUsage)?row.modelUsage:[]).map(item=>({name:item?.model,tokens:finite(item?.tokens),apiEquivalentCost:finite(item?.apiEquivalentCost)})),limitPeaks:row?.limitPeaks||null};})};
  }
  async function loadInsights(){
    const token=++state.loadToken,requestRange=fetchedRange(state.range);
    const breakdown=Promise.resolve(loadBreakdown(requestRange)).catch(()=>{});
    const result=await loadInsightsOnce(token,requestRange);await breakdown;return result;
  }
  async function loadInsightsOnce(token,requestRange){
    const wasFailing=state.loadError===true;state.loading=true;state.loadError=false;updateStatusLine();syncRefresh();if(!state.insights||wasFailing){state.renderKey="";render();}
    const current=()=>token===state.loadToken;
    const accept=(value,failed=false,unavailable=false)=>{
      // Same range and same content (ignoring the per-response generatedAt stamp): keep the rendered panel and refresh only the status line.
      const content=v=>JSON.stringify({...v,generatedAt:undefined});
      const wasFailing=state.loadError===true;
      const same=state.insights!=null&&state.resultRange===requestRange&&state.insights.fallback===value.fallback&&content(state.insights)===content(value);
      state.loading=false;state.loadError=failed;state.insightsUnavailable=unavailable;syncRefresh();
      if(same&&!wasFailing){state.insights.generatedAt=value.generatedAt;updateStatusLine();return value;}
      state.resultRange=requestRange;state.resultValue=value;setInsights(value);state.renderKey="";render();return value;
    };
    try{
      let value=null;
      try{
        const response=await fetch("/api/insights?range="+encodeURIComponent(requestRange),{cache:"no-store",signal:AbortSignal.timeout(12000)});
        if(!current())return state.insights;
        if(response.ok){const candidate=await response.json();if(!current())return state.insights;if(Array.isArray(candidate?.providers)&&(candidate.range==null||candidate.range===requestRange))value=candidate;}
      }catch{}
      if(!current())return state.insights;
      if(value){state.statsSnapshot=null;return accept(value);}
      // Keep a trusted result on failed refresh; a fallback cannot replace its coverage.
      if(state.insights&&!state.insights.fallback)throw new Error("Insights unavailable");
      try{
        const fallback=await fetch("/api/stats?background=1",{cache:"no-store",signal:AbortSignal.timeout(12000)});if(!current())return state.insights;
        if(fallback.ok){const stats=await fallback.json();if(!current())return state.insights;state.statsSnapshot=stats;return accept(normalizeStats(stats),false,true);}
      }catch{}
      if(!current())return state.insights;
      if(state.insights)throw new Error("Insights unavailable");
      if(state.snapshot?.providers){state.statsSnapshot=state.snapshot;return accept(normalizeStats(state.snapshot),false,true);}
      throw new Error("Insights unavailable");
    }catch{
      if(!current())return state.insights;
      state.loading=false;state.loadError=true;syncRefresh();state.renderKey="";render();return state.insights;
    }
  }
  function setSnapshot(snapshot,limits=null){
    state.snapshot=snapshot;state.limits=limits;
    if(state.open)syncWindows();
    if(state.open&&!state.loading&&(!state.insights||state.insights.fallback)){state.statsSnapshot=snapshot;const value=normalizeStats(snapshot);state.resultRange=fetchedRange(state.range);state.resultValue=value;setInsights(value);render();}
  }
  // Called every second: draws only when a provider's state or counted hour changed, else renews the words of its line.
  function syncWindows(){
    const none=noFiveHour();
    if(none!==state.noFiveHour){state.noFiveHour=none;syncSegments();}
    if(none&&state.range==="5h"){state.range="30d";syncSegments();state.renderKey="";void loadInsights();render();return;}
    if(!WINDOW_KEY[state.range])return;
    const key=windowsKey(state.range);if(key!==state.windowsKey){state.windowsKey=key;render();}
    const M=state.lastView?.range===state.range?state.lastView.M:null;if(M&&state.tab==="insights")InsightsPage.lines(withUse(shownWindows(state.range),M));
  }
  function setSource(source){if(typeof source==="string"&&source!==state.source){state.source=source;state.renderKey="";render();}}
  document.addEventListener("keydown",()=>{state.keyAt=Date.now();},true);
  document.addEventListener("click",event=>{
    const hotkey=event.target?.closest?.("[data-inspection-hotkey]");if(hotkey){setInspectionHotkey(hotkey.dataset.inspectionHotkey);return;}
    const tab=event.target?.closest?.("[data-dashboard-tab]");if(tab){selectTab(tab.dataset.dashboardTab);return;}
    if(event.target?.closest?.("#dashboard-refresh")){void loadInsights();return;}
    const figure=event.target?.closest?.("[data-dashboard-insight]");if(figure){setInsight(figure.dataset.dashboardInsight,figure.dataset.value==="on");return;}
    const clock=event.target?.closest?.("[data-dashboard-clock]");if(clock){setClockFormat(clock.dataset.dashboardClock);return;}
    const hold=event.target?.closest?.("[data-dashboard-lock]");if(hold){void setHoldPosition(hold.dataset.dashboardLock==="on");return;}
    const display=event.target?.closest?.("[data-dashboard-provider-display]");if(display){setProviderDisplay(display.dataset.providerName,display.dataset.dashboardProviderDisplay);return;}
    const range=event.target?.closest?.("[data-dashboard-range]");if(range){setRange(range.dataset.dashboardRange);return;}
    const metric=event.target?.closest?.("[data-dashboard-metric]");if(metric){setMetric(metric.dataset.dashboardMetric);return;}
    const action=event.target?.closest?.("[data-dashboard-action]");if(!action)return;
    const name=action.dataset.dashboardAction;
    if(name==="close")window.tokenTrackerCloseDashboard?.();
    else if(name==="set-plan")openPlanPrice(action.dataset.dashboardPlanProvider);
    else if(name==="reset-settings-manage")void openProviderManagement();
    else if(name==="debug-preview"){state.debugOpener=action;void previewDebugReport();}
    else if(name==="debug-copy")void copyDebugReport();
    else if(name==="debug-issue")openDebugIssue();
    else if(name==="debug-close")closeDebugPreview();
  });
  document.addEventListener("keydown",event=>{const tab=event.target?.closest?.("[role=tab][data-dashboard-tab]");
    if(!tab)return;
    const keys=["insights","settings"],index=keys.indexOf(tab.dataset.dashboardTab);let next=null;if(event.key==="ArrowRight")next=keys[(index+1)%keys.length];else if(event.key==="ArrowLeft")next=keys[(index+keys.length-1)%keys.length];else if(event.key==="Home")next=keys[0];else if(event.key==="End")next=keys.at(-1);if(next){event.preventDefault();selectTab(next);requestAnimationFrame(()=>$("#dashboard-tab-"+next)?.focus());}});
  document.addEventListener("change",event=>{const target=event.target;if(target?.dataset?.dashboardAction==="monitor")void chooseMonitor(target.value);if(target?.dataset?.dashboardPlan)setPlanPrice(target.dataset.dashboardPlan,target);});
  window.addEventListener("message",event=>{
    if(event.origin!==location.origin||event.source!==state.frame?.contentWindow)return;
    if(event.data?.type==="dashboard-reset-cancel")window.tokenTrackerCloseDashboard?.();
    if(event.data?.type==="dashboard-reset-height"){const height=Math.round(Number(event.data.height));if(state.frame&&Number.isFinite(height)&&height>0)state.frame.style.height=`${Math.min(1200,Math.max(24,height))}px`;}
  });
  window.addEventListener("load",()=>{state.frame=$("#dashboard-settings iframe");});
  // Focus moving into the embedded reset form blurs this window. Coming back from it is not a return to the app,
  // so Settings are not reloaded then: the reload would replace the control that keyboard focus is moving to.
  let frameFocused=false;
  window.addEventListener("blur",()=>{setTimeout(()=>{frameFocused=!!state.frame&&document.activeElement===state.frame;},0);});
  window.addEventListener("focus",()=>{if(frameFocused){frameFocused=false;return;}if(state.open&&state.tab==="settings")void loadSettings();});
  window.TokenTrackerDashboard={open,close,windowHeight,settingsHeight,setSource,setSnapshot,selectTab,render,loadSettings,state};
  if(window.__TOKEN_TRACKER_DASHBOARD_TEST__)window.__tokenTrackerDashboardTest={setHoldPosition,compactPanel,windowHeight,pageView,costAvailable,settingsHTML,statusText,normalizeStats,storedRange,setPlanPrice,setSnapshot,setSource,setRange,setMetric,setClockFormat,loadInsights,loadInsightsOnce,loadBreakdown,workNotes,debugIssueURL,previewDebugReport,copyDebugReport,openDebugIssue,chooseMonitor,setInspectionHotkey,waitForBridge,state};
})();
