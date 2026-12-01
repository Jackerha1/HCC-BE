# Luồng (yc): agent

Driver: [`../drivers/yc-agent.py`](../drivers/yc-agent.py). Workspace B: cài OpenAI-API-compatible (3 model qua `model-proxy`, model chat khai báo gọi tool), gói `langgenius/agent` và `json_process`.

1. **strategies:** danh sách provider chiến lược agent, một provider, provider không tồn tại.
2. **chat:** app `agent-chat` dùng tool `api` và tool plugin (không dùng tool dựng sẵn vì mô tả của chúng do HCC-BE tự viết và được gửi cho model); function calling, ReAct (model hỗ trợ gọi tool nên vẫn chạy function calling), giới hạn số vòng, log agent của tin nhắn, cấu hình sai, Service API.
3. **node:** workflow có node `agent` chạy chiến lược `function_calling` và `ReAct` của plugin, node chạy riêng, provider chiến lược không tồn tại.

Luật chuẩn hóa: `time_cost` của lời gọi tool, `delta.index` của stream qua daemon và đồng hồ trong log agent dạng text.
