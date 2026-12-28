const $ = (selector, root = document) => root.querySelector(selector);
function waitForBridge(promise,timeoutMs=10000,message="Native action timed out."){if(typeof setTimeout!=="function")return Promise.resolve(promise);let timer,registering=true;const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{if(registering)return;reject(new Error(message));},timeoutMs);});registering=false;return Promise.race([Promise.resolve(promise),timeout]).finally(()=>{if(typeof clearTimeout==="function")clearTimeout(timer);});}
function updateQueueCapability(){const root=typeof document!=="undefined"?document.documentElement:null,api=typeof window!=="undefined"?window.pywebview?.api:null;if(root?.classList)root.classList.toggle("queue-capable",typeof api?.queue_message==="function");}
if(typeof window!=="undefined")window.addEventListener?.("pywebviewready",updateQueueCapability);
updateQueueCapability();
function preferredClockCycle(){try{return localStorage.getItem('branchglanceClockFormat')==='24'?'h23':'h12';}catch{return 'h12';}}
let compactClockFormatter=new Intl.DateTimeFormat('en-US',{hour:'numeric',minute:'2-digit',hourCycle:preferredClockCycle()});
const compact = new Intl.NumberFormat("en", { notation: "compact", maximumSignificantDigits: 3 });
function loadPins() { try { const current=JSON.parse(localStorage.getItem("tokenTrackerPinsV2") || "null"); if(Array.isArray(current))return new Set(current.filter(k=>typeof k==="string"));const old=JSON.parse(localStorage.getItem("tokenTrackerPins") || "{}");return new Set(Object.entries(old||{}).filter(([,id])=>typeof id==="string").map(([provider,id])=>provider+":"+id)); } catch { return new Set(); } }
const WINDOWS=[1,7,30];
function loadWindow() { try { const days=Number(localStorage.getItem("tokenTrackerRunwayWindow")); return WINDOWS.includes(days)?days:1; } catch { return 1; } }
const SOURCES=["Codex","Claude"],SOURCE_KEY="branchglanceSource",SOURCE_MANUAL_AT_KEY="branchglanceSourceManualAt";
const STARTUP_CALM_MS=30000,STARTUP_STARTED_AT=Date.now();
function loadSource() { try { const value=localStorage.getItem(SOURCE_KEY); return SOURCES.includes(value)?value:"Codex"; } catch { return "Codex"; } }
function loadSourceManualAt() { try {const value=Number(localStorage.getItem(SOURCE_MANUAL_AT_KEY));return Number.isFinite(value)&&value>0&&value<=Date.now()?value:0;}catch{return 0;} }
function loadHiddenChats() {
  try {
    const list=JSON.parse(localStorage.getItem('tokenTrackerRunwayHiddenChats')||'[]');
    return new Set(Array.isArray(list)?list.filter(key=>typeof key==='string'&&/^(?:Codex|Claude):[^:]+(?::[^:]+)*$/.test(key)):[]);
  } catch { return new Set(); }
}
function saveHiddenChats() { try { localStorage.setItem('tokenTrackerRunwayHiddenChats',JSON.stringify([...state.hiddenChats])); } catch {} }
// Agent trees used to remember their folds; they now follow the pointer, so the old choice is dropped.
try { localStorage.removeItem('tokenTrackerRunwayFolded'); } catch {}
// Live state every 2s; the full snapshot is throttled. limit=50 so a 7d window is not truncated server-side.
const CHAT_LIMIT = 50, LIVE_MS = 2000, STRUCTURE_REFRESH_MS = LIVE_MS,
  FULL_REFRESH_MS = 120000, TODAY_REFRESH_MS = 60000;
const FAIL_WINDOW_MS = 30*60000, ACTIVE_WINDOW_MS = 2*3600000, REST_AFTER_MS = 3600000,
  COOLING_SECONDS = 600, COOLING_MIN_TOKENS = 50000, OFFLINE_AFTER_MS = 10000, FULL_AGENT_ROWS = 6;
const state = { snapshot:null, refreshedAt:null, lastOkAt:null, failSince:null, loading:false, query:"", searchOpen:false,
  windowDays:loadWindow(), pins:loadPins(), watcher:null,
  snapshotCache:null,snapshotCacheInvalid:false,watcherFetchError:null,watcherAcceptedSequence:new Map(),
  liveBusy:false, structuralRefreshAt:0, lastWatcherFetchAt:0, outsideSeen:new Map(), pendingOutside:new Map(), refreshPending:false, refreshPendingForce:false, pointerInList:false, lastOrder:null, agentLive:new Map(), finishedAt:new Map(), analyticsOpen:false,
  hiddenChats:loadHiddenChats(), openTree:null, activityTree:false, quietOpen:false, quietDismissed:new Map(), showHidden:false, bootstrapRetryTimer:null, bootstrapRetryMs:2000, graphlessBootstrapTimer:null, graphlessBootstrapSnapshot:null, graphlessBootstrapAttempts:0, graphlessBootstrapTimedOut:false, graphlessBootstrapFallback:false, refreshing:false, initialBootstrapPending:!window.__TOKEN_TRACKER_TEST__, foregroundLivePending:false, modelVersions:new Map(), runwaySnapshotPainted:false, startupCalmUntil:STARTUP_STARTED_AT+STARTUP_CALM_MS, liveAcceptedGeneratedAt:null, liveSampleAccepted:false, liveRecoveryPending:false, seenQuestions:new Set(),parkedQuestion:null, providerPolicyGeneration:null,providerPolicy:null,providerPolicyReady:false,
  source:loadSource(), sourceManualAt:loadSourceManualAt(), sourceAttention:new Set(), sourceLive:new Set(), sourceBase:new Map(), sourceSwitching:false, sourceHeightHold:null, sourceRelease:null, notchOpeningTimer:null, policyWarnings:[] };
const watcherLoader={promise:null,pending:false,sequence:0,successSequence:0,errorSequence:0};
const watcherAcceptedQuota=new Map();
const lastKnownFollowup={timer:null,attempts:0};
const codexQuotaBootstrap={name:'Codex'};
const quotaBootstrap={provider:codexQuotaBootstrap,providers:{Codex:codexQuotaBootstrap,Claude:{name:'Claude'}},metadata:null,fetchError:null,unsupported:false,samplePayload:null,sampleSequence:0};
const quotaLoader={promise:null,sequence:0,retryAfter:0,retryMs:2000,unsupported:false};
const providerPolicyLoader={promise:null};
const RUNWAY_EVIDENCE_MAX_AGE_MS=8000;
function runwayCurrentEvidenceFresh(now=Date.now()) {
  const anchor=state.liveSampleAccepted?state.liveAcceptedGeneratedAt:stamp(state.snapshot?.generatedAt);
  return Number.isFinite(anchor)&&anchor>0&&anchor<=now&&now-anchor<=RUNWAY_EVIDENCE_MAX_AGE_MS;
}

/* ---------- formatting ---------- */
function trackerSnippet(text) {
  if(typeof text!=="string")return null;
  const matches=[...text.matchAll(/\[tracker\]([\s\S]*?)\[\/tracker\]/g)];
  if(!matches.length)return null;
  try {
    const value=JSON.parse(matches.at(-1)[1]);
    if(!value||Array.isArray(value)||typeof value!=="object")return null;
    for(const [key,max] of Object.entries({task:48,doing:80,next:80,blocked:100})) {
      if(value[key]===null&&(key==='next'||key==='blocked'))continue;
      if(typeof value[key]!=="string"||!value[key].trim()||value[key].length>max)return null;
    }
    return value;
  }catch{return null;}
}
const notch={revealedAt:-Infinity,oneLimit:false,quietProviders:new Set(),active:0,expanded:false,mode:'idle',manual:false,keyboardInspecting:false,inspecting:false,hover:false,hoverSuppressed:false,contentHover:false,pressed:false,timer:null,inspectTimer:null,exitTimer:null,leftWhileHeld:false,pointerTimer:null,autoTimer:null,autoExpanded:false,autoClosePending:false,sent:null,activeKeys:null,workStates:new Map(),pointerX:null,pointerY:null,globalPointerX:null,globalPointerY:null,restY:null,sentHeight:null,held:false};
const widgetLock={known:Boolean(window.__TOKEN_TRACKER_TEST__),locked:false,expanded:false,revision:-1,pending:false};
const keepOpenState={known:false,value:false,revision:-1,pending:false,loading:false,error:false};
const compactBridge={busy:false,pending:null,inFlightSignature:null,appliedSignature:null};
const dashboardState={open:false,returnMode:null,restoreMode:null,closing:false,swapping:false,generation:0,timer:null,returnHeight:110,height:608};
let compactInputModality='pointer';
// The limit reset panel: which provider it asks about, the icon that opened it, and whether the widget was open then.
const resetPanel={open:false,provider:null,anchor:null,mode:'controls',timer:null};
const resetFlows={};
function updateRecenterButton() {
  const button=$('#window-recenter');if(!button)return;
  button.disabled=!widgetLock.known||widgetLock.pending||widgetLock.locked;button.setAttribute?.('aria-disabled',String(button.disabled));
  button.setAttribute?.('aria-label',widgetLock.locked?'Recenter widget. Position is held; turn off Hold position in Settings to move the widget.':'Recenter widget');
}
function updateKeepOpenButton() {
  const button=$('#widget-keep-open');if(!button)return;
  const label=keepOpenState.loading?'Checking keep-open setting':keepOpenState.pending?'Saving keep-open setting':keepOpenState.error||!keepOpenState.known?'Keep-open setting unavailable':keepOpenState.value?'Close automatically':'Keep open';
  button.disabled=keepOpenState.pending||keepOpenState.loading||!keepOpenState.known;
  button.setAttribute?.('aria-pressed',String(keepOpenState.value));button.setAttribute?.('aria-busy',String(keepOpenState.pending||keepOpenState.loading));
  button.setAttribute?.('aria-label',label);
}
function applyKeepOpen(value) {
  if(!value||typeof value.keepOpen!=='boolean'||!Number.isSafeInteger(value.keepOpenRevision)||value.keepOpenRevision<0||value.keepOpenRevision<keepOpenState.revision)return false;
  keepOpenState.known=true;keepOpenState.value=value.keepOpen;keepOpenState.revision=value.keepOpenRevision;keepOpenState.error=false;
  updateKeepOpenButton();setNotch(notch.expanded,true);return true;
}
async function syncKeepOpen() {
  const api=window.pywebview?.api?.get_keep_open;
  if(typeof api!=='function'){updateKeepOpenButton();return null;}
  keepOpenState.loading=true;updateKeepOpenButton();
  try{const result=await waitForBridge(api(),10000,"Keep-open status timed out.");applyKeepOpen(result);return result;}
  catch{keepOpenState.error=true;return null;}
  finally{keepOpenState.loading=false;updateKeepOpenButton();}
}
async function setKeepOpen(value) {
  if(keepOpenState.pending||keepOpenState.loading||!keepOpenState.known||typeof value!=='boolean')return false;
  const api=window.pywebview?.api?.set_keep_open;if(typeof api!=='function')return false;
  const expectedRevision=keepOpenState.revision;keepOpenState.pending=true;keepOpenState.error=false;updateKeepOpenButton();
  try{const result=await waitForBridge(api(value,expectedRevision),10000,"Keep-open update timed out.");if(!applyKeepOpen(result))return false;return keepOpenState.value===value;}
  catch{keepOpenState.error=true;void syncKeepOpen();return false;}
  finally{keepOpenState.pending=false;updateKeepOpenButton();}
}
async function toggleKeepOpen(){if(keepOpenState.pending||keepOpenState.loading)return false;return setKeepOpen(!keepOpenState.value);}
function compactHasFocus(){
  const widget=$('.widget'),active=document.activeElement;if(!widget?.contains?.(active))return false;
  // The page remembers its focused element after another window takes over; that is not someone using it.
  if(document.hasFocus?.()===false)return false;
  const tag=String(active?.tagName||'').toUpperCase(),editable=tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT'||Boolean(active?.isContentEditable);
  return editable||Boolean(active?.closest?.('.popover,.ch-search'))||compactInputModality==='keyboard';
}
function compactModeForState(){
  if(dashboardState.open)return 'dashboard';
  if(dashboardState.restoreMode)return dashboardState.restoreMode;
  // While the reset panel is up the widget stays as it was: nothing above it opens or folds.
  if(resetPanel.open)return resetPanel.mode;
  const focus=compactHasFocus(),explicit=notch.manual||notch.keyboardInspecting||state.searchOpen||Boolean(state.popover);
  // Keep-open ignores a list holding only stopped runs.
  // With no active chats there is nothing to show: keep-open, hover and focus stay on the toolbar. A chat about to go cold keeps an open list open but never opens it.
  if(explicit||(notch.active>0||notch.quiet>0||notch.cold>0)&&(keepOpenState.value&&(notch.active>0||notch.quietHolds||notch.cold>0&&notch.mode==='inspect')||notch.autoExpanded||notch.inspecting||focus))return 'inspect';
  return 'controls';
}
function blurPointerToolbarFocus(mode){
  if(mode==='inspect'||mode==='controls'||compactInputModality!=='pointer')return;
  const active=document.activeElement,tag=String(active?.tagName||'').toUpperCase();
  if(active?.closest?.('.compact-toolbar')&&!['INPUT','TEXTAREA','SELECT'].includes(tag)&&!active?.isContentEditable&&!active?.closest?.('.popover,.ch-search'))active.blur?.();
}
function sendCompactNotch(api,args,signature){
  if(compactBridge.busy&&compactBridge.inFlightSignature===signature){notch.sent=signature;compactBridge.pending=null;return;}
  if(compactBridge.pending?.signature===signature){notch.sent=signature;return;}
  if(!compactBridge.busy&&compactBridge.appliedSignature===signature){notch.sent=signature;armInspectLayoutReconcile(signature);return;}
  notch.sent=signature;compactBridge.pending={api,args,signature};if(compactBridge.busy)return;
  compactBridge.busy=true;
  const drain=async()=>{
    while(compactBridge.pending){
      const request=compactBridge.pending;compactBridge.pending=null;
      if(notch.sent!==request.signature)continue;
      compactBridge.inFlightSignature=request.signature;
      try{await waitForBridge(request.api(...request.args),5000,"Widget display update timed out.");if(notch.sent===request.signature)compactBridge.appliedSignature=request.signature;else compactBridge.appliedSignature=null;}
      catch{if(notch.sent===request.signature){notch.sent=null;if(compactBridge.appliedSignature===request.signature)compactBridge.appliedSignature=null;if(inspectExpectedSignature===request.signature){clearTimeout(inspectLayoutTimer);inspectLayoutTimer=null;}}}
      finally{compactBridge.inFlightSignature=null;}
    }
    compactBridge.busy=false;if(compactBridge.pending)void drain();else armInspectLayoutReconcile(compactBridge.appliedSignature);
  };
  void drain();
}
function applyWidgetLock(value) {
  if(!value||typeof value.locked!=='boolean'||typeof value.expanded!=='boolean'||!Number.isSafeInteger(value.revision)||value.revision<0||value.revision<widgetLock.revision)return false;
  widgetLock.known=true;widgetLock.revision=value.revision;widgetLock.locked=value.locked;widgetLock.expanded=value.expanded;
  if(typeof value.keepOpen==='boolean'&&Number.isSafeInteger(value.keepOpenRevision))applyKeepOpen({keepOpen:value.keepOpen,keepOpenRevision:value.keepOpenRevision});
  updateRecenterButton();setNotch(notch.expanded,true);return true;
}
async function syncWidgetLock() {
  const initial=!widgetLock.known;
  try{
    const result=await waitForBridge(window.pywebview?.api?.get_widget_lock?.(),10000,"Widget lock status timed out.");if(!applyWidgetLock(result))return null;
    if(initial&&!widgetLock.locked&&notch.active>0&&state.forest){notch.activeKeys=null;syncNotch(notch.active,[...state.forest.rows].filter(chat=>runwayVisibleActive(chat)&&!runwayStoppedRun(chat)).map(chat=>({key:chat.key,provider:chat.provider,active:true,runStartedAt:chat.activeRunStartedAt,latestMessageAt:chat.latestMessageAt,latestMessageDirection:chat.latestMessageDirection,subagent:hasTreeParent(chat),waiting:state.forest.roots.includes(chat)&&runwayWaiting(chat),questionToken:state.forest.roots.includes(chat)&&runwayWaiting(chat)?questionDismissToken(chat):null,activityAt:stamp(chat.activityAt)||Math.max(stamp(chat.updatedAt),stamp(chat.latestMessageAt),stamp(chat.statusObservedAt),stamp(chat.executionObservedAt),stamp(chat.activity?.observedAt),stamp(chat.executionActivity?.observedAt))})));}
    return result;
  }catch{return null;}
}
async function setWidgetLock(locked) {
  const api=window.pywebview?.api?.set_widget_lock;
  if(widgetLock.pending||!widgetLock.known||typeof locked!=='boolean'||typeof api!=='function')return false;
  const expectedRevision=widgetLock.revision;
  widgetLock.pending=true;updateRecenterButton();
  try{
    const result=await waitForBridge(api(locked,notch.expanded,null,expectedRevision),10000,"Widget lock update timed out.");
    if(!applyWidgetLock(result))return false;
    return widgetLock.locked===locked;
  }catch{return false;}
  finally{widgetLock.pending=false;updateRecenterButton();}
}
async function toggleWidgetLock(){if(widgetLock.pending)return false;return setWidgetLock(!widgetLock.locked);}
async function recenterWidget(){
  const api=window.pywebview?.api;
  if(!api?.recenter)return false;
  try{
    const result=await waitForBridge(api.recenter(),10000,"Widget recenter timed out.");
    if(!applyWidgetLock(result)&&typeof api.get_widget_lock==='function')await syncWidgetLock();
    return true;
  }catch{return false;}
}
function openDashboard(tab){
  if(dashboardState.open)return false;
  closeResetPanel();
  const reopening=dashboardState.closing||dashboardState.swapping,gen=++dashboardState.generation;
  clearTimeout(dashboardState.timer);dashboardState.timer=null;dashboardState.closing=false;dashboardState.swapping=false;
  document.body?.classList?.remove?.('dashboard-crossfade');document.body?.classList?.remove?.('dashboard-closing');
  if(!reopening){dashboardState.returnMode=notch.mode||'controls';dashboardState.returnHeight=notchHeight();}
  dashboardState.restoreMode=null;dashboardState.open=true;
  const content=$('#dashboard-content');content?.classList?.toggle('dashboard-transition-hidden',!reducedMotion());
  const requestedTab=tab==='settings'?'settings':'insights';
  if(reopening){const view=$('#dashboard-view');if(view){view.hidden=false;view.inert=false;view.setAttribute?.('aria-hidden','false');}}
  if(!reopening)window.TokenTrackerDashboard?.open?.({source:effectiveSource(state.snapshot),tab:requestedTab});
  else window.TokenTrackerDashboard?.selectTab?.(requestedTab);
  if(!reopening){dashboardState.height=window.TokenTrackerDashboard?.windowHeight?.()||608;const view=$('#dashboard-view');view?.style?.setProperty?.('--dashboard-height',dashboardState.height+'px');if(view)view.dataset.openCompact=String(dashboardState.height<=478);}
  setNotch(notch.expanded);
  if(!reducedMotion())dashboardState.timer=setTimeout(()=>{if(gen===dashboardState.generation&&dashboardState.open&&!dashboardState.closing)$('#dashboard-content')?.classList?.remove('dashboard-transition-hidden');},pageBox.fixed?70:406);
  return true;
}
function closeDashboard(){
  if(!dashboardState.open||dashboardState.closing)return false;
  const gen=++dashboardState.generation,previous=dashboardState.returnMode;
  dashboardState.open=false;dashboardState.closing=true;dashboardState.finish=null;clearTimeout(dashboardState.timer);document.body?.classList?.add?.('dashboard-closing');
  dashboardState.restoreMode=['idle','rest','controls','inspect'].includes(previous)?previous:'controls';
  const finish=()=>{if(gen!==dashboardState.generation||!dashboardState.closing)return;
    clearTimeout(dashboardState.timer);dashboardState.timer=null;dashboardState.closing=false;dashboardState.open=false;
    const reduced=reducedMotion();dashboardState.swapping=!reduced;document.body?.classList?.remove?.('dashboard-closing');
    setNotch(notch.expanded);
    const view=$('#dashboard-view');if(view){view.hidden=true;view.inert=true;view.setAttribute?.('aria-hidden','true');}
    const complete=()=>{if(gen!==dashboardState.generation)return;dashboardState.swapping=false;dashboardState.returnMode=null;window.TokenTrackerDashboard?.close?.();if(view)delete view.dataset.openCompact;document.body?.classList?.remove?.('dashboard-crossfade');
      restoreParkedQuestion();
      const widget=$('.widget'),rect=widget?.getBoundingClientRect?.(),x=notch.globalPointerX,y=notch.globalPointerY;
      if(pageBox.fixed){if(widget&&!widget.matches?.(':hover')){notch.hover=false;widget.dispatchEvent?.(new Event('pointerleave'));}}
      else if(rect&&Number.isFinite(x)&&Number.isFinite(y)){const left=(window.screenX||0)+rect.left,top=(window.screenY||0)+rect.top;if(x<left||x>left+rect.width||y<top||y>top+rect.height){notch.hover=false;widget?.dispatchEvent?.(new Event('pointerleave'));}}
    };
    if(!reduced)document.body?.classList?.add?.('dashboard-crossfade');
    if(reduced)complete();else dashboardState.timer=setTimeout(complete,90);
  };
  const shrink=()=>{if(gen!==dashboardState.generation||!dashboardState.closing)return;
    dashboardState.finish=finish;
    const mode=dashboardState.restoreMode,expanded=mode==='inspect',height=mode==='inspect'?dashboardState.returnHeight:notchHeight(mode),reduced=reducedMotion();
    const api=window.pywebview?.api?.set_notch,signature=mode+':'+expanded+':'+height+':'+reduced+':'+gen;
    if(api&&widgetLock.known)sendCompactNotch(api,[expanded,height,reduced,mode,gen],signature);
    if(reduced)finish();else if(dashboardState.closing)dashboardState.timer=setTimeout(finish,pageBox.fixed?260:340);
  };
  $('#dashboard-content')?.classList?.add('dashboard-transition-hidden');
  if(reducedMotion())shrink();else dashboardState.timer=setTimeout(shrink,pageBox.fixed?0:90);
  return true;
}
window.tokenTrackerNotchSettled=(mode,expanded,id)=>{
  if(id==null||id!==dashboardState.generation)return;
  if(dashboardState.closing){if(dashboardState.finish&&mode===dashboardState.restoreMode)dashboardState.finish();return;}
  if(dashboardState.open&&(mode==='dashboard'||mode==='settings')){clearTimeout(dashboardState.timer);dashboardState.timer=null;$('#dashboard-content')?.classList?.remove('dashboard-transition-hidden');}
};
window.tokenTrackerCloseDashboard=closeDashboard;
window.tokenTrackerSelectMonitor=selectMonitor;
// Settings gets a smaller window than Insights, as tall as its content. Only a fixed page knows that mode.
window.addEventListener?.('dashboard-size',()=>{if(pageBox.fixed&&dashboardState.open)setNotch(notch.expanded,true);});
const settingsWindow=()=>pageBox.fixed&&window.TokenTrackerDashboard?.state?.tab==='settings';
const dashboardHostHeight=()=>settingsWindow()?(window.TokenTrackerDashboard.settingsHeight?.()||470):pageBox.fixed?Math.round(DASHBOARD_HEADER+(dashboardState.height-DASHBOARD_HEADER)*DASHBOARD_ZOOM):dashboardState.height;
window.tokenTrackerOpenDashboard=tab=>openDashboard(tab);
window.tokenTrackerRecenter=()=>recenterWidget();
window.tokenTrackerSetWidgetLock=value=>applyWidgetLock(value);
// Tallest the compact widget can be (CSS px) while its monitor is still unknown.
const COMPACT_FALLBACK_MAX_HEIGHT=420;
// Height of everything around the tree list: the window is sized to this plus the list's content.
function notchChromeHeight() {
  const visibleHeight=selector=>{const node=$(selector);if(!node||node.hidden||node.getAttribute?.('aria-hidden')==='true')return 0;const rects=node.getClientRects?.();if(rects&&rects.length===0)return 0;return node.offsetHeight||0;};
  const fixed=['.titlebar','.resets',...(notch.oneLimit?[]:['#weekly-resets']),'.totals'].reduce((sum,selector)=>sum+visibleHeight(selector),0)+
    (state.searchOpen?visibleHeight('#chats-head'):0)+(resetPanelHeight()?resetPanelHeight()+4:0);
  // Plus what the column adds around the rows: 2px padding top and bottom and the 4px gaps (the toolbar takes one back).
  return fixed+(notch.oneLimit?8:12);
}
// Tallest the compact widget can become, in CSS px: the usable height of its monitor, the limit the Windows app also applies. The macOS app stops at 420.
function runwayMaxNotchHeight() {
  const monitor=monitorState.current,height=Number(monitor?.workArea?.height)/Number(monitor?.scale);
  return Number.isFinite(height)&&height>0?height:COMPACT_FALLBACK_MAX_HEIGHT;
}
// One limit column puts both limits in the top row, so the widget is a row shorter.
const ONE_LIMIT_SAVING=42;
const limitRowSaving=()=>notch.oneLimit?ONE_LIMIT_SAVING:0;
function resetPanelHeight(){const node=resetPanel.open?$('#reset-panel'):null;return node&&!node.hidden&&node.offsetHeight||0;}
function notchHeight(mode=notch.mode) {
  if(mode==='dashboard')return dashboardHostHeight();
  if(mode==='inspect'&&state.sourceHeightHold)return state.sourceHeightHold;
  if(mode==='idle'||mode==='rest')return 100-limitRowSaving();
  if(mode==='controls')return 126-limitRowSaving()+(resetPanelHeight()?resetPanelHeight()+4:0);
  const list=$('#chat-list');
  if(!notch.expanded||!list?.querySelectorAll)return 148;
  const chrome=notchChromeHeight();
  // The list's own content height includes variable wrapped rows and the empty state,
  // while avoiding the flex-filled height of its parent layout.
  const children=[...list.children||[]];
  const content=(children.length?children.reduce((sum,node)=>sum+(node.offsetHeight||0),0):0)||(notch.quiet?0:list.scrollHeight)||[...list.querySelectorAll('.chat')].reduce((sum,row)=>sum+(row.offsetHeight||0),0)||children.reduce((sum,node)=>sum+(node.offsetHeight||0),0);
  const space=window.getComputedStyle?.(list),pad=(parseFloat(space?.paddingTop)||0)+(parseFloat(space?.paddingBottom)||0);
  // A tray still sliding is measured where it will end: its full height when opening, its 25px folded height when closing.
  const opening=children.reduce((sum,node)=>{const clip=(node._unfolding||node._folding)&&node.querySelector?.('.tray-full>.tray-clip');return sum+(!clip?0:node._unfolding?Math.max(0,clip.scrollHeight-clip.offsetHeight):-Math.max(0,clip.offsetHeight-25));},0);
  const measured=Math.max(148-limitRowSaving(),Math.ceil(chrome+content+pad+opening+(notch.quiet&&$('#quiet-line')?.offsetHeight||0)));
  return Math.min(runwayMaxNotchHeight(),Math.max(114,measured));
}
// A shorter list must not pull the window out from under a resting pointer: the open widget then stops just below it,
// and stays that tall until the pointer moves up into the list or off the widget. It only ever limits shrinking.
const REST_MARGIN=12;
function restingHeight(mode,natural) {
  let height=natural;
  if(mode==='inspect'&&notch.hover&&notch.restY!==null&&!keepOpenState.value&&notch.sentHeight>natural&&notch.restY+REST_MARGIN>natural)
    height=notch.held?notch.sentHeight:Math.max(natural,Math.min(notch.sentHeight,Math.ceil(notch.restY)+REST_MARGIN));
  notch.held=height>natural;notch.sentHeight=mode==='inspect'?height:null;
  return height;
}
function scheduleNotchSize() {
  if(typeof requestAnimationFrame!=='function')return;
  cancelAnimationFrame(notch.frame);notch.frame=requestAnimationFrame(()=>{const changed=syncRunwayRootRows();if(changed){scheduleNotchSize();return;}setNotch(notch.expanded,true);});
}
let treeScrollFrame=null,treeScrollListenerAttached=false;
function scheduleRunwayTreeScrollSync(){
  if(treeScrollFrame!==null||typeof requestAnimationFrame!=='function')return;
  treeScrollFrame=requestAnimationFrame(()=>{treeScrollFrame=null;syncRunwayRootStuck();});
}
// Scrolling only changes which parent rows are stuck; connector geometry is measured from the unstuck position, so it never needs redrawing here.
function syncRunwayRootStuck(){
  const list=$('#chat-list');if(!realDom(list))return;
  const inspect=notch.mode==='inspect',rows=[];
  for(const root of list.children){if(!root.classList?.contains('chat'))continue;const row=root.querySelector?.('.row');if(row)rows.push([row,inspect&&row.getBoundingClientRect().top-root.getBoundingClientRect().top>1]);}
  for(const [row,stuck] of rows)cls(row,'runway-root-stuck',stuck);
}
function setupRunwayTreeScrollSync(){
  if(treeScrollListenerAttached)return;
  const list=$('#chat-list');if(!list?.addEventListener)return;
  list.addEventListener('scroll',scheduleRunwayTreeScrollSync,{passive:true});
  $('.layout')?.addEventListener?.('scroll',scheduleRunwayTreeScrollSync,{passive:true});treeScrollListenerAttached=true;
}
// A parent card too tall to stick scrolls with its agents; a stuck one is marked so it can cast its shadow.
function syncRunwayRootRows({updateTallRoot=true}={}) {
  const list=$('#chat-list');if(!realDom(list))return;
  const layoutHeight=updateTallRoot?($('.layout')?.clientHeight||0):0;let tallRootChanged=false;
  for(const root of [...list.children].filter(el=>el.classList?.contains('chat'))){
    let rootRect=root.getBoundingClientRect?.();const row=root.querySelector?.('.row');let rowRect=row?.getBoundingClientRect?.();
    if(!rootRect||!row||!rowRect)continue;
    if(updateTallRoot){
      const tallRoot=notch.mode==='inspect'&&layoutHeight>0&&rowRect.height>Math.max(60,layoutHeight/3),hasTallClass=Boolean(row.classList?.contains?.('runway-tall-root'));
      if(tallRoot!==hasTallClass){row.classList?.toggle?.('runway-tall-root',tallRoot);tallRootChanged=true;rootRect=root.getBoundingClientRect?.()||rootRect;rowRect=row.getBoundingClientRect?.()||rowRect;}
    }
    row.classList?.toggle?.('runway-root-stuck',notch.mode==='inspect'&&rowRect.top-rootRect.top>1);
  }
  return tallRootChanged;
}
// Idle ticks re-render the same values; skip identical writes so they don't churn the DOM.
function put(el,key,value){if(el&&el[key]!==value)el[key]=value;}
function attr(el,name,value){if(el&&el.getAttribute?.(name)!==value)el.setAttribute?.(name,value);}
// The compact widget has no tooltips: what a hover would have said is read out instead.
function describe(el,text){if(text)attr(el,'aria-description',text);else el?.removeAttribute?.('aria-description');}
function cls(el,name,on){on=Boolean(on);if(el?.classList&&el.classList.contains?.(name)!==on)el.classList.toggle(name,on);}
const heldOpen=()=>keepOpenState.value||state.searchOpen||Boolean(state.popover)||resetPanel.open;
function setNotch(expanded, treeSynced=false) {
  if(dashboardState.closing)return;
  // The pointer left while something held the widget open, and that has since closed: nobody is looking any more.
  if(notch.leftWhileHeld&&!notch.hover&&!notch.keyboardInspecting&&!heldOpen()&&!compactHasFocus()){notch.leftWhileHeld=notch.inspecting=notch.manual=false;notch.revealedAt=Date.now();}
  const mode=compactModeForState();
  if(mode==='dashboard')document.documentElement?.style?.removeProperty?.('--runway-inspect-layout-width');
  if(mode==='inspect'){
    if(notch.mode!=='inspect'){inspectLayoutGeneration++;inspectWidthCorrectionUsed=false;clearTimeout(inspectLayoutTimer);inspectLayoutTimer=null;}
    applyInspectLayoutWidth(monitorState.current);
  }else if(notch.mode==='inspect')cancelInspectLayoutReconcile();
  blurPointerToolbarFocus(mode);
  const wasExpanded=notch.expanded;
  notch.mode=mode;notch.expanded=mode==='inspect';
  if(notch.expanded&&!wasExpanded){beginNotchOpening();wakeGlow();}else if(!notch.expanded)clearNotchOpening();
  const dashboardView=$('#dashboard-view'),dashboardVisible=mode==='dashboard';
  if(dashboardView){put(dashboardView,'hidden',!dashboardVisible&&!dashboardState.swapping);put(dashboardView,'inert',!dashboardVisible);attr(dashboardView,'aria-hidden',String(!dashboardVisible));}
  const hidden=!notch.expanded,sections=[$('.chats'),$('.totals')].filter(Boolean);
  if(hidden&&sections.some(section=>section.contains?.(document.activeElement)))$('#dashboard-open')?.focus?.({preventScroll:true});
  for(const section of sections){if(section.inert!==hidden)section.inert=hidden;if(section.getAttribute?.('aria-hidden')!==String(hidden))section.setAttribute?.('aria-hidden',String(hidden));}
  for(const name of ['idle','rest','controls','inspect','dashboard'])cls(document.body,'compact-'+name,mode===name);
  clearTimeout(pageBox.leaveTimer);pageBox.leaveTimer=null;
  const flip=()=>{if(document.body?.dataset&&document.body.dataset.notchMode!==mode)document.body.dataset.notchMode=mode;cls(document.body,'notch-closing',false);if(mode!=='inspect'){cancelTreeHover();setTree(null);}};
  // Closing the list: it stays in place and fades while the window shrinks over it.
  if(pageBox.fixed&&mode==='controls'&&document.body?.dataset?.notchMode==='inspect'&&!reducedMotion()){
    if(!pageBox.leaveUntil)pageBox.leaveUntil=Date.now()+190;
    cls(document.body,'notch-closing',true);
    pageBox.leaveTimer=setTimeout(()=>{pageBox.leaveUntil=0;flip();},Math.max(0,pageBox.leaveUntil-Date.now()));
  }else{pageBox.leaveUntil=0;flip();}
  cls(document.body,'notch-expanded',notch.expanded);
  cls(document.body,'notch-collapsed',!notch.expanded);
  cls(document.body,'notch-auto-open',notch.autoExpanded&&notch.expanded);
  cls(document.body,'notch-inspecting',mode==='inspect');
  if(notch.expanded&&!treeSynced){if(typeof requestAnimationFrame==='function'){scheduleNotchSize();return;}syncRunwayRootRows();}
  renderRunwayCounts(notch.counts);
  const api=window.pywebview?.api?.set_notch,height=restingHeight(mode,notchHeight()),reduced=reducedMotion(),hostMode=mode==='dashboard'&&settingsWindow()?'settings':mode==='controls'&&resetPanel.open?'inspect':mode,transitionId=mode==='dashboard'?dashboardState.generation:null,signature=hostMode+':'+notch.expanded+':'+height+':'+reduced+(transitionId==null?'':':'+transitionId);
  if(api&&widgetLock.known){if(mode==='inspect')noteInspectRequest(signature);sendCompactNotch(api,transitionId==null?[notch.expanded,height,reduced,hostMode]:[true,height,reduced,hostMode,transitionId],signature);}
  if(dashboardState.restoreMode===mode&&(mode!=='inspect'||treeSynced))dashboardState.restoreMode=null;
}
// An agent starting or finishing shows the list briefly, at most once per REVEAL_GAP_MS, counted from the
// last time it was shown or looked at. A question always shows it, for longer.
const REVEAL_MS=2000,QUESTION_REVEAL_MS=3000,REVEAL_GAP_MS=60000;
function expandForNewWork(asked=false) {
  if(notch.autoTimer!=null&&!asked){notch.autoExpanded=true;setNotch(true);return;}
  clearTimeout(notch.autoTimer);
  notch.autoExpanded=true;setNotch(true);notch.autoClosePending=false;
  notch.autoTimer=setTimeout(()=>{notch.autoTimer=null;if(state.popover){notch.autoClosePending=true;return;}notch.autoExpanded=false;
    // The list may stay up (kept open, or looked at); a tree only the pop-up opened still closes with it.
    if(state.activityTree&&treeHover.zone!==state.openTree){cancelTreeHover();setTree(null);}
    setNotch(false);},asked?QUESTION_REVEAL_MS:REVEAL_MS);
}
// Reveal only on subagent lifecycle (started, finished, back after finishing) and on new questions;
// messages, turns, token updates and silence never pop the widget. A status flap shorter than
// LIFECYCLE_SETTLE_MS counts as neither a finish nor a return.
const LIFECYCLE_SETTLE_MS=8000;
const newRun=(was,item)=>Boolean(was?.runStartedAt&&item.runStartedAt&&was.runStartedAt!==item.runStartedAt);
function lifecycleStates(current,now=Date.now()) {
  const next=new Map();let changed=false,anyAsked=false;const changedItems=[];
  const baseline=notch.activeKeys===null;
  const keys=new Set([...current.keys(),...notch.workStates.keys()]);
  for(const key of keys){
    const previous=notch.workStates.get(key),item={...(current.get(key)||{...previous,active:false})};
    if(item.active){
      const born=!baseline&&!previous&&item.subagent,back=Boolean(item.subagent&&previous&&!previous.active&&(previous.finished||!previous.wasActive||newRun(previous,item)&&!previous.ended));
      const asked=Boolean(item.waiting&&(!previous?.waiting||previous.questionToken!==item.questionToken));
      item.wasActive=true;item.finished=false;item.ended=false;item.inactiveSince=0;
      if(!baseline&&(born||back||asked)){changed=true;anyAsked=anyAsked||asked;changedItems.push(item);}
    }else{
      item.wasActive=Boolean(previous?.wasActive||previous?.active);item.finished=Boolean(previous?.finished);
      // Silence, a missing row or lost evidence proves nothing: only a recorded ending starts the clock.
      item.inactiveSince=item.ended?(previous&&!previous.active&&previous.inactiveSince||now):0;
      if(item.subagent&&item.wasActive&&!item.finished&&item.inactiveSince&&now-item.inactiveSince>=LIFECYCLE_SETTLE_MS){
        item.finished=true;item.wasActive=false;if(!baseline){changed=true;changedItems.push(item);}
      }
    }
    item.runStartedAt=item.runStartedAt||previous?.runStartedAt||0;
    next.set(key,item);
  }
  return {next,changed,changedItems,asked:anyAsked};
}
function syncCompactNotch(count,items) {
  const fresh=runwayCurrentEvidenceFresh(),current=fresh?new Map(items.map(item=>typeof item==="string"?[item,{key:item,active:true}]:[item.key,item])):new Map();
  const activeKeys=new Set([...current.values()].filter(item=>item.active).map(item=>item.key));
  if(fresh&&notch.quietProviders.size){
    // Chats already running when their provider is shown again are not news.
    for(const item of current.values())if(notch.quietProviders.has(item.provider)&&!notch.workStates.has(item.key)){
      notch.workStates.set(item.key,{...item,wasActive:item.active,finished:false,inactiveSince:0});
      if(item.active)notch.activeKeys?.add(item.key);
    }
    // Nor is a run that ended while its hidden parent made it look like a top-level chat.
    for(const item of current.values()){const was=notch.workStates.get(item.key);if(was&&!was.active&&!item.active&&was.subagent!==item.subagent){was.finished=true;was.wasActive=false;}}
    notch.quietProviders.clear();
  }
  const lifecycle=lifecycleStates(current);
  let newWork=notch.activeKeys===null?activeKeys.size>0:lifecycle.changed;
  const newWorkItems=notch.activeKeys===null?[...current.values()].filter(item=>item.active):lifecycle.changedItems;
  const nextStates=lifecycle.next;
  const previousActive=notch.activeKeys;
  // A chat speaking again after a silence is the same run, not a start.
  const resumed=item=>{const was=notch.workStates.get(item.key);return Boolean(was&&!was.active&&was.wasActive&&!was.finished&&!was.ended&&!newRun(was,item));};
  const started=previousActive===null?[]:[...current.values()].filter(item=>item.active&&!previousActive.has(item.key)&&!resumed(item));
  notch.workStates=nextStates;notch.activeKeys=activeKeys;notch.active=fresh?count:0;if(!fresh)notch.quiet=notch.cold=0;
  if(!fresh){
    if(notch.exitTimer!=null&&!notch.hover&&(heldOpen()||compactHasFocus()))notch.leftWhileHeld=notch.inspecting||notch.manual;
    clearTimeout(notch.inspectTimer);clearTimeout(notch.exitTimer);clearTimeout(notch.autoTimer);clearTimeout(notch.timer);
    notch.inspectTimer=notch.exitTimer=notch.autoTimer=notch.timer=null;notch.autoExpanded=false;notch.autoClosePending=false;
    if(!notch.manual&&!notch.keyboardInspecting&&!state.popover&&!(notch.hover&&!notch.hoverSuppressed))notch.inspecting=false;
    if(!notch.hover&&!compactHasFocus())notch.contentHover=false;
    setNotch(false);return;
  }
  if(newWork&&!notch.active&&!notch.quiet&&!notch.cold)notch.autoExpanded=true;
  // The source still follows any chat that starts, even when that start doesn't reveal the widget.
  if(newWork||started.length)selectSourceForNewWork(newWork?newWorkItems:started);
  if(!notch.active&&!notch.quiet&&!notch.cold){
    if(notch.exitTimer!=null&&!notch.hover&&(heldOpen()||compactHasFocus()))notch.leftWhileHeld=notch.inspecting||notch.manual;
    clearTimeout(notch.inspectTimer);clearTimeout(notch.exitTimer);clearTimeout(notch.autoTimer);clearTimeout(notch.timer);
    notch.inspectTimer=notch.exitTimer=notch.autoTimer=notch.timer=null;notch.autoExpanded=false;notch.autoClosePending=false;
    if(!notch.manual&&!notch.keyboardInspecting&&!state.popover&&!(notch.hover&&!notch.hoverSuppressed))notch.inspecting=false;
    if(!notch.hover&&!compactHasFocus())notch.contentHover=false;
    setNotch(false);return;
  }
  // Quiet chats and chats about to go cold keep the list reachable, but only active ones may open it.
  // What was already running when the page loaded is not an event; only a later one opens its chat's tree.
  const asked=lifecycle.asked,tooSoon=previousActive!==null&&!asked&&!notch.expanded&&notch.autoTimer==null&&Date.now()-notch.revealedAt<REVEAL_GAP_MS;
  if(newWork&&!tooSoon&&previousActive!==null&&(notch.active||notch.autoExpanded))openActivityTree(newWorkItems);
  if(newWork&&!tooSoon&&notch.active){notch.revealedAt=Date.now();expandForNewWork(asked);}else setNotch(false);
}
function syncNotch(count,items=[]) {
  syncCompactNotch(count,items);
}
// Each live card's light circles its edge in CSS. A card keeps its own pace, start and direction, taken from its
// key, so a redraw never changes them and neighbouring cards do not move in step.
function glowStyle(key) {
  let hash=2166136261;for(const char of String(key))hash=Math.imul(hash^char.charCodeAt(0),16777619)>>>0;
  const seconds=3.6+(hash%211)/100,start=((hash>>>8)%1000)/1000*seconds;
  return '--glow-s:'+seconds.toFixed(2)+'s;--glow-d:-'+start.toFixed(2)+'s;--glow-way:'+((hash>>>20)&1?'reverse':'normal');
}
function setupGlowVisibility() {
  const sync=()=>{cls(document.body,'page-hidden',Boolean(document.hidden));syncGlowBeat();};
  document.addEventListener('visibilitychange',sync);sync();
  const widget=$('.widget');
  widget.addEventListener('pointerenter',()=>{glow.inside=true;wakeGlow();});
  widget.addEventListener('pointerleave',()=>{glow.inside=false;wakeGlow();});
  wakeGlow();
}
// The lights cost processor time while they move, so a list left open with nobody at it holds them where they are.
const GLOW_REST_MS=10000,GLOW_BEAT_MS=100,glow={inside:false,timer:null,beat:null};
function wakeGlow(){
  clearTimeout(glow.timer);glow.timer=null;cls(document.body,'glow-resting',false);syncGlowBeat();
  if(!glow.inside)glow.timer=setTimeout(()=>{glow.timer=null;cls(document.body,'glow-resting',true);syncGlowBeat();},GLOW_REST_MS);
}
// CSS decides which lights exist, but keeps them paused. One shared beat moves them all, ten times a second: left to
// run by themselves they redraw the window on every display frame, which was nearly all of the open list's cost.
function moveGlow(ms){
  const drift=document.body.matches(':hover');
  for(const light of document.getAnimations())
    if(light.animationName==='runway-orbit'||(drift&&light.animationName==='compact-edge-drift'))light.currentTime+=ms;
}
function syncGlowBeat(){
  if(!document.getAnimations)return; // no lights to move
  const moving=!document.hidden&&!document.body.classList.contains('glow-resting');
  if(moving===(glow.beat!==null))return;
  if(!moving){clearInterval(glow.beat);glow.beat=null;return;}
  const start=performance.now();let done=0;
  glow.beat=setInterval(()=>{
    const beats=Math.floor((performance.now()-start)/GLOW_BEAT_MS),due=beats-done;done=beats;
    if(due>0)moveGlow(Math.min(due,10)*GLOW_BEAT_MS);
  },GLOW_BEAT_MS);
}
// One agent tree is open at a time. It follows the pointer after a short rest, keyboard focus at once, a tap on
// touch, and the chat behind an activity pop-up. Timers run only while a hover is waiting to take effect.
const TREE_DELAY_MS=200;
const treeHover={last:null,client:null,zone:null,target:null,left:0,timer:null,leaveTimer:null,focus:null};
const treeOpen=key=>state.openTree===key||parseQuery(state.query).active;
const treeKeyAt=el=>{const chat=el?.closest?.('#chat-list>.chat');return chat?.classList.contains('has-agents')?chat.dataset.key:null;};
const treeUnderPointer=()=>treeHover.client?treeKeyAt(document.elementFromPoint?.(treeHover.client.x,treeHover.client.y)):null;
// An open question or a keyboard-focused control inside a tree holds it.
function treeHeld() {
  if(state.popover?.dataset?.action==='runway-question')return true;
  const focused=document.activeElement;
  return Boolean(focused?.matches?.(':focus-visible')&&treeKeyAt(focused)&&treeKeyAt(focused)===state.openTree);
}
function cancelTreeHover() {
  clearTimeout(treeHover.timer);clearTimeout(treeHover.leaveTimer);
  treeHover.timer=treeHover.leaveTimer=treeHover.target=null;treeHover.left=0;
}
function setTree(key,{activity=false}={}) {
  state.activityTree=Boolean(key)&&activity;
  if(state.openTree===key)return;
  state.openTree=key;
  for(const root of [...($('#chat-list')?.children||[])]){
    if(!root.classList?.contains('has-agents'))continue;
    const open=treeOpen(root.dataset.key);
    if(root.classList.contains('is-folded')!==open)continue;
    root.classList.toggle('is-folded',!open);
    root.querySelector('.row .runway-fold')?.setAttribute('aria-expanded',String(open));
    slideTray(root,open);
  }
}
// The tray slides over a few hundred milliseconds; size the window for where it will end up.
function slideTray(root,opening) {
  clearTimeout(root._slideTimer);root._unfolding=root._folding=false;
  if(!reducedMotion()){
    root._unfolding=opening;root._folding=!opening;
    root._slideTimer=setTimeout(()=>{root._unfolding=root._folding=false;scheduleNotchSize();},420);
  }
  scheduleNotchSize();
}
// The pointer really moved into this zone: a chat with agents, or null for anywhere else.
function moveTreeHover(zone) {
  treeHover.zone=zone;
  if(zone===state.openTree){cancelTreeHover();state.activityTree=false;return;}
  if(treeHover.timer!==null&&treeHover.target===zone)return;
  const now=performance.now();
  if(state.openTree&&!treeHover.left)treeHover.left=now;
  clearTimeout(treeHover.timer);treeHover.target=zone;
  treeHover.timer=setTimeout(()=>{
    const target=treeHover.target;cancelTreeHover();
    if(treeHeld())return;
    // The list may have moved under a still pointer since: what it brought there was not pointed at.
    const under=treeUnderPointer();
    if(target){if(under===target)setTree(target);}else if(under!==state.openTree)setTree(null);
  },TREE_DELAY_MS);
  // Passing over other chats does not keep the open tree: it closes once the pointer has been away that long.
  if(treeHover.left&&now>treeHover.left&&treeHover.leaveTimer===null)treeHover.leaveTimer=setTimeout(()=>{
    treeHover.leaveTimer=null;treeHover.left=0;
    if(!treeHeld()&&treeUnderPointer()!==state.openTree)setTree(null);
  },treeHover.left+TREE_DELAY_MS-now);
}
function setupRunwayTrees(widget) {
  // Screen coordinates tell a moving pointer from a list or window that moved under a still one.
  const moved=event=>{
    const point=event.screenX+','+event.screenY;
    if(event.pointerType==='touch'||point===treeHover.last)return false;
    treeHover.last=point;return true;
  };
  widget.addEventListener('pointermove',event=>{
    if(!moved(event)||notch.mode!=='inspect')return;
    treeHover.client={x:event.clientX,y:event.clientY};moveTreeHover(treeKeyAt(event.target));
  },{passive:true});
  widget.addEventListener('pointerleave',event=>{if(!moved(event))return;treeHover.client=null;moveTreeHover(null);});
  widget.addEventListener('focusin',event=>{
    if(!event.target?.matches?.(':focus-visible')||!event.target.closest?.('#chat-list>.chat'))return;
    treeHover.focus=treeKeyAt(event.target);cancelTreeHover();setTree(treeHover.focus);
  });
  widget.addEventListener('focusout',event=>{
    const key=treeHover.focus,next=event.relatedTarget;
    // A window losing focus keeps the control focused: nothing was left.
    if(!key||treeKeyAt(next)===key||(!next&&document.activeElement===event.target))return;
    treeHover.focus=null;
    if(state.openTree===key&&state.popover?.dataset?.action!=='runway-question')setTree(null);
  });
}
// The pop-up opens the tree of the chat that caused it, picked in the order the source switch uses, and
// closes the others. A tree being looked at is not taken away.
function openActivityTree(items) {
  if(treeHeld()||(state.openTree&&treeHover.zone===state.openTree))return;
  const shown=state.snapshot?sourceNames(state.snapshot):SOURCES;
  const first=(items||[]).filter(item=>shown.includes(item.provider)).sort((a,b)=>Number(Boolean(b.waiting))-Number(Boolean(a.waiting))||(b.activityAt||0)-(a.activityAt||0))[0];
  if(!first)return;
  cancelTreeHover();setTree(first.agents?first.root:null,{activity:true});
}
function setupNotch() {
  setupRunwayTreeScrollSync();
  const widget=$('.widget');
  setupGlowVisibility();
  setupRunwayTrees(widget);
  const pointerPoint=event=>Number.isFinite(event.screenX)&&Number.isFinite(event.screenY)?{x:event.screenX,y:event.screenY}:{x:event.clientX,y:event.clientY};
  const inHeader=event=>{
    if(event.target?.closest?.('.titlebar'))return true;
    const rect=$('.titlebar')?.getBoundingClientRect?.();
    return Boolean(rect&&event.clientX>=rect.left&&event.clientX<=rect.right&&event.clientY>=rect.top&&event.clientY<=rect.bottom);
  };
  const scheduleInspect=()=>{if(notch.inspectTimer!=null||!state.runwaySnapshotPainted)return;notch.inspectTimer=setTimeout(()=>{notch.inspectTimer=null;if(notch.pressed){scheduleInspect();return;}if(notch.hover&&!notch.hoverSuppressed&&state.runwaySnapshotPainted){notch.inspecting=true;setNotch(true);}},60);};
  const leave=()=>{clearTimeout(notch.exitTimer);notch.exitTimer=setTimeout(()=>{
    notch.exitTimer=null;notch.leftWhileHeld=!notch.hover&&(notch.inspecting||notch.manual);
    if(!notch.hover&&!compactHasFocus()&&!notch.keyboardInspecting&&!heldOpen()){const wasInspecting=notch.inspecting||notch.manual;notch.inspecting=false;notch.manual=false;notch.leftWhileHeld=false;if(wasInspecting){notch.revealedAt=Date.now();clearTimeout(notch.autoTimer);notch.autoTimer=null;notch.autoExpanded=false;}}
    setNotch(false);
  },110);};
  // The browser can miss the pointer leaving a window that is changing size, which would hold the list open.
  // While a mouse is believed to be here, ask Windows; two answers in a row that it is not count as leaving.
  const watchPointer=event=>{
    clearTimeout(notch.pointerTimer);notch.pointerTimer=null;
    if(event.pointerType!=='mouse'||typeof window.pywebview?.api?.pointer_over!=='function')return;
    let away=0;
    const check=async()=>{
      let over=null;
      try{over=await waitForBridge(window.pywebview.api.pointer_over(),2000,"Pointer check timed out.");}catch{}
      if(notch.pointerTimer!==timer)return;
      away=over===false&&!notch.pressed?away+1:0;
      if(away>=2){notch.pointerTimer=null;widget.dispatchEvent(new Event('pointerleave'));return;}
      timer=notch.pointerTimer=setTimeout(check,400);
    };
    let timer=notch.pointerTimer=setTimeout(check,400);
  };
  widget.addEventListener('pointerenter',watchPointer);
  widget.addEventListener('pointerleave',()=>{clearTimeout(notch.pointerTimer);notch.pointerTimer=null;});
  // The window opening by itself under a resting pointer reports an entry too; only a real move then counts as looking.
  widget.addEventListener('pointerenter',event=>{const point=pointerPoint(event),deliberateEntry=notch.globalPointerX!=null&&notch.globalPointerY!=null&&Math.hypot(point.x-notch.globalPointerX,point.y-notch.globalPointerY)>=4;notch.hover=true;notch.leftWhileHeld=false;notch.restY=event.clientY;notch.contentHover=!inHeader(event);notch.pointerX=point.x;notch.pointerY=point.y;clearTimeout(notch.exitTimer);notch.exitTimer=null;clearTimeout(notch.timer);if(!notch.hoverSuppressed&&deliberateEntry&&!notch.autoExpanded)scheduleInspect();setNotch(false);});
  widget.addEventListener('pointermove',event=>{
    // Back after a leave only Windows noticed: the browser never saw it, so it reports no entry.
    if(!notch.hover&&event.pointerType==='mouse'){notch.hover=true;notch.leftWhileHeld=false;clearTimeout(notch.exitTimer);notch.exitTimer=null;glow.inside=true;wakeGlow();watchPointer(event);}
    const point=pointerPoint(event),moved=notch.pointerX!=null&&Math.hypot(point.x-notch.pointerX,point.y-notch.pointerY)>=4;
    if(moved||notch.inspecting){notch.pointerX=point.x;notch.pointerY=point.y;}
    notch.restY=event.clientY;notch.contentHover=notch.hover&&!inHeader(event);
    if(moved&&!notch.keyboardInspecting&&!notch.inspecting&&!notch.hoverSuppressed)scheduleInspect();
    setNotch(false);
  });
  widget.addEventListener('pointerleave',()=>{notch.hover=false;notch.restY=null;notch.hoverSuppressed=false;notch.contentHover=false;clearTimeout(notch.inspectTimer);notch.inspectTimer=null;leave();});
  widget.addEventListener('focusin',()=>{clearTimeout(notch.exitTimer);notch.exitTimer=null;setNotch(false);});
  widget.addEventListener('focusout',event=>{if(event.relatedTarget&&widget.contains?.(event.relatedTarget))return;leave();});
  const closeInspection=()=>{closeResetPanel({updateNotch:false});state.parkedQuestion=null;notch.keyboardInspecting=false;notch.inspecting=false;notch.manual=false;notch.contentHover=false;clearTimeout(notch.inspectTimer);clearTimeout(notch.autoTimer);clearTimeout(notch.exitTimer);clearTimeout(notch.timer);notch.inspectTimer=notch.autoTimer=notch.exitTimer=notch.timer=null;notch.autoExpanded=false;notch.autoClosePending=false;notch.hoverSuppressed=notch.hover;if(compactHasFocus())document.activeElement?.blur?.();if(!state.popover)setNotch(false);};
  document.addEventListener('pointerdown',()=>{compactInputModality='pointer';},true);document.addEventListener('keydown',()=>{compactInputModality='keyboard';},true);
  document.addEventListener('pointermove',event=>{const point=pointerPoint(event);notch.globalPointerX=point.x;notch.globalPointerY=point.y;},true);
  window.tokenTrackerInspect=()=>{if(!state.runwaySnapshotPainted)return false;notch.keyboardInspecting=true;notch.manual=true;notch.inspecting=true;clearTimeout(notch.exitTimer);setNotch(true);if(widget&&!widget.hasAttribute?.('tabindex'))widget.setAttribute?.('tabindex','-1');widget?.focus?.({preventScroll:true});return true;};
  window.tokenTrackerCloseInspection=closeInspection;
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!state.popover&&!state.searchOpen&&!resetPanel.open){closeInspection();}});
  window.addEventListener('pywebviewready',()=>{notch.sent=null;compactBridge.appliedSignature=null;compactBridge.pending=null;void syncKeepOpen();void syncWidgetLock().then(()=>syncMonitors());});
  if(window.pywebview?.api?.get_widget_lock)void syncWidgetLock().then(()=>syncMonitors());
  $('#window-recenter')?.addEventListener('click',()=>{void recenterWidget();});
  updateRecenterButton();updateKeepOpenButton();void syncKeepOpen();
  syncMonitors();
  setInterval(syncMonitors,10000);
  setNotch(false);
}
// On Windows the page keeps one fixed size, wider than any mode, and the window only uncovers it.
// The host says which size the window is heading for; until it does, the page fills the window as usual.
const pageBox={fixed:false,width:0,height:0,physical:null,ratio:1,timer:null,leaveTimer:null,leaveUntil:0};
const DASHBOARD_ZOOM=1.12,DASHBOARD_HEADER=40;
window.tokenTrackerPageBox=(width,height,ms)=>{
  const ratio=Number(window.devicePixelRatio)||1,root=document.documentElement,set=(name,value)=>root?.style?.setProperty?.(name,value);
  if(!(width>0&&height>0)||!root)return;
  pageBox.physical=[width,height];pageBox.ratio=ratio;pageBox.width=width/ratio;pageBox.height=height/ratio;
  set('--page-ms',Math.max(0,Number(ms)||0)+'ms');set('--page-w',pageBox.width+'px');set('--page-h',pageBox.height+'px');
  if(dashboardState.open){
    set('--dash-w',pageBox.width+'px');set('--dash-h',pageBox.height+'px');set('--dash-zoom',pageBox.width>=800?DASHBOARD_ZOOM:1);
  }
  if(!pageBox.fixed){
    pageBox.fixed=true;root.classList?.add?.('fixed-page');
    // A width measured from the page, or about to be, was the window's only until now.
    clearInspectLayoutTimer();correctedInspectWidths.clear();
    writeInspectLayoutWidth(predictedInspectLayoutWidth(monitorState.current)??INSPECT_FALLBACK_WIDTH);
  }
  if(notch.mode==='inspect'&&pageBox.width>400&&Math.abs(pageBox.width-INSPECT_WIDTH_INSET-inspectLayoutWidth)>1){
    correctedInspectWidths.set(inspectWidthCacheKey,pageBox.width-INSPECT_WIDTH_INSET);writeInspectLayoutWidth(pageBox.width-INSPECT_WIDTH_INSET);
  }
  clearTimeout(pageBox.timer);pageBox.timer=setTimeout(()=>{if(notch.mode==='inspect')scheduleNotchSize();},(Number(ms)||0)+30);
};
// Moving to a monitor with other scaling changes the ratio after the size was sent: convert the same size again.
window.addEventListener?.('resize',()=>{if(pageBox.physical&&(Number(window.devicePixelRatio)||1)!==pageBox.ratio)window.tokenTrackerPageBox(...pageBox.physical,0);});
// Coordinates of the visible part of the page: position:fixed children are placed inside it.
function pageView(){
  const rect=pageBox.fixed?$('.widget')?.getBoundingClientRect?.():null;
  return rect?{left:rect.left,top:rect.top,width:rect.width,height:rect.height}:{left:0,top:0,width:window.innerWidth,height:window.innerHeight};
}
window.tokenTrackerPageView=pageView;
const INSPECT_TARGET_WIDTH=540,INSPECT_WIDTH_INSET=4,INSPECT_FALLBACK_WIDTH=INSPECT_TARGET_WIDTH-INSPECT_WIDTH_INSET;
let monitorState={known:false,pending:false,error:false,monitors:[],selected:null,current:null,signature:null};
let monitorRequestGeneration=0,monitorSelectionGeneration=0,monitorSelectionPending=false;
let inspectMonitorSignature='fallback',inspectLayoutWidth=INSPECT_FALLBACK_WIDTH,inspectLayoutGeneration=0;
let inspectCssScaleSignature=null,inspectWidthCacheKey='',inspectWidthCorrectionUsed=false,inspectLayoutTimer=null;
let inspectExpectedSignature=null,inspectRequestGeneration=0,inspectResizeGeneration=0,inspectRequestResizeGeneration=-1;
const correctedInspectWidths=new Map();
function monitorSignature(monitor){
  if(!monitor||typeof monitor.id!=='string'||!monitor.id)return null;
  const scale=typeof monitor.scale==='number'?monitor.scale:Number(monitor.scale),area=monitor.workArea;
  if(!Number.isFinite(scale)||scale<=0||!area)return null;
  const values=[area.x,area.y,area.width,area.height].map(value=>typeof value==='number'?value:Number(value));
  if(values.some(value=>!Number.isFinite(value))||values[2]<=0||values[3]<=0)return null;
  return JSON.stringify([monitor.id,scale,...values]);
}
function predictedInspectLayoutWidth(monitor){
  const signature=monitorSignature(monitor);if(!signature)return null;
  const scale=Number(monitor.scale),workWidth=Number(monitor.workArea.width);
  const physicalWidth=Math.min(Math.round(INSPECT_TARGET_WIDTH*scale),workWidth);
  const width=physicalWidth/scale-INSPECT_WIDTH_INSET;
  return Number.isFinite(width)&&width>0?width:null;
}
function writeInspectLayoutWidth(width){
  if(typeof width!=='number'||!Number.isFinite(width)||width<=0)return false;
  const normalized=Math.max(1,width),changed=Math.abs(normalized-inspectLayoutWidth)>0.01;
  inspectLayoutWidth=normalized;
  document.documentElement?.style?.setProperty?.('--runway-inspect-layout-width',normalized+'px');
  document.documentElement?.style?.setProperty?.('--runway-inspect-clock-axis',(normalized/2)+'px');
  return changed;
}
function cssScaleSignature(){
  const positive=value=>typeof value==='number'&&Number.isFinite(value)&&value>0?value:null;
  return JSON.stringify([positive(window.devicePixelRatio),positive(window.visualViewport?.scale)]);
}
function clearInspectLayoutTimer(){clearTimeout(inspectLayoutTimer);inspectLayoutTimer=null;}
function invalidateInspectBridgeRequest(){
  inspectExpectedSignature=null;inspectRequestGeneration++;inspectRequestResizeGeneration=-1;
  compactBridge.appliedSignature=null;notch.sent=null;
}
function refreshInspectCssScale(){
  const next=cssScaleSignature();
  if(inspectCssScaleSignature===null){inspectCssScaleSignature=next;inspectWidthCacheKey=JSON.stringify([inspectMonitorSignature,next]);return false;}
  if(next===inspectCssScaleSignature)return false;
  inspectCssScaleSignature=next;inspectWidthCacheKey=JSON.stringify([inspectMonitorSignature,next]);
  correctedInspectWidths.clear();inspectLayoutGeneration++;inspectWidthCorrectionUsed=false;clearInspectLayoutTimer();invalidateInspectBridgeRequest();
  return true;
}
function noteInspectViewportResize(){
  if(notch.mode!=='inspect')return;
  inspectResizeGeneration++;clearInspectLayoutTimer();
}
function noteInspectRequest(signature){
  if(notch.mode!=='inspect')return null;
  if(inspectExpectedSignature!==signature||inspectRequestResizeGeneration!==inspectResizeGeneration){
    inspectExpectedSignature=signature;inspectRequestResizeGeneration=inspectResizeGeneration;inspectRequestGeneration++;clearInspectLayoutTimer();
  }
  return inspectRequestGeneration;
}
function cancelInspectLayoutReconcile(){
  clearInspectLayoutTimer();inspectLayoutGeneration++;inspectResizeGeneration++;invalidateInspectBridgeRequest();
}
function applyInspectLayoutWidth(monitor){
  const cssScaleChanged=refreshInspectCssScale(),signature=monitorSignature(monitor),key=signature||'fallback';
  const monitorChanged=key!==inspectMonitorSignature;
  if(monitorChanged){
    inspectMonitorSignature=key;inspectLayoutGeneration++;inspectWidthCorrectionUsed=false;clearInspectLayoutTimer();invalidateInspectBridgeRequest();
  }
  const cacheKey=JSON.stringify([inspectMonitorSignature,inspectCssScaleSignature]);
  if(cacheKey!==inspectWidthCacheKey){inspectWidthCacheKey=cacheKey;inspectLayoutGeneration++;inspectWidthCorrectionUsed=false;clearInspectLayoutTimer();}
  const predicted=predictedInspectLayoutWidth(monitor),target=correctedInspectWidths.get(cacheKey)??predicted??INSPECT_FALLBACK_WIDTH;
  const changed=writeInspectLayoutWidth(target);
  if((changed||monitorChanged||cssScaleChanged)&&notch.mode==='inspect')scheduleNotchSize();
  return changed;
}
function armInspectLayoutReconcile(signature){
  if(pageBox.fixed||notch.mode!=='inspect'||signature!==inspectExpectedSignature
      ||inspectRequestResizeGeneration!==inspectResizeGeneration||compactBridge.busy||compactBridge.pending
      ||compactBridge.inFlightSignature||compactBridge.appliedSignature!==signature||inspectWidthCorrectionUsed)return;
  clearInspectLayoutTimer();
  const generation=inspectLayoutGeneration,request=inspectRequestGeneration,resize=inspectResizeGeneration,
    monitor=inspectMonitorSignature,scale=inspectCssScaleSignature,cacheKey=inspectWidthCacheKey;
  inspectLayoutTimer=setTimeout(()=>{
    inspectLayoutTimer=null;
    if(notch.mode!=='inspect'||generation!==inspectLayoutGeneration||request!==inspectRequestGeneration
        ||resize!==inspectResizeGeneration||monitor!==inspectMonitorSignature||scale!==inspectCssScaleSignature
        ||cacheKey!==inspectWidthCacheKey||signature!==inspectExpectedSignature||compactBridge.appliedSignature!==signature
        ||compactBridge.busy||compactBridge.pending||compactBridge.inFlightSignature||inspectWidthCorrectionUsed)return;
    if(cssScaleSignature()!==inspectCssScaleSignature){refreshInspectCssScale();scheduleNotchSize();return;}
    const viewport=Number(document.documentElement?.clientWidth)||Number(window.innerWidth);
    if(!Number.isFinite(viewport)||viewport<=0)return;
    const settledWidth=Math.max(1,viewport-INSPECT_WIDTH_INSET);
    if(Math.abs(settledWidth-inspectLayoutWidth)<=1)return;
    inspectWidthCorrectionUsed=true;correctedInspectWidths.set(cacheKey,settledWidth);
    writeInspectLayoutWidth(settledWidth);
    scheduleNotchSize();
  },180);
}
function applyMonitorResult(result,requestGeneration,selectionGeneration=monitorSelectionGeneration){
  if(requestGeneration!==monitorRequestGeneration||selectionGeneration!==monitorSelectionGeneration)return false;
  const monitors=Array.isArray(result)?result:Array.isArray(result?.monitors)?result.monitors:null;
  if(!monitors||!monitors.every(m=>m&&typeof m==='object'&&typeof m.id==='string'&&m.id.trim())){
    monitorState={...monitorState,known:false,pending:false,error:true};return false;
  }
  const selectedId=Array.isArray(result)?null:result?.selected??result?.selectedId??null;
  const current=monitors.find(m=>m.id===selectedId||m.selected)||monitors[0]||null;
  monitorState={known:true,pending:false,error:false,monitors,selected:current?.id??selectedId,current,signature:monitorSignature(current)};
  applyInspectLayoutWidth(current);
  return true;
}
function setupWindowDrag() {
  let gesture=null,queue=Promise.resolve();
  const start=current=>{
    const api=window.pywebview.api;current.started=true;
    const operation=queue.then(async()=>{
      const result=await waitForBridge(api.begin_drag('compact-v1'),5000,"Widget drag could not start.");
      if(!result||result.accepted!==true||!Number.isSafeInteger(result.generation))return false;
      if(!current.ended)await waitForBridge(current.released,10000,"Widget drag timed out.");
      await waitForBridge(api.end_drag(result.generation,current.commit),5000,"Widget drag could not finish.");return true;
    });
    queue=operation.catch(()=>false);
  };
  // The host moves the window at 3 physical pixels, so the page calls it a drag from the same distance.
  const travelled=(current,event)=>Math.max(Math.abs(event.screenX-current.x),Math.abs(event.screenY-current.y))*(window.devicePixelRatio||1)/(monitorState.current?.uiScale||1)>=3;
  const end=commit=>{
    const current=gesture;if(!current)return;
    gesture=null;notch.pressed=false;current.commit=commit;current.ended=true;current.release();
  };
  // A drag that ends over a button must not also press it.
  const swallowClick=()=>{
    const swallow=event=>{event.preventDefault();event.stopImmediatePropagation();};
    window.addEventListener('click',swallow,true);setTimeout(()=>window.removeEventListener('click',swallow,true),0);
  };
  document.addEventListener('mousedown',event=>{
    if(!widgetLock.known||widgetLock.locked||event.button!==0||gesture||!event.target?.closest?.('.compact-toolbar.pywebview-drag-region,.compact-summary.pywebview-drag-region')||event.target.closest('input,textarea,select,[contenteditable="true"],#track-claude'))return;
    const api=window.pywebview?.api;
    if(typeof api?.begin_drag!=='function'||typeof api?.end_drag!=='function')return;
    let release;
    const current={x:event.screenX,y:event.screenY,moved:false,started:false,ended:false,commit:false,released:new Promise(resolve=>{release=resolve;})};current.release=release;gesture=current;notch.pressed=true;
    // Bare bar: the host holds the window at once. On a button, wait for movement so a click stays a click.
    if(!event.target.closest('button,a,[role="button"],[data-action]'))start(current);
  },true);
  window.addEventListener('mousemove',event=>{
    if(!gesture)return;
    // The release never reached the page. A window already dragged stays where it was put.
    if(!(event.buttons&1)){end(gesture.moved);return;}
    if(gesture.moved||!travelled(gesture,event))return;
    gesture.moved=true;if(!gesture.started)start(gesture);
  },true);
  const release=event=>{
    if(!gesture||(event?.type==='mouseup'&&event.button!==0))return;
    const up=event?.type==='mouseup';
    if(up&&(gesture.moved||travelled(gesture,event)))swallowClick();
    end(up);
  };
  document.addEventListener('mouseup',release,true);window.addEventListener('mouseup',release,true);
  document.addEventListener('pointercancel',release,true);
  // Only the window losing focus ends a drag; an element's blur passes through this capture listener too.
  window.addEventListener('blur',event=>{if(!event.target||event.target===window)release(event);},true);
}
async function syncMonitors() {
  const requestGeneration=++monitorRequestGeneration,selectionGeneration=monitorSelectionGeneration;
  monitorState={...monitorState,pending:true,error:false};
  try {
    const result=await waitForBridge(window.pywebview?.api?.get_monitors?.(),10000,"Monitor status timed out.");
    if(requestGeneration!==monitorRequestGeneration||selectionGeneration!==monitorSelectionGeneration||monitorSelectionPending)return false;
    const applied=applyMonitorResult(result,requestGeneration,selectionGeneration);
    if(!applied&&requestGeneration===monitorRequestGeneration){monitorState={...monitorState,known:false,pending:false,error:true};}
    return applied;
  }catch{
    if(requestGeneration===monitorRequestGeneration&&selectionGeneration===monitorSelectionGeneration){monitorState={...monitorState,known:false,pending:false,error:true};}
    return false;
  }
}
async function selectMonitor(id){
  if(!monitorState.known||monitorState.pending||!widgetLock.known||widgetLock.pending||widgetLock.locked||monitorSelectionPending||monitorState.monitors.length<2)return;
  const next=monitorState.monitors.find(m=>m.id===id);if(!next||next.id===monitorState.selected)return;
  const selectionGeneration=++monitorSelectionGeneration;monitorSelectionPending=true;monitorRequestGeneration++;
  try{
    const result=await waitForBridge(window.pywebview?.api?.select_monitor?.(next.id),10000,"Monitor selection timed out.");
    if(selectionGeneration!==monitorSelectionGeneration)return;
    monitorSelectionPending=false;
    if(result){const requestGeneration=++monitorRequestGeneration;if(!applyMonitorResult(result,requestGeneration,selectionGeneration))void syncMonitors();}
    else await syncMonitors();
    return result;
  }catch{
    if(selectionGeneration===monitorSelectionGeneration){monitorSelectionPending=false;void syncMonitors();}
  }
}
const safeNumber = value => value == null || value === "" || typeof value === "boolean" ? null : Number.isFinite(Number(value)) ? Number(value) : null;
const fmt = value => safeNumber(value) == null ? "—" : compact.format(Number(value));
const money = value => { const n=safeNumber(value); return n==null ? "—" : "$"+(n>=1000 ? compact.format(n) : n.toFixed(2)); };
const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
const stamp = value => typeof value==="number" ? (value<1e12?value*1000:value) : Number.isFinite(Date.parse(value)) ? Date.parse(value) : 0;
const keyOf = chat => chat.provider + ":" + chat.id;
const treeParentKey = chat => Object.prototype.hasOwnProperty.call(chat||{},"treeParentKey") ? (typeof chat.treeParentKey==="string"&&chat.treeParentKey?chat.treeParentKey:null) : chat?.parentId!=null ? chat.provider+":"+chat.parentId : null;
const hasTreeParent = chat => Boolean(treeParentKey(chat));
const pad2 = n => String(n).padStart(2,"0");
const localISODate = () => { const date=new Date(); return date.getFullYear()+"-"+pad2(date.getMonth()+1)+"-"+pad2(date.getDate()); };
const clock = ms => new Date(ms).toLocaleTimeString("en-US",{hour:"numeric",minute:"2-digit",hour12:true}).toLowerCase();
const mmss = seconds => { const s=Math.max(0,Math.floor(seconds)); return Math.floor(s/60)+":"+pad2(s%60); };
// Dashboard reset countdown: "5d 19h", "3h 02m", "42m", then m:ss in the last 10 minutes.
function countdown(seconds) {
  const s=Math.max(0,Math.floor(seconds));
  if(s>=86400)return Math.floor(s/86400)+"d "+pad2(Math.floor(s%86400/3600))+"h";
  if(s>=3600)return Math.floor(s/3600)+"h "+pad2(Math.floor(s%3600/60))+"m";
  if(s>=600)return Math.floor(s/60)+"m";
  return mmss(s);
}
// Widget quota countdowns and row timers share one coarse, non-ticking format: "<1m", "4m", "1h 04m", "2d 3h".
function quotaCountdown(seconds) {
  const s=Math.max(0,Math.floor(seconds));
  if(s<60)return "<1m";
  if(s<3600)return Math.floor(s/60)+"m";
  if(s<86400)return Math.floor(s/3600)+"h "+pad2(Math.floor(s%3600/60))+"m";
  return Math.floor(s/86400)+"d "+Math.floor(s%86400/3600)+"h";
}
const elapsedDuration=seconds=>quotaCountdown(seconds);
const runSpan = elapsedDuration;
function ageShort(ms) {
  if(!ms)return "—";
  const m=Math.max(0,Math.floor((Date.now()-ms)/60000));
  return m<1?"now":m<60?m+"m":m<1440?Math.floor(m/60)+"h":Math.floor(m/1440)+"d";
}
function quotaAgeLabel(ms) {
  const minutes=Math.max(0,Math.floor((Date.now()-ms)/60000));
  if(minutes<60)return minutes+"m";
  const hours=Math.floor(minutes/60),remaining=minutes%60;
  if(hours<24)return remaining?hours+"h "+remaining+"m":hours+"h";
  const days=Math.floor(hours/24),remainingHours=hours%24;
  return remainingHours?days+"d "+remainingHours+"h":days+"d";
}
function dayWord(ms, alwaysDate=false) {
  const today=new Date();today.setHours(0,0,0,0);
  const d=new Date(ms),start=new Date(d);start.setHours(0,0,0,0);
  const days=Math.round((start-today)/864e5);
  if(!alwaysDate&&days===0)return "Today";
  if(!alwaysDate&&days===1)return "Tomorrow";
  return ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"][d.getDay()]+" "+d.getDate()+" "+["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][d.getMonth()];
}
// `code` spans in questions render mono.
const richText = text => esc(text).replace(/`([^`]+)`/g,'<code>$1</code>');

/* ---------- glyphs (12px, currentColor, 1.25 stroke) ---------- */
const svg = (body, cls="ic", box=12) => '<svg class="'+cls+'" viewBox="0 0 '+box+' '+box+'" aria-hidden="true">'+body+'</svg>';
const ICON = {
  branch: svg('<circle cx="3.5" cy="2.6" r="1.35"/><circle cx="3.5" cy="9.4" r="1.35"/><circle cx="8.8" cy="3.6" r="1.35"/><path d="M3.5 3.95v4.1M8.8 4.95c0 2.3-5.3 1.6-5.3 3.1"/>',"ic ic-branch"),
  copy: svg('<rect x="4" y="4" width="6.5" height="6.5" rx="1.25"/><path d="M8 4V2.75C8 2.06 7.44 1.5 6.75 1.5h-4c-.69 0-1.25.56-1.25 1.25v4c0 .69.56 1.25 1.25 1.25H4"/>',"ic ic-copy"),
  check: svg('<path d="m2.5 6.3 2.3 2.2 4.7-5"/>',"ic ic-check"),
  close: svg('<path d="m3 3 6 6M9 3 3 9"/>'),
  message: svg('<path d="M2 2h8v6H5l-3 2Z"/><path d="M4 4h4M4 6h2"/>',"ic ic-message"),
  open: svg('<path d="M6.5 2.5h3v3M9.5 2.5 5.5 6.5M8.5 7v2a1 1 0 0 1-1 1h-4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h2"/>',"ic ic-open"),
  chevron: svg('<path d="m4.5 2.8 3.2 3.2-3.2 3.2"/>',"ic ic-chev"),
  clock: svg('<circle cx="6" cy="6" r="4.5"/><path d="M6 3.6V6l1.7 1.1"/>',"ic ic-clock"),
  pin: svg('<path d="M4.5 1.8h3M5 1.8v3L3.2 6.8h5.6L7 4.8v-3M6 6.8v3.4"/>'),
};
/* ---------- status semantics ---------- */
function normalizeStatus(value) {
  const status=String(value || "unknown").toLowerCase().replace(/[ _]+/g,"-");
  if(["active","working","in-progress"].includes(status))return "running";
  if(["waiting","blocked","needs-answer","needs-input"].includes(status))return "needs-input";
  if(["error","errored"].includes(status))return "failed";
  if(["completed","done","inactive"].includes(status))return "idle";
  return ["running","compacting","quiet","needs-input","failed","idle"].includes(status) ? status : "unknown";
}
const statusRank = status => ({"needs-input":0,failed:1,running:2,compacting:2,quiet:2,idle:3,unknown:4})[status] ?? 4;
// Resume command per provider. Claude offers one only for a resumable CLI session; never a Codex command.
function resumeCommand(chat) {
  if(chat?.provider==="Claude"){
    if(chat.resumable!==true)return "";
    const id=typeof chat.sessionId==="string"&&chat.sessionId?chat.sessionId:String(chat.id||"");
    const match=/^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?::[A-Za-z0-9_-]+)?$/i.exec(id);
    return match?"claude --resume "+match[1]:"";
  }
  return "codex resume "+chat.id;
}
const isCodexChat = chat => chat?.provider==="Codex";
// Read-only choice list for sources that cannot be answered through Codex.
function plainOptionsHTML(options) {
  const opts=Array.isArray(options)?options:[];
  return opts.length?'<ol class="q-plain">'+opts.map(text=>'<li>'+esc(text)+'</li>').join('')+'</ol>':'';
}
// Choices can be copied/opened, or queued as a normal Codex message for the next turn.
// Queueing does not resolve the pending structured question.
function optionsHTML(options, thread) {
  const opts=Array.isArray(options)?options:[];
  const t=thread?' data-thread="'+esc(thread)+'"':'';
  return '<div class="q-opts">'+(opts.length?'<span class="q-action-note">Open Codex to answer · queue is a later message</span>':'')+opts.map((text,i)=>'<div class="q-choice"><button class="q-opt" data-action="answer" data-answer="'+esc(text)+'"'+t+' aria-label="Open Codex to answer: '+esc(text)+'" aria-description="Then select the choice in its question prompt; it is also copied"><b>'+(i+1)+'</b><span>Open in Codex</span> · '+esc(text)+ICON.check+'</button><button class="q-open q-queue" data-action="queue-answer" data-answer="'+esc(text)+'"'+t+' aria-description="Queue this as a message for the next turn. It will not answer the pending question."><span>Queue to chat</span></button></div>').join("")+
    (thread?'<button class="q-open" data-action="open"'+t+'>'+ICON.open+'<span>'+(opts.length?"Open":"Answer in Codex")+'</span>'+ICON.check+'</button>':'')+'</div>';
}
const QUESTION_STALE_MS=24*60*60*1000;
const isAsking = chat => (!chat.pendingQuestionExpired&&!(stamp(chat.pendingQuestionAt)&&Date.now()-stamp(chat.pendingQuestionAt)>=QUESTION_STALE_MS))&&(Boolean(chat.pendingQuestion)||normalizeStatus(chat.status)==="needs-input");
// A failure is only actionable while it is recent (30 min).
const recentFail = chat => chat.status==="failed"&&Date.now()-stamp(chat.updatedAt)<FAIL_WINDOW_MS;
const agentLive = chat => chat.status==="running"||chat.status==="compacting"||chat.status==="quiet"||isAsking(chat);
const runwayTerminated = chat => Boolean(chat.deleted||chat.isDeleted)||[chat.stateDetail,chat.sourceStatus].some(value=>/^(?:completed|finished|stopped|interrupted|deleted|expired)$/i.test(String(value||'')));
const runwayWaiting = chat => !chat.telemetryUnavailable&&!runwayTerminated(chat)&&isAsking(chat);
function runwayExecutionView(chat) {
  if(runwayWaiting(chat)||runwayTerminated(chat)||chat.telemetryUnavailable||stamp(chat.executionTerminalAt))return null;
  const status=normalizeStatus(chat.executionStatus),source=chat.executionSource;
  if(!['running','compacting'].includes(status)||!['transcript','app','hook'].includes(source))return null;
  const observed=stamp(chat.executionObservedAt),age=Date.now()-observed;
  if(!observed||age<0||age>150000)return null;
  return {status,since:status==='compacting'?chat.executionCompactionStartedAt:chat.executionSince,
    activity:(source==='transcript'||source==='hook')&&chat.executionActivity&&typeof chat.executionActivity==='object'?chat.executionActivity:null,source};
}
const runwayEffectiveStatus = chat => {
  const execution=runwayExecutionView(chat);
  if(execution)return execution.status;
  if(chat.executionStatus!==undefined)return runwayWaiting(chat)?'needs-input':['idle','failed'].includes(normalizeStatus(chat.executionStatus))?normalizeStatus(chat.executionStatus):'unknown';
  return normalizeStatus(chat.status);
};
// Only a chat's own question needs the user: a listed parent answers its subagent's, and asks its own
// if it can't. So counts, pop-ups and order look at the forest's roots; a subagent whose parent isn't
// listed is a root there.
const runwayRunning = chat => !runwayTerminated(chat)&&!runwayWaiting(chat)&&(chat.executionStatus!==undefined?Boolean(runwayExecutionView(chat)):['running','compacting'].includes(chat.status));
const runwayActive = chat => runwayRunning(chat)||runwayWaiting(chat);
function runwayActivityEvidence(chat) {
  if(runwayTerminated(chat))return {status:'inactive',activity:null};
  if(!runwayCurrentEvidenceFresh())return {status:chat.telemetryUnavailable?'unavailable':'stale',activity:null};
  if(Object.prototype.hasOwnProperty.call(chat,'executionStatus')){
    const normalized=normalizeStatus(chat.executionStatus),status=normalized==='needs-input'?'waiting':normalized,source=chat.executionSource;
    if(status==='unavailable'||source==='unavailable')return {status:'unavailable',activity:null};
    if(!['running','compacting','waiting'].includes(status))return {status,activity:null};
    const observed=stamp(chat.executionObservedAt),age=Date.now()-observed;
    if(!['transcript','app','hook'].includes(source)||!observed||age<0||age>150000||stamp(chat.executionTerminalAt))return {status:'stale',activity:null};
    return {status,activity:(source==='transcript'||source==='hook')&&chat.executionActivity&&typeof chat.executionActivity==='object'?chat.executionActivity:null};
  }
  if(chat.telemetryUnavailable||chat.activityUnavailable)return {status:'unavailable',activity:null};
  const status=normalizeStatus(chat.status);
  if(status==='compacting'){
    const observed=stamp(chat.compactionStartedAt),age=Date.now()-observed;
    return observed&&age>=0&&age<=150000?{status:'compacting',activity:null}:{status:'stale',activity:null};
  }
  if(status==='needs-input'||runwayWaiting(chat))return {status:'waiting',activity:null};
  if(status!=='running')return {status:['idle','failed'].includes(status)?status:'unknown',activity:null};
  const activity=chat.activity&&typeof chat.activity==='object'?chat.activity:null;
  const observed=stamp(activity?.observedAt),age=Date.now()-observed;
  return observed&&age>=0&&age<=150000?{status:'running',activity}:{status:'stale',activity:null};
}
function runwayRecentlyUnavailable(chat) {
  if(!chat.telemetryUnavailable||runwayTerminated(chat))return false;
  const age=Date.now()-stamp(chat.lastValidAt),prior=normalizeStatus(chat.previousStatus);
  return age>=0&&age<=150000&&['running','compacting','needs-input','quiet'].includes(prior);
}
const runwayVisibleActive=chat=>chat.retainedRun===true&&Date.now()-stamp(chat.stoppedAt)<900000||runwayCurrentEvidenceFresh()&&(chat.runBindingUnresolved===true||runwayActive(chat)||runwayRecentlyUnavailable(chat));
function runwayCounts(forest) {
  const roots=forest.roots.filter(chat=>!state.hiddenChats.has(chat.key));
  const unique=new Map(roots.flatMap(chat=>[chat,...chat.descendants]).map(chat=>[chat.key,chat]));
  const rootKeys=new Set(roots.map(chat=>chat.key));
  const active=chat=>runwayCurrentEvidenceFresh()&&(runwayRunning(chat)||runwayWaiting(chat));
  // The active badge counts subagents only: roots are already counted by the chat-group badge.
  return {roots:roots.filter(chat=>[chat,...chat.descendants].some(active)).length,total:[...unique.values()].filter(chat=>!rootKeys.has(chat.key)&&active(chat)).length,waiting:runwayCurrentEvidenceFresh()?roots.filter(runwayWaiting).length:0};
}
// Each click on the yellow waiting count goes to the next waiting chat and wraps around.
// The place is kept among all rows, so a chat that stopped waiting since the last click only gets skipped.
// Like the count, it leaves out hidden chats, unless only hidden ones are waiting.
function nextWaitingChat() {
  const entries=(state.forest?.roots||[]).map(chat=>({chat,hidden:state.hiddenChats.has(chat.key)}));
  const after=entries.slice(entries.findIndex(entry=>entry.chat.key===state.waitingJumpKey)+1),waiting=entry=>runwayWaiting(entry.chat),visible=entry=>!entry.hidden&&waiting(entry);
  return (after.find(visible)||entries.find(visible)||after.find(waiting)||entries.find(waiting))?.chat||null;
}
function jumpToWaiting() {
  const target=nextWaitingChat();if(!target)return;
  state.waitingJumpKey=target.key;
  state.hiddenChats.delete(target.key);
  notch.manual=true;setNotch(true);
  const reveal=()=>{
    if(state.query){state.query='';const search=$('#chat-search');if(search)search.value='';}
    renderChats(treeProvidersFor(state.snapshot));
    const link=[...(document.querySelectorAll?.('.runway-waiting-link')||[])].find(item=>item.dataset?.key===target.key);if(!link)return;
    link.scrollIntoView?.({block:'nearest'});link.focus?.({preventScroll:true});if(state.popover===link&&!$('#popover')?.hidden)return;link.click?.();
  };
  if(typeof requestAnimationFrame==='function')requestAnimationFrame(()=>requestAnimationFrame(reveal));else reveal();
}
// Claude tracking's own state, asked for only while no chat is active. Anything but a clear "off" shows no hint:
// a failed request leaves null, and an off with a reason is a setup that was refused.
const claudeTracking={state:null,checkedAt:0,sequence:0};
const CLAUDE_TRACKING_MS=60000;
async function loadClaudeTracking(){
  const sequence=++claudeTracking.sequence;claudeTracking.checkedAt=Date.now();
  let next=null;
  try{const response=await fetch('/api/claude-collection',{cache:'no-store',signal:AbortSignal.timeout(20000)}),data=await response.json();if(response.ok&&data?.ok===true&&typeof data.state==='string')next=data.state==='off'&&data.reason?'refused':data.state;}catch{}
  if(sequence!==claudeTracking.sequence)return;
  claudeTracking.state=next;syncTrackHint();
}
const noActiveChats=()=>Boolean(state.snapshot&&notch.counts&&runwayCurrentEvidenceFresh())&&!notch.active&&!notch.counts.roots&&!notch.counts.total&&!notch.counts.waiting;
function syncTrackHint(){
  const hint=$('#track-claude');if(!hint)return;
  const show=claudeTracking.state==='off'&&noActiveChats();
  if(!show&&document.activeElement===hint)$('#dashboard-open')?.focus?.({preventScroll:true});
  put(hint,'hidden',!show);
}
function pollClaudeTracking(){if(!document.hidden&&noActiveChats()&&Date.now()-claudeTracking.checkedAt>=CLAUDE_TRACKING_MS)void loadClaudeTracking();}
// The switch is in the Resets and tracking window. The note tells that window to go to it; tracking itself is never changed here.
async function openClaudeTracking(){
  try{localStorage.setItem('branchglanceSettingsGoto','claude:'+Date.now());}catch{}
  try{const api=window.pywebview?.api;if(typeof api?.open_reset_actions==='function'&&await waitForBridge(api.open_reset_actions(),10000,"Settings window could not be opened.")===true)return;}catch{}
  try{localStorage.removeItem('branchglanceSettingsGoto');}catch{}
  openDashboard('settings');
}
function renderRunwayCounts(counts) {
  syncTrackHint();
  const nodes=[$('#notch-counts'),...[$('#compact-counts')]].filter(Boolean);if(!nodes.length)return;
  if(!counts){for(const node of nodes){if(node._runwayCountHTML!==''){node.innerHTML='';node._runwayCountHTML='';}if(node.getAttribute?.('aria-label'))node.removeAttribute?.('aria-label');}return;}
  const stale=state.runwaySnapshotPainted&&!runwayCurrentEvidenceFresh();
  const chatsWord=counts.roots===1?'chat':'chats';
  const label=stale?'Live job status unavailable':counts.roots+' active chat'+(counts.roots===1?'':'s')+', '+counts.total+' active subagent'+(counts.total===1?'':'s')+', '+counts.waiting+' waiting';
  const badge=(slot,value,unit,tone,path,meaning,visible=true)=>{if(unit==='chat'||unit==='chats')meaning=value===1?'active chat':'active chats';const hidden=visible?'':' aria-hidden="true"';const jump=slot==='waiting'&&visible?' data-action="jump-waiting" role="button" tabindex="0"':'';return '<span data-count-slot="'+slot+'" class="runway-count runway-count-'+slot+' t-'+tone+(visible?'':' is-empty')+'"'+hidden+jump+' aria-label="'+value+' '+meaning+(jump?', show the next':'')+'"><svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="'+path+'"/></svg><span class="count-value">'+(visible?value:'')+'</span><span class="count-unit">'+(visible?unit:'')+'</span></span>';};
  const html=stale?'<span class="runway-jobs-stale">Jobs stale</span>':badge('groups',counts.roots,chatsWord,'mute','M2.5 3.2h11v7.3H8L5 13v-2.5H2.5z',chatsWord,counts.roots>0)+badge('active',counts.total,'active','mute','M3.5 2.5v9h5.3M3.5 5h5.3M9.1 5a1.9 1.9 0 1 0 3.8 0a1.9 1.9 0 1 0-3.8 0M9.1 11.5a1.9 1.9 0 1 0 3.8 0a1.9 1.9 0 1 0-3.8 0',counts.total===1?'active subagent':'active subagents',counts.total>0)+badge('waiting',counts.waiting,'waiting','attn','M2.3 8a5.7 5.7 0 1 0 11.4 0a5.7 5.7 0 1 0-11.4 0M8 5v3.4M8 10.9v.01','waiting',Boolean(counts.waiting));
  for(const node of nodes){
    if(node._runwayCountHTML!==html){node.innerHTML=html;node._runwayCountHTML=html;}
    if(node.getAttribute?.('aria-label')!==label)node.setAttribute('aria-label',label);
  }
}
// Context meter tone: neutral < 75, amber 75–89, red >= 90.
const contextTone = percent => percent>=90 ? "err" : percent>=75 ? "attn" : "";
function ownState(chat) {
  if(isAsking(chat))return {key:"needs",glyph:"dot",tone:"attn",word:"Needs you"};
  if(chat.status==="failed") {
    const word=chat.stateDetail==="interrupted"?"Stopped":"Failed";
    return recentFail(chat)?{key:"failed",glyph:"dot",tone:"err",word}:{key:"failed-old",glyph:"dot",tone:"mute",word};
  }
  // Exact process verification can mark a dead Codex run as stopped while its
  // provider status remains idle. Keep that terminal state visible in the tree.
  if(chat.stateDetail==="stopped")return {key:"stopped",glyph:"dot",tone:"mute",word:"Stopped"};
  if(chat.status==="running")return {key:"running",glyph:"dot",tone:"live",word:"Running"};
  if(chat.status==="compacting")return {key:"compacting",glyph:"dot",tone:"attn",word:"Compacting"};
  if(chat.status==="quiet")return {key:"quiet",glyph:"ring",tone:"live",wordTone:"mute",word:"Quiet",title:"No transcript writes for 3+ minutes; may be in a long tool call"};
  if(chat.status==="unknown")return {key:"unknown",glyph:"dash",tone:"mute",word:"Status unavailable",title:"Status unavailable"};
  if(chat.stateDetail==="inactive")return {key:"inactive",glyph:"ring",tone:"mute",word:"Inactive",title:"Recorded as working with no completion and no writes for 30+ minutes"};
  return {key:"idle",glyph:"dot",tone:"mute",word:""};
}
// The parent shows the most urgent state in its tree: needs-you (its own question only) > failed(<30m)
// > running > own. A subagent's question counts as running.
function rollup(chat) {
  const tree=[chat,...(chat.descendants||[])];
  const asking=c=>c!==chat&&isAsking(c);
  for(const test of [c=>c===chat&&isAsking(c),recentFail,c=>c.status==="compacting"||c.status==="running"||asking(c)]) {
    const hit=tree.find(test);
    if(hit)return {...ownState(asking(hit)?{...hit,pendingQuestion:null,status:"running"}:hit),via:hit!==chat};
  }
  return {...ownState(chat),via:false};
}
const isAutoReview = chat => chat.agentRole==="auto-review"||/auto-review/i.test(chat.model||"")||hasTreeParent(chat)&&chat.title==="Subagent"&&(!chat.model||chat.model==="Codex");
function shortModel(value) {
  const text=String(value||"").trim();
  if(!text)return "—";
  if(/auto-review/i.test(text))return "review";
  return text.replace(/^claude-/,"").replace(/^gpt-/,"").replace(/-20\d{6}$/,"");
}
const modelLabel = chat => isAutoReview(chat)&&(!chat.model||chat.model==="Codex") ? "review" : shortModel(chat.model);
// Names of models from other vendors, by the id the server sends. tests/test_other_models.py checks them.
// Generated by scripts/models/build_other_models.py
const MODEL_NAMES={"qwen3.5-0.8b":"Qwen3.5 0.8B","qwen3.5-122b-a10b":"Qwen3.5 122B-A10B","qwen3.5-27b":"Qwen3.5 27B","qwen3.5-2b":"Qwen3.5 2B","qwen3.5-35b-a3b":"Qwen3.5 35B-A3B","qwen3.5-397b-a17b":"Qwen3.5 397B-A17B","qwen3.5-4b":"Qwen3.5 4B","qwen3.5-9b":"Qwen3.5 9B","qwen3.6-27b":"Qwen3.6 27B","qwen3.6-35b-a3b":"Qwen3.6 35B-A3B","qwen3.8-flash-next":"Qwen3.8 Flash-Next","qwen3-coder-flash":"Qwen3-Coder-Flash","qwen3.6-plus":"Qwen3.6-Plus","qwen3.7-flash":"Qwen3.7-Flash","qwen3.7-max":"Qwen3.7-Max","qwen3.7-plus":"Qwen3.7-Plus","qwen3.8-2.4t-a95b":"Qwen3.8-2.4T-A95B","qwen3.8-27b":"Qwen3.8-27B","qwen3.8-flash":"Qwen3.8-Flash","qwen3.8-max":"Qwen3.8-Max","qwen4-35b-a3b":"Qwen4-35B-A3B","qwen4-max":"Qwen4-Max","command-a-plus-05-2026":"Command A+","north-mini-code-1.0":"North Mini Code","deepseek-flash":"DeepSeek V4.1 Flash","deepseek-v4-pro":"DeepSeek V4 Pro","gemini-2.5-flash-lite":"Gemini 2.5 Flash-Lite","gemini-3-flash-preview":"Gemini 3 Flash Preview","gemini-3.1-flash-lite":"Gemini 3.1 Flash-Lite","gemini-3.1-pro-preview":"Gemini 3.1 Pro Preview","gemini-3.5-flash-lite":"Gemini 3.5 Flash-Lite","gemini-3.6-flash":"Gemini 3.6 Flash","gemini-3.8-flash":"Gemini 3.8 Flash","gemini-4-carbon":"Gemini Carbon","gemini-4-hydrogen":"Gemini Hydrogen","gemini-4-neon":"Gemini Neon","gemini-helium":"Gemini Helium","gemma-4-12b-it":"Gemma 4 12B","gemma-4-26b-a4b-it":"Gemma 4 26B-A4B","gemma-4-31b-it":"Gemma 4 31B","gemma-4-e2b-it":"Gemma 4 E2B","gemma-4-e4b-it":"Gemma 4 E4B","llama-3.2-1b-instruct":"Llama 3.2 1B","llama-3.2-3b-instruct":"Llama 3.2 3B","llama-3.3-70b-instruct":"Llama 3.3 70B","llama-4-maverick-17b-128e-instruct":"Llama 4 Maverick 17B 128E","llama-4-scout-17b-16e-instruct":"Llama 4 Scout 17B 16E","muse-glimmer-1.5-30b":"Muse Glimmer 1.5","muse-spark-open-816b-a42b":"Muse Spark Open","muse-ember-1.0":"Muse Ember 1.0","muse-ember-1.1":"Muse Ember 1.1","muse-spark-1.1":"Muse Spark 1.1","muse-spark-1.2":"Muse Spark 1.2","muse-spark-1.3":"Muse Spark 1.3","muse-wonder-1.0":"Muse Wonder 1.0","muse-wonder-full-1.0":"Muse Wonder Full 1.0","minimax-m3":"MiniMax M3","minimax-m3.1-flash":"MiniMax M3.1 Flash","minimax-m4":"MiniMax M4","minimax-m4-highspeed":"MiniMax M4 Highspeed","codestral-2508":"Codestral","ministral-14b-2512":"Ministral 3 (14B)","ministral-3b-2512":"Ministral 3 (3B)","ministral-8b-2512":"Ministral 3 (8B)","mistral-5-flash":"Mistral 5 Flash","mistral-5-nano":"Mistral 5 Nano","mistral-large-4":"Mistral Large 4","mistral-medium-3-5":"Mistral Medium 3.5","mistral-small-2603":"Mistral Small 4","kimi-k2.6":"Kimi K2.6","kimi-k2.7-code":"Kimi K2.7 Code","kimi-k2.7-code-highspeed":"Kimi K2.7 Code Highspeed","kimi-k3":"Kimi K3","kimi-k3.1-pro":"Kimi K3.1 Pro","kimi-k3.1-pro-highspeed":"Kimi K3.1 Pro Highspeed","kimi-k3.2-flash":"Kimi K3.2 Flash","gpt-oss-120b":"gpt-oss-120b","gpt-oss-20b":"gpt-oss-20b","step-3.7-flash":"Step 3.7 Flash","step-5":"Step 5","step-5-preview":"Step 5 Preview","grok-4.20-0309-non-reasoning":"Grok 4.20 Non-Reasoning","grok-4.20-0309-reasoning":"Grok 4.20 Reasoning","grok-4.20-multi-agent-0309":"Grok 4.20 Multi-Agent","grok-4.3":"Grok 4.3","grok-4.5":"Grok 4.5","grok-4.6":"Grok 4.6","grok-4.7":"Grok 4.7","mimo-v2.6-flash":"MiMo-V2.6-Flash","mimo-v2.6-pro":"MiMo-V2.6-Pro","mimo-v2.6-pro-ultraspeed":"MiMo-V2.6-Pro-UltraSpeed","glm-4-32b-0414-128k":"GLM-4-32B-0414-128K","glm-4.5":"GLM-4.5","glm-4.5-air":"GLM-4.5-Air","glm-4.5-airx":"GLM-4.5-AirX","glm-4.5-flash":"GLM-4.5-Flash","glm-4.5-x":"GLM-4.5-X","glm-4.6":"GLM-4.6","glm-4.7":"GLM-4.7","glm-4.7-flash":"GLM-4.7-Flash","glm-4.7-flashx":"GLM-4.7-FlashX","glm-5":"GLM-5","glm-5.1":"GLM-5.1","glm-5.2":"GLM-5.2","glm-5.3":"GLM-5.3","glm-5.3-flash":"GLM-5.3-Flash","glm-5.3-flashx":"GLM-5.3-FlashX","glm-5.3-flashx-legal":"GLM-5.3-FlashX-Legal","glm-5.4":"GLM-5.4"};
function runwayModelLabel(chat) {
  if(isAutoReview(chat))return "Auto-review";
  const model=String(chat.model||"").trim().replace(/-20\d{6}$/,'');if(!model||model.toLowerCase()==='codex')return "";
  // long-context is a pricing tier (server key suffix "|long-context"), not a model family: label the base model plus a tier note.
  const tier=model.match(/^(.*?)(?:\|long-context|-long-context)$/i);
  if(tier){const base=runwayModelLabel({model:tier[1]});return base?base+" · long context":"";}
  const named=model.toLowerCase();if(Object.hasOwn(MODEL_NAMES,named))return MODEL_NAMES[named];
  let match=model.match(/^gpt-(\d+(?:\.\d+)?o?)(?:-(.+))?$/i);
  if(match){const words=(match[2]||"").toLowerCase().split("-").filter(Boolean).slice(/-preview$/i.test(model)?-2:-1);return "GPT-"+match[1].toLowerCase()+words.map(family=>" "+family[0].toUpperCase()+family.slice(1)).join("");}
  // Current ids put the family first (claude-opus-5-5); legacy ids put it last (claude-3-5-sonnet).
  match=model.match(/^claude-(?:([a-z][a-z0-9]*)-(\d+)(?:[.-](\d+))?|(\d+)(?:[.-](\d+))?-([a-z][a-z0-9]*))(?:-[a-z][a-z0-9-]*)?$/i);
  if(match){const name=match[1]||match[6],major=match[2]||match[4],minor=match[3]||match[5],family=name[0].toUpperCase()+name.slice(1).toLowerCase();return family+" "+major+(minor?"."+minor:"");}
  match=model.match(/^claude-([a-z][a-z0-9]*)$/i);
  if(match)return match[1][0].toUpperCase()+match[1].slice(1).toLowerCase()+" (no version)";
  return model;
}
window.TokenTrackerFormatModel=runwayModelLabel;
function runwayModelRecentlyChanged(chat) {
  const key=chat.key||[chat.provider,chat.id].join(':'),model=chat.telemetryUnavailable?'':String(chat.model||'').trim(),changedAt=stamp(chat.modelChangeAt);
  const previous=state.modelVersions.get(key),now=Date.now();
  let highlightUntil=previous?.highlightUntil||0,highlightEventAt=previous?.highlightEventAt||0,highlightModel=previous?.highlightModel||null;
  const previousEventHighWater=previous?.eventHighWater??(previous?.changedAt>0&&previous.changedAt<=now?previous.changedAt:0);
  const ignoredFutureEvents=new Set(previous?.ignoredFutureEvents||[]);if(changedAt>now)ignoredFutureEvents.add(changedAt);
  const validEvent=Boolean(changedAt&&changedAt<=now&&!ignoredFutureEvents.has(changedAt)),actualChange=Boolean(previous&&previous.model&&model&&previous.model!==model&&validEvent&&changedAt>previousEventHighWater&&now-changedAt<3000);
  const eventHighWater=validEvent?Math.max(previousEventHighWater,changedAt):previousEventHighWater;
  if(actualChange){highlightUntil=changedAt+3000;highlightEventAt=changedAt;highlightModel=model;}
  else if(previous&&previous.model&&model&&previous.model!==model){highlightUntil=0;highlightEventAt=0;highlightModel=null;}
  state.modelVersions.set(key,{model,changedAt,eventHighWater,ignoredFutureEvents,highlightUntil,highlightEventAt,highlightModel});
  // A first-seen row establishes the baseline; only a later model transition
  // with a newer provider-recorded event time gets the short highlight.
  return Boolean(previous&&previous.model&&model&&highlightModel===model&&highlightUntil>now);
}
function agentLabel(chat) {
  if(isAutoReview(chat))return "Auto-review";
  // Claude subagents carry the Agent tool's description as their title; the type is the fallback.
  if(chat.recordSource==="hook"&&chat.parentId&&chat.title){const described=String(chat.title).trim();if(described)return described.charAt(0).toUpperCase()+described.slice(1);}
  const name=String(chat.agentName||"").replace(/^\/?root\//,"").split(/[\\/]/).filter(Boolean).pop();
  // Same display as the Codex app: "terra_foundations" -> "Terra foundations"; nicknames stay as is.
  const label=String(name||chat.title||"agent").replace(/[_-]+/g," ").trim();
  return label.charAt(0).toUpperCase()+label.slice(1);
}
/* ---------- data ---------- */
const knownSum = values => values.every(value=>value==null) ? null : values.reduce((sum,value)=>sum+(value||0),0);
function resetAt(item, observedAt) {
  if(safeNumber(item.resetAt)!=null)return Number(item.resetAt)*1000;
  const raw=String(item.reset || "").replace(/^resets\s*/i,"").trim();
  if(/^\d{4}-\d\d-\d\dT/.test(raw))return stamp(raw)||null;
  const m=raw.match(/^(?:(\d+)d\s*)?(?:(\d+)h\s*)?(?:(\d+)m)?$/i);
  const base=stamp(observedAt);
  return m && raw && base ? base+(Number(m[1]||0)*86400+Number(m[2]||0)*3600+Number(m[3]||0)*60)*1000 : null;
}
// Day word + time + countdown for one limit. Weekly always carries its date (it can be 6 days out).
function resetParts(item, observedAt, period="fiveHour") {
  if(typeof item==="string")item={reset:item};
  item=item||{};
  const known=resetAt(item,observedAt),historical=known==null&&safeNumber(item.lastKnownResetAt)!=null;
  const target=known??(historical?Number(item.lastKnownResetAt)*1000:null);
  if(target==null)return {day:"",time:"—:—",countdown:"",due:false,historical:false,target:null,seconds:null};
  const seconds=Math.ceil((target-Date.now())/1000);
  return {day:dayWord(target,period==="weekly"),time:clock(target),countdown:seconds>0?countdown(seconds):"due",due:seconds<=0,historical,target,seconds};
}
function validPublicProviderPolicy(metadata) {
  if(!metadata||typeof metadata!=='object'||Array.isArray(metadata)||metadata.schemaVersion!==1||typeof metadata.generation!=='string'||!metadata.generation||!Array.isArray(metadata.providers))return false;
  const rows=metadata.providers.filter(row=>row&&typeof row==='object'&&!Array.isArray(row));
  return rows.length===metadata.providers.length&&rows.some(row=>row.name==='Codex')&&rows.every(row=>SOURCES.includes(row.name)&&typeof row.collect==='boolean'&&typeof row.show==='boolean');
}
function policyForSources(snapshot) {
  if(validPublicProviderPolicy(state.providerPolicy))return state.providerPolicy;
  if(validPublicProviderPolicy(snapshot?.providerPolicies))return snapshot.providerPolicies;
  return null;
}
function visibleProviderNames(snapshot) {
  const metadata=policyForSources(snapshot);
  if(!metadata||metadata.schemaVersion!==1||typeof metadata.generation!=="string"||!metadata.generation||!Array.isArray(metadata.providers))return new Set(["Codex"]);
  const known=new Set(["Codex","Claude"]),policies=metadata.providers.filter(policy=>policy&&known.has(policy.name)&&typeof policy.collect==="boolean"&&typeof policy.show==="boolean");
  if(!policies.some(policy=>policy.name==="Codex"))return new Set(["Codex"]);
  return new Set(policies.filter(policy=>policy.collect&&policy.show).map(policy=>policy.name));
}
function restrictSnapshotProviders(snapshot) {
  if(!snapshot||!Array.isArray(snapshot.providers))return snapshot;
  const visible=visibleProviderNames(snapshot);
  snapshot.providers=snapshot.providers.filter(provider=>provider&&visible.has(provider.name));
  if(Array.isArray(snapshot.enabledProviders))snapshot.enabledProviders=snapshot.enabledProviders.filter(name=>visible.has(name));
  if(Array.isArray(snapshot.limitProviders))snapshot.limitProviders=snapshot.limitProviders.filter(name=>visible.has(name));
  return snapshot;
}
function syncProviderPolicyGeneration(snapshot) {
  const metadata=policyForSources(snapshot);
  const generation=metadata?.schemaVersion===1&&typeof metadata.generation==="string"&&metadata.generation?metadata.generation:"fallback-codex-only";
  if(state.providerPolicyGeneration!==generation){
    if(state.providerPolicyGeneration!==null||state.watcher){
      state.watcher=null;state.watcherFetchError=null;watcherAcceptedQuota.clear();state.watcherAcceptedSequence.clear();
      watcherLoader.sequence++;watcherLoader.successSequence=watcherLoader.sequence;watcherLoader.errorSequence=watcherLoader.sequence;
    }
    state.providerPolicyGeneration=generation;
  }
}
function loadProviderPolicy() {
  if(providerPolicyLoader.promise)return providerPolicyLoader.promise;
  const operation=(async()=>{
    let policy=null;
    try{
      const response=await fetch('/api/provider-policy',{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if(response.ok){const value=await response.json();if(validPublicProviderPolicy(value))policy=value;}
    }catch{}
    state.providerPolicy=policy;state.providerPolicyReady=true;
    if(policy&&quotaBootstrap.samplePayload)applyQuotaSamples(quotaBootstrap.samplePayload,quotaBootstrap.sampleSequence,quotaBootstrapTargets(),{requireDated:true});
    if(state.snapshot){
      syncProviderPolicyGeneration(state.snapshot);
      restrictSnapshotProviders(state.snapshot);
      if(!sourceNames(state.snapshot).includes(state.source))state.source=effectiveSource(state.snapshot);
      tick();
    }else{updateSourceSwitch();renderQuotaState();}
    return Boolean(policy);
  })();
  let shared;shared=operation.finally(()=>{if(providerPolicyLoader.promise===shared)providerPolicyLoader.promise=null;});
  providerPolicyLoader.promise=shared;return shared;
}
// Providers policy lets the widget show, in a fixed order. Quota samples and the chat tree are read for all of them.
function policySourceNames(snapshot) { const visible=visibleProviderNames(snapshot);return SOURCES.filter(name=>visible.has(name)); }
// The user's Auto, Show or Hide choice per provider. It only ever narrows what policy allows, and never stops collection or greetings.
const PROVIDER_DISPLAY_KEY='branchglanceProviders';
const providerDisplay={};
function loadProviderDisplay(){
  try{
    const saved=JSON.parse(localStorage.getItem(PROVIDER_DISPLAY_KEY)||'{}');
    for(const name of SOURCES)if(['show','hide'].includes(saved?.[name]))providerDisplay[name]=saved[name];
  }catch{}
}
const providerDisplayOf=name=>providerDisplay[name]||'auto';
function setProviderDisplay(name,value){
  if(!SOURCES.includes(name)||!['auto','show','hide'].includes(value))return false;
  const before=sourceNames(state.snapshot);
  if(value==='auto')delete providerDisplay[name];else providerDisplay[name]=value;
  try{localStorage.setItem(PROVIDER_DISPLAY_KEY,JSON.stringify(providerDisplay));}catch{}
  const after=sourceNames(state.snapshot);
  for(const shown of after)if(!before.includes(shown))notch.quietProviders.add(shown);
  for(const gone of before)if(!after.includes(gone)){
    notch.quietProviders.delete(gone);
    for(const [key,item] of notch.workStates)if(item.provider===gone)notch.workStates.delete(key);
    state.sourceAttention.delete(gone);state.sourceLive.delete(gone);
  }
  if(state.snapshot&&!after.includes(state.source))state.source=effectiveSource(state.snapshot);
  updateSourceSwitch();if(state.snapshot)tick();else renderQuotaState();
  return true;
}
window.tokenTrackerProviderDisplay=providerDisplayOf;
window.tokenTrackerSetProviderDisplay=setProviderDisplay;
loadProviderDisplay();
// Providers on screen. Hiding the last one would leave nothing, so then every allowed one shows.
function sourceNames(snapshot) {
  const allowed=policySourceNames(snapshot),shown=allowed.filter(name=>providerDisplayOf(name)!=='hide');
  return shown.length?shown:allowed;
}
// On Auto, a limit column goes only when the provider is known to have nothing to show: both limits missing from the plan,
// or not installed and never read. Errors, sign-outs and old readings keep their column.
function limitsAbsent(snapshot,provider) {
  const bands=[provider.fiveHour,provider.weekly],row=(snapshot?.providers||[]).find(item=>item.name===provider.name);
  // A row saved by an earlier session says nothing about the plan now.
  if(row?.stale===true)return false;
  if(bands.every(band=>band?.absent===true))return true;
  return row?.notInstalled===true&&bands.every(band=>safeNumber(band?.percent)==null);
}
function shownLimits(snapshot,all) {
  const names=sourceNames(snapshot),shown=all.filter(provider=>names.includes(provider.name));
  const present=shown.filter(provider=>providerDisplayOf(provider.name)==='show'||!limitsAbsent(snapshot,provider));
  return present.length?present:shown;
}
function renderLimits(snapshot) {
  const all=limitProvidersFor(snapshot,{includeUnavailable:true});
  noteQuotaFalls(all);
  renderResets(shownLimits(snapshot,all));
}
function effectiveSource(snapshot) { const names=sourceNames(snapshot);return names.includes(state.source)?state.source:(names[0]||"Codex"); }
const runwaySource = snapshot => sourceNames(snapshot);
// Every provider policy allows, so the chat tree keeps its real parent links before hidden providers' rows are dropped.
function treeProvidersFor(snapshot) {
  const available=(snapshot?.providers||[]);
  return policySourceNames(snapshot).map(name=>available.find(p=>p.name===name)||{name,connected:false,chats:[]});
}
function providersFor(snapshot) {
  const visible=visibleProviderNames(snapshot),available=(snapshot?.providers||[]);
  return runwaySource(snapshot).filter(name=>visible.has(name)).map(name=>available.find(p=>p.name===name)||{name,connected:false,chats:[]});
}
// Rendering keeps a cell for each policy-visible provider before its first reading.
function limitProvidersFor(snapshot, {includeUnavailable=false}={}) {
  const available=snapshot?.providers||[];
  return policySourceNames(snapshot).map(name=>{
    const provider=available.find(item=>item.name===name),bootstrap=quotaBootstrap.providers[name];
    const hasQuota=item=>Boolean(item&&["fiveHour","weekly"].some(key=>{
      const value=item[key];return value&&typeof value==="object"&&(safeNumber(value.percent)!=null||value.absent===true||resetAt(value,item.limitsUpdatedAt)!=null);
    }));
    if(hasQuota(provider))return provider;
    if(hasQuota(bootstrap))return bootstrap;
    return includeUnavailable?provider||bootstrap:null;
  }).filter(Boolean);
}
function snapshotParentKey(provider, raw, edges=null) {
  const key=keyOf({...raw,provider:provider.name});
  const nativeParent=raw.parentId!=null?provider.name+":"+raw.parentId:null;
  const rowParent=typeof raw.parentKey==="string"&&raw.parentKey?raw.parentKey:null;
  const localRowParent=rowParent?.startsWith(provider.name+":")?rowParent:null;
  if(edges&&Object.prototype.hasOwnProperty.call(edges,key)){
    const edge=edges[key];
    if(typeof edge==="string"&&edge)return edge.startsWith(provider.name+":")?(nativeParent||localRowParent||edge):edge;
    return nativeParent||localRowParent;
  }
  return rowParent||nativeParent;
}
function displayParents(providers,graph,hosts) {
  const edges=graph&&typeof graph.edges==='object'&&!Array.isArray(graph.edges)?graph.edges:null;
  const rows=new Map(),parents=new Map(),canonical=new Map(),hiddenMemo=new Map(),hostKeys=new Set(),duplicates=new Set();
  for(const provider of providers||[])for(const raw of provider.chats||[]){const key=keyOf({...raw,provider:provider.name});if(rows.has(key))duplicates.add(key);rows.set(key,{provider,raw});}
  for(const [key,{provider,raw}] of rows)canonical.set(key,snapshotParentKey(provider,raw,edges));
  const hiddenAnchor=start=>{
    const path=[],seen=new Set();let node=start,hidden=false;
    while(node&&!seen.has(node)){
      if(hiddenMemo.has(node)){hidden=hiddenMemo.get(node);break;}
      seen.add(node);path.push(node);
      if(state.hiddenChats.has(node)){hidden=true;break;}
      node=canonical.get(node);
    }
    for(const key of path)hiddenMemo.set(key,hidden);
    return hidden;
  };
  for(const [key,{provider,raw}] of rows){
    let parent=canonical.get(key);
    if(!parent&&hosts&&typeof hosts[key]==='string'&&rows.has(hosts[key])&&!duplicates.has(key)&&!duplicates.has(hosts[key])&&(state.showHidden||!hiddenAnchor(hosts[key]))){parent=hosts[key];hostKeys.add(key);}
    parents.set(key,parent||null);
  }
  const cyclic=new Set(),visited=new Set();
  for(const key of parents.keys()){
    const seen=new Map(),path=[];let node=key;
    while(parents.has(node)&&!seen.has(node)&&!visited.has(node)){seen.set(node,path.length);path.push(node);node=parents.get(node);}
    if(seen.has(node))for(const item of path.slice(seen.get(node)))cyclic.add(item);
    for(const item of path)visited.add(item);
  }
  for(const key of cyclic)if(hostKeys.has(key))parents.set(key,null);
  return parents;
}
// State precedence: Needs you (0, 1) > Running (2) > Finished (2.5, idle after a run that ended in the last 10 minutes) > Idle (3).
function runwayRank(chat) {
  if(chat.pendingQuestion)return 0;
  const rank=statusRank(chat.status);
  return rank===3&&stamp(chat.runEndedAt)>Date.now()-600000?2.5:rank;
}
function buildForest(providers, graph=undefined, hostOverlay=undefined, hiddenNames=[]) {
  if(!Array.isArray(providers)&&Array.isArray(providers?.providers)){hostOverlay=providers.hostOverlay;graph=providers.graph;providers=providers.providers;}
  const graphValue=graph,edges=graphValue&&typeof graphValue.edges==="object"&&!Array.isArray(graphValue.edges)?graphValue.edges:null;
  const display=displayParents(providers,graph,hostOverlay?.edges);
  const map=new Map();
  for(const provider of providers)for(const raw of provider.chats||[]) {
    const chat={...raw,provider:provider.name,status:normalizeStatus(raw.status),children:[]};
    chat.sourceStatus=raw.status;
    if(raw.statusSource==="unavailable"){chat.status="unknown";chat.telemetryUnavailable=true;}
    const fallbackKey=keyOf(chat),validKey=typeof raw.key==="string"&&raw.key===fallbackKey?raw.key:fallbackKey;
    chat.key=validKey;
    chat.title=hostOverlay?.titles?.[chat.key]||chat.title;
    chat.canonicalParentKey=snapshotParentKey(provider,raw,edges);
    const parent=display.get(chat.key);
    chat.treeParentKey=typeof parent==="string"&&parent?parent:null;
    map.set(chat.key,chat);
  }
  if(hiddenNames.length){
    const hidden=key=>hiddenNames.includes(map.get(key)?.provider);
    // A visible row under a hidden one moves to its nearest visible ancestor.
    for(const chat of map.values()){
      const seen=new Set();let parent=chat.treeParentKey;
      while(parent&&hidden(parent)&&!seen.has(parent)){seen.add(parent);parent=map.get(parent).treeParentKey;}
      if(parent!==chat.treeParentKey&&!hiddenNames.includes(chat.provider))chat.treeParentKey=parent&&!hidden(parent)?parent:null;
    }
    for(const [key,chat] of [...map])if(hiddenNames.includes(chat.provider))map.delete(key);
  }
  const roots=[];
  for(const chat of map.values()) {
    const parent=chat.treeParentKey?map.get(chat.treeParentKey):null;
    // Malformed lineage must not hide a task or create a recursive render.
    let ancestor=parent, cycle=false;const seen=new Set([chat.key]);
    while(ancestor){if(seen.has(ancestor.key)){cycle=true;break;}seen.add(ancestor.key);ancestor=ancestor.treeParentKey?map.get(ancestor.treeParentKey):null;}
    if(parent && !cycle)parent.children.push(chat);else roots.push(chat);
  }
  const today=localISODate();
  function aggregate(chat, root, depth=0) {
    chat.root=root;chat.depth=depth;chat.descendants=[];
    chat.todayTokens=chat.dailyTokens?safeNumber(chat.dailyTokens[today])??0:null;
    chat.latest=Math.max(stamp(chat.updatedAt),stamp(chat.usageUpdatedAt));
    for(const child of chat.children){aggregate(child,root,depth+1);chat.descendants.push(child,...child.descendants);chat.latest=Math.max(chat.latest,child.latest);}
    chat.parentTitle=map.get(chat.treeParentKey)?.title;
    chat.highestContext=Math.max(-1,...[chat,...chat.descendants].map(c=>safeNumber(c.contextPercent)??-1));
    // A subagent's question ranks as work: it doesn't need the user.
    chat.priority=Math.min(runwayRank(chat),...chat.descendants.map(c=>runwayRank(c)||statusRank("running")));
    const list=$('#chat-list'),interacting=state.pointerInList||list?.contains?.(document.activeElement)||state.popover?.dataset?.action==='runway-question';
    if(!interacting)chat.children.sort((a,b)=>b.latest-a.latest);
  }
  roots.forEach(root=>aggregate(root,root));
  {
    placeRows([...map.values()]);
    const byPlace=(a,b)=>rowPlace.rank.get(a.key)-rowPlace.rank.get(b.key);
    const visit=chat=>{chat.children.sort(byPlace);chat.descendants=[];for(const child of chat.children){visit(child);chat.descendants.push(child,...child.descendants);}};
    roots.forEach(visit);
  }
  return {roots,rows:[...map.values()]};
}
// Rows keep the place they first appeared in, so activity never shuffles the tree.
// The first load orders by latest activity; rows seen later go on top.
const rowPlace={rank:new Map(),next:-1};
function placeRows(rows) {
  const fresh=rows.filter(chat=>!rowPlace.rank.has(chat.key));
  if(!rowPlace.rank.size)fresh.sort((a,b)=>(a.priority??3)-(b.priority??3)||b.latest-a.latest).forEach((chat,index)=>rowPlace.rank.set(chat.key,index));
  else fresh.sort((a,b)=>a.latest-b.latest).forEach(chat=>rowPlace.rank.set(chat.key,rowPlace.next--));
}
function stabilizeRunwayForest(forest, previous) {
  const container=$('#chat-list'),interacting=state.pointerInList||container?.contains?.(document.activeElement)||state.popover?.dataset?.action==='runway-question';
  if(!interacting||!previous)return;
  const oldRows=new Map(previous.rows.map(chat=>[chat.key,chat]));
  for(const parent of forest.rows){
    if(parent.children.length<2)continue;
    const old=oldRows.get(parent.key),rank=new Map((old?.children||[]).map((child,index)=>[child.key,index]));
    parent.children.sort((a,b)=>{
      const ai=rank.has(a.key)?rank.get(a.key):Infinity,bi=rank.has(b.key)?rank.get(b.key):Infinity;
      return ai-bi||b.latest-a.latest;
    });
  }
  const visit=chat=>{chat.descendants=[];for(const child of chat.children){visit(child);chat.descendants.push(child,...child.descendants);}};
  forest.roots.forEach(visit);
}
// Search: plain text over title, agent, model, workspace, plus is:needs / is:running / is:failed.
function parseQuery(text) {
  const flags=new Set(),words=[];
  for(const part of String(text||"").trim().toLowerCase().split(/\s+/).filter(Boolean)) {
    const m=part.match(/^is:(needs|running|failed|hidden)$/);
    if(m)flags.add(m[1]);else words.push(part);
  }
  return {flags,text:words.join(" "),active:Boolean(flags.size||words.length)};
}
function matchesQuery(chat, query) {
  if(!query.active)return true;
  if(query.flags.has("needs")&&!isAsking(chat))return false;
  if(query.flags.has("running")&&chat.status!=="running")return false;
  if(query.flags.has("failed")&&chat.status!=="failed")return false;
  if(query.flags.has("hidden")&&!state.hiddenChats.has(chat.key))return false;
  return !query.text||[chat.title,agentLabel(chat),chat.model,modelLabel(chat),runwayModelLabel(chat),chat.workspace,chat.branch,chat.assignment,chat.objective,chat.latestRequest,chat.latestUpdate].join(" ").toLowerCase().includes(query.text);
}
const inWindow = (chat, days) => Date.now()-chat.latest<=days*86400000;
// Latest tree-wide activity first. Pins keep older chats in view but never reorder the timeline.
function visibleRoots(forest, days=state.windowDays) {
  const query=parseQuery(state.query);
  return [...forest.roots].sort((a,b)=>(rowPlace.rank.get(a.key)??0)-(rowPlace.rank.get(b.key)??0)).filter(chat=>{
    const rows=[chat,...chat.descendants],matches=!query.active||rows.some(row=>matchesQuery(row,query));
    const hiddenMatch=query.flags.has("hidden")&&rows.some(row=>state.hiddenChats.has(row.key)&&matchesQuery(row,query));
    return (state.showHidden||!state.hiddenChats.has(chat.key)||hiddenMatch)&&
      (hiddenMatch||rows.some(row=>state.pins.has(row.key)||!runwayStoppedRun(row)&&(row.retainedRun===true||runwayVisibleActive(row)))||coldLeft(chat)>0||runwayActionable(chat)||chat.descendants.some(runwayActionable))&&matches;
  });
}
function nextWindowWithChats(forest) {
  for(const days of WINDOWS.filter(d=>d>state.windowDays)) {
    const count=forest.roots.filter(c=>inWindow(c,days)).length;
    if(count)return {days,count};
  }
  return null;
}
// Prompt-cache warmth from idle time since the last recorded request, using horizons learned from this user's resumes.
function cacheWarmth(chat, providers=state.snapshot?.providers||[]) {
  const model=providers.find(p=>p.name===chat.provider)?.cacheWarmth;
  const warm=safeNumber(model?.warmSeconds),cold=safeNumber(model?.coldSeconds),last=stamp(chat.usageUpdatedAt);
  if(warm==null||cold==null||!last)return null;
  const idle=Math.max(0,(Date.now()-last)/1000);
  if(chat.status==="running"||idle<warm)return {level:"warm",left:chat.status==="running"?warm:warm-idle,idle};
  if(idle<cold)return {level:"cooling",left:cold-idle,idle};
  return {level:"cold",idle};
}
// Row warmth column: running → run timer; warm → "22m"; last 10 min → "7:52" amber; past warm → "cold?"; cold → nothing.
function warmthView(chat) {
  if(chat.status==="running")return {kind:"running"};
  const warmth=cacheWarmth(chat);
  if(!warmth)return {kind:"none"};
  if(warmth.level==="warm")return warmth.left<=COOLING_SECONDS
    ? {kind:"cooling",left:warmth.left,text:mmss(warmth.left),fraction:warmth.left/COOLING_SECONDS}
    : {kind:"warm",left:warmth.left,text:Math.ceil(warmth.left/60)+"m"};
  if(warmth.level==="cooling")return {kind:"maybe",text:"cold?"};
  return {kind:"cold"};
}
// One shared staleness rule: after STALE_AFTER_MS without a successful refresh the widget says so once ("Updated 3m ago")
// and elapsed timers stop at the last good update instead of counting on or going blank.
const STALE_AFTER_MS=60000;
const dataIsStale=()=>Boolean(state.lastOkAt&&Date.now()-state.lastOkAt>=STALE_AFTER_MS);
const clockNow=()=>dataIsStale()?state.lastOkAt:Date.now();
function runInfo(chat) {
  if(chat.retainedRun===true){
    const start=stamp(chat.activeRunStartedAt||chat.runStartedAt||chat.executionSince),end=stamp(chat.stoppedAt);
    return start&&end>=start?{live:false,seconds:(end-start)/1000}:null;
  }
  const execution=runwayExecutionView(chat);
  if(execution){
    const start=stamp(chat.executionSince),now=clockNow();
    return start&&start<=now?{seconds:Math.max(0,(now-start)/1000),live:true}:null;
  }
  if(chat.executionStatus!==undefined)return null;
  const start=stamp(agentLive(chat)?chat.activeRunStartedAt||chat.runStartedAt:chat.runStartedAt);
  if(!start)return null;
  const live=agentLive(chat)&&!chat.runEndedAt;
  const end=live?clockNow():stamp(chat.runEndedAt)||chat.latest||stamp(chat.updatedAt)||start;
  return {live,seconds:Math.max(0,(end-start)/1000)};
}

function questionDismissToken(chat) {
  return "question:"+chat.key+":"+JSON.stringify([
    chat.pendingQuestionId??chat.questionId??null,
    chat.pendingQuestion||"",chat.pendingOptions||[],chat.pendingQuestionAt||null,chat.attentionSince||null
  ]);
}
const reducedMotion = () => Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
function clearNotchOpening() {
  clearTimeout(state.notchOpeningTimer);state.notchOpeningTimer=null;
  document.body?.classList?.remove?.('notch-opening');
}
function beginNotchOpening() {
  clearNotchOpening();
  if(reducedMotion())return;
  const body=document.body;if(typeof body?.classList?.add!=='function')return;
  for(const row of document.querySelectorAll?.('.runway-row-enter')||[])clearRunwayArrival(row);
  body.classList.add('notch-opening');
  let milliseconds=383;
  try{
    const raw=window.getComputedStyle?.(body)?.getPropertyValue?.('--notch-open-suppression')?.trim();
    const match=raw?.match(/^(\d+(?:\.\d+)?)(ms|s)$/);
    if(match)milliseconds=Number(match[1])*(match[2]==='s'?1000:1);
  }catch{}
  state.notchOpeningTimer=setTimeout(()=>{state.notchOpeningTimer=null;body.classList.remove?.('notch-opening');},milliseconds);
}

/* ---------- keyed DOM patching (falls back to innerHTML without a real DOM, e.g. tests) ---------- */
const realDom = node => Boolean(node&&node.children&&typeof document.createElement==="function");
function attrString(attrs) { return Object.entries(attrs||{}).filter(([,v])=>v!=null).map(([k,v])=>' '+k+'="'+esc(v)+'"').join(""); }
function syncPatchedAttributes(current,next) {
  const oldEvent=current.getAttribute?.('data-model-change-at'),newEvent=next.getAttribute?.('data-model-change-at');
  if(oldEvent&&newEvent&&oldEvent!==newEvent&&current.matches?.('.runway-model-name.model-changed')&&next.matches?.('.runway-model-name.model-changed')){current.classList.remove('model-changed');void current.offsetWidth;}
  const message=current.matches?.('.runway-message-indicator')&&next.matches?.('.runway-message-indicator');
  const sameMessage=message&&current.getAttribute('data-message-at')===next.getAttribute('data-message-at');
  if(message&&!sameMessage&&state.runwaySnapshotPainted)runwayMotionOnce(current,'message-arrived','runway-message-dot-arrival','.runway-message-dots i:nth-child(3)');
  for(const attr of [...current.attributes])if(!next.hasAttribute(attr.name))current.removeAttribute(attr.name);
  for(const attr of [...next.attributes]){
    if(sameMessage&&attr.name==='style')continue;
    if(current.getAttribute(attr.name)!==attr.value)current.setAttribute(attr.name,attr.value);
  }
}
function animateInsertedMessageBadges(el) {
  if(!state.runwaySnapshotPainted||state.sourceSwitching)return;
  const messages=[...(el.matches?.('.runway-message-indicator')?[el]:[]),...(el.querySelectorAll?.('.runway-message-indicator')||[])];
  for(const message of messages)runwayMotionOnce(message,'message-arrived','runway-message-dot-arrival','.runway-message-dots i:nth-child(3)');
}
// Patch recorded text in place so polling does not replace the focused agent action.
function runwayPatchContent(el, html) {
  if(!realDom(el)){el.innerHTML=html;return;}
  const template=document.createElement('template');template.innerHTML=html;
  function patch(parent, source) {
    const wanted=[...source.childNodes];
    const keyed=wanted.some(node=>node.nodeType===1&&node.dataset?.runwaySlot)||[...parent.childNodes].some(node=>node.nodeType===1&&node.dataset?.runwaySlot);
    if(keyed){
      let cursor=parent.firstChild;
      for(const next of wanted){
        const slot=next.nodeType===1?next.dataset?.runwaySlot:null;
        let current=slot?[...parent.children].find(node=>node.dataset?.runwaySlot===slot):cursor;
        if(!current){current=next.cloneNode(true);parent.insertBefore(current,cursor);animateInsertedMessageBadges(current);}
        else {if(current.nodeType!==next.nodeType||current.nodeName!==next.nodeName){const replacement=next.cloneNode(true);parent.replaceChild(replacement,current);if(cursor===current)cursor=replacement;current=replacement;}else {
          if(next.nodeType===1)syncPatchedAttributes(current,next);
          patch(current,next);
        }if(current!==cursor)parent.insertBefore(current,cursor);}
        cursor=current.nextSibling;
      }
      while(cursor){const next=cursor.nextSibling;cursor.remove();cursor=next;}
      return;
    }
    for(let i=0;i<wanted.length;i++) {
      const next=wanted[i];let current=parent.childNodes[i];
      if(!current){current=next.cloneNode(true);parent.appendChild(current);animateInsertedMessageBadges(current);continue;}
      if(current.nodeType!==next.nodeType||current.nodeName!==next.nodeName){parent.replaceChild(next.cloneNode(true),current);continue;}
      if(next.nodeType===3){if(current.nodeValue!==next.nodeValue)current.nodeValue=next.nodeValue;continue;}
      if(next.nodeType!==1)continue;
      syncPatchedAttributes(current,next);
      patch(current,next);
    }
    while(parent.childNodes.length>wanted.length)parent.lastChild.remove();
  }
  patch(el,template.content);
}
function patchKeyed(container, entries, {enter,exit}={}) {
  if(!container)return;
  if(!realDom(container)) {
    const html=entries.map(e=>'<div class="'+e.cls+'" data-key="'+esc(e.key)+'"'+attrString(e.attrs)+'>'+e.html+'</div>').join("");
    if(container.innerHTML!==html)container.innerHTML=html;
    return;
  }
  const focused=container.contains?.(document.activeElement)?document.activeElement:null;
  const existing=new Map();
  for(const el of [...container.children]) {
    if(el._leaving)continue;
    if(el.dataset.key==null){el.remove();continue;}
    existing.set(el.dataset.key,el);
  }
  const wanted=new Set(entries.map(e=>e.key));
  for(const [key,el] of existing)if(!wanted.has(key)){el._leaving=true;clearRunwayArrival(el);exit?exit(el,el._entry):el.remove();}
  let prev=null;
  for(const entry of entries) {
    let el=existing.get(entry.key),fresh=false;
    if(!el){el=document.createElement("div");el.dataset.key=entry.key;fresh=true;}
    if(el.className!==entry.cls)el.className=entry.cls;
    for(const [k,v] of Object.entries(entry.attrs||{})){if(v==null)el.removeAttribute(k);else if(el.getAttribute(k)!==String(v))el.setAttribute(k,v);}
    if(el._html!==entry.html){if(entry.cls.includes('runway-agent'))runwayPatchContent(el,entry.html);else el.innerHTML=entry.html;el._html=entry.html;syncBreath(el);}
    el._entry=entry;
    const next=prev?prev.nextSibling:container.firstChild;
    if(next!==el)container.insertBefore(el,next);
    prev=el;
    if(fresh&&enter)enter(el);
  }
  if(focused?.isConnected&&document.activeElement!==focused)focused.focus?.({preventScroll:true});
}
// Re-created "live" glyphs join the global breathing phase instead of restarting it.
function syncBreath(el) {
  if(typeof performance==="undefined")return;
  const offset=-(performance.now()%1600)+"ms";
  el.querySelectorAll?.(".breathe").forEach(g=>{g.style.animationDelay=offset;});
}

/* ---------- reset block ---------- */
function greetingsOff(w, name) {
  if(name==="Codex")return w.automationMode==="off"||w.phase==="off";
  return policyForSources(state.snapshot)?.providers.find(row=>row.name===name)?.send===false;
}
function watcherTone(watcher, name) {
  const w=watcher?.providers?.[name];
  if(!watcher||!w)return {tone:"mute",tip:""};
  // A plan with no 5-hour window has nothing to greet; sign-in and poll errors still show red.
  if(name==="Codex"&&w.lastStatus?.five_hour_absent===true&&!w.needsLogin&&w.phase!=="needs_login"&&!w.lastPollError&&!watcher.persistenceError)return {tone:"mute",tip:"No 5-hour limit on this plan"};
  if(greetingsOff(w,name)){
    const error=w.lastPollError||watcher.persistenceError;
    const detail=w.lastPollError?"Quota check error: "+w.lastPollError:watcher.persistenceError?"State could not be saved: "+watcher.persistenceError:"";
    return error?{tone:"err",tip:"Auto-greet off · "+String(detail)}:{tone:"mute",tip:"Auto-greet off"};
  }
  if(!watcher.enabled||!watcher.running)return {tone:"mute",tip:"Auto-greet off"};
  const next=safeNumber(w.nextGreetingAt),last=stamp(w.lastTriggerAt),verified=w.verificationEvidence==="usage_and_deadline"&&last&&stamp(w.lastVerifiedAt)>=last;
  const tip=["Auto-greet",next?clock(next*1000):null,last?"last "+clock(last)+(verified?" ✓":""):null].filter(Boolean).join(" · ");
  // A failure names its reason, so the red dot explains itself on hover.
  const signIn=w.needsLogin||w.phase==="needs_login";
  // A used-up week is expected, not a fault.
  if(!signIn&&!w.lastPollError&&/weekly limit exhausted/i.test(w.lastError||""))return {tone:"mute",tip:"Waiting for the weekly reset · "+tip};
  if(signIn||w.lastPollError||w.failedAttempts>0){
    const why=signIn?"Sign-in needed":w.lastPollError?"Quota check failed":"Greeting failed";
    const detail=String(w.lastPollError||w.lastError||"").slice(0,160);
    return {tone:"err",tip:why+(detail?": "+detail:"")+" · "+tip};
  }
  if(w.lastError){
    if(w.unverifiedAttempts>0&&/no new reset deadline was observed/i.test(w.lastError))return {tone:"attn",tip:tip+" · greeting sent, reset unconfirmed"};
    if(/uncertain$/i.test(w.lastError))return {tone:"attn",tip:tip+" · greeting sent, delivery unconfirmed"};
    return {tone:"err",tip:"Greeting failed: "+String(w.lastError).slice(0,160)+" · "+tip};
  }
  if(["greeting_verifying","reset_observed_sending"].includes(w.phase))return {tone:"attn",tip};
  return {tone:"live",tip};
}
const LIMIT_LENGTH={fiveHour:300*60000,weekly:10080*60000};
// When one limit was read. Each window has its own sample time; the provider's is the newest of both.
function limitSampleTime(provider,key) {
  const own=provider._quotaWindowObservedAt;
  return own&&Object.prototype.hasOwnProperty.call(own,key)?own[key]:provider.limitsUpdatedAt;
}
function limitReading(provider,key,now=Date.now()) {
  const item=provider[key]||{},used=safeNumber(item.percent),quotaAt=limitSampleTime(provider,key);
  // A sample stamped up to a minute ahead of this clock (clock skew, a paused page) counts as fresh, not as missing.
  const sampled=stamp(quotaAt),rawAge=sampled?now-sampled:null,age=rawAge!=null&&rawAge<0&&rawAge>=-60000?0:rawAge;
  const unverified=provider.name==="Claude"&&provider.identityVerified!==true;
  const measured=!unverified&&item.lastKnown!==true&&provider.connected!==false&&used!=null&&sampled&&age!=null&&age>=0&&age<=600000;
  return {item,used,quotaAt,sampled,age,unverified,measured};
}
// Where a window began and how fast it is being used, at the time of its reading. The arrow, the run-out text and Insights
// all take these numbers. Resets arrive a few seconds either side of the minute, so they are rounded first.
function limitPace(used,sampledAt,resetTarget,key) {
  const length=LIMIT_LENGTH[key],reset=Math.round(resetTarget/60000)*60000,start=reset-length,gone=Math.min(100,100*(sampledAt-start)/length);
  return {reset,start,gone,ratio:gone>0?used/gone:null};
}
// A percentage that falls while the reset stays put (perhaps a banked reset) makes the average since the start meaningless,
// so no run-out time is given until the reset moves or another account signs in. Kept in memory only.
const quotaFalls=new Map(),RESET_WOBBLE_MS=120000;
function noteQuotaFalls(providers) {
  for(const provider of providers)for(const key of ["fiveHour","weekly"]){
    const {item,used,quotaAt,sampled}=limitReading(provider,key),reset=resetAt(item,quotaAt);
    if(used==null||reset==null||!sampled)continue;
    const id=provider.name+":"+key,last=quotaFalls.get(id),account=provider.identityGeneration??null,same=last?.account===account;
    if(same&&sampled<last.sampled)continue;
    if(!same||Math.abs(reset-last.reset)>RESET_WOBBLE_MS){quotaFalls.set(id,{used,reset,sampled,account,held:false});continue;}
    if(last.used-used>=2)last.held=true;
    last.used=used;last.sampled=sampled;
  }
}
const COUNTED_STATES=new Set(["usedUp","old","live"]);
// The first state that fits wins; only used up, old and live windows count towards a range.
function limitState(provider,key,now) {
  const reading=limitReading(provider,key,now),{item,used,quotaAt,sampled,age}=reading,target=resetParts(item,quotaAt,key).target;
  let state="live";
  // A row saved by an earlier session says nothing about the plan now.
  if(item.absent===true&&used==null)state=provider.stale===true?"unknown":"none";
  // Codex moves its reset along with the clock until the first message.
  else if(used===0&&(target==null||provider.name==="Codex"&&sampled&&Math.abs(target-sampled-LIMIT_LENGTH[key])<=RESET_WOBBLE_MS))state="notStarted";
  else if(target!=null&&target<=now)state="ended";
  else if(used==null||target==null||!sampled||age<0)state="unknown";
  else if(used>=100)state="usedUp";
  else if(!reading.measured)state="old";
  return {...reading,target,state};
}
// One provider's current 5 hours or week, as data. Times are epoch milliseconds.
function limitWindow(provider,key,now=Date.now()) {
  const own=limitState(provider,key,now),other=limitState(provider,key==="fiveHour"?"weekly":"fiveHour",now),{state,used,sampled,target}=own;
  const counted=COUNTED_STATES.has(state),pace=target!=null&&sampled&&used!=null?limitPace(Math.min(100,used),sampled,target,key):null;
  const week=key==="fiveHour"?other:null,weekBackAt=week&&week.used>=100&&week.target>now?Math.round(week.target/60000)*60000:null;
  const fall=quotaFalls.get(provider.name+":"+key),held=Boolean(fall?.held&&fall.account===(provider.identityGeneration??null)&&target!=null&&Math.abs(target-fall.reset)<=RESET_WOBBLE_MS);
  const view={name:provider.name,key,state,start:counted?pace.start:null,countedFrom:counted?Math.floor(pace.start/3600000)*3600000:null,
    reset:target==null?null:Math.round(target/60000)*60000,used:used==null?null:Math.max(0,Math.min(100,used)),sampledAt:sampled||null,ratio:counted?pace.ratio:null,
    verdict:null,runsOutAt:null,soon:false,weekBackAt,held,unverified:own.unverified,otherLimit:other.state==="none"?"none":other.state==="unknown"?"unread":"read"};
  // Too early to say below 10% used, half an hour of the 5 hours or a day of the week.
  if(state!=="live"||held||weekBackAt||used<10||!(sampled-pace.start>=(key==="fiveHour"?1800000:86400000)))return view;
  view.verdict=pace.ratio>1.1?"fast":pace.ratio>1?"close":"lasts";
  if(view.verdict==="lasts")return view;
  const exact=pace.start+(sampled-pace.start)*100/used,step=key==="fiveHour"?600000:3600000,zone=new Date(exact).getTimezoneOffset()*60000;
  view.runsOutAt=Math.floor((exact-zone)/step)*step+zone;view.soon=exact-now<step;
  return view;
}
// Every provider the user allows. `dropped` marks one the widget leaves out on Auto because it has neither limit.
function limitWindows(snapshot,now=Date.now()) {
  const all=limitProvidersFor(snapshot,{includeUnavailable:true}),shown=new Set(shownLimits(snapshot,all).map(provider=>provider.name));
  const rows=key=>sourceNames(snapshot).map(name=>({...limitWindow(all.find(provider=>provider.name===name)||{name},key,now),dropped:!shown.has(name)}));
  return {fiveHour:rows("fiveHour"),weekly:rows("weekly")};
}
// The widget's words, only when well ahead of pace: a clock today, a weekday after that. The 5-hour one is always a clock.
function runOutText(limit,now=Date.now()) {
  if(limit.verdict!=="fast")return null;
  if(limit.soon)return {short:"out soon",sentence:"About to run out."};
  const at=new Date(limit.runsOutAt),time=compactClockFormatter.format(at).replace(/\u202f/g," ").replace(/:00(?= [AP]M)/,"");
  if(limit.key==="fiveHour"||at.toDateString()===new Date(now).toDateString())return {short:"out "+(time.includes(":")?time.replace(/ [AP]M/,""):time),sentence:"At this pace you run out at "+time+"."};
  return {short:"out "+at.toLocaleDateString("en-US",{weekday:"short"}),sentence:"At this pace you run out "+at.toLocaleDateString("en-US",{weekday:"long"})+" at "+time+"."};
}
// 99.6% isn't used up yet, so it never reads 100%.
const wholePercent=used=>used>=100?100:Math.min(99,Math.round(used));
// An old Claude reading says what refreshes it.
const CLAUDE_STALE_HINT=" · Refreshes when Claude Code or live usage next reports";
function resetView(provider, key) {
  // A measured weekly cap blocks the 5-hour band: no 5-hour reading is offered to routing, and the countdown is the weekly reset.
  if(key==="fiveHour"){
    const week=resetView(provider,"weekly");
    if(week.measured&&week.usedPercent>=100)return {measured:false,lastKnown:false,lastKnownAge:"",expired:false,blocked:true,hasValue:false,usedPercent:null,usedLabel:"",usedText:"",resetTarget:week.resetTarget,
      tone:"err",day:week.day,time:week.time,countdown:week.countdown,due:week.due,stale:"",tip:"Weekly limit reached · 5-hour window unavailable until the weekly reset"};
  }
  const {item,used,quotaAt,sampled,age,unverified,measured}=limitReading(provider,key);
  const observedParts=used!=null&&sampled&&age!=null&&age>=0?resetParts(item,quotaAt,key):{day:"",time:"",countdown:"",due:false,target:null,seconds:null};
  const maxAge=key==="weekly"?7*86400000:86400000;
  const lastKnown=Boolean(!measured&&used!=null&&sampled&&age!=null&&age>=0&&(unverified?age<maxAge:item.lastKnown===true?(observedParts.target!=null&&observedParts.seconds>0):age>600000&&age<maxAge&&(observedParts.target==null||observedParts.seconds>0)));
  const expired=Boolean(!measured&&used!=null&&sampled&&age!=null&&age>600000&&observedParts.target!=null&&observedParts.seconds<=0);
  const shownUsed=(measured||lastKnown)&&used!=null?Math.max(0,Math.min(100,used)):null;
  const parts=measured||lastKnown?observedParts:{day:"",time:"",countdown:"",due:false,target:null,seconds:null};
  const hasReset=Boolean((measured&&parts.target)||(lastKnown&&parts.target&&parts.seconds>0));
  const runwayCountdown=parts.seconds==null?"":parts.seconds<=0?"due":quotaCountdown(parts.seconds);
  const usedLabel=expired?"reset":shownUsed==null?"":wholePercent(shownUsed)+"%",usedText=expired?"reset":usedLabel?usedLabel+" used":"";
  const lastKnownAge=lastKnown?quotaAgeLabel(sampled)+" ago":"";
  return {measured,lastKnown,lastKnownAge,expired,sampledAt:sampled||null,hasValue:shownUsed!=null,absent:Boolean(item.absent===true&&used==null),usedPercent:shownUsed,usedLabel,usedText,resetTarget:hasReset&&parts.target!=null?Number(parts.target):null,
    tone:shownUsed==null||lastKnown?"":shownUsed>80?"err":shownUsed>50?"attn":"",day:!hasReset?"":parts.day,time:!hasReset?"":parts.time,countdown:hasReset?runwayCountdown:"",due:parts.due,
    // Keep the last-known age beside each independently rendered quota value.
    stale:"",
    tip:(provider.name==="Claude"&&provider.identityVerified!==true?"Account unverified · ":provider.name==="Claude"&&provider.identityLabel?provider.identityLabel+" · ":"")+(lastKnown?"Last reported by "+provider.name+" "+lastKnownAge+(provider.name==="Claude"?CLAUDE_STALE_HINT:""):sampled&&measured?"Quota sample at "+clock(sampled):"")};
}
function clearRunwayArrival(el) {
  if(!el)return;
  clearTimeout(el._runwayArrivalTimer);el._runwayArrivalTimer=null;
  if(el._runwayArrivalEnd)el.removeEventListener?.('animationend',el._runwayArrivalEnd);
  el._runwayArrivalEnd=null;el.classList?.remove('runway-row-enter');
}
function runwayArrivalEnter(el) {
  if(!el||reducedMotion()||state.sourceSwitching||document.body?.classList?.contains?.('notch-opening')||Date.now()<state.startupCalmUntil)return;
  clearRunwayArrival(el);el.classList.add('runway-row-enter');
  const finish=event=>{if(event&& (event.target!==el||event.animationName!=='runway-row-arrival'))return;clearRunwayArrival(el);};
  el._runwayArrivalEnd=finish;el.addEventListener?.('animationend',finish);
  el._runwayArrivalTimer=setTimeout(()=>finish(),350);
}
function runwayMotionOnce(el,className,animationName,targetSelector=null) {
  if(!el||reducedMotion()||Date.now()<state.startupCalmUntil)return;
  el._runwayMotionHandlers||=new Map();
  const previous=el._runwayMotionHandlers.get(className);if(previous){el.removeEventListener?.('animationend',previous.finish);el.removeEventListener?.('animationcancel',previous.cancel);}
  el.classList?.remove(className);void el.offsetWidth;
  const pending=targetSelector?new Set(el.querySelectorAll?.(targetSelector)||[]):null;
  if(pending&&!pending.size){el._runwayMotionHandlers.delete(className);return;}
  let cancel;
  const finish=event=>{
    if(event?.animationName!==animationName)return;
    if(pending){if(!pending.has(event.target))return;pending.delete(event.target);if(pending.size)return;}
    el.classList?.remove(className);el.removeEventListener?.('animationend',finish);el.removeEventListener?.('animationcancel',cancel);el._runwayMotionHandlers.delete(className);
  };
  cancel=event=>{if(event?.animationName!==animationName)return;el.classList?.remove(className);el.removeEventListener?.('animationend',finish);el.removeEventListener?.('animationcancel',cancel);el._runwayMotionHandlers.delete(className);};
  el._runwayMotionHandlers.set(className,{finish,cancel});el.addEventListener?.('animationend',finish);el.addEventListener?.('animationcancel',cancel);el.classList?.add(className);
}
function runwayExit(el) {
  if(!el)return;
  if(reducedMotion()||Date.now()<state.startupCalmUntil||el.getClientRects&&el.getClientRects().length===0){el.remove();return;}
  el._leaving=true;clearRunwayArrival(el);el.classList?.add('runway-exit');
  const finish=event=>{if(event?.animationName!=='runway-row-exit')return;el.removeEventListener?.('animationend',finish);el.removeEventListener?.('animationcancel',finish);el.remove();scheduleNotchSize();};
  el.addEventListener?.('animationend',finish);el.addEventListener?.('animationcancel',finish);
  setTimeout(()=>{if(el.isConnected)finish({animationName:'runway-row-exit'});},250);
}
// Resets the provider granted but the user has not spent yet; the soonest expiry leads the tooltip.
function bankedResetView(banked) {
  const reported=safeNumber(banked?.available)||0;if(reported<1)return {text:"",tip:""};
  // A cached or restored snapshot can outlive a reset's expiry, so expired entries are dropped here too.
  const listed=Array.isArray(banked.items)?banked.items:[],items=listed.filter(item=>{const at=safeNumber(item?.expiresAt);return at==null||at*1000>Date.now();});
  const held=item=>safeNumber(item?.count)||1,sum=list=>list.reduce((total,item)=>total+held(item),0);
  const count=Math.round(reported)-(sum(listed)-sum(items));if(count<1)return {text:"",tip:""};
  const lines=items.map(item=>{const at=safeNumber(item?.expiresAt);return (held(item)>1?held(item)+" × ":"")+String(item?.title||"Limit reset")+(at?" · expires "+new Date(at*1000).toLocaleDateString([], {month:"short",day:"numeric"}):"");});
  return {text:String(count),tip:Math.round(count)+" banked reset"+(count===1?"":"s")+(lines.length?": "+lines.join("; "):"")};
}
// The count is a button only where a reset can be used from here, or one still has something to say.
function renderBankedReset(node,provider) {
  if(!node)return;
  const banked=provider.bankedResets,view=bankedResetView(banked),pending=banked?.pending===true,name=String(provider.name||'');
  const usable=(banked?.canUse===true||pending)&&(Boolean(view.text)||pending)&&typeof window.pywebview?.api?.reset_offer==='function';
  const tag=usable?'BUTTON':'SPAN';
  if(node.tagName&&node.tagName!==tag&&node.replaceWith){
    const next=document.createElement(tag.toLowerCase()),focused=document.activeElement===node;
    next.id=node.id;next.className='rr-banked';
    if(usable){next.type='button';next.dataset.action='use-reset';next.dataset.provider=name.toLowerCase();}
    node.replaceWith(next);node=next;if(focused&&usable)node.focus?.({preventScroll:true});
  }
  if(node.textContent!==view.text)node.textContent=view.text;
  attr(node,'aria-label',usable?(view.text?'Use a '+name+' reset. '+view.tip:'Check your '+name+' reset'):view.tip);
  node.hidden=!view.text&&!usable;
}
const PACE_PATHS={fast:['var(--red)','M1.5 12 6 7.5l3 3L14.5 5M10.7 4.5h3.8v3.8','Too fast'],even:['#3df0a2','M1.5 8h13M11.3 4.8 14.5 8l-3.2 3.2','On pace'],close:['#3df0a2','M1.5 8h13M11.3 4.8 14.5 8l-3.2 3.2','Close to pace'],slow:['#8fb4ff','M1.5 4 6 8.5l3-3 5.5 5.5M10.7 11.5h3.8V7.7','Slow, room to spare']};
// Percent of the window gone, which is also the use to expect by now at an even pace. Null without a live reading.
function windowGone(view,key) {
  if(!view.hasValue||view.lastKnown||view.blocked||view.expired||!view.resetTarget)return null;
  const length=(key==='fiveHour'?300:10080)*60000,left=view.resetTarget-clockNow();
  return left>0&&left<=length?100*(length-left)/length:null;
}
// Share used against share of the window gone, both at the time of the reading. Under 5% of the window gone it would be a guess.
function paceHTML(view,key) {
  if(windowGone(view,key)===null||!view.sampledAt)return '';
  const {gone,ratio}=limitPace(view.usedPercent,view.sampledAt,view.resetTarget,key);if(gone<5)return '';
  const [colour,path,label]=PACE_PATHS[ratio>1.1?'fast':ratio>1?'close':ratio<.85?'slow':'even'];
  const text=label+': '+wholePercent(view.usedPercent)+'% used, '+Math.round(gone)+'% of the time gone';
  return '<svg class="rr-pace" viewBox="0 0 16 16" role="img" aria-label="'+esc(text)+'" style="stroke:'+colour+'"><path d="'+path+'"/></svg>';
}
// Tooltips say the one thing the strip does not show; screen readers get the full sentence.
function quotaHint(provider,view) {
  if(view.blocked)return 'Weekly limit used up';
  const claude=provider.name==='Claude',unverified=claude&&provider.identityVerified!==true;
  // A last-known cell shows no countdown, so the tooltip keeps it.
  if(view.lastKnown)return [view.countdown?(view.countdown==='due'?'Reset due':'Resets in '+view.countdown):'',unverified?'Account unverified':claude?'Updates when Claude next reports':''].filter(Boolean).join('\n');
  if(unverified)return 'Account unverified';
  const sampled=/Quota sample at (.+)$/.exec(view.tip);
  return [claude?provider.identityLabel:'',sampled?'Sampled '+sampled[1]:''].filter(Boolean).join('\n');
}
function renderResets(providers) {
  const oneLimit=providers.length===1&&Boolean(policyForSources(state.snapshot));
  if(notch.oneLimit!==oneLimit){notch.oneLimit=oneLimit;cls(document.body,'one-limit',oneLimit);scheduleNotchSize();}
  const node=$("#resets"),weeklyNode=$("#weekly-resets");if(!node)return;
  const shape=providers.map(p=>p.name).join("|");
  node.dataset.providerCount=String(providers.length);if(weeklyNode)weeklyNode.dataset.providerCount=String(providers.length);
  if(node.dataset.shape!==shape) {
    node.dataset.shape=shape;
    const markup=key=>providers.map((p,i)=>{
      const id="r"+i+"-"+key,providerClass=p.name==="Claude"?"provider-claude":"provider-codex";
      return '<div id="'+id+'-row" class="rr rr-'+key+' '+providerClass+'"><div class="rr-head"><span class="rr-label">'+(key==="fiveHour"?"5-hour":"Weekly")+'</span><span class="rr-provider" id="'+id+'-name">'+esc(p.name)+'</span>'+
        (key==="fiveHour"?'<button class="greet t-mute" id="'+id+'-greet" data-action="watcher" data-provider="'+esc(p.name)+'" aria-label="'+esc(p.name)+' auto-greet status"><i></i></button>':'')+
        '<span class="rr-stale" id="'+id+'-stale"></span>'+(key==="weekly"?'<span class="rr-banked" id="'+id+'-banked" hidden></span>':'')+'<span class="rr-left" id="'+id+'-left"><span class="rr-value"><b>\uFFFD</b><i>used</i></span></span></div>'+
        '<div class="rr-moment"><span class="rr-day" id="'+id+'-day"></span><span class="rr-time" id="'+id+'-time">\uFFFD:\uFFFD</span><span class="rr-cd" id="'+id+'-cd"></span></div>'+
        '<div class="meter" role="progressbar" aria-label="'+(key==="fiveHour"?"5-hour":"weekly")+' limit used" aria-valuemin="0" aria-valuemax="100" id="'+id+'-meter"><i id="'+id+'-bar"></i></div></div>';
    }).join("");
    node.innerHTML=markup("fiveHour");if(weeklyNode)weeklyNode.innerHTML=markup("weekly");
  }
  providers.forEach((p,i)=>["fiveHour","weekly"].forEach(key=>{
    const id="#r"+i+"-"+key,view=resetView(p,key),row=$(id+"-row"),hint=quotaHint(p,view);describe(row,hint);
    const set=(suffix,text)=>{const el=$(id+suffix);if(el&&el.textContent!==text)el.textContent=text;};
    const unavailable=!view.hasValue&&!view.expired&&!view.blocked,unavailableLabel=unavailable?(view.absent?'No '+(key==='fiveHour'?'5-hour':'weekly')+' limit on this plan':'No live reading for '+String(p.name||'provider')+(p.name==='Claude'?CLAUDE_STALE_HINT:'')):'';
    const out=view.hasValue&&!view.lastKnown?runOutText(limitWindow(p,key)):null,left=$(id+"-left"),readingLabel=view.hasValue?String(p.name||'Provider')+' '+(key==='fiveHour'?'5-hour':'Weekly')+': '+wholePercent(view.usedPercent)+'% used'+(view.countdown?(view.countdown==='due'?', reset due':', resets in '+view.countdown):'')+'.'+(out?' '+out.sentence:'')+(view.lastKnown?' Last reported '+view.lastKnownAge+'.'+(p.name==='Claude'?CLAUDE_STALE_HINT:''):''):'';if(left){const html=view.blocked?'<span class="rr-value"><b>blocked</b><i></i></span>':view.hasValue?'<span class="rr-value"><b>'+esc(view.usedLabel)+'</b><i>'+esc(view.lastKnown?view.lastKnownAge:'used')+'</i>'+paceHTML(view,key)+(out?'<span class="rr-out" aria-hidden="true">'+out.short+'</span>':'')+'</span>':view.expired?'<span class="rr-reset-label">reset</span>':'<span class="rr-value"><span class="rr-provider">'+esc(p.name)+'</span><b>—</b><i></i></span>';const accessible=view.blocked?String(p.name||'Provider')+' 5-hour: '+view.tip+'.':view.hasValue?readingLabel:unavailable?unavailableLabel:'',labelled=html+(accessible?'<span class="sr-only">'+esc(accessible)+'</span>':'');if(left._html!==labelled||!left.innerHTML){left.innerHTML=labelled;left._html=labelled;}}
    set("-day",view.day);set("-time",view.time);set("-cd",view.lastKnown?'':view.countdown);set("-stale",view.stale);
    put(left,"className","rr-left"+(unavailable?" is-unavailable":"")+(view.lastKnown?" last-known":"")+(view.tone?" t-"+view.tone:""));describe(left,!unavailable?hint:view.absent?unavailableLabel:p.name==='Claude'?'Waiting for Claude to report':'No live reading');
    const cd=$(id+"-cd");if(cd){put(cd,"className","rr-cd"+(view.due?" t-attn":"")+(view.lastKnown?" last-known":""));const countdownText=view.countdown||'',visibleCountdown=view.lastKnown?'':countdownText;if(cd.textContent!==visibleCountdown)cd.textContent=visibleCountdown;describe(cd,countdownText&&view.lastKnown?'Resets in '+countdownText:'');attr(cd,'aria-hidden',String(!visibleCountdown));}
    const meter=$(id+"-meter");if(meter){const gone=windowGone(view,key);if(gone!==null)meter.style?.setProperty?.('--gone',gone.toFixed(1)+'%');put(meter,"className","meter"+(view.lastKnown?" last-known":"")+(gone!==null?" has-expected":""));if(view.blocked){meter.removeAttribute?.('aria-valuenow');attr(meter,'aria-valuetext',view.tip);meter.removeAttribute?.('aria-hidden');}else if(!view.hasValue){meter.removeAttribute?.('aria-valuenow');meter.removeAttribute?.('aria-valuetext');meter.setAttribute?.('aria-hidden','true');}else{attr(meter,"aria-valuenow",String(wholePercent(view.usedPercent)));attr(meter,'aria-valuetext',(view.lastKnown?"Last known: ":"")+wholePercent(view.usedPercent)+"% used");meter.removeAttribute?.('aria-hidden');}}
    const bar=$(id+"-bar");if(bar){const width=view.blocked?"100%":(view.usedPercent??0)+"%";if(bar.style.width!==width)bar.style.width=width;put(bar,"className",view.blocked?"is-blocked":view.lastKnown?"last-known":view.tone?"t-"+view.tone:"");}
    if(key==="fiveHour"){const dot=$(id+"-greet"),w=watcherTone(state.watcher,p.name);if(dot){dot.className="greet t-"+w.tone;attr(dot,"aria-label",p.name+" auto-greet status"+(w.tip?": "+w.tip:""));}}
    else renderBankedReset($(id+"-banked"),p);
  }));
  renderGreeterStatus(providers);
}
function renderGreeterStatus(providers) {
  const node=$("#runway-greeter-status");if(!node)return;
  const provider=providers.find(p=>p.name==="Codex"),watcher=state.watcher,w=watcher?.providers?.Codex;
  if(!provider||!watcher||!w){node.textContent="";node.className="greeter-status muted";return;}
  const automationOff=w.automationMode==="off"||w.phase==="off";
  const offPollError=w.lastPollError,offPersistenceError=watcher.persistenceError;
  const error=automationOff?(watcher.persistenceError||w.lastPollError):(watcher.persistenceError||w.lastPollError||w.lastError);
  const attempted=stamp(w.lastAttemptAt||w.lastTriggerAt);
  let label;
  if(automationOff)label=offPollError?"Auto-greet off · Quota check error":offPersistenceError?"Auto-greet off · Status not saved":"Auto-greet off";
  else if(w.needsLogin||w.phase==="needs_login")label="Sign-in needed";
  else if(error)label=watcher.persistenceError?"Greeter state not saved":w.lastPollError?"Quota check error":"Greeter error";
  else if(!watcher.enabled||!watcher.running)label="Greeter stopped";
  else if(attempted)label="Last attempt "+runwayActivityAge({latest:attempted});
  else label="";
  node.textContent=label;node.className="greeter-status"+(error?" error":"");
  const why=automationOff?offPollError||offPersistenceError:error;
  describe(node,why?String(why).slice(0,80):automationOff?"Quota tracking continues":attempted?"Last attempt at "+clock(attempted):"");
}
document.addEventListener?.("pointerdown",event=>{const view=$("#dashboard-view");if(dashboardState.open&&view&&!view.contains?.(event.target))closeDashboard();});
/* ---------- chat rows (layer 1) ---------- */
function runwayContextPair(chat) {
  const tokens=safeNumber(chat.contextTokens),windowSize=safeNumber(chat.contextWindow),observed=stamp(chat.contextObservedAt),compacted=stamp(chat.compactionStartedAt);
  // A known window must be positive; an unknown window keeps the recorded tokens (shown as "tokens / —").
  const valid=Boolean((runwayCurrentEvidenceFresh()||chat.retainedRun===true)&&!chat.telemetryUnavailable&&!chat.metricsUnavailable&&chat.model&&chat.contextModel===chat.model&&observed&&observed<=Date.now()&&(windowSize==null||windowSize>0)&&tokens!=null&&(!compacted||observed>=compacted));
  return {tokens:valid?tokens:null,windowSize:valid?windowSize:null,observed:valid?observed:null};
}
function runwayContextDelta(chat,pair=runwayContextPair(chat)) {
  const observed=stamp(chat.contextDeltaObservedAt),delta=chat.contextDelta;
  return Boolean(pair.observed&&observed===pair.observed&&chat.contextModel===chat.model&&!chat.telemetryUnavailable&&!chat.metricsUnavailable&&typeof delta==='number'&&Number.isFinite(delta))?delta:null;
}
// Claude's prompt cache lasts an hour after the last request. A big chat left idle past that re-reads
// everything at full price, so its row comes back for the last ten minutes. 0 means nothing to warn about.
function coldLeft(chat) {
  if(chat.provider!=='Claude'||hasTreeParent(chat)||chat.telemetryUnavailable||chat.cacheTtlSeconds!==3600||chat.executionSource!=='hook'||
    normalizeStatus(chat.executionStatus)!=='idle'||chat.stateDetail!=='completed'||!runwayCurrentEvidenceFresh())return 0;
  if(!(runwayContextPair(chat).tokens>=100000))return 0;
  const left=stamp(chat.usageUpdatedAt)+3600000-Date.now();
  return left>0&&left<=600000?left:0;
}
// One token-size warning per row, strongest first. It takes the cache line's place, so nothing moves.
function costWarning(chat) {
  if(chat.provider!=='Claude')return null;
  const cold=coldLeft(chat);
  if(cold)return {text:'Cold in '+Math.ceil(cold/60000)+'m',tone:'attn',title:'The cache expires soon. After that the next message re-reads the whole chat at full price.'};
  const tokens=runwayContextPair(chat).tokens;
  if(tokens==null||!runwayRunning(chat)||runwayEffectiveStatus(chat)!=='running')return null;
  if(/^claude-haiku-5-5(?:$|[-\[])/i.test(chat.model)){
    if(tokens>100000)return {text:'5x price',tone:'err',title:'Haiku 5.5 costs five times more per token once a prompt passes 100K tokens.'};
    if(tokens>=80000)return {text:'5x at 100K',tone:'attn',title:'Haiku 5.5 costs five times more per token once a prompt passes 100K tokens.'};
    return null;
  }
  return !hasTreeParent(chat)&&tokens>200000?{text:'Past 200K',tone:'attn',title:'Every message re-reads this whole chat. Compact it or start a new one.'}:null;
}
function contextHTML(chat,warning=null) {
  const pair=runwayContextPair(chat),tokens=pair.tokens,windowSize=pair.windowSize;
  if(tokens==null)return '';
  const pct=windowSize>0?tokens*100/windowSize:null;
  const windowTone=pct==null?'':pct>75?'err':pct>50?'attn':'',tone=[windowTone,warning?.tone].includes('err')?'err':windowTone||warning?.tone||'';
  const delta=runwayContextDelta(chat,pair),deltaText=delta==null?'':'; change since previous sample '+(delta>0?'+':'')+fmt(delta)+' tokens';
  const title='Context occupancy: '+String(tokens)+' / '+(windowSize==null?'window size unknown':String(windowSize))+' tokens'+deltaText;
  return '<span class="ctx-tokens" role="img" aria-label="'+esc(title)+'"><span class="runway-context-fraction"><span class="runway-context-used'+(tone?' t-'+tone:'')+'">'+fmt(tokens)+'</span>'+(windowSize==null?'':'<span class="runway-context-separator"> / </span><span class="runway-context-total">'+fmt(windowSize)+'</span>')+'</span></span>';
}
function runwayStatus(chat, rolled=rollup(chat)) {
  if(rolled.word&&rolled.word!=="—")return rolled.word;
  const source=String(chat.sourceStatus||chat.status||"").toLowerCase();
  if((chat.status==="idle"||chat.status==="unknown")&&(stamp(chat.runEndedAt)||/complete|finished|success|\bdone\b/i.test(source+" "+String(chat.stateDetail||""))))return "Finished";
  if(chat.status==="idle")return "Idle";
  return chat.status==="unknown"?"Status unavailable":ownState(chat).word||"Idle";
}
function runwayActivityAge(chat) {
  if(!chat.latest)return "";
  const age=ageShort(chat.latest);return age==="now"?"now":age+" ago";
}
const runwayInstructionText = text => /^(?:#\s*)?(?:AGENTS\.md instructions|<INSTRUCTIONS>|<environment_context>|subagent\b|spawned\b)/i.test(String(text||'').trim());
const runwayRequest = chat => runwayInstructionText(chat.latestRequest)?'':chat.latestRequest||'';
function runwayCurrentSnippet(chat) {
  const runStarted=stamp(chat.activeRunStartedAt)||stamp(chat.stateSince);
  for(const [text,at] of [[chat.trackerUpdate,chat.trackerUpdateAt],[chat.latestUpdate,chat.latestUpdateAt]]) {
    const observedAt=stamp(at);
    if(!observedAt||observedAt>Date.now()||(runStarted&&observedAt<runStarted))continue;
    const snippet=trackerSnippet(text);
    if(snippet)return snippet;
  }
  return null;
}
const runwayAssignment = chat => runwayCurrentSnippet(chat)?.task||[chat.assignment,chat.objective,runwayRequest(chat)].find(text=>text&&!runwayInstructionText(text))||"";
function runwayStateNote(chat) {
  if(isAsking(chat))return "Waiting for your input in this chat.";
  if(chat.status==="failed")return chat.failureReason||chat.stateDetail||"This run failed; open the chat to inspect it.";
  if(chat.status==="compacting")return "Compacting context; recorded work may resume afterward.";
  if(chat.status==="quiet")return "No transcript writes for 3+ minutes; a long tool call may still be running.";
  if(chat.stateDetail==="inactive")return "No completion recorded and no transcript writes for 30+ minutes.";
  if(chat.status==="unknown")return "";
  return chat.dataError||"";
}
function runwayContextFactsHTML(chat) {
  const pair=runwayContextPair(chat),tokens=pair.tokens,windowSize=pair.windowSize;
  if(tokens==null||windowSize==null)return '';
  const pct=windowSize>0&&tokens!=null?tokens*100/windowSize:null;
  const tone=pct==null?'':pct>75?'err':pct>50?'attn':'';
  const over=tokens>windowSize,headroom=Math.abs(windowSize-tokens);
  const observed=pair.observed;
  return '<div class="facts runway-context-facts"><div><span class="f-l">Recorded usage</span><span class="f-v"><span class="runway-context-used'+(tone?' t-'+tone:'')+'">'+fmt(tokens)+'</span><span class="runway-context-separator"> / </span><span class="runway-context-total">'+fmt(windowSize)+'</span></span></div><div><span class="f-l">'+(over?'Over limit by':'Headroom')+'</span><span class="f-v'+(over?' t-err':'')+'">'+fmt(headroom)+'</span></div></div>';
}
function runwayDetailHTML(chat, agent=false) {
  const currentEvidence=runwayCurrentEvidenceFresh(),run=currentEvidence?runInfo(chat):null,note=currentEvidence?runwayStateNote(chat):'';
  const snippet=currentEvidence?trackerSnippet(chat.latestUpdate):null;
  const parent=hasTreeParent(chat)?(chat.root?.key===treeParentKey(chat)?chat.root:(chat.root?.descendants||[]).find(c=>c.key===treeParentKey(chat))):null;
  const owner=hasTreeParent(chat)?(parent?.title||chat.parentTitle):null;
  const metadata=[currentEvidence?runwayModelLabel(chat):'',currentEvidence&&chat.reasoningEffort?'Reasoning '+chat.reasoningEffort:null,run?'Run '+runSpan(run.seconds)+(run.live?' elapsed':' recorded'):null].filter(Boolean).join(' · ');
  const assignment=agent?runwayAssignment(chat):chat.objective;
  const workspace=chat.workspace||chat.root?.workspace;
  const update=snippet?Object.entries({Task:snippet.task,Doing:snippet.doing,Next:snippet.next,Blocked:snippet.blocked}).filter(([,value])=>value).map(([label,value])=>'<div class="runway-full-field"><span class="runway-field-label">'+label+'</span><div>'+esc(value)+'</div></div>').join(''):chat.latestUpdate?'<div class="runway-full-field"><span class="runway-field-label">Last recorded update'+(chat.latestUpdateAt?' · '+esc(runwayActivityAge({latest:stamp(chat.latestUpdateAt)})):'')+'</span><div>'+esc(chat.latestUpdate)+'</div></div>':'';
  return (note?'<div class="runway-state-note">'+esc(note)+'</div>':'')+
    (assignment?'<div class="runway-full-field"><span class="runway-field-label">'+(agent?'Assignment':'Objective')+'</span><div>'+esc(assignment)+'</div></div>':'')+
    (runwayRequest(chat)?'<div class="runway-full-field"><span class="runway-field-label">Request</span><div>'+esc(runwayRequest(chat))+'</div></div>':'')+
    update+
    runwayContextFactsHTML(chat)+(metadata?'<div class="meta">'+esc(metadata)+'</div>':'')+
    (workspace?'<div class="runway-full-field"><span class="runway-field-label">Workspace</span><bdi>'+esc(workspace)+'</bdi></div>':'')+
    (agent&&owner?'<div class="runway-owner">'+esc('Delegated by '+owner)+'</div>':'');
}
function rowHTML(chat) {
  const shown=shownAgents(chat);
  return runwayTelemetryHTML(chat,false,shown.size?foldFacts(treeOpen(chat.key),(chat.descendants||[]).filter(a=>shown.has(a.key))):null);
}
const RUNWAY_BRANCH_ICON='<svg class="runway-branch-icon" viewBox="0 0 12 12" aria-hidden="true"><circle cx="3" cy="2.5" r="1.4"/><circle cx="3" cy="9.5" r="1.4"/><circle cx="9" cy="3.5" r="1.4"/><path d="M3 3.9v4.2M9 4.9c0 1.9-2.6 1.6-5.2 3.2"/></svg>';
// A search shows everything it can match, open tree or not (see treeOpen). Nested levels open with their chat.
const foldFacts=(open,agents)=>({open,count:agents.length,failed:agents.filter(a=>runwayEffectiveStatus(a)==='failed'&&!runwayWaiting(a)).length});
function runwayFoldHTML(chat,fold) {
  if(!fold)return '';
  const count=fold.count+' agent'+(fold.count===1?'':'s'),failed=fold.failed?', '+fold.failed+' failed':'';
  // The arrow is a sign, after the whole label. On a chat it is also the keyboard's way in.
  const label=esc(count+failed),inside='<span class="runway-fold-count">'+count+'</span>'+(failed?'<span class="runway-fold-failed">'+failed+'</span>':'')+'<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M3.5 2 6.5 5 3.5 8"/></svg>';
  return hasTreeParent(chat)?'<span data-runway-slot="fold" class="runway-fold is-open" aria-label="'+label+'">'+inside+'</span>':'<button type="button" data-runway-slot="fold" class="runway-fold" data-action="fold" data-key="'+esc(chat.key)+'" aria-expanded="'+fold.open+'" aria-label="'+label+'">'+inside+'</button>';
}

/* ---------- stat strip (section N) ---------- */
function runwayStateElapsed(chat) {
  if(chat.retainedRun===true){const run=runInfo(chat);return run?runSpan(run.seconds):'—';}
  const execution=runwayExecutionView(chat);
  const status=runwayEffectiveStatus(chat);
  const waiting=runwayWaiting(chat);
  const candidates=execution&&!waiting?(status==='running'?[execution.since,chat.activeRunStartedAt,chat.runStartedAt,chat.firstSeenAt]:[execution.since,status==='failed'?chat.updatedAt:null]):[waiting?chat.pendingQuestionAt||(status==='needs-input'?chat.stateSince:null):chat.executionStatus===undefined?status==='compacting'?chat.compactionStartedAt||chat.stateSince:status==='running'?chat.stateSince||chat.activeRunStartedAt:chat.stateSince:['idle','failed'].includes(status)?chat.stateSince||(status==='failed'?chat.updatedAt:null):null];
  const now=Date.now(),since=candidates.map(stamp).find(value=>value&&value<=now+5000);
  return since?runSpan(Math.max(0,now-since)/1000):'—';
}
const runwayMessageDirection = chat => ({"parent-to-agent":"from parent","agent-to-parent":"to parent","agent-to-agent":"between agents"})[chat.latestMessageDirection]||'';
const runwayMessageAge = chat => { const sent=stamp(chat.latestMessageAt),age=Date.now()-sent;return runwayMessageDirection(chat)&&sent&&age>=0&&age<10000?age:null; };
const runwayAgentHasNewMessage = chat => runwayMessageAge(chat)!=null;
// macOS paths have no drive: the Mac app reports POSIX paths, and Claude hooks a bare folder name.
const MAC_HOST=/^Mac/i.test(globalThis.navigator?.platform||'');
function runwayWorkspacePath(workspace) {
  {const raw=String(workspace||'').trim();if(/^\//.test(raw))return raw.replace(/\/+$/,'')||'/';if(MAC_HOST&&raw&&!/[\\/:]/.test(raw))return raw;}
  const normalized=String(workspace||'').trim().replace(/\//g,'\\');
  const path=/^[A-Za-z]:\\+$/.test(normalized)?normalized.slice(0,3):normalized.replace(/\\+$/,'');
  // Show the absolute Windows location from its volume root. If telemetry is not
  // drive-qualified, do not imply a root that the provider did not report.
  return /^[A-Za-z]:\\/.test(path)?path:'';
}
function runwayWorkspaceLeaf(workspace) {
  const path=runwayWorkspacePath(workspace);
  return path?path.split(path.startsWith('/')?'/':'\\').at(-1)||path:'';
}
const runwayScratch = (chat,path) => {const kind=chat.workspace?chat.workspaceKind:chat.root?.workspaceKind;return kind!=='project'&&(['codex-chat','per-chat'].includes(kind)||/(?:^|[\\/])\.t3[\\/]scratch(?:[\\/]|$)/i.test(path||'')||chat.provider==='Claude'&&/^(?:[A-Z]:\\|\/)?scratch$/i.test(path||''));};
function runwayActivityMarkup(label,fullText=label) {
  if(!label)return '';
  return '<span data-runway-slot="activity" class="runway-workspace runway-activity" aria-label="'+esc(fullText)+'">'+esc(label)+'</span>';
}
function runwayActivityHTML(chat) {
  const evidence=runwayActivityEvidence(chat),labels={searching:'Searching',reading:'Reading',editing:'Editing',testing:'Testing',running_command:'In terminal',running_code:'Running code',inspecting:'In browser',coordinating:'Messaging',checking_data:'Checking data',using_tool:'Using a tool',waiting:'Tool running',reading_output:'Reading output',searching_web:'Searching web',thinking:'Thinking'};
  const activeChild=(chat.descendants||[]).some(child=>['running','compacting','waiting'].includes(runwayActivityEvidence(child).status));
  if(evidence.status==='running'&&evidence.activity){
    const {kind}=evidence.activity;let label=labels[kind];
    if(!label)return '';
    const paths=['reading','editing','searching'].includes(kind)&&Array.isArray(evidence.activity.files)?evidence.activity.files.filter(path=>typeof path==='string'&&path.trim()):[];
    if(paths.length){const names=paths.map(path=>path.replace(/\\/g,'/').split('/').filter(Boolean).at(-1)).filter(Boolean);return runwayActivityMarkup(label,(names.length?label+' '+names.join(', '):label)+' · '+paths.join('\n'));}
    return runwayActivityMarkup(label);
  }
  if(evidence.status==='running')return '';
  if(evidence.status==='compacting')return runwayActivityMarkup('Compacting');
  if(evidence.status==='waiting'||(runwayCurrentEvidenceFresh()&&runwayWaiting(chat)))return runwayActivityMarkup('Needs you','Waiting for input');
  if(['idle','failed','inactive'].includes(evidence.status)&&activeChild)return runwayActivityMarkup('Agents running');
  return '';
}
function runwayStatusGlyph(status) {
  if(status==='running')return '';  // the word and its colour already say it
  const type=status==='needs-input'?'waiting':status==='compacting'?'compacting':'other';
  const glyph=type==='waiting'?'<circle cx="6" cy="6" r="4.2"/><path d="M6 3.5v2.8M6 8.2h.01"/>':type==='compacting'?'<path d="M2 6a4 4 0 0 1 6.5-3.1M10 6a4 4 0 0 1-6.5 3.1"/><path d="M7.8 1.8h1v1M4.2 10.2h-1v-1"/>':'<path d="M3 6h6"/>';
  return '<svg class="runway-state-glyph is-'+type+'" viewBox="0 0 12 12" aria-hidden="true">'+glyph+'</svg>';
}
function runwayStatusDot(status,tone) {
  return '<svg class="runway-status-dot" width="8" height="8" viewBox="0 0 8 8" role="img" aria-label="'+esc(status)+'"><circle cx="4" cy="4" r="3.2"/></svg>';
}
// Orchestration job titles ("# [Project] Luna · task — long goal (continue #2)") become "Luna · task".
// Codex titles a thread with its whole first prompt; keep only the first line/heading.
function runwayFirstLine(title) {
  return String(title||'').trim().split(/\r?\n|\s#{2,}\s|\s(?:Goal|Stage):\s/)[0].trim();
}
function runwayCapTitle(title,max=72) {
  const text=runwayFirstLine(title);
  return text.length>max?text.slice(0,max-1).trimEnd()+'…':text;
}
function runwayJobTitle(title) {
  // '?' covers briefs whose '·'/'—' were lost to a non-UTF-8 pipe.
  const match=/^#?\s*\[[^\]]{1,40}\]\s*(Luna|Sol|Haiku|Opus|Sonnet|Builder|Engineer|Scout)\s*[·?•|:]\s*(.+)$/i.exec(runwayFirstLine(title));
  if(!match)return null;
  const task=match[2].split(/\s+[—–?]\s+|\s+-\s+|\s*\((?:continue|retry)\b/i)[0].trim();
  return task?match[1]+' · '+runwayCapTitle(task,40):null;
}
function runwayTitle(chat,agent=false) {
  const job=runwayJobTitle(chat.title)||(agent?runwayJobTitle(chat.agentName):null);
  let title=String(agent?agentLabel(chat):chat.title||'Untitled');
  if(job)return job;
  if(!agent)return runwayCapTitle(title)||'Untitled';
  const project=runwayWorkspaceLeaf(chat.workspace||chat.root?.workspace);
  title=title.replace(/^\[(?:Memoir|Token Tracker)\]\s+(?:Builder|Engineer|Scout)\s*[·:—-]\s*/i,'');
  for(const role of ['sol','luna']) {
    const prefix=project+' '+role+' ';
    if(project&&title.toLowerCase().startsWith(prefix.toLowerCase()))title=title.slice(prefix.length).replace(/^(?:builder|engineer|scout)\s*[·:—-]?\s*/i,'');
  }
  return runwayCapTitle(title||chat.title)||'Untitled';
}
function runwayTelemetryHTML(chat,agent=false,fold=null) {
  const currentEvidence=runwayCurrentEvidenceFresh()||chat.retainedRun===true;
  const st=ownState(chat);
  // A waiting subagent counts as a working one here.
  const childActive=(chat.descendants||[]).some(runwayActive);
  const ownCurrent=runwayWaiting(chat)||runwayRunning(chat)||(!runwayTerminated(chat)&&recentFail(chat));
  const effectiveStatus=runwayEffectiveStatus(chat);
  const tone=runwayWaiting(chat)?'attn':effectiveStatus==='compacting'&&runwayRunning(chat)?'info':runwayRunning(chat)?'live':effectiveStatus==='failed'?'mute':ownCurrent?'err':childActive?'live':'mute';
  const statusMissing=(chat.status===undefined||chat.status===null||String(chat.status).trim()==='')&&chat.executionStatus===undefined;
  const statusUnavailable=!currentEvidence||((chat.status==='unknown'||statusMissing||chat.statusSource==='unavailable')&&!childActive&&!runwayRunning(chat));
  const status=chat.retainedRun===true&&chat.stateDetail==='stopped'?'Stopped':statusUnavailable?(currentEvidence?'Status unknown':''):runwayWaiting(chat)?'Waiting':!ownCurrent&&childActive?'Agents running':runwayRunning(chat)?effectiveStatus==='compacting'?'Compacting':'Running':chat.executionStatus!==undefined?effectiveStatus==='needs-input'?'Waiting':effectiveStatus==='idle'?'Idle':effectiveStatus==='failed'?runwayStatus({...chat,status:'failed'},ownState({...chat,status:'failed'})):'':runwayStatus(chat,st);
  const modelText=runwayModelLabel(chat);
  const modelChanged=runwayModelRecentlyChanged(chat);
  const modelEvent=state.modelVersions.get(chat.key||[chat.provider,chat.id].join(':'))?.highlightEventAt;
   const modelColor=chat.provider==='Claude'?'is-claude-model':'is-codex-model';
   const modelName=currentEvidence&&modelText&&chat.model&&!chat.telemetryUnavailable?'<span data-runway-slot="model-name" class="runway-model-name '+modelColor+(modelChanged?' model-changed':'')+'"'+(modelChanged&&modelEvent?' data-model-change-at="'+modelEvent+'"':'')+'>'+esc(modelText)+'</span>':'';
   const modelHTML=modelName||fold?'<span data-runway-slot="model" class="runway-telemetry-model">'+modelName+runwayFoldHTML(chat,fold)+'</span>':'';
  const directionText=runwayMessageDirection(chat);
  const statusCode=runwayWaiting(chat)?'needs-input':effectiveStatus;
  const messageCapable=Boolean(agent&&hasTreeParent(chat)),hasRecentMessage=currentEvidence&&messageCapable&&runwayAgentHasNewMessage(chat);
  const messageAge=hasRecentMessage?runwayMessageAge(chat):null,messageAt=hasRecentMessage?stamp(chat.latestMessageAt):0;
  const messageContents=hasRecentMessage?'<span data-runway-slot="message" class="runway-message-indicator" data-message-at="'+messageAt+'" style="--message-age:-'+Math.max(0,messageAge||0)+'ms" aria-label="Recent message'+(directionText?' · '+directionText:'')+'">'+ICON.message+'<span class="runway-message-dots" aria-hidden="true"><i></i><i></i><i></i></span></span>':'';
  const messageLane='<span data-runway-slot="message-lane" class="runway-message-slot">'+messageContents+'</span>';
  const activityHTML=runwayActivityHTML(chat);
  const displayTitle=runwayTitle(chat,agent);
  const resumeBadge=Number.isSafeInteger(chat.resumeCount)&&chat.resumeCount>=2?'<span class="runway-resume-badge" aria-label="Resumed '+chat.resumeCount+' times">\u21bb'+chat.resumeCount+'</span>':'';
  const fullTitle=agent?agentLabel(chat):runwayFirstLine(chat.title||'Untitled');
  const titleHTML='<span data-runway-slot="title" class="'+(agent?'runway-agent-name':'r-title')+'" aria-label="'+esc(fullTitle)+'">'+'<span data-runway-slot="label" class="runway-agent-label">'+esc(displayTitle)+'</span>'+resumeBadge+messageLane+'</span>';
  const warning=costWarning(chat),context=contextHTML(chat,warning),cold=!childActive&&coldLeft(chat)>0;
  const waitingTarget=runwayWaiting(chat)?chat:null;
  const waitingLabel=waitingTarget?(isCodexChat(waitingTarget)?'Open waiting chat to answer ':'Show question for ')+(waitingTarget.title||runwayTitle(waitingTarget,hasTreeParent(waitingTarget))):'';
  {
    const stateIcon=status==='Agents running'||cold?'':runwayStatusGlyph(status==='Waiting'?'needs-input':status==='Compacting'?'compacting':status==='Running'||status==='Agents running'?'running':statusCode);
    // An idle row is only here to warn, so it says how long the chat has been idle.
    const visibleStatus=cold&&status==='Idle'&&stamp(chat.executionTerminalAt)?'Idle '+Math.floor((Date.now()-stamp(chat.executionTerminalAt))/60000)+'m':status;
     const stateContent=status?((status==='Waiting'&&waitingTarget?stateIcon+'<button class="runway-state-word runway-waiting-link" data-action="runway-question" data-key="'+esc(waitingTarget.key)+'" aria-label="'+esc(waitingLabel)+'">Waiting</button>':stateIcon+'<span class="runway-state-word">'+esc(visibleStatus)+'</span>')):'';
    const treeAnchor='<span data-runway-slot="tree-anchor" class="runway-name-status runway-refined-tree-anchor t-'+tone+'" aria-hidden="true">'+(status?runwayStatusDot(status,tone):'')+'</span>';
    const elapsedTarget=ownCurrent||chat.retainedRun===true?chat:null;
    const elapsed=currentEvidence&&elapsedTarget&&!statusUnavailable?runwayStateElapsed(elapsedTarget):'';
    // Subagents: the name dot carries the status, so the status column shows the timer in the dot's tone instead of a word.
    // A waiting subagent's timer stays the control that opens its question.
    const agentElapsedHTML=elapsed?'<span data-runway-slot="elapsed" class="runway-refined-elapsed">'+esc(elapsed)+'</span>':'';
    const agentStateContent=status==='Waiting'&&waitingTarget?'<button class="runway-waiting-link runway-status-timer" data-action="runway-question" data-key="'+esc(waitingTarget.key)+'" aria-label="'+esc(waitingLabel)+'">'+(agentElapsedHTML||'Waiting')+'</button>':agentElapsedHTML?'<span class="runway-status-timer">'+agentElapsedHTML+'<span class="sr-only"> '+esc(status)+'</span></span>':'';
    // Parents and subagents share one status cell: a tone-coloured timer when there is one, the word otherwise.
    const timerMode=agent||(Boolean(agentElapsedHTML)&&elapsed!=='—'&&['Running','Waiting','Compacting'].includes(status));
    const request=chat.lastRequest||chat.latestRequest||{},input=safeNumber(request.input),cached=safeNumber(request.cached);
    const cachePercent=currentEvidence&&!chat.telemetryUnavailable&&!chat.metricsUnavailable&&input>0&&cached!=null?Math.round(cached*100/input):null;
    const workspace=chat.workspace||chat.root?.workspace,workspacePath=runwayWorkspacePath(workspace),workspaceLeaf=runwayWorkspaceLeaf(workspace);
    const inherited=!chat.workspace&&Boolean(chat.root?.workspace);
    const workspaceLabel=(chat.workspaceKind==='codex-chat'?'Per-chat working folder, not a project checkout: ':inherited?'Inherited workspace: ':'Workspace: ')+workspacePath;
    // Drive first, one line: the leaf keeps the drive as its start and truncates at the end.
    const drive=/^[A-Za-z]:[\\/]/.test(workspacePath)?workspacePath.slice(0,2):'';
    const leaf=runwayScratch(chat,workspacePath)?'scratch':workspaceLeaf;
    // The branch says which work this is; the folder is the fallback, and a screen reader hears both.
    const branch=typeof chat.branch==='string'?chat.branch.trim():'';
    const cleanPath=branch?'<span data-runway-slot="workspace" class="runway-workspace" aria-label="'+esc((isCodexChat(chat)?'Branch when this session started: ':'Branch: ')+branch+(workspacePath?'. '+workspaceLabel:''))+'">'+RUNWAY_BRANCH_ICON+'<span class="runway-path-leaf">'+esc(branch).replace(/[\/_.]/g,'$&<wbr>')+'</span></span>':workspacePath&&leaf?'<span data-runway-slot="workspace" class="runway-workspace" aria-label="'+esc(workspaceLabel)+'"><span class="runway-path-leaf">'+esc(drive&&!runwayScratch(chat,workspacePath)?drive+' ':'')+esc(leaf)+'</span></span>':'';
    const contextValue=context?'<span data-runway-slot="context" class="runway-refined-context">'+context+'</span>':'';
    // Without a token count the cache share has nothing to be a share of.
    // A coloured token count says why in the same colour: the cost warning, else how full the window is.
    const pair=runwayContextPair(chat),full=pair.tokens!=null&&pair.windowSize>0?Math.round(pair.tokens*100/pair.windowSize):null;
    const windowTone=full==null?'':pair.tokens*100/pair.windowSize>75?'err':pair.tokens*100/pair.windowSize>50?'attn':'';
    const reasonTone=warning?.tone==='err'||windowTone==='err'?'err':warning?.tone||windowTone;
    // Past the model's window both facts share the second line, each in its own colour.
    const over=pair.tokens!=null&&pair.windowSize>0&&pair.tokens>pair.windowSize;
    const overValue=!over||!context?'':'<span data-runway-slot="cache" class="runway-refined-cache t-err'+(warning?' is-over-cost':'')+'" role="img" aria-label="'+esc('Over this model\u2019s context limit.'+(warning?' '+warning.title:''))+'">'+(warning?'Over \u00b7 <span class="runway-context-cost t-'+warning.tone+'">'+esc(warning.text)+'</span>':'Over limit')+'</span>';
    const cacheValue=!context?'':over?overValue:warning?'<span data-runway-slot="cache" class="runway-refined-cache t-'+reasonTone+'" role="img" aria-label="'+esc(warning.text+'. '+warning.title)+'">'+esc(warning.text)+'</span>':windowTone?'<span data-runway-slot="cache" class="runway-refined-cache t-'+windowTone+'"'+(cachePercent==null?'':' role="img" aria-label="'+full+'% full. Cache '+cachePercent+'%"')+'>'+full+'% full</span>':cachePercent==null?'':'<span data-runway-slot="cache" class="runway-refined-cache">Cache '+cachePercent+'%</span>';
    // A root's status column already says Compacting / Waiting / Agents running; don't repeat it as activity.
    const visibleActivityHTML=!timerMode&&status&&[['Compacting'],['Needs you','Waiting for input'],['Agents running']].some(words=>activityHTML===runwayActivityMarkup(...words))?'':activityHTML;
    // With no start time there is no timer, and both words would land in one cell. The activity already says it runs.
    const rootState=status==='Running'&&visibleActivityHTML?'<span class="sr-only">'+stateContent+'</span>':stateContent;
    // Never a silent blank: an active run without a usable sample shows a quiet dash.
    const awaitingSample=!contextValue&&!cacheValue&&ownCurrent&&currentEvidence&&!chat.telemetryUnavailable;
    const tokenPlaceholder=awaitingSample?'<span class="runway-refined-context t-mute" role="img" aria-label="'+(status==='Compacting'?'The token count returns with the next reply':'No usable context sample yet for this run')+'">—</span>':'';
    const failed=effectiveStatus==='failed'&&!runwayWaiting(chat)&&!runwayRunning(chat);
    const provider=chat.provider==='Claude'?'cl':'cx';
    const lit=runwayWaiting(chat)?' is-live is-wait':['live','info','attn'].includes(tone)?' is-live':'';
    const lamps=['wash','edge'].map(kind=>'<i data-runway-slot="'+kind+'" class="runway-lamp runway-'+kind+' '+provider+lit+'" style="'+glowStyle(chat.key)+'" aria-hidden="true"><b></b></i>').join('');
     return '<div class="runway-refined-row" data-runway-slot="row">'+treeAnchor+'<span class="runway-refined-title">'+titleHTML+modelHTML+'</span>'+(timerMode?'':'<span data-runway-slot="timing" class="runway-refined-timing"><span data-runway-slot="elapsed" class="runway-refined-elapsed"'+(failed&&elapsed&&elapsed!=='—'?' data-ago="true"':'')+'>'+esc(elapsed||'')+'</span></span>')+'<span data-runway-slot="status" class="runway-refined-status t-'+tone+'" data-own-waiting="'+runwayWaiting(chat)+'" data-failed="'+failed+'">'+(timerMode?agentStateContent:rootState)+'</span><span data-runway-slot="activity-column" class="runway-refined-activity">'+visibleActivityHTML+'</span><span data-runway-slot="path-column" class="runway-refined-path">'+(agent?'':cleanPath)+'</span><span data-runway-slot="tokens" class="runway-refined-tokens">'+contextValue+cacheValue+tokenPlaceholder+'</span>'+lamps+'</div>';
  }
}

function runwayQuestionPopover(chat) {
  if(!runwayCurrentEvidenceFresh()||chat?.telemetryUnavailable)return '';
  if(!chat||!runwayWaiting(chat))return '';
  if(!isCodexChat(chat)&&!chat.pendingQuestion)return '<div class="runway-question-panel"><button class="runway-question-close" data-action="close-popover" aria-label="Close">×</button><div class="runway-question-full">Waiting for your approval in Claude.</div></div>';
  if(!chat.pendingQuestion)return '';
  if(!isCodexChat(chat)){
    const command=resumeCommand(chat);
    return '<div class="runway-question-panel"><button class="runway-question-close" data-action="close-popover" aria-label="Close question">×</button><div class="runway-question-full">'+richText(chat.pendingQuestion)+'</div>'+plainOptionsHTML(chat.pendingOptions)+(command?'<button class="q-open" data-action="copy" data-copy="'+esc(command)+'" aria-label="'+esc('Copy resume command: '+command)+'">'+ICON.copy+'<span>Copy resume command</span>'+ICON.check+'</button>':'')+'</div>';
  }
  const choices=(chat.pendingOptions||[]).length?optionsHTML(chat.pendingOptions,chat.id):'<button class="q-open" data-action="open" data-thread="'+esc(chat.id)+'">'+ICON.open+'<span>Open in Codex to answer</span>'+ICON.check+'</button>';
  return '<div class="runway-question-panel"><button class="runway-question-close" data-action="close-popover" aria-label="Close question">×</button><div class="runway-question-full">'+richText(chat.pendingQuestion)+'</div>'+choices+'</div>';
}
function statStripHTML(stats, {live, fin=false, lead=""}={}) {
  const num=(value,label,cls)=>'<span class="s '+cls+'"><b>'+(value==null?"—":esc(value))+'</b> <i>'+label+'</i></span>';
  let time='<span class="s s-time">—</span>';
  if(stats.run)time=live?'<span class="s s-time live">'+ICON.clock+runSpan(stats.run)+'</span>':'<span class="s s-time">ran '+runSpan(stats.run)+'</span>';
  return '<span class="ss'+(live?" live":" dim")+(fin?" fin":"")+(lead?" lead":"")+'">'+lead+num(stats.tokens==null?null:fmt(stats.tokens),"tok","s-tok")+num(stats.tools,"tools","s-tool")+filesHTML(stats)+time+'</span>';
}
// Git-style net file changes, as Codex shows diffs: +created (green) ~modified −deleted (red).
function filesHTML(stats) {
  const c=stats.changes;
  if(!c)return '<span class="s s-file"><b>'+(stats.files==null?"—":esc(stats.files))+'</b> <i>files</i></span>';
  const part=(n,sign,cls,word)=>'<b class="fc '+cls+(n?"":" zero")+'" aria-label="'+n+" "+word+'">'+sign+n+'</b>';
  return '<span class="s s-file">'+part(c.created,"+","fc-add","created")+part(c.modified,"~","fc-mod","modified")+part(c.deleted,"−","fc-del","deleted")+' <i>files</i></span>';
}
function agentStats(chat) {
  const run=runInfo(chat),fc=chat.fileChanges;
  const changes=fc&&typeof fc==="object"?{created:safeNumber(fc.created)||0,modified:safeNumber(fc.modified)||0,deleted:safeNumber(fc.deleted)||0}:null;
  return {tokens:safeNumber(chat.tokens),tools:safeNumber(chat.toolCalls),files:safeNumber(chat.filesEdited),changes,run:run?.seconds??null,live:Boolean(run?.live)||chat.status==="running"||chat.status==="compacting"};
}
function totalStats(agents) {
  const stats=agents.map(agentStats);
  const sum=field=>knownSum(stats.map(s=>s[field]));
  const withChanges=stats.filter(s=>s.changes);
  const changes=withChanges.length?["created","modified","deleted"].reduce((acc,k)=>(acc[k]=withChanges.reduce((n,s)=>n+s.changes[k],0),acc),{}):null;
  return {tokens:sum("tokens"),tools:sum("tools"),files:sum("files"),changes,run:sum("run"),live:stats.some(s=>s.live)};
}
// A strip that just went from running to finished cross-fades once.
function noteLiveness(chat, live) {
  const was=state.agentLive.get(chat.key);
  state.agentLive.set(chat.key,live);
  if(was&&!live)state.finishedAt.set(chat.key,Date.now());
  return Date.now()-(state.finishedAt.get(chat.key)||0)<1000;
}
// The tray is a live control surface, not agent history. Never retain completed or failed children.
// Auto-review/guardian sessions are internal bookkeeping; surface them only when they need a reply.
const runwayActionable = a => runwayCurrentEvidenceFresh()&&!runwayTerminated(a)&&(runwayWaiting(a)||recentFail(a)||runwayEffectiveStatus(a)==='failed');
// A run kept after it ended: it joins the quiet line instead of taking a row.
const runwayStoppedRun = a => a.retainedRun===true&&stamp(a.stoppedAt)>0;
const isVisibleAgent = a => !runwayStoppedRun(a)&&(a.retainedRun===true||runwayVisibleActive(a))||runwayActionable(a);
function trayState(chat) {
  return chat.descendants.some(isVisibleAgent)?"active":"resting";
}
function agentRowEntry(agent, query, visibleParent=null, visibleDepth=null, fold=null) {
  return {key:agent.key,cls:'ag runway-agent'+(fold?' has-kids':'')+(query.active&&matchesQuery(agent,query)?' match':''),attrs:{'data-sub':agent.key,'data-provider':agent.provider,'data-visible-parent':visibleParent,style:'--agent-depth:'+Math.max(0,(visibleDepth??agent.depth??1)-1)},html:'<div class="runway-agent-glance">'+runwayTelemetryHTML(agent,true,fold)+'</div>'};
}
const QUIET_AFTER_MS=150000,QUIET_MAX_MS=1800000;
// A Claude chat whose process is alive but which has said nothing for a while.
function runwayQuiet(chat) {
  if(chat.provider!=='Claude'||chat.executionSource!=='hook'||!['running','compacting'].includes(normalizeStatus(chat.executionStatus))||stamp(chat.executionTerminalAt)||
    chat.telemetryUnavailable||runwayTerminated(chat)||runwayWaiting(chat)||!runwayCurrentEvidenceFresh())return false;
  const since=stamp(chat.silentSince),age=Date.now()-since;
  return Boolean(since)&&age>QUIET_AFTER_MS&&age<=QUIET_MAX_MS;
}
const quietToken=chat=>runwayQuiet(chat)?chat.silentSince:chat.stoppedAt;
// Stopped children of a working parent aren't shown at all.
const hiddenStopped=(a,parent)=>Boolean(parent&&(runwayRunning(parent)||runwayQuiet(parent))&&(runwayTerminated(a)||a.stateDetail==='stopped'||a.executionTerminalAt));
// Quiet chats and stopped runs with no row of their own, grouped by top-level chat: one job counts once.
function quietGroups(forest, roots, query) {
  const drawn=new Set();
  for(const root of roots){drawn.add(root.key);for(const key of shownAgents(root))drawn.add(key);}
  const byKey=new Map(forest.rows.map(chat=>[chat.key,chat])),fresh=runwayCurrentEvidenceFresh();
  const stopped=chat=>fresh&&runwayStoppedRun(chat)&&Date.now()-stamp(chat.stoppedAt)<900000&&!hiddenStopped(chat,byKey.get(treeParentKey(chat)));
  return forest.roots.filter(root=>!state.hiddenChats.has(root.key)).map(root=>[root,...root.descendants].filter(chat=>
    (runwayQuiet(chat)||stopped(chat))&&!drawn.has(chat.key)&&state.quietDismissed.get(chat.key)!==quietToken(chat)&&(!query.active||matchesQuery(chat,query)))).filter(rows=>rows.length);
}
function renderQuietLine(groups) {
  const line=$('#quiet-line');if(!line)return;
  line.hidden=!groups.length;
  const quiet=groups.filter(rows=>rows.some(runwayQuiet)).length,stopped=groups.length-quiet;
  const label=[quiet?quiet+' quiet':'',stopped?stopped+' stopped':''].filter(Boolean).join(' · ');
  const open=state.quietOpen,html=!groups.length?'':'<div class="quiet-head"><button class="quiet-toggle" data-action="quiet-toggle" aria-expanded="'+open+'" aria-label="'+label+'. Quiet chats may still be working">'+label+'</button>'+
    '<button class="quiet-dismiss" data-action="quiet-dismiss" aria-label="Hide these chats until they do something new"><svg class="ic" viewBox="0 0 12 12" aria-hidden="true"><path d="m3 3 6 6M9 3 3 9"/></svg></button></div>'+
    (open?'<div class="quiet-rows">'+groups.flatMap(rows=>rows.map(chat=>'<div class="quiet-row'+(hasTreeParent(chat)?' quiet-child':'')+'"><span>'+esc(chat.title||chat.agentName||'Chat')+'</span><span>'+(runwayQuiet(chat)?'Quiet ':'Stopped ')+Math.floor((Date.now()-stamp(quietToken(chat)))/60000)+'m</span></div>')).join('')+'</div>':'');
  if(line._html!==html){
    const focused=line.contains?.(document.activeElement)&&document.activeElement.dataset?.action;
    line.innerHTML=html;line._html=html;
    if(focused)line.querySelector?.('[data-action="'+focused+'"]')?.focus?.({preventScroll:true});
  }
}
// Keys of the subagents that get a row: the visible ones and the parents that hold them in place.
function shownAgents(chat) {
  const allDescendants=chat.descendants||[],byParent=new Map([chat,...allDescendants].map(a=>[a.key,a]));
  const needed=new Set(allDescendants.filter(a=>!hiddenStopped(a,byParent.get(treeParentKey(a)))&&isVisibleAgent(a)).map(a=>a.key));
  const byKey=new Map(allDescendants.map(a=>[a.key,a]));
  for(const key of [...needed]){let row=byKey.get(key),seen=new Set();while(row){const parent=treeParentKey(row);if(!parent||seen.has(parent)||!byKey.has(parent))break;seen.add(parent);needed.add(parent);row=byKey.get(parent);}}
  return needed;
}
function trayEntries(chat, query) {
  const allDescendants=chat.descendants||[],needed=shownAgents(chat);
  const agents=allDescendants.filter(a=>needed.has(a.key));
  agents.forEach(a=>{if(state.agentLive.get(a.key)!==agentStats(a).live)noteLiveness(a,agentStats(a).live);});
  const all=new Map(allDescendants.map(a=>[a.key,a])),visible=new Map(agents.map(a=>[a.key,a]));
  const children=new Map();
  for(const agent of agents){let parent=treeParentKey(agent),seen=new Set([agent.key]);while(parent!==chat.key&&!visible.has(parent)&&all.has(parent)&&!seen.has(parent)){seen.add(parent);parent=treeParentKey(all.get(parent));}if(!visible.has(parent))parent=chat.key;if(!children.has(parent))children.set(parent,[]);children.get(parent).push(agent);}
  const entries=[];
  const below=agent=>(children.get(agent.key)||[]).flatMap(child=>[child,...below(child)]);
  // rail: the parent has a later sibling, so its level's line runs beside this card.
  function visit(parent,depth=1,rail=false){(children.get(parent.key)||[]).forEach((agent,index,siblings)=>{const fold=children.has(agent.key)?foldFacts(true,below(agent)):null,entry=agentRowEntry(agent,query,parent.key,depth,fold);if(rail)entry.cls+=' has-rail';entries.push(entry);visit(agent,depth+1,index<siblings.length-1);});}
  visit(chat);
  // Later cards sit under earlier ones, so each needs its place in the stack.
  entries.forEach((entry,index)=>{entry.attrs.style+=';--i:'+Math.min(index,28);});
  return entries;
}
function traySummaryHTML(chat) { return ''; }

/* ---------- layer 2 ---------- */
/* ---------- chat list ---------- */
function chatBlockHTML(chat, query) {
  const tray=chat.descendants.some(isVisibleAgent)?'<div class="tray runway-expanded"><div class="tray-sum"></div><div class="tray-full"><div class="tray-clip">'+trayEntries(chat,query).map(e=>'<div class="'+e.cls+'" data-key="'+esc(e.key)+'"'+attrString(e.attrs)+'>'+e.html+'</div>').join('')+'</div></div></div>':'';
  return '<div class="chat'+(tray?' has-agents'+(treeOpen(chat.key)?'':' is-folded'):'')+'" data-key="'+esc(chat.key)+'" data-provider="'+esc(chat.provider)+'"><div class="row">'+rowHTML(chat)+'</div>'+tray+'</div>';
}
function emptyHTML(forest, providers) {
  if(notch.quiet)return "";
  if(parseQuery(state.query).active)return '<div class="empty">No matches</div>';
  if(!runwayCurrentEvidenceFresh())return '<div class="empty tree-empty">Live job status unavailable</div>';
  const down=providers.filter(p=>p.connected===false);
  return down.length?'<div class="empty">No data</div>':'<div class="empty tree-empty">No active chats</div>';
}
function updateChatEl(el, chat, query) {
  const [row,,tray]=el.children;
  if(el.dataset.provider!==chat.provider)el.dataset.provider=chat.provider;
  const html=rowHTML(chat);
  if(row._html!==html) {
    const next=rollup(chat).key,prevState=el.dataset.state;
    runwayPatchContent(row,html);row._html=html;syncBreath(row);
    if(prevState&&prevState!==next)runwayMotionOnce(el,'state-changed','runway-status-change');
    el.dataset.state=next;
  }
  const previousQuestionToken=el.dataset.questionToken;
  const questionToken=runwayWaiting(chat)?questionDismissToken(chat):'';
  if(state.runwaySnapshotPainted&&previousQuestionToken!==undefined&&questionToken&&previousQuestionToken!==questionToken)
    runwayMotionOnce(el,'question-arrived','runway-question-arrival','.runway-refined-title>.r-title,.runway-refined-title>.runway-agent-name,.runway-refined-status .runway-state-glyph');
  el.dataset.questionToken=questionToken;
  const has=chat.descendants.some(isVisibleAgent);
  tray.hidden=!has;
  cls(el,'has-agents',has);cls(el,'is-folded',has&&!treeOpen(chat.key));
  cls(el,'is-lit',Boolean(row.querySelector?.('.runway-wash.is-live')));
  if(!has)return;
  const [sum,full]=tray.children;
  if(tray.className!=='tray runway-expanded')tray.className='tray runway-expanded';
  const summary=traySummaryHTML(chat);
  if(sum.firstElementChild._html!==summary){runwayPatchContent(sum.firstElementChild,summary);sum.firstElementChild._html=summary;}
  patchKeyed(full.firstElementChild,trayEntries(chat,query),{enter:el=>{if(state.runwaySnapshotPainted)runwayArrivalEnter(el);},exit:runwayExit});
}
// Attention per source, independent of which forest is on screen. A new run or waiting question in an
// unselected source flags that segment (never switches); selecting the source clears the flag.
function trackSourceAttention(name, items, selected, fresh) {
  const base=state.sourceBase.get(name)||new Map();
  if(!fresh)return;
  // Ongoing work in a source that isn't on screen keeps a quieter live dot on its segment.
  if(!selected&&items.some(item=>item.active))state.sourceLive.add(name);else state.sourceLive.delete(name);
  let newWork=false;
  for(const item of items){
    if(!item.active)continue;
    const previous=base.get(item.key);
    const restarted=Boolean(previous?.active&&previous.runStartedAt&&item.runStartedAt&&previous.runStartedAt!==item.runStartedAt);
    const questionArrived=Boolean(item.waiting&&(!previous?.waiting||previous.questionToken!==item.questionToken));
    if(!previous||!previous.active||restarted||questionArrived)newWork=true;
  }
  state.sourceBase.set(name,new Map(items.map(item=>[item.key,{active:item.active,runStartedAt:item.runStartedAt,waiting:item.waiting,questionToken:item.questionToken}])));
  if(selected||!items.some(item=>item.active))state.sourceAttention.delete(name);
  else if(newWork)state.sourceAttention.add(name);
}
function updateSourceSwitch() {
  const group=$('#source-switch');if(!group){window.TokenTrackerDashboard?.setSource?.(effectiveSource(state.snapshot));return;}
  const policyReady=validPublicProviderPolicy(state.snapshot?.providerPolicies)||state.providerPolicyReady,names=policyReady?sourceNames(state.snapshot):SOURCES,visible=names.length>=2;
  const current=state.snapshot?effectiveSource(state.snapshot):policyReady&&names.includes(state.source)?state.source:'Codex';
  if(group.hidden!==!visible)group.hidden=!visible;
  group.setAttribute?.('aria-busy',String(!policyReady));
  const segments=[...(document.querySelectorAll?.('#source-switch [data-source]')||[])];
  for(const segment of segments){
    const name=segment.dataset?.source,enabled=policyReady&&names.includes(name),pressed=String(name===current),flagged=visible&&name!==current&&state.sourceAttention.has(name);
    segment.disabled=!enabled;
    segment.setAttribute?.('aria-disabled',String(!enabled));
    if(segment.getAttribute?.('aria-pressed')!==pressed)segment.setAttribute?.('aria-pressed',pressed);
    const live=visible&&name!==current&&!flagged&&state.sourceLive.has(name);
    segment.classList?.toggle?.('has-attention',flagged);
    segment.classList?.toggle?.('has-live',live);
    const label=name+(flagged?' (needs attention)':live?' (active)':'');
    if(segment.getAttribute?.('aria-label')!==label)segment.setAttribute?.('aria-label',label);
    const dot=segment.querySelector?.('.source-dot');dot?.setAttribute?.('aria-hidden',String(!flagged&&!live));
  }
  window.TokenTrackerDashboard?.setSource?.(current);
}
function setSource(name,{persist=true,manual=true}={}) {
  if(!SOURCES.includes(name)||!policyForSources(state.snapshot)||!sourceNames(state.snapshot).includes(name))return false;
  if(manual){state.sourceManualAt=Date.now();if(persist)try{localStorage.setItem(SOURCE_KEY,name);localStorage.setItem(SOURCE_MANUAL_AT_KEY,String(state.sourceManualAt));}catch{}}
  state.source=name;state.sourceAttention.delete(name);updateSourceSwitch();
  if(!state.snapshot)renderQuotaState();
  return true;
}
function selectSourceForNewWork(items) {
  // Fresh work determines the auto-open source; only an explicit active inspection locks the current view.
  if(!state.snapshot||notch.manual||notch.keyboardInspecting||state.searchOpen||state.popover||(widgetLock.locked&&widgetLock.expanded))return false;
  const available=sourceNames(state.snapshot),candidates=(items||[]).filter(item=>available.includes(item.provider));
  if(!candidates.length)return false;
  candidates.sort((a,b)=>Number(Boolean(b.waiting))-Number(Boolean(a.waiting))||(b.activityAt||0)-(a.activityAt||0));
  const chosen=candidates[0]?.provider;
  if(!chosen||chosen===effectiveSource(state.snapshot))return false;
  return setSource(chosen,{persist:false,manual:false});
}
function renderChats(providers) {
  scheduleNotchSize();
  const shownNames=state.snapshot?sourceNames(state.snapshot):SOURCES,hiddenNames=SOURCES.filter(name=>!shownNames.includes(name));
  const previousForest=state.forest,forest=buildForest(providers,state.snapshot?.graph,acceptedHostOverlay,hiddenNames);stabilizeRunwayForest(forest,previousForest);
  let roots=visibleRoots(forest);const query=parseQuery(state.query);
  state.forest=forest;providers=providers.filter(provider=>!hiddenNames.includes(provider.name));
  if(state.openTree&&!forest.roots.some(chat=>chat.key===state.openTree&&chat.descendants.some(isVisibleAgent))){state.openTree=null;state.activityTree=false;}
  if(state.popover?.dataset?.action==='runway-question'&&!runwayCurrentEvidenceFresh())closePopover({restoreFocus:true});
  if(state.popover?.dataset?.action==='runway-question'){
    const source=forest.rows.find(item=>item.key===state.popover.dataset.key);
    if(!source||!runwayWaiting(source)||!source.pendingQuestion||state.popover.__questionId!==(source.pendingQuestionId??source.questionId??null)||state.popover.__questionAt!==(source.pendingQuestionAt||null)||state.popover.__questionText!==source.pendingQuestion||state.popover.__questionOptions!==JSON.stringify(source.pendingOptions||[]))closePopover({restoreFocus:true});
  }
  {
    const counts=runwayCounts(forest);

    {
    notch.counts=counts;
    const activeRoots=forest.roots.filter(chat=>state.showHidden||!state.hiddenChats.has(chat.key));
    // Trigger reveals for active lifecycle transitions and new parent messages,
    // not for every transcript or token update on an already-running chat.
      const evidenceFresh=runwayCurrentEvidenceFresh();
      const itemsOf=roots=>roots.flatMap(root=>[root,...root.descendants].map(chat=>({root,chat}))).map(({root,chat})=>({
        root:root.key,agents:root.descendants.some(isVisibleAgent),
        key:chat.key,provider:chat.provider,active:evidenceFresh&&runwayActive(chat)&&!chat.telemetryUnavailable&&chat.statusSource!=='unavailable',subagent:hasTreeParent(chat),
        ended:runwayTerminated(chat)||Boolean(stamp(chat.executionTerminalAt))||!chat.telemetryUnavailable&&chat.statusSource!=='unavailable'&&['idle','failed'].includes(chat.provider==='Claude'&&chat.statusSource==='transcript'?normalizeStatus(chat.status):runwayEffectiveStatus(chat)),
        waiting:chat===root&&runwayWaiting(chat),questionToken:chat===root&&runwayWaiting(chat)?questionDismissToken(chat):null,questionId:chat===root&&runwayWaiting(chat)?chat.key+'|'+(chat.pendingQuestionId??chat.questionId??chat.pendingQuestion??''):null,
      runStartedAt:stamp(chat.activeRunStartedAt)||(chat.provider==='Claude'?stamp(chat.executionSince):0)||(chat.telemetryUnavailable?notch.workStates.get(chat.key)?.runStartedAt:0),latestMessageAt:stamp(chat.latestMessageAt),latestMessageDirection:chat.latestMessageDirection,
      activityAt:stamp(chat.activityAt)||Math.max(stamp(chat.updatedAt),stamp(chat.latestMessageAt),stamp(chat.statusObservedAt),stamp(chat.executionObservedAt),stamp(chat.activity?.observedAt),stamp(chat.executionActivity?.observedAt)),
    }));
      const activeIn=roots=>evidenceFresh?roots.filter(chat=>[chat,...chat.descendants].some(item=>runwayActive(item)&&!item.telemetryUnavailable&&item.statusSource!=='unavailable')).length:0;
      const selectedItems=itemsOf(activeRoots),activeCount=activeIn(activeRoots),workItems=selectedItems;
      for(const provider of providers)trackSourceAttention(provider.name,selectedItems.filter(item=>item.provider===provider.name),true,evidenceFresh);
      if(state.liveRecoveryPending){
        // Recovery baselines replayed state, but a question never seen before the gap must still reveal.
        for(const item of workItems){const previous=notch.workStates.get(item.key);if(previous?.active&&item.active){previous.latestMessageAt=item.latestMessageAt;if(!item.questionId||state.seenQuestions.has(item.questionId)){previous.waiting=item.waiting;previous.questionToken=item.questionToken;}}}
        state.liveRecoveryPending=false;
      }
      if(evidenceFresh)for(const item of workItems)if(item.questionId){if(state.seenQuestions.size>500)state.seenQuestions.clear();state.seenQuestions.add(item.questionId);}
      const quiet=quietGroups(forest,roots,query);notch.quiet=quiet.length;notch.quietHolds=quiet.some(rows=>rows.some(runwayQuiet));renderQuietLine(quiet);
      notch.cold=roots.filter(chat=>coldLeft(chat)>0).length;
      syncNotch(activeCount,workItems);
      updateSourceSwitch();
    const available=activeCount>0||roots.length>0||notch.quiet>0||state.hiddenChats.size>0||keepOpenState.value||state.searchOpen||Boolean(state.popover)||compactHasFocus();
    const header=$('#chats-head'),searchToggle=$('#search-toggle');
    if(header)header.hidden=!available;if(searchToggle)searchToggle.hidden=!available;
    if(!available){state.query='';state.searchOpen=false;const input=$('#chat-search');if(input)input.value='';header?.classList?.remove('searching');}
    }
  }
  const hidden=forest.roots.length-roots.length;
  const count=$("#chat-count");
  if(count){count.textContent=String(roots.length);if(hidden>0&&!query.active)count.setAttribute?.('aria-label',roots.length+", "+hidden+" older hidden");else count.removeAttribute?.('aria-label');}
  const result=$("#result-count");if(result)result.textContent=roots.length+" / "+forest.roots.length;
  const hiddenToggle=$('#hidden-chats-toggle');if(hiddenToggle){const hiddenCount=state.hiddenChats.size;hiddenToggle.hidden=!hiddenCount;hiddenToggle.textContent=(state.showHidden?'Hide hidden':'Show hidden')+' ('+hiddenCount+')';hiddenToggle.setAttribute('aria-pressed',String(state.showHidden));}
  const warm=providers.find(p=>p.cacheWarmth)?.cacheWarmth,rule=$("#warm-rule");
  if(rule){rule.textContent=warm?"warm ≤"+Math.round(warm.warmSeconds/60)+"m":"";if(warm)rule.setAttribute?.('aria-label',"Reply within "+Math.round(warm.warmSeconds/60)+"m to keep the cache · cold after "+runSpan(warm.coldSeconds).replace(" 00m","h").replace(/^(\d+)h (\d+)m$/,"$1h $2m")+(warm.learned?" · learned from "+warm.samples+" resumes":""));else rule.removeAttribute?.('aria-label');}
  const seg=$("#window-seg");if(seg?.style)seg.style.setProperty("--i",String(WINDOWS.indexOf(state.windowDays)));
  document.querySelectorAll?.("[data-days]").forEach(b=>b.setAttribute?.("aria-pressed",String(Number(b.dataset.days)===state.windowDays)));
  const list=$("#chat-list");if(!list)return;
  // The compact tree always paints its empty state (the list is hidden by CSS while the widget is collapsed), never a blank panel.
  if(!realDom(list)) {
    const html=(roots.length?roots.map(c=>chatBlockHTML(c,query)).join(""):emptyHTML(forest,providers));
    if(list.innerHTML!==html)list.innerHTML=html;
    return;
  }
  if(!roots.length){
    const html=emptyHTML(forest,providers);
    if(list._empty!==html){
      for(const el of [...list.children])if(el.classList.contains('chat')){if(!el._leaving)runwayExit(el);}else el.remove();
      if(html)list.insertAdjacentHTML?.('beforeend',html);list._empty=html;
    }
    state.lastOrder=[];return;
  }
  if(list._empty!==null&&list._empty!==undefined){for(const el of [...list.children])if(!el.classList.contains('chat'))el.remove();list._empty=null;}
  [...list.children].forEach(el=>{if(!el.classList.contains("chat"))el.remove();});
  // Search auto-opens nothing; a subagent match is visible in the always-on tray and outlined there.
  const byKey=new Map(roots.map(c=>[c.key,c]));
  let order=roots.map(c=>c.key);
  // Keep established rows stable while the user points, focuses, or reads a question.
  const focused=list.contains?.(document.activeElement),readingQuestion=Boolean(state.popover&&state.popover.dataset?.action==='runway-question');
  if((state.pointerInList||focused||readingQuestion)&&state.lastOrder){const kept=state.lastOrder.filter(k=>byKey.has(k));order=[...kept,...order.filter(k=>!kept.includes(k))];}
  const existing=new Map([...list.children].filter(el=>el.classList.contains('chat')&&!el._leaving).map(el=>[el.dataset.key,el]));
  const scroller=notch.mode!=='inspect'?list.closest?.('.layout'):list;
  const scrollTopBefore=scroller?.scrollTop||0,scrollRect=scroller?.getBoundingClientRect?.();
  const anchor=[...existing].find(([key,el])=>byKey.has(key)&&(()=>{const rect=el.getBoundingClientRect?.();return rect&&(!scrollRect||rect.bottom>scrollRect.top);})())?.[1];
  const anchorTop=anchor?.getBoundingClientRect?.().top;
  for(const [k,el] of existing)if(!byKey.has(k))runwayExit(el);
  let prev=null;
  for(const k of order) {
    let el=existing.get(k);
    const fresh=!el;
    if(!el){el=document.createElement("div");el.className="chat";el.dataset.key=k;
      el.innerHTML='<div class="row"></div><div class="l2"><div class="l2-in"></div></div><div class="tray"><div class="tray-sum"><div class="tray-clip"></div></div><div class="tray-full"><div class="tray-clip"></div></div></div>';}
    updateChatEl(el,byKey.get(k),query);
    if(fresh&&state.runwaySnapshotPainted&&!state.sourceSwitching)runwayArrivalEnter(el);
    const next=prev?prev.nextSibling:list.firstChild;
    if(next!==el)list.insertBefore(el,next);
    prev=el;
  }
  state.lastOrder=order;
  // Give an open question its space back before measuring how far the list moved.
  $('#popover')?.__questionResize?.();restoreParkedQuestion();
  if(anchor&&anchor.isConnected&&Number.isFinite(anchorTop)&&scroller){const moved=anchor.getBoundingClientRect().top-anchorTop;if(Math.abs(moved)>1)scroller.scrollTop=scrollTopBefore+moved;}
}

/* ---------- footer, title bar, popover ---------- */
function renderTotals(providers) {
  const node=$('#totals');if(node){node.innerHTML='';node.hidden=true;}
}
function analyticsHTML(snapshot) {
  const provider=(snapshot?.providers||[]).find(item=>item.name==="Codex");
  const connected=provider&&provider.connected!==false;
  const chats=connected&&Array.isArray(provider.chats)?provider.chats:[];
  const contexts=chats.filter(chat=>safeNumber(chat.contextPercent)!=null).sort((a,b)=>safeNumber(b.contextPercent)-safeNumber(a.contextPercent));
  const peak=contexts[0],cache=connected?provider.cache:null;
  const models=connected&&Array.isArray(provider.modelUsage)?provider.modelUsage.filter(item=>item&&typeof item.model==="string").sort((a,b)=>(safeNumber(b.tokens)||0)-(safeNumber(a.tokens)||0)):[];
  const total=connected?safeNumber(provider.tracked31Days):null;
  const coverage=provider?.modelUsageNote||provider?.activityNote||"Local session telemetry; coverage depends on observed token events.";
  const contextValue=peak?safeNumber(peak.contextPercent)+"%":connected?"unavailable":"offline";
  let advice="";
  if(peak&&safeNumber(peak.contextPercent)>=85)advice='<div class="an-advice">'+esc((peak.title||"A chat")+" is at "+Math.round(safeNumber(peak.contextPercent))+"% of its reported context. Compact or start a fresh chat before adding more context.")+'</div>';
  else if(cache&&safeNumber(cache.percent)!=null&&safeNumber(cache.percent)<50)advice='<div class="an-advice">Only '+Math.round(safeNumber(cache.percent))+"% of recorded input was cache reads. Reusing a stable prompt prefix may improve reuse; this is a suggestion, not a measured savings guarantee.</div>";
  else if(provider?.cacheWarmth?.learned&&safeNumber(provider.cacheWarmth.warmSeconds)>0)advice='<div class="an-advice">Observed cache warmth is about '+Math.round(provider.cacheWarmth.warmSeconds/60)+'m after a request ('+fmt(provider.cacheWarmth.samples)+' resume samples). Resume within that window to preserve more prompt reuse.</div>';
  const modelHTML=models.length?'<div class="an-models">'+models.slice(0,4).map(model=>{
    const tokens=safeNumber(model.tokens),requests=safeNumber(model.observedRequests),sub=safeNumber(model.subagentTokens),subRequests=safeNumber(model.subagentRequests);
    const share=tokens>0&&sub!=null?Math.round(sub*100/tokens)+"% subagent tokens":sub===0?"0% subagent tokens":"subagent split unavailable";
    const requestShare=requests>0&&subRequests!=null?" · "+Math.round(subRequests*100/requests)+"% subagent requests":"";
    return '<div class="an-model"><span class="an-model-name" aria-description="'+esc(model.model)+'">'+esc(shortModel(model.model))+'</span><span class="an-model-tokens">'+fmt(tokens)+' tok</span><span class="an-model-meta">'+(requests==null?"— requests observed":fmt(requests)+" requests observed")+' · '+share+requestShare+'</span></div>';
  }).join("")+ '</div><div class="an-note">'+esc(provider.modelUsageNote||"Model totals count local token-counter deltas; first-seen baselines may be incomplete.")+'</div>':'<div class="an-empty">Model and subagent totals unavailable. They appear after local token-counter events are recorded.</div>';
  const html='<button class="an-head" data-action="analytics" aria-expanded="'+state.analyticsOpen+'" aria-controls="analytics-panel"><span class="an-title">Analytics</span><span class="an-range">local · 31d</span></button>'+
    '<div id="analytics-panel" class="an-panel"'+(state.analyticsOpen?"":" hidden")+'><div class="an-grid">'+
    '<div class="an-card" aria-description="Recorded sessions only"><span class="an-label">Tracked tokens</span><span class="an-value">'+fmt(total)+'</span></div>'+
    '<div class="an-card" aria-description="Highest chat now, not a peak"><span class="an-label">Usage now · '+contexts.length+' sampled</span><span class="an-value">'+esc(contextValue)+'</span></div>'+
    '<div class="an-card" aria-description="Input read from cache"><span class="an-label">Cache reuse</span><span class="an-value">'+(cache&&safeNumber(cache.percent)!=null?Math.round(cache.percent)+"% · "+fmt(cache.read)+" tokens":"unavailable")+'</span></div>'+
    '<div class="an-card" aria-description="List-price estimate, not billed"><span class="an-label">Estimated cache savings</span><span class="an-value">'+(cache&&safeNumber(cache.cacheSavings)!=null?money(cache.cacheSavings):"unavailable")+'</span></div></div>'+
    '<div class="an-note">'+esc(coverage)+(provider?.source?" Source: "+esc(provider.source)+".":"")+'</div>'+advice+modelHTML+'</div>';
  return html;
}
function renderAnalytics(snapshot) { const node=$("#analytics");if(node&&!node.hidden){const html=analyticsHTML(snapshot);if(node.innerHTML!==html)node.innerHTML=html;} }
function syncCompactClock(){const localTime=compactClockFormatter.format(new Date());for(const node of [$('#compact-clock'),$('#toolbar-clock')]){if(!node)continue;if(node.textContent!==localTime)node.textContent=localTime;}}
window.TokenTrackerSetClockFormat=value=>{if(!['12','24'].includes(String(value)))return false;try{localStorage.setItem('branchglanceClockFormat',String(value));}catch{}compactClockFormatter=new Intl.DateTimeFormat('en-US',{hour:'numeric',minute:'2-digit',hourCycle:String(value)==='24'?'h23':'h12'});syncCompactClock();return true;};
const SNAPSHOT_FAILURE_CATEGORIES=new Set(['timeout','io_error','invalid_snapshot','worker_start_failed','build_failed']);
function isoObservationTime(value,now=Date.now()){
  if(typeof value!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/i.test(value))return null;
  const parsed=Date.parse(value);return Number.isFinite(parsed)&&parsed>0&&parsed<=now?parsed:null;
}
function validateSnapshotCache(snapshot,now=Date.now()){
  if(!Object.prototype.hasOwnProperty.call(snapshot||{},'snapshotCache'))return {present:false,valid:false,metadata:null,builtAt:null};
  const metadata=snapshot.snapshotCache;
  if(!metadata||typeof metadata!=='object'||Array.isArray(metadata))return {present:true,valid:false,metadata:null,builtAt:null};
  const builtAt=isoObservationTime(metadata.builtAt,now),age=metadata.ageSeconds;
  const failureAt=metadata.lastFailureAt===null?null:isoObservationTime(metadata.lastFailureAt,now);
  const category=metadata.lastFailureCategory;
  const valid=Number.isSafeInteger(metadata.generation)&&metadata.generation>=0&&builtAt!==null&&typeof age==='number'&&Number.isFinite(age)&&age>=0&&typeof metadata.building==='boolean'&&typeof metadata.stale==='boolean'&&(metadata.lastFailureAt===null||failureAt!==null)&&(category===null||SNAPSHOT_FAILURE_CATEGORIES.has(category));
  return {present:true,valid,metadata:valid?metadata:null,builtAt:valid?builtAt:null};
}
function acceptSnapshotCache(snapshot,now=Date.now()){
  const result=validateSnapshotCache(snapshot,now);
  state.snapshotCacheInvalid=result.present&&!result.valid;
  state.snapshotCache=result.valid?result.metadata:null;
  if(!result.present){state.refreshedAt=now;return {kind:'legacy',advanced:true};}
  if(!result.valid)return {kind:'invalid',advanced:false};
  if(!result.metadata.stale)state.refreshedAt=Math.max(state.refreshedAt||0,result.builtAt);
  return {kind:'metadata',advanced:!result.metadata.stale,builtAt:result.builtAt};
}
function refreshControlTitle(){
  const parts=[];if(state.refreshing||state.loading||state.initialBootstrapPending)parts.push('Loading usage');
  parts.push(state.refreshedAt?'Read at '+clock(state.refreshedAt):'No usage read yet');
  const cache=state.snapshotCache;
  if(state.snapshotCacheInvalid)parts.push('Snapshot metadata unavailable');
  else if(cache){if(cache.stale)parts.push('Snapshot stale · '+runSpan(cache.ageSeconds));if(cache.building)parts.push('Snapshot building');if(cache.lastFailureCategory)parts.push('Snapshot build failed: '+cache.lastFailureCategory);}
  const quota=quotaBootstrap.metadata;
  if(quota){if(!quota.ready)parts.push(quota.refreshing?'Quota sample loading':'Quota sample unavailable');else if(!quota.fresh)parts.push('Quota sample stale'+(quota.ageSeconds==null?'':' · '+runSpan(quota.ageSeconds)));if(quota.refreshing)parts.push('Quota refresh in progress');if(quota.errorCategory)parts.push('Quota refresh failed: '+quota.errorCategory);}
  if(quotaBootstrap.fetchError)parts.push('Quota bootstrap failed '+ageShort(quotaBootstrap.fetchError.at)+' ago');
  if(state.watcherFetchError)parts.push('Greeter status fetch failed '+ageShort(state.watcherFetchError.at)+' ago');
  return parts.join(' · ');
}
function renderUpdatedMarker() {
  const marker=$("#updated-marker");if(!marker)return;
  const stale=dataIsStale(),text=stale?"Updated "+ageShort(state.lastOkAt)+" ago":"";
  if(marker.textContent!==text)marker.textContent=text;
  marker.hidden=!stale;
  document.body?.classList?.toggle("data-stale",stale);
}
function renderTitle(providers) {
  const name=$("#brand-name");if(name)name.textContent="Branchglance";
  syncCompactClock();
  renderUpdatedMarker();
  // The clock carries what the Refresh button said: loading, and why data is old or missing.
  const age=$("#toolbar-clock");if(!age)return;
  describe(age,refreshControlTitle());age.setAttribute?.("aria-busy",String(Boolean(state.refreshing||state.loading||state.initialBootstrapPending)));
}
const PHASES={account_changed:"Account changed, re-arm to keep greeting",waiting_for_exhaustion:"waiting for limit",armed_waiting_for_reset:"armed for reset",reset_observed_sending:"sending",needs_login:"sign-in expired",blocked_weekly:"held · weekly used",greeting_sent:"greeting sent",keepalive_scheduled:"scheduled",greeting_verifying:"verifying"};
function applyIdentityPayload(payload) {
  state.policyWarnings=Array.isArray(payload?.policyWarnings)?payload.policyWarnings.filter(value=>typeof value==='string'&&value.trim()).map(value=>value.trim().slice(0,160)):[];
  return state.policyWarnings;
}
function policyWarningHTML() {
  const warning=esc(state.policyWarnings.join(' · '));
  return '<p class="policy-notice" data-policy-warning'+(warning?'':' hidden')+'>'+warning+'</p>';
}
async function loadIdentityPolicyWarnings(anchor) {
  try {
    const response=await fetch('/api/identity',{cache:'no-store'});
    if(!response.ok)return;
    applyIdentityPayload(await response.json());
    const pop=$('#popover');if(!pop||pop.hidden||state.popover!==anchor)return;
    const note=pop.querySelector?.('[data-policy-warning]');
    if(note){note.textContent=state.policyWarnings.join(' · ');note.hidden=!state.policyWarnings.length;}
  } catch {}
}
function watcherPopoverHTML(name) {
  const watcher=state.watcher,w=watcher?.providers?.[name];
  if(!watcher||!w)return policyWarningHTML()+'<button class="ghost" data-action="reset-settings">Reset action settings</button>';
  const automationOff=greetingsOff(w,name),next=automationOff?null:safeNumber(w.nextGreetingAt),last=stamp(w.lastTriggerAt),verified=w.verificationEvidence==="usage_and_deadline"&&last&&stamp(w.lastVerifiedAt)>=last;
  const phase=automationOff?"off":!watcher.enabled?"off":!watcher.running?"stopped":esc(PHASES[w.phase]||w.phase);
  const err=automationOff?(watcher.persistenceError||w.lastPollError):(watcher.persistenceError||w.lastPollError||w.lastError);
  const rows=[];if(phase)rows.push(['phase',phase]);if(next)rows.push(['next',dayWord(next*1000)+' '+clock(next*1000)]);if(last)rows.push(['last',clock(last)+(verified?' <span class="t-live">✓</span>':'')]);const fails=safeNumber(w.failedAttempts);if(fails!=null)rows.push(['fails',String(fails)]);
  return (rows.length?'<dl class="pop-facts">'+rows.map(([label,value])=>'<dt>'+label+'</dt><dd>'+value+'</dd>').join('')+(err?'<dt>error</dt><dd class="t-err">'+esc(err)+'</dd>':'')+'</dl>':'')+policyWarningHTML()+'<button class="ghost" data-action="reset-settings">Reset action settings</button>';
}
function openPopover(html, anchor, {focus=true}={}) {
  const pop=$("#popover");if(!pop)return;
  closeResetPanel({updateNotch:false});
  cleanupPopoverPlacement(pop);state.parkedQuestion=null;
  pop.innerHTML=html;pop.hidden=false;
  state.popover=anchor;
  let place=()=>{const r=anchor.getBoundingClientRect?.(),w=pop.offsetWidth||240,h=pop.offsetHeight||0;if(r){const view=pageView();pop.style.left=Math.max(8,Math.min(view.width-w-8,r.left-view.left))+"px";pop.style.top=Math.max(8,Math.min(view.height-h-8,r.bottom-view.top+6))+"px";}};
  const question=anchor?.dataset?.action==='runway-question',inline=()=>question&&!document.body?.classList?.contains?.('phone');
  let shownInline=false;
  const float=place;place=()=>{
    const ok=inline()&&placeInlineQuestion(pop,anchor);pop.classList?.toggle?.('inline-question',ok);
    if(ok){shownInline=true;return;}
    if(pop.__questionRow){clearQuestionRow(pop);pop.style.width='';pop.style.clipPath='';}
    // Its row left the list. Filtered out by search or covered by Insights, the question is set aside and
    // comes back with its row; any other loss (folded, hidden, gone quiet) closes it, rather than float it over the title bar.
    if(shownInline&&inline()){if(state.popover===anchor){if(state.searchOpen||dashboardState.open||dashboardState.closing)parkQuestion();else closePopover({restoreFocus:true});}return;}
    float();
  };
  place();
  if(anchor?.dataset?.action==='runway-question'){
    const scroller=notch.mode==='inspect'?$('#chat-list'):(anchor.closest?.('.layout')||$('.layout'));
    if(inline())revealInlineQuestion(pop,scroller);
    const observer=inline()&&typeof ResizeObserver==='function'?new ResizeObserver(()=>place()):null;
    if(observer){observer.observe(pop);const list=$('#chat-list');if(list)observer.observe(list);}
    pop.__questionResize=place;window.addEventListener?.('resize',place);scroller?.addEventListener?.('scroll',place,{passive:true});
    // The inline panel sits outside the list, so a wheel over it scrolls the list it belongs to.
    const wheel=event=>{if(!scroller||!pop.classList?.contains?.('inline-question'))return;scroller.scrollTop+=event.deltaMode===1?event.deltaY*16:event.deltaMode===2?event.deltaY*(scroller.clientHeight||300):event.deltaY;event.preventDefault?.();};
    pop.addEventListener?.('wheel',wheel,{passive:false});
    pop.__questionCleanup=()=>{window.removeEventListener?.('resize',place);scroller?.removeEventListener?.('scroll',place);pop.removeEventListener?.('wheel',wheel);observer?.disconnect?.();clearQuestionRow(pop);pop.classList?.remove?.('inline-question');pop.style.width='';pop.style.clipPath='';};
    if(focus)pop.querySelector?.('.runway-question-close')?.focus?.();
  }
}
function questionFacts(chat){return {key:chat.key,id:chat.pendingQuestionId??chat.questionId??null,at:chat.pendingQuestionAt||null,text:chat.pendingQuestion,options:JSON.stringify(chat.pendingOptions||[])};}
function openQuestion(chat, button, {focus=true,expand=true}={}) {
  if(expand){notch.manual=true;setNotch(true);}setTree(runwayLineage(chat.key).at(-1)??state.openTree);openPopover(runwayQuestionPopover(chat),button,{focus});
  const f=questionFacts(chat);button.__questionId=f.id;button.__questionAt=f.at;button.__questionText=f.text;button.__questionOptions=f.options;
}
// Close an open question without dismissing it; restoreParkedQuestion brings it back once its row is on screen.
function parkQuestion() {
  const anchor=state.popover;if(anchor?.dataset?.action!=='runway-question')return;
  const parked={key:anchor.dataset.key,id:anchor.__questionId??null,at:anchor.__questionAt??null,text:anchor.__questionText,options:anchor.__questionOptions};
  // Keep the widget's size for now (search or Insights holds it), but drop the question's own hold on the
  // inspection view, so a question answered while aside cannot keep the widget open.
  closePopover({updateNotch:false});notch.manual=notch.keyboardInspecting;state.parkedQuestion=parked;
}
function restoreParkedQuestion() {
  const parked=state.parkedQuestion;if(!parked||state.popover||resetPanel.open||dashboardState.open||dashboardState.closing||dashboardState.swapping)return;
  const chat=state.forest?.rows.find(item=>item.key===parked.key);
  if(!chat||!runwayWaiting(chat)||!chat.pendingQuestion||isCodexChat(chat)||!runwayCurrentEvidenceFresh()){state.parkedQuestion=null;return;}
  const f=questionFacts(chat);if(f.id!==parked.id||f.at!==parked.at||f.text!==parked.text||f.options!==parked.options){state.parkedQuestion=null;return;}
  const button=[...document.querySelectorAll?.('#chat-list [data-action="runway-question"]')||[]].find(item=>item.dataset.key===parked.key&&!item.closest?.('[inert]'));
  if(!button||!questionRowFor(button)?.getBoundingClientRect?.().width)return;
  // Back without taking focus or pinning the widget open: an open popover already holds the list in view.
  openQuestion(chat,button,{focus:false,expand:false});
}
// A question opens inside the widget, under its own row; the rows below move down to make room.
// The asking chat's own row, wherever the click came from.
function questionRowFor(anchor) {
  const key=anchor?.dataset?.key;if(!key)return null;
  const list=$('#chat-list');
  const agent=[...list?.querySelectorAll?.('.ag.runway-agent[data-sub]')||[]].find(el=>el.dataset.sub===key&&!el._leaving);
  if(agent)return agent;
  const root=[...list?.children||[]].find(el=>el.classList?.contains?.('chat')&&el.dataset.key===key&&!el._leaving);
  return root?.querySelector?.('.row')||null;
}
function clearQuestionRow(pop) {
  const row=pop?.__questionRow;
  if(row){row.style.paddingBottom='';row.classList?.remove?.('has-question');}
  if(pop)pop.__questionRow=null;
}
function placeInlineQuestion(pop, anchor) {
  const row=questionRowFor(anchor),seen=row?.getBoundingClientRect?.();
  if(!seen||!seen.width)return false;
  // In the compact widget a parent row sticks to the top while its chat scrolls. Place the panel where
  // the row sits unstuck, and cut it where the stuck parent row ends so nothing paints over that row.
  const chat=row.closest?.('.chat'),head=chat?.querySelector?.('.row'),own=head===row;
  const chatTop=own?chat?.getBoundingClientRect?.().top:null;
  const r=own&&Number.isFinite(chatTop)?{left:seen.left,width:seen.width,bottom:chatTop+seen.height}:seen;
  const headBottom=head?.getBoundingClientRect?.().bottom;
  if(pop.__questionRow&&pop.__questionRow!==row)clearQuestionRow(pop);
  const view=pageView(),scroller=notch.mode==='inspect'?$('#chat-list'):$('.layout'),box=scroller?.getBoundingClientRect?.();
  // The panel starts where the row's name does, so the tree lines to its left stay in view.
  const title=row.querySelector?.('.runway-refined-title,.runway-agent-name')?.getBoundingClientRect?.();
  const indent=Math.max(0,Math.round((title?title.left:r.left+24)-r.left)-12);
  const grown=parseFloat(row.style.paddingBottom)||0,under=r.bottom-grown;
  pop.style.left=(r.left+indent-view.left)+'px';pop.style.top=(under-view.top)+'px';pop.style.width=Math.max(0,r.width-indent-2)+'px';
  const height=pop.offsetHeight||0;
  if(row.style.paddingBottom!==height+'px'){row.style.paddingBottom=height+'px';scheduleNotchSize();}
  row.classList?.add?.('has-question');pop.__questionRow=row;
  // Scrolled under the title bar or past the footer, the panel is cut exactly where its row is.
  const edge=Math.max(box?box.top:-Infinity,!own&&Number.isFinite(headBottom)?headBottom:-Infinity);
  const top=Number.isFinite(edge)?Math.max(0,edge-under):0,bottom=box?Math.max(0,under+height-box.bottom):0;
  pop.style.clipPath=top||bottom?'inset('+Math.min(top,height)+'px 0 '+Math.min(bottom,height)+'px 0)':'';
  return true;
}
function revealInlineQuestion(pop, scroller) {
  const box=scroller?.getBoundingClientRect?.(),r=pop.getBoundingClientRect?.();
  if(!box||!r)return;
  const over=r.bottom-box.bottom;
  if(over>0)scroller.scrollTop+=Math.ceil(over)+4;
}
function cleanupPopoverPlacement(pop) { if(!pop)return;if(typeof pop.__questionCleanup==='function')pop.__questionCleanup();pop.__questionCleanup=null;pop.__questionResize=null; }
function restoreQuestionFocus(anchor) {
  const key=anchor?.dataset?.key;
  setTimeout(()=>{
    const usable=anchor?.isConnected&&!anchor.closest?.('[inert]');
    if(usable){anchor.focus?.({preventScroll:true});return;}
    const current=key?[...document.querySelectorAll?.('[data-action="runway-question"]')||[]].find(item=>item.dataset.key===key):null;
    const target=current&&!current.closest?.('[inert]')?current:$('#dashboard-open');target?.focus?.({preventScroll:true});
  },0);
}
function closePopover({restoreFocus=false,updateNotch=true}={}) {
  const pop=$("#popover");if(!pop||pop.hidden)return;
  const anchor=state.popover,wasQuestion=anchor?.dataset?.action==='runway-question';
  // Give focus back only if the question had it; never pull it out of the search box or another control.
  const active=document.activeElement,hadFocus=!active||active===document.body||pop.contains?.(active);
  cleanupPopoverPlacement(pop);pop.hidden=true;state.popover=null;
  if(wasQuestion&&updateNotch){notch.manual=notch.keyboardInspecting;if(notch.keyboardInspecting||notch.inspecting)setNotch(true);else if(notch.autoExpanded&&!notch.autoClosePending)setNotch(true);else setNotch(false);}
  if(notch.autoClosePending&&updateNotch){notch.autoClosePending=false;notch.autoExpanded=false;if(notch.keyboardInspecting||notch.inspecting)setNotch(true);else setNotch(false);}
  if(restoreFocus&&wasQuestion&&hadFocus)restoreQuestionFocus(anchor);
}

/* ---------- using a banked limit reset ---------- */
// "Use reset" ignores the click or key that opened the panel: nothing counts this soon after the buttons appear.
const RESET_ARM_MS=500,RESET_SEEN_MS=700,RESET_POLL_MS=2000;
const resetName=provider=>provider==='claude'?'Claude':'Codex';
const resetFlow=provider=>resetFlows[provider]||(resetFlows[provider]={view:{type:'loading'},flying:false,unseen:false,loading:null,seen:null,ack:null});
const resetPause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function resetCall(name,value,ms) {
  const api=window.pywebview?.api;
  if(typeof api?.[name]!=='function')return Promise.reject(new Error('Resets are unavailable.'));
  return waitForBridge(api[name](value),ms,'Resets timed out.');
}
const resetManage=request=>resetCall('reset_manage',request,15000);
function openResetPanel(provider,anchor) {
  const flow=resetFlow(provider);
  if(resetPanel.open&&resetPanel.provider===provider){if(flow.flying)closeResetPanel({restoreFocus:true});else focusResetPanel();return;}
  const held=resetPanel.open?resetPanel.mode:notch.mode==='inspect'?'inspect':'controls';
  closeResetPanel({updateNotch:false});closePopover({updateNotch:false});
  Object.assign(resetPanel,{open:true,provider,anchor,mode:held});
  // A use still running, or one that ended while the panel was closed, is shown as it is.
  if(!flow.flying&&!flow.unseen)flow.view={type:'loading'};
  flow.unseen=false;renderResetPanel();focusResetPanel();
  if(!flow.flying&&flow.view.type==='loading')void loadResetOffer(provider);
}
function closeResetPanel({restoreFocus=false,updateNotch=true}={}) {
  if(!resetPanel.open)return;
  const node=$('#reset-panel'),{provider,anchor}=resetPanel,active=document.activeElement;
  const hadFocus=!active||active===document.body||node?.contains?.(active);
  clearTimeout(resetPanel.timer);resetPanel.timer=null;
  Object.assign(resetPanel,{open:false,provider:null,anchor:null});
  if(node){node.hidden=true;node.textContent='';}
  acknowledgeReset(provider);
  if(updateNotch)setNotch(notch.expanded);
  if(restoreFocus&&hadFocus){
    const icon=anchor?.isConnected&&!anchor.hidden?anchor:document.querySelector?.('.rr-banked[data-provider="'+provider+'"]:not([hidden])');
    (icon||$('#dashboard-open'))?.focus?.({preventScroll:true});
  }
}
// A notice is forgotten only after it was on screen, and only once the panel is gone: forgetting it
// earlier would make the buttons beside it stale.
function acknowledgeReset(provider) {
  const flow=resetFlow(provider),id=flow.seen;
  if(!id||flow.flying)return;
  flow.seen=null;
  flow.ack=resetManage({action:'acknowledge',provider,notice:id}).catch(()=>{});
}
function showReset(provider,view) {
  const flow=resetFlow(provider);
  flow.view=view;
  if(resetPanel.open&&resetPanel.provider===provider)renderResetPanel();else if(view.type!=='loading')flow.unseen=Boolean(view.result);
}
const resetMessage=(text,extra={})=>({type:'message',text:String(text||''),...extra});
// Every reply that is not a list of resets to use.
function resetReplyView(reply,result) {
  if(!reply||typeof reply.status!=='string'||reply.status==='retryable')return resetMessage(reply?.error||"Couldn't read resets right now.",{again:true,result});
  const notice=reply.notice&&typeof reply.notice==='object'?reply.notice:null;
  const view=resetMessage(reply.message,{result,notice,noticeId:notice?.id||(typeof reply.notice==='string'?reply.notice:null)});
  if(reply.status==='unreadable'){view.warning=reply.clearWarning||'';view.clear=Boolean(view.warning);view.again=!view.clear;return view;}
  if(reply.status==='none'&&reply.count>0)view.detail=reply.count+(reply.count===1?' reset':' resets')+' on your account.';
  view.again=Boolean(reply.resumable)||['account_changed','expired_offer','stale','unavailable','busy','cleared','sign_in','codex_sign_in'].includes(reply.status);
  return view;
}
function resetOfferView(reply,lead='') {
  if(reply?.status==='ready'&&Array.isArray(reply.resets)&&reply.resets.length)
    return {type:'offer',offer:reply,lead,notice:reply.notice||null,noticeId:reply.notice?.id||null};
  return resetReplyView(reply,false);
}
async function loadResetOffer(provider) {
  const flow=resetFlow(provider);
  if(flow.loading)return;
  showReset(provider,{type:'loading'});
  flow.loading=(async()=>{
    await flow.ack;
    for(let tries=0;;tries++){
      let reply;
      try{reply=await resetCall('reset_offer',provider,60000);}catch(error){return resetMessage("Couldn't read resets right now.",{again:true});}
      if(reply?.status!=='working')return resetOfferView(reply);
      showReset(provider,{type:'working'});
      // After a reload a use may still be running: ask for its result, never send another.
      const first=await resetManage({action:'status',provider}).catch(()=>null);
      if(first?.status==='working'){flow.flying=true;try{return await awaitResetResult(provider);}finally{flow.flying=false;}}
      if(tries>=2)return resetMessage(reply.message,{again:true});
      await resetPause(RESET_POLL_MS);
    }
  })();
  const view=await flow.loading;
  flow.loading=null;showReset(provider,view);
}
async function awaitResetResult(provider) {
  for(let failures=0;;){
    await resetPause(RESET_POLL_MS);
    let reply=null;
    try{reply=await resetManage({action:'status',provider});}catch{}
    if(!reply||typeof reply.status!=='string'||reply.status==='retryable'){
      if(++failures>=10)return resetMessage("Couldn't confirm it. The reset may have been used.",{again:true,result:true});
      continue;
    }
    failures=0;
    if(reply.status==='working')continue;
    // Nothing on record: the request never became a use here, so only a new look can say more.
    if(reply.status==='idle')return resetMessage('That took too long. Check the resets again.',{again:true,result:true});
    return resetReplyView(reply,true);
  }
}
async function useReset(provider,token) {
  const flow=resetFlow(provider);
  if(flow.flying)return;
  flow.flying=true;flow.view={type:'working',offer:flow.view.offer};lockResetPanel('Using the reset\u2026');
  let view;
  try{
    const reply=await resetCall('reset_use',token,60000);
    if(reply?.status==='working')view=await awaitResetResult(provider);
    else if(reply?.status==='stale'&&reply.offer){
      view=resetOfferView(reply.offer,reply.message);view.result=true;
      if(view.type==='message')view.detail=reply.message;
    }else view=resetReplyView(reply,true);
  }catch{view=await awaitResetResult(provider);}
  flow.flying=false;showReset(provider,view);
}
async function manageReset(provider,request) {
  const flow=resetFlow(provider);
  if(flow.flying)return;
  flow.flying=true;lockResetPanel();
  let view;
  try{view=resetReplyView(await resetManage(request),true);}
  catch{view=resetMessage("Couldn't read resets right now.",{again:true,result:true});}
  flow.flying=false;showReset(provider,view);
}
// Text only ever goes in as text: titles and messages come from outside.
function resetNode(tag,className,...children) {
  const node=document.createElement(tag);
  if(className)node.className=className;
  for(const child of children)if(child!==null&&child!==undefined&&child!=='')node.append(child);
  return node;
}
function resetButton(label,className,act,{armed=false,disabled=false}={}) {
  const node=resetNode('button',className,label),shown=Date.now();
  node.type='button';node.disabled=disabled;
  node.addEventListener('click',()=>{if(node.disabled||armed&&Date.now()-shown<RESET_ARM_MS)return;act();});
  return node;
}
function resetUsageLine(offer) {
  const usage=offer.usage||{},parts=[['5-hour',usage.fiveHour],['weekly',usage.weekly]].filter(([,value])=>safeNumber(value)!=null).map(([label,value])=>label+' '+Math.round(value)+'%');
  const chats=safeNumber(offer.continues)||0;
  return [parts.length?parts.join(', ')+' used':'',chats>0?'This will also continue '+chats+(chats===1?' chat':' chats'):''].filter(Boolean).join('. ');
}
function resetRow(provider,row,locked) {
  const at=safeNumber(row.expiresAt),left=safeNumber(row.left);
  const meta=[left!=null?left+' left':'',at?(left!=null?'expires ':'Expires ')+new Date(at*1000).toLocaleDateString([], {month:'short',day:'numeric'}):''].filter(Boolean).join(', ');
  return resetNode('li','rp-row',
    resetNode('div','rp-what',resetNode('div','rp-kind',String(row.title||'Limit reset')),
      resetNode('div','rp-text',String(row.text||'')),resetNode('div','rp-text',meta),
      row.resume?resetNode('div','rp-note',String(row.resumeText||'')):null),
    resetButton('Use reset','rp-use',()=>void useReset(provider,row.token),{armed:true,disabled:locked}));
}
function renderResetPanel() {
  const node=$('#reset-panel');if(!node||!resetPanel.open)return;
  const provider=resetPanel.provider,flow=resetFlow(provider),view=flow.view,locked=flow.flying;
  const inside=node.contains?.(document.activeElement);
  node.textContent='';node.hidden=false;node.className='reset-panel provider-'+provider;
  const asks=view.type!=='message'||(view.offer?.resets||[]).length>0;
  const title=resetNode('h2','rp-title',asks?'Use a ':'',resetNode('span','rp-provider',resetName(provider)),asks?' reset?':' reset');
  title.id='reset-title';node.append(title);
  const note=text=>{if(text)node.append(resetNode('p','rp-note',String(text)));};
  const offer=view.offer,rows=offer?.resets||[],close=()=>closeResetPanel({restoreFocus:true});
  const actions=[];let quiet='';
  if(view.type==='confirm-stop'){
    note(view.row.stopWarning);
    actions.push(resetButton('Back','rp-plain',()=>showReset(provider,view.back)),
      resetButton('Stop retrying','rp-use',()=>void manageReset(provider,{action:'stop',token:view.row.token}),{armed:true,disabled:locked}));
  }else{
    note(view.lead);note(view.notice?.message);
    if(rows.length){
      const list=resetNode('ul','rp-rows');
      for(const row of rows)list.append(resetRow(provider,row,locked));
      node.append(list);quiet=resetUsageLine(offer);
      const resume=rows.find(row=>row.resume);
      if(resume)actions.push(resetButton('Stop retrying this one','rp-plain',()=>showReset(provider,{type:'confirm-stop',row:resume,back:view}),{disabled:locked}));
    }
    if(view.type==='message'){note(view.text);note(view.detail);note(view.warning);}
    if(view.clear)actions.push(resetButton('Clear','rp-plain',()=>void manageReset(provider,{action:'clear',provider}),{armed:true,disabled:locked}));
    if(view.again)actions.push(resetButton('Check again','rp-plain',()=>void loadResetOffer(provider),{disabled:locked}));
    if(view.type==='loading')quiet='Checking\u2026';
    if(view.type==='working')quiet=offer?'Using the reset\u2026':'Still working.';
  }
  const cancel=resetButton(view.type==='message'?'Close':'Cancel','rp-plain rp-cancel',close,{disabled:locked});
  const status=resetNode('p','rp-quiet',quiet);status.setAttribute('role','status');
  node.append(resetNode('div','rp-foot',status,...actions,cancel));
  if(inside)focusResetPanel();
  clearTimeout(resetPanel.timer);resetPanel.timer=null;
  if(view.noticeId)resetPanel.timer=setTimeout(()=>{if(resetPanel.open&&resetPanel.provider===provider&&!document.hidden)flow.seen=view.noticeId;},RESET_SEEN_MS);
  scheduleNotchSize();
}
function focusResetPanel() {
  const node=$('#reset-panel');if(!node||node.hidden)return;
  const cancel=node.querySelector?.('.rp-cancel');
  (cancel&&!cancel.disabled?cancel:node).focus?.({preventScroll:true});
}
// Locked where it stands, so nothing moves: every button off and the quiet line says why.
function lockResetPanel(text) {
  const node=$('#reset-panel');if(!node||!resetPanel.open)return;
  for(const button of node.querySelectorAll('button'))button.disabled=true;
  const quiet=node.querySelector('.rp-quiet');if(quiet&&text)quiet.textContent=text;
  node.focus?.({preventScroll:true});
}

/* ---------- render ---------- */
function initialActiveSource(snapshot){
  if(!runwayCurrentEvidenceFresh())return null;
  const candidates=[];
  for(const provider of snapshot?.providers||[]){
    if(!sourceNames(snapshot).includes(provider.name))continue;
       const forest=buildForest([provider],snapshot?.graph,acceptedHostOverlay);
    for(const root of forest.roots){
      if(!state.showHidden&&state.hiddenChats.has(root.key))continue;
      for(const chat of [root,...root.descendants]){
        if(!runwayActive(chat)||chat.telemetryUnavailable||chat.statusSource==='unavailable')continue;
        candidates.push({provider:provider.name,waiting:chat===root&&runwayWaiting(chat),activityAt:stamp(chat.activityAt)||Math.max(stamp(chat.updatedAt),stamp(chat.latestMessageAt),stamp(chat.statusObservedAt),stamp(chat.executionObservedAt),stamp(chat.activity?.observedAt),stamp(chat.executionActivity?.observedAt))});
      }
    }
  }
  candidates.sort((a,b)=>Number(Boolean(b.waiting))-Number(Boolean(a.waiting))||(b.activityAt||0)-(a.activityAt||0));
  return candidates[0]?.provider||null;
}
function render(snapshot) {
  const firstRunwayPaint=!state.runwaySnapshotPainted;
  const graph=snapshot?.graph?.edges;
  const hasGraph=Boolean(graph&&typeof graph==='object'&&!Array.isArray(graph));
  const graphlessHold=firstRunwayPaint&&state.initialBootstrapPending&&!hasGraph;
  if(graphlessHold){
    state.graphlessBootstrapSnapshot=snapshot;
    if(state.graphlessBootstrapTimer==null)state.graphlessBootstrapTimer=setTimeout(()=>{
      state.graphlessBootstrapTimer=null;state.graphlessBootstrapTimedOut=true;
      if(state.graphlessBootstrapSnapshot&&!state.runwaySnapshotPainted)render(state.graphlessBootstrapSnapshot);
      if(state.graphlessBootstrapFallback)scheduleBootstrapRetry();
    },2000);
  }
  const graphlessFallback=(graphlessHold&&(++state.graphlessBootstrapAttempts>=2||state.graphlessBootstrapTimedOut))||(!hasGraph&&state.graphlessBootstrapFallback);
  if(graphlessHold&&!graphlessFallback)return false;
  if(hasGraph){if(state.graphlessBootstrapTimer!=null)clearTimeout(state.graphlessBootstrapTimer);state.graphlessBootstrapTimer=null;state.graphlessBootstrapSnapshot=null;state.graphlessBootstrapAttempts=0;state.graphlessBootstrapTimedOut=false;state.graphlessBootstrapFallback=false;}
  else if(graphlessFallback){state.graphlessBootstrapFallback=true;if(state.graphlessBootstrapTimer!=null)clearTimeout(state.graphlessBootstrapTimer);state.graphlessBootstrapTimer=null;state.graphlessBootstrapSnapshot=null;}
  syncProviderPolicyGeneration(snapshot);
  restrictSnapshotProviders(snapshot);
  acceptSnapshotCache(snapshot);
  reconcileSnapshotQuotas(snapshot);
  state.snapshot=snapshot;
  state.initialBootstrapPending=false;
  if(firstRunwayPaint){const activeSource=initialActiveSource(snapshot);if(activeSource)state.source=activeSource;}
  if(!state.lastOkAt)state.lastOkAt=Date.now();
  state.runwaySnapshotPainted=true;
  const providers=providersFor(snapshot),treeProviders=treeProvidersFor(snapshot);
  const chatProviders=graphlessFallback?treeProviders.map(provider=>({...provider,chats:(provider.chats||[]).map(chat=>({...chat,
    parentKey:null,parentId:null,status:'unknown',statusSource:'unavailable',telemetryUnavailable:true,
    executionStatus:'unknown',executionSource:'unavailable',executionActivity:null,activity:null,activityUnavailable:true,
    statusObservedAt:null,executionObservedAt:null
  }))})):treeProviders;
  $(".widget")?.classList?.remove("loading");
  const priorSourceSwitching=state.sourceSwitching;if(firstRunwayPaint)state.sourceSwitching=true;
  try{renderTitle(providers);renderLimits(snapshot);renderChats(chatProviders);renderTotals(providers);renderAnalytics(snapshot);}
  finally{state.sourceSwitching=priorSourceSwitching;}
  window.TokenTrackerDashboard?.setSnapshot?.(snapshot,limitWindows(snapshot));
  syncLastKnownFollowup();
  return true;
}
function renderLoading() {
  syncCompactClock();
  const list=$("#chat-list");
  if(list)list.innerHTML='';
  const header=$('#chats-head'),search=$('#search-toggle');if(header)header.hidden=true;if(search)search.hidden=true;
  updateSourceSwitch();
  renderQuotaState();
  const greeter=$("#runway-greeter-status");if(greeter)greeter.textContent="";
}
function tick() {
  syncCompactClock();pollClaudeTracking();
  if(!state.snapshot){renderTitle([]);renderQuotaState();return;}
  const providers=providersFor(state.snapshot);
  renderTitle(providers);renderLimits(state.snapshot);renderChats(treeProvidersFor(state.snapshot));renderAnalytics(state.snapshot);
  window.TokenTrackerDashboard?.setSnapshot?.(state.snapshot,limitWindows(state.snapshot));
  syncLastKnownFollowup();
}
function applyQuotaSamples(samples,sequence,providers,{requireDated=false}={}) {
  if(!samples||!Array.isArray(providers))return false;
  let changed=false;const now=Date.now();
  for(const provider of providers) {
    const sample=samples[provider.name]?.lastStatus;if(!sample)continue;
    if(provider.name==='Claude'&&(!provider.identityVerified||!provider.identityGeneration||sample.identity_generation!==provider.identityGeneration))continue;
    const hasCheckedAt=sample.checkedAt!==undefined&&sample.checkedAt!==null&&sample.checkedAt!=='';
    const checkedAt=hasCheckedAt?isoObservationTime(sample.checkedAt,now):null;
    if(hasCheckedAt&&checkedAt===null||requireDated&&checkedAt===null)continue;
    initializeQuotaWindowTimes(provider);
    const retained=watcherAcceptedQuota.get(provider.name)||{};
    for(const [key,percentField,resetField,absentField] of [['fiveHour','five_hour_percent','reset_at','five_hour_absent'],['weekly','weekly_percent','weekly_reset_at','weekly_absent']]){
      // An absent band (this plan has no such window) is a reading of "none", not a gap, so it may replace a saved value.
      const absent=sample[absentField]===true;
      if(!absent&&!Object.prototype.hasOwnProperty.call(sample,percentField))continue;
      const percent=absent?null:sample[percentField];if(percent!==null&&safeNumber(percent)===null)continue;
      const existing=provider[key];
      if(percent===null&&!absent&&existing?.lastKnown===true&&safeNumber(existing.resetAt)!==null&&Number(existing.resetAt)*1000>now)continue;
      const hasWindowTime=Object.prototype.hasOwnProperty.call(provider._quotaWindowObservedAt,key),observed=provider._quotaWindowObservedAt[key],statsAt=isoObservationTime(hasWindowTime?observed:provider.limitsUpdatedAt,now),prior=retained[key];
      const acceptedSequence=state.watcherAcceptedSequence.get(provider.name+':'+key)||0;
      if(checkedAt!==null){if(statsAt!==null&&checkedAt<=statsAt||prior?.at!=null&&checkedAt<=prior.at)continue;}
      else if(requireDated||statsAt!==null||prior?.at!=null||sequence<=acceptedSequence)continue;
      if(percent===null){provider[key]=absent?{percent:null,resetAt:null,absent:true}:null;}
      else {
        const previous=provider[key]&&typeof provider[key]==='object'?provider[key]:{},next={...previous,percent:safeNumber(percent)};delete next.absent;delete provider.notInstalled;
        if(previous.lastKnown===true){delete next.resetAt;delete next.reset;delete next.lastKnownResetAt;}
        delete next.lastKnown;
        if(Object.prototype.hasOwnProperty.call(sample,resetField)){
          const reset=sample[resetField];if(safeNumber(reset)!==null)next.resetAt=safeNumber(reset);
        }
        // 0% without a reset is a window that hasn't started, so the last window's reset is over.
        if(next.percent===0&&safeNumber(sample[resetField])===null){delete next.resetAt;delete next.reset;delete next.lastKnownResetAt;}
        provider[key]=next;
      }
      const timestamp=checkedAt!==null?sample.checkedAt:null;
      provider._quotaWindowObservedAt={...(provider._quotaWindowObservedAt||{}),[key]:timestamp};
      if(checkedAt!==null){
        retained[key]={at:checkedAt,timestamp,value:copyQuotaValue(provider[key])};
        const aggregate=isoObservationTime(provider.limitsUpdatedAt,now);if(aggregate===null||checkedAt>aggregate)provider.limitsUpdatedAt=timestamp;
      }else state.watcherAcceptedSequence.set(provider.name+':'+key,sequence);
      watcherAcceptedQuota.set(provider.name,retained);changed=true;
    }
  }
  return changed;
}
function applyWatcherLimits(watcher,sequence=watcherLoader.sequence) {
  return state.snapshot&&watcher?.providers?applyQuotaSamples(watcher.providers,sequence,limitProvidersFor(state.snapshot)):false;
}
function copyQuotaValue(value){
  if(value===null||typeof value!=='object')return value;
  if(Array.isArray(value))return value.map(copyQuotaValue);
  const copy={};for(const key of Object.keys(value))copy[key]=copyQuotaValue(value[key]);return copy;
}
function initializeQuotaWindowTimes(provider){
  if(!provider._quotaWindowObservedAt||typeof provider._quotaWindowObservedAt!=='object')provider._quotaWindowObservedAt={};
  for(const key of ['fiveHour','weekly'])if(!Object.prototype.hasOwnProperty.call(provider._quotaWindowObservedAt,key))provider._quotaWindowObservedAt[key]=Object.prototype.hasOwnProperty.call(provider,key)?provider.limitsUpdatedAt??null:null;
}
function reconcileSnapshotQuotas(snapshot,now=Date.now()){
  if(!snapshot||!Array.isArray(snapshot.providers))return;
  const currentProviders=state.snapshot?.providers||[];
  for(const incoming of snapshot.providers){
    const current=currentProviders.find(provider=>provider.name===incoming.name),retained=watcherAcceptedQuota.get(incoming.name)||{};
    if(incoming.name==='Claude'&&(!incoming.identityVerified||!incoming.identityGeneration||current?.identityGeneration!==incoming.identityGeneration)){
      watcherAcceptedQuota.delete('Claude');
      state.watcherAcceptedSequence.delete('Claude:fiveHour');state.watcherAcceptedSequence.delete('Claude:weekly');
      continue;
    }
    const selectedTimes={};let aggregateAt=null;
    for(const key of ['fiveHour','weekly']){
      const candidates=[];
      for(const source of [current,incoming])if(source&&Object.prototype.hasOwnProperty.call(source,key)){
      const timestamp=source._quotaWindowObservedAt&&Object.prototype.hasOwnProperty.call(source._quotaWindowObservedAt,key)?source._quotaWindowObservedAt[key]:source.limitsUpdatedAt??null;
        candidates.push({value:source[key],timestamp,at:isoObservationTime(timestamp,now)});
      }
      if(retained[key])candidates.push({value:retained[key].value,timestamp:retained[key].timestamp,at:retained[key].at});
      if(!candidates.length)continue;
      let selected=candidates[0];
      for(const candidate of candidates.slice(1)){
        const fallback=selected.value?.lastKnown===true&&safeNumber(selected.value?.resetAt)!=null&&Number(selected.value.resetAt)*1000>now;
        if(fallback&&safeNumber(candidate.value?.percent)===null&&candidate.value?.absent!==true)continue;
        if(candidate.at!==null&&(selected.at===null||candidate.at>selected.at||candidate.at===selected.at&&selected.value?.lastKnown===true&&candidate.value?.lastKnown!==true&&safeNumber(candidate.value?.percent)!==null))selected=candidate;
      }
      incoming[key]=copyQuotaValue(selected.value);
      selectedTimes[key]=selected;
      if(selected.at!==null&&(aggregateAt===null||selected.at>aggregateAt))aggregateAt=selected.at;
    }
    const observedTimes={};
    for(const [key,selected] of Object.entries(selectedTimes))if(selected.at===null||selected.at!==aggregateAt)observedTimes[key]=selected.timestamp??null;
    if(Object.keys(observedTimes).length)incoming._quotaWindowObservedAt=observedTimes;
    else delete incoming._quotaWindowObservedAt;
    if(aggregateAt!==null)incoming.limitsUpdatedAt=new Date(aggregateAt).toISOString();
    else if(Object.prototype.hasOwnProperty.call(incoming,'limitsUpdatedAt'))incoming.limitsUpdatedAt=copyQuotaValue(incoming.limitsUpdatedAt);
  }
}
async function fetchWatcherOnce(){
  const sequence=++watcherLoader.sequence;state.lastWatcherFetchAt=Date.now();let failureKind='unavailable';
  try{
    const response=await fetch('/api/limit-reset',{cache:'no-store',signal:AbortSignal.timeout(5000)});
    if(!response.ok){failureKind='http_error';throw new Error();}
    const watcher=await response.json();
    if(!watcher||typeof watcher!=='object'||Array.isArray(watcher)||!watcher.providers||typeof watcher.providers!=='object'||Array.isArray(watcher.providers)){failureKind='invalid_response';throw new Error();}
    if(sequence!==watcherLoader.sequence||sequence<watcherLoader.successSequence)return false;
    const visible=visibleProviderNames(state.snapshot||{}),safeWatcher={...watcher,providers:Object.fromEntries(Object.entries(watcher.providers).filter(([name])=>visible.has(name)))};
    state.watcher=safeWatcher;watcherLoader.successSequence=sequence;
    if(sequence>=watcherLoader.errorSequence){state.watcherFetchError=null;watcherLoader.errorSequence=sequence;}
    applyWatcherLimits(safeWatcher,sequence);if(state.snapshot)tick();return true;
  }catch{
    if(sequence===watcherLoader.sequence&&sequence>=watcherLoader.successSequence&&sequence>=watcherLoader.errorSequence){state.watcherFetchError={at:Date.now(),kind:failureKind};watcherLoader.errorSequence=sequence;if(state.snapshot)tick();}
    return false;
  }
}
function validQuotaMetadata(payload,now=Date.now()){
  if(!payload||typeof payload!=='object'||Array.isArray(payload)||!payload.providers||typeof payload.providers!=='object'||Array.isArray(payload.providers))return null;
  const metadata=payload.quotaCache;if(!metadata||typeof metadata!=='object'||Array.isArray(metadata))return null;
  const age=metadata.ageSeconds,error=metadata.errorCategory;
  if(typeof metadata.ready!=='boolean'||typeof metadata.fresh!=='boolean'||typeof metadata.refreshing!=='boolean'||
     !(age===null||typeof age==='number'&&Number.isFinite(age)&&age>=0)||
     !(error===null||['timeout','io_error','unavailable','invalid_response','read_failed','worker_start_failed'].includes(error)))return null;
  let sample=payload.providers.Codex?.lastStatus||null;
  if(metadata.ready){
    if(!sample||typeof sample!=='object'||Array.isArray(sample)||age===null||isoObservationTime(sample.checkedAt,now)===null)return null;
    const observed=safeNumber(sample.observed_at),observedMs=observed==null?null:(observed<1e12?observed*1000:observed);
    if(observedMs===null||observedMs<=0||observedMs>now)return null;
  }else sample=null;
  return {metadata:{ready:metadata.ready,fresh:metadata.fresh,ageSeconds:age,refreshing:metadata.refreshing,errorCategory:error},sample};
}
function renderQuotaState(){
  renderTitle(state.snapshot?providersFor(state.snapshot):[]);
  const bootstrapSnapshot={providers:Object.values(quotaBootstrap.providers),providerPolicies:state.providerPolicy};
  renderLimits(state.snapshot||bootstrapSnapshot);
}
function quotaBootstrapTargets(){
  const providers=state.snapshot?.providers||[],present=new Set(providers.map(provider=>provider.name));
  return [...providers,...policySourceNames(state.snapshot).filter(name=>!present.has(name)).map(name=>quotaBootstrap.providers[name]).filter(Boolean)];
}
function loadQuota(){
  if(document.hidden||quotaLoader.unsupported||Date.now()<quotaLoader.retryAfter)return Promise.resolve(false);
  if(quotaLoader.promise)return quotaLoader.promise;
  const sequence=++quotaLoader.sequence;
  const request=(async()=>{
    let kind='unavailable';
    try{
      const response=await fetch('/api/quota',{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if(response.status===404||response.status===405){quotaLoader.unsupported=true;quotaBootstrap.unsupported=true;return false;}
      if(!response.ok){kind='http_error';throw new Error();}
      const payload=await response.json(),validated=validQuotaMetadata(payload);
      if(!validated){kind='invalid_response';throw new Error();}
      if(sequence!==quotaLoader.sequence)return false;
      quotaBootstrap.metadata=validated.metadata;quotaBootstrap.fetchError=null;
      if(validated.sample){quotaBootstrap.samplePayload=payload.providers;quotaBootstrap.sampleSequence=sequence;applyQuotaSamples(payload.providers,sequence,quotaBootstrapTargets(),{requireDated:true});}
      quotaLoader.retryAfter=0;quotaLoader.retryMs=2000;renderQuotaState();return true;
    }catch{
      if(sequence===quotaLoader.sequence){quotaBootstrap.fetchError={at:Date.now(),kind};quotaLoader.retryAfter=Date.now()+quotaLoader.retryMs;quotaLoader.retryMs=Math.min(30000,quotaLoader.retryMs*2);renderQuotaState();}
      return false;
    }
  })();
  let shared;shared=request.finally(()=>{if(quotaLoader.promise===shared)quotaLoader.promise=null;});quotaLoader.promise=shared;return shared;
}
function loadWatcher(){
  if(!state.snapshot)return Promise.resolve(false);
  if(watcherLoader.promise){watcherLoader.pending=true;return watcherLoader.promise;}
  const drain=async()=>{let result=false;do{watcherLoader.pending=false;result=await fetchWatcherOnce();}while(watcherLoader.pending);return result;};
  const operation=drain();let shared;
  shared=operation.finally(()=>{if(watcherLoader.promise===shared)watcherLoader.promise=null;});
  watcherLoader.promise=shared;return shared;
}

/* ---------- network ---------- */
const markOk = () => { state.lastOkAt=Date.now();state.failSince=null; };
const markFail = () => { if(!state.failSince)state.failSince=Date.now(); };
function syncLastKnownFollowup() {
  const visible=state.snapshot&&limitProvidersFor(state.snapshot).some(provider=>["fiveHour","weekly"].some(key=>resetView(provider,key).lastKnown));
  if(!visible){if(lastKnownFollowup.timer!=null)clearTimeout(lastKnownFollowup.timer);lastKnownFollowup.timer=null;lastKnownFollowup.attempts=0;return;}
  if(document.hidden||lastKnownFollowup.timer!=null||lastKnownFollowup.attempts>=4)return;
  const delay=2000*2**lastKnownFollowup.attempts++;
  lastKnownFollowup.timer=setTimeout(()=>{lastKnownFollowup.timer=null;if(!document.hidden)void refresh();},delay);
}
function clearBootstrapRetry(reset=false) {
  if(state.bootstrapRetryTimer!=null)clearTimeout(state.bootstrapRetryTimer);
  state.bootstrapRetryTimer=null;
  if(reset)state.bootstrapRetryMs=2000;
}
function scheduleBootstrapRetry() {
  if(state.snapshot&&!state.graphlessBootstrapFallback||document.hidden||state.bootstrapRetryTimer!=null)return;
  const delay=state.bootstrapRetryMs;
  state.bootstrapRetryMs=Math.min(15000,state.bootstrapRetryMs*2);
  state.bootstrapRetryTimer=setTimeout(()=>{
    state.bootstrapRetryTimer=null;
    if((!state.snapshot||state.graphlessBootstrapFallback)&&!document.hidden)refresh();
  },delay);
}
async function pollToday() {
  if(!state.snapshot||document.hidden)return;
  try {
    const response=await fetch("/api/today",{cache:"no-store",signal:AbortSignal.timeout(10000)});
    if(!response.ok)throw new Error();
    const result=await response.json(),today=localISODate();
    for(const update of result.providers||[]) {
      const provider=(state.snapshot.providers||[]).find(item=>item.name===update.name);
      if(!provider||update.todayTokens==null)continue;
      const activity=(provider.activity||[]).filter(item=>item.date!==today);
      activity.push({date:today,value:update.todayTokens});provider.activity=activity;
    }
    renderTotals(providersFor(state.snapshot));
  } catch {}
}
async function refresh(force=false) {
  if(state.loading){state.refreshPending=true;state.refreshPendingForce=state.refreshPendingForce||force;return;}
  clearBootstrapRetry();
  syncMonitors();
  const requestedUrl=statsUrl(force),selection=statsUrl(false);
  state.loading=true;state.refreshing=true;renderTitle(providersFor(state.snapshot||{providers:[]}));
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),25000);
  try {
    const overlayRequest=nextHostOverlayRequest();
    const response=await fetch(requestedUrl,{cache:"no-store",signal:controller.signal});
    if(!response.ok)throw new Error("HTTP "+response.status);
    const snapshot=await response.json();if(!snapshot||typeof snapshot!=="object"||!Array.isArray(snapshot.providers))throw new Error("Invalid stats snapshot");acceptHostOverlay(snapshot.hostOverlay,overlayRequest);applyLive(snapshot,state.live);markOk();
    const present=new Set((snapshot.providers||[]).flatMap(provider=>(provider.chats||[]).map(chat=>provider.name+':'+chat.id)));
    for(const [key,at] of state.pendingOutside)if(present.has(key)){state.outsideSeen.set(key,at);state.pendingOutside.delete(key);}
    if(selection===statsUrl(false)){if(render(snapshot)===false)scheduleBootstrapRetry();else clearBootstrapRetry(true);}
    else state.refreshPending=true;
  } catch { markFail(); tick(); }
  finally{clearTimeout(timeout);state.loading=false;}
  state.refreshing=false;
  renderTitle(providersFor(state.snapshot||{providers:[]}));
  if(state.snapshot)await loadWatcher();
  if(state.snapshot)tick();
  if(state.refreshPending){const queuedForce=state.refreshPendingForce;state.refreshPending=false;state.refreshPendingForce=false;refresh(queuedForce);return;}
  if(!state.snapshot||state.graphlessBootstrapFallback)scheduleBootstrapRetry();

}
function statsUrl(force) {
  // Runway needs every active root, including an older chat waiting for a reply.
  // Any server-side trimming can erase passive counts or their parent anchors.
  return "/api/stats?background=1"+(force?"&refresh=1":"");
}
function handleVisibilityChange() {
  if(document.hidden)return;
  void loadQuota();

  return refresh();
}
const LIVE_FIELDS=["branch","cacheTtlSeconds","resumeCount","firstSeenAt","runPid","runCreated","runVerified","runBindingUnresolved","retainedRun","stoppedAt","contextTokens","contextWindow","contextPercent","recentTokens","usageUpdatedAt","lastRequest","toolCalls","filesEdited","fileChanges","runStartedAt","runEndedAt","pendingQuestionId","questionId","attentionSince","pendingQuestionAt","model",...["latestRequest","latestRequestAt","latestUpdate","latestUpdateAt","trackerUpdate","trackerUpdateAt","activeRunStartedAt","stateSince","compactionStartedAt","executionStatus","executionSource","executionObservedAt","executionSince","executionCompactionStartedAt","executionTerminalAt","executionActivity","silentSince","statusObservedAt","telemetryUnavailable","metricsUnavailable","previousStatus","lastValidAt","statusSource","latestMessageAt","latestMessageDirection","latestMessageSourceId","latestMessageTargetId","contextObservedAt","contextModel","contextDelta","contextDeltaObservedAt","modelChangeAt","stateDetail","failureReason","activity","activityUnavailable","resumable","sessionId"],...["parentId","parentKey","title","agentName","agentRole","workspace","workspaceKind","source","pendingQuestionIds","questionResolutionAt"]];
// A live row is qualified as "<Provider>:<id>"; ids may themselves contain ":" (Claude subagents).
function liveIdentity(item) {
  if(!item||typeof item.id!=='string'||!item.id||typeof item.key!=='string')return null;
  for(const name of SOURCES)if(item.key===keyOf({...item,provider:name}))return !item.provider||item.provider===name?name:null;
  return null;
}
// Overlay ordering is independent of full/live response completion times.
let acceptedHostOverlay=null;
// A request issued after a server was first seen reaches that server or a later one.
// Anything issued before may still be answered by the server it replaced.
let hostOverlayRequestCounter=0,hostOverlayInstanceBarrier=0;
const nextHostOverlayRequest=()=>++hostOverlayRequestCounter;
function acceptHostOverlay(incoming,requestOrder) {
  const current=acceptedHostOverlay;
  if(!incoming||typeof incoming.instance!=='string'||!incoming.instance||!Number.isSafeInteger(incoming.generation)||incoming.generation<0||
     !Number.isSafeInteger(incoming.seq)||incoming.seq<0||!Number.isSafeInteger(requestOrder)||requestOrder<1||
     !incoming.edges||typeof incoming.edges!=='object'||Array.isArray(incoming.edges)||!incoming.titles||typeof incoming.titles!=='object'||Array.isArray(incoming.titles))return false;
  if(current&&(incoming.instance===current.instance
    ? incoming.generation<current.generation||(incoming.generation===current.generation&&incoming.seq<current.seq)
    : requestOrder<=hostOverlayInstanceBarrier))return false;
  const changed=JSON.stringify(incoming)!==JSON.stringify(current);
  acceptedHostOverlay={instance:incoming.instance,generation:incoming.generation,seq:incoming.seq,edges:{...incoming.edges},titles:{...incoming.titles}};
  if(current?.instance!==incoming.instance)hostOverlayInstanceBarrier=hostOverlayRequestCounter;
  return changed;
}
// Overlay seconds-fresh activity/state from /api/live onto the last full snapshot.
function applyLive(snapshot, live) {
  if(!snapshot||!live)return {changed:false,outside:[]};
  if(stamp(live.generatedAt)<stamp(snapshot.generatedAt))return {changed:false,outside:[]};
  restrictSnapshotProviders(snapshot);
  let graphChanged=false;
  if(live.graph&&typeof live.graph.edges==="object"&&!Array.isArray(live.graph.edges)){
    const incoming=Number(live.graph.revision),current=Number(snapshot.graph?.revision);
    if(!snapshot.graph||Number.isFinite(incoming)&&(!Number.isFinite(current)||incoming>current)){snapshot.graph=live.graph;graphChanged=true;}
  }
  const validKnown=item=>liveIdentity(item)!==null;
  const byKey=new Map((live.chats||[]).filter(validKnown).map(item=>[item.key,item]));
  let changed=graphChanged,oldestShown=Infinity;
  const initiallyLoaded=new Set((snapshot.providers||[]).flatMap(provider=>(provider.chats||[]).map(chat=>keyOf({...chat,provider:provider.name}))));
  // Unseen rows are inserted per provider; providers hidden by policy are already absent from the snapshot.
  const liveTargets=new Map();
  for(const name of SOURCES){const target=(snapshot.providers||[]).find(provider=>provider.name===name);if(target&&Array.isArray(target.chats))liveTargets.set(name,{target,known:new Set(target.chats.map(chat=>keyOf({...chat,provider:name})))});}
  if(liveTargets.size){
    for(const item of live.chats||[]){
      const owner=liveIdentity(item),entry=owner&&liveTargets.get(owner);
      if(!entry)continue;
      const {target,known}=entry;
      if(known.has(item.key))continue;
       // A detail-pending row carries identity and lineage only: it inserts without a status, so it cannot read as a transition.
       const record={id:item.id,key:item.key};
       for(const field of ['resumeCount','firstSeenAt','runPid','runCreated','runVerified','runBindingUnresolved','retainedRun','stoppedAt'])if(item[field]!==undefined)record[field]=item[field];
       const fields=item.detailPending?['parentId','parentKey','title','agentName','agentRole','workspace','workspaceKind','branch','source']:['branch','cacheTtlSeconds','parentId','parentKey','title','agentName','agentRole','workspace','workspaceKind','source','status','statusSource','telemetryUnavailable','metricsUnavailable','previousStatus','lastValidAt','stateDetail','failureReason','activity','activityUnavailable','executionStatus','executionSource','executionObservedAt','executionSince','executionCompactionStartedAt','executionTerminalAt','executionActivity','activeRunStartedAt','stateSince','runStartedAt','runEndedAt','updatedAt','activityAt','pendingQuestion','pendingQuestionAt','pendingQuestionId','pendingQuestionIds','questionId','questionResolutionAt','pendingOptions','model','contextTokens','contextWindow','contextPercent','contextObservedAt','contextModel','contextDelta','contextDeltaObservedAt','latestRequest','latestRequestAt','latestUpdate','latestUpdateAt','trackerUpdate','trackerUpdateAt','latestMessageAt','latestMessageDirection','latestMessageSourceId','latestMessageTargetId','toolCalls','filesEdited','fileChanges','recentTokens','usageUpdatedAt','lastRequest','attentionSince','compactionStartedAt','statusObservedAt','modelChangeAt','resumable','sessionId'];for(const field of fields)if(item[field]!==undefined)record[field]=item[field];
      target.chats.push(record);known.add(item.key);changed=true;
    }
  }
  const display=displayParents(snapshot.providers||[],snapshot.graph,acceptedHostOverlay?.edges);
  for(const provider of snapshot.providers||[])for(const chat of provider.chats||[]){
    const key=keyOf({...chat,provider:provider.name});
    const next=byKey.get(key);
    // A detail-pending row is only a placeholder: rows on screen keep their detail, and no transition is read from it.
    if(next&&!next.detailPending){
      if(next.telemetryUnavailable!==undefined&&chat.telemetryUnavailable!==Boolean(next.telemetryUnavailable)){chat.telemetryUnavailable=Boolean(next.telemetryUnavailable);changed=true;}
      if(next.status){if((chat.statusSource!=="unavailable"||next.telemetryUnavailable===false||next.statusSource!=="unavailable")&&normalizeStatus(next.status)!==normalizeStatus(chat.status)){chat.status=next.status;changed=true;}chat.sourceStatus=next.status;}
      if((next.pendingQuestion||null)!==(chat.pendingQuestion||null)||(next.pendingQuestionAt||null)!==(chat.pendingQuestionAt||null)){
        chat.pendingQuestion=next.pendingQuestion||null;chat.pendingQuestionAt=next.pendingQuestionAt||null;changed=true;
      }
      if(JSON.stringify(next.pendingOptions||[])!==JSON.stringify(chat.pendingOptions||[])){chat.pendingOptions=next.pendingOptions||[];changed=true;}
      if(stamp(next.activityAt)>stamp(chat.updatedAt)){chat.updatedAt=next.activityAt;changed=true;}
      for(const field of ['resumeCount','firstSeenAt'])if(next[field]===undefined&&chat[field]!==undefined){delete chat[field];changed=true;}
      for(const field of LIVE_FIELDS){
        if(next[field]!==undefined&&JSON.stringify(next[field])!==JSON.stringify(chat[field])){chat[field]=next[field];changed=true;}
      }
    }
    const parent=display.get(key);
    if(!parent)oldestShown=Math.min(oldestShown,stamp(chat.updatedAt));
  }
  // Retention is decided server-side: a retained row carries its thread key, so
  // dropping it here when a live poll omits the thread would remove the whole thread.
  // A valid unseen identity or newer outside activity means the structure needs enrichment.
  const roots=(snapshot.providers||[]).reduce((n,p)=>n+(p.chats||[]).filter(c=>!display.get(keyOf({...c,provider:p.name}))).length,0);
  const outside=(live.chats||[]).filter(item=>!initiallyLoaded.has(item.key)&&(()=>{const owner=liveIdentity(item);return Boolean(owner&&(snapshot.providers||[]).some(provider=>provider.name===owner));})()&&(roots<CHAT_LIMIT||stamp(item.activityAt)>oldestShown)).map(item=>[item.key,item.activityAt]);
  return {changed,outside};
}
/* Delta live poll: the page keeps a private pristine base of the last full sample and rebuilds the
   exact next sample from /api/live?since=<rev> deltas. The base is never handed out. */
const LIVE_DELTA_POLLS = 30, LIVE_FULL_MAX_AGE_MS = 60000;
const liveBase = { rev: null, top: null, chats: null, order: null, polls: 0, fullAt: 0 };
function liveBaseReset(){ liveBase.rev=null; liveBase.top=null; liveBase.chats=null; liveBase.order=null; liveBase.polls=0; liveBase.fullAt=0; }
function liveHeader(response){ const value=response?.headers?.get?.("X-Live-Rev"); return typeof value==="string"?value:null; }
// A full sample is forced after 30 deltas or once the last full one is a minute old, whichever comes first.
function liveBaseUsable(){ return Boolean(liveBase.rev) && liveBase.polls < LIVE_DELTA_POLLS && Date.now()-liveBase.fullAt < LIVE_FULL_MAX_AGE_MS; }
function liveSplitSample(sample){
  if(!sample||typeof sample!=='object'||Array.isArray(sample)||!Array.isArray(sample.chats))return null;
  const chats=new Map(),order=[];
  for(const chat of sample.chats){
    if(!chat||typeof chat!=='object'||typeof chat.key!=='string'||chats.has(chat.key))return null;
    chats.set(chat.key,chat);order.push(chat.key);
  }
  const top={};
  for(const key of Object.keys(sample))if(key!=='chats')top[key]=sample[key];
  return {top,chats,order};
}
function liveRebuildDelta(base,body){
  if(!base||!base.top||!base.chats||!Array.isArray(base.order)||!body||typeof body!=='object')return null;
  const top={...base.top},chats=new Map(base.chats);
  if(body.topRemoved!==undefined){
    if(!Array.isArray(body.topRemoved))return null;
    for(const name of body.topRemoved){if(!Object.prototype.hasOwnProperty.call(top,name))return null;delete top[name];}
  }
  // An unchanged revision ({delta,base,rev} only) omits top and chats: treat them as empty.
  const bodyTop=body.top===undefined?{}:body.top;
  if(!bodyTop||typeof bodyTop!=='object'||Array.isArray(bodyTop))return null;
  Object.assign(top,bodyTop);
  if(body.removed!==undefined){
    if(!Array.isArray(body.removed))return null;
    for(const key of body.removed){if(!chats.has(key))return null;chats.delete(key);}
  }
  const bodyChats=body.chats===undefined?[]:body.chats;
  if(!Array.isArray(bodyChats))return null;
  for(const chat of bodyChats){
    if(!chat||typeof chat!=='object'||typeof chat.key!=='string')return null;
    chats.set(chat.key,chat);
  }
  let order=base.order;
  if(body.order!==undefined){if(!Array.isArray(body.order))return null;order=body.order;}
  const seen=new Set();
  for(const key of order){
    if(typeof key!=='string'||seen.has(key)||!chats.has(key))return null;
    seen.add(key);
  }
  if(chats.size!==order.length)return null;
  for(const chat of bodyChats)if(!seen.has(chat.key))return null;
  return {sample:{...top,chats:order.map(key=>chats.get(key))},top,chats,order};
}
function liveBuildSample(body,rev,since){
  if(body&&body.delta===true){
    if(!since||!liveBase.rev||liveBase.rev!==body.base||rev!==body.rev||since!==body.base)return null;
    const rebuilt=liveRebuildDelta(liveBase,body);
    if(!rebuilt)return null;
    return {sample:rebuilt.sample,next:{rev,top:rebuilt.top,chats:rebuilt.chats,order:rebuilt.order,polls:liveBase.polls+1,fullAt:liveBase.fullAt}};
  }
  const split=liveSplitSample(body);
  if(!split||!rev)return {sample:body,next:null};
  return {sample:body,next:{rev,...split,polls:0,fullAt:Date.now()}};
}
function liveBaseCommit(next,rev){
  if(!next||!rev){liveBaseReset();return;}
  const copy=structuredClone({top:next.top,chats:next.chats,order:next.order});
  liveBase.rev=next.rev;liveBase.top=copy.top;liveBase.chats=copy.chats;liveBase.order=copy.order;liveBase.polls=next.polls;liveBase.fullAt=next.fullAt;
}
async function pollLive() {
  if(document.hidden)return;
  void loadQuota();
  if(state.liveBusy||(state.loading&&(!state.snapshot)))return;
  state.liveBusy=true;
  try{
    const overlayRequest=nextHostOverlayRequest();
    const requestedSince=liveBaseUsable()?liveBase.rev:null;
    let response=await fetch(requestedSince?`/api/live?since=${requestedSince}`:"/api/live",{cache:"no-store",signal:AbortSignal.timeout(5000)});
    if(!response.ok)throw new Error("HTTP "+response.status);
    let body=await response.json(),liveRev=liveHeader(response);
    let built=liveBuildSample(body,liveRev,requestedSince);
    if(!built){
      // Delta mismatch: drop the base and refetch the full sample once. Not a transport failure.
      liveBaseReset();
      response=await fetch("/api/live",{cache:"no-store",signal:AbortSignal.timeout(5000)});
      if(!response.ok)throw new Error("HTTP "+response.status);
      body=await response.json();liveRev=liveHeader(response);
      built=liveBuildSample(body,liveRev,null);
    }
    const sample=built.sample,sampleAt=stamp(sample?.generatedAt),now=Date.now();
    if(!sample||typeof sample!=='object'||!Array.isArray(sample.chats)||!Number.isFinite(sampleAt)||sampleAt<=0||sampleAt>now)throw new Error('Invalid live sample timestamp');
    liveBaseCommit(built.next,liveRev);
    const overlayChanged=acceptHostOverlay(sample.hostOverlay,overlayRequest);
    if(state.liveAcceptedGeneratedAt==null||sampleAt>=state.liveAcceptedGeneratedAt){
      if(!runwayCurrentEvidenceFresh(now))state.liveRecoveryPending=true;
      state.live=sample;state.liveAcceptedGeneratedAt=sampleAt;state.liveSampleAccepted=true;
    }
    markOk();
    const result=applyLive(state.snapshot,state.live);
    if(state.snapshot&&(overlayChanged||result.changed||state.loading))tick();
    if(Date.now()-state.lastWatcherFetchAt>10000)void loadWatcher();
    const structural=Boolean(state.live.structureStamp&&state.snapshot?.structureStamp&&state.live.structureStamp!==state.snapshot.structureStamp);
    const fresh=result.outside.filter(([key,at])=>state.outsideSeen.get(key)!==at);
    // A chat live no longer lists (archived, deleted) can never arrive, so it must not keep asking.
    const listed=new Set(state.live.chats.map(chat=>chat.key));
    for(const key of state.pendingOutside.keys())if(!listed.has(key))state.pendingOutside.delete(key);
    fresh.forEach(([key,at])=>state.pendingOutside.set(key,at));
    if((structural||fresh.length||state.pendingOutside.size)&&Date.now()-state.structuralRefreshAt>STRUCTURE_REFRESH_MS){
      state.structuralRefreshAt=Date.now();
      if(state.loading){state.refreshPending=true;state.refreshPendingForce=true;}
      else void refresh(true);
    }
  }catch{markFail();}finally{state.liveBusy=false;}
}
/* ---------- interaction ---------- */
async function openInCodex(thread, button) {
  if(!thread)return false;
  try {
    const api=window.pywebview?.api;
    let result;
    if(typeof api?.open_thread==="function"){
      result=await waitForBridge(api.open_thread(thread),10000,"Open in Codex timed out.");
    }else{
      const response=await fetch("/api/open?thread="+encodeURIComponent(thread),{cache:"no-store",signal:AbortSignal.timeout(5000)});
      result=await response.json();
      if(!response.ok)return false;
    }
    if(!result?.ok)return false;
    if(button?.classList){button.classList.add("copied");setTimeout(()=>button.classList.remove("copied"),1200);}
    return true;
  } catch {return false;}
}
// Why an answer did not go through, as one visible line under the choices; a screen reader hears it once.
function questionFailure(button, text) {
  const box=button?.closest?.('.q-opts');if(!box)return;
  box.querySelector('.q-fail')?.remove();
  if(!text)return;
  const line=document.createElement('span');line.className='q-action-note q-fail';line.setAttribute('role','alert');
  line.textContent=text.length>60?text.slice(0,59).trimEnd()+'…':text;
  box.appendChild(line);
}
async function copyAndOpenAnswer(thread, answer, button) {
  if(!thread||!answer||button?.disabled)return;
  if(button)button.disabled=true;
  const copied=await copyText(answer);
  const opened=await openInCodex(thread);
  if(button){
    questionFailure(button,opened?"":"Could not open Codex. Open the task to choose.");
    button.classList.add(opened?"opened":"send-failed");
    button.setAttribute?.('aria-label',opened?"Codex task opened. Select this choice in its question prompt; the choice was "+(copied?"also copied.":"not copied."):"Could not open Codex. Open the task and select this choice in its question prompt.");
    setTimeout(()=>{button.disabled=false;},1000);
  }
}
async function queueAnswer(thread, message, button) {
  if(!thread||!message||button?.disabled)return;
  const api=window.pywebview?.api;
  if(typeof api?.queue_message!=="function")return {ok:false,error:"Queue is unavailable on this host."};
  if(button)button.disabled=true;
  try {
    const result=await waitForBridge(api.queue_message(thread,message),20000,"Queue status unknown. Check the Codex task before retrying.");
    if(!result?.ok){
      questionFailure(button,String(result?.error||"Could not queue this message."));
      if(button){button.classList.add("send-failed");button.setAttribute?.('aria-label',result.error||"Could not queue this message.");}
      return result;
    }
    questionFailure(button,"");
    if(button){button.classList.add("sent");button.setAttribute?.('aria-label',result.detail||"Queued for the next turn. This does not answer the pending question.");const label=button.querySelector("span");if(label)label.textContent="Queued";}
    return result;
  } catch {
    questionFailure(button,"Queue status unknown. Check Codex before retrying.");
    if(button){button.classList.add("send-failed");button.setAttribute?.('aria-label',"Queue status unknown. Check the Codex task before retrying.");}
    return {ok:false,status:"unknown"};
  } finally {if(button&&!button.classList.contains("sent"))setTimeout(()=>{button.disabled=false;},1000);}
}
async function copyText(text, button) {
  let copied=false;
  try { await navigator.clipboard.writeText(text);copied=true; }
  catch {
    let area;
    try { area=document.createElement("textarea");area.value=text;document.body.appendChild(area);area.select();copied=Boolean(document.execCommand("copy")); }
    catch {copied=false;}
    finally {area?.remove?.();}
  }
  if(button?.classList){button.classList.add("copied");setTimeout(()=>button.classList.remove("copied"),1200);}
  return copied;
}
function togglePin(key) {
  let chat=state.forest?.rows.find(c=>c.key===key);
  const visited=new Set();
  while(chat?.canonicalParentKey&&!visited.has(chat.key)){visited.add(chat.key);const parent=state.forest.rows.find(c=>c.key===chat.canonicalParentKey);if(!parent)break;chat=parent;}
  if(!chat)return;
  state.pins.has(chat.key)?state.pins.delete(chat.key):state.pins.add(chat.key);
  try{localStorage.setItem("tokenTrackerPinsV2",JSON.stringify([...state.pins]));}catch{}
}
function setWindow(days) {
  if(!WINDOWS.includes(days))return;
  state.windowDays=days;
  try{localStorage.setItem("tokenTrackerRunwayWindow",String(days));}catch{}
}
function openSearch(open) {
  state.searchOpen=open;
  const header=$("#chats-head"),toggle=$("#search-toggle"),input=$("#chat-search");
  if(open){if(header)header.hidden=false;if(toggle)toggle.hidden=false;}
  header?.classList?.toggle("searching",open);
  setNotch(false);
  if(open)input?.focus?.();
  else {if(state.query){state.query="";if(input)input.value="";queueSelectionRefresh();}if($('.widget')?.contains?.(document.activeElement))$('#dashboard-open')?.focus?.({preventScroll:true});}
}
function jumpTo(target, sub) {
  if(parseQuery(state.query).active&&state.forest&&!visibleRoots(state.forest).some(c=>c.key===target))openSearch(false);
  const chat=state.forest?.roots.find(c=>c.key===target);
  if(chat&&!inWindow(chat,state.windowDays)&&!state.pins.has(chat.key))setWindow(WINDOWS.find(d=>inWindow(chat,d))||7);
  if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));
  const list=$("#chat-list");if(!realDom(list))return;
  const el=[...list.children].find(e=>e.dataset.key===target);if(!el)return;
  const focus=sub?[...el.querySelectorAll("[data-sub]")].find(e=>e.dataset.sub===sub)||el:el;
  const behavior=reducedMotion()?"auto":"smooth";
  if(sub)setTree(target);
  focus.scrollIntoView?.({block:"nearest",behavior});
  // Once layer 2 has opened, bring the whole chat (row, panel, tray) into view.
  setTimeout(()=>{(focus===el?el:focus).scrollIntoView?.({block:"nearest",behavior});},reducedMotion()?0:220);
  focus.classList.remove("flash");void focus.offsetWidth;focus.classList.add("flash");
  setTimeout(()=>focus.classList.remove("flash"),1300);
}
// The card and every card above it in the tree.
function runwayLineage(key) {
  const rows=state.forest?.rows||[],byKey=new Map(rows.map(chat=>[chat.key,chat])),keys=[],seen=new Set();
  for(let chat=byKey.get(key);chat&&!seen.has(chat.key);chat=byKey.get(treeParentKey(chat))){seen.add(chat.key);keys.push(chat.key);}
  return keys;
}
function handleClick(event) {
  const hadPopover=Boolean(state.popover);
  const button=event.target.closest("[data-action]");
  const pop=$("#popover");
  // A question set aside by search or Insights is dismissed by any click that is not part of those.
  if(state.parkedQuestion&&!state.popover&&!(['search','search-close','dashboard','open-settings'].includes(button?.dataset.action)||event.target?.closest?.('#chats-head')||event.target?.closest?.('#dashboard-view')))state.parkedQuestion=null;
  if(pop&&!pop.hidden&&!(pop.contains?.(event.target))&&button?.dataset.action!=="watcher"){
    // Search leaves an open question open (it is set aside only if its row is filtered out);
    // going to Insights or Settings sets it aside until the list is back.
    const asking=state.popover?.dataset?.action==='runway-question';
    // A click inside Insights (its close button included) is not a click on the list: with reduced motion,
    // Insights closes and restores the question during this same click, so leave it open.
    if(asking&&(['search','search-close'].includes(button?.dataset.action)||event.target?.closest?.('#chats-head')||event.target?.closest?.('#dashboard-view'))){}
    else if(asking&&['dashboard','open-settings'].includes(button?.dataset.action))parkQuestion();
    else closePopover();
  }
  // Touch has no hover: a tap on a parent card or its arrow opens or closes its tree. A mouse click does neither.
  const tapped=event.pointerType==='touch'||event.pointerType==='pen';
  if(!button){
    const card=tapped&&!hadPopover&&!event.target?.closest?.('button,a,input,#popover,[data-action]')&&event.target?.closest?.('.chat.has-agents>.row');
    if(card){const fold=card.querySelector?.('.runway-fold');if(fold)setTree(state.openTree===fold.dataset.key?null:fold.dataset.key);}
    return;
  }
  const {action,key}=button.dataset;
  if(action==='fold'){if(tapped)setTree(state.openTree===key?null:key);return;}
  if(action==='widget-lock'){void toggleWidgetLock();return;}
  if(action==='open-settings'){openDashboard('settings');return;}
  if(action==='track-claude'){void openClaudeTracking();return;}
  if(action==='jump-waiting'){jumpToWaiting();return;}
  if(action==='source'){setSource(button.dataset.source);return;}
  if(action==='dashboard'){openDashboard();return;}
  if(action==='keep-open'){void toggleKeepOpen();return;}
  if(action==='use-reset'){openResetPanel(button.dataset.provider,button);return;}

  if(action==="pin"){togglePin(key);closePopover();queueSelectionRefresh();}
  else if(action==="copy"){copyText(button.dataset.copy,button);closePopover();return;}
  // Answering: copy the chosen option, then open that exact chat in Codex so it is one paste away.
  else if(action==="answer"){copyAndOpenAnswer(button.dataset.thread,button.dataset.answer,button);return;}
  else if(action==="queue-answer"){queueAnswer(button.dataset.thread,button.dataset.answer,button);return;}
  else if(action==="open"){openInCodex(button.dataset.thread,button);return;}
  else if(action==="runway-question"){
    const chat=state.forest?.rows.find(item=>item.key===key);if(!chat||!runwayWaiting(chat))return;
    // A waiting question opens its chat: the card it sits under has to be on screen.
    setTree(runwayLineage(chat.key).at(-1));
    if(!isCodexChat(chat)){openQuestion(chat,button);return;}
    openInCodex(chat.id,button);return;
  }
  else if(action==="close-popover"){state.parkedQuestion=null;closePopover({restoreFocus:true});return;}
  else if(action==="jump"){jumpTo(button.dataset.target,button.dataset.sub);return;}
  else if(action==='quiet-toggle'){state.quietOpen=!state.quietOpen;if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));return;}
  else if(action==='quiet-dismiss'){
    const forest=state.forest;if(forest)for(const rows of quietGroups(forest,visibleRoots(forest),parseQuery(state.query)))for(const chat of rows)state.quietDismissed.set(chat.key,quietToken(chat));
    state.quietOpen=false;if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));return;
  }
  else if(action==='hide-chat'){state.hiddenChats.has(key)?state.hiddenChats.delete(key):state.hiddenChats.add(key);saveHiddenChats();if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));return;}
  else if(action==='show-hidden'){state.showHidden=!state.showHidden;if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));queueSelectionRefresh();return;}
  else if(action==="analytics"){state.analyticsOpen=!state.analyticsOpen;if(state.snapshot)renderAnalytics(state.snapshot);return;}
  else if(action==="window"){setWindow(Number(button.dataset.days));queueSelectionRefresh();}
  else if(action==="watcher"){if(state.popover===button)closePopover();else{const html=watcherPopoverHTML(button.dataset.provider);if(html){openPopover(html,button);void loadIdentityPolicyWarnings(button);}else closePopover();}return;}
  else if(action==="reset-settings"){closePopover();const api=window.pywebview?.api;if(typeof api?.open_reset_actions==="function")void waitForBridge(api.open_reset_actions(),10000,"Settings window could not be opened.").catch(()=>{});return;}
  else if(action==="search"){openSearch(!state.searchOpen);}
  else if(action==="search-close"){openSearch(false);}
  else if(action==="refresh"){refresh(true);return;}
  if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));
}
function handleKey(event) {
  // A held Enter must not press what it just opened, or whatever took the focus after it.
  if(event.repeat&&(event.key==='Enter'||event.key===' ')&&event.target?.closest?.('#reset-panel,button.rr-banked')){event.preventDefault();return;}
  const typing=/INPUT|TEXTAREA/.test(event.target?.tagName||"");
  if(event.key==="Escape"){
    if(dashboardState.open||dashboardState.closing){event.preventDefault();event.stopImmediatePropagation?.();closeDashboard();return;}
    if(resetPanel.open){closeResetPanel({restoreFocus:true});event.preventDefault();event.stopImmediatePropagation?.();return;}
    if(state.popover){closePopover({restoreFocus:true});event.preventDefault();event.stopImmediatePropagation?.();if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));return;}
    if(state.searchOpen){openSearch(false);event.preventDefault();event.stopImmediatePropagation?.();if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));return;}
    return;
  }
  if(!typing&&(event.key==="/"||(event.ctrlKey&&event.key.toLowerCase()==="k"))){event.preventDefault();openSearch(true);return;}
  if(!typing&&(event.key==="Enter"||event.key===" ")&&event.target?.getAttribute?.("role")==="button"){event.preventDefault();event.target.click();}
}
function queueSelectionRefresh(){if(window.__TOKEN_TRACKER_TEST__)return;clearTimeout(state.selectionTimer);state.selectionTimer=setTimeout(()=>refresh(),250);}
window.tokenTrackerRefresh=refresh;
window.__tokenTrackerTest={claudeTracking,loadClaudeTracking,pollClaudeTracking,syncTrackHint,openClaudeTracking,state,coldLeft,matchesQuery,compactModeForState,render,openPopover,closePopover,parkQuestion,restoreParkedQuestion,openQuestion,dashboardState,openDashboard:tab=>openDashboard(tab),closeDashboard:()=>closeDashboard(),buildForest,visibleRoots,renderRunwayCounts,jumpToWaiting,setTree,setupRunwayTrees,paceHTML,windowGone,limitWindow,limitWindows,noteQuotaFalls,runOutText,tick,renderChats,renderResets,renderTotals,handleClick,handleKey,applyLive,pollLive,liveBase,liveBaseReset,liveSplitSample,liveRebuildDelta,liveBuildSample,liveBaseCommit,runwayRank,dataIsStale,clockNow,renderUpdatedMarker,refresh,scheduleBootstrapRetry,loadWatcher,applyWatcherLimits,applyQuotaSamples,reconcileSnapshotQuotas,acceptSnapshotCache,validateSnapshotCache,isoObservationTime,watcherLoader,statsUrl,runway:true,compact:true,keepOpenState,handleVisibilityChange,trackerSnippet,notch,widgetLock,setNotch,syncNotch,notchHeight,syncMonitors,selectMonitor,applyMonitorResult,monitorSignature,predictedInspectLayoutWidth,writeInspectLayoutWidth,applyInspectLayoutWidth,refreshInspectCssScale,noteInspectViewportResize,cancelInspectLayoutReconcile,getMonitorState:()=>monitorState,getInspectWidthState:()=>({width:inspectLayoutWidth,signature:inspectMonitorSignature,cssScale:inspectCssScaleSignature,cacheKey:inspectWidthCacheKey,generation:inspectLayoutGeneration,correctionUsed:inspectWidthCorrectionUsed,correctedWidths:new Map(correctedInspectWidths),expectedSignature:inspectExpectedSignature,requestGeneration:inspectRequestGeneration,resizeGeneration:inspectResizeGeneration,requestResizeGeneration:inspectRequestResizeGeneration,bridgeBusy:compactBridge.busy,appliedSignature:compactBridge.appliedSignature,pendingSignature:compactBridge.pending?.signature||null}),syncWidgetLock,applyWidgetLock,setWidgetLock,toggleWidgetLock,recenterWidget,syncKeepOpen,applyKeepOpen,setKeepOpen,toggleKeepOpen,runwayCurrentEvidenceFresh,RUNWAY_EVIDENCE_MAX_AGE_MS,runwayStateElapsed,runwayCounts,runwayTitle,runwayAgentHasNewMessage,runwayMessageAge,runwayQuestionPopover,runwayVisibleActive,runwayRecentlyUnavailable,runwayPatchContent,patchKeyed,isAsking,runwayWaiting,runwayExecutionView,runwayEffectiveStatus,runwayRunning,runInfo,setupWindowDrag,
  renderLoading,acceptHostOverlay,nextHostOverlayRequest,getAcceptedHostOverlay:()=>acceptedHostOverlay,
  nextWindowWithChats,parseQuery,cacheWarmth,warmthView,resetAt,resetParts,resetView,countdown,quotaCountdown,elapsedDuration,runSpan,ageShort,dayWord,providersFor,limitProvidersFor,sourceNames,effectiveSource,treeParentKey,runwayModelLabel,syncCompactClock,
  setupNotch,questionDismissToken,watcherTone,rollup,ownState,rowHTML,trayEntries,traySummaryHTML,trayState,agentStats,totalStats,statStripHTML,watcherPopoverHTML,isVisibleAgent,chatBlockHTML,
  normalizeStatus,statusRank,contextTone,fmt,money,safeNumber,agentLabel,modelLabel,runwayStatus,runwayActivityAge,runwayActivityEvidence,runwayDetailHTML,runwayTelemetryHTML,jumpTo,isAutoReview,setWindow,filesHTML,optionsHTML,copyAndOpenAnswer,queueAnswer,analyticsHTML,renderAnalytics,renderGreeterStatus};
Object.assign(window.__tokenTrackerTest,{sourceNames,effectiveSource,setSource,updateSourceSwitch,providersFor,limitProvidersFor,liveIdentity,resumeCommand,runwayExecutionView,runwayWaiting,isAsking,runwayVisibleActive,applyIdentityPayload,policyWarningHTML,validPublicProviderPolicy,initialActiveSource,openDashboard,closeDashboard,dashboardState});window.__tokenTrackerTest.bankedResetView=bankedResetView;Object.assign(window.__tokenTrackerTest,{setProviderDisplay,providerDisplayOf,policySourceNames,shownLimits,treeProvidersFor,renderLimits,applyWatcherLimits,quotaBootstrapTargets});window.__tokenTrackerTest.widgetLock=widgetLock;window.__tokenTrackerTest.loadQuota=loadQuota;window.__tokenTrackerTest.loadProviderPolicy=loadProviderPolicy;window.__tokenTrackerTest.quotaBootstrap=quotaBootstrap;window.__tokenTrackerTest.quotaLoader=quotaLoader;window.__tokenTrackerTest.validQuotaMetadata=validQuotaMetadata;
if(!window.__TOKEN_TRACKER_TEST__){
  document.addEventListener("click",handleClick);
  document.addEventListener("keydown",handleKey);
  window.addEventListener?.('resize',()=>{noteInspectViewportResize();refreshInspectCssScale();scheduleNotchSize();},{passive:true});
  window.visualViewport?.addEventListener?.('resize',()=>{if(refreshInspectCssScale()&&notch.mode==='inspect'){noteInspectViewportResize();scheduleNotchSize();}},{passive:true});
  $("#chat-search")?.addEventListener("input",event=>{state.query=event.target.value;if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));queueSelectionRefresh();});
  $("#chat-list")?.addEventListener("pointerenter",()=>{state.pointerInList=true;});
  $("#chat-list")?.addEventListener("pointerleave",()=>{state.pointerInList=false;if(state.snapshot)renderChats(treeProvidersFor(state.snapshot));});
  {
    $("#window-minimize")?.addEventListener("click",()=>window.pywebview?.api?.minimize?.());
    $("#window-fit")?.addEventListener("click",()=>window.pywebview?.api?.fit?.());
    $("#window-maximize")?.addEventListener("click",()=>window.pywebview?.api?.toggle_maximize?.());
    $("#window-close")?.addEventListener("click",()=>window.pywebview?.api?.close?.());
  }
  $(".widget").classList.add("loading");
  setupNotch();setupWindowDrag();renderLoading();void loadProviderPolicy();void loadQuota();refresh();setInterval(tick,1000);setInterval(()=>{if(!document.hidden)refresh();},FULL_REFRESH_MS);setInterval(pollLive,LIVE_MS);setInterval(pollToday,TODAY_REFRESH_MS);
  document.addEventListener("visibilitychange",handleVisibilityChange);
  // The settings window says when the switch was used, so the hint doesn't wait for the next check.
  window.addEventListener?.('storage',event=>{if(event.key==='branchglanceClaudeTracking')void loadClaudeTracking();});
}
