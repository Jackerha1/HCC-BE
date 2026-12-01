# Luồng (yd): trigger

Driver: [`../drivers/yd-triggers.py`](../drivers/yd-triggers.py). Workspace B. Dữ liệu bên trong (app trigger, webhook, lịch, nhật ký trigger, lượt chạy) được so bằng ảnh chụp `rows`.

1. **plugin:** các route trigger plugin khi không có plugin trigger (lỗi như Dify).
2. **webhook:** workflow có node `trigger-webhook`; thông tin webhook theo node, xuất bản, danh sách trigger của app, gọi webhook đúng và sai (thiếu trường, sai content type, JSON hỏng, sai method, id không có), bật tắt, URL gỡ lỗi khi bản nháp đang nghe và khi không, mã trạng thái và nội dung trả lời tùy chỉnh. Lời gọi webhook đi từ một client không có cookie console.
3. **schedule:** node `trigger-schedule`; xuất bản tạo lịch; SQL đưa `next_run_at` về quá khứ rồi gọi job `poll_workflow_schedules` theo tên (bước "chạy job"); lịch chưa tới hạn; trigger tắt; đổi lịch rồi xuất bản lại.
