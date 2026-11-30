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

## Chi tiết đo được (Phase 5)

- `dataset_ids` được mã hóa bằng AES-256-CBC, khóa là `sha256(id workspace)`, IV là 16 byte đầu của khóa, đệm PKCS7, rồi base64. Cùng một id luôn cho cùng một chuỗi, nên lần xuất và lần xuất lại khớp nhau. Kiểm chứng: giải mã giá trị trong rec-1 ra đúng id của dataset `GPLX (parity, model-proxy)`.
- `dependencies` liệt kê plugin của mọi model mà graph dùng, theo cách plugin đó được cài trong workspace. Cài từ marketplace thì có dạng `{"type": "marketplace", "value": {"marketplace_plugin_unique_identifier", "version": null}, "current_identifier": null}`.
- `app.yaml` và `manifest.yaml` là YAML khóa xếp theo thứ tự, giữ nguyên chữ Unicode. Tên file là slug của tên app: chữ thường, ký tự ngoài `a-z0-9` thành `-`.
- Câu trả lời của import có `permission_keys: []`. Site lấy từ mục `site` của DSL.

## Replay vào HCC-BE

`11/11` cho mỗi lần ghi. Ở Dify, plugin `langgenius/openai_api_compatible` được cài từ marketplace (setup của bộ đối chiếu). Daemon dev của HCC-BE lại ghi nó là `package`, vì gói được chép từ Dify sang. Trước khi replay, đặt lại nguồn cài cho khớp:

```sh
docker exec -i hcc-dev-postgres-1 psql -U postgres -d dify_plugin -c \
  "update plugin_installations set source='marketplace' where plugin_unique_identifier like 'langgenius/%' and source='package'"
```

Chỉ đổi dữ liệu dev. Code vẫn ghi dạng dependency theo đúng nguồn cài, nên `bin/parity reset-plugins` (cài lại bằng gói) sẽ làm lệch bước này lần nữa.
