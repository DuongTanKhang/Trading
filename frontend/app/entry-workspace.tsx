import type {BotSnapshot} from "./bot-types";
import {numberText} from "./bot-client";
const observedAt=(ms?:number)=>ms?new Date(ms).toLocaleString():"Chưa có thời điểm";
export function EntryWorkspace({bot,focus}:{bot?:BotSnapshot;focus:(tf:string,time:number)=>void}){
 if(!bot)return <p className="qt-muted">Chưa có dữ liệu scanner đã xác minh.</p>;
 return <div className="qt-bot-section"><p>{bot.mtf_policy==="auto-mtf-2.0"?"Khung tự động":"Bối cảnh "+bot.context_timeframes.join(", ")+" · Setup "+bot.setup_timeframe}
  {bot.zone&&" · "+bot.zone.kind+" "+bot.zone.direction+" "+numberText(bot.zone.low)+" – "+numberText(bot.zone.high)}</p>
  {bot.context_matrix&&<section><strong>Bối cảnh</strong><div className="qt-bot-grid">
   {Object.entries(bot.context_matrix).map(([tf,r])=><div className="qt-bot-box" key={tf}>{tf} · {r.state}
    <small>{r.direction===1?"Tăng":r.direction===-1?"Giảm":"Chờ"} · {r.evidence?.join(", ")}</small>
    {r.known_at_msc!=null&&<small>Biết lúc {observedAt(r.known_at_msc)}</small>}
    {r.method_votes?.map(v=><small key={v.strategy}>{v.strategy} · {v.target===1?"Tăng":v.target===-1?"Giảm":"Chờ"}</small>)}
    {r.bar_time_msc!=null&&<button onClick={()=>focus(tf,r.bar_time_msc!)}>Xem {tf}</button>}</div>)}</div></section>}
  {bot.setup_matrix&&<section><strong>Setup</strong><div className="qt-bot-grid">
   {Object.entries(bot.setup_matrix).map(([tf,r])=><div className="qt-bot-box" key={tf}>{tf} · {r.state}
    <small>{r.count!=null?r.count+" vùng":""}</small>
    {r.zones?.slice(0,3).map(z=><details key={z.id}><summary>{z.kind} · {z.direction} · {z.status}</summary>
      <small>Biết lúc {observedAt(z.known_at_msc)} · {z.evidence.join(", ")}</small></details>)}
    {r.bar_time_msc!=null&&<button onClick={()=>focus(tf,r.bar_time_msc!)}>Xem {tf}</button>}</div>)}</div></section>}
  <strong>Entry</strong><div className="qt-bot-grid">{["M1","M3","M5"].map(tf=>{
   const row=bot.scanner?.find(r=>r.timeframe===tf),c=row?.candidate;
   return <section className="qt-bot-box" key={tf}><strong>{tf} · {row?.state||"WAITING"}</strong>
    <small>{row?.reason||bot.reason}</small>
    {c&&<><span>Entry {numberText(c.reference_price)} · SL {numberText(c.proposed_sl)}</span>
     <small>{c.direction} · Biết lúc {observedAt(c.known_at_msc)} · {c.source_evidence_ids?.join(", ")}</small>
     {bot.plan?.entry_timeframe===tf&&<span>TP dự kiến {numberText(bot.plan.take_profit)}</span>}
     <button onClick={()=>focus(tf,c.entry_bar_msc)}>Xem nến {tf}</button></>}
    {row?.conditions?.map(x=><small key={x.id}>{x.passed?"✓":"○"} {x.id}</small>)}
   </section>;
  })}</div><p className="qt-muted">Entry là kế hoạch nghiên cứu. Chọn khung xem không đổi cấu hình bot.</p></div>;
}
