# Vùng dự báo và phản ứng giá

Tính năng nghiên cứu trên bốn terminal sử dụng dữ liệu của chính slot đó. Tín hiệu sớm không đi vào luồng đặt lệnh. Tín hiệu chiến lược đóng nến, risk guard, ledger và quyền REAL_READ_ONLY giữ nguyên.

## Luồng dữ liệu

1. Worker nhận nến đóng và chạy engine chiến lược hiện có.
2. `ZonePlanner` lập vùng từ cấu trúc đã biết. Mỗi vùng có ID ổn định theo phạm vi, phiên bản, tham số và nguồn cấu trúc. Thời điểm khả dụng là lúc worker thực sự quan sát được cấu trúc.
3. Worker chuyển bản sao dữ liệu đã xác minh sang bộ quan sát nền. Hàng đợi giữ thứ tự và tách I/O SQLite khỏi luồng MT5. Khi hàng đợi tràn hoặc quan sát quá cũ, chuỗi bị ngắt.
4. `ReactionEngine` đánh giá giá bid hoặc last đúng với chart mode. Điểm chạm chỉ được ghi khi có giá quan sát nằm trong vùng. Giá nhảy qua cả vùng được ghi là chưa chắc chắn.
5. Khi nến đóng, engine đối chiếu phản ứng với giá đóng và bằng chứng chiến lược nếu có. Journal lưu từng chuyển trạng thái. API phát snapshot hoặc delta qua SSE hiện có.
6. Chart dùng cùng trục giá và thời gian với nến. Khi đổi tài khoản, symbol, timeframe hoặc stream, dữ liệu cũ bị loại. Nếu mất delta, UI tải lại snapshot.

## Quy tắc nghiên cứu

| Phương pháp | Vùng | Phản ứng sớm |
| --- | --- | --- |
| Wyckoff | Hai cạnh của range từ các nến đóng trước đó, band bằng 0,15 trung vị biên độ hoặc một point nếu lớn hơn. Sweep đã đóng có thể tạo vùng chờ xác nhận. | Quan sát quét qua cạnh rồi phục hồi ra khỏi band. Tick activity tại sweep phải đạt 0,7 trung vị tick volume. Số liệu nến đang chạy là tạm tính. Với setup pending, kiểm tra cực trị và vượt mức xác nhận hơn 0,15 trung vị biên độ. |
| SMC | FVG và OB candidate lấy tọa độ từ event có cấu trúc. Swing và EQH/EQL tạo band thanh khoản. FVG nến đang chạy chỉ là bản xem trước. | FVG/OB dùng quy tắc nghiên cứu `experimental_zone_reaction` phiên bản 1.0. Sau chạm, giá phải rời cạnh thuận hướng hơn 0,15 trung vị biên độ. Vùng thanh khoản cần sweep và phục hồi. |
| Elliott | Pivot đã có đủ nến bên phải và impulse hợp lệ theo engine hiện tại. Band Fibonacci nghiên cứu dùng 0,382 và 0,618 từ hai neo của impulse. | Sau chạm band, giá phải rời cạnh thuận hướng hơn 0,15 trung vị biên độ. Origin là mức vô hiệu của projection. W1–W5 và A–B–C chỉ xuất hiện khi đã có cấu trúc xác nhận. |
| Hybrid | Giao vùng của ít nhất hai phương pháp khác nhau, chạy trên dữ liệu và tham số riêng của Hybrid. | Cần chạm vùng giao, hai phương pháp thành viên có phản ứng cùng hướng trong cửa sổ ba nến và không có phản ứng đối lập còn hiệu lực. Hai vùng SMC chỉ tính là một phương pháp. |

Các ngưỡng phản ứng và Fibonacci là quy tắc nghiên cứu có phiên bản. Chúng chưa được kiểm chứng về hiệu quả giao dịch. Tick volume là hoạt động feed broker, không thể suy ra dòng tiền tổ chức.

## Vòng đời và lưu trữ

WATCHING chờ giá, TESTING đã chạm, TRIGGERED là phản ứng sớm, CONFIRMED là phản ứng đạt điều kiện khi đóng nến. INVALIDATED, EXPIRED, SUPERSEDED và INTERRUPTED được lưu thành event mới. Zone bị SMC giảm hiệu lực sau khi chạm có lý do ZONE_MITIGATED. Xác nhận phản ứng và xác nhận chiến lược được hiển thị riêng. Chỉ liên kết ID tín hiệu khi bằng chứng setup và hướng trùng với tín hiệu đóng nến mới.

Journal SQLite nằm trong thư mục state hiện có, dùng `reactions.sqlite` cho demo và `reactions-real.sqlite` cho real. Chỉ ghi khi có chuyển trạng thái hoặc sự kiện bất định. Event có chỉ mục theo account, slot, symbol, timeframe và thứ tự. Dữ liệu event được giữ 90 ngày. Checkpoint còn mở khi khởi động lại được đánh dấu INTERRUPTED. Không tái phát alert cũ.

API đọc gồm `GET /api/demo/{slot}/reactions` và `GET /api/demo/{slot}/reactions/history?limit=50&cursor=0`. Cursor của trang tiếp theo nằm trong `next_cursor`. SSE dùng `reaction_update`. Không trả khóa tài khoản ra frontend.

## Replay và kiểm thử

Chạy tại thư mục dự án bằng PowerShell.

```powershell
$env:PYTHONPATH = "backend"
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
node --test frontend/tests/*.test.cjs
npm --prefix frontend run typecheck
npm --prefix frontend run build
.\.venv\Scripts\python.exe scripts/benchmark-reactions.py --ticks 1000
node scripts/benchmark-reaction-browser.mjs
node scripts/capture-reaction-fixtures.mjs
node scripts/acceptance-reaction-browser.mjs
```

Replay dùng CSV nến đóng và JSONL tick theo đúng thứ tự quan sát. Mỗi dòng tick cần `tick_msc`, `bar_open_msc`, `price`, `price_basis`. Có thể thêm `received_at_msc`, `verified`, `fresh` và `forming` chứa `tick_volume`. Nến phải có timestamp thời điểm mở. Khi thiếu tick, chế độ chỉ đọc nến đóng sẽ không dựng đường đi trong nến.

```powershell
.\.venv\Scripts\python.exe scripts/replay-reactions.py --bars bars.csv --ticks ticks.jsonl --slot smc --timeframe M15 --point 0.01
.\.venv\Scripts\python.exe scripts/replay-reactions.py --bars bars.csv --slot elliott --point 0.01
```

Kết quả đo bốn tiến trình và bộ nhớ nằm trong [reaction-benchmark.json](reaction-benchmark.json). Kết quả SSE và Chromium nằm trong [reaction-stream-benchmark.json](reaction-stream-benchmark.json). Lần đo SSE dùng 80 phản ứng tổng hợp trên cùng máy. Thời gian từ quan sát đến frame trình duyệt có p50 139 ms, p95 236 ms và tối đa 263 ms. Trang đo dùng requestAnimationFrame và nguồn fixture. Số này chưa bao gồm MT5, độ trễ broker hoặc render chart đầy đủ.

Nghiệm thu trên Windows đạt 148 kiểm thử backend, 12 kiểm thử frontend, typecheck và production build. Chromium cũng kiểm tra bốn chart production, marker, mở và đóng Insight, zoom, pan và Maximize bằng API dữ liệu tổng hợp. Hai script `acceptance-reaction-api.py` và `acceptance-reaction-browser.mjs` phục vụ kiểm tra này. Chúng dùng thư mục state tạm và cần cổng 8000 trống.


Ảnh chụp dùng dữ liệu tổng hợp và các component overlay, panel của dự án.

| Trạng thái | Ảnh |
| --- | --- |
| WATCHING | [Xem](images/reactions/watching.png) |
| TESTING | [Xem](images/reactions/testing.png) |
| TRIGGERED | [Xem](images/reactions/triggered.png) |
| CONFIRMED | [Xem](images/reactions/confirmed.png) |
| INVALIDATED | [Xem](images/reactions/invalidated.png) |
| EXPIRED | [Xem](images/reactions/expired.png) |
| SUPERSEDED | [Xem](images/reactions/superseded.png) |
| INTERRUPTED | [Xem](images/reactions/interrupted.png) |

## Các file triển khai

- `backend/app/strategy_zones.py` chứa schema, lập vùng và cấu trúc sóng.
- `backend/app/price_reaction.py` chứa state machine và quy tắc quan sát.
- `backend/app/reaction_store.py` chứa journal và checkpoint.
- `backend/app/reaction_adapter.py` nối worker với hàng đợi nền.
- `backend/app/reaction_api.py`, `main.py` và `quad_market.py` cung cấp snapshot, history và SSE.
- `backend/app/quad_worker.py` và `real_market_worker.py` chuyển dữ liệu đã xác minh vào observer.
- `backend/app/reaction_replay.py` và `scripts/replay-reactions.py` cung cấp replay.
- `frontend/app/reaction-types.ts`, `reaction-overlay.tsx`, `reaction-panel.tsx`, `quad-terminal.tsx` và `globals.css` cung cấp UI.
- `backend/tests/test_price_reaction.py`, `test_strategy_zones.py`, `test_reaction_integration.py` và `frontend/tests/reaction.test.cjs` kiểm tra quy tắc, phạm vi, replay và delta.
- `scripts/benchmark-reactions.py`, `benchmark-reaction-stream.py`, `benchmark-reaction-browser.mjs`, `reaction-fixtures.py` và `capture-reaction-fixtures.mjs` phục vụ đo tải và chụp ảnh fixture.

## Giới hạn xác minh

MT5 polling chỉ quan sát một phần tick. Khi nguồn giá, thời gian, phiên hoặc basis không xác minh được, observer ngừng phát phản ứng. Real read-only cần khoảng thời gian nến được xác minh, vì vậy D1 chưa có phản ứng intrabar khi không xác định được biên phiên. Các vùng cần cấu trúc hợp lệ mới xuất hiện, nên một slot có thể chưa có vùng. Nghiệm thu tick thật và độ trễ MT5 trên cả bốn terminal cần phiên broker đang hoạt động. Không có lệnh thật hoặc lệnh demo nào được gửi trong các bài kiểm thử này.
