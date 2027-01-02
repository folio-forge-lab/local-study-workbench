/* Study Pack · 笔记：课程目录、合订本专区、统一讲次列表与分屏阅读器。 */
(function(){
  const F = window.FolioForge;
  const RT = (F && F.richText) || {
    esc: v => F.esc(v),
    mdInline: t => (F && F.mdInline ? F.mdInline(t || "") : F.esc(t)),
    mdToHtml: s => (F && F.mdToHtml ? F.mdToHtml(s || "") : F.esc(s)),
    renderMath: el => { if(F && F.renderMath) F.renderMath(el); },
    parseClockSeconds: null,
    decorateTimestamps: null,
  };
  let DATA = {courses: []};
  let current = "";
  let currentLecture = null;
  let currentCompendium = "";
  let currentLectureView = "";
  let currentLectureTrack = "lecture";
  let sideBySideCompare = false;
  let pendingOpenLecture = null;
  let pendingJumpTarget = null;
  let jumpReturnTarget = null;

  function ensureSharedBasket(cb){
    if(window.FolioForgeExamBasket && window.FolioForgeItemCard){
      window.FolioForgeExamBasket.init().catch(()=>{});
      if(cb) cb();
      return Promise.resolve();
    }
    if(!window.__spSharedModulesPromise){
      const ver = F && typeof F.pluginAssetVer === "function" ? F.pluginAssetVer("2.3.0") : "2.3.0";
      const loadJs = src => (F && typeof F.loadScript === "function"
        ? F.loadScript(src)
        : new Promise((resolve, reject)=>{
            const s = document.createElement("script");
            s.src = src; s.onload = resolve; s.onerror = reject;
            document.head.appendChild(s);
          }));
      window.__spSharedModulesPromise = loadJs("/plugin-assets/study_pack/web/shared/exam_basket.js?v=" + encodeURIComponent(ver))
        .then(()=>loadJs("/plugin-assets/study_pack/web/shared/item_card.js?v=" + encodeURIComponent(ver)))
        .then(()=>window.FolioForgeExamBasket && window.FolioForgeExamBasket.init().catch(()=>{}))
        .catch(()=>{ window.__spSharedModulesPromise = null; });
    }
    return window.__spSharedModulesPromise.then(()=>{ if(cb) cb(); });
  }
  function canWideCompare(){
    return typeof window === "undefined" || !window.innerWidth || window.innerWidth >= 1280;
  }
  let lastPanel = null;
  let listCollapsed = window.matchMedia
    ? window.matchMedia("(max-width:767px)").matches : false;
  let userPinnedList = false;
  let fullscreenState = null;
  let searchTimer = null;
  const BRICK_DIGEST_KINDS = ["definition", "theorem", "method", "example"];
  const BRICK_DIGEST_LABELS = {
    definition: "定义", theorem: "定理", method: "方法", example: "例题",
  };

  const esc = value => RT.esc(value);
  const badge = (cls, text) => F.badge(cls, text);
  const courseOf = slug => (DATA.courses || []).find(row => row.slug === slug);
  const COMPENDIUM_META = {
    compendium: {cls: "comp", label: "完整合订本"},
    cheatsheet: {cls: "sheet", label: "精简速查表"},
    compilation: {cls: "compil", label: "背诵 / 讲义汇编"},
  };
  const SOURCE_LABELS = {
    uploaded: "本地上传", bound: "自建合订",
    generated: "智能汇编", synced: "",
  };

  function skeleton(panel){
    panel.innerHTML = `
      <div class="notes-layout">
        <aside class="card notes-side">
          <div class="card-hd"><h2>课程目录</h2>
            <span class="sub">星标置顶常用课程</span></div>
          <div id="nt-courses"><div class="empty">加载中…</div></div>
        </aside>
        <section class="notes-main">
          <div class="card nt-compendiums" id="nt-compendiums">
            <div class="card-hd">
              <div><h2>合订本与资料汇编</h2>
                <span class="sub" id="nt-comp-sub">加载中…</span></div>
              <div class="actions" style="margin-left:auto">
                <button class="btn primary small" id="nt-bind-open">📚 一键合订</button>
                <button class="btn small" id="nt-zip-open">📦 打包导出 ZIP</button>
                <button class="btn small" id="nt-upload-open">+ 上传 PDF</button>
              </div>
            </div>
            <div id="nt-compendium-list" class="nt-comp-grid">
              <div class="empty">加载中…</div>
            </div>
            <div id="nt-course-artifacts" class="nt-course-artifacts"></div>
          </div>
          <div class="notes-split">
            <div class="card nt-listcard">
              <div class="card-hd"><h2>单讲笔记</h2>
                <span class="sub" id="nt-list-sub">统一笔记 / PDF / 知识砖</span></div>
              <div class="nt-searchbar">
                <input type="search" id="nt-search" placeholder="全文检索：标题、概念、正文片段">
                <select id="nt-search-scope">
                  <option value="">全部课程</option>
                </select>
              </div>
              <div id="nt-search-results"></div>
              <div id="nt-pinned"></div>
              <details class="nt-lecture-fold" open>
                <summary><span>单讲笔记列表</span>
                  <span class="hint" id="nt-lecture-count"></span></summary>
                <div id="nt-lectures"><div class="empty">加载中…</div></div>
              </details>
            </div>
            <div class="card notes-reader">
              <div class="card-hd">
                <h2 id="nt-reader-title">阅读器</h2>
                <span class="sub" id="nt-reader-sub">从左侧选择讲次或合订本</span>
                <div class="actions" id="nt-reader-actions" style="margin-left:auto"></div>
              </div>
              <div id="nt-reader-body" class="nt-reader-body">
                <div class="empty">选择讲次或合订本后可在此分屏阅读；PDF 支持页码跳转。</div>
              </div>
            </div>
          </div>
        </section>
      </div>`;
    panel.querySelector("#nt-bind-open").onclick = ()=>openCompendiumModal(panel, "bind");
    panel.querySelector("#nt-zip-open").onclick = ()=>openZipExportModal(panel);
    panel.querySelector("#nt-upload-open").onclick = ()=>openUploadModal(panel);
    const split = panel.querySelector(".notes-split");
    if(split && listCollapsed) split.classList.add("list-collapsed");
    panel.querySelector("#nt-search").oninput = event=>{
      clearTimeout(searchTimer);
      const value = event.target.value.trim();
      searchTimer = setTimeout(()=>runSearch(panel, value), 260);
    };
    panel.querySelector("#nt-search-scope").onchange = ()=>{
      const value = panel.querySelector("#nt-search").value.trim();
      if(value) runSearch(panel, value);
    };
  }

  function renderCourses(panel){
    const box = panel.querySelector("#nt-courses");
    const courses = DATA.courses || [];
    if(!courses.length){
      box.innerHTML = `<div class="empty">当前学期还没有课程。先到「空间与资料」新建空间或导入讲义。</div>`;
      return;
    }
    box.innerHTML = courses.map(course=>`
      <div class="nt-course ${course.slug===current?"active":""}" data-course="${esc(course.slug)}">
        <button class="nt-star ${course.starred?"on":""}" title="星标课程"
          data-star-course="${esc(course.slug)}">${course.starred?"★":"☆"}</button>
        <div class="nt-course-main">
          <div class="nt-course-name">${esc(course.name)}</div>
          <div class="meta">${course.lectures.length} 讲 ·
            ${badge("blue","笔记 "+course.lectures.filter(l=>l.has_markdown).length)}
            ${badge("amber","砖 "+course.lectures.reduce((sum,l)=>sum+l.brick_count,0))}</div>
        </div>
      </div>`).join("");
    box.querySelectorAll("[data-course]").forEach(row=>{
      row.onclick = ev=>{
        if(ev.target.closest("[data-star-course]")) return;
        current = row.dataset.course;
        currentLecture = null;
        currentCompendium = "";
        renderCourses(panel); renderCompendiums(panel);
        renderPinned(panel); renderLectures(panel); resetReader(panel);
      };
    });
    box.querySelectorAll("[data-star-course]").forEach(btn=>{
      btn.onclick = async ev=>{
        ev.stopPropagation();
        try{
          await F.api("/api/notes/pin",{method:"POST",
            body:JSON.stringify({kind:"course", course:btn.dataset.starCourse})});
          await load(panel, btn.dataset.starCourse);
        }catch(err){ F.toast(err.message); }
      };
    });
  }

  function lectureButton(course, lecture, extra){
    const kind = F.LECTURE_BADGE[lecture.kind] || ["blue", lecture.kind_label || "讲义"];
    return `<div class="nt-pin-item" data-open-lecture="${esc(course.slug)}|${esc(lecture.stem)}">
      <div class="nt-pin-main">
        <div class="nt-pin-title">${esc(lecture.title)}</div>
        <div class="meta">${esc(lecture.date||"")} · ${badge(kind[0],kind[1])}
          ${lecture.brick_count?badge("slate",lecture.brick_count+" 砖"):""} ${extra||""}</div>
      </div>
      <button class="btn ghost small" data-pin-lecture="${esc(course.slug)}|${esc(lecture.stem)}"
        title="置顶 / 取消置顶">${(course.pinned||[]).some(row=>row.stem===lecture.stem)?"取消":"置顶"}</button>
    </div>`;
  }

  function artifactCard(course, kind, label, markdown, pdf){
    if(!markdown && !pdf) return "";
    return `<div class="nt-pin-item">
      <div class="nt-pin-main">
        <div class="nt-pin-title">${esc(label)}</div>
        <div class="meta">${markdown?"Markdown":""}${markdown&&pdf?" · ":""}${pdf?"PDF":""}</div>
      </div>
      <div class="actions">
        ${markdown?`<button class="btn small" data-open-artifact="${esc(markdown)}|${esc(label)}">阅读</button>`:""}
        ${pdf?`<button class="btn small" data-open-pdf="${esc(pdf)}|${esc(label)}">PDF</button>`:""}
      </div>
    </div>`;
  }

  function renderPinned(panel){
    const box = panel.querySelector("#nt-pinned");
    const course = courseOf(current);
    if(!course){ box.innerHTML = `<div class="empty">先选择一门课程。</div>`; return; }
    const pinned = course.pinned || [];
    const recitations = (course.recitations || []).filter(row=>
      !pinned.some(item=>item.stem === row.stem));
    const blocks = [];
    pinned.forEach(row=>blocks.push(lectureButton(course, row, badge("violet","手动置顶"))));
    recitations.forEach(row=>blocks.push(lectureButton(course, row, badge("amber","重点习题课"))));
    const visible = blocks.filter(Boolean);
    box.innerHTML = visible.length
      ? `<div class="nt-pin-title">置顶讲次</div>${visible.join("")}`
      : "";
    bindPinned(panel);
  }

  function bindPinned(panel){
    panel.querySelectorAll("[data-open-lecture]").forEach(row=>{
      row.onclick = ev=>{
        if(ev.target.closest("[data-pin-lecture]")) return;
        const [slug, stem] = row.dataset.openLecture.split("|");
        openLecture(panel, slug, stem);
      };
    });
    panel.querySelectorAll("[data-pin-lecture]").forEach(btn=>{
      btn.onclick = async ev=>{
        ev.stopPropagation();
        const [slug, stem] = btn.dataset.pinLecture.split("|");
        try{
          await F.api("/api/notes/pin",{method:"POST",
            body:JSON.stringify({kind:"lecture", course:slug, stem})});
          await load(panel, slug);
        }catch(err){ F.toast(err.message); }
      };
    });
    panel.querySelectorAll("[data-open-artifact]").forEach(btn=>{
      btn.onclick = ()=>{
        const [url, label] = btn.dataset.openArtifact.split("|");
        openArtifact(url, label);
      };
    });
    panel.querySelectorAll("[data-open-pdf]").forEach(btn=>{
      btn.onclick = ()=>{
        const [url, label] = btn.dataset.openPdf.split("|");
        F.openPdf(url, label);
      };
    });
  }

  /* ---------------------------------------------------- 合订本专区 ---- */
  function compCard(entry){
    const meta = COMPENDIUM_META[entry.kind] || {cls:"comp", label:entry.kind_label||"资料"};
    const kindLabel = entry.kind_label || meta.label;
    const sourceLabel = SOURCE_LABELS[entry.source] || "";
    const pages = Number(entry.page_count || 0);
    return `<div class="nt-comp-card nt-kind-${meta.cls}
      ${currentCompendium===entry.id?"active":""}" data-comp="${esc(entry.id)}">
      ${entry.deletable?`<button type="button" class="nt-comp-del"
        data-del-comp="${esc(entry.id)}" title="删除该资料">×</button>`:""}
      <div class="nt-comp-hd">
        <span class="nt-comp-kind">${esc(kindLabel)}</span>
        ${sourceLabel?`<span class="nt-comp-src">${esc(sourceLabel)}</span>`:""}
      </div>
      <div class="nt-comp-title" title="${esc(entry.title)}">${esc(entry.title)}</div>
      <div class="nt-comp-foot">
        <span class="nt-comp-meta">${pages?pages+" 页":"页数待统计"}
          ${entry.size_bytes?" · "+F.fmtSize(entry.size_bytes):""}
          ${entry.updated_at?" · "+esc(F.fmtWhen(entry.updated_at)):""}</span>
        <button type="button" class="nt-comp-fs" data-fs-comp="${esc(entry.id)}"
          title="全屏阅读">⛶ 全屏阅读</button>
      </div>
    </div>`;
  }

  function renderCourseArtifacts(panel, course){
    const box = panel.querySelector("#nt-course-artifacts");
    if(!box) return;
    if(!course){
      box.innerHTML = "";
      return;
    }
    const artifacts = course.artifacts || {};
    const groups = [
      {key: "cheatsheet", label: "速查表",
       md: artifacts.cheatsheet_md || {}, pdf: artifacts.cheatsheet_pdf || {},
       allowBuild: true},
      {key: "weak", label: "薄弱点汇编",
       md: artifacts.weak_md || {}, pdf: artifacts.weak_pdf || {},
       allowBuild: false},
    ];
    const rows = groups.map(item=>{
      const mdUrl = item.md && item.md.exists ? (item.md.url || "") : "";
      const pdfUrl = item.pdf && item.pdf.exists ? (item.pdf.url || "") : "";
      if(!mdUrl && !pdfUrl && !item.allowBuild) return "";
      const title = `${course.name} · ${item.label}`;
      return `<div class="nt-artifact-chip">
        <span class="nt-artifact-name">${esc(item.label)}</span>
        ${mdUrl?`<button type="button" class="btn small" data-open-artifact="${esc(mdUrl)}|${esc(title)}">预览 Markdown</button>`:""}
        ${pdfUrl?`<button type="button" class="btn small" data-open-pdf="${esc(pdfUrl)}|${esc(title)}">预览 PDF</button>`:""}
        ${item.allowBuild?`<button type="button" class="btn ghost small" data-build-cheatsheet="${esc(course.slug)}">${mdUrl || pdfUrl ? "更新速查表" : "生成速查表"}</button>`:""}
      </div>`;
    }).filter(Boolean).join("");
    if(!rows){
      box.innerHTML = "";
      return;
    }
    box.innerHTML = `<div class="nt-artifacts-title">速查表与资料预览</div>
      <div class="nt-artifacts-row">${rows}</div>`;
    box.querySelectorAll("[data-open-artifact]").forEach(btn=>{
      btn.onclick = ()=>{
        const [url, label] = btn.dataset.openArtifact.split("|");
        openArtifact(url, label);
      };
    });
    box.querySelectorAll("[data-open-pdf]").forEach(btn=>{
      btn.onclick = ()=>{
        const [url, label] = btn.dataset.openPdf.split("|");
        F.openPdf(url, label);
      };
    });
    box.querySelectorAll("[data-build-cheatsheet]").forEach(btn=>{
      btn.onclick = async ()=>{
        btn.disabled = true;
        try{
          await F.action("compendium.build", {
            course: btn.dataset.buildCheatsheet, build_pdf: false});
          F.toast("速查表已生成");
          await load(panel, course.slug);
        }catch(err){
          F.toast(err.message);
          btn.disabled = false;
        }
      };
    });
  }

  function renderCompendiums(panel){
    const box = panel.querySelector("#nt-compendium-list");
    const sub = panel.querySelector("#nt-comp-sub");
    const course = courseOf(current);
    if(!course){
      box.innerHTML = `<div class="empty">先选择一门课程。</div>`;
      if(sub) sub.textContent = "";
      renderCourseArtifacts(panel, null);
      return;
    }
    const rows = course.compendiums || [];
    if(sub){
      sub.textContent = rows.length
        ? `${rows.length} 份资料 · 点击卡片在右侧分屏预览`
        : "上传本地 PDF，或将多份讲次 / 散装 PDF 装订为带目录书签的合订本";
    }
    box.innerHTML = rows.length ? rows.map(compCard).join("")
      : `<div class="empty">这门课还没有合订本；点右上角「📚 一键合订」或「+ 上传 PDF」。</div>`;
    renderCourseArtifacts(panel, course);
    box.querySelectorAll("[data-comp]").forEach(card=>{
      card.onclick = ev=>{
        if(ev.target.closest("[data-del-comp]") ||
           ev.target.closest("[data-fs-comp]")) return;
        const entry = rows.find(row=>row.id===card.dataset.comp);
        if(entry) openCompendium(panel, entry);
      };
    });
    box.querySelectorAll("[data-fs-comp]").forEach(btn=>{
      btn.onclick = ev=>{
        ev.stopPropagation();
        const entry = rows.find(row=>row.id===btn.dataset.fsComp);
        if(entry){
          openFullscreenReader(panel, {kind:"compendium",
            course:course.slug, entryId:entry.id});
        }
      };
    });
    box.querySelectorAll("[data-del-comp]").forEach(btn=>{
      btn.onclick = async ev=>{
        ev.stopPropagation();
        const entry = rows.find(row=>row.id===btn.dataset.delComp);
        if(!entry) return;
        if(!window.confirm(`删除「${entry.title}」？文件会从本机课程目录移除。`)) return;
        try{
          await F.api("/api/compendiums/delete",{method:"POST",
            body:JSON.stringify({course:course.slug, id:entry.id})});
          F.toast("已删除资料");
          if(currentCompendium===entry.id){ currentCompendium=""; resetReader(panel); }
          await load(panel, course.slug);
        }catch(err){ F.toast(err.message); }
      };
    });
  }

  function openCompendium(panel, entry){
    currentCompendium = entry.id;
    currentLecture = null;
    renderCompendiums(panel);
    const title = panel.querySelector("#nt-reader-title");
    const sub = panel.querySelector("#nt-reader-sub");
    const actions = panel.querySelector("#nt-reader-actions");
    const body = panel.querySelector("#nt-reader-body");
    title.textContent = entry.title;
    sub.textContent = [entry.kind_label,
      entry.page_count?entry.page_count+" 页":"",
      entry.source_label, F.fmtWhen(entry.updated_at)].filter(Boolean).join(" · ");
    const maxPage = Math.max(1, Number(entry.page_count || 1));
    actions.innerHTML = `
      <button class="btn ghost small" id="nt-toggle-list">${listCollapsed?"⇥ 展开目录":"⇤ 收起目录"}</button>
      <span class="nt-page-jump"><input type="number" min="1" max="${maxPage}"
        id="nt-page-input" value="1" title="页码"><button class="btn ghost small"
        id="nt-page-go">跳转</button></span>
      ${entry.html_url?`<a class="btn small" href="${esc(entry.html_url)}" target="_blank" rel="noreferrer">打印 HTML</a>`:""}
      <a class="btn small" href="${esc(entry.pdf_url)}" target="_blank"
        rel="noreferrer">新标签页</a>
      <a class="btn ghost small" href="${esc(entry.pdf_url)}" download>下载</a>
      <button class="btn small" id="nt-fs-open">⛶ 全屏阅读</button>`;
    const pageUrl = page =>
      `${entry.pdf_url}&jump=${page}#page=${page}&zoom=page-width`;
    body.innerHTML = `<iframe class="pdf-frame nt-pdf" id="nt-comp-frame"
      src="${esc(pageUrl(1))}" title="${esc(entry.title)}"></iframe>`;
    const go = actions.querySelector("#nt-page-go");
    if(go) go.onclick = ()=>{
      const input = actions.querySelector("#nt-page-input");
      const page = Math.min(maxPage, Math.max(1, Number(input.value || 1)));
      const frame = body.querySelector("#nt-comp-frame");
      /* 仅改 hash 不会触发 Chrome 内置 PDF 阅读器重载，附加查询参数强制刷新。 */
      if(frame) frame.src = pageUrl(page);
    };
    bindReaderChrome(panel);
    const fsBtn = actions.querySelector("#nt-fs-open");
    if(fsBtn) fsBtn.onclick = ()=>openFullscreenReader(panel,
      {kind:"compendium", course:current, entryId:entry.id});
  }

  function resetReader(panel){
    panel.querySelector("#nt-reader-title").textContent = "阅读器";
    panel.querySelector("#nt-reader-sub").textContent = "从左侧选择讲次或合订本";
    panel.querySelector("#nt-reader-actions").innerHTML = "";
    panel.querySelector("#nt-reader-body").innerHTML =
      `<div class="empty">选择讲次或合订本后可在此分屏阅读；PDF 支持页码跳转。</div>`;
    currentLecture = null;
    currentCompendium = "";
  }

  /* ------------------------------------------------------ 弹窗与上传 ---- */
  function closeNoteModal(){
    const mask = document.getElementById("nt-modal-mask");
    if(mask) mask.remove();
  }

  function noteModal(panel, title, html){
    closeNoteModal();
    const mask = document.createElement("div");
    mask.className = "nt-modal-mask";
    mask.id = "nt-modal-mask";
    mask.innerHTML = `<div class="nt-modal">
      <header><b>${esc(title)}</b><span class="spacer"></span>
        <button type="button" class="btn ghost small" id="nt-modal-close">关闭</button></header>
      <div class="nt-modal-body">${html}</div>
    </div>`;
    panel.appendChild(mask);
    mask.querySelector("#nt-modal-close").onclick = closeNoteModal;
    mask.addEventListener("click", ev=>{ if(ev.target===mask) closeNoteModal(); });
    return mask;
  }

  function withQuery(path, params){
    const base = F.withSemester ? F.withSemester(path) : path;
    return base + (base.includes("?") ? "&" : "?") + new URLSearchParams(params).toString();
  }

  function candidateRows(course){
    const rows = [];
    (course.lectures||[]).forEach(lecture=>{
      if(!lecture.pdf) return;
      rows.push({
        key: "lecture:" + lecture.stem,
        label: `${lecture.title}（${lecture.date||"未标日期"}）`,
        source: {type:"lecture", stem:lecture.stem, label:lecture.title},
      });
    });
    (course.compendiums||[]).forEach(entry=>{
      rows.push({
        key: "entry:" + entry.id,
        label: `${entry.title}（${entry.kind_label}）`,
        source: {type:"entry", id:entry.id, label:entry.title},
      });
    });
    return rows;
  }

  function openCompendiumModal(panel, mode){
    const course = courseOf(current);
    if(!course){ F.toast("先选择一门课程"); return; }
    if(F.readOnly && F.readOnly()){ F.toast("历史学期为只读视图：请先切回活跃学期"); return; }
    const candidates = candidateRows(course);
    const picked = [];
    const mask = noteModal(panel, "📚 一键合订", `
      <div class="nt-modal-tabs">
        <button type="button" class="${mode==="bind"?"active":""}" data-nt-mode="bind">多份 PDF 合并装订</button>
        <button type="button" class="${mode==="smart"?"active":""}" data-nt-mode="smart">按知识砖 / 讲次精选汇编</button>
      </div>
      <div class="nt-pane" id="nt-bind-pane" ${mode==="bind"?"":"style='display:none'"}>
        <div class="parse-row">
          <div class="parse-field"><label>合订本标题</label>
            <input id="nt-bind-title" placeholder="例如：期末合订本（自建）"></div>
          <div class="parse-field"><label>资料分类</label>
            <select id="nt-bind-kind">
              <option value="compendium">完整合订本</option>
              <option value="compilation">背诵 / 讲义汇编</option>
              <option value="cheatsheet">精简速查表</option>
            </select></div>
        </div>
        <div class="nt-src-grid">
          <div>
            <div class="nt-sub-title">可装订 PDF（讲次 / 已有资料）</div>
            <div class="nt-src-list">
              ${candidates.map(row=>`<label class="nt-src-row">
                <input type="checkbox" value="${esc(row.key)}">
                <span>${esc(row.label)}</span></label>`).join("")
                || `<div class="empty">当前课程没有可装订的讲次或已有 PDF。</div>`}
            </div>
          </div>
          <div>
            <div class="nt-sub-title">装订顺序（自动写入目录书签）</div>
            <div class="nt-picked" id="nt-picked">
              <div class="empty">勾选左侧 PDF 后在此排序。</div></div>
          </div>
        </div>
        <div class="actions">
          <button class="btn primary" id="nt-bind-run" disabled>至少选择 2 份 PDF</button>
          <span class="meta">合并后每份分册标题自动写入可点击目录书签，并统计总页数。</span>
        </div>
      </div>
      <div class="nt-pane" id="nt-smart-pane" ${mode==="smart"?"":"style='display:none'"}>
        <div class="parse-row">
          <div class="parse-field"><label>汇编标题</label>
            <input id="nt-smart-title" placeholder="例如：红黄薄弱知识砖精选"></div>
        </div>
        <div class="nt-src-grid">
          <div>
            <div class="nt-sub-title">讲次范围（不选 = 全部讲次）</div>
            <div class="nt-src-list">
              ${(course.lectures||[]).map(lecture=>`<label class="nt-src-row">
                <input type="checkbox" data-smart-lecture value="${esc(lecture.stem)}">
                <span>${esc(lecture.title)}</span></label>`).join("")
                || `<div class="empty">当前课程还没有讲次。</div>`}
            </div>
          </div>
          <div>
            <div class="nt-sub-title">掌握状态（不选 = 全部状态）</div>
            <div class="nt-status-list">
              <label class="chk"><input type="checkbox" data-smart-status value="red" checked> 红</label>
              <label class="chk"><input type="checkbox" data-smart-status value="yellow" checked> 黄</label>
              <label class="chk"><input type="checkbox" data-smart-status value="green"> 绿</label>
              <label class="chk"><input type="checkbox" data-smart-status value="unrated"> 未评</label>
            </div>
            <div class="nt-sub-title" style="margin-top:8px">题型 / 知识砖筛选</div>
            <div class="nt-chip-row" id="nt-smart-kind-chips">
              <button type="button" class="nt-chip active" data-smart-kinds="">全部</button>
              <button type="button" class="nt-chip" data-smart-kinds="definition,theorem,method">仅定义/定理/方法</button>
              <button type="button" class="nt-chip" data-smart-kinds="pitfall">仅易错点</button>
              <button type="button" class="nt-chip" data-smart-kinds="example">仅例题/习题</button>
            </div>
            <div class="nt-sub-title" style="margin-top:8px">解答与提示排版</div>
            <div class="seg" id="nt-smart-answers" role="group" aria-label="解答与提示排版">
              <button type="button" class="active" data-answer-mode="inline">答案随题</button>
              <button type="button" data-answer-mode="appendix">答案放附录</button>
              <button type="button" data-answer-mode="none">不带答案</button>
            </div>
            <p class="meta">支持「答案放附录」集中排到卷末或「不带答案」纯刷题（最多 300 块，附讲次书签）。</p>
          </div>
        </div>
        <div class="actions">
          <button class="btn primary" id="nt-smart-run">生成精选汇编</button>
          <span class="meta">优先使用离线 KaTeX 高清排版，不可用时自动降级为 reportlab。</span>
        </div>
      </div>`);
    mask.querySelectorAll("[data-nt-mode]").forEach(btn=>{
      btn.onclick = ()=>{
        mask.querySelectorAll("[data-nt-mode]").forEach(other=>
          other.classList.toggle("active", other===btn));
        const bindMode = btn.dataset.ntMode === "bind";
        mask.querySelector("#nt-bind-pane").style.display = bindMode ? "" : "none";
        mask.querySelector("#nt-smart-pane").style.display = bindMode ? "none" : "";
      };
    });
    const pickedBox = mask.querySelector("#nt-picked");
    const runBind = mask.querySelector("#nt-bind-run");
    const renderPicked = ()=>{
      pickedBox.innerHTML = picked.length ? picked.map((row, index)=>`
        <div class="nt-picked-row">
          <span class="nt-picked-order">${index+1}</span>
          <span class="nt-picked-label">${esc(row.label)}</span>
          <span class="nt-picked-btns">
            <button type="button" class="btn ghost small" data-move="${index}|-1"
              ${index===0?"disabled":""}>↑</button>
            <button type="button" class="btn ghost small" data-move="${index}|1"
              ${index===picked.length-1?"disabled":""}>↓</button>
            <button type="button" class="btn ghost small" data-drop="${index}">移除</button>
          </span>
        </div>`).join("") : `<div class="empty">勾选左侧 PDF 后在此排序。</div>`;
      pickedBox.querySelectorAll("[data-move]").forEach(btn=>{
        btn.onclick = ()=>{
          const parts = btn.dataset.move.split("|").map(Number);
          const from = parts[0], to = parts[0] + parts[1];
          if(to < 0 || to >= picked.length) return;
          const item = picked.splice(from, 1)[0];
          picked.splice(to, 0, item);
          renderPicked();
        };
      });
      pickedBox.querySelectorAll("[data-drop]").forEach(btn=>{
        btn.onclick = ()=>{
          const index = Number(btn.dataset.drop);
          const item = picked.splice(index, 1)[0];
          const input = mask.querySelector(`input[value="${CSS.escape(item.key)}"]`);
          if(input) input.checked = false;
          renderPicked();
        };
      });
      runBind.disabled = picked.length < 2;
      runBind.textContent = picked.length < 2 ? "至少选择 2 份 PDF"
        : `生成合订本（${picked.length} 份）`;
    };
    mask.querySelectorAll(".nt-src-row input").forEach(input=>{
      input.onchange = ()=>{
        const key = input.value;
        if(input.checked){
          const row = candidates.find(item=>item.key===key);
          if(row && !picked.some(item=>item.key===key)) picked.push(row);
        }else{
          const index = picked.findIndex(item=>item.key===key);
          if(index >= 0) picked.splice(index, 1);
        }
        renderPicked();
      };
    });
    runBind.onclick = async ()=>{
      const title = mask.querySelector("#nt-bind-title").value.trim()
        || `${course.name} · 自建合订本`;
      const kind = mask.querySelector("#nt-bind-kind").value;
      runBind.disabled = true; runBind.textContent = "装订中…";
      try{
        const data = await F.api("/api/compendiums/bind",{method:"POST",
          body:JSON.stringify({course:course.slug, title, kind,
            sources:picked.map(row=>row.source)})});
        F.toast(`合订完成：${data.page_count} 页`);
        closeNoteModal();
        await load(panel, course.slug);
        const entry = ((courseOf(course.slug)||{}).compendiums||[])
          .find(row=>row.id===data.entry.id);
        if(entry) openCompendium(panel, entry);
      }catch(err){
        F.toast(err.message);
        renderPicked();
      }
    };
    const kindChips = mask.querySelectorAll("[data-smart-kinds]");
    let selectedOnlyKinds = null;
    kindChips.forEach(chip=>{
      chip.onclick = ()=>{
        kindChips.forEach(other=>other.classList.toggle("active", other===chip));
        const raw = String(chip.dataset.smartKinds || "").trim();
        selectedOnlyKinds = raw ? raw.split(",").filter(Boolean) : null;
      };
    });
    const ansBtns = mask.querySelectorAll("[data-answer-mode]");
    let answerPlacement = "inline";
    ansBtns.forEach(btn=>{
      btn.onclick = ()=>{
        answerPlacement = btn.dataset.answerMode || "inline";
        ansBtns.forEach(other=>other.classList.toggle("active", other===btn));
      };
    });
    const runSmart = mask.querySelector("#nt-smart-run");
    runSmart.onclick = async ()=>{
      const includeAnswers = answerPlacement !== "none";
      const rawTitle = mask.querySelector("#nt-smart-title").value.trim();
      const suffix = answerPlacement === "none" ? "（无答案刷题版）"
        : (answerPlacement === "appendix" ? "（答案附录版）" : "");
      const title = rawTitle || `${course.name} · 考前精选汇编${suffix}`;
      const stems = Array.from(
        mask.querySelectorAll("[data-smart-lecture]:checked")).map(el=>el.value);
      const statuses = Array.from(
        mask.querySelectorAll("[data-smart-status]:checked")).map(el=>el.value);
      runSmart.disabled = true; runSmart.textContent = "生成中…";
      try{
        const data = await F.api("/api/compendiums/build",{method:"POST",
          body:JSON.stringify({course:course.slug, title,
            lecture_stems:stems, statuses, kinds:[],
            include_answers:includeAnswers,
            answer_placement:answerPlacement,
            only_kinds:selectedOnlyKinds})});
        F.toast(`精选汇编已生成：${data.brick_count} 块知识砖 / ${data.page_count} 页`);
        closeNoteModal();
        await load(panel, course.slug);
        const entry = ((courseOf(course.slug)||{}).compendiums||[])
          .find(row=>row.id===data.entry.id);
        if(entry) openCompendium(panel, entry);
      }catch(err){
        F.toast(err.message);
        runSmart.disabled = false; runSmart.textContent = "生成精选汇编";
      }
    };
    renderPicked();
  }

  function openUploadModal(panel){
    const course = courseOf(current);
    if(!course){ F.toast("先选择一门课程"); return; }
    if(F.readOnly && F.readOnly()){ F.toast("历史学期为只读视图：请先切回活跃学期"); return; }
    const mask = noteModal(panel, "+ 上传本地 PDF", `
      <div class="parse-row">
        <div class="parse-field"><label>资料标题（留空则使用文件名）</label>
          <input id="nt-upload-title" placeholder="例如：课程讲义合订（本地）"></div>
        <div class="parse-field"><label>资料分类</label>
          <select id="nt-upload-kind">
            <option value="compendium">完整合订本</option>
            <option value="compilation">背诵 / 讲义汇编</option>
            <option value="cheatsheet">精简速查表</option>
          </select></div>
      </div>
      <div class="parse-field"><label>选择 PDF 文件（≤ 64 MB）</label>
        <input type="file" id="nt-upload-file" accept=".pdf,application/pdf"></div>
      <div class="actions"><button class="btn primary" id="nt-upload-run">上传并登记</button>
        <span class="meta">自动读取页数并挂到本课程顶部专区。</span></div>`);
    const run = mask.querySelector("#nt-upload-run");
    run.onclick = async ()=>{
      const input = mask.querySelector("#nt-upload-file");
      const file = input.files && input.files[0];
      if(!file){ F.toast("请选择 PDF 文件"); return; }
      if(!/\.pdf$/i.test(file.name) && file.type !== "application/pdf"){
        F.toast("只支持 PDF 文件"); return;
      }
      if(file.size > 64 * 1024 * 1024){ F.toast("PDF 超过 64 MB 上限"); return; }
      const title = mask.querySelector("#nt-upload-title").value.trim();
      const kind = mask.querySelector("#nt-upload-kind").value;
      run.disabled = true; run.textContent = "上传中…";
      try{
        const path = withQuery("/api/compendiums/upload",
          {course:course.slug, filename:file.name, title, kind});
        const res = await fetch(path, {method:"POST",
          headers:{"Content-Type":"application/pdf"}, body:file});
        const data = await res.json().catch(()=>({ok:false, error:"响应不是 JSON"}));
        if(!res.ok || data.ok === false){
          const err = data.error;
          throw new Error(typeof err === "string" ? err
            : (err && err.message) || "上传失败");
        }
        F.toast("PDF 已上传并登记");
        closeNoteModal();
        await load(panel, course.slug);
        const entry = ((courseOf(course.slug)||{}).compendiums||[])
          .find(row=>row.id===data.entry.id);
        if(entry) openCompendium(panel, entry);
      }catch(err){
        F.toast(err.message);
        run.disabled = false; run.textContent = "上传并登记";
      }
    };
  }

  function openZipExportModal(panel){
    const course = courseOf(current);
    if(!course){ F.toast("先选择一门课程"); return; }
    const mdLectures = (course.lectures||[]).filter(l=>l.has_markdown);
    if(!mdLectures.length){
      F.toast("该课程还没有可导出的 Markdown 讲义");
      return;
    }
    const mask = noteModal(panel, `📦 打包导出离线 Markdown (${course.name})`, `
      <p class="meta">生成自包含 ZIP：各讲 Markdown + 自动收集图片至 <code>assets/</code> + <code>README.md</code> 索引，解压即可离线看图。</p>
      <div class="actions" style="margin-bottom:8px">
        <button type="button" class="btn ghost small" id="nt-zip-all">全选</button>
        <button type="button" class="btn ghost small" id="nt-zip-none">全不选</button>
        <label class="chk" style="margin-left:auto">
          <input type="checkbox" id="nt-zip-tx"> 附带时间戳原文 transcript.md
        </label>
      </div>
      <div class="nt-src-list" style="max-height:260px;overflow:auto">
        ${mdLectures.map(lecture=>`<label class="nt-src-row">
          <input type="checkbox" data-zip-lecture value="${esc(lecture.stem)}" checked>
          <span>${esc(lecture.date ? lecture.date + " · " : "")}${esc(lecture.title)}</span>
        </label>`).join("")}
      </div>
      <div class="actions" style="margin-top:12px">
        <button class="btn primary" id="nt-zip-run">下载 ZIP 压缩包</button>
        <span class="meta" id="nt-zip-status">已选 ${mdLectures.length} 讲</span>
      </div>`);
    const updateCount = ()=>{
      const n = mask.querySelectorAll("[data-zip-lecture]:checked").length;
      const st = mask.querySelector("#nt-zip-status");
      if(st) st.textContent = `已选 ${n} 讲`;
    };
    mask.querySelectorAll("[data-zip-lecture]").forEach(cb=>{ cb.onchange = updateCount; });
    mask.querySelector("#nt-zip-all").onclick = ()=>{
      mask.querySelectorAll("[data-zip-lecture]").forEach(cb=>{ cb.checked = true; });
      updateCount();
    };
    mask.querySelector("#nt-zip-none").onclick = ()=>{
      mask.querySelectorAll("[data-zip-lecture]").forEach(cb=>{ cb.checked = false; });
      updateCount();
    };
    const run = mask.querySelector("#nt-zip-run");
    run.onclick = ()=>{
      const stems = Array.from(
        mask.querySelectorAll("[data-zip-lecture]:checked")).map(cb=>cb.value);
      if(!stems.length){ F.toast("请至少勾选 1 篇讲义"); return; }
      const includeTx = Boolean((mask.querySelector("#nt-zip-tx")||{}).checked);
      const url = withQuery("/api/notes/export_zip", {
        course: course.slug,
        stems: stems.join(","),
        include_transcript: includeTx ? "1" : "0",
      });
      const link = document.createElement("a");
      link.href = url;
      link.download = `${course.slug}_lectures.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      F.toast(`开始下载 ${stems.length} 讲离线包`);
      closeNoteModal();
    };
  }

  function renderLectures(panel){
    const box = panel.querySelector("#nt-lectures");
    const course = courseOf(current);
    const count = panel.querySelector("#nt-lecture-count");
    if(!course){
      box.innerHTML = `<div class="empty">先选择一门课程。</div>`;
      if(count) count.textContent = "";
      return;
    }
    const rows = course.lectures || [];
    if(count) count.textContent = `${rows.length} 讲 · 按日期排序`;
    box.innerHTML = rows.map(row=>{
      const kind = F.LECTURE_BADGE[row.kind] || ["blue", row.kind_label || "讲义"];
      const pinned = (course.pinned||[]).some(item=>item.stem===row.stem);
      return `<div class="nt-lecture" data-lecture="${esc(row.stem)}">
        <span class="nt-date">${esc(row.date||"—")}</span>
        ${badge(kind[0],kind[1])}
        <span class="nt-lec-title">${esc(row.title)}</span>
        ${row.brick_count?badge("slate",row.brick_count+" 砖"):""}
        ${row.has_markdown?badge("blue","MD"):""}
        ${row.pdf?badge("green","PDF"):""}
        <button class="btn ghost small nt-pin-btn" data-pin-row="${esc(row.stem)}"
          title="置顶">${pinned?"★":"☆"}</button>
      </div>`;
    }).join("") || `<div class="empty">该课程还没有讲次；导入讲义或打开 Note Studio 生成笔记。</div>`;
    box.querySelectorAll(".nt-lecture").forEach(row=>{
      row.onclick = ev=>{
        if(ev.target.closest("[data-pin-row]")) return;
        openLecture(panel, course.slug, row.dataset.lecture);
      };
    });
    box.querySelectorAll("[data-pin-row]").forEach(btn=>{
      btn.onclick = async ev=>{
        ev.stopPropagation();
        try{
          await F.api("/api/notes/pin",{method:"POST",
            body:JSON.stringify({kind:"lecture", course:course.slug,
              stem:btn.dataset.pinRow})});
          await load(panel, course.slug);
        }catch(err){ F.toast(err.message); }
      };
    });
  }

  function openArtifact(url, label){
    F.openDrawer(label || "资料预览", `<div class="empty">加载中…</div>`);
    fetch(url).then(res=>{
      if(!res.ok) throw new Error("无法读取资料");
      return res.text();
    }).then(text=>{
      F.openDrawer(label || "资料预览",
        `<div class="md">${RT.mdToHtml(text)}</div>`);
      RT.renderMath(document.querySelector("#drawer-body"));
    }).catch(err=>F.openDrawer(label || "资料预览",
      `<div class="empty">${esc(err.message)}</div>`));
  }

  async function openLecture(panel, slug, stem, opts){
    opts = opts || {};
    const course = courseOf(slug);
    if(!course) return;
    const lecture = (course.lectures||[]).find(row=>row.stem===stem);
    if(!lecture) return;
    currentLecture = {course: course, lecture};
    currentCompendium = "";
    currentLectureTrack = "lecture";
    sideBySideCompare = false;
    if(opts.returnTab){
      jumpReturnTarget = {tab: String(opts.returnTab), label: String(opts.returnLabel || "← 返回刷题")};
    }else if(!opts.preserveReturn){
      jumpReturnTarget = null;
    }
    pendingJumpTarget = opts.highlightBrick
      ? {brickId: String(opts.highlightBrick)}
      : null;
    if(!userPinnedList && !listCollapsed){
      listCollapsed = true;
      const split = panel.querySelector(".notes-split");
      if(split) split.classList.add("list-collapsed");
    }
    renderCompendiums(panel);
    const title = panel.querySelector("#nt-reader-title");
    const sub = panel.querySelector("#nt-reader-sub");
    const actions = panel.querySelector("#nt-reader-actions");
    const body = panel.querySelector("#nt-reader-body");
    title.textContent = lecture.title;
    sub.textContent = [lecture.date, lecture.kind_label,
      lecture.brick_count?lecture.brick_count+" 砖":""].filter(Boolean).join(" · ");
    const pinned = (course.pinned||[]).some(row=>row.stem===stem);
    const hasPdf = Boolean(lecture.pdf);
    actions.innerHTML = `
      ${jumpReturnTarget ? `<button type="button" class="btn small primary" id="nt-jump-return">${esc(jumpReturnTarget.label)}</button>` : ""}
      <button class="btn ghost small" id="nt-toggle-list">${listCollapsed?"⇥ 展开目录":"⇤ 收起目录"}</button>
      <div class="seg nt-view-switch" id="nt-view-switch">
        <button type="button" data-view="pdf" ${hasPdf?"":"disabled"}>PDF</button>
        <button type="button" data-view="md">Markdown</button>
      </div>
      <div class="seg nt-view-switch nt-track-switch" id="nt-track-switch" aria-label="笔记内容视图">
        <button type="button" data-track="lecture" class="active">精编讲义</button>
        <button type="button" data-track="bricks">砖块精简</button>
        <button type="button" data-track="transcript">时间戳原文</button>
        <button type="button" id="nt-side-compare" class="nt-compare-toggle"
          aria-pressed="false" title="宽屏下左栏讲义、右栏时间戳原文并排对照">并排对照</button>
      </div>
      <button class="btn ghost small" id="nt-toggle-pin">${pinned?"取消置顶":"置顶"}</button>
      <button class="btn small" id="nt-fs-open">⛶ 全屏阅读</button>`;
    actions.querySelector("#nt-toggle-pin").onclick = async ()=>{
      try{
        await F.api("/api/notes/pin",{method:"POST",
          body:JSON.stringify({kind:"lecture", course:slug, stem})});
        await load(panel, slug);
        await openLecture(panel, slug, stem);
      }catch(err){ F.toast(err.message); }
    };
    actions.querySelectorAll("[data-view]").forEach(btn=>{
      btn.onclick = ()=>setLectureView(panel, slug, lecture, btn.dataset.view);
    });
    actions.querySelectorAll("[data-track]").forEach(btn=>{
      btn.onclick = ()=>{
        if(btn.disabled) return;
        currentLectureTrack = btn.dataset.track || "lecture";
        if(currentLectureTrack === "transcript") sideBySideCompare = false;
        actions.querySelectorAll("[data-track]").forEach(other=>
          other.classList.toggle("active", other.dataset.track === currentLectureTrack));
        const cmpBtn = actions.querySelector("#nt-side-compare");
        if(cmpBtn){
          cmpBtn.classList.toggle("active", sideBySideCompare);
          cmpBtn.setAttribute("aria-pressed", sideBySideCompare ? "true" : "false");
        }
        if(currentLectureView !== "md"){
          setLectureView(panel, slug, lecture, "md");
        }else{
          showMarkdown(panel, slug, lecture.stem);
        }
      };
    });
    const compareBtn = actions.querySelector("#nt-side-compare");
    if(compareBtn){
      compareBtn.onclick = ()=>{
        if(compareBtn.disabled) return;
        if(!canWideCompare()){
          F.toast("并排对照需要 ≥1280px 宽屏，当前视口保持单栏切换");
          return;
        }
        sideBySideCompare = !sideBySideCompare;
        if(sideBySideCompare && currentLectureTrack === "transcript"){
          currentLectureTrack = "lecture";
        }
        if(sideBySideCompare && !userPinnedList && !listCollapsed){
          listCollapsed = true;
          const split = panel.querySelector(".notes-split");
          if(split) split.classList.add("list-collapsed");
        }
        compareBtn.classList.toggle("active", sideBySideCompare);
        compareBtn.setAttribute("aria-pressed", sideBySideCompare ? "true" : "false");
        if(currentLectureView !== "md"){
          setLectureView(panel, slug, lecture, "md");
        }else{
          showMarkdown(panel, slug, lecture.stem);
        }
      };
    }
    const retBtn = actions.querySelector("#nt-jump-return");
    if(retBtn && jumpReturnTarget){
      const tabToReturn = jumpReturnTarget.tab;
      retBtn.onclick = ()=>{ F.switchTab(tabToReturn); };
    }
    actions.querySelector("#nt-fs-open").onclick = ()=>openFullscreenReader(
      panel, {kind:"lecture", course:slug, stem});
    bindReaderChrome(panel);
    if(pendingJumpTarget){
      setLectureView(panel, slug, lecture, "md");
    }else{
      setLectureView(panel, slug, lecture, hasPdf ? "pdf" : "md");
    }
  }

  function setLectureView(panel, slug, lecture, view){
    if(view === "pdf" && !lecture.pdf) view = "md";
    currentLectureView = view;
    const actions = panel.querySelector("#nt-reader-actions");
    if(actions){
      actions.querySelectorAll("[data-view]").forEach(btn=>
        btn.classList.toggle("active", btn.dataset.view === view));
      const trackBar = actions.querySelector("#nt-track-switch");
      if(trackBar){
        const showTracks = view === "md";
        trackBar.style.display = showTracks ? "" : "none";
        trackBar.setAttribute("aria-hidden", showTracks ? "false" : "true");
      }
      actions.querySelectorAll("[data-track]").forEach(btn=>
        btn.classList.toggle("active", view === "md" && btn.dataset.track === currentLectureTrack));
    }
    if(view === "pdf") showPdf(panel, lecture);
    else showMarkdown(panel, slug, lecture.stem);
  }

  function bindReaderChrome(panel){
    panel.querySelectorAll("#nt-toggle-list").forEach(btn=>{
      btn.onclick = ()=>{
        listCollapsed = !listCollapsed;
        userPinnedList = !listCollapsed;
        const split = panel.querySelector(".notes-split");
        if(split) split.classList.toggle("list-collapsed", listCollapsed);
        panel.querySelectorAll("#nt-toggle-list").forEach(other=>{
          other.textContent = listCollapsed ? "⇥ 展开目录" : "⇤ 收起目录";
        });
      };
    });
  }

  const LECTURE_PAYLOADS = {};
  const LECTURE_TRANSCRIPTS = {};
  let BOARD_BRICKS_CACHE = null;
  async function loadLecturePayload(slug, stem, options){
    const key = slug + "|" + stem;
    if(!(options && options.refresh) && LECTURE_PAYLOADS[key]) return LECTURE_PAYLOADS[key];
    const data = await F.api(
      `/api/lecture?course=${encodeURIComponent(slug)}&stem=${encodeURIComponent(stem)}`);
    const payload = {
      markdown: String(data.markdown || ""),
      media: data.media && typeof data.media === "object" ? data.media : null,
      sections: Array.isArray(data.sections) ? data.sections : [],
      has_transcript: Boolean(data.has_transcript),
      transcript_bytes: Number(data.transcript_bytes || 0),
      bricks: Array.isArray(data.bricks) ? data.bricks : [],
      duration_sec: data.duration_sec == null ? null : Number(data.duration_sec),
      media_path: String(data.media_path || ""),
      title: String(data.title || ""),
      date: String(data.date || ""),
      course: String(data.course || slug),
      stem: stem,
    };
    LECTURE_PAYLOADS[key] = payload;
    return payload;
  }
  async function loadLectureTranscript(slug, stem){
    const key = slug + "|" + stem;
    if(LECTURE_TRANSCRIPTS[key]) return LECTURE_TRANSCRIPTS[key];
    const data = await F.api(
      `/api/lecture/transcript?course=${encodeURIComponent(slug)}&stem=${encodeURIComponent(stem)}`);
    const text = String((data && data.markdown) || "");
    LECTURE_TRANSCRIPTS[key] = text;
    return text;
  }
  async function loadLectureBricks(slug, stem, payload){
    if(payload && Array.isArray(payload.bricks) && payload.bricks.length){
      return payload.bricks;
    }
    if(BOARD_BRICKS_CACHE === null){
      try{
        const board = await F.api("/api/board");
        BOARD_BRICKS_CACHE = Array.isArray(board && board.bricks) ? board.bricks : [];
      }catch(err){
        BOARD_BRICKS_CACHE = [];
      }
    }
    return BOARD_BRICKS_CACHE.filter(row=>
      row && row.course === slug && row.lecture_stem === stem);
  }
  function buildBricksDigestMarkdown(bricks){
    const picked = (bricks || []).filter(brick=>
      brick && BRICK_DIGEST_KINDS.indexOf(String(brick.kind || "").toLowerCase()) >= 0);
    if(!picked.length) return "";
    return picked.map(brick=>{
      const kind = String(brick.kind || "").toLowerCase();
      const label = BRICK_DIGEST_LABELS[kind] || brick.kind_label || kind;
      const vref = (brick.video_ref && typeof brick.video_ref === "object")
        ? brick.video_ref : {};
      const start = vref.start_sec != null && vref.start_sec !== ""
        ? Number(vref.start_sec) : null;
      const clock = start != null && isFinite(start) ? ` [${fmtClock(start)}]` : "";
      const sec = brick.section ? `> 所属章节：${brick.section}\n\n` : "";
      const body = String(brick.body_md || "").trim() || "（暂无正文）";
      return `## [${label}] ${brick.title || brick.brick_id || "知识砖"}${clock}\n\n${sec}${body}`;
    }).join("\n\n---\n\n");
  }
  function digestBricksList(bricks){
    return (bricks || []).filter(brick=>
      brick && BRICK_DIGEST_KINDS.indexOf(String(brick.kind || "").toLowerCase()) >= 0);
  }
  const ASR_UNCERTAIN_RE = /(\[\s*\?\s*\]|\[(?:听不清|未识别|模糊|噪音|背景音|音乐|片段缺失|unclear|inaudible|music|crosstalk)\]|（\s*\?\s*）|（(?:听不清|未识别|模糊)）)/gi;
  function decorateAsrUncertainties(root){
    if(!root || typeof document === "undefined" || !document.createTreeWalker) return 0;
    const bodyBox = root.querySelector(".nt-md-body") || root;
    const walker = document.createTreeWalker(bodyBox, NodeFilter.SHOW_TEXT, null);
    const textNodes = [];
    while(walker.nextNode()) textNodes.push(walker.currentNode);
    let idx = 0;
    textNodes.forEach(node=>{
      const parent = node.parentNode;
      if(!parent || (parent.closest && parent.closest("pre, code, script, style, .katex, .nt-ts, .nt-asr-flag, .nt-asr-banner"))) return;
      const text = node.nodeValue || "";
      ASR_UNCERTAIN_RE.lastIndex = 0;
      if(!ASR_UNCERTAIN_RE.test(text)) return;
      ASR_UNCERTAIN_RE.lastIndex = 0;
      const frag = document.createDocumentFragment();
      let last = 0, match;
      while((match = ASR_UNCERTAIN_RE.exec(text))){
        if(match.index > last){
          frag.appendChild(document.createTextNode(text.slice(last, match.index)));
        }
        const pill = document.createElement("span");
        pill.className = "nt-asr-flag";
        pill.dataset.asrIdx = String(idx++);
        pill.tabIndex = 0;
        pill.title = "ASR 疑似漏听 / 低置信度片段";
        pill.textContent = match[0];
        frag.appendChild(pill);
        last = ASR_UNCERTAIN_RE.lastIndex;
      }
      if(last < text.length){
        frag.appendChild(document.createTextNode(text.slice(last)));
      }
      parent.replaceChild(frag, node);
    });
    if(idx > 0 && !root.querySelector(".nt-asr-banner")){
      const banner = document.createElement("div");
      banner.className = "nt-asr-banner";
      banner.innerHTML = `<span>检测到 <b>${idx}</b> 处疑似漏听/不确定片段，可点击跳看</span>
        <span class="nt-asr-actions">
          <button type="button" class="btn ghost small" data-asr-prev>上一处</button>
          <button type="button" class="btn ghost small" data-asr-next>下一处</button>
          <span class="meta" data-asr-pos>0/${idx}</span>
        </span>`;
      bodyBox.insertAdjacentElement("beforebegin", banner);
      const flags = Array.from(bodyBox.querySelectorAll(".nt-asr-flag"));
      const posEl = banner.querySelector("[data-asr-pos]");
      let cursor = -1;
      const focusFlag = nextIdx => {
        if(!flags.length) return;
        cursor = ((nextIdx % flags.length) + flags.length) % flags.length;
        flags.forEach((el, i)=>el.classList.toggle("nt-asr-current", i === cursor));
        if(posEl) posEl.textContent = `${cursor + 1}/${flags.length}`;
        try{ flags[cursor].scrollIntoView({block: "center", behavior: "smooth"}); }
        catch(e){ flags[cursor].scrollIntoView(); }
      };
      banner.querySelector("[data-asr-prev]").onclick = ()=>focusFlag(cursor <= 0 ? flags.length - 1 : cursor - 1);
      banner.querySelector("[data-asr-next]").onclick = ()=>focusFlag(cursor + 1);
      flags.forEach((el, i)=>{ el.onclick = ()=>focusFlag(i); });
    }
    return idx;
  }
  function decorateBricksBasket(root, digestBricks, context){
    if(!root || !Array.isArray(digestBricks) || !digestBricks.length) return;
    const renderBars = ()=>{
      const cardMod = window.FolioForgeItemCard;
      const basket = window.FolioForgeExamBasket;
      if(!cardMod || !basket) return;
      const bodyBox = root.querySelector(".nt-md-body");
      if(!bodyBox) return;
      const headings = Array.from(bodyBox.querySelectorAll("h2")).filter(h2 =>
        h2 === bodyBox.firstElementChild ||
        (h2.previousElementSibling && h2.previousElementSibling.tagName === "HR"));
      headings.forEach((h2, idx)=>{
        const brick = digestBricks[idx];
        if(!brick || h2.nextElementSibling && h2.nextElementSibling.classList.contains("nt-brick-bar")) return;
        const bar = document.createElement("div");
        bar.className = "nt-brick-bar";
        const item = {
          item_id: brick.brick_id,
          kind: brick.kind || "brick",
          course: (context && context.slug) || "",
          title: brick.title || brick.brick_id || "",
          source_stem: (context && context.stem) || brick.lecture_stem || "",
        };
        bar.innerHTML = cardMod.metaBadgesHtml(item) + " " +
          cardMod.basketToggleHtml(item, null, {basket, className: "btn small ghost"});
        h2.insertAdjacentElement("afterend", bar);
      });
      cardMod.bindBasketButtons(bodyBox, null, basket);
      cardMod.syncButtons(bodyBox, basket);
    };
    if(window.FolioForgeItemCard && window.FolioForgeExamBasket){
      renderBars();
    }else{
      ensureSharedBasket(renderBars);
    }
  }
  async function loadLectureMarkdown(slug, stem){
    const payload = await loadLecturePayload(slug, stem);
    return String(payload.markdown || "");
  }

  /* 文首采集元信息（主讲 / 时间 / 回放来源等）自动折叠为单行摘要。 */
  function splitLectureMarkdown(source){
    const lines = String(source || "").replace(/\r\n?/g, "\n").split("\n");
    const metaTokens = /录音|回放|转录|音视频|音频|视频|时长|源文件|录制|采集|来源|文件名|路径|主讲|教师|上课时间|关键词|讲义|教材|video|audio|media|source|path|file|duration|recording/i;
    let index = 0;
    while(index < lines.length && !lines[index].trim()) index += 1;
    if(lines[index] && lines[index].trim() === "---"){
      const end = lines.findIndex((line, pos)=>pos > index && line.trim() === "---");
      if(end > index){
        return {head: "", meta: lines.slice(index, end + 1).join("\n").trim(),
          body: lines.slice(end + 1).join("\n")};
      }
    }
    const head = [];
    while(index < lines.length && /^#{1,2}\s/.test(lines[index].trim()) &&
          head.length < 2){
      head.push(lines[index]);
      index += 1;
      while(index < lines.length && !lines[index].trim()){
        head.push(lines[index]);
        index += 1;
      }
    }
    const meta = [];
    let found = false;
    let cursor = index;
    while(cursor < lines.length && meta.length <= 24){
      const line = lines[cursor].trim();
      if(!line){
        let look = cursor;
        while(look < lines.length && !lines[look].trim()) look += 1;
        if(found && lines[look] && lines[look].trim() === "---"){
          meta.push(...lines.slice(cursor, look + 1));
          cursor = look + 1;
        }
        break;
      }
      if(line === "---"){
        if(found){ meta.push(lines[cursor]); cursor += 1; }
        break;
      }
      const looksMeta = /^[-*+]\s/.test(line) || /^>/.test(line) ||
        /^\*\*[^*]+\*\*\s*[：:]/.test(line);
      if(!looksMeta) break;
      if(metaTokens.test(line)) found = true;
      meta.push(lines[cursor]);
      cursor += 1;
    }
    if(!found) return {head: "", meta: "", body: source};
    return {head: head.join("\n").trim(), meta: meta.join("\n").trim(),
      body: lines.slice(cursor).join("\n")};
  }

  /* ---------- 音视频-笔记联动：时间戳、大纲、划词工具条 ---------- */
  const TIME_PATTERN = "(\\d{1,2}):([0-5]\\d)(?::([0-5]\\d))?";
  const TIME_RANGE_SOURCE = TIME_PATTERN + "\\s*[-–—~至]\\s*" + TIME_PATTERN;
  function parseClockSeconds(value){
    const text = String(value == null ? "" : value).trim();
    if(!text) return null;
    if(/^\d+(?:\.\d+)?$/.test(text)) return Math.max(0, Number(text));
    if(RT && typeof RT.parseClockSeconds === "function") return RT.parseClockSeconds(text);
    const parts = text.split(":");
    if(parts.length < 2 || parts.length > 3) return null;
    const nums = parts.map(part=>Number(part));
    if(nums.some(num=>!isFinite(num) || num < 0)) return null;
    if(nums.length === 2) return nums[0] * 60 + nums[1];
    return nums[0] * 3600 + nums[1] * 60 + nums[2];
  }
  function fmtClock(seconds){
    if(seconds == null || !isFinite(Number(seconds))) return "";
    const total = Math.max(0, Math.round(Number(seconds)));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const mm = String(m).padStart(2, "0");
    const ss = String(s).padStart(2, "0");
    return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  }
  function parseTimeRange(text){
    const body = String(text || "");
    const range = new RegExp(TIME_RANGE_SOURCE).exec(body);
    if(range){
      const start = parseClockSeconds(
        `${range[1]}:${range[2]}${range[3] ? ":" + range[3] : ""}`);
      const end = parseClockSeconds(
        `${range[4]}:${range[5]}${range[6] ? ":" + range[6] : ""}`);
      return {start, end: end != null && start != null && end >= start ? end : null};
    }
    const single = new RegExp(TIME_PATTERN).exec(body);
    if(single) return {start: parseClockSeconds(single[0]), end: null};
    return {start: null, end: null};
  }
  function stripTimeMarkers(text){
    let body = String(text || "");
    body = body.replace(new RegExp(TIME_RANGE_SOURCE, "g"), " ");
    body = body.replace(new RegExp(TIME_PATTERN, "g"), " ");
    body = body.replace(/[\[\(（【]\s*[-–—~至]?\s*[\]\)）】]/g, " ");
    return body.replace(/\s{2,}/g, " ")
      .replace(/^[\s\-–—|·:：]+|[\s\-–—|·:：]+$/g, "").trim();
  }
  function extractMediaRef(meta, markdown){
    const text = String(meta || "") + "\n" + String(markdown || "");
    const match = /[\w\u4e00-\u9fff.\-（）()\[\] ]+\.(?:mp4|webm|mkv|mov|m4v|mp3|wav|m4a|ogg|flac|aac)\b/i.exec(text);
    if(!match) return null;
    const name = match[0].trim().split(/[\\/]/).pop();
    if(!name) return null;
    const suffix = (name.split(".").pop() || "").toLowerCase();
    const kind = ["mp4", "webm", "mkv", "mov", "m4v"].indexOf(suffix) >= 0
      ? "video" : "audio";
    return {name, kind};
  }
  function buildSectionsFromMarkdown(markdown){
    const sections = [];
    const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
    let inFence = false;
    lines.forEach(line=>{
      const trimmed = line.trim();
      if(trimmed.startsWith("```")){ inFence = !inFence; return; }
      if(inFence) return;
      const heading = /^(#{2,4})\s+(.+?)\s*#*\s*$/.exec(trimmed);
      if(!heading) return;
      const raw = heading[2].trim();
      const range = parseTimeRange(raw);
      const clean = stripTimeMarkers(raw) || raw;
      sections.push({index: sections.length, level: heading[1].length,
        title: clean, raw_title: raw, start_sec: range.start, end_sec: range.end});
    });
    sections.forEach((section, index)=>{
      if(section.start_sec != null && section.end_sec == null){
        for(let i = index + 1; i < sections.length; i++){
          if(sections[i].start_sec != null && sections[i].start_sec > section.start_sec){
            section.end_sec = sections[i].start_sec;
            break;
          }
        }
      }
    });
    return sections;
  }
  function normalizeSections(payload, markdown){
    const source = payload && Array.isArray(payload.sections) && payload.sections.length
      ? payload.sections : buildSectionsFromMarkdown(markdown);
    return source.map((section, index)=>{
      const start = section.start_sec == null || section.start_sec === ""
        ? null : Number(section.start_sec);
      const end = section.end_sec == null || section.end_sec === ""
        ? null : Number(section.end_sec);
      return {
        index: index,
        level: Number(section.level || 2),
        title: String(section.title || section.raw_title || ("小节 " + (index + 1))),
        raw_title: String(section.raw_title || section.title || ""),
        start_sec: isFinite(start) ? start : null,
        end_sec: isFinite(end) ? end : null,
        time_label: section.time_label || fmtClock(start),
      };
    });
  }
  function mediaInfoFor(payload, parts, source){
    if(payload && payload.media && typeof payload.media === "object"){
      const media = payload.media;
      return {
        kind: media.kind === "audio" ? "audio" : "video",
        name: String(media.name || ""),
        url: String(media.url || ""),
        available: Boolean(media.available && media.url),
        duration: payload.duration_sec != null ? Number(payload.duration_sec)
          : (media.duration_sec != null ? Number(media.duration_sec) : null),
        media_path: String(payload.media_path || media.media_path || ""),
      };
    }
    const fallback = extractMediaRef(parts.meta, source);
    if(!fallback) return null;
    return {kind: fallback.kind, name: fallback.name, url: "",
      available: false, duration: null, media_path: ""};
  }
  let selToolbarEl = null;
  let selSelection = null;
  function hideSelectionToolbar(clear){
    if(selToolbarEl) selToolbarEl.classList.remove("show");
    if(clear) selSelection = null;
  }
  function ensureSelectionToolbar(){
    if(selToolbarEl && document.body.contains(selToolbarEl)) return selToolbarEl;
    selToolbarEl = document.createElement("div");
    selToolbarEl.id = "nt-sel-toolbar";
    selToolbarEl.setAttribute("role", "toolbar");
    selToolbarEl.setAttribute("aria-label", "划词操作");
    selToolbarEl.innerHTML = `
      <span class="nt-sel-meta" data-sel-meta></span>
      <button type="button" data-sel-action="ask">带上下文追问</button>
      <button type="button" data-sel-action="card">一键制卡</button>
      <button type="button" data-sel-action="queue">加入复习队列</button>`;
    document.body.appendChild(selToolbarEl);
    selToolbarEl.addEventListener("mousedown", ev=>ev.preventDefault());
    selToolbarEl.addEventListener("click", ev=>{
      const btn = ev.target.closest("[data-sel-action]");
      if(!btn || !selSelection) return;
      const action = btn.dataset.selAction;
      const current = selSelection;
      if(action === "ask") askSelection(current);
      else createBrickFromSelection(current, action === "queue");
      hideSelectionToolbar(true);
    });
    return selToolbarEl;
  }
  function askSelection(sel){
    const clock = sel.start_sec != null ? fmtClock(sel.start_sec) : "";
    const quote = sel.text.replace(/\n/g, "\n> ");
    const prompt = [
      `请结合这段讲义片段帮我讲解/追问（《${sel.title || "讲义"}》${clock ? " 约 " + clock : ""}${sel.section ? " · " + sel.section : ""}）：`,
      "",
      `> ${quote}`,
      "",
      "请先概括核心意思，再补充易错点和推导思路。",
    ].join("\n");
    if(F.askAssistant){
      F.askAssistant(prompt);
      F.toast("已把选中段落与时间点填入 AI 助手");
    }else{
      F.toast("AI 助手不可用，请手动打开助手面板");
    }
  }
  async function createBrickFromSelection(sel, queue){
    if(!sel || !sel.text) return;
    if(!F.hasTab || !F.hasTab("board")){
      F.toast("请先在插件中心启用 Study Pack 后再制卡");
      return;
    }
    const flat = sel.text.replace(/\s+/g, " ").trim();
    const title = flat.slice(0, 40) + (flat.length > 40 ? "…" : "");
    try{
      const data = await F.api("/api/notes/make-brick", {
        method: "POST",
        body: JSON.stringify({
          course: sel.slug, stem: sel.stem, text: sel.text, title: title,
          section: sel.section || "随手制卡",
          start_sec: sel.start_sec, end_sec: sel.end_sec,
          media_name: (sel.media && sel.media.name) || "",
          media_path: (sel.media && sel.media.media_path) || "",
          queue: Boolean(queue),
        }),
      });
      F.toast(data.message || (queue ? "已制卡并加入复习队列" : "已制卡"));
      if(F.refreshOverview){ try{ F.refreshOverview(); }catch(e){} }
    }catch(err){ F.toast(err.message); }
  }
  function sectionAtNode(container, sections, node){
    const headings = Array.from(
      container.querySelectorAll(".nt-md-body h2[data-sec-index], .nt-md-body h3[data-sec-index], .nt-md-body h4[data-sec-index]"));
    let active = -1;
    headings.forEach(heading=>{
      if(heading.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING){
        const idx = Number(heading.dataset.secIndex);
        if(isFinite(idx)) active = Math.max(active, idx);
      }
    });
    return active >= 0 ? sections[active] || null : null;
  }
  function bindSelectionTools(container, context){
    hideSelectionToolbar(true);
    container._ntSelHandler = ()=>{
      const selection = window.getSelection ? window.getSelection() : null;
      if(!selection || selection.isCollapsed || !selection.rangeCount){
        hideSelectionToolbar(false);
        return;
      }
      const range = selection.getRangeAt(0);
      const bodyBox = container.querySelector(".nt-md-body") || container;
      if(!bodyBox.contains(range.commonAncestorContainer)){
        hideSelectionToolbar(false);
        return;
      }
      const text = String(selection.toString() || "").trim();
      if(!text){
        hideSelectionToolbar(false);
        return;
      }
      const sections = context.sections || [];
      const section = sectionAtNode(container, sections, range.startContainer);
      let startSec = section && section.start_sec != null ? section.start_sec : null;
      if(startSec == null){
        bodyBox.querySelectorAll(".nt-ts").forEach(badge=>{
          if(badge.compareDocumentPosition(range.startContainer) &
             Node.DOCUMENT_POSITION_FOLLOWING){
            const value = Number(badge.dataset.ts);
            if(isFinite(value)) startSec = value;
          }
        });
      }
      const rects = range.getClientRects();
      const rect = rects && rects.length ? rects[rects.length - 1]
        : range.getBoundingClientRect();
      selSelection = {
        text: text.slice(0, 2000), container: container, context: context,
        start_sec: startSec,
        end_sec: section && section.end_sec != null ? section.end_sec : null,
        section: section ? section.title : "",
        title: context.title || "", slug: context.slug || "",
        stem: context.stem || "", media: context.media || null,
      };
      const bar = ensureSelectionToolbar();
      const meta = bar.querySelector("[data-sel-meta]");
      if(meta){
        meta.textContent = (context.title || "讲义") +
          (startSec != null ? " · " + fmtClock(startSec) : "");
      }
      bar.classList.add("show");
      const barWidth = bar.offsetWidth || 300;
      const left = Math.min(Math.max(8, rect.left + rect.width / 2 - barWidth / 2),
        Math.max(8, window.innerWidth - barWidth - 8));
      bar.style.left = left + "px";
      bar.style.top = Math.max(8, rect.top - 44) + "px";
    };
    container.addEventListener("mouseup", ()=>setTimeout(container._ntSelHandler, 10));
    container.addEventListener("keyup", ()=>setTimeout(container._ntSelHandler, 10));
  }
  function decorateLectureBody(container, sections, options){
    const bodyBox = container.querySelector(".nt-md-body");
    if(!bodyBox) return;
    const bareTs = Boolean(options && options.bareTimestamps);
    const headingNodes = Array.from(bodyBox.querySelectorAll("h2, h3, h4"));
    sections.forEach((sec, idx)=>{
      const node = headingNodes[idx];
      if(!node) return;
      node.id = "nt-sec-" + idx;
      node.dataset.secIndex = String(idx);
      node.innerHTML = "";
      const label = document.createElement("span");
      label.textContent = sec.title;
      node.appendChild(label);
      if(sec.start_sec != null){
        node.appendChild(document.createTextNode(" "));
        const badge = document.createElement("button");
        badge.type = "button";
        badge.className = "nt-ts";
        badge.dataset.ts = String(sec.start_sec);
        if(sec.end_sec != null) badge.dataset.tsEnd = String(sec.end_sec);
        badge.textContent = fmtClock(sec.start_sec) +
          (sec.end_sec != null ? "–" + fmtClock(sec.end_sec) : "");
        node.appendChild(badge);
      }
    });
    if(RT && typeof RT.decorateTimestamps === "function"){
      RT.decorateTimestamps(bodyBox, options);
    }
  }
  function annotateAnchorSeconds(root){
    if(!root) return;
    root.querySelectorAll(".nt-ts").forEach(btn=>{
      const sec = Number(btn.dataset.ts);
      if(!isFinite(sec)) return;
      const block = btn.closest("p, li, blockquote, h2, h3, h4, div.nt-ts-line") || btn.parentElement;
      if(block && !block.dataset.anchorSec){
        block.dataset.anchorSec = String(sec);
      }
    });
  }
  function highlightMatchingAnchor(container, targetSec, originCol){
    if(!container) return;
    const sec = Number(targetSec);
    if(!isFinite(sec)) return;
    container.querySelectorAll(".nt-anchor-active").forEach(el=>el.classList.remove("nt-anchor-active"));
    [".nt-note-col", ".nt-transcript-col"].forEach(sel=>{
      const pane = container.querySelector(sel);
      if(!pane) return;
      const blocks = Array.from(pane.querySelectorAll("[data-anchor-sec]"));
      if(!blocks.length) return;
      let best = null, bestDiff = Infinity;
      blocks.forEach(b=>{
        const v = Number(b.dataset.anchorSec);
        if(!isFinite(v)) return;
        const diff = v <= sec + 2 ? (sec + 2 - v) : (Math.abs(v - sec) + 5);
        if(diff < bestDiff){ bestDiff = diff; best = b; }
      });
      if(best){
        best.classList.add("nt-anchor-active");
        if(originCol && pane !== originCol){
          try{ best.scrollIntoView({block: "nearest", behavior: "smooth"}); }
          catch(e){ best.scrollIntoView(); }
        }
      }
    });
  }
  function bindMediaAndToc(container, sections, media, context){
    const player = container.querySelector(".nt-media-player");
    const tocItems = Array.from(container.querySelectorAll(".nt-toc-item"));
    const headingNodes = Array.from(
      container.querySelectorAll(".nt-md-body h2[data-sec-index], .nt-md-body h3[data-sec-index], .nt-md-body h4[data-sec-index]"));
    const setActive = idx=>{
      tocItems.forEach((item, i)=>item.classList.toggle("active", i === idx));
      headingNodes.forEach(node=>{
        node.classList.toggle("nt-sec-active",
          node.dataset.secIndex !== "" && Number(node.dataset.secIndex) === idx);
      });
    };
    const seekTo = (seconds, options)=>{
      const target = Number(seconds);
      if(!isFinite(target)) return;
      options = options || {};
      if(player){
        try{
          player.currentTime = Math.max(0, target);
          const promise = player.play();
          if(promise && typeof promise.catch === "function") promise.catch(()=>{});
        }catch(err){ /* 自动播放受限时停在目标秒数 */ }
        const panel = container.querySelector("#nt-media-panel");
        if(panel) panel.open = true;
      }
      let activeIdx = options.tocIndex != null ? Number(options.tocIndex) : -1;
      if(activeIdx < 0){
        sections.forEach((sec, i)=>{
          if(sec.start_sec != null && sec.start_sec <= target + 0.01) activeIdx = i;
        });
      }
      setActive(activeIdx);
      highlightMatchingAnchor(container, target, options.originCol || null);
      const heading = activeIdx >= 0 ? headingNodes.find(
        node=>Number(node.dataset.secIndex) === activeIdx) : null;
      if(heading && options.scrollHeading){
        try{ heading.scrollIntoView({block:"center", behavior:"smooth"}); }
        catch(e){ heading.scrollIntoView(); }
      }
    };
    container.addEventListener("click", event=>{
      if(!event.target.closest) return;
      const badge = event.target.closest(".nt-ts");
      if(badge && container.contains(badge)){
        event.preventDefault();
        const secNode = badge.closest("[data-sec-index]");
        const tocIndex = secNode ? Number(secNode.dataset.secIndex) : null;
        const originCol = badge.closest(".nt-note-col, .nt-transcript-col");
        seekTo(badge.dataset.ts, {tocIndex: tocIndex, originCol: originCol});
        return;
      }
      const tocBtn = event.target.closest(".nt-toc-item");
      if(tocBtn && container.contains(tocBtn)){
        event.preventDefault();
        const idx = Number(tocBtn.dataset.tocIndex);
        const sec = sections[idx];
        if(sec && sec.start_sec != null){
          seekTo(sec.start_sec, {tocIndex: idx});
        }else{
          setActive(idx);
        }
        const heading = headingNodes.find(
          node=>Number(node.dataset.secIndex) === idx);
        if(heading){
          try{ heading.scrollIntoView({block:"center", behavior:"smooth"}); }
          catch(e){ heading.scrollIntoView(); }
        }
      }
    });
    if(player){
      const follow = ()=>{
        const current = Number(player.currentTime || 0);
        let activeIdx = -1;
        sections.forEach((sec, i)=>{
          if(sec.start_sec == null) return;
          const end = sec.end_sec == null ? Infinity : sec.end_sec;
          if(current + 0.05 >= sec.start_sec && current < end){
            activeIdx = i;
          }else if(current >= sec.start_sec){
            activeIdx = Math.max(activeIdx, i);
          }
        });
        if(activeIdx >= 0) setActive(activeIdx);
      };
      player.addEventListener("timeupdate", follow);
      player.addEventListener("seeked", follow);
    }
    bindSelectionTools(container, context);
  }
  function renderLectureMarkdown(container, source, payload){
    hideSelectionToolbar(true);
    const parts = splitLectureMarkdown(source);
    const sections = normalizeSections(payload, parts.body);
    const media = mediaInfoFor(payload, parts, source);
    const hasMedia = Boolean(media);
    const hasToc = sections.length > 0;
    const compareMd = payload && typeof payload.compareTranscriptMd === "string"
      ? payload.compareTranscriptMd : null;
    const hasCompare = Boolean(compareMd !== null && canWideCompare());
    const context = {
      slug: (payload && payload.slug) || (currentLecture ? currentLecture.course.slug : ""),
      stem: (payload && payload.stem) || (currentLecture ? currentLecture.lecture.stem : ""),
      title: (payload && payload.title) || (currentLecture ? currentLecture.lecture.title : ""),
      media: media, sections: sections,
    };
    context.title = context.title || "讲义";
    const pieces = [];
    if(hasToc){
      pieces.push(`<aside class="nt-toc-col" id="nt-toc">
        <div class="nt-toc-title"><span>章节大纲</span><span class="meta">${sections.length} 节</span></div>
        <div class="nt-toc-list">${sections.map((sec, idx)=>`
          <button type="button" class="nt-toc-item" data-toc-index="${idx}"
            data-start="${sec.start_sec == null ? "" : sec.start_sec}">
            <span class="nt-toc-time">${esc(sec.time_label || "·")}</span>
            <span class="nt-toc-label" title="${esc(sec.title)}">${esc(sec.title)}</span>
          </button>`).join("")}</div>
      </aside>`);
    }
    if(hasMedia){
      const srcTag = media.kind === "audio" ? "audio" : "video";
      pieces.push(`<section class="nt-media-col" id="nt-media-col">
        <details class="nt-media-panel" id="nt-media-panel" open>
          <summary><span>${media.available ? "内嵌播放器" : "回放来源"}</span>
            <span class="meta" style="font-weight:500">${esc(media.name || "")}${
              media.duration != null && isFinite(media.duration)
                ? " · " + esc(fmtClock(media.duration)) : ""}</span></summary>
          ${media.available ? `<${srcTag} class="nt-media-player" id="nt-media-player"
            controls preload="metadata" playsinline src="${esc(media.url)}"></${srcTag}>` : ""}
          ${media.available && media.url ? `<div class="nt-media-actions">
            <a class="btn ghost small" href="${esc(media.url)}" target="_blank"
              rel="noreferrer">新窗口打开</a></div>` : ""}
          <div class="nt-media-fallback">${media.available
            ? "点击正文中的时间戳徽章或章节大纲可跳转播放；播放时大纲与当前小节会跟随高亮。"
            : `未找到本地音视频文件「${esc(media.name || "回放来源")}」；将其放入对应资料或来源目录后即可内嵌播放，时间戳仍可定位大纲。`}</div>
        </details>
      </section>`);
    }
    const notePieces = [];
    if(hasCompare){
      notePieces.push(`<div class="nt-pane-hd"><span>${payload && payload.digestBricks ? "砖块精简" : "精编讲义"}</span><span class="meta">左栏讲义 · 点击时间戳联动对照</span></div>`);
    }
    if(parts.head){
      notePieces.push(`<div class="md nt-md-head">${RT.mdToHtml(parts.head)}</div>`);
    }
    if(parts.meta){
      const count = parts.meta.split("\n").filter(line=>{
        const text = line.trim();
        return text && text !== "---";
      }).length;
      notePieces.push(`<details class="nt-md-meta"><summary>
        <span class="nt-md-meta-tag">采集信息</span>
        <span>主讲 / 时间 / 回放来源等 ${count} 行</span>
        <span class="meta">点击展开</span></summary>
        <div class="nt-md-meta-body md">${RT.mdToHtml(parts.meta)}</div>
      </details>`);
    }
    notePieces.push(`<div class="md nt-md-body">${RT.mdToHtml(parts.body || source)}</div>`);
    pieces.push(`<div class="nt-note-col">${notePieces.join("")}</div>`);
    if(hasCompare){
      const tParts = splitLectureMarkdown(compareMd);
      const tBody = tParts.body || compareMd || "> 暂无原文稿。";
      pieces.push(`<div class="nt-transcript-col" id="nt-transcript-col">
        <div class="nt-pane-hd"><span>时间戳原文（只读）</span><span class="meta">右栏原文稿 · 自动标疑高亮点</span></div>
        <div class="md nt-md-body">${RT.mdToHtml(tBody)}</div>
      </div>`);
    }
    const gridClass = "nt-reader-grid" + (hasMedia ? " has-media" : "") +
      (hasToc ? " has-toc" : "") + (hasCompare ? " has-compare" : "");
    container.innerHTML = `<div class="${gridClass}">${pieces.join("")}</div>`;
    const noteCol = container.querySelector(".nt-note-col");
    decorateLectureBody(noteCol || container, sections,
      {bareTimestamps: Boolean(payload && payload.bareTimestamps)});
    if(payload && payload.asrHighlight){
      decorateAsrUncertainties(noteCol || container);
    }
    if(payload && Array.isArray(payload.digestBricks) && payload.digestBricks.length){
      decorateBricksBasket(noteCol || container, payload.digestBricks, context);
    }
    if(hasCompare){
      const trCol = container.querySelector("#nt-transcript-col");
      if(trCol){
        decorateLectureBody(trCol, [], {bareTimestamps: true});
        decorateAsrUncertainties(trCol);
        annotateAnchorSeconds(trCol);
      }
      annotateAnchorSeconds(noteCol);
    }
    bindMediaAndToc(container, sections, media, context);
    RT.renderMath(container);
  }

  function syncTrackButtons(panel, payload){
    const bar = panel.querySelector("#nt-track-switch");
    if(!bar) return;
    const hasTr = payload ? Boolean(payload.has_transcript) : true;
    if(payload && !hasTr) sideBySideCompare = false;
    bar.querySelectorAll("[data-track]").forEach(btn=>{
      btn.classList.toggle("active", btn.dataset.track === currentLectureTrack);
      if(btn.dataset.track === "transcript" && payload){
        btn.disabled = !hasTr;
        btn.title = hasTr ? "" : "暂无原文稿";
      }
    });
    const cmpBtn = bar.querySelector("#nt-side-compare");
    if(cmpBtn){
      cmpBtn.disabled = !hasTr;
      cmpBtn.title = hasTr ? "宽屏下左栏讲义、右栏时间戳原文并排对照" : "暂无原文稿";
      cmpBtn.classList.toggle("active", Boolean(sideBySideCompare && hasTr && currentLectureTrack !== "transcript"));
      cmpBtn.setAttribute("aria-pressed", cmpBtn.classList.contains("active") ? "true" : "false");
    }
  }

  async function showMarkdown(panel, slug, stem){
    const body = panel.querySelector("#nt-reader-body");
    body.innerHTML = `<div class="empty">加载笔记…</div>`;
    try{
      const payload = await loadLecturePayload(slug, stem);
      if(currentLectureView !== "md" || !currentLecture ||
         currentLecture.lecture.stem !== stem) return;
      syncTrackButtons(panel, payload);
      const lecture = currentLecture.lecture || {};
      const baseCtx = Object.assign({}, payload, {
        slug: slug, stem: stem, title: lecture.title || payload.title,
      });
      const wantCompare = Boolean(sideBySideCompare && payload.has_transcript &&
        canWideCompare() && currentLectureTrack !== "transcript");
      let compareTranscriptMd = null;
      if(wantCompare){
        try{
          compareTranscriptMd = await loadLectureTranscript(slug, stem);
        }catch(err){
          compareTranscriptMd = "> 原文稿加载失败：" + (err && err.message ? err.message : "");
        }
        if(currentLectureView !== "md" || !currentLecture ||
           currentLecture.lecture.stem !== stem) return;
      }
      if(currentLectureTrack === "bricks"){
        const bricks = await loadLectureBricks(slug, stem, payload);
        if(currentLectureView !== "md" || !currentLecture ||
           currentLecture.lecture.stem !== stem ||
           currentLectureTrack !== "bricks") return;
        const digestBricks = digestBricksList(bricks);
        const digestMd = buildBricksDigestMarkdown(digestBricks);
        if(!digestMd){
          renderLectureMarkdown(body,
            "> 本讲暂无可聚类的定义 / 定理 / 方法 / 例题砖块。",
            Object.assign({}, baseCtx, {sections: [], compareTranscriptMd}));
          return;
        }
        renderLectureMarkdown(body, digestMd,
          Object.assign({}, baseCtx, {sections: null, digestBricks, compareTranscriptMd}));
        return;
      }
      if(currentLectureTrack === "transcript"){
        if(!payload.has_transcript){
          renderLectureMarkdown(body, "> 暂无原文稿。",
            Object.assign({}, baseCtx, {sections: []}));
          return;
        }
        body.innerHTML = `<div class="empty">加载时间戳原文…</div>`;
        try{
          const transcriptMd = await loadLectureTranscript(slug, stem);
          if(currentLectureView !== "md" || !currentLecture ||
             currentLecture.lecture.stem !== stem ||
             currentLectureTrack !== "transcript") return;
          if(!transcriptMd.trim()){
            renderLectureMarkdown(body, "> 暂无原文稿。",
              Object.assign({}, baseCtx, {sections: []}));
            return;
          }
          renderLectureMarkdown(body, transcriptMd,
            Object.assign({}, baseCtx, {sections: null, bareTimestamps: true, asrHighlight: true}));
        }catch(err){
          body.innerHTML = `<div class="empty">${esc(err.message || "暂无原文稿")}</div>`;
        }
        return;
      }
      renderLectureMarkdown(body, payload.markdown,
        Object.assign({}, baseCtx, {compareTranscriptMd}));
      if(pendingJumpTarget){
        const jumpSpec = pendingJumpTarget;
        pendingJumpTarget = null;
        applyJumpHighlight(body, payload, jumpSpec);
      }
    }catch(err){ body.innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
  }

  function applyJumpHighlight(container, payload, spec){
    if(!container || !spec || !spec.brickId) return;
    const bodyBox = container.querySelector(".nt-note-col .nt-md-body") || container;
    const brick = ((payload && payload.bricks) || []).find(b=>b && b.brick_id === spec.brickId);
    const needles = brick
      ? [brick.title, brick.section, spec.brickId].filter(Boolean).map(s=>String(s).trim().toLowerCase())
      : [spec.brickId.toLowerCase()];
    let target = bodyBox.querySelector(`[data-basket-id="${CSS.escape(spec.brickId)}"]`);
    if(!target){
      const headings = Array.from(bodyBox.querySelectorAll("h2, h3, h4, p, li"));
      target = headings.find(el=>{
        const txt = String(el.textContent || "").toLowerCase();
        return needles.some(n=>n && txt.includes(n));
      }) || bodyBox.querySelector("h2, h3") || bodyBox.firstElementChild;
    }
    if(target){
      target.classList.add("nt-jump-highlight");
      try{ target.scrollIntoView({block: "center", behavior: "smooth"}); }
      catch(e){ target.scrollIntoView(); }
      setTimeout(()=>{ if(target.isConnected) target.classList.remove("nt-jump-highlight"); }, 3500);
    }
  }

  function showPdf(panel, lecture){
    const body = panel.querySelector("#nt-reader-body");
    if(!lecture.pdf){ body.innerHTML = `<div class="empty">该讲次没有 compiled PDF。</div>`; return; }
    currentLectureView = "pdf";
    body.innerHTML = `<iframe class="pdf-frame nt-pdf" src="${esc(lecture.pdf.url)}"
      title="${esc(lecture.pdf.name||"PDF")}"></iframe>`;
  }

  /* ---------------------------------------------------- 沉浸式全屏阅读 ---- */
  function openFullscreenReader(panel, state){
    closeFullscreenReader();
    fullscreenState = Object.assign({view: ""}, state);
    const overlay = document.createElement("div");
    overlay.className = "nt-fs";
    overlay.id = "nt-fs";
    overlay.innerHTML = `
      <div class="nt-fs-bar">
        <span class="nt-fs-title" id="nt-fs-title"></span>
        <button type="button" class="btn ghost small" id="nt-fs-prev">‹ 上一篇</button>
        <button type="button" class="btn ghost small" id="nt-fs-next">下一篇 ›</button>
        <div class="seg nt-fs-seg">
          <button type="button" data-fs-view="pdf">PDF</button>
          <button type="button" data-fs-view="md">Markdown</button>
        </div>
        <a class="btn small" id="nt-fs-tab" target="_blank" rel="noreferrer">新标签页</a>
        <button type="button" class="btn small" id="nt-fs-native">⛶ 浏览器全屏</button>
        <button type="button" class="btn small nt-fs-exit" id="nt-fs-exit">✕ 退出全屏 (Esc)</button>
      </div>
      <div class="nt-fs-body" id="nt-fs-body"></div>`;
    document.body.appendChild(overlay);
    document.body.classList.add("nt-fs-open");
    overlay.querySelector("#nt-fs-exit").onclick = ()=>closeFullscreenReader();
    overlay.querySelector("#nt-fs-native").onclick = toggleNativeFullscreen;
    overlay.querySelector("#nt-fs-prev").onclick = ()=>stepFullscreen(-1);
    overlay.querySelector("#nt-fs-next").onclick = ()=>stepFullscreen(1);
    overlay.querySelectorAll("[data-fs-view]").forEach(btn=>{
      btn.onclick = ()=>{
        fullscreenState.view = btn.dataset.fsView;
        renderFullscreen();
      };
    });
    renderFullscreen();
  }

  function fullscreenItems(){
    const course = courseOf(fullscreenState ? fullscreenState.course : "");
    if(!course) return [];
    if(fullscreenState.kind === "compendium"){
      return (course.compendiums || []).map(entry=>
        ({kind:"compendium", id:entry.id, title:entry.title}));
    }
    return (course.lectures || []).map(lecture=>
      ({kind:"lecture", stem:lecture.stem, title:lecture.title}));
  }

  function renderFullscreen(){
    const overlay = document.getElementById("nt-fs");
    if(!overlay || !fullscreenState) return;
    const course = courseOf(fullscreenState.course);
    if(!course){ closeFullscreenReader(); return; }
    let item;
    if(fullscreenState.kind === "compendium"){
      const entry = (course.compendiums || []).find(
        row=>row.id === fullscreenState.entryId);
      if(!entry){ closeFullscreenReader(); return; }
      item = {kind:"compendium", title:entry.title, pdfUrl:entry.pdf_url,
        hasPdf:Boolean(entry.pdf_url),
        sub:[entry.kind_label, entry.page_count ? entry.page_count + " 页" : ""]
          .filter(Boolean).join(" · ")};
    }else{
      const lecture = (course.lectures || []).find(
        row=>row.stem === fullscreenState.stem);
      if(!lecture){ closeFullscreenReader(); return; }
      item = {kind:"lecture", title:lecture.title,
        pdfUrl:lecture.pdf ? lecture.pdf.url : "",
        hasPdf:Boolean(lecture.pdf),
        sub:[lecture.date, lecture.kind_label,
          lecture.brick_count ? lecture.brick_count + " 砖" : ""]
          .filter(Boolean).join(" · ")};
    }
    if(!fullscreenState.view){
      fullscreenState.view = item.hasPdf ? "pdf" : "md";
    }
    if(fullscreenState.view === "pdf" && !item.hasPdf) fullscreenState.view = "md";
    if(fullscreenState.view === "md" && item.kind === "compendium"){
      fullscreenState.view = "pdf";
    }
    const title = overlay.querySelector("#nt-fs-title");
    title.textContent = item.title;
    title.title = item.title + (item.sub ? " · " + item.sub : "");
    overlay.querySelectorAll("[data-fs-view]").forEach(btn=>{
      const isPdf = btn.dataset.fsView === "pdf";
      btn.disabled = isPdf ? !item.hasPdf : item.kind === "compendium";
      btn.classList.toggle("active",
        fullscreenState.view === (isPdf ? "pdf" : "md"));
    });
    const body = overlay.querySelector("#nt-fs-body");
    if(fullscreenState.view === "pdf" && item.pdfUrl){
      body.innerHTML = `<iframe class="nt-fs-frame"
        src="${esc(item.pdfUrl)}#page=1&zoom=page-width"
        title="${esc(item.title)}"></iframe>`;
    }else if(fullscreenState.view === "md" && item.kind === "lecture"){
      const stem = fullscreenState.stem;
      body.innerHTML = `<div class="nt-fs-md">
        <div class="empty">加载 Markdown…</div></div>`;
      loadLecturePayload(fullscreenState.course, stem).then(payload=>{
        if(!fullscreenState || fullscreenState.kind !== "lecture" ||
           fullscreenState.stem !== stem ||
           !document.getElementById("nt-fs")) return;
        const box = body.querySelector(".nt-fs-md");
        if(box) renderLectureMarkdown(box, payload.markdown,
          Object.assign({}, payload, {slug: fullscreenState.course,
            stem: stem, title: payload.title || item.title}));
      }).catch(err=>{
        const box = body.querySelector(".nt-fs-md");
        if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
      });
    }else{
      body.innerHTML = `<div class="empty">该资料暂无可预览内容。</div>`;
    }
    const tab = overlay.querySelector("#nt-fs-tab");
    if(item.pdfUrl){
      tab.href = item.pdfUrl;
      tab.style.display = "";
    }else{
      tab.style.display = "none";
    }
    const items = fullscreenItems();
    const index = items.findIndex(row=> fullscreenState.kind === "compendium"
      ? row.id === fullscreenState.entryId
      : row.stem === fullscreenState.stem);
    overlay.querySelector("#nt-fs-prev").disabled = index <= 0;
    overlay.querySelector("#nt-fs-next").disabled =
      index < 0 || index >= items.length - 1;
  }

  function stepFullscreen(delta){
    if(!fullscreenState) return;
    const items = fullscreenItems();
    const index = items.findIndex(row=> fullscreenState.kind === "compendium"
      ? row.id === fullscreenState.entryId
      : row.stem === fullscreenState.stem);
    const next = items[index + delta];
    if(!next) return;
    if(fullscreenState.kind === "compendium") fullscreenState.entryId = next.id;
    else fullscreenState.stem = next.stem;
    fullscreenState.view = "";
    renderFullscreen();
  }

  function closeFullscreenReader(){
    const overlay = document.getElementById("nt-fs");
    if(overlay) overlay.remove();
    document.body.classList.remove("nt-fs-open");
    fullscreenState = null;
    if(document.fullscreenElement && document.exitFullscreen){
      document.exitFullscreen().catch(()=>{});
    }
  }

  async function toggleNativeFullscreen(){
    try{
      if(document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    }catch(err){
      F.toast("浏览器全屏不可用：" + err.message);
    }
  }

  async function runSearch(panel, query){
    const box = panel.querySelector("#nt-search-results");
    if(!query){ box.innerHTML = ""; return; }
    const scope = panel.querySelector("#nt-search-scope").value;
    box.innerHTML = `<div class="empty">检索中…</div>`;
    try{
      const data = await F.api(`/api/notes/search?q=${encodeURIComponent(query)}&course=${encodeURIComponent(scope)}`);
      const hits = data.hits || [];
      box.innerHTML = hits.length ? `
        <div class="nt-search-head">${badge("blue", hits.length+" 条命中")}</div>
        ${hits.map((hit, index)=>`
          <div class="nt-hit" data-hit="${index}">
            <div class="nt-hit-title">${esc(hit.title)}
              ${badge("slate", hit.course_name)}</div>
            <div class="meta">${esc(hit.date||"")} · ${esc(hit.stem)}</div>
            <div class="nt-snippet">${esc(hit.snippet||"")}</div>
          </div>`).join("")}`
        : `<div class="empty">没有匹配的讲次或正文片段。</div>`;
      box.querySelectorAll("[data-hit]").forEach(row=>{
        row.onclick = ()=>{
          const hit = hits[Number(row.dataset.hit)];
          if(hit.course !== current){
            current = hit.course;
            currentCompendium = "";
            renderCourses(panel); renderCompendiums(panel);
            renderPinned(panel); renderLectures(panel);
          }
          openLecture(panel, hit.course, hit.stem);
        };
      });
    }catch(err){
      box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  async function load(panel, keepCourse){
    const pendingTarget = typeof F.takeNotesTarget === "function"
      ? F.takeNotesTarget() : null;
    try{
      DATA = await F.api("/api/notes");
    }catch(err){
      panel.querySelector("#nt-courses").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
      return;
    }
    const courses = DATA.courses || [];
    const targetCourse = pendingTarget && pendingTarget.course
      && courses.some(row=>row.slug === pendingTarget.course)
      ? pendingTarget.course : "";
    if(!courses.length){ current = ""; }
    else if(targetCourse) current = targetCourse;
    else if(keepCourse && courses.some(row=>row.slug===keepCourse)) current = keepCourse;
    else if(!courses.some(row=>row.slug===current)) current = courses[0].slug;
    const scope = panel.querySelector("#nt-search-scope");
    scope.innerHTML = `<option value="">全部课程</option>` +
      courses.map(row=>`<option value="${esc(row.slug)}">${esc(row.name)}</option>`).join("");
    renderCourses(panel); renderCompendiums(panel);
    renderPinned(panel); renderLectures(panel);
    const course = courseOf(current);
    if(course && currentCompendium &&
       !(course.compendiums||[]).some(row=>row.id===currentCompendium)){
      currentCompendium = "";
      resetReader(panel);
    }
    if(!currentLecture && !currentCompendium) resetReader(panel);
    if(pendingOpenLecture){
      const target = pendingOpenLecture;
      pendingOpenLecture = null;
      if(target.course && target.stem){
        if(target.course !== current && courses.some(row=>row.slug === target.course)){
          current = target.course;
          renderCourses(panel); renderCompendiums(panel);
          renderPinned(panel); renderLectures(panel);
        }
        openLecture(panel, target.course, target.stem, target.opts || {});
      }
    }
    if(pendingTarget && targetCourse){
      focusNotesTarget(panel, pendingTarget.focus);
    }
  }

  function focusNotesTarget(panel, focus){
    if(!panel) return;
    const target = focus === "compendiums"
      ? panel.querySelector("#nt-compendiums")
      : focus === "lectures" ? panel.querySelector("#nt-lectures") : null;
    if(target && target.scrollIntoView){
      try{ target.scrollIntoView({block: "start", behavior: "smooth"}); }
      catch(err){ target.scrollIntoView(); }
    }
  }

  function applyNotesCourseTarget(panel, target){
    if(!panel || !target) return;
    const course = (DATA.courses || []).find(row=>row.slug === target.course);
    if(!course) return;
    current = course.slug;
    currentLecture = null;
    currentCompendium = "";
    renderCourses(panel); renderCompendiums(panel);
    renderPinned(panel); renderLectures(panel); resetReader(panel);
    focusNotesTarget(panel, target.focus);
  }

  function render(panel){
    lastPanel = panel;
    closeFullscreenReader();
    skeleton(panel);
    ensureSharedBasket(()=>{});
    load(panel);
  }

  F.openNotesLecture = function(slug, stem, opts){
    if(!slug || !stem) return false;
    if(lastPanel && DATA.courses && DATA.courses.length){
      if(slug !== current && courseOf(slug)){
        current = slug;
        renderCourses(lastPanel); renderCompendiums(lastPanel);
        renderPinned(lastPanel); renderLectures(lastPanel);
      }
      if(courseOf(slug)){
        openLecture(lastPanel, slug, stem, opts || {});
        return true;
      }
    }
    pendingOpenLecture = {course: slug, stem: stem, opts: opts || {}};
    return true;
  };

  F._openNotesCourseImpl = function(slug, opts){
    const target = {course: String(slug || ""),
      focus: String((opts && opts.focus) || "")};
    if(lastPanel && lastPanel.classList.contains("active")
       && DATA.courses && DATA.courses.length){
      if(typeof F.takeNotesTarget === "function") F.takeNotesTarget();
      applyNotesCourseTarget(lastPanel, target);
      return true;
    }
    if(typeof F.switchTab === "function") F.switchTab("notes");
    return true;
  };

  document.addEventListener("mousedown", event=>{
    if(selToolbarEl && event.target && event.target.closest &&
       !event.target.closest("#nt-sel-toolbar")){
      hideSelectionToolbar(false);
    }
  });
  document.addEventListener("keydown", event=>{
    if(event.key === "Escape" && document.getElementById("nt-fs")){
      event.preventDefault();
      event.stopPropagation();
      closeFullscreenReader();
    }
    if(event.key === "Escape") hideSelectionToolbar(true);
  });
  document.addEventListener("fullscreenchange", ()=>{
    const btn = document.getElementById("nt-fs-native");
    if(btn){
      btn.textContent = document.fullscreenElement
        ? "⛶ 退出浏览器全屏" : "⛶ 浏览器全屏";
    }
  });

  document.addEventListener("folioforge:tab-change", closeNoteModal);
  window.addEventListener("resize", ()=>{
    if(sideBySideCompare && !canWideCompare()){
      sideBySideCompare = false;
      if(lastPanel && currentLecture && currentLectureView === "md"){
        showMarkdown(lastPanel, currentLecture.course.slug, currentLecture.lecture.stem);
      }
    }
  });

  F.registerTab("notes", render);
})();
