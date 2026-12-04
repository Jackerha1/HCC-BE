# Bộ đối chiếu với Dify 1.20.0 (parity harness)

Ghi lại lưu lượng thật của Dify 1.20.0, phát lại vào một hệ thống đích (chính Dify, hoặc HCC-BE từ Phase 2), rồi so từng response sau khi chuẩn hóa. Các lệnh gọi LLM, embedding và rerank đi qua `model-proxy`, nên mọi lần chạy đều cho cùng kết quả.

Theo plan, repo chỉ chứa `matrix.csv`, `normalize-rules.yaml`, `flows/` và code của bộ đối chiếu. Các phần sau chỉ lưu trên máy (đã có trong `.gitignore`):
- `baseline/`: bản chuẩn, digest các image, kết quả kiểm tra giấy phép, chỗ lưu backup.
- `schema/dify-1.20.0.sql`: sinh lại bằng `bin/parity schema`.
- `inventory/routes.csv`, `inventory/features.csv`, `inventory/routes-crosscheck.md`: sinh lại bằng `bin/parity inventory`.
- `fixtures/`, `model-proxy/cache/`, `.state/`, `.secrets.yaml`.

## Cài đặt một lần

```sh
cd HCC-BE/parity
uv sync                                   # Python 3.12+, httpx, starlette, uvicorn, mitmproxy
cp .secrets.example.yaml .secrets.yaml    # điền email/mật khẩu console và OpenRouter key
chmod 600 .secrets.yaml
```

`.secrets.yaml`, `fixtures/`, `model-proxy/cache/` và `.state/` nằm trong `.gitignore` và chỉ lưu trên máy này. Lý do: fixture chứa nội dung tài liệu, dữ liệu tài khoản và câu trả lời của model.

## Lệnh

Mọi lệnh đều chạy qua `bin/parity <lệnh>`.

| Lệnh | Việc làm |
|---|---|
| `up [model-proxy] [recorder] [external-kb]` | Chạy nền `model-proxy` (cổng 8091), `recorder` (cổng 8090 → nginx của Dify ở cổng 80) và máy chủ tri thức ngoài của luồng o (`external-kb`, cổng 8092). PID và log lưu ở `.state/`. Nếu cổng đang bị chiếm thì báo lỗi, không tự đổi cổng |
| `down` | Dừng các tiến trình do `up` chạy |
| `proxy-mode record\|replay\|passthrough` | Đổi chế độ `model-proxy` khi đang chạy |
| `setup` | Tạo phía Dify (chạy lại không tạo trùng): cài plugin OpenAI-API-compatible 0.0.87, đăng ký 3 model trỏ vào proxy, sao chép kho GPLX và chatflow "Trợ lý Hành chính công". Id lưu ở `.state/ids.yaml` |
| `setup-isolation` | Tạo workspace B trên Dify cho luồng `f-isolation`: chủ workspace (mật khẩu sinh ngẫu nhiên, lưu `.state/test-accounts.yaml`), một app, một kho tri thức. Xem `flows/f-isolation.md` |
| `export-state` | Khi Dify đang chạy: xuất dữ liệu (không có schema) của các bảng mà đích phát lại cần, ra `.state/seed/dify-data.sql` (quyền 600). Kèm class Weaviate của mọi dataset `high_quality` (schema, thuộc tính và vector của từng object) ra `.state/seed/dify-weaviate.jsonl.gz` |
| `import-state` | Khi HCC-BE đang chạy: nạp dữ liệu đó vào database của HCC-BE (copy bảng sang bảng), tạo lại các class Weaviate đã xuất trong Weaviate của HCC-BE (xóa class trùng tên trước, giữ nguyên vector của Dify), đặt mật khẩu cho 2 tài khoản phát lại bằng lệnh của HCC-BE, chép file đã upload sang kho lưu trữ của HCC-BE |
| `schema-diff` | So schema database của HCC-BE với `schema/dify-1.20.0.sql`, từng bảng HCC-BE đang có. Mọi chỗ lệch phải có lý do trong `schema-deviations.yaml`, nếu không thì trả mã lỗi 1 |
| `record <flow>\|all [--recording rec-1]` | Chạy driver của luồng qua recorder, lưu `fixtures/<flow>/<recording>.jsonl.gz` |
| `replay <flow>[,<flow>…]\|all [--target URL] [--recording rec-1] [--pause 70] [--mark-phase N] [--host localhost] [--route PREFIX=URL] [--state-profile dify\|hcc] [--rewrite RECORDED=ACTUAL]` | Phát lại vào đích, so sánh, ghi báo cáo `HCC/plans/reports/parity-<ngày>-<flow>.md`. Trả mã lỗi 1 nếu có chỗ lệch. `--pause` chờ giữa hai lần ghi của cùng luồng (route gửi mail chỉ cho 1 lần/phút). `--mark-phase` cập nhật cột `status` trong `matrix.csv` cho các route HTTP của phase đó. `--host localhost`: header Host đích nhận được, như Dify sau nginx. `--route /e/=http://localhost:5013`: gửi các đường dẫn có tiền tố đó tới nơi khác (endpoint plugin do daemon phục vụ). `--state-profile`: nơi đọc dữ liệu bên trong của đích (mặc định `hcc` cho đích cổng 8000, còn lại `dify`). `--rewrite host.docker.internal:8092=localhost:8092`: gửi địa chỉ thật thay cho địa chỉ chỉ container của Dify mới phân giải được, khi so thì coi như địa chỉ đã ghi |
| `offline-check` | Hỏi 8 câu nghiệm thu khi `model-proxy` ở chế độ `replay`. Đạt khi không có lần nào hụt cache và không gọi ra upstream |
| `sides up\|down` | `up`: chạy container `parity-bridge` (mở `plugin_daemon:5002` và `api:5001` của Dify ra `127.0.0.1:15002/15001`) và tạo lại `api`, `worker`, `plugin_daemon` với `PLUGIN_DAEMON_URL` / `PLUGIN_DIFY_INNER_API_URL` trỏ vào cổng phụ của recorder (chỉ đặt biến cho lần `docker compose up` đó, không sửa file của Dify). `down`: tạo lại 3 container với cấu hình gốc và xóa bridge |
| `reset-plugins [--target URL]` | Đưa workspace B về trạng thái đầu của luồng h, i, j: xóa model mặc định, model, credentials, endpoint, plugin, task |
| `seed-daemon [--target URL]` | Daemon mới (của HCC-BE): cài OpenAI-API-compatible và OpenRouter cho workspace A như daemon của Dify đang có |
| `inventory` | Sinh lại `inventory/routes.csv`, `inventory/features.csv`, `matrix.csv` (giữ nguyên `status` đã có, trừ các dòng `out-of-scope`) |
| `schema [--check]` | Xuất hoặc kiểm tra `schema/dify-1.20.0.sql` (`pg_dump --schema-only`, không có dữ liệu) |
| `reseal-credentials [--target URL]` | Sau `import-state`: nhập lại khóa của các credentials model (lấy từ `.secrets.yaml`) để đích mã hóa bằng khóa của chính nó. Credentials chép từ Dify vẫn mang mã hóa của Dify, nên daemon gửi lên upstream không có khóa (OpenRouter trả 401) |
| `sdk-check [--target URL] [--label dify\|hcc]` / `sdk-check --compare A B` | Gọi Service API của đích bằng `sdks/nodejs-client` (MIT) qua `sdk-check/calls.mts` (Node 24 chạy thẳng TypeScript). Kết quả mỗi lệnh gọi là một dòng JSON (dạng câu trả lời, id và thời điểm đã che) ở `.state/sdk-check/<label>.jsonl`. `--compare` so hai file theo từng dòng |

Các luồng Phase 4 (kho tri thức, dùng tài liệu nhỏ do `drivers/build-small-docs.py` sinh): `k-knowledge-crud`, `l-knowledge-hierarchical`, `m-knowledge-retrieval`, `n-knowledge-service-api`, `o-external-knowledge`. Các luồng còn lại: `a-auth-workspace`, `b-knowledge-gplx`, `c-chatflow`, `d-dsl-export-import`, `e-foundation` (mọi route Phase 2 cùng nhánh lỗi), `f-isolation` (tách dữ liệu giữa hai workspace), `h-plugins`, `i-model-providers`, `j-plugin-invoke` (Phase 3, có lưu lượng phía daemon). Kịch bản từng luồng ở `flows/*.md`. Ngoài `all` còn có `g-root-endpoints` (`/health`, `/threads`, `/db-pool-stat`, ghi qua proxy riêng, xem `flows/g-root-endpoints.md`) và `z-smoke-public` (chỉ dùng route công khai, để kiểm tra chính bộ đối chiếu).

## Quy trình

```sh
bin/parity up                          # model-proxy ở chế độ record + recorder
bin/parity setup                       # một lần
bin/parity record all --recording rec-1
bin/parity record all --recording rec-2   # lần ghi thứ hai để phát hiện phần không cố định
bin/parity replay all                  # Dify so với chính nó: phải đạt 100%
bin/parity proxy-mode replay && bin/parity offline-check
bin/parity down
```

Theo plan, từ Phase 2 trở đi máy M1 chạy **lần lượt** từng stack:

```sh
# Dify đang chạy
bin/parity export-state                       # dữ liệu ban đầu cho đích phát lại
cd ../../dify/docker && docker compose stop   # tắt Dify
cd ../../HCC-BE && docker compose -f docker/compose.dev.yaml up -d
HCC_ENV_FILE=local-dev.vars uv run python manage.py migrate
HCC_ENV_FILE=local-dev.vars uv run uvicorn config.asgi:application --port 8000
cd parity
bin/parity import-state
bin/parity schema-diff
bin/parity replay a-auth-workspace,e-foundation,f-isolation,g-root-endpoints --target http://localhost:8000 --pause 70 --mark-phase 2
```

Luồng có model (`b`, `c`, `d`) phát lại với `model-proxy` ở chế độ `replay`.

## Cách hoạt động

- **recorder/addon.py** (mitmproxy, reverse proxy): ghi từng cặp request và response. SSE được chuyển thẳng cho client, đồng thời giữ đúng thứ tự từng sự kiện. Header `X-Parity-Step`, `X-Parity-Poll` và `X-Parity-Actor` do driver gửi được lưu vào fixture rồi gỡ ra trước khi chuyển tiếp. Nếu không có driver, có thể ghi phiên thao tác tay trên trình duyệt qua `http://localhost:8090` bằng cách đặt biến `PARITY_FLOW`.
- **Che dữ liệu nhạy cảm** (`paritylib/redact.py`):
  - Giá trị trong `.secrets.yaml`, ở dạng gốc hoặc base64, thành `{{secret:<tên>}}`.
  - Giá trị dưới khóa nhạy cảm (`password`, `token`, `api_key`…), header `Authorization` và cookie thành `{{secret:h:<HMAC>}}`.
  - Giá trị thật mà client tự gửi được giữ trong `.state/vault.json` (quyền 600) để replay gửi lại. Fixture không bao giờ chứa giá trị thật.
- **model-proxy/server.py:** trước khi băm, request được chuẩn hóa:
  - bỏ `user`, `stream_options` và các ID request;
  - thay mốc thời gian trong prompt (`sys.timestamp`, ngày giờ ISO) bằng biến giữ chỗ.
  Ở chế độ `record`, proxy dùng cache trước, chỉ gọi OpenRouter khi chưa có. Ở chế độ `replay`, proxy chỉ đọc cache; hụt cache thì trả HTTP 599 và không mở kết nối ra ngoài. Proxy không giữ API key nào, nó chỉ chuyển tiếp header `Authorization` mà Dify gửi.
- **paritylib/replay.py:** dựng lại request bằng các giá trị đã học được: ID, token và hash mà đích trả về ở các response trước, mã lần chạy mới, và secrets. Mỗi "actor" có phiên cookie riêng. Header CSRF lấy từ cookie `csrf_token`. Nhóm poll được phát lại bằng cách hỏi lặp tới khi đích đạt đúng trạng thái cuối đã ghi. Nếu chỉ còn lệch số thứ tự của biến (`<uuid:12>` so với `<uuid:14>`, do một chỗ lệch trước đó làm dời cách đánh số) thì poll cũng dừng, vì hỏi thêm không đổi được cách đánh số; lần so cuối vẫn báo các chỗ lệch đó.
- **normalize-rules.yaml:** các trường bỏ qua khi so (`*_at`, `elapsed_time`…). ID, hash và token được thay bằng `<loại:N>`, đánh số theo lần xuất hiện đầu tiên, nên tham chiếu chéo giữa các response vẫn được so. Còn có danh sách mảng so như tập hợp, và các sự kiện SSE bỏ qua (`ping`). Mỗi luật phải ghi lý do. Chỉ thêm luật khi replay Dify vào chính nó cho thấy trường đó thay đổi giữa các lần chạy.

## So dữ liệu bên trong (Phase 4)

Index tài liệu chạy ngầm, nên response HTTP không cho thấy dữ liệu đã ghi. Driver gọi `c.state("<nhãn>", datasets=[...])` ở các điểm cần so; `paritylib/state.py` chụp lại:
- các bảng `datasets`, `dataset_process_rules`, `documents`, `document_segments`, `child_chunks`, `dataset_keyword_tables` (bảng từ khóa), `dataset_metadatas`, `dataset_metadata_bindings`, `dataset_queries`, `dataset_auto_disable_logs`, `document_segment_summaries`, `external_knowledge_bindings` của các dataset trong phạm vi;
- số hash đoạn đã có vector trong bảng đệm `embeddings`;
- class Weaviate của từng dataset: tóm tắt schema, số object và thuộc tính của từng object (không so giá trị vector).

Thời điểm chỉ còn cờ `<cột>_set` (có hay không), thời lượng bị bỏ, JSON lưu dạng text được đọc ra. Lúc ghi, ảnh chụp được lấy khi hai lần chụp liên tiếp giống nhau (task ngầm đã xong) và lưu vào fixture thành bản ghi `state`. Lúc replay, ảnh chụp của đích được so sau chuẩn hóa như response (id thành `<uuid:N>`, nên tham chiếu chéo giữa đoạn, vector và response vẫn được so); đích được chờ tới khi khớp hoặc ngừng thay đổi. Hồ sơ đọc dữ liệu: `dify` (`docker-db_postgres-1`, Weaviate đọc từ trong `docker-api-1`) và `hcc` (`hcc-dev-postgres-1`, Weaviate ở `127.0.0.1:8089`).

Luật mới trong `normalize-rules.yaml`: `set_compare_requests` (mảng mà một route trả về không theo thứ tự cố định, chỉ áp cho route đó), biến `tmpfile` (đường dẫn file tạm mà đoạn được đọc từ đó), `epochstr` (thời điểm viết dạng chuỗi trong metadata có sẵn).

Luồng o cần máy chủ tri thức ngoài (`bin/parity up external-kb`) và cho SSRF proxy của Dify đi tới `host.docker.internal` trong lúc ghi hoặc replay vào Dify: `docker compose -f docker-compose.yaml -f ../../HCC-BE/parity/docker/ssrf-allow-external-kb.yaml up -d ssrf_proxy` (chạy trong `HCC/dify/docker`; `docker compose up -d ssrf_proxy` để trả lại như cũ).

## Lưu lượng giữa backend và plugin daemon (Phase 3)

`bin/parity up recorder` chạy một tiến trình mitmproxy với 4 cổng: `8090` (client → nginx hoặc HCC-BE), `5012` (backend gọi daemon), `5011` (daemon gọi inner API của backend), `5016` (plugin gửi file lên `/files`). `--profile hcc` đổi đích sang HCC-BE (`localhost:8000`) và daemon của `docker/compose.dev.yaml` (`localhost:5013`).

- **Ghi (Dify):** `bin/parity sides up`, rồi `record` như thường. Mỗi lệnh phía daemon thành một bản ghi `side` gắn `seq` của request client đang chạy; khi ghi xong, chạy `sides down`.
- **Replay:** recorder phải chạy. Trước mỗi request, replayer báo `seq` qua `/__parity__/inflight`; sau đó nhận lại các side của request đó và so với bản ghi: phương thức, đường dẫn, query, thân, mã và thân trả lời. Thứ tự các side trong một request được sắp theo hướng, phương thức, đường dẫn. Luật `side_optional` trong `normalize-rules.yaml` cho phép bỏ những lệnh phụ thuộc cache (danh sách provider, model schema).
- **Action:** driver ghi một bước của bộ đối chiếu (`c.action(...)`), replay chạy lại hàm cùng tên trong `ACTIONS` của driver, với giá trị đã học (ví dụ khóa debug mà đích trả về).
- **Probe plugin** (`probe-plugin/`, code của bộ đối chiếu, dùng SDK `dify-plugin` 0.11.1 Apache-2.0): chạy trên máy qua cổng debug từ xa của daemon; endpoint `/invoke/<loại>` của nó gọi từng backwards invocation, nên daemon gọi inner API đúng như với plugin thật. Xem `flows/j-plugin-invoke.md`.

Quy trình Phase 3:

```sh
# Dify đang chạy
bin/parity up recorder && bin/parity up model-proxy && bin/parity sides up
bin/parity record h-plugins --recording rec-1   # tương tự i-model-providers, j-plugin-invoke; mỗi luồng 2 lần
bin/parity replay h-plugins,i-model-providers,j-plugin-invoke
bin/parity export-state && bin/parity sides down && bin/parity down
# tắt Dify, bật HCC-BE: docker compose -f docker/compose.dev.yaml --profile full up -d postgres redis minio plugin_daemon
# chép plugin_packages/ của Dify vào volume daemon, migrate, import-state, chạy server, rồi:
bin/parity up recorder --profile hcc && bin/parity up model-proxy --mode replay
bin/parity seed-daemon && bin/parity reset-plugins --target http://localhost:8000
bin/parity replay h-plugins,i-model-providers,j-plugin-invoke --target http://localhost:8000 --host localhost \
    --route /e/=http://localhost:5013 --mark-phase 3
```

## Workflow: sandbox, HTTP giả, request chạy nền (Phase 5)

Recorder có thêm 2 cổng phụ:
- `5017` (`api->sandbox`): backend gửi chương trình của node code và template tới dify-sandbox. Hồ sơ dify trỏ tới `localhost:15194` (bridge vào `sandbox:8194` của Dify), hồ sơ hcc trỏ tới `localhost:8194`.
- `5018` (`node->http`): node http-request gọi máy chủ giả `fake-http/server.py` (`bin/parity up fake-http`, cổng 8093).

Khi ghi vào Dify, `bin/parity sides up` thêm `docker/workflow-sides.yaml`: api và worker gọi sandbox qua recorder, ssrf_proxy cho phép `host.docker.internal`.

Driver dùng thêm 3 công cụ:
- `c.start_async(name, ...)` gửi một request chạy nền (một lượt chạy dài), có header `X-Parity-Async`.
- `c.request(..., wait=name)` chỉ gửi sau khi request nền đó đã trả sự kiện đầu tiên. Replay làm đúng như vậy, nên lệnh dừng tới khi lượt chạy còn đang chạy.
- `PARITY_DUMP=<seq>,...` khi replay: ghi `dump-<luồng>-<seq>.json` (bản ghi và bản thật đã chuẩn hóa) vào thư mục báo cáo.

Luật so mới:
- `sse_unordered_requests`: các sự kiện SSE ở giữa so như tập hợp, chỉ ở những bước có nhánh song song.
- `side_optional` theo bước.
- Biến `sandboxfile` và `boundary`.

Quy trình Phase 5:

```sh
# Dify đang chạy
bin/parity up recorder && bin/parity up model-proxy && bin/parity up fake-http && bin/parity sides up
bin/parity record q-workflow-nodes --recording rec-1   # tương tự r-chatflow-runtime, s-workflow-management; mỗi luồng 2 lần
bin/parity replay q-workflow-nodes,r-chatflow-runtime,s-workflow-management   # tự replay vào Dify phải đạt 100%
bin/parity sides down
# tắt Dify, bật HCC-BE (postgres, redis, minio, weaviate, sandbox, plugin_daemon, ssrf_proxy), rồi:
bin/parity up recorder --profile hcc && bin/parity up model-proxy --mode replay && bin/parity up fake-http
bin/parity replay q-workflow-nodes,r-chatflow-runtime,s-workflow-management,d-dsl-export-import --target http://localhost:8000 --host localhost
bin/parity replay j-plugin-invoke --target http://localhost:8000 --host localhost --route /e/=http://localhost:5013
```

## Ứng dụng cơ bản, Service API, web app (Phase 6)

5 luồng mới, kịch bản ở `flows/`:
- `t-basic-apps`: app `chat`, `completion`, `agent-chat` trên console (cấu hình model, debug, dừng, kiểm duyệt từ khóa, hội thoại, phản hồi, thống kê, site, sao chép, xuất và nhập DSL).
- `u-service-api`: Service API `/v1` của cả 5 loại app (blocking, streaming, stop, hội thoại, tin nhắn, file, workflow run/logs/events, audio).
- `v-web-app`: web app `/api` (passport, chat, hội thoại, tin nhắn đã lưu, workflow).
- `w-generators`: 8 route sinh prompt và sinh workflow.
- `x-annotations`: chú thích, bật tắt trả lời theo chú thích (job nền), lịch sử trúng.

Luồng `q-workflow-nodes` có thêm mẫu `truncation`: node code trả chuỗi 120.000 ký tự, mảng 1.000 và 1.001 phần tử, object 1.500 dòng (`WORKFLOW_VARIABLE_TRUNCATION_*`, `MAX_VARIABLE_SIZE`).

Công cụ mới:
- `model-proxy`: câu hỏi chứa `[[parity:slow-stream]]` nhận câu trả lời tổng hợp 3 đoạn, cách nhau 4 giây, không qua cache và không gọi upstream. Dùng để có thời gian gửi lệnh dừng. `[[parity:long-stream]]` nhận câu trả lời khoảng 980 ký tự trong 10 đoạn, cách nhau 0,5 giây (đo bộ đệm kiểm duyệt đầu ra); `[[parity:long-stream-flagged]]` và `[[parity:long-stream-flagged-tail]]` là bản có chữ "cấm" ở đoạn thứ 6 và đoạn cuối. `[[parity:tick-stream]]` (5 đoạn cách nhau 6 giây) và `[[parity:silent-stream]]` (2 đoạn cách nhau 22 giây) đo `ping` giữ kết nối.
- Chuẩn hóa: một set chuỗi của Python trong thông báo (`{'chat', 'agent'}`) được sắp xếp trước khi so, vì Dify liệt kê theo thứ tự đổi mỗi lần tiến trình khởi động lại.
- Chuẩn hóa, luật `sse_keep_requests`: thường thì `ping` bị bỏ trước khi so, vì số ping phụ thuộc thời gian. Ở các bước đo ping (`chat:ping` của t, `ping:*` của u), stream do marker của `model-proxy` hoặc `/slow` của fake-http định giờ, nên ping được giữ lại và so cả vị trí.
- `model-proxy` ở chế độ replay lưu mỗi request không có trong cache vào `.state/model-misses/<key>.json`, để so với request đã ghi của cùng luồng.
- Ngắt kết nối có chủ ý: `start_async(..., disconnect=True)` đóng kết nối sau sự kiện SSE đầu tiên (header `X-Parity-Disconnect`). Recorder ghi exchange đó với `"disconnect": true`; khi replay chỉ so sự kiện đầu và bỏ qua lưu lượng phụ.
- `sdk-check`: gọi Service API của đích qua `sdks/nodejs-client` (bản sao của SDK, MIT), mỗi lời gọi một dòng JSON (id, thời điểm, nội dung câu trả lời được che). `--compare A B` so hai kết quả, có che nonce trong tên app.
- `normalize-rules.yaml`, luật `shape_requests`: với câu trả lời 2xx của các route đó, chỉ so dạng (khóa và kiểu), trừ các khóa trong `keep`. Dùng cho các route mà Dify trả nội dung do prompt riêng của Dify sinh ra (luồng w). HCC-BE dùng prompt riêng, nên chỉ hình dạng câu trả lời phải giống.

Quy trình Phase 6:

```sh
# Dify đang chạy, như Phase 5 (recorder, model-proxy, fake-http, sides up)
bin/parity record t-basic-apps --recording rec-1   # tương tự u, v, w, x; mỗi luồng 2 lần, tự replay vào Dify phải đạt 100%
bin/parity export-state && bin/parity sides down
# tắt Dify, bật HCC-BE, migrate, import-state, chạy server và worker, rồi:
bin/parity reseal-credentials --target http://localhost:8000
bin/parity replay t-basic-apps,u-service-api,v-web-app,x-annotations --target http://localhost:8000 --host localhost
bin/parity proxy-mode record && bin/parity replay w-generators --target http://localhost:8000 --host localhost; bin/parity proxy-mode replay
bin/parity sdk-check --target http://localhost:8000 --label hcc && bin/parity sdk-check --compare .state/sdk-check/dify.jsonl .state/sdk-check/hcc.jsonl
```

Luồng `w` cần `model-proxy` ở chế độ `record`, vì prompt của HCC-BE khác prompt của Dify nên không có sẵn trong cache.

Luồng c và `offline-check` cần kho tri thức GPLX của Dify trên đích: `export-state` xuất cả hàng của documents, segments, child chunks và class Weaviate (kèm vector), `import-state` nạp lại theo thứ tự Dify đánh chỉ mục. Vài child chunk có văn bản giống hệt nhau (bảng biểu mẫu) nên hòa điểm; khi chúng ở các segment khác nhau, thứ tự do Weaviate quyết định. Câu 8 của bộ nghiệm thu (lệ phí hộ chiếu, ngoài kho) rơi vào trường hợp này: chính Dify đã cho 2 thứ tự ngữ cảnh khác nhau ở các lần chạy.

## Tool, MCP, agent, trigger, human input (Phase 7)

7 luồng mới, kịch bản ở `flows/`: `ya-tools`, `yb-mcp`, `yc-agent`, `yd-triggers`, `ye-human-input`, `yf-jobs`, `yg-forms-timeouts` (form trả lời qua Service API, form bản 2 quá hạn, webhook debug sai method). Cả 7 chạy ở workspace B và trả workspace về trạng thái đầu (không plugin, không tool provider, không liên hệ human input).

Công cụ mới:
- **Bước "chạy job"** (`paritylib/jobs.py`): `jobs.job(c, "<tên task Celery>", env={...})` chạy task theo tên ở đích, đồng bộ (`task.apply()`): Dify trong `docker-worker-1`, HCC-BE bằng `uv run`. `env` chỉ áp cho tiến trình đó (ví dụ bật một job dọn dẹp). `jobs.sql(c, "...")` chuẩn bị dữ liệu cho job ở cả hai bên (đẩy thời điểm về quá khứ).
- **Ảnh chụp theo bảng** (`paritylib/state.py`): `c.state(label, rows=[{"table", "column", "ids", "columns"?, "count"?}], mail=[địa chỉ])`. Dòng được xếp theo nội dung đã che id và token.
- **Máy chủ giả:** `fake-mcp/server.py` (cổng 8094, recorder chuyển qua cổng phụ 5019 `tool->mcp`; streamable HTTP, HTTP+SSE, khóa header, OAuth có đăng ký client động và PKCE, mã cấp quyền bằng `state`), `fake-smtp/server.py` (SMTP 8025, HTTP 8095 để đọc thư), spec OpenAPI trên `fake-http` (`/openapi/parity.json`, `/api/weather`, `/api/sum`).
- **Gói plugin** từ `HCC/plugin-packages` (ký bằng khóa của bộ đối chiếu; `docker/workflow-sides.yaml` và `docker/compose.dev.yaml` cho daemon tin khóa công khai). Sau khi cài, action `wait-runtime` chờ daemon báo runtime của plugin chạy ổn định 15 giây.
- `sides up` còn đặt mail của Dify sang SMTP giả.
- Replay gửi thân JSON gọn như httpx (webhook lưu nguyên request). Biến riêng của luồng được áp trước biến chung. `PARITY_STATE_WAIT` (giây) rút ngắn thời gian chờ ảnh chụp, `PARITY_VERBOSE=1` in từng bước khi replay.
- Luật `own_content` và `own_body_requests`: nhãn, mô tả, tác giả, icon của 4 tool dựng sẵn, nhãn tool, chữ của form credentials tool `api` chỉ so sự có mặt, vì HCC-BE tự viết.

Quy trình ghi (Dify đang chạy):

```sh
bin/parity up recorder model-proxy fake-http fake-mcp fake-smtp && bin/parity sides up
bin/parity record ya-tools --recording rec-1   # tương tự yb..yf; mỗi luồng 2 lần, tự replay vào Dify phải đạt 100%
```

Phát lại vào HCC-BE (Dify đã dừng, `import-state` xong; worker nghe `-Q celery,workflow_team,workflow_based_app_execution`, vì lượt chạy streaming chạy trong worker; mail của HCC-BE đặt `MAIL_TYPE=smtp SMTP_SERVER=127.0.0.1 SMTP_PORT=8025 SMTP_USE_TLS=false MAIL_DEFAULT_SEND_FROM=parity@hcc.test` để tới SMTP giả):

```sh
bin/parity up recorder --profile hcc && bin/parity up model-proxy --mode replay
bin/parity reseal-credentials --target http://localhost:8000 && bin/parity reset-plugins --target http://localhost:8000
bin/parity replay ya-tools,yb-mcp,yc-agent,yd-triggers,ye-human-input,yf-jobs,yg-forms-timeouts --target http://localhost:8000 --host localhost --mark-phase 7
```

- Recorder luôn cho stream `text/event-stream` đi qua ngay, kể cả khi không ghi (client MCP chờ sự kiện đầu của stream SSE không bao giờ đóng).
- So ảnh chụp: dòng được xếp lại theo nội dung không tính `elapsed_time`. Luật `yd-triggers` bỏ qua `Connection`, `X-Forwarded-For`, `X-Forwarded-Proto` của request webhook (do nginx của Dify thêm hoặc bỏ).

## RAG pipeline và nguồn dữ liệu (Phase 8)

2 luồng mới, kịch bản ở `flows/`: `za-rag-pipeline` (mẫu, kho rỗng, nháp, chạy riêng node, chạy nháp, dừng, iteration/loop, xuất bản, phiên bản, chạy bản đã xuất bản, mẫu tùy chỉnh, DSL 0.1.0, cha–con, hỏi–đáp, chuyển kho cũ, Service API) và `zb-datasources` (credential và OAuth của plugin datasource, crawl web kiểu cũ và đồng bộ lại, Notion kiểu cũ, node datasource Firecrawl/GitLab/Azure Blob, Service API). Cả hai luồng trả workspace B về trạng thái đầu.

- `paritylib/pipeline.py`: dựng đồ thị và DSL pipeline cho driver (node datasource, chunker plugin, knowledge-index, biến `shared`).
- `fake-http/datasources.py`: Firecrawl v1/v2, GitLab API v4 và OAuth, Azure Blob (liệt kê, HEAD/GET có range). Credential của plugin trỏ `base_url`, `gitlab_url`, `BlobEndpoint` về `http://host.docker.internal:5018/...` (cổng phụ `node->http` của recorder).
- Gói plugin `dify_extractor`, `general_chunker`, `parentchild_chunker`, `qa_chunk` nằm ở `HCC/plugin-packages`. HCC-BE kèm 4 gói này trong `apps/rag_pipeline/plugins/` để cài khi chuyển kho cũ sang pipeline.
- `docker/workflow-sides.yaml`: Dify đặt `HOSTED_FETCH_PIPELINE_TEMPLATES_MODE=builtin`; agent backend của Dify đi qua các cổng phụ 5020–5024.
- Mặt nạ của credential bí mật (6 ký tự đầu, 12 dấu sao, 2 ký tự cuối của bản mã) không phải bí mật: recorder và replay giữ nguyên, luật `maskedcipher` so dạng của nó. Bản ghi cũ đã che mặt nạ thành `{{secret:h:...}}` được mở lại từ vault khi replay.
- Luật cho một ảnh chụp viết theo request `STATE <nhãn>` (`ignore_requests`, `set_compare_requests`).

Phát lại vào HCC-BE (như Phase 7; worker nghe `-Q celery,workflow_team,workflow_based_app_execution`; HCC-BE đặt `HOSTED_FETCH_PIPELINE_TEMPLATES_MODE=builtin` và `INTERNAL_FILES_URL=http://host.docker.internal:8000` để plugin tải được file):

```sh
bin/parity up recorder --profile hcc && bin/parity up model-proxy --mode replay && bin/parity up fake-http
bin/parity reseal-credentials --target http://localhost:8000 && bin/parity reset-plugins --target http://localhost:8000
bin/parity replay za-rag-pipeline,zb-datasources --target http://localhost:8000 --host localhost --mark-phase 8
```

## App agent, skill, node `agent_v2` (Phase 8)

Các luồng agent chạy ở workspace B và trả workspace về trạng thái đầu. Driver không có kịch bản riêng trong `flows/`: mô tả nằm ở đầu mỗi file `drivers/z*.py`.

| Luồng | Nội dung |
|---|---|
| `zc-agent-apps` | Route console của agent: tạo, composer, bản nháp build, build chat, phiên bản, xuất bản, tính năng, sao chép, API key, file và skill cấu hình, log, thống kê, trace, Service API |
| `zd-agent-runtime` | Lượt chạy qua Service API: tool, file trong sandbox, tri thức, file của agent, tệp đính kèm, blocking, dừng |
| `ze-skills` | Skill của workspace: tạo, file nháp, xuất bản, phiên bản, nhập, xuất, trợ lý soạn, gắn cho agent |
| `zf-agent-node` | Node `agent_v2`: composer của node, roster, lượt chạy (bản Community không có bộ chạy) |
| `zg-agent-jobs` | Job `collect_agent_resources`, `collect_agent_sandbox_usage`, so bảng `agent_*` |
| `zh-agent-cli` | Lệnh `dify-agent` trong sandbox, mỗi tin nhắn một lệnh, so đủ lời gọi stub và inner |
| `zi-agent-console` | Route console còn lại: cấu hình qua app, trial apps, trace của app, cây file skill, sandbox của build chat |
| `zj-agent-services` | Gọi thẳng API job, snapshot của sandbox và trang sự kiện của agent backend (`paritylib/services.py`) |
| `zk-agent-no-shell`, `zl-skills-off`, `zm-agent-fake` | Các cờ `AGENT_SHELL_ENABLED=false`, `ENABLE_SKILL=false`, `AGENT_BACKEND_USE_FAKE=true` |
| `zn-appdeploy-files` | Route `/files/appdeploy/*`: không có grant hợp lệ (bản Community không cấp) thì trả 401 `grant_invalid` |

- Agent backend của Dify đi qua các cổng phụ của recorder: API→agent `5020`, agent→API `5021`, agent→sandbox `5022`, agent→daemon `5023`, sandbox→agent `5024`. Hồ sơ `hcc` trỏ `5020` về agent backend của HCC-BE (`5050`), `5022` về sandbox của HCC-BE (`5004`).
- Lời nhắc của agent backend là của mỗi bên, nên khi phát lại vào HCC-BE model được gọi thật: `bin/parity proxy-mode record`. Lời gọi do model quyết định nằm trong `side_optional`; câu trả lời chat, log và thống kê so theo hình dạng (`shape_requests`). Khi chấm ma trận, một lời gọi tùy chọn mà đích có gọi thì chấm route đó; không gọi thì không tính.
- Bước gọi thẳng dịch vụ: driver ghi `c.state(nhãn, service="<probe>")`; probe chạy một lần một chuỗi gọi cố định tới sandbox (`127.0.0.1:15004` của bridge khi ghi, `5004` của HCC-BE) hoặc agent backend (`15050`, `5050`). Mỗi lời gọi chấm route `[agent-sandbox] …` hoặc `[agent-backend] …` của nó.
- Luồng có cờ: ghi bằng `PARITY_<CỜ>=<giá trị> bin/parity sides up` (ví dụ `PARITY_AGENT_SHELL_ENABLED=false`; `docker/workflow-sides.yaml` đặt cờ cho `api` và `worker`), rồi `bin/parity sides up` để trả về mặc định. Phát lại thì khởi động HCC-BE với cùng biến môi trường.
- Muốn ghi luồng agent thì kernel của Docker phải có Landlock. `local_sandbox` của Dify cần Landlock, nên trên kernel không có Landlock lượt chạy agent không tới được sandbox. Docker Desktop 4.101.0 (kernel `7.0.14-linuxkit`) đã có. Kiểm bằng `docker run --rm --privileged alpine sh -c 'mount -t securityfs securityfs /sys/kernel/security; cat /sys/kernel/security/lsm'`: kết quả phải có `landlock`.
- Agent Knowledge Base (`dify-agent knowledge`) là dữ liệu KnowledgeFS, nằm ngoài phạm vi. Phần đo sandbox E2B (`AGENT_SANDBOX_METERING_*`) mang `untestable`.

```sh
bin/parity up recorder --profile hcc && bin/parity proxy-mode record
bin/parity replay zc-agent-apps,zd-agent-runtime,ze-skills,zf-agent-node,zg-agent-jobs,zh-agent-cli,zi-agent-console,zj-agent-services,zn-appdeploy-files --target http://localhost:8000 --host localhost --mark-phase 8
# zk, zl, zm: HCC-BE started with AGENT_SHELL_ENABLED=false, ENABLE_SKILL=false, AGENT_BACKEND_USE_FAKE=true in turn
```

## Module còn lại, tracing (Phase 9)

| Luồng | Nội dung |
|---|---|
| `zo-backlog-jobs` | Job tồn từ Phase 2–4 chạy theo tên (job kho tri thức, 14 job thư, job plugin với `MARKETPLACE_ENABLED=false`, `delete_account_task`), lịch beat theo từng bộ cờ |
| `zp-console-extras` | Onboarding, API extension, các route bản Community trả 404 (notification, billing, file scan, evaluation, network access, archive), RBAC khi tắt `RBAC_ENABLED` |
| `zq-explore` | Installed apps (chat, completion, workflow), app gợi ý (`HOSTED_FETCH_APP_TEMPLATES_MODE=builtin`), trial apps |
| `zr-snippets` | Snippet: CRUD, bản nháp, chạy, biến, iteration/loop, xuất bản, DSL 0.2.0, composer của node `agent_v2` |
| `zs-tracing` | Cấu hình tracing và dữ liệu gửi tới từng nhà cung cấp (giả), job tracing, heartbeat telemetry |
| `zt-collaboration` | Bình luận workflow (kèm thư nhắc tên), socket.io |
| `zu-openapi` | `/openapi/v1` và OAuth device flow của CLI |
| `zv-api-docs`, `zy-oauth-enterprise` | Tài liệu API, inner API enterprise, OAuth provider, dọn token: ghi thẳng vào api qua recorder thứ hai (`--via http://localhost:8096`) |
| `zw-moderation` | Kiểm duyệt qua API extension và plugin OpenAI, external data tool |
| `zx-celery-repositories` | Lưu lượt chạy qua Celery: ghi với `PARITY_CORE_WORKFLOW_EXECUTION_REPOSITORY` và `PARITY_CORE_WORKFLOW_NODE_EXECUTION_REPOSITORY` |
| `zz-telemetry` | Heartbeat cộng đồng: install, theo ngày UTC, opt-out, endpoint dự phòng, hết giờ chờ (endpoint `telemetry-slow` của fake-http trả lời sau 3 giây). Replay vào HCC-BE cần `--rewrite host.docker.internal=127.0.0.1` |
| `zz-otel`, `zz-otel-endpoints`, `zz-otel-grpc` | OpenTelemetry của chính backend: `OTLP_BASE_ENDPOINT` qua HTTP; endpoint riêng của trace và metric có `OTLP_API_KEY`, kèm `CAN_REPLACE_LOGO` và `WEBAPP_PUBLIC_ACCESS_ENABLED`; gRPC. Ghi với `PARITY_<CỜ>` (xem docstring của driver), HCC-BE khởi động với cùng cờ. Không dọn workspace trước khi replay: metric đếm mọi request từ lúc tiến trình chạy |
| `zz-jobs` | Job không route nào của bản Community gọi: evaluation, lưu trữ lượt chạy, đồng bộ danh bạ IM, trace, enterprise telemetry, trên hàng chèn sẵn ở workspace B |

Công cụ mới:
- **Bước `beat`** (`jobs.beat(c, env)`): so lịch beat của hai bên (tên mục, task, chu kỳ) với một bộ biến môi trường.
- **Task chỉ được producer import** (job beat sau cờ, task API gửi bằng import): bước "chạy job" import module theo tên task trước khi gọi.
- **Thư so theo giá trị** (`c.state(..., mail=[...], mail_values=[...])`): câu chữ thư là của mỗi bên, nên mỗi thư chỉ còn người gửi, người nhận và các giá trị job truyền vào có trong thư.
- **Bước socket.io** (`paritylib/sockets.py`, `sockets.script(c, nhãn, thao_tác, {"": c})`): mỗi socket dùng cookie console của một actor; ghi mọi sự kiện nhận được và mọi ack, so theo thao tác và actor; sid, UUID, mốc thời gian đánh số theo lần xuất hiện. Recorder cho `/socket.io/` đi qua mà không ghi.
- **Tài liệu OpenAPI** (luật `openapi_contract_requests`): so đường dẫn và phương thức; trang Swagger, ReDoc và tài nguyên tĩnh là của mỗi bên (`own_body_requests`).
- **Nhà cung cấp tracing giả** (`fake-http/tracing.py`): trả lời bước kiểm credential của từng nhà cung cấp, giữ mọi lời gọi (OTLP protobuf được giải mã), `GET /__traces__`; collector gRPC ở cổng 4317. `c.state(nhãn, traces=[...])` so lời gọi sau khi bỏ id và thời điểm; action `traces-reset`.
- **`bin/parity fakes up|down`**: container `parity-fakes` (nginx, `docker/parity-fakes/nginx.conf`) trên mạng của Dify và của HCC-BE, tên `<nhà cung cấp>.parity.internal`: https cổng 443 (LangSmith, Weave, Databricks chỉ nhận endpoint https), OTLP HTTP 4318 và gRPC 4317. Chứng chỉ do CA của bộ đối chiếu ký (`.state/tls`, không đưa lên git); `docker/workflow-sides.yaml` cho api và worker của Dify tin CA này (`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`) và cho SSRF proxy đi tới `.parity.internal`. HCC-BE chạy với `SSL_CERT_FILE=parity/.state/tls/bundle.pem`.
- **model-proxy**: `/v1/moderations` trả lời tổng hợp (cờ khi có chữ "cấm"); model kiểm credential `gpt-4o-mini` của plugin OpenAI nhận câu trả lời tổng hợp.
- **fake-http**: endpoint API extension `/extension` (khóa `parity-ext-key`, giao thức extension của Dify), `/extension-bad`, `/extension-500`.
- **Action `kv-reset`** (xóa khóa Redis theo mẫu ở bên đang chạy) và **action `pause`** của driver (`zz-otel-endpoints`): thời gian chờ được ghi lại để replay cũng chờ.
- **Phạm vi `otel`** của `c.state`: tài nguyên, server span, metric HTTP; `transport: true` thêm đường dẫn nhận và `Authorization` của từng lời gọi.
- **`PARITY_DUMP_STATE=<thư mục>`** khi replay: lưu ảnh trạng thái và câu trả lời của bên đích ở exchange lệch.
- **Một job đổi trạng thái chung thì luồng phải trả lại**: `zo` chạy `configure_default_models_task` rồi xóa model mặc định job thêm vào, nếu không mọi luồng sau đó của workspace A gọi model thật.
- **`seed-daemon`** cài OpenRouter trước OpenAI-API-compatible như Dify: daemon trả nhà cung cấp theo thứ tự cài, và danh sách model của console theo thứ tự đó.

Tạo CA và chứng chỉ (một lần, lưu ở `.state/tls`):

```sh
cd .state/tls
# Python 3.13 (api của Dify) kiểm chứng chỉ chặt: CA cần subjectKeyIdentifier, chứng chỉ máy chủ cần authorityKeyIdentifier.
# ca.cnf: [ca_ext] basicConstraints=critical,CA:TRUE; keyUsage=critical,keyCertSign,cRLSign; subjectKeyIdentifier=hash
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 3650 -config ca.cnf
# san.cnf: [req_ext] subjectAltName = DNS:<nhà cung cấp>.parity.internal cho langsmith, weave, databricks, tencent, arize, aliyun
#          [ext] cùng subjectAltName + basicConstraints=CA:FALSE, keyUsage, extendedKeyUsage=serverAuth,
#                subjectKeyIdentifier=hash, authorityKeyIdentifier=keyid (chỉ ở phần ký, CSR không mang được)
openssl req -newkey rsa:2048 -nodes -keyout server.key -out server.csr -config san.cnf
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out server.pem -days 3650 -extensions ext -extfile san.cnf
cat "$(uv run python -m certifi)" ca.pem > bundle.pem
```

## Luồng giao diện của Dify web (Phase 10 bước 0)

Các luồng `web-*` ghi lại những request mà **giao diện** Dify web gửi tới backend, để HCC-FE gửi đúng dãy đó. Playwright (gói `playwright` của Python, Chromium tải bằng `uv run playwright install chromium`) thao tác Dify web qua recorder ở `http://localhost:8090`. Driver: `drivers/web-<luồng>.py`, hàm `run(w, ctx)` với `w` là `paritylib.webdriver.WebFlow`. Danh sách luồng và phase: `inventory/web-flows.yaml`; đặc tả chức năng cho HCC-FE: `HCC/plans/261129-0826-hcc-clean-room-spec/spec-05-giao-dien.md`.

- **Chỉ giữ dãy request** (`paritylib/webshape.py`): method, đường dẫn, tên tham số query, tên trường của body (đường dẫn khóa JSON, khóa form, tên phần multipart), kèm status để tham khảo. Recorder bỏ qua trang, script, ảnh, socket.io và lưu lượng phụ (daemon, sandbox) của luồng `web-*`.
- **Bước:** trình duyệt không gửi được header `X-Parity-Step`, nên driver gọi `POST /__parity__/step {"name"}` rồi chờ trang hết request đang chạy (`w.step(...)`). Trang được coi là yên khi không có request API nào đang chạy trong `quiet` giây (mặc định 0,8) tính từ request cuối cùng bắt đầu hoặc kết thúc, kể cả request xong rất nhanh giữa hai lần kiểm. Trang hỏi lại sau 1, 2 và 4 giây khi gặp lỗi, nên bước có lần hỏi lại dùng `w.step(name, quiet=5)`.
- **So:** bước đúng thứ tự và tên; trong một bước, request so như tập có đếm, GET lặp lại trong cùng bước tính một lần, POST chỉ đọc (`web_reads`, ví dụ tra plugin đã cài theo danh sách id) cũng vậy; request theo thời gian (`web_timed` trong `normalize-rules.yaml`) so theo tập trên cả luồng; request có lúc gửi có lúc không vì chạy đua với việc chuyển trang (`web_optional`) bị bỏ khỏi bước được nêu.
- **Cấu hình Dify khi ghi:** mọi luồng `web-*` ghi với `PARITY_ENABLE_EMAIL_CODE_LOGIN=true bin/parity sides up` (mail tới fake SMTP, bật đăng nhập bằng mã email, SSRF proxy được tới các dịch vụ giả, mẫu dựng sẵn) và `fake-http`, `fake-smtp` đang chạy; `web-record` từ chối ghi nếu thiếu, meta ghi `sides: true`.
- **Dữ liệu chuẩn bị:** driver tạo dữ liệu luồng cần (app workflow mẫu, API key, một lần chạy qua Service API) bằng `w.seed(...)` (`paritylib/webseed.py`), gọi thẳng nginx của Dify ở cổng 80, không qua recorder nên không thuộc bản ghi.
- **Bản nền dữ liệu** (`paritylib/difybaseline.py`): `bin/parity baseline save web` dừng các container ghi dữ liệu, tạo bản sao template của database `dify` và `dify_plugin` ngay trong Postgres của Dify, `pg_dump` vào `HCC/backups/dify-baseline-web/`, sao Weaviate, storage, storage của plugin daemon và 2 volume của agent sandbox. `bin/parity baseline restore web` dựng lại tất cả (khoảng 85 giây) và làm trống Redis. `restore empty` chạy Dify trên database `dify` rỗng (container api tự migrate), dùng cho luồng thiết lập lần đầu.
- **Trình duyệt:** chỉ phân giải `localhost` (không request nào ra internet), đồng hồ bắt đầu ở `webdriver.CLOCK` rồi chạy tiếp (ghi trong meta `clock`), cửa sổ 1440×900, `en-US`, múi giờ `Asia/Ho_Chi_Minh`. Ảnh chụp cho đặc tả lưu ở `spec-05-assets/` (chỉ lần ghi `rec-1`), email tài khoản được che.
- Driver chỉ quan sát giao diện đang chạy (vai trò, nhãn, chữ trên trang). Không đọc source `dify/web`, `dify/packages` hay file JS đã build.
- **Luồng Phase 11** (canvas, trình chỉnh app, web app công khai, widget, form; đặc tả 05f, 05g):
  - Ghi với thêm `PARITY_APP_WEB_URL=http://localhost:8090` (`PARITY_ENABLE_EMAIL_CODE_LOGIN=true PARITY_APP_WEB_URL=http://localhost:8090 bin/parity sides up`): Dify cần `APP_WEB_URL` cho human input v2 và đường dẫn trong mail của form; meta ghi `app_web_url`. Cần thêm `fake-mcp` cho các luồng có MCP.
  - `paritylib/webcanvas.py`: thao tác chung trên canvas (node theo tên trợ năng, panel, bảng chọn node, chèn trên cạnh, nối, menu node, thu phóng, bộ chọn biến, editor Monaco). `cv.edit(w, tên)` là bước đổi đồ thị hoặc khung nhìn: chờ lần lưu nháp (khoảng 5 giây sau thay đổi cuối) để lần lưu thuộc đúng bước.
  - Model kịch bản `parity/canvas-web` ("Canvas thử (proxy)") của `model-proxy` (`webseed.canvas_model`): câu trả lời cố định, ba câu hỏi gợi ý, tên hội thoại, phân loại, gọi tool một lần rồi trả lời. `webseed.canvas_app` tạo app chat/completion/agent-chat trên model này; `webseed.knowledge_config` trỏ kho GPLX của bản nền; `webseed.site_code` lấy mã web app; `webseed.mail_link` đọc đường dẫn trong mail ở fake-smtp.
  - **Socket.io** (`web-canvas-comments`): driver đặt `SOCKETS = True`; `w.record_sockets()` ghi khung socket.io của trình duyệt thành dạng (`paritylib/webframes.py`: tên sự kiện, kiểu `collaboration_event`, đường dẫn khóa; ack; khung nhị phân), lưu `rec-N.sockets.json`; `web-check` so cả khung khi file có, `web-show --sockets` liệt kê. Sự kiện theo chuột và ack `event_broadcasted` tính một lần.
  - **Widget nhúng:** `fake-http` có `PUT/GET /host/<tên>` để driver đặt trang chủ nhà chứa nguyên văn mã nhúng của Access Point, phục vụ ở nguồn khác (`http://localhost:8093`).
  - `w.shot(tên, page=tab)` chụp một tab khác (form human input mở từ mail).

```sh
bin/parity up recorder model-proxy fake-http fake-smtp
PARITY_ENABLE_EMAIL_CODE_LOGIN=true bin/parity sides up
bin/parity baseline save web                 # một lần, khi Dify đang ở dữ liệu chuẩn
bin/parity web-record web-signin             # khôi phục bản nền, ghi rec-1, khôi phục, ghi rec-2, so hai lần
bin/parity web-record web-signin --recording dbg --no-restore --no-shots   # chạy thử driver, không khôi phục
bin/parity web-check web-signin              # rec-1 so với rec-2
bin/parity web-check web-signin --actual capture.jsonl   # rec-1 so với request HCC-FE gửi (cùng định dạng)
bin/parity web-show web-signin               # liệt kê bước và request
uv run python inventory/build-matrix.py --web-only        # cập nhật các dòng web của matrix.csv
```

Lỗi giữa chừng: ảnh trang và cây accessibility lúc lỗi ở `.state/web-failures/`, bản ghi dở thành `*.gz.failed`.

## Kiểm kê (ma trận đối chiếu)

- `inventory/extract-routes.py`:
  - Đọc `url_map` của tiến trình `dify-api` đang chạy, là nguồn chuẩn cho những gì Dify thật sự phục vụ.
  - Đọc route FastAPI của `dify-agent-backend` và `HandleFunc` của `dify-agent-runtime`.
  - Đối chiếu với phần quét AST các decorator route trong source ở tag `1.20.0`. Báo cáo đối chiếu: `inventory/routes-crosscheck.md`.
  - Chỉ xuất metadata: method, path, file:dòng, tên handler. Không xuất thân hàm.
- `inventory/extract-features.py`: kiểm kê task Celery, lịch beat kèm cờ bật, biến cấu hình (tên, kiểu, mặc định khai báo; không lấy giá trị đang chạy), và sự kiện socket.io (nhận và phát).
- `inventory/build-matrix.py` cùng `inventory/phase-map.yaml`: gán module, phase và `remove_later` cho mọi dòng. Cột `flows` được điền từ các fixture đã ghi. Dòng khớp luật `out_of_scope` (vector DB khác Weaviate, KnowledgeFS, các route marketplace) mang `status=out-of-scope` và không có phase: plan không làm phần này. Dòng `job`, `config`, `socket` giữ cột `flows` đã đánh dấu từ bằng chứng của luồng. Dòng `web` lấy từ `inventory/web-flows.yaml`, mỗi luồng giao diện một dòng.

## Test

```sh
uv run python -m unittest discover -s tests -v
```

Test gồm: che dữ liệu, chuẩn hóa và tham chiếu chéo, học giá trị khi replay, khóa băm của model-proxy, khớp route. Có thêm một test đầu cuối cho `model-proxy` với upstream giả lập: ghi, phát lại cả stream, và xác nhận ở chế độ replay không có lần gọi upstream nào.
