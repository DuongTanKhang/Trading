"""Bounded, deduplicated decision transitions. No quotes or account identifiers in output."""
from collections import Counter
from .analysis_trace import stable_id

VERSION="entry-funnel-1.0"
REASONS_VI={
    "WAIT_ZONE_REACTION":"Giá chưa có phản ứng hợp lệ tại vùng.",
    "WAIT_SETUP_REACTION":"Đang chờ phản ứng của setup.",
    "CONTEXT_MISMATCH":"Bối cảnh đang ngược hướng setup.",
    "METHOD_EVIDENCE_PENDING":"Chưa đủ bằng chứng xác nhận của phương pháp.",
    "ENTRY_EXPIRED_OR_GAP":"Cửa sổ entry đã hết hạn hoặc thiếu nến.",
    "MISSED_ENTRY":"Giá đã đi quá xa vùng entry nghiên cứu.",
    "STRUCTURAL_INVALIDATED":"Giá đã phá mức vô hiệu hóa cấu trúc.",
    "STRUCTURAL_EXIT_TARGET_UNAVAILABLE":"Chưa có mục tiêu cấu trúc hợp lệ theo hướng lệnh.",
    "MIN_LOT_EXCEEDS_BUDGET":"Khối lượng tối thiểu vượt ngân sách rủi ro.",
    "TRADING_DISABLED":"Quyền giao dịch broker đang tắt.",
    "SHADOW_POSITION_OPEN":"Đang có vị thế mô phỏng của phiên bản này.",
    "DAILY_ENTRY_CAP":"Đã đạt giới hạn số entry trong ngày.",
    "DUPLICATE_SETUP":"Setup này đã được xử lý.",
    "SIMULATED_FILL_CREATED":"Đã tạo vị thế mô phỏng.",
    "TARGET_UNVERIFIED":"Chưa đủ bằng chứng cho mục tiêu ngày.",
    "TARGET_REACHED":"Đã đạt mục tiêu ngày.",
    "PROFILE_BINDING_REQUIRED":"Chưa gắn hồ sơ rủi ro và chi phí.",
    "FEED_UNVERIFIED":"Dữ liệu thị trường chưa được xác minh.",
    "FRAME_UNAVAILABLE":"Khung thời gian cần thiết chưa sẵn sàng.",
    "INVALID_STOP":"SL hoặc TP không hợp lệ theo giá và giới hạn mã.",
    "COST_TO_REWARD_LIMIT":"Chi phí vượt giới hạn so với lợi nhuận dự kiến.",
    "CALENDAR_UNVERIFIED_OR_CLOSED":"Phiên chưa xác minh hoặc đang đóng.",
    "SPREAD_DISTRIBUTION_REQUIRED":"Thiếu phân bố spread đủ điều kiện.",
}

class EntryFunnel:
    def __init__(self,store,key):
        self.store,self.key=store,key
        self.seen=set()

    def record(self,stage,reason,*,now,version,style=None,variant=None,tf=None,setup=None,
               candidate=None,known=None,checks=(),profile=None,transition=None,session=None):
        uid=stable_id(VERSION,self.key,version,style,variant,session,stage,reason,tf,setup,candidate,
                      transition if transition is not None else known)
        if uid in self.seen:return
        self.store.append(*self.key,"entry-funnel",uid,{"schema":VERSION,"stage":stage,"reason":reason,
            "observed_at_msc":now,"known_at_msc":known,"version":version,"style":style,
            "variant":variant,"method":self.key[1],"session":session,"timeframe":tf,"setup_id":setup,"candidate_id":candidate,
            "checks":list(checks),"profile_hash":profile})
        self.seen.add(uid)
        if len(self.seen)>20000:self.seen.clear()

def report(store,key,start,end,*,limit=100,style=None,variant=None,session=None):
    import json
    with store.db() as db:
        rows=db.execute("""SELECT id,payload FROM records WHERE scope=? AND slot=? AND symbol=?
            AND kind='entry-funnel' AND created>=? AND created<? ORDER BY seq DESC""",(*key,start,end)).fetchall()
    events=[{"id":r["id"],**json.loads(r["payload"])} for r in rows]
    for event in events:event["reason_vi"]=REASONS_VI.get(event.get("reason"))
    facets={field:sorted({str(r.get(field) or "BASELINE") for r in events})
            for field in ("style","variant","session")}
    events=[r for r in events if (not style or (r.get("style") or "BASELINE")==style)
            and (not variant or (r.get("variant") or "BASELINE")==variant)
            and (not session or (r.get("session") or "BASELINE")==session)]
    stages=Counter(r["stage"] for r in events)
    reasons=Counter(r["reason"] for r in events if r["stage"].endswith(("REJECTED","WAIT","SKIPPED")))
    return {"schema":VERSION,"start_msc":start,"end_msc":end,"facets":facets,"stages":dict(stages),"reason_labels":REASONS_VI,
            "reasons":reasons.most_common(20),"events":events[:limit],
            "historical_complete":False}
