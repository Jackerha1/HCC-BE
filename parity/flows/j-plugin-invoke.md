# Luồng (j): debug từ xa, endpoint và inner API

Driver: [`../drivers/j-plugin-invoke.py`](../drivers/j-plugin-invoke.py). Plugin thăm dò của bộ đối chiếu: [`../probe-plugin/`](../probe-plugin/).

## Nội dung

1. Cài OpenAI-API-compatible và 3 model qua `model-proxy`.
2. Lấy khóa debug, chạy probe plugin trên máy qua cổng debug 5003 (action `start-probe`, replay chạy lại với khóa mà đích trả về), chờ plugin xuất hiện.
3. Tùy chọn động của tham số tool, endpoint (tạo bằng route cũ và route REST, sửa, bật/tắt, xóa).
4. Gọi `/e/<hook>/invoke/<loại>`: mỗi loại là một backwards invocation, daemon gọi ngược inner API: `invoke/{llm, llm/structured-output, text-embedding, multimodal-embedding, rerank, multimodal-rerank, tts, speech2text, moderation, summary, tool, app}`, `fetch/app/info`, `upload/file/request`, cùng `invoke/encrypt` cho cài đặt endpoint. Plugin gửi file lên `/files/upload/for-plugin` qua cổng 5016 của recorder.
5. Dừng probe (action `stop-probe`), dọn model, gỡ plugin.

Khi replay vào HCC-BE, đường dẫn `/e/` đi thẳng tới daemon (`--route /e/=http://localhost:5013`), như nginx của Dify.

## Hành vi Dify ghi được

- Inner API trả JSON `{"data": ..., "error": ""}`, hoặc stream các khung length-prefixed cùng dạng (`Content-Type: text/event-stream`).
- Lỗi 400 của inner API được daemon chép nguyên vào câu lỗi cho plugin, nên thân lỗi phải đúng từng byte như Flask viết: JSON gọn, ký tự `/` thành `\/`, xuống dòng cuối.
- Plugin gọi không kèm user thì chạy dưới một end user mặc định của workspace.
- Daemon 0.6.15 gọi `invoke/multimodal-rerank`, route này Dify 1.20 không có (404 HTML).
