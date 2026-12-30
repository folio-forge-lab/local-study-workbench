/* Study Pack · 知识点速读器（按章/按节 · 快速过知识点）。
 * 独立模块：由 recall.js 按需加载并注入 bridge；读写 /api/drill/kp_digest、
 * /api/drill/kp_read_state、/api/drill/kp_read。专注模式以容器根类
 * .kp-reader-mode 隐藏今日冲刺 / 生成知识砖 / 课程胶囊 / 底部空壳复习卡。
 */
(function(){
  const F = window.FolioForge;
  if(!F) return;
  const RT = F.richText || {
    esc: v => F.esc(v == null ? "" : v),
    mdInline: t => (F.mdInline ? F.mdInline(t || "") : F.esc(t == null ? "" : t)),
    mdToHtml: s => (F.mdToHtml ? F.mdToHtml(s || "") : F.esc(s == null ? "" : s)),
    renderMath: el => { if(F.renderMath) F.renderMath(el); },
    sanitizeMathText: t => String(t == null ? "" : t),
    renderRichMd: null,
  };
  const esc = value => RT.esc(value == null ? "" : value);
  const sanitizeMathText = text => (typeof RT.sanitizeMathText === "function"
    ? RT.sanitizeMathText(text) : String(text == null ? "" : text));
  const GROUP_ORDER = ["definition", "theorem", "method", "pitfall", "example"];
  const GROUP_LABELS = {
    definition: "定义 / 基本概念", theorem: "定理 / 公式",
    method: "常用方法 / 步骤", pitfall: "易错点 / 考前暗示",
    example: "典型短例题",
  };
  const GROUP_IDX = ["一", "二", "三", "四", "五"];

  let bridge = null;
  const R = {
    active: false, slug: "", panel: null, from: "home",
    data: null, loading: false, error: "",
    sectionIndex: 0, viewMode: "compact",
    filterMode: "all", focusItemIdx: -1, helpOpen: false,
    revealed: {}, readState: {}, lastViewed: {},
    tocOpenMobile: false, token: 0, keybound: false,
    basketSubDone: false,
    scrollY: 0,
  };

  function isTypingTarget(target){
    if(!target) return false;
    const tag = String(target.tagName || "").toLowerCase();
    if(tag === "input" || tag === "textarea" || tag === "select" ||
       !!target.isContentEditable) return true;
    return Boolean(target.closest && target.closest("input, textarea, select, [contenteditable]"));
  }
  function hasOpenModal(){
    if(document.body.classList.contains("drawer-open")) return true;
    const m = document.getElementById("modal-mask");
    if(m && (m.classList.contains("show") || m.classList.contains("open"))) return true;
    return Boolean(document.querySelector(".nt-modal-mask"));
  }
  function currentSection(){
    const sections = (R.data && R.data.sections) || [];
    return sections[R.sectionIndex] || null;
  }
  function statusOf(sid){
    const status = R.readState[sid];
    return (status === "skimmed" || status === "flagged" || status === "unseen")
      ? status : (R.readState[sid] || "unseen");
  }
  function statusMeta(status){
    if(status === "skimmed") return {ico: "✓", label: "已过", cls: "skimmed"};
    if(status === "flagged") return {ico: "!", label: "待再看", cls: "flagged"};
    return {ico: "●", label: "待看", cls: "unseen"};
  }
  function fmtClock(sec){
    const value = Number(sec);
    if(!isFinite(value) || value < 0) return "";
    const h = Math.floor(value / 3600), m = Math.floor((value % 3600) / 60),
      s = Math.floor(value % 60);
    const pad = n => String(n).padStart(2, "0");
    return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }
  function mediaUrl(slug, file, startSec){
    if(!file) return "";
    let url = "/api/file?course=" + encodeURIComponent(slug) +
      "&root=media&path=" + encodeURIComponent(file);
    const sec = Number(startSec);
    if(isFinite(sec) && sec > 0) url += "#t=" + Math.floor(sec);
    return url;
  }
  function pageText(start, end){
    const a = Number(start || 0), b = Number(end || 0);
    if(!a) return "";
    if(!b || b <= a) return `p.${a}`;
    return `p.${a}–${b}`;
  }
  function safeKey(text){
    return String(text || "").replace(/[^A-Za-z0-9_#-]/g, "_");
  }

  /* ---------- 样式：专注模式 + 阅读版心 + 自测遮罩 ---------- */
  function ensureStyles(){
    if(document.getElementById("sp-kp-reader-style")) return;
    const style = document.createElement("style");
    style.id = "sp-kp-reader-style";
    style.textContent = `
      .panel.kp-reader-mode #sp-sprint-header,
      .panel.kp-reader-mode #sp-sprint-build,
      .panel.kp-reader-mode #sp-pills,
      .panel.kp-reader-mode #sp-recall-card{display:none !important}
      .panel.kp-reader-mode #sp-sprint{padding-top:2px}
      .kp-reader{max-width:1180px;margin:0 auto;min-width:0}
      .kp-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 12px;
        position:sticky;top:48px;z-index:6;background:var(--glass);backdrop-filter:blur(6px);
        border:1px solid var(--line);border-radius:14px;padding:8px 12px;margin-bottom:12px;box-shadow:var(--shadow)}
      .kp-head-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
      .kp-head-title{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
      .kp-head-title b{font-size:16px;line-height:1.35}
      .kp-head-sub{font-size:12px;color:var(--muted)}
      .kp-head-right{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-left:auto}
      .kp-seg{display:inline-flex;border:1px solid var(--line);border-radius:999px;padding:2px;background:var(--surface-subtle);gap:2px}
      .kp-seg button{border:0;background:transparent;border-radius:999px;padding:4px 11px;font:inherit;font-size:12.5px;cursor:pointer;color:var(--muted)}
      .kp-seg button.active{background:var(--blue);color:var(--accent-fg);font-weight:600}
      .kp-toc-toggle{display:none}
      .kp-layout{display:grid;grid-template-columns:236px minmax(0,1fr);gap:16px;align-items:start}
      .kp-layout.kp-single{grid-template-columns:minmax(0,1fr)}
      .kp-toc{position:sticky;top:149px;max-height:calc(100vh - 201px);overflow:auto;
        border:1px solid var(--line);border-radius:14px;background:var(--card);padding:8px;min-width:0}
      .kp-toc-head{display:flex;align-items:baseline;justify-content:space-between;gap:6px;padding:4px 6px 8px;border-bottom:1px dashed var(--line);margin-bottom:4px}
      .kp-toc-head b{font-size:13px}
      .kp-toc-item{display:flex;align-items:flex-start;gap:6px;width:100%;text-align:left;border:1px solid transparent;
        background:transparent;border-radius:10px;padding:7px 7px;cursor:pointer;font:inherit;font-size:12.5px;line-height:1.4;color:var(--text)}
      .kp-toc-item:hover{background:var(--hover-bg)}
      .kp-toc-item.active{background:var(--blue-soft);border-color:var(--blue-line);font-weight:600}
      .kp-toc-ico{flex:0 0 auto;width:15px;text-align:center;font-weight:700;font-size:12px}
      .kp-toc-item.skimmed .kp-toc-ico{color:var(--green)}
      .kp-toc-item.flagged .kp-toc-ico{color:var(--amber)}
      .kp-toc-item.unseen .kp-toc-ico{color:var(--muted)}
      .kp-toc-txt{flex:1 1 auto;min-width:0;overflow-wrap:anywhere}
      .kp-toc-sub{display:block;font-size:11px;color:var(--muted);font-weight:400;margin-top:1px}
      .kp-toc-extra{margin-top:8px;border-top:1px dashed var(--line);padding-top:6px}
      .kp-toc-extra>summary{cursor:pointer;font-size:12px;font-weight:650;color:var(--violet);padding:3px 4px}
      .kp-toc-extra-list{display:flex;flex-direction:column;gap:5px;margin-top:4px;max-height:320px;overflow:auto;padding-right:2px}
      .kp-toc-extra-item{font-size:11.5px;line-height:1.45;padding:4px 6px;border-radius:8px;background:var(--surface-subtle);overflow-wrap:anywhere}
      .kp-toc-extra-item b{display:block;font-size:12px;font-weight:600}
      .kp-toc-extra-item.covered b{color:var(--green)}
      .kp-toc-extra-item.gap b{color:var(--amber)}
      .kp-toc-extra-item span{color:var(--muted);font-size:11px}
      .kp-main{min-width:0}
      .kp-reading{max-width:880px;margin:0 auto;background:var(--card);border:1px solid var(--line);border-radius:16px;scroll-margin-top:161px;
        padding:18px 24px 20px;min-width:0}
      .kp-sec-head{border-bottom:1px solid var(--line);padding-bottom:12px;margin-bottom:6px}
      .kp-sec-title-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px}
      .kp-sec-title-row h2{margin:0;font-size:20px;line-height:1.35;letter-spacing:.01em}
      .kp-tag{display:inline-flex;align-items:center;gap:3px;font-size:11px;padding:1px 8px;border-radius:999px;border:1px solid var(--line);white-space:nowrap}
      .kp-tag.outscope{color:var(--muted);background:var(--surface-subtle);border-color:var(--line-2)}
      .kp-tag.dec{color:var(--amber);background:var(--amber-bg);border-color:var(--amber-line)}
      .kp-tag.skimmed{color:var(--green);background:var(--green-bg);border-color:var(--green-line)}
      .kp-tag.flagged{color:var(--amber);background:var(--amber-bg);border-color:var(--amber-line)}
      .kp-tag.unseen{color:var(--muted);background:var(--surface-subtle);border-color:var(--line)}
      .kp-sec-sub{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12.5px;color:var(--muted);margin-top:6px;line-height:1.55}
      .kp-tools{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:10px}
      .kp-tools .btn{flex:0 1 auto}
      .kp-drill-cta{border:1px solid var(--blue);background:var(--blue);color:var(--accent-fg);font-weight:600}
      .kp-drill-cta:hover{filter:brightness(.97)}
      .kp-kps-details{margin:10px 0 2px;border:1px dashed var(--line);border-radius:10px;padding:6px 10px;background:var(--surface-subtle)}
      .kp-kps-details>summary{cursor:pointer;font-size:12.5px;color:var(--muted)}
      .kp-chip-row{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}
      .kp-chip{display:inline-flex;align-items:center;gap:3px;font-size:11.5px;padding:2px 8px;border-radius:999px;border:1px solid var(--green-line);background:var(--green-bg);color:var(--green)}
      .kp-gapbox{margin:10px 0 4px;border:1px solid var(--amber-line);background:var(--amber-bg);border-radius:12px;padding:8px 12px}
      .kp-gapbox>summary{cursor:pointer;font-size:12.5px;font-weight:650;color:var(--amber);line-height:1.55;list-style:none}
      .kp-gapbox>summary::-webkit-details-marker{display:none}
      .kp-gapbox>summary::before{content:"▸ ";color:var(--amber)}
      .kp-gapbox[open]>summary::before{content:"▾ "}
      .kp-gapbox-title{font-size:12.5px;font-weight:650;color:var(--amber)}
      .kp-gap-list{display:flex;flex-direction:column;gap:4px;margin-top:6px;max-height:260px;overflow:auto;padding-right:4px}
      .kp-gap-item{font-size:12.5px;line-height:1.55;color:var(--text);overflow-wrap:anywhere}
      .kp-gap-item b{font-weight:600;color:var(--text)}
      .kp-gap-item em{font-style:normal;color:var(--amber);font-size:11.5px}
      .kp-group{margin-top:16px;min-width:0}
      .kp-group-title{display:flex;align-items:center;gap:8px;margin:0 0 4px;font-size:15px;letter-spacing:.02em}
      .kp-group-idx{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:6px;
        background:var(--blue-soft);color:var(--blue);font-size:11.5px;font-weight:700;flex:0 0 auto}
      .kp-group-count{font-size:11.5px;font-weight:500;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:0 7px}
      .kp-group[data-kp-group="theorem"] .kp-group-idx{background:var(--violet-bg);color:var(--violet)}
      .kp-group[data-kp-group="method"] .kp-group-idx{background:var(--teal-bg);color:var(--teal)}
      .kp-group[data-kp-group="pitfall"] .kp-group-idx{background:var(--amber-bg);color:var(--amber)}
      .kp-group[data-kp-group="example"] .kp-group-idx{background:var(--violet-bg);color:var(--violet)}
      .kp-item{padding:11px 0 12px;border-top:1px dashed var(--line);min-width:0}
      .kp-item:first-child{border-top:0}
      .kp-item-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:5px 8px}
      .kp-item-title{font-weight:650;font-size:15px;line-height:1.55;overflow-wrap:anywhere}
      .kp-item[data-group="pitfall"] .kp-item-title{color:var(--amber)}
      .kp-kp-tag{font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid var(--blue-line);background:var(--blue-soft);color:var(--blue);white-space:nowrap}
      .kp-item-meta{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:11.5px;color:var(--muted);margin:3px 0 5px;line-height:1.5}
      .kp-replay{border:1px dashed var(--line);background:var(--card);color:var(--muted);border-radius:999px;padding:0 7px;font:inherit;font-size:11px;cursor:pointer}
      .kp-replay:hover{color:var(--blue);border-color:var(--blue-line)}
      .kp-item-body,.kp-fold-body{min-width:0;max-width:100%;box-sizing:border-box;overflow-wrap:anywhere}
      .kp-md{font-size:15.5px;line-height:1.88;overflow-wrap:anywhere;min-width:0}
      .kp-md p{margin:8px 0;line-height:1.92}
      .kp-md ul,.kp-md ol{margin:6px 0;padding-left:1.35em}
      .kp-md li{line-height:1.85;margin:3px 0}
      .kp-md .katex{font-size:1.03em}
      .kp-md .math-block,.kp-md .katex-display{overflow-x:auto;overflow-y:hidden;max-width:100%;
        -webkit-overflow-scrolling:touch;padding:5px 2px;margin:.55em 0}
      .kp-md .katex-display{font-size:1.08em}
      .kp-conclusion{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:12px 0;padding:10px 14px;
        border:1px solid var(--blue-line);border-left:4px solid var(--blue);border-radius:10px;background:var(--blue-soft);
        max-width:100%;box-sizing:border-box;overflow-x:auto}
      .kp-conclusion-tag{flex:0 0 auto;font-size:11px;font-weight:700;letter-spacing:.08em;color:var(--blue);background:var(--card);border-radius:999px;padding:2px 8px}
      .kp-conclusion-math{flex:1 1 auto;min-width:0;overflow-x:auto;padding:2px 2px}
      .kp-conclusion-math .katex-display{margin:.15em 0}
      .kp-fold{margin:7px 0 0;border:1px dashed var(--line);border-radius:10px;padding:0;background:var(--surface-subtle);min-width:0}
      .kp-fold>summary{cursor:pointer;padding:7px 10px;font-size:13px;color:var(--blue);list-style:none;line-height:1.5}
      .kp-fold>summary::-webkit-details-marker{display:none}
      .kp-fold>summary::before{content:"▸ ";color:var(--blue)}
      .kp-fold[open]>summary::before{content:"▾ "}
      .kp-fold-body{padding:2px 12px 10px}
      .kp-fold.kp-example{background:var(--violet-bg);border-color:var(--violet-line)}
      .kp-fold.kp-example>summary{color:var(--violet)}
      .kp-fold.kp-example>summary::before{color:var(--violet)}
      .kp-mask{position:relative;border-radius:8px;min-width:0}
      .kp-mask-hint{display:none}
      .kp-quiz .kp-mask{cursor:pointer}
      .kp-quiz .kp-mask:not(.kp-revealed){min-height:54px;border:1px dashed var(--line-2);background:var(--surface-subtle);padding:25px 10px 8px}
      .kp-quiz .kp-mask:not(.kp-revealed) .kp-mask-body{filter:blur(7px);opacity:.34;user-select:none;pointer-events:none}
      .kp-quiz .kp-mask:not(.kp-revealed) .kp-mask-body *{pointer-events:none}
      .kp-quiz .kp-mask:not(.kp-revealed) .kp-mask-hint{display:inline-flex;position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
        align-items:center;gap:4px;padding:3px 11px;border-radius:999px;background:var(--card);border:1px solid var(--blue-line);
        color:var(--blue);font-size:12px;font-weight:600;white-space:nowrap;box-shadow:var(--shadow);pointer-events:none}
      .kp-quiz .kp-mask.kp-revealed{border:1px solid var(--green-line);padding:6px 8px;background:var(--card)}
      .kp-quiz .kp-mask.kp-revealed::before{content:"已揭晓";display:inline-block;font-size:10.5px;color:var(--green);border:1px solid var(--green-line);
        border-radius:999px;padding:0 7px;margin-bottom:4px;background:var(--green-bg)}
      .kp-footer{max-width:880px;margin:12px auto 0;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;
        border:1px solid var(--line);border-radius:14px;background:var(--card);padding:9px 12px}
      .kp-footer .btn{flex:0 1 auto}
      .kp-footer-keys{flex:1 1 100%;font-size:11px;color:var(--faint,#64748b);line-height:1.5}
      .kp-empty-gap{border:1px solid var(--amber-line);background:var(--amber-bg);border-radius:12px;padding:12px 14px;margin:12px 0;color:var(--text);line-height:1.7}
      .kp-loader{padding:26px 10px;text-align:center;color:var(--muted)}
      .kp-prog-wrap{width:100%;display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding-top:6px;border-top:1px dashed var(--line);margin-top:4px}
      .kp-prog-track{flex:1 1 160px;height:7px;background:var(--soft);border-radius:999px;overflow:hidden;min-width:120px}
      .kp-prog-track>i{display:block;height:100%;background:linear-gradient(90deg,var(--blue),var(--green));border-radius:999px;transition:width .2s ease}
      .kp-item-focus{outline:2px solid var(--blue);outline-offset:3px;border-radius:10px;background:var(--blue-soft)}
      .kp-kbd-popover{margin:0 0 12px;padding:10px 14px;border:1px solid var(--blue-line);border-radius:12px;background:var(--blue-soft);font-size:12.5px;line-height:1.7;color:var(--text);display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px}
      .kp-kbd-popover kbd{display:inline-block;padding:1px 6px;border:1px solid var(--blue-line);border-radius:5px;background:var(--card);font-family:var(--mono,monospace);font-size:11px;color:var(--blue)}
      .kp-tb-row{display:flex;gap:10px;padding:5px 0;border-bottom:1px dashed var(--line);font-size:13.5px;line-height:1.6}
      .kp-tb-row b{flex:0 0 84px;color:var(--muted);font-weight:600}
      .kp-lecture-row{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:7px 0}
      .kp-lecture-row .kp-lecture-title{font-weight:600;margin-bottom:4px}
      @media (max-width:900px){
        .kp-layout{grid-template-columns:minmax(0,1fr);gap:10px}
        .kp-toc{display:none;position:static;max-height:none}
        .kp-reader.kp-toc-open .kp-toc{display:block}
        .kp-toc-toggle{display:inline-flex}
        .kp-head{position:static}
        .kp-reading{padding:14px 14px 16px;border-radius:14px;scroll-margin-top:66px}
        .kp-sec-title-row h2{font-size:18px}
      }
      @media (max-width:640px){
        .kp-head{padding:7px 9px;border-radius:12px}
        .kp-head-title b{font-size:14.5px}
        .kp-head-right{gap:4px}
        .kp-seg button{padding:3px 9px;font-size:12px}
        .kp-tools .btn{flex:1 1 auto;justify-content:center}
        .kp-footer .btn{flex:1 1 40%;justify-content:center}
        .kp-md{font-size:15px}
        .kp-conclusion{padding:8px 10px;gap:6px}
      }
    `;
    document.head.appendChild(style);
  }

  /* ---------- Markdown / KaTeX 富渲染（复用宿主 window.F.richText） ---------- */
  function renderRichMd(el, md){
    if(!el) return;
    if(typeof RT.renderRichMd === "function"){
      RT.renderRichMd(el, md, {conclusionClass: "kp-conclusion", sanitize: true, promoteDisplay: true, normalizeBlocks: true});
      return;
    }
    el.innerHTML = RT.mdToHtml(md || "");
    RT.renderMath(el);
  }

  /* ---------- 渲染：头部 / 目录 / 小节 / 条目 / 底栏 ---------- */
  function loadingHtml(){
    return `<div class="kp-reader" data-kp-reader><div class="kp-loader">知识点精要加载中…</div></div>`;
  }
  function errorHtml(message){
    return `<div class="kp-reader" data-kp-reader>
      <div class="kp-head"><div class="kp-head-left">
        <button class="btn small ghost" data-kp-exit>← 返回教材目录</button></div></div>
      <div class="sprint-card"><div class="empty">${esc(message || "加载失败")}</div></div></div>`;
  }
  function sectionItemMastery(item){
    const raw = String((item && (item.status || item.mastery_status)) || "").toLowerCase();
    return raw;
  }
  function itemMatchesFilter(item, sec){
    if(R.filterMode === "all") return true;
    const m = sectionItemMastery(item);
    const sStatus = sec ? statusOf(sec.section_id) : "unseen";
    if(R.filterMode === "unread"){
      if(m === "green") return false;
      if(!m && sStatus === "skimmed") return false;
      return true;
    }
    if(R.filterMode === "weak"){
      if(m === "red" || m === "yellow") return true;
      if(sStatus === "flagged") return true;
      if(item && item.group === "pitfall") return true;
      const wrongOpen = Number(((sec && sec.practice) || {}).wrong_open || 0);
      return wrongOpen > 0 && m !== "green";
    }
    return true;
  }
  function headHtml(data, sections){
    const sec = currentSection();
    const chapter = data.chapter || {};
    const title = (chapter.display_title || (sec && sec.chapter_title) || "知识点速读");
    const skimmed = sections.filter(s=>statusOf(s.section_id) === "skimmed").length;
    const pct = sections.length ? Math.round(skimmed / sections.length * 100) : 0;
    const scopeLabel = data.scope === "chapter"
      ? `整章连读 · ${sections.length} 节 · 已过 ${skimmed}/${sections.length}`
      : "单节速读";
    const outTag = chapter.is_out_of_scope || (sec && sec.out_of_scope)
      ? `<span class="kp-tag outscope">范围外/略讲 · 供查阅</span>` : "";
    return `<div class="kp-head">
      <div class="kp-head-left">
        <button class="btn small ghost" data-kp-exit title="Esc 返回教材目录树">← 返回教材目录</button>
        <div class="kp-head-title">
          <b>${esc(title)}</b>
          <span class="kp-head-sub">${esc(scopeLabel)}</span>
          ${outTag}
        </div>
      </div>
      <div class="kp-head-right">
        <div class="kp-seg" role="group" aria-label="知识点筛选" data-kp-filter-group>
          <button type="button" data-kp-filter="all" class="${R.filterMode === "all" ? "active" : ""}">全部</button>
          <button type="button" data-kp-filter="unread" class="${R.filterMode === "unread" ? "active" : ""}">仅未读</button>
          <button type="button" data-kp-filter="weak" class="${R.filterMode === "weak" ? "active" : ""}">仅薄弱或错题</button>
        </div>
        <div class="kp-seg" role="group" aria-label="阅读模式">
          <button type="button" data-kp-viewmode="compact" class="${R.viewMode === "compact" ? "active" : ""}">精简速览</button>
          <button type="button" data-kp-viewmode="quiz" class="${R.viewMode === "quiz" ? "active" : ""}">自测遮罩</button>
        </div>
        <button type="button" class="btn small ghost" data-kp-help-toggle title="快捷键帮助 (?)">?</button>
        ${data.scope === "chapter" ? `<button class="btn small ghost kp-toc-toggle" data-kp-toc-toggle>${R.tocOpenMobile ? "收起目录 ▴" : "目录 ▾"}</button>` : ""}
      </div>
      <div class="kp-prog-wrap">
        <span class="meta">章节进度 ${skimmed}/${sections.length || 1} 节（${pct}%）</span>
        <div class="kp-prog-track" aria-label="阅读进度 ${pct}%"><i style="width:${pct}%"></i></div>
      </div>
    </div>
    ${R.helpOpen ? `<div class="kp-kbd-popover" id="kp-kbd-help">
      <span><kbd>j</kbd>/<kbd>↓</kbd> 下一条</span>
      <span><kbd>k</kbd>/<kbd>↑</kbd> 上一条</span>
      <span><kbd>←</kbd>/<kbd>→</kbd> 切节</span>
      <span><kbd>Space</kbd> 揭晓/收起遮罩</span>
      <span><kbd>m</kbd> 标记已过</span>
      <span><kbd>b</kbd> 加入/移出组卷篮</span>
      <span><kbd>s</kbd> 自测遮罩模式</span>
      <span><kbd>?</kbd> 关闭提示</span>
    </div>` : ""}`;
  }
  function extraKpsHtml(){
    const extra = (R.data && R.data.chapter_extra_kps) || [];
    if(!extra.length) return "";
    return `<details class="kp-toc-extra" ${extra.length <= 6 ? "open" : ""}>
      <summary>本章其它要点 ${extra.length}</summary>
      <div class="kp-toc-extra-list">${extra.map(kp=>{
        const ico = kp.covered ? "✓" : "○";
        const cls = kp.covered ? "covered" : "gap";
        return `<div class="kp-toc-extra-item ${cls}" title="${esc(kp.gap_reason || kp.anchor || "")}">
          <b>${ico} ${esc(sanitizeMathText(kp.name))}</b>
          <span>${esc(kp.anchor || "")}</span>
        </div>`;
      }).join("")}</div>
    </details>`;
  }
  function tocHtml(sections){
    const rows = sections.map((sec, idx)=>{
      const status = statusOf(sec.section_id);
      const meta = statusMeta(status);
      const page = pageText(sec.printed_page_start, sec.printed_page_end);
      return `<button type="button" class="kp-toc-item ${idx === R.sectionIndex ? "active" : ""} ${meta.cls}"
          data-kp-goto="${idx}">
        <span class="kp-toc-ico" aria-label="${esc(meta.label)}">${meta.ico}</span>
        <span class="kp-toc-txt">${esc(sec.display_title || sec.title)}
          <span class="kp-toc-sub">${esc(page || "")}${page ? " · " : ""}${Number(sec.kp_covered || 0)}/${Number(sec.kp_total || 0)} 要点${sec.out_of_scope ? " · 范围外" : ""}</span>
        </span>
      </button>`;
    }).join("");
    const skimmed = sections.filter(s=>statusOf(s.section_id) === "skimmed").length;
    const flagged = sections.filter(s=>statusOf(s.section_id) === "flagged").length;
    return `<aside class="kp-toc" aria-label="本章小节目录">
      <div class="kp-toc-head"><b>本章小节目录</b>
        <span class="meta">已过 ${skimmed}/${sections.length}${flagged ? ` · 待看 ${flagged}` : ""}</span></div>
      ${rows}
      ${extraKpsHtml()}
    </aside>`;
  }
  function ensureSharedBasket(cb){
    if(window.FolioForgeExamBasket && window.FolioForgeItemCard){
      window.FolioForgeExamBasket.init().catch(()=>{});
      if(cb) cb();
      return Promise.resolve();
    }
    if(!window.__spSharedModulesPromise){
      const ver = F && typeof F.pluginAssetVer === "function" ? F.pluginAssetVer("2.2.0") : "2.2.0";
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
  function kpBasketItem(item, slug, sec){
    const lec = (item && item.lecture) || {};
    return {
      item_id: item && item.brick_id,
      kind: (item && item.group) || "brick",
      course: slug || R.slug || "",
      title: (item && (item.title || item.brick_id)) || "",
      source_stem: lec.stem || (item && item.lecture_stem) || "",
      exam_scope: (sec && sec.out_of_scope) ? "excluded" : "core",
    };
  }
  function itemMetaHtml(item, slug, sec){
    const lecture = item.lecture || {};
    const video = item.video || {};
    const ts = String(video.timestamp_label || "").trim() || fmtClock(video.start_sec);
    const replay = mediaUrl(slug, video.original_name, video.start_sec);
    const parts = [`<span class="kp-anchor">${esc(item.anchor || "")}</span>`];
    if(replay && ts){
      parts.push(`<button type="button" class="kp-replay" data-kp-replay="${esc(replay)}" title="回放定位">▶ 回放 ${esc(ts)}</button>`);
    }
    if(item.kp_name){
      parts.push(`<span class="kp-kp-tag" title="匹配到该要点的知识砖">要点 · ${esc(sanitizeMathText(item.kp_name))}</span>`);
    }
    const cardMod = window.FolioForgeItemCard;
    if(cardMod){
      parts.push(cardMod.basketToggleHtml(kpBasketItem(item, slug, sec), null, {className: "kp-replay"}));
    }
    return `<div class="kp-item-meta">${parts.join("")}</div>`;
  }
  function maskWrapper(item, bodyHtml, secId){
    const group = item.group;
    const coreFormula = /\\boxed\s*\{/.test(String(item.body_md || ""));
    const masked = group === "theorem" || group === "pitfall" || coreFormula;
    const key = safeKey(secId + "|" + item.brick_id);
    if(!masked){
      return `<div class="kp-item-body kp-md" data-kp-body-key="${esc(item.brick_id)}">${bodyHtml}</div>`;
    }
    const revealed = !!R.revealed[key];
    return `<div class="kp-mask ${revealed ? "kp-revealed" : ""}" data-kp-mask="${esc(key)}"
        role="button" tabindex="0" aria-label="自测遮罩，点击揭晓">
      <span class="kp-mask-hint">点击揭晓</span>
      <div class="kp-mask-body kp-md" data-kp-body-key="${esc(item.brick_id)}">${bodyHtml}</div>
    </div>`;
  }
  function itemHtml(item, secId, sec){
    const group = item.group;
    const key = safeKey(secId + "|" + item.brick_id);
    const title = esc(sanitizeMathText(item.title || ""));
    if(group === "example"){
      return `<details class="kp-fold kp-example" data-kp-item="${esc(item.brick_id)}">
        <summary>展开例题：<span class="kp-fold-title">${title}</span></summary>
        <div class="kp-fold-body">
          ${itemMetaHtml(item, R.slug, sec)}
          <div class="kp-md" data-kp-body-key="${esc(item.brick_id)}"></div>
        </div>
      </details>`;
    }
    const proof = item.proof_md
      ? `<details class="kp-fold kp-proof">
          <summary>展开证明思路</summary>
          <div class="kp-fold-body kp-md" data-kp-proof-key="${esc(item.brick_id)}"></div>
        </details>` : "";
    return `<div class="kp-item" data-group="${esc(group)}" data-kp-item="${esc(item.brick_id)}">
      <div class="kp-item-head"><span class="kp-item-title">${title}</span></div>
      ${itemMetaHtml(item, R.slug, sec)}
      ${maskWrapper(item, "", secId)}
      ${proof}
    </div>`;
  }
  function sectionMainHtml(sec, sections){
    const slug = R.slug;
    const status = statusOf(sec.section_id);
    const title = esc(sec.display_title || sec.title || "");
    const printed = pageText(sec.printed_page_start, sec.printed_page_end);
    const physical = pageText(sec.physical_page_start, sec.physical_page_end);
    const offset = Number(sec.page_offset || 0);
    const offsetText = offset ? `（偏移 ${offset > 0 ? "+" : ""}${offset}）` : "";
    const practice = sec.practice || {};
    const gapKps = sec.gap_kps || [];
    const allKps = sec.kps || [];
    const coveredKps = allKps.filter(kp=>kp.covered);
    const groups = sec.groups || [];
    const itemCount = Number(sec.item_count || 0);
    const outlineDetails = coveredKps.length
      ? `<details class="kp-kps-details">
          <summary>✓ 已对上知识砖的要点 ${coveredKps.length}/${Number(sec.kp_total || 0)}（点击展开清单）</summary>
          <div class="kp-chip-row">${coveredKps.map(kp=>
            `<span class="kp-chip" title="${esc(kp.anchor || "")}">✓ ${esc(sanitizeMathText(kp.name))}</span>`).join("")}</div>
        </details>` : "";
    const gapBox = gapKps.length
      ? `<details class="kp-gapbox" ${gapKps.length <= 2 ? "open" : ""}>
          <summary>诚实缺口 · ${gapKps.length} 个考点暂未匹配到可核验知识砖（不编造、不硬凑）· 点击${gapKps.length <= 2 ? "收起" : "展开"}锚点</summary>
          <div class="kp-gap-list">${gapKps.map(kp=>
            `<div class="kp-gap-item"><b>○ ${esc(sanitizeMathText(kp.name))}</b> · <em>${esc(kp.anchor || "")}</em></div>`).join("")}</div>
        </details>` : "";
    const statusMetaInfo = statusMeta(status);
    const practiceBits = [];
    if(Number(practice.practice_total || 0) || Number(practice.answer_total || 0)){
      practiceBits.push(`练习题 ${Number(practice.answer_total || 0)}/${Number(practice.practice_total || 0)} 有解答`);
    }
    if(Number(practice.exam_core_count || 0) || Number(practice.exam_count || 0)){
      practiceBits.push(`真题 ${Number(practice.exam_core_count || 0)}/${Number(practice.exam_count || 0)}`);
    }
    const drillDisabled = !!sec.out_of_scope || Number(practice.practice_total || 0) <= 0;
    let groupsHtml = "";
    if(itemCount > 0){
      const filteredGroups = groups.map(group=>{
        const filteredItems = (group.items || []).filter(item=>itemMatchesFilter(item, sec));
        return Object.assign({}, group, {items: filteredItems, count: filteredItems.length});
      }).filter(g=>g.count > 0);
      groupsHtml = filteredGroups.map((group)=>{
        const list = (group.items || []).map(item=>itemHtml(item, sec.section_id, sec)).join("");
        const gi = GROUP_ORDER.indexOf(group.key);
        return `<section class="kp-group" data-kp-group="${esc(group.key)}">
          <h3 class="kp-group-title"><span class="kp-group-idx">${GROUP_IDX[gi >= 0 ? gi : 0]}</span>
            ${esc(GROUP_LABELS[group.key] || group.label || group.key)}
            <span class="kp-group-count">${Number(group.count || 0)}</span></h3>
          ${list}
        </section>`;
      }).join("") || `<div class="empty">当前筛选下本节暂无匹配条目；可切回「全部」或按 ←/→ 切换小节。</div>`;
    }else{
      const note = sec.gap_note || "本节暂无匹配到可核验的知识砖，已诚实标为缺口。";
      groupsHtml = `<div class="kp-empty-gap">${esc(note)}</div>`;
    }
    return `<div class="kp-reading" data-kp-section="${esc(sec.section_id)}">
      <div class="kp-sec-head">
        <div class="kp-sec-title-row">
          <h2>${title}</h2>
          ${sec.out_of_scope ? `<span class="kp-tag outscope">范围外/略讲 · 供查阅</span>` : ""}
          ${sec.has_december_lecture ? `<span class="kp-tag dec">含 12 月讲义</span>` : ""}
          <span class="kp-tag ${statusMetaInfo.cls}">${statusMetaInfo.ico} ${statusMetaInfo.label}</span>
        </div>
        <div class="kp-sec-sub">
          ${printed ? `<span>教材 ${esc(printed)}</span>` : ""}
          ${physical ? `<span>PDF 物理页 ${esc(physical.replace("p.", ""))}${esc(offsetText)}</span>` : ""}
          <span>${Number(sec.kp_covered || 0)}/${Number(sec.kp_total || 0)} 个要点已对上砖${gapKps.length ? ` · ${gapKps.length} 处缺口` : ""}</span>
          ${practiceBits.length ? `<span>${esc(practiceBits.join(" · "))}</span>` : ""}
        </div>
        <div class="kp-tools">
          <button type="button" class="btn small" data-kp-textbook>打开教材 ${esc(printed || "p.?")}</button>
          <button type="button" class="btn small" data-kp-cheatsheet>精简 CheatSheet</button>
          <button type="button" class="btn small" data-kp-lecture>回放 / 讲义原文${(sec.lecture_anchors || []).length ? `（${(sec.lecture_anchors || []).length}）` : ""}</button>
          <button type="button" class="btn small kp-drill-cta" data-kp-drill
            ${drillDisabled ? `disabled title="${sec.out_of_scope ? "范围外/略讲，未开放快速练习" : "本节暂无练习题目"}"` : ""}>刷本节对应题 →</button>
        </div>
        ${outlineDetails}
        ${gapBox}
      </div>
      ${groupsHtml}
    </div>`;
  }
  function footerHtml(sec, sections){
    const idx = R.sectionIndex;
    const hasPrev = idx > 0;
    const hasNext = idx < sections.length - 1;
    const status = statusOf(sec.section_id);
    const out = !!sec.out_of_scope;
    const disabled = out ? "disabled" : "";
    const flagLabel = status === "flagged" ? "! 待回头看（再点取消）" : "标为待回头看";
    return `<div class="kp-footer">
      <button type="button" class="btn small" data-kp-prev ${hasPrev ? "" : "disabled"}>← 上一节</button>
      <button type="button" class="btn small primary" data-kp-mark-next ${disabled}>${hasNext ? "标记已过并下一节" : "标记本节已过"}</button>
      <button type="button" class="btn small" data-kp-flag ${disabled}>${flagLabel}</button>
      ${out ? `<span class="meta">范围外/略讲 · 供查阅，默认不计入主线进度</span>` : ""}
      <span class="kp-footer-keys">快捷键：←/→ 切节 · j/k 或 ↓/↑ 移项 · Space 揭晓/收起 · m 标记已过 · b 入篮 · s 自测遮罩 · ? 帮助 · Esc 返回</span>
    </div>`;
  }
  function render(panel){
    const box = panel && panel.querySelector("#sp-sprint");
    if(!box) return;
    if(R.loading){
      box.innerHTML = loadingHtml();
      return;
    }
    if(R.error){
      box.innerHTML = errorHtml(R.error);
      bind(panel, box);
      return;
    }
    const data = R.data || {};
    const sections = data.sections || [];
    const sec = currentSection();
    const chapterClass = data.scope === "section" ? "kp-single" : "";
    const quizClass = R.viewMode === "quiz" ? "kp-quiz" : "";
    const tocClass = R.tocOpenMobile ? "kp-toc-open" : "";
    box.innerHTML = `<div class="kp-reader ${quizClass} ${tocClass}" data-kp-reader>
      ${headHtml(data, sections)}
      <div class="kp-layout ${chapterClass}">
        ${data.scope === "chapter" ? tocHtml(sections) : ""}
        <div class="kp-main">${sec ? sectionMainHtml(sec, sections) : `<div class="empty">暂无教材小节。</div>`}</div>
      </div>
      ${sec ? footerHtml(sec, sections) : ""}
    </div>`;
    if(sec){
      const itemMap = {};
      (sec.groups || []).forEach(group=>{
        (group.items || []).forEach(item=>{ itemMap[item.brick_id] = item; });
      });
      box.querySelectorAll("[data-kp-body-key]").forEach(el=>{
        const item = itemMap[el.dataset.kpBodyKey];
        if(item) renderRichMd(el, item.body_md || "");
      });
      box.querySelectorAll("[data-kp-proof-key]").forEach(el=>{
        const item = itemMap[el.dataset.kpProofKey];
        if(item) renderRichMd(el, item.proof_md || "");
      });
      applyItemFocusClass(box);
    }
    RT.renderMath(box);
    ensureSharedBasket(()=>{
      const cardMod = window.FolioForgeItemCard;
      const basket = window.FolioForgeExamBasket;
      if(!cardMod || !basket) return;
      /* 无条目或筛选为空时不能递归重渲染，否则空小节会栈溢出 */
      if(sec && box.querySelector("[data-kp-item]") && !box.querySelector("[data-basket-toggle]") && box.dataset.kpBasketRetry !== "1"){
        box.dataset.kpBasketRetry = "1";
        render(panel);
        return;
      }
      box.dataset.kpBasketRetry = "";
      cardMod.bindBasketButtons(box, null, basket);
      cardMod.syncButtons(box, basket);
    });
    bind(panel, box);
  }

  /* ---------- 交互：切节 / 标记 / 工具链接 / 快捷键 ---------- */
  function scrollTop(){
    const box = R.panel && R.panel.querySelector("#sp-sprint");
    const target = box && (box.querySelector(".kp-reading") || box.querySelector(".kp-reader"));
    if(target && target.scrollIntoView) target.scrollIntoView({block: "start"});
    else if(window.scrollTo) window.scrollTo(0, 0);
  }
  async function postRead(sectionId, status, viewed){
    const payload = {course: R.slug, section_id: sectionId};
    if(status) payload.status = status;
    if(viewed === false) payload.viewed = false;
    try{
      const res = await F.api("/api/drill/kp_read", {
        method: "POST", body: JSON.stringify(payload)});
      if(res && res.read_status) R.readState[sectionId] = res.read_status;
      if(res && res.last_viewed) R.lastViewed = res.last_viewed;
      return res;
    }catch(err){
      F.toast(err.message || "保存阅读进度失败");
      return null;
    }
  }
  function recordView(sec){
    if(!sec) return;
    postRead(sec.section_id, "", true);
  }
  function goSection(index, opts){
    opts = opts || {};
    const sections = (R.data && R.data.sections) || [];
    if(!sections.length) return;
    const idx = Math.max(0, Math.min(sections.length - 1, Number(index) || 0));
    R.sectionIndex = idx;
    R.tocOpenMobile = false;
    render(R.panel);
    if(opts.scroll !== false) scrollTop();
    recordView(sections[idx]);
  }
  async function markCurrent(status){
    const sec = currentSection();
    if(!sec) return;
    if(sec.out_of_scope){
      F.toast("范围外/略讲仅作查阅，不计入主线进度");
      return;
    }
    const res = await postRead(sec.section_id, status, true);
    if(!res) return;
    return res;
  }
  async function markAndNext(){
    const sec = currentSection();
    if(!sec) return;
    if(sec.out_of_scope){
      F.toast("范围外/略讲仅作查阅，不计入主线进度");
      return;
    }
    const sections = (R.data && R.data.sections) || [];
    const res = await markCurrent("skimmed");
    if(!res) return;
    F.toast("已标记本节已过");
    if(R.sectionIndex < sections.length - 1){
      goSection(R.sectionIndex + 1);
    }else{
      render(R.panel);
      scrollTop();
    }
  }
  async function toggleFlag(){
    const sec = currentSection();
    if(!sec) return;
    if(sec.out_of_scope){
      F.toast("范围外/略讲仅作查阅，不计入主线进度");
      return;
    }
    const next = statusOf(sec.section_id) === "flagged" ? "unseen" : "flagged";
    const res = await markCurrent(next);
    if(!res) return;
    F.toast(next === "flagged" ? "已标为待回头看" : "已取消待回头看");
    render(R.panel);
  }
  function openTextbook(sec){
    const data = R.data || {};
    const link = sec.textbook_link || {};
    const printed = pageText(link.printed_page_start, link.printed_page_end);
    const physical = pageText(link.physical_page_start, link.physical_page_end);
    const title = "打开教材 · 印刷页 " + (printed || "p.?");
    if(link.pdf_url && typeof F.openPdf === "function"){
      const target = link.pdf_url + "#page=" + Number(link.physical_page_start || 1);
      F.openPdf(target, title);
      return;
    }
    const offset = Number(link.page_offset || 0);
    const offsetText = offset ? `（印刷页 = 物理页 ${offset > 0 ? "+" : ""}${offset}）` : "";
    const html = `<div class="kp-tb-drawer">
      <div class="kp-tb-row"><b>教材</b><span>${esc(link.title || (data.textbook || {}).title || "未登记")}</span></div>
      <div class="kp-tb-row"><b>印刷页</b><span>${esc(printed || "未知")}</span></div>
      <div class="kp-tb-row"><b>PDF 物理页</b><span>${esc(physical || "未知")} ${esc(offsetText)}</span></div>
      <div class="kp-tb-row"><b>页码核验</b><span>${link.offset_verified ? "偏移已核验" : "偏移未核验"}</span></div>
      <div class="kp-tb-row"><b>教材文件</b><span>${esc(link.pdf_file || "未登记")}</span></div>
      <div class="meta" style="margin-top:8px;line-height:1.7">
        宿主 PDF 阅读器未挂载教材原文件直链：请在本机教材库打开该 PDF 并跳至物理页
        ${esc(String(link.physical_page_start || "?"))}${link.physical_page_end && link.physical_page_end !== link.physical_page_start ? "–" + esc(String(link.physical_page_end)) : ""}。
      </div>
      <div class="actions" style="margin-top:10px">
        <button type="button" class="btn small primary" id="kp-tb-open-comp">打开讲义 / 合订本入口</button>
      </div>
    </div>`;
    if(F.openDrawer) F.openDrawer(title, html);
    const btn = document.getElementById("kp-tb-open-comp");
    if(btn) btn.onclick = ()=>{
      if(bridge && bridge.openCompendiumsDrawer) bridge.openCompendiumsDrawer(R.slug);
    };
  }
  function openCheatsheet(){
    const data = R.data || {};
    const sheet = data.cheatsheet || {};
    if(sheet.md_available && bridge && bridge.openCheatsheet){
      bridge.openCheatsheet(R.panel, R.slug);
      return;
    }
    if(sheet.pdf_available && sheet.pdf_url && typeof F.openPdf === "function"){
      F.openPdf(sheet.pdf_url, sheet.title || "精简 CheatSheet");
      return;
    }
    if(bridge && bridge.openCompendiumsDrawer){
      bridge.openCompendiumsDrawer(R.slug);
      return;
    }
    F.toast("精简 CheatSheet 暂不可用");
  }
  function openLectures(sec){
    const anchors = sec.lecture_anchors || [];
    const title = "回放 / 讲义原文 · " + (sec.display_title || sec.title || "");
    const rows = anchors.map(row=>{
      const video = row.video || {};
      const ts = String(video.timestamp_label || "").trim() || fmtClock(video.start_sec);
      const replay = mediaUrl(R.slug, video.original_name, video.start_sec);
      return `<div class="kp-lecture-row">
        <div class="kp-lecture-title">${esc(row.date || "")} · ${esc(row.title || "")}</div>
        <div class="meta">${row.brick_nos && row.brick_nos.length ? "砖号：" + esc(row.brick_nos.slice(0, 6).join("、")) : ""}</div>
        <div class="actions" style="margin-top:6px">
          ${row.stem ? `<button type="button" class="btn small" data-kp-open-lecture="${esc(R.slug)}|${esc(row.stem)}">讲义原文</button>` : ""}
          ${replay ? `<button type="button" class="btn small ghost" data-kp-open-replay="${esc(replay)}">回放定位${ts ? " " + esc(ts) : ""}</button>` : ""}
        </div>
      </div>`;
    }).join("");
    const html = rows || `<div class="empty">本节暂无关联讲次锚点。</div>`;
    if(F.openDrawer) F.openDrawer(title, html);
    document.querySelectorAll("[data-kp-open-lecture]").forEach(btn=>{
      btn.onclick = ()=>{ if(F.openLecture) F.openLecture(btn.dataset.kpOpenLecture); };
    });
    document.querySelectorAll("[data-kp-open-replay]").forEach(btn=>{
      btn.onclick = ()=>window.open(btn.dataset.kpOpenReplay, "_blank", "noopener");
    });
  }
  async function goDrill(sec){
    if(!sec) return;
    if(sec.out_of_scope || sec.scope === "excluded" || sec.scope === "out_of_scope"){
      F.toast("该节属于范围外/略讲，未开放快速练习");
      return;
    }
    const panel = R.panel, slug = R.slug;
    if(bridge && bridge.currentDrillSection && bridge.currentDrillSection() === sec.section_id){
      closeReader(panel);
      return;
    }
    closeReaderDom();
    let ok = false;
    if(bridge && bridge.startDrill){
      ok = await bridge.startDrill(panel, slug, {
        section_id: sec.section_id, count: 6});
    }
    if(!ok){
      if(typeof bridge.restore === "function") bridge.restore(panel, slug, {from: "home"});
      open(panel, slug, {section_id: sec.section_id, from: R.from});
    }
  }
  function visibleItems(box){
    const root = box || (R.panel && R.panel.querySelector("#sp-sprint"));
    if(!root) return [];
    return Array.from(root.querySelectorAll("[data-kp-item]"));
  }
  function applyItemFocusClass(box, shouldScroll){
    const items = visibleItems(box);
    if(!items.length){
      R.focusItemIdx = -1;
      return null;
    }
    if(R.focusItemIdx >= items.length) R.focusItemIdx = items.length - 1;
    items.forEach((el, idx)=>{
      el.classList.toggle("kp-item-focus", idx === R.focusItemIdx);
    });
    const activeEl = R.focusItemIdx >= 0 ? items[R.focusItemIdx] : null;
    if(shouldScroll && activeEl && activeEl.scrollIntoView){
      try{ activeEl.scrollIntoView({block: "nearest", behavior: "smooth"}); }
      catch(e){ activeEl.scrollIntoView(); }
    }
    return activeEl;
  }
  function stepFocusItem(delta){
    const items = visibleItems();
    const sections = (R.data && R.data.sections) || [];
    if(!items.length){
      if(delta > 0 && R.sectionIndex < sections.length - 1) goSection(R.sectionIndex + 1);
      else if(delta < 0 && R.sectionIndex > 0) goSection(R.sectionIndex - 1);
      return;
    }
    if(R.focusItemIdx < 0){
      R.focusItemIdx = delta >= 0 ? 0 : items.length - 1;
    }else{
      const next = R.focusItemIdx + delta;
      if(next >= items.length){
        if(R.sectionIndex < sections.length - 1){
          R.focusItemIdx = 0;
          goSection(R.sectionIndex + 1);
          return;
        }
        R.focusItemIdx = items.length - 1;
      }else if(next < 0){
        if(R.sectionIndex > 0){
          R.focusItemIdx = 0;
          goSection(R.sectionIndex - 1);
          return;
        }
        R.focusItemIdx = 0;
      }else{
        R.focusItemIdx = next;
      }
    }
    applyItemFocusClass(null, true);
  }
  function findItemSpecById(brickId){
    const sec = currentSection();
    if(!sec) return null;
    for(const group of (sec.groups || [])){
      for(const item of (group.items || [])){
        if(item && item.brick_id === brickId) return item;
      }
    }
    return null;
  }
  function toggleFocusedReveal(){
    const items = visibleItems();
    if(!items.length) return false;
    if(R.focusItemIdx < 0){
      R.focusItemIdx = 0;
      applyItemFocusClass(null, false);
    }
    const card = items[R.focusItemIdx];
    if(!card) return false;
    if(card.tagName && card.tagName.toLowerCase() === "details"){
      card.open = !card.open;
      return true;
    }
    const mask = card.querySelector("[data-kp-mask]");
    if(mask){
      if(R.viewMode !== "quiz"){
        R.viewMode = "quiz";
        render(R.panel);
        const refreshed = visibleItems()[R.focusItemIdx];
        const m2 = refreshed && refreshed.querySelector("[data-kp-mask]");
        if(m2) toggleMask(m2);
      }else{
        toggleMask(mask);
      }
      return true;
    }
    const fold = card.querySelector("details.kp-fold");
    if(fold){
      fold.open = !fold.open;
      return true;
    }
    return false;
  }
  function toggleFocusedBasket(){
    const items = visibleItems();
    if(!items.length) return false;
    if(R.focusItemIdx < 0){
      R.focusItemIdx = 0;
      applyItemFocusClass(null, false);
    }
    const card = items[R.focusItemIdx];
    if(!card) return false;
    const brickId = card.dataset.kpItem || "";
    const btn = card.querySelector("[data-basket-toggle]");
    if(btn){
      btn.click();
      return true;
    }
    const item = findItemSpecById(brickId);
    const sec = currentSection();
    if(!item) return false;
    ensureSharedBasket(()=>{
      const basket = window.FolioForgeExamBasket;
      const cardMod = window.FolioForgeItemCard;
      if(!basket) return;
      const res = basket.toggle(kpBasketItem(item, R.slug, sec));
      if(res && !res.ok && res.reason === "limit") F.toast("组卷篮最多保存 100 道题");
      else if(F && typeof F.toast === "function") F.toast(res.inBasket ? "已加入组卷篮" : "已从组卷篮移出");
      if(cardMod && R.panel) cardMod.syncButtons(R.panel, basket);
    });
    return true;
  }
  function toggleQuiz(){
    R.viewMode = R.viewMode === "quiz" ? "compact" : "quiz";
    if(R.viewMode === "quiz") R.revealed = {};
    render(R.panel);
  }
  function revealMask(el){
    if(R.viewMode !== "quiz" || !el || el.classList.contains("kp-revealed")) return;
    el.classList.add("kp-revealed");
    R.revealed[el.dataset.kpMask || ""] = true;
  }
  function toggleMask(el){
    if(!el) return;
    const key = el.dataset.kpMask || "";
    const open = el.classList.toggle("kp-revealed");
    if(open) R.revealed[key] = true;
    else delete R.revealed[key];
  }
  function bind(panel, box){
    box.querySelectorAll("[data-kp-exit]").forEach(btn=>{
      btn.onclick = ()=>closeReader(panel);
    });
    box.querySelectorAll("[data-kp-viewmode]").forEach(btn=>{
      btn.onclick = ()=>{
        R.viewMode = btn.dataset.kpViewmode === "quiz" ? "quiz" : "compact";
        if(R.viewMode === "quiz") R.revealed = {};
        render(panel);
      };
    });
    box.querySelectorAll("[data-kp-filter]").forEach(btn=>{
      btn.onclick = ()=>{
        const next = String(btn.dataset.kpFilter || "all");
        R.filterMode = ["all", "unread", "weak"].includes(next) ? next : "all";
        R.focusItemIdx = -1;
        render(panel);
      };
    });
    const helpBtn = box.querySelector("[data-kp-help-toggle]");
    if(helpBtn) helpBtn.onclick = ()=>{
      R.helpOpen = !R.helpOpen;
      render(panel);
    };
    const tocToggle = box.querySelector("[data-kp-toc-toggle]");
    if(tocToggle) tocToggle.onclick = ()=>{
      R.tocOpenMobile = !R.tocOpenMobile;
      render(panel);
    };
    box.querySelectorAll("[data-kp-goto]").forEach(btn=>{
      btn.onclick = ()=>goSection(Number(btn.dataset.kpGoto || 0));
    });
    const prev = box.querySelector("[data-kp-prev]");
    if(prev) prev.onclick = ()=>goSection(R.sectionIndex - 1);
    const markBtn = box.querySelector("[data-kp-mark-next]");
    if(markBtn) markBtn.onclick = ()=>markAndNext();
    const flagBtn = box.querySelector("[data-kp-flag]");
    if(flagBtn) flagBtn.onclick = ()=>toggleFlag();
    const sec = currentSection();
    box.querySelectorAll("[data-kp-textbook]").forEach(btn=>{
      btn.onclick = ()=>{ if(sec) openTextbook(sec); };
    });
    box.querySelectorAll("[data-kp-cheatsheet]").forEach(btn=>{
      btn.onclick = ()=>openCheatsheet();
    });
    box.querySelectorAll("[data-kp-lecture]").forEach(btn=>{
      btn.onclick = ()=>{ if(sec) openLectures(sec); };
    });
    box.querySelectorAll("[data-kp-drill]").forEach(btn=>{
      btn.onclick = ()=>{ if(sec) goDrill(sec); };
    });
    box.querySelectorAll("[data-kp-mask]").forEach(el=>{
      el.onclick = ()=>revealMask(el);
      el.onkeydown = (ev)=>{
        if(ev.key === "Enter" || ev.key === " "){
          ev.preventDefault();
          revealMask(el);
        }
      };
    });
    box.querySelectorAll("[data-kp-replay]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        window.open(btn.dataset.kpReplay, "_blank", "noopener");
      };
    });
  }

  /* ---------- 打开 / 关闭 / 生命周期 ---------- */
  function closeReaderDom(){
    R.token++;
    R.active = false;
    R.data = null;
    R.loading = false;
    R.error = "";
    if(R.panel){
      R.panel.classList.remove("kp-reader-mode");
      const box = R.panel.querySelector("#sp-sprint");
      if(box) box.innerHTML = "";
    }
  }
  function deactivate(panel){
    const target = panel || R.panel;
    R.token++;
    R.active = false;
    R.data = null;
    R.loading = false;
    R.error = "";
    if(target) target.classList.remove("kp-reader-mode");
    if(R.panel) R.panel.classList.remove("kp-reader-mode");
  }
  function closeReader(panel){
    const slug = R.slug, from = R.from;
    const target = panel || R.panel;
    closeReaderDom();
    if(bridge && typeof bridge.restore === "function" && target && slug){
      bridge.restore(target, slug, {from: from});
    }
  }
  async function open(panel, slug, opts){
    opts = opts || {};
    if(!panel) return;
    ensureStyles();
    if(!R.keybound){
      document.addEventListener("keydown", onKeydown);
      R.keybound = true;
    }
    R.active = true;
    R.slug = String(slug || "");
    R.panel = panel;
    R.from = String(opts.from || "home");
    R.loading = true;
    R.error = "";
    R.data = null;
    R.revealed = {};
    R.filterMode = "all";
    R.focusItemIdx = -1;
    R.helpOpen = false;
    R.tocOpenMobile = false;
    R.viewMode = "compact";
    R.sectionIndex = 0;
    const token = ++R.token;
    panel.classList.add("kp-reader-mode");
    const box = panel.querySelector("#sp-sprint");
    if(box) box.innerHTML = loadingHtml();
    const sectionId = String(opts.section_id || "").trim();
    const chapterId = String(opts.chapter_id || "").trim();
    const params = new URLSearchParams();
    params.set("course", R.slug);
    if(chapterId){
      params.set("chapter_id", chapterId);
      if(opts.include_excluded) params.set("include_excluded", "1");
    }else if(sectionId){
      params.set("section_id", sectionId);
      if(opts.include_excluded) params.set("include_excluded", "1");
    }
    try{
      const [digest, rs] = await Promise.all([
        F.api("/api/drill/kp_digest?" + params.toString()),
        F.api("/api/drill/kp_read_state?course=" + encodeURIComponent(R.slug))
          .catch(()=>({sections: {}})),
      ]);
      if(token !== R.token) return;
      R.data = digest || {};
      const sections = R.data.sections || [];
      R.readState = {};
      sections.forEach(sec=>{
        const saved = rs && rs.sections ? rs.sections[sec.section_id] : null;
        R.readState[sec.section_id] = (saved && saved.status)
          ? saved.status : (sec.read_status || "unseen");
      });
      R.lastViewed = (rs && rs.last_viewed) || {};
      let idx = 0;
      if(sectionId){
        const found = sections.findIndex(sec=>sec.section_id === sectionId);
        if(found >= 0) idx = found;
      }else if(R.data.scope === "chapter" && R.lastViewed.section_id){
        const found = sections.findIndex(sec=>sec.section_id === R.lastViewed.section_id);
        if(found >= 0) idx = found;
      }
      R.sectionIndex = idx;
      R.loading = false;
      render(panel);
      scrollTop();
      recordView(currentSection());
    }catch(err){
      if(token !== R.token) return;
      R.loading = false;
      R.error = (err && err.message) || "知识点精要加载失败";
      render(panel);
    }
  }
  function onKeydown(ev){
    if(!R.active) return;
    if(ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if(isTypingTarget(ev.target)) return;
    if(hasOpenModal()) return;
    const key = String(ev.key || "");
    if(key === "Escape"){
      ev.preventDefault();
      if(R.helpOpen){
        R.helpOpen = false;
        render(R.panel);
        return;
      }
      closeReader(R.panel);
      return;
    }
    if(key === "?" || (ev.shiftKey && key === "/")){
      ev.preventDefault();
      R.helpOpen = !R.helpOpen;
      render(R.panel);
      return;
    }
    if(key === "ArrowLeft"){
      ev.preventDefault();
      R.focusItemIdx = -1;
      goSection(R.sectionIndex - 1);
      return;
    }
    if(key === "ArrowRight"){
      ev.preventDefault();
      R.focusItemIdx = -1;
      goSection(R.sectionIndex + 1);
      return;
    }
    if(key === "j" || key === "J" || key === "ArrowDown"){
      ev.preventDefault();
      stepFocusItem(1);
      return;
    }
    if(key === "k" || key === "K" || key === "ArrowUp"){
      ev.preventDefault();
      stepFocusItem(-1);
      return;
    }
    if(ev.code === "Space" || key === " " || key === "Spacebar"){
      const tgt = ev.target;
      const inBtn = tgt && tgt.closest ? tgt.closest("button, a[href], summary") : null;
      if(inBtn && !(tgt.closest && tgt.closest("[data-kp-mask]"))) return;
      ev.preventDefault();
      toggleFocusedReveal();
      return;
    }
    if(key === "s" || key === "S"){
      ev.preventDefault();
      toggleQuiz();
      return;
    }
    if(key === "m" || key === "M"){
      ev.preventDefault();
      void markCurrent("skimmed").then(res=>{
        if(res){
          F.toast("已标记本节已过");
          render(R.panel);
        }
      });
      return;
    }
    if(key === "b" || key === "B"){
      ev.preventDefault();
      toggleFocusedBasket();
      return;
    }
    if(key === "d" || key === "D"){
      ev.preventDefault();
      const sec = currentSection();
      if(sec) void goDrill(sec);
    }
  }

  function init(b){
    bridge = b || null;
    ensureStyles();
    if(!R.keybound){
      document.addEventListener("keydown", onKeydown);
      document.addEventListener("click", ev=>{
        const mask = ev.target && ev.target.closest ? ev.target.closest("[data-kp-mask]") : null;
        if(mask && R.active) revealMask(mask);
      });
      R.keybound = true;
    }
  }

  window.FolioForgeKpReader = {
    init: init,
    open: open,
    close: closeReader,
    deactivate: deactivate,
    isActive: ()=>R.active,
    panel: ()=>R.panel,
    state: ()=>R,
  };
})();
