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

Giao diện mặc định ở `http://localhost:5173`, tài liệu API ở `http://localhost:8000/docs`. Gradio ở `http://localhost:8000/gradio` sau khi cài dependencies. Khi đã đặt `TRAFFIC_API_TOKEN`, Gradio yêu cầu đăng nhập (tên `admin`, mật khẩu là token); kết quả Gradio được lưu vào lịch sử như video tải lên.

Frontend gọi API cùng origin (Vite proxy sang `http://127.0.0.1:8000` khi dev). Các origin giao diện được phép gọi API và dùng Screen Capture cấu hình bằng `TRAFFIC_UI_ORIGINS` (danh sách origin HTTP(S), phân tách bằng dấu phẩy).

## Đăng nhập và triển khai an toàn

Chạy cục bộ để phát triển có thể không cấu hình gì: khi chưa có mật khẩu lẫn token, API mở hoàn toàn. Khi dùng thật hoặc mở backend ra mạng, hãy bật đăng nhập:

```powershell
# 1. Tạo hash mật khẩu quản trị (nhập mật khẩu 2 lần, tối thiểu 8 ký tự)
.\.venv\Scripts\python.exe -m backend.auth hash

# 2. Đặt biến môi trường cho backend
$env:TRAFFIC_ADMIN_PASSWORD_HASH = "pbkdf2_sha256$310000$...$..."   # giá trị vừa in ra
$env:TRAFFIC_SESSION_SECRET = "<chuỗi ngẫu nhiên dài>"
$env:TRAFFIC_REQUIRE_AUTH = "1"
```

- Giao diện hiện màn hình **Đăng nhập**; backend cấp cookie phiên `HttpOnly`, `SameSite=Strict`, ký HMAC, hết hạn sau `TRAFFIC_SESSION_HOURS` giờ (mặc định 12). Sai mật khẩu 5 lần trong 1 phút thì bị chặn tạm thời. Có nút **Đăng xuất** ở thanh trên.
- Không còn cần đưa token vào file JavaScript (`VITE_API_TOKEN`): biến đó nằm trong bản build, ai mở trang cũng đọc được. Giữ `VITE_API_TOKEN` trống khi đã dùng mật khẩu.
- `TRAFFIC_API_TOKEN` (tùy chọn) vẫn dùng được cho script / tự động hóa qua header `X-API-Token` hoặc `Authorization: Bearer`.
- Giao diện gọi API **cùng origin**: khi `npm run dev`, Vite chuyển tiếp `/api` và `/gradio` sang `VITE_BACKEND_URL` (mặc định `http://127.0.0.1:8000`, xem `vite.config.js`); khi triển khai, backend phục vụ luôn thư mục `dist`. Chỉ đặt `VITE_API_BASE_URL` nếu backend ở địa chỉ khác (khi đó cookie phiên có thể không được gửi do khác site).
- `TRAFFIC_COOKIE_SECURE=1` khi truy cập qua HTTPS. Đăng nhập hiện chỉ có một tài khoản quản trị; nếu cần nhiều người dùng với quyền khác nhau, hãy đặt sau reverse proxy có hệ thống tài khoản riêng.
- `TRAFFIC_REQUIRE_AUTH=1` (tên cũ `TRAFFIC_REQUIRE_API_TOKEN`) làm backend không khởi động nếu chưa cấu hình mật khẩu hoặc token, thay vì chạy ở chế độ mở.

### Docker

```powershell
# Đặt TRAFFIC_ADMIN_PASSWORD_HASH và TRAFFIC_SESSION_SECRET trong file .env cạnh docker-compose.yml
# (trong .env, mỗi ký tự $ của hash phải viết thành $$)
docker compose up --build
```

Image dùng PyTorch bản CPU (nhẹ hơn nhiều so với bản CUDA), chạy bằng user thường, có healthcheck `/api/health`, chỉ lưu dữ liệu trong volume `./uploads`. Screen Capture (MSS) không hoạt động trong container vì không có màn hình desktop.

## Phân tích video và báo cáo

Tải video lên giao diện, chọn **trục vạch đếm** và chạy phân tích. Đếm qua vạch, phát hiện sai chiều và phát hiện vượt đèn đỏ là các luồng độc lập. Để kiểm tra vượt đèn đỏ, bấm **Khoanh vùng đèn**, kéo chọn sát bóng đèn tín hiệu trong khung video; vùng này được lưu cùng cấu hình camera. Sai chiều chỉ được xác nhận bên trong polygon ROI có vector riêng sau khi quỹ đạo Track ID đi ngược vector đủ xa và liên tục; vùng giao lộ/quay đầu nên được loại khỏi ROI. Hệ thống dùng trạng thái màu xanh/vàng/đỏ cho bình thường/cần rà soát/vi phạm đã xác nhận. Backend theo dõi các class COCO car, motorcycle, bus, truck bằng ByteTrack và lưu video MP4 chú thích. Cấu hình camera lưu trong SQLite; kết quả lịch sử cũ không bị ghi lại, nhưng các nhãn sai chiều tạo bởi logic cũ sẽ hiển thị **Cần phân tích lại hướng** cho đến khi chạy phân tích mới. Có thể tải Excel qua nút **Xuất Excel** hoặc API `GET /api/reports.xlsx`.

Trong khối cấu hình camera, dùng **Mã camera** ổn định rồi bấm **Tải cấu hình** hoặc **Lưu cấu hình**. Để thêm ROI, tải video đại diện của camera, bấm **Vẽ ROI chiều**, bấm các đỉnh polygon (ít nhất 3), hoàn tất polygon, rồi bấm điểm bắt đầu và kết thúc của mũi tên theo chiều xe được phép đi. Có thể vẽ nhiều vùng và lưu chung cho một camera. Chạy phân tích mới để áp dụng; cấu hình không thay đổi kết quả đã lưu. Các track chuyển hướng trong ROI được giữ ở trạng thái rà soát thay vì tự kết luận vi phạm.

Các endpoint chính:

- `GET /api/health`, `GET /api/dashboard`, `GET /api/violations` (500 sự kiện mới nhất)
- `GET /api/events?page=&size=&type=&camera_id=&status=&source=&from=&to=&q=`, `PATCH /api/events/{event_id}` (xác nhận / bác bỏ), `GET /api/events/version`
- `GET /api/videos`, `DELETE /api/videos/{id}`
- `POST /api/maintenance/cleanup`
- `GET /api/camera/config?camera_id=camera-01`, `PUT /api/camera/config`
- `POST /api/videos`, `POST /api/videos/{id}/analyze`, `POST /api/analysis/{job_id}/cancel`
- `GET /api/analysis/{job_id}`, `GET /api/analysis/{job_id}/video`
- `GET /api/reports.xlsx`
- `GET /api/live-events/{event_key}/video` (video ghi lại của sự kiện live; sẵn sàng sau khi phiên ghi kết thúc)
- `POST /api/camera/webcam/stop` (đóng file ghi webcam)
- `POST /api/training`, `GET /api/training/{job_id}`, `GET /api/training/{job_id}/weights`
- `POST /api/camera/connect`, `GET /api/camera/frame`, `POST /api/camera/disconnect`
- `GET /api/screen/monitors`, `GET /api/screen/snapshot`, `POST /api/screen/start`, `POST /api/screen/region`, `GET /api/screen/status`, `GET /api/screen/frame`, `POST /api/screen/stop`
- `WS /api/screen/ws` for browser-cropped frames from YouTube player capture

### Screen Capture

Với player YouTube nhúng, bấm **Tự động nhận diện khung YouTube**, cấp quyền chia sẻ và chọn tab TrafficMind trong hộp thoại trình duyệt. Trình duyệt dùng `getDisplayMedia()`, `CropTarget.fromElement()` và `cropTo()` để crop iframe, rồi gửi frame JPEG hợp lệ qua WebSocket cục bộ đến YOLO + ByteTrack. Kết quả hiển thị bên dưới player với bounding box, tracking ID, FPS, thiết bị CPU/CUDA, bộ đếm xe và sự kiện cần rà soát. Không cần nhập tọa độ hoặc khoanh vùng thủ công khi Region Capture được hỗ trợ; luồng YouTube ẩn/URL nội bộ không được trích xuất.

Nếu iframe cuộn ra ngoài viewport hoặc bị che khuất, frontend tạm bỏ qua frame nhưng giữ phiên AI và bộ đếm; khi player hiển thị lại, xử lý tiếp. Thay đổi bố cục được crop theo vị trí hiện tại của iframe. Có thể bật **Ghim player** để giữ player ở góc màn hình khi cuộn. Nếu frame bị gián đoạn hơn 5 giây, ByteTrack được reset để tránh nối nhầm track; tổng số đếm và lịch sử sự kiện vẫn được giữ. Không capture preview đã gắn bounding box nên tránh vòng lặp hình ảnh.

MSS vẫn là phương án dự phòng khi trình duyệt không hỗ trợ Region Capture. Với player YouTube, vùng chụp mặc định theo toàn bộ iframe; nếu cần chọn thủ công, khoanh vùng livestream trên snapshot và vùng được khóa ngay khi thả chuột. Chỉ nút **Chọn lại vùng** mới mở lại thao tác chọn. Khi trang cuộn hoặc cửa sổ đổi kích thước, frontend đồng bộ vị trí qua `POST /api/screen/region`; nếu iframe khuất, ngoài viewport hoặc vượt khỏi màn hình đã chọn, backend tạm dừng chụp nhưng giữ phiên AI và bộ đếm. Backend bật Windows Per-Monitor DPI Awareness và dùng offset/kích thước vật lý của monitor đã chọn. MSS yêu cầu backend chạy trên desktop có livestream đang hiển thị; backend headless hoặc trên máy khác không thể chụp màn hình trình duyệt người dùng. Các luồng RTSP/HLS, webcam và MP4 hiện có vẫn hoạt động riêng như trước.

**Dock YouTube.** Khi mở một camera YouTube nhúng, player (và khung kết quả YOLO khi đang chạy) được neo cố định ở đáy cửa sổ, cạnh nhau, không trôi khi cuộn trang. Nút **Bỏ ghim / Ghim player** đưa player về vị trí trong trang hoặc neo lại; tự tìm khung MSS luôn ghim lại trước khi dò để player hiện đầy đủ. Mỗi camera YouTube tự dùng mã camera riêng (`yt-<id video>`) nên ROI của camera này không hiện sang camera khác.

**Player giám sát (CCTV).** Player YouTube nhúng dùng `controls=0`, `disablekb=1`, `fs=0`, `rel=0`, `iv_load_policy=3`, `autoplay=1`, `mute=1`; một lớp chắn trong suốt phủ lên player nên rê/nhấn chuột không làm hiện giao diện YouTube hay tạm dừng (nút **TƯƠNG TÁC** mở khóa tạm 20 giây). Giao diện định kỳ gửi lệnh `playVideo` để livestream luôn phát. Nhãn camera, đồng hồ và chỉ số YOLO nằm trên thanh tiêu đề phía trên khung hình, không đè lên video, nên không lọt vào khung hình gửi cho YOLO. Nếu có quyền dùng luồng RTSP/HLS trực tiếp, nhập URL đó ở ô camera IP để backend đọc thẳng khung hình gốc.

**Tự tìm khung YouTube (MSS).** Khi đã mở một camera YouTube nhúng, nút "Tự tìm khung YouTube (MSS)" xác định màn hình và vùng pixel vật lý của player mà không cần khoanh tay: giao diện phủ lần lượt hai lớp màu đánh dấu lên iframe (player nháy màu khoảng nửa giây), backend chụp mọi màn hình qua `POST /api/screen/locate` và tìm hình chữ nhật có màu đó; vùng chỉ được chấp nhận khi thấy ở cả hai màu và khớp kích thước iframe. Sau đó phiên MSS tự bắt đầu và vùng chụp đi theo player khi cuộn/đổi kích thước. Nếu không tìm được (cửa sổ trình duyệt bị che), hộp thoại khoanh vùng thủ công mở ra như trước. Trình duyệt không hỗ trợ Region Capture cũng tự dùng cách này.

## Phát hiện đi ngược chiều

- Vẽ ROI polygon + vector chiều cho phép ở mục Camera rồi **Lưu cấu hình**. Luật này chạy độc lập với vạch đếm và vùng đèn.
- Hướng thực tế của mỗi track được tính từ lịch sử tọa độ (vector qua tối đa 4 khung gần nhất) và so với vector cho phép bằng cosine similarity.
- Bốn tham số chỉnh trên giao diện (lưu theo mã camera, gửi kèm mỗi lần phân tích video):
  - **Confidence** (0.05–0.9, mặc định 0.25): ngưỡng tạo track. Detection điểm thấp hơn chỉ dùng để nối dài track đã có.
  - **Ngưỡng góc** (95–175°, mặc định 135°): góc lệch từ đó coi là ngược chiều; dải 30° ngay dưới ngưỡng là "cần rà soát".
  - **Khoảng cách** (0.5–20% đường chéo, mặc định 2%): quãng đường ngược chiều tối thiểu.
  - **Số frame xác nhận** (3–60, mặc định 6): số khung liên tiếp ngược chiều trước khi ghi nhận.
- Khi xác nhận: box đỏ + nhãn `WRONG WAY`, lưu ảnh bằng chứng vào `uploads/evidence/<job_id>/` (live: `uploads/evidence/live-<camera>/`) và thêm sự kiện "Đi ngược chiều" vào danh sách vi phạm (cột Video có nút **Ảnh**).
- **Debug**: video kết quả vẽ thêm vector thực tế, góc lệch/cosine, số frame và quãng đường; kết quả có bảng `direction_debug` nêu lý do từng track trong ROI chưa bị xác nhận.
- ByteTrack dùng cấu hình riêng (ghép thuần IoU, `match_thresh 0.9`) vì cấu hình mặc định làm rớt xe máy/xe nhỏ ở video FPS thấp. Video tải lên suy luận ở `imgsz 960` (`TRAFFIC_VIDEO_IMGSZ`), nguồn live ở 640 (`TRAFFIC_LIVE_IMGSZ`).

**ROI theo từng video.** Mở hoặc tải một video lên luôn bắt đầu với khung hình trống: ROI chiều, vùng làn và vùng đèn vẽ trên video chỉ dùng cho lần phân tích video đó (request gửi `use_saved_config: false`), không lưu vào cấu hình camera và không mang sang video khác. Cấu hình lưu theo mã camera chỉ dùng cho nguồn live.

## Cấu hình phát hiện theo dữ liệu riêng

Các khả năng cần model/vùng riêng mặc định không tạo kết quả. Cấu hình biến môi trường trước khi chạy backend:

- `TRAFFIC_YOLO_MODEL`: model weights YOLO chính; mặc định `yolo26n.pt`. Đường dẫn tương đối được phân giải từ thư mục dự án. API báo AI chưa sẵn sàng và trả 503 thay vì để job chạy với weights không tồn tại.
- `TRAFFIC_HELMET_MODEL`: weights YOLO đã huấn luyện class không đội mũ (tên class nên chứa `no helmet`, `without helmet` hoặc `nohelmet`).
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

Chạy toàn bộ test backend (logic hướng, pipeline, API, hàng đợi job, camera IP, xác thực):

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -t . -v
```

## Huấn luyện

Đặt dataset Ultralytics và file YAML trong `datasets/` (hoặc đặt thư mục khác qua `TRAFFIC_DATASETS_DIR`). Gửi `POST /api/training` JSON như `{"data_yaml":"traffic.yaml","epochs":50,"image_size":640}`. API chỉ cho phép YAML nằm trong thư mục dataset đã cấu hình; weights tốt nhất có thể tải qua endpoint `/weights` khi tác vụ hoàn tất. Có thể thay model nền bằng `TRAFFIC_YOLO_MODEL`.

## Giới hạn và rà soát

- Đăng nhập chỉ có một tài khoản quản trị. Không mở backend ra mạng không tin cậy khi chưa bật đăng nhập và HTTPS; CORS không thay thế xác thực.
- Phát hiện không đội mũ cần weights tương thích được cung cấp. Training cần dataset có nhãn hợp lệ, không tự sinh dữ liệu huấn luyện.
- Phát hiện đèn đỏ và sai làn phụ thuộc ROI/polygon được cấu hình đúng cho camera. Model COCO mặc định không nhận diện được mũ bảo hiểm. Chức năng nhận diện biển số đã được gỡ khỏi hệ thống.
- Kết quả đều là ứng viên hỗ trợ rà soát, có thể sai do che khuất, độ phân giải, góc nhìn, rung camera hoặc cấu hình vùng. Không dùng kết quả chưa xác minh làm căn cứ xử phạt.
- Player YouTube nhúng không tự gửi khung hình vào backend. Nếu cần phân tích nội dung trên màn hình, chỉ dùng Screen Capture với vùng livestream được phép phân tích; không trích xuất URL nội bộ. Webcam/RTSP do người vận hành kết nối và MP4 vẫn được xử lý như các chế độ riêng.
- Ultralytics phát hành theo AGPL-3.0 với tùy chọn giấy phép Enterprise; kiểm tra điều kiện giấy phép trước khi phân phối hoặc dùng thương mại.

## Video ghi từ nguồn live

Webcam, camera IP và Screen Capture ghi video đã chú thích trong `uploads/<session>-live.mp4`. Trong lúc ghi, file tạm là `*-live-raw.mp4`; khi phiên kết thúc (tắt webcam, ngắt camera, dừng Screen Capture hoặc tắt backend) file được chuyển sang H.264 theo FPS thực đo được để phát được trên trình duyệt. Thời gian của sự kiện live trong lịch sử là vị trí trong video ghi đó; cột thời điểm phát hiện là giờ thực.

Vượt đèn đỏ chỉ được ghi nhận khi xe qua vạch theo đúng **trục vạch đếm** đã chọn (ví dụ chọn `down` thì xe đi lên qua vạch không bị tính).

## Cấu trúc backend

```
backend/
  main.py          # lắp ráp app (uvicorn backend.main:app), không có tác dụng phụ khi import
  config.py        # đường dẫn, giới hạn, origin giao diện, chính sách token
  security.py      # token API cho mọi route /api (trừ /api/health), giới hạn Screen Capture
  schemas.py       # mô hình request
  recorder.py      # ghi video live sang H.264
  storage.py       # SQLite + migration
  analysis.py      # analyze_video (vòng lặp đọc file) + tên cũ để tương thích
  gradio_app.py    # /gradio
  routes/          # system, cameras, videos, training, screen
  services/        # jobs (hàng đợi có hủy), live (analyzer theo camera, webcam, camera IP chạy nền), media
  vision/          # models (nạp YOLO), rules (luật giao thông), pipeline (TrafficPipeline dùng chung)
```

- **Một pipeline cho mọi nguồn:** video tải lên, webcam, camera IP và Screen Capture đều dùng `TrafficPipeline`, nên kết quả đếm và sự kiện nhất quán giữa các nguồn.
- **Hàng đợi job:** phân tích video, huấn luyện và Gradio chạy tuần tự trên một worker; job phân tích hủy được bằng `POST /api/analysis/{job_id}/cancel`.
- **Camera IP:** một luồng nền đọc và phân tích theo tốc độ camera; `GET /api/camera/frame` chỉ trả khung mới nhất.
- **Xác thực:** khi đặt `TRAFFIC_API_TOKEN`, mọi route `/api` (kể cả GET và file video) cần token qua header `X-API-Token`, `Authorization: Bearer` hoặc `?access_token=` (dùng cho thẻ `<video>`). WebSocket Screen Capture nhận token trong thông điệp `start`.
- `TRAFFIC_UPLOADS_DIR` (tùy chọn) đổi thư mục lưu video và SQLite, mặc định `uploads/`.

## Rà soát sự kiện và quản lý dữ liệu

Mọi sự kiện (video tải lên, Gradio, webcam, camera IP, Screen Capture) nằm trong một bảng `events` của SQLite. Khi nâng cấp, dữ liệu cũ trong `analysis_runs` và `live_events` được tự động chép sang (migration số 7); các bảng cũ vẫn được giữ nguyên.

- **Rà soát:** mỗi sự kiện có trạng thái `pending` (chờ rà soát), `confirmed` (đã xác nhận) hoặc `rejected` (AI nhận sai), kèm ghi chú và thời điểm rà soát. Trên giao diện, bảng **Lịch sử sự kiện** có nút ✓ / ✕ và bộ lọc theo trạng thái; bấm lại nút đang chọn để đưa về chờ rà soát. File Excel có cột trạng thái và ghi chú.
- **Vùng làn theo camera:** `PUT /api/camera/config` nhận thêm `lane_zones` (cùng định dạng `TRAFFIC_LANE_ZONES`). Bỏ trống trường này thì giữ nguyên vùng làn đã lưu; gửi `[]` để xóa. Camera chưa có vùng làn sẽ dùng `TRAFFIC_LANE_ZONES`.
- **Video trùng:** tải lên một file có nội dung giống hệt file đã có thì backend dùng lại video cũ (`"duplicate": true`) thay vì lưu thêm bản nữa.
- **Xóa video:** `DELETE /api/videos/{id}` xóa video gốc, video kết quả, các lần phân tích và sự kiện của video đó. Bị từ chối nếu video đang được phân tích.
- **Dọn file:** `POST /api/maintenance/cleanup` với `{"older_than_days": 30}` **chỉ liệt kê** file sẽ xóa (file tạm còn sót, video ghi live và video kết quả cũ hơn số ngày). Gửi thêm `"dry_run": false` để xóa thật; video gốc chỉ bị xóa khi có `"include_originals": true`. Sự kiện trong DB được giữ lại.
- `TRAFFIC_RETENTION_DAYS` (tùy chọn, mặc định tắt): khi đặt số ngày > 0, mỗi lần khởi động backend sẽ tự dọn video ghi live và video kết quả cũ hơn số ngày đó (không xóa video gốc).

## Cấu trúc frontend

```
src/
  App.jsx                      # bố cục trang, phân tích video, camera / Screen Capture, vẽ ROI và vùng làn
  api.js                       # gọi API, token (header, ?access_token= cho video)
  constants.js                 # menu, màu sự kiện, camera công khai, loại xe cho vùng làn
  hooks/useLiveHistory.js      # dashboard + sự kiện mới nhất, chỉ tải lại khi dữ liệu đổi
  features/events/             # EventHistoryPanel (lọc, phân trang server, rà soát), EventVideoModal
  features/videos/             # VideoLibraryPanel (mở lại, xóa video)
  components/MetricCard.jsx
  utils/dom.js                 # tiện ích DOM / WebSocket cho Screen Capture
```

- **Cập nhật dữ liệu:** giao diện hỏi `GET /api/events/version` mỗi 2,5 giây (truy vấn rất nhẹ) và chỉ tải lại dashboard / lịch sử khi giá trị đổi; tạm dừng khi tab bị ẩn.
- **Thư viện video:** mở lại video đã tải lên để phân tích với cấu hình khác, hoặc xóa video kèm kết quả (có hộp thoại xác nhận).
- **Vùng làn:** trong khối cấu hình camera, nhập tên làn, chọn loại xe được phép, bấm **Vẽ vùng làn**, bấm các đỉnh trên video rồi **Hoàn tất vùng làn**; **Lưu cấu hình** để áp dụng.
