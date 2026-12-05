"""Agent Tìm kiếm: tự chọn từ khóa theo ngách của shop, tìm video TikTok/Douyin, tìm nguồn 1688, chấm điểm,
đổ kết quả về Google Sheets và báo cáo sản phẩm đáng test.

Giới hạn trong code (bảo vệ tín dụng Apify): số lượt chạy/ngày, số từ khóa/lượt, số sản phẩm/lượt.
"""
from __future__ import annotations

from ..util import fmt_vn, now_vn
from .core import Agent, Tool, parse_times

ROLE = (
    "Nhiệm vụ: quản lý việc TÌM VIDEO và TÌM SẢN PHẨM đáng nhập về bán.\n"
    "- Ngách sản phẩm của shop nằm trong cài đặt 'chủ đề' và ghi nhớ của người dùng.\n"
    "- Mỗi chu kỳ: xem lịch sử (sản phẩm đã tìm, từ khóa đã chạy gần đây) để KHÔNG lặp lại; chọn từ khóa mới, cụ thể "
    "(tiếng Việt, kiểu người mua tìm trên TikTok, ví dụ 'túi đeo chéo nữ mini' thay vì 'túi'); chạy tim_san_pham; "
    "nếu còn sản phẩm thiếu link 1688 thì chạy bo_sung_link_1688.\n"
    "- Mỗi lượt tìm tốn tín dụng Apify: dùng đúng giới hạn, không chạy thừa.\n"
    "- Báo cáo: các sản phẩm 'Ưu tiên test' / 'Test nhỏ' kèm điểm, giá nhập, giá bán dự kiến, CPA hòa vốn và lý do; "
    "lỗi nếu có (ví dụ hết tín dụng Apify) và cách xử lý. Kết quả chi tiết đã nằm trong Google Sheets."
)


class SearchAgent(Agent):
    id = "tim_kiem"
    name = "Agent Tìm kiếm"
    role = ROLE
    default_settings = {
        "enabled": False, "times": "08:00", "topics": "", "keywords_per_run": 2, "max_runs_per_day": 2,
        "platforms": ["tiktok_vn", "douyin"], "days_back": 30, "max_products": 8, "fill_missing": True,
    }

    def __init__(self, run_products=None, run_videos=None, history=None, conditions=None, **kw):
        self.run_products = run_products     # hàm(params) -> tóm tắt lượt chạy (giống nút "Chạy phân tích")
        self.run_videos = run_videos         # hàm(keyword, platforms, days_back) -> danh sách thẻ video
        self.history = history               # hàm() -> dict lịch sử sản phẩm
        self.conditions = conditions         # hàm() -> điều kiện sản phẩm
        super().__init__(**kw)
        self.state.setdefault("keywords", [])
        self.state.setdefault("last_summary", None)

    # ------------------------------------------------------------------ lịch
    def due(self, now=None):
        now = now or now_vn()
        hm = now.strftime("%H:%M")
        past = [t for t in parse_times(self.state["settings"].get("times")) if t <= hm]
        return f"{now:%Y-%m-%d}|{past[-1]}" if past else None

    def precheck(self):
        s = self.state["settings"]
        if not str(s.get("topics") or "").strip() and not self.state["notes"]:
            return "chưa đặt chủ đề/ngách sản phẩm (Cài đặt agent → Chủ đề)"
        if self.count_today("runs") >= int(s.get("max_runs_per_day") or 0):
            return "đã dùng hết số lượt tìm hôm nay"
        return None

    def cycle_prompt(self):
        return ("Chu kỳ tự động hằng ngày: chọn từ khóa mới theo ngách, tìm sản phẩm, bổ sung link 1688 còn thiếu, "
                "rồi báo cáo các sản phẩm đáng test.")

    def context(self):
        s = self.state["settings"]
        used = self.count_today("runs")
        return (f"Chủ đề/ngách: {s.get('topics') or '(chưa đặt)'}\n"
                f"Giới hạn: {s['max_runs_per_day']} lượt tìm/ngày (đã dùng {used}), tối đa {s['keywords_per_run']} từ khóa/lượt, "
                f"{s['max_products']} sản phẩm/lượt; nền tảng {', '.join(s['platforms'])}; video trong {s['days_back']} ngày gần nhất.")

    # ------------------------------------------------------------------ công cụ
    def _budget(self) -> str | None:
        s = self.state["settings"]
        if self.count_today("runs") >= int(s.get("max_runs_per_day") or 0):
            return f"Đã dùng hết {s['max_runs_per_day']} lượt tìm hôm nay (giới hạn để tiết kiệm tín dụng Apify)"
        return None

    def tools(self):
        def lich_su(so_luong: int = 30):
            prods = (self.history() if self.history else {}) or {}
            rows = sorted(prods.values(), key=lambda h: h.get("last_seen", ""), reverse=True)[:max(1, min(int(so_luong), 80))]
            kws = self.state["keywords"][-40:]
            return {"tong_san_pham_da_tim": len(prods),
                    "san_pham_gan_day": [{"ten": h.get("name"), "nhom": h.get("category"), "lan_cuoi": h.get("last_seen"),
                                          "nguoi_tim": h.get("first_finder"), "co_nguon_1688": h.get("sourced")} for h in rows],
                    "tu_khoa_agent_da_chay": kws}

        def tim_video(tu_khoa: str, so_video: int = 15):
            why = self._budget()
            if why:
                return {"loi": why}
            s = self.state["settings"]
            cards = self.run_videos(tu_khoa, s["platforms"], int(s["days_back"]))
            self.bump_today("runs")
            self._remember_kw(tu_khoa, "video")
            cards = sorted(cards, key=lambda c: c.get("views") or 0, reverse=True)[:max(1, min(int(so_video), 30))]
            return {"so_video": len(cards), "video": [{
                "nen_tang": c.get("platform"), "link": c.get("url"), "mo_ta": (c.get("caption") or "")[:120],
                "luot_xem": c.get("views"), "xem_moi_ngay": round(c.get("views_per_day") or 0),
                "ngay_dang": c.get("posted"), "san_pham_da_biet": (c.get("product") or {}).get("name")} for c in cards]}

        def tim_san_pham(tu_khoa: list[str], so_san_pham: int | None = None):
            why = self._budget()
            if why:
                return {"loi": why}
            s = self.state["settings"]
            kws = [k.strip() for k in (tu_khoa if isinstance(tu_khoa, list) else str(tu_khoa).split(",")) if k.strip()]
            kws = kws[:int(s["keywords_per_run"])]
            if not kws:
                return {"loi": "Chưa có từ khóa"}
            n = max(1, min(int(so_san_pham or s["max_products"]), int(s["max_products"])))
            summ = self.run_products({"keywords": kws, "platforms": s["platforms"], "days_back": s["days_back"],
                                      "max_products": n, "mode": "auto", "hide_seen": True})
            self.bump_today("runs")
            for k in kws:
                self._remember_kw(k, "sản phẩm")
            return self._digest(summ)

        def bo_sung_link_1688(so_san_pham: int = 5):
            why = self._budget()
            if why:
                return {"loi": why}
            n = max(1, min(int(so_san_pham or 5), int(self.state["settings"]["max_products"])))
            summ = self.run_products({"fill_missing": True, "max_products": n, "mode": "auto",
                                      "platforms": self.state["settings"]["platforms"]})
            self.bump_today("runs")
            return self._digest(summ)

        def xem_dieu_kien():
            return {"dieu_kien": self.conditions() if self.conditions else {}}

        def ket_qua_gan_nhat():
            return self.state.get("last_summary") or {"ghi_chu": "Chưa có lượt chạy nào của agent"}

        S = {"type": "string"}
        return [
            Tool("lich_su", "Sản phẩm đã tìm gần đây (cả nhóm, từ Google Sheets chung) và từ khóa agent đã chạy – dùng để tránh lặp.",
                 {"so_luong": {"type": "integer"}}, lich_su),
            Tool("tim_video", "Tìm video TikTok VN/Douyin cho MỘT từ khóa (không phân tích sản phẩm). Tốn 1 lượt tìm.",
                 {"tu_khoa": S, "so_video": {"type": "integer"}}, tim_video, ["tu_khoa"]),
            Tool("tim_san_pham", "Chạy phân tích đầy đủ: tìm video → nhận diện sản phẩm → tìm nguồn 1688 → thị trường VN → chấm điểm → ghi Google Sheets. Tốn 1 lượt tìm. Có thể mất 3–10 phút.",
                 {"tu_khoa": {"type": "array", "items": S}, "so_san_pham": {"type": "integer"}}, tim_san_pham, ["tu_khoa"]),
            Tool("bo_sung_link_1688", "Tìm nguồn 1688 cho các sản phẩm đã có nhưng còn thiếu link. Tốn 1 lượt tìm.",
                 {"so_san_pham": {"type": "integer"}}, bo_sung_link_1688),
            Tool("xem_dieu_kien", "Điều kiện sản phẩm người dùng đặt (kích thước, giá, số ngăn, chất liệu).", {}, xem_dieu_kien),
            Tool("ket_qua_gan_nhat", "Tóm tắt lượt tìm sản phẩm gần nhất của agent.", {}, ket_qua_gan_nhat),
        ]

    def _remember_kw(self, kw: str, kind: str):
        self.state["keywords"].append({"tu_khoa": kw, "loai": kind, "luc": fmt_vn(now_vn())})
        self.state["keywords"] = self.state["keywords"][-200:]

    def _digest(self, summ: dict | None) -> dict:
        if not summ:
            return {"loi": "Không có kết quả"}
        if summ.get("fatal"):
            return {"loi": summ["fatal"]}
        d = {"so_video": summ.get("videos"), "so_san_pham": summ.get("products"), "noi_luu": summ.get("location"),
             "bo_qua_vi_da_tim_truoc": len(summ.get("seen_skipped") or []),
             "san_pham": [{k: t.get(k) for k in ("name", "status", "score", "landed", "price", "cpa", "reason")}
                          for t in (summ.get("top") or [])[:15]],
             "loi": [f"{e.get('source')}: {e.get('detail') or ''}"[:200] for e in (summ.get("errors") or [])][:6] or None}
        self.state["last_summary"] = {**d, "luc": fmt_vn(now_vn())}
        return d
