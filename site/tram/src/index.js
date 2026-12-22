// Trạm Telegram của MKT-TALLC: giữ mã bot, chuyển thông báo từ app tới đúng người và nút bấm từ Telegram về đúng máy.
// Mỗi máy tự sinh 1 khoá ngẫu nhiên; trạm chỉ lưu bản băm. Máy chỉ gửi được tới đúng tài khoản Telegram đã bấm Start cho nó.
import { DurableObject } from "cloudflare:workers";

const MAX_BODY = 20000, LONG_POLL = 50000, CODE_TTL = 15 * 60e3, FRESH = 120e3, ONLINE = 60e3;
const METHODS = new Set(["sendMessage", "answerCallbackQuery", "editMessageText"]);
const json = (o, status = 200) => new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
const sha = async s => [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)))].map(b => b.toString(16).padStart(2, "0")).join("");
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

export default {
  async fetch(req, env) {
    const u = new URL(req.url), p = u.pathname;
    const stub = () => env.TRAM.get(env.TRAM.idFromName("tram"), { locationHint: "apac" });
    if (req.method === "GET" && p === "/") {
      const s = await stub().status(u.origin);
      return new Response(`<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Trạm Telegram</title><body style="font:17px system-ui;max-width:560px;margin:60px auto;padding:0 20px"><h1>${s.ok ? "✅ Trạm đang chạy" : "⚠️ Trạm chưa sẵn sàng"}</h1><p>${s.ok ? "Bot: <b>@" + esc(s.bot) + "</b>" : esc(s.error)}</p>`,
        { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    if (req.method !== "POST" || Number(req.headers.get("content-length") || 0) > MAX_BODY) return json({ error: "Không hợp lệ" }, 404);
    const text = await req.text();
    let body;
    try { body = JSON.parse(text.length > MAX_BODY ? "x" : text || "{}") } catch { return json({ error: "Dữ liệu sai" }, 400) }
    if (!body || typeof body !== "object") return json({ error: "Dữ liệu sai" }, 400);
    if (p === "/tg") {
      if (!env.TG_TOKEN || req.headers.get("x-telegram-bot-api-secret-token") !== await sha("hook:" + env.TG_TOKEN)) return json({}, 403);
      await stub().update(body);
      return json({ ok: true });
    }
    const act = { "/v1/link": "link", "/v1/poll": "poll", "/v1/api": "call", "/v1/unlink": "unlink" }[p];
    const key = /^Bearer ([A-Za-z0-9_-]{40,100})$/.exec(req.headers.get("authorization") || "");
    if (!act || !key) return json({ error: "Không hợp lệ" }, 404);
    const r = await stub().app(act, await sha("may:" + key[1]), body, u.origin, req.headers.get("cf-connecting-ip") || "");
    return json(r, r.status || 200);
  },
};

export class Tram extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.wait = new Map(); this.seen = new Map(); this.rate = new Map(); this.cleaned = 0;
    this.sql.exec(`CREATE TABLE IF NOT EXISTS may(id TEXT PRIMARY KEY, chat TEXT, name TEXT, code TEXT, exp INTEGER);
      CREATE INDEX IF NOT EXISTS may_chat ON may(chat);
      CREATE TABLE IF NOT EXISTS tin(chat TEXT, mid INTEGER, may TEXT, ts INTEGER, PRIMARY KEY(chat, mid)) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS cho(id INTEGER PRIMARY KEY AUTOINCREMENT, may TEXT, cb TEXT, body TEXT, ts INTEGER);
      CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);`);
  }
  q(s, ...a) { return this.sql.exec(s, ...a).toArray() }
  kv(k) { return this.q("SELECT v FROM kv WHERE k=?", k)[0]?.v }

  async tg(method, params) {
    try {
      const r = await fetch(`${this.env.TG_API || "https://api.telegram.org"}/bot${this.env.TG_TOKEN}/${method}`,
        { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(params), signal: AbortSignal.timeout(15000) });
      return await r.json();
    } catch { return { ok: false, description: "Trạm không gọi được Telegram" } }        // không trả lỗi gốc: có thể chứa mã bot
  }

  // Đăng ký nhận tin với Telegram (1 lần cho mỗi mã bot + địa chỉ trạm)
  async ensure(origin) {
    if (!/^\d{5,15}:[A-Za-z0-9_-]{30,}$/.test(this.env.TG_TOKEN || "")) return { ok: false, error: "Chưa dán mã bot, hoặc mã bot sai dạng (ô TG_TOKEN)" };
    const mark = await sha(this.env.TG_TOKEN + origin);
    if (this.kv("hook") === mark) return { ok: true, bot: this.kv("bot") };
    if (this.setup && Date.now() - this.setupAt < 20000) return this.setup;
    this.setupAt = Date.now();
    return this.setup = (async () => {
      const me = await this.tg("getMe", {});
      if (!me.ok) return { ok: false, error: "Telegram không nhận mã bot: " + (me.description || "") };
      const h = await this.tg("setWebhook", { url: origin + "/tg", secret_token: await sha("hook:" + this.env.TG_TOKEN), allowed_updates: ["message", "callback_query"], drop_pending_updates: true });
      if (!h.ok) return { ok: false, error: "Chưa đăng ký được với Telegram: " + (h.description || "") };
      this.q("INSERT OR REPLACE INTO kv VALUES('hook',?),('bot',?)", mark, me.result.username);
      return { ok: true, bot: me.result.username };
    })();
  }
  status(origin) { return this.ensure(origin) }

  limit(key, max, ms) {
    const now = Date.now(), r = this.rate.get(key);
    if (this.rate.size > 5000) this.rate.clear();
    if (!r || now > r.until) { this.rate.set(key, { n: 1, until: now + ms }); return true }
    return ++r.n <= max;
  }
  clean() {
    const now = Date.now();
    if (now - this.cleaned < 3600e3) return;
    this.cleaned = now;
    this.q("DELETE FROM may WHERE chat IS NULL AND exp<?", now);
    this.q("DELETE FROM tin WHERE ts<?", now - 14 * 86400e3);
    this.q("DELETE FROM cho WHERE ts<?", now - 3600e3);
  }

  async app(act, id, b, origin, ip) {
    this.clean();
    const m = this.q("SELECT * FROM may WHERE id=?", id)[0];
    if (act === "link") {
      const s = await this.ensure(origin);
      if (!s.ok) return { error: s.error, status: 503 };
      if (m?.chat) return { linked: true, chat: m.chat, name: m.name, bot: s.bot };
      if (!this.limit("ip:" + ip, 30, 3600e3)) return { error: "Bấm kết nối quá nhiều lần, thử lại sau 1 giờ", status: 429 };
      const code = [...crypto.getRandomValues(new Uint8Array(16))].map(x => "abcdefghjkmnpqrstuvwxyz23456789"[x % 31]).join("");
      this.q("INSERT INTO may(id,code,exp) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET code=excluded.code,exp=excluded.exp", id, code, Date.now() + CODE_TTL);
      return { linked: false, bot: s.bot, code };
    }
    if (act === "unlink") {
      this.q("DELETE FROM may WHERE id=?", id); this.q("DELETE FROM tin WHERE may=?", id); this.q("DELETE FROM cho WHERE may=?", id);
      this.wake(id);
      return { linked: false };
    }
    if (act === "poll") return this.poll(id, m, b);
    return this.call(id, m, b);
  }

  async poll(id, m, b) {
    if (!m || (!m.chat && m.exp < Date.now())) return { linked: false, gone: true, updates: [] };
    this.seen.set(id, Date.now());
    if (Number(b.ack) > 0) this.q("DELETE FROM cho WHERE may=? AND id<=?", id, Number(b.ack));
    const state = () => {
      const x = this.q("SELECT * FROM may WHERE id=?", id)[0];
      const up = this.q("SELECT id,body FROM cho WHERE may=? AND ts>? ORDER BY id LIMIT 20", id, Date.now() - FRESH);
      return { linked: !!x?.chat, chat: x?.chat || "", name: x?.name || "", updates: up.map(r => ({ id: r.id, u: JSON.parse(r.body) })) };
    };
    let s = state();
    if (!s.updates.length && s.linked === !!b.linked) {
      this.wake(id);
      await new Promise(ok => {
        const t = setTimeout(ok, Math.min(LONG_POLL, Math.max(0, Number(b.wait) || 0) * 1000));
        this.wait.set(id, () => { clearTimeout(t); ok() });
      }).finally(() => this.wait.delete(id));
      s = state();
    }
    this.seen.set(id, Date.now());
    return s;
  }
  wake(id) { this.wait.get(id)?.() }
  online(id) { return this.wait.has(id) || Date.now() - (this.seen.get(id) || 0) < ONLINE }
  push(id, u) { this.q("INSERT INTO cho(may,cb,body,ts) VALUES(?,?,?,?)", id, u.callback_query?.id || "", JSON.stringify(u), Date.now()); this.wake(id) }

  async call(id, m, b) {
    if (!m?.chat) return { error: "Máy này chưa kết nối Telegram", status: 403 };
    if (!METHODS.has(b.method)) return { error: "Lệnh không được phép", status: 403 };
    if (!this.limit("may:" + id, 60, 60e3)) return { error: "Gửi quá nhanh, thử lại sau 1 phút", status: 429 };
    const p = b.params || {}, out = {};
    if (b.method === "answerCallbackQuery") {
      if (!this.q("SELECT 1 FROM cho WHERE may=? AND cb=?", id, String(p.callback_query_id)).length) return { error: "Nút đã hết hạn", status: 403 };
      Object.assign(out, { callback_query_id: String(p.callback_query_id), text: String(p.text || "").slice(0, 190) });
    } else {
      Object.assign(out, { chat_id: m.chat, text: String(p.text || "").slice(0, 4000), parse_mode: "HTML", link_preview_options: { is_disabled: true } });
      if (b.method === "editMessageText") {
        if (!this.q("SELECT 1 FROM tin WHERE chat=? AND mid=? AND may=?", m.chat, Number(p.message_id) || 0, id).length) return { error: "Không phải tin của máy này", status: 403 };
        out.message_id = Number(p.message_id);
      }
      if (Array.isArray(p.reply_markup?.inline_keyboard)) out.reply_markup = { inline_keyboard: p.reply_markup.inline_keyboard };
    }
    const r = await this.tg(b.method, out);
    if (!r.ok) {
      if (r.error_code === 403) { this.q("DELETE FROM may WHERE id=?", id); this.wake(id); return { error: "Bạn đã chặn bot trên Telegram – bấm Kết nối lại", status: 403 } }
      return { error: r.description || "Telegram từ chối", status: 502 };
    }
    if (b.method === "sendMessage") this.q("INSERT OR REPLACE INTO tin VALUES(?,?,?,?)", m.chat, r.result.message_id, id, Date.now());
    return { ok: true, result: b.method === "sendMessage" ? { message_id: r.result.message_id } : {} };
  }

  async update(u) {
    this.clean();
    const say = (chat, text) => this.tg("sendMessage", { chat_id: chat, text, parse_mode: "HTML" });
    const cq = u.callback_query;
    if (cq) {
      const chat = String(cq.message?.chat?.id ?? ""), mid = cq.message?.message_id;
      const own = this.q("SELECT may.id FROM tin JOIN may ON may.id=tin.may AND may.chat=tin.chat WHERE tin.chat=? AND tin.mid=?", chat, mid || 0)[0];
      if (own && this.online(own.id)) return this.push(own.id, u);
      await this.tg("answerCallbackQuery", { callback_query_id: cq.id, show_alert: true, text: own ? "App MKT-TALLC trên máy đang tắt. Mở app rồi bấm lại nút này." : "Tin này đã cũ hoặc máy đã huỷ kết nối." });
      return;
    }
    const m = u.message, text = (m?.text || "").trim();
    if (!text || m.chat?.type !== "private") return;
    const chat = String(m.chat.id), [cmd, arg] = text.split(/\s+/), c = cmd.split("@")[0].toLowerCase();
    if (!this.limit("chat:" + chat, 30, 60e3)) return;
    if (c === "/start" && arg) {
      const x = this.q("SELECT id FROM may WHERE code=? AND exp>? AND chat IS NULL", arg, Date.now())[0];
      if (!x) return void await say(chat, "Mã kết nối đã hết hạn. Mở app MKT-TALLC, bấm <b>Kết nối Telegram</b> lại.");
      const name = [m.from?.first_name, m.from?.last_name].filter(Boolean).join(" ") || m.from?.username || chat;
      this.q("UPDATE may SET chat=?,name=?,code=NULL WHERE id=?", chat, name.slice(0, 80), x.id);
      this.wake(x.id);
      return void await say(chat, `✅ Đã kết nối MKT-TALLC với <b>${esc(name)}</b>.\nTừ giờ bài đăng lỗi sẽ được báo về đây, kèm nút <b>🔁 Đăng lại</b>.\n/loi – xem các bài đang lỗi\n/huy – ngừng nhận thông báo`);
    }
    const ms = this.q("SELECT id FROM may WHERE chat=?", chat);
    if (!ms.length) return void await say(chat, "Mở app MKT-TALLC trên máy tính, bấm <b>Kết nối Telegram</b> để nhận thông báo.");
    if (c === "/huy") {
      this.q("DELETE FROM may WHERE chat=?", chat); ms.forEach(x => this.wake(x.id));
      return void await say(chat, "Đã ngừng thông báo. Muốn nhận lại thì bấm <b>Kết nối Telegram</b> trong app.");
    }
    if (c === "/start") return void await say(chat, "Bạn đã kết nối rồi. Gõ /loi để xem các bài đang lỗi.");
    const on = ms.filter(x => this.online(x.id));
    if (on.length) on.forEach(x => this.push(x.id, u));
    else await say(chat, "App MKT-TALLC trên máy đang tắt. Mở app rồi gõ lại nhé.");
  }
}
