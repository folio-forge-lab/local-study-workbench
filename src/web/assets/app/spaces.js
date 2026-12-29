import {
  state, $, $$, esc, badge, spaceCategoryBadge, CAT_BADGE, LECTURE_BADGE, fmtSize,
  api, action, toast, showModal, closeModal, openDrawer, openPdf, openMaterial, openArtifact,
  openStudio, bindEmptyActions, ensureLecture, notifyDdlChanged,
} from "./core.js";
import { mdToHtml, renderMath } from "./rich_text.js";
import { loadToday } from "./today.js";

/* ---------- 空间与资料 ---------- */
function materialMatches(m){
  if(state.FILTER.category && m.category !== state.FILTER.category) return false;
  if(state.FILTER.year && m.year !== state.FILTER.year) return false;
  if(state.FILTER.status && m.status !== state.FILTER.status) return false;
  if(state.FILTER.q){
    const text = [m.name,m.title,m.category,m.year,m.path].join(" ").toLowerCase();
    if(!text.includes(state.FILTER.q)) return false;
  }
  return true;
}
function renderMaterial(m){
  const cb = CAT_BADGE[m.category] || ["slate",m.category];
  const statuses = [["todo","未做"],["doing","在做"],["done","已完成"]];
  return `<div class="material" data-mkey="${esc(m.key)}">
    <div class="m-main">
      <div class="m-name">${esc(m.name)}</div>
      <div class="m-meta">${badge(cb[0],cb[1])} ${m.year?`<span class="badge">${esc(m.year)}</span>`:""}
        ${m.size?` · ${fmtSize(m.size)}`:""}${m.mtime?` · ${esc(m.mtime.replace("T"," ").slice(0,16))}`:""}</div>
    </div>
    <div class="m-actions">
      <div class="seg status" data-mstatus-key="${esc(m.key)}">
        ${statuses.map(([key,label])=>`<button type="button" data-status="${key}"
          class="${m.status===key?"active":""}">${label}</button>`).join("")}
      </div>
      ${m.kind==="file"?"":`<button class="btn small" data-preview-key="${esc(m.key)}">预览</button>`}
      <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
    </div>
  </div>`;
}
function findMaterial(key){
  for(const space of state.MAT.spaces||[]){
    const hit = (space.items||[]).find(item=>item.key===key);
    if(hit) return hit;
  }
  return null;
}
function artifactCell(label, artifact){
  const a = artifact || {exists:false};
  return `<div class="artifact">
    <div><div class="a-name">${esc(label)}</div>
    <div class="a-sub">${a.exists?`已生成 · ${fmtSize(a.size)} · ${esc((a.mtime||"").replace("T"," ").slice(0,16))}`:"未生成"}</div></div>
    ${a.exists && a.url?`<button class="btn small" data-artifact-url="${esc(a.url)}" data-artifact-title="${esc(label)}">预览</button>`:""}
  </div>`;
}
function renderSpaceBodyHtml(space){
  const mats = (space.items||[]).filter(materialMatches);
  const groups = {};
  mats.forEach(m=>{
    const cat = m.category || "其他";
    const year = m.year || "未标年份";
    if(!groups[cat]) groups[cat] = {};
    if(!groups[cat][year]) groups[cat][year] = [];
    groups[cat][year].push(m);
  });
  const catOrder = ["真题","讲义","复习资料","导入笔记","其他"];
  const groupHtml = Object.keys(groups).sort((a,b)=>catOrder.indexOf(a)-catOrder.indexOf(b))
    .map(cat=>{
      const years = groups[cat];
      const yearHtml = Object.keys(years).sort().reverse().map(year=>`
        <details class="mat-group">
          <summary>${badge((CAT_BADGE[cat]||["slate","其他"])[0],cat)}
            <span class="g-title">${esc(year)}</span>
            <span class="meta">${years[year].length} 份</span></summary>
          <div class="mat-list">${years[year].map(renderMaterial).join("")}</div>
        </details>`).join("");
      return `<div class="mat-cat"><div class="sec-title">${badge((CAT_BADGE[cat]||["slate","其他"])[0],cat)}
        <span class="hint">${mats.filter(m=>m.category===cat).length} 份资料</span></div>${yearHtml}</div>`;
    }).join("") || `<div class="empty">这个空间还没有资料。把 PDF / 图片 / Markdown 放进空间收件箱，或打开 Note Studio 生成笔记。
      <div class="empty-actions"><button class="btn small" data-empty="studio">打开 Note Studio</button></div></div>`;

  const lectures = (space.lectures||[]).map(lecture=>{
    const lb = LECTURE_BADGE[lecture.kind] || ["blue","笔记"];
    return `<details class="lecture" data-space="${esc(space.slug)}" data-stem="${esc(lecture.stem)}">
      <summary>
        <span class="lec-date">${esc(lecture.date||"—")}</span>
        ${badge(lb[0],lb[1])}
        <span class="lec-title">${esc(lecture.title||lecture.stem)}</span>
        ${lecture.brick_count?`<span class="badge">${lecture.brick_count} 砖</span>`:""}
        <span class="meta">${esc(lecture.stem)}</span>
      </summary>
      <div class="lec-body" data-body="1">
        <div class="lec-tools">
          ${lecture.pdf?`<button class="btn small" data-pdf-url="${esc(lecture.pdf.url)}" data-pdf-title="${esc(lecture.pdf.name)}">PDF 预览</button>`:""}
          <span class="meta">展开后加载笔记</span>
        </div>
        <div class="empty">展开后加载笔记…</div>
      </div>
    </details>`;
  }).join("") || `<div class="empty">还没有笔记。把 PDF / Markdown 放进空间收件箱，或打开 Note Studio 生成笔记。
    <div class="empty-actions"><button class="btn small" data-empty="studio">打开 Note Studio</button></div></div>`;

  const artifacts = space.artifacts;
  let studyHtml = "";
  if(artifacts){
    const compendium = (space.compendium||[]);
    const compHtml = compendium.length ? `
      <details class="compendium">
        <summary><b>跨讲合订本</b>
          <span class="meta">${esc(compendium[0].prefix||"")} · ${esc(compendium[0].generated_at||"")}</span>
        </summary>
        <div style="padding:0 12px 12px">
          <div class="meta">清单：${esc(compendium[0].manifest_path||"")}</div>
          ${compendium[0].pdf_url?`<div class="actions"><button class="btn small"
            data-pdf-url="${esc(compendium[0].pdf_url)}" data-pdf-title="合订本">PDF 预览</button></div>`:""}
        </div>
      </details>` : "";
    studyHtml = `<h3 class="sec-title">速查表与合订本
        <span class="hint">由学习与考试插件提供</span></h3>
      <div class="artifact-row">
        ${artifactCell("速查表 Markdown", artifacts.cheatsheet_md)}
        ${artifactCell("速查表 PDF", artifacts.cheatsheet_pdf)}
        ${artifactCell("薄弱点汇编", artifacts.weak_md)}
        ${artifactCell("薄弱点 PDF", artifacts.weak_pdf)}
      </div>${compHtml}`;
  }
  return `<h3 class="sec-title">空间资料 <span class="hint">手风琴按类型 / 年份归档；PDF 内嵌预览，状态可切换</span></h3>
    <div class="materials">${groupHtml}</div>
    <h3 class="sec-title">笔记与讲次 <span class="hint">默认折叠；顶部可一键全部展开 / 收起</span></h3>
    <div class="lectures">${lectures}</div>
    ${studyHtml}`;
}
function renderSpace(space){
  const artifacts = space.artifacts;
  const openNow = Boolean(state.ALL_OPEN);
  const hasFilter = Boolean(state.FILTER && (state.FILTER.q || state.FILTER.category || state.FILTER.year || state.FILTER.status));
  const matchedCount = hasFilter ? (space.items||[]).filter(materialMatches).length : (space.items||[]).length;
  return `<div class="card space-card${openNow ? " is-open" : ""}" data-space="${esc(space.slug)}" title="空间标识：${esc(space.slug)}">
    <div class="space-hd">
      <button type="button" class="space-toggle" aria-expanded="${openNow ? "true" : "false"}">
        <span>
          <h2>${esc(space.name)} ${spaceCategoryBadge(space)}</h2>
          <div class="meta">${esc(space.domain || space.category_label || space.description || "通用")} · ${esc(!space.semester || space.semester === "current" ? "当前阶段" : space.semester)}</div>
        </span>
      </button>
      <div class="badges">
        ${badge("blue",`笔记 ${(space.lectures||[]).length}`)}
        ${badge("amber", hasFilter ? `匹配 ${matchedCount}/${(space.items||[]).length}` : `资料 ${(space.items||[]).length}`)}
        ${artifacts?badge(artifacts.cheatsheet_pdf.exists?"green":"slate", artifacts.cheatsheet_pdf.exists?"速查表就绪":"速查表待生成"):""}
      </div>
      <div class="actions">
        <button class="btn primary" data-open-studio="1">Note Studio</button>
        <button class="btn small" data-upload-space="${esc(space.slug)}">上传资料</button>
        <button class="btn small" data-bind-space="${esc(space.slug)}">绑定文件夹</button>
        ${artifacts?`<button class="btn small" data-build-sheet="${esc(space.slug)}">生成速查表</button>
        <button class="btn small" data-sheet="${esc(space.slug)}">查看速查表</button>`:""}
        <button class="btn small" data-refresh="${esc(space.slug)}">刷新资料</button>
      </div>
    </div>
    <details class="space-details" data-space="${esc(space.slug)}" data-loaded="${openNow ? "1" : "0"}"${openNow ? " open" : ""}>
      <summary class="sr-only-summary">${esc(space.name)}</summary>
      <div class="space-body">
        ${openNow ? renderSpaceBodyHtml(space) : `<div class="empty">点击课程卡片展开加载资料与讲义…</div>`}
      </div>
    </details>
  </div>`;
}
function bindSpaceBodyEvents(card){
  if(!card) return;
  card.querySelectorAll("details.lecture").forEach(det=>{
    det.addEventListener("toggle", ()=>{ if(det.open) ensureLecture(det); });
  });
  card.querySelectorAll("[data-preview-key]").forEach(btn=>{
    btn.onclick=()=>openMaterial(findMaterial(btn.dataset.previewKey));
  });
  card.querySelectorAll("[data-mstatus-key]").forEach(seg=>{
    seg.querySelectorAll("button[data-status]").forEach(btn=>{
      btn.onclick=async()=>{
        const key = seg.dataset.mstatusKey;
        const m = findMaterial(key); if(!m) return;
        try{
          await action("material.status",{course:m.course,root:m.root,path:m.path,
            source_id:m.source_id||"",status:btn.dataset.status});
          m.status = btn.dataset.status;
          seg.querySelectorAll("button").forEach(b=>b.classList.toggle("active",b===btn));
          toast("资料状态已更新：" + btn.textContent);
        }catch(err){ toast(err.message); }
      };
    });
  });
  card.querySelectorAll("[data-pdf-url]").forEach(btn=>{
    btn.onclick=()=>openPdf(btn.dataset.pdfUrl, btn.dataset.pdfTitle||"PDF 预览");
  });
  card.querySelectorAll("[data-artifact-url]").forEach(btn=>{
    btn.onclick=()=>openArtifact(btn.dataset.artifactUrl, btn.dataset.artifactTitle);
  });
  bindEmptyActions(card);
}
function ensureSpaceBody(card){
  if(!card) return;
  const det = card.querySelector("details.space-details");
  if(!det || det.dataset.loaded === "1") return;
  const slug = String(det.dataset.space || card.dataset.space || "");
  const space = ((state.MAT && state.MAT.spaces) || state.SPACES || []).find(s=>String(s.slug) === slug);
  if(!space) return;
  const body = det.querySelector(".space-body");
  if(!body) return;
  det.dataset.loaded = "1";
  body.innerHTML = renderSpaceBodyHtml(space);
  bindSpaceBodyEvents(card);
  renderMath(body);
  if(state.ALL_OPEN){
    card.querySelectorAll("details").forEach(d=>{ if(!d.closest(".md")) d.open = true; });
  }
}
/* ---------- 空间导入：拖拽上传 / 绑定本地文件夹 ---------- */
function readFileAsBase64(file){
  return new Promise((resolve, reject)=>{
    const reader = new FileReader();
    reader.onload = ()=>{
      const text = String(reader.result || "");
      const idx = text.indexOf(",");
      resolve(idx >= 0 ? text.slice(idx + 1) : text);
    };
    reader.onerror = ()=>reject(new Error("读取文件失败：" + file.name));
    reader.readAsDataURL(file);
  });
}
function refreshImportSpaceSelect(){
  const select = $("#import-space-select");
  if(!select) return;
  const selected = select.value;
  const spaces = (state.MAT && state.MAT.spaces) || state.SPACES || [];
  if(!spaces.length){
    select.innerHTML = `<option value="">请先新建空间</option>`;
    return;
  }
  select.innerHTML = spaces.map(space=>`<option value="${esc(space.slug)}">${esc(space.name)}${
    space.category_label ? " · " + esc(space.category_label) : ""}</option>`).join("");
  if(selected && spaces.some(space=>space.slug === selected)) select.value = selected;
}
function openUploadPicker(){
  const input = $("#import-file-input");
  if(input) input.click();
}
async function uploadFilesToSpace(files, slug){
  const list = Array.from(files || []);
  const status = $("#import-status");
  if(!list.length) return;
  if(!slug){ toast("请先选择目标空间（或新建一个空间）"); return; }
  if(list.length > 24){ toast("单次最多上传 24 个文件"); return; }
  if(status) status.textContent = `正在上传 ${list.length} 个文件…`;
  try{
    const payloadFiles = [];
    for(const file of list){
      if(file.size > 64 * 1024 * 1024){ toast("文件过大（单文件上限 64MB）：" + file.name); continue; }
      payloadFiles.push({name: file.name,
        content_base64: await readFileAsBase64(file)});
    }
    if(!payloadFiles.length){ if(status) status.textContent = ""; return; }
    const data = await api("/api/v1/onboarding/upload", {method:"POST",
      body: JSON.stringify({slug, files: payloadFiles})});
    const msg = `已导入 ${data.count || 0} 个文件到「${(data.space || {}).name || slug}」`;
    if(status) status.textContent = msg +
      ((data.errors || []).length ? `（${data.errors.length} 个跳过）` : "");
    toast(msg);
    await loadSpaces();
    loadToday();
  }catch(err){
    if(status) status.textContent = "";
    toast("上传失败：" + err.message);
  }
}
function bindImportHub(){
  const drop = $("#import-drop");
  const input = $("#import-file-input");
  const select = $("#import-space-select");
  if(!drop || drop._bound) return;
  drop._bound = true;
  const browse = $("#import-drop-browse");
  const openBtn = $("#upload-files-open");
  const bindBtn = $("#bind-folder-open");
  if(browse) browse.onclick = openUploadPicker;
  if(openBtn) openBtn.onclick = openUploadPicker;
  if(bindBtn) bindBtn.onclick = ()=>openBindFolderModal(select ? select.value : "");
  if(input){
    input.onchange = ()=>{
      const files = input.files;
      input.value = "";
      uploadFilesToSpace(files, select ? select.value : "");
    };
  }
  ["dragenter", "dragover"].forEach(name=>drop.addEventListener(name, ev=>{
    ev.preventDefault(); ev.stopPropagation(); drop.classList.add("dragover");
  }));
  ["dragleave", "drop"].forEach(name=>drop.addEventListener(name, ev=>{
    ev.preventDefault(); ev.stopPropagation(); drop.classList.remove("dragover");
  }));
  drop.addEventListener("drop", ev=>{
    const files = ev.dataTransfer && ev.dataTransfer.files ? ev.dataTransfer.files : [];
    uploadFilesToSpace(files, select ? select.value : "");
  });
}
function openBindFolderModal(slug){
  const spaces = (state.MAT && state.MAT.spaces) || state.SPACES || [];
  const options = [`<option value="">自动新建空间</option>`].concat(spaces.map(space=>
    `<option value="${esc(space.slug)}" ${space.slug === slug ? "selected" : ""}>${esc(space.name)}</option>`)).join("");
  showModal("绑定本地已有文件夹（只读）", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <h3>将本机文件夹只读接入空间</h3>
        <div class="field"><label>目标空间</label>
          <select id="bind-folder-space">${options}</select></div>
        <div class="field"><label>本机文件夹绝对路径</label>
          <input id="bind-folder-path" placeholder="例如 D:/课程资料/线性代数"></div>
        <div class="field"><label>文件匹配（默认仅 Markdown 讲义）</label>
          <input id="bind-folder-glob" value="*.md" placeholder="*.md"></div>
        <div class="field"><label>来源标识（可选）</label>
          <input id="bind-folder-source" placeholder="留空使用 local-folder"></div>
        <p class="meta">只读绑定：工作台不会修改或移动原文件夹中的任何文件；路径仅在建立索引时读取。</p>
        <div class="actions"><button class="btn primary" id="bind-folder-submit">绑定并刷新索引</button></div>
      </section>
    </div>`);
  const submit = $("#bind-folder-submit");
  if(!submit) return;
  submit.onclick = async ()=>{
    const payload = {
      slug: $("#bind-folder-space").value,
      path: $("#bind-folder-path").value.trim(),
      file_glob: $("#bind-folder-glob").value.trim() || "*.md",
      source_id: $("#bind-folder-source").value.trim(),
    };
    if(!payload.path){ toast("请填写本机文件夹路径"); return; }
    submit.disabled = true; submit.textContent = "绑定中…";
    try{
      const data = await api("/api/v1/onboarding/bind-folder", {method:"POST",
        body: JSON.stringify(payload)});
      closeModal();
      toast(`已绑定「${(data.course || {}).name || payload.slug}」：索引 ${data.sessions_total || 0} 个讲次`);
      await loadSpaces();
      loadToday();
    }catch(err){
      toast("绑定失败：" + err.message);
      submit.disabled = false; submit.textContent = "绑定并刷新索引";
    }
  };
}

/* ---------- 待确认收件箱分流 ---------- */
async function loadTriage(){
  const bar = $("#triage-bar");
  const box = $("#triage-items");
  const sub = $("#triage-sub");
  if(!bar || !box) return;
  try{
    const data = await api("/api/triage");
    const items = data.items || [];
    if(!items.length){ bar.style.display = "none"; box.innerHTML = ""; return; }
    bar.style.display = "";
    if(sub) sub.textContent = `${items.length} 条待确认 · 一键分流到待办或归档`;
    box.innerHTML = items.map(item=>`
      <div class="triage-item" data-triage-id="${esc(item.id)}" data-triage-kind="${esc(item.kind)}">
        <div class="triage-main">
          <div class="title">${badge(item.tone || "amber", item.kind === "watch_event" ? "监控" : "资讯")} ${esc(item.title)}</div>
          <div class="meta">${esc(item.meta || "")}${item.summary ? " · " + esc(item.summary) : ""}</div>
        </div>
        <div class="triage-actions">
          <button type="button" class="btn small" data-triage-act="keep">保留</button>
          <button type="button" class="btn small primary" data-triage-act="convert">转任务</button>
          <button type="button" class="btn ghost small" data-triage-act="ignore">忽略归档</button>
        </div>
      </div>`).join("");
    box.querySelectorAll("[data-triage-act]").forEach(btn=>{
      btn.onclick = ()=>triageAction(btn, btn.closest(".triage-item"));
    });
  }catch(err){
    bar.style.display = "none";
  }
}
async function triageAction(btn, row){
  if(!row) return;
  const actionName = btn.dataset.triageAct;
  btn.disabled = true;
  try{
    const data = await api("/api/triage/action", {method:"POST",
      body: JSON.stringify({id: row.dataset.triageId, kind: row.dataset.triageKind,
        action: actionName})});
    toast(data.message || "已更新分流状态");
    await loadTriage();
    if(actionName === "convert"){
      notifyDdlChanged("triage");
      if(state.LAST_OVERVIEW) loadToday();
    }
  }catch(err){
    toast(err.message);
    btn.disabled = false;
  }
}

function renderSpaces(){
  const box = $("#spaces-body");
  if(!(state.MAT.spaces||[]).length){
    box.innerHTML = `<div class="card"><div class="empty">还没有空间。先新建一个空间，或加载生活与项目演示数据。
      <div class="empty-actions">
        <button class="btn primary small" data-empty="space">新建空间</button>
        <button class="btn small" data-empty="demo">加载演示数据</button>
        <button class="btn small" data-empty="studio">打开 Note Studio</button>
      </div></div></div>`;
    bindEmptyActions(box);
    applyFold();
    return;
  }
  box.innerHTML = (state.MAT.spaces||[]).map(renderSpace).join("");

  box.querySelectorAll(".space-card").forEach(card=>{
    const det = card.querySelector("details.space-details");
    const toggle = card.querySelector(".space-toggle");
    if(!det || !toggle) return;
    if(det.dataset.loaded === "1"){
      bindSpaceBodyEvents(card);
    }
    const sync = ()=>{
      if(det.open) ensureSpaceBody(card);
      card.classList.toggle("is-open", det.open);
      toggle.setAttribute("aria-expanded", det.open ? "true" : "false");
    };
    toggle.onclick = ()=>{ det.open = !det.open; sync(); };
    det.addEventListener("toggle", sync);
  });
  box.querySelectorAll("[data-open-studio]").forEach(btn=>{
    btn.onclick=()=>openStudio(btn);
  });
  box.querySelectorAll("button[data-build-sheet]").forEach(btn=>btn.onclick=async()=>{
    try{ await action("compendium.build",{course:btn.dataset.buildSheet,build_pdf:false});
      toast("速查表已生成"); loadSpaces(); }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("button[data-sheet]").forEach(btn=>btn.onclick=async()=>{
    try{ const data = await api(`/api/cheatsheet?course=${encodeURIComponent(btn.dataset.sheet)}`);
      openDrawer("速查表预览", `<div class="md">${mdToHtml(data.markdown)}</div>`);
      renderMath($("#drawer-body"));
    }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("button[data-refresh]").forEach(btn=>btn.onclick=async()=>{
    try{ await action("sessions.refresh",{course:btn.dataset.refresh});
      toast("资料已刷新"); loadSpaces(); }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("[data-upload-space]").forEach(btn=>btn.onclick=()=>{
    const select = $("#import-space-select");
    if(select) select.value = btn.dataset.uploadSpace;
    openUploadPicker();
  });
  box.querySelectorAll("[data-bind-space]").forEach(btn=>btn.onclick=()=>{
    openBindFolderModal(btn.dataset.bindSpace);
  });
  bindEmptyActions(box);
  applyFold();
}
async function loadSpaces(){
  try{
    const data = await api("/api/spaces");
    state.MAT = data;
    state.SPACES = data.spaces || [];
    const categories = new Set();
    const years = new Set();
    state.SPACES.forEach(space=>{
      (space.items||[]).forEach(item=>{
        if(item.category) categories.add(item.category);
        if(item.year) years.add(item.year);
      });
    });
    $("#mat-category").innerHTML = `<option value="">全部类型</option>` +
      Array.from(categories).map(item=>`<option value="${esc(item)}">${esc(item)}</option>`).join("");
    $("#mat-year").innerHTML = `<option value="">全部年份</option>` +
      Array.from(years).sort().reverse().map(item=>`<option value="${esc(item)}">${esc(item)}</option>`).join("");
    refreshImportSpaceSelect();
    bindImportHub();
    renderSpaces();
  }catch(err){ $("#spaces-body").innerHTML = `<div class="card"><div class="empty">${esc(err.message)}</div></div>`; }
}
function applyFold(){
  $$("#spaces-body .space-card").forEach(card=>{
    if(state.ALL_OPEN) ensureSpaceBody(card);
    card.querySelectorAll("details").forEach(d=>{ if(!d.closest(".md")) d.open = state.ALL_OPEN; });
    card.classList.toggle("is-open", state.ALL_OPEN);
    const btn = card.querySelector(".space-toggle");
    if(btn) btn.setAttribute("aria-expanded", state.ALL_OPEN ? "true" : "false");
  });
  $$("#fold-controls button").forEach(b=>b.classList.toggle("active",
    (b.dataset.fold==="open")===state.ALL_OPEN));
}
$("#fold-controls").addEventListener("click", ev=>{
  const btn = ev.target.closest("button[data-fold]"); if(!btn) return;
  state.ALL_OPEN = btn.dataset.fold === "open";
  applyFold();
});
["#mat-search","#mat-category","#mat-year","#mat-status"].forEach(sel=>{
  const el = $(sel);
  el.addEventListener(sel==="#mat-search" ? "input" : "change", ()=>{
    state.FILTER.q = $("#mat-search").value.trim().toLowerCase();
    state.FILTER.category = $("#mat-category").value;
    state.FILTER.year = $("#mat-year").value;
    state.FILTER.status = $("#mat-status").value;
    if(state.MAT && state.MAT.spaces) renderSpaces();
  });
});
$("#open-studio").onclick = ()=>openStudio($("#open-studio"));


state.loaders.loadSpaces = loadSpaces;
state.loaders.loadTriage = loadTriage;
state.loaders.findMaterial = findMaterial;
state.loaders.refreshImportSpaceSelect = refreshImportSpaceSelect;
state.loaders.bindImportHub = bindImportHub;
state.loaders.openUploadPicker = openUploadPicker;
state.loaders.openBindFolderModal = openBindFolderModal;

export {
  materialMatches, renderMaterial, findMaterial, artifactCell, renderSpace,
  refreshImportSpaceSelect, openUploadPicker, uploadFilesToSpace, bindImportHub, openBindFolderModal,
  loadTriage, triageAction, renderSpaces, loadSpaces, applyFold,
};
