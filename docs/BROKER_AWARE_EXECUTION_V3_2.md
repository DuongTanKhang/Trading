# Trading Studio V3.2

## Phạm vi

Áp dụng cho Wyckoff, SMC, Elliott và Hybrid, mọi mã chính xác do broker cung cấp và các phong cách Scalping, Intraday, Swing. REAL vẫn chỉ đọc. Shadow dùng sổ vốn ảo. Demo chỉ có thể gửi lệnh sau Arm và Start trong phiên hiện tại. Khởi động lại, đổi tài khoản, mã, stream hoặc phiên bản cấu hình yêu cầu xác nhận lại.

## Spread và thực thi

- `spread_policy.py` tính giá, points, ticks, bps bằng Decimal. Giá Bid/Ask, point và tick size lấy từ terminal. Chi phí theo tiền tài khoản được tính bằng `order_calc_profit` ở khối lượng của kế hoạch trong kiểm tra chi phí.
- Hồ sơ cũ tiếp tục dùng trần points đã duyệt. Chính sách normalized chỉ có hiệu lực sau khi người dùng duyệt trần bps theo đúng scope và fingerprint. Trần giá tùy chọn có cùng đơn vị với giá. Duyệt thay đổi làm đổi binding và yêu cầu Save / Apply, Arm, Start lại.
- P95 của các quote đã quan sát dùng để phát hiện outlier. Bộ đếm bỏ tick trùng, loại tick đang xét, yêu cầu ít nhất 20 mẫu và 5 giây độ phủ trong phiên. Không tự nâng trần theo P95. Thay đổi thông số mã, stream, epoch hoặc ánh xạ thời gian làm mới bộ mẫu.
- Khi có chi phí VERIFIED và đủ mẫu đúng phiên, Risk có thể đề xuất trần bps từ p95 quan sát làm tròn lên 0,01 bps. Đây là đề xuất tham khảo một lần, chưa được duyệt và chưa chứng minh tỷ lệ chi phí trên lợi nhuận của một kế hoạch. Người dùng có thể sửa trước khi duyệt. Trần đã duyệt cố định theo phiên bản; kiểm tra chi phí và lợi nhuận của từng kế hoạch vẫn bắt buộc.
- Preview, risk gate, preflight và kiểm tra trước send dùng cùng bộ đánh giá spread. Không nới SL/TP hoặc tăng lot để vượt gate. Kết quả không rõ sau send cần đối soát.

## Điều khiển và trạng thái

Kết nối, feed, control và entry là bốn trạng thái riêng. `RUNNING_REQUESTED` chỉ thể hiện người dùng đã Start. Spread, lịch, KPI hoặc setup có thể khiến entry chờ. Mất feed, thay đổi binding, lỗi danh tính, giới hạn lỗ hoặc đối soát chưa hoàn tất sẽ dừng quyền chạy. Pause/Kill không tự đóng vị thế hoặc gỡ SL/TP.

Entry Scanner và Bot Control hiển thị các điều kiện chặn. Nhãn Insight đọc snapshot Bot Control cùng stream và generation. Signal BUY/SELL chưa đồng nghĩa được gửi hoặc đã khớp lệnh.

## Lịch và KPI

Time basis xác minh không xác nhận lịch phiên. Calendar Center đọc mẫu tuần từ indicator MT5, tách giờ trade và quote. Mẫu tuần chưa đủ chứng minh ngày nghỉ, DST hoặc giờ bảo trì. Khi có lịch theo ngày từ broker, chọn JSON lịch và tài liệu nguồn trong Risk → Calendar Center, đối chiếu đúng server và mã rồi xác nhận. Studio lưu hash tài liệu và bản lịch đã duyệt. Không dùng lịch của broker khác.

CLI tương đương cho lịch đã rà soát

```powershell
.\.venv\Scripts\python.exe scripts\import-broker-calendar.py .\reviewed-calendar.json --source-document .\broker-document.pdf --confirm "APPROVE DATED CALENDAR"
```

JSON lịch có `account_key`, `symbol`, `verified`, `source` HTTPS, `known_at_msc`, `coverage_start_msc`, `coverage_end_msc` và `sessions` gồm `trading_day`, `start_msc`, `end_msc`. Nút import trong UI gắn tài khoản và mã hiện tại. Chỉ xác nhận tài liệu đã đối chiếu. Nếu broker chưa cung cấp bằng chứng theo ngày, giữ trạng thái chưa xác minh.

KPI OFF không cần lịch sử P&L để tính mục tiêu. Lịch giao dịch và các hard risk guard vẫn bắt buộc. MONEY dùng P&L đã đóng sau chi phí của bot; EQUITY_PERCENT cần equity đầu ngày được xác minh. Latch đạt mục tiêu tồn tại qua restart và đổi OFF cho đến ngày giao dịch xác minh tiếp theo. Không suy ra equity đầu ngày từ equity hiện tại.

Khi cần nhập snapshot đầu ngày đã đối chiếu

```powershell
.\.venv\Scripts\python.exe scripts\import-daily-equity.py .\reviewed-opening.json --source-document .\broker-statement.pdf --confirm "APPROVE OPENING EQUITY"
```

Statement DEMO cần thêm `currency`. Baseline rủi ro theo account và currency, dùng chung giữa các slot. KPI vẫn tách theo slot, symbol, style, variant và DEMO/SHADOW. Không ghi đè baseline cũ.

## Nâng cấp và sử dụng

1. Giữ nguyên database, config MT5 và trần legacy. Bản lịch cũ thiếu chứng cứ import đã duyệt sẽ không còn cho phép entry. Nhập lại tài liệu nguồn đã đối chiếu.
2. Biên dịch hoặc dùng `mt5/TradingStudioTimeEvidence.ex5` mới, chép vào MQL5/Indicators của từng terminal và gắn lên chart. Indicator chỉ đọc. Mẫu tuần được cập nhật khoảng 60 giây.
3. Khởi động lại Studio khi đã kiểm tra vị thế và trạng thái quản trị. Bot không tự Start sau restart. Trong Risk kiểm tra spread, nguồn chi phí, Calendar Center và ngân sách.
4. Nếu muốn dùng normalized, nhập trần bps cố định và xác nhận cho đúng mã. Save / Apply cấu hình mới, sau đó Arm Demo và Start. Khi chờ spread, bot vẫn theo dõi nếu các điều kiện cứng còn hợp lệ.
5. Xem Entry Scanner và Bot Journal để biết các gate. Nếu thiếu lịch, chi phí hoặc baseline, bổ sung chứng cứ tương ứng. Không tăng trần chỉ để ép lệnh.

Nếu indicator thời gian đang dùng là bản cũ, có thể gắn thêm `mt5/TradingStudioSessionEvidence.ex5` vào chart của terminal. Indicator riêng này chỉ xuất mẫu tuần theo mã Studio yêu cầu. Sau khi gắn, Calendar Center hiển thị `WEEKLY_TEMPLATE_ONLY`; lịch theo ngày vẫn cần bằng chứng đã duyệt.

## Quan sát Windows ngày 27/12/2026

Đọc status và API của Studio đang chạy trước khi nạp mã mới. Không gửi lệnh.

| Slot | Mã / nguồn | Bid / Ask | Point / tick size | Spread | Trạng thái quan sát |
|---|---|---|---|---|---|
| SMC | #BTCUSD · HFMarketsGlobal-Demo4 | 49.801,95 / 49.841,95 | 0,001 / 0,001 | 40 giá, 40.000 points, khoảng 8,03 bps | USD, thời gian VERIFIED, LIVE, DEMO_ASSUMED_BINDING, trần legacy 25 points, chưa Arm |
| Wyckoff | XAUUSD · MetaQuotes-Demo | 3.631,39 / 3.647,83 | 0,01 / 0,01 | 16,44 giá, 1.644 points, khoảng 45,17 bps | USD, STALE, COST_MODEL_REQUIRED, chưa Arm |
| Elliott | XAUUSD · MetaQuotes-Demo | như trên | như trên | như trên | USD, STALE, COST_MODEL_REQUIRED, chưa Arm |
| Hybrid | XAUUSD · MetaQuotes-Demo | như trên | như trên | như trên | USD, STALE, COST_MODEL_REQUIRED, chưa Arm |

Đây là snapshot trước khi nạp V3.2, có thể thay đổi. Với SMC, guard legacy chặn spread; lịch theo ngày chưa xác minh và KPI MONEY chưa xác minh. Các slot còn lại có feed cũ và thiếu chi phí. Chưa có policy normalized được người dùng duyệt. Không kết luận thị trường đóng chỉ từ một tick cũ.

Đối chiếu mã nguồn cho thấy ngưỡng points legacy được dùng ở nhiều tầng, cờ điều khiển có thể bị xóa khi chỉ gặp điều kiện entry tạm thời, và nhãn phân tích có thể đọc cờ cũ. Lịch phiên theo ngày và equity đầu ngày có bằng chứng riêng với đồng hồ tick. Bản sửa giữ nguyên trần legacy, tách trạng thái điều khiển khỏi entry và hiển thị các blocker theo nhóm. Snapshot trên chỉ xác nhận các giá trị quan sát được trước khi nạp mã mới. Trạng thái sau triển khai trên MT5 chưa được xác minh trực tiếp.

HFM mô tả crypto và thời gian bảo trì tuần trên [trang chính thức](https://www.hfm.com/int/en/trading-instruments/cryptocurrency). Thông tin chung này chưa chứng minh lịch theo ngày cho server và tài khoản trên. [MQL5 symbol_info](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfo_py), [symbol_info_tick](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfotick_py), [order_calc_profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [SymbolInfoSessionTrade](https://www.mql5.com/en/docs/marketinformation/symbolinfosessiontrade) và [lịch phiên](https://www.mql5.com/en/book/automation/symbols/symbols_sessions) là tài liệu đối chiếu API.

## Kiểm thử

Chạy pytest và unittest trong backend với thư mục trạng thái và database tạm. Frontend chạy `npm test` và `npm run typecheck`. Docker build API và web được kiểm tra riêng, không khởi động container. MetaEditor biên dịch indicator với 0 lỗi và 0 cảnh báo. Bộ test sử dụng broker giả; không gửi lệnh MT5 thật.

Kết quả pytest sau bản sửa chẩn đoán rủi ro là 254 passed, 0 failed, 14 subtests passed, 1 cảnh báo deprecation của Starlette/httpx. Frontend có 3 test passed và TypeScript đạt. Build Docker API và web đạt.

Sau khi khởi động lại Windows, API SMC xác nhận sụt giảm 3,38% vượt trần 3% và lỗ ngày 3,38% vượt trần 2%. Bot Control hiển thị cả hai điều kiện trước khi có kế hoạch. Bot vẫn chưa Arm/Start. Lịch phiên còn thiếu, spread legacy vẫn 25 points và chính sách normalized chưa được duyệt. Không thay đổi giới hạn hoặc sổ rủi ro.

HEAD khi sửa là `ffbd87cc601257c82256b6890e35c35b3ea3d4b5`. Các file thay đổi nằm trong backend/app, backend/tests, frontend/app, frontend/tests, frontend/package.json, mt5 và scripts. Kiểm tra `git status --short` để xem danh sách đầy đủ. Không tự commit hoặc push.

Các file được sửa hoặc thêm trong lần này

- `backend/app/` gồm `autonomous_bot.py`, `bot_api.py`, `bot_control_state.py`, `daily_target.py`, `demo_worker.py`, `execution_diagnostics.py`, `instrument_profile.py`, `position_sizing.py`, `quad_worker.py`, `real_market_worker.py`, `research_evidence.py`, `session_calendar.py`, `signal_api.py`, `spread_policy.py`, `style_replay.py`, `trade_plan.py`.
- `backend/tests/` gồm `test_advanced.py`, `test_autonomous_v2.py`, `test_backend_v3.py`, `test_broker_aware_v32.py`, `test_multi_style.py`.
- `frontend/app/` gồm `bot-control-panel.tsx`, `bot-status-text.ts`, `bot-status.tsx`, `bot-types.ts`, `calendar-center.tsx`, `entry-workspace.tsx`, `insight-types.ts`, `quad-terminal.tsx`, `risk-calculator.tsx`, `signal-insight.tsx`.
- `frontend/package.json`, `frontend/tests/bot-status.test.mjs`, `mt5/TradingStudioTimeEvidence.mq5`, `mt5/TradingStudioTimeEvidence.ex5`, `scripts/import-broker-calendar.py`, `scripts/import-daily-equity.py`, README và tài liệu này.
- `frontend/next-env.d.ts` đã có thay đổi do Next.js dev trước khi sửa V3.2. Giữ nguyên thay đổi đó.
