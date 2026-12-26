/** A close time must be supplied by the verified broker time basis. */
export function countdown(close:number|null,server:number,perf:number,now:number,frame:string):string {
 if(close==null || ![close,server,perf,now].every(Number.isFinite))return "—";
 const sec=Math.max(0,Math.ceil((close-(server+now-perf))/1000));
 if(sec===0)return "Awaiting next bar";
 const mm=String(Math.floor(sec/60)%60).padStart(2,"0"),ss=String(sec%60).padStart(2,"0");
 return frame.startsWith("H")||frame==="D1"
  ?String(Math.floor(sec/3600)).padStart(2,"0")+":"+mm+":"+ss
  :String(Math.floor(sec/60)).padStart(2,"0")+":"+ss;
}
export function freshFeed(source:number|null|undefined,server:number,perf:number,now:number,maxAge:number):boolean {
 if(source==null || ![source,server,perf,now,maxAge].every(Number.isFinite))return false;
 const age=(server+now-perf-source)/1000;
 return age>=0 && age<=maxAge && now-perf<=6000;
}
