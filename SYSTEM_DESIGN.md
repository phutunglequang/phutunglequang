# Thiết kế hệ thống quản lý kho phụ tùng ô tô

## 1. Mục tiêu và phạm vi

Thiết kế ứng dụng web quản lý kho phụ tùng bằng Python và Streamlit, dùng được trên máy tính và điện thoại. Hệ thống hướng tới tối đa khoảng 10.000 mã hàng, hỗ trợ nhân viên, quản lý và admin, đồng thời có lộ trình từ chạy nội bộ đến đồng bộ dữ liệu online.

Mục tiêu chi phí hạ tầng là 0 đồng trong giới hạn các gói miễn phí hiện hành. Không thể cam kết miễn phí tuyệt đối hoặc không giới hạn: quota, điều kiện gói miễn phí, khả năng triển khai và giá dịch vụ có thể thay đổi. Cần theo dõi mức sử dụng và có phương án dừng/giới hạn dịch vụ trả phí.

### Hiện trạng repo

Ứng dụng khởi chạy từ `app.py`, dùng Streamlit và SQLite local. Giao diện được chia theo tab trong thư mục `ui/`:

- Tra cứu và quản lý mặt hàng, gồm thông tin ảnh cục bộ.
- Bán hàng, lưu đơn và dòng đơn, trừ tồn trong transaction; hỗ trợ khách hàng, hình thức/trạng thái thanh toán, xem lịch sử và chỉnh sửa đơn.
- Quản lý khách hàng và dashboard doanh thu/lợi nhuận.
- Nhập hàng bằng biểu mẫu hoặc CSV/XLSX vào danh sách chờ; chỉ ghi phiếu và cộng tồn khi xác nhận. `import_purchase_csv.py` cũng cung cấp CLI nhập CSV.

SQLite local là nguồn dữ liệu đang hoạt động. Các lớp Firestore/Google Sheets trong `inventory.py` chưa được ứng dụng gọi; hiện chưa có đăng nhập/phân quyền, audit log, đồng bộ cloud, AI, hủy/hoàn đơn hoặc quy trình backup/restore hoàn chỉnh. Ứng dụng cũng chưa tự cấu hình truy cập LAN; phần kiến trúc và các phase bên dưới là định hướng, không phải mô tả toàn bộ chức năng đã triển khai.

Một điểm chưa đáp ứng nguyên tắc sổ biến động: biểu mẫu tạo/sửa mặt hàng cho phép đặt số lượng trực tiếp qua `create`/`upsert`, không tạo `stock_movement`. Bán hàng, chỉnh sửa đơn và xác nhận phiếu nhập hiện có ghi movement tương ứng.

## 2. Nguyên tắc thiết kế

1. **Một nguồn dữ liệu chuẩn tại mỗi phase.** Phase 1 dùng SQLite; phase 3 dùng Firestore. Không cho phép SQLite, Firestore và Google Sheets cùng sửa một dữ liệu như ba nguồn ngang hàng.
2. **Giao dịch bán hàng phải nguyên tử.** Tạo đơn, ghi dòng hàng, ghi biến động tồn và trừ tồn phải thành công cùng nhau hoặc không có thay đổi nào.
3. **Sheets là bản báo cáo/tra cứu phụ**, không phải cơ sở dữ liệu giao dịch hoặc bản sao đồng bộ hai chiều.
4. **AI chỉ tư vấn và soạn đề xuất.** Mọi thay đổi giá/tồn/đơn hàng cần đi qua nghiệp vụ, phân quyền và xác nhận của người dùng.
5. **Offline có giới hạn rõ ràng.** Không cho phép bán offline trên nhiều thiết bị khi chưa có cơ chế chống bán vượt tồn và giải quyết xung đột.
6. **Quota là ngân sách vận hành.** Đồng bộ theo thay đổi, batch dữ liệu, cache và cảnh báo; không tải toàn bộ dữ liệu lên cloud theo mỗi lần mở app.

## 3. Kiến trúc tổng thể

### Phase 1: LAN, SQLite authoritative

```text
Máy tính/điện thoại trong cùng LAN
                 |
          HTTP nội bộ / Wi-Fi
                 |
     Python + Streamlit trên máy chủ LAN
                 |
       SQLite (nguồn dữ liệu chuẩn)
```

- Chạy Streamlit trên một máy luôn bật trong cửa hàng; bind vào giao diện mạng nội bộ, cấu hình firewall chỉ cho phép LAN.
- Điện thoại và máy tính truy cập cùng địa chỉ IP nội bộ và cổng ứng dụng. Không cần cài app riêng.
- SQLite lưu trên ổ đĩa bền vững của máy chủ, không đặt database trên thư mục chia sẻ mạng/NAS.
- Chỉ một máy chủ ghi database. WAL, transaction và timeout có thể giảm xung đột đọc/ghi; chúng không biến SQLite thành database multi-host.
- Sao lưu định kỳ, kiểm tra khôi phục và phân quyền hệ điều hành trên thư mục dữ liệu.

### Phase 2: Chat AI

```text
Streamlit -> lớp AI/service -> Gemini API (khi được cấu hình)
                      \-----> truy vấn chỉ đọc SQLite
```

- Tạo adapter AI tách khỏi giao diện và lớp lưu trữ; khóa API chỉ nằm trong secrets/environment, không lưu trong Git hoặc SQLite.
- Với câu hỏi tồn kho, giá và doanh thu, ứng dụng lấy số liệu có cấu trúc từ các hàm truy vấn được cho phép rồi đưa kết quả cần thiết vào prompt. Không cho mô hình tự chạy SQL tùy ý.
- Gọi AI theo thao tác rõ ràng của người dùng, không gọi lại trên mỗi lần Streamlit rerun. Giới hạn kích thước ảnh, tần suất và chi phí; hiển thị rõ nếu quota AI hết hoặc dịch vụ không khả dụng.
- Chỉ gửi dữ liệu tối thiểu cần thiết; tránh gửi thông tin khách hàng hoặc dữ liệu nhạy cảm không cần cho câu hỏi.

### Phase 3: Firestore authoritative, SQLite cache, Sheets mirror

```text
Thiết bị -> Streamlit trên server -> Firestore (nguồn chuẩn)
                              |          |
                              |          +-> outbox/thay đổi cần xuất
                              |                         |
                              +-> SQLite cache     worker batch -> Google Sheets
```

- Firestore trở thành nguồn dữ liệu chuẩn. SQLite giữ cache cục bộ để tra cứu nhanh, hỗ trợ một phần đọc khi mất mạng và lưu cursor đồng bộ; không tự chấp nhận ghi offline rồi coi là đã đồng bộ.
- Các thay đổi nghiệp vụ quan trọng được ghi vào Firestore bằng transaction/batch phù hợp. Một thao tác bán nhiều dòng phải kiểm tra đủ tồn và cập nhật tồn, đơn hàng, dòng đơn, stock movements trong cùng ranh giới nguyên tử có thể thực hiện.
- Mọi thay đổi có `updated_at` theo UTC, `revision` tăng đơn điệu trên từng tài liệu và/hoặc change event có ID duy nhất. Xóa dùng tombstone để cache nhận được thông tin xóa.
- Worker đồng bộ dùng cursor bền vững để lấy các thay đổi sau lần đồng bộ trước, áp dụng upsert/xóa idempotent vào SQLite rồi mới lưu cursor. Phân trang theo thời gian/ID hoặc sequence; xử lý retry và sự kiện trùng mà không nhân đôi dữ liệu.
- Khi khởi tạo máy mới hoặc cache không hợp lệ, thực hiện bootstrap có phân trang, sau đó chuyển sang incremental sync. Không chạy full scan theo mỗi phiên người dùng.
- Có thể dùng listener khi ứng dụng chạy liên tục để giảm độ trễ; không xem listener là thay thế cho cursor bền vững/reconciliation. Tần suất polling, thời gian lưu change events và retry phải được đặt theo quota quan sát được.
- Sheets được xuất theo lô từ dữ liệu chuẩn hoặc outbox. Worker gom nhiều thay đổi, chỉ ghi những hàng thay đổi qua batch API; chạy xuất báo cáo theo lịch hoặc khi đủ số thay đổi. Không đọc toàn bộ Sheet cho mỗi lần tra cứu, không gọi API một lần cho từng ô/hàng, không cho sửa Sheet để cập nhật kho.
- Một lần khởi tạo Sheet có thể cần đọc header/index; sau đó duy trì chỉ mục SKU/row trong worker và kiểm tra lại định kỳ hoặc khi nhận lỗi. Nếu cần bản báo cáo đầy đủ, xuất snapshot theo lô ngoài luồng, không chặn giao dịch bán hàng.
- Trạng thái Sheets là `pending / exported / failed`, có retry backoff và cảnh báo. Lỗi Sheets không rollback một giao dịch đã commit thành công trên Firestore.

**Giới hạn quan trọng:** Firestore giới hạn kích thước batch/transaction và thời gian transaction. Đơn có nhiều dòng cần chia/thiết kế schema phù hợp; nếu không thể bảo đảm nguyên tử trong giới hạn dịch vụ, giới hạn số dòng mỗi đơn hoặc dùng mô hình reservation/workflow có trạng thái rõ ràng thay vì giả vờ giao dịch đã hoàn tất.

### Phase 4: triển khai online

- Chuyển ứng dụng và worker lên nền tảng có free tier phù hợp, giữ Firestore là dữ liệu chuẩn và SQLite chỉ là cache có thể tạo lại.
- Free tier thường có hạn mức, yêu cầu billing, giới hạn tài nguyên, sleep hoặc điều kiện lưu trữ riêng; cần kiểm chứng tại thời điểm triển khai. Không dùng filesystem tạm của container làm nơi lưu dữ liệu chuẩn.
- Streamlit Community Cloud hoặc dịch vụ tương đương chỉ được chọn sau khi xác minh chính sách, secrets, uptime, giới hạn tài nguyên và tính phù hợp với app. Nếu chạy nhiều replica, không dùng một file SQLite cục bộ làm cache chia sẻ.
- Nếu không còn nền tảng đáp ứng yêu cầu trong ngân sách 0 đồng, giữ phase LAN hoặc xin duyệt ngân sách; không tự động phát sinh chi phí.

## 4. Mô hình dữ liệu

Mô hình bên dưới là hợp đồng mục tiêu dùng chung cho SQLite ở phase 1 và Firestore ở phase 3, không phải bản sao chính xác của schema SQLite hiện tại. Các nghiệp vụ bán hàng lưu số tiền bằng số nguyên VND; riêng giá nhập/bán trong `InventoryItem` hiện vẫn là `float` và SQLite `REAL`. Đổi các giá này sang số nguyên VND cần migration dữ liệu tường minh.

Trong giao diện hiện tại, trường nguồn nhập hiển thị là “Nơi nhập”; SQLite vẫn giữ tên cột legacy `brand` để tránh migration không cần thiết. Khi có migration schema chính thức, có thể đổi tên nội bộ đồng bộ với hợp đồng dữ liệu.

Hợp đồng machine-readable nằm trong [`data_model.json`](./data_model.json); [`data_model.py`](./data_model.py) nạp các định nghĩa thành constant Python và kiểm tra những field kho đang được tích hợp với code. Đây không phải bộ sinh schema: thêm/xóa field trong JSON không tự chạy migration SQLite, thay đổi dataclass hay tạo control giao diện. Mỗi thay đổi cần cập nhật các lớp liên quan, migration dữ liệu và test. Nguyên tắc thiết kế là mọi thay đổi tồn phải có movement cùng transaction; hiện tại biểu mẫu tạo/sửa mặt hàng là ngoại lệ chưa được ghi movement và cần khắc phục trước khi coi invariant này đã được thực thi đầy đủ.

| Thực thể | Trường chính | Mục đích |
|---|---|---|
| `users` | `user_id`, `username`, `password_hash`, `role`, `active`, `created_at` | Tài khoản và phân quyền |
| `inventory` | `sku`, `name`, `category`, `brand` (Nơi nhập; legacy), `compatible_vehicle`, `unit`, `purchase_price_vnd`, `sale_price_vnd`, `quantity`, `location`, `notes`, `revision`, `updated_at`, `deleted_at` | Danh mục và tồn hiện tại |
| `customers` | `customer_id`, `name`, `phone`, `notes`, `loyalty_tier`, `active`, `created_at` | Khách hàng thân thiết; hạn chế dữ liệu cá nhân |
| `purchase_receipts` | `receipt_id`, `supplier`, `status`, `created_by`, `created_at`, `received_at` | Phiếu nhập kho |
| `purchase_lines` | `receipt_id`, `sku`, `quantity`, `unit_cost_vnd` | Số lượng/giá nhập từng mã |
| `sales` | `sale_id`, `customer_id`, `status`, `subtotal_vnd`, `discount_vnd`, `total_vnd`, `created_by`, `created_at`, `sold_at`, `idempotency_key`, `payment_method`, `payment_status` | Đơn hàng, doanh thu và thanh toán |
| `sale_lines` | `sale_id`, `sku`, `quantity`, `unit_price_vnd`, `unit_cost_snapshot_vnd`, `line_total_vnd` | Giá bán/giá vốn tại thời điểm bán |
| `stock_movements` | `movement_id`, `sku`, `type`, `quantity_delta`, `reference_id`, `created_by`, `created_at` | Sổ biến động nhập, bán, sửa đơn, trả, điều chỉnh |
| `audit_log` | `event_id`, `actor_id`, `action`, `entity_type`, `entity_id`, `created_at`, `metadata` | Dấu vết thao tác quan trọng |
| `sync_outbox` | `event_id`, `entity_type`, `entity_id`, `payload/version`, `status`, `attempts`, `next_attempt_at` | Hàng đợi xuất Sheets và theo dõi đồng bộ |

`quantity` là số dư hiện tại để đọc nhanh; `stock_movements` là lịch sử giải thích số dư. Mọi thay đổi tồn phải cập nhật cả hai trong cùng transaction. Phiếu nhập chỉ tăng tồn khi được xác nhận nhận hàng. Giá vốn snapshot trong dòng bán dùng cho báo cáo lợi nhuận lịch sử dù giá nhập danh mục thay đổi về sau.

### Chỉ mục và tìm kiếm

- SQLite: khóa chính/index trên `sku`; index `name`, `category`, `brand`, `compatible_vehicle`, `updated_at`, `sold_at`, `customer_id`; index kết hợp phù hợp với truy vấn lịch sử. Tìm kiếm gần đúng có thể tiếp tục dùng RapidFuzz cho 10.000 mã hàng; chỉ nạp tập dữ liệu cần thiết, phân trang kết quả và đo hiệu năng.
- Firestore: document ID của hàng là SKU; dữ liệu đơn, dòng đơn và biến động có ID ổn định. Tạo composite indexes chỉ cho truy vấn thực sự dùng (ví dụ thời gian + trạng thái). Tránh truy vấn toàn collection để phục vụ trang danh mục hoặc mỗi lần sync.
- Trường dòng xe nên được chuẩn hóa vào danh sách/collection quan hệ nếu nhu cầu lọc chính xác tăng; ghi chú chỉ là dữ liệu hỗ trợ tìm kiếm, không phải nguồn duy nhất cho tương thích xe.

## 5. Nghiệp vụ và tính toàn vẹn

### Bán hàng

1. Nhân viên chọn khách (tùy chọn), SKU, số lượng; server kiểm tra dữ liệu, giá và quyền.
2. Tạo `idempotency_key` để chống gửi lặp khi người dùng bấm nhiều lần/mạng chập chờn.
3. Trong một transaction: kiểm tra trạng thái đơn, tồn đủ; tạo đơn và dòng đơn; giảm số dư tồn; ghi stock movement và audit event.
4. Chỉ hiển thị thành công sau khi commit. Nếu tồn không đủ, transaction thất bại và không ghi dở dang.
5. Hủy/hoàn hàng tạo nghiệp vụ đảo có liên kết với đơn gốc và movement mới; không xóa lịch sử bán đã chốt.

Doanh thu ngày được tính từ đơn đã hoàn tất theo `sold_at` và múi giờ nghiệp vụ `Asia/Ho_Chi_Minh`; tách doanh thu gộp, giảm giá, hoàn tiền và lợi nhuận gộp. Không suy doanh thu từ số dư kho.

### Nhập và điều chỉnh tồn

- Tạo phiếu nhập nháp; chỉ xác nhận nhận hàng mới cộng tồn và ghi movement.
- Điều chỉnh tồn bắt buộc có lý do và quyền quản lý/admin.
- Không cho sửa trực tiếp số tồn mà bỏ qua sổ movement; nếu UI cho nhập số đếm thực tế, tạo movement chênh lệch.

### Phân quyền

| Vai trò | Quyền đề xuất |
|---|---|
| Nhân viên | Tìm hàng, xem giá/tồn, tạo đơn bán, xem khách hàng cần thiết; không quản lý user hoặc xóa lịch sử |
| Quản lý | Nhân viên + nhập/nhận hàng, quản lý khách hàng, điều chỉnh tồn có audit, xem báo cáo doanh thu/lợi nhuận |
| Admin | Toàn quyền nghiệp vụ, quản lý tài khoản/vai trò, cấu hình tích hợp và xuất dữ liệu |

Mặc định từ chối nếu chưa xác thực. Kiểm tra quyền ở lớp service/server cho từng thao tác, không chỉ ẩn nút trên Streamlit. Lưu mật khẩu bằng hash phù hợp (ví dụ Argon2/bcrypt), không lưu mật khẩu rõ; hạn chế thử đăng nhập và ghi audit cho thao tác nhạy cảm. Phase 1 LAN không đồng nghĩa an toàn tuyệt đối: dùng mạng tin cậy, bảo vệ máy chủ và không mở cổng router ra Internet.

## 6. Đồng bộ và kiểm soát quota

### Quy tắc nguồn dữ liệu

| Phase | Dữ liệu chuẩn | Vai trò SQLite | Vai trò Sheets |
|---|---|---|---|
| 1 | SQLite | Lưu trữ và xử lý giao dịch | Không kết nối |
| 2 | SQLite | Như phase 1 | Không kết nối |
| 3 | Firestore | Cache/tra cứu local; không tự nhận ghi online thành công | Bản xuất báo cáo, chỉ một chiều |
| 4 | Firestore | Cache có thể tái tạo | Bản xuất báo cáo, chỉ một chiều |

### Giảm số lần đọc/ghi online

- Đọc theo trang và chỉ các trường/collection cần thiết; không tải lại danh mục 10.000 SKU cho từng request.
- Khởi tạo cache một lần; đồng bộ phần thay đổi sau cursor, có backoff khi lỗi và không retry nóng.
- Tách thao tác người dùng khỏi sync nền; cache được cập nhật theo dữ liệu đã commit, worker xử lý delta thay vì full export.
- Gom nhiều thay đổi Sheets thành một `batchUpdate`; chạy theo lịch/threshold. Không gọi Google Sheets cho từng lần tìm kiếm, từng ô hay từng đơn hàng.
- Firestore vẫn cần ghi dữ liệu giao dịch để bảo đảm tính đúng; không trì hoãn trừ tồn/ghi đơn chỉ để tiết kiệm quota. Tối ưu schema/batch có kiểm chứng, không hy sinh nguyên tử.
- Theo dõi số lượt đọc/ghi, số lần retry, backlog outbox, độ trễ cache và lỗi quota. Đặt cảnh báo theo quota thực tế của project; có ngưỡng dừng đồng bộ Sheets/AI trước khi phát sinh chi phí.
- Xem Google Sheets như bản sao eventual consistency: ghi nhận thời điểm xuất gần nhất và trạng thái sync; khi dùng báo cáo cần nói rõ độ trễ.

## 7. AI: phạm vi và an toàn nghiệp vụ

- **Hỏi giá/tồn/doanh thu:** mô hình phân loại câu hỏi hoặc trích tham số; backend gọi truy vấn được kiểm soát và trả dữ liệu có thời điểm cập nhật. AI không tự đoán số liệu.
- **Chụp ảnh mặt hàng:** nhận ảnh theo sự đồng ý, đề xuất SKU/tên/nhãn để nhân viên xác nhận; ảnh không đủ rõ phải yêu cầu nhập tay. Nhận diện ảnh không thay thế kiểm tra SKU.
- **Chụp ảnh đơn/phiếu:** OCR/vision tạo bản nháp các dòng, số lượng, giá; không tự tạo đơn đã chốt hoặc trừ kho nếu chưa được người dùng rà soát và xác nhận.
- **Gợi ý nhập hàng:** dùng lịch sử bán, tồn, thời gian giao hàng và ngưỡng tồn tối thiểu; hiển thị giả định và khoảng thời gian phân tích. Không tự đặt hàng.
- Gemini free tier (nếu khả dụng) có hạn mức/thay đổi chính sách và không bảo đảm phù hợp dữ liệu kinh doanh. Không gửi ảnh/dữ liệu nhận dạng khách hàng nếu không cần thiết; cung cấp thao tác xóa ảnh và thời hạn lưu nếu có lưu.
- API lỗi, hết quota hoặc đầu ra không hợp lệ phải hiện thông báo; app vẫn sử dụng được các chức năng kho không cần AI.

## 8. Giao diện và truy cập thiết bị

- Thiết kế Streamlit theo luồng thao tác đơn giản, bảng/kết quả phân trang, biểu mẫu nhập liệu ngắn; ưu tiên giao diện một cột cho màn hình điện thoại.
- Kiểm tra trên viewport nhỏ: tìm hàng, xem tồn/giá, tạo đơn, xác nhận nhập; tránh phụ thuộc hover hoặc bảng rộng không cuộn được.
- LAN: hướng dẫn người dùng mở địa chỉ IP nội bộ của máy chủ; địa chỉ có thể đổi nếu router không đặt DHCP reservation.
- Online: bắt buộc HTTPS, quản lý secrets, kiểm soát phiên đăng nhập và giới hạn truy cập; không công khai trang quản trị hoặc secrets.

## 9. Sao lưu, phục hồi và vận hành

- Phase 1: sao lưu SQLite nhất quán bằng SQLite backup API hoặc dừng ghi ngắn trước khi sao chép; giữ bản sao ngoài máy chủ và kiểm tra khôi phục định kỳ. Không chỉ sao chép file khi WAL đang hoạt động.
- Phase 3/4: lập kế hoạch export/backup Firestore và chính sách lưu trữ; xác minh chi phí và điều kiện miễn phí trước khi bật. SQLite cache có thể dựng lại nhưng không thay cho backup dữ liệu chuẩn.
- Ghi log lỗi có ngữ cảnh nhưng không ghi mật khẩu, API key, token hoặc thông tin cá nhân dư thừa.
- Health/status cần báo trạng thái DB, lần sync gần nhất, backlog Sheets, phiên bản schema và dung lượng backup.
- Migration schema có version, backup trước khi chạy và kiểm tra rollback/khôi phục.

## 10. Lộ trình và tiêu chí nghiệm thu

### Phase 1 — Ứng dụng LAN với SQLite

- Giữ tìm kiếm và quản lý danh mục hiện có; hoàn thiện schema/di trú.
- Có CLI nhập phiếu CSV với kiểm tra/dry-run và giao diện nhập hàng theo session: review danh sách trước khi xác nhận, import CSV/XLSX, cộng tồn và ghi phiếu/biến động kho nguyên tử.
- Đã triển khai danh sách khách hàng, đơn bán hoàn tất, stock movements, lịch sử bán, doanh thu/lợi nhuận tháng và biểu đồ doanh thu ngày. Đơn bán trừ tồn, ghi dòng hàng và biến động kho trong một transaction SQLite; lợi nhuận dùng giá vốn snapshot tại thời điểm bán.
- Tài khoản/phân quyền, audit log, hủy/hoàn đơn và quy trình sao lưu/khôi phục vẫn cần hoàn thiện.
- Đã kiểm thử transaction bán hàng, tồn không đủ và khóa chống gửi lặp; tiếp tục kiểm thử hủy/hoàn, sao lưu/khôi phục và 10.000 mã hàng.
- Nghiệm thu: hai thiết bị trong cùng LAN truy cập được; không trừ tồn hai lần khi gửi lặp; đơn thất bại không để lại cập nhật một phần; tìm kiếm và báo cáo đáp ứng thời gian chấp nhận được trên máy chủ mục tiêu.

### Phase 2 — Gemini

- Thêm chat chỉ đọc số liệu, tra cứu sản phẩm, xử lý ảnh tạo bản nháp và gợi ý nhập.
- Thêm giới hạn quota, bảo vệ dữ liệu và thông báo khi AI không sẵn sàng.
- Nghiệm thu: AI không ghi kho/đơn nếu chưa có xác nhận nghiệp vụ; số liệu được truy xuất từ DB và có thời điểm tham chiếu.

### Phase 3 — Firestore + Google Sheets

- Chuyển dữ liệu ban đầu có kiểm tra số lượng SKU, tổng tồn, đơn và checksum; khóa ghi trong thời gian cutover.
- Đưa Firestore thành nguồn chuẩn; triển khai incremental sync, tombstone, idempotency, outbox Sheets, retry và dashboard quota.
- Chạy đối soát SQLite-cache với Firestore; diễn tập mất mạng, lỗi quota, worker dừng giữa chừng và khôi phục cache.
- Nghiệm thu: retry không nhân đôi; Sheets lỗi không làm mất đơn; không có đường ghi hai chiều; số thao tác đọc/ghi đạt ngân sách đo được theo tải thực tế.

### Phase 4 — Online hosting

- Chọn nền tảng sau khi kiểm tra điều kiện free tier, secrets, HTTPS, storage bền vững, sleep, giới hạn CPU/RAM và yêu cầu billing.
- Tách worker nếu cần; cấu hình backup, cảnh báo, giới hạn truy cập và kiểm thử từ điện thoại/mạng ngoài.
- Nghiệm thu: không phụ thuộc filesystem ephemeral; có thể khôi phục dịch vụ/dựng lại cache; không phát sinh chi phí ngoài ngưỡng đã được duyệt.

## 11. Rủi ro và quyết định cần chốt trước khi triển khai

- “Miễn phí 100%” phụ thuộc quota/điều khoản nhà cung cấp; AI, hosting, sao lưu hoặc vượt hạn mức có thể cần trả phí. Mặc định tắt tích hợp có nguy cơ phát sinh chi phí cho đến khi admin cấu hình và xác nhận hạn mức.
- Một máy chủ SQLite trong LAN là điểm lỗi đơn; cần backup, UPS nếu phù hợp và quy trình khôi phục.
- Firestore và Sheets không tạo thành một transaction phân tán. Firestore quyết định kết quả giao dịch; Sheets cập nhật bất đồng bộ.
- Nếu nhiều server cùng xử lý giao dịch, mọi cập nhật tồn phải dựa trên transaction Firestore và kiểm tra revision/tồn bên trong transaction; không dựa vào cache SQLite.
- Cần chốt quy tắc giá vốn (giá nhập gần nhất hay bình quân), quy trình trả hàng/hoàn tiền, cách tính doanh thu theo ca/ngày và chính sách lưu thông tin khách hàng trước khi xây dựng báo cáo cuối cùng.
