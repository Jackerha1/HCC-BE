# Luồng (zb): nguồn dữ liệu

Driver: [`../drivers/zb-datasources.py`](../drivers/zb-datasources.py). Workspace B: OpenAI-API-compatible (3 model qua `model-proxy`), `general_chunker` và 4 plugin datasource đóng gói từ dify-official-plugins (`firecrawl_datasource`, `gitlab_datasource`, `azure_blob_datasource`, `notion_datasource`). Dịch vụ bên ngoài là máy chủ giả `fake-http/datasources.py` (Firecrawl, GitLab có OAuth, Azure Blob), gọi qua cổng phụ 5018 của recorder.

1. **Credential của plugin datasource:** danh sách, credential sai (plugin báo lỗi), thêm, đổi tên, sửa, đặt mặc định, xóa; GitLab: client OAuth riêng, link cấp quyền, callback (máy chủ giả trả token), xóa client; Azure Blob bằng connection string; Notion: chỉ client OAuth và link cấp quyền.
2. **Crawl web của Dify:** binding API key Firecrawl (khóa sai bị từ chối), crawl đọc credential của plugin Firecrawl, trạng thái job, tạo kho thường từ trang đã crawl, đồng bộ lại tài liệu (route `website-sync` và job `sync_website_document_indexing_task`), ảnh chụp kho.
3. **Notion của Dify:** chỉ các nhánh không gọi `api.notion.com` (danh sách tích hợp, link OAuth khi chưa cấu hình client, callback lỗi, trang và ước tính khi thiếu credential). Các bước đọc trang Notion mang `untestable`.
4. **Pipeline có 3 loại nguồn:** website crawl (Firecrawl), online document (GitLab), online drive (Azure Blob) cùng `local_file`; ô nhập theo node, chạy từng node datasource ở draft và bản đã xuất bản, `variables-inspect`, chạy thử từ từng nguồn, xuất bản, ghi tài liệu từ từng nguồn; ảnh chụp kho và log chạy pipeline; Service API chạy node datasource.

Kết thúc: xóa kho, credential, model, plugin.
