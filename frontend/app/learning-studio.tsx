import type {Row} from "./learning-types";
export function LearningStudio({data,act,disabled,baseline}:{data:Row|null;act:(path:string,body:unknown)=>void;disabled:boolean;baseline:string}){
 const proposals=Array.isArray(data?.proposals)?data.proposals as Row[]:[];
 const evaluations=Array.isArray(data?.evaluations)?data.evaluations as Row[]:[];
 return <div className="qt-bot-section"><p>Đề xuất dùng kết quả shadow đã đối chiếu. Phiên bản chỉ đổi sau khi bạn duyệt và lưu cấu hình.</p>
  <button disabled={disabled} onClick={()=>act("/learning/evaluate",{action:"PROPOSE",reference:baseline})}>Đề xuất từ baseline</button>
  {!proposals.length&&<p className="qt-muted">Đang thu thập bằng chứng hoặc chưa đủ mẫu.</p>}
  {proposals.map(p=><section className="qt-bot-box" key={String(p.id)}><strong>{String(p.candidate)}</strong>
   <span>{String(p.hypothesis)} · {String(p.sample_count)} mẫu</span>
   <button disabled={disabled} onClick={()=>act("/learning/evaluate",{action:"EVALUATE",reference:p.id})}>Đánh giá</button>
   <button disabled={disabled} onClick={()=>{if(window.confirm("Quay về baseline ở Shadow?"))act("/learning/rollback",{action:"ROLLBACK",reference:p.id});}}>Rollback</button>
  </section>)}
  {evaluations.map(e=><section className="qt-bot-box" key={String(e.id)}><strong>{String(e.status)} · {String(e.pair_count)} cặp</strong>
   {Array.isArray(e.folds)&&e.folds.map((f,i)=><small key={i}>{String(f.name)} · baseline R {String(f.baseline?.net_expectancy_r??"—")} · challenger R {String(f.challenger?.net_expectancy_r??"—")}</small>)}
   <button disabled={disabled||e.status!=="READY_FOR_REVIEW"} onClick={()=>{if(window.confirm("Duyệt phiên bản này cho demo?"))act("/learning/approve-demo",{action:"APPROVE",reference:e.id});}}>Duyệt cho Demo</button>
  </section>)}
 </div>;
}
