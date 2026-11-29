# Luồng (c): chatflow "Trợ lý Hành chính công"

Driver: [`../drivers/c-chatflow.py`](../drivers/c-chatflow.py). Ghi: `bin/parity record c-chatflow`.

Nguồn: app sao chép "Trợ lý Hành chính công (parity, model-proxy)" do `bin/parity setup` tạo. App này giống app gốc, chỉ khác là model đi qua `model-proxy` và kho tri thức là bản sao GPLX qua proxy. App gốc không bị đụng tới.

Vì DSL mã hóa `dataset_ids`, bước nhập giữ nguyên dataset gốc. Do đó `setup` sửa node knowledge-retrieval trong bản nháp của app sao chép để trỏ vào kho sao chép, rồi xuất bản lại.

## Thao tác tương ứng trên Dify web

1. Đăng nhập. Xuất app sao chép thành gói `.ifpkg`. **Studio → Nhập DSL → tải file:** nhập gói đó thành app mới `parity chatflow <mã>`. Xem hợp đồng xuất/nhập ở [luồng (d)](d-dsl-export-import.md).
2. **Mở canvas:** đọc bản nháp và `hash` của nó.
3. **Sửa bản nháp:** thêm " (parity)" vào lời chào, lưu kèm `hash` hiện tại. Payload lưu nháp gồm `graph`, `features`, `hash`, `conversation_variables` (cùng các trường tùy chọn `force`, `_is_collaborative`, `environment_variable_patch`). Gửi `environment_variables` sẽ bị trả 400 `extra_forbidden`.
4. **Xung đột bản nháp:** lưu lại với `hash` cũ. Dify phải trả **409 `draft_workflow_not_sync`**. Sau đó đọc lại bản nháp.
5. **Xuất bản** với `marked_name` và `marked_comment`, rồi đọc bản đã xuất bản.
6. **Truy cập API → Tạo khóa:** tạo khóa Service API.
7. Service API: `info`, `parameters`, `site`.
8. **Chat chế độ blocking:** 8 câu nghiệm thu trong `HCC/HCC/scripts/run-chatbot-eval.py`. Câu 3 hỏi nối tiếp hội thoại của câu 2.
9. **Chat chế độ streaming:** câu 1 và câu 4. Mọi sự kiện SSE được ghi đúng thứ tự.
10. Lịch sử: danh sách hội thoại, tin nhắn, gửi đánh giá "like".
11. Thu hồi khóa API. Xóa app (luôn chạy).

## Tính lặp lại

Mỗi lần chạy tạo app mới. Prompt gửi tới LLM giống hệt giữa các lần chạy, vì app, kho tri thức và câu hỏi đều giống nhau, nên `model-proxy` trả lại cùng câu trả lời từ lần ghi thứ hai trở đi.
