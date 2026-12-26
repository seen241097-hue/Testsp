"""Giao diện mục Chat Pancake (HTML + JS), được web.py ghép vào PAGE. Mọi chữ từ khách/Pancake đều qua esc()."""

HTML = r"""<div id="v_pkchat" class="hide">
<style>
#v_pkchat .pc{display:grid;grid-template-columns:330px minmax(0,1fr) 290px;height:calc(100vh - 128px);min-height:480px;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card)}
#v_pkchat .col{display:flex;flex-direction:column;min-width:0;min-height:0}#v_pkchat .col+.col{border-left:1px solid var(--line)}
#v_pkchat select,#v_pkchat input{margin:0;font-size:13px;padding:8px 10px;width:100%}#v_pkchat .top{padding:10px;border-bottom:1px solid var(--line);display:grid;gap:7px}
#v_pkchat .two{display:grid;grid-template-columns:1fr 1fr;gap:7px}#pc_kind{display:flex;gap:4px;flex-wrap:wrap}
#pc_kind b{font-size:12px;font-weight:500;padding:5px 8px;border-radius:7px;background:#24272c;color:#b9bec5;cursor:pointer}#pc_kind b.on{background:var(--acc);color:#06140c}
#pc_pg{position:absolute;left:8px;right:8px;top:90px;bottom:8px;z-index:6;background:#1b1d21;border:1px solid var(--line);border-radius:10px;box-shadow:0 10px 30px rgba(0,0,0,.5);padding:10px;display:flex;flex-direction:column;gap:8px}#pc_pg.hide{display:none}
#pg_ls{flex:1;overflow:auto;min-height:0}#pg_ls label{display:flex;gap:8px;align-items:center;margin:0;padding:7px 4px;font-size:13px;cursor:pointer;border-bottom:1px solid #26292e}#pg_ls label input{width:auto;flex:none}#pg_ls label span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#pg_ls em{font-style:normal;font-size:11.5px;color:#f5c26b}
#pg_gr{display:flex;flex-wrap:wrap;gap:5px;max-height:90px;overflow:auto}#pg_gr span{background:#1f3a2c;border-radius:7px;padding:5px 8px;font-size:12px;cursor:pointer}#pg_gr u{text-decoration:none;opacity:.6;margin-left:6px}
.pgf{display:grid;grid-template-columns:1fr auto;gap:7px}.pgf button{margin:0;width:auto;padding:8px 12px;font-size:13px}
#pc_list{flex:1;overflow:auto}.pcr{display:grid;grid-template-columns:42px minmax(0,1fr) auto;gap:9px;padding:10px;cursor:pointer;border-bottom:1px solid #26292e;border-left:3px solid transparent}
.pcr:hover{background:#24272c}.pcr.on{background:#1f3a2c;border-left-color:var(--acc)}.pcr .pcn{font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.pcr.pcw .pcn,.pcr.pcw .pcs{font-weight:700;color:#fff}
.pcr .pcs,.pcr .pcp{font-size:12.5px;color:#9aa0a6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.pcr .pcp{font-size:11.5px;color:#6fbf95}.pcr .pct{text-align:right;font-size:11.5px;color:#9aa0a6}
.pcr .pct i{display:inline-block;margin-top:5px;min-width:18px;padding:1px 5px;border-radius:9px;background:#e5484d;color:#fff;font-style:normal;text-align:center}
.pcav{width:42px;height:42px;border-radius:50%;background:#33507a;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;position:relative;overflow:hidden}.pcav img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.pctag{display:inline-block;font-size:11px;line-height:1.3;padding:2px 7px;border-radius:5px;margin:3px 4px 0 0;color:#fff;background:#4a5160;text-shadow:0 1px 1px rgba(0,0,0,.45)}
#pc_head{padding:10px 14px;border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:center;min-height:62px}#pc_msgs{flex:1;overflow:auto;padding:12px 16px}
#pc_msgs .pcd{text-align:center;font-size:11.5px;color:#8b9097;margin:12px 0}.pcm{display:flex;margin:4px 0}.pcm.pcme{justify-content:flex-end}
.pcm>div{max-width:74%;padding:8px 12px;border-radius:14px;background:#2a2d33;font-size:14px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere}.pcm.pcme>div{background:#1d5c40}
.pcm small{display:block;font-size:10.5px;opacity:.6;margin-top:3px}.pcm img{display:block;max-width:220px;max-height:240px;border-radius:9px;margin:4px 0}
#pc_box{border-top:1px solid var(--line);padding:10px;position:relative}#pc_text{margin:0;resize:none;min-height:64px;font-size:14px}#pc_box .pcb{display:flex;gap:8px;margin-top:8px;align-items:center;flex-wrap:wrap}#pc_box button{width:auto;margin:0;padding:8px 14px;font-size:13.5px}
#pc_qk{position:absolute;left:10px;right:10px;bottom:100%;max-height:300px;overflow:auto;background:#1b1d21;border:1px solid var(--line);border-radius:10px;box-shadow:0 -8px 24px rgba(0,0,0,.4);z-index:5}
#pc_qk div{padding:8px 12px;cursor:pointer;border-bottom:1px solid #26292e;font-size:13px}#pc_qk div:hover,#pc_qk div.on{background:#1f3a2c}#pc_qk span{color:#9aa0a6;display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#pc_info{overflow:auto;padding:14px;font-size:13.5px}#pc_info h4{margin:16px 0 6px;font-size:13px;color:#9aa0a6}#pc_info .pctg{cursor:pointer;opacity:.38;font-size:12px;padding:4px 9px}#pc_info .pctg.on{opacity:1}
#pc_note{padding:8px 12px;margin-bottom:8px;border-radius:8px;background:#3a2f14;color:#f5c26b;font-size:13px}
#pc_lr,#pc_tr{max-height:calc(100vh - 128px);overflow:auto}#pc_lr:not(.hide)~.pc,#pc_tr:not(.hide)~.pc{display:none}.lrr{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:8px}#v_pkchat .lrr select{width:auto}.lrr button{width:auto;margin:0;padding:9px 16px}.lrr label{margin:0}
.lrt{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;border-top:1px solid var(--line);padding:10px 0;font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere}.lrt b{display:block;font-size:12px;color:#9aa0a6}
#tr_sum{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0}#tr_sum div{background:#1b1d21;border-radius:9px;padding:9px 14px;font-size:12px;color:#9aa0a6}#tr_sum b{display:block;font-size:18px;color:#fff}
#tr_kind{display:flex;gap:5px;flex-wrap:wrap;margin:8px 0}#tr_kind b{font-size:12.5px;font-weight:500;padding:6px 10px;border-radius:7px;background:#24272c;color:#b9bec5;cursor:pointer}#tr_kind b.on{background:var(--acc);color:#06140c}
.trb{display:inline-block;font-size:12px;font-weight:700;padding:3px 9px;border-radius:6px;margin-bottom:6px;color:#fff}.trb.bot{background:#4a5160}.trb.reply{background:#1d7a4f}.trb.human{background:#b3541e}
.trm{margin-top:8px;display:flex;gap:7px;align-items:center;font-size:12.5px}.trm button{width:auto;margin:0;padding:5px 11px;font-size:12.5px}
#pc_ord{background:#1b1d21;border-radius:8px;padding:10px;margin-top:12px;font-size:13px}#pc_ord a{color:var(--acc);cursor:pointer;font-weight:700}
@media(max-width:1250px){#v_pkchat .pc{grid-template-columns:290px minmax(0,1fr)}#pc_info{display:none}}
</style>
<div id="pc_lr" class="hide card" style="margin-bottom:12px"><div style="display:flex;gap:10px;align-items:center"><b style="flex:1">🎓 Dạy AI theo cách chat của nhân viên</b><a id="lr_x" style="cursor:pointer;color:var(--acc)">Đóng</a></div>
 <div class="muted" style="margin:6px 0 10px">App chỉ đọc các đoạn chat cũ, không gửi tin và không đổi thẻ. Học theo các Page đang chọn ở ô chọn Page.</div>
 <label>Tên nhân viên cần học (đúng tên trên Pancake, cách nhau bằng dấu phẩy)</label><input id="lr_names" maxlength="500" placeholder="Nguyễn Văn A, Trần Thị B">
 <div class="lrr"><label>Trong <select id="lr_days"><option value="3">3 ngày</option><option value="7" selected>7 ngày</option><option value="14">14 ngày</option><option value="30">30 ngày</option><option value="90">3 tháng</option></select></label>
 <label>Số đoạn chat <select id="lr_lim"><option value="50">50 (chạy thử)</option><option value="200" selected>200</option><option value="500">500</option><option value="0">Tất cả (chạy nhiều giờ)</option></select></label>
 <button id="lr_go">Bắt đầu học</button><button class="ghost hide" id="lr_en">Học luôn phần đã đọc</button><button class="ghost hide" id="lr_stop">Tạm dừng</button></div>
 <div id="lr_st" class="muted" style="margin-top:8px"></div>
 <div id="lr_sh"></div>
 <div id="lr_res" class="hide"><h4>Bản cách chat AI đã học (sửa được, AI làm theo bản này)</h4><textarea id="lr_book" maxlength="16000" style="min-height:260px;font-size:13px"></textarea><div class="lrr"><button class="ghost" id="lr_save">Lưu bản đã sửa</button><span id="lr_msg" class="muted"></span></div>
 <h4>So câu AI soạn với câu nhân viên đã trả lời</h4><div id="lr_t"></div></div></div>
<div id="pc_tr" class="hide card" style="margin-bottom:12px"><div style="display:flex;gap:10px;align-items:center"><b style="flex:1">🤖 Chạy thử AI trực Page</b><a id="tr_x" style="cursor:pointer;color:var(--acc)">Đóng</a></div>
 <div class="muted" style="margin:6px 0 10px">Mỗi khi khách nhắn, AI đọc đoạn chat rồi ghi ra nó sẽ làm gì. <b>AI không gửi tin và không gắn thẻ</b>, nhân viên vẫn trả lời như bình thường. Chạy cho các Page đang chọn ở ô chọn Page. App phải đang mở.</div>
 <div class="lrr"><label>Mỗi ngày dùng tối đa <input id="tr_cap" type="number" min="5" max="5000" value="100" style="width:90px;display:inline-block"> nghìn đồng tiền AI</label><button id="tr_go">Bắt đầu chạy thử</button><button class="ghost hide" id="tr_stop">Dừng</button></div>
 <div id="tr_st" class="muted" style="margin-top:8px"></div><div id="tr_sum"></div><div id="tr_kind"></div><div id="tr_ls"></div></div>
<div class="pc">
 <div class="col" style="position:relative"><div id="pc_pg" class="hide"><input id="pg_q" placeholder="Tìm Page"><div id="pg_gr"></div><div id="pg_ls"></div><div class="pgf"><button class="ghost" id="pg_all">Tất cả Page</button><button id="pg_ok">Gộp</button></div><div class="pgf"><input id="pg_nm" maxlength="60" placeholder="Đặt tên nhóm để lưu"><button class="ghost" id="pg_sv">Lưu nhóm</button></div></div><div class="top"><input id="pc_q" placeholder="Tìm tên, số điện thoại, nội dung">
   <div class="two"><button class="ghost" id="pc_page" style="margin:0;padding:8px 10px;font-size:13px;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">Tất cả Page ▾</button><select id="pc_tag"><option value="">Mọi thẻ</option></select></div>
   <div id="pc_kind"></div><div class="muted" style="font-size:12px;display:flex;gap:8px"><span id="pc_st" style="flex:1"></span><a id="pc_teach" style="color:var(--acc);cursor:pointer">🎓 Dạy AI</a><a id="pc_try" style="color:var(--acc);cursor:pointer">🤖 Chạy thử</a><a id="pc_re" style="color:var(--acc);cursor:pointer">⟳ Làm mới</a></div></div>
  <div id="pc_list"></div></div>
 <div class="col"><div id="pc_head" class="muted">Chọn một khách để xem đoạn chat</div><div id="pc_msgs"></div>
  <div id="pc_box" class="hide"><div id="pc_qk" class="hide"></div><div id="pc_note" class="hide"></div>
   <textarea id="pc_text" maxlength="2000" placeholder="Nhập tin trả lời. Gõ / để chọn câu trả lời nhanh. Enter để gửi, Shift+Enter xuống dòng"></textarea>
   <div class="pcb"><button class="ghost" id="pc_ai">✨ AI soạn</button><button class="ghost" id="pc_qb">⚡ Câu trả lời nhanh</button><span class="muted" id="pc_msg" style="font-size:12px;flex:1"></span><button id="pc_send">Gửi</button></div></div></div>
 <div class="col" id="pc_info"><span class="muted">Thông tin khách</span></div>
</div></div>"""

JS = r"""
const PCG={all:[],groups:[],sel:[],tmp:new Set()};try{const v=JSON.parse(localStorage.getItem("pc_pages")||"[]");if(Array.isArray(v))PCG.sel=v.map(String)}catch(e){}
const PC={kind:"wait",limit:80,cur:null,d:null,t:null,ai:"",draft:{},seq:0,lseq:0,okSend:false};
const pcOn=()=>!$("v_pkchat").classList.contains("hide");
const pcTime=t=>{if(!t)return"";const d=new Date(t*1000),n=new Date();return d.toDateString()===n.toDateString()?d.toLocaleTimeString("vi-VN",{hour:"2-digit",minute:"2-digit"}):d.toLocaleDateString("vi-VN",{day:"2-digit",month:"2-digit"})};
const pcAv=c=>`<div class="pcav">${esc((c.name||"?").trim().slice(0,1).toUpperCase())}${c.psid?`<img loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()" src="https://pages.fm/api/v1/pages/${encodeURIComponent(c.pid)}/avatar/${encodeURIComponent(c.psid)}">`:""}</div>`;
const pcTag=t=>`<span class="pctag" ${t.color?`style="background:${esc(t.color)}"`:""}>${esc(t.name)}</span>`;
const pcKey=c=>c?c.pid+"|"+c.cid:"";
async function pcCall(act,b){let r,j;try{r=await post("/api/pancake/"+act,b);j=await r.json()}catch(e){throw new Error("Không nối được với app")}if(!r.ok)throw new Error(j.error||"Lỗi không rõ");return j}
function pcOpen(){pcList();if(!PC.t)PC.t=setInterval(()=>{if(!pcOn()){clearInterval(PC.t);PC.t=null;return}if(document.hidden)return;pcList();if(PC.cur&&++PC.n%2)pcThread(true)},6000);PC.n=0}
async function pcList(fresh){const s=++PC.lseq;let r;try{r=await pcCall("chat_list",{fresh:!!fresh,pages:PCG.sel,tag:$("pc_tag").value,kind:PC.kind,q:$("pc_q").value,limit:PC.limit})}
  catch(e){if(s===PC.lseq){$("pc_st").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}return}if(s!==PC.lseq)return;
  const opt=(id,first,rows)=>{const el=$(id),h=`<option value="">${first}</option>`+rows.map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join("");if(el._h!==h){const v=el.value;el.innerHTML=h;el._h=h;el.value=v}};
  PCG.all=r.pages;PCG.groups=r.groups;const okp=new Set(r.pages.map(p=>p.id));if(PCG.sel.some(i=>!okp.has(i)))pgSet(PCG.sel.filter(i=>okp.has(i)));pgName();opt("pc_tag","Mọi thẻ",r.tag_names.map(n=>({id:n,name:n})));
  $("pc_kind").innerHTML=[["wait","Chưa trả lời"],["all","Tất cả"],["unread","Chưa đọc"],["phone","Có SĐT"]].map(([k,t])=>`<b data-k="${k}" class="${PC.kind===k?"on":""}">${t} ${pkN(r.counts[k])}</b>`).join("");
  $("pc_st").innerHTML=(r.running&&!r.at?"Đang đọc các Page…":r.at?`Cập nhật ${pcTime(r.at)}`:"")+(r.errors.length?` · <span class="LỖI" title="${esc(r.errors.map(e=>e.page+": "+e.error).join("\n"))}">${r.errors.length} Page lỗi</span>`:"");
  const cur=pcKey(PC.cur),h=r.convs.map(c=>`<div class="pcr ${c.wait?"pcw":""} ${pcKey(c)===cur?"on":""}" data-p="${esc(c.pid)}" data-c="${esc(c.cid)}">${pcAv(c)}<div style="min-width:0"><div class="pcn">${esc(c.name)}</div><div class="pcs">${c.wait?"":"↩ "}${esc(c.snippet)}</div><div class="pcp">${esc(c.page)}${c.phones.length?" · 📞":""}</div>${c.tags.map(pcTag).join("")}</div><div class="pct">${pcTime(c.at)}${c.unread?`<br><i>${c.unread}</i>`:""}</div></div>`).join("")
    +(r.total>r.convs.length?`<div style="padding:12px;text-align:center"><a id="pc_more" style="color:var(--acc);cursor:pointer">Xem thêm (${pkN(r.total-r.convs.length)})</a></div>`:"");
  const el=$("pc_list"),hh=h||`<div class="muted" style="padding:20px;text-align:center">${r.running?"Đang đọc tin nhắn…":"Không có hội thoại nào"}</div>`;if(el._h!==hh){const y=el.scrollTop;el.innerHTML=hh;el._h=hh;el.scrollTop=y}}
$("pc_list").addEventListener("click",e=>{if(e.target.id==="pc_more"){PC.limit+=80;pcList();return}const r=e.target.closest(".pcr");if(!r)return;
  if(PC.cur)PC.draft[pcKey(PC.cur)]=[$("pc_text").value,PC.ai];PC.cur={pid:r.dataset.p,cid:r.dataset.c};const o=PC.draft[pcKey(PC.cur)]||["",""];$("pc_text").value=o[0];PC.ai=o[1];PC.d=null;pcNote("");$("pc_msg").textContent="";$("pc_qk").classList.add("hide");
  document.querySelectorAll(".pcr").forEach(x=>x.classList.toggle("on",x===r));$("pc_msgs").innerHTML='<div class="muted">Đang mở…</div>';$("pc_msgs")._h="";$("pc_box").classList.add("hide");$("pc_info").innerHTML="";pcThread()});
$("pc_kind").addEventListener("click",e=>{const b=e.target.closest("b");if(b){PC.kind=b.dataset.k;PC.limit=80;pcList()}});
$("pc_tag").onchange=()=>{PC.limit=80;pcList()};let pcQt;$("pc_q").oninput=()=>{clearTimeout(pcQt);pcQt=setTimeout(pcList,250)};$("pc_re").onclick=()=>pcList(true);
const pgSame=(a,b)=>a.length===b.length&&a.every(x=>b.includes(x));
function pgSet(ids){PCG.sel=ids;try{localStorage.setItem("pc_pages",JSON.stringify(ids))}catch(e){}}
function pgName(){const s=PCG.sel,g=PCG.groups.find(g=>pgSame(g.pages,s)),o=s.length===1&&PCG.all.find(p=>p.id===s[0]);$("pc_page").textContent=(!s.length?`Tất cả ${PCG.all.length} Page`:g?g.name+` (${s.length})`:o?o.name:`Đang gộp ${s.length} Page`)+" ▾"}
function pgDraw(){const n=t=>String(t).normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/đ/gi,"d").toLowerCase(),q=n($("pg_q").value);
  $("pg_gr").innerHTML=PCG.groups.map((g,i)=>`<span data-g="${i}">📁 ${esc(g.name)} (${g.pages.length})<u data-x="${i}" title="Xoá nhóm">✕</u></span>`).join("");
  $("pg_ls").innerHTML=PCG.all.filter(p=>n(p.name).includes(q)).map(p=>`<label><input type="checkbox" value="${esc(p.id)}" ${PCG.tmp.has(p.id)?"checked":""}><span title="${esc(p.name)}">${esc(p.name)}</span>${p.wait?`<em>${p.wait} chưa trả lời</em>`:""}</label>`).join("")||'<div class="muted">Không có Page nào khớp</div>';
  $("pg_ok").textContent=PCG.tmp.size>1?`Gộp ${PCG.tmp.size} Page`:PCG.tmp.size?"Xem 1 Page":"Chọn Page";$("pg_ok").disabled=!PCG.tmp.size}
function pgUse(ids){pgSet(ids);$("pc_pg").classList.add("hide");PC.limit=80;$("pc_list").scrollTop=0;pgName();pcList()}
$("pc_page").onclick=()=>{const h=$("pc_pg").classList.toggle("hide");if(!h){PCG.tmp=new Set(PCG.sel);$("pg_q").value="";$("pg_nm").value="";pgDraw()}};
$("pg_q").oninput=pgDraw;$("pg_all").onclick=()=>pgUse([]);$("pg_ok").onclick=()=>pgUse([...PCG.tmp]);
$("pg_ls").addEventListener("change",e=>{e.target.checked?PCG.tmp.add(e.target.value):PCG.tmp.delete(e.target.value);const y=$("pg_ls").scrollTop;pgDraw();$("pg_ls").scrollTop=y});
$("pg_gr").addEventListener("click",async e=>{const x=e.target.closest("[data-x]"),g=e.target.closest("[data-g]");if(x){const v=PCG.groups[+x.dataset.x];if(!confirm(`Xoá nhóm "${v.name}"? Các Page vẫn còn nguyên.`))return;try{PCG.groups=(await pcCall("chat_group",{name:v.name,remove:true})).groups;pgDraw();pgName()}catch(err){alert(err.message)}}else if(g)pgUse([...PCG.groups[+g.dataset.g].pages])});
$("pg_sv").onclick=async()=>{const ids=[...PCG.tmp];try{PCG.groups=(await pcCall("chat_group",{name:$("pg_nm").value,pages:ids})).groups;pgUse(ids)}catch(e){alert(e.message)}};
function pcNote(t){$("pc_note").textContent=t;$("pc_note").classList.toggle("hide",!t)}
async function pcThread(quiet){const k=pcKey(PC.cur),s=++PC.seq;let d;try{d=await pcCall("chat_open",PC.cur)}catch(e){if(k===pcKey(PC.cur)&&!quiet)$("pc_msgs").innerHTML=`<div class="LỖI">${esc(e.message)}</div>`;return}
  if(k!==pcKey(PC.cur)||s!==PC.seq)return;PC.d=d;const c=d.conv;
  $("pc_head").innerHTML=`${pcAv(c)}<div style="flex:1;min-width:0"><b>${esc(c.name)}</b><div class="muted" style="font-size:12px">${esc(c.page)}</div></div><a href="https://pancake.vn/${encodeURIComponent(c.pid)}?c_id=${encodeURIComponent(c.cid)}" target="_blank" rel="noopener noreferrer" style="font-size:12.5px">Mở trên Pancake ↗</a>`;
  let day="";const h=d.msgs.map(m=>{const dt=new Date(m.at*1000),dd=m.at?dt.toLocaleDateString("vi-VN"):"",sep=dd&&dd!==day?`<div class="pcd">${dd}</div>`:"";day=dd||day;
    return sep+`<div class="pcm ${m.me?"pcme":""}"><div>${m.removed?"<i>Tin đã thu hồi</i>":esc(m.text)}${m.att.map(a=>a.kind==="img"?`<a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer"><img loading="lazy" referrerpolicy="no-referrer" src="${esc(a.url)}"></a>`:`<br><a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">📎 ${esc(a.name)}</a>`).join("")}<small>${m.at?dt.toLocaleTimeString("vi-VN",{hour:"2-digit",minute:"2-digit"}):""}${m.who?" · "+esc(m.who):""}</small></div></div>`}).join("");
  const el=$("pc_msgs");if(el._h!==h){const end=!quiet||el.scrollHeight-el.scrollTop-el.clientHeight<80;el.innerHTML=h||'<div class="muted">Chưa có tin nhắn</div>';el._h=h;if(end)el.scrollTop=el.scrollHeight}
  $("pc_box").classList.remove("hide");$("pc_send").disabled=c.late;if(c.late)$("pc_msg").textContent="Khách nhắn đã quá 24 giờ, Facebook không cho nhắn tiếp";pcInfo()}
function pcOrd(){const a=PC.sug;if(!a||a.k!==pcKey(PC.cur)||!a.order)return"";const o=a.order,l=(t,v,ok)=>`<div>${ok?"✅":"⬜"} ${t}: ${v?esc(v):'<span class="muted">chưa có</span>'}</div>`;
  return `<div id="pc_ord"><b>Đơn AI đọc được</b>${l("SĐT",o.phone,o.phone)}${l("Địa chỉ",o.address,o.address_ok)}${l("Màu",o.color,o.color)}${l("Số lượng",o.qty,o.qty)}${o.missing.length?"":"<div><b>Đủ thông tin, có thể chốt đơn</b></div>"}${a.tag&&!PC.d.conv.tags.some(t=>t.id===a.tag.id)?`<div style="margin-top:6px">Gợi ý thẻ: ${esc(a.tag.name)} · <a id="pc_sug">Gắn thẻ này</a></div>`:""}</div>`}
function pcInfo(){const d=PC.d,c=d.conv,has=new Set(c.tags.map(t=>t.id)),h=`<div style="text-align:center"><div style="display:inline-block">${pcAv(c)}</div><div><b>${esc(c.name)}</b></div><div class="muted" style="font-size:12px">${esc(c.page)}</div></div>
  ${pcOrd()}<h4>Số điện thoại</h4>${c.phones.length?c.phones.map(p=>`<div>📞 <b>${esc(p)}</b></div>`).join(""):'<span class="muted">Chưa có</span>'}
  <h4>Khách nhắn lần cuối</h4>${c.last_cus?new Date(c.last_cus*1000).toLocaleString("vi-VN"):"Không rõ"}${c.ad?'<div class="muted">Đến từ quảng cáo</div>':""}
  <h4>Thẻ (bấm để gắn hoặc bỏ)</h4>${d.page_tags.map(t=>`<span class="pctag pctg ${has.has(t.id)?"on":""}" data-t="${esc(t.id)}" ${t.color?`style="background:${esc(t.color)}"`:""}>${has.has(t.id)?"✓ ":""}${esc(t.name)}</span>`).join("")||'<span class="muted">Page chưa có thẻ</span>'}
  <h4>Báo giá của Page</h4>${d.quote?`<div style="white-space:pre-wrap;font-size:12.5px;background:#1b1d21;border-radius:8px;padding:10px">${esc(d.quote)}</div>`:'<span class="LỖI">Page chưa có câu báo giá</span>'}`;
  if($("pc_info")._h!==h||!$("pc_info").innerHTML){$("pc_info").innerHTML=h;$("pc_info")._h=h}}
$("pc_info").addEventListener("click",async e=>{const t=e.target.id==="pc_sug"?[...document.querySelectorAll("#pc_info [data-t]")].find(x=>x.dataset.t===PC.sug.tag.id):e.target.closest("[data-t]");if(!t||t._b)return;t._b=1;const k=pcKey(PC.cur);t.style.outline="2px solid #fff";
  try{const r=await pcCall("chat_tag",{...PC.cur,tag:t.dataset.t,on:!t.classList.contains("on")});if(k===pcKey(PC.cur)){++PC.seq;PC.d.conv=r.conv;$("pc_info")._h="";pcInfo()}pcList()}catch(x){alert(x.message);t.style.outline="";t._b=0}});
const pcFill=t=>t.replace(/#SEX\{([^}]*)\}/g,(m,x)=>x.split("|").pop().trim()).replace(/#\{FULL_NAME\}/g,PC.d.conv.name);
let PCQ=[],PCI=0;
function pcQuick(q){const n=s=>String(s).normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/đ/gi,"d").toLowerCase();PCI=0;PCQ=(PC.d?PC.d.quick:[]).filter(x=>x.text&&(n(x.shortcut).includes(n(q))||q.length>2&&n(x.text).includes(n(q))));
  $("pc_qk").innerHTML=PCQ.map((x,i)=>`<div data-i="${i}" class="${i?"":"on"}"><b>/${esc(x.shortcut||"không tên")}</b>${x.photos?` <small class="muted">🖼 ${x.photos} ảnh</small>`:""}<span>${esc(x.text)}</span></div>`).join("")||'<div class="muted">Không có câu nào khớp</div>';$("pc_qk").classList.remove("hide")}
function pcPick(i){const x=PCQ[i];if(!x)return;$("pc_text").value=pcFill(x.text);PC.ai="";$("pc_qk").classList.add("hide");$("pc_msg").textContent=x.photos?`Câu này có ${x.photos} ảnh, app chỉ gửi phần chữ`:"";$("pc_text").focus()}
$("pc_qk").addEventListener("click",e=>{const d=e.target.closest("[data-i]");if(d)pcPick(+d.dataset.i)});
$("pc_qb").onclick=()=>$("pc_qk").classList.contains("hide")?pcQuick(""):$("pc_qk").classList.add("hide");
$("pc_text").oninput=()=>{const v=$("pc_text").value;/^\/[^\n]*$/.test(v)?pcQuick(v.slice(1).trim()):$("pc_qk").classList.add("hide")};
$("pc_text").onkeydown=e=>{const open=!$("pc_qk").classList.contains("hide");
  if(open&&(e.key==="ArrowDown"||e.key==="ArrowUp")){e.preventDefault();PCI=Math.max(0,Math.min(PCQ.length-1,PCI+(e.key==="ArrowDown"?1:-1)));document.querySelectorAll("#pc_qk [data-i]").forEach((x,i)=>{x.classList.toggle("on",i===PCI);if(i===PCI)x.scrollIntoView({block:"nearest"})})}
  else if(e.key==="Escape")$("pc_qk").classList.add("hide");
  else if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(open)pcPick(PCI);else $("pc_send").click()}};
$("pc_ai").onclick=async()=>{const k=pcKey(PC.cur),b=$("pc_ai");if($("pc_text").value.trim()&&!confirm("Thay nội dung đang gõ bằng câu AI soạn?"))return;b.disabled=true;b.textContent="✨ Đang soạn…";pcNote("");
  try{const r=await pcCall("chat_draft",PC.cur);if(k!==pcKey(PC.cur)){if(r.text&&!(PC.draft[k]||[""])[0])PC.draft[k]=[r.text,r.text];return}PC.sug={k,tag:r.tag,order:r.order};pcInfo();if(r.handoff)pcNote("AI để nhân viên trả lời: "+r.handoff);else{$("pc_text").value=r.text;PC.ai=r.text;pcNote(r.warn);$("pc_msg").textContent="AI soạn, đọc lại rồi bấm Gửi";$("pc_text").focus()}}
  catch(e){if(k===pcKey(PC.cur))pcNote(e.message)}finally{b.disabled=false;b.textContent="✨ AI soạn"}};
$("pc_send").onclick=async()=>{const text=$("pc_text").value.trim(),cur=PC.cur,k=pcKey(cur);if(!text||!PC.d||$("pc_send").disabled)return;
  if(!PC.okSend&&!confirm(`Gửi tin này cho khách ${PC.d.conv.name}? Khách nhận được ngay, không thu hồi từ app được.\n\n(App chỉ hỏi lần đầu mỗi khi mở)`))return;PC.okSend=true;
  $("pc_send").disabled=true;$("pc_msg").textContent="Đang gửi…";
  try{await pcCall("chat_send",{...cur,text,ai:!!PC.ai});delete PC.draft[k];if(k===pcKey(PC.cur)){$("pc_text").value="";PC.ai="";pcNote("");$("pc_msg").textContent="Đã gửi"}}
  catch(e){if(k===pcKey(PC.cur)){pcNote(e.message);$("pc_msg").textContent=""}else alert(e.message)}finally{$("pc_send").disabled=false;if(k===pcKey(PC.cur)){await pcThread()}pcList()}};
function lrShare(r){const s=r.share,m=s.remote,w=m?`${esc(m.at)}${m.by?", "+esc(m.by):""}, từ ${pkN(m.convs)} đoạn chat`:"";
  $("lr_sh").innerHTML=r.running?"":`<div class="card" style="margin-top:12px;padding:12px"><b>☁️ Dùng chung cho cả nhóm</b><div class="muted" style="margin:6px 0">${!s.sheet?"Máy này chưa nối Google Sheet chung (Cài đặt → Nhập cấu hình), nên chưa đồng bộ được.":s.using?`✅ Máy này đang dùng bản chung (${esc(s.using.at)}).`:m?`Bản chung mới nhất: ${w}. ${r.book?"Máy này đang dùng bản riêng, khác bản chung.":""}`:"Chưa có bản chung nào."}${s.error?`<br><span class="LỖI">${esc(s.error)}</span>`:""}</div>
  ${s.sheet?`<div class="lrr" style="margin:0">${s.owner&&r.book&&!s.using?'<button id="lr_push">Chia sẻ bản này cho cả nhóm</button>':""}<button class="ghost" id="lr_pull">${m&&s.behind?"Lấy bản chung về máy này":"Kiểm tra bản mới"}</button></div>`:""}</div>`}
$("lr_sh").addEventListener("click",async e=>{const b=e.target;if(b.id==="lr_push"){if(!confirm("Tất cả máy nhân viên sẽ dùng bản này thay bản chung cũ. Đã đọc kỹ bản cách chat chưa?"))return;b.disabled=true;b.textContent="Đang chia sẻ…";if(!await lrCall("share",{},true))lrCall("state",{},true)}
  if(b.id==="lr_pull"){if(b.textContent.startsWith("Lấy")&&$("lr_book").value.trim()&&!confirm("Bản đang có trên máy này sẽ được thay bằng bản chung. Tiếp tục?"))return;b.disabled=true;b.textContent="Đang lấy…";if(!await lrCall("pull",{},true))lrCall("state",{},true)}});
const TR={kind:"all",t:null,s:0};
const trName={bot:"Để bot lo",reply:"AI trả lời",human:"Cần người"};
function trShow(r,first){$("tr_go").classList.toggle("hide",r.running);$("tr_stop").classList.toggle("hide",!r.running);$("tr_cap").disabled=r.running;if(first)$("tr_cap").value=r.cap;
  $("tr_st").innerHTML=(r.running?`<b>Đang chạy thử ${r.pages} Page.</b> Tin mới hiện ra sau khoảng 1 phút.`:r.key?"Chưa chạy.":'<span class="LỖI">Chưa có khoá Claude. Vào Cài đặt, dán vào ô Anthropic (Claude) API key rồi bấm Lưu.</span>')+(r.taught?"":'<br><span class="LỖI">AI chưa học cách chat của nhân viên. Nên chạy 🎓 Dạy AI trước.</span>')+(r.error?`<br><span class="LỖI">${esc(r.error)}</span>`:"");
  const m=r.ok+r.bad,b=(v,t)=>`<div><b>${v}</b>${t}</div>`;$("tr_sum").innerHTML=r.turns?b(pkN(r.turns),"lượt AI đã xem")+b(m?Math.round(r.ok/m*100)+"%":"–",`đúng, trên ${m} lượt đã chấm`)+b(String(r.sec).replace(".",",")+" giây","AI nghĩ mỗi lượt")+b(pkN(r.each)+"đ","mỗi lượt")+b(pkN(r.today)+"đ","hôm nay")+b(pkN(r.vnd)+"đ","tổng tiền AI (tạm tính)"):"";
  $("tr_kind").innerHTML=r.counts.all?[["all","Tất cả"],["reply",trName.reply],["bot",trName.bot],["human",trName.human]].map(([k,t])=>`<b data-k="${k}" class="${TR.kind===k?"on":""}">${t} ${pkN(r.counts[k])}</b>`).join("")+[["todo","Chưa chấm"],["bad","Chấm sai"]].map(([k,t])=>`<b data-k="${k}" class="${TR.kind===k?"on":""}">${t}</b>`).join(""):"";
  const h=r.rows.map(x=>`<div class="lrt"><div><b>${esc(x.at)} · ${esc(x.page)}</b>${esc(x.chat.join("\n"))}\n<a href="https://pancake.vn/${encodeURIComponent(x.pid)}?c_id=${encodeURIComponent(x.cid)}" target="_blank" rel="noopener noreferrer" style="font-size:12px">Mở trên Pancake ↗</a></div><div><span class="trb ${esc(x.act)}">${trName[x.act]||""}</span>${x.text?"\n"+esc(x.text):""}\n<span class="muted">${esc(x.why)}${x.tag?`\nThẻ gợi ý: ${esc(x.tag)}`:""}${x.staff?"\nNhân viên đang chat đoạn này, khi chạy thật AI sẽ không chen vào":""}</span>${x.warn?`\n<span class="LỖI">${esc(x.warn)}</span>`:""}<div class="trm" data-id="${esc(x.id)}"><button class="${x.mark==="ok"?"":"ghost"}" data-m="ok">👍 Đúng</button><button class="${x.mark==="bad"?"":"ghost"}" data-m="bad">👎 Sai</button></div></div><div><b>Nhân viên trả lời thật</b>${x.real?esc(x.real):'<span class="muted">Chưa có</span>'}</div></div>`).join("")+(r.total>r.rows.length?`<div class="muted">Đang hiện ${r.rows.length} dòng mới nhất trong ${pkN(r.total)}</div>`:"");
  const el=$("tr_ls"),hh=h||(r.running||r.turns?'<div class="muted">Chưa có dòng nào</div>':"");if(el._h!==hh){el.innerHTML=hh;el._h=hh}
  clearTimeout(TR.t);if(r.running&&pcOn()&&!$("pc_tr").classList.contains("hide"))TR.t=setTimeout(()=>trCall("state",{}),8000)}
async function trCall(a,b,first){const s=++TR.s;try{const r=await pcCall("chat_trial_"+a,{kind:TR.kind,...b});if(s===TR.s)trShow(r,first)}catch(e){if(a==="state")TR.t=setTimeout(()=>trCall("state",{}),10000);else alert(e.message)}}
$("pc_try").onclick=()=>{$("pc_tr").classList.remove("hide");trCall("state",{},true)};$("tr_x").onclick=()=>$("pc_tr").classList.add("hide");
$("tr_go").onclick=()=>{const n=PCG.sel.length;if(confirm(`Chạy thử ${n?n+" Page đang chọn":"tất cả Page"}? AI chỉ ghi lại, không gửi tin cho khách. Tiền AI trừ vào tài khoản Claude, tối đa ${$("tr_cap").value} nghìn đồng mỗi ngày.`))trCall("start",{pages:PCG.sel,cap:$("tr_cap").value})};
$("tr_stop").onclick=()=>trCall("stop",{});$("tr_kind").addEventListener("click",e=>{const b=e.target.closest("b");if(b){TR.kind=b.dataset.k;trCall("state",{})}});
$("tr_ls").addEventListener("click",e=>{const b=e.target.closest("[data-m]");if(b)trCall("mark",{id:b.parentNode.dataset.id,mark:b.classList.contains("ghost")?b.dataset.m:""})});
let LRT=null,LRW=false;
function lrShow(r,first){$("lr_go").disabled=r.running;$("lr_stop").classList.toggle("hide",!r.running);$("lr_en").classList.toggle("hide",!r.running||!r.reading||!r.used);if(first&&r.names&&!$("lr_names").value)$("lr_names").value=r.names;
  const ppl=r.people.length?`<br>Tên thấy trên Pancake: ${r.people.map(p=>`${p.learn?"✅ ":""}${esc(p.name)} (${p.convs})`).join(", ")}`:"";
  $("lr_st").innerHTML=r.running?`<b>${esc(r.step)}</b> ${r.total?`${pkN(r.done)}/${pkN(r.total)}`:""}${r.used?` · ${r.reading?`${pkN(r.used)} đoạn có nhân viên cần học`:`thấy ${pkN(r.used)} đoạn chat`}`:""}${r.failed?` · ${pkN(r.failed)} đoạn không đọc được`:""}${r.eta?` · còn khoảng ${r.eta>=5400?(r.eta/3600).toFixed(1).replace(".",",")+" giờ":Math.max(1,Math.round(r.eta/60))+" phút"}`:""}${ppl}`:(r.error?`<span class="LỖI">${esc(r.error)}</span>`:"")+(r.at?`${r.error?"<br>":""}Lần học gần nhất: ${esc(r.at)}, ${pkN(r.convs)} đoạn chat, ${pkN(r.pairs)} câu hỏi có câu trả lời`+(r.scan?`<br>Đã đọc ${pkN(r.scan.read)} đoạn chat của Page, AI đọc kỹ ${pkN(r.scan.ai)} đoạn, còn lại dùng để thống kê và làm kho câu trả lời${r.scan.failed?`. Không đọc được ${pkN(r.scan.failed)} đoạn`:""}${r.scan.bad_pages.length?`<br><span class="LỖI">Page không đọc được hoặc đọc chưa hết: ${esc(r.scan.bad_pages.join(", "))}</span>`:""}`:""):"")+ppl;
  $("lr_res").classList.toggle("hide",r.running||!r.book&&!r.at);if(!r.running&&(first||LRW)){$("lr_book").value=r.book;
  $("lr_t").innerHTML=r.tests.map(t=>`<div class="lrt"><div><b>Khách · ${esc(t.page)}</b>${esc(t.chat.join("\n"))}</div><div><b>Nhân viên đã trả lời</b>${esc(t.real)}</div><div><b>AI soạn</b>${esc(t.ai)}</div></div>`).join("")||'<div class="muted">Chưa có (cần ít nhất 5 đoạn chat)</div>'}
  lrShare(r);LRW=r.running;clearTimeout(LRT);if(r.running&&pcOn()&&!$("pc_lr").classList.contains("hide"))LRT=setTimeout(()=>lrCall("state",{}),2000)}
async function lrCall(a,b,first){try{lrShow(await pcCall("chat_learn_"+a,b),first);return true}catch(e){if(a==="state"&&LRW)LRT=setTimeout(()=>lrCall("state",{}),4000);else alert(e.message)}}
$("pc_teach").onclick=()=>{$("pc_lr").classList.remove("hide");lrCall("state",{},true)};$("lr_x").onclick=()=>$("pc_lr").classList.add("hide");
$("lr_go").onclick=()=>{if($("lr_book").value.trim()&&!confirm("Học lại sẽ thay bản cách chat đang có. Tiếp tục?"))return;lrCall("start",{names:$("lr_names").value,days:$("lr_days").value,limit:$("lr_lim").value,pages:PCG.sel})};
$("lr_stop").onclick=()=>lrCall("stop",{});$("lr_en").onclick=()=>lrCall("enough",{});$("lr_save").onclick=async()=>{if(await lrCall("book",{text:$("lr_book").value}))$("lr_msg").textContent="Đã lưu"};
"""
