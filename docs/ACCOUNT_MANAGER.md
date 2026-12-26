# Account Manager trên Windows

Account Manager quản lý profile MT5 Demo và REAL_READ_ONLY cho Wyckoff, SMC, Elliott Wave và Hybrid. Mỗi slot dùng một tài khoản và một thư mục MT5 portable riêng. Có thể lưu nhiều profile, tối đa bốn profile hoạt động cùng lúc.

## Khởi động và dữ liệu

Khởi động bằng **Start Trading Studio.cmd** hoặc **Start Studio** trong Windows Launcher. Lần đầu, launcher sao lưu nguyên bản `mt5/demo.config.json` vào `backend/data/demo/account-backups` rồi chuyển bốn cấu hình hiện có thành profile và assignment. File config gốc và các ledger cũ được giữ nguyên. Nếu identity của ledger hoặc lịch sử không khớp, migration dừng để kiểm tra.

Profile, trạng thái chuyển, SQLite và bản sao lưu nằm trong `backend/data/demo`, được Git bỏ qua. Thư mục này chứa thông tin tài khoản cục bộ. Giữ bản sao lưu riêng ở nơi an toàn. Không đưa file lên Git hoặc chia sẻ công khai. Không sửa assignment hay ledger bằng tay khi Studio đang chạy.

## Thêm tài khoản

1. Cài một bản MT5 phù hợp với broker trong thư mục riêng trên ổ đĩa cục bộ. Dùng chế độ portable và kiểm tra **Open Data Folder** trỏ về thư mục chứa `terminal64.exe`.
2. Trong Windows Launcher, chọn **Register MT5**, rồi chọn đúng `terminal64.exe`. Dashboard chỉ chọn terminal đã đăng ký.
3. Trên dashboard, chọn **Account → Add account** ở một slot. Nhập nhãn, login ID dạng số, tên server chính xác, terminal đã đăng ký, symbol chính xác và timeframe mặc định.
4. Lưu profile. Chọn **Open MT5** để mở terminal đã đăng ký. Nếu terminal đang chạy, mở cửa sổ MT5 tương ứng. Đăng nhập tài khoản demo trực tiếp trong MT5 và chọn lưu mật khẩu tại MT5.
5. Chọn profile rồi **Switch account** hoặc **Verify & Connect**. Chờ trạng thái hoàn tất. Nếu thấy **Login required** hoặc lỗi server, kiểm tra đăng nhập và server trong MT5 rồi thử lại.

Không nhập mật khẩu vào Studio. Nếu broker yêu cầu bản cài riêng, hãy đăng ký bản cài phù hợp. Một terminal đang phục vụ profile khác không được mở để đăng nhập thủ công qua Studio. Hãy dùng thư mục portable riêng cho lần đăng nhập đầu tiên. Các profile đã lưu có thể dùng cùng một terminal theo thời gian, miễn là không có slot khác sử dụng thư mục đó.

## Chuyển và quản lý

- Mở **Account** cạnh tên slot, chọn profile và **Switch account**. Profile đang dùng ở slot khác được đánh dấu **In use**.
- Worker kiểm tra tài khoản cũ, vị thế, lệnh chờ và intent chưa đối chiếu. Nếu không xác minh được hoặc còn dữ liệu chưa đối chiếu, yêu cầu bị từ chối. Studio không tự đóng vị thế hay hủy lệnh.
- Launcher dừng riêng worker của slot, xác minh tài khoản đích là Demo với đúng login/server, rồi tải catalog từ terminal đó. Assignment chỉ thay đổi sau khi xác minh. Nếu thất bại, launcher thử khởi động lại profile cũ ở chế độ chỉ đọc. Khi MT5 không kết nối được, trạng thái vẫn báo chưa kết nối.
- Sau chuyển, worker ở **Read-only**. Chart, quote và lịch sử đang hiển thị được phân tách theo phiên. Nếu symbol mặc định không có trong catalog, chọn mã chính xác của broker trong Market Watch. Không có ánh xạ hoặc fallback tự động.
- **Manage accounts** cho phép lưu trữ profile không còn được gán và xem dữ liệu **Historical** đã lưu. Việc lưu trữ giữ dữ liệu lịch sử và không xóa ledger.

Risk ledger và giới hạn ngày gắn với identity server/login đã chuẩn hóa, dùng chung khi tài khoản chuyển slot. Intent và sự kiện chiến lược giữ liên kết account, slot và symbol khi có dữ liệu. Không xóa SQLite để xử lý lỗi reconciliation. Kiểm tra intent và lịch sử broker trước khi xử lý thủ công.

## Trạng thái và giới hạn

Luồng chuyển gồm REQUESTED, VALIDATING_OLD_ACCOUNT, PAUSING, STOPPING_WORKER, CONNECTING_NEW_DEMO, VERIFYING, RELOADING_MARKET rồi APPLIED. Các kết quả thất bại là REJECTED hoặc LOGIN_REQUIRED. Mỗi yêu cầu có ID và generation riêng. Các thao tác chỉ thực hiện trong Windows native runtime với API loopback. Docker Research không kết nối MT5.

Giao dịch trên tài khoản thật bị chặn. Profile REAL_READ_ONLY đọc dữ liệu thị trường và danh mục vị thế, lệnh chờ, số dư, equity, P&L của đúng tài khoản đã xác minh. Studio không sửa hoặc đóng lệnh. Một profile mới chưa có risk profile theo symbol được xác minh sẽ không được phép giao dịch. Việc chuyển profile không bật chiến lược hoặc khôi phục quyền gửi lệnh.

## Sửa profile REAL đã lưu nhầm thành DEMO

Trong Account Manager, mở **Manage accounts**, chọn profile chưa được gán đang hiện DEMO rồi chọn **Set REAL read-only**. Xác nhận chỉ khi đó là tài khoản REAL. Profile đang được gán cho slot không thể đổi loại. Nếu MT5 của slot đang đăng nhập REAL trong khi Studio vẫn gán DEMO, đăng nhập lại đúng DEMO cũ để Studio xác minh và dừng worker an toàn.

Khi chuyển sang profile REAL dùng cùng terminal, chọn **Switch account** trước. Sau khi Studio dừng worker cũ và hiện hướng dẫn đăng nhập, đăng nhập tài khoản REAL bằng Investor Password trực tiếp trong MT5. Studio chờ tối đa 90 giây để xác minh. Nếu dùng terminal riêng đang rảnh, đăng nhập Investor trước khi chuyển.

## REAL MARKET DATA · READ ONLY

1. Đăng ký một terminal portable riêng trong Windows Launcher bằng **Register MT5**. Không dùng chung thư mục với slot đang hoạt động.
2. Trong **Account → Add account**, chọn **REAL MARKET DATA**. Nhập ID, server, terminal đã đăng ký, symbol chính xác và timeframe. Không nhập mật khẩu trên website.
3. Mở terminal đó, đăng nhập bằng **Investor Password** trong MT5. Nếu tài khoản có quyền giao dịch, reader từ chối kết nối. Cờ trade_allowed chỉ là lớp kiểm tra bổ sung, quy trình đăng nhập Investor vẫn cần thực hiện trong MT5.
4. Chọn profile và **Verify & Connect**. Studio kiểm tra login, server, loại REAL, quyền chỉ đọc và thư mục portable. Nếu không khớp, sửa phiên đăng nhập trực tiếp trong MT5 rồi thử lại. Reader không gọi login.
5. Market Watch và biểu đồ lấy catalog và nến của đúng terminal. BTCUSD chỉ xuất hiện nếu broker cung cấp đúng mã đó. Insight và BUY/SELL/WAIT là phân tích. **ANALYSIS ONLY** không cấp quyền thực thi.

Profile cũ mặc định DEMO. Chuyển profile tạm dừng điều khiển, xác minh worker cũ, dừng và nhả lock trước khi xác minh worker mới. DEMO cũ phải không có vị thế, lệnh chờ hoặc intent chưa đối chiếu. Với REAL, worker chỉ xác minh phiên thị trường và không đọc vị thế hay lịch sử riêng tư. Việc chuyển profile không đóng hoặc sửa vị thế. Nếu cần chuyển về demo, dùng terminal demo riêng đã đăng nhập đúng tài khoản.

Reader REAL không có login, order_check, order_send hoặc chức năng sửa/đóng lệnh. Start và Start All bị từ chối khi phạm vi chứa profile REAL. Pause All vẫn an toàn. Dữ liệu REAL và DEMO được phân vùng theo profile và phiên; lịch sử tín hiệu REAL nằm trong signals-real.sqlite, tách khỏi ledger demo.
