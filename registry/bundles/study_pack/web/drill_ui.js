/* Study Pack · 做题检漏 / 梯度刷题 独立前端模块。
 * recall.js 仅保留入口挂载与视图切换；本模块负责刷题子视图、异步 AI 任务轮询、
 * 专注模式容器根类（.drill-focus-mode）、防剧透答案、置信度回写与快捷键。
 */
(function(){
  const F = window.FolioForge;
  if(!F) return;
  const RT = F.richText || {
    esc: v => F.esc(v),
    mdInline: t => (F.mdInline ? F.mdInline(t || "") : F.esc(t)),
    mdToHtml: s => (F.mdToHtml ? F.mdToHtml(s || "") : F.esc(s)),
    renderMath: el => { if(F.renderMath) F.renderMath(el); },
    renderRichMd: null,
  };
  const esc = value => RT.esc(value);
  const badge = (cls, text) => F.badge(cls, text);

  const SOURCE_FILTERS = [
    {value: "all", label: "全部"},
    {value: "exam", label: "真题优先"},
    {value: "note", label: "笔记与习题课"},
    {value: "external", label: "外部梯度"},
    {value: "wrong", label: "仅错题"},
    {value: "ai", label: "含 AI 补题"},
  ];
  const DRILL_MODES = [
    {value: "gradient", label: "按章梯度"},
    {value: "note", label: "笔记与习题课专练"},
    {value: "mixed", label: "跨章综合"},
    {value: "exam", label: "真题专练"},
    {value: "wrong", label: "薄弱错题本"},
  ];
  const DRILL_TIER = {screen: "快筛", easy: "易", mid: "中", hard: "难", exam: "真题"};
  const DRILL_BOOK = {"advanced-math-b1": "高数B·基础", "math-analysis-1": "数分·提高"};
  const AI_LABEL = "AI 参考 · 需核验";
  const AI_NOTICE = "AI 生成题（ai_generated）：需核验条件与解答严密性，不得当作真题。";
  const AI_SOLUTION_NOTICE = "AI 生成参考解答，需自行核验。";
  const CONFIDENT_LEVELS = ["exact", "method"];

  let bridge = null;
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
  function drillBasketPayload(problem){
    const noteAnchor = (problem && problem.note_anchor) || {};
    return {
      item_id: problem && problem.problem_id,
      kind: (problem && problem.source_type) || "question",
      course: D.slug || "",
      title: (problem && (problem.title || problem.problem_id)) || "",
      source_stem: noteAnchor.lecture_stem || (problem && problem.lecture_stem) || "",
      exam_scope: (problem && problem.exam_scope) || "",
    };
  }
  const D = {
    active: false, slug: "", session: null, summary: null,
    buckets: null, resumeOffer: false, busy: false,
    setup: {mode: "gradient", bucket: "", noteBucket: "", screen: 2,
      perTier: 2, count: 6, sources: "all", includeVariants: true},
    meta: {}, metaLoading: {},
    kpCache: {}, solutionCache: {}, reformatCache: {}, aiFetched: {},
    answerView: {},
    jobs: {variant: {}, solution: {}, reformat: {}},
    notices: {variant: {}, solution: {}, reformat: {}},
    trees: {}, homeStage: {}, expanded: {},
    lastPanel: null,
  };

  function courseName(slug){ return bridge ? bridge.courseName(slug) : slug; }
  function rerender(panel){ if(bridge) bridge.rerender(panel || D.lastPanel); }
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
  function sourceBadge(problem){
    if(bridge && bridge.sourceBadge) return bridge.sourceBadge(problem);
    const source = String((problem && problem.source) || "");
    return badge("slate", source || "题目");
  }

  /* ---------- 样式（专注模式根类 + 排版 + 结论块 + 异步任务） ---------- */
  function ensureStyles(){
    if(document.getElementById("sp-drill-style")) return;
    const style = document.createElement("style");
    style.id = "sp-drill-style";
    style.textContent = `
      /* 真正可靠的专注模式：容器根类统一隐藏今日冲刺/生成知识砖/课程胶囊/复习队列空壳 */
      .panel.drill-focus-mode #sp-sprint-header,
      .panel.drill-focus-mode #sp-sprint-build,
      .panel.drill-focus-mode #sp-pills,
      .panel.drill-focus-mode #sp-recall-card{display:none !important}
      .panel.drill-focus-mode #sp-sprint{padding-top:2px}
      .sp-drill-progress{height:6px;background:var(--soft);border-radius:3px;margin:6px 0 4px;overflow:hidden}
      .sp-drill-progress i{display:block;height:100%;background:var(--blue);border-radius:3px;transition:width .2s}
      .sp-drill-card{padding:9px 11px;margin:7px 0;min-width:0;max-width:100%;box-sizing:border-box}
      .sp-drill-stem{white-space:pre-wrap;word-break:break-word;line-height:1.88;margin:4px 0;font-size:1.04em;overflow-wrap:anywhere}
      .sp-drill-stem .katex{font-size:1.06em}
      .sp-drill-stem .katex-display{font-size:1.1em;margin:.55em 0;overflow-x:auto;overflow-y:hidden;padding:4px 2px;max-width:100%}
      .sp-drill-title{font-size:12.5px;color:var(--muted);margin-bottom:2px}
      .sp-drill-hint{padding:6px 10px;background:var(--soft);border-radius:8px;margin:6px 0;line-height:1.75}
      .sp-drill-buckets{display:grid;grid-template-columns:repeat(auto-fill,minmax(215px,1fr));gap:8px;margin:8px 0}
      .sp-drill-bucket{text-align:left;border:1px solid var(--line);border-radius:10px;padding:8px 10px;background:var(--card);cursor:pointer;font:inherit}
      .sp-drill-bucket.active{border-color:var(--blue);box-shadow:0 0 0 1px var(--blue)}
      .sp-drill-bucket .meta{display:block;margin-top:2px}
      .sp-drill-controls{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:8px 0}
      .sp-drill-controls label{display:flex;align-items:center;gap:6px;font-size:13px}
      .sp-drill-controls select{min-height:30px;border:1px solid var(--line);border-radius:8px;padding:2px 6px;background:var(--input-bg);max-width:100%}
      .sp-drill-hint-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:6px}
      .sp-drill-hint-actions:empty{display:none}
      .sp-drill-actionbar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}
      .sp-drill-grade{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
      .sp-drill-nav{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
      .sp-drill-keys{flex:1 1 100%;font-size:11px;line-height:1.35;color:var(--faint,#64748b)}
      .sp-drill-ai-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;flex:1 1 100%;margin-top:2px;padding-top:6px;border-top:1px dashed var(--line)}
      .sp-drill-ai{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
      .sp-job-running{display:inline-flex;flex-wrap:wrap;gap:6px;align-items:center}
      .sp-job-spinner{display:inline-block;width:12px;height:12px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:sp-drill-spin .8s linear infinite;vertical-align:-1px}
      @keyframes sp-drill-spin{to{transform:rotate(360deg)}}
      .sp-drill-brick-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:4px}
      .sp-drill-brick-select{flex:1 1 220px;min-width:0;max-width:100%;min-height:32px;border:1px solid var(--line);border-radius:8px;padding:4px 8px;background:var(--input-bg);font:inherit;font-size:13px;text-overflow:ellipsis}
      .sp-drill-brick-row .btn{flex:0 0 auto}
      .sp-conf-chip{display:inline-flex;align-items:center;gap:4px;font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid var(--line);color:var(--muted)}
      .sp-conf-chip.high{border-color:var(--green-line);background:var(--green-bg);color:var(--green)}
      .sp-conf-chip.low{border-color:var(--amber-line);background:var(--amber-bg);color:var(--amber)}
      .sp-drill-notice{border:1px solid var(--line);border-radius:10px;margin:7px 0;padding:9px 11px;background:var(--card)}
      .sp-drill-notice.ready{border-color:var(--violet-line);background:linear-gradient(90deg,var(--violet-bg),var(--card));display:flex;flex-wrap:wrap;gap:8px;align-items:center}
      .sp-drill-notice.warn{border-color:var(--amber-line);background:var(--amber-bg)}
      .sp-drill-notice .sp-notice-text{flex:1 1 240px;min-width:0;line-height:1.55}
      .sp-answer-wrap{min-width:0}
      .sp-answer-head,.sp-answer-foot{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between}
      .sp-answer-foot{margin-top:8px}
      .sp-drill-answer{line-height:1.92;font-size:14px;overflow-wrap:anywhere;min-width:0}
      .sp-drill-answer p,.sp-ai-solution .md p,.sp-kp-brick .md p{line-height:1.92;margin:10px 0}
      .sp-drill-answer .math-block,.sp-drill-stem .math-block,.sp-ai-solution .math-block,
      .sp-drill-answer .katex-display,.sp-ai-solution .katex-display,.sp-kp-brick .katex-display{
        overflow-x:auto;overflow-y:hidden;max-width:100%;-webkit-overflow-scrolling:touch;padding:6px 2px}
      .sp-drill-answer .math-block{font-size:1.04em}
      .sp-conclusion{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:12px 0;padding:10px 14px;border:1px solid var(--blue-line);border-left:4px solid var(--blue);border-radius:10px;background:var(--blue-soft);max-width:100%;box-sizing:border-box;overflow-x:auto}
      .sp-conclusion-tag{flex:0 0 auto;font-size:11px;font-weight:700;letter-spacing:.08em;color:var(--blue);background:var(--blue-soft);border-radius:999px;padding:2px 8px}
      .sp-conclusion-math{flex:1 1 auto;min-width:0;overflow-x:auto;padding:2px 2px}
      .sp-conclusion-math .katex-display{margin:.15em 0}
      .sp-answer-src{display:inline-block;font-size:11px;color:var(--faint,#64748b);border:1px solid var(--line);border-radius:999px;padding:0 7px;cursor:help;vertical-align:1px}
      .sp-self-check{margin-top:10px;padding:8px 10px;border:1px dashed var(--green-line);border-radius:10px;background:var(--green-bg)}
      .sp-self-check .md{line-height:1.85;overflow-wrap:anywhere}
      .sp-ai-solution{border:1px dashed var(--violet-line);border-radius:10px;padding:8px 10px;margin-top:8px;background:var(--card);min-width:0}
      .sp-ai-notice{padding:6px 10px;border-radius:8px;background:var(--violet-bg,#f3e8ff);border:1px solid var(--violet-line,#e9d5ff);margin:6px 0;line-height:1.6}
      .sp-kp-more{margin-top:4px}
      .sp-kp-more>summary{cursor:pointer;font-size:12px;color:var(--muted,#667)}
      .sp-kp-close-row{display:flex;justify-content:center;margin-top:10px}
      .sp-drill-stats{display:flex;flex-wrap:wrap;gap:16px;margin:10px 0;font-size:15px}
      .sp-drill-kps{margin:4px 0;line-height:1.6}
      .sp-entry-actions{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
      .sp-entry-actions .btn{flex:0 1 auto}
      .sp-source-pills{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
      .sp-kp-drawer{border:1px solid var(--line);border-radius:10px;margin:7px 0;background:var(--card)}
      .sp-kp-drawer>summary{cursor:pointer;padding:7px 10px;font-weight:600;list-style-position:inside}
      .sp-kp-body{padding:0 10px 9px}
      .sp-kp-brick{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:8px 0;min-width:0}
      .sp-kp-brick .sp-ttl{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .sp-kp-brick .md{line-height:1.8;overflow-wrap:anywhere}
      .sp-kp-video{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:4px 0}
      .sp-lib-toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0}
      .sp-lib-toolbar input[type="search"]{flex:1 1 180px;min-width:140px;min-height:32px;border:1px solid var(--line);border-radius:8px;padding:4px 8px}
      .sp-lib-details{border:1px solid var(--line);border-radius:12px;margin-top:10px;background:var(--card)}
      .sp-lib-details>summary{cursor:pointer;padding:10px 12px;font-weight:600}
      .sp-lib-inner{padding:0 12px 12px}
      .sp-cov-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px;margin:8px 0}
      .sp-cov-cell{border:1px solid var(--line);border-radius:10px;padding:8px;text-align:center}
      .sp-cov-cell b{display:block;font-size:20px}
      .sp-weak-entry{border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin:6px 0}
      .sp-var-textarea{width:100%;min-height:150px;border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit;box-sizing:border-box}
      /* 教材目录 · 两阶段首页 */
      .sp-home-head{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:2px 0 8px}
      .sp-home-title{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
      .sp-home-title b{font-size:17px}
      .sp-home-stats{font-size:12.5px;color:var(--muted)}
      .sp-home-note{font-size:12px;color:var(--muted);margin:-2px 0 6px;line-height:1.5}
      .sp-home-head .sp-mode-select{margin-left:auto;max-width:130px}
      .sp-continue-bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;border-color:var(--blue);background:var(--blue-soft)}
      .sp-continue-title{font-weight:650;font-size:14px}
      .sp-stage-tabs{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0 8px;border-bottom:1px solid var(--line);padding-bottom:8px}
      .sp-stage-tab{border:1px solid var(--line);background:var(--card);border-radius:999px;padding:6px 14px;cursor:pointer;font:inherit;font-size:13px;color:var(--text)}
      .sp-stage-tab.active{background:var(--blue);border-color:var(--blue);color:var(--accent-fg);font-weight:600}
      .sp-tree{display:flex;flex-direction:column;gap:8px}
      .sp-chapter{border:1px solid var(--line);border-radius:12px;background:var(--card);overflow:hidden}
      .sp-chapter-hd{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;padding:10px 12px}
      .sp-chapter-toggle{display:flex;flex:1 1 260px;min-width:0;flex-wrap:wrap;align-items:center;gap:6px 10px;border:0;background:transparent;padding:0;text-align:left;font:inherit;color:inherit;cursor:pointer}
      .sp-chapter-toggle::before{content:"▸";color:var(--muted);font-size:12px;transition:transform .15s;display:inline-block}
      .sp-chapter.is-open .sp-chapter-toggle::before{transform:rotate(90deg)}
      .sp-chapter-det>summary.sr-only-summary{display:none}
      .sp-chapter-title{font-weight:650;font-size:14px;min-width:0}
      .sp-chapter-pages{font-size:12px;color:var(--muted)}
      .sp-chapter-progress{flex:1 1 140px;min-width:120px;max-width:280px}
      .sp-progress-bar{height:6px;background:var(--soft,#eef2f7);border-radius:3px;overflow:hidden;display:block}
      .sp-progress-bar i{display:block;height:100%;background:var(--green,#16a34a);border-radius:3px}
      .sp-chapter-progress .meta{font-size:11px;margin-top:2px;display:block}
      .sp-chapter .sp-chapter-go{margin-left:auto}
      .sp-chapter-body{padding:0 12px 10px;border-top:1px dashed var(--line)}
      .sp-section-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;padding:8px 0;border-bottom:1px dashed var(--line)}
      .sp-section-row:last-child{border-bottom:0}
      .sp-sec-main{flex:1 1 260px;min-width:0}
      .sp-sec-main b{font-size:13.5px}
      .sp-sec-meta{font-size:11.5px;color:var(--muted);margin-left:6px}
      .sp-sec-metrics{font-size:11.5px;color:var(--muted);margin-top:3px;display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center}
      .sp-scope-tag{font-size:10.5px;padding:0 6px;border-radius:999px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
      .sp-section-row.muted{opacity:.62}
      html[data-theme="dark"] .sp-section-row.muted{opacity:.82}
      .sp-review-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:8px 0 2px;font-size:12.5px;color:var(--muted)}
      .sp-out-scope{margin-top:10px;display:flex;flex-direction:column;gap:6px}
      .sp-out-scope-title{font-size:12px;color:var(--muted);margin-top:3px}
      .sp-chapter.out-scope{background:var(--surface-subtle);color:var(--muted)}
      .sp-chapter.out-scope .sp-chapter-title{color:var(--muted)}
      .sp-kp-btn{border:1.5px solid var(--blue);color:var(--blue);background:var(--card);font-weight:600}
      .sp-kp-btn:hover{background:var(--blue-soft)}
      .sp-kp-btn:disabled{border-color:var(--line);color:var(--muted);background:var(--surface-subtle)}
      .sp-chapter-actions{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-left:auto}
      .sp-chapter-summary{font-size:12px;color:var(--muted);white-space:nowrap}
      .sp-read-badge{display:inline-flex;align-items:center;gap:3px;font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid var(--line);white-space:nowrap;flex:0 0 auto}
      .sp-read-badge.skimmed{color:var(--green);background:var(--green-bg);border-color:var(--green-line)}
      .sp-read-badge.flagged{color:var(--amber);background:var(--amber-bg);border-color:var(--amber-line)}
      .sp-read-badge.unseen{color:var(--muted);background:var(--surface-subtle);border-color:var(--line)}
      .sp-dec-tag{font-size:10.5px;padding:0 6px;border-radius:999px;border:1px solid var(--amber-line);background:var(--amber-bg);color:var(--amber);white-space:nowrap}
      .sp-sec-title-line{display:flex;flex-wrap:wrap;align-items:center;gap:4px 7px;min-width:0}
      .sp-sec-title-line b{font-size:13.5px;min-width:0;overflow-wrap:anywhere}
      .sp-sec-meta-line{display:flex;flex-wrap:wrap;gap:2px 9px;font-size:11.5px;color:var(--muted);margin-top:3px;align-items:center}
      .sp-sec-actions{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-left:auto;flex:0 0 auto}
      .sp-kp-continue-bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 12px;
        border:1px solid var(--blue-line);background:linear-gradient(90deg,var(--blue-soft),var(--card));border-radius:12px;padding:8px 12px;margin:8px 0}
      .sp-kp-continue-text{display:flex;flex-direction:column;gap:1px;min-width:0}
      .sp-kp-continue-text b{font-size:13.5px}
      .sp-review-note{display:block;font-style:normal;color:var(--muted);font-size:11.5px;margin-top:2px}
      .sp-stage2{display:flex;flex-direction:column;gap:8px}
      .sp-stage-card{border:1px solid var(--line);border-radius:12px;padding:10px 12px;background:var(--card)}
      .sp-stage-card .scc-hd{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline}
      .sp-stage-card .scc-hd b{font-size:14px}
      .sp-paper-list,.sp-chapter-exam-list{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
      .sp-tools-row{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;margin-top:10px;padding-top:8px;border-top:1px dashed var(--line)}
      .sp-notes-hint{font-size:11.5px;color:var(--muted)}
      .sp-home-library{margin-top:8px}
      @media (max-width:640px){
        .sp-home-head .sp-mode-select{margin-left:0}
        .sp-chapter .sp-chapter-go{margin-left:0}
        .sp-stage-tab{flex:1 1 46%}
        .sp-chapter-progress{max-width:none;flex-basis:100%}
        .sp-section-row .btn{flex:1 1 auto}
        .sp-chapter-actions,.sp-sec-actions{width:100%;margin-left:0}
        .sp-chapter-actions .btn,.sp-sec-actions .btn{flex:1 1 0;min-width:0;justify-content:center;white-space:nowrap;padding:4px 6px}
        .sp-chapter-summary{white-space:normal}
        .sp-kp-continue-bar .btn{width:100%;justify-content:center}
      }
      @media (max-width:640px){
        .sp-drill-buckets{grid-template-columns:1fr 1fr}
        .sp-drill-grade .btn{flex:1 1 auto}
        .sp-drill-nav .btn{flex:1 1 auto}
        .sp-drill-actionbar{gap:6px}
        .sp-drill-keys{font-size:10.5px}
        .sp-drill-brick-select{flex:1 1 100%}
        .sp-entry-actions .btn{flex:1 1 46%}
        .sp-cov-grid{grid-template-columns:repeat(auto-fill,minmax(100px,1fr))}
        .sp-conclusion{padding:8px 10px;gap:6px}
      }
      @media (max-width:420px){ .sp-drill-buckets{grid-template-columns:1fr} }
    `;
    document.head.appendChild(style);
  }

  /* ---------- 文本 / 标题 / 截断工具 ---------- */
  function drillMathText(text){
    /* KaTeX auto-render 不跨行匹配 $...$；外部题库题干多为 $\n...\n$，升级为 $$ 块级。 */
    const block = String(text || "").replace(/\$\s*\n([\s\S]*?)\n\s*\$/g,
      (match, inner)=>"$$" + inner + "$$");
    /* 行内公式含 \frac/\lim/\sum/\int 时提升为 \displaystyle，提升分式与极限可读性。 */
    const parts = block.split("$$");
    return parts.map((seg, idx)=>{
      if(idx % 2 === 1) return seg;
      return seg.replace(/\$([^$\n]+)\$/g, (m, inner)=>{
        if(/\\displaystyle/.test(inner)) return m;
        if(/\\(frac|dfrac|lim|sum|int|prod|oint)\b/.test(inner))
          return "$\\displaystyle " + inner + "$";
        return m;
      });
    }).join("$$");
  }

  function drillStemHtml(problem){
    if(problem.stem_md && problem.source !== "ext" && !DRILL_BOOK[problem.book_id])
      return `<div class="md sp-drill-stem">${F.mdToHtml(problem.stem_md)}</div>`;
    return `<div class="sp-drill-stem">${esc(drillMathText(problem.latex || problem.stem_md || "（题干为空）"))}</div>`;
  }

  function splitTitleSpoiler(title){
    const raw = String(title || "").trim();
    if(!raw) return {main: "", spoiler: ""};
    const m = raw.match(/^(.*?)\s*[—–]\s*(.+)$/);
    if(m) return {main: m[1].trim(), spoiler: m[2].trim()};
    return {main: raw, spoiler: ""};
  }

  function drillBrickNo(brick){
    const id = String((brick && brick.brick_id) || "");
    const m = id.match(/#(b\d+)$/i);
    return m ? ("#" + m[1]) : (id ? "#" + id.split("#").pop() : "");
  }

  function semanticTruncate(text, limit){
    const s = String(text || "").replace(/\s+/g, " ").trim();
    const max = limit || 40;
    if(s.length <= max) return s;
    const windowText = s.slice(0, max);
    const cut = Math.max(
      windowText.lastIndexOf("；"), windowText.lastIndexOf(";"),
      windowText.lastIndexOf("，"), windowText.lastIndexOf(","),
      windowText.lastIndexOf("："), windowText.lastIndexOf(":"),
      windowText.lastIndexOf("、"), windowText.lastIndexOf(" "));
    if(cut >= Math.floor(max * 0.42)){
      return windowText.slice(0, cut).replace(/[\s，,；;：:、]+$/g, "") + "…";
    }
    let out = s.slice(0, max - 1);
    const openParen = Math.max(out.lastIndexOf("（"), out.lastIndexOf("("));
    const closeParen = Math.max(out.lastIndexOf("）"), out.lastIndexOf(")"));
    if(openParen > closeParen) out = out.slice(0, openParen);
    return out.replace(/[\s，,；;：:、]+$/g, "") + "…";
  }

  function drillLectureShort(brick){
    let title = String((brick && brick.lecture_title) || "").trim();
    if(!title){
      const id = String((brick && brick.brick_id) || "").replace(/#b\d+$/i, "");
      const parts = id.split("_");
      title = parts.length > 1 ? parts[parts.length - 1] : id;
    }else{
      title = title.replace(
        /^(?:高等数学(?:A（一）)?(?:习题)?|高数|线性代数(?:（B）)?(?:习题)?)_\d{4}-\d{2}-\d{2}_[^_]*_/,
        "");
      const parts = title.split("_");
      if(parts.length > 1) title = parts[parts.length - 1];
    }
    title = title.replace(/^第\d+(?:[-–]\d+)?节[·\s]*/, "").trim();
    return semanticTruncate(title, 22);
  }

  function drillBrickSubtitle(brick){
    return [String((brick && brick.date) || ""), drillLectureShort(brick),
      drillBrickNo(brick)].filter(Boolean).join(" · ");
  }

  function drillPlainMath(text){
    const symbolMap = {
      "\\Rightarrow": "⇒", "\\Leftarrow": "⇐", "\\Leftrightarrow": "⇔",
      "\\to": "→", "\\rightarrow": "→", "\\le": "≤", "\\leq": "≤",
      "\\ge": "≥", "\\geq": "≥", "\\ne": "≠", "\\neq": "≠",
      "\\times": "×", "\\cdot": "·", "\\pi": "π", "\\infty": "∞"
    };
    let s = String(text || "");
    for(let i = 0; i < 2; i++){
      s = s.replace(/\\(?:dfrac|frac)\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, "$1/$2");
    }
    s = s.replace(/\\sqrt\s*\{([^{}]*)\}/g, "√$1");
    s = s.replace(/\\[a-zA-Z]+/g, m => symbolMap[m] !== undefined ? " " + symbolMap[m] + " " : " ");
    return s.replace(/[${}]/g, "").replace(/\s+/g, " ").trim();
  }

  function drillShortBrickTitle(rawTitle, limit){
    let title = drillPlainMath(rawTitle);
    title = title.replace(/[（(]([^（）()]*)[）)]/g, (match, inner)=>{
      const parts = String(inner || "").split(/[；;，,]/).map(p=>p.trim()).filter(Boolean);
      const kept = parts.filter(p=>{
        if(/^(?:Composition|Definition|Theorem|Corollary|Lemma|Example|English|英文|讲义|教材|印刷|页码|p\.)/i.test(p)) return false;
        if(/Composition|Definition\s*\d|Theorem\s*\d|教材|印刷页|讲义\s*Definition/i.test(p) && p.length <= 24) return false;
        return true;
      });
      return kept.length ? "（" + kept.join("，") + "）" : "";
    });
    title = title.replace(/\s+/g, " ").trim();
    return semanticTruncate(title, limit || 38);
  }

  function drillBrickOptionLabel(brick){
    const rawTitle = String((brick && brick.title) || (brick && brick.brick_id) || "").trim();
    const title = drillShortBrickTitle(rawTitle, 34);
    const sub = drillBrickSubtitle(brick);
    return sub ? `${title} — ${sub}` : title;
  }

  /* ---------- 参考解答渲染：来源免责声明 + \boxed 结论块 ---------- */
  function splitAnswerDisclaimer(md){
    const raw = String(md || "").replace(/\r\n?/g, "\n");
    const m = raw.match(/^\s*([^\n]+)\n\s*\n?([\s\S]*)$/);
    if(!m) return {body: raw, disclaimer: ""};
    const head = m[1].trim();
    const rest = m[2] || "";
    if(rest.trim() && /(来源\s*[:：]|来源：|独立推导|未见可核验|重排附录)/.test(head) &&
       head.length <= 160 && !/^\s*\$/.test(head)){
      return {body: rest.trim(), disclaimer: head.replace(/\*\*/g, "").trim()};
    }
    return {body: raw, disclaimer: ""};
  }

  function renderRichMd(el, md){
    if(!el) return;
    if(typeof RT.renderRichMd === "function"){
      RT.renderRichMd(el, md, {conclusionClass: "sp-conclusion", sanitize: false, promoteDisplay: false, normalizeBlocks: false});
      return;
    }
    el.innerHTML = RT.mdToHtml(md || "");
    RT.renderMath(el);
  }

  function kpDrawerShell(problem){
    return `<details class="sp-kp-drawer" data-kp-drawer="${esc(problem.problem_id)}" data-drill-section="kp">
      <summary>查看关联知识点 / 讲义依据（Top-3 知识砖完整正文）</summary>
      <div class="sp-kp-body" data-kp-body="${esc(problem.problem_id)}">
        <div class="meta">展开后加载关联知识砖、回放时间戳与讲义定位…</div>
      </div>
    </details>`;
  }

  function kpDrawerHtml(data, slug){
    const lecture = data.lecture || {};
    const bricks = data.bricks || [];
    const comp = data.compendium || {};
    const conf = data.match_confidence || "";
    const brickHtml = bricks.map(brick=>{
      const video = brick.video || {};
      const ts = video.timestamp_label || fmtClock(video.start_sec);
      const replay = mediaUrl(slug, video.original_name, video.start_sec);
      const fullTitle = String(brick.title || brick.brick_id || "");
      const shortTitle = drillShortBrickTitle(fullTitle, 46);
      return `<div class="sp-kp-brick">
        <div class="sp-ttl" title="${esc(fullTitle)}">${esc(shortTitle)}
          ${badge("slate", brick.kind || "砖块")}</div>
        <div class="meta">${esc(drillBrickSubtitle(brick))}${ts ? " · 回放 " + esc(ts) : ""}</div>
        <div class="md" data-kp-brick-body></div>
        ${brick.corner_cases ? `<div class="meta">易错/边界：${esc(brick.corner_cases)}</div>` : ""}
        <div class="sp-kp-video">
          ${replay ? `<button class="btn small" data-kp-replay="${esc(replay)}">回放定位${ts ? " " + esc(ts) : ""}</button>` : ""}
          ${brick.lecture_stem ? `<button class="btn small ghost" data-kp-lecture="${esc(slug)}|${esc(brick.lecture_stem)}">讲义原文</button>` : ""}
        </div>
      </div>`;
    }).join("");
    const compHtml = comp.lecture_title
      ? `<div class="meta">合订本：第 ${esc(String(comp.lecture_index || "?"))} 讲《${esc(comp.lecture_title)}》${esc(comp.lecture_date || "")}
          · 物理页 ${esc(String(comp.physical_page_start || "?"))}–${esc(String(comp.physical_page_end || "?"))}
          ${(comp.matched_physical_pages || []).length ? " · 命中页 " + esc(comp.matched_physical_pages.join(", ")) : ""}</div>`
      : "";
    const anchorHtml = (lecture.date || lecture.source_file)
      ? `<div class="meta">笔记锚点：${esc(lecture.date || "")} ${esc(lecture.section || "")}
          ${lecture.video_ts ? " · 回放 " + esc(lecture.video_ts) : ""}
          ${lecture.source_file ? " · " + esc(lecture.source_file) : ""}</div>`
      : "";
    const search = data.search || {};
    const confHtml = conf ? ` <span class="sp-conf-chip ${CONFIDENT_LEVELS.includes(conf) ? "high" : "low"}">匹配置信：${esc(conf)}</span>` : "";
    return `${anchorHtml}${compHtml}${confHtml}
      ${brickHtml || `<div class="empty">未找到关联知识砖；可用看板全局搜索。</div>`}
      ${data.pitfall_md ? `<div class="sec-title">考前暗示与易错点</div><div class="md">${RT.mdToHtml(data.pitfall_md)}</div>` : ""}
      <div class="sp-kp-video">
        ${(data.cheatsheet || {}).exists ? `<button class="btn small" data-kp-cheatsheet="${esc(slug)}">精简 CheatSheet</button>` : ""}
        ${lecture.stem ? `<button class="btn small ghost" data-kp-lecture="${esc(slug)}|${esc(lecture.stem)}">本题讲义原文</button>` : ""}
        <button class="btn small ghost" data-kp-search="${esc(search.query || "")}">看板全局搜索</button>
      </div>
      <div class="sp-kp-close-row"><button class="btn small ghost" data-kp-close>收起抽屉</button></div>`;
  }

  function bindKpDrawerActions(body){
    body.querySelectorAll("[data-kp-replay]").forEach(btn=>{
      btn.onclick = ()=>window.open(btn.dataset.kpReplay, "_blank", "noopener");
    });
    body.querySelectorAll("[data-kp-lecture]").forEach(btn=>{
      btn.onclick = ()=>F.openLecture(btn.dataset.kpLecture);
    });
    body.querySelectorAll("[data-kp-cheatsheet]").forEach(btn=>{
      btn.onclick = ()=>{
        if(bridge && bridge.openCheatsheet) bridge.openCheatsheet(null, btn.dataset.kpCheatsheet);
      };
    });
    body.querySelectorAll("[data-kp-search]").forEach(btn=>{
      btn.onclick = ()=>{
        F.switchTab("board");
        F.toast("在看板搜索框输入：" + (btn.dataset.kpSearch || "考点关键词"));
      };
    });
    body.querySelectorAll("[data-kp-close]").forEach(btn=>{
      btn.onclick = ()=>{
        const drawer = btn.closest("details[data-kp-drawer]");
        if(drawer) drawer.open = false;
      };
    });
  }

  async function loadKpDrawer(panel, box, drawer){
    const pid = drawer.dataset.kpDrawer;
    const body = box.querySelector(`[data-kp-body="${CSS.escape(pid)}"]`);
    if(!body) return;
    const fill = data=>{
      body.innerHTML = kpDrawerHtml(data, D.slug);
      F.renderMath(body);
      body.querySelectorAll("[data-kp-brick-body]").forEach((el, index)=>{
        const brick = (data.bricks || [])[index] || {};
        renderRichMd(el, brick.body_md || "（该砖暂无正文）");
      });
      bindKpDrawerActions(body);
    };
    if(D.kpCache[pid]){ fill(D.kpCache[pid]); return; }
    body.innerHTML = `<div class="meta">关联知识点加载中…</div>`;
    try{
      const data = await F.api("/api/drill/kp?course=" + encodeURIComponent(D.slug) +
        "&problem_id=" + encodeURIComponent(pid));
      D.kpCache[pid] = data;
      fill(data);
    }catch(err){
      body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  /* ---------- 关联考点（后端 kp_matches 优先，前端兜底高置信截断） ---------- */
  function fallbackKpMatches(problem){
    const seen = new Set();
    const rows = [];
    const text = String((problem.title || "") + " " + (problem.stem_md || problem.latex || "")).toLowerCase();
    (problem.kps || []).forEach(kp=>{
      const raw = String((kp && kp.name) || "").trim();
      if(!raw) return;
      const plain = raw.replace(/\$[^$]*\$/g, " ").replace(/[\\{}^_]/g, " ");
      const key = plain.replace(/\s+/g, "").toLowerCase();
      if(!key || seen.has(key)) return;
      seen.add(key);
      let score = 0;
      if(text.includes(raw.toLowerCase())) score += 8;
      const terms = plain.match(/[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}/g) || [];
      terms.forEach(t=>{
        const tl = t.toLowerCase();
        if(tl && text.includes(tl)) score += Math.min(t.length, 4);
      });
      rows.push({name: raw, score: score});
    });
    rows.sort((a, b)=>b.score - a.score);
    const chosen = rows.filter(r=>r.score >= 4).slice(0, 3).map(r=>r.name);
    const chosenSet = new Set(chosen);
    const rest = rows.filter(r=>!chosenSet.has(r.name)).map(r=>r.name);
    return {chosen: chosen, rest: rest, total: rows.length};
  }

  function relevantKps(problem){
    const backend = problem.kp_matches;
    if(backend && Array.isArray(backend.chosen)){
      return {chosen: (backend.chosen || []).slice(0, 3),
        rest: backend.rest || [], total: Number(backend.total || 0)};
    }
    return fallbackKpMatches(problem);
  }

  /* ---------- 答案 / 提示 / 回写砖 / 操作栏 ---------- */
  function drillHeadHtml(title, extra){
    return `<div class="sprint-head"><b>${esc(title)}</b> ${extra || ""}
      <button class="btn ghost small" data-drill-back style="margin-left:auto">返回</button></div>`;
  }

  function drillSummaryHtml(summary){
    return `<div class="sp-drill-stats">
      <span style="color:var(--red)">红 ${summary.wrong || 0}</span>
      <span style="color:var(--amber)">黄 ${summary.partial || 0}</span>
      <span style="color:var(--green)">绿 ${summary.correct || 0}</span>
      <span class="meta">跳过 ${summary.skipped || 0}</span></div>`;
  }

  function sourceFilterPills(){
    return `<div class="sp-source-pills">${SOURCE_FILTERS.map(item=>
      `<button class="pill ${D.setup.sources === item.value ? "active" : ""}"
        data-source-filter="${item.value}"><span>${esc(item.label)}</span></button>`).join("")}</div>`;
  }

  function drillModeLabel(session){
    const mode = session.mode;
    if(mode === "mixed") return "跨章综合";
    if(mode === "redo") return "红黄重练";
    if(mode === "note") return "笔记与习题课专练";
    if(mode === "exam") return "真题专练";
    if(mode === "wrong") return "薄弱错题本";
    if(mode === "textbook_pass"){
      const tb = session.textbook || {};
      return esc([tb.chapter_title, tb.section_title].filter(Boolean).join(" · ")
        || session.bucket || "按教材过一遍");
    }
    if(mode === "exam_sprint"){
      const ex = session.exam || {};
      return esc(ex.paper_title || (ex.chapter_title ? ex.chapter_title + " · 真题" : "真题冲刺"));
    }
    return esc(session.bucket || "按章梯度");
  }

  /* ---------- 异步任务控制器 ---------- */
  function jobKeyFor(problemId){ return D.slug + "|" + String(problemId || ""); }
  function jobMap(kind){
    if(!D.jobs[kind]) D.jobs[kind] = {};
    return D.jobs[kind];
  }
  function noticeMap(kind){
    if(!D.notices[kind]) D.notices[kind] = {};
    return D.notices[kind];
  }
  function stopClock(desc){
    if(desc.clockTimer){ clearInterval(desc.clockTimer); desc.clockTimer = null; }
    if(desc.pollTimer){ clearTimeout(desc.pollTimer); desc.pollTimer = null; }
  }
  function updateClockDisplay(desc){
    if(!desc || desc.status !== "running") return;
    const sec = Math.max(0, Math.floor((Date.now() - desc.startedAt) / 1000));
    document.querySelectorAll("[data-job-clock]").forEach(el=>{
      if(el.dataset.jobClock === desc.kind && el.dataset.jobKey === desc.key)
        el.textContent = sec + "s";
    });
  }
  function startClock(desc){
    desc.startedAt = Date.now();
    if(desc.clockTimer) clearInterval(desc.clockTimer);
    desc.clockTimer = setInterval(()=>updateClockDisplay(desc), 500);
    updateClockDisplay(desc);
  }

  function openPromptDrawer(kind, prompt, reason, originProblemId){
    const text = String(prompt || "");
    if(kind === "variant"){
      F.openDrawer("AI 同构变式 · Prompt 复制", `
        <div class="sp-ai-notice">${esc(AI_NOTICE)}</div>
        ${reason ? `<div class="meta">${esc(reason)}</div>` : ""}
        <div class="sec-title">① 复制 Prompt 到任意 AI 助手生成（按 Markdown 分段协议输出）</div>
        <textarea class="sp-var-textarea" id="sp-var-prompt" readonly>${esc(text)}</textarea>
        <div class="actions" style="margin:8px 0">
          <button class="btn small primary" id="sp-var-copy">复制 Prompt</button>
          <button class="btn small" id="sp-var-ask">填入网页助手输入框</button>
        </div>
        <div class="sec-title">② 把 AI 输出粘贴导入（<<<STEM>>>… 分段协议文本或历史 JSON；挂到原题 ${esc(originProblemId || "")} 下复测）</div>
        <textarea class="sp-var-textarea" id="sp-var-import"
          placeholder="<<<STEM>>>&#10;…&#10;<<<HINTS>>>&#10;- …&#10;<<<SOLUTION>>>&#10;…&#10;<<<SELF_CHECK>>>&#10;…&#10;<<<META_JSON>>>&#10;{&quot;title&quot;:&quot;…&quot;,&quot;answer_summary&quot;:&quot;…&quot;}"></textarea>
        <div class="actions" style="margin:8px 0">
          <button class="btn small primary" id="sp-var-import-btn">导入并挂载复测</button>
        </div>
        <div class="meta">导入题同样显式标记 ai_generated 与核验提示；不会冒充真题；不覆盖原始题源。</div>`);
      const copyBtn = document.getElementById("sp-var-copy");
      if(copyBtn) copyBtn.onclick = ()=>F.copyPlainText(text, "变式 Prompt");
      const askBtn = document.getElementById("sp-var-ask");
      if(askBtn) askBtn.onclick = ()=>{ F.closeDrawer(); F.askAssistant(text); };
      const importBtn = document.getElementById("sp-var-import-btn");
      if(importBtn) importBtn.onclick = async ()=>{
        const area = document.getElementById("sp-var-import");
        const input = (area && area.value || "").trim();
        if(!input){ F.toast("请先粘贴变式题内容（分段协议或 JSON）"); return; }
        try{
          const res2 = await F.action("drill.variant_import", {
            course: D.slug, origin_problem_id: originProblemId || "", problem: input});
          if(res2.session){ D.session = res2.session; D.summary = res2.summary || D.summary; D.resumeOffer = false; }
          D.kpCache = {};
          const key = jobKeyFor(originProblemId || "");
          if(res2.problem) D.notices.variant[key] = {status: "succeeded", problem: res2.problem,
            placement: res2.placement || "weak_book", notice: res2.notice || AI_NOTICE};
          F.toast("变式已导入并挂载（AI 参考 · 需核验）");
          F.closeDrawer();
          rerender(D.lastPanel);
        }catch(err){ F.toast(err.message); }
      };
      return;
    }
    const title = kind === "reformat" ? "AI 重排解析 · Prompt 复制" : "AI 参考解答 · Prompt 复制";
    const notice = kind === "reformat" ? AI_SOLUTION_NOTICE : AI_SOLUTION_NOTICE;
    F.openDrawer(title, `
      <div class="sp-ai-notice">${esc(AI_SOLUTION_NOTICE)}</div>
      ${reason ? `<div class="meta">${esc(reason)}</div>` : ""}
      <div class="sec-title">复制 Prompt 到任意 AI 助手生成完整解答（按 Markdown 分段协议输出）</div>
      <textarea class="sp-var-textarea" id="sp-sol-prompt" readonly>${esc(text)}</textarea>
      <div class="actions" style="margin:8px 0">
        <button class="btn small primary" id="sp-sol-copy">复制 Prompt</button>
        <button class="btn small" id="sp-sol-ask">填入网页助手输入框</button>
      </div>
      <div class="meta">降级路径不落盘、不覆盖题源；${esc(notice)}</div>`);
    const copyBtn = document.getElementById("sp-sol-copy");
    if(copyBtn) copyBtn.onclick = ()=>F.copyPlainText(text, "解题 Prompt");
    const askBtn = document.getElementById("sp-sol-ask");
    if(askBtn) askBtn.onclick = ()=>{ F.closeDrawer(); F.askAssistant(text); };
  }

  function handleJobPrompt(desc, reason){
    openPromptDrawer(desc.kind, desc.prompt, reason || "", desc.problemId);
  }

  async function cancelServerJob(desc){
    if(!desc || !desc.jobId) return;
    try{
      await F.api("/api/drill/job/cancel", {method: "POST",
        body: JSON.stringify({course: desc.course || D.slug, id: desc.jobId})});
    }catch(err){ /* 取消失败不阻塞前端状态清理 */ }
  }

  function markJobTerminalNotice(desc, status, reason){
    noticeMap(desc.kind)[desc.key] = {status: status, reason: reason || "",
      prompt: desc.prompt || ""};
  }

  function handleJobSuccess(panel, desc, job){
    const result = (job && job.result) || {};
    stopClock(desc);
    delete jobMap(desc.kind)[desc.key];
    if(desc.kind === "variant"){
      const problem = result.problem;
      if(!problem){
        desc.status = "invalid"; markJobTerminalNotice(desc, "invalid", "AI 返回缺少变式题");
        rerender(panel); handleJobPrompt(desc, "AI 返回缺少变式题");
        return;
      }
      if(result.session){
        D.session = result.session;
        D.summary = result.summary || D.summary;
        D.resumeOffer = false;
      }
      D.kpCache = {};
      noticeMap("variant")[desc.key] = {status: "succeeded", problem: problem,
        placement: result.placement || "weak_book",
        notice: result.notice || AI_NOTICE, prompt: desc.prompt || ""};
      F.toast(result.placement === "session"
        ? "AI 变式已生成（AI 参考 · 需核验），请点「立即查看这道变式」"
        : "AI 变式已生成（AI 参考 · 需核验），已挂到薄弱错题本");
      if(desc.surface === "weakbook" && typeof desc.onSuccess === "function")
        desc.onSuccess(result);
      else rerender(panel);
      return;
    }
    if(desc.kind === "solution"){
      const row = result.solution || result.reformat;
      if(!row){
        desc.status = "invalid"; markJobTerminalNotice(desc, "invalid", "AI 返回缺少参考解答");
        rerender(panel); handleJobPrompt(desc, "AI 返回缺少参考解答");
        return;
      }
      D.solutionCache[desc.key] = row;
      delete noticeMap("solution")[desc.key];
      F.toast("已生成 AI 参考解答（AI 参考 · 需核验）");
      rerender(panel);
      return;
    }
    const row = result.reformat || result.solution;
    if(!row){
      desc.status = "invalid"; markJobTerminalNotice(desc, "invalid", "AI 返回缺少重排解析");
      rerender(panel); handleJobPrompt(desc, "AI 返回缺少重排解析");
      return;
    }
    D.reformatCache[desc.key] = row;
    D.answerView[desc.key] = "reformat";
    delete noticeMap("reformat")[desc.key];
    F.toast("已重排并补全严密步骤（AI 参考 · 需核验）");
    rerender(panel);
  }

  function pollJob(panel, desc){
    if(desc.status !== "running") return;
    const tick = async ()=>{
      if(desc.status !== "running" || !desc.jobId) return;
      try{
        const data = await F.api("/api/drill/job?course=" + encodeURIComponent(desc.course || D.slug) +
          "&id=" + encodeURIComponent(desc.jobId));
        const job = (data && data.job) || {};
        if(job.prompt) desc.prompt = job.prompt;
        if(job.status === "succeeded"){
          handleJobSuccess(panel, desc, job);
          return;
        }
        if(job.status === "failed" || job.status === "invalid" || job.status === "needs_prompt"){
          desc.status = job.status;
          desc.reason = job.reason || "AI 输出校验失败，已降级为复制 Prompt。";
          if(job.prompt) desc.prompt = job.prompt;
          stopClock(desc);
          delete jobMap(desc.kind)[desc.key];
          markJobTerminalNotice(desc, desc.status, desc.reason);
          rerender(panel);
          handleJobPrompt(desc, desc.reason);
          return;
        }
        if(job.status === "cancelled" || job.status === "timeout"){
          desc.status = job.status;
          desc.reason = job.reason || (job.status === "timeout"
            ? "生成超时，请稍后重试或改用复制 Prompt。"
            : "已取消生成。");
          stopClock(desc);
          delete jobMap(desc.kind)[desc.key];
          markJobTerminalNotice(desc, desc.status, desc.reason);
          rerender(panel);
          F.toast(desc.reason);
          return;
        }
        desc.elapsedMs = job.elapsed_ms || desc.elapsedMs;
        if(job.status === "running" && desc.status === "queued") desc.status = "running";
        updateClockDisplay(desc);
        desc.pollTimer = setTimeout(tick, 800);
      }catch(err){
        desc.status = "failed";
        desc.reason = "任务状态查询失败：" + err.message;
        stopClock(desc);
        delete jobMap(desc.kind)[desc.key];
        markJobTerminalNotice(desc, "failed", desc.reason);
        rerender(panel);
        F.toast(desc.reason);
      }
    };
    desc.pollTimer = setTimeout(tick, 250);
  }

  function startAiJob(panel, kind, problemId, actionName, opts){
    const key = jobKeyFor(problemId);
    const map = jobMap(kind);
    const existing = map[key];
    if(existing && (existing.status === "queued" || existing.status === "running")){
      F.toast("该题正在生成中，请稍候…");
      return;
    }
    const desc = {
      key: key, kind: kind, course: D.slug, problemId: problemId, actionName: actionName,
      status: "running", jobId: "", prompt: "", reason: "",
      startedAt: Date.now(), elapsedMs: 0, cancelRequested: false,
      pollTimer: null, clockTimer: null,
      surface: (opts && opts.surface) || "card",
      onSuccess: (opts && opts.onSuccess) || null,
    };
    map[key] = desc;
    delete noticeMap(kind)[key];
    if(opts && typeof opts.onStart === "function") opts.onStart(desc);
    startClock(desc);
    rerender(panel);
    F.api("/api/action", {method: "POST", body: JSON.stringify({
      action: actionName,
      args: {course: D.slug, problem_id: problemId || "", mode: "auto"}})})
      .then(res=>{
        if(!res) return;
        if(res.mode === "prompt" || !res.job_id){
          desc.prompt = res.prompt || "";
          desc.status = res.mode === "prompt" ? "needs_prompt" : "failed";
          desc.reason = res.reason || "工作台 LLM 未启用或生成失败，已降级为复制 Prompt。";
          stopClock(desc);
          delete jobMap(kind)[key];
          markJobTerminalNotice(desc, desc.status, desc.reason);
          rerender(panel);
          handleJobPrompt(desc, desc.reason);
          return;
        }
        desc.jobId = res.job_id || (res.job && res.job.id) || "";
        desc.prompt = res.prompt || (res.job && res.job.prompt) || "";
        if(desc.cancelRequested){ cancelServerJob(desc); return; }
        pollJob(panel, desc);
      })
      .catch(err=>{
        desc.status = "failed";
        desc.reason = "请求失败：" + err.message;
        stopClock(desc);
        delete jobMap(kind)[key];
        markJobTerminalNotice(desc, "failed", desc.reason);
        rerender(panel);
        F.toast(desc.reason);
      });
  }

  function cancelJobByUser(panel, kind, problemId){
    const key = jobKeyFor(problemId);
    const desc = jobMap(kind)[key];
    if(!desc) return;
    desc.cancelRequested = true;
    desc.status = "cancelled";
    desc.reason = "已取消生成。";
    stopClock(desc);
    delete jobMap(kind)[key];
    markJobTerminalNotice(desc, "cancelled", desc.reason);
    cancelServerJob(desc);
    rerender(panel);
    F.toast(desc.reason);
  }

  function requestPromptByUser(panel, kind, problemId){
    const key = jobKeyFor(problemId);
    const desc = jobMap(kind)[key];
    if(desc){
      if(desc.status === "running" || desc.status === "queued"){
        desc.cancelRequested = true;
        desc.status = "cancelled";
        stopClock(desc);
        delete jobMap(kind)[key];
        markJobTerminalNotice(desc, "cancelled", "已改用复制 Prompt。");
        cancelServerJob(desc);
        rerender(panel);
      }
      if(desc.prompt){ handleJobPrompt(desc, ""); return; }
    }
    const notice = noticeMap(kind)[key];
    if(notice && notice.prompt){ openPromptDrawer(kind, notice.prompt, notice.reason, problemId); return; }
    const actionName = kind === "variant" ? "drill.variant"
      : kind === "solution" ? "drill.solution" : "drill.reformat";
    const course = (desc && desc.course) || D.slug;
    F.action(actionName, {course: course, problem_id: problemId || "", mode: "prompt"})
      .then(res=>{ openPromptDrawer(kind, (res && res.prompt) || "", "", problemId); })
      .catch(err=>F.toast(err.message));
  }

  function jobIdleButtons(kind, problemId){
    const map = jobMap(kind), kmap = noticeMap(kind);
    const key = jobKeyFor(problemId);
    const desc = map[key];
    if(desc && (desc.status === "queued" || desc.status === "running")){
      const label = kind === "variant" ? "正在生成变式…"
        : kind === "reformat" ? "正在重排并补全…" : "正在生成解答…";
      return `<span class="sp-job-running" data-job-box="${kind}" data-job-key="${esc(key)}">
          <span class="sp-job-spinner"></span>
          <span data-job-label="${kind}">${label} <b data-job-clock="${kind}" data-job-key="${esc(key)}">0s</b></span>
          <button class="btn small" data-job-cancel="${kind}" data-job-problem="${esc(problemId)}">取消</button>
          <button class="btn small ghost" data-job-prompt="${kind}" data-job-problem="${esc(problemId)}">改用复制 Prompt</button>
        </span>`;
    }
    const notice = kmap[key];
    if(notice && (notice.status === "cancelled" || notice.status === "timeout" ||
                  notice.status === "failed" || notice.status === "invalid" || notice.status === "needs_prompt")){
      return `<span class="meta" data-job-terminal="${esc(notice.status)}">${esc(notice.reason || "生成未完成")}</span>
        ${notice.status !== "invalid" && notice.status !== "needs_prompt"
          ? `<button class="btn small ghost" data-job-prompt="${kind}" data-job-problem="${esc(problemId)}">改用复制 Prompt</button>` : ""}`;
    }
    return "";
  }

  /* ---------- 题库/会话视图 ---------- */
  function renderDrillSetup(panel, box){
    const buckets = D.buckets || {totals: {}};
    const setup = D.setup;
    const totals = buckets.totals || {};
    const modePills = DRILL_MODES.map(item=>
      `<button class="pill ${setup.mode === item.value ? "active" : ""}" data-drill-mode="${item.value}">
        <span>${esc(item.label)}</span></button>`).join("");
    let body = "";
    if(setup.mode === "gradient"){
      body = `<div class="sp-drill-buckets">${(buckets.buckets || []).map(row=>`
        <button class="sp-drill-bucket ${setup.bucket === row.name ? "active" : ""}"
            data-drill-bucket="${esc(row.name)}">
          <b>${esc(row.name)}</b> ${row.thin ? badge("slate", "薄") : ""}
          <span class="meta">${row.total} 题 · 易 ${row.easy} / 中 ${row.mid} / 难 ${row.hard}
            ${row.cross ? ` · 跨专题 ${row.cross}` : ""}
            ${(row.p1 || row.p2) ? ` · 真题 ${row.p1 || 0} / 笔记 ${row.p2 || 0}` : ""}</span>
        </button>`).join("") || `<div class="empty">本课没有可用的专题桶。</div>`}</div>
        <div class="sp-drill-controls">
          <label>快筛题数<select data-drill-screen>${[0, 1, 2, 3].map(n=>
            `<option value="${n}" ${setup.screen === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <label>易/中/难每档<select data-drill-pertier>${[1, 2, 3, 4].map(n=>
            `<option value="${n}" ${setup.perTier === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        </div>`;
    }else if(setup.mode === "note"){
      const noteBuckets = buckets.note_buckets || [];
      body = `<div class="sp-drill-controls">
          <label>讲次/章节<select data-drill-notebucket>
            <option value="">全部讲次</option>
            ${noteBuckets.map(row=>`<option value="${esc(row.name)}"
              ${setup.noteBucket === row.name ? "selected" : ""}>${esc(row.name)}（${row.total}）</option>`).join("")}
          </select></label>
          <label>题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        </div>
        <div class="meta">P2 笔记例题 / 习题课 / 课后自测共 ${totals.p2 || 0} 道（由笔记旁挂索引抽取，含解答与易错点）。</div>
        ${totals.p2 ? "" : `<div class="empty">本课暂无 P2 题目；可先运行笔记题目抽取脚本，或改用真题/外部梯度。</div>`}`;
    }else if(setup.mode === "exam"){
      body = `<div class="sp-drill-controls">
          <label>真题题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        </div>
        <div class="meta">P1 题库可用 ${totals.p1 || 0} 道（core 真题 ${totals.bank_core || 0} 道优先；excluded/prereq 已过滤）。限时模考请走「考试」页。</div>
        ${totals.p1 ? "" : `<div class="empty">本课没有可用真题/题库题。</div>`}`;
    }else if(setup.mode === "wrong"){
      body = `<div class="sp-drill-controls">
          <label>复测题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <label><input type="checkbox" data-drill-variants ${setup.includeVariants ? "checked" : ""}> 含 AI 同构变式</label>
        </div>
        <div class="meta">跨轮薄弱错题本：活跃红/黄错题 ${totals.weak_active || 0} 道（答绿自动销账，变式挂在原题下）。</div>
        ${totals.weak_active ? "" : `<div class="empty">错题本为空；先做一轮题并自评红/黄。</div>`}`;
    }else{
      body = `<div class="sp-drill-controls">
          <label>综合题数<select data-drill-count>${[3, 4, 6, 8, 10, 12].map(n=>
            `<option value="${n}" ${setup.count === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
          <span class="meta">跨专题外部题 → P1 真题 → P2 笔记/习题课递补；core 真题 ${totals.bank_core || 0} 道。</span>
        </div>`;
    }
    const canStart = setup.mode === "gradient" ? (buckets.buckets || []).length
      : setup.mode === "note" ? totals.p2
      : setup.mode === "exam" ? totals.p1
      : setup.mode === "wrong" ? totals.weak_active : true;
    box.innerHTML = drillHeadHtml(`做题检漏 · ${courseName(D.slug)}`,
        badge("blue", "组卷")) +
      `<div class="sprint-card">
        <div class="pill-row">${modePills}</div>
        <div class="meta">题源筛选（作用于组卷池；「仅错题」请直接使用薄弱错题本模式）：</div>
        ${sourceFilterPills()}
        ${body}
        <div class="meta">4 级题源：P1 真题 ${totals.p1 || 0} · P2 笔记/习题课 ${totals.p2 || 0} ·
          P3 外部 ${ (totals.p3_ext || 0) + (totals.p3_oj || 0) }（外部题库 ${totals.p3_ext || 0} / OJ ${totals.p3_oj || 0}）·
          P4 AI 变式 ${totals.p4_ai || 0}。自评红/黄/绿回写知识砖并记入跨轮错题本。</div>
        <div class="actions" style="margin-top:8px">
          <button class="btn small primary" data-drill-start ${canStart ? "" : "disabled"}>开始刷题</button>
        </div>
      </div>`;
  }

  function renderDrillResume(panel, box){
    const session = D.session;
    const total = session.queue.length;
    box.innerHTML = drillHeadHtml(`做题检漏 · ${courseName(D.slug)}`,
        badge("amber", "有未完成会话")) +
      `<div class="sprint-card">
        <div class="meta">${drillModeLabel(session)} · 进度 ${session.pos}/${total}
          · 创建于 ${esc(String(session.created_at || "").slice(0, 16).replace("T", " "))}</div>
        ${drillSummaryHtml(D.summary || {})}
        <div class="actions" style="margin-top:8px">
          <button class="btn small primary" data-drill-continue>继续本轮</button>
          <button class="btn small" data-drill-new>开始新一轮</button>
        </div>
      </div>`;
  }

  function renderDrillProblem(panel, box){
    const session = D.session;
    const problem = session.queue[session.pos];
    const state = (session.results || {})[problem.problem_id] || {};
    const total = session.queue.length;
    const pct = Math.round(session.pos / total * 100);
    const tier = DRILL_TIER[problem.tier] || problem.tier;
    const kpInfo = relevantKps(problem);
    const kpHtml = kpInfo.chosen.length
      ? `<div class="meta sp-drill-kps">关联考点：${esc(kpInfo.chosen.join("、"))}${kpInfo.total > kpInfo.chosen.length ? `（其余 ${kpInfo.rest.length} 个已折叠）` : ""}
          ${kpInfo.rest.length ? `<details class="sp-kp-more"><summary>展开其余 ${kpInfo.rest.length} 个关联考点</summary>
            <div class="meta" style="margin-top:4px">${esc(kpInfo.rest.join("、"))}</div></details>` : ""}</div>`
      : "";
    const hints = problem.hints || [];
    const used = Math.min(Number(state.hints_used || 0), hints.length);
    const hasHints = hints.length > 0;
    const hasAnswer = !!(problem.answer_md && String(problem.answer_md).trim());
    const solKey = jobKeyFor(problem.problem_id);
    const cachedSol = D.solutionCache[solKey] || null;
    const cachedReformat = D.reformatCache[solKey] || null;
    const showAiSolution = !hasAnswer;
    const titleInfo = splitTitleSpoiler(problem.title);
    const titleRevealed = !!state.revealed || (showAiSolution && !!cachedSol);
    const titleHtml = (titleInfo.main || titleInfo.spoiler)
      ? `<div class="sp-drill-title" data-drill-title>${esc(drillMathText(titleInfo.main))}${titleRevealed && titleInfo.spoiler ? " — " + esc(drillMathText(titleInfo.spoiler)) : ""}</div>`
      : "";
    const hintsHtml = hints.slice(0, used).map((hint, i)=>
      `<div class="sp-drill-hint"><span class="meta">提示 ${i + 1}/${hints.length}</span><br>${esc(drillMathText(hint))}</div>`).join("");
    const showNextHint = hasHints && used < hints.length;
    const showRevealAnswer = hasAnswer && !state.revealed;
    const showRevealHintChain = !hasAnswer && hasHints && !state.revealed && used < hints.length;
    const hintsTitleHtml = hasHints
      ? `<div class="sec-title">渐进提示 ${used}/${hints.length}</div>
        ${hintsHtml || `<div class="meta">先自己做；卡壳再用下一级提示。</div>`}`
      : "";
    const hintActionsHtml = (showNextHint || showRevealAnswer || showRevealHintChain)
      ? `<div class="sp-drill-hint-actions">
          ${showNextHint ? `<button class="btn small" data-drill-hint>下一级提示</button>` : ""}
          ${showRevealAnswer ? `<button class="btn small primary" data-drill-reveal>显示参考解答</button>` : ""}
          ${showRevealHintChain ? `<button class="btn small" data-drill-reveal>展开全部提示链</button>` : ""}
        </div>` : "";

    const collapseBtn = `<button class="btn small ghost" data-drill-collapse>收起答案</button>`;
    let answerBlock = "";
    if(state.revealed && hasAnswer){
      const parsed = splitAnswerDisclaimer(problem.answer_md);
      const view = cachedReformat && D.answerView[solKey] !== "original" ? "reformat" : "original";
      const reformatJob = D.jobs.reformat ? D.jobs.reformat[solKey] : null;
      const reformatRunning = reformatJob && (reformatJob.status === "running" || reformatJob.status === "queued");
      const reformatIdle = jobIdleButtons("reformat", problem.problem_id);
      let tools = "";
      if(cachedReformat){
        tools += `<button class="btn small ghost" data-answer-view="${view === "reformat" ? "original" : "reformat"}">${view === "reformat" ? "查看原始解析" : "查看 AI 重排步骤"}</button>`;
      }else if(["bank", "note", "exercise", "selftest"].includes(String(problem.source || ""))){
        if(reformatRunning){
          tools += jobIdleButtons("reformat", problem.problem_id);
        }else{
          tools += `<button class="btn small ghost" data-drill-reformat="${esc(problem.problem_id)}">AI 重排并补全严密步骤</button>`;
          if(reformatJob) tools += jobIdleButtons("reformat", problem.problem_id);
        }
      }
      const headBadge = view === "reformat"
        ? `${badge("violet", AI_LABEL)} <span class="meta">${esc(String((cachedReformat || {}).generated_at || "").slice(0, 16).replace("T", " "))}${(cachedReformat || {}).backend ? " · " + esc(cachedReformat.backend) : ""}</span>`
        : (parsed.disclaimer ? `<span class="sp-answer-src" title="${esc(parsed.disclaimer)}">来源说明 ⓘ</span>` : "");
      answerBlock = `<div class="sp-answer-wrap">
        <div class="sp-answer-head"><div class="sec-title" style="margin:0">参考解答 ${headBadge}</div>${collapseBtn}</div>
        <div class="md sp-drill-answer" data-answer-body="${view}"></div>
        ${view === "reformat" && cachedReformat && cachedReformat.self_check
          ? `<div class="sp-self-check"><div class="sec-title" style="margin:0 0 4px">自检验算</div><div class="md" data-self-check></div></div>` : ""}
        ${tools ? `<div class="sp-drill-hint-actions" data-answer-tools>${tools}</div>` : ""}
        <div class="sp-answer-foot">${collapseBtn}</div>
      </div>`;
    }
    const pitfallHtml = (state.revealed && problem.pitfall_md)
      ? `<div class="sec-title" style="margin-top:8px">考前暗示与易错点</div><div class="md">${RT.mdToHtml(problem.pitfall_md)}</div>` : "";

    const solJob = D.jobs.solution ? D.jobs.solution[solKey] : null;
    let aiSolutionControls = "";
    let solHtml = "";
    if(showAiSolution){
      if(solJob && (solJob.status === "running" || solJob.status === "queued")){
        aiSolutionControls = `<div class="sp-drill-hint-actions">${jobIdleButtons("solution", problem.problem_id)}</div>`;
      }else{
        const idle = jobIdleButtons("solution", problem.problem_id);
        aiSolutionControls = `<div class="sp-drill-hint-actions">
          <button class="btn small primary" data-drill-solution="${esc(problem.problem_id)}" ${D.busy ? "disabled" : ""}>${cachedSol ? "重新生成 AI 参考解答" : "AI 生成本题完整解答"}</button>
          ${idle}
          <span class="meta">用户主动触发 · 后台异步 · 结果缓存复用 · 不覆盖原题源 · ${esc(AI_LABEL)}</span>
        </div>`;
      }
      if(cachedSol){
        solHtml = `<div class="sp-ai-solution" data-ai-solution>
          <div class="sp-ai-notice">${badge("violet", AI_LABEL)} ${esc(cachedSol.notice || AI_SOLUTION_NOTICE)}
            <span class="meta"> · ${esc(String(cachedSol.generated_at || "").slice(0, 16).replace("T", " "))}${cachedSol.backend ? " · " + esc(cachedSol.backend) : ""}</span></div>
          <div class="md" data-ai-sol-body></div>
          ${cachedSol.self_check ? `<div class="sp-self-check"><div class="sec-title" style="margin:0 0 4px">自检验算</div><div class="md" data-ai-sol-selfcheck></div></div>` : ""}
        </div>`;
      }
    }

    const candidates = problem.candidates || [];
    const isAi = problem.source === "ai_generated";
    const confidence = String(problem.match_confidence || (candidates.length ? "weak" : "none"));
    const confident = CONFIDENT_LEVELS.includes(confidence);
    const confLabel = confidence === "exact" ? "高置信 · 精确锚点"
      : confidence === "method" ? "高置信 · 方法匹配"
      : confidence === "weak" ? "低置信 · 默认不写砖"
      : "无匹配 · 仅记练习";
    const confChip = `<span class="sp-conf-chip ${confident ? "high" : "low"}" data-match-confidence="${esc(confidence)}">${esc(confLabel)}</span>`;
    const options = candidates.map((brick, i)=>
      `<option value="${esc(brick.brick_id)}" ${confident && i === 0 ? "selected" : ""}>${esc(drillBrickOptionLabel(brick))}</option>`).join("");
    const emptySelected = (!confident || !candidates.length) ? "selected" : "";
    const brickSelectHtml = `<div class="sp-drill-brick-row">
        <select class="sp-drill-brick-select" data-drill-brick-select aria-label="回写知识砖选择">
          ${options}
          <option value="" ${emptySelected}>仅记练习 / 不写砖</option>
        </select>
      </div>`;
    const brickNote = !candidates.length
      ? "未匹配到可靠知识砖 · 仅记练习（不写砖）"
      : (confident
        ? "默认选 #1；可改选或选“仅记练习 / 不写砖”" + (isAi ? "" : " · 红/黄自动记入跨轮错题本")
        : "低置信候选：默认「仅记练习 / 不写砖」，不污染掌握度；可展开知识点核对后手动改选" + (isAi ? "" : " · 红/黄仍记入跨轮错题本"));

    const aiMeta = problem.ai_meta || null;
    const aiHtml = aiMeta
      ? `<div class="sp-ai-notice">${badge("violet", "ai_generated")} ${esc(aiMeta.notice || AI_NOTICE)}
          ${aiMeta.change_summary ? `<br><span class="meta">变式改动：${esc(aiMeta.change_summary)}</span>` : ""}
          ${aiMeta.origin_problem_id ? `<br><span class="meta">原题：${esc(aiMeta.origin_problem_id)} · ${esc(aiMeta.backend || "")}${aiMeta.imported ? " · 手动导入" : ""} · ${esc(AI_LABEL)}</span>` : ""}</div>`
      : "";

    const variantKey = solKey;
    const variantJob = D.jobs.variant ? D.jobs.variant[variantKey] : null;
    const variantNotice = D.notices.variant ? D.notices.variant[variantKey] : null;
    let variantNoticeHtml = "";
    if(variantNotice && variantNotice.status === "succeeded" && variantNotice.problem){
      const vp = variantNotice.problem;
      const isSessionPlacement = variantNotice.placement === "session";
      variantNoticeHtml = `<div class="sp-drill-notice ready" data-variant-result="${esc(problem.problem_id)}">
        <div class="sp-notice-text">${badge("violet", AI_LABEL)} 变式已就绪：<b>${esc(drillShortBrickTitle(vp.title || "同构变式复测", 34))}</b>
          <span class="meta">${isSessionPlacement ? "已排在本轮原题之后（未自动跳题）" : "已挂到原题错题本下"}</span></div>
        ${isSessionPlacement
          ? `<button class="btn small primary" data-drill-jump="${esc(vp.problem_id)}">立即查看这道变式</button>`
          : `<button class="btn small" data-drill-weakbook>打开薄弱错题本</button>`}
        <button class="btn small ghost" data-dismiss-variant="${esc(problem.problem_id)}">知道了</button>
      </div>`;
    }
    let variantControl = "";
    if(isAi){
      variantControl = `<span class="meta">AI 补题仅用于复测，不再嵌套生成变式（${esc(AI_LABEL)}）。</span>`;
    }else if(variantJob && (variantJob.status === "running" || variantJob.status === "queued")){
      variantControl = jobIdleButtons("variant", problem.problem_id);
    }else{
      variantControl = `<button class="btn small" data-drill-variant="${esc(problem.problem_id)}" ${D.busy ? "disabled" : ""}>AI 同构变式复测</button>
        ${jobIdleButtons("variant", problem.problem_id)}`;
    }

    const tbMeta = session.mode === "textbook_pass" ? (session.textbook || {}) : {};
    const kpJumpBtn = (tbMeta.section_id || tbMeta.chapter_id)
      ? `<button type="button" class="btn small sp-kp-btn" data-kp-from-drill data-kp-section="${esc(tbMeta.section_id || "")}" data-kp-chapter="${esc(tbMeta.chapter_id || "")}">${tbMeta.section_id ? "回到对应知识点" : "回到本章知识点"}</button>`
      : "";
    const firstCand = (candidates && candidates[0]) || {};
    const noteAnchor = (problem.note_anchor && typeof problem.note_anchor === "object")
      ? problem.note_anchor : {};
    const jumpStem = String(problem.lecture_stem || noteAnchor.lecture_stem || firstCand.lecture_stem || "").trim();
    const jumpBrickId = String(noteAnchor.brick_id || firstCand.brick_id || "").trim();
    const noteJumpBtn = jumpStem
      ? `<button type="button" class="btn small ghost" data-drill-jump-notes="${esc(jumpStem)}" data-drill-jump-brick="${esc(jumpBrickId)}">回到对应知识点/讲义</button>`
      : "";
    const cardMod = window.FolioForgeItemCard;
    const basket = window.FolioForgeExamBasket;
    const basketBtnHtml = cardMod
      ? cardMod.basketToggleHtml(drillBasketPayload(problem), null, {basket, className: "btn small ghost"})
      : "";
    box.innerHTML = drillHeadHtml("做题检漏",
        badge("blue", tier) + sourceBadge(problem) +
        (problem.cross ? badge("slate", "跨专题") : "") +
        `<span class="meta">${session.pos + 1}/${total} · ${drillModeLabel(session)}</span>` + kpJumpBtn) +
      `<div class="sp-drill-progress"><i style="width:${pct}%"></i></div>
      ${aiHtml}
      ${variantNoticeHtml}
      <div class="sprint-card sp-drill-card" data-drill-section="stem">
        ${kpHtml}
        ${titleHtml}
        ${drillStemHtml(problem)}
        ${problem.url ? `<div class="actions"><a class="btn small ghost" href="${esc(problem.url)}" target="_blank" rel="noreferrer">OJ 原题链接</a></div>` : ""}
      </div>
      <div class="sprint-card sp-drill-card" data-drill-section="hints">
        ${hintsTitleHtml}
        ${answerBlock}
        ${pitfallHtml}
        ${hintActionsHtml}
        ${aiSolutionControls}
        ${solHtml}
      </div>
      <div class="sprint-card sp-drill-card sp-drill-actionbar" data-drill-section="actions">
        <div class="sp-drill-grade">
          <button class="btn small" data-drill-grade="red" style="color:var(--red)">红 · 不会</button>
          <button class="btn small" data-drill-grade="yellow" style="color:var(--amber)">黄 · 模糊</button>
          <button class="btn small" data-drill-grade="green" style="color:var(--green)">绿 · 会</button>
        </div>
        <div class="sp-drill-nav">
          <button class="btn small" data-drill-nav="prev" ${session.pos === 0 ? "disabled" : ""}>上一题</button>
          <button class="btn small" data-drill-nav="next">下一题</button>
          <button class="btn small ghost" data-drill-skip>跳过</button>
        </div>
        <div class="sp-drill-ai-row">
          ${variantControl}
          ${noteJumpBtn}
          ${basketBtnHtml}
        </div>
        <span class="sp-drill-keys" data-drill-keys>快捷键：Space 提示/答案 · 1/2/3 红/黄/绿 · ←/→ 上一题/下一题 · k 知识点</span>
      </div>
      <div class="sprint-card sp-drill-card" data-drill-section="brick">
        <div class="sec-title" style="margin:2px 0 2px">回写知识砖 ${confChip}</div>
        ${brickSelectHtml}
        <div class="meta">${brickNote}</div>
      </div>
      ${kpDrawerShell(problem)}`;

    /* 复杂 Markdown（含 \boxed 结论块）在 DOM 挂载后渲染 */
    const answerEl = box.querySelector("[data-answer-body]");
    if(answerEl && state.revealed && hasAnswer){
      const parsed = splitAnswerDisclaimer(problem.answer_md);
      const view = cachedReformat && D.answerView[solKey] !== "original" ? "reformat" : "original";
      renderRichMd(answerEl, view === "reformat" ? cachedReformat.solution_md : parsed.body);
      const selfEl = box.querySelector("[data-self-check]");
      if(selfEl && cachedReformat) renderRichMd(selfEl, cachedReformat.self_check || "");
    }
    if(cachedSol && showAiSolution){
      const solBody = box.querySelector("[data-ai-sol-body]");
      if(solBody) renderRichMd(solBody, cachedSol.solution_md || "");
      const solSelf = box.querySelector("[data-ai-sol-selfcheck]");
      if(solSelf) renderRichMd(solSelf, cachedSol.self_check || "");
    }
    RT.renderMath(box);
    ensureSharedBasket(()=>{
      const cMod = window.FolioForgeItemCard;
      const bApi = window.FolioForgeExamBasket;
      if(!cMod || !bApi) return;
      const aiRow = box.querySelector(".sp-drill-ai-row");
      if(aiRow && !aiRow.querySelector("[data-basket-toggle]")){
        aiRow.insertAdjacentHTML("beforeend",
          cMod.basketToggleHtml(drillBasketPayload(problem), null, {basket: bApi, className: "btn small ghost"}));
      }
      cMod.bindBasketButtons(box, null, bApi);
      cMod.syncButtons(box, bApi);
    });

    /* 懒加载只读 AI 缓存（不触发任何 LLM 调用） */
    if(!D.aiFetched[solKey]){
      D.aiFetched[solKey] = true;
      F.api("/api/drill/solution?course=" + encodeURIComponent(D.slug) +
        "&problem_id=" + encodeURIComponent(problem.problem_id))
        .then(data=>{
          let changed = false;
          const sol = (data && data.solution) || null;
          const ref = (data && data.reformat) || null;
          if(JSON.stringify(D.solutionCache[solKey] || null) !== JSON.stringify(sol)){
            D.solutionCache[solKey] = sol; changed = true;
          }
          if(JSON.stringify(D.reformatCache[solKey] || null) !== JSON.stringify(ref)){
            D.reformatCache[solKey] = ref; changed = true;
          }
          if(changed && D.active && D.session &&
             (D.session.queue[D.session.pos] || {}).problem_id === problem.problem_id) rerender(panel);
        })
        .catch(()=>{ D.solutionCache[solKey] = D.solutionCache[solKey] || null; });
    }
  }

  function renderDrillFinished(panel, box){
    const session = D.session;
    const summary = D.summary || {};
    const weak = (summary.wrong || 0) + (summary.partial || 0);
    const aiCount = session.queue.filter(p=>p.source === "ai_generated").length;
    box.innerHTML = drillHeadHtml(`做题检漏 · ${courseName(D.slug)}`,
        badge("green", "本轮完成")) +
      `<div class="sprint-card">
        <div class="meta">${drillModeLabel(session)} · 共 ${session.queue.length} 题${aiCount ? `（含 AI 变式 ${aiCount}）` : ""}</div>
        ${drillSummaryHtml(summary)}
        <div class="actions" style="margin-top:8px">
          <button class="btn small primary" data-drill-redo ${weak ? "" : "disabled"}>只重练本轮红/黄题（${weak}）</button>
          <button class="btn small" data-drill-weakbook>薄弱错题本（跨轮）</button>
          <button class="btn small" data-drill-new>再来一轮</button>
        </div>
        <div class="meta">红/黄题已记入跨轮错题本；可对原题生成 AI 同构变式复测（${esc(AI_LABEL)}）。</div>
      </div>`;
  }

  function renderActive(panel, box){
    ensureStyles();
    D.lastPanel = panel || D.lastPanel;
    if(!D.buckets && !D.session){
      box.innerHTML = `<div class="empty">刷题数据加载中…</div>`;
      return;
    }
    if(D.resumeOffer && D.session){
      renderDrillResume(panel, box);
    }else if(!D.session){
      renderDrillSetup(panel, box);
    }else if(D.session.pos >= D.session.queue.length){
      renderDrillFinished(panel, box);
    }else{
      renderDrillProblem(panel, box);
    }
    bindDrill(panel, box);
  }

  /* ---------- 动作 ---------- */
  async function callDrillAction(name, args){
    if(D.busy) return null;
    D.busy = true;
    try{
      const res = await F.action(name, Object.assign({course: D.slug}, args || {}));
      if(res && res.session){
        D.session = res.session;
        D.summary = res.summary || D.summary;
        D.resumeOffer = false;
      }
      return res;
    }catch(err){
      F.toast(err.message);
      return null;
    }finally{
      D.busy = false;
    }
  }

  async function gradeCurrent(panel, box, rating){
    const select = box.querySelector("[data-drill-brick-select]");
    const brickId = select ? select.value : "";
    const res = await callDrillAction("drill.grade", {
      rating: rating, brick_id: brickId, write: !!brickId});
    if(res){
      if(res.mastery_record) F.toast("已回写知识砖：" + res.mastery_record.status);
      rerender(panel);
    }
  }

  async function jumpToVariant(panel, variantId){
    const res = await callDrillAction("drill.jump", {problem_id: variantId});
    if(res){
      if(D.session){
        for(const key of Object.keys(D.notices.variant || {})) delete D.notices.variant[key];
      }
      rerender(panel);
      return;
    }
    /* 后端不可用时按本地会话队列兜底跳转 */
    if(D.session && Array.isArray(D.session.queue)){
      const idx = D.session.queue.findIndex(q=>q.problem_id === variantId);
      if(idx >= 0){ D.session.pos = idx; rerender(panel); }
    }
  }

  function bindDrill(panel, box){
    const rerenderLocal = ()=>rerender(panel);
    const back = box.querySelector("[data-drill-back]");
    if(back) back.onclick = ()=>backToCourse(panel);
    box.querySelectorAll("[data-kp-from-drill]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        if(!F.openKpReader){ F.toast("知识点速读器未加载"); return; }
        const sid = btn.dataset.kpSection || "";
        const cid = btn.dataset.kpChapter || "";
        const opts = {from: "drill"};
        if(sid){ opts.section_id = sid; if(cid) opts.chapter_id = ""; }
        else if(cid){ opts.chapter_id = cid; }
        F.openKpReader(panel, D.slug, opts);
      };
    });
    box.querySelectorAll("[data-drill-jump-notes]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        const stem = btn.dataset.drillJumpNotes || "";
        const brickId = btn.dataset.drillJumpBrick || "";
        if(!stem){ F.toast("该题暂无关联讲义锚点"); return; }
        if(F.openNotesLecture){
          F.openNotesLecture(D.slug, stem, {
            highlightBrick: brickId,
            returnTab: "recall",
            returnLabel: "← 返回刷题",
          });
        }
        F.switchTab("notes");
      };
    });
    box.querySelectorAll("[data-drill-mode]").forEach(btn=>{
      btn.onclick = ()=>{ D.setup.mode = btn.dataset.drillMode; rerenderLocal(); };
    });
    box.querySelectorAll("[data-source-filter]").forEach(btn=>{
      btn.onclick = ()=>{
        D.setup.sources = btn.dataset.sourceFilter;
        if(D.setup.sources === "wrong") D.setup.mode = "wrong";
        rerenderLocal();
      };
    });
    box.querySelectorAll("[data-drill-bucket]").forEach(btn=>{
      btn.onclick = ()=>{ D.setup.bucket = btn.dataset.drillBucket; rerenderLocal(); };
    });
    const screen = box.querySelector("[data-drill-screen]");
    if(screen) screen.onchange = ()=>{ D.setup.screen = Number(screen.value); };
    const pertier = box.querySelector("[data-drill-pertier]");
    if(pertier) pertier.onchange = ()=>{ D.setup.perTier = Number(pertier.value); };
    const count = box.querySelector("[data-drill-count]");
    if(count) count.onchange = ()=>{ D.setup.count = Number(count.value); };
    const noteBucket = box.querySelector("[data-drill-notebucket]");
    if(noteBucket) noteBucket.onchange = ()=>{ D.setup.noteBucket = noteBucket.value; };
    const variants = box.querySelector("[data-drill-variants]");
    if(variants) variants.onchange = ()=>{ D.setup.includeVariants = variants.checked; };
    const start = box.querySelector("[data-drill-start]");
    if(start) start.onclick = async ()=>{
      const setup = D.setup;
      if(setup.mode === "gradient" && !setup.bucket){ F.toast("请先选择一个专题桶"); return; }
      const res = await callDrillAction("drill.start", {
        mode: setup.mode,
        bucket: setup.mode === "note" ? setup.noteBucket : setup.bucket,
        screen: setup.screen, per_tier: setup.perTier, count: setup.count,
        sources: setup.sources, include_variants: setup.includeVariants,
        force: true});
      if(res) rerenderLocal();
    };
    const cont = box.querySelector("[data-drill-continue]");
    if(cont) cont.onclick = ()=>{ D.resumeOffer = false; rerenderLocal(); };
    const fresh = box.querySelector("[data-drill-new]");
    if(fresh) fresh.onclick = ()=>{
      D.session = null; D.resumeOffer = false; rerenderLocal();
    };
    const hint = box.querySelector("[data-drill-hint]");
    if(hint) hint.onclick = async ()=>{ if(await callDrillAction("drill.hint")) rerenderLocal(); };
    box.querySelectorAll("[data-drill-reveal]").forEach(btn=>{
      btn.onclick = async ()=>{ if(await callDrillAction("drill.reveal")) rerenderLocal(); };
    });
    box.querySelectorAll("[data-drill-collapse]").forEach(btn=>{
      btn.onclick = async ()=>{ if(await callDrillAction("drill.collapse")) rerenderLocal(); };
    });
    box.querySelectorAll("[data-drill-grade]").forEach(btn=>{
      btn.onclick = ()=>gradeCurrent(panel, box, btn.dataset.drillGrade);
    });
    box.querySelectorAll("[data-drill-nav]").forEach(btn=>{
      btn.onclick = async ()=>{ if(await callDrillAction("drill.nav", {dir: btn.dataset.drillNav})) rerenderLocal(); };
    });
    const skip = box.querySelector("[data-drill-skip]");
    if(skip) skip.onclick = async ()=>{ if(await callDrillAction("drill.skip")) rerenderLocal(); };
    const redo = box.querySelector("[data-drill-redo]");
    if(redo) redo.onclick = async ()=>{ if(await callDrillAction("drill.redo")) rerenderLocal(); };
    box.querySelectorAll("[data-drill-weakbook]").forEach(btn=>{
      btn.onclick = ()=>openWeakBook(panel, D.slug);
    });
    const variant = box.querySelector("[data-drill-variant]");
    if(variant) variant.onclick = ()=>{
      startAiJob(panel, "variant", variant.dataset.drillVariant, "drill.variant", {});
    };
    const solBtn = box.querySelector("[data-drill-solution]");
    if(solBtn) solBtn.onclick = ()=>{
      startAiJob(panel, "solution", solBtn.dataset.drillSolution, "drill.solution", {});
    };
    box.querySelectorAll("[data-drill-reformat]").forEach(btn=>{
      btn.onclick = ()=>{
        startAiJob(panel, "reformat", btn.dataset.drillReformat, "drill.reformat", {});
      };
    });
    box.querySelectorAll("[data-answer-view]").forEach(btn=>{
      btn.onclick = ()=>{
        const problem = D.session.queue[D.session.pos];
        const key = jobKeyFor(problem.problem_id);
        D.answerView[key] = btn.dataset.answerView;
        rerenderLocal();
      };
    });
    box.querySelectorAll("[data-job-cancel]").forEach(btn=>{
      btn.onclick = ()=>cancelJobByUser(panel, btn.dataset.jobCancel, btn.dataset.jobProblem);
    });
    box.querySelectorAll("[data-job-prompt]").forEach(btn=>{
      btn.onclick = ()=>requestPromptByUser(panel, btn.dataset.jobPrompt, btn.dataset.jobProblem);
    });
    box.querySelectorAll("[data-drill-jump]").forEach(btn=>{
      btn.onclick = ()=>jumpToVariant(panel, btn.dataset.drillJump);
    });
    box.querySelectorAll("[data-dismiss-variant]").forEach(btn=>{
      btn.onclick = ()=>{
        const key = jobKeyFor(btn.dataset.dismissVariant);
        delete D.notices.variant[key];
        rerenderLocal();
      };
    });
    box.querySelectorAll("[data-kp-drawer]").forEach(drawer=>{
      drawer.addEventListener("toggle", ()=>{
        if(drawer.open) loadKpDrawer(panel, box, drawer);
      });
    });
  }

  /* ---------- 课程首页：教材目录 · 两阶段复习 ---------- */
  function pageRangeText(start, end){
    const a = Number(start || 0), b = Number(end || 0);
    if(!a) return "";
    if(!b || b <= a) return `教材 p.${a}`;
    return `教材 p.${a}–${b}`;
  }

  function scopeTag(sec){
    const scope = String(sec.scope || sec.exam_scope || "");
    if(scope === "excluded") return sec.starred ? "选讲" : "范围外";
    if(scope === "out_of_scope") return "未讲授";
    if(scope === "prereq") return "先导";
    return "";
  }

  function masteryText(node){
    const m = (node && node.mastery) || {};
    const parts = [];
    if(m.red) parts.push(`<span style="color:var(--red)">红 ${m.red}</span>`);
    if(m.yellow) parts.push(`<span style="color:var(--amber)">黄 ${m.yellow}</span>`);
    if(m.green) parts.push(`<span style="color:var(--green)">绿 ${m.green}</span>`);
    return parts.join(" · ");
  }

  function homeHeaderHtml(slug, course, data, stats){
    const exam = (data && data.exam) || {};
    const examLabel = exam.label || "考试日期未设置";
    const statsHtml = stats
      ? `<span class="sp-home-stats">已刷 ${Number(stats.practiced || 0)} 题 · 本轮错题 ${Number(stats.wrong_open || 0)} · 待复盘知识点 ${Number(stats.review_kps_total || 0)}</span>`
      : "";
    return `<div class="sprint-head sp-home-head">
      <div class="sp-home-title"><b>${esc(course.name || courseName(slug))}</b> ${badge("blue", examLabel)}</div>
      ${statsHtml}
      ${bridge && bridge.modeSelectHtml ? bridge.modeSelectHtml(slug, "written") : ""}
      <button class="btn ghost small" id="sp-exit-focus">返回全部课程</button>
    </div>`;
  }

  function readBadgeHtml(status){
    if(status === "skimmed") return `<span class="sp-read-badge skimmed" title="该节知识点已过">✓ 已过</span>`;
    if(status === "flagged") return `<span class="sp-read-badge flagged" title="该节知识点待回头看">! 待再看</span>`;
    return `<span class="sp-read-badge unseen" title="该节知识点尚未过">○ 未过</span>`;
  }

  function sectionRowHtml(sec){
    const disabled = !sec.recommended || Number(sec.practice_total || 0) <= 0;
    const tag = scopeTag(sec);
    const mastery = masteryText(sec);
    const kpCount = Number(sec.kp_count || 0);
    const pages = pageShortRange(sec.printed_page_start, sec.printed_page_end);
    const status = String(sec.read_status || "unseen");
    return `<div class="sp-section-row ${disabled ? "muted" : ""}" data-section-row="${esc(sec.section_id)}">
      <div class="sp-sec-main">
        <div class="sp-sec-title-line">
          ${readBadgeHtml(status)}
          <b>${esc(sec.display_title || sec.title)}</b>
          ${tag ? `<span class="sp-scope-tag">${esc(tag)}</span>` : ""}
          ${sec.has_december_lecture ? `<span class="sp-dec-tag">含 12 月讲义</span>` : ""}
        </div>
        <div class="sp-sec-meta-line">
          <span>${esc(pages)}</span>
          <span>${kpCount} 个要点</span>
          ${Number(sec.practice_total || 0) ? `<span>题 ${Number(sec.done || 0)}/${Number(sec.practice_total || 0)}</span>` : ""}
          ${Number(sec.wrong_open || 0) ? `<span>错题 ${Number(sec.wrong_open)}</span>` : ""}
          ${mastery ? `<span>${mastery}</span>` : ""}
        </div>
      </div>
      <div class="sp-sec-actions">
        <button type="button" class="btn small sp-kp-btn" data-kp-section="${esc(sec.section_id)}">过知识点</button>
        <button type="button" class="btn small ${sec.recommended ? "primary" : ""}" data-start-section="${esc(sec.section_id)}" ${disabled ? "disabled" : ""}>${disabled ? "暂无题目" : "刷本节"}</button>
      </div>
    </div>`;
  }

  function pageShortRange(start, end){
    const a = Number(start || 0), b = Number(end || 0);
    if(!a) return "教材页码未登记";
    if(!b || b <= a) return `教材 p.${a}`;
    return `教材 p.${a}–${b}`;
  }

  function chapterDetailsHtml(slug, ch, outOfScope){
    const open = outOfScope ? false : (function(){
      const exp = D.expanded[slug] || {};
      if(Object.prototype.hasOwnProperty.call(exp, ch.chapter_id)) return !!exp[ch.chapter_id];
      return !!ch.default_open;
    })();
    const total = Number(ch.practice_total || 0);
    const done = Number(ch.done || 0);
    const skimmed = Number(ch.skimmed_sections || 0);
    const flagged = Number(ch.flagged_sections || 0);
    const secTotal = (ch.sections || []).length;
    const review = ch.review_pool || {};
    const reviewCount = Number(review.practice_total || 0) + Number(review.exam_count || 0);
    const reviewHtml = reviewCount ? `<div class="sp-review-row">
        <span><b>${esc(review.title || "本章综合 / 待归节")}</b> · 待归节 ${Number(review.practice_total || 0)} 题${Number(review.done || 0) ? `（已过 ${Number(review.done)}）` : ""}
          ${Number(review.exam_count || 0) ? ` · 真题 ${Number(review.exam_count)}` : ""}
          <em class="sp-review-note">本章待归节题暂无独立知识点体系，不硬造要点；可点下方「搜知识库」或直接刷题。</em></span>
        ${outOfScope ? "" : `<button class="btn small ghost" data-start-chapter="${esc(ch.chapter_id)}">刷整章</button>`}
      </div>` : "";
    const head = `<div class="sp-chapter-hd">
        <button type="button" class="sp-chapter-toggle" aria-expanded="${open ? "true" : "false"}">
          <span class="sp-chapter-title">${esc(ch.display_title || ch.title)}</span>
          ${scopeTag({scope: ch.exam_scope, starred: false}) ? `<span class="sp-scope-tag">${esc(scopeTag({scope: ch.exam_scope, starred: false}))}</span>` : ""}
          ${ch.has_december_lecture ? `<span class="sp-dec-tag">含 12 月讲义</span>` : ""}
          <span class="sp-chapter-pages">${esc(pageRangeText(ch.printed_page_start, ch.printed_page_end))}</span>
          <span class="sp-chapter-summary">已过 ${skimmed}/${secTotal} 节 · 题 ${done}/${total}${flagged ? ` · ! 待再看 ${flagged}` : ""}</span>
        </button>
        <span class="sp-chapter-actions">
          <button type="button" class="btn small sp-kp-btn" data-kp-chapter="${esc(ch.chapter_id)}">过知识点</button>
          ${outOfScope ? `<span class="meta">范围外 / 略讲</span>` : (total > 0 ? `<button type="button" class="btn small ${ch.default_open ? "primary" : ""} sp-chapter-go" data-start-chapter="${esc(ch.chapter_id)}">刷本章</button>` : `<span class="meta">暂无题目</span>`)}
        </span>
      </div>`;
    const sectionsHtml = (ch.sections || []).map(sec=>sectionRowHtml(sec)).join("");
    const noteHtml = outOfScope
      ? `<div class="sp-review-row">该章绝大部分为未讲授 / 不考内容（excluded ${Math.round(Number(ch.excluded_ratio || 0) * 100)}%），默认折叠备查；「过知识点」仅作范围外查阅，不计入主线进度。</div>`
      : "";
    return `<div class="sp-chapter ${outOfScope ? "out-scope" : ""} ${open ? "is-open" : ""}" data-chapter-id="${esc(ch.chapter_id)}">
      ${head}
      <details class="sp-chapter-det" data-chapter-id="${esc(ch.chapter_id)}" ${open ? "open" : ""}>
        <summary class="sr-only-summary">${esc(ch.display_title || ch.title)}</summary>
        <div class="sp-chapter-body">${noteHtml}${sectionsHtml}${reviewHtml}</div>
      </details>
    </div>`;
  }

  function stageOneHtml(slug, data){
    const chapters = data.chapters || [];
    const normal = chapters.filter(ch=>!ch.is_out_of_scope);
    const outScope = chapters.filter(ch=>ch.is_out_of_scope);
    const continueHtml = data.continue
      ? `<div class="sprint-card sp-continue-bar">
          <div><div class="sp-continue-title">继续上次练习</div>
            <div class="meta">${esc(data.continue.title)} · 第 ${Number(data.continue.pos)}/${Number(data.continue.total)} 题</div></div>
          <button class="btn primary" data-textbook-continue>继续练习 →</button>
        </div>`
      : "";
    const kc = data.kp_continue;
    const kpContinueHtml = kc
      ? `<div class="sp-kp-continue-bar">
          <div class="sp-kp-continue-text">
            <b>${kc.fallback ? "开始顺过知识点" : "继续顺过知识点"}</b>
            <span class="meta">${esc(kc.label || "")}${kc.fallback ? " · 默认从当前章第一节开始" : " · 上次读到这里"}</span>
          </div>
          <button type="button" class="btn small sp-kp-btn" data-kp-continue="${esc(kc.chapter_id)}|${esc(kc.section_id)}">继续顺过知识点 →</button>
        </div>`
      : "";
    const treeHtml = normal.map(ch=>chapterDetailsHtml(slug, ch, false)).join("")
      || `<div class="empty">教材目录为空。</div>`;
    const outHtml = outScope.length
      ? `<div class="sp-out-scope"><div class="sp-out-scope-title">范围外 / 略讲（默认折叠）</div>
          ${outScope.map(ch=>chapterDetailsHtml(slug, ch, true)).join("")}</div>`
      : "";
    return continueHtml + kpContinueHtml + `<div class="sp-tree">${treeHtml}</div>` + outHtml;
  }

  function stageTwoHtml(slug, data){
    const stats = data.stats || {};
    const papers = (data.exam_papers || []).filter(p=>Number(p.available_core_count || 0) > 0);
    const chapters = (data.chapters || []).filter(ch=>!ch.is_out_of_scope && Number(ch.exam_core_count || 0) > 0);
    const cross = data.cross_chapter || {};
    const paperHtml = papers.length
      ? `<div class="sp-stage-card">
          <div class="scc-hd"><b>历年真题按套</b><span class="meta">共 ${papers.length} 套可用</span></div>
          <div class="sp-paper-list">${papers.map(p=>
            `<button class="btn small" data-exam-paper="${esc(p.paper_id)}">${esc(p.title)}（${Number(p.available_core_count)} 题）</button>`).join("")}</div>
        </div>` : "";
    const chapterHtml = chapters.length
      ? `<div class="sp-stage-card">
          <div class="scc-hd"><b>按章刷真题</b><span class="meta">只列有可用真题的章节</span></div>
          <div class="sp-chapter-exam-list">${chapters.map(ch=>
            `<button class="btn small" data-exam-chapter="${esc(ch.chapter_id)}">${esc(ch.display_title)}（${Number(ch.exam_core_count)} 题）</button>`).join("")}</div>
        </div>` : "";
    return `<div class="sp-stage2">
      <div class="sp-stage-card">
        <div class="scc-hd"><b>真题冲刺与错题复盘</b><span class="meta">真题、错题单独统计</span></div>
        <div class="sp-entry-actions">
          <button class="btn primary" data-exam-sprint-all>真题冲刺</button>
          <button class="btn" data-mixed-start>跨章综合</button>
          <button class="btn" data-exam-jump>限时模考</button>
          <button class="btn" data-drill-weakbook>错题本（${Number(stats.wrong_open || 0)}）</button>
        </div>
        <div class="meta">跨章综合池 ${Number(cross.practice_total || 0)} 题（已过 ${Number(cross.done || 0)}） · 待复盘知识点 ${Number(stats.review_kps_total || 0)}</div>
        <div class="meta">跨章综合无独立知识点体系，不硬造要点；可回到阶段 1 进入各章「过知识点」或使用「搜知识库」。</div>
      </div>
      ${paperHtml}
      ${chapterHtml}
    </div>`;
  }

  function bindWrittenHome(panel, box, slug, data){
    box.querySelectorAll("[data-home-stage]").forEach(btn=>{
      btn.onclick = ()=>{
        D.homeStage[slug] = btn.dataset.homeStage;
        rerender(panel);
      };
    });
    box.querySelectorAll("details.sp-chapter-det").forEach(det=>{
      const wrap = det.closest(".sp-chapter");
      const toggleBtn = wrap ? wrap.querySelector(".sp-chapter-toggle") : null;
      const syncState = ()=>{
        if(wrap) wrap.classList.toggle("is-open", det.open);
        if(toggleBtn) toggleBtn.setAttribute("aria-expanded", det.open ? "true" : "false");
      };
      if(toggleBtn){
        toggleBtn.onclick = ()=>{
          det.open = !det.open;
          syncState();
        };
      }
      det.addEventListener("toggle", ()=>{
        syncState();
        if(!D.expanded[slug]) D.expanded[slug] = {};
        D.expanded[slug][det.dataset.chapterId] = det.open;
      });
    });
    box.querySelectorAll("[data-start-section]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        startTextbookSession(panel, slug, {section_id: btn.dataset.startSection, count: 6});
      };
    });
    box.querySelectorAll("[data-start-chapter]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        startTextbookSession(panel, slug, {chapter_id: btn.dataset.startChapter, count: 8});
      };
    });
    box.querySelectorAll("[data-kp-section]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        openKpReader(panel, slug, {section_id: btn.dataset.kpSection});
      };
    });
    box.querySelectorAll("[data-kp-chapter]").forEach(btn=>{
      btn.onclick = (ev)=>{
        ev.preventDefault(); ev.stopPropagation();
        openKpReader(panel, slug, {chapter_id: btn.dataset.kpChapter});
      };
    });
    const kpContinueBtn = box.querySelector("[data-kp-continue]");
    if(kpContinueBtn) kpContinueBtn.onclick = ()=>{
      const parts = String(kpContinueBtn.dataset.kpContinue || "").split("|");
      openKpReader(panel, slug, {chapter_id: parts[0] || "", section_id: parts[1] || ""});
    };
    const cont = box.querySelector("[data-textbook-continue]");
    if(cont) cont.onclick = ()=>continueSession(panel, slug);
    const examAll = box.querySelector("[data-exam-sprint-all]");
    if(examAll) examAll.onclick = ()=>startExamSprintSession(panel, slug, {count: 8});
    box.querySelectorAll("[data-exam-paper]").forEach(btn=>{
      btn.onclick = ()=>startExamSprintSession(panel, slug, {paper_id: btn.dataset.examPaper, count: 12});
    });
    box.querySelectorAll("[data-exam-chapter]").forEach(btn=>{
      btn.onclick = ()=>startExamSprintSession(panel, slug, {chapter_id: btn.dataset.examChapter, count: 10});
    });
    const mixed = box.querySelector("[data-mixed-start]");
    if(mixed) mixed.onclick = ()=>startMixedSession(panel, slug);
    const examJump = box.querySelector("[data-exam-jump]");
    if(examJump) examJump.onclick = ()=>{
      if(F.openExamCourse) F.openExamCourse(slug);
      F.switchTab("exam");
    };
    box.querySelectorAll("[data-drill-weakbook]").forEach(btn=>{
      btn.onclick = ()=>openWeakBook(panel, slug);
    });
    box.querySelectorAll("[data-written-cheatsheet]").forEach(btn=>{
      btn.onclick = ()=>{
        if(bridge && bridge.openCheatsheet) bridge.openCheatsheet(panel, slug);
      };
    });
    box.querySelectorAll("[data-comp-open]").forEach(btn=>{
      btn.onclick = ()=>{
        if(bridge && bridge.openCompendiumsDrawer) bridge.openCompendiumsDrawer(slug);
      };
    });
    box.querySelectorAll("[data-coverage]").forEach(btn=>{
      btn.onclick = ()=>openCoverage(panel, slug);
    });
    const libBtn = box.querySelector("[data-open-library-search]");
    if(libBtn) libBtn.onclick = ()=>{
      const area = box.querySelector("#sp-library-area");
      if(!area) return;
      const open = area.hidden;
      area.hidden = !open;
      if(bridge && bridge.setLibraryOpen) bridge.setLibraryOpen(slug, open);
      libBtn.textContent = open ? "收起知识库" : "搜知识库";
      if(open && bridge && bridge.mountLibraryArea)
        bridge.mountLibraryArea(panel, box, slug);
    };
  }

  function renderWrittenHome(panel, box, course){
    ensureStyles();
    D.lastPanel = panel || D.lastPanel;
    const slug = course.slug;
    const state = D.trees[slug];
    if(!state){
      loadHome(panel, slug);
      box.innerHTML = homeHeaderHtml(slug, course, null, null) +
        `<div class="sprint-card"><div class="empty">教材目录与进度加载中…</div></div>`;
      return;
    }
    if(state.loading && !state.data){
      box.innerHTML = homeHeaderHtml(slug, course, null, null) +
        `<div class="sprint-card"><div class="empty">教材目录与进度加载中…</div></div>`;
      return;
    }
    if(state.error){
      box.innerHTML = homeHeaderHtml(slug, course, null, null) +
        `<div class="sprint-card"><div class="empty">${esc(state.error)}</div></div>`;
      return;
    }
    const data = state.data || {};
    if(!data.has_tree){
      const meta = metaFor(slug);
      if(!meta || meta.loading){
        if(!meta) loadMeta(panel, slug);
        box.innerHTML = homeHeaderHtml(slug, course, null, null) +
          `<div class="sprint-card"><div class="empty">题源与会话加载中…</div></div>`;
        return;
      }
      if(meta.error){
        box.innerHTML = homeHeaderHtml(slug, course, null, null) +
          `<div class="sprint-card"><div class="empty">${esc(meta.error)}</div></div>`;
        return;
      }
      box.innerHTML = homeHeaderHtml(slug, course, null, null)
        + entryHtml(slug, course, meta);
      bindEntry(panel, box, slug);
      RT.renderMath(box);
    ensureSharedBasket(()=>{
      const cMod = window.FolioForgeItemCard;
      const bApi = window.FolioForgeExamBasket;
      if(!cMod || !bApi) return;
      const aiRow = box.querySelector(".sp-drill-ai-row");
      if(aiRow && !aiRow.querySelector("[data-basket-toggle]")){
        aiRow.insertAdjacentHTML("beforeend",
          cMod.basketToggleHtml(drillBasketPayload(problem), null, {basket: bApi, className: "btn small ghost"}));
      }
      cMod.bindBasketButtons(box, null, bApi);
      cMod.syncButtons(box, bApi);
    });
      return;
    }
    const stats = data.stats || {};
    const stage = D.homeStage[slug] || "stage1";
    const wrongOnly = Number(stats.wrong_practice_only || 0);
    const review = Number(stats.review_kps_total || 0);
    const noteHtml = (wrongOnly > 0 && review === 0)
      ? `<div class="sp-home-note">本轮错题中有 ${wrongOnly} 题走「仅记练习 / 不写砖」，因此待复盘知识点为 ${review}。</div>`
      : "";
    const tabs = `<div class="sp-stage-tabs">
      <button class="sp-stage-tab ${stage === "stage1" ? "active" : ""}" data-home-stage="stage1">阶段 1 · 按教材过一遍</button>
      <button class="sp-stage-tab ${stage === "stage2" ? "active" : ""}" data-home-stage="stage2">阶段 2 · 刷真题 & 错题</button>
    </div>`;
    const stageBody = stage === "stage2"
      ? stageTwoHtml(slug, data) : stageOneHtml(slug, data);
    const tools = `<div class="sp-tools-row">
        <button class="btn small" data-written-cheatsheet="${esc(slug)}">精简 CheatSheet</button>
        <button class="btn small" data-comp-open="${esc(slug)}">讲义 / 合订本</button>
        ${data.notes_hint ? `<span class="sp-notes-hint">${esc(data.notes_hint)}</span>` : ""}
        <button class="btn small" data-coverage="${esc(slug)}">考点覆盖度</button>
        <button class="btn small" data-open-library-search="${esc(slug)}">${bridge && bridge.libraryOpen && bridge.libraryOpen(slug) ? "收起知识库" : "搜知识库"}</button>
      </div>
      <div id="sp-library-area" class="sp-home-library" hidden></div>`;
    box.innerHTML = homeHeaderHtml(slug, course, data, stats) + noteHtml + tabs
      + stageBody + tools;
    RT.renderMath(box);
    ensureSharedBasket(()=>{
      const cMod = window.FolioForgeItemCard;
      const bApi = window.FolioForgeExamBasket;
      if(!cMod || !bApi) return;
      const aiRow = box.querySelector(".sp-drill-ai-row");
      if(aiRow && !aiRow.querySelector("[data-basket-toggle]")){
        aiRow.insertAdjacentHTML("beforeend",
          cMod.basketToggleHtml(drillBasketPayload(problem), null, {basket: bApi, className: "btn small ghost"}));
      }
      cMod.bindBasketButtons(box, null, bApi);
      cMod.syncButtons(box, bApi);
    });
    bindWrittenHome(panel, box, slug, data);
  }

  async function loadHome(panel, slug){
    if(!slug) return;
    if(D.trees[slug] && D.trees[slug].loading) return;
    const previous = D.trees[slug];
    D.trees[slug] = Object.assign({loading: true}, previous && previous.data ? {data: previous.data} : {});
    if(bridge && bridge.focusSlug() === slug && !D.active) rerender(panel);
    try{
      const data = await F.api("/api/drill/tree?course=" + encodeURIComponent(slug));
      D.trees[slug] = {data: data || {}};
      if(!(data && data.has_tree)){
        await loadMeta(panel, slug);
      }
    }catch(err){
      D.trees[slug] = {error: err.message};
    }
    if(bridge && bridge.focusSlug() === slug && !D.active) rerender(panel);
  }

  function openKpReader(panel, slug, opts){
    if(!F.openKpReader){ F.toast("知识点速读器未加载"); return; }
    F.openKpReader(panel, slug, Object.assign({from: "home"}, opts || {}));
  }

  async function startTextbookSession(panel, slug, args){
    try{
      const res = await F.action("drill.start", Object.assign({
        course: slug, mode: "textbook_pass", force: true, sources: "all"}, args || {}));
      if(res && res.session){
        if(panel) panel.classList.remove("kp-reader-mode");
        D.active = true; D.slug = slug;
        D.session = res.session; D.summary = res.summary || null;
        D.resumeOffer = false; D.buckets = null;
        D.lastPanel = panel || D.lastPanel;
        rerender(panel);
        return true;
      }
      return false;
    }catch(err){ F.toast(err.message || "启动练习失败"); return false; }
  }

  async function startExamSprintSession(panel, slug, args){
    try{
      const res = await F.action("drill.start", Object.assign({
        course: slug, mode: "exam_sprint", force: true, sources: "all"}, args || {}));
      if(res && res.session){
        D.active = true; D.slug = slug;
        D.session = res.session; D.summary = res.summary || null;
        D.resumeOffer = false; D.buckets = null;
        D.lastPanel = panel || D.lastPanel;
        rerender(panel);
      }
    }catch(err){ F.toast(err.message); }
  }

  async function startMixedSession(panel, slug){
    try{
      const res = await F.action("drill.start", {
        course: slug, mode: "mixed", count: 6, force: true, sources: "all"});
      if(res && res.session){
        D.active = true; D.slug = slug;
        D.session = res.session; D.summary = res.summary || null;
        D.resumeOffer = false; D.buckets = null;
        D.lastPanel = panel || D.lastPanel;
        rerender(panel);
      }
    }catch(err){ F.toast(err.message); }
  }

  async function continueSession(panel, slug){
    try{
      const data = await F.api("/api/drill/session?course=" + encodeURIComponent(slug));
      if(!data.session || data.finished){
        F.toast("没有未完成的练习");
        loadHome(panel, slug);
        return;
      }
      D.active = true; D.slug = slug;
      D.session = data.session; D.summary = data.summary || null;
      D.resumeOffer = false; D.buckets = null;
      D.lastPanel = panel || D.lastPanel;
      rerender(panel);
    }catch(err){ F.toast(err.message); }
  }

  /* ---------- 入口（written focus 内嵌卡片）与元数据 ---------- */
  function metaFor(slug){
    return D.meta[slug] || null;
  }

  async function loadMeta(panel, slug){
    if(!slug) return;
    D.meta[slug] = Object.assign({}, D.meta[slug] || {}, {loading: true});
    if(bridge && bridge.focusSlug() === slug && !D.active) rerender(panel);
    try{
      const [buckets, sess, weak] = await Promise.all([
        F.api("/api/drill/buckets?course=" + encodeURIComponent(slug)),
        F.api("/api/drill/session?course=" + encodeURIComponent(slug)),
        F.api("/api/drill/weak?course=" + encodeURIComponent(slug))]);
      D.meta[slug] = {buckets: buckets, session: sess.session || null,
        summary: sess.summary || null, finished: !!sess.finished,
        weakActive: Number(weak.active || 0)};
    }catch(err){
      D.meta[slug] = {error: err.message};
    }
    if(bridge && bridge.focusSlug() === slug && !D.active) rerender(panel);
  }

  function entryHtml(slug, course, meta){
    const totals = (meta.buckets && meta.buckets.totals) || {};
    const counts = course.counts || {};
    const session = meta.session;
    const unfinished = session && !meta.finished;
    return `<div class="sprint-card">
      <div class="scc-hd"><b>做题检漏</b>
        <span class="meta">选一种方式开始；卡壳开提示，看完解析后红黄绿自评回写</span></div>
      ${bridge.distbar ? bridge.distbar(counts) : ""}
      <div class="meta">已掌握 ${counts.green || 0} · 薄弱/待复盘 ${(Number(counts.red || 0) + Number(counts.yellow || 0))}
        · 本轮错题 ${meta.weakActive || 0}</div>
      <div class="sp-entry-actions">
        ${unfinished ? `<button class="btn small primary" data-drill-resume>继续未完成会话（${session.pos}/${session.queue.length}）</button>` : ""}
        <button class="btn small ${unfinished ? "" : "primary"}" data-coverage>考点覆盖度概览</button>
        <button class="btn small" data-exam-jump>真题与限时模考</button>
        <button class="btn small" data-drill-open-mode="gradient">按章梯度刷题</button>
        <button class="btn small" data-drill-open-mode="note" ${totals.p2 ? "" : "disabled"}
          title="${totals.p2 ? "笔记例题 / 习题课 / 课后自测" : "本课暂无笔记题"}">笔记与习题课专练</button>
        <button class="btn small" data-drill-open-mode="mixed">跨章综合</button>
        <button class="btn small" data-weak-book>错题本（${meta.weakActive || 0}）</button>
      </div>
      ${unfinished ? "" : `<div class="meta">还没有未完成练习；可选一种模式开始。</div>`}
    </div>`;
  }

  function bindEntry(panel, box, slug){
    const resume = box.querySelector("[data-drill-resume]");
    if(resume) resume.onclick = ()=>open(panel, slug);
    const coverage = box.querySelector("[data-coverage]");
    if(coverage) coverage.onclick = ()=>openCoverage(panel, slug);
    const examJump = box.querySelector("[data-exam-jump]");
    if(examJump) examJump.onclick = ()=>{
      if(F.openExamCourse) F.openExamCourse(slug);
      F.switchTab("exam");
    };
    box.querySelectorAll("[data-drill-open-mode]").forEach(btn=>{
      btn.onclick = ()=>open(panel, slug, btn.dataset.drillOpenMode);
    });
    const weak = box.querySelector("[data-weak-book]");
    if(weak) weak.onclick = ()=>openWeakBook(panel, slug);
    box.querySelectorAll("[data-source-filter]").forEach(btn=>{
      btn.onclick = ()=>{
        D.setup.sources = btn.dataset.sourceFilter;
        if(D.setup.sources === "wrong") D.setup.mode = "wrong";
        rerender(panel);
      };
    });
  }

  async function open(panel, slug, mode){
    D.active = true;
    D.slug = slug;
    D.session = null;
    D.buckets = null;
    D.resumeOffer = false;
    D.summary = null;
    D.lastPanel = panel || D.lastPanel;
    if(mode) D.setup.mode = mode;
    ensureStyles();
    rerender(panel);
    try{
      const [sess, buckets] = await Promise.all([
        F.api("/api/drill/session?course=" + encodeURIComponent(slug)),
        F.api("/api/drill/buckets?course=" + encodeURIComponent(slug))]);
      D.buckets = buckets;
      D.session = sess.session || null;
      D.summary = sess.summary || null;
      D.resumeOffer = !!(sess.session && !sess.finished);
      if(!D.setup.bucket){
        const first = (buckets.buckets || []).find(row=>!row.thin) || (buckets.buckets || [])[0];
        D.setup.bucket = first ? first.name : "";
      }
    }catch(err){
      F.toast(err.message);
      D.active = false;
    }
    rerender(panel);
  }

  function backToCourse(panel){
    const slug = D.slug;
    stopActiveJobs();
    D.active = false;
    D.session = null;
    D.resumeOffer = false;
    D.buckets = null;
    D.summary = null;
    rerender(panel);
    if(slug) loadHome(panel, slug);
  }

  function stopActiveJobs(){
    for(const kind of ["variant", "solution", "reformat"]){
      const map = D.jobs[kind] || {};
      for(const key of Object.keys(map)){
        const desc = map[key];
        stopClock(desc);
        if(desc.jobId) cancelServerJob(desc);
      }
      D.jobs[kind] = {};
    }
  }

  function reset(){
    stopActiveJobs();
    D.active = false;
    D.slug = "";
    D.session = null;
    D.summary = null;
    D.buckets = null;
    D.resumeOffer = false;
    D.notices = {variant: {}, solution: {}, reformat: {}};
    D.answerView = {};
  }

  /* ---------- 抽屉：薄弱错题本 / 覆盖度 ---------- */
  function drawerStillOurs(title){
    const head = document.querySelector("#drawer-title");
    return !head || String(head.textContent || "").includes(title.split(" · ")[0]);
  }

  async function openWeakBook(panel, slug){
    const title = "薄弱错题本 · " + courseName(slug);
    F.openDrawer(title, `<div class="empty">加载中…</div>`);
    try{
      const data = await F.api("/api/drill/weak?course=" + encodeURIComponent(slug));
      if(!drawerStillOurs(title)) return;
      const entries = data.entries || [];
      const html = `
        <div class="meta">活跃 ${data.active || 0} · 已销账 ${data.resolved || 0}（答绿自动销账；红/黄累计次数排序）</div>
        <div class="actions" style="margin:8px 0">
          <button class="btn small primary" id="sp-weak-start" ${data.active ? "" : "disabled"}>开始错题复测（含变式）</button>
        </div>
        ${entries.map(entry=>`<div class="sp-weak-entry">
          <div class="sp-ttl">${mdInlineSafe(entry.title || entry.problem_id)}
            ${entry.resolved ? badge("green", "已销账") : badge("red", "活跃")}</div>
          <div class="meta">${esc(entry.problem_id)} · ${esc(entry.bucket || "")} ·
            错 ${entry.wrong_count} 次 · 最近 ${esc(String(entry.last_at || "").slice(0, 16).replace("T", " "))}
            · ${esc(entry.last_result || "")}</div>
          ${(entry.variants || []).length ? `<div class="meta">AI 变式：${entry.variants.map(v=>
            `<span class="badge violet">${esc(v.problem_id)}</span>`).join(" ")}</div>` : ""}
          <div class="actions" style="margin-top:6px">
            ${entry.resolved ? "" : `<button class="btn small" data-weak-variant="${esc(entry.problem_id)}">生成同构变式</button>`}
          </div>
        </div>`).join("") || `<div class="empty">错题本为空。先做一轮题并自评红/黄。</div>`}`;
      F.openDrawer(title, html);
      const body = document.getElementById("drawer-body");
      const start = body.querySelector("#sp-weak-start");
      if(start) start.onclick = async ()=>{
        try{
          const res = await F.action("drill.start", {course: slug, mode: "wrong",
            count: 8, force: true, include_variants: true});
          F.closeDrawer();
          D.slug = slug;
          D.active = true;
          D.session = res.session;
          D.summary = res.summary;
          D.resumeOffer = false;
          D.buckets = null;
          if(bridge && bridge.setFocusCourse) bridge.setFocusCourse(slug);
          rerender(panel || D.lastPanel);
          const buckets = await F.api("/api/drill/buckets?course=" + encodeURIComponent(slug));
          D.buckets = buckets;
          rerender(panel || D.lastPanel);
        }catch(err){ F.toast(err.message); }
      };
      body.querySelectorAll("[data-weak-variant]").forEach(btn=>{
        btn.onclick = ()=>{
          const pid = btn.dataset.weakVariant;
          const panelRef = panel || D.lastPanel;
          const prevSlug = D.slug;
          D.slug = slug;
          const actionName = "drill.variant";
          startAiJob(panelRef, "variant", pid, actionName, {
            surface: "weakbook",
            onStart: (desc)=>{
              btn.disabled = true;
              btn.textContent = "生成中… 0s";
              const timer = setInterval(()=>{
                const sec = Math.floor((Date.now() - desc.startedAt) / 1000);
                if(btn.isConnected) btn.textContent = "生成中… " + sec + "s";
                else clearInterval(timer);
              }, 500);
            },
            onSuccess: (result)=>{
              F.toast("变式已挂到该错题下（AI 参考 · 需核验），可开始错题复测");
              D.slug = prevSlug || slug;
              openWeakBook(panelRef, slug);
            },
          });
          D.slug = prevSlug || slug;
        };
      });
    }catch(err){
      if(!drawerStillOurs(title)) return;
      F.openDrawer(title, `<div class="empty">${esc(err.message)}</div>`);
    }
  }

  function mdInlineSafe(text){
    return F.mdInline ? F.mdInline(text || "") : esc(text);
  }

  async function openCoverage(panel, slug){
    const title = "考点覆盖度体检 · " + courseName(slug);
    F.openDrawer(title, `<div class="empty">加载中…</div>`);
    try{
      const data = await F.api("/api/drill/coverage?course=" + encodeURIComponent(slug));
      if(!drawerStillOurs(title)) return;
      const t = data.totals || {};
      const cell = (label, value, cls)=>
        `<div class="sp-cov-cell"><b style="${cls ? `color:var(--${cls})` : ""}">${value}</b><span class="meta">${esc(label)}</span></div>`;
      const zeroList = (data.zero_kps || []).map(kp=>
        `<div class="meta">· ${esc(kp.name)} <span class="hint">${esc(kp.kp_id)}</span></div>`).join("");
      const thinList = (data.thin_kps || []).map(kp=>
        `<div class="meta">· ${esc(kp.name)}（${kp.total} 题）</div>`).join("");
      const thinBuckets = (data.thin_buckets || []).map(row=>
        `<div class="meta">· ${esc(row.bucket)}：${row.links} 条外部挂载</div>`).join("");
      const lectures = (data.lecture_coverage || []).map(row=>
        `<div class="meta">· ${esc(row.file)}：自测 ${row.selftest} / 例题 ${row.example}</div>`).join("");
      const html = `
        <div class="meta">core 考点 ${t.core_kp || 0} 个 · P1 真题链接 ${t.p1 || 0} · P2 笔记题 ${t.p2 || 0} ·
          P3 外部挂载 ${t.p3 || 0} · 题库 ${data.bank_questions || 0} 题 ·
          P2 旁挂 ${data.note_problems || 0} 题（待核 ${data.note_pending || 0}）
          ${data.sidecar ? " · 体检报告 " + esc(String(data.generated_at || "").slice(0, 16).replace("T", " ")) : " · 实时计算"}</div>
        <div class="sp-cov-grid">
          ${cell("零题裸奔考点", t.zero || 0, (t.zero || 0) ? "red" : "green")}
          ${cell("薄桶考点（≤2题）", t.thin || 0, (t.thin || 0) ? "amber" : "green")}
          ${cell("P1 真题", t.p1 || 0)}
          ${cell("P2 笔记/习题课", t.p2 || 0)}
          ${cell("P3 外部梯度", t.p3 || 0)}
        </div>
        ${data.kp_index_empty ? `<div class="sec-title">本课 KP 索引为空（按讲次自测覆盖）</div>${lectures || `<div class="empty">无讲次自测数据</div>`}` : ""}
        ${(t.zero || 0) ? `<div class="sec-title" style="color:var(--red)">零题裸奔考点（P1/P2/P3 全空，建议 AI 补题或补录真题）</div>${zeroList}` : ""}
        ${(t.thin || 0) ? `<div class="sec-title" style="color:var(--amber)">薄桶考点（≤2 题）</div>${thinList}` : ""}
        ${thinBuckets ? `<div class="sec-title">外部挂载薄桶</div>${thinBuckets}` : ""}
        <div class="meta">口径：P1 按 kp_sources.past_exams 真题 refs；P2 按旁挂 kp_ids 关联；P3 按外部题库/OJ 挂载。excluded 考点已剔除。</div>`;
      F.openDrawer(title, html);
      F.renderMath(document.getElementById("drawer-body"));
    }catch(err){
      if(!drawerStillOurs(title)) return;
      F.openDrawer(title, `<div class="empty">${esc(err.message)}</div>`);
    }
  }

  /* ---------- 快捷键 ---------- */
  function isTypingTarget(target){
    if(!target) return false;
    const tag = String(target.tagName || "").toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" ||
      !!target.isContentEditable;
  }

  function activeContext(){
    if(!D.active || D.busy) return null;
    const panel = (bridge && bridge.panel && bridge.panel()) || D.lastPanel;
    if(!panel || !panel.offsetParent) return null;
    if(panel.classList.contains("kp-reader-mode")) return null;
    if(document.body.classList.contains("drawer-open")) return null;
    const session = D.session;
    if(!session || D.resumeOffer) return null;
    if(session.pos >= (session.queue || []).length) return null;
    const problem = session.queue[session.pos];
    if(!problem) return null;
    const box = panel.querySelector("#sp-sprint");
    return box ? {session: session, problem: problem, box: box, panel: panel} : null;
  }

  function onKeydown(ev){
    if(ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if(isTypingTarget(ev.target)) return;
    const ctx = activeContext();
    if(!ctx) return;
    const {session, problem, box, panel} = ctx;
    const state = (session.results || {})[problem.problem_id] || {};
    const hints = problem.hints || [];
    const used = Math.min(Number(state.hints_used || 0), hints.length);
    const hasAnswer = !!(problem.answer_md && String(problem.answer_md).trim());
    const key = ev.key;
    if(ev.code === "Space" || key === " " || key === "Spacebar"){
      ev.preventDefault();
      if(used < hints.length) void shortcutAction(panel, "drill.hint");
      else if(!state.revealed && hasAnswer) void shortcutAction(panel, "drill.reveal");
      return;
    }
    if(key === "1" || key === "2" || key === "3"){
      ev.preventDefault();
      const rating = {"1": "red", "2": "yellow", "3": "green"}[key];
      void gradeCurrent(panel, box, rating);
      return;
    }
    if(key === "ArrowLeft" || key === "ArrowRight"){
      ev.preventDefault();
      void shortcutAction(panel, "drill.nav", {dir: key === "ArrowLeft" ? "prev" : "next"});
      return;
    }
    if(key === "k" || key === "K"){
      const drawer = box.querySelector("details[data-kp-drawer]");
      if(!drawer) return;
      ev.preventDefault();
      drawer.open = !drawer.open;
      if(drawer.open){
        loadKpDrawer(panel, box, drawer);
        if(drawer.scrollIntoView) drawer.scrollIntoView({block: "nearest", behavior: "smooth"});
      }
      return;
    }
  }

  async function shortcutAction(panel, name, args){
    const res = await callDrillAction(name, args || {});
    if(res) rerender(panel);
  }

  /* ---------- 对外注册 ---------- */
  function init(b){
    bridge = b;
    ensureStyles();
    document.addEventListener("keydown", onKeydown);
  }

  window.FolioForgeDrill = {
    init: init,
    isActive: ()=>D.active,
    currentSlug: ()=>D.slug,
    reset: reset,
    open: open,
    loadMeta: loadMeta,
    loadHome: loadHome,
    metaFor: metaFor,
    entryHtml: entryHtml,
    bindEntry: bindEntry,
    renderWrittenHome: renderWrittenHome,
    renderActive: renderActive,
    openWeakBook: openWeakBook,
    openCoverage: openCoverage,
    startTextbookSession: startTextbookSession,
    openKpReader: openKpReader,
    state: ()=>D,
  };
})();
