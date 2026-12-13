/* Calendar Sync · 配置面板：三种订阅模式、状态、分平台绑定教程。 */
(function(){
  const F = window.FolioForge;
  const PLUGIN_ID = "calendar_sync";
  let DATA = null;
  let busy = false;

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }

  function apiGet(path){ return F.api(path); }
  function apiPost(path, body){
    return F.api(path, {method:"POST", body:JSON.stringify(body || {})});
  }

  function copyText(text, label){
    const value = String(text || "").trim();
    if(!value){ F.toast("暂无可复制的链接"); return; }
    const done = ()=>F.toast("已复制" + (label ? "：" + label : ""));
    if(navigator.clipboard && navigator.clipboard.writeText){
      navigator.clipboard.writeText(value).then(done).catch(()=>fallbackCopy(value, done));
    }else{
      fallbackCopy(value, done);
    }
  }
  function fallbackCopy(value, done){
    try{
      const input = document.createElement("textarea");
      input.value = value;
      input.style.position = "fixed";
      input.style.opacity = "0";
      document.body.appendChild(input);
      input.select();
      document.execCommand("copy");
      input.remove();
      done();
    }catch(err){ F.toast("复制失败，请手动选择文本"); }
  }

  function localFeedUrl(){
    const token = DATA && DATA.config && DATA.config.webcal
      ? DATA.config.webcal.token : "";
    if(!token) return "";
    return location.origin + "/api/plugins/calendar_sync/feed.ics?token=" +
      encodeURIComponent(token);
  }
  function toWebcal(url){
    return url ? url.replace(/^https?:\/\//, "webcal://") : "";
  }

  function statusBadge(){
    const state = (DATA && DATA.state) || {};
    const status = state.last_status || "";
    if(status === "error") return badge("red", "最近同步失败");
    if(state.last_sync_at) return badge("green", "同步可用");
    return badge("slate", "待首次同步");
  }

  function fmtWhen(value){
    const text = String(value || "").trim();
    if(!text) return "—";
    const m = text.match(/(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
    return m ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : text;
  }

  function overviewHtml(){
    const state = DATA.state || {};
    const counts = state.counts || {};
    const gist = DATA.config.gist || {};
    const gistState = state.gist || {};
    const gistLine = gist.enabled
      ? (gist.gist_id ? `Gist ${esc(gist.gist_id)}` : "Gist 已启用但未填写 ID")
      : "Gist 推送未启用";
    return `
      <div class="cal-status-grid">
        <div class="cal-status-card">
          <b>${statusBadge()}</b>
          <div class="meta">上次同步
            <span title="${esc(state.last_sync_at || "")}">${esc(fmtWhen(state.last_sync_at))}</span>
            ${state.last_reason ? " · 触发 " + esc(state.last_reason) : ""}</div>
          <div class="meta">待办 ${Number(counts.ddl || 0)} 条 · 考试 ${Number(counts.exams || 0)} 场 · 课表 ${Number(counts.timetable || 0)} 节</div>
          <div class="meta">输出模式：${state.mode === "split" ? "课表 / DDL 分源订阅" : "合并单源（推荐）"}</div>
          ${state.last_error ? `<div class="meta" style="color:var(--red)">${esc(state.last_error)}</div>` : ""}
        </div>
        <div class="cal-status-card">
          <b>云托管</b>
          <div class="meta">${gistLine}</div>
          <div class="meta">${gistState.pushed_at ? "最近推送 " + esc(fmtWhen(gistState.pushed_at)) : "尚未推送"}</div>
        </div>
        <div class="cal-status-card">
          <b>本地订阅</b>
          <div class="meta">${DATA.config.webcal.enabled ? "令牌订阅源已启用" : "已关闭"}</div>
          <div class="meta">局域网 / 组网设备可直接订阅</div>
        </div>
      </div>
      <div class="actions" style="margin-top:10px">
        <button class="btn primary small" data-cal-sync>立即同步</button>
        <a class="btn small" href="/api/plugins/calendar_sync/calendar.ics"
          download="schedule.ics">下载 .ics</a>
        <button class="btn ghost small" data-cal-reload>刷新状态</button>
      </div>
      <div id="cal-sync-result"></div>`;
  }

  function subscribeHtml(){
    const feed = localFeedUrl();
    const links = DATA.links || {};
    const gistReady = Boolean(links.gist_https);
    return `
      <div class="cal-section">
        <b>本地 Tokenized WebCal（纯离线 / 内网）</b>
        <p class="meta">适合局域网或组网设备；令牌可随时重置，重置后旧链接立即失效。</p>
        <div class="cal-link-row">
          <code class="cal-link" id="cal-local-link">${esc(feed || "（尚未生成令牌）")}</code>
          <button class="btn small" data-copy-local>复制</button>
          <button class="btn ghost small" data-reset-token>重置令牌</button>
        </div>
        <div class="cal-link-row">
          <span class="meta">iPhone / Mac 一键订阅：</span>
          <code class="cal-link">${esc(feed ? toWebcal(feed) : "—")}</code>
          <button class="btn small" data-copy-local-webcal>复制 webcal</button>
        </div>
      </div>
      <div class="cal-section">
        <b>GitHub Secret Gist 托管（推荐，公网 / 手机通用）</b>
        ${gistReady ? `
          <div class="cal-link-row">
            <code class="cal-link">${esc(links.gist_https)}</code>
            <button class="btn small" data-copy-gist>复制 https</button>
          </div>
          <div class="cal-link-row">
            <code class="cal-link">${esc(links.gist_webcal)}</code>
            <button class="btn small" data-copy-gist-webcal>复制 webcal</button>
          </div>
          ${links.mode === "split" && links.timetable_gist_https ? `
          <div class="cal-link-row">
            <span class="meta">课表分源：</span>
            <code class="cal-link">${esc(links.timetable_gist_https)}</code>
            <button class="btn small" data-copy-gist-timetable>复制 https</button>
          </div>
          <div class="cal-link-row">
            <code class="cal-link">${esc(links.timetable_gist_webcal)}</code>
            <button class="btn small" data-copy-gist-timetable-webcal>复制 webcal</button>
          </div>` : ""}
          <p class="meta">首次推送成功后，这里会显示基于 Gist 原始文件地址的订阅链接。</p>`
        : `<p class="meta">在「配置」页填写 Gist ID 与仅含 gist 权限的 Token，点「立即同步」推送成功后即可获得公网订阅链接。</p>`}
      </div>
      <div class="cal-section">
        <b>单次下载（兜底）</b>
        <p class="meta">直接下载当前学期待办与考试日程，可手动导入任意日历客户端；课表可单独下载。</p>
        <div class="actions">
          <a class="btn small" href="/api/plugins/calendar_sync/calendar.ics?source=ddl"
            download="schedule.ics">下载待办 / 考试 .ics</a>
          <a class="btn small" href="/api/plugins/calendar_sync/calendar.ics?source=timetable"
            download="timetable.ics">下载课表 .ics</a>
        </div>
      </div>`;
  }

  function configHtml(){
    const gist = DATA.config.gist || {};
    const webcal = DATA.config.webcal || {};
    const events = DATA.config.events || {};
    return `
      <div class="cal-form">
        <section>
          <h3>Gist 托管</h3>
          <label class="chk"><input type="checkbox" id="cal-gist-enabled"
            ${gist.enabled ? "checked" : ""}> 启用 Gist 推送</label>
          <div class="field" style="margin-top:8px"><label>Gist ID</label>
            <input id="cal-gist-id" value="${esc(gist.gist_id || "")}"
              placeholder="a1b2c3d4e5f6…（私有 Secret Gist）"></div>
          <div class="field"><label>文件名</label>
            <input id="cal-gist-filename" value="${esc(gist.filename || "schedule.ics")}"
              placeholder="schedule.ics"></div>
          <div class="field"><label>Token（仅 gist 权限；留空表示不修改）</label>
            <input id="cal-gist-token" type="password" autocomplete="off"
              placeholder="${gist.token_set ? "已配置（来源：" + esc(gist.token_source || "配置") + "）" : "粘贴 GitHub Token"}"></div>
          <div class="actions">
            <button class="btn ghost small" id="cal-clear-token">清除已保存 Token</button>
          </div>
          <p class="meta">Token 只保存在本机工作区，或读取环境变量
            CALENDAR_SYNC_GIST_TOKEN / GITHUB_TOKEN；不会写入仓库。</p>
        </section>
        <section>
          <h3>事件与提醒</h3>
          <div class="field"><label>纳入范围</label>
            <select id="cal-scope">
              <option value="active" ${events.scope === "active" ? "selected" : ""}>当前活跃学期</option>
              <option value="all" ${events.scope === "all" ? "selected" : ""}>全部未归档待办</option>
            </select></div>
          <div class="field"><label>日历输出模式</label>
            <select id="cal-mode">
              <option value="merged" ${events.calendar_mode !== "split" ? "selected" : ""}>合并单源（课表 + 待办 + 考试，推荐）</option>
              <option value="split" ${events.calendar_mode === "split" ? "selected" : ""}>课表 / 待办分源订阅</option>
            </select></div>
          <div class="field"><label>时区</label>
            <input id="cal-timezone" value="${esc(events.timezone || "Asia/Shanghai")}"></div>
          <div class="field"><label>提前提醒（分钟，0 表示不提醒）</label>
            <input id="cal-alarm" type="number" min="0" max="10080"
              value="${Number(events.alarm_minutes || 30)}"></div>
          <label class="chk"><input type="checkbox" id="cal-include-exams"
            ${events.include_exams ? "checked" : ""}> 包含考试日期</label>
          <label class="chk" style="margin-top:6px"><input type="checkbox" id="cal-include-timetable"
            ${events.include_timetable !== false ? "checked" : ""}> 包含周期课表</label>
          <label class="chk" style="margin-top:6px"><input type="checkbox" id="cal-webcal-enabled"
            ${webcal.enabled ? "checked" : ""}> 启用本地令牌订阅源</label>
        </section>
      </div>
      <div class="actions" style="margin-top:10px">
        <button class="btn primary" id="cal-save">保存配置</button>
        <span class="meta">保存后可在「订阅链接」页复制链接；配置仅影响日历同步插件。</span>
      </div>`;
  }

  const TUTORIALS = {
    apple: {
      label: "iPhone / iPad",
      html: `
        <ol class="cal-steps">
          <li>用 Safari 打开上面的 <code>webcal://</code> 链接，系统会询问是否订阅，点「订阅」即可。</li>
          <li>手动添加：设置 → App → 日历 → 日历账户 → 添加账户 → 其他 → 添加已订阅的日历，粘贴 <code>webcal://</code> 链接。</li>
          <li>建议在「设置 → 日历 → 账户 → 已订阅的日历」中把刷新频率设为「每小时」或「每 15 分钟」。</li>
        </ol>`},
    mac: {
      label: "Mac",
      html: `
        <ol class="cal-steps">
          <li>打开「日历」App，菜单栏选择 文件 → 新建日历订阅（快捷键 <code>⌥⌘S</code>）。</li>
          <li>粘贴 <code>webcal://</code> 链接，按提示选择自动刷新频率。</li>
          <li>订阅位置建议选择 <b>iCloud</b>，同一账号的 iPhone 会自动同步该订阅。</li>
        </ol>`},
    google: {
      label: "Google 日历",
      html: `
        <ol class="cal-steps">
          <li>网页端打开 Google 日历，左侧「其他日历」旁的 <code>+</code> → 「通过网址」。</li>
          <li>粘贴上面的 <code>https://</code> Gist 链接并添加。</li>
          <li>附注：Google 拉取外部 .ics 的刷新周期通常为数小时至 24 小时；追求更快刷新建议优先使用手机原生订阅。</li>
        </ol>`},
    other: {
      label: "Outlook / 其他",
      html: `
        <ol class="cal-steps">
          <li>Outlook：日历 → 添加日历 → 从 Web 订阅，粘贴 <code>https://</code> 链接。</li>
          <li>Thunderbird：「新建日历 → 网络上」粘贴 <code>https://</code> 链接。</li>
          <li>Android ICSx⁵ 等客户端：选择「添加 Internet 日历」粘贴 <code>https://</code> 链接。</li>
        </ol>`},
  };

  function tutorialHtml(active){
    const tabs = Object.keys(TUTORIALS).map(key=>`
      <button class="pm-tab ${key === active ? "active" : ""}" data-cal-tab="${key}">${TUTORIALS[key].label}</button>`).join("");
    return `
      <div class="pm-tabs" style="margin-top:4px">${tabs}</div>
      <div id="cal-tutorial">${TUTORIALS[active].html}</div>
      <p class="meta">订阅源为只读；在日历客户端里不能写回。新增或修改待办后，源文件会自动刷新。</p>`;
  }

  function shellHtml(tab){
    const tabs = [
      ["overview", "概览"], ["links", "订阅链接"],
      ["config", "配置"], ["guide", "绑定教程"],
    ];
    return `
      <div class="pm-tabs">
        ${tabs.map(([key, label])=>`<button class="pm-tab ${tab === key ? "active" : ""}"
          data-cal-view="${key}">${label}</button>`).join("")}
      </div>
      <div id="cal-view"></div>`;
  }

  function paintView(root, tab, tutorialTab){
    const box = root.querySelector("#cal-view");
    if(!DATA){ box.innerHTML = `<div class="empty">加载中…</div>`; return; }
    if(tab === "links"){
      box.innerHTML = subscribeHtml();
      bindLinks(root);
    }else if(tab === "config"){
      box.innerHTML = configHtml();
      bindConfig(root);
    }else if(tab === "guide"){
      box.innerHTML = tutorialHtml(tutorialTab || "apple");
      box.querySelectorAll("[data-cal-tab]").forEach(btn=>{
        btn.onclick = ()=>paintView(root, "guide", btn.dataset.calTab);
      });
    }else{
      box.innerHTML = overviewHtml();
      bindOverview(root);
    }
  }

  function bindOverview(root){
    const syncBtn = root.querySelector("[data-cal-sync]");
    if(syncBtn) syncBtn.onclick = ()=>runSync(root, syncBtn);
    const reload = root.querySelector("[data-cal-reload]");
    if(reload) reload.onclick = ()=>reload(root);
  }

  function bindLinks(root){
    root.querySelectorAll("[data-copy-local]").forEach(btn=>{
      btn.onclick = ()=>copyText(localFeedUrl(), "本地订阅链接");
    });
    root.querySelectorAll("[data-copy-local-webcal]").forEach(btn=>{
      btn.onclick = ()=>copyText(toWebcal(localFeedUrl()), "webcal 订阅链接");
    });
    const links = DATA.links || {};
    root.querySelectorAll("[data-copy-gist]").forEach(btn=>{
      btn.onclick = ()=>copyText(links.gist_https, "Gist 链接");
    });
    root.querySelectorAll("[data-copy-gist-webcal]").forEach(btn=>{
      btn.onclick = ()=>copyText(links.gist_webcal, "Gist webcal 链接");
    });
    root.querySelectorAll("[data-copy-gist-timetable]").forEach(btn=>{
      btn.onclick = ()=>copyText(links.timetable_gist_https, "课表分源链接");
    });
    root.querySelectorAll("[data-copy-gist-timetable-webcal]").forEach(btn=>{
      btn.onclick = ()=>copyText(links.timetable_gist_webcal, "课表分源 webcal");
    });
    const reset = root.querySelector("[data-reset-token]");
    if(reset) reset.onclick = ()=>resetToken(root, reset);
  }

  function bindConfig(root){
    const save = root.querySelector("#cal-save");
    if(save) save.onclick = ()=>saveConfig(root, save);
    const clear = root.querySelector("#cal-clear-token");
    if(clear) clear.onclick = ()=>saveConfig(root, clear, true);
  }

  async function reload(root){
    try{
      DATA = await apiGet("/api/plugins/calendar_sync/config");
      paintView(root, currentTab(root));
    }catch(err){ F.toast(err.message); }
  }

  function currentTab(root){
    const active = root.querySelector("[data-cal-view].active");
    return active ? active.dataset.calView : "overview";
  }

  async function runSync(root, btn){
    if(busy) return;
    busy = true;
    const old = btn.textContent;
    btn.disabled = true; btn.textContent = "同步中…";
    try{
      const result = await apiPost("/api/plugins/calendar_sync/sync", {force:true});
      DATA = result;
      const sync = result.sync || {};
      if(sync.ok){
        F.toast("同步完成：待办 " + ((sync.counts || {}).ddl || 0) +
          " 条 / 考试 " + ((sync.counts || {}).exams || 0) + " 场 / 课表 " +
          ((sync.counts || {}).timetable || 0) + " 节");
      }else{
        F.toast("同步完成，但推送失败：" + (sync.error || "未知原因"));
      }
      paintView(root, currentTab(root));
    }catch(err){ F.toast(err.message); }
    finally{
      busy = false;
      btn.disabled = false; btn.textContent = old;
    }
  }

  async function saveConfig(root, btn, clearToken){
    const value = id => {
      const el = root.querySelector(id);
      return el ? String(el.value || "").trim() : "";
    };
    const checked = id => {
      const el = root.querySelector(id);
      return el ? Boolean(el.checked) : false;
    };
    const body = {
      gist: {
        enabled: checked("#cal-gist-enabled"),
        gist_id: value("#cal-gist-id"),
        filename: value("#cal-gist-filename") || "schedule.ics",
        token: value("#cal-gist-token"),
      },
      webcal: {enabled: checked("#cal-webcal-enabled")},
      events: {
        scope: value("#cal-scope") || "active",
        calendar_mode: value("#cal-mode") || "merged",
        timezone: value("#cal-timezone") || "Asia/Shanghai",
        alarm_minutes: Number(value("#cal-alarm") || 0),
        include_exams: checked("#cal-include-exams"),
        include_timetable: checked("#cal-include-timetable"),
      },
    };
    if(clearToken) body.clear_gist_token = true;
    const old = btn.textContent;
    btn.disabled = true; btn.textContent = "保存中…";
    try{
      DATA = await apiPost("/api/plugins/calendar_sync/config", body);
      F.toast("日历同步配置已保存");
      paintView(root, "config");
    }catch(err){
      F.toast(err.message);
      btn.disabled = false; btn.textContent = old;
    }
  }

  async function resetToken(root, btn){
    if(!window.confirm("重置后旧订阅链接立即失效，需要在各设备重新订阅。继续？")) return;
    btn.disabled = true; btn.textContent = "重置中…";
    try{
      DATA = await apiPost("/api/plugins/calendar_sync/token/reset", {});
      F.toast("订阅令牌已重置");
      paintView(root, "links");
    }catch(err){
      F.toast(err.message);
      btn.disabled = false; btn.textContent = "重置令牌";
    }
  }

  async function openSettings(){
    F.openDrawer("日历订阅 & 配置", `<div class="empty">正在读取日历同步配置…</div>`);
    const root = document.getElementById("drawer-body");
    try{
      DATA = await apiGet("/api/plugins/calendar_sync/config");
    }catch(err){
      root.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
      return;
    }
    root.innerHTML = shellHtml("overview");
    root.querySelectorAll("[data-cal-view]").forEach(btn=>{
      btn.onclick = ()=>{
        root.querySelectorAll("[data-cal-view]").forEach(other=>
          other.classList.toggle("active", other === btn));
        paintView(root, btn.dataset.calView);
      };
    });
    paintView(root, "overview");
  }

  if(window.FolioForge && F.registerSettings){
    F.registerSettings(PLUGIN_ID, openSettings);
  }
})();
