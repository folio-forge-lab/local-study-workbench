/* Study Pack · 跨视图共享组卷/待练篮（/api/ui_prefs.exam_basket 持久化 + localStorage 回退）。 */
(function(root){
  const MAX_ITEMS = 100;
  const STORAGE_KEY = "folioforge_exam_basket_v1";
  const EXTRA_META = {};
  const LISTENERS = new Set();
  let ITEMS = [];
  let READY_PROMISE = null;
  let INITIALIZED = false;

  function hostF(){
    return (typeof window !== "undefined" && window.FolioForge) || null;
  }

  function clampBlank(value){
    if(value === "" || value === null || value === undefined || typeof value === "boolean") return 2;
    const n = Number(value);
    if(!isFinite(n)) return 2;
    return Math.max(0, Math.min(8, Math.round(n)));
  }

  function sourceTypeOf(kind){
    const text = String(kind || "").trim().toLowerCase();
    return text === "question" ? "question" : "brick";
  }

  function normalizeItem(raw, defaults){
    if(!raw || typeof raw !== "object") return null;
    const def = defaults || {};
    const itemId = String(
      raw.item_id || raw.id || raw.question_id || raw.brick_id || ""
    ).trim().slice(0, 120);
    if(!itemId) return null;
    const kind = String(raw.kind || raw.source_type || def.kind || "question")
      .trim().toLowerCase().slice(0, 40) || "question";
    const course = String(raw.course || def.course || "").trim().slice(0, 80);
    const title = String(raw.title || itemId).trim().slice(0, 200);
    const sourceStem = String(
      raw.source_stem || raw.lecture_stem || raw.stem || def.source_stem || ""
    ).trim().slice(0, 120);
    const blankLines = clampBlank(raw.blank_lines != null ? raw.blank_lines : def.blank_lines);
    const item = {
      item_id: itemId,
      kind: kind,
      course: course,
      title: title,
      source_stem: sourceStem,
      blank_lines: blankLines,
    };
    const key = itemKey(item);
    const scope = String(raw.exam_scope || def.exam_scope || "").trim().toLowerCase();
    const chapter = String(raw.chapter || def.chapter || "").trim().slice(0, 120);
    if(scope || chapter){
      EXTRA_META[key] = {
        exam_scope: scope || (EXTRA_META[key] && EXTRA_META[key].exam_scope) || "",
        chapter: chapter || (EXTRA_META[key] && EXTRA_META[key].chapter) || "",
      };
    }
    return item;
  }

  function itemKey(item){
    if(!item) return "";
    const course = String(item.course || "").trim();
    const kindGroup = sourceTypeOf(item.kind || item.source_type);
    const id = String(item.item_id || item.id || "").trim();
    return `${course}::${kindGroup}::${id}`;
  }

  function normalizeList(rows){
    const out = [];
    const seen = new Set();
    const list = Array.isArray(rows) ? rows : [];
    for(let i = 0; i < list.length; i += 1){
      const item = normalizeItem(list[i]);
      if(!item) continue;
      const key = itemKey(item);
      if(seen.has(key)) continue;
      seen.add(key);
      out.push(item);
      if(out.length >= MAX_ITEMS) break;
    }
    return out;
  }

  function readLocal(){
    try{
      if(typeof localStorage === "undefined") return [];
      const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
      return normalizeList(raw);
    }catch(err){
      return [];
    }
  }

  function writeLocal(items){
    try{
      if(typeof localStorage !== "undefined"){
        localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
      }
    }catch(err){ /* ignore storage quota errors */ }
  }

  function updateExamBadge(){
    const F = hostF();
    if(F && typeof F.setTabBadge === "function" &&
       (!F.hasTab || F.hasTab("exam"))){
      F.setTabBadge("exam", ITEMS.length > 0 ? ITEMS.length : "");
    }
  }

  function notify(){
    updateExamBadge();
    const snapshot = list();
    LISTENERS.forEach(fn=>{
      try{ fn(snapshot); }catch(err){}
    });
    if(typeof document !== "undefined" && typeof CustomEvent === "function"){
      try{
        document.dispatchEvent(new CustomEvent("study_pack:exam-basket-change", {
          detail: {count: snapshot.length, items: snapshot},
        }));
      }catch(err){}
    }
  }

  async function persist(){
    writeLocal(ITEMS);
    const F = hostF();
    if(F && typeof F.saveUiPref === "function"){
      try{
        const saved = await F.saveUiPref({exam_basket: ITEMS.map(x=>Object.assign({}, x))});
        if(saved && Array.isArray(saved.exam_basket)){
          ITEMS = normalizeList(saved.exam_basket);
          writeLocal(ITEMS);
        }
      }catch(err){ /* offline / 401 falls back cleanly to localStorage */ }
    }
  }

  async function init(force){
    if(READY_PROMISE && !force) return READY_PROMISE;
    READY_PROMISE = (async ()=>{
      const F = hostF();
      let remote = null;
      if(F && typeof F.getUiPref === "function"){
        const cached = F.getUiPref("exam_basket", null);
        if(Array.isArray(cached)) remote = cached;
      }
      if(!Array.isArray(remote) && F && typeof F.api === "function"){
        try{
          const res = await F.api("/api/ui_prefs");
          if(res && res.prefs && Array.isArray(res.prefs.exam_basket)){
            remote = res.prefs.exam_basket;
          }
        }catch(err){ remote = null; }
      }
      if(Array.isArray(remote)){
        ITEMS = normalizeList(remote);
        writeLocal(ITEMS);
      }else if(!INITIALIZED){
        ITEMS = readLocal();
      }
      INITIALIZED = true;
      notify();
      return list();
    })();
    return READY_PROMISE;
  }

  function hydrateSync(){
    if(INITIALIZED) return;
    const F = hostF();
    if(F && typeof F.getUiPref === "function"){
      const pref = F.getUiPref("exam_basket", null);
      if(Array.isArray(pref)){
        ITEMS = normalizeList(pref);
        writeLocal(ITEMS);
        INITIALIZED = true;
        updateExamBadge();
        return;
      }
    }
    ITEMS = readLocal();
    updateExamBadge();
  }

  function list(courseSlug){
    hydrateSync();
    const target = String(courseSlug || "").trim();
    const rows = target ? ITEMS.filter(x=>x.course === target) : ITEMS;
    return rows.map(x=>{
      const extra = EXTRA_META[itemKey(x)] || {};
      return Object.assign({}, x, extra);
    });
  }

  function count(courseSlug){
    return list(courseSlug).length;
  }

  function findIndex(courseSlug, itemId, kind){
    hydrateSync();
    const c = String(courseSlug || "").trim();
    const id = String(itemId || "").trim();
    const hasKind = kind !== undefined && kind !== null && String(kind).trim() !== "";
    const kg = hasKind ? sourceTypeOf(kind) : "";
    return ITEMS.findIndex(x=>{
      if(x.item_id !== id) return false;
      if(c && x.course !== c) return false;
      if(hasKind && sourceTypeOf(x.kind) !== kg) return false;
      return true;
    });
  }

  function has(courseSlug, itemId, kind){
    return findIndex(courseSlug, itemId, kind) >= 0;
  }

  function add(raw, defaults){
    hydrateSync();
    const item = normalizeItem(raw, defaults);
    if(!item) return {ok: false, added: false, reason: "invalid", count: ITEMS.length};
    const key = itemKey(item);
    const existingIdx = ITEMS.findIndex(x=>itemKey(x) === key);
    if(existingIdx >= 0){
      return {ok: true, added: false, inBasket: true, item: ITEMS[existingIdx], count: ITEMS.length};
    }
    if(ITEMS.length >= MAX_ITEMS){
      return {ok: false, added: false, inBasket: false, reason: "limit", count: ITEMS.length};
    }
    ITEMS.push(item);
    notify();
    void persist();
    return {ok: true, added: true, inBasket: true, item: item, count: ITEMS.length};
  }

  function addMany(rawList, defaults){
    hydrateSync();
    const seen = new Set(ITEMS.map(x=>itemKey(x)));
    let added = 0;
    let skipped = 0;
    let limitReached = false;
    const rows = Array.isArray(rawList) ? rawList : [];
    for(let i = 0; i < rows.length; i += 1){
      const item = normalizeItem(rows[i], defaults);
      if(!item) continue;
      const key = itemKey(item);
      if(seen.has(key)){
        skipped += 1;
        continue;
      }
      if(ITEMS.length >= MAX_ITEMS){
        limitReached = true;
        break;
      }
      seen.add(key);
      ITEMS.push(item);
      added += 1;
    }
    if(added > 0){
      notify();
      void persist();
    }
    return {
      ok: !limitReached || added > 0,
      added: added,
      skipped: skipped,
      limitReached: limitReached,
      count: ITEMS.length,
    };
  }

  function sortBySource(courseSlug){
    hydrateSync();
    const c = String(courseSlug || "").trim();
    const cmp = (a, b)=>{
      const ac = String(a.course || "");
      const bc = String(b.course || "");
      if(ac !== bc) return ac.localeCompare(bc);
      const as = String(a.source_stem || ((EXTRA_META[itemKey(a)] || {}).chapter) || a.kind || "");
      const bs = String(b.source_stem || ((EXTRA_META[itemKey(b)] || {}).chapter) || b.kind || "");
      if(as !== bs) return as.localeCompare(bs, "zh-Hans-CN", {numeric: true});
      return String(a.item_id || "").localeCompare(String(b.item_id || ""), "en", {numeric: true});
    };
    if(!c){
      ITEMS = ITEMS.slice().sort(cmp);
    }else{
      const subset = ITEMS.filter(x=>x.course === c).sort(cmp);
      let cursor = 0;
      ITEMS = ITEMS.map(x=>(x.course === c ? subset[cursor++] : x));
    }
    notify();
    void persist();
    return list(courseSlug);
  }

  function remove(courseSlug, itemId, kind){
    const idx = findIndex(courseSlug, itemId, kind);
    if(idx < 0) return {ok: true, removed: false, inBasket: false, count: ITEMS.length};
    ITEMS.splice(idx, 1);
    notify();
    void persist();
    return {ok: true, removed: true, inBasket: false, count: ITEMS.length};
  }

  function toggle(raw, defaults){
    const item = normalizeItem(raw, defaults);
    if(!item) return {ok: false, inBasket: false, reason: "invalid", count: ITEMS.length};
    if(has(item.course, item.item_id, item.kind)){
      return remove(item.course, item.item_id, item.kind);
    }
    return add(item, defaults);
  }

  function move(courseSlug, itemId, delta, kind){
    hydrateSync();
    const c = String(courseSlug || "").trim();
    const id = String(itemId || "").trim();
    const hasKind = kind !== undefined && kind !== null && String(kind).trim() !== "";
    const kg = hasKind ? sourceTypeOf(kind) : "";
    const indices = [];
    ITEMS.forEach((x, idx)=>{
      if(!c || x.course === c) indices.push(idx);
    });
    const pos = indices.findIndex(idx=>{
      const x = ITEMS[idx];
      if(x.item_id !== id) return false;
      if(hasKind && sourceTypeOf(x.kind) !== kg) return false;
      return true;
    });
    const nextPos = pos + Number(delta || 0);
    if(pos < 0 || nextPos < 0 || nextPos >= indices.length) return false;
    const fromIdx = indices[pos];
    const toIdx = indices[nextPos];
    const tmp = ITEMS[fromIdx];
    ITEMS[fromIdx] = ITEMS[toIdx];
    ITEMS[toIdx] = tmp;
    notify();
    void persist();
    return true;
  }

  function setBlankLines(courseSlug, itemId, blankLines, kind){
    const idx = findIndex(courseSlug, itemId, kind);
    if(idx < 0) return null;
    const next = clampBlank(blankLines);
    ITEMS[idx] = Object.assign({}, ITEMS[idx], {blank_lines: next});
    notify();
    void persist();
    return next;
  }

  function setAllBlankLines(courseSlug, blankLines){
    hydrateSync();
    const c = String(courseSlug || "").trim();
    const next = clampBlank(blankLines);
    let touched = false;
    ITEMS = ITEMS.map(x=>{
      if(c && x.course !== c) return x;
      touched = true;
      return Object.assign({}, x, {blank_lines: next});
    });
    if(touched){
      notify();
      void persist();
    }
    return next;
  }

  function clear(courseSlug){
    hydrateSync();
    const c = String(courseSlug || "").trim();
    const prev = ITEMS.length;
    ITEMS = c ? ITEMS.filter(x=>x.course !== c) : [];
    if(ITEMS.length !== prev){
      notify();
      void persist();
    }
    return ITEMS.length;
  }

  function toSelectedItems(courseSlug){
    return list(courseSlug).map(item=>({
      id: item.item_id,
      source_type: sourceTypeOf(item.kind),
      blank_lines: clampBlank(item.blank_lines),
    }));
  }

  function subscribe(fn){
    if(typeof fn !== "function") return ()=>{};
    LISTENERS.add(fn);
    return ()=>LISTENERS.delete(fn);
  }

  function _resetForTest(initialItems){
    ITEMS = normalizeList(initialItems || []);
    INITIALIZED = true;
    READY_PROMISE = null;
  }

  if(typeof document !== "undefined"){
    document.addEventListener("folioforge:ui-prefs-loaded", ev=>{
      const prefs = ev && ev.detail;
      if(prefs && Array.isArray(prefs.exam_basket)){
        ITEMS = normalizeList(prefs.exam_basket);
        writeLocal(ITEMS);
        INITIALIZED = true;
        notify();
      }
    });
  }

  const api = {
    MAX_ITEMS,
    STORAGE_KEY,
    clampBlank,
    sourceTypeOf,
    itemKey,
    normalizeItem,
    normalizeList,
    init,
    list,
    count,
    has,
    add,
    addMany,
    remove,
    toggle,
    move,
    sortBySource,
    setBlankLines,
    setAllBlankLines,
    clear,
    toSelectedItems,
    subscribe,
    _resetForTest,
  };

  if(typeof window !== "undefined"){
    window.FolioForgeExamBasket = api;
  }
  if(typeof module !== "undefined" && module.exports){
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
