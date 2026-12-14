/* Study Pack · 笔记：课程目录、合订本专区、统一讲次列表与分屏阅读器。 */
(function(){
  const F = window.FolioForge;
  let DATA = {courses: []};
  let current = "";
  let currentLecture = null;
  let currentCompendium = "";
  let currentLectureView = "";
  let listCollapsed = window.matchMedia
    ? window.matchMedia("(max-width:767px)").matches : false;
  let fullscreenState = null;
  let searchTimer = null;

  const esc = value => F.esc(value);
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
                <button class="btn small" id="nt-upload-open">+ 上传 PDF</button>
              </div>
            </div>
            <div id="nt-compendium-list" class="nt-comp-grid">
              <div class="empty">加载中…</div>
            </div>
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
    (course.compendium || []).forEach(item=>{
      blocks.push(artifactCard(course, "compendium", `课程合订本 · ${course.name}`,
        item.markdown_url || "", item.pdf_url || ""));
    });
    const artifacts = course.artifacts || {};
    blocks.push(artifactCard(course, "cheatsheet", `速查表 · ${course.name}`,
      (artifacts.cheatsheet_md||{}).url || "", (artifacts.cheatsheet_pdf||{}).url || ""));
    blocks.push(artifactCard(course, "cheatsheet", `薄弱点汇编 · ${course.name}`,
      (artifacts.weak_md||{}).url || "", (artifacts.weak_pdf||{}).url || ""));
    const visible = blocks.filter(Boolean);
    box.innerHTML = visible.length
      ? `<div class="nt-pin-title">置顶讲次与课程资料</div>${visible.join("")}`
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

  function renderCompendiums(panel){
    const box = panel.querySelector("#nt-compendium-list");
    const sub = panel.querySelector("#nt-comp-sub");
    const course = courseOf(current);
    if(!course){
      box.innerHTML = `<div class="empty">先选择一门课程。</div>`;
      if(sub) sub.textContent = "";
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
            <p class="meta">精选知识砖与讲次标题装订为独立 PDF，最多 300 块，附讲次目录书签。</p>
          </div>
        </div>
        <div class="actions">
          <button class="btn primary" id="nt-smart-run">生成精选汇编</button>
          <span class="meta">使用 reportlab 生成，零 LaTeX 依赖。</span>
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
    const runSmart = mask.querySelector("#nt-smart-run");
    runSmart.onclick = async ()=>{
      const title = mask.querySelector("#nt-smart-title").value.trim()
        || `${course.name} · 考前精选汇编`;
      const stems = Array.from(
        mask.querySelectorAll("[data-smart-lecture]:checked")).map(el=>el.value);
      const statuses = Array.from(
        mask.querySelectorAll("[data-smart-status]:checked")).map(el=>el.value);
      runSmart.disabled = true; runSmart.textContent = "生成中…";
      try{
        const data = await F.api("/api/compendiums/build",{method:"POST",
          body:JSON.stringify({course:course.slug, title,
            lecture_stems:stems, statuses, kinds:[]})});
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
        `<div class="md">${F.mdToHtml(text)}</div>`);
      F.renderMath(document.querySelector("#drawer-body"));
    }).catch(err=>F.openDrawer(label || "资料预览",
      `<div class="empty">${esc(err.message)}</div>`));
  }

  async function openLecture(panel, slug, stem){
    const course = courseOf(slug);
    if(!course) return;
    const lecture = (course.lectures||[]).find(row=>row.stem===stem);
    if(!lecture) return;
    currentLecture = {course: course, lecture};
    currentCompendium = "";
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
      <button class="btn ghost small" id="nt-toggle-list">${listCollapsed?"⇥ 展开目录":"⇤ 收起目录"}</button>
      <div class="seg nt-view-switch" id="nt-view-switch">
        <button type="button" data-view="pdf" ${hasPdf?"":"disabled"}>PDF</button>
        <button type="button" data-view="md">Markdown</button>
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
    actions.querySelector("#nt-fs-open").onclick = ()=>openFullscreenReader(
      panel, {kind:"lecture", course:slug, stem});
    bindReaderChrome(panel);
    setLectureView(panel, slug, lecture, hasPdf ? "pdf" : "md");
  }

  function setLectureView(panel, slug, lecture, view){
    if(view === "pdf" && !lecture.pdf) view = "md";
    currentLectureView = view;
    const actions = panel.querySelector("#nt-reader-actions");
    if(actions){
      actions.querySelectorAll("[data-view]").forEach(btn=>
        btn.classList.toggle("active", btn.dataset.view === view));
    }
    if(view === "pdf") showPdf(panel, lecture);
    else showMarkdown(panel, slug, lecture.stem);
  }

  function bindReaderChrome(panel){
    panel.querySelectorAll("#nt-toggle-list").forEach(btn=>{
      btn.onclick = ()=>{
        listCollapsed = !listCollapsed;
        const split = panel.querySelector(".notes-split");
        if(split) split.classList.toggle("list-collapsed", listCollapsed);
        panel.querySelectorAll("#nt-toggle-list").forEach(other=>{
          other.textContent = listCollapsed ? "⇥ 展开目录" : "⇤ 收起目录";
        });
      };
    });
  }

  async function loadLectureMarkdown(slug, stem){
    const data = await F.api(
      `/api/lecture?course=${encodeURIComponent(slug)}&stem=${encodeURIComponent(stem)}`);
    return String(data.markdown || "");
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

  function renderLectureMarkdown(container, source){
    const parts = splitLectureMarkdown(source);
    const pieces = [];
    if(parts.head){
      pieces.push(`<div class="md nt-md-head">${F.mdToHtml(parts.head)}</div>`);
    }
    if(parts.meta){
      const count = parts.meta.split("\n").filter(line=>{
        const text = line.trim();
        return text && text !== "---";
      }).length;
      pieces.push(`<details class="nt-md-meta"><summary>
        <span class="nt-md-meta-tag">采集信息</span>
        <span>主讲 / 时间 / 回放来源等 ${count} 行</span>
        <span class="meta">点击展开</span></summary>
        <div class="nt-md-meta-body md">${F.mdToHtml(parts.meta)}</div>
      </details>`);
    }
    pieces.push(`<div class="md">${F.mdToHtml(parts.body || source)}</div>`);
    container.innerHTML = pieces.join("");
    F.renderMath(container);
  }

  async function showMarkdown(panel, slug, stem){
    const body = panel.querySelector("#nt-reader-body");
    body.innerHTML = `<div class="empty">加载笔记…</div>`;
    try{
      const markdown = await loadLectureMarkdown(slug, stem);
      if(currentLectureView !== "md" || !currentLecture ||
         currentLecture.lecture.stem !== stem) return;
      renderLectureMarkdown(body, markdown);
    }catch(err){ body.innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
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
      loadLectureMarkdown(fullscreenState.course, stem).then(markdown=>{
        if(!fullscreenState || fullscreenState.kind !== "lecture" ||
           fullscreenState.stem !== stem ||
           !document.getElementById("nt-fs")) return;
        const box = body.querySelector(".nt-fs-md");
        if(box) renderLectureMarkdown(box, markdown);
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
    try{
      DATA = await F.api("/api/notes");
    }catch(err){
      panel.querySelector("#nt-courses").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
      return;
    }
    const courses = DATA.courses || [];
    if(!courses.length){ current = ""; }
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
  }

  function render(panel){
    closeFullscreenReader();
    skeleton(panel);
    load(panel);
  }

  document.addEventListener("keydown", event=>{
    if(event.key === "Escape" && document.getElementById("nt-fs")){
      event.preventDefault();
      event.stopPropagation();
      closeFullscreenReader();
    }
  });
  document.addEventListener("fullscreenchange", ()=>{
    const btn = document.getElementById("nt-fs-native");
    if(btn){
      btn.textContent = document.fullscreenElement
        ? "⛶ 退出浏览器全屏" : "⛶ 浏览器全屏";
    }
  });

  F.registerTab("notes", render);
})();
