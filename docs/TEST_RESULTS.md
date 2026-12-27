# Signal Insight tiếng Việt — Windows, 2026-12-26

| Hạng mục | Kết quả |
| --- | --- |
| Frontend | PASS, `npm run typecheck` và `npm run build` |
| Unit frontend | PASS, 10/10 kiểm thử, gồm fixture Wyckoff, SMC, Elliott, Hybrid, lifecycle và định dạng giá |
| Backend | PASS, `python -m unittest discover -s tests -q`, 123/123, gồm parity engine |
| Chrome headless | PASS, bốn dialog, lịch sử, accordion kỹ thuật, mobile 390px, focus và Escape |
| Biểu đồ | PASS, mở 3 bản ghi lịch sử trong dữ liệu cục bộ và đánh dấu 3 nến xác nhận |
| Giao dịch | Không gửi lệnh, các worker giữ trạng thái read-only trong lúc kiểm tra |

Kiểm tra Chrome dùng frontend production cục bộ trên cổng 3101 và API đang chạy. Số bản ghi có thể thay đổi theo dữ liệu.

## MT5 Real Market Data và Multi-Account Read-Only — Windows, 2026-12-26

## Nguyên nhân và thay đổi

Worker cũ chỉ chấp nhận DEMO và có thể gọi saved-demo login khi identity khác. Profile REAL nay dùng reader riêng, không có API giao dịch hoặc login. Demo vẫn giữ require_demo và từ chối tự đổi một phiên REAL. Profile cũ được mặc định DEMO, không tự chuyển loại.

Các phần chính nằm ở backend/app/real_market_worker.py, worker_common.py, account_manager.py, account_routes.py, demo_state.py, main.py, signal_api.py, demo_worker.py và quad_worker.py. Launcher dispatch theo profile qua scripts/launcher_core.py và account_switch.py. Giao diện Account Manager và Quad Terminal phân biệt REAL READ_ONLY với DEMO.

## Kết quả

| Hạng mục | Kết quả |
| --- | --- |
| Backend | PASS 119/119 unittest, gồm migration, dispatch, switch/rollback, identity, permission, cache, API 403, signal và không có đường gọi giao dịch từ reader |
| Frontend | PASS typecheck, production build, 5/5 test thời gian |
| Chrome | PASS bốn hộp Account, lựa chọn REAL và hướng dẫn Investor Password; bốn Signal Insight |
| Windows native | PASS launcher và bốn profile DEMO read-only, không armed hoặc requested. Feed STALE. Đã dừng supervisor sau nghiệm thu |
| Docker Research | PASS build API/web, health RESEARCH_ONLY, web HTTP 200, Start HTTP 403. Giữ PostgreSQL volume và dừng API/web sau kiểm tra |
| REAL broker | PENDING. Máy chỉ có profile DEMO trong store. Reader và chuyển profile được kiểm tra bằng MT5 giả lập. Chưa xác minh Investor session, BTCUSD, tick/nến LIVE hoặc reconnect với broker REAL |

Không gửi hoặc kiểm tra lệnh broker trong nghiệm thu. Để nghiệm thu REAL, đăng nhập Investor Password trực tiếp trên một terminal portable riêng, tạo profile REAL trong Account Manager và chọn Verify & Connect. Đối chiếu catalog, nến, tick, chart và Insight. Kiểm tra reconnect và chuyển về demo qua quy trình Account Manager.

# Strategy Signals & Explainable Insight — Windows, 2026-12-26

| Hạng mục | Kết quả |
| --- | --- |
| Backend regression | PASS 104/104 unittest |
| Parity engine 0.3.0 | PASS 12 bộ mẫu đối chiếu states/events với bản trước thay đổi; kiểm tra prefix và trace không đổi khi thêm nến |
| Quy tắc | PASS Wyckoff Spring/UT, pending, expiry, invalidation; SMC hai hướng, thiếu FVG/displacement; Elliott impulse/ABC hai hướng và pivot delay; Hybrid consensus |
| Lifecycle và API | PASS NEW/ACTIVE/EXPIRED, ID/dedup, lịch sử và phân trang, fencing, SSE, read-only và execution riêng bằng test tự động |
| Frontend | PASS typecheck, production build và 5/5 test countdown/feed |
| Windows read-only | Bốn worker kết nối demo, không armed, không requested, không vị thế; feed STALE. Đối chiếu 300 nến đóng mỗi slot với direction, nến xác nhận, conditions và evidence của engine đều khớp bằng scripts/acceptance-signal-data.py |
| Browser | PASS Chrome headless bốn thẻ và hộp Insight. Kiểm tra lịch sử và phiếu Hybrid bằng scripts/acceptance-signals.mjs |

Feed cũ chỉ cho phép đối chiếu dữ liệu đã đóng. Chưa nghiệm thu tín hiệu NEW trên nến mới hoặc độ trễ tick khi thị trường mở, cần kiểm tra lại khi feed LIVE. Không gửi lệnh broker trong quá trình kiểm thử. Không thay đổi risk guard hay intent ledger.

# Multi-broker Account Manager — Windows verification

- Backend unittest PASS 87/87, gồm migration, identity, giới hạn account xuyên slot, intent UNKNOWN, history, generation, switch và rollback bằng MT5 giả lập.
- Frontend typecheck, 5/5 bài kiểm thử thời gian và production build PASS.
- Chrome headless PASS bốn hộp thoại Account, danh sách profile và form không có trường mật khẩu.
- Windows native PASS khởi động launcher và bốn worker MT5 Demo ở read-only. Migration tạo bốn profile từ config hiện có, giữ nguyên config và ledger cũ, có bản sao lưu cục bộ.
- Xác minh lại profile Wyckoff hiện có đạt APPLIED. PID Wyckoff thay đổi, ba PID còn lại giữ nguyên. Cả bốn worker không armed, không yêu cầu giao dịch, không có vị thế hay intent cần đối chiếu ở thời điểm kiểm tra.
- Docker Research PASS build API/web, health và web HTTP 200, chế độ RESEARCH_ONLY, yêu cầu chuyển tài khoản HTTP 403. Dùng PostgreSQL volume hiện có.
- Chưa nghiệm thu chuyển sang một broker demo mới trên MT5 thật vì chưa có tài khoản demo thứ năm được cung cấp. Các trường hợp login thất bại, tài khoản thật, terminal trùng và chuyển khác profile được kiểm tra bằng dữ liệu giả lập. Chưa thao tác đăng nhập lần đầu trong cửa sổ MT5 native.
- Không gửi lệnh giao dịch broker trong quá trình nghiệm thu.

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

## Ổn định Quad MT5 — nghiệm thu Windows, 2026-12-26

### Nguyên nhân và sửa lỗi

Wyckoff trước đó bị BLOCKED vì kiểm tra strategy gộp OHLC, volume và spread. Đọc trực tiếp BTCU H1 từ MT5 xác nhận 3/300 nến có spread quy đổi vượt 1.000 bps, cao nhất khoảng 3.045 bps. Kết nối demo và portable vẫn hợp lệ. Worker cũ shutdown khi gặp lỗi này, khiến API từ chối catalog do không còn trạng thái connected đã xác minh. Các slot còn lại cũng có thể bị mất catalog khi gặp lỗi history hoặc strategy.

Đã tách connection, market và strategy. Nến OHLC hợp lệ vẫn hiển thị, strategy tiếp tục bị khóa nếu spread không hợp lệ. Worker dùng một lần đọc nến đóng cho chart và strategy. Catalog được publish sau xác minh demo, không chờ phân tích. IPC và SSE có epoch, generation, sequence và kiểm tra phiên. Picker có debounce, hủy request cũ, refresh theo version và trạng thái cache. Lỗi đọc state ngắn hạn trên Windows được thử lại có giới hạn. Bộ điều khiển giữ khóa risk và intent, đồng thời phân biệt vị thế đang mở.

### Kết quả thực tế

| Hạng mục | Kết quả |
| --- | --- |
| Windows launcher | PASS, 6/6 role sống, 4/4 terminal64 đúng đường dẫn portable, 4/4 demo verified và storage match |
| API | PASS, /health PostgreSQL ok, runtime WINDOWS_MT5_DEMO, real execution false, launcher Managed READY |
| Catalog | PASS, Wyckoff 13.040, SMC 13.040, Elliott 13.040, Hybrid 13.040 |
| Dữ liệu | PASS, mỗi slot có 300 nến đóng và nến index 0 từ SDK tại thời điểm kiểm tra |
| Chrome | PASS, mở picker cả bốn slot, tìm XAUUSD, EURUSD, GBPUSD, USDJPY, US30, refresh giữ query |
| Lựa chọn | PASS, Wyckoff EURUSD M15, SMC GBPUSD H1, Elliott USDJPY M30, Hybrid US30 M5; đồng bộ XAUUSD M15; chuỗi chọn nhanh kết thúc USDJPY |
| Workspace | PASS, mở History và chuyển Strategy Only trên cả bốn panel; reload trang và khôi phục lựa chọn ban đầu |
| Reconnect | PASS, yêu cầu reconnect SMC do launcher quản lý, epoch thay đổi và worker vẫn read-only; ba slot khác tiếp tục kết nối |
| Backend | PASS, 73/73 unittest, gồm lỗi account/portable, spread, session, catalog, vị thế và risk pause bằng mock |
| Frontend | PASS, 5/5 test thời gian và session fence, typecheck và production build |
| Docker Research | PASS, build API/web, PostgreSQL health ok, web và research engine HTTP 200, RESEARCH_ONLY và demo control tắt |
| Dữ liệu | PASS, launcher ghi nhận 1 dataset và 5 backtest trước/sau stop/start; không reset database hoặc sửa config MT5 |
| Giao dịch | Không gửi lệnh broker. Cả bốn worker giữ read-only trong nghiệm thu |

Trạng thái khi kiểm tra là Connected Demo và Stale Feed ở cả bốn slot. Wyckoff giữ BTCU H1 với strategy bị chặn do spread lịch sử. Ba slot còn lại giữ lựa chọn XAUUSD ban đầu và chưa có risk profile được xác minh cho mã đó.

### Đo hiệu năng

Chrome headless trên máy Windows hiển thị 4 chart, mỗi chart 300 nến đóng và 1 nến hình thành. Mẫu 3,0 giây có 181 frame, khoảng 60,2 FPS, frame dài nhất 17 ms. Thời gian từ client nhận đến layout effect tại bốn slot lần lượt 3, 3, 3 và 2 ms. Chrome dùng khoảng 0,233 giây CPU trong mẫu và khoảng 672 MiB working set. Đây là phép đo headless khi feed stale, không đại diện cho tải tick live.

Thời gian từ thao tác chọn đến khi tên mã hiện trên UI lần lượt 1.249, 2.700, 2.513 và 470 ms. Nhóm API, web, worker và tiến trình con dùng 0,531 giây CPU trong 10,16 giây, trung bình 0,052 lõi và 603,7 MiB working set. Không tính Chrome, MT5, PostgreSQL hoặc Docker vào nhóm này.

Mẫu SSE qua Next.js 20 giây có 40 market_heartbeat và 4 snapshot. Không có tick mới. Với 44 bản tin này, p50 / p95 / max theo mili giây như sau.

| Mốc | p50 | p95 | Max |
| --- | ---: | ---: | ---: |
| Worker nhận → publish | 0 | 9 | 13 |
| Worker publish → API publish | 85,5 | 772 | 1.267 |
| API publish → HTTP client | 1,5 | 2 | 3 |
| Worker nhận → HTTP client | 87,9 | 782,2 | 1.273,1 |

Không dùng các số heartbeat để kết luận latency tick live. Thời gian API đến client phụ thuộc đồng bộ đồng hồ.

### Còn chờ

Feed không phát tick mới trong thời gian đo. Chưa xác minh đối chiếu trực quan Bid/Ask, OHLC và cơ sở thời gian với cửa sổ MT5 native khi thị trường mở, countdown tại rollover, hoặc latency tick live. Computer Use trên Windows báo lỗi không ghi được kernel assets sau khi thử lại. Thao tác dashboard đã được kiểm tra bằng Chrome headless thực tế. Start và countdown vẫn bị khóa khi thời gian hoặc điều kiện an toàn chưa được xác minh.

### Tệp thay đổi

- backend/app/quad_worker.py và demo_worker.py tách trạng thái, dùng chung nến đóng và kiểm tra risk trước entry.
- backend/app/quad_market.py và demo_state.py quản lý IPC, epoch, catalog, cache và heartbeat.
- backend/app/quad_diagnostics.py và process_lock.py bổ sung chẩn đoán đã lọc và kiểm tra tiến trình portable.
- backend/app/main.py xác minh phiên cho API, phát SSE và giới hạn reconnect ở worker được quản lý.
- frontend/app/quad-terminal.tsx, quad-time.ts và command-center.tsx xử lý picker, session fence, workspace, countdown và telemetry.
- backend/tests, frontend/tests và scripts/benchmark-quad.py, benchmark-runtime.ps1, acceptance-browser.mjs bổ sung kiểm thử và đo đạc.
- scripts/launcher_core.py và trading_launcher.py hỗ trợ chạy cùng supervisor ở chế độ headless cho nghiệm thu. Giao diện launcher Windows vẫn là điểm vào mặc định.

## Autonomous Bot Lab V1

Backend 166/166 và frontend 15/15 đạt. Typecheck, production build và Chrome acceptance với API giả lập đạt. Bốn process OBSERVE chạy đồng thời, queue không rơi bản ghi trong mẫu đo.

Xem [báo cáo Bot Lab](AUTONOMOUS_BOT_LAB.md) và [số đo](bot-lab-benchmark.json). Nghiệm thu MT5 demo với broker vẫn đang chờ.
