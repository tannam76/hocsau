# TrafficMind

Ứng dụng React/Vite + FastAPI xử lý video giao thông bằng YOLO26 và ByteTrack. Dashboard, lịch sử sự kiện và Excel chỉ tổng hợp các lần phân tích thật đã lưu trong SQLite tại `uploads/trafficmind.sqlite3`; khi chưa có video được phân tích, các chỉ số ở mức 0.

## Chạy ứng dụng

Yêu cầu Node.js 20+, Python 3.11+ và model `yolo26n.pt`. Inference mặc định chạy CPU.

```powershell
npm install
npm run dev
```

Trong terminal khác:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
python -m uvicorn backend.main:app --reload
```

Giao diện mặc định ở `http://localhost:5173`, tài liệu API ở `http://localhost:8000/docs`. Gradio ở `http://localhost:8000/gradio` sau khi cài dependencies.

## Phân tích video và báo cáo

Tải video lên giao diện, chọn **trục vạch đếm** và chạy phân tích. Đếm qua vạch, phát hiện sai chiều và phát hiện vượt đèn đỏ là các luồng độc lập. Để kiểm tra vượt đèn đỏ, bấm **Khoanh vùng đèn**, kéo chọn sát bóng đèn tín hiệu trong khung video; vùng này được lưu cùng cấu hình camera. Sai chiều chỉ được xác nhận bên trong polygon ROI có vector riêng sau khi quỹ đạo Track ID đi ngược vector đủ xa và liên tục; vùng giao lộ/quay đầu nên được loại khỏi ROI. Hệ thống dùng trạng thái màu xanh/vàng/đỏ cho bình thường/cần rà soát/vi phạm đã xác nhận. Backend theo dõi các class COCO car, motorcycle, bus, truck bằng ByteTrack và lưu video MP4 chú thích. Cấu hình camera lưu trong SQLite; kết quả lịch sử cũ không bị ghi lại, nhưng các nhãn sai chiều tạo bởi logic cũ sẽ hiển thị **Cần phân tích lại hướng** cho đến khi chạy phân tích mới. Có thể tải Excel qua nút **Xuất Excel** hoặc API `GET /api/reports.xlsx`.

Trong khối cấu hình camera, dùng **Mã camera** ổn định rồi bấm **Tải cấu hình** hoặc **Lưu cấu hình**. Để thêm ROI, tải video đại diện của camera, bấm **Vẽ ROI chiều**, bấm các đỉnh polygon (ít nhất 3), hoàn tất polygon, rồi bấm điểm bắt đầu và kết thúc của mũi tên theo chiều xe được phép đi. Có thể vẽ nhiều vùng và lưu chung cho một camera. Chạy phân tích mới để áp dụng; cấu hình không thay đổi kết quả đã lưu. Các track chuyển hướng trong ROI được giữ ở trạng thái rà soát thay vì tự kết luận vi phạm.

Các endpoint chính:

- `GET /api/health`, `GET /api/dashboard`, `GET /api/violations`
- `GET /api/camera/config?camera_id=camera-01`, `PUT /api/camera/config`
- `POST /api/videos`, `POST /api/videos/{id}/analyze`
- `GET /api/analysis/{job_id}`, `GET /api/analysis/{job_id}/video`
- `GET /api/reports.xlsx`
- `POST /api/training`, `GET /api/training/{job_id}`, `GET /api/training/{job_id}/weights`
- `POST /api/camera/connect`, `GET /api/camera/frame`, `POST /api/camera/disconnect`
- `GET /api/screen/monitors`, `GET /api/screen/snapshot`, `POST /api/screen/start`, `POST /api/screen/region`, `GET /api/screen/status`, `GET /api/screen/frame`, `POST /api/screen/stop`
- `WS /api/screen/ws` for browser-cropped frames from YouTube player capture

### Screen Capture

Với player YouTube nhúng, bấm **Tự động nhận diện khung YouTube**, cấp quyền chia sẻ và chọn tab TrafficMind trong hộp thoại trình duyệt. Trình duyệt dùng `getDisplayMedia()`, `CropTarget.fromElement()` và `cropTo()` để crop iframe, rồi gửi frame JPEG hợp lệ qua WebSocket cục bộ đến YOLO + ByteTrack. Kết quả hiển thị bên dưới player với bounding box, tracking ID, FPS, thiết bị CPU/CUDA, bộ đếm xe và sự kiện cần rà soát. Không cần nhập tọa độ hoặc khoanh vùng thủ công khi Region Capture được hỗ trợ; luồng YouTube ẩn/URL nội bộ không được trích xuất.

Nếu iframe cuộn ra ngoài viewport hoặc bị che khuất, frontend tạm bỏ qua frame nhưng giữ phiên AI và bộ đếm; khi player hiển thị lại, xử lý tiếp. Thay đổi bố cục được crop theo vị trí hiện tại của iframe. Có thể bật **Ghim player** để giữ player ở góc màn hình khi cuộn. Nếu frame bị gián đoạn hơn 5 giây, ByteTrack được reset để tránh nối nhầm track; tổng số đếm và lịch sử sự kiện vẫn được giữ. Không capture preview đã gắn bounding box nên tránh vòng lặp hình ảnh.

MSS vẫn là phương án dự phòng khi trình duyệt không hỗ trợ Region Capture. Với player YouTube, vùng chụp mặc định theo toàn bộ iframe; nếu cần chọn thủ công, khoanh vùng livestream trên snapshot và vùng được khóa ngay khi thả chuột. Chỉ nút **Chọn lại vùng** mới mở lại thao tác chọn. Khi trang cuộn hoặc cửa sổ đổi kích thước, frontend đồng bộ vị trí qua `POST /api/screen/region`; nếu iframe khuất, ngoài viewport hoặc vượt khỏi màn hình đã chọn, backend tạm dừng chụp nhưng giữ phiên AI và bộ đếm. Backend bật Windows Per-Monitor DPI Awareness và dùng offset/kích thước vật lý của monitor đã chọn. MSS yêu cầu backend chạy trên desktop có livestream đang hiển thị; backend headless hoặc trên máy khác không thể chụp màn hình trình duyệt người dùng. Các luồng RTSP/HLS, webcam và MP4 hiện có vẫn hoạt động riêng như trước.

## Cấu hình phát hiện theo dữ liệu riêng

Các khả năng cần model/vùng riêng mặc định không tạo kết quả. Cấu hình biến môi trường trước khi chạy backend:

- `TRAFFIC_HELMET_MODEL`: weights YOLO đã huấn luyện class không đội mũ (tên class nên chứa `no helmet`, `without helmet` hoặc `nohelmet`).
- `TRAFFIC_PLATE_MODEL`: weights YOLO phát hiện vùng biển số; cần cài Tesseract OCR trên máy. Có thể đặt `TESSERACT_CMD` nếu chương trình không nằm trong PATH.
- `TRAFFIC_LIGHT_ROI`: vùng đèn tín hiệu chuẩn hóa `[x1,y1,x2,y2]`, ví dụ `[0.42,0.08,0.49,0.18]`. Trong vùng này, bộ xử lý kiểm tra pixel đỏ và ghi nhận xe cắt vạch khi tín hiệu đỏ.
- `TRAFFIC_LANE_ZONES`: JSON mảng vùng làn với polygon chuẩn hóa và giới hạn loại phương tiện. Ví dụ:

```json
[
  {
    "name": "lane-1",
    "polygon": [[0.10, 0.30], [0.55, 0.30], [0.80, 1.0], [0.05, 1.0]],
    "allowed_classes": ["motorcycle", "car"]
  }
]
```

`allowed_classes` nhận `car`, `motorcycle`, `bus`, `truck`. Hướng lưu thông không còn suy ra từ một trục chung hoặc từ trường `direction` cũ; hãy cấu hình polygon và vector qua giao diện/API camera. Khi dùng Screen Capture, các tọa độ ROI/polygon chuẩn hóa tính tương đối trên vùng màn hình đã chọn, không phải toàn bộ desktop. Phát hiện đèn đỏ dùng ROI và ngưỡng màu ảnh, không thay thế mô hình nhận dạng tín hiệu đã được kiểm định.

Kiểm thử logic hướng và API cấu hình bằng:

```powershell
.\.venv\Scripts\python.exe -m unittest backend.tests.test_direction_rules -v
```

## Huấn luyện

Đặt dataset Ultralytics và file YAML trong `datasets/` (hoặc đặt thư mục khác qua `TRAFFIC_DATASETS_DIR`). Gửi `POST /api/training` JSON như `{"data_yaml":"traffic.yaml","epochs":50,"image_size":640}`. API chỉ cho phép YAML nằm trong thư mục dataset đã cấu hình; weights tốt nhất có thể tải qua endpoint `/weights` khi tác vụ hoàn tất. Có thể thay model nền bằng `TRAFFIC_YOLO_MODEL`.

## Giới hạn và rà soát

- Helmet/biển số cần weights tương thích được cung cấp; OCR cần thêm Tesseract. Training cần dataset có nhãn hợp lệ, không tự sinh dữ liệu huấn luyện.
- Phát hiện đèn đỏ và sai làn phụ thuộc ROI/polygon được cấu hình đúng cho camera. Model COCO mặc định không nhận diện được mũ hoặc ký tự biển số.
- Kết quả đều là ứng viên hỗ trợ rà soát, có thể sai do che khuất, độ phân giải, góc nhìn, rung camera hoặc cấu hình vùng. Không dùng kết quả chưa xác minh làm căn cứ xử phạt.
- Player YouTube nhúng không tự gửi khung hình vào backend. Nếu cần phân tích nội dung trên màn hình, chỉ dùng Screen Capture với vùng livestream được phép phân tích; không trích xuất URL nội bộ. Webcam/RTSP do người vận hành kết nối và MP4 vẫn được xử lý như các chế độ riêng.
- Ultralytics phát hành theo AGPL-3.0 với tùy chọn giấy phép Enterprise; kiểm tra điều kiện giấy phép trước khi phân phối hoặc dùng thương mại.
"# hocsau" 
