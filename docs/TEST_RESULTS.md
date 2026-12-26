# v0.3 verification

## Windows launcher verification

- Backend unittest 53/53 PASS, including thirteen launcher tests for locking, PID reuse, credential masking, configuration, safe arguments and sanitized status.
- Frontend typecheck and production build PASS.
- Windows read-only supervisor smoke reached READY. Four MT5 workers reported connected with matching storage. All four feeds were stale and unarmed. No broker orders were sent.
- PostgreSQL counts remained 1 dataset and 5 backtests. Managed processes stopped after the smoke. PostgreSQL remained running.
- Browser opening and interactive Tkinter controls were not verified in the automated smoke. The browser launch was mocked.
- Docker Research switching, forced crash, sleep/resume and orphan recovery require further interactive acceptance.

## Windows MT5 runtime separation

| Kiểm tra | Kết quả |
| --- | --- |
| Backend regression và test runtime trên Windows | PASS, 40/40 |
| Storage ID, heartbeat, tick cũ, state lệch, atomic write, lock trùng | PASS bằng test tự động |
| Runtime gate, Origin/header, bốn tài khoản độc lập, đồng bộ nến, reconciliation | PASS bằng test tự động |
| MT5 read-only và bảo toàn ledger | PASS với MT5 giả lập, không gửi lệnh broker |
| PowerShell parser và Compose config | PASS |
| Frontend typecheck và production build | PASS |
| Windows API và Next.js trên 8000/3100 | PASS qua HTTP, API báo 4 slot chưa kết nối |
| Docker Research Mode | PASS, health và Next.js rewrite hoạt động, Start trả 403 |
| PostgreSQL health và SQLAlchemy | PASS, 1 dataset và 5 backtest trước/sau đổi runtime |
| SQLite có sẵn | PASS, SHA-256 không đổi |
| Browser smoke trên localhost:3100 | NOT TESTED, trình duyệt từ chối quyền truy cập |
| Độ trễ feed broker và API → UI với phiên MT5 thực | NOT TESTED, chưa có feed broker; UI hiển thị tuổi tick và tuổi phản hồi ước tính theo đồng hồ |
| Bốn terminal MT5 và feed broker thực | NOT TESTED, chưa có cấu hình tài khoản demo hợp lệ |
| order_check, SL/TP và reconciliation với broker thực | NOT TESTED, không gửi lệnh broker |

Đã sao lưu PostgreSQL dạng custom dump vào thư mục work bên ngoài repository trước khi đổi runtime. File `.env.windows` cục bộ dùng credential PostgreSQL hiện có. Bản `mt5/demo.config.json` mới được sao chép từ ví dụ khi chưa có, vẫn cần người vận hành điền tài khoản demo. Các file này được Git bỏ qua.

Nguyên nhân là API trong Docker và worker Windows đọc hai filesystem khác nhau. Docker chỉ phục vụ nghiên cứu. API và worker Windows dùng chung đường dẫn tuyệt đối, kiểm tra định danh storage và heartbeat. Start bị chặn khi thiếu điều kiện. Worker khởi động read-only và Pause.

Để chạy hai chế độ, xem phần **Hai chế độ chạy** trong README. Không chạy `down -v` và không xóa ledger để xử lý lỗi.
- Backend: 30/30 unittest tests passed with isolated SQLite and simulated broker object. Original tests plus causal prefix/mirror impulse, delayed pivot, MT5 tick-volume/spread importer, bracket gap/SL+TP ordering/fees/short/risk/holdout, four-strategy compare, disjoint walk-forward, durable intent uniqueness, real-account rejection, daily loss, simulated demo response/reconciliation/no duplicate and denied/unarmed control.
- Frontend v0.3 typecheck and production build verified; historical comparison points to bracket API. See final smoke note below.
- No actual MT5 connection or broker request. Windows terminal package, four accounts, broker execution/reconciliation against actual history, long-running risk and strategy correctness on real OHLC/ticks remain unverified. Mock broker test is not a live demo test.
- Engine patterns are formalized candidate approximations, not all discretionary variants; tick volume is broker proxy. Bracket OHLC model conservative but cannot infer exact tick order, leverage/FX account conversion or true broker fill price. Max drawdown sampled by closed bars; gap can exceed configured risk.

- HTTP smoke through Next.js rewrite: engine v0.3, Command Center HTML, four bracket results and four correctly offline demo slots PASS. Browser click-through still not verified.

## Local Windows acceptance (2026-12-25)
- Backend: 30/30 unittest tests passed on Windows with Python 3.12.10, isolated SQLite and simulated broker. The test module now disposes its SQLAlchemy engine before temporary-file cleanup to avoid a Windows SQLite file-lock warning.
- Frontend: `npm ci`, `npm run typecheck` and `npm run build` passed with the v0.3 package.
- Docker Compose: API and frontend images built, PostgreSQL/API health checks passed, and `GET /health`, `GET /api/research/engine`, `/docs`, and the Next.js API rewrite returned HTTP 200. Engine version was 0.3.0.
- Existing PostgreSQL volume was reused. Dataset count remained 1 and legacy backtest count remained 5. The existing local SQLite file hash was unchanged. No actual MT5 config was present, and the v0.2 MT5 example was retained alongside a separately named v0.3 example.
- No live MT5 terminal, account, broker feed, or broker request was used. Existing-data smoke checks were read-only.
