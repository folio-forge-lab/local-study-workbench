/* Study Pack · 统一题目/知识砖 IR 元信息徽标与「加入组卷篮」交互组件。 */
(function(){
  const KIND_LABELS = {
    definition: "定义",
    theorem: "定理",
    method: "方法",
    pitfall: "易错",
    example: "例题",
    exercise: "习题",
    question: "题库",
    code: "代码",
    note: "笔记",
    brick: "知识砖",
  };

  function hostF(){
    return (typeof window !== "undefined" && window.FolioForge) || null;
  }

  function escHtml(value){
    const F = hostF();
    if(F && typeof F.esc === "function") return F.esc(value == null ? "" : value);
    return String(value == null ? "" : value).replace(/[&<>"']/g,
      c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  }

  function basketApi(){
    return (typeof window !== "undefined" && window.FolioForgeExamBasket) || null;
  }

  function normalizeItem(raw, defaults){
    const basket = basketApi();
    if(basket && typeof basket.normalizeItem === "function"){
      const base = basket.normalizeItem(raw, defaults);
      if(!base) return null;
      const scope = String((raw && raw.exam_scope) || (defaults && defaults.exam_scope) || "")
        .trim().toLowerCase();
      return Object.assign({}, base, {exam_scope: scope});
    }
    if(!raw || typeof raw !== "object") return null;
    const def = defaults || {};
    const itemId = String(raw.item_id || raw.id || raw.question_id || raw.brick_id || "")
      .trim().slice(0, 120);
    if(!itemId) return null;
    const kind = String(raw.kind || raw.source_type || def.kind || "question")
      .trim().toLowerCase().slice(0, 40) || "question";
    return {
      item_id: itemId,
      kind: kind,
      course: String(raw.course || def.course || "").trim().slice(0, 80),
      title: String(raw.title || itemId).trim().slice(0, 200),
      source_stem: String(raw.source_stem || raw.lecture_stem || raw.stem || def.source_stem || "")
        .trim().slice(0, 120),
      blank_lines: Math.max(0, Math.min(8, Number(raw.blank_lines != null ? raw.blank_lines : 2) || 0)),
      exam_scope: String(raw.exam_scope || def.exam_scope || "").trim().toLowerCase(),
    };
  }

  function metaBadgesHtml(raw, defaults){
    const item = normalizeItem(raw, defaults);
    if(!item) return "";
    const parts = [];
    const kindLabel = KIND_LABELS[item.kind] || item.kind;
    if(kindLabel){
      parts.push(`<span class="badge slate">${escHtml(kindLabel)}</span>`);
    }
    if(item.source_stem){
      parts.push(`<span class="badge blue" title="来源讲次">${escHtml(item.source_stem)}</span>`);
    }
    if(item.exam_scope === "excluded"){
      parts.push(`<span class="sp-scope-warn" title="当前考纲标为 excluded，自选入卷会提示范围提醒">excluded 范围提醒</span>`);
    }
    return parts.join(" ");
  }

  function encodePayload(item){
    try{
      return escHtml(JSON.stringify({
        item_id: item.item_id,
        kind: item.kind,
        course: item.course,
        title: item.title,
        source_stem: item.source_stem,
        blank_lines: item.blank_lines,
        exam_scope: item.exam_scope || "",
      }));
    }catch(err){
      return "";
    }
  }

  function basketToggleHtml(raw, defaults, opts){
    const item = normalizeItem(raw, defaults);
    if(!item) return "";
    const basket = (opts && opts.basket) || basketApi();
    const inBasket = Boolean(basket && basket.has(item.course, item.item_id, item.kind));
    const cls = (opts && opts.className) || "btn small ghost";
    return `<button type="button" class="${escHtml(cls)} sp-basket-btn${inBasket ? " in-basket" : ""}"
      data-basket-toggle="${encodePayload(item)}"
      data-basket-course="${escHtml(item.course)}"
      data-basket-id="${escHtml(item.item_id)}"
      data-basket-kind="${escHtml(item.kind)}"
      aria-pressed="${inBasket ? "true" : "false"}">${inBasket ? "✓ 已在篮中" : "+ 加入组卷篮"}</button>`;
  }

  function syncButtons(root, basket){
    const container = root || (typeof document !== "undefined" ? document : null);
    const api = basket || basketApi();
    if(!container || !api) return;
    container.querySelectorAll("[data-basket-toggle]").forEach(btn=>{
      const inBasket = api.has(
        btn.dataset.basketCourse || "",
        btn.dataset.basketId || "",
        btn.dataset.basketKind || ""
      );
      btn.classList.toggle("in-basket", inBasket);
      btn.setAttribute("aria-pressed", inBasket ? "true" : "false");
      btn.textContent = inBasket ? "✓ 已在篮中" : "+ 加入组卷篮";
    });
  }

  function bindBasketButtons(root, resolver, basket){
    const container = root;
    const api = basket || basketApi();
    if(!container || !api) return;
    container.querySelectorAll("[data-basket-toggle]").forEach(btn=>{
      if(btn._spBasketBound) return;
      btn._spBasketBound = true;
      btn.addEventListener("click", ev=>{
        ev.preventDefault();
        ev.stopPropagation();
        let payload = null;
        if(typeof resolver === "function"){
          payload = resolver(btn);
        }
        if(!payload && btn.dataset.basketToggle){
          try{ payload = JSON.parse(btn.dataset.basketToggle); }catch(err){ payload = null; }
        }
        if(!payload) return;
        const res = api.toggle(payload);
        const F = hostF();
        if(!res.ok && res.reason === "limit"){
          if(F && typeof F.toast === "function") F.toast("组卷篮最多保存 100 道题");
          return;
        }
        syncButtons(container, api);
        if(F && typeof F.toast === "function"){
          F.toast(res.inBasket ? "已加入组卷篮" : "已从组卷篮移出");
        }
      });
    });
  }

  const mod = {
    KIND_LABELS,
    normalizeItem,
    metaBadgesHtml,
    basketToggleHtml,
    syncButtons,
    bindBasketButtons,
  };

  if(typeof window !== "undefined"){
    window.FolioForgeItemCard = mod;
  }
  if(typeof module !== "undefined" && module.exports){
    module.exports = mod;
  }
})();
