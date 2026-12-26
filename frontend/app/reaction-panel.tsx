import {useEffect,useRef,useState} from "react";
import {METHODS,price,stamp} from "./insight-presenter";
import {reactionLabels,type ReactionSnapshot,type SignalZone,type ReactionEvent} from "./reaction-types";

const reasons:Record<string,string>={ZONE_CREATED:"Vùng được xác định từ nến đã đóng",
 OBSERVED_ZONE_TOUCH:"Đã quan sát giá trong vùng",EXPERIMENTAL_REACTION:"Giá phản ứng theo quy tắc nghiên cứu",
 REACTION_CLOSE_CONFIRMED:"Giá đóng đáp ứng quy tắc phản ứng",CLOSE_REACTION_LOST:"Giá đóng không còn đạt điều kiện",
 REACTION_LOST:"Phản ứng mất điều kiện",ZONE_BREACHED:"Giá xuyên mức vô hiệu",
 STRUCTURE_CHANGED:"Cấu trúc mới thay thế vùng",OBSERVATION_WINDOW_ENDED:"Hết cửa sổ quan sát",
 OBSERVER_RESTART:"Bộ quan sát đã khởi động lại",OBSERVATION_GAP:"Chuỗi quan sát bị gián đoạn",
 FEED_UNVERIFIED:"Nguồn giá chưa được xác minh",SCOPE_CHANGED:"Đã đổi phạm vi dữ liệu",
 GAP_OR_CROSSING_UNCERTAIN:"Giá nhảy qua vùng khi chưa quan sát được điểm chạm"};
reasons.ZONE_MITIGATED="Vùng đã được giá quay lại kiểm tra theo cấu trúc đóng";
reasons.PROVISIONAL_FVG="FVG đang hình thành";
const conditionNames:Record<string,string>={extreme_holds:"Cực trị sweep còn giữ",
 confirmation_level_crossed:"Vượt mức xác nhận",sweep_observed:"Đã quan sát sweep",recovery:"Giá phục hồi",
 observed_touch:"Đã chạm vùng",rejection_distance:"Khoảng phản ứng vượt ngưỡng",
 independent_methods:"Ít nhất hai phương pháp độc lập",no_opposition:"Không có phản ứng đối lập",
 relative_tick_activity:"Hoạt động tick tương đối, tạm tính"};
const date=(v?:number|null)=>v?stamp(new Date(v).toISOString()):"Chưa ghi nhận";
const metric=(v:unknown,d?:number):string=>typeof v==="number"?price(v,d):Array.isArray(v)?v.map(x=>metric(x,d)).join(" – "):
 typeof v==="boolean"?(v?"Có":"Không"):typeof v==="string"?v:"—";

export default function ReactionPanel({data,current,close,digits,selected,onSelect}:{data?:ReactionSnapshot;current?:number|null;
 close?:number|null;digits?:number;selected:string|null;onSelect:(id:string|null)=>void}){
 const dialog=useRef<HTMLDialogElement>(null);
 const [history,setHistory]=useState<ReactionEvent[]>([]),[cursor,setCursor]=useState<number|null>(null);
 const [loaded,setLoaded]=useState(false),[error,setError]=useState("");
 const slot=data?.slot,identity=data?.stream_id+":"+data?.generation;
 useEffect(()=>{setHistory([]);setCursor(null);setLoaded(false);setError("");},[identity,slot]);
 useEffect(()=>{const d=dialog.current;if(selected&&d&&!d.open)d.showModal();if(!selected&&d?.open)d.close();},[selected]);
 const all=new Map<string,SignalZone>();
 for(const e of data?.recent_events||[])all.set(e.zone_id,e.zone);
 for(const z of data?.active_zones||[])all.set(z.id,z);
 const chosen=selected?all.get(selected)||history.find(e=>e.zone_id===selected)?.zone:undefined;
 const zones=[...(data?.active_zones||[])].sort((a,b)=>Math.abs((a.low+a.high)/2-(current??0))-Math.abs((b.low+b.high)/2-(current??0)));
 const focus=[...zones].sort((a,b)=>({TRIGGERED:0,TESTING:1,CONFIRMED:2,WATCHING:3} as Record<string,number>)[a.status]-
  ({TRIGGERED:0,TESTING:1,CONFIRMED:2,WATCHING:3} as Record<string,number>)[b.status])[0];
 const load=async()=>{if(!slot)return;setError("");
  try{const r=await fetch("/backend/api/demo/"+slot+"/reactions/history?limit=50&cursor="+(cursor||0),{cache:"no-store"});
   if(!r.ok)throw Error();const p=await r.json() as {rows:ReactionEvent[];next_cursor:number|null};
   setHistory(v=>[...v,...p.rows]);setCursor(p.next_cursor);setLoaded(true);
  }catch{setError("Không tải được lịch sử phản ứng.");}};
 return <section className="qt-reaction-card">
  <div className="qt-reaction-heading"><div><small>PHÂN TÍCH NGHIÊN CỨU</small><h4>Live Reaction</h4></div>
   <span>{data?.feed_state==="OBSERVED_REALTIME"?"Observed realtime":"Chờ dữ liệu xác minh"}</span></div>
  <p>{zones.length?zones.length+" vùng đang theo dõi":"Chưa có vùng hoạt động."} Tín hiệu sớm chỉ để phân tích.</p>
  {focus&&<div className="qt-reaction-focus">
   <span className="qt-reaction-status" data-direction={focus.direction} data-state={focus.status}>
    {focus.status==="TRIGGERED"?focus.direction+" EARLY":reactionLabels[focus.status]}</span>
   <b>{METHODS[focus.strategy]||focus.strategy} · {focus.kind}</b>
   <span>{price(focus.low,digits)} – {price(focus.high,digits)}</span>
   <button onClick={()=>onSelect(focus.id)}>Mở Insight</button>
  </div>}
  <details><summary>Danh sách vùng và lịch sử</summary>
   <div className="qt-reaction-list">{zones.map(z=><button key={z.id} onClick={()=>onSelect(z.id)}>
    <b>{METHODS[z.strategy]||z.strategy} · {z.kind}</b><span>{price(z.low,digits)} – {price(z.high,digits)}</span>
    <span>{reactionLabels[z.status]}</span></button>)}</div>
   <button onClick={()=>void load()} disabled={loaded&&cursor===null}>{loaded?"Tải thêm lịch sử":"Tải lịch sử"}</button>
   {error&&<p role="alert">{error}</p>}
   {history.map(e=><button key={e.id} className="qt-reaction-history" onClick={()=>onSelect(e.zone_id)}>
    {date(e.detected_at_msc)} · {e.direction} · {reactionLabels[e.phase]}</button>)}
  </details>
  <dialog ref={dialog} className="qt-reaction-dialog" onCancel={()=>onSelect(null)} onClose={()=>onSelect(null)}>
   <button className="qt-reaction-close" onClick={()=>onSelect(null)}>Đóng</button>
   {chosen?<><small>INSIGHT PHẢN ỨNG</small><h3>{chosen.kind}</h3>
    <p>{METHODS[chosen.strategy]||chosen.strategy} · {chosen.direction} · {reactionLabels[chosen.status]}</p>
    <div className="qt-reaction-metrics">
     <div>Khoảng giá<br/><b>{price(chosen.low,digits)} – {price(chosen.high,digits)}</b></div>
     <div>Giá hiện tại<br/><b>{price(current,digits)}</b></div>
     <div>Vùng được biết<br/><b>{date(chosen.available_from_msc)}</b></div>
     <div>Chạm đầu tiên<br/><b>{date(chosen.first_touch_msc)}</b></div>
     <div>Nến dự kiến đóng<br/><b>{date(close)}</b></div>
     <div>Mức vô hiệu tham chiếu<br/><b>{price(chosen.invalidation_level,digits)}</b></div>
     <div>Quy tắc<br/><b>{chosen.rule_version}</b></div>
    </div>
    <p>{reasons[chosen.reason_code]||chosen.reason_code}</p>
    {chosen.context.provisional===true&&<p>FVG tạm tính từ nến đang chạy. Chờ nến đóng để xác nhận vùng.</p>}
    {chosen.conditions.map(c=><p key={c.id}><b>{c.passed?"✓":"○"} {conditionNames[c.id]||c.id}</b><br/>
     Quan sát {metric(c.observed,digits)} · Ngưỡng {metric(c.threshold,digits)}</p>)}
    {Array.isArray(chosen.context.ratios)&&<p>Fibonacci nghiên cứu · tỷ lệ {chosen.context.ratios.join(" / ")}</p>}
    {Array.isArray(chosen.context.structure)&&chosen.context.structure.length>0&&<details>
     <summary>Bằng chứng cấu trúc</summary>{chosen.context.structure.map((v:unknown,i:number)=>{
      if(!v||typeof v!=="object")return null;
      const e=v as {kind?:string;price?:number;confirmed_at?:string};
      return <p key={i}>{e.kind} · {price(e.price,digits)} · {stamp(e.confirmed_at)}</p>;
     })}</details>}
    <p>{chosen.closed_signal_id?"Đã liên kết tín hiệu chiến lược.":"Chờ xác nhận chiến lược riêng."} Phản ứng không đặt lệnh.</p>
   </>:<p>Vùng không còn trong bộ nhớ. Tải lịch sử để xem chi tiết.</p>}
  </dialog>
 </section>;
}
