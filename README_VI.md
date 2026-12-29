# Product Scout: TikTok VN / Douyin → 1688 → Thị trường VN → Google Sheets

Công cụ này giúp trả lời 4 câu hỏi cho từng mẫu sản phẩm: **có đáng bỏ tiền ra test không, vì sao, nhập ở đâu, và được chi tối đa bao nhiêu tiền quảng cáo cho mỗi đơn trước khi hòa vốn (CPA hòa vốn)**.

Quy trình gồm 4 bước:
1. **Video**: lấy số liệu video TikTok VN và Douyin, tính tỷ lệ tương tác và lượt xem trung bình mỗi ngày, tách bình luận có ý định mua (hỏi giá, hỏi nơi mua, hỏi màu/size) khỏi bình luận xã giao, rồi gộp các video nói về cùng một mẫu.
2. **1688**: đối chiếu từng đặc điểm với sản phẩm trong video và gắn một trong 3 nhãn *Đã xác minh đúng mẫu*, *Cần xác minh* hoặc *Mẫu tương tự*. Giá được lấy theo **đúng biến thể và bậc số lượng đặt**.
3. **Thị trường VN**: tham chiếu listing trên Shopee và TikTok Shop, tính giá vốn về kho, lãi trước quảng cáo, CPA hòa vốn và lãi sau quảng cáo theo 3 kịch bản, chấm điểm trên thang 100 rồi gắn trạng thái.
4. **Google Sheets**: ghi ra 6 tab. Mỗi bản ghi có ID cố định nên chạy lại chỉ cập nhật dòng cũ, không sinh dòng trùng và không đụng đến các cột bạn nhập tay.

## 0. Dùng như ứng dụng Windows (.exe)

**Tạo file .exe (chỉ cần làm một lần), chọn một trong hai cách:**
- **Cách A – trên máy bạn:** bấm đúp `build_exe.bat`. Nếu máy chưa có Python 3.11 trở lên, script sẽ thử cài bằng winget. Sau khoảng 3–5 phút, file `MKT-TALLC.exe` xuất hiện ngay trong thư mục.
- **Cách B – không cần cài gì:** đẩy thư mục này lên một repo GitHub (để chế độ riêng tư), vào tab **Actions**, chọn **Build MKT-TALLC.exe**, bấm **Run workflow**, rồi tải `MKT-TALLC.exe` ở mục **Releases**.

**Dùng hằng ngày:**
1. Bấm đúp `MKT-TALLC.exe`. Một cửa sổ đen hiện ra (đóng cửa sổ này là thoát app) và trình duyệt tự mở giao diện.
2. Lần đầu, vào tab **Cài đặt** và nhập các thông tin sau, rồi bấm **Lưu cài đặt**:
   - **Apify token**: dùng để tự tìm video, nguồn 1688 và listing Shopee.
   - **Gemini API key (miễn phí)**: dùng để AI tách đúng từng mẫu sản phẩm. Lấy tại https://aistudio.google.com/apikey. Nếu muốn dùng Claude (trả phí) thì nhập khóa Claude thay thế.
   - **Link Google Sheets** và **file service account .json** (cách lấy ở mục 3).
3. Từ các lần sau, bạn chỉ cần **điền từ khóa** rồi bấm **Chạy phân tích**.
4. Ô **"Loại bỏ sản phẩm đã tìm thấy ở lần trước"** được bật sẵn. Sản phẩm đã gặp ở các lần trước sẽ bị loại trước khi tìm 1688 và Shopee, nên không tốn phí cho chúng. Dòng cũ của sản phẩm đó trên Google Sheets (kèm ghi chú của bạn) được giữ nguyên.

Cài đặt, lịch sử và file kết quả được lưu ở `%APPDATA%\ProductScout` (giữ tên thư mục cũ để không mất dữ liệu). Nút **Mở thư mục dữ liệu** trong tab Cài đặt mở thẳng thư mục này.

### Sản phẩm chưa có link 1688
Mỗi lần chạy, app chỉ tìm nguồn 1688 cho một số sản phẩm có tín hiệu tốt nhất: 5 sản phẩm khi bật chế độ tiết kiệm, 10 khi tắt. Bạn đổi con số này ở **Tùy chọn khác → Số sản phẩm được tìm nguồn 1688 mỗi lần**.
- Sản phẩm chưa được tìm nguồn **không bị coi là đã tìm xong**. Lần chạy sau, nếu sản phẩm đó xuất hiện lại, app sẽ tiếp tục tìm nguồn cho nó.
- Nút **"Tìm nguồn 1688 cho sản phẩm còn thiếu link"** đọc các sản phẩm đang thiếu link trên bảng tính rồi tìm 1688 và Shopee cho chúng. App **không tìm lại video**, nên chỉ tốn phí cho phần tìm nguồn. Mỗi lần bấm vẫn theo giới hạn số sản phẩm ở trên; bấm nhiều lần cho đến khi hết sản phẩm thiếu link.

### Tab TỔNG HỢP (bảng chung, nằm đầu file)
Mỗi lần ai đó chạy, mỗi sản phẩm được xử lý sẽ có thêm **một dòng**. Dòng mới nhất ở trên cùng và các dòng cũ được giữ nguyên, nên tab này cho thấy cả nhóm đã tìm được gì qua từng ngày. Các cột gồm:
- Ngày, Người chạy, Tên sản phẩm;
- Link sản phẩm (nguồn 1688 khớp nhất), Giá nhập 1688 (¥, đúng biến thể và số lượng đặt), Giá bán dự kiến (₫);
- Link video TikTok và Link video Douyin (với mỗi nền tảng, lấy video có tín hiệu tốt nhất của mẫu đó), kèm lượt xem của từng video. Nền tảng nào không có video cho mẫu đó thì để trống;
- Điểm đánh giá (thang 100), Trạng thái, ID sản phẩm (để tra chi tiết ở các tab khác);
- Ghi chú (nhập tay, app không ghi đè).

Sản phẩm bị loại vì trùng với lần trước sẽ không tạo dòng mới.

### Điều kiện sản phẩm (chiều ngang, giá nhập, số ngăn, chất liệu) và ngày đăng video
**Ngày đăng video (từ ngày – đến ngày):** chỉ tính những video đăng trong khoảng này (mặc định là 30 ngày gần nhất; có nút chọn nhanh 7, 30 hoặc 90 ngày). Video ngoài khoảng vẫn được lưu ở tab VIDEO, nhưng ghi "đăng … trước/sau …" và không được tính là đạt ngưỡng.

Khung **Điều kiện sản phẩm** trên tab Tìm sản phẩm cho phép đặt khoảng "từ – đến" cho ba thông số. Ô nào để trống thì không giới hạn. App nhớ lần đặt gần nhất.
- **Chiều ngang túi (cm):** app đọc từ "kích thước" (dạng ngang x cao x rộng, ví dụ 25x14x7cm thì chiều ngang là 25), hoặc từ tiêu đề 1688 (ví dụ 长25cm, 25*14*7).
- **Giá nhập 1688 (mỗi chiếc):** dùng giá của **đúng biến thể và đúng bậc số lượng đặt**. Có thể nhập theo ¥ hoặc ₫; nếu nhập ₫, app quy đổi theo tỷ giá trong cấu hình.
- **Chất liệu:** nhập các chất liệu muốn lấy, cách nhau bằng dấu phẩy (ví dụ "canvas, da PU"). App so với chất liệu của sản phẩm trong video và trên 1688, hiểu cả tên tiếng Trung (帆布 = canvas, PU皮 = da PU, 尼龙 = nylon, 牛津布 = oxford…). Nhập "vải" hoặc "da" nghĩa là chấp nhận mọi loại vải hoặc mọi loại da.
- **Số ngăn:** app cộng các ngăn được mô tả. Ví dụ "1 ngăn chính + 1 ngăn khóa kéo trong" tính là 2 ngăn; tiêu đề 1688 ghi "3个隔层" tính là 3 ngăn.

**Cách app xử lý kết quả kiểm tra:**
- Mỗi nguồn 1688 được chấm **Đạt / Không đạt / Chưa rõ**, ghi ở cột "Điều kiện" của tab NGUỒN 1688. Nguồn **Không đạt** không bao giờ được chọn làm nguồn nhập.
- Nếu chính sản phẩm trong video đã không đạt (ví dụ ngang 30 cm trong khi giới hạn tối đa là 26 cm), sản phẩm bị **Tạm bỏ** và app không tìm 1688 cho nó, nên không tốn phí.
- Nếu mọi nguồn 1688 đúng biến thể đều không đạt, sản phẩm cũng bị Tạm bỏ, kèm lý do cụ thể.
- Nếu một điều kiện **Chưa rõ** (tiêu đề không ghi kích thước hoặc số ngăn), nguồn vẫn được giữ. Phần "Cần kiểm tra trước khi nhập" sẽ ghi rõ cần hỏi nhà cung cấp thông số nào.

### Dùng chung cho nhiều nhân viên (một Google Sheets chung)
1. **Người quản lý** cấu hình đủ Apify, Gemini và Google Sheets trên máy mình, chạy thử một lần, rồi vào **Cài đặt → Xuất cấu hình**. App tạo file `cau_hinh_MKT-TALLC.json`.
2. Gửi file .exe và file cấu hình cho từng nhân viên **qua kênh riêng tư**. File cấu hình chứa toàn bộ khóa, nên không đăng vào nhóm chat chung.
3. **Nhân viên** mở MKT-TALLC, nhập **tên của mình** ở hộp hiện ra lần đầu, rồi vào **Cài đặt → Nhập cấu hình** và chọn file. Từ đó chỉ cần điền từ khóa và chạy.
4. Kết quả của mọi người đổ về cùng một file Sheets:
   - Cột **Người tìm** ghi người tìm ra đầu tiên và không bị ghi đè.
   - Cột **Người đã gặp** (ở tab Sản phẩm đề xuất) liệt kê mọi người đã gặp sản phẩm đó.
   - Tab NHẬT KÝ có cột **Người chạy**.
5. **Lịch sử chung:** lịch sử sản phẩm được lưu ở các tab ẩn `_LICH_SU_SP` và `_LICH_SU_VIDEO` trong file Sheets. Sản phẩm một người đã tìm thì người khác không bị trùng, và app ghi rõ "đã được X tìm ngày …". Đừng xóa hay sửa các tab ẩn này.
6. **Hai người chạy cùng lúc:** tab ẩn `_KHOA` bắt người đến sau chờ người trước ghi xong, thường chỉ vài giây đến 1 phút, để không ai ghi đè mất dữ liệu của nhau.

**Chi phí khi dùng chung:** cả nhóm dùng chung 5 USD miễn phí mỗi tháng của Apify và chung giới hạn miễn phí của một khóa Gemini.
- **Apify:** 5 người chạy đều đặn thì 5 USD sẽ hết nhanh. Nên nâng lên gói trả phí, hoặc mỗi người dùng tài khoản Apify riêng: sau khi nhập cấu hình, dán token của mình vào ô Apify.
- **Gemini:** giới hạn tính theo từng project Google, nên mỗi người có thể tự tạo khóa Gemini miễn phí riêng và dán vào ô Gemini.

### Tab "Tìm video" (xem video ngay trong app)
Tab đầu tiên của app hoạt động giống phần Search Video của các app nghiên cứu video:
1. **Tìm:** nhập từ khóa tiếng Việt, chọn nền tảng (TikTok VN, Douyin), khoảng thời gian đăng (7, 30 hoặc 90 ngày) và số video, rồi bấm **Tìm**. Douyin được tìm bằng từ khóa tiếng Trung do app tự dịch; bản dịch hiện ngay bên cạnh.
2. **Xem kết quả:** video hiện thành lưới thẻ. Mỗi thẻ có ảnh bìa, thời lượng, nhãn nền tảng, nhãn **🔥 Tăng nhanh** (view/ngày thuộc nhóm cao nhất), View, View/ngày, ngày đăng, tỉ lệ Like và số **bình luận hỏi mua**. Bấm vào ảnh để mở video gốc.
3. **Lọc và sắp xếp:** sắp theo View nhiều nhất, View/ngày, Mới nhất hoặc Nhiều người hỏi mua; lọc View tối thiểu (≥10k, ≥100k, ≥1tr) và nền tảng. Tick **"Ẩn video đã phân tích"** để ẩn những video mà bạn hoặc đồng nghiệp đã phân tích. Thẻ của video đã phân tích ghi rõ tên sản phẩm và người tìm.
4. **Chọn video:** tick từng video, tick ô đầu bảng để chọn tất cả, hoặc dùng **"Chọn video đầu"** để chọn N video đầu theo cách đang sắp xếp. Sau đó bấm **"Phân tích sản phẩm từ video đã chọn"**. App lấy đúng các video đó (không tìm lại video), nhận diện sản phẩm, tìm 1688 và Shopee cho từng sản phẩm, chấm điểm rồi ghi vào Google Sheets. Tiến độ hiện ở tab Tìm sản phẩm.

**Tốc độ:** TikTok và Douyin được tìm **cùng lúc**, bình luận được tải song song. Ô tiến độ cho biết từng nền tảng đã chạy bao lâu và đã lấy được bao nhiêu kết quả; nút **Dừng** huỷ luôn lượt chạy trên Apify để không tốn thêm tín dụng. Mỗi lượt thường mất 1–5 phút, tùy Apify. App chờ tối đa 15 phút, quá thời gian thì tự dừng và báo lỗi, **không tự chạy lại**. Từ khóa ngắn, đúng tên loại sản phẩm sẽ ra kết quả nhanh và nhiều hơn.

Mỗi lần bấm Tìm đều dùng tín dụng Apify. Kết quả lần tìm gần nhất được lưu lại, nên mở lại app vẫn thấy mà không tốn thêm phí. Điều kiện sản phẩm và chế độ xuất kết quả lấy theo những gì bạn đã đặt ở tab Tìm sản phẩm.

### Tab "Facebook": đăng video lên Page kèm link nhắn tin
App dùng **API chính thức của Facebook (Graph API)**, không đăng nhập Facebook trong trình duyệt ẩn, nên không bị checkpoint vì "đăng nhập lạ".

**1. Tài khoản Facebook** (làm một lần):
- Tạo một app tại developers.facebook.com, lấy **App ID** và **App Secret**.
- Vào Graph API Explorer, lấy **User access token** có đủ 3 quyền `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`.
- Dán cả ba vào app. App tự đổi sang token dài hạn rồi **quét toàn bộ Page** tài khoản đó quản lý; Page nào tài khoản không có quyền đăng sẽ được đánh dấu. Hướng dẫn chi tiết có ngay trong tab.
- Token được mã hóa bằng tài khoản Windows của bạn.

**2. Page & thư mục:** với mỗi Page, bạn cài đặt:
- **Thư mục video nguồn** (mọi định dạng video: mp4, mov/MOV, m4v, avi, mkv, wmv, webm, 3gp, mpeg, ts…; có thể lấy cả thư mục con);
- **giờ tự đăng mỗi ngày** (ví dụ `09:00, 20:30`) và **số video mỗi lần**;
- khi tự đăng: **chờ duyệt** hoặc **đăng luôn**;
- **giọng văn cho AI**, **dòng thêm cuối bài**, **hashtag cố định**.

Bạn phải tick ô xác nhận **có quyền đăng các video trong thư mục**; nếu chưa tick, app không lấy video từ thư mục đó.

**3. Tạo bài:** app lấy video **chưa đăng** (cũ nhất trước) và đưa lên **Gemini xem video** (gói miễn phí). Gemini viết bài gồm câu mở đầu, các lợi ích, lời kêu gọi nhắn tin và hashtag, và chỉ viết những gì thấy hoặc nghe trong video, không bịa giá hay khuyến mãi. Cuối bài app tự thêm **"📩 Nhắn tin cho shop: m.me/…"**, bấm vào là mở Messenger của Page.

**4. Hàng chờ đăng:** bạn sửa tiêu đề và nội dung, rồi bấm **Duyệt**, **Đăng ngay**, **AI viết lại** hoặc **Xóa**. Nút **"Đăng tất cả bài đã duyệt"** đăng lần lượt, mỗi bài cách nhau khoảng 20 giây.

**5. Chống trùng:** app nhận ra video theo nội dung file, **đổi tên file vẫn nhận ra**, nên một video không bị đăng hai lần lên cùng một Page. Mặc định app cũng **không đăng trùng một video lên nhiều Page**; bạn tắt được tùy chọn này.

**6. Ghi nhận:** mỗi lần đăng thêm một dòng vào tab **ĐĂNG BÀI** của Google Sheets chung: thời điểm, người đăng, Page, file, link bài, nội dung, trạng thái và lỗi nếu có.

**Lưu ý:**
- **Lịch tự đăng chỉ chạy khi MKT-TALLC đang mở.**
- **Nút "Gửi tin nhắn":** API chính thức không gắn được nút này lên bài đăng thường, nên app dùng link m.me trong nội dung. Muốn có nút "Gửi tin nhắn" thật thì phải chạy video đó thành quảng cáo Click-to-Messenger (tốn tiền quảng cáo).
- **Bản quyền:** đăng lại video của người khác khi chưa được phép có thể bị Facebook gỡ bài, hạn chế kiếm tiền hoặc hạn chế Page.

### Tải video TikTok / Douyin không logo (menu Video & sản phẩm)

* **Tải TikTok** (qua snaptik.vn) và **Tải Douyin** (qua fdown.vn) là 2 mục riêng. Dán một hoặc nhiều link (dán cả câu "chia sẻ" của app cũng được) → **Tải xuống**: app tự mở trang bằng Google Chrome chạy ẩn, dán link, bấm tải, lấy bản MP4 **không logo** và lưu vào thư mục đã chọn (mặc định `Videos\MKT-TALLC\TikTok` / `Douyin`, hoặc chọn thẳng thư mục của một Page).
* Lưu kèm file `.txt` cùng tên chứa mô tả gốc → khi đăng chọn "Giữ tiêu đề + hashtag gốc".
* Video đã tải sẽ không tải lại (trừ khi tick "Tải lại"). Ở **Tìm video** có nút **⬇ Tải video đã chọn** đưa thẳng các video đã tick vào danh sách tải.
* Lỗi (link riêng tư, trang tải đổi giao diện…) hiện ngay trong danh sách kèm ảnh chụp trong `browser_logs`; tick "Hiện cửa sổ Chrome khi tải" để xem trực tiếp.

### Trình quản lý quảng cáo (menu Quảng cáo)

* **Kết nối:** dùng phiên đăng nhập Facebook trong Acc FB (Chrome riêng của app) để đọc Trình quản lý quảng cáo – không cần nhập gì thêm. Mã truy cập chỉ giữ trong bộ nhớ khi app đang mở.
* **Chiến dịch / Nhóm quảng cáo / Quảng cáo:** chọn tài khoản QC và khoảng thời gian (Hôm nay, Hôm qua, 7 ngày, 30 ngày, Tháng này, Toàn bộ) → ô tổng (chi tiêu, tin nhắn, giá mỗi tin nhắn, hiển thị, CPM, đơn) và bảng chi tiết. **Bật/tắt** bằng công tắc, **sửa ngân sách ngày** ngay trong bảng (Enter để lưu, có hỏi xác nhận). **Xuất Google Sheets** → tab **QUẢNG CÁO**.
* **Tạo QC từ video:** chọn Page → tải video đã đăng → chọn video → tên, ngân sách/ngày, tuổi, giới tính → tạo chiến dịch **tin nhắn Messenger** (Tương tác → tối ưu cuộc trò chuyện) dùng đúng bài đã đăng. Mặc định tạo ở trạng thái **tạm dừng** để kiểm tra rồi bật.
* **Cảnh báo:** chọn tài khoản theo dõi, ngưỡng giá mỗi tin nhắn, số tiền tiêu mà chưa có tin nhắn, tổng chi tiêu/ngày; kiểm tra mỗi N phút khi app mở; tùy chọn **tự tắt** quảng cáo vượt ngưỡng.

### Bỏ Page đang bật kiếm tiền

* Quản lý Page → **💰 Kiểm tra Page bật kiếm tiền**: Page có thu nhập nội dung trong 90 ngày được gắn nhãn 💰. Có thể **đánh dấu tay** (thao tác hàng loạt → Đánh dấu bật kiếm tiền).
* Mặc định (Post bài → Giới hạn đăng bài → "Bỏ Page đang bật kiếm tiền khỏi đăng bài"): Page 💰 không hiện ở Tạo bài đăng, lịch giờ cố định và Agent bỏ qua.
* **Nhóm trang** có mục riêng ở menu trái; ở Danh sách trang có nút **＋ Tạo nhóm** (tạo và thêm luôn các Page đang tick).

### Lấy video theo thư mục ngày

* Post bài → Tạo bài đăng → tick **📅 Lấy video theo thư mục ngày**, chọn **thư mục tổng** (vd `D:\ADS\MY DATA\OUTPUT\video chăm page\Video`) → Lưu.
* Mỗi ngày app tự tìm thư mục con có tên là **ngày hôm nay** (`09-12-2026`, `9-12-2026`, `09.12.2026`, `09_12_26` đều nhận) và lấy video trong đó; ngày chưa có thư mục thì báo đỏ, không đăng nhầm video ngày khác.
* Trong thư mục ngày: có thư mục con **trùng tên Page** thì Page đó lấy video trong thư mục con; còn lại các Page **dùng chung** video nằm ngay trong thư mục ngày, mỗi video chỉ lên 1 Page (khi bật "không đăng trùng"), cũ nhất trước.
* Tick "Tôi xác nhận có quyền đăng…" một lần cho thư mục ngày thay vì xác nhận từng Page. Áp dụng cho Đăng ngay, lịch giờ cố định và Agent.

### Lịch theo ngày (Post bài → Lịch theo ngày)

* Mỗi ngày lấy **tất cả video** trong thư mục ngày-tháng-năm; **ChatGPT viết mô tả theo cấu trúc AIDA** (Thu hút → Thích thú → Khao khát → Hành động) cho từng video – mỗi video chỉ gọi ChatGPT 1 lần dù đăng lên bao nhiêu Page; xem và sửa mô tả trước khi đăng.
* Đặt khung giờ (mặc định 08:00, 11:00, 14:00, 17:00, 20:00): video 1 → giờ 1, video 2 → giờ 2…; đến giờ, video đó được đăng lên **tất cả Page đã chọn** (Tất cả Page hoặc theo nhóm) – đăng trùng giữa các Page, không đăng lại cùng Page.
* Ô ước tính cho biết số bài/ngày và thời gian đăng (~1,5 phút/bài bằng trình duyệt). Máy phải mở app trong suốt thời gian đăng.

### Mô tả bài: ChatGPT xem video và viết kịch bản mô tả

* Chọn **Mô tả → ChatGPT xem video và viết kịch bản mô tả** (ở Tạo bài đăng hoặc cài đặt từng Page). Cần khóa OpenAI trong Cài đặt.
* App mở video bằng Google Chrome chạy ẩn và chụp 8 khung hình rải đều, gửi âm thanh cho OpenAI chép lời, đọc thêm mô tả gốc (file .txt khi tải bằng Tải TikTok/Douyin) → ChatGPT viết: câu mở đầu → vấn đề/nhu cầu → 3–5 lợi ích nhìn thấy trong video → kêu gọi nhắn tin, kèm hashtag và **kịch bản theo cảnh** (xem ở Duyệt nội dung). Không bịa giá/khuyến mãi.
* Không có khóa OpenAI thì app dùng Gemini (nếu có), không có khóa nào thì dùng nội dung mẫu và bắt buộc duyệt.

### Chỉ dùng Google Chrome

* Bấm đúp **MKT-TALLC.exe** → giao diện mở trong **cửa sổ ứng dụng của Google Chrome** (không thanh địa chỉ, không tab), dùng hồ sơ Chrome riêng của MKT-TALLC nên không lẫn với Chrome bạn đang dùng. Biểu tượng ở khay: đóng cửa sổ thì app vẫn chạy nền; bấm biểu tượng để mở lại; chuột phải → Thoát hẳn.
* Đăng nhập Facebook và đăng Reels cũng chỉ dùng **Google Chrome** (mỗi tài khoản một hồ sơ Chrome riêng).
* Mở giao diện bằng trình duyệt khác (Edge, Cốc Cốc, Firefox…) sẽ hiện thông báo yêu cầu dùng Chrome. Máy chưa cài Chrome → app báo và mở trang tải Chrome.

### Giao diện giống ReelHub: Acc FB, Quản lý Page, Nhân sự, Post bài (Tạo Reels), Tiến trình

Menu tối bên trái, chia nhóm Quản lý / Đăng bài / Video & sản phẩm / Tự động.

* **Acc FB → ＋ Thêm tài khoản Facebook:** app mở cửa sổ Google Chrome riêng, **bạn tự đăng nhập** (kể cả mã 2FA). App nhận ra khi đăng nhập xong, đọc **toàn bộ** Page tài khoản quản lý – Page cá nhân và Page trong mọi doanh nghiệp (Business portfolio) – qua phiên đăng nhập Meta Business Suite; dòng "Lần quét gần nhất" dưới tên tài khoản cho biết số Page cá nhân/doanh nghiệp đọc được và đặt các Page đó đăng **Reels bằng trình duyệt**. Mỗi tài khoản có hồ sơ trình duyệt riêng trong thư mục dữ liệu; mật khẩu không đi qua app. Nút **Hiện trình duyệt** để tự xử lý checkpoint, **Đăng nhập lại** khi bị đăng xuất. Kết nối API chính thức vẫn còn (mục tùy chọn) cho Page muốn đăng video thường.
* **Quản lý Page:** bảng mọi Page (lọc theo tên, nhóm, người quản lý); tick nhiều Page rồi **thao tác hàng loạt**: gán nhóm, người post, chủ sở hữu, cầm payout, cách đăng, nguồn mô tả, bật/tắt, xác nhận quyền; **📁 Tạo thư mục theo tên Page** (mỗi Page một thư mục `<thư mục gốc>\<Tên Page>`). Tab **Thư mục & lịch** giữ cài đặt chi tiết từng Page. Tab **Nhóm trang**: tạo/đổi tên/xóa nhóm, xem Page trong nhóm, tìm và tick nhiều Page để thêm vào nhóm (lọc "Chỉ Page chưa có nhóm"); ở Post bài bấm tên nhóm để chọn đăng cả nhóm. Page thuộc doanh nghiệp hiện "Được · qua DN <tên doanh nghiệp>" (quyền đăng đến từ vai trò trong doanh nghiệp).
* **Nhân sự:** mỗi Page có 3 vai – chủ sở hữu, cầm payout, người post. Tab **KPI** đếm số bài đăng thành công hôm nay / tháng này theo người post.
* **Post bài → Tạo bài đăng:** chọn **Loại bài** – **Reels** hoặc **video dạng bài viết** (mặc định theo cài đặt từng Page, đổi hàng loạt ở Quản lý Page → Loại bài); chọn nhiều Page (lọc nhóm/người, "Chỉ Page có video mới"), số video mỗi Page, mô tả = **giữ tiêu đề + hashtag gốc** (lấy từ file `.txt` cùng tên nếu có, không thì từ tên file) hoặc AI Gemini viết → **Đăng ngay** hoặc **Chỉ tạo hàng chờ** để duyệt trước. **Lịch đăng**: lọc theo trạng thái/nhóm/cách đăng/ngày, **Xuất CSV**. **Giới hạn đăng bài**: tối đa bài/Page/ngày (mặc định 5, bài vượt mức để sang ngày sau), giãn cách giây giữa 2 lần đăng, chuyển video đã đăng vào Thùng rác, hiện/ẩn cửa sổ trình duyệt khi đăng, bật/tắt dòng link nhắn tin.
* **Tiến trình:** đợt đăng hôm nay (đã đăng / lỗi / đang chờ), bài đang đăng, hàng chờ, vừa xong; tab **Hoạt động** ghi mọi sự kiện. Lỗi khi đăng bằng trình duyệt có **ảnh chụp màn hình** trong thư mục dữ liệu `browser_logs` để biết Facebook đang hiện gì.

Đăng bằng trình duyệt dựa vào giao diện Facebook nên có thể hỏng khi Facebook đổi giao diện, và tự động hóa trình duyệt có rủi ro tài khoản bị checkpoint – nên dùng giới hạn bài/ngày và giãn cách hợp lý.

### Tab "Agent": 2 trợ lý ChatGPT tự động hoàn toàn

| Agent | Tự làm gì |
|---|---|
| **Agent Đăng video** | Mỗi X phút (trong khung giờ hoạt động): kiểm tra các Page → lấy video mới trong thư mục nguồn → Gemini xem video viết bài → ChatGPT đọc lại, sửa nếu cần → duyệt → đăng. Đăng lại bài lỗi tạm thời, cảnh báo token sắp hết hạn, thư mục sắp hết video. Xem được thư mục trên máy để gắn thư mục cho Page. |
| **Agent Tìm kiếm** | Đến giờ chạy mỗi ngày: đọc lịch sử chung để tránh trùng → tự chọn từ khóa mới theo ngách của shop → tìm video TikTok/Douyin → 1688 → Shopee → chấm điểm → ghi Google Sheets → bổ sung link 1688 còn thiếu → báo cáo sản phẩm "Ưu tiên test". |

* **Khóa:** Cài đặt → "OpenAI (ChatGPT) API key" (tạo tại platform.openai.com/api-keys, nạp tiền ở mục Billing). Gói ChatGPT Plus/Pro **không** dùng được cho API. Khóa được đưa vào file Xuất cấu hình để nhân viên dùng chung.
* **Ra lệnh bằng chat** tiếng Việt, ví dụ "Gắn thư mục D:\Video\Tui cho Page Túi Xinh", "Tìm sản phẩm ví nữ cầm tay". Dặn "hãy nhớ …" để agent lưu quy tắc lâu dài (xem/xóa ở mục Ghi nhớ).
* **Giới hạn nằm trong code, AI không vượt được:** số bài/Page/ngày, giãn cách giữa 2 bài, khung giờ, chỉ đăng thư mục đã được **người** tick xác nhận quyền (đổi thư mục là phải tick lại), không xóa file; số lượt tìm/ngày, số từ khóa và sản phẩm mỗi lượt (bảo vệ tín dụng Apify).
* Mỗi chu kỳ/lần chat có thao tác được ghi vào tab **AGENT** trên Google Sheets chung (có tên người dùng).
* Agent chỉ chạy khi MKT-TALLC đang mở. Chi phí ChatGPT với mẫu gpt-5.4-mini thường vài trăm đến vài nghìn đồng mỗi chu kỳ.

### Cách tool tự tìm
1. **Video:** tìm theo từ khóa tiếng Việt trên TikTok VN (kèm bình luận) và theo từ khóa tiếng Trung tự sinh trên Douyin, thông qua các actor của Apify.
2. **Nhận diện sản phẩm:** AI (Gemini miễn phí hoặc Claude) đọc caption và hashtag, rồi ghi lại tên mẫu, đặc điểm, từ khóa tìm 1688 và từ khóa tìm Shopee. Các video cùng một mẫu được gộp lại. Nếu chưa có khóa AI, video được gom theo từ khóa và ghi rõ "chưa nhận diện mẫu".
3. **Lọc trùng với lịch sử:** dựa trên các tiêu chí theo thứ tự: trùng ID, trùng video, trùng mã mẫu, đặc điểm giống từ 60% trở lên, hoặc tên gần trùng.
4. **Tìm nguồn và thị trường:** với tối đa 10 sản phẩm có tín hiệu tốt nhất (đổi trong `config.toml`, mục `[auto]`), tool tìm 1688 theo từ khóa tiếng Trung và Shopee VN theo từ khóa tiếng Việt. AI đọc tiêu đề 1688 để đối chiếu đặc điểm, và loại các listing Shopee không liên quan.
5. **Chấm điểm và ghi Google Sheets:** giống chế độ CSV.

**Giới hạn cần biết:**
- Nguồn 1688 tìm tự động chỉ có tiêu đề và bậc giá, không có chi tiết SKU, nên nhãn nguồn thường là **"Cần xác minh"**. Đây là chủ ý: tool không tự khẳng định đúng mẫu khi chưa có bằng chứng. Danh sách vẫn được xếp theo điểm, để bạn biết nên xin ảnh hoặc đặt mẫu sản phẩm nào trước.
- TikTok Shop VN chưa có trong phần tự tìm. Bạn vẫn có thể nhập listing TikTok Shop qua CSV.
- Các actor Apify do bên thứ ba viết và có thể đổi tên trường. Nếu một nguồn báo lỗi, xem tab NHẬT KÝ, rồi đổi `actor` hoặc `input` trong `config.toml`. Bạn tự chịu trách nhiệm tuân thủ điều khoản của nền tảng và của actor.
- **Không quét bình luận theo mặc định:** Apify tính mỗi bình luận như một kết quả, nên 10 bình luận cho mỗi video làm tốn gấp khoảng 11 lần. Muốn đếm bình luận hỏi mua thì tick ô "Lấy bình luận hỏi mua". Khi không quét bình luận, điểm nhu cầu dựa vào lượt bán trên sàn và lượt xem.
- **Chế độ tiết kiệm** (bật sẵn): 15 video/từ khóa, chỉ tìm nguồn cho 5 sản phẩm tốt nhất, để vừa 5 USD miễn phí mỗi tháng của Apify. Gemini gói miễn phí có giới hạn lượt gọi mỗi phút và mỗi ngày; app tự giãn cách và chờ khi chạm giới hạn.
- **Chi phí** tính theo bảng giá Apify (và Anthropic nếu dùng Claude). Với mặc định 30 video mỗi từ khóa và 10 sản phẩm mỗi lần chạy, mỗi từ khóa tốn khoảng vài chục cent đến khoảng 1 USD, tùy actor. Nên chạy thử 1 từ khóa trước để xem mức phí thực tế trên Apify Console.

---

## 1. Cài đặt (một lần)

Cần Python 3.11 trở lên.

```bash
cd product-scout
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
copy config.example.toml config.toml      # macOS/Linux: cp config.example.toml config.toml
copy .env.example .env                    # macOS/Linux: cp .env.example .env
```

## 2. Chạy thử ngay bằng "Dữ liệu minh họa" (không cần tài khoản nào)

```bash
python run.py --mode sample --sink xlsx
```
Kết quả được ghi ra `output/ket_qua.xlsx`. File có 6 tab giống hệt bản Google Sheets, tab **SẢN PHẨM ĐỀ XUẤT** nằm đầu tiên.
Toàn bộ link, số liệu và nhà cung cấp trong `sample_data/` đều là **giả lập**, cột "Nhãn dữ liệu" của mọi dòng đều ghi "Dữ liệu minh họa".

Để mở giao diện, chạy `python run.py --web` (hoặc bấm đúp `chay_giao_dien.bat` trên Windows), rồi vào http://127.0.0.1:8765.
Trên giao diện, bạn chọn từ khóa, ngành hàng, khoảng thời gian, nền tảng và nơi xuất kết quả, sau đó bấm **Chạy phân tích**. Giao diện hiển thị thanh tiến độ, bảng kết quả và danh sách nguồn đang lỗi hoặc bị bỏ qua.

## 3. Cấp quyền ghi Google Sheets

1. Vào https://console.cloud.google.com, tạo một Project mới (hoặc dùng Project có sẵn).
2. Vào **APIs & Services → Library** và bật **Google Sheets API**. Nếu muốn công cụ tự tạo file mới, bật thêm **Google Drive API**.
3. Vào **APIs & Services → Credentials → Create credentials → Service account**. Đặt tên rồi bấm Done.
4. Mở service account vừa tạo, chọn **Keys → Add key → JSON**. Lưu file tải về vào `secrets/service_account.json`.
5. Tạo một Google Sheets trống, bấm **Chia sẻ** và thêm email của service account (dạng `ten@project.iam.gserviceaccount.com`) với quyền **Người chỉnh sửa**.
6. Lấy ID trong link `https://docs.google.com/spreadsheets/d/<ID>/edit` rồi điền vào `.env`:
   ```
   GOOGLE_SERVICE_ACCOUNT_FILE=secrets/service_account.json
   GOOGLE_SHEET_ID=<ID>
   ```
7. Chạy:
   ```bash
   python run.py --mode sample --sink google
   ```
   Lệnh này kiểm tra quyền ghi bằng dữ liệu minh họa. Khi chạy thật, đặt `mode = "live"` (xem mục 5).

> Mọi thông tin xác thực đều nằm trong `.env` và thư mục `secrets/`. Cả hai đã có trong `.gitignore`.

## 4. Phần nào tự động, phần nào cần tài khoản, phần nào nhập tay

| Nền tảng | Tự động được ngay | Cần tài khoản/API | Chế độ nhập thay thế (đã chạy được) |
|---|---|---|---|
| **TikTok VN – video** | Chưa | API chính thức duy nhất có tìm kiếm video là **TikTok Research API**. API này chỉ cấp cho nhà nghiên cứu phi lợi nhuận ở Mỹ, châu Âu, Canada và Brazil, nên **doanh nghiệp bán hàng tại VN gần như không đủ điều kiện**. Mã kết nối đã có sẵn và tự chạy nếu `.env` có `TIKTOK_CLIENT_KEY/SECRET`. Cách thực tế hơn là mua dữ liệu từ nhà cung cấp được cấp phép, xuất CSV rồi đưa vào `videos.csv` | `input/videos.csv` (dán link và số liệu, hoặc file xuất từ nhà cung cấp dữ liệu) |
| **TikTok VN – bình luận** | Chưa | Như trên (endpoint bình luận của Research API) | `input/comments.csv` |
| **Douyin** | Không | Douyin không có API tìm kiếm công khai cho bên thứ ba | `input/videos.csv` + `comments.csv` |
| **Nhận diện sản phẩm trong video** | Một phần: tự gộp video theo mã mẫu hoặc độ giống đặc điểm | Có thể gắn thêm mô hình thị giác sau | Ghi đặc điểm vào cột `features` (hoặc `video_products.csv` đối với video lấy từ API) |
| **1688** (từ khóa, tìm bằng ảnh) | Chưa | 1688 Open Platform hoặc nhà cung cấp dữ liệu được cấp phép | `input/nguon_1688.csv` |
| **Shopee VN** | Không: Open Platform chỉ cho phép đọc dữ liệu shop của chính bạn | Nhà cung cấp dữ liệu được cấp phép | `input/thi_truong_vn.csv` |
| **TikTok Shop VN** | Không: Partner API chỉ dùng cho shop của bạn | Như trên | `input/thi_truong_vn.csv` |
| **Đối chiếu, chi phí, CPA, chấm điểm, Google Sheets, nhật ký** | **Có** | Chỉ cần Google service account | – |

Khi chưa có API, bạn dán link kèm số liệu vào các file CSV trong thư mục `input/` (đã có sẵn dòng tiêu đề). Từ đó trở đi, toàn bộ phần phân tích chạy tự động.

## 5. Chạy với dữ liệu thật

1. Điền các file trong `input/`. Có thể mở `sample_data/*.csv` để xem ví dụ từng cột.
2. Trong `config.toml`, đặt `mode = "live"` và `type = "google"`. Chỉnh từ khóa, ngưỡng lọc và chi phí theo thực tế.
3. Chạy `python run.py` hoặc dùng giao diện.

### Định dạng các cột quan trọng
- `features` (đặc điểm nhận dạng) và `attributes` (đặc điểm nguồn 1688): viết theo dạng `khóa=giá trị`, ngăn cách bằng `;`. Hai bên **phải dùng cùng tên khóa** thì mới đối chiếu được. Ví dụ:
  `kiểu=kẹp nách; khóa=khóa kéo; dây=xích tháo rời móc 2 đầu; ngăn=1 ngăn chính + 1 ngăn khóa kéo trong`
  Với túi xách, ba khóa `ngăn`, `khóa`, `dây` được tính trọng số gấp đôi. Có thể đổi trong `[matching]`.
- `variant` (biến thể): ví dụ `màu=đen; size=nhỏ`. Giá nhập chỉ lấy từ dòng 1688 có cùng biến thể.
- `price_tiers` (bậc giá 1688, đơn vị CNY): `2-49:28|50-199:25|200+:23`. Bậc giá được chọn theo `order_qty` trong cấu hình.
- `link_to` (trong nguon_1688.csv và thi_truong_vn.csv): ghi **mã mẫu**, `product_key` hoặc **link video** để gắn dòng đó vào đúng sản phẩm.
- `sample_checked`: ghi `có` nếu bạn đã kiểm tra hàng mẫu.
- `match_type` (listing VN): `cùng mẫu` hoặc `tương tự`.
- Ô nào chưa có số liệu thì để trống. Công cụ sẽ ghi rõ chỉ số bị thiếu và cách tính đã dùng.

## 6. Quy tắc tính toán

- **Tỷ lệ tương tác** = (thích + bình luận + chia sẻ) / lượt xem. Thiếu chỉ số nào thì bỏ chỉ số đó và ghi rõ trong cột "Cách tính / chỉ số thiếu".
- **Xem TB/ngày** = lượt xem / số ngày từ lúc đăng đến lúc lấy số liệu (tối thiểu tính là 1 ngày).
- **Giá vốn về kho** = tiền hàng + ship nội địa TQ + phí dịch vụ (% tiền hàng) + cước TQ→VN theo kg + thuế/phí nhập khẩu (% tiền hàng).
- **Lãi trước quảng cáo** = giá bán − giá vốn − phí sàn − phí thanh toán − đóng gói − hỗ trợ ship − dự phòng hoàn (tỷ lệ hoàn × chi phí mỗi đơn hoàn) − chi phí khác. Mỗi khoản chỉ được tính đúng một lần.
- **CPA hòa vốn** = lãi trước quảng cáo của một đơn thành công (nếu âm thì ghi 0). Đây là số tiền quảng cáo tối đa cho một đơn để đơn đó hòa vốn.
- **3 kịch bản** (Thận trọng / Cơ sở / Lạc quan): khác nhau ở giá bán (p25, trung vị hoặc p75 của các listing cùng mẫu), tỷ lệ hoàn, hệ số cước và CPA dự kiến dùng để tính lãi sau quảng cáo.
- **Điểm 100** gồm 5 thành phần: nhu cầu, biên lợi nhuận, cạnh tranh, độ chắc chắn nguồn hàng và khả năng làm nội dung. Trọng số chỉnh trong `[scoring.weights]`. Lượt xem chỉ chiếm một phần nhỏ của điểm nhu cầu, phần chính là lượt bán trên sàn và bình luận có ý định mua.
- **Trạng thái**:
  - *Cần xác minh*: nguồn hàng chưa đạt nhãn "Đã xác minh đúng mẫu" hoặc chưa có giá đúng biến thể.
  - *Tạm bỏ*: lỗ ngay từ trước quảng cáo, hoặc điểm dưới ngưỡng.
  - *Ưu tiên test*: điểm ≥ 70.
  - *Test nhỏ*: điểm ≥ 50.
- Mọi khoản chi phí chưa được khai trong `verified_cost_keys` đều được ghi là **GIẢ ĐỊNH** trên tab CẤU HÌNH và trong cột "Giả định đang dùng".

## 7. Cách đồng bộ bảng tính

- Mỗi bản ghi có ID cố định: `P-…` cho sản phẩm, `V-<nền tảng>-<id video>` cho video, `S-1688-<offer>-<biến thể>` cho nguồn hàng, `L-<sàn>-<id>` cho listing. Chạy lại thì cập nhật đúng dòng đó.
- **Các cột nhập tay có tiêu đề nền vàng**: Quyết định test, Ngày test, Ngân sách thực tế, Kết quả test, Ghi chú. Công cụ không bao giờ ghi vào các cột này. Cột bạn tự thêm vào bảng cũng được giữ nguyên.
- Nếu lần chạy mới không lấy được một giá trị, giá trị cũ được giữ lại. Nếu nguồn 1688 hoặc nguồn thị trường bị lỗi cả lần, các cột điểm, trạng thái, chi phí và CPA giữ nguyên số của lần trước, và nhật ký ghi rõ lý do.
- Mỗi nguồn được thử lại tối đa 3 lần. Một nguồn lỗi thì các nguồn còn lại vẫn chạy tiếp. Tab NHẬT KÝ ghi từng nguồn và từng tab: thêm mới bao nhiêu dòng, cập nhật bao nhiêu dòng, lỗi gì, thử lại mấy lần.
- Giờ hiển thị theo múi giờ Việt Nam. Bảng có sẵn bộ lọc, định dạng tiền ₫ và ¥, và tô màu theo trạng thái.
- Dữ liệu chữ bắt đầu bằng `=`, `+`, `-`, `@` được ghi dưới dạng văn bản, không bao giờ thành công thức.

## 8. Kiểm thử

```bash
python -m pytest -q
```
Bộ kiểm thử gồm 65 trường hợp:
- Dữ liệu thiếu chỉ số
- Phân loại bình luận tiếng Việt và tiếng Trung
- Ngưỡng lọc riêng theo nền tảng và ngành hàng
- Mẫu 1688 gần giống: khác kiểu khóa thì bị gắn "Mẫu tương tự"
- Biến thể rẻ hơn không bị lấy làm giá nhập
- Tính CPA hòa vốn khớp với số tính tay
- Chạy đồng bộ hai lần: không trùng dòng, không mất ghi chú nhập tay hay cột tự thêm
- Một nguồn lỗi: các nguồn khác vẫn chạy và số cũ không bị xóa
- Xuất Excel
- Luồng Google Sheets trên bản mô phỏng: không nhân bản quy tắc màu, giữ quy tắc của người dùng, tab đề xuất nằm đầu
- Chế độ tự tìm (Apify và AI được mô phỏng): bỏ dòng hồ sơ và dòng gợi ý, chọn đúng bậc giá 1688, loại listing không liên quan
- Lọc trùng qua 3 lần chạy: lần 2 không gọi lại AI và không tìm lại 1688 cho sản phẩm cũ; lần 3 chỉ xử lý sản phẩm mới; vẫn nhận ra mẫu cũ khi AI đặt tên khác
- Thiếu khóa AI hoặc thiếu Apify token: tool báo bỏ qua, không dừng giữa chừng
- Điều kiện sản phẩm: đọc chiều ngang và số ngăn từ đặc điểm hoặc tiêu đề tiếng Trung, quy đổi giá ₫/¥, loại nguồn quá giá, Tạm bỏ sản phẩm quá khổ và không tìm 1688 cho nó
- Dùng chung: 2 nhân viên ở 2 máy dùng chung lịch sử qua Sheets, người sau không bị trùng sản phẩm người trước đã tìm, cột Người tìm giữ đúng người đầu tiên, khóa ghi chờ người trước và bỏ qua khóa quá hạn
- Gemini: chọn đúng nhà cung cấp AI, tự chuyển mẫu khi mẫu không dùng được, chờ rồi thử lại khi vượt giới hạn miễn phí; chế độ tiết kiệm

## 9. Cấu trúc mã

```
app.py                       điểm khởi động MKT-TALLC.exe
run.py                       CLI và giao diện web (--web)
build_exe.bat                đóng gói .exe trên Windows
.github/workflows/           đóng gói .exe trên GitHub Actions
scout/auto_search.py         tự tìm: video → nhận diện → 1688 → Shopee
scout/history.py             lịch sử, lọc sản phẩm đã tìm
scout/ai.py                  Claude API: nhận diện sản phẩm
scout/providers/apify.py     kết nối Apify
scout/pipeline.py            điều phối 4 bước, thử lại, nhật ký
scout/signals.py             chỉ số video, phân loại bình luận, ngưỡng lọc
scout/dedupe.py              gộp video cùng mẫu
scout/matching.py            đối chiếu 1688, nhãn khớp, giá đúng biến thể
scout/economics.py           giá vốn, lãi, CPA hòa vốn, 3 kịch bản
scout/scoring.py             thị trường VN, điểm 100, trạng thái, góc quảng cáo
scout/keywords.py            từ khóa Việt → Trung
scout/providers/             CSV nhập tay, TikTok Research API
scout/sheets/                schema các tab, hợp nhất dòng, Google Sheets / Excel
sample_data/                 Dữ liệu minh họa
input/                       mẫu CSV trống cho dữ liệu thật
tests/                       kiểm thử
```

## Đăng bài: các bước, hẹn giờ, nút Gửi tin nhắn, trình duyệt trong app (1.3.46)
- **Các bước đăng** hiện ở Duyệt nội dung và Tiến trình: Chọn video → Lên lịch → Tải video lên → Hẹn lịch → Đăng video → Xác nhận đăng xong (✓ xong, ⟳ đang làm, ✕ lỗi – rê chuột để xem chi tiết).
- **Hẹn giờ**: Post bài → Thời gian đăng → *Hẹn giờ* (chọn giờ bài đầu + số phút giữa các bài); hoặc ở Duyệt nội dung: hẹn từng bài / tick nhiều bài → *Hẹn giờ & duyệt đã chọn*. App tự đăng khi tới giờ – để app mở hoặc chạy ở khay.
- **Video dọc trong trình soạn bài viết**: Facebook tự chuyển sang *Tạo thước phim* (Tạo → Chỉnh sửa → Chia sẻ); app bấm *Tiếp* ở chân trang tới bước cuối rồi mới bấm *Chia sẻ*, tự tắt các cửa sổ gợi ý ("Xong").
- **Nút Gửi tin nhắn (Messenger)**: Cài đặt đăng (Giới hạn đăng bài) → tick *Gắn nút Gửi tin nhắn*. Áp dụng cho *Video dạng bài viết* (Reels không có nút này). App đăng qua Graph API bằng phiên Chrome của tài khoản; không gắn được thì tự đăng thường và ghi chú.
- **Trình duyệt trong app**: Acc FB → *🖥 Trình duyệt trong app*: xem và thao tác Chrome của tài khoản ngay trong app (lùi/tới/tải lại/trang chủ, ô địa chỉ, *Làm mới*, *Kiểm tra lại tài khoản*, *Đăng nhập lại*). Khi đang đăng, khung này hiện trực tiếp từng bước.

## Tìm 1688 bằng ảnh & Chỉnh ảnh ChatGPT (1.3.48)
- **🔎 Tìm 1688 bằng ảnh**: dán ảnh (Ctrl+V) → *Tìm trên 1688*. App dùng Google Chrome (hồ sơ riêng "1688") mở 1688.com, tìm bằng ảnh và hiện danh sách (ảnh, giá ¥, shop, đã bán). *Xem chi tiết & ảnh*: tiêu đề, giá, thuộc tính, mô tả, toàn bộ ảnh chính + ảnh mô tả của shop; *Dịch sang tiếng Việt*; tải từng ảnh (⬇) hoặc *Tải ảnh đã chọn* vào Ảnh/MKT-TALLC/1688/<mã>/ kèm mo_ta.txt. Lần đầu: *Mở cửa sổ 1688* để đăng nhập; nếu 1688 bắt kéo thanh xác minh, tự kéo trong cửa sổ đó (app không tự vượt).
- **🎨 Chỉnh ảnh ChatGPT**: dán/kéo ảnh (tối đa 16), chọn mẫu yêu cầu hoặc tự gõ, khổ ảnh, số ảnh → *Chỉnh ảnh*. Kết quả lưu Ảnh/MKT-TALLC/ChatGPT/, có nút Tải và *Chỉnh tiếp*. Từ trang chi tiết 1688 bấm 🎨 để đưa ảnh shop sang chỉnh. Dùng khóa OpenAI trong Cài đặt (tính phí theo ảnh; tài khoản mới có thể phải *Verify Organization*).
- Mục **Agent** đã được ẩn khỏi thanh bên.

- 1.3.53: Chỉnh ảnh chỉ dùng **Google Gemini (Nano Banana)** – đã bỏ ChatGPT khỏi phần chỉnh ảnh; dịch mô tả 1688 cũng dùng Gemini. Ảnh chỉnh lưu ở thư mục con `Anh_da_chinh`.

## Tài khoản nội bộ cho nhân viên (1.3.58)
- Chủ: **👤 Tài khoản nhân viên** → *Tạo tài khoản chủ & bật đăng nhập* (cần nối Google Sheet). Danh sách tài khoản lưu ở tab `_TAI_KHOAN` của Google Sheet (mật khẩu chỉ lưu mã băm PBKDF2).
- *+ Thêm nhân viên*: email, tên, mật khẩu, tick các mục được dùng (Đăng bài, Acc FB/Page, Nhân sự, Quảng cáo, Tìm video, Tìm sản phẩm, Tìm 1688, Chỉnh ảnh, Tải TikTok/Douyin, Cài đặt). Khoá / mở khoá / xoá / đặt lại mật khẩu bất cứ lúc nào – máy nhân viên nhận trong ~2 phút.
- Nhân viên: cài app → Cài đặt → *Nhập cấu hình* (file chủ xuất) → màn hình đăng nhập email/mật khẩu → chỉ thấy các mục được cấp. Mỗi người tự đăng nhập Facebook/TikTok/Douyin/1688 của mình trên máy mình. Có *Ghi nhớ đăng nhập* 30 ngày, *Đổi mật khẩu*, *Đăng xuất* ở góc dưới trái.


## Đăng kèm Story (1.3.60)

- Cài đặt → **Bắt buộc đăng kèm Story** (mặc định bật): mỗi video đăng lên Page cũng được đăng lên Story của Page.
- Đăng ngay / app tự đăng đúng giờ: Story lên ngay sau bài. Bước "Đăng Story" hiện trong thanh tiến trình, bảng nổi và lịch theo ngày (S✓ / S⏰ / S⚠).
- Bài đã **hẹn trên Facebook**: Facebook không cho hẹn giờ Story, nên app tự đăng Story đúng giờ hẹn — cần mở app lúc đó. App tắt thì Story được đăng bù khi mở lại; quá 12 giờ thì bỏ.
- Story lỗi không ảnh hưởng bài đã đăng; app dừng luôn (từ v1.3.132), muốn đăng lại thì bấm **Đăng lại Story**.
- Yêu cầu của Facebook cho Story: video 3–90 giây, dọc 9:16, tối thiểu 540×960.
- Nếu bật "chuyển video đã đăng vào Thùng rác", file chỉ được dọn sau khi Story xong (hoặc đã bỏ).

## Thông báo Telegram + Đăng lại từ Telegram (1.3.61)

- Post bài → Giới hạn đăng bài → khung **📨 Thông báo Telegram**.
- Tạo bot: Telegram → @BotFather → `/newbot` → dán mã bot vào app → **Lưu mã bot** → **Mở Telegram để liên kết** → Start.
- Bài đăng lỗi → tin "❌ Bài đăng lỗi" (Page, video, giờ hẹn, lý do) kèm nút **🔁 Đăng lại ngay** / **🙈 Bỏ qua**. Đăng lại thành công → tin ✅.
- Story lỗi hẳn → tin "⚠️ Story lỗi" kèm nút **🔁 Đăng lại Story** (tắt được).
- Gõ `/loi` trên Telegram: xem các bài đang lỗi + nút **Đăng lại TẤT CẢ bài lỗi**.
- Chỉ tài khoản Telegram đã liên kết mới bấm được nút. App phải đang mở thì mới nhận lệnh đăng lại.
- Mỗi máy dùng 1 bot riêng (Telegram chỉ cho 1 chương trình nhận tin của 1 bot). Mã bot chỉ lưu trên máy, không đi theo file "Xuất cấu hình".

## Chỉnh ảnh bằng AI Muse + Chọn tất cả (1.3.62)

- Chỉnh ảnh dùng **AI Muse** (Meta Muse Image, `api.meta.ai/v1/images/edits`, mẫu `muse-image-1.0`, khoảng 0,01 USD/ảnh) thay cho Gemini.
- Lấy khóa: dev.meta.ai → đăng nhập → API keys → tạo khóa → Cài đặt → ô **AI Muse (Meta Model API)** → Lưu cài đặt.
- AI đối chiếu ảnh mới với ảnh gốc bằng **Muse Spark**; nếu Muse Spark không chấm được mà máy có khóa Gemini thì dùng Gemini để đối chiếu (Gemini không còn dùng để chỉnh ảnh).
- Khóa AI Muse đi theo file "Xuất cấu hình" cho nhân viên.
- **Ảnh đã chỉnh**: tick từng ảnh hoặc **Chọn tất cả** → ✎ Chỉnh tiếp ảnh đã chọn / 📁 Lưu ảnh đã chọn vào thư mục… / 🗑 Xoá ảnh đã chọn.
- Ô ảnh cần chỉnh có nút **Bỏ hết ảnh** khi có từ 2 ảnh.

## Hẹn Reels bị Facebook từ chối quyền (1.3.63)

- Một số tài khoản bị Facebook trả `(#10) Permission Denied` khi hẹn Reels qua API → trước đây app chuyển sang tự đăng (cần mở máy).
- Từ 1.3.63: gặp lỗi quyền này, app **hẹn trên Facebook dạng video bài viết** (kèm nút Gửi tin nhắn) → Facebook tự đăng, tắt máy được. App nhớ tài khoản bị từ chối 7 ngày nên các bài sau đi thẳng cách này.
- Bài đã bị từ chối ở bản cũ (còn giờ hẹn phía trước) được hẹn lại tự động 1 lần.
- Bài nào vẫn không hẹn được trên Facebook: hiện **cảnh báo đỏ** đầu màn hình + gửi **Telegram** "N bài KHÔNG hẹn được trên Facebook – cần mở máy lúc …".

## Chỉnh ảnh qua Vercel AI Gateway (1.3.65)

- Cài đặt → ô **Vercel AI Gateway**: 1 khóa dùng cho cả chỉnh ảnh và kiểm tra ảnh. Có khóa Vercel thì app ưu tiên Vercel, không thì dùng khóa AI Muse (Meta).
- Mô hình chỉnh ảnh: AI Muse – Muse Image (mặc định, 0,01 USD/ảnh) / Google Nano Banana 2 / OpenAI GPT Image 2.
- AI kiểm tra ảnh: Claude Haiku 5.5 (mặc định) / Claude Sonnet 5.5 / Gemini 3 Flash — mẫu nào bị Vercel từ chối thì app thử mẫu sau, cuối cùng dùng Gemini (khóa Gemini miễn phí) nếu có.
- Lấy khóa: vercel.com → Sign Up → AI Gateway → API Keys → Create Key. Lưu ý: 5 USD miễn phí mỗi tháng của Vercel KHÔNG dùng được cho mô hình chỉnh ảnh – phải mua AI Gateway Credit (cần xác minh thẻ).

## Chọn việc + Thử lại (1.3.66)

- Ảnh đã chỉnh: mỗi việc có ô chọn; **Chọn tất cả việc**, **Chọn các việc lỗi** → **🔁 Thử lại việc đã chọn** (dùng lại đúng ảnh gốc + yêu cầu + khổ ảnh, không phải tìm lại ảnh), **⬆ Đưa ảnh gốc lên ô chỉnh** (để đổi yêu cầu), **🗑 Xoá việc đã chọn**.
- Việc lỗi có nút **🔁 Thử lại** riêng. Việc lỗi chạy lại tại chỗ; việc đã xong thử lại tạo việc mới, giữ ảnh cũ.

## Post bài 2 bước kiểu ReelHub (1.3.67)

**Tạo bài đăng**
1. **Chọn Page**: tick Page, Số video mỗi Page, Thứ tự Page (nhiều video mới trước / ít bài hôm nay trước / tên), Ẩn Page chưa tick. Mỗi dòng: ▷ xem trước video sẽ đăng · ➤ chỉ đăng Page này · 📂 mở thư mục · 🗂 đổi thư mục. Bấm **Tiếp →**.
2. **Lịch đăng & xem lại**:
   - Khi nào đăng: **Đăng ngay** hoặc **Hẹn lịch** (Bắt đầu từ ngày + các khung giờ; 1 khung = mọi video cùng giờ, ≥2 khung = mỗi khung 1 video, hết khung sang ngày sau). Khung giờ được nhớ cho lần sau.
   - Thứ tự app đăng: **So le giữa các Page** (A1 B1 C1 A2…) hoặc **Hết Page này rồi sang Page khác**.
   - Nội dung: Loại bài, Mô tả.
   - **Xem lại**: từng Page → từng video (ảnh xem trước, rê chuột để phát), giờ đăng, thứ tự #; cảnh báo Page thiếu video kèm lý do (còn bao nhiêu video dùng được, bao nhiêu nằm ở bài lỗi / đã đăng / đã có bài hẹn / đã chia cho Page khác).
   - **Xếp lịch N Reels** / **Đăng ngay N Reels** tạo đúng các bài đã xem; **Chỉ tạo hàng chờ** để duyệt trước.

**Lịch đăng (Quản lý bài)**: ô chọn từng bài + chọn tất cả; 🔁 Thử lại bài lỗi · ⏱ Dời lịch (phút, số âm = sớm hơn) · ⊘ Huỷ lịch · 🗑 Xoá khỏi danh sách. Bài đã hẹn trên Facebook: Dời lịch đổi giờ ngay trên Facebook, Huỷ lịch xoá bài hẹn trên Facebook (video dùng lại được). Lọc Hôm nay / Ngày mai / 7 ngày tới / 7 ngày qua / khoảng ngày, loại bài, sắp xếp.

## Viết mô tả nhanh hơn (1.3.68)

- Cài đặt → **AI viết mô tả bài đăng**: Tự động (ChatGPT; hết tiền/khóa lỗi thì tự chuyển Gemini 30 phút) / Luôn Gemini / Luôn ChatGPT.
- ChatGPT hết tiền: báo ngay, không thử lại 3 lần; video đang viết được Gemini viết lại luôn.
- ChatGPT: chụp khung hình và chép lời chạy cùng lúc; Chrome chụp khung hình mở sẵn (tự đóng sau 5 phút rảnh); 6 khung hình; mức suy nghĩ thấp.
- Gemini: video ≤ 18MB gửi thẳng (không tải lên + chờ xử lý); video lớn vẫn tải lên như cũ nhưng kiểm tra trạng thái mỗi 2 giây.
- Viết song song 4 video. Bước 2 của Tạo bài đăng hiện AI nào đang viết mô tả.

## Trợ lý AI + Tin nhắn khách (1.3.69)

**🤖 Trợ lý AI** (thanh bên → AI):
- Hỏi đáp chung, viết caption / kịch bản Reels / nội dung quảng cáo.
- Tra dữ liệu app: "Hôm qua Page nào đăng lỗi?", "Tổng quan hôm nay", "Nhóm chạy ads có Page nào?"… – AI gọi công cụ đọc dữ liệu thật.
- Việc làm thay ("Lên lịch 1 video mỗi Page nhóm chạy ads 19:00 ngày mai", "Thử lại bài lỗi hôm qua") → AI tạo **thẻ đề xuất**; chỉ chạy khi bấm **✅ Xác nhận**.
- 🏪 Thông tin shop cho AI: sản phẩm, giá, chính sách… để AI viết đúng, không bịa.
- AI: Gemini (miễn phí) hoặc ChatGPT – dùng chung lựa chọn ở Cài đặt → "AI viết mô tả bài đăng & Trợ lý AI". ChatGPT hết tiền thì tự chuyển Gemini.

**💬 Tin nhắn khách**: chọn Page → danh sách cuộc trò chuyện (đánh dấu "chưa trả lời") → ✨ AI soạn trả lời → sửa → **Gửi** (hỏi xác nhận).
- Thông tin shop riêng cho từng Page.
- **Tự trả lời bằng AI** (tắt mặc định, bật riêng từng Page): khi app mở, mỗi 3 phút; chỉ tin trong 24 giờ; tối đa 3 tin tự động / khách / ngày; không trả lời lại tin đã xử lý.
- Dùng quyền Page của tài khoản Facebook trong app (Graph API). Facebook chỉ cho trả lời trong 24 giờ kể từ tin cuối của khách.

Quyền nhân viên: thêm mục "Trợ lý AI" và "Tin nhắn khách".

## v1.3.71 – Sửa lỗi "Error loading application" khi hẹn bài
- Khi hẹn video/Reels/Story, đọc hoặc gửi tin nhắn Page, app **thử lần lượt mọi mã quyền** lấy được (mã đã lưu, Trang, Business Suite, Ads Manager, Lịch nội dung, Creator Studio). Mã nào thuộc ứng dụng Facebook bị từ chối ("Error loading application", #10, OAuth…) thì chuyển sang mã sau.
- Bài đã hỏng vì lỗi này được tự hẹn lại lên Facebook **1 lần** sau khi cập nhật.

## v1.3.72 – Facebook chặn tạm vì hẹn quá nhanh
- Khi Facebook báo "sử dụng quá nhanh / tạm thời bị chặn", app **dừng hẹn ngay** với tài khoản đó, nghỉ 45 phút rồi tự hẹn tiếp các bài còn lại (mỗi bài thử tối đa 4 lần). Bài nào không kịp thì app tự đăng đúng giờ.
- Nghỉ 25 giây giữa 2 lần tải video lên để không bị chặn; nhường ngay cho việc đăng nếu có bài tới giờ.

## v1.3.73 – Gỡ bài kẹt, chờ khi bị chặn, mô tả khác nhau cho từng Page
- **Bài kẹt "Đang đăng"** (app bị tắt/treo giữa lúc tải lên): app tự gỡ khi mở lên và mỗi phút. Chưa gửi lệnh đăng → tự làm lại; đã quá giờ hẹn 6 tiếng → báo lỗi để bấm Đăng lại; đã gửi lệnh đăng → báo kiểm tra Page (không tự đăng lại kẻo trùng).
- **Facebook chặn tạm khi app tự đăng đúng giờ**: không chuyển sang bấm nút trên trình duyệt nữa (cũng bị chặn, dễ treo). App chờ 45 phút rồi tự đăng lại (tối đa 4 lần).
- **Story bị từ chối quyền (#10)**: dừng thử Story của tài khoản đó 6 giờ, tránh gọi Facebook liên tục.
- **Mô tả khác nhau giữa các Page cùng video** (Cài đặt → Giới hạn & an toàn): AI xem video 1 lần và viết bài cho Page đầu tiên; mỗi Page sau AI chỉ viết lại câu chữ từ bài đó – giữ nguyên mọi con số, giá, kích thước, hashtag, link và đúng số dòng/thứ tự. Bản viết lại sai thông số hoặc sai kết cấu bị loại tự động. Mỗi Page nhớ bản của mình.

## v1.3.74 – Giảm bị Facebook chặn "dùng quá nhanh"
- App nhớ mã quyền dùng được của từng Page và của tài khoản trong 3 giờ → mỗi video không phải mở lại 4–6 trang Facebook để tìm mã (trước đây đợt 34 video = hơn 100 lần mở trang).
- Nghỉ mặc định 45 giây (±30%) giữa 2 lần tải video lên khi hẹn lịch; chỉnh được ở Cài đặt → Giới hạn & an toàn.

## v1.3.75
- Tiến trình → Đang làm: khi Facebook tạm chặn, hiện rõ "app tạm nghỉ tới HH:MM rồi tự làm tiếp N bài" thay vì "Không có bài nào đang đăng".

## v1.3.76 – Logo ZOBAGO
- Biểu tượng file MKT-TALLC.exe, thanh taskbar, khay hệ thống, tab và góc trái giao diện dùng logo ZOBAGO (hình túi); màn hình đăng nhập hiện logo đầy đủ.
- Bot Telegram tự đổi ảnh đại diện thành logo ZOBAGO khi app mở (1 lần cho mỗi bot).

## v1.3.77 – Bài app tự đăng cũng có nút Gửi tin nhắn
- Tài khoản bị Facebook chặn hẹn Reels thì bài hẹn trên Facebook đã là video bài viết có nút Gửi tin nhắn; nay bài app tự đăng đúng giờ (chưa hẹn kịp) cũng đăng cùng kiểu đó thay vì đăng Reels bằng trình soạn (Reels không gắn được nút).

## v1.3.78 – Logo app nét hơn
- Vẽ lại hình túi ZOBAGO dạng vector, xuất riêng từng cỡ icon Windows (16, 20, 24, 32, 40, 48, 64, 96, 128, 256 px) với nét dày hơn ở cỡ nhỏ → không còn mờ trên taskbar, desktop, khay hệ thống.

## v1.3.79 – Logo TA
- Logo TA vẽ lại dạng vector (vòng tròn cung chuẩn, nét chữ thẳng) → icon Windows mọi cỡ 16–256 px, giao diện, màn hình đăng nhập và ảnh đại diện bot Telegram (bot tự đổi khi mở app).

## v1.3.80
- Thông báo Telegram: nút "Đặt logo app làm ảnh bot" để đổi ảnh đại diện bot ngay (báo rõ nếu Telegram từ chối).

## v1.3.81 – Trình quản lý QC: tổng số liệu, nhóm chiến dịch, nhiều cửa sổ
- Dòng **Tổng** đầu bảng (như Ads Manager): ngân sách ngày, chi tiêu, hiển thị, CPM, CTR, nhấp, tin nhắn, giá/tin nhắn, đơn, giá/đơn – tính theo đúng các mục đang lọc.
- **Nhóm**: lưu chữ trong tên chiến dịch (vd "tdc08") thành nhóm; chip nhóm ngay trên bảng, mỗi chip hiện số chiến dịch + chi tiêu, bấm để chuyển nhóm. Sửa/xoá nhóm bằng "✎ Sửa nhóm" (chỉ trong app, không đụng chiến dịch).
- **Cửa sổ 1–5**: mỗi cửa sổ giữ tài khoản QC, khoảng ngày, ô tìm, nhóm riêng; chuyển qua lại tức thì. "⧉ Tách ra cửa sổ riêng" mở cửa sổ đó thành cửa sổ Chrome riêng để xem nhiều TKQC cùng lúc / trên màn hình khác.

## v1.3.82 – Không phải kết nối lại TKQC mỗi lần mở app
- App lưu mã quyền Trình quản lý quảng cáo (mã hoá bằng DPAPI của Windows) và danh sách TKQC → mở app lại là hiện ngay tài khoản và số liệu, không chờ 30 giây mở trình duyệt. Danh sách tự làm mới ngầm; mã hết hạn thì app tự lấy mã mới. Dùng lại tối đa 7 ngày.

## v1.3.83 – Cảnh báo QC theo nhóm + gửi Telegram
- Trình quản lý QC → Cảnh báo: thêm **quy tắc riêng cho từng nhóm chiến dịch** (nhóm tạo ở tab Chiến dịch): giá/tin nhắn tối đa, tiêu mà chưa có tin nhắn, chi tiêu tối đa 1 quảng cáo/ngày, tổng chi tiêu cả nhóm/ngày, CPM tối đa, CTR tối thiểu; tự tắt (vượt tổng nhóm thì tắt cả nhóm); bật/tắt gửi Telegram từng quy tắc.
- Cảnh báo gửi về **Telegram** (mỗi quảng cáo/lý do 1 lần mỗi ngày) kèm nút **⏸ Tắt quảng cáo này**; bật/tắt ở Thông báo Telegram → "Báo cảnh báo quảng cáo".
- Tài khoản theo dõi: thêm Chọn tất cả / Bỏ chọn.

## v1.3.84 – Chọn nhiều chiến dịch + hẹn giờ bật/tắt
- Trình quản lý QC: cột ô chọn từng chiến dịch/nhóm QC/quảng cáo + chọn tất cả mục đang hiện. Thanh thao tác: Bật ngay / Tắt ngay cho cả loạt, hoặc chọn ngày giờ → ⏰ Hẹn bật / ⏰ Hẹn tắt.
- Bảng "Lịch hẹn bật / tắt": giờ hẹn, việc, mục, tài khoản, người hẹn, kết quả, nút Huỷ; mục có lịch hiện nhãn ⏰ ngay trong bảng. Tới giờ app bật/tắt trên Facebook và báo Telegram. Cần để máy + app mở lúc tới giờ (mở trễ quá 12 giờ thì bỏ qua).

## v1.3.85 – Số liệu từng ngày
- Trình quản lý QC → "📅 Số liệu từng ngày": Tháng này / Tháng trước / 7 / 30 ngày / chọn ngày (tối đa 93 ngày). Mỗi ngày: chi tiêu (kèm thanh so sánh), hiển thị, CPM, CTR, nhấp, tin nhắn, giá/tin nhắn, đơn, giá/đơn; dòng tổng + trung bình/ngày; cuối tuần tô khác màu.
- Phạm vi tự theo: mục đang tích chọn → nhóm đang chọn → cả tài khoản (hoặc chọn "Cả tài khoản").

## v1.3.86 – Chỉ số riêng cho từng nhóm chiến dịch
- "⚙ Chỉ số hiển thị": chọn cột cho từng nhóm (vd TDC08 tin nhắn: Tin nhắn, Giá/tin nhắn, Lượt mua; TDC05 doanh số: Lượt click ra ngoài, Giá/click ra ngoài, Hoàn tất đăng ký, Giá/đăng ký) hoặc mặc định cho "Tất cả". Bảng, dòng Tổng, các ô số liệu và bảng từng ngày theo đúng bộ chỉ số của nhóm.
- Thêm chỉ số: Người tiếp cận, Tần suất, CPC, Nhấp vào liên kết, Lượt click ra ngoài (+ giá), Hoàn tất đăng ký (+ giá), Doanh thu, ROAS. **Chi tiêu, CPC và Tần suất luôn hiện** ở mọi nhóm.

## v1.3.87 – Cảnh báo theo lượt mua / hoàn tất đăng ký
- Quy tắc cảnh báo của nhóm thêm: Giá mỗi lượt mua tối đa, Tiêu bao nhiêu mà chưa có lượt mua, Giá mỗi lượt hoàn tất đăng ký tối đa, Tiêu bao nhiêu mà chưa có lượt hoàn tất đăng ký (cũng gửi Telegram + tự tắt nếu bật).

## v1.3.88 – Xử lý "Application request limit reached"
- Đọc lại cùng bảng trong 90 giây → dùng số vừa đọc (chuyển cửa sổ, nhóm, chỉ số không gọi Facebook thêm). Nút Làm mới vẫn đọc mới.
- Facebook báo giới hạn → app nghỉ đọc tài khoản đó 5 phút, trong lúc nghỉ vẫn hiện số lần đọc gần nhất (ghi rõ giờ) thay vì báo lỗi; cảnh báo QC bỏ qua tài khoản đang nghỉ và giãn 1,5 giây giữa các tài khoản.
- Danh sách TKQC chỉ tự làm mới ngầm khi đã cũ hơn 6 giờ.

## v1.3.89 – Sửa "not found" khi Thêm tài khoản Facebook; nhập cấu hình hiện đăng nhập ngay
- Nút "＋ Thêm tài khoản Facebook" báo "not found" (mất dòng xử lý từ bản 09/12) → đã sửa; thêm kiểm thử tự động: mọi nút gọi máy chủ đều phải có xử lý.
- Nhập cấu hình xong app đọc ngay danh sách tài khoản nhân viên trên Google Sheet và hiện màn hình đăng nhập (trước đây phải chờ hoặc mở lại app); không đọc được thì báo rõ lý do.

## v1.3.90
- Cảnh báo QC: hiện cảnh báo vàng khi đã đặt ngưỡng/quy tắc mà ô "Bật cảnh báo" đang tắt; bấm Lưu khi chưa bật thì app hỏi bật luôn; bật mà chưa chọn tài khoản thì báo.

## v1.3.91 – Nhân viên dùng chung bot Telegram
- "Xuất cấu hình" mang theo mã bot Telegram của quản lý. Nhân viên "Nhập cấu hình" là có bot ngay – chỉ cần bấm link liên kết (mục Thông báo Telegram → Mở Telegram để liên kết → Start). Mỗi người nhận thông báo của máy mình, nút Đăng lại / Tắt QC chạy đúng trên máy đó.
- Nhiều máy dùng chung 1 bot không còn tranh nhau nhận tin: mỗi máy hỏi tin ngắn 3 giây/lần, chỉ xử lý tin của mình (mã liên kết, tài khoản Telegram đã liên kết, bài có trong máy). TẤT CẢ các máy cần cập nhật bản này.

## v1.3.94 – Tìm video TikTok / Douyin bằng hình ảnh
- Tab Tìm video: nút "🖼 Tìm bằng ảnh" (hoặc dán ảnh Ctrl+V / kéo thả ảnh vào). AI (Gemini) nhận diện sản phẩm → tự tạo từ khóa tiếng Việt (TikTok VN) và tiếng Trung (Douyin) → tìm video → so ảnh bìa từng video với ảnh của bạn, chấm "Giống ảnh %", tự sắp video giống nhất lên đầu. Ô từ khóa dùng làm gợi ý (không bắt buộc).
- Cần khóa Gemini (miễn phí) + Apify như tìm bằng từ khóa.

## v1.3.95 – Sửa lỗi tải TikTok "Không đọc được link MP4 không logo trên snaptik.vn"
- snaptik.vn thêm liên kết bài viết "Cách tải video TikTok không logo" ngay trên trang → app tưởng đó là nút tải. Nay app chỉ nhận đúng nút tải MP4 (Không Logo).

## v1.3.96 – Nút "Tạm dừng đăng"
- Nút "⏸ Tạm dừng đăng" trên thanh trên cùng: dừng MỌI việc đăng bài, hẹn lịch lên Facebook, đăng Story, lịch theo ngày (vd khi tài khoản Facebook bị hạn chế). Bài đang chờ giữ nguyên; thanh đỏ báo đang tạm dừng + nút "▶ Tiếp tục đăng". Khi bấm dừng, app hỏi có huỷ luôn lịch các bài ĐÃ HẸN trên Facebook không (Facebook vẫn tự đăng các bài đó nếu không huỷ).

## v1.3.100 – Khoá Google riêng cho nhân viên
- Cài đặt → Dùng chung cho nhân viên → **🔐 Khoá Google cho nhân viên**: thêm một service account thứ 2 (làm theo 4 bước trong app). App tự khoá tab tài khoản trên Google Sheet để chỉ máy quản lý sửa được; nút **Kiểm tra** báo khoá nhân viên đã đọc được Sheet và tab đã khoá chưa.
- "Xuất cấu hình" từ nay **không kèm khoá Google chính** của máy quản lý, chỉ kèm khoá cho nhân viên. Chỉ tài khoản chủ mới xuất cấu hình được.
- Máy nhân viên chỉ đọc danh sách tài khoản: muốn đổi mật khẩu nhân viên thì chủ đổi ở mục Tài khoản nhân viên.
- Sau khi gửi file cấu hình mới cho nhân viên: vào Google Cloud xoá khoá cũ (Keys) của service account chính, tạo khoá mới và chọn lại ở Cài đặt → File service account (file cấu hình cũ có khoá chính).

## v1.3.101 – File cấu hình rút gọn + nút "Đổi khoá"
- "Xuất cấu hình": chọn khoá nào kèm theo (mặc định chỉ Google Sheet + khoá Google cho nhân viên). Cài đặt chung (chọn AI, mẫu AI) luôn đi kèm. Chỉ tick khoá nhân viên thật sự cần.
- App ghi nhớ đã giao khoá nào trong file cấu hình (chỉ lưu dấu vân tay, không lưu khoá).
- Nút **🔄 Đổi khoá** (Cài đặt → Dùng chung cho nhân viên): danh sách khoá kèm trạng thái "Đã giao trong N file" / "Chưa đổi lần nào" / "Đã đổi", cách huỷ khoá cũ + link trang nhà cung cấp, ô dán khoá mới. Bot Telegram đổi mã (/revoke ở @BotFather) vẫn giữ liên kết của máy quản lý. Khi nhân viên nghỉ: đổi các khoá đã giao → xuất file cấu hình mới gửi nhân viên còn làm.

## v1.3.102 – Mã hoá khoá lưu trên máy
- Các khoá API trong file .env (Apify, Gemini, OpenAI, Claude, Vercel, AI Muse), mã bot Telegram và file khoá Google (service account) nay được mã hoá bằng tài khoản Windows (DPAPI) như token Facebook – copy thư mục dữ liệu sang máy khác cũng không đọc được.
- Mở app bản này lần đầu: app tự mã hoá các khoá cũ, không cần nhập lại. Lưu ý: chuyển sang máy mới thì dùng "Nhập cấu hình" hoặc nhập lại khoá (không copy file .env được nữa).

## v1.3.103 – Chặn truy cập lạ vào app
- App chỉ nhận yêu cầu gửi đúng tới 127.0.0.1 / localhost của chính máy này; trang web lạ không gọi được vào app qua tên miền khác.

## v1.3.104 – Lịch "Xoay vòng": mỗi Page 1 video/ngày, không trùng nhau
- Post bài → Lịch theo ngày → **Kiểu lịch: Xoay vòng**. Chọn 1 thư mục video cố định (vd 17 video cho 17 Page).
- Mỗi ngày mỗi Page đăng đúng 1 video chọn ngẫu nhiên: trong cùng một ngày không có 2 Page nào đăng cùng video; mỗi Page không đăng lại video cũ cho tới khi đã đăng hết thư mục (17 video → 17 ngày), sau đó tự bắt đầu vòng mới.
- Các Page được rải đều vào các khung giờ (vd 08:00, 12:00, 19:00) để không đăng dồn một lúc. Bảng "Hôm nay mỗi Page đăng video nào" cho xem trước Page nào đăng video nào, giờ nào, vòng này đã đăng bao nhiêu video.
- Ít video hơn số Page: mỗi ngày vài Page nghỉ để không đăng trùng. Thêm video vào thư mục lúc nào cũng được.
- Kiểu lịch cũ (thư mục theo ngày, mỗi video lên tất cả Page) vẫn giữ nguyên.

## v1.3.105 – Xoay vòng: giờ đăng ngẫu nhiên + nhiều video mỗi Page
- Lịch theo ngày → Xoay vòng: đặt **khoảng giờ** (vd 08:00 đến 22:00) và **số video mỗi Page mỗi ngày** (1–5).
- Mỗi ngày mỗi Page nhận giờ đăng ngẫu nhiên khác nhau trong khoảng giờ, các Page rải đều. Với 2 video/Page: bài 1 ở nửa đầu khoảng giờ, bài 2 ở nửa sau (cách nhau nhiều giờ).
- Đủ video (số Page × số video mỗi Page, vd 17 × 2 = 34): trong ngày không bài nào trùng video; mỗi Page đăng hết cả thư mục rồi mới quay vòng (34 video ÷ 2 = 17 ngày). Thiếu video thì video chỉ lặp ở lượt khác, khác Page.
- Bảng "Hôm nay mỗi Page đăng video nào" hiện giờ đăng của từng bài.
- Sửa lỗi hiếm: dữ liệu mặc định của lịch xoay vòng có thể dùng chung giữa các lần khởi tạo.

## v1.3.106 – Sửa lỗi "Error validating access token" ở Tin nhắn khách
- Khi mã quyền Page đã lưu bị Facebook huỷ (đổi mật khẩu, Facebook đăng xuất vì bảo mật), app tự lấy mã mới từ phiên đăng nhập Facebook trong app thay vì báo lỗi ngay. Áp dụng cho đọc/gửi tin nhắn, đăng bài và các thao tác Page khác.
- Nếu chính phiên đăng nhập trong app cũng đã hết hiệu lực: app báo rõ cần vào Acc FB → bấm "Đăng nhập lại" cho tài khoản đó.

## v1.3.107 – Cập nhật ghi chú dự án
- Không đổi tính năng. Cập nhật file ghi chú CLAUDE.md để làm tiếp dự án từ tài khoản Claude khác.

## v1.3.108 – Tìm quảng cáo Facebook theo từ khóa
- Menu **📣 Tìm quảng cáo**: nhập 1–5 từ khóa (cách nhau bằng dấu phẩy) → app quét Thư viện quảng cáo công khai của Facebook và đề xuất mẫu đáng xem.
- Mỗi thẻ có video/ảnh, lời quảng cáo, Page chạy, ngày bắt đầu, số ngày đã chạy, số bản cùng mẫu, link trang bán, link xem trên Facebook, nút chép lời.
- Điểm đề xuất tính từ mức khớp từ khóa, số ngày đã chạy và số bản cùng mẫu. Facebook không công bố đơn hàng hay chi tiêu của quảng cáo người khác.
- Dùng Apify token có sẵn trong Cài đặt (tốn tín dụng theo số quảng cáo lấy về); không dùng tài khoản Facebook. Link "Mở Thư viện quảng cáo" xem trực tiếp, miễn phí.
- Nhân viên có quyền "Tìm video" dùng được mục này.

## v1.3.109 – Xoay vòng: giờ đăng cố định cho từng Page
- Lịch theo ngày → Xoay vòng → **Giờ đăng: Cố định – mỗi Page một giờ riêng**. Mỗi Page luôn đăng đúng giờ của mình, chỉ video thay đổi mỗi ngày.
- App tự chia giờ đều cho các Page trong khoảng giờ đã đặt. Sửa giờ từng Page ngay trong bảng "Hôm nay mỗi Page đăng video nào" (tự lưu); nút **Chia đều lại giờ** để chia lại từ đầu.
- Thêm Page mới không làm đổi giờ các Page cũ. Đổi khoảng giờ thì app chia lại, nhưng giữ các giờ bạn tự sửa.
- Đổi giờ giữa ngày không làm dồn bài: giờ mới đã qua thì hôm nay vẫn theo giờ cũ, từ mai theo giờ mới.
- Kiểu ngẫu nhiên vẫn giữ nguyên.

## v1.3.110 – Báo rõ khi Apify hết hạn mức
- Khi tài khoản Apify dùng hết hạn mức tháng, app báo bằng tiếng Việt kèm số tiền đã dùng và ngày làm mới (áp dụng cho Tìm quảng cáo, Tìm video, 1688, Shopee).
- Tìm quảng cáo: có link xem miễn phí trên Thư viện quảng cáo của Facebook trong lúc chờ.

## v1.3.111 – Quét quảng cáo Facebook miễn phí
- Tìm quảng cáo → **Cách quét: Miễn phí – mở Chrome riêng** (mặc định): app mở một cửa sổ Chrome riêng, không đăng nhập Facebook, tự cuộn đọc Thư viện quảng cáo rồi chấm điểm như trước. Không tốn tín dụng Apify. Tối đa 100 quảng cáo mỗi từ khóa.
- Facebook chặn, đòi đăng nhập hoặc hiện CAPTCHA thì app dừng và nghỉ 12 giờ, không tìm cách vượt.
- Cách quét bằng Apify vẫn giữ, chọn lại bất cứ lúc nào.

## v1.3.112 – Tìm quảng cáo Facebook bằng SerpApi (có gói miễn phí)
- Tìm quảng cáo → **Cách quét: SerpApi – có lượt miễn phí** (mặc định). Nhập khoá ở Cài đặt → SerpApi API key (đăng ký miễn phí tại serpapi.com). Khoá được mã hoá trên máy như các khoá khác.
- Mỗi 30 quảng cáo của một từ khóa = 1 lượt tìm. Sau mỗi lần quét app hiện số lượt còn lại.
- Hết lượt, sai khoá: app báo rõ bằng tiếng Việt. Quét nhiều từ khóa mà hết lượt giữa chừng thì giữ kết quả đã lấy.
- Gỡ kiểu "mở Chrome riêng" của v1.3.111 vì bị Facebook chặn. Cách quét bằng Apify vẫn giữ.

## v1.3.113 – Gắn khoá SerpApi ngay trong mục Tìm quảng cáo
- Mục Tìm quảng cáo có ô **Khoá SerpApi**: nhân viên tự dán khoá của mình, chỉ cần quyền "Tìm video · Tìm quảng cáo Facebook", không cần quyền Cài đặt.
- Bấm Lưu khoá là app kiểm tra luôn (không tốn lượt) và báo số lượt còn lại; khoá sai thì không lưu.

## v1.3.114 – Bán app cho khách bằng mã kích hoạt
- Mục mới **🔑 Bán app cho khách** (chỉ tài khoản chủ): tạo khoá ký một lần, nhập tên khách + mã máy + số ngày → tạo mã gửi khách; danh sách mã đã phát, gia hạn (cộng tiếp hạn cũ), sao lưu khoá ký bằng mật khẩu.
- **Bản riêng cho khách** `MKT-TALLC-Khach.exe`: mở lên hiện mã máy và ô dán mã; góc trái dưới hiện "còn N ngày"; hết hạn thì khoá app và dừng đăng bài, dữ liệu giữ nguyên. Dữ liệu nằm riêng ở `%APPDATA%\MKT-TALLC-Khach`, khách tự nhập khoá và Google Sheet của họ.
- Bản khách chỉ được đóng gói sau khi gắn khoá kiểm tra của người bán. Bản nội bộ không cần mã, dùng như cũ.

## v1.3.115 – Mọi bài đăng đều có nút Gửi tin nhắn, bỏ link trong bài
- Bật **"Mọi bài đăng đều có nút Gửi tin nhắn"** (Post bài → Giới hạn đăng bài, mặc định bật): bài chọn Reels cũng được đăng/hẹn dạng **video bài viết** có nút, vì Facebook không cho app gắn nút vào Reels. Muốn đăng Reels thì tắt ô này.
- Không chèn dòng "📩 Nhắn tin cho shop: m.me/…" nữa. Bài đã soạn từ trước còn link m.me thì app tự bỏ lúc đăng. Ai cần thì bật lại ở cùng chỗ.

## v1.3.116 – Có bản cài riêng cho khách
- Đã gắn khoá kiểm tra → mỗi bản phát hành có thêm `MKT-TALLC-Khach.exe` (phải có mã kích hoạt mới dùng được).

## v1.3.117 – Trang tải app và bắt buộc cập nhật
- Trang tải cho khách: https://seen241097-hue.github.io/mkt-tallc/
- App xem trang mỗi 30 phút. Có bản mới bắt buộc thì hiện màn hình "Đã có bản mới", phải tải về mới dùng tiếp; bài đã hẹn vẫn đăng khi app còn mở.
- Mở file mới thì bản cũ (từ v1.3.117) tự đóng, trừ khi đang đăng dở một bài.

## v1.3.118 – Kết nối Telegram một chạm
- Khi đã có trạm Telegram, người dùng chỉ bấm **Kết nối Telegram → Start**, không phải tạo bot hay dán mã. Mã bot chỉ nằm ở trạm (Cloudflare, gói miễn phí).
- Trên Telegram: `/loi` xem bài lỗi, `/huy` ngừng nhận thông báo. App đang tắt mà bấm nút thì bot báo "app đang tắt".
- Máy đang dùng bot riêng vẫn chạy như cũ, có nút **Chuyển sang kết nối một chạm**.

## v1.3.120 – Quản lý quảng cáo: ít bị Facebook giới hạn đọc số liệu
- Mở lại cùng một bảng trong 5 phút thì dùng số vừa đọc; số liệu được lưu trên máy nên mở lại app vẫn còn.
- Bị giới hạn: vẫn hiện số gần nhất kèm giờ đọc, app tự đọc lại khi hết nghỉ (5 phút, bị tiếp thì nghỉ lâu hơn, tối đa 40 phút).
- Cảnh báo/tự tắt quảng cáo không bao giờ dùng số cũ.

## v1.3.121 – Xoay vòng không bỏ sót Page
- Bài hẹn cũ trên Facebook đã qua giờ không còn chặn Page đăng video đó. Page nào bị bỏ qua thì bảng xoay vòng hiện rõ lý do.

## v1.3.122 – Khách Pancake: lọc hội thoại theo thẻ
- Menu **🥞 Khách Pancake**: dán khoá Pancake, chọn thẻ cần có, thẻ loại trừ và ngày khách nhắn cuối → ra danh sách khách kèm số điện thoại, tải Excel.
- App chỉ đọc, không gửi tin. Page nào đọc lỗi hoặc thiếu thẻ thì ghi rõ trong bảng.

## v1.3.123 – Sửa lỗi "Pancake báo lỗi 500" khi lọc khách
- Gửi mã thẻ đúng kiểu web Pancake dùng. Nếu Pancake vẫn lỗi khi lọc theo thẻ, app tự đọc hết hội thoại rồi lọc trên máy.

## v1.3.124 – Mục Shopee

- Mục mới **🛒 Shopee**, gồm 7 phần: Soát giá (kèm tư vấn lời mời sale), Đăng sản phẩm, Khuyến mãi, Đơn hoàn & đền bù, Quảng cáo, Lịch video, Trả lời khách.
- App làm việc với file Excel/CSV tải từ Kênh Người bán. Khi nhập file, app đoán sẵn cột và cho xem lại trước khi nhập. App không đăng nhập Shopee, không tự sửa giá, đăng bài, đổi quảng cáo hay gửi tin.
- Đăng sản phẩm: AI viết tên và mô tả, app soát lỗi theo giới hạn trong file mẫu của Shopee, duyệt xong thì điền vào file mẫu đăng hàng loạt. Ảnh lấy từ mục **Chỉnh ảnh AI Muse**.
- Dữ liệu (giá nhập, đơn hoàn…) lưu trên từng máy, không nằm trong file cấu hình gửi nhân viên. Nhân viên cần được chủ cấp quyền **Shopee** mới thấy mục này.

## v1.3.125 – Link tải bản nội bộ chuyển sang Google Drive
- Nút tải bản mới của nhân viên mở thư mục Google Drive thay cho trang phát hành trên GitHub. Tính năng trong app không đổi.

## v1.3.126 – Tự đưa bản nội bộ lên Google Drive
- Mỗi bản mới tự thay file `MKT-TALLC.exe` trên Google Drive, link tải của nhân viên giữ nguyên. Tính năng trong app không đổi.

## v1.3.127 – Hiện số phiên bản
- Góc dưới menu bên trái, dưới tên người dùng, ghi **Phiên bản 1.3.x** đang chạy.

## v1.3.128 – Xoay vòng: huỷ bài hôm nay, bỏ hẳn video khỏi Page, đủ vòng thì dừng
- Bảng "Hôm nay mỗi Page đăng video nào" có nút **Huỷ hôm nay** (video quay lại ngày khác) và **Bỏ hẳn khỏi Page** (Page đó không đăng video này nữa, Page khác vẫn đăng).
- **Danh sách video** của từng Page: xem video nào đã đăng, chưa đăng, đã bỏ; bỏ trước hoặc cho đăng lại.
- Ô **Chạy đủ một vòng thì dừng**: Page đăng hết video của mình thì nghỉ, không lặp lại.

## v1.3.129 – Xoay vòng: thêm video mới không lo trùng
- Nút **➕ Thêm video mới**: chọn thư mục chứa video, app so nội dung (đổi tên vẫn nhận ra), chỉ chép video chưa có và chưa từng đăng.
- Mỗi video có nhãn **Mới / Đang chạy / Đã đăng đủ**, bấm để lọc.
- File trùng nằm sẵn trong thư mục được báo và chỉ dùng 1 bản.
- Khi bật "Chạy đủ một vòng thì dừng", video Page đã đăng từ trước không bị đăng lại.

## v1.3.130 – Viết mô tả không bỏ cuộc khi mạng chậm
- Gemini trả lời quá lâu hoặc rớt mạng: app tự thử lại (tối đa 3 lần, đổi mẫu AI) thay vì báo "TimeoutError" và bỏ video.
- Báo lỗi bằng tiếng Việt, và xoá dòng lỗi cũ khi đang viết lại.

## v1.3.131 – Nhắc xác nhận quyền dùng video ngay ở Lịch theo ngày
- Page chưa xác nhận quyền dùng video được báo ở đầu trang, trước giờ đăng, kèm nút xác nhận cho tất cả Page của lịch.
- Xác nhận xong, bài hôm nay bị bỏ qua vì lý do này được đăng lại.

## v1.3.132 – Story lỗi thì dừng luôn, thêm nút Dừng
- Story không đăng được: app dừng ngay, không tự thử lại. Bài video đã đăng không ảnh hưởng.
- Bấm vào bài trong Lịch đăng có nút **⏹ Dừng Story** (đang đăng hoặc đang chờ), **⏹ Dừng bài này** (bài chưa đăng) và **Đăng lại Story**.
- Sửa lỗi đồng hồ "đang chạy" đếm mãi dù Story đã bỏ.
- Telegram báo được khi Story lỗi (trước đây bị sót).

## v1.3.133 – Trình quản lý QC: báo cáo theo mã sản phẩm
- Nút **📊 Báo cáo theo mã SP**: mỗi mã một dòng gồm **số KH tiềm năng** và **số tiền đã chi**, theo ngày đã chọn, lấy đúng lúc bấm.
- Tải Excel (có thêm trang chi tiết từng chiến dịch) hoặc chép để dán thẳng vào Google Sheets.
- Mã lấy từ tên chiến dịch (TT01, TDC08…); chiến dịch landing page tách thành dòng riêng.

## v1.3.134 – Báo cáo quảng cáo theo nhóm tự đặt
- Tab Chiến dịch: tick chọn các camp → **🗂 Đặt tên nhóm**. Bấm vào nhóm rồi tick camp → **Bỏ khỏi nhóm**.
- **📊 Báo cáo KH + chi tiêu**: mỗi nhóm một dòng (hoặc theo mã sản phẩm như trước), báo rõ còn bao nhiêu camp chưa vào nhóm.

## v1.3.135 – Báo cáo quảng cáo: landing page đếm theo lượt nhấp
- Camp dẫn ra trang đích: KH tiềm năng = **lượt nhấp ra trang đích** (tự nhận ra kể cả khi tên camp không có chữ landing). Camp tin nhắn vẫn đếm tin nhắn.
- Thêm các cột xem kèm: Tin nhắn, Nhấp ra trang đích, **Đăng ký**, Lượt mua. Nút Chép vẫn chỉ chép 3 cột đầu.

## v1.3.136 – Lấy câu trả lời nhanh từ Pancake
- Mục **🥞 Khách Pancake → Câu trả lời nhanh → Lấy từ Pancake**: đọc câu trả lời nhanh và tên thẻ của các Page đang chọn, gộp câu trùng nhau, tải Excel. Cần khoá tài khoản Pancake (Access token). Chỉ đọc.

## v1.3.137 – Chat Pancake
- Mục **🗨️ Chat Pancake**: tin nhắn mọi Page gộp một chỗ, 3 cột (danh sách khách, đoạn chat, thông tin khách). Lọc theo Page, thẻ, chưa trả lời, chưa đọc, có số điện thoại.
- Gửi trả lời, gõ **/** chọn câu trả lời nhanh của đúng Page, bấm thẻ để gắn hoặc bỏ.
- **✨ AI soạn**: AI soạn sẵn theo câu trả lời nhanh và giá của Page, nhân viên đọc lại rồi bấm Gửi. AI không tự gửi. Câu khó thì AI ghi lý do và để nhân viên trả lời.
- Chưa gửi được ảnh. Danh sách lấy khoảng 60 hội thoại mới nhất mỗi Page.

## v1.3.138 – Gộp Page, sửa gắn thẻ
- Chat Pancake: bấm ô chọn Page để tick nhiều Page xem gộp, đặt tên nhóm để lần sau bấm một cái là mở.
- Sửa lỗi 404 khi gắn thẻ, đổi luôn cách gửi tin cho đúng cách web Pancake đang dùng.

## v1.3.139 – Dạy AI theo cách chat của nhân viên
- Chat Pancake → **🎓 Dạy AI**: nhập tên nhân viên, chọn số ngày và số đoạn chat. App đọc các đoạn chat họ đã trả lời, câu nhanh họ dùng, cách chốt đơn và lúc gắn thẻ, rồi viết thành bản hướng dẫn sửa được.
- App chỉ đọc, không gửi tin, không đổi thẻ. Số điện thoại, số tài khoản và địa chỉ nhận ra được thì che trước khi đưa cho AI.
- **✨ AI soạn** làm theo bản đã học, đọc đơn (số điện thoại, địa chỉ, màu, số lượng, còn thiếu gì) và gợi ý thẻ.
- Có bảng so câu AI soạn với câu nhân viên đã trả lời. AI vẫn chưa tự gửi.

## v1.3.140 – Dạy AI từ 3 tháng chat
- 🎓 Dạy AI: chọn được **3 tháng** và **Tất cả** đoạn chat. App đọc hết, hiện số đoạn đã đọc và thời gian còn lại.
- Tạm dừng, tắt app hay mất mạng thì phần đã đọc vẫn giữ, bấm Bắt đầu học là đọc tiếp. Bấm **Học luôn phần đã đọc** nếu không muốn chờ hết.
- Kết quả ghi rõ Page nào không đọc được.

## v1.3.141 – Một máy học, cả nhóm dùng
- 🎓 Dạy AI: chủ app bấm **Chia sẻ bản này cho cả nhóm**. Máy nhân viên nối cùng Google Sheet tự lấy bản mới khi mở Chat Pancake (khoảng 10 phút xem một lần).
- Bản riêng của máy nhân viên được để dành trước khi thay. Máy chủ vừa học hoặc sửa bản mới thì không bị bản chung đè lên.
- Khoá Pancake và khoá AI không đi theo bản học.

## v1.3.142 – Dạy AI không còn dừng vì Gemini chậm
- Gemini trả lời quá lâu hoặc hết lượt thì app tự đổi bản Gemini khác, chia nhỏ phần cần đọc rồi thử lại.
- AI lỗi giữa chừng thì phần đã đọc và đã ghi chép vẫn giữ, bấm Bắt đầu học là làm tiếp.
- Tên gõ thiếu một chữ cái cuối vẫn nhận ra. Đổi danh sách tên chỉ phải đọc lại các đoạn của người thêm hoặc bớt.

## v1.3.145 – Không đăng bài chỉ có mô tả mà thiếu video
- Khi đăng bằng trình soạn bài viết (cách dự phòng khi chưa gắn được nút Gửi tin nhắn), app chỉ bấm Chia sẻ sau khi thấy video đã nằm trong bài. Sau 2 phút vẫn không thấy thì báo lỗi "Video chưa gắn được vào bài" và **chưa đăng gì**, thử lại được mà không sợ trùng.
- Không còn đưa video nhầm vào ô chỉ nhận ảnh.

## v1.3.144 – AI nhận ra mẫu túi trong ảnh khách gửi
Mở **Chat Pancake → 📦 Sản phẩm** (cần khoá Claude trong Cài đặt).
1. **Học ảnh từ câu trả lời nhanh:** app lấy ảnh kèm câu báo giá của từng Page và gắn với mã túi. Mẫu chưa có ảnh hiện lên đầu danh sách.
2. **Tải file để điền mã và ảnh:** mỗi dòng 1 mã (giá, màu, kích thước, ưu đãi, Page áp dụng), dán ảnh nổi trên đúng dòng, rồi bấm **Nạp file đã điền**. Hoặc bấm **Thêm ảnh đặt tên theo mã** (`TDC05.jpg`, `TDC05 (2).jpg`).
3. **Thử nhận diện 1 ảnh:** chọn Page, đưa 1 ảnh, xem AI nhận ra mẫu nào.
- Khách gửi ảnh: khớp rõ thì AI tư vấn đúng mẫu; chưa chắc thì hỏi lại khách; không khớp thì chuyển cho người. Áp dụng cho **AI soạn** và **🤖 Chạy thử** (vẫn chỉ ghi lại, không gửi).
- Tài liệu mỗi Page AI đọc tăng từ 14.000 lên 30.000 chữ cái. Thông số tự nạp luôn được đọc trước.
- Kho mẫu lưu trên từng máy.

## v1.3.143 – Chạy thử AI trực Page
- Chat Pancake có thêm 🤖 Chạy thử: khách nhắn tới, AI chọn để bot lo, tự trả lời hay cần người, rồi ghi lại để so với nhân viên. Không gửi tin, không gắn thẻ.
- Chấm đúng/sai từng dòng, xem tỷ lệ đúng, tốc độ và tiền AI thật. Có mức tiền tối đa mỗi ngày.
- Có khoá Claude trong Cài đặt thì Dạy AI và AI soạn dùng Claude Haiku 5.5, học nhanh hơn.

## v1.3.146 – Bỏ thông báo đỏ khi tạm dừng đăng
- Khi tạm dừng đăng, app không còn hiện dải thông báo đỏ lớn trong từng mục. Nút đỏ góc trên ghi "Đang tạm dừng · Tiếp tục đăng".
- Rê chuột lên nút để xem lý do, thời điểm dừng, số bài đang chờ và số bài đã hẹn trên Facebook.

## v1.3.147 – AI tự trả lời khách trên Page được bật
Chọn Page ở **Chat Pancake**, mở **🤖 AI trực Page**, bấm **Bật tự trả lời**. Mặc định tắt, chỉ tài khoản chủ bật được, ai cũng tắt được.
- AI trả lời theo cách chat đã học và giá trong câu trả lời nhanh của Page, chỉ với tin khách nhắn sau khi bật. App phải đang mở, chỉ bật trên 1 máy.
- AI để lại cho người: khiếu nại, huỷ đơn, đổi trả, cọc, mua sỉ, đòi gặp nhân viên, hoặc AI không chắc. Xem ở **⚠ Cần người xem**.
- Nhân viên đã chat với khách trong 2 giờ gần đây thì AI đứng ngoài. AI không gửi số tài khoản, không gửi giá lạ, không gắn thẻ, không tạo đơn.
- **Đủ thông tin đơn**: khách đã cho đủ số điện thoại, địa chỉ, màu, số lượng, nhân viên vào lên đơn.
- Mỗi khách tối đa 15 tin AI trong 24 giờ. Gửi lỗi 3 lần liền thì app tự tắt tự trả lời.

## v1.3.148 – AI trực Page không bỏ sót khách nhắn trước lúc bật
- Bật tự trả lời hoặc mở lại app: khách nhắn trong 30 phút vừa rồi mà chưa ai trả lời cũng được AI trả lời.
- AI lo cùng lúc 10 khách (trước là 4). Đo thử 70 khách nhắn cùng lúc trên 10 Page: trả lời hết trong khoảng 1 phút, cộng thêm 30–60 giây chờ khách nhắn hết ý.

## v1.3.149 – AI gửi nguyên câu trả lời nhanh kèm ảnh
- Khách hỏi giá, hỏi thông tin 1 mẫu: AI gửi **nguyên câu trả lời nhanh** của mẫu đó kèm ảnh. Câu đã gửi cho khách rồi thì không gửi lại.
- Khách xin hình, hỏi màu: AI trả lời rồi gửi ảnh của mẫu đó. Không lấy được ảnh thì để cho người, không hứa suông.
- Chỉ thiếu thông tin (như màu) thì câu đó để cho người, khách hỏi câu khác AI vẫn trả lời. Khiếu nại, huỷ đơn, cọc, mua sỉ… vẫn chờ nhân viên xong mới tiếp.
- Mục 🤖 AI trực Page tách rõ 2 nút: **Bật AI trả lời khách** và **Chỉ chạy thử, không gửi**.

## v1.3.150 – AI tự gắn đúng 3 loại thẻ
Ở Page đang bật **AI trả lời khách**, AI chỉ gắn 3 loại thẻ, không dùng thẻ khác và không gỡ thẻ nào:
- **Chưa chốt đơn:** khách muốn mua rõ ràng, hoặc cần người tự tay tư vấn.
- **Đơn chưa lên Data:** đã chốt và đủ số điện thoại, địa chỉ, màu, số lượng.
- **Tên MKT:** việc khó, gấp như khiếu nại, huỷ đơn, đổi trả, cọc, mua sỉ, đòi gặp người.

Mở **🤖 AI trực Page → 🏷 Thẻ AI gắn**, nhập tên MKT rồi bấm **Lưu và kiểm tra** để xem mỗi Page đang dùng thẻ nào. Page có nhiều tên thì chọn 1 thẻ. Chạy thử thì AI chỉ gợi ý thẻ, không gắn.

## v1.3.151 – AI trực Page trả lời nhanh hơn
- Khách nhận trả lời sau khoảng 15–20 giây thay vì 35–50 giây (ước tính). AI lo cùng lúc 20 khách, khách nhắn sau không phải chờ khách trước xong.
- Câu thường AI trả lời ngay. Câu khó (huỷ, đổi trả, khiếu nại, cọc, mua sỉ), có ảnh, có số điện thoại hoặc địa chỉ thì AI vẫn nghĩ kỹ.
- Botcake trả lời trước lúc AI gửi thì AI không gửi chồng, đọc lại rồi mới quyết định.
- Mục 🤖 AI trực Page có thêm số giây khách phải chờ.

## v1.3.152 – Sửa lỗi mở lại app thì AI trực Page không chạy
- Trước đây tắt app mở lại, màn hình vẫn ghi "AI đang trả lời khách" nhưng AI không chạy. Nay mở app là AI chạy tiếp, trả lời cả khách nhắn trong 30 phút vừa rồi mà chưa ai trả lời.
- Dòng xanh "AI ĐANG TRẢ LỜI KHÁCH" chỉ hiện khi AI chạy thật.

## v1.3.153 – AI nhắn giữ khách khi thiếu thông tin
- Khách hỏi điều tài liệu không ghi (ví dụ mua màu đen): AI nhắn shop kiểm tra rồi báo lại, xin số điện thoại và địa chỉ nếu khách đang muốn mua, đồng thời đưa vào **⚠ Cần người xem**. AI không nói có hay hết hàng, không báo giá, không hẹn giờ.
- Mỗi lần chờ chỉ nhắn giữ khách 1 lần. Khiếu nại, huỷ đơn, đổi trả, cọc, mua sỉ vẫn để nhân viên, AI không nhắn.
- Bật Page là app tải sẵn ảnh mẫu, khách đầu tiên gửi ảnh không phải chờ lâu.

## v1.3.154 – AI đọc được màu in trên ảnh
- AI đọc chữ in trên ảnh kèm câu trả lời nhanh ("Màu Đen", "Màu Trắng Kem"…, kích thước) và dùng để trả lời khách hỏi màu, nhận khách chọn màu. Không lấy giá trên ảnh.
- App đọc ở nền ngay khi bật Page, mỗi bộ ảnh chỉ đọc 1 lần. Có câu trả lời nhanh mới thì trong khoảng 30 phút app tự đọc thêm.
- Ảnh không ghi tên màu thì AI không đoán, vẫn nhắn giữ khách và để người xác nhận. Xem màu đã đọc ở **📦 Sản phẩm**.

## v1.3.155 – Dạy AI: học hết đoạn chat, tập trung cách chốt đơn
- Có khoá Claude thì AI đọc kỹ tới 6.000 đoạn (trước là 600), mỗi đoạn ghi rõ **chốt được** hay chưa để AI rút ra trình tự và câu nói dẫn tới đơn hàng.
- Bản cách chat có thêm: trình tự dẫn khách tới chốt đơn, dấu hiệu khách muốn mua, lỗi làm mất khách. Bỏ phần thẻ cũ vì đã có quy định riêng.
- Page mà khoá Pancake hiện tại không vào được vẫn học phần đã đọc trước đây. Đoạn do AI tự trả lời thì không học.
- Nút **Quay lại bản trước** nếu bản mới không hay bằng.
- **Cách học lại:** Chat Pancake → 🎓 Dạy AI, để "1 tháng" và "Tất cả", chọn tất cả Page, bấm **Bắt đầu học**.

## v1.3.156 – Sửa lỗi Dạy AI bị cắt giữa chừng ở bước cuối
- Lỗi "Claude trả lời dài quá, bị cắt giữa chừng": app tự hỏi lại theo cách gọn hơn thay vì dừng.
- Bước gộp ghi chép có thanh tiến độ và lưu từng vòng. Bấm **Bắt đầu học** lại là làm tiếp, không đọc lại từ đầu.

## v1.3.157 – KD-TALLC: app riêng cho người trực chat
- Có thêm file **KD-TALLC.exe**, mở lên chỉ có Chat Pancake (AI trực Page, Dạy AI, Sản phẩm), Khách Pancake và Cài đặt. Không có đăng bài, quảng cáo.
- Cùng mã nguồn với MKT-TALLC nên mỗi bản sửa có ở cả hai app. Trên **cùng máy** hai app dùng chung khoá, cài đặt, bản cách chat.
- **Chỉ một app trả lời khách:** KD-TALLC mở lên thì nhận việc, MKT-TALLC tự nhường và chỉ hiển thị. Bật, tắt AI ở app nào cũng được. KD-TALLC tắt mà MKT-TALLC còn mở thì MKT-TALLC làm tiếp.
- Cả hai app cần từ bản 1.3.157 trở lên. MKT-TALLC bản cũ đang mở thì KD-TALLC báo và chưa chạy AI.
- Khác máy: dữ liệu chưa tự đồng bộ, trừ bản cách chat (nút Chia sẻ cho cả nhóm).

## v1.3.158 – Quy định chốt đơn của AI
- Địa chỉ chỉ cần **2 cấp**: xã/phường và tỉnh/thành phố, không hỏi thêm quận/huyện.
- Đủ số điện thoại, địa chỉ, màu, số lượng thì AI chốt bằng đúng một câu: "Shop xin phép lên đơn cho mình ạ. Anh/Chị mua [số lượng] túi [mẫu] màu [màu]. Tổng thanh toán khi nhận hàng là [số tiền] nhé ạ ✅".
- Tổng tiền có cộng phí ship (339k + 20k = 359k) không còn bị coi là giá lạ.

## v1.3.159 – Nhận mẫu túi chắc hơn, phân vân vẫn trả lời khách
- AI còn phân vân giữa vài mẫu thì tự soi lại lần 2 bằng ảnh to, so từng chi tiết khoá, quai, dáng, logo. Nhận chắc thì gửi nguyên câu trả lời nhanh kèm ảnh.
- Soi lại vẫn chưa chắc: AI nói ảnh giống 2 mẫu nào, ghi giá từng mẫu và gửi ảnh cả hai cho khách chọn, không để khách chờ.
- Câu trả lời nhanh có tên khách `#{FULL_NAME}` (như câu báo giá) giờ gửi nguyên câu được, app tự điền tên.
