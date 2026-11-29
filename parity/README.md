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
| `up [model-proxy] [recorder]` | Chạy nền `model-proxy` (cổng 8091) và `recorder` (cổng 8090 → nginx của Dify ở cổng 80). PID và log lưu ở `.state/`. Nếu cổng đang bị chiếm thì báo lỗi, không tự đổi cổng |
| `down` | Dừng các tiến trình do `up` chạy |
| `proxy-mode record\|replay\|passthrough` | Đổi chế độ `model-proxy` khi đang chạy |
| `setup` | Tạo phía Dify (chạy lại không tạo trùng): cài plugin OpenAI-API-compatible 0.0.87, đăng ký 3 model trỏ vào proxy, sao chép kho GPLX và chatflow "Trợ lý Hành chính công". Id lưu ở `.state/ids.yaml` |
| `setup-isolation` | Tạo workspace B trên Dify cho luồng `f-isolation`: chủ workspace (mật khẩu sinh ngẫu nhiên, lưu `.state/test-accounts.yaml`), một app, một kho tri thức. Xem `flows/f-isolation.md` |
| `export-state` | Khi Dify đang chạy: xuất dữ liệu (không có schema) của các bảng mà đích phát lại cần, ra `.state/seed/dify-data.sql` (quyền 600) |
| `import-state` | Khi HCC-BE đang chạy: nạp dữ liệu đó vào database của HCC-BE (copy bảng sang bảng), đặt mật khẩu cho 2 tài khoản phát lại bằng lệnh của HCC-BE, chép file đã upload sang kho lưu trữ của HCC-BE |
| `schema-diff` | So schema database của HCC-BE với `schema/dify-1.20.0.sql`, từng bảng HCC-BE đang có. Mọi chỗ lệch phải có lý do trong `schema-deviations.yaml`, nếu không thì trả mã lỗi 1 |
| `record <flow>\|all [--recording rec-1]` | Chạy driver của luồng qua recorder, lưu `fixtures/<flow>/<recording>.jsonl.gz` |
| `replay <flow>[,<flow>…]\|all [--target URL] [--recording rec-1] [--pause 70] [--mark-phase N]` | Phát lại vào đích, so sánh, ghi báo cáo `HCC/plans/reports/parity-<ngày>-<flow>.md`. Trả mã lỗi 1 nếu có chỗ lệch. `--pause` chờ giữa hai lần ghi của cùng luồng (route gửi mail chỉ cho 1 lần/phút). `--mark-phase` cập nhật cột `status` trong `matrix.csv` cho các route HTTP của phase đó |
| `offline-check` | Hỏi 8 câu nghiệm thu khi `model-proxy` ở chế độ `replay`. Đạt khi không có lần nào hụt cache và không gọi ra upstream |
| `inventory` | Sinh lại `inventory/routes.csv`, `inventory/features.csv`, `matrix.csv` (giữ nguyên `status` đã có, trừ các dòng `out-of-scope`) |
| `schema [--check]` | Xuất hoặc kiểm tra `schema/dify-1.20.0.sql` (`pg_dump --schema-only`, không có dữ liệu) |

Các luồng: `a-auth-workspace`, `b-knowledge-gplx`, `c-chatflow`, `d-dsl-export-import`, `e-foundation` (mọi route Phase 2 cùng nhánh lỗi), `f-isolation` (tách dữ liệu giữa hai workspace). Kịch bản từng luồng ở `flows/*.md`. Ngoài `all` còn có `g-root-endpoints` (`/health`, `/threads`, `/db-pool-stat`, ghi qua proxy riêng, xem `flows/g-root-endpoints.md`) và `z-smoke-public` (chỉ dùng route công khai, để kiểm tra chính bộ đối chiếu).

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
- **paritylib/replay.py:** dựng lại request bằng các giá trị đã học được: ID, token và hash mà đích trả về ở các response trước, mã lần chạy mới, và secrets. Mỗi "actor" có phiên cookie riêng. Header CSRF lấy từ cookie `csrf_token`. Nhóm poll được phát lại bằng cách hỏi lặp tới khi đích đạt đúng trạng thái cuối đã ghi.
- **normalize-rules.yaml:** các trường bỏ qua khi so (`*_at`, `elapsed_time`…). ID, hash và token được thay bằng `<loại:N>`, đánh số theo lần xuất hiện đầu tiên, nên tham chiếu chéo giữa các response vẫn được so. Còn có danh sách mảng so như tập hợp, và các sự kiện SSE bỏ qua (`ping`). Mỗi luật phải ghi lý do. Chỉ thêm luật khi replay Dify vào chính nó cho thấy trường đó thay đổi giữa các lần chạy.

## Kiểm kê (ma trận đối chiếu)

- `inventory/extract-routes.py`:
  - Đọc `url_map` của tiến trình `dify-api` đang chạy, là nguồn chuẩn cho những gì Dify thật sự phục vụ.
  - Đọc route FastAPI của `dify-agent-backend` và `HandleFunc` của `dify-agent-runtime`.
  - Đối chiếu với phần quét AST các decorator route trong source ở tag `1.20.0`. Báo cáo đối chiếu: `inventory/routes-crosscheck.md`.
  - Chỉ xuất metadata: method, path, file:dòng, tên handler. Không xuất thân hàm.
- `inventory/extract-features.py`: kiểm kê task Celery, lịch beat kèm cờ bật, biến cấu hình (tên, kiểu, mặc định khai báo; không lấy giá trị đang chạy), và sự kiện socket.io (nhận và phát).
- `inventory/build-matrix.py` cùng `inventory/phase-map.yaml`: gán module, phase và `remove_later` cho mọi dòng. Cột `flows` được điền từ các fixture đã ghi. Dòng khớp luật `out_of_scope` (vector DB khác Weaviate, KnowledgeFS, các route marketplace) mang `status=out-of-scope` và không có phase: plan không làm phần này.

## Test

```sh
uv run python -m unittest discover -s tests -v
```

Test gồm: che dữ liệu, chuẩn hóa và tham chiếu chéo, học giá trị khi replay, khóa băm của model-proxy, khớp route. Có thêm một test đầu cuối cho `model-proxy` với upstream giả lập: ghi, phát lại cả stream, và xác nhận ở chế độ replay không có lần gọi upstream nào.
