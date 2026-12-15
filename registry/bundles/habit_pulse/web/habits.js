/* Habit Pulse · 习惯：今日打卡、连续天数、本周达成率与热力图。 */
(function(){
  const F = window.FolioForge;
  let DATA = {habits: [], heatmap: [], stats: {}, week: {}};

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }

  function heatColor(rate){
    if(rate >= 100) return "#166534";
    if(rate >= 67) return "#4d9a63";
    if(rate >= 34) return "#9bc7a6";
    if(rate > 0) return "#d9ebde";
    return "#e2e8f0";
  }

  function renderHeatmap(){
    const habits = DATA.habits || [];
    const hasHabits = habits.length > 0;
    const hasAnyDone = (DATA.heatmap || []).some(day=>Number(day.done || 0) > 0);
    const guide = (!hasHabits || !hasAnyDone)
      ? `<div class="hp-heat-guide" style="border:1px dashed var(--line-2);
          background:#f8fafc;border-radius:10px;padding:9px 11px;margin-bottom:10px;
          font-size:12.5px;color:var(--muted);line-height:1.6">
          <b style="color:var(--ink)">${hasHabits
            ? "还没有打卡记录，热力图等待点亮" : "还没有习惯记录"}</b><br>
          ${hasHabits
            ? "点击上方习惯卡片里的「完成今日打卡」，当天格子会立刻点亮为绿色。"
            : "先在上方「新建习惯」表单创建一个每日或每周习惯，之后每天打卡即可点亮下方热力图。"}
        </div>` : "";
    const cells = [];
    const first = DATA.heatmap.length ? DATA.heatmap[0] : null;
    const lead = first ? first.weekday : 0;
    for(let i=0;i<lead;i++) cells.push(`<div title=""></div>`);
    for(const day of DATA.heatmap){
      const rate = Number(day.rate || 0);
      const border = rate > 0 ? "rgba(22,101,52,.25)" : "#cbd5e1";
      cells.push(`<div title="${esc(day.date)} · ${day.done}/${day.total}"
        style="background:${heatColor(rate)};border:1px solid ${border};
        border-radius:4px"></div>`);
    }
    return `${guide}<div style="display:grid;grid-auto-flow:column;
      grid-template-rows:repeat(7,15px);gap:3px;width:max-content">
      ${cells.join("")}</div>
      <div class="meta" style="margin-top:8px">最近 8 周 · 每格 = 当天已完成习惯占比
        <span style="display:inline-block;width:12px;height:12px;border-radius:3px;
          background:#e2e8f0;border:1px solid #cbd5e1;margin:0 4px"></span>未打卡
        <span style="display:inline-block;width:12px;height:12px;border-radius:3px;
          background:#d9ebde;border:1px solid rgba(22,101,52,.25);margin:0 4px"></span>部分完成
        <span style="display:inline-block;width:12px;height:12px;border-radius:3px;
          background:#166534;margin:0 4px"></span>全部完成</div>`;
  }

  function renderAll(panel){
    const habits = DATA.habits || [];
    const stats = DATA.stats || {};
    const week = DATA.week || {};
    const today = panel.querySelector("#hp-today");
    today.innerHTML = habits.map(habit=>{
      const unit = habit.period === "daily" ? "天" : "周";
      return `<div class="item" data-habit="${esc(habit.id)}">
        <div class="title">${esc(habit.name)}
          ${badge("slate", habit.period_label)}
          ${habit.done_today?badge("green","已打卡"):badge("amber","待打卡")}</div>
        <div class="meta">连续 ${habit.streak} ${unit} · 本周 ${habit.week_rate}%
          · 累计 ${habit.checkins_total} 次</div>
        <div class="actions">
          <button class="btn ${habit.done_today?"ghost":"primary"} small"
            data-checkin="${esc(habit.id)}" ${habit.done_today?"disabled":""}>
            ${habit.done_today?"今天已打卡":"完成今日打卡"}</button>
        </div></div>`;
    }).join("") || `<div class="empty">还没有习惯。在上方「新建习惯」表单创建第一个每日或每周习惯，每天打卡即可点亮热力图。</div>`;
    today.querySelectorAll("[data-checkin]").forEach(btn=>{
      btn.onclick = ()=>checkin(panel, btn.dataset.checkin, btn);
    });

    panel.querySelector("#hp-week-summary").innerHTML = `
      <div class="meta">今日 ${stats.done||0}/${stats.total||0} · 本周达成
        <b>${week.rate||0}%</b>（${week.done||0}/${week.expected||0}）</div>
      ${habits.map(habit=>`
        <div class="item"><div class="title">${esc(habit.name)}</div>
          <div class="meta">本周 ${habit.week_done}/${habit.week_expected} ·
            ${habit.week_rate}% · 连续 ${habit.streak}</div>
          <div style="height:6px;background:var(--soft);border-radius:99px;margin-top:6px">
            <i style="display:block;height:6px;border-radius:99px;background:var(--green);
              width:${Math.min(100, habit.week_rate)}%"></i></div>
        </div>`).join("") || `<div class="empty">创建习惯后这里会显示本周达成率。</div>`}`;

    panel.querySelector("#hp-heatmap").innerHTML = renderHeatmap();
  }

  async function load(panel){
    try{
      DATA = await F.api("/api/habits");
      renderAll(panel);
    }catch(err){
      panel.querySelector("#hp-today").innerHTML =
        `<div class="empty">${esc(err.message)}</div>`;
    }
  }

  async function create(panel){
    const name = panel.querySelector("#hp-name").value.trim();
    const period = panel.querySelector("#hp-period").value;
    if(!name){ F.toast("请填写习惯名称"); return; }
    try{
      await F.api("/api/habits", {method:"POST",
        body: JSON.stringify({name, period})});
      panel.querySelector("#hp-name").value = "";
      F.toast("已创建习惯：" + name);
      await load(panel);
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){ F.toast(err.message); }
  }

  async function checkin(panel, habitId, btn){
    if(btn) btn.disabled = true;
    try{
      const data = await F.api("/api/habits/checkin", {method:"POST",
        body: JSON.stringify({habit_id: habitId})});
      F.toast(data.message || "已打卡");
      await load(panel);
      if(F.refreshOverview) F.refreshOverview();
    }catch(err){
      F.toast(err.message);
      if(btn) btn.disabled = false;
    }
  }

  function render(panel){
    panel.innerHTML = `
      <div class="grid2">
        <div class="card">
          <div class="card-hd"><h2>今日打卡</h2>
            <span class="sub" id="hp-today-sub"></span></div>
          <div id="hp-today"><div class="empty">加载中…</div></div>
          <div class="sec-title">新建习惯</div>
          <div class="toolbar">
            <input id="hp-name" placeholder="例如：晨跑 / 阅读 / 早睡" style="flex:1">
            <select id="hp-period">
              <option value="daily">每天</option>
              <option value="weekly">每周</option>
            </select>
            <button class="btn primary" id="hp-add">添加习惯</button>
          </div>
        </div>
        <div class="card">
          <div class="card-hd"><h2>本周达成率</h2></div>
          <div id="hp-week-summary"><div class="empty">加载中…</div></div>
        </div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>习惯热力图</h2>
          <span class="sub">最近 8 周完成情况</span></div>
        <div id="hp-heatmap"><div class="empty">加载中…</div></div>
      </div>`;
    panel.querySelector("#hp-add").onclick = ()=>create(panel);
    panel.querySelector("#hp-name").addEventListener("keydown", ev=>{
      if(ev.key === "Enter"){ ev.preventDefault(); create(panel); }
    });
    load(panel);
  }

  F.registerTab("habits", render);
})();
