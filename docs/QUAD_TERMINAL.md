# Quad MT5 Terminal

Mở [Command Center](http://localhost:3100) và chọn **MT5 Terminals**. Windows One-click Launcher quản lý API, web và bốn worker độc lập. PostgreSQL chạy trong Docker. Mỗi worker xác minh terminal portable và profile DEMO hoặc REAL_READ_ONLY. Launcher luôn khởi động worker ở chế độ chỉ đọc.

## Danh mục và biểu đồ

- Chọn tên mã trên từng terminal để mở danh mục broker. Tìm theo tên hoặc mô tả, lọc nhóm, lưu Favorites/Recent và tải thêm kết quả. Tên mã và hậu tố được giữ nguyên.
- Catalog sẵn sàng sau khi xác minh tài khoản và tải danh sách, độc lập với tình trạng nến và strategy. Khi mất kết nối, danh mục đã xác minh có thể hiện ở chế độ Cached / Offline. Không thể chọn mã từ cache.
- Chọn M1, M5, M15, M30, H1, H4 hoặc D1. Đổi mã hay timeframe sẽ Pause chiến lược. Worker kiểm tra tài khoản, danh mục, vị thế, lệnh chờ và intent trước khi áp dụng.
- Independent cho phép mỗi slot dùng mã và timeframe riêng. Sync mode kiểm tra mã ở cả bốn broker trước khi gửi yêu cầu. Nếu có lỗi sau bước kiểm tra, giao diện báo slot bị lỗi. Bars aligned yêu cầu cùng mã, timeframe, nến đóng và phiên hợp lệ.
- Biểu đồ dùng OHLC của MT5, nến đóng từ index 1 và nến đang hình thành từ index 0. Giá Bid/Ask và chart mode lấy từ đúng terminal. Không tạo nến từ giá mid.
- Biểu đồ cũ được đánh dấu Cached khi phiên hoặc lựa chọn chưa khớp. Nến mới chỉ xuất hiện khi MT5 xác nhận. Positions, Pending Orders và History phân biệt dữ liệu rỗng với dữ liệu chưa có. History hỗ trợ Account / Strategy Only và lọc theo mã.

## Trạng thái và an toàn

MT5 process, tài khoản, feed và strategy có trạng thái riêng. Broker demo còn kết nối khi feed stale hoặc strategy thiếu dữ liệu. History lỗi không làm mất catalog. **Retry connection** chỉ yêu cầu worker do launcher quản lý tự kết nối lại. API xác minh quyền sở hữu và giới hạn một yêu cầu mỗi 30 giây. Không có thao tác chạy shell hoặc đóng terminal từ nút này.

Mỗi kết nối mới có stream ID và epoch tăng dần. Generation xác định lựa chọn, sequence xác định thứ tự bản tin. Client loại phản hồi cũ, lấy snapshot khi mất chuỗi và giữ chart cũ ở trạng thái stale trong lúc chờ.

Start yêu cầu worker được arm theo quy trình demo có điều kiện, tài khoản demo đã xác minh, dữ liệu hợp lệ, profile đúng mã, ledger và các risk guard đạt yêu cầu. Launcher mặc định không arm. Khi có vị thế hoặc lệnh chờ, strategy có thể tiếp tục quan sát mà không mở thêm lệnh. Pause, reconnect, lỗi risk, đổi mã hoặc restart không tự cấp lại quyền gửi lệnh. Pause không đóng vị thế hoặc sửa SL/TP.

Hồ sơ rủi ro phải được xác minh riêng cho từng mã trong cấu hình cục bộ. Các giới hạn tài khoản và intent ledger vẫn được giữ nguyên. Không dùng profile của mã này cho mã khác.

## Thời gian và độ trễ

Raw tick time và bar timestamp được giữ nguyên. Epoch có vẻ hợp lý chưa đủ để xác nhận cơ sở thời gian broker. Nếu chưa có đối chiếu native MT5, để time_basis_verified chưa bật. Khi cơ sở thời gian đã được xác minh độc lập cho terminal, cờ cục bộ này cho phép hiển thị UTC/Việt Nam và countdown nếu tick mới, nến liên tiếp và các kiểm tra khác đều đạt. D1 luôn khóa dự đoán thời điểm đóng và Start khi chưa có lịch phiên được xác minh.

Countdown dùng mốc server và đồng hồ monotonic của trình duyệt. Khi hết thời gian mà chưa có nến mới, giao diện hiển thị Awaiting next bar. Feed stale hoặc thời gian không đáng tin sẽ ẩn countdown.

SSE tại /api/demo/stream multiplex bốn slot với snapshot, tick, forming_bar, closed_bar, market_heartbeat, account, selection_ack, market_status và heartbeat. Các mốc worker nhận dữ liệu, worker publish, API publish và client nhận được tách riêng. Feed age không phải độ trễ truyền. Đồng hồ lệch hiển thị Clock mismatch. Heartbeat không tính là tick mới.

Đo SSE bằng .\.venv\Scripts\python.exe scripts\benchmark-quad.py --seconds 20. Đo CPU/RAM nhóm dịch vụ bằng .\scripts\benchmark-runtime.ps1 -Seconds 10. Kiểm thử Chrome độc lập bằng node scripts/acceptance-browser.mjs. Script này đổi lựa chọn read-only rồi khôi phục mã và timeframe ban đầu. Có thể đặt STUDIO_CHROME nếu Chrome nằm ở đường dẫn khác.

## Chẩn đoán

Log worker nằm trong thư mục launcher logs. Bản ghi chẩn đoán có stage, mã lỗi SDK, loại exception, thời điểm và số lần thử. UI không hiển thị đường dẫn terminal hay định danh tài khoản đầy đủ. Các lỗi catalog, history và strategy có chu kỳ thử lại riêng. Xem [kết quả kiểm thử](TEST_RESULTS.md) để biết phạm vi đã xác minh và phần còn chờ.

Tài liệu API MT5 gồm [copy_rates_from_pos](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesfrompos_py), [symbols_get](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolsget_py) và [symbol_info_tick](https://www.mql5.com/en/docs/python_metatrader5/mt5symbolinfotick_py).

## Terminal REAL_READ_ONLY

Profile REAL hiển thị **REAL FEED · READ ONLY** và **ANALYSIS ONLY**. Market Watch, nến, tick, chart và Insight dùng dữ liệu của đúng broker. Số dư, equity, floating P&L, margin, vị thế và lệnh chờ được đọc từ MT5 đã xác minh. Tab Positions và Pending Orders chỉ hiển thị dữ liệu. Lịch sử và công cụ thực thi vẫn không mở cho REAL. Không có Start Demo Strategy cho slot REAL. Tín hiệu chỉ phục vụ phân tích và không được chuyển thành lệnh demo. Khi dữ liệu tài khoản lỗi hoặc hết hạn, giao diện báo unavailable thay vì hiển thị số 0.

Khi mất kết nối, sai identity hoặc quyền đọc thay đổi, reader ngừng công bố dữ liệu live và xác minh lại với backoff. Feed cũ hiển thị Last known/stale. Timestamp REAL được ghi theo dữ liệu MT5 và chỉ dự đoán countdown khi tick mới và hai nến liên tiếp phù hợp. Cơ sở thời gian broker vẫn cần đối chiếu trên MT5.
