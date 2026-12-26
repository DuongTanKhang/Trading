// Measures the production SSE route through a local Chromium page with synthetic ticks.
import {spawn} from "node:child_process";
import {mkdtemp,readFile,writeFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {resolve,join,dirname,basename} from "node:path";
const root=resolve("."),temp=await mkdtemp(join(tmpdir(),"trading-bench-"));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label,ms=30000){const end=Date.now()+ms;while(Date.now()<end){
 try{const v=await fn();if(v)return v;}catch{}await sleep(150);}throw Error("Timed out: "+label);}
let server,browser,ws;
try{
 const py=process.env.STUDIO_PYTHON||join(root,".venv/Scripts/python.exe");
 server=spawn(py,["-u",join(root,"scripts/benchmark-reaction-stream.py")],{windowsHide:true,
  env:{...process.env,STUDIO_STATE_DIR:join(temp,"state")},stdio:["ignore","pipe","ignore"]});
 let stdout="";server.stdout.on("data",b=>stdout+=b);
 const port=await until(()=>Number(stdout.split("\n")[0]),"API");
 const profile=join(temp,"chrome");
 browser=spawn(process.env.STUDIO_CHROME||"C:/Program Files/Google/Chrome/Application/chrome.exe",
  ["--headless=new","--remote-debugging-port=0","--user-data-dir="+profile,"--no-first-run",
   "--disable-background-networking","about:blank"],{windowsHide:true,stdio:"ignore"});
 const cdp=await until(async()=>Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]),"Chrome");
 const targets=await(await fetch("http://127.0.0.1:"+cdp+"/json/list")).json();
 ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);
 await until(()=>ws.readyState===1,"CDP");
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data),p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);}};
 const send=(method,params={})=>new Promise((resolve,reject)=>{const i=++id;pending.set(i,{resolve,reject});ws.send(JSON.stringify({id:i,method,params}));});
 const evaluate=async expression=>(await send("Runtime.evaluate",{expression,returnByValue:true})).result.value;
 await send("Page.enable");await send("Page.navigate",{url:"http://127.0.0.1:"+port+"/__reaction_benchmark"});
 await until(()=>evaluate("window.samples && window.samples.length>=80"),"80 reactions",45000);
 const samples=await evaluate("window.samples");
 const summary=xs=>{xs=[...xs].sort((a,b)=>a-b);return {n:xs.length,p50_ms:xs[Math.floor((xs.length-1)*.5)],
  p95_ms:xs[Math.ceil(xs.length*.95)-1],max_ms:xs.at(-1)};};
 const keys=["observed_to_worker","worker_to_api","api_to_browser","observed_to_paint"];
 const report={source:"SYNTHETIC_LOCAL_PRODUCTION_SSE",samples:samples.length,
  latency:Object.fromEntries(keys.map(k=>[k,summary(samples.map(s=>s[k]))])),
  slots:Object.fromEntries(["wyckoff","smc","elliott","hybrid"].map(s=>[s,samples.filter(x=>x.slot===s).length])),
  note:"Same-host wall clocks. Paint is the test page's requestAnimationFrame, not the full Trading Studio chart. No MT5 feed."};
 console.log(JSON.stringify(report,null,2));
 await writeFile(join(root,"docs/reaction-stream-benchmark.json"),JSON.stringify(report,null,2)+"\n");
}finally{
 ws?.close();browser?.kill();server?.kill();await sleep(1200);
 if(dirname(temp)===tmpdir()&&basename(temp).startsWith("trading-bench-"))
  await rm(temp,{recursive:true,force:true,maxRetries:6,retryDelay:300}).catch(()=>{});
}
