# Forex Trading Studio v0.3

## Quick Start Windows

1. Cài Python 3.12 x64, Node.js và Docker Desktop. Tạo `.venv`, cài `backend/requirements-windows.txt` và chạy `npm ci` trong `frontend` một lần.
2. Cài bốn MT5 portable riêng. Đăng nhập demo hoặc dùng Investor Password cho profile REAL chỉ đọc trong MT5.
3. Điền `mt5/demo.config.json` và `.env.windows` trên máy. Không đưa mật khẩu MT5 vào file.
4. Mở Docker Desktop, double-click **Start Trading Studio.cmd**.
5. Dashboard tự mở. Kiểm tra 4/4 worker ở read-only. Có thể đóng browser hoặc thu nhỏ launcher.
6. Dùng **Stop Studio** khi ngừng sử dụng. PostgreSQL và các terminal MT5 vẫn chạy.

Xem [hướng dẫn launcher](docs/WINDOWS_LAUNCHER.md) để xử lý lỗi và chạy thủ công. Sau khi khởi động, dùng **Account** cạnh từng terminal để thêm, xác minh hoặc chuyển profile demo và market data. Xem [Account Manager](docs/ACCOUNT_MANAGER.md) để đăng ký MT5 và đăng nhập lần đầu.

Command Center gồm bốn biểu đồ Wyckoff, SMC, Elliott Wave và Hybrid. Dự án hỗ trợ nghiên cứu, backtest, walk-forward và MT5 trên Windows với DEMO và REAL_READ_ONLY. Tài khoản REAL chỉ cung cấp dữ liệu thị trường. Mọi lệnh thật đều bị chặn. Các chiến lược là mô hình quy tắc định lượng để nghiên cứu, chưa xác nhận lợi nhuận. Không đưa API ra Internet.

Xem [Autonomous Bot Lab V1](docs/AUTONOMOUS_BOT_LAB.md) để sử dụng Entry Scanner, Risk, Shadow, Bot Journal và Learning Studio, cùng kết quả nghiệm thu.

Xem [Trading Studio V3](docs/MULTI_STYLE_TRADING.md) để chọn phong cách, so sánh Shadow và kiểm tra yêu cầu lịch phiên, chi phí.

Xem [Shadow và entry nghiên cứu V3.6](docs/SHADOW_ENTRY_INTELLIGENCE_V3_6.md) để đọc kết quả kiểm tra bốn terminal, sử dụng Entry Funnel và so sánh các biến thể trong replay. Biến thể mới chỉ dành cho Observe/Shadow.

## Strategy Signals và Insight

Mỗi terminal hiển thị BUY, SELL hoặc WAIT từ engine tương ứng trên nến đã đóng. Chọn **Insight** để xem điều kiện, bằng chứng, mức giá, tham số và trạng thái thực thi riêng. Tín hiệu có thể là Last known khi feed cũ. Insight không bật giao dịch. Xem [hướng dẫn và quy tắc](docs/SIGNAL_INSIGHT.md).

## Hai chế độ chạy

### Docker Research Mode

Từ thư mục dự án, với các tiến trình Windows đã dừng

```powershell
docker compose -f compose.yaml up -d --build
```

Mở http://localhost:3000. PostgreSQL, FastAPI và Next.js chạy trong Docker. Chế độ này chỉ dùng nghiên cứu và backtest. Start MT5 bị từ chối. Dữ liệu synthetic được ghi nhãn rõ trong Historical research. Có thể nhập CSV MT5 ở Market Data với múi giờ, point và cơ sở giá phù hợp.

### Windows MT5 Demo và Market Data

PostgreSQL chạy trong Docker. API, giao diện và bốn worker chạy trực tiếp trên Windows, cùng sử dụng thư mục `backend/data/demo`. Không chia sẻ SQLite WAL qua bind mount Docker Desktop. Giữ nguyên project Compose và volume `forex_db`.

Từ thư mục dự án

```powershell
docker compose stop api web
docker compose -f compose.yaml -f compose.windows.yaml up -d postgres
docker compose -f compose.yaml -f compose.windows.yaml exec -T postgres pg_isready -U studio -d forex_studio
```

Không dùng `docker compose down -v`. Port PostgreSQL 55432 chỉ bind vào 127.0.0.1. Nếu chuyển từ một cài đặt khác, hãy dùng đúng tên project và volume hiện có.

Cài Python 3.12 64-bit và Node.js, sau đó chạy

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-windows.txt
Set-Location frontend
npm ci
Set-Location ..
```

Tạo `.env.windows` từ `.env.windows.example` nếu chưa có. Điền mật khẩu PostgreSQL **hiện có**, đã mã hóa URL, trong kết nối tới 127.0.0.1:55432. Không in URL ra log hoặc đưa lên Git. File này không chứa mật khẩu MT5.

### Chuẩn bị MT5

Tạo bốn bản cài MT5 portable ở bốn thư mục riêng. Mỗi terminal cần một tài khoản **demo** riêng, đăng nhập trực tiếp qua giao diện MT5. Kiểm tra Open Data Folder trỏ về thư mục cài đặt tương ứng. Giữ terminal demo tách biệt với terminal REAL chỉ đọc.

Sao chép `mt5/demo.config.v0.3.example.json` thành `mt5/demo.config.json` nếu chưa có. Điền bốn đường dẫn `terminal64.exe`, login demo, server, symbol đúng hậu tố và timeframe. Xác minh point, volume step, giới hạn lot, fill mode, stop level và các giới hạn risk theo broker. Giá trị trong ví dụ cần được kiểm tra trước khi dùng. Không lưu mật khẩu MT5 trong file hay Git.

Launcher tự quản lý API, web và bốn worker. Chạy thủ công bằng PowerShell khi cần chẩn đoán và bảo đảm Studio chưa chạy.

```powershell
.\scripts\run-windows.ps1 -Role api
.\scripts\run-windows.ps1 -Role web
.\scripts\run-windows.ps1 -Role wyckoff
.\scripts\run-windows.ps1 -Role smc
.\scripts\run-windows.ps1 -Role elliott
.\scripts\run-windows.ps1 -Role hybrid
```

Mở http://localhost:3100 → Command Center → MT5 Terminals. Script luôn khởi động worker ở chế độ read-only. Kiểm tra bốn kết nối, storage khớp, heartbeat, thời gian tick UTC, bid/ask, spread và nến đã đóng. Khi thị trường đóng cửa, tick có thể cũ. Giao diện đánh dấu feed cũ và không cho Start.

### Dùng dữ liệu tài khoản REAL

Đăng ký một MT5 portable riêng bằng **Register MT5**. Trong Account Manager, thêm profile **REAL MARKET DATA** với login, server, terminal và symbol chính xác. Mở MT5 và đăng nhập trực tiếp bằng Investor Password. Chọn **Verify & Connect**. Studio không nhận mật khẩu, không đổi login của reader và chỉ hiển thị mã broker cung cấp. Xem [Account Manager](docs/ACCOUNT_MANAGER.md).

### Bật demo có điều kiện

Chỉ sau khi người vận hành xác minh đủ bốn tài khoản demo độc lập, thông số broker, risk guard, order_check, SL/TP và đối chiếu intent, mới cân nhắc dừng worker read-only rồi khởi động thủ công với `--arm-demo`. Đặt cùng `STUDIO_STATE_DIR` và `STUDIO_RUNTIME_MODE` như script. Worker vẫn khởi động ở Pause. Start trên dashboard chỉ được phép khi API kiểm tra đủ điều kiện. Start All yêu cầu bốn tài khoản độc lập, cùng symbol, timeframe và nến đóng.

Ví dụ cho một slot, chỉ thực hiện sau nghiệm thu trên

```powershell
$Root = (Resolve-Path .).Path
$env:STUDIO_STATE_DIR = Join-Path $Root "backend\data\demo"
$env:STUDIO_RUNTIME_MODE = "WINDOWS_MT5_DEMO"
Set-Location (Join-Path $Root "backend")
& (Join-Path $Root ".venv\Scripts\python.exe") -m app.demo_worker --slot wyckoff --config (Join-Path $Root "mt5\demo.config.json") --arm-demo
```

Lặp lại trong cửa sổ riêng cho từng slot đã xác minh.

Pause chặn yêu cầu mới, không đóng vị thế đang tồn tại. SL/TP đã đặt tại broker vẫn hoạt động. Nếu kết quả gửi chưa rõ, slot bị khóa để đối chiếu SQLite intents với lịch sử broker. Không xóa ledger, intents hoặc journal để mở khóa. Nếu có lock cũ, xác minh tiến trình đã dừng trước khi xử lý. Không tự gửi lệnh khi nghiệm thu kết nối.

Tuổi tick bao gồm thời gian thị trường không có tick. Tuổi phản hồi API → UI được ước tính bằng đồng hồ máy và phụ thuộc đồng bộ đồng hồ.

## Kiểm thử

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m unittest discover -s tests
Set-Location ..\frontend
npm run typecheck
npm run build
Set-Location ..
```

Xem `docs/TEST_RESULTS.md` cho kết quả thực tế và các mục chưa xác minh với broker. API chẩn đoán gồm `/api/demo/runtime`, `/api/demo/status` và `/health`.

## Kiến trúc

- `backend/app/advanced.py` và `strategies.py` chứa các chiến lược.
- `backend/app/bracket.py` và `backtest.py` xử lý mô phỏng lịch sử. OHLC không xác định thứ tự tick thực tế, phí hay trượt giá của broker.
- `backend/app/demo_worker.py` kết nối MT5 trên Windows, kiểm tra demo và risk trước mọi yêu cầu.
- `backend/app/demo_state.py` quản lý IPC atomic và heartbeat. `demo_ledger.py` lưu intent bền vững.
- `frontend/app/command-center.tsx` hiển thị bốn biểu đồ và trạng thái worker.
- `docs/BACKEND_V03.md` mô tả API và mô hình nghiên cứu.

## Quad MT5 Terminal

Command Center có bốn workspace độc lập, danh mục broker, biểu đồ MT5, lựa chọn runtime và đồng bộ. Xem [hướng dẫn Quad Terminal](docs/QUAD_TERMINAL.md) để cấu hình hồ sơ rủi ro theo mã, sử dụng countdown và kiểm tra SSE.

Xem [Vùng dự báo và phản ứng giá](docs/PREDICTIVE_REACTIONS.md) để đọc quy tắc nghiên cứu, replay, kết quả đo và ảnh kiểm thử.

Xem [Broker-aware Execution V3.2](docs/BROKER_AWARE_EXECUTION_V3_2.md) để kiểm tra spread, lịch phiên, KPI và trạng thái Bot Control.
See [Automatic Broker Calendar V3.3](docs/AUTOMATIC_BROKER_CALENDAR_V3_3.md) for
calendar synchronization, indicator setup and source-access limitations.
Xem [Broker Calendar Resilience V3.4](docs/BROKER_CALENDAR_RESILIENCE_V3_4.md)
để nhập nguồn HTML, kiểm tra lịch nghiên cứu và quá trình làm nóng spread.
Xem [Native MT5 Demo Session V3.5](docs/NATIVE_MT5_DEMO_SESSION_V3_5.md)
để dùng phiên tuần MT5 cho nghiên cứu và chính sách Demo thử nghiệm.
