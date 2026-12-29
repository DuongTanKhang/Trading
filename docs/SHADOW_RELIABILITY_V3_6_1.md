# Shadow V3.6.1 — nghiệm thu và giới hạn

## Phạm vi

- Nhánh `main`, HEAD trước và sau là `a51772f8cf865ba0416e4ef9d0113019771c63fd`. Thay đổi nằm trong working tree, chưa commit hoặc push theo yêu cầu.
- Đọc ba tài liệu nền V3.6, Multi Style và Native MT5 V3.5. Kiểm tra runtime Windows riêng với Git HEAD. Ban đầu runtime chạy V3.6, bốn slot ở Shadow, có feed và time basis đã xác minh. Audit ban đầu không thấy journey Shadow. Không có bằng chứng để suy ra số setup duy nhất của bản cũ.
- Không bật Arm/Start, AlgoTrading hoặc gửi lệnh broker. REAL tiếp tục chỉ đọc. Kiểm thử dùng cơ sở dữ liệu tạm và dữ liệu tổng hợp có nhãn TEST.

## Nguyên nhân và thay đổi

| Vị trí V3.6 | Vấn đề | Cách xử lý V3.6.1 |
| --- | --- | --- |
| `real_research.py:48,75`, `shadow_execution.py:23,95` | Restart/mất feed tạo bản ghi thiếu P&L, cả sổ không tính được vốn. Margin tự do chưa trừ margin vị thế. | Checkpoint và phục hồi bảo thủ trong `shadow_execution.py`, vốn và margin riêng theo sổ trong `real_research.py`. |
| `shadow_execution.py:55`, `autonomous_bot.py:862` | Đếm theo version/ngày chung, các style và sổ so sánh có thể dùng chung hạn mức. | `shadow_ledger.py:158` kiểm tra control, trùng, vị thế và quota rồi ghi fill trong cùng transaction SQLite. |
| `daily_target.py:76`, `autonomous_bot.py:242` | KPI thiếu ledger trong khóa, Pause/Kill của Demo không điều khiển Shadow. | `daily_target.py` dùng ledger và ngày UTC rõ ràng; control Shadow lưu bền và được kiểm tra trong transaction. |
| `method_entries.py:284`, `trade_plan.py:110` | Xác nhận chỉ xét nến cuối, bằng chứng biến thể có thể mất ở plan. | `method_runtime.py:11,89` lưu xác nhận đã quan sát, kiểm tra hết hạn và vô hiệu hóa; plan và journey mang bằng chứng. |
| `autonomous_bot.py:108,923,1003` | Early return và điều kiện chặn chưa đủ rõ. | Funnel ghi lý do, ID và phạm vi; dashboard hiển thị sổ, control, nguồn phiên, số ID duy nhất và số đo chu kỳ. |

Ledger tách theo account/server, slot, symbol chính xác, cohort, style, variant và lane. Save/Apply và đổi mode không tự cấp lại vốn hoặc quota. Chi phí và profile không tương thích sẽ chặn sổ. Tạo cohort mới là thao tác rõ ràng, ghi sự kiện và giữ sổ cũ. Lệnh bỏ qua không tính vào quota fill. So sánh style chạy các sổ riêng, baseline giữ riêng với biến thể nghiên cứu.

Ngày của Shadow là `UTC_DAY_EXPLICIT` cho quota, lỗ ngày và KPI. Ngày này không được coi là ngày giao dịch của broker. KPI chỉ chặn entry mới khi đạt ngưỡng, không tăng lot. Nếu không xác minh được equity đầu ngày hoặc latch cũ, hệ thống giữ trạng thái chưa đối soát. Giới hạn margin, spread, lot tối thiểu và chi phí vẫn áp dụng.

## Dữ liệu và phục hồi

Đã tạo bản sao SQLite nhất quán và kiểm tra integrity trước thay đổi sổ. Các tệp nằm trong `backend/data/demo/` với tên `bots.sqlite.pre-shadow-v361.bak` và `bots-real.sqlite.pre-shadow-v361.bak`. Lịch sử gốc, config và dữ liệu tài khoản không bị xóa. Sổ cũ có ID được giữ nguyên khi nhận diện được qua binding. Bản ghi không có ID được audit là `LEGACY_UNSCOPED`, không nhập vào sổ mới.

Vị thế chuyển qua `OPEN`, `SUSPENDED_NO_FEED`, `RECOVERING`, `CLOSED_VERIFIED` hoặc `UNRESOLVED_PATH`. Thiếu frame chỉ chặn entry mới khi quote vẫn hợp lệ. Restart, mất feed hoặc khoảng quan sát quá 5 giây sẽ ngừng suy diễn đường giá. Quote MT5 lịch sử được đọc theo đoạn tối đa 60 giây và lưu riêng dưới nhãn `HISTORICAL_ESTIMATE`. Không dùng OHLC để đoán thứ tự SL/TP. Tick trùng millisecond vẫn giữ thứ tự gốc.

MT5 không cung cấp chứng nhận độ phủ đầy đủ cho lịch sử tick qua API này. Do đó lịch sử MT5 đơn thuần không tạo close `COMPLETE`. Nhánh replay có kiểm tra journal có sequence, scope, anchor và thời gian, đã được kiểm bằng fixture. Chưa có bộ tạo journal được chứng nhận trong runtime hiện tại. Khi thiếu bằng chứng, giữ `UNRESOLVED_PATH` và chặn entry của sổ đó. Có thể tạo cohort nghiên cứu mới một cách chủ động, vẫn giữ nguyên sổ cũ.

Pause chặn entry cho toàn slot và các sổ so sánh. Kill cũng lưu checkpoint và giữ trạng thái dừng qua restart. Resume cần thao tác rõ ràng. Vị thế mô phỏng đang mở tiếp tục được theo dõi khi quote và điều kiện quản lý hợp lệ. Các nút này không cấp quyền gửi lệnh broker.

## Windows smoke chỉ đọc

Snapshot dưới đây lấy ngày 29/12/2026 khoảng 02:12:58 UTC sau khi khởi động lại bản cuối. Các giá trị spread và trạng thái có thể thay đổi theo tick. Các slot đều XAUUSD, Shadow, V3.6.1, profile bound, feed `LIVE`, time `VERIFIED`, KPI `DISABLED`, control `SHADOW_RUNNING`, unresolved và `LEGACY_UNSCOPED` đều 0. Calendar provider dated báo `UNSUPPORTED_PROVIDER`. Phiên hiện tại có bằng chứng `NATIVE_WEEKLY_CURRENT_WINDOW` cho mô phỏng Intraday/Scalping. Lịch tuần không xác minh ngày lễ hoặc DST trong tương lai. Khi mới khởi động, phiên chưa có bằng chứng hợp lệ sẽ bị chặn đến lúc nhận đủ dữ liệu.

| Slot | Style / variant | Risk money | Equity ảo | Spread / cap (point) | Setup / candidate / plan / journey duy nhất | Chặn độc lập quan sát |
| --- | --- | --- | --- | --- | --- | --- |
| Wyckoff | Intraday / baseline | 10 | 39.00 | 19 / 25 | 5 / 0 / 0 / 0 | `FREE_MARGIN_LIMIT` 39 < 100, chờ xác nhận |
| SMC | Scalping / baseline | 20 | 96.62 | 36 / 25 | 7 / 0 / 0 / 0 | `SPREAD_LIMIT`, chờ xác nhận |
| Elliott | Intraday / baseline | 20 | 39.00 | 19 / 25 | 1 / 0 / 0 / 0 | `FREE_MARGIN_LIMIT` 39 < 100, chờ xác nhận |
| Hybrid | Intraday / baseline | 20 | 39.00 | 19 / 25 | 7 / 0 / 0 / 0 | `FREE_MARGIN_LIMIT` 39 < 100, chờ xác nhận |

Số ID lấy từ funnel của ledger đang hoạt động trong khoảng audit, không phải số transition. Mốc bắt đầu do script ghi trong trường `from`. Các trạng thái `WAIT` và `UNKNOWN` trong chẩn đoán chưa phải kết quả risk cuối cùng khi chưa có plan. Bản V3.6 chưa có bộ đếm ID theo ledger đáng tin cậy để so sánh trực tiếp. Không thay đổi các giới hạn để tạo lệnh.

**Positive fixture PASS** cho BUY và SELL qua `BotRuntime.step`, scanner Wyckoff thực, risk, admission và close mô phỏng. Account fixture tắt quyền giao dịch, không gọi `execute`, `order_check` hoặc `order_send`. **Actual market Shadow fill NOT_YET_OBSERVED** tại thời điểm audit.

## Hiệu năng

Các số dưới đây đo chu kỳ `BotRuntime.step` trên Windows, gồm cả công việc trong chu kỳ. Bộ đếm không bao gồm polling MT5 bên ngoài `step`. Kích thước là SQLite cùng WAL/SHM tại lúc đọc, dùng chung giữa các slot. Compare Styles đang tắt trong smoke thực.

| Slot | Mẫu | p50 / p95 ms | Bar reads / tick history reads / MT5 calculations / DB writes | Byte |
| --- | --- | --- | --- | --- |
| Wyckoff | 256 | 9.44 / 33.31 | 241 / 0 / 0 / 25 | 18726912 |
| SMC | 256 | 9.22 / 40.43 | 201 / 0 / 0 / 20 | 18759680 |
| Elliott | 256 | 8.94 / 42.22 | 241 / 0 / 0 / 13 | 18759680 |
| Hybrid | 256 | 9.80 / 29.89 | 241 / 0 / 0 / 19 | 18726912 |

Fixture tổng hợp 20 chu kỳ có ba style so sánh cho p50 25.67 ms, p95 32.71 ms, 9 DB writes và 61440 byte. Các nguồn MT5 và registry trong phép đo này được giả lập, số API MT5 bằng 0. Chưa đo tải so sánh trên thị trường thật. Số đo phụ thuộc máy và thời điểm.

## Replay và nguồn kỹ thuật

Replay hỗ trợ 12 cohort baseline và 24 cohort biến thể, tách kết quả từng cohort. Nhánh nghiên cứu dùng cùng vòng đời xác nhận với runtime và store tạm trong bộ nhớ. Đầu vào gồm Bid bars và quote có thời điểm nhận. Có thể khai báo `data_source` là `OBSERVED_FORWARD`, `HISTORICAL_TICKS` hoặc `SYNTHETIC_FIXTURE`. Mặc định là `SUPPLIED_QUOTES_UNVERIFIED`. Đây là nhãn do bên cung cấp dữ liệu khai báo. Bộ ước tính replay dùng contract tuyến tính được cung cấp, có thể khác phép tính chuyển đổi tiền của MT5. Không dùng dữ liệu giả làm forward test. Chưa có dataset thị trường đủ điều kiện để báo lợi nhuận hoặc chứng minh parity toàn phần.

| Nguồn | Nguyên tắc áp dụng |
| --- | --- |
| [MetaQuotes Python API](https://www.mql5.com/en/docs/python_metatrader5) | Tách kết nối đọc dữ liệu và quyền gửi lệnh. |
| [copy_ticks_range](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py) | Datetime UTC có timezone, giữ thứ tự tick, không suy ra độ phủ chỉ từ kết quả trả về. |
| [Testing](https://www.mql5.com/en/docs/runtime/testing), [real ticks](https://www.mql5.com/en/book/automation/tester/tester_ticks) | Tick tạo mô phỏng khác tick quan sát, OHLC không chứng minh thứ tự chạm. |
| [order_calc_profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [order_calc_margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py) | Ước tính theo môi trường hiện tại. Margin ước tính không tính vị thế/lệnh đang tồn tại. |
| [TimeSeriesSplit](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html) | Chia theo thời gian, holdout và gap để tránh dùng dữ liệu tương lai. |
| [Wyckoff Analytics](https://www.wyckoffanalytics.com/wyckoff-method/) | Tách spring/test và continuation. Tick volume chỉ là proxy của broker. |
| [ICT](https://www.youtube.com/watch?v=Bkt8B3kLATQ) | Tham chiếu trang video, không truy cập được transcript để xác minh chi tiết. Quy tắc sweep/MSS/FVG là giả thuyết triển khai. |
| [Elliott Wave](https://www.elliottwave.com/waveopedia/impulse/) | Kiểm tra cấu trúc impulse và thời điểm pivot được biết, tách chiều correction và entry. |

Các tham số entry, thời hạn, quy tắc vùng và confluence là giả thuyết nghiên cứu. Chưa có bằng chứng xác suất thắng hoặc lợi nhuận. Learning giữ nguyên dữ liệu thiếu và không coi `UNRESOLVED_PATH` là SL đã xác minh. Không tự duyệt biến thể cho Demo.

## Kiểm tra và sử dụng

Đã chạy `..\.venv\Scripts\python.exe -m pytest tests -q` trong `backend` với kết quả 338 passed, 14 subtests passed và một cảnh báo deprecation của Starlette. `npm.cmd test` đạt 21/21, typecheck và production build đều PASS. `docker compose -f compose.yaml build api web` và `git diff --check` đều PASS. Test so sánh tổng hợp chạy bằng `..\.venv\Scripts\python.exe -m pytest tests/test_autonomous_bot.py::BotTests::test_compare_shadow_cycle_metrics_synthetic -q -s` trong `backend`.

Để audit chỉ đọc, chạy `.\.venv\Scripts\python.exe scripts\audit-shadow-funnel.py` tại thư mục dự án. Xem Bot Control để kiểm tra style, variant đã lưu, sổ, risk và Shadow control. Entry Funnel phân biệt ID duy nhất với số transition. Xem Why no trade để biết điều kiện đang chờ và các giới hạn độc lập. Khi chọn variant, chọn Shadow và Save / Apply theo chủ đích. Dùng Pause/Kill/Resume của Shadow để điều khiển toàn slot. Không dùng Arm/Start Demo cho mô phỏng.
