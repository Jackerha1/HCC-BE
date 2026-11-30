# Luồng (m): tìm kiếm và chế độ economy

Driver: [`../drivers/m-knowledge-retrieval.py`](../drivers/m-knowledge-retrieval.py). Tài liệu: `txt`, `md`, `html`, `csv` nhỏ (xem luồng k). Rerank `cohere/rerank-v3.5` qua `model-proxy`.

1. **Kho `high_quality`** (3 file, `automatic`), chờ index, gán metadata `van_ban` (chuỗi) và `nam` (số), bật metadata có sẵn. So dữ liệu.
2. **Kiểm tra truy xuất** với 3 câu hỏi cho mỗi cấu hình: ngữ nghĩa (không rerank, có rerank, có ngưỡng điểm), toàn văn (top 4, top 2), lai (trọng số 0,7/0,3; rerank bằng model; rerank kèm ngưỡng).
3. **Lọc metadata** trong kiểm tra truy xuất: `is`, `<` kết hợp `or` với `contains`, `start with` trên `document_name`.
4. **Nhánh lỗi:** câu hỏi rỗng, câu hỏi quá 250 ký tự, `keyword_search` trên kho `high_quality`.
5. **Lịch sử truy vấn** (2 trang). So dữ liệu (`dataset_queries`).
6. **Đổi cấu hình tìm kiếm mặc định** của dataset rồi kiểm tra truy xuất không gửi `retrieval_model`.
7. **Kho `economy`** (bảng từ khóa jieba): tạo, chờ, so dữ liệu (bảng từ khóa), tìm `keyword_search` 3 câu, nhánh lỗi tìm ngữ nghĩa, sửa từ khóa của đoạn và thêm đoạn có từ khóa, so dữ liệu, tìm lại.
8. **Dọn dẹp:** xóa hai dataset, so dữ liệu.

Không có bước chuyển `economy` ↔ `high_quality`: Dify 1.20.0 chạy task tạo vector trước khi thay đổi được lưu, nên có lần tạo đủ vector, có lần không (bản ghi có 32 vector, lần replay không có vector nào). HCC-BE làm theo nhánh thành công đã quan sát: lên `high_quality` thì tạo vector cho mọi đoạn đang bật và ghi `index_struct`, về `economy` thì xóa class trong Weaviate, giữ `index_struct` và bảng từ khóa.
