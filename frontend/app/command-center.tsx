"use client";
import {useCallback,useEffect,useState} from "react";
import QuadTerminal from "./quad-terminal";
import type {Panel as QuadPanel} from "./quad-terminal";
const slots=["wyckoff","smc","elliott","hybrid"] as const;
const names=["WYCKOFF","SMART MONEY CONCEPTS","ELLIOTT WAVE","HYBRID"];
type Candle={time:string;open:number;high:number;low:number;close:number;volume:number};
type Event={time:string;kind:string;price:number;detail:string};
type Panel={slot:string;account_mode?:"DEMO"|"REAL_READ_ONLY";stream_epoch?:number;generation?:number;connected:boolean;armed?:boolean;state:string;requested:boolean;storage_match:boolean;tick_fresh:boolean;start_ready:boolean;heartbeat_age_sec?:number|null;symbol?:string;timeframe?:string;currency?:string;equity?:number;balance?:number;floating_pnl?:number;drawdown_pct?:number;bid?:number;ask?:number;tick_time?:string;spread_points?:number;tick_age_sec?:number|null;positions?:number;target?:number;last_bar?:string;reason?:string;reconciliation_required?:boolean;candles?:Candle[];events?:Event[]};
type LauncherHealth={mode:string;state:string};
type Runtime={runtime_mode:string;storage_id:string;demo_control_enabled:boolean;real_account_enabled:boolean};
const stateLabel:Record<string,string>={OFFLINE:"Offline",WAITING_FOR_WORKER:"Waiting for worker",LEGACY:"Legacy state",STATE_MISMATCH:"State mismatch",STALE_FEED:"Stale feed",READ_ONLY:"Read-only",PAUSED:"Armed / Paused",RUNNING:"Running",BLOCKED:"Blocked"};
type Metrics={net_pnl:number;return_pct:number;max_drawdown_pct:number;trades:number;win_rate:number;profit_factor:number|null};
type Result={id:string;config:{strategy:string};metrics:Metrics;dataset:{source:string;quote_currency:string};equity:{time:string;equity:number}[]};
async function fetchApi<T>(path:string,init?:RequestInit):Promise<T>{
 const r=await fetch("/backend"+path,{...init,cache:"no-store",headers:{"Content-Type":"application/json",...init?.headers}});
 const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"API request failed");return d;
}
const n=(v:number|null|undefined,d=2)=>v==null?"—":v.toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d});
const sign=(v:number|undefined)=>v==null?"":v>=0?"positive":"negative";
function Chart({bars,events}:{bars:Candle[];events:Event[]}){
 const data=bars.slice(-86);if(!data.length)return <div className="empty">Chưa có dữ liệu</div>;
 const W=700,H=250,L=10,R=68,T=12,B=24,step=(W-L-R)/data.length;
 const min=Math.min(...data.map(b=>b.low)),max=Math.max(...data.map(b=>b.high)),pad=(max-min)*.08||.00001;
 const y=(v:number)=>T+(max+pad-v)/(max-min+2*pad)*(H-T-B), x=(i:number)=>L+step*(i+.5);
 const recent=events.filter(e=>data.some(b=>b.time===e.time)).slice(-8);
 return <svg className="cc-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Candlestick analysis chart">
 {[0,1,2,3,4].map(i=>{const value=max+pad-i*(max-min+2*pad)/4;return <g key={i}><line x1={L} x2={W-R+4} y1={y(value)} y2={y(value)} className="gridline"/><text x={W-R+8} y={y(value)+4} className="axis">{value.toFixed(5)}</text></g>})}
 {data.map((b,i)=>{const c=b.close>=b.open?"#26c6a0":"#ef647e";return <g key={b.time}><line x1={x(i)} x2={x(i)} y1={y(b.high)} y2={y(b.low)} stroke={c}/><rect x={x(i)-step*.35} width={step*.7} y={Math.min(y(b.open),y(b.close))} height={Math.max(1,Math.abs(y(b.open)-y(b.close)))} fill={c}/></g>})}
 {recent.map((e,i)=>{const j=data.findIndex(b=>b.time===e.time);return <g key={e.time+i}><circle cx={x(j)} cy={y(e.price)} r="4" fill="#67b9ff"/><line x1={x(j)} y1={y(e.price)} x2={x(j)} y2={Math.max(T+5,y(e.price)-18)} stroke="#67b9ff"/><text x={Math.min(W-R-8,x(j)+4)} y={Math.max(T+10,y(e.price)-20)} textAnchor={j>data.length*.65?"end":"start"} fill="#c2ddff" fontSize="10">{e.kind}</text><title>{e.detail}</title></g>})}
 {[0,Math.floor(data.length/2),data.length-1].map(i=><text key={i} x={x(i)} y={H-4} textAnchor={i===0?"start":i===data.length-1?"end":"middle"} className="axis">{data[i].time.slice(5,16).replace("T"," ")}</text>)}
 </svg>
}
export default function CommandCenter({datasets,selected,setSelected,bars}:{datasets:{id:string;name:string;source:string}[];selected:string;setSelected:(s:string)=>void;bars:Candle[]}){
 const [panels,setPanels]=useState<Panel[]>([]),[sync,setSync]=useState(false),[apiOnline,setApiOnline]=useState(false),[mode,setMode]=useState<"research"|"demo">("demo"),[annotations,setAnnotations]=useState<{strategy:string;events:Event[]}[]>([]),[results,setResults]=useState<Result[]>([]),[expanded,setExpanded]=useState<string|null>(null),[journal,setJournal]=useState<Record<string,unknown>[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(""),[balance,setBalance]=useState(10000),[units,setUnits]=useState(1000),[basis,setBasis]=useState<"mid"|"bid">("mid"),[point,setPoint]=useState(.00001),[stop,setStop]=useState(200),[take,setTake]=useState(400);
 const [launcher,setLauncher]=useState<LauncherHealth|null>(null),[dbHealth,setDbHealth]=useState(false);
 const [runtime,setRuntime]=useState<Runtime|null>(null),[allReady,setAllReady]=useState(false);
 const onPanel=useCallback((p:QuadPanel)=>setPanels(old=>{
  const previous=old.find(x=>x.slot===p.slot);
  if(p.state==="SWITCH_PENDING"||p.state==="PROFILE_MISMATCH")return [...old.filter(x=>x.slot!==p.slot),p];
  if(previous&&((previous.stream_epoch||0)>(p.stream_epoch||0)||
   ((previous.stream_epoch||0)===(p.stream_epoch||0)&&(previous.generation||0)>(p.generation||0))))return old;
  return [...old.filter(x=>x.slot!==p.slot),p];
 }),[]);
 const onSummary=useCallback((aligned:boolean,ready:boolean)=>{setSync(aligned);setAllReady(ready);},[]);
 useEffect(()=>{
  let alive=true,timer:ReturnType<typeof setTimeout>,lastSuccess=0;
  const poll=async()=>{
   const [r,l,h]=await Promise.allSettled([fetchApi<Runtime>("/api/demo/runtime"),
    fetchApi<LauncherHealth>("/api/runtime/launcher-status"),
    fetchApi<{status:string;database:string}>("/health")]);
   if(!alive)return;
   if(h.status==="fulfilled"&&h.value.status==="ok"){
    lastSuccess=Date.now();setApiOnline(true);setDbHealth(h.value.database==="postgresql");
   }else if(Date.now()-lastSuccess>15000){setApiOnline(false);setDbHealth(false);setAllReady(false);}
   if(r.status==="fulfilled")setRuntime(r.value);
   if(l.status==="fulfilled")setLauncher(l.value);
   timer=setTimeout(poll,5000);
  };
  void poll();return()=>{alive=false;clearTimeout(timer);};
 },[]);
 useEffect(()=>{let alive=true;setAnnotations([]);setResults([]);if(selected)fetchApi<{panels:{strategy:string;events:Event[]}[]}>(`/api/research/annotations/${selected}`).then(x=>{if(alive)setAnnotations(x.panels)}).catch(e=>{if(alive)setError(e.message)});return()=>{alive=false}},[selected]);
 useEffect(()=>{let alive=true;setJournal([]);if(expanded&&mode==="demo")fetchApi<Record<string,unknown>[]>(`/api/demo/${expanded}/journal`).then(x=>{if(alive)setJournal(x)}).catch(e=>{if(alive)setError(e.message)});return()=>{alive=false}},[expanded,mode]);
 const compare=async()=>{setBusy(true);setError("");try{setResults(await fetchApi<Result[]>("/api/research/bracket/compare",{method:"POST",body:JSON.stringify({dataset_id:selected,initial_balance:balance,units,segment:"holdout",price_basis:basis,point,stop_points:stop,take_points:take})}));}catch(e){setError((e as Error).message)}finally{setBusy(false)}};
 const control=async(slot:string,enabled:boolean)=>{setError("");try{await fetchApi(`/api/demo/${slot}/control`,{method:"POST",headers:{"X-Studio-Control":"local-demo"},body:JSON.stringify({enabled})})}catch(e){setError((e as Error).message)}};
 const connected=panels.filter(p=>p.connected).length;
 return <div className="cc">
 <div className="cc-toolbar"><div className="inline"><button className={mode==="research"?"primary":"ghost"} onClick={()=>setMode("research")}>Historical research</button><button className={mode==="demo"?"primary":"ghost"} onClick={()=>setMode("demo")}>MT5 Terminals</button></div><span className="cc-badge">{mode==="research"?"HISTORICAL · NOT LIVE":"DEMO / MARKET DATA"}</span><span>{apiOnline?`${connected}/4 connected`:"Backend offline"} · {sync?"Bar timestamps aligned":"Not synchronized"}</span>{mode==="demo"&&<button className="primary" disabled={!apiOnline||!allReady} onClick={()=>void control("all",true)}>Start all demo</button>}<button className="cc-stop" onClick={()=>void control("all",false)} disabled={!apiOnline}>Ⅱ Pause all</button></div>
 {mode==="demo"&&<div className="hint">Runtime Health · Launcher {launcher?.mode||"Manual"} / {launcher?.state||"Offline"} · PostgreSQL {dbHealth?"Ready":"Unavailable"} · API {apiOnline?"Ready":"Offline"} · Web Ready · MT5 {connected}/4 · Fresh {panels.filter(p=>p.tick_fresh&&p.connected).length}/4 · {runtime?.runtime_mode||"Unavailable"} · Demo control {runtime?.demo_control_enabled?"enabled":"disabled"} · Storage {runtime?.storage_id||"—"}</div>}
 {error&&<div className="alert" role="alert">{error}</div>}
 {mode==="research"?<div className="cc-config"><label>Dataset<select value={selected} onChange={e=>setSelected(e.target.value)}>{datasets.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}</select></label><label>Initial balance<input type="number" min={100} value={balance} onChange={e=>setBalance(+e.target.value)}/></label><label>Units<input type="number" min={1} value={units} onChange={e=>setUnits(+e.target.value)}/></label><label>Price basis<select value={basis} onChange={e=>setBasis(e.target.value as "mid"|"bid")}><option value="mid">Mid</option><option value="bid">Bid (MT5)</option></select></label><label>Point<input type="number" step="any" min="0.00000001" value={point} onChange={e=>setPoint(+e.target.value)}/></label><label>Stop points<input type="number" min={1} value={stop} onChange={e=>setStop(+e.target.value)}/></label><label>Take points<input type="number" min={1} value={take} onChange={e=>setTake(+e.target.value)}/></label><button className="primary" disabled={busy||!selected} onClick={()=>void compare()}>{busy?"Running…":"Run all 4 • holdout"}</button></div>:<div className="hint">Mỗi slot dùng một MT5 portable riêng. Profile REAL chỉ đọc dữ liệu và phân tích. Pause chặn lệnh demo mới, không đóng vị thế.</div>}
 {mode==="demo"?<QuadTerminal panels={panels} synchronized={sync} onPanel={onPanel} onSummary={onSummary} launcher={(launcher?.mode||"Manual")+" / "+(launcher?.state||"Offline")} onControl={(slot,enabled)=>void control(slot,enabled)}/>:<div className="cc-grid">{slots.map((slot,i)=>{const p=panels.find(x=>x.slot===slot);const r=results.find(x=>x.config.strategy===slot);const demo=false;const rows=demo?p?.candles||[]:bars;const ev=demo?p?.events||[]:annotations.find(a=>a.strategy===slot)?.events||[];return <section className={"cc-panel "+(expanded===slot?"expanded":"")} key={slot}>
 <header><div><b>{names[i]}</b><small>Demo {String(i+1).padStart(2,"0")} · {demo?stateLabel[p?.state||"OFFLINE"]||p?.state:"RESEARCH"}</small></div><div className="inline">{demo&&<><button className="ghost" disabled={!runtime?.demo_control_enabled||!p?.start_ready} onClick={()=>void control(slot,true)}>Start</button><button className="ghost" disabled={!apiOnline} onClick={()=>void control(slot,false)}>Pause</button></>}<button className="ghost" onClick={()=>setExpanded(expanded===slot?null:slot)}>{expanded===slot?"Collapse":"Details"}</button></div></header>
 <div className="cc-metrics"><span>{demo?"Equity":"Net P&L"} <strong className={sign(demo?p?.floating_pnl:r?.metrics.net_pnl)}>{demo?n(p?.equity):n(r?.metrics.net_pnl)}</strong></span><span>{demo?"Floating":"Return"} <strong>{demo?n(p?.floating_pnl):n(r?.metrics.return_pct)+"%"}</strong></span><span>Drawdown <strong className="negative">{n(demo?p?.drawdown_pct:r?.metrics.max_drawdown_pct)}%</strong></span>{demo&&<><span>Tick age: {n(p?.tick_age_sec,1)}s</span><span>Bid / Ask {n(p?.bid,5)} / {n(p?.ask,5)}</span><span>Spread {n(p?.spread_points)} pts</span>{p?.reconciliation_required&&<span className="negative">Reconciliation required</span>}</>}</div>
 <Chart bars={rows} events={ev}/><div className="cc-foot">{demo?p?.last_bar||"No MT5 data":datasets.find(d=>d.id===selected)?.source||"No dataset"}{demo&&<span> · {p?.connected&&p.tick_fresh?"MT5 feed":"Cached / stale"} · Storage {p?.storage_match?"matched":"unmatched"} · Heartbeat {n(p?.heartbeat_age_sec,1)}s · Tick UTC {p?.tick_time||"—"}</span>}{p?.reason&&demo&&<span className="negative">{p.reason}</span>}</div>
 {expanded===slot&&<div className="cc-detail"><h3>{demo?"Demo journal":"Causal chart events"}</h3>{demo?<pre>{journal.length?JSON.stringify(journal.slice(-20),null,2):"No demo events"}</pre>:<ul>{ev.map((e,i)=><li key={i}>{e.time} · {e.kind} · {e.detail}</li>)}</ul>}</div>}
 </section>})}</div>}
 <section className="panel"><header className="panel-head"><div><h2>Strategy comparison</h2><p>{mode==="research"?"Same dataset, bracket simulation, conservative OHLC fills; historical evaluation only.":"Demo account telemetry · not historical backtest returns."}</p></div></header><div className="table-wrap"><table><thead><tr><th>Strategy</th><th>{mode==="demo"?"Equity":"Net P&L"}</th><th>Drawdown</th><th>{mode==="demo"?"Positions":"Trades"}</th><th>{mode==="demo"?"Spread points":"Win rate"}</th><th>{mode==="demo"?"Connection":"Profit factor"}</th></tr></thead><tbody>{slots.map((s,i)=>{const p=panels.find(x=>x.slot===s);const r=results.find(x=>x.config.strategy===s)?.metrics;const d=mode==="demo";return <tr key={s}><td>{names[i]}</td><td className={sign(d?p?.floating_pnl:r?.net_pnl)}>{n(d?p?.equity:r?.net_pnl)}</td><td>{n(d?p?.drawdown_pct:r?.max_drawdown_pct)}%</td><td>{n(d?p?.positions:r?.trades,0)}</td><td>{n(d?p?.spread_points:r?.win_rate)}{d?"":"%"}</td><td>{d?p?.state||"OFFLINE":n(r?.profit_factor??undefined)}</td></tr>})}</tbody></table></div></section>
 {mode==="demo"&&<section className="panel"><header className="panel-head"><div><h2>MT5 Accounts & Market Monitor</h2><p>Demo execution and read-only market-data terminals. Demo pause blocks new requests.</p></div></header><div className="table-wrap"><table><thead><tr><th>Account</th><th>Instrument</th><th>Balance</th><th>Last closed bar UTC</th><th>Tick age</th><th>Permission</th><th>Risk status</th></tr></thead><tbody>{slots.map((s,i)=>{const p=panels.find(x=>x.slot===s);return <tr key={s}><td>{p?.account_mode==="REAL_READ_ONLY"?"Market data":"Demo"} {i+1} · {names[i]}</td><td>{p?.symbol||"—"} {p?.timeframe}</td><td>{n(p?.balance)} {p?.currency||""}</td><td>{p?.last_bar||"—"}</td><td>{n(p?.tick_age_sec,1)}s</td><td>{p?.account_mode==="REAL_READ_ONLY"?"Analysis only":p?.armed?"Locally armed":"Read only/offline"}</td><td>{p?.reconciliation_required?"RECONCILE":p?.reason||p?.state||"OFFLINE"}</td></tr>})}</tbody></table></div></section>}
 </div>
}
