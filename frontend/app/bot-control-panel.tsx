"use client";
import {useEffect,useRef,useState} from "react";
import type {BotConfig,BotEnvelope,BotSnapshot,RecordPage,TradingStyle,ScalpVariant,ScalpConfirmation} from "./bot-types";
import {botApi,botPath} from "./bot-client";
import {EntryWorkspace} from "./entry-workspace";
import {RiskCalculator} from "./risk-calculator";
import {TradeReview} from "./trade-review";
import {LearningStudio} from "./learning-studio";
import {StyleReplay} from "./style-replay";
import {BotStatus} from "./bot-status";
import type {Row} from "./learning-types";

export const BOT_TABS=["Entry Scanner","Entry Funnel","Bot Control","Compare Styles","Risk","Bot Journal","Learning"] as const;
export type BotTab=typeof BOT_TABS[number];

const pendingText:Record<string,string>={RISK_BUDGET_REQUIRED:"Chưa nhập ngân sách mỗi giao dịch",
 COST_MODEL_REQUIRED:"Thiếu dữ liệu chi phí. Trong Risk, kiểm tra chi phí hoặc chọn giả định chỉ DEMO nếu phù hợp.",
 RISK_POLICY_REQUIRED:"Chưa xác nhận giới hạn rủi ro trong Risk.",
 PROFILE_DATA_UNAVAILABLE:"Chưa nhận được hồ sơ hiện tại từ worker MT5.",
 SHADOW_SAVE_REQUIRED:"Hồ sơ đã sẵn sàng. Nhấn Save / Apply để gắn vào Shadow.",
 PROFILE_REFRESH_PENDING:"Worker đang cập nhật hồ sơ. Chờ dữ liệu mới.",
 MISSING_METADATA:"Thiếu thông số mã giao dịch từ MT5.",INVALID_METADATA:"Thông số mã giao dịch không hợp lệ.",
 UNSUPPORTED_ORDER_MODE:"Mã giao dịch chưa hỗ trợ kiểu lệnh cần thiết.",
 VERIFIED_PROFILE_BINDING_REQUIRED:"Chờ xác nhận hồ sơ rủi ro và chi phí trong Risk",
 PROFILE_BINDING_REQUIRED:"Chờ xác nhận hồ sơ rủi ro và chi phí trong Risk",
 DEMO_GUARDS_NOT_READY:"Chưa đủ điều kiện Demo Auto. Kiểm tra Risk, hồ sơ chi phí và phiên bản trong Learning.",
 ACCOUNT_NOT_FLAT_OR_RECONCILED:"Tài khoản còn vị thế, lệnh chờ hoặc chưa đối soát xong.",
 NATIVE_SESSION_UNVERIFIED:"Chưa xác minh được phiên MT5 hiện tại.",
 BOT_SESSION_CHANGED:"Phiên bot đã thay đổi. Chờ dữ liệu mới rồi thử lại.",
 ARM_REQUIRED:"Cần Arm Demo trước khi Start.",
 CONFIG_REVISION_CONFLICT:"Cấu hình đã thay đổi ở nơi khác. Tải lại trước khi lưu."};

export function BotControlPanel({slot,tab,bot,real,focus,session}:{slot:string;tab:BotTab|null;bot?:BotSnapshot;
 real:boolean;focus:(tf:string,time:number)=>void;session:string}){
 const [envelope,setEnvelope]=useState<BotEnvelope|null>(null),[config,setConfig]=useState<BotConfig|null>(null);
 const [message,setMessage]=useState(""),[busy,setBusy]=useState(false),[page,setPage]=useState<RecordPage|null>(null);
 const [dirty,setDirty]=useState(false);
 const dirtyRef=useRef(false),loadedRevision=useRef<number|null>(null),loadVersion=useRef(0);
 const [learning,setLearning]=useState<Row|null>(null),[journalKind,setJournalKind]=useState("reviews");
 const [funnel,setFunnel]=useState<Row|null>(null),[funnelDay,setFunnelDay]=useState("");
 const [funnelStyle,setFunnelStyle]=useState(""),[funnelVariant,setFunnelVariant]=useState(""),[funnelSession,setFunnelSession]=useState("");
 const [currentLedgerOnly,setCurrentLedgerOnly]=useState(true);
 const currentLedger=bot?.shadow_ledger_ref;
 const isFunnel=tab==="Entry Funnel"||(tab==="Bot Journal"&&journalKind==="funnel");
 const path=(p:string)=>botPath(slot,p);
 useEffect(()=>{
  let active=true;const version=++loadVersion.current;
  botApi<BotEnvelope>(path("/bot")).then(v=>{if(active&&version===loadVersion.current){setEnvelope(v);
   if(!dirtyRef.current){setConfig(v.config);loadedRevision.current=v.config.revision;}
   else if(loadedRevision.current!==v.config.revision)setMessage(pendingText.CONFIG_REVISION_CONFLICT);
  }})
   .catch(e=>{if(active)setMessage(e.message);});
  return()=>{active=false;};
 },[slot,session,bot?.config_revision]);
 useEffect(()=>{
  if(tab!=="Bot Journal"&&tab!=="Entry Funnel"&&tab!=="Learning"&&tab!=="Bot Control")return;
  let active=true;
  const load=()=>{
   if(tab==="Learning"||tab==="Bot Control")botApi<Row>(path("/learning")).then(v=>{if(active)setLearning(v);}).catch(e=>{if(active)setMessage(e.message);});
   else if(tab==="Entry Funnel"||journalKind==="funnel"){
    const start=funnelDay?Date.parse(funnelDay+"T00:00:00+07:00"):0;
    const params=new URLSearchParams();
    if(start){params.set("start_msc",String(start));params.set("end_msc",String(start+86400000));}
    if(funnelStyle)params.set("style",funnelStyle);
    if(funnelVariant)params.set("variant",funnelVariant);
    if(funnelSession)params.set("session",funnelSession);
    if(currentLedgerOnly&&currentLedger)params.set("ledger",currentLedger);
    botApi<Row>(path("/bot/entry-funnel")+(params.size?"?"+params.toString():"")).then(v=>{if(active)setFunnel(v);})
     .catch(e=>{if(active)setMessage(e.message);});
   }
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
 },[slot,session,tab,journalKind,funnelDay,funnelStyle,funnelVariant,funnelSession,currentLedgerOnly,currentLedger]);
 async function run(p:string,body:unknown){
  setBusy(true);setMessage("");
  try{
   const result=await botApi<Row>(path(p),body);
   setMessage("Đã ghi nhận"+(result.state?" · "+String(result.state):""));
   if(p==="/bot/config"&&result.config){
    ++loadVersion.current;const saved={...(result.config as BotConfig),revision:Number(result.revision)};
    dirtyRef.current=false;setDirty(false);loadedRevision.current=saved.revision;setConfig(saved);
    setEnvelope(v=>v?{...v,config:saved}:v);
    const pending=Array.isArray(result.shadow_pending)?result.shadow_pending as string[]:[];
    setMessage(pending.length?"Đã lưu SHADOW · "+pending.map(x=>pendingText[x]||x).join(" · "):"Đã lưu cấu hình · "+saved.mode);
   } else if(p==="/styles/rollback"){const v=await botApi<BotEnvelope>(path("/bot"));setEnvelope(v);setConfig(v.config);
    dirtyRef.current=false;setDirty(false);loadedRevision.current=v.config.revision;}
   if(p.startsWith("/learning")||p.startsWith("/styles"))setLearning(await botApi<Row>(path("/learning")));
  }catch(e){const msg=(e as Error).message;setMessage(pendingText[msg]||msg);}finally{setBusy(false);}
 }
 function save(){
  if(!config)return;
  let confirmation="";
  if(config.session_policy==="DEMO_NATIVE_SESSION_V1"){
   const expected=config.demo_direct?"DIRECT DEMO + NATIVE DEMO":"NATIVE DEMO";
   confirmation=window.prompt("Phiên MT5 tuần chưa xác minh ngày nghỉ. Nhập "+expected+" để chọn chính sách Demo thử nghiệm.")||"";
   if(confirmation!==expected)return;
  } else if(config.demo_direct){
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
 function shadowControl(action:"PAUSE"|"KILL"|"RESUME"){
  if(!bot?.shadow_nonce)return;
  void run("/bot/shadow-control",{action,nonce:bot.shadow_nonce,revision:bot.config_revision});
 }
 function newShadowCohort(){
  if(!bot?.shadow_nonce||!bot.shadow_ledger_ref)return;
  const initial=window.prompt("Vốn mô phỏng cho sổ mới. Sổ cũ và lịch sử được giữ nguyên.");
  if(!initial||!Number.isFinite(Number(initial))||Number(initial)<=0)return;
  const confirmation=window.prompt("Nhập NEW SHADOW COHORT để tạo sổ mô phỏng độc lập.");
  if(confirmation!=="NEW SHADOW COHORT")return;
  void run("/bot/shadow-cohort",{nonce:bot.shadow_nonce,revision:bot.config_revision,
   initial_equity:initial,confirmation});
 }
 const edit=(v:BotConfig)=>{dirtyRef.current=true;setDirty(true);setConfig(v);};
 async function discard(){
  setBusy(true);
  try{const v=await botApi<BotEnvelope>(path("/bot"));++loadVersion.current;setEnvelope(v);setConfig(v.config);
   dirtyRef.current=false;setDirty(false);loadedRevision.current=v.config.revision;setMessage("Đã tải lại cấu hình đã lưu");}
  catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 function chooseStyle(style:TradingStyle|"LEGACY"){
  if(!config)return;
  if(style==="LEGACY"){
   edit({...config,active_style:null,style_version:null,management_policy_version:null,compare_styles:false,
   scalp_variant:null,scalp_confirmation:null,scalp_policy_version:null,research_entry_variant:null,daily_target_mode:"OFF",daily_target_value:null,
    version:"mtf-entry-2.0",policy:"DYNAMIC_RISK_V1",mode:"OBSERVE",demo_direct:false,session_policy:"STRICT_DATED",
    context_timeframes:["H4","H1"],setup_timeframe:"H1",entry_timeframes:["M1","M3","M5"]});return;
  }
  const p=envelope?.style_policies?.[style];if(!p)return;
  edit({...config,active_style:style,style_version:p.version,management_policy_version:"position-management-1.0",
   scalp_variant:null,scalp_confirmation:null,scalp_policy_version:null,research_entry_variant:null,
   version:"multi-style-3.0",policy:"DYNAMIC_RISK_V1",mode:"OBSERVE",demo_direct:false,session_policy:"STRICT_DATED",
   context_timeframes:p.context_tfs,setup_timeframe:p.setup_tfs[0],entry_timeframes:p.entry_tfs});
 }
 function chooseScalp(value:string){
  if(!config)return;
  const variant=value as ScalpVariant,p=envelope?.scalp_policies?.[variant];
  edit({...config,research_entry_variant:null,scalp_variant:p?variant:null,scalp_policy_version:p?.version||null,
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
   <small>Đang lưu · {envelope?.config.active_style||"LEGACY"} · {envelope?.config.research_entry_variant||
    envelope?.config.scalp_variant||"BASELINE"} · {envelope?.config.style_version||envelope?.config.version||"—"}</small>
   {dirty&&<small>Đang chỉnh · {config?.active_style||"LEGACY"} · {config?.research_entry_variant||
    config?.scalp_variant||"BASELINE"} · chưa áp dụng</small>}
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
    {config.active_style&&<label>Entry nghiên cứu <select value={config.research_entry_variant||"BASELINE"}
     onChange={e=>edit({...config,research_entry_variant:e.target.value==="BASELINE"?null:e.target.value,
       scalp_variant:null,scalp_confirmation:null,scalp_policy_version:null,
       mode:"OBSERVE",demo_direct:false,compare_styles:false})}>
     <option value="BASELINE">Baseline hiện tại</option>
     {(envelope?.research_variants||[]).map(v=><option key={v} value={v}>{v}</option>)}
    </select></label>}
    {config.research_entry_variant&&<small>{envelope?.research_entry_version} · chỉ Observe/Shadow, chưa được duyệt Demo.</small>}
    <label>Chính sách phiên <select value={config.session_policy||"STRICT_DATED"}
     onChange={e=>edit({...config,session_policy:e.target.value as BotConfig["session_policy"],mode:"OBSERVE",demo_direct:false})}>
     <option value="STRICT_DATED">Lịch theo ngày đã xác minh</option>
     {!real&&["SCALPING","INTRADAY"].includes(config.active_style||"")&&
      <option value="DEMO_NATIVE_SESSION_V1">MT5 Native · Demo thử nghiệm</option>}
    </select></label>
    {config.session_policy==="DEMO_NATIVE_SESSION_V1"&&<small>Chỉ Demo, trong phiên tuần hiện tại. Chưa xác minh ngày nghỉ. Cần Save, Arm và Start riêng.</small>}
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
     {["OBSERVE","SHADOW","PAUSED",...(!real&&!config.research_entry_variant?["DEMO_AUTO"]:[])].map(m=><option key={m}>{m}</option>)}</select></label>
    {(config.mode==="SHADOW"||config.mode==="DEMO_AUTO")&&<>
     <label>Đơn vị ngân sách <select value={config.risk_mode} onChange={e=>edit({...config,
      risk_mode:e.target.value as BotConfig["risk_mode"],risk_value:null})}>
      <option value="MONEY">{envelope?.currency||"Tiền tài khoản"}</option><option value="EQUITY_PERCENT">% Equity</option></select></label>
     <label>Ngân sách mỗi giao dịch <input inputMode="decimal" value={config.risk_value??""} placeholder="Nhập ngân sách"
      onChange={e=>edit({...config,risk_value:e.target.value||null})}/></label>
     <small>Trong Risk, xác nhận giới hạn và chi phí của mã đang chọn. Sau đó Save / Apply để gắn hồ sơ.</small>
    </>}
    <small>Đã lưu · {envelope?.config.mode||"OBSERVE"}{dirty?" · Có thay đổi chưa lưu":""}</small>
    {!real&&!config.scalp_variant&&config.mode==="DEMO_AUTO"&&config.policy==="DYNAMIC_RISK_V1"&&
     (config.version==="mtf-entry-2.0"||!!config.active_style&&config.version==="multi-style-3.0")&&
     <label><input type="checkbox" checked={!!config.demo_direct} onChange={e=>edit({...config,demo_direct:e.target.checked})}/>
      DEMO trực tiếp · vào lệnh theo tín hiệu, ghi kết quả vào Learning</label>}
    <small>Phiên bản · {config.version}</small>
    {approved.length>0&&<small>Đã duyệt {approved.map(a=>String(a.version)).join(", ")}</small>}
    {!config.active_style&&<details><summary>Cài đặt nâng cao</summary><label>Phiên bản nghiên cứu
     <input value={config.version} onChange={e=>edit({...config,version:e.target.value})}/></label>
     <small>Thay đổi cần lưu và nghiệm thu lại. Chính sách V2 dùng các khung tự động.</small></details>}
    {saveButton}{dirty&&<button disabled={busy} onClick={()=>void discard()}>Hủy thay đổi chưa lưu</button>}</>}
   {!real&&<div className="qt-bot-box" role="status">
    <strong>Điều khiển giao dịch · {bot?.mode||"Chờ worker"}</strong>
    {bot?.mode==="SHADOW"?<small>Shadow tự phân tích và mô phỏng khi đủ hồ sơ Risk. Arm Demo và Start chỉ dùng cho DEMO_AUTO.</small>:
     bot?.mode!=="DEMO_AUTO"?<small>Arm Demo và Start chỉ dùng khi đã chọn DEMO_AUTO và Save / Apply. Chế độ hiện tại không gửi lệnh.</small>:
     <small>{bot.running?"Bot đã chạy.":bot.armed?"Đã Arm Demo. Có thể nhấn Start.":"Nhấn Arm Demo trước, sau đó Start. Bot chỉ vào lệnh khi đủ điều kiện."}</small>}
    {dirty&&<small>Có thay đổi chưa lưu. Nhấn Save / Apply để áp dụng.</small>}
    {bot?.mode==="SHADOW"&&(bot.shadow_pending||[bot.reason]).map(code=>pendingText[code]&&
     <small key={code}>{pendingText[code]}</small>)}
   </div>}
   {bot?.mode==="SHADOW"&&<div className="qt-bot-box">
    <strong>Điều khiển Shadow · {bot.shadow_control||"Đang kiểm tra"}</strong>
    <small>Áp dụng cho mọi sổ mô phỏng của slot, gồm Compare Styles. Vị thế đang mở tiếp tục được theo dõi khi có dữ liệu.</small>
    <div className="qt-actions">
     <button disabled={busy||!bot.shadow_nonce} onClick={()=>shadowControl("PAUSE")}>Tạm dừng Shadow</button>
     <button disabled={busy||!bot.shadow_nonce} onClick={()=>shadowControl("KILL")}>Dừng Shadow</button>
     <button disabled={busy||!bot.shadow_nonce} onClick={()=>shadowControl("RESUME")}>Tiếp tục Shadow</button>
     <button disabled={busy||!bot.shadow_ledger_ref} onClick={newShadowCohort}>Tạo sổ nghiên cứu mới</button>
    </div>
   </div>}
   {!real&&bot?.mode!=="SHADOW"&&<div className="qt-actions">
    <button disabled={busy||!bot?.session_nonce||bot.mode!=="DEMO_AUTO"||bot.armed} onClick={()=>control("ARM")}>Arm Demo</button>
    <button disabled={busy||!bot?.session_nonce||bot.mode!=="DEMO_AUTO"||!bot.armed||bot.running} onClick={()=>control("START")}>Start</button>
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
  {(tab==="Bot Journal"||tab==="Entry Funnel")&&<>{tab==="Bot Journal"&&<div className="qt-actions"><button onClick={()=>setJournalKind("reviews")}>Reviews</button>
   <button onClick={()=>setJournalKind("trades")}>Trade journal</button>
   <button onClick={()=>setJournalKind("decisions")}>Decisions</button>
   <button onClick={()=>setJournalKind("funnel")}>Entry Funnel</button></div>}
   {isFunnel?<div className="qt-bot-grid">
    {currentLedger&&<label><input type="checkbox" checked={currentLedgerOnly}
     onChange={e=>setCurrentLedgerOnly(e.target.checked)}/> Chỉ sổ Shadow hiện tại</label>}
    <label>Ngày UTC+7 <input type="date" value={funnelDay} onChange={e=>{
     setFunnelDay(e.target.value);setFunnelStyle("");setFunnelVariant("");setFunnelSession("");}}/></label>
    {([["style","Phong cách",funnelStyle,setFunnelStyle],["variant","Biến thể",funnelVariant,setFunnelVariant],
       ["session","Phiên",funnelSession,setFunnelSession]] as const).map(([field,label,value,set])=>
     <label key={field}>{label} <select value={value} onChange={e=>set(e.target.value)}>
      <option value="">Tất cả</option>
      {(((funnel?.facets as Record<string,string[]>|undefined)?.[field])||[]).map(v=><option key={v} value={v}>{v}</option>)}
     </select></label>)}
    <small>Sự kiện là số lần chuyển trạng thái. Dữ liệu cũ có thể chưa đầy đủ.</small>
    {Object.entries((funnel?.unique||{}) as Record<string,number>).map(([s,n])=><span key={s}>{s} duy nhất · {n}</span>)}
    {Object.entries((funnel?.stages||{}) as Record<string,number>).map(([s,n])=><span key={s}>{s} · {n}</span>)}
    {((funnel?.reasons||[]) as [string,number][]).map(([r,n])=><span key={r}>
     {String((funnel?.reason_labels as Record<string,string>|undefined)?.[r]||r)} · {n}</span>)}
    {((funnel?.events||[]) as Row[]).map(r=><details key={String(r.id)}><summary>
     {String(r.stage)} · {String(r.reason_vi||r.reason)} · {String(r.timeframe||"—")}</summary>
     <small>{new Date(Number(r.observed_at_msc)).toLocaleString()} · {String(r.version)}</small>
     <small>Setup {String(r.setup_id||"—")} · Candidate {String(r.candidate_id||"—")}</small>
     <small>{String(r.style||"—")} · {String(r.variant||"Baseline")}</small>
    </details>)}
   </div>:journalKind==="decisions"?<div className="qt-bot-grid">{page?.rows.length?
    page.rows.map(r=><article className="qt-bot-box" key={String(r.id)}><strong>{String(r.state)}</strong>
     <span>{String(r.reason||"—")} · {String(r.risk_reason||"—")}</span>
     <small>{new Date(Number(r.time)).toLocaleString()} · {String(r.mode)}</small></article>):
    <p className="qt-muted">Chưa có quyết định được lưu.</p>}</div>:<TradeReview page={page}/>}</>}
  {tab==="Learning"&&<LearningStudio data={learning} baseline={config?.version||"mtf-entry-1.0"}
   style={config?.active_style||undefined} real={real} disabled={busy||real} act={(p,b)=>void run(p,b)}/>}
 </div>;
}
