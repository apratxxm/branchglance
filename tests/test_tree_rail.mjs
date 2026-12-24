// The line beside a nested card stands for its parent's level: it is drawn only when a later card at
// that level follows.
import assert from "node:assert/strict";
import fs from "node:fs";
import { readCss } from "./css_text.mjs";
import vm from "node:vm";

const app=fs.readFileSync(new URL("../token_tracker/static/app.js",import.meta.url),"utf8");
const css=readCss(new URL("../token_tracker/static/runway_refined.css",import.meta.url));
const context={window:{__TOKEN_TRACKER_TEST__:true,__TOKEN_TRACKER_RUNWAY__:true,__TOKEN_TRACKER_REFINED__:true,addEventListener(){}},
  document:{body:{dataset:{},classList:{add(){},remove(){},toggle(){}}},querySelector:()=>null,querySelectorAll:()=>[],documentElement:{style:{setProperty(){}}},addEventListener(){}},
  localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({ok:true,json:async()=>({})}),Intl,Date,Math,Number,JSON,AbortController,AbortSignal,URLSearchParams,setTimeout(){return 0;},clearTimeout(){},setInterval(){return 0;}};
vm.createContext(context);vm.runInContext(app,context);
const T=context.window.__tokenTrackerTest;
T.state.liveSampleAccepted=true;T.state.liveAcceptedGeneratedAt=Date.now();

// root > the given [id, parent] agents, all working, in this order.
function rails(...agents){
  const now=new Date().toISOString();
  const chat=(id,parentId)=>({id,parentId,title:id,status:"running",statusObservedAt:now,updatedAt:now,activityAt:now});
  const forest=T.buildForest([{name:"Claude",chats:[chat("root"),...agents.map(([id,parent])=>chat(id,parent))]}]);
  const entries=T.trayEntries(forest.roots[0],T.parseQuery(""));
  return Object.fromEntries(entries.map(entry=>[entry.key.slice("Claude:".length),entry.cls.split(" ").includes("has-rail")]));
}

assert.deepEqual(rails(["a","root"],["b","a"]),{a:false,b:false},"the reported shape: nothing follows, so no line");
assert.deepEqual(rails(["a","root"],["b","root"]),{a:false,b:false},"first-level cards have no line");
const deep=rails(["a","root"],["a1","a"],["a1x","a1"],["a2","a"],["a2x","a2"],["b","root"],["b1","b"],["b1x","b1"]);
// Siblings are drawn in the list's own order, so take "first" and "last" from the entries.
const order=Object.keys(deep),[first,last]=["a1","a2"].sort((x,y)=>order.indexOf(x)-order.indexOf(y)),[top,bottom]=["a","b"].sort((x,y)=>order.indexOf(x)-order.indexOf(y));
assert.equal(deep[first+"x"],true,"a later card at the parent's level follows");
assert.equal(deep[last+"x"],false,"the parent is the last at its level");
assert.deepEqual([deep.a1,deep.a2,deep.b1],[top==="a",top==="a",top==="b"],"each level looks only at whether its parent has a later sibling");
assert.deepEqual([deep.a,deep.b,deep.b1x],[false,false,false]);

const lines=[...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([,selector])=>/\.runway-refined-row::before/.test(selector)&&/#chat-list \.ag/.test(selector));
assert.ok(lines.length,"the line rule exists");
for(const [,selector] of lines)assert.match(selector,/\.ag\.has-rail \.runway-refined-row::before/,"the line is drawn only where the card says so");
console.log("tree rail tests passed");
