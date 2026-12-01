# Luồng (v): Web API (`/api`) của web app công khai

Driver: [`../drivers/v-web-app.py`](../drivers/v-web-app.py). Ghi: `bin/parity record v-web-app --recording rec-1` (và `rec-2`).

Mỗi khách truy cập là một actor riêng (cookie riêng, không có phiên console), gửi `X-App-Code` và `X-App-Passport` trên mọi request.

1. **passport, app-info:** passport với mã sai (404) và mã đúng; thiếu token (401); `site`, `parameters`, `meta`, `system-features`, `webapp/access-mode`, `webapp/permission` (503 trên bản cộng đồng), `login/status`; tắt site thì passport và site trả 404.
2. **chat:*:** gửi, lượt tiếp theo, blocking, các lỗi, dừng.
3. **conversations, messages, feedback:** ghim, bỏ ghim, lọc theo ghim, đổi tên, xóa; tin nhắn; đánh giá; câu hỏi gợi ý; một khách khác không thấy hội thoại của khách đầu.
4. **files:** upload, upload từ URL (máy chủ HTTP giả, qua SSRF proxy), thông tin file từ URL, URL sai.
5. **completion:*:** stream, blocking, dừng, `more-like-this` (blocking và streaming), tin nhắn đã lưu.
6. **workflow:*:** chạy (node HTTP chậm), dừng, luồng sự kiện theo id lượt chạy.
7. **sign-in:** các route đăng nhập web app thuộc bản trả phí: 404 JSON trên bản cộng đồng; `logout`.

## Hành vi Dify 1.20.0 đo được

- `message_end` của web app không có `usage`; danh sách tin nhắn thì có `metadata.usage`.
- Sự kiện node của workflow trên web app không có `inputs`, `process_data`, `outputs` (null), không có các cờ `*_truncated` và `agent_strategy`.
- Tên hội thoại: câu hỏi, cắt còn 20 ký tự và `…`.
- `more-like-this` gọi lại prompt của tin nhắn với `temperature` 0.9; blocking thì gọi model không stream.
- Upload từ URL hỏi `HEAD` rồi mới `GET`.
