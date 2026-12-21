/* Snooker Rankings · 斯诺克排名：只读消费 snooker-live-rankings 静态 JSON。 */
(function(){
  const F = window.FolioForge;
  if(!F) return;

  const API = "/api/snooker_rankings/summary";
  const MODE_KEY = "ff-snooker-rankings-mode";
  const SCOPE_KEY = "ff-snooker-rankings-scope";
  const STYLE_ID = "snooker-rankings-style";

  let DATA = null;
  let LOAD_SEQ = 0;
  let FRAME_TIMER = null;
  const CURRENT = { view: "summary" };

  const CSS = `
  .sr-page{display:flex;flex-direction:column;gap:12px;min-width:0;max-width:100%}
  .sr-page *{box-sizing:border-box}
  .sr-summary,.sr-detail,.sr-error{min-width:0;max-width:100%}
  .sr-viewbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
  .sr-updated{margin-left:auto;color:var(--muted);font-size:12px;line-height:1.5;overflow-wrap:anywhere}
  .sr-hd{display:flex;align-items:flex-start;gap:10px;flex-wrap:wrap;margin-bottom:8px}
  .sr-hd-main{min-width:0;flex:1 1 220px}
  .sr-hd h2{font-size:16px;font-weight:700;letter-spacing:-.01em;line-height:1.35}
  .sr-sub{color:var(--muted);font-size:12px;line-height:1.55;margin-top:2px;overflow-wrap:anywhere}
  .sr-hd-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-left:auto}
  .sr-status-row{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:4px 0 2px}
  .sr-window-text{font-size:12.5px;color:var(--text);line-height:1.5;min-width:0;overflow-wrap:anywhere}
  .sr-recon-line{font-size:12px;color:var(--muted);line-height:1.55;margin:2px 0 8px;overflow-wrap:anywhere}
  .sr-banner{border:1px solid var(--line);border-radius:12px;padding:8px 10px;font-size:12px;line-height:1.6;margin:8px 0;overflow-wrap:anywhere}
  .sr-banner-amber{background:var(--amber-bg);border-color:var(--amber-line);color:var(--amber)}
  .sr-banner-blue{background:var(--blue-soft);border-color:var(--blue-ring);color:var(--blue)}
  .sr-controls{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;margin:8px 0 4px}
  .sr-ctrl{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0}
  .sr-ctrl-label{font-size:12px;color:var(--muted);white-space:nowrap}
  .sr-linkbtn{border:0;background:transparent;color:var(--blue);font-size:12px;font-weight:600;cursor:pointer;padding:4px 2px;min-height:32px}
  .sr-linkbtn:hover{text-decoration:underline}
  .sr-hint{color:var(--faint);font-size:11.5px;font-weight:400;line-height:1.5}
  .sr-mode-desc{font-size:12px;color:var(--muted);line-height:1.6;margin:4px 0 10px;overflow-wrap:anywhere}
  .sr-note-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:10px;margin:8px 0 10px}
  .sr-note-box{background:var(--soft);border:1px solid var(--line);border-radius:12px;padding:9px 11px;min-width:0}
  .sr-note-title{font-size:11.5px;color:var(--muted);font-weight:600;margin-bottom:3px}
  .sr-note-main{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:baseline;font-size:12.5px;line-height:1.55;overflow-wrap:anywhere}
  .sr-note-main b{color:var(--ink)}
  .sr-note-deduct{color:var(--amber);font-weight:600}
  .sr-ev-list{display:flex;flex-wrap:wrap;gap:6px;align-items:center;min-width:0}
  .sr-ev-chip{display:inline-flex;align-items:center;max-width:100%;border-radius:8px;padding:2px 8px;font-size:11.5px;font-weight:600;line-height:1.55;overflow-wrap:anywhere;border:1px solid var(--line)}
  .sr-ev-disc{background:var(--red-bg);border-color:var(--red-line);color:var(--red)}
  .sr-ev-rename{background:var(--blue-soft);border-color:var(--blue-ring);color:var(--blue)}
  .sr-inv-card{border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin:10px 0;background:#fcfdff;min-width:0}
  .sr-inv-degraded{background:var(--soft)}
  .sr-inv-hd{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px}
  .sr-inv-hd-main{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0}
  .sr-inv-hd b{font-size:13.5px;color:var(--ink)}
  .sr-inv-hd .btn{margin-left:auto;text-decoration:none}
  .sr-inv-grid{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:8px 14px;font-size:12.5px;line-height:1.6}
  .sr-inv-col{min-width:0}
  .sr-inv-line{overflow-wrap:anywhere;color:var(--text)}
  .sr-inv-name{font-weight:650;color:var(--ink);display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .sr-list-head{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin:12px 0 4px}
  .sr-list-head h3{font-size:13.5px;font-weight:700}
  .sr-table{min-width:0}
  .sr-thead,.sr-tr{display:grid;grid-template-columns:48px minmax(0,1.6fr) minmax(104px,.9fr) minmax(124px,1fr);gap:8px;align-items:center;min-width:0}
  .sr-thead{font-size:11.5px;color:var(--muted);padding:4px 6px;border-bottom:1px solid var(--line)}
  .sr-thead>div.sr-right{text-align:right}
  .sr-tr{padding:7px 6px;border-bottom:1px dashed var(--line)}
  .sr-tr:last-child{border-bottom:0}
  .sr-tr.is-cn{background:linear-gradient(90deg,rgba(37,99,235,.035),transparent 65%)}
  .sr-c-rank{display:flex;flex-direction:column;align-items:center;gap:1px;min-width:0}
  .sr-rank{font-size:15px;font-weight:700;color:var(--ink);line-height:1.15;font-variant-numeric:tabular-nums}
  .sr-delta,.sr-cell-sub{font-size:11px;line-height:1.4;overflow-wrap:anywhere}
  .sr-up{color:var(--green);font-weight:650}
  .sr-down{color:var(--red);font-weight:650}
  .sr-flat{color:var(--faint)}
  .sr-c-player{min-width:0}
  .sr-name-line{display:flex;align-items:center;gap:5px;min-width:0;flex-wrap:wrap}
  .sr-name{font-weight:650;color:var(--ink);font-size:13px;overflow-wrap:anywhere}
  .sr-name-sub{font-size:11px;color:var(--muted);overflow-wrap:anywhere;line-height:1.4}
  .sr-cn-tag{font-size:10px;font-weight:650;color:var(--blue);background:var(--blue-soft);border-radius:999px;padding:0 5px;line-height:1.55;white-space:nowrap}
  .sr-mini-tag{font-size:10px;font-weight:600;color:var(--gray);background:var(--gray-bg);border-radius:999px;padding:0 5px;line-height:1.55;white-space:nowrap}
  .sr-c-total,.sr-c-floor{text-align:right;min-width:0}
  .sr-val{font-size:13px;font-weight:650;color:var(--ink);font-variant-numeric:tabular-nums;overflow-wrap:anywhere;line-height:1.35}
  .sr-cell-sub{color:var(--muted);font-variant-numeric:tabular-nums}
  .sr-subhead{font-size:12px;font-weight:650;color:var(--muted);padding:10px 6px 4px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
  .sr-summary-foot{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:10px;padding-top:10px;border-top:1px dashed var(--line)}
  .sr-summary-foot .sr-hint{flex:1 1 200px}
  .sr-summary-foot .btn{text-decoration:none}
  .sr-detail-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px;margin:4px 0 10px}
  .sr-detail-note{background:var(--soft);border:1px solid var(--line);border-radius:10px;padding:8px 10px;font-size:12px;line-height:1.6;color:var(--text);overflow-wrap:anywhere}
  .sr-detail-note b{color:var(--ink)}
  .sr-frame-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0 8px}
  .sr-frame-url{font-size:11.5px;color:var(--muted);overflow-wrap:anywhere;min-width:0;flex:1 1 180px}
  .sr-frame-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .sr-frame-actions .btn{text-decoration:none}
  .sr-frame-wrap{position:relative;min-width:0}
  .sr-frame{display:block;width:100%;height:min(76vh,760px);min-height:460px;border:1px solid var(--line);border-radius:12px;background:#fff}
  .sr-frame-fallback{margin-top:8px;border:1px solid var(--amber-line);background:var(--amber-bg);color:var(--amber);border-radius:12px;padding:10px 12px;font-size:12.5px;line-height:1.6;overflow-wrap:anywhere}
  .sr-frame-fallback[hidden]{display:none}
  .sr-frame-fallback .btn{text-decoration:none}
  .sr-error-title{font-size:15px;font-weight:700;color:var(--ink);margin-bottom:4px}
  .sr-error-msg{font-size:12.5px;color:var(--red);background:var(--red-bg);border:1px solid var(--red-line);border-radius:10px;padding:7px 9px;margin:6px 0;overflow-wrap:anywhere}
  .sr-loading{font-size:13px;color:var(--muted);padding:18px 4px;text-align:center}
  .sr-attribution{font-size:11.5px;color:var(--muted);text-align:center;line-height:1.6;padding:2px 4px 6px;overflow-wrap:anywhere}
  .sr-attribution b{color:var(--gray);font-weight:650}
  @media(max-width:860px){
    .sr-note-grid,.sr-inv-grid,.sr-detail-grid{grid-template-columns:1fr}
  }
  @media(max-width:768px){
    .sr-viewbar .seg{width:100%}
    .sr-viewbar .seg button{flex:1;min-height:40px;padding:6px 10px}
    .sr-updated{margin-left:0;flex:1 1 100%}
    .sr-controls .seg button{min-height:36px}
    .sr-ctrl{flex:1 1 100%}
    .sr-ctrl .seg{flex:1 1 auto}
    .sr-ctrl .seg button{flex:1}
    .sr-thead{display:none}
    .sr-tr{grid-template-columns:38px minmax(0,1fr) minmax(88px,auto);grid-template-areas:"rank player total" "rank player floor";row-gap:3px;column-gap:7px;padding:9px 4px}
    .sr-c-rank{grid-area:rank;align-self:start;padding-top:1px}
    .sr-c-player{grid-area:player;align-self:center}
    .sr-c-total{grid-area:total;align-self:end}
    .sr-c-floor{grid-area:floor;align-self:start}
    .sr-name{font-size:13.5px}
    .sr-val{font-size:13.5px}
    .sr-frame{height:62vh;min-height:380px}
    .sr-inv-hd .btn{margin-left:0}
    .sr-summary-foot .btn{width:100%}
    .sr-frame-actions .btn{min-height:36px}
  }
  `;

  function ensureStyle(){
    if(document.getElementById(STYLE_ID)) return;
    const tag = document.createElement("style");
    tag.id = STYLE_ID;
    tag.textContent = CSS;
    document.head.appendChild(tag);
  }

  function esc(value){ return F.esc(value == null ? "" : String(value)); }
  function badge(cls, text){ return F.badge(cls, text); }
  function getPref(key){
    try{ const v = window.localStorage.getItem(key); return v || ""; }
    catch(err){ return ""; }
  }
  function setPref(key, value){
    try{
      if(value) window.localStorage.setItem(key, value);
      else window.localStorage.removeItem(key);
    }catch(err){ /* 隐私模式 / 禁用存储：保持内存态 */ }
  }
  function intFmt(n){
    const v = Math.round(Number(n || 0));
    const abs = Math.abs(v).toLocaleString("en-US");
    return (v < 0 ? "-" : "") + abs;
  }
  function money(n){
    if(n == null || n === "" || Number.isNaN(Number(n))) return "—";
    const v = Math.round(Number(n));
    return (v < 0 ? "-£" : "£") + Math.abs(v).toLocaleString("en-US");
  }
  function signedMoney(n){
    const v = Math.round(Number(n || 0));
    if(!v) return "£0";
    return (v > 0 ? "+£" : "-£") + Math.abs(v).toLocaleString("en-US");
  }
  function moneyCls(n){
    const v = Number(n || 0);
    return v > 0 ? "sr-up" : v < 0 ? "sr-down" : "sr-flat";
  }
  function rankDelta(n){
    const v = Math.round(Number(n || 0));
    if(v > 0) return `<span class="sr-up">▲${v}</span>`;
    if(v < 0) return `<span class="sr-down">▼${Math.abs(v)}</span>`;
    return `<span class="sr-flat">–</span>`;
  }
  function fmtLocal(iso){
    if(!iso) return "";
    const d = new Date(iso);
    if(Number.isNaN(d.getTime())) return String(iso);
    const p = n => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  function fmtBeijingLoose(iso){
    const m = String(iso || "").match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
    return m ? `${m[1]} ${m[2]}` : String(iso || "");
  }
  function statusLabel(status){
    if(status === "completed") return ["green", "已完赛"];
    if(status === "in_progress") return ["amber", "进行中"];
    return ["slate", "未开赛"];
  }
  function effectiveMode(){
    const pref = getPref(MODE_KEY);
    const auto = (DATA && DATA.auto_mode) || "official";
    const mode = (pref === "official" || pref === "temporary") ? pref : auto;
    return { mode, pref: (pref === "official" || pref === "temporary") ? pref : "", auto };
  }
  function effectiveScope(){
    return getPref(SCOPE_KEY) === "top32" ? "top32" : "top16";
  }
  function modeLabel(mode){
    return mode === "temporary" ? "下站临时（T35）" : "当前正式（T31）";
  }
  function autoLabel(mode){
    return mode === "temporary" ? "下站临时" : "当前正式";
  }

  function playerRow(p, mode){
    const m = (p && p[mode]) || {};
    const liveHint = (mode === "official" && m.live_total != null && m.live_total !== m.total)
      ? `<div class="sr-cell-sub sr-hint">开打后→${money(m.live_total)}</div>` : "";
    return `<div class="sr-tr${p.is_china ? " is-cn" : ""}" data-player-id="${esc(p.id)}">
      <div class="sr-c-rank">
        <span class="sr-rank">${esc(m.rank)}</span>
        <span class="sr-delta">${rankDelta(m.rank_change)}</span>
      </div>
      <div class="sr-c-player">
        <div class="sr-name-line">
          <span class="sr-name">${esc(p.name_zh || p.name_en)}</span>
          ${p.is_china ? `<span class="sr-cn-tag">中国</span>` : ""}
          ${p.points_reset ? `<span class="sr-mini-tag">积分重置</span>` : ""}
        </div>
        <div class="sr-name-sub">${esc(p.name_en)}${p.country_zh ? ` · ${esc(p.country_zh)}` : ""}</div>
      </div>
      <div class="sr-c-total">
        <div class="sr-val">${money(m.total)}</div>
        <div class="sr-cell-sub ${moneyCls(m.change)}">${signedMoney(m.change)}</div>
        ${liveHint}
      </div>
      <div class="sr-c-floor">
        <div class="sr-val">${money(p.floor_total)}</div>
        <div class="sr-cell-sub">赛季末 #${esc(m.floor_rank)} ${rankDelta(m.floor_rank_delta)}</div>
      </div>
    </div>`;
  }

  function invitationalCard(inv){
    const header = `<div class="sr-inv-hd">
      <div class="sr-inv-hd-main"><b>三大赛 / 2027 大师赛</b>${badge("slate", "不计排名积分")}</div>
      ${inv && inv.link_url ? `<a class="btn small" href="${esc(inv.link_url)}" target="_blank" rel="noopener noreferrer">打开赛事专区 ↗</a>` : ""}
    </div>`;
    if(!inv || !inv.ok){
      return `<div class="sr-inv-card sr-inv-degraded">
        ${header}
        <div class="sr-inv-line">三大赛数据本次暂不可用（不影响排名摘要）：${esc((inv && inv.error_zh) || "数据解析失败")}</div>
        <div class="sr-hint">${esc((inv && inv.disclaimer_zh) || "邀请赛 / 三大赛专区：不计入世界排名积分 · 不参与扣分（仅作荣誉与赛程展示）。")}</div>
      </div>`;
    }
    const masters = inv.masters || {};
    const uk = inv.uk || {};
    const world = inv.world || {};
    const grand = inv.grand_slam || {};
    const st = statusLabel(masters.status);
    const rounds = (masters.rounds || []).map(r => `${r.name_zh} ${r.matches} 场${r.tbd ? `（${r.tbd} 待定）` : ""}`).join(" · ");
    const oneAway = (grand.one_away || []).map(x => `${x.name_zh}（缺${(x.missing || []).join("、")}）`).join("、");
    const ukLine = (uk.status === "completed" && uk.winner)
      ? `英锦赛：${uk.winner.name_zh || uk.winner.name_en || ""} ${uk.score || ""} ${(uk.runner_up && (uk.runner_up.name_zh || uk.runner_up.name_en)) || ""}`.trim()
      : (uk.name_zh ? `${uk.name_zh}：${statusLabel(uk.status)[1]}` : "");
    const worldLine = world && world.dates_label
      ? `${world.name_zh || "世锦赛"}：${world.dates_label}${world.defending_champion ? ` · 卫冕冠军 ${world.defending_champion.name_zh || world.defending_champion.name_en || ""}` : ""}`
      : "";
    const prizeBits = [];
    if(masters.prize_pool) prizeBits.push(`总奖金 ${money(masters.prize_pool)}`);
    if(masters.prize_winner) prizeBits.push(`冠军 ${money(masters.prize_winner)}`);
    if(grand.field_count) prizeBits.push(`${grand.field_count} 强`);
    return `<div class="sr-inv-card">
      ${header}
      <div class="sr-inv-grid">
        <div class="sr-inv-col">
          <div class="sr-inv-name">${esc(masters.name_zh || "大师赛")} ${badge(st[0], st[1])}</div>
          <div class="sr-inv-line">${esc(masters.dates_label || "")}${masters.venue ? ` · ${esc(masters.venue)}` : ""}${masters.city ? `，${esc(masters.city)}` : ""}</div>
          ${prizeBits.length ? `<div class="sr-inv-line">${esc(prizeBits.join(" · "))}</div>` : ""}
          ${rounds ? `<div class="sr-inv-line sr-hint">签表：${esc(rounds)}</div>` : ""}
          ${masters.format_zh ? `<div class="sr-inv-line sr-hint">${esc(masters.format_zh)}</div>` : ""}
        </div>
        <div class="sr-inv-col">
          ${ukLine ? `<div class="sr-inv-line">${esc(ukLine)}</div>` : ""}
          ${worldLine ? `<div class="sr-inv-line">${esc(worldLine)}</div>` : ""}
          ${grand.grand_slam_count ? `<div class="sr-inv-line">满贯 ${esc(grand.grand_slam_count)} 人${oneAway ? ` · 差 1 冠听牌：${esc(oneAway)}` : ""}</div>` : ""}
          ${grand.one_away && grand.one_away.length && !grand.grand_slam_count ? `<div class="sr-inv-line">差 1 冠听牌：${esc(oneAway)}</div>` : ""}
        </div>
      </div>
      <div class="sr-hint">${esc(inv.disclaimer_zh || "邀请赛 / 三大赛专区：不计入世界排名积分 · 不参与扣分（仅作荣誉与赛程展示）。")}</div>
    </div>`;
  }

  function summaryHtml(){
    const rec = DATA.reconciliation || {};
    const src = DATA.source || {};
    const snap = DATA.snapshot || {};
    const effective = effectiveMode();
    const mode = effective.mode;
    const scope = effectiveScope();
    const limit = scope === "top32" ? 32 : 16;
    const players = Array.isArray(DATA.players) ? DATA.players : [];
    const sorted = players
      .filter(p => p && p[mode] && Number(p[mode].rank) > 0)
      .slice()
      .sort((a, b) => (a[mode].rank - b[mode].rank) || String(a.name_zh || a.name_en).localeCompare(String(b.name_zh || b.name_en), "zh-Hans-CN"));
    const topRows = sorted.filter(p => p[mode].rank <= limit);
    const topIds = new Set(topRows.map(p => String(p.id)));
    const cnRows = sorted.filter(p => p.is_china && !topIds.has(String(p.id)));
    const cnTotal = sorted.filter(p => p.is_china).length;
    const modeMeta = (DATA.modes || {})[mode] || {};
    const modeBadge = badge(effective.pref ? "blue" : "slate", `${modeLabel(mode)} · ${effective.pref ? "手动" : "自动"}`);
    const recOk = !!rec.ok;
    const recBadge = badge(recOk ? "green" : "red", recOk ? "£0 对账通过" : "对账存在差异");
    const snapLabel = snap.generated_at_beijing
      ? `数据快照 ${fmtBeijingLoose(snap.generated_at_beijing)}（北京时间）`
      : (snap.generated_at_utc ? `数据快照 ${fmtLocal(snap.generated_at_utc)}` : "");
    const fetchedLabel = src.fetched_at_utc ? fmtLocal(src.fetched_at_utc) : "";
    const ageMin = src.age_seconds != null ? Math.max(0, Math.round(Number(src.age_seconds) / 60)) : null;
    const cacheBits = [];
    if(fetchedLabel) cacheBits.push(`网关读取于 ${fetchedLabel}`);
    if(ageMin != null) cacheBits.push(`缓存年龄 ${ageMin} 分钟 / TTL ${Math.round(Number(src.ttl_seconds || 0) / 60)} 分钟`);
    if(src.from_cache) cacheBits.push(src.stale ? "旧缓存回退" : "命中本地缓存");
    const staleBanner = src.stale
      ? `<div class="sr-banner sr-banner-amber"><b>已回退旧缓存（stale）</b>：上游暂不可用（${esc(src.stale_reason || "网络错误")}）；当前展示 ${esc(fetchedLabel || "上次")} 的缓存，TTL 到期后会再次尝试刷新。</div>`
      : "";
    const nd = (DATA.next_deduction || {})[mode] || null;
    const ndHtml = nd
      ? `<div class="sr-note-box">
          <div class="sr-note-title">下一待扣节点</div>
          <div class="sr-note-main"><b>${esc(nd.name_zh || "")}</b>${nd.dates_label || nd.start ? `<span>${esc(nd.dates_label || nd.start)}</span>` : ""}${nd.deducts_label ? `<span class="sr-note-deduct">扣 ${esc(nd.deducts_label)}</span>` : ""}</div>
          ${nd.note ? `<div class="sr-hint">${esc(nd.note)}</div>` : ""}
        </div>`
      : `<div class="sr-note-box"><div class="sr-note-title">下一待扣节点</div><div class="sr-hint">暂无后续待扣赛事</div></div>`;
    const special = Array.isArray(DATA.special_events) ? DATA.special_events : [];
    const specialHtml = special.length
      ? special.map(ev => {
          const renamed = ev.kind === "renamed" && !!ev.successor_zh;
          const title = renamed ? `${ev.name_zh} → ${ev.successor_zh}` : ev.name_zh;
          const badgeText = renamed ? "更名续办" : (ev.badge_zh || "");
          const cutoff = ev.cutoff_date ? ` · ~${ev.cutoff_date} 到期` : "";
          const cls = ev.kind === "discontinued" ? "sr-ev-disc" : "sr-ev-rename";
          return `<span class="sr-ev-chip ${cls}" title="${esc(ev.note_zh || ev.badge_zh || "")}">${esc(title)} · ${esc(badgeText)}${esc(cutoff)}</span>`;
        }).join("")
      : `<span class="sr-hint">暂无停办 / 更名历史列</span>`;
    const modeDesc = mode === "official"
      ? `当前正式（template=31 · ${esc(DATA.official_note || "官方世界排名")}）：下一站尚未开打，不提前扣两年前同站分、不加本站保底；积分格下方附「开打后→临时值」预告。`
      : "下站临时（template=35）：已按下一站结算口径预计算（预扣两年前同站分 + 计入本站所得/资格赛保底）。";
    const rowHtml = topRows.map(p => playerRow(p, mode)).join("");
    const cnExtrasHtml = cnRows.length
      ? `<div class="sr-subhead">中国选手（Top ${limit} 之外 · ${cnRows.length} 人）</div>${cnRows.map(p => playerRow(p, mode)).join("")}`
      : "";
    return `<section class="card sr-summary" data-sr-summary>
      <div class="sr-hd">
        <div class="sr-hd-main">
          <h2>斯诺克世界排名</h2>
          <div class="sr-sub">${esc((DATA.season && DATA.season.label) || "")}${snapLabel ? ` · ${esc(snapLabel)}` : ""}${DATA.official_updated_at ? ` · 官方榜更新 ${esc(fmtLocal(DATA.official_updated_at))}` : ""}</div>
        </div>
        <div class="sr-hd-actions">
          ${recBadge}
          <button class="btn small" data-sr-refresh>刷新</button>
        </div>
      </div>
      <div class="sr-status-row">
        ${modeBadge}
        <span class="sr-window-text">${esc(DATA.mode_hint || "")}</span>
      </div>
      <div class="sr-recon-line">${recOk ? "✓" : "⚠"} ${esc(rec.summary || "对账数据未提供")}${rec.official_window_ok === true ? " · 正式/临时窗口恒等 ✓" : ""}${cacheBits.length ? ` · ${esc(cacheBits.join(" · "))}` : ""}</div>
      ${staleBanner}
      <div class="sr-controls">
        <div class="sr-ctrl">
          <span class="sr-ctrl-label">口径</span>
          <div class="seg" data-sr-mode>
            <button type="button" data-mode="official" class="${mode === "official" ? "active" : ""}">当前正式 T31</button>
            <button type="button" data-mode="temporary" class="${mode === "temporary" ? "active" : ""}">下站临时 T35</button>
          </div>
          ${effective.pref ? `<button type="button" class="sr-linkbtn" data-sr-follow>跟随自动（${esc(autoLabel(effective.auto))}）</button>` : ""}
        </div>
        <div class="sr-ctrl">
          <span class="sr-ctrl-label">范围</span>
          <div class="seg" data-sr-scope>
            <button type="button" data-scope="top16" class="${scope === "top16" ? "active" : ""}">Top 16</button>
            <button type="button" data-scope="top32" class="${scope === "top32" ? "active" : ""}">Top 32</button>
          </div>
          <span class="sr-hint">Top ${limit} ∪ 中国选手（共 ${cnTotal} 人）</span>
        </div>
      </div>
      <p class="sr-mode-desc">${modeDesc}${modeMeta.updated_at ? ` 数据时间 ${esc(fmtLocal(modeMeta.updated_at))}。` : ""}</p>
      <div class="sr-note-grid">
        ${ndHtml}
        <div class="sr-note-box">
          <div class="sr-note-title">停办 / 更名提醒</div>
          <div class="sr-ev-list">${specialHtml}</div>
        </div>
      </div>
      ${invitationalCard(DATA.invitationals)}
      <div class="sr-list-head">
        <h3>Top ${limit} 排名</h3>
        <span class="sr-hint">${esc(modeLabel(mode))} · 排名升降 / 积分变动 / 赛季末底盘（模拟位次）</span>
      </div>
      <div class="sr-table">
        <div class="sr-thead">
          <div>排名</div><div>选手</div><div class="sr-right">积分 / 变动</div><div class="sr-right">赛季末底盘</div>
        </div>
        ${rowHtml || `<div class="empty">暂无球员数据</div>`}
        ${cnExtrasHtml}
      </div>
      <div class="sr-summary-foot">
        <span class="sr-hint">${mode === "official" ? "当前正式积分尚未扣除下一站两年前同站分；切到「下站临时」可看预结算值。" : "下站临时已含下一站资格赛保底/所得；赛季末底盘与口径无关。"}</span>
        <button type="button" class="btn small" data-sr-view="detail">查看完整 WST 榜单（详情页） →</button>
      </div>
    </section>`;
  }

  function detailHtml(){
    const site = (DATA && DATA.source && DATA.source.site_url) || "";
    if(!site){
      return `<section class="card sr-detail" data-sr-detail>
        <div class="sr-hd">
          <div class="sr-hd-main">
            <h2>详情 · 完整 WST 榜单</h2>
            <div class="sr-sub">尚未配置斯诺克上游地址，暂不渲染内嵌页面或外链按钮。</div>
          </div>
          <div class="sr-hd-actions"><button type="button" class="btn small" data-sr-view="summary">← 返回摘要</button></div>
        </div>
        <div class="sr-error-msg">未配置上游地址：请设置环境变量 SNOOKER_RANKINGS_BASE_URL，或在工作区 plugin_data/snooker_rankings/config.json 中写入 base_url（仅 http/https）。</div>
      </section>`;
    }
    return `<section class="card sr-detail" data-sr-detail>
      <div class="sr-hd">
        <div class="sr-hd-main">
          <h2>详情 · 完整 WST 榜单</h2>
          <div class="sr-sub">内嵌查看完整 WST 榜单（HTTPS iframe），也可在独立窗口打开。</div>
        </div>
        <div class="sr-hd-actions">
          <button type="button" class="btn small" data-sr-view="summary">← 返回摘要</button>
          <a class="btn small primary" href="${esc(site)}" target="_blank" rel="noopener noreferrer" data-sr-standalone>独立窗口打开 ↗</a>
        </div>
      </div>
      <div class="sr-detail-grid">
        <div class="sr-detail-note"><b>独立窗口打开</b>：可避开跨源 iframe 的 localStorage 分区问题，完整站点里的口径偏好、关注列表等会保存在独立窗口自己的存储中。</div>
        <div class="sr-detail-note"><b>加载失败回退</b>：若内嵌 iframe 加载超时或失败，页面会给出提示与重试 / 独立窗口入口；不影响上方摘要与工作台其它功能。</div>
      </div>
      <div class="sr-frame-bar">
        <span class="sr-frame-url">内嵌查看完整 WST 榜单 · ${esc(site)}</span>
        <span class="sr-frame-actions">
          <button type="button" class="btn small ghost" data-sr-reload-frame>重新加载</button>
          <a class="btn small" href="${esc(site)}" target="_blank" rel="noopener noreferrer">独立窗口打开 ↗</a>
        </span>
      </div>
      <div class="sr-frame-wrap">
        <iframe class="sr-frame" data-sr-frame src="${esc(site)}" title="内嵌查看完整 WST 榜单（snooker-live-rankings）" loading="lazy" referrerpolicy="no-referrer"></iframe>
        <div class="sr-frame-fallback" data-sr-fallback hidden>
          <b>内嵌加载超时或失败</b>
          <p class="sr-muted">可能是网络不可用或对方站点限制了内嵌。请重试，或使用「独立窗口打开」（独立窗口还能避免跨源 localStorage 分区问题）。</p>
          <div class="actions">
            <button type="button" class="btn small" data-sr-reload-frame>重新加载内嵌</button>
            <a class="btn small primary" href="${esc(site)}" target="_blank" rel="noopener noreferrer">独立窗口打开 ↗</a>
          </div>
        </div>
      </div>
      <p class="sr-hint">内嵌页面来自 ${esc(site)}（与工作台不同源）；页面数据由该站点自行加载，本插件摘要则通过 8766 网关只读缓存。</p>
    </section>`;
  }

  function renderAll(panel){
    const main = panel.querySelector("[data-sr-main]");
    if(!main || !DATA) return;
    const src = DATA.source || {};
    const updated = src.fetched_at_utc ? `网关缓存时间 ${fmtLocal(src.fetched_at_utc)}` : "";
    main.innerHTML = `<div class="sr-page" data-sr-root>
      <div class="sr-viewbar">
        <div class="seg" role="tablist" aria-label="视图切换">
          <button type="button" data-sr-view="summary" class="${CURRENT.view === "summary" ? "active" : ""}">摘要卡片</button>
          <button type="button" data-sr-view="detail" class="${CURRENT.view === "detail" ? "active" : ""}">详情 · 完整榜单</button>
        </div>
        <span class="sr-updated">${esc(updated)}${src.stale ? " · stale 旧缓存" : ""}</span>
      </div>
      ${CURRENT.view === "detail" ? detailHtml() : summaryHtml()}
    </div>`;
    bind(panel);
  }

  function renderError(panel, err){
    const main = panel.querySelector("[data-sr-main]");
    if(!main) return;
    const message = (err && err.message) || String(err || "请求失败");
    const code = (err && err.code) || "";
    let hint = "插件接口暂不可用；不影响工作台其它功能。";
    if(code === "gateway_unreachable"){
      hint = "工作台网关（8766）未运行或不可达。斯诺克插件只通过网关只读拉取数据，请启动网关后重试；工作台其它功能不受影响。";
    }else if(code === "upstream_unavailable"){
      hint = "上游静态数据暂不可用，且本机还没有旧缓存；请检查外网后重试。";
    }else if(code === "upstream_not_configured"){
      hint = "尚未配置斯诺克上游地址：请设置环境变量 SNOOKER_RANKINGS_BASE_URL，或在工作区 plugin_data/snooker_rankings/config.json 中写入 base_url（仅 http/https）；未配置前不会发起任何请求。";
    }else if(code === "upstream_invalid"){
      hint = "斯诺克上游地址配置无效：请检查 SNOOKER_RANKINGS_BASE_URL 或 plugin_data/snooker_rankings/config.json 的 base_url 是否为 http/https 地址。";
    }
    clearTimeout(FRAME_TIMER);
    main.innerHTML = `<div class="sr-page"><section class="card sr-error" data-sr-error>
      <div class="sr-error-title">暂时无法读取斯诺克排名</div>
      <div class="sr-error-msg">${esc(message)}</div>
      <div class="sr-muted">${esc(hint)}</div>
      <div class="actions"><button type="button" class="btn small primary" data-sr-retry>重试</button></div>
    </section></div>`;
    const retry = main.querySelector("[data-sr-retry]");
    if(retry) retry.onclick = () => load(panel, false);
  }

  async function load(panel, force){
    const seq = ++LOAD_SEQ;
    const btns = panel.querySelectorAll("[data-sr-refresh]");
    btns.forEach(btn => { btn.disabled = true; });
    try{
      const data = await F.api(API + (force ? "?refresh=1" : ""));
      if(seq !== LOAD_SEQ) return;
      DATA = data;
      if(force){
        if(data.source && data.source.stale){
          F.toast("上游暂不可用，已回退上次缓存（stale）");
        }else{
          F.toast("斯诺克数据已刷新");
        }
      }
      renderAll(panel);
    }catch(err){
      if(seq !== LOAD_SEQ) return;
      renderError(panel, err);
    }
  }

  function bind(panel){
    clearTimeout(FRAME_TIMER);
    FRAME_TIMER = null;
    panel.querySelectorAll("[data-sr-view]").forEach(btn => {
      btn.onclick = () => {
        const view = btn.dataset.srView === "detail" ? "detail" : "summary";
        if(CURRENT.view === view) return;
        CURRENT.view = view;
        renderAll(panel);
      };
    });
    panel.querySelectorAll("[data-sr-refresh]").forEach(btn => {
      btn.onclick = () => load(panel, true);
    });
    panel.querySelectorAll("[data-sr-retry]").forEach(btn => {
      btn.onclick = () => load(panel, false);
    });
    panel.querySelectorAll("[data-sr-mode] button").forEach(btn => {
      btn.onclick = () => {
        const next = btn.dataset.mode === "official" ? "official" : "temporary";
        setPref(MODE_KEY, next);
        renderAll(panel);
      };
    });
    const follow = panel.querySelector("[data-sr-follow]");
    if(follow){
      follow.onclick = () => {
        setPref(MODE_KEY, "");
        renderAll(panel);
      };
    }
    panel.querySelectorAll("[data-sr-scope] button").forEach(btn => {
      btn.onclick = () => {
        setPref(SCOPE_KEY, btn.dataset.scope === "top32" ? "top32" : "top16");
        renderAll(panel);
      };
    });
    if(CURRENT.view === "detail"){
      const frame = panel.querySelector("[data-sr-frame]");
      const fallback = panel.querySelector("[data-sr-fallback]");
      if(frame && fallback){
        let loaded = false;
        const show = () => { fallback.hidden = false; };
        frame.addEventListener("load", () => {
          loaded = true;
          fallback.hidden = true;
          clearTimeout(FRAME_TIMER);
          FRAME_TIMER = null;
        });
        frame.addEventListener("error", () => {
          loaded = true;
          show();
        });
        FRAME_TIMER = setTimeout(() => { if(!loaded) show(); }, 8000);
        panel.querySelectorAll("[data-sr-reload-frame]").forEach(btn => {
          btn.onclick = () => {
            fallback.hidden = true;
            loaded = false;
            const base = (DATA && DATA.source && DATA.source.site_url) || frame.src;
            frame.src = base + (base.includes("?") ? "&" : "?") + "_r=" + Date.now();
            clearTimeout(FRAME_TIMER);
            FRAME_TIMER = setTimeout(() => { if(!loaded) show(); }, 8000);
          };
        });
      }
    }
  }

  function render(panel){
    ensureStyle();
    CURRENT.view = "summary";
    DATA = null;
    panel.innerHTML = `<div class="sr-page" data-sr-root>
      <div data-sr-main><div class="card sr-loading">正在通过 8766 网关读取斯诺克排名…</div></div>
      <div class="sr-attribution"><b>Data source: snooker.org</b> · 只读展示，非官方；排名以 WST 官方公布为准 · 网关本地缓存 30 分钟（失败回退 stale）</div>
    </div>`;
    load(panel, false);
  }

  F.registerTab("snooker", render);
})();
