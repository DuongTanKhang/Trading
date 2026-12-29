import {useEffect,useState} from "react";
import {botApi} from "./bot-client";

type ReplayRow={method:string;style:string;entry_variant?:string;data_quality?:string;metrics:{count:number;net_expectancy_r?:number;drawdown_r?:number};
 skip_reasons:Record<string,number>;open_at_end:boolean};
type ReplaySummary={id:string;symbol:string;created_at_msc:number};
export function StyleReplay(){
 const [file,setFile]=useState<File|null>(null),[busy,setBusy]=useState(false);
 const [message,setMessage]=useState(""),[rows,setRows]=useState<ReplayRow[]>([]);
 const [variants,setVariants]=useState(false);
 const [history,setHistory]=useState<ReplaySummary[]>([]);
 async function refreshHistory(){setHistory(await botApi<ReplaySummary[]>("/api/research/styles/replays"));}
 useEffect(()=>{void refreshHistory().catch(()=>{});},[]);
 async function openReport(id:string){
  if(!id)return;
  setBusy(true);setMessage("");
  try{const report=await botApi<{results:ReplayRow[]}>("/api/research/styles/replays/"+id);setRows(report.results);}
  catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 async function run(){
  if(!file)return;
  setBusy(true);setMessage("");setRows([]);
  try{
   if(file.size>10*1024*1024)throw Error("Tệp tối đa 10 MB.");
   const payload=JSON.parse(await file.text());
   const result=await botApi<ReplayRow[]>("/api/research/styles/replay",{...payload,compare_entry_variants:variants});
   setRows(result);setMessage("Đã lưu kết quả nghiên cứu.");await refreshHistory();
  }catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 return <section className="qt-bot-box"><strong>Replay chiến lược</strong>
  <small>Chọn gói JSON gồm dataset Bid có khai báo timeframe, quote quan sát, lịch phiên và giả định chi phí. Xem docs/MULTI_STYLE_TRADING.md.</small>
  <input type="file" accept=".json,application/json" onChange={e=>setFile(e.target.files?.[0]||null)}/>
  <label><input type="checkbox" checked={variants} onChange={e=>setVariants(e.target.checked)}/>
   So sánh baseline và các biến thể entry nghiên cứu</label>
  <button disabled={!file||busy} onClick={()=>void run()}>{busy?"Đang replay…":"Chạy replay nghiên cứu"}</button>
  {!!history.length&&<label>Kết quả đã lưu<select disabled={busy} defaultValue="" onChange={e=>void openReport(e.target.value)}>
   <option value="">Chọn báo cáo</option>{history.map(r=><option key={r.id} value={r.id}>{r.symbol} · {new Date(r.created_at_msc).toLocaleString()}</option>)}
  </select></label>}
  {message&&<small role="status">{message}</small>}
  {rows.map(r=><div key={r.method+":"+r.style+":"+r.entry_variant}><strong>{r.method} · {r.style} · {r.entry_variant||"BASELINE"}</strong>
   <small>{r.metrics.count} lệnh · Expectancy R {r.metrics.net_expectancy_r??"—"} · DD R {r.metrics.drawdown_r??"—"} · {r.data_quality||"UNKNOWN"}</small>
   {r.open_at_end&&<small>Còn vị thế mô phỏng ở cuối dữ liệu.</small>}
   <small>{Object.entries(r.skip_reasons).map(([k,v])=>k+" "+v).join(" · ")}</small>
  </div>)}
 </section>;
}
