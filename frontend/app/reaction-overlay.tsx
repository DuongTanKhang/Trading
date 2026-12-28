import {endedStatus,timeToPlot,markerToPlot,type ReactionSnapshot,type SignalZone} from "./reaction-types";
import {clipPriceBand,labelLeft} from "./chart-layout";

export function reactionZones(data:ReactionSnapshot|undefined,price:number,ended:boolean):SignalZone[]{
 if(!data)return [];
 const map=new Map(data.active_zones.map(z=>[z.id,z]));
 if(ended)for(const e of data.recent_events)if(endedStatus(e.phase))map.set(e.zone_id,e.zone);
 const distance=(z:SignalZone)=>Math.abs((z.low+z.high)/2-price);
 return [...map.values()].sort((a,b)=>distance(a)-distance(b)).slice(0,6);
}

export function ReactionOverlay({data,times,bars,left,right,top,bottom,step,y,price,close,layer,showZones,showEarly,
 showConfirmed,showEnded,onOpen}:{data?:ReactionSnapshot;times:number[];left:number;right:number;top:number;
 bottom:number;step:number;y:(n:number)=>number;price:number;bars:{high:number;low:number}[];close?:number|null;showZones:boolean;
 layer:"zones"|"markers";showEarly:boolean;showConfirmed:boolean;showEnded:boolean;onOpen:(id:string)=>void}){
 if(!data)return null;
 const zones=reactionZones(data,price,showEnded);
 const tx=(t:number)=>timeToPlot(t,times,left,step,right,close);
 const latest=new Map<string,SignalZone>();
 for(const e of data.recent_events)if(e.zone.triggered_bar_msc!=null)latest.set(e.zone_id,e.zone);
 for(const z of data.active_zones)if(z.triggered_bar_msc!=null)latest.set(z.id,z);
 const occupied:number[]=[];
 const labelRows:number[]=[];
 return <g>
  {layer==="zones"&&showZones&&zones.map(z=>{
   const end=z.ended_at_msc??null, rawX=tx(z.available_from_msc),
    x=end==null?Math.min(rawX,right-32):rawX,r=end==null?right:tx(end);
   const band=clipPriceBand(z.low,z.high,{low:-Infinity,high:Infinity});
   if(r<=x||!band||y(z.low)<top||y(z.high)>bottom)return null;
   const color=endedStatus(z.status)?"#8994a3":z.status==="TESTING"?"#f5c76c":z.direction==="BUY"?"#46cba3":"#ef7182";
   const label=(z.context.provisional?"Provisional ":z.status==="WATCHING"?"Potential ":"")+z.direction+" · "+z.kind;
   const width=Math.min(right-left-4,label.length*6.3+12),lx=labelLeft(x+3,width,left,right);
   const preferred=Math.max(top+9,Math.min(bottom-9,y(z.high)+9));
   const ly=[preferred,...Array.from({length:8},(_,i)=>preferred+(i%2===0?1:-1)*Math.ceil((i+1)/2)*19)]
    .find(v=>v>=top+9&&v<=bottom-9&&labelRows.every(p=>Math.abs(p-v)>=19))??preferred;
   labelRows.push(ly);
   return <g key={z.id} role="button" tabIndex={0} aria-label={z.kind+" "+z.status}
    onPointerDown={e=>e.stopPropagation()} onClick={e=>{e.stopPropagation();onOpen(z.id);}}
    onKeyDown={e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();onOpen(z.id);}}}>
    <rect x={x} y={y(z.high)} width={r-x} height={Math.max(1,y(z.low)-y(z.high))}
     fill={color} fillOpacity={endedStatus(z.status) ? .05 : .17} stroke={color} strokeOpacity=".85"
     strokeDasharray={z.status==="WATCHING"?"5 3":undefined}/>
    <g><rect x={lx} y={ly-9} width={width} height={18} rx={3} fill="#14202b" stroke={color} strokeOpacity=".7"/>
     <text x={lx+5} y={ly+4} fill={color} fontSize={11} fontWeight={600}
      textLength={label.length*6.3+10>width?Math.max(1,width-10):undefined} lengthAdjust="spacingAndGlyphs">{label}</text></g>
    <title>{label+" · "+z.status}</title></g>;
  })}
  {layer==="zones"&&showZones&&(()=>{
   const points=(data.structure_points||[]).flatMap(v=>{
    const t=Date.parse(v.occurred_at||"");
    if(!Number.isFinite(t)||typeof v.price!=="number"||t<times[0]||t>times[times.length-1])return [];
    return [{x:tx(t)+step/2,y:y(v.price),label:v.label,confirmed:v.confirmed_at}];
   });
   if(!points.length)return null;
   return <g pointerEvents="none">
    <polyline points={points.map(p=>p.x+","+p.y).join(" ")} fill="none" stroke="#b5a5ef" strokeWidth="1.5"/>
    {points.map(p=><g key={p.label}><circle cx={p.x} cy={p.y} r="3" fill="#b5a5ef"/>
     <text x={p.x+3} y={p.y-5} fontSize="10" fill="#c8baff">{p.label}</text>
     <title>{"Confirmed "+(p.confirmed||"")}</title></g>)}</g>;
  })()}
  {layer==="markers"&&[...latest.values()].map(z=>{
   const previouslyConfirmed=data.recent_events.some(e=>e.zone_id===z.id&&e.phase==="CONFIRMED");
   const confirmed=z.status==="CONFIRMED"||(previouslyConfirmed&&["EXPIRED","SUPERSEDED"].includes(z.status));
   const ended=endedStatus(z.status)&&!confirmed;
   if((ended&&!showEnded)||(!ended&&(confirmed?!showConfirmed:!showEarly)))return null;
   const i=times.indexOf(z.triggered_bar_msc!),x=markerToPlot(z.triggered_bar_msc!,times,left,step,right);
   if(i<0||x==null)return null;
   // Marker price uses the zone edge and the existing chart scale.
   let py=z.direction==="BUY"?y(bars[i].low)+15:y(bars[i].high)-15;
   py=Math.max(top+12,Math.min(bottom-12,py));
   while(occupied.some(v=>Math.abs(v-py)<25)&&py<bottom-36)py+=25;
   occupied.push(py);
   const color=ended?"#8994a3":z.direction==="BUY"?"#46cba3":"#ef7182";
   const label=z.direction+(ended?" ×":confirmed?" REACTION":" EARLY");
   return <g key={z.id} transform={"translate("+x+","+py+")"} role="button" tabIndex={0} aria-label={label}
    onPointerDown={e=>e.stopPropagation()} onClick={e=>{e.stopPropagation();onOpen(z.id);}}
    onKeyDown={e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();onOpen(z.id);}}}>
    <rect x={-46} y={-11} width={92} height={22} rx={4} fill="#15202c" stroke={color}/>
    <text textAnchor="middle" y={4} fill={color} fontSize={10} fontWeight={600}>{label}</text></g>;
  })}
 </g>;
}
