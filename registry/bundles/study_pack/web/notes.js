/* Study Pack · 笔记：课程目录、置顶专区、统一讲次列表与分屏阅读器。 */
(function(){
  const F = window.FolioForge;
  let DATA = {courses: []};
  let current = "";
  let currentLecture = null;
  let searchTimer = null;

  const esc = value => F.esc(value);
  const badge = (cls, text) => F.badge(cls, text);
  const courseOf = slug => (DATA.courses || []).find(row => row.slug === slug);

  function skeleton(panel){
    panel.innerHTML = `
      <div class="notes-layout">
        <aside class="card notes-side">
          <div class="card-hd"><h2>课程目录</h2>
            <span class="sub">星标置顶常用课程</span></div>
          <div id="nt-courses"><div class="empty">加载中…</div></div>
        </aside>
        <section class="notes-main">
          <div class="card">
            <div class="card-hd"><h2>置顶与常用笔记</h2>
              <span class="sub">重点讲次、合订本与速查表</span></div>
            <div id="nt-pinned"><div class="empty">加载中…</div></div>
          </div>
          <div class="notes-split">
            <div class="card nt-listcard">
              <div class="card-hd"><h2>讲次列表</h2>
                <span class="sub" id="nt-list-sub">统一笔记 / PDF / 知识砖</span></div>
              <div class="nt-searchbar">
                <input type="search" id="nt-search" placeholder="全文检索：标题、概念、正文片段">
                <select id="nt-search-scope">
                  <option value="">全部课程</option>
                </select>
              </div>
              <div id="nt-search-results"></div>
              <div id="nt-lectures"><div class="empty">加载中…</div></div>
            </div>
            <div class="card notes-reader">
              <div class="card-hd">
                <h2 id="nt-reader-title">阅读器</h2>
                <span class="sub" id="nt-reader-sub">从左侧选择讲次</span>
                <div class="actions" id="nt-reader-actions" style="margin-left:auto"></div>
              </div>
              <div id="nt-reader-body" class="nt-reader-body">
                <div class="empty">选择讲次后可在此分屏阅读 Markdown 与 compiled PDF。</div>
              </div>
            </div>
          </div>
        </section>
      </div>`;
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
        renderCourses(panel); renderPinned(panel); renderLectures(panel); resetReader(panel);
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
    box.innerHTML = blocks.filter(Boolean).join("") ||
      `<div class="empty">暂无置顶内容；在下方讲次列表点「置顶」。</div>`;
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

  function renderLectures(panel){
    const box = panel.querySelector("#nt-lectures");
    const course = courseOf(current);
    if(!course){ box.innerHTML = `<div class="empty">先选择一门课程。</div>`; return; }
    const rows = course.lectures || [];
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

  function resetReader(panel){
    panel.querySelector("#nt-reader-title").textContent = "阅读器";
    panel.querySelector("#nt-reader-sub").textContent = "从左侧选择讲次";
    panel.querySelector("#nt-reader-actions").innerHTML = "";
    panel.querySelector("#nt-reader-body").innerHTML =
      `<div class="empty">选择讲次后可在此分屏阅读 Markdown 与 compiled PDF。</div>`;
    currentLecture = null;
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
    const title = panel.querySelector("#nt-reader-title");
    const sub = panel.querySelector("#nt-reader-sub");
    const actions = panel.querySelector("#nt-reader-actions");
    const body = panel.querySelector("#nt-reader-body");
    title.textContent = lecture.title;
    sub.textContent = [lecture.date, lecture.kind_label,
      lecture.brick_count?lecture.brick_count+" 砖":""].filter(Boolean).join(" · ");
    const pinned = (course.pinned||[]).some(row=>row.stem===stem);
    actions.innerHTML = `
      <button class="btn ghost small" id="nt-toggle-pin">${pinned?"取消置顶":"置顶"}</button>
      ${lecture.pdf?`<button class="btn small" id="nt-tab-pdf">PDF</button>`:""}
      <button class="btn small" id="nt-tab-md">Markdown</button>`;
    actions.querySelector("#nt-toggle-pin").onclick = async ()=>{
      try{
        await F.api("/api/notes/pin",{method:"POST",
          body:JSON.stringify({kind:"lecture", course:slug, stem})});
        await load(panel, slug);
        await openLecture(panel, slug, stem);
      }catch(err){ F.toast(err.message); }
    };
    const pdfBtn = actions.querySelector("#nt-tab-pdf");
    if(pdfBtn) pdfBtn.onclick = ()=>showPdf(panel, lecture);
    actions.querySelector("#nt-tab-md").onclick = ()=>showMarkdown(panel, slug, stem);
    showMarkdown(panel, slug, stem);
  }

  async function showMarkdown(panel, slug, stem){
    const body = panel.querySelector("#nt-reader-body");
    body.innerHTML = `<div class="empty">加载笔记…</div>`;
    try{
      const data = await F.api(`/api/lecture?course=${encodeURIComponent(slug)}&stem=${encodeURIComponent(stem)}`);
      body.innerHTML = `<div class="md">${F.mdToHtml(data.markdown)}</div>`;
      F.renderMath(body);
    }catch(err){ body.innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
  }

  function showPdf(panel, lecture){
    const body = panel.querySelector("#nt-reader-body");
    if(!lecture.pdf){ body.innerHTML = `<div class="empty">该讲次没有 compiled PDF。</div>`; return; }
    body.innerHTML = `<iframe class="pdf-frame nt-pdf" src="${esc(lecture.pdf.url)}"
      title="${esc(lecture.pdf.name||"PDF")}"></iframe>`;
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
            renderCourses(panel); renderPinned(panel); renderLectures(panel);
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
    renderCourses(panel); renderPinned(panel); renderLectures(panel);
    if(!currentLecture) resetReader(panel);
  }

  function render(panel){
    skeleton(panel);
    load(panel);
  }

  F.registerTab("notes", render);
})();
