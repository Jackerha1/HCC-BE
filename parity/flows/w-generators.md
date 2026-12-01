# Luồng (w): các trình sinh ở console

Driver: [`../drivers/w-generators.py`](../drivers/w-generators.py). Ghi: `bin/parity record w-generators --recording rec-1` (và `rec-2`).

`rule-generate`, `rule-code-generate` (python, javascript, ngôn ngữ lạ), `rule-structured-output-generate`, `instruction-generate` (và `template`), `workflow-generate` (blocking, stream, gợi ý), cùng các lỗi: thiếu trường (422), model chưa có credentials (400 `provider_not_initialize`), `instruction-generate` thiếu cả `node_id` lẫn `current` (400 `{"error": "incompatible parameters"}`).

## So sánh

Prompt gửi cho model ở các trình sinh là chữ của Dify. Theo Validation Session 14, HCC-BE dùng prompt riêng, nên khi replay:
- Câu trả lời 2xx so theo dạng (`shape_requests` trong `normalize-rules.yaml`): tên trường, kiểu giá trị, các dạng phần tử khác nhau trong danh sách, cùng giá trị của vài trường (`error`, `language`, `mode`). Câu trả lời lỗi so toàn bộ.
- Lệnh gọi model phía daemon không so (`side_optional`).
- `model-proxy` phải chạy chế độ `record` khi replay vào HCC-BE: prompt của HCC-BE chưa có trong cache nên gọi OpenRouter thật.

Trình sinh workflow của Dify: kế hoạch (`plan`) rồi kết quả (`result`); node `node1..nodeN` xếp từ trái sang phải (x = 80 + 320·i, y = 280, 244×100), cạnh `<a>-source-<b>-target`, `viewport` zoom 0.7.
