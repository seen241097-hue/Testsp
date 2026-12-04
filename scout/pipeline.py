"""Điều phối toàn bộ quy trình 4 bước, cô lập lỗi theo từng nguồn và ghi nhật ký."""
from __future__ import annotations

import os
import time
import traceback
from pathlib import Path
from typing import Callable

from . import dedupe, economics, matching, scoring, signals
from .paths import RES
from .paths import data_dir as user_data_dir
from . import auto_search
from . import fill as fill_mod
from .history import History, apply_history
from .keywords import expand_keywords
from .providers import CsvError, CsvProvider, NotConfigured, TikTokResearchProvider
from .sheets import records
from .sheets.backends import make_backend
from .sheets import lock
from .sheets.merge import merge_table
from .sheets.schema import ALL_TABS, CONFIG, LOG, MARKET, PRODUCTS, SOURCES, SUMMARY, VIDEOS
from .util import fmt_vn, now_vn, parse_kv, short_hash

SAMPLE_DIR = RES / "sample_data"
SAMPLE_LABEL = "Dữ liệu minh họa"


class RunLog:
    def __init__(self, run_id: str, progress: Callable[[dict], None] | None = None, user: str = ""):
        self.run_id = run_id
        self.user = user
        self.entries: list[dict] = []
        self.progress = progress or (lambda e: None)

    def add(self, source: str, result: str, attempts: int = 1, added=None, updated=None, detail: str = ""):
        e = {"time": now_vn(), "source": source, "result": result, "attempts": attempts,
             "added": added, "updated": updated, "detail": detail}
        self.entries.append(e)
        self.progress({"type": "log", **{k: (fmt_vn(v) if k == "time" else v) for k, v in e.items()}})

    def step(self, pct: int, msg: str):
        self.progress({"type": "step", "pct": pct, "msg": msg})

    def records(self) -> list[dict]:
        out = []
        for i, e in enumerate(self.entries, start=1):
            out.append({
                "ID dòng": f"{self.run_id}-{i:03d}", "Thời điểm": fmt_vn(e["time"]), "Lần chạy": self.run_id, "Người chạy": self.user,
                "Nguồn / bước": e["source"], "Kết quả": e["result"], "Số lần thử": e["attempts"],
                "Thêm mới": e["added"], "Cập nhật": e["updated"], "Chi tiết lỗi / ghi chú": e["detail"],
            })
        return out


def with_retry(log: RunLog, source: str, fn: Callable, attempts: int = 3, delay: float = 1.5):
    """Chạy fn có thử lại. Lỗi dữ liệu (CsvError) và thiếu cấu hình không thử lại. Trả về (kết quả, ok)."""
    errors = []
    for i in range(1, attempts + 1):
        try:
            res = fn()
            if errors:
                log.add(source, "THÀNH CÔNG SAU THỬ LẠI", i, detail="Lỗi trước đó: " + " | ".join(errors))
            return res, True
        except NotConfigured as e:
            log.add(source, "BỎ QUA", i, detail=str(e))
            return None, False
        except CsvError as e:
            log.add(source, "LỖI", i, detail=f"Lỗi dữ liệu: {e}")
            return None, False
        except Exception as e:  # noqa: BLE001 – cô lập lỗi từng nguồn
            if getattr(e, "no_retry", False):   # đã chạy lâu / bị dừng / hết tín dụng → không chạy lại
                log.add(source, "BỎ QUA" if type(e).__name__ == "Cancelled" else "LỖI", i,
                        detail=" | ".join(errors + [str(e)]))
                return None, False
            errors.append(f"lần {i}: {type(e).__name__}: {e}")
            if i < attempts:
                time.sleep(delay * i)
    log.add(source, "LỖI", attempts, detail=" | ".join(errors))
    return None, False


def run_pipeline(cfg: dict, backend=None, progress: Callable[[dict], None] | None = None,
                 data_dir: str | Path | None = None, history: History | None = None, ai_transport=None,
                 videos_in: list | None = None, comments_in: list | None = None) -> dict:
    """videos_in: video người dùng đã chọn ở tab Tìm video → bỏ qua bước tìm video, phân tích luôn."""
    run = cfg.get("run", {})
    # mã lần chạy bắt đầu bằng thời điểm (đến phần nghìn giây) → sắp xếp "mới nhất trên cùng" luôn đúng
    run_id = now_vn().strftime("%Y%m%d-%H%M%S%f")[:-3] + "-" + short_hash(str(time.time()), n=4)
    user = (run.get("user") or os.environ.get("SCOUT_USER") or "").strip() or "Chưa đặt tên"
    log = RunLog(run_id, progress, user)
    mode = run.get("mode", "sample")
    mode_label = {"sample": "Dữ liệu minh họa", "auto": "tự tìm", "live": "nhập tay / API"}.get(mode, mode)
    log.step(2, f"Bắt đầu lần chạy {run_id} của {user} (chế độ {mode_label})")
    hide_seen = bool(run.get("hide_seen", mode == "auto"))

    # Mở bảng tính trước: lịch sử chung (để lọc trùng giữa các nhân viên) nằm trong đó
    sink_ok = True
    try:
        backend = backend or make_backend(cfg)
    except Exception as e:  # noqa: BLE001
        # Chưa cấu hình xong Google Sheets → vẫn lưu kết quả ra file Excel để không mất lần chạy
        try:
            backend = make_backend(cfg, override="xlsx")
            log.add("Kết nối Google Sheets", "BỎ QUA",
                    detail=f"{e} → đã lưu tạm ra file Excel. Vào Cài đặt để chọn file service account và dán link Google Sheets.")
        except Exception as e2:  # noqa: BLE001
            log.add("Kết nối bảng tính", "LỖI", detail=f"{type(e).__name__}: {e}; Excel: {e2}")
            backend, sink_ok = None, False
    shared = bool(getattr(backend, "shared", False))
    if history is not None:
        hist = history
    elif mode != "sample":
        hist = History(backend=backend if shared else None)
        if hist.pull_error:
            log.add("Đọc lịch sử chung trên Sheets", "LỖI", detail=hist.pull_error + " – tạm dùng lịch sử trên máy này")
        elif shared:
            log.add("Đọc lịch sử chung trên Sheets", "OK", added=len(hist.data["products"]),
                    detail=f"{len(hist.data['products'])} sản phẩm đã được cả nhóm tìm trước đó")
    else:
        hist = None

    # ---------- Bước 1: từ khóa + video ----------
    kws = expand_keywords(run.get("keywords", []), cfg)
    miss = [k["vi"] for k in kws if k["missing"]]
    log.add("Từ khóa Việt → Trung", "OK", detail="; ".join(f"{k['vi']} → {k['zh'] or '?'}" for k in kws)
            + (f" | Chưa dịch đủ: {', '.join(miss)} – bổ sung [keyword_map]" if miss else ""))

    folder = Path(data_dir) if data_dir else (SAMPLE_DIR if mode == "sample" else user_data_dir() / cfg.get("input", {}).get("manual_dir", "input"))
    csvp = CsvProvider(folder, SAMPLE_LABEL if mode == "sample" else "Nhập tay")
    platforms = set(run.get("platforms", ["tiktok_vn", "douyin"]))
    categories = {c.strip().lower() for c in run.get("categories", []) if c.strip()}
    failed: set[str] = set()

    fill = bool(run.get("fill_missing")) and mode == "auto"
    log.step(10, "Bước 1: đọc video" if not fill else "Đọc sản phẩm còn thiếu link 1688 từ bảng tính")
    videos = []
    res, ok = ([], False) if fill else with_retry(log, f"Video – CSV ({folder.name}/videos.csv)", csvp.videos)
    if ok:
        videos += res or []
        log.add(f"Video – CSV ({folder.name}/videos.csv)", "OK", added=len(res or []),
                detail="TikTok VN + Douyin nhập tay" if res else "Không có file hoặc file rỗng")
    if mode == "live" and "tiktok_vn" in platforms:
        tt = TikTokResearchProvider()
        for kw in run.get("keywords", []):
            res, ok = with_retry(log, f"TikTok Research API – '{kw}'",
                                 lambda kw=kw: tt.search(kw, int(run.get("days_back", 30))))
            if ok:
                known = {v.id for v in videos}
                new = [v for v in res if v.id not in known]
                videos += new
                log.add(f"TikTok Research API – '{kw}'", "OK", added=len(new))
            elif tt.configured:
                failed.add("tiktok_api")
        mapping = csvp.video_products()
        for v in videos:
            m = mapping.get(v.url)
            if m:
                v.product_name = v.product_name or m.get("product_name", "")
                v.product_key = v.product_key or m.get("product_key", "")
                v.model_code = v.model_code or m.get("model_code", "")
                v.features = v.features or parse_kv(m.get("features"))
                v.variant = v.variant or parse_kv(m.get("variant"))
                v.product_timestamp = v.product_timestamp or m.get("product_timestamp", "")
    if videos_in is not None:
        known = {v.id for v in videos}
        videos += [v for v in videos_in if v.id not in known]
        auto_comments = list(comments_in or [])
        log.add("Video đã chọn ở tab Tìm video", "OK", added=len(videos_in),
                detail=f"{sum(v.platform == 'tiktok_vn' for v in videos_in)} TikTok · "
                       f"{sum(v.platform == 'douyin' for v in videos_in)} Douyin")
    elif mode == "auto" and not fill:
        log.step(12, "Bước 1: tự tìm video TikTok VN / Douyin")
        found, auto_comments = auto_search.search_videos(cfg, kws, platforms, log, with_retry,
                                                         hook=lambda l, t: log.step(12, f"Bước 1 – {l}: {t}"))
        known = {v.id for v in videos}
        videos += [v for v in found if v.id not in known]
    else:
        auto_comments = []
    if "douyin" in platforms and mode == "live":
        log.add("Douyin", "BỎ QUA", detail="Không có API tìm kiếm công khai cho bên thứ ba – nhập link/số liệu vào videos.csv")

    videos = [v for v in videos if v.platform in platforms or v.platform not in ("tiktok_vn", "douyin")]
    if categories and videos_in is None and mode != "auto":   # chế độ tự tìm: ngành hàng = từ khóa
        videos = [v for v in videos if not v.category or v.category.strip().lower() in categories]

    log.step(25, "Bước 1: phân tích bình luận và chỉ số")
    comments, ok = with_retry(log, "Bình luận – CSV", lambda: csvp.comments(videos))
    comments = (comments or []) + auto_comments
    if mode == "live" and "tiktok_vn" in platforms:
        tt = TikTokResearchProvider()
        if tt.configured:
            for v in [v for v in videos if v.data_label == "TikTok Research API"][:50]:
                res, ok2 = with_retry(log, f"TikTok bình luận {v.id}", lambda v=v: tt.comments(v), attempts=2)
                comments = (comments or []) + (res or [])
    signals.analyze_comments(videos, comments or [])
    for v in videos:
        signals.compute_metrics(v)
        signals.apply_filter(v, cfg)
    if mode == "auto":
        log.step(30, "Bước 1: nhận diện sản phẩm trong video")
        auto_search.identify_products(videos, cfg, hist, log, with_retry, transport=ai_transport)
    products, unassigned = dedupe.group_videos(videos, cfg)
    log.add("Gộp video theo mẫu sản phẩm", "OK", added=len(products),
            detail=f"{len(videos)} video → {len(products)} mẫu; {len(unassigned)} video chưa gán sản phẩm"
                   + (" (điền video_products.csv)" if unassigned and mode != "auto" else ""))
    seen: list = []
    if fill:
        if backend is None:
            raise RuntimeError("Chưa kết nối được bảng tính để đọc sản phẩm còn thiếu link")
        products = fill_mod.pending_products(backend, hist)
        videos = [v for p in products for v in p.videos]
        for v in videos:
            signals.compute_metrics(v)
            signals.apply_filter(v, cfg)
        log.add("Sản phẩm còn thiếu link 1688", "OK" if products else "BỎ QUA", added=len(products),
                detail=", ".join(p.name for p in products[:10]) + ("…" if len(products) > 10 else "")
                if products else "Mọi sản phẩm trên bảng tính đều đã có link 1688 (hoặc đã bị loại vì điều kiện)")
    elif hist is not None:
        products, seen = apply_history(products, hist, cfg, hide_seen, user)
        n_old = sum(1 for p in products if not p.is_new) + len(seen)
        log.add("Lọc trùng với các lần trước", "OK", added=sum(1 for p in products if p.is_new),
                detail=f"{n_old} sản phẩm đã gặp trước đó"
                       + (f" → đã loại khỏi lần chạy này: {', '.join(f'{p.name} ({p.first_finder or "?"} tìm)' for p in seen[:8])}" + ("…" if len(seen) > 8 else "")
                          if seen and hide_seen else " (cập nhật dòng cũ, không tạo dòng mới)" if n_old else ""))
        seen_vids = {v.id for p in seen for v in p.videos}
        videos = [v for v in videos if v.id not in seen_vids]
    if mode == "auto":
        log.step(38, "Bước 2–3: tự tìm nguồn 1688 và listing Shopee")
        auto_offers, auto_listings = auto_search.search_sources_and_market(products, cfg, log, with_retry,
                                                                            transport=ai_transport)
    else:
        auto_offers, auto_listings = [], []

    # ---------- Bước 2: 1688 ----------
    log.step(40, "Bước 2: đối chiếu nguồn 1688")
    offers, ok = with_retry(log, "Nguồn 1688 – CSV", csvp.offers)
    if not ok:
        failed.add("1688")
    offers = (offers or []) + auto_offers
    if mode != "auto":
        for p in products:
            p.sourced = True             # chế độ CSV: nguồn do người dùng tự nhập
    orphans = matching.link_offers(products, offers)
    pmap = {p.id: p for p in products}
    for o in offers:
        if o.product_id:
            pmap[o.product_id].sources.append(o)
    for p in products:
        matching.evaluate_offers(p, cfg)
    if ok:
        log.add("Nguồn 1688 – CSV", "OK", added=len(offers),
                detail=f"{len(offers) - len(orphans)} dòng gắn được sản phẩm"
                       + (f"; {len(orphans)} dòng không khớp link_to: " + ", ".join(o.link_to for o in orphans[:5]) if orphans else ""))
    if mode == "live":
        log.add("1688 Open API / tìm bằng ảnh", "BỎ QUA",
                detail="Cần tài khoản 1688 Open Platform hoặc nhà cung cấp dữ liệu được phép – hiện dùng nguon_1688.csv")

    # ---------- Bước 3: thị trường VN ----------
    log.step(55, "Bước 3: thị trường Việt Nam")
    listings, ok = with_retry(log, "Shopee/TikTok Shop – CSV", csvp.listings)
    if not ok:
        failed.add("thi_truong")
    listings = (listings or []) + auto_listings
    l_orphans = matching.link_offers(products, listings)
    for l in listings:
        if l.product_id:
            pmap[l.product_id].listings.append(l)
    if ok:
        log.add("Shopee/TikTok Shop – CSV", "OK", added=len(listings),
                detail=f"{len(listings) - len(l_orphans)} listing gắn được sản phẩm")
    for p in products:
        scoring.assess_market(p)
        economics.compute(p, cfg)
        scoring.score_product(p, cfg)
        scoring.decide(p, cfg)
    products.sort(key=lambda p: -p.score)
    if hist is not None:
        for p in products + seen:
            hist.record(p, run_id, user)
            info = hist.info(p.id)
            p.times_seen = info.get("times_seen", 1)
            p.finders = list(info.get("finders", p.finders))
            p.first_finder = info.get("first_finder") or p.first_finder

    # ---------- Bước 4: đồng bộ ----------
    log.step(70, "Bước 4: đồng bộ bảng tính")
    locked = False
    if backend is not None and shared:
        try:
            note = lock.acquire(backend, user, run_id, on_wait=lambda m: log.step(70, m))
            locked = True
            if note:
                log.add("Khóa ghi bảng tính", "BỎ QUA", detail=note)
        except Exception as e:  # noqa: BLE001
            log.add("Khóa ghi bảng tính", "LỖI", detail=f"{type(e).__name__}: {e} – vẫn ghi tiếp")
    if hist is not None:
        try:
            err = hist.save()
            if err:
                log.add("Lưu lịch sử chung lên Sheets", "LỖI", detail=err + " – lịch sử vẫn được lưu trên máy này")
        except OSError as e:
            log.add("Lưu lịch sử sản phẩm", "LỖI", detail=str(e))

    failed_upstream = sorted(failed & {"1688", "thi_truong"})
    if failed_upstream:
        log.add("Sản phẩm đề xuất", "BỎ QUA",
                detail="Giữ nguyên điểm/trạng thái/chi phí lần trước vì nguồn lỗi: " + ", ".join(failed_upstream))
    tab_records = {
        SUMMARY.name: [] if failed_upstream else [records.summary_record(p, run_id, user) for p in products],
        PRODUCTS.name: [records.product_record(p, cfg, failed_upstream, user) for p in products],
        CONFIG.name: records.config_records(cfg, kws),
        VIDEOS.name: [records.video_record(v, user) for v in videos],
        SOURCES.name: [r for p in products for r in records.source_records(p, user)],
        MARKET.name: [records.listing_record(l, user) for l in listings],
    }
    sync_stats = {}
    if backend is not None:
        for i, (name, recs) in enumerate(tab_records.items()):
            log.step(72 + i * 5, f"Ghi tab {name}")
            if name == SOURCES.name and "1688" in failed:
                continue
            if name == MARKET.name and "thi_truong" in failed:
                continue

            def _sync(name=name, recs=recs):
                tab = ALL_TABS[name]
                h, rows = backend.read(name)
                headers, new_rows, st = merge_table(tab, h, rows, recs)
                backend.write(tab, headers, new_rows)
                return st
            st, ok = with_retry(log, f"Ghi tab {name}", _sync, attempts=3)
            if ok:
                sync_stats[name] = st
                log.add(f"Ghi tab {name}", "OK", added=st["added"], updated=st["updated"],
                        detail=f"{st['unchanged']} dòng không đổi, tổng {st['total']} dòng")
            else:
                sink_ok = False
        log.step(97, "Ghi nhật ký")

        def _sync_log():
            h, rows = backend.read(LOG.name)
            headers, new_rows, st = merge_table(LOG, h, rows, log.records())
            backend.write(LOG, headers, new_rows)
            backend.finalize()
            return st
        st, ok = with_retry(log, "Ghi tab NHẬT KÝ", _sync_log)
        sink_ok = sink_ok and ok
    if locked:
        lock.release(backend, run_id)

    summary = {
        "run_id": run_id, "mode": mode, "location": backend.location() if backend else None, "sink_ok": sink_ok,
        "videos": len(videos), "products": len(products), "seen_skipped": [p.name for p in seen], "user": user,
        "seen_detail": [{"name": p.name, "finder": p.first_finder, "first_seen": p.first_seen} for p in seen], "offers": len(offers), "listings": len(listings),
        "errors": [e for e in log.entries if e["result"] in ("LỖI",)],
        "skipped": [e for e in log.entries if e["result"] == "BỎ QUA"],
        "sync": sync_stats,
        "top": [{"id": p.id, "name": p.name, "status": p.status, "score": p.score,
                 "landed": p.economics.get("landed_cost"), "price": p.expected_price,
                 "cpa": (p.economics.get("scenarios", {}).get("co_so") or {}).get("breakeven_cpa"),
                 "reason": p.reason} for p in products],
        "products_obj": products,
    }
    log.step(100, "Hoàn tất")
    return summary


def safe_run(cfg, **kw) -> dict:
    try:
        return run_pipeline(cfg, **kw)
    except Exception as e:  # noqa: BLE001
        return {"fatal": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}
