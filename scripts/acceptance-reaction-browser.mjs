// Exercises the production Next UI against an isolated synthetic API.
import {spawn} from "node:child_process";
import {createServer} from "node:net";
import {mkdtemp,readFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {resolve,join,dirname,basename} from "node:path";
const root=resolve("."),temp=await mkdtemp(join(tmpdir(),"trading-accept-"));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label,ms=30000){const end=Date.now()+ms;while(Date.now()<end){
 try{const v=await fn();if(v)return v;}catch{}await sleep(150);}throw Error("Timed out: "+label);}
async function freePort(){const s=createServer();await new Promise(r=>s.listen(0,"127.0.0.1",r));
 const p=s.address().port;await new Promise(r=>s.close(r));return p;}
let api,web,browser,ws;
try{
 const env={...process.env,STUDIO_STATE_DIR:join(temp,"state")};
 api=spawn(process.env.STUDIO_PYTHON||join(root,".venv/Scripts/python.exe"),
  ["-u",join(root,"scripts/acceptance-reaction-api.py")],{env,windowsHide:true,stdio:"ignore"});
 await until(async()=>{const r=await fetch("http://127.0.0.1:8000/health");return r.ok&&(await r.json()).database==="fixture";},"fixture API");
 const port=await freePort();
 web=spawn(process.execPath,[join(root,"frontend/node_modules/next/dist/bin/next"),"start","--hostname","127.0.0.1",
  "--port",String(port)],{cwd:join(root,"frontend"),env,windowsHide:true,stdio:"ignore"});
 await until(async()=>(await fetch("http://127.0.0.1:"+port)).ok,"Next");
 const profile=join(temp,"chrome");
 browser=spawn(process.env.STUDIO_CHROME||"C:/Program Files/Google/Chrome/Application/chrome.exe",
  ["--headless=new","--remote-debugging-port=0","--user-data-dir="+profile,"--no-first-run",
   "--disable-background-networking","about:blank"],{windowsHide:true,stdio:"ignore"});
 const cdp=await until(async()=>Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]),"Chrome");
 const targets=await(await fetch("http://127.0.0.1:"+cdp+"/json/list")).json();
 ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);await until(()=>ws.readyState===1,"CDP");
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data),p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);}};
 const send=(method,params={})=>new Promise((resolve,reject)=>{const i=++id;pending.set(i,{resolve,reject});ws.send(JSON.stringify({id:i,method,params}));});
 const evaluate=async expression=>{const v=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
  if(v.exceptionDetails)throw Error("Browser evaluation failed");return v.result.value;};
 await send("Page.enable");await send("Emulation.setDeviceMetricsOverride",{width:1600,height:1000,deviceScaleFactor:1,mobile:false});
 await send("Page.navigate",{url:"http://127.0.0.1:"+port});
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal .qt-svg").length===4'),"four charts");
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal svg [aria-label^=BUY]").length===4'),"four markers");
 await evaluate('document.querySelector(".qt-terminal svg [aria-label^=BUY]").dispatchEvent(new MouseEvent("click",{bubbles:true}))');
 await until(()=>evaluate('!!document.querySelector(".qt-reaction-dialog[open]")'),"reaction insight");
 if(!await evaluate('document.querySelector(".qt-reaction-dialog[open]").textContent.includes("Phản ứng")'))
  throw Error("Insight content missing");
 await evaluate('document.querySelector(".qt-reaction-dialog[open] button").click()');
 await until(()=>evaluate('!document.querySelector(".qt-reaction-dialog[open]")'),"close insight");
 await evaluate('document.querySelectorAll(".qt-terminal button[aria-label^=Zoom]")[0].click()');
 await evaluate('document.querySelectorAll(".qt-terminal button[aria-label^=Zoom]")[1].click()');
 await evaluate('document.querySelector(".qt-terminal button").focus()');
 await evaluate('Array.from(document.querySelector(".qt-terminal").querySelectorAll("button")).find(b=>b.textContent==="Maximize").click()');
 await until(()=>evaluate('!!document.querySelector(".qt-terminal.qt-expanded")'),"maximize");
 await evaluate('Array.from(document.querySelector(".qt-terminal.qt-expanded").querySelectorAll("button")).find(b=>b.textContent==="Collapse terminal").click()');
 await until(()=>evaluate('!document.querySelector(".qt-terminal.qt-expanded")'),"collapse");
 await evaluate('document.querySelector(".qt-terminal").scrollIntoView({block:"center"})');
 const rect=await evaluate('(()=>{const r=document.querySelector(".qt-terminal .qt-svg").getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()');
 await send("Input.dispatchMouseEvent",{type:"mousePressed",button:"left",clickCount:1,...rect});
 await send("Input.dispatchMouseEvent",{type:"mouseMoved",button:"left",x:rect.x+70,y:rect.y});
 await send("Input.dispatchMouseEvent",{type:"mouseReleased",button:"left",clickCount:1,x:rect.x+70,y:rect.y});
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal .qt-svg").length===4'),"pan retains charts");
 console.log("PASS: four production charts, reaction markers, insight open/close, zoom, pan and maximize on synthetic data.");
}finally{
 ws?.close();browser?.kill();web?.kill();api?.kill();await sleep(1200);
 if(dirname(temp)===tmpdir()&&basename(temp).startsWith("trading-accept-"))
  await rm(temp,{recursive:true,force:true,maxRetries:6,retryDelay:300}).catch(()=>{});
}
