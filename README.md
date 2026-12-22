# DACS4
Xây dựng hệ thống AI phát hiện tin nhắn spam/lừa đảo trên website mô phỏng messenger/zalo theo mô hình Agile

| Thư mục | Nội dung |
|---|---|
| `Website-simulation/` | Website chat (Laravel 12): đăng nhập, bạn bè, chat 1-1/nhóm, TCP + WebSocket. Đã kết nối AI. Xem `Website-simulation/README.md` |
| `spam-ai/` | Mô hình AI (Python, scikit-learn, học máy cổ điển): dữ liệu, huấn luyện, dự đoán, dịch vụ HTTP. Xem `spam-ai/README.md` |

Chạy cả hệ thống: `cd Website-simulation && ./scripts/dev.sh` (web :8000, gateway :9501, AI :8001).
