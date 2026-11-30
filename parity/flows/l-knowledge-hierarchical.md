# Luồng (l): kho tri thức cha–con

Driver: [`../drivers/l-knowledge-hierarchical.py`](../drivers/l-knowledge-hierarchical.py). Tài liệu: `tt12-kb-format.txt`, `tt12-trich.pdf`, `luat36-dieu-57.md` (hai tài liệu của kho thứ nhất không có dòng trùng nhau: đoạn con trùng nội dung có cùng vector, Weaviate trả các khoảng cách bằng nhau theo thứ tự không cố định) (xem luồng k).

1. **Đoạn cha theo đoạn văn** (`parent_mode=paragraph`, cha `\n§§§\n` tối đa 4000 token, con `\n` tối đa 512): tạo bằng `datasets/init` với 2 file, chờ index. So dữ liệu.
2. **Xem:** dataset, tài liệu, quy tắc xử lý, đoạn cha (kèm đoạn con), đoạn con phân trang và tìm theo từ khóa.
3. **Đoạn con:** thêm, sửa, xóa, nhánh lỗi (xóa lại, nội dung rỗng), sửa theo lô (lô thay toàn bộ danh sách: đoạn không có trong lô bị xóa). So dữ liệu sau mỗi thao tác.
4. **Sửa đoạn cha:** không sinh lại và có sinh lại đoạn con; thêm đoạn cha bằng tay. So dữ liệu.
5. **Kiểm tra truy xuất** (chạy ngay sau bước xem, trước mọi thao tác sửa đoạn: Weaviate dọn object đã xóa theo chu kỳ nên điểm BM25 sau khi sửa phụ thuộc thời điểm): tìm ngữ nghĩa và toàn văn, kết quả trả về đoạn cha kèm đoạn con khớp.
6. **Đoạn cha là cả tài liệu** (`parent_mode=full-doc`) với file Markdown: tạo, chờ, so dữ liệu, xem đoạn con, kiểm tra truy xuất.
7. **Dọn dẹp:** xóa cả hai dataset, so dữ liệu.
