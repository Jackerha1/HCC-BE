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
| `apps/plugins/` | Client gọi plugin daemon (`daemon.py`), định hình dữ liệu daemon theo hợp đồng console (`entities.py`), route plugin và endpoint, inner API cho daemon gọi ngược (`inner.py`), upload file của plugin |
| `apps/models/` | Bảng provider của workspace, credentials (mã hóa), model tùy chỉnh, model mặc định, load balancing, model theo loại, model runtime qua daemon (`runtime.py`) |
| `core/encryption.py` | Mã hóa credentials theo cặp khóa RSA của workspace (khóa công khai ở `tenants.encrypt_public_key`, khóa riêng ở `privkeys/<tenant>/private.pem` trong kho lưu trữ) |
| `apps/datasets/` | Kho tri thức: bảng dataset, document, segment, child chunk, process rule, metadata, query, external knowledge; route console (`views.py`, `documents.py`, `external.py`), Service API `/v1/datasets` (`service_api.py`), định hình response (`fields.py`), task Celery (`tasks.py`) |
| `apps/indexing/` | Trích xuất file (`extract.py`), làm sạch (`clean.py`), cắt đoạn (`split.py`, `chunking.py`), số token GPT-2 (`tokens.py`), embedding và rerank qua daemon cùng bộ nhớ đệm embedding (`model_calls.py`), từ khóa jieba của chế độ `economy` (`keywords.py`), pipeline index một tài liệu (`runner.py`) |
| `apps/retrieval/` | Tìm kiếm ngữ nghĩa, toàn văn, lai, từ khóa; rerank bằng model hoặc trọng số; lọc metadata; kiểm tra truy xuất |
| `apps/vdb/weaviate.py` | Weaviate qua REST/GraphQL, cùng cách đặt tên class và thuộc tính như Dify |
| `apps/workflows/` | Workflow chạy bằng `graphon` 0.8.0 (ghim commit `4fa22141`, như Dify): adapter runtime (`runtime/`: model qua daemon, sandbox cho code và template, HTTP qua SSRF proxy, file, tool `time`, node knowledge-retrieval), lượt chạy và SSE (`runner.py`), chatflow (`chat.py`), bản nháp và phiên bản (`drafts.py`), biến (`variables.py`), chạy riêng một node hoặc container (`single_node.py`, `containers.py`), xem đầu ra (`inspector.py`), log và thống kê (`monitoring.py`), Service API (`service_api.py`), DSL 0.7.0 (`dsl.py`), form human-input trong trình gỡ lỗi (`human_input.py`), node cho inner API (`inner_nodes.py`), task dọn log (`tasks.py`) |
| `apps/apps_runtime/` | App cơ bản `chat`, `completion`, `agent-chat` (Phase 6): kiểm tra input theo form (`inputs.py`), một lượt trả lời từ prompt tới SSE, dừng, usage (`generate.py`), đặt tên hội thoại và gợi ý câu hỏi tiếp (`naming.py`), 8 route sinh prompt và sinh workflow (`generators.py`). Prompt cho model là prompt riêng của HCC-BE |
| `apps/rag_pipeline/` (Phase 8) | Kho tri thức dạng pipeline: bảng `pipelines` và mẫu (`models.py`), tạo kho, nhập/xuất DSL 0.1.0, xuất bản (`service.py`), chạy nháp và chạy bản đã xuất bản, job `priority_rag_pipeline_run_task`/`rag_pipeline_run_task` (`runs.py`, `tasks.py`), chạy node datasource (`datasource_runtime.py`), node `knowledge-index` và ghi đoạn (`indexing.py`), mẫu riêng của HCC-BE (`templates.py`), chuyển kho cũ sang pipeline (`transform.py`, cài plugin còn thiếu từ gói kèm trong `plugins/`), Service API (`service_api.py`) |
| `apps/datasources/` (Phase 8) | Credential và OAuth của plugin datasource (`plugin.py`, `views.py`), crawl web qua Firecrawl (`crawl.py`), Notion (`notion.py`), job đồng bộ lại tài liệu web và Notion (`tasks.py`), inner API `invoke/datasource` (`inner.py`) |
| `apps/agent_apps/` (Phase 8) | Agent của roster và agent riêng của node workflow: bảng agent, cấu hình (soul) theo snapshot, bản nháp chung và bản nháp build của từng tài khoản, phiên bản (`models.py`, `service.py`), schema sinh từ OpenAPI của Dify (`schemas.py`, `scripts/gen_agent_schemas.py`), route console (`views.py`), file và skill cấu hình (`config_package.py`), node `agent_v2` (`node_composer.py`, `node_views.py`), lượt chat qua agent backend (`chat.py`, `build_chat.py`, `backend_client.py`, `runtime.py`), inner API cho agent backend gọi ngược (`inner.py`), log và thống kê (`logs.py`), job `collect_agent_resources` (`tasks.py`) |
| `apps/skills/` (Phase 8) | Skill của workspace: cây file nháp, xuất bản thành gói zip có manifest, khôi phục, nhập, nhân bản, tag (`service.py`), trợ lý viết skill bằng model (`assistant.py`, prompt riêng của HCC-BE) |
| `agent_backend/` (Phase 8) | Dịch vụ chạy agent (Starlette, `pydantic-ai-slim` 2.54.0): binding workspace, lượt chạy và sự kiện SSE lưu ở Redis (`runs.py`), model gọi qua inner API của HCC-BE (`model.py`), tool shell, tool Dify, tìm tri thức, đọc media (`tools.py`), stub cho job trong sandbox gọi lại (`app.py`) |
| `agent_sandbox/` (Phase 8) | Container chạy job shell của agent (`server.py`) và lệnh `dify-agent` trong container (`dify_agent_cli.py`: tải file, kéo file và skill cấu hình, đẩy ghi chú cấu hình) |
| `apps/applications/` (Phase 6) | Route console của app (`console.py`: danh sách, sao, site, debug, hội thoại, tin nhắn, phản hồi, thống kê), định hình hội thoại và tin nhắn (`messages.py`), task xóa app, dọn hội thoại đã xóa (`tasks.py`) |
| `apps/service_api/`, `apps/web_api/` | Service API `/v1` (xác thực bằng API key của app, end user theo `user`) và web app `/api` (passport, token HS256 ký bằng `SECRET_KEY`) |
| `apps/annotations/` | Chú thích, trả lời theo chú thích (tìm trong collection Weaviate `Vector_index_<id>_Node` của app), job bật/tắt và nhập/xuất hàng loạt (`tasks.py`), lịch sử trúng |
| `apps/moderation/` | Kiểm duyệt cho input và output: từ khóa, API extension (`overridden` hoặc chặn), model moderation của plugin (Phase 9) |
| `apps/tracing/` (Phase 9) | Kiểm cấu hình và gửi trace tới 11 nhà cung cấp (`verify.py`, `exporters.py`, OTLP ở `otlp.py`), job giao, thử lại theo khóa job, dọn trace agent cũ (`tasks.py`), heartbeat cộng đồng, OpenTelemetry của chính backend (`otel.py`) |
| `apps/snippets/` (Phase 9) | Snippet: bảng, bản nháp, chạy, xuất bản, DSL 0.2.0, node agent của snippet |
| `apps/openapi/` (Phase 9) | `/openapi/v1` cho CLI: OAuth device flow, token `dfoa_`, catalog, thao tác app, lượt chạy, workspace (`cli_apps.py`, `cli_runs.py`, `cli_workspace.py`); OAuth provider |
| `apps/collaboration/` (Phase 9) | Bình luận workflow kèm thư nhắc tên, socket.io cộng tác |
| `apps/explore/`, `apps/extensions/`, `apps/community/` (Phase 9) | Explore (app đã cài, app gợi ý builtin); API extension và external data tool; các route và job bản Community trả lời thay dịch vụ enterprise (RBAC tắt, evaluation, file scan, lưu trữ lượt chạy, onboarding) |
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
uv run celery -A config worker -l info -Q celery,workflow_team,workflow_based_app_execution   # mail, xóa tài khoản, index tài liệu, lượt chạy trigger, lượt chạy streaming, chạy tiếp lượt tạm dừng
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
- Plugin nhận file (như Dify Extractor của kho đã chuyển sang pipeline) tải file qua URL có chữ ký theo `INTERNAL_FILES_URL` (địa chỉ của HCC-BE nhìn từ container daemon, ví dụ `http://host.docker.internal:8000`); để trống thì dùng `FILES_URL`.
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
- Lượt chạy streaming của app workflow và chatflow (chạy nháp ở console, web app, Service API chế độ streaming) chạy trong worker bằng task `workflow_based_app_execution_task` ở hàng `workflow_based_app_execution`, như Dify (`apps/workflows/execution.py`). API chuyển tiếp sự kiện của lượt chạy qua Redis stream `workflow_run_events:<kênh>`. Không có worker nghe hàng này thì stream chỉ có `ping` đầu. Chế độ blocking, chạy riêng iteration hoặc loop, chạy một node và webhook debug vẫn chạy trong API.
- Dọn log workflow: `WORKFLOW_LOG_CLEANUP_ENABLED=true` bật lịch beat `clean_workflow_runlogs_precise` (2:00 mỗi ngày). Lịch này xóa các lượt chạy cũ hơn `WORKFLOW_LOG_RETENTION_DAYS`, mỗi lần `WORKFLOW_LOG_CLEANUP_BATCH_SIZE` lượt.

### Agent (roster agent, agent backend, sandbox)

```sh
docker compose -f docker/compose.dev.yaml --profile full up -d --build agent_sandbox
AGENT_BACKEND_API_TOKEN=<AGENT_BACKEND_API_TOKEN> AGENT_BACKEND_INNER_API_KEY=<INNER_API_KEY> \
  AGENT_BACKEND_SANDBOX_TOKEN=hcc-dev-agent-sandbox AGENT_BACKEND_REDIS_URL=redis://:<REDIS_PASSWORD>@localhost:6389/2 \
  uv run uvicorn agent_backend.app:app --port 5050
```

- HCC-BE gọi agent backend tại `AGENT_BACKEND_BASE_URL` với `AGENT_BACKEND_API_TOKEN`. Agent backend gọi lại inner API của HCC-BE (`AGENT_BACKEND_HCC_API_URL`, mặc định `http://localhost:8000`) bằng `INNER_API_KEY`; cần `INNER_API=true` trong `local-dev.vars`.
- Sandbox nghe ở `127.0.0.1:5004` (`AGENT_BACKEND_SANDBOX_URL`, khóa `AGENT_BACKEND_SANDBOX_TOKEN`). Job trong sandbox gọi stub của agent backend và tải file của HCC-BE qua `host.docker.internal` (`AGENT_BACKEND_STUB_URL_FOR_SANDBOX`, `AGENT_BACKEND_FILES_URL_FOR_SANDBOX`).
- Khi chạy bộ đối chiếu, các địa chỉ này đi qua cổng phụ của recorder: API→agent `5020`, agent→API `5021`, agent→sandbox `5022`, sandbox→agent `5024`.
- App `agent` trả lời ở Service API `/v1/chat-messages` chế độ streaming; chế độ blocking trả 400 như Dify. Câu lệnh của lượt chạy build (`build_chat.py`) và của trợ lý skill là của HCC-BE.
- Node `agent_v2` của workflow lưu được cấu hình nhưng không chạy được, như bản Community của Dify 1.20.0: lượt chạy có node này báo lỗi `No class mapping found for node type: agent_v2`.
- Sandbox (`agent_sandbox/server.py`) có cùng API job như sandbox cục bộ của Dify: chạy, danh sách, trạng thái, `log/tail`, `wait`, `input` (chỉ job pty), `terminate`, xóa (job đang chạy trả 409), `snapshot/save|restore` thư mục home, `healthz`. Trong sandbox, lệnh `dify-agent` (`agent_sandbox/dify_agent_cli.py`) gọi stub của agent backend: `file upload|download|public-url`, `config manifest`, `config prompt|note pull|push`, `config env push`, `config files|skills pull|push|delete`, `connect`. Ghi cấu hình chỉ được với bản nháp build; bản khác trả 403 `config_not_writable`.
- Biến của agent, mặc định như Dify: `AGENT_APP_TEXT_DELTA_DEBOUNCE_SECONDS` (0.5: gộp chữ trả về trong khoảng này), `AGENT_BACKEND_STREAM_READ_TIMEOUT_SECONDS` (30) và `AGENT_BACKEND_STREAM_MAX_RECONNECTS` (3: mở lại stream sự kiện sau sự kiện cuối đã đọc), `AGENT_BACKEND_BINDING_FILE_DOWNLOAD_TIMEOUT_SECONDS` (240), `AGENT_BACKEND_HOME_SNAPSHOT_TIMEOUT_SECONDS` (45). `AGENT_SANDBOX_METERING_ENABLED` (tắt) chỉ dùng cho sandbox E2B, HCC-BE không có.
- Áp dụng build chat thì giữ thư mục home cho phiên bản và xóa bản nháp build cùng workspace và binding của nó. Xóa agent thì job `tasks.collect_agent_resources_task.collect_agent_resources` hủy binding và snapshot ở agent backend rồi xóa các dòng `agent_*` (như Dify).

### App cơ bản, Service API, web app

- Lượt trả lời có thể dừng bằng Redis (`generate_task_stopped:<task_id>`). Khi dừng, stream đóng lời gọi model và `message_end` mang usage bằng 0, như Dify.
- Lượt chạy workflow dừng ngay khi thấy cờ dừng (`workflow_stop:<task_id>`), không chờ graphon tắt các luồng con.
- Giá trị lớn của workflow (đầu vào, đầu ra của node, biến nháp) bị cắt theo `WORKFLOW_VARIABLE_TRUNCATION_MAX_SIZE`, `WORKFLOW_VARIABLE_TRUNCATION_STRING_LENGTH`, `WORKFLOW_VARIABLE_TRUNCATION_ARRAY_LENGTH`. Bản đầy đủ lưu thành file, tải qua `full_content` (`apps/workflows/truncation.py`). Biến dài hơn `MAX_VARIABLE_SIZE` bị từ chối.
- Xóa hội thoại (Service API, web app, console) đánh dấu ngay rồi giao task `delete_conversation_related_data` xóa hẳn cùng tin nhắn. Console chỉ xóa hội thoại của chính tài khoản (debugger). Lịch beat `conversation_cleanup_sweeper` (`ENABLE_CONVERSATION_CLEANUP_TASK`, mỗi `CONVERSATION_CLEANUP_TASK_INTERVAL` phút) dọn các hội thoại đã đánh dấu mà task chưa xóa.
- Lần dùng API key được ghi vào hash Redis `api_token_last_used`; `last_used_at` chỉ có sau lịch beat `batch_update_api_token_last_used` (mỗi `API_TOKEN_LAST_USED_UPDATE_INTERVAL` phút), như Dify.
- Không có model mặc định cho workspace thì không đặt tên hội thoại bằng model: tên là câu hỏi, cắt như Dify (Service API 50 ký tự, debugger và web app 20 ký tự).
- Số lượt trả lời chạy cùng lúc của một app (`apps/apps_runtime/ratelimit.py`): `max_active_requests` của app, nếu không có thì `APP_DEFAULT_ACTIVE_REQUESTS`; `APP_MAX_ACTIVE_REQUESTS` khác 0 thì chặn trên. Mỗi lượt giữ một chỗ trong hash Redis `app_active_requests:<app_id>` từ trước khi tạo hội thoại tới khi kết thúc. App đầy thì trả 400 `invalid_param`.
- Kiểm duyệt đầu ra khi stream: gom chữ tới `MODERATION_BUFFER_SIZE` ký tự rồi kiểm tra và gửi một sự kiện `message`. Trúng từ khóa thì gửi `message_replace` với câu thay thế. Nếu trúng trước khi hết câu trả lời thì kết thúc như lệnh dừng, nhưng vẫn đọc hết stream của model. Chế độ blocking kiểm tra từng đoạn `MODERATION_NON_STREAM_SEGMENT_SIZE` ký tự.
- Stream SSE (câu trả lời của app và lượt chạy workflow) có `event: ping` ở mỗi mốc 10 giây kể từ lúc bắt đầu, dù giữa đó có sự kiện hay không (`core.http.Pings`). Stream workflow còn có một `ping` ở đầu, như Dify.
- Client stream ngắt kết nối: lượt trả lời của app cơ bản dừng tại đó và tin nhắn giữ nguyên như lúc tạo (câu trả lời rỗng, 0 token), như Dify. Lượt chạy workflow vẫn chạy hết (`core.http.live_stream`, tham số `on_gone`).
- Node của graphon chạy trong các thread worker. `ConnectionLayer` (`apps/workflows/runner.py`) trả kết nối database của thread về pool sau mỗi node, nếu không pool (`SQLALCHEMY_POOL_SIZE` + `SQLALCHEMY_MAX_OVERFLOW`) sẽ cạn sau vài chục lượt chạy.
- Node knowledge-retrieval của workflow gộp child chunk về segment cha như hit testing (`apps.retrieval.search.by_segment`): dataset parent-child trả segment cha, điểm là điểm cao nhất của các con.

### Tool, MCP, agent, trigger, human input

- Tool dựng sẵn (`apps/tools/builtin.py`: time, code, webscraper, audio) là bản của HCC-BE, nhãn và mô tả tự viết. Tool plugin chạy qua daemon; tool `api` từ OpenAPI (`apps/tools/openapi.py`), tool workflow và tool MCP (`apps/tools/mcp_client.py`: streamable HTTP và HTTP+SSE, OAuth có PKCE và đăng ký client động). File tool sinh ra mở qua `/files/tools/<id>.<ext>` có chữ ký.
- MCP server của app: `/mcp/server/<code>/mcp` (`apps/mcp`).
- App agent-chat chạy function calling qua daemon (`apps/agents/chat_runner.py`); log ở `/console/api/apps/<id>/agent/logs`. Node `agent` của workflow gọi chiến lược của plugin (`dispatch/agent_strategy/invoke`); plugin gọi lại model và tool qua inner API.
- Trigger (`apps/triggers`): webhook `/triggers/webhook/<id>` (chạy nền ở hàng `workflow_team`, ghi `workflow_trigger_logs`), webhook debug khi draft đang nghe, lịch chạy qua beat `poll_workflow_schedules`. Trigger plugin chưa có: các route của nó trả như Dify khi không có plugin nào.
- Human input (`apps/human_input`, `apps/workflows/human_input.py`): lượt chạy tới node human-input thì tạo form, gửi mail (task `dispatch_human_input_email_task`) và tạm dừng; trạng thái engine lưu trong storage (`workflow_pauses`). Trả lời form (console, web app, Service API theo token, kèm `user`) giao task `resume_app_execution` chạy tiếp từ trạng thái đó. Lượt chạy đã xuất bản gửi form bản 1 qua task `dispatch_human_input_form_delivery_task`. Beat `human_input_form_timeout.check_and_resume` cho form bản 1 quá hạn đi nhánh `__timeout`, và giao từng lượt chạy có form bản 2 quá hạn cho `human_input_v2_form_timeout.handle`: quá hạn của node thì đi nhánh `__timeout`, quá hạn chung (`HUMAN_INPUT_GLOBAL_TIMEOUT_SECONDS`) thì lượt chạy dừng với lỗi `Human input global timeout`. Kênh email và IM của human input v2 bản Community chưa có, như Dify.
- Mail của human input là HTML (`core.mail.send(html=...)`), link form là `<APP_WEB_URL>/form/<token>`.

## Kiểm tra

```sh
uv run ruff check .
uv run mypy apps core config
uv run python manage.py makemigrations --check --dry-run
uv run pytest                      # database test_<DB_DATABASE>, Redis DB 15, file trong thư mục tạm
cd parity && bin/parity schema-diff
cd parity && bin/parity replay a-auth-workspace,e-foundation,f-isolation,g-root-endpoints --target http://localhost:8000 --pause 70
cd parity && bin/parity replay t-basic-apps,u-service-api,v-web-app,x-annotations,c-chatflow --target http://localhost:8000 --host localhost
cd parity && bin/parity offline-check --target http://localhost:8000   # 8 câu nghiệm thu, model-proxy ở chế độ replay
cd parity && bin/parity replay zc-agent-apps,zd-agent-runtime,ze-skills,zf-agent-node --target http://localhost:8000 --host localhost   # cần agent backend, sandbox; model-proxy ở chế độ record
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
