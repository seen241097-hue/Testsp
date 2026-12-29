# MKT-TALLC – notes for Claude Code

The owner (Vietnamese, non-developer, marketing team lead) talks in Vietnamese. **Always answer in Vietnamese**, plain words,
no code in replies unless asked. Address the owner as "đại ka" and call yourself "tiểu đệ" (owner's request). They test by installing the released `.exe`, not by running code.

## What this is
Desktop app for a marketing team selling bags (brands ZOBAGO, BNstore, Túi Xinh…). Python **stdlib** web UI
(`scout/web.py`, `ThreadingHTTPServer` on `127.0.0.1:8765`, whole front-end is one raw string `PAGE`) opened in a Chrome
app window, packaged with PyInstaller as `MKT-TALLC.exe`. Data lives in `%APPDATA%\ProductScout` (`data_dir()`), never in the repo.

## Release flow (important)
- Every push to `main` → GitHub Actions (`.github/workflows/*.yml`, windows-latest) runs the tests, builds the exe and publishes
  release **`v1.3.<run_number>`**. If tests fail, no release. Check with `gh run list -L 1` / `gh api repos/seen241097-hue/Testsp/releases/latest -q .tag_name`.
- After each change: run `python -m pytest tests -q` (≈2.5 min, 175 tests), validate the JS
  (`python -c "import re,scout.web as w;open('p.js','w').write('\n'.join(re.findall(r'<script>(.*?)</script>',w.PAGE,re.S)))" && node --check p.js`),
  append a `## v1.3.N – …` section to `README_VI.md`, commit, push, wait for the release (it must hold both `MKT-TALLC.exe` and `MKT-TALLC-Khach.exe`),
  then give the owner `https://github.com/seen241097-hue/Testsp/releases/download/v1.3.N/MKT-TALLC.exe` (once the repo is private it opens only when signed in to GitHub with access).
- **Staff download from Google Drive** (`url` in `noi-bo.json`), not from GitHub. The Drive file must be the new build BEFORE `up_trang_tai.py` runs:
  - Secret `DRIVE_KEY` set (Google service-account JSON, pasted by the owner in GitHub Secrets, never in chat): the build replaces the content of the shared
    `MKT-TALLC.exe` itself (`scripts/day_len_drive.py`, step "Thay bản nội bộ trên Google Drive"; same file, same link). If that step fails the release still exists but the run is red.
  - Step skipped or failed: remind the owner to replace it by hand (right-click `MKT-TALLC.exe` → Quản lý phiên bản → upload the new exe, never a second copy),
    wait for their confirmation, then use `--drive-da-thay`. Without either, `up_trang_tai.py` stops.
- Timing-sensitive tests must use `wait(lambda: …)`, not immediate asserts (Windows CI is slower).

## Map
- `scout/web.py` – all HTTP routes + UI. POSTs need header `X-Scout: 1`. FB actions: `_fb_post(action, body)` (`fbpost("x")` in JS);
  ads: `_ads_post`; auth gate `_gate()`. `tests/test_routes.py` checks every `fbpost("…")` has a handler.
- `scout/facebook/` – `store.py` (queue/items, statuses ST_*), `poster.py` (posting, FB scheduling, Story, rate-limit backoff,
  pause switch, stuck-item recovery, per-page caption rewrite), `browser.py` (Playwright single-thread worker, Graph via
  browser session, multi-token retry), `plan.py` (daily plan), `gpt_video.py`/`content.py` (AI captions, ChatGPT→Gemini fallback).
- `plan.py` has two modes: `daily` (folder dd-mm-yyyy, every video to every page at fixed `times`) and `rotate` (v1.3.104+):
  one fixed folder `rot_folder`; each page gets `rot_per_page` videos/day at random times inside `rot_from`–`rot_to`
  (round j in the j-th sub-window, pages spread evenly). `match_capacity` = whole-day matching so no video repeats in a day
  when videos ≥ pages × per_page; fallback `match_rotation` keeps rounds distinct. `rot.cycle[page]` = videos posted this
  cycle (page never repeats until it has posted the whole folder). Daily assignment cached in `rot.assign` (`v: 2`),
  queued keys `page` / `page#j`; settings changed mid-day keep already-queued posts. Owner uses 17 pages × 34 videos × 2/day.
  `rot_time_mode` = `random` | `fixed` (v1.3.109): fixed keeps `rot.fixed[page|page#j]` forever, `rot.manual` = keys the user
  edited; `_retime` changes times without re-drawing videos and never moves a pending post into the past.
- `msg_button` on (default) → every browser post, also "reel", goes out via `post_video_cta` (video post with MESSAGE_PAGE button);
  Reels only when it is off. `msg_link` default off since v1.3.115; `_clean_caption` strips leftover m.me links at posting time.
- Token retry: `browser._with_tokens` tries saved token → cached → fresh tokens from the logged-in browser session.
  `APP_ERR_RE` (retryable) includes `SESSION_ERR_RE` (error 190, "session has been invalidated"); if every token is
  invalidated it raises `RELOGIN_MSG` (user must click "Đăng nhập lại" in Acc FB) – v1.3.106.
- Posting paused (v1.3.146): shown only by the red `#pausebtn` in the top bar, details in its tooltip (`pauseRender`). The owner asked to remove the big red banner; do not bring it back.
- `scout/ads/` – Ads Manager: `api.py` (Graph insights, `parse_insights`), `service.py` (token cache persisted with DPAPI,
  read cache + rate-limit cooldown, alerts incl. per-group rules, scheduled on/off, daily breakdown).
  `report.py` (v1.3.133): per product code (regex on campaign, then adset, ad name) leads + spend, Excel export; auto metric =
  messages; landing page campaigns (name, or outbound clicks > messages) = outbound clicks (owner confirmed 25/12/2026), registrations in a separate column. `by="group"` (v1.3.134) uses ad groups: `ids` = campaigns ticked by the user (one group each), `kw` = name contains (`ads.in_group`).
- `scout/telegram.py` – bot shared by all machines (token travels in exported config); short polling, each machine handles
  only its own link code / chat / items; delayed confirm (CONFIRM_S).
- `scout/auth.py` – staff accounts in Google Sheet (PBKDF2), `FEATURES`/`perm_for`.
- Others: `videosearch.py` + `imagesearch.py` (TikTok/Douyin search, by image via Gemini), `downloader.py` (snaptik/fdown),
  `adlibrary.py` (tab Tìm quảng cáo: public FB Ad Library by keyword via Apify `curious_coder/facebook-ads-library-scraper`,
  `/api/adlib*`, permission `vid`; not yet tried live – actor needs ≥10 results and may return ~30 more than asked;
  default source SerpApi `providers/serpapi.py` (v1.3.112, `SERPAPI_API_KEY`, 30 ads = 1 search, 250 free/month; not tried
  live). A local-browser scan was tried in v1.3.111, Facebook answered 403 at once → removed; don't rebuild or evade),
  `sourcing1688.py`, `imageedit.py` (Vercel/Muse/Gemini), `assistant.py`, `inbox.py`, `secretstore.py` (DPAPI).
- `teamkeys.py` – main vs staff Google service account, accounts-tab protection, slim config export + export log
  (fingerprints only), key rotation. Export/rotation is owner-only (`_not_owner`). Secrets at rest go through
  `secretstore` (`config.save_env`, `teamkeys.write_sa_text`, `Telegram.token`).

- Selling the app (v1.3.114): `edition.py` (`CUSTOMER`, set by entry point `app_khach.py`), `license.py` (offline Ed25519
  activation codes bound to a machine code, `PUBLIC_KEYS`), `issuer.py` (seller side, owner-only `/api/issuer*`, private key
  DPAPI-encrypted on the owner's PC). Customer edition: every `/api/*` answers 402 without a valid code and background
  loops stop (`license.active()`). CI builds `MKT-TALLC-Khach.exe` only when `PUBLIC_KEYS` is filled. The owner creates the
  signing key in the app and gives us only the public hex (embedded since v1.3.116, do not change it: old customers would lock); **never** ask for, read or commit `khoa_ky.json` or its backup.
  Before selling: the owner switches this repo to private (the internal exe has no licence check and sits on the releases page).

- Updates (v1.3.117): `updates.py` reads `khach.json` / `noi-bo.json` from the public repo `seen241097-hue/mkt-tallc` (GitHub Pages);
  running version < `min` → every `/api/*` answers 426 and overlay `#upov`, background posting goes on. CI writes the real version into
  `scout/__init__.py`. After a release, once the owner confirms the Drive file is replaced (see Release flow): `python scripts/up_trang_tai.py <version> --ghi-chu "…"`
  (`--khong-bat-buoc` = reminder only; it commits the exe into that repo, cloud sessions may not create releases there). Page source is `site/`. Only the customer exe goes to that repo, never the internal one.

- Telegram station (v1.3.118): `site/tram` = Cloudflare Worker + one SQLite Durable Object (secret `TG_TOKEN`, never in the repo), deployed by the
  owner with the "Deploy to Cloudflare" button from `mkt-tallc/tram`. Its URL goes into `tg_relay` of `khach.json` + `noi-bo.json` in the
  `mkt-tallc` repo (kept by `up_trang_tai.py`); without it the app shows the old own-bot flow. App side: `telegram.py` `tg_mode="relay"`.
  The station needs its own bot: a webhook breaks machines still polling the same bot with getUpdates.
- Rotation skips (`plan.py`): an old "Đã hẹn trên Facebook" item keeps that status after Facebook posts it, so once `scheduled_at` has
  passed it no longer blocks the Page. A real skip logs an event, sets `skip` on the assignment (shown in the table), and stays out of `cycle`.
- Rotation choices (v1.3.128, `DailyPlan.choose`, `/api/fb/plan/choose`): `skip` = entry flag `off`, today only, slot stays empty and the video comes back;
  `ban` = `rot["ban"][page][fp]=file`, permanent for that Page (also matches a re-exported file with the same name), left out of the cycle count.
  `rot_stop` = a Page that posted its whole cycle rests; new files in the folder make it go on with those only.
- Adding videos to the rotation folder (v1.3.129, `DailyPlan.add_videos`, `/api/fb/plan/add`): check first, then copy only videos whose fingerprint is
  neither in the folder nor in the posting history; source files are never touched. Same video twice in the folder = used once (`plan["dups"]`).
  With `rot_stop` on, `done()` also counts the whole posting history of the Page, not only the current cycle.
- Story (v1.3.132): one try only, any failure stops (`fail`), no automatic retry; account refused by Facebook → next posts get `skip` for 6 h.
  `Poster.stop_story` (`/api/fb/items/story_stop`) stops waiting/stuck ones at once, a running one before the publish step. Manual repost sets `force`.
- Khách Pancake (v1.3.122, `scout/pancake.py`, perm `inbox`): READ-ONLY filter of Pancake inbox conversations by tag names (include/exclude) and
  last customer message date, Excel export. Tokens (account or per-page) encrypted in `pancake.json`, never in the exported config. Tag ids differ
  per Page → match by name. API facts come from other open-source clients (official docs host was unreachable); not yet run with a real token.
  No bulk sending: Facebook forbids promotional messages outside 24 hours.
  v1.3.136 "Câu trả lời nhanh": reads page settings with the account token → `pancake_tra_loi_nhanh.json` (quick replies + tag names). Field name is a guess
  (`find_quick`); if a Page has none, the file lists the setting names only. Goal (owner, 25/12/2026): AI agent answering all Pages through Pancake –
  step 1 draft + staff sends, 2 auto on 1–2 test Pages, 3 all Pages. Owner will write the staff workflow first.
- Chat Pancake (v1.3.137, `scout/pancake_chat.py` logic + `scout/pancake_chat_ui.py` UI spliced into `PAGE`, `/api/pancake/chat_*`, perm `inbox`): merged inbox of all
  Pages, read thread, send text, toggle tags, AI draft. STEP 1: AI never sends, a person clicks Gửi. Writes are never retried (unknown delivery → blocked for 20 s).
  Main product price = the Page's own quote reply (owner decision). Account token: messages need `customer_id`; writes go to `https://pancake.vn/api/v1` as
  FORM data: send = `messages` + `send_by_platform=web`, tags = `toggle_tag` (value 1/0, psid, whole tag as `tag[k]`); `/tags` returns 404 there. Page token: public API, JSON.
  Learning (v1.3.139, `scout/pancake_learn.py`, read only): reads chats answered by the named staff (names typed by the owner, never commit them) + `tags_update_histories`,
  masks phones/addresses/accounts, AI writes an editable playbook + real Q/A pairs into `pancake_cach_chat.json`; `pancake_chat.compose` uses both and returns JSON
  (reply/handoff/tag/order). v1.3.140: 92 days / all chats, masked reads cached in `pancake_da_doc.jsonl` for resume, AI reads max 600 picked chats, stats + pairs use all. Held-out chats are compared AI vs staff. Auto-send = next step, only after the owner confirms real send/tag and approves the playbook.
  v1.3.142: AI phase resumes from `pancake_hoc_do.json`; Gemini 429/5xx/timeout falls through to the next model (`LLM._gemini`), slow batches are split.
  Trial (v1.3.143, `scout/pancake_trial.py`, `/api/pancake/chat_trial_*`): per new customer turn the AI picks bot/reply/human and only LOGS it (never sends or tags),
  compares with the real staff reply, daily money cap, resumes on app start. `scout/claude.py` = Haiku client (key from Settings) used by trial, learning and drafts.
  Auto reply (v1.3.147, `pancake_trial.auto/_auto/_block`, `/api/pancake/chat_trial_auto`, switching on is owner-only): pages in `data()["auto"]` really send the AI's "reply" turns (never creates orders). Default empty; no implicit "all Pages"; Stop / a new trial start clears it. Before each send the thread is re-read; held for people when: newer customer message, staff chatted < 2 h,
  earlier "human" turn still open, odd price, link/brackets, 15 AI messages/24 h. One send per turn, never retried; 3 failures in a row switch it off. AI's own messages show under the token owner's
  name, so they are recognised by hash (`mine`). Real text send confirmed live 28/12/2026; no alert (Telegram/sound) for "Cần người xem" yet.
  v1.3.148: switching auto on / reopening the app looks back `BACK_S` = 30 min, only at customers still waiting (owner twice wrote seconds before pressing the button); 10 parallel workers
  (simulated 70 customers on 10 Pages: 58 s). Claude Haiku 5.5 limit on the Start tier is 4,000 requests and 2M input tokens/min, so it is not the bottleneck.
  v1.3.149: triage JSON has `quick` (send that quick reply verbatim + its photos) and `photos` (AI text + photos of that quick reply), `lock` (human turn blocks the customer until staff acts).
  Photos on pancake.vn: `pages/{p}/contents/facebook?is_reusable=true&async=false` JSON `content_ids`/`urls` → `fb_ids`; then 1 photo = form `content_id/attachment_id/content_url/width/height`,
  ≥ 2 = JSON `content_ids/attachment_ids/content_urls/dimensions`. Text is sent first, photos in a second call with empty `message`. Format comes from an open-source client; photo send + photo matching (TDC08) confirmed live 29/12/2026.
  Tags (v1.3.150, `scout/pancake_tags.py`, owner's rule 29/12/2026): the AI may use only 3 kinds – `chot` (Chưa chốt đơn: clear wish to buy / needs a person to advise), `don` (Đơn chưa lên Data:
  closed + phone, address, colour, qty complete), `mkt` (person tag: hard/urgent). Real tagging only on auto pages (`pancake_trial._tag`), add only, never remove. People names are typed in the app
  (`pancake_the.json`), never in this repo; several matches on a Page → the user picks, never guess.
  Speed (v1.3.151): auto pages wait `FAST_S` = 8 s (trial 25 s), list re-read every `_gap(n)` s, 20 workers, jobs go to a pool so the loop never waits (`BUSY` = in progress). Haiku thinking is
  off for ordinary turns (`claude.turn(think=False)`), on for `pancake_chat._hard` ones (complaints, photos, phone/address). A Botcake message that arrives after the AI read the thread → not sent, judged again.
  Owner keeps both tags (29/12/2026): never remove "Chưa chốt đơn" when adding "Đơn chưa lên Data".
  v1.3.152: background services start before `.env` is loaded into the environment → anything that needs a key at start-up must call `config.load_dotenv()` first (AI silently did not resume in 1.3.143–151).
  v1.3.153: human turn with `lock` false also carries `keep` = one holding message (shop checks and reports back, asks phone/address), really sent once per open question, row stays in "Cần người xem".
  `_warm` pre-downloads reference photos when a Page is switched on (first photo lookup took 128 s live).
  v1.3.154: owner's product photos carry printed colour names; `pancake_products.read_ink` reads printed text (colours, size; never prices) once per photo set → `pancake_chu_trong_anh.json`, added to `knowledge()`.
  Runs in `_warm` (on switch-on, app start, every 30 min) for quick replies about one model or named "mau…". Photos without printed colour names stay unknown on purpose.
  Learning v1.3.155: Claude reads up to `MAX_CLAUDE` chats closely, each labelled won/not (`pancake_learn.won` = phone + closing quick reply or "… Data" tag), pairs from won chats are preferred by `examples`.
  When learning all Pages, cached chats of Pages the present token cannot open are still used; chats answered by the AI itself (`mine`) are skipped. Previous playbook kept in `pancake_cach_chat_cu.json` (undo).
  Owner rules (v1.3.158, 29/12/2026), hard-coded in `compose`, win over the playbook: address needs only 2 levels (ward + province); closing = one fixed sentence ("Shop xin phép lên đơn cho mình ạ. Anh/Chị mua …"),
  quick replies named "chot…" are never sent by the AI.
  Sharing (v1.3.141, `scout/pancake_share.py`): owner pushes the playbook + pairs (zlib/base64 chunks) to hidden tabs `_CACH_CHAT` then `_CACH_CHAT_TT` (sha256) of the
  team Google Sheet; other machines pull on Chat Pancake use (10 min). Never put keys there.
  Page groups: `pancake_nhom_page.json`. Send/tag not yet confirmed on real data. Bank-account replies are never given to the AI. CSS classes there use the `pc*` prefix (short names clash with global styles).
  Products + photo matching (v1.3.144, `scout/pancake_products.py`, `/api/pancake/chat_product_*`): reference photos per bag code from quick-reply images (`find_quick(…, True)` adds `imgs`)
  plus the user's Excel/named images (`pancake_san_pham.json`, `pancake_anh_mau/`). `notes()` turns a customer photo into a `[Ảnh khách gửi: …]` line (one Claude vision call per message, only that Page's models);
  unsure = ask, no match = hand over. Real Pancake photo field names are unverified: on failure the panel shows the field names (`scan.shape`).
  v1.3.159: `look()` = `identify` over all models, then (unsure) a second pass over the 2–3 finalists with 900 px originals; still unsure → the AI names both with prices and sends photos of both (`photos` takes 2 names).
  `#{FULL_NAME}` in quick replies is filled in; other placeholders still block a verbatim send. Tag write confirmed live 29/12/2026.
- KD-TALLC (v1.3.157, owner 29/12/2026): third edition, entry `app_kd.py` sets `edition.KD`; same code + same data folder as MKT-TALLC, only the Pancake chat. `web.page()` hides the rest, `edition.KD_PATHS` is the server-side
  allow-list, `start_services` starts nothing but `pancake_trial.start_guard`. One AI per machine: `applock.AppLock` (OS file lock `pancake_ai.lock`); the app without the lock forwards `chat_trial_*` to the holder
  (`_peer_call`), KD takes over from MKT (`yield`), MKT resumes if KD closes. KD refuses to run the AI next to an MKT-TALLC older than itself (`_old_main`). Any new background service must be kept out of KD.
  CI builds `KD-TALLC.exe` (no Playwright) and replaces it on Drive only once the owner has put a file with that name there. Next step: other machine = key/settings sync + one-AI rule across machines (not built).
- Shopee (v1.3.124, `scout/shopee.py` logic + `scout/shopee_ui.py` HTML/JS spliced into `PAGE`, perm `shopee`): merges the owner's Claude skills. Works only on
  files the seller exports (column guess → user confirms mapping), stores `shopee.json` locally, never touches Shopee. Listing export fills the shop's own
  mass-upload template by hidden row-1 keys (`ps_*`), data from row 7. Images come from the Muse studio. File layouts other than that template are assumed from
  column names, not yet checked on real exports. Next step if the owner gets Shopee Open Platform keys: read/write through the official API (never the
  seller-centre internal API used by the old skill).

## Rules
- Repo is **public**: never commit secrets, `.env`, tokens, real data. Keys are entered by the user in the app's Settings.
- Never ask the user for passwords/API keys in chat.
- Facebook: don't bypass checkpoints/CAPTCHAs; respect rate limits (the main account got "using too fast" blocks – keep pacing).
- Confirm before anything that posts, deletes, cancels FB schedules, pauses ads or messages customers.

## Working with the owner
- Every request so far ended with "release it and send me the link": one feature/fix per release.
- Owner can't run code; verify UI with Playwright screenshots (Chromium at `/opt/pw-browsers/chromium` in cloud sessions).
- Owner asked how to dodge Facebook spam flags: help only with legitimate pacing/variety (rotation, random times,
  limits), never with evading detection.

## Open items (as of 2026-12-18)
- Security fixes from the claude.ai review shipped in v1.3.100–v1.3.103 (staff Google key + locked accounts tab,
  slim export + key rotation, DPAPI for .env/Telegram/Google key files, Host-header check). Do not write vulnerability
  details into this public repo.
- Unverified on real Facebook: inbox send, cancel/move schedule on FB, Story API (gets "(#10) Permission Denied"),
  rotation mode (v1.3.104–105) and the inbox token fix (v1.3.106) – owner was asked to test and report back.
- Main FB account is restricted; user may use the "⏸ Tạm dừng đăng" switch (v1.3.96+).
