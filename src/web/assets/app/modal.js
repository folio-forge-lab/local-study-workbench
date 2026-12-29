import { state, $, api, toast, closeParseTimer, openPdf } from "./core.js";
import { esc, mdToHtml, renderMath } from "./rich_text.js";

/* ---------- 弹窗 / 抽屉 ---------- */
function showModal(title, html){
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").classList.add("open");
  $("#modal-mask").classList.add("open");
  $("#modal").setAttribute("aria-hidden", "false");
  $("#modal-mask").setAttribute("aria-hidden", "false");
  document.body.classList.add("modal-open");
  renderMath($("#modal-body"));
  const first = $("#modal-body input, #modal-body select, #modal-body button");
  if(first) setTimeout(()=>first.focus(), 30);
}
function closeModal(){
  closeParseTimer();
  $("#modal").classList.remove("open");
  $("#modal-mask").classList.remove("open");
  $("#modal").setAttribute("aria-hidden", "true");
  $("#modal-mask").setAttribute("aria-hidden", "true");
  document.body.classList.remove("modal-open");
  $("#modal-body").innerHTML = "";
}
function bindModalDom(){
  const mc = $("#modal-close"); if(mc) mc.onclick = closeModal;
  const mm = $("#modal-mask"); if(mm) mm.onclick = closeModal;
  const dc = $("#drawer-close"); if(dc) dc.onclick = closeDrawer;
  const dm = $("#drawer-mask"); if(dm) dm.onclick = closeDrawer;
}
document.addEventListener("keydown", ev=>{ if(ev.key === "Escape") closeModal(); });

function openDrawer(title, html){
  $("#drawer-title").textContent = title || "预览";
  $("#drawer-body").innerHTML = html;
  $("#drawer").classList.add("open");
  $("#drawer-mask").classList.add("open");
  document.body.classList.add("drawer-open");
}
function closeDrawer(){
  const drawer = $("#drawer");
  document.body.classList.remove("drawer-open");
  drawer.classList.remove("open", "pdf-immersive");
  $("#drawer-mask").classList.remove("open");
  $("#drawer-body").innerHTML = "";
  if(document.fullscreenElement && drawer.contains(document.fullscreenElement)){
    document.exitFullscreen().catch(()=>{});
  }
}
document.addEventListener("keydown", e=>{ if(e.key === "Escape") closeDrawer(); });
function openMaterial(m){
  if(!m) return;
  if(m.kind === "pdf"){ openPdf(m.url, m.name); return; }
  if(m.kind === "image"){
    openDrawer(m.name, `<img class="preview" src="${esc(m.url)}" alt="${esc(m.name)}">
      <div class="actions"><a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口打开</a></div>`);
    return;
  }
  if(m.kind === "text"){
    openDrawer(m.name, `<div class="empty">加载中…</div>`);
    fetch(m.url).then(r=>r.text()).then(text=>{
      openDrawer(m.name, `<div class="md">${mdToHtml(text)}</div>`);
      renderMath($("#drawer-body"));
    }).catch(err=>openDrawer(m.name, `<div class="empty">${esc(err.message)}</div>`));
    return;
  }
  if(m.kind === "video" || m.kind === "audio"){
    const tag = m.kind === "video" ? "video" : "audio";
    openDrawer(m.name, `<${tag} class="media-preview ${tag}" controls preload="metadata"
        src="${esc(m.url)}" style="width:100%"></${tag}>
      <div class="actions" style="margin-top:10px">
        <a class="btn small" href="${esc(m.url)}" download="${esc(m.name)}">下载</a>
        <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
      </div>`);
    return;
  }
  window.open(m.url, "_blank", "noopener");
}
function openArtifact(url, name){
  if(!url) return;
  if(String(url).includes(".pdf") || String(name).toLowerCase().endsWith(".pdf")){
    openPdf(url, name); return;
  }
  openDrawer(name, `<div class="empty">加载中…</div>`);
  fetch(url).then(r=>r.text()).then(text=>{
    openDrawer(name, `<div class="md">${mdToHtml(text)}</div>`);
    renderMath($("#drawer-body"));
  }).catch(err=>openDrawer(name, `<div class="empty">${esc(err.message)}</div>`));
}

/* ---------- 讲义预览 ---------- */
async function openLecture(spec){
  const [course,stem] = String(spec||"").split("|");
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    let lecture = null;
    for(const space of state.SPACES){
      if(space.slug === course){
        lecture = (space.lectures||[]).find(item=>String(item.stem)===String(stem));
      }
    }
    const pdf = lecture && lecture.pdf;
    openDrawer(data.title+" · 笔记", `
      <div class="meta">${esc(data.date||"")} · ${esc(data.course)}</div>
      <div class="actions">${pdf?`<button class="btn small" id="lec-pdf">PDF 预览</button>`:""}</div>
      <div class="md" id="lecture-body"></div>`);
    const body = $("#lecture-body"); body.innerHTML = mdToHtml(data.markdown);
    renderMath(body);
    if(pdf) $("#lec-pdf").onclick=()=>openPdf(pdf.url, pdf.name);
  }catch(err){ toast(err.message); }
}
async function ensureLecture(det){
  if(det.dataset.loaded === "1") return;
  det.dataset.loaded = "1";
  const body = det.querySelector(".lec-body");
  const course = det.dataset.space, stem = det.dataset.stem;
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    const pdfBtn = det.querySelector("[data-pdf-url]");
    body.innerHTML = `<div class="lec-tools">${pdfBtn ? pdfBtn.outerHTML : ""}</div>
      <div class="md">${mdToHtml(data.markdown)}</div>`;
    body.querySelectorAll("[data-pdf-url]").forEach(btn=>{
      btn.onclick=()=>openPdf(btn.dataset.pdfUrl, btn.dataset.pdfTitle||"PDF 预览");
    });
    renderMath(body);
  }catch(err){
    det.dataset.loaded = "";
    body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

export {
  showModal, closeModal, openDrawer, closeDrawer, openMaterial, openArtifact,
  openLecture, ensureLecture, bindModalDom,
};
