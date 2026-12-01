"""Tạo bộ "Dữ liệu minh họa" (link, số liệu, nhà cung cấp đều là giả lập để kiểm thử)."""
import csv
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "sample_data"
L = "Dữ liệu minh họa"
TT = "https://www.tiktok.com/@{}/video/{}"
DY = "https://www.douyin.com/video/{}"

A_FEAT = "kiểu=kẹp nách; chất liệu=da PU; họa tiết=chần bông trám; khóa=khóa kéo; dây=xích tháo rời móc 2 đầu; ngăn=1 ngăn chính + 1 ngăn khóa kéo trong; kích thước=25x14x7cm"
B_FEAT = "kiểu=túi du lịch gấp gọn; chất liệu=nylon chống nước; ngăn=ngăn giày riêng ở đáy; khóa=khóa kéo 2 chiều; dây=quai xách + dây đeo vai tháo rời; phụ kiện=dải cài cần vali"
C_FEAT = "kiểu=tote; chất liệu=canvas; ngăn=3 ngăn trong + 1 ngăn ngoài; khóa=khóa kéo miệng túi; dây=quai may liền thân"
D_FEAT = "kiểu=móc treo túi; chất liệu=lông nhung; hình=gấu bông 12cm; khóa=móc càng cua kim loại"
E_FEAT = "kiểu=đeo chéo; chất liệu=da PU nhám; khóa=khóa xoay kim loại; dây=dây bản to chỉnh độ dài gắn khoen D; ngăn=2 ngăn chính + 1 ngăn khóa kéo giữa; kích thước=22x16x8cm"

videos = [
    # platform,url,channel,posted_at,fetched_at,views,likes,comments,shares,description,category,keyword,product_name,product_key,model_code,features,variant,product_timestamp
    ["tiktok_vn", TT.format("demo.tuixinh", "7400000000000000001"), "demo.tuixinh", "2026-11-18 20:00", "2026-12-01 09:00", 482000, 31500, 1240, 2100, "Túi kẹp nách chần bông đi đâu cũng hợp", "túi xách nữ", "túi xách nữ", "Túi kẹp nách chần bông mini dây xích", "", "XM-2381", A_FEAT, "màu=đen; size=nhỏ", "00:03–00:09"],
    ["douyin", DY.format("7400000000000000002"), "演示女包店", "2026-11-10 12:00", "2026-12-01 09:05", 1350000, 86000, 3100, 5400, "菱格腋下包 链条 小号", "túi xách nữ", "túi xách nữ", "菱格腋下包 XM-2381", "", "XM-2381", A_FEAT, "màu=đen; size=nhỏ", "00:01–00:06"],
    ["tiktok_vn", TT.format("demo.review.tui", "7400000000000000003"), "demo.review.tui", "2026-11-25 19:30", "2026-12-01 09:10", 96000, 5200, 310, 260, "Review túi kẹp nách giá học sinh", "túi xách nữ", "túi kẹp nách", "Túi kẹp nách chần bông", "", "", A_FEAT, "màu=đen; size=nhỏ", "00:05"],
    ["tiktok_vn", TT.format("demo.dulich", "7400000000000000004"), "demo.dulich", "2026-11-20 08:00", "2026-12-01 09:15", 1210000, 64000, 2850, 9800, "Gấp gọn bằng bàn tay mà đựng đồ 3 ngày", "túi du lịch", "túi du lịch", "Túi du lịch gấp gọn chống nước có ngăn giày", "", "", B_FEAT, "màu=xám", "00:02–00:12"],
    ["douyin", DY.format("7400000000000000005"), "演示旅行收纳", "2026-11-12 10:00", "2026-12-01 09:20", 2400000, 120000, 4100, 15000, "折叠旅行包 防水 鞋仓", "túi du lịch", "túi du lịch", "折叠旅行包 鞋仓款", "", "", B_FEAT, "màu=xám", "00:00–00:08"],
    ["tiktok_vn", TT.format("demo.canvas", "7400000000000000006"), "demo.canvas", "2026-10-20 18:00", "2026-12-01 09:25", 310000, 12000, 260, 400, "Tote canvas nhiều ngăn đi học", "túi xách nữ", "túi xách nữ", "Túi tote canvas nhiều ngăn", "", "", C_FEAT, "màu=be", "00:04"],
    ["douyin", DY.format("7400000000000000007"), "演示帆布包", "2026-11-22 09:00", "2026-12-01 09:30", 88000, 2100, 95, 120, "帆布托特包 多隔层", "túi xách nữ", "túi xách nữ", "帆布托特包", "", "", C_FEAT, "màu=be", ""],
    ["tiktok_vn", TT.format("demo.phukien", "7400000000000000008"), "demo.phukien", "2026-11-27 21:00", "2026-12-01 09:35", 15000, 900, 40, "", "Móc gấu treo túi siêu cute", "phụ kiện", "phụ kiện túi", "Móc khóa gấu bông treo túi", "", "GB-07", D_FEAT, "màu=nâu", "00:01"],
    ["tiktok_vn", TT.format("demo.tuixinh", "7400000000000000009"), "demo.tuixinh", "2026-11-24 20:00", "2026-12-01 09:40", 210000, 15800, 640, "", "Túi đeo chéo khóa xoay đi làm", "túi xách nữ", "túi xách nữ", "Túi đeo chéo nữ khóa xoay", "", "LK-5512", E_FEAT, "màu=nâu", "00:02–00:07"],
    ["douyin", DY.format("7400000000000000010"), "演示女包店", "2026-11-15 12:00", "2026-12-01 09:45", 640000, 38000, 1500, 2600, "转锁斜挎包 LK-5512", "túi xách nữ", "túi xách nữ", "转锁斜挎包", "", "LK-5512", E_FEAT, "màu=nâu", "00:00–00:05"],
    ["tiktok_vn", TT.format("demo.random", "7400000000000000011"), "demo.random", "2026-11-28 10:00", "2026-12-01 09:50", "", "", "", "", "Haul đồ cuối tháng (nhiều sản phẩm, chưa gán)", "túi xách nữ", "túi xách nữ", "", "", "", "", "", ""],
]
vh = ["platform","url","channel","posted_at","fetched_at","views","likes","comments","shares","description","category","keyword","product_name","product_key","model_code","features","variant","product_timestamp","data_label"]

comments = {
    "7400000000000000001": ["giá bao nhiêu vậy shop", "link mua ở đâu ạ", "có màu trắng không shop", "đẹp quá trời", "xinh xỉu", "size này đựng được điện thoại to không", "haha dễ thương", "ib mình giá nha"],
    "7400000000000000002": ["多少钱", "求链接", "有白色吗", "好看", "姐妹们冲", "能装手机吗"],
    "7400000000000000003": ["bn tiền v shop", "đẹp", "mua ở đâu", "chất da có bền không"],
    "7400000000000000004": ["xin link", "giá sao shop", "mua ở đâu vậy", "đựng được vali size bao nhiêu", "có màu đen không", "hay quá", "cần gấp cho chuyến đi tết", "order sao shop", "tuyệt", "ib"],
    "7400000000000000005": ["链接", "多大", "能装几天的衣服", "实用", "已下单"],
    "7400000000000000006": ["đẹp", "nhìn xịn", "dễ thương ghê"],
    "7400000000000000007": ["好看", "多少钱"],
    "7400000000000000008": ["cute xỉu", "đáng yêu quá", "dễ thương"],
    "7400000000000000009": ["giá bao nhiêu", "màu đen có không", "link ạ", "sang quá", "đẹp", "đi làm hợp ghê"],
    "7400000000000000010": ["链接", "有黑色吗", "好看"],
}

def vurl(vid):
    for v in videos:
        if v[1].endswith(vid):
            return v[1]

O1 = "https://detail.1688.com/offer/600000000001.html"
O2 = "https://detail.1688.com/offer/600000000002.html"
O3 = "https://detail.1688.com/offer/600000000003.html"
offers = [
    # link_to,url,supplier,title,model_code,variant,attributes,price_tiers,moq,cn_ship_cny,weight_kg,checked_at,evidence,sample_checked,image_url
    ["XM-2381", O1, "Xưởng túi A (minh họa)", "菱格腋下包 链条 XM-2381", "XM-2381", "màu=đen; size=nhỏ", A_FEAT, "2-49:28|50-199:25|200+:23", 2, 2, 0.35, "2026-11-30 15:00", "Ảnh chi tiết shop: khóa kéo, xích móc 2 đầu", "", ""],
    ["XM-2381", O1, "Xưởng túi A (minh họa)", "菱格腋下包 链条 XM-2381", "XM-2381", "màu=trắng; size=nhỏ", A_FEAT, "2-49:21|50+:19", 2, 2, 0.35, "2026-11-30 15:00", "Giá khuyến mãi chỉ cho màu trắng", "", ""],
    ["XM-2381", O2, "Xưởng túi B (minh họa)", "腋下包 菱格 磁扣", "", "màu=đen; size=nhỏ", "kiểu=kẹp nách; chất liệu=da PU; họa tiết=chần bông trám; khóa=nam châm; dây=xích cố định; ngăn=1 ngăn chính; kích thước=25x14x7cm", "2-99:22|100+:20", 2, 3, 0.35, "2026-11-30 15:10", "Form ngoài gần giống", "", ""],
    ["XM-2381", O3, "Xưởng túi C (minh họa)", "菱格腋下包 小号", "", "màu=đen", "kiểu=kẹp nách; chất liệu=da PU; họa tiết=chần bông trám; khóa=khóa kéo; dây=xích tháo rời móc 2 đầu", "3-59:27|60+:24", 3, "", "", "2026-11-30 15:20", "Thiếu ảnh bên trong túi", "", ""],
    [vurl("7400000000000000004"), "https://detail.1688.com/offer/600000000004.html", "Xưởng du lịch D (minh họa)", "折叠旅行包 防水 鞋仓", "", "màu=xám", "kiểu=túi du lịch gấp gọn; chất liệu=nylon chống nước; ngăn=ngăn giày riêng ở đáy; khóa=khóa kéo 2 chiều; dây=quai xách + dây đeo vai tháo rời", "2-99:22|100+:19.5", 2, 2.5, 0.5, "2026-11-30 16:00", "Chưa thấy dải cài cần vali trong ảnh", "", ""],
    [vurl("7400000000000000006"), "https://detail.1688.com/offer/600000000005.html", "Xưởng canvas E (minh họa)", "帆布托特包 多隔层", "", "màu=be", "kiểu=tote; chất liệu=canvas; ngăn=3 ngăn trong + 1 ngăn ngoài; khóa=khóa kéo miệng túi; dây=quai bấm đinh tán", "2-49:16|50+:14", 2, 2, 0.45, "2026-11-30 16:20", "", "", ""],
    ["GB-07", "https://detail.1688.com/offer/600000000006.html", "Xưởng phụ kiện F (minh họa)", "小熊包包挂件 GB-07", "GB-07", "màu=nâu", D_FEAT, "10-99:9|100+:8", 10, 1, 0.08, "2026-11-30 16:40", "", "có", ""],
    ["LK-5512", "https://detail.1688.com/offer/600000000007.html", "Xưởng túi G (minh họa)", "转锁斜挎包 LK-5512", "LK-5512", "màu=nâu", E_FEAT, "2-49:30|50-199:27|200+:25", 2, 2, 0.45, "2026-11-30 17:00", "Mã mẫu trùng, ảnh trong túi trùng video", "", ""],
    ["LK-5512", "https://detail.1688.com/offer/600000000008.html", "Xưởng túi H (minh họa)", "转锁斜挎包 同款", "", "màu=nâu", E_FEAT, "2-49:29|50+:26.5", 2, 2.5, 0.45, "2026-11-30 17:10", "Ảnh giống, chưa có mã mẫu", "", ""],
]
oh = ["link_to","url","supplier","title","model_code","variant","attributes","price_tiers","moq","cn_ship_cny","weight_kg","checked_at","evidence","sample_checked","image_url","data_label"]

S = "https://shopee.vn/demo-{}-i.{}.{}"
K = "https://shop.tiktok.com/view/product/{}"
listings = [
    # link_to,platform,url,title,shop,variant,price_vnd,sold,rating,reviews,match_type,fetched_at
    ["XM-2381","shopee",S.format("tui-kep-nach",1000001,2000001),"Túi kẹp nách chần bông dây xích","Shop minh họa 1","Đen",239000,1200,4.8,410,"cùng mẫu","2026-12-01 10:00"],
    ["XM-2381","shopee",S.format("tui-kep-nach",1000002,2000002),"Túi kẹp nách nữ da PU chần trám","Shop minh họa 2","Đen",249000,850,4.7,260,"cùng mẫu","2026-12-01 10:00"],
    ["XM-2381","tiktok_shop",K.format(1730000000000000001),"Túi kẹp nách xích mini","Shop minh họa 3","Đen",229000,2100,4.8,640,"cùng mẫu","2026-12-01 10:05"],
    ["XM-2381","shopee",S.format("tui-kep-nach-gia-re",1000004,2000004),"Túi kẹp nách giá rẻ","Shop minh họa 4","Đen",159000,5000,4.5,1500,"tương tự","2026-12-01 10:05"],
    ["XM-2381","shopee",S.format("tui-kep-nach-cao-cap",1000005,2000005),"Túi kẹp nách cao cấp","Shop minh họa 5","Đen",329000,300,4.9,90,"tương tự","2026-12-01 10:05"],
    [vurl("7400000000000000004"),"shopee",S.format("tui-du-lich-gap",1000011,2000011),"Túi du lịch gấp gọn có ngăn giày","Shop minh họa 6","Xám",189000,3400,4.8,980,"cùng mẫu","2026-12-01 10:10"],
    [vurl("7400000000000000004"),"tiktok_shop",K.format(1730000000000000012),"Túi du lịch gấp gọn chống nước","Shop minh họa 7","Xám",199000,6100,4.9,1800,"cùng mẫu","2026-12-01 10:10"],
    [vurl("7400000000000000004"),"shopee",S.format("tui-du-lich",1000013,2000013),"Túi trống du lịch","Shop minh họa 8","Đen",149000,8000,4.6,2100,"tương tự","2026-12-01 10:10"],
    [vurl("7400000000000000006"),"shopee",S.format("tote-canvas",1000021,2000021),"Túi tote canvas nhiều ngăn","Shop minh họa 9","Be",149000,2600,4.7,700,"tương tự","2026-12-01 10:15"],
    [vurl("7400000000000000006"),"shopee",S.format("tote-canvas-2",1000022,2000022),"Tote vải canvas đi học","Shop minh họa 10","Be",129000,4100,4.6,1200,"tương tự","2026-12-01 10:15"],
    [vurl("7400000000000000006"),"tiktok_shop",K.format(1730000000000000023),"Túi tote canvas khóa kéo","Shop minh họa 11","Be",139000,"",None,"","tương tự","2026-12-01 10:15"],
    ["GB-07","shopee",S.format("moc-gau",1000031,2000031),"Móc khóa gấu bông treo túi","Shop minh họa 12","Nâu",45000,9000,4.8,2500,"cùng mẫu","2026-12-01 10:20"],
    ["GB-07","tiktok_shop",K.format(1730000000000000032),"Móc gấu treo balo","Shop minh họa 13","Nâu",39000,12000,4.8,3100,"cùng mẫu","2026-12-01 10:20"],
    ["LK-5512","shopee",S.format("deo-cheo-khoa-xoay",1000041,2000041),"Túi đeo chéo nữ khóa xoay","Shop minh họa 14","Nâu",289000,320,4.9,85,"cùng mẫu","2026-12-01 10:25"],
    ["LK-5512","tiktok_shop",K.format(1730000000000000042),"Túi đeo chéo khóa xoay công sở","Shop minh họa 15","Nâu",299000,180,4.8,40,"cùng mẫu","2026-12-01 10:25"],
    ["LK-5512","shopee",S.format("deo-cheo-nu",1000043,2000043),"Túi đeo chéo nữ da","Shop minh họa 16","Đen",259000,2200,4.7,600,"tương tự","2026-12-01 10:25"],
]
lh = ["link_to","platform","url","title","shop","variant","price_vnd","sold","rating","reviews","match_type","fetched_at","data_label"]

def write(name, header, rows):
    with open(OUT / name, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            r = ["" if x is None else x for x in r]
            w.writerow(r + [L])

OUT.mkdir(exist_ok=True)
write("videos.csv", vh, videos)
write("nguon_1688.csv", oh, offers)
write("thi_truong_vn.csv", lh, listings)
with open(OUT / "comments.csv", "w", encoding="utf-8", newline="") as f:
    w = csv.writer(f); w.writerow(["video_url", "text"])
    for vid, cs in comments.items():
        for c in cs:
            w.writerow([vurl(vid), c])
print("ok")
