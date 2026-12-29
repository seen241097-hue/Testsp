"""Giao diện mục Shopee (HTML + JS), được web.py ghép vào PAGE. Nhãn, số liệu từ file luôn qua esc()."""

_FILE = ('<label class="ghost spf" style="display:inline-block;cursor:pointer;border:1px solid #353941;border-radius:8px;padding:8px 14px;margin:0;font-size:14px">'
         '{t}<input type="file" accept="{a}" data-kind="{k}" class="spfile" style="display:none"></label>')


def _file(kind: str, label: str, accept: str = ".xlsx,.csv") -> str:
    return _FILE.format(k=kind, t=label, a=accept)


HTML = r"""<div id="v_shopee" class="hide">
<style>#v_shopee .g{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:4px 12px}#v_shopee .g label{margin:8px 0 2px;font-size:12.5px}#v_shopee input.c{width:100px;margin:0;padding:5px 7px;font-size:13px;text-align:right}
#v_shopee td{font-size:13.5px;vertical-align:top}#v_shopee .b{width:auto;margin:0;padding:8px 16px;font-size:14px}#v_shopee .s{width:auto;margin:0;padding:5px 10px;font-size:13px}#v_shopee .card+.card{margin-top:16px}#v_shopee .tbl{max-height:620px}
#v_shopee .hint{font-size:12.5px;color:var(--mute);margin-top:6px}#spmap .tbl{max-height:200px}</style>
<div id="spmap" class="hide" style="position:fixed;inset:0;z-index:800;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center"><div class="card" style="width:min(860px,94vw);max-height:90vh;overflow:auto" id="spmapin"></div></div>

<div class="spsec" id="sp_price">
 <section class="card"><h2>1. Đưa giá vào app</h2>
  <div class="frow">@@price@@@@cost@@<span class="muted" id="sp_at_price"></span></div>
  <div class="hint">File giá: Kênh Người bán → Sản phẩm → Cập nhật hàng loạt → tải "Thông tin bán hàng". Giá nhập: file Excel có 2 cột SKU và Giá nhập, hoặc gõ thẳng vào bảng dưới.</div></section>
 <section class="card"><h2>2. Các khoản trừ</h2><div class="g">
  <div><label>Phí sàn (%)</label><input data-set="fee" inputmode="decimal" placeholder="xem trên Shopee"></div>
  <div><label>Chi quảng cáo (% giá bán)</label><input data-set="ads" inputmode="decimal"></div>
  <div><label>Phí đóng gói mỗi đơn (đ)</label><input data-set="pack" inputmode="decimal"></div>
  <div><label>Lãi tối thiểu (%)</label><input data-set="margin" inputmode="decimal"></div>
  <div><label>Shop đang giảm chung (%)</label><input data-set="shop_disc" inputmode="decimal"></div></div>
  <div class="frow"><button class="b" data-saveset="price">Lưu và tính lại</button></div>
  <div class="hint">Phí sàn cộng mọi khoản Shopee thu trên đơn: phí cố định, phí thanh toán, phí dịch vụ. File của Shopee thường ghi giá gốc, nên nếu shop đang chạy giảm giá thì nhập % giảm chung, hoặc sửa "Giá đang bán" từng dòng.</div></section>
 <section class="card"><div class="frow" style="margin-top:0"><h2 style="margin:0">3. Kết quả</h2><div class="chips" id="sp_pf"></div><input id="sp_pq" placeholder="Tìm tên, SKU" style="width:200px;margin:0;padding:6px 9px;font-size:14px">
  <label class="chk" style="margin:0"><input type="checkbox" id="sp_same" checked> Điền 1 dòng, áp cho các phân loại còn trống của cùng sản phẩm</label><a href="/api/shopee/export?kind=price" class="spdl">⬇ Excel</a></div><div id="sp_prows"></div></section>
 <section class="card"><h2>Shopee mời tham gia sale: nhận hay không?</h2>
  <div class="frow">@@sale@@<span class="flab">Giảm tối đa so với giá đang bán (%)</span><input data-set="max_disc" class="c" inputmode="decimal"><button class="s ghost" data-saveset="price">Tính lại</button><span class="muted" id="sp_at_sale"></span><a href="/api/shopee/export?kind=sale" class="spdl">⬇ Excel</a></div>
  <div class="hint">File cần có mã hoặc SKU và giá Shopee đề xuất. App chỉ tư vấn, người bán tự bấm xác nhận trên Shopee.</div><div id="sp_srows"></div></section>
</div>

<div class="spsec" id="sp_list">
 <section class="card"><div class="frow" style="margin-top:0"><h2 style="margin:0">Sản phẩm chờ đăng</h2><button class="b" id="sp_dnew">+ Thêm sản phẩm</button></div><div id="sp_drows"></div></section>
 <section class="card hide" id="sp_dform"><h2 id="sp_dt">Thêm sản phẩm</h2>
  <div class="g"><div><label>Mã sản phẩm *</label><input data-d="code"></div><div><label>Tên gọi ngắn</label><input data-d="name" placeholder="vd: Túi du lịch size lớn"></div><div><label>Mã ngành hàng</label><input data-d="category" placeholder="xem trong file mẫu"></div>
   <div><label>Giá bán (đ) *</label><input data-d="price" inputmode="decimal"></div><div><label>Tồn kho *</label><input data-d="stock" inputmode="numeric"></div><div><label>Cân nặng đóng gói (gram) *</label><input data-d="weight" inputmode="decimal"></div>
   <div><label>Dài (cm)</label><input data-d="length" inputmode="decimal"></div><div><label>Rộng (cm)</label><input data-d="width" inputmode="decimal"></div><div><label>Cao (cm)</label><input data-d="height" inputmode="decimal"></div></div>
  <div class="two" style="align-items:flex-start;gap:12px"><div style="flex:1"><label>Thông tin thật của sản phẩm (AI chỉ viết theo ô này)</label><textarea data-d="info" rows="5" placeholder="Chất liệu, kích thước, sức chứa, số ngăn, dây đeo, công dụng…"></textarea></div>
   <div style="flex:1"><label>Tên nhóm phân loại</label><input data-d="group" placeholder="Màu sắc"><label>Phân loại, mỗi dòng một loại: tên | giá | tồn</label><textarea data-d="variants" rows="3" placeholder="Đen | 499000 | 100&#10;Hồng | | 50"></textarea><div class="hint">Bỏ trống giá, tồn thì lấy theo sản phẩm.</div></div></div>
  <div class="frow"><button class="b" id="sp_ai">✨ AI viết tên và mô tả</button><span id="sp_aimsg" class="muted"></span></div>
  <label>Tên trên Shopee <span class="muted" id="sp_tl"></span></label><input data-d="title"><label>Mô tả <span class="muted" id="sp_dl"></span></label><textarea data-d="desc" rows="10"></textarea>
  <label>Ảnh</label><div class="frow" style="margin-top:4px"><button class="s ghost" id="sp_ipick">Chọn từ ảnh AI Muse đã làm</button><button class="s ghost" id="sp_igo">🎨 Sang Chỉnh ảnh AI Muse</button><span class="hint" style="margin:0">Ảnh đầu tiên là ảnh bìa</span></div>
  <div id="sp_imgs" class="frow"></div><div id="sp_igrid" class="igrid hide" style="max-height:330px;overflow:auto"></div>
  <details><summary>Có sẵn link ảnh trên mạng</summary><textarea data-d="urls" rows="2" placeholder="Mỗi dòng một link, link đầu là ảnh bìa"></textarea></details>
  <div id="sp_derr" style="margin-top:10px"></div><div class="frow"><button class="b" id="sp_dsave">Lưu và soát lỗi</button><button class="b ghost" id="sp_dclose">Đóng</button></div></section>
 <section class="card"><h2>Tải lên Shopee</h2><div class="frow"><label class="ghost spf" style="display:inline-block;cursor:pointer;border:1px solid #353941;border-radius:8px;padding:8px 14px;margin:0;font-size:14px">Chọn file mẫu trống của Shopee<input type="file" accept=".xlsx" id="sp_tpl" style="display:none"></label><span class="muted" id="sp_tplst"></span></div>
  <div id="sp_ch" class="frow"></div>
  <div class="frow"><a class="spdl" href="/api/shopee/export?kind=listing">⬇ File đăng hàng loạt (các mã đã duyệt)</a><a class="spdl" href="/api/shopee/export?kind=images">⬇ Ảnh theo từng mã</a></div>
  <div class="hint">Lấy file mẫu: Kênh Người bán → Sản phẩm → Đăng hàng loạt → tải file mẫu. Tải file app xuất lên đúng chỗ đó, rồi thêm ảnh theo từng mã và bấm đăng. App không tự đăng.</div>
  <details><summary>Từ cấm</summary><textarea data-set="banned" rows="3"></textarea><div class="hint">Cách nhau bằng dấu phẩy. Đây là danh sách gợi ý, hãy bổ sung theo quy định hiện hành của Shopee.</div><button class="s" data-saveset="list" style="margin-top:6px">Lưu từ cấm</button></details></section>
</div>

<div class="spsec" id="sp_promo">
 <section class="card"><h2>Tính lãi trước khi tạo khuyến mãi</h2><div class="g">
  <div><label>Loại</label><select data-p="type" id="sp_ptype"></select></div><div><label>Tên chương trình</label><input data-p="name" placeholder="vd: Sale 1/1"></div>
  <div><label>Giảm theo</label><select data-p="unit"><option value="pct">Phần trăm (%)</option><option value="vnd">Số tiền (đ)</option></select></div><div><label>Mức giảm *</label><input data-p="value" inputmode="decimal"></div>
  <div data-only="voucher follow"><label>Giảm tối đa (đ)</label><input data-p="cap" inputmode="decimal"></div><div data-only="voucher follow"><label>Đơn tối thiểu (đ)</label><input data-p="min" inputmode="decimal"></div>
  <div data-only="combo"><label>Mua mấy sản phẩm</label><input data-p="qty" value="2" inputmode="numeric"></div><div><label>Số lượt dùng</label><input data-p="uses" inputmode="numeric"></div>
  <div><label>Bắt đầu</label><input data-p="start" type="datetime-local"></div><div><label>Kết thúc</label><input data-p="end" type="datetime-local"></div><div><label>Chỉ áp cho sản phẩm có chữ</label><input data-p="q" placeholder="để trống = cả shop"></div></div>
  <div class="frow"><button class="b" id="sp_pcalc">Tính lãi</button><button class="b ghost hide" id="sp_psave">Lưu vào danh sách cần tạo</button><span id="sp_pmsg"></span></div>
  <div class="hint">Lấy giá, giá nhập và phí từ mục Soát giá. Tính cho một đơn, phí sàn và quảng cáo tính trên số tiền sau giảm.</div><div id="sp_pres"></div></section>
 <section class="card"><h2>Danh sách cần tạo trên Shopee</h2><div id="sp_plist"></div><div class="hint">Tạo tại Kênh Người bán → Kênh Marketing, xong thì đánh dấu Đã tạo.</div></section>
</div>

<div class="spsec" id="sp_returns">
 <section class="card"><h2>Kho kiểm hàng</h2><div class="g"><div><label>Mã đơn hoặc mã vận đơn (quét được)</label><input id="sp_ko"></div><div><label>Tình trạng</label><select id="sp_kr"></select></div><div style="grid-column:span 2"><label>Ghi chú: thiếu, sai, hỏng gì</label><input id="sp_kn"></div><div><label>Người kiểm</label><input id="sp_kb"></div></div>
  <div class="frow"><button class="b" id="sp_ksave">Ghi kết quả</button><span id="sp_kmsg" class="muted"></span></div><div class="hint">Nhớ quay video lúc mở kiện, Shopee hay đòi khi yêu cầu bồi thường.</div></section>
 <section class="card"><div class="frow" style="margin-top:0"><h2 style="margin:0">Việc cần làm</h2>@@returns@@<span class="muted" id="sp_at_returns"></span><a href="/api/shopee/export?kind=returns" class="spdl">⬇ Excel</a></div>
  <div class="hint">File: Kênh Người bán → Quản lý đơn hàng → Trả hàng/Hoàn tiền hoặc Đơn huỷ → Xuất. Nhập file mới không làm mất kết quả kho đã ghi.</div><div class="chips" id="sp_rf" style="margin-top:10px"></div><div id="sp_rrows"></div></section>
</div>

<div class="spsec" id="sp_ads">
 <section class="card"><h2>Số liệu và mức chấm</h2><div class="frow">@@ads@@<span class="muted" id="sp_at_ads"></span></div><div class="g">
  <div><label>File gồm mấy ngày</label><input data-set="days" inputmode="numeric"></div><div><label>Biên lãi gộp trước quảng cáo (%) *</label><input data-set="gross" inputmode="decimal"></div><div><label>Giá trị đơn trung bình (đ)</label><input data-set="aov" inputmode="decimal" placeholder="trống = tính từ file"></div>
  <div><label>ROAS muốn đạt</label><input data-set="target" inputmode="decimal" placeholder="trống = hoà vốn × 1,5"></div><div><label>Tổng ngân sách tối đa/ngày (đ)</label><input data-set="cap" inputmode="decimal"></div><div><label>Mỗi lần tăng (đ)</label><input data-set="step" inputmode="decimal"></div></div>
  <div class="frow"><button class="b" data-saveset="ads">Lưu và chấm lại</button><a href="/api/shopee/export?kind=ads" class="spdl">⬇ Excel</a></div>
  <div class="hint">Biên lãi gộp = (giá bán − giá nhập − phí sàn) ÷ giá bán. File: trang Quảng cáo Shopee → chọn 7 ngày → Xuất dữ liệu. App chỉ đề xuất, không đổi quảng cáo.</div></section>
 <section class="card"><div id="sp_asum"></div><div id="sp_arows"></div></section>
</div>

<div class="spsec" id="sp_video">
 <section class="card"><h2>Lịch đăng Shopee Video</h2><div class="g"><div><label>Ngày *</label><input id="sv_date" type="date"></div><div><label>Giờ</label><input id="sv_time" type="time"></div><div><label>Mã sản phẩm gắn</label><input id="sv_code"></div><div><label>Tiêu đề *</label><input id="sv_title"></div><div><label>File video</label><input id="sv_file" placeholder="vd: TT04.mp4"></div></div>
  <div class="frow"><button class="b" id="sv_add">Thêm vào lịch</button></div><div class="hint">App nhắc lịch và ghi kết quả, đăng video thì làm trên Shopee.</div></section>
 <section class="card"><div id="sp_vsum"></div><div id="sp_vrows"></div></section>
</div>

<div class="spsec" id="sp_chat">
 <section class="card"><h2>Soạn nháp trả lời khách</h2><label>Tin nhắn của khách</label><textarea id="sc_msg" rows="4"></textarea><label>Thông tin sản phẩm khách hỏi (nếu có)</label><textarea id="sc_pro" rows="3"></textarea>
  <div class="frow"><button class="b" id="sc_go">✨ Soạn nháp</button><span id="sc_draft_st" class="muted"></span></div><div id="sc_out" class="hide"><div id="sc_warn"></div><textarea id="sc_rep" rows="5" style="margin-top:8px"></textarea><button class="s" id="sc_copy" style="margin-top:6px">Chép câu trả lời</button></div></section>
 <section class="card"><h2>AI dựa vào đâu để trả lời</h2><label>Chính sách shop: đổi trả, giao hàng, bảo hành, giờ làm việc</label><textarea data-set="policy" rows="5"></textarea><label>Câu khách hay hỏi và câu trả lời mẫu</label><textarea data-set="faq" rows="6"></textarea><label>Cách xưng hô</label><input data-set="tone"><div class="frow"><button class="b" data-saveset="chat">Lưu</button></div></section>
</div>
</div>
"""
for _k, _t in (("price", "Chọn file giá sản phẩm"), ("cost", "Chọn file giá nhập"), ("sale", "Chọn file lời mời sale"), ("returns", "Chọn file đơn hoàn"), ("ads", "Chọn file quảng cáo")):
    HTML = HTML.replace(f"@@{_k}@@", _file(_k, _t))

JS = r"""
const SP={part:"price",d:{},pf:"",rf:"",cur:null,imgs:[],lim:300};
const spN=x=>x==null?"–":Math.round(x).toLocaleString("vi-VN"),spQ=s=>document.querySelectorAll("#v_shopee "+s);
async function spPost(act,b){let r,j;try{r=await post("/api/shopee/"+act,b);j=await r.json()}catch(e){alert("Không kết nối được app, thử lại");return null}if(!r.ok){alert(j.error||"Có lỗi");return null}return j}
const spTag=(t,c)=>`<span class="tag ${c||""}">${esc(t)}</span>`;
const SPC={"LỖ":"t-no","Giảm quá giá bán":"t-no","SÁT LÃI":"t-unk","ĐỦ LÃI":"t-ok","THẮNG":"t-ok","THUA":"t-no","TIỀM NĂNG":"t-unk","Nhận":"t-ok","Sửa giá":"t-unk","Từ chối":"t-no"};
function spOpen(part){SP.part=part;spQ(".spsec").forEach(x=>x.classList.toggle("hide",x.id!=="sp_"+part));spLoad(true)}
async function spLoad(fill){const part=SP.part;let d;try{const r=await fetch("/api/shopee?part="+part);if(!r.ok)return;d=await r.json()}catch(e){return}if(part!==SP.part)return;SP.d=d;
  if(fill)spQ("#sp_"+part+" [data-set]").forEach(e=>{const v=d.settings[e.dataset.set];e.value=v==null?"":typeof v==="number"?v.toLocaleString("vi-VN"):v});
  for(const k of ["price","sale","returns","ads"]){const e=$("sp_at_"+k),a=d.at[k];if(e)e.textContent=a?`${a.file} · ${a.time} · ${spN(a.ok)} dòng`+(a.skip?` · bỏ qua ${spN(a.skip)} dòng không đủ dữ liệu`:""):"chưa có file"}
  ({price:spPrice,list:spList,promo:spPromo,returns:spRet,ads:spAds,video:spVid,chat(){}})[part]()}
async function spSet(root){const b={};root.querySelectorAll("[data-set]").forEach(e=>b[e.dataset.set]=e.value);return spPost("settings",b)}
$("v_shopee").addEventListener("click",async e=>{const t=e.target,s=t.closest("[data-saveset]");
  if(s){if(await spSet($("sp_"+s.dataset.saveset))){await spLoad(true);const o=s.textContent;s.textContent="Đã lưu ✓";setTimeout(()=>s.textContent=o,1200)}return}
  const a=t.closest("a.spdl");if(a){e.preventDefault();let r;try{r=await fetch(a.getAttribute("href"))}catch(x){alert("Không tải được");return}if(!r.ok){alert((await r.json()).error);return}
    const u=URL.createObjectURL(await r.blob()),l=document.createElement("a");l.href=u;l.download=decodeURIComponent((r.headers.get("Content-Disposition")||"").split("''")[1]||"shopee.xlsx");l.click();setTimeout(()=>URL.revokeObjectURL(u),5000);if(SP.part==="list")spLoad()}});
/* nhập file */
spQ(".spfile").forEach(i=>i.onchange=async()=>{const f=i.files[0];i.value="";if(!f)return;if(f.size>30e6){alert("File quá 30 MB, hãy chia nhỏ");return}
  const m=await spPost("parse",{kind:i.dataset.kind,name:f.name,data:await toData(f)});if(m)spMap(m)});
function spMap(m){$("spmap").classList.remove("hide");$("spmap").style.display="flex";$("spmapin").innerHTML=`<h2>Kiểm tra cột: ${esc(m.file)}</h2><div class="muted">${spN(m.rows)} dòng. App đã đoán sẵn, xem lại cho đúng rồi bấm Nhập.</div><div class="g">`+
  m.fields.map(f=>`<div><label>${esc(f.label)}${f.need?" *":""}</label><select data-map="${f.key}"><option value="-1">(không có)</option>${m.headers.map((h,i)=>`<option value="${i}" ${i===f.col?"selected":""}>${esc(h.slice(0,60))}</option>`).join("")}</select></div>`).join("")+
  `</div><div class="tbl"><table><tr>${m.headers.map(h=>`<th>${esc(h.slice(0,40))}</th>`).join("")}</tr>${m.sample.map(r=>`<tr>${r.map(c=>`<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table></div><div class="frow"><button class="b" id="spmgo">Nhập</button><button class="b ghost" id="spmno">Thôi</button></div>`;
  const close=()=>{$("spmap").classList.add("hide");$("spmap").style.display="none"};$("spmno").onclick=close;
  $("spmgo").onclick=async()=>{const map={};document.querySelectorAll("#spmap [data-map]").forEach(s=>map[s.dataset.map]=+s.value);$("spmgo").disabled=true;const r=await spPost("import",{token:m.token,map});$("spmgo").disabled=false;if(!r)return;close();await spLoad();
    if(m.kind==="cost")alert(`Đã điền giá nhập cho ${r.ok} phân loại.`+(r.missing?` Còn ${r.missing} phân loại không có trong file.`:""))}}
$("spmap").style.display="none";
const spChips=(id,cur,list)=>{$(id).innerHTML=list.map(([k,t,n])=>`<b class="${cur===k?"on":""}" data-k="${esc(k)}">${esc(t)}<small>${n}</small></b>`).join("")};
const spTbl=(h,rows,more)=>`<div class="tbl"><table><tr>${h.map(x=>`<th>${x}</th>`).join("")}</tr>${rows.join("")}</table></div>`+(more||"");
const spPro=r=>`<b>${esc(r.name||r.pid||"")}</b><br><span class="muted">${esc([r.variant,r.sku].filter(Boolean).join(" · "))}</span>`;
/* soát giá */
function spPrice(){const R=SP.d.rows,c=k=>R.filter(r=>r.st===k).length;
  spChips("sp_pf",SP.pf,[["","Tất cả",R.length],...["LỖ","SÁT LÃI","ĐỦ LÃI","Thiếu giá nhập","Thiếu phí sàn"].filter(k=>c(k)).map(k=>[k,k,c(k)])]);spPR();
  $("sp_srows").innerHTML=SP.d.sale.length?`<div style="margin-top:10px">${["Nhận","Sửa giá","Từ chối","Bỏ qua","Chưa tính được"].map(k=>[k,SP.d.sale.filter(r=>r.do===k).length]).filter(x=>x[1]).map(([k,n])=>spTag(k+": "+n,SPC[k])).join("")}</div>`+
    spTbl(["Sản phẩm","Đang bán","Shopee đề xuất","Giảm","Thấp nhất đủ lãi","Nên làm","Giá gửi"],SP.d.sale.slice(0,SP.lim).map(r=>`<tr><td>${spPro(r)}</td><td>${spN(r.now)}</td><td>${spN(r.offer)}</td><td>${r.disc==null?"–":String(r.disc).replace(".",",")+"%"}</td><td>${spN(r.floor)}</td><td>${spTag(r.do,SPC[r.do])}<br><span class="muted">${esc(r.why)}</span></td><td><b>${spN(r.send)}</b></td></tr>`),SP.d.sale.length>SP.lim?`<div class="hint">Hiện ${SP.lim} dòng đầu, tải Excel để xem đủ.</div>`:""):""}
function spPR(){const q=$("sp_pq").value.trim().toLowerCase(),R=SP.d.rows.filter(r=>(!SP.pf||r.st===SP.pf)&&(!q||[r.name,r.variant,r.sku,r.psku,r.pid].join(" ").toLowerCase().includes(q)));
  const inp=(r,f,v,ph)=>`<input class="c" data-key="${esc(r.key)}" data-f="${f}" value="${v==null?"":Number(v).toLocaleString("vi-VN")}" placeholder="${ph}" ${f==="fee"?'style="width:60px"':""}>`;
  $("sp_prows").innerHTML=!SP.d.rows.length?'<div class="muted" style="margin-top:10px">Chưa có sản phẩm. Chọn file giá ở bước 1.</div>':spTbl(["Sản phẩm","Tồn","Giá đang bán","Giá nhập","Phí sàn %","Voucher shop chịu","Lãi mỗi đơn","Thấp nhất đủ lãi",""],
    R.slice(0,SP.lim).map(r=>`<tr><td>${spPro(r)}</td><td>${spN(r.stock)}</td><td>${inp(r,"sale",r.sale_own,spN(r.now))}</td><td>${inp(r,"cost",r.cost,"nhập")}</td><td>${inp(r,"fee",r.fee_own,r.fee==null?"":String(r.fee).replace(".",","))}</td><td>${inp(r,"voucher",r.voucher,"0")}</td><td><b class="${r.profit<0?"LỖI":""}">${spN(r.profit)}</b>${r.pct==null?"":`<br><span class="muted">${String(r.pct).replace(".",",")}%</span>`}</td><td>${spN(r.floor)}</td><td>${spTag(r.st,SPC[r.st])}</td></tr>`),
    R.length>SP.lim?`<div class="hint">Hiện ${SP.lim}/${spN(R.length)} dòng, gõ ô tìm hoặc tải Excel để xem đủ.</div>`:"")}
$("sp_pf").onclick=e=>{const b=e.target.closest("b");if(b){SP.pf=b.dataset.k;spPrice()}};$("sp_pq").oninput=spPR;
$("sp_prows").addEventListener("change",async e=>{const i=e.target;if(!i.dataset.key)return;const id=[i.dataset.key,i.dataset.f];const r=await spPost("cost",{key:id[0],field:id[1],value:i.value,same:$("sp_same").checked});
  const x=document.activeElement,k=x&&x.dataset&&x.dataset.key?[x.dataset.key,x.dataset.f]:null,box=$("sp_prows").querySelector(".tbl"),y=box?box.scrollTop:0;await spLoad();
  const nb=$("sp_prows").querySelector(".tbl");if(nb)nb.scrollTop=y;if(k){const n=[...$("sp_prows").querySelectorAll("input")].find(z=>z.dataset.key===k[0]&&z.dataset.f===k[1]);if(n){n.focus();n.select()}}});
/* đăng sản phẩm */
function spList(){const D=SP.d;
  $("sp_drows").innerHTML=D.drafts.length?spTbl(["Mã","Tên","Ảnh","Soát lỗi","Duyệt",""],D.drafts.map(r=>`<tr><td><b>${esc(r.code)}</b></td><td>${esc(r.title||r.name)}<br><span class="muted">${spN(+String(r.price).replace(/[.,]/g,""))} đ${r.vars?` · ${r.vars} phân loại`:""}</span></td><td>${r.imgs.length||(r.urls||"").split(/\s+/).filter(Boolean).length}</td>
    <td>${r.errors.length?`<span class="LỖI">${r.errors.map(esc).join("<br>")}</span>`:spTag("Không lỗi","t-ok")}${r.warns.length?`<br><span class="muted">${r.warns.map(esc).join("<br>")}</span>`:""}</td>
    <td><label class="chk" style="margin:0"><input type="checkbox" data-ok="${r.id}" ${r.ok?"checked":""}> Duyệt</label>${r.exported?`<br><span class="muted">đã xuất ${esc(r.exported)}</span>`:""}</td><td style="white-space:nowrap"><button class="s ghost" data-edit="${r.id}">Sửa</button> <button class="s ghost" data-del="${r.id}">Xoá</button></td></tr>`)):'<div class="muted" style="margin-top:10px">Chưa có sản phẩm nào.</div>';
  $("sp_tplst").textContent=D.tpl?"đã có file mẫu, chọn ngày "+D.tpl.at:"chưa có file mẫu";
  $("sp_ch").innerHTML=D.tpl&&D.tpl.channels.length?'<span class="flab">Vận chuyển bật cho sản phẩm:</span>'+D.tpl.channels.map(c=>`<label class="chk"><input type="checkbox" data-ch="${esc(c.key)}" ${D.settings.channels.includes(c.key)?"checked":""}> ${esc(c.name)}</label>`).join(""):""}
$("sp_ch").onchange=async()=>{await spPost("settings",{channels:[...$("sp_ch").querySelectorAll("input:checked")].map(x=>x.dataset.ch)});spLoad()};
$("sp_tpl").onchange=async()=>{const f=$("sp_tpl").files[0];$("sp_tpl").value="";if(f&&await spPost("template",{data:await toData(f)}))spLoad()};
function spForm(r){SP.cur=r||{};SP.imgs=[...(SP.cur.imgs||[])];spQ("[data-d]").forEach(e=>e.value=SP.cur[e.dataset.d]||"");if(!r)spQ('[data-d="group"]')[0].value="Màu sắc";$("sp_dt").textContent=r?"Sửa "+(r.code||r.name):"Thêm sản phẩm";$("sp_dform").classList.remove("hide");$("sp_igrid").classList.add("hide");$("sp_derr").innerHTML="";$("sp_aimsg").textContent="";spImgs();spLen();$("sp_dform").scrollIntoView({behavior:"smooth"})}
const spBody=()=>{const b={id:SP.cur&&SP.cur.id,imgs:SP.imgs};spQ("[data-d]").forEach(e=>b[e.dataset.d]=e.value);return b};
const spLen=()=>{$("sp_tl").textContent=[...spQ('[data-d="title"]')[0].value].length+"/120";$("sp_dl").textContent=[...spQ('[data-d="desc"]')[0].value].length+"/3000"};
$("sp_dform").addEventListener("input",spLen);$("sp_dnew").onclick=()=>spForm();$("sp_dclose").onclick=()=>$("sp_dform").classList.add("hide");
const spImgU=p=>"/api/img/file?p="+encodeURIComponent(p);
function spImgs(){$("sp_imgs").innerHTML=SP.imgs.map((p,i)=>`<div class="thumb"><img src="${esc(spImgU(p))}"><b data-rm="${i}">✕</b></div>`).join("")}
$("sp_imgs").onclick=e=>{if(e.target.dataset.rm!=null){SP.imgs.splice(+e.target.dataset.rm,1);spImgs()}};$("sp_igo").onclick=()=>nav("imged");
$("sp_ipick").onclick=async()=>{const g=$("sp_igrid");if(!g.classList.contains("hide")){g.classList.add("hide");return}const r=await fetch("/api/img/jobs");if(!r.ok){alert((await r.json()).error);return}
  const L=(await r.json()).jobs.flatMap(j=>j.outputs||[]);g.classList.remove("hide");g.innerHTML=L.length?L.map(p=>`<div class="ic"><img loading="lazy" src="${esc(spImgU(p))}" data-p="${esc(p)}" style="cursor:pointer" title="Bấm để thêm"></div>`).join(""):'<div class="muted">Chưa có ảnh nào. Bấm "Sang Chỉnh ảnh AI Muse" để làm ảnh trước.</div>'};
$("sp_igrid").onclick=e=>{const p=e.target.dataset.p;if(!p)return;if(SP.imgs.includes(p))SP.imgs=SP.imgs.filter(x=>x!==p);else if(SP.imgs.length<9)SP.imgs.push(p);else alert("Tối đa 9 ảnh");spImgs()};
$("sp_ai").onclick=async()=>{const b=$("sp_ai");if(spQ('[data-d="desc"]')[0].value.trim()&&!confirm("AI sẽ viết đè tên và mô tả đang có. Tiếp tục?"))return;b.disabled=true;$("sp_aimsg").textContent="AI đang viết…";const cur=SP.cur,r=await spPost("ai",spBody());b.disabled=false;$("sp_aimsg").textContent="";if(!r||cur!==SP.cur)return;
  spQ('[data-d="title"]')[0].value=r.title;spQ('[data-d="desc"]')[0].value=r.desc;spLen();$("sp_aimsg").textContent=r.missing.length?"Nên bổ sung: "+r.missing.join("; "):"Xong, đọc lại trước khi lưu"};
$("sp_dsave").onclick=async()=>{const r=await spPost("draft",spBody());if(!r)return;SP.cur=r;$("sp_derr").innerHTML=(r.errors.length?`<div class="LỖI"><b>Cần sửa:</b><br>${r.errors.map(esc).join("<br>")}</div>`:'<b style="color:var(--acc)">Đã lưu, không có lỗi. Tích Duyệt ở bảng trên để xuất file.</b>')+(r.warns.length?`<div class="muted">${r.warns.map(esc).join("<br>")}</div>`:"");spLoad()};
$("sp_drows").addEventListener("click",async e=>{const t=e.target;if(t.dataset.edit)spForm(SP.d.drafts.find(x=>x.id===t.dataset.edit));if(t.dataset.del&&confirm("Xoá sản phẩm này khỏi danh sách trong app?")){await spPost("delete",{kind:"drafts",id:t.dataset.del});if(SP.cur&&SP.cur.id===t.dataset.del)$("sp_dform").classList.add("hide");spLoad()}});
$("sp_drows").addEventListener("change",async e=>{if(e.target.dataset.ok){await spPost("draft_ok",{id:e.target.dataset.ok,ok:e.target.checked});spLoad()}});
/* khuyến mãi */
const spPB=()=>{const b={};spQ("[data-p]").forEach(e=>b[e.dataset.p]=e.closest("[data-only]")&&e.closest("[data-only]").classList.contains("hide")?"":e.value);return b};
const spPT=()=>{const t=$("sp_ptype").value;spQ("[data-only]").forEach(x=>x.classList.toggle("hide",!x.dataset.only.split(" ").includes(t)))};
const spStale=()=>{$("sp_psave").classList.add("hide");$("sp_pres").innerHTML="";$("sp_pmsg").textContent=""};
$("sp_ptype").onchange=spPT;$("sp_promo").addEventListener("input",e=>{if(e.target.dataset.p)spStale()});
function spPromo(){const D=SP.d;if(!$("sp_ptype").options.length)$("sp_ptype").innerHTML=Object.entries(D.types).map(([k,t])=>`<option value="${k}">${esc(t)}</option>`).join("");spPT();if(!D.products)$("sp_pmsg").textContent="Chưa có sản phẩm, vào Soát giá nhập file giá trước";
  $("sp_plist").innerHTML=D.promos.length?spTbl(["Chương trình","Mức giảm","Thời gian","Kiểm tra lãi","Đã tạo",""],D.promos.map(p=>`<tr><td><b>${esc(p.name||D.types[p.type])}</b><br><span class="muted">${esc(D.types[p.type])}${p.q?" · sản phẩm có chữ "+esc(p.q):" · cả shop"}</span></td><td>${esc(p.value)}${p.unit==="pct"?"%":" đ"}${p.cap?`<br><span class="muted">tối đa ${esc(p.cap)} đ</span>`:""}${p.min?`<br><span class="muted">đơn từ ${esc(p.min)} đ</span>`:""}${p.type==="combo"?`<br><span class="muted">mua ${esc(p.qty)}</span>`:""}${p.uses?`<br><span class="muted">${esc(p.uses)} lượt</span>`:""}</td><td>${esc(p.start.replace("T"," "))}<br>${esc(p.end.replace("T"," "))}</td>
    <td>${p.bad?spTag(p.bad+" mã lỗ","t-no"):""}${p.thin?spTag(p.thin+" mã sát lãi","t-unk"):""}${p.unknown?spTag(p.unknown+" mã thiếu giá nhập/phí"):""}${!p.bad&&!p.thin&&!p.unknown?spTag("Đủ lãi","t-ok"):""}<br><span class="muted">tính lúc ${esc(p.at)}</span></td><td><label class="chk" style="margin:0"><input type="checkbox" data-pd="${p.id}" ${p.done?"checked":""}> Đã tạo</label></td><td><button class="s ghost" data-px="${p.id}">Xoá</button></td></tr>`)):'<div class="muted">Chưa có.</div>'}
$("sp_pcalc").onclick=async()=>{const r=await spPost("promo_calc",spPB());if(!r)return;const c=r.count,bad=c["LỖ"]+c["Giảm quá giá bán"];$("sp_psave").classList.remove("hide");
  $("sp_pmsg").innerHTML=(bad?spTag(bad+" mã lỗ","t-no"):"")+(c["SÁT LÃI"]?spTag(c["SÁT LÃI"]+" mã sát lãi","t-unk"):"")+(c["ĐỦ LÃI"]?spTag(c["ĐỦ LÃI"]+" mã đủ lãi","t-ok"):"")+(r.unknown?spTag(r.unknown+" mã thiếu giá nhập/phí"):"")+(r.uses?` <span class="muted">Dùng hết lượt thì giảm nhiều nhất ${spN(r.spend)} đ</span>`:"");
  $("sp_pres").innerHTML=spTbl(["Sản phẩm","Đang bán","Mua","Khách trả","Lãi đơn này","Giảm tối đa còn đủ lãi",""],r.rows.slice(0,SP.lim).map(x=>`<tr><td>${spPro(x)}</td><td>${spN(x.now)}</td><td>${x.n}</td><td>${spN(x.pay)}</td><td><b class="${x.profit<0?"LỖI":""}">${spN(x.profit)}</b>${x.pct==null?"":` <span class="muted">${String(x.pct).replace(".",",")}%</span>`}</td><td>${x.max_off==null?"–":String(x.max_off).replace(".",",")+"%"}</td><td>${spTag(x.st,SPC[x.st])}</td></tr>`),r.rows.length>SP.lim?`<div class="hint">Hiện ${SP.lim} mã đáng lo nhất trên ${spN(r.rows.length)}.</div>`:"")};
$("sp_psave").onclick=async()=>{if(await spPost("promo_save",spPB())){spStale();spLoad()}};
$("sp_plist").onclick=async e=>{const t=e.target;if(t.dataset.px&&confirm("Xoá khỏi danh sách trong app?")){await spPost("delete",{kind:"promos",id:t.dataset.px});spLoad()}};$("sp_plist").onchange=async e=>{if(e.target.dataset.pd){await spPost("promo_done",{id:e.target.dataset.pd,done:e.target.checked});spLoad()}};
/* đơn hoàn */
function spRet(){const D=SP.d,R=D.rows;if(!$("sp_kr").options.length)$("sp_kr").innerHTML=D.kho.map(k=>`<option>${esc(k)}</option>`).join("");const n=g=>R.filter(r=>r.g===g).length,name=Object.fromEntries(D.groups);
  spChips("sp_rf",SP.rf,[["","Chưa xong",R.length-n("xong")],...D.groups.filter(g=>n(g[0])).map(([g,t])=>[g,t,n(g)])]);const L=R.filter(r=>SP.rf?r.g===SP.rf:r.g!=="xong");
  $("sp_rrows").innerHTML=!R.length?'<div class="muted" style="margin-top:10px">Chưa có đơn. Chọn file đơn hoàn để bắt đầu.</div>':spTbl(["Đơn","Trạng thái Shopee","Hạn","Giá trị","Đã đền","Kho kiểm","Việc cần làm"],L.slice(0,SP.lim).map(r=>`<tr><td><b>${esc(r.order)}</b><br><span class="muted">${esc([r.track,r.product].filter(Boolean).join(" · ").slice(0,140))}</span></td><td>${esc(r.status||"–")}${r.reason?`<br><span class="muted">${esc(r.reason)}</span>`:""}</td>
    <td>${r.left==null?"–":r.left<0?'<b class="LỖI">quá hạn</b>':`<b class="${r.left<24?"LỖI":""}">còn ${r.left<48?Math.floor(r.left)+" giờ":Math.floor(r.left/24)+" ngày"}</b>`}<br><span class="muted">${esc(r.deadline||"")}</span></td><td>${spN(r.value)}</td><td>${r.g==="la"?"–":`<input class="c" data-comp="${esc(r.order)}" value="${r.comp==null?"":Number(r.comp).toLocaleString("vi-VN")}">`}</td>
    <td>${r.kho?`${spTag(r.kho.result,r.kho.result==="Đủ"?"t-ok":"t-no")}<br><span class="muted">${esc([r.kho.note,r.kho.by].filter(Boolean).join(" · "))}</span><br><a data-unkho="${esc(r.order)}" style="cursor:pointer;font-size:12px">ghi lại</a>`:`<a data-kho="${esc(r.order)}" style="cursor:pointer">Ghi kết quả</a>`}</td>
    <td>${esc(name[r.g])}<br>${esc(r.todo)}${r.claim?`<br><button class="s ghost" data-claim="${esc(r.claim)}" title="${esc(r.claim)}">Chép lý do bồi thường</button>`:""}${r.g==="la"?"":`<br><label class="chk" style="margin:4px 0 0"><input type="checkbox" data-done="${esc(r.order)}" ${r.done?"checked":""}> Đã xử lý xong</label>`}</td></tr>`),L.length>SP.lim?`<div class="hint">Hiện ${SP.lim} đơn đầu, tải Excel để xem đủ.</div>`:"")}
$("sp_rf").onclick=e=>{const b=e.target.closest("b");if(b){SP.rf=b.dataset.k;spRet()}};
const spCopy=async(t,b)=>{try{await navigator.clipboard.writeText(t)}catch(e){const x=document.createElement("textarea");x.value=t;document.body.appendChild(x);x.select();document.execCommand("copy");x.remove()}const o=b.textContent;b.textContent="Đã chép ✓";setTimeout(()=>b.textContent=o,1200)};
$("sp_rrows").addEventListener("click",async e=>{const d=e.target.dataset;if(d.claim)spCopy(d.claim,e.target);if(d.kho){$("sp_ko").value=d.kho;$("sp_kr").focus();$("sp_returns").scrollIntoView({behavior:"smooth"})}
  if(d.unkho&&confirm("Bỏ kết quả kho đã ghi cho đơn này để ghi lại?")){await spPost("ret",{order:d.unkho,act:"unkho"});$("sp_ko").value=d.unkho;spLoad()}});
$("sp_rrows").addEventListener("change",async e=>{const d=e.target.dataset;if(d.done)await spPost("ret",{order:d.done,act:"done",value:e.target.checked});else if(d.comp)await spPost("ret",{order:d.comp,act:"comp",value:e.target.value});else return;spLoad()});
$("sp_ksave").onclick=async()=>{const r=await spPost("kho",{order:$("sp_ko").value,result:$("sp_kr").value,note:$("sp_kn").value,by:$("sp_kb").value});if(!r)return;$("sp_kmsg").textContent=`Đã ghi đơn ${r.order}: ${$("sp_kr").value}`;$("sp_ko").value="";$("sp_kn").value="";$("sp_ko").focus();spLoad()};
$("sp_ko").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();$("sp_kr").focus()}};
/* quảng cáo */
function spAds(){const a=SP.d.ads,f=x=>x==null?"–":String(x).replace(".",",");$("sp_asum").innerHTML=a.rows.length?`<div class="tiles">${[["Đã chi",spN(a.cost)+" đ"],["Doanh số",spN(a.gmv)+" đ"],["ROAS",f(a.roas)],["ROAS hoà vốn",f(a.even)],["ROAS muốn đạt",f(a.target)],["Chi cho mã thua",spN(a.waste)+" đ"]].map(([t,v])=>`<div class="tile"><small>${t}</small><b>${v}</b></div>`).join("")}</div>${a.over?'<div class="LỖI" style="margin-top:8px">Tổng ngân sách đang vượt trần đã đặt, hạ các mã thua trước.</div>':""}`:'<div class="muted">Chưa có số liệu. Chọn file quảng cáo ở trên.</div>';
  $("sp_arows").innerHTML=a.rows.length?spTbl(["Chiến dịch","Ngân sách","Chi phí","Doanh số","ROAS","Đơn","Nên làm"],a.rows.slice(0,SP.lim).map(r=>`<tr><td>${esc(r.name)}<br><span class="muted">${esc([r.cid,r.state].filter(Boolean).join(" · "))}</span></td><td>${spN(r.budget)}</td><td>${spN(r.cost)}</td><td>${spN(r.gmv)}</td><td><b>${f(r.roas)}</b></td><td>${spN(r.orders)}</td><td>${spTag(r.st,SPC[r.st])}<br>${esc(r.do)}${r.to?`: <b>${spN(r.budget)} → ${spN(r.to)}</b>`:""}</td></tr>`)):""}
/* video */
function spVid(){const V=SP.d.videos,t=iso(new Date()),late=V.filter(v=>!v.done&&v.date<=t).length,best=V.filter(v=>v.views!=null||v.orders!=null).sort((a,b)=>(b.orders||0)-(a.orders||0)||(b.views||0)-(a.views||0)).slice(0,3);
  $("sp_vsum").innerHTML=(late?`<div style="color:#f5c26b">Có ${late} video tới ngày mà chưa đánh dấu đã đăng.</div>`:"")+(best.length?`<div class="muted">Tốt nhất: ${best.map(v=>`${esc(v.title||v.file)} (${spN(v.orders||0)} đơn, ${spN(v.views||0)} xem)`).join(" · ")}</div>`:"");
  $("sp_vrows").innerHTML=V.length?spTbl(["Ngày","Video","Sản phẩm","Đã đăng","Xem sau 24 giờ","Đơn sau 24 giờ",""],V.map(v=>`<tr data-v="${v.id}"><td>${esc(v.date.split("-").reverse().join("/"))} ${esc(v.time)}</td><td>${esc(v.title)}<br><span class="muted">${esc(v.file)}</span></td><td>${esc(v.code)}</td><td><input type="checkbox" data-vf="done" style="width:auto" ${v.done?"checked":""}></td><td><input class="c" data-vf="views" value="${v.views??""}"></td><td><input class="c" data-vf="orders" value="${v.orders??""}"></td><td><button class="s ghost" data-vx="1">Xoá</button></td></tr>`)):'<div class="muted">Lịch đang trống.</div>'}
$("sv_add").onclick=async()=>{const b={};for(const k of ["date","time","code","title","file"])b[k]=$("sv_"+k).value;if(await spPost("video",b)){$("sv_title").value=$("sv_file").value="";spLoad()}};
$("sp_vrows").addEventListener("change",async e=>{const tr=e.target.closest("[data-v]"),f=e.target.dataset.vf;if(!f)return;await spPost("video",{...SP.d.videos.find(v=>v.id===tr.dataset.v),[f]:f==="done"?e.target.checked:e.target.value});spLoad()});
$("sp_vrows").addEventListener("click",async e=>{if(e.target.dataset.vx&&confirm("Xoá video này khỏi lịch?")){await spPost("delete",{kind:"videos",id:e.target.closest("[data-v]").dataset.v});spLoad()}});
/* trả lời khách */
$("sc_go").onclick=async()=>{$("sc_go").disabled=true;$("sc_draft_st").textContent="AI đang soạn…";const r=await spPost("reply",{message:$("sc_msg").value,product:$("sc_pro").value});$("sc_go").disabled=false;$("sc_draft_st").textContent="";if(!r)return;
  $("sc_out").classList.remove("hide");$("sc_rep").value=r.reply;$("sc_warn").innerHTML=r.escalate?`<div class="LỖI" style="margin-top:8px"><b>Nên chuyển người phụ trách.</b> ${esc(r.why)}</div>`:'<div class="muted" style="margin-top:8px">Đọc lại rồi chép sang Shopee Chat. App không tự gửi.</div>'};
$("sc_copy").onclick=e=>spCopy($("sc_rep").value,e.target);
"""
