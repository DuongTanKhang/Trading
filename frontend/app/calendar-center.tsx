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
 source_roles:{role:string;state:string;url:string;urls:string[];reason?:string;origin?:string;failed_url?:string;
  retrieved_at_msc?:number;expires_at_msc?:number;last_modified?:string;checked_at_msc?:number;retry_after_msc?:number}[];
 import_scope:string|null;broker_date:string|null;utc_now_msc:number;
 native_status?:string;server_offset_ms?:number|null;demo_verified?:boolean;symbol_trade_mode?:string|null;
 native_session?:{grade:string;server_day:string;start_msc:number;end_msc:number;remaining_ms:number}|null;
 native_weekly?:Record<string,{weekday:number;from_raw:number;to_raw:number}[]>|null;
 native_permissions?:Record<string,boolean|number|null>;
 regular_research:{day:string;grade:string;reason:string|null;execution_qualified:boolean;
  sessions:{start_msc:number;end_msc:number}[];restrictions:[number,number,string][]}[];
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
const tradeMode:Record<string,string>={"0":"Disabled","1":"Long only","2":"Short only","3":"Close only","4":"Full"};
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
const roleLabels:Record<string,string>={HOLIDAY_SCHEDULE:"Lịch ngoại lệ ngày lễ",
 CRYPTO_HOURS:"Giờ crypto",CONTACT_HOURS:"Giờ giao dịch liên hệ",PRODUCT_SPEC:"Thông số sản phẩm"};
const sourceLabels:Record<string,string>={DIRECT_HTTPS:"Đã tải trực tiếp",CACHE_VALID:"Cache còn hạn",
 NEEDS_IMPORT:"Cần tải hoặc nhập HTML",SOURCE_EXPIRED:"Nguồn hết hạn",SOURCE_CONFLICT:"Nguồn mâu thuẫn",
 PENDING:"Chờ đồng bộ"};
const localDate=(ms:number)=>{const d=new Date(ms);return new Date(ms-d.getTimezoneOffset()*60000).toISOString().slice(0,16);};
const fileBase64=(file:File)=>new Promise<string>((resolve,reject)=>{
 const r=new FileReader();r.onerror=()=>reject(Error("Không đọc được tệp"));
 r.onload=()=>resolve(String(r.result).split(",")[1]);r.readAsDataURL(file);
});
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
 const [importOpen,setImportOpen]=useState(false),[role,setRole]=useState(""),[url,setUrl]=useState("");
 const [file,setFile]=useState<File|null>(null),[captured,setCaptured]=useState(""),[attested,setAttested]=useState(false);
 const [legacyRow,setLegacyRow]=useState<File|null>(null),[legacyDoc,setLegacyDoc]=useState<File|null>(null);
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
 useEffect(()=>{setImportOpen(false);setFile(null);setAttested(false);setRole("");setUrl("");
  setLegacyRow(null);setLegacyDoc(null);},[slot,session,profile?.fingerprint]);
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
 async function importDocument(){
  if(!file||!attested||!data?.import_scope||!role||!url)return;
  const stamp=new Date(captured).getTime();
  if(file.size>2000000||!Number.isFinite(stamp)){setMessage("Chọn HTML tối đa 2 MB và thời điểm đã lưu.");return;}
  setBusy(true);
  try{
   await botApi(botPath(slot,"/calendar/documents/import"),{scope:data.import_scope,role,url,
    captured_at_msc:stamp,html_base64:await fileBase64(file),confirmation:"REVIEWED OFFICIAL BROWSER CAPTURE"});
   setFile(null);setAttested(false);setMessage("Đã lưu nguồn để đối chiếu. Lịch vẫn cần xác nhận riêng.");
  }catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 async function importReviewedCalendar(){
  if(!legacyRow||!legacyDoc||!profile?.fingerprint||real)return;
  if(legacyRow.size>2000000||legacyDoc.size>2000000){setMessage("Tệp tối đa 2 MB.");return;}
  if(!window.confirm("Xác nhận lịch có ngày và tài liệu gốc đã được đối chiếu cho đúng broker và mã?"))return;
  setBusy(true);
  try{
   const row=JSON.parse(await legacyRow.text());
   await botApi(botPath(slot,"/calendar/import"),{fingerprint:profile.fingerprint,row,
    document_base64:await fileBase64(legacyDoc),confirmation:"APPROVE DATED CALENDAR"});
   setLegacyRow(null);setLegacyDoc(null);setMessage("Đã lưu lịch đối chiếu. Cần Arm/Start riêng.");
  }catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 }
 const selectedRole=data?.source_roles?.find(r=>r.role===role);
 return <section className="qt-bot-box">
  <strong>Calendar Center · {labels[data?.status||""]||data?.status||"Đang tải"}</strong>
  <small>Lịch tuần MT5 · {data?.template?"Đã nhận "+utc(data.template.sample_utc_ms):"Đang chờ indicator"}</small>
  <small>Giờ máy chủ · {data?.template?.clock_verified?"Đã đối chiếu":"Chưa xác minh"}</small>
  <div className="qt-bot-box"><strong>Nguồn dữ liệu · MT5 Native</strong>
   <small>Phiên tuần · {data?.native_status||"NATIVE_SESSION_UNVERIFIED"}</small>
   <small>Ngày máy chủ · {data?.broker_date||"—"} · Offset {data?.server_offset_ms!=null?data.server_offset_ms/3600000+"h":"—"}</small>
   <small>Account · {data?.demo_verified?"Demo đã xác minh":"Chỉ đọc / chưa xác minh"} · Trade mode
    {" "}{tradeMode[String(data?.symbol_trade_mode)]||"—"}</small>
   <small>Quyền account · {data?.native_permissions?.account_trade_allowed===true&&data?.native_permissions?.account_trade_expert===true?"Cho phép":"Chưa cho phép / chưa rõ"}
    {" · "}Terminal · {data?.native_permissions?.terminal_trade_allowed===true&&data?.native_permissions?.terminal_tradeapi_disabled!==true?"Cho phép":"Chưa cho phép / chưa rõ"}</small>
   {data?.native_session&&<small>Phiên hiện tại · {utc(data.native_session.start_msc)} – {utc(data.native_session.end_msc)}
    {" · Còn "}{Math.floor(data.native_session.remaining_ms/60000)} phút</small>}
   <small>Phiên tuần quan sát từ MT5 chưa xác minh đầy đủ ngày nghỉ hoặc ngày giao dịch của tài khoản.</small>
   {data?.native_weekly&&<details><summary>Phiên trade / quote từ terminal</summary>
    <pre style={{whiteSpace:"pre-wrap"}}>{JSON.stringify(data.native_weekly,null,2)}</pre></details>}
  </div>
  <small>Nguồn lịch bổ sung · {data?.provider||"Chưa có"}</small>
  <small>Nguồn chính thức · {data?.provider||"Chưa có"} · {labels[data?.proposal_status||""]||data?.proposal_status||"—"}</small>
  {data?.reason&&<small>Lý do · {data.reason}</small>}
  {data?.reason&&sourceErrors[data.reason]&&<small>{sourceErrors[data.reason]}</small>}
  {data?.failed_url&&<small>Nguồn gặp lỗi · <a href={data.failed_url} target="_blank" rel="noreferrer">{data.failed_url}</a></small>}
  {data?.retry_after_msc&&<small>Thử lại sau · {utc(data.retry_after_msc)}</small>}
  <small>Ngày máy chủ · {data?.broker_date||"Chưa xác minh"} · UTC {utc(data?.utc_now_msc)}</small>
  {!!data?.source_roles?.length&&<details open><summary>Nguồn lịch broker</summary>
   {data.source_roles.map(r=><div key={r.role}><strong>{roleLabels[r.role]||r.role}</strong>
    <small>{sourceLabels[r.state]||r.state} {r.reason&&" · "+r.reason}</small>
    {r.origin==="OPERATOR_REVIEWED_BROWSER_CAPTURE"&&<small>HTML do người vận hành đối chiếu</small>}
    <small>Lấy lúc {utc(r.retrieved_at_msc)} · Hết hạn {utc(r.expires_at_msc)}</small>
    {r.last_modified&&<small>Máy chủ sửa lúc · {r.last_modified}</small>}
    {r.checked_at_msc&&<small>Kiểm tra lúc · {utc(r.checked_at_msc)}</small>}
    {r.retry_after_msc&&<small>Thử lại sau · {utc(r.retry_after_msc)}</small>}
    {r.failed_url&&<small>Nguồn lỗi · <a href={r.failed_url} target="_blank" rel="noreferrer">{r.failed_url}</a></small>}
    <a href={r.url} target="_blank" rel="noreferrer">Mở nguồn chính thức HFM</a>
   </div>)}
  </details>}
  {!!data?.regular_research?.length&&<details><summary>Lịch nghiên cứu theo ngày</summary>
   <small>Lịch thường là đề xuất nghiên cứu. Chưa đủ chứng cứ ngoại lệ để giao dịch Demo.</small>
   {data.regular_research.map(d=><small key={d.day}>{d.day} · {d.grade==="REGULAR_SESSION_PROPOSAL"?
    "Giờ thường dự kiến · INCOMPLETE_EXCEPTION_COVERAGE":"Có ngoại lệ công bố"} ·
    {" "}{d.sessions.map(s=>utc(s.start_msc)+" – "+utc(s.end_msc)).join(", ")||"Không có phiên"}</small>)}
  </details>}
  {data?.import_scope&&!real&&<><button onClick={()=>setImportOpen(!importOpen)}>Import tài liệu nguồn</button>
   {importOpen&&<div>
    <small>Mở nguồn chính thức, dùng Save page as HTML trong trình duyệt. Chỉ chọn HTML gốc đã lưu.</small>
    <label>Loại nguồn <select value={role} onChange={e=>{setRole(e.target.value);setUrl(
     data.source_roles.find(r=>r.role===e.target.value)?.urls[0]||"");setAttested(false);}}>
     <option value="">Chọn loại nguồn</option>
     {data.source_roles.map(r=><option key={r.role} value={r.role}>{roleLabels[r.role]||r.role}</option>)}
    </select></label>
    {selectedRole&&<><label>URL nguồn <select value={url} onChange={e=>{setUrl(e.target.value);setAttested(false);}}>
     {selectedRole.urls.map(u=><option key={u} value={u}>{u}</option>)}</select></label>
     <a href={url} target="_blank" rel="noreferrer">Mở nguồn chính thức HFM</a></>}
    <label>Tệp HTML <input type="file" accept=".html,.htm,text/html" onChange={e=>{
     const f=e.target.files?.[0]||null;setFile(f);setCaptured(f?localDate(f.lastModified):"");setAttested(false);}}/></label>
    <label>Thời điểm lưu tại máy <input type="datetime-local" value={captured} onChange={e=>{setCaptured(e.target.value);setAttested(false);}}/></label>
    <label><input type="checkbox" checked={attested} onChange={e=>setAttested(e.target.checked)}/>
     Tôi xác nhận HTML gốc được lưu từ URL đã chọn vào thời điểm trên.</label>
    <button disabled={busy||!file||!role||!url||!attested} onClick={()=>void importDocument()}>Lưu nguồn đã đối chiếu</button>
   </div>}</>}
  {data?.proposal_status==="UNSUPPORTED_PROVIDER"&&!real&&profile?.fingerprint&&
   <details><summary>Nhập lịch đã đối chiếu cho broker chưa có bộ hỗ trợ</summary>
    <small>Dùng khi đã có lịch theo ngày và tài liệu gốc được xác minh cho đúng tài khoản. Nghiên cứu vẫn hoạt động khi chưa có lịch.</small>
    <label>Lịch đã đối chiếu (JSON) <input type="file" accept=".json,application/json"
     onChange={e=>setLegacyRow(e.target.files?.[0]||null)}/></label>
    <label>Tài liệu nguồn <input type="file" onChange={e=>setLegacyDoc(e.target.files?.[0]||null)}/></label>
    <button disabled={busy||!legacyRow||!legacyDoc} onClick={()=>void importReviewedCalendar()}>Xác nhận nhập lịch</button>
   </details>}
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
