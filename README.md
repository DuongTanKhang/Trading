# Trading — Forex Trading Studio v0.3 — DEMO ONLY

Bản nâng cấp backend từ ZIP v0.2. Đọc docs/BACKEND_V03.md để biết API và quy trình nghiệm thu mới. Đây là source project nghiên cứu và kiểm thử demo, **không hỗ trợ tài khoản tiền thật**, chưa phải bot thương mại đã xác nhận lợi nhuận. Không dùng trên tài khoản thật. Không public API ra Internet.

## 1. Có gì mới
- Command Center bốn khung chart: Wyckoff, SMC, Elliott Wave, Hybrid.
- Mỗi phương pháp có engine độc lập, tín hiệu chỉ dùng nến đã đóng. Hybrid là đồng thuận 2/3 không có phiếu ngược, không cộng lợi nhuận của ba bot.
- Backtest riêng hoặc chạy cả bốn cùng dữ liệu/holdout, vốn và phí giả định; lưu lại lịch sử, xuất CSV.
- Chế độ MT5 Demo: dự kiến 4 terminal Windows riêng và 4 account demo khác nhau, mỗi worker chạy riêng; đọc nến/giá/spread/account, hiện trạng thái trên dashboard, ghi journal. Worker mặc định read-only, phải bật cờ cục bộ và Start trên dashboard mới cho phép gửi yêu cầu demo.
- Risk guard: đúng account demo + login + server, dữ liệu mới, spread, margin, drawdown, stop/take, giới hạn lot, ước tính khoản lỗ tại stop (không bao gồm gap/phí/trượt giá), một vị thế tối đa mỗi tài khoản chuyên dụng, chặn trường hợp trạng thái broker không chắc chắn.
- Không gửi lệnh thật. Không hỗ trợ chuyển account qua API. Không tự retry lệnh mơ hồ. Không tự chạy lại sau restart.

**Giới hạn quan trọng:** các phương pháp đang là bộ quy tắc định lượng MVP để nghiên cứu, không phải bản tái hiện đầy đủ cách phân tích chủ quan của Wyckoff/ICT/Elliott. API, unit tests, frontend build và Docker Compose đã được kiểm tra cục bộ trên Windows; MT5 thật, live feed và gửi lệnh broker chưa được chạy. Bản này chưa bảo đảm khớp lệnh demo và không hứa lợi nhuận. Đọc docs/CODEX_PROMPT.md trước khi bật demo.

## 2. Chạy app trên Windows, chưa cần MT5
Giải nén ZIP vào thư mục riêng (không nhập chung với GEME). Giữ PowerShell mở ở thư mục forex-studio. Cần Python 3.12 64-bit và Node.js phù hợp Next.js.

PowerShell 1:
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-windows.txt
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
PowerShell 2 từ thư mục forex-studio:
```powershell
cd frontend
npm ci
npm run dev
```
Mở http://localhost:3000. Nếu GEME dùng port 3000, chạy `npx next dev --hostname 127.0.0.1 --port 3100` và mở http://localhost:3100. Backend mặc định 8000. Không dùng uvicorn --host 0.0.0.0 / không mở firewall.

Tab Command Center → Historical research → chọn synthetic dataset → Run all 4. Dữ liệu synthetic được ghi rõ; kết quả không phải backtest thị trường thật. Dùng Market Data nhập CSV MT5 đúng múi giờ (API v0.3 hỗ trợ tick_volume, quy đổi spread points nếu khai point; dùng đúng bid/mid ở Command Center), rồi chạy holdout trên cùng dữ liệu. Ở Backtesting Lab chọn từng chiến lược để cấu hình tham số và xuất CSV. Bản demo trên MT5 cần nguồn lịch sử đủ dài, không dùng synthetic.

## 3. Chuẩn bị 4 demo terminal riêng
Dùng 4 demo account cùng broker/mã/loại tài khoản/vốn ban đầu/đòn bẩy để so sánh; tạo 4 cài đặt terminal độc lập, ví dụ C:\MT5-Demo-01 ... 04, chạy portable; đăng nhập qua UI MT5 từng terminal bằng tài khoản demo. Không cung cấp mật khẩu trong chat, .env, JSON hay Git. Không đăng nhập hoặc chuyển sang tài khoản thật trong bất cứ terminal dành riêng nào. Terminal phải có vị trí dữ liệu riêng, kiểm tra bằng Open Data Folder.
- Copy `mt5/demo.config.v0.3.example.json` thành `mt5/demo.config.json`; nhập đúng 4 terminal_path, 4 login demo, server, symbol thực (broker có thể có hậu tố), timeframe. Chọn fill_mode theo symbol/broker. Các giá trị lot/spread/stops/risk trong example chỉ là dữ liệu cấu hình mẫu, phải xác minh trên demo trước khi sử dụng. Login 0 không hợp lệ và phải đổi.
- Khởi động trước ở chế độ read-only, **không có --arm-demo**. PowerShell 3–6, mỗi cửa sổ chạy một slot. Từ thư mục forex-studio:
```powershell
cd backend
..\.venv\Scripts\python.exe -m app.demo_worker --slot wyckoff --config ..\mt5\demo.config.json
```
Lặp lại với `smc`, `elliott`, `hybrid`. Không chạy 2 worker cùng slot. Worker dùng account đã đăng nhập trong terminal, không nhận password và không gọi login tự động. Nếu trạng thái BLOCKED, kiểm tra terminal/demo identity/quote history trước. Giữ backend và workers dùng cùng thư mục data/demo mặc định; không trộn Docker path và Windows path.

Dashboard → MT5 Demo: 4 connections, last bar UTC, spread points, tick age, balance, equity, position count, annotations và trạng thái. Nếu 4 feed khác timestamp, hiện Not synchronized. Đồng bộ bar không đồng nghĩa khớp giá.

## 4. Forward test demo có điều kiện
Chỉ sau khi Codex thực hiện checklist ở docs/CODEX_PROMPT.md trên Windows (kiểm tra tất cả 4 account, risk guard, đơn vị point, stop levels, fill mode, order_check, reconcile). Không có terminal demo trong môi trường build cloud nên đường gửi lệnh chưa chạy thật.
- Dừng worker read-only Ctrl+C, xác minh không còn tiến trình/position ngoài mong muốn. Nếu có lock cũ, kiểm tra chắc chắn không còn process trước khi bỏ data/demo/<slot>.lock.
- Mỗi worker cần cờ `--arm-demo` khi khởi động; ngay cả có cờ này worker vẫn mặc định Pause. Chỉ người vận hành tự chọn Start từng bot (hoặc Start all demo trong dashboard). Cấm bật giao dịch tự động khi chưa nghiệm thu Windows.
- Bot chỉ thử lệnh demo trên chuyển đổi tín hiệu mới trong 30 giây sau khi nến đóng, với giá bid/ask của broker và SL/TP theo cấu hình. Chỉ mở khi cả tài khoản không có vị thế/lệnh chờ. Lệnh hiện ở MT5 demo. Bản v0.3 thoát bằng SL/TP broker; **không tự đóng/đảo chiều theo tín hiệu**. Command Center chạy bracket_v1 theo cùng nguyên tắc trigger/SL/TP, còn Backtesting Lab legacy vẫn dùng target-state. Bracket OHLC không mô phỏng chính xác tài khoản leverage, margin, phí broker hay tick khớp, nên không coi là parity hoàn toàn.
- Pause/Stop chặn lệnh mới, không đóng vị thế hiện có; SL/TP broker vẫn hoạt động. Ctrl+C tắt worker và chặn yêu cầu mới; kiểm tra vị thế bằng MT5. Không hiểu Pause là đóng tất cả.
- Kết quả không chắc chắn/partial fill sẽ lock slot, không thử lại. Kiểm tra MT5 history/positions và audit tại backend/data/demo/<slot>.audit.jsonl; không xóa ledger để né risk. Đối chiếu bằng SQLite intents (RESERVED/SENDING/UNKNOWN/FILLED/RECONCILED), không retry. Hệ thống chỉ tự xác nhận khi tìm thấy đúng comment, magic, symbol và toàn bộ volume duy nhất trong deal history; còn lại giữ khóa. Tài khoản/terminal mismatch làm bot dừng. Dừng cả 4 nếu không đồng nhất hoặc feed stale. Không dùng account có lệnh thủ công khác.

## 5. Linux / macOS / Docker nghiên cứu
Chỉ dành cho API, giao diện nghiên cứu và backtest. `docker compose up -d --build` khởi động API, PostgreSQL và giao diện. Cục bộ đã kiểm tra build và health; cổng được bind vào 127.0.0.1. MetaTrader5 Python bridge phải chạy Windows ngoài Docker.
MT5 native export: Market Watch → Symbols → Bars → Request → Export. ExportDemoHistory.mq5 vẫn là tùy chọn đọc-only, chưa compile.

## 6. File guide
- backend/app/advanced.py — 4 engine nghiên cứu có causal confirmation
- backend/app/strategies.py, backtest.py — engine trước đó và registry; lịch sử/chi phí
- backend/app/demo_worker.py — demo worker adapter, chỉ Windows với MetaTrader5
- backend/app/demo_state.py — IPC state, pause control, journal; chỉ local
- frontend/app/command-center.tsx — 4 chart, controls, comparison, account status
- docs/CODEX_BACKEND_V03.md — prompt mới để nghiệm thu backend; docs/CODEX_PROMPT.md — kế hoạch v0.2 (lịch sử)
- docs/TEST_RESULTS.md — kết quả đã xác minh, không giả lập kết nối demo

