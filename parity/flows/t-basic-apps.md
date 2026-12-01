# Luồng (t): ứng dụng cấu hình đơn giản ở console

Driver: [`../drivers/t-basic-apps.py`](../drivers/t-basic-apps.py). Ghi: `bin/parity record t-basic-apps --recording rec-1` (và `rec-2`).

Ba loại ứng dụng không dùng workflow: `chat`, `completion`, `agent-chat` (chưa có tool). LLM đi qua `model-proxy`.

1. **chat:create, edit, star:** tạo, `PUT` (tên rỗng trả 422), `name`, `icon`, gắn và bỏ sao, `starred`.
2. **chat:model-config:** thiếu `model` trả 400; lưu cấu hình có biến `{{name}}`, lời chào, câu hỏi gợi ý.
3. **chat:debug:** chat trong trình gỡ lỗi (stream, lượt tiếp theo, blocking), thiếu input bắt buộc (400), hội thoại không tồn tại (404), gọi route completion trên app chat (404).
4. **chat:moderation:** kiểm duyệt theo từ khóa ở đầu vào (trả câu đặt sẵn, không gọi model) và đầu ra (giữ câu trả lời rồi gửi một lần).
5. **chat:moderation-long:** kiểm duyệt đầu ra với câu trả lời khoảng 980 ký tự, dài hơn bộ đệm kiểm duyệt (`MODERATION_BUFFER_SIZE` = 300). `model-proxy` tạo câu trả lời này (đánh dấu `[[parity:long-stream]]`), một bản có từ cấm ở đoạn thứ 6 (`[[parity:long-stream-flagged]]`) và một bản có từ cấm ở đoạn cuối (`[[parity:long-stream-flagged-tail]]`), chạy stream và blocking. Sau đó đọc tin nhắn của hai hội thoại bị chặn khi đang stream.
6. **chat:stop:** câu trả lời chậm do `model-proxy` tạo (đánh dấu `[[parity:slow-stream]]`), dừng khi đang trả lời; dừng lại lần nữa; task không tồn tại.
7. **chat:rate-limit:** `max_active_requests` = 1. Trong lúc một câu trả lời chậm đang stream, gửi thêm một câu từ trình gỡ lỗi và một câu qua Service API. Sau đó dừng câu chậm và trả giới hạn về 0.
8. **chat:ping:** hai câu trả lời kéo dài hơn 20 giây do `model-proxy` tạo: 5 đoạn cách nhau 6 giây (`[[parity:tick-stream]]`, không lúc nào im quá 10 giây) và 2 đoạn cách nhau 22 giây (`[[parity:silent-stream]]`). Xem `ping` giữ kết nối nằm ở đâu.
9. **chat:disconnect:** client đóng kết nối sau sự kiện đầu của một câu trả lời chậm, ở trình gỡ lỗi và ở Service API. Chờ 10 giây rồi đọc hội thoại và tin nhắn để xem câu trả lời được giữ thế nào.
10. **chat:conversations, messages, feedback:** danh sách hội thoại (lọc từ khóa, sắp xếp, annotation, khoảng ngày), chi tiết, tin nhắn có phân trang `first_id`, câu hỏi gợi ý, đánh giá like/dislike/bỏ.
11. **chat:statistics:** 8 route thống kê; `average-response-time` chỉ dành cho app completion (404).
12. **site, switches, trace, speech, misc:** cấu hình web app, đổi mã truy cập, bật/tắt site và API, tracing, các route giọng nói khi chưa có model, mẫu prompt nâng cao, `conversation-variables` và `retire` trên app không phải chatflow.
13. **copy, export, import:** nhân bản app, xuất `.ifpkg`, nhập lại, DSL bản mới hơn chờ xác nhận, xác nhận một import không tồn tại.
14. **completion:*:** cấu hình, chạy stream và blocking, dừng, danh sách và chi tiết hội thoại, thống kê.
15. **agent:*:** app agent-chat không có tool: một vòng function-call trả lời ngay (`agent_thought`, `agent_message`, `agent_thought`, `message_end`).
16. **list:** danh sách app (lọc tên, chế độ, phân trang, `is_created_by_me`, chế độ sai), `recent`.

## Hành vi Dify 1.20.0 đo được

- Prompt đơn giản là `pre_prompt` đã điền biến cộng `"\n"`: tin nhắn system của app chat (rồi các lượt trước, rồi câu hỏi), tin nhắn user duy nhất của app completion. Lệnh gọi daemon có `app_id`, không có `user_id`.
- Chế độ blocking gọi model không stream; chế độ streaming gọi model có stream. App agent luôn gọi không stream.
- Dừng: luồng trả lời kết thúc ngay bằng `message_end`, câu trả lời giữ phần đã stream, usage bằng 0 (giá `0E-7`). Stream tới model được đóng ở đoạn kế tiếp.
- App completion mới có sẵn prompt `{{query}}` và một ô `paragraph` tên `query`.
- Danh sách app lấy mô tả từ `pre_prompt` khi app không có mô tả; `recent` trả 8 app.
- Thống kê bỏ qua các lượt chạy trong trình gỡ lỗi.
- Mẫu prompt nâng cao là chữ của Dify; HCC-BE dùng chữ riêng (Validation Session 14), luật so bỏ qua trường `text`.
- `publish-to-creators-platform` gửi DSL của app lên `creators.dify.ai`: không ghi trong luồng này (xem báo cáo Phase 6).
- Kiểm duyệt đầu ra khi stream (bộ đệm `MODERATION_BUFFER_SIZE` = 300): câu trả lời 10 đoạn, mỗi đoạn 98 ký tự, ra 3 sự kiện `message` dài 392, 392 và 197 ký tự (gửi khi phần giữ lại đạt 300 ký tự trở lên, phần còn lại gửi lúc kết thúc).
- Trúng từ khóa ở đoạn thứ 6: `message` 392 ký tự, rồi `message_replace` (câu thay thế, `reason` rỗng, không có trường `id`), rồi `message_end` với usage bằng 0 (giá `0E-7`). Tin nhắn lưu câu thay thế, 0 token, latency tại lúc dừng. Daemon vẫn stream đủ 10 đoạn từ model.
- Trúng từ khóa ở đoạn cuối: hai `message` 392 ký tự, `message_replace`, rồi `message_end` với usage đầy đủ. Tin nhắn lưu câu thay thế cùng số token thật. Blocking: câu trả lời là câu thay thế, usage đầy đủ.
- `max_active_requests` = 1: request thứ hai trong lúc request đầu đang stream bị trả 400 `invalid_param` "Too many requests. Please try again later. The current maximum concurrent requests allowed for <app id> is 1.", ở trình gỡ lỗi (streaming) và Service API (blocking). Dừng request đầu thì chỗ được trả lại.
- `ping` giữ kết nối: câu trả lời 5 đoạn cách nhau 6 giây có `ping` sau đoạn 2 và sau đoạn 4; câu trả lời im 22 giây giữa 2 đoạn có 2 `ping` ở giữa. Tức là một `ping` ở mỗi mốc 10 giây kể từ lúc bắt đầu, không phụ thuộc khoảng im lặng. Stream của app cơ bản không có `ping` ở đầu. Luật `sse_keep_requests` so cả `ping` ở bước này.
- Client đóng kết nối sau sự kiện đầu (trình gỡ lỗi và Service API): 10 giây sau tin nhắn vẫn như lúc tạo (câu trả lời rỗng, 0 token, latency 0.0, `message` rỗng, metadata `{}`, giá `0E-7`, `status` normal); hội thoại có 1 tin nhắn.
