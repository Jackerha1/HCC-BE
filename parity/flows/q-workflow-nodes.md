# Luồng (q): các node của workflow

Driver: [`../drivers/q-workflow-nodes.py`](../drivers/q-workflow-nodes.py), dựng graph bằng [`../paritylib/wf.py`](../paritylib/wf.py). Ghi: `bin/parity record q-workflow-nodes --recording rec-1` (và `rec-2`).

Mỗi mẫu là một DSL nhỏ, chạy cả graph qua `workflows/draft/run` (SSE) rồi xem lại lượt chạy (`workflow-runs/<id>`, `node-executions`). Phần lớn mẫu còn chạy thử riêng từng node (`workflows/draft/nodes/<id>/run`, `last-run`). LLM đi qua `model-proxy`.

## Các mẫu

1. **basic:** start → template → end.
2. **code:** python3 và javascript, kiểu đầu ra; một mẫu trả sai kiểu (lỗi).
3. **errors:** dừng khi lỗi; giá trị mặc định kèm thử lại (retry); nhánh lỗi (fail-branch).
4. **llm:** một lời gọi model, đầu ra `text`, `reasoning_content`, `usage`, `finish_reason`.
5. **branches:** if-else, variable-aggregator, variable-assigner kiểu cũ, aggregator có nhóm.
6. **http:** xác thực bearer và custom, thân json, form, multipart, raw, file tải về, lỗi 500 đi nhánh lỗi, header có chữ Unicode (lỗi `'ascii' codec`).
7. **classifier, extractor:** question-classifier; parameter-extractor ở chế độ prompt và function_call.
8. **lists:** list-operator.
9. **containers:** iteration và loop (có assigner bên trong), chạy riêng cả container.
10. **knowledge:** tạo dataset, knowledge-retrieval nhiều dataset.
11. **documents:** document-extractor với một file và danh sách file.
12. **tool:** tool có sẵn `time` (weekday, timezone_conversion).
13. **draft_variables:** danh sách biến nháp sau các lượt chạy, trang 1 và trang 2 (100 mục mỗi trang).
14. **parallel:** 3 nhánh chạy song song.

## Lưu lượng nội bộ

- `api->sandbox` (cổng 5017 của recorder): mỗi node code và template gửi chương trình tới dify-sandbox. So nguyên chương trình, kể cả phần Jinja2 được chuyển thành python3.
- `node->http` (cổng 5018): node http-request gọi máy chủ giả [`../fake-http/server.py`](../fake-http/server.py) (cổng 8093). Có các route `/echo/<path>`, `/json`, `/text`, `/status/<code>`, `/slow?seconds=`, `/files/report.txt`, `/files/pixel.png`. Không gọi ra internet.
- `api->daemon`: lời gọi model và embedding qua plugin daemon.

Khi ghi vào Dify: `bin/parity sides up` thêm `docker/workflow-sides.yaml` (api và worker gọi sandbox qua `host.docker.internal:5017`; ssrf_proxy cho phép `host.docker.internal`).

## Luật so riêng của luồng

Xem mục `q-workflow-nodes` trong [`../normalize-rules.yaml`](../normalize-rules.yaml):
- header do squid thêm (`date`, `via`, `cache-status`) và `segment_hit_count` không so;
- bước `parallel:*`: sự kiện SSE ở giữa so như tập hợp (thứ tự giữa các nhánh không cố định), `index` không so, danh sách `node-executions` so như tập hợp; lưu lượng nội bộ ghép theo nội dung;
- embedding của câu hỏi (`knowledge:*`) có thể không gọi lại, vì Dify lưu đệm trong Redis.

## Hợp đồng quan sát được ở Dify 1.20.0 (biến nháp)

- Chạy riêng node start thì Dify giữ cả các giá trị `sys.*` của lượt đó thành biến `sys` (`sys.files` có kiểu `array[file]`). Chạy cả graph thì không giữ biến `sys`. Danh sách biến nháp có cả các biến `sys`.
- Ghi lại ngày 2026-11-30 để thêm trang 2: tổng 164 biến, trang 2 có 64 mục. 6 mục mà trước đó không thấy chính là các biến `sys`.

## Kết quả replay vào HCC-BE

`123/123` cho mỗi lần ghi.
