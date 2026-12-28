const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs");
const ts=require("typescript"),Module=require("node:module"),path=require("node:path");
const file=path.resolve(__dirname,"../app/chart-layout.ts"),mod=new Module(file,module);
mod.filename=file;
mod._compile(ts.transpileModule(fs.readFileSync(file,"utf8"),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText,file);
const {chartPriceRange,chartColumns,clipPriceBand,labelLeft}=mod.exports;

test("nearby zones fit with padding and distant levels do not flatten candles",()=>{
 const near=chartPriceRange(100,110,[{low:111,high:113}],.01);
 assert.ok(near.low<100&&near.high>113);
 const far=chartPriceRange(100,110,[{low:1000,high:1005}],.01);
 assert.deepEqual(far,chartPriceRange(100,110,[],.01));
 const flat=chartPriceRange(100,100,[],.01);
 assert.ok(flat.low<100&&flat.high>100);
});
test("labels and partially visible bands stay inside the plot",()=>{
 assert.equal(labelLeft(295,110,8,300),188);
 assert.equal(labelLeft(-40,110,8,300),10);
 assert.deepEqual(clipPriceBand(95,105,{low:100,high:110}),{low:100,high:105});
 assert.equal(clipPriceBand(111,112,{low:100,high:110}),null);
 assert.equal(clipPriceBand(105,104,{low:100,high:110}),null);
});
test("plot reserves space after the last candle and for the price axis",()=>{
 const c=chartColumns(640,55);
 assert.ok(c.left+c.step*55<c.right&&c.right<640);
 assert.ok(c.axis>0);
});
