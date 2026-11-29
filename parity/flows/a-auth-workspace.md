# Luồng (a): đăng nhập, workspace, thành viên

Driver: [`../drivers/a-auth-workspace.py`](../drivers/a-auth-workspace.py). Ghi: `bin/parity record a-auth-workspace`.

## Thao tác tương ứng trên Dify web

1. Mở trang đăng nhập (trang này đọc `system-features` và trạng thái `setup`). Đăng nhập bằng email và mật khẩu của chủ workspace.
2. Màn hình chính: hồ sơ tài khoản, `features`, danh sách workspace, quyền của workspace hiện tại, danh sách thành viên.
3. **Cài đặt → Workspace:** đổi tên workspace (tên cũ + mã lần chạy).
4. **Cài đặt → Thành viên → Mời:** mời `parity-<mã>@example.com` với vai trò `normal`.
5. Người được mời mở link kích hoạt, kiểm tra token rồi kích hoạt tài khoản. Người này dùng phiên riêng (`X-Parity-Actor: invitee`).
6. Chủ workspace xem danh sách thành viên, đổi vai trò người mới sang `editor`, rồi xóa khỏi workspace.
7. Trả lại tên cũ cho workspace (luôn chạy, kể cả khi bước trước lỗi). Đăng xuất.

## Khác với tên luồng trong plan

Plan ghi "tạo workspace". **Dify CE 1.20.0 không có route HTTP nào để tạo thêm workspace.** Kiểm kê route không có `POST /console/api/workspaces`. Workspace chỉ được tạo khi:
- `setup` lần đầu (chạy một lần, không lặp lại được);
- đăng ký bằng email khi bật `ALLOW_REGISTER` và `ALLOW_CREATE_WORKSPACE` (mặc định tắt);
- chạy lệnh CLI `flask create-tenant`, không qua HTTP.

Vì vậy luồng này đối chiếu phần sửa workspace (`POST /workspaces/info`) và toàn bộ vòng đời thành viên.

## Tính lặp lại

- Mỗi lần chạy dùng email mới có mã lần chạy, nên không đụng tài khoản cũ.
- Sau mỗi lần chạy, bảng `accounts` có thêm một tài khoản đã bị gỡ khỏi workspace. Việc này vô hại cho các lần chạy sau.
