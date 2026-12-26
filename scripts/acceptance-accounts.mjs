// Read-only UI smoke test against the native dashboard.
import {spawn} from "node:child_process";
import {mkdir,readFile,rm} from "node:fs/promises";
import {resolve,dirname,join} from "node:path";
import {randomUUID} from "node:crypto";
const base=resolve("backend/data/launcher"), profile=join(base,"browser-test-"+randomUUID());
const chrome=process.env.STUDIO_CHROME||"C:/Program Files/Google/Chrome/Application/chrome.exe";
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label){
 const end=Date.now()+25000;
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
 await until(()=>evalPage('document.querySelectorAll(".qt-terminal").length===4'),"four terminals");
 await until(()=>evalPage('document.querySelector(".qt-global")?.textContent.includes("SSE")'),"hydration");
 const click=expr=>evalPage(expr);
 for(let i=0;i<4;i++){
  await click('Array.from(document.querySelectorAll(".qt-terminal"))['+i+'].querySelector(".qt-head button").click()');
  await until(()=>evalPage('!!document.querySelector("dialog[open] select")?.options.length && document.querySelector("dialog[open] select").options.length>1'),"saved accounts");
  await click('Array.from(document.querySelectorAll("dialog button")).find(b=>b.textContent==="Add account").click()');
  const valid=await evalPage('!!document.querySelector("dialog input") && !document.querySelector("dialog input[type=password]")');
  if(!valid)throw Error("Invalid add account form");
  const real=await evalPage('Array.from(document.querySelectorAll("dialog select")).some(s=>Array.from(s.options).some(o=>o.value==="REAL_READ_ONLY"))');
  if(!real)throw Error("Missing real market-data profile type");
  await evalPage('(()=>{const s=Array.from(document.querySelectorAll("dialog select")).find(s=>Array.from(s.options).some(o=>o.value==="REAL_READ_ONLY"));s.value="REAL_READ_ONLY";s.dispatchEvent(new Event("change",{bubbles:true}));})()');
  await until(()=>evalPage('document.querySelector("dialog").textContent.includes("Investor Password")'),"investor guidance");
  await click('Array.from(document.querySelectorAll("dialog button")).find(b=>b.textContent==="Close").click()');
 }
 console.log("PASS: four account dialogs, saved profiles and password-free forms");
}finally{
 ws?.close();
 if(browser){browser.kill();await sleep(1200);}
 if(dirname(profile)===base&&profile.startsWith(join(base,"browser-test-")))await rm(profile,{recursive:true,force:true,maxRetries:5,retryDelay:300}).catch(()=>{});
}
