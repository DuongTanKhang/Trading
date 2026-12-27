import type {BotSnapshot} from "./bot-types";

export function botControlLabel(bot?:Pick<BotSnapshot,"armed"|"running"|"control_state"|"stop_reason">) {
 if(!bot)return "Chưa có trạng thái mới";
 if(bot.running&&bot.armed)return "Đã bật · đang theo dõi";
 if(bot.armed)return "Đã Arm · chờ Start";
 if(bot.control_state==="KILLED")return "Đã dừng khẩn";
 if(bot.control_state==="PAUSED")return "Đã tạm dừng";
 return "Chưa bật";
}

export const entryLabels:Record<string,string>={
 WAITING_SETUP:"Chờ setup",WAITING_CONFIRMATION:"Chờ xác nhận",WAIT_SPREAD:"Chờ spread phù hợp",
 WAIT_CALENDAR:"Chờ lịch phiên",WAIT_KPI:"Chờ mục tiêu ngày",WAIT_RISK:"Chờ kiểm tra rủi ro",
 POSITION_OPEN:"Có vị thế",RECONCILIATION_REQUIRED:"Cần đối soát",
 READY_FOR_PREFLIGHT:"Sẵn sàng kiểm tra trước lệnh"
};

export function entryLabel(bot?:Pick<BotSnapshot,"entry_state">) {
 return bot?.entry_state?entryLabels[bot.entry_state]||bot.entry_state:"Chưa đánh giá";
}

export function matchesBotSession(bot:Pick<BotSnapshot,"stream_id"|"stream_epoch"|"generation"|"symbol">|undefined,
 panel:{stream_id?:string;stream_epoch?:number;generation?:number;symbol?:string}|undefined) {
 return !!bot&&!!panel&&bot.stream_id===panel.stream_id&&bot.stream_epoch===panel.stream_epoch&&
  bot.generation===panel.generation&&bot.symbol===panel.symbol;
}
