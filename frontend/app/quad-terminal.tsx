"use client";
import {memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState} from "react";
import type {PointerEvent as ReactPointerEvent} from "react";
import {advanceFence,countdown,freshFeed} from "./quad-time";
import AccountManager from "./account-manager";
import SignalCard from "./signal-insight";
import type {SignalSnapshot,Highlight} from "./signal-insight";
import type {BotSnapshot,BotEnvelope} from "./bot-types";
import {botApi,botPath} from "./bot-client";
import {BotControlPanel,BOT_TABS,type BotTab} from "./bot-control-panel";
import {BotChartOverlay,BotChartToggles} from "./bot-chart-overlay";
import {BotStatus} from "./bot-status";
import {matchesBotSession} from "./bot-status-text";
import type {SessionFence} from "./quad-time";
import {applyReactionDelta,type ReactionSnapshot,type ReactionDelta,sameReactionScope} from "./reaction-types";
import {ReactionOverlay,reactionZones} from "./reaction-overlay";
import {chartColumns,chartPriceRange,labelLeft} from "./chart-layout";
import ReactionPanel from "./reaction-panel";
const SLOTS = ["wyckoff","smc","elliott","hybrid"] as const;
type Slot = typeof SLOTS[number];
const NAMES:Record<Slot,string> = {wyckoff:"Wyckoff",smc:"Smart Money Concepts",elliott:"Elliott Wave",hybrid:"Hybrid"};
type Frame = {name:string;seconds:number|null};
const CATEGORIES = ["All","Favorites","Recent","Forex","Metals","Indices","Energies","Crypto","Stocks","Other"];
type Row = Record<string,unknown>;
type Bar = {time:number;open:number;high:number;low:number;close:number;tick_volume:number;real_volume:number};
type Event = {time:string;kind:string;price:number;detail:string;zone_low?:number|null;zone_high?:number|null};
type Tick = {bid:number|null;ask:number|null;last:number|null;source_time_msc:number|null;received_at_msc:number|null};
type ChartData = {type:string;slot:Slot;symbol:string;timeframe:string;generation:number;stream_id:string;stream_epoch:number;sequence:number;
 chart_revision:number|null;closed_bar?:Bar;worker_published_at_ms?:number;api_published_at_ms?:number;client_received_ms?:number;client_received_perf?:number;new_tick?:boolean;digits:number;point:number;price_basis:string;max_tick_age_sec:number;worker_connected?:boolean;tick_fresh?:boolean;closed_bars:Bar[];forming_bar:Bar|null;
 tick:Tick|null;events:Event[];market_state:string;time_basis?:string|null;expected_bar_close_time_msc:number|null;published_at_ms:number};
type Selection = {generation:number;state:string;reason?:string|null;symbol?:string;timeframe?:string};
type Heartbeat = {type:"heartbeat";slot:Slot;connected:boolean;tick_fresh:boolean;selection:Selection;published_at_ms:number};
type SymbolInfo = {symbol:string;description:string;category:string;digits:number;trade_mode:number;visible:boolean};
export type Panel = {slot:string;account_mode?:"DEMO"|"REAL_READ_ONLY";account_alias?:string;masked_login?:string;broker_server?:string;market_data_verified?:boolean;storage_match:boolean;demo_verified?:boolean;terminal_process?:string;stream_id?:string;stream_epoch?:number;generation?:number;connection_state?:string;market_state?:string;strategy_state?:string;entry_allowed?:boolean;connected:boolean;state:string;armed?:boolean;requested:boolean;start_ready:boolean;tick_fresh:boolean;
 symbol?:string;timeframe?:string;currency?:string;balance?:number;equity?:number;floating_pnl?:number;drawdown_pct?:number;
 portfolio_state?:string;portfolio_updated_at?:number;
 reason?:string;reconciliation_required?:boolean;account_details?:Row;positions_data?:Row[]|null;orders_data?:Row[]|null;
 history_data?:Row[]|null;strategy_history_data?:Row[]|null;risk?:Row;target?:number;last_bar?:string;trade_ready?:boolean};
type StreamState = Partial<Record<Slot,ChartData>>;
type Health = Partial<Record<Slot,{connected:boolean;tick_fresh:boolean;at:number;selection:Selection;server:number;perf:number;stream_id?:string;stream_epoch:number;generation:number}>>;
export type Status = {panels:Panel[];synchronized:boolean;start_all_ready:boolean};
const fmt = (v:unknown,d=2) => typeof v==="number" && Number.isFinite(v) ? v.toLocaleString("en-US",{minimumFractionDigits:d,maximumFractionDigits:d}) : "—";
async function api<T>(path:string, body?:unknown, signal?:AbortSignal):Promise<T> {
 const r=await fetch("/backend"+path,{cache:"no-store",signal,...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Studio-Control":"local-demo"},body:JSON.stringify(body)})});
 const data=await r.json(); if(!r.ok)throw Error(typeof data.detail==="string"?data.detail:"Request failed");return data as T;
}

function isSlot(s:string):s is Slot {return (SLOTS as readonly string[]).includes(s);}


function useMarketStream(onPanel:(p:Panel)=>void,onSummary:(s:boolean,r:boolean)=>void){
 const [charts,setCharts]=useState<StreamState>({});
 const [health,setHealth]=useState<Health>({});
 const [insights,setInsights]=useState<Partial<Record<Slot,SignalSnapshot>>>({});
 const [reactions,setReactions]=useState<Partial<Record<Slot,ReactionSnapshot>>>({});
 const [bots,setBots]=useState<Partial<Record<Slot,BotSnapshot>>>({});
 const reactionLatest=useRef<Partial<Record<Slot,ReactionSnapshot>>>({});
 const [transport,setTransport]=useState("Connecting");
 const latest=useRef<StreamState>({});
 useEffect(()=>{
  let alive=true,open=false,timer:ReturnType<typeof setTimeout>|undefined,delay=1000;
  const fences:Partial<Record<Slot,SessionFence>>={};
  const requests:Partial<Record<Slot,AbortController>>={};
  const reactionRequests:Partial<Record<Slot,AbortController>>={};
  let fallback:AbortController|undefined;
  const switching=new Set<Slot>();
  const switchTimers:Partial<Record<Slot,ReturnType<typeof setTimeout>>>={};
  const fence=(slot:Slot,epoch:number,stream:string|undefined,generation:number)=>{
   const old=fences[slot],next=advanceFence(old,epoch,stream,generation);
   if(!next)return false;
   if(next!==old){
    fences[slot]=next;requests[slot]?.abort();delete requests[slot];
    reactionRequests[slot]?.abort();delete reactionRequests[slot];
    clearReaction(slot);
    clearBot(slot);
   }
   return true;
  };
  const clearInsight=(slot:Slot)=>setInsights(v=>{if(!v[slot])return v;const next={...v};delete next[slot];return next;});
  function clearBot(slot:Slot){setBots(v=>{if(!v[slot])return v;const n={...v};delete n[slot];return n;});}
  function putReaction(slot:Slot,value?:ReactionSnapshot){
   const old=reactionLatest.current[slot];
   if(value&&old&&sameReactionScope(old,value)&&
     (value.zones_revision<old.zones_revision||value.reaction_sequence<old.reaction_sequence))return;
   const next={...reactionLatest.current};if(value)next[slot]=value;else delete next[slot];
   reactionLatest.current=next;setReactions(next);
  }
  function clearReaction(slot:Slot){if(reactionLatest.current[slot])putReaction(slot);}
  const recoverReaction=async(slot:Slot)=>{
   if(switching.has(slot)||reactionRequests[slot])return;
   const ctl=new AbortController();reactionRequests[slot]=ctl;
   const version=fences[slot]?.version||0;
   try{
    const d=await api<ReactionSnapshot|null>("/api/demo/"+slot+"/reactions",undefined,ctl.signal);
    if(alive&&!ctl.signal.aborted&&version===(fences[slot]?.version||0)&&d&&
      fence(slot,d.stream_epoch,d.stream_id,d.generation))putReaction(slot,d);
   }catch{}finally{if(reactionRequests[slot]===ctl)delete reactionRequests[slot];}
  };
  const clearSlot=(slot:Slot)=>{
   clearBot(slot);
   clearInsight(slot);
   clearReaction(slot);reactionRequests[slot]?.abort();delete reactionRequests[slot];
   if(latest.current[slot]){const next={...latest.current};delete next[slot];latest.current=next;setCharts(next);}
   requests[slot]?.abort();delete requests[slot];
   setHealth(v=>{const next={...v};delete next[slot];return next;});
  };
  const commit=(d:ChartData)=>{
   if(switching.has(d.slot)||!fence(d.slot,d.stream_epoch,d.stream_id,d.generation))return;
   const old=latest.current[d.slot];
   if(old&&old.stream_epoch===d.stream_epoch&&old.stream_id===d.stream_id&&
      old.generation===d.generation&&old.sequence>d.sequence)return;
   latest.current={...latest.current,[d.slot]:d};setCharts(latest.current);
  };
  const recover=async(slot:Slot)=>{
   if(switching.has(slot)||requests[slot])return;
   const ctl=new AbortController();requests[slot]=ctl;
   const version=fences[slot]?.version||0;
   try{
    const d=await api<ChartData|null>("/api/demo/"+slot+"/chart",undefined,ctl.signal);
    if(alive&&!ctl.signal.aborted&&version===(fences[slot]?.version||0)&&d){
     commit({...d,client_received_ms:Date.now(),client_received_perf:performance.now()});
    }
   }catch{}finally{if(requests[slot]===ctl)delete requests[slot];}
  };
  const poll=async()=>{
   timer=undefined;fallback?.abort();const ctl=new AbortController();fallback=ctl;
   const versions=Object.fromEntries(SLOTS.map(s=>[s,fences[s]?.version||0]));
   try{
    const status=await api<Status>("/api/demo/status",undefined,ctl.signal);
    if(alive&&!open&&!ctl.signal.aborted){
     for(const p of status.panels)if(isSlot(p.slot)&&!switching.has(p.slot)&&versions[p.slot]===(fences[p.slot]?.version||0)){
      if(p.state==="SWITCH_PENDING"||p.state==="PROFILE_MISMATCH"){clearSlot(p.slot);onPanel(p);}
      else if(fence(p.slot,p.stream_epoch||0,p.stream_id,p.generation||0))onPanel(p);
     }
     onSummary(status.synchronized,status.start_all_ready);
     await Promise.all(SLOTS.map(async slot=>{
      if(switching.has(slot))return;
      await recover(slot);
      await recoverReaction(slot);
      try{const b=await botApi<BotEnvelope>(botPath(slot,"/bot"));
       if(!ctl.signal.aborted&&!switching.has(slot)&&b.snapshot&&fence(slot,b.snapshot.stream_epoch,b.snapshot.stream_id,b.snapshot.generation))
        setBots(v=>({...v,[slot]:b.snapshot!}));
       else if(!b.snapshot)clearBot(slot);
      }catch{clearBot(slot);}
      try{const v=await api<SignalSnapshot|null>("/api/demo/"+slot+"/signal",undefined,ctl.signal);
       if(!ctl.signal.aborted&&!switching.has(slot)){if(v&&fence(slot,v.stream_epoch||0,v.stream_id,v.generation||0))
        setInsights(old=>({...old,[slot]:v}));else if(!v)clearInsight(slot);}
      }catch{}
     }));
    }
   }catch{}
   if(alive&&!open){timer=setTimeout(poll,delay);delay=Math.min(15000,delay*2);}
  };
  const switchRequested=(event:globalThis.Event)=>{
   const slot=(event as CustomEvent<{slot:string}>).detail?.slot;
   if(!slot||!isSlot(slot))return;
   switching.add(slot);clearSlot(slot);
   onPanel({slot,storage_match:true,connected:false,state:"SWITCH_PENDING",requested:false,start_ready:false,tick_fresh:false});
   const check=async()=>{
    try{
     const result=await api<{switch:{phase:string}|null}>("/api/demo/"+slot+"/account-switch-status");
     if(!alive)return;
     if(result.switch&&["APPLIED","REJECTED","LOGIN_REQUIRED"].includes(result.switch.phase)){
      const status=await api<Status>("/api/demo/status");
      if(!alive)return;
      const panel=status.panels.find(p=>p.slot===slot);
      if(panel){
       if(panel.stream_id)fence(slot,panel.stream_epoch||0,panel.stream_id,panel.generation||0);
       onPanel(panel);switching.delete(slot);void recover(slot);return;
      }
     }
    }catch{}
    if(alive)switchTimers[slot]=setTimeout(check,1500);
   };
   if(switchTimers[slot])clearTimeout(switchTimers[slot]);
   switchTimers[slot]=setTimeout(check,1000);
  };
  window.addEventListener("studio-account-switch",switchRequested);
  const source=new EventSource("/backend/api/demo/stream");
  source.onopen=()=>{if(!alive)return;open=true;delay=1000;setTransport("SSE");fallback?.abort();if(timer)clearTimeout(timer);};
  source.onerror=()=>{if(!alive)return;open=false;setHealth({});onSummary(false,false);setTransport("Polling fallback");if(!timer)timer=setTimeout(poll,delay);};
  source.onmessage=(message)=>{
   const received=Date.now(),perf=performance.now();
   if(!alive)return;
   try{
    const d=JSON.parse(message.data);
    if(d.type==="summary"){onSummary(!!d.synchronized,!!d.start_all_ready);return;}
    if(!isSlot(d.slot))return;
    const slot=d.slot as Slot;
    if(switching.has(slot))return;
    if(d.type==="bot_status"){
     if(!fence(slot,d.stream_epoch||0,d.stream_id,d.generation||0))return;
     if(!d.data){clearBot(slot);return;}
     setBots(v=>({...v,[slot]:d.data as BotSnapshot}));return;
    }
    if(d.type==="trade_update"||d.type==="learning_update"||d.type==="trade_journey_update"||d.type==="style_evaluation_update"){
     if(fence(slot,d.stream_epoch||0,d.stream_id,d.generation||0))
      window.dispatchEvent(new CustomEvent("studio-bot-journal",{detail:{slot,type:d.type}}));
     return;
    }
    if(d.type==="reaction_update"){
     if(!d.data){clearReaction(slot);return;}
     const v=d.data as ReactionSnapshot|ReactionDelta;
     if(!fence(slot,v.stream_epoch,v.stream_id,v.generation))return;
     if(d.snapshot){putReaction(slot,v as ReactionSnapshot);return;}
     const old=reactionLatest.current[slot],next=applyReactionDelta(old,v as ReactionDelta);
     if(!next){void recoverReaction(slot);return;}
     putReaction(slot,next);return;
    }
    if(d.type==="signal_update"){
     if(!d.data){clearInsight(slot);return;}
     if(!fence(slot,d.data.stream_epoch||0,d.data.stream_id,d.data.generation||0))return;
     setInsights(v=>({...v,[slot]:d.data as SignalSnapshot}));return;
    }
    if(d.type==="selection_ack"||d.type==="market_status"){
     if(!fence(slot,d.stream_epoch||0,d.stream_id,d.generation||0))return;
     if(d.type==="selection_ack")setHealth(v=>{
      const h=v[slot];return h&&h.stream_epoch===d.stream_epoch&&h.generation===d.generation
       ?{...v,[slot]:{...h,selection:d.data as Selection}}:v;
     });
     return;
    }
    if(d.type==="heartbeat"||d.type==="account"){
     if(d.type==="account"&&(d.data?.state==="SWITCH_PENDING"||d.data?.state==="PROFILE_MISMATCH")){clearSlot(slot);onPanel(d.data as Panel);return;}
     if(!fence(slot,d.stream_epoch||0,d.stream_id,d.generation||0))return;
     if(d.type==="account"){if(!d.data.connected)clearBot(slot);onPanel(d.data as Panel);return;}
     const h=d as Heartbeat & {stream_epoch:number;stream_id?:string;generation:number;api_published_at_ms:number};
     setHealth(v=>({...v,[slot]:{connected:!!h.connected,tick_fresh:!!h.tick_fresh,at:perf,
      selection:h.selection,server:h.api_published_at_ms,perf,stream_epoch:h.stream_epoch,
      stream_id:h.stream_id,generation:h.generation}}));return;
    }
    const c={...d,client_received_ms:received,client_received_perf:perf} as ChartData;
    if(c.type==="snapshot"){commit(c);return;}
    if(!["tick","forming_bar","closed_bar","market_heartbeat"].includes(c.type))return;
    const old=latest.current[slot];
    if(!fence(slot,c.stream_epoch,c.stream_id,c.generation))return;
    if(old&&old.stream_epoch===c.stream_epoch&&old.stream_id===c.stream_id&&old.generation===c.generation&&c.sequence<=old.sequence)return;
    if(!old||old.stream_epoch!==c.stream_epoch||old.stream_id!==c.stream_id||old.generation!==c.generation||
       old.sequence+1!==c.sequence||(c.type!=="closed_bar"&&old.chart_revision!==c.chart_revision)){
     void recover(slot);return;
    }
    if(c.type==="closed_bar"){
     if(!c.closed_bar||old.forming_bar?.time!==c.closed_bar.time){void recover(slot);return;}
     commit({...old,...c,closed_bars:[...old.closed_bars.filter(b=>b.time<c.closed_bar!.time),c.closed_bar].slice(-300),events:c.events||[]});
    }else{
     const same=JSON.stringify(old.forming_bar)===JSON.stringify(c.forming_bar);
     commit({...old,...c,forming_bar:same?old.forming_bar:c.forming_bar,closed_bars:old.closed_bars,events:old.events});
    }
   }catch{}
  };
  const resync=()=>{if(document.visibilityState==="visible"){
   SLOTS.forEach(slot=>{void recover(slot);void recoverReaction(slot);});if(!open&&!timer)timer=setTimeout(poll,0);
  }};
  window.addEventListener("focus",resync);document.addEventListener("visibilitychange",resync);
  return()=>{alive=false;source.close();fallback?.abort();if(timer)clearTimeout(timer);
   window.removeEventListener("studio-account-switch",switchRequested);
   SLOTS.forEach(s=>{if(switchTimers[s])clearTimeout(switchTimers[s]);});
   SLOTS.forEach(s=>{requests[s]?.abort();reactionRequests[s]?.abort();});window.removeEventListener("focus",resync);document.removeEventListener("visibilitychange",resync);};
 },[onPanel,onSummary]);
 return {charts,health,insights,reactions,bots,transport};
}

const timeFormats=new Map<string,Intl.DateTimeFormat>();
function timeText(ms:number,zone:string,short=false){
 const key=zone+String(short);
 let format=timeFormats.get(key);
 if(!format){format=new Intl.DateTimeFormat("en-GB",{timeZone:zone,month:short?undefined:"2-digit",day:short?undefined:"2-digit",
  hour:"2-digit",minute:"2-digit",second:short?"2-digit":undefined,hourCycle:"h23"});timeFormats.set(key,format);}
 return format.format(new Date(ms));
}
const CandleMarks=memo(function CandleMarks({bars,first,step,left,y}:{
 bars:Bar[];first:number;step:number;left:number;y:(v:number)=>number}){
 return <g>{bars.map((b,j)=>{
  const x=left+step*(first+j+.5),color=b.close>=b.open?"#26c6a0":"#ef647e";
  return <g key={b.time}><line x1={x} x2={x} y1={y(b.high)} y2={y(b.low)} stroke={color}/>
   <rect x={x-step*.34} width={Math.max(1,step*.68)} y={Math.min(y(b.open),y(b.close))}
    height={Math.max(1,Math.abs(y(b.open)-y(b.close)))} fill={color}/></g>;
 })}</g>;
});
function CountdownText({data,svg=false,x=0,y=0}:{data?:ChartData;svg?:boolean;x?:number;y?:number}){
 const [now,setNow]=useState(()=>typeof performance==="undefined"?0:performance.now());
 useEffect(()=>{if(!data?.expected_bar_close_time_msc)return;
  const t=setInterval(()=>setNow(performance.now()),500);return()=>clearInterval(t);
 },[data?.expected_bar_close_time_msc]);
 const text=data?.expected_bar_close_time_msc&&data.api_published_at_ms!=null&&data.client_received_perf!=null
  ?countdown(data.expected_bar_close_time_msc,data.api_published_at_ms,data.client_received_perf,now,data.timeframe):"—";
 return svg?<text x={x} y={y} fill="#a9f5dd" fontSize="10">{text==="Awaiting next bar"?"Awaiting":text}</text>:<b>{text}</b>;
}
const Chart=memo(function Chart({data,live,expanded,onExpand,highlight,positions,currency,reaction,onReaction,bot}:{data?:ChartData;live:boolean;expanded:boolean;onExpand:()=>void;highlight?:Highlight;positions?:Row[]|null;currency?:string;reaction?:ReactionSnapshot;onReaction:(id:string)=>void;bot?:BotSnapshot}){
 const [count,setCount]=useState(55),[offset,setOffset]=useState(0),[hover,setHover]=useState<{x:number;y:number}|null>(null);
 const [kind,setKind]=useState("Candles"),[overlay,setOverlay]=useState(true),[quotes,setQuotes]=useState(false),[showPositions,setShowPositions]=useState(true),[zone,setZone]=useState("UTC"),[auto,setAuto]=useState(true);
 const [showZones,setShowZones]=useState(true),[showEarly,setShowEarly]=useState(true),
  [showConfirmed,setShowConfirmed]=useState(true),[showEnded,setShowEnded]=useState(false);
 const [botZones,setBotZones]=useState(true),[botCandidates,setBotCandidates]=useState(true),[botPlans,setBotPlans]=useState(true);
 const svg=useRef<SVGSVGElement>(null), drag=useRef<{x:number;offset:number}|null>(null);
 const lastBar=useRef<number|undefined>(undefined);
 useEffect(()=>{
  const t=data?.forming_bar?.time;
  if(t!=null&&lastBar.current!=null&&t>lastBar.current&&!auto)setOffset(v=>v+1);
  lastBar.current=t;
 },[data?.forming_bar?.time,auto]);
 const reset=useCallback(()=>{setCount(55);setOffset(0);setHover(null);setAuto(true);},[]);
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
 },[data?.closed_bars,data?.forming_bar]);
 useEffect(()=>{
  if(!highlight)return;
  const i=all.findIndex(b=>b.time===Date.parse(highlight.barTime));
  if(i<0)return;
  setOffset(Math.max(0,Math.min(all.length-count,all.length-1-i-Math.floor(count/2))));setAuto(false);
 },[highlight,data?.stream_id,data?.generation]);
 const safeOffset=Math.min(Math.max(0,all.length-count),offset);
 const end=all.length-safeOffset,start=Math.max(0,end-count),bars=useMemo(()=>all.slice(start,end),[all,start,end]);
 const [size,setSize]=useState({width:800,height:280});
 useLayoutEffect(()=>{
  const el=svg.current;if(!el)return;
  const measure=()=>{const rect=el.getBoundingClientRect();
   if(rect.width>0&&rect.height>0)setSize(old=>{
    const width=Math.round(rect.width),height=Math.round(rect.height);
    return old.width===width&&old.height===height?old:{width,height};
   });
  };
  measure();const observer=new ResizeObserver(measure);observer.observe(el);return()=>observer.disconnect();
 },[!!bars.length,expanded]);
 const W=size.width,H=size.height,T=14,B=27;
 const {left:L,right:P,axis:R,step}=chartColumns(W,bars.length);
 const price=data?.price_basis==="last"?data.tick?.last:data?.price_basis==="bid"?data.tick?.bid:data?.forming_bar?.close;
 const rawLo=bars.length?Math.min(...bars.map(b=>b.low)):0,rawHi=bars.length?Math.max(...bars.map(b=>b.high)):1;
 const levels:{low:number;high:number}[]=[];
 const addLevel=(v:unknown)=>{if(typeof v==="number"&&Number.isFinite(v)&&v>0)levels.push({low:v,high:v});};
 addLevel(price);
 if(showZones)for(const z of reactionZones(reaction,price??(rawLo+rawHi)/2,showEnded))levels.push(z);
 if(bot&&bot.symbol===data?.symbol){
  if(botZones&&bot.zone)levels.push(bot.zone);
  if(botPlans&&bot.plan){addLevel(bot.plan.expected_entry);addLevel(bot.plan.stop_loss);addLevel(bot.plan.take_profit);}
  if(botPlans)for(const p of bot.position_management?.positions||[]){addLevel(p.entry);addLevel(p.current_sl);addLevel(p.tp);}
 }
 if(showPositions)for(const p of positions||[])if(p.symbol===data?.symbol){addLevel(p.price_open);addLevel(p.sl);addLevel(p.tp);}
 const {low:lo,high:hi}=chartPriceRange(rawLo,rawHi,levels,data?.point??1);
 const closedVisible=useMemo(()=>data?.closed_bars.slice(start,Math.min(end,data.closed_bars.length))||[],
  [data?.closed_bars,start,end]);
 const formingVisible=useMemo(()=>data?.forming_bar&&bars.length>closedVisible.length?[data.forming_bar]:[],
  [data?.forming_bar,bars.length,closedVisible.length]);
 const y=(v:number)=>T+(hi-v)/(hi-lo)*(H-T-B);
 const x=(i:number)=>L+step*(i+.5);
 const coords=(e:ReactPointerEvent<SVGSVGElement>)=>{const r=e.currentTarget.getBoundingClientRect();return {x:(e.clientX-r.left)*W/r.width,y:(e.clientY-r.top)*H/r.height};};
 const move=(e:ReactPointerEvent<SVGSVGElement>)=>{
  const p=coords(e);setHover(p);
  if(drag.current){const next=Math.max(0,Math.min(Math.max(0,all.length-count),drag.current.offset+Math.round((p.x-drag.current.x)/step)));
   setOffset(next);setAuto(next===0);}
 };
 const index=hover?Math.max(0,Math.min(bars.length-1,Math.floor((hover.x-L)/step))):-1;
 const selected=bars[index];
 const digits=data?.digits??2;
 const timer=!!(live&&data?.expected_bar_close_time_msc);
 const reactionLayer={data:reaction,times:bars.map(b=>b.time),bars,left:L,right:P,top:T,bottom:H-B,step,y,
  price:price??(lo+hi)/2,close:data?.expected_bar_close_time_msc,showZones,showEarly,showConfirmed,showEnded,onOpen:onReaction};
 const positionLevels=(showPositions&&data&&bars.length?positions||[]:[]).flatMap((p,i)=>{
  if(p.symbol!==data?.symbol)return [];
  const side=typeof p.side==="string"?p.side:p.type===0?"BUY":p.type===1?"SELL":"POSITION";
  const entry=typeof p.price_open==="number"?p.price_open:NaN;
  const profit=typeof p.profit==="number"?p.profit:null;
  const name=side+" "+(typeof p.volume==="number"?p.volume+" lot":"");
  return ([{kind:"ENTRY",value:entry,color:"#72b7ff",label:name+(profit!=null?" · "+(profit>0?"+":"")+fmt(profit)+" "+(currency||""):"")},
   {kind:"SL",value:p.sl,color:"#ef7182",label:name+" SL"},
   {kind:"TP",value:p.tp,color:"#46cba3",label:name+" TP"}])
   .filter((l):l is typeof l & {value:number}=>typeof l.value==="number"&&Number.isFinite(l.value)&&l.value>0)
   .map(l=>({...l,key:String(p.ticket??i)+l.kind}));
 });
 const outside=positionLevels.filter(l=>l.value<lo||l.value>hi);
 const line=(v:number|null|undefined,color:string,label:string)=>v!=null&&Number.isFinite(v)&&v>=lo&&v<=hi&&
  <g key={label}><line x1={L} x2={P} y1={y(v)} y2={y(v)} stroke={color} strokeDasharray="5 3"/>
   <rect x={P} y={Math.max(T,Math.min(H-B-18,y(v)-9))} width={R} height={18} fill={color}/>
   <text x={P+4} y={Math.max(T+13,Math.min(H-B-5,y(v)+4))} fill="#081018" fontSize="11">{fmt(v,digits)}</text></g>;
 return <div className="qt-chart">
  <div className="qt-chart-tools">
   <select aria-label="Chart type" value={kind} onChange={e=>setKind(e.target.value)}><option>Candles</option><option>Line</option></select>
   <button onClick={()=>setCount(v=>Math.max(15,Math.round(v*.8)))} aria-label="Zoom in">＋</button>
   <button onClick={()=>setCount(v=>Math.min(300,Math.round(v*1.2)))} aria-label="Zoom out">−</button>
   <button onClick={reset}>Fit / Reset</button>
   <label><input type="checkbox" checked={overlay} onChange={e=>setOverlay(e.target.checked)}/> Signals</label>
   <label><input type="checkbox" checked={showZones} onChange={e=>setShowZones(e.target.checked)}/> Vùng phân tích</label>
   <label><input type="checkbox" checked={showEarly} onChange={e=>setShowEarly(e.target.checked)}/> Tín hiệu sớm</label>
   <label><input type="checkbox" checked={showConfirmed} onChange={e=>setShowConfirmed(e.target.checked)}/> Tín hiệu xác nhận</label>
   <label><input type="checkbox" checked={showEnded} onChange={e=>setShowEnded(e.target.checked)}/> Vùng đã kết thúc</label>
   <label><input type="checkbox" checked={quotes} onChange={e=>setQuotes(e.target.checked)}/> Bid/Ask</label>
   <label><input type="checkbox" checked={showPositions} onChange={e=>setShowPositions(e.target.checked)}/> Positions</label>
   {bot&&<BotChartToggles zones={botZones} setZones={setBotZones} candidates={botCandidates} setCandidates={setBotCandidates}
    plans={botPlans} setPlans={setBotPlans}/>}
   <label><input type="checkbox" checked={auto} onChange={e=>{setAuto(e.target.checked);if(e.target.checked)setOffset(0);}}/> Auto-scroll</label>
   <select aria-label="Time axis" disabled={data?.time_basis!=="verified"} value={zone} onChange={e=>setZone(e.target.value)}><option value="UTC">{data?.time_basis==="verified"?"UTC":"Epoch display"}</option><option value="Asia/Ho_Chi_Minh">Vietnam</option></select>
   <button onClick={onExpand}>{expanded?"Collapse":"Expand"}</button>
  </div>
  {!bars.length?<div className="qt-empty">Waiting for verified MT5 history</div>:
  <svg ref={svg} viewBox={"0 0 "+W+" "+H} preserveAspectRatio="none" className="qt-svg" role="img" aria-label="Interactive MT5 price chart"
   onPointerMove={move} onPointerLeave={()=>{setHover(null);drag.current=null;}}
   onPointerDown={e=>{drag.current={x:coords(e).x,offset:safeOffset};e.currentTarget.setPointerCapture(e.pointerId);}}
   onPointerUp={e=>{drag.current=null;if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId);}}>
   <defs><clipPath id={"plot-"+data?.slot}><rect x={L} y={T} width={P-L} height={H-T-B}/></clipPath></defs>
   {[0,1,2,3,4].map(i=>{const v=hi-i*(hi-lo)/4;return <g key={i}><line x1={L} x2={P} y1={y(v)} y2={y(v)} className="qt-gridline"/><text x={P+6} y={y(v)+4} className="qt-axis">{fmt(v,digits)}</text></g>;})}
   <g clipPath={"url(#plot-"+data?.slot+")"}>
   <ReactionOverlay {...reactionLayer} layer="zones"/>
   <BotChartOverlay bot={bot} symbol={data?.symbol} timeframe={data?.timeframe} times={bars.map(b=>b.time)}
    left={L} right={P} step={step} y={y} top={T} bottom={H-B} low={lo} high={hi} close={data?.expected_bar_close_time_msc}
    zones={botZones} candidates={botCandidates} plans={botPlans}/>
   {highlight&&bars.map((b,i)=>b.time===Date.parse(highlight.barTime)&&<rect key="highlight" x={x(i)-step/2} y={T}
     width={step} height={H-T-B} fill="#f5c76c" opacity=".18"/>)}
   {highlight&&highlight.levels.map((l,i)=>{
     const j=bars.findIndex(b=>b.time===Date.parse(l.confirmed_bar_time||highlight.barTime));
     if(j<0||l.low<lo||l.low>hi)return null;
     return <g key={i}><line x1={x(j)} x2={P} y1={y(l.low)} y2={y(l.low)} stroke="#e9b85e" strokeDasharray="4 3"/>
      {l.high!=null&&l.high>=l.low&&l.high<=hi&&<rect x={x(j)} y={y(l.high)} width={P-x(j)}
       height={Math.max(1,y(l.low)-y(l.high))} fill="#e9b85e" opacity=".12"/>}</g>;
   })}
   {kind==="Line"?<polyline points={bars.map((b,i)=>x(i)+","+y(b.close)).join(" ")} fill="none" stroke="#26c6a0" strokeWidth="2"/>:
    <><CandleMarks bars={closedVisible} first={0} step={step} left={L} y={y}/>
     <CandleMarks bars={formingVisible} first={closedVisible.length} step={step} left={L} y={y}/></>}
   {overlay&&(data?.events||[]).map((ev,i)=>{const j=bars.findIndex(b=>b.time===Date.parse(ev.time));if(j<0||!Number.isFinite(ev.price)||ev.price<lo||ev.price>hi)return null;
    const lx=labelLeft(x(j)+4,ev.kind.length*6+4,L,P);
    return <g key={i}><circle cx={x(j)} cy={y(ev.price)} r="3.5" fill="#76b8ff"/><text x={lx} y={Math.max(T+11,Math.min(H-B-3,y(ev.price)-7))} fill="#a9d2ff" fontSize="11">{ev.kind}</text><title>{ev.detail}</title></g>;})}
   <ReactionOverlay {...reactionLayer} layer="markers"/>
   </g>
   {line(price,"#26c6a0","price")}
   {price!=null&&price>=lo&&price<=hi&&timer&&<g>
    <rect x={P} y={Math.min(H-B-17,y(price)+9)} width={R} height={16} fill="#17463d"/>
    <CountdownText data={data} svg x={P+4} y={Math.min(H-B-5,y(price)+21)}/></g>}{quotes&&line(data?.tick?.bid,"#6bbaff","bid")}{quotes&&line(data?.tick?.ask,"#efb768","ask")}
   {positionLevels.filter(l=>l.value>=lo&&l.value<=hi).map(l=>{
    const py=y(l.value),label=l.label.trim()+" · "+fmt(l.value,digits);
    const width=Math.min(P-L-8,Math.max(100,label.length*8+14));
    const ly=Math.max(T+10,Math.min(H-B-10,py));
    return <g key={l.key} pointerEvents="none"><line x1={L} x2={P} y1={py} y2={py} stroke={l.color} strokeWidth="2" strokeDasharray={l.kind==="ENTRY"?"8 3":"4 4"}/>
     <rect x={L+3} y={ly-10} width={width} height={20} rx="3" fill="#101a26" stroke={l.color}/>
     <text x={L+8} y={ly+4} fill={l.color} fontSize="12" fontWeight="600">{label}</text><title>{label}</title></g>;
   })}
   {[0,Math.floor(bars.length/2),bars.length-1].map((i,k)=>bars[i]&&<text key={k} x={x(i)} y={H-5} textAnchor={k===0?"start":k===2?"end":"middle"} className="qt-axis">{timeText(bars[i].time,data?.time_basis==="verified"?zone:"UTC")}</text>)}
   {hover&&selected&&<g><line x1={x(index)} x2={x(index)} y1={T} y2={H-B} stroke="#8799ad" strokeDasharray="3 3"/><line x1={L} x2={P} y1={Math.max(T,Math.min(H-B,hover.y))} y2={Math.max(T,Math.min(H-B,hover.y))} stroke="#8799ad" strokeDasharray="3 3"/></g>}
  </svg>}
  {!!outside.length&&<div className="qt-position-outside">{outside.map(l=><span key={l.key} style={{color:l.color}}>{l.value>hi?"↑":"↓"} {l.label} · {fmt(l.value,digits)} · ngoài khung</span>)}</div>}
  {bot&&bot.symbol===data?.symbol&&(botZones||botPlans)&&<div className="qt-chart-annotations" aria-label="Chú thích biểu đồ bot">
   {botZones&&(bot.zone?<span className="qt-chart-zone-key">Vùng bot · {bot.zone.direction} {bot.zone.kind} · {fmt(bot.zone.low,digits)} – {fmt(bot.zone.high,digits)}</span>:
    <span>Chưa có vùng bot</span>)}
   {botPlans&&(bot.plan?<span className="qt-chart-plan-key">Kế hoạch {bot.plan.entry_timeframe} · Entry {fmt(bot.plan.expected_entry,digits)} · SL {fmt(bot.plan.stop_loss,digits)} · TP {fmt(bot.plan.take_profit,digits)}</span>:
    <span>Chưa có kế hoạch vào lệnh</span>)}
  </div>}
  <div className="qt-chart-foot"><span>{selected?"O "+fmt(selected.open,digits)+" H "+fmt(selected.high,digits)+" L "+fmt(selected.low,digits)+" C "+fmt(selected.close,digits)+" · Tick vol "+selected.tick_volume:"Price "+fmt(price,digits)}</span><CountdownText data={live?data:undefined}/></div>
 </div>;
});

type CatalogPage = {symbols:SymbolInfo[];next_cursor:number|null;catalog_state:string;selectable:boolean;
 version?:string|null;reason?:string|null;updated_at?:number;retry_after_ms:number};
function SymbolPicker({slot,current,onPick,epoch,connected}:{slot:Slot;current?:string;onPick:(s:string)=>void;epoch?:number;connected:boolean}){
 const [open,setOpen]=useState(false),[query,setQuery]=useState(""),[category,setCategory]=useState("All");
 const [rows,setRows]=useState<SymbolInfo[]>([]),[cursor,setCursor]=useState<number|null>(null);
 const [state,setState]=useState("loading"),[reason,setReason]=useState(""),[updated,setUpdated]=useState<number|undefined>();
 const [refresh,setRefresh]=useState<string|null>(null),[refreshing,setRefreshing]=useState(false);
 const [favorites,setFavorites]=useState<SymbolInfo[]>([]),[recent,setRecent]=useState<SymbolInfo[]>([]);
 const request=useRef(0),pickIntent=useRef(0),controller=useRef<AbortController|null>(null),retryCount=useRef(0);
 const storage="quad-symbols-"+slot;
 useEffect(()=>{try{const x=JSON.parse(localStorage.getItem(storage)||"{}");setFavorites(x.favorites||[]);setRecent(x.recent||[]);}catch{}},[storage]);
 const save=(f:SymbolInfo[],r:SymbolInfo[])=>{setFavorites(f);setRecent(r);try{localStorage.setItem(storage,JSON.stringify({favorites:f,recent:r}));}catch{}};
 useEffect(()=>{
  if(!open)return;
  let alive=true,timer:ReturnType<typeof setTimeout>|undefined;
  retryCount.current=0;setRows([]);setCursor(null);setState("loading");setReason("");
  const load=async()=>{
   const id=++request.current;controller.current?.abort();const ctl=new AbortController();controller.current=ctl;
   try{
    const v=await api<CatalogPage>("/api/demo/"+slot+"/symbols?query="+encodeURIComponent(query)+"&category="+
     encodeURIComponent(category==="Favorites"||category==="Recent"?"All":category)+"&limit=50",undefined,ctl.signal);
    if(!alive||id!==request.current)return;
    setState(v.catalog_state);setReason(v.reason||"");setUpdated(v.updated_at);setRows(v.symbols);setCursor(v.next_cursor);
    if(refresh&&v.version===refresh){setRefresh(null);setRefreshing(false);}
    else if(v.catalog_state!=="ready"||refresh){
     setRefreshing(!!refresh);
     if(retryCount.current++<20)timer=setTimeout(load,Math.min(5000,v.retry_after_ms||3000));
     else {setRefreshing(false);setReason("Retry limit reached. Refresh to try again.");}
    }
   }catch(e){
    if(!alive||ctl.signal.aborted||id!==request.current)return;
    setState("error");setReason((e as Error).message);setRefreshing(false);
    if(retryCount.current++<5)timer=setTimeout(load,3000);
   }
  };
  timer=setTimeout(load,180);
  return()=>{alive=false;clearTimeout(timer);controller.current?.abort();request.current++;};
 },[open,query,category,slot,epoch,connected,refresh]);
 const more=async()=>{
  if(cursor==null)return;
  const id=++request.current;controller.current?.abort();const ctl=new AbortController();controller.current=ctl;
  try{
   const v=await api<CatalogPage>("/api/demo/"+slot+"/symbols?query="+encodeURIComponent(query)+"&category="+
    encodeURIComponent(category)+"&limit=50&cursor="+cursor,undefined,ctl.signal);
   if(id===request.current&&!ctl.signal.aborted){setRows(r=>[...r,...v.symbols]);setCursor(v.next_cursor);}
  }catch(e){if(!ctl.signal.aborted)setReason((e as Error).message);}
 };
 const doRefresh=async()=>{
  setRefreshing(true);setReason("");
  try{const r=await api<{version:string}>("/api/demo/"+slot+"/catalog-refresh",{});setRefresh(r.version);}
  catch(e){setRefreshing(false);setReason((e as Error).message);}
 };
 const shown=(category==="Favorites"?favorites:category==="Recent"?recent:rows).filter(s=>
  (s.symbol+" "+s.description).toLowerCase().includes(query.toLowerCase())||!(category==="Favorites"||category==="Recent"));
 const pick=async(s:SymbolInfo)=>{
  if(state!=="ready"||!connected)return;
  const intent=++pickIntent.current;
  try{await api("/api/demo/"+slot+"/symbol-info?symbol="+encodeURIComponent(s.symbol));
   if(intent!==pickIntent.current)return;
   save(favorites,[s,...recent.filter(x=>x.symbol!==s.symbol)].slice(0,30));setOpen(false);onPick(s.symbol);
  }catch(e){if(intent===pickIntent.current)setReason((e as Error).message);}
 };
 const star=(s:SymbolInfo)=>save(favorites.some(x=>x.symbol===s.symbol)?favorites.filter(x=>x.symbol!==s.symbol):[s,...favorites],recent);
 const label=refreshing?"Refreshing":state==="ready"?"Ready":state==="cached"?"Cached / Offline":
  state==="connection_required"?"Connection required":state==="error"?"Error":"Loading";
 return <div className="qt-picker">
  <button className="qt-symbol" onClick={()=>{pickIntent.current++;setOpen(!open);}} aria-expanded={open}>{current||"Select symbol"} ▾</button>
  {open&&<><button className="qt-dismiss" aria-label="Close symbol picker" onClick={()=>{pickIntent.current++;setOpen(false);}}/>
   <div className="qt-popover"><div className="qt-pop-head"><b>Broker instruments · {label}</b>
    <button disabled={!connected||state!=="ready"||refreshing} onClick={()=>void doRefresh()}>Refresh</button></div>
    {reason&&<p className="qt-muted" role="status">{reason}</p>}
    {state==="cached"&&updated&&<p className="qt-muted">Updated {new Date(updated*1000).toLocaleString()}</p>}
    <input autoFocus placeholder="Search symbol or description" value={query} onChange={e=>setQuery(e.target.value)}/>
    <div className="qt-categories">{CATEGORIES.map(c=><button key={c} className={category===c?"active":""} onClick={()=>setCategory(c)}>{c}</button>)}</div>
    <div className="qt-symbol-list">{shown.map(s=><div key={s.symbol}><button aria-label={"Favorite "+s.symbol} onClick={()=>star(s)}>{favorites.some(x=>x.symbol===s.symbol)?"★":"☆"}</button>
     <button className="qt-symbol-row" disabled={state!=="ready"||!connected} onClick={()=>void pick(s)}><b>{s.symbol}</b><small>{s.description} · {s.category} · Broker mode {s.trade_mode}</small></button></div>)}
     {!shown.length&&<p className="qt-muted">{state==="ready"?"No results":label}</p>}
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

function RealPositions({panel,current}:{panel?:Panel;current:boolean}){
 const ready=current&&panel?.portfolio_state==="READY"&&panel.positions_data!=null;
 const positions=ready?panel.positions_data!:[];
 return <section className="qt-real-positions" aria-label="Real account positions">
  <div className="qt-real-positions-head"><strong>Vị thế đang mở · Positions</strong>
   <span>{ready?positions.length+" vị thế":"Chưa có dữ liệu"} · Chỉ đọc</span></div>
  {!ready?<p className="qt-muted">Đang chờ dữ liệu tài khoản MT5 đã xác minh.</p>:
   !positions.length?<p className="qt-muted">Không có vị thế đang mở trên tài khoản này.</p>:
   <div className="qt-real-position-list">{positions.map((p,i)=><div className="qt-real-position" key={String(p.ticket??i)}>
    <div><b>{String(p.symbol??"—")}</b> <span>{String(p.side??"—")} · {String(p.volume??"—")} lot</span></div>
    <div>Giá mở <b>{String(p.price_open??"—")}</b> · Giá hiện tại <b>{String(p.price_current??"—")}</b></div>
    <div>P&amp;L <b className={typeof p.profit==="number"&&p.profit<0?"negative":"positive"}>{typeof p.profit==="number"?fmt(p.profit,2):"—"} {panel?.currency||""}</b></div>
   </div>)}</div>}
 </section>;
}

function WorkspaceTabs({slot,panel,chart,bot,focus}:{slot:Slot;panel?:Panel;chart?:ChartData;bot?:BotSnapshot;focus:(tf:string,time:number)=>void}){
 const real=panel?.account_mode==="REAL_READ_ONLY";
 const tabs=real?["Positions","Pending Orders",...BOT_TABS]:["Positions","Pending Orders","History","Signals","Journal","Risk & Settings",...BOT_TABS];
 const [tab,setTab]=useState("Positions"),[filter,setFilter]=useState("All instruments"),[scope,setScope]=useState("Account"),[journal,setJournal]=useState<Row[]|null>(null);
 useEffect(()=>{
  if(tab!=="Journal")return;
  let alive=true;const load=()=>api<Row[]>("/api/demo/"+slot+"/journal").then(v=>{if(alive)setJournal(v);}).catch(()=>{if(alive)setJournal(null);});
  void load();const timer=setInterval(load,10000);return()=>{alive=false;clearInterval(timer);};
 },[slot,tab]);
 const [history,setHistory]=useState<Row[]|null>(null),[cursor,setCursor]=useState<number|null>(null),[historyError,setHistoryError]=useState("");
 const historyRequest=useRef(0);
 const loadHistory=useCallback(async(offset=0)=>{
  const requestId=++historyRequest.current;
  try{
   const q=new URLSearchParams({scope:scope==="Account"?"account":"strategy",limit:"50",cursor:String(offset)});
   if(filter==="Selected instrument"&&chart?.symbol)q.set("symbol",chart.symbol);
   const result=await api<{rows:Row[];next_cursor:number|null}>("/api/demo/"+slot+"/broker-history?"+q);
   if(requestId!==historyRequest.current)return;
   setHistory(v=>offset?[...(v||[]),...result.rows]:result.rows);setCursor(result.next_cursor);setHistoryError("");
  }catch(e){if(requestId===historyRequest.current){setHistory(null);setCursor(null);setHistoryError((e as Error).message);}}
 },[scope,filter,chart?.symbol,slot,panel?.stream_id]);
 useEffect(()=>{
  if(tab!=="History")return;
  setHistory(null);setCursor(null);setHistoryError("");void loadHistory();
  const timer=setInterval(()=>void loadHistory(),30000);return()=>{historyRequest.current++;clearInterval(timer);};
 },[tab,loadHistory]);
 return <div className="qt-workspace">
  <div className="qt-tabs">{tabs.map(t=><button key={t} className={t===tab?"active":""} onClick={()=>setTab(t)}>{t}</button>)}</div>
  <div className="qt-tabbody">
   {panel?.connected&&<div key={slot+":"+panel.stream_id+":"+panel.symbol} hidden={!BOT_TABS.includes(tab as BotTab)}>
    <BotControlPanel slot={slot} tab={BOT_TABS.includes(tab as BotTab)?tab as BotTab:null} bot={bot} real={real}
     focus={focus} session={String(panel.stream_id)}/></div>}
   {BOT_TABS.includes(tab as BotTab)&&!panel?.connected&&<p className="qt-muted">Cần phiên MT5 đã xác minh.</p>}
   {tab==="Positions"&&<DataTable rows={panel?.positions_data} columns={["ticket","symbol","side","volume","price_open","price_current","sl","tp","profit","swap","time_utc"]}/>}
   {tab==="Pending Orders"&&<DataTable rows={panel?.orders_data} columns={["ticket","symbol","side","volume_current","price_open","sl","tp","time_utc"]}/>}
   {tab==="History"&&<><label className="qt-filter">History · 30 days <select aria-label="History scope" value={scope} onChange={e=>setScope(e.target.value)}><option>Account</option><option>Strategy Only</option></select> <select value={filter} onChange={e=>setFilter(e.target.value)}><option>All instruments</option><option>Selected instrument</option></select></label>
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

function latency(ms:number|null|undefined){
 return ms==null||!Number.isFinite(ms)?"N/A":ms<0?"Clock mismatch":fmt(ms,0)+"ms";
}
function FeedMetrics({chart,health}:{chart?:ChartData;health?:Health[Slot]}){
 const [now,setNow]=useState(()=>typeof performance==="undefined"?0:performance.now());
 const render=useRef<HTMLSpanElement>(null);
 useEffect(()=>{const t=setInterval(()=>setNow(performance.now()),1000);return()=>clearInterval(t);},[]);
 useLayoutEffect(()=>{if(render.current)render.current.textContent=latency(chart?.client_received_perf!=null?performance.now()-chart.client_received_perf:null);},[chart]);
 const source=chart?.tick?.source_time_msc;
 const anchor=health?.server??chart?.api_published_at_ms,perf=health?.perf??chart?.client_received_perf;
 const age=source!=null&&anchor!=null&&perf!=null?(anchor+now-perf-source)/1000:null;
 const worker=chart?.worker_published_at_ms!=null&&chart.tick?.received_at_msc!=null
  ?chart.worker_published_at_ms-chart.tick.received_at_msc:null;
 const apiDelay=chart?.api_published_at_ms!=null&&chart.worker_published_at_ms!=null
  ?chart.api_published_at_ms-chart.worker_published_at_ms:null;
 const ui=chart?.client_received_ms!=null&&chart.api_published_at_ms!=null?chart.client_received_ms-chart.api_published_at_ms:null;
 return <div className="qt-feed"><span>Raw tick {source??"—"}</span>
  <span>Feed age {age==null?"N/A":age<0?"Clock mismatch":fmt(age,1)+"s"}</span>
  <span>{chart?.type==="market_heartbeat"?"Heartbeat":"Message"} · Worker processing {latency(worker)}</span><span>Worker → API {latency(apiDelay)}</span>
  <span>API → UI {latency(ui)}</span><span>Render <span ref={render}>N/A</span></span>
  <span>Basis {chart?.price_basis||"—"} · Time {chart?.time_basis||"unverified"}</span></div>;
}

function Terminal({slot,panel,chart,health,insight,reaction,bot,pending,expanded,onExpand,onSelect,onControl,frames}:{frames:Frame[];slot:Slot;panel?:Panel;chart?:ChartData;insight?:SignalSnapshot;reaction?:ReactionSnapshot;bot?:BotSnapshot;
 health?:Health[Slot];pending?:number;expanded:boolean;onExpand:(slot:Slot)=>void;onSelect:(slot:Slot,s:string,t:string)=>void;onControl:(slot:Slot,v:boolean)=>void}){
 const expand=useCallback(()=>onExpand(slot),[onExpand,slot]);
 const matching=!!chart&&!!health&&chart.stream_epoch===health.stream_epoch&&chart.stream_id===health.stream_id&&chart.generation===health.generation;
 const live=!!(matching&&chart?.market_state==="LIVE"&&health?.connected&&health.tick_fresh&&panel?.connected&&
  freshFeed(chart?.tick?.source_time_msc,health.server,health.perf,performanceNow(),chart!.max_tick_age_sec));
 const loading=pending!=null;
 const accountCurrent=!!panel?.connected&&panel.stream_epoch===health?.stream_epoch&&panel.stream_id===health?.stream_id&&panel.generation===health?.generation;
 const a=accountCurrent?panel?.account_details:undefined;
 const visibleChart=matching&&panel?.connected?chart:undefined;
 const chartBarTimes=useMemo(()=>visibleChart?new Set(visibleChart.closed_bars.map(b=>b.time)):undefined,[visibleChart?.closed_bars]);
 const visibleInsight=insight&&insight.stream_id===panel?.stream_id&&insight.stream_epoch===panel?.stream_epoch&&
  insight.generation===panel?.generation?insight:undefined;
 const visibleReaction=reaction&&visibleChart&&sameReactionScope(reaction,visibleChart)&&
  reaction.chart_revision===visibleChart.chart_revision?reaction:undefined;
 const [selectedReaction,setSelectedReaction]=useState<string|null>(null);
 const openReaction=useCallback((id:string)=>setSelectedReaction(id),[]);
 useEffect(()=>{setSelectedReaction(null);},[panel?.stream_id,panel?.generation,panel?.symbol,panel?.timeframe]);
 const [highlight,setHighlight]=useState<Highlight|undefined>();
 useEffect(()=>{setHighlight(undefined);},[panel?.stream_id,panel?.generation]);
 const pendingFocus=useRef<{tf:string;time:number;symbol:string}|null>(null);
  const visibleBot=accountCurrent&&matchesBotSession(bot,panel)?bot:undefined;
 const focusEntry=(tf:string,time:number)=>{
  if(!panel?.symbol)return;
  pendingFocus.current={tf,time,symbol:panel.symbol};
  if(visibleChart?.timeframe===tf){
   setHighlight({barTime:new Date(time).toISOString(),levels:[]});pendingFocus.current=null;
   document.getElementById("qt-chart-"+slot)?.scrollIntoView({behavior:"smooth",block:"center"});
  }else onSelect(slot,panel.symbol,tf);
 };
 useEffect(()=>{
  const f=pendingFocus.current;
  if(f&&visibleChart?.symbol===f.symbol&&visibleChart.timeframe===f.tf){
   setHighlight({barTime:new Date(f.time).toISOString(),levels:[]});pendingFocus.current=null;
   document.getElementById("qt-chart-"+slot)?.scrollIntoView({behavior:"smooth",block:"center"});
  }
 },[visibleChart?.symbol,visibleChart?.timeframe,visibleChart?.generation,slot]);
 const digits=visibleChart?.digits??2;
 const real=panel?.account_mode==="REAL_READ_ONLY";
 const [retry,setRetry]=useState("");
 const reconnect=async()=>{try{await api("/api/demo/"+slot+"/reconnect",{});setRetry("Reconnect requested. Strategy remains paused.");}
  catch(e){setRetry((e as Error).message);}};
 return <section className={"qt-terminal "+(expanded?"qt-expanded":"")}>
  <header className="qt-head"><div><span className="qt-number">TERMINAL {String(SLOTS.indexOf(slot)+1).padStart(2,"0")}</span>
   <h3>{NAMES[slot]}</h3><small>{real?"Real feed":"Demo "+String(SLOTS.indexOf(slot)+1).padStart(2,"0")} · {panel?.strategy_state==="POSITION_OPEN"?"POSITION OPEN · NO NEW ENTRY":panel?.strategy_state||panel?.state||"OFFLINE"}</small></div>
   <div className="qt-actions"><AccountManager slot={slot}/><span className={"qt-state "+(live?"live":"")}>{loading?"Selecting":live?"MT5 LIVE":panel?.connected?"Connected · "+(panel.market_state||"Stale"):"Offline"}</span>
    {!real&&<button onClick={()=>onControl(slot,false)}>Pause</button>}{real&&<span className="cc-badge">ANALYSIS ONLY</span>}<button onClick={expand}>{expanded?"Collapse terminal":"Maximize"}</button></div>
  </header>
  <div className="qt-feed"><span>MT5 {panel?.terminal_process||"Unknown"}</span>
   <span>Account {real?(panel?.connected?"REAL FEED · READ ONLY":panel?.connection_state||"Unverified"):panel?.demo_verified&&panel.connected?"Demo verified":panel?.connection_state||"Unverified"}</span>
   {real&&<span>{panel?.account_alias} · {panel?.masked_login} · {panel?.broker_server}</span>}
   <span>Feed {panel?.market_state||"Waiting"}</span><span>Strategy {panel?.strategy_state||"Read-only"}</span>
   {!panel?.connected&&<button onClick={()=>void reconnect()}>Retry connection</button>}</div>
   {!real&&<BotStatus bot={visibleBot} compact/>}
  {(panel?.reason||retry)&&<p className="qt-muted" role="status">{retry||panel?.reason}</p>}
  <div className="qt-market"><div className="qt-actions">
   <SymbolPicker slot={slot} current={panel?.symbol||visibleChart?.symbol} epoch={panel?.stream_epoch} connected={!!panel?.connected} onPick={s=>onSelect(slot,s,panel?.timeframe||visibleChart?.timeframe||"M15")}/>
   <select aria-label={NAMES[slot]+" timeframe"} value={panel?.timeframe||visibleChart?.timeframe||"M15"} disabled={!panel?.connected||loading} onChange={e=>onSelect(slot,panel?.symbol||visibleChart?.symbol||"",e.target.value)}>{frames.map(t=><option key={t.name}>{t.name}</option>)}</select>
   <span>Bid <b>{fmt(visibleChart?.tick?.bid,digits)}</b></span><span>Ask <b>{fmt(visibleChart?.tick?.ask,digits)}</b></span>
   <span>Spread <b>{visibleChart?.point&&visibleChart.tick?.bid!=null&&visibleChart.tick.ask!=null?fmt((visibleChart.tick.ask-visibleChart.tick.bid)/visibleChart.point,1):"—"} pts</b></span>
  </div></div>
  <SignalCard slot={slot} data={visibleInsight} digits={visibleChart?.symbol===visibleInsight?.symbol&&visibleChart?.timeframe===visibleInsight?.timeframe?visibleChart?.digits:undefined}
   chartBarTimes={visibleChart?.symbol===visibleInsight?.symbol&&visibleChart?.timeframe===visibleInsight?.timeframe?chartBarTimes:undefined}
   onHighlight={h=>{setHighlight(h);document.getElementById("qt-chart-"+slot)?.scrollIntoView({behavior:"smooth",block:"center"});}}/>
  <ReactionPanel data={visibleReaction} current={visibleChart?.price_basis==="last"?visibleChart.tick?.last:visibleChart?.tick?.bid}
   close={visibleChart?.expected_bar_close_time_msc} digits={digits} selected={selectedReaction} onSelect={setSelectedReaction}/>
  {loading?<div className="qt-empty">Loading verified selection…</div>:
   <>{visibleChart&&!matching&&<p className="qt-muted">Cached chart · {visibleChart.symbol} {visibleChart.timeframe}</p>}<div id={"qt-chart-"+slot}><Chart data={visibleChart} live={live} expanded={expanded} onExpand={expand} highlight={highlight} reaction={visibleReaction} onReaction={openReaction} bot={visibleBot}
    positions={accountCurrent&&(!real||panel?.portfolio_state==="READY")?panel?.positions_data:undefined} currency={panel?.currency}/></div></>}
  <FeedMetrics chart={visibleChart} health={health}/>
  {real&&<RealPositions panel={panel} current={accountCurrent}/>}
  <><div className="qt-account">{[["Balance",a?.balance],["Equity",a?.equity],["Floating P&L",a?.profit],["Margin",a?.margin],
   ["Free margin",a?.margin_free],["Margin level",a?.margin_level],...(!real?[["Drawdown",accountCurrent?panel?.drawdown_pct:undefined]]:[]),["Leverage",a?.leverage]].map(([label,value])=>
    <div key={String(label)}><small>{String(label)}</small><b>{fmt(value,label==="Leverage"?0:2)}{label==="Drawdown"||label==="Margin level"?"%":""}</b></div>)}
   <div><small>Currency</small><b>{accountCurrent?(panel?.currency||a?.currency as string||"—"):"—"}</b></div>
  </div>
  {real&&<p className="qt-muted">Account and positions · Read only · Trading disabled
   {panel?.portfolio_state==="READY"&&accountCurrent?" · Updated "+new Date((panel.portfolio_updated_at||0)*1000).toLocaleTimeString():" · Broker account data unavailable"}</p>}
  <WorkspaceTabs key={real?"real":"demo"} slot={slot} panel={accountCurrent?panel:undefined} chart={visibleChart} bot={visibleBot} focus={focusEntry}/></>
 </section>;
}
function performanceNow(){return typeof performance==="undefined"?0:performance.now();}

export default function QuadTerminal({panels,synchronized,launcher,onControl,onPanel,onSummary}:{panels:Panel[];synchronized:boolean;
 launcher:string;onControl:(slot:string,v:boolean)=>void;onPanel:(p:Panel)=>void;onSummary:(s:boolean,r:boolean)=>void}){
 const {charts,health,insights,reactions,bots,transport}=useMarketStream(onPanel,onSummary);
 const [frames,setFrames]=useState<Frame[]>([]);
 useEffect(()=>{let alive=true;api<Frame[]>("/api/demo/timeframes").then(v=>{if(alive)setFrames(v);}).catch(()=>{});
  return()=>{alive=false;};},[]);
 const [sync,setSync]=useState(false),[symbol,setSymbol]=useState(""),[tf,setTf]=useState("M15");
 const [expanded,setExpanded]=useState<Slot|null>(null),[pending,setPending]=useState<Partial<Record<Slot,number>>>({}),[message,setMessage]=useState("");
 const intents=useRef<Partial<Record<Slot,number>>>({});
 const queues=useRef<Partial<Record<Slot,Promise<void>>>>({});
 const expand=useCallback((slot:Slot)=>setExpanded(v=>v===slot?null:slot),[]);
 useEffect(()=>{
  const done=SLOTS.filter(s=>pending[s]!=null&&pending[s]!>=0&&(charts[s]?.generation===pending[s]||
   (health[s]?.selection.generation===pending[s]&&health[s]?.selection.state==="rejected")||
   (health[s]?.generation===pending[s]&&health[s]?.selection.state==="applied")||
   (health[s]?.selection.generation!=null&&health[s]!.selection.generation>pending[s]!)));
  if(!done.length)return;
  const errors=done.map(s=>health[s]?.selection.state==="rejected"?NAMES[s]+": "+(health[s]?.selection.reason||"Rejected"):null).filter(Boolean);
  if(errors.length)setMessage(errors.join(" · "));
  setPending(p=>{const next={...p};done.forEach(s=>delete next[s]);return next;});
 },[charts,health,pending]);
 useEffect(()=>{
  if(!Object.keys(pending).length)return;
  const t=setTimeout(()=>{
   setPending({});setMessage("Selection timed out. Check the active instrument before retrying.");
  },15000);
  return()=>clearTimeout(t);
 },[pending]);
 useEffect(()=>{const esc=(e:KeyboardEvent)=>{if(e.key==="Escape")setExpanded(null);};window.addEventListener("keydown",esc);return()=>window.removeEventListener("keydown",esc);},[]);
 const apply=useCallback(async(slots:readonly Slot[],s:string,t:string)=>{
  setMessage("");
  if(!s.trim()||!frames.some(f=>f.name===t)){setMessage("Enter an exact broker symbol and supported timeframe.");return;}
  const ids:Partial<Record<Slot,number>>={};
  slots.forEach(slot=>{ids[slot]=(intents.current[slot]||0)+1;intents.current[slot]=ids[slot];});
  const checked=await Promise.allSettled(slots.map(slot=>api("/api/demo/"+slot+"/symbol-info?symbol="+encodeURIComponent(s))));
  const invalid=checked.flatMap((r,i)=>r.status==="rejected"?[NAMES[slots[i]]+": "+String(r.reason?.message||r.reason)]:[]);
  if(invalid.length){setMessage(invalid.join(" · "));return;}
  for(const slot of slots){
   const id=ids[slot];
   if(intents.current[slot]!==id)continue;
   setPending(p=>({...p,[slot]:-1}));
   const job=(queues.current[slot]||Promise.resolve()).catch(()=>{}).then(async()=>{
    if(intents.current[slot]!==id)return;
    try{
     const current=await api<Selection>("/api/demo/"+slot+"/selection");
     if(intents.current[slot]!==id)return;
     const result=await api<Selection>("/api/demo/"+slot+"/selection",{symbol:s,timeframe:t,expected_generation:current.generation});
     if(intents.current[slot]===id)setPending(p=>({...p,[slot]:result.generation}));
    }catch(e){
     if(intents.current[slot]===id){setPending(p=>{const n={...p};delete n[slot];return n;});
      setMessage(NAMES[slot]+": "+(e as Error).message);}
    }
   });
   queues.current[slot]=job;
  }
 },[frames]);
 const choose=useCallback((slot:Slot,s:string,t:string)=>{
  if(sync){setSymbol(s);setTf(t);void apply(SLOTS,s,t);}else void apply([slot],s,t);
 },[sync,apply]);
 const count=panels.filter(p=>p.connected).length;
 const realCount=panels.filter(p=>p.connected&&p.account_mode==="REAL_READ_ONLY").length;
 const aligned=synchronized&&SLOTS.every(s=>health[s]?.connected&&health[s]?.tick_fresh);
 const distinct=new Set(panels.filter(p=>p.connected).map(p=>p.symbol)).size>1;
 return <>
  <div className="qt-global"><div><strong>Trading Studio</strong> <span className="cc-badge">MARKET &amp; DEMO</span></div>
   <span>Launcher {launcher} · {count-realCount} demo / {realCount} market data connected · {transport}</span>
   <div className="qt-actions"><button className={!sync?"active":""} onClick={()=>setSync(false)}>Independent</button>
    <button className={sync?"active":""} onClick={()=>{setSync(true);setSymbol(charts.wyckoff?.symbol||"");setTf(charts.wyckoff?.timeframe||"M15");}}>Sync mode</button>
    <span className={"qt-state "+(aligned?"live":"")}>{aligned?"Bars aligned":!sync&&distinct?"Independent instruments":"Bars not aligned"}</span></div>
   {sync&&<div className="qt-actions"><input aria-label="Exact broker symbol for all terminals" placeholder="Exact broker symbol" value={symbol} onChange={e=>setSymbol(e.target.value)}/>
    <select aria-label="Timeframe for all terminals" value={tf} onChange={e=>setTf(e.target.value)}>{frames.map(t=><option key={t.name}>{t.name}</option>)}</select>
    <button onClick={()=>void apply(SLOTS,symbol,tf)}>Apply to all</button></div>}
  </div>
  {message&&<div className="alert" role="status">{message}</div>}
  <div className="qt-grid">{SLOTS.map(slot=><Terminal key={slot} slot={slot} frames={frames} panel={panels.find(p=>p.slot===slot)} chart={charts[slot]} health={health[slot]}
   insight={insights[slot]} reaction={reactions[slot]} bot={bots[slot]} pending={pending[slot]} expanded={expanded===slot} onExpand={expand} onSelect={choose} onControl={onControl}/>)}</div>
 </>;
}
