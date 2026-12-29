import { state, $, $$, api, toast, badge, hasTab } from "./core.js";
import { esc } from "./rich_text.js";
import { showModal, closeModal, openMaterial, openLecture } from "./modal.js";
import { switchSemester, setAffairsView, switchTab } from "./semesters_nav.js";

/* ---------- 跨学期全域统一搜索 ---------- */
const GSEARCH_FILTERS = [
  ["all", "全部"], ["notes", "讲义砖块"], ["ddl", "DDL"],
  ["info_feed", "信息流"], ["clips", "剪藏"], ["questions", "题库"],
  ["habits", "习惯"]
];
function highlightQuery(text, query){
  const source = String(text == null ? "" : text);
  const needle = String(query || "").trim();
  if(!needle) return esc(source);
  const lower = source.toLowerCase();
  const target = needle.toLowerCase();
  let out = "", cursor = 0;
  while(true){
    const pos = lower.indexOf(target, cursor);
    if(pos < 0){ out += esc(source.slice(cursor)); break; }
    out += esc(source.slice(cursor, pos)) +
      `<mark class="gs-mark">${esc(source.slice(pos, pos + target.length))}</mark>`;
    cursor = pos + target.length;
  }
  return out;
}
function searchSourceBadgeTone(type){
  return ({lecture:"blue", brick:"violet", material:"slate", ddl:"amber",
    info_feed:"teal", clip:"slate", habit:"green", question:"violet"})[type] || "slate";
}
function collectSearchSections(data, filterId){
  const sections = (data.sections || []).filter(section=>
    filterId === "all" || section.category === filterId);
  if((data.sections || []).length) return sections;
  const byType = {};
  (data.groups || []).forEach(group=>(group.items || []).forEach(item=>{
    const type = item.source_type || item.type || "material";
    if(!byType[type]){
      byType[type] = {source_type:type, label:item.source_label || type,
        category:item.category || "notes", items:[]};
    }
    byType[type].items.push(item);
  }));
  return Object.values(byType).filter(section=>
    filterId === "all" || section.category === filterId);
}
function searchJumpSelectors(item){
  const anchor = item.anchor || {};
  const type = item.source_type || item.type || "";
  if(type === "ddl") return `[data-ddl-id="${anchor.id != null ? anchor.id : item.id}"]`;
  if(type === "info_feed") return `[data-item-id="${anchor.id || item.id}"]`;
  if(type === "clip") return `[data-clip="${anchor.id || item.id}"]`;
  if(type === "habit") return `[data-habit="${anchor.id || item.id}"]`;
  if(type === "question") return `[data-qid="${anchor.question_id || item.id}"]`;
  return "";
}
function flashSearchTarget(node){
  if(!node) return false;
  if(node.tagName === "DETAILS") node.open = true;
  const details = node.closest("details");
  if(details) details.open = true;
  node.classList.add("search-hit-flash");
  try{ node.scrollIntoView({block:"center", behavior:"smooth"}); }
  catch(e){ node.scrollIntoView(); }
  setTimeout(()=>node.classList.remove("search-hit-flash"), 2800);
  return true;
}
function waitForSearchTarget(selector, tries){
  const remaining = tries == null ? 24 : tries;
  if(!selector) return;
  const node = document.querySelector(selector);
  if(node){ flashSearchTarget(node); return; }
  if(remaining <= 0) return;
  setTimeout(()=>waitForSearchTarget(selector, remaining - 1), 150);
}
async function navigateSearchResult(item, semesterId){
  if(!item) return;
  if(semesterId && semesterId !== state.SEMESTER.current){
    try{ await switchSemester(semesterId); }catch(err){ toast(err.message); }
  }
  const anchor = item.anchor || {};
  const type = item.source_type || item.type || "";
  const tab = anchor.tab || ({lecture:"notes", brick:"board", question:"exam",
    ddl:"affairs", info_feed:"info_feed", clip:"clips", habit:"habits"}[type] || "today");
  closeModal();
  if(type === "material"){
    openMaterial({kind:anchor.kind || item.kind || "file",
      url:anchor.url || item.url || "", name:item.title});
    return;
  }
  if(type === "lecture" || type === "brick"){
    if(anchor.course && anchor.stem){
      if(hasTab("notes")) switchTab("notes");
      openLecture(anchor.course + "|" + anchor.stem);
    }else{
      toast("该讲次暂无可预览的讲义");
    }
    return;
  }
  if(tab === "affairs") setAffairsView("list");
  if(!hasTab(tab)){
    toast("对应插件尚未启用，请先在插件中心启用后查看");
    return;
  }
  switchTab(tab);
  const selector = searchJumpSelectors(item);
  if(selector) setTimeout(()=>waitForSearchTarget(selector), 120);
  else toast("已跳转到「" + (item.source_label || tab) + "」");
}
function openGlobalSearch(){
  showModal("跨学期全局搜索", `
    <div class="parse-zone">
      <div class="gsearch-bar">
        <input type="search" id="gsearch-input" placeholder="搜索讲次、知识砖、DDL、资讯、剪藏、题库…（Ctrl/⌘ + K）">
        <span class="gsearch-kbd">↑↓ 选择 · Enter 打开 · Esc 关闭</span>
      </div>
      <div class="gsearch-filters" id="gsearch-filters"></div>
      <div id="gsearch-results"><div class="empty">输入关键词开始全域检索。</div></div>
    </div>`);
  const input = $("#gsearch-input");
  const box = $("#gsearch-results");
  const filterBox = $("#gsearch-filters");
  let timer = null, activeFilter = "all", lastData = null;
  let flatRows = [], cursor = -1, requestSeq = 0;
  const renderFilters = data=>{
    const counts = {};
    ((data && data.categories) || []).forEach(cat=>{ counts[cat.id] = cat.count || 0; });
    const defs = GSEARCH_FILTERS.filter(([id])=>id !== "habits" || counts.habits > 0);
    filterBox.innerHTML = defs.map(([id, label])=>`
      <button type="button" class="gsearch-filter ${id === activeFilter ? "active" : ""}"
        data-gfilter="${id}">${esc(label)}<span class="count">${Number(counts[id] || 0)}</span></button>`).join("");
    filterBox.querySelectorAll("[data-gfilter]").forEach(btn=>{
      btn.onclick = ()=>{ activeFilter = btn.dataset.gfilter; cursor = -1; renderResults(); };
    });
  };
  const renderResults = ()=>{
    if(!lastData) return;
    renderFilters(lastData);
    const q = input.value.trim();
    const sections = collectSearchSections(lastData, activeFilter);
    flatRows = [];
    if(!sections.length){
      box.innerHTML = `<div class="empty">${activeFilter === "all"
        ? "没有匹配结果。" : "当前分类下没有匹配结果，可切换到「全部」查看。"}</div>`;
      return;
    }
    box.innerHTML = sections.map(section=>`
      <div class="gsearch-section-hd">
        ${badge(searchSourceBadgeTone(section.source_type), section.label || section.source_type)}
        <span class="hint">${(section.items || []).length} 条</span>
      </div>
      ${(section.items || []).map(item=>{
        const idx = flatRows.length;
        flatRows.push(item);
        const tags = (item.tags || []).filter(Boolean).slice(0, 4);
        return `<div class="gsearch-result" data-gsidx="${idx}">
          <div class="title">${highlightQuery(item.title, q)}
            ${badge(searchSourceBadgeTone(item.source_type), item.source_label || item.source_type)}
            ${item.course_name ? badge("slate", item.course_name) : ""}</div>
          ${item.snippet ? `<div class="gsearch-snippet">${highlightQuery(item.snippet, q)}</div>` : ""}
          <div class="meta">${esc(item.meta || "")}</div>
          ${tags.length ? `<div class="gsearch-tags">${tags.map(tag=>badge("slate", "#" + tag)).join("")}</div>` : ""}
        </div>`;
      }).join("")}`).join("");
    const nodes = Array.from(box.querySelectorAll(".gsearch-result"));
    const paintCursor = ()=>{
      nodes.forEach((node, idx)=>node.classList.toggle("active", idx === cursor));
      if(cursor >= 0 && nodes[cursor]) nodes[cursor].scrollIntoView({block:"nearest"});
    };
    const openRow = idx=>{
      const item = flatRows[idx];
      if(!item) return;
      navigateSearchResult(item, item.semester_id || "");
    };
    nodes.forEach((node, idx)=>{
      node.onmouseenter = ()=>{ cursor = idx; paintCursor(); };
      node.onclick = ()=>openRow(Number(node.dataset.gsidx));
    });
    input.onkeydown = event=>{
      if(!flatRows.length) return;
      if(event.key === "ArrowDown"){
        event.preventDefault();
        cursor = Math.min(flatRows.length - 1, cursor + 1); paintCursor();
      }else if(event.key === "ArrowUp"){
        event.preventDefault();
        cursor = Math.max(0, cursor - 1); paintCursor();
      }else if(event.key === "Enter"){
        event.preventDefault();
        openRow(cursor >= 0 ? cursor : 0);
      }
    };
  };
  input.oninput = ()=>{
    clearTimeout(timer);
    const q = input.value.trim();
    if(!q){
      lastData = null; flatRows = []; filterBox.innerHTML = "";
      box.innerHTML = `<div class="empty">输入关键词开始全域检索。</div>`;
      return;
    }
    timer = setTimeout(async ()=>{
      const seq = ++requestSeq;
      try{
        const data = await api(`/api/search?q=${encodeURIComponent(q)}&limit=80`);
        if(seq !== requestSeq) return;
        lastData = data; cursor = -1;
        renderResults();
      }catch(err){
        if(seq !== requestSeq) return;
        box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
      }
    }, 220);
  };
  setTimeout(()=>input.focus(), 30);
}
function bindSearchDom(){
  const gs = $("#global-search");
  if(gs) gs.onclick = openGlobalSearch;
}
document.addEventListener("keydown", event=>{
  if((event.ctrlKey || event.metaKey) &&
     String(event.key || "").toLowerCase() === "k"){
    event.preventDefault();
    openGlobalSearch();
  }
});

export { openGlobalSearch, bindSearchDom };
