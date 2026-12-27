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
  let confirmation="";
  if(config.demo_direct){
   confirmation=window.prompt("DEMO trực tiếp bỏ kiểm tra Learning và có thể đặt lệnh sau Arm/Start. Nhập DIRECT DEMO để xác nhận.")||"";
   if(confirmation!=="DIRECT DEMO")return;
  }
  const {revision,...values}=config;
  if(!window.confirm("Lưu cấu hình và tạm dừng quyền mở lệnh mới?"))return;
  void run("/bot/config",{expected_revision:revision,config:values,confirmation});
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
   {config?.cost_model?.demo_assumption&&<small>DEMO · chi phí giả định theo spread, chưa xác minh phí thực.</small>}
   {!real&&<small>{config?.demo_direct?"DEMO trực tiếp · bỏ yêu cầu duyệt Learning.":
     (envelope?.demo_validation||"DEMO_VALIDATION_PENDING")+" · Duyệt phiên bản trong Learning hoặc chọn DEMO trực tiếp."}</small>}
   {config&&<><p>{config.version==="mtf-entry-1.0"||config.policy==="LEGACY_FIXED"?
     "Cấu hình cũ đang được giữ nguyên":"Khung tự động · H4/H1 bối cảnh · H1/M30/M15 setup · M1/M3/M5 entry"}</p>
    {(config.version==="mtf-entry-1.0"||config.policy==="LEGACY_FIXED")&&<button onClick={()=>{
     if(window.confirm("Chuẩn bị cấu hình V2 ở chế độ Observe? Bạn cần lưu để áp dụng."))
      edit({...config,version:"mtf-entry-2.0",policy:"DYNAMIC_RISK_V1",mode:"OBSERVE",
       context_timeframes:["H4","H1"],setup_timeframe:"H1",profile_binding:null,cost_model:null});
    }}>Chuẩn bị V2 · Observe</button>}
    <label>Mode <select value={config.mode} onChange={e=>edit({...config,mode:e.target.value as BotConfig["mode"],
      demo_direct:e.target.value==="DEMO_AUTO"&&!!config.demo_direct})}>
     {["OBSERVE","SHADOW","PAUSED",...(!real?["DEMO_AUTO"]:[])].map(m=><option key={m}>{m}</option>)}</select></label>
    {!real&&config.mode==="DEMO_AUTO"&&config.policy==="DYNAMIC_RISK_V1"&&config.version==="mtf-entry-2.0"&&
     <label><input type="checkbox" checked={!!config.demo_direct} onChange={e=>edit({...config,demo_direct:e.target.checked})}/>
      DEMO trực tiếp · bỏ yêu cầu Shadow/Learning</label>}
    <small>Phiên bản · {config.version}</small>
    {approved.length>0&&<small>Đã duyệt {approved.map(a=>String(a.version)).join(", ")}</small>}
    <details><summary>Cài đặt nâng cao</summary><label>Phiên bản nghiên cứu
     <input value={config.version} onChange={e=>edit({...config,version:e.target.value})}/></label>
     <small>Thay đổi cần lưu và nghiệm thu lại. Chính sách V2 dùng các khung tự động.</small></details>
    {saveButton}</>}
   {!real&&<div className="qt-actions">
    <button disabled={busy||!bot?.session_nonce||bot.mode!=="DEMO_AUTO"||bot.armed} onClick={()=>control("ARM")}>Arm Demo</button>
    <button disabled={busy||!bot?.armed||bot.running} onClick={()=>control("START")}>Start</button>
    <button disabled={busy||!bot?.session_nonce} onClick={()=>control("PAUSE")}>Pause</button>
    <button disabled={busy||!bot?.session_nonce} onClick={()=>control("KILL")}>Kill switch</button>
   </div>}
   <p className="qt-muted">Pause và Kill chỉ dừng lệnh mới. SL/TP đã có trên broker được giữ nguyên.</p>
  </div>}
  {tab==="Risk"&&config&&<><RiskCalculator config={config} setConfig={edit} envelope={envelope||undefined} bot={bot}
   slot={slot} session={session} act={run}/>{saveButton}</>}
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
