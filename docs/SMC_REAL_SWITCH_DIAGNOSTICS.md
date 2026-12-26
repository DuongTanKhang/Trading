# Điều tra chuyển SMC sang REAL_READ_ONLY

## Kết quả trên Windows

SMC đã chuyển thành công sang REAL_READ_ONLY lúc 22:56:13 ngày 26/12/2026 (giờ máy, UTC+07). Ba slot còn lại giữ nguyên worker và profile DEMO.

| Thời gian | Phase |
| --- | --- |
| 22:55:52 | REQUESTED |
| 22:55:53 | VALIDATING_OLD_ACCOUNT |
| 22:55:55 | PAUSING |
| 22:55:57 | STOPPING_WORKER |
| 22:55:59 | CONNECTING_NEW_PROFILE |
| 22:56:09 | VERIFYING |
| 22:56:11 | RELOADING_MARKET |
| 22:56:13 | APPLIED |

Nhật ký MT5 SMC ghi sự kiện authorization lúc 22:56:06. API và state xác nhận CONNECTED_MARKET_DATA, market_data_verified=true, demo_verified=false, start_ready=false, entry_allowed=false và requested=false. Worker SMC là real_market_worker; ba worker khác vẫn là demo_worker. Không gửi hoặc kiểm tra lệnh giao dịch.

Catalog broker có #BTCUSDr (Bitcoin vs US Dollar). Symbol mặc định trong profile là HFM và không có trong catalog. Sau khi chọn #BTCUSDr trong Market Watch qua API chọn mã, API chart trả 300 nến đóng. Tại thời điểm kiểm tra, tickFresh=false và market_state=WAITING_FOR_TICK; tín hiệu là WAIT, LAST_KNOWN. Chưa xác minh được cập nhật tick trực tiếp.

## Các lần thất bại đã quan sát

- Lúc 22:48:47, yêu cầu dừng ở VALIDATING_OLD_ACCOUNT và bị từ chối lúc 22:49:15 với OLD_ACCOUNT_VALIDATION_TIMEOUT. Worker thấy phiên REAL khi slot vẫn gán DEMO, không có ack khớp request. Không dừng worker cũ.
- Lúc 22:53:15, yêu cầu REAL qua bước xác minh DEMO và dừng worker cũ. Candidate giữ ACCOUNT_MISMATCH đến hết cửa sổ chờ, sau đó rollback. Bản worker lúc đó chỉ ghi lỗi gộp login/server nên không xác định được trường nào sai trong lần này.
- Lỗi cũ SWITCH_REJECTED thiếu phase và nguyên nhân. Luồng cũ cũng từ chối ngay một số trạng thái tạm thời khi người dùng đang đăng nhập Investor.

## Thay đổi và kiểm thử

Controller lưu timeline, failed_phase, error_code, worker_reason, timestamp và snapshot đã lọc trước rollback. Candidate REAL ghi kết quả đối chiếu từng điều kiện dạng boolean, không ghi login, mật khẩu hoặc server. File real-verification được tạo khi worker mới chạy phiên xác minh; phiên thành công ở trên đã khởi chạy trước thay đổi này.

Handoff cùng terminal giữ candidate chờ đăng nhập trong tối đa 90 giây. Không bỏ qua xác minh DEMO cũ, quyền Investor hoặc identity. Launcher chẩn đoán dùng STUDIO_NO_AUTO_LOGIN=1 để ngăn SDK tự gọi login. Không sửa dữ liệu profile, ledger hoặc PostgreSQL để thử nghiệm.

Backend 121/121 test PASS, frontend typecheck và production build PASS. Kiểm tra thực tế qua API chỉ đọc, catalog và chart. Không thử Start trên tài khoản đang kết nối.

## Thao tác

Giữ MT5 SMC đăng nhập đúng DEMO và chờ Connected Demo. Chọn Account, chọn profile REAL READ ONLY và bấm Switch account. Chờ CONNECTING_NEW_PROFILE rồi đăng nhập Investor Password trong đúng MT5 SMC. Sau APPLIED, chọn mã Bitcoin chính xác của broker trong Market Watch. Không nhập mật khẩu vào Studio.
