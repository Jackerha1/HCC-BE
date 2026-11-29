# Luồng (b): kho tri thức GPLX với 3 chế độ cắt đoạn

Driver: [`../drivers/b-knowledge-gplx.py`](../drivers/b-knowledge-gplx.py). Ghi: `bin/parity record b-knowledge-gplx`.

Tài liệu dùng: `HCC/HCC/kb-docs/12_2025_TT-BCA.txt`, file nhỏ nhất trong 6 văn bản GPLX (117 KB). Embedding dùng `baai/bge-m3`, rerank dùng `cohere/rerank-v3.5`. Cả hai đi qua provider OpenAI-API-compatible tới `model-proxy`, nên kết quả cố định giữa các lần chạy.

## Thao tác tương ứng trên Dify web (lặp cho từng chế độ)

| Chế độ | `process_rule` | `doc_form` |
|---|---|---|
| `automatic` | quy tắc mặc định của Dify | `text_model` |
| `custom` | dấu phân cách `\n§§§\n`, tối đa 1000 token, chồng lấn 50 | `text_model` |
| `hierarchical` | đoạn cha: `\n§§§\n`, tối đa 4000 token. Đoạn con: `\n`, tối đa 512 token | `hierarchical_model` |

1. **Kiến thức → Tạo:** tải file lên (`POST /console/api/files/upload`).
2. Chọn chế độ cắt đoạn và xem ước tính (`POST /datasets/indexing-estimate`).
3. Lưu và xử lý (`POST /datasets/init`). Đổi tên dataset thành `parity <chế độ> <mã>`.
4. Chờ index xong: hỏi lặp `indexing-status`. Các lần hỏi lặp được đánh dấu poll, nên lúc replay chỉ so trạng thái cuối.
5. Xem dataset, danh sách tài liệu, chi tiết tài liệu, quy tắc xử lý, 10 đoạn đầu. Ở chế độ `hierarchical` xem thêm đoạn con của đoạn đầu tiên.
6. **Kiểm tra truy xuất:** "Hồ sơ đổi giấy phép lái xe gồm những gì?", tìm ngữ nghĩa, top 4, có rerank.
7. Dọn dẹp: xóa cả 3 dataset (luôn chạy).

## Tính lặp lại

Mỗi lần chạy tạo dataset mới, nên các số đếm như `hit_count` luôn bắt đầu từ 0. Lần ghi đầu tiên gọi embedding thật qua OpenRouter. Từ lần thứ hai, `model-proxy` trả lại kết quả đã lưu.
