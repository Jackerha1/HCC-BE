# Luồng (d): xuất và nhập DSL

Driver: [`../drivers/d-dsl-export-import.py`](../drivers/d-dsl-export-import.py). Ghi: `bin/parity record d-dsl-export-import`.

## Hợp đồng quan sát được ở Dify 1.20.0

- `GET /console/api/apps/<id>/export?include_secret=false` trả `application/zip`, tên file `<slug>.ifpkg`. Gói gồm:
  - `manifest.yaml`: `format: dify.app`, `format_version: 2`, kèm danh sách `apps` có `path`, `sha256` và `size`;
  - `app.yaml`: DSL `version: 0.7.0`, `kind: app`.
- Trong DSL, `dataset_ids` của node knowledge-retrieval được **mã hóa theo workspace**, không phải ID thô. Nhập lại trong cùng workspace thì giải mã ra đúng dataset cũ.
- `POST /console/api/apps/imports` nhận một trong hai dạng:
  - multipart, trường `file` là gói `.ifpkg` (bắt buộc đuôi `.ifpkg`), kèm các trường form như `name`;
  - JSON `{"mode": "yaml-content", "yaml_content": ..., "name": ...}`.
- Mã trả về: 200 khi nhập xong, 202 khi cần xác nhận (`POST /apps/imports/<import_id>/confirm`), 400 khi lỗi.

## Thao tác tương ứng trên Dify web

1. Đăng nhập. **Studio → app sao chép → Xuất DSL**, không kèm secret.
2. **Studio → Nhập DSL → tải file:** tải gói `.ifpkg` vừa xuất lên, đặt tên `parity dsl <mã>`.
3. Kiểm tra phụ thuộc plugin của app vừa nhập (`check-dependencies`).
4. Mở app vừa nhập: chi tiết app, bản nháp workflow.
5. Xuất lại app vừa nhập. Fixture so từng file trong gói. Không so cả gói zip, vì mốc thời gian bên trong zip đổi mỗi lần xuất.
6. Nhập cùng DSL bằng chế độ JSON `yaml-content`, mở app đó rồi xóa.
7. Xóa app nhập từ gói (luôn chạy).
