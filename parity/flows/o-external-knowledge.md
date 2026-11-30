# Luồng (o): external knowledge API

Driver: [`../drivers/o-external-knowledge.py`](../drivers/o-external-knowledge.py). Máy chủ tri thức ngoài là code của bộ đối chiếu ([`../external-kb/server.py`](../external-kb/server.py), `bin/parity up external-kb`, cổng 8092): trả `POST /retrieval` theo hợp đồng external knowledge API, kho cố định gồm các đoạn của 2 tài liệu nhỏ, điểm là tỉ lệ từ trùng nên mỗi lần chạy đều cùng kết quả.

Dify gọi máy chủ này qua `http://host.docker.internal:8092`. Khi replay vào HCC-BE (chạy trên máy, tên đó không phân giải được), dùng `--rewrite host.docker.internal:8092=localhost:8092`: request gửi đi địa chỉ thật, còn khi so thì coi như địa chỉ đã ghi.

1. **API:** danh sách, nhánh lỗi (khóa sai, địa chỉ không có máy chủ, tên rỗng), tạo, tìm, xem, sửa, `use-check`.
2. **Dataset ngoài:** nhánh lỗi tên rỗng, tạo, xem, `use-check` khi đang dùng, danh sách. So dữ liệu (`external_knowledge_bindings`).
3. **Kiểm tra truy xuất ngoài:** 2 cấu hình, `hit-testing` thường trên dataset ngoài, đổi `external_knowledge_id` và cấu hình tìm, tìm lại, lịch sử truy vấn. So dữ liệu.
4. **Xóa API đang được dùng** (nhánh lỗi), **dọn dẹp** dataset rồi API. So dữ liệu.
