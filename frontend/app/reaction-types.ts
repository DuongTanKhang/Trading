export type ReactionStatus = "WATCHING"|"TESTING"|"TRIGGERED"|"CONFIRMED"|"INVALIDATED"|"EXPIRED"|"SUPERSEDED"|"INTERRUPTED";
export type ReactionCondition = {id:string;passed:boolean;observed:unknown;threshold:unknown};
export type SignalZone = {
 id:string;strategy:string;kind:string;direction:"BUY"|"SELL";low:number;high:number;
 known_bar_time:string;available_from_msc:number;ended_at_msc?:number|null;
 invalidation_level?:number|null;confirmation_level?:number|null;status:ReactionStatus;
 first_touch_msc?:number|null;triggered_at_msc?:number|null;triggered_bar_msc?:number|null;
 reason_code:string;conditions:ReactionCondition[];context:Record<string,unknown>;rule_version:string;
 closed_signal_id?:string|null;
};
export type ReactionEvent = {id:string;zone_id:string;direction:"BUY"|"SELL";phase:ReactionStatus;
 bar_open_msc:number;detected_at_msc:number;reference_price:number|null;reason_code:string;
 closed_signal_id?:string|null;zone:SignalZone};
export type ReactionFence = {slot:string;symbol:string;timeframe:string;stream_id:string;stream_epoch:number;generation:number};
export type WavePoint = {label:string;price:number;occurred_at:string;confirmed_at:string};
export type ReactionSnapshot = ReactionFence & {chart_revision:number|null;zones_revision:number;reaction_sequence:number;
 feed_state:string;active_zones:SignalZone[];recent_events:ReactionEvent[];structure_points?:WavePoint[]};
export type ReactionDelta = ReactionFence & {chart_revision:number|null;zones_revision:number;reaction_sequence:number;
 feed_state:string;base_sequence:number;base_revision:number;zones:SignalZone[];removed:string[];events:ReactionEvent[];structure_points?:WavePoint[]};

export function sameReactionScope(a:ReactionFence,b:ReactionFence){
 return a.slot===b.slot&&a.symbol===b.symbol&&a.timeframe===b.timeframe&&a.stream_id===b.stream_id&&
  a.stream_epoch===b.stream_epoch&&a.generation===b.generation;
}
export function applyReactionDelta(old:ReactionSnapshot|undefined,d:ReactionDelta):ReactionSnapshot|undefined {
 if(!old||!sameReactionScope(old,d)||old.reaction_sequence!==d.base_sequence||old.zones_revision!==d.base_revision)return undefined;
 const zones=new Map(old.active_zones.map(z=>[z.id,z]));
 d.removed.forEach(id=>zones.delete(id));d.zones.forEach(z=>zones.set(z.id,z));
 const events=new Map(old.recent_events.map(e=>[e.id,e]));d.events.forEach(e=>events.set(e.id,e));
 const {slot,symbol,timeframe,stream_id,stream_epoch,generation,chart_revision,zones_revision,reaction_sequence,feed_state}=d;
 return {slot,symbol,timeframe,stream_id,stream_epoch,generation,chart_revision,zones_revision,reaction_sequence,
  feed_state,active_zones:[...zones.values()],recent_events:[...events.values()].slice(-100),
  structure_points:d.structure_points||old.structure_points};
}

export const reactionLabels:Record<ReactionStatus,string> = {WATCHING:"Đang chờ giá",TESTING:"Đang kiểm tra vùng",
 TRIGGERED:"Tín hiệu sớm – nến chưa đóng",CONFIRMED:"Phản ứng đã xác nhận",INVALIDATED:"Mất hiệu lực",
 EXPIRED:"Hết thời hạn",SUPERSEDED:"Được thay thế",INTERRUPTED:"Dữ liệu gián đoạn"};
export const endedStatus=(s:ReactionStatus)=>["INVALIDATED","EXPIRED","SUPERSEDED","INTERRUPTED"].includes(s);
export function markerToPlot(bar:number,times:number[],left:number,step:number,right:number){
 const i=times.indexOf(bar);
 return i<0?null:Math.max(left+Math.min(48,(right-left)/2),Math.min(right-Math.min(48,(right-left)/2),left+step*(i+.5)));
}

// Map real timestamps to candle coordinates, including the forming candle's interval.
export function timeToPlot(t:number,times:number[],left:number,step:number,right:number,close?:number|null){
 if(!times.length||!Number.isFinite(t))return right;
 if(t<=times[0])return left;
 for(let i=0;i<times.length-1;i++)if(t<times[i+1])
  return Math.max(left,Math.min(right,left+step*(i+(t-times[i])/(times[i+1]-times[i]))));
 const last=times[times.length-1],interval=close&&close>last?close-last:times.length>1?last-times[times.length-2]:1;
 return Math.max(left,Math.min(right,left+step*(times.length-1+(t-last)/Math.max(1,interval))));
}
