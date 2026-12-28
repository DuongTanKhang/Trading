export type PriceRange={low:number;high:number};

// Include nearby visible evidence while keeping candles readable when a level is far away.
export function chartPriceRange(low:number,high:number,levels:PriceRange[],point:number):PriceRange {
 const unit=Number.isFinite(point)&&point>0?point:1;
 const span=Math.max(high-low,unit*8);
 const center=(low+high)/2;
 const baseLow=center-span/2,baseHigh=center+span/2,limit=span*.65;
 let min=baseLow,max=baseHigh;
 for(const level of levels){
  if(!Number.isFinite(level.low)||!Number.isFinite(level.high)||level.low>level.high)continue;
  if(level.high<baseLow-limit||level.low>baseHigh+limit)continue;
  min=Math.min(min,Math.max(baseLow-limit,level.low));
  max=Math.max(max,Math.min(baseHigh+limit,level.high));
 }
 const pad=(max-min)*.13;
 return {low:min-pad,high:max+pad};
}

export function labelLeft(anchor:number,width:number,left:number,right:number){
 return Math.max(left+2,Math.min(anchor,right-width-2));
}

export function clipPriceBand(low:number,high:number,view:PriceRange){
 if(!Number.isFinite(low)||!Number.isFinite(high)||low>high||high<view.low||low>view.high)return null;
 return {low:Math.max(low,view.low),high:Math.min(high,view.high)};
}

export function chartColumns(width:number,count:number){
 const left=8,axis=Math.min(96,Math.max(72,Math.round(width*.14))),right=width-axis;
 const future=Math.min(100,Math.max(34,(right-left)*.14));
 const dataRight=right-future;
 return {left,right,dataRight,axis,step:Math.max(1,dataRight-left)/Math.max(1,count)};
}
