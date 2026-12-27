import type {BotSnapshot} from "./bot-types";
import {numberText} from "./bot-client";
export function EntryWorkspace({bot,focus}:{bot?:BotSnapshot;focus:(tf:string,time:number)=>void}){
 if(!bot)return <p className="qt-muted">Chưa có dữ liệu scanner đã xác minh.</p>;
 return <div className="qt-bot-section"><p>Bối cảnh {bot.context_timeframes.join(", ")} · Setup {bot.setup_timeframe}
  {bot.zone&&" · "+bot.zone.kind+" "+bot.zone.direction+" "+numberText(bot.zone.low)+" – "+numberText(bot.zone.high)}</p>
  <div className="qt-bot-grid">{["M1","M3","M5"].map(tf=>{
   const row=bot.scanner?.find(r=>r.timeframe===tf),c=row?.candidate;
   return <section className="qt-bot-box" key={tf}><strong>{tf} · {row?.state||"WAITING"}</strong>
    <small>{row?.reason||bot.reason}</small>
    {c&&<><span>Entry {numberText(c.reference_price)} · SL {numberText(c.proposed_sl)}</span>
     {bot.plan?.entry_timeframe===tf&&<span>TP dự kiến {numberText(bot.plan.take_profit)}</span>}
     <button onClick={()=>focus(tf,c.entry_bar_msc)}>Xem nến {tf}</button></>}
    {row?.conditions?.map(x=><small key={x.id}>{x.passed?"✓":"○"} {x.id}</small>)}
   </section>;
  })}</div><p className="qt-muted">Entry là kế hoạch nghiên cứu. Chọn khung xem không đổi cấu hình bot.</p></div>;
}
