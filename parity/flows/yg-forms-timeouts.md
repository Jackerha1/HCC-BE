# Luồng (yg): form qua Service API, form quá hạn, webhook debug sai method

Driver: [`../drivers/yg-forms-timeouts.py`](../drivers/yg-forms-timeouts.py). Workspace B. Mail đi tới SMTP giả (`fake-smtp/server.py`); ảnh chụp `mail` so thư bắt được. Phần còn thiếu của luồng `yd` và `ye`.

1. **Webhook debug:** `GET/PUT/PATCH/DELETE /triggers/webhook-debug/<id>` với node chỉ nhận `POST` (Dify trả 400 sai method, có hay không có người nghe), và với id không tồn tại (404).
2. **Form bản 2 qua Service API:** app đã xuất bản, chạy streaming qua `/v1/workflows/run`, lượt chạy dừng ở form của người khởi chạy. Đọc form bằng `GET /v1/form/human_input/<token>`; gửi thiếu `user`, thiếu `inputs`, sai action, token lạ; route `POST /api/form/human-input/v2/public/<token>`; người dùng khác của cùng app gửi form, gửi lần hai (412); lượt chạy chạy tiếp.
3. **Form bản 1 qua Service API:** lượt chạy đã xuất bản dừng ở form gửi qua web app và email (job `dispatch_human_input_form_delivery_task`, mail tới SMTP giả); đọc form qua Service API và web app; gửi form của app khác (404), sai action, gửi form, gửi lần hai.
4. **Quá hạn form bản 2:** SQL đẩy `expiration_time` về quá khứ rồi gọi job `human_input_form_timeout.check_and_resume` theo tên: Dify chia việc cho `human_input_v2_form_timeout.handle` từng lượt chạy, form thành `timeout`, lượt chạy đi nhánh `__timeout`. Lượt thứ hai đẩy `global_timeout_deadline` về quá khứ: form thành `expired`, lượt chạy dừng với lỗi `Human input global timeout`.

Các lượt chạy streaming của app workflow đi qua hàng chờ `workflow_based_app_execution` (job `workflow_based_app_execution_task`).
