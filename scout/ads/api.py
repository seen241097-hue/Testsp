"""Meta Marketing API – phần Trình quản lý quảng cáo trong MKT-TALLC.

Đọc tài khoản quảng cáo, chiến dịch / nhóm quảng cáo / quảng cáo kèm số liệu, bật/tắt, đổi ngân sách,
và tạo quảng cáo tin nhắn (Click-to-Messenger) từ video đã đăng trên Page.
"""
from __future__ import annotations

import json

from ..facebook.graph import BASE, GraphError, request

# Tiền tệ không có phần lẻ: ngân sách gửi lên Facebook = số tiền thật (các tiền khác nhân 100)
NO_MINOR = {"VND", "JPY", "KRW", "CLP", "COP", "CRC", "HUF", "ISK", "IDR", "PYG", "TWD"}
LIVE_STATUSES = ["ACTIVE", "PAUSED", "CAMPAIGN_PAUSED", "ADSET_PAUSED", "PENDING_REVIEW", "DISAPPROVED",
                 "WITH_ISSUES", "IN_PROCESS", "PREAPPROVED", "PENDING_BILLING_INFO"]
PRESETS = {"today": "Hôm nay", "yesterday": "Hôm qua", "last_7d": "7 ngày", "last_30d": "30 ngày",
           "this_month": "Tháng này", "maximum": "Toàn bộ"}
INSIGHT_FIELDS = ("spend,impressions,reach,clicks,inline_link_clicks,outbound_clicks,cpm,ctr,cpc,frequency,actions,action_values")
REG_ACTIONS = ("complete_registration", "offsite_conversion.fb_pixel_complete_registration",
               "onsite_conversion.complete_registration")
LEAD_ACTIONS = ("lead", "offsite_conversion.fb_pixel_lead", "onsite_conversion.lead_grouped")
MSG_ACTIONS = ("onsite_conversion.messaging_conversation_started_7d",)
PURCHASE_ACTIONS = ("onsite_web_purchase", "offsite_conversion.fb_pixel_purchase", "purchase",
                    "onsite_conversion.purchase")
STATUS_VI = {"ACTIVE": "Đang chạy", "PAUSED": "Tạm dừng", "CAMPAIGN_PAUSED": "Chiến dịch tắt", "ADSET_PAUSED": "Nhóm QC tắt",
             "PENDING_REVIEW": "Đang xét duyệt", "DISAPPROVED": "Bị từ chối", "WITH_ISSUES": "Có vấn đề",
             "IN_PROCESS": "Đang xử lý", "PREAPPROVED": "Đã duyệt trước", "PENDING_BILLING_INFO": "Chờ thanh toán",
             "ARCHIVED": "Lưu trữ", "DELETED": "Đã xóa"}
ACCOUNT_STATUS = {1: "Hoạt động", 2: "Bị vô hiệu hóa", 3: "Nợ chưa thanh toán", 7: "Đang xét duyệt rủi ro",
                  8: "Chờ thanh toán", 9: "Ân hạn", 100: "Chờ đóng", 101: "Đã đóng"}


def to_minor(amount: float, currency: str) -> int:
    return int(round(float(amount) * (1 if currency.upper() in NO_MINOR else 100)))


def from_minor(v, currency: str) -> float | None:
    if v in (None, "", "0", 0):
        return None
    return float(v) / (1 if currency.upper() in NO_MINOR else 100)


def parse_insights(ins: dict | None) -> dict:
    """Gộp số liệu Facebook thành các cột dễ đọc."""
    ins = ins or {}
    acts = {a.get("action_type"): float(a.get("value") or 0) for a in ins.get("actions") or []}
    spend = float(ins.get("spend") or 0)
    msgs = sum(acts.get(k, 0) for k in MSG_ACTIONS)
    purchases = max((acts.get(k, 0) for k in PURCHASE_ACTIONS), default=0)
    vals = {a.get("action_type"): float(a.get("value") or 0) for a in ins.get("action_values") or []}
    regs = max((acts.get(k, 0) for k in REG_ACTIONS), default=0)
    outb = sum(float(a.get("value") or 0) for a in ins.get("outbound_clicks") or [])
    pval = max((vals.get(k, 0) for k in PURCHASE_ACTIONS), default=0)
    return {"spend": spend, "impressions": int(float(ins.get("impressions") or 0)),
            "reach": int(float(ins.get("reach") or 0)), "clicks": int(float(ins.get("clicks") or 0)),
            "cpm": float(ins.get("cpm") or 0), "ctr": float(ins.get("ctr") or 0), "cpc": float(ins.get("cpc") or 0),
            "frequency": float(ins.get("frequency") or 0), "messages": int(msgs), "purchases": int(purchases),
            "cost_per_message": round(spend / msgs) if msgs else None,
            "cost_per_purchase": round(spend / purchases) if purchases else None,
            "link_clicks": int(float(ins.get("inline_link_clicks") or 0)), "outbound_clicks": int(outb),
            "cost_per_outbound": round(spend / outb) if outb else None,
            "registrations": int(regs), "leads": int(max((acts.get(k, 0) for k in LEAD_ACTIONS), default=0)),
            "cost_per_registration": round(spend / regs) if regs else None,
            "purchase_value": pval, "roas": round(pval / spend, 2) if spend and pval else None}


def session_transport(cookie: str, ua: str = ""):
    """Gửi kèm cookie + trình duyệt của phiên đăng nhập (mã Ads Manager chỉ dùng được trong phiên đó)."""
    def t(method, url, params=None, data=None, headers=None, timeout=120, opener=None):
        h = {"Cookie": cookie, "User-Agent": ua or "Mozilla/5.0", "Origin": "https://adsmanager.facebook.com",
             "Referer": "https://adsmanager.facebook.com/", **(headers or {})}
        return request(method, url, params=params, data=data, headers=h, timeout=timeout, opener=opener)
    return t


class AdsAPI:
    def __init__(self, token: str, transport=request, base: str = BASE):
        self.token, self.t, self.base = token, transport, base.rstrip("/")

    def _get(self, path: str, **params) -> dict:
        return self.t("GET", f"{self.base}/{path}" if not path.startswith("http") else path,
                      params={**params, "access_token": self.token} if not path.startswith("http") else None)

    def _all(self, path: str, **params) -> list[dict]:
        out, d = [], self._get(path, **params)
        for _ in range(50):
            out += d.get("data", [])
            nxt = (d.get("paging") or {}).get("next")
            if not nxt:
                break
            d = self._get(nxt)
        return out

    def _post(self, path: str, **data) -> dict:
        body = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in data.items()}
        return self.t("POST", f"{self.base}/{path}", data={**body, "access_token": self.token}, timeout=120)

    # ---------------------------------------------------------------- đọc
    def me(self) -> dict:
        return self._get("me", fields="id,name")

    def ad_accounts(self) -> list[dict]:
        rows = self._all("me/adaccounts", fields="id,account_id,name,account_status,currency,amount_spent,balance,"
                                                  "spend_cap,timezone_name", limit=100)
        for r in rows:
            r["status_vi"] = ACCOUNT_STATUS.get(r.get("account_status"), str(r.get("account_status")))
        return rows

    def objects(self, account_id: str, level: str, preset: str = "today", currency: str = "VND") -> list[dict]:
        """level: campaigns | adsets | ads – kèm số liệu theo khoảng thời gian."""
        base = "id,name,status,effective_status,created_time"
        extra = {"campaigns": ",objective,daily_budget,lifetime_budget,budget_remaining",
                 "adsets": ",campaign_id,campaign{name},daily_budget,lifetime_budget,optimization_goal,destination_type",
                 "ads": ",campaign_id,adset_id,campaign{name},adset{name},creative{thumbnail_url,effective_object_story_id}"}[level]
        preset = preset if preset in PRESETS else "today"
        fields = f"{base}{extra},insights.date_preset({preset}){{{INSIGHT_FIELDS}}}"
        rows = self._all(f"{account_id}/{level}", fields=fields, limit=100,
                         effective_status=json.dumps(LIVE_STATUSES))
        out = []
        for r in rows:
            ins = ((r.get("insights") or {}).get("data") or [{}])[0]
            out.append({
                "id": r["id"], "name": r.get("name", ""), "status": r.get("status"),
                "effective_status": r.get("effective_status"), "status_vi": STATUS_VI.get(r.get("effective_status"), r.get("effective_status")),
                "objective": r.get("objective", ""), "campaign_id": r.get("campaign_id", ""), "adset_id": r.get("adset_id", ""),
                "campaign_name": (r.get("campaign") or {}).get("name", ""), "adset_name": (r.get("adset") or {}).get("name", ""),
                "daily_budget": from_minor(r.get("daily_budget"), currency),
                "lifetime_budget": from_minor(r.get("lifetime_budget"), currency),
                "thumbnail": ((r.get("creative") or {}).get("thumbnail_url") or ""),
                "post_id": ((r.get("creative") or {}).get("effective_object_story_id") or ""),
                "created": r.get("created_time", "")[:10], **parse_insights(ins)})
        return out

    def page_videos(self, page_id: str, page_token: str = "", limit: int = 30) -> list[dict]:
        tok = page_token or self.token
        d = self.t("GET", f"{self.base}/{page_id}/videos", params={
            "fields": "id,description,title,created_time,picture,permalink_url,length,post_id",
            "limit": limit, "access_token": tok})
        return [{"id": v["id"], "title": (v.get("title") or v.get("description") or "")[:120], "created": v.get("created_time", "")[:16],
                 "picture": v.get("picture", ""), "url": ("https://www.facebook.com" + v["permalink_url"])
                 if str(v.get("permalink_url", "")).startswith("/") else v.get("permalink_url", ""),
                 "post_id": v.get("post_id", ""), "length": v.get("length")} for v in d.get("data", [])]

    # ---------------------------------------------------------------- sửa
    def daily(self, account_id: str, since: str, until: str, ids: list[str] | None = None, level: str = "campaigns") -> list[dict]:
        """Số liệu từng ngày (since..until, YYYY-MM-DD) của cả tài khoản, hoặc chỉ các mục `ids` (cùng cấp `level`)."""
        import json as _json
        params = {"fields": INSIGHT_FIELDS + ",date_start",
                  "time_range": _json.dumps({"since": since, "until": until}), "time_increment": "1", "limit": "100"}
        if ids:
            field = {"campaigns": "campaign.id", "adsets": "adset.id", "ads": "ad.id"}.get(level, "campaign.id")
            params["filtering"] = _json.dumps([{"field": field, "operator": "IN", "value": list(ids)[:500]}])
        rows = self._all(f"{account_id}/insights", **params)
        out = []
        for r in rows:
            out.append({"date": r.get("date_start", ""), **parse_insights(r)})
        return sorted(out, key=lambda x: x["date"])

    def ad_rows(self, account_id: str, since: str, until: str) -> list[dict]:
        """Số liệu cộng dồn của từng quảng cáo trong khoảng ngày, kèm tên chiến dịch / nhóm / QC."""
        rows = self._all(f"{account_id}/insights", level="ad", limit="200",
                         fields="campaign_id,campaign_name,adset_name,ad_id,ad_name," + INSIGHT_FIELDS,
                         time_range=json.dumps({"since": since, "until": until}))
        return [{**{k: r.get(k, "") for k in ("campaign_id", "campaign_name", "adset_name", "ad_id", "ad_name")}, **parse_insights(r)}
                for r in rows]

    def set_status(self, obj_id: str, active: bool) -> dict:
        return self._post(obj_id, status="ACTIVE" if active else "PAUSED")

    def set_daily_budget(self, obj_id: str, amount: float, currency: str) -> dict:
        return self._post(obj_id, daily_budget=to_minor(amount, currency))

    def create_message_ad(self, account_id: str, page_id: str, video: dict, *, name: str, daily_budget: float,
                          currency: str, age_min: int = 18, age_max: int = 65, genders: list[int] | None = None,
                          countries: list[str] | None = None, message: str = "", active: bool = False) -> dict:
        """Chiến dịch tin nhắn: Chiến dịch (Tương tác) → Nhóm QC (Messenger, tối ưu cuộc trò chuyện) → QC dùng video."""
        status = "ACTIVE" if active else "PAUSED"
        camp_args = dict(name=name, objective="OUTCOME_ENGAGEMENT", status=status, special_ad_categories=[],
                         buying_type="AUCTION", is_adset_budget_sharing_enabled=False)
        try:
            camp = self._post(f"{account_id}/campaigns", **camp_args)
        except GraphError as e:
            if "is_adset_budget_sharing_enabled" not in str(e):
                raise
            camp_args.pop("is_adset_budget_sharing_enabled")
            camp = self._post(f"{account_id}/campaigns", **camp_args)
        targeting = {"geo_locations": {"countries": countries or ["VN"]}, "age_min": int(age_min), "age_max": int(age_max)}
        if genders:
            targeting["genders"] = genders
        adset = self._post(f"{account_id}/adsets", name=f"{name} – Nhóm QC", campaign_id=camp["id"], status=status,
                           daily_budget=to_minor(daily_budget, currency), billing_event="IMPRESSIONS",
                           optimization_goal="CONVERSATIONS", destination_type="MESSENGER",
                           bid_strategy="LOWEST_COST_WITHOUT_CAP", promoted_object={"page_id": page_id}, targeting=targeting)
        if video.get("post_id"):
            story = {"object_story_id": f"{page_id}_{video['post_id']}" if "_" not in video["post_id"] else video["post_id"]}
        else:
            story = {"object_story_spec": {"page_id": page_id, "video_data": {
                "video_id": video["id"], "message": message or video.get("title", ""), "image_url": video.get("picture", ""),
                "call_to_action": {"type": "MESSAGE_PAGE", "value": {"app_destination": "MESSENGER"}}}}}
        creative = self._post(f"{account_id}/adcreatives", name=f"{name} – Mẫu QC", **story)
        ad = self._post(f"{account_id}/ads", name=f"{name} – QC", adset_id=adset["id"], status=status,
                        creative={"creative_id": creative["id"]})
        return {"campaign_id": camp["id"], "adset_id": adset["id"], "creative_id": creative["id"], "ad_id": ad["id"],
                "status": status}
