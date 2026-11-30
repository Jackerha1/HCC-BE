# Luồng (s): quản lý workflow

Driver: [`../drivers/s-workflow-management.py`](../drivers/s-workflow-management.py). Ghi: `bin/parity record s-workflow-management --recording rec-1` (và `rec-2`).

1. **features, env:** lưu features; biến môi trường (thay hết, sửa một phần, secret gửi lại `[__HIDDEN__]`, kiểu không hỗ trợ trả 400); `default-workflow-block-configs` (cả `?q={"code_language": "javascript"}`).
2. **draft-run, inspector:draft:** chạy nháp rồi xem đầu ra từng node (`node-outputs`, một node, `preview` của một đầu ra, đầu ra không khai báo trả 404, luồng sự kiện `events`).
3. **variables:** biến nháp: phân trang (`total` chỉ có ở trang 1), đọc, sửa, chạy node bằng giá trị đã sửa, đổi tên, reset, biến của một node, xóa, xóa hết. Các route này trả 204 dạng `text/html`.
4. **publish, versions:** xuất bản v1 và v2 (`marked_name` quá 20 ký tự trả 422), danh sách phiên bản (`named_only`), sửa tên, khôi phục, không xóa được bản đang dùng và bản nháp.
5. **service-run, logs:** khóa API của app; Service API `/v1/workflows/run` (blocking, streaming, thiếu input trả 400); `workflow-app-logs` với các bộ lọc; lượt chạy theo `triggered_from=app-run`; `count`; xem đầu ra của lượt chạy đã xuất bản; 4 route thống kê.
6. **stop:** chạy một graph có node HTTP chậm (`/slow?seconds=4`) ở nền, dừng khi đang chạy, xem lượt chạy đã dừng, dừng lại lần nữa.
7. **human:** xem trước và chạy form; `delivery-test` với cách gửi không có; chạy graph dừng ở node human-input, `pause-details`, form theo token (xem, gửi, gửi lần hai trả 409), chạy tiếp.
8. **unsupported:** các route Dify chỉ có ở bản trả phí (`publish/evaluation`, `convert-type`: 404 JSON), trigger (422 khi thiếu trường, 400 với node không phải trigger), `online-users`.
9. **convert-to-workflow:** app chat chưa có prompt thì bị từ chối (400). Lưu model-config rồi chuyển được.

## Hợp đồng quan sát được ở Dify 1.20.0 (một số điểm khó thấy)

- Sự kiện của lượt chạy phải tới client ngay khi có, vì lệnh dừng gửi lúc lượt chạy còn đang chạy. HCC-BE chạy luồng sự kiện trong một thread riêng (`core.http.live_stream`). Lý do: dưới ASGI, Django đọc hết iterator đồng bộ rồi mới gửi.
- Thống kê đếm các lượt chạy `app-run`, nhóm theo ngày theo múi giờ của tài khoản.
- `keyword` của app logs so trên JSON đã lưu, mà Dify lưu chữ có dấu ở dạng `\uXXXX`. Vì vậy từ khóa có chữ Việt không tìm thấy gì.
- App mới chưa có model mặc định của workspace thì lấy model predefined đầu tiên đang hoạt động (`openrouter/auto`). Model custom chỉ được lấy khi không có model predefined nào.

## Kết quả replay vào HCC-BE

`122/136` cho mỗi lần ghi. 14 chỗ còn lệch đều do human input thuộc Phase 7 (human-input-v2):
- `#110–#120`: lượt chạy dừng ở form, `pause-details` khi đang dừng, form theo token và chạy tiếp.
- `#128–#134`: chỉ lệch số thứ tự `<uuid:N>`. Lý do: các bước human input ở Dify tạo thêm id mà HCC-BE chưa tạo.
