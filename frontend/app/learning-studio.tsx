import type {Row} from "./learning-types";
const findingLabels:Record<string,string>={STRUCTURE_INVALIDATED:"Cấu trúc bị phá đã được quan sát",
 ENTRY_PRICE_DRIFT:"Giá khớp lệch ngưỡng",SPREAD_EXPANSION_OBSERVED:"Spread tăng đã được quan sát"};
const findingText=(code:string)=>findingLabels[code]||code;
export function LearningStudio({data,act,disabled,baseline,style,real}:{data:Row|null;act:(path:string,body:unknown)=>void;
 disabled:boolean;baseline:string;style?:string;real:boolean}){
 const proposals=Array.isArray(data?.proposals)?data.proposals as Row[]:[];
 const evaluations=Array.isArray(data?.evaluations)?data.evaluations as Row[]:[];
 const styleEvaluations=Array.isArray(data?.style_evaluations)?data.style_evaluations as Row[]:[];
 const styleConfigs=Array.isArray(data?.style_configs)?data.style_configs as Row[]:[];
 const insights=data?.style_insights;
 const demo=data?.demo_learning;
 if(style)return <div className="qt-bot-section"><strong>Learning · {style}</strong>
  <section className="qt-bot-box"><strong>Học từ lệnh DEMO đã đối soát · tự động</strong>
   <small>{String(demo?.count??0)} lệnh của bot đã đóng. Ghi chú và thống kê cập nhật khi có kết quả.</small>
   <small>Đường giá chỉ được quan sát một phần. Mẫu lặp là gợi ý xem xét, chưa chứng minh nguyên nhân. Quy tắc và risk không tự thay đổi.</small>
   {Array.isArray(demo?.cohorts)&&demo.cohorts.filter((c:Row)=>c.style===style).map((c:Row,i:number)=><div key={i}>
     <strong>{String(c.style)} · {String(c.scalp_variant||"LEGACY")} · {String(c.count)} lệnh · R trung bình {c.mean_r==null?"—":Number(c.mean_r).toFixed(2)}</strong>
     {c.confirmation&&<small>{String(c.confirmation)}</small>}
    <small>{String(c.cost_basis)} · {String(c.quality)} · {String(c.wins)} thắng / {String(c.losses)} thua</small>
    {Array.isArray(c.observations)&&c.observations.map((o:Row)=><small key={String(o.code)}>
     {findingText(String(o.code))} · {String(o.count)} lần{o.review_suggested?" · nên xem lại":""}
     {o.mean_r_observed!=null&&<> · R TB khi có {Number(o.mean_r_observed).toFixed(2)} ({String(o.r_samples_observed)} mẫu)</>}
     {o.mean_r_other!=null&&<> · khi chưa quan sát {Number(o.mean_r_other).toFixed(2)} ({String(o.r_samples_other)} mẫu)</>}
    </small>)}
   </div>)}
   {Array.isArray(demo?.recent)&&demo.recent.some((n:Row)=>n.style===style)&&<details><summary>Ghi chú từng lệnh gần đây</summary>
    {demo.recent.filter((n:Row)=>n.style===style).map((n:Row)=><div key={String(n.id)}>
     <small>{n.closed_at?new Date(Number(n.closed_at)).toLocaleString():"—"} · {String(n.exit_reason)} · R {String(n.realized_r??"—")}</small>
     <small>{Array.isArray(n.findings)&&n.findings.length?n.findings.map((f:Row)=>findingText(String(f.code))).join(" · "):"Chưa có dấu hiệu cụ thể"}</small>
    </div>)}</details>}
  </section>
  <p>Đánh giá dùng mẫu Shadow cùng cấu hình, chia theo thời gian và kiểm tra replay. Duyệt không tự khởi động bot.</p>
  {Array.isArray(insights?.cohorts)&&insights.cohorts.map((c:Row,i:number)=><section className="qt-bot-box" key={i}>
   <strong>{String(c.style)} · {String(c.scalp_variant||"LEGACY")} · {String(c.mode)} · {String(c.quality)}</strong>
    {c.confirmation&&<small>{String(c.confirmation)}</small>}
   <small>{String(c.cost_basis)} · {String(c.metrics?.count??0)} mẫu · Expectancy R {String(c.metrics?.net_expectancy_r??"—")}</small>
   <small>Thoát lệnh {JSON.stringify(c.metrics?.exit_reasons||{})}</small>
  </section>)}
  <button disabled={disabled} onClick={()=>act("/styles/evaluate",{})}>Đánh giá phong cách đã lưu</button>
  {!styleEvaluations.length&&<small>Chưa có báo cáo.</small>}
  {styleEvaluations.map(e=><section className="qt-bot-box" key={String(e.id)}>
   <strong>{String(e.style)} · {String(e.status)} · {String(e.count)} mẫu</strong>
   <small>{String(e.cost_basis)} · Replay {e.causal_replay_passed?"PASS":"Chưa đạt"}</small>
   {Array.isArray(e.folds)&&e.folds.map((f,i)=><small key={i}>{String(f.name)} · Expectancy R {String(f.metrics?.net_expectancy_r??"—")}</small>)}
   <button disabled={disabled||real||e.status!=="READY_FOR_REVIEW"} onClick={()=>{
    if(window.confirm("Duyệt phong cách này cho DEMO?"))act("/styles/approve-demo",{action:"APPROVE STYLE DEMO",reference:e.id});
   }}>Duyệt cho Demo</button>
  </section>)}
  <details><summary>Khôi phục cấu hình</summary>{styleConfigs.map(c=><button key={String(c.id)} disabled={disabled}
   onClick={()=>{if(window.confirm("Khôi phục cấu hình ở chế độ Observe?"))act("/styles/rollback",
    {action:"ROLLBACK STYLE",reference:c.id});}}>Revision {String(c.revision)} · {String(c.active_style)}</button>)}</details>
 </div>;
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
