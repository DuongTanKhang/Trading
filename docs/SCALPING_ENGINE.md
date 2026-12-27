# Scalping Engine V3.1

## Phạm vi

Hai variant nghiên cứu là tùy chọn. Cấu hình V3 hiện có giữ nguyên khi nâng cấp. Intraday và Swing giữ policy khung thời gian hiện tại. Không có variant nào tự được duyệt. REAL_READ_ONLY chỉ đọc và mô phỏng, không có đường gửi lệnh.

| Policy | Tham khảo | Bối cảnh | Setup | Entry / quản trị | Trần giữ thử nghiệm |
|---|---|---|---|---|---|
| TREND_SCALP | H1 | M15 hoặc M5 khi M15 trung tính | M15, M5 | M1, M3, M5 | 30 phút |
| RANGE_REVERSAL_SCALP | H1 | M15 và biên range có trước | M15, M5 | M1, M3, M5 | 30 phút |
| INTRADAY | Theo V3 | H4, H1 | H1, M30, M15 | Theo V3 | 12 giờ |
| SWING | Theo V3 | W1, D1, H4 | H4, H1 | Theo V3 | 14 ngày |

H1 không cần tạo tín hiệu mới cho hai variant. M3 dùng nến native MT5. Các ngưỡng và thời gian trên là giả thuyết nghiên cứu, chưa chứng minh có lợi nhuận.

## Pipeline và bằng chứng

Context → setup → reaction → xác nhận entry → plan → risk → execution → intent/check/send/kết quả. Một vùng giá hoặc dấu ANALYSIS_READY chưa phải lệnh đã khớp.

- `SETUP_CLOSE_REQUIRED` giữ yêu cầu `closed_signal_id` từ setup. `LOWER_TF_CONFIRMATION` dùng nến entry đã đóng và có sẵn sau reaction, tạo ID riêng cùng lineage. Không đổi reaction TRIGGERED thành CONFIRMED.
- Wyckoff dùng range có trước, sweep và hồi vào range, hoạt động tick tương đối và break/displacement. Tick volume là dữ liệu của broker.
- SMC dùng vùng FVG/OB đã đóng và break qua pivot đã xác nhận trên entry, kèm displacement. Vùng OB là giả thuyết từ giá, không xác nhận có lệnh tổ chức.
- Elliott dùng impulse chuẩn từ pivot đã xác nhận và vùng hồi. Count mơ hồ sẽ chờ. Diagonal chưa được mô hình hóa.
- Hybrid cần ít nhất hai phương pháp đồng hướng, vùng giao nhau và không có phiếu đối nghịch. Các phương pháp có thể dùng chung cấu trúc giá.

Không dùng nến đang hình thành làm bằng chứng entry. Thiếu lịch sử, dữ liệu chưa có tại thời điểm quyết định, gap gần entry, reaction hết hạn hoặc bối cảnh không đạt đều chờ. Mỗi candidate lưu variant, setup/zone/reaction, entry TF và thời gian mở/đóng/khả dụng của nến.

## Lỗi M3 và kiểm tra thực thi

Rà soát code V3 phát hiện chênh lệch giữa điều kiện scanner và yêu cầu setup đóng của executor, cache plan theo giá cũ, cùng việc ghi last_bar trước khi gửi. Đây là các khả năng từ code. Không tìm thấy log candidate M3 tương ứng trong dữ liệu local đã kiểm tra, nên chưa xác minh được nguyên nhân của lần SELL cụ thể.

Mở Entry Scanner → Execution để xem từng gate. Mở Bot Journal → Decisions để tìm thời điểm, reason, risk và plan ID. Khi có intent, đối chiếu trạng thái và retcode với MT5 Journal. `CHECK_REJECTED` chưa phải fill. `UNKNOWN` cần đối soát trước khi mở lệnh mới.

Replan chỉ trước send, trong phạm vi nhỏ hơn hai tick và 5% median range, tính từ giá tham chiếu ban đầu. Tối đa ba revision. SL/TP cấu trúc phải giữ nguyên, và sizing, margin, cost, spread được kiểm tra lại. Nếu vượt giới hạn, báo MISSED_ENTRY. Giá thay đổi sau check có thể hủy preflight với bằng chứng chưa send. Ledger giữ một logical intent và lịch sử tối đa ba preflight; SENDING/UNKNOWN không được retry. Migration tạo backup SQLite trước khi thêm bảng.

## Risk và quản trị

Risk MONEY hoặc EQUITY_PERCENT đi qua sizing broker và trần tài khoản. Lot làm tròn xuống theo step. Minimum lot vượt ngân sách sẽ bị chặn. SL dựa cấu trúc và stop/freeze của broker, TP lấy cấu trúc gần đã biết. Spread, phí, swap, slippage, margin và net reward được kiểm tra theo profile. Giả định DEMO_SPREAD_ONLY phải đọc riêng với kết quả VERIFIED_COSTS.

Position giữ thesis, policy và variant của lúc mở. Baseline quản trị có SL/TP, thoát khi thesis vô hiệu, thời gian tối đa và cutoff phiên. Các biến thể trailing, break-even có phí và partial được so sánh qua `management_research.py`. Chưa tự bật các biến thể này trên broker. Partial chỉ hợp lệ khi volume và phần còn lại đạt min/step. Phiên đóng hoặc lịch chưa xác minh không được giả lập là đã thoát.

## Mục tiêu lợi nhuận ngày

Trong Bot Control chọn OFF, MONEY hoặc EQUITY_PERCENT và nhập giá trị. Scope là account, slot, symbol, style, variant và môi trường DEMO/SHADOW. Ngày lấy theo lịch broker có ngày cụ thể đã xác minh. Chỉ cộng P&L đã đóng của journey bot có đầy đủ profit, commission, swap và fee. Không cộng floating, nạp/rút, lệnh tay hoặc phần đóng dở.

Đạt mục tiêu sẽ lưu latch và ngừng mở lệnh mới đến ngày giao dịch đã xác minh tiếp theo. Đổi mục tiêu hoặc restart không gỡ latch. Vị thế đang mở tiếp tục theo policy quản trị. Khi thiếu lịch, history hoặc chi phí, mục tiêu đang bật sẽ chặn entry. Equity đầu ngày được lưu một lần nếu worker quan sát đúng biên phiên trong một giây. Khi bật KPI Demo, cần baseline này cho giới hạn lỗ theo ngày broker. Nếu bỏ lỡ biên, trạng thái TARGET_UNVERIFIED và cần nhập snapshot đầu ngày đã kiểm chứng hoặc tắt KPI. Giới hạn rủi ro UTC cũ vẫn áp dụng, cùng giới hạn ngày broker khi có baseline và bật KPI. Không suy ra equity đầu ngày từ equity hiện tại.

Có thể nhập statement đã đối chiếu cho ngày giao dịch bằng `scripts/import-daily-equity.py`. JSON gồm `account_key`, `slot`, `symbol`, `style`, `variant` (chuỗi rỗng cho V3), `mode` (DEMO hoặc SHADOW), `trading_day`, `as_of_msc` (đúng biên ngày trong lịch), `equity`, `verified: true` và `source`. Với REAL chỉ dùng SHADOW và thêm `--real-research`. Không đưa mật khẩu hay login vào file.

```powershell
.\.venv\Scripts\python.exe scripts\import-daily-equity.py .\reviewed-opening.json --confirm "APPROVE OPENING EQUITY"
```

Baseline đã lưu là bất biến. Chỉ nhập từ nguồn thực sự xác minh được.

## Sử dụng và đánh giá

1. Chọn terminal, Bot Control → SCALPING → variant và kiểu xác nhận. Giữ Observe hoặc chọn Shadow.
2. Trong Risk, xác minh profile, chi phí, ngân sách và lịch phiên có ngày cụ thể. Xem hướng dẫn nhập lịch trong [MULTI_STYLE_TRADING.md](MULTI_STYLE_TRADING.md).
3. Save / Apply. Kiểm tra Entry Scanner và Execution. Trong Learning chạy đánh giá style trên dữ liệu Shadow, xem kết quả và chỉ duyệt sau khi đủ bằng chứng. Mỗi variant và kiểu xác nhận có binding riêng.
4. Sau khi duyệt, chọn DEMO_AUTO, Save / Apply, rồi chủ động Arm Demo và Start trên tài khoản DEMO đã xác minh. REAL luôn chỉ đọc.
5. Xem KPI DEMO và SHADOW riêng. Đạt mục tiêu không làm bot tăng lot, nới SL hoặc ép giao dịch.

Với REAL và variant mới, nhập vốn ảo trong Risk trước khi lưu chế độ Shadow.

Đánh giá dùng các kết quả đủ dữ liệu, chia theo thời gian và kiểm tra replay, walk-forward, holdout, chi phí và drawdown. Mẫu ít, đường giá bị gián đoạn hoặc thiếu dữ liệu sẽ không được coi là đã xác minh. OHLC không xác định thứ tự chạm SL/TP trong cùng nến. Không có kết quả backtest thực tế mới được chứng minh trong lần bàn giao này.

## Bàn giao và kiểm thử

Các module mới gồm `scalp_policy.py`, `scalp_confirmation.py`, `scalp_replan.py`, `execution_diagnostics.py` và `daily_target.py`. Luồng tích hợp nằm trong `autonomous_bot.py`, `entry_engine.py`, `trade_plan.py`, `demo_worker.py`, `demo_ledger.py` và các module journal, risk, learning. UI cập nhật Bot Control, Entry Scanner, Risk và Learning. Script nhập baseline là `scripts/import-daily-equity.py`.

Chạy backend bằng `python -m unittest discover -s tests -q` từ thư mục backend với `STUDIO_STATE_DIR` và `DATABASE_URL` trỏ đến dữ liệu tạm. Kết quả bàn giao 238 test đạt, gồm kiểm thử broker giả lập. Frontend chạy `npm run typecheck` và `npm run build` trong bản sao thư mục tạm, cả hai đạt.

Windows import MT5 SDK 5.0.6231 thành công. Chưa xác minh kết nối terminal bằng smoke test native mới. Các file trạng thái worker đọc được báo DISCONNECTED. Không gửi lệnh, khởi động lại, deploy, commit hay push. Chưa có ảnh chụp giao diện chạy thực tế.

## Nguồn tham khảo

- [FOREX.com Scalping](https://www.forex.com/en/trading-academy/courses/mastering-forex/forex-scalping/) · [IG timeframes](https://www.ig.com/en/trading-strategies/what-are-the-best-timeframes-in-forex-trading--210805) · [CME chart time frames](https://www.cmegroup.com/education/courses/using-the-trading-simulator/trading-sim-in-30-seconds-chart-time-frames)
- [Wyckoff Analytics](https://www.wyckoffanalytics.com/wyckoff-method/) · [ICT video 1](https://www.youtube.com/watch?v=nQfHZ2DEJ8c) · [ICT video 2](https://www.youtube.com/watch?v=Bkt8B3kLATQ). Chưa xác minh được bản ghi đầy đủ của hai video.
- [Waveopedia](https://www.elliottwave.com/waveopedia/) · [Extension](https://www.elliottwave.com/waveopedia/extension/)
- [MT5 Python](https://www.mql5.com/en/docs/python_metatrader5) · [Ticks](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py) · [Profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py) · [Order check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py)
- [History deals](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py) · [Deal properties](https://www.mql5.com/en/docs/constants/tradingconstants/dealproperties) · [Sessions](https://www.mql5.com/en/book/automation/symbols/symbols_sessions)
- [BIS FX execution](https://www.bis.org/publications/qr-202512/fx-trade-execution-landscape-through-prism-2025-bis-triennial-survey) · [Probability of backtest overfitting](https://escholarship.org/uc/item/4w1110bb)
