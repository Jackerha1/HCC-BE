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
| `record <flow>\|all [--recording rec-1]` | Chạy driver của luồng qua recorder, lưu `fixtures/<flow>/<recording>.jsonl.gz` |
| `replay <flow>\|all [--target URL] [--recording rec-1]` | Phát lại vào đích, so sánh, ghi báo cáo `HCC/plans/reports/parity-<ngày>-<flow>.md`. Trả mã lỗi 1 nếu có chỗ lệch |
| `offline-check` | Hỏi 8 câu nghiệm thu khi `model-proxy` ở chế độ `replay`. Đạt khi không có lần nào hụt cache và không gọi ra upstream |
| `inventory` | Sinh lại `inventory/routes.csv`, `inventory/features.csv`, `matrix.csv` (giữ nguyên `status` đã có) |
| `schema [--check]` | Xuất hoặc kiểm tra `schema/dify-1.20.0.sql` (`pg_dump --schema-only`, không có dữ liệu) |

Các luồng: `a-auth-workspace`, `b-knowledge-gplx`, `c-chatflow`, `d-dsl-export-import`. Kịch bản từng luồng ở `flows/*.md`. Ngoài ra có `z-smoke-public`, chỉ dùng route công khai, để kiểm tra chính bộ đối chiếu.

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

Theo plan, từ Phase 2 trở đi máy M1 chạy **lần lượt** từng stack: ghi khi chỉ bật Dify, tắt Dify, bật HCC-BE, rồi chạy `bin/parity replay <flow> --target http://localhost:<cổng HCC-BE>` với `model-proxy` ở chế độ `replay`.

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
- `inventory/build-matrix.py` cùng `inventory/phase-map.yaml`: gán module, phase và `remove_later` cho mọi dòng. Cột `flows` được điền từ các fixture đã ghi.

## Test

```sh
uv run python -m unittest discover -s tests -v
```

Test gồm: che dữ liệu, chuẩn hóa và tham chiếu chéo, học giá trị khi replay, khóa băm của model-proxy, khớp route. Có thêm một test đầu cuối cho `model-proxy` với upstream giả lập: ghi, phát lại cả stream, và xác nhận ở chế độ replay không có lần gọi upstream nào.
