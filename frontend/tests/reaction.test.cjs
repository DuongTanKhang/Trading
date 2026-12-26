const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs");
const ts=require("typescript"),Module=require("node:module"),path=require("node:path");
const file=path.resolve(__dirname,"../app/reaction-types.ts");
const mod=new Module(file,module);mod.filename=file;
mod._compile(ts.transpileModule(fs.readFileSync(file,"utf8"),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,file);
const {applyReactionDelta,sameReactionScope,timeToPlot,endedStatus,markerToPlot}=mod.exports;
const scope={slot:"smc",symbol:"XAUUSD",timeframe:"M1",stream_id:"s",stream_epoch:1,generation:2};
const z={id:"z",status:"WATCHING"};
const old={...scope,chart_revision:100,zones_revision:3,reaction_sequence:2,feed_state:"OBSERVED_REALTIME",
 active_zones:[z],recent_events:[]};
test("zone coordinates use actual time and clip to viewport",()=>{
 assert.equal(timeToPlot(50,[100,200,300],10,20,70,400),10);
 assert.equal(timeToPlot(250,[100,200,300],10,20,70,400),40);
 assert.equal(timeToPlot(350,[100,200,300],10,20,70,400),60);
 assert.equal(timeToPlot(500,[100,200,300],10,20,70,400),70);
 assert.equal(timeToPlot(250,[200,300],10,30,70,400),25);
 assert.equal(endedStatus("INTERRUPTED"),true);
 assert.equal(markerToPlot(100,[200,300],10,30,70),null);
 assert.equal(markerToPlot(300,[100,200,300,400,500],10,20,110),60);
 assert.equal(markerToPlot(300,[200,300,400],10,30,100),55);
});
test("delta is fenced, deduplicated and requires the exact prior revision",()=>{
 const d={...scope,chart_revision:100,zones_revision:4,reaction_sequence:3,feed_state:"OBSERVED_REALTIME",
  base_sequence:2,base_revision:3,zones:[{...z,status:"TESTING"}],removed:[],events:[{id:"e"}]};
 const n=applyReactionDelta(old,d);
 assert.equal(n.active_zones[0].status,"TESTING");assert.equal(n.recent_events.length,1);
 assert.equal(applyReactionDelta(n,d),undefined);
 for(const key of ["slot","symbol","timeframe","stream_id","stream_epoch","generation"])
  assert.equal(sameReactionScope(old,{...old,[key]:"other"}),false);
 assert.equal(applyReactionDelta(old,{...d,generation:3}),undefined);
 assert.equal(applyReactionDelta(undefined,d),undefined);
 assert.equal(applyReactionDelta(old,{...d,removed:["z"],zones:[]}).active_zones.length,0);
});
