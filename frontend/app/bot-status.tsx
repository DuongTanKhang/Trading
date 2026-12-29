"use client";
import {useEffect,useState} from "react";
import type {BotSnapshot} from "./bot-types";
import {botControlLabel,entryLabel} from "./bot-status-text";

const groupLabels:Record<string,string>={CONTROL:"Điều khiển",FEED:"Dữ liệu",CALENDAR:"Lịch phiên",
 SIGNAL:"Tín hiệu",PLAN:"Kế hoạch",SPREAD:"Spread",COST:"Chi phí",LOT:"Khối lượng và rủi ro",
 MARGIN:"Margin và SL/TP",KPI:"Mục tiêu ngày",RECONCILIATION:"Đối soát",BROKER:"Broker"};
const frameLabels:Record<string,string>={FRAME_UNAVAILABLE:"Thiếu nến hoặc thời gian nến không hợp lệ",
 FRAME_GAP_OR_CLOCK:"Khoảng nến hoặc đồng hồ chưa xác minh",CLOSED_HISTORY_GAP:"Lịch sử nến có khoảng trống chưa xác minh",
 FRAME_READ_FAILED:"Không đọc được nến từ MT5"};

export function BotStatus({bot,compact=false}:{bot?:BotSnapshot;compact?:boolean}){
 const [now,setNow]=useState<number|null>(null);
 useEffect(()=>{setNow(Date.now());const timer=setInterval(()=>setNow(Date.now()),2000);return()=>clearInterval(timer);},[]);
 const current=bot&&now!=null&&now>=bot.updated_at_msc&&now-bot.updated_at_msc<=10000?bot:undefined;
 const blockers=current?.active_blockers||[];
 const groups=Object.entries(blockers.reduce<Record<string,typeof blockers>>((out,b)=>{
  const group=b.group||"BROKER";(out[group]??=[]).push(b);return out;
 },{}));
 return <div className={compact?"qt-feed":"qt-bot-box"} role="status">
  <span>Bot · {botControlLabel(current)}</span>
  <span>Entry · {current?entryLabel(current):"Chưa có dữ liệu mới"}</span>
  {!compact&&current?.mode==="SHADOW"&&<small>Shadow · {current.shadow_control||"UNKNOWN"}
   {" · "}Sổ {current.shadow_ledger_ref||"UNKNOWN"} · Chưa đối soát {current.shadow_unresolved_positions??"—"}
   {" · "}Bản {current.shadow_runtime_version||"UNKNOWN"}</small>}
  {!compact&&current?.shadow_cycle_metrics&&<small>Chu kỳ · p50 {current.shadow_cycle_metrics.p50_ms} ms
   {" · "}p95 {current.shadow_cycle_metrics.p95_ms} ms · {current.shadow_cycle_metrics.samples} mẫu
   {" · "}DB {Math.round(current.shadow_cycle_metrics.database_bytes/1024)} KiB</small>}
  {!compact&&current?.simulation_equity&&<small>Vốn mô phỏng · {current.simulation_equity.equity} {current.simulation_equity.currency}
   {" · "}Đỉnh {current.simulation_equity.peak} · Đầu ngày {current.simulation_equity.day_start_equity}</small>}
  {!compact&&current?.simulation_equity&&<small>P&L mô phỏng đã đóng · {current.simulation_equity.realized_pnl??"—"}
   {" · "}Đang mở · {current.simulation_equity.floating_pnl??"—"}</small>}
  {current?.stop_reason&&<small>Lý do dừng gần nhất · {current.stop_reason}</small>}
  {!compact&&Object.entries(current?.frame_reasons||{}).map(([tf,reason])=><small key={tf}>
   {tf} · {frameLabels[reason]||reason}</small>)}
  {!compact&&Object.keys(current?.research_history_gaps||{}).length>0&&<small>
   Nghiên cứu có khoảng trống lịch sử chưa xác minh · {Object.keys(current?.research_history_gaps||{}).join(", ")}. Khung này chỉ dùng cho Observe/Shadow.
  </small>}
  {!compact&&current?.spread_snapshot&&<small>Spread · {String(current.spread_snapshot.price??"—")} giá ·
   {" "}{String(current.spread_snapshot.points??"—")} points · {String(current.spread_snapshot.bps??"—")} bps</small>}
  {!compact&&<><small>Lịch phiên · {current?.calendar_verification||"Chưa xác minh"}</small>
   {current?.session_policy==="DEMO_NATIVE_SESSION_V1"&&<small>MT5 Native Demo ·
    {" "}{current.native_session?current.native_session.grade:"Chưa đủ bằng chứng phiên"}</small>}
   {blockers.length>0&&<details><summary>Điều kiện đang chặn ({blockers.length})</summary>
    {groups.map(([group,items])=><div key={group}><strong>{groupLabels[group]||group}</strong>
     {items.map((b,i)=><small key={b.code+":"+i}>{b.label_vi||b.code} · {b.status||"UNKNOWN"} · {b.code}
      {(b.code==="DRAWDOWN_LIMIT"||b.code==="DAILY_LOSS_LIMIT")&&b.observed!=null&&b.required_value!=null&&
       <> · {Number(b.observed).toFixed(2)}% / giới hạn {String(b.required_value)}%</>}
      {b.code==="FREE_MARGIN_LIMIT"&&b.observed!=null&&b.required_value!=null&&
       <> · {String(b.observed)} / tối thiểu {String(b.required_value)} (tiền tài khoản)</>}
      {b.code==="SPREAD_LIMIT"&&b.observed!=null&&b.required_value!=null&&
       <> · {String(b.observed)} / {String(b.required_value)} {b.details?.cap_points!=null?"points":"bps"}</>}</small>)}
    </div>)}
   </details>}</>}
 </div>;
}
