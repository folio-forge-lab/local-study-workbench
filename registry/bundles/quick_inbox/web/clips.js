/* Quick Inbox · 灵感剪藏：快速记录、检索、归档与转存到生活 / 项目空间。 */
(function(){
  const F = window.FolioForge;
  const CATEGORY_LABELS = {life: "生活", project: "项目"};
  let DATA = {clips: [], spaces: [], allSpaces: []};
  const FILTER = {q: "", archived: false};

  function safeLink(url){
    return /^https?:\/\//i.test(String(url || "")) ? String(url) : "";
  }
  function fmtTime(iso){
    return String(iso || "").replace("T", " ").slice(0, 16);
  }
  function spaceName(slug){
    const found = (DATA.spaces || []).find(item=>item.slug === slug);
    return found ? found.name : slug;
  }
  function kindBadge(kind){
    return F.badge(kind === "link" ? "blue" : "slate",
                   kind === "link" ? "链接" : "文本");
  }
  function preview(clip){
    const text = String(clip.content || "").replace(/\s+/g, " ").trim();
    return text.length > 180 ? text.slice(0, 180) + "…" : text;
  }
  function savedInfo(clip){
    const list = (clip.saved_to || []).filter(item=>item && item.space);
    if(!list.length) return null;
    const last = list[list.length - 1];
    return Object.assign({}, last, {
      name: last.space_name || spaceName(last.space),
    });
  }
  function hasSavedKind(clip, kind){
    return (clip.saved_to || []).some(item=>item && item.kind === kind);
  }
  function matches(clip){
    if(!FILTER.archived && clip.archived) return false;
    if(!FILTER.q) return true;
    const haystack = [clip.title, clip.content, clip.url,
                      (clip.tags || []).join(" ")].join(" ").toLowerCase();
    return haystack.includes(FILTER.q);
  }

  function renderList(panel){
    const box = panel.querySelector("#qi-list");
    const items = (DATA.clips || []).filter(matches);
    panel.querySelector("#qi-count").textContent =
      `${items.length} / ${DATA.clips.length} 条`;
    if(!items.length){
      box.innerHTML = `<div class="empty">${DATA.clips.length
        ? "没有匹配的剪藏。" : "还没有剪藏，先在上方记录一条。"}</div>`;
      return;
    }
    box.innerHTML = items.map(clip=>{
      const link = safeLink(clip.url);
      const saved = savedInfo(clip);
      const options = (DATA.spaces || []).map(space=>
        `<option value="${F.esc(space.slug)}">${F.esc(space.name)} · ${
          F.esc(CATEGORY_LABELS[space.category] || space.category)}</option>`
      ).join("");
      const noteSpaces = DATA.allSpaces || DATA.spaces || [];
      const noteOptions = noteSpaces.map(space=>
        `<option value="${F.esc(space.slug)}">${F.esc(space.name)} · ${
          F.esc(space.category_label || space.category || "通用")}</option>`
      ).join("");
      const convertedDdl = hasSavedKind(clip, "ddl");
      const tagHtml = (clip.tags || []).length
        ? `<div class="badges" style="margin-top:5px">${
            clip.tags.map(tag=>F.badge("slate", "#" + tag)).join("")}</div>`
        : "";
      return `<div class="item" data-clip="${F.esc(clip.id)}">
        <div class="title">${kindBadge(clip.kind)} ${F.esc(clip.title)}
          ${clip.archived ? F.badge("slate", "已归档") : ""}
          ${saved ? F.badge("green", "已转存") : ""}
          ${convertedDdl ? F.badge("amber", "已转任务") : ""}
          <span class="meta">${F.esc(fmtTime(clip.created_at))}</span></div>
        <div class="meta" style="white-space:pre-wrap;margin-top:4px">${
          F.esc(preview(clip))}</div>
        ${tagHtml}
        <div class="actions">
          ${link ? `<a class="btn small" href="${F.esc(link)}"
            target="_blank" rel="noreferrer">打开链接</a>` : ""}
          <button class="btn small" data-to-ddl="${F.esc(clip.id)}">${
            convertedDdl ? "再次转 DDL" : "转为 DDL"}</button>
          ${noteSpaces.length ? `<select data-note-for="${F.esc(clip.id)}"
            style="min-width:150px">${noteOptions}</select>
            <button class="btn small" data-to-note="${F.esc(clip.id)}">转为课程笔记</button>` : ""}
          <button class="btn ghost small" data-restore="${F.esc(clip.id)}"
            data-archived="${clip.archived ? 1 : 0}">${
              clip.archived ? "恢复" : "归档"}</button>
          ${DATA.spaces.length ? `<select data-space-for="${F.esc(clip.id)}"
            style="min-width:150px">${options}</select>
            <button class="btn small" data-transfer="${F.esc(clip.id)}">转存到空间</button>`
            : `<span class="hint">先在「空间与资料」新建生活或项目空间，即可转存。</span>`}
          ${saved && saved.url ? `<button class="btn ghost small"
            data-preview="${F.esc(saved.url)}"
            data-name="${F.esc(saved.name + ".md")}">预览转存</button>` : ""}
        </div>
        ${saved ? `<div class="meta" style="margin-top:4px">最近转存：${
          F.esc(saved.name)} · ${F.esc(fmtTime(saved.at))}</div>` : ""}
      </div>`;
    }).join("");

    box.querySelectorAll("[data-restore]").forEach(btn=>{
      btn.onclick = ()=>toggleArchive(panel, btn.dataset.restore,
        btn.dataset.archived !== "1", btn);
    });
    box.querySelectorAll("[data-transfer]").forEach(btn=>{
      btn.onclick = ()=>transfer(panel, btn.dataset.transfer, btn);
    });
    box.querySelectorAll("[data-to-ddl]").forEach(btn=>{
      btn.onclick = ()=>toDdl(panel, btn.dataset.toDdl, btn);
    });
    box.querySelectorAll("[data-to-note]").forEach(btn=>{
      btn.onclick = ()=>toNote(panel, btn.dataset.toNote, btn);
    });
    box.querySelectorAll("[data-preview]").forEach(btn=>{
      btn.onclick = ()=>F.openMaterial({
        kind: "text", name: btn.dataset.name, url: btn.dataset.preview,
      });
    });
  }

  async function load(panel){
    try{
      const [clips, spaces] = await Promise.all([
        F.api("/api/clips?include_archived=1"),
        F.api("/api/spaces"),
      ]);
      DATA.clips = clips.clips || [];
      DATA.allSpaces = spaces.spaces || [];
      DATA.spaces = DATA.allSpaces.filter(space=>
        space.category === "life" || space.category === "project");
      renderList(panel);
    }catch(err){
      panel.querySelector("#qi-list").innerHTML =
        `<div class="empty">${F.esc(err.message)}</div>`;
    }
  }

  async function save(panel){
    const contentEl = panel.querySelector("#qi-content");
    const tagsEl = panel.querySelector("#qi-tags");
    const content = contentEl.value.trim();
    if(!content){ F.toast("请先写下想法或粘贴链接"); contentEl.focus(); return; }
    const btn = panel.querySelector("#qi-save");
    btn.disabled = true;
    try{
      const data = await F.api("/api/clips", {method: "POST", body:
        JSON.stringify({content, tags: tagsEl.value.trim()})});
      contentEl.value = "";
      tagsEl.value = "";
      if(data && data.queued){
        F.toast("已离线暂存，联网后自动回放");
        return;
      }
      F.toast("已保存剪藏：" + (data.clip && data.clip.title || ""));
      await load(panel);
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){
      F.toast(err.message);
    }finally{
      btn.disabled = false;
    }
  }

  async function toggleArchive(panel, clipId, archived, btn){
    if(btn) btn.disabled = true;
    try{
      const data = await F.api("/api/clips/archive", {method: "POST",
        body: JSON.stringify({id: clipId, archived})});
      if(data && data.queued){
        F.toast("已离线暂存，联网后自动回放");
        return;
      }
      F.toast(data.message || "已更新归档状态");
      await load(panel);
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){
      F.toast(err.message);
      if(btn) btn.disabled = false;
    }
  }

  async function transfer(panel, clipId, btn){
    const item = btn.closest(".item");
    const select = item ? item.querySelector("select[data-space-for]") : null;
    if(!select || !select.value){ F.toast("请选择目标空间"); return; }
    if(btn) btn.disabled = true;
    try{
      const data = await F.api("/api/clips/save-to-space", {method: "POST",
        body: JSON.stringify({id: clipId, space: select.value})});
      F.toast(data.message || "已转存");
      await load(panel);
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){
      F.toast(err.message);
      if(btn) btn.disabled = false;
    }
  }

  async function toDdl(panel, clipId, btn){
    if(btn) btn.disabled = true;
    try{
      const data = await F.api("/api/clips/to-ddl", {method: "POST",
        body: JSON.stringify({id: clipId})});
      F.toast(data.message || "已转为待办");
      await load(panel);
      if(F.notifyDdlChanged) F.notifyDdlChanged("clips");
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){
      F.toast(err.message);
      if(btn) btn.disabled = false;
    }
  }

  async function toNote(panel, clipId, btn){
    const item = btn.closest(".item");
    const select = item ? item.querySelector("select[data-note-for]") : null;
    if(!select || !select.value){ F.toast("请选择目标空间"); return; }
    if(btn) btn.disabled = true;
    try{
      const data = await F.api("/api/clips/to-note", {method: "POST",
        body: JSON.stringify({id: clipId, space: select.value})});
      F.toast(data.message || "已转为课程笔记");
      await load(panel);
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){
      F.toast(err.message);
      if(btn) btn.disabled = false;
    }
  }

  function render(panel){
    FILTER.q = "";
    FILTER.archived = false;
    panel.innerHTML = `
      <div class="card">
        <div class="card-hd"><h2>快速剪藏</h2>
          <span class="sub">文本想法或 http(s) 链接 · 链接会在后台尝试抓取标题</span></div>
        <textarea id="qi-content" placeholder="记录一个想法，或直接粘贴网页链接…"
          style="min-height:96px"></textarea>
        <div class="toolbar">
          <input id="qi-tags" placeholder="标签，用逗号分隔（可选）" style="flex:1">
          <button class="btn primary" id="qi-save">保存剪藏</button>
        </div>
        <div class="hint">Ctrl / ⌘ + Enter 保存；数据保存在本机 clips/clips.json。</div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>剪藏整理</h2>
          <span class="sub" id="qi-count">加载中…</span></div>
        <div class="toolbar">
          <input id="qi-search" type="search" placeholder="搜索标题、内容、链接或标签"
            style="flex:1">
          <label class="chk"><input id="qi-archived" type="checkbox"
            style="width:16px;height:16px;padding:0">显示已归档</label>
        </div>
        <div id="qi-list"><div class="empty">加载中…</div></div>
      </div>`;
    panel.querySelector("#qi-save").onclick = ()=>save(panel);
    panel.querySelector("#qi-search").oninput = ev=>{
      FILTER.q = ev.target.value.trim().toLowerCase();
      renderList(panel);
    };
    panel.querySelector("#qi-archived").onchange = ev=>{
      FILTER.archived = ev.target.checked;
      renderList(panel);
    };
    panel.querySelector("#qi-content").addEventListener("keydown", ev=>{
      if(ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)){
        ev.preventDefault();
        save(panel);
      }
    });
    load(panel);
  }

  F.registerTab("clips", render);
})();
