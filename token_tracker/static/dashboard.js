(() => {
  const $=selector=>document.querySelector(selector);
  const RANGE_DAYS={"24h":1,"7d":7,"30d":30,all:31};
  const RANGE_NAME={"24h":"24 hours","7d":"7 days","30d":"30 days",all:"31 days"};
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
  // Clock format for chart labels: "24" gives 14:00, "12" gives 2 PM. Read live; the Insights key includes it, so a change re-labels the panel.
  const clockPref=()=>readPref("branchglanceClockFormat","12")==="24"?"24":"12";
  const clockLabel=hour=>clockPref()==="24"?`${String(hour).padStart(2,"0")}:00`:`${hour%12===0?12:hour%12} ${hour<12?"AM":"PM"}`;
/* insights-core:start */
const InsightsCore=(()=>{
const NS={'24h':24,'7d':7,'30d':30};
const KIND_TAGGED=new Map([['build','Build'],['review','Review'],['check','Check'],['research','Research'],['chore','Chore'],['design','Design'],['explore','Explore'],['lead','Lead']]);
// untagged ranges: kinds are inferred, so the labels say what the work looks like
const KIND_UNTAGGED=new Map([['lead','Your chats'],['research','Research'],['check','Check'],['review','Review'],['build','General']]);
const kindLabel=(id,tagged)=>(tagged?KIND_TAGGED:KIND_UNTAGGED).get(id)||'Other';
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
      usd:cost?cost[0]+cost[1]+cost[2]:null,past:Number(row[cols.past]),flags:Number(row[cols.flags])||0,req:Number(row[cols.requests])||0,
      peak:Number(row[cols.peak])||null,think:Number(row[cols.thinkTok])||0,thinkOf:Number(row[cols.thinkOf])||0});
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
  const agents=Array.isArray(payload.agents)?payload.agents.flatMap(([a,ci,mi,ki,hours])=>{
    const mod=mods[mi];
    if(!mod)throw new Error('insights-core: bad model index');
    const c=chatOf(ci).key,k=kindLabel(kinds[ki],tagged);
    return hours.map(h=>{const dt=new Date(Math.max(start+h*3600,ls)*1000);
      return{a,i:bucket(h,dt),at:start+h*3600,h:dt.getHours(),q:Math.floor(dt.getHours()/6),p:mod.provider,m:mod.key,k,c};});
  }):null;
  const chats=new Map([...seen.values()].map(({info,first})=>{const dt=new Date(first);
    return[info.key,{key:info.key,name:info.name??'Unnamed, '+MON(dt),provider:info.provider,group:info.group,first:dt}]}));
  const obs=payload.coverage?payload.coverage.observedFrom:null;
  const obsMs=obs==null?NaN:typeof obs==='number'?obs*1000:parseStamp(obs);
  const since=obsMs>lsMs?new Date(obsMs):null;
  return{range:name,hourly,n,buckets,since,facts,jobs,ends:jc.end!=null,breaks,agents,chats,models,tagged,coverage:payload.coverage||null,service:payload.service||null,hasKind:true};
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
        usd:cost,past:-1,flags:s&&s.costPartial?2:0,req:null});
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
  return{range,hourly,n,buckets,since:null,facts,jobs:[],breaks:null,agents:null,chats:new Map(),models,tagged:false,coverage:null,service:null,hasKind:false,modelTotals};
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
const AGENT_DIMS=new Set(['b','s','q','m','k','r','c','p','t']);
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

// What one finished job cost: failed tries are paid for by the jobs that finished. Jobs with no result, or with no
// recorded use, are left out of both sides. The value is null when nothing finished or nothing is priced.
function perJob(jobs,useCost){
  let v=0,done=0,failed=0,none=0,some=false,floor=false;
  for(const j of jobs){
    if(!j.end){none++;continue}
    if(j.t==null)continue;
    if(j.end==='finished')done++;else failed++;
    if(!useCost){v+=j.t;some=true;continue}
    if(j.usd!=null){v+=j.usd;some=true}
    if(j.usd==null||(j.flags&3))floor=true;
  }
  return{value:some&&done?v/done:null,done,failed,none,atLeast:some&&done>0&&floor};
}
// Share of the output spent thinking, over the requests that say so.
function thinking(facts){
  let n=0,of=0;
  for(const f of facts){n+=f.think||0;of+=f.thinkOf||0}
  return of>0?n/of:null;
}
// Each chat's biggest context, for the chats that have one and a name of their own.
function peaks(facts){
  const m=new Map();
  for(const f of facts)if(f.peak&&f.c!=='other'&&!f.c.startsWith('agents:'))m.set(f.c,Math.max(m.get(f.c)||0,f.peak));
  return m;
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

return{perJob,thinking,peaks,decode,decodeUsage,limitBuckets,weight,value,jobMatches,selectionValid,totals,group,rank,sum,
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
  const RESULT=["ok","mid","bad"],ENDED=[["Done","grn",30],["To fix","yel",78],["Blocked","red",134]],ENDW=134,JOBW=64,CAP=5,OWN={b:"days",s:"days",q:"days",c:"chats"};
  const still=()=>reducedMotion();
  const $=(q,r)=>r.querySelector(q),$$=(q,r)=>[...r.querySelectorAll(q)];
  const shortDate=d=>d.toLocaleDateString("en-US",{month:"short",day:"numeric"});
  const kindOfSel=s=>s.slice(0,s.indexOf(":")),arg=s=>s.slice(s.indexOf(":")+1);

  let drawn=null,host=null,view=null,root=null,pins=[],stamps=new Map(),hourlyPins=false,panels={},facts=[],total=0,cost=true,narrow=false,width=0,lastWidth=0;
  // others: what "Other models" and "Other work" stand for; folded: what is drawn folded now.
  let others={m:null,k:null},unfolded=false,folded={m:null,k:null},providers=[],partBase=[0,0,0],partShare=0,play=0,headAt=0,shown=0,countFrame=0,hovered=null,drag=0,downX=0;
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
  const modelKeyOf=f=>folded.m?.has(f.m)?"~":f.m,kindKeyOf=f=>folded.k?.has(f.k)?"~":f.k;
  const modelLabel=m=>m==="~"?"Other models":m,kindLabelOf=k=>k==="~"?"Other work":k;
  const providerOfModel=m=>M().models.get(m)?.provider||null;
  const chatName=key=>M().chats.get(key)?.name||"Other chats",chatProvider=key=>M().chats.get(key)?.provider||null;
  const bucketDate=i=>M().buckets[i]?.date;
  const bucketName=i=>{const d=bucketDate(i);return !d?"":M().hourly?clockLabel(d.getHours()):shortDate(d);};

  // A selection as a weight per fact (or job). "~" stands for the folded rows, whether or not they are listed now.
  function weight(s){
    const t=kindOfSel(s),v=arg(s);
    if(t==="m"&&v==="~")return f=>others.m?.has(f.m)?1:0;
    if(t==="k"&&v==="~")return f=>others.k?.has(f.k)?1:0;
    if(t==="r"){const[m,k]=v.split("|");return f=>(m==="~"?others.m?.has(f.m):f.m===m)&&(k==="~"?others.k?.has(f.k):f.k===k)?1:0;}
    return C.weight(s,cost);
  }
  const narrowedBy=sels=>C.combine(sels,weight);
  // One item's own figure: what the other selections leave of it. Its own dimension never hides it, so a sibling keeps a figure.
  function own(s){
    const mine=weight(s),skip=["m","k"].includes(kindOfSel(s))?[C.dim(s),"r"]:[C.dim(s)];
    const read=sels=>{const g=narrowedBy(sels),rows=[];let v=0;for(const f of facts){const x=mine(f)*g(f);if(x>0){rows.push(f);v+=value(f)*x;}}return {v,rows};};
    // A part is a share of every row, not a set of rows: with a part chosen, its share would count twice.
    const lit=kindOfSel(s)==="x"?null:read(pins);
    if(lit?.rows.length)return {...lit,sels:pins};
    const sels=pins.filter(p=>!skip.includes(C.dim(p)));
    return {...read(sels),sels};
  }
  // How many agents did one kind of work, under the same selections as its figure.
  function agentsOf(s,o){
    if(kindOfSel(s)!=="k"||!o.rows.length||pins.some(p=>kindOfSel(p)==="x"))return "";
    const mine=weight(s);
    return C.agentText(arg(s),C.agentCount(M(),[...o.sels,s],()=>{const g=narrowedBy(o.sels);return e=>mine(e)*g(e);}));
  }
  const figure=o=>({money:unpriced(o.rows)?"unpriced":o.rows.length?fmt(o.v):"none",more:o.rows.length>0&&floor(o.rows)});
  function label(s){
    const t=kindOfSel(s),v=arg(s);
    if(t==="b")return bucketName(+v);
    if(t==="s"){const[i,q]=v.split("_");return `${bucketName(+i)}, ${QUARTER[+q].toLowerCase()}`;}
    if(t==="q")return QUARTER[+v]+"s";
    if(t==="m")return modelLabel(v);
    if(t==="k")return kindLabelOf(v);
    if(t==="r"){const[m,k]=v.split("|");return `${modelLabel(m)}, ${kindLabelOf(k)}`;}
    if(t==="c")return chatName(v);
    if(t==="x")return PART[+v];
    if(t==="t"){const d=new Date(+v*1000);return "Up to "+(M().hourly?clockLabel(d.getHours()):shortDate(d));}
    return v;
  }
  const valid=s=>facts.some(f=>weight(s)(f)>0);

  const svg=(inner,w,h)=>`<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${inner}</svg>`;
  const axisLabel=v=>cost?"$"+(v%1?v.toFixed(2):v.toLocaleString("en-US")):v>=1e9?+(v/1e9).toFixed(2)+"B":v>=1e6?+(v/1e6).toFixed(2)+"M":+(v/1e3).toFixed(2)+"K";

  // ---- Each day: bars per bucket, and under each day the part of the day it fell in, on one date axis
  function daysPanel(w){
    const m=M(),hourly=m.hourly,n=m.buckets.length,rows=hourly||view.mode!=="full"?0:4;
    const gx=62,rowH=14,h=rows?84:147,ty=h+7,H=rows?ty+rows*rowH+18:h+18,slot=(w-gx)/n,bw=Math.min(slot*.74,34),x=i=>gx+i*slot+(slot-bw)/2;
    const key=f=>f.i+"|"+f.p,base=C.group(facts,key,value),index=[...Array(n).keys()];
    const sumAt=i=>providers.reduce((a,p)=>a+(base.get(i+"|"+p)||0),0);
    const max=C.nice(Math.max(...index.map(sumAt),cost?.01:1)),y=v=>(v||0)/max*(h-9);
    const limits=view.limits,hit=limits.size,cellKey=f=>f.i+"_"+f.q,cells=rows?C.group(facts,cellKey,value):new Map(),sorted=[...cells.values()].sort((a,b)=>a-b);
    const busiest=rows?C.rank(C.group(facts,f=>f.q,value))[0]?.[0]:null;
    let axis="";
    const step=hourly?6:n>7?7:1;
    for(let i=hourly||n<=7?0:Math.min(3,n-1);i<n;i+=step){
      const d=bucketDate(i),text=hourly?clockLabel(d.getHours()):narrow&&n===7&&i&&d.getDate()>1?String(d.getDate()):shortDate(d);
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
    const busy=busiest==null?"":QUARTER[busiest]+"s busiest";
    const limitNote=hit?`<span class="red" tabindex="0" data-tip="Seen by Branchglance&#10;earlier limits may be missing">hit a limit on ${hit} ${hit>1?"days":"day"}<span class="sr-only">. Days Branchglance recorded a limit, earlier ones may be missing</span></span>`:"";
    return {
      title:hourly?"Each hour":"Each day",cols:n+1,html:svg(grid+bars+heat+axis,w,H),
      say:s=>kindOfSel(s)==="b"&&limits.has(+arg(s))?', <span class="red">limit recorded</span>':"",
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
        if(kept)return top?`Most ${hourly?"at":"on"} <b>${esc(bucketName(top[0]))}</b>`:"Nothing";
        const lead=narrow&&busy?esc(busy):`<b>${fmt(total/n)}</b> ${hourly?"an hour":"a day"}${busy?`<span class="i-busy">, ${busy.toLowerCase()}</span>`:""}`;
        return lead+(limitNote?", "+limitNote:"");
      }};
  }

  // ---- Chats: cost per chat; the pale end is what was spent once that chat was past 100K
  const longRow=f=>f.p==="Claude"&&f.past===1;
  // The Chats card answers two questions: which chats cost most, and which grew longest.
  let longest=false;
  const chatTabs=()=>`<button type="button" class="i-tab" data-i="chats" aria-pressed="${!longest}">Chats</button><button type="button" class="i-tab" data-i="longest" aria-pressed="${longest}">Longest</button>`;
  function longestPanel(){
    const max=Math.max(1,...C.peaks(facts).values());
    return {
      title:"Chats",tabs:chatTabs(),cols:1,html:"",id:null,
      say:(s,short)=>{const v=C.peaks(facts).get(arg(s));return v?`${short?"":", "}biggest context ${C.tokens(v)}`:short?"size not recorded":", size not recorded";},
      place(s){const all=C.rank(C.peaks(facts)),n=all.findIndex(x=>x[0]===arg(s))+1;return n?`<b>${C.tokens(all[n-1][1])}</b>, ${n===1?"the longest":`${n} of ${all.length}`}`:"Size not recorded";},
      paint(g){
        // By the selections alone: use on an unpriced model has no amount, but its size is known. A size has no parts either.
        const sels=pins.filter(p=>kindOfSel(p)!=="x"),w=narrowedBy(sels),lit=C.peaks(facts.filter(f=>w(f)>0)),h=narrowedBy(sels.filter(p=>C.dim(p)!=="c")),listed=C.peaks(facts.filter(f=>h(f)>0));
        const chosen=pins.filter(p=>kindOfSel(p)==="c").map(arg),ranked=C.rank(listed);
        let top=ranked.slice(0,CAP);
        const missing=chosen.filter(k=>!top.some(x=>x[0]===k)).slice(0,CAP);
        if(missing.length)top=[...top.filter(x=>chosen.includes(x[0])),...top.filter(x=>!chosen.includes(x[0]))].slice(0,CAP-missing.length).sort((a,b)=>b[1]-a[1]).concat(missing.map(k=>[k,listed.get(k)||0]));
        const id=JSON.stringify(top.map(x=>x[0])),body=$(".i-b",this.el);
        if(this.id!==id){
          this.id=id;
          body.innerHTML=top.map(([key])=>`<div class="li" data-s="c:${esc(key)}"><div><span>${esc(chatName(key))}</span><b></b></div><u style="--c:${colorOf(chatProvider(key))}"><i class="gh"></i><i class="gh"></i><i></i><i></i></u></div>`).join("")||'<p class="i-none">No chat sizes in this range.</p>';
          roving(this.el);
        }
        $$(".li",body).forEach((e,i)=>{
          const [key,v]=top[i],on=lit.get(key)||0,at=n=>n/max*100+"%",cut=Math.min(v,1e5),bars=$$("u i",e);
          [[0,cut],[cut,v-cut],[0,Math.min(on,1e5)],[Math.min(on,1e5),Math.max(0,on-1e5)]].forEach(([a,b],q)=>{bars[q].style.left=at(a);bars[q].style.width=at(b);});
          e.classList.toggle("no",!on);
          const money=v?C.tokens(v):"unknown";$("b",e).textContent=money;describe(e,money,false,"biggest context "+money);
        });
        const unknown=new Set(facts.filter(f=>h(f)>0&&f.c!=="other"&&!f.c.startsWith("agents:")&&!listed.has(f.c)).map(f=>f.c)).size;
        return unknown?`<span tabindex="0" data-i="sizes" data-tip="Biggest context each chat reached, its agents left out&#10;Codex doesn't record it">${unknown.toLocaleString("en-US")} unknown</span>`:"";
      }};
  }
  function chatsPanel(){
    const all=C.rank(C.group(facts,f=>f.c,value)),max=all[0]?.[1]||1,whole=new Map(all),long=C.group(facts.filter(longRow),f=>f.c,value),verb=()=>cost?"spent":"used";
    return {
      title:"Chats",tabs:chatTabs(),cols:1,html:"",id:null,
      say(s,short){
        const key=arg(s);
        if(chatProvider(key)==="Codex")return short?"size not recorded":"Size not recorded";
        // The same rows and selections as the chat's figure.
        const o=own(s),g=narrowedBy(o.sels),mine=weight(s),past=o.rows.filter(longRow).reduce((a,f)=>a+value(f)*mine(f)*g(f),0);
        return `<span class="pe">${C.pct(past/(o.v||1))} ${short?"":verb()+" "}past 100K</span>`;
      },
      paint(g){
        const lit=C.group(facts,f=>f.c,g),litLong=C.group(facts.filter(longRow),f=>f.c,g);
        const h=narrowedBy(pins.filter(p=>C.dim(p)!=="c")),listed=C.group(facts,f=>f.c,f=>value(f)*h(f)),chosen=pins.filter(p=>kindOfSel(p)==="c").map(arg);
        let top=(pins.some(p=>C.dim(p)!=="c")?C.rank(listed):all).slice(0,CAP);
        // A chosen chat stays on the list, taking the place of the smallest unchosen one.
        const missing=chosen.filter(k=>!top.some(x=>x[0]===k));
        if(missing.length){
          const room=Math.max(0,CAP-missing.length-top.filter(x=>chosen.includes(x[0])).length),others=new Set(top.filter(x=>!chosen.includes(x[0])).slice(0,room).map(x=>x[0]));
          top=[...top.filter(x=>chosen.includes(x[0])||others.has(x[0])),...missing.map(k=>[k,0])].slice(0,CAP);
        }
        const id=JSON.stringify(top.map(x=>x[0]));
        if(this.id!==id){
          this.id=id;
          const body=$(".i-b",this.el),was=new Map($$(".li",body).map(e=>[e.dataset.s,e.getBoundingClientRect().top]));
          body.innerHTML=top.map(([key])=>`<div class="li" data-s="c:${esc(key)}"><div><span>${esc(chatName(key))}</span><b></b></div><u style="--c:${colorOf(chatProvider(key))}"><i class="gh"></i><i class="gh"></i><i></i><i></i></u></div>`).join("");
          roving(this.el);
          if(was.size&&!still())for(const e of $$(".li",body)){
            const o=was.get(e.dataset.s),now=e.getBoundingClientRect().top;
            if(o===undefined)e.animate?.([{opacity:0,transform:"translateY(8px)"},{}],{duration:260,easing:EO});
            else if(Math.abs(o-now)>1)e.animate?.(o<now?[{transform:`translateY(${o-now}px)`,opacity:1},{opacity:.15,offset:.4},{}]:[{transform:`translateY(${o-now}px)`},{}],{duration:320,easing:EO});
          }
        }
        $$(".li",this.el).forEach((e,i)=>{
          const key=top[i][0],v=lit.get(key)||0,l=litLong.get(key)||0,v0=whole.get(key)||0,l0=long.get(key)||0,at=n=>n/max*100+"%",bars=$$("u i",e);
          [[0,v0-l0],[v0-l0,l0],[0,v-l],[v-l,l]].forEach(([a,b],q)=>{bars[q].style.left=at(a);bars[q].style.width=at(b);});
          e.classList.toggle("no",!v);
          const {money,more}=figure(own("c:"+key));
          $("b",e).textContent=money+(more?"+":"");describe(e,money,more);
        });
        if(!C.sum(lit))return "Nothing";
        const sumOf=(map,keys)=>keys.reduce((a,[key])=>a+(map.get(key)||0),0);
        const claude=top.filter(([key])=>chatProvider(key)!=="Codex"),base=sumOf(lit,claude);
        const codexShown=top.some(([key])=>chatProvider(key)==="Codex"&&lit.get(key));
        // "<1%" here: "under 1%" is cut off beside the title.
        if(base)return `<span class="pe" tabindex="0" data-i="past" data-tip="Share of ${codexShown?"Claude":"these chats'"} ${cost?"cost":"use"}&#10;with over 100K of context">${C.pct(sumOf(litLong,claude)/base).replace("under ","&lt;")} past 100K</span>`;
        // "100%" is cut off beside the title, and "All" is only said when it is all.
        const share=sumOf(lit,top)/(C.sum(lit)||1),shown=new Set(top.map(([key])=>key)),complete=[...lit].every(([key,n])=>!(n>0)||shown.has(key));
        return `<b>${complete?"All":C.pct(Math.min(share,.99)).replace("under ","&lt;")}</b> of ${pins.every(p=>kindOfSel(p)==="p")?"Codex":cost?"this cost":"this use"}`;
      }};
  }

  // ---- Models, work and results: which model did which work, and how that work ended
  // One line per model and kind, as thick as its spend. Names and amounts are plain text at its ends.
  const LINE=3,LIGHTS=7,LIGHT_MS=2300,LIGHT_GAP=170,TAIL=120;
  let light=null,lineFrame=0,hoverWork=false,fresh=true,flows=[],span=[0,0];
  function workPanel(w){
    const m=M(),jobs=m.jobs,tagged=m.tagged,results=tagged&&jobs.length>=6,few=jobs.length<6,nar=narrow;
    const key=f=>modelKeyOf(f)+"|"+kindKeyOf(f),edges=C.group(facts,key,value),byModel=C.group(facts,modelKeyOf,value),byKind=C.group(facts,kindKeyOf,value);
    // A model or kind whose use is all unpriced has no amount to draw but keeps its block, marked "unpriced".
    for(const f of facts)if(f.t>0)for(const[map,k]of [[byModel,modelKeyOf(f)],[byKind,kindKeyOf(f)]])if(!map.has(k))map.set(k,0);
    // By spend; the rows that stand for "everything else" come last.
    const rest=k=>k==="~"||k==="Other",order=map=>[...map].sort((a,b)=>rest(a[0])-rest(b[0])||b[1]-a[1]).map(x=>x[0]);
    const mo=order(byModel),ko=order(byKind);
    // Listed out, the models take as many rows as they need, plus one to fold them again.
    const open=unfolded&&Boolean(others.m),modelRows=mo.length+(open?1:0),size=list=>list===mo?modelRows:list.length;
    // Column names sit in a line of their own above the rows.
    const rcol=results&&!nar&&w>=640,rows=Math.max(modelRows,ko.length),HEAD=nar?0:20,H=nar?rows*40:open?Math.max(CAP,rows)*27:CAP*27,pitch=nar?40:Math.min(38,H/rows),bh=nar?34:22;
    // Agent counts get their own right-hand column; on a narrow page they share the amount's line, if it has room.
    const cw=m.agents&&!nar?84:0,jw=rcol&&jobs.some(j=>j.end&&j.t!=null)?JOBW:0;
    const lw=nar?Math.max(112,Math.round(w*.3)):162,kw=nar?Math.max(98,Math.round(w*.26)):142+cw,rw=rcol?ENDW+jw:0,x1=w-kw-(rw?rw+14:0);
    // The shorter side sits centred against the longer one.
    const top=(list,n)=>HEAD+(H-size(list)*pitch)/2+list.indexOf(n)*pitch+(pitch-bh)/2,cy=(list,n)=>top(list,n)+bh/2;
    const providerOf=n=>n==="~"?null:providerOfModel(n);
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
    const cx=(lw+x1)/2,wires=new Map(list.map(e=>[e.k,{...e,d:`M${lw} ${e.p}C${cx} ${e.p} ${cx} ${e.q} ${x1} ${e.q}`}]));
    // A floor's "+" sits in the gap beside the figures, so digits and names stay put. Without results the kinds end at the edge.
    const hangs=t=>!nar&&(t==="m"||rcol);
    const block=(names,t,x,bw)=>names.map(n=>{
      const y=top(names,n),name=t==="m"?modelLabel(n):kindLabelOf(n),own=facts.filter(f=>(t==="m"?modelKeyOf:kindKeyOf)(f)===n),tail=t==="k"?cw:0,max=Math.floor((bw-tail-(nar?0:unpriced(own)?72:floor(own)&&!hangs(t)?66:58))/7.2);
      // A narrow column too small for both keeps the count in the tooltip.
      const agents=t==="k"&&m.agents&&(!nar||bw>=120)?`<text class="ct e2" x="${x+bw}" y="${y+(nar?32:16)}"></text>`:"";
      const tint=t==="m"&&providerOf(n)?` style="fill:${textOf(providerOf(n))}"`:"";
      return `<g class="lb" data-s="${t}:${esc(n)}"${n==="~"&&t==="m"?' aria-expanded="false"':""}><rect class="hit" x="${x}" y="${y}" width="${bw}" height="${bh}"/><text class="nn" x="${x}" y="${y+16}"${tint}>${esc(name.length>max?name.slice(0,max-1)+"…":name)}</text><text class="v${nar?"":" e2"}" x="${nar?x:x+bw-tail}" y="${y+(nar?32:16)}"></text>${agents}</g>`;
    }).join("");
    const lessY=HEAD+(H-modelRows*pitch)/2+mo.length*pitch+(pitch-bh)/2;
    const less=open?`<g class="i-fold" data-i="fold" tabindex="0" role="button" aria-expanded="true" aria-label="Show fewer models"><rect class="hit" x="0" y="${lessY}" width="${lw-10}" height="${Math.max(24,bh)}"/><text x="0" y="${lessY+16}">Show fewer</text></g>`:"";
    // Lines soften into the text at both ends.
    const ink=p=>`url(#i-ink-${PROVIDERS.indexOf(p)+1})`;
    const inks=[null,...PROVIDERS].map((p,i)=>`<linearGradient id="i-ink-${i}" gradientUnits="userSpaceOnUse" x1="${lw}" x2="${x1}" y1="0" y2="0">${[[0,.15],[.16,1],[.84,1],[1,.15]].map(([at,o])=>`<stop offset="${at}" style="stop-color:${p?colorOf(p):"#98a3c7"};stop-opacity:${o}"/>`).join("")}</linearGradient>`).join("");
    const heads=nar?"":[[0,"Model",""],[x1+10,"Work",""],...(jw?[[w-rw+jw-14,"Per job"," e2"]]:[]),...(rcol?ENDED.map(([name,,edge])=>[w-ENDW+edge,name," e2"]):[])].map(([x,name,cls])=>`<text class="x${cls}" x="${x}" y="11">${name}</text>`).join("");
    // Small flows are drawn first and fainter, so the big ones read at a glance.
    const flow=svg(`<defs>${inks}</defs>`+[...wires.values()].reverse().map(r=>`<g data-s="r:${esc(r.k)}" style="--o:${(.42+.58*Math.sqrt(r.v/big)).toFixed(2)}"><path class="gh" stroke="${ink(r.c)}" stroke-width="${thick(r.v).toFixed(2)}" d="${r.d}"/><path class="hit" d="${r.d}"/><path class="lt rb" data-r="${esc(r.k)}" stroke="${ink(r.c)}" d="${r.d}"/></g>`).join("")
      +'<g class="i-fl" aria-hidden="true"></g>'+block(mo,"m",0,lw-10)+block(ko,"k",x1+10,kw-10)+less+heads,w,H+HEAD);
    // How each kind's jobs ended, in figures under the column names.
    const count=(k,on)=>RESULT.map(r=>jobs.filter(j=>kindKeyOf(j)===k&&j.r===r&&on(j)).length),tot=a=>a[0]+a[1]+a[2];
    const jobKinds=results?ko.filter(k=>tot(count(k,()=>true))):[];
    const found=on=>jobs.filter(j=>j.v&&on(j)).reduce((a,j)=>a.map((v,i)=>v+j.v[i]),[0,0,0]);
    const resultRows=rcol?jobKinds.map(k=>`<div class="rs" data-s="k:${esc(k)}" style="top:${top(ko,k)}px;width:${rw}px">${ENDED.map(([,color,edge])=>`<b class="${color}" style="right:${ENDW-edge}px"></b>`).join("")}${jw?`<em class="pj" style="right:${ENDW+14}px"></em>`:""}</div>`).join(""):"";
    // Parts of an answer do not narrow jobs.
    const matches=sels=>{const g=narrowedBy(sels.filter(p=>kindOfSel(p)!=="x"));return j=>g(j)>0;};
    // A lead never reports a result, so it isn't one that is missing.
    const each=(k,on)=>C.perJob(jobs.filter(j=>kindKeyOf(j)===k&&(j.end||j.k!=="Lead")&&on(j)),cost),eachText=p=>p.value==null?"unpriced":fmt(p.value)+(p.atLeast?"+":"");
    const jobText=p=>`${p.done} finished, ${p.failed} not${p.none?`, ${p.none} no result`:""}`;
    // Where more than a fifth of the jobs have no result, the figure rests on the others, so the page says so.
    const gaps=p=>p.none>.2*(p.done+p.failed+p.none);
    const SEVERITY=["serious","medium","minor"],problems=n=>n===1?"problem":"problems";
    const reviewText=(v,short)=>`${short?"":"Problems found: "}<span class="red">${v[0]} serious</span>, ${v[1]} medium, ${v[2]} minor`;
    const counts=a=>[[a[0],"grn","done"],[a[1],"yel","to fix"],[a[2],"red","blocked"]].filter(x=>x[0]).map(([n,c,t])=>`<span class="${c}">${n} ${t}</span>`).join(", ");
    return {
      title:results?nar?w<340?"Work":"Models and work":"Models, work and results":tagged||nar||few?"Models and work":"Models and agents",cols:1,html:`<div class="wk">${flow}${resultRows}</div>`,
      say(s,short){
        const t=kindOfSel(s);if(!results||(t!=="k"&&t!=="r"))return "";
        const other=matches(own(s).sels),mine=weight(s),on=j=>other(j)&&mine(j)>0;
        const v=found(on),ended=t==="k"?counts(count(arg(s),other)):"";
        // The tooltip has room for one: the worst finding, or the worst way a job ended.
        if(short){
          const p=t==="k"&&jw?each(arg(s),other):null;
          if(p?.done)return `${p.done} of ${p.done+p.failed} finished`;
          if(arg(s).split("|").pop()==="Review"&&tot(v)){const i=v.findIndex(Boolean);return `<span${i?"":' class="red"'}>${v[i]} ${SEVERITY[i]}</span> ${problems(v[i])}`;}
          if(t!=="k")return "";
          const n=count(arg(s),other),i=[2,1,0].find(x=>n[x]);
          return i===undefined?"":`<span class="${["grn","yel","red"][i]}">${n[i]} ${["done","to fix","blocked"][i]}</span>`;
        }
        return arg(s).split("|").pop()==="Review"&&tot(v)?`, found <span class="red">${v[0]} serious</span>, ${v[1]} medium, ${v[2]} minor`:ended&&", "+ended;
      },
      paint(g,kept){
        const lit=C.group(facts,key,g),mm=C.group(facts,modelKeyOf,g),kk=C.group(facts,kindKeyOf,g);
        // A partly chosen flow lights that share of its thickness.
        for(const e of $$("[data-r]",this.el)){
          const r=wires.get(e.dataset.r),v=lit.get(e.dataset.r)||0;
          e.style.strokeWidth=(v?Math.min(thick(r.v),Math.max(.9,thick(r.v)*v/r.v)):0).toFixed(2);
        }
        const before=flows.map(r=>r.d).join();
        flows=C.rank(lit).filter(x=>x[1]>0&&wires.has(x[0])).slice(0,LIGHTS).map(([k])=>({...wires.get(k),w:thick(wires.get(k).v)}));
        if(hoverWork&&!play&&before!==flows.map(r=>r.d).join())pulse(Infinity);
        for(const e of $$(".lb",this.el)){
          const id=e.dataset.s,n=arg(id),model=id[0]==="m",v=(model?mm:kk).get(n)||0,all=facts.filter(f=>(model?modelKeyOf:kindKeyOf)(f)===n);
          e.classList.toggle("no",!v&&(kept||!unpriced(all)));
          const o=own(id),{money,more}=figure(o),agents=agentsOf(id,o),slot=$(".ct",e);
          $(".v",e).textContent=money+(more?"+":"");$(".v",e).setAttribute("dx",more&&hangs(id[0])?8:0);const p=!model&&jw?each(n,matches(o.sels)):null;
          describe(e,money,more,[agents,p?.done?`${eachText(p)} per finished job, ${jobText(p)}`:""].filter(Boolean).join(", "));
          if(slot)slot.textContent=agents;
        }
        const on=matches(pins),ended=RESULT.map(r=>jobs.filter(j=>j.r===r&&on(j)).length);
        for(const e of $$(".rs",this.el)){
          const k=arg(e.dataset.s),c=count(k,on);
          e.classList.toggle("no",kept&&!tot(c));
          $$("b",e).forEach((q,i)=>{q.textContent=c[i].toLocaleString("en-US");q.classList.toggle("zero",!c[i]);});
          const slot=$(".pj",e),p=slot&&each(k,on),priced=p&&p.done>0;
          if(slot){
            slot.textContent=priced?eachText(p):"";slot.classList.toggle("part",priced&&gaps(p));
            if(priced)slot.dataset.tip=`${eachText(p)} per finished job\n${jobText(p)}`;else delete slot.dataset.tip;
          }
        }
        const a=C.rank(mm)[0],b=C.rank(kk)[0];
        this.el.style.setProperty("--gl",a&&providerOf(a[0])==="Codex"?"108 114 255":"232 129 63");
        if(!a)return "Nothing";
        const work=pins.filter(p=>p[0]==="k"||p[0]==="r");
        const v=found(on),reviews=results&&work.length&&work.every(p=>p.endsWith("Review"))&&tot(v)>0;
        // The columns already say how jobs ended, so the head says what the reviews found.
        const serious=rcol?v[0]:0,open=rcol&&m.ends?[...new Set(jobs.map(kindKeyOf))].map(k=>each(k,on)).filter(gaps).reduce((a,p)=>a+p.none,0):0;
        const said=[reviews?reviewText(v,narrow||open>0):serious?`Reviews found <span class="red">${serious.toLocaleString("en-US")} serious</span> ${problems(serious)}`:"",
          open?`<span tabindex="0" data-i="open-jobs" data-tip="${jw?"Per job leaves them out":"Nothing per job yet"}&#10;Some may still be running">${open.toLocaleString("en-US")} ${open===1?"job has":"jobs have"} no result</span>`:""].filter(Boolean);
        if(said.length)return said.join(", ");
        if(results)return counts(ended)||"No finished jobs";
        if(!b)return "";
        if(pins.some(p=>p[0]==="m"))return `Mostly <b>${esc(kindLabelOf(b[0]))}</b>`;
        if(nar)return `Mostly <b>${esc(modelLabel(a[0]))}</b>`;
        const doing=C.rank(C.group(facts.filter(f=>modelKeyOf(f)===a[0]),kindKeyOf,g))[0]?.[0];
        return `Mostly <b>${esc(modelLabel(a[0]))}</b>${doing&&doing!=="Other"&&doing!=="~"?`, on ${esc(kindLabelOf(doing).toLowerCase())}`:""}`;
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
    const folds=list.length>CAP,open=folds&&unfolded,shownRows=open?list.slice():list.slice(0,CAP);
    if(folds&&!open)shownRows[CAP-1]={fold:true,name:"Other models",provider:null,v:list.slice(CAP-1).reduce((a,m)=>m.v==null?a:(a||0)+m.v,null),partial:list.slice(CAP-1).some(m=>m.partial||m.v==null)};
    const max=Math.max(...shownRows.map(m=>m.v||0),1e-9);
    const html=`<div class="i-totals">${shownRows.map(m=>`<div><span style="color:${textOf(m.provider)}">${m.fold?'<button type="button" class="i-less" data-i="fold" aria-expanded="false">Other models</button>':esc(m.name)}</span><i><u style="width:${(m.v||0)/max*100}%;--c:${colorOf(m.provider)}"></u></i><b>${m.v==null?"unpriced":(cost&&m.partial?"at least ":"")+fmt(m.v)}</b></div>`).join("")}${open?'<button type="button" class="i-less" data-i="fold" aria-expanded="true">Show fewer</button>':""}</div>`;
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
      for(const cut of ["cut1","cut2","cut3"]){if(e.firstElementChild.offsetWidth<=e.clientWidth+.5)break;e.classList.add(cut);}
    }
    // Output is usually a sliver: its label runs on over the next bar when that bar's own label leaves room.
    const [out,next]=items;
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
  // Two notes under the parts: how much of the output was thinking, and what coming back after a break cost.
  function underParts(mine,g){
    const think=C.thinking(mine),b=M().breaks,rows=b?b.rows.filter(f=>g(f)>0):[],known=rows.filter(f=>!cost||f.usd!=null),v=known.reduce((a,f)=>a+value(f)*g(f),0),share=b?.requests?b.tracked/b.requests:0;
    // A model with only a base price makes its breaks a floor as well.
    const base=cost&&rows.some(r=>facts.some(f=>f.m===r.m&&f.flags&2));
    const said=mine.reduce((a,f)=>a+f.thinkOf,0),out=mine.reduce((a,f)=>a+(f.tok?f.tok[0]:0),0),times=rows.reduce((a,f)=>a+f.n,0);
    return `<div style="flex-basis:${partShare}%">`+(think==null?"":`<span tabindex="0" data-i="thinking" data-tip="Output spent thinking&#10;${said<out*.995?`known for ${C.pct(said/out)} of the output`:"known for all of the output"}">${C.pct(think)} thinking</span>`)+"</div>"
      // Until most requests carry the count, the figure is only a floor.
      +(v>0?`<span tabindex="0" data-i="breaks" data-tip="Old text re-sent ${times.toLocaleString("en-US")} ${times===1?"time":"times"}&#10;Claude only, ${C.pct(share)} checked">${fmt(v)}${share<.8||known.length<rows.length||base?"+":""} after breaks over 1 hour</span>`:"");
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
    for(const id in panels){const head=panels[id].paint(g,kept);heads[id]=one&&OWN[kindOfSel(one)]===id?place(one,id):head;}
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
    const under=$(".i-under",root);if(under)rewrite(under,underParts(mine,whole));
    const me=new Set(pins);
    for(const p of pins){
      if(p[0]==="r"){const[m,k]=arg(p).split("|");me.add("m:"+m);me.add("k:"+k);}
      if(p[0]==="m"&&folded.m?.has(arg(p)))me.add("m:~");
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
      :`<span>${esc(unit(facts))}</span>${note()}${planHTML()}`;
    hl.innerHTML=`<b>${empty?"No match":unknown?"unpriced":fmt(v)+(more?"+":"")}</b>`+(empty?'<span>No usage has all of these</span>':"")+tail;
    if(empty){cancelAnimationFrame(countFrame);countFrame=0;shown=0;}else if(!unknown)count(v,more?"+":"");
    // What the pointer is on may be gone, or a price may have nothing left to say.
    if(hovered)hovered.isConnected&&(hovered.dataset.s!=null||hovered.dataset.tip!=null)?tipShow():over(null);
    // With nothing left by the selections there is nothing to replay.
    if(!play)replayButton();
  }
  // A kept item's value is already in the total, so its own panel says where it ranks.
  function place(s,id){
    if(panels[id].place)return panels[id].place(s);
    const t=kindOfSel(s),key={b:f=>f.i,c:f=>f.c,s:f=>f.i+"_"+f.q,q:f=>f.q}[t],ranked=C.rank(C.group(facts,key,value));
    const n=ranked.findIndex(x=>String(x[0])===arg(s))+1;
    if(!n)return "";
    const suffix=n%100>10&&n%100<14?"th":["th","st","nd","rd"][n%10]||"th",what={b:M().hourly?" hour":" day",s:" part of a day",c:" chat",q:" part of the day"}[t],word="sq".includes(t)?"busiest":"biggest";
    const lead=n===1?`<b>${word[0].toUpperCase()+word.slice(1)}</b>`:`<b>${n}${suffix}</b> ${word}`;
    const extra=panels[id].say?.(s)||"";
    return lead+what+(t==="c"?narrow?", "+extra.replace("Size","size"):"":extra);
  }
  // A head too long for its panel drops the busiest part of the day; the white row label still shows it.
  const head=(id,html)=>{const el=panels[id]?.el,a=el&&$(".i-a",el);if(!a)return;rewrite(a,html??panels[id].a??"");if(a.scrollWidth>a.clientWidth)$(".i-busy",a)?.remove();};
  // The pointer or keyboard preview of one item: its own figures in one small tooltip. Nothing else changes.
  let tipAt=null;
  function tipHTML(item){
    const s=item.dataset.s,o=own(s),{money,more}=figure(o),known=money!=="unpriced"&&money!=="none",part=kindOfSel(s)==="x";
    const extra=(panels[item.closest(".i-p")?.dataset.id]?.say?.(s,true)||"").replace(/^, /,"");
    // A count already beside the row is not said again, and a part of an answer shows its own share.
    const agents=item.classList.contains("rs")||$(".ct",item)?.textContent?"":agentsOf(s,o);
    const name=label(s),figureText=money+(more?"+":""),facts=[more?"partly priced":"",known&&!part?`${C.pct(total?o.v/total:0)} of total`:"",part?PART_FACT[+arg(s)]+($(".sh,.brk",item)?", drawn short":""):"",agents,extra].filter(Boolean).slice(0,2);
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
    const line=tipAt&&hovered.dataset.s?.startsWith("r:"),x=((tipAt?tipAt.x:box.left+box.width/2)-page.left)/scale;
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
    const mine=chosenFacts(),[start,end]=ends(facts),[first,last]=ends(mine),all={"30d":7000,"7d":5000,"24h":3500}[M().range];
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
  // "Other models" opens in place to list them, and closes again. It is not a filter.
  function expand(){
    unfolded=!unfolded;over(null);draw(0);
    // The page scrolls once the list is longer; show what just appeared.
    if(unfolded)host.scrollTo?.({top:host.scrollHeight,behavior:still()?"auto":"smooth"});
  }
  const relight=()=>pulse(hoverWork?Infinity:1);
  function pick(s,target){
    if(s==="m:~"){expand();return;}
    if(!pins.includes(s)&&!valid(s))return;
    pins=C.toggle(pins,s);remember();
    const box=target?.getBoundingClientRect?.();
    if(box)wave={t:performance.now(),x:box.left+box.width/2,y:box.top+box.height/2};
    paint();wakeLight();relight();
  }
  // A kept day stays the same day when the data moves under it. An hour never turns into a day, nor a day into an hour.
  function remember(){hourlyPins=M().hourly;stamps=new Map(pins.filter(p=>C.dim(p)==="b").map(p=>[p,bucketDate(parseInt(arg(p),10))?.getTime()]));}
  // After new data, a selection stays unless its item has gone.
  function restorePins(){
    pins=pins.flatMap(p=>{
      const t=kindOfSel(p);let s=p;
      if(t==="t")return [];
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
      const all=event.target.closest("[data-i=all]"),chip=event.target.closest("[data-i=drop]"),fold=event.target.closest("[data-i=fold]");
      const item=event.target.closest("[data-s]"),other=event.target.closest("button");
      if(play){stop();if(all||(!other&&!item))return;}
      if(all){clearPins();return;}
      if(chip){drop(+chip.dataset.drop,chip);return;}
      if(fold){expand();return;}
      const tab=event.target.closest(".i-tab");
      if(tab){const next=tab.dataset.i==="longest";if(next!==longest){longest=next;draw(0);}return;}
      if(other)return;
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
    el.addEventListener("focusin",event=>{if(root&&event.target.matches?.("[data-s]:focus-visible,[data-tip]:focus-visible"))over(event.target);});
    el.addEventListener("focusout",()=>{if(root)over(null);});
    el.addEventListener("keydown",event=>{
      const fold=event.target.closest("g[data-i=fold]");
      if(fold&&(event.key==="Enter"||event.key===" ")){event.preventDefault();event.stopPropagation();expand();return;}
      const item=event.target.closest("[data-s]");if(!item||!panels.days)return;
      if(event.key==="Enter"||event.key===" "){event.preventDefault();event.stopPropagation();pick(item.dataset.s,item);return;}
      const group=item.closest(".i-p,.i-hero"),list=$$("[data-s]:not(.rs)",group),i=list.indexOf(item),up=panels[group.dataset.id]?.cols||1;
      const step={ArrowRight:1,ArrowLeft:-1,ArrowDown:up,ArrowUp:-up}[event.key];
      if(!step)return;
      event.preventDefault();event.stopPropagation();
      const next=list[i+step];
      if(next){item.setAttribute("tabindex","-1");next.setAttribute("tabindex","0");next.focus();}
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
  const TIPBOX='<div class="i-tip" role="tooltip" aria-hidden="true" hidden></div>';
  const panel=(id,p,full)=>`<section class="i-p${full?" full":""}" data-id="${id}"><div class="i-h">${p.tabs?`<span class="t" role="group" aria-label="Chats by">${p.tabs}</span>`:`<span class="t">${esc(p.title)}</span>`}<span class="i-a"></span></div><div class="i-b">${p.html}</div><span class="glo" aria-hidden="true"><u></u></span><span class="o" aria-hidden="true"></span><span class="e" aria-hidden="true"><u></u></span></section>`;
  function skeleton(){
    const blank=(id,title,full)=>panel(id,{title,html:""},full);
    return `<div class="iw loading" aria-busy="true"><div class="i-hero dash-hero dash-hero-loading"><div class="i-hl"><b class="i-blank" aria-hidden="true"></b></div></div><div class="i-g">${blank("days","Each day")}${blank("chats","Chats")}${blank("work","Models, work and results",true)}</div></div>`;
  }
  function drawWaiting(){if(waiting!==null&&view&&host?.clientWidth)draw(waiting);}
  function draw(how){
    waiting=null;
    if(!host||!view)return;
    const active=host.contains?.(document.activeElement)?document.activeElement:null,focused=active?.dataset?.s,keptButton=active?.dataset?.i,onHint=active?.dataset?.tip;
    hovered=null;
    const glow=new Map(lights.map(s=>[s.el.dataset?.id,s]));
    drawn={M:view.M,key:keyOf(view),frame:keyOf(view,null)};
    lastWidth=host.clientWidth||0;width=(lastWidth||720)-32;narrow=width<600;panels={};lights=[];
    if(!view.M){root=null;facts=[];total=0;host.innerHTML=view.loading?skeleton():"";root=host.firstElementChild||null;replayButton();return;}
    facts=M().facts;total=facts.reduce((a,f)=>a+value(f),0);
    const byProvider=C.group(facts,f=>f.p,f=>f.t);
    providers=[...PROVIDERS.filter(p=>byProvider.has(p)),...[...byProvider.keys()].filter(p=>!PROVIDERS.includes(p))];
    // Past five models or five kinds, the smallest share one row.
    // Review always keeps its own row: it carries what the reviews found.
    const fold=key=>{const ranked=C.rank(C.group(facts,key,f=>f.t));if(ranked.length<=CAP)return null;const i=ranked.findIndex(x=>x[0]==="Review");if(i>=CAP-1)ranked.splice(CAP-2,0,...ranked.splice(i,1));return new Set(ranked.slice(CAP-1).map(x=>x[0]));};
    others={m:view.mode==="full"?fold(f=>f.m):null,k:view.mode==="full"?fold(f=>f.k):null};
    folded={m:unfolded?null:others.m,k:others.k};
    restorePins();
    const state=`iw${narrow?" nar":""}`;
    if(!facts.some(f=>f.t>0)){
      pins=[];
      const more=M().range==="30d"?"":' <button type="button" class="dash-link" data-dashboard-range="30d">Show 30 days</button>';
      host.innerHTML=`<div class="${state} empty"><div class="i-hero dash-hero"><p class="i-empty">No usage in this range.${more}</p>${note()}</div>${TIPBOX}</div>`;
      root=host.firstElementChild;replayButton();return;
    }
    const full=view.mode==="full",w=width-28,half=narrow?w:width-264-28;
    panels={days:daysPanel(half),chats:full?longest?longestPanel():chatsPanel():chatsOff(),work:full?workPanel(w):modelsOff()};
    const values=C.group(facts,f=>f.p,value);
    partBase=full?PART.map((_,i)=>facts.reduce((a,f)=>a+value(f)*C.weight("x:"+i,cost)(f),0)):[0,0,0];
    const bar=(cls,s,flex,color,extra="")=>`<i ${s?`data-s="${esc(s)}" `:""}style="flex:${flex} 1 0;--c:${color}"><u></u>${extra}</i>`;
    // Cached input is most of every range, so past half the bar it is drawn shorter, marked and said; the figures stay true.
    const drawnPart=C.drawnShares(partBase),widths=drawnPart.widths.map(x=>+(x*100).toFixed(3));partShare=widths[0];
    const hero=`<div class="i-hero dash-hero"><h2 class="sr-only">${cost?"API-equivalent cost":"Tokens"} over ${M().range==="24h"&&!M().hourly?"today":RANGE_NAME[M().range]}</h2><div class="i-hl"></div>`
      +`<div class="i-pv">${providers.map(p=>`<div data-s="p:${esc(p)}"><span style="color:${textOf(p)}">${esc(p)}</span><b></b></div>`).join("")}</div>`
      +`<div class="i-sp">${providers.map(p=>bar("sp","p:"+p,values.get(p)||0,colorOf(p))).join("")}</div>`
      +(full?`<div class="i-px">${PART.map((_,i)=>`<div data-s="x:${i}" style="color:${PART_TEXT[i]};flex:${widths[i]} 1 0"><span><em>${PART[i]} </em><b></b>${i||narrow||!cost?"":"<small> of cost</small>"}${i===2&&drawnPart.cut?'<u class="sh">, drawn shorter</u>':""}</span></div>`).join("")}</div><div class="i-sp2">${PART.map((_,i)=>bar("sp2","x:"+i,widths[i],PART_COLOR[i],i===2&&drawnPart.cut?'<s class="brk"></s>':"")).join("")}</div>`:"")
      +(full?'<div class="i-under"></div>':"")+`</div>`;
    host.innerHTML=`<div class="${state}">${hero}<div class="i-g">${panel("days",panels.days)}${panel("chats",panels.chats)}${panel("work",panels.work,true)}</div>${TIPBOX}</div>`;
    root=host.firstElementChild;
    if(!root)return;
    for(const id in panels){panels[id].el=$(`[data-id=${id}]`,root);if(panels[id].el)roving(panels[id].el);}
    const heroEl=$(".i-hero",root);if(heroEl)roving(heroEl);
    lights=$$(".i-p",root).map(el=>{const was=glow.get(el.dataset?.id);return {el,x:was?.x??null,y:was?.y||0,a:was?.a||0};});
    // The new page starts in its final state: nothing transitions up from unset values.
    root.classList.add("built");
    paint();
    void root.offsetWidth;root.classList.remove("built");
    if(how)intro={open:how===2,t0:clockNow()};
    if(intro){const at=clockNow()-intro.t0;if(at<INTRO_MS)enter(intro.open,how?0:at);else intro=null;}
    // Every opening runs the light once; a redraw with new data lets it carry on.
    if((how||fresh)&&!document.hidden){pulse(hoverWork?Infinity:1,fresh?450:0);fresh=false;}
    else if(light)dress();
    else if(hoverWork)pulse(Infinity);
    replayButton();wakeLight();
    if(keptButton==="fold")($("[data-i=fold]",root)||$('[data-s="m:~"]',root))?.focus();
    else if(focused==="m:~"&&unfolded)$("[data-i=fold]",root)?.focus();
    else if(focused!=null)$$("[data-s]",root).find(e=>e.dataset.s===focused)?.focus();
    else if(keptButton&&$(`[data-i=${keptButton}]`,root))$(`[data-i=${keptButton}]`,root).focus();
    else if(onHint!=null)refocusHint(onHint);
  }
  // The same note after a redraw; the history line's own words move on with every read.
  const refocusHint=text=>{const all=$$("[data-tip]",root);(all.find(e=>e.dataset.tip===text)||$(".i-hist",root))?.focus();};
  // Everything a drawing depends on besides the decoded model itself.
  const keyOf=(v,notes=v.notes)=>JSON.stringify([v.mode,v.range,v.cost,v.loading,notes,v.prices,v.limits,v.clock,host?.clientWidth||0],(k,x)=>x instanceof Map||x instanceof Set?[...x]:x);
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
    pins=[];stamps=new Map();unfolded=false;hovered=null;pointer=null;wave=null;shown=0;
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
  return {render,reset,stop,rest,chromeTips};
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
    const planField=name=>{const price=planPrice(name),value=Object.hasOwn(state.planDraft,name)?state.planDraft[name]:price;return `<label class="dash-plan-field" data-tip="Compared with usage"><span>$</span><input${name==="Codex"?' id="dash-plan-price"':""} type="number" min="0.01" step="any" inputmode="decimal" value="${value==null?"":esc(value)}" placeholder="Price" aria-label="${esc(name)} plan price per month in USD" aria-description="Insights compares it with your usage" data-dashboard-plan="${esc(name)}"><span>/mo</span></label>`;};
    const providerRow=name=>{
      const row=policies.find(item=>item.name===name),on=row?.collect===true&&row?.show===true,shown=window.tokenTrackerProviderDisplay?.(name)||"auto";
      const choice=on&&typeof window.tokenTrackerSetProviderDisplay==="function"?segment(`Show ${name} in the widget`,[["auto","Auto"],["show","Show"],["hide","Hide"]].map(([value,label])=>`<button type="button" data-dashboard-provider-display="${value}" data-provider-name="${esc(name)}" aria-pressed="${shown===value}"${value==="auto"?' data-tip="Hides missing limits" aria-label="Auto, hides limits your plan doesn\'t have"':""}>${label}</button>`).join("")):"";
      return rowHTML(esc(name),row&&!on?"Turned off":shown==="hide"?"Greetings, if on, keep running":"",choice+(PLAN_PROVIDERS.includes(name)?planField(name):""));
    };
    const names=[...new Set([...PLAN_PROVIDERS,...policies.map(row=>row.name)])];
    const policyNote=state.policy?.policyFile==="malformed"?'<p class="dash-setting-note">Policy file ignored; defaults in use</p>':"";
    const providers=`<section class="dash-settings-group dash-providers-group" aria-label="Providers"><h2>Providers</h2>${names.map(providerRow).join("")}${policyNote}${error(state.planError)}</section>`;
    const versionNote=typeof state.identity?.version==="string"?`v${esc(state.identity.version)}`:state.settingsLoaded?"Version unavailable":"";
    const debugPanel=`<div class="dash-debug-panel"${state.debugReport?"":" hidden"}><p class="dash-setting-note">No chat text, file paths, account details or tokens.</p><textarea class="dash-debug-text" id="dash-debug-report" readonly spellcheck="false" aria-label="Debug report text" rows="12">${esc(state.debugReport||"")}</textarea><div class="dash-debug-actions"><button class="dash-action" data-dashboard-action="debug-copy">Copy</button><button class="dash-action" data-dashboard-action="debug-issue">Open GitHub issue</button><button class="dash-action" data-dashboard-action="debug-close">Close</button></div></div><p class="dash-status${state.debugError?" error":""}" id="dash-debug-status" role="status">${esc(state.debugStatus||"")}</p>`;
    const more=`<section class="dash-settings-group dash-reset-group dash-debug-group" aria-label="More"><h2>More${versionNote?`<span class="dash-h2-note">${versionNote}</span>`:""}</h2>${rowHTML("Resets, Claude and history",esc(resetActionSummary()),`<button class="dash-action" data-dashboard-action="reset-settings-manage">Open</button>`)}${error(state.manageError)}${rowHTML("Report a bug","",`<button class="dash-action" data-dashboard-action="debug-preview">Preview report</button>`)}${debugPanel}</section>`;
    return `<div class="dash-settings-columns">${status}${widget}${providers}${more}</div>`;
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
  let modelCache={key:"",M:null};
  function decoded(key,build){
    if(modelCache.key!==key){let M=null;try{M=build();}catch{}modelCache={key,M};}
    return modelCache.M;
  }
  // The view for the chosen range, or the last one drawn while the next range is still loading.
  function pageView(){
    const range=state.range,history=state.history,usageReady=Boolean(state.insights)&&(state.resultRange||state.insights.range)===range;
    const hidden=hiddenChats(),options={hiddenChats:new Set(hidden),modelName:plainModelName};
    let M=null,mode="full";
    if((history==="ok"||history==="paused")&&state.breakdown?.range===range){
      M=decoded(["full",range,state.ledgerVersion,hidden.join()].join("|"),()=>InsightsCore.decode(state.breakdown.value,options));
      if(!M)mode="unavailable";
    }else if(history==="off"||history==="starting"||history==="unavailable")mode=history;
    else return state.lastView;
    if(!M){
      if(mode==="full"||!usageReady)return state.lastView;
      M=decoded(["usage",range,state.version].join("|"),()=>InsightsCore.decodeUsage(state.insights,range,{modelName:plainModelName}));
      if(!M)return state.lastView;
    }
    const notes=[];
    if(state.loadError&&!state.loading&&state.insights){const at=clockTime(state.insights.generatedAt);notes.push({fail:true,text:"Update failed",detail:at?`, data from ${at}`:"",short:["Use Refresh to retry"],title:"Use Refresh to retry."});}
    if(mode==="full"){
      notes.push(...workNotes(history==="paused"?{...state.breakdown.value,service:{state:"error"}}:state.breakdown.value));
      if(M.since)notes.push({text:`${notes.length?"history":"History"} since ${dayLabel(localDate(M.since))}`,title:"Usage history starts later than this range."});
    }else{
      notes.push({text:mode==="starting"?"Reading history":"From recent transcripts",short:mode==="starting"?["Not from usage history"]:null,title:"These totals come from recent transcripts, not from usage history."});
      if(state.insights.fallback&&range==="24h")notes.push({text:"Today only",short:["Only one figure per day"],title:"The daily fallback has one figure per day, so the last 24 hours can't be shown."});
      if(state.insights.fallback&&M.modelTotals.length)notes.push({text:"Models show 31-day totals",title:"The daily fallback has no model totals for a shorter window."});
    }
    const limits=usageReady?InsightsCore.limitBuckets(state.insights.limitDays,M):new Map();
    return state.lastView={M,mode,range,limits,notes,cost:state.metric==="cost",prices:planPrices()};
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
      key=JSON.stringify([range,edges,value.rows,value.jobs,value.chats,value.models,value.kinds,value.tagged,value.pricingVersion,value.service?.state,coverage.status,coverage.observedFrom,coverage.gapCount,coverage.unknownUsageRecords,coverage.readFailures,coverage.providersNotCollected,value.agents,value.breaks,rechecking(coverage)]);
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
    if(rangeChanged){state.range=pending.range;writePref("branchglanceInsightsRange",state.range);}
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
    const insightsKey=[state.version,state.ledgerVersion,state.history,state.source,state.range,state.metric,state.tab,clockPref(),JSON.stringify(planPrices()),hiddenChats().join(),state.loadError,state.insights?"":state.loading].join("|");
    if(insightsKey!==state.renderKey){state.renderKey=insightsKey;drawInsights();}
    const settings=$("#dashboard-settings");
    if(settings&&state.tab==="settings"){
      const settingsKey=[state.source,JSON.stringify(state.policy),state.identity?.version,state.identity?.build,state.settingsLoaded,state.settingsStatus,state.settingsBusy,state.settingsError,state.planError,state.manageError,state.inspectionMessage,state.lock?.revision,state.keepOpen?.keepOpenRevision,state.inspection?.choice,state.inspection?.status,readPref("branchglanceClockFormat","12"),state.monitors.map(m=>`${m.id}:${m.label}:${m.selected}`).join("|")].join("|");
      if(settingsKey!==state.settingsRenderKey){const focus=document.activeElement,selector=focus?.dataset?.dashboardAction?`[data-dashboard-action="${focus.dataset.dashboardAction}"]`:focus?.dataset?.dashboardProviderDisplay?`[data-dashboard-provider-display="${focus.dataset.dashboardProviderDisplay}"][data-provider-name="${focus.dataset.providerName}"]`:focus?.dataset?.dashboardClock?`[data-dashboard-clock="${focus.dataset.dashboardClock}"]`:focus?.dataset?.dashboardLock?`[data-dashboard-lock="${focus.dataset.dashboardLock}"]`:focus?.dataset?.dashboardPlan?`[data-dashboard-plan="${focus.dataset.dashboardPlan}"]`:focus?.dataset?.inspectionHotkey?`[data-inspection-hotkey="${focus.dataset.inspectionHotkey}"]`:null,oldGroup=settings.querySelector(".dash-reset-group");state.settingsRenderKey=settingsKey;const template=document.createElement("template");template.innerHTML=settingsHTML();const newGroup=template.content.querySelector(".dash-reset-group"),src=group=>group?.querySelector("iframe.reset-embed")?.getAttribute("src");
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
    state.range=storedRange();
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
    const token=++state.loadToken,requestRange=state.range;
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
  function setSnapshot(snapshot){
    state.snapshot=snapshot;
    if(state.open&&!state.loading&&(!state.insights||state.insights.fallback)){state.statsSnapshot=snapshot;const value=normalizeStats(snapshot);state.resultRange=state.range;state.resultValue=value;setInsights(value);render();}
  }
  function setSource(source){if(typeof source==="string"&&source!==state.source){state.source=source;state.renderKey="";render();}}
  document.addEventListener("keydown",()=>{state.keyAt=Date.now();},true);
  document.addEventListener("click",event=>{
    const hotkey=event.target?.closest?.("[data-inspection-hotkey]");if(hotkey){setInspectionHotkey(hotkey.dataset.inspectionHotkey);return;}
    const tab=event.target?.closest?.("[data-dashboard-tab]");if(tab){selectTab(tab.dataset.dashboardTab);return;}
    if(event.target?.closest?.("#dashboard-refresh")){void loadInsights();return;}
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
