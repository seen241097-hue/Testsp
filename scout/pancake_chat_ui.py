"""Giao diện mục Chat Pancake (HTML + JS), được web.py ghép vào PAGE. Mọi chữ từ khách/Pancake đều qua esc()."""

HTML = r"""<div id="v_pkchat" class="hide">
<style>
#v_pkchat .pc{display:grid;grid-template-columns:330px minmax(0,1fr) 290px;height:calc(100vh - 128px);min-height:480px;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card)}
#v_pkchat .col{display:flex;flex-direction:column;min-width:0;min-height:0}#v_pkchat .col+.col{border-left:1px solid var(--line)}
#v_pkchat select,#v_pkchat input{margin:0;font-size:13px;padding:8px 10px;width:100%}#v_pkchat .top{padding:10px;border-bottom:1px solid var(--line);display:grid;gap:7px}
#v_pkchat .two{display:grid;grid-template-columns:1fr 1fr;gap:7px}#pc_kind{display:flex;gap:4px;flex-wrap:wrap}
#pc_kind b{font-size:12px;font-weight:500;padding:5px 8px;border-radius:7px;background:#24272c;color:#b9bec5;cursor:pointer}#pc_kind b.on{background:var(--acc);color:#06140c}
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
@media(max-width:1250px){#v_pkchat .pc{grid-template-columns:290px minmax(0,1fr)}#pc_info{display:none}}
</style>
<div class="pc">
 <div class="col"><div class="top"><input id="pc_q" placeholder="Tìm tên, số điện thoại, nội dung">
   <div class="two"><select id="pc_page"><option value="">Tất cả Page</option></select><select id="pc_tag"><option value="">Mọi thẻ</option></select></div>
   <div id="pc_kind"></div><div class="muted" style="font-size:12px;display:flex;gap:8px"><span id="pc_st" style="flex:1"></span><a id="pc_re" style="color:var(--acc);cursor:pointer">⟳ Làm mới</a></div></div>
  <div id="pc_list"></div></div>
 <div class="col"><div id="pc_head" class="muted">Chọn một khách để xem đoạn chat</div><div id="pc_msgs"></div>
  <div id="pc_box" class="hide"><div id="pc_qk" class="hide"></div><div id="pc_note" class="hide"></div>
   <textarea id="pc_text" maxlength="2000" placeholder="Nhập tin trả lời. Gõ / để chọn câu trả lời nhanh. Enter để gửi, Shift+Enter xuống dòng"></textarea>
   <div class="pcb"><button class="ghost" id="pc_ai">✨ AI soạn</button><button class="ghost" id="pc_qb">⚡ Câu trả lời nhanh</button><span class="muted" id="pc_msg" style="font-size:12px;flex:1"></span><button id="pc_send">Gửi</button></div></div></div>
 <div class="col" id="pc_info"><span class="muted">Thông tin khách</span></div>
</div></div>"""

JS = r"""
const PC={kind:"wait",limit:80,cur:null,d:null,t:null,ai:"",draft:{},seq:0,lseq:0,okSend:false};
const pcOn=()=>!$("v_pkchat").classList.contains("hide");
const pcTime=t=>{if(!t)return"";const d=new Date(t*1000),n=new Date();return d.toDateString()===n.toDateString()?d.toLocaleTimeString("vi-VN",{hour:"2-digit",minute:"2-digit"}):d.toLocaleDateString("vi-VN",{day:"2-digit",month:"2-digit"})};
const pcAv=c=>`<div class="pcav">${esc((c.name||"?").trim().slice(0,1).toUpperCase())}${c.psid?`<img loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()" src="https://pages.fm/api/v1/pages/${encodeURIComponent(c.pid)}/avatar/${encodeURIComponent(c.psid)}">`:""}</div>`;
const pcTag=t=>`<span class="pctag" ${t.color?`style="background:${esc(t.color)}"`:""}>${esc(t.name)}</span>`;
const pcKey=c=>c?c.pid+"|"+c.cid:"";
async function pcCall(act,b){let r,j;try{r=await post("/api/pancake/"+act,b);j=await r.json()}catch(e){throw new Error("Không nối được với app")}if(!r.ok)throw new Error(j.error||"Lỗi không rõ");return j}
function pcOpen(){pcList();if(!PC.t)PC.t=setInterval(()=>{if(!pcOn()){clearInterval(PC.t);PC.t=null;return}if(document.hidden)return;pcList();if(PC.cur&&++PC.n%2)pcThread(true)},6000);PC.n=0}
async function pcList(fresh){const s=++PC.lseq;let r;try{r=await pcCall("chat_list",{fresh:!!fresh,page:$("pc_page").value,tag:$("pc_tag").value,kind:PC.kind,q:$("pc_q").value,limit:PC.limit})}
  catch(e){if(s===PC.lseq){$("pc_st").innerHTML=`<span class="LỖI">${esc(e.message)}</span>`}return}if(s!==PC.lseq)return;
  const opt=(id,first,rows)=>{const el=$(id),h=`<option value="">${first}</option>`+rows.map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join("");if(el._h!==h){const v=el.value;el.innerHTML=h;el._h=h;el.value=v}};
  opt("pc_page",`Tất cả ${r.pages.length} Page`,r.pages);opt("pc_tag","Mọi thẻ",r.tag_names.map(n=>({id:n,name:n})));
  $("pc_kind").innerHTML=[["wait","Chưa trả lời"],["all","Tất cả"],["unread","Chưa đọc"],["phone","Có SĐT"]].map(([k,t])=>`<b data-k="${k}" class="${PC.kind===k?"on":""}">${t} ${pkN(r.counts[k])}</b>`).join("");
  $("pc_st").innerHTML=(r.running&&!r.at?"Đang đọc các Page…":r.at?`Cập nhật ${pcTime(r.at)}`:"")+(r.errors.length?` · <span class="LỖI" title="${esc(r.errors.map(e=>e.page+": "+e.error).join("\n"))}">${r.errors.length} Page lỗi</span>`:"");
  const cur=pcKey(PC.cur),h=r.convs.map(c=>`<div class="pcr ${c.wait?"pcw":""} ${pcKey(c)===cur?"on":""}" data-p="${esc(c.pid)}" data-c="${esc(c.cid)}">${pcAv(c)}<div style="min-width:0"><div class="pcn">${esc(c.name)}</div><div class="pcs">${c.wait?"":"↩ "}${esc(c.snippet)}</div><div class="pcp">${esc(c.page)}${c.phones.length?" · 📞":""}</div>${c.tags.map(pcTag).join("")}</div><div class="pct">${pcTime(c.at)}${c.unread?`<br><i>${c.unread}</i>`:""}</div></div>`).join("")
    +(r.total>r.convs.length?`<div style="padding:12px;text-align:center"><a id="pc_more" style="color:var(--acc);cursor:pointer">Xem thêm (${pkN(r.total-r.convs.length)})</a></div>`:"");
  const el=$("pc_list"),hh=h||`<div class="muted" style="padding:20px;text-align:center">${r.running?"Đang đọc tin nhắn…":"Không có hội thoại nào"}</div>`;if(el._h!==hh){const y=el.scrollTop;el.innerHTML=hh;el._h=hh;el.scrollTop=y}}
$("pc_list").addEventListener("click",e=>{if(e.target.id==="pc_more"){PC.limit+=80;pcList();return}const r=e.target.closest(".pcr");if(!r)return;
  if(PC.cur)PC.draft[pcKey(PC.cur)]=[$("pc_text").value,PC.ai];PC.cur={pid:r.dataset.p,cid:r.dataset.c};const o=PC.draft[pcKey(PC.cur)]||["",""];$("pc_text").value=o[0];PC.ai=o[1];PC.d=null;pcNote("");$("pc_msg").textContent="";$("pc_qk").classList.add("hide");
  document.querySelectorAll(".pcr").forEach(x=>x.classList.toggle("on",x===r));$("pc_msgs").innerHTML='<div class="muted">Đang mở…</div>';$("pc_msgs")._h="";$("pc_box").classList.add("hide");$("pc_info").innerHTML="";pcThread()});
$("pc_kind").addEventListener("click",e=>{const b=e.target.closest("b");if(b){PC.kind=b.dataset.k;PC.limit=80;pcList()}});
$("pc_page").onchange=$("pc_tag").onchange=()=>{PC.limit=80;pcList()};let pcQt;$("pc_q").oninput=()=>{clearTimeout(pcQt);pcQt=setTimeout(pcList,250)};$("pc_re").onclick=()=>pcList(true);
function pcNote(t){$("pc_note").textContent=t;$("pc_note").classList.toggle("hide",!t)}
async function pcThread(quiet){const k=pcKey(PC.cur),s=++PC.seq;let d;try{d=await pcCall("chat_open",PC.cur)}catch(e){if(k===pcKey(PC.cur)&&!quiet)$("pc_msgs").innerHTML=`<div class="LỖI">${esc(e.message)}</div>`;return}
  if(k!==pcKey(PC.cur)||s!==PC.seq)return;PC.d=d;const c=d.conv;
  $("pc_head").innerHTML=`${pcAv(c)}<div style="flex:1;min-width:0"><b>${esc(c.name)}</b><div class="muted" style="font-size:12px">${esc(c.page)}</div></div><a href="https://pancake.vn/${encodeURIComponent(c.pid)}?c_id=${encodeURIComponent(c.cid)}" target="_blank" rel="noopener noreferrer" style="font-size:12.5px">Mở trên Pancake ↗</a>`;
  let day="";const h=d.msgs.map(m=>{const dt=new Date(m.at*1000),dd=m.at?dt.toLocaleDateString("vi-VN"):"",sep=dd&&dd!==day?`<div class="pcd">${dd}</div>`:"";day=dd||day;
    return sep+`<div class="pcm ${m.me?"pcme":""}"><div>${m.removed?"<i>Tin đã thu hồi</i>":esc(m.text)}${m.att.map(a=>a.kind==="img"?`<a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer"><img loading="lazy" referrerpolicy="no-referrer" src="${esc(a.url)}"></a>`:`<br><a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer">📎 ${esc(a.name)}</a>`).join("")}<small>${m.at?dt.toLocaleTimeString("vi-VN",{hour:"2-digit",minute:"2-digit"}):""}${m.who?" · "+esc(m.who):""}</small></div></div>`}).join("");
  const el=$("pc_msgs");if(el._h!==h){const end=!quiet||el.scrollHeight-el.scrollTop-el.clientHeight<80;el.innerHTML=h||'<div class="muted">Chưa có tin nhắn</div>';el._h=h;if(end)el.scrollTop=el.scrollHeight}
  $("pc_box").classList.remove("hide");$("pc_send").disabled=c.late;if(c.late)$("pc_msg").textContent="Khách nhắn đã quá 24 giờ, Facebook không cho nhắn tiếp";pcInfo()}
function pcInfo(){const d=PC.d,c=d.conv,has=new Set(c.tags.map(t=>t.id)),h=`<div style="text-align:center"><div style="display:inline-block">${pcAv(c)}</div><div><b>${esc(c.name)}</b></div><div class="muted" style="font-size:12px">${esc(c.page)}</div></div>
  <h4>Số điện thoại</h4>${c.phones.length?c.phones.map(p=>`<div>📞 <b>${esc(p)}</b></div>`).join(""):'<span class="muted">Chưa có</span>'}
  <h4>Khách nhắn lần cuối</h4>${c.last_cus?new Date(c.last_cus*1000).toLocaleString("vi-VN"):"Không rõ"}${c.ad?'<div class="muted">Đến từ quảng cáo</div>':""}
  <h4>Thẻ (bấm để gắn hoặc bỏ)</h4>${d.page_tags.map(t=>`<span class="pctag pctg ${has.has(t.id)?"on":""}" data-t="${esc(t.id)}" ${t.color?`style="background:${esc(t.color)}"`:""}>${has.has(t.id)?"✓ ":""}${esc(t.name)}</span>`).join("")||'<span class="muted">Page chưa có thẻ</span>'}
  <h4>Báo giá của Page</h4>${d.quote?`<div style="white-space:pre-wrap;font-size:12.5px;background:#1b1d21;border-radius:8px;padding:10px">${esc(d.quote)}</div>`:'<span class="LỖI">Page chưa có câu báo giá</span>'}`;
  if($("pc_info")._h!==h||!$("pc_info").innerHTML){$("pc_info").innerHTML=h;$("pc_info")._h=h}}
$("pc_info").addEventListener("click",async e=>{const t=e.target.closest("[data-t]");if(!t||t._b)return;t._b=1;const k=pcKey(PC.cur);t.style.outline="2px solid #fff";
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
  try{const r=await pcCall("chat_draft",PC.cur);if(k!==pcKey(PC.cur)){if(r.text&&!(PC.draft[k]||[""])[0])PC.draft[k]=[r.text,r.text];return}if(r.handoff)pcNote("AI để nhân viên trả lời: "+r.handoff);else{$("pc_text").value=r.text;PC.ai=r.text;$("pc_msg").textContent="AI soạn, đọc lại rồi bấm Gửi";$("pc_text").focus()}}
  catch(e){if(k===pcKey(PC.cur))pcNote(e.message)}finally{b.disabled=false;b.textContent="✨ AI soạn"}};
$("pc_send").onclick=async()=>{const text=$("pc_text").value.trim(),cur=PC.cur,k=pcKey(cur);if(!text||!PC.d||$("pc_send").disabled)return;
  if(!PC.okSend&&!confirm(`Gửi tin này cho khách ${PC.d.conv.name}? Khách nhận được ngay, không thu hồi từ app được.\n\n(App chỉ hỏi lần đầu mỗi khi mở)`))return;PC.okSend=true;
  $("pc_send").disabled=true;$("pc_msg").textContent="Đang gửi…";
  try{await pcCall("chat_send",{...cur,text,ai:!!PC.ai});delete PC.draft[k];if(k===pcKey(PC.cur)){$("pc_text").value="";PC.ai="";pcNote("");$("pc_msg").textContent="Đã gửi"}}
  catch(e){if(k===pcKey(PC.cur)){pcNote(e.message);$("pc_msg").textContent=""}else alert(e.message)}finally{$("pc_send").disabled=false;if(k===pcKey(PC.cur)){await pcThread()}pcList()}};
"""
