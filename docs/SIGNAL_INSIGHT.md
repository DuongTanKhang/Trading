# Tín hiệu và Insight

## Báo cáo tiếng Việt

- Chọn **Insight** trong mỗi terminal để xem báo cáo và **Lịch sử tín hiệu**. Khi chưa có snapshot, thẻ hiển thị **Chưa có phân tích**.
- `insight-presenter.ts` ánh xạ theo ID điều kiện ổn định và định dạng theo digits của symbol đang xem. Trạng thái lấy từ trace. Khoảng cách có hướng được tính từ số gốc, chỉ làm tròn khi hiển thị.
- Wyckoff trình bày quét vùng, tick volume tương đối và SOS/SOW. Tick volume dưới trung vị không được mô tả là tăng mạnh.
- SMC phân biệt điều kiện quét, mức xác nhận, displacement và FVG với bối cảnh BOS, CHoCH và OB. Hướng mức xác nhận lấy từ sweep trong cùng trace.
- Elliott trình bày impulse strict và ABC đơn giản. Giá pivot lấy từ `pivots`, kèm thời điểm xuất hiện và xác nhận riêng. Giá trị normalized không được hiển thị như giá thị trường.
- Hybrid dùng phiếu trong snapshot của chính Hybrid. Đồng thuận không biểu thị xác suất thắng.
- Bản ghi lịch sử và bản dựng lại được gắn nhãn riêng. Điều kiện nến hiện tại nằm trong mục riêng và không được ghép vào bản ghi xác nhận. Khi đổi account, symbol hoặc timeframe, dialog và yêu cầu lịch sử cũ được hủy theo phạm vi stream.
- Dữ liệu gốc, ID bằng chứng, tham số và giới hạn gốc nằm trong accordion **Dữ liệu kỹ thuật**. Các mốc phân tích không phải giá vào lệnh, SL hay TP. Insight không thay đổi engine, kiểm soát rủi ro hoặc thực thi.
- **Xem trên biểu đồ** đánh dấu nến hoặc vùng nếu dữ liệu còn trong cửa sổ đã tải. Nếu nến nằm ngoài cửa sổ, giao diện hiển thị cảnh báo.

Chạy kiểm thử trình bày bằng `cd frontend; node --test tests/*.test.cjs`. Script Chrome `node scripts/acceptance-signals.mjs` hỗ trợ biến `STUDIO_URL` để kiểm tra một frontend cục bộ khác.

## Sử dụng

Mở Command Center → MT5 Demo tại http://localhost:3100. Mỗi terminal có thẻ BUY, SELL hoặc WAIT dưới thanh chọn mã và khung thời gian. Chọn **Insight** để xem điều kiện, bằng chứng, mức giá, tham số và trạng thái thực thi. **Highlight on chart** đưa biểu đồ về nến xác nhận nếu nến còn trong cửa sổ dữ liệu. Vùng đánh dấu là bằng chứng phân tích, không phải lệnh hay giá khớp. **Signal history** mở các bản ghi đã lưu với Insight tại thời điểm xác nhận.

NEW xuất hiện khi một nến mới đóng làm target chuyển từ trạng thái khác sang +1 hoặc -1. Các nến giữ target dùng cùng ID và hiển thị ACTIVE. Khi khởi động hoặc kết nối lại, tín hiệu có sẵn được hiển thị ACTIVE và không được phát lại như yêu cầu giao dịch. EXPIRED và INVALIDATED ghi nhận kết thúc theo engine. Khi target bằng 0, thẻ hiển thị WAIT. Nếu feed không còn mới, giao diện ghi Last known · stale feed. Thời điểm xác nhận là UTC khi xác định được lịch nến liên tiếp. Nếu không xác định được, giao diện hiển thị thời gian nến xác nhận hoặc báo chưa có thời gian.

Direction và market bias là kết quả phân tích. Execution hiển thị riêng READ_ONLY, PAUSED, GUARD_BLOCKED, POSITION_OPEN hoặc ELIGIBLE theo trạng thái worker. ELIGIBLE chưa phải lệnh khớp. Chỉ broker và intent ledger xác nhận order/deal. Insight không arm, Start hay gửi lệnh.

## Nguồn dữ liệu và quy tắc

Worker dùng cùng tập nến đã đóng của biểu đồ. Nến đang hình thành chỉ phục vụ biểu đồ, không tạo tín hiệu xác nhận. Engine phiên bản 0.3.0 dùng chung đường đánh giá cho analyze và analyze_with_insight. Trace được ghi khi điều kiện được đánh giá. Các điều kiện Context cung cấp thông tin bổ sung và không phải điều kiện bắt buộc. Tham số period, confirm và hold giữ nguyên cấu hình đang chạy.

### Wyckoff

- Prior range lấy high lớn nhất và low nhỏ nhất của period nến trước. Spread proxy là biên độ high–low so với trung vị biên độ trước đó. Tick volume so với trung vị của cùng cửa sổ.
- Spring cần low xuyên đáy range, close trở lại trên đáy và high không vượt đỉnh. UT dùng điều kiện đối xứng. Sweep cần tick volume trung vị dương và volume nến ít nhất 0,7 lần trung vị.
- Trong cửa sổ confirm, giá đóng cửa phải vượt high của Spring hoặc xuống dưới low của UT với khoảng cách lớn hơn 0,15 lần trung vị biên độ. Xuyên lại extreme làm hủy pending. Hết cửa sổ thì pending hết hạn. SOS tạo target +1, SOW tạo target -1, giữ theo hold.
- SC/BC là ứng viên khi volume ít nhất 1,6 lần trung vị, biên độ ít nhất 1,5 lần và xu hướng trước có độ lớn lớn hơn 1,5 lần trung vị. AR, ST, LPS/LPSY và breakout Phase E có thể xuất hiện trong context khi các quy tắc tương ứng phát hiện. Chúng không được mặc định là điều kiện bắt buộc của SOS/SOW.
- Tick volume chỉ đại diện hoạt động của feed broker. Mẫu hình không chứng minh tổ chức đang tích lũy hay phân phối.

### Smart Money Concepts

- Swing cần cực trị nghiêm ngặt với confirm nến bên phải. EQH/EQL là ứng viên khi hai swing cùng loại cách nhau không quá 0,2 lần trung vị biên độ. Close vượt swing xác nhận tạo BOS hoặc CHoCH theo bias trước.
- Sweep dùng range trước như trên. Xác nhận cần close vượt mức của nến sweep theo hướng dự kiến hơn 0,15 lần trung vị biên độ, thân nến ít nhất 0,7 lần trung vị biên độ và FVG cùng hướng. FVG tăng khi low hiện tại lớn hơn high hai nến trước, FVG giảm theo chiều ngược lại. Sweep bị xuyên extreme hoặc quá confirm nến sẽ bị loại.
- OB candidate là nến đối hướng gần nhất trong cửa sổ confirm trước displacement có FVG. Zone được đánh dấu mitigated khi giá chạm hoặc invalidated khi close xuyên biên theo hướng ngược. BOS, CHoCH và OB là context. FVG, OB hay sweep riêng lẻ không tạo target.
- Đây là mẫu hình price action. Engine không quan sát được lệnh của tổ chức.

### Elliott Wave

- Pivot chỉ được biết sau confirm nến bên phải. occurred_at là nến có cực trị, confirmed_bar_time là nến mà engine biết pivot. Không đặt tín hiệu về thời điểm xảy ra pivot.
- Impulse cần sáu cực trị luân phiên, ba chân 1/3/5 tiến theo hướng impulse, thứ tự không chồng lấn theo quy tắc strict, wave 5 vượt wave 3 và wave 3 không ngắn nhất. Bullish impulse hoàn tất tạo target giảm cho correction candidate, bearish impulse tạo target tăng.
- ABC đơn giản cần ba pivot luân phiên, giữ origin và đúng cấu trúc. Zigzag dùng retracement B từ 0,35 đến dưới 0,9 và C vượt A. Flat dùng 0,9 đến 1,12 và khoảng cách C–A không quá một nửa độ sâu. Khi hợp lệ, target theo hướng impulse trước đó. Count bị hủy khi close xuyên origin hoặc quá hai lần period. Target cũng có thể hết hold.
- Các count khác có thể tồn tại. Engine chưa hỗ trợ đầy đủ diagonals, triangles và mọi biến thể Elliott.

### Hybrid

Ba phương pháp chạy trên cùng nến và bộ tham số của Hybrid. Ít nhất hai target cùng hướng và không có target đối nghịch mới tạo target. WAIT là hợp lệ khi có phiếu đối nghịch hoặc thiếu đồng thuận. Mở từng phiếu để xem trace của phương pháp con. Số phiếu là mức đồng thuận quy tắc, không biểu thị xác suất thắng hay lợi nhuận.

## API và lưu trữ

- GET /api/demo/{slot}/signal và GET /api/demo/{slot}/insight trả snapshot theo slot wyckoff, smc, elliott hoặc hybrid. Khi chưa có snapshot phù hợp, trả null. Snapshot gồm signal, insight, execution, freshness, symbol, timeframe, generation và stream epoch.
- GET /api/demo/{slot}/signals?limit=50&cursor=0 trả lịch sử phân trang. Có thể truyền symbol và timeframe. GET /api/demo/{slot}/signals/{id} lấy một bản ghi trong cùng phạm vi tài khoản.
- SSE hiện có phát signal_update khi snapshot thay đổi. Snapshot bị chặn khi account, stream, generation, symbol, timeframe hoặc nến đóng không khớp. Khi chuyển lựa chọn, UI xóa dữ liệu cũ và đợi snapshot mới.
- ID dựa trên phạm vi tài khoản, slot, phiên bản, tham số, symbol, timeframe, nến và hướng xác nhận. SQLite signals.sqlite nằm trong thư mục trạng thái demo, tách khỏi order/deal và intent ledger. Giữ tối đa 500 bản ghi cho mỗi account/slot/symbol/timeframe. Ghi lại cùng ID không tạo bản sao. Bản ghi lịch sử dựng lại từ cửa sổ nến được ghi nhãn Historical · reconstructed. Bản ghi đã lưu giữ Insight xác nhận ban đầu khi lifecycle kết thúc. Đổi profile giữ dữ liệu cũ trong phạm vi của profile đó.
- Nến D1 hoặc khoảng nghỉ không có lịch đóng phiên đã xác minh có thể có confirmed_at null. Reference price là close của nến xác nhận, không phải giá khớp dự kiến. Lịch sử có giới hạn theo cửa sổ nến có sẵn và không phải bản lưu toàn bộ thị trường.

Tín hiệu và các giải thích phục vụ nghiên cứu. Backtest cần đánh giá riêng theo phiên bản và tập dữ liệu. Chưa có cơ sở suy ra tỷ lệ thắng hay lợi nhuận từ một số ít tín hiệu.


## Kiểm tra tại máy Windows

Khi Studio đang chạy ở chế độ read-only, có thể kiểm tra dữ liệu bằng `.\.venv\Scripts\python.exe scripts/acceptance-signal-data.py` và giao diện bằng `node scripts/acceptance-signals.mjs`. Script dữ liệu chỉ gọi GET. Script giao diện mở Chrome headless với profile tạm.
