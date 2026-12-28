# Native MT5 Demo Session V3.5

## Phạm vi

HEAD ban đầu là `10282fd` trên `main`. Giữ nguyên chiến lược, khung entry,
quản trị SL/TP, giới hạn rủi ro, dữ liệu và REAL_READ_ONLY. Không tự Arm, Start
hoặc gửi lệnh trong kiểm thử. Thay đổi local có sẵn của `frontend/next-env.d.ts`
được giữ nguyên.

MT5 cung cấp mẫu phiên theo thứ trong tuần. Mẫu này không xác minh ngày nghỉ,
ngày giao dịch của tài khoản hay thời điểm đóng nến D1/W1. Xem
[SymbolInfoSessionTrade](https://www.mql5.com/en/docs/marketinformation/symbolinfosessiontrade),
[SymbolInfoSessionQuote](https://www.mql5.com/en/docs/marketinformation/symbolinfosessionquote)
và [order_check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py).

## Chính sách phiên

- `STRICT_DATED` là mặc định. Lịch theo ngày đã duyệt tiếp tục phục vụ chính
  sách nghiêm ngặt, Swing, D1/W1 và ngày KPI.
- Quan sát và Shadow có thể dùng phiên tuần hiện tại để nghiên cứu khi chưa có
  lịch ngày. Dữ liệu này mang nhãn `NATIVE_WEEKLY_CURRENT_WINDOW` và không
  chứng minh lịch nghỉ.
- `DEMO_NATIVE_SESSION_V1` là lựa chọn riêng cho Demo đã xác minh, chỉ áp
  dụng SCALPING/INTRADAY. Phải chọn trong Bot Control, xác nhận khi Save,
  rồi Arm Demo và Start riêng. Phiên hiện tại là giao của trade/quote tuần,
  giới hạn trong ngày máy chủ và các hạn chế đã biết. Cần đủ thời gian giữ
  tối đa cộng 60 giây trước cutoff. Thay đổi chứng cứ phiên làm mất Arm.
- Native không tạo broker-day hay equity đầu ngày. Nếu bật KPI mà chưa có
  ngày/baseline đã xác minh, guard tiếp tục chặn. Các latch cũ và giới hạn
  drawdown, daily loss, số entry, margin vẫn được giữ.
- Website broker là nguồn bổ sung. Mâu thuẫn lịch đã biết vẫn chặn. Không tự
  đổi chính sách khi website lỗi. Order check thành công không bảo đảm khớp.

## Sử dụng

1. Mở Studio và kiểm tra Calendar Center. Indicator read-only
   `TradingStudioSessionEvidence` và `TradingStudioTimeEvidence` phải hoạt
   động trên đúng terminal đã gán. Kiểm tra clock và quyền terminal.
2. Trong Bot Control chọn SCALPING hoặc INTRADAY, rồi chọn
   **MT5 Native · Demo thử nghiệm** nếu muốn dùng chính sách này. Chọn mức
   rủi ro phù hợp và xác nhận khi lưu. Lựa chọn này không tự bật bot.
3. Theo dõi spread và các điều kiện còn thiếu. Chỉ khi đã xác minh Demo,
   nguồn dữ liệu, quyền giao dịch, rủi ro và phiên mới có thể Arm/Start.
   Chờ tín hiệu và xác nhận entry riêng. Giữ nguyên giới hạn spread và phí.

## Kiểm tra Windows chỉ đọc

Studio khởi động được, API và PostgreSQL sẵn sàng, web trả HTTP 200.
Kết quả tại thời điểm kiểm tra

| Slot | Mã | Mẫu phiên | Hồ sơ |
| --- | --- | --- | --- |
| Wyckoff | XAUUSD | Chưa có bản xuất | COST_MODEL_REQUIRED |
| SMC | #BTCUSD | 7 dòng trade, 7 dòng quote | DEMO_ASSUMED_BINDING |
| Elliott | XAUUSD | Chưa có bản xuất | COST_MODEL_REQUIRED |
| Hybrid | XAUUSD | Chưa có bản xuất | COST_MODEL_REQUIRED |

Cả bốn đọc được Bid/Ask, nhưng báo `SYSTEM_CLOCK_REFERENCE_REQUIRED`,
raw/qualified spread đều 0 và `NATIVE_SESSION_UNVERIFIED`. Mẫu xuất của SMC
chưa đủ để xác nhận phiên. Ba terminal còn lại chưa xuất indicator phiên.
Không xác nhận phiên hoặc spread đủ điều kiện giao dịch.

Kiểm tra tham chiếu thời gian ghi `SYSTEM_CLOCK_OFFSET_TOO_LARGE`. Lệnh
`w32tm /stripchart` quan sát độ lệch khoảng 1,104 giây so với
time.windows.com. Dịch vụ Windows Time chưa chạy. Terminal kết nối và tài
khoản cho phép giao dịch nhưng `terminal_trade_allowed=false` ở cả bốn.
Không chỉnh đồng hồ Windows, ngưỡng xác minh hay quyền Algo Trading.
Tất cả bot chưa Arm/Start.

### Kiểm tra lại sau khi gắn indicator trên XAUUSD

Cả bốn terminal đã nạp `TradingStudioTimeEvidence` và indicator phiên trên
chart XAUUSD. Bản phiên đang dùng khớp SHA-256 với bản trong dự án ở cả bốn
terminal. SMC giữ bản có tên `TradingStudioSessionEvidenceV33` và đã gỡ bản
cũ trùng đầu ra khỏi chart. Cả bốn tệp phiên và thời gian đều cập nhật.
Studio vẫn báo `TIME_BASIS_UNVERIFIED` và `NATIVE_SESSION_UNVERIFIED` do
`SYSTEM_CLOCK_REFERENCE_REQUIRED`. Quyền giao dịch terminal vẫn tắt. Hồ sơ
rủi ro XAUUSD chưa được xác minh, và cả bốn bot chưa Arm/Start.

### Khắc phục đồng hồ và dòng phiên trùng giờ

Đã đồng bộ Windows Time và kiểm tra lại bốn terminal đạt
`VERIFIED_TIME_BASIS`. MT5 trả cả dòng `00:00–00:00` vào cuối tuần. Bộ đọc
Native hiện chỉ bỏ qua dòng mơ hồ ngoài phạm vi ngày hiện tại và ngày trước
có thể giao phiên. Dòng mơ hồ liên quan vẫn chặn xác minh. Lịch theo ngày
`STRICT_DATED` giữ nguyên quy tắc. Kiểm thử trên dữ liệu MT5 hiện tại nhận
`NATIVE_TRADE_WINDOW_ACTIVE` ở cả bốn terminal. Quyền giao dịch terminal
vẫn tắt và bot chưa Arm/Start.

## Kiểm thử và tệp

Backend pytest đạt 306 bài và 14 subtest, có một cảnh báo Starlette/httpx.
Frontend đạt 3 bài test và typecheck. Docker Research build API/web thực
hiện build production frontend. Kiểm thử native dùng dữ liệu
giả lập, có kiểm tra chặn lệnh và phản hồi MARKET_CLOSED. Không gửi lệnh tới
broker. Việc khớp lệnh và quản trị vị thế trên
broker chưa được kiểm chứng bằng giao dịch thật.

Các phần chính gồm `mt5_native_session.py`, `broker_calendar/native.py`,
`autonomous_bot.py`, `bot_store.py`, `bot_api.py`, `demo_worker.py`,
`demo_state.py`, `quad_worker.py`, `real_market_worker.py`,
`instrument_profile.py`, `spread_policy.py`, `position_sizing.py`,
giao diện Bot Control/Status, Calendar Center và kiểu dữ liệu. Kiểm thử gồm
`backend/tests/test_mt5_native_session_v35.py` và `test_autonomous_bot.py`.

### Lưu Shadow khi còn thiếu điều kiện

Với tài khoản demo, có thể lưu lựa chọn Shadow trong Bot Control khi hồ sơ
rủi ro chưa hoàn tất. Bot giữ trạng thái chờ và hiển thị điều kiện còn thiếu.
Nhập ngân sách, xác nhận giới hạn và chi phí trong Risk rồi lưu Bot Control
để gắn hồ sơ hiện tại. Chuyển tab giữ lại các thay đổi chưa lưu.

Observe và Shadow có thể phân tích các nến MT5 quan sát được qua khoảng trống
lịch sử và hiển thị cảnh báo tương ứng. Chế độ Demo Auto vẫn yêu cầu kiểm tra
khung nến nghiêm ngặt. Shadow không gửi lệnh tới MT5. Kiểm thử bổ sung nằm ở
`backend/tests/test_shadow_pending.py`.
