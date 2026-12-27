# Trading Studio V2

V2 là luồng nghiên cứu tự động cho bốn slot Wyckoff, SMC, Elliott và Hybrid. Khung phân tích độc lập với khung đang xem trên chart. Đây là các quy tắc nghiên cứu có phiên bản, chưa có bằng chứng đảm bảo lợi nhuận.

## Sử dụng

1. Mở Trading Studio bằng launcher Windows hiện có. Chọn account và symbol đúng broker.
2. Trong **Bot Control**, nếu đang dùng cấu hình cũ, chọn **Chuẩn bị V2 · Observe**, sau đó lưu. Cấu hình cũ chỉ thay đổi khi lưu.
3. Trong **Risk**, nhập ngân sách theo tiền tài khoản hoặc phần trăm equity. Bấm **Kiểm tra nguồn dữ liệu / instrument** để yêu cầu worker kiểm tra lại. Kiểm tra lý do nếu dữ liệu bị chặn.
4. Với DEMO, xem các giới hạn đề xuất rồi xác nhận **Xác nhận giới hạn rủi ro**. Việc này không bật bot. Khi binding và dữ liệu đủ, lưu chế độ SHADOW. Xem Entry Scanner, Risk, Bot Journal và Learning.
5. Learning thu thập kết quả mô phỏng, đề xuất challenger và đánh giá trên các nhóm theo thời gian. Có thể duyệt phiên bản đạt đánh giá, lưu DEMO_AUTO và thao tác Arm Demo, Start riêng biệt. Với tài khoản DEMO đã xác minh, có thể chọn **DEMO trực tiếp** cho `mtf-entry-2.0` trong Bot Control, lưu và nhập `DIRECT DEMO`. Lựa chọn này bỏ Shadow và yêu cầu duyệt Learning cho phiên bản đó. Arm Demo và Start vẫn cần thao tác riêng.
6. REAL_READ_ONLY chỉ cung cấp dữ liệu và shadow. Có thể nhập vốn ảo theo đơn vị tiền tài khoản trong Risk. Lưu cấu hình mới tạo sổ vốn ảo riêng. Không có đường gửi lệnh thật.

Pause, Kill, đổi cấu hình, đổi tài khoản và khởi động lại đều không tự cấp lại quyền thực thi. Các vị thế đã tồn tại trên MT5 được giữ nguyên. Lối Start Demo Strategy cũ và cờ `--arm-demo` ngừng cấp quyền mở lệnh. DEMO trực tiếp vẫn kiểm tra tài khoản demo, dữ liệu, cấu trúc entry, vị thế và giới hạn rủi ro. REAL luôn chỉ đọc.

## Xác minh thời gian

Kết nối account, tick quan sát được và thời gian đã xác minh là các trạng thái riêng. Worker kiểm tra tuổi tick, thứ tự nến, biên khung, native MT5 và đồng hồ SNTP. Các mẫu native phải khớp account, server, đường dẫn portable, build và symbol. Phải có nhiều mẫu mới trải ít nhất 5 giây và đồng hồ máy chủ tiến triển tương ứng với UTC. D1 và khoảng nghỉ phiên chưa có lịch xác minh vẫn bị chặn.

Nếu timestamp SDK dùng tọa độ giờ máy chủ, worker chỉ áp dụng độ lệch đo từ `TimeTradeServer() - TimeGMT()` sau khi các mẫu độc lập ổn định và tick, nến native khớp SDK. Timestamp UTC đã hợp lệ không được dịch thêm. Tick còn ở tương lai vẫn bị chặn, với thời gian chờ tối đa ba giây để kiểm tra lại. Khi độ lệch thay đổi, bằng chứng phải được thu thập lại. Lịch sử nến được chiếu theo độ lệch hiện tại, nên thời gian UTC của nến trước thay đổi giờ máy chủ có thể khác. Các điều kiện kiểm tra phiên và giá vẫn được giữ nguyên.

Để cung cấp bằng chứng native, trong từng terminal portable, mở **File → Open Data Folder**, đặt [TradingStudioTimeEvidence.mq5](../mt5/TradingStudioTimeEvidence.mq5) hoặc bản đã biên dịch [TradingStudioTimeEvidence.ex5](../mt5/TradingStudioTimeEvidence.ex5) vào `MQL5/Indicators`, rồi gắn indicator vào một chart. Nếu dùng mã nguồn, biên dịch bằng MetaEditor trước. Indicator đọc symbol mà worker yêu cầu và ghi bằng chứng vào `MQL5/Files`. Indicator không chứa hàm giao dịch. Không cần bật Algo Trading cho indicator. Nếu SNTP, tick hoặc indicator không sẵn có, luồng phụ thuộc thời gian vẫn bị chặn. MetaEditor đã biên dịch với 0 lỗi và 0 cảnh báo. Chưa gắn indicator hoặc nghiệm thu trên broker live trong đợt này.

## Broker, chi phí và sizing

Worker đọc thông số chính xác của symbol, kiểm tra tiền tệ, tick, contract, volume, stop, chế độ giao dịch, loại lệnh và fill. Fingerprint gắn với account, server, symbol và thông số. Đổi thông số làm mất hiệu lực binding cũ. Giới hạn đề xuất là giới hạn chính sách, cần xác nhận trước khi dùng demo.

Chi phí lấy từ các vòng giao dịch hoàn chỉnh và fill đã quan sát trong cùng phạm vi thông số. Commission và fee tính cả hai phía theo volume, swap phụ thuộc chế độ broker và bằng chứng qua đêm. Spread hiển thị từ bid/ask quan sát, gồm p50 và p95. Giá trị phí bằng 0 chưa được chứng minh sẽ không tự coi là miễn phí. Nếu chưa đủ bằng chứng, profile bị chặn.

Với tài khoản DEMO đã xác minh, có thể chọn **Risk → Dùng chi phí giả định · chỉ DEMO** và nhập `DEMO SPREAD ONLY`. Chế độ này dùng spread Bid/Ask quan sát được, giả định commission, fee, swap và slippage bằng 0. Kết quả và sizing có thể lạc quan, đặc biệt khi giữ qua đêm. Giả định được gắn với account và symbol, có thể tắt, và không được áp dụng cho REAL. Bằng chứng phí đã xác minh được ưu tiên khi có. Arm/Start, giới hạn rủi ro và duyệt phiên bản vẫn hoạt động riêng.

Khi có bảng phí broker được người vận hành kiểm tra, có thể nhập bản đã duyệt bằng `scripts/import-broker-cost-schedule.py`. Dùng `cost_scope` và `fingerprint` trong phần chi tiết Risk. JSON cần các trường `cost_scope`, `fingerprint`, `currency`, `source_ref` (HTTPS), `valid_until_msc`, `commission_per_lot`, `fee_per_lot`, `swap_reserve_per_lot`, `slippage_ticks`. Các giá trị tiền tính theo tiền tài khoản cho một vòng trên một lot. Slippage là dự phòng nghiên cứu do người vận hành duyệt cùng nguồn, không phải cam kết của broker. Lệnh nhập yêu cầu `--confirm "APPROVE BROKER SCHEDULE"`. Không đưa thông tin đăng nhập vào tệp.

Sizing dùng ngân sách người dùng và trần rủi ro, drawdown, giới hạn ngày, margin, spread, grid lot và dự phòng chi phí. `order_calc_profit` và `order_calc_margin` cung cấp ước tính theo đơn vị tài khoản. Lot tối thiểu vượt ngân sách sẽ bị chặn. SL/TP và lot được kiểm tra lại trước đường thực thi demo.

## Luồng dữ liệu và quy tắc

MT5 worker xác minh session → tick và nến → kiểm tra thời gian, profile và chi phí → cache nến đóng → bối cảnh H4/H1 → setup H1/M30/M15 → phản ứng tại vùng → entry M1/M3/M5 → kế hoạch cấu trúc → sizing → Shadow hoặc cổng demo đã Arm/Start → nhật ký và review.

Mỗi setup timeframe có engine và vòng đời riêng. Phân tích nến đóng được cache theo account, symbol, stream và revision. Context đối lập chặn candidate. Chọn theo xác nhận setup, thời điểm entry và thứ tự khung cố định. Không xếp hạng theo lot hay lợi nhuận dự kiến.

* Wyckoff dùng range và sự kiện Spring/UT, SOS/SOW từ engine hiện có. V2 yêu cầu phase đã xác nhận cho entry.
* SMC dùng vùng FVG/OB đã xác nhận, phản ứng, displacement và break cấu trúc khung nhỏ.
* Elliott dùng pivot đã xác nhận và các anchor của impulse; projection là diễn giải nghiên cứu.
* Hybrid yêu cầu vùng giao nhau của ít nhất hai phương pháp cùng hướng.

SL lấy mức vô hiệu cấu trúc và có thể dùng pivot khung entry đã xác nhận. TP lấy biên range, liquidity/swing đối diện hoặc cực trị impulse đã biết. Thiếu mục tiêu cấu trúc thì chờ. Phiên bản cũ giữ chính sách R cũ khi được chọn rõ ràng.

Shadow dùng quote quan sát và dự phòng trượt giá. Khoảng mất dữ liệu làm kết quả không hoàn chỉnh. Learning dùng các cặp setup cùng cohort, phân chia theo thời gian, replay và kiểm tra walk-forward. Kết quả chỉ đề xuất, việc duyệt và kích hoạt luôn riêng biệt. Sổ REAL ảo tách khỏi equity thật và chặn khi thiếu kết quả mô phỏng.

## Kiểm thử và giới hạn

Đã chạy trên Windows với 181/181 kiểm thử backend, 15/15 kiểm thử frontend, typecheck và production build đạt. Kiểm tra trình duyệt bao gồm bốn workspace, ma trận, Risk, chart, Insight và chuyển account giả lập. Không gửi lệnh demo hoặc real. Xem [benchmark](benchmark-bot-v2.json) và ảnh giao diện fixture [Entry](images/bot-lab-v2/entry-scanner.png), [Bot Control](images/bot-lab-v2/bot-control.png), [Risk](images/bot-lab-v2/risk.png), [Journal](images/bot-lab-v2/journal.png), [Learning](images/bot-lab-v2/learning.png). Benchmark đo bốn process ở chế độ Observe với dữ liệu tổng hợp, 30 vòng mỗi process. P95 đo được khoảng 22–49 ms, không có bản ghi bị rơi.

Chưa xác minh được execution demo tại broker, tính đúng của indicator sau khi biên dịch, tính sẵn có của SNTP trên mạng người dùng hoặc bảng phí thực tế của từng broker. Không dùng kết quả fixture làm bằng chứng feed live. Các trạng thái thiếu bằng chứng vẫn chặn thực thi.

## Báo cáo thay đổi

Hai nguyên nhân chặn ban đầu là kết nối tài khoản chưa cung cấp bằng chứng thời gian độc lập, và profile của tài khoản mới được xóa xác minh nhưng nút kiểm tra lại đòi binding đã tồn tại. V2 giữ việc vô hiệu hóa khi đổi account, cho phép kiểm tra metadata trước khi có binding và yêu cầu bằng chứng mới đúng phạm vi.

Các tệp chính theo chức năng

* Thời gian và feed — `backend/app/time_basis_verification.py`, `clock_reference.py`, `quad_worker.py`, `real_market_worker.py`, `quad_market.py`, `demo_state.py`, `main.py`, `demo_worker.py`, `mt5/TradingStudioTimeEvidence.mq5` và `.ex5`.
* Profile và chi phí — `backend/app/instrument_profile.py`, `auto_cost_model.py`, `research_evidence.py`, `position_sizing.py`, `scripts/import-broker-cost-schedule.py`.
* Phân tích và kế hoạch — `backend/app/auto_mtf.py`, `candidate_policy.py`, `entry_engine.py`, `strategy_zones.py`, `exit_planner.py`, `trade_plan.py`, `autonomous_bot.py`.
* Trạng thái, phiên bản và nghiên cứu — `backend/app/bot_store.py`, `bot_api.py`, `strategy_versions.py`, `shadow_execution.py`, `real_research.py`, `learning_scheduler.py`.
* Giao diện — `frontend/app/bot-control-panel.tsx`, `bot-types.ts`, `risk-calculator.tsx`, `entry-workspace.tsx`, `command-center.tsx`, `quad-terminal.tsx`.
* Kiểm thử và đo đạc — `backend/tests/test_autonomous_v2.py`, `test_autonomous_bot.py`, `test_quad.py`, `test_real_market.py`, `test_windows_runtime.py`, `scripts/acceptance-bot-lab-api.py`, `acceptance-bot-lab-browser.mjs`, `benchmark-bot-lab.py`, `docs/benchmark-bot-v2.json` và `docs/images/bot-lab-v2/`.

Các thay đổi quản lý account có sẵn trong workspace được giữ lại, gồm `account_manager.py`, `account_routes.py`, `account-manager.tsx`, `scripts/account_switch.py` và kiểm thử liên quan. Dữ liệu và cấu hình đang dùng không bị thay thế.

Sizing kiểm thử sử dụng grid và ước tính giả lập có kiểm soát. Với ngân sách 2,75 đơn vị, bước 0,01 lot và hàm lỗ giả lập 100 đơn vị/lot, kết quả là 0,02 lot, lỗ dự kiến 2 đơn vị. Ngân sách 0,01 bị chặn vì lot tối thiểu vượt ngân sách. Có kiểm tra thiếu margin và chi phí. Kết quả này chưa xác nhận số lot tại broker thật. Benchmark ghi thời gian xử lý, CPU và bộ nhớ của bốn process với dữ liệu tổng hợp.

Phiên Trading Studio đang chạy được giữ nguyên, chưa khởi động lại bằng mã mới. Sau khi kiểm tra trạng thái bot và vị thế, có thể dùng launcher Windows để dừng và mở lại Studio. Việc nghiệm thu broker cần indicator trong đúng terminal, tick đang hoạt động và bảng phí hoặc lịch sử đủ bằng chứng.

## Tài liệu tham khảo

* [MT5 Python Integration](https://www.mql5.com/en/docs/python_metatrader5)
* [Nến từ vị trí](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py) và [nến theo khoảng thời gian](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py)
* [Thông số symbol](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfo_py), [tick](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfotick_py) và [lịch sử tick](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py)
* [Tính lợi nhuận](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py), [kiểm tra lệnh](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py)
* [Deal history](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py), [quyền đăng nhập](https://www.metatrader5.com/en/terminal/help/startworking/authorization)
* [Probability of Backtest Overfitting](https://escholarship.org/uc/item/4w1110bb)
