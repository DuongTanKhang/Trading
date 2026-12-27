import type {BotSnapshot} from "./bot-types";
import {numberText} from "./bot-client";
export function BotChartOverlay({bot,symbol,timeframe,times,left,right,step,y,top,bottom,low,high,zones,candidates,plans}:{
 bot?:BotSnapshot;symbol?:string;timeframe?:string;times:number[];left:number;right:number;step:number;
 y:(n:number)=>number;top:number;bottom:number;low:number;high:number;zones:boolean;candidates:boolean;plans:boolean}){
 const valid=!!bot&&bot.symbol===symbol&&!!times.length;
 const z=valid?bot.zone:null,p=valid?bot.plan:null;
 const showZone=!!z&&zones&&(timeframe===bot?.setup_timeframe||!!bot?.scanner?.some(r=>r.timeframe===timeframe));
 const showPlan=!!p&&plans&&timeframe===p.entry_timeframe;
 const xAt=(t:number)=>{const i=times.findIndex(v=>v>=t);return i<0?right:Math.max(left,left+i*step);};
 const inRange=(v:number)=>Number.isFinite(v)&&v>=low&&v<=high&&y(v)>=top&&y(v)<=bottom;
 return <g>
  {showZone&&z&&inRange(z.low)&&inRange(z.high)&&xAt(z.available_from_msc)<right&&
   <g><rect x={xAt(z.available_from_msc)} y={y(z.high)} width={right-xAt(z.available_from_msc)}
    height={Math.max(1,y(z.low)-y(z.high))} fill="#b5a5ef" fillOpacity=".12" stroke="#b5a5ef" strokeDasharray="5 3"/>
    <text x={xAt(z.available_from_msc)+4} y={y(z.high)+11} fontSize="10" fill="#c8baff">Context · {z.kind}</text></g>}
  {showPlan&&p&&[["PLAN ENTRY",p.expected_entry,"#b5a5ef"],["PLAN SL",p.stop_loss,"#ef7182"],
   ["PLAN TP",p.take_profit,"#46cba3"]].map(([label,value,color])=>typeof value==="number"&&inRange(value)&&
    <g key={String(label)}><line x1={left} x2={right} y1={y(value)} y2={y(value)} stroke={String(color)} strokeDasharray="3 4"/>
     <text x={left+4} y={Math.max(top+10,y(value)-3)} fill={String(color)} fontSize="10">{label} {numberText(value)}</text></g>)}
  {valid&&plans&&bot?.position_management?.positions.map(p=><g key={p.position_id}>
   {[["ENTRY",p.entry,"#72b7ff"],["CURRENT SL",p.current_sl,"#ef7182"],["TP",p.tp,"#46cba3"]].map(([label,value,color])=>
    typeof value==="number"&&inRange(value)&&<g key={String(label)}><line x1={xAt(p.opened_at_msc)} x2={right}
     y1={y(value)} y2={y(value)} stroke={String(color)} strokeDasharray="4 3"/>
     <text x={xAt(p.opened_at_msc)+3} y={Math.max(top+10,y(value)-3)} fontSize="10" fill={String(color)}>
      {p.mode||"DEMO"} {label}</text></g>)}
  </g>)}
  {valid&&plans&&bot?.management_events?.filter(e=>inRange(e.price)&&e.time>=times[0]).map(e=>
   <g key={e.id}><circle cx={xAt(e.time)} cy={y(e.price)} r="4" fill="#f5c76c"/>
    <text x={xAt(e.time)+5} y={y(e.price)-4} fill="#f5c76c" fontSize="10">{e.action}</text></g>)}
  {valid&&candidates&&bot?.scanner?.filter(r=>r.timeframe===timeframe&&r.candidate).map(r=>{
   const c=r.candidate!,i=times.indexOf(c.entry_bar_msc);
   return i>=0&&inRange(c.reference_price)&&<g key={c.id}><circle cx={left+step*(i+.5)} cy={y(c.reference_price)} r="5" fill="#b5a5ef"/>
    <text x={left+step*(i+.5)+6} y={y(c.reference_price)-5} fill="#c8baff" fontSize="10">Candidate {r.timeframe}</text></g>;
  })}
  <title>Vùng và mức kế hoạch nghiên cứu</title>
 </g>;
}
export function BotChartToggles({zones,setZones,candidates,setCandidates,plans,setPlans}:{
 zones:boolean;setZones:(v:boolean)=>void;candidates:boolean;setCandidates:(v:boolean)=>void;plans:boolean;setPlans:(v:boolean)=>void}){
 return <><label><input type="checkbox" checked={zones} onChange={e=>setZones(e.target.checked)}/> Context Zones</label>
  <label><input type="checkbox" checked={candidates} onChange={e=>setCandidates(e.target.checked)}/> M1/M3/M5 Candidate</label>
  <label><input type="checkbox" checked={plans} onChange={e=>setPlans(e.target.checked)}/> Trade Plan</label></>;
}
