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

## Quad MT5 Terminal — Windows, 2026-12-26

| Hạng mục | Kết quả |
| --- | --- |
| Backend regression và Quad | PASS, 66/66 unittest |
| Frontend | PASS, typecheck, production build và 3 test countdown/feed |
| Windows native | PASS, bốn worker kết nối demo chỉ đọc, mỗi slot trả 300 nến đóng và nến index 0 |
| Chọn mã qua Next.js rewrite | PASS, bốn lựa chọn độc lập, đồng bộ XAUUSD M15, khôi phục XAUUSD H1 |
| SSE qua Next.js | PASS, HTTP 200, streaming không chờ hết response |
| Docker Research | PASS, build API/web, health PostgreSQL, runtime RESEARCH_ONLY và demo control tắt |
| Dữ liệu nghiên cứu | PostgreSQL sau kiểm thử có 1 dataset và 5 backtest, khớp số đã ghi trước đó |
| Giao dịch | Không gửi lệnh broker; bốn worker giữ read-only, không arm |

### Đo SSE cục bộ

Mẫu 20 giây qua Next.js, 40 bản tin tick tăng dần và khoảng 204 KB dữ liệu. Feed broker đang stale nên đây là các bản tin heartbeat của market, không phải tick mới. Không dùng kết quả này để chứng minh độ trễ thị trường mở.

| Đo | p50 | p95 | Max |
| --- | ---: | ---: | ---: |
| Worker publish → API | 110,5 ms | 198 ms | 209 ms |
| API → HTTP client | 3,8 ms | 8,5 ms | 9,7 ms |
| Worker receive → HTTP client | 116 ms | 206,8 ms | 218,7 ms |

Trong khoảng 20,9 giây, nhóm API/web/worker và tiến trình Python/Node con dùng 1,66 giây CPU, trung bình 0,08 lõi, tổng working set 430,5 MiB. Không tính MT5, PostgreSQL, Docker hoặc supervisor. Số liệu không bao gồm thời gian render trình duyệt.

### Chưa xác minh

- Feed lúc thị trường mở, đối chiếu tối thiểu 100 nến và Bid/Ask với giao diện MT5 native, countdown tại ranh giới phiên, latency tick thật và latency render vẫn cần nghiệm thu trực tiếp.
- Không kiểm tra được thao tác giao diện và viewport bằng Windows Computer Use. Helper báo không ghi được kernel assets sau khi thử khởi tạo lại. Typecheck, test logic và production build đã chạy.
- D1 chưa có lịch đóng phiên broker được xác minh. Có thể xem và phân tích, Start bị khóa. Với khoảng nghỉ hoặc chưa xác nhận khoảng nến, countdown và Start cũng bị khóa.
- Không thử order_send trên broker, không kiểm thử lệnh thật hoặc thay đổi tài khoản MT5.

### Tệp thay đổi

- `backend/app/quad_market.py`, `quad_worker.py` quản lý dữ liệu, thế hệ lựa chọn và vòng lặp MT5.
- `backend/app/demo_worker.py`, `demo_state.py`, `main.py` nối worker, trạng thái và API/SSE.
- `frontend/app/quad-terminal.tsx`, `quad-time.ts`, `command-center.tsx`, `globals.css` cung cấp workspace, biểu đồ và điều khiển.
- `backend/tests/test_quad.py`, `test_windows_runtime.py`, `frontend/tests/quad-time.test.cjs` kiểm tra hồi quy và hành vi mới.
- `scripts/benchmark-quad.py`, `README.md`, `docs/QUAD_TERMINAL.md`, `docs/TEST_RESULTS.md` bổ sung đo đạc và hướng dẫn.

Không thay đổi cấu hình MT5, schema nghiên cứu, dữ liệu PostgreSQL hay launcher.
