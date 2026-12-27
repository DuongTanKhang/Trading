# Trading Studio V3 · Nghiên cứu đa phong cách

Bốn terminal Wyckoff, SMC, Elliott và Hybrid giữ nguyên. Mỗi terminal chọn Scalping, Intraday hoặc Swing. Mode, style, phiên bản chiến lược và chính sách quản trị được lưu riêng. Cấu hình cũ vẫn đọc được. Chọn style V3 là một lần chuyển cấu hình có chủ ý.

## Cơ sở thiết kế

- IG và Fidelity mô tả thời gian nắm giữ và mục tiêu chuyển động khác nhau giữa các phong cách. Investor.gov lưu ý chi phí và đòn bẩy có thể làm tăng tổn thất. Các khung và thời hạn dưới đây là giả thuyết riêng của Studio.
- Wyckoff Analytics trình bày range, cung cầu và quan hệ effort/result. Engine dùng biên range, sweep/recovery và hoạt động tick tương đối làm điều kiện có thể kiểm tra.
- Tài liệu ICT được tham khảo ở mức khái niệm liquidity và market structure. Studio yêu cầu bằng chứng nến đóng cho FVG, displacement và thay đổi cấu trúc. Hai video được liên kết bên dưới, bản ghi đầy đủ chưa được xác minh.
- Elliott Wave International mô tả extension và các giới hạn của cách đếm sóng. Engine chỉ dùng impulse chuẩn với pivot đã xác nhận. Những cấu trúc phức tạp chưa đủ quy tắc sẽ chờ.
- BIS khảo sát nhiều kênh thực thi trên thị trường FX. Tick volume của một broker không đại diện cho toàn thị trường. Tín hiệu không xác nhận danh tính bên đặt lệnh.
- MQL5 phân biệt phiên báo giá và phiên giao dịch, có thể có nhiều đoạn trong ngày. Lịch tuần chưa chứng minh ngày nghỉ hoặc biên nến D1/W1. Các hàm tính profit, margin và kiểm tra lệnh chỉ cung cấp ước tính hoặc kiểm tra tại thời điểm gọi.
- Bailey và cộng sự đề xuất CSCV/PBO để khảo sát rủi ro chọn biến thể quá khớp. Studio chỉ tính trên các chuỗi block được căn chỉnh của các biến thể có thể so sánh.

## Chính sách thử nghiệm

| Style | Context | Setup | Entry theo thứ tự ưu tiên | Quản trị | Giới hạn giữ |
|---|---|---|---|---|---|
| SCALPING | H1, M30, M15 | M15, M5 | M1, M3, M5 | M1, M3, M5 | 30 phút |
| INTRADAY | H4, H1 | H1, M30, M15 | M5, M3, M1 | M5, M15, M30 | 12 giờ hoặc trước cutoff |
| SWING | W1, D1, H4 | H4, H1 | M30, M15, M5 | H1, H4, D1 | 14 ngày |

Phiên bản `multi-style-3.0`, `scalp-lab-1.0`, `intraday-lab-1.0`, `swing-lab-1.0` và `position-management-1.0` là giả thuyết nghiên cứu. Thời gian giữ là trần, không phải dự báo tối ưu. Chọn timeframe biểu đồ không thay đổi bot. Nến đang hình thành chỉ dùng quan sát giá. Cấu trúc sử dụng nến đã đóng và thời điểm dữ liệu có sẵn.

Tuổi tối đa từ reaction đến entry thử nghiệm lần lượt là 3 phút, 30 phút và 6 giờ. Scalping cần ít nhất 20 quote quan sát trong đoạn phiên hiện tại. Spread vượt 1,5 lần P95 của cửa sổ 15 phút sẽ bị bỏ qua. Dữ liệu runtime được lấy mẫu khi worker đọc, chưa phải toàn bộ tick của broker.

Wyckoff nghiên cứu biên range, sweep/recovery, hoạt động tick tương đối và bằng chứng SOS/SOW theo độ lớn cấu trúc. Tick volume chỉ phản ánh dữ liệu broker. SMC dùng FVG/OB có displacement và cấu trúc, phân biệt sweep với mức thanh khoản. Elliott dùng pivot đã xác nhận, impulse chuẩn và vùng hồi của impulse. Diagonal và các biến thể phức tạp chưa có bộ quy tắc riêng. Hybrid yêu cầu ít nhất hai phương pháp đồng hướng, có vùng giao nhau và không có phiếu đối nghịch. Phiếu có thể dùng chung dữ liệu nên không phải xác suất độc lập. Thiếu bằng chứng thì WAIT.

## Lịch phiên và thời gian

Worker đọc lịch có ngày cụ thể tại `backend/data/demo/broker-calendars.json` hoặc thư mục `STUDIO_STATE_DIR`. Không suy diễn phiên nghỉ, DST hay ngày lễ từ lịch tuần. Lịch phải do người vận hành đối chiếu với nguồn broker và ghi thời điểm biết dữ liệu. Schema là một mảng các bản ghi

- `account_key`, `symbol`, `verified: true`, `source` là URL HTTPS của nguồn broker.
- `known_at_msc`, `coverage_start_msc`, `coverage_end_msc` là Unix milliseconds UTC.
- `sessions` gồm `trading_day`, `start_msc`, `end_msc`. Có thể có nhiều đoạn trong một ngày, kể cả qua nửa đêm.
- `native_bars` gồm `timeframe` là D1 hoặc W1, `open_msc`, `close_msc`. Cần đủ ít nhất 60 nến native đã xác minh cho mỗi khung sử dụng.

Định danh account là hash của server/login trong worker. Có thể lấy từ trạng thái nghiên cứu nội bộ đã xác minh. Không đưa file lịch chứa định danh tài khoản lên Git. Mỗi bản ghi xác nhận toàn bộ khoảng coverage, gồm cả những ngày nghỉ. Giờ native phải khớp tọa độ UTC đã chuẩn hóa của worker. Dữ liệu lịch được nhập sau thời điểm nghiên cứu không được dùng như thể đã biết trước trong replay. Lịch đã hết hạn hoặc thiếu sẽ chặn kế hoạch mới. Với intraday/scalping, cutoff dự kiến trước cuối ngày giao dịch 60 giây. Không bảo đảm đóng được khi mất kết nối hoặc thị trường đóng.

Sau khi kiểm tra nguồn và nội dung, có thể nhập bản lịch bằng PowerShell

```powershell
.\.venv\Scripts\python.exe scripts\import-broker-calendar.py .\my-reviewed-calendar.json --confirm "APPROVE DATED CALENDAR"
```

Script sao lưu file cũ và giữ các account/symbol khác. Thời gian MQL5 hiện có vẫn phải được xác minh theo [hướng dẫn V2](AUTONOMOUS_TRADING_STUDIO_V2.md). Lịch tuần từ SymbolInfoSessionTrade/Quote không tự chứng minh được ngày nghỉ và biên D1/W1 lịch sử.

## Chi phí và bảo vệ

Sizing dùng ngân sách tiền hoặc % equity, trần rủi ro tài khoản, hạn mức ngày, margin và bước lot broker. Volume làm tròn xuống. Minimum lot vượt ngân sách sẽ SKIP. Kiểm tra spread và chi phí theo lợi nhuận mục tiêu, giá đã đi quá entry, stop/freeze và quote mới. SL/TP có thể khớp khác giá dự kiến khi gap. Swing cần bằng chứng phí qua đêm, lịch triple swap và dự phòng gap cho tối thiểu 14 ngày. Chi phí swap trong hồ sơ broker phải bao phủ cả chân trời này.

Lịch phí được đối chiếu qua `scripts/import-broker-cost-schedule.py`. Trường tùy chọn `overnight_evidence` gồm `source_ref` HTTPS, `horizon_days` ít nhất 14, `triple_swap_day` từ 0 đến 6 hoặc `DISABLED`, và `gap_reserve_per_lot` bằng tiền tài khoản. `swap_reserve_per_lot` phải là dự phòng cho toàn bộ thời gian giữ, đã tính triple swap. Bằng chứng hết hạn sẽ chặn Swing. DEMO_SPREAD_ONLY tách riêng khỏi VERIFIED_COSTS và không đủ cho Swing.

PositionIntent lấy giờ khớp thực tế. Quản trị mặc định giữ SL/TP broker, xét thời hạn, cutoff và invalidation từ nến đóng. Trailing, break-even và partial được so sánh như các challenger nghiên cứu riêng. Break-even tính chi phí và P&L đã thực hiện, theo tick grid. Partial cần target cấu trúc và volume hợp lệ. Không tự bật challenger cho DEMO. Khi chạy DEMO, adapter kiểm tra account, terminal, magic, position identifier, deal và volume. Intent quản trị được lưu trước khi gửi. Timeout đòi hỏi đối soát. Pause/Kill dừng quản trị chủ động và lệnh mới, giữ SL/TP trên broker. Sau restart không tự arm hoặc tiếp tục quản trị. Nếu đang có vị thế, cần xử lý trong MT5 hoặc theo dõi SL/TP broker. REAL_READ_ONLY không có đường gửi, sửa hoặc đóng lệnh.

## Sử dụng trên Windows

1. Khởi động bằng `Start Trading Studio.cmd` theo [README](../README.md).
2. Chọn terminal và **Bot Control → Trading Style**. Lưu cấu hình ở Observe.
3. Trong **Risk**, chọn tiền tài khoản hoặc % equity và nhập ngân sách mỗi giao dịch. Kiểm tra trạng thái nguồn, lịch và chi phí. Lưu.
4. Chọn **Shadow**, lưu. **Compare Styles** có tùy chọn bật ba sổ vốn ảo riêng trên cùng symbol. So sánh không kích hoạt lệnh broker.
5. **Learning → Đánh giá phong cách đã lưu**. Cần tối thiểu 150 kết quả Shadow đầy đủ cùng binding, replay, phân đoạn thời gian, purge/embargo và kiểm tra stress. Duyệt thủ công khi READY_FOR_REVIEW. Chỉ số stress cộng chi phí là độ nhạy theo R, chưa phải mô phỏng khớp lệnh thực.
6. Với DEMO đã xác minh, có thể chọn **DEMO_AUTO** và bật **DEMO trực tiếp**. Nhập `DIRECT DEMO` khi lưu. Chế độ này bỏ bước phê duyệt Learning, vẫn kiểm tra tài khoản, lịch, spread, chi phí và risk. Nếu không bật, cần duyệt phong cách trong Learning trước. Sau khi lưu, chọn **Arm Demo**, nhập `ARM DEMO`, rồi **Start**. Không có tự kích hoạt.
7. **Learning** tự ghi nhận lệnh DEMO của bot sau khi đối soát, hiển thị kết quả theo phong cách, phiên bản và nguồn chi phí. Các dấu hiệu lặp lại là gợi ý xem xét. Đường giá quan sát có thể thiếu. Learning không tự đổi quy tắc hoặc giới hạn risk. Đổi style/version/account khi còn vị thế bị khóa. Rollback trong Learning trở về Observe.

Cấu hình giới hạn hiện có và bước xác nhận giới hạn rủi ro vẫn được áp dụng. Nếu thiếu lịch, phí, lịch sử hoặc điều kiện entry thì bot chờ. Mở Entry Scanner để xem điều kiện và bằng chứng.

## Replay 12 tổ hợp

API `POST /api/research/styles/replay` nhận gói JSON. Có thể chọn file trong **Compare Styles → Backtest 12 tổ hợp**. Dùng dataset CSV đã nhập trong Studio, mỗi khung một ID. Không dùng nến synthetic để kết luận về thị trường. Gói gồm

- `datasets` ánh xạ M1/M3/M5/M15/M30/H1/H4/D1/W1 sang ID dataset cùng symbol và currency. Khi import CSV, khai báo đúng **Price basis = Bid** và **Timeframe**. Dataset cũ thiếu khai báo cần được import lại. Dataset synthetic bị từ chối. Khai báo của người nhập chưa phải bằng chứng độc lập từ broker.
- `events` là danh sách tối đa 5.000 quote quan sát, theo thứ tự tăng, mỗi phần tử có `tick_msc`, `received_at_msc`, `bid`, `ask`. Dữ liệu thưa có thể làm reaction gián đoạn.
- `specification` có `tick_size`, `point`, `stops_level`, `freeze_level`, `volume_min`, `volume_max`, `volume_step`, `money_per_price_unit_per_lot`, `margin_per_lot`. Hai giá trị cuối là giả định mô hình tuyến tính, cần tự kiểm chứng với broker.
- `costs` có `verified` hoặc `demo_assumption` cho mô hình nghiên cứu, cùng `commission_per_lot`, `fee_per_lot`, `swap_reserve_per_lot`, `slippage_ticks`. Swing cần thêm `overnight_evidence` như trên. Không dùng cờ này để xác minh tài khoản live.
- `calendar` theo schema lịch ở trên, với `account_key: "research"`.
- `initial_equity`, `risk_mode` là MONEY hoặc EQUITY_PERCENT, `risk_value`, `hard_risk_pct` và tùy chọn `bar_delay_msc`, `execution_delay_msc`, `max_quote_age_msc`, `compare_management`. Mặc định tuổi quote tối đa là 10 giây. Sau độ trễ, candidate phải được đánh giá lại trên quote mới.

Replay sử dụng registry, scanner và planner hiện hữu. Các tổ hợp có vốn riêng. Bid/Ask và slippage được áp dụng tại fill mô phỏng. OHLC không cho biết SL hay TP chạm trước khi cả hai nằm trong một nến, nên không tạo fill từ OHLC. Thiếu quote quan sát thì API từ chối. So sánh quản trị dùng cùng entry của baseline và kết quả ghép cặp, không phải lợi nhuận danh mục của từng challenger. `FIXED` giữ SL/TP, `TIME_SESSION` thêm hạn giữ và cutoff, các biến thể khác lần lượt thử thoát sớm, hòa vốn, trailing, partial và phối hợp. Mô hình trừ toàn bộ swap reserve một lần trên mỗi lot đã đóng, đây là ước tính bảo thủ. Replay chưa mô phỏng đầy đủ thanh khoản, requote, margin biến đổi, gap qua phiên và lịch triple swap thực tế. Stress chi phí trong báo cáo là độ nhạy, cần kiểm thử thêm trước khi phê duyệt. Báo cáo và đầu vào được lưu riêng trong lịch sử Compare Styles.

Hàm CSCV/PBO nhận ma trận lợi nhuận theo block đã căn chỉnh của các variant có thể so sánh. Cần ghi số variant đã thử. Không suy ra PBO từ 12 tổ hợp có mục tiêu thời gian khác nhau. Holdout đã sử dụng được khóa trong store. Không có dữ liệu đủ thì báo thiếu mẫu.

## Nguồn tham khảo

Các quy tắc là cách mô hình hóa để kiểm thử, không phải cam kết của nguồn.

- [IG · Trading styles](https://www.ig.com/en/trading-strategies/the-complete-guide-to-trading-styles-211012), [Fidelity · Swing setups](https://www.fidelity.com/learning-center/trading-investing/trading/swing-trading-setups), [Investor.gov · Day trading risks](https://www.investor.gov/additional-resources/spotlight/formerdirectorlorischock-directors-take/thinking-day-trading-know-risks)
- [Wyckoff Analytics](https://www.wyckoffanalytics.com/wyckoff-method/), [SMC/ICT video 1](https://www.youtube.com/watch?v=nQfHZ2DEJ8c), [video 2](https://www.youtube.com/watch?v=Bkt8B3kLATQ)
- [Elliott extensions](https://www.elliottwave.com/waveopedia/extension/), [Elliott questions](https://www.elliottwave.com/wave-riffs/questions-we-get-questions/), [BIS FX survey](https://www.bis.org/publications/qr-202512/fx-trade-execution-landscape-through-prism-2025-bis-triennial-survey)
- [MT5 Python](https://www.mql5.com/en/docs/python_metatrader5), [timeframes](https://www.mql5.com/en/docs/constants/chartconstants/enum_timeframes), [sessions](https://www.mql5.com/en/book/automation/symbols/symbols_sessions), [ticks](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py)
- [Profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py), [order check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py), [deals](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py), [deal properties](https://www.mql5.com/en/docs/constants/tradingconstants/dealproperties)
- [Probability of Backtest Overfitting](https://escholarship.org/uc/item/4w1110bb)
