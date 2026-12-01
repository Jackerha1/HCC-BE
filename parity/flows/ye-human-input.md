# Luồng (ye): human input

Driver: [`../drivers/ye-human-input.py`](../drivers/ye-human-input.py). Workspace B. Mail đi tới SMTP giả (`fake-smtp/server.py`); ảnh chụp `mail` so thư bắt được.

1. **v2 workspace:** kênh, liên hệ, IM của human input v2 (bản Community trả 501 cho kênh email, nhiều route cần IM).
2. **v1:** node human-input bản 1 gửi form qua web app và email: lượt chạy dừng, form theo token ở console, web app và Service API, token tải file, gửi form, gửi lần hai (412), lượt chạy tiếp tục, luồng sự kiện; form để quá hạn rồi gọi job `human_input_form_timeout.check_and_resume` (đi nhánh `__timeout`); thử mẫu tin nhắn.
3. **v2:** node bản 2 trong app đã xuất bản, chạy qua web app (người nhận là người khởi chạy, mở form bằng passport), gửi form, chạy tiếp; chạy qua Service API.
