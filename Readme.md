# Quản lý kho phụ tùng ô tô

Ứng dụng Streamlit quản lý kho phụ tùng. Trong phase 1, SQLite trên máy chạy ứng dụng là nguồn dữ liệu duy nhất; ứng dụng không kết nối, tải dữ liệu hoặc đồng bộ với Firestore hay Google Sheets.

## Chức năng

- Tìm gần đúng theo mã hàng, tên, danh mục, nơi nhập, nhà sản xuất và vị trí kho.
- Bật “Xem toàn bộ kho” để duyệt tất cả mã hàng; có thể lọc theo danh mục và chọn 25, 50, 100, 200 mã hoặc tất cả mã trên mỗi trang.
- Kết quả tìm kiếm/danh sách kho hiển thị giá bán; “Chỉnh sửa mặt hàng” mở biểu mẫu sửa và “Xem chi tiết” mở thông tin đầy đủ ngay dưới dòng được chọn. Mỗi lần chỉ mở một mặt hàng; chọn mã khác sẽ thay panel đang mở.
- Giá nhập và giá bán dùng dấu cách phân cách hàng nghìn ở danh sách, chi tiết và biểu mẫu, ví dụ `1 234 000 đ`.
- Có thể tải ảnh JPG, PNG hoặc WebP (tối đa 10 MB) cho từng mã hàng khi thêm/sửa; ảnh hiện ở danh sách và chi tiết. Ảnh lưu cục bộ trong thư mục được cấu hình bởi `product_images_dir` (mặc định `data/product_images/`, hoặc cạnh file SQLite nếu để trống `""`), không tải lên Google Sheets. Mặt hàng hiện có cần được tải ảnh lên thủ công.
- Mỗi mã hàng có cờ **Hóa Đơn** dạng boolean (Có/Không), mặc định Không; trường này dùng được trong biểu mẫu, nhập hàng và export.
- Thêm, sửa, xóa hàng; xem tồn kho, đơn vị, vị trí và giá. Mặt hàng đã có lịch sử giao dịch được ẩn khỏi kho thay vì xóa vật lý để giữ nguyên lịch sử bán, nhập và biến động kho.
- Quản lý danh sách khách hàng thân thiết, tạo đơn bán và xem lịch sử bán hàng.
- Khi xác nhận đơn, tồn kho được trừ, doanh thu và biến động kho được ghi trong cùng một transaction SQLite. Dashboard cho phép chọn tháng để xem doanh thu, lợi nhuận và biểu đồ doanh thu theo ngày; tổng số mã hàng luôn hiển thị, còn tổng tiền vốn tồn kho ẩn mặc định và có thể bật bằng checkbox. Có thể chọn năm để tải sổ chi tiết doanh thu theo sheet S1a trong mẫu `docs/SO_SACH_THEO_TT_152.xlsx`, gồm ngày bán, diễn giải hàng hóa, tổng tiền và hình thức thanh toán.
- Lợi nhuận được tính bằng giá bán trừ giá nhập đã chụp tại thời điểm bán; đây là lãi gộp, chưa trừ chi phí vận hành/thuế. Đơn bán ở phase hiện tại được ghi nhận hoàn tất ngay, chưa hỗ trợ hủy hoặc hoàn đơn.
- Lưu dữ liệu bền vững trong SQLite local.

## Cấu trúc giao diện

- `app.py` khởi tạo ứng dụng và điều phối các tab.
- `ui/constants.py` chứa tiêu đề, tên tab và các giới hạn cấu hình giao diện.
- Các tab được tách trong `ui/dashboard.py`, `ui/sales_entry.py`,
  `ui/sales_history.py`, `ui/customer_tab.py`, `ui/inventory_tab.py` và
  `ui/intake_tab.py`.
- `ui/common.py` chứa tiện ích dùng chung cho giao diện.
- Hướng dẫn publish trang tĩnh trên GitHub Pages và app qua Cloudflare Tunnel/Access:
  [`CLOUDFLARE_PUBLISH.md`](./CLOUDFLARE_PUBLISH.md).

## Cài đặt và chạy

Yêu cầu Python 3.11 trở lên.
Streamlit được ghim ở phiên bản `1.55.0` vì các bản mới hơn hiện gặp lỗi hiển thị
trên iOS; không nâng phiên bản nếu chưa kiểm tra lại trên iOS.

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app.py
```

Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app.py
```

Mở URL được Streamlit in ra, thường là `http://localhost:8501`. Đường dẫn file SQLite và thư mục ảnh sản phẩm được cấu hình trong [`config.toml`](./config.toml) (mặc định `data/inventory_cache.sqlite3` và `data/product_images/`, tính tương đối từ thư mục dự án). Có thể ghi đè bằng biến môi trường (`INVENTORY_SQLITE_PATH`, `INVENTORY_PRODUCT_IMAGES_DIR`) hoặc `.streamlit/secrets.toml` (`sqlite_path`, `product_images_dir`). Nếu để `product_images_dir = ""`, ảnh sẽ lưu trong thư mục `product_images/` cạnh file SQLite.

## Lưu ý dữ liệu

- Dữ liệu chỉ nằm trên máy chạy ứng dụng; không tự sao lưu hoặc chia sẻ sang máy khác.
- Sao lưu cả file `data/inventory_cache.sqlite3` và thư mục `data/product_images/` định kỳ để giữ đầy đủ thông tin cùng ảnh sản phẩm.
- Nếu đã từng chạy phiên bản đồng bộ Firestore, file SQLite hiện có được dùng trực tiếp làm dữ liệu local; phase này không tải đè dữ liệu từ Firestore.
- Mã Firestore và Google Sheets được giữ riêng trong `inventory.py` để có thể xem xét tích hợp lại ở phase sau, nhưng app hiện tại không gọi chúng.

## Hợp đồng mô hình dữ liệu

- `data_model.json` mô tả các entity, field, kiểu dữ liệu, hằng số, chỉ mục đề xuất và tình trạng triển khai theo phase.
- `data_model.py` nạp định nghĩa JSON thành các constant Python. Tìm kiếm và cấu hình cột xuất Google Sheets của kho hiện dùng các constant này; ứng dụng kiểm tra các field tích hợp có tồn tại trên `InventoryItem`.
- JSON là hợp đồng dữ liệu, không tự tạo giao diện hoặc tự thay đổi schema SQLite. Khi thêm/xóa field, cần cập nhật model, giao diện, lưu trữ, migration và test liên quan; không xóa field đã có dữ liệu nếu chưa có kế hoạch migration.

## Nhập phiếu hàng bằng CSV

Tool CLI `import_purchase_csv.py` đọc một phiếu CSV và mặc định chỉ chạy dry-run:

```bash
python import_purchase_csv.py don_nhap_hang/Update_HD010514_import.csv
python import_purchase_csv.py don_nhap_hang/Update_HD010514_import.csv --apply
```

Tool mặc định dùng đường dẫn từ `INVENTORY_SQLITE_PATH`, `config.toml`, hoặc `data/inventory_cache.sqlite3`; dùng `--db PATH` để chỉ định database khác, ví dụ nếu đường dẫn SQLite trong Streamlit secrets được tùy chỉnh. Khi áp dụng, tool cộng số lượng nhập vào tồn hiện tại, cập nhật giá nhập theo đơn giá phiếu, giữ giá bán và thông tin hiện có của SKU, tạo mới SKU chưa có và lưu `purchase_receipts`, `purchase_lines`, `stock_movements`. `receipt_id` là khóa chống nhập trùng; nhập lại cùng mã phiếu sẽ bị từ chối. Toàn bộ phiếu, cập nhật tồn và biến động kho được ghi trong một transaction SQLite.

Trong giao diện Streamlit, tab **Nhập hàng** cho phép thêm mã mới hoặc sửa thông tin mã đã có theo phiên. Các thay đổi và file import được đưa vào danh sách chờ để review; chỉ nút **Xác nhận nhập kho** mới ghi vào SQLite. Số lượng nhập được cộng vào tồn hiện tại; xác nhận tạo phiếu nhập, dòng phiếu và stock movement trong cùng transaction. Có thể tải mẫu CSV từ giao diện hoặc import `.csv` / Excel `.xlsx` (tối đa 20 MB, 10.000 dòng). Mã hàng, tên phụ tùng và số lượng nhập là các cột bắt buộc; ô trống ở cột tùy chọn giữ giá trị hiện có khi mã đã tồn tại.

## Chỉnh core.autocrlf

Linux/macOS:

```bash
git config --global core.autocrlf input
```
Windows PowerShell:

```powershell
git config --global core.autocrlf true
```
