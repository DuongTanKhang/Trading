"use client";
import {useEffect,useState} from "react";
import type {BotConfig,BotEnvelope,BotSnapshot,RecordPage} from "./bot-types";
import {botApi,botPath} from "./bot-client";
import {EntryWorkspace} from "./entry-workspace";
import {RiskCalculator} from "./risk-calculator";
import {TradeReview} from "./trade-review";
import {LearningStudio} from "./learning-studio";
import type {Row} from "./learning-types";

export const BOT_TABS=["Entry Scanner","Bot Control","Risk","Bot Journal","Learning"] as const;
export type BotTab=typeof BOT_TABS[number];
const frames=["M1","M3","M5","M15","M30","H1","H4"];

export function BotControlPanel({slot,tab,bot,real,focus,session}:{slot:string;tab:BotTab;bot?:BotSnapshot;
 real:boolean;focus:(tf:string,time:number)=>void;session:string}){
 const [envelope,setEnvelope]=useState<BotEnvelope|null>(null),[config,setConfig]=useState<BotConfig|null>(null);
 const [message,setMessage]=useState(""),[busy,setBusy]=useState(false),[page,setPage]=useState<RecordPage|null>(null);
 const [learning,setLearning]=useState<Row|null>(null),[journalKind,setJournalKind]=useState("reviews");
 const path=(p:string)=>botPath(slot,p);
 useEffect(()=>{
  let active=true;
  botApi<BotEnvelope>(path("/bot")).then(v=>{if(active){setEnvelope(v);setConfig(v.config);}})
   .catch(e=>{if(active)setMessage(e.message);});
  return()=>{active=false;};
 },[slot,session,bot?.config_revision]);
 useEffect(()=>{
  if(tab!=="Bot Journal"&&tab!=="Learning"&&tab!=="Bot Control")return;
  let active=true;
  const load=()=>{
   if(tab==="Learning"||tab==="Bot Control")botApi<Row>(path("/learning")).then(v=>{if(active)setLearning(v);}).catch(e=>{if(active)setMessage(e.message);});
   else botApi<RecordPage>(path(journalKind==="reviews"?"/trade-reviews":journalKind==="decisions"?"/bot/decisions":"/trade-journal"))
    .then(v=>{if(active)setPage(v);}).catch(e=>{if(active)setMessage(e.message);});
  };
  const update=(event:Event)=>{
   const d=(event as CustomEvent<{slot:string;type:string}>).detail;
   if(d?.slot===slot&&((d.type==="trade_update"&&tab==="Bot Journal")||
      (d.type==="learning_update"&&(tab==="Learning"||tab==="Bot Control"))))load();
  };
  window.addEventListener("studio-bot-journal",update);
  setPage(null);load();const timer=setInterval(load,10000);
  return()=>{active=false;clearInterval(timer);window.removeEventListener("studio-bot-journal",update);};
 },[slot,session,tab,journalKind]);
 async function run(p:string,body:unknown){
  setBusy(true);setMessage("");
  try{
   const result=await botApi<Row>(path(p),body);
   setMessage("Đã ghi nhận"+(result.state?" · "+String(result.state):""));
   if(p==="/bot/config"){const v=await botApi<BotEnvelope>(path("/bot"));setEnvelope(v);setConfig(v.config);}
   if(p.startsWith("/learning"))setLearning(await botApi<Row>(path("/learning")));
  }catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 function save(){
  if(!config)return;
  const {revision,...values}=config;
  if(!window.confirm("Lưu cấu hình và tạm dừng quyền mở lệnh mới?"))return;
  void run("/bot/config",{expected_revision:revision,config:values});
 }
 function control(action:"ARM"|"START"|"PAUSE"|"KILL"){
  if(!bot?.session_nonce)return;
  const confirmation=action==="ARM"?window.prompt("Nhập ARM DEMO để xác nhận quyền demo"): "";
  if(action==="ARM"&&confirmation!=="ARM DEMO")return;
  if(action==="START"&&!window.confirm("Bắt đầu bot trên tài khoản DEMO đã xác minh?"))return;
  void run("/bot/control",{action,nonce:bot.session_nonce,revision:bot.config_revision,confirmation});
 }
 const edit=(v:BotConfig)=>setConfig(v);
 const saveButton=<button disabled={busy||!config} onClick={save}>Save / Apply · tạm dừng bot</button>;
 const approved=Array.isArray(learning?.approvals)?learning.approvals as Row[]:[];
 return <div className="qt-bot-lab">
  {message&&<p role="status" className="qt-muted">{message}</p>}
  {tab==="Entry Scanner"&&<EntryWorkspace bot={bot} focus={focus}/>}
  {tab==="Bot Control"&&<div className="qt-bot-section">
   <strong>{real?"REAL_READ_ONLY":bot?.mode||"OBSERVE"} · {bot?.state||"WAIT"}</strong>
   <span>{bot?.reason||"Đang chờ worker"} · {bot?.version||"—"}</span>
   {config&&<><label>Policy <select value={config.policy} onChange={e=>edit({...config,policy:e.target.value as BotConfig["policy"]})}>
    <option>LEGACY_FIXED</option><option>DYNAMIC_RISK_V1</option></select></label>
    <label>Mode <select value={config.mode} onChange={e=>edit({...config,mode:e.target.value as BotConfig["mode"]})}>
     {["OBSERVE","SHADOW","PAUSED",...(!real?["DEMO_AUTO"]:[])].map(m=><option key={m}>{m}</option>)}</select></label>
    <label>Context TF <select value={config.context_timeframes[0]} onChange={e=>edit({...config,context_timeframes:[e.target.value]})}>
     {frames.map(f=><option key={f}>{f}</option>)}</select></label>
    <label>Setup TF <select value={config.setup_timeframe} onChange={e=>edit({...config,setup_timeframe:e.target.value})}>
     {frames.map(f=><option key={f}>{f}</option>)}</select></label>
    <span>Entry TF M1 / M3 / M5</span>
    <label>Version <input value={config.version} onChange={e=>edit({...config,version:e.target.value})}/></label>
    {approved.length>0&&<small>Đã duyệt {approved.map(a=>String(a.version)).join(", ")}</small>}
    <label>Exit policy · R <input type="number" min="0.1" max="10" step="0.1" value={config.target_r}
     onChange={e=>edit({...config,target_r:Number(e.target.value)})}/></label>
    {saveButton}</>}
   {!real&&<div className="qt-actions">
    <button disabled={busy||!bot?.session_nonce||bot.mode!=="DEMO_AUTO"||bot.armed} onClick={()=>control("ARM")}>Arm Demo</button>
    <button disabled={busy||!bot?.armed||bot.running||bot.risk?.reason!=="READY"} onClick={()=>control("START")}>Start</button>
    <button disabled={busy||!bot?.session_nonce} onClick={()=>control("PAUSE")}>Pause</button>
    <button disabled={busy||!bot?.session_nonce} onClick={()=>control("KILL")}>Kill switch</button>
   </div>}
   <p className="qt-muted">Pause và Kill chỉ dừng lệnh mới. SL/TP đã có trên broker được giữ nguyên.</p>
  </div>}
  {tab==="Risk"&&config&&<><RiskCalculator config={config} setConfig={edit} envelope={envelope||undefined} bot={bot}/>{saveButton}</>}
  {tab==="Bot Journal"&&<><div className="qt-actions"><button onClick={()=>setJournalKind("reviews")}>Reviews</button>
   <button onClick={()=>setJournalKind("trades")}>Trade journal</button>
   <button onClick={()=>setJournalKind("decisions")}>Decisions</button></div>
   {journalKind==="decisions"?<div className="qt-bot-grid">{page?.rows.length?
    page.rows.map(r=><article className="qt-bot-box" key={String(r.id)}><strong>{String(r.state)}</strong>
     <span>{String(r.reason||"—")} · {String(r.risk_reason||"—")}</span>
     <small>{new Date(Number(r.time)).toLocaleString()} · {String(r.mode)}</small></article>):
    <p className="qt-muted">Chưa có quyết định được lưu.</p>}</div>:<TradeReview page={page}/>}</>}
  {tab==="Learning"&&<LearningStudio data={learning} baseline={config?.version||"mtf-entry-1.0"}
   disabled={busy||real} act={(p,b)=>void run(p,b)}/>}
 </div>;
}
