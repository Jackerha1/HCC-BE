# Luồng (e): mọi route Phase 2 qua nginx, kèm nhánh lỗi

Driver: [`../drivers/e-foundation.py`](../drivers/e-foundation.py). Ghi: `bin/parity record e-foundation`.

## Nội dung

| Bước | Route |
|---|---|
| `public` | `ping` (GET và POST 405), route không tồn tại (404 HTML), `version`, `app-dsl-version`, `init`, `setup`, `system-features`, `features` khi chưa đăng nhập, `all-workspaces`, `refresh-token` không có cookie, `logout`, `oauth/*`, `email-register*` (403 khi tắt đăng ký), `activate`, `activate/check` |
| `login-errors`, `login-lockout` | sai mật khẩu, mật khẩu không phải base64, email sai dạng, payload rỗng; 6 lần sai rồi lần thứ 7 bị khóa (429) |
| `email-code-login`, `forgot-password` | gửi mã, mã sai, token sai, email khác, payload rỗng; gửi lại trong 1 phút (429); `reset-password`; đặt lại mật khẩu với token chưa xác minh, mật khẩu không khớp, mật khẩu yếu |
| `auth-checks` | thiếu hoặc sai `X-CSRF-Token`, `Authorization: Bearer` (đúng, sai, thiếu scheme), `refresh-token` |
| `system` | `features`, `features/vector-space`, `system-features/license`, `trial-models`, `spec/schema-definitions` |
| `profile`, `account-misc`, `account-delete`, `change-email`, `password` | `PATCH /account/profile` (lỗi từng trường, đổi rồi trả lại), `integrates`, `init`, `education*` (404), `avatar`, xóa tài khoản (mã sai, `feedback` trả 500 ở bản tự host), đổi email, đổi mật khẩu (các nhánh lỗi, đổi sang mật khẩu tạm rồi đổi lại) |
| `files`, `image`, `remote-files` | upload (thường, `source=datasets`, đuôi bị cấm, không có file), `preview`, link có chữ ký (đúng, `as_attachment`, chữ ký sai, thiếu tham số), `image-preview`, `account/avatar`, URL ngoài bị chặn |
| `workspace`, `custom-config` | danh sách, `summary`, `permission` (404), `dataset-operators`, `info`, `switch`, cấu hình web app, upload logo |
| `invite-errors` … `remove-member` | mời (lỗi từng trường, tự mời mình, vai trò `dataset_operator`), kiểm tra lời mời, đổi vai trò, xóa, chuyển quyền sở hữu (gửi mã, gửi lại 429, mã sai) |
| `api-keys`, `personal-access-tokens`, `resource-access-tokens` | đủ vòng đời và nhánh lỗi |
| `tags`, `tag-bindings`, `tag-cleanup` | đủ vòng đời, trùng tên, gắn vào app, kho tri thức, snippet, skill không tồn tại |

## Lưu ý khi ghi và phát lại

- Các route gửi mail chỉ cho gọi 1 lần mỗi phút cho mỗi tài khoản. Hai lần chạy phải cách nhau hơn 60 giây: `bin/parity replay e-foundation --pause 70`.
- Kịch bản **không** gọi `update-role` với `role=owner`. Dify chấp nhận lệnh này và chuyển ngay quyền sở hữu cho thành viên, chủ cũ thành `normal`. Lần ghi thử ngày 29/11/2026 đã làm vậy và phải trả lại bằng SQL. HCC-BE cài đặt đúng hành vi này, và có test riêng.
- `replace_webapp_logo` không bỏ được qua API (gửi `null` bị bỏ qua), nên kịch bản chỉ upload logo.
- Nội dung file upload không chứa mã lần chạy, vì replay gửi lại đúng blob đã ghi.
