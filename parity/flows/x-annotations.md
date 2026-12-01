# Luồng (x): annotation

Driver: [`../drivers/x-annotations.py`](../drivers/x-annotations.py). Ghi: `bin/parity record x-annotations --recording rec-1` (và `rec-2`).

1. **console:empty, enable:** cấu hình annotation khi chưa bật; bật trả lời theo annotation (job nền, hỏi trạng thái tới khi xong); đổi ngưỡng điểm.
2. **console:add, list, edit:** thêm tự do và từ một tin nhắn; danh sách, từ khóa, số lượng; lọc hội thoại có annotation; sửa.
3. **console:reply:** câu hỏi trùng annotation được trả lời từ annotation (stream từng ký tự, usage bằng 0, `annotation_reply` trong `message_end`); câu không khớp để model trả lời; lịch sử trúng.
4. **console:export-import:** xuất; nhập CSV một dòng (các dòng cùng một lần nhập có cùng giây tạo, Dify trả theo thứ tự bất kỳ); file không phải CSV.
5. **service:*:** Service API `/v1/apps/annotations` và `annotation-reply` (tắt, bật, trạng thái).
6. **console:delete, disable:** xóa một, xóa theo `annotation_id`, xóa hết; tắt; tắt lần nữa (Dify không tạo job, trạng thái giữ `waiting`); chat sau khi tắt.

## Hành vi Dify 1.20.0 đo được

- Cả `enable` và `disable` đều bắt buộc thân `{score_threshold, embedding_provider_name, embedding_model_name}` (422 nếu thiếu).
- Hành động sai: console trả lỗi pydantic của `AnnotationReplyStatusQuery`, Service API trả lỗi của `literal['enable','disable']`.
- Bản ghi không có lệnh embedding nào phía daemon (Dify index annotation ngoài request), nên luồng này không so các lệnh embedding.
