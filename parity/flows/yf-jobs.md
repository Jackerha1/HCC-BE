# Luồng (yf): job của Phase 6

Driver: [`../drivers/yf-jobs.py`](../drivers/yf-jobs.py). Workspace B, app chatflow (start, answer, không cần model) và app workflow.

Mỗi job được gọi theo tên bằng bước "chạy job" (`paritylib/jobs.py`) hoặc được request đẩy vào hàng đợi, rồi ảnh chụp `rows` so dữ liệu nó đổi: `batch_update_api_token_last_used`, xóa hội thoại và `sweep_deleted_conversations`, `clean_workflow_runlogs_precise` (SQL đẩy 2 lượt chạy về 40 ngày trước, bật bằng biến môi trường của tiến trình job), `clean_workflow_runs_task`, xóa app (`remove_app_and_related_data_task`, so số dòng của các bảng theo app).
