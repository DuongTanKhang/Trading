// Read-only browser smoke test. Never starts a strategy or sends an order.
import {spawn} from "node:child_process";
import {mkdir,readFile,rm} from "node:fs/promises";
import {resolve,dirname,join} from "node:path";
import {randomUUID} from "node:crypto";
const base=resolve("backend/data/launcher"),profile=join(base,"signal-browser-"+randomUUID());
const chrome=process.env.STUDIO_CHROME||"C:/Program Files/Google/Chrome/Application/chrome.exe";
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label){
 const end=Date.now()+30000;
 while(Date.now()<end){try{const v=await fn();if(v)return v;}catch{}await sleep(150);}
 throw Error("Timed out: "+label);
}
let browser,ws;
try{
 await mkdir(profile,{recursive:true});
 browser=spawn(chrome,["--headless=new","--window-size=1600,1000","--remote-debugging-port=0",
  "--user-data-dir="+profile,"--no-first-run","--no-default-browser-check","--disable-background-networking","about:blank"],
  {windowsHide:true,stdio:"ignore"});
 const port=await until(async()=>Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]),"Chrome");
 const targets=await(await fetch("http://127.0.0.1:"+port+"/json/list")).json();
 ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);
 await until(()=>ws.readyState===1,"CDP");
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&pending.has(m.id)){
  const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);}};
 const send=(method,params={})=>new Promise((resolve,reject)=>{const i=++id;pending.set(i,{resolve,reject});ws.send(JSON.stringify({id:i,method,params}));});
 const evalPage=async expression=>{const r=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
  if(r.exceptionDetails)throw Error("Page evaluation failed");return r.result.value;};
 await send("Page.enable");await send("Page.navigate",{url:"http://localhost:3100/"});
 await until(()=>evalPage('document.querySelector(".qt-global")?.textContent.includes("SSE")'),"hydration");
 await until(()=>evalPage('document.querySelectorAll(".si-card").length===4'),"signal cards");
 for(let i=0;i<4;i++){
  await evalPage('document.querySelectorAll(".si-card button")['+i+'].click()');
  await until(()=>evalPage('!!document.querySelector("dialog.si-dialog[open]")'),"insight dialog");
  const ok=await evalPage('document.querySelector("dialog.si-dialog").textContent.includes("Execution")');
  if(!ok)throw Error("Verified insight not available for terminal "+i);
  if(i===3){
   await until(()=>evalPage('document.querySelectorAll("dialog.si-dialog details").length>=3'),"hybrid votes");
   await evalPage('document.querySelector("dialog.si-dialog details").open=true');
  }
  await evalPage('Array.from(document.querySelectorAll("dialog.si-dialog button")).find(b=>b.textContent==="Signal history").click()');
  await until(()=>evalPage('!!document.querySelector("dialog.si-dialog .si-history-list") && !document.querySelector(".si-history-list").textContent.includes("Loading")'),"signal history");
  await evalPage('Array.from(document.querySelectorAll("dialog.si-dialog button")).find(b=>b.textContent==="Close").click()');
 }
 console.log("PASS: four read-only signal cards and insight dialogs");
}finally{
 ws?.close();if(browser){browser.kill();await sleep(1200);}
 if(dirname(profile)===base&&profile.startsWith(join(base,"signal-browser-")))await rm(profile,{recursive:true,force:true,maxRetries:5,retryDelay:300}).catch(()=>{});
}
