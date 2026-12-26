import {spawn, execFileSync} from "node:child_process";
import {mkdtemp, readFile, rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";

const slots=["wyckoff","smc","elliott","hybrid"];
const names=["Wyckoff","Smart Money Concepts","Elliott Wave","Hybrid"];
const frames=["M15","H1","M30","M5"];
const chosen=["EURUSD","GBPUSD","USDJPY","US30"];
const base="http://127.0.0.1:8000";
const chrome=process.env.STUDIO_CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label,timeout=20000){
 const end=Date.now()+timeout;let last;
 while(Date.now()<end){try{const v=await fn();if(v)return v;}catch(e){last=e;}await sleep(150);}
 throw Error("Timed out: "+label+(last?" ("+last.message+")":""));
}
async function get(path){const r=await fetch(base+path);if(!r.ok)throw Error("GET "+r.status);return r.json();}
async function post(path,body){const r=await fetch(base+path,{method:"POST",headers:{
 "Content-Type":"application/json","Origin":"http://localhost:3100","X-Studio-Control":"local-demo"},body:JSON.stringify(body)});
 if(!r.ok)throw Error("POST "+r.status+" "+(await r.json()).detail);return r.json();}
class CDP{
 constructor(url){this.ws=new WebSocket(url);this.id=0;this.pending=new Map();
  this.ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&this.pending.has(m.id)){
   const p=this.pending.get(m.id);this.pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);}};}
 async ready(){await until(()=>this.ws.readyState===1,"CDP socket");}
 send(method,params={}){const id=++this.id;return new Promise((resolve,reject)=>{
  this.pending.set(id,{resolve,reject});this.ws.send(JSON.stringify({id,method,params}));});}
 async eval(fn,...args){const r=await this.send("Runtime.evaluate",{expression:"("+fn.toString()+")(..."+JSON.stringify(args)+")",
  returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.text);return r.result.value;}
 close(){this.ws.close();}
}
const original={},selectionResponseMs=[];let browser,cdp,bcdp,profile;
async function waitSelection(slot,sym,tf){
 return until(async()=>{const v=await get("/api/demo/"+slot+"/selection");
  if(v.state==="rejected")throw Error(v.reason);
  return v.active_symbol===sym&&v.active_timeframe===tf&&v.state!=="pending";},slot+" selection",30000);
}
try{
 for(const slot of slots){const v=await get("/api/demo/"+slot+"/selection");
  if(!v.active_symbol||v.state==="pending")throw Error("Slot not stable: "+slot);
  original[slot]=[v.active_symbol,v.active_timeframe];
  for(const q of ["XAUUSD","EURUSD","GBPUSD","USDJPY","US30"]){
   const page=await get("/api/demo/"+slot+"/symbols?limit=5&query="+q);
   if(!page.selectable||!page.symbols.some(x=>x.symbol===q))throw Error(slot+" missing "+q);
  }
 }
 profile=await mkdtemp(join(tmpdir(),"studio-browser-test-"));
 browser=spawn(chrome,["--headless=new","--window-size=1600,1000","--remote-debugging-port=0","--user-data-dir="+profile,
  "--no-first-run","--no-default-browser-check","--disable-background-networking","about:blank"],
  {windowsHide:true,stdio:"ignore"});
 const port=await until(async()=>{const x=await readFile(join(profile,"DevToolsActivePort"),"utf8");return Number(x.split("\n")[0]);},"Chrome startup");
 const targets=await (await fetch("http://127.0.0.1:"+port+"/json/list")).json();
 const version=await (await fetch("http://127.0.0.1:"+port+"/json/version")).json();
 bcdp=new CDP(version.webSocketDebuggerUrl);await bcdp.ready();
 cdp=new CDP(targets.find(t=>t.type==="page").webSocketDebuggerUrl);await cdp.ready();
 await cdp.send("Page.enable");await cdp.send("Runtime.enable");
 await cdp.send("Page.navigate",{url:"http://localhost:3100/"});
 await until(()=>cdp.eval(()=>document.querySelectorAll(".qt-terminal").length===4),"four panels");
 await until(()=>cdp.eval(()=>document.querySelector(".qt-global")?.textContent.includes("SSE")),"hydrated SSE");
 for(let i=0;i<slots.length;i++){
  await cdp.eval(i=>document.querySelectorAll(".qt-terminal")[i].querySelector(".qt-symbol").click(),i);
  await until(()=>cdp.eval(()=>!!document.querySelector(".qt-popover input")),"picker");
  for(const query of ["XAUUSD","EURUSD","GBPUSD","USDJPY","US30"]){
   await cdp.eval(q=>{const el=document.querySelector(".qt-popover input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(el,q);
    el.dispatchEvent(new Event("input",{bubbles:true}));},query);
   await until(()=>cdp.eval(q=>[...document.querySelectorAll(".qt-symbol-row b")].some(e=>e.textContent===q),query),
    slots[i]+" search "+query);
  }
  if(i===0){
   await cdp.eval(()=>[...document.querySelectorAll(".qt-pop-head button")].find(e=>e.textContent==="Refresh").click());
   await until(()=>cdp.eval(()=>document.querySelector(".qt-popover input")?.value==="US30"&&
    document.querySelector(".qt-pop-head")?.textContent.includes("Ready")),"catalog refresh acknowledgement",30000);
  }
  const sym=chosen[i],selectedAt=performance.now();
  await cdp.eval(q=>{const el=document.querySelector(".qt-popover input");
   Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(el,q);
   el.dispatchEvent(new Event("input",{bubbles:true}));},sym);
  await until(()=>cdp.eval(q=>[...document.querySelectorAll(".qt-symbol-row")].some(e=>!e.disabled&&e.querySelector("b")?.textContent===q),sym),"selectable "+sym);
  await cdp.eval(q=>[...document.querySelectorAll(".qt-symbol-row")].find(e=>e.querySelector("b")?.textContent===q).click(),sym);
  await until(()=>cdp.eval((i,sym)=>document.querySelectorAll(".qt-symbol")[i].textContent.includes(sym),i,sym),"UI active "+sym);
  selectionResponseMs.push(Math.round(performance.now()-selectedAt));
  await waitSelection(slots[i],sym,(await get("/api/demo/"+slots[i]+"/selection")).active_timeframe);
  await cdp.eval((name,frame)=>{const el=document.querySelector('select[aria-label="'+name+' timeframe"]');
   Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,"value").set.call(el,frame);
   el.dispatchEvent(new Event("change",{bubbles:true}));},names[i],frames[i]);
  await waitSelection(slots[i],sym,frames[i]);
  await until(()=>cdp.eval((name,frame)=>document.querySelector('select[aria-label="'+name+' timeframe"]').value===frame,names[i],frames[i]),"UI timeframe");
  console.log(slots[i]+": picker searches and "+sym+" "+frames[i]+" applied");
 }
 await cdp.eval(()=>[...document.querySelectorAll(".qt-global button")].find(e=>e.textContent==="Sync mode").click());
 await until(()=>cdp.eval(()=>!!document.querySelector('input[aria-label="Exact broker symbol for all terminals"]')),"sync mode");
 await cdp.eval(()=>{const el=document.querySelector('input[aria-label="Exact broker symbol for all terminals"]');
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(el,"XAUUSD");
  el.dispatchEvent(new Event("input",{bubbles:true}));});
 await cdp.eval(()=>[...document.querySelectorAll(".qt-global button")].find(e=>e.textContent==="Apply to all").click());
 for(const slot of slots)await waitSelection(slot,"XAUUSD","M15");
 console.log("Sync: four selections applied");
 await cdp.eval(()=>[...document.querySelectorAll(".qt-global button")].find(e=>e.textContent==="Independent").click());
 for(const sym of ["EURUSD","GBPUSD","USDJPY"]){
  await cdp.eval(()=>document.querySelector(".qt-terminal .qt-symbol").click());
  await until(()=>cdp.eval(()=>!!document.querySelector(".qt-popover input")),"rapid picker");
  await cdp.eval(q=>{const el=document.querySelector(".qt-popover input");
   Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(el,q);
   el.dispatchEvent(new Event("input",{bubbles:true}));},sym);
  await until(()=>cdp.eval(q=>[...document.querySelectorAll(".qt-symbol-row")].some(e=>!e.disabled&&e.querySelector("b")?.textContent===q),sym),"rapid search");
  await cdp.eval(q=>[...document.querySelectorAll(".qt-symbol-row")].find(e=>e.querySelector("b")?.textContent===q).click(),sym);
  await until(()=>cdp.eval(()=>!document.querySelector(".qt-popover")),"picker closed");
 }
 await waitSelection("wyckoff","USDJPY","M15");
 console.log("Rapid selection: final USDJPY applied");
 await cdp.send("Page.reload");
 await until(()=>cdp.eval(()=>document.querySelectorAll(".qt-terminal").length===4),"reload");
 await until(()=>cdp.eval(()=>document.querySelectorAll("svg.qt-svg").length===4),"four charts");
 await cdp.eval(()=>[...document.querySelectorAll(".qt-terminal .qt-tabs button")].filter(e=>e.textContent==="History").forEach(e=>e.click()));
 await until(()=>cdp.eval(()=>document.querySelectorAll('select[aria-label="History scope"]').length===4),"history scopes");
 await cdp.eval(()=>document.querySelectorAll('select[aria-label="History scope"]').forEach(el=>{
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,"value").set.call(el,"Strategy Only");
  el.dispatchEvent(new Event("change",{bubbles:true}));
 }));
 await until(()=>cdp.eval(()=>[...document.querySelectorAll('select[aria-label="History scope"]')].every(e=>e.value==="Strategy Only")),"history strategy filter");
 await cdp.eval(()=>document.querySelectorAll(".qt-terminal").forEach(el=>{
  const b=el.querySelector('button[aria-label="Zoom out"]');for(let i=0;i<10;i++)b?.click();
 }));
 await sleep(500);
 await cdp.send("Performance.enable");
 const metricsBefore=await cdp.send("Performance.getMetrics");
 const processesBefore=(await bcdp.send("SystemInfo.getProcessInfo")).processInfo;
 const stats=await cdp.eval(async()=>{
  let count=0,start=performance.now(),last=start,max=0;
  await new Promise(resolve=>{function frame(t){count++;max=Math.max(max,t-last);last=t;
   if(t-start<3000)requestAnimationFrame(frame);else resolve();}requestAnimationFrame(frame);});
  return {frames:count,elapsedMs:Math.round(last-start),maxFrameMs:Math.round(max),
   heapBytes:performance.memory?.usedJSHeapSize??null,
   renderCommitMs:[...document.querySelectorAll(".qt-terminal")].map(e=>[...e.querySelectorAll(".qt-feed")].map(x=>x.textContent.match(/Render ([0-9.]+)ms/)?.[1]).find(Boolean)??null),
   charts:document.querySelectorAll("svg.qt-svg").length,
   candles:[...document.querySelectorAll("svg.qt-svg")].map(e=>e.querySelectorAll('rect[fill="#26c6a0"],rect[fill="#ef647e"]').length)};
 });
 const processesAfter=(await bcdp.send("SystemInfo.getProcessInfo")).processInfo;
 const metricsAfter=await cdp.send("Performance.getMetrics");
 const before=new Map(processesBefore.map(p=>[p.id,p.cpuTime]));
 const cpuSeconds=processesAfter.reduce((n,p)=>n+(before.has(p.id)?Math.max(0,p.cpuTime-before.get(p.id)):0),0);
 const ids=processesAfter.map(p=>p.id).filter(Number.isInteger);
 let workingSetBytes=null;
 if(process.platform==="win32"&&ids.length){
  const cmd="(Get-Process -Id "+ids.join(",")+" -ErrorAction SilentlyContinue | Measure-Object WorkingSet64 -Sum).Sum";
  workingSetBytes=Number(execFileSync("powershell.exe",["-NoProfile","-NonInteractive","-Command",cmd],{windowsHide:true,encoding:"utf8"}).trim());
 }
 const metricDelta=name=>((metricsAfter.metrics.find(m=>m.name===name)?.value??0)-(metricsBefore.metrics.find(m=>m.name===name)?.value??0))*1000;
 console.log("Chrome headless benchmark "+JSON.stringify({...stats,selectionResponseMs,cpuSeconds,workingSetBytes,
  scriptMs:Math.round(metricDelta("ScriptDuration")),layoutMs:Math.round(metricDelta("LayoutDuration"))}));
 const shot=await cdp.send("Page.captureScreenshot",{format:"png"});
 const {writeFile}=await import("node:fs/promises");
 if(process.env.STUDIO_SCREENSHOT)await writeFile(process.env.STUDIO_SCREENSHOT,Buffer.from(shot.data,"base64"));
}catch(e){
 console.error(e.message);process.exitCode=1;
 if(cdp){try{
  console.error("UI "+JSON.stringify(await cdp.eval(()=>({title:document.title,
   panels:document.querySelectorAll(".qt-terminal").length,pickers:document.querySelectorAll(".qt-popover").length,
   buttons:[...document.querySelectorAll(".qt-symbol")].map(e=>e.textContent),
   body:document.body.innerText.slice(0,1200)}))));
  if(process.env.STUDIO_SCREENSHOT){const {writeFile}=await import("node:fs/promises");
   const shot=await cdp.send("Page.captureScreenshot",{format:"png"});await writeFile(process.env.STUDIO_SCREENSHOT,Buffer.from(shot.data,"base64"));}
 }catch(debug){console.error(debug.message);}}
}
finally{
 for(const slot of slots){if(!original[slot])continue;
  try{const [symbol,timeframe]=original[slot],v=await get("/api/demo/"+slot+"/selection");
   if(v.active_symbol!==symbol||v.active_timeframe!==timeframe){
    await post("/api/demo/"+slot+"/selection",{symbol,timeframe,expected_generation:v.generation});
    await waitSelection(slot,symbol,timeframe);
   }
  }catch(e){console.error("Restore "+slot+": "+e.message);process.exitCode=1;}
 }
 cdp?.close();bcdp?.close();
 if(browser){browser.kill();await new Promise(r=>browser.once("exit",r));}
 if(profile)await rm(profile,{recursive:true,force:true,maxRetries:10,retryDelay:200});
}
