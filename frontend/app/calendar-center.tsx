"use client";
import {useEffect,useState} from "react";
import {botApi,botPath} from "./bot-client";
import type {ResearchProfile} from "./bot-types";

type CalendarView={status:string;source:string|null;verified_at_msc:number|null;coverage_end_msc:number|null;next_start_msc:number|null;
 session:{trading_day:string;start_msc:number;end_msc:number;cutoff_msc:number}|null;
 template:Record<string,unknown>|null};

export function CalendarCenter({slot,session,profile,real,act}:{slot:string;session:string;
 profile?:ResearchProfile|null;real?:boolean;act:(p:string,b:unknown)=>Promise<void>}){
 const [data,setData]=useState<CalendarView|null>(null),[error,setError]=useState("");
 const [schedule,setSchedule]=useState<File|null>(null),[source,setSource]=useState<File|null>(null);
 useEffect(()=>{
  let active=true;
  const load=()=>botApi<CalendarView>(botPath(slot,"/calendar")).then(v=>{if(active){setData(v);setError("");}})
   .catch(e=>{if(active){setData(null);setError(e.message);}});
  setData(null);void load();const timer=setInterval(()=>void load(),5000);
  return()=>{active=false;clearInterval(timer);};
 },[slot,session]);
 const utc=(n:number|null|undefined)=>n==null?"—":new Date(n).toISOString();
 async function importReviewed(){
  if(!schedule||!source||!profile?.fingerprint)return;
  if(schedule.size>1000000||source.size>2000000){setError("Tệp quá lớn.");return;}
  try{
   const row=JSON.parse(await schedule.text());
   if(row.symbol&&row.symbol!==profile.symbol)throw Error("Sai mã broker.");
   const bytes=new Uint8Array(await source.arrayBuffer());
   let binary="";for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
   if(window.prompt("Chỉ xác nhận khi đã đối chiếu tài liệu broker cho đúng server, mã và ngày. Nhập APPROVE DATED CALENDAR")!=="APPROVE DATED CALENDAR")return;
   await act("/calendar/import",{fingerprint:profile.fingerprint,row,document_base64:btoa(binary),
    confirmation:"APPROVE DATED CALENDAR"});
   setSchedule(null);setSource(null);
  }catch(e){setError((e as Error).message);}
 }
 return <section className="qt-bot-box">
  <strong>Calendar Center · {data?.status||"Chưa xác minh"}</strong>
  <small>Nguồn · {data?.source||"Chưa có lịch theo ngày đã đối chiếu"}</small>
  <small>Xác minh lúc · {utc(data?.verified_at_msc)}</small>
  <small>Ngày giao dịch · {data?.session?.trading_day||"—"} · UTC {utc(data?.session?.start_msc)} – {utc(data?.session?.end_msc)}</small>
  <small>Cutoff · {utc(data?.session?.cutoff_msc)} · Phiên tiếp theo {utc(data?.next_start_msc)}</small>
  <small>Hết độ phủ · {utc(data?.coverage_end_msc)}</small>
  <button onClick={()=>void act("/research-check",{})}>Kiểm tra lịch từ MT5</button>
  {data?.template?.kind==="WEEKLY_TEMPLATE_ONLY"&&<details><summary>Mẫu tuần MT5 · chưa xác minh ngày</summary>
   <pre style={{whiteSpace:"pre-wrap"}}>{JSON.stringify(data.template,null,2)}</pre></details>}
  {!data?.template?.kind&&<small>Chưa có mẫu tuần từ indicator MT5. Mẫu tuần không xác minh ngày nghỉ hoặc DST.</small>}
  {!real&&<details><summary>Import lịch theo ngày đã đối chiếu</summary>
   <label>JSON lịch <input type="file" accept=".json,application/json" onChange={e=>setSchedule(e.target.files?.[0]||null)}/></label>
   <label>Tài liệu nguồn broker <input type="file" onChange={e=>setSource(e.target.files?.[0]||null)}/></label>
   <button disabled={!schedule||!source||!profile?.fingerprint} onClick={()=>void importReviewed()}>Xác nhận và import</button>
  </details>}
  {error&&<small role="status">{error}</small>}
 </section>;
}
