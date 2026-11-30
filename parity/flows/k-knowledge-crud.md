# Luồng (k): kho tri thức trên console, đủ các loại file

Driver: [`../drivers/k-knowledge-crud.py`](../drivers/k-knowledge-crud.py). Ghi: `bin/parity record k-knowledge-crud`.

Tài liệu dùng: 8 file nhỏ do [`../drivers/build-small-docs.py`](../drivers/build-small-docs.py) cắt từ văn bản GPLX thật (`HCC/HCC/kb-docs`), mỗi file vài KB: `txt` (2 file, một file theo định dạng của kho GPLX với dấu phân cách `\n§§§\n`), `md`, `html`, `csv`, `xlsx`, `docx`, `pdf`. Script sinh lại đúng từng byte mỗi lần chạy. Workspace A, embedding `baai/bge-m3` qua `model-proxy`.

## Các bước

1. **Cấu hình:** quy tắc xử lý mặc định, phương thức tìm kiếm, địa chỉ Service API, metadata có sẵn.
2. **Tạo dataset rỗng** `parity k <mã>`. Nhánh lỗi: trùng tên (409), tên rỗng (422). Xem, sửa mô tả và quyền, các route phụ (`use-check`, `related-apps`, `error-docs`, `auto-disable-logs`, `indexing-status`, `permission-part-users`, `metadata`, `queries`, danh sách tài liệu). **So dữ liệu bên trong:** `empty`.
3. **Tải 8 file lên** và **ước tính** từng file với chế độ `automatic` (so nội dung xem trước, tức là kết quả trích xuất và cắt đoạn), 6 quy tắc `custom`/`hierarchical` khác nhau, và một lần ước tính `economy` cho 2 file.
4. **Thêm cả 8 file vào dataset** trong một lô (`automatic`, `high_quality`), chờ index xong. So dữ liệu: `indexed` (đoạn, số token, hash, vector trong Weaviate).
5. **Xem:** danh sách tài liệu (phân trang, tìm theo tên), chi tiết với `metadata=all|only|without`, tiến độ, quy tắc xử lý, danh sách đoạn của từng tài liệu, tìm đoạn theo từ khóa.
6. **Đoạn:** thêm, sửa (kèm từ khóa), tắt, bật, xóa (hai route xóa), nhánh lỗi. So dữ liệu sau mỗi thao tác.
7. **Tài liệu:** đổi tên, tắt/bật, lưu trữ/bỏ lưu trữ theo lô, hành động sai, tạm dừng/chạy tiếp (nhánh lỗi vì tài liệu đã xong), tải file gốc, tải zip, các route phụ. So dữ liệu sau mỗi thao tác.
8. **Metadata:** tạo 3 trường (chuỗi, số, thời gian), nhánh trùng tên và trùng tên có sẵn, đổi tên, bật metadata có sẵn, gán giá trị cho 2 tài liệu, sửa metadata kiểu cũ, tắt metadata có sẵn, xóa một trường. So dữ liệu.
9. **Nhập đoạn từ CSV:** tải CSV, chạy job, chờ xong. So dữ liệu.
10. **Xóa tài liệu** bằng hai route. So dữ liệu.
11. **Dọn dẹp:** xóa dataset (luôn chạy). So dữ liệu: `dataset-deleted` (không còn dòng, không còn class trong Weaviate).

## Tính lặp lại

Mỗi lần chạy tạo dataset mới. Các thao tác có task chạy nền (tắt, bật, lưu trữ, xóa) luôn có một lần so dữ liệu ngay sau đó; lần so này chờ tới khi dữ liệu ngừng thay đổi, nên request tiếp theo không gặp lỗi "đang index" của Dify.
