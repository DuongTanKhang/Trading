"use client";
import {useCallback,useEffect,useRef,useState} from "react";

type AccountMode="DEMO"|"REAL_READ_ONLY";
type Profile={id:string;account_mode:AccountMode;label:string;masked_login:string;server:string;terminal_id:string;terminal_label:string;
 symbol:string;timeframe:string;assigned_slot:string|null;terminal_in_use_slot:string|null;connection_state:string;archived:boolean};
type Accounts={profiles:Profile[];terminals:{id:string;label:string}[]};
type Switch={request_id:string;profile_id:string;generation:number;phase:string;reason?:string;failed_phase?:string;
 error_code?:string;worker_reason?:string;message?:string;runtime?:{connection_state?:string;worker_reason?:string;market_data_verified:boolean}};
type SlotAccount={current:Profile;generation:number;switch:Switch|null};
type History={label:string;snapshot:{updated_at:number;rows:Record<string,unknown>[]} | null;strategy_events:Record<string,unknown>[]};

async function request<T>(path:string,body?:unknown):Promise<T>{
 const r=await fetch("/backend/api/demo/"+path,{cache:"no-store",...(body===undefined?{}:{
  method:"POST",headers:{"Content-Type":"application/json","X-Studio-Control":"local-demo"},body:JSON.stringify(body)})});
 const d=await r.json();
 if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"Account request failed");
 return d as T;
}
const final=new Set(["APPLIED","REJECTED","LOGIN_REQUIRED"]);
const frames=["M1","M5","M15","M30","H1","H4","D1"];
export default function AccountManager({slot}:{slot:string}){
 const [open,setOpen]=useState(false),[tab,setTab]=useState<"accounts"|"add"|"edit"|"manage"|"history">("accounts");
 const [data,setData]=useState<Accounts>({profiles:[],terminals:[]});
 const [current,setCurrent]=useState<SlotAccount|null>(null),[selected,setSelected]=useState("");
 const [message,setMessage]=useState(""),[busy,setBusy]=useState(false),[history,setHistory]=useState<History|null>(null);
 const [editingId,setEditingId]=useState("");
 const [form,setForm]=useState({label:"",login:"",server:"",terminal_id:"",symbol:"",timeframe:"M15",account_mode:"DEMO" as AccountMode});
 const dialog=useRef<HTMLDialogElement>(null);
 const refresh=useCallback(async()=>{
  const [a,s]=await Promise.all([request<Accounts>("accounts"),request<SlotAccount>(slot+"/account")]);
  setData(a);setCurrent(s);setSelected(v=>v||s.current.id);
 },[slot]);
 useEffect(()=>{
  if(!open)return;
  const el=dialog.current;el?.showModal();
  let alive=true;
  const load=()=>void refresh().catch(e=>{if(alive)setMessage((e as Error).message);});
  load();const timer=setInterval(load,2000);
  return()=>{alive=false;clearInterval(timer);el?.close();};
 },[open,refresh]);
 const action=async(fn:()=>Promise<void>)=>{
  setBusy(true);setMessage("");
  try{await fn();await refresh();}catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
 };
 const pending=!!current?.switch&&!final.has(current.switch.phase);
 const pick=data.profiles.find(p=>p.id===selected);
 const canUse=!!pick&&!pick.archived&&(!pick.assigned_slot||pick.assigned_slot===slot)&&
  (!pick.terminal_in_use_slot||pick.terminal_in_use_slot===slot);
 const switchTo=()=>action(async()=>{
  if(!current||!canUse)return;
  await request(slot+"/account-switch",{profile_id:selected,expected_generation:current.generation});
  window.dispatchEvent(new CustomEvent("studio-account-switch",{detail:{slot}}));
  setMessage("");
 });
 const openMt=()=>action(async()=>{
  if(!pick)return;
  const r=await request<{request_id:string}>("accounts/"+pick.id+"/open-terminal",{});
  let phase="REQUESTED";
  for(let i=0;i<15&&phase==="REQUESTED";i++){
   await new Promise(resolve=>setTimeout(resolve,1000));
   phase=(await request<{phase:string}>("accounts/open-requests/"+r.request_id)).phase;
  }
  setMessage(phase==="OPENED"||phase==="ALREADY_RUNNING"
   ?(pick.account_mode==="REAL_READ_ONLY"?"Log in directly in MT5 using the Investor Password, then verify in Studio.":
      "Open the registered MT5 window, log in directly and save the password there. Then verify in Studio.")
   :"MT5 could not be opened · "+phase);
 });
 const add=()=>action(async()=>{
  const login=Number(form.login);
  if(!/^\d+$/.test(form.login)||!Number.isSafeInteger(login)||login<=0)throw Error("Enter a valid numeric login ID.");
  const p=await request<Profile>("accounts",{...form,login});
  setSelected(p.id);setTab("accounts");setForm({label:"",login:"",server:"",terminal_id:"",symbol:"",timeframe:"M15",account_mode:"DEMO" as AccountMode});
  setMessage("Profile saved. Open MT5 for the first login, then Verify & Connect.");
 });
 const beginEdit=()=>{
  if(!pick||pick.archived)return;
  setEditingId(pick.id);setForm({label:pick.label,login:"",server:pick.server,terminal_id:pick.terminal_id,
   symbol:pick.symbol,timeframe:pick.timeframe,account_mode:pick.account_mode});
  setMessage("");setTab("edit");
 };
 const saveEdit=()=>action(async()=>{
  const login=form.login?Number(form.login):null;
  if(form.login&&(!/^\d+$/.test(form.login)||!Number.isSafeInteger(login)||Number(login)<=0))throw Error("Enter a valid numeric login ID.");
  const {label,server,terminal_id,symbol,timeframe}=form;
  const p=await request<Profile>("accounts/"+editingId+"/edit",{label,login,server,terminal_id,symbol,timeframe});
  setSelected(p.id);setTab("accounts");setEditingId("");
  setMessage(p.id!==editingId?"Updated profile saved. Select Switch account to verify it in MT5.":"Profile updated. Default settings apply when the worker restarts.");
 });
 const markReal=()=>action(async()=>{
  if(!pick||pick.assigned_slot||pick.archived)return;
  if(!window.confirm("Set this unassigned profile to REAL market data, read-only?"))return;
  await request("accounts/"+pick.id+"/mark-real-read-only",{});
  setMessage("Profile set to REAL market data. Log in using the Investor Password in MT5.");
 });
 const archive=()=>action(async()=>{
  if(!pick)return;
  await request("accounts/"+pick.id+"/archive",{});setSelected(current?.current.id||"");setMessage("Profile archived. Its history is retained.");
 });
 const showHistory=()=>action(async()=>{
  if(!pick)return;
  setHistory(await request<History>("accounts/"+pick.id+"/history"));setTab("history");
 });
 return <>
  <button onClick={()=>{setMessage("");setTab("accounts");setOpen(true);}}>Account</button>
  {open&&<dialog ref={dialog} className="qt-account-dialog" onCancel={()=>setOpen(false)}>
   <div className="qt-dialog-head"><h3>Account Manager · {slot}</h3><button onClick={()=>setOpen(false)}>Close</button></div>
   <p>Current account · {current?.current.label||"Loading"} {current?.current.masked_login} · {current?.current.server}</p>
   <p className="qt-muted">{current?.current.account_mode==="REAL_READ_ONLY"?"REAL MARKET DATA · READ ONLY":"DEMO"} · {current?.current.connection_state.replaceAll("_"," ")||"Checking"}</p>
   <div className="qt-actions">
    <button onClick={()=>setTab("accounts")}>Saved accounts</button>
    <button onClick={()=>{setForm({label:"",login:"",server:"",terminal_id:"",symbol:"",timeframe:"M15",account_mode:"DEMO"});setTab("add");}}>Add account</button>
    <button onClick={()=>setTab("manage")}>Manage accounts</button>
   </div>
   {(tab==="accounts"||tab==="manage"||tab==="history")&&<>
    <label>Account
     <select value={selected} onChange={e=>{setSelected(e.target.value);setHistory(null);}}>
      <option value="">Select profile</option>
      {data.profiles.filter(p=>tab==="manage"||tab==="history"||!p.archived).map(p=><option key={p.id} value={p.id}>
       {p.label} · {p.masked_login} · {p.server} · {p.account_mode==="REAL_READ_ONLY"?"REAL READ ONLY":"DEMO"}{p.archived?" · Archived":p.terminal_in_use_slot&&p.terminal_in_use_slot!==slot?" · In use: "+p.terminal_in_use_slot:""}
      </option>)}
     </select>
    </label>
    {pick&&<p className="qt-muted">{pick.terminal_label} · {pick.symbol} {pick.timeframe} · {pick.connection_state.replaceAll("_"," ")}</p>}
   </>}
   {tab==="accounts"&&<div className="qt-actions">
    <button disabled={busy||pending||!canUse} onClick={()=>void switchTo()}>{selected===current?.current.id?"Verify & Connect":"Switch account"}</button>
    <button disabled={busy||pending||!pick||pick.archived} onClick={()=>void openMt()}>Open MT5</button>
   </div>}
   {tab==="manage"&&<div className="qt-actions">
    <button disabled={busy||!pick||pick.archived} onClick={beginEdit}>Edit account</button>
    {pick?.account_mode==="DEMO"&&<button disabled={busy||!!pick.assigned_slot||pick.archived} onClick={()=>void markReal()}>Set REAL read-only</button>}
    <button disabled={busy||!pick||!!pick.assigned_slot||pick.archived} onClick={()=>void archive()}>Archive profile</button>
    <button disabled={busy||!pick} onClick={()=>void showHistory()}>View historical data</button>
   </div>}
   {tab==="history"&&<div><p>Historical · {history?.snapshot?new Date(history.snapshot.updated_at*1000).toLocaleString():"No saved snapshot"}</p>
    <pre className="qt-history">{history?.snapshot?.rows.length?JSON.stringify(history.snapshot.rows.slice(-50).reverse(),null,2):"No broker records"}</pre>
    {!!history?.strategy_events.length&&<><p>Historical strategy events</p><pre className="qt-history">{JSON.stringify(history.strategy_events,null,2)}</pre></>}
   </div>}
   {pick?.account_mode==="REAL_READ_ONLY"&&tab==="accounts"&&<p className="qt-muted">Log in to the registered MT5 terminal using the Investor Password. Studio only reads market data. No password is entered here.</p>}
   {current?.switch?.phase==="CONNECTING_NEW_PROFILE"&&pick?.account_mode==="REAL_READ_ONLY"&&pick.terminal_in_use_slot===slot&&
    <p role="status">The old worker has stopped. Log in to the target REAL account in this MT5 using its Investor Password now. Studio will verify automatically.</p>}
   {(tab==="add"||tab==="edit")&&<form onSubmit={e=>{e.preventDefault();void (tab==="edit"?saveEdit():add());}} className="qt-account-form">
    {tab==="add"&&<label>Profile type<select value={form.account_mode} onChange={e=>setForm(v=>({...v,account_mode:e.target.value as AccountMode}))}>
     <option value="DEMO">DEMO — Demo trading &amp; research</option>
     <option value="REAL_READ_ONLY">REAL MARKET DATA — Read-only charts &amp; analysis</option>
    </select></label>}
    {tab==="edit"&&<p className="qt-muted">Leave login blank to keep it. Changing the login or server creates a new profile and preserves the old history.</p>}
    {form.account_mode==="REAL_READ_ONLY"&&<p className="qt-muted">Use the Investor Password in MT5 directly before Verify &amp; Connect.</p>}
    {(["label","login","server","symbol"] as const).map(k=><label key={k}>{({label:"Account label",login:"Numeric login ID",server:"Exact server name",symbol:"Default broker symbol"})[k]}
     <input required={tab!=="edit"||k!=="login"} placeholder={tab==="edit"&&k==="login"?"Keep existing login":undefined} maxLength={k==="login"?15:k==="label"?80:128} inputMode={k==="login"?"numeric":undefined} value={form[k]}
      onChange={e=>setForm(v=>({...v,[k]:e.target.value}))}/></label>)}
    <label>Registered terminal<select required value={form.terminal_id} onChange={e=>setForm(v=>({...v,terminal_id:e.target.value}))}>
     <option value="">Select terminal</option>{data.terminals.map(t=><option key={t.id} value={t.id}>{t.label}</option>)}
    </select></label>
    <label>Default timeframe<select value={form.timeframe} onChange={e=>setForm(v=>({...v,timeframe:e.target.value}))}>{frames.map(f=><option key={f}>{f}</option>)}</select></label>
    <p className="qt-muted">Register a portable terminal using Register MT5 in the Windows Launcher. Enter passwords only in MT5.</p>
    <button disabled={busy||!data.terminals.length} type="submit">{tab==="edit"?"Save changes":"Save profile"}</button>
    {tab==="edit"&&<button type="button" onClick={()=>setTab("manage")}>Cancel</button>}
   </form>}
   {current?.switch&&<div role="status">
    <p>Switch · {current.switch.phase.replaceAll("_"," ")}</p>
    {current.switch.runtime&&!final.has(current.switch.phase)&&<p className="qt-muted">
     {current.switch.runtime.connection_state?.replaceAll("_"," ")} · {current.switch.runtime.worker_reason?.replaceAll("_"," ")}
    </p>}
    {current.switch.message?<p>{current.switch.message} {current.switch.failed_phase&&"("+current.switch.failed_phase.replaceAll("_"," ")+")"}</p>
     :current.switch.reason&&<p>{current.switch.reason.replaceAll("_"," ")}</p>}
   </div>}
   {message&&<p role="status">{message}</p>}
  </dialog>}
 </>;
}
