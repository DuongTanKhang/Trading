import type {Condition,Decision,Metric,PresentedCondition,SignalSnapshot} from "./insight-types";

export const STATUS:Record<string,string>={PASS:"Đạt",FAIL:"Chưa đạt",PENDING:"Đang chờ",NOT_APPLICABLE:"Không áp dụng"};
export const LIFECYCLE:Record<string,string>={NEW:"Vừa xác nhận",ACTIVE:"Đang còn hiệu lực theo engine",
 EXPIRED:"Đã hết hạn",INVALIDATED:"Đã bị vô hiệu",NONE:"Chưa có thiết lập"};
export const METHODS:Record<string,string>={wyckoff:"Wyckoff",smc:"Smart Money Concepts",elliott:"Elliott Wave",hybrid:"Hybrid"};
export const num=(v:unknown):number|null=>typeof v==="number"&&Number.isFinite(v)?v:null;
export function price(v:unknown,digits?:number):string {
 const n=num(v);if(n===null)return "Chưa có dữ liệu";
 const d=typeof digits==="number"&&Number.isInteger(digits)?Math.min(16,Math.max(0,digits)):undefined;
 return new Intl.NumberFormat("vi-VN",{minimumFractionDigits:d??0,maximumFractionDigits:d??8}).format(n);
}
export function percent(v:unknown):string {
 const n=num(v);return n===null?"Chưa có dữ liệu":new Intl.NumberFormat("vi-VN",
  {style:"percent",minimumFractionDigits:1,maximumFractionDigits:1}).format(n);
}
export function stamp(v?:string|null):string {
 if(!v||!Number.isFinite(Date.parse(v)))return "Chưa xác định";
 return new Intl.DateTimeFormat("vi-VN",{timeZone:"UTC",dateStyle:"short",timeStyle:"short"}).format(new Date(v))+" UTC";
}
export function directionOf(c:Condition,decision:Decision):number|null {
 const own=num(c.observed?.direction);
 if(own===1||own===-1)return own;
 if(c.id!=="smc.level")return null;
 const matches=decision.conditions.filter(x=>x.id==="smc.sweep"&&
  x.confirmed_bar_time===c.confirmed_bar_time);
 if(matches.length!==1)return null;
 const d=num(matches[0].observed?.direction);return d===1||d===-1?d:null;
}
export function presentCondition(c:Condition,digits?:number,direction?:number|null):PresentedCondition {
 const o=c.observed??{},t=c.threshold??{},p=(v:unknown)=>price(v,digits);
 const m=(label:string,value:string,expected?:string):Metric=>({label,value,expected});
 const result=(title:string,description:string,metrics:Metric[]=[]):PresentedCondition=>({title,description,metrics});
 const passed=c.status==="PASS",failed=c.status==="FAIL";
 const state=(yes:string,no:string,wait:string)=>passed?yes:failed?no:wait;
 switch(c.id){
  case "history":return result("Số nến đóng", "Engine cần đủ nến trước khi đánh giá thiết lập.",
   [m("Nến hiện có",price(o.bars,0),"≥ "+price(t.minimum,0))]);
  case "wyckoff.sweep_range":case "smc.sweep_range":{
   const h=num(o.high),l=num(o.low),cl=num(o.close),hi=num(o.range_high),lo=num(o.range_low);
   let desc=state("Engine ghi nhận quét biên và phục hồi.","Chưa có quét biên hợp lệ.","Đang chờ quét biên.");
   if(passed&&h!==null&&l!==null&&cl!==null&&hi!==null&&lo!==null){
    if(h>hi&&cl<hi&&l>=lo)desc="Giá vượt đỉnh vùng "+p(hi)+" lên "+p(h)+" rồi đóng trở lại tại "+p(cl)+".";
    else if(l<lo&&cl>lo&&h<=hi)desc="Giá xuyên đáy vùng "+p(lo)+" xuống "+p(l)+" rồi phục hồi, đóng tại "+p(cl)+".";
   }
   return result("Quét biên vùng giá",desc,[m("Đỉnh vùng",p(hi)),m("Đáy vùng",p(lo)),
    m("Đỉnh nến",p(h)),m("Đáy nến",p(l)),m("Giá đóng",p(cl))]);
  }
  case "wyckoff.volume":return result("Hoạt động tick tương đối",
   "Tick volume bằng "+percent(o.relative)+" trung vị. Ngưỡng tối thiểu "+percent(t.minimum_relative)+
   ". Tick volume phản ánh hoạt động của feed broker.",
   [m("Tick volume",price(o.volume,0)),m("Trung vị",price(o.median,1)),
    m("Tỷ lệ",percent(o.relative),"≥ "+percent(t.minimum_relative))]);
  case "wyckoff.sweep":case "smc.sweep":{
   const d=num(o.direction),wy=c.id==="wyckoff.sweep";
   const title=wy?(d===1?"Ứng viên Spring":d===-1?"Ứng viên Upthrust":"Ứng viên quét biên"):"Ứng viên quét thanh khoản";
   return result(title,state("Engine đang theo dõi cực trị của ứng viên đã ghi nhận.",
    "Ứng viên quét chưa đạt.","Đang chờ ứng viên quét."),[m("Cực trị sweep",p(o.extreme))]);
  }
  case "wyckoff.extreme":case "smc.extreme":return result("Kiểm tra cực trị sweep",
   state("Cực trị ứng viên được giữ theo quy tắc.","Giá đã xuyên cực trị theo quy tắc.","Đang chờ kiểm tra cực trị."),
   [m("Đáy nến",p(o.low)),m("Đỉnh nến",p(o.high)),m("Cực trị",p(t.extreme))]);
  case "wyckoff.confirm":case "smc.level":{
   const d=direction===1||direction===-1?direction:num(o.direction);
   const close=num(o.close),level=num(t.level),distance=close!==null&&level!==null&&(d===1||d===-1)?(close-level)*d:null;
   let desc=state("Giá đóng đạt điều kiện xác nhận.","Đang chờ nến đóng vượt mức xác nhận.","Chưa xác định được điều kiện xác nhận.");
   if(distance!==null){
    desc=distance<0?"Giá đóng đi ngược hướng cần xác nhận một khoảng "+p(-distance)+".":
     "Giá đóng cách mức xác nhận "+p(distance)+" theo hướng cần xác nhận.";
    desc+=" Ngưỡng khoảng cách là "+p(t.distance)+".";
   }
   return result(c.id==="wyckoff.confirm"?"Xác nhận SOS / SOW":"Mức xác nhận",desc,
    [m("Giá đóng",p(close)),m("Mức xác nhận",p(level)),
     ...(distance!==null?[m("Khoảng cách theo hướng",p(distance),"> "+p(t.distance))]:
      [m("Khoảng cách yêu cầu",p(t.distance))])]);
  }
  case "smc.displacement":return result("Độ dịch chuyển của nến",
   state("Thân nến đạt ngưỡng displacement.","Thân nến chưa đạt ngưỡng displacement.","Đang chờ nến dịch chuyển."),
   [m("Thân nến",p(o.body),"≥ "+p(t.minimum))]);
  case "smc.fvg":return result("FVG cùng hướng",
   state("Có FVG phù hợp với hướng sweep.","Chưa có FVG cùng hướng.","Đang chờ FVG cùng hướng."),
   [m("Hướng FVG",bias(o.fvg_direction)),m("Hướng yêu cầu",bias(o.required_direction))]);
  case "smc.fvg_context":return result("Bối cảnh FVG và displacement",
   "Thông tin bối cảnh của nến hiện tại, không phải điều kiện bắt buộc riêng.",
   [m("Hướng FVG",bias(o.fvg_direction)),m("Thân nến",p(o.body),"≥ "+p(t.body_minimum))]);
  case "smc.structure":return result("Cấu trúc thị trường",
   "Thiên hướng cấu trúc là bối cảnh, không tự tạo tín hiệu.",[m("Thiên hướng",bias(o.bias))]);
  case "elliott.pivot_delay":return result("Pivot đã xác nhận",
   "Pivot chỉ được biết sau khi đủ nến bên phải.",
   [m("Pivot hiện có",price(o.pivots,0),"≥ "+price(t.minimum,0)),m("Nến bên phải",price(o.right_bars,0))]);
  case "elliott.alternation":return result("Sáu pivot luân phiên",
   state("Các cực trị luân phiên theo cấu trúc impulse.","Chưa đạt cấu trúc sáu cực trị luân phiên.","Đang chờ pivot."),
   [m("Số pivot",price(o.pivots,0),"6")]);
  case "elliott.legs":return result("Các chân sóng 1, 3, 5",
   state("Ba chân sóng tiến theo hướng impulse.","Có chân sóng chưa tiến đúng hướng.","Đang chờ kiểm tra các chân sóng."),
   [m("Độ dài sóng 1",p(o.w1)),m("Độ dài sóng 3",p(o.w3)),m("Độ dài sóng 5",p(o.w5))]);
  case "elliott.overlap":return result("Thứ tự sóng 2 và 4",
   state("Thứ tự các pivot đáp ứng quy tắc impulse strict.","Thứ tự pivot chưa đáp ứng quy tắc impulse strict.","Đang chờ kiểm tra thứ tự pivot."));
  case "elliott.extension":return result("Sóng 5 vượt sóng 3",
   state("Sóng 5 vượt sóng 3 theo hướng impulse.","Sóng 5 chưa vượt sóng 3 theo quy tắc.","Đang chờ kiểm tra sóng 5."));
  case "elliott.wave3":return result("Sóng 3 không ngắn nhất",
   state("Độ dài sóng 3 đáp ứng quy tắc.","Sóng 3 chưa đáp ứng quy tắc độ dài.","Đang chờ kiểm tra độ dài."),
   [m("Độ dài sóng 3",p(o.w3),"≥ "+p(t.minimum))]);
  case "elliott.abc.alternation":return result("Pivot A, B, C",
   state("Ba pivot ABC luân phiên đúng hướng.","Pivot ABC chưa luân phiên đúng hướng.","Đang chờ pivot ABC."));
  case "elliott.abc.structure":return result("Cấu trúc ABC và origin",
   state("ABC giữ được origin theo quy tắc.","Cấu trúc ABC chưa giữ được origin.","Đang chờ kiểm tra cấu trúc ABC."));
  case "elliott.abc.zigzag":return result("Ứng viên Zigzag",
   state("Tỷ lệ hồi và hướng C phù hợp Zigzag.","Cấu trúc chưa đáp ứng Zigzag.","Đang chờ kiểm tra Zigzag."),
   [m("Tỷ lệ hồi B",percent(o.retracement),percent(t.min)+" đến dưới "+percent(t.max_exclusive))]);
  case "elliott.abc.flat":return result("Ứng viên Flat",
   state("Tỷ lệ hồi và khoảng cách C phù hợp Flat.","Cấu trúc chưa đáp ứng Flat.","Đang chờ kiểm tra Flat."),
   [m("Tỷ lệ hồi B",percent(o.retracement),percent(t.min)+" – "+percent(t.max)),
    m("Khoảng cách C–A",p(o.distance),"≤ "+p(t.max_distance))]);
  case "elliott.abc.pattern":return result("Mẫu ABC đơn giản",
   state("Engine nhận diện ứng viên ABC phù hợp.","Chưa có ứng viên Zigzag hoặc Flat phù hợp.","Đang chờ mẫu ABC."));
  case "hybrid.agreement":return result("Đồng thuận phương pháp",
   state("Có ít nhất hai phiếu cùng hướng.","Chưa đủ hai phiếu cùng hướng.","Đang chờ đồng thuận."),
   [m("BUY",price(o.buy,0)),m("SELL",price(o.sell,0)),m("WAIT",price(o.wait,0),"Tối thiểu "+price(t.minimum,0)+" phiếu cùng hướng")]);
  case "hybrid.no_opposition":return result("Không có phiếu đối nghịch",
   state("Không có phiếu đối nghịch với hướng đồng thuận.","Có phiếu đối nghịch với hướng đồng thuận.","Đang chờ đủ phiếu cùng hướng."));
  default:return result("Điều kiện chưa có bản diễn giải","Trạng thái do engine cung cấp. Xem dữ liệu kỹ thuật để kiểm tra quy tắc.");
 }
}
export function bias(v:unknown):string {return v===1?"Tăng":v===-1?"Giảm":v===0?"Trung tính":"Chưa có dữ liệu";}
const EVENTS:Record<string,string>={
 "SC / Phase A":"Ứng viên cao trào bán","BC / Phase A":"Ứng viên cao trào mua","AR / Phase B":"Phản ứng tự động",
 ST:"Kiểm tra thứ cấp","Spring / Phase C":"Ứng viên quét đáy và phục hồi","UT / Phase C":"Ứng viên quét đỉnh thất bại",
 "SOS / Phase D":"Xác nhận sức mạnh","SOW / Phase D":"Xác nhận suy yếu","LPS / LPSY candidate":"Ứng viên kiểm tra hỗ trợ hoặc cung",
 "Phase E breakout":"Tiếp diễn thoát vùng","Liquidity sweep":"Quét thanh khoản","MSS / sweep confirmation":"Xác nhận sau quét",
 BOS:"Phá cấu trúc (BOS)",CHoCH:"Đổi đặc tính (CHoCH)",FVG:"Khoảng trống giá trị hợp lý (FVG)",
 "Order block candidate":"Ứng viên Order Block","Swing high":"Đỉnh swing","Swing low":"Đáy swing",
 "FVG invalidated":"FVG không còn hợp lệ","FVG mitigated":"Giá đã chạm FVG",
 "OB invalidated":"OB không còn hợp lệ","OB mitigated":"Giá đã chạm OB",
 EQH:"Ứng viên đỉnh ngang bằng",EQL:"Ứng viên đáy ngang bằng","Impulse complete / correction candidate":"Impulse hoàn tất, ứng viên điều chỉnh",
 "Zigzag candidate":"Ứng viên Zigzag","Flat candidate":"Ứng viên Flat","Count invalidated":"Count không còn hợp lệ"
};
for(const n of ["1","2","3","4","5","A","B","C"])EVENTS["Wave "+n]="Sóng "+n;
export const eventTitle=(kind:string)=>EVENTS[kind]??"Sự kiện bối cảnh";
export const directionLabel=(d:string)=>d==="BUY"?"Tín hiệu mua":d==="SELL"?"Tín hiệu bán":"Đang chờ xác nhận";
export function terminationReason(reason?:string|null):string|undefined {
 const reasons:Record<string,string>={
  "Sweep extreme was breached":"Giá đã xuyên cực trị của ứng viên quét.",
  "Impulse origin breached":"Giá đã xuyên origin của impulse.",
  "Impulse count expired":"Ứng viên đếm sóng đã hết thời hạn.",
  "Signal hold window ended":"Thời hạn giữ tín hiệu đã kết thúc.",
  "Wyckoff phase window ended":"Cửa sổ giai đoạn Wyckoff đã kết thúc.",
  "Sweep confirmation window ended":"Cửa sổ chờ xác nhận sau quét đã kết thúc.",
  "Engine target changed":"Engine đã thay đổi hướng mục tiêu."
 };
 return reason?reasons[reason]:undefined;
}
export function summary(s:SignalSnapshot):string {
 const d=s.signal.direction,trigger=s.signal.trigger,wait=d==="WAIT";
 if(s.unavailable)return "Chưa có phân tích được xác minh cho lựa chọn hiện tại.";
 if(s.signal.lifecycle==="EXPIRED")return "Thiết lập trước đã hết thời hạn theo engine. Cần một thiết lập mới để xác nhận tín hiệu.";
 if(s.signal.lifecycle==="INVALIDATED")return "Thiết lập trước không còn hợp lệ theo engine. Xem các điều kiện và bằng chứng để biết nguyên nhân.";
 if(s.slot==="hybrid"){
  const votes=s.insight.votes??[],buy=votes.filter(v=>v.target===1).length,sell=votes.filter(v=>v.target===-1).length;
  if(!votes.length)return "Chưa có đủ dữ liệu phiếu để giải thích đồng thuận.";
  if(buy&&sell)return "Có phiếu mua và bán đối nghịch. Hybrid chờ theo quy tắc không có phiếu ngược hướng.";
  return wait?"Chưa đủ hai phiếu cùng hướng để tạo tín hiệu Hybrid.":
   "Có "+(d==="BUY"?buy:sell)+" phương pháp cùng hướng và không có phiếu đối nghịch theo quy tắc Hybrid.";
 }
 if(s.slot==="wyckoff"){
  if(trigger==="SOW"&&!wait)return "Giá quét đỉnh vùng rồi đóng trở lại trong vùng, tạo ứng viên Upthrust. Giá sau đó đóng dưới mức xác nhận theo quy tắc SOW của engine.";
  if(trigger==="SOS"&&!wait)return "Giá quét đáy vùng rồi phục hồi, tạo ứng viên Spring. Giá sau đó đóng trên mức xác nhận theo quy tắc SOS của engine.";
  return wait?"Wyckoff theo dõi quét biên, hoạt động tick và mức xác nhận. Chưa có tín hiệu được xác nhận ở nến đang xét.":
   "Engine ghi nhận tín hiệu Wyckoff theo các điều kiện xác nhận trong bản ghi.";
 }
 if(s.slot==="smc"){
  if(!wait&&trigger==="MSS / sweep confirmation")return "Engine ghi nhận quét thanh khoản, sau đó xác nhận bằng giá đóng, displacement và FVG cùng hướng. BOS, CHoCH và Order Block chỉ cung cấp bối cảnh.";
  return wait?"SMC chờ quét thanh khoản và các điều kiện giá đóng, displacement, FVG cùng hướng. Xem trạng thái từng điều kiện bên dưới.":
   "Engine ghi nhận tín hiệu SMC theo các điều kiện trong bản ghi.";
 }
 if(s.slot==="elliott"){
  if(!wait&&trigger==="Impulse complete / correction candidate")return "Engine nhận diện một impulse strict qua sáu pivot. Hướng tín hiệu là ứng viên điều chỉnh ngược hướng impulse, chưa phải dự báo chắc chắn.";
  if(!wait&&(trigger==="Zigzag candidate"||trigger==="Flat candidate"))return "Engine nhận diện ứng viên ABC đơn giản. Hướng tín hiệu theo hướng impulse trước đó, có thể khác thiên hướng của đoạn điều chỉnh.";
  return "Elliott đang đánh giá pivot đã xác nhận và quy tắc impulse hoặc ABC đơn giản. Các cách đếm sóng khác vẫn có thể tồn tại.";
 }
 return "Chưa có diễn giải cho phương pháp này.";
}
export const EXECUTION:Record<string,string>={READ_ONLY:"Chỉ đọc",PAUSED:"Tạm dừng",GUARD_BLOCKED:"Bị chặn bởi kiểm soát rủi ro",
 POSITION_OPEN:"Đang có vị thế",ELIGIBLE:"Đủ điều kiện theo kiểm soát hiện tại"};
