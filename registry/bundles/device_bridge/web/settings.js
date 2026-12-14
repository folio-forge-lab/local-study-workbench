/* Device Bridge · 多端连接与配对二维码（仅本机可读取 Token） */
(function(){
  const F = window.FolioForge;
  const PLUGIN_ID = "device_bridge";
  let DATA = null;

  function esc(value){ return F.esc(value); }
  function badge(cls, text){ return F.badge(cls, text); }
  function port(){
    const value = String(location.port || "").trim();
    return value || "8765";
  }
  function apiGet(path){ return F.api(path); }
  function apiPost(path, body){
    return F.api(path, {method:"POST", body:JSON.stringify(body || {})});
  }
  function copyText(text, label){
    const value = String(text || "").trim();
    if(!value){ F.toast("暂无可复制的地址"); return; }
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

  function statusHtml(){
    if(!DATA) return `<div class="empty">正在读取本机网络信息…</div>`;
    const lan = DATA.lan_enabled
      ? badge("green", "局域网模式已开启")
      : badge("amber", "当前未以 --lan 启动");
    const tail = (DATA.tailscale_ips || []).length
      ? badge("blue", "Tailscale 可用") : badge("slate", "未发现 Tailscale");
    return `<div class="actions" style="flex-wrap:wrap;gap:6px;margin-bottom:8px">
      ${lan}${tail}${badge("slate", "端口 " + esc(DATA.service_port))}
    </div>
    <div class="meta" style="margin-bottom:10px">
      手机 / 平板与电脑处于同一局域网，或已加入同一 Tailscale 网络时，扫码即可访问。
      二维码含仅在本机展示的访问 Token，请勿转发到群聊或截图公开分享。
    </div>`;
  }

  function addressesHtml(){
    const urls = (DATA && DATA.urls) || [];
    if(!urls.length){
      return `<div class="empty">没有发现可用的局域网/组网地址。确认网卡已联网，或改用 Tailscale。</div>`;
    }
    return urls.map((url, index)=>{
      const primary = index === 0 ? " " + badge("blue", "首选") : "";
      return `<div class="actions" style="align-items:center;gap:6px;margin:5px 0">
        <code style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(url)}</code>
        ${primary}
        <button class="btn ghost small" data-copy-url="${esc(url)}">复制</button>
      </div>`;
    }).join("");
  }

  function pairingHtml(){
    if(!DATA || !DATA.pairing_url){
      return `<div class="empty">尚无可用连接地址；开启 --lan 后重新打开本面板。</div>`;
    }
    return `<div style="display:flex;gap:14px;flex-wrap:wrap;align-items:flex-start">
      <div id="db-qr" style="width:168px;min-height:168px;background:#fff;border:1px solid var(--line);border-radius:12px;padding:6px">
        ${DATA.qr_svg || '<div class="empty" style="font-size:12px">缺少二维码依赖，请复制下方链接</div>'}
      </div>
      <div style="flex:1;min-width:220px">
        <div class="meta">手机扫码或复制链接打开；首次带 Token 访问后会写入安全 Cookie，并在地址栏自动清除 Token。</div>
        <div class="actions" style="margin-top:8px">
          <button class="btn primary small" data-copy-pairing="1">复制配对链接</button>
          <button class="btn small" data-rotate-token="1">轮换 Token</button>
        </div>
        <div class="meta" style="margin-top:8px">轮换后旧手机/平板会立即失效，需要重新扫码。</div>
      </div>
    </div>`;
  }

  function shell(){
    return `${statusHtml()}
      <div class="sec-title" style="margin-top:12px">连接地址</div>
      ${addressesHtml()}
      <div class="sec-title" style="margin-top:14px">扫码配对</div>
      ${pairingHtml()}
      <div class="actions" style="margin-top:12px">
        <button class="btn ghost small" data-db-refresh="1">刷新网络信息</button>
      </div>`;
  }

  function bind(root){
    root.querySelectorAll("[data-copy-url]").forEach(btn=>{
      btn.onclick = ()=>copyText(btn.dataset.copyUrl, "连接地址");
    });
    const copyPair = root.querySelector("[data-copy-pairing]");
    if(copyPair) copyPair.onclick = ()=>copyText(DATA && DATA.pairing_url, "配对链接");
    const rotate = root.querySelector("[data-rotate-token]");
    if(rotate) rotate.onclick = async ()=>{
      if(!window.confirm("轮换后旧手机/平板会立即失效，需要重新扫码。继续？")) return;
      rotate.disabled = true; rotate.textContent = "轮换中…";
      try{
        DATA = await apiPost("/api/device_bridge/rotate-token?port=" + encodeURIComponent(port()), {});
        paint();
        F.toast("Token 已轮换，请用新二维码重新配对");
      }catch(err){
        F.toast(err.message);
        rotate.disabled = false; rotate.textContent = "轮换 Token";
      }
    };
    const refresh = root.querySelector("[data-db-refresh]");
    if(refresh) refresh.onclick = ()=>load();
  }

  function paint(){
    const root = document.getElementById("drawer-body");
    if(!root) return;
    root.innerHTML = shell();
    bind(root);
  }

  async function load(){
    const root = document.getElementById("drawer-body");
    if(root) root.innerHTML = `<div class="empty">正在读取本机网络信息…</div>`;
    try{
      DATA = await apiGet("/api/device_bridge/network?port=" + encodeURIComponent(port()));
      paint();
    }catch(err){
      if(root) root.innerHTML = `<div class="empty">${esc(err.message)}</div>
        <div class="meta" style="margin-top:8px">该面板仅限在运行工作台的电脑本机打开。</div>`;
    }
  }

  async function openSettings(){
    F.openDrawer("多端伴侣 · 手机与平板连接", `<div class="empty">正在读取本机网络信息…</div>`);
    await load();
  }

  if(window.FolioForge && F.registerSettings){
    F.registerSettings(PLUGIN_ID, openSettings);
  }
})();
