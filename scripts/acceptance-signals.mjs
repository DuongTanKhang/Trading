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
 await send("Page.enable");await send("Page.navigate",{url:process.env.STUDIO_URL||"http://localhost:3100/"});
 await until(()=>evalPage('document.querySelector(".qt-global")?.textContent.includes("SSE")'),"hydration");
 await until(()=>evalPage('document.querySelectorAll(".si-card").length===4'),"signal cards");
 let recordsChecked=0,highlights=0;
 for(let i=0;i<4;i++){
  await evalPage('document.querySelectorAll(".si-card > button")['+i+'].click()');
  await until(()=>evalPage('!!document.querySelector("dialog.si-dialog[open]")'),"insight dialog");
  const ok=await evalPage('document.querySelector("dialog.si-dialog[open]").textContent.includes("Phân tích tín hiệu")');
  if(!ok)throw Error("Insight header missing for terminal "+i);
  const rawClosed=await evalPage('Array.from(document.querySelectorAll("dialog.si-dialog[open] .si-technical")).every(d=>!d.open)');
  if(!rawClosed)throw Error("Unexpected open technical section");
  await evalPage('(()=>{const s=Array.from(document.querySelectorAll("dialog.si-dialog[open] summary")).find(s=>s.textContent==="Dữ liệu kỹ thuật");if(s)s.parentElement.open=true;})()');
  await evalPage('(()=>{const s=Array.from(document.querySelectorAll("dialog.si-dialog[open] summary")).find(s=>s.textContent==="Dữ liệu kỹ thuật");if(s)s.parentElement.open=false;})()');
  await evalPage('Array.from(document.querySelectorAll("dialog.si-dialog[open] button")).find(b=>b.textContent==="Lịch sử tín hiệu").click()');
  await until(()=>evalPage('document.querySelector("dialog.si-dialog[open]").textContent.includes("Bản ghi tín hiệu") && !document.querySelector("dialog.si-dialog[open]").textContent.includes("Đang tải lịch sử")'),"signal history");
  if(await evalPage('document.querySelector("dialog.si-dialog[open]").textContent.includes("Không tải được lịch sử")'))throw Error("History failed for terminal "+i);
  if(await evalPage('!!document.querySelector("dialog.si-dialog[open] .si-history-row")')){
   await evalPage('document.querySelector("dialog.si-dialog[open] .si-history-row").click()');recordsChecked++;
   await until(()=>evalPage('!!document.querySelector("dialog.si-dialog[open] .si-hero")'),"historical record");
   if(await evalPage('document.querySelector("dialog.si-dialog[open]").textContent.includes("Kiểm tra nến đóng mới nhất")'))throw Error("Current checks leaked into history");
   const canHighlight=await evalPage('!!Array.from(document.querySelectorAll("dialog.si-dialog[open] .si-link")).find(b=>b.textContent.includes("Xem trên biểu đồ"))');
   if(canHighlight){
    await evalPage('Array.from(document.querySelectorAll("dialog.si-dialog[open] .si-link")).find(b=>b.textContent.includes("Xem trên biểu đồ")).click()');
    const slot=["wyckoff","smc","elliott","hybrid"][i];
    await sleep(800);
    const diag=await evalPage('(()=>{const c=document.getElementById("qt-chart-'+slot+'");return {chart:!!c,svg:!!c?.querySelector("svg"),highlight:!!c?.querySelector(\'rect[fill="#f5c76c"]\'),dialog:!!document.querySelector("dialog.si-dialog[open]")}})()');
    if(!diag.highlight)throw Error("Highlight diagnostic "+slot+" "+JSON.stringify(diag));
    await until(()=>evalPage('!!document.querySelector(\'#qt-chart-'+slot+' svg rect[fill="#f5c76c"]\')'),"historical chart highlight");
    highlights++;continue;
   }
  }
  await evalPage('document.querySelector("dialog.si-dialog[open] .si-dialog-header button").click()');
 }
 await send("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:false});
 await evalPage('document.querySelector(".si-card > button").click()');
 await until(()=>evalPage('!!document.querySelector("dialog.si-dialog[open]")'),"mobile dialog");
 const mobile=await evalPage('(()=>{const d=document.querySelector("dialog.si-dialog[open]");return {width:d.getBoundingClientRect().width,scroll:d.scrollWidth,client:d.clientWidth,focused:d.contains(document.activeElement)}})()');
 if(mobile.width>390||mobile.scroll>mobile.client+1||!mobile.focused)throw Error("Mobile layout or focus failed: "+JSON.stringify(mobile));
 await send("Input.dispatchKeyEvent",{type:"keyDown",key:"Escape",code:"Escape",windowsVirtualKeyCode:27});
 await send("Input.dispatchKeyEvent",{type:"keyUp",key:"Escape",code:"Escape",windowsVirtualKeyCode:27});
 await until(()=>evalPage('!document.querySelector("dialog.si-dialog[open]")'),"Escape closes dialog");
 console.log("PASS: four read-only insight dialogs, history, technical accordion, mobile focus and Escape; records "+recordsChecked+", chart highlights "+highlights);
}finally{
 ws?.close();if(browser){browser.kill();await sleep(1200);}
 if(dirname(profile)===base&&profile.startsWith(join(base,"signal-browser-")))await rm(profile,{recursive:true,force:true,maxRetries:5,retryDelay:300}).catch(()=>{});
}
