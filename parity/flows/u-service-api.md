# Luồng (u): Service API (`/v1`) của các loại ứng dụng

Driver: [`../drivers/u-service-api.py`](../drivers/u-service-api.py). Ghi: `bin/parity record u-service-api --recording rec-1` (và `rec-2`).

Bốn app tạo ở bước setup, mỗi app một khóa API: chat, completion, chatflow (có biến hội thoại), workflow (bản v1, rồi bản v2 có node HTTP chậm).

1. **info, api-disabled:** `/v1/`, `info`, `parameters`, `meta`, `site`; lỗi 401 khi thiếu hoặc sai khóa; 403 khi tắt API.
2. **chat:*:** blocking, streaming, người dùng khác, `auto_generate_name`; các lỗi (thiếu input, thiếu `query`, hội thoại của người khác, `response_mode` sai, route completion trên app chat); dừng (cần `user`).
3. **conversations:*, messages, feedback, suggested, end-user:** danh sách (`last_id`, `sort_by`, `limit`), đổi tên (thủ công, tự sinh), xóa; tin nhắn (`first_id`); đánh giá và `app/feedbacks`; `end-users/<id>`.
4. **files, speech:** upload (Service API nhận mọi đuôi file), preview (404 khi file chưa gắn với tin nhắn), giọng nói khi chưa bật.
5. **completion:*:** blocking, streaming, dừng; route chat trên app completion trả `not_chat_app`.
6. **chatflow:*:** chạy theo bản xuất bản và theo `workflow_id`; biến hội thoại (liệt kê, lọc, sửa, sai kiểu); danh sách ở console.
7. **workflow:*:** chạy, xem lượt chạy, luồng sự kiện của lượt chạy đã xong, chạy một phiên bản cụ thể, dừng khi node HTTP chậm đang chạy, log.

## Hành vi Dify 1.20.0 đo được

- Tin nhắn chat qua Service API có `parent_message_id` là `00000000-0000-0000-0000-000000000000`.
- Tên hội thoại khi workspace chưa có LLM mặc định: câu hỏi, cắt còn 47 ký tự và `...` nếu dài hơn 50.
- `GET /v1/workflows/run/<id>` trả `inputs` là chuỗi JSON có thoát ký tự (`ũ`), `sys.timestamp` đứng trước `sys.workflow_id`.
- Dừng một workflow đang chạy node chậm: lượt chạy kết thúc ngay (~1 giây) với `stopped`, node đang chạy thành `failed`.
