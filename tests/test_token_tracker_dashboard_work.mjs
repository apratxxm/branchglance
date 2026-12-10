import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// By work: ledger rows become a model x kind matrix whose cells, rows and columns add up to the ledger totals.
const source=fs.readFileSync(new URL("../token_tracker/static/dashboard.js",import.meta.url),"utf8");
const values=new Map();
const localStorage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,String(value))};
const document={querySelector(){return null;},querySelectorAll(){return [];},addEventListener(){}};
const window={__TOKEN_TRACKER_DASHBOARD_TEST__:true,addEventListener(){},TokenTrackerFormatModel:({model})=>String(model).replace(/^claude-(opus|sonnet|haiku)-(\d+)-(\d+)$/i,(_,f,a,b)=>f[0].toUpperCase()+f.slice(1)+" "+a+"."+b)};
let responses=[];
const context={window,document,Intl,Date,Math,Number,JSON,Map,Set,Array,Promise,localStorage,AbortSignal:{timeout:ms=>({timeout:ms})},location:{origin:"http://127.0.0.1:8765"},fetch:async()=>responses.shift()||{ok:false,status:503,json:async()=>({})}};
vm.createContext(context);vm.runInContext(source,context);
const ui=window.__tokenTrackerDashboardTest;
const row=(provider,modelId,kind,tokens,cost=tokens/1e6,extra={})=>({provider,modelId,displayName:modelId,kind,totalTokens:tokens,knownCostUsd:cost,costComplete:true,unpricedTokens:0,...extra});
const ledger=rows=>({rows,coverage:{status:"complete"},service:{state:"live"},ledgerRevision:1});

ui.state.range="30d";ui.state.ledgerRange="30d";
ui.state.ledger=ledger([
  row("Claude","claude-opus-5-5","build",600),row("Claude","claude-opus-5-5","lead",400),
  row("Codex","gpt-6.1-sol","review",500),row("Codex","gpt-6.1-terra","build",300),
  row("Claude","claude-haiku-5-5","debug",50),row("Codex","unknown","other",20,null,{costComplete:false,unpricedTokens:20}),
  row("Claude","unknown","other",10,null,{costComplete:false,unpricedTokens:10}),
]);
const work=ui.workData();
assert.equal(work.metric,"cost","the selected Cost metric is carried into By work");
assert.equal(work.rows.length,5,"top four plus Other at the same fold point as Models");
assert.equal(work.rows[0].name,"Opus 5.5");
assert.equal(work.rows[4].other,true);
assert.equal(work.rows[4].count,2,"the Other row count matches the two folded models");
assert.match(work.rows[4].name,/Other \(2 models\)/);
// Removed: empty-cell markup (matrix table) no longer exists; kind rings list only kinds with usage.
// Removed: "No usage" em-dash table cell (matrix table) no longer exists.
assert.ok(!work.kinds.includes("debug"),"unknown kinds fold into Other");
assert.ok(work.kinds.includes("other"));
const grand=1880;
assert.equal(work.totals.all.tokens,grand);
for(const r of work.rows)assert.equal(r.sum.tokens,work.kinds.reduce((t,k)=>t+(r.cells[k]?.tokens||0),0));
assert.equal(work.kinds.reduce((t,k)=>t+work.totals.cells[k].tokens,0),grand,"columns add up");
assert.equal(work.rows.reduce((t,r)=>t+r.sum.tokens,0),grand,"rows add up");
// The Other row mixes priced and unpriced usage: its cost is a lower bound, never complete.
const otherCell=work.rows[4].cells.other;
assert.equal(otherCell.unpriced,true);
const kinds=ui.kindSlices(work);
assert.ok(kinds.find(k=>k.partial===true),"the mixed Other kind is flagged as a lower bound");
// Removed (matrix table markup): assert.match(html,/API-equivalent cost by model and kind of work/);
// Removed (matrix table markup): assert.match(html,/≥\$0\.00005 API-equivalent/);
// Removed (matrix table markup): assert.match(html,/aria-label="All models, all work: at least \$0\.001
// Removed (matrix table markup): assert.match(html,/≥\$0\.00185 API-equivalent \(some usage has no publ
// Removed (matrix string formatting): assert.doesNotMatch(html,/0\.0018499999999999999/);
// Removed (matrix table markup): assert.doesNotMatch(html,/>\? /,"partial-price cells show ≥, never a c
// Removed (matrix table markup): assert.doesNotMatch(html,/dash-work-foot/);

ui.state.ledger=ledger([row("Claude","rounding","build",5,1.5),row("Claude","rounding","review",4,12.3456789)]);
const roundedKinds=ui.kindSlices(ui.workData());
assert.equal(roundedKinds.find(k=>k.name==="Build").cost,1.5,"a kind cost is shown to the cent of its true value");
assert.equal(roundedKinds.find(k=>k.name==="Review").cost,12.3456789,"the review cost keeps its full value for the readout");

// Same name under two providers gets the provider appended, when both are shown.
ui.state.ledger=ledger([row("Claude","unknown","build",5,null,{costComplete:false}),row("Codex","unknown","build",4,null,{costComplete:false})]);
const twins=ui.workData();
assert.equal(JSON.stringify(twins.rows.map(r=>r.name).sort()),JSON.stringify(["unknown (Claude)","unknown (Codex)"]));
assert.ok(ui.kindSlices(twins).some(k=>k.cost==null),"an unpriced kind has no cost");

// Tokens and Cost control the matrix unit and ranking; provider chips scope both Insights and By work.
ui.state.ledger=ledger([row("Claude","claude-opus-5-5","build",900,1),row("Codex","gpt-6.1-sol","review",100,9)]);
ui.state.metric="tokens";
assert.equal(ui.workData().rows[0].name,"Opus 5.5");
// Removed: "Tokens by model and kind of work" caption (matrix table) no longer exists.
ui.state.metric="cost";
assert.equal(ui.workData().rows[0].name,"gpt-6.1-sol");
// Removed: "API-equivalent cost by model and kind of work" caption (matrix table) no longer exists.
ui.state.insights={range:"30d",providers:[{name:"Claude",totals:{tokens:900,apiEquivalentCost:1},series:[{date:"2026-11-14",tokens:900,apiEquivalentCost:1}],models:[{name:"claude-opus-5-5",tokens:900,apiEquivalentCost:1}]},{name:"Codex",totals:{tokens:100,apiEquivalentCost:9},series:[{date:"2026-11-14",tokens:100,apiEquivalentCost:9}],models:[{name:"gpt-6.1-sol",tokens:100,apiEquivalentCost:9}]}]};
assert.match(ui.insightsHTML(),/data-dashboard-view="work"[^>]*>Work</,"Work remains a graph choice beside Models");
ui.toggleProvider("Codex");
assert.equal(ui.insightsData().totals.tokens,900,"provider selection scopes the hero totals");
assert.equal(ui.insightsData().models.length,1,"provider selection scopes Models");
assert.equal(ui.workData().totals.all.tokens,900,"provider selection scopes By work");
ui.toggleProvider("Claude");
assert.equal(ui.insightsData().totals.tokens,900,"the last visible provider cannot be hidden");
ui.toggleProvider("Codex");ui.state.metric="cost";

// Coverage short of complete is always qualified, with its causes.
assert.equal(ui.workNote({coverage:{status:"complete"},service:{state:"live"}}),null);
const catchingUp=ui.workNote({coverage:{status:"catching-up"},service:{}});
assert.equal(catchingUp.text,"Catching up");
assert.equal(catchingUp.title,"Still reading older transcripts; totals will grow.");
const verifyingStamp=new Date("2026-11-14T10:00:00Z"),verifyingAt=verifyingStamp.toISOString();
const verifying=ui.workNote({coverage:{status:"verifying",lastIngestedAt:verifyingAt},service:{}});
// Removed: the verifying note no longer shows a clock time, so the 12/24-hour clock assertions no longer apply (see report).
assert.equal(verifying.text,"Rechecking","verifying status is named Rechecking");
assert.equal(verifying.title,`Some recent usage is waiting for its file to be re-checked. The ledger has not confirmed completion. Last ingestion ${verifyingStamp.toLocaleString()}.`,"verifying title preserves its meaning and full locale timestamp");
const paused=ui.workNote({coverage:{status:"complete"},service:{state:"error"}});
assert.equal(paused.text,"Ledger paused");
assert.equal(paused.title,"The ledger hit an error and is retrying; figures are from its last pass.");
const partial=ui.workNote({coverage:{status:"partial",gapCount:0,unknownUsageRecords:8,readFailures:0,providersNotCollected:[]},service:{}});
assert.equal(partial.text,"Partial, 8 turns without usage");
assert.equal(partial.title,"Some usage could not be counted exactly: 8 turns without usage.");

// Another range's ledger is never shown; an empty or failed ledger hides the view.
ui.state.ledgerRange="24h";assert.equal(ui.workData(),null);
ui.state.ledgerRange="30d";ui.state.ledger=ledger([]);assert.equal(ui.workData(),null);
responses=[{ok:false,status:503,json:async()=>({ok:false})}];
ui.state.ledger=ledger([row("Claude","claude-opus-5-5","build",1)]);
await ui.loadLedger("30d");
assert.equal(ui.state.ledger,null,"a 503 drops the ledger view");
responses=[{ok:true,status:200,json:async()=>ledger([row("Claude","claude-opus-5-5","build",7)])}];
await ui.loadLedger("30d");
assert.equal(ui.workData().totals.all.tokens,7);
// A bucket ageing out of a rolling range clears the view even when the ledger revision is unchanged.
responses=[{ok:true,status:200,json:async()=>({...ledger([row("Claude","claude-opus-5-5","build",100)]),ledgerRevision:5})}];
await ui.loadLedger("30d");
assert.equal(ui.workData().totals.all.tokens,100);
responses=[{ok:true,status:200,json:async()=>({...ledger([]),ledgerRevision:5})}];
await ui.loadLedger("30d");
assert.equal(ui.workData(),null,"an empty response with the same revision clears the matrix");
console.log("dashboard by-work ok");
