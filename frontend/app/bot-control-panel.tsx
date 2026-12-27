"use client";
import {useEffect,useState} from "react";
import type {BotConfig,BotEnvelope,BotSnapshot,RecordPage,TradingStyle,ScalpVariant,ScalpConfirmation} from "./bot-types";
import {botApi,botPath} from "./bot-client";
import {EntryWorkspace} from "./entry-workspace";
import {RiskCalculator} from "./risk-calculator";
import {TradeReview} from "./trade-review";
import {LearningStudio} from "./learning-studio";
import {StyleReplay} from "./style-replay";
import {BotStatus} from "./bot-status";
import type {Row} from "./learning-types";

export const BOT_TABS=["Entry Scanner","Bot Control","Compare Styles","Risk","Bot Journal","Learning"] as const;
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
   if(d?.slot===slot&&(((d.type==="trade_update"||d.type==="trade_journey_update")&&tab==="Bot Journal")||
      ((d.type==="learning_update"||d.type==="style_evaluation_update"||d.type==="trade_journey_update")&&
       (tab==="Learning"||tab==="Bot Control"))))load();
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
   if(p==="/bot/config"||p==="/styles/rollback"){const v=await botApi<BotEnvelope>(path("/bot"));setEnvelope(v);setConfig(v.config);}
   if(p.startsWith("/learning")||p.startsWith("/styles"))setLearning(await botApi<Row>(path("/learning")));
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
 function chooseStyle(style:TradingStyle|"LEGACY"){
  if(!config)return;
  if(style==="LEGACY"){
   edit({...config,active_style:null,style_version:null,management_policy_version:null,compare_styles:false,
    scalp_variant:null,scalp_confirmation:null,scalp_policy_version:null,daily_target_mode:"OFF",daily_target_value:null,
    version:"mtf-entry-2.0",policy:"DYNAMIC_RISK_V1",mode:"OBSERVE",demo_direct:false,
    context_timeframes:["H4","H1"],setup_timeframe:"H1",entry_timeframes:["M1","M3","M5"]});return;
  }
  const p=envelope?.style_policies?.[style];if(!p)return;
  edit({...config,active_style:style,style_version:p.version,management_policy_version:"position-management-1.0",
   scalp_variant:null,scalp_confirmation:null,scalp_policy_version:null,
   version:"multi-style-3.0",policy:"DYNAMIC_RISK_V1",mode:"OBSERVE",demo_direct:false,
   context_timeframes:p.context_tfs,setup_timeframe:p.setup_tfs[0],entry_timeframes:p.entry_tfs});
 }
 function chooseScalp(value:string){
  if(!config)return;
  const variant=value as ScalpVariant,p=envelope?.scalp_policies?.[variant];
  edit({...config,scalp_variant:p?variant:null,scalp_policy_version:p?.version||null,
   scalp_confirmation:p?"SETUP_CLOSE_REQUIRED":null,mode:"OBSERVE",demo_direct:false});
 }
 const saveButton=<button disabled={busy||!config} onClick={save}>Save / Apply · tạm dừng bot</button>;
 const approved=Array.isArray(learning?.approvals)?learning.approvals as Row[]:[];
 return <div className="qt-bot-lab">
  {message&&<p role="status" className="qt-muted">{message}</p>}
  {tab==="Entry Scanner"&&<EntryWorkspace bot={bot} focus={focus}/>}
  {tab==="Bot Control"&&<div className="qt-bot-section">
   <BotStatus bot={bot}/>
   <strong>{real?"REAL_READ_ONLY":bot?.mode||"OBSERVE"} · {bot?.state||"WAIT"}</strong>
   <span>{bot?.reason||"Đang chờ worker"} · {bot?.version||"—"}</span>
   {config?.cost_model?.demo_assumption&&<small>DEMO · chi phí giả định theo spread, chưa xác minh phí thực.</small>}
   {!real&&<small>{config?.scalp_variant?"Variant Scalping cần đánh giá và duyệt trong Learning.":
     config?.demo_direct?"DEMO trực tiếp · bỏ yêu cầu duyệt Learning.":
     (envelope?.demo_validation||"DEMO_VALIDATION_PENDING")+" · Duyệt phiên bản trong Learning hoặc chọn DEMO trực tiếp."}</small>}
   {config&&<><label>Trading Style <select value={config.active_style||"LEGACY"}
    onChange={e=>chooseStyle(e.target.value as TradingStyle|"LEGACY")}>
    <option value="LEGACY">Cấu hình V2 hiện tại</option>
    {(["SCALPING","INTRADAY","SWING"] as TradingStyle[]).map(s=><option key={s} value={s}>{s}</option>)}
   </select></label>
    {config.active_style&&<small>Policy {config.style_version} · {config.management_policy_version}
     {" · "}{bot?.calendar_state||"Chờ lịch phiên"}</small>}
    {config.active_style==="SCALPING"&&<>
     <label>Scalp variant <select value={config.scalp_variant||"LEGACY"} onChange={e=>chooseScalp(e.target.value)}>
      <option value="LEGACY">Scalping V3 hiện tại</option><option value="TREND_SCALP">Trend Scalp</option>
      <option value="RANGE_REVERSAL_SCALP">Range-Reversal Scalp</option></select></label>
     {config.scalp_variant&&<><label>Xác nhận entry <select value={config.scalp_confirmation||"SETUP_CLOSE_REQUIRED"}
      onChange={e=>edit({...config,scalp_confirmation:e.target.value as ScalpConfirmation,mode:"OBSERVE",demo_direct:false})}>
      <option value="SETUP_CLOSE_REQUIRED">Chờ nến setup đóng</option>
      <option value="LOWER_TF_CONFIRMATION">Nến M1/M3/M5 xác nhận</option></select></label>
      <small>{config.scalp_policy_version} · H1 tham khảo, M15/M5 bối cảnh và setup.
       Cần đánh giá Shadow và duyệt riêng trước khi chạy Demo.</small></>}
    </>}
    {config.active_style&&<fieldset><legend>Mục tiêu lợi nhuận ngày</legend>
     <label>Đơn vị <select value={config.daily_target_mode||"OFF"} onChange={e=>edit({...config,
      daily_target_mode:e.target.value as BotConfig["daily_target_mode"]})}>
      <option value="OFF">OFF</option><option value="MONEY">Tiền tài khoản</option>
      <option value="EQUITY_PERCENT">% equity đầu ngày</option></select></label>
     {config.daily_target_mode!=="OFF"&&<label>Giá trị <input type="number" min="0" step="any"
      value={config.daily_target_value??""} onChange={e=>edit({...config,daily_target_value:e.target.value||null})}/></label>}
     <small>Chỉ tính P&amp;L đã đóng của bot trong phiên. Đạt mục tiêu sẽ dừng mở lệnh mới.</small>
     {Object.entries(bot?.daily_target||{}).map(([scope,d])=><div className="qt-bot-box" key={scope}>
      <strong>{scope} · {d.state}</strong><small>Net {d.realized??"—"} · Mục tiêu {d.target??"—"} · {d.count} lệnh</small>
      {d.progress_percent!=null&&<><progress max={100} value={Math.max(0,Math.min(100,Number(d.progress_percent)))}/>
       <small>{d.progress_percent}%</small></>}
      <small>Ngày giao dịch {d.trading_day??"chưa xác minh"} · {d.cost_basis??"—"}</small>
      {d.reason&&<small>{d.reason}</small>}</div>)}
    </fieldset>}
    <p>{config.active_style?"Khung phân tích theo "+config.active_style:config.version==="mtf-entry-1.0"||config.policy==="LEGACY_FIXED"?
     "Cấu hình cũ đang được giữ nguyên":"Khung tự động · H4/H1 bối cảnh · H1/M30/M15 setup · M1/M3/M5 entry"}</p>
    {(config.version==="mtf-entry-1.0"||config.policy==="LEGACY_FIXED")&&<button onClick={()=>{
     if(window.confirm("Chuẩn bị cấu hình V2 ở chế độ Observe? Bạn cần lưu để áp dụng."))
      edit({...config,version:"mtf-entry-2.0",policy:"DYNAMIC_RISK_V1",mode:"OBSERVE",
       context_timeframes:["H4","H1"],setup_timeframe:"H1",profile_binding:null,cost_model:null});
    }}>Chuẩn bị V2 · Observe</button>}
    <label>Mode <select value={config.mode} onChange={e=>edit({...config,mode:e.target.value as BotConfig["mode"],
      demo_direct:e.target.value==="DEMO_AUTO"&&!!config.demo_direct})}>
     {["OBSERVE","SHADOW","PAUSED",...(!real?["DEMO_AUTO"]:[])].map(m=><option key={m}>{m}</option>)}</select></label>
    {!real&&!config.scalp_variant&&config.mode==="DEMO_AUTO"&&config.policy==="DYNAMIC_RISK_V1"&&
     (config.version==="mtf-entry-2.0"||!!config.active_style&&config.version==="multi-style-3.0")&&
     <label><input type="checkbox" checked={!!config.demo_direct} onChange={e=>edit({...config,demo_direct:e.target.checked})}/>
      DEMO trực tiếp · vào lệnh theo tín hiệu, ghi kết quả vào Learning</label>}
    <small>Phiên bản · {config.version}</small>
    {approved.length>0&&<small>Đã duyệt {approved.map(a=>String(a.version)).join(", ")}</small>}
    {!config.active_style&&<details><summary>Cài đặt nâng cao</summary><label>Phiên bản nghiên cứu
     <input value={config.version} onChange={e=>edit({...config,version:e.target.value})}/></label>
     <small>Thay đổi cần lưu và nghiệm thu lại. Chính sách V2 dùng các khung tự động.</small></details>}
    {saveButton}</>}
   {!real&&<div className="qt-actions">
    <button disabled={busy||!bot?.session_nonce||bot.mode!=="DEMO_AUTO"||bot.armed} onClick={()=>control("ARM")}>Arm Demo</button>
    <button disabled={busy||!bot?.armed||bot.running} onClick={()=>control("START")}>Start</button>
    <button disabled={busy||!bot?.session_nonce} onClick={()=>control("PAUSE")}>Pause</button>
    <button disabled={busy||!bot?.session_nonce} onClick={()=>control("KILL")}>Kill switch</button>
   </div>}
   <p className="qt-muted">Pause và Kill chỉ dừng lệnh mới. SL/TP đã có trên broker được giữ nguyên.</p>
   {bot?.position_management&&<div className="qt-bot-box"><strong>Quản trị · {bot.position_management.status}</strong>
    {bot.position_management.positions.map(p=><small key={p.position_id}>{p.style} · SL {p.current_sl} · TP {p.tp}
     {" · Hạn "}{p.max_hold_until_msc?new Date(p.max_hold_until_msc).toLocaleString():"—"}</small>)}
   </div>}
  </div>}
  {tab==="Compare Styles"&&<div className="qt-bot-section">
   <strong>Compare Styles · Shadow</strong>
   <p>Ba sổ vốn ảo riêng dùng cùng symbol và nguồn giá. Chỉ phong cách được chọn mới có thể chạy Demo.</p>
   {config?.active_style?<><label><input type="checkbox" checked={!!config.compare_styles}
    onChange={e=>edit({...config,compare_styles:e.target.checked})}/> Bật so sánh khi lưu</label>
    {saveButton}</>:<p>Chọn Trading Style trong Bot Control và lưu trước.</p>}
   {(["SCALPING","INTRADAY","SWING"] as TradingStyle[]).map(s=>{
    const row=bot?.style_comparison?.[s];return <div className="qt-bot-box" key={s}><strong>{s}</strong>
     <span>{row?.state||"Chưa chạy"} · {row?.reason||"—"}</span>
     <small>Vốn đầu {row?.virtual_equity_start??"—"} · Mẫu {row?.metrics?.count??0}</small>
     <small>Expectancy R {row?.metrics?.net_expectancy_r??"—"} · Drawdown R {row?.metrics?.drawdown_r??"—"}</small>
    </div>;})}
   <StyleReplay/>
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
   style={config?.active_style||undefined} real={real} disabled={busy||real} act={(p,b)=>void run(p,b)}/>}
 </div>;
}
