const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const ts=require("typescript");
const Module=require("node:module");
const path=require("node:path");
const file=path.resolve(__dirname,"../app/insight-presenter.ts");
const js=ts.transpileModule(fs.readFileSync(file,"utf8"),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
const mod=new Module(file,module);mod.filename=file;mod._compile(js,file);
const {price,percent,presentCondition:present,directionOf,summary,STATUS,LIFECYCLE,terminationReason}=mod.exports;
const c=(id,status,observed={},threshold={},required_for_signal=true,confirmed_bar_time="2025-01-01T00:00:00Z")=>
 ({id,status,observed,threshold,required_for_signal,confirmed_bar_time});
const snap=(slot,direction,trigger,extra={})=>({slot,signal:{direction,trigger,lifecycle:direction==="WAIT"?"NONE":"ACTIVE"},
 insight:{conditions:[],evidence:[],levels:[],...extra}});

test("Wyckoff SELL and mirrored BUY use original values and correct volume and distance",()=>{
 const sweep=c("wyckoff.sweep_range","PASS",{low:3651.5,high:3662.62,close:3654.13,range_low:3568.17,range_high:3661.61});
 assert.match(present(sweep,2).description,/vượt đỉnh.*3\.661,61.*3\.662,62/);
 const volume=present(c("wyckoff.volume","PASS",{volume:8796,median:10475.5,relative:8796/10475.5},{minimum_relative:.7}),2);
 assert.equal(volume.metrics[2].value,"84,0%");assert.match(volume.metrics[2].expected,/70,0%/);
 assert.doesNotMatch(volume.description,/tăng mạnh/i);
 const confirm=present(c("wyckoff.confirm","PASS",{close:3646.89,direction:-1},{level:3651.5,distance:1.77825}),2,-1);
 assert.equal(confirm.metrics[2].value,"4,61");assert.match(confirm.metrics[2].expected,/1,78/);
 const buy=present(c("wyckoff.sweep_range","PASS",{low:99,high:105,close:102,range_low:100,range_high:110}),2);
 assert.match(buy.description,/xuyên đáy/);
 assert.equal(present(c("wyckoff.confirm","PASS",{close:105,direction:1},{level:102,distance:2}),2,1).metrics[2].value,"3,00");
});
test("SMC direction is scoped to the same decision bar and negative distance is honest",()=>{
 const level=c("smc.level","FAIL",{close:99},{level:100,distance:.5});
 const sweep=c("smc.sweep","PASS",{direction:1});
 assert.equal(directionOf(level,{conditions:[sweep,level]}),1);
 assert.match(present(level,2,directionOf(level,{conditions:[sweep,level]})).description,/ngược hướng/);
 assert.equal(directionOf(level,{conditions:[{...sweep,confirmed_bar_time:"other"},level]}),null);
 assert.equal(directionOf(level,{conditions:[sweep,sweep,level]}),null);
 assert.equal(present(c("smc.displacement","FAIL",{body:1},{minimum:2}),2).title,"Độ dịch chuyển của nến");
 assert.match(present(c("smc.fvg","FAIL",{fvg_direction:0,required_direction:1}),2).description,/Chưa có/);
 assert.equal(present(c("smc.structure","PASS",{bias:1},{},false)).title,"Cấu trúc thị trường");
});
test("Elliott normalized prices never appear as market prices and ABC rules remain distinct",()=>{
 const overlap=present(c("elliott.overlap","PASS",{normalized_pivots:[-100,-110]}),2);
 const abc=present(c("elliott.abc.structure","PASS",{a:-100,b:-110,origin:-90}),2);
 assert.deepEqual(overlap.metrics,[]);assert.deepEqual(abc.metrics,[]);
 for(const id of ["elliott.alternation","elliott.legs","elliott.extension","elliott.wave3","elliott.pivot_delay",
  "elliott.abc.alternation","elliott.abc.zigzag","elliott.abc.flat","elliott.abc.pattern"])
  assert.notEqual(present(c(id,"PASS")).title,"Điều kiện chưa có bản diễn giải");
 assert.match(summary(snap("elliott","SELL","Impulse complete / correction candidate")),/ngược hướng impulse/);
 assert.match(summary(snap("elliott","BUY","Zigzag candidate")),/theo hướng impulse trước/);
});
test("Hybrid uses its own votes including opposition and all WAIT",()=>{
 const votes=(a)=>a.map((target,i)=>({strategy:["wyckoff","smc","elliott"][i],target,decision:{}}));
 assert.match(summary(snap("hybrid","BUY","Consensus",{votes:votes([1,1,0])})),/2 phương pháp/);
 assert.match(summary(snap("hybrid","WAIT",null,{votes:votes([1,1,-1])})),/đối nghịch/);
 assert.match(summary(snap("hybrid","WAIT",null,{votes:votes([0,0,0])})),/Chưa đủ/);
});
test("lifecycle, unknown values and symbol precision",()=>{
 assert.equal(LIFECYCLE.NEW,"Vừa xác nhận");assert.equal(LIFECYCLE.ACTIVE,"Đang còn hiệu lực theo engine");
 assert.equal(LIFECYCLE.EXPIRED,"Đã hết hạn");assert.equal(LIFECYCLE.INVALIDATED,"Đã bị vô hiệu");
 assert.equal(STATUS.PENDING,"Đang chờ");assert.match(terminationReason("Sweep extreme was breached"),/xuyên/);
 assert.equal(price(null,2),"Chưa có dữ liệu");assert.equal(price(undefined,5),"Chưa có dữ liệu");
 assert.equal(price(NaN,2),"Chưa có dữ liệu");assert.equal(percent(Infinity),"Chưa có dữ liệu");
 assert.equal(price(2345.678,2),"2.345,68");assert.equal(price(1.12345,5),"1,12345");
 assert.equal(price(151.234,3),"151,234");assert.equal(price(18234,0),"18.234");
 assert.equal(present(c("unknown.id","PENDING")).title,"Điều kiện chưa có bản diễn giải");
 const missing=present(c("wyckoff.confirm","FAIL",{close:null},{level:undefined}),2);
 assert.doesNotMatch(JSON.stringify(missing),/NaN|undefined/);
 assert.match(summary({...snap("wyckoff","WAIT",null),signal:{direction:"WAIT",lifecycle:"EXPIRED"}}),/hết thời hạn/);
});
