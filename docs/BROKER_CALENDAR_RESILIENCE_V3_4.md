# Broker Calendar Resilience V3.4

## Phạm vi

Triển khai trên `main`, HEAD ban đầu `e2b4a6e`. Giữ nguyên chiến lược,
điều kiện entry, giới hạn risk/spread, sổ giao dịch và chế độ REAL_READ_ONLY.
Không tự Arm, Start hoặc gửi lệnh. Chính sách Demo vẫn yêu cầu lịch có bằng
chứng theo ngày đã được duyệt. Chưa bật chính sách giao dịch theo lịch thường.

Các phần thay đổi gồm `broker_calendar`, `session_calendar.py`,
`instrument_profile.py`, `quad_worker.py`, khóa lịch trong
`autonomous_bot.py`, API Calendar, Calendar Center và phần hiển thị spread.
Kiểm thử dùng dữ liệu giả lập và đọc trạng thái Windows. Không gửi lệnh broker.

## Tệp thay đổi

- Backend lịch `backend/app/broker_calendar/` gồm `models.py`, `compiler.py`,
  `repository.py`, `service.py`, `sources.py`, `providers/base.py` và `providers/hfm.py`.
- Backend thực thi và telemetry gồm `autonomous_bot.py`, `bot_api.py`,
  `instrument_profile.py`, `quad_worker.py`, `real_market_worker.py` và
  `session_calendar.py` trong `backend/app/`.
- Kiểm thử gồm `test_broker_aware_v32.py`, `test_broker_calendar_v33.py` và
  `test_broker_calendar_v34.py` trong `backend/tests/`.
- Giao diện gồm `frontend/app/bot-types.ts`, `calendar-center.tsx` và
  `risk-calculator.tsx`. Tài liệu gồm `README.md` và tài liệu này.
- `frontend/next-env.d.ts` đã có thay đổi trước khi bắt đầu và được giữ nguyên.

## Nguồn và chứng cứ

HFM được nhận diện theo server và metadata mã chính xác. Bộ tải chỉ dùng HTTPS
và URL trong allowlist, xác minh TLS mặc định. Lỗi mạng, từ chối truy cập và
mâu thuẫn nội dung được báo riêng. Các URL VN/EN của lịch có thể thay thế nhau
khi lỗi kết nối tạm thời. Bộ tải không chuyển locale để vượt HTTP 403 hoặc
challenge. Retry có giới hạn và jitter, chạy nền.

Kết quả kiểm tra Windows ngày 27/12/2026

| Nguồn | Kết quả |
| --- | --- |
| [Lịch VN](https://www.hfm.com/int/vn/trading-instruments/trading-hours) | TLS/network timeout |
| [Lịch EN](https://www.hfm.com/int/en/trading-instruments/trading-hours) | TLS/network timeout |
| [Crypto](https://www.hfm.com/int/en/trading-instruments/cryptocurrency) | HTTP 403 |
| [Contact](https://www.hfm.com/int/en/contact-us) | TLS/network timeout |
| [Sản phẩm](https://www.hfm.com/int/vn/trading-instruments/single-product?symbol=%23BTCUSD) | TLS/network timeout |

DNS phân giải và TCP 443 kết nối được trong lần kiểm tra. curl vẫn timeout
khi thiết lập HTTPS. Đây là kết quả tại thời điểm kiểm tra, không chứng minh
HFM luôn không truy cập được. Không tắt xác minh TLS hoặc thay đổi proxy.

Cache lưu bytes theo SHA256 cùng URL, vai trò, nguồn gốc, thời điểm và hạn
6 giờ trong SQLite. Cache sau restart giữ thời điểm gốc. Cache trực tiếp có thể
dùng chung cho các slot, còn nguồn trình duyệt bị giới hạn theo scope đã nhập.
Không gia hạn bằng cách nhập lại cùng bytes. Nguồn mới thay đổi trong lúc
thiếu nguồn khác sẽ yêu cầu đối chiếu lại lịch cũ.

## Nhập nguồn bằng trình duyệt

1. Trong Calendar Center chọn **Mở nguồn chính thức HFM**. Nếu trình duyệt
   đọc được, lưu trang gốc dưới dạng HTML.
2. Chọn **Import tài liệu nguồn**, loại nguồn và URL đã mở. Nhập đúng thời
   điểm lưu, chọn tệp tối đa 2 MB, xác nhận nguồn đã đối chiếu.
3. Lặp lại cho các vai trò còn thiếu. Backend kiểm URL canonical, cấu trúc,
   vai trò và dữ liệu; chỉ đọc HTML thụ động. Hash bảo vệ tính toàn vẹn sau
   khi lưu, không chứng minh độc lập tính xác thực của trang do người dùng nộp.
4. Khi đủ bằng chứng, chọn **Xem và xác nhận lịch**. Xác nhận phải đúng
   account, server, symbol và phiên hiện tại. Sau đó vẫn cần Arm/Start thủ công
   nếu các guard khác đều đạt.

Nếu trình duyệt cũng bị chặn, cần chờ nguồn chính thức truy cập được hoặc dùng
cache còn hạn. Không dùng HTML tự dựng, bản sao văn bản hoặc fixture làm nguồn
production. HTML không có canonical phù hợp sẽ bị từ chối.

Broker chưa có adapter vẫn ở chế độ nghiên cứu. Mục nhập lịch đã đối chiếu
cho phép dùng lịch theo ngày và tài liệu gốc đã có. Lịch này cần được xác nhận
cho đúng binding MT5 hiện tại. Sau khi đổi stream hoặc account, cần đối chiếu lại.

## Độ phủ và giờ phiên

Mẫu tuần từ MT5 chỉ mô tả weekday. Lịch ngoại lệ HFM công bố các ngày riêng,
gồm 31/12/2026 đóng sớm 23:00 và 01/01/2027 mở muộn 02:00 theo GMT+2,
tương ứng 21:00 UTC và 00:00 UTC. Dấu gạch chỉ có ý nghĩa trong cột ngày
được công bố. Ngày 27/12 không có cột riêng.

Trang crypto mô tả giờ thường và khoảng bảo trì Chủ nhật 09:00–13:00.
Trang contact nêu nghỉ 09:00–09:30 theo giờ server. Khoảng hợp của hai nguồn
được hạn chế cho lệnh mới, gồm cả phần bảo trì chưa chắc chắn.
Xem [Crypto](https://www.hfm.com/int/en/trading-instruments/cryptocurrency)
và [Contact](https://www.hfm.com/int/en/contact-us).

Khi có nguồn giờ thường phù hợp và clock/native hợp lệ, UI có thể hiển thị
`REGULAR_SESSION_PROPOSAL` cho ngày thường. Đó là dự kiến nghiên cứu,
`INCOMPLETE_EXCEPTION_COVERAGE` vẫn chặn giao dịch. Các ngày này không được
thêm vào coverage thực thi. Lịch đã duyệt theo ngày vẫn ưu tiên ngoại lệ,
giờ nghỉ, DST và từng segment. Không suy ra ngày KPI từ giờ máy tính.

## Spread

Worker thu quote hợp lệ ngay khi feed và clock đã xác minh, gắn account,
server qua fingerprint, stream, epoch, generation và clock binding. Quote
trùng timestamp không tăng số mẫu. Gap trên 30 giây, đảo thời gian hoặc đổi
binding làm mất baseline tương ứng. Bộ đệm giới hạn bộ nhớ và cửa sổ 15 phút.

Khi có lịch được duyệt, chỉ lấy quote trước quote hiện tại nằm trong đúng
segment đã xác minh để tính p50/p95. Vẫn yêu cầu ít nhất 20 mẫu, độ phủ 5 giây,
độ mới và các giới hạn spread/risk hiện hành. Số mẫu raw không cấp quyền trade.

## Nghiệm thu Windows

Lần kiểm tra chỉ đọc launcher đang chạy bản trước, không restart các worker.
Launcher READY, 4/4 terminal kết nối. SMC #BTCUSD trên HFMarketsGlobal-Demo4
LIVE và clock VERIFIED. Smoke đọc snapshot thật trong 12 giây qua bộ đệm mới
ghi nhận 4 timestamp khác nhau, p50 khoảng 7,8181 bps, p95 7,8181 bps.
Trần đã duyệt là 12 bps. Qualified bằng 0 vì lịch hiện chưa được xác minh.
Ba slot còn lại có feed/clock STALE và đang OBSERVE. Cả bốn chưa Arm.
Kết quả smoke không phải xác nhận phiên hoặc quyền giao dịch.

Trên bản đang sửa, backend pytest đạt 277 bài và 14 subtest, có một cảnh báo
Starlette/httpx. Frontend đạt 3 bài test, typecheck và production build.
Docker Research build API và web thành công. Nguồn HFM chưa tải trực tiếp
được trên máy này.
Chưa nghiệm thu import bằng HTML HFM thực tế hoặc giao dịch end-to-end.
Để dùng bản mới, khởi động lại Studio theo hướng dẫn Windows sau khi lưu
công việc. Không tự khởi động bot.
