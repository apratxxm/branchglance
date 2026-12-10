import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

// Settings page opened from the widget (docked=1): Back and Escape leave; an unsaved choice asks first.
const source=fs.readFileSync(new URL("../token_tracker/static/reset_actions.js",import.meta.url),"utf8");
const policy={schemaVersion:1,generation:"on",providers:[{name:"Codex",collect:true,show:true,send:true,sendOrigin:"provider_env",capabilities:{greet:true,continue:true}}]};

async function open(hash){
  const nodes=new Map(),closes=[];
  const node=selector=>{if(!nodes.has(selector)){const classes=new Set();nodes.set(selector,{value:"",textContent:"",innerHTML:"",hidden:false,disabled:false,checked:false,classList:{toggle(name,on){if(on)classes.add(name);else classes.delete(name);},contains:name=>classes.has(name)},addEventListener(type,fn){this[`on${type}`]=fn;}});}return nodes.get(selector);};
  node("#back").hidden=true;
  node("#back-label").textContent="Settings";
  const radios=[{value:"greet",checked:true},{value:"continue",checked:false}];
  const listeners={};
  const doc={querySelector:selector=>selector==='input[name="mode"]:checked'?radios.find(r=>r.checked):selector==='input[name="mode"][value="greet"]'?radios[0]:selector==='input[name="mode"][value="continue"]'?radios[1]:node(selector),getElementById:id=>node(`#${id}`),querySelectorAll:()=>[],addEventListener:(type,fn)=>{listeners[type]=fn;},documentElement:{classList:{add(){}}},body:{classList:{add(){}},dataset:{}},activeElement:null};
  const win={__RESET_ACTIONS_TEST__:true,location:{hash,pathname:"/reset_actions.html",search:"",origin:"http://localhost"},history:{replaceState(){}},pywebview:{api:{close_settings:()=>{closes.push("close");return true;}}}};
  const ctx={document:doc,window:win,AbortSignal:{timeout(){}},URLSearchParams,setTimeout,clearTimeout,fetch:async url=>({ok:true,json:async()=>url==="/api/provider-policy"?policy:url==="/api/reset-action"?{ok:true,action:{schemaVersion:2,mode:"greet",threadIds:[],armed:false,oneShot:true,lastRun:null},threads:[]}:{ok:true}})};
  vm.createContext(ctx);vm.runInContext(source,ctx);
  for(let i=0;i<8;i++)await new Promise(resolve=>setTimeout(resolve,0));
  const dirty=()=>{radios[0].checked=false;radios[1].checked=true;listeners.change({target:{matches:selector=>selector==='input[name="mode"]'}});};
  const escape=()=>listeners.keydown({key:"Escape",defaultPrevented:false,preventDefault(){}});
  return {node,closes,dirty,escape};
}

// Docked: Back is shown and wired.
{
  const page=await open("#t=tok&docked=1");
  assert.equal(page.node("#back").hidden,false,"docked Back is shown");
  page.node("#back").onclick();
  assert.deepEqual(page.closes,["close"],"a clean Back closes at once");
}
{
  const page=await open("#t=tok&docked=1");
  page.dirty();
  page.node("#back").onclick();
  assert.deepEqual(page.closes,[],"a dirty Back asks first and does not close");
  assert.equal(page.node("#back-label").textContent,"Discard changes and go back","the Back label names the discard");
  page.node("#back").onclick();
  assert.deepEqual(page.closes,["close"],"the second Back closes");
}
{
  const page=await open("#t=tok&docked=1");
  page.escape();
  assert.deepEqual(page.closes,["close"],"a clean Escape closes at once");
}
{
  const page=await open("#t=tok&docked=1");
  page.dirty();
  page.escape();
  assert.deepEqual(page.closes,[],"a dirty Escape asks first");
  page.escape();
  assert.deepEqual(page.closes,["close"],"the second Escape closes");
}
// Not docked: no Back control is wired and Escape does not leave.
{
  const page=await open("#t=tok");
  assert.equal(page.node("#back").hidden,true,"without docked=1 Back stays hidden");
  assert.equal(page.node("#back").onclick,undefined,"without docked=1 Back has no handler");
  page.escape();
  assert.deepEqual(page.closes,[],"without docked=1 Escape does not close the page");
}
console.log("reset back navigation contracts passed");
