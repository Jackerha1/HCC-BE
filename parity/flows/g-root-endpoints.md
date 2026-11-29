# Luồng (g): route gốc của tiến trình api

Driver: [`../drivers/g-root-endpoints.py`](../drivers/g-root-endpoints.py).

`/health`, `/threads` và `/db-pool-stat` không đi qua nginx của Dify. Để ghi, chạy tạm một container nginx trong mạng `docker_default`, chuyển `127.0.0.1:5011` tới `api:5001`, cùng một recorder thứ hai:

```sh
uv run mitmdump --mode reverse:http://localhost:5011 -p 8092 -q -s recorder/addon.py
bin/parity record g-root-endpoints --recording rec-1 --via http://localhost:8092
```

Ghi xong thì dừng cả hai. Phát lại vào HCC-BE thì đi thẳng: `bin/parity replay g-root-endpoints --target http://localhost:8000`.

Khi chưa bật `ADMIN_API_KEY_ENABLE`, hai route chẩn đoán trả 401 dạng HTML với thông báo `API key is invalid.`. Trường `pid` của `/health` là mã tiến trình của hệ điều hành, nên được bỏ qua khi so.
