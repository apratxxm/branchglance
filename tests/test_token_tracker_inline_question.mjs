// A Claude question opens inside the list, under the asking agent's row, and pushes the rows below down.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const app=fs.readFileSync(new URL("../token_tracker/static/app.js",import.meta.url),"utf8");
const classes=()=>{const set=new Set();return {set,add:c=>set.add(c),remove:c=>set.delete(c),contains:c=>set.has(c),toggle(c,on){if(on===undefined)on=!set.has(c);on?set.add(c):set.delete(c);return on;}};};
const element=(extra={})=>({isConnected:true,dataset:{},style:{setProperty(k,v){this[k]=v;}},classList:classes(),innerHTML:"",hidden:true,offsetHeight:0,offsetWidth:0,
  addEventListener(){},removeEventListener(){},querySelector(){return null;},querySelectorAll(){return [];},getBoundingClientRect:()=>({left:0,top:0,right:0,bottom:0,width:0,height:0}),focus(){},...extra});

const title=element({getBoundingClientRect:()=>({left:44,top:104,right:200,bottom:120,width:156,height:16})});
const agentRow=element({dataset:{sub:"Claude:ask"},getBoundingClientRect:()=>({left:8,top:100,right:552,bottom:150,width:544,height:50}),querySelector:selector=>selector.includes('.runway-agent-name')?title:null});
const otherRow=element({dataset:{sub:"Codex:worker"},getBoundingClientRect:()=>({left:8,top:150,right:552,bottom:200,width:544,height:50})});
const list=element({children:[],querySelectorAll:selector=>selector==='.ag.runway-agent[data-sub]'?[otherRow,agentRow]:[]});
const layout=element({scrollTop:0,getBoundingClientRect:()=>({left:0,top:40,right:560,bottom:380,width:560,height:340})});
const popListeners={};
const pop=element({offsetHeight:64,offsetWidth:520,addEventListener(type,fn){popListeners[type]=fn;},removeEventListener(type,fn){if(popListeners[type]===fn)delete popListeners[type];},getBoundingClientRect(){const top=parseFloat(this.style.top)||0;return {left:0,top,bottom:top+64,right:0,width:0,height:64};}});
const nodes={"#popover":pop,"#chat-list":list,".layout":layout};
const body={classList:classes()};
const context={window:{__TOKEN_TRACKER_TEST__:true,__TOKEN_TRACKER_RUNWAY__:true,__TOKEN_TRACKER_REFINED__:true,__TOKEN_TRACKER_COMPACT__:true,innerWidth:560,innerHeight:420,addEventListener(){},removeEventListener(){}},
  document:{querySelector:selector=>nodes[selector]||null,querySelectorAll:()=>[],documentElement:{style:{setProperty(){},removeProperty(){}}},body,hidden:false,activeElement:null,addEventListener(){}},
  localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({ok:true,json:async()=>({})}),Intl,Date,Math,Number,JSON,AbortController,AbortSignal,setTimeout:()=>0,clearTimeout(){},setInterval:()=>0};
vm.createContext(context);vm.runInContext(app,context);
const T=context.window.__tokenTrackerTest;

// Opened from a parent's yellow title, the panel still sits under the asking agent's own row.
const parentTitle=element({dataset:{action:"runway-question",key:"Claude:ask"},getBoundingClientRect:()=>({left:44,top:44,right:200,bottom:60,width:156,height:16})});
T.openPopover('<div class="runway-question-panel">Which session expiry should I use?</div>',parentTitle);
assert.equal(pop.hidden,false);
assert.ok(pop.classList.contains("inline-question"),"a question opens inline on the desktop widget");
assert.equal(pop.style.top,"150px","the panel starts at the bottom of the asking row");
assert.equal(pop.style.left,"32px","the panel starts just before the row's name, leaving the tree lines to its left visible");
assert.equal(pop.style.width,"518px","the panel runs to the row's right edge, inside the list border");
assert.equal(agentRow.style.paddingBottom,"64px","the rows below move down by the panel's height");
assert.ok(agentRow.classList.contains("has-question"));
assert.equal(otherRow.style.paddingBottom,undefined,"no other row moves");
// A wheel over the panel scrolls the list it sits in, so a long question can still be read.
assert.equal(typeof popListeners.wheel,"function","the inline panel listens for the wheel");
let prevented=0;layout.scrollTop=0;
popListeners.wheel({deltaY:40,deltaMode:0,preventDefault(){prevented++;}});
assert.equal(layout.scrollTop,40,"pixel wheel deltas scroll the list by the same amount");
popListeners.wheel({deltaY:2,deltaMode:1,preventDefault(){prevented++;}});
assert.equal(layout.scrollTop,72,"line wheel deltas scroll by lines");
assert.equal(prevented,2,"the page itself does not also scroll");
layout.scrollTop=0;

// Closing gives the space back and leaves no inline styling on the shared popover.
T.closePopover();
assert.equal(pop.hidden,true);
assert.equal(agentRow.style.paddingBottom,"","closing removes the space under the row");
assert.ok(!agentRow.classList.contains("has-question"));
assert.ok(!pop.classList.contains("inline-question"));
assert.equal(pop.style.width,"");
assert.equal(popListeners.wheel,undefined,"closing stops forwarding the wheel");

// A question whose row is gone falls back to the floating card instead of an empty gap.
const ghost=element({dataset:{action:"runway-question",key:"Claude:gone"},getBoundingClientRect:()=>({left:44,top:44,right:200,bottom:60,width:156,height:16})});
T.openPopover('<div class="runway-question-panel">?</div>',ghost);
assert.equal(pop.style.top,"66px","without its row the panel floats under the clicked control");
assert.ok(!pop.classList.contains("inline-question"),"a floating fallback keeps the card styling");
assert.equal(agentRow.style.paddingBottom,"");
T.closePopover();

const keep=list.querySelectorAll;

// Compact widget: a parent row sticks to the top while its chat scrolls.
const stuckChat=element({getBoundingClientRect:()=>({left:8,top:-20,right:552,bottom:300,width:544,height:320})});
const stuckRoot=element({getBoundingClientRect:()=>({left:8,top:40,right:552,bottom:90,width:544,height:50}),closest:selector=>selector==='.chat'?stuckChat:null});
stuckChat.querySelector=selector=>selector==='.row'?stuckRoot:null;
const tucked=element({dataset:{sub:"Claude:tucked"},getBoundingClientRect:()=>({left:8,top:70,right:552,bottom:120,width:544,height:50}),closest:selector=>selector==='.chat'?stuckChat:null});
list.querySelectorAll=selector=>selector==='.ag.runway-agent[data-sub]'?[tucked]:[];
T.openPopover('<div class="runway-question-panel">?</div>',element({dataset:{action:"runway-question",key:"Claude:tucked"}}));
assert.equal(pop.style.top,"120px");
assert.equal(pop.style.clipPath,"","a subagent's panel below its stuck parent is not cut");
T.closePopover();
const hidden=element({dataset:{sub:"Claude:under"},getBoundingClientRect:()=>({left:8,top:30,right:552,bottom:80,width:544,height:50}),closest:selector=>selector==='.chat'?stuckChat:null});
list.querySelectorAll=selector=>selector==='.ag.runway-agent[data-sub]'?[hidden]:[];
T.openPopover('<div class="runway-question-panel">?</div>',element({dataset:{action:"runway-question",key:"Claude:under"}}));
assert.equal(pop.style.clipPath,"inset(10px 0 0px 0)","a subagent's panel is cut where its stuck parent row ends");
T.closePopover();
const rootChat=element({getBoundingClientRect:()=>({left:8,top:0,right:552,bottom:300,width:544,height:300})});
const rootRow=element({getBoundingClientRect:()=>({left:8,top:40,right:552,bottom:90,width:544,height:50}),closest:selector=>selector==='.chat'?rootChat:null});
rootChat.querySelector=selector=>selector==='.row'?rootRow:null;rootChat.classList.add("chat");rootChat.dataset.key="Claude:lead";
list.children=[rootChat];list.querySelectorAll=()=>[];
T.openPopover('<div class="runway-question-panel">?</div>',element({dataset:{action:"runway-question",key:"Claude:lead"}}));
assert.equal(pop.style.top,"50px","a stuck parent's own panel sits where the row is unstuck, so it scrolls with its chat");
assert.equal(pop.style.clipPath,"","the asking parent row does not stick while it holds its panel, so nothing cuts the panel");
T.closePopover();
list.children=[];list.querySelectorAll=keep;

// The phone layout keeps its floating card.
body.classList.add("phone");
T.openPopover('<div class="runway-question-panel">?</div>',parentTitle);
assert.ok(!pop.classList.contains("inline-question"),"the phone layout keeps the floating card");
assert.equal(agentRow.style.paddingBottom,"");
T.closePopover();
body.classList.remove("phone");
// A question whose row is filtered out by search, or covered by Insights, is set aside and comes back with
// its row. Any other loss of the row closes it.
const asking={key:"Claude:ask",provider:"Claude",status:"needs-input",pendingQuestion:"Which session expiry should I use?",pendingQuestionId:"q1",pendingQuestionAt:new Date().toISOString(),pendingOptions:["Thirty minutes","One hour"]};
T.state.forest={rows:[asking]};T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=Date.now();
let anchorFocus=0;
const askButton=element({dataset:{action:"runway-question",key:"Claude:ask"},getBoundingClientRect:()=>({left:44,top:104,right:200,bottom:120,width:156,height:16}),closest:()=>null,focus(){anchorFocus++;}});
let closeFocus=0;const closeEl={focus(){closeFocus++;context.document.activeElement=closeEl;}};
pop.querySelector=selector=>selector==='.runway-question-close'?closeEl:null;
pop.contains=node=>node===closeEl;
context.document.querySelectorAll=selector=>selector.includes('runway-question')?[askButton]:[];
const searchInput=element();
const runNow=context.setTimeout;context.setTimeout=fn=>{fn();return 0;};
const rowGone=()=>{list.querySelectorAll=selector=>selector==='.ag.runway-agent[data-sub]'?[otherRow]:[];pop.__questionResize?.();};
const rowBack=()=>{list.querySelectorAll=keep;};
const open=()=>{T.openQuestion(asking,askButton);assert.equal(pop.hidden,false);};

// Search filters the row out: set aside, and back without focus or pinning the widget open.
open();assert.equal(closeFocus,1,"opening by click focuses the close button");
T.state.searchOpen=true;context.document.activeElement=searchInput;T.notch.manual=false;
rowGone();
assert.equal(pop.hidden,true,"the panel leaves with its row");
assert.equal(agentRow.style.paddingBottom,"");
assert.equal(T.state.parkedQuestion?.key,"Claude:ask","the question is set aside, not dismissed");
assert.equal(anchorFocus,0,"setting it aside does not move focus out of the search box");
T.restoreParkedQuestion();assert.equal(pop.hidden,true,"it stays aside while its row is still gone");
rowBack();T.restoreParkedQuestion();
assert.equal(pop.hidden,false,"it comes back under its row");
assert.ok(pop.classList.contains("inline-question"));
assert.equal(closeFocus,1,"coming back does not take focus");
assert.equal(T.notch.manual,false,"coming back does not pin the widget open");
assert.equal(T.state.parkedQuestion,null);
// Escape while typing a search closes the question without pulling focus out of the search box.
T.handleKey({key:"Escape",target:searchInput,preventDefault(){},stopImmediatePropagation(){}});
assert.equal(pop.hidden,true);assert.equal(anchorFocus,0,"focus stays in the search box");
T.state.searchOpen=false;context.document.activeElement=null;

// Any other loss of the row (folded, hidden, gone quiet) closes the question.
open();rowGone();
assert.equal(pop.hidden,true);assert.equal(T.state.parkedQuestion,null,"a folded row closes the question");
assert.equal(anchorFocus,1,"focus goes back to the question's control when the question had it");
rowBack();

// Stale data: a set-aside question is dropped instead of coming back.
open();T.state.searchOpen=true;rowGone();assert.ok(T.state.parkedQuestion);
T.state.liveAcceptedGeneratedAt=Date.now()-24*60*60*1000;rowBack();T.restoreParkedQuestion();
assert.equal(pop.hidden,true,"a question does not come back on stale data");
assert.equal(T.state.parkedQuestion,null);
T.state.liveAcceptedGeneratedAt=Date.now();T.state.searchOpen=false;

// Insights, for real: the Insights button sets the question aside; it is back once Insights has closed.
context.window.matchMedia=()=>({matches:true});
const insights=element({dataset:{action:"dashboard"}});insights.closest=selector=>selector==='[data-action]'?insights:null;
open();T.handleClick({target:insights});
assert.equal(pop.hidden,true);assert.equal(T.state.parkedQuestion?.key,"Claude:ask","the Insights button sets the question aside");
assert.equal(T.dashboardState.open,true,"Insights opened");
T.restoreParkedQuestion();assert.equal(pop.hidden,true,"nothing comes back while Insights is open");
T.closeDashboard();
assert.equal(T.dashboardState.open,false);
assert.equal(pop.hidden,false,"closing Insights brings the question back");
// Insights' close button runs the close (and restore) before this click reaches handleClick; it must not close it again.
T.handleClick({target:element({closest:s=>s==='#dashboard-view'?{}:null})});
assert.equal(pop.hidden,false,"the click that closed Insights does not close the restored question");
// Not during the Insights close crossfade.
T.parkQuestion();T.dashboardState.swapping=true;T.restoreParkedQuestion();
assert.equal(pop.hidden,true,"nothing comes back under the crossfade");
T.dashboardState.swapping=false;T.restoreParkedQuestion();assert.equal(pop.hidden,false);
delete context.window.matchMedia;

// Clicks: search leaves it open; anything else dismisses it.
const searchBtn=element({dataset:{action:"search"}});searchBtn.closest=selector=>selector==='[data-action]'?searchBtn:null;
T.handleClick({target:searchBtn});T.state.searchOpen=false;
assert.equal(pop.hidden,false,"opening search keeps the question open");
T.handleClick({target:element({closest:()=>null})});
assert.equal(pop.hidden,true);assert.equal(T.state.parkedQuestion,null,"a click elsewhere still dismisses it");

// Set aside, a click that is not part of search or Insights dismisses it; clicks inside them do not.
open();T.state.searchOpen=true;rowGone();assert.ok(T.state.parkedQuestion);
T.handleClick({target:element({closest:s=>s==='#chats-head'?{}:null})});assert.ok(T.state.parkedQuestion,"typing area clicks keep it aside");
T.handleClick({target:element({closest:s=>s==='#dashboard-view'?{}:null})});assert.ok(T.state.parkedQuestion,"clicks inside Insights keep it aside");
T.handleClick({target:element({closest:()=>null})});assert.equal(T.state.parkedQuestion,null,"a blank-space click dismisses a set-aside question");
rowBack();T.restoreParkedQuestion();assert.equal(pop.hidden,true,"and it does not come back");T.state.searchOpen=false;
// Setting it aside drops the question's own hold on the inspection view (keyboard inspection is kept).
open();assert.equal(T.notch.manual,true);T.notch.keyboardInspecting=false;T.parkQuestion();
assert.equal(T.notch.manual,false,"a set-aside question no longer holds the widget open");
open();T.notch.keyboardInspecting=true;T.parkQuestion();assert.equal(T.notch.manual,true,"deliberate keyboard inspection stays");
T.notch.keyboardInspecting=false;T.state.parkedQuestion=null;

// Answered or changed while aside: dropped, not reopened.
open();T.parkQuestion();
T.state.forest={rows:[{...asking,pendingQuestion:"A different question?"}]};T.restoreParkedQuestion();
assert.equal(pop.hidden,true,"a changed question does not reopen the old panel");assert.equal(T.state.parkedQuestion,null);
T.state.forest={rows:[asking]};open();T.parkQuestion();
T.state.forest={rows:[{...asking,status:"running",pendingQuestion:null}]};T.restoreParkedQuestion();
assert.equal(pop.hidden,true,"an answered question does not come back");assert.equal(T.state.parkedQuestion,null);
T.state.forest={rows:[asking]};

// Its own close button, or Escape with nothing open, dismisses it for good.
open();T.parkQuestion();T.restoreParkedQuestion();
T.handleClick({target:(()=>{const b=element({dataset:{action:"close-popover"}});b.closest=s=>s==='[data-action]'?b:null;pop.contains=n=>n===b||n===closeEl;return b;})()});
assert.equal(pop.hidden,true);assert.equal(T.state.parkedQuestion,null);
// Escape with nothing open forgetting a set-aside question is covered in test_token_tracker_runway.mjs.

context.setTimeout=runNow;delete pop.contains;pop.querySelector=()=>null;context.document.querySelectorAll=()=>[];context.document.activeElement=null;T.state.forest=null;
console.log("inline question ok");
