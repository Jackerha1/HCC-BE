# Luồng (ya): tool provider

Driver: [`../drivers/ya-tools.py`](../drivers/ya-tools.py). Chạy ở workspace B, bắt đầu và kết thúc không có plugin, không có tool provider riêng. Ghi: `bin/parity record ya-tools --recording rec-1` (và `rec-2`).

1. **lists, labels:** danh sách provider (mọi loại, theo `type`), `tools/<loại>`, nhãn tool.
2. **builtin:** 4 provider dựng sẵn (`time`, `code`, `webscraper`, `audio`): info, tools, icon, credentials, schema credentials, OAuth client; các lỗi (provider không cần credentials, provider không tồn tại, icon của provider không tồn tại trả 500).
3. **plugin:** cài gói `.signed.difypkg` của `json_process`, chờ runtime chạy ổn định (action `wait-runtime`), các route builtin của provider plugin.
4. **api:** lấy spec qua URL (`api/remote`), phân tích spec, gọi thử với 4 kiểu xác thực, thêm, đọc, sửa, xóa; spec hỏng, tên trùng.
5. **workflow:** app workflow đã xuất bản thành tool: tạo, đọc theo id tool và id app, sửa, xóa; tên sai, app đã có tool.
6. **node:** workflow có node tool gọi từng loại (time, code qua sandbox, webscraper qua fake-http, api, workflow, plugin) và node HTTP tải file; chạy nháp, chạy một node, chạy qua Service API, mở tool file `/files/tools/<id>.<ext>`.

Luật chuẩn hóa: nhãn, mô tả, tác giả và icon của 4 tool dựng sẵn và của nhãn tool chỉ so sự có mặt (`own_content`, `own_body_requests`), vì HCC-BE tự viết nội dung này (quy tắc clean-room).
