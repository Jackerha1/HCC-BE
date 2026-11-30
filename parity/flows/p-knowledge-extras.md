# Luồng (p): các route kho tri thức còn lại

Driver: [`../drivers/p-knowledge-extras.py`](../drivers/p-knowledge-extras.py). Phủ các route Phase 4 mà luồng k–o không gọi.

1. **Bật/tắt Service API của một dataset** (`api-keys/<status>`, kèm trạng thái sai).
2. **Tài liệu lỗi:** một file PDF hỏng và một file txt, mỗi file một lô. So dữ liệu. `error-docs`, ước tính theo lô và theo tài liệu khi đã xong hoặc lỗi, route chung `processing/<action>` với hành động sai, `retry` với tài liệu đã xong và với tài liệu lỗi, chờ, so dữ liệu.
3. **Ước tính cha–con có nhiều đoạn con:** chế độ full-doc, đoạn con tối đa 60 ký tự, để đoạn cha có hơn 50 đoạn con (`CHILD_CHUNKS_PREVIEW_NUMBER`).
4. **Các tính năng đang tắt:** sinh tóm tắt (danh sách rỗng và có tài liệu), các route nâng cấp KnowledgeFS và danh sách job.
5. **Service API, các cách viết route khác:** xem danh sách khóa dataset (`GET datasets/api-keys`), `create_by_text`, `create-by-file`, `update_by_text`, `update-by-file`, sửa tên tài liệu (`PATCH`). So dữ liệu.
6. **Service API, đoạn con** trên một kho cha–con: xem, thêm, sửa, xóa, xóa lại. So dữ liệu.
7. **Dọn dẹp:** xóa dataset và khóa. So dữ liệu.
