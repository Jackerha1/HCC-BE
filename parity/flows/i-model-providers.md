# Luồng (i): model provider của workspace B

Driver: [`../drivers/i-model-providers.py`](../drivers/i-model-providers.py). Cần `model-proxy` (mọi lệnh kiểm tra model OpenAI-compatible đi qua nó) và B không có plugin nào.

## Nội dung

1. Cài OpenRouter và OpenAI-API-compatible từ file `.difypkg`.
2. Danh sách provider, tóm tắt, credits, icon, checkout-url.
3. Credentials cấp provider (OpenRouter): kiểm tra đúng và sai, tạo, trùng tên, sửa, chuyển, xóa.
4. Credentials cấp model (3 model qua `model-proxy`): kiểm tra, tạo, thêm credential thứ hai, sửa, chuyển, xóa; parameter rules.
5. Bật, tắt model; load balancing; model mặc định; model theo loại; Service API `/v1/workspaces/current/models/model-types/<type>` với API key kho tri thức.
6. Dọn hết (mặc định, model, credentials) và gỡ cả hai plugin.

## Hành vi Dify ghi được

- Credentials cấp provider gửi daemon nguyên như client nhập; Dify lưu bản daemon trả về (đã có giá trị mặc định). Credentials cấp model được điền mặc định theo schema trước khi gửi, bỏ các mặc định rỗng.
- Mô tả model tùy chỉnh (nhãn, tính năng, thuộc tính) và parameter rules lấy từ model schema của plugin (`dispatch/model/schema`, cache 1 giờ).
- Model định nghĩa sẵn xếp theo `position` của plugin; khóa vị trí tra theo giá trị loại model (`text-embedding`), nên plugin ghi `text_embedding` giữ thứ tự khai báo cho loại đó.
- `POST default-model` thay toàn bộ danh sách mặc định. `preferred_provider_type` luôn là `custom` khi không có quota hệ thống.
