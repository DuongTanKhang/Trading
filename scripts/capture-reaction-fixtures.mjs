// Synthetic visual acceptance. Uses the real overlay and panel components.
import {spawn,spawnSync} from "node:child_process";
import {mkdtemp,mkdir,readFile,writeFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {resolve,join,dirname,basename} from "node:path";
import {createRequire} from "node:module";
import {pathToFileURL} from "node:url";

const root=resolve("."),require=createRequire(join(root,"frontend/package.json"));
const ts=require("typescript"),React=require("react"),{renderToStaticMarkup}=require("react-dom/server");
for(const ext of [".ts",".tsx"])require.extensions[ext]=(mod,file)=>{
 const source=require("node:fs").readFileSync(file,"utf8");
 mod._compile(ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,
  target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX,esModuleInterop:true}}).outputText,file);
};
const {ReactionOverlay}=require(join(root,"frontend/app/reaction-overlay.tsx"));
const Panel=require(join(root,"frontend/app/reaction-panel.tsx")).default;
const py=process.env.STUDIO_PYTHON||join(root,".venv/Scripts/python.exe");
const result=spawnSync(py,[join(root,"scripts/reaction-fixtures.py")],{encoding:"utf8",maxBuffer:8e6});
if(result.status!==0)throw Error(result.stderr||"Fixture generation failed");
const fixtures=JSON.parse(result.stdout),css=await readFile(join(root,"frontend/app/globals.css"),"utf8");
const out=join(root,"docs/images/reactions");await mkdir(out,{recursive:true});
const temp=await mkdtemp(join(tmpdir(),"trading-reaction-"));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(fn,label){
 const end=Date.now()+20000;while(Date.now()<end){try{const v=await fn();if(v)return v;}catch{}await sleep(100);}
 throw Error("Timed out: "+label);
}
let browser,ws;
try{
 const chrome=process.env.STUDIO_CHROME||"C:/Program Files/Google/Chrome/Application/chrome.exe";
 const profile=join(temp,"chrome");
 browser=spawn(chrome,["--headless=new","--remote-debugging-port=0","--user-data-dir="+profile,
  "--no-first-run","--no-default-browser-check","--disable-background-networking","about:blank"],
  {windowsHide:true,stdio:"ignore"});
 const port=await until(async()=>Number((await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0]),"Chrome");
 const targets=await(await fetch("http://127.0.0.1:"+port+"/json/list")).json();
 ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);
 await until(()=>ws.readyState===1,"CDP");
 let id=0;const pending=new Map();
 ws.onmessage=e=>{const m=JSON.parse(e.data),p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result);}};
 const send=(method,params={})=>new Promise((resolve,reject)=>{const i=++id;pending.set(i,{resolve,reject});ws.send(JSON.stringify({id:i,method,params}));});
 const evaluate=async expression=>(await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true})).result.value;
 await send("Page.enable");
 await send("Emulation.setDeviceMetricsOverride",{width:1200,height:800,deviceScaleFactor:1,mobile:false});
 for(const [phase,fixture] of Object.entries(fixtures)){
  const bars=fixture.bars,times=bars.map(b=>b.time),left=18,right=1080,top=20,bottom=420,step=(right-left)/bars.length;
  const y=v=>top+(110-v)/12*(bottom-top),x=i=>left+step*(i+.5);
  const props={data:fixture.snapshot,times,bars,left,right,top,bottom,step,y,price:bars.at(-1).close,
   close:bars.at(-1).time+60000,showZones:true,showEarly:true,showConfirmed:true,showEnded:true,onOpen:()=>{}};
  const zones=renderToStaticMarkup(React.createElement(ReactionOverlay,{...props,layer:"zones"}));
  const markers=renderToStaticMarkup(React.createElement(ReactionOverlay,{...props,layer:"markers"}));
  const panel=renderToStaticMarkup(React.createElement(Panel,{data:fixture.snapshot,current:bars.at(-1).close,
   digits:2,close:bars.at(-1).time+60000,selected:null,onSelect:()=>{}}));
  const candles=bars.map((b,i)=>{
   const color=b.close>=b.open?"#46cba3":"#ef7182";
   return '<g stroke="'+color+'" fill="'+color+'"><line x1="'+x(i)+'" x2="'+x(i)+'" y1="'+y(b.high)+'" y2="'+y(b.low)+'"/>'+
    '<rect x="'+(x(i)-step*.28)+'" y="'+Math.min(y(b.open),y(b.close))+'" width="'+step*.56+'" height="'+Math.max(1,Math.abs(y(b.open)-y(b.close)))+'"/></g>';
  }).join("");
  const grid=[98,100,102,104,106,108,110].map(v=>'<line x1="18" x2="1080" y1="'+y(v)+'" y2="'+y(v)+'" stroke="#263747"/><text x="1090" y="'+(y(v)+4)+'" fill="#94a8bc" font-size="13">'+v+'</text>').join("");
  const html='<!doctype html><meta charset="utf-8"><style>'+css+
   'body{padding:28px;background:#0b1017}.fixture{background:#111923;border:1px solid #304052;border-radius:10px;padding:20px}.fixture svg{width:100%;display:block;background:#0d1620;border-radius:7px}h1{font-size:25px}.fixture-note{color:#91a3b5;margin:6px 0 14px}</style>'+
   '<div class="fixture"><small style="color:#58dbb0;letter-spacing:2px">TRADING STUDIO · SYNTHETIC FIXTURE</small>'+
   '<h1>SMC · '+phase+'</h1><div class="fixture-note">DEMO · M1 · Visual acceptance · Observed tick sequence</div>'+
   '<svg viewBox="0 0 1140 440" xmlns="http://www.w3.org/2000/svg"><defs><clipPath id="plot"><rect x="18" y="20" width="1062" height="400"/></clipPath></defs>'+
   grid+'<g clip-path="url(#plot)">'+zones+candles+markers+'</g></svg>'+panel+'</div>';
  const page=join(temp,phase+".html");await writeFile(page,html,"utf8");
  await send("Page.navigate",{url:pathToFileURL(page).href});
  await until(()=>evaluate('document.readyState==="complete" && document.body.textContent.includes('+JSON.stringify(phase)+')'),phase);
  const shot=await send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
  await writeFile(join(out,phase.toLowerCase()+".png"),Buffer.from(shot.data,"base64"));
 }
 console.log("Captured "+Object.keys(fixtures).length+" synthetic lifecycle screenshots in "+out);
}finally{
 ws?.close();if(browser){browser.kill();await sleep(1000);}
 if(dirname(temp)===tmpdir()&&basename(temp).startsWith("trading-reaction-"))
  await rm(temp,{recursive:true,force:true,maxRetries:5,retryDelay:300}).catch(()=>{});
}
