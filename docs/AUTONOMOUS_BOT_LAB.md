# Autonomous Bot Lab V1

Bản nâng cấp cho bốn terminal Wyckoff, SMC, Elliott và Hybrid. Mặc định giữ chính sách legacy và chế độ OBSERVE. Toàn bộ kết quả là nghiên cứu theo quy tắc, không bảo đảm lợi nhuận. Chưa nghiệm thu gửi lệnh với broker thật hoặc demo.

## Tham chiếu và phạm vi

- Nhánh lúc triển khai là `main`, commit gốc `3a14b162d95e93fe106a839a3fe4b17377361c91`.
- Các thay đổi chưa được commit hoặc push theo yêu cầu.
- Không sửa cấu hình MT5 cá nhân, mật khẩu, database đang dùng hay volume Docker. Kiểm thử dùng thư mục state tạm.
- File ảnh và số đo trong tài liệu đều dùng dữ liệu giả lập.

## Luồng dữ liệu và quyền sở hữu

~~~text
MT5 portable riêng cho từng slot
  → worker sở hữu session, xác minh account và đọc bars/tick
  → cache M1/M3/M5 + context/setup đã đóng
  → Insight + Predictive Zones + Price Reaction
  → entry scanner → immutable TradePlan → risk preview
       ├─ OBSERVE → trạng thái và journal quyết định
       ├─ SHADOW → fill mô phỏng từ bid/ask → review
       └─ DEMO_AUTO → guard → executor demo hiện có → intent → MT5 demo
                                            → history/position → review
  → SQLite scoped theo account/slot/symbol
  → API đọc snapshot và SSE → bốn workspace độc lập
  → evidence + shadow → version proposal → đánh giá → duyệt thủ công
~~~

Chỉ worker sở hữu MT5 SDK. API, frontend, hàng đợi và learning không gửi lệnh. Executor hiện có là nơi duy nhất gọi order_check và order_send cho demo. Reader REAL_READ_ONLY yêu cầu phiên Investor, chỉ đọc và cung cấp phép tính profit/margin cho mô phỏng. Không có đường gửi hay kiểm tra lệnh trên real.

## Sử dụng

1. Khởi động theo [Windows Launcher](WINDOWS_LAUNCHER.md). Docker Research Mode không kết nối MT5.
2. Trong Command Center, chọn terminal và tab **Entry Scanner** để xem M1/M3/M5. **Bot Control** hiển thị mode, context, setup, version và các nút điều khiển.
3. Tại **Risk**, chọn đơn vị tài khoản hoặc % equity, nhập ngân sách, xác minh profile đúng mã và chi phí. Xác nhận thông số broker trước khi đánh dấu đã xác minh. Chọn policy `DYNAMIC_RISK_V1` và mode `SHADOW`, lưu cấu hình. Mỗi lần lưu sẽ dừng quyền mở lệnh và yêu cầu xác minh lại nếu profile thay đổi.
4. Theo dõi **Bot Journal** ở Reviews, Trade journal hoặc Decisions. Dữ liệu thiếu được ghi rõ.
5. Sau khi đủ kết quả shadow, dùng **Learning** tạo proposal, đánh giá và duyệt phiên bản. Duyệt không tự kích hoạt. Chọn version đã duyệt trong Bot Control và lưu riêng. Chế độ DEMO_AUTO cần tài khoản demo đã xác minh, profile, chi phí, risk preview READY, account trống, version được duyệt, sau đó **Arm Demo** và **Start** riêng. Không có tự resume sau restart hoặc đổi account.
6. **Pause** và **Kill switch** dừng lệnh mới. Vị thế đang mở và SL/TP trên broker được giữ nguyên. Khi trạng thái chưa rõ, đối chiếu trước khi tiếp tục.

Tài khoản real chỉ có OBSERVE, SHADOW nghiên cứu và PAUSED. Cần chủ động lưu cấu hình nghiên cứu và xác nhận binding trước khi mô phỏng. Mô phỏng real dùng trần ảo 0,5% equity và 1 lot, giới hạn lỗ ngày 2%, drawdown 5% và 5 entry mỗi version mỗi ngày. Mốc equity ngày/đỉnh của real khởi tạo lại khi worker restart, nên chỉ dùng tham khảo. Không có quyền execution. Dữ liệu real lưu riêng trong `bots-real.sqlite`.

## Quy tắc đa khung

Cache dùng nến index 1 trở đi cho điều kiện đã đóng. Mỗi bar có thời gian mở, đóng và lần đầu được worker biết. Scanner chỉ dùng bar có thời điểm đóng và thời điểm biết không vượt thời điểm quyết định. M3 lấy trực tiếp từ MT5. Nến đang hình thành chỉ phục vụ quan sát giá. D1 bị chặn do chưa xác minh lịch phiên. Gap gần nhất, clock mismatch, stale feed, thiếu context hoặc setup sẽ chuyển WAIT/STALE. Khung đang xem trên chart độc lập với cấu hình bot.

Mọi phương pháp cần reaction đã quan sát, nến đóng phá biên cấu trúc của các nến trước, và mức vô hiệu hóa hợp lệ. Sau đó kiểm tra riêng:

| Phương pháp | Điều kiện bổ sung |
| --- | --- |
| Wyckoff | Có vùng range/sweep và tick activity tối thiểu 70% trung vị gần đây. |
| SMC | FVG/OB đã xác nhận và displacement theo hướng ít nhất 70% trung vị biên độ gần đây. |
| Elliott | Có pivot đã xác nhận và đủ sáu anchor của phép chiếu. |
| Hybrid | Vùng có ít nhất hai phương pháp độc lập, context không bỏ phiếu đối nghịch. |

Các khung thiếu điều kiện giữ WAIT. Chọn candidate có bar gần nhất, ưu tiên M5/M3/M1 khi cùng thời điểm. Setup mất hiệu lực, quá hạn, dữ liệu chưa biết hoặc giá/SL không hợp lệ sẽ chặn. Plan không thu hẹp SL để tăng lot. Entry EARLY chỉ dùng shadow cho đến khi phiên bản được đánh giá và duyệt.

## SL, TP và sizing

SL lấy từ mức vô hiệu hóa cấu trúc, làm tròn ra ngoài theo tick size. TP dùng khoảng cách entry–SL nhân target R, làm tròn theo tick size. Kiểm tra stop/freeze level ở phía giá đóng vị thế. Quote đổi làm plan không còn hợp lệ.

Ngân sách hiệu dụng là giá trị nhỏ nhất của ngân sách người dùng, equity × max_loss_pct, phần ngân sách lỗ ngày còn lại và trần exposure. Với % equity, ngân sách yêu cầu bằng equity × tỷ lệ / 100. Đơn vị là currency của account, kể cả cent account nếu broker báo đơn vị đó. Không tự đổi sang USD.

Lỗ dự kiến dùng `order_calc_profit` ở entry bất lợi và SL bất lợi, cộng commission, fee và swap dự phòng theo lot. Slippage tính ở hai đầu. Spread đã nằm trong entry bid/ask và giá đóng, không cộng lần nữa. Margin dùng `order_calc_margin` và giữ lại min_free_margin. Volume nằm trên lưới volume_min/step/max, volume_limit và cap profile. Nếu min lot vượt ngân sách, volume bằng 0. Ước tính lỗi, không hữu hạn, không đơn điệu hoặc lưới quá lớn đều bị chặn. Broker vẫn có thể khớp khác ước tính khi gap/slippage.

## Lưu trữ và migration

- `bots.sqlite` lưu config revision, decision, candidate, plan, journey, closed, review, replay, version, proposal, evaluation, approval và controls. Index theo scope/slot/symbol/kind. Config dùng optimistic revision.
- `intents.sqlite` vẫn giữ intent cũ. Bảng `intent_links` bổ sung liên kết setup/plan và khóa duy nhất. Khi mở ledger cũ, SQLite backup nhất quán được tạo trước khi thêm bảng, kiểm tra integrity và không ghi đè backup có sẵn. Migration chạy lại an toàn.
- Journal reaction của bot tách khỏi Predictive Reactions hiện có. Queue observation tối đa 512, ghi theo batch, mất dữ liệu được đánh dấu gap. Restart không tái dựng đường tick bị thiếu.
- State nằm trong thư mục runtime địa phương, được gitignore. Không đưa database, config MT5, account hoặc log riêng tư lên Git. Sao lưu thư mục state khi Studio đã dừng trước khi nâng cấp.

## Ví dụ vòng đời mô phỏng

1. Một vùng SMC được biết sau nến H1 đã đóng. Reaction quan sát giá chạm vùng.
2. M1 đóng vượt biên cấu trúc, M3/M5 còn WAIT. Scanner chọn M1 và xây entry từ ask, SL từ invalidation.
3. Ví dụ toán học ngân sách 20 đơn vị, min lot 0,01. Nếu lỗ ước tính min lot vượt 20, bot bỏ qua. Nếu đạt, chọn lot lớn nhất trong giới hạn, làm tròn xuống.
4. Shadow ghi fill giả lập với slippage, quan sát bid/ask đến SL hoặc TP. Không suy đoán thứ tự chạm từ OHLC. Khi mất feed hoặc restart, đánh dấu INTERRUPTED.
5. Demo chỉ qua executor khi đủ guard và xác nhận. Intent được lưu trước check/send. Kết quả không rõ được giữ để reconciliation, không gửi lại mù. Deal và position được đối chiếu, partial close chưa được coi là đóng hoàn toàn.
6. Review ghi nguyên nhân broker, P&L ròng nếu đủ phí, R trên rủi ro ban đầu và bằng chứng quan sát. Spread tăng là một quan sát, chưa chứng minh nguyên nhân thua. Thiếu đường giá hoặc phí được đánh dấu.

## Learning Studio

Baseline `mtf-entry-1.0` dùng lookback 3. Khi có ít nhất 120 shadow hoàn chỉnh trong cùng nhóm account/slot/symbol, risk, chi phí và cấu hình, có thể đề xuất một challenger lookback 5. Đề xuất lưu giả thuyết, bằng chứng và phản ví dụ. Sau proposal, worker chạy shadow song song cho baseline/challenger, tối đa một vị thế mỗi version. Đánh giá cần ít nhất 150 cặp cùng setup và cohort, chia theo thời gian thành development, validation, holdout và forward shadow. Loại phần chồng lấn thời gian giữa các tập. Có kiểm tra replay đầu vào đã ghi, walk-forward mở rộng, stress thêm 0,1R/0,25R, expectancy và drawdown. Holdout đã dùng được khóa. Các kết quả thiếu bằng chứng không được duyệt.

Duyệt chỉ ghi trạng thái APPROVED_FOR_DEMO. Rollback đưa cấu hình về baseline ở SHADOW và dừng quyền mở lệnh. Learning không sửa risk cap, không gọi executor và không tự đổi version đang chạy. Đây là kiểm tra replay candidate và shadow quan sát, chưa phải backtest tick đầy đủ. Review broker và shadow được giữ riêng. Mẫu broker thiếu đường giá hoàn chỉnh không được dùng làm shadow training.

## API và SSE

Các đường dẫn dưới `/api/demo/{slot}` gồm `/bot`, `/bot/config`, `/bot/control`, `/bot/decisions`, `/entry-candidates`, `/trade-plans`, `/trade-journal`, `/trade-reviews`, `/learning`, `/learning/evaluate`, `/learning/approve-demo` và `/learning/rollback`. Các trang journal hỗ trợ cursor. Mutation cục bộ cần header `X-Studio-Control: local-demo`, revision và session nonce cho control. Account scope được xác minh phía server. SSE phát bot_status, entry_update, risk_preview, trade_update và learning_update qua stream hiện có. Khi reconnect, UI lấy lại snapshot theo session/generation.

## Nghiệm thu

- Backend 166/166 unittest đạt, so với 148 ở baseline. Frontend 15/15 đạt, so với 12 ở baseline. Typecheck và production build đạt trên Windows.
- Chrome headless mở production UI với API fixture, kiểm tra bốn workspace, scanner, control, risk, journal, learning. Không bấm nút giao dịch.
- [Entry Scanner](images/bot-lab/entry-scanner.png) · [Bot Control](images/bot-lab/bot-control.png) · [Risk](images/bot-lab/risk.png) · [Journal](images/bot-lab/journal.png) · [Learning](images/bot-lab/learning.png).
- [Số đo bốn process](bot-lab-benchmark.json) ghi bootstrap, p50/p95/max thời gian một bước worker, CPU process, peak working set, độ sâu queue lấy mẫu và số rơi. Đây là OBSERVE với bars giả và burst ghi queue nhỏ. Chưa đo latency tick tới browser, broker, order_check, order_send hoặc tải shadow/execution thật. PID và số đo thay đổi theo máy.

| Slot | p50 ms | p95 ms | Max ms | CPU giây | RAM đỉnh MiB | Queue đỉnh lấy mẫu |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| elliott | 8.555 | 28.951 | 45.261 | 0.375 | 26.63 | 15/512 |
| hybrid | 7.602 | 32.199 | 54.652 | 0.578 | 32.73 | 13/512 |
| smc | 7.822 | 36.178 | 59.188 | 0.266 | 28.73 | 21/512 |
| wyckoff | 6.894 | 30.381 | 64.315 | 0.312 | 27.64 | 63/512 |

Mỗi worker chạy 80 bước. Cả bốn queue flush thành công, không ghi rơi bản ghi trong mẫu đo.

Chạy lại từ thư mục dự án trên Windows:

~~~powershell
$env:PYTHONPATH='backend'
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests
node --test frontend/tests/*.test.cjs
npm --prefix frontend run typecheck
npm --prefix frontend run build
node scripts/acceptance-bot-lab-browser.mjs
.\.venv\Scripts\python.exe scripts/benchmark-bot-lab.py --output docs/bot-lab-benchmark.json
~~~

Browser acceptance cần Chrome và port 8000 trống. Nếu cần, đặt `STUDIO_CHROME` và `STUDIO_PYTHON` theo đường dẫn cài đặt. Script dùng state tạm, không kết nối MT5. Không chạy acceptance khi port 8000 đang được sử dụng.

## Checklist MT5 demo còn chờ

1. Kiểm tra bốn terminal portable, đúng account demo, server, symbol, tick size, volume step, stop/freeze, fill mode và currency. Giữ nguyên hard cap và min free margin.
2. Đối chiếu M1/M3/M5, thời gian nến và tick với MT5 khi thị trường hoạt động. Kiểm tra gap, reconnect, chuyển account và đổi khung hiển thị.
3. Chạy SHADOW đủ lâu, kiểm tra spread, phí, slippage và các mức SL/TP với broker. Đánh giá và duyệt version theo workflow.
4. Chỉ sau khi người dùng chủ động xác nhận Arm và Start trên demo mới thử execution. Theo dõi một intent, order_check, fill/partial/unknown, position/deal và review. Xác minh Pause/Kill không đóng vị thế. Không dùng account real để thử gửi lệnh.

## Tài liệu tham khảo

- [MetaQuotes Python Integration](https://www.mql5.com/en/docs/python_metatrader5)
- [Timeframes](https://www.mql5.com/en/docs/constants/chartconstants/enum_timeframes) và [copy_rates_from_pos](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py)
- [Symbol properties](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants) và [volume constraints](https://www.mql5.com/en/book/automation/symbols/symbols_volume)
- [order_calc_profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [order_calc_margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py), [order_check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py)
- [history_deals_get](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py) và [Deal properties](https://www.mql5.com/en/docs/constants/tradingconstants/dealproperties)
- Bailey và cộng sự, [The Probability of Backtest Overfitting](https://escholarship.org/uc/item/4w1110bb), DOI 10.21314/JCF.2016.322. Tài liệu này là tham chiếu phương pháp, chưa xác minh được toàn văn trong phiên triển khai.

## File thay đổi

Backend mới gồm `mtf_market.py`, `entry_engine.py`, `trade_plan.py`, `position_sizing.py`, `autonomous_bot.py`, `bot_store.py`, `bot_observations.py`, `shadow_execution.py`, `broker_journal.py`, `trade_review.py`, `strategy_versions.py`, `learning_engine.py`, `real_research.py` và `bot_api.py`. Tích hợp vào `demo_ledger.py`, `demo_worker.py`, `quad_market.py`, `quad_worker.py`, `quad_diagnostics.py`, `real_market_worker.py` và `main.py`.

Frontend mới gồm `bot-types.ts`, `bot-client.ts`, `bot-control-panel.tsx`, `entry-workspace.tsx`, `risk-calculator.tsx`, `trade-review.tsx`, `learning-studio.tsx`, `learning-types.ts` và `bot-chart-overlay.tsx`. Tích hợp vào `quad-terminal.tsx` và `globals.css`.

Kiểm thử và công cụ gồm `backend/tests/test_autonomous_bot.py`, `backend/tests/test_quad.py`, `frontend/tests/bot-lab.test.cjs`, `scripts/acceptance-bot-lab-api.py`, `scripts/acceptance-bot-lab-browser.mjs`, `scripts/benchmark-bot-lab.py`. Cập nhật `.gitignore`, README, `docs/TEST_RESULTS.md` và tài liệu này. Bổ sung `docs/bot-lab-benchmark.json` cùng năm ảnh trong `docs/images/bot-lab`.
