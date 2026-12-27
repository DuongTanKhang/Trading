import type {RecordPage} from "./bot-types";
import {numberText} from "./bot-client";
export function TradeReview({page}:{page:RecordPage|null}){
 if(!page)return <p className="qt-muted">Đang tải nhật ký.</p>;
 if(!page.rows.length)return <p className="qt-muted">Chưa có giao dịch đã đối chiếu hoặc kết quả shadow.</p>;
 return <div className="qt-bot-grid">{page.rows.map(r=><article className="qt-bot-box" key={String(r.id)}>
  <strong>{String(r.mode||"Review")} · {String(r.exit_reason||r.state||"")}</strong>
  <span>Net P&amp;L {numberText(r.net_pnl)} · R {numberText(r.realized_r)}</span>
  <small>Dữ liệu {String(r.data_quality||"UNKNOWN")} · {String(r.entry_timeframe||"")}</small>
  {Array.isArray(r.findings)&&r.findings.map((f,i)=><p key={i}>{String(f.explanation||f.code)}</p>)}
  {Array.isArray(r.lessons)&&<small>{r.lessons.map(String).join(" ")}</small>}
 </article>)}</div>;
}
