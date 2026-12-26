"use client";
import {useCallback, useEffect, useMemo, useRef, useState} from "react";
import type {PointerEvent as ReactPointerEvent} from "react";
import {countdown,freshFeed} from "./quad-time";
const SLOTS = ["wyckoff","smc","elliott","hybrid"] as const;
type Slot = typeof SLOTS[number];
const NAMES:Record<Slot,string> = {wyckoff:"Wyckoff",smc:"Smart Money Concepts",elliott:"Elliott Wave",hybrid:"Hybrid"};
type Frame = {name:string;seconds:number|null};
const CATEGORIES = ["All","Favorites","Recent","Forex","Metals","Indices","Energies","Crypto","Stocks","Other"];
type Row = Record<string,unknown>;
type Bar = {time:number;open:number;high:number;low:number;close:number;tick_volume:number;real_volume:number};
type Event = {time:string;kind:string;price:number;detail:string;zone_low?:number|null;zone_high?:number|null};
type Tick = {bid:number|null;ask:number|null;last:number|null;source_time_msc:number|null;received_at_msc:number|null};
type ChartData = {type:string;slot:Slot;symbol:string;timeframe:string;generation:number;stream_id:string;sequence:number;
 chart_revision:number|null;closed_bar?:Bar;worker_published_at_ms?:number;digits:number;point:number;price_basis:string;max_tick_age_sec:number;worker_connected?:boolean;tick_fresh?:boolean;closed_bars:Bar[];forming_bar:Bar|null;
 tick:Tick|null;events:Event[];market_state:string;expected_bar_close_time_msc:number|null;published_at_ms:number};
type Selection = {generation:number;state:string;reason?:string|null;symbol?:string;timeframe?:string};
type Heartbeat = {type:"heartbeat";slot:Slot;connected:boolean;tick_fresh:boolean;selection:Selection;published_at_ms:number};
type SymbolInfo = {symbol:string;description:string;category:string;digits:number;trade_mode:number;visible:boolean};
type Panel = {slot:string;connected:boolean;state:string;armed?:boolean;requested:boolean;start_ready:boolean;tick_fresh:boolean;
 symbol?:string;timeframe?:string;currency?:string;balance?:number;equity?:number;floating_pnl?:number;drawdown_pct?:number;
 reason?:string;reconciliation_required?:boolean;account_details?:Row;positions_data?:Row[]|null;orders_data?:Row[]|null;
 history_data?:Row[]|null;strategy_history_data?:Row[]|null;risk?:Row;target?:number;last_bar?:string;trade_ready?:boolean};
type StreamState = Partial<Record<Slot,ChartData>>;
type Health = Partial<Record<Slot,{connected:boolean;tick_fresh:boolean;at:number;selection:Selection;server:number;perf:number}>>;
const fmt = (v:unknown,d=2) => typeof v==="number" && Number.isFinite(v) ? v.toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d}) : "—";
async function api<T>(path:string, body?:unknown):Promise<T> {
 const r=await fetch("/backend"+path,{cache:"no-store",...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Studio-Control":"local-demo"},body:JSON.stringify(body)})});
 const data=await r.json(); if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:"Request failed");return data as T;
}

function isSlot(s:string):s is Slot {return (SLOTS as readonly string[]).includes(s);}

function mergeSnapshot(old:ChartData|undefined, next:ChartData):ChartData {
 if(old && old.stream_id===next.stream_id && (next.generation<old.generation || (next.generation===old.generation && next.sequence<old.sequence)))return old;
 return next;
}

function useMarketStream(){
 const [charts,setCharts]=useState<StreamState>({});
 const [health,setHealth]=useState<Health>({});
 const [transport,setTransport]=useState("Connecting");
 const latest=useRef<StreamState>({});
 useEffect(()=>{
  let alive=true, streamOpen=false, fallback:ReturnType<typeof setTimeout>|undefined, source:EventSource|undefined, delay=1000;
  const commit=(d:ChartData)=>{
   const old=latest.current[d.slot]; const value=mergeSnapshot(old,d);
   latest.current={...latest.current,[d.slot]:value};setCharts(latest.current);
  };
  const recover=async(slot:Slot)=>{
   try {const d=await api<ChartData|null>("/api/demo/"+slot+"/chart");if(alive&&d){
    commit(d);
    const selection=await api<Selection>("/api/demo/"+slot+"/selection");
    if(alive&&!streamOpen)setHealth(v=>({...v,[slot]:{connected:!!d.worker_connected,tick_fresh:!!d.tick_fresh,
      at:performance.now(),selection,server:d.published_at_ms,perf:performance.now()}}));
   }}catch{}
  };
  const poll=async()=>{
   fallback=undefined;
   await Promise.all(SLOTS.map(recover));
   if(alive&&!streamOpen){fallback=setTimeout(poll,delay);delay=Math.min(15000,delay*2);}
  };
  if(typeof EventSource!=="undefined"){
   source=new EventSource("/backend/api/demo/stream");
   source.onopen=()=>{if(!alive)return;streamOpen=true;setTransport("SSE");delay=1000;if(fallback)clearTimeout(fallback);fallback=undefined;};
   source.onerror=()=>{if(!alive)return;streamOpen=false;setTransport("Polling fallback");if(!fallback)fallback=setTimeout(poll,delay);};
   source.onmessage=(message)=>{
    if(!alive)return;
    try{
     const d=JSON.parse(message.data) as ChartData|Heartbeat;
     if(!isSlot(d.slot))return;
     if(d.type==="heartbeat"){
      const h=d as Heartbeat;
      setHealth(v=>({...v,[h.slot]:{connected:h.connected,tick_fresh:h.tick_fresh,at:performance.now(),
       selection:h.selection,server:h.published_at_ms,perf:performance.now()}}));return;
     }
     const c=d as ChartData;
     if(c.type==="snapshot"){commit(c);return;}
     if(c.type==="tick"||c.type==="forming_bar"||c.type==="closed_bar"){
      const old=latest.current[c.slot];
      if(!old || old.stream_id!==c.stream_id || old.generation!==c.generation || old.sequence+1!==c.sequence || (c.type!=="closed_bar"&&old.chart_revision!==c.chart_revision)){
       if(old && old.stream_id===c.stream_id && c.sequence<=old.sequence)return;
       void recover(c.slot);return;
      }
      if(c.type==="closed_bar"){
       if(!c.closed_bar || old.forming_bar?.time!==c.closed_bar.time){void recover(c.slot);return;}
       commit({...old,...c,closed_bars:[...old.closed_bars.filter(b=>b.time<c.closed_bar!.time),c.closed_bar].slice(-300),events:c.events||[]});
      } else commit({...old,...c,closed_bars:old.closed_bars,events:old.events});
     }
    }catch{}
   };
  } else {setTransport("Polling fallback");fallback=setTimeout(poll,0);}
  const resync=()=>{if(document.visibilityState==="visible"){setHealth({});SLOTS.forEach(slot=>void recover(slot));}};
  window.addEventListener("focus",resync);document.addEventListener("visibilitychange",resync);
  return()=>{alive=false;source?.close();if(fallback)clearTimeout(fallback);
   window.removeEventListener("focus",resync);document.removeEventListener("visibilitychange",resync);};
 },[]);
 return {charts,health,transport};
}

function timeText(ms:number,zone:string,short=false){
 return new Intl.DateTimeFormat("en-GB",{timeZone:zone,month:short?undefined:"2-digit",day:short?undefined:"2-digit",hour:"2-digit",minute:"2-digit",second:short?"2-digit":undefined,hourCycle:"h23"}).format(new Date(ms));
}

function Chart({data,live,clock,server,perf,expanded,onExpand}:{data?:ChartData;live:boolean;clock:number;server:number;perf:number;expanded:boolean;onExpand:()=>void}){
 const [count,setCount]=useState(70),[offset,setOffset]=useState(0),[hover,setHover]=useState<{x:number;y:number}|null>(null);
 const [kind,setKind]=useState("Candles"),[overlay,setOverlay]=useState(true),[quotes,setQuotes]=useState(false),[zone,setZone]=useState("UTC"),[auto,setAuto]=useState(true);
 const svg=useRef<SVGSVGElement>(null), drag=useRef<{x:number;offset:number}|null>(null);
 const lastBar=useRef<number|undefined>(undefined);
 useEffect(()=>{
  const t=data?.forming_bar?.time;
  if(t!=null&&lastBar.current!=null&&t>lastBar.current&&!auto)setOffset(v=>v+1);
  lastBar.current=t;
 },[data?.forming_bar?.time,auto]);
 const reset=useCallback(()=>{setCount(70);setOffset(0);setHover(null);setAuto(true);},[]);
 useEffect(()=>{reset();},[data?.stream_id,data?.generation,reset]);
 useEffect(()=>{
  const el=svg.current;if(!el)return;
  const wheel=(e:WheelEvent)=>{e.preventDefault();setCount(v=>Math.max(15,Math.min(300,Math.round(v*(e.deltaY>0?1.18:.84)))));};
  el.addEventListener("wheel",wheel,{passive:false});return()=>el.removeEventListener("wheel",wheel);
 },[!!data]);
 const all=useMemo(()=>{
  if(!data)return [];
  const a=[...(data.closed_bars||[])],b=data.forming_bar;
  if(b&&(!a.length||b.time>a[a.length-1].time))a.push(b);return a;
 },[data]);
 const safeOffset=Math.min(Math.max(0,all.length-count),offset);
 const end=all.length-safeOffset,start=Math.max(0,end-count),bars=all.slice(start,end);
 const W=800,H=expanded?410:280,L=8,R=100,T=12,B=25,P=W-R,step=(P-L)/Math.max(bars.length,1);
 const lo=bars.length?Math.min(...bars.map(b=>b.low)):0,hi=bars.length?Math.max(...bars.map(b=>b.high)):1;
 const pad=(hi-lo)*.09 || data?.point || 1;
 const y=(v:number)=>T+(hi+pad-v)/(hi-lo+2*pad)*(H-T-B);
 const x=(i:number)=>L+step*(i+.5);
 const coords=(e:ReactPointerEvent<SVGSVGElement>)=>{const r=e.currentTarget.getBoundingClientRect();return {x:(e.clientX-r.left)*W/r.width,y:(e.clientY-r.top)*H/r.height};};
 const move=(e:ReactPointerEvent<SVGSVGElement>)=>{
  const p=coords(e);setHover(p);
  if(drag.current){const next=Math.max(0,Math.min(Math.max(0,all.length-count),drag.current.offset+Math.round((p.x-drag.current.x)/step)));
   setOffset(next);setAuto(next===0);}
 };
 const index=hover?Math.max(0,Math.min(bars.length-1,Math.floor((hover.x-L)/step))):-1;
 const selected=bars[index];
 const price=data?.price_basis==="last"?data.tick?.last:data?.price_basis==="bid"?data.tick?.bid:data?.forming_bar?.close;
 const digits=data?.digits??2;
 const timer=live&&data?.expected_bar_close_time_msc?countdown(data.expected_bar_close_time_msc,server,perf,clock,data.timeframe):"—";
 const line=(v:number|null|undefined,color:string,label:string)=>v!=null&&Number.isFinite(v)&&v>=lo-pad&&v<=hi+pad&&
  <g key={label}><line x1={L} x2={P} y1={y(v)} y2={y(v)} stroke={color} strokeDasharray="5 3"/><rect x={P} y={y(v)-9} width={R} height={18} fill={color}/><text x={P+4} y={y(v)+4} fill="#081018" fontSize="11">{fmt(v,digits)}</text></g>;
 return <div className="qt-chart">
  <div className="qt-chart-tools">
   <select aria-label="Chart type" value={kind} onChange={e=>setKind(e.target.value)}><option>Candles</option><option>Line</option></select>
   <button onClick={()=>setCount(v=>Math.max(15,Math.round(v*.8)))} aria-label="Zoom in">＋</button>
   <button onClick={()=>setCount(v=>Math.min(300,Math.round(v*1.2)))} aria-label="Zoom out">−</button>
   <button onClick={reset}>Fit / Reset</button>
   <label><input type="checkbox" checked={overlay} onChange={e=>setOverlay(e.target.checked)}/> Signals</label>
   <label><input type="checkbox" checked={quotes} onChange={e=>setQuotes(e.target.checked)}/> Bid/Ask</label>
   <label><input type="checkbox" checked={auto} onChange={e=>{setAuto(e.target.checked);if(e.target.checked)setOffset(0);}}/> Auto-scroll</label>
   <select aria-label="Time axis" value={zone} onChange={e=>setZone(e.target.value)}><option value="UTC">UTC</option><option value="Asia/Ho_Chi_Minh">Vietnam</option></select>
   <button onClick={onExpand}>{expanded?"Collapse":"Expand"}</button>
  </div>
  {!bars.length?<div className="qt-empty">Waiting for verified MT5 history</div>:
  <svg ref={svg} viewBox={"0 0 "+W+" "+H} preserveAspectRatio="none" className="qt-svg" role="img" aria-label="Interactive MT5 price chart"
   onPointerMove={move} onPointerLeave={()=>{setHover(null);drag.current=null;}}
   onPointerDown={e=>{drag.current={x:coords(e).x,offset:safeOffset};e.currentTarget.setPointerCapture(e.pointerId);}}
   onPointerUp={e=>{drag.current=null;if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId);}}>
   <defs><clipPath id={"plot-"+data?.slot}><rect x={L} y={T} width={P-L} height={H-T-B}/></clipPath></defs>
   {[0,1,2,3,4].map(i=>{const v=hi+pad-i*(hi-lo+2*pad)/4;return <g key={i}><line x1={L} x2={P} y1={y(v)} y2={y(v)} className="qt-gridline"/><text x={P+6} y={y(v)+4} className="qt-axis">{fmt(v,digits)}</text></g>;})}
   <g clipPath={"url(#plot-"+data?.slot+")"}>
   {kind==="Line"?<polyline points={bars.map((b,i)=>x(i)+","+y(b.close)).join(" ")} fill="none" stroke="#26c6a0" strokeWidth="2"/>:
    bars.map((b,i)=>{const color=b.close>=b.open?"#26c6a0":"#ef647e";return <g key={b.time}><line x1={x(i)} x2={x(i)} y1={y(b.high)} y2={y(b.low)} stroke={color}/><rect x={x(i)-step*.34} width={Math.max(1,step*.68)} y={Math.min(y(b.open),y(b.close))} height={Math.max(1,Math.abs(y(b.open)-y(b.close)))} fill={color}/></g>;})}
   {overlay&&(data?.events||[]).map((ev,i)=>{const j=bars.findIndex(b=>b.time===Date.parse(ev.time));if(j<0||!Number.isFinite(ev.price))return null;
    return <g key={i}>{ev.zone_low!=null&&ev.zone_high!=null&&ev.zone_high>=ev.zone_low&&
     <rect x={x(j)} y={y(ev.zone_high)} width={P-x(j)} height={Math.max(1,y(ev.zone_low)-y(ev.zone_high))} fill="#76b8ff" opacity=".10"/>}<circle cx={x(j)} cy={y(ev.price)} r="3.5" fill="#76b8ff"/><text x={x(j)+4} y={Math.max(T+10,y(ev.price)-7)} fill="#a9d2ff" fontSize="10">{ev.kind}</text><title>{ev.detail}</title></g>;})}
   </g>
   {line(price,"#26c6a0","price")}
   {price!=null&&price>=lo-pad&&price<=hi+pad&&timer!=="—"&&<g>
    <rect x={P} y={Math.min(H-B-17,y(price)+9)} width={R} height={16} fill="#17463d"/>
    <text x={P+4} y={Math.min(H-B-5,y(price)+21)} fill="#a9f5dd" fontSize="10">{timer==="Awaiting next bar"?"Awaiting":timer}</text></g>}{quotes&&line(data?.tick?.bid,"#6bbaff","bid")}{quotes&&line(data?.tick?.ask,"#efb768","ask")}
   {[0,Math.floor(bars.length/2),bars.length-1].map((i,k)=>bars[i]&&<text key={k} x={x(i)} y={H-5} textAnchor={k===0?"start":k===2?"end":"middle"} className="qt-axis">{timeText(bars[i].time,zone)}</text>)}
   {hover&&selected&&<g><line x1={x(index)} x2={x(index)} y1={T} y2={H-B} stroke="#8799ad" strokeDasharray="3 3"/><line x1={L} x2={P} y1={Math.max(T,Math.min(H-B,hover.y))} y2={Math.max(T,Math.min(H-B,hover.y))} stroke="#8799ad" strokeDasharray="3 3"/></g>}
  </svg>}
  <div className="qt-chart-foot"><span>{selected?"O "+fmt(selected.open,digits)+" H "+fmt(selected.high,digits)+" L "+fmt(selected.low,digits)+" C "+fmt(selected.close,digits)+" · Tick vol "+selected.tick_volume:"Price "+fmt(price,digits)}</span><b>{timer}</b></div>
 </div>;
}

function SymbolPicker({slot,current,onPick}:{slot:Slot;current?:string;onPick:(s:string)=>void}){
 const [open,setOpen]=useState(false),[query,setQuery]=useState(""),[category,setCategory]=useState("All");
 const [rows,setRows]=useState<SymbolInfo[]>([]),[cursor,setCursor]=useState<number|null>(null),[error,setError]=useState("");
 const [favorites,setFavorites]=useState<SymbolInfo[]>([]),[recent,setRecent]=useState<SymbolInfo[]>([]);
 const storage="quad-symbols-"+slot;
 useEffect(()=>{try{const x=JSON.parse(localStorage.getItem(storage)||"{}");setFavorites(x.favorites||[]);setRecent(x.recent||[]);}catch{}},[storage]);
 const save=(f:SymbolInfo[],r:SymbolInfo[])=>{setFavorites(f);setRecent(r);try{localStorage.setItem(storage,JSON.stringify({favorites:f,recent:r}));}catch{}};
 useEffect(()=>{
  if(!open)return;
  let alive=true;const timer=setTimeout(async()=>{
   setError("");
   if(category==="Favorites"||category==="Recent"){setRows([]);setCursor(null);return;}
   try{const v=await api<{symbols:SymbolInfo[];next_cursor:number|null}>("/api/demo/"+slot+"/symbols?query="+encodeURIComponent(query)+"&category="+encodeURIComponent(category)+"&limit=50");
    if(alive){setRows(v.symbols);setCursor(v.next_cursor);}}
   catch(e){if(alive){setRows([]);setCursor(null);setError((e as Error).message);}}
  },180);
  return()=>{alive=false;clearTimeout(timer);};
 },[open,query,category,slot]);
 const more=async()=>{if(cursor==null)return;try{
  const v=await api<{symbols:SymbolInfo[];next_cursor:number|null}>("/api/demo/"+slot+"/symbols?query="+encodeURIComponent(query)+"&category="+encodeURIComponent(category)+"&limit=50&cursor="+cursor);
  setRows(r=>[...r,...v.symbols]);setCursor(v.next_cursor);
 }catch(e){setError((e as Error).message);}};
 const shown=(category==="Favorites"?favorites:category==="Recent"?recent:rows).filter(s=>
  (s.symbol+" "+s.description).toLowerCase().includes(query.toLowerCase())||!(category==="Favorites"||category==="Recent"));
 const pick=(s:SymbolInfo)=>{save(favorites,[s,...recent.filter(x=>x.symbol!==s.symbol)].slice(0,30));setOpen(false);onPick(s.symbol);};
 const star=(s:SymbolInfo)=>save(favorites.some(x=>x.symbol===s.symbol)?favorites.filter(x=>x.symbol!==s.symbol):[s,...favorites],recent);
 return <div className="qt-picker">
  <button className="qt-symbol" onClick={()=>setOpen(!open)} aria-expanded={open}>{current||"Select symbol"} ▾</button>
  {open&&<><button className="qt-dismiss" aria-label="Close symbol picker" onClick={()=>setOpen(false)}/>
   <div className="qt-popover"><div className="qt-pop-head"><b>Broker instruments</b><button onClick={()=>void api("/api/demo/"+slot+"/catalog-refresh",{}).then(()=>{setError("Refresh requested");setQuery(q=>q+" ");}).catch(e=>setError(e.message))}>Refresh</button></div>
    <input autoFocus placeholder="Search symbol or description" value={query} onChange={e=>setQuery(e.target.value)}/>
    <div className="qt-categories">{CATEGORIES.map(c=><button key={c} className={category===c?"active":""} onClick={()=>setCategory(c)}>{c}</button>)}</div>
    <div className="qt-symbol-list">{shown.map(s=><div key={s.symbol}><button aria-label={"Favorite "+s.symbol} onClick={()=>star(s)}>{favorites.some(x=>x.symbol===s.symbol)?"★":"☆"}</button>
     <button className="qt-symbol-row" onClick={()=>pick(s)}><b>{s.symbol}</b><small>{s.description} · {s.category} · {s.trade_mode===0?"View only":"Broker mode "+s.trade_mode}</small></button></div>)}
     {!shown.length&&<p className="qt-muted">{error||"No matching instruments"}</p>}
     {cursor!=null&&category!=="Favorites"&&category!=="Recent"&&<button onClick={()=>void more()}>Load more</button>}
    </div></div></>}
 </div>;
}

function DataTable({rows,columns}:{rows:Row[]|null|undefined;columns:string[]}){
 if(rows==null)return <p className="qt-muted">Broker data unavailable</p>;
 if(!rows.length)return <p className="qt-muted">No records</p>;
 return <div className="qt-table"><table><thead><tr>{columns.map(c=><th key={c}>{c.replaceAll("_"," ")}</th>)}</tr></thead>
 <tbody>{rows.slice(0,100).map((r,i)=><tr key={String(r.ticket??r.id??i)}>{columns.map(c=><td key={c}>{r[c]==null?"—":String(r[c])}</td>)}</tr>)}</tbody></table></div>;
}

function WorkspaceTabs({slot,panel,chart}:{slot:Slot;panel?:Panel;chart?:ChartData}){
 const tabs=["Positions","Pending Orders","History","Signals","Journal","Risk & Settings"];
 const [tab,setTab]=useState("Positions"),[filter,setFilter]=useState("All instruments"),[scope,setScope]=useState("Account"),[journal,setJournal]=useState<Row[]|null>(null);
 useEffect(()=>{
  if(tab!=="Journal")return;
  let alive=true;const load=()=>api<Row[]>("/api/demo/"+slot+"/journal").then(v=>{if(alive)setJournal(v);}).catch(()=>{if(alive)setJournal(null);});
  void load();const timer=setInterval(load,10000);return()=>{alive=false;clearInterval(timer);};
 },[slot,tab]);
 const [history,setHistory]=useState<Row[]|null>(null),[cursor,setCursor]=useState<number|null>(null),[historyError,setHistoryError]=useState("");
 const loadHistory=useCallback(async(offset=0)=>{
  try{
   const q=new URLSearchParams({scope:scope==="Account"?"account":"strategy",limit:"50",cursor:String(offset)});
   if(filter==="Selected instrument"&&chart?.symbol)q.set("symbol",chart.symbol);
   const result=await api<{rows:Row[];next_cursor:number|null}>("/api/demo/"+slot+"/broker-history?"+q);
   setHistory(v=>offset?[...(v||[]),...result.rows]:result.rows);setCursor(result.next_cursor);setHistoryError("");
  }catch(e){setHistory(null);setCursor(null);setHistoryError((e as Error).message);}
 },[scope,filter,chart?.symbol,slot]);
 useEffect(()=>{
  if(tab!=="History")return;
  void loadHistory();const timer=setInterval(()=>void loadHistory(),30000);return()=>clearInterval(timer);
 },[tab,loadHistory]);
 return <div className="qt-workspace">
  <div className="qt-tabs">{tabs.map(t=><button key={t} className={t===tab?"active":""} onClick={()=>setTab(t)}>{t}</button>)}</div>
  <div className="qt-tabbody">
   {tab==="Positions"&&<DataTable rows={panel?.positions_data} columns={["ticket","symbol","side","volume","price_open","price_current","sl","tp","profit","time_utc"]}/>}
   {tab==="Pending Orders"&&<DataTable rows={panel?.orders_data} columns={["ticket","symbol","side","volume_current","price_open","sl","tp","time_utc"]}/>}
   {tab==="History"&&<><label className="qt-filter">Account history · 30 days <select value={filter} onChange={e=>setFilter(e.target.value)}><option>All instruments</option><option>Selected instrument</option></select></label>
    {historyError&&<p className="qt-muted">{historyError}</p>}
    <DataTable rows={history} columns={["ticket","symbol","time_utc","entry","volume","price","profit","commission","swap"]}/>
    {cursor!=null&&<button onClick={()=>void loadHistory(cursor)}>Load more</button>}</>}
   {tab==="Signals"&&<><p className="qt-muted">Closed-bar engine · {chart?.symbol||"—"} {chart?.timeframe||""} · Target {panel?.target??"—"}</p>
    <DataTable rows={chart?.events as unknown as Row[]|undefined} columns={["time","kind","price","detail"]}/></>}
   {tab==="Journal"&&<DataTable rows={journal} columns={["time","event","side","volume","requested_price","fill_price","retcode"]}/>}
   {tab==="Risk & Settings"&&<><p className={panel?.trade_ready?"positive":"qt-muted"}>{panel?.trade_ready?"Instrument guards ready":"Start unavailable until all guards pass"}</p>
    <div className="qt-risk">{Object.entries(panel?.risk||{}).map(([k,v])=><span key={k}>{k.replaceAll("_"," ")} <b>{v==null?"—":String(v)}</b></span>)}</div>
    {panel?.reason&&<p className="negative">{panel.reason}</p>}{panel?.reconciliation_required&&<p className="negative">Reconciliation required</p>}</>}
  </div>
 </div>;
}

function Terminal({slot,panel,chart,health,clock,pending,expanded,onExpand,onSelect,onControl,frames}:{frames:Frame[];slot:Slot;panel?:Panel;chart?:ChartData;
 health?:Health[Slot];clock:number;pending?:number;expanded:boolean;onExpand:()=>void;onSelect:(slot:Slot,s:string,t:string)=>void;onControl:(slot:Slot,v:boolean)=>void}){
 const live=!!chart&&chart.market_state==="live"&&!!health?.connected&&health.tick_fresh&&panel?.connected===true&&
  freshFeed(chart.tick?.source_time_msc,health.server,health.perf,clock,chart.max_tick_age_sec);
 const loading=pending!=null&&(!chart||chart.generation<pending);
 const a=panel?.account_details;
 const digits=chart?.digits??2,source=chart?.tick?.source_time_msc;
 const server=health?.server??chart?.published_at_ms??0,perf=health?.perf??clock;
 const age=source?Math.max(0,(server+clock-perf-source)/1000):null;
 const uiDelay=chart?Date.now()-chart.published_at_ms:null;
 const workerDelay=chart?.tick?.received_at_msc!=null?chart.published_at_ms-chart.tick.received_at_msc:null;
 return <section className={"qt-terminal "+(expanded?"qt-expanded":"")}>
  <header className="qt-head"><div><span className="qt-number">TERMINAL {String(SLOTS.indexOf(slot)+1).padStart(2,"0")}</span>
   <h3>{NAMES[slot]}</h3><small>Demo {String(SLOTS.indexOf(slot)+1).padStart(2,"0")} · {panel?.state||"OFFLINE"}</small></div>
   <div className="qt-actions"><span className={"qt-state "+(live?"live":"")}>{loading?"Selecting":live?"MT5 LIVE":panel?.connected?"Stale / Waiting":"Offline"}</span>
    <button disabled={!panel?.start_ready||loading} onClick={()=>onControl(slot,true)}>Start Demo Strategy</button>
    <button onClick={()=>onControl(slot,false)}>Pause</button><button onClick={onExpand}>{expanded?"Collapse terminal":"Maximize"}</button></div>
  </header>
  <div className="qt-market"><div className="qt-actions">
   <SymbolPicker slot={slot} current={chart?.symbol||panel?.symbol} onPick={s=>onSelect(slot,s,chart?.timeframe||panel?.timeframe||"M15")}/>
   <select aria-label={NAMES[slot]+" timeframe"} value={chart?.timeframe||panel?.timeframe||"M15"} disabled={!chart} onChange={e=>onSelect(slot,chart!.symbol,e.target.value)}>{frames.map(t=><option key={t.name}>{t.name}</option>)}</select>
   <span>Bid <b>{fmt(chart?.tick?.bid,digits)}</b></span><span>Ask <b>{fmt(chart?.tick?.ask,digits)}</b></span>
   <span>Spread <b>{chart?.point&&chart.tick?.bid!=null&&chart.tick.ask!=null?fmt((chart.tick.ask-chart.tick.bid)/chart.point,1):"—"} pts</b></span>
  </div></div>
  {loading?<div className="qt-empty">Loading verified selection…</div>:
   <Chart data={chart} live={live} clock={clock} server={server} perf={perf} expanded={expanded} onExpand={onExpand}/>}
  <div className="qt-feed"><span>Last tick {source?timeText(source,"UTC",true):"—"} UTC</span><span>Feed age {fmt(age,1)}s</span>
   <span>Worker → API {fmt(workerDelay,0)}ms</span><span>API → UI {uiDelay!=null&&uiDelay>=0?fmt(uiDelay,0):"—"}ms</span>
   <span>Basis {chart?.price_basis||"—"}</span></div>
  <div className="qt-account">{[["Balance",a?.balance],["Equity",a?.equity],["Floating P&L",a?.profit],["Margin",a?.margin],
   ["Free margin",a?.margin_free],["Margin level",a?.margin_level],["Drawdown",panel?.drawdown_pct],["Leverage",a?.leverage]].map(([label,value])=>
    <div key={String(label)}><small>{String(label)}</small><b>{fmt(value,label==="Leverage"?0:2)}{label==="Drawdown"||label==="Margin level"?"%":""}</b></div>)}
   <div><small>Currency</small><b>{panel?.currency||"—"}</b></div>
  </div>
  <WorkspaceTabs slot={slot} panel={panel} chart={chart}/>
 </section>;
}

export default function QuadTerminal({panels,synchronized,launcher,onControl}:{panels:Panel[];synchronized:boolean;launcher:string;onControl:(slot:string,v:boolean)=>void}){
 const {charts,health,transport}=useMarketStream();
 const [frames,setFrames]=useState<Frame[]>([]);
 useEffect(()=>{let alive=true;api<Frame[]>("/api/demo/timeframes").then(v=>{if(alive)setFrames(v);}).catch(()=>{});
  return()=>{alive=false;};},[]);
 const [clock,setClock]=useState(0),[sync,setSync]=useState(false),[symbol,setSymbol]=useState(""),[tf,setTf]=useState("M15");
 const [expanded,setExpanded]=useState<Slot|null>(null),[pending,setPending]=useState<Partial<Record<Slot,number>>>({}),[message,setMessage]=useState("");
 useEffect(()=>{const t=setInterval(()=>setClock(performance.now()),500);
  const focus=()=>setClock(performance.now());window.addEventListener("focus",focus);document.addEventListener("visibilitychange",focus);
  return()=>{clearInterval(t);window.removeEventListener("focus",focus);document.removeEventListener("visibilitychange",focus);};
 },[]);
 useEffect(()=>{
  const done=SLOTS.filter(s=>pending[s]!=null&&(charts[s]?.generation===pending[s]||
   (health[s]?.selection.generation===pending[s]&&health[s]?.selection.state==="rejected")||
   (health[s]?.selection.generation!=null&&health[s]!.selection.generation>pending[s]!)));
  if(!done.length)return;
  const errors=done.map(s=>(health[s]?.selection.generation??-1)>pending[s]!?NAMES[s]+": selection superseded":
   health[s]?.selection.state==="rejected"?NAMES[s]+": "+(health[s]?.selection.reason||"Rejected"):null).filter(Boolean);
  if(errors.length)setMessage(errors.join(" · "));
  setPending(p=>{const next={...p};done.forEach(s=>delete next[s]);return next;});
 },[charts,health,pending]);
 useEffect(()=>{const esc=(e:KeyboardEvent)=>{if(e.key==="Escape")setExpanded(null);};window.addEventListener("keydown",esc);return()=>window.removeEventListener("keydown",esc);},[]);
 const apply=async(slots:readonly Slot[],s:string,t:string)=>{
  setMessage("");if(!s.trim()){setMessage("Enter an exact broker symbol.");return;}
  const results=await Promise.allSettled(slots.map(async slot=>{
   const current=await api<Selection>("/api/demo/"+slot+"/selection");
   const result=await api<Selection>("/api/demo/"+slot+"/selection",{symbol:s,timeframe:t,expected_generation:current.generation});
   setPending(p=>({...p,[slot]:result.generation}));
  }));
  const failures=results.flatMap((r,i)=>r.status==="rejected"?[NAMES[slots[i]]+": "+String(r.reason?.message||r.reason)]:[]);
  if(failures.length)setMessage(failures.join(" · "));
 };
 const choose=(slot:Slot,s:string,t:string)=>{if(sync){setSymbol(s);setTf(t);void apply(SLOTS,s,t);}else void apply([slot],s,t);};
 const count=panels.filter(p=>p.connected).length;
 const aligned=synchronized&&SLOTS.every(s=>health[s]?.connected&&health[s]?.tick_fresh);
 return <>
  <div className="qt-global"><div><strong>Trading Studio</strong> <span className="cc-badge">DEMO ONLY</span></div>
   <span>Launcher {launcher} · {count}/4 connected · {transport}</span>
   <div className="qt-actions"><button className={!sync?"active":""} onClick={()=>setSync(false)}>Independent</button>
    <button className={sync?"active":""} onClick={()=>{setSync(true);setSymbol(charts.wyckoff?.symbol||"");setTf(charts.wyckoff?.timeframe||"M15");}}>Sync mode</button>
    <span className={"qt-state "+(aligned?"live":"")}>{aligned?"Bars aligned":"Not synchronized"}</span></div>
   <div className="qt-actions"><input aria-label="Exact broker symbol for all terminals" placeholder="Exact broker symbol" value={symbol} onChange={e=>setSymbol(e.target.value)}/>
    <select aria-label="Timeframe for all terminals" value={tf} onChange={e=>setTf(e.target.value)}>{frames.map(t=><option key={t.name}>{t.name}</option>)}</select>
    <button onClick={()=>void apply(SLOTS,symbol,tf)}>Apply to all</button></div>
  </div>
  {message&&<div className="alert" role="status">{message}</div>}
  <div className="qt-grid">{SLOTS.map(slot=><Terminal key={slot} slot={slot} frames={frames} panel={panels.find(p=>p.slot===slot)} chart={charts[slot]} health={health[slot]}
   clock={clock} pending={pending[slot]} expanded={expanded===slot} onExpand={()=>setExpanded(expanded===slot?null:slot)} onSelect={choose} onControl={onControl}/>)}</div>
 </>;
}
