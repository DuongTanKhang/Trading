"use client";
import {useEffect,useRef,useState} from "react";
import type {Condition,Decision,Evidence,Highlight,SignalSnapshot} from "./insight-types";
import {directionLabel,directionOf,eventTitle,EXECUTION,LIFECYCLE,METHODS,presentCondition,price,stamp,STATUS,summary,terminationReason} from "./insight-presenter";
export type {SignalSnapshot,Highlight,Level} from "./insight-types";

const LEVELS:Record<string,string>={"Prior range":"Vùng giá trước","Confirmation":"Mức xác nhận",
 "Sweep extreme":"Cực trị quét","Impulse origin":"Origin của impulse"};
const TRIGGERS:Record<string,string>={SOS:"Xác nhận sức mạnh (SOS)",SOW:"Xác nhận suy yếu (SOW)",
 "MSS / sweep confirmation":"Xác nhận sau quét thanh khoản","Impulse complete / correction candidate":"Impulse hoàn tất, ứng viên điều chỉnh",
 "Zigzag candidate":"Ứng viên Zigzag","Flat candidate":"Ứng viên Flat",Consensus:"Đồng thuận phương pháp"};
const METHOD_TEXT:Record<string,string>={
 wyckoff:"Theo dõi quét vùng, tick volume tương đối và giá đóng xác nhận SOS/SOW. Tick volume phản ánh feed của broker.",
 smc:"Theo dõi quét thanh khoản, mức xác nhận, displacement và FVG cùng hướng. BOS, CHoCH và OB là bối cảnh.",
 elliott:"Đánh giá impulse strict sáu pivot và ứng viên ABC đơn giản bằng pivot đã xác nhận. Các biến thể khác có thể tồn tại.",
 hybrid:"Ba phương pháp dùng cùng nến và tham số của Hybrid. Cần ít nhất hai phiếu cùng hướng và không có phiếu đối nghịch."
};
const LIMITS:Record<string,string>={
 wyckoff:"Mẫu hình không chứng minh ý định của tổ chức hoặc tổng khối lượng thị trường.",
 smc:"Price action không cho biết lệnh của tổ chức.",
 elliott:"Engine chưa bao quát mọi biến thể, gồm diagonals và triangles.",
 hybrid:"Số phiếu thể hiện đồng thuận quy tắc, không phải xác suất thắng."
};
const STATUS_ICON:Record<string,string>={PASS:"✓",FAIL:"×",PENDING:"◷",NOT_APPLICABLE:"—"};
const MISSING:Record<string,string>={"smc.level":"Đang chờ nến đóng vượt mức xác nhận.",
 "smc.fvg":"Chưa có FVG cùng hướng.","smc.displacement":"Thân nến chưa đạt ngưỡng displacement."};
const scopeOf=(d?:SignalSnapshot)=>[d?.slot,d?.stream_id,d?.stream_epoch,d?.generation,d?.symbol,d?.timeframe].join("|");
const validTime=(s?:string|null)=>!!s&&Number.isFinite(Date.parse(s));
const signalName=(d:string)=>d==="BUY"?"BUY":d==="SELL"?"SELL":"WAIT";
async function getHistory(slot:string,symbol:string,timeframe:string,offset:number){
 const q=new URLSearchParams({symbol,timeframe,cursor:String(offset),limit:"20"});
 const r=await fetch("/backend/api/demo/"+slot+"/signals?"+q,{cache:"no-store"});
 if(!r.ok)throw Error("Không tải được lịch sử tín hiệu.");
 return r.json() as Promise<{rows:SignalSnapshot[];next_cursor:number|null}>;
}
type ChartAction=(time:string,levels?:Decision["levels"])=>void;

function ChartLink({time,available,onClick,label="Xem trên biểu đồ"}:{
 time?:string|null;available:ReadonlySet<number>|undefined;onClick:()=>void;label?:string}){
 const present=validTime(time)&&!!available?.has(Date.parse(time!));
 return present?<button type="button" className="si-link" onClick={onClick}>{label} ↗</button>:
  <small className="si-muted">{!validTime(time)?"Chưa có thời gian nến xác nhận":
   available?"Nến nằm ngoài dữ liệu biểu đồ đang tải.":"Chưa tải được biểu đồ cùng mã và khung thời gian."}</small>;
}
function EvidenceItem({e,available,show,digits}:{e:Evidence;available?:ReadonlySet<number>;show:ChartAction;digits?:number}){
 const zone=e.zone_low!=null&&e.zone_high!=null?[{label:e.kind,low:e.zone_low,high:e.zone_high,confirmed_bar_time:e.time}]:[];
 return <div className="si-evidence">
  <b>{eventTitle(e.kind)}</b><span> · {price(e.price,digits)}</span>
  {e.occurred_at&&<small>Xuất hiện {stamp(e.occurred_at)}</small>}
  <small>{e.confirmed_at?"Xác nhận "+stamp(e.confirmed_at):"Nến xác nhận "+stamp(e.time)}</small>
  <ChartLink time={e.time} available={available} onClick={()=>show(e.time,zone)}/>
 </div>;
}
function ConditionCard({c,decision,digits,available,show}:{c:Condition;decision:Decision;digits?:number;
 available?:ReadonlySet<number>;show:ChartAction}){
 const info=presentCondition(c,digits,directionOf(c,decision));
 const evidence=decision.evidence.filter(e=>c.evidence_event_ids?.includes(e.id));
 return <article className="si-readable-condition">
  <div className="si-condition-heading"><h5>{info.title}</h5>
   <span className={"si-status "+c.status.toLowerCase()}>{STATUS_ICON[c.status]||"?"} {STATUS[c.status]||"Chưa xác định"}</span></div>
  <p>{info.description}</p>
  {!!info.metrics.length&&<div className="si-metric-grid">{info.metrics.map((m,i)=><div className="si-metric" key={i}>
   <small>{m.label}</small><strong>{m.value}</strong>{m.expected&&<small>Yêu cầu {m.expected}</small>}</div>)}</div>}
  <div className="si-condition-meta">{c.required_for_signal?"Điều kiện bắt buộc":"Thông tin bối cảnh"} · Nến {stamp(c.confirmed_bar_time)}</div>
  {!!evidence.length&&<details className="si-evidence-details"><summary>Bằng chứng liên quan</summary>
   {evidence.map(e=><EvidenceItem key={e.id} e={e} available={available} show={show} digits={digits}/>)}</details>}
 </article>;
}
function VoteCards({decision,digits,available,show}:{decision:Decision;digits?:number;available?:ReadonlySet<number>;show:ChartAction}){
 if(!decision.votes?.length)return null;
 return <section><h4>Phiếu đồng thuận</h4><div className="si-votes">{decision.votes.map(v=><article key={v.strategy}>
  <b>{METHODS[v.strategy]||v.strategy}</b>
  <strong className={"si-vote-"+(v.target===1?"buy":v.target===-1?"sell":"wait")}>{v.target===1?"BUY":v.target===-1?"SELL":"WAIT"}</strong>
  <details><summary>Chi tiết phiếu</summary>
   <p>{v.target===1?"Phương pháp cho tín hiệu mua.":v.target===-1?"Phương pháp cho tín hiệu bán.":"Phương pháp chưa xác nhận hướng."}</p>
   {v.decision.conditions.map((c,i)=><ConditionCard key={i} c={c} decision={v.decision} digits={digits} available={available} show={show}/>)}
  </details></article>)}</div></section>;
}
function Report({data,digits,available,show,historical}:{data:SignalSnapshot;digits?:number;
 available?:ReadonlySet<number>;show:ChartAction;historical:boolean}){
 const {signal:s,insight:i}=data;
 const conditions=[...i.conditions].sort((a,b)=>(a.confirmed_bar_time||"").localeCompare(b.confirmed_bar_time||""));
 const missing=conditions.filter(c=>c.required_for_signal&&c.status!=="PASS");
 const linked=new Set(conditions.flatMap(c=>c.evidence_event_ids??[]));
 const context=i.evidence.filter(e=>!linked.has(e.id));
 const freshness=historical?(data.origin==="HISTORICAL_RECONSTRUCTION"?"Dựng lại từ lịch sử, chưa ghi nhận live":"Bản ghi lịch sử"):
  data.freshness==="LIVE"?"Live":data.freshness==="LAST_KNOWN"?"Tín hiệu gần nhất, feed chưa cập nhật":"Nguồn chưa xác minh độ mới";
 return <div className="si-report">
  <section className={"si-hero "+signalName(s.direction).toLowerCase()}>
   <div className="si-hero-heading"><strong>{signalName(s.direction)} — {directionLabel(s.direction)}</strong>
    <span className="si-badge">{LIFECYCLE[s.lifecycle]||"Trạng thái chưa xác định"}</span></div>
   <p>{freshness}</p>
   {s.reference_price!=null&&<p>Giá tham chiếu của nến xác nhận <b>{price(s.reference_price,digits)}</b></p>}
   {s.confirmed_bar_time&&<small>{s.confirmed_at?"Xác nhận "+stamp(s.confirmed_at):"Nến xác nhận "+stamp(s.confirmed_bar_time)}</small>}
   {s.confirmed_bar_time&&<ChartLink time={s.confirmed_bar_time} available={available} onClick={()=>show(s.confirmed_bar_time!,i.levels)}/>}
  </section>
  <section><h4>Vì sao có tín hiệu?</h4><p>{summary(data)}</p></section>
  {data.slot==="hybrid"&&<VoteCards decision={i} digits={digits} available={available} show={show}/>}
  {!!conditions.length&&<section><h4>Diễn biến xác nhận</h4>
   <div className="si-timeline">{conditions.map((c,n)=><ConditionCard key={c.id+"-"+c.confirmed_bar_time+"-"+n}
    c={c} decision={i} digits={digits} available={available} show={show}/>)}</div></section>}
  {!!context.length&&<section><h4>Sự kiện bối cảnh</h4><p className="si-muted">Các sự kiện này cung cấp bối cảnh cho phân tích.</p>
   {context.map(e=><EvidenceItem key={e.id} e={e} available={available} show={show} digits={digits}/>)}</section>}
  {!!i.levels.length&&<section><h4>Các mức giá quan trọng</h4><p className="si-muted">Mốc phân tích do engine cung cấp.</p>
   <div className="si-levels">{i.levels.map((l,n)=><div key={n}><small>{LEVELS[l.label]||"Mốc bối cảnh"}</small>
    <strong>{price(l.low,digits)}{l.high!=null?" – "+price(l.high,digits):""}</strong></div>)}</div></section>}
  {!!i.pivots?.length&&<section><h4>Pivot đã xác nhận</h4><p className="si-muted">Thời điểm xuất hiện và nến xác nhận được ghi riêng.</p>
   <div className="si-table-wrap"><table><thead><tr><th>Pivot</th><th>Giá gốc</th><th>Xuất hiện</th><th>Nến xác nhận</th></tr></thead>
    <tbody>{i.pivots.map((p,n)=><tr key={n}><td>{p.kind===1?"Đỉnh":p.kind===-1?"Đáy":"Pivot"}</td><td>{price(p.price,digits)}</td>
     <td>{stamp(p.occurred_at)}<ChartLink time={p.occurred_at} available={available} onClick={()=>show(p.occurred_at)} label="Xem pivot"/></td>
     <td>{p.confirmed_at?stamp(p.confirmed_at):"Nến "+stamp(p.confirmed_bar_time)}
      <ChartLink time={p.confirmed_bar_time} available={available} onClick={()=>show(p.confirmed_bar_time)} label="Xem xác nhận"/></td></tr>)}</tbody></table></div></section>}
  {(!!missing.length||s.lifecycle==="EXPIRED"||s.lifecycle==="INVALIDATED")&&<section><h4>Điều kiện còn thiếu hoặc hết hiệu lực</h4>
   {s.lifecycle==="EXPIRED"&&<p>Thiết lập đã hết thời hạn theo engine.</p>}
   {s.lifecycle==="INVALIDATED"&&<p>Thiết lập đã bị vô hiệu theo engine.</p>}
   {terminationReason(s.invalidation_reason)&&<p>{terminationReason(s.invalidation_reason)}</p>}
   {missing.map((c,n)=><p key={n}>{MISSING[c.id]||presentCondition(c,digits,directionOf(c,i)).title} · {STATUS[c.status]||"Chưa xác định"}</p>)}</section>}
  {!historical&&!!i.current_conditions?.length&&<details className="si-technical"><summary>Kiểm tra nến đóng mới nhất</summary>
   <p>Thông tin này thuộc nến mới nhất, tách khỏi điều kiện lúc xác nhận tín hiệu.</p>
   {i.current_conditions.map((c,n)=><ConditionCard key={n} c={c} decision={{...i,conditions:i.current_conditions!,evidence:[]}}
    digits={digits} available={available} show={show}/>)}</details>}
  {!historical&&<section><h4>Trạng thái thực thi</h4><p>{data.execution?.mode==="READ_ONLY"&&data.execution.blocked_reason==="Market-data analysis only"?
   "Chỉ phân tích dữ liệu thị trường":EXECUTION[data.execution?.mode||"READ_ONLY"]||"Chưa xác định"}</p>
   {data.execution?.blocked_reason&&<small>{data.execution.blocked_reason}</small>}
   {data.execution?.entry_state&&<small>Entry · {data.execution.entry_state}</small>}</section>}
  <section><h4>Phương pháp và giới hạn</h4><p>{METHOD_TEXT[data.slot]||"Chưa có mô tả phương pháp."}</p>
   <p className="si-muted">{LIMITS[data.slot]||"Tín hiệu phục vụ nghiên cứu."}</p></section>
  <details className="si-technical"><summary>Dữ liệu kỹ thuật</summary>
   <pre>{JSON.stringify({conditions:i.conditions,evidence:i.evidence,levels:i.levels,pivots:i.pivots,votes:i.votes,
    params:i.params,methodology:i.methodology,caveats:i.caveats,current_conditions:historical?undefined:i.current_conditions,
    current_summary:historical?undefined:i.current_summary,signal:s},null,2)}</pre></details>
 </div>;
}

export default function SignalCard({slot,data,onHighlight,digits,chartBarTimes}:{
 slot:string;data?:SignalSnapshot;onHighlight:(h:Highlight)=>void;digits?:number;chartBarTimes?:ReadonlySet<number>}){
 const [open,setOpen]=useState(false),[view,setView]=useState<"current"|"history"|"record">("current");
 const [records,setRecords]=useState<SignalSnapshot[]>([]),[selected,setSelected]=useState<SignalSnapshot|null>(null);
 const [cursor,setCursor]=useState<number|null>(null),[state,setState]=useState<"idle"|"loading"|"ready"|"error">("idle");
 const dialog=useRef<HTMLDialogElement>(null),scope=scopeOf(data),scopeRef=useRef(scope),request=useRef(0),historyScope=useRef("");
 const previous=useRef(scope);scopeRef.current=scope;
 const close=()=>{dialog.current?.close();setOpen(false);};
 useEffect(()=>{if(open&&!dialog.current?.open)dialog.current?.showModal();},[open]);
 useEffect(()=>{
  if(previous.current!==scope){previous.current=scope;request.current++;dialog.current?.close();setOpen(false);
   historyScope.current="";setSelected(null);setRecords([]);setCursor(null);setState("idle");setView("current");}
 },[scope]);
 const load=async(offset=0)=>{
  if(!data||data.unavailable)return;
  const id=++request.current,started=scope;setState("loading");
  try{const r=await getHistory(slot,data.symbol,data.timeframe,offset);
   if(id!==request.current||started!==scopeRef.current)return;
   const rows=r.rows.filter(x=>x.slot===slot&&x.symbol===data.symbol&&x.timeframe===data.timeframe);
   historyScope.current=started;setRecords(old=>offset?[...old,...rows]:rows);setCursor(r.next_cursor);setState("ready");
  }catch{if(id===request.current&&started===scopeRef.current)setState("error");}
 };
 const show:ChartAction=(time,levels=[])=>{close();onHighlight({barTime:time,levels});};
 const available=data?chartBarTimes:undefined;
 const direction=data&&!data.unavailable?data.signal.direction:null;
 const current=view==="record"?(historyScope.current===scope?selected:null):data;
 return <div className={"si-card "+(direction||"unavailable").toLowerCase()}>
  <div><b>{direction?signalName(direction)+" · "+directionLabel(direction):"Chưa có phân tích"}</b>
   {direction&&<span className="si-badge">{LIFECYCLE[data!.signal.lifecycle]||"Chưa xác định"}</span>}
   <small>{direction?(TRIGGERS[data!.signal.trigger||""]||(direction==="WAIT"?"Đang đánh giá điều kiện":"Tín hiệu theo nến xác nhận")):
    "Chờ dữ liệu được xác minh"}</small>
   {data?.signal.confirmed_bar_time&&<small>{data.signal.confirmed_at?"Xác nhận "+stamp(data.signal.confirmed_at):
    "Nến xác nhận "+stamp(data.signal.confirmed_bar_time)}</small>}
  </div>
  <button type="button" aria-haspopup="dialog" onClick={()=>{setView("current");setSelected(null);setOpen(true);}}>Insight ↗</button>
  <dialog ref={dialog} className="si-dialog" onClose={()=>setOpen(false)} onCancel={e=>{e.preventDefault();close();}}>
   <header className="si-dialog-header"><div><h3>{(METHODS[slot]||slot).toUpperCase()} · Phân tích tín hiệu</h3>
    <small>{current?current.symbol+" / "+current.timeframe+" · MT5 · "+stamp(current.bar_time):"Chưa có dữ liệu"}</small></div>
    <button type="button" aria-label="Đóng phân tích" autoFocus onClick={close}>✕</button></header>
   <div className="si-dialog-body">
    <nav className="si-nav" aria-label="Nội dung phân tích">
     <button className={view==="current"?"active":""} onClick={()=>{setView("current");setSelected(null);}}>Phân tích hiện tại</button>
     <button className={view!=="current"?"active":""} disabled={!data||data.unavailable} onClick={()=>{setView("history");setSelected(null);if(state==="idle"||state==="error")void load();}}>Lịch sử tín hiệu</button>
    </nav>
    {view==="history"?<section><h4>Bản ghi tín hiệu</h4>
     {state==="loading"&&<p role="status">Đang tải lịch sử…</p>}
     {state==="error"&&<p role="status">Không tải được lịch sử. <button onClick={()=>void load()}>Thử lại</button></p>}
     {state==="ready"&&!records.length&&<p>Chưa có bản ghi trong phạm vi này.</p>}
     {(historyScope.current===scope?records:[]).map(r=><button className="si-history-row" key={r.signal.id||r.analysis_id||""}
      onClick={()=>{setSelected(r);setView("record");}}>{signalName(r.signal.direction)} · {LIFECYCLE[r.signal.lifecycle]||"Chưa xác định"}
      {" · "}{stamp(r.signal.confirmed_bar_time)}{r.origin==="HISTORICAL_RECONSTRUCTION"?" · Dựng lại":""}</button>)}
     {cursor!=null&&state==="ready"&&<button onClick={()=>void load(cursor)}>Tải thêm</button>}
    </section>:current&&!current.unavailable?
     <>{view==="record"&&<button className="si-link" onClick={()=>setView("history")}>← Về lịch sử</button>}
      <Report data={current} digits={digits} available={available} show={show} historical={view==="record"}/></>:
     <p>Chưa có phân tích được xác minh cho lựa chọn hiện tại.</p>}
   </div>
  </dialog>
 </div>;
}
