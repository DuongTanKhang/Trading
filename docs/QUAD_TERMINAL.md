# Quad MT5 Demo Terminal

Mở [Command Center](http://localhost:3100) và chọn **MT5 Demo**. Windows One-click Launcher vẫn quản lý API, web và đúng bốn worker. PostgreSQL tiếp tục chạy trong Docker. Mỗi worker dùng một terminal portable và một tài khoản demo riêng. Không có đường gửi lệnh thủ công trên biểu đồ.

## Chọn dữ liệu và điều khiển

- Chọn tên mã trên từng terminal để mở danh mục của chính broker đó. Tìm theo tên hoặc mô tả, đánh dấu Favorites, xem Recent và tải thêm kết quả. Hậu tố của broker được giữ nguyên. Refresh yêu cầu worker tải lại danh mục.
- Chọn M1, M5, M15, M30, H1, H4 hoặc D1. Khi đổi, chiến lược được Pause. Worker chỉ xác nhận khi đọc được dữ liệu và không có vị thế, lệnh chờ hoặc intent chưa đối chiếu. Không tự Start sau khi đổi.
- Independent cho phép bốn lựa chọn riêng. Sync mode gửi cùng mã chính xác và timeframe đến từng worker. Mỗi broker tự xác minh mã. Nếu một broker không có mã đó, giao diện báo lỗi của slot tương ứng. Trạng thái Bars aligned cần cùng mã, timeframe và nến đóng ở cả bốn.
- Kéo biểu đồ để xem lịch sử, dùng con lăn hoặc nút +/− để zoom. Chọn Fit / Reset để về cuối, hoặc Maximize để mở rộng terminal. Có thể đổi Candles/Line, bật tín hiệu, Bid/Ask, Auto-scroll và trục UTC/Việt Nam.
- Positions và Pending Orders đọc từ tài khoản của slot. History hiển thị 30 ngày, lọc theo tài khoản hoặc magic chiến lược, toàn bộ mã hoặc mã đang xem. Journal là nhật ký nội bộ. Signals chỉ dùng các nến đã đóng. Risk & Settings hiển thị giới hạn và điều kiện chặn.
- Nến đang hình thành lấy trực tiếp từ MT5 tại index 0. Nến đã đóng dùng index 1 trở đi. Giá Bid/Ask và thời gian tick đến từ đúng worker. Không tạo nến khi không có dữ liệu.
- Countdown dùng thời gian server và đồng hồ monotonic của trình duyệt. Khi thiếu bằng chứng về khoảng nến, gặp khoảng nghỉ hoặc feed cũ, countdown ẩn. D1 chưa có lịch phiên broker đã xác minh nên không hiển thị thời gian đóng dự đoán hoặc cho phép Start. Vẫn có thể xem lịch sử và phân tích D1. Khi hết giờ mà chưa có nến mới, hiển thị Awaiting next bar.
- MT5 LIVE chỉ xuất hiện khi worker và tick còn mới. Stale/Waiting/Offline có thể vẫn xem được lịch sử. Feed age và độ trễ HTTP phụ thuộc đồng bộ đồng hồ. Không dùng giá stale để Start.

## Hồ sơ rủi ro

Không tự áp dụng lot hoặc stop của mã cũ cho mã mới. Để cho phép Start, người vận hành phải xác minh thông số của từng mã và khai báo trong phần `risk_profiles` của từng slot trong file cấu hình cục bộ `mt5/demo.config.json`. Khóa là tên chính xác do broker trả về. Các trường bắt buộc gồm `verified`, `volume`, `max_spread_points`, `max_tick_age_sec`, `stop_points`, `take_points`, `fill_mode` và `max_loss_pct`. Chỉ đặt `verified: true` sau khi xác minh thực tế. Không thêm mật khẩu vào file.

Giới hạn tài khoản như `min_free_margin`, `max_drawdown_pct`, `max_daily_loss_pct` và `max_daily_entries` vẫn lấy từ cấu hình gốc. Việc chuyển mã không xóa ledger. Worker do launcher khởi động vẫn là read-only. Quy trình bật demo có điều kiện trong README vẫn yêu cầu khởi động worker đã xác minh với `--arm-demo` và Start riêng trên dashboard. Pause không đóng vị thế.

## Luồng dữ liệu

`quad_worker.py` sở hữu kết nối MT5 duy nhất của mỗi slot, lấy quote và forming bar mỗi 250 ms mặc định. Có thể chỉnh `STUDIO_MARKET_POLL_SEC` trong khoảng 0,2–1 giây. Catalog được cache theo tài khoản và phiên worker trong 10 phút. Tài khoản/vị thế được đọc khoảng 2 giây, lịch sử 30 giây. Chiến lược chỉ phân tích lại khi nến mới được xác nhận hoặc đổi mã.

`quad_market.py` quản lý IPC atomic, generation và snapshot. API chỉ đọc IPC. SSE tại `/api/demo/stream` multiplex bốn slot, phát snapshot, tick, forming_bar, closed_bar, account, selection_ack, market_status và heartbeat. Khi mất chuỗi, client lấy snapshot mới. Polling dự phòng có backoff. Ledger và intent vẫn dùng ghi bền vững.

Đo SSE tại máy cục bộ bằng `.\.venv\Scripts\python.exe scripts\benchmark-quad.py --seconds 20`. Kết quả HTTP client không thay thế phép đo render trình duyệt hoặc đối chiếu tick trực tiếp với MT5.

## Tài liệu MT5

- [copy_rates_from_pos](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py)
- [symbols_get](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolsget_py)
- [symbol_info_tick](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfotick_py)
- [positions_get](https://www.mql5.com/en/docs/python_metatrader5/mt5positionsget_py)
- [orders_get](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersget_py)

MT5 Python trả thời gian theo UTC. Không suy đoán độ lệch múi giờ broker. Trục giờ broker và thời điểm đóng D1 cần bằng chứng lịch phiên riêng trước khi có thể hiển thị.
