# Luồng (r): chatflow chạy trong trình gỡ lỗi

Driver: [`../drivers/r-chatflow-runtime.py`](../drivers/r-chatflow-runtime.py). Ghi: `bin/parity record r-chatflow-runtime --recording rec-1` (và `rec-2`).

App `advanced-chat` có 4 biến hội thoại (`topic`, `turns`, `history`, `profile`). Graph: start → code đếm lượt → assigner (v2) ghi biến hội thoại → llm có memory → answer.

1. **sync:** lưu bản nháp; xem biến hội thoại và biến hệ thống.
2. **chat-1, chat-2:** hai lượt trong cùng một hội thoại. Lượt 2 có memory của lượt 1. Sau mỗi lượt xem lượt chạy, node-executions và biến hội thoại.
3. **chat-new-conversation:** hội thoại mới, biến hội thoại về giá trị mặc định.
4. **chat-runs:** `advanced-chat/workflow-runs` và `count`.
5. **conversation-variables-update:** sửa khai báo biến hội thoại của bản nháp.
6. **node-run:** chạy riêng từng node. Có một lần sai khóa (`Variable key count.q not found in user inputs.`). Assigner chạy riêng ghi vào biến hội thoại nháp.
7. **human-input:** xem trước và chạy form của node human-input trong trình gỡ lỗi.
8. **containers:** chạy riêng iteration và loop của chatflow (mỗi lần là một tin nhắn của một hội thoại mới, `sys.query` rỗng).

## Hợp đồng quan sát được ở Dify 1.20.0

- Mọi sự kiện mang `conversation_id`, `message_id` và `created_at` của tin nhắn. Câu trả lời đi thành sự kiện `message` (không có chunk rỗng). `message_end` (usage của các lời gọi model) đến trước `workflow_finished`.
- `sys.conversation_id` có trong pool nhưng không nằm trong `inputs` của lượt chạy. Input không bắt buộc mà bỏ trống thì là `null`.
- Biến hội thoại nháp được tạo theo thứ tự khai báo khi cần lần đầu. Assigner ghi biến hội thoại trước, rồi đến `__dummy__` của nó. Biến nháp của llm không có `finish_reason`.
- Danh sách lượt chạy của chatflow có thêm `conversation_id` và `message_id`.

## Kết quả replay vào HCC-BE

`39/39` cho mỗi lần ghi.
