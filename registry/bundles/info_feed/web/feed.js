/* Info Feed · 资讯与公告聚合：快捷入口、订阅树、时间轴卡片与一键加待办。 */
(function(){
  const F = window.FolioForge;
  if(!F) return;
  const PLUGIN_ID = "info_feed";
  const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  const CATEGORY_TONES = {
    "教务": "blue", "学术": "violet", "就业": "teal",
    "活动": "amber", "通知": "slate", "其他": "slate",
  };
  const STYLE_ID = "info-feed-style";

  let DATA = null;
  let STATE = {filter: "subscribed", q: ""};
  let searchTimer = null;

  const esc = value => F.esc(value);
  const badge = (cls, text) => F.badge(cls, text);

  const CSS = `
  .if-page{display:flex;flex-direction:column;gap:12px}
  .if-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 12px}
  .if-quick{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .if-toolbar input[type=search]{flex:1;min-width:200px;max-width:340px}
  .if-counts{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:0 2px}
  .if-timeline{display:flex;flex-direction:column;gap:14px}
  .if-group{display:flex;flex-direction:column;gap:8px}
  .if-group-hd{display:flex;align-items:center;gap:8px;padding:2px 2px 0}
  .if-group-hd b{font-size:13.5px;color:var(--ink)}
  .if-group-hd .if-line{flex:1;height:1px;background:var(--line)}
  .if-cards{display:flex;flex-direction:column;gap:8px}
  .if-card{background:var(--card);border:1px solid var(--line);border-radius:12px;
    padding:11px 13px;box-shadow:var(--shadow-1)}
  .if-card-top{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .if-source{font-size:11.5px;color:var(--muted)}
  .if-group-name{font-size:11px;color:var(--faint);margin-left:auto}
  .if-title{font-weight:650;font-size:13.5px;color:var(--ink);margin-top:5px;
    word-break:break-word}
  .if-meta{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;
    color:var(--muted);margin-top:4px}
  .if-sep{color:var(--faint)}
  .if-deadline{color:#b45309;font-weight:650}
  .if-summary{font-size:12.5px;color:var(--text);margin-top:5px;line-height:1.65;
    display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .if-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:8px}
  .if-card .hint{margin-left:2px}
  .if-modal-mask{position:fixed;inset:0;background:rgba(15,23,42,.46);z-index:70;
    display:flex;align-items:center;justify-content:center;padding:16px}
  .if-modal{background:#fff;border-radius:16px;border:1px solid var(--line);
    box-shadow:var(--shadow-lg);width:min(720px,calc(100vw - 24px));
    max-height:86vh;display:flex;flex-direction:column}
  .if-modal>header{display:flex;align-items:center;gap:8px;padding:11px 14px;
    border-bottom:1px solid var(--line)}
  .if-modal-body{padding:12px 14px 16px;overflow:auto}
  .if-cal-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));
    gap:8px;margin-bottom:10px}
  .if-cal-grid div{background:var(--soft);border-radius:10px;padding:9px 11px}
  .if-cal-grid b{display:block;font-size:10.5px;color:var(--muted);font-weight:550}
  .if-cal-grid span{font-size:13px;font-weight:650;color:var(--ink)}
  .if-cal-form{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0}
  .if-cal-form label{font-size:12px;color:var(--muted)}
  .if-cal-result{background:var(--blue-soft);border-radius:9px;padding:8px 10px;
    font-size:12.5px;color:var(--ink)}
  .if-tree{display:flex;flex-direction:column;gap:10px;margin-top:8px}
  .if-tree-group{border:1px solid var(--line);border-radius:11px;overflow:hidden}
  .if-tree-hd{display:flex;align-items:center;gap:8px;padding:8px 11px;
    background:var(--soft)}
  .if-tree-hd .hint{margin-left:auto}
  .if-tree-row{display:flex;align-items:center;gap:8px;padding:8px 11px;
    border-top:1px dashed var(--line);font-size:12.5px;cursor:pointer}
  .if-tree-row:hover{background:#fcfdff}
  .if-tree-row input{flex:none}
  .if-tree-name{font-weight:600;min-width:0;word-break:break-word}
  .if-tree-row .hint{margin-left:auto;white-space:nowrap}
  @media(max-width:720px){
    .if-toolbar input[type=search]{max-width:none;width:100%;flex:1 1 100%}
    .if-toolbar .if-quick{flex:1 1 100%}
    .if-group-name{display:none}
  }
  `;

  function ensureStyle(){
    if(document.getElementById(STYLE_ID)) return;
    const tag = document.createElement("style");
    tag.id = STYLE_ID;
    tag.textContent = CSS;
    document.head.appendChild(tag);
  }

  function parseFeedDate(value){
    const match = String(value || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
    if(!match) return null;
    const day = new Date(Number(match[1]), Number(match[2]) - 1,
      Number(match[3]));
    return isNaN(day.getTime()) ? null : day;
  }

  function feedDateLabel(value, today){
    const day = parseFeedDate(value);
    if(!day) return "日期待定";
    const base = today || new Date();
    const start = new Date(base.getFullYear(), base.getMonth(),
      base.getDate());
    const diff = Math.round((day.getTime() - start.getTime()) / 86400000);
    if(diff === 0) return "今天";
    if(diff === 1) return "明天";
    return `${day.getMonth() + 1}月${day.getDate()}日 ${WEEKDAYS[day.getDay()]}`;
  }

  function fmtDate(day){
    if(!day) return "—";
    const pad = n => String(n).padStart(2, "0");
    return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
  }

  function fmtClock(value){
    const match = String(value || "").match(/(\d{2}):(\d{2})/);
    return match ? `${match[1]}:${match[2]}` : "";
  }

  function closeModal(){
    const mask = document.getElementById("if-modal-mask");
    if(mask) mask.remove();
  }

  function openModal(title, html){
    closeModal();
    const mask = document.createElement("div");
    mask.className = "if-modal-mask";
    mask.id = "if-modal-mask";
    mask.innerHTML = `<div class="if-modal">
      <header><b>${esc(title)}</b><span class="spacer"></span>
        <button type="button" class="btn ghost small" id="if-modal-close">关闭</button></header>
      <div class="if-modal-body">${html}</div>
    </div>`;
    document.body.appendChild(mask);
    mask.querySelector("#if-modal-close").onclick = closeModal;
    mask.addEventListener("click", event=>{
      if(event.target === mask) closeModal();
    });
    return mask;
  }

  function openCalendarWidget(){
    const semester = (DATA && DATA.semester) || {};
    const start = parseFeedDate(semester.start_date);
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const weekOf = day => start
      ? Math.floor((day.getTime() - start.getTime()) / 86400000 / 7) + 1
      : null;
    const currentWeek = start ? weekOf(today) : null;
    const mask = openModal("日程 / 周期视图", `
      <div class="if-cal-grid">
        <div><b>学期</b><span>${esc(semester.display_name || semester.id || "—")}</span></div>
        <div><b>周期起始日</b><span>${start ? fmtDate(start) : "未配置"}</span></div>
        <div><b>今天</b><span>${fmtDate(today)} ${WEEKDAYS[today.getDay()]}</span></div>
        <div><b>当前周数</b><span>${start
          ? (currentWeek > 0 ? `第 ${currentWeek} 周` : "未开学")
          : "—"}</span></div>
      </div>
      <div class="if-cal-form">
        <label>计算指定日期</label>
        <input type="date" id="if-cal-date" value="${fmtDate(today)}">
        <button type="button" class="btn primary small" id="if-cal-go">计算</button>
      </div>
      <div class="if-cal-result" id="if-cal-result"></div>`);
    const compute = () => {
      const box = mask.querySelector("#if-cal-result");
      const day = parseFeedDate(mask.querySelector("#if-cal-date").value);
      if(!start){ box.textContent = "当前学期未配置起始日，无法计算周数。"; return; }
      if(!day){ box.textContent = "请选择有效日期。"; return; }
      const week = weekOf(day);
      box.textContent = week > 0
        ? `${fmtDate(day)} 是第 ${week} 教学周 ${WEEKDAYS[day.getDay()]}（周期第 ${week} 周）`
        : `${fmtDate(day)} 在周期起始日之前。`;
    };
    mask.querySelector("#if-cal-go").onclick = compute;
    compute();
  }

  function renderQuick(panel){
    const box = panel.querySelector("#if-quick");
    const links = (DATA && DATA.quick_links) || [];
    box.innerHTML = links.map(link=>{
      if(link.type === "calendar_widget"){
        return `<button type="button" class="btn small" data-quick="${esc(link.id)}">
          📅 ${esc(link.label)}</button>`;
      }
      return `<a class="btn small" href="${esc(link.url)}" target="_blank"
        rel="noreferrer">${esc(link.label)}</a>`;
    }).join("");
    box.querySelectorAll("[data-quick]").forEach(btn=>{
      btn.onclick = openCalendarWidget;
    });
  }

  function renderCounts(panel){
    const box = panel.querySelector("#if-counts");
    const counts = (DATA && DATA.counts) || {};
    box.innerHTML = [
      badge("blue", `共 ${counts.visible || 0} 条`),
      badge("slate", `信源已订阅 ${counts.subscribed_sources || 0}/${counts.sources || 0}`),
      badge("amber", `今天 ${counts.today || 0} 条`),
      `<span class="hint">${(DATA && DATA.filter) === "all"
        ? "显示全部来源" : "仅显示已订阅来源"}</span>`,
    ].join("");
  }

  function itemCard(item){
    const tone = CATEGORY_TONES[item.category] || "slate";
    const meta = [];
    if(item.event_time){
      const clock = fmtClock(item.event_time);
      meta.push(`🕒 ${esc(clock || item.event_time)}`);
    }
    if(item.location) meta.push(`📍 ${esc(item.location)}`);
    if(item.deadline){
      meta.push(`<span class="if-deadline">报名截止 ${esc(F.fmtWhen(item.deadline))}</span>`);
    }
    return `<article class="if-card">
      <div class="if-card-top">
        ${badge(tone, item.category)}
        ${item.requires_signup ? badge("red", "要报名") : ""}
        <span class="if-source">${esc(item.source_name)}</span>
        <span class="if-group-name">${esc(item.group_name)}</span>
      </div>
      <div class="if-title">${esc(item.title)}</div>
      ${meta.length ? `<div class="if-meta">${meta.join('<span class="if-sep">·</span>')}</div>` : ""}
      ${item.summary ? `<div class="if-summary">${esc(item.summary)}</div>` : ""}
      <div class="if-actions">
        <button type="button" class="btn small ${item.added ? "" : "primary"}"
          data-add="${esc(item.id)}" ${item.added ? "disabled" : ""}>
          ${item.added ? "已加待办" : "加进待办"}</button>
        ${item.url ? `<a class="btn ghost small" href="${esc(item.url)}"
          target="_blank" rel="noreferrer">原文</a>` : ""}
        ${item.added && item.added_at
          ? `<span class="hint">已加于 ${esc(F.fmtWhen(item.added_at))}</span>` : ""}
      </div>
    </article>`;
  }

  function renderTimeline(panel){
    const box = panel.querySelector("#if-timeline");
    const items = (DATA && DATA.items) || [];
    if(!items.length){
      box.innerHTML = `<div class="card"><div class="empty">
        暂无匹配资讯；请调整关键词，或点右上角「+ 添加订阅」选择更多信源。</div></div>`;
      return;
    }
    const order = [];
    const groups = new Map();
    items.forEach(item=>{
      const key = item.date || "";
      if(!groups.has(key)){
        groups.set(key, []);
        order.push(key);
      }
      groups.get(key).push(item);
    });
    box.innerHTML = order.map(date=>`<section class="if-group">
      <div class="if-group-hd"><b>${esc(feedDateLabel(date))}</b>
        <span class="hint">${groups.get(date).length} 条</span>
        <span class="if-line"></span></div>
      <div class="if-cards">${groups.get(date).map(itemCard).join("")}</div>
    </section>`).join("");
    box.querySelectorAll("[data-add]").forEach(btn=>{
      btn.onclick = ()=>addTodo(btn);
    });
  }

  async function addTodo(btn){
    const itemId = btn.dataset.add;
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "加入中…";
    try{
      const data = await F.api("/api/info_feed/add-ddl", {
        method: "POST", body: JSON.stringify({item_id: itemId}),
      });
      const item = ((DATA && DATA.items) || []).find(row=>row.id === itemId);
      if(item){
        item.added = true;
        item.added_ddl_id = data.ddl_id;
        item.added_at = new Date().toISOString();
      }
      btn.textContent = "已加待办";
      F.toast(data.already ? "该条目已在工作台待办中" : "已加入工作台待办");
    }catch(err){
      btn.disabled = false;
      btn.textContent = old;
      F.toast(err.message);
    }
  }

  function paintTree(mask){
    const box = mask.querySelector("#if-tree");
    const groups = (DATA && DATA.groups) || [];
    box.innerHTML = `<p class="meta">勾选后立即保存到本机
      <code>state/feed_subscriptions.json</code>；「已订阅」视图只展示勾选信源。</p>
      <div class="if-tree">${groups.map(group=>`
        <section class="if-tree-group">
          <div class="if-tree-hd"><b>${esc(group.name)}</b>
            <span class="hint">已订阅 ${group.subscribed_count}/${group.source_count}</span></div>
          ${group.sources.map(source=>`
            <label class="if-tree-row">
              <input type="checkbox" data-source="${esc(source.id)}"
                value="${esc(source.id)}" ${source.subscribed ? "checked" : ""}>
              <span class="if-tree-name">${esc(source.name)}</span>
              ${badge("slate", source.type_label)}
              <span class="hint">近期 ${source.recent_count} 条</span>
            </label>`).join("")}
        </section>`).join("")}</div>`;
    box.querySelectorAll("[data-source]").forEach(input=>{
      input.onchange = async ()=>{
        const ids = Array.from(
          box.querySelectorAll("[data-source]:checked"))
          .map(el=>el.dataset.source);
        input.disabled = true;
        try{
          const data = await F.api("/api/info_feed/subscriptions", {
            method: "POST", body: JSON.stringify({source_ids: ids}),
          });
          if(DATA){
            DATA.groups = data.groups || DATA.groups;
            DATA.counts = data.counts || DATA.counts;
          }
          F.toast("订阅已保存");
          if(mask._panel) await load(mask._panel);
          paintTree(mask);
        }catch(err){
          F.toast(err.message);
          input.checked = !input.checked;
        }finally{
          input.disabled = false;
        }
      };
    });
  }

  function openSubscriptions(panel){
    const mask = openModal("添加订阅", `<div id="if-tree">
      <div class="empty">加载中…</div></div>`);
    mask._panel = panel;
    paintTree(mask);
  }

  async function load(panel){
    const target = panel || document.getElementById("if-page-root");
    if(!target) return;
    try{
      const data = await F.api(
        `/api/info_feed?filter=${encodeURIComponent(STATE.filter)}` +
        `&q=${encodeURIComponent(STATE.q)}`);
      DATA = data;
      renderQuick(target);
      renderCounts(target);
      renderTimeline(target);
    }catch(err){
      const box = target.querySelector("#if-timeline");
      if(box) box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  function skeleton(panel){
    ensureStyle();
    panel.innerHTML = `<div class="if-page" id="if-page-root">
      <div class="card if-toolbar">
        <div class="if-quick" id="if-quick"></div>
        <span class="spacer"></span>
        <div class="seg if-filter" id="if-filter">
          <button type="button" data-filter="subscribed" class="active">已订阅</button>
          <button type="button" data-filter="all">全部</button>
        </div>
        <input type="search" id="if-search" placeholder="搜索标题 / 来源 / 地点">
        <button type="button" class="btn primary small" id="if-subscribe">+ 添加订阅</button>
      </div>
      <div class="if-counts" id="if-counts"></div>
      <div class="if-timeline" id="if-timeline">
        <div class="empty">加载中…</div></div>
    </div>`;
    const root = panel.querySelector("#if-page-root");
    panel.querySelectorAll("[data-filter]").forEach(btn=>{
      btn.onclick = ()=>{
        STATE.filter = btn.dataset.filter === "all" ? "all" : "subscribed";
        panel.querySelectorAll("[data-filter]").forEach(other=>
          other.classList.toggle("active", other === btn));
        load(root);
      };
    });
    panel.querySelector("#if-search").oninput = event=>{
      clearTimeout(searchTimer);
      const value = event.target.value.trim();
      searchTimer = setTimeout(()=>{
        STATE.q = value;
        load(root);
      }, 260);
    };
    panel.querySelector("#if-subscribe").onclick = ()=>openSubscriptions(root);
    load(root);
  }

  function render(panel){
    closeModal();
    skeleton(panel);
  }

  document.addEventListener("keydown", event=>{
    if(event.key === "Escape") closeModal();
  });

  F.registerTab(PLUGIN_ID, render);
})();
