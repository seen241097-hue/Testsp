"""Agent Đăng video: tự quản lý thư mục nguồn, viết nội dung, duyệt và đăng video lên các Page Facebook.

Giới hạn an toàn kiểm tra trong code (AI không vượt được):
  * chỉ đăng từ thư mục Page đã được NGƯỜI tick "xác nhận quyền đăng" (agent không tự tick được);
  * tối đa N bài/Page/ngày (tính cả bài đăng tay và lịch giờ cố định), cách nhau tối thiểu X phút;
  * chỉ đăng trong khung giờ hoạt động; không xóa file trên máy (chỉ xem thư mục).
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from ..facebook.store import VIDEO_EXT
from ..util import now_vn
from .core import Agent, Tool, parse_times

ROLE = (
    "Nhiệm vụ: quản lý TOÀN BỘ việc đăng video lên các Page Facebook của shop.\n"
    "- Dùng tong_quan để nắm tình hình trước khi làm.\n"
    "- Với mỗi Page bật tự đăng: nếu hôm nay chưa đủ chỉ tiêu và đã đủ giãn cách, chuẩn bị bài từ thư mục nguồn "
    "(AI xem video và viết nội dung), đọc lại nội dung; nếu nội dung là mẫu/thiếu thông tin hoặc có dấu hiệu sai thì sửa "
    "cho hợp lý (không bịa giá, khuyến mãi, cam kết), rồi duyệt và đăng.\n"
    "- Bài lỗi: đọc lỗi; lỗi tạm thời (mạng, quá tải) thì đăng lại 1 lần; lỗi quyền/token thì báo người dùng cách sửa.\n"
    "- Cảnh báo khi token Facebook còn dưới 7 ngày, khi thư mục nguồn sắp hết video (dưới 3) hoặc không tồn tại.\n"
    "- Có thể xem thư mục trên máy (xem_thu_muc) để tìm thư mục video phù hợp và gắn cho Page, nhưng KHÔNG tự xác nhận "
    "quyền đăng – Page nào chưa được người dùng tick xác nhận quyền thì chỉ báo lại.\n"
    "- Kết thúc mỗi lượt bằng tóm tắt: đã đăng gì (Page, file, link), việc gì cần người dùng làm."
)


def _today_posts(store, page_id: str, today: str) -> list[str]:
    out = []
    for entries in store.data["posted"].values():
        for e in entries:
            if e.get("page_id") == page_id and str(e.get("at", "")).startswith(today):
                out.append(e["at"])
    return sorted(out)


class PosterAgent(Agent):
    id = "dang_video"
    name = "Agent Đăng video"
    role = ROLE
    default_settings = {
        "enabled": False, "interval_min": 30, "active_from": "07:00", "active_to": "22:30",
        "max_posts_per_page_day": 3, "min_gap_min": 90, "allow_publish": True,
    }

    def __init__(self, poster_factory, rescan=None, folder_stats=None, **kw):
        self.poster_factory = poster_factory      # hàm trả về Poster (lấy lại mỗi lần để nhận khóa Gemini mới)
        self.rescan_fn = rescan
        self.folder_stats = folder_stats
        super().__init__(**kw)

    @property
    def store(self):
        return self.poster_factory().store

    # ------------------------------------------------------------------ lịch
    def _in_hours(self, now) -> bool:
        s = self.state["settings"]
        hm = now.strftime("%H:%M")
        a, b = (parse_times(s.get("active_from")) or ["00:00"])[0], (parse_times(s.get("active_to")) or ["23:59"])[0]
        return a <= hm <= b if a <= b else (hm >= a or hm <= b)

    def due(self, now=None):
        now = now or now_vn()
        if not self._in_hours(now):
            return None
        iv = max(10, int(self.state["settings"].get("interval_min") or 30))
        slot = (now.hour * 60 + now.minute) // iv
        return f"{now:%Y-%m-%d}|{iv}|{slot}"

    def precheck(self):
        pages = [p for p in self.store.data["pages"].values()
                 if p.get("enabled") and p.get("can_post") and not self.store.excluded(p["id"])]
        if not pages:
            return "chưa có Page nào bật đăng"
        if not any(self.store.rights_ok(p) and self.store.source_folder(p)[0] for p in pages):
            return "chưa Page nào có thư mục nguồn đã xác nhận quyền đăng"
        today = now_vn().strftime("%Y-%m-%d")
        cap = int(self.state["settings"].get("max_posts_per_page_day") or 0)
        if all(len(_today_posts(self.store, p["id"], today)) >= cap for p in pages if self.store.rights_ok(p)):
            return "mọi Page đã đủ chỉ tiêu hôm nay"
        return None

    def cycle_prompt(self):
        return ("Chu kỳ tự động: kiểm tra tổng quan, đăng bài cho các Page còn thiếu chỉ tiêu hôm nay theo đúng giới hạn, "
                "xử lý bài lỗi, cảnh báo vấn đề. Cuối cùng tóm tắt ngắn.")

    def context(self):
        s = self.state["settings"]
        return (f"Chỉ tiêu: tối đa {s['max_posts_per_page_day']} bài/Page/ngày, cách nhau ít nhất {s['min_gap_min']} phút, "
                f"khung giờ {s['active_from']}–{s['active_to']}, được phép tự đăng: {'có' if s['allow_publish'] else 'không (chỉ chuẩn bị + duyệt)'}.")

    # ------------------------------------------------------------------ công cụ
    def _check_publish(self, page_id: str) -> str | None:
        s = self.state["settings"]
        if not s.get("allow_publish"):
            return "Cài đặt agent đang tắt quyền tự đăng – chỉ được chuẩn bị/duyệt bài"
        page = self.store.data["pages"].get(page_id)
        if not page:
            return "Không có Page này"
        if not page.get("enabled"):
            return "Page đang tắt đăng bài"
        if self.store.excluded(page_id):
            return self.store.excluded(page_id)
        if not self.store.rights_ok(page):
            return "Người dùng chưa xác nhận quyền đăng video của thư mục nguồn Page này"
        now = now_vn()
        if not self._in_hours(now):
            return f"Ngoài khung giờ hoạt động {s['active_from']}–{s['active_to']}"
        posts = _today_posts(self.store, page_id, now.strftime("%Y-%m-%d"))
        cap = int(s.get("max_posts_per_page_day") or 0)
        if len(posts) >= cap:
            return f"Page đã đăng {len(posts)}/{cap} bài hôm nay – đủ chỉ tiêu"
        if posts:
            last = datetime.strptime(posts[-1], "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
            gap = (now - last).total_seconds() / 60
            if gap < int(s.get("min_gap_min") or 0):
                return f"Bài trước của Page đăng cách đây {int(gap)} phút – cần cách ít nhất {s['min_gap_min']} phút"
        return None

    def tools(self):
        def tong_quan():
            st = self.store
            today = now_vn().strftime("%Y-%m-%d")
            accs = []
            for a in st.public_accounts():
                exp = a.get("expires_at")
                accs.append({"id": a.get("id"), "ten": a.get("name"),
                             "token_con_ngay": round((exp - time.time()) / 86400, 1) if exp else "không rõ/không hết hạn"})
            pages = []
            for p in st.public_pages():
                src, rec, _why = self.store.source_folder(p)
                stats = self.folder_stats(str(src or ""), rec) if self.folder_stats else {}
                pages.append({
                    "page_id": p["id"], "ten": p.get("name"), "dang_duoc": bool(p.get("can_post")),
                    "bat": bool(p.get("enabled")), "thu_muc": p.get("folder") or "", "thu_muc_ton_tai": stats.get("exists"),
                    "so_video_trong_thu_muc": stats.get("videos"), "da_xac_nhan_quyen": self.store.rights_ok(p),
                    "gio_dang_co_dinh": p.get("times"), "giong_van": p.get("style"),
                    "da_dang_hom_nay": len(_today_posts(st, p["id"], today)),
                })
            counts = {}
            for q in st.data["queue"]:
                counts[q["status"]] = counts.get(q["status"], 0) + 1
            return {"tai_khoan": accs, "pages": pages, "hang_cho": counts}

        def xem_thu_muc(duong_dan: str = ""):
            p = Path(duong_dan).expanduser() if duong_dan else Path.home()
            if not p.is_dir():
                return {"loi": f"Không có thư mục {p}"}
            subs, n_mp4 = [], 0
            try:
                for f in sorted(p.iterdir())[:400]:
                    if f.is_dir() and not f.name.startswith((".", "$")):
                        try:
                            cnt = sum(1 for x in f.iterdir() if x.suffix.lower() in VIDEO_EXT)
                        except OSError:
                            cnt = None
                        subs.append({"ten": f.name, "duong_dan": str(f), "so_mp4": cnt})
                    elif f.suffix.lower() in VIDEO_EXT:
                        n_mp4 += 1
            except OSError as e:
                return {"loi": str(e)}
            return {"thu_muc": str(p), "so_mp4_o_day": n_mp4, "thu_muc_con": subs[:150]}

        def cai_dat_page(page_id: str, thu_muc: str | None = None, ca_thu_muc_con: bool | None = None,
                         bat: bool | None = None, giong_van: str | None = None, dong_them: str | None = None,
                         hashtag: str | None = None):
            st = self.store
            if page_id not in st.data["pages"]:
                return {"loi": "Không có Page này"}
            kw = {}
            if thu_muc is not None:
                if thu_muc and not Path(thu_muc).is_dir():
                    return {"loi": f"Thư mục không tồn tại: {thu_muc}"}
                if thu_muc != st.data["pages"][page_id].get("folder"):
                    kw["rights_ok"] = False          # đổi thư mục → người dùng phải xác nhận quyền lại
                kw["folder"] = thu_muc
            for k, v in (("recursive", ca_thu_muc_con), ("enabled", bat), ("style", giong_van),
                         ("extra_text", dong_them), ("hashtags", hashtag)):
                if v is not None:
                    kw[k] = v
            p = st.update_page(page_id, **kw)
            note = " Đã đổi thư mục → cần người dùng tick lại 'xác nhận quyền đăng' trong tab Facebook." if "rights_ok" in kw else ""
            return {"ok": True, "page": p.get("name"), "ghi_chu": note.strip()}

        def chuan_bi_bai(page_id: str, so_luong: int = 1, goi_y_san_pham: str = ""):
            n = max(1, min(int(so_luong or 1), 3))
            items = self.poster_factory().prepare(page_id, n, goi_y_san_pham or "")
            if not items:
                return {"ok": True, "ghi_chu": "Không còn video mới trong thư mục nguồn"}
            return {"ok": True, "bai": [_brief(i, True) for i in items]}

        def xem_hang_cho(trang_thai: str = ""):
            q = [i for i in self.store.data["queue"] if not trang_thai or i["status"] == trang_thai]
            q = sorted(q, key=lambda x: x.get("created", ""), reverse=True)[:25]
            return {"so_bai": len(q), "bai": [_brief(i, False) for i in q]}

        def sua_bai(item_id: str, tieu_de: str | None = None, noi_dung: str | None = None):
            kw = {k: v for k, v in (("title", tieu_de), ("caption", noi_dung)) if v is not None}
            if not kw:
                return {"loi": "Không có gì để sửa"}
            return {"ok": True, "bai": _brief(self.store.update_item(item_id, **kw), True)}

        def duyet_bai(item_id: str):
            from ..facebook.store import ST_APPROVED, ST_REVIEW, ST_ERROR
            it = self.store.get_item(item_id)
            if not it or it["status"] not in (ST_REVIEW, ST_ERROR):
                return {"loi": "Chỉ duyệt được bài đang 'Chờ duyệt' hoặc 'Lỗi'"}
            return {"ok": True, "bai": _brief(self.store.update_item(item_id, status=ST_APPROVED, error=""), False)}

        def dang_bai(item_id: str):
            from ..facebook.store import ST_DONE
            it = self.store.get_item(item_id)
            if not it:
                return {"loi": "Không có bài này"}
            why = self._check_publish(it["page_id"])
            if why:
                return {"loi": why}
            res = self.poster_factory().publish(item_id)
            ok = res["status"] == ST_DONE
            if ok:
                self.bump_today("posts")
            return {"ok": ok, "trang_thai": res["status"], "link": res.get("url"), "loi_dang": res.get("error") or None}

        def viet_lai(item_id: str, goi_y: str = ""):
            return {"ok": True, "bai": _brief(self.poster_factory().rewrite(item_id, goi_y or ""), True)}

        def xoa_khoi_hang_cho(item_id: str):
            self.store.remove_item(item_id)
            return {"ok": True, "ghi_chu": "Đã bỏ khỏi hàng chờ (file video trên máy vẫn giữ nguyên)"}

        def quet_lai_page():
            if not self.rescan_fn:
                return {"loi": "Không hỗ trợ"}
            return {"ok": True, "ket_qua": [self.rescan_fn(a["id"]) for a in self.store.public_accounts()]}

        S = {"type": "string"}
        B = {"type": "boolean"}
        return [
            Tool("tong_quan", "Tình hình: tài khoản (hạn token), các Page (thư mục, số video, xác nhận quyền, số bài đã đăng hôm nay), số bài trong hàng chờ theo trạng thái.", {}, tong_quan),
            Tool("xem_thu_muc", "Xem các thư mục con và số file .mp4 trong một thư mục trên máy (chỉ xem, không sửa/xóa). Bỏ trống để xem thư mục người dùng.",
                 {"duong_dan": S}, xem_thu_muc),
            Tool("cai_dat_page", "Đổi cài đặt một Page: thư mục nguồn, quét cả thư mục con, bật/tắt, giọng văn, dòng thêm cuối bài, hashtag. Không đổi được xác nhận quyền.",
                 {"page_id": S, "thu_muc": S, "ca_thu_muc_con": B, "bat": B, "giong_van": S, "dong_them": S, "hashtag": S},
                 cai_dat_page, ["page_id"]),
            Tool("chuan_bi_bai", "Lấy video chưa đăng (cũ nhất trước) từ thư mục nguồn của Page, AI xem video và viết nội dung, đưa vào hàng chờ. Tối đa 3 bài/lần.",
                 {"page_id": S, "so_luong": {"type": "integer"}, "goi_y_san_pham": S}, chuan_bi_bai, ["page_id"]),
            Tool("xem_hang_cho", "Danh sách bài trong hàng chờ (lọc theo trạng thái: 'Chờ duyệt', 'Đã duyệt – chờ đăng', 'Lỗi', 'Đã đăng').",
                 {"trang_thai": S}, xem_hang_cho),
            Tool("sua_bai", "Sửa tiêu đề/nội dung một bài trong hàng chờ.", {"item_id": S, "tieu_de": S, "noi_dung": S}, sua_bai, ["item_id"]),
            Tool("duyet_bai", "Duyệt bài (chuyển sang 'Đã duyệt – chờ đăng').", {"item_id": S}, duyet_bai, ["item_id"]),
            Tool("dang_bai", "Đăng ngay một bài lên Page (kiểm tra chỉ tiêu, giãn cách, khung giờ, quyền). Trả về link bài đăng.",
                 {"item_id": S}, dang_bai, ["item_id"]),
            Tool("viet_lai", "Cho AI xem lại video và viết lại nội dung, có thể kèm gợi ý.", {"item_id": S, "goi_y": S}, viet_lai, ["item_id"]),
            Tool("xoa_khoi_hang_cho", "Bỏ một bài khỏi hàng chờ (không xóa file).", {"item_id": S}, xoa_khoi_hang_cho, ["item_id"]),
            Tool("quet_lai_page", "Quét lại danh sách Page của các tài khoản Facebook đã kết nối.", {}, quet_lai_page),
        ]


def _brief(i: dict, full: bool) -> dict:
    d = {"item_id": i["id"], "page_id": i["page_id"], "file": i["file"], "trang_thai": i["status"],
         "tieu_de": i.get("title"), "loi": i.get("error") or None, "link": i.get("url") or None}
    d["noi_dung"] = i.get("caption") if full else (i.get("caption") or "")[:160]
    return d
