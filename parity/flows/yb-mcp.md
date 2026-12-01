# Luồng (yb): MCP

Driver: [`../drivers/yb-mcp.py`](../drivers/yb-mcp.py). Workspace B. Máy chủ MCP giả: `fake-mcp/server.py` (`bin/parity up fake-mcp`), Dify gọi qua cổng phụ 5019 (`tool->mcp`) của recorder.

1. **client:** thêm provider MCP loại streamable HTTP, HTTP+SSE, có header khóa, có OAuth; tên, định danh, URL trùng; URL sai; danh sách tool, làm mới, sửa (đổi URL thì tải lại tool), xóa.
2. **oauth:** `mcp/auth` trả URL cấp quyền; driver mở URL trên máy chủ giả (action `oauth-consent`, không ghi), rồi gọi callback `/console/api/mcp/oauth/callback`. Mã cấp quyền chính là `state`, nên replay dùng `state` học được.
3. **node:** workflow có node tool gọi tool MCP của từng provider (kể cả tool báo lỗi và tool trả JSON).
4. **server:** MCP server của app workflow (tạo, sửa, làm mới mã, tắt, bật) và endpoint JSON-RPC `/mcp/server/<code>/mcp` (initialize, tools/list, tools/call, ping, lỗi); app chatflow làm MCP server.
