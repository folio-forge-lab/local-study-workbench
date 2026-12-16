/* Device Bridge · 零配置多端配对（同一 Wi-Fi / 临时公网 / Tailscale） */
(function(){
  const F = window.FolioForge;
  const PLUGIN_ID = "device_bridge";
  let DATA = null;
  let PRE = null;
  let TUNNEL = null;
  let TAB = "wifi";
  let TAILSCALE = null;
  let TUNNEL_TIMER = null;
  let FIXING = false;
  let GRACE = null;
  const GRACE_OPTIONS = [
    [0, "立即失效（推荐）"],
    [60, "宽限 1 分钟"],
    [300, "宽限 5 分钟"],
    [900, "宽限 15 分钟"]
  ];

  function esc(v){ return F.esc(v); }
  function badge(c,t){ return F.badge(c,t); }
  function port(){ return String(location.port || "").trim() || "8765"; }
  function apiGet(path){ return F.api(path); }
  function apiPost(path, body){
    return F.api(path,{method:"POST", body:JSON.stringify(body || {})});
  }
  function copy(text, label){
    const value = String(text || "").trim();
    if(!value){ F.toast("暂无可复制的链接"); return; }
    const done = ()=>F.toast("已复制" + (label ? "：" + label : ""));
    if(navigator.clipboard && navigator.clipboard.writeText){
      navigator.clipboard.writeText(value).then(done).catch(()=>fallback(value, done));
    }else fallback(value, done);
  }
  function fallback(value, done){
    try{
      const area = document.createElement("textarea");
      area.value = value; area.style.position = "fixed"; area.style.opacity = "0";
      document.body.appendChild(area); area.select(); document.execCommand("copy");
      area.remove(); done();
    }catch(err){ F.toast("复制失败，请手动选择文本"); }
  }
  function qrBox(svg, hint){
    if(!svg) return `<div class="empty" style="font-size:12px">${esc(hint || "二维码暂不可用，请复制链接")}</div>`;
    return `<div class="db-qr" style="width:176px;background:#fff;border:1px solid var(--line);border-radius:12px;padding:7px">${svg}</div>`;
  }
  function statusLine(){
    if(!PRE) return `<div class="meta" style="margin-bottom:9px">正在检查本机网络与防火墙…</div>`;
    if(PRE.error){
      return `<div class="db-warn">无法完成访问预检：${esc(PRE.error)}。若本机页面可正常使用，可检查 8766 网关是否正在运行。</div>`;
    }
    if(PRE.needs_lan_start){
      return `<div class="db-warn">工作台当前没有以局域网模式启动。请在电脑端重启工作台 Web（--lan）后重新打开本面板。</div>`;
    }
    if(PRE.needs_firewall){
      return `<div class="db-warn">
        <span>Windows 防火墙尚未放行当前局域网子网访问 8765/8766，手机可能无法连接。</span>
        <button class="btn small" data-db-fix ${FIXING?"disabled":""}>${FIXING?"正在请求管理员权限…":"一键放行"}</button>
      </div>`;
    }
    const cat = (PRE.network && PRE.network.category) || "Unknown";
    return `<div class="db-ok">${badge("green","检查通过")} ${badge("slate","网络：" + cat)} ${badge("slate","8765 " + (PRE.web && PRE.web.lan_binding ? "已绑定" : "未绑定"))}</div>`;
  }
  function graceSeconds(){
    if(GRACE === null){
      const defaults = (DATA && DATA.token_policy && DATA.token_policy.grace_default_sec);
      const n = Number(defaults || 0);
      GRACE = GRACE_OPTIONS.some(row=>row[0] === n) ? String(n) : "0";
    }
    return Number(GRACE || 0);
  }
  function graceLabel(sec){
    const hit = GRACE_OPTIONS.find(row=>row[0] === Number(sec));
    if(!hit) return Number(sec) > 0 ? (sec + " 秒") : "立即失效";
    return hit[1].replace("宽限 ", "");
  }
  function graceSelect(){
    const current = graceSeconds();
    return `<select data-db-grace title="轮换时旧访问密钥的宽限窗口" style="min-height:32px;border:1px solid var(--line);border-radius:9px;padding:4px 8px;background:#fff;font-size:12px">
      ${GRACE_OPTIONS.map(row=>`<option value="${row[0]}" ${row[0]===current?"selected":""}>${esc(row[1])}</option>`).join("")}
    </select>`;
  }
  function tabBar(){
    return `<div class="db-tabs" role="tablist">
      <button type="button" role="tab" data-db-tab="wifi" class="${TAB==="wifi"?"active":""}">同一 Wi-Fi 直连</button>
      <button type="button" role="tab" data-db-tab="remote" class="${TAB==="remote"?"active":""}">外出 5G / 跨网访问</button>
    </div>`;
  }
  function wifiView(){
    const ip = DATA && (DATA.lan_ips || [])[0];
    if(!ip && !(DATA && DATA.pairing_url)){
      return `<div class="empty">没有检测到可用的局域网地址。请确认 Wi-Fi 已连接，或改用「外出 5G / 跨网访问」。</div>`;
    }
    const lead = ip
      ? `<p class="db-copy">手机与电脑连同一个 Wi-Fi，用系统相机扫码即用（支持手机开启代理）。</p>`
      : `<p class="db-copy">未检测到局域网地址，已展示当前可用的公网 / 组网配对二维码。</p>`;
    return `${lead}
      <div class="db-pair">
        ${qrBox(DATA.qr_svg)}
        <div class="db-pair-main">
          <div class="meta">连接地址</div>
          <code class="db-url">${esc(DATA.pairing_url || "")}</code>
          <div class="actions">
            <button class="btn primary small" data-db-copy>复制配对链接</button>
            <button class="btn small" data-db-rotate>轮换访问密钥</button>
            ${graceSelect()}
          </div>
          <div class="meta">首次打开后会写入安全 Cookie，并自动清除地址栏 Token。轮换后旧访问密钥在所选宽限期内仍有效，到期后已配对设备需重新扫码/输入新配对码；“立即失效”则旧密钥立刻失效。</div>
          ${DATA && DATA.token_grace_active ? `<div class="db-warn">旧访问密钥宽限中，至 ${esc(DATA.grace_until_at || (DATA.token_policy && DATA.token_policy.grace_until_at) || "")} 自动失效；到期后已配对设备需重新扫码。</div>` : ""}
          ${endpointList()}
        </div>
      </div>`;
  }
  function endpointList(){
    const rows = (DATA && DATA.endpoints) || [];
    if(!rows.length) return "";
    return `<div class="meta" style="margin-top:8px">自动重连链路（按优先级）</div>
      ${rows.map(ep=>`<div class="meta">${esc(ep.label || ep.kind)} · <code>${esc(ep.url)}</code></div>`).join("")}
      <div class="meta">配对链接内含多链路清单；任一链路可用时手机端自动切换，无需重新扫码。</div>`;
  }
  function tunnelProgress(){
    if(!TUNNEL) return "";
    if(TUNNEL.status === "downloading"){
      const total = Number(TUNNEL.download_total || 0);
      const got = Number(TUNNEL.download_bytes || 0);
      const pct = total ? Math.min(100, Math.round(got * 100 / total)) : null;
      return `<div class="meta">正在下载 cloudflared${pct===null?"":" · "+pct+"%"}${got?" · "+(got/1048576).toFixed(1)+"MB":""}</div>`;
    }
    if(TUNNEL.status === "starting"){
      return `<div class="meta">正在启动临时公网隧道，请稍候…</div>`;
    }
    if(TUNNEL.status === "error"){
      const detail = TUNNEL.error_detail
        ? `<pre class="db-log">${esc(TUNNEL.error_detail)}</pre>` : "";
      return `<div class="db-warn"><span>${esc(TUNNEL.error || "隧道启动失败")}</span>${detail}</div>`;
    }
    return "";
  }
  function remoteView(){
    const running = TUNNEL && TUNNEL.status === "running" && TUNNEL.pairing_url;
    const busy = TUNNEL && ["downloading","starting"].includes(TUNNEL.status);
    const namedUrl = (DATA && DATA.named_tunnel_url) || (TUNNEL && TUNNEL.named_tunnel_url) || "";
    const namedPairing = (TUNNEL && TUNNEL.named_pairing_url) || "";
    const namedQr = (TUNNEL && TUNNEL.named_qr_svg) || "";
    const quickSuppressed = Boolean((DATA && DATA.quick_tunnel_suppressed)
      || (TUNNEL && TUNNEL.quick_suppressed)
      || /^https:\/\//i.test(String(namedUrl)));
    const toggle = `<label class="db-switch" title="开启后生成临时公网链接">
        <input type="checkbox" class="db-switch-input" data-db-tunnel-toggle ${running?"checked":""} ${busy?"disabled":""}>
        <span class="db-switch-track" aria-hidden="true"></span>
        <b>开启临时公网链接（免配置）</b>
      </label>`;
    const top = running
      ? `<div class="db-pair">
           ${qrBox(TUNNEL.qr_svg)}
           <div class="db-pair-main">
             <div class="row">${badge("green","临时公网链接已开启")}</div>
             <code class="db-url">${esc(TUNNEL.pairing_url)}</code>
             <div class="actions">
               <button class="btn primary small" data-db-tunnel-copy>复制链接</button>
             </div>
             <div class="meta">公网链接只在本次开启期间有效；30 分钟无手机活动会自动关闭。</div>
           </div>
         </div>`
      : `<div class="db-pair">
           ${qrBox(TUNNEL && TUNNEL.qr_svg, "开启后在此显示二维码")}
           <div class="db-pair-main">
             <div class="meta">手机在外出 5G 或其他网络时，用系统相机扫码访问同一台电脑。</div>
             ${tunnelProgress()}
           </div>
         </div>`;
    const namedBlock = namedUrl
      ? `<div class="db-pair">
           ${qrBox(namedQr || (DATA && DATA.qr_svg))}
           <div class="db-pair-main">
             <div class="row">${badge("green","固定域名隧道已配置")}</div>
             <code class="db-url">${esc(namedPairing || namedUrl)}</code>
             <div class="actions">
               <button class="btn primary small" data-db-named-copy>复制固定域名链接</button>
             </div>
             <div class="meta">已配置固定域名隧道（WORKBENCH_TUNNEL_NAMED / 本地 state），临时 trycloudflare 隧道已自动跳过，避免 429 限流与后台进程占用。</div>
             ${endpointList()}
           </div>
         </div>`
      : "";
    const tail = (DATA && (DATA.tailscale_ips || []).length)
      ? `<details class="db-advanced">
           <summary>进阶：Tailscale 虚拟局域网直连</summary>
           <div class="db-pair" style="margin-top:8px">
             ${qrBox(TAILSCALE && TAILSCALE.qr_svg)}
             <div class="db-pair-main">
               <div class="meta">已检测到 Tailscale 地址。手机与电脑加入同一 tailnet 后可直连，无需公网隧道。</div>
               <code class="db-url">${esc((TAILSCALE && TAILSCALE.pairing_url) || "")}</code>
               <div class="actions"><button class="btn small" data-db-tail-copy>复制链接</button></div>
             </div>
           </div>
         </details>`
      : "";
    const body = namedUrl
      ? `${namedBlock}${quickSuppressed ? `<div class="db-hint">已检测到有效 HTTPS 固定域名隧道：临时隧道自动拉起已跳过，仅在未配置固定域名时才会手动拉起 quick tunnel。</div>` : ""}`
      : `${toggle}${top}`;
    return `<p class="db-copy">外出 5G 或跨网络时，用固定域名 / 临时公网链接扫码；无需路由器端口映射或域名。</p>
      ${body}${tail}
      <div class="db-hint">若手机开启了代理软件导致页面转圈，请临时关闭代理或使用上方临时公网链接。</div>`;
  }
  function bindCodeView(){
    return `<details class="db-advanced" open>
        <summary>通道绑定码（6 位，5 分钟有效）</summary>
        <div class="db-pair-main" style="margin-top:8px">
          <div class="meta">在飞书 / Telegram / 邮件 / 微信任意通道发送 <code>/bind 码</code> 即可绑定该发送人。</div>
          <div class="actions">
            <button class="btn small" data-db-bind-code>生成通道绑定码</button>
            <span class="meta" data-db-bind-result></span>
          </div>
        </div>
      </details>`;
  }
  function shell(){
    return `${statusLine()}${tabBar()}
      <div class="db-view">${TAB === "wifi" ? wifiView() : remoteView()}</div>
      ${bindCodeView()}
      <div class="actions" style="margin-top:12px">
        <button class="btn ghost small" data-db-refresh>刷新状态</button>
      </div>`;
  }
  function bind(root){
    root.querySelectorAll("[data-db-tab]").forEach(btn=>{
      btn.onclick = ()=>{ TAB = btn.dataset.dbTab; paint(); };
    });
    const fix = root.querySelector("[data-db-fix]");
    if(fix) fix.onclick = fixFirewall;
    const copyBtn = root.querySelector("[data-db-copy]");
    if(copyBtn) copyBtn.onclick = ()=>copy(DATA && DATA.pairing_url, "配对链接");
    const rotate = root.querySelector("[data-db-rotate]");
    if(rotate) rotate.onclick = rotateToken;
    const grace = root.querySelector("[data-db-grace]");
    if(grace) grace.onchange = ()=>{ GRACE = String(grace.value || "0"); };
    const toggle = root.querySelector("[data-db-tunnel-toggle]");
    if(toggle) toggle.onchange = ()=>toggle.checked ? startTunnel() : stopTunnel();
    const tc = root.querySelector("[data-db-tunnel-copy]");
    if(tc) tc.onclick = ()=>copy(TUNNEL && TUNNEL.pairing_url, "临时公网链接");
    const tail = root.querySelector("[data-db-tail-copy]");
    if(tail) tail.onclick = ()=>copy(TAILSCALE && TAILSCALE.pairing_url, "Tailscale 链接");
    const namedCopy = root.querySelector("[data-db-named-copy]");
    if(namedCopy) namedCopy.onclick = ()=>copy(
      (TUNNEL && TUNNEL.named_pairing_url) || (DATA && DATA.named_tunnel_url) || "",
      "固定域名链接");
    const bindBtn = root.querySelector("[data-db-bind-code]");
    if(bindBtn) bindBtn.onclick = ()=>generateBindCode(root, bindBtn);
    const refresh = root.querySelector("[data-db-refresh]");
    if(refresh) refresh.onclick = ()=>load(true);
  }
  async function generateBindCode(root, btn){
    const resultEl = root.querySelector("[data-db-bind-result]");
    if(btn) btn.disabled = true;
    try{
      const data = await apiPost("/api/bridge/bind-code", {});
      if(resultEl){
        resultEl.innerHTML = `${badge("blue","绑定码 " + data.code)} 5 分钟内有效（至 ${esc(data.expires_at_text)}）；在任意通道发送 <code>/bind ${esc(data.code)}</code>`;
      }
      F.toast("已生成通道绑定码（5 分钟有效）");
    }catch(err){
      if(resultEl) resultEl.textContent = err.message;
      F.toast(err.message);
    }finally{
      if(btn) btn.disabled = false;
    }
  }
  function paint(){
    const root = document.getElementById("drawer-body");
    if(!root) return;
    root.innerHTML = shell();
    bind(root);
  }
  async function loadNetwork(address){
    const q = "/api/device_bridge/network?port=" + encodeURIComponent(port())
      + (address ? "&address=" + encodeURIComponent(address) : "");
    return apiGet(q);
  }
  async function loadTunnel(){
    try{ TUNNEL = await apiGet("/api/device-bridge/tunnel/status?port=" + encodeURIComponent(port())); }
    catch(err){ TUNNEL = {status:"stopped", error:err.message}; }
    if(TUNNEL && ["downloading","starting"].includes(TUNNEL.status)){
      clearTimeout(TUNNEL_TIMER);
      TUNNEL_TIMER = setTimeout(async ()=>{ await loadTunnel(); paint(); }, 1000);
    }
  }
  async function loadPreflight(){
    try{ PRE = await apiGet("/api/device-bridge/preflight"); }
    catch(err){ PRE = {needs_lan_start:false, needs_firewall:false, error:err.message}; }
  }
  async function load(refresh){
    const root = document.getElementById("drawer-body");
    if(refresh && root) root.innerHTML = `<div class="empty">正在刷新…</div>`;
    try{ DATA = await loadNetwork(); }
    catch(err){
      if(root) root.innerHTML = `<div class="empty">${esc(err.message)}</div>
        <div class="meta">该面板仅限在运行工作台的电脑本机打开。</div>`;
      return;
    }
    paint();
    await Promise.all([loadPreflight(), loadTunnel()]);
    if((DATA.tailscale_ips || []).length){
      try{ TAILSCALE = await loadNetwork(DATA.tailscale_ips[0]); }catch(err){ TAILSCALE = null; }
    }
    paint();
  }
  async function fixFirewall(){
    FIXING = true; paint();
    try{
      const response = await fetch("/api/device-bridge/fix-firewall", {
        method:"POST", credentials:"same-origin",
        headers:{"Content-Type":"application/json"}, body:"{}"});
      let data = {};
      try{ data = await response.json(); }catch(err){}
      if(!response.ok || data.ok === false){
        throw new Error(data.message || (data.error && data.error.message) || "放行失败");
      }
      F.toast("已请求管理员权限并更新防火墙规则");
      await new Promise(r=>setTimeout(r,800));
      await loadPreflight(); paint();
    }catch(err){ F.toast(err.message); }
    finally{ FIXING = false; if(document.getElementById("drawer-body")) paint(); }
  }
  async function rotateToken(){
    const seconds = graceSeconds();
    const scope = seconds > 0
      ? `旧访问密钥在 ${graceLabel(seconds)}内仍可使用，到期后已配对设备需重新扫码/输入新配对码`
      : "旧访问密钥会立即失效，已配对设备需重新扫码/输入新配对码";
    if(!window.confirm(scope + "。继续轮换访问密钥？")) return;
    try{
      DATA = await apiPost("/api/device_bridge/rotate-token?port=" + encodeURIComponent(port()), {grace_seconds: seconds});
      if(window.FOLIOFORGE_BRIDGE && DATA && DATA.token) window.FOLIOFORGE_BRIDGE.setToken(DATA.token);
      F.toast(seconds > 0
        ? ("访问密钥已轮换，旧密钥宽限至 " + String(DATA.grace_until_at || ""))
        : "访问密钥已轮换，旧密钥已立即失效");
      await load(false);
    }catch(err){ F.toast(err.message); }
  }
  async function startTunnel(){
    try{
      TUNNEL = await apiPost("/api/device-bridge/tunnel/start?port=" + encodeURIComponent(port()), {});
      paint();
      await loadTunnel();
      paint();
      if(TUNNEL && TUNNEL.status === "running"){
        F.toast("临时公网链接已开启");
      }
    }catch(err){ F.toast(err.message); }
  }
  async function stopTunnel(){
    try{
      TUNNEL = await apiPost("/api/device-bridge/tunnel/stop?port=" + encodeURIComponent(port()), {});
      paint(); F.toast("临时公网链接已关闭");
    }catch(err){ F.toast(err.message); }
  }
  async function openSettings(){
    F.openDrawer("多端伴侣 · 手机与平板连接", `<div class="empty">正在读取本机网络信息…</div>`);
    await load(false);
  }
  if(window.FolioForge && F.registerSettings){
    F.registerSettings(PLUGIN_ID, openSettings);
  }
})();
