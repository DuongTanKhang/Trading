"use client";
import {useEffect,useRef,useState} from "react";

type Condition={id:string;label:string;status:string;required_for_signal:boolean;observed:Record<string,unknown>;
 threshold:Record<string,unknown>;evidence_event_ids:string[];confirmed_bar_time:string};
type Evidence={id:string;time:string;confirmed_at?:string|null;occurred_at?:string|null;kind:string;price:number;detail:string;
 direction:number;zone_low?:number|null;zone_high?:number|null};
export type Level={label:string;low:number;high?:number|null;confirmed_bar_time?:string|null};
type Decision={summary:string;setup_stage:string;conditions:Condition[];evidence:Evidence[];levels:Level[];
 votes?:{strategy:string;target:number;decision:Decision}[];pivots?:{kind:number;price:number;occurred_at:string;confirmed_bar_time:string;confirmed_at?:string|null}[];
 trigger?:string|null;termination?:string|null};
type Insight=Decision&{methodology:string;missing_conditions:string[];caveats:string[];params:Record<string,number>;
 current_conditions?:Condition[];current_summary?:string};
type Signal={id:string|null;direction:"BUY"|"SELL"|"WAIT";target:number;lifecycle:string;confirmed_bar_time:string|null;
 confirmed_at:string|null;reference_price:number|null;trigger:string|null;ended_bar_time?:string|null;invalidation_reason?:string|null};
export type SignalSnapshot={slot:string;strategy:string;strategy_version:string;symbol:string;timeframe:string;
 analysis_id:string|null;bar_time:string|null;signal:Signal;insight:Insight;market_bias?:string;freshness?:string;
 execution?:{mode:string;entry_allowed:boolean;blocked_reason?:string|null};stream_id?:string;stream_epoch?:number;
 generation?:number;unavailable?:boolean;origin?:string};
export type Highlight={barTime:string;levels:Level[]};

async function get<T>(path:string):Promise<T>{
 const r=await fetch("/backend/api/demo/"+path,{cache:"no-store"});
 if(!r.ok)throw Error("Signal history unavailable");
 return r.json() as Promise<T>;
}
function stamp(v?:string|null){return v?new Date(v).toLocaleString("en-GB",{timeZone:"UTC"})+" UTC":"Unavailable";}
function Details({decision}:{decision:Decision}){
 return <>
  <h4>Conditions</h4>
  {decision.conditions.length?decision.conditions.map(c=><div className="si-condition" key={c.id+"-"+c.confirmed_bar_time}>
   <span className={"si-status "+c.status.toLowerCase()}>{c.status}</span> {c.label}
   <small>{c.required_for_signal?"Required":"Context"} · {JSON.stringify(c.observed)} {Object.keys(c.threshold).length? " · Threshold "+JSON.stringify(c.threshold):""}</small>
  </div>):<p className="qt-muted">No evaluated conditions available.</p>}
  {!!decision.evidence.length&&<><h4>Evidence timeline</h4>{[...decision.evidence].sort((a,b)=>a.time.localeCompare(b.time)).map(e=>
   <div className="si-condition" key={e.id}><b>{e.kind}</b> · {e.price}<small>{e.confirmed_at?"Confirmed "+stamp(e.confirmed_at):"Confirming bar "+stamp(e.time)}{e.occurred_at?" · Occurred "+stamp(e.occurred_at):""}</small><small>{e.detail}</small></div>)}</>}
  {!!decision.levels.length&&<><h4>Observed levels</h4>{decision.levels.map((l,i)=><div key={i}>{l.label} · {l.low}{l.high!=null?" – "+l.high:""}</div>)}</>}
  {!!decision.pivots?.length&&<><h4>Confirmed pivots</h4>{decision.pivots.map((p,i)=><div key={i}>
   {p.kind>0?"High":"Low"} {p.price}<small>Occurred {stamp(p.occurred_at)} · {p.confirmed_at?"Confirmed "+stamp(p.confirmed_at):"Confirming bar "+stamp(p.confirmed_bar_time)}</small></div>)}</>}
  {!!decision.votes?.length&&<><h4>Hybrid votes</h4>{decision.votes.map(v=><details key={v.strategy}>
   <summary>{v.strategy} · {v.target===1?"BUY":v.target===-1?"SELL":"WAIT"}</summary>
   <p>{v.decision.summary}</p><Details decision={v.decision}/></details>)}</>}
 </>;
}
export default function SignalCard({slot,data,onHighlight}:{slot:string;data?:SignalSnapshot;onHighlight:(h:Highlight)=>void}){
 const [open,setOpen]=useState(false),[history,setHistory]=useState<SignalSnapshot[]>([]);
 const [cursor,setCursor]=useState<number|null>(null),[selected,setSelected]=useState<SignalSnapshot|null>(null);
 const [historyState,setHistoryState]=useState<"hidden"|"loading"|"ready"|"error">("hidden");
 const [error,setError]=useState("");const dialog=useRef<HTMLDialogElement>(null);
 const scope=useRef("");const scopeKey=[data?.stream_id,data?.stream_epoch,data?.generation,data?.symbol,data?.timeframe].join("|");
 scope.current=scopeKey;
 useEffect(()=>{if(open)dialog.current?.showModal();return()=>dialog.current?.close();},[open]);
 useEffect(()=>{setSelected(null);setHistory([]);setCursor(null);setError("");setHistoryState("hidden");},[open,scopeKey]);
 const load=async(offset=0)=>{
  if(!data)return;
  const requestScope=scopeKey;
  setHistoryState("loading");
  try{
   const q=new URLSearchParams({symbol:data.symbol,timeframe:data.timeframe,cursor:String(offset),limit:"20"});
   const r=await get<{rows:SignalSnapshot[];next_cursor:number|null}>(slot+"/signals?"+q);
   if(scope.current!==requestScope)return;
   setHistory(v=>offset?[...v,...r.rows]:r.rows);setCursor(r.next_cursor);setError("");setHistoryState("ready");
  }catch(e){if(scope.current===requestScope){setError((e as Error).message);setHistoryState("error");}}
 };
 const current=selected||data,signal=data?.signal;
 const direction=signal?.direction||"WAIT";
 const highlight=()=>{
  if(current?.signal.confirmed_bar_time){onHighlight({barTime:current.signal.confirmed_bar_time,levels:current.insight.levels});setOpen(false);}
 };
 return <div className={"si-card "+direction.toLowerCase()}>
  <div><b>{direction}</b> <span className="si-badge">{signal?.lifecycle||"NONE"}</span>
   <small>{data?.freshness==="LAST_KNOWN"?"Last known · stale feed":signal?.confirmed_at?"Confirmed "+stamp(signal.confirmed_at):"Closed-bar analysis"}</small>
   <small>{signal?.trigger||data?.insight.setup_stage||"Waiting for analysis"}</small></div>
  <button onClick={()=>setOpen(true)}>Insight ↗</button>
  {open&&<dialog ref={dialog} className="si-dialog" onCancel={()=>setOpen(false)}>
   <header><h3>{slot} · Signal Insight</h3><button onClick={()=>setOpen(false)}>Close</button></header>
   {current?<><p className="qt-muted">{current.symbol} · {current.timeframe} · v{current.strategy_version} · {selected?(current.origin==="HISTORICAL_RECONSTRUCTION"?"Historical · reconstructed":"Historical"):current.freshness||"Last known"}</p>
    <p><b>{current.signal.direction} · {current.signal.lifecycle}</b> · Bias {current.market_bias||"—"}</p>
    <p>{current.insight.summary}</p><p>{current.insight.methodology}</p>
    <p className="qt-muted">Confirmed {stamp(current.signal.confirmed_at)} · Reference {current.signal.reference_price??"—"}</p>
    {!selected&&<p>Execution · {current.execution?.mode||"READ_ONLY"} {current.execution?.blocked_reason?" · "+current.execution.blocked_reason:""}</p>}
    {current.signal.invalidation_reason&&<p>{current.signal.invalidation_reason}</p>}
    <button disabled={!current.signal.confirmed_bar_time} onClick={highlight}>Highlight on chart</button>
    <small>Historical bars outside the current chart window cannot be highlighted.</small>
    <Details decision={current.insight}/>
    {!!current.insight.current_conditions?.length&&<details><summary>Latest closed-bar checks</summary>
     <p>{current.insight.current_summary}</p><Details decision={{...current.insight,conditions:current.insight.current_conditions,evidence:[],levels:[],votes:[]}}/></details>}
    <h4>Parameters</h4><p>{Object.entries(current.insight.params).map(([k,v])=>k+" "+v).join(" · ")||"Unavailable"}</p>
    <h4>Limitations</h4>{current.insight.caveats.map(c=><p className="qt-muted" key={c}>{c}</p>)}
   </>:<p>Waiting for verified closed-bar analysis.</p>}
   <hr/><button onClick={()=>{setSelected(null);void load();}}>Signal history</button>
   {selected&&<button onClick={()=>setSelected(null)}>Current insight</button>}
   {historyState!=="hidden"&&<div className="si-history-list">
    {historyState==="loading"&&<p>Loading signal history…</p>}
    {historyState==="ready"&&!history.length&&<p>No recorded signals in this scope.</p>}
   </div>}
   {history.map(r=><button className="si-history-row" key={r.signal.id||r.analysis_id} onClick={()=>setSelected(r)}>
    {r.signal.direction} · {r.signal.lifecycle} · {stamp(r.signal.confirmed_bar_time)}</button>)}
   {cursor!=null&&<button onClick={()=>void load(cursor)}>Load more</button>}{error&&<p role="status">{error}</p>}
  </dialog>}
 </div>;
}
