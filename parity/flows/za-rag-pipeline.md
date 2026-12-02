# Luồng (za): RAG pipeline

Driver: [`../drivers/za-rag-pipeline.py`](../drivers/za-rag-pipeline.py), bước dùng chung ở [`../paritylib/pipeline.py`](../paritylib/pipeline.py). Workspace B: cài OpenAI-API-compatible (3 model qua `model-proxy`), plugin `general_chunker` và `parentchild_chunker` (đóng gói từ dify-official-plugins, ký bằng khóa của bộ đối chiếu). Mẫu pipeline có sẵn của Dify ở chế độ `builtin` (`docker/workflow-sides.yaml` đặt `HOSTED_FETCH_PIPELINE_TEMPLATES_MODE`).

1. **Mẫu:** danh sách mẫu có sẵn và một mẫu (so theo dạng, vì HCC-BE dùng mẫu của mình), mẫu không tồn tại, danh sách plugin datasource và plugin đề xuất.
2. **Kho rỗng:** `rag/pipeline/empty-dataset`, sửa tên, draft chưa có (404), cấu hình mặc định của các khối, lưu draft, lưu với hash cũ (409), biến môi trường, biến hệ thống, ô nhập trước/khi xử lý theo node.
3. **Chạy thử:** upload file, `datasource/variables-inspect`, chạy node datasource `local_file` (Dify trả `datasource_error` có địa chỉ bộ nhớ, luật `pyaddr`), chạy một node (khóa input `#node.var#`), last-run, chạy cả pipeline, lỗi thiếu input, lịch sử lượt chạy và node, biến đã chạy (xem, sửa, đặt lại, xóa; sửa biến kiểu object trả 500 như Dify).
4. **Dừng:** pipeline có node HTTP chậm (fake-http `/slow`), dừng bằng task id.
5. **Iteration, loop:** chạy riêng node iteration (khóa `input_selector`) và loop.
6. **Xuất bản:** chạy bản đã xuất bản khi chưa có, xuất bản, các phiên bản (đổi tên, khôi phục, xóa, không xóa được bản đang dùng).
7. **Chạy bản đã xuất bản:** ô nhập, chạy node datasource, xem trước (`is_preview`), chạy ghi tài liệu (job `priority_rag_pipeline_run_task`); ảnh chụp kho và bảng `pipelines`, `document_pipeline_execution_logs`; tài liệu, đoạn, log chạy pipeline của tài liệu, tìm thử.
8. **Mẫu tùy chỉnh:** bản Community từ chối xuất bản pipeline thành mẫu (403, tính năng `knowledge_pipeline.publish_enabled` tắt), nên bộ đối chiếu ghi mẫu bằng SQL ở cả hai đích, rồi đọc, sửa, xuất, xóa qua console.
9. **DSL:** tạo kho từ DSL của luồng (cha–con), DSL sai loại, xuất (có và không có secret), nhập vào pipeline có sẵn, nhập bản DSL cũ hơn (chờ xác nhận) và mới hơn, xác nhận, URL không tải được, YAML hỏng.
10. **Chuyển kho cũ:** kho tri thức thường có tài liệu, chuyển sang pipeline (hai lần), kho rỗng.
11. **Service API:** danh sách datasource, upload file, chạy node datasource, chạy pipeline (blocking, streaming), lỗi thiếu trường, kho không tồn tại; ảnh chụp sau khi chạy.

Kết thúc: xóa kho, khóa API, model, plugin; workspace B về trạng thái đầu.
