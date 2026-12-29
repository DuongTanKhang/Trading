# Shadow và entry nghiên cứu V3.6

## Phạm vi

Checkout được đối chiếu với `3ebf917` trên nhánh `main`. Giữ baseline V3.1/V3.5, các phiên MT5 native, dữ liệu broker, lịch phiên, spread và bốn terminal độc lập. Các biến thể mới mang phiên bản `method-entry-research-1.0`, chỉ chạy Observe/Shadow. Chưa có bằng chứng lợi nhuận hoặc phê duyệt Demo Auto cho chúng.

## Lỗi và cách sửa

Ở baseline, Shadow có thể thay account bằng vốn ảo rồi gọi risk gate theo cờ `real=False`. Account ảo không có quyền giao dịch MT5 nên nhánh kiểm tra quyền trả `TRADING_DISABLED`. Đây là lỗi xác định được trong mã nguồn. Nhật ký cũ không chứng minh mọi lần không vào lệnh đều do lỗi này.

Risk gate nhận mục đích rõ ràng `SHADOW_SIMULATION`, `REPLAY_RESEARCH` hoặc `BROKER_DEMO_PREFLIGHT`. Shadow cần sổ vốn ảo riêng và vẫn kiểm tra dữ liệu, spread, chi phí, kích thước, margin ước tính, SL/TP, mức lỗ, drawdown, giới hạn ngày và điều kiện phiên. Broker Demo cần account Demo đã xác minh, quyền MT5 thực và sổ broker. Đường gửi lệnh vẫn kiểm tra lại account, phê duyệt, Arm/Start, lịch, đối soát, order_check và kiểm tra trước gửi. REAL vẫn chỉ đọc.

Shadow trả kết quả `SHADOW_OPENED`, `SHADOW_SKIPPED` hoặc `SHADOW_WAIT` kèm lý do. Nhật ký ghi fill mô phỏng, bid/ask, trượt giá giả định, volume, SL/TP, ID và rủi ro. Vị thế đang mở và setup trùng không tạo fill thứ hai. Khi khởi động lại, vị thế thiếu đường giá được đánh dấu INTERRUPTED và không tự tạo P&L. Sổ có dữ liệu đóng không đầy đủ có thể tiếp tục chặn tính vốn cho đến khi được đối soát.

Chính sách hiện tại ghi bỏ qua setup khi đã có vị thế cùng phiên bản hoặc đã đạt giới hạn entry ngày. Setup đã bị bỏ qua sẽ không được vào muộn khi vị thế kia đóng. Cách này tránh đuổi giá và giữ nguyên bằng chứng về lần bỏ qua.

Mục tiêu ngày dùng riêng Shadow/Demo. Latch được lưu theo ngày, phương pháp và phiên bản biến thể. KPI OFF không đòi bằng chứng mục tiêu mới nếu chưa có latch. KPI bật vẫn cần bằng chứng ngày và baseline phù hợp. Thay đổi mode không tự xóa latch.

Giới hạn lỗ ngày của sổ vốn mô phỏng hiện dùng mốc UTC của sổ vốn. Mục tiêu KPI dùng ngày giao dịch từ lịch phiên được xác minh. Hai mốc có thể khác nhau theo broker.

## Kiểm tra dữ liệu trên máy

Chạy lệnh chỉ đọc từ thư mục dự án

```powershell
.\.venv\Scripts\python.exe scripts\audit-shadow-funnel.py
```

Thêm `--real` để đọc kho REAL_READ_ONLY nếu có. Script mở SQLite ở chế độ chỉ đọc, không đọc mật khẩu và không in account key. `scope_ref` là mã băm của phạm vi account/server, kết hợp với slot và symbol để đối chiếu. Tham số `--data` cho phép chọn thư mục dữ liệu khác.

Ảnh chụp nhật ký ngày 28/12/2026 theo UTC+7, lúc kiểm tra trên Windows

| Slot | Cấu hình đang lưu | Bắt đầu phạm vi | Decision | WATCHING / TESTING / TRIGGERED | Candidate / plan / journey |
| --- | --- | --- | ---: | --- | --- |
| Wyckoff | XAUUSD, Shadow, Intraday, 10 MONEY | 09:08 | 159 | 124 / 11 / 0 | 0 / 0 / 0 |
| SMC | XAUUSD, Shadow, legacy, 20 MONEY | 00:00, dùng đầu ngày | 218 | 234 / 4 / 1 | 0 / 0 / 0 |
| Elliott | XAUUSD, Shadow, Intraday, 20 MONEY | 10:37 | 71 | 0 / 0 / 0 | 0 / 0 / 0 |
| Hybrid | XAUUSD, Shadow, Intraday, 20 MONEY | 10:37 | 112 | 404 / 16 / 3 | 0 / 0 / 0 |

Các số là chuyển trạng thái đã lưu tại thời điểm đọc, có thể tăng khi worker tiếp tục chạy. Lịch sử reaction cũ không gắn đầy đủ revision, số WATCHING không đồng nghĩa số setup duy nhất. SMC không có bản ghi bắt đầu Shadow trong ngày nên dùng mốc 00:00. Không thể tách chính xác từng revision hay đếm toàn bộ nến đã quét từ nhật ký cũ. Cả bốn status báo CONNECTED_DEMO, LIVE và time VERIFIED ở lúc đọc. Hồ sơ rủi ro đã gắn, KPI OFF, lịch STRICT_DATED báo UNSUPPORTED_PROVIDER. Spread của SMC báo SPREAD_LIMIT, ba slot còn lại READY.

Lý do lưu nhiều nhất là WAIT_ZONE_REACTION ở Wyckoff, SMC và Hybrid, còn Elliott là WAIT_SETUP_REACTION. Có nhiều INTERRUPTED và một số TRIGGERED nhưng chưa có candidate/plan/journey trong phạm vi đọc. Vì vậy chưa thể kết luận TRADING_DISABLED là nguyên nhân của buổi sáng. Lỗi vốn ảo được xác nhận bằng đường mã và kiểm thử hồi quy riêng.

## Entry Funnel

Mở **Bot Journal → Entry Funnel** tại từng terminal. Chọn ngày UTC+7, phong cách, biến thể và phiên để xem chuyển trạng thái, lý do phổ biến, timeframe, setup và candidate. Nhật ký mới phân biệt nến được quan sát, vòng đời vùng, chờ xác nhận, từ chối bối cảnh, candidate, plan, risk và kết quả Shadow. Các sự kiện được khử trùng theo ID chuyển trạng thái. Dữ liệu trước V3.6 không được suy diễn thành lịch sử đầy đủ.

## Biến thể nghiên cứu

Chọn Trading Style và **Entry nghiên cứu** trong Bot Control, sau đó chọn Shadow và Save / Apply. Baseline vẫn là mặc định. Không cần Arm/Start cho Shadow. Cấu hình phải có hồ sơ rủi ro, dữ liệu, chi phí và phiên phù hợp. Chuyển sang biến thể nghiên cứu sẽ đưa mode về Observe để tránh kích hoạt ngoài ý muốn.

| Phương pháp | Quy tắc và giới hạn |
| --- | --- |
| Wyckoff | `WYCKOFF_SPRING_TEST` dùng range 20 nến trước sweep, test, SOS/SOW và retest LPS/LPSY. `WYCKOFF_RANGE_CONTINUATION` dùng breakout và retest, không đòi Spring. Tick volume chỉ là proxy, so với median 20 nến và độ rộng/close. Phân loại tái tích lũy/phân phối là giả thuyết. Chưa triển khai P&F. |
| SMC | `SMC_SWEEP_MSS_FVG_RETEST` dùng swing đã xác nhận, sweep, displacement/MSS và FVG ba nến đã đóng. `SMC_OB_RETEST` dùng nến đối hướng trước displacement làm ứng viên OB. Vùng ghi CREATED, ACTIVE, TOUCHED, REACTION_CONFIRMED, MITIGATED, EXPIRED hoặc INVALIDATED. Lần chạm đầu cho tối đa hai nến để xác nhận, đóng xuyên biên xa làm mất hiệu lực. OHLC không cho biết lệnh của tổ chức. |
| Elliott | `EW_IMPULSE_CORRECTION_CONTINUATION` giữ sáu anchor impulse strict và ABC, nghiên cứu hồi 38,2–78,6%. `EW_CORRECTION_COMPLETION` xem riêng zigzag/flat candidate. Pivot cần hai nến bên phải. Không hỗ trợ mọi degree, diagonal hay truncated fifth. Hướng correction có thể ngược hướng entry continuation. |
| Hybrid | `HYBRID_STRICT_ZONE_OVERLAP` cần hai phương pháp khác nhau cùng hướng và vùng giao nhau. `HYBRID_TEMPORAL_CONFLUENCE` cho phép vùng không giao trong cửa sổ hai nến setup, vẫn loại opposition còn hiệu lực. WAIT là trung lập. Phiếu dùng chung giá nên không phải xác suất thắng. |

Mỗi setup có ID theo anchor và giới hạn tuổi. Tuổi setup nghiên cứu lần lượt 8/6 nến cho Wyckoff, 8/6 cho SMC, 10/8 cho Elliott và 8 cho Hybrid. Cửa sổ entry là 2 nến đóng, riêng OB là 1 nến. Với M5, hai nến là 10 phút tính từ close, luôn bị giới hạn bởi expiry của setup và phiên. Đây là tham số giả thuyết, chưa tối ưu. Scalping dùng M15/M5 để tìm setup và M1/M3/M5 để xác nhận. Nến đang hình thành không được coi là xác nhận. Mức SL dựa vào invalidation cấu trúc, TP cần mức đã biết và đúng hướng.

Giá entry nghiên cứu được phép cách biên vùng tối đa một bề rộng vùng. Giá đi xa hơn trả MISSED_ENTRY. Ngưỡng này là giả thuyết cần kiểm chứng bằng replay.

Nguồn tham khảo khái niệm

- [Wyckoff Analytics](https://www.wyckoffanalytics.com/wyckoff-method/)
- ICT [bài 1](https://www.youtube.com/watch?v=Bkt8B3kLATQ) và [bài 2](https://www.youtube.com/watch?v=nQfHZ2DEJ8c)
- Elliott Wave International [Impulse](https://www.elliottwave.com/waveopedia/impulse/), [Flats](https://www.elliottwave.com/waveopedia/flats/) và [Alternation](https://www.elliottwave.com/waveopedia/alternation/)

Các ngưỡng và cách chuyển thành điều kiện trong mã là giả thuyết kỹ thuật của dự án. Chúng không đại diện cho toàn bộ phương pháp. Nguồn video được liên kết để tham khảo, chưa đối chiếu transcript đầy đủ.

## Replay và đánh giá

Trong **Compare Styles → Replay chiến lược**, dùng gói JSON dữ liệu Bid, quote Bid/Ask có thời điểm nhận, thông số, chi phí và lịch phiên đã khai báo. Bật so sánh biến thể để chạy 36 cohort độc lập, gồm 12 baseline và 24 biến thể trên cùng dữ liệu. API hiện có `/api/research/styles/replay` nhận thêm `compare_entry_variants`. Xem định dạng gói trong [Multi Style Trading](MULTI_STYLE_TRADING.md).

Replay dùng nến đã đóng và quote quan sát theo thứ tự thời gian. Quote cũ hoặc thiếu dữ liệu phiên không tạo fill. OHLC không xác định được thứ tự chạm SL/TP. Chỉ tính đường đi có quote quan sát, không suy diễn fill trong khoảng trống. Kết quả gồm số mẫu, expectancy net theo R, drawdown, MAE/MFE quan sát, thời gian giữ và stress chi phí. Những chỉ số không có đủ dữ liệu giữ trạng thái chưa biết. Dùng phân chia thời gian, holdout và walk-forward hiện có trước khi đánh giá thay đổi. Không dùng kết quả toàn lịch sử làm bằng chứng ngoài mẫu.

Replay ghi độ phủ quote, tỷ lệ chi phí trên mục tiêu và đánh dấu PATH_UNVERIFIED khi có khoảng trống trong đường giá. Sau một đường giá chưa xác minh, sổ replay không mở thêm vị thế. Mô hình tính toán dùng thông số tuyến tính và chi phí do gói nghiên cứu cung cấp. Kết quả cần đối chiếu với thông số broker trước khi diễn giải.

Learning giữ bằng chứng theo phiên bản và chi phí. Không tự sửa rule sau một SL, không tăng risk và không tự duyệt. Biến thể nghiên cứu bị chặn ở đường Demo Auto. Kiểm thử dùng dữ liệu tổng hợp có nhãn TEST/RESEARCH, không dùng làm lịch broker hoặc dữ liệu giao dịch thực.

## Kiểm thử

Chạy từ thư mục dự án

```powershell
Push-Location backend
..\.venv\Scripts\python.exe -m pytest tests -q
Pop-Location
Push-Location frontend
npm.cmd test
npm.cmd run typecheck
npm.cmd run build
Pop-Location
docker compose -f compose.yaml build api web
```

Kiểm thử Shadow đi qua runtime với account ảo không có trade flags và spy xác nhận không gọi execute, order_check hoặc order_send. Các kiểm thử riêng kiểm tra Demo thiếu quyền bị chặn, ledger ảo bị từ chối ở executor, lifecycle, pivot, dữ liệu trễ và phạm vi phiên bản. Docker build chỉ tạo image nghiên cứu, không khởi động hay giao dịch.

Kết quả kiểm tra tại checkout này

- Backend 324 passed và 14 subtests passed. Có một cảnh báo deprecation từ Starlette/httpx.
- Frontend 21 tests passed, typecheck và production build thành công.
- Docker build API và Web thành công. Cú pháp các script PowerShell launcher hợp lệ, bộ kiểm thử launcher nằm trong bộ backend.
- Chưa chạy lại runtime MT5 bằng mã mới hoặc xác nhận một giao dịch thị trường thực tế.

## Tệp thay đổi

- Runtime và guards trong `backend/app` gồm `autonomous_bot.py`, `position_sizing.py`, `real_research.py`, `demo_worker.py`, `shadow_execution.py`, `execution_diagnostics.py`, `daily_target.py` và `strategy_versions.py`.
- Nghiên cứu và replay gồm `method_entries.py`, `method_runtime.py`, `candidate_policy.py`, `exit_planner.py`, `mtf_market.py`, `learning_engine.py`, `style_replay.py` và `style_research.py`.
- Nhật ký và API gồm `entry_funnel.py`, `bot_api.py` và `bot_store.py`.
- Giao diện gồm `bot-control-panel.tsx`, `bot-status.tsx`, `bot-types.ts` và `style-replay.tsx` trong `frontend/app`.
- Kiểm thử trong `backend/tests` gồm `test_method_entry_v36.py`, `test_autonomous_bot.py`, `test_autonomous_v2.py`, `test_broker_aware_v32.py`, `test_multi_style.py` và `test_scalp_v31.py`.
- Tài liệu và kiểm tra chỉ đọc gồm `README.md`, tài liệu này và `scripts/audit-shadow-funnel.py`.
