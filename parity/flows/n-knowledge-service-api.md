# Luồng (n): Service API của kho tri thức

Driver: [`../drivers/n-knowledge-service-api.py`](../drivers/n-knowledge-service-api.py). Khóa: một khóa `dataset-` cấp workspace, tạo trên console ở đầu luồng và xóa ở cuối.

1. **Nhánh lỗi xác thực:** không có khóa, khóa sai, dataset không tồn tại.
2. **Dataset:** tạo (kèm nhánh trùng tên), danh sách theo từ khóa, xem, sửa.
3. **Tạo tài liệu** bằng văn bản (`create-by-text`) và bằng file (`create_by_file`, Markdown với quy tắc `custom` có bỏ URL/email), chờ index. So dữ liệu.
4. **Tài liệu:** danh sách, tìm, xem (kể cả `metadata=without`), tải file, tải zip.
5. **Truy xuất:** `retrieve` (cấu hình mặc định, toàn văn top 2), `hit-testing`, câu hỏi rỗng. Chạy trước mọi bước index lại hay tắt tài liệu: Weaviate dọn object bị thay theo chu kỳ, nên điểm BM25 sau các bước đó phụ thuộc thời điểm.
6. **Cập nhật** bằng văn bản (`update-by-text`) và bằng file (`update_by_file`), chờ index lại. So dữ liệu sau mỗi lần.
7. **Đoạn:** danh sách, tìm theo từ khóa và trạng thái, thêm 2 đoạn, xem, sửa, tắt, xóa, nhánh lỗi. So dữ liệu.
8. **Trạng thái tài liệu:** tắt, bật, lưu trữ, bỏ lưu trữ, hành động sai. So dữ liệu sau mỗi thao tác.
9. **Metadata:** có sẵn, tạo, đổi tên, bật có sẵn, gán giá trị, tắt, xóa. So dữ liệu.
10. **Tag:** tạo, danh sách, đổi tên, gắn, xem tag của dataset, lọc dataset theo tag, gỡ, xóa.
11. **Xóa tài liệu** (kèm xóa lại), **dọn dẹp** dataset và khóa. So dữ liệu.
