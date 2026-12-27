# Bàn giao Trading Studio V3

## Phạm vi

Nhánh `main`, commit nền `679f5b7`. Các thay đổi V3 đang ở working tree, chưa commit hoặc push. Không triển khai, không thay đổi tài khoản MT5 và không gửi lệnh broker.

Bốn phương pháp Wyckoff, SMC, Elliott và Hybrid dùng ba phong cách Scalping, Intraday, Swing. Mỗi phong cách có khung thời gian, thời hạn, điều kiện phiên và quản trị riêng. Compare Styles nghiên cứu 12 tổ hợp với vốn ảo riêng. Giao diện hiển thị lý do chờ, kế hoạch, quản trị vị thế và lịch sử. Chế độ REAL vẫn chỉ đọc. Khởi động không tự arm bot.

Các phiên bản chính gồm `multi-style-3.0`, `scalp-lab-1.0`, `intraday-lab-1.0`, `swing-lab-1.0` và `position-management-1.0`. Đây là các quy tắc thử nghiệm, chưa có bằng chứng sinh lời.

## Kết quả xác minh

- Backend Windows chạy `python -m unittest discover -s backend/tests -q` với `PYTHONPATH` trỏ tới `backend` và `STUDIO_STATE_DIR`, `DATABASE_URL` trỏ tới thư mục và SQLite tạm riêng. Kết quả 218 test, OK.
- Frontend chạy `npm run build` trong bản sao tạm. Next.js 16.5.1 hoàn tất build và kiểm tra TypeScript.
- Docker chạy `docker compose -p trading-v3-verify -f compose.yaml build api`. Build thành công. Container tạm không có mạng khởi tạo API, nhận 3 phong cách, 12 tổ hợp và 40 route. Đây là kiểm tra khởi tạo, chưa phải backtest 12 tổ hợp trên dữ liệu thị trường.
- Windows có SDK MetaTrader5 5.0.6231. Kiểm tra SDK khi chưa kết nối trả `No IPC connection`. Chưa xác minh được kết nối native với tài khoản broker trong lần bàn giao này. Lệnh kiểm tra native bằng terminal tạm bị môi trường chặn. Không có lệnh giao dịch nào được gửi.
- Chưa có bộ quote và lịch phiên có thời điểm nguồn xác minh phù hợp để chạy backtest thực. Không dùng dữ liệu synthetic làm kết quả thị trường. Các test sử dụng fixture và broker giả lập không chứng minh hiệu quả giao dịch.

Có thể chạy lại regression trong cửa sổ PowerShell riêng từ thư mục dự án

```powershell
$env:PYTHONPATH = (Resolve-Path backend).Path
$env:STUDIO_STATE_DIR = Join-Path $env:TEMP ('studio-v3-tests-' + [guid]::NewGuid())
$env:DATABASE_URL = 'sqlite:///' + (Join-Path $env:STUDIO_STATE_DIR 'studio.sqlite').Replace('\', '/')
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -q
```

Trong bản sao frontend riêng, chạy `npm ci` rồi `npm run build`. Docker smoke sử dụng container tạm với `--network none` và không gắn volume dữ liệu Studio.

## Chạy trên Windows

1. Mở Docker Desktop. Trong thư mục dự án chạy `Start Trading Studio.cmd` hoặc dùng launcher đang cài theo [README](../README.md).
2. Mở http://localhost:3100 cho chế độ Windows MT5. Kiểm tra cả bốn worker, thời gian tick, trạng thái tài khoản và nguồn dữ liệu. Giữ cấu hình và database hiện có.
3. Trong Bot Control của từng terminal, chọn Scalping, Intraday hoặc Swing. Chọn đơn vị tiền tài khoản hoặc phần trăm equity và nhập ngân sách rủi ro. Lưu cấu hình bằng Save / Apply.
4. Chọn Shadow để theo dõi mô phỏng. Dùng Compare Styles để so sánh các tổ hợp. Kiểm tra nguồn chi phí, lịch phiên, số mẫu và lý do bị chặn. Không cần mở 12 terminal.
5. Với tài khoản DEMO đã xác minh, xem các điều kiện và phê duyệt phiên bản trước khi Arm Demo và Start. Nếu thiếu bằng chứng, bot giữ trạng thái chặn. Pause khi muốn dừng mở lệnh mới. Xem Bot Journal để kiểm tra trạng thái vị thế.

Xem [hướng dẫn đa phong cách](MULTI_STYLE_TRADING.md) về lịch phiên, dữ liệu replay, chi phí và giới hạn. Scalping cần quote mới và đủ mẫu spread. Swing cần D1/W1 và lịch phiên đã xác minh. Tất cả phong cách cần bằng chứng chi phí phù hợp để phê duyệt. Mất kết nối hoặc gap có thể khiến lệnh thoát không thực hiện đúng thời điểm dự kiến.

## Phần còn cần nghiệm thu

- Kết nối native chỉ đọc với MT5 đã đăng nhập, xác minh đồng hồ, lịch ngày nghỉ và dữ liệu từng symbol.
- Thu thập quote Bid/Ask, lịch phiên và chi phí broker có nguồn kiểm chứng. Chạy replay và holdout trên dữ liệu đó trước khi đánh giá hiệu quả.
- Kiểm tra thủ công UI với bốn worker đang kết nối và thử vòng đời lệnh trên demo khi được cho phép. Các bài test hiện tại không gửi lệnh broker.

## Danh sách file thay đổi

Danh sách bên dưới phản ánh working tree tại thời điểm bàn giao. `M` là sửa và `??` là file mới.

```text
 M README.md
 M backend/app/auto_cost_model.py
 M backend/app/auto_mtf.py
 M backend/app/autonomous_bot.py
 M backend/app/bot_api.py
 M backend/app/bot_store.py
 M backend/app/broker_journal.py
 M backend/app/candidate_policy.py
 M backend/app/clock_reference.py
 M backend/app/demo_worker.py
 M backend/app/entry_engine.py
 M backend/app/exit_planner.py
 M backend/app/instrument_profile.py
 M backend/app/learning_engine.py
 M backend/app/main.py
 M backend/app/mtf_market.py
 M backend/app/position_sizing.py
 M backend/app/price_reaction.py
 M backend/app/quad_worker.py
 M backend/app/real_market_worker.py
 M backend/app/shadow_execution.py
 M backend/app/strategy_versions.py
 M backend/app/strategy_zones.py
 M backend/app/time_basis_verification.py
 M backend/app/trade_plan.py
 M backend/app/trade_review.py
 M backend/tests/test_studio.py
 M backend/tests/test_time_mapping.py
 M frontend/app/bot-chart-overlay.tsx
 M frontend/app/bot-control-panel.tsx
 M frontend/app/bot-types.ts
 M frontend/app/entry-workspace.tsx
 M frontend/app/learning-studio.tsx
 M frontend/app/page.tsx
 M frontend/app/quad-terminal.tsx
 M scripts/import-broker-cost-schedule.py
?? backend/app/demo_position_adapter.py
?? backend/app/management_research.py
?? backend/app/position_manager.py
?? backend/app/session_calendar.py
?? backend/app/style_replay.py
?? backend/app/style_research.py
?? backend/app/style_rules.py
?? backend/app/trading_styles.py
?? backend/app/validation_splits.py
?? backend/tests/test_multi_style.py
?? docs/MULTI_STYLE_TRADING.md
?? docs/V3_HANDOVER.md
?? frontend/app/style-replay.tsx
?? scripts/import-broker-calendar.py
```
