# HCC-BE: chạy và kiểm tra trên máy dev

HCC-BE là bản viết lại backend của Dify 1.20.0 bằng Django 6.1.3. Đường dẫn, tên trường, mã lỗi, cookie và schema database giữ đúng như Dify, để client của Dify và bộ đối chiếu ở `parity/` dùng được nguyên vẹn. Cách cài đặt bên trong là của riêng HCC-BE.

## Cấu trúc

| Thư mục | Nội dung |
|---|---|
| `config/` | Settings đọc biến môi trường cùng tên và mặc định như Dify (`settings.py`), `test_settings.py`, ASGI, Celery |
| `core/` | Định dạng lỗi, kiểm tra payload bằng pydantic, xác thực console (cookie `access_token`, `refresh_token`, `csrf_token`), URL file có chữ ký, kho lưu trữ, mail, giới hạn tần suất, mã một lần, các lệnh quản trị |
| `apps/system/` | `setup`, `init`, `features`, `system-features`, `version`, `/health`, `/threads`, `/db-pool-stat` |
| `apps/accounts/` | Đăng nhập, khôi phục mật khẩu, lời mời, hồ sơ, đổi email, xóa tài khoản, token cá nhân, task gửi mail |
| `apps/workspaces/` | Workspace, thành viên, chuyển quyền sở hữu, cấu hình web app, API key, token tài nguyên, tag |
| `apps/files/` | Upload, xem trước, link có chữ ký, file từ URL ngoài, logo web app |
| `apps/applications/`, `apps/datasets/` | Bảng `apps` và `datasets`. Phase 2 chỉ cần bảng cho API key, tag và phạm vi token; phần chạy app và kho tri thức thuộc các phase sau |
| `apps/plugins/` | Client gọi plugin daemon (`daemon.py`), định hình dữ liệu daemon theo hợp đồng console (`entities.py`), route plugin và endpoint, inner API cho daemon gọi ngược (`inner.py`), upload file của plugin |
| `apps/models/` | Bảng provider của workspace, credentials (mã hóa), model tùy chỉnh, model mặc định, load balancing, model theo loại, model runtime qua daemon (`runtime.py`) |
| `core/encryption.py` | Mã hóa credentials theo cặp khóa RSA của workspace (khóa công khai ở `tenants.encrypt_public_key`, khóa riêng ở `privkeys/<tenant>/private.pem` trong kho lưu trữ) |
| `apps/datasets/` | Kho tri thức: bảng dataset, document, segment, child chunk, process rule, metadata, query, external knowledge; route console (`views.py`, `documents.py`, `external.py`), Service API `/v1/datasets` (`service_api.py`), định hình response (`fields.py`), task Celery (`tasks.py`) |
| `apps/indexing/` | Trích xuất file (`extract.py`), làm sạch (`clean.py`), cắt đoạn (`split.py`, `chunking.py`), số token GPT-2 (`tokens.py`), embedding và rerank qua daemon cùng bộ nhớ đệm embedding (`model_calls.py`), từ khóa jieba của chế độ `economy` (`keywords.py`), pipeline index một tài liệu (`runner.py`) |
| `apps/retrieval/` | Tìm kiếm ngữ nghĩa, toàn văn, lai, từ khóa; rerank bằng model hoặc trọng số; lọc metadata; kiểm tra truy xuất |
| `apps/vdb/weaviate.py` | Weaviate qua REST/GraphQL, cùng cách đặt tên class và thuộc tính như Dify |
| `apps/workflows/` | Workflow chạy bằng `graphon` 0.8.0 (ghim commit `4fa22141`, như Dify): adapter runtime (`runtime/`: model qua daemon, sandbox cho code và template, HTTP qua SSRF proxy, file, tool `time`, node knowledge-retrieval), lượt chạy và SSE (`runner.py`), chatflow (`chat.py`), bản nháp và phiên bản (`drafts.py`), biến (`variables.py`), chạy riêng một node hoặc container (`single_node.py`, `containers.py`), xem đầu ra (`inspector.py`), log và thống kê (`monitoring.py`), Service API (`service_api.py`), DSL 0.7.0 (`dsl.py`), form human-input trong trình gỡ lỗi (`human_input.py`), node cho inner API (`inner_nodes.py`), task dọn log (`tasks.py`) |
| `templates/mail/` | Nội dung mail (tiếng Anh, tiếng Việt), tự viết |
| `docker/compose.dev.yaml` | Postgres 15, Redis 6, MinIO; profile `full` thêm Weaviate, sandbox, plugin daemon, squid |
| `parity/` | Bộ đối chiếu với Dify, xem `parity/README.md` |

## Chạy

```sh
cp .env.example local-dev.vars     # đổi SECRET_KEY; file này không lên git
docker compose -f docker/compose.dev.yaml up -d
export HCC_ENV_FILE=local-dev.vars
uv sync
uv run python manage.py migrate
uv run uvicorn config.asgi:application --port 8000
uv run celery -A config worker -l info      # task gửi mail, xóa tài khoản, index tài liệu
```

Lần đầu, mở `POST /console/api/setup` để tạo chủ workspace (hoặc nạp dữ liệu từ Dify bằng `parity/bin/parity import-state`).

Trên máy 16 GB, stack này và stack Docker của Dify chạy lần lượt, không chạy cùng lúc.

### Kho tri thức

```sh
docker compose -f docker/compose.dev.yaml --profile full up -d weaviate
```

- Weaviate `1.39.13` (cùng bản với Dify), REST ở `127.0.0.1:8089`, khóa `hcc-dev-weaviate`. Trong `local-dev.vars`: `VECTOR_STORE=weaviate`, `WEAVIATE_ENDPOINT=http://localhost:8089`, `WEAVIATE_API_KEY=hcc-dev-weaviate`.
- Index tài liệu chạy bằng Celery: cần chạy worker (lệnh ở trên) thì tài liệu mới qua được trạng thái `waiting`.
- Embedding và rerank đi qua plugin daemon với model của workspace; số token của đoạn đếm bằng tokenizer GPT-2 (`tiktoken`, lần đầu tải file mã hóa và lưu đệm).

### Plugin daemon

```sh
docker compose -f docker/compose.dev.yaml --profile full up -d plugin_daemon   # cần database dify_plugin trong postgres
```

- Daemon dùng `langgenius/dify-plugin-daemon:0.6.15-local` (Apache-2.0), cổng `5013` (API) và `5003` (debug từ xa). Bước `plugin_daemon_permissions` cấp quyền ghi volume cho user 1001 của daemon.
- HCC-BE gọi daemon tại `PLUGIN_DAEMON_URL` với khóa `PLUGIN_DAEMON_KEY`; daemon gọi lại inner API tại `DIFY_INNER_API_URL` với khóa `INNER_API_KEY_FOR_PLUGIN`. Mặc định của compose đi qua recorder của bộ đối chiếu (`5012`, `5011`); không chạy recorder thì đặt `PLUGIN_DAEMON_URL=http://localhost:5013` và `HCC_INNER_API_URL=http://host.docker.internal:8000`.
- Plugin chỉ cài từ file `.difypkg` hoặc GitHub, không từ marketplace. Gói của các plugin đang dùng: `dify/docker/volumes/plugin_daemon/plugin_packages/` (chép vào `/app/storage/plugin_packages/` của daemon).
- Credentials của provider được mã hóa bằng khóa của workspace. Workspace chép từ Dify mang theo khóa công khai; `parity import-state` chép cả khóa riêng (`privkeys/`).

### Workflow

```sh
docker compose -f docker/compose.dev.yaml --profile full up -d sandbox ssrf_proxy
```

- Node code và template chạy trong `dify-sandbox` tại `CODE_EXECUTION_ENDPOINT` với khóa `CODE_EXECUTION_API_KEY` (dev: `hcc-dev-sandbox`). Khi chạy bộ đối chiếu thì đi qua cổng `5017` của recorder. Không chạy recorder thì dùng `http://localhost:8194`.
- Node http-request, file từ URL ngoài và external knowledge API đi qua squid (`SSRF_PROXY_HTTP_URL`, `SSRF_PROXY_HTTPS_URL`, dev `http://localhost:3138`). Test xóa các biến này để gọi thẳng máy chủ cục bộ.
- Lượt chạy và node execution chỉ lưu trong database: `WORKFLOW_NODE_EXECUTION_STORAGE=rdbms` và các `*_REPOSITORY` mặc định của Dify. Giá trị khác làm Django dừng lúc khởi động.
- Lệnh dừng lượt chạy đi qua Redis (`workflow:<task_id>:commands`). Sự kiện SSE được gửi ngay khi có (`core.http.live_stream`).
- Dọn log workflow: `WORKFLOW_LOG_CLEANUP_ENABLED=true` bật lịch beat `clean_workflow_runlogs_precise` (2:00 mỗi ngày). Lịch này xóa các lượt chạy cũ hơn `WORKFLOW_LOG_RETENTION_DAYS`, mỗi lần `WORKFLOW_LOG_CLEANUP_BATCH_SIZE` lượt.

## Kiểm tra

```sh
uv run ruff check .
uv run mypy apps core config
uv run python manage.py makemigrations --check --dry-run
uv run pytest                      # database test_<DB_DATABASE>, Redis DB 15, file trong thư mục tạm
cd parity && bin/parity schema-diff
cd parity && bin/parity replay a-auth-workspace,e-foundation,f-isolation,g-root-endpoints --target http://localhost:8000 --pause 70
```

CI (`.github/workflows/ci.yml`) chạy `ruff`, `mypy`, kiểm tra migration, `pytest`, và test của bộ đối chiếu.

## Schema

Model được viết tay theo `parity/schema/dify-1.20.0.sql`: tên bảng, tên cột, kiểu, `NULL`/`NOT NULL`, giá trị mặc định ở database, tên index và ràng buộc. Migration do Django sinh từ model. Một số kiểu cột cần field riêng trong `core/dbfields.py`, vì Django mặc định khác Dify:
- `timestamp without time zone`;
- khóa chính `character varying` không kèm index `_like`;
- cột `serial`;
- cột `json` (không phải `jsonb`).

`bin/parity schema-diff` phải ra 0 chỗ lệch chưa giải thích. Các chỗ lệch đã chấp nhận ghi trong `parity/schema-deviations.yaml`.

## Những gì cố ý chưa bật

Phase 1–12 trả về đúng những gì Dify 1.20.0 trả về. Vì vậy DRF, django-rest-knox và django-allauth (MFA) đã ghim trong `pyproject.toml`, nhưng chưa nằm trong `INSTALLED_APPS`: bật chúng sẽ thêm route hoặc bảng mà Dify không có. Plan tùy biến Hành Chính Công sẽ bật chúng.
