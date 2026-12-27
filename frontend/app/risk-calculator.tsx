import {useEffect,useRef,useState} from "react";
import type {BotConfig,BotEnvelope,BotSnapshot,ResearchEnvelope} from "./bot-types";
import {numberText} from "./bot-client";
import {CalendarCenter} from "./calendar-center";
export function RiskCalculator({config,setConfig,envelope,bot,slot,session,act}:{config:BotConfig;setConfig:(c:BotConfig)=>void;
 envelope?:BotEnvelope;bot?:BotSnapshot;slot:string;session:string;act:(p:string,b:unknown)=>Promise<void>}){
 const [research,setResearch]=useState<ResearchEnvelope|null>(null);
 const [error,setError]=useState("");
 const [capBps,setCapBps]=useState(""),[capPrice,setCapPrice]=useState("");
 const controller=useRef<AbortController|null>(null);
 const load=()=>{
  controller.current?.abort();const current=new AbortController();controller.current=current;
  return fetch("/backend/api/demo/"+slot+"/research-profile",{cache:"no-store",signal:current.signal})
  .then(async r=>{if(!r.ok)throw Error("Chưa có phiên tài khoản được xác minh");return r.json() as Promise<ResearchEnvelope>;})
  .then(v=>{if(!current.signal.aborted){setResearch(v);setError("");}})
  .catch(e=>{if(!current.signal.aborted){setResearch(null);setError(e.message);}});
 };
 useEffect(()=>{setResearch(null);setCapBps("");setCapPrice("");void load();const timer=setInterval(()=>void load(),5000);
  return()=>{clearInterval(timer);controller.current?.abort();};},[slot,session]);
 const p=research?.profile, t=research?.time_verification;
 const spread=research?.spread_snapshot;
 const proposal=research?.spread_proposal;
 async function approveSpread(){
  if(!p?.scope||!p.fingerprint||!p.binding||!Number.isFinite(Number(capBps))||Number(capBps)<=0)return;
  if(window.prompt("Duyệt trần cố định "+capBps+" bps cho "+p.symbol+". Bot cần lưu cấu hình và Arm lại. Nhập APPROVE SPREAD POLICY")!=="APPROVE SPREAD POLICY")return;
  await act("/spread-policy/approve",{scope:p.scope,fingerprint:p.fingerprint,binding:p.binding,
   previous_id:p.spread_policy?.id||null,max_bps:capBps,max_price:capPrice||null,confirmation:"APPROVE SPREAD POLICY"});
  setTimeout(()=>void load(),1500);
 }
 async function check(){await act("/research-check",{});setTimeout(()=>void load(),1000);}
 async function approve(){
  if(!p?.fingerprint||!p.limits)return;
  if(window.prompt("Xác nhận giới hạn rủi ro hiện tại:\n"+Object.entries(p.limits).map(([k,v])=>k+" = "+v).join("\n")+"\nNhập APPROVE HARD LIMITS")!=="APPROVE HARD LIMITS")return;
  await act("/research-policy/approve",{fingerprint:p.fingerprint,confirmation:"APPROVE HARD LIMITS"});
  setTimeout(()=>void load(),1000);
 }
 async function demoCosts(){
  if(!p?.fingerprint)return;
  const enabled=!p.demo_assumption_enabled;
  if(enabled&&window.prompt("Chỉ DEMO: dùng spread thực tế, giả định commission, fee, swap và slippage bằng 0. Kết quả có thể lạc quan. Nhập DEMO SPREAD ONLY để xác nhận.")!=="DEMO SPREAD ONLY")return;
  if(!enabled&&!window.confirm("Tắt giả định chi phí DEMO và tạm dừng bot?"))return;
  await act("/demo-cost-assumption",{fingerprint:p.fingerprint,enabled,confirmation:"DEMO SPREAD ONLY"});
  setTimeout(()=>void load(),1500);
 }
 const riskLabels:Record<string,string>={volume:"Lot",estimated_loss:"Lỗ dự kiến",estimated_margin:"Margin dự kiến",
  effective_budget:"Ngân sách hiệu dụng"};
 return <div className="qt-bot-section">
  <p>Balance {numberText(envelope?.balance)} · Equity {numberText(envelope?.equity)} {envelope?.currency||""}</p>
  <label>Đơn vị ngân sách <select value={config.risk_mode} onChange={e=>setConfig({...config,risk_mode:e.target.value as BotConfig["risk_mode"],risk_value:null})}>
   <option value="MONEY">{envelope?.currency||"Đơn vị tài khoản"}</option><option value="EQUITY_PERCENT">% Equity</option></select></label>
  <label>Ngân sách mỗi giao dịch <input inputMode="decimal" value={config.risk_value??""} placeholder="Nhập ngân sách"
   onChange={e=>setConfig({...config,risk_value:e.target.value||null})}/></label>
  <p className="qt-muted">Giới hạn tài khoản vẫn áp dụng. Lỗ dự kiến tại SL có thể thay đổi vì trượt giá hoặc gap.</p>
  {envelope?.real_read_only&&<p className="qt-muted">REAL chỉ mô phỏng với trần nghiên cứu 0,5% equity và 0,1 lot.</p>}
  {envelope?.real_read_only&&<label>Vốn ảo ban đầu {config.scalp_variant?"· cần cho Shadow Scalping":"(tùy chọn)"} · {envelope.currency||""}
   <input inputMode="decimal" value={config.virtual_equity??""} placeholder={config.scalp_variant?"Nhập vốn ảo":"Dùng equity tài khoản"}
    onChange={e=>setConfig({...config,virtual_equity:e.target.value||null})}/></label>}
  {envelope?.real_read_only&&<small>Lưu cấu hình mới sẽ bắt đầu sổ vốn ảo riêng cho phiên bản đó.</small>}
  <div className="qt-bot-box"><strong>Hồ sơ broker · {p?.status||"Đang chờ dữ liệu"}</strong>
   <span>Thời gian · {t?.status||"UNAVAILABLE"} · {t?.reason||"Chưa có bằng chứng độc lập"}</span>
   <span>Chi phí · {p?.cost?.status||"UNKNOWN"} · {p?.cost?.reason||"Chưa có bằng chứng"}</span>
   {!envelope?.real_read_only&&!p?.research_only&&p?.fingerprint&&<>
    <button onClick={()=>void demoCosts()}>{p.demo_assumption_enabled?"Tắt giả định chi phí DEMO":"Dùng chi phí giả định · chỉ DEMO"}</button>
    <small>Chế độ giả định dùng spread Bid/Ask, đặt commission, fee, swap và slippage bằng 0. Kết quả mô phỏng chưa tính các khoản này.</small>
   </>}
   <small>Dữ liệu spread đã quan sát · {p?.spread_telemetry?.raw?.count??0} tick ·
    {" "}{numberText((p?.spread_telemetry?.raw?.coverage_ms??0)/1000)} giây</small>
   {p?.spread_telemetry?.raw&&<small>p50 {numberText(p.spread_telemetry.raw.p50_bps)} /
    p95 {numberText(p.spread_telemetry.raw.p95_bps)} bps</small>}
   <small>Dữ liệu theo phiên xác minh · {p?.spread_telemetry?.qualified?.count??0} tick</small>
   <small>Trạng thái · {p?.spread_telemetry?.status==="CALENDAR_UNVERIFIED"?"Chờ xác minh lịch":
    p?.spread_telemetry?.status==="WAIT_SPREAD_WARMUP"?"Đang làm nóng spread":
    p?.spread_telemetry?.status==="TIME_BASIS_UNVERIFIED"?"Chờ xác minh thời gian":
    p?.spread_telemetry?.status==="READY"?"Đủ dữ liệu spread":p?.spread_telemetry?.status||"Đang chờ dữ liệu"}</small>
   {p?.metadata?.missing?.length?<span>Thiếu · {p.metadata.missing.join(", ")}</span>:null}
   <button onClick={()=>void check()}>Kiểm tra nguồn dữ liệu / instrument</button>
   {!bot?.real_read_only&&!envelope?.real_read_only&&<button disabled={!p?.fingerprint||!p?.limits||p?.policy_approved}
    onClick={()=>void approve()}>Xác nhận giới hạn rủi ro</button>}
   <small>{p?.policy_approved?"Giới hạn đã được xác nhận":"Chờ giới hạn được xác nhận"}</small>
   {error&&<small role="status">{error}</small>}
  </div>
  <details className="qt-bot-box"><summary>Spread theo broker</summary>
   <small>{spread?"Spread giá "+numberText(spread.price)+" · "+numberText(spread.points)+" points · "+numberText(spread.bps)+" bps":"Chưa xác minh báo giá"}</small>
   {spread&&p?.spread_policy&&<small>Spread thực tế · {numberText(spread.bps)} bps / giới hạn {p.spread_policy.max_bps} bps</small>}
   <small>Chính sách · {p?.spread_policy?"NORMALIZED_V1 · "+p.spread_policy.max_bps+" bps":"LEGACY_POINTS_V1 · "+(p?.limits?.max_spread_points??"—")+" points"}</small>
   {spread&&<small>Trần legacy quy đổi tại giá hiện tại · {numberText(spread.legacy_equivalent_bps)} bps</small>}
   {!envelope?.real_read_only&&<><label>Trần cố định (bps) <input inputMode="decimal" value={capBps} onChange={e=>setCapBps(e.target.value)}/></label>
    <label>Trần giá tùy chọn <input inputMode="decimal" value={capPrice} onChange={e=>setCapPrice(e.target.value)}/></label>
    {proposal?.status==="PENDING_APPROVAL"&&proposal.max_bps&&<><small>Đề xuất chờ duyệt · {proposal.max_bps} bps từ p95 {proposal.p95_bps} bps · {proposal.sample_count} tick · chi phí {proposal.cost_source||"đã xác minh"}. Trần sẽ cố định sau khi duyệt.</small>
     <button onClick={()=>{setCapBps(proposal.max_bps||"");setCapPrice("");}}>Điền đề xuất để xem xét</button></>}
    {proposal&&proposal.status!=="PENDING_APPROVAL"&&<small>Chưa có đề xuất spread · {proposal.status}</small>}
    <button disabled={!p?.binding||!capBps} onClick={()=>void approveSpread()}>Xác nhận chính sách spread</button>
    <small>Thay đổi cần Save / Apply và Arm lại. P95 chỉ dùng phát hiện bất thường.</small></>}
  </details>
  <CalendarCenter slot={slot} session={session} profile={p} real={envelope?.real_read_only} act={act}/>
  <details><summary>Chi tiết nguồn và giới hạn</summary>
   <pre style={{whiteSpace:"pre-wrap"}}>{JSON.stringify({limits:p?.limits,specifications:p?.metadata?.specifications,
    fingerprint:p?.fingerprint,currency:p?.metadata?.account_currency,
    cost_source:p?.cost?.model_source,cost_model:p?.cost?.model,cost_scope:p?.cost_scope,
    cost_observed_at:p?.cost?.observed_at_msc,clock:t?.clock_status},null,2)}</pre>
  </details>
  <div className="qt-bot-box"><strong>Ước tính từ worker · {bot?.risk?.reason||"Chưa có kế hoạch"}</strong>
   {bot?.plan&&<span>Entry {numberText(bot.plan.expected_entry)} · SL {numberText(bot.plan.stop_loss)} · TP {numberText(bot.plan.take_profit)}</span>}
   {bot?.risk&&Object.entries(bot.risk).filter(([k])=>k!=="reason").map(([k,v])=><span key={k}>{riskLabels[k]||k} · {numberText(v)}</span>)}
  </div>
 </div>;
}
