const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs");
const ts=require("typescript"),Module=require("node:module"),path=require("node:path");
const file=path.resolve(__dirname,"../app/bot-client.ts");
const mod=new Module(file,module);mod.filename=file;
mod._compile(ts.transpileModule(fs.readFileSync(file,"utf8"),{compilerOptions:{
 module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText,file);
const {botPath,numberText,botApi}=mod.exports;

test("bot paths stay scoped to their slot",()=>{
 assert.equal(botPath("smc","/bot"),"/api/demo/smc/bot");
 assert.equal(botPath("hybrid","/trade-reviews"),"/api/demo/hybrid/trade-reviews");
});
test("unknown risk values remain unknown",()=>{
 assert.equal(numberText(null),"—");assert.equal(numberText(undefined),"—");
 assert.equal(numberText("NaN"),"—");assert.equal(numberText("0.02"),"0.02");
});
test("config writes carry the local mutation header and preserve API errors",async()=>{
 const original=global.fetch;let request;
 global.fetch=async(url,options)=>{request={url,...options};return {ok:false,json:async()=>({detail:"CONFIG_REVISION_CONFLICT"})};};
 try{
  await assert.rejects(botApi(botPath("smc","/bot/config"),{expected_revision:2}),/CONFIG_REVISION_CONFLICT/);
  assert.equal(request.url,"/backend/api/demo/smc/bot/config");
  assert.equal(request.headers["X-Studio-Control"],"local-demo");
  assert.equal(request.method,"POST");assert.equal(JSON.parse(request.body).expected_revision,2);
 }finally{global.fetch=original;}
});
