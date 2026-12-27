import test from "node:test";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import ts from "typescript";

const source=await readFile(new URL("../app/bot-status-text.ts",import.meta.url),"utf8");
const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText;
const {botControlLabel,entryLabel,matchesBotSession}=await import("data:text/javascript;base64,"+Buffer.from(js).toString("base64"));

test("running requires both armed and running",()=>{
 assert.equal(botControlLabel({armed:false,running:true}),"Chưa bật");
 assert.equal(botControlLabel({armed:true,running:false}),"Đã Arm · chờ Start");
 assert.equal(botControlLabel({armed:true,running:true}),"Đã bật · đang theo dõi");
 assert.equal(botControlLabel({armed:false,running:false,control_state:"KILLED"}),"Đã dừng khẩn");
});
test("entry wait is separate from running",()=>{
 assert.equal(entryLabel({entry_state:"WAIT_SPREAD"}),"Chờ spread phù hợp");
 assert.equal(entryLabel(undefined),"Chưa đánh giá");
});
test("reject old streams and symbols",()=>{
 const current={stream_id:"s",stream_epoch:2,generation:4,symbol:"X"};
 assert.equal(matchesBotSession(current,current),true);
 for(const changed of [{stream_id:"old"},{stream_epoch:1},{generation:3},{symbol:"Y"}])
  assert.equal(matchesBotSession(current,{...current,...changed}),false);
});
