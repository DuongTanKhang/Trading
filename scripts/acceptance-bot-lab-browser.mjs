// Production UI against isolated synthetic data. No trading actions are clicked.
import {spawn} from "node:child_process";
import {createServer} from "node:net";
import {createServer as createHttpServer,request as httpRequest} from "node:http";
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
let api,web,browser,ws,proxy;
try{
 const apiPort=await freePort();
 const env={...process.env,STUDIO_STATE_DIR:join(temp,"state"),STUDIO_FIXTURE_PORT:String(apiPort)};
 api=spawn(process.env.STUDIO_PYTHON||join(root,".venv/Scripts/python.exe"),
  ["-u",join(root,"scripts/acceptance-bot-lab-api.py")],{env,windowsHide:true,stdio:"ignore"});
 await until(async()=>{if(api.exitCode!==null)throw Error("fixture exited");
  const r=await fetch("http://127.0.0.1:"+apiPort+"/health");return r.ok&&(await r.json()).database==="fixture";},"fixture");
 const port=await freePort();
 web=spawn(process.execPath,[join(root,"frontend/node_modules/next/dist/bin/next"),"start",
  "--hostname","127.0.0.1","--port",String(port)],{cwd:join(root,"frontend"),env,windowsHide:true,stdio:"ignore"});
 await until(async()=>(await fetch("http://127.0.0.1:"+port)).ok,"Next");
 // Keep the fixture isolated from any real Studio already listening on port 8000.
 proxy=createHttpServer((req,res)=>{
  const backend=req.url.startsWith("/backend/");
  const target=backend?apiPort:port;
  const upstream=httpRequest({hostname:"127.0.0.1",port:target,method:req.method,
   path:backend?req.url.slice("/backend".length):req.url,headers:req.headers},r=>{
    res.writeHead(r.statusCode,r.headers);r.pipe(res);
   });
  upstream.on("error",()=>{if(!res.headersSent)res.writeHead(502);res.end();});
  res.on("close",()=>upstream.destroy());req.pipe(upstream);
 });
 await new Promise(r=>proxy.listen(0,"127.0.0.1",r));
 const proxyPort=proxy.address().port;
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
 await send("Page.navigate",{url:"http://127.0.0.1:"+proxyPort});
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal .qt-svg").length===4'),"four charts");
 await until(()=>evaluate('document.querySelectorAll(".qt-terminal .qt-tabs button").length>=40'),"four workspaces");
 const out=process.env.STUDIO_SCREENSHOT_DIR||join(root,"docs/images/bot-lab-v2");await mkdir(out,{recursive:true});
 for(const [tab,file,expected] of [["Entry Scanner","entry-scanner","SELECTED"],
  ["Bot Control","bot-control","SHADOW"],["Risk","risk","BINDING_VERIFIED"],
  ["Bot Journal","journal","STOP_LOSS"],["Learning","learning","Đề xuất từ baseline"]]){
  const click='Array.from(document.querySelectorAll(".qt-terminal .qt-tabs button")).filter(b=>b.textContent==='+JSON.stringify(tab)+').forEach(b=>b.click())';
  await evaluate(click);
  await until(()=>evaluate('document.querySelectorAll(".qt-bot-lab").length===4'),tab+" panels");
  await until(()=>evaluate('document.querySelector(".qt-bot-lab").textContent.includes('+JSON.stringify(expected)+')'),tab+" data");
  if(tab==="Entry Scanner")await until(()=>evaluate(`Array.from(document.querySelectorAll(".qt-bot-lab")).every(p=>
   ["H4","H1","M30","M15","M1","M3","M5"].every(tf=>p.textContent.includes(tf))&&
   p.textContent.includes("fixture-structure"))`),"timeframe matrices and evidence");
  if(tab==="Risk")await until(()=>evaluate(`Array.from(document.querySelectorAll(".qt-bot-lab")).every(p=>
   p.querySelectorAll("input").length===1&&p.textContent.includes("Ngân sách mỗi giao dịch"))`),"simple risk form");
  await evaluate('document.querySelector(".qt-bot-lab").scrollIntoView({block:"center"})');
  await evaluate('if(!document.getElementById("fixture-label")){const e=document.createElement("div");e.id="fixture-label";e.textContent="SYNTHETIC FIXTURE · NO MT5";e.style.cssText="position:fixed;top:8px;right:8px;z-index:99999;background:#553e11;color:white;padding:6px 12px;border-radius:6px";document.body.appendChild(e)}');
  await sleep(300);
  const shot=await send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
  await writeFile(join(out,file+".png"),Buffer.from(shot.data,"base64"));
 }
 await until(()=>evaluate('document.querySelectorAll(".qt-chart-tools").length===4 && document.querySelectorAll(".qt-chart-tools input").length>=36'),"chart controls");
 await until(()=>evaluate('Array.from(document.querySelectorAll(".qt-chart-tools")).every(p=>p.textContent.includes("Trade Plan")&&p.textContent.includes("Context Zones"))'),"chart overlays");
 for(let i=0;i<4;i++){
  await evaluate(`document.querySelectorAll(".si-card > button")[${i}].click()`);
  await until(()=>evaluate('!!document.querySelector(".si-dialog[open]")?.textContent.includes("Phân tích tín hiệu")'),"insight dialog");
  await evaluate('document.querySelector(".si-dialog[open] button[aria-label]").click()');
  await evaluate(`document.querySelectorAll(".qt-terminal")[${i}].querySelector(".qt-head > .qt-actions > button").click()`);
  try{await until(()=>evaluate('!!document.querySelector(".qt-account-dialog[open] select option[value$=alt]")'),"fixture account profiles");}
  catch(e){console.error("Fixture account UI",i,await evaluate('document.querySelector(".qt-account-dialog[open]")?.textContent||"no dialog"'));throw e;}
  await evaluate(`(()=>{const s=document.querySelector(".qt-account-dialog[open] select");s.value="fixture-${["wyckoff","smc","elliott","hybrid"][i]}-alt";s.dispatchEvent(new Event("change",{bubbles:true}));})()`);
  await until(()=>evaluate('Array.from(document.querySelectorAll(".qt-account-dialog[open] button")).some(b=>b.textContent==="Switch account"&&!b.disabled)'),"switch available");
  await evaluate('Array.from(document.querySelectorAll(".qt-account-dialog[open] button")).find(b=>b.textContent==="Switch account").click()');
  await until(()=>evaluate('document.querySelector(".qt-account-dialog[open]").textContent.includes("alternate") && document.querySelector(".qt-account-dialog[open]").textContent.includes("Verify & Connect")'),"synthetic switch");
  await evaluate('Array.from(document.querySelectorAll(".qt-account-dialog[open] button")).find(b=>b.textContent==="Manage accounts").click()');
  await until(()=>evaluate('Array.from(document.querySelectorAll(".qt-account-dialog[open] button")).some(b=>b.textContent==="Edit account"&&!b.disabled)'),"edit account");
  await evaluate('Array.from(document.querySelectorAll(".qt-account-dialog[open] button")).find(b=>b.textContent==="Close").click()');
 }
 console.log("PASS: four workspaces, matrices, risk, journal, learning, chart controls, insight and synthetic account switching. No MT5.");
}finally{
 ws?.close();proxy?.closeAllConnections();proxy?.close();browser?.kill();web?.kill();api?.kill();await sleep(1200);
 if(dirname(temp)===tmpdir()&&basename(temp).startsWith("bot-lab-accept-"))
  await rm(temp,{recursive:true,force:true,maxRetries:6,retryDelay:300}).catch(()=>{});
}
