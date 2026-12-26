# Hướng dẫn cho AI agents

## Tổng quan

Đây là ứng dụng Streamlit bằng Python để quản lý kho phụ tùng ô tô. Hiện tại
SQLite trên máy chạy ứng dụng là nguồn dữ liệu duy nhất; ứng dụng không đồng
bộ Firestore hoặc Google Sheets. Một số lớp và trường trong mô hình dữ liệu mô
tả phase tương lai, không đồng nghĩa chức năng đó đã được triển khai.

Đọc [`Readme.md`](./Readme.md) để biết chức năng và cách chạy; đọc
[`SYSTEM_DESIGN.md`](./SYSTEM_DESIGN.md) khi cần chi tiết kiến trúc, phase và
các giới hạn đang biết.

## Bản đồ mã nguồn

- `app.py`: cấu hình Streamlit, khởi tạo database/repository và điều phối các tab.
- `inventory.py`: `InventoryItem`, tìm kiếm gần đúng và lưu trữ danh mục trong
  `SQLiteInventoryCache`; có xử lý tương thích/migration schema khi khởi tạo.
- `sales.py`: repository SQLite cho khách hàng, đơn bán, dòng đơn và biến động
  kho; chứa các thao tác nghiệp vụ bán hàng và báo cáo.
- `intake.py`: đọc/kiểm tra dữ liệu nhập hàng, tạo mẫu và áp dụng các bản nháp.
- `import_purchase_csv.py`: CLI import phiếu CSV, dry-run mặc định; `--apply` để
  ghi dữ liệu.
- `data_model.json`: hợp đồng dữ liệu và metadata; `data_model.py` nạp, kiểm tra
  và cung cấp constants cho Python. File JSON không tự tạo schema hoặc migration.
- `ui/`: giao diện Streamlit. `common.py` chứa cấu hình database và tiện ích
  dùng chung; các module còn lại tương ứng dashboard, kho, nhập hàng, khách
  hàng, tạo đơn và lịch sử bán.
- `tests/`: kiểm thử lưu trữ, model, nhập hàng, kho, bán hàng và giao diện.
- `data/`: database local mặc định. Ảnh sản phẩm lưu trong `product_images/`
  cạnh SQLite database.
- `docs/` và `CLOUDFLARE_PUBLISH.md`: landing page tĩnh và hướng dẫn publish.
  GitHub Pages chỉ host trang tĩnh, không chạy ứng dụng Python.

## Quy tắc cần giữ

1. Giữ SQLite local là nguồn dữ liệu hiện tại; không thêm kết nối cloud hoặc
   đồng bộ ngầm nếu yêu cầu không chỉ rõ.
2. Thay đổi field kho cần xem xét đồng bộ `InventoryItem`, `data_model.json`,
   SQLite/migration, UI/import/export có liên quan và tests. Không cho rằng
   chỉnh `data_model.json` sẽ tự cập nhật các lớp hoặc database.
3. `brand` là tên cột SQLite legacy đang được dùng cho trường “Nơi nhập”; không
   đổi tên hoặc xóa nếu chưa có migration tương thích dữ liệu.
4. Giá nhập/bán trong `InventoryItem` và SQLite hiện là `float`/`REAL`; giá tiền
   trong nghiệp vụ bán hàng dùng số nguyên VND. Không đổi kiểu lưu giá kho nếu
   chưa thiết kế migration dữ liệu rõ ràng.
5. Bán hàng và xác nhận nhập cần giữ cập nhật tồn cùng các bản ghi giao dịch/
   `stock_movements` trong cùng transaction. Kiểm tra từng luồng trước khi thay
   đổi; không giả định mọi thao tác sửa tồn hiện có đã tuân theo invariant này.
6. Import phiếu CSV mặc định dry-run; chỉ ghi khi có `--apply`. Import UI cần
   giữ bước review/xác nhận. Không bỏ qua dòng sai hoặc tự suy diễn dữ liệu bắt
   buộc.
7. Không đưa database, ảnh sản phẩm, secrets, credentials hoặc dữ liệu khách
   hàng vào Git. Không đưa thông tin nhạy cảm vào log hoặc tài liệu.

## Chạy và kiểm tra

Yêu cầu Python 3.11 trở lên; dependencies ở `requirements.txt`.
Giữ Streamlit ở `1.55.0`: các bản mới hơn hiện gặp lỗi hiển thị trên iOS.
Không nâng phiên bản này nếu chưa kiểm tra tương thích iOS.

Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app.py
```

Ubuntu / Raspberry Pi chạy Ubuntu:

```bash
sudo apt update
sudo apt install -y python3 python3-venv
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
streamlit run app.py
```

Đảm bảo `python3 --version` là 3.11 trở lên. Mặc định Streamlit chỉ truy cập
được trên chính máy đó; nếu cần truy cập qua mạng LAN, chỉ mở cổng/bind địa chỉ
mạng sau khi đã cấu hình firewall phù hợp. Không mở ứng dụng trực tiếp ra
Internet; xem `CLOUDFLARE_PUBLISH.md` nếu cần publish từ xa.

Chạy toàn bộ tests bằng `python -m pytest`. Khi sửa code, ưu tiên chạy file test
liên quan trước; chạy toàn bộ suite nếu thay đổi chạm nhiều luồng. Nếu môi
trường chưa có pytest, kiểm tra cấu hình môi trường hiện có trước khi cài thêm
dependencies vào dự án.

`scripts/start_streamlit.ps1` khởi động app trên `127.0.0.1:8501` và yêu cầu
virtual environment tại `.venv`. Database mặc định là
`data/inventory_cache.sqlite3`; có thể cấu hình qua `INVENTORY_SQLITE_PATH`
hoặc `sqlite_path` trong `.streamlit/secrets.toml`.

## Khi tiếp tục công việc

- Trước khi sửa, kiểm tra `git status` và diff. Worktree có thể chứa thay đổi
  chưa commit của người dùng hoặc agent trước; không ghi đè, hoàn tác hay gộp
  các thay đổi ngoài phạm vi.
- Đọc implementation và tests liên quan trước khi suy luận hành vi; các tài liệu
  thiết kế có thể mô tả cả phần đã triển khai lẫn kế hoạch tương lai.
- Giữ thay đổi nhỏ, theo style hiện có; cập nhật tests và tài liệu hiện có khi
  thay đổi ảnh hưởng hành vi, kiến trúc, dữ liệu, cài đặt hoặc vận hành. Không
  tạo tài liệu trùng lặp; phân biệt rõ chức năng đang chạy với kế hoạch. Refactor
  nội bộ không làm thay đổi những nội dung này không cần cập nhật tài liệu.
- Khi bàn giao, nêu file/luồng đã đổi, lệnh kiểm tra đã chạy và kết quả, cùng
  mọi việc còn dang dở hoặc giả định chưa xác minh.
