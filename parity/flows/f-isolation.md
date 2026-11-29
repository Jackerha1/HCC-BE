# Luồng (f): tách dữ liệu giữa hai workspace

Driver: [`../drivers/f-isolation.py`](../drivers/f-isolation.py). Cần chạy `bin/parity setup-isolation` một lần trước khi ghi.

## Chuẩn bị (không ghi)

Dify CE không có route HTTP để tạo workspace thứ hai, và `flask create-tenant` từ chối khi đang tắt đăng ký. `setup-isolation` tạo 3 dòng (tài khoản, workspace "Parity Workspace B", liên kết owner), đặt mật khẩu bằng `flask reset-password` của Dify, rồi đăng nhập bằng chủ workspace B để tạo một app và một kho tri thức qua console API. Mật khẩu được sinh ngẫu nhiên và lưu ở `.state/test-accounts.yaml` (quyền 600).

## Nội dung

1. Chủ workspace B (actor `tenant-b`) tạo tag, gắn tag vào app của B, upload 2 file, tạo API key cho app và kho tri thức, tạo token cá nhân và token tài nguyên.
2. Chủ workspace A đọc các danh sách của mình, rồi gọi mọi route có ID với ID của B: chuyển workspace, API key, tag, gắn tag, xem file, avatar, đổi vai trò, xóa thành viên, chuyển quyền, token cá nhân, token tài nguyên.
3. Chủ workspace B gọi ngược lại với ID của A, sau đó kiểm tra dữ liệu của mình vẫn còn nguyên.
4. Dọn những gì luồng đã tạo, trừ file upload.

## Hành vi Dify ghi được

- Mọi truy cập chéo đều trả 403 hoặc 404, kèm thông báo riêng cho từng loại tài nguyên (`App not found.`, `Member not in tenant.`, `Avatar file not found`…).
- Ngoại lệ duy nhất: gắn tag của B vào app của A trả `{"result": "success"}` nhưng không tạo liên kết nào. HCC-BE làm giống vậy.
