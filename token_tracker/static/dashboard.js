(() => {
  const $=selector=>document.querySelector(selector),DAY=86400000;
  const RANGE_DAYS={"24h":1,"7d":7,"30d":30,all:31};
  const RANGE_NAME={"24h":"24 hours","7d":"7 days","30d":"30 days",all:"31 days"};
  const RANGE_PREVIOUS={"24h":"previous day","7d":"previous week","30d":"previous 30 days",all:"previous period"};
  const state={open:false,opener:null,tab:"insights",source:"Codex",range:"30d",metric:"cost",snapshot:null,statsSnapshot:null,insights:null,version:0,loadToken:0,policy:null,monitors:[],lock:null,keepOpen:null,inspection:null,inspectionMessage:"",placementError:"",manageError:"",resetAction:null,resetActionThreads:[],resetActionError:false,settingsLoaded:false,settingsBusy:false,frame:null,renderKey:"",settingsRenderKey:"",settingsStatus:"",settingsError:false,planError:"",planDraft:{},debugOpener:null,month:null,monthError:false,monthToken:0,resultRange:null,resultValue:null,loading:false,loadError:false,refreshTimer:null,fadeTimer:null,fadeVersion:0,pendingViewChange:null,focusPlanPrice:false};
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
  const usd=new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",minimumFractionDigits:2,maximumFractionDigits:2});
  const number=value=>finite(value)==null?"":Math.abs(value)>=1000?nfmt.format(value):new Intl.NumberFormat("en",{maximumFractionDigits:3}).format(value);
  const money=value=>finite(value)==null?"":usd.format(value);
  const localDate=date=>`${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;
  const dayLabel=value=>{const text=String(value||""),stamp=text.includes("T"),date=new Date(stamp?text:`${text}T12:00:00`);if(Number.isNaN(date.getTime()))return text;const clock=stamp?(clockPref()==="24"?{hour:"2-digit",minute:"2-digit",hourCycle:"h23"}:{hour:"numeric",hourCycle:"h12"}):{};return new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",...clock}).format(date);};
  // Short daily label for up to eight days: "Sat 8".
  const weekdayLabel=value=>{const date=new Date(`${String(value||"")}T12:00:00`);return Number.isNaN(date.getTime())?dayLabel(value):`${new Intl.DateTimeFormat("en-US",{weekday:"short"}).format(date)} ${date.getDate()}`;};
  // Range line: "Nov 8 – 14" inside a month, "Oct 28 – Nov 3" across months; stamped hours keep their own labels.
  const rangeLabel=dates=>{const first=String(dates[0]||""),last=String(dates.at(-1)||"");if(!first)return "";if(first===last)return dayLabel(first);if(first.includes("T"))return `${dayLabel(first)} – ${dayLabel(last)}`;const a=new Date(`${first}T12:00:00`),b=new Date(`${last}T12:00:00`);if(Number.isNaN(a.getTime())||Number.isNaN(b.getTime()))return `${dayLabel(first)} – ${dayLabel(last)}`;const month=new Intl.DateTimeFormat("en-US",{month:"short"});return a.getMonth()===b.getMonth()&&a.getFullYear()===b.getFullYear()?`${month.format(a)} ${a.getDate()} – ${b.getDate()}`:`${month.format(a)} ${a.getDate()} – ${month.format(b)} ${b.getDate()}`;};
  // Short weekday for chart tips: "Sat".
  const weekdayOf=value=>{const text=String(value||""),date=new Date(text.includes("T")?text:`${text}T12:00:00`);return Number.isNaN(date.getTime())?"":new Intl.DateTimeFormat("en-US",{weekday:"short"}).format(date);};
  const modelName=raw=>String(window.TokenTrackerFormatModel?.({model:raw})||raw||"");
  const providerKey=name=>/claude/i.test(String(name||""))?"claude":"codex";
  const modelKey=raw=>/^gpt-/i.test(String(raw||""))?"codex":"claude";
  const availableProviders=()=>Array.isArray(state.insights?.providers)?state.insights.providers:[];
  // Cost is available only when the 31-day or range totals carry a published price; it never comes from a per-day series alone.
  const costAvailable=()=>insightsData(false).totals.apiEquivalentCost!=null;
  const setInsights=value=>{state.insights=value;state.version++;if(state.metric==="cost"&&(!costAvailable()||(!state.metricExplicit&&insightsData(false).mostlyUnpriced)))state.metric="tokens";if(state.metric!==readPref("branchglanceInsightsMetric",null))writePref("branchglanceInsightsMetric",state.metric);syncSegments();};
  // Round scale top for a chart axis: the smallest 1, 2, 4, 6, 8 or 10 times a power of ten at or above the value.
  function niceCeil(value){if(!(value>0))return 0;const power=10**Math.floor(Math.log10(value));for(const step of [1,1.2,1.5,2,3,4,5,6,8,10])if(step*power>=value*(1-1e-9))return step*power;return value;}
  function insightsData(requestCost=state.metric==="cost"){
    const fallback=state.insights?.fallback===true,range=state.resultValue===state.insights?(state.resultRange||state.range):(isRange(state.insights?.range)?state.insights.range:state.range),allProviders=availableProviders().filter(p=>!hiddenProviders.has(p.name));
    let dates=[...new Set(allProviders.flatMap(p=>(p.series||[]).map(row=>row.date).filter(Boolean)))].sort(),end=dates.at(-1);
    const days=RANGE_DAYS[range];
    // 24h comes back as hourly points whose date is the local hour start (an ISO datetime). They are used as they are.
    const hourly=range==="24h"&&dates.length>1&&dates.every(date=>String(date).includes("T"));
    if(!hourly&&Number.isFinite(days)&&end)dates=dates.filter(date=>(new Date(`${end}T12:00:00`)-new Date(`${date}T12:00:00`))/DAY<days);
    if(!hourly&&dates.length>1){const filled=[],cursor=new Date(dates[0]+"T12:00:00"),last=dates.at(-1);while(localDate(cursor)<=last&&filled.length<31){filled.push(localDate(cursor));cursor.setDate(cursor.getDate()+1);}dates=filled;}
    const inRange=new Set(dates);
    const sumOf=values=>{const present=values.filter(value=>finite(value)!=null);return present.length?present.reduce((sum,value)=>sum+value,0):null;};
    const rowsIn=p=>(p.series||[]).filter(row=>inRange.has(row.date));
    const windowed=fallback&&range!=="30d"&&range!=="all";
    const providers=allProviders.map(p=>({name:p.name,scoped:windowed?{tokens:sumOf(rowsIn(p).map(row=>finite(row.tokens))),apiEquivalentCost:sumOf(rowsIn(p).map(row=>finite(row.apiEquivalentCost)))}:{tokens:finite(p.totals?.tokens),apiEquivalentCost:finite(p.totals?.apiEquivalentCost)}}));
    const totals={};
    for(const k of ["tokens","apiEquivalentCost"])totals[k]=sumOf(providers.map(p=>p.scoped[k]));
    for(const k of ["sessions","subagentsActive","activeHours"])totals[k]=fallback?null:sumOf(allProviders.map(p=>finite(p.totals?.[k])));
    const cacheRows=allProviders.filter(p=>finite(p.totals?.cacheHitRate)!=null&&(!fallback||range==="30d"||range==="all"));
    const cacheWeight=cacheRows.reduce((sum,p)=>sum+(finite(p.totals?.tokens)||1),0);
    totals.cacheHitRate=cacheRows.length?cacheRows.reduce((sum,p)=>sum+p.totals.cacheHitRate*(finite(p.totals?.tokens)||1),0)/cacheWeight:null;
    const previous={};
    for(const k of ["tokens","apiEquivalentCost"]){const rows=!fallback&&(range==="24h"||range==="7d")?allProviders.filter(p=>finite(p.previous?.[k])!=null&&finite(p.totals?.[k])!=null&&(k!=="apiEquivalentCost"||(p.totals?.costPartial!==true&&p.previous?.costPartial!==true&&!(p.totals?.unpricedModels?.length)&&!(p.previous?.unpricedModels?.length)))):[];previous[k]=rows.length&&rows.length===allProviders.length?rows.reduce((sum,p)=>sum+p.previous[k],0):null;}
    // Stats fallback: a day with no recorded row is zero usage, not missing provider data. Live /api/insights gaps stay null.
    const seriesFor=key=>dates.map(date=>{const point={date};for(const p of allProviders){const row=(p.series||[]).find(item=>item.date===date);point[p.name]=row?finite(row[key]):(fallback?0:null);point[p.name+"__partial"]=row?.costPartial===true;}return point;});
    const seriesByKey={tokens:seriesFor("tokens"),apiEquivalentCost:seriesFor("apiEquivalentCost")};
    const costHero=requestCost&&totals.apiEquivalentCost!=null;
    const chartKey=costHero&&seriesByKey.apiEquivalentCost.some(row=>allProviders.some(p=>finite(row[p.name])!=null))?"apiEquivalentCost":"tokens";
    const heroKey=costHero?"apiEquivalentCost":totals.tokens!=null?"tokens":totals.apiEquivalentCost!=null?"apiEquivalentCost":null;
    const modelMap=new Map();
    if(!windowed)for(const p of allProviders)for(const row of p.models||[]){const raw=String(row?.name||"");if(!raw)continue;const label=modelName(raw)||raw,longContext=/\s*·\s*long context$/i.test(label),name=label.replace(/\s*·\s*long context$/i,""),item=modelMap.get(name)||{name,raw,tokens:null,apiEquivalentCost:null,longContext:false,partial:false};item.longContext=item.longContext||longContext;item.partial=item.partial||(row.unpriced===true&&finite(row.apiEquivalentCost)!=null)||(finite(row.tokens)>0&&finite(row.apiEquivalentCost)==null);for(const k of ["tokens","apiEquivalentCost"]){const value=finite(row[k]);if(value!=null)item[k]=(item[k]??0)+value;}modelMap.set(name,item);}
    const sortKey=heroKey||"tokens";
    const models=[...modelMap.values()].filter(row=>row.tokens!=null||row.apiEquivalentCost!=null).sort((a,b)=>(b[sortKey]||0)-(a[sortKey]||0));
    const costPartial=allProviders.some(p=>p.totals?.costPartial===true||finite(p.totals?.apiEquivalentCost)==null);
    const unpricedModels=[...new Set(allProviders.flatMap(p=>Array.isArray(p.totals?.unpricedModels)?p.totals.unpricedModels:[]).map(name=>modelName(String(name))||String(name)).filter(Boolean))];
    const peaks=allProviders.map(p=>({name:p.name,fiveHour:finite(p.limitPeaks?.fiveHour),weekly:finite(p.limitPeaks?.weekly)})).filter(p=>p.fiveHour!=null||p.weekly!=null);
    const unpricedTokens=models.filter(row=>row.apiEquivalentCost==null&&row.tokens!=null).reduce((sum,row)=>sum+row.tokens,0);
    const tokenDenominator=finite(totals.tokens)??models.reduce((sum,row)=>sum+(finite(row.tokens)||0),0);
    const mostlyUnpriced=tokenDenominator>0&&unpricedTokens>tokenDenominator/2;
    const partialModels=allProviders.some(p=>p.totals?.costPartial===true&&finite(p.totals?.apiEquivalentCost)!=null);return {partialModels,fallback,range,hourly,providers,totals,previous,seriesByKey,series:seriesByKey[chartKey],chartKey,heroKey,costHero,costPartial,unpricedModels,mostlyUnpriced,models,peaks,dates};
  }
  const joinNames=names=>names.length<=2?names.join(" and "):`${names.slice(0,-1).join(", ")} and ${names.at(-1)}`;
  const tokenHero=value=>{const formatted=number(value),match=formatted.match(/^(.*?)([KMBT])$/);return `<strong class="dash-hero-number">${esc(match?match[1]:formatted)}${match?`<span class="dash-hero-mag">${match[2]}</span>`:""}</strong><span class="sr-only"> tokens</span>`;};
  // Provider chips scope all Insights sections wherever provider identity is available.
  const hiddenProviders=new Set((()=>{try{const value=JSON.parse(localStorage.getItem("branchglanceHiddenProviders")||"[]");return Array.isArray(value)?value:[];}catch{return [];}})());
  // At least one provider stays on; the last one cannot be hidden.
  function toggleProvider(name){
    if(!name)return;
    if(hiddenProviders.has(name))hiddenProviders.delete(name);
    else if(availableProviders().some(p=>p.name!==name&&!hiddenProviders.has(p.name)))hiddenProviders.add(name);
    else return;
    writePref("branchglanceHiddenProviders",JSON.stringify([...hiddenProviders]));if(state.metric==="cost"&&state.insights&&!costAvailable())state.metric="tokens";syncSegments();state.renderKey="";render();
  }
  // Clock format for chart labels: "24" gives 14:00, "12" gives 2 PM. Read live; the Insights key includes it, so a change re-labels the panel.
  const clockPref=()=>readPref("branchglanceClockFormat","12")==="24"?"24":"12";
  const clockLabel=hour=>clockPref()==="24"?`${String(hour).padStart(2,"0")}:00`:`${hour%12===0?12:hour%12} ${hour<12?"AM":"PM"}`;
  // A hidden provider leaves the split, so it gets a way back; visible ones are hidden by clicking their name there.
  const hiddenHTML=()=>availableProviders().filter(p=>hiddenProviders.has(p.name)).map(p=>`<button type="button" class="dash-link" data-dashboard-provider="${esc(p.name)}" aria-pressed="false" title="Show ${esc(p.name)} across Insights">Show ${esc(p.name)}</button>`).join("");
  function seriesChart(data){
    const key=data.chartKey,cost=key==="apiEquivalentCost",format=value=>cost?compactMoney(value):number(value);
    // Keep all selected buckets, including leading zeroes and missing values.
    const rows=data.seriesByKey[key];
    const candidates=cost?data.providers.filter(p=>rows.some(row=>finite(row[p.name])!=null)):data.providers;
    const excluded=cost?data.providers.filter(p=>!candidates.includes(p)):[];
    if(!rows.length||!candidates.length||!rows.some(row=>candidates.some(p=>finite(row[p.name])!=null)))return "";
    const providers=candidates.filter(p=>!hiddenProviders.has(p.name));
    if(!providers.length)return `<p class="dash-chart-empty">Every provider is hidden. Click a provider in the split to show it.</p>`;
    const W=668,H=100,L=0,R=0,T=1,B=1,PW=W-L-R,PH=H-T-B,step=PW/rows.length,bar=step*(rows.length>16?.7:.5);
    const complete=row=>providers.every(p=>finite(row[p.name])!=null);
    // A bar stacks every recorded value; a provider with none is left out and the tooltip calls the total a subtotal.
    const recorded=row=>providers.filter(p=>finite(row[p.name])!=null);
    const totals=rows.map(row=>recorded(row).length?recorded(row).reduce((sum,p)=>sum+row[p.name],0):null);
    const peak=Math.max(0,...totals.filter(v=>v!=null));
    const max=niceCeil(peak)||1;
    const xAt=index=>L+(index+.5)*step,yAt=value=>T+PH-value/max*PH;
    const barsAt=(row,i)=>{let sum=0;return recorded(row).map(p=>{const value=row[p.name],top=yAt(sum+value),base=yAt(sum);sum+=value;return value>0?`<rect class="dash-bar ${providerKey(p.name)}" x="${(xAt(i)-bar/2).toFixed(2)}" y="${top.toFixed(2)}" width="${bar.toFixed(2)}" height="${(base-top).toFixed(2)}"/>`:"";}).join("");};
    const fractions=[1,.5,0];
    const ticks=fractions.map(fraction=>`<line class="dash-grid" x1="${L}" x2="${W-R}" y1="${yAt(max*fraction).toFixed(1)}" y2="${yAt(max*fraction).toFixed(1)}"/>`).join("");
    const wholeCostAxis=cost&&fractions.every(fraction=>fraction===0||Number.isInteger(max*fraction));
    const subCentAxisDigits=cost&&max<=0.01?Math.max(4,Math.ceil(-Math.log10(max/2))):0;
    const axisFormat=value=>cost?(wholeCostAxis?"$"+Math.round(value).toLocaleString("en-US"):"$"+value.toLocaleString("en-US",{minimumFractionDigits:subCentAxisDigits||2,maximumFractionDigits:subCentAxisDigits||2})):Math.abs(value)>=1000?new Intl.NumberFormat("en",{notation:"compact",maximumSignificantDigits:3}).format(value):number(value);
    const axis=fractions.map(fraction=>`<span class="dash-axis-value" style="top:${(yAt(max*fraction)/H*100).toFixed(2)}%">${esc(fraction===0?(cost?"$0":"0"):axisFormat(max*fraction))}</span>`).join("");
    // Date ticks: the first and last day, plus two evenly spaced days between them once the range is long enough to read them.
    // Hourly (24h): a tick at every sixth local hour and "now" at the end. Daily ranges: first, last and two evenly spaced days.
    const hourOf=value=>Number(String(value).slice(11,13));
    let tickLabels;
    if(data.hourly){
      const last=rows.length-1,marks=rows.map((row,i)=>i).filter(i=>i<last-2&&hourOf(rows[i].date)%6===0);
      tickLabels=[...marks.map(i=>[i,clockLabel(hourOf(rows[i].date))]),[last,"now"]];
    }else{
      // Up to eight days: every day is labelled. Longer ranges keep four evenly spaced ticks.
      const every=rows.length<=8,idx=every?rows.map((_,i)=>i):[0,Math.round((rows.length-1)/3),Math.round((rows.length-1)*2/3),rows.length-1];
      tickLabels=idx.map(i=>[i,every?weekdayLabel(rows[i].date):dayLabel(rows[i].date)]);
    }
    const short=rows.length<=8;
    const dates=`<div class="dash-dates">${tickLabels.map(([i,label],n)=>`<span class="dash-date${short?"":n===0&&i===0?" is-first":i===rows.length-1&&n>0?" is-last":""}" style="left:${(n===0&&i===0&&!short?0:i===rows.length-1&&n>0&&!short?100:(i+.5)/rows.length*100).toFixed(2)}%">${esc(label)}</span>`).join("")}</div>`;
    const pointLabel=date=>data.hourly?`${weekdayOf(date)}, ${clockLabel(hourOf(date))}`:`${weekdayOf(date)}, ${dayLabel(date)}`;
    const hover=rows.map((row,index)=>{
      const x=xAt(index),total=totals[index],incomplete=!complete(row),partial=(incomplete&&total!=null)||cost&&(excluded.length>0||providers.some(p=>row[p.name+"__partial"])),unknown=total==null;
      const totalLabel=unknown?"Total unavailable":(partial?"Recorded subtotal: ":"Total: ")+format(total);
      const parts=providers.map(p=>`${p.name}: ${finite(row[p.name])==null?"unavailable":format(row[p.name])+(cost&&row[p.name+"__partial"]?" (partial estimate)":"")}`);
      const excludedLabel=excluded.length?`Excludes ${joinNames(excluded.map(p=>p.name))}: no recorded price`:"";
      const accessible=`${row.date}. ${totalLabel}. ${parts.join(". ")}${incomplete?". Missing provider data":""}${excludedLabel?". "+excludedLabel:""}`;
      const tip=JSON.stringify({date:pointLabel(row.date),total:unknown?"No data":(partial?"≥"+(cost?lowerMoney(total):format(total)):format(total)),parts:providers.length>1?providers.filter(p=>finite(row[p.name])!=null).map(p=>[providerKey(p.name),format(row[p.name])]):[]});
      const left=x-step/2,right=x+step/2;
      return `<g class="dash-point" tabindex="${index===rows.length-1?"0":"-1"}" data-index="${index}" role="group" aria-label="${esc(accessible)}" data-tip="${esc(tip)}">${barsAt(row,index)}<rect class="dash-hit" x="${left.toFixed(1)}" y="${T}" width="${(right-left).toFixed(1)}" height="${PH}"/><line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${T}" y2="${T+PH}"/></g>`;
    }).join("");
    return `<div class="dash-plot"><div class="dash-axis" aria-hidden="true">${axis}</div><svg class="dash-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="group" aria-label="${data.hourly?"Hourly":"Daily"} ${cost?"API-equivalent cost":"tokens"} by provider">${ticks}${hover}</svg></div>${dates}`;
  }
  // The two numbers people read off a chart: a typical bucket and the biggest one.
  function chartNote(data){
    const key=data.chartKey,cost=key==="apiEquivalentCost",names=data.providers.filter(p=>!hiddenProviders.has(p.name)).map(p=>p.name);
    const totals=data.seriesByKey[key].map(row=>{const values=names.map(name=>finite(row[name])).filter(v=>v!=null);return {date:row.date,value:values.length?values.reduce((a,b)=>a+b,0):null};}).filter(row=>row.value!=null);
    if(totals.length<2)return "";
    const format=value=>cost?compactMoney(value):number(value),top=totals.reduce((a,b)=>b.value>a.value?b:a);
    if(!(top.value>0))return "";
    const when=data.hourly?clockLabel(Number(String(top.date).slice(11,13))):dayLabel(top.date);
    return `${format(totals.reduce((sum,row)=>sum+row.value,0)/totals.length)} ${data.hourly?"an hour":"a day"} on average, most ${data.hourly?"at":"on"} ${when}`;
  }
  // The split: a bar under the total, and one switch per provider that also hides it from Insights.
  function providersHTML(data){
    const key=data.heroKey,names=availableProviders().map(p=>p.name);if(names.length<2)return {bar:"",switches:""};
    const valueOf=name=>finite(data.providers.find(p=>p.name===name)?.scoped[key]),sum=names.reduce((total,name)=>total+Math.max(0,valueOf(name)||0),0);
    const bar=sum&&data.providers.length>1?`<div class="dash-split" aria-hidden="true">${names.filter(name=>valueOf(name)>0).map(name=>`<span class="${providerKey(name)}-fill" style="flex:${valueOf(name)}"></span>`).join("")}</div>`:"";
    const switches=names.map(name=>{
      const hidden=hiddenProviders.has(name),value=valueOf(name),only=!hidden&&data.providers.length===1;
      const figure=hidden?'<span>hidden</span>':value==null?`<span>${key==="apiEquivalentCost"?"Unpriced":"—"}</span>`:`<b>${esc(key==="apiEquivalentCost"?compactMoney(value):number(value))}</b>${sum&&data.providers.length>1?`<span>${Math.round(100*value/sum)}%</span>`:""}`;
      return `<button type="button" class="dash-provider ${providerKey(name)}" data-dashboard-provider="${esc(name)}" aria-pressed="${!hidden}"${only?' aria-disabled="true"':""} title="${only?"At least one provider stays shown":`${hidden?"Show":"Hide"} ${esc(name)}`}"><span class="dash-provider-name">${esc(name)}</span>${figure}</button>`;
    }).join("");
    return {bar,switches:`<div class="dash-providers">${switches}</div>`};
  }
  // What the shown providers' last 30 days would cost at API prices, over what their plans cost.
  function planStat(){
    if(state.monthError||!Array.isArray(state.month?.providers))return null;
    const rows=rollingRows().filter(row=>PLAN_PROVIDERS.includes(row.name)&&!hiddenProviders.has(row.name)&&row.cost!=null&&row.tokens>0);
    if(!rows.length)return null;
    const priced=rows.filter(row=>planPrice(row.name)!=null);
    if(!priced.length)return `<button type="button" class="dash-plan-set" data-dashboard-action="set-plan" data-dashboard-plan-provider="${esc(rows[0].name)}" aria-label="Set ${esc(rows[0].name)} monthly plan price">Set</button>`;
    const cost=priced.reduce((sum,row)=>sum+row.cost,0),price=priced.reduce((sum,row)=>sum+planPrice(row.name),0),lower=priced.some(row=>row.unpriced);
    return `<span title="${esc(`${joinNames(priced.map(row=>row.name))}: the last 30 days at API prices ÷ ${money(price)} a month${lower?"; some usage has no published price, so the real figure is higher":""}`)}">${lower?"≥":""}${esc(planMultiple(cost/price,lower))}×</span>`;
  }
  function emptyHTML(){return `<section class="dash-empty-state"><p>No recorded usage in this range</p></section>`;}
  // Clock-format time of day for a payload stamp ("2:41 PM" or "14:41"); empty when the stamp is missing.
  const clockTime=value=>{const date=value?new Date(value):null;if(!date||Number.isNaN(date.getTime()))return "";return date.toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit",hour12:clockPref()!=="24"}).replace(/\u202f/g," ");};
  // Failure line parts: the name, the time it still shows, and the retry hint. statusText joins them as plain text; statusMarkup colours them.
  const failureParts=()=>{const shownAt=clockTime(state.insights?.generatedAt);return {name:"Update failed",time:shownAt?`, showing data from ${shownAt}.`:".",retry:" Use Refresh to retry."};};
  // Status text for the Insights status line; background refreshes update only this element.
  function statusText(){
    if(!state.insights)return state.loading?"Loading usage…":state.loadError?"Usage could not be loaded.":"";
    const data=insightsData(false),fallbackLabel=data.fallback?(state.insightsUnavailable?"Insights unavailable, daily fallback":"Daily fallback"):"";
    const generated=state.insights.generatedAt?new Date(state.insights.generatedAt).getTime():NaN;
    const age=Number.isFinite(generated)?Math.max(0,Math.floor((Date.now()-generated)/60000)):null;
    const freshness=age==null?"":`Updated ${age<1?"just now":`${age}m ago`}`;
    // A failed refresh with data on screen names the data it still shows; that stamp replaces the freshness line.
    if(state.loadError&&!state.loading){const f=failureParts();return [f.name+f.time+f.retry,fallbackLabel].filter(Boolean).join(" ");}
    return [state.loading?"Updating…":"",fallbackLabel,freshness].filter(Boolean).join(", ");
  }
  // The failed-refresh notice sits on the hero eyebrow row, out of the vertical flow, so the chart keeps its height. Its retry hint is in the title and in screen-reader text.
  const failing=()=>Boolean(state.insights&&state.loadError&&!state.loading);
  const statusLineText=()=>failing()?"":statusText();
  function failureNotice(data){const shownAt=clockTime(state.insights?.generatedAt),full=`Update failed.${shownAt?` Data from ${shownAt}.`:""} Use Refresh to retry.`;return `<span class="dash-notice" role="status" title="${esc(full)}"><span class="dash-fail">Update failed</span>${shownAt?`<span class="dash-fail-time" aria-hidden="true">, data from ${esc(shownAt)}</span>`:""}<span class="sr-only">${shownAt?`. data from ${esc(shownAt)}.`:"."} Use Refresh to retry.</span></span>`;}
  // Failures and fallbacks are notices shown above the content; a plain freshness stamp sits at the end.
  const isNotice=()=>Boolean(state.loadError||state.insightsUnavailable||(state.insights&&insightsData(false).fallback));
  // The header Refresh button is disabled and busy while Insights loads.
  function syncRefresh(){const button=$("#dashboard-refresh");if(!button)return;const busy=state.loading===true;button.disabled=busy;button.setAttribute("aria-busy",String(busy));const text=busy?"Refreshing…":"Refresh";if(button.textContent!==text)button.textContent=text;}
  function updateStatusLine(){
    const text=statusLineText(),panel=$("#dashboard-insights");
    if(!panel)return;
    let el=panel.querySelector(".dash-status-line");
    if(!el){if(!text)return;panel.insertAdjacentHTML("beforeend",'<p class="dash-status-line" role="status"></p>');el=panel.querySelector(".dash-status-line");if(!el)return;}
    if(!text){el.remove();return;}
    el.textContent=text;el.classList.toggle("error",!state.insights&&state.loadError===true);el.classList.toggle("is-notice",isNotice());el.classList.toggle("is-freshness",Boolean(state.insights&&!isNotice()&&text.includes("Updated")));
  }
  // First load: the loaded page's outline, empty.
  function loadingHTML(){return `<section class="dash-hero dash-hero-loading" aria-busy="true"><div class="dash-hero-line"><span class="dash-skel-figure" aria-hidden="true"></span></div><div class="dash-split dash-split-empty" aria-hidden="true"></div></section><dl class="dash-summary dash-skel-summary" aria-hidden="true">${"<div><dt></dt><dd></dd></div>".repeat(5)}</dl><section class="dash-views dash-skel-chart" aria-hidden="true"><i></i></section><p class="dash-status-line dash-loading-status" role="status">Loading usage…</p>`;}
  function insightsHTML(){
    if(!state.insights){if(state.loading)return loadingHTML();return `<p class="dash-status-line${state.loadError?" error":""}" role="status">${state.loadError?"Usage could not be loaded.":""}</p>`;}
    const data=insightsData(),key=data.heroKey;
    const status=statusLineText(),notice=failing()?failureNotice(data):"";
    let statusHTML=status?`<p class="dash-status-line${isNotice()?" is-notice":""}${!isNotice()&&status.includes("Updated")?" is-freshness":""}" role="status">${esc(status)}</p>`:"";
    if(key==null)return statusHTML+(data.providers.length?'<section class="dash-empty-state"><p>No recorded measurement available</p>'+hiddenHTML()+'</section>':emptyHTML()+hiddenHTML());
    const cost=key==="apiEquivalentCost",value=data.totals[key],prev=finite(data.previous[key]),delta=prev!=null&&prev!==0?(value-prev)/prev*100:null;
    // The unit line names any shown provider that has no published price, so the total is read as a partial figure.
    const unpricedShown=data.providers.filter(p=>finite(p.scoped.apiEquivalentCost)==null).map(p=>p.name);
    // The unit line names a shown provider with no published price, and says when some priced models are partial.
    const unitLine=["estimated",...(unpricedShown.length?[`excl. ${joinNames(unpricedShown)}`]:[]),...(data.partialModels?["partly unpriced"]:[])].join(", ");
    const figure=cost?`<strong class="dash-hero-number">${esc(headlineMoney(value))}</strong><span class="dash-hero-unit">${esc(unitLine)}</span>`:`${tokenHero(value)}<span class="dash-hero-unit" aria-hidden="true">tokens</span>`;
    const missing=v=>finite(v)==null,plan=planStat();
    const stats=[[data.totals.sessions,v=>number(v),"sessions"],[data.totals.subagentsActive,v=>number(v),"subagents"],[data.totals.activeHours,v=>`${number(v)}h`,"active"],[data.totals.cacheHitRate,v=>`${Math.round(v)}%`,"from cache"]].filter(([v])=>!missing(v)).map(([v,format,label])=>`<div><dt>${label}</dt><dd>${esc(format(v))}</dd></div>`);
    if(plan)stats.push(`<div><dt>plan value</dt><dd>${plan}</dd></div>`);
    const statsHTML=stats.length?`<dl class="dash-summary">${stats.join("")}</dl>`:"";
    const coverage=data.fallback?(data.range==="30d"||data.range==="all"?"31-day totals":data.dates.length?`Daily coverage: ${rangeLabel(data.dates)}${data.range==="24h"?" (latest recorded date)":" (recorded daily values)"}`: "31-day totals"):RANGE_NAME[data.range];
    const split=providersHTML(data),spoken=`${data.providers.length===1?`${data.providers[0].name}: `:""}${cost?`API-equivalent cost over ${coverage}`:`Tokens over ${coverage}`}`;
    const hero=`<section class="dash-hero"><div class="dash-hero-line"><h2 class="sr-only">${esc(spoken)}</h2>${figure}${delta==null?"":`<span class="dash-delta">${delta<0?"↓":"↑"} ${Math.round(Math.abs(delta)).toLocaleString("en-US")}% vs ${RANGE_PREVIOUS[data.range]}</span>`}${data.fallback?`<span class="dash-delta">${esc(coverage)}</span>`:""}${notice}${split.switches}</div>${split.bar}</section>`;
    if(finite(data.totals.tokens)===0){const label=data.dates.length?rangeLabel(data.dates):RANGE_NAME[data.range],more=data.range==="30d"||data.range==="all"?"":' <button type="button" class="dash-link" data-dashboard-range="30d">Show 30 days</button>';return hero.replace('<section class="dash-hero">','<section class="dash-hero is-zero-hero">')+`<section class="dash-lower is-zero"><p class="dash-zero-line">No usage ${esc(label)}.${more}</p></section>`+statusHTML;}
    return hero+statsHTML+viewsHTML(data)+statusHTML;
  }
  // Three graphs on one track: usage over time, models, and kinds of work. Arrows, the arrow keys and the names slide between them.
  const VIEWS=[["usage","Usage"],["models","Models"],["work","Work"]];
  const currentView=()=>{const value=readPref("branchglanceInsightsView","usage");return VIEWS.some(([id])=>id===value)?value:"usage";};
  const MODEL_COLORS={codex:["#6c72ff","#9da1ff","#858aff","#c9cbff"],claude:["#e8813f","#f2a878","#c9743c","#f7cdb0"]};
  const KIND_COLORS=["#e6eaf8","#bcc4dc","#98a2bf","#7c86a5","#697391"],OTHER_COLOR="#565d72";
  const kindLabel=kind=>kind[0].toUpperCase()+kind.slice(1);
  function viewsHTML(data){
    const view=currentView(),index=VIEWS.findIndex(([id])=>id===view),work=workData(),note=work?workNote(work):null;
    const chart=data.range==="24h"&&!data.fallback&&!data.hourly?"":seriesChart(data);
    const panes={usage:chart||'<p class="dash-chart-empty">No hourly usage recorded.</p>',models:ringHTML("models",modelSlices(data,work)),work:work?ringHTML("work",kindSlices(work)):`<p class="dash-chart-empty">${data.fallback?"No work records available.":"No work records in this range. Track usage by work in Settings › Resets, Claude and history."}</p>`};
    const arrow=(step,label,path)=>`<button type="button" class="dash-arrow" data-dashboard-step="${step}" aria-label="${label} graph" title="${label} graph (${step<0?"←":"→"})"><svg class="ic" viewBox="0 0 12 12" aria-hidden="true"><path d="${path}"/></svg></button>`;
    const notes={usage:chartNote(data),work:note?.text||""};
    return `<section class="dash-views" data-view="${view}" style="--view:${index}"><div class="dash-view-head">${arrow(-1,"Previous","M7.5 2.5 4 6l3.5 3.5")}<div class="dash-segment" role="group" aria-label="Graph">${VIEWS.map(([id,label])=>`<button type="button" data-dashboard-view="${id}" aria-pressed="${id===view}" class="${id===view?"is-active":""}">${label}</button>`).join("")}</div>${arrow(1,"Next","M4.5 2.5 8 6 4.5 9.5")}<div class="dash-view-notes">${Object.entries(notes).map(([id,text])=>`<span data-pane="${id}" class="${id==="usage"?"dash-chart-note":"dash-work-note"}"${id==="work"&&note?` title="${esc(note.title)}"`:""}>${esc(text)}</span>`).join("")}</div></div><div class="dash-stage"><div class="dash-track">${VIEWS.map(([id,label])=>`<div class="dash-pane" data-pane="${id}" role="group" aria-label="${label}"${id===view?"":" inert"}>${panes[id]}</div>`).join("")}</div></div></section>`;
  }
  function showView(id){
    const index=VIEWS.findIndex(([name])=>name===id);if(index<0)return;
    dismissTooltip();writePref("branchglanceInsightsView",id);
    const box=$("#dashboard-insights .dash-views");if(!box)return;
    box.dataset.view=id;box.style.setProperty("--view",String(index));
    box.querySelectorAll("[data-dashboard-view]").forEach(button=>{const active=button.dataset.dashboardView===id;button.classList.toggle("is-active",active);button.setAttribute("aria-pressed",String(active));});
    box.querySelectorAll(".dash-pane").forEach(pane=>{pane.inert=pane.dataset.pane!==id;});
  }
  const stepView=step=>{const index=VIEWS.findIndex(([id])=>id===currentView());showView(VIEWS[(index+step+VIEWS.length)%VIEWS.length][0]);};
  // Models beyond the fifth fold into Other. Each slice also carries what that model was used for, when the ledger knows.
  function modelSlices(data,work){
    const key=data.heroKey==="apiEquivalentCost"?"apiEquivalentCost":"tokens",used={codex:0,claude:0},tones=work?kindColors(work):{};
    const all=data.models.filter(row=>row.tokens!==0),top=all.length>6?all.slice(0,5):all,rest=all.slice(top.length);
    const sumOf=field=>{const values=rest.map(row=>finite(row[field])).filter(value=>value!=null);return values.length?values.reduce((sum,value)=>sum+value,0):null;};
    const rows=top.map(row=>{const family=modelKey(row.raw),colors=MODEL_COLORS[family];return {...row,color:colors[Math.min(used[family]++,colors.length-1)]};});
    if(rest.length)rows.push({name:`${rest.length} more`,names:rest.map(row=>row.name),color:OTHER_COLOR,tokens:sumOf("tokens"),apiEquivalentCost:sumOf("apiEquivalentCost"),partial:rest.some(row=>row.partial||finite(row.apiEquivalentCost)==null)});
    return rows.map(row=>{
      const cells=work?.rows.find(item=>!item.other&&(item.name===row.name||item.name.startsWith(row.name+" (")))?.cells||{};
      const rate=!row.names&&!row.partial&&finite(row.apiEquivalentCost)!=null&&row.tokens>0?`${exactMoney(Number((row.apiEquivalentCost/row.tokens*1e6).toFixed(2)))} per 1M tokens`:"";
      return {name:row.name,color:row.color,value:Math.max(0,finite(row[key])||0),tokens:row.tokens,cost:row.apiEquivalentCost,partial:row.partial,parts:(work?.kinds||[]).map(kind=>({name:kindLabel(kind),color:tones[kind],value:cellValue(work,cells[kind])})),fact:row.names?row.names.join(", "):[rate,row.longContext?"includes long context":""].filter(Boolean).join(", ")};
    });
  }
  // One colour per kind of work, largest first, the same in both rings.
  function kindColors(work){const colors={};let next=0;for(const kind of kindsBySize(work))colors[kind]=kind==="other"?OTHER_COLOR:KIND_COLORS[next++%KIND_COLORS.length];return colors;}
  const kindsBySize=work=>[...work.kinds].sort((a,b)=>(a==="other")-(b==="other")||cellValue(work,work.totals.cells[b])-cellValue(work,work.totals.cells[a]));
  const cellValue=(work,cell)=>!cell?0:work.metric==="cost"?cell.known:cell.tokens;
  function kindSlices(work){
    const used={codex:0,claude:0},colors=work.rows.map(row=>{if(row.other)return OTHER_COLOR;const family=modelKey(row.raw),list=MODEL_COLORS[family];return list[Math.min(used[family]++,list.length-1)];});
    const tones=kindColors(work);
    return kindsBySize(work).map(kind=>{
      const cell=work.totals.cells[kind];
      return {name:kindLabel(kind),color:tones[kind],value:cellValue(work,cell),tokens:cell?.tokens||0,cost:cell?.priced?cell.known:null,partial:cell?.unpriced,parts:work.rows.map((row,n)=>({name:row.other?`${row.count} more`:row.name,color:colors[n],value:cellValue(work,row.cells[kind])})),fact:kind==="other"&&work.foldedKindNames.length?`Includes ${joinNames(work.foldedKindNames)}`:""};
    });
  }
  const shareText=(value,total)=>{const share=100*value/total;return share>0&&share<1?"<1%":`${Math.round(share)}%`;};
  const costText=row=>finite(row.cost)==null?'<span class="dash-none" role="img" aria-label="No published price">—</span>':row.partial?`<span title="Some usage has no published price"><span aria-hidden="true">≥</span><span class="sr-only">At least </span>${esc(lowerMoney(row.cost))}</span>`:esc(compactMoney(row.cost));
  // A ring, its list, and the selected slice's own split. Pointing at a slice or a row selects it.
  function ringHTML(id,slices){
    const total=slices.reduce((sum,row)=>sum+row.value,0),most=Math.max(...slices.map(row=>row.value));
    if(!slices.length||!total)return `<p class="dash-chart-empty">${slices.length&&state.metric==="cost"?"No published prices for this usage.":"Nothing recorded for this range."}</p>`;
    const picked=Math.max(0,slices.findIndex(row=>row.name===state.slices?.[id])),on=i=>i===picked?" is-on":"";
    let at=0;
    const arcs=slices.map((row,i)=>{const size=100*row.value/total,start=at;at+=size;if(!(size>0))return "";const gap=slices.length>1?Math.min(.8,size/2):0;return `<circle class="dash-slice${on(i)}" data-slice="${i}" cx="60" cy="60" r="48" pathLength="100" style="stroke:${row.color};--len:${(size-gap).toFixed(2)};stroke-dashoffset:${(-start).toFixed(2)}"/>`;}).join("");
    const centers=slices.map((row,i)=>`<span class="dash-ring-label${on(i)}" data-slice="${i}"><b>${shareText(row.value,total)}</b>${esc(row.name)}</span>`).join("");
    const rows=slices.map((row,i)=>`<button type="button" class="dash-slice-row${on(i)}" data-slice="${i}" data-name="${esc(row.name)}" aria-pressed="${i===picked}"><span>${esc(row.name)}</span><span class="dash-slice-bar" aria-hidden="true"><i style="width:${(100*row.value/most).toFixed(1)}%;background:${row.color}"></i></span><span>${shareText(row.value,total)}</span><span>${finite(row.tokens)==null?"—":esc(number(row.tokens))}</span><span>${costText(row)}</span></button>`).join("");
    const details=slices.map((row,i)=>{const parts=row.parts.filter(part=>part.value>0).sort((a,b)=>b.value-a.value),sum=parts.reduce((value,part)=>value+part.value,0);return `<div class="dash-slice-detail${on(i)}" data-slice="${i}" aria-hidden="${i!==picked}">${sum?`<div class="dash-parts" aria-hidden="true">${parts.map(part=>`<span style="flex:${part.value};background:${part.color}"></span>`).join("")}</div><div class="dash-part-names">${parts.slice(0,4).map(part=>`<span><span style="color:${part.color}">${esc(part.name)}</span> <b>${shareText(part.value,sum)}</b></span>`).join("")}</div>`:""}${row.fact?`<p>${esc(row.fact)}</p>`:""}</div>`;}).join("");
    return `<div class="dash-ring-view" data-ring="${id}"><div class="dash-ring"><svg viewBox="0 0 120 120" aria-hidden="true"><circle class="dash-ring-track" cx="60" cy="60" r="48"/>${arcs}</svg><div class="dash-ring-center" aria-hidden="true">${centers}</div></div><div class="dash-slices"><div class="dash-slice-head" aria-hidden="true"><span></span><span></span><span>Share</span><span>Tokens</span><span>Cost</span></div>${rows}<div class="dash-slice-details">${details}</div></div></div>`;
  }
  function selectSlice(node){
    const box=node.closest?.("[data-ring]"),index=node.dataset.slice;if(!box||index==null)return;
    box.querySelectorAll("[data-slice]").forEach(el=>{const active=el.dataset.slice===index;el.classList.toggle("is-on",active);if(el.hasAttribute("aria-pressed"))el.setAttribute("aria-pressed",String(active));if(el.classList.contains("dash-slice-detail"))el.setAttribute("aria-hidden",String(!active));});
    (state.slices||(state.slices={}))[box.dataset.ring]=box.querySelector(`.dash-slice-row[data-slice="${index}"]`)?.dataset.name;
  }
  // By work: ledger tokens per model and kind of work. It takes the place of the Models list; the side column stays on the right.
  // Kinds outside the classifier's list fold into Other, so every cell, row and column adds up to the ledger's totals.
  const WORK_KINDS=["build","review","check","research","chore","design","explore","lead","other"];
  // Cost figures use cents below $100, whole dollars from $100, and compact thousands from $10,000.
  const compactMoney=value=>{const n=finite(value)||0;if(n>=10000){const scaled=n/1000,rounded=Math.round(scaled*10)/10;return "$"+String(rounded).replace(/\.0$/ ,"")+"k";}if(n>=100)return "$"+Math.round(n).toLocaleString("en-US");return "$"+n.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});};
  // A lower bound rounds down, so "at least" never claims more than is known.
  const lowerMoney=value=>{const n=Math.max(0,finite(value)||0),floor=n>=10000?Math.floor(n/100)*100:n>=100?Math.floor(n):Math.floor(n*100)/100;return compactMoney(floor);};
  const headlineMoney=value=>finite(value)!=null&&value>=1000?"$"+Math.round(value).toLocaleString("en-US"):money(value);
  const exactMoney=value=>"$"+(finite(value)||0).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:6});
  const workCell=()=>({tokens:0,known:0,priced:false,unpriced:false});
  const addCell=(into,cell)=>{into.tokens+=cell.tokens;into.known+=cell.known;into.priced=into.priced||cell.priced;into.unpriced=into.unpriced||cell.unpriced;return into;};
  function workData(){
    const ledger=state.ledger;
    if(!ledger||state.ledgerRange!==state.range||!Array.isArray(ledger.rows)||!ledger.rows.length)return null;
    const byModel=new Map();
    for(const row of ledger.rows){
      if(hiddenProviders.has(String(row.provider||"")))continue;
      const tokens=finite(row.totalTokens)||0;if(tokens<=0)continue;
      const kind=WORK_KINDS.includes(row.kind)?row.kind:"other",id=`${row.provider}\u0000${row.modelId}`;
      let model=byModel.get(id);
      if(!model)byModel.set(id,model={provider:String(row.provider||""),name:modelName(row.modelId)||String(row.displayName||"unknown"),raw:row.modelId,total:0,cells:{}});
      const cost=finite(row.knownCostUsd);
      addCell(model.cells[kind]||(model.cells[kind]=workCell()),{tokens,known:cost||0,priced:cost!=null,unpriced:row.costComplete===false||finite(row.unpricedTokens)>0||cost==null});
      model.total+=tokens;
    }
    const metric=state.metric==="cost"?"cost":"tokens",measure=row=>metric==="cost"?Object.values(row.cells).reduce((sum,cell)=>sum+cell.known,0):row.total;
    const ranked=[...byModel.values()].sort((a,b)=>measure(b)-measure(a));
    if(!ranked.length)return null;
    // Models and By work keep four named rows and fold the rest into one Other row.
    let rows=ranked;
    if(ranked.length>5){
      const rest=ranked.slice(4),other={provider:"",name:`Other (${rest.length} models)`,other:true,count:rest.length,total:0,cells:{}};
      for(const model of rest){other.total+=model.total;for(const [kind,cell] of Object.entries(model.cells))addCell(other.cells[kind]||(other.cells[kind]=workCell()),cell);}
      rows=[...ranked.slice(0,4),other];
    }
    // The same model name under two providers (unknown, say) gets its provider appended.
    const names=rows.map(row=>row.name);
    rows.forEach(row=>{if(!row.other&&names.filter(name=>name===row.name).length>1)row.name+=` (${row.provider})`;});
    let kinds=WORK_KINDS.filter(kind=>rows.some(row=>row.cells[kind]?.tokens>0)),foldedKindNames=[];
    // Past five named kinds, the smallest fold into Other.
    const namedKinds=kinds.filter(kind=>kind!=="other"),folded=namedKinds.length>5?namedKinds.length-5:0;if(folded){const kindTokens=kind=>rows.reduce((sum,row)=>sum+(row.cells[kind]?.tokens||0),0);const keep=kinds.filter(kind=>kind!=="other").sort((a,b)=>kindTokens(b)-kindTokens(a)).slice(0,5);foldedKindNames=kinds.filter(kind=>kind!=="other"&&!keep.includes(kind));for(const row of rows)for(const kind of kinds){if(keep.includes(kind)||kind==="other")continue;const cell=row.cells[kind];if(cell){addCell(row.cells.other||(row.cells.other=workCell()),cell);delete row.cells[kind];}}kinds=WORK_KINDS.filter(kind=>keep.includes(kind)||(kind==="other"&&rows.some(row=>row.cells.other?.tokens>0)));}
    const totals={cells:{},all:workCell()};
    for(const row of rows){row.sum=workCell();for(const kind of kinds){const cell=row.cells[kind];if(cell){addCell(totals.cells[kind]||(totals.cells[kind]=workCell()),cell);addCell(row.sum,cell);addCell(totals.all,cell);}}}
    return {rows,kinds,totals,coverage:ledger.coverage||{},service:ledger.service||{},metric,folded,foldedKindNames};
  }
  // Coverage stays visible: anything short of complete says so, with its causes.
  function workNote(work){
    const coverage=work.coverage;
    if(work.service.state==="error")return {text:"Ledger paused",title:"The ledger hit an error and is retrying; figures are from its last pass."};
    if(coverage.status==="catching-up")return {text:"Catching up",title:"Still reading older transcripts; totals will grow."};
    if(coverage.status==="verifying"){const stamp=coverage.lastIngestedAt?new Date(coverage.lastIngestedAt):null,last=stamp&&!Number.isNaN(stamp.getTime())?stamp.toLocaleString():"time unavailable";return {text:"Rechecking",title:`Some recent usage is waiting for its file to be re-checked. The ledger has not confirmed completion. Last ingestion ${last}.`};}
    if(coverage.status!=="partial")return null;
    const causes=[[coverage.gapCount,"gap","gaps"],[coverage.unknownUsageRecords,"turn without usage","turns without usage"],[coverage.readFailures,"read failure","read failures"]]
      .filter(([count])=>finite(count)>0).map(([count,one,many])=>`${number(count)} ${count===1?one:many}`);
    const missing=Array.isArray(coverage.providersNotCollected)&&coverage.providersNotCollected.length?[`${coverage.providersNotCollected.join(", ")} not collected`]:[];
    const all=[...causes,...missing];
    return {text:`Partial${all.length?`, ${all[0]}`:""}`,title:`Some usage could not be counted exactly: ${all.join(", ")||"see coverage"}.`};
  }
  async function loadLedger(range){
    const token=state.ledgerToken=(state.ledgerToken||0)+1;
    const drop=()=>{if(state.ledger!=null){state.ledger=null;state.ledgerKey="";state.renderKey="";render();}};
    try{
      const response=await fetch("/api/ledger?range="+encodeURIComponent(range),{cache:"no-store",signal:AbortSignal.timeout(10000)});
      if(token!==state.ledgerToken)return;
      if(!response.ok){drop();return;}
      const value=await response.json();if(token!==state.ledgerToken)return;
      if(!Array.isArray(value?.rows)){drop();return;}
      // Compare what the view shows, not just the revision: hours age out of a rolling range without any new ingestion.
      const key=JSON.stringify([range,value.range,value.rows,value.coverage,value.pricingVersion,value.service?.state]);
      if(key===state.ledgerKey&&state.ledgerRange===range)return;
      state.ledger=value;state.ledgerRange=range;state.ledgerKey=key;state.renderKey="";render();
    }catch{if(token===state.ledgerToken)drop();}
  }
  // Plan multiple: 30-calendar-day (incl. today) API-equivalent cost over the plan price, per provider. It reads the 30-day window whatever range is selected, so the multiple means the same on every tab.
  const PLAN_PROVIDERS=["Codex","Claude"];
  const planPrice=name=>{const raw=Number(readPref(`branchglancePlanPrice.${name}`,""));return Number.isFinite(raw)&&raw>0?raw:null;};
  // A lower bound (unpriced models present) that rounds to zero reads "0.0", never "<0.1", which would claim an upper bound.
  const planMultiple=(value,lowerBound)=>{if(lowerBound){const precision=value>=10?0:1,factor=10**precision;return (Math.floor(value*factor)/factor).toFixed(precision);}return value<.1?"<0.1":value>=10?Math.round(value).toLocaleString("en-US"):value.toFixed(1);};
  function rollingRows(){
    const sum=values=>{const present=values.map(finite).filter(value=>value!==null);return present.length?present.reduce((total,value)=>total+value,0):null;};
    return state.month.providers.map(p=>{
      const series=Array.isArray(p.series)?p.series:[];
      const unpriced=p.totals?.costPartial===true||(Array.isArray(p.totals?.unpricedModels)&&p.totals.unpricedModels.length>0)
        ||(Array.isArray(p.models)&&p.models.some(model=>model?.unpriced===true))
        ||series.some(row=>row.costPartial===true||(finite(row.tokens)>0&&finite(row.apiEquivalentCost)==null));
      return {name:String(p.name||""),tokens:sum(series.map(row=>row.tokens)),cost:sum(series.map(row=>row.apiEquivalentCost)),unpriced};
    });
  }
  async function loadMonth(){
    const token=++state.monthToken;
    const content=value=>JSON.stringify({...value,generatedAt:undefined});
    try{
      const response=await fetch("/api/insights?range=30d",{cache:"no-store",signal:AbortSignal.timeout(10000)});
      if(!response.ok)throw new Error("Rolling 30-day totals unavailable");
      const value=await response.json();
      if(token!==state.monthToken)return;
      if(!Array.isArray(value?.providers))throw new Error("Rolling 30-day totals unavailable");
      const changed=state.monthError||state.month==null||content(state.month)!==content(value);
      state.month=value;state.monthError=false;
      if(changed){state.renderKey="";render();}
    }catch{
      if(token!==state.monthToken)return;
      if(!state.monthError){state.monthError=true;state.renderKey="";render();}
    }
  }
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
    const monitorRow=state.monitors.length>1?rowHTML("Monitor",locked?"Unlock the widget to move it":"",`<select class="dash-select" aria-label="Monitor" data-dashboard-action="monitor" ${!lockReady||typeof window.pywebview?.api?.select_monitor!=="function"||locked?"disabled":""}>${state.monitors.map(row=>`<option value="${esc(row.id)}"${row.selected?" selected":""}>${esc(row.label||row.kind||"Monitor")}</option>`).join("")}</select>`):"";
    const clockRow=rowHTML("Clock","",segment("Clock format",[["12","12-hour"],["24","24-hour"]].map(([value,label])=>`<button type="button" data-dashboard-clock="${value}" aria-pressed="${clock===value}">${label}</button>`).join("")));
    const inspectionStatus={unavailable:"In use by another app",pending:"Shortcut registration is pending",stopping:"The previous shortcut could not be stopped",save_failed:"The shortcut choice could not be saved"}[state.inspection?.status]||"";
    const inspectionRow=typeof window.pywebview?.api?.get_inspection_hotkey==="function"&&typeof window.pywebview?.api?.set_inspection_hotkey==="function"?rowHTML("Open with",esc(state.inspectionMessage||inspectionStatus),segment("Open with",[["ctrl_shift_t","Ctrl+Shift+T"],["ctrl_alt_t","Ctrl+Alt+T"],["off","Off"]].map(([value,label])=>`<button type="button" data-inspection-hotkey="${value}" aria-pressed="${state.inspection?.choice===value}" ${!state.inspection?"disabled":""}>${label}</button>`).join(""))):"";
    const widget=`<section class="dash-settings-group"><h2>Widget</h2>${monitorRow}${clockRow}${inspectionRow}${error(state.placementError)}</section>`;
    const planField=name=>{const price=planPrice(name),value=Object.hasOwn(state.planDraft,name)?state.planDraft[name]:price;return `<label class="dash-plan-field" title="What you pay ${esc(name)} per month. Insights compares it with your usage."><span>$</span><input${name==="Codex"?' id="dash-plan-price"':""} type="number" min="0.01" step="any" inputmode="decimal" value="${value==null?"":esc(value)}" placeholder="Price" aria-label="${esc(name)} plan price per month in USD" data-dashboard-plan="${esc(name)}"><span>/mo</span></label>`;};
    const providerRow=name=>{
      const row=policies.find(item=>item.name===name),on=row?.collect===true&&row?.show===true,shown=window.tokenTrackerProviderDisplay?.(name)||"auto";
      const choice=on&&typeof window.tokenTrackerSetProviderDisplay==="function"?segment(`Show ${name} in the widget`,[["auto","Auto"],["show","Show"],["hide","Hide"]].map(([value,label])=>`<button type="button" data-dashboard-provider-display="${value}" data-provider-name="${esc(name)}" aria-pressed="${shown===value}"${value==="auto"?' title="Hides limits your plan doesn\'t have"':""}>${label}</button>`).join("")):"";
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
  let activePoint=null,activeMode=null,tooltipBound=false;
  function dismissTooltip(){
    activePoint=null;activeMode=null;document.querySelectorAll(".dash-point.is-hover").forEach(el=>el.classList.remove("is-hover"));const tip=$("#dash-tooltip");
    if(tip){tip.classList.remove("is-visible");tip.setAttribute("aria-hidden","true");}
  }
  // The chart's readout: one line above the bars that slides along with the pointer and never changes height.
  function bindTooltips(){
    const root=$("#dashboard-view"),tip=$("#dash-tooltip");if(!root||!tip)return;
    const el=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!=null)node.textContent=text;return node;};
    const fill=point=>{let data=null;try{data=JSON.parse(point.getAttribute("data-tip")||"");}catch{}if(!data)return false;tip.replaceChildren(el("span","tip-date",data.date),el("b","tip-total",data.total),...data.parts.map(([key,text])=>{return el("span",`tip-part ${key}`,text);}));return true;};
    const show=(point,mode)=>{
      if(point===activePoint&&mode===activeMode)return;
      const fresh=activePoint==null;activePoint=point;activeMode=mode;
      document.querySelectorAll(".dash-point.is-hover").forEach(node=>node.classList.remove("is-hover"));point.classList?.add("is-hover");
      if(!fill(point))return;
      const plot=point.closest?.(".dash-plot")?.getBoundingClientRect?.(),hit=point.querySelector?.(".dash-hit")?.getBoundingClientRect?.(),box=tip.getBoundingClientRect?.(),view=window.tokenTrackerPageView?.()||{left:0,top:0};
      if(plot&&hit&&box){const x=Math.max(plot.left,Math.min(hit.left+hit.width/2-box.width/2,plot.right-box.width));if(fresh)tip.style.transition="none";tip.style.transform=`translate(${Math.round(x-view.left)}px,${Math.round(plot.top-view.top)}px)`;if(fresh){void tip.offsetWidth;tip.style.transition="";}}
      tip.classList.add("is-visible");tip.setAttribute("aria-hidden","false");
    };
    const pointOf=event=>event.target?.closest?.(".dash-point");
    root.addEventListener("pointerover",event=>{const slice=event.target?.closest?.("circle[data-slice],.dash-slice-row");if(slice)selectSlice(slice);const point=pointOf(event);if(point&&activeMode!=="focus")show(point,"pointer");});
    root.addEventListener("focusin",event=>{const slice=event.target?.closest?.(".dash-slice-row");if(slice)selectSlice(slice);const point=pointOf(event);if(point)show(point,"focus");});
    root.addEventListener("pointerout",event=>{if(activeMode==="pointer"&&pointOf(event)&&!event.relatedTarget?.closest?.(".dash-point"))dismissTooltip();});
    root.addEventListener("focusout",event=>{if(activeMode==="focus"&&pointOf(event)&&!event.relatedTarget?.closest?.(".dash-point"))dismissTooltip();});
    root.addEventListener("scroll",()=>dismissTooltip(),true);
    // A readout placed while the window was still growing would stay in the wrong place. The next pointer move brings it back.
    window.addEventListener("resize",()=>dismissTooltip());
    root.addEventListener("pointermove",event=>{const point=pointOf(event);if(point&&activePoint==null)show(point,"pointer");});
    // Escape dismisses a visible readout and is consumed so the dashboard stays open. With none, Escape is left alone.
    window.addEventListener("keydown",event=>{if(event.key!=="Escape"||!tip.classList?.contains?.("is-visible"))return;dismissTooltip();event.stopPropagation();event.preventDefault();},true);
    // Roving focus: one point is in the tab order. Arrows move focus (and the tooltip with it); Home and End jump to the ends.
    root.addEventListener("keydown",event=>{
      const point=event.target?.closest?.(".dash-point");if(!point)return;
      const points=[...(point.closest(".dash-chart")?.querySelectorAll(".dash-point")||[])],index=points.indexOf(point);if(index<0)return;
      const last=points.length-1,next={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:last}[event.key];
      if(next==null)return;
      const target=points[Math.max(0,Math.min(last,next))];event.preventDefault();
      points.forEach(p=>p.setAttribute("tabindex",p===target?"0":"-1"));target.focus();
    });
  }
  function bindTooltipsOnce(){if(tooltipBound)return;tooltipBound=true;bindTooltips();}
  function cancelFade(){
    state.fadeVersion++;if(state.fadeTimer!=null)clearTimeout(state.fadeTimer);state.fadeTimer=null;$("#dashboard-content")?.classList.remove("is-switching");
    state.pendingViewChange=null;
    const root=$("#dashboard-view");if(root)root.dataset.tab=state.tab;
  }
  function crossFade(change,targetTab){
    dismissTooltip();cancelFade();const content=$("#dashboard-content"),generation=state.fadeVersion;
    if(targetTab){const root=$("#dashboard-view");if(root)root.dataset.tab=targetTab;}
    if(!content||reducedMotion()){change();return;}
    content.classList.add("is-switching");
    state.fadeTimer=setTimeout(()=>{state.fadeTimer=null;if(generation!==state.fadeVersion||!state.open)return;change();requestAnimationFrame(()=>{if(generation===state.fadeVersion&&state.open)content.classList.remove("is-switching");});},90);
  }
  // The 24h view has no hourly chart, so its panel is shorter. The widget window follows (see windowHeight).
  const cachedEmptyRange=()=>{
    if(!state.insights)return false;
    const cachedRange=state.resultRange||(isRange(state.insights.range)?state.insights.range:null);
    return cachedRange===state.range&&finite(insightsData(false).totals.tokens)===0;
  };
  const compactPanel=()=>{
    if(state.tab!=="insights"||!state.insights)return false;
    const data=insightsData(false);
    if(cachedEmptyRange())return true;
    // Retain the existing one-line zero-state behavior when the range marker is absent.
    if(finite(data.totals.tokens)===0)return true;
    if(state.range!=="24h")return false;
    return !(data.fallback||data.hourly);
  };
  const DASHBOARD_HEIGHT=548,COMPACT_DASHBOARD_HEIGHT=478;
  const windowHeight=()=>cachedEmptyRange()||compactPanel()?COMPACT_DASHBOARD_HEIGHT:DASHBOARD_HEIGHT;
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
    document.querySelectorAll("[data-dashboard-metric]").forEach(button=>{const metric=button.dataset.dashboardMetric,active=metric===state.metric,blocked=metric==="cost"&&unpriced;button.classList.toggle("is-active",active);button.classList.toggle("is-unavailable",blocked);button.setAttribute("aria-pressed",String(active));button.setAttribute("aria-disabled",String(blocked));button.title=blocked?"No priced usage for the shown providers":"";});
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
    dismissTooltip();content.classList.add("is-switching");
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
    syncSegments();syncSize();state.renderKey="";
    if(rangeChanged)void loadInsights();
    render();
    requestAnimationFrame(()=>{if(generation===state.fadeVersion&&state.open)$("#dashboard-content")?.classList.remove("is-switching");});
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
  function render(){
    if(!state.open)return;
    const active=document.activeElement,focusData=active?.dataset||{};
    const insightsKey=[state.version,state.source,state.range,state.metric,state.tab,clockPref()].join("|");
    if(insightsKey!==state.renderKey){dismissTooltip();state.renderKey=insightsKey;const insights=$("#dashboard-insights");if(insights){insights.innerHTML=insightsHTML();let replacement=null;if(focusData.dashboardProvider!=null)replacement=[...insights.querySelectorAll("[data-dashboard-provider]")].find(node=>node.dataset.dashboardProvider===focusData.dashboardProvider);else if(focusData.dashboardRange)replacement=insights.querySelector(`[data-dashboard-range="${focusData.dashboardRange}"]`);else if(focusData.dashboardMetric)replacement=insights.querySelector(`[data-dashboard-metric="${focusData.dashboardMetric}"]`);else if(focusData.dashboardView)replacement=insights.querySelector(`[data-dashboard-view="${focusData.dashboardView}"]`);else if(focusData.dashboardStep)replacement=insights.querySelector(`[data-dashboard-step="${focusData.dashboardStep}"]`);else if(focusData.name!=null&&focusData.slice!=null)replacement=[...insights.querySelectorAll(".dash-slice-row")].find(node=>node.dataset.name===focusData.name);replacement?.focus?.();}}
    const settings=$("#dashboard-settings");
    if(settings&&state.tab==="settings"){
      const settingsKey=[state.source,JSON.stringify(state.policy),state.identity?.version,state.identity?.build,state.settingsLoaded,state.settingsStatus,state.settingsBusy,state.settingsError,state.planError,state.manageError,state.inspectionMessage,state.lock?.revision,state.keepOpen?.keepOpenRevision,state.inspection?.choice,state.inspection?.status,readPref("branchglanceClockFormat","12"),state.monitors.map(m=>`${m.id}:${m.label}:${m.selected}`).join("|")].join("|");
      if(settingsKey!==state.settingsRenderKey){const focus=document.activeElement,selector=focus?.dataset?.dashboardAction?`[data-dashboard-action="${focus.dataset.dashboardAction}"]`:focus?.dataset?.dashboardProviderDisplay?`[data-dashboard-provider-display="${focus.dataset.dashboardProviderDisplay}"][data-provider-name="${focus.dataset.providerName}"]`:focus?.dataset?.dashboardClock?`[data-dashboard-clock="${focus.dataset.dashboardClock}"]`:focus?.dataset?.dashboardPlan?`[data-dashboard-plan="${focus.dataset.dashboardPlan}"]`:focus?.dataset?.inspectionHotkey?`[data-inspection-hotkey="${focus.dataset.inspectionHotkey}"]`:null,oldGroup=settings.querySelector(".dash-reset-group");state.settingsRenderKey=settingsKey;const template=document.createElement("template");template.innerHTML=settingsHTML();const newGroup=template.content.querySelector(".dash-reset-group"),src=group=>group?.querySelector("iframe.reset-embed")?.getAttribute("src");
        // Moving an iframe in the DOM reloads it, so a mounted reset form stays where it is and only its siblings are replaced.
        if(oldGroup&&newGroup&&src(oldGroup)&&src(oldGroup)===src(newGroup)){const keep=oldGroup.parentNode,nodes=[...newGroup.parentNode.childNodes],at=nodes.indexOf(newGroup);[...keep.childNodes].forEach(node=>{if(node!==oldGroup)node.remove();});oldGroup.before(...nodes.slice(0,at));oldGroup.after(...nodes.slice(at+1));}
        else settings.replaceChildren(template.content);
        state.frame=settings.querySelector("iframe.reset-embed");if(selector)settings.querySelector(selector)?.focus();}
    }
    if(state.focusPlanPrice&&state.tab==="settings"){const input=$(`#dashboard-settings [data-dashboard-plan="${state.focusPlanPrice}"]`);if(input){state.focusPlanPrice=null;input.focus();input.scrollIntoView?.({block:"center"});}}
    bindTooltipsOnce();
    syncSize();
  }
  function open({source,tab}={}){
    state.opener=document.activeElement;state.open=true;state.tab=tab==="settings"?"settings":"insights";if(typeof source==="string")state.source=source;
    state.range=storedRange();
    state.metricExplicit=readPref("branchglanceInsightsMetric",null)!==null;state.metric=readPref("branchglanceInsightsMetric","tokens");if(!["tokens","cost"].includes(state.metric))state.metric="tokens";
    const root=$("#dashboard-view");if(root){root.hidden=false;root.inert=false;root.setAttribute("aria-hidden","false");}
    syncTabs();syncSegments();render();const byKey=Date.now()-(state.keyAt||0)<1000;requestAnimationFrame(()=>{const tab=$("#dashboard-tab-"+state.tab);if(!tab)return;if(byKey)tab.focus();else tab.focus({focusVisible:false});});void loadInsights();void loadMonth();if(state.tab==="settings")void loadSettings();
    if(state.refreshTimer!=null)clearInterval(state.refreshTimer);
    state.refreshTimer=setInterval(()=>{if(state.open&&!state.loading)void loadInsights();void loadMonth();},120000);
  }
  function close(){
    state.open=false;state.loadToken++;state.loading=false;state.fadeVersion++;if(state.fadeTimer!=null)clearTimeout(state.fadeTimer);state.fadeTimer=null;state.pendingViewChange=null;if(state.refreshTimer!=null)clearInterval(state.refreshTimer);state.refreshTimer=null;dismissTooltip();
    $("#dashboard-content")?.classList.remove("is-switching");const root=$("#dashboard-view");if(root){root.hidden=true;root.inert=true;root.setAttribute("aria-hidden","true");}
    state.frame=null;state.settingsRenderKey="";const opener=state.opener;state.opener=null;requestAnimationFrame(()=>{const valid=opener&&opener.isConnected!==false&&!opener.disabled&&!opener.hidden&&opener.getClientRects?.().length!==0;const target=valid?opener:$("#dashboard-open");target?.focus?.({preventScroll:true,focusVisible:false});});
  }
  function normalizeStats(snapshot){
    const providers=Array.isArray(snapshot?.providers)?snapshot.providers:[];
    return {fallback:true,generatedAt:snapshot?.generatedAt||null,providers:providers.map(row=>{const cache=row?.cache||{};return {name:row?.name,totals:{tokens:finite(row?.tracked31Days),apiEquivalentCost:finite(row?.apiEquivalentCost??cache.apiEquivalentCost),sessions:finite(row?.sessions),subagentsActive:finite(row?.subagentsActive),activeHours:finite(row?.activeHours),cacheHitRate:finite(row?.cacheHitRate??cache.percent)},previous:null,series:(Array.isArray(row?.activity)?row.activity:[]).map(item=>({date:item.date,tokens:finite(item.value??item.tokens),apiEquivalentCost:finite(item.apiEquivalentCost)})).filter(item=>/^\d{4}-\d\d-\d\d$/.test(item.date||"")),models:(Array.isArray(row?.modelUsage)?row.modelUsage:[]).map(item=>({name:item?.model,tokens:finite(item?.tokens),apiEquivalentCost:finite(item?.apiEquivalentCost)})),limitPeaks:row?.limitPeaks||null};})};
  }
  async function loadInsights(){
    const token=++state.loadToken,requestRange=state.range;
    void loadLedger(requestRange);
    return await loadInsightsOnce(token,requestRange);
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
    const display=event.target?.closest?.("[data-dashboard-provider-display]");if(display){setProviderDisplay(display.dataset.providerName,display.dataset.dashboardProviderDisplay);return;}
    const provider=event.target?.closest?.("[data-dashboard-provider]");if(provider){toggleProvider(provider.dataset.dashboardProvider);return;}
    const range=event.target?.closest?.("[data-dashboard-range]");if(range){setRange(range.dataset.dashboardRange);return;}
    const metric=event.target?.closest?.("[data-dashboard-metric]");if(metric){setMetric(metric.dataset.dashboardMetric);return;}
    const view=event.target?.closest?.("[data-dashboard-view]");if(view){showView(view.dataset.dashboardView);return;}
    const step=event.target?.closest?.("[data-dashboard-step]");if(step){stepView(Number(step.dataset.dashboardStep));return;}
    const slice=event.target?.closest?.(".dash-slice-row");if(slice){selectSlice(slice);return;}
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
    // Opening the page leaves an invisible focus on its tab; the arrows mean the graphs then, as they do anywhere else on Insights.
    if(!tab||tab.matches?.(":focus-visible")===false){
      if(state.open&&state.tab==="insights"&&(event.key==="ArrowLeft"||event.key==="ArrowRight")&&!event.altKey&&!event.ctrlKey&&!event.metaKey&&!event.target?.closest?.(".dash-point,input,select,textarea")){event.preventDefault();stepView(event.key==="ArrowRight"?1:-1);}
      return;
    }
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
  if(window.__TOKEN_TRACKER_DASHBOARD_TEST__)window.__tokenTrackerDashboardTest={compactPanel,insightsData,seriesChart,insightsHTML,settingsHTML,statusText,normalizeStats,emptyHTML,planStat,planMultiple,storedRange,toggleProvider,loadMonth,setPlanPrice,setSnapshot,setSource,setRange,setMetric,setClockFormat,loadInsights,loadInsightsOnce,workData,viewsHTML,ringHTML,modelSlices,kindSlices,showView,stepView,selectSlice,workNote,loadLedger,debugIssueURL,previewDebugReport,copyDebugReport,openDebugIssue,chooseMonitor,setInspectionHotkey,waitForBridge,state};
})();
