# Luồng (h): quản lý plugin trong workspace B

Driver: [`../drivers/h-plugins.py`](../drivers/h-plugins.py). Cần `setup-isolation` (workspace B) và B không có plugin nào (`bin/parity reset-plugins`).

## Nội dung

1. Quyền cài và debug plugin, khóa debug, cài đặt tự nâng cấp (đổi, loại trừ, trả về mặc định).
2. Lỗi của mọi nguồn cài: gói hỏng, bundle hỏng, mã gói không có, release GitHub không tồn tại.
3. `install/github` với gói daemon đã lưu (không tải từ GitHub), rồi gỡ.
4. Upload và cài gói OpenAI-API-compatible 0.0.87 từ file `.difypkg` trong `dify/docker/volumes/plugin_daemon/plugin_packages/`, chờ task.
5. Danh sách, id đã cài, phiên bản mới nhất, manifest, readme, icon, asset; xóa task; gỡ plugin.

Mỗi request client được ghi kèm các lệnh backend gọi daemon (`api->daemon`).

## Hành vi Dify ghi được

- Lỗi daemon thường trả `400 plugin_error` với đúng câu của daemon; riêng `upload/bundle` trả `400 invalid_param` dạng `req_id: <10 hex> PluginDaemonBadRequestError: ...`; lỗi nội bộ của daemon thành `500`.
- `list/latest-versions` hỏi thẳng marketplace (`POST /api/v1/plugins/batch`) khi `MARKETPLACE_ENABLED` bật.
- `plugin/tool/list` kèm 4 tool dựng sẵn của Dify (`audio`, `code`, `time`, `webscraper`).
