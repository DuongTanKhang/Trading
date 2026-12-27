"use client";
import {useEffect,useState} from "react";
import {botApi,botPath} from "./bot-client";
import type {ResearchProfile} from "./bot-types";

type CalendarView={status:string;source:string|null;verified_at_msc:number|null;coverage_end_msc:number|null;
 next_start_msc:number|null;session:{trading_day:string;start_msc:number;end_msc:number;cutoff_msc:number}|null;
 template:{sample_utc_ms:number;clock_verified:boolean;observed_server_offset_ms:number|null}|null;
 provider:string|null;proposal_status:string;reason:string|null;maintenance_conflict:boolean;
 failed_url:string|null;retry_after_msc:number|null;
 sources:{url:string;sha256:string;retrieved_at_msc:number}[];
 source_urls:string[];
 notices:string[];
 coverage:number[][];restrictions:[number,number,string][];
 proposal_id:string|null;approved_revision:number|null;real_read_only:boolean};
type Proposal={proposal_id:string;server:string;symbol:string;fingerprint:string;identity:Record<string,unknown>;
 coverage:number[][];sessions:{trading_day:string;start_msc:number;end_msc:number}[];
 quote_sessions:{trading_day:string;start_msc:number;end_msc:number}[];
 restrictions:[number,number,string][];overrides:{day:string;action:string;wall_seconds:number|null}[];
 sources:{url:string;sha256:string;retrieved_at_msc:number}[];timezone_rule:string;
 uncovered_transition_dates:string[]};
const utc=(n:number|null|undefined)=>n==null?"—":new Date(n).toISOString().replace(".000Z","Z");
const labels:Record<string,string>={
 WAIT_MT5_WEEKLY_TEMPLATE:"Chờ mẫu tuần từ indicator MT5",
 WAIT_NATIVE_CLOCK:"Chờ xác minh đồng hồ máy chủ",
 FETCHING_OFFICIAL_SCHEDULE:"Đang tải lịch chính thức",
 OFFICIAL_SOURCE_UNAVAILABLE:"Không truy cập được nguồn chính thức",
 SOURCE_CONFLICT:"Nguồn hoặc lịch có mâu thuẫn",
 COVERAGE_INCOMPLETE:"Chưa đủ phạm vi ngày",
 PROPOSAL_READY:"Có bản đề xuất để đối chiếu",
 UNSUPPORTED_PROVIDER:"Broker hoặc mã chưa có bộ hỗ trợ",
 VERIFIED_DATED:"Lịch đã xác minh",
 MARKET_CLOSED:"Ngoài phiên giao dịch",
 MAINTENANCE_RESTRICTED:"Khoảng bảo trì chưa chắc chắn",
 REFRESH_REQUIRED:"Cần cập nhật nguồn",
 CALENDAR_REVALIDATION_REQUIRED:"Cần đối chiếu và xác nhận lại"
};
const sourceErrors:Record<string,string>={
 SOURCE_TLS_OR_NETWORK_TIMEOUT:"Kết nối HTTPS tới broker hết thời gian chờ.",
 SOURCE_TIMEOUT:"Nguồn broker phản hồi quá thời gian chờ.",
 SOURCE_TLS_ERROR:"Không thiết lập được kết nối TLS với broker.",
 SOURCE_NETWORK_ERROR:"Không kết nối được tới nguồn broker.",
 HTTP_403:"Máy chủ broker từ chối truy cập (HTTP 403).",
 SOURCE_ACCESS_CHALLENGE:"Trang broker yêu cầu xác minh truy cập."
};
export function CalendarCenter({slot,session,profile,real}:{
 slot:string;session:string;profile?:ResearchProfile|null;real?:boolean;act:(p:string,b:unknown)=>Promise<void>}){
 const [data,setData]=useState<CalendarView|null>(null),[proposal,setProposal]=useState<Proposal|null>(null);
 const [source,setSource]=useState(""),[message,setMessage]=useState(""),[busy,setBusy]=useState(false);
 useEffect(()=>{
  let active=true,sequence=0;
  setData(null);setProposal(null);setSource("");setMessage("");
  const load=async()=>{
   const seq=++sequence;
   try{
    const v=await botApi<CalendarView>(botPath(slot,"/calendar"));
    if(!active||seq!==sequence)return;
    setData(old=>v.proposal_id===old?.proposal_id?v:v);
    setProposal(old=>old?.proposal_id===v.proposal_id?old:null);
   }catch(e){if(active&&seq===sequence){setData(null);setProposal(null);setMessage((e as Error).message);}}
  };
  void load();const timer=setInterval(()=>void load(),5000);
  return()=>{active=false;clearInterval(timer);};
 },[slot,session,profile?.fingerprint]);
 useEffect(()=>{setSource("");},[data?.proposal_id,slot,session]);
 async function refresh(){
  setBusy(true);
  try{const r=await botApi<{queued:boolean}>(botPath(slot,"/calendar/refresh"),{});
   setMessage(r.queued?"Đã yêu cầu đồng bộ nền.":"Đang đồng bộ hoặc đang trong thời gian chờ.");}
  catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 async function review(){
  try{const p=await botApi<Proposal>(botPath(slot,"/calendar/proposal"));
   if(p.proposal_id!==data?.proposal_id)throw Error("Lịch đã đổi. Hãy tải lại.");
   setProposal(p);setSource("");setMessage("");}
  catch(e){setMessage((e as Error).message);}
 }
 async function approve(){
  if(!proposal||proposal.proposal_id!==data?.proposal_id||real)return;
  if(!window.confirm("Bạn đã đối chiếu nguồn và xác nhận lịch áp dụng cho "+proposal.server+" / "+proposal.symbol+"? Bot sẽ cần Arm / Start lại."))return;
  setBusy(true);
  try{await botApi(botPath(slot,"/calendar/approve"),{proposal_id:proposal.proposal_id,
    identity:proposal.identity,confirmation:"APPROVE BROKER CALENDAR"});
   setProposal(null);setMessage("Đã xác nhận lịch. Kiểm tra các điều kiện khác trước khi Arm / Start.");}
  catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 async function showSource(sha:string){
  try{const r=await botApi<{text:string}>(botPath(slot,"/calendar/source/"+sha));setSource(r.text);}
  catch(e){setMessage((e as Error).message);}
 }
 return <section className="qt-bot-box">
  <strong>Calendar Center · {labels[data?.status||""]||data?.status||"Đang tải"}</strong>
  <small>Lịch tuần MT5 · {data?.template?"Đã nhận "+utc(data.template.sample_utc_ms):"Đang chờ indicator"}</small>
  <small>Giờ máy chủ · {data?.template?.clock_verified?"Đã đối chiếu":"Chưa xác minh"}</small>
  <small>Nguồn chính thức · {data?.provider||"Chưa có"} · {labels[data?.proposal_status||""]||data?.proposal_status||"—"}</small>
  {data?.reason&&<small>Lý do · {data.reason}</small>}
  {data?.reason&&sourceErrors[data.reason]&&<small>{sourceErrors[data.reason]}</small>}
  {data?.failed_url&&<small>Nguồn gặp lỗi · <a href={data.failed_url} target="_blank" rel="noreferrer">{data.failed_url}</a></small>}
  {data?.retry_after_msc&&<small>Thử lại sau · {utc(data.retry_after_msc)}</small>}
  {data?.notices?.map(n=><small key={n}>{n==="CURRENT_DATE_NOT_COVERED"?
   "Ngày hiện tại chưa nằm trong các cột ngày được công bố. Lệnh mới vẫn bị chặn.":n}</small>)}
  {data?.sources?.map(d=><small key={d.sha256}><a href={d.url} target="_blank" rel="noreferrer">Nguồn HFM</a>
   {" · "+utc(d.retrieved_at_msc)}</small>)}
  {data?.source_urls?.map(url=><small key={url}><a href={url} target="_blank" rel="noreferrer">{url}</a></small>)}
  {data?.maintenance_conflict&&<small>HFM công bố hai khoảng bảo trì khác nhau. Khoảng chưa chắc chắn được hạn chế.</small>}
  <small>Phiên hiện tại · {utc(data?.session?.start_msc)} – {utc(data?.session?.end_msc)}</small>
  <small>Phiên tiếp theo · {utc(data?.next_start_msc)} · Hết độ phủ {utc(data?.coverage_end_msc)}</small>
  {!!data?.coverage?.length&&<details><summary>Phạm vi đã duyệt và khoảng hạn chế</summary>
   {data.coverage.map(([a,b])=><small key={a}>{utc(a)} – {utc(b)}</small>)}
   {data.restrictions.map(([a,b,r])=><small key={a+":"+b}>{r} · {utc(a)} – {utc(b)}</small>)}
  </details>}
  <small>Phiên bản đã duyệt · {data?.approved_revision??"—"}</small>
  <button disabled={busy} onClick={()=>void refresh()}>Đồng bộ lịch broker</button>
  <button disabled={!data?.proposal_id} onClick={()=>void review()}>Xem và xác nhận lịch</button>
  {proposal&&proposal.proposal_id===data?.proposal_id&&<details open>
   <summary>Đối chiếu {proposal.server} · {proposal.symbol}</summary>
   <small>Phạm vi chỉ gồm các ngày có trong bảng công bố. Cần xác nhận bảng công khai áp dụng cho tài khoản này.</small>
   {proposal.overrides.map(o=><small key={o.day}>{o.day} · {o.action}{o.wall_seconds!=null?" · "+o.wall_seconds+"s giờ bảng":""}</small>)}
   <details><summary>Phiên giao dịch và báo giá UTC</summary>
    <pre style={{whiteSpace:"pre-wrap"}}>{JSON.stringify({coverage:proposal.coverage,trade:proposal.sessions,
      quote:proposal.quote_sessions,restricted:proposal.restrictions,timezone:proposal.timezone_rule},null,2)}</pre>
   </details>
   {proposal.sources.map(d=><div key={d.sha256}>
    <a href={d.url} target="_blank" rel="noreferrer">{d.url}</a>
    <small>{utc(d.retrieved_at_msc)} · SHA256 {d.sha256}</small>
    <button onClick={()=>void showSource(d.sha256)}>Xem văn bản nguồn đã lưu</button>
   </div>)}
   {source&&<pre style={{whiteSpace:"pre-wrap",maxHeight:240,overflow:"auto"}}>{source}</pre>}
   {!real&&!data?.real_read_only&&<button disabled={busy} onClick={()=>void approve()}>Xác nhận áp dụng lịch Demo</button>}
  </details>}
  {message&&<small role="status">{message}</small>}
 </section>;
}
