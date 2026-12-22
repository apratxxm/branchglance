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
const codexUnpriced=()=>({name:"Codex",totals:{tokens:1e9,apiEquivalentCost:31.51,sessions:12,subagentsActive:0,activeHours:0,cacheHitRate:null,costPartial:true,unpricedModels:["gpt-6-luna","gpt-6.1-sol"]},previous:null,series:series(1e9),models:[{name:"gpt-6-luna",tokens:0.8e9,apiEquivalentCost:null},{name:"gpt-6.1-sol",tokens:0.16e9,apiEquivalentCost:null},{name:"gpt-6-codex",tokens:0.04e9,apiEquivalentCost:31.51}],limitPeaks:{fiveHour:null,weekly:null}});
const codexMostlyPriced=()=>({...codexUnpriced(),totals:{tokens:1e9,apiEquivalentCost:31.51,sessions:12,subagentsActive:0,activeHours:0,cacheHitRate:null,costPartial:true,unpricedModels:["gpt-6.1-sol"]},models:[{name:"gpt-6-codex",tokens:0.8e9,apiEquivalentCost:31.51},{name:"gpt-6.1-sol",tokens:0.2e9,apiEquivalentCost:null}]});
const payload=providers=>({range:"30d",generatedAt:today.toISOString(),providers});

// (2) Mostly-unpriced ranges default to Tokens; the user can still pick Cost and sees the partial note.
values.clear();
responseQueue=[{ok:true,json:async()=>payload([codexUnpriced()])}];
dashboard.state.metric="cost";dashboard.state.metricExplicit=false;
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"tokens","96% unpriced tokens default the toggle to Tokens");
assert.match(dashboard.insightsHTML(),/<span class="dash-hero-mag">B<\/span><\/strong><span class="sr-only"> tokens/);
assert.doesNotMatch(dashboard.insightsHTML(),/dash-cost-note/);

dashboard.setMetric("cost");
assert.equal(dashboard.state.metric,"cost","the user can still choose Cost");
responseQueue=[{ok:true,json:async()=>payload([codexUnpriced()])}];
await dashboard.loadInsights();
assert.equal(dashboard.state.metric,"cost","an explicit Cost choice survives later loads");
const partial=dashboard.insightsHTML();
assert.match(partial,/<strong class="dash-hero-number">\$/);
assert.doesNotMatch(partial,/Recorded subtotal \/ estimate/,"the subtotal line under the figure is removed");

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

// (3) Model table shows up to five rows, folding the rest into Other.
const many=Array.from({length:8},(_,index)=>({name:`claude-opus-${index}.5`,tokens:(8-index)*1e8,apiEquivalentCost:(8-index)}));
dashboard.state.insights=payload([{name:"Claude",totals:{tokens:2.8e9,apiEquivalentCost:28,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},previous:null,series:series(2.8e9),models:many,limitPeaks:{fiveHour:null,weekly:null}}]);
dashboard.state.metric="cost";
let html=dashboard.insightsHTML();
assert.equal((html.match(/class="dash-slice-row/g)||[]).length,6,"more than six models fold: top five plus one Other row");
assert.match(html,/data-name="3 more"/,"the models beyond the top five sum into one Other row");
const few=many.slice(0,5);
dashboard.state.insights=payload([{name:"Claude",totals:{tokens:2.8e9,apiEquivalentCost:28,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},previous:null,series:series(2.8e9),models:few,limitPeaks:{fiveHour:null,weekly:null}}]);
html=dashboard.insightsHTML();
assert.equal((html.match(/class="dash-slice-row/g)||[]).length,5);
assert.doesNotMatch(html,/data-name="\d+ more"/,"no Other row when every model fits");

// (4) Insights and Settings never scroll: the shared body is clipped to the fixed panel at every range and on both tabs.
assert.match(css,/\.dashboard-content\{[^}]*overflow:hidden/);
assert.doesNotMatch(css,/\.dashboard-content\{[^}]*overflow:auto/);
assert.doesNotMatch(css,/data-tab="settings"\] \.dashboard-content\{[^}]*overflow:auto/);
assert.match(css,/\.dashboard-view :not\(\.dashboard-content\)\{scrollbar-width:none;\}/);
assert.match(css,/#dashboard-view\{[^}]*--d-right:232px/,"Insights and Settings share the fixed right rail");
assert.match(css,/\.dash-lower\{[^}]*grid-template-columns:minmax\(0,1fr\) var\(--d-right\)/,"lower Insights sections use the shared right rail");
assert.doesNotMatch(css,/\.dash-model-name\.(claude|codex)\{color:|\.dash-model-name\.(claude|codex)\{[^}]*text-shadow/ ,"provider colours and glow stay off model names");
assert.doesNotMatch(css,/\.dash-peaks-table tbody th\.(claude|codex)-color\{[^}]*text-shadow/ ,"Quota provider names have no glow");
assert.doesNotMatch(css,/\.(claude|codex)-color \.dash-legend-name\{/ ,"provider colours and glow stay off hero legend names");
assert.match(css,/\.dash-plan-set\{[^}]*color:var\(--d-sub\)/ ,"Set plan is a quiet text button");
assert.match(css,/\.dash-plan-set:hover,\.dash-plan-set:focus-visible\{text-decoration:underline;\}/ ,"Set plan underlines only on hover or focus");
assert.match(css,/\.dash-plan-set:focus-visible\{outline:2px solid var\(--d-codex-text\);outline-offset:2px;\}/ ,"Set plan uses the dashboard's Codex focus ring");
assert.match(css,/\.dash-notice\{[^}]*line-height:18px/,"the failure notice fits the 18px hero meta row");
assert.match(css,/\.dash-fail\{[^}]*color:var\(--d-ink\);font-weight:600/,"the failure label uses strong neutral error styling");
assert.match(css,/\.dash-status-line\.error\{[^}]*color:var\(--d-ink\);font-weight:600/,"Insights status errors use strong neutral error styling");
assert.match(css,/\.dash-setting-error\{[^}]*color:var\(--d-ink\)[^}]*font-weight:600/,"Settings errors use strong neutral error styling");
assert.match(css,/\.dash-status-line\.is-freshness\{[^}]*position:static;flex:0 0 22px[^}]*color:var\(--d-mute\);font-size:12px[^}]*text-align:right/ ,"freshness has a reserved, right-aligned line below the plot");
assert.match(css,/\.dash-plot\{[^}]*min-height:140px/ ,"moving freshness below the plot keeps the chart's 140px minimum");

// (5) Plan multiple: rolling 30-day API-equivalent cost over the stored plan price, shown per provider in the legend. An unset price offers "Set plan" instead of assuming a price. Unpriced models give a lower bound, and unpriced providers are named, never a silent dash.
dashboard.state.month={providers:[
  {name:"Claude",totals:{costPartial:false},models:[],series:[{date:"2026-10-05",tokens:1e6,apiEquivalentCost:68}]},
  {name:"Codex",totals:{costPartial:true,unpricedModels:["gpt-6.1-terra"]},models:[],series:[{date:"2026-10-05",tokens:5e5,apiEquivalentCost:null}]}
]};
dashboard.state.monthError=false;
values.delete("branchglancePlanPrice.Claude");
let planCells=dashboard.planStat();
assert.match(planCells,/<button type="button" class="dash-plan-set" data-dashboard-action="set-plan" data-dashboard-plan-provider="Claude" aria-label="Set Claude monthly plan price">Set<\/button>/,"an unset plan price asks for a price instead of assuming $20");
assert.doesNotMatch(planCells,/×/,"no multiple is computed without a plan price");
// Removed: the plan cell/note-cell pair markup no longer exists; planStat is one button or one span.
assert.match(dashboard.settingsHTML(),/placeholder="Price"/,"an unset price is named in the field");assert.match(dashboard.settingsHTML(),/id="dash-plan-price"[^>]*value=""/,"the unset plan input is empty");
values.set("branchglancePlanPrice.Claude","20");
planCells=dashboard.planStat();
assert.match(planCells,/>3\.4×</,"a stored $20 plan price gives the 3.4× multiple");
assert.doesNotMatch(planCells,/≥|some unpriced/,"fully priced provider has no lower-bound marker");
// Removed: cell/note-cell pair count (see above).
// Removed: planStat leaves a provider with no priced cost out entirely; the old "Unpriced" cell no longer exists. Flagged to lead as ambiguous.
dashboard.state.month.providers[0].totals.unpricedModels=["claude-haiku-5-5"];
planCells=dashboard.planStat();
assert.match(planCells,/≥3\.4×/,"unpriced models make the multiple a lower bound");
assert.match(planCells,/some usage has no exact price/);
dashboard.state.month.providers[0].totals.unpricedModels=[];
values.set("branchglancePlanPrice.Claude","40");
assert.match(dashboard.planStat(),/>1\.7×</,"the editable plan price is used");
dashboard.setPlanPrice("Claude","0");
assert.match(dashboard.state.planError,/at least USD 0\.01/,"a price below the HTML minimum is refused");
assert.equal(values.get("branchglancePlanPrice.Claude"),"40","the stored price is kept when the input is refused");
dashboard.setPlanPrice("Claude","abc");
assert.match(dashboard.state.planError,/at least USD 0\.01/,"a non-number is refused");
dashboard.setPlanPrice("Claude",{value:"",validity:{badInput:true}});
assert.equal(values.get("branchglancePlanPrice.Claude"),"40","an invalid numeric edit cannot clear the saved price");
assert.match(dashboard.state.planError,/valid Claude price/);
dashboard.setPlanPrice("Claude","");
assert.equal(values.has("branchglancePlanPrice.Claude"),false,"an empty input clears the stored price");
assert.equal(dashboard.state.planError,"","clearing clears the plan-price error");
assert.match(dashboard.planStat(),/<button type="button" class="dash-plan-set" data-dashboard-action="set-plan" data-dashboard-plan-provider="Claude" aria-label="Set Claude monthly plan price">Set<\/button>/,"a cleared price returns to Set");
values.set("branchglancePlanPrice.Claude","20");
assert.match(dashboard.planStat(),/>3\.4×</,"set 20 gives the multiple again");
dashboard.setPlanPrice("Claude","");
assert.match(dashboard.planStat(),/<button type="button" class="dash-plan-set" data-dashboard-action="set-plan" data-dashboard-plan-provider="Claude" aria-label="Set Claude monthly plan price">Set<\/button>/,"set 20, then clear, expects Set");
dashboard.state.monthError=true;
assert.equal(dashboard.planStat(),null,"a failed rolling-30-day load shows no plan value, rather than an old one");
dashboard.state.monthError=false;
// (6) No Lines/Stacked switch and no chart-style state. One provider draws one bar per day; two providers stack into one bar per provider per day.
values.delete("branchglanceChartStyle");
let styled=dashboard.insightsHTML();
assert.doesNotMatch(styled,/data-dashboard-chart-style|dash-chart-style|is-lines|dash-marker|area-fill/,"the chart-style switch and its markup are gone");
assert.match(styled,/class="dash-chart"/,"the single-provider chart remains rendered");
assert.equal((styled.match(/<rect class="dash-bar claude"/g)||[]).length,30,"one Claude bar per day");
const soloProvider=dashboard.state.insights.providers[0];
dashboard.state.insights=payload([soloProvider,{...soloProvider,name:"Codex"}]);
styled=dashboard.insightsHTML();
assert.equal((styled.match(/<rect class="dash-bar claude"/g)||[]).length,30,"two providers: one Claude bar per day");
assert.equal((styled.match(/<rect class="dash-bar codex"/g)||[]).length,30,"two providers: one Codex bar per day");
assert.doesNotMatch(styled,/data-dashboard-chart-style|is-lines/);
dashboard.state.insights=payload([soloProvider]);

// (7) Review round: bars that follow the metric.
styled=dashboard.insightsHTML();
assert.match(styled,/<span class="dash-slice-bar" aria-hidden="true"><i style="width:100\.0%;background:#/,"the largest row fills its bar; others follow a linear scale");
styled=dashboard.insightsHTML();

// (8) Bars scale linearly: half the largest row's tokens draws half the width.
dashboard.state.insights=payload([{name:"Claude",totals:{tokens:3e8,apiEquivalentCost:null,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},previous:null,series:series(3e8),models:[{name:"claude-opus-5.5",tokens:2e8,apiEquivalentCost:null},{name:"claude-haiku-5.5",tokens:1e8,apiEquivalentCost:null}],limitPeaks:{fiveHour:null,weekly:null}}]);
dashboard.state.metric="tokens";
assert.match(dashboard.insightsHTML(),/<span class="dash-slice-bar" aria-hidden="true"><i style="width:50\.0%;background:#/,"bars are linear: half the largest row is half the width");

// (9) Round 3: quota follows the provider chips and shows the weekly column; stamped hours follow the clock; work figures; partial pricing; one point in the tab order.
const provider=(name,extra={})=>({name,totals:{tokens:1e6,apiEquivalentCost:10,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},previous:null,series:series(1e6),models:[],limitPeaks:{fiveHour:null,weekly:null},...extra});
dashboard.state.range="30d";dashboard.state.metric="tokens";dashboard.state.resultValue=null;
dashboard.state.insights={range:"30d",providers:[provider("Claude",{totals:{tokens:35e6,apiEquivalentCost:null,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},series:Array.from({length:30},(_,index)=>({date:dateOffset(29-index),tokens:36e6,apiEquivalentCost:null}))})]};
const tickScale=dashboard.insightsHTML();
assert.match(tickScale,/class="dash-axis-value"[^>]*>40M<\/span>/,"O403 axis ticks trim compact-format padding zeroes");
assert.match(tickScale,/class="dash-axis-value"[^>]*>20M<\/span>/,"O403 midpoint tick stays compact without padding zeroes");
assert.match(tickScale,/class="dash-hero-number">35\.0<span class="dash-hero-mag">M<\/span>/,"O403 leaves three-significant-digit values unchanged outside the axis");
assert.doesNotMatch(tickScale,/dash-axis-value[^>]*>40\.0M|dash-axis-value[^>]*>20\.0M/);

// Cost axis ticks always carry currency and retain cents below $100.
const costAxis=value=>{
  const dates=Array.from({length:30},(_,index)=>dateOffset(29-index));
  dashboard.state.range="30d";dashboard.state.metric="cost";
  dashboard.state.insights=payload([{name:"Codex",totals:{tokens:1e6,apiEquivalentCost:value*30,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null},previous:null,series:dates.map(date=>({date,tokens:0,apiEquivalentCost:value})),models:[],limitPeaks:{fiveHour:null,weekly:null}}]);
  return dashboard.insightsHTML().match(/class="dash-axis-value"[^>]*>([^<]+)<\/span>/g).map(tick=>tick.match(/>([^<]+)<\/span>/)[1]);
};
assert.deepEqual(costAxis(.5),["$0.50","$0.25","$0"],"a sub-dollar cost axis uses cents consistently");
assert.deepEqual(costAxis(10),["$10","$5","$0"],"a whole-dollar cost axis between $1 and $100 uses whole dollars consistently");
assert.deepEqual(costAxis(120),["$120","$60","$0"],"a whole-dollar cost axis at or above $100 stays in whole dollars");
assert.deepEqual(costAxis(13),["$15.00","$7.50","$0"],"a cost axis with a fractional tick shows cents on every nonzero tick");

// Legend headers, provider cells and inline grid tracks come from one column set across all content states.
// The legend table is gone: provider switches (and the share bar, with two or more shown providers) replace it.
function assertProviderSwitches(html,expectedRows,label){
  assert.equal((html.match(/<button type="button" class="dash-provider /g)||[]).length,expectedRows,`${label}: provider switch count`);
  assert.match(html,/<div class="dash-split" aria-hidden="true">/,`${label}: share bar shows with two providers`);
}
const legendProviders=[provider("Claude"),provider("Codex")],legendMonth={providers:[
  {name:"Claude",series:[{tokens:1e6,apiEquivalentCost:10}]},
  {name:"Codex",series:[{tokens:1e6,apiEquivalentCost:10}]}
]};
dashboard.state.range="30d";dashboard.state.resultValue=null;dashboard.state.month=legendMonth;dashboard.state.monthError=false;
for(const layoutSize of ["default","compact"]){
  for(const range of ["24h","7d","30d"]){
    dashboard.state.range=range;
    for(const metric of ["tokens","cost"]){
      dashboard.state.metric=metric;
      for(const hasPlanPrice of [false,true]){
        for(const name of ["Claude","Codex"])values[hasPlanPrice?"set":"delete"](`branchglancePlanPrice.${name}`,"20");
        dashboard.state.insights=payload(legendProviders);
        const legendHTML=dashboard.insightsHTML();
        assertProviderSwitches(legendHTML,2,`${layoutSize} ${range} ${metric} ${hasPlanPrice?"priced":"unpriced plan"}`);
        // Removed: per-provider plan cell in the legend table; the plan stat is checked in the plan section above.

        dashboard.toggleProvider("Codex");
        assert.doesNotMatch(dashboard.insightsHTML(),/class="dash-split"/,`${layoutSize} ${range} ${metric}: one visible provider has no share bar`);
        dashboard.toggleProvider("Codex");
        dashboard.toggleProvider("Claude");
        assert.doesNotMatch(dashboard.insightsHTML(),/class="dash-split"/,`${layoutSize} ${range} ${metric}: the other visible provider has no share bar`);
        dashboard.toggleProvider("Claude");
      }
    }
    dashboard.state.metric="cost";
    dashboard.state.insights=payload([legendProviders[0],provider("Codex",{totals:{tokens:1e6,apiEquivalentCost:null,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null}})]);
    assertProviderSwitches(dashboard.insightsHTML(),2,`${layoutSize} ${range} Cost with one unpriced provider`);
  }
}
values.delete("branchglancePlanPrice.Claude");values.delete("branchglancePlanPrice.Codex");
dashboard.state.month=null;dashboard.state.range="30d";dashboard.state.metric="tokens";

// Compact token precision is shared by the hero, summary, chart tooltip and model table.
dashboard.state.range="30d";dashboard.state.metric="tokens";
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:3.89e9,apiEquivalentCost:10,sessions:571e6,subagentsActive:0,activeHours:1.1e9,cacheHitRate:null},series:[{date:today.toISOString().slice(0,10),tokens:6.95e6,apiEquivalentCost:null}],models:[{name:"claude-opus-5.5",tokens:1.1e9,apiEquivalentCost:1}]})]);
const precisionHTML=dashboard.insightsHTML();
assert.match(precisionHTML,/>3\.89<span class="dash-hero-mag">B<\/span>/,"hero uses three significant digits");
assert.match(precisionHTML,/<dd>571M<\/dd>/,"summary numbers use three significant digits");
assert.match(precisionHTML,/6\.95M/,"chart tooltip uses the same three-digit format as its series");
assert.match(precisionHTML,/>1\.10B</,"model table retains trailing zeroes at three significant digits");
dashboard.state.insights=payload([provider("Claude"),provider("Codex")]);
assert.doesNotMatch(dashboard.insightsHTML(),/Quota used|data-quota|dash-quota|tokenTrackerQuotaNow|Peak in this range|dash-peaks-table/,"no quota block, peak table or quota classes in Insights");

// Stamped hours (24h) follow the clock preference: the chart note and the point tooltip read the peak hour in the chosen clock.
const hourlyRows=[{date:"2026-11-13T23:00:00",tokens:5e5,apiEquivalentCost:null},{date:"2026-11-14T22:00:00",tokens:5e5,apiEquivalentCost:null}];
dashboard.state.insights={range:"24h",generatedAt:today.toISOString(),providers:[provider("Claude",{series:hourlyRows})]};
dashboard.state.range="24h";dashboard.state.metric="tokens";
values.set("branchglanceClockFormat","12");
let hourly=dashboard.insightsHTML();
assert.match(hourly,/dash-chart-note">[^<]*most at 11 PM<\/span>/,"12-hour stamps read 11 PM with no minutes");
assert.match(hourly,/&quot;date&quot;:&quot;Fri, 11 PM&quot;/,"12-hour tooltip stamps read 11 PM");
values.set("branchglanceClockFormat","24");
hourly=dashboard.insightsHTML();
assert.match(hourly,/dash-chart-note">[^<]*most at 23:00<\/span>/,"24-hour stamps read 23:00");
values.set("branchglanceClockFormat","12");

// Work figures: the kind rings carry exact kind totals; the matrix table's number formats, title and sr-only texts, folded-column labels and cost-cell lower-bound formats no longer exist (removed, see report).
dashboard.state.range="30d";dashboard.state.metric="tokens";
dashboard.state.ledger={rows:[{provider:"Claude",modelId:"claude-opus-5.5",displayName:"Opus 5.5",kind:"build",totalTokens:2e6,knownCostUsd:null,costComplete:false,unpricedTokens:2e6},{provider:"Claude",modelId:"claude-opus-5.5",displayName:"Opus 5.5",kind:"review",totalTokens:8e5,knownCostUsd:null,costComplete:false,unpricedTokens:8e5}],coverage:{},service:{}};
dashboard.state.ledgerRange="30d";
const workKinds=dashboard.kindSlices(dashboard.workData());
assert.equal(workKinds.find(k=>k.name==="Build").tokens,2e6,"a kind keeps its exact token total");
assert.equal(workKinds.find(k=>k.name==="Review").tokens,8e5,"a second kind keeps its exact token total");
dashboard.state.ledger=null;dashboard.state.ledgerRange=null;
dashboard.state.metric="tokens";

// Partial pricing: the unit line names an excluded provider and partial models; partial model amounts carry a ≥ prefix.
dashboard.state.metric="cost";
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:10,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null,costPartial:true,unpricedModels:["claude-haiku-5-5"]},models:[{name:"claude-opus-5.5",tokens:8e5,apiEquivalentCost:9,unpriced:true},{name:"claude-haiku-5.5",tokens:2e5,apiEquivalentCost:null}]}),provider("Codex",{totals:{tokens:1e6,apiEquivalentCost:null,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null}})]);
const partialHTML=dashboard.insightsHTML();
assert.match(partialHTML,/estimated, excl\. Codex, partly unpriced/,"the single-line unit note names the excluded provider and partially priced models");
assert.match(partialHTML,/At least <\/span>\$9\.00/,"a partially priced model row shows a compact lower-bound amount");
assert.match(partialHTML,/<span title="Some usage has no exact price, so the real figure can be higher">/,"the partial row title explains the lower bound");
assert.doesNotMatch(partialHTML,/title="\$[\d.]+ per 1M tokens"|<span class="sr-only">\$[\d.]+ per 1M tokens/,"partial pricing does not show an unqualified per-token rate");
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:10,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null,costPartial:true,unpricedModels:["claude-haiku-5-5"]}})]);
assert.match(dashboard.insightsHTML(),/<span class="dash-hero-unit">estimated, partly unpriced<\/span>/,"partial models alone keep the same meaning in a shorter note");
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:10,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null,costPartial:true},models:[{name:"gemini-3.6-flash",tokens:1e6,apiEquivalentCost:10,unpriced:false,lowerBound:true}]})]);
const lowerHTML=dashboard.insightsHTML();
assert.match(lowerHTML,/dash-hero-unit">estimated, lower bound<\/span>/,"a base-rate-only model is a lower bound, not unpriced");
assert.match(lowerHTML,/At least <\/span>\$10\.00/,"a base-rate-only model row shows a lower-bound amount");
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:1001.54,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null,costPartial:true},models:[{name:"claude-opus-5.5",tokens:1e6,apiEquivalentCost:1001.54,unpriced:true}]})]);
const largePartialHeadline=dashboard.insightsHTML();
assert.match(largePartialHeadline,/dash-hero-number">\$1,002<\/strong><span class="dash-hero-unit">estimated/,"a four digit estimated headline drops cents to keep the qualification clear");
assert.doesNotMatch(largePartialHeadline,/dash-hero-number">\$1,001\.54/);
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:999.54,sessions:1,subagentsActive:0,activeHours:1,cacheHitRate:null,costPartial:true},models:[{name:"claude-opus-5.5",tokens:1e6,apiEquivalentCost:999.54,unpriced:true}]})]);
assert.match(dashboard.insightsHTML(),/dash-hero-number">\$999\.54<\/strong>/,"headline cents remain below $1,000");
dashboard.state.metric="tokens";

// Chart: exactly one point sits in the tab order (the roving tabindex).
dashboard.state.insights=payload([provider("Claude")]);
assert.equal((dashboard.insightsHTML().match(/class="dash-point" tabindex="0"/g)||[]).length,1,"exactly one chart point is in the tab order");
values.delete("branchglanceHiddenProviders");

console.log("Insights polish contracts passed");

// (10) Round 4: work figures round on whole increments; a partly priced Other row says at least; a zero range keeps the two-column grid with one line on the left; first load mounts the skeleton.
dashboard.state.insights=payload([provider("Claude")]);dashboard.state.range="30d";dashboard.state.metric="tokens";

dashboard.state.ledger={rows:[{provider:"Claude",modelId:"claude-opus-5.5",displayName:"Opus 5.5",kind:"build",totalTokens:5350000,knownCostUsd:null,costComplete:false,unpricedTokens:5350000}]};
dashboard.state.ledgerRange="30d";dashboard.state.range="30d";
assert.equal(dashboard.kindSlices(dashboard.workData())[0].tokens,5350000,"the kind total is exact; the 5.35M figure format left the matrix table");
dashboard.state.ledger=null;

const manyModels=[1,2,3,4,5,6].map(i=>({name:`claude-zeta-${i}`,tokens:(10-i)*1e5,apiEquivalentCost:2}));
manyModels.push({name:"claude-zeta-7",tokens:3e4,apiEquivalentCost:1},{name:"claude-zeta-8",tokens:1e4,apiEquivalentCost:null});
dashboard.state.insights=payload([provider("Claude",{models:manyModels})]);dashboard.state.metric="tokens";
const otherRow=dashboard.insightsHTML();
assert.match(otherRow,/data-name="3 more"/,"the three folded model rows sum into one row");
// Removed: Other's data-tip-html tooltip and its tabindex (the ring list replaced the model rows).
// Removed: Other tooltip row count (data-tip-html no longer exists).
assert.match(otherRow,/At least <\/span>\$3\.00/,"an Other row with an unpriced constituent shows a compact lower bound");
assert.match(otherRow,/<span title="Some usage has no exact price, so the real figure can be higher">/,"the lower bound says why");

dashboard.state.insights={range:"7d",generatedAt:today.toISOString(),providers:[{name:"Claude",totals:{tokens:0,apiEquivalentCost:0,sessions:0,subagentsActive:0,activeHours:0,cacheHitRate:null},previous:null,series:series(0),models:[],limitPeaks:{fiveHour:null,weekly:null}}]};
dashboard.state.range="7d";dashboard.state.metric="tokens";
const zeroRange=dashboard.insightsHTML();
assert.match(zeroRange,/<p class="dash-chart-empty">|No usage /,"zero state: the one line names the empty range");
assert.doesNotMatch(zeroRange,/dash-side|dash-quota/,"zero state: no quota column");
assert.doesNotMatch(zeroRange,/class="dash-chart"/,"zero state: no chart");
assert.match(zeroRange,/class="dash-status-line[^"]*is-freshness[^"]*" role="status">Updated/,"C-604 the zero state keeps its Updated stamp");

dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:10,sessions:0,subagentsActive:0,activeHours:0,cacheHitRate:0}})]);
dashboard.state.range="30d";dashboard.state.metric="tokens";
const zeroStats=dashboard.insightsHTML();
assert.match(zeroStats,/<dt>sessions<\/dt><dd>0<\/dd>/,"reported zero sessions render as zero with positive token usage");
assert.match(zeroStats,/<dt>from cache<\/dt><dd>0%<\/dd>/,"reported zero cache rate renders as 0%");
assert.match(zeroStats,/<dt>active<\/dt><dd>0h<\/dd>/,"reported zero hours render as 0h");
dashboard.state.insights=payload([provider("Claude",{totals:{tokens:1e6,apiEquivalentCost:10,sessions:null,subagentsActive:1,activeHours:1,cacheHitRate:null}})]);
const missingStats=dashboard.insightsHTML();
assert.doesNotMatch(missingStats,/<dt>sessions<\/dt>/,"a null stat is left out beside a reported stat");

dashboard.state.insights=null;dashboard.state.loading=true;dashboard.state.metric="tokens";
const loading=dashboard.insightsHTML();
assert.equal((loading.match(/<dd><\/dd>/g)||[]).length,5,"first load reserves five summary slots");
assert.match(loading,/dash-hero-loading[\s\S]*dash-skel-summary[\s\S]*dash-skel-chart/,"first load reserves hero, summary and graph slots in order");
assert.doesNotMatch(loading,/dash-skel-period|dash-skel-quota/,"the skeleton reserves no quota or period slot");
// Removed: the loading outline has no hero label; the status line reads Loading usage.
dashboard.state.loading=false;

// (11) Round 5: the failure notice sits on the hero eyebrow row, out of the lower flow; the skeleton carries the final eyebrow; Activity moves left for four or fewer models; empty work cells read an em dash; a zero total takes the compact height.
dashboard.state.loading=false;dashboard.state.loadError=true;dashboard.state.insightsUnavailable=false;
dashboard.state.insights={range:"7d",generatedAt:today.toISOString(),providers:[provider("Claude")]};dashboard.state.range="7d";dashboard.state.metric="tokens";
const failed=dashboard.insightsHTML();
assert.match(failed,/<div class="dash-hero-line">(?:(?!<\/section>)[\s\S])*class="dash-notice" role="status"/,"the failure notice sits on the hero line");
assert.doesNotMatch(failed,/<p class="dash-status-line[^"]*" role="status">[^<]*Update failed/,"the failure notice is out of the lower flow");
const failureTime=today.toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit",hour12:true}).replace(/\u202f/g," ");
assert.ok(failed.includes(`title="Update failed. Data from ${failureTime}. Use Refresh to retry."`),"the notice title contains the full sentence");
assert.match(failed,new RegExp(`<span class="sr-only">\\. data from ${failureTime}\\. Use Refresh to retry\\.<\\/span>`),"screen-reader text includes the data time and retry hint");
assert.ok(failed.includes(`<span class="dash-fail-time" aria-hidden="true">, data from ${failureTime}</span>`),"the visible notice names the exact time its data is from");
assert.ok(failed.includes(`<span class="sr-only">. data from ${failureTime}. Use Refresh to retry.</span>`),"screen readers hear where the displayed data is from");
dashboard.state.loadError=false;
dashboard.state.insights={range:"7d",generatedAt:new Date(Date.now()-61000).toISOString(),providers:[provider("Claude")]};dashboard.state.range="7d";dashboard.state.metric="tokens";
const freshness=dashboard.insightsHTML();
assert.match(freshness,/<p class="dash-status-line is-freshness" role="status">Updated 1m ago<\/p>/,"freshness is rendered on its own reserved line below the chart");
assert.ok(freshness.indexOf("dash-views")<freshness.indexOf("dash-status-line is-freshness"),"freshness follows the complete chart section in document flow");

dashboard.state.insights=null;dashboard.state.loading=true;dashboard.state.range="7d";dashboard.state.metric="tokens";
const skeleton=dashboard.insightsHTML();
// Removed: the skeleton has no eyebrow (eyebrow row removed from the hero).
assert.match(skeleton,/<p class="dash-status-line dash-loading-status" role="status">Loading usage…<\/p>/,"the loading text is visible");
dashboard.state.metric="cost";
// Removed: cost skeleton eyebrow (eyebrow removed).
dashboard.state.metric="tokens";dashboard.state.loading=false;

dashboard.state.insights=payload([provider("Claude",{models:[1,2,3].map(i=>({name:`claude-act-${i}`,tokens:i*1e5,apiEquivalentCost:1}))})]);
dashboard.state.range="30d";dashboard.state.metric="tokens";
assert.match(dashboard.insightsHTML(),/<dl class="dash-summary">/,"four or fewer models: activity uses the full-width strip");
dashboard.state.insights=payload([provider("Claude",{models:[1,2,3,4,5].map(i=>({name:`claude-many-${i}`,tokens:i*1e5,apiEquivalentCost:1}))})]);
assert.match(dashboard.insightsHTML(),/<dl class="dash-summary">/,"more than four models: activity uses the full-width strip");assert.doesNotMatch(dashboard.insightsHTML(),/dash-activity/,"no Activity block");

dashboard.state.ledger={rows:[{provider:"Claude",modelId:"claude-opus-5.5",displayName:"Opus 5.5",kind:"build",totalTokens:2e6,knownCostUsd:null,costComplete:false,unpricedTokens:2e6},{provider:"Claude",modelId:"claude-sonnet-5.5",displayName:"Sonnet 5.5",kind:"review",totalTokens:1e6,knownCostUsd:null,costComplete:false,unpricedTokens:1e6}]};
dashboard.state.ledgerRange="30d";dashboard.state.range="30d";dashboard.state.metric="tokens";
// Removed (matrix table / legend markup): empty work cell with an em dash (matrix table).
dashboard.state.ledger=null;

dashboard.state.insights={range:"7d",generatedAt:today.toISOString(),providers:[{name:"Claude",totals:{tokens:0,apiEquivalentCost:0,sessions:0,subagentsActive:0,activeHours:0,cacheHitRate:null},previous:null,series:series(0),models:[],limitPeaks:{fiveHour:null,weekly:null}}]};
dashboard.state.range="7d";dashboard.state.tab="insights";dashboard.state.metric="tokens";
assert.equal(dashboard.compactPanel(),true,"a zero total takes the compact window height");
assert.match(dashboard.insightsHTML(),/<section class="dash-hero is-zero-hero">/,"the zero hero puts its chips on the figure row");

// (12) Round 5 C9: the By work cost grid marks unpriced cells with a faint dot labelled Unpriced, explains it once under the grid, and writes whole dollars from $10 up.
dashboard.state.ledger={rows:[{provider:"Claude",modelId:"claude-opus-5.5",displayName:"Opus 5.5",kind:"build",totalTokens:1e6,knownCostUsd:14.2,costComplete:true,unpricedTokens:0},{provider:"Claude",modelId:"claude-sonnet-5.5",displayName:"Sonnet 5.5",kind:"review",totalTokens:5e5,knownCostUsd:null,costComplete:false,unpricedTokens:5e5}]};
dashboard.state.ledgerRange="30d";dashboard.state.range="30d";dashboard.state.metric="cost";
// Removed (matrix table / legend markup): unpriced cost cell dot and grid legend (matrix table).
dashboard.state.ledger=null;
