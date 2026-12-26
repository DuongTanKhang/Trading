const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const ts=require("typescript");
const Module=require("node:module");
const path=require("node:path");
const file=path.resolve(__dirname,"../app/quad-time.ts");
const js=ts.transpileModule(fs.readFileSync(file,"utf8"),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
const mod=new Module(file,module);mod.filename=file;mod._compile(js,file);
const {advanceFence,countdown,freshFeed}=mod.exports;
test("countdown uses server anchor and monotonic elapsed time",()=>{
 assert.equal(countdown(60000,0,100,1100,"M1"),"00:59");
 assert.equal(countdown(300000,0,0,0,"M5"),"05:00");
 assert.equal(countdown(900000,0,0,0,"M15"),"15:00");
 assert.equal(countdown(3600000,0,0,0,"H1"),"01:00:00");
 assert.equal(countdown(14400000,0,0,0,"H4"),"04:00:00");
});
test("unknown session and expired bar never synthesize a new candle",()=>{
 assert.equal(countdown(null,0,0,0,"D1"),"—");
 assert.equal(countdown(60000,0,0,65000,"M1"),"Awaiting next bar");
 assert.equal(countdown(60000,NaN,0,0,"M1"),"—");
});
test("stale, future and suspended feeds are not live",()=>{
 assert.equal(freshFeed(100000,101000,0,1000,10),true);
 assert.equal(freshFeed(100000,101000,0,10000,10),false);
 assert.equal(freshFeed(105000,101000,0,0,10),false);
 assert.equal(freshFeed(100000,101000,0,7000,30),false);
 assert.equal(freshFeed(null,101000,0,0,10),false);
});

test("unverified daily session never predicts a close",()=>{
 assert.equal(countdown(86400000,0,0,0,"D1"),"—");
});
test("session and selection fences reject late responses",()=>{
 const a=advanceFence(undefined,4,"a",3);
 assert.equal(advanceFence(a,3,"z",99),null);
 assert.equal(advanceFence(a,4,"z",4),null);
 assert.equal(advanceFence(a,4,"a",2),null);
 const b=advanceFence(a,5,"b",0);
 assert.equal(b.version,2);
 assert.equal(advanceFence(b,4,"a",10),null);
 assert.equal(advanceFence(b,5,"b",0),b);
});
