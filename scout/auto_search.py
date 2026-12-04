"""Chế độ tự tìm: từ khóa → video TikTok VN/Douyin → nhận diện sản phẩm → 1688 → Shopee.

Nguồn dữ liệu: Apify (APIFY_TOKEN). Nhận diện sản phẩm: Claude API (ANTHROPIC_API_KEY, khuyến nghị).
Không có khóa AI: video được gom theo từ khóa (mỗi từ khóa một nhóm) và ghi rõ "chưa nhận diện mẫu".
"""
from __future__ import annotations

import re

from . import ai
from . import conditions as cnd
from .keywords import to_chinese
from .models import Comment, Product, Video
from .providers import apify
from .util import parse_kv, strip_accents


def douyin_window(days: int) -> str:
    """Khoảng thời gian tìm trên Douyin: lấy rộng hơn một chút, app tự lọc theo số ngày bạn chọn."""
    if days <= 1:
        return "day"
    if days <= 7:
        return "week"
    return "halfYear"


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", strip_accents(s).lower()).strip("-")[:40]


def _limits(cfg):
    a = cfg.get("auto", {})
    return (int(a.get("videos_per_keyword", 30)), int(a.get("comments_per_video", 20)),
            int(a.get("max_products_per_run", 10)), int(a.get("offers_per_product", 8)),
            int(a.get("listings_per_product", 10)))


def search_videos(cfg, keyword_rows, platforms, log, with_retry, hook=None, cancel=None):
    """Tìm video cho mọi (từ khóa × nền tảng) SONG SONG. hook(nhãn, trạng thái) để báo tiến độ; cancel: Event để dừng."""
    from concurrent.futures import ThreadPoolExecutor
    from .signals import days_needed
    a = cfg.get("auto", {})
    n_vid, n_cmt, *_ = _limits(cfg)
    days = days_needed(cfg)

    def tiktok(kw):
        t = a.get("tiktok", {})
        src = f"Apify TikTok VN – '{kw['vi']}'"
        label = f"TikTok · {kw['vi']}"
        apify.set_progress(hook, cancel, label)
        if hook:
            hook(label, "đang khởi chạy…")
        items, ok = with_retry(log, src, lambda: apify.run_actor(
            t.get("actor", "clockworks/tiktok-scraper"),
            apify.fill(t.get("input", {}), query=kw["vi"], limit=n_vid, comments=n_cmt, days=days)))
        vids, cmts, ds_jobs = [], [], []
        if not ok:
            if hook:
                hook(label, "lỗi – xem chi tiết bên dưới")
            return vids, cmts
        for it in items:
            v = apify.map_video(it, "tiktok_vn", kw["vi"], kw["vi"])
            if not v:
                continue
            vids.append(v)
            inline = it.get("comments") if isinstance(it.get("comments"), list) else None
            dsurl = it.get("commentsDatasetURL") or it.get("commentsDatasetUrl")
            if inline:
                cmts += [Comment(v.id, c.get("text", "")) for c in inline if isinstance(c, dict)]
            elif dsurl and n_cmt:
                ds_jobs.append((v.id, dsurl))
        if ds_jobs:
            if hook:
                hook(label, f"đang tải bình luận của {len(ds_jobs)} video…")
            with ThreadPoolExecutor(max_workers=8) as ex:
                for vid, res in zip([j[0] for j in ds_jobs], ex.map(lambda j: _safe_fetch(j[1]), ds_jobs)):
                    cmts += [Comment(vid, c.get("text", "")) for c in res if isinstance(c, dict)]
        log.add(src, "OK", added=len(vids), detail=f"{len(items)} kết quả, {len(vids)} video, {len(cmts)} bình luận")
        if hook:
            hook(label, f"xong · {len(vids)} video")
        return vids, cmts

    def douyin(kw):
        src = f"Apify Douyin – '{kw['zh'] or kw['vi']}'"
        label = f"Douyin · {kw['zh'] or kw['vi']}"
        apify.set_progress(hook, cancel, label)
        if not kw["zh"]:
            log.add(src, "BỎ QUA", detail="Chưa có từ khóa tiếng Trung – bổ sung [keyword_map] trong cấu hình")
            if hook:
                hook(label, "bỏ qua – chưa dịch được từ khóa")
            return [], []
        if hook:
            hook(label, "đang khởi chạy…")
        d = a.get("douyin", {})
        d_input = apify.fill(d.get("input", {}), query=kw["zh"], limit=n_vid, days=days, publish=douyin_window(days))
        if d_input.get("publishTime") == "month":
            # "month" của actor chỉ giữ 30 ngày trong kết quả 6 tháng → rất ít video; lọc ngày do app tự làm
            d_input["publishTime"] = douyin_window(days)
        items, ok = with_retry(log, src, lambda: apify.run_actor(
            d.get("actor", "khadinakbar/douyin-search-scraper"), d_input))
        if not ok:
            if hook:
                hook(label, "lỗi – xem chi tiết bên dưới")
            return [], []
        vs = [v for v in (apify.map_video(it, "douyin", kw["vi"], kw["vi"]) for it in items) if v]
        if vs:
            log.add(src, "OK", added=len(vs), detail=f"{len(items)} kết quả, {len(vs)} video Douyin")
        else:
            log.add(src, "BỎ QUA", added=0,
                    detail=f"Douyin trả về {len(items)} kết quả nhưng không có video dùng được cho từ khóa "
                           f"'{kw['zh']}' – thử từ khóa tiếng Trung khác (mục [keyword_map])")
        if hook:
            hook(label, f"xong · {len(vs)} video")
        return vs, []

    jobs = []
    for kw in keyword_rows:
        if "tiktok_vn" in platforms:
            jobs.append((tiktok, kw))
        if "douyin" in platforms:
            jobs.append((douyin, kw))
    videos: list[Video] = []
    comments: list[Comment] = []
    if jobs:
        with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as ex:
            for vs, cs in ex.map(lambda j: j[0](j[1]), jobs):     # giữ đúng thứ tự từ khóa / nền tảng
                videos += vs
                comments += cs
    uniq = {}
    for v in videos:
        uniq.setdefault(v.id, v)
    return list(uniq.values()), comments


def _safe_fetch(url):
    try:
        return apify.fetch_dataset_url(url)
    except Exception:  # noqa: BLE001 – thiếu bình luận một video không làm hỏng lần tìm
        return []


def _apply_ident(v: Video, d: dict):
    v.product_name = d.get("product_name_vi") or d.get("product_name") or ""
    v.product_key = d.get("canonical_key") or d.get("product_key") or ""
    v.model_code = d.get("model_code") or ""
    feats = d.get("features") or {}
    v.features = parse_kv("; ".join(f"{k}={val}" for k, val in feats.items())) if isinstance(feats, dict) else {}
    var = d.get("variant") or {}
    v.variant = parse_kv("; ".join(f"{k}={val}" for k, val in var.items())) if isinstance(var, dict) else {}
    v.zh_query = d.get("zh_query") or ""
    v.vi_query = d.get("vi_query") or ""


def identify_products(videos, cfg, hist, log, with_retry, transport=None):
    """Gán sản phẩm cho video chưa có. Dùng lịch sử (không gọi AI lại cho video đã gặp)."""
    todo = []
    reused = 0
    for v in videos:
        if v.product_key or v.features or v.product_name:
            continue
        cached = hist.video_cache(v.id) if hist else None
        if cached is not None:
            if cached.get("product_id"):
                _apply_ident(v, {"product_name_vi": cached.get("product_name"), "canonical_key": cached.get("product_key"),
                                 "model_code": cached.get("model_code"), "features": cached.get("features"),
                                 "variant": cached.get("variant"), "zh_query": cached.get("zh_query"),
                                 "vi_query": cached.get("vi_query")})
                v.product_key = v.product_key or cached["product_id"]
            reused += 1
            continue
        todo.append(v)
    if reused:
        log.add("Nhận diện sản phẩm – dùng lại lịch sử", "OK", added=reused, detail="Video đã gặp ở lần trước, không gọi AI lại")
    if not todo:
        return
    if not ai.configured(cfg) and transport is None:
        for v in todo:
            zh, _ = to_chinese(v.keyword, cfg)
            v.product_key = "kw-" + _slug(v.keyword)
            v.product_name = f"Nhóm '{v.keyword}' (chưa nhận diện mẫu)"
            v.zh_query, v.vi_query = zh, v.keyword
        log.add("Nhận diện sản phẩm (AI)", "BỎ QUA", added=len(todo),
                detail="Chưa có khóa AI (Gemini miễn phí hoặc Claude) – gom video theo từ khóa; nên thêm khóa AI để tách đúng từng mẫu")
        return
    batch = int(cfg.get("ai", {}).get("batch_size", 15))
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        payload = [{"i": j, "platform": v.platform, "caption": v.description[:500], "keyword": v.keyword}
                   for j, v in enumerate(chunk)]
        res, ok = with_retry(log, f"Nhận diện sản phẩm (AI) lô {i // batch + 1}",
                             lambda p=payload: ai.identify_videos(p, cfg, transport=transport), attempts=2)
        if not ok:
            continue
        by_i = {r.get("i"): r for r in res if isinstance(r, dict)}
        n_prod = 0
        for j, v in enumerate(chunk):
            r = by_i.get(j)
            if r and r.get("is_product"):
                _apply_ident(v, r)
                n_prod += 1
            elif hist:
                hist.remember_non_product(v.id)
        log.add(f"Nhận diện sản phẩm (AI) lô {i // batch + 1}", "OK", added=n_prod,
                detail=f"{len(chunk)} video, {n_prod} có sản phẩm rõ ràng")


def product_queries(p: Product, cfg) -> tuple[str, str]:
    zh = next((v.zh_query for v in p.videos if v.zh_query), "")
    vi = next((v.vi_query for v in p.videos if v.vi_query), "")
    if not zh:
        zh, _ = to_chinese(p.name, cfg)
    return zh or p.name, vi or p.name


def _prelim(p: Product) -> float:
    from .signals import intent_ratio
    vpd = max((v.views_per_day or 0) for v in p.videos) if p.videos else 0
    ir = max((intent_ratio(v) or 0) for v in p.videos) if p.videos else 0
    return vpd * (1 + 5 * ir) + (1e9 if any(v.passes_filter for v in p.videos) else 0)


def search_sources_and_market(products, cfg, log, with_retry, transport=None):
    a = cfg.get("auto", {})
    _, _, max_p, n_off, n_lst = _limits(cfg)
    cond = cnd.from_cfg(cfg)
    failed_cond = []
    if cond.active:
        for p in products:
            p.cond_status, p.cond_note = cnd.check_product(p, cond)
        failed_cond = [p for p in products if p.cond_status == cnd.FAIL]
        if failed_cond:
            log.add("Điều kiện sản phẩm", "BỎ QUA", added=len(failed_cond),
                    detail="Không tìm nguồn cho sản phẩm không đạt điều kiện (" + cond.describe() + "): "
                           + "; ".join(f"{p.name} – {p.cond_note}" for p in failed_cond[:6]))
    ranked = sorted([p for p in products if p not in failed_cond], key=_prelim, reverse=True)
    chosen, skipped = ranked[:max_p], ranked[max_p:]
    for p in failed_cond + chosen:
        p.sourced = True                 # đã xử lý xong phần nguồn (hoặc bị loại vì điều kiện)
    for p in skipped:
        p.to_verify.append(f"Chưa tìm nguồn tự động (vượt giới hạn {max_p} sản phẩm mỗi lần chạy)")
    if skipped:
        log.add("Giới hạn tìm nguồn", "BỎ QUA", added=len(skipped),
                detail=f"Chỉ tìm 1688/Shopee cho {max_p} sản phẩm có tín hiệu tốt nhất (đổi trong [auto] max_products_per_run)")
    offers, listings = [], []
    use_ai = ai.configured(cfg) or transport is not None
    for p in chosen:
        zh, vi = product_queries(p, cfg)
        pinfo = {"name": p.name, "features": p.features, "variant": p.variant}
        o = a.get("source_1688", {})
        src = f"Apify 1688 – '{zh}'"
        items, ok = with_retry(log, src, lambda: apify.run_actor(
            o.get("actor", "datacach/1688-search-scraper"), apify.fill(o.get("input", {}), query=zh, limit=n_off)))
        if ok:
            got = [x for x in (apify.map_offer(it, p.id) for it in items[:n_off]) if x]
            if got and use_ai:
                res, ok2 = with_retry(log, f"AI đọc tiêu đề 1688 – {p.id}", lambda: ai.extract_offer_attributes(
                    pinfo, [{"i": i, "title": x.title} for i, x in enumerate(got)], cfg, transport=transport), attempts=2)
                for r in res or []:
                    i = r.get("i")
                    if isinstance(i, int) and 0 <= i < len(got):
                        attrs = dict(r.get("attributes") or {})
                        if r.get("chieu_ngang_cm"):
                            attrs["chiều ngang"] = r["chieu_ngang_cm"]
                        if r.get("so_ngan"):
                            attrs["số ngăn"] = r["so_ngan"]
                        got[i].attributes = parse_kv("; ".join(f"{k}={v}" for k, v in attrs.items()))
                        got[i].model_code = r.get("model_code") or ""
            offers += got
            log.add(src, "OK", added=len(got), detail=f"cho {p.id}")
        s = a.get("market_shopee", {})
        src = f"Apify Shopee – '{vi}'"
        items, ok = with_retry(log, src, lambda: apify.run_actor(
            s.get("actor", "lentic_clockss/shopee-search-scraper"), apify.fill(s.get("input", {}), query=vi, limit=n_lst)))
        if ok:
            got = [x for x in (apify.map_listing(it, p.id) for it in items) if x][:n_lst]
            if got and use_ai:
                res, ok2 = with_retry(log, f"AI phân loại listing – {p.id}", lambda: ai.classify_listings(
                    pinfo, [{"i": i, "title": x.title} for i, x in enumerate(got)], cfg, transport=transport), attempts=2)
                keep = []
                cls = {r.get("i"): (r.get("match") or "").lower() for r in (res or []) if isinstance(r, dict)}
                for i, x in enumerate(got):
                    m = cls.get(i, "tương tự")
                    if m.startswith("không"):
                        continue
                    x.match_type = "Cùng mẫu" if m.startswith("cùng") else "Tương tự"
                    keep.append(x)
                got = keep
            listings += got
            log.add(src, "OK", added=len(got), detail=f"cho {p.id}" + ("" if use_ai else " (chưa phân loại cùng mẫu – cần khóa AI)"))
    return offers, listings
