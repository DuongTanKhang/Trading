// Production UI against isolated synthetic data. No trading actions are clicked.
import {spawn} from "node:child_process";
import {createServer} from "node:net";
import {mkdtemp,readFile,rm,mkdir,writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {resolve,join,dirname,basename} from "node:path";

const root=resolve("."), temp=await mkdtemp(join(tmpdir(),"bot-lab-accept-"));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label,ms=30000){
 const end=Date.now()+ms;
 while(Date.now()<end){try{const v=await fn();if(v)return v;}catch{}await sleep(150);}
 throw Error("Timed out: "+label);
}
async function freePort(port=0){
 const s=createServer();await new Promise((r,j)=>{s.once("error",j);s.listen(port,"127.0.0.1",r);});
 const p=s.address().port;await new Promise(r=>s.close(r));return p;
}
let api,web,browser,ws;
try{
 await freePort(8000);
 const env={...process.env,STUDIO_STATE_DIR:join(temp,"state")};
 api=spawn(process.env.STUDIO_PYTHON||join(root,".venv/Scripts/python.exe"),
  ["-u",join(root,"scripts/acceptance-bot-lab-api.py")],{env,windowsHide:true,stdio:"ignore"});
 await until(async()=>{if(api.exitCode!==null)throw Error("fixture exited");
  const r=await fetch("http://127.0.0.1:8000/health");return r.ok&&(await r.json()).database==="fixture";},"fixture");
 const port=await freePort();
 web=spawn(process.execPath,[join(root,"frontend/node_modules/next/dist/bin/next"),"start",
  "--hostname","127.0.0.1","--port",String(port)],{cwd:join(root,"frontend"),env,windowsHide:true,stdio:"ignore"});
 await until(async()=>(await fetch("http://127.0.0.1:"+port)).ok,"Next");
 const profile=join(temp,"chrome");
 browser=spawn(process.env.STUDIO_CHROME||"C:/Program Files/Google/Chrome/Application/chrome.exe",
  ["--headless=new","--remote-debugging-port=0","--user-data-dir="+profile,
   "--no-first-run","--disable-background-networking","about:blank"],{windowsHide:true,stdio:"ignore"});
 const cdp=await until(async()=>Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]),"Chrome");
 const targets=await(await fetch("http://127.0.0.1:"+cdp+"/json/list")).json();
 ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);
 await until(()=>ws.readyState===1,"CDP");
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data),p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);}};
 const send=(method,params={})=>new Promise((resolve,reject)=>{const i=++id;pending.set(i,{resolve,reject});ws.send(JSON.stringify({id:i,method,params}));});
 const evaluate=async expression=>{const v=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
  if(v.exceptionDetails)throw Error("Browser evaluation failed");return v.result.value;};
 await send("Page.enable");
 await send("Emulation.setDeviceMetricsOverride",{width:1600,height:1100,deviceScaleFactor:1,mobile:false});
 await send("Page.navigate",{url:"http://127.0.0.1:"+port});
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal .qt-svg").length===4'),"four charts");
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal .qt-tabs button").length>=40'),"four workspaces");
 const out=join(root,"docs/images/bot-lab");await mkdir(out,{recursive:true});
 for(const [tab,file,expected] of [["Entry Scanner","entry-scanner","SELECTED"],
  ["Bot Control","bot-control","SHADOW"],["Risk","risk","READY"],
  ["Bot Journal","journal","STOP_LOSS"],["Learning","learning","Đề xuất từ baseline"]]){
  const click='Array.from(document.querySelectorAll(".qt-terminal .qt-tabs button")).filter(b=>b.textContent==='+JSON.stringify(tab)+').forEach(b=>b.click())';
  await evaluate(click);
  await until(()=>evaluate('document.querySelectorAll(".qt-bot-lab").length===4'),tab+" panels");
  await until(()=>evaluate('document.querySelector(".qt-bot-lab").textContent.includes('+JSON.stringify(expected)+')'),tab+" data");
  await evaluate('document.querySelector(".qt-bot-lab").scrollIntoView({block:"center"})');
  await sleep(300);
  const shot=await send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
  await writeFile(join(out,file+".png"),Buffer.from(shot.data,"base64"));
 }
 console.log("PASS: four independent workspaces, scanner, control, risk, journal and learning. Synthetic data only.");
}finally{
 ws?.close();browser?.kill();web?.kill();api?.kill();await sleep(1200);
 if(dirname(temp)===tmpdir()&&basename(temp).startsWith("bot-lab-accept-"))
  await rm(temp,{recursive:true,force:true,maxRetries:6,retryDelay:300}).catch(()=>{});
}
