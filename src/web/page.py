# -*- coding: utf-8 -*-
"""FolioForge 微内核 Web 控制台页面（单文件、零外部 CDN、离线 KaTeX）。

宿主固定三个通用标签：概览 / 空间与资料 / 事务与监控；
学习考试等能力由已启用插件通过 ``/api/plugins`` 声明的 ``nav_tabs``
动态注入导航与面板，渲染脚本从 ``/plugin-assets/`` 按需加载。
"""
from __future__ import annotations

PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#f5f7fb">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="FolioForge">
<script>
(function(){
  try{
    var url = new URL(window.location.href);
    var token = url.searchParams.get("token");
    var hadTokenParam = Boolean(token);
    if(token){
      try{ localStorage.setItem("folioforge_token", token); }catch(err){}
      url.searchParams.delete("token");
    }
    var bridge = url.searchParams.get("bridge");
    if(bridge){
      try{
        var normalized = bridge.replace(/-/g, "+").replace(/_/g, "/");
        while(normalized.length % 4) normalized += "=";
        var raw = atob(normalized);
        var bytes = new Uint8Array(raw.length);
        for(var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        var text = ("TextDecoder" in window)
          ? new TextDecoder("utf-8").decode(bytes) : decodeURIComponent(escape(raw));
        var rows = JSON.parse(text);
        if(Array.isArray(rows) && rows.length){
          var endpoints = [];
          var seen = {};
          rows.forEach(function(row, idx){
            var kind = Array.isArray(row) ? row[0] : (row && row.kind);
            var link = Array.isArray(row) ? row[1] : (row && row.url);
            if(!kind || !link || seen[link]) return;
            seen[link] = 1;
            endpoints.push({kind:String(kind), url:String(link).replace(/\/+$/,""), priority: idx});
          });
          if(endpoints.length){
            localStorage.setItem("folioforge_bridge_endpoints", JSON.stringify({
              version: 1, endpoints: endpoints,
              updated_at: new Date().toISOString(), source: "qr"
            }));
          }
        }
      }catch(err){}
      url.searchParams.delete("bridge");
    }
    if(token || bridge){
      history.replaceState(null, "", url.pathname + (url.search || "") + (url.hash || ""));
    }
    var host = String((window.location && window.location.hostname) || "").toLowerCase();
    var localHost = host === "localhost" || host === "::1" || host === "[::1]" ||
      host.split(".")[0] === "127";
    window.__FOLIO_LOCAL_ORIGIN__ = localHost;
    if(localHost && !hadTokenParam && typeof window.fetch === "function"){
      window.__FOLIO_AUTH_READY__ = window.fetch("/api/auth/local_bootstrap", {
        method: "GET", credentials: "same-origin", cache: "no-store"
      }).then(function(res){
        return res && res.ok ? res.json() : null;
      }).then(function(data){
        var fresh = String((data && data.token) || "").trim();
        if(fresh){
          try{ localStorage.setItem("folioforge_token", fresh); }catch(err){}
          window.__FOLIO_BOOTSTRAP_TOKEN__ = fresh;
        }
        return fresh || null;
      }).catch(function(){ return null; });
    }else{
      window.__FOLIO_AUTH_READY__ = Promise.resolve(null);
    }
  }catch(err){
    try{ window.__FOLIO_AUTH_READY__ = Promise.resolve(null); }catch(e){}
  }
})();
</script>
<title>FolioForge · 个人事务与空间工作台</title>
<link rel="stylesheet" href="/assets/katex/katex.min.css?v=__FOLIO_ASSET_V__">
<style>
:root{
  --bg:#f5f7fb;--card:#ffffff;--ink:#1d1d1f;--text:#27272a;
  --muted:#64748b;--faint:#64748b;--line:#e6e8ef;--line-2:#d0d5e2;
  --soft:#f2f4f8;--soft-2:#e5e9f2;
  --blue:#2563eb;--blue-hover:#1d4ed8;--blue-soft:rgba(37,99,235,.09);
  --blue-ring:rgba(37,99,235,.16);
  --red:#c83a32;--red-bg:#fef2f2;--red-line:#fecaca;
  --amber:#a16207;--amber-bg:#fffbeb;--amber-line:#f3dc9b;
  --green:#166534;--green-bg:#f0fdf4;--green-line:#bbf7d0;
  --violet:#6d28d9;--violet-bg:#f5f3ff;--violet-line:#ddd6fe;
  --teal:#0f766e;--teal-bg:#f0fdfa;--teal-line:#99f6e4;
  --gray:#475569;--gray-bg:#f1f5f9;--gray-line:#e2e8f0;
  --radius:14px;--radius-sm:10px;--radius-pill:999px;
  --shadow-1:0 0 0 .5px rgba(15,23,42,.03),0 1px 2px rgba(15,23,42,.05);
  --shadow:0 0 0 .5px rgba(15,23,42,.03),0 2px 8px -2px rgba(15,23,42,.06);
  --shadow-lg:0 4px 14px rgba(15,23,42,.06),0 20px 44px -12px rgba(15,23,42,.15);
  --glass:rgba(245,247,251,.88);
  --drawer-w:min(700px,96vw);
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);
  font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased}
a{color:var(--blue);text-decoration:none}
a:hover{text-decoration:underline}
h1,h2,h3,h4{color:var(--ink);margin:0}
p{margin:0}
button{font:inherit}
.spacer{flex:1}

/* ---------- 顶栏与标签 ---------- */
.topbar{position:sticky;top:0;z-index:30;display:flex;align-items:center;gap:12px;
  padding:9px 18px;background:var(--glass);border-bottom:1px solid var(--line);
  backdrop-filter:saturate(180%) blur(18px);-webkit-backdrop-filter:saturate(180%) blur(18px)}
.brand{display:flex;align-items:center;gap:9px;flex:none;min-width:0}
.logo{width:32px;height:32px;border-radius:10px;background:linear-gradient(135deg,#2563eb,#7c3aed);
  color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800;
  box-shadow:0 4px 12px rgba(37,99,235,.25);flex:none}
.brand b{font-size:15px;letter-spacing:-.01em;white-space:nowrap}
.brand small{display:block;color:var(--muted);font-size:11px;line-height:1.2;white-space:nowrap}
.tabs{display:flex;align-items:center;gap:4px;flex-wrap:nowrap;overflow:visible;flex:1;
  min-width:0;padding:2px}
.tab.tab-overflow{display:none!important}
.nav-more{position:relative;display:none;flex:none;margin-left:2px}
.nav-more.show{display:block}
.nav-more-btn{white-space:nowrap}
.nav-more-btn.active{border-color:var(--blue);color:var(--blue);background:var(--blue-soft)}
.nav-more-menu{display:none;position:absolute;right:0;top:calc(100% + 6px);z-index:70;
  min-width:190px;max-width:min(320px,86vw);max-height:70vh;overflow:auto;flex-direction:column;gap:2px;
  background:#fff;border:1px solid var(--line);border-radius:12px;
  box-shadow:var(--shadow-lg);padding:6px}
.nav-more.open .nav-more-menu{display:flex}
.nav-more-item{display:flex;align-items:center;gap:4px;width:100%;border:0;background:transparent;
  color:var(--text);border-radius:8px;padding:7px 10px;font-size:13px;font-weight:550;
  text-align:left;cursor:pointer;white-space:nowrap;min-height:34px}
.nav-more-item:hover{background:var(--soft)}
.nav-more-item.active{background:var(--blue-soft);color:var(--blue);font-weight:650}
.nav-more-item .tab-unread{margin-left:5px;min-width:17px;height:17px;padding:0 5px;
  border-radius:999px;background:#ef4444;color:#fff;font-size:10.5px;
  font-weight:700;line-height:17px;text-align:center;font-variant-numeric:tabular-nums}
.tab{flex:none;border:1px solid transparent;background:transparent;color:var(--muted);
  border-radius:9px;padding:7px 12px;font-size:13px;font-weight:550;cursor:pointer;
  white-space:nowrap;display:inline-flex;align-items:center;min-height:34px}
.tab:hover{background:var(--soft);color:var(--text)}
.tab.active{background:#fff;color:var(--blue);border-color:rgba(37,99,235,.18);
  box-shadow:var(--shadow-1);font-weight:650}
.tab .tab-icon{margin-right:4px;font-size:12px;opacity:.85}
.tab .tab-unread{margin-left:5px;min-width:17px;height:17px;padding:0 5px;
  border-radius:999px;background:#ef4444;color:#fff;font-size:10.5px;
  font-weight:700;line-height:17px;text-align:center;font-variant-numeric:tabular-nums}
.top-actions{display:flex;align-items:center;gap:8px;flex:none}
.svc{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);
  background:var(--soft);border:1px solid var(--line);border-radius:var(--radius-pill);
  padding:4px 10px;white-space:nowrap}
.svc i{width:7px;height:7px;border-radius:50%;background:var(--green);display:inline-block}
.svc.offline i{background:var(--red)}
.pairing-entry{display:inline-flex;align-items:center;gap:5px;flex:none;white-space:nowrap}
.pairing-entry .pairing-ico{font-size:12px;line-height:1}
.pairing-short{display:none}
@media(max-width:1100px){.pairing-long{display:none}.pairing-short{display:inline}}
@media(max-width:1560px){
  .topbar{gap:8px;padding:7px 12px}
  .topbar .brand{gap:7px}
  .topbar .logo{width:29px;height:29px;border-radius:9px;font-size:12px}
  .topbar .brand b{font-size:14px}
  .topbar .brand small{display:none}
  .topbar .tabs{gap:2px;padding:1px 0}
  .topbar .tab{padding:5px 7px;font-size:12.5px;min-height:30px;border-radius:8px}
  .topbar .tab .tab-icon{margin-right:2px;font-size:11px}
  .topbar .tab .tab-unread{margin-left:3px;min-width:15px;height:15px;
    line-height:15px;font-size:10px;padding:0 4px}
  .topbar .top-actions{gap:4px}
  .topbar .top-actions .btn{padding:4px 7px;min-height:30px;font-size:12px}
  .topbar .top-actions .semester-select{max-width:118px;height:30px;font-size:12px;
    padding:0 21px 0 7px}
  .topbar .top-actions .week-badge{font-size:10.5px;padding:1px 6px}
  .topbar .top-actions .svc{gap:4px;padding:3px 7px;font-size:11.5px}
}
@media(max-width:1460px){
  .topbar .tab{padding:4px 6px;font-size:12px}
  .topbar .tab .tab-icon{display:none}
  .topbar .top-actions{gap:3px}
  .topbar .top-actions .btn{padding:4px 6px;font-size:11.5px}
  .topbar .top-actions .semester-select{max-width:104px}
  .topbar .top-actions .week-badge{display:none}
  .topbar .top-actions .svc{padding:3px 6px;font-size:11px}
}
@media(max-width:1440px){.topbar .tab{padding:4px 6px}}
@media(max-width:1024px){
  .topbar .brand>div{display:none}
  .topbar .top-actions .svc span{display:none}
  .topbar .top-actions .svc{padding:4px 7px}
}

/* ---------- 基础控件 ---------- */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;
  border:1px solid var(--line);background:#fff;color:var(--text);
  border-radius:var(--radius-sm);padding:7px 12px;min-height:34px;font-size:13px;
  font-weight:500;cursor:pointer;white-space:nowrap;transition:all .15s ease}
.btn:hover{background:var(--soft);border-color:var(--line-2)}
.btn:active{transform:scale(.985)}
.btn.primary{background:var(--blue);border-color:var(--blue);color:#fff;
  box-shadow:0 1px 2px rgba(37,99,235,.22)}
.btn.primary:hover{background:var(--blue-hover);border-color:var(--blue-hover)}
.btn.ghost{background:var(--soft);border-color:transparent}
.btn.small{padding:5px 9px;min-height:30px;font-size:12px}
.btn:disabled{opacity:.5;cursor:not-allowed}
input,select,textarea{font:13.5px/1.4 inherit;color:var(--ink);background:#fff;
  border:1px solid var(--line);border-radius:var(--radius-sm);padding:0 11px;
  height:36px;outline:none;transition:border-color .15s,box-shadow .15s}
select{appearance:none;-webkit-appearance:none;padding-right:28px;cursor:pointer;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2' stroke-linecap='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");
  background-repeat:no-repeat;background-position:right 9px center}
input:focus,select:focus,textarea:focus{border-color:var(--blue);box-shadow:0 0 0 3px var(--blue-ring)}
input[type=search]{min-width:200px}
textarea{width:100%;min-height:76px;padding:9px 11px;height:auto;resize:vertical;line-height:1.6}
label.chk{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--muted)}
.badge{display:inline-flex;align-items:center;gap:4px;border-radius:var(--radius-pill);
  padding:2px 9px;font-size:11.5px;font-weight:600;line-height:1.5;
  border:1px solid var(--gray-line);background:var(--gray-bg);color:var(--gray);white-space:nowrap}
.badge.blue{background:var(--blue-soft);border-color:rgba(37,99,235,.22);color:var(--blue)}
.badge.red{background:var(--red-bg);border-color:var(--red-line);color:var(--red)}
.badge.amber{background:var(--amber-bg);border-color:var(--amber-line);color:var(--amber)}
.badge.green{background:var(--green-bg);border-color:var(--green-line);color:var(--green)}
.badge.violet{background:var(--violet-bg);border-color:var(--violet-line);color:var(--violet)}
.badge.teal{background:var(--teal-bg);border-color:var(--teal-line);color:var(--teal)}
.badge.slate{background:var(--gray-bg);border-color:var(--gray-line);color:var(--gray)}
.badges{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.seg{display:inline-flex;align-items:center;gap:2px;padding:3px;background:var(--soft);
  border:1px solid var(--line);border-radius:11px;flex:none}
.seg button{border:0;background:transparent;color:var(--muted);border-radius:8px;
  padding:4px 10px;font-size:12px;font-weight:550;cursor:pointer;white-space:nowrap;min-height:28px}
.seg button.active{background:#fff;color:var(--ink);box-shadow:var(--shadow-1)}
.seg.status button.active[data-status="todo"]{color:var(--muted)}
.seg.status button.active[data-status="doing"]{color:var(--amber)}
.seg.status button.active[data-status="done"]{color:var(--green)}

/* ---------- 布局 ---------- */
main{padding:16px 18px 64px;max-width:1320px;margin:0 auto}
.panel{display:none}
.panel.active{display:block}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
  padding:15px;box-shadow:var(--shadow-1);margin-bottom:14px}
.card-hd{display:flex;align-items:flex-start;gap:10px;margin-bottom:10px;flex-wrap:wrap}
.card-hd h2{font-size:15px;font-weight:700;letter-spacing:-.01em}
.card-hd .sub{color:var(--muted);font-size:12px;margin-top:2px}
.card-hd .actions{margin-left:auto}
.auth-hint{border:1px solid var(--amber-line);background:var(--amber-bg);color:var(--amber);
  border-radius:999px;padding:2px 9px;font-size:11px;font-weight:650;line-height:1.55;
  cursor:pointer;white-space:nowrap;min-height:26px}
.auth-hint:hover{filter:brightness(.97)}
.auth-hint.is-busy{opacity:.7;cursor:wait}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0 12px}
.toolbar .spacer{flex:1}
.hero{display:flex;align-items:center;gap:18px;flex-wrap:wrap;
  background:linear-gradient(135deg,rgba(37,99,235,.07),rgba(124,58,237,.05)),var(--card)}
.hero h1{font-size:20px;letter-spacing:-.02em;margin-bottom:3px}
.hero .sub{color:var(--muted);font-size:12.5px}
.stat-row{display:grid;grid-template-columns:repeat(4,minmax(92px,1fr));gap:8px;
  margin-left:auto;min-width:min(100%,420px);flex:1}
.stat{background:#fff;border:1px solid var(--line);border-radius:12px;padding:9px 11px}
.stat b{display:block;font-size:19px;line-height:1.2;letter-spacing:-.02em}
.stat span{font-size:11.5px;color:var(--muted)}
.sub{color:var(--muted);font-size:12px}
.meta{color:var(--muted);font-size:12px;line-height:1.55;word-break:break-word}
.empty{color:var(--muted);font-size:12.5px;padding:10px 2px}
.hint{color:var(--faint);font-size:11.5px;font-weight:400}
.sec-title{font-size:13px;font-weight:700;margin:16px 0 8px;display:flex;
  align-items:baseline;gap:8px;flex-wrap:wrap}
.item{border-bottom:1px dashed var(--line);padding:10px 0}
.item:last-child{border-bottom:0}
.item .title{font-weight:600}
.actions{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:7px}
.space-block{border:1px solid var(--line);border-radius:12px;padding:12px;margin-bottom:12px;
  background:#fcfdff}
.space-block h3{margin:0 0 6px;font-size:13.5px}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}
.kv div{background:var(--soft);border-radius:9px;padding:8px 9px}
.kv b{display:block;font-size:11px;color:var(--muted);font-weight:550}
.heat-row{display:grid;grid-template-columns:minmax(170px,1.8fr) repeat(4,42px);
  gap:6px;align-items:center;margin:5px 0;font-size:12px}
.heat-cell{height:23px;border-radius:7px;display:flex;align-items:center;justify-content:center;
  color:#fff;font-weight:650;font-size:11.5px}
.heat-cell.red{background:var(--red)}.heat-cell.amber{background:#d97706}
.heat-cell.green{background:var(--green)}.heat-cell.unrated{background:#cbd5e1;color:#334155}
.heat-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* ---------- 空间：资料 / 笔记 ---------- */
.space-card{padding:0;overflow:hidden}
.space-hd{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap;
  padding:15px 16px 12px;background:linear-gradient(180deg,rgba(37,99,235,.05),transparent)}
.space-hd h2{font-size:16px;letter-spacing:-.01em}
.space-hd .actions{margin-left:auto}
.space-body{padding:0 16px 16px}
.artifact-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px;margin:4px 0 6px}
.artifact{display:flex;align-items:center;gap:9px;background:var(--soft);border:1px solid transparent;
  border-radius:10px;padding:8px 10px;min-height:46px}
.artifact .a-name{font-size:12.5px;font-weight:600}
.artifact .a-sub{font-size:11px;color:var(--muted)}
.artifact .btn{margin-left:auto}
.mat-group{border:1px solid var(--line);border-radius:11px;margin:8px 0;background:#fff}
.mat-group>summary{list-style:none;display:flex;align-items:center;gap:8px;
  padding:9px 12px;cursor:pointer;min-height:42px}
.mat-group>summary::-webkit-details-marker{display:none}
.mat-group>summary::before{content:"▸";color:var(--faint);font-size:12px;
  transition:transform .15s ease;display:inline-block}
.mat-group[open]>summary::before{transform:rotate(90deg)}
.mat-group>summary .g-title{font-weight:650;font-size:12.5px}
.mat-group>summary .meta{margin-left:auto}
.mat-list{padding:0 10px 8px}
.material{display:flex;align-items:center;gap:10px;flex-wrap:wrap;
  border-top:1px dashed var(--line);padding:9px 2px}
.material:first-child{border-top:0}
.material .m-main{min-width:0;flex:1}
.material .m-name{font-weight:600;font-size:13px;word-break:break-all}
.material .m-meta{color:var(--muted);font-size:11.5px;margin-top:1px}
.material .m-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.lecture{border:1px solid var(--line);border-radius:11px;margin:8px 0;background:#fff}
.lecture>summary{list-style:none;display:flex;align-items:center;gap:8px;flex-wrap:wrap;
  padding:10px 12px;cursor:pointer;min-height:46px}
.lecture>summary::-webkit-details-marker{display:none}
.lecture>summary::before{content:"▸";color:var(--faint);font-size:12px;
  transition:transform .15s ease;display:inline-block;flex:none}
.lecture[open]>summary::before{transform:rotate(90deg)}
.lecture .lec-title{font-weight:600;font-size:13px;min-width:0;flex:1}
.lecture .lec-date{font-variant-numeric:tabular-nums;color:var(--muted);font-size:12px;white-space:nowrap}
.lecture .lec-body{border-top:1px solid var(--line);padding:12px 14px 14px;background:#fcfdff}
.lecture .lec-tools{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}
.compendium{border:1px solid var(--line);border-radius:11px;margin-top:10px;background:#fcfdff}
.compendium>summary{list-style:none;padding:10px 12px;cursor:pointer;display:flex;gap:8px;
  align-items:center;flex-wrap:wrap;min-height:42px}
.compendium>summary::-webkit-details-marker{display:none}
.compendium>summary::before{content:"▸";color:var(--faint);font-size:12px;transition:transform .15s}
.compendium[open]>summary::before{transform:rotate(90deg)}
.md{font-size:13.5px;line-height:1.75;color:var(--text);word-break:break-word}
.md h1{font-size:19px;margin:16px 0 8px}.md h2{font-size:16px;margin:16px 0 7px}
.md h3{font-size:14px;margin:13px 0 6px}.md h4{font-size:13px;margin:11px 0 5px}
.md p{margin:7px 0}
.md ul,.md ol{margin:7px 0;padding-left:22px}
.md li{margin:3px 0}
.md blockquote{margin:9px 0;padding:8px 12px;border-left:3px solid var(--blue);
  background:var(--blue-soft);border-radius:0 8px 8px 0;color:#334155}
.md pre{margin:9px 0;background:#0f172a;color:#e2e8f0;border-radius:10px;padding:12px;
  overflow:auto;font:12px/1.6 ui-monospace,Consolas,monospace}
.md code{font-family:ui-monospace,Consolas,monospace;font-size:12px;
  background:var(--soft);border-radius:5px;padding:1px 5px}
.md pre code{background:transparent;padding:0;color:inherit}
.md table{border-collapse:collapse;width:100%;font-size:12.5px;margin:9px 0}
.md th,.md td{border:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
.md th{background:var(--soft);font-weight:650}
.md .table-wrap{overflow-x:auto}
.md details{margin:8px 0;border:1px solid var(--line);border-radius:9px;padding:7px 10px;background:#fff}
.md summary{cursor:pointer;font-weight:600;font-size:12.5px}
.md hr{border:0;border-top:1px solid var(--line);margin:12px 0}
.md .katex-display{overflow-x:auto;overflow-y:hidden;padding:2px 0}

/* ---------- 事务 / DDL ---------- */
.bucket-title{display:flex;align-items:center;gap:8px;margin:16px 0 8px;font-size:13px;
  font-weight:700}
.ddl-card{border:1px solid var(--line);border-left:4px solid var(--line-2);
  border-radius:11px;margin:8px 0;background:#fff}
.ddl-card.red{border-left-color:var(--red)}
.ddl-card.amber{border-left-color:#d97706}
.ddl-card.blue{border-left-color:var(--blue)}
.ddl-card.slate{border-left-color:var(--faint)}
.ddl-card>summary{list-style:none;display:flex;align-items:center;gap:8px;flex-wrap:wrap;
  padding:10px 12px;cursor:pointer;min-height:46px}
.ddl-card>summary::-webkit-details-marker{display:none}
.ddl-card>summary::before{content:"▸";color:var(--faint);font-size:12px;transition:transform .15s}
.ddl-card[open]>summary::before{transform:rotate(90deg)}
.ddl-card .d-title{font-weight:650;font-size:13px;flex:1;min-width:0}
.ddl-card .d-due{font-size:12px;color:var(--muted);white-space:nowrap}
.ddl-card .d-body{border-top:1px solid var(--line);padding:11px 13px 13px;background:#fcfdff}
.meta-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:7px;margin:4px 0 9px}
.meta-grid div{background:var(--soft);border-radius:8px;padding:7px 9px;font-size:12px}
.meta-grid b{display:block;color:var(--muted);font-size:10.5px;font-weight:550;margin-bottom:1px}
.attach-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;border-top:1px dashed var(--line);
  padding:7px 0;font-size:12.5px}
.attach-row:first-of-type{border-top:0}
.attach-row .a-name{flex:1;min-width:0;word-break:break-all}

/* ---------- 抽屉 / 聊天 / 提示 ---------- */
.drawer-mask{position:fixed;inset:0;background:rgba(15,23,42,.42);opacity:0;
  pointer-events:none;transition:opacity .18s ease;z-index:40}
.drawer-mask.open{opacity:1;pointer-events:auto}
.drawer{position:fixed;top:0;right:0;bottom:0;width:var(--drawer-w);background:#fff;
  border-left:1px solid var(--line);box-shadow:var(--shadow-lg);z-index:41;
  transform:translateX(102%);transition:transform .2s ease;display:flex;flex-direction:column}
.drawer.open{transform:none}
.drawer>header{display:flex;align-items:center;gap:8px;padding:11px 14px;
  border-bottom:1px solid var(--line);background:#fff}
.drawer>header b{font-size:14px;min-width:0;word-break:break-all}
.drawer .drawer-body{flex:1;overflow:auto;padding:13px 14px 24px}
.db-tabs{display:flex;gap:3px;background:var(--soft);border:1px solid var(--line);
  border-radius:11px;padding:3px;margin:2px 0 12px}
.db-tabs button{flex:1;border:0;background:transparent;color:var(--muted);font:inherit;
  font-size:12.5px;font-weight:600;padding:7px 6px;border-radius:8px;cursor:pointer}
.db-tabs button.active{background:#fff;color:var(--text);box-shadow:0 1px 3px rgba(15,23,42,.10)}
.db-copy{font-size:13px;color:var(--text);line-height:1.6;margin:0 0 10px}
.db-pair{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap}
.db-pair-main{flex:1;min-width:180px;display:flex;flex-direction:column;gap:5px}
.db-pair .actions{margin-top:2px}
.db-qr svg{display:block;width:100%;height:auto}
.db-url{display:block;background:var(--soft);border:1px solid var(--line);border-radius:8px;
  padding:7px 9px;font-size:11.5px;line-height:1.5;word-break:break-all;user-select:all}
.db-warn{display:flex;gap:9px;align-items:center;flex-wrap:wrap;background:#fffbeb;
  border:1px solid #fde68a;color:#92400e;border-radius:10px;padding:9px 11px;
  font-size:12.5px;line-height:1.5;margin-bottom:10px}
.db-log{flex-basis:100%;margin:4px 0 0;padding:7px 9px;max-height:180px;overflow:auto;
  background:#fff;border:1px solid #fde68a;border-radius:8px;color:#7c2d12;
  font:11px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace;
  white-space:pre-wrap;word-break:break-word;user-select:text}
.db-ok{display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.db-switch{display:flex;align-items:center;gap:9px;cursor:pointer;font-size:13px;
  margin:0 0 11px;user-select:none}
.db-switch input{position:absolute;opacity:0;width:1px;height:1px}
.db-switch-track{width:38px;height:22px;border-radius:999px;background:var(--line-2);
  position:relative;flex:none;transition:background .15s}
.db-switch-track::after{content:"";position:absolute;top:3px;left:3px;width:16px;height:16px;
  border-radius:50%;background:#fff;box-shadow:0 1px 2px rgba(15,23,42,.25);
  transition:transform .15s}
.db-switch input:checked+.db-switch-track{background:var(--blue)}
.db-switch input:checked+.db-switch-track::after{transform:translateX(16px)}
.db-switch input:disabled+.db-switch-track{opacity:.55}
.db-hint{border-left:3px solid var(--blue);background:var(--blue-soft,#eff6ff);
  color:var(--muted);border-radius:0 8px 8px 0;padding:8px 10px;font-size:12px;
  line-height:1.6;margin-top:12px}
.db-advanced{margin-top:12px;border:1px solid var(--line);border-radius:11px;padding:9px 11px}
.db-advanced>summary{list-style:none;cursor:pointer;font-size:12.5px;font-weight:600}
.db-advanced>summary::-webkit-details-marker{display:none}
.db-advanced>summary::before{content:"▸";color:var(--faint);font-size:12px;
  display:inline-block;margin-right:6px;transition:transform .15s}
.db-advanced[open]>summary::before{transform:rotate(90deg)}
@media (max-width:420px){.db-pair{justify-content:center}.db-qr{width:150px!important}}
.pdf-frame{width:100%;height:72vh;border:0;border-radius:10px;background:var(--soft)}
.drawer img.preview{max-width:100%;border-radius:10px;box-shadow:var(--shadow)}
#chat-panel{position:fixed;top:0;right:0;width:min(430px,100vw);height:100vh;background:#fff;
  border-left:1px solid var(--line);box-shadow:-8px 0 24px rgba(15,23,42,.12);
  transform:translateX(102%);transition:transform .18s ease;z-index:42;display:flex;flex-direction:column}
#chat-panel.open{transform:none}
#chat-panel header{display:flex;align-items:center;gap:8px;padding:10px 12px;
  border-bottom:1px solid var(--line)}
.chat-trace-seg{margin-left:4px;font-size:11px}
.chat-trace-seg button{padding:2px 7px;font-size:11px}
#chat-log{flex:1;overflow:auto;padding:12px}
.bubble{max-width:90%;margin:6px 0;padding:8px 11px;border-radius:11px;
  white-space:pre-wrap;word-break:break-word;font-size:13px}
.bubble.user{margin-left:auto;background:var(--blue-soft)}
.bubble.assistant{background:var(--soft)}
.bubble .bubble-actions{display:flex;gap:6px;margin-top:8px}
.bubble .bubble-actions .btn{font-size:11.5px}
.chat-index-list{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px;padding-top:6px;
  border-top:1px dashed var(--line)}
.chat-index-list.is-stale{opacity:.55}
.chat-index-badge{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line-2);
  background:#fff;border-radius:999px;padding:1px 7px;font-size:11px;color:var(--ink);
  cursor:pointer}
.chat-index-badge b{color:var(--blue)}
.chat-index-list.is-stale .chat-index-badge{text-decoration:line-through;cursor:default}
.chat-trace-box{margin-top:7px;padding:5px 8px;border:1px solid var(--line);
  border-radius:8px;background:#fff;font-size:11.5px;color:var(--muted)}
.chat-trace-box summary{cursor:pointer;font-weight:600;color:var(--ink);user-select:none}
.chat-trace-item{margin-top:5px;padding-top:5px;border-top:1px dashed var(--line)}
.chat-trace-meta{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:11px}
.chat-trace-meta code{background:var(--soft);padding:1px 5px;border-radius:4px;color:var(--ink)}
.chat-trace-extra{margin-top:4px;background:var(--soft);border-radius:6px;padding:4px 6px;
  font-family:ui-monospace,monospace;font-size:10.5px;white-space:pre-wrap;word-break:break-all;
  color:var(--ink)}
.bubble.chat-thinking{display:inline-flex;align-items:center;gap:6px;color:var(--muted);
  animation:chatBreathe 1.5s ease-in-out infinite}
.bubble.chat-thinking::before{content:"";width:7px;height:7px;border-radius:50%;
  background:var(--blue);opacity:.6;flex:none}
.bubble.chat-error{background:var(--red-bg);border:1px solid var(--red-line);color:var(--red)}
.bubble.user .chat-msg-attachments{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.chat-msg-att{display:flex;align-items:center;gap:5px;background:rgba(255,255,255,.72);
  border:1px solid var(--line);border-radius:8px;padding:3px 6px;max-width:190px}
.chat-msg-att-thumb{width:36px;height:36px;object-fit:cover;border-radius:6px;flex:none}
.chat-msg-att-icon{width:36px;height:36px;display:inline-flex;align-items:center;
  justify-content:center;border-radius:6px;background:var(--soft);flex:none;font-size:16px}
.chat-msg-att-name{font-size:11.5px;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;max-width:130px}
.chat-msg-att-meta{font-size:10px;color:var(--muted);white-space:nowrap;flex:none}
.chat-msg-att-icon.chat-msg-att-pdf{font-size:10px;font-weight:700;color:var(--red);
  background:var(--red-bg);border:1px solid var(--red-line)}
@keyframes chatBreathe{0%,100%{opacity:.55}50%{opacity:1}}
@media (prefers-reduced-motion:reduce){.bubble.chat-thinking{animation:none}}
.llm-form{display:flex;flex-direction:column;gap:9px;margin-top:14px;padding:12px;
  border:1px solid var(--line);border-radius:12px;background:#fbfcff}
.llm-form label{font-size:12.5px;display:flex;align-items:center;gap:7px}
.llm-form label.block{display:block}
.llm-form input[type=text],.llm-form input[type=password],.llm-form input[type=number],
.llm-form select{width:100%;border:1px solid var(--line-2);border-radius:8px;padding:7px 9px;
  font-size:12.5px;background:#fff}
.llm-form .llm-fields{display:flex;flex-direction:column;gap:7px;margin:2px 0 4px 24px}
.llm-form .llm-fields[hidden]{display:none}
.llm-form .llm-result{font-size:11.5px;color:var(--muted)}
#chat-form textarea{min-height:44px;flex:1}
#chat-form{display:flex;align-items:flex-end;gap:6px;padding:8px 10px;
  border-top:1px solid var(--line);background:#fff}
.chat-attach-btn{flex:none;height:44px;min-width:44px;padding:0 8px;font-size:16px}
.chat-attachment-strip{display:flex;gap:8px;align-items:center;padding:8px 12px;
  border-top:1px solid var(--line);background:#fbfcff;overflow-x:auto;flex-wrap:wrap}
.chat-attachment-strip[hidden]{display:none}
.chat-att-count{font-size:11px;color:var(--muted);font-weight:600;flex:none}
.chat-att-item{position:relative;width:62px;flex:none;text-align:center;font-size:10.5px;
  color:var(--muted)}
.chat-att-thumb{width:58px;height:58px;border-radius:9px;border:1px solid var(--line);
  background:var(--soft);overflow:hidden;display:flex;align-items:center;justify-content:center;
  font-size:20px}
.chat-att-thumb img{width:100%;height:100%;object-fit:cover;display:block}
.chat-att-name{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chat-att-meta{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  font-size:9px;line-height:1.25;color:var(--muted)}
.chat-att-pdf-thumb .chat-att-pdf-badge{display:inline-flex;align-items:center;justify-content:center;
  font-size:11px;font-weight:700;letter-spacing:.02em;color:var(--red);background:var(--red-bg);
  border:1px solid var(--red-line);border-radius:5px;padding:1px 5px;line-height:1.25}
.chat-att-pdf-hint{font-size:10.5px;color:var(--muted);flex:none}
.chat-att-remove{position:absolute;top:-5px;right:0;border:0;width:20px;height:20px;
  border-radius:50%;background:#111827;color:#fff;font-size:12px;line-height:1;
  cursor:pointer;padding:0}
#chat-panel.chat-dragover{outline:2px dashed var(--blue);outline-offset:-4px}
.mail-draft-card{border:1px solid var(--line);border-radius:12px;background:#fbfcff;
  padding:10px 11px;margin:8px 0;font-size:12.5px;max-width:100%}
.mail-draft-card .md-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap;
  margin-bottom:6px}
.mail-draft-card .md-head b{font-size:13px}
.mail-draft-card .md-field{display:flex;flex-direction:column;gap:2px;margin-bottom:6px}
.mail-draft-card .md-field label{font-size:11px;color:var(--muted);font-weight:600}
.mail-draft-card input,.mail-draft-card textarea{width:100%;border:1px solid var(--line-2);
  border-radius:8px;padding:6px 8px;font:inherit;font-size:12.5px;background:#fff}
.mail-draft-card textarea{min-height:82px;resize:vertical}
.mail-draft-attachments{display:flex;flex-direction:column;gap:4px;margin-bottom:6px}
.mail-draft-att{display:flex;align-items:center;gap:6px;border:1px solid var(--line);
  border-radius:8px;padding:4px 6px;background:#fff}
.mail-draft-att img{width:34px;height:34px;object-fit:cover;border-radius:6px;
  border:1px solid var(--line);flex:none}
.mail-draft-att .md-att-icon{width:34px;height:34px;display:flex;align-items:center;
  justify-content:center;border-radius:6px;background:var(--soft);flex:none;font-size:16px}
.mail-draft-att .md-att-name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;font-size:11.5px}
.mail-draft-warning{border:1px solid var(--amber-line);background:var(--amber-bg);
  color:var(--amber);border-radius:8px;padding:6px 8px;font-size:11.5px;margin:4px 0}
.mail-draft-warning[hidden]{display:none}
.mail-draft-card .md-actions{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.mail-draft-card .md-head input[type=file]{display:none}
.mail-draft-card .btn[disabled]{opacity:.5;cursor:not-allowed}
.layout-mobile .chat-attachment-strip{padding:6px 10px}
.layout-mobile .chat-att-item{width:56px}
.layout-mobile .chat-att-thumb{width:52px;height:52px}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#111827;
  color:#fff;border-radius:9px;padding:8px 15px;font-size:12.5px;opacity:0;
  pointer-events:none;transition:opacity .2s;z-index:60;max-width:90vw;text-align:center;
  display:flex;align-items:center;justify-content:center;gap:10px;flex-wrap:wrap}
#toast.show{opacity:.96;pointer-events:auto}
#toast .toast-action{border:1px solid rgba(255,255,255,.45);background:rgba(255,255,255,.14);
  color:#fff;border-radius:7px;padding:3px 10px;font-size:12px;font-weight:650;
  cursor:pointer;white-space:nowrap;min-height:26px;line-height:1.2}
#toast .toast-action:hover{background:rgba(255,255,255,.26)}

/* ---------- 新手引导 / 插件中心 ---------- */
.onboard-card{background:linear-gradient(135deg,rgba(37,99,235,.10),rgba(124,58,237,.07)),#fff;
  border:1px solid rgba(37,99,235,.18);border-radius:16px;padding:18px 20px;margin-bottom:14px;
  box-shadow:var(--shadow)}
.onboard-kicker{font-size:11px;font-weight:700;letter-spacing:.14em;color:var(--blue);text-transform:uppercase}
.onboard-card h2{font-size:20px;letter-spacing:-.02em;margin:3px 0 4px}
.onboard-card p{color:var(--muted);font-size:12.5px}
.onboard-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:14px}
.onboard-step{display:flex;flex-direction:column;gap:6px;background:#fff;
  border:1px solid var(--line);border-radius:12px;padding:12px}
.onboard-step .step-head{display:flex;align-items:center;gap:8px}
.onboard-step .step-no{width:26px;height:26px;border-radius:50%;background:var(--blue);color:#fff;
  font-weight:800;display:flex;align-items:center;justify-content:center;flex:none;font-size:12px}
.onboard-step b{display:block;font-size:13px}
.onboard-step p{font-size:11.5px;color:var(--muted);margin:0}
.onboard-step .btn{margin-top:auto;width:100%;min-height:34px}
.onboard-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
.study-cta{display:flex;align-items:center;gap:12px;flex-wrap:wrap;
  margin-top:14px;padding-top:13px;border-top:1px dashed rgba(37,99,235,.25)}
.study-cta .sub{color:var(--muted);font-size:12px}
.study-cta b{display:block;font-size:13px;color:var(--ink)}
.study-cta .btn{margin-left:auto}
.demo-banner{display:flex;justify-content:space-between;gap:12px;align-items:center;flex-wrap:wrap;
  background:linear-gradient(135deg,rgba(22,101,52,.08),rgba(37,99,235,.06)),#fff;
  border-color:rgba(22,101,52,.2)}
.demo-banner h2{font-size:16px}
.empty-actions{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.modal-mask{position:fixed;inset:0;background:rgba(15,23,42,.46);opacity:0;pointer-events:none;
  display:none;transition:opacity .18s;z-index:50}
.modal-mask.open{display:block;opacity:1;pointer-events:auto}
.modal{position:fixed;left:50%;top:50%;transform:translate(-50%,-46%) scale(.98);opacity:0;
  pointer-events:none;display:none;width:min(660px,calc(100vw - 24px));max-height:86vh;overflow:auto;
  background:#fff;border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow-lg);
  z-index:51;transition:opacity .18s,transform .18s}
.modal.open{display:block;opacity:1;pointer-events:auto;transform:translate(-50%,-50%) scale(1)}
.modal>header{display:flex;align-items:center;gap:8px;padding:12px 16px;border-bottom:1px solid var(--line)}
.modal>header b{font-size:15px}
.modal .modal-body{padding:14px 16px 18px}
.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.form-grid section{border:1px solid var(--line);border-radius:12px;padding:12px;background:#fcfdff}
.form-grid h3{font-size:13px;margin-bottom:8px}
.field{display:flex;flex-direction:column;gap:4px;margin-bottom:8px}
.field label{font-size:11.5px;color:var(--muted);font-weight:600}
.field input,.field select{width:100%}
.plugin-list{display:flex;flex-direction:column;gap:10px;margin-top:12px}
.plugin-row{display:flex;align-items:flex-start;gap:12px;border:1px solid var(--line);
  border-radius:12px;padding:12px;background:#fcfdff}
.plugin-row .plugin-main{flex:1;min-width:0}
.plugin-row .plugin-main b{font-size:13.5px}
.plugin-row .meta{margin-top:3px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px;
  background:var(--faint)}
.dot.on{background:var(--green)}
/* ---------- 首次启动向导 / 插件市场 ---------- */
.setup-mask{position:fixed;inset:0;background:rgba(15,23,42,.55);z-index:70;
  display:flex;align-items:center;justify-content:center;padding:18px}
.setup-panel{width:min(880px,100%);max-height:88vh;overflow:auto;background:#fff;
  border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow-lg);padding:22px 24px}
.setup-kicker{font-size:11px;font-weight:700;letter-spacing:.14em;color:var(--blue);text-transform:uppercase}
.setup-panel h2{font-size:21px;letter-spacing:-.02em;margin:3px 0 6px}
.setup-panel .sub{font-size:12.5px}
.setup-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-top:16px}
.setup-card{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--line);
  border-radius:12px;padding:12px;background:#fcfdff;cursor:pointer;transition:all .15s ease}
.setup-card.on{border-color:var(--blue);box-shadow:0 0 0 3px var(--blue-ring);background:#fff}
.setup-card input{width:16px;height:16px;margin-top:2px;flex:none}
.setup-card b{font-size:13.5px}
.setup-card .meta{margin-top:3px}
.setup-card p{font-size:11.5px;color:var(--muted);margin:5px 0 0}
.setup-actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:18px;align-items:center}
.setup-note{font-size:11.5px;color:var(--muted)}
.pm-tabs{display:flex;gap:6px;margin:2px 0 12px;border-bottom:1px solid var(--line);padding-bottom:8px}
.pm-tab{border:1px solid var(--line);background:#fff;border-radius:9px;padding:5px 13px;
  font-size:12.5px;cursor:pointer;color:var(--muted)}
.pm-tab.active{background:var(--blue);border-color:var(--blue);color:#fff}
.pm-toolbar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;align-items:center}
.pm-toolbar select{height:32px;font-size:12px}
.pm-warn{border:1px dashed rgba(180,83,9,.35);background:rgba(245,158,11,.08);
  border-radius:10px;padding:9px 11px;font-size:11.5px;color:#92400e;margin:8px 0 10px}
.market-row{border:1px solid var(--line);border-radius:12px;padding:11px 12px;
  background:#fcfdff;display:flex;gap:12px;align-items:flex-start}
.market-row .market-main{flex:1;min-width:0}
.market-row b{font-size:13.5px}
.market-row .meta{margin-top:3px}
.market-row p.meta{margin-top:5px}
.market-actions{display:flex;gap:6px;align-items:center;flex:none}
.url-form{border:1px solid var(--line);border-radius:12px;padding:12px;margin-top:10px;background:#f8fafc}
.url-form .grid3{display:grid;grid-template-columns:1.2fr 1.2fr 1fr;gap:8px}
@media(max-width:960px){.setup-grid{grid-template-columns:1fr}.url-form .grid3{grid-template-columns:1fr}}
.widget .item{padding:8px 0}
@media(max-width:960px){.onboard-steps{grid-template-columns:1fr}.form-grid{grid-template-columns:1fr}}

/* ---------- 学期 / 健康 / 智能解析 ---------- */
.semester-select{height:30px;font-size:12px;max-width:190px;padding:0 26px 0 9px}
.week-badge{font-variant-numeric:tabular-nums}
.svc{cursor:pointer;user-select:none}
.svc.warn{color:#92400e;border-color:var(--amber-line);background:var(--amber-bg)}
.svc.warn i{background:#d97706}
.svc.error{color:var(--red);border-color:var(--red-line);background:var(--red-bg)}
.svc.error i{background:var(--red)}
.readonly-banner{position:sticky;top:50px;z-index:29;display:flex;align-items:center;gap:8px;
  padding:6px 18px;font-size:12px;color:#92400e;background:var(--amber-bg);
  border-bottom:1px solid var(--amber-line)}
.health-strip{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:9px 14px}
.health-strip b{font-size:12.5px}
.health-strip .health-item{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;
  color:var(--muted);background:var(--soft);border-radius:var(--radius-pill);padding:3px 9px}
.health-dot{width:7px;height:7px;border-radius:50%;background:var(--green);display:inline-block}
.health-dot.degraded,.health-dot.stale{background:#d97706}
.health-dot.error{background:var(--red)}
.health-item .h-sum{max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.health-target{font-weight:600;color:var(--text)}
.health-metrics{display:flex;gap:6px;flex-wrap:wrap;margin-top:5px}
.health-metrics span{font-size:11px;background:var(--soft);border-radius:6px;padding:2px 6px}
.daemon-hb-card{border:1px solid var(--line);border-radius:12px;padding:11px 12px;
  background:#fcfdff;margin-top:10px}
.daemon-hb-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px}
.daemon-hb-head .meta{font-size:11.5px}
.daemon-hb-row{display:flex;align-items:flex-start;gap:8px;padding:7px 0;
  border-top:1px dashed var(--line)}
.daemon-hb-row:first-child{border-top:0}
.daemon-hb-main{flex:1;min-width:0}
.daemon-hb-sum{font-size:11.5px;color:var(--muted);line-height:1.45;
  word-break:break-word;margin-top:2px}
.weakness-subjects{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}
.weakness-subject-btn{border:1px solid var(--line);background:var(--soft);border-radius:var(--radius-pill);
  padding:4px 10px;font-size:12px;color:var(--text);cursor:pointer}
.weakness-subject-btn.active{border-color:var(--blue);background:var(--blue-soft);
  color:var(--blue);font-weight:600}
.weakness-list{display:grid;grid-template-columns:1fr;gap:7px}
.weakness-item{border:1px solid var(--line);border-radius:10px;padding:8px 10px;background:#fcfdff}
.weakness-item-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.weakness-item-head b{font-size:12.5px;min-width:0;word-break:break-word}
.weakness-note{font-size:12px;line-height:1.5;color:var(--text);margin-top:4px;
  word-break:break-word}
.weakness-meta{font-size:10.5px;color:var(--muted);margin-top:3px}
.weakness-empty{font-size:12px;color:var(--muted);padding:6px 0}
@media(max-width:767px){
  .weakness-subjects{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-bottom:2px}
  .weakness-subject-btn{flex:0 0 auto;min-height:36px}
  .weakness-item{padding:8px}
  .weakness-item-head{align-items:flex-start}
  .weakness-list{grid-template-columns:1fr}
}
.parse-zone{display:flex;flex-direction:column;gap:8px}
.parse-zone textarea{min-height:72px}
.parse-row{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.parse-field{display:flex;flex-direction:column;gap:3px}
.parse-field label{font-size:11px;color:var(--muted);font-weight:600}
.parse-field input,.parse-field select,.parse-field textarea{width:100%}
.parse-note{grid-column:1 / -1}
.ddl-time-group{border:1px solid var(--line);border-radius:10px;padding:8px 10px 9px;
  background:#fbfcff;display:flex;flex-direction:column;gap:6px;min-width:0}
.ddl-time-group+.ddl-time-group{margin-top:8px}
.ddl-time-group-title{font-size:11.5px;font-weight:650;color:var(--muted);
  display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.ddl-time-group .parse-row{gap:8px}
.ddl-time-group .parse-field{min-width:0}
.ddl-time-group .parse-field input{min-width:0;max-width:100%;box-sizing:border-box}
.ddl-smart-fold{border:1px solid var(--line);border-radius:10px;padding:7px 10px;
  background:#fbfcff;margin-bottom:8px}
.ddl-smart-fold>summary{font-size:12px;font-weight:600;color:var(--muted);
  cursor:pointer;min-height:30px;display:flex;align-items:center}
.parse-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.parse-warnings{font-size:11.5px;color:#92400e;background:var(--amber-bg);
  border:1px solid var(--amber-line);border-radius:8px;padding:7px 9px;margin-top:8px}
.affairs-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.affairs-grid .card{margin-bottom:0}
.queue-row{border-top:1px dashed var(--line);padding:7px 0;font-size:12.5px}
.queue-row:first-child{border-top:0}
.queue-row summary{cursor:pointer;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.queue-row summary::-webkit-details-marker{display:none}
.queue-content{white-space:pre-wrap;word-break:break-word;color:var(--text);
  background:var(--soft);border-radius:8px;padding:7px 9px;margin-top:6px;font-size:12px}
.brief-text{white-space:pre-wrap;font:12px/1.65 ui-monospace,Consolas,monospace;
  background:var(--soft);border-radius:8px;padding:9px 10px;max-height:260px;overflow:auto;
  min-width:0;max-width:100%;overflow-wrap:anywhere;word-break:break-word}
.sync-entry{border-top:1px dashed var(--line);padding:7px 0}
.sync-entry:first-child{border-top:0}
.gsearch-result{border-top:1px dashed var(--line);padding:9px 6px;border-radius:8px;cursor:pointer}
.gsearch-result:first-child{border-top:0}
.gsearch-result:hover,.gsearch-result.active{background:var(--soft)}
.gsearch-group{margin:10px 0 4px}
.gsearch-bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.gsearch-bar input{flex:1;min-width:200px}
.gsearch-kbd{font-size:11px;color:var(--faint);white-space:nowrap}
.gsearch-filters{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 4px}
.gsearch-filter{border:1px solid var(--line);background:#fff;color:var(--muted);
  border-radius:999px;padding:4px 10px;font-size:12px;cursor:pointer;min-height:28px}
.gsearch-filter.active{background:var(--blue);border-color:var(--blue);color:#fff;font-weight:600}
.gsearch-filter .count{opacity:.75;margin-left:4px;font-size:11px}
.gsearch-section-hd{display:flex;align-items:center;gap:6px;margin:12px 0 2px;
  font-size:12px;font-weight:650;color:var(--muted)}
.gsearch-result .title{font-weight:600;font-size:13px;display:flex;gap:6px;
  align-items:center;flex-wrap:wrap}
.gsearch-snippet{font-size:12px;color:var(--text);margin-top:3px;line-height:1.55}
.gsearch-tags{display:flex;gap:4px;flex-wrap:wrap;margin-top:4px}
.gs-mark{background:#fde68a;color:inherit;padding:0 1px;border-radius:3px}
.search-hit-flash{animation:gsFlash 2.4s ease;outline:2px solid var(--blue);
  outline-offset:2px;border-radius:10px}
@keyframes gsFlash{0%{background:#fef3c7}35%{background:#dbeafe}100%{background:transparent}}
.media-preview{display:block;border-radius:10px;background:#000;max-height:70vh;width:100%}
.media-preview.audio{background:var(--soft);padding:8px}
.nt-reader-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:14px;align-items:start}
.nt-reader-grid.has-media{grid-template-columns:240px minmax(0,1fr)}
.nt-reader-grid.has-media .nt-media-col{grid-column:1;grid-row:1}
.nt-reader-grid.has-media .nt-toc-col{grid-column:1;grid-row:2;position:static;max-height:42vh}
.nt-reader-grid.has-media .nt-note-col{grid-column:2;grid-row:1 / span 2}
.nt-reader-grid.has-toc:not(.has-media){grid-template-columns:200px minmax(0,1fr)}
.nt-toc-col{position:sticky;top:0;align-self:start;border:1px solid var(--line);
  border-radius:12px;padding:9px 10px;background:#fbfcff;max-height:72vh;overflow:auto}
.nt-toc-title{font-size:12px;font-weight:700;color:var(--muted);margin-bottom:6px;
  display:flex;align-items:center;justify-content:space-between;gap:6px}
.nt-toc-list{display:flex;flex-direction:column;gap:3px}
.nt-toc-item{display:flex;align-items:center;gap:6px;width:100%;border:0;background:transparent;
  text-align:left;border-radius:8px;padding:5px 7px;font-size:12px;color:var(--text);
  cursor:pointer;line-height:1.45}
.nt-toc-item:hover{background:var(--soft)}
.nt-toc-item.active{background:var(--blue-soft);color:var(--blue);font-weight:650}
.nt-toc-item .nt-toc-time{font-size:10.5px;color:var(--faint);font-variant-numeric:tabular-nums;
  flex:none}
.nt-toc-item.active .nt-toc-time{color:var(--blue)}
.nt-toc-item .nt-toc-label{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.nt-media-col{align-self:start;min-width:0}
.nt-media-panel{border:1px solid var(--line);border-radius:12px;background:#fbfcff;
  padding:9px 10px;margin-bottom:10px}
.nt-media-panel>summary{list-style:none;cursor:pointer;display:flex;align-items:center;
  gap:6px;font-size:12.5px;font-weight:650;color:var(--ink)}
.nt-media-panel>summary::-webkit-details-marker{display:none}
.nt-media-panel>summary::before{content:"▸";color:var(--faint);transition:transform .15s}
.nt-media-panel[open]>summary::before{transform:rotate(90deg)}
.nt-media-panel .nt-media-player{width:100%;max-height:62vh;border-radius:10px;margin-top:8px;
  background:#000;display:block}
.nt-media-panel audio.nt-media-player{background:var(--soft);padding:6px}
.nt-media-panel .nt-media-fallback{font-size:12px;color:var(--muted);margin-top:6px;line-height:1.6}
.nt-media-panel .nt-media-actions{display:flex;gap:6px;flex-wrap:wrap;margin-top:7px}
.nt-note-col{min-width:0}
.nt-ts{display:inline-flex;align-items:center;border:1px solid rgba(37,99,235,.28);
  background:var(--blue-soft);color:var(--blue);border-radius:999px;padding:0 7px;
  margin:0 2px;font-size:11.5px;font-weight:650;line-height:1.6;cursor:pointer;
  font-variant-numeric:tabular-nums;vertical-align:baseline}
.nt-ts:hover{background:#dbeafe}
.nt-sec-active{background:#fef9c3;border-radius:4px;padding:0 3px;margin:0 -3px}
#nt-sel-toolbar{position:fixed;z-index:65;display:none;align-items:center;gap:4px;
  background:#111827;color:#fff;border-radius:10px;padding:4px;box-shadow:var(--shadow-lg)}
#nt-sel-toolbar.show{display:flex}
#nt-sel-toolbar button{border:0;background:transparent;color:#fff;border-radius:7px;
  padding:5px 9px;font-size:12px;font-weight:600;cursor:pointer;white-space:nowrap}
#nt-sel-toolbar button:hover{background:rgba(255,255,255,.16)}
.nt-sel-meta{font-size:10.5px;color:#cbd5e1;padding:0 4px;white-space:nowrap}
@media(max-width:1100px){
  .nt-reader-grid.has-media,.nt-reader-grid.has-toc:not(.has-media){
    grid-template-columns:minmax(0,1fr)}
  .nt-reader-grid.has-media .nt-media-col,
  .nt-reader-grid.has-media .nt-toc-col,
  .nt-reader-grid.has-media .nt-note-col{grid-column:auto;grid-row:auto}
  .nt-toc-col,.nt-reader-grid.has-media .nt-toc-col{position:static;max-height:none}
}
@container (max-width:820px){
  .nt-reader-grid.has-media,.nt-reader-grid.has-toc:not(.has-media){
    grid-template-columns:minmax(0,1fr)}
  .nt-reader-grid.has-media .nt-media-col,
  .nt-reader-grid.has-media .nt-toc-col,
  .nt-reader-grid.has-media .nt-note-col{grid-column:auto;grid-row:auto}
  .nt-toc-col,.nt-reader-grid.has-media .nt-toc-col{position:static;max-height:none}
}
@media(max-width:767px){
  .nt-reader-grid.has-media,.nt-reader-grid.has-toc:not(.has-media){
    grid-template-columns:minmax(0,1fr)}
}
#chat-tools{border-bottom:1px solid var(--line);padding:8px 12px;max-height:150px;
  overflow:auto;background:#fbfcff}
.chat-tools-hd{display:flex;align-items:center;gap:6px;flex-wrap:wrap;
  font-size:11.5px;font-weight:650;color:var(--muted);margin-bottom:5px}
.chat-tool-chips{display:flex;flex-wrap:wrap;gap:4px}
.chat-tool-chip{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);
  background:#fff;border-radius:999px;padding:2px 8px;font-size:11px;color:var(--muted);
  white-space:nowrap}
.chat-tool-chip b{color:var(--text);font-weight:600}
.chat-tool-chip.write{border-color:var(--amber-line);background:var(--amber-bg);
  color:var(--amber)}
#chat-quick-actions{padding:8px 12px;border-top:1px solid var(--line);background:#fbfcff}
.chat-quick-hd{font-size:11.5px;font-weight:650;color:var(--muted);margin-bottom:5px;
  display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.chat-quick-chips{display:flex;flex-wrap:wrap;gap:6px}
.chat-quick-chip{border:1px solid rgba(37,99,235,.25);background:var(--blue-soft);
  color:var(--blue);border-radius:999px;padding:5px 11px;font-size:12px;font-weight:600;
  cursor:pointer;min-height:30px}
.chat-quick-chip:hover{background:#dbeafe}
.chat-offline-note{font-size:11px;color:var(--muted);font-weight:400}

/* ---------- 笔记页 / 两级热力图 ---------- */
.notes-layout{display:grid;grid-template-columns:250px minmax(0,1fr);gap:14px}
.notes-side{align-self:start;position:sticky;top:58px}
.notes-main{display:flex;flex-direction:column;gap:14px;min-width:0}
.notes-split{display:grid;grid-template-columns:minmax(280px,380px) minmax(0,1fr);gap:14px}
.nt-course{display:flex;align-items:flex-start;gap:6px;border:1px solid var(--line);
  border-radius:10px;padding:7px 8px;margin:6px 0;cursor:pointer;background:#fff}
.nt-course:hover{background:var(--soft)}
.nt-course.active{border-color:var(--blue);box-shadow:0 0 0 3px var(--blue-ring)}
.nt-course-main{min-width:0;flex:1}
.nt-course-name{font-weight:650;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nt-star{border:0;background:transparent;color:var(--faint);font-size:16px;cursor:pointer;
  line-height:1;padding:4px;min-width:28px;min-height:28px;display:inline-flex;
  align-items:center;justify-content:center;border-radius:6px;flex:none}
.nt-star:hover{background:var(--soft)}
.nt-star.on{color:#d97706}
.nt-pin-item{display:flex;align-items:center;gap:10px;border:1px solid var(--line);
  border-radius:10px;padding:8px 10px;margin:6px 0;background:#fcfdff}
.nt-pin-main{min-width:0;flex:1}
.nt-pin-title{font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nt-listcard{max-height:640px;overflow:auto}
.nt-searchbar{display:flex;gap:8px;margin-bottom:8px}
.nt-searchbar input{flex:1;min-width:0}
.nt-searchbar select{width:120px}
.nt-search-head{margin:6px 0}
.nt-hit{border-top:1px dashed var(--line);padding:7px 2px;cursor:pointer}
.nt-hit:first-of-type{border-top:0}
.nt-hit:hover{background:var(--soft)}
.nt-hit-title{font-weight:600;font-size:12.5px}
.nt-snippet{font-size:11.5px;color:var(--muted);margin-top:2px}
.nt-lecture{display:flex;align-items:center;gap:7px;flex-wrap:wrap;border-top:1px dashed var(--line);
  padding:8px 2px;cursor:pointer}
.nt-lecture:first-child{border-top:0}
.nt-lecture:hover{background:var(--soft)}
.nt-date{font-variant-numeric:tabular-nums;color:var(--muted);font-size:11.5px;white-space:nowrap}
.nt-lec-title{font-weight:600;font-size:12.5px;flex:1;min-width:100px}
.nt-pin-btn{min-height:26px;padding:2px 7px}
.notes-reader{min-height:740px}
.nt-reader-body{height:calc(100vh - 170px);min-height:740px;overflow:auto;container-type:inline-size}
.nt-pdf{height:100%;width:100%;border:0;border-radius:10px;background:var(--soft)}
.notes-split.list-collapsed{grid-template-columns:minmax(0,1fr)}
.notes-split.list-collapsed .nt-listcard{display:none}

/* ---------- 笔记：PDF / Markdown 视图与元信息折叠 ---------- */
.nt-view-switch button{min-height:26px;padding:2px 9px;font-size:11.5px}
.nt-view-switch button:disabled{opacity:.42;cursor:not-allowed}
.ddl-unconfirmed-badge{background:#fef3c7;color:#92400e;border:1px solid #fde68a}
.nt-md-meta{border:1px solid var(--line);background:var(--soft);border-radius:9px;
  margin:0 0 10px;font-size:12px}
.nt-md-meta>summary{list-style:none;display:flex;align-items:center;gap:8px;
  cursor:pointer;padding:7px 10px;min-height:34px;flex-wrap:wrap}
.nt-md-meta>summary::-webkit-details-marker{display:none}
.nt-md-meta>summary::before{content:"▸";color:var(--faint);font-size:11px;
  transition:transform .15s}
.nt-md-meta[open]>summary::before{transform:rotate(90deg)}
.nt-md-meta-tag{background:var(--blue-soft);color:var(--blue);border-radius:999px;
  padding:1px 8px;font-weight:650;font-size:10.5px;white-space:nowrap}
.nt-md-meta-body{border-top:1px dashed var(--line);padding:8px 12px;background:#fff;
  font-size:12.5px;line-height:1.7}
.nt-md-meta-body p{margin:3px 0}
.nt-md-meta-body:empty{display:none}

/* ---------- 笔记：沉浸式全屏阅读层 ---------- */
body.nt-fs-open{overflow:hidden}
.nt-fs{position:fixed;inset:0;z-index:9999;background:#0b1220;display:flex;
  flex-direction:column;color:#e2e8f0}
.nt-fs-bar{height:44px;flex:none;display:flex;align-items:center;gap:6px;
  padding:0 10px;background:#111827;border-bottom:1px solid #1f2937;
  overflow-x:auto;overflow-y:hidden;scrollbar-width:none;white-space:nowrap}
.nt-fs-bar::-webkit-scrollbar{display:none}
.nt-fs-title{flex:1;min-width:120px;overflow:hidden;text-overflow:ellipsis;
  font-size:13px;font-weight:650;color:#f8fafc;white-space:nowrap}
.nt-fs-bar .btn{flex:none;min-height:28px;padding:3px 9px;font-size:11.5px}
.nt-fs-seg{flex:none;background:#1f2937;border-color:#374151}
.nt-fs-seg button{color:#cbd5e1;min-height:24px;padding:2px 10px;font-size:11.5px}
.nt-fs-seg button.active{background:#e5e7eb;color:#111827}
.nt-fs-seg button:disabled{opacity:.4;cursor:not-allowed}
.nt-fs-exit{background:#b91c1c;border-color:#b91c1c;color:#fff}
.nt-fs-exit:hover{background:#991b1b;border-color:#991b1b}
.nt-fs-body{height:calc(100vh - 44px);width:100vw;flex:none;background:#0b1220;
  overflow:auto;position:relative}
.nt-fs-frame{width:100%;height:100%;border:0;background:#fff;display:block}
.nt-fs-md{max-width:1000px;margin:0 auto;padding:18px 22px 40px;color:#e2e8f0}
.nt-fs-md .md{color:#e2e8f0}
.nt-fs-md .md h1,.nt-fs-md .md h2,.nt-fs-md .md h3,.nt-fs-md .md h4{color:#f8fafc}
.nt-fs-md .md blockquote{background:rgba(148,163,184,.12);color:#cbd5e1;
  border-left-color:#60a5fa}
.nt-fs-md .md code{background:#1f2937;color:#e5e7eb}
.nt-fs-md .nt-md-meta{background:#111827;border-color:#1f2937;color:#cbd5e1}
.nt-fs-md .nt-md-meta-body{background:#0f172a}
.nt-fs-md .nt-md-meta-tag{background:#1e3a8a;color:#bfdbfe}
@media(max-width:720px){.nt-fs-title{min-width:80px}}

/* ---------- 笔记：合订本与资料汇编 ---------- */
.nt-compendiums{background:linear-gradient(135deg,rgba(37,99,235,.05),rgba(13,148,136,.05)),#fff;
  border-color:rgba(37,99,235,.16)}
.nt-comp-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));
  gap:10px;margin-top:2px}
.nt-comp-card{position:relative;border:1px solid var(--line);border-left:4px solid var(--line-2);
  border-radius:11px;padding:9px 11px 10px;background:#fff;cursor:pointer;min-width:0;
  transition:box-shadow .15s ease,border-color .15s ease,transform .15s ease}
.nt-comp-card:hover{box-shadow:var(--shadow);transform:translateY(-1px)}
.nt-comp-card.active{border-color:var(--blue);box-shadow:0 0 0 2px var(--blue-ring)}
.nt-kind-comp{border-left-color:#4f46e5;background:linear-gradient(180deg,#f7f7ff,#fff)}
.nt-kind-sheet{border-left-color:#d97706;background:linear-gradient(180deg,#fffbf0,#fff)}
.nt-kind-compil{border-left-color:#0d9488;background:linear-gradient(180deg,#f2fdfa,#fff)}
.nt-comp-hd{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding-right:16px}
.nt-comp-kind{font-size:10.5px;font-weight:700;border-radius:999px;padding:1px 8px;
  line-height:1.6;white-space:nowrap}
.nt-kind-comp .nt-comp-kind{background:#e0e7ff;color:#3730a3}
.nt-kind-sheet .nt-comp-kind{background:#fef3c7;color:#92400e}
.nt-kind-compil .nt-comp-kind{background:#ccfbf1;color:#115e59}
.nt-comp-src{font-size:10px;color:#6d28d9;background:#f5f3ff;border:1px solid #ddd6fe;
  border-radius:999px;padding:0 7px;line-height:1.6;white-space:nowrap}
.nt-comp-title{font-weight:650;font-size:12.5px;line-height:1.45;margin-top:6px;
  color:var(--ink);word-break:break-word}
.nt-comp-foot{display:flex;align-items:flex-end;gap:8px;margin-top:4px;flex-wrap:wrap}
.nt-comp-foot .nt-comp-meta{margin-top:0;flex:1;min-width:0}
.nt-comp-fs{border:1px solid var(--line);background:#fff;color:var(--blue);
  border-radius:7px;padding:2px 8px;font-size:10.5px;font-weight:650;
  cursor:pointer;white-space:nowrap;flex:none}
.nt-comp-fs:hover{background:var(--blue-soft);border-color:rgba(37,99,235,.3)}
.nt-comp-del{position:absolute;top:6px;right:6px;width:20px;height:20px;border:0;
  border-radius:6px;background:transparent;color:var(--faint);font-size:14px;line-height:1;
  cursor:pointer;padding:0}
.nt-comp-del:hover{background:var(--red-bg);color:var(--red)}
.nt-pin-title{font-size:11.5px;font-weight:700;color:var(--muted);margin:4px 0}
.nt-lecture-fold{margin-top:8px;border-top:1px dashed var(--line)}
.nt-lecture-fold>summary{list-style:none;display:flex;align-items:center;gap:8px;
  cursor:pointer;padding:8px 2px;font-size:12.5px;font-weight:650;min-height:34px}
.nt-lecture-fold>summary::-webkit-details-marker{display:none}
.nt-lecture-fold>summary::before{content:"▸";color:var(--faint);font-size:11px;
  transition:transform .15s}
.nt-lecture-fold[open]>summary::before{transform:rotate(90deg)}
.nt-lecture-fold .hint{margin-left:auto;font-weight:400}
.nt-pin-title + .nt-pin-item{margin-top:4px}
.nt-page-jump{display:inline-flex;align-items:center;gap:4px;font-size:11.5px;
  color:var(--muted)}
.nt-page-jump input{height:28px;width:62px;padding:0 6px;font-size:12px}

/* ---------- 笔记：合订 / 上传弹窗 ---------- */
.nt-modal-mask{position:fixed;inset:0;background:rgba(15,23,42,.46);z-index:80;
  display:flex;align-items:center;justify-content:center;padding:16px}
.nt-modal{background:#fff;border-radius:16px;border:1px solid var(--line);
  box-shadow:var(--shadow-lg);width:min(780px,calc(100vw - 24px));max-height:88vh;
  display:flex;flex-direction:column}
.nt-modal>header{display:flex;align-items:center;gap:8px;padding:11px 14px;
  border-bottom:1px solid var(--line)}
.nt-modal-body{padding:12px 14px 16px;overflow:auto}
.nt-modal-tabs{display:flex;gap:6px;margin-bottom:12px;flex-wrap:wrap}
.nt-modal-tabs button{border:1px solid var(--line);background:var(--soft);color:var(--muted);
  border-radius:999px;padding:5px 13px;font-size:12.5px;font-weight:600;cursor:pointer}
.nt-modal-tabs button.active{background:var(--blue);border-color:var(--blue);color:#fff}
.nt-src-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:8px}
.nt-sub-title{font-size:12px;font-weight:700;color:var(--ink);margin-bottom:5px}
.nt-src-list{max-height:260px;overflow:auto;border:1px solid var(--line);border-radius:10px;
  padding:5px;background:#fcfdff}
.nt-src-row{display:flex;align-items:flex-start;gap:7px;padding:5px 6px;border-radius:7px;
  font-size:12px;color:var(--text);cursor:pointer}
.nt-src-row:hover{background:var(--soft)}
.nt-src-row input{margin-top:2px;flex:none}
.nt-src-row span{min-width:0;word-break:break-word}
.nt-picked{max-height:260px;overflow:auto;border:1px dashed var(--line-2);border-radius:10px;
  padding:5px;min-height:120px;background:#fff}
.nt-picked-row{display:flex;align-items:center;gap:7px;padding:5px 4px;
  border-top:1px dashed var(--line);font-size:12px}
.nt-picked-row:first-child{border-top:0}
.nt-picked-order{width:20px;height:20px;border-radius:50%;background:var(--blue-soft);
  color:var(--blue);font-size:10.5px;font-weight:700;display:inline-flex;align-items:center;
  justify-content:center;flex:none}
.nt-picked-label{min-width:0;flex:1;word-break:break-word}
.nt-picked-btns{display:inline-flex;gap:3px;flex:none}
.nt-picked-btns .btn{min-height:24px;padding:1px 6px;font-size:11px}
.nt-status-list{display:flex;gap:14px;flex-wrap:wrap;padding:8px 2px}
.nt-chip-row{display:flex;gap:6px;flex-wrap:wrap;padding:4px 0}
.nt-chip{border:1px solid var(--line-2);background:#fff;color:var(--muted);
  border-radius:999px;padding:3px 10px;font-size:11.5px;cursor:pointer}
.nt-chip.active{background:var(--blue-soft);border-color:var(--blue);color:var(--blue);font-weight:600}
.sp-course-select,#sp-exam-course,#sp-ingest-course{min-width:180px;max-width:100%}
.sp-custom-builder{margin-top:10px;border-top:1px solid var(--line);padding-top:10px}
.sp-custom-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:780px){.sp-custom-grid{grid-template-columns:1fr}}
.sp-custom-col{border:1px solid var(--line);border-radius:10px;padding:10px;background:#fcfdff;min-width:0}
.sp-custom-list{max-height:300px;overflow:auto;display:flex;flex-direction:column;gap:6px;margin-top:8px}
.sp-cand-row,.sp-basket-row{display:flex;align-items:center;gap:7px;padding:6px 8px;
  border:1px solid var(--line);border-radius:8px;background:#fff;font-size:12px;flex-wrap:wrap}
.sp-cand-row .grow,.sp-basket-row .grow{flex:1;min-width:140px;word-break:break-word}
.sp-scope-warn{display:inline-flex;align-items:center;padding:1px 6px;border-radius:999px;
  font-size:10.5px;background:var(--amber-bg);color:var(--amber);border:1px solid var(--amber-line)}
.sp-range-warnings{border:1px solid var(--amber-line);background:var(--amber-bg);color:var(--amber);
  border-radius:9px;padding:7px 10px;font-size:12px;margin:8px 0}
.sp-exam-artifacts{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:8px 0 12px;
  padding:8px 10px;border:1px solid var(--line);border-radius:10px;background:#f8faff}
@media(max-width:720px){
  .nt-src-grid{grid-template-columns:1fr}
  .nt-comp-grid{grid-template-columns:1fr}
}
.heat-summary{margin-top:4px}
.heat-row.heat-head .heat-cell.head{background:var(--soft);color:var(--muted);font-size:11px;font-weight:600}
.heat-course-row{cursor:pointer;border-radius:8px;padding:2px 4px}
.heat-course-row:hover{background:var(--soft)}
.heat-detail-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.heat-detail{max-height:320px;overflow:auto;border:1px solid var(--line);border-radius:10px;
  padding:7px 9px;background:#fcfdff}
.heat-detail.collapsed{display:none}

/* ---------- 课程胶囊 / 批次加载 / 冲刺卡片 ---------- */
.pill-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:2px 0 12px}
.pill{border:1px solid var(--line);background:#fff;color:var(--text);cursor:pointer;
  display:inline-flex;align-items:center;gap:8px;min-height:32px;padding:6px 12px;
  border-radius:var(--radius-pill);font-size:12.5px;font-weight:600;
  transition:all .15s ease;max-width:100%}
.pill:hover{background:var(--soft);border-color:var(--line-2)}
.pill.active{background:var(--blue);border-color:var(--blue);color:#fff}
.pill-counts{display:inline-flex;gap:4px}
.pill-counts i{font-style:normal;font-size:11px;line-height:1.7;padding:0 6px;
  border-radius:var(--radius-pill);background:rgba(200,58,50,.12);color:var(--red)}
.pill-counts i.p-amber{background:rgba(161,98,7,.14);color:var(--amber)}
.pill.active .pill-counts i{background:rgba(255,255,255,.22);color:#fff}
.distbar{display:flex;height:9px;border-radius:6px;overflow:hidden;background:var(--soft);margin:7px 0 4px}
.distbar i{display:block;height:100%;min-width:0}
.distbar i.red{background:var(--red)}.distbar i.amber{background:#d97706}
.distbar i.green{background:var(--green)}.distbar i.gray{background:#cbd5e1}
.sprint-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:2px 0 4px}
.sprint-card{border:1px solid var(--line);border-radius:12px;padding:11px 12px;
  margin:9px 0;background:#fcfdff}
.sprint-card .sp-ttl{font-weight:650;font-size:13px}
.sprint-card .sprint-body{max-height:6.2em;overflow:hidden;position:relative;
  margin:6px 0 2px;transition:max-height .15s ease}
.sprint-card .sprint-body.open{max-height:none}
.sprint-card .sprint-body:not(.open)::after{content:"";position:absolute;left:0;right:0;
  bottom:0;height:1.6em;background:linear-gradient(transparent,#fcfdff)}
.course-summary .scc-hd{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.course-summary .scc-hd .btn{margin-left:auto}
.batch-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0 2px}
.page-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px}
.md-inline{display:inline}
.question-stem{margin:6px 0 2px;padding:8px 10px;background:var(--soft);border-radius:9px}
.exam-hint{margin-top:6px}
.exam-hint:empty{display:none}
.exam-answer{margin-top:8px;padding:9px 11px;border:1px dashed var(--green-line);
  border-radius:9px;background:var(--green-bg)}

/* ---------- 下拉菜单（更多操作） ---------- */
.menu{position:relative;display:inline-block}
.menu-list{position:absolute;right:0;top:calc(100% + 6px);min-width:200px;background:#fff;
  border:1px solid var(--line);border-radius:12px;box-shadow:var(--shadow-lg);
  padding:6px;display:none;z-index:36}
.menu.open .menu-list{display:block}
.menu-item{display:flex;width:100%;align-items:center;gap:8px;border:0;background:transparent;
  padding:8px 10px;border-radius:8px;font-size:12.5px;color:var(--text);cursor:pointer;
  text-align:left;white-space:nowrap}
.menu-item:hover{background:var(--soft);text-decoration:none}
.menu-sep{height:1px;background:var(--line);margin:4px 6px}

/* ---------- 同步状态卡片 / 监控事件 ---------- */
.sync-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));
  gap:8px;margin:8px 0}
.sync-card{border:1px solid var(--line);border-radius:10px;background:#fcfdff;
  padding:9px 10px;min-width:0}
.sync-card-hd{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.sync-card-sum{font-size:12px;color:var(--text);margin-top:5px;word-break:break-word}
.sync-card .sync-high{font-size:11.5px;color:var(--muted);margin-top:3px}
.sync-watch{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 12px;align-items:center}
.event-new .title{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.event-list-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:12px 0 6px}
.event-list-head h3{margin:0}

/* ---------- 周期课表 ---------- */
.tt-card{padding:0}
.tt-summary{list-style:none;display:flex;align-items:flex-start;gap:10px;flex-wrap:wrap;
  cursor:pointer;padding:15px}
.tt-summary::-webkit-details-marker{display:none}
.tt-summary::before{content:"▸";color:var(--faint);font-size:12px;margin-top:5px;
  transition:transform .15s ease}
.tt-card[open] .tt-summary::before{transform:rotate(90deg)}
.tt-summary h2{font-size:15px}
.tt-summary .actions{margin-left:auto}
.tt-body{padding:0 15px 15px}
.tt-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;
  border-top:1px dashed var(--line);padding:8px 2px;font-size:13px}
.tt-row:first-child{border-top:0}
.tt-row.tt-now{background:var(--green-bg);border-radius:8px;box-shadow:inset 3px 0 0 var(--green);
  border-top-color:transparent}
.tt-row.tt-next{background:var(--blue-soft);border-radius:8px;box-shadow:inset 3px 0 0 var(--blue);
  border-top-color:transparent}
.tt-time{font-variant-numeric:tabular-nums;color:var(--muted);font-size:12px;white-space:nowrap}
.tt-title{font-weight:650}
.tt-loc{color:var(--muted);font-size:12px}
.tt-manage-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;
  border-top:1px dashed var(--line);padding:8px 2px}
.tt-manage-row:first-of-type{border-top:0}
.tt-manage-row .actions{margin-left:auto}
.tt-manage-row .tt-title{min-width:120px}

/* ---------- Calendar Sync 配置面板 ---------- */
.cal-status-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));
  gap:8px;margin:4px 0}
.cal-status-card{border:1px solid var(--line);border-radius:10px;padding:9px 10px;
  background:#fcfdff}
.cal-status-card b{display:block;font-size:12.5px;margin-bottom:4px}
.cal-section{border-top:1px dashed var(--line);padding:10px 0}
.cal-section:first-child{border-top:0}
.cal-section b{font-size:13px}
.cal-link-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0}
.cal-link{flex:1;min-width:200px;font-size:11.5px;background:var(--soft);
  border-radius:7px;padding:5px 8px;word-break:break-all}
.cal-form{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.cal-form section{border:1px solid var(--line);border-radius:12px;padding:12px;background:#fcfdff}
.cal-form h3{font-size:13px;margin-bottom:8px}
.cal-steps{margin:4px 0;padding-left:20px;font-size:12.5px;line-height:1.7}
@media(max-width:960px){.cal-form{grid-template-columns:1fr}}

.space-card .space-toggle{display:flex;align-items:flex-start;gap:8px;flex:1 1 240px;min-width:0;
  border:0;background:transparent;padding:0;text-align:left;font:inherit;color:inherit;cursor:pointer}
.space-card .space-toggle::before{content:"▸";color:var(--faint);font-size:12px;margin-top:5px;
  transition:transform .15s ease;flex:none;display:inline-block}
.space-card.is-open .space-toggle::before{transform:rotate(90deg)}
.space-details>summary.sr-only-summary,.acc-inner>summary.sr-only-summary{display:none}

/* ---------- 概览：KPI 胶囊 + 双栏驾驶舱 ---------- */
.hero-compact{align-items:flex-start}
.kpi-strip{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-left:auto;
  flex:1;justify-content:flex-end}
.kpi-pill{display:inline-flex;align-items:baseline;gap:7px;background:#fff;
  border:1px solid var(--line);border-radius:var(--radius-pill);padding:6px 13px;
  box-shadow:var(--shadow-1);min-height:36px}
.kpi-pill b{font-size:16px;letter-spacing:-.02em;font-variant-numeric:tabular-nums;color:var(--ink)}
.kpi-pill span{font-size:11.5px;color:var(--muted);white-space:nowrap}
.kpi-pill.red{background:var(--red-bg);border-color:var(--red-line)}
.kpi-pill.red b{color:var(--red)}
.kpi-pill.amber{background:var(--amber-bg);border-color:var(--amber-line)}
.kpi-pill.amber b{color:var(--amber)}
.kpi-pill.blue{background:var(--blue-soft);border-color:rgba(37,99,235,.22)}
.kpi-pill.blue b{color:var(--blue)}
.dash-grid{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);
  gap:14px;align-items:start;margin-bottom:14px}
.dash-col{display:flex;flex-direction:column;gap:14px;min-width:0}
.dash-col>.card{margin-bottom:0}
.dash-card .card-hd{margin-bottom:8px}
.dash-card .card-hd .sub{margin-top:0}
.today-ddl-list{max-height:372px;overflow:auto;padding-right:2px}
.ddl-line{display:flex;align-items:flex-start;gap:9px;padding:8px 0;
  border-top:1px dashed var(--line)}
.ddl-line:first-child{border-top:0}
.ddl-check{width:19px;height:19px;border-radius:6px;border:1.5px solid var(--line-2);
  background:#fff;cursor:pointer;flex:none;margin-top:2px;display:inline-flex;
  align-items:center;justify-content:center;color:transparent;font-size:12px;
  line-height:1;padding:0}
.ddl-check:hover{border-color:var(--blue);color:var(--blue)}
.ddl-reopen-badge{cursor:pointer;font:inherit;line-height:1.5;border-style:dashed;
  transition:border-color .15s,color .15s,background .15s}
.ddl-reopen-badge:hover{border-color:var(--blue);color:var(--blue);background:var(--blue-soft)}
.ddl-line .d-main{min-width:0;flex:1}
.ddl-line .d-title{font-weight:620;font-size:13px;word-break:break-word}
.ddl-line .d-meta{font-size:11.5px;color:var(--muted)}
.ddl-line .d-due{font-size:11.5px;font-weight:650;white-space:nowrap;
  font-variant-numeric:tabular-nums;color:var(--muted)}
.ddl-line.overdue .d-due{color:var(--red)}
.ddl-line.today .d-due{color:#c2410c}
.sprint-course{display:grid;grid-template-columns:minmax(76px,1.05fr) minmax(0,1.7fr);
  gap:8px;align-items:center;margin:7px 0;font-size:12px}
.sprint-course .sc-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  font-weight:600;min-width:0}
.sprint-bar{display:flex;height:10px;border-radius:999px;overflow:hidden;
  background:var(--soft-2)}
.sprint-bar i{display:block;height:100%}
.sprint-bar .r{background:#dc2626}.sprint-bar .y{background:#f59e0b}
.sprint-bar .g{background:#16a34a}.sprint-bar .u{background:#cbd5e1}
.sprint-count{grid-column:1 / -1;font-size:10.5px;color:var(--muted);margin-top:-3px}
.sprint-legend{display:flex;gap:10px;flex-wrap:wrap;font-size:11px;
  color:var(--muted);margin-top:6px}
.sprint-legend i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:4px}
.exam-item{padding:8px 0;border-top:1px dashed var(--line)}
.exam-item:first-child{border-top:0;padding-top:2px}
.exam-row1{display:flex;align-items:center;flex-wrap:wrap;gap:4px 7px;font-size:12.5px;line-height:1.45}
.exam-row1 .e-main{font-weight:650;min-width:0;max-width:100%;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
.exam-row1 .e-when{color:var(--ink);font-size:12px;font-variant-numeric:tabular-nums;
  white-space:nowrap}
.exam-row1 .e-meta{color:var(--muted);font-size:11.5px;white-space:nowrap}
.exam-row1 .e-badge{margin-left:auto;flex:none}
.exam-row2{display:flex;align-items:center;justify-content:space-between;
  flex-wrap:wrap;gap:4px 8px;margin-top:4px;padding-left:9px;font-size:11.5px;color:var(--muted)}
.exam-row2 .exam-review{min-width:0}
.exam-row2 .exam-links{display:flex;align-items:center;gap:4px;flex-wrap:wrap;margin-left:auto}
.exam-row2 .exam-links .btn{padding:1px 7px;font-size:11px;line-height:1.55}
.exam-row2 .exam-source{color:var(--faint,var(--muted));font-size:10.5px}
.hb-line{display:flex;align-items:baseline;gap:10px;padding:5px 0;font-size:12.5px;
  border-top:1px dashed var(--line)}
.hb-line:first-child{border-top:0}
.hb-line span{color:var(--muted);font-size:11.5px;min-width:64px;flex:none}
.hb-line b{font-weight:600;min-width:0;word-break:break-word}
.link-card{cursor:pointer;transition:border-color .15s,box-shadow .15s}
.link-card:hover{border-color:var(--blue);box-shadow:var(--shadow)}

/* ---------- 事务与监控：固定工具栏 + 双栏工作台 ---------- */
.affairs-topbar{position:sticky;top:52px;z-index:26;padding:9px 12px;
  background:var(--glass);backdrop-filter:saturate(180%) blur(14px);
  -webkit-backdrop-filter:saturate(180%) blur(14px)}
.affairs-topbar .card-hd{margin-bottom:0;align-items:center}
.view-switch button{display:inline-flex;align-items:center;gap:5px}
.affairs-workspace{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);
  gap:14px;align-items:start;margin-top:14px}
.affairs-workspace.calendar-mode{grid-template-columns:minmax(0,1fr)}
.affairs-main{min-width:0;display:flex;flex-direction:column;gap:14px}
.affairs-main>.card{margin-bottom:0}
.affairs-side{position:sticky;top:110px;display:flex;flex-direction:column;gap:12px;
  min-width:0;max-height:calc(100vh - 122px);overflow:auto;scrollbar-width:thin}
.affairs-side>.card{margin-bottom:0;flex:none}
.side-card{padding:12px 13px}
.side-card .card-hd{margin-bottom:7px}
.side-card h2{font-size:13.5px}
.side-event{display:flex;align-items:flex-start;gap:7px;padding:6px 0;
  border-top:1px dashed var(--line);font-size:12px}
.side-event:first-of-type{border-top:0}
.side-event .se-main{min-width:0;flex:1}
.side-event .se-title{font-weight:600;word-break:break-word;display:flex;gap:6px;
  flex-wrap:wrap;align-items:center}
.acc-card{padding:0;overflow:hidden}
.acc-head-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:11px 13px;min-height:46px}
.acc-head-toggle{display:flex;align-items:center;gap:8px;flex:1 1 180px;min-width:0;border:0;
  background:transparent;padding:0;text-align:left;font:inherit;color:inherit;cursor:pointer}
.acc-head-toggle::before{content:"▸";color:var(--faint);font-size:12px;transition:transform .15s ease;flex:none}
.acc-card.is-open .acc-head-toggle::before{transform:rotate(90deg)}
.acc-head-bar h2{font-size:13.5px}
.acc-head-bar .sub{font-size:11.5px}
.acc-head-bar .actions{margin-left:auto}
.acc-card>summary{list-style:none;display:flex;align-items:center;gap:8px;
  flex-wrap:wrap;cursor:pointer;padding:11px 13px;min-height:46px}
.acc-card>summary::-webkit-details-marker{display:none}
.acc-card>summary::before{content:"▸";color:var(--faint);font-size:12px;
  transition:transform .15s ease;flex:none}
.acc-card[open]>summary::before{transform:rotate(90deg)}
.acc-card>summary h2{font-size:13.5px}
.acc-card>summary .sub{font-size:11.5px}
.acc-card>summary .actions{margin-left:auto}
.acc-body{padding:0 13px 12px;border-top:1px dashed var(--line)}
.acc-body h3{font-size:12.5px;margin:10px 0 5px}
.ddl-filter-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:2px 0 10px}
.ddl-filter-bar select{max-width:210px}
.ddl-done-group{margin-top:10px}
.ddl-done-group>summary{list-style:none;cursor:pointer;display:flex;align-items:center;
  gap:6px;font-size:12.5px;color:var(--muted);padding:6px 2px;min-height:34px}
.ddl-done-group>summary::-webkit-details-marker{display:none}
.ddl-done-group>summary::before{content:"▸";color:var(--faint);font-size:11px;
  transition:transform .15s}
.ddl-done-group[open]>summary::before{transform:rotate(90deg)}
.ddl-empty-tip{padding:16px 4px}
.topbar-anchor{display:block;height:0}

/* ---------- 响应式 ---------- */
@media(max-width:1100px){.notes-layout{grid-template-columns:1fr}.notes-side{position:static}
  .notes-split{grid-template-columns:1fr}}
@media(max-width:960px){
  .parse-row{grid-template-columns:1fr}
  .semester-select{max-width:150px}
  .grid2{grid-template-columns:1fr}
  .stat-row{grid-template-columns:repeat(2,1fr);min-width:100%;margin-left:0}
  .dash-grid{grid-template-columns:1fr}
  .affairs-workspace{grid-template-columns:1fr}
  .affairs-side{position:static;max-height:none;overflow:visible}
  .affairs-topbar{position:static}
  .kpi-strip{justify-content:flex-start;margin-left:0}
}
@media(max-width:720px){
  .topbar{padding:7px 10px;gap:8px}
  .brand small{display:none}
  .brand b{font-size:14px}
  .logo{width:29px;height:29px;border-radius:9px;font-size:12px}
  .tab{padding:6px 10px;font-size:12.5px}
  .svc{display:none}
  main{padding:10px 10px 56px}
  .card{padding:12px;border-radius:12px}
  .space-hd{padding:12px 12px 9px}
  .space-hd .actions{margin-left:0;width:100%}
  .space-body{padding:0 12px 12px}
  .actions .btn{min-height:36px}
  .toolbar input[type=search]{flex:1 1 100%;min-width:0;width:100%}
  .toolbar select{flex:1 1 42%;min-width:0}
  .toolbar .seg{flex:1 1 100%;justify-content:center}
  .material .m-actions{width:100%;justify-content:flex-start}
  .lecture>summary .meta{display:none}
  .lecture .lec-title{flex:1 1 100%}
  .ddl-card .d-due{width:100%}
  .ddl-time-group{padding:8px 9px}
  .ddl-time-group .parse-field input{min-height:42px;font-size:16px}
  .stat b{font-size:17px}
  .pdf-frame{height:62vh}
  :root{--drawer-w:100vw}
  .drawer{border-left:0}
  .study-cta .btn{margin-left:0;width:100%}
}
@media(max-width:420px){
  .brand b{display:none}
  .hero h1{font-size:18px}
  .material{gap:6px}
}

/* ---------- 多端：手机单栏 / 平板双栏 ---------- */
.mobile-nav{display:none}
.tablet-workspace{display:none}
.layout-mobile .mobile-nav{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:45;
  background:rgba(255,255,255,.96);border-top:1px solid var(--line);
  padding:4px max(6px,env(safe-area-inset-left)) calc(4px + env(safe-area-inset-bottom));
  backdrop-filter:blur(12px)}
.layout-mobile .mobile-nav button{flex:1;border:0;background:transparent;color:var(--muted);
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;
  min-height:48px;font-size:11px;font-weight:600;border-radius:10px}
.layout-mobile .mobile-nav button.active{color:var(--blue);background:var(--blue-soft)}
.layout-mobile .mobile-nav button i{font-style:normal;font-size:17px;line-height:1}
.layout-mobile main{padding-bottom:88px}
.layout-mobile .btn,.layout-mobile .tab,.layout-mobile .top-actions .btn,
.layout-mobile .ddl-card>summary,.layout-mobile .lecture>summary,
.layout-mobile .space-hd>summary{min-height:44px}
.layout-mobile .pdf-frame{height:70vh}
.layout-mobile .top-actions{gap:4px}
.layout-mobile .top-actions .btn{padding:4px 8px}
.layout-mobile .hero h1{font-size:20px}
.layout-mobile .drawer{width:100vw}
.layout-mobile #chat-panel{width:100vw}
.layout-tablet main{display:none!important}
.layout-tablet #tabs{display:none!important}
.layout-tablet .tablet-workspace{display:block;max-width:1500px;margin:0 auto;padding:14px 18px 28px}
.tablet-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px}
.tablet-head h1{font-size:19px;margin:0;letter-spacing:-.02em}
.tablet-head .meta{flex:1;min-width:220px}
.tablet-grid{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,.85fr);
  gap:14px;height:calc(100dvh - 142px);min-height:420px}
.tablet-pane{min-width:0;min-height:0;display:flex;flex-direction:column;
  border:1px solid var(--line);border-radius:14px;background:#fff;overflow:hidden}
.tablet-pane-hd{display:flex;align-items:center;gap:8px;padding:8px 12px;
  border-bottom:1px solid var(--line);background:#fbfcff}
.tablet-pane-hd b{font-size:13px}
.tablet-pane-body{flex:1;min-height:0;overflow:auto;padding:10px 12px}
.tablet-pdf-frame{width:100%;flex:1;min-height:0;border:0;background:#f8fafc}
.tablet-list{display:flex;flex-direction:column;gap:4px;max-height:220px;overflow:auto;margin-bottom:8px}
.tablet-list button{text-align:left;border:1px solid var(--line);background:#fff;border-radius:9px;
  padding:8px 10px;min-height:44px;font-size:12.5px;color:var(--text);cursor:pointer}
.tablet-list button.active{border-color:var(--blue);background:var(--blue-soft)}
.tablet-list button small{display:block;color:var(--muted);font-size:11px;margin-top:2px}
.tablet-actions{display:flex;gap:6px;flex-wrap:wrap;padding:8px 12px;border-bottom:1px solid var(--line)}
.tablet-card{border:1px solid var(--line);border-radius:11px;padding:9px 10px;margin:7px 0;background:#fcfdff}
.tablet-card summary{list-style:none;cursor:pointer;min-height:44px;display:flex;flex-direction:column;
  justify-content:center;gap:3px}
.tablet-card summary::-webkit-details-marker{display:none}
.tablet-card b{font-size:13px}
.tablet-card .meta{font-size:11.5px}
.tablet-card .md{font-size:12.5px;margin-top:7px;border-top:1px dashed var(--line);padding-top:7px}
@media(max-width:900px){
  .tablet-grid{grid-template-columns:1fr;height:auto}
  .tablet-pane{min-height:360px}
}

/* ---------- 移动端 Mobile-First（< 768px） ---------- */
.mobile-only,.mobile-more-btn,.mobile-sheet,.mobile-sheet-mask,
.mobile-aside-head,.mobile-aside-mask{display:none}
@keyframes ffMobileIn{from{opacity:0;transform:translateY(7px)}to{opacity:1;transform:none}}
@media(max-width:768px){
  html,body{max-width:100%;overflow-x:clip}
  .topbar{padding:calc(6px + env(safe-area-inset-top)) 10px 6px;
    gap:6px;min-width:0;flex-wrap:nowrap}
  .topbar .tabs{display:none!important}
  .topbar .brand{flex:none;gap:0}
  .topbar .brand b,.topbar .brand small{display:none}
  .topbar .logo{width:30px;height:30px;border-radius:9px;font-size:12px}
  .top-actions{flex:1;min-width:0;justify-content:flex-end;gap:6px;overflow:hidden}
  .top-actions>*{display:none}
  .top-actions>#pairing-toggle{display:inline-flex;flex:none;height:44px;
    min-height:44px;padding:0 9px;font-size:12px;border-radius:11px;white-space:nowrap}
  .pairing-long{display:none}
  .pairing-short{display:inline}
  .top-actions>.semester-select{display:inline-block;flex:0 1 124px;max-width:124px;
    min-width:0;height:44px;font-size:12px;padding:0 28px 0 9px}
  .top-actions>#teaching-week{display:inline-flex;max-width:76px;
    overflow:hidden;text-overflow:ellipsis;font-size:10.5px;padding:2px 7px}
  .top-actions>.mobile-more-btn,.mobile-more-btn{display:inline-flex;width:44px;height:44px;
    min-width:44px;padding:0;font-size:20px;line-height:1;background:var(--soft);
    border-color:var(--line)}
  .mobile-nav{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:45;
    background:rgba(255,255,255,.96);border-top:1px solid var(--line);
    padding:4px max(6px,env(safe-area-inset-left)) calc(4px + env(safe-area-inset-bottom));
    backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px)}
  .mobile-nav button{flex:1;min-width:0;border:0;background:transparent;color:var(--muted);
    display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;
    min-height:52px;padding:4px 2px;font-size:10.5px;font-weight:600;border-radius:11px}
  .mobile-nav button i{font-style:normal;font-size:18px;line-height:1}
  .mobile-nav button.active{color:var(--blue);background:var(--blue-soft)}
  main{padding:10px 10px calc(86px + env(safe-area-inset-bottom));
    max-width:100%;min-width:0}
  .card{padding:13px;border-radius:14px;margin-bottom:11px}
  .dash-grid,.grid2,.affairs-workspace,.notes-layout,.notes-split,.form-grid,
  .setup-grid,.onboard-steps,.tablet-grid,.calendar-mode{
    grid-template-columns:minmax(0,1fr)!important}
  .kpi-strip{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
    gap:6px;width:100%;min-width:0;flex:0 0 auto;margin:0}
  .kpi-pill{min-width:0;justify-content:center;padding:8px 6px;
    white-space:normal;text-align:center;flex-wrap:wrap}
  .hero{padding:14px;flex-direction:column;align-items:stretch;gap:10px}
  .hero h1{font-size:19px;overflow-wrap:anywhere}
}
.layout-mobile{overscroll-behavior-y:none}
.layout-mobile .topbar{padding:calc(6px + env(safe-area-inset-top)) 10px 6px;
  gap:6px;min-width:0;flex-wrap:nowrap}
.layout-mobile .brand{flex:none;gap:0}
.layout-mobile .brand b,.layout-mobile .brand small{display:none}
.layout-mobile .logo{width:30px;height:30px;border-radius:9px;font-size:12px}
.layout-mobile .tabs{display:none}
.layout-mobile .top-actions{flex:1;min-width:0;justify-content:flex-end;gap:6px;overflow:hidden}
.layout-mobile .top-actions>*{display:none}
.layout-mobile .top-actions>#pairing-toggle{display:inline-flex;flex:none;height:44px;
  min-height:44px;padding:0 9px;font-size:12px;border-radius:11px;white-space:nowrap}
.layout-mobile .pairing-long{display:none}
.layout-mobile .pairing-short{display:inline}
.layout-mobile .top-actions>.semester-select{display:inline-block;flex:0 1 124px;max-width:124px;
  min-width:0;height:44px;font-size:12px;padding:0 28px 0 9px}
.layout-mobile .top-actions>#teaching-week{display:inline-flex;max-width:76px;
  overflow:hidden;text-overflow:ellipsis;font-size:10.5px;padding:2px 7px}
.layout-mobile .top-actions>.mobile-more-btn{display:inline-flex;width:44px;height:44px;
  min-width:44px;padding:0;font-size:20px;line-height:1;background:var(--soft);
  border-color:var(--line)}
.layout-mobile main{padding:10px 10px calc(86px + env(safe-area-inset-bottom));
  max-width:100%;min-width:0}
.layout-mobile .panel,.layout-mobile .card,.layout-mobile .dash-col,
.layout-mobile .affairs-main,.layout-mobile .notes-main{min-width:0;max-width:100%}
.layout-mobile .panel.active{animation:ffMobileIn .18s ease both}
.layout-mobile .card{padding:13px;border-radius:14px;margin-bottom:11px}
.layout-mobile .card-hd{gap:6px;align-items:flex-start}
.layout-mobile .card-hd .actions{margin-left:0;width:100%;justify-content:flex-start;
  flex-wrap:wrap;gap:6px}
.layout-mobile .hero{padding:14px;flex-direction:column;align-items:stretch;gap:10px}
.layout-mobile .hero h1{font-size:19px;overflow-wrap:anywhere}
.layout-mobile .hero .sub{font-size:12px}
.layout-mobile .kpi-strip{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
  gap:6px;width:100%;min-width:0;flex:0 0 auto;margin:0}
.layout-mobile .kpi-pill{min-width:0;justify-content:center;padding:8px 6px;
  white-space:normal;text-align:center;flex-wrap:wrap}
.layout-mobile .kpi-pill b{font-size:15px}
.layout-mobile .kpi-pill span{font-size:10.5px;white-space:normal}
.layout-mobile .grid2,.layout-mobile .dash-grid,.layout-mobile .affairs-workspace,
.layout-mobile .notes-layout,.layout-mobile .notes-split,.layout-mobile .form-grid,
.layout-mobile .setup-grid,.layout-mobile .onboard-steps,.layout-mobile .tablet-grid,
.layout-mobile .calendar-mode{grid-template-columns:minmax(0,1fr)!important}
.layout-mobile .dash-col,.layout-mobile .notes-layout,.layout-mobile .notes-split{gap:10px}
.layout-mobile .today-ddl-list{max-height:none;overflow:visible;padding-right:0}
.layout-mobile .tt-row{display:grid;grid-template-columns:auto minmax(0,1fr);gap:3px 10px;
  padding:10px 8px}
.layout-mobile .tt-time{grid-column:1;grid-row:1}
.layout-mobile .tt-title{grid-column:2;grid-row:1;overflow-wrap:anywhere}
.layout-mobile .tt-loc{grid-column:1/-1;grid-row:2}
.layout-mobile .ddl-line{display:grid;grid-template-columns:44px minmax(0,1fr);
  gap:2px 9px;padding:10px 2px;align-items:start}
.layout-mobile .ddl-check{grid-row:1/3;width:44px;height:44px;border-radius:12px;font-size:16px}
.layout-mobile .ddl-line .d-main{grid-column:2}
.layout-mobile .ddl-line .d-due{grid-column:2;grid-row:2;white-space:normal}
.layout-mobile .ddl-card>summary{padding:12px 10px;gap:5px 7px}
.layout-mobile .ddl-card .d-title{flex:1 1 calc(100% - 90px);font-size:14px;
  overflow-wrap:anywhere}
.layout-mobile .ddl-card .d-due{width:100%;grid-column:1/-1}
.layout-mobile .ddl-time-group{padding:9px 10px;border-radius:12px}
.layout-mobile .ddl-time-group .parse-row{grid-template-columns:minmax(0,1fr)!important}
.layout-mobile .ddl-time-group .parse-field input{min-height:44px;font-size:16px;
  width:100%;min-width:0;max-width:100%;box-sizing:border-box}
.layout-mobile .ddl-smart-fold>summary{min-height:44px}
.layout-mobile .ddl-card .d-body{padding:10px}
.layout-mobile .meta-grid{grid-template-columns:minmax(0,1fr)}
.layout-mobile .heat-row{grid-template-columns:minmax(0,1fr) repeat(4,34px);
  gap:4px;font-size:11.5px}
.layout-mobile .heat-cell{height:30px;min-width:0;font-size:11px}
.layout-mobile .heat-label{min-width:0}
.layout-mobile .item,.layout-mobile .nt-hit,.layout-mobile .nt-lecture{
  overflow-wrap:anywhere;padding-top:10px;padding-bottom:10px}
.layout-mobile .md table{display:block;width:100%;max-width:100%;overflow-x:auto}
.layout-mobile .md img,.layout-mobile .md iframe{max-width:100%;height:auto}
.layout-mobile .md pre{max-width:100%}
.layout-mobile .toolbar{gap:7px}
.layout-mobile .toolbar input[type=search]{flex:1 1 100%;min-width:0;width:100%}
.layout-mobile .toolbar select{flex:1 1 calc(50% - 4px);min-width:0}
.layout-mobile .sp-course-select,.layout-mobile #sp-exam-course,.layout-mobile #sp-ingest-course{
  flex:1 1 100%;min-width:0;width:100%}
.layout-mobile .d-meta a,.layout-mobile .ddl-card a,.layout-mobile .item a{
  display:inline-flex;align-items:center;min-height:36px;padding:4px 3px}
.layout-mobile .actions{width:100%;justify-content:flex-start}
.layout-mobile .actions .btn{flex:0 1 auto}
.layout-mobile .mobile-nav{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:45;
  background:rgba(255,255,255,.97);border-top:1px solid var(--line);
  padding:5px max(6px,env(safe-area-inset-left)) calc(5px + env(safe-area-inset-bottom));
  gap:2px;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);
  box-shadow:0 -4px 18px rgba(15,23,42,.07)}
.layout-mobile .mobile-nav button{flex:1;min-width:0;border:0;background:transparent;
  color:var(--muted);display:flex;flex-direction:column;align-items:center;
  justify-content:center;gap:2px;min-height:52px;padding:4px 2px;font-size:10.5px;
  font-weight:600;border-radius:11px;transition:background .16s,color .16s,transform .12s}
.layout-mobile .mobile-nav button i{font-style:normal;font-size:18px;line-height:1}
.layout-mobile .mobile-nav button.active{color:var(--blue);background:var(--blue-soft)}
.layout-mobile .mobile-nav button:active{transform:scale(.96)}
.layout-mobile button{min-height:44px!important}
.layout-mobile .btn,.layout-mobile .tab,.layout-mobile .seg button,
.layout-mobile .menu-item,.layout-mobile summary,.layout-mobile .pm-tab,
.layout-mobile .nt-course,.layout-mobile .nt-pin-btn{min-height:44px}
.layout-mobile .nt-star{width:44px;height:44px;min-width:44px;display:inline-flex;
  align-items:center;justify-content:center;padding:0;font-size:18px}
.layout-mobile .nt-comp-fs{min-height:44px;padding:8px 10px;font-size:12.5px}
.layout-mobile .btn{transition:background .15s,border-color .15s,color .15s}
.layout-mobile .btn.small{padding:8px 12px;font-size:13px;min-height:44px}
.layout-mobile input:not([type=checkbox]):not([type=radio]),
.layout-mobile select{height:44px;font-size:14px}
.layout-mobile input[type=checkbox]:not(.db-switch-input),
.layout-mobile input[type=radio]{appearance:none;-webkit-appearance:none;position:relative;
  width:44px;height:44px;min-height:44px;flex:none;margin:0;border:0;background:transparent;
  cursor:pointer}
.layout-mobile input[type=checkbox]:not(.db-switch-input)::before,
.layout-mobile input[type=radio]::before{content:"";position:absolute;left:11px;top:11px;
  width:22px;height:22px;border:1.5px solid var(--line-2);border-radius:6px;
  background:#fff;box-sizing:border-box}
.layout-mobile input[type=radio]::before{border-radius:50%}
.layout-mobile input[type=checkbox]:not(.db-switch-input):checked::before,
.layout-mobile input[type=radio]:checked::before{background:var(--blue);
  border-color:var(--blue)}
.layout-mobile input[type=checkbox]:not(.db-switch-input):checked::after{
  content:"✓";position:absolute;left:11px;top:11px;width:22px;height:22px;
  display:flex;align-items:center;justify-content:center;color:#fff;
  font-size:14px;font-weight:700;line-height:1}
.layout-mobile input[type=radio]:checked::after{content:"";position:absolute;
  left:19px;top:19px;width:6px;height:6px;border-radius:50%;background:#fff}
.layout-mobile input[type=checkbox]:focus-visible::before,
.layout-mobile input[type=radio]:focus-visible::before{
  box-shadow:0 0 0 3px var(--blue-ring)}
.layout-mobile input[type=checkbox]:disabled,
.layout-mobile input[type=radio]:disabled{opacity:.5;cursor:not-allowed}
.layout-mobile textarea{min-height:96px;height:auto;padding:10px 12px;font-size:14px}
.layout-mobile label.chk{min-height:44px}
.layout-mobile .seg{padding:3px}
.layout-mobile .seg button{font-size:12.5px;padding:7px 11px}
.layout-mobile .menu-list .menu-item{display:flex;align-items:center;padding:10px 12px}
.layout-mobile .plugin-row{flex-direction:column;gap:8px}
.layout-mobile .plugin-row .plugin-main,.layout-mobile .plugin-row .actions{
  width:100%;min-width:0}
.layout-mobile .mobile-only{display:inline-flex!important}
.layout-mobile .affairs-topbar{position:static;padding:10px}
.layout-mobile .affairs-topbar .actions{width:100%;margin-left:0}
.layout-mobile .affairs-topbar .view-switch{width:100%}
.layout-mobile .affairs-topbar .view-switch button{flex:1}
.layout-mobile #affairs-shortcuts,.layout-mobile #calendar-subscribe,
.layout-mobile #affairs-more{display:none}
.layout-mobile .affairs-side{display:flex;flex-direction:column;gap:10px;
  position:fixed;left:0;right:0;bottom:0;top:auto;z-index:48;
  max-height:86dvh;overflow:auto;background:var(--bg);
  border-radius:18px 18px 0 0;box-shadow:var(--shadow-lg);
  padding:0 12px calc(18px + env(safe-area-inset-bottom));
  transform:translateY(105%);transition:transform .22s ease;
  max-height:86dvh;-webkit-overflow-scrolling:touch}
.layout-mobile.aside-open .affairs-side{transform:none}
.layout-mobile .affairs-side .card{margin-bottom:0}
.layout-mobile .mobile-aside-head{display:flex;align-items:center;gap:8px;
  position:sticky;top:0;z-index:1;background:var(--bg);padding:10px 0 4px}
.layout-mobile .mobile-aside-head b{font-size:14px}
.layout-mobile .mobile-aside-mask{display:block;position:fixed;inset:0;z-index:47;
  background:rgba(15,23,42,.42);opacity:0;pointer-events:none;
  transition:opacity .2s}
.layout-mobile.aside-open .mobile-aside-mask{opacity:1;pointer-events:auto}
.layout-mobile .notes-side{position:static;padding:10px}
.layout-mobile #nt-courses{display:flex;gap:6px;overflow-x:auto;padding:2px 0 5px;
  scrollbar-width:none;-webkit-overflow-scrolling:touch}
.layout-mobile #nt-courses::-webkit-scrollbar{display:none}
.layout-mobile #nt-courses .nt-course{min-width:150px;max-width:190px;margin:0}
.layout-mobile .notes-split{position:relative}
.layout-mobile .notes-split .nt-listcard{position:fixed;left:0;right:0;bottom:0;
  z-index:48;max-height:78dvh;overflow:auto;margin:0;border-radius:18px 18px 0 0;
  box-shadow:var(--shadow-lg);padding-bottom:calc(16px + env(safe-area-inset-bottom));
  transform:translateY(105%);transition:transform .22s ease;-webkit-overflow-scrolling:touch}
.layout-mobile .notes-split:not(.list-collapsed) .nt-listcard{transform:none}
.layout-mobile .notes-split.list-collapsed .nt-listcard{display:none}
.layout-mobile .notes-reader{min-height:0}
.layout-mobile .nt-reader-body{height:calc(100dvh - 220px);min-height:360px}
.layout-mobile #nt-reader-actions{width:100%;margin-left:0}
.layout-mobile #nt-reader-actions a.btn,
.layout-mobile #nt-reader-actions .nt-page-jump{display:none}
.layout-mobile .nt-fs-bar{height:calc(44px + env(safe-area-inset-top));
  padding:env(safe-area-inset-top) 10px 0;gap:4px}
.layout-mobile .nt-fs-body{height:calc(100dvh - 44px - env(safe-area-inset-top))}
.layout-mobile .drawer-mask{z-index:46}
.layout-mobile .drawer{z-index:47;top:auto;left:0;right:0;bottom:0;width:100%;
  height:auto;max-height:min(88dvh,calc(100dvh - env(safe-area-inset-top) - 8px));
  border-left:0;border-top:1px solid var(--line);border-radius:18px 18px 0 0;
  transform:translateY(103%);transition:transform .22s ease;box-shadow:var(--shadow-lg)}
.layout-mobile .drawer::before{content:"";position:absolute;top:6px;left:50%;
  width:38px;height:4px;margin-left:-19px;border-radius:999px;background:var(--line-2)}
.layout-mobile .drawer.open{transform:none}
.layout-mobile .drawer>header{padding-top:16px}
.layout-mobile .drawer .drawer-body{padding-bottom:calc(22px + env(safe-area-inset-bottom))}
.layout-mobile .drawer.pdf-immersive,.layout-mobile .drawer:fullscreen{
  top:0;max-height:100dvh;height:100dvh;border-radius:0;border:0}
.layout-mobile .drawer:fullscreen>header{display:none}
.layout-mobile .drawer:fullscreen .drawer-body{height:100dvh;
  padding-top:8px;padding-bottom:calc(8px + env(safe-area-inset-bottom))}
.layout-mobile .drawer:fullscreen .pdf-frame{height:calc(100dvh - 76px)}
.layout-mobile .modal-mask{z-index:52}
.layout-mobile .modal{z-index:53;left:0;right:0;bottom:0;top:auto;width:100%;
  max-width:100%;max-height:88dvh;overflow:auto;border-radius:18px 18px 0 0;
  border-left:0;border-right:0;border-bottom:0;visibility:hidden;
  transform:translateY(103%);opacity:1;transition:transform .22s ease,visibility .22s}
.layout-mobile .modal.open{transform:none;opacity:1;visibility:visible}
.layout-mobile .modal>header{padding-top:16px}
.layout-mobile .modal .modal-body{padding-bottom:calc(22px + env(safe-area-inset-bottom))}
.layout-mobile #chat-panel{width:100vw;height:100dvh}
.layout-mobile #chat-panel>header{padding-top:calc(10px + env(safe-area-inset-top))}
.layout-mobile #chat-form{padding-bottom:calc(66px + env(safe-area-inset-bottom))}
.layout-mobile .pdf-frame{height:calc(100dvh - 205px);min-height:300px}
.layout-mobile .drawer.pdf-immersive .pdf-frame{height:calc(100dvh - 150px)}
.layout-mobile .pdf-mobile-tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap;
  margin-bottom:9px}
.layout-mobile .pdf-mobile-tools .btn{flex:none}
.layout-mobile .pdf-mobile-more{margin-left:auto}
.layout-mobile .pdf-mobile-more>summary{list-style:none;cursor:pointer;display:inline-flex;
  align-items:center;justify-content:center;min-height:44px;padding:0 12px;
  border:1px solid var(--line);border-radius:10px;background:var(--soft);
  font-size:12.5px;font-weight:600}
.layout-mobile .pdf-mobile-more>summary::-webkit-details-marker{display:none}
.layout-mobile .pdf-mobile-more-body{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.layout-mobile #toast{bottom:calc(76px + env(safe-area-inset-bottom))}
.layout-mobile .mobile-sheet{display:flex;flex-direction:column;position:fixed;
  left:0;right:0;bottom:0;z-index:56;max-height:86dvh;background:#fff;
  border-radius:18px 18px 0 0;box-shadow:var(--shadow-lg);visibility:hidden;
  transform:translateY(105%);transition:transform .22s ease,visibility .22s;
  padding-bottom:env(safe-area-inset-bottom)}
.layout-mobile .mobile-sheet.open{transform:none;visibility:visible}
.layout-mobile .mobile-sheet-hd{display:flex;align-items:center;gap:8px;
  padding:14px 14px 8px;border-bottom:1px solid var(--line)}
.layout-mobile .mobile-sheet-hd b{font-size:15px}
.layout-mobile .mobile-sheet-body{overflow:auto;padding:12px 14px 18px;
  -webkit-overflow-scrolling:touch}
.layout-mobile .mobile-sheet-mask{display:block;position:fixed;inset:0;z-index:55;
  background:rgba(15,23,42,.42);opacity:0;pointer-events:none;transition:opacity .2s}
.layout-mobile.sheet-open .mobile-sheet-mask{opacity:1;pointer-events:auto}
.layout-mobile.sheet-open,.layout-mobile.aside-open{overflow:hidden}
.layout-mobile.aside-open .mobile-nav,.layout-mobile.sheet-open .mobile-nav,
.layout-mobile.drawer-open .mobile-nav,.layout-mobile.modal-open .mobile-nav{display:none}
.mobile-sheet-section{font-size:11px;font-weight:700;letter-spacing:.08em;
  color:var(--muted);text-transform:uppercase;margin:4px 0 7px}
.mobile-sheet-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
  gap:7px;margin-bottom:14px}
.mobile-sheet-item{display:flex;align-items:center;gap:8px;min-height:48px;
  border:1px solid var(--line);border-radius:11px;background:#fff;color:var(--text);
  padding:8px 10px;font-size:13px;font-weight:600;text-align:left;cursor:pointer}
.mobile-sheet-item i{font-style:normal;font-size:17px;flex:none;color:var(--blue)}
.mobile-sheet-item.active{border-color:var(--blue);background:var(--blue-soft);
  color:var(--blue)}
.mobile-sheet-item>span{min-width:0;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.mobile-sheet-item .tab-unread{flex:none;margin-left:4px;min-width:17px;height:17px;
  padding:0 5px;border-radius:999px;background:var(--blue);color:#fff;font-size:10.5px;
  font-weight:700;line-height:17px;text-align:center}
@media(max-width:430px){
  .layout-mobile .topbar{gap:4px;padding-left:8px;padding-right:8px}
  .layout-mobile .top-actions{gap:4px}
  .layout-mobile .top-actions>#teaching-week{display:none}
  .layout-mobile .top-actions>.semester-select{max-width:118px;flex-basis:118px;
    padding:0 22px 0 7px;font-size:11.5px;letter-spacing:-.01em}
  .layout-mobile .top-actions>#pairing-toggle{padding:0 8px}
}
.summary-divider{height:1px;background:var(--line);margin:11px 0 9px}
.summary-sub-hd{display:flex;align-items:center;justify-content:space-between;gap:8px;
  margin-bottom:6px;font-size:12.5px}
.summary-sub-hd b{font-size:12.5px;color:var(--ink)}
.first-pass-guide{margin-top:10px;padding:10px 11px;border:1px solid var(--blue-ring);
  border-radius:12px;background:linear-gradient(180deg,#f8fbff,#f3f7ff)}
.first-pass-guide .fpg-title{font-weight:650;font-size:12.5px;color:var(--blue);
  display:flex;flex-wrap:wrap;align-items:baseline;gap:6px;margin-bottom:7px}
.first-pass-guide .fpg-list{display:flex;flex-direction:column;gap:5px}
.first-pass-guide .fpg-btn{justify-content:space-between;text-align:left;white-space:normal;
  width:100%;height:auto;min-height:34px;gap:8px;flex-wrap:wrap}
.first-pass-guide .fpg-btn .meta{font-weight:500;font-size:11.5px;color:var(--muted)}
.triage-bar{border-color:var(--amber-line);background:linear-gradient(135deg,#fffdf5,#fff)}
.triage-item{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:7px 0;
  border-top:1px dashed var(--line)}
.triage-item:first-child{border-top:0}
.triage-main{flex:1;min-width:180px}
.triage-main .title{font-weight:600;font-size:13px}
.triage-actions{display:flex;gap:5px;flex-wrap:wrap}
.import-drop{border:1.5px dashed var(--line-2);border-radius:12px;padding:13px 14px;
  display:flex;align-items:center;gap:10px;flex-wrap:wrap;background:#fbfcff;
  transition:border-color .15s,background .15s}
.import-drop.dragover{border-color:var(--blue);background:var(--blue-soft)}
.import-drop select{max-width:210px}
.import-drop-text{font-size:12.5px;color:var(--muted);display:inline-flex;
  align-items:center;gap:6px;flex-wrap:wrap}
#import-status{flex-basis:100%}
.space-tools{display:flex;gap:6px;flex-wrap:wrap}
@media(prefers-reduced-motion:reduce){
  .layout-mobile .panel.active{animation:none}
  .layout-mobile .drawer,.layout-mobile .modal,.layout-mobile .mobile-sheet,
  .layout-mobile .affairs-side,.layout-mobile .mobile-nav button{transition:none}
}
#sw-update-banner{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:62;
  display:none;align-items:center;gap:10px;background:#0f172a;color:#fff;border-radius:12px;
  padding:8px 12px;box-shadow:var(--shadow-lg);font-size:12.5px;max-width:min(440px,92vw)}
#sw-update-banner.show{display:flex}
#sw-update-banner .btn{min-height:28px;padding:3px 10px;font-size:12px}
.layout-mobile #sw-update-banner{bottom:calc(72px + env(safe-area-inset-bottom))}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <div class="logo">F</div>
    <div><b>FolioForge</b><small>个人事务与空间工作台</small></div>
  </div>
  <nav class="tabs" id="tabs">
    <button class="tab active" data-tab="today">概览</button>
    <button class="tab" data-tab="spaces" title="空间与资料">空间</button>
    <button class="tab" data-tab="affairs" title="事务与监控">事务</button>
    <div class="nav-more" id="nav-more">
      <button type="button" class="btn ghost small nav-more-btn" id="nav-more-btn"
        aria-haspopup="true" aria-expanded="false" aria-controls="nav-more-menu">更多 ▾</button>
      <div class="nav-more-menu" id="nav-more-menu" role="menu"></div>
    </div>
  </nav>
  <div class="top-actions">
    <select class="semester-select" id="semester-select" title="切换学期（历史学期只读）"></select>
    <span class="badge blue week-badge" id="teaching-week" style="display:none"></span>
    <button class="btn ghost small" id="semester-config" title="配置开学日期 / 活跃学期">学期</button>
    <button class="svc" id="service-status" title="点击查看系统健康监控"><i></i><span id="service-status-text">本地</span></button>
    <button class="btn primary small pairing-entry" id="pairing-toggle" type="button"
      style="display:none" aria-hidden="true"
      title="手机访问 / 配对码" aria-label="手机访问 / 配对码">
      <span class="pairing-ico" aria-hidden="true">▣</span>
      <span class="pairing-long">手机配对</span>
      <span class="pairing-short">配对</span>
    </button>
    <button class="btn ghost small" id="global-search">搜索</button>
    <button class="btn ghost small" id="plugin-center">插件中心</button>
    <button class="btn ghost small" id="settings-toggle">设置</button>
    <button class="btn ghost small" id="chat-toggle">助手</button>
    <button class="btn ghost small mobile-more-btn" id="mobile-more-toggle"
      aria-label="全部功能" aria-controls="mobile-sheet"
      aria-expanded="false">☰</button>
  </div>
</header>
<div class="readonly-banner" id="readonly-banner" style="display:none"></div>

<main>
  <section class="panel active" id="tab-today">
    <div id="onboarding-slot"></div>
    <div class="card hero hero-compact">
      <div>
        <h1>今日概览</h1>
        <p class="sub">先清逾期待办，再看今日课表、冲刺进度与后台动态。</p>
      </div>
      <div class="kpi-strip" id="overview-stats">
        <div class="kpi-pill"><b>—</b><span>待办 DDL</span></div>
      </div>
    </div>
    <div class="card triage-bar" id="triage-bar" style="display:none">
      <div class="card-hd"><h2>待确认收件箱</h2><span class="sub" id="triage-sub"></span></div>
      <div id="triage-items"></div>
    </div>
    <div class="dash-grid">
      <div class="dash-col" id="dash-left">
        <div class="card dash-card" id="today-timetable-card" style="display:none">
          <div class="card-hd">
            <div><h2>今日课表</h2><span class="sub" id="tt-today-sub"></span></div>
            <div class="actions" style="margin-left:auto">
              <button class="btn ghost small" id="open-week-calendar">查看完整周课表 →</button>
            </div>
          </div>
          <div id="today-timetable"></div>
        </div>
        <div class="card dash-card">
          <div class="card-hd">
            <div><h2>近期紧急 DDL</h2><span class="sub" id="today-ddl-sub"></span></div>
            <div class="actions" style="margin-left:auto">
              <button class="btn small" data-empty="ddl">添加待办</button>
              <button class="btn ghost small" id="view-all-ddls">查看全部待办 →</button>
            </div>
          </div>
          <div id="today-ddls" class="today-ddl-list"></div>
        </div>
      </div>
      <div class="dash-col" id="dash-right">
        <div class="card dash-card" id="study-summary-card" style="display:none">
          <div class="card-hd"><h2>考试倒计时与复习摘要</h2>
            <span class="sub" id="exam-summary-sub"></span></div>
          <div id="exam-list"></div>
          <div class="summary-divider"></div>
          <div class="summary-sub-hd"><b>复习摘要</b><span class="sub" id="sprint-sub"></span></div>
          <div id="sprint-bars"></div>
          <div id="first-pass-guide"></div>
          <div class="actions" style="margin-top:10px">
            <button class="btn primary" id="start-sprint">开始今日冲刺</button>
          </div>
        </div>
        <div class="card dash-card weakness-card" id="weakness-card">
          <div class="card-hd">
            <div><h2>考前速查 / 薄弱点</h2><span class="sub" id="weakness-sub"></span></div>
            <div class="actions" style="margin-left:auto">
              <button class="btn ghost small" type="button" id="weakness-toggle"
                aria-expanded="true" aria-controls="weakness-body">收起</button>
            </div>
          </div>
          <div id="weakness-body" class="weakness-body"></div>
        </div>
        <div class="card dash-card link-card" id="overview-health"
          title="点击进入事务与监控">
          <div class="card-hd"><h2>后台健康简报</h2>
            <span class="actions" style="margin-left:auto">
              <span class="meta">事务与监控 →</span></span></div>
          <div id="health-brief-body"></div>
        </div>
      </div>
    </div>
    <div class="grid2">
      <div class="card">
        <div class="card-hd"><h2>活跃空间</h2>
          <div class="actions" style="margin-left:auto">
            <button class="btn ghost small" data-empty="spaces">打开空间</button>
          </div></div>
        <div id="today-spaces"></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>监控提醒</h2><span class="sub">网页变动与公告事件</span></div>
        <div id="today-events"></div>
      </div>
    </div>
    <div class="grid2" id="plugin-widgets" style="display:none"></div>
  </section>

  <section class="panel" id="tab-plugin-guide"></section>

  <section class="panel" id="tab-spaces">
    <div class="card">
      <div class="card-hd">
        <div>
          <h2>空间与资料</h2>
          <p class="sub">生活、项目、工作与学习空间统一收纳；资料按类型 / 年份归档，PDF 与 Markdown 可内嵌预览。</p>
        </div>
        <div class="actions">
          <button class="btn primary" id="open-studio">Note Studio</button>
          <button class="btn small" data-empty="space">新建空间</button>
          <button class="btn small" data-empty="ddl">添加待办</button>
        </div>
      </div>
      <div class="toolbar">
        <input type="search" id="mat-search" placeholder="搜索资料文件名 / 年份">
        <select id="mat-category"><option value="">全部类型</option></select>
        <select id="mat-year"><option value="">全部年份</option></select>
        <select id="mat-status">
          <option value="">全部状态</option>
          <option value="todo">未做</option><option value="doing">在做</option>
          <option value="done">已完成</option>
        </select>
        <span class="spacer"></span>
        <div class="seg" id="fold-controls">
          <button type="button" data-fold="open">全部展开</button>
          <button type="button" data-fold="close" class="active">全部收起</button>
        </div>
      </div>
    </div>
    <div class="card import-hub" id="import-hub">
      <div class="card-hd">
        <div><h2>导入资料</h2>
          <span class="sub">拖拽 PDF / Markdown / TXT / 图片 / 音视频到下方区域，自动归档到所选空间</span></div>
        <div class="actions" style="margin-left:auto">
          <button class="btn small" id="bind-folder-open">绑定本地文件夹</button>
          <button class="btn small primary" id="upload-files-open">选择文件上传</button>
        </div>
      </div>
      <div class="import-drop" id="import-drop">
        <input type="file" id="import-file-input" multiple hidden
          accept=".pdf,.md,.markdown,.txt,.mp4,.webm,.mkv,.mov,.m4v,.mp3,.wav,.m4a,.ogg,.flac,.aac,.png,.jpg,.jpeg,.webp">
        <select id="import-space-select" title="目标空间"></select>
        <span class="import-drop-text">把文件拖到这里，或
          <button type="button" class="btn small" id="import-drop-browse">浏览文件</button></span>
        <div class="meta" id="import-status"></div>
      </div>
    </div>
    <div id="spaces-body"></div>
  </section>

  <section class="panel" id="tab-affairs">
    <div class="card affairs-topbar">
      <div class="card-hd">
        <div class="seg view-switch" id="affairs-view-switch">
          <button type="button" data-affairs-view="list" class="active">📋 列表视图</button>
          <button type="button" data-affairs-view="calendar">📅 日历视图</button>
        </div>
        <div class="actions" style="margin-left:auto">
          <span id="affairs-shortcuts"></span>
          <button class="btn ghost small mobile-only" id="affairs-aside-toggle"
            aria-controls="affairs-side" aria-expanded="false">监控 / 课表</button>
          <button class="btn ghost" id="calendar-subscribe">日历订阅</button>
          <div class="menu" id="affairs-more">
            <button class="btn ghost" id="affairs-more-toggle"
              aria-haspopup="true" aria-expanded="false">更多操作 ▾</button>
            <div class="menu-list" id="affairs-more-list" role="menu">
              <button class="menu-item" role="menuitem" id="smart-parse-menu">智能解析待办</button>
              <a class="menu-item" role="menuitem" href="/api/calendar.ics"
                download="calendar.ics">导出 .ics</a>
              <button class="menu-item" role="menuitem" id="watch-run">预览监控结果</button>
              <button class="menu-item" role="menuitem" id="notify-preview">预览待发通知</button>
              <button class="menu-item" role="menuitem" id="brief-build">生成今日简报</button>
            </div>
          </div>
          <button class="btn primary small" data-empty="ddl">+ 添加待办</button>
        </div>
      </div>
    </div>
    <div class="affairs-workspace" id="affairs-list-mode">
      <div class="affairs-main" id="affairs-body"></div>
      <aside class="affairs-side" id="affairs-side">
        <div class="mobile-aside-head">
          <b>监控 / 课表 / 简报</b><span class="spacer"></span>
          <button class="btn ghost small" id="affairs-aside-close">关闭</button>
        </div>
        <div class="card side-card" id="monitor-sync-card">
          <div class="card-hd"><h2>外部采集 / 同步摘要</h2>
            <div class="actions" style="margin-left:auto"><span id="monitor-read-slot"></span></div>
          </div>
          <div class="meta">汇总外部连接器与内置监控源的最近同步状态与通知事件。</div>
          <div class="sync-cards" id="monitor-sync-entries"></div>
          <div class="sync-watch" id="monitor-watch"></div>
          <div class="event-list-head"><h3>最新监控事件</h3>
            <span class="hint" id="monitor-events-count"></span></div>
          <div id="monitor-events"></div>
        </div>
        <div class="card acc-card" id="timetable-wrap">
          <div class="acc-head-bar">
            <button type="button" class="acc-head-toggle" id="timetable-toggle"
              aria-expanded="false" aria-controls="timetable-card">
              <span>
                <h2>周期课表</h2>
                <span class="sub" id="tt-acc-summary">按学期隔离的每周固定课程；展开后管理</span>
              </span>
            </button>
            <div class="actions">
              <button class="btn small primary" id="tt-add">新增课程</button>
              <button class="btn ghost small" id="tt-import">JSON / ICS 导入</button>
            </div>
          </div>
          <details class="acc-inner" id="timetable-card">
            <summary class="sr-only-summary">周期课表</summary>
            <div id="timetable-body" class="acc-body">
              <div class="empty">展开后加载…</div>
            </div>
          </details>
        </div>
        <details class="card acc-card" id="brief-card">
          <summary>
            <div>
              <h2>今日简报与监控规则</h2>
              <span class="sub" id="brief-acc-summary">折叠晨报正文、通知队列与监控规则</span>
            </div>
          </summary>
          <div id="brief-body" class="acc-body"></div>
        </details>
      </aside>
    </div>
    <div class="affairs-workspace calendar-mode" id="affairs-calendar-mode" style="display:none">
      <div id="calendar-mount"></div>
    </div>
  </section>
</main>

<section class="tablet-workspace" id="tablet-workspace" aria-label="平板阅读工作区">
  <div class="tablet-head">
    <h1>平板阅读</h1>
    <span class="meta" id="tablet-sub">左侧选择 PDF 合订本或讲义，右侧对照闪卡与知识砖。</span>
    <span class="spacer" style="flex:1"></span>
    <button class="btn ghost small" id="tablet-refresh">刷新</button>
    <a class="btn ghost small" href="?layout=desktop">电脑布局</a>
  </div>
  <div class="tablet-grid">
    <section class="tablet-pane" aria-label="PDF 阅读">
      <div class="tablet-pane-hd"><b>PDF 合订本 / 讲义</b>
        <span class="spacer" style="flex:1"></span>
        <span class="meta" id="tablet-source">未选择</span></div>
      <div class="tablet-actions" id="tablet-pdf-actions" style="display:none">
        <a class="btn small" id="tablet-pdf-open" target="_blank" rel="noreferrer">新窗口打开</a>
        <a class="btn small" id="tablet-pdf-download" download>下载</a>
      </div>
      <div class="tablet-pane-body" id="tablet-library" style="flex:none;max-height:34%">
        <div class="empty">正在读取合订本与讲义…</div>
      </div>
      <iframe class="tablet-pdf-frame" id="tablet-pdf" title="PDF 阅读"></iframe>
    </section>
    <section class="tablet-pane" aria-label="闪卡与知识砖">
      <div class="tablet-pane-hd"><b>闪卡与知识砖</b>
        <span class="spacer" style="flex:1"></span>
        <button class="btn ghost small" id="tablet-cards-refresh">刷新</button></div>
      <div class="tablet-pane-body" id="tablet-cards">
        <div class="empty">正在读取到期闪卡…</div>
      </div>
    </section>
  </div>
</section>

<nav class="mobile-nav" id="mobile-nav" aria-label="手机快捷导航">
  <button data-mobile-go="today"><i>⌂</i>今日概览</button>
  <button data-mobile-go="affairs"><i>☑</i>DDL</button>
  <button data-mobile-go="notes"><i>▤</i>合订本</button>
  <button data-mobile-go="recall"><i>↻</i>闪卡</button>
  <button data-mobile-go="chat"><i>✦</i>助手</button>
</nav>

<div class="mobile-sheet-mask" id="mobile-sheet-mask"></div>
<aside class="mobile-sheet" id="mobile-sheet" role="dialog" aria-modal="true"
  aria-labelledby="mobile-sheet-title">
  <header class="mobile-sheet-hd">
    <b id="mobile-sheet-title">全部功能</b><span class="spacer"></span>
    <button class="btn ghost small" id="mobile-sheet-close">关闭</button>
  </header>
  <div class="mobile-sheet-body" id="mobile-sheet-body"></div>
</aside>
<div class="mobile-aside-mask" id="affairs-aside-mask"></div>

<div class="drawer-mask" id="drawer-mask"></div>
<aside class="drawer" id="drawer">
  <header>
    <b id="drawer-title">预览</b><span class="spacer"></span>
    <button class="btn ghost small" id="drawer-close">关闭</button>
  </header>
  <div class="drawer-body" id="drawer-body"></div>
</aside>

<aside id="chat-panel">
  <header><b>AI 助手</b>
    <div class="seg chat-trace-seg" id="chat-trace-switch" aria-label="工具透视级别">
      <button type="button" data-trace-level="compact" class="active">简洁</button>
      <button type="button" data-trace-level="detail">详细</button>
      <button type="button" data-trace-level="full">完整</button>
    </div>
    <span class="spacer"></span>
    <button class="btn ghost small" id="chat-close">关闭</button></header>
  <div id="chat-tools"></div>
  <div id="chat-log"></div>
  <div id="chat-quick-actions"></div>
  <div id="chat-attachment-strip" class="chat-attachment-strip" hidden></div>
  <form id="chat-form">
    <input type="file" id="chat-attach-input" multiple hidden
      accept="image/*,.pdf,.doc,.docx,.txt,.md,.zip,.xlsx,.ppt,.pptx">
    <button class="btn ghost small chat-attach-btn" type="button"
      id="chat-attach-btn" title="添加图片/文件（支持拖拽与 Ctrl+V 粘贴截图）"
      aria-label="添加图片或文件">📎</button>
    <textarea id="chat-input" placeholder="直接聊天、问答或 /help；可点击 📎、拖拽文件或 Ctrl+V 粘贴图片"></textarea>
    <button class="btn primary" type="submit" id="chat-send-btn">发送</button>
  </form>
</aside>

<div id="toast"></div>
<div id="sw-update-banner" role="status" aria-live="polite">
  <span>发现新版本资源，刷新后生效</span>
  <button type="button" class="btn primary small" id="sw-update-reload">点击刷新</button>
  <button type="button" class="btn ghost small" id="sw-update-dismiss" style="color:#cbd5e1;background:transparent">稍后</button>
</div>
<div class="modal-mask" id="modal-mask" aria-hidden="true"></div>
<div class="modal" id="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title" aria-hidden="true">
  <header><b id="modal-title"></b><span class="spacer"></span>
    <button class="btn ghost small" id="modal-close">关闭</button></header>
  <div class="modal-body" id="modal-body"></div>
</div>

<script defer src="/assets/katex/katex.min.js?v=__FOLIO_ASSET_V__"></script>
<script defer src="/assets/katex/contrib/auto-render.min.js?v=__FOLIO_ASSET_V__"></script>
<script src="/assets/bridge-router.js?v=__FOLIO_ASSET_V__"></script>
<script>
const ASSET_VERSION = "__FOLIO_ASSET_V__";
const ASSET_PLACEHOLDER = "__FOLIO_" + "ASSET_V__";
function isDynamicAssetVersion(){
  return Boolean(ASSET_VERSION && ASSET_VERSION !== ASSET_PLACEHOLDER);
}
function pluginAssetVer(fallback){
  return isDynamicAssetVersion() ? ASSET_VERSION : (fallback || "0");
}
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const LAYOUT_PARAM = (()=>{
  try{
    const value = new URLSearchParams(location.search || "").get("layout") || "";
    return ["mobile", "tablet", "desktop"].includes(value) ? value : "";
  }catch(e){ return ""; }
})();
const MOBILE_MQ = window.matchMedia ? window.matchMedia("(max-width:768px)") : null;
const TABLET_MQ = window.matchMedia
  ? window.matchMedia("(pointer:coarse) and (min-width:769px) and (max-width:1366px)")
  : null;
function detectLayout(){
  if(LAYOUT_PARAM) return LAYOUT_PARAM;
  try{
    if(MOBILE_MQ && MOBILE_MQ.matches) return "mobile";
    if(TABLET_MQ && TABLET_MQ.matches) return "tablet";
  }catch(e){}
  return "desktop";
}
let CURRENT_LAYOUT = detectLayout();
let MOBILE_LAYOUT = CURRENT_LAYOUT === "mobile";
let TABLET_LAYOUT = CURRENT_LAYOUT === "tablet";
function applyLayoutClass(layout){
  document.body.classList.remove("layout-mobile", "layout-tablet", "layout-desktop");
  document.body.classList.add("layout-" + layout);
  CURRENT_LAYOUT = layout;
  MOBILE_LAYOUT = layout === "mobile";
  TABLET_LAYOUT = layout === "tablet";
}
applyLayoutClass(CURRENT_LAYOUT);
let CLIENT_ID = "";
function ensureClientId(){
  try{
    let value = localStorage.getItem("folioforge_client_id");
    if(!value){
      value = (window.crypto && crypto.randomUUID)
        ? crypto.randomUUID().replace(/-/g, "")
        : ("c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
      localStorage.setItem("folioforge_client_id", value);
    }
    return String(value).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64);
  }catch(err){ return ""; }
}
CLIENT_ID = CURRENT_LAYOUT === "desktop" ? "" : ensureClientId();
function updateResponsiveLayout(){
  const next = detectLayout();
  if(next !== CURRENT_LAYOUT){
    applyLayoutClass(next);
    CLIENT_ID = CURRENT_LAYOUT === "desktop" ? "" : ensureClientId();
    if(typeof closeMobilePanels === "function") closeMobilePanels();
    if(TABLET_LAYOUT && typeof loadTabletWorkspace === "function") loadTabletWorkspace();
  }
  scheduleNavOverflow();
}
function bindLayoutMedia(mq){
  if(!mq) return;
  const handler = ()=>updateResponsiveLayout();
  if(mq.addEventListener) mq.addEventListener("change", handler);
  else if(mq.addListener) mq.addListener(handler);
}
bindLayoutMedia(MOBILE_MQ);
bindLayoutMedia(TABLET_MQ);
window.addEventListener("resize", updateResponsiveLayout);
window.addEventListener("orientationchange", updateResponsiveLayout);
let NAV_OVERFLOW_TIMER = null;
function scheduleNavOverflow(){
  clearTimeout(NAV_OVERFLOW_TIMER);
  NAV_OVERFLOW_TIMER = setTimeout(refreshNavOverflow, 24);
}
function refreshNavOverflow(){
  const nav = $("#tabs");
  const more = $("#nav-more");
  const menu = $("#nav-more-menu");
  const moreBtn = $("#nav-more-btn");
  if(!nav || !more || !menu) return;
  const tabs = Array.from(nav.querySelectorAll(".tab"));
  tabs.forEach(tab=>tab.classList.remove("tab-overflow"));
  more.classList.remove("show", "open", "active");
  if(menu) menu.innerHTML = "";
  if(moreBtn) moreBtn.setAttribute("aria-expanded", "false");
  if(CURRENT_LAYOUT !== "desktop" || !tabs.length) return;
  const navStyle = window.getComputedStyle(nav);
  const gap = parseFloat(navStyle.columnGap || navStyle.gap || "4") || 4;
  const available = nav.clientWidth
    - (parseFloat(navStyle.paddingLeft) || 0)
    - (parseFloat(navStyle.paddingRight) || 0);
  if(available <= 0) return;
  const widths = tabs.map(tab=>tab.getBoundingClientRect().width || tab.offsetWidth || 0);
  const total = widths.reduce((sum, width, idx)=>sum + width + (idx ? gap : 0), 0);
  if(total <= available + 1) return;
  more.classList.add("show");
  const moreWidth = (moreBtn && moreBtn.getBoundingClientRect().width) || 88;
  const budget = Math.max(0, available - moreWidth - gap);
  const visible = [];
  let used = 0;
  tabs.forEach((tab, idx)=>{
    const next = used + (visible.length ? gap : 0) + widths[idx];
    if(idx === 0 || next <= budget + 1){
      used = next;
      visible.push(tab);
    }else{
      tab.classList.add("tab-overflow");
    }
  });
  const hidden = tabs.filter(tab=>tab.classList.contains("tab-overflow"));
  if(!hidden.length){ more.classList.remove("show"); return; }
  menu.innerHTML = hidden.map(tab=>{
    const clone = tab.cloneNode(true);
    clone.classList.remove("tab-overflow", "active");
    return `<button type="button" class="nav-more-item ${tab.classList.contains("active")?"active":""}"
      role="menuitem" data-nav-more-tab="${esc(tab.dataset.tab || "")}">${clone.innerHTML}</button>`;
  }).join("");
  menu.querySelectorAll("[data-nav-more-tab]").forEach(btn=>{
    btn.onclick = ()=>{
      more.classList.remove("open");
      if(moreBtn) moreBtn.setAttribute("aria-expanded", "false");
      switchTab(btn.dataset.navMoreTab);
    };
  });
  more.classList.toggle("active", hidden.some(tab=>tab.classList.contains("active")));
}
const navMoreEl = $("#nav-more");
const navMoreBtn = $("#nav-more-btn");
if(navMoreBtn) navMoreBtn.onclick = event=>{
  event.stopPropagation();
  if(!navMoreEl) return;
  const open = !navMoreEl.classList.contains("open");
  navMoreEl.classList.toggle("open", open);
  navMoreBtn.setAttribute("aria-expanded", open ? "true" : "false");
};
document.addEventListener("click", event=>{
  if(!navMoreEl || event.target.closest("#nav-more")) return;
  navMoreEl.classList.remove("open");
  if(navMoreBtn) navMoreBtn.setAttribute("aria-expanded", "false");
});
document.addEventListener("keydown", event=>{
  if(event.key === "Escape" && navMoreEl && navMoreEl.classList.contains("open")){
    navMoreEl.classList.remove("open");
    if(navMoreBtn) navMoreBtn.setAttribute("aria-expanded", "false");
  }
});
const TOPBAR_EL = document.querySelector(".topbar");
if(window.ResizeObserver && TOPBAR_EL){
  new ResizeObserver(()=>updateResponsiveLayout()).observe(TOPBAR_EL);
}
let LOCAL_CLIENT = true;
function chatSessionQuery(){
  return CLIENT_ID ? ("?client_id=" + encodeURIComponent(CLIENT_ID)) : "";
}

const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const STATUS_CLS = s => s || "unrated";
const fmtStatus = s => ({"red":"红","yellow":"黄","green":"绿","":"未评"}[s] || "未评");
const KIND_BADGE = {definition:["blue","定义"],theorem:["violet","定理"],
  method:["teal","方法"],example:["amber","例题"],pitfall:["red","易错"],
  code:["slate","代码"],note:["slate","笔记"],analysis:["green","分析"]};
const LECTURE_BADGE = {note:["slate","笔记"],lecture:["blue","讲义"],
  exercise:["amber","习题"],recitation:["amber","习题课"],
  summary:["green","摘要"],record:["violet","真题"],exam:["violet","真题"]};
const CAT_BADGE = {"真题":["red","真题"],"讲义":["blue","讲义"],
  "复习资料":["green","复习资料"],"导入笔记":["violet","导入笔记"],"其他":["slate","其他"]};
const SPACE_CAT_BADGE = {life:["teal","生活"],project:["violet","项目"],
  work:["amber","工作"],study:["blue","学习"],"":["slate","通用"]};
const REPEAT_LABELS = {daily:"每天",weekly:"每周",monthly:"每月"};
let SPACES = [];
let MAT = {spaces: [], status_labels: {}};
let LAST_OVERVIEW = null;
let LAST_AFFAIRS = null;
let FILTER = {q:"",category:"",year:"",status:""};
let ALL_OPEN = false;
let ONBOARDING_BUSY = false;
let ONBOARDING_ACTIVE = false;
let PLUGIN_META = {plugins: [], nav_tabs: [], studio: {}, widgets: []};
let SEMESTER = {active: "", current: "", list: []};
let HEALTH = null;
let HEALTH_STATE = "loading";
let AI_STATUS = {llm_enabled: false, llm_mode: "", assistant_tools: []};
let DDL_SUBMIT_ENABLED = false;
let PARSE_TIMER = null;
let AFFAIRS_VIEW = "list";
let AFFAIRS_FILTER = {status: "pending", course: "", kind: ""};
let SELECTED_DDL_ID = null;
let AFFAIRS_DATA = null;
let CALENDAR_RENDERERS = {};
let CALENDAR_SCRIPT = null;
let CALENDAR_MOUNT_OPTIONS = null;
const TAB_RENDERERS = {};
const TAB_SCRIPTS = {};
const BASE_TABS = {today: ()=>loadToday(), spaces: ()=>loadSpaces(), affairs: ()=>loadAffairs()};
const READ_ONLY = ()=>Boolean(SEMESTER.current && SEMESTER.active &&
  SEMESTER.current !== SEMESTER.active);

function toast(text, options){
  const t = $("#toast");
  if(!t) return;
  options = options || {};
  const duration = Math.max(800, Number(options.duration || 2200));
  t.innerHTML = "";
  const label = document.createElement("span");
  label.textContent = String(text == null ? "" : text);
  t.appendChild(label);
  if(options.actionLabel && typeof options.onAction === "function"){
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-action";
    btn.textContent = String(options.actionLabel);
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      clearTimeout(t._timer);
      t.classList.remove("show");
      try{ await options.onAction(); }
      catch(err){ toast(err.message); }
    };
    t.appendChild(btn);
  }
  t.classList.add("show");
  clearTimeout(t._timer);
  t._timer = setTimeout(()=>t.classList.remove("show"), duration);
}
function renderMath(node){ if(window.renderMathInElement){ try{
  renderMathInElement(node,{delimiters:[
    {left:"$$",right:"$$",display:true},{left:"$",right:"$",display:false},
    {left:"\\(",right:"\\)",display:false},{left:"\\[",right:"\\]",display:true}
  ],throwOnError:false});}catch(e){} } }
function semesterized(path){
  if(!path.startsWith("/api/")) return path;
  if(path.includes("semester=")) return path;
  if(/^\/api\/(semesters|search|health|plugins|v1\/plugins|v1\/setup)/.test(path)) return path;
  if(!SEMESTER.current) return path;
  return path + (path.includes("?") ? "&" : "?") + "semester=" +
    encodeURIComponent(SEMESTER.current);
}
var BRIDGE = null;
let LOCAL_AUTH_PROMISE = (window.__FOLIO_AUTH_READY__ && typeof window.__FOLIO_AUTH_READY__.then === "function")
  ? window.__FOLIO_AUTH_READY__ : Promise.resolve(null);
let LOCAL_AUTH_APPLIED = false;
let LAST_BOOTSTRAP_TOKEN = "";
function applyBootstrapToken(token){
  const fresh = String(token || "").trim();
  if(!fresh) return;
  try{ localStorage.setItem("folioforge_token", fresh); }catch(err){}
  if(LAST_BOOTSTRAP_TOKEN === fresh) return;
  LAST_BOOTSTRAP_TOKEN = fresh;
  if(BRIDGE && typeof BRIDGE.setToken === "function"){
    try{ BRIDGE.setToken(fresh); }catch(err){}
  }
}
async function waitLocalAuth(){
  let token = null;
  try{ token = await LOCAL_AUTH_PROMISE; }catch(err){ token = null; }
  if(token && !LOCAL_AUTH_APPLIED){
    LOCAL_AUTH_APPLIED = true;
    applyBootstrapToken(token);
  }
  return token;
}
async function bridgeFetch(path, options){
  await waitLocalAuth();
  const target = semesterized(path);
  if(deviceBridgeEnabled() && BRIDGE && typeof BRIDGE.bridgeFetch === "function"){
    return BRIDGE.bridgeFetch(target, options || {});
  }
  return fetch(target, options);
}
async function localBootstrapToken(){
  try{
    const res = await fetch("/api/auth/local_bootstrap", {
      method: "GET", credentials: "same-origin", cache: "no-store"
    });
    if(!res || !res.ok) return "";
    const data = await res.json();
    const token = String((data && data.token) || "").trim();
    if(token){
      applyBootstrapToken(token);
      window.__FOLIO_BOOTSTRAP_TOKEN__ = token;
    }
    return token;
  }catch(err){ return ""; }
}
async function api(path, options){
  options = options || {};
  const method = String(options.method || "GET").toUpperCase();
  if(READ_ONLY() && method === "POST" &&
     !/^\/api\/(v1\/affairs\/parse|llm\/|device_bridge\/|device-bridge\/)/.test(path)){
    throw new Error("历史学期为只读视图：请先从顶栏切回当前活跃学期再写入。");
  }
  const headers = Object.assign({"Content-Type":"application/json"},
    options.headers || {});
  const requestOptions = Object.assign({}, options, {headers});
  let res;
  try{
    res = await bridgeFetch(path, requestOptions);
  }catch(err){
    const canQueue = options.offlineQueue === true ||
      (BRIDGE && BRIDGE.outboxEligible && BRIDGE.outboxEligible(path, method));
    if(err && err.offline && canQueue && BRIDGE && BRIDGE.enqueueOutbox){
      try{
        await BRIDGE.enqueueOutbox({
          method, path: semesterized(path),
          body: options.body == null ? "" : String(options.body),
          headers, label: path
        });
        toast("已离线暂存，联网后自动回放");
        return {ok: true, queued: true, offline: true};
      }catch(queueErr){ /* IndexedDB 不可用时继续抛出原始离线错误 */ }
    }
    throw err;
  }
  let data; try{ data = await res.json(); }catch(e){
    const parseError = new Error(res.status === 401
      ? "需要 Web Token（?token= 或 Authorization: Bearer）" : "响应不是 JSON");
    parseError.status = res.status;
    throw parseError;
  }
  if(!res.ok || data.ok === false){
    const err = data.error;
    const error = new Error(typeof err === "string" ? err
      : (err && err.message) || "请求失败");
    error.status = res.status;
    error.code = (err && typeof err === "object" && err.code) || "";
    error.payload = data;
    throw error;
  }
  return data;
}
async function action(name,args){
  return api("/api/action",{method:"POST",body:JSON.stringify({action:name,args:args||{}})});
}
function fmtSize(bytes){const n=Number(bytes||0); if(!n) return "";
  if(n<1024) return n+" B"; if(n<1048576) return (n/1024).toFixed(1)+" KB";
  return (n/1048576).toFixed(1)+" MB";}
function badge(cls,text){return `<span class="badge ${cls}">${esc(text)}</span>`;}
function spaceCategoryBadge(space){
  const item = SPACE_CAT_BADGE[space.category] || ["slate", space.category_label || "通用"];
  return badge(item[0], space.category_label || item[1]);
}

/* ---------- 通用：时间戳 / 下拉菜单 / 插件设置 ---------- */
function pad2(n){ return String(n).padStart(2,"0"); }
function fmtWhen(value){
  const text = String(value == null ? "" : value).trim();
  if(!text) return "";
  const m = text.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  if(m) return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
  return text;
}
function ddlMomentParts(value){
  const text = String(value == null ? "" : value).trim();
  const m = text.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/);
  if(!m) return null;
  return {
    date: `${m[1]}-${m[2]}-${m[3]}`,
    shortDate: `${m[2]}-${m[3]}`,
    time: m[4] ? `${m[4]}:${m[5]}` : "",
  };
}
function fmtDdlWindow(item){
  const dueText = String((item && item.due) || "").trim();
  const startText = String((item && item.start_at) || "").trim();
  if(!startText) return fmtWhen(dueText);
  const start = ddlMomentParts(startText);
  const end = ddlMomentParts(dueText);
  if(!start || !end) return `开始 ${fmtWhen(startText)} ~ 结束 ${fmtWhen(dueText)}`;
  const startTime = start.time || "00:00";
  const endTime = end.time || "23:59";
  if(start.date === end.date){
    if(start.time || end.time) return `${start.shortDate} ${startTime}–${endTime}`;
    return start.shortDate;
  }
  if(start.time || end.time) return `${start.shortDate} ${startTime}–${end.shortDate} ${endTime}`;
  return `${start.shortDate}–${end.shortDate}`;
}
const DDL_KIND_LABELS = {
  event: "考试 / 日程（event）", exam: "考试（exam）", exam_scope: "考试范围（exam_scope）",
  homework: "作业（homework）", quiz: "测验（quiz）", notice: "通知（notice）",
};
function ddlKindLabel(kind){
  const key = String(kind || "").trim();
  return DDL_KIND_LABELS[key.toLowerCase()] || key;
}
const DDL_PRECISION_LABELS = {
  exact: "exact（精确）", date_only: "date_only（仅日期）",
  period: "period（时段）", fallback: "fallback（兜底时间，非精确）",
};
function ddlPrecisionLabel(precision){
  const key = String(precision || "").trim().toLowerCase();
  return DDL_PRECISION_LABELS[key] || String(precision || "");
}
function ddlPrecisionHint(item){
  const key = String((item && item.time_precision) || "").trim().toLowerCase();
  if(key === "exact") return "";
  const due = String((item && item.due) || "").trim();
  const start = String((item && item.start_at) || "").trim();
  if(key === "period") return "结束待定";
  if(key === "date_only" || key === "fallback") return "时间待定";
  if(!key){
    if(/:/.test(due) && !start) return "结束待定";
    return "时间待定";
  }
  return "时间待定";
}
function ddlKindIsEvent(item){
  const kind = String((item && item.kind) || "").trim().toLowerCase();
  return kind === "event" || kind === "exam" || kind === "活动";
}
const DDL_EXAM_MARKERS = ["考试", "期末", "期中", "补考", "缓考", "机试", "机考", "笔试", "考核"];
function ddlIsExam(item){
  if(!item) return false;
  if(item.is_exam) return true;
  if(!ddlKindIsEvent(item)) return false;
  const text = [item.title, item.note, item.summary, item.source_label, item.category]
    .map(v=>String(v || "")).join(" ");
  return DDL_EXAM_MARKERS.some(marker => text.includes(marker)) || /exam/i.test(text);
}
function normCourseName(value){
  let text = String(value || "");
  try{ text = text.normalize("NFKC"); }catch(e){}
  return text.replace(/\s+/g, "")
    .replace(/[()（）\[\]【】\-_/·.,，。:：]+/g, "").toLowerCase();
}
function ddlMatchesAffairsFilter(item){
  const filter = AFFAIRS_FILTER || {};
  if(filter.course && normCourseName(item.course) !== normCourseName(filter.course)) return false;
  const kind = String(filter.kind || "").trim().toLowerCase();
  if(kind === "task") return !ddlKindIsEvent(item);
  if(kind === "event") return ddlKindIsEvent(item);
  if(kind === "exam") return ddlIsExam(item);
  if(kind === "unconfirmed"){
    if(String(item.kind || "").trim().toLowerCase() === "notice") return false;
    const prec = String(item.time_precision || "").trim().toLowerCase();
    return item.due_confirmed === false || !String(item.due || "").trim() ||
      prec === "fallback" || prec === "unscheduled" || prec === "tbd";
  }
  return true;
}
function joinDdlMoment(dateText, timeText){
  const date = String(dateText || "").trim();
  const time = String(timeText || "").trim();
  if(!date) return "";
  return time ? date + " " + time : date;
}
function fillDdlMoment(value, dateSel, timeSel){
  const parts = ddlMomentParts(value) || {date:"", time:""};
  const dateEl = typeof dateSel === "string" ? $(dateSel) : dateSel;
  const timeEl = typeof timeSel === "string" ? $(timeSel) : timeSel;
  if(dateEl) dateEl.value = parts.date || "";
  if(timeEl) timeEl.value = parts.time || "";
}
function whenHtml(value, cls){
  const full = String(value == null ? "" : value).trim();
  return `<span class="${cls||"meta"}" title="${esc(full)}">${esc(fmtWhen(full))}</span>`;
}
function closeAffairsMenu(){
  const menu = $("#affairs-more");
  if(!menu) return;
  menu.classList.remove("open");
  const toggle = $("#affairs-more-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "false");
}
if($("#affairs-more-toggle")){
  $("#affairs-more-toggle").onclick = event=>{
    event.stopPropagation();
    const menu = $("#affairs-more");
    const open = menu.classList.toggle("open");
    $("#affairs-more-toggle").setAttribute("aria-expanded", open ? "true" : "false");
  };
  $$("#affairs-more-list .menu-item").forEach(el=>{
    el.addEventListener("click", closeAffairsMenu);
  });
  document.addEventListener("click", event=>{
    if(!event.target.closest("#affairs-more")) closeAffairsMenu();
  });
}

const SETTINGS_RENDERERS = {};
const SETTINGS_SCRIPTS = {};
function registerSettings(pluginId, render){ SETTINGS_RENDERERS[pluginId] = render; }
async function openPluginSettings(pluginId){
  const plugin = (PLUGIN_META.plugins || []).find(item=>item.id === pluginId);
  const settings = plugin && plugin.settings;
  if(!plugin || !settings || !settings.render){
    toast("该插件没有配置面板；请先启用插件。");
    return;
  }
  try{
    if(!SETTINGS_SCRIPTS[pluginId]){
      const ver = pluginAssetVer(plugin.version);
      SETTINGS_SCRIPTS[pluginId] = loadScript(
        "/plugin-assets/" + pluginId + "/" + settings.render
        + "?v=" + encodeURIComponent(ver));
    }
    await SETTINGS_SCRIPTS[pluginId];
    const render = SETTINGS_RENDERERS[pluginId];
    if(!render){ toast("配置面板没有注册渲染函数"); return; }
    await render(plugin);
  }catch(err){ toast("打开配置失败：" + err.message); }
}
function renderAffairsShortcuts(){
  const box = $("#affairs-shortcuts");
  if(!box) return;
  const rows = [];
  (PLUGIN_META.plugins || []).forEach(plugin=>{
    if(!plugin.enabled) return;
    /* calendar_sync 使用工具栏固定的「日历订阅」入口，避免重复按钮。 */
    if(plugin.id === "calendar_sync") return;
    (plugin.shortcuts || []).forEach(shortcut=>{
      if((shortcut.surface || "affairs") !== "affairs") return;
      rows.push({plugin, shortcut});
    });
  });
  box.innerHTML = rows.map(row=>`<button class="btn ghost small"
    data-plugin-settings="${esc(row.plugin.id)}">${esc(row.shortcut.label || "插件配置")}</button>`).join("");
  box.querySelectorAll("[data-plugin-settings]").forEach(btn=>{
    btn.onclick = ()=>openPluginSettings(btn.dataset.pluginSettings);
  });
}

/* ---------- 学期切换 / 教学周 ---------- */
function currentSemesterEntry(){
  return (SEMESTER.list||[]).find(item=>item.id === SEMESTER.current) || null;
}
function applySemesterChrome(){
  const select = $("#semester-select");
  select.innerHTML = (SEMESTER.list||[]).map(item=>`
    <option value="${esc(item.id)}" ${item.id===SEMESTER.current?"selected":""}>
      ${esc(item.display_name||item.id)}${item.active?"（活跃）":""}</option>`).join("");
  const entry = currentSemesterEntry();
  const week = entry ? entry.teaching_week : null;
  const badgeEl = $("#teaching-week");
  if(entry && week !== null && week !== undefined){
    badgeEl.style.display = "";
    badgeEl.textContent = week > 0 ? `第 ${week} 教学周` : "未开学";
  }else{
    badgeEl.style.display = "none";
  }
  const banner = $("#readonly-banner");
  if(READ_ONLY()){
    banner.style.display = "";
    banner.innerHTML = `历史学期「${esc(entry?entry.display_name:SEMESTER.current)}」为只读视图：冲刺、DDL、热力图、模考等仅展示该学期数据；切回活跃学期后才可写入。`;
  }else{
    banner.style.display = "none";
    banner.innerHTML = "";
  }
}
async function loadSemesters(){
  const data = await api("/api/semesters");
  SEMESTER.active = data.active || "";
  SEMESTER.list = data.semesters || [];
  if(!SEMESTER.current || !SEMESTER.list.some(item=>item.id===SEMESTER.current)){
    SEMESTER.current = SEMESTER.active;
  }
  applySemesterChrome();
  return data;
}
async function switchSemester(semesterId){
  SEMESTER.current = semesterId;
  applySemesterChrome();
  const activeTab = document.querySelector("#tabs .tab.active");
  const name = activeTab ? activeTab.dataset.tab : "today";
  switchTab(name);
  toast(READ_ONLY() ? "已切换到历史学期（只读）" : "已切换到活跃学期");
}
$("#semester-select").onchange = event=>switchSemester(event.target.value);

function openSemesterConfig(){
  const entry = currentSemesterEntry() || {};
  showModal("学期设置", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <h3>当前学期：${esc(entry.display_name || SEMESTER.current)}</h3>
        <div class="field"><label>显示名称</label>
          <input id="sem-name" value="${esc(entry.display_name||"")}"></div>
        <div class="field"><label>开学日期（可选，用于教学周徽标）</label>
          <input id="sem-start" placeholder="YYYY-MM-DD" value="${esc(entry.start_date||"")}"></div>
        <div class="actions">
          <button class="btn primary" id="sem-save">保存</button>
          ${entry.active?"":`<button class="btn" id="sem-activate">设为活跃学期</button>`}
        </div>
      </section>
      <section>
        <h3>新建学期</h3>
        <div class="field"><label>学期标识</label>
          <input id="new-sem-id" placeholder="例如 2026-2027-spring"></div>
        <div class="field"><label>显示名称</label>
          <input id="new-sem-name" placeholder="例如 2026-2027 春季学期"></div>
        <div class="field"><label>开学日期（可选）</label>
          <input id="new-sem-start" placeholder="YYYY-MM-DD"></div>
        <div class="actions"><button class="btn" id="sem-create">创建学期</button></div>
      </section>
    </div>
    <p class="meta" style="margin-top:8px">历史学期只读；课程的物理目录按 <code>courses/&lt;semester&gt;/&lt;course&gt;/</code> 隔离，旧路径可兼容读取。</p>`);
  const save = $("#sem-save");
  if(save) save.onclick = async ()=>{
    try{
      await api("/api/semesters/update",{method:"POST",body:JSON.stringify({
        id: SEMESTER.current, display_name: $("#sem-name").value.trim(),
        start_date: $("#sem-start").value.trim()})});
      closeModal(); await loadSemesters(); toast("学期设置已保存");
    }catch(err){ toast(err.message); }
  };
  const activate = $("#sem-activate");
  if(activate) activate.onclick = async ()=>{
    try{
      await api("/api/semesters/active",{method:"POST",
        body:JSON.stringify({id:SEMESTER.current})});
      closeModal(); await loadSemesters(); switchSemester(SEMESTER.active);
      toast("已设为活跃学期");
    }catch(err){ toast(err.message); }
  };
  const create = $("#sem-create");
  if(create) create.onclick = async ()=>{
    const id = $("#new-sem-id").value.trim();
    if(!id){ toast("请填写学期标识"); return; }
    try{
      await api("/api/semesters/register",{method:"POST",body:JSON.stringify({
        id, display_name: $("#new-sem-name").value.trim(),
        start_date: $("#new-sem-start").value.trim()})});
      closeModal(); await loadSemesters(); await switchSemester(id);
      toast("学期已创建");
    }catch(err){ toast(err.message); }
  };
}
$("#semester-config").onclick = openSemesterConfig;

/* ---------- 健康监控 ---------- */
const HEALTH_LABELS = {healthy:"正常", degraded:"需关注", stale:"未上报", error:"异常"};
function healthBadgeClass(status){
  return status === "healthy" ? "green"
    : status === "error" ? "red"
    : status === "degraded" ? "amber" : "slate";
}
const DAEMON_HEARTBEAT_LABEL_SUFFIXES = [
  ["_Bot_Tray", "托盘守护"],
  ["_Notes_Watcher", "笔记精编监听"],
  ["_Morning_Brief", "每日早报"],
];
const DAEMON_HEARTBEAT_STATUS = {
  healthy: ["green", "健康"],
  stale: ["amber", "延迟"],
  error: ["red", "异常"],
};
let DAEMON_HEARTBEATS = null;
let DAEMON_HEARTBEATS_AUTH = false;
function daemonHeartbeatLabel(id){
  const text = String(id || "");
  const hit = DAEMON_HEARTBEAT_LABEL_SUFFIXES.find(row=>text.endsWith(row[0]));
  return hit ? hit[1] : text;
}
function daemonHeartbeatFallback(message){
  return {
    ok: true, available: false, source: "fallback",
    expected: [], daemon_labels: {}, daemons: [],
    summary: {total: 0, healthy: 0, stale: 0, error: 0},
    message: message || "心跳文件尚未生成",
  };
}
function daemonHeartbeatBody(data){
  const info = data || daemonHeartbeatFallback();
  const daemons = Array.isArray(info.daemons) ? info.daemons : [];
  const expected = Array.isArray(info.expected) ? info.expected : [];
  const byId = {};
  daemons.forEach(d=>{ if(d && d.id) byId[d.id] = d; });
  const ids = expected.slice();
  daemons.forEach(d=>{ if(d && d.id && ids.indexOf(d.id) < 0) ids.push(d.id); });
  const summary = info.summary || {};
  const headMeta = info.available
    ? `健康 ${Number(summary.healthy || 0)} / 延迟 ${Number(summary.stale || 0)} / 异常 ${Number(summary.error || 0)}${info.updated_at ? " · 更新 " + fmtWhen(info.updated_at) : ""}`
    : (info.message || "心跳文件尚未生成");
  const authHint = DAEMON_HEARTBEATS_AUTH
    ? `<button class="auth-hint" type="button" data-auth-reconnect="heartbeats">未鉴权 / 点击自动重连</button>`
    : "";
  const head = `<div class="daemon-hb-head"><b>后台守护心跳</b><span class="meta">${esc(headMeta)}</span><span class="spacer"></span>${authHint}<button class="btn ghost small" type="button" data-daemon-refresh>刷新</button></div>`;
  if(!ids.length){
    return `${head}<div class="empty" style="padding:8px 0">暂无守护心跳记录</div>`;
  }
  const rows = ids.map(id=>{
    const d = byId[id];
    const label = (d && d.label) || (info.daemon_labels && info.daemon_labels[id]) || daemonHeartbeatLabel(id);
    if(!d || d.missing){
      const hint = (info.available && d) ? "尚未收到该任务心跳" : "心跳文件尚未生成";
      return `<div class="daemon-hb-row" data-daemon-id="${esc(id)}"><div class="daemon-hb-main"><b>${esc(label)}</b> <span class="meta">${esc(id)}</span><div class="daemon-hb-sum">${esc(hint)}</div></div>${badge("slate","未上报")}</div>`;
    }
    const meta = DAEMON_HEARTBEAT_STATUS[d.status] || ["slate", d.status || "未知"];
    const parts = [];
    parts.push(d.last_run_at ? fmtWhen(d.last_run_at) : "从未上报");
    if(d.age_sec !== null && d.age_sec !== undefined) parts.push(String(d.age_sec) + "s 前");
    if(Number(d.duration_ms || 0) > 0) parts.push(String(d.duration_ms) + "ms");
    const interval = Number(d.next_expected_interval_sec || 0);
    if(interval > 0) parts.push("周期 " + (interval >= 3600 ? Math.round(interval / 3600) + "h" : interval >= 60 ? Math.round(interval / 60) + "m" : interval + "s"));
    return `<div class="daemon-hb-row" data-daemon-id="${esc(id)}" data-daemon-status="${esc(d.status || "")}"><div class="daemon-hb-main"><div><b>${esc(label)}</b> <span class="meta">${esc(id)} · ${esc(parts.join(" · "))}</span></div><div class="daemon-hb-sum">${esc(d.summary || "—")}</div></div>${badge(meta[0], meta[1])}</div>`;
  }).join("");
  return `${head}<div>${rows}</div>`;
}
function daemonHeartbeatsHtml(data){
  return `<section class="daemon-hb-card" id="daemon-heartbeats-card" aria-label="后台守护心跳"><div data-daemon-heartbeats>${daemonHeartbeatBody(data)}</div></section>`;
}
function renderDaemonHeartbeatCards(){
  document.querySelectorAll("[data-daemon-heartbeats]").forEach(box=>{
    box.innerHTML = daemonHeartbeatBody(DAEMON_HEARTBEATS || daemonHeartbeatFallback());
  });
}
async function loadDaemonHeartbeats(){
  let ok = false;
  try{
    DAEMON_HEARTBEATS = await api("/api/daemons/heartbeats");
    DAEMON_HEARTBEATS_AUTH = false;
    ok = true;
  }catch(err){
    if(isAuthError(err) && hasCachedDaemonHeartbeats()){
      DAEMON_HEARTBEATS_AUTH = true;
      if(!DAEMON_HEARTBEATS){
        const snap = readHomeSnapshot();
        if(snap && snap.daemons && typeof snap.daemons === "object"){
          DAEMON_HEARTBEATS = snap.daemons;
        }
      }
      renderDaemonHeartbeatCards();
      return DAEMON_HEARTBEATS || daemonHeartbeatFallback();
    }
    DAEMON_HEARTBEATS_AUTH = false;
    DAEMON_HEARTBEATS = daemonHeartbeatFallback("守护心跳暂不可用：" + ((err && err.message) || "请求失败"));
  }
  if(ok) writeHomeSnapshot({daemons: DAEMON_HEARTBEATS});
  renderDaemonHeartbeatCards();
  return DAEMON_HEARTBEATS;
}
document.addEventListener("click", event=>{
  const target = event.target;
  const btn = target && target.closest ? target.closest("[data-daemon-refresh]") : null;
  if(!btn) return;
  event.preventDefault();
  loadDaemonHeartbeats();
});
document.addEventListener("click", event=>{
  const target = event.target;
  const btn = target && target.closest ? target.closest("[data-auth-reconnect]") : null;
  if(!btn) return;
  event.preventDefault();
  event.stopPropagation();
  reconnectAuth(btn);
});
let WEAKNESS_SUMMARY = null;
let WEAKNESS_SUBJECT = "";
let WEAKNESS_COLLAPSED = false;
function weaknessFallback(message){
  return {ok:true, available:false, source:"fallback", subjects:[],
    summary:{subjects:0, weak_points:0}, message: message || "暂无薄弱点数据"};
}
function weaknessSubjectId(subject, index){
  return String((subject && (subject.id || subject.course_slug || subject.course_id || subject.name)) || ("subject-" + index));
}
function weaknessCardBody(data){
  const info = data || weaknessFallback();
  const subjects = Array.isArray(info.subjects) ? info.subjects.filter(s=>s && Array.isArray(s.weak_points)) : [];
  if(!info.available || !subjects.length){
    return `<div class="weakness-empty">${esc(info.message || "暂无模考或错题薄弱点数据")}</div>`;
  }
  let selected = null;
  subjects.forEach((subject, index)=>{
    const id = weaknessSubjectId(subject, index);
    if(!selected && (!WEAKNESS_SUBJECT || WEAKNESS_SUBJECT === id)) selected = subject;
  });
  if(!selected) selected = subjects[0];
  WEAKNESS_SUBJECT = weaknessSubjectId(selected, Math.max(0, subjects.indexOf(selected)));
  const tabs = subjects.map((subject, index)=>{
    const id = weaknessSubjectId(subject, index);
    const name = subject.name || subject.course_name || subject.course_slug || "科目";
    return `<button type="button" class="weakness-subject-btn${id === WEAKNESS_SUBJECT ? " active" : ""}"
      data-weakness-subject="${esc(id)}">${esc(name)}</button>`;
  }).join("");
  const points = (selected.weak_points || []).map(point=>{
    const label = point.label || point.kp || "知识点";
    const wrong = Number(point.wrong_count || 0);
    const acc = (point.accuracy_percent !== null && point.accuracy_percent !== undefined)
      ? `<span class="meta">正确率 ${esc(String(point.accuracy_percent))}%</span>` : "";
    const note = point.mistake_summary || point.quick_note || "暂无速查要点";
    const last = point.last_practiced_at ? `<div class="weakness-meta">最近练习 ${esc(fmtWhen(point.last_practiced_at))}</div>` : "";
    return `<div class="weakness-item" data-weakness-kp="${esc(label)}">
      <div class="weakness-item-head"><b>${esc(label)}</b>
        <span class="weakness-badge">${badge("red", "错 " + wrong + " 次")}</span>${acc}</div>
      <div class="weakness-note">${esc(note)}</div>${last}
    </div>`;
  }).join("");
  return `<div class="weakness-subjects" role="tablist" aria-label="按科目筛选">${tabs}</div>
    <div class="weakness-list">${points || `<div class="weakness-empty">该科目暂无薄弱点</div>`}</div>`;
}
function renderWeaknessCard(){
  const body = $("#weakness-body");
  if(!body) return;
  const info = WEAKNESS_SUMMARY || weaknessFallback();
  const sub = $("#weakness-sub");
  if(sub){
    const summary = info.summary || {};
    if(info.available){
      sub.textContent = `${Number(summary.subjects || 0)} 科 · ${Number(summary.weak_points || 0)} 个薄弱点${info.updated_at ? " · 更新 " + fmtWhen(info.updated_at) : ""}`;
    }else{
      // 空态提示只在卡片正文渲染一次，避免副标题与正文重复显示同一句话。
      sub.textContent = info.source === "fallback" ? "暂不可用" : "暂无记录";
    }
  }
  const toggle = $("#weakness-toggle");
  if(toggle){
    toggle.textContent = WEAKNESS_COLLAPSED ? "展开" : "收起";
    toggle.setAttribute("aria-expanded", WEAKNESS_COLLAPSED ? "false" : "true");
    toggle.onclick = ()=>{ WEAKNESS_COLLAPSED = !WEAKNESS_COLLAPSED; renderWeaknessCard(); };
  }
  body.style.display = WEAKNESS_COLLAPSED ? "none" : "";
  body.innerHTML = weaknessCardBody(info);
  body.querySelectorAll("[data-weakness-subject]").forEach(btn=>{
    btn.onclick = ()=>{ WEAKNESS_SUBJECT = btn.dataset.weaknessSubject || ""; renderWeaknessCard(); };
  });
}
async function loadWeaknessSummary(){
  let ok = false;
  try{
    WEAKNESS_SUMMARY = await api("/api/study/weakness_summary");
    ok = true;
  }catch(err){
    WEAKNESS_SUMMARY = weaknessFallback("考前速查暂不可用：" + ((err && err.message) || "请求失败"));
  }
  if(ok) writeHomeSnapshot({weakness: WEAKNESS_SUMMARY});
  renderWeaknessCard();
  return WEAKNESS_SUMMARY;
}
const HOME_SNAPSHOT_KEY = "folioforge_home_snapshot_v1";
function readHomeSnapshot(){
  try{
    if(typeof localStorage === "undefined") return null;
    const raw = localStorage.getItem(HOME_SNAPSHOT_KEY);
    if(!raw) return null;
    const data = JSON.parse(raw);
    return data && typeof data === "object" ? data : null;
  }catch(err){ return null; }
}
function writeHomeSnapshot(patch){
  try{
    if(typeof localStorage === "undefined") return;
    const current = readHomeSnapshot() || {};
    const next = Object.assign({}, current, patch || {}, {saved_at: Date.now()});
    localStorage.setItem(HOME_SNAPSHOT_KEY, JSON.stringify(next));
  }catch(err){ /* 隐私模式或配额不足时静默降级 */ }
}
function isAuthError(err){
  if(!err) return false;
  if(Number(err.status) === 401) return true;
  if(String(err.code || "") === "unauthorized") return true;
  return /需要 Web Token|unauthorized/i.test(String(err.message || ""));
}
function ddlTodayCard(){
  if(typeof $ !== "function") return null;
  const box = $("#today-ddls");
  return box && box.closest ? box.closest(".card") : null;
}
function affairsCard(){
  if(typeof $ !== "function") return null;
  const body = $("#affairs-body");
  if(!body) return null;
  return (body.querySelector && body.querySelector(".card")) || body;
}
function ensureAuthHint(card, key){
  if(!card || !card.querySelector) return null;
  const hd = card.querySelector(".card-hd") || card;
  let actions = hd.querySelector ? hd.querySelector(".actions") : null;
  if(!actions){
    if(typeof document === "undefined" || !document.createElement) return null;
    actions = document.createElement("div");
    actions.className = "actions";
    actions.style.marginLeft = "auto";
    hd.appendChild(actions);
  }
  let hint = actions.querySelector ? actions.querySelector("[data-auth-reconnect]") : null;
  if(!hint){
    if(typeof document === "undefined" || !document.createElement) return null;
    hint = document.createElement("button");
    hint.type = "button";
    hint.className = "auth-hint";
    hint.setAttribute("data-auth-reconnect", String(key || "1"));
    hint.textContent = "未鉴权 / 点击自动重连";
    actions.appendChild(hint);
  }
  return hint;
}
function showAuthHint(cardOrSelector, key){
  const card = typeof cardOrSelector === "string"
    ? (typeof $ === "function" ? $(cardOrSelector) : null) : cardOrSelector;
  const hint = ensureAuthHint(card, key);
  if(hint){
    hint.disabled = false;
    hint.classList.remove("is-busy");
    hint.textContent = "未鉴权 / 点击自动重连";
  }
  return hint;
}
function hideAuthHint(cardOrSelector){
  const card = typeof cardOrSelector === "string"
    ? (typeof $ === "function" ? $(cardOrSelector) : null) : cardOrSelector;
  if(!card || !card.querySelectorAll) return;
  card.querySelectorAll("[data-auth-reconnect]").forEach(node=>{
    if(node && node.parentNode) node.parentNode.removeChild(node);
    else if(node && node.remove) node.remove();
  });
}
function hasCachedAffairs(){
  const snap = readHomeSnapshot();
  if(snap && ((snap.affairs && typeof snap.affairs === "object") ||
      (snap.today && snap.today.affairs && typeof snap.today.affairs === "object"))) return true;
  return Boolean((typeof LAST_AFFAIRS !== "undefined" && LAST_AFFAIRS) ||
    (typeof AFFAIRS_DATA !== "undefined" && AFFAIRS_DATA));
}
function hasCachedDaemonHeartbeats(){
  const snap = readHomeSnapshot();
  if(snap && snap.daemons && typeof snap.daemons === "object") return true;
  return Boolean((typeof DAEMON_HEARTBEATS !== "undefined" && DAEMON_HEARTBEATS && DAEMON_HEARTBEATS.source !== "fallback"));
}
let AUTH_RECONNECTING = false;
async function reconnectAuth(btn){
  if(AUTH_RECONNECTING) return;
  AUTH_RECONNECTING = true;
  const buttons = (typeof document !== "undefined" && document.querySelectorAll)
    ? Array.from(document.querySelectorAll("[data-auth-reconnect]")) : [];
  buttons.forEach(node=>{
    if(node === btn || !btn){
      node.disabled = true;
      node.classList.add("is-busy");
      node.textContent = "自动重连中…";
    }
  });
  try{
    const token = await localBootstrapToken();
    const active = (typeof document !== "undefined" && document.querySelector)
      ? document.querySelector("#tabs .tab.active") : null;
    const tasks = [loadHealth(), loadDaemonHeartbeats(), refreshTodayCore()];
    const affairsActive = (typeof AFFAIRS_DATA !== "undefined" && AFFAIRS_DATA) ||
      (active && active.dataset && active.dataset.tab === "affairs");
    if(affairsActive) tasks.push(loadAffairs());
    await Promise.allSettled(tasks.map(task=>Promise.resolve(task).catch(err=>null)));
    const still = (typeof document !== "undefined" && document.querySelector)
      ? document.querySelector("[data-auth-reconnect]") : null;
    if(still){
      toast(token ? "自动重连未完全成功，请稍后重试"
        : "自动重连失败：请在手机端重新扫码配对或检查访问令牌");
    }else{
      toast(token ? "已自动补全本机访问令牌并重新连接" : "已重新连接");
    }
  }finally{
    AUTH_RECONNECTING = false;
    buttons.forEach(node=>{
      if(node && node.isConnected !== false){
        node.disabled = false;
        node.classList.remove("is-busy");
        node.textContent = "未鉴权 / 点击自动重连";
      }
    });
  }
}
function applyInfoFeedSummary(data, reason){
  if(!data || typeof data !== "object") return;
  const counts = data.counts || {};
  const unread = Math.max(0, Number(counts.unread || 0));
  try{ setTabBadge("info_feed", unread); }catch(err){}
  try{
    document.dispatchEvent(new CustomEvent("folioforge:info-feed-refresh", {
      detail: {counts, unread_items: data.unread_items || [], reason: reason || ""}
    }));
  }catch(err){}
}
function hydrateHomeFromCache(){
  const snap = readHomeSnapshot();
  if(!snap) return false;
  const today = (snap.today && typeof snap.today === "object") ? snap.today : {};
  const overview = snap.overview || today.overview;
  const affairs = snap.affairs || today.affairs;
  const timetable = snap.timetable || today.timetable;
  if(overview && typeof overview === "object") LAST_OVERVIEW = overview;
  if(affairs && typeof affairs === "object") LAST_AFFAIRS = affairs;
  if(timetable && typeof timetable === "object") TIMETABLE = timetable;
  if(LAST_OVERVIEW){
    try{ renderOnboarding(LAST_OVERVIEW); }catch(err){}
    try{ renderSprintCard(LAST_OVERVIEW); renderExamCard(LAST_OVERVIEW); }catch(err){}
  }
  if(LAST_AFFAIRS){
    try{ renderTodayDdls(LAST_AFFAIRS); }catch(err){}
  }
  if(TIMETABLE){
    try{ renderTodayTimetable(); renderTimetableBody(); }catch(err){}
  }
  if(LAST_OVERVIEW){ try{ renderOverviewKpis(); }catch(err){} }
  if(snap.daemons && typeof snap.daemons === "object"){
    DAEMON_HEARTBEATS = snap.daemons;
    try{ renderDaemonHeartbeatCards(); }catch(err){}
  }
  if(snap.weakness && typeof snap.weakness === "object"){
    WEAKNESS_SUMMARY = snap.weakness;
    try{ renderWeaknessCard(); }catch(err){}
  }
  if(snap.health && typeof snap.health === "object"){ HEALTH = snap.health; }
  if(snap.info_feed && typeof snap.info_feed === "object"){
    try{ applyInfoFeedSummary(snap.info_feed, "cache"); }catch(err){}
  }
  try{ renderHealthBrief(); }catch(err){}
  return true;
}
let TODAY_BUNDLE_PROMISE = null;
function normalizeTodayBundle(payload){
  const bundle = (payload && typeof payload === "object") ? payload : {};
  return {
    ok: bundle.ok !== false,
    overview: (bundle.overview && typeof bundle.overview === "object") ? bundle.overview : null,
    affairs: (bundle.affairs && typeof bundle.affairs === "object") ? bundle.affairs : null,
    timetable: (bundle.timetable && typeof bundle.timetable === "object") ? bundle.timetable : null
  };
}
function fetchTodayBundle(){
  if(TODAY_BUNDLE_PROMISE) return TODAY_BUNDLE_PROMISE;
  TODAY_BUNDLE_PROMISE = (async ()=>{
    try{
      return normalizeTodayBundle(await api("/api/today"));
    }catch(err){
      const settled = await Promise.allSettled([
        api("/api/overview"), api("/api/affairs"), api("/api/timetable")
      ]);
      const bundle = {
        ok: settled.some(item=>item.status === "fulfilled"),
        overview: settled[0].status === "fulfilled" ? settled[0].value : null,
        affairs: settled[1].status === "fulfilled" ? settled[1].value : null,
        timetable: settled[2].status === "fulfilled" ? settled[2].value : null
      };
      if(!bundle.ok) throw err;
      return bundle;
    }
  })().finally(()=>{ TODAY_BUNDLE_PROMISE = null; });
  return TODAY_BUNDLE_PROMISE;
}
function applyTodayBundle(bundle){
  const data = normalizeTodayBundle(bundle);
  let changed = false;
  if(data.overview){ LAST_OVERVIEW = data.overview; changed = true; }
  if(data.affairs){ LAST_AFFAIRS = data.affairs; changed = true; }
  if(data.timetable){ TIMETABLE = data.timetable; changed = true; }
  if(!changed) return data;
  writeHomeSnapshot({
    overview: LAST_OVERVIEW,
    affairs: LAST_AFFAIRS,
    timetable: TIMETABLE,
    today: {ok: true, overview: LAST_OVERVIEW, affairs: LAST_AFFAIRS, timetable: TIMETABLE}
  });
  try{ if(LAST_OVERVIEW){ renderOnboarding(LAST_OVERVIEW); renderSprintCard(LAST_OVERVIEW); renderExamCard(LAST_OVERVIEW); } }catch(err){}
  try{ if(LAST_AFFAIRS) renderTodayDdls(LAST_AFFAIRS); }catch(err){}
  try{ if(TIMETABLE){ renderTodayTimetable(); renderTimetableBody(); } }catch(err){}
  try{ renderOverviewKpis(); }catch(err){}
  try{ renderHealthBrief(); }catch(err){}
  if(data.affairs){ try{ hideAuthHint(ddlTodayCard()); }catch(err){} }
  return data;
}
async function refreshTodayCore(){
  return applyTodayBundle(await fetchTodayBundle());
}
async function refreshHomeFastData(reason){
  // 所有首屏接口完全并行发出（健康、资讯未读、守护心跳、考前速查、今日概览/课表/DDL），不阻塞本地快照渲染。
  const tasks = [
    checkService(),
    refreshInfoFeedUnread(reason),
    loadDaemonHeartbeats(),
    loadWeaknessSummary(),
    refreshTodayCore()
  ].map(task=>Promise.resolve(task).catch(()=>null));
  return Promise.allSettled(tasks);
}
function renderHealthStrip(data){
  if(data) HEALTH = data;
  renderHealthBrief();
}
async function openHealthDrawer(){
  if(!HEALTH){ try{ await loadHealth(); }catch(err){} }
  let heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback();
  try{ heartbeats = await loadDaemonHeartbeats(); }
  catch(err){ heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback(); }
  if(!HEALTH){ toast("健康数据暂不可用，请稍后重试"); return; }
  openDrawer("系统健康监控", `
    <p class="sub">${esc(HEALTH.label||"")} · 正常 ${HEALTH.healthy}/${HEALTH.total}；
      探针数量随已启用插件动态增减。</p>
    ${(HEALTH.items||[]).map(item=>`
      <div class="item">
        <div class="title">${esc(item.label)}
          ${badge(healthBadgeClass(item.status), HEALTH_LABELS[item.status]||item.status)}
          ${item.scope==="plugin"?badge("violet","插件 · "+(item.plugin_name||item.plugin_id)):badge("slate","宿主")}</div>
        <div class="meta">${esc(item.summary||"")}</div>
        <div class="health-metrics">
          ${Object.entries(item.metrics||{}).map(([key,value])=>
            `<span>${esc(key)}：${esc(String(value))}</span>`).join("")}
          ${item.last_at?`<span>心跳：${esc(item.last_at)}</span>`:""}
        </div>
      </div>`).join("")}
    ${daemonHeartbeatsHtml(heartbeats)}
    <div class="actions"><button class="btn small" id="health-refresh">刷新</button></div>`);
  const refresh = $("#health-refresh");
  if(refresh) refresh.onclick = async ()=>{
    await Promise.all([loadHealth(), loadDaemonHeartbeats()]);
    openHealthDrawer();
  };
}
async function loadHealth(){
  try{
    HEALTH = await api("/api/v1/health");
    HEALTH_STATE = "ok";
    hideAuthHint($("#overview-health"));
    const status = $("#service-status");
    const text = $("#service-status-text");
    status.classList.toggle("warn", HEALTH.status === "degraded");
    status.classList.toggle("error", HEALTH.status === "error");
    status.classList.remove("offline");
    text.textContent = `${HEALTH.label||"系统"} · ${HEALTH.healthy}/${HEALTH.total}`;
    renderHealthStrip(HEALTH);
  }catch(err){
    const status = $("#service-status");
    const text = $("#service-status-text");
    const authFailed = isAuthError(err);
    if(status){
      status.classList.add("offline");
      if(authFailed) status.classList.add("auth-required"); else status.classList.remove("auth-required");
    }
    if(text) text.textContent = authFailed ? "未鉴权" : "本地";
    HEALTH_STATE = authFailed ? "auth" : "offline";
    if(authFailed) showAuthHint($("#overview-health"), "health");
    renderHealthBrief();
  }
}
$("#service-status").onclick = openHealthDrawer;
setInterval(()=>{ loadHealth(); }, 60000);

/* ---------- 手机访问 / 配对码（多链路配对弹窗，固定顶栏入口） ---------- */
const PAIRING_KIND_LABELS = {lan:"局域网直连", mesh:"Tailscale 组网", tunnel_named:"固定域名隧道", tunnel_quick:"临时公网隧道", current:"当前地址"};
function pairingPort(){ return String(location.port || "").trim() || "8765"; }
function pairingKindLabel(kind){ return PAIRING_KIND_LABELS[kind] || kind || "链路"; }
function copyPlainText(text, label){
  const value = String(text || "").trim();
  if(!value){ toast("暂无可复制的链接"); return; }
  const done = ()=>toast("已复制" + (label ? "：" + label : ""));
  const fallback = ()=>{
    try{
      const area = document.createElement("textarea");
      area.value = value; area.style.position = "fixed"; area.style.opacity = "0";
      document.body.appendChild(area); area.select(); document.execCommand("copy");
      area.remove(); done();
    }catch(err){ toast("复制失败，请手动复制"); }
  };
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(value).then(done).catch(fallback);
  }else fallback();
}
const ROTATION_GRACE_OPTIONS = [
  [0, "立即失效（推荐）"],
  [60, "宽限 1 分钟"],
  [300, "宽限 5 分钟"],
  [900, "宽限 15 分钟"]
];
function rotationGraceLabel(seconds){
  const hit = ROTATION_GRACE_OPTIONS.find(row=>row[0] === Number(seconds));
  if(!hit) return Number(seconds) > 0 ? (seconds + " 秒") : "立即失效";
  return hit[1].replace("宽限 ", "");
}
function rotationGraceSelect(attr, network){
  const defaults = Number((network && network.token_policy && network.token_policy.grace_default_sec) || 0);
  const current = ROTATION_GRACE_OPTIONS.some(row=>row[0] === defaults) ? defaults : 0;
  return `<select ${attr} title="轮换时旧访问密钥的宽限窗口" style="min-height:32px;border:1px solid var(--line);border-radius:9px;padding:4px 8px;background:#fff;font-size:12px">
    ${ROTATION_GRACE_OPTIONS.map(row=>`<option value="${row[0]}" ${row[0]===current?"selected":""}>${esc(row[1])}</option>`).join("")}
  </select>`;
}
async function rotateAccessTokenFromUi(graceSeconds, afterRotate){
  const seconds = Math.max(0, Math.floor(Number(graceSeconds || 0)));
  const scope = seconds > 0
    ? `旧访问密钥在 ${rotationGraceLabel(seconds)}内仍可使用，到期后已配对设备需重新扫码/输入新配对码`
    : "旧访问密钥会立即失效，已配对设备需重新扫码/输入新配对码";
  if(!window.confirm(scope + "。继续轮换访问密钥？")) return null;
  try{
    const data = await api("/api/device_bridge/rotate-token?port=" + encodeURIComponent(pairingPort()), {
      method: "POST",
      body: JSON.stringify({grace_seconds: seconds})
    });
    if(BRIDGE && BRIDGE.setToken && data && data.token) BRIDGE.setToken(data.token);
    toast(seconds > 0
      ? ("访问密钥已轮换，旧密钥宽限至 " + String(data.grace_until_at || ""))
      : "访问密钥已轮换，旧密钥已立即失效");
    if(typeof afterRotate === "function") await afterRotate(data);
    return data;
  }catch(err){
    toast(err.message);
    return null;
  }
}
function pairingEndpointCopy(ep, data){
  const base = String((ep && ep.url) || "").replace(/\/+$/, "");
  if(!base) return "";
  const token = String((data && data.token) || "");
  return token ? (base + "/?token=" + encodeURIComponent(token)) : base;
}
function pairingQrBlock(data, size){
  const width = size || 176;
  if(!data || !data.qr_svg)
    return `<div class="empty" style="font-size:12px;width:${width}px">二维码暂不可用，请复制链接</div>`;
  return `<div class="db-qr" style="width:${width}px;flex:none;background:#fff;border:1px solid var(--line);border-radius:12px;padding:7px">${data.qr_svg}</div>`;
}
function pairingEndpointRows(data){
  const rows = (data && data.endpoints) || [];
  if(!rows.length) return `<div class="empty" style="font-size:12px">暂无可用链路地址</div>`;
  return rows.map((ep, idx)=>`<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:7px 9px;border:1px solid var(--line);border-radius:10px;margin-top:6px;background:#fbfcff">
      <span class="meta" style="font-weight:650;min-width:92px">${esc(pairingKindLabel(ep.kind))}</span>
      <code style="flex:1;min-width:140px;font-size:11.5px;word-break:break-all">${esc(ep.url||"")}</code>
      <span class="badge slate" data-pairing-status="${idx}">检测中…</span>
      <button class="btn ghost small" type="button" data-pairing-copy-endpoint="${idx}">复制</button>
    </div>`).join("");
}
async function probePairingEndpoint(ep, token){
  const ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
  let timer = null;
  try{
    const target = String((ep && ep.url) || "").replace(/\/+$/, "") + "/api/bridge/ping";
    const headers = token ? {Authorization: "Bearer " + token} : {};
    const timeout = new Promise((_, rej)=>{ timer = setTimeout(()=>{ if(ctrl){ try{ctrl.abort();}catch(e){} } rej(new Error("timeout")); }, 3500); });
    const res = await Promise.race([
      fetch(target, {method:"GET", cache:"no-store", mode:"cors", headers, signal: ctrl ? ctrl.signal : undefined}),
      timeout
    ]);
    if(res.status === 429) return {label:"429 限流", cls:"amber"};
    if(res.status === 401 || res.status === 403) return {label:"可达 · 需配对", cls:"blue"};
    if(res.ok) return {label:"在线", cls:"green"};
    return {label:"HTTP " + res.status, cls:"red"};
  }catch(err){
    return {label:"不可达", cls:"red"};
  }finally{
    if(timer) clearTimeout(timer);
  }
}
async function runPairingProbes(root, data){
  const rows = (data && data.endpoints) || [];
  await Promise.all(rows.map(async (ep, idx)=>{
    const result = await probePairingEndpoint(ep, data && data.token ? data.token : "");
    const el = root && root.querySelector(`[data-pairing-status="${idx}"]`);
    if(el){ el.className = "badge " + result.cls; el.textContent = result.label; }
  }));
}
async function loadPairingNetwork(){
  const data = await api("/api/device_bridge/network?port=" + encodeURIComponent(pairingPort()));
  if(data && !Array.isArray(data.endpoints)) data.endpoints = [];
  return data;
}
function applyPairingLinks(root, data){
  if(!root) return;
  const copyMain = root.querySelector("[data-pairing-copy-main]");
  if(copyMain) copyMain.onclick = ()=>copyPlainText((data && (data.pairing_url || data.named_pairing_url)) || "", "配对链接");
  root.querySelectorAll("[data-pairing-copy-endpoint]").forEach(btn=>{
    btn.onclick = ()=>{
      const idx = Number(btn.dataset.pairingCopyEndpoint);
      const ep = ((data && data.endpoints) || [])[idx];
      copyPlainText(pairingEndpointCopy(ep, data), pairingKindLabel(ep && ep.kind));
    };
  });
  const refresh = root.querySelector("[data-pairing-refresh]");
  if(refresh) refresh.onclick = ()=>openPairingModal();
  const bindBtn = root.querySelector("[data-pairing-bind-code]");
  if(bindBtn) bindBtn.onclick = ()=>requestChannelBindCode(root);
  const rotateBtn = root.querySelector("[data-pairing-rotate]");
  if(rotateBtn) rotateBtn.onclick = async ()=>{
    const graceEl = root.querySelector("[data-pairing-grace]");
    rotateBtn.disabled = true;
    const result = await rotateAccessTokenFromUi(
      graceEl ? graceEl.value : 0,
      ()=>{ if(document.body.contains(root)) openPairingModal(); });
    if(!result) rotateBtn.disabled = false;
  };
}
async function requestChannelBindCode(root, btn){
  const box = root && root.querySelector("[data-pairing-bind-result], #settings-bind-result");
  if(btn) btn.disabled = true;
  try{
    const result = await api("/api/bridge/bind-code", {method:"POST", body:"{}"});
    if(box){
      box.innerHTML = `${badge("blue","通道绑定码 " + result.code)} <span class="meta">5 分钟内有效（至 ${esc(result.expires_at_text)}）· 在任意通道发送 <code>/bind ${esc(result.code)}</code></span>`;
    }
    toast("已生成通道绑定码（5 分钟有效）");
  }catch(err){
    if(box) box.textContent = err.message;
    toast(err.message);
  }finally{
    if(btn) btn.disabled = false;
  }
}
async function openPairingModal(){
  showModal("手机访问 / 配对码", `<div id="pairing-modal-body"><div class="empty">正在读取配对信息…</div></div>`);
  const root = $("#pairing-modal-body");
  let data = null;
  let remoteFallback = false;
  try{
    data = await loadPairingNetwork();
  }catch(err){
    remoteFallback = true;
    const stored = (BRIDGE && BRIDGE.endpoints) ? BRIDGE.endpoints : [];
    const token = (BRIDGE && BRIDGE.getToken) ? BRIDGE.getToken() : "";
    data = {
      ok: true,
      endpoints: stored.map((ep, idx)=>({kind: ep.kind || "current", url: ep.url, priority: idx})),
      pairing_url: String(location.origin || "").replace(/\/+$/, "") + "/?token=" + encodeURIComponent(token || ""),
      qr_svg: "",
      token: token || "",
      _remote: true, _error: err.message
    };
  }
  if(!root || !document.body.contains(root)) return;
  const endpoints = data.endpoints || [];
  const hasNamed = endpoints.some(ep=>ep.kind === "tunnel_named") || Boolean(data.named_tunnel_url);
  const hasQuick = endpoints.some(ep=>ep.kind === "tunnel_quick");
  root.innerHTML = `
    <div class="db-pair" style="align-items:flex-start">
      ${pairingQrBlock(data)}
      <div class="db-pair-main">
        <div class="row" style="display:flex;gap:6px;flex-wrap:wrap">
          ${badge("green","多链路配对")}
          ${data.quick_tunnel_suppressed ? badge("blue","固定域名隧道优先") : ""}
          ${hasNamed ? badge("violet","固定域名隧道") : ""}
          ${hasQuick ? badge("amber","临时公网隧道") : ""}
        </div>
        <div class="meta">配对链接（含多链路清单与 Token）</div>
        <code class="db-url" id="pairing-modal-url">${esc(data.pairing_url || data.named_pairing_url || "")}</code>
        <div class="actions">
          <button class="btn primary small" type="button" data-pairing-copy-main>一键复制链接</button>
          <button class="btn small" type="button" data-pairing-refresh>刷新状态</button>
          <button class="btn small" type="button" data-pairing-bind-code>生成通道绑定码</button>
          ${remoteFallback ? "" : `<button class="btn small" type="button" data-pairing-rotate>轮换访问密钥</button>${rotationGraceSelect("data-pairing-grace", data)}`}
        </div>
        <div class="meta" data-pairing-bind-result></div>
        ${data.token_grace_active ? `<div class="db-warn">旧访问密钥宽限中，至 ${esc(data.grace_until_at || "")} 自动失效；到期后已配对设备需重新扫码/输入新配对码。</div>` : ""}
        <div class="meta">${remoteFallback ? "当前设备已配对，展示已保存的链路清单（二维码仅电脑本机生成）。" : (data.quick_tunnel_suppressed ? "已配置固定域名隧道，自动跳过 trycloudflare 临时隧道，避免 429 限流。" : "扫码后自动保存多链路清单，任一链路可用时自动切换。")}${remoteFallback ? "" : " 轮换访问密钥后，旧密钥按所选宽限窗口失效，到期后已配对设备需重新扫码/输入新配对码。"}</div>
      </div>
    </div>
    <div style="margin-top:12px">
      <div class="meta" style="font-weight:650">各链路状态（按优先级：局域网 → Tailscale 组网 → 固定域名隧道 → 临时公网隧道）</div>
      <div data-pairing-endpoints>${pairingEndpointRows(data)}</div>
    </div>
    <div class="db-hint" style="margin-top:10px">若手机代理把 <code>100.64.0.0/10</code> 走代理，Tailscale 组网会显示不可达；请在代理规则中设为直连。</div>`;
  applyPairingLinks(root, data);
  runPairingProbes(root, data);
}
$("#pairing-toggle").onclick = ()=>{
  if(!deviceBridgeEnabled()){ toast("手机配对插件尚未启用，可在插件中心启用"); return; }
  openPairingModal();
};

/* ---------- 跨学期全域统一搜索 ---------- */
const GSEARCH_FILTERS = [
  ["all", "全部"], ["notes", "讲义砖块"], ["ddl", "DDL"],
  ["info_feed", "信息流"], ["clips", "剪藏"], ["questions", "题库"],
  ["habits", "习惯"]
];
function highlightQuery(text, query){
  const source = String(text == null ? "" : text);
  const needle = String(query || "").trim();
  if(!needle) return esc(source);
  const lower = source.toLowerCase();
  const target = needle.toLowerCase();
  let out = "", cursor = 0;
  while(true){
    const pos = lower.indexOf(target, cursor);
    if(pos < 0){ out += esc(source.slice(cursor)); break; }
    out += esc(source.slice(cursor, pos)) +
      `<mark class="gs-mark">${esc(source.slice(pos, pos + target.length))}</mark>`;
    cursor = pos + target.length;
  }
  return out;
}
function searchSourceBadgeTone(type){
  return ({lecture:"blue", brick:"violet", material:"slate", ddl:"amber",
    info_feed:"teal", clip:"slate", habit:"green", question:"violet"})[type] || "slate";
}
function collectSearchSections(data, filterId){
  const sections = (data.sections || []).filter(section=>
    filterId === "all" || section.category === filterId);
  if((data.sections || []).length) return sections;
  const byType = {};
  (data.groups || []).forEach(group=>(group.items || []).forEach(item=>{
    const type = item.source_type || item.type || "material";
    if(!byType[type]){
      byType[type] = {source_type:type, label:item.source_label || type,
        category:item.category || "notes", items:[]};
    }
    byType[type].items.push(item);
  }));
  return Object.values(byType).filter(section=>
    filterId === "all" || section.category === filterId);
}
function searchJumpSelectors(item){
  const anchor = item.anchor || {};
  const type = item.source_type || item.type || "";
  if(type === "ddl") return `[data-ddl-id="${anchor.id != null ? anchor.id : item.id}"]`;
  if(type === "info_feed") return `[data-item-id="${anchor.id || item.id}"]`;
  if(type === "clip") return `[data-clip="${anchor.id || item.id}"]`;
  if(type === "habit") return `[data-habit="${anchor.id || item.id}"]`;
  if(type === "question") return `[data-qid="${anchor.question_id || item.id}"]`;
  return "";
}
function flashSearchTarget(node){
  if(!node) return false;
  if(node.tagName === "DETAILS") node.open = true;
  const details = node.closest("details");
  if(details) details.open = true;
  node.classList.add("search-hit-flash");
  try{ node.scrollIntoView({block:"center", behavior:"smooth"}); }
  catch(e){ node.scrollIntoView(); }
  setTimeout(()=>node.classList.remove("search-hit-flash"), 2800);
  return true;
}
function waitForSearchTarget(selector, tries){
  const remaining = tries == null ? 24 : tries;
  if(!selector) return;
  const node = document.querySelector(selector);
  if(node){ flashSearchTarget(node); return; }
  if(remaining <= 0) return;
  setTimeout(()=>waitForSearchTarget(selector, remaining - 1), 150);
}
async function navigateSearchResult(item, semesterId){
  if(!item) return;
  if(semesterId && semesterId !== SEMESTER.current){
    try{ await switchSemester(semesterId); }catch(err){ toast(err.message); }
  }
  const anchor = item.anchor || {};
  const type = item.source_type || item.type || "";
  const tab = anchor.tab || ({lecture:"notes", brick:"board", question:"exam",
    ddl:"affairs", info_feed:"info_feed", clip:"clips", habit:"habits"}[type] || "today");
  closeModal();
  if(type === "material"){
    openMaterial({kind:anchor.kind || item.kind || "file",
      url:anchor.url || item.url || "", name:item.title});
    return;
  }
  if(type === "lecture" || type === "brick"){
    if(anchor.course && anchor.stem){
      if(hasTab("notes")) switchTab("notes");
      openLecture(anchor.course + "|" + anchor.stem);
    }else{
      toast("该讲次暂无可预览的讲义");
    }
    return;
  }
  if(tab === "affairs") setAffairsView("list");
  if(!hasTab(tab)){
    toast("对应插件尚未启用，请先在插件中心启用后查看");
    return;
  }
  switchTab(tab);
  const selector = searchJumpSelectors(item);
  if(selector) setTimeout(()=>waitForSearchTarget(selector), 120);
  else toast("已跳转到「" + (item.source_label || tab) + "」");
}
function openGlobalSearch(){
  showModal("跨学期全局搜索", `
    <div class="parse-zone">
      <div class="gsearch-bar">
        <input type="search" id="gsearch-input" placeholder="搜索讲次、知识砖、DDL、资讯、剪藏、题库…（Ctrl/⌘ + K）">
        <span class="gsearch-kbd">↑↓ 选择 · Enter 打开 · Esc 关闭</span>
      </div>
      <div class="gsearch-filters" id="gsearch-filters"></div>
      <div id="gsearch-results"><div class="empty">输入关键词开始全域检索。</div></div>
    </div>`);
  const input = $("#gsearch-input");
  const box = $("#gsearch-results");
  const filterBox = $("#gsearch-filters");
  let timer = null, activeFilter = "all", lastData = null;
  let flatRows = [], cursor = -1, requestSeq = 0;
  const renderFilters = data=>{
    const counts = {};
    ((data && data.categories) || []).forEach(cat=>{ counts[cat.id] = cat.count || 0; });
    const defs = GSEARCH_FILTERS.filter(([id])=>id !== "habits" || counts.habits > 0);
    filterBox.innerHTML = defs.map(([id, label])=>`
      <button type="button" class="gsearch-filter ${id === activeFilter ? "active" : ""}"
        data-gfilter="${id}">${esc(label)}<span class="count">${Number(counts[id] || 0)}</span></button>`).join("");
    filterBox.querySelectorAll("[data-gfilter]").forEach(btn=>{
      btn.onclick = ()=>{ activeFilter = btn.dataset.gfilter; cursor = -1; renderResults(); };
    });
  };
  const renderResults = ()=>{
    if(!lastData) return;
    renderFilters(lastData);
    const q = input.value.trim();
    const sections = collectSearchSections(lastData, activeFilter);
    flatRows = [];
    if(!sections.length){
      box.innerHTML = `<div class="empty">${activeFilter === "all"
        ? "没有匹配结果。" : "当前分类下没有匹配结果，可切换到「全部」查看。"}</div>`;
      return;
    }
    box.innerHTML = sections.map(section=>`
      <div class="gsearch-section-hd">
        ${badge(searchSourceBadgeTone(section.source_type), section.label || section.source_type)}
        <span class="hint">${(section.items || []).length} 条</span>
      </div>
      ${(section.items || []).map(item=>{
        const idx = flatRows.length;
        flatRows.push(item);
        const tags = (item.tags || []).filter(Boolean).slice(0, 4);
        return `<div class="gsearch-result" data-gsidx="${idx}">
          <div class="title">${highlightQuery(item.title, q)}
            ${badge(searchSourceBadgeTone(item.source_type), item.source_label || item.source_type)}
            ${item.course_name ? badge("slate", item.course_name) : ""}</div>
          ${item.snippet ? `<div class="gsearch-snippet">${highlightQuery(item.snippet, q)}</div>` : ""}
          <div class="meta">${esc(item.meta || "")}</div>
          ${tags.length ? `<div class="gsearch-tags">${tags.map(tag=>badge("slate", "#" + tag)).join("")}</div>` : ""}
        </div>`;
      }).join("")}`).join("");
    const nodes = Array.from(box.querySelectorAll(".gsearch-result"));
    const paintCursor = ()=>{
      nodes.forEach((node, idx)=>node.classList.toggle("active", idx === cursor));
      if(cursor >= 0 && nodes[cursor]) nodes[cursor].scrollIntoView({block:"nearest"});
    };
    const openRow = idx=>{
      const item = flatRows[idx];
      if(!item) return;
      navigateSearchResult(item, item.semester_id || "");
    };
    nodes.forEach((node, idx)=>{
      node.onmouseenter = ()=>{ cursor = idx; paintCursor(); };
      node.onclick = ()=>openRow(Number(node.dataset.gsidx));
    });
    input.onkeydown = event=>{
      if(!flatRows.length) return;
      if(event.key === "ArrowDown"){
        event.preventDefault();
        cursor = Math.min(flatRows.length - 1, cursor + 1); paintCursor();
      }else if(event.key === "ArrowUp"){
        event.preventDefault();
        cursor = Math.max(0, cursor - 1); paintCursor();
      }else if(event.key === "Enter"){
        event.preventDefault();
        openRow(cursor >= 0 ? cursor : 0);
      }
    };
  };
  input.oninput = ()=>{
    clearTimeout(timer);
    const q = input.value.trim();
    if(!q){
      lastData = null; flatRows = []; filterBox.innerHTML = "";
      box.innerHTML = `<div class="empty">输入关键词开始全域检索。</div>`;
      return;
    }
    timer = setTimeout(async ()=>{
      const seq = ++requestSeq;
      try{
        const data = await api(`/api/search?q=${encodeURIComponent(q)}&limit=80`);
        if(seq !== requestSeq) return;
        lastData = data; cursor = -1;
        renderResults();
      }catch(err){
        if(seq !== requestSeq) return;
        box.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
      }
    }, 220);
  };
  setTimeout(()=>input.focus(), 30);
}
$("#global-search").onclick = openGlobalSearch;
document.addEventListener("keydown", event=>{
  if((event.ctrlKey || event.metaKey) &&
     String(event.key || "").toLowerCase() === "k"){
    event.preventDefault();
    openGlobalSearch();
  }
});

/* ---------- 智能解析 ---------- */
function closeParseTimer(){
  if(PARSE_TIMER){ clearInterval(PARSE_TIMER); PARSE_TIMER = null; }
}
function parsePreviewHtml(data){
  const f = data.fields || {};
  const spaceRows = (SPACES||[]).length ? SPACES
    : ((LAST_OVERVIEW && LAST_OVERVIEW.courses) || []);
  const courseOptions = [`<option value="">通用 / 未归属</option>`]
    .concat(spaceRows.map(space=>`<option value="${esc(space.slug)}"
      ${space.slug===f.course?"selected":""}>${esc(space.name)}</option>`)).join("");
  return `
    <div class="parse-head">
      ${badge(data.confidence>=0.75?"green":data.confidence>=0.45?"amber":"slate",
        "解析结果 · 置信度 "+Math.round((data.confidence||0)*100)+"%")}
      <span class="meta">可直接修改下列字段后确认写入</span>
    </div>
    <div class="parse-row" style="margin-top:10px">
      <div class="parse-field"><label>标题</label>
        <input id="parse-title" value="${esc(f.title||"")}"></div>
      <div class="parse-field"><label>空间</label>
        <select id="parse-course">${courseOptions}</select></div>
      <div class="parse-field"><label>开始时间（可选）</label>
        <input id="parse-start" value="${esc(f.start_at||"")}" placeholder="YYYY-MM-DD HH:MM"></div>
      <div class="parse-field"><label>结束 / 截止时间</label>
        <input id="parse-due" value="${esc(f.due||"")}" placeholder="YYYY-MM-DD HH:MM"></div>
      <div class="parse-field"><label>类型</label>
        <select id="parse-kind">
          ${["notice","homework","exam","registration"].map(kind=>
            `<option value="${kind}" ${f.kind===kind?"selected":""}>${
              ({notice:"通知",homework:"作业",exam:"考试",registration:"报名"})[kind]}</option>`).join("")}
        </select></div>
      <div class="parse-field"><label>地点</label>
        <input id="parse-place" value="${esc(f.place||"")}"></div>
      <div class="parse-field"><label>重复</label>
        <select id="parse-repeat">
          <option value="">一次性</option>
          <option value="daily" ${f.repeat==="daily"?"selected":""}>每天</option>
          <option value="weekly" ${f.repeat==="weekly"?"selected":""}>每周</option>
          <option value="monthly" ${f.repeat==="monthly"?"selected":""}>每月</option>
        </select></div>
      <div class="parse-field parse-note"><label>备注 / 原文</label>
        <textarea id="parse-note">${esc(f.note||"")}</textarea></div>
    </div>
    ${(data.warnings||[]).length?`<div class="parse-warnings">
      ${(data.warnings||[]).map(item=>esc(item)).join("<br>")}</div>`:""}
    <div class="actions" style="margin-top:10px">
      <button class="btn primary" id="parse-confirm">确认写入</button>
      <button class="btn ghost" id="parse-reparse">重新解析</button>
    </div>`;
}
function bindParsePreview(data){
  const confirm = $("#parse-confirm");
  closeParseTimer();
  const reparse = $("#parse-reparse");
  if(reparse) reparse.onclick = ()=>{
    const text = $("#smart-parse-text").value.trim();
    closeModal();
    if(text) runSmartParse(text);
  };
  if(confirm) confirm.onclick = async ()=>{
    const fields = {
      title: $("#parse-title").value.trim(),
      course: $("#parse-course").value,
      start_at: ($("#parse-start") || {}).value ? $("#parse-start").value.trim() : "",
      due: $("#parse-due").value.trim(),
      kind: $("#parse-kind").value,
      place: $("#parse-place").value.trim(),
      repeat: $("#parse-repeat").value,
      note: $("#parse-note").value.trim(),
    };
    if(!fields.title || !fields.due){ toast("标题与截止时间不能为空"); return; }
    confirm.disabled = true; confirm.textContent = "写入中…";
    try{
      await api("/api/v1/affairs/confirm",{method:"POST",
        body:JSON.stringify({token:data.token, fields})});
      closeModal(); closeParseTimer();
      toast("待办已写入");
      loadToday(); loadAffairs();
    }catch(err){
      toast(err.message);
      confirm.disabled = false; confirm.textContent = "确认写入";
    }
  };
}
async function runSmartParse(text){
  const body = String(text||"").trim();
  if(!body){ toast("请先粘贴通知或输入口语指令"); return; }
  try{
    const data = await api("/api/v1/affairs/parse",{method:"POST",
      body:JSON.stringify({text:body})});
    showModal("智能解析核对", parsePreviewHtml(data));
    bindParsePreview(data);
  }catch(err){ toast(err.message); }
}
function openSmartParse(){
  if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期"); return; }
  showModal("智能解析待办", `
    <div class="parse-zone">
      <textarea id="smart-parse-text"
        placeholder="例如：提醒我周五 18:00 前提交高数作业，地点教三 305。"></textarea>
      <div class="actions">
        <button class="btn primary small" id="smart-parse-run">智能解析</button>
        <span class="meta">解析后会给出结构化预览，核对或修改后即可写入。</span>
      </div>
    </div>`);
  const run = $("#smart-parse-run");
  if(run) run.onclick = ()=>runSmartParse($("#smart-parse-text").value);
  setTimeout(()=>{ const input = $("#smart-parse-text"); if(input) input.focus(); }, 30);
}

/* ---------- 弹窗 / 抽屉 ---------- */
function showModal(title, html){
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").classList.add("open");
  $("#modal-mask").classList.add("open");
  $("#modal").setAttribute("aria-hidden", "false");
  $("#modal-mask").setAttribute("aria-hidden", "false");
  document.body.classList.add("modal-open");
  renderMath($("#modal-body"));
  const first = $("#modal-body input, #modal-body select, #modal-body button");
  if(first) setTimeout(()=>first.focus(), 30);
}
function closeModal(){
  closeParseTimer();
  $("#modal").classList.remove("open");
  $("#modal-mask").classList.remove("open");
  $("#modal").setAttribute("aria-hidden", "true");
  $("#modal-mask").setAttribute("aria-hidden", "true");
  document.body.classList.remove("modal-open");
  $("#modal-body").innerHTML = "";
}
$("#modal-close").onclick = closeModal;
$("#modal-mask").onclick = closeModal;
document.addEventListener("keydown", ev=>{ if(ev.key === "Escape") closeModal(); });

function openDrawer(title, html){
  $("#drawer-title").textContent = title || "预览";
  $("#drawer-body").innerHTML = html;
  $("#drawer").classList.add("open");
  $("#drawer-mask").classList.add("open");
  document.body.classList.add("drawer-open");
}
function closeDrawer(){
  const drawer = $("#drawer");
  document.body.classList.remove("drawer-open");
  drawer.classList.remove("open", "pdf-immersive");
  $("#drawer-mask").classList.remove("open");
  $("#drawer-body").innerHTML = "";
  if(document.fullscreenElement && drawer.contains(document.fullscreenElement)){
    document.exitFullscreen().catch(()=>{});
  }
}
$("#drawer-close").onclick = closeDrawer;
$("#drawer-mask").onclick = closeDrawer;
document.addEventListener("keydown", e=>{ if(e.key === "Escape") closeDrawer(); });
function bindMobilePdfTools(){
  const drawer = $("#drawer");
  const button = $("#pdf-mobile-full");
  if(!drawer || !button) return;
  const update = ()=>{
    const native = Boolean(document.fullscreenElement);
    const immersive = drawer.classList.contains("pdf-immersive");
    button.textContent = (native || immersive) ? "退出沉浸" : "⛶ 全屏阅读";
  };
  button.onclick = async ()=>{
    try{
      if(document.fullscreenElement){
        await document.exitFullscreen();
      }else if(drawer.requestFullscreen){
        await drawer.requestFullscreen();
      }else{
        drawer.classList.toggle("pdf-immersive");
      }
    }catch(err){
      drawer.classList.toggle("pdf-immersive");
    }
    update();
  };
  if(!drawer.dataset.pdfFsBound){
    drawer.dataset.pdfFsBound = "1";
    document.addEventListener("fullscreenchange", ()=>{
      if($("#pdf-mobile-full")){
        const native = Boolean(document.fullscreenElement);
        $("#pdf-mobile-full").textContent = native ? "退出沉浸" : "⛶ 全屏阅读";
      }
    });
  }
  update();
}
function openPdf(url, title){
  if(MOBILE_LAYOUT){
    openDrawer(title || "PDF 预览", `
      <div class="pdf-mobile-tools">
        <button type="button" class="btn primary small" id="pdf-mobile-full">⛶ 全屏阅读</button>
        <details class="pdf-mobile-more">
          <summary>工具</summary>
          <div class="pdf-mobile-more-body">
            <a class="btn small" href="${esc(url)}" target="_blank" rel="noreferrer">新窗口</a>
            <a class="btn small" href="${esc(url)}" download>下载</a>
          </div>
        </details>
      </div>
      <iframe class="pdf-frame" src="${esc(url)}" title="${esc(title||'PDF')}"></iframe>`);
    bindMobilePdfTools();
    return;
  }
  openDrawer(title || "PDF 预览", `
    <div class="actions" style="margin:0 0 9px">
      <a class="btn small" href="${esc(url)}" target="_blank" rel="noreferrer">新窗口打开</a>
      <a class="btn small" href="${esc(url)}" download>下载 PDF</a>
      <span class="meta">PDF 已内嵌，可直接滚动阅读</span>
    </div>
    <iframe class="pdf-frame" src="${esc(url)}" title="${esc(title||'PDF')}"></iframe>`);
}
function openMaterial(m){
  if(!m) return;
  if(m.kind === "pdf"){ openPdf(m.url, m.name); return; }
  if(m.kind === "image"){
    openDrawer(m.name, `<img class="preview" src="${esc(m.url)}" alt="${esc(m.name)}">
      <div class="actions"><a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口打开</a></div>`);
    return;
  }
  if(m.kind === "text"){
    openDrawer(m.name, `<div class="empty">加载中…</div>`);
    fetch(m.url).then(r=>r.text()).then(text=>{
      openDrawer(m.name, `<div class="md">${mdToHtml(text)}</div>`);
      renderMath($("#drawer-body"));
    }).catch(err=>openDrawer(m.name, `<div class="empty">${esc(err.message)}</div>`));
    return;
  }
  if(m.kind === "video" || m.kind === "audio"){
    const tag = m.kind === "video" ? "video" : "audio";
    openDrawer(m.name, `<${tag} class="media-preview ${tag}" controls preload="metadata"
        src="${esc(m.url)}" style="width:100%"></${tag}>
      <div class="actions" style="margin-top:10px">
        <a class="btn small" href="${esc(m.url)}" download="${esc(m.name)}">下载</a>
        <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
      </div>`);
    return;
  }
  window.open(m.url, "_blank", "noopener");
}
function openArtifact(url, name){
  if(!url) return;
  if(String(url).includes(".pdf") || String(name).toLowerCase().endsWith(".pdf")){
    openPdf(url, name); return;
  }
  openDrawer(name, `<div class="empty">加载中…</div>`);
  fetch(url).then(r=>r.text()).then(text=>{
    openDrawer(name, `<div class="md">${mdToHtml(text)}</div>`);
    renderMath($("#drawer-body"));
  }).catch(err=>openDrawer(name, `<div class="empty">${esc(err.message)}</div>`));
}

/* ---------- Note Studio ---------- */
function showStudioGuide(data){
  const message = (data && data.message) || "Note Studio 暂时不可用。";
  const help = (data && data.help) ||
    "如果已安装 Note Studio，请把它放在本工作台同级目录；也可以直接在空间里导入 PDF / Markdown 资料。";
  const url = data && data.url ? String(data.url) : "";
  showModal("打开 Note Studio", `
    <p>${esc(message)}</p>
    <p class="meta" style="margin-top:8px">${esc(help)}</p>
    <div class="actions">
      ${url ? `<a class="btn" href="${esc(url)}" target="_blank" rel="noreferrer">打开 Note Studio</a>` : ""}
      <button class="btn primary" id="studio-retry">重试</button>
      <button class="btn" id="studio-spaces">去空间导入资料</button>
    </div>`);
  const retry = $("#studio-retry");
  if(retry) retry.onclick = ()=>{ closeModal(); openStudio(); };
  const spaces = $("#studio-spaces");
  if(spaces) spaces.onclick = ()=>{ closeModal(); switchTab("spaces"); };
}
async function openStudio(btn){
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在唤醒 Note Studio…"; }
  let win = null;
  try{
    win = window.open("about:blank", "_blank");
    if(win){ win.document.write("<p style='font-family:sans-serif;padding:24px;color:#334155'>正在启动 Note Studio…</p>"); }
  }catch(e){ win = null; }
  try{
    const data = await api("/api/v1/studio/open", {method:"POST", body:"{}"});
    if(data.ready && data.url){
      if(win){ try{ win.location.replace(data.url); }catch(e){ window.open(data.url, "_blank", "noopener"); } }
      else { window.open(data.url, "_blank", "noopener"); }
      toast("Note Studio 已就绪");
    }else{
      if(win){ try{ win.close(); }catch(e){} }
      showStudioGuide(data);
    }
  }catch(err){
    if(win){ try{ win.close(); }catch(e){} }
    showStudioGuide({message:"Note Studio 暂时无法启动：" + err.message, status:"error"});
  }finally{
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}

/* ---------- 插件中心 / 动态导航 ---------- */
async function refreshPlugins(probe, rebuild){
  const data = await api("/api/plugins" + (probe ? "" : "?probe=0"));
  PLUGIN_META = data;
  LOCAL_CLIENT = data.local !== false;
  if(rebuild) rebuildNav();
  renderAffairsShortcuts();
  applyDeviceBridgeState();
  scheduleNavOverflow();
  if(TABLET_LAYOUT) loadTabletWorkspace();
  return data;
}
function loadScript(src){
  if(TAB_SCRIPTS[src]) return TAB_SCRIPTS[src];
  TAB_SCRIPTS[src] = new Promise((resolve, reject)=>{
    const tag = document.createElement("script");
    tag.src = src;
    tag.onload = ()=>resolve();
    tag.onerror = ()=>reject(new Error("脚本加载失败：" + src));
    document.head.appendChild(tag);
  });
  return TAB_SCRIPTS[src];
}
function setTabBadge(tabId, count){
  const n = Math.max(0, Math.floor(Number(count || 0)));
  const meta = (PLUGIN_META.nav_tabs || []).find(item=>item.id === tabId);
  if(meta) meta.badge = n;
  const btn = Array.from(document.querySelectorAll("#tabs .tab"))
    .find(el=>el.dataset.tab === tabId);
  if(!btn) return;
  let node = btn.querySelector(".tab-unread");
  if(!n){ if(node) node.remove(); scheduleNavOverflow(); return; }
  if(!node){
    node = document.createElement("span");
    node.className = "tab-unread";
    btn.appendChild(node);
  }
  node.textContent = n > 99 ? "99+" : String(n);
  scheduleNavOverflow();
}
function renderTabBadge(tab){
  const n = Math.max(0, Math.floor(Number((tab && tab.badge) || 0)));
  return n > 99 ? `<span class="tab-unread">99+</span>`
    : n > 0 ? `<span class="tab-unread">${n}</span>` : "";
}
const NAV_PRIORITY = {today:0,spaces:1,notes:2,recall:3,exam:4,affairs:5,info_feed:6,board:7,clips:8,snooker:9};
function navOrderOf(tabId){
  return Object.prototype.hasOwnProperty.call(NAV_PRIORITY, tabId) ? NAV_PRIORITY[tabId] : 50;
}
function rebuildNav(){
  $$("#tabs .tab[data-plugin-id]").forEach(el=>el.remove());
  $$("main > .panel[data-plugin-id]").forEach(el=>el.remove());
  const orderedPlugins = (PLUGIN_META.nav_tabs || []).slice().sort((a, b)=>
    navOrderOf(a && a.id) - navOrderOf(b && b.id));
  orderedPlugins.forEach(tab=>{
    const btn = document.createElement("button");
    btn.className = "tab";
    btn.dataset.tab = tab.id;
    btn.dataset.pluginId = tab.plugin_id;
    btn.innerHTML = `${tab.icon?`<span class="tab-icon">${esc(tab.icon)}</span>`:""}${esc(tab.label)}${renderTabBadge(tab)}`;
    btn.onclick = ()=>switchTab(tab.id);
    const tabsEl = $("#tabs");
    const moreAnchor = $("#nav-more");
    if(tabsEl){
      const existing = Array.from(tabsEl.querySelectorAll(".tab"));
      const myOrder = navOrderOf(tab.id);
      const insertBeforeEl = existing.find(el=>navOrderOf(el.dataset.tab) > myOrder) || moreAnchor;
      if(insertBeforeEl) tabsEl.insertBefore(btn, insertBeforeEl);
      else tabsEl.appendChild(btn);
    }
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "tab-" + tab.id;
    panel.dataset.pluginId = tab.plugin_id;
    $("main").appendChild(panel);
  });
  const active = document.querySelector("#tabs .tab.active");
  if(active && !BASE_TABS[active.dataset.tab] &&
     !(PLUGIN_META.nav_tabs||[]).some(t=>t.id===active.dataset.tab)){
    switchTab("today");
  }
  scheduleNavOverflow();
}
async function openPluginCenter(activeTab){
  activeTab = activeTab === "market" ? "market" : "installed";
  let data;
  try{ data = await refreshPlugins(true, true); }
  catch(err){ toast("读取插件列表失败：" + err.message); return; }
  showModal("插件中心", `
    <div class="pm-tabs">
      <button class="pm-tab ${activeTab==="installed"?"active":""}" data-ptab="installed">已安装</button>
      <button class="pm-tab ${activeTab==="market"?"active":""}" data-ptab="market">插件市场</button>
    </div>
    <div id="pm-body"></div>`);
  $$("#modal-body [data-ptab]").forEach(btn=>{
    btn.onclick = ()=>openPluginCenter(btn.dataset.ptab);
  });
  const body = $("#pm-body");
  if(activeTab === "market"){ await renderMarketTab(body); }
  else { renderInstalledTab(body, data); }
}
function pluginStatusBadge(plugin){
  if(plugin.error) return badge("red","加载异常");
  return plugin.enabled ? badge("green","已启用") : badge("slate","已停用");
}
function renderInstalledTab(body, data){
  const rows = (data.plugins || []).map(plugin=>`
    <div class="plugin-row">
      <div class="plugin-main">
        <div><b>${esc(plugin.name)}</b>${plugin.version?" "+badge("slate","v"+esc(plugin.version)):""}
          ${pluginStatusBadge(plugin)}
          ${plugin.broken?badge("amber","清单异常"):""}
          ${plugin.auto_enabled?badge("blue","旧数据自动启用"):""}</div>
        <div class="meta">${esc(plugin.description||"")}</div>
        ${plugin.error?`<div class="meta" style="color:var(--red)">${esc(plugin.error)}</div>`:""}
      </div>
      <div class="actions">
        ${plugin.enabled && plugin.settings && plugin.settings.render
          && !(plugin.id === "device_bridge" && !LOCAL_CLIENT)
          ? `<button class="btn small" data-plugin-settings="${esc(plugin.id)}">配置</button>` : ""}
        ${plugin.broken?"":`<button class="btn ${plugin.enabled?"":"primary"} small"
          data-plugin-toggle="${esc(plugin.id)}">${plugin.enabled?"停用":"启用"}</button>`}
        <button class="btn ghost small" data-plugin-uninstall="${esc(plugin.id)}">卸载</button>
      </div>
    </div>`).join("");
  const studio = data.studio || {};
  const studioBadge = studio.ready === true ? badge("green","已连接")
    : studio.ready === false ? badge("slate","未连接") : badge("slate","未探测");
  body.innerHTML = `
    <p class="sub">已安装 ${(data.plugins||[]).length} 个插件 · 外部伴生引擎 1 个。
      启停立即生效；卸载只删除代码，不会删除任何数据。</p>
    <div class="plugin-list">
      ${rows || '<div class="empty">还没有安装任何插件；到「插件市场」挑选模块，或通过仓库 URL 安装。</div>'}
      <div class="plugin-row">
        <div class="plugin-main">
          <div><b>Note Studio</b> ${badge("violet","外部引擎")} ${studioBadge}</div>
          <div class="meta">讲义 / 笔记生成器，本机离线运行、实时探测；生成完成后可把 PDF、Markdown 与笔记推送到空间。</div>
        </div>
        <div class="actions"><button class="btn small" data-studio-open="1">打开 / 唤醒</button></div>
      </div>
    </div>`;
  body.querySelectorAll("[data-plugin-toggle]").forEach(btn=>{
    btn.onclick = ()=>togglePlugin(btn.dataset.pluginToggle, btn);
  });
  body.querySelectorAll("[data-plugin-uninstall]").forEach(btn=>{
    btn.onclick = ()=>uninstallPlugin(btn.dataset.pluginUninstall, btn);
  });
  body.querySelectorAll("[data-plugin-settings]").forEach(btn=>{
    btn.onclick = ()=>openPluginSettings(btn.dataset.pluginSettings);
  });
  const studioBtn = body.querySelector("[data-studio-open]");
  if(studioBtn) studioBtn.onclick = ()=>openStudio(studioBtn);
}
async function uninstallPlugin(pluginId, btn){
  if(!window.confirm(`卸载插件 ${pluginId}？只会删除插件代码，不会删除任何数据（plugin_data/、clips/、habits/ 等都会保留）。`)) return;
  if(btn){ btn.disabled = true; btn.textContent = "卸载中…"; }
  try{
    await api("/api/v1/plugins/uninstall",
      {method:"POST", body:JSON.stringify({id:pluginId})});
    await refreshPlugins(true, true);
    const active = document.querySelector("#tabs .tab.active");
    if(active && !BASE_TABS[active.dataset.tab] &&
       !(PLUGIN_META.nav_tabs||[]).some(t=>t.id===active.dataset.tab)){
      switchTab("today");
    }
    loadToday();
    toast("插件已卸载，用户数据保持不变");
    openPluginCenter("installed");
  }catch(err){
    toast("卸载失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "卸载"; }
  }
}
async function renderMarketTab(body){
  body.innerHTML = `<div class="empty">正在读取插件市场…</div>`;
  let catalog;
  try{ catalog = await loadCatalog(); }
  catch(err){ body.innerHTML = `<div class="empty">读取插件市场失败：${esc(err.message)}</div>`; return; }
  const entries = catalog.plugins || [];
  const categories = Array.from(new Set(entries.map(item=>item.category)));
  body.innerHTML = `
    <div class="pm-toolbar">
      <select id="market-cat"><option value="">全部类别</option>
        ${categories.map(cat=>`<option value="${esc(cat)}">${esc(CATEGORY_LABELS[cat]||cat)}</option>`).join("")}
      </select>
      <select id="market-src">
        <option value="">全部来源</option>
        <option value="official">官方</option>
        <option value="third">社区</option>
      </select>
      <span class="spacer" style="flex:1"></span>
      <button class="btn small" id="market-url-toggle">+ 通过仓库 URL 安装</button>
    </div>
    <div class="pm-warn">社区插件由第三方维护：收录不代表官方背书，不保证适配性与安全性；安装前请自行审阅代码并备份数据。</div>
    <div class="plugin-list" id="market-list"></div>
    <div id="market-url-form"></div>`;
  const list = body.querySelector("#market-list");
  const paint = ()=>{
    const cat = body.querySelector("#market-cat").value;
    const src = body.querySelector("#market-src").value;
    const rows = entries.filter(entry=>
      (!cat || entry.category === cat) &&
      (!src || (src === "official"
        ? entry.source_type === "official"
        : entry.source_type !== "official")));
    list.innerHTML = rows.length ? rows.map(entry=>`
      <div class="market-row">
        <div class="market-main">
          <div><b>${esc(entry.name)}</b> ${pluginSourceBadge(entry)}
            ${badge("slate","v"+esc(entry.version))}
            ${entry.verified?badge("blue","已验证适配"):badge("amber","社区来源")}</div>
          <div class="meta">${esc(CATEGORY_LABELS[entry.category]||entry.category)} · 来源：${esc(sourceText(entry.source_type))}</div>
          <p class="meta">${esc(entry.description||"")}</p>
          ${entry.error?`<div class="meta" style="color:var(--red)">${esc(entry.error)}</div>`:""}
        </div>
        <div class="market-actions">
          ${entry.installed
            ? (entry.enabled
              ? badge("green","已安装 · 已启用")
              : `${badge("slate","已安装 · 已停用")} <button class="btn primary small" data-market-enable="${esc(entry.id)}">启用</button>`)
            : `<button class="btn primary small" data-market-install="${esc(entry.id)}">安装并启用</button>`}
        </div>
      </div>`).join("") : `<div class="empty">没有符合筛选条件的插件。</div>`;
    list.querySelectorAll("[data-market-install]").forEach(btn=>{
      btn.onclick = ()=>installFromMarket(btn.dataset.marketInstall, btn);
    });
    list.querySelectorAll("[data-market-enable]").forEach(btn=>{
      btn.onclick = ()=>enableFromMarket(btn.dataset.marketEnable, btn);
    });
  };
  body.querySelector("#market-cat").onchange = paint;
  body.querySelector("#market-src").onchange = paint;
  const urlForm = body.querySelector("#market-url-form");
  body.querySelector("#market-url-toggle").onclick = ()=>{
    if(urlForm.innerHTML){ urlForm.innerHTML = ""; return; }
    urlForm.innerHTML = `
      <div class="url-form">
        <div class="field"><label>GitHub 仓库或 ZIP 地址</label>
          <input id="market-repo-url"
            placeholder="https://github.com/&lt;owner&gt;/&lt;repo&gt; 或 https://…/plugin.zip"></div>
        <div class="grid3">
          <div class="field"><label>分支 / 标签（可选，默认 main）</label>
            <input id="market-repo-ref" placeholder="main"></div>
          <div class="field"><label>子目录（可选）</label>
            <input id="market-repo-subdir" placeholder="plugins/demo"></div>
          <div class="field"><label>&nbsp;</label>
            <button class="btn primary" id="market-url-install">安装</button></div>
        </div>
        <p class="meta">不保证适配性与安全性；安装前会校验 plugin.json 与 host_api，并拦截路径穿越。</p>
      </div>`;
    urlForm.querySelector("#market-url-install").onclick = ()=>installFromUrl(urlForm);
  };
  paint();
}
async function installFromMarket(pluginId, btn){
  if(btn){ btn.disabled = true; btn.textContent = "安装中…"; }
  try{
    const result = await api("/api/v1/plugins/install",
      {method:"POST", body:JSON.stringify({ids:[pluginId]})});
    const failed = (result.results||[]).find(item=>!item.ok);
    if(failed) throw new Error(failed.error || "安装失败");
    await refreshPlugins(true, true);
    loadToday();
    toast("插件已安装并启用");
    openPluginCenter("market");
  }catch(err){
    toast("安装失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "安装并启用"; }
  }
}
async function enableFromMarket(pluginId, btn){
  if(btn){ btn.disabled = true; btn.textContent = "启用中…"; }
  try{
    await api("/api/plugins/" + encodeURIComponent(pluginId) + "/toggle",
      {method:"POST", body:"{}"});
    await refreshPlugins(true, true);
    loadToday();
    toast("插件已启用");
    openPluginCenter("market");
  }catch(err){
    toast("启用失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "启用"; }
  }
}
async function installFromUrl(form){
  const url = (form.querySelector("#market-repo-url").value || "").trim();
  if(!url){ toast("请填写 GitHub 仓库或 ZIP 地址"); return; }
  const btn = form.querySelector("#market-url-install");
  btn.disabled = true; btn.textContent = "安装中…";
  try{
    const result = await api("/api/v1/plugins/install",{method:"POST",
      body:JSON.stringify({repo_url: url,
        ref: (form.querySelector("#market-repo-ref").value || "").trim(),
        subdir: (form.querySelector("#market-repo-subdir").value || "").trim()})});
    const failed = (result.results||[]).find(item=>!item.ok);
    if(failed) throw new Error(failed.error || "安装失败");
    await refreshPlugins(true, true);
    loadToday();
    toast("社区插件已安装并启用");
    openPluginCenter("market");
  }catch(err){
    toast("安装失败：" + err.message);
    btn.disabled = false; btn.textContent = "安装";
  }
}
/* ---------- 首次启动向导 ---------- */
const CATEGORY_LABELS = {study:"学习", life:"生活", capture:"灵感收集",
  productivity:"效率", information:"资讯", other:"其他"};
const SOURCE_LABELS = {official:"官方", github:"社区仓库", zip:"社区 ZIP"};
function sourceText(sourceType){ return SOURCE_LABELS[sourceType] || sourceType || "社区"; }
function pluginSourceBadge(entry){
  return entry.source_type === "official" ? badge("green","官方")
    : badge("violet","社区");
}
async function loadCatalog(){
  const data = await api("/api/v1/plugins/catalog");
  return data.catalog || {plugins: []};
}

/* ---------- AI 助手配置表单（首启向导 / 全局设置共用） ---------- */
const LLM_MODE_TIPS = {
  off:"零依赖纯斜杠指令模式；随时可在「设置」里再启用。",
  http:"标准 OpenAI 兼容 /chat/completions；本地 Ollama 填 http://localhost:11434/v1。",
  cli:"任意可执行命令：完整提示词走 stdin，或在命令里写 {prompt} 占位符。"
};
function splitLlmCommand(text){
  const out=[]; let cur=""; let quote="";
  for(const ch of String(text||"")){
    if(quote){ if(ch===quote){ quote=""; } else { cur+=ch; } }
    else if(ch==='"'||ch==="'"){ quote=ch; }
    else if(/\s/.test(ch)){ if(cur){ out.push(cur); cur=""; } }
    else cur+=ch;
  }
  if(cur) out.push(cur);
  return out;
}
function llmFormHtml(prefix, cfg){
  cfg = cfg || {};
  const http = cfg.http || {};
  const cli = cfg.cli || {};
  const current = cfg.enabled ? (cfg.mode || "http") : "off";
  const shownMode = current === "off" ? (cfg.mode || "http") : current;
  const command = Array.isArray(cli.command) ? cli.command.join(" ") : (cli.command || "");
  const hasKey = Boolean(http.has_api_key);
  const radio = (value,label,tip)=>`
    <label class="block"><input type="radio" name="${prefix}-llm-mode" value="${value}"
      ${current===value?"checked":""}> <b>${esc(label)}</b>
      <span class="meta" style="margin-left:6px">${esc(tip)}</span></label>`;
  return `<div class="llm-form" id="${prefix}-llm-form" data-mode="${esc(shownMode)}"
      data-has-key="${hasKey?"1":"0"}">
    <div><b>自然语言 AI 助手</b><span class="meta" style="margin-left:8px">
      选好后可先测试连通性，再保存。</span></div>
    ${radio("off","1. 暂不启用","零依赖纯指令 / 极简笔记管理模式（默认）")}
    ${radio("http","2. 接入 HTTP API","云端兼容接口或本地 Ollama")}
    <div class="llm-fields" data-llm-fields="http" ${shownMode==="http"?"":"hidden"}>
      <input type="text" data-llm="base_url" value="${esc(http.base_url||"")}"
        placeholder="Base URL，如 https://api.example.com/v1 或 http://localhost:11434/v1">
      <input type="password" data-llm="api_key" value=""
        placeholder="${hasKey?"已配置密钥，留空表示保持不变":"API Key（本地 Ollama 可留空）"}">
      <input type="text" data-llm="model" value="${esc(http.model||"")}"
        placeholder="模型名，如 gpt-4o-mini / qwen2.5 / llama3.1">
    </div>
    ${radio("cli","3. 接入本机 CLI 命令","读取本机 CLI 的标准输出")}
    <div class="llm-fields" data-llm-fields="cli" ${shownMode==="cli"?"":"hidden"}>
      <input type="text" data-llm="command" value="${esc(command)}"
        placeholder="命令模板，如 my-llm-cli --model demo（可写 {prompt} 占位符）">
      <input type="number" data-llm="timeout" value="${esc(cli.timeout||60)}"
        placeholder="超时秒数（默认 60）">
    </div>
    <input type="text" data-llm="persona" value="${esc(cfg.persona||"")}"
      placeholder="助手说话风格（可选），如：简洁直接，像靠谱的同学">
    <label class="meta"><input type="checkbox" data-llm="confirm_writes"
      ${cfg.confirm_writes===false?"":"checked"}> 高危写入需要二次确认（默认开启）</label>
    <div class="actions"><button class="btn small" type="button" data-llm-test="${prefix}">
      测试连接</button><span class="llm-result" data-llm-result="${prefix}"></span></div>
  </div>`;
}
function bindLlmForm(prefix){
  const box = document.getElementById(prefix+"-llm-form");
  if(!box) return;
  const sync = ()=>{
    const mode = (box.querySelector(`input[name="${prefix}-llm-mode"]:checked`)||{}).value || "off";
    if(mode !== "off") box.dataset.mode = mode;
    box.querySelectorAll("[data-llm-fields]").forEach(field=>{
      field.hidden = field.getAttribute("data-llm-fields") !== mode;
    });
  };
  box.querySelectorAll(`input[name="${prefix}-llm-mode"]`).forEach(radio=>{
    radio.onchange = sync;
  });
  const testBtn = box.querySelector(`[data-llm-test="${prefix}"]`);
  if(testBtn) testBtn.onclick = ()=>testLlmForm(prefix);
  sync();
}
function readLlmForm(prefix){
  const box = document.getElementById(prefix+"-llm-form");
  if(!box) return null;
  const mode = (box.querySelector(`input[name="${prefix}-llm-mode"]:checked`)||{}).value || "off";
  const value = key=>{
    const node = box.querySelector(`[data-llm="${key}"]`);
    return node ? String(node.value||"").trim() : "";
  };
  const keyField = value("api_key");
  const cfg = {
    enabled: mode !== "off",
    mode: mode === "off" ? (box.dataset.mode || "cli") : mode,
    persona: value("persona"),
    confirm_writes: Boolean(box.querySelector('[data-llm="confirm_writes"]').checked),
    http: {
      base_url: value("base_url"),
      api_key: keyField,
      keep_api_key: !keyField && box.dataset.hasKey === "1",
      model: value("model")
    },
    cli: {
      command: splitLlmCommand(value("command")),
      timeout: Number(value("timeout")) || 60
    }
  };
  return cfg;
}
async function testLlmForm(prefix){
  const box = document.getElementById(prefix+"-llm-form");
  const result = box && box.querySelector(`[data-llm-result="${prefix}"]`);
  const cfg = readLlmForm(prefix);
  if(!box || !cfg) return;
  if(result){ result.textContent = "正在测试…"; result.style.color = "var(--muted)"; }
  try{
    const data = await api("/api/llm/test",{method:"POST",
      body:JSON.stringify({llm:cfg})});
    if(result){
      result.textContent = data.ok
        ? `连接成功（${data.mode} · ${data.elapsed_ms}ms）：${String(data.reply||"").slice(0,60)}`
        : `连接失败：${data.error || "未知错误"}`;
      result.style.color = data.ok ? "var(--green)" : "var(--red)";
    }
  }catch(err){
    if(result){ result.textContent = "连接失败：" + err.message; result.style.color = "var(--red)"; }
  }
}
async function saveLlmForm(prefix){
  const cfg = readLlmForm(prefix);
  if(!cfg) return null;
  return api("/api/llm/config",{method:"POST",body:JSON.stringify({llm:cfg})});
}
function settingsPairingHtml(network){
  if(!network) return `<div class="meta">未能读取多端配对信息（仅运行工作台的电脑本机可查看二维码）。</div>`;
  const endpoints = network.endpoints || [];
  const qr = network.qr_svg
    ? `<div class="db-qr" style="width:160px;flex:none;background:#fff;border:1px solid var(--line);border-radius:12px;padding:7px">${network.qr_svg}</div>`
    : `<div class="empty" style="font-size:12px;width:160px">二维码暂不可用，请复制链接</div>`;
  return `<div class="db-pair" style="align-items:flex-start;margin-top:8px">
      ${qr}
      <div class="db-pair-main">
        <div class="row" style="display:flex;gap:6px;flex-wrap:wrap">${badge("green","多链路配对二维码")}${network.quick_tunnel_suppressed ? badge("blue","固定域名隧道优先") : ""}</div>
        <code class="db-url" id="settings-pairing-url">${esc(network.pairing_url || "")}</code>
        <div class="actions">
          <button class="btn small" id="settings-copy-pairing" type="button">复制配对链接</button>
          <button class="btn small" id="settings-rotate-token" type="button">轮换访问密钥</button>
          ${rotationGraceSelect('id="settings-grace"', network)}
        </div>
        <div class="meta">共 ${endpoints.length} 条链路（局域网 → Tailscale → 固定域名 → 临时隧道），扫码自动切换。轮换后旧访问密钥在所选宽限期内仍有效，到期后已配对设备需重新扫码/输入新配对码；选择“立即失效”则旧密钥立刻失效。</div>
        ${network.token_grace_active ? `<div class="db-warn">旧访问密钥宽限中，至 ${esc(network.grace_until_at || "")} 自动失效；到期后已配对设备需重新扫码/输入新配对码。</div>` : ""}
      </div>
    </div>`;
}
function channelSettingsHtml(network){
  return `<div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">
    <h3 style="font-size:14px;margin-bottom:6px">多端伴侣 · 手机访问 / 配对码</h3>
    ${settingsPairingHtml(network)}
    <div class="actions" style="margin-top:8px">
      <button class="btn small" id="settings-bind-code" type="button">生成通道绑定码</button>
      <button class="btn small" id="settings-open-pairing" type="button">打开完整配对面板</button>
    </div>
    <div id="settings-bind-result" class="meta" style="margin-top:8px"></div>
  </div>
  <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">
    <h3 style="font-size:14px;margin-bottom:6px">消息通道</h3>
    <p class="sub">6 位通道绑定码 5 分钟内有效：在飞书 / Telegram / 邮件 / 微信任意通道发送 <code>/bind 码</code> 即把该发送人写入白名单。手机锁屏通知需在 .env 配置 VAPID 密钥并开启 PWA。</p>
    <div class="actions" style="margin-top:8px">
      <button class="btn small" id="settings-push-enable" type="button">开启手机锁屏通知</button>
    </div>
    <div id="settings-push-status" class="meta" style="margin-top:4px"></div>
  </div>`;
}
function bindChannelSettings(){
  const bindBtn = $("#settings-bind-code");
  if(bindBtn) bindBtn.onclick = ()=>requestChannelBindCode(
    document.querySelector("#modal-body") || document, bindBtn);
  const copyPairing = $("#settings-copy-pairing");
  if(copyPairing) copyPairing.onclick = ()=>{
    const node = $("#settings-pairing-url");
    copyPlainText(node ? node.textContent : "", "配对链接");
  };
  const openPairing = $("#settings-open-pairing");
  if(openPairing) openPairing.onclick = ()=>openPairingModal();
  const rotateBtn = $("#settings-rotate-token");
  if(rotateBtn) rotateBtn.onclick = async ()=>{
    const graceEl = $("#settings-grace");
    rotateBtn.disabled = true;
    const result = await rotateAccessTokenFromUi(
      graceEl ? graceEl.value : 0,
      ()=>{ if(document.body.contains(rotateBtn)) openPairingModal(); });
    if(!result) rotateBtn.disabled = false;
  };
  const pushBtn = $("#settings-push-enable");
  if(pushBtn) pushBtn.onclick = async ()=>{
    const statusEl = $("#settings-push-status");
    const setStatus = text=>{ if(statusEl) statusEl.textContent = text; };
    try{
      setStatus("正在检查推送支持…");
      if(!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window))
        throw new Error("当前浏览器不支持 Web Push（需要 HTTPS / localhost 安全上下文）");
      const keyData = await api("/api/bridge/web-push/key");
      if(!keyData.key)
        throw new Error("电脑端尚未配置 VAPID 密钥；请在 .env 写入 VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY 后在电脑端刷新通道状态");
      const permission = await Notification.requestPermission();
      if(permission !== "granted") throw new Error("未授予通知权限");
      let registration = await navigator.serviceWorker.getRegistration();
      if(!registration){
        registration = await navigator.serviceWorker.register("/sw.js");
      }
      await Promise.race([navigator.serviceWorker.ready,
        new Promise((_, rej)=>setTimeout(()=>rej(new Error("Service Worker 尚未就绪")), 6000))]);
      let padded = keyData.key.replace(/-/g,"+").replace(/_/g,"/");
      while(padded.length % 4) padded += "=";
      const raw = atob(padded);
      const keyBytes = new Uint8Array(raw.length);
      for(let i = 0; i < raw.length; i++) keyBytes[i] = raw.charCodeAt(i);
      let subscription = await registration.pushManager.getSubscription();
      if(!subscription){
        subscription = await registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: keyBytes});
      }
      const result = await api("/api/bridge/web-push/subscribe", {method:"POST",
        body: JSON.stringify({subscription: subscription.toJSON()})});
      setStatus("已开启：锁屏通知将直达本设备（订阅总数 " + result.count + "）");
      toast("已开启手机锁屏通知");
    }catch(err){ setStatus(err.message); toast(err.message); }
  };
}
$("#settings-toggle").onclick = async ()=>{
  let payload = {llm:{}};
  let network = null;
  let heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback();
  try{ payload = await api("/api/llm/config"); }catch(err){ /* 配置读取失败时用空表单 */ }
  try{ network = await loadPairingNetwork(); }catch(err){ network = null; }
  try{ heartbeats = await loadDaemonHeartbeats(); }
  catch(err){ heartbeats = DAEMON_HEARTBEATS || daemonHeartbeatFallback(); }
  showModal("设置 · AI 助手与消息通道", `
    <p class="sub">自然语言助手直接复用 8766 网关的多轮对话与确认机制；不启用时保持零依赖纯指令模式。</p>
    ${llmFormHtml("settings", payload.llm || {})}
    <div class="actions" style="margin-top:12px">
      <button class="btn primary" id="settings-llm-save">保存设置</button>
      <span class="meta">保存后即时生效，无需重启网关。</span>
    </div>
    ${daemonHeartbeatsHtml(heartbeats)}
    ${channelSettingsHtml(network)}`);
  bindLlmForm("settings");
  bindChannelSettings();
  $("#settings-llm-save").onclick = async ()=>{
    try{
      await saveLlmForm("settings");
      toast("AI 助手设置已保存");
      closeModal();
    }catch(err){ toast(err.message); }
  };
};
async function maybeShowSetupWizard(){
  let status;
  try{ status = await api("/api/v1/setup/status"); }
  catch(err){ return; }
  const setup = status.setup || {};
  if(!setup.wizard_required) return;
  let catalog;
  try{ catalog = await loadCatalog(); }
  catch(err){ return; }
  showSetupWizard(catalog.plugins || []);
}
function showSetupWizard(entries){
  if($("#setup-mask") || !entries.length) return;
  const mask = document.createElement("div");
  mask.className = "setup-mask";
  mask.id = "setup-mask";
  mask.innerHTML = `<div class="setup-panel" role="dialog" aria-modal="true"
      aria-label="选择你的工作台模块">
    <div class="setup-kicker">首次启动 · 按需下载</div>
    <h2>选择你的工作台模块</h2>
    <p class="sub">所有模块都按需下载到本机，默认全不勾选；之后随时可以在「插件中心」安装、启用或卸载。社区插件不保证适配性与安全性。</p>
    ${llmFormHtml("setup", {})}
    <div class="setup-grid">
      ${entries.map(entry=>`
        <label class="setup-card" data-setup-card="${esc(entry.id)}">
          <input type="checkbox" value="${esc(entry.id)}">
          <div>
            <div><b>${esc(entry.name)}</b> ${pluginSourceBadge(entry)}
              ${badge("slate","v"+esc(entry.version))}</div>
            <div class="meta">${esc(CATEGORY_LABELS[entry.category]||entry.category)} · ${esc(sourceText(entry.source_type))}</div>
            <p>${esc(entry.description||"")}</p>
          </div>
        </label>`).join("")}
    </div>
    <div class="setup-actions">
      <button class="btn primary" id="setup-install">下载并启用所选模块</button>
      <button class="btn ghost" id="setup-skip">暂不下载，进入纯净底座</button>
      <span class="setup-note">不想安装任何模块时，请选择右侧按钮。</span>
    </div>
  </div>`;
  document.body.appendChild(mask);
  bindLlmForm("setup");
  mask.querySelectorAll("input[type=checkbox]").forEach(box=>{
    box.onchange = ()=>{
      const card = box.closest(".setup-card");
      if(card) card.classList.toggle("on", box.checked);
    };
  });
  mask.querySelector("#setup-skip").onclick = async ()=>{
    try{
      try{ await saveLlmForm("setup"); }
      catch(llmErr){ toast("AI 助手配置未保存：" + llmErr.message); }
      await api("/api/v1/setup/complete",
        {method:"POST", body:JSON.stringify({skipped:true})});
      toast("已进入纯净底座；随时可以在「插件中心」安装模块");
      mask.remove();
    }catch(err){ toast(err.message); }
  };
  mask.querySelector("#setup-install").onclick = async (event)=>{
    const btn = event.target;
    const ids = Array.from(mask.querySelectorAll("input:checked"))
      .map(box=>box.value);
    if(!ids.length){ toast("请先勾选要安装的模块，或选择纯净底座"); return; }
    btn.disabled = true; btn.textContent = "正在下载并启用…";
    try{
      try{ await saveLlmForm("setup"); }
      catch(llmErr){ toast("AI 助手配置未保存：" + llmErr.message); }
      const result = await api("/api/v1/plugins/install",
        {method:"POST", body:JSON.stringify({ids})});
      const failed = (result.results||[]).filter(item=>!item.ok);
      const okIds = ids.filter(id=>!failed.some(item=>item.id === id));
      await api("/api/v1/setup/complete",
        {method:"POST", body:JSON.stringify({skipped:false, installed: okIds})});
      if(failed.length){
        toast("部分模块安装失败：" + failed.map(item=>item.id + "：" + item.error).join("；"));
      }else{
        toast("模块已安装并启用");
      }
      mask.remove();
      await refreshPlugins(true, true);
      loadToday();
    }catch(err){
      toast("安装失败：" + err.message);
      btn.disabled = false; btn.textContent = "下载并启用所选模块";
    }
  };
}
async function togglePlugin(pluginId, btn){
  if(btn){ btn.disabled = true; btn.textContent = "切换中…"; }
  try{
    const data = await api("/api/plugins/" + encodeURIComponent(pluginId) + "/toggle",
      {method:"POST", body:"{}"});
    await refreshPlugins(false, true);
    toast(data.plugin && data.plugin.enabled ? "插件已启用" : "插件已停用");
    const active = document.querySelector("#tabs .tab.active");
    if(active && !BASE_TABS[active.dataset.tab] &&
       !(PLUGIN_META.nav_tabs||[]).some(t=>t.id===active.dataset.tab)){
      switchTab("today");
    }
    loadToday();
    openPluginCenter();
  }catch(err){
    toast("切换插件失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "重试"; }
  }
}

/* ---------- 事务视图：列表 / 日历（localStorage + hash 记忆） ---------- */
function affairsHash(){ return "#affairs" + (AFFAIRS_VIEW === "calendar" ? "/calendar" : ""); }
function readAffairsView(){
  const raw = String(location.hash || "").replace("#", "");
  if(raw === "affairs/calendar") return "calendar";
  try{
    const params = new URLSearchParams(location.search || "");
    const view = params.get("view");
    if(view === "calendar" || view === "list") return view;
  }catch(e){ /* 老浏览器不支持 URLSearchParams 时忽略 */ }
  try{
    if(localStorage.getItem("folioforge.affairs.view") === "calendar") return "calendar";
  }catch(e){ /* 隐私模式下 localStorage 不可用时保持默认 */ }
  return "list";
}
function applyAffairsChrome(){
  $$("#affairs-view-switch [data-affairs-view]").forEach(btn=>
    btn.classList.toggle("active", btn.dataset.affairsView === AFFAIRS_VIEW));
  const listMode = $("#affairs-list-mode");
  const calendarMode = $("#affairs-calendar-mode");
  if(listMode) listMode.style.display = AFFAIRS_VIEW === "list" ? "" : "none";
  if(calendarMode) calendarMode.style.display = AFFAIRS_VIEW === "calendar" ? "" : "none";
  const active = document.querySelector("#tabs .tab.active");
  if(active && active.dataset.tab === "affairs"){
    try{ history.replaceState(null, "", affairsHash()); }catch(e){}
  }
}
function setAffairsView(view, options){
  AFFAIRS_VIEW = view === "calendar" ? "calendar" : "list";
  try{ localStorage.setItem("folioforge.affairs.view", AFFAIRS_VIEW); }catch(e){}
  applyAffairsChrome();
  if(AFFAIRS_VIEW === "calendar"){
    mountAffairsCalendar(options || CALENDAR_MOUNT_OPTIONS || null);
    CALENDAR_MOUNT_OPTIONS = null;
  }else if(AFFAIRS_DATA){
    loadAffairs();
  }
}

/* ---------- 标签切换 ---------- */
const PLUGIN_ROUTE_INFO = {
  info_feed: {plugin:"info_feed", name:"资讯与公告聚合（Info Feed）",
    desc:"校园公告、院系通知与常用网页订阅会集中显示在这里，支持标为已读与一键转待办。"},
  notes: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"讲义阅读、合订本与笔记管理由「学习与考试」插件提供。"},
  recall: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"间隔复习、知识砖与每日冲刺由「学习与考试」插件提供。"},
  exam: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"模拟考试与错题练习由「学习与考试」插件提供。"},
  board: {plugin:"study_pack", name:"学习与考试（Study Pack）",
    desc:"知识砖看板与掌握度热力图由「学习与考试」插件提供。"},
};
function closePluginOverlays(){
  document.querySelectorAll(".if-modal-mask, .nt-modal-mask").forEach(el=>el.remove());
  try{ document.dispatchEvent(new CustomEvent("folioforge:tab-change")); }catch(err){}
}
function showPluginGuide(routeName){
  const info = PLUGIN_ROUTE_INFO[routeName];
  if(!info) return;
  closePluginOverlays();
  let panel = $("#tab-plugin-guide");
  if(!panel){
    panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "tab-plugin-guide";
    $("main").appendChild(panel);
  }
  $$("#tabs .tab").forEach(btn=>btn.classList.remove("active"));
  $$("main > .panel").forEach(el=>el.classList.toggle("active", el === panel));
  panel.innerHTML = `<div class="card"><div class="empty" style="padding:30px 16px">
    <div class="onboard-kicker">插件模块</div>
    <h2 style="margin:8px 0">${esc(info.name)}尚未启用</h2>
    <p>${esc(info.desc)}</p>
    <p class="meta">启用后即可在当前页面打开；你也可以随时在「插件中心」停用它。</p>
    <div class="empty-actions" style="justify-content:center">
      <button class="btn primary" type="button" data-enable-plugin-route="${esc(routeName)}">一键启用并打开</button>
      <button class="btn ghost" type="button" data-guide-today="1">返回概览</button>
    </div></div></div>`;
  const enableBtn = panel.querySelector("[data-enable-plugin-route]");
  if(enableBtn) enableBtn.onclick = ()=>enablePluginAndOpen(routeName, enableBtn);
  const backBtn = panel.querySelector("[data-guide-today]");
  if(backBtn) backBtn.onclick = ()=>switchTab("today");
  scheduleNavOverflow();
}
async function enablePluginAndOpen(routeName, btn){
  const info = PLUGIN_ROUTE_INFO[routeName];
  if(!info) return;
  if(btn){ btn.disabled = true; btn.textContent = "正在启用…"; }
  try{
    let catalog = null;
    try{ catalog = await loadCatalog(); }catch(err){ catalog = null; }
    const entry = catalog ? (catalog.plugins||[]).find(item=>item.id === info.plugin) : null;
    if(entry && entry.enabled){
      await refreshPlugins(true, true);
      switchTab(routeName);
      return;
    }
    if(entry && entry.installed){
      await api("/api/plugins/" + encodeURIComponent(info.plugin) + "/toggle",
        {method:"POST", body:"{}"});
    }else{
      const result = await api("/api/v1/plugins/install",
        {method:"POST", body:JSON.stringify({ids:[info.plugin]})});
      const failed = (result.results||[]).find(item=>!item.ok);
      if(failed) throw new Error(failed.error || "启用失败");
    }
    await refreshPlugins(true, true);
    try{ await loadSemesters(); }catch(err){}
    toast(info.name + "已启用");
    loadToday();
    switchTab(routeName);
  }catch(err){
    toast("启用失败：" + err.message);
    if(btn){ btn.disabled = false; btn.textContent = "一键启用并打开"; }
  }
}
function switchTab(name, options){
  options = options || {};
  const isBase = Boolean(BASE_TABS[name]);
  const pluginTab = (PLUGIN_META.nav_tabs||[]).find(tab=>tab.id === name);
  if(!isBase && !pluginTab){
    if(PLUGIN_ROUTE_INFO[name]){ showPluginGuide(name); return; }
    name = "today";
  }
  closePluginOverlays();
  $$("#tabs .tab").forEach(btn=>btn.classList.toggle("active",btn.dataset.tab===name));
  $$("main > .panel").forEach(panel=>panel.classList.toggle("active",panel.id==="tab-"+name));
  scheduleNavOverflow();
  let layout = "";
  try{ layout = new URLSearchParams(location.search || "").get("layout") || ""; }catch(e){}
  const search = layout ? ("?layout=" + encodeURIComponent(layout)) : "";
  const hash = name === "affairs" ? affairsHash() : "#"+name;
  try{ history.replaceState(null,"", search + hash); }catch(e){}
  syncMobileNav(name);
  if(options.skipFetch) return;
  if(BASE_TABS[name]){ BASE_TABS[name](); return; }
  loadPluginTab(name);
}
async function loadPluginTab(name){
  const tab = (PLUGIN_META.nav_tabs||[]).find(item=>item.id === name);
  if(!tab) return;
  const panel = $("#tab-" + name);
  if(!panel) return;
  if(!tab._loaded){
    if(!tab.render){
      panel.innerHTML = `<div class="card"><div class="empty">插件未声明渲染入口。</div></div>`;
      return;
    }
    try{
      const ver = pluginAssetVer(tab.plugin_version);
      await loadScript("/plugin-assets/" + tab.plugin_id + "/" + tab.render
                       + "?v=" + encodeURIComponent(ver));
      tab._loaded = true;
    }catch(err){
      panel.innerHTML = `<div class="card"><div class="empty">插件脚本加载失败：${esc(err.message)}</div></div>`;
      return;
    }
  }
  const render = TAB_RENDERERS[name];
  if(!render){
    panel.innerHTML = `<div class="card"><div class="empty">插件没有注册渲染函数：${esc(name)}</div></div>`;
    return;
  }
  try{ render(panel); }
  catch(err){ panel.innerHTML = `<div class="card"><div class="empty">${esc(err.message)}</div></div>`; }
}
$$("#tabs .tab").forEach(btn=>btn.onclick=()=>switchTab(btn.dataset.tab));

/* ---------- 新手引导 / 演示数据 ---------- */
async function syncWorkspaceAfterDemoChange(){
  try{
    await loadSemesters();
    SEMESTER.current = SEMESTER.active || SEMESTER.current;
    applySemesterChrome();
  }catch(err){ /* 学期接口不可用时保持当前值 */ }
  try{ await refreshPlugins(false, true); }catch(err){}
  try{ renderAssistantMeta(); }catch(err){}
  try{ await loadHealth(); }catch(err){}
  switchTab("today");
  await loadToday();
}
async function loadDemo(btn, kind){
  if(ONBOARDING_BUSY) return;
  ONBOARDING_BUSY = true;
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在写入演示数据…"; }
  try{
    const data = await api("/api/v1/onboarding/demo/load", {method:"POST",
      body: JSON.stringify(kind ? {kind} : {})});
    const label = kind === "study" ? "学习场景示例" : kind === "life" ? "生活场景示例" : "演示数据";
    toast(data.already ? "演示数据已经在工作区中" : label + "已加载");
    await syncWorkspaceAfterDemoChange();
  }catch(err){
    toast("加载演示数据失败：" + err.message);
  }finally{
    ONBOARDING_BUSY = false;
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}
async function clearDemo(btn){
  if(!window.confirm("清空演示空间及其中的资料与演示待办？你后来新建的空间和待办会保留。")) return;
  if(ONBOARDING_BUSY) return;
  ONBOARDING_BUSY = true;
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在清空演示数据…"; }
  try{
    const data = await api("/api/v1/onboarding/demo/clear", {method:"POST", body:"{}"});
    toast(data.status === "cleared" ? "演示数据已清空" : "当前没有演示数据");
    await syncWorkspaceAfterDemoChange();
  }catch(err){
    toast("清空演示数据失败：" + err.message);
  }finally{
    ONBOARDING_BUSY = false;
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}
async function openQuickModal(focus){
  if(focus === "ddl"){ openDdlQuickAdd(); return; }
  showModal("新建空间", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <h3>新建空间</h3>
        <div class="field"><label>空间名称</label>
          <input id="new-space-name" placeholder="例如：周末露营 / 个人网站改版"></div>
        <div class="field"><label>空间标识（可选）</label>
          <input id="new-space-slug" placeholder="留空自动生成 space-1"></div>
        <div class="field"><label>分类</label>
          <select id="new-space-category">
            <option value="">通用</option>
            <option value="life">生活</option>
            <option value="project">项目</option>
            <option value="work">工作</option>
            <option value="study">学习</option>
          </select></div>
        <div class="actions"><button class="btn primary" id="create-space-btn">创建空间</button></div>
      </section>
    </div>
    <p class="meta" style="margin-top:10px">创建空间后，可把 PDF / Markdown 资料放进空间的资料目录，或打开 Note Studio 生成结构化笔记。</p>`);
  const createSpace = $("#create-space-btn");
  createSpace.onclick = async ()=>{
    const name = $("#new-space-name").value.trim();
    if(!name){ toast("请填写空间名称"); $("#new-space-name").focus(); return; }
    createSpace.disabled = true; createSpace.textContent = "创建中…";
    try{
      const category = $("#new-space-category").value;
      const categoryLabels = {"":"通用", life:"生活", project:"项目", work:"工作", study:"学习"};
      const data = await api("/api/v1/onboarding/course", {method:"POST", body:JSON.stringify({
        name, slug:$("#new-space-slug").value.trim(),
        category, domain:categoryLabels[category] || ""})});
      closeModal();
      toast("空间已创建：" + data.course.name);
      switchTab("spaces");
      loadToday();
    }catch(err){
      toast("创建空间失败：" + err.message);
      createSpace.disabled = false; createSpace.textContent = "创建空间";
    }
  };
  setTimeout(()=>{ const target = $("#new-space-name"); if(target) target.focus(); }, 30);
}
function bindEmptyActions(root){
  (root || document).querySelectorAll("[data-empty]").forEach(btn=>{
    if(btn._bound) return;
    btn._bound = true;
    btn.onclick = ()=>{
      const kind = btn.dataset.empty;
      if(kind === "studio") openStudio(btn);
      else if(kind === "demo") loadDemo(btn);
      else if(kind === "demo-study" || kind === "switch-demo-study") loadDemo(btn, "study");
      else if(kind === "demo-life" || kind === "switch-demo-life") loadDemo(btn, "life");
      else if(kind === "upload") openUploadPicker();
      else if(kind === "bind-folder") openBindFolderModal("");
      else if(kind === "clear-demo") clearDemo(btn);
      else if(kind === "space") openQuickModal("space");
      else if(kind === "ddl") openQuickModal("ddl");
      else if(kind === "spaces") switchTab("spaces");
      else if(kind === "affairs") switchTab("affairs");
      else if(kind === "today") switchTab("today");
      else if(kind === "plugin-center") openPluginCenter();
      else if(kind === "enable-study"){
        const study = (PLUGIN_META.plugins||[]).find(item=>item.id === "study_pack");
        if(study) togglePlugin("study_pack", btn);
        else openPluginCenter("market");
      }
    };
  });
}
function renderOnboarding(overview){
  LAST_OVERVIEW = overview;
  const slot = $("#onboarding-slot");
  if(!slot) return;
  const demo = overview.demo || {};
  const empty = !(overview.spaces || []).length;
  ONBOARDING_ACTIVE = Boolean(empty && !demo.loaded);
  const study = (PLUGIN_META.plugins||[]).find(plugin=>plugin.id === "study_pack");
  const studyEnabled = Boolean(study && study.enabled);
  if(demo.loaded){
    const life = (demo.kind || "study") === "life";
    const switchKind = life ? "study" : "life";
    slot.innerHTML = `<div class="onboard-card demo-banner">
      <div><div class="onboard-kicker">演示数据</div>
        <h2>${life?"正在体验生活与项目演示空间":"正在体验学习演示空间"}</h2>
        <p>${life?"空间、资料、周期性待办与监控事件都是虚构样例；随时可以一键切换到学习场景，或清空回到干净工作区。":"课程、知识砖、资料、题库和待办都是虚构样例；随时可以一键切换到生活场景，或清空回到干净工作区。"}</p></div>
      <div class="onboard-actions">
        <button class="btn small" data-empty="spaces">继续探索</button>
        <button class="btn small" data-empty="switch-demo-${switchKind}">${life?"切换到学习场景示例":"切换到生活场景示例"}</button>
        <button class="btn ghost small" data-empty="clear-demo">清空演示数据</button>
      </div></div>`;
  }else if(empty){
    slot.innerHTML = `<div class="onboard-card">
      <div class="onboard-kicker">欢迎使用 FolioForge</div>
      <h2>三步打造你的个人事务与资料空间</h2>
      <p>所有数据都保存在本机；空间可以是生活计划、项目、工作或学习资料。</p>
      <div class="onboard-steps">
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">1</div><b>添加第一条待办</b></div>
          <p>DDL、日程与周期性琐事都从这里开始；完成后自动顺延下一期。</p>
          <button class="btn primary small" data-empty="ddl">添加待办</button>
        </div>
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">2</div><b>新建资料空间</b></div>
          <p>为生活、项目或工作建一个空间，把 PDF / Markdown / 音视频资料收进手风琴归档。</p>
          <button class="btn small" data-empty="space">新建空间</button>
        </div>
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">3</div><b>加载示例数据自主体验</b></div>
          <p>一键写入虚构样例，分别体验学习复习与日常生活两种完整工作流。</p>
          <div class="space-tools">
            <button class="btn small primary" data-empty="demo-study">加载学习场景示例</button>
            <button class="btn small" data-empty="demo-life">加载生活场景示例</button>
          </div>
        </div>
      </div>
      <div class="study-cta">
        <div>
          <b>需要备考刷题？</b>
          <span class="sub">知识砖看板、间隔复习、模拟考试与速查表都在 Study Pack 官方插件里，可在插件市场按需安装。</span>
        </div>
        <button class="btn ${studyEnabled?"":"primary"}" data-empty="enable-study"
          ${studyEnabled?"disabled":""}>${studyEnabled?"学习与考试插件已启用":"去插件市场安装学习插件（Study Pack）"}</button>
      </div></div>`;
  }else{
    slot.innerHTML = "";
  }
  bindEmptyActions(slot);
}

/* ---------- 轻量 Markdown 渲染（离线、无依赖） ---------- */
function mdInline(text){
  let out = esc(text);
  out = out.replace(/`([^`\n]+)`/g, (m,c)=>`<code>${c}</code>`);
  out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[^*])\*([^*\n]+)\*/g, (m,p,c)=>`${p}<em>${c}</em>`);
  out = out.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
  return out;
}
function mdToHtml(src){
  const lines = String(src || "").replace(/\r\n?/g,"\n").split("\n");
  const out = []; let i = 0;
  const isSep = s => /^\s*\|?\s*:?-{2,}/.test(s) && s.includes("|");
  const cells = s => s.split("|").map(x=>x.trim())
    .filter((x,idx,arr)=>!(idx===0&&x==="")&&!(idx===arr.length-1&&x===""));
  const rawTag = line => /^\s*<\/?(details|summary)\b/.test(line);
  const unescapeTags = html => html
    .replace(/&lt;(\/?)(details|summary)&gt;/g, "<$1$2>");
  while(i < lines.length){
    let line = lines[i];
    if(/^\s*```/.test(line)){
      const buf=[]; i++;
      while(i<lines.length && !/^\s*```/.test(lines[i])){buf.push(lines[i]); i++;}
      i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
    }
    if(/^\s*\$\$/.test(line)){
      const first = line.replace(/^\s*\$\$/, "");
      if(first.includes("$$")){
        out.push(`<div class="math-block">$$\n${esc(first.split("$$")[0])}\n$$</div>`);
        i++; continue;
      }
      const buf = [first];
      i++;
      while(i < lines.length){
        if(lines[i].includes("$$")){
          buf.push(lines[i].split("$$")[0]);
          i++; break;
        }
        buf.push(lines[i]); i++;
      }
      out.push(`<div class="math-block">$$\n${esc(buf.join("\n"))}\n$$</div>`);
      continue;
    }
    if(!line.trim()){ i++; continue; }
    if(rawTag(line)){ out.push(unescapeTags(esc(line))); i++; continue; }
    let m = line.match(/^(#{1,6})\s+(.*)$/);
    if(m){ const l=Math.min(m[1].length,4);
      out.push(`<h${l}>${mdInline(m[2])}</h${l}>`); i++; continue; }
    if(/^\s*(---+|\*\*\*+)\s*$/.test(line)){ out.push("<hr>"); i++; continue; }
    if(/^\s*>\s?/.test(line)){
      const buf=[];
      while(i<lines.length && /^\s*>\s?/.test(lines[i])){
        buf.push(lines[i].replace(/^\s*>\s?/,"")); i++; }
      out.push(`<blockquote>${buf.map(mdInline).join("<br>")}</blockquote>`); continue;
    }
    if(line.includes("|") && i+1<lines.length && isSep(lines[i+1])){
      const head = cells(line); i += 2; const rows=[];
      while(i<lines.length && lines[i].includes("|") && lines[i].trim()){
        rows.push(cells(lines[i])); i++; }
      out.push(`<div class="table-wrap"><table><thead><tr>${head.map(h=>`<th>${mdInline(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${mdInline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if(/^\s*([-*+]|\d+\.)\s+/.test(line)){
      const ordered = /^\s*\d+\./.test(line); const tag = ordered ? "ol" : "ul";
      const buf=[];
      while(i<lines.length && /^\s*([-*+]|\d+\.)\s+/.test(lines[i])){
        buf.push(lines[i].replace(/^\s*([-*+]|\d+\.)\s+/,"")); i++; }
      out.push(`<${tag}>${buf.map(x=>`<li>${mdInline(x)}</li>`).join("")}</${tag}>`); continue;
    }
    const buf=[];
    while(i<lines.length && lines[i].trim() &&
      !/^(#{1,6})\s|^\s*```|^\s*>|^\s*([-*+]|\d+\.)\s/.test(lines[i]) &&
      !rawTag(lines[i]) &&
      !(lines[i].includes("|") && i+1<lines.length && isSep(lines[i+1]))){
      buf.push(lines[i]); i++; }
    out.push(`<p>${mdInline(buf.join(" "))}</p>`);
  }
  return unescapeTags(out.join("\n"));
}

/* ---------- 讲义预览 ---------- */
async function openLecture(spec){
  const [course,stem] = String(spec||"").split("|");
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    let lecture = null;
    for(const space of SPACES){
      if(space.slug === course){
        lecture = (space.lectures||[]).find(item=>String(item.stem)===String(stem));
      }
    }
    const pdf = lecture && lecture.pdf;
    openDrawer(data.title+" · 笔记", `
      <div class="meta">${esc(data.date||"")} · ${esc(data.course)}</div>
      <div class="actions">${pdf?`<button class="btn small" id="lec-pdf">PDF 预览</button>`:""}</div>
      <div class="md" id="lecture-body"></div>`);
    const body = $("#lecture-body"); body.innerHTML = mdToHtml(data.markdown);
    renderMath(body);
    if(pdf) $("#lec-pdf").onclick=()=>openPdf(pdf.url, pdf.name);
  }catch(err){ toast(err.message); }
}
async function ensureLecture(det){
  if(det.dataset.loaded === "1") return;
  det.dataset.loaded = "1";
  const body = det.querySelector(".lec-body");
  const course = det.dataset.space, stem = det.dataset.stem;
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    const pdfBtn = det.querySelector("[data-pdf-url]");
    body.innerHTML = `<div class="lec-tools">${pdfBtn ? pdfBtn.outerHTML : ""}</div>
      <div class="md">${mdToHtml(data.markdown)}</div>`;
    body.querySelectorAll("[data-pdf-url]").forEach(btn=>{
      btn.onclick=()=>openPdf(btn.dataset.pdfUrl, btn.dataset.pdfTitle||"PDF 预览");
    });
    renderMath(body);
  }catch(err){
    det.dataset.loaded = "";
    body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

/* ---------- 概览 ---------- */
function notifyDdlChanged(source){
  try{
    document.dispatchEvent(new CustomEvent("folioforge:ddl-changed",
      {detail:{source: source || "host"}}));
  }catch(err){ /* 自定义事件不可用时静默降级 */ }
}
function markCompleteButtons(root, after){
  if(!root) return;
  root.querySelectorAll("button[data-complete]").forEach(btn=>{
    btn.onclick = async ()=>{
      const ddlId = Number(btn.dataset.complete);
      const title = btn.dataset.title ||
        ((btn.closest(".ddl-line,.ddl-card") || {}).querySelector
          ? (btn.closest(".ddl-line,.ddl-card").querySelector(".d-title") || {}).textContent || ""
          : "");
      btn.disabled = true;
      try{
        const data = await action("ddl.complete",{id:ddlId});
        const next = data && data.item && data.item.next;
        notifyDdlChanged("host");
        if(after) await after();
        const suffix = next ? "（下一期已顺延）" : "";
        toast(`已标记完成「${String(title || ("#" + ddlId)).trim()}」${suffix}`, {
          actionLabel: "撤销",
          duration: 5000,
          onAction: async ()=>{
            await action("ddl.reopen",{id:ddlId, next_id: next && next.id});
            notifyDdlChanged("host");
            if(after) await after();
            toast("已撤销，恢复为待办");
          }
        });
      }catch(err){ toast(err.message); btn.disabled = false; }
    };
  });
}
function markReopenButtons(root, after){
  if(!root) return;
  root.querySelectorAll("[data-reopen]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      btn.disabled = true;
      try{
        await action("ddl.reopen",{id:Number(btn.dataset.reopen)});
        notifyDdlChanged("host");
        if(after) await after();
        toast("已恢复为待办");
      }catch(err){ toast(err.message); btn.disabled = false; }
    };
  });
}
function ddlTone(item){
  const kind = String((item && item.kind) || "").trim().toLowerCase();
  if(kind === "notice") return "slate";
  const startText = String((item && item.start_at) || "").trim();
  const raw = kind === "event" && startText ? startText : String((item && item.due) || "");
  const due = new Date(raw.replace(" ", "T"));
  if(isNaN(due.getTime())) return "slate";
  const diff = due.getTime() - Date.now();
  if(diff < 0) return "red";
  if(diff <= 24 * 3600 * 1000) return "amber";
  if(diff <= 7 * 24 * 3600 * 1000) return "blue";
  return "slate";
}
function renderDdlRow(item){
  const tone = ddlTone(item);
  const dueCls = tone === "red" ? "overdue" : tone === "amber" ? "today" : "";
  const notifyCls = item.source_label === "info_feed" || item.source === "info_feed";
  return `<div class="ddl-line ${dueCls}">
    <button type="button" class="ddl-check" data-complete="${item.id}"
      data-title="${esc(item.title||"")}"
      title="标记完成" aria-label="标记完成">✓</button>
    <div class="d-main">
      <div class="d-title">${esc(item.title)} ${item.repeat?badge("violet",REPEAT_LABELS[item.repeat]||item.repeat):""} ${notifyCls?badge("amber","通知入库"):""}</div>
      <div class="d-meta">${item.course?esc(item.course):"通用"}${item.place?" · "+esc(item.place):""}</div>
    </div>
    <span class="d-due">${esc(fmtDdlWindow(item))}</span>
  </div>`;
}
function renderOverviewKpis(){
  const box = $("#overview-stats");
  if(!box) return;
  const overview = LAST_OVERVIEW || {};
  const affairs = LAST_AFFAIRS || {};
  const pending = (affairs.pending_ddls || []).length ||
    Object.values(overview.ddls || {}).reduce(
      (sum, value)=>sum + Number(value || 0), 0);
  const overdue = Number((overview.ddls && overview.ddls.overdue) || 0);
  const todayCount = (TIMETABLE && TIMETABLE.today &&
    (TIMETABLE.today.items || []).length) || 0;
  const totals = overview.totals || {};
  const rush = Number(totals.red || 0) + Number(totals.yellow || 0);
  const exams = (overview.exams || []).filter(row => Number(row.days_left) >= 0);
  const nextExam = exams[0] || null;
  const examText = nextExam
    ? (Number(nextExam.days_left) === 0 ? "今天" : `还有 ${nextExam.days_left} 天`)
    : "—";
  const studyOn = pluginEnabled("study_pack");
  let kpiHtml = `
    <div class="kpi-pill ${overdue ? "red" : pending ? "amber" : ""}">
      <b>${pending}</b><span>待办 DDL${overdue ? " · 逾期 " + overdue : ""}</span></div>`;
  if(studyOn){
    kpiHtml += `
    <div class="kpi-pill ${todayCount ? "blue" : ""}"><b>${todayCount}</b><span>今日课数</span></div>
    <div class="kpi-pill ${rush ? "amber" : ""}"><b>${rush}</b><span>待冲刺红/黄砖</span></div>
    <div class="kpi-pill ${nextExam && Number(nextExam.days_left) <= 7 ? "red" : ""}">
      <b>${esc(examText)}</b><span>${nextExam ? esc(nextExam.name) : "最近考试倒计时"}</span></div>`;
  }
  box.innerHTML = kpiHtml;
}
function renderTodayDdls(affairs){
  const ddlBox = $("#today-ddls");
  if(!ddlBox) return;
  const all = affairs.pending_ddls || [];
  const rows = all.slice(0, 5);
  const sub = $("#today-ddl-sub");
  if(sub) sub.textContent = all.length ? `共 ${all.length} 条未完成，按截止时间排序` : "";
  ddlBox.innerHTML = rows.length ? rows.map(renderDdlRow).join("")
    : ONBOARDING_ACTIVE
    ? `<div class="empty">今天没有逾期或临期待办；先按上方三步引导开始。</div>`
    : `<div class="empty">今天没有逾期或临期待办。
      <div class="empty-actions"><button class="btn primary small" data-empty="ddl">添加第一条待办</button></div></div>`;
  if(all.length > rows.length){
    ddlBox.insertAdjacentHTML("beforeend",
      `<div class="meta" style="padding-top:6px">还有 ${all.length - rows.length} 条未展示，点右上角「查看全部待办 →」。</div>`);
  }
  markCompleteButtons(ddlBox, ()=>{ loadToday(); });
}
function bricksAllUnrated(overview){
  const totals = (overview && overview.totals) || {};
  const total = Number(totals.bricks || 0);
  const reviewed = Number(totals.red || 0) + Number(totals.yellow || 0) +
    Number(totals.green || 0);
  return total > 0 && reviewed === 0;
}
async function loadFirstPassGuide(overview){
  const box = $("#first-pass-guide");
  if(!box) return;
  const study = (PLUGIN_META.plugins || []).find(plugin=>plugin.id === "study_pack");
  if(!(study && study.enabled) || !bricksAllUnrated(overview)){
    box.innerHTML = "";
    return;
  }
  const totalBricks = Number((overview.totals || {}).bricks || 0);
  box.innerHTML = `<div class="first-pass-guide">
    <div class="fpg-title">首刷推荐讲次
      <span class="meta" style="font-weight:500">全部 ${totalBricks} 块尚未评级，正在挑选推荐讲次…</span></div>
  </div>`;
  try{
    const board = await api("/api/board");
    const rows = (board.heatmap || [])
      .filter(row=>Number(row.total || 0) > 0)
      .sort((a, b)=>String(a.date || "9999").localeCompare(String(b.date || "9999"))
        || String(a.lecture_stem || "").localeCompare(String(b.lecture_stem || "")))
      .slice(0, 3);
    if(!rows.length){ box.innerHTML = ""; return; }
    const marks = ["1", "2", "3"];
    box.innerHTML = `<div class="first-pass-guide">
      <div class="fpg-title">首刷推荐讲次
        <span class="meta" style="font-weight:500">全部 ${totalBricks} 块尚未评级，建议从以下讲次开始首刷</span></div>
      <div class="fpg-list">${rows.map((row, idx)=>`
        <button type="button" class="btn small fpg-btn"
          data-first-pass-course="${esc(row.course || "")}"
          data-first-pass-stem="${esc(row.lecture_stem || "")}">
          <span>${marks[idx] || "·"} ${esc(row.title || row.lecture_stem || "讲次")}</span>
          <span class="meta">${row.date ? esc(row.date) + " · " : ""}${Number(row.total || 0)} 块未评</span>
        </button>`).join("")}</div>
      <div class="actions" style="margin-top:7px">
        <button type="button" class="btn ghost small" id="first-pass-recall">去复习页开始首刷 →</button>
      </div>
    </div>`;
    box.querySelectorAll("[data-first-pass-stem]").forEach(btn=>{
      btn.onclick = ()=>openLecture(
        btn.dataset.firstPassCourse + "|" + btn.dataset.firstPassStem);
    });
    const go = box.querySelector("#first-pass-recall");
    if(go) go.onclick = ()=>{
      if(hasTab("recall")) switchTab("recall");
      else toast("请先在插件中心启用 Study Pack");
    };
  }catch(err){
    box.innerHTML = "";
  }
}
function renderSprintCard(overview){
  const box = $("#sprint-bars");
  if(!box) return;
  const totals = (overview && overview.totals) || {};
  const study = (PLUGIN_META.plugins||[]).find(plugin=>plugin.id === "study_pack");
  const studyOn = Boolean(study && study.enabled);
  const courses = ((overview && overview.courses) || []).filter(row =>
    row && row.counts && Number(row.bricks || 0) > 0);
  const sub = $("#sprint-sub");
  if(sub){
    sub.textContent = `${Number(totals.red || 0)} 红 · ${Number(totals.yellow || 0)} 黄 · ${Number(totals.bricks || 0)} 块知识砖`;
  }
  if(!courses.length){
    box.innerHTML = `<div class="empty">${studyOn
      ? "还没有知识砖；可在「看板」导入或生成后开始冲刺。"
      : "启用 Study Pack 后，这里会展示各科红 / 黄分布与冲刺进度。"}</div>`;
  }else{
    box.innerHTML = courses.map(row=>{
      const counts = row.counts || {};
      const total = ["red","yellow","green","unrated"].reduce(
        (sum,key)=>sum + Number(counts[key] || 0), 0) || 1;
      const seg = key => `<i class="${key === "red" ? "r" : key === "yellow" ? "y"
        : key === "green" ? "g" : "u"}"
        style="width:${(Number(counts[key] || 0) / total * 100).toFixed(1)}%"></i>`;
      return `<div class="sprint-course">
        <span class="sc-name" title="${esc(row.name)}">${esc(row.name)}</span>
        <span class="sprint-bar">${seg("red")}${seg("yellow")}${seg("green")}${seg("unrated")}</span>
        <span class="sprint-count">红 ${Number(counts.red || 0)} · 黄 ${Number(counts.yellow || 0)} · 绿 ${Number(counts.green || 0)}</span>
      </div>`;
    }).join("") + `<div class="sprint-legend">
      <span><i style="background:#dc2626"></i>红</span>
      <span><i style="background:#f59e0b"></i>黄</span>
      <span><i style="background:#16a34a"></i>绿</span>
      <span><i style="background:#cbd5e1"></i>未评</span></div>`;
  }
  const start = $("#start-sprint");
  if(start){
    start.disabled = !studyOn;
    start.title = studyOn ? "跳到「复习」页开始今日冲刺"
      : "请先在插件中心启用 Study Pack";
  }
}
function examReviewText(row){
  const review = row && row.review;
  if(review && review.kind === "sprint"){
    const total = Number(review.total || 0);
    const unrated = Number(review.unrated || 0);
    let text = `冲刺卡 未评 ${unrated}/${total}`;
    if(Number(review.graded || 0) > 0){
      text += ` · 红 ${Number(review.red || 0)} 黄 ${Number(review.yellow || 0)} 绿 ${Number(review.green || 0)}`;
    }
    return text;
  }
  if(review && review.kind === "core_bank"){
    return `核心题 core ${Number(review.core || 0)} 题`;
  }
  if(review && review.kind === "coding") return "机试靶向";
  if(row && row.review_mode === "independent") return "独立备考 · 暂无冲刺包";
  return "";
}
function renderExamCard(overview){
  const box = $("#exam-list");
  if(!box) return;
  const upcoming = ((overview && overview.exams) || [])
    .filter(row => Number(row.days_left) >= 0);
  const sub = $("#exam-summary-sub");
  if(sub){
    const next = upcoming[0];
    sub.textContent = next
      ? `${upcoming.length} 场待考 · 最近「${next.name}」${Number(next.days_left) === 0 ? "今天" : "还有 " + next.days_left + " 天"}`
      : "";
  }
  if(!upcoming.length){
    box.innerHTML = `<div class="empty">还没有设置考试日期；可在空间设置中填写考试日期。</div>`;
    return;
  }
  box.innerHTML = upcoming.map(row=>{
    const days = Number(row.days_left);
    const tone = days <= 7 ? "red" : days <= 21 ? "amber" : "slate";
    const timeText = row.time_text || "时段待通知";
    const whenTitle = row.time_source_label
      ? ` title="时间来源：${esc(row.time_source_label)}"` : "";
    const placeForm = [row.place, row.form].filter(Boolean).join(" · ");
    const metaText = placeForm || "地点/形式待通知";
    const reviewText = examReviewText(row);
    const sourceHint = row.time_status === "tentative"
      ? `<span class="e-meta">待核对</span>` : "";
    const links = (row.links || []).map(link=>{
      const type = String(link.type || "");
      if(!["pdf", "recall", "mock"].includes(type)) return "";
      return `<button type="button" class="btn ghost small" data-exam-action="${type}"
        data-exam-course="${esc(row.slug || "")}">${esc(link.label || type)}</button>`;
    }).join("");
    return `<div class="exam-item" data-exam-slug="${esc(row.slug || "")}">
      <div class="exam-row1">
        <span class="e-main" title="${esc(row.name)}">${esc(row.name)}</span>
        <span class="e-when"${whenTitle}>${esc(row.date)} · ${esc(timeText)}</span>
        ${sourceHint}
        <span class="e-meta">${esc(metaText)}</span>
        <span class="e-badge">${badge(tone, days === 0 ? "今天" : `还有 ${days} 天`)}</span>
      </div>
      <div class="exam-row2">
        <span class="exam-review">${esc(reviewText)}</span>
        ${links ? `<span class="exam-links">${links}</span>` : ""}
      </div>
    </div>`;
  }).join("");
  box.querySelectorAll("button[data-exam-action]").forEach(btn=>{
    btn.onclick = async ()=>{
      const slug = btn.dataset.examCourse || "";
      const action = btn.dataset.examAction || "";
      if(action === "recall"){
        if(typeof window.FolioForge.openRecallCourse === "function")
          window.FolioForge.openRecallCourse(slug);
        switchTab("recall");
        return;
      }
      if(action === "mock"){
        if(typeof window.FolioForge.openExamCourse === "function")
          window.FolioForge.openExamCourse(slug);
        switchTab("exam");
        return;
      }
      if(action === "pdf"){
        try{
          const data = await api(`/api/compendiums?course=${encodeURIComponent(slug)}`);
          const entries = (data && data.entries) || [];
          const pick = entries.find(entry => String(entry.id || "").startsWith("sprint-"))
            || entries.find(entry => /冲刺|精简速查/.test(String(entry.title || "")))
            || entries.find(entry => /sprint/i.test(String(entry.file_name || "")));
          if(pick && pick.pdf_url) openPdf(pick.pdf_url, pick.title || "冲刺 PDF");
          else toast("该课程暂无冲刺 PDF");
        }catch(err){ toast(err.message); }
      }
    };
  });
}
function renderHealthBrief(){
  const box = $("#health-brief-body");
  if(!box) return;
  const sem = (LAST_OVERVIEW && LAST_OVERVIEW.semester) || {};
  const sync = (LAST_AFFAIRS && LAST_AFFAIRS.sync) || {};
  let lastSync = String(sync.updated_at || "");
  if(!lastSync){
    lastSync = ((sync.entries || []).map(entry=>String(entry.last_run_at || ""))
      .filter(Boolean).sort().pop()) || "";
  }
  const healthState = HEALTH ? "ok" : HEALTH_STATE;
  const healthText = HEALTH ? `${HEALTH.healthy}/${HEALTH.total} 正常`
    : healthState === "auth" ? "未鉴权"
    : healthState === "offline" ? "暂不可用" : "读取中…";
  const healthCls = HEALTH
    ? (HEALTH.status === "healthy" ? "green"
      : HEALTH.status === "error" ? "red" : "amber")
    : healthState === "auth" ? "amber"
    : healthState === "offline" ? "red" : "slate";
  const weekText = (sem.teaching_week !== null && sem.teaching_week !== undefined)
    ? ` · 第 ${sem.teaching_week} 教学周` : "";
  box.innerHTML = `
    <div class="hb-line"><span>活跃学期</span>
      <b>${esc(sem.display_name || sem.id || "—")}${esc(weekText)}</b></div>
    <div class="hb-line"><span>同步 / 聚合健康</span>
      <b>最近同步 ${lastSync ? esc(fmtWhen(lastSync)) : "暂无记录"} · ${badge(healthCls, healthText)}</b></div>`;
}
function renderWidgets(overview){
  const box = $("#plugin-widgets");
  const widgets = (overview.widgets || []).filter(item=>!item.hidden);
  if(!widgets.length){ box.style.display = "none"; box.innerHTML = ""; return; }
  box.style.display = "";
  box.innerHTML = widgets.map(widget=>`
    <div class="card widget">
      <div class="card-hd"><h2>${esc(widget.title)}</h2>
        ${(widget.stats||[]).map(stat=>badge("blue", `${stat.label} ${stat.value}`)).join(" ")}
        ${widget.tab?`<div class="actions" style="margin-left:auto">
          <button class="btn small" data-widget-tab="${esc(widget.tab)}">去查看</button></div>`:""}
      </div>
      ${(widget.items||[]).length ? widget.items.map(item=>`
        <div class="item"><div class="title">${esc(item.title)}</div>
          <div class="meta">${esc(item.meta||"")}
            ${item.status?badge(STATUS_CLS(item.status),item.status_label||item.status):""}</div>
        </div>`).join("") : `<div class="empty">${esc(widget.empty||"暂无内容")}</div>`}
    </div>`).join("");
  box.querySelectorAll("[data-widget-tab]").forEach(btn=>{
    btn.onclick = ()=>switchTab(btn.dataset.widgetTab);
  });
  bindEmptyActions(box);
}
async function loadToday(){
  hydrateHomeFromCache();
  try{
    const settled = await Promise.allSettled([fetchTodayBundle()]);
    if(settled[0].status !== "fulfilled") throw settled[0].reason;
    const bundle = applyTodayBundle(settled[0].value);
    const overview = bundle.overview || LAST_OVERVIEW || {};
    const affairs = bundle.affairs || LAST_AFFAIRS || {};
    renderOnboarding(overview);
    renderOverviewKpis();
    renderTodayDdls(affairs);
    const studyOn = pluginEnabled("study_pack");
    const studyCard = $("#study-summary-card");
    if(studyCard) studyCard.style.display = studyOn ? "" : "none";
    if(studyOn){
      renderSprintCard(overview);
      renderExamCard(overview);
      loadFirstPassGuide(overview);
    }else{
      const examBox = $("#exam-list"); if(examBox) examBox.innerHTML = "";
      const sprintBox = $("#sprint-bars"); if(sprintBox) sprintBox.innerHTML = "";
      const examSub = $("#exam-summary-sub"); if(examSub) examSub.textContent = "";
      const sprintSub = $("#sprint-sub"); if(sprintSub) sprintSub.textContent = "";
      const firstPass = $("#first-pass-guide"); if(firstPass) firstPass.innerHTML = "";
      const startSprint = $("#start-sprint"); if(startSprint) startSprint.disabled = true;
    }
    renderHealthBrief();
    loadWeaknessSummary();
    const spacesBox = $("#today-spaces");
    const spaces = overview.spaces || [];
    spacesBox.innerHTML = spaces.length ? spaces.slice(0,6).map(space=>`
      <div class="item"><div class="title">${esc(space.name)} ${badge((SPACE_CAT_BADGE[space.category]||["slate","通用"])[0], space.category_label||"通用")}</div>
        <div class="meta">资料 ${space.items} 份 · 笔记 ${space.notes} 篇
          ${space.domain?" · "+esc(space.domain):""}</div>
      </div>`).join("") : ONBOARDING_ACTIVE
      ? `<div class="empty">还没有空间；先按上方三步引导创建一个。</div>`
      : `<div class="empty">还没有空间。
        <div class="empty-actions"><button class="btn primary small" data-empty="space">新建空间</button>
        <button class="btn small" data-empty="demo">加载演示数据</button></div></div>`;
    const eventBox = $("#today-events");
    const events = (affairs.events||[]).slice(0,4);
    eventBox.innerHTML = events.length ? events.map(event=>`
      <div class="item"><div class="title">${esc(event.title)}</div>
        <div class="meta">${esc(event.target||"")} · ${esc(event.detected_at||"")}
          ${event.due?" · 截止 "+esc(event.due):""} · ${badge("slate",event.status)}</div>
        ${event.url?`<div class="meta"><a href="${esc(event.url)}" target="_blank" rel="noreferrer">来源链接</a></div>`:""}
      </div>`).join("")
      : `<div class="empty">暂无监控事件。启用监控规则后，新公告会出现在这里。</div>`;
    renderWidgets(overview);
    loadTriage();
    if(HEALTH) renderHealthBrief(); else loadHealth();
    if(TIMETABLE){ renderTodayTimetable(); renderTimetableBody(); }
    else loadTimetable();
    bindEmptyActions($("#tab-today"));
  }catch(err){
    if(isAuthError(err)){
      if(!LAST_AFFAIRS && readHomeSnapshot()){
        try{ hydrateHomeFromCache(); }catch(hydrateErr){}
      }
      showAuthHint(ddlTodayCard(), "today-ddls");
      if(!hasCachedAffairs()){
        const box = $("#today-ddls");
        if(box) box.innerHTML = `<div class="empty">未鉴权：请点击卡片右上角「未鉴权 / 点击自动重连」恢复数据。</div>`;
      }
      return;
    }
    $("#today-ddls").innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}

/* ---------- 空间与资料 ---------- */
function materialMatches(m){
  if(FILTER.category && m.category !== FILTER.category) return false;
  if(FILTER.year && m.year !== FILTER.year) return false;
  if(FILTER.status && m.status !== FILTER.status) return false;
  if(FILTER.q){
    const text = [m.name,m.title,m.category,m.year,m.path].join(" ").toLowerCase();
    if(!text.includes(FILTER.q)) return false;
  }
  return true;
}
function renderMaterial(m){
  const cb = CAT_BADGE[m.category] || ["slate",m.category];
  const statuses = [["todo","未做"],["doing","在做"],["done","已完成"]];
  return `<div class="material" data-mkey="${esc(m.key)}">
    <div class="m-main">
      <div class="m-name">${esc(m.name)}</div>
      <div class="m-meta">${badge(cb[0],cb[1])} ${m.year?`<span class="badge">${esc(m.year)}</span>`:""}
        ${m.size?` · ${fmtSize(m.size)}`:""}${m.mtime?` · ${esc(m.mtime.replace("T"," ").slice(0,16))}`:""}</div>
    </div>
    <div class="m-actions">
      <div class="seg status" data-mstatus-key="${esc(m.key)}">
        ${statuses.map(([key,label])=>`<button type="button" data-status="${key}"
          class="${m.status===key?"active":""}">${label}</button>`).join("")}
      </div>
      ${m.kind==="file"?"":`<button class="btn small" data-preview-key="${esc(m.key)}">预览</button>`}
      <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
    </div>
  </div>`;
}
function findMaterial(key){
  for(const space of MAT.spaces||[]){
    const hit = (space.items||[]).find(item=>item.key===key);
    if(hit) return hit;
  }
  return null;
}
function artifactCell(label, artifact){
  const a = artifact || {exists:false};
  return `<div class="artifact">
    <div><div class="a-name">${esc(label)}</div>
    <div class="a-sub">${a.exists?`已生成 · ${fmtSize(a.size)} · ${esc((a.mtime||"").replace("T"," ").slice(0,16))}`:"未生成"}</div></div>
    ${a.exists && a.url?`<button class="btn small" data-artifact-url="${esc(a.url)}" data-artifact-title="${esc(label)}">预览</button>`:""}
  </div>`;
}
function renderSpace(space){
  const mats = (space.items||[]).filter(materialMatches);
  const groups = {};
  mats.forEach(m=>{
    const cat = m.category || "其他";
    const year = m.year || "未标年份";
    if(!groups[cat]) groups[cat] = {};
    if(!groups[cat][year]) groups[cat][year] = [];
    groups[cat][year].push(m);
  });
  const catOrder = ["真题","讲义","复习资料","导入笔记","其他"];
  const groupHtml = Object.keys(groups).sort((a,b)=>catOrder.indexOf(a)-catOrder.indexOf(b))
    .map(cat=>{
      const years = groups[cat];
      const yearHtml = Object.keys(years).sort().reverse().map(year=>`
        <details class="mat-group">
          <summary>${badge((CAT_BADGE[cat]||["slate","其他"])[0],cat)}
            <span class="g-title">${esc(year)}</span>
            <span class="meta">${years[year].length} 份</span></summary>
          <div class="mat-list">${years[year].map(renderMaterial).join("")}</div>
        </details>`).join("");
      return `<div class="mat-cat"><div class="sec-title">${badge((CAT_BADGE[cat]||["slate","其他"])[0],cat)}
        <span class="hint">${mats.filter(m=>m.category===cat).length} 份资料</span></div>${yearHtml}</div>`;
    }).join("") || `<div class="empty">这个空间还没有资料。把 PDF / 图片 / Markdown 放进空间收件箱，或打开 Note Studio 生成笔记。
      <div class="empty-actions"><button class="btn small" data-empty="studio">打开 Note Studio</button></div></div>`;

  const lectures = (space.lectures||[]).map(lecture=>{
    const lb = LECTURE_BADGE[lecture.kind] || ["blue","笔记"];
    return `<details class="lecture" data-space="${esc(space.slug)}" data-stem="${esc(lecture.stem)}">
      <summary>
        <span class="lec-date">${esc(lecture.date||"—")}</span>
        ${badge(lb[0],lb[1])}
        <span class="lec-title">${esc(lecture.title||lecture.stem)}</span>
        ${lecture.brick_count?`<span class="badge">${lecture.brick_count} 砖</span>`:""}
        <span class="meta">${esc(lecture.stem)}</span>
      </summary>
      <div class="lec-body" data-body="1">
        <div class="lec-tools">
          ${lecture.pdf?`<button class="btn small" data-pdf-url="${esc(lecture.pdf.url)}" data-pdf-title="${esc(lecture.pdf.name)}">PDF 预览</button>`:""}
          <span class="meta">展开后加载笔记</span>
        </div>
        <div class="empty">展开后加载笔记…</div>
      </div>
    </details>`;
  }).join("") || `<div class="empty">还没有笔记。把 PDF / Markdown 放进空间收件箱，或打开 Note Studio 生成笔记。
    <div class="empty-actions"><button class="btn small" data-empty="studio">打开 Note Studio</button></div></div>`;

  const artifacts = space.artifacts;
  let studyHtml = "";
  if(artifacts){
    const compendium = (space.compendium||[]);
    const compHtml = compendium.length ? `
      <details class="compendium">
        <summary><b>跨讲合订本</b>
          <span class="meta">${esc(compendium[0].prefix||"")} · ${esc(compendium[0].generated_at||"")}</span>
        </summary>
        <div style="padding:0 12px 12px">
          <div class="meta">清单：${esc(compendium[0].manifest_path||"")}</div>
          ${compendium[0].pdf_url?`<div class="actions"><button class="btn small"
            data-pdf-url="${esc(compendium[0].pdf_url)}" data-pdf-title="合订本">PDF 预览</button></div>`:""}
        </div>
      </details>` : "";
    studyHtml = `<h3 class="sec-title">速查表与合订本
        <span class="hint">由学习与考试插件提供</span></h3>
      <div class="artifact-row">
        ${artifactCell("速查表 Markdown", artifacts.cheatsheet_md)}
        ${artifactCell("速查表 PDF", artifacts.cheatsheet_pdf)}
        ${artifactCell("薄弱点汇编", artifacts.weak_md)}
        ${artifactCell("薄弱点 PDF", artifacts.weak_pdf)}
      </div>${compHtml}`;
  }

  return `<div class="card space-card${ALL_OPEN ? " is-open" : ""}" data-space="${esc(space.slug)}" title="空间标识：${esc(space.slug)}">
    <div class="space-hd">
      <button type="button" class="space-toggle" aria-expanded="${ALL_OPEN ? "true" : "false"}">
        <span>
          <h2>${esc(space.name)} ${spaceCategoryBadge(space)}</h2>
          <div class="meta">${esc(space.domain || space.category_label || space.description || "通用")} · ${esc(!space.semester || space.semester === "current" ? "当前阶段" : space.semester)}</div>
        </span>
      </button>
      <div class="badges">
        ${badge("blue",`笔记 ${(space.lectures||[]).length}`)}
        ${badge("amber",`资料 ${(space.items||[]).length}`)}
        ${artifacts?badge(artifacts.cheatsheet_pdf.exists?"green":"slate", artifacts.cheatsheet_pdf.exists?"速查表就绪":"速查表待生成"):""}
      </div>
      <div class="actions">
        <button class="btn primary" data-open-studio="1">Note Studio</button>
        <button class="btn small" data-upload-space="${esc(space.slug)}">上传资料</button>
        <button class="btn small" data-bind-space="${esc(space.slug)}">绑定文件夹</button>
        ${artifacts?`<button class="btn small" data-build-sheet="${esc(space.slug)}">生成速查表</button>
        <button class="btn small" data-sheet="${esc(space.slug)}">查看速查表</button>`:""}
        <button class="btn small" data-refresh="${esc(space.slug)}">刷新资料</button>
      </div>
    </div>
    <details class="space-details" data-space="${esc(space.slug)}">
      <summary class="sr-only-summary">${esc(space.name)}</summary>
      <div class="space-body">
        <h3 class="sec-title">空间资料 <span class="hint">手风琴按类型 / 年份归档；PDF 内嵌预览，状态可切换</span></h3>
        <div class="materials">${groupHtml}</div>
        <h3 class="sec-title">笔记与讲次 <span class="hint">默认折叠；顶部可一键全部展开 / 收起</span></h3>
        <div class="lectures">${lectures}</div>
        ${studyHtml}
      </div>
    </details>
  </div>`;
}
/* ---------- 空间导入：拖拽上传 / 绑定本地文件夹 ---------- */
function readFileAsBase64(file){
  return new Promise((resolve, reject)=>{
    const reader = new FileReader();
    reader.onload = ()=>{
      const text = String(reader.result || "");
      const idx = text.indexOf(",");
      resolve(idx >= 0 ? text.slice(idx + 1) : text);
    };
    reader.onerror = ()=>reject(new Error("读取文件失败：" + file.name));
    reader.readAsDataURL(file);
  });
}
function refreshImportSpaceSelect(){
  const select = $("#import-space-select");
  if(!select) return;
  const selected = select.value;
  const spaces = (MAT && MAT.spaces) || SPACES || [];
  if(!spaces.length){
    select.innerHTML = `<option value="">请先新建空间</option>`;
    return;
  }
  select.innerHTML = spaces.map(space=>`<option value="${esc(space.slug)}">${esc(space.name)}${
    space.category_label ? " · " + esc(space.category_label) : ""}</option>`).join("");
  if(selected && spaces.some(space=>space.slug === selected)) select.value = selected;
}
function openUploadPicker(){
  const input = $("#import-file-input");
  if(input) input.click();
}
async function uploadFilesToSpace(files, slug){
  const list = Array.from(files || []);
  const status = $("#import-status");
  if(!list.length) return;
  if(!slug){ toast("请先选择目标空间（或新建一个空间）"); return; }
  if(list.length > 24){ toast("单次最多上传 24 个文件"); return; }
  if(status) status.textContent = `正在上传 ${list.length} 个文件…`;
  try{
    const payloadFiles = [];
    for(const file of list){
      if(file.size > 64 * 1024 * 1024){ toast("文件过大（单文件上限 64MB）：" + file.name); continue; }
      payloadFiles.push({name: file.name,
        content_base64: await readFileAsBase64(file)});
    }
    if(!payloadFiles.length){ if(status) status.textContent = ""; return; }
    const data = await api("/api/v1/onboarding/upload", {method:"POST",
      body: JSON.stringify({slug, files: payloadFiles})});
    const msg = `已导入 ${data.count || 0} 个文件到「${(data.space || {}).name || slug}」`;
    if(status) status.textContent = msg +
      ((data.errors || []).length ? `（${data.errors.length} 个跳过）` : "");
    toast(msg);
    await loadSpaces();
    loadToday();
  }catch(err){
    if(status) status.textContent = "";
    toast("上传失败：" + err.message);
  }
}
function bindImportHub(){
  const drop = $("#import-drop");
  const input = $("#import-file-input");
  const select = $("#import-space-select");
  if(!drop || drop._bound) return;
  drop._bound = true;
  const browse = $("#import-drop-browse");
  const openBtn = $("#upload-files-open");
  const bindBtn = $("#bind-folder-open");
  if(browse) browse.onclick = openUploadPicker;
  if(openBtn) openBtn.onclick = openUploadPicker;
  if(bindBtn) bindBtn.onclick = ()=>openBindFolderModal(select ? select.value : "");
  if(input){
    input.onchange = ()=>{
      const files = input.files;
      input.value = "";
      uploadFilesToSpace(files, select ? select.value : "");
    };
  }
  ["dragenter", "dragover"].forEach(name=>drop.addEventListener(name, ev=>{
    ev.preventDefault(); ev.stopPropagation(); drop.classList.add("dragover");
  }));
  ["dragleave", "drop"].forEach(name=>drop.addEventListener(name, ev=>{
    ev.preventDefault(); ev.stopPropagation(); drop.classList.remove("dragover");
  }));
  drop.addEventListener("drop", ev=>{
    const files = ev.dataTransfer && ev.dataTransfer.files ? ev.dataTransfer.files : [];
    uploadFilesToSpace(files, select ? select.value : "");
  });
}
function openBindFolderModal(slug){
  const spaces = (MAT && MAT.spaces) || SPACES || [];
  const options = [`<option value="">自动新建空间</option>`].concat(spaces.map(space=>
    `<option value="${esc(space.slug)}" ${space.slug === slug ? "selected" : ""}>${esc(space.name)}</option>`)).join("");
  showModal("绑定本地已有文件夹（只读）", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <h3>将本机文件夹只读接入空间</h3>
        <div class="field"><label>目标空间</label>
          <select id="bind-folder-space">${options}</select></div>
        <div class="field"><label>本机文件夹绝对路径</label>
          <input id="bind-folder-path" placeholder="例如 D:/课程资料/线性代数"></div>
        <div class="field"><label>文件匹配（默认仅 Markdown 讲义）</label>
          <input id="bind-folder-glob" value="*.md" placeholder="*.md"></div>
        <div class="field"><label>来源标识（可选）</label>
          <input id="bind-folder-source" placeholder="留空使用 local-folder"></div>
        <p class="meta">只读绑定：工作台不会修改或移动原文件夹中的任何文件；路径仅在建立索引时读取。</p>
        <div class="actions"><button class="btn primary" id="bind-folder-submit">绑定并刷新索引</button></div>
      </section>
    </div>`);
  const submit = $("#bind-folder-submit");
  if(!submit) return;
  submit.onclick = async ()=>{
    const payload = {
      slug: $("#bind-folder-space").value,
      path: $("#bind-folder-path").value.trim(),
      file_glob: $("#bind-folder-glob").value.trim() || "*.md",
      source_id: $("#bind-folder-source").value.trim(),
    };
    if(!payload.path){ toast("请填写本机文件夹路径"); return; }
    submit.disabled = true; submit.textContent = "绑定中…";
    try{
      const data = await api("/api/v1/onboarding/bind-folder", {method:"POST",
        body: JSON.stringify(payload)});
      closeModal();
      toast(`已绑定「${(data.course || {}).name || payload.slug}」：索引 ${data.sessions_total || 0} 个讲次`);
      await loadSpaces();
      loadToday();
    }catch(err){
      toast("绑定失败：" + err.message);
      submit.disabled = false; submit.textContent = "绑定并刷新索引";
    }
  };
}

/* ---------- 待确认收件箱分流 ---------- */
async function loadTriage(){
  const bar = $("#triage-bar");
  const box = $("#triage-items");
  const sub = $("#triage-sub");
  if(!bar || !box) return;
  try{
    const data = await api("/api/triage");
    const items = data.items || [];
    if(!items.length){ bar.style.display = "none"; box.innerHTML = ""; return; }
    bar.style.display = "";
    if(sub) sub.textContent = `${items.length} 条待确认 · 一键分流到待办或归档`;
    box.innerHTML = items.map(item=>`
      <div class="triage-item" data-triage-id="${esc(item.id)}" data-triage-kind="${esc(item.kind)}">
        <div class="triage-main">
          <div class="title">${badge(item.tone || "amber", item.kind === "watch_event" ? "监控" : "资讯")} ${esc(item.title)}</div>
          <div class="meta">${esc(item.meta || "")}${item.summary ? " · " + esc(item.summary) : ""}</div>
        </div>
        <div class="triage-actions">
          <button type="button" class="btn small" data-triage-act="keep">保留</button>
          <button type="button" class="btn small primary" data-triage-act="convert">转任务</button>
          <button type="button" class="btn ghost small" data-triage-act="ignore">忽略归档</button>
        </div>
      </div>`).join("");
    box.querySelectorAll("[data-triage-act]").forEach(btn=>{
      btn.onclick = ()=>triageAction(btn, btn.closest(".triage-item"));
    });
  }catch(err){
    bar.style.display = "none";
  }
}
async function triageAction(btn, row){
  if(!row) return;
  const actionName = btn.dataset.triageAct;
  btn.disabled = true;
  try{
    const data = await api("/api/triage/action", {method:"POST",
      body: JSON.stringify({id: row.dataset.triageId, kind: row.dataset.triageKind,
        action: actionName})});
    toast(data.message || "已更新分流状态");
    await loadTriage();
    if(actionName === "convert"){
      notifyDdlChanged("triage");
      if(LAST_OVERVIEW) loadToday();
    }
  }catch(err){
    toast(err.message);
    btn.disabled = false;
  }
}

function renderSpaces(){
  const box = $("#spaces-body");
  if(!(MAT.spaces||[]).length){
    box.innerHTML = `<div class="card"><div class="empty">还没有空间。先新建一个空间，或加载生活与项目演示数据。
      <div class="empty-actions">
        <button class="btn primary small" data-empty="space">新建空间</button>
        <button class="btn small" data-empty="demo">加载演示数据</button>
        <button class="btn small" data-empty="studio">打开 Note Studio</button>
      </div></div></div>`;
    bindEmptyActions(box);
    applyFold();
    return;
  }
  box.innerHTML = (MAT.spaces||[]).map(renderSpace).join("");
  renderMath(box);

  box.querySelectorAll(".space-card").forEach(card=>{
    const det = card.querySelector("details.space-details");
    const toggle = card.querySelector(".space-toggle");
    if(!det || !toggle) return;
    const sync = ()=>{
      card.classList.toggle("is-open", det.open);
      toggle.setAttribute("aria-expanded", det.open ? "true" : "false");
    };
    toggle.onclick = ()=>{ det.open = !det.open; sync(); };
    det.addEventListener("toggle", sync);
  });
  box.querySelectorAll("details.lecture").forEach(det=>{
    det.addEventListener("toggle", ()=>{ if(det.open) ensureLecture(det); });
  });
  box.querySelectorAll("[data-preview-key]").forEach(btn=>{
    btn.onclick=()=>openMaterial(findMaterial(btn.dataset.previewKey));
  });
  box.querySelectorAll("[data-mstatus-key]").forEach(seg=>{
    seg.querySelectorAll("button[data-status]").forEach(btn=>{
      btn.onclick=async()=>{
        const key = seg.dataset.mstatusKey;
        const m = findMaterial(key); if(!m) return;
        try{
          await action("material.status",{course:m.course,root:m.root,path:m.path,
            source_id:m.source_id||"",status:btn.dataset.status});
          m.status = btn.dataset.status;
          seg.querySelectorAll("button").forEach(b=>b.classList.toggle("active",b===btn));
          toast("资料状态已更新：" + btn.textContent);
        }catch(err){ toast(err.message); }
      };
    });
  });
  box.querySelectorAll("[data-pdf-url]").forEach(btn=>{
    btn.onclick=()=>openPdf(btn.dataset.pdfUrl, btn.dataset.pdfTitle||"PDF 预览");
  });
  box.querySelectorAll("[data-artifact-url]").forEach(btn=>{
    btn.onclick=()=>openArtifact(btn.dataset.artifactUrl, btn.dataset.artifactTitle);
  });
  box.querySelectorAll("[data-open-studio]").forEach(btn=>{
    btn.onclick=()=>openStudio(btn);
  });
  box.querySelectorAll("button[data-build-sheet]").forEach(btn=>btn.onclick=async()=>{
    try{ await action("compendium.build",{course:btn.dataset.buildSheet,build_pdf:false});
      toast("速查表已生成"); loadSpaces(); }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("button[data-sheet]").forEach(btn=>btn.onclick=async()=>{
    try{ const data = await api(`/api/cheatsheet?course=${encodeURIComponent(btn.dataset.sheet)}`);
      openDrawer("速查表预览", `<div class="md">${mdToHtml(data.markdown)}</div>`);
      renderMath($("#drawer-body"));
    }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("button[data-refresh]").forEach(btn=>btn.onclick=async()=>{
    try{ await action("sessions.refresh",{course:btn.dataset.refresh});
      toast("资料已刷新"); loadSpaces(); }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("[data-upload-space]").forEach(btn=>btn.onclick=()=>{
    const select = $("#import-space-select");
    if(select) select.value = btn.dataset.uploadSpace;
    openUploadPicker();
  });
  box.querySelectorAll("[data-bind-space]").forEach(btn=>btn.onclick=()=>{
    openBindFolderModal(btn.dataset.bindSpace);
  });
  bindEmptyActions(box);
  applyFold();
}
async function loadSpaces(){
  try{
    const data = await api("/api/spaces");
    MAT = data;
    SPACES = data.spaces || [];
    const categories = new Set();
    const years = new Set();
    SPACES.forEach(space=>{
      (space.items||[]).forEach(item=>{
        if(item.category) categories.add(item.category);
        if(item.year) years.add(item.year);
      });
    });
    $("#mat-category").innerHTML = `<option value="">全部类型</option>` +
      Array.from(categories).map(item=>`<option value="${esc(item)}">${esc(item)}</option>`).join("");
    $("#mat-year").innerHTML = `<option value="">全部年份</option>` +
      Array.from(years).sort().reverse().map(item=>`<option value="${esc(item)}">${esc(item)}</option>`).join("");
    refreshImportSpaceSelect();
    bindImportHub();
    renderSpaces();
  }catch(err){ $("#spaces-body").innerHTML = `<div class="card"><div class="empty">${esc(err.message)}</div></div>`; }
}
function applyFold(){
  $$("#spaces-body details").forEach(d=>{ if(!d.closest(".md")) d.open = ALL_OPEN; });
  $$("#spaces-body .space-card").forEach(card=>{
    card.classList.toggle("is-open", ALL_OPEN);
    const btn = card.querySelector(".space-toggle");
    if(btn) btn.setAttribute("aria-expanded", ALL_OPEN ? "true" : "false");
  });
  $$("#fold-controls button").forEach(b=>b.classList.toggle("active",
    (b.dataset.fold==="open")===ALL_OPEN));
}
$("#fold-controls").addEventListener("click", ev=>{
  const btn = ev.target.closest("button[data-fold]"); if(!btn) return;
  ALL_OPEN = btn.dataset.fold === "open";
  applyFold();
});
["#mat-search","#mat-category","#mat-year","#mat-status"].forEach(sel=>{
  const el = $(sel);
  el.addEventListener(sel==="#mat-search" ? "input" : "change", ()=>{
    FILTER.q = $("#mat-search").value.trim().toLowerCase();
    FILTER.category = $("#mat-category").value;
    FILTER.year = $("#mat-year").value;
    FILTER.status = $("#mat-status").value;
    if(MAT && MAT.spaces) renderSpaces();
  });
});
$("#open-studio").onclick = ()=>openStudio($("#open-studio"));

/* ---------- 事务与监控 ---------- */
function renderDdl(d, tone){
  const isEvent = d.kind === "event" || d.kind === "exam";
  const isNotice = String(d.kind || "").trim().toLowerCase() === "notice";
  const placeText = String(d.location || d.place || "").trim();
  const precisionHint = ddlPrecisionHint(d);
  const rows = [
    ["空间", d.course], ["类型", ddlKindLabel(d.kind)], ["地点", placeText],
    ["开始时间", d.start_at ? fmtWhen(d.start_at) : ""],
    ["结束 / 截止", d.due ? fmtWhen(d.due) : ""],
    ["原文说法", d.raw_time_phrase || ""],
    ["来源", d.source_label || d.source], ["发布时间", d.published_at],
    ["时间精度", ddlPrecisionLabel(d.time_precision) + (precisionHint ? " · " + precisionHint : "")],
    ["重复周期", d.repeat ? (REPEAT_LABELS[d.repeat] || d.repeat) : ""],
    ["截止确认", d.due_confirmed === true ? "已确认" : (d.due_confirmed === false ? "待确认" : "")],
    ["完成时间", d.completed_at], ["完成人", d.completed_by],
  ].filter(([k,v])=>v !== undefined && v !== null && String(v).trim() !== "");
  const sourceRef = (d.source_ref && typeof d.source_ref === "object") ? d.source_ref : null;
  const sourceStem = sourceRef ? String(sourceRef.lecture_stem || "").trim() : "";
  const attachItems = d.attachments || [];
  const attachTotal = Number(d.attachments_total || attachItems.length || 0);
  const attach = attachItems.length ? `
    <details class="ddl-attach-group"${d.attachments_collapsed ? "" : " open"}>
      <summary class="sec-title" style="margin-top:10px">关联资料
        <span class="hint">展示 ${attachItems.length} / 共 ${attachTotal} 份 · 已优先匹配总复习 / 速查 / 真题 / 习题 / 最新讲义，点击展开</span></summary>
      ${attachItems.map(m=>`<div class="attach-row">
        ${badge((CAT_BADGE[m.category]||["slate","其他"])[0],m.category)}
        <span class="a-name">${esc(m.name)}</span>
        <button class="btn small" data-ddl-preview="${esc(m.key)}">预览</button>
        <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
      </div>`).join("")}
    </details>` : "";
  const link = d.link ? `<div class="actions"><a class="btn small" href="${esc(d.link)}"
    target="_blank" rel="noreferrer">打开来源链接</a></div>` : "";
  const statusBadge = d.status === "completed"
    ? `<button type="button" class="badge slate ddl-reopen-badge" data-reopen="${esc(d.id)}"
        data-title="${esc(d.title||"")}" title="点击恢复为待办" aria-label="恢复待办">✓ 已完成</button>`
    : (isNotice
      ? badge("slate", "通知")
      : badge(tone==="red"?"red":tone==="amber"?"amber":tone==="blue"?"blue":isEvent?"blue":"slate",
          isEvent ? "日程" : "待办"));
  const unconfirmedBadge = d.due_confirmed === false
    ? `<span class="badge amber ddl-unconfirmed-badge">待确认</span>` : "";
  return `<details class="ddl-card ${tone}" data-ddl-id="${esc(d.id)}">
    <summary>
      ${statusBadge}
      ${unconfirmedBadge}
      ${d.repeat?badge("violet",REPEAT_LABELS[d.repeat]||d.repeat):""}
      <span class="d-title">${esc(d.title)}</span>
      <span class="d-due">${esc(fmtDdlWindow(d))}${precisionHint?`<span class="d-precision-hint">（${esc(precisionHint)}）</span>`:""}</span>
      ${placeText?`<span class="d-place">@${esc(placeText)}</span>`:""}
      <span class="meta">#${d.id}${d.course?" · "+esc(d.course):""}</span>
    </summary>
    <div class="d-body">
      ${(d.summary||d.note||d.quote)?`<div class="md" style="margin-bottom:8px">${mdToHtml([d.summary,d.note,d.quote].filter(Boolean).join("\n\n"))}</div>`:""}
      ${rows.length?`<div class="meta-grid">${rows.map(([k,v])=>`<div><b>${esc(k)}</b>${esc(v)}</div>`).join("")}</div>`:""}
      ${(d.sources||[]).length?`<div class="meta">来源：${d.sources.map(s=>esc(s)).join(" · ")}</div>`:""}
      ${link}
      ${attach}
      <div class="actions">
        ${d.due_confirmed===false ? `<button type="button" class="btn small" data-ddl-confirm="${d.id}"
          ${READ_ONLY()?"disabled":""}>确认日期</button>` : ""}
        <button class="btn small" data-ddl-edit="${d.id}"
          ${READ_ONLY()?"disabled":""}>编辑</button>
        ${(!isNotice && d.status==="pending") ? `<button type="button" class="btn ghost small" data-ddl-notice="${d.id}"
          ${READ_ONLY()?"disabled":""}>转为通知</button>` : ""}
        ${(isNotice && d.status==="pending") ? `<button type="button" class="btn ghost small" data-ddl-unnotice="${d.id}"
          ${READ_ONLY()?"disabled":""}>恢复为待办</button>` : ""}
        ${sourceStem ? `<button type="button" class="btn small" data-ddl-lecture="${esc(d.course||"")}|${esc(sourceStem)}">定位到讲义</button>` : ""}
        ${DDL_SUBMIT_ENABLED ? `<button class="btn small" data-ddl-submit="${d.id}"
          data-course="${esc(d.course||"")}" data-title="${esc(d.title||"")}">投递附件…</button>` : ""}
        ${d.status==="pending"
          ? `<button class="btn primary small" data-complete="${d.id}"
              data-title="${esc(d.title||"")}">标记完成</button>`
          : `<button class="btn small" data-reopen="${d.id}"
              data-title="${esc(d.title||"")}">↩ 恢复待办</button>`}
      </div>
    </div>
  </details>`;
}

function renderAffairsList(data){
  const box = $("#affairs-body");
  if(!box) return;
  const pending = data.pending_ddls || [];
  const completed = data.completed_ddls || [];
  const hasDdls = pending.length > 0 || completed.length > 0;
  const emptyBanner = hasDdls ? "" : `<div class="onboard-card">
      <div><div class="onboard-kicker">事务</div>
        <h2>还没有待办</h2>
        <p>添加第一条待办；也可以回概览页加载生活与项目演示数据，看看完整的 DDL 与周期性提醒。</p></div>
      <div class="onboard-actions">
        <button class="btn primary small" data-empty="ddl">添加待办</button>
        <button class="btn small" data-empty="demo">加载演示数据</button>
        <button class="btn small" data-empty="today">回到概览</button>
      </div></div>`;
  const courseMap = new Map();
  [...pending, ...completed].forEach(item => {
    const name = String(item.course || "").trim();
    if(!name) return;
    const key = normCourseName(name);
    if(!courseMap.has(key)) courseMap.set(key, name);
  });
  const courses = Array.from(courseMap.values()).sort();
  if(AFFAIRS_FILTER.course && !courses.some(name =>
      normCourseName(name) === normCourseName(AFFAIRS_FILTER.course))){
    AFFAIRS_FILTER.course = "";
  }
  const match = item => ddlMatchesAffairsFilter(item);
  const pendingRows = pending.filter(match);
  const completedRows = completed.filter(match);
  const status = AFFAIRS_FILTER.status;
  const statusPills = [["pending","未完成"],["completed","已完成"],["all","全部"]]
    .map(([key,label])=>`<button type="button" data-ddl-status="${key}"
      class="${status === key ? "active" : ""}">${label}</button>`).join("");
  const courseOptions = [`<option value="">全部课程</option>`].concat(
    courses.map(name=>`<option value="${esc(name)}"
      ${normCourseName(AFFAIRS_FILTER.course) === normCourseName(name) ? "selected" : ""}>${esc(name)}</option>`)).join("");
  const kindFilter = String(AFFAIRS_FILTER.kind || "");
  const kindOptions = [["", "全部类型"], ["task", "仅任务 (task)"],
    ["event", "仅日程·考试 (event)"], ["exam", "纯考试"],
    ["unconfirmed", "待确认 / 未排期"]]
    .map(([key,label])=>`<option value="${key}"
      ${kindFilter === key ? "selected" : ""}>${label}</option>`).join("");
  const notifyFilterChanged = ()=>{
    try{
      document.dispatchEvent(new CustomEvent("folioforge:affairs-filter-changed",
        {detail: {status: AFFAIRS_FILTER.status, course: AFFAIRS_FILTER.course,
                  kind: AFFAIRS_FILTER.kind}}));
    }catch(e){}
  };
  let content = "";
  if(!hasDdls){
    content = `<div class="empty ddl-empty-tip">还没有待办。点上方「+ 添加待办」，
      或在「更多操作 → 智能解析待办」粘贴一段通知。</div>`;
  }else if(status === "pending"){
    content = pendingRows.length
      ? pendingRows.map(d=>renderDdl(d, ddlTone(d))).join("")
      : `<div class="empty">这个筛选下没有未完成待办。</div>`;
  }else if(status === "completed"){
    content = completedRows.length
      ? completedRows.map(d=>renderDdl(d, "slate")).join("")
      : `<div class="empty">还没有已完成待办。</div>`;
  }else{
    content = (pendingRows.map(d=>renderDdl(d, ddlTone(d))).join("")
      || `<div class="empty">没有未完成待办。</div>`) +
      (completedRows.length ? `<details class="ddl-done-group">
        <summary>已完成 ${completedRows.length} 条（默认折叠）</summary>
        ${completedRows.map(d=>renderDdl(d, "slate")).join("")}
      </details>` : "");
  }
  box.innerHTML = `${emptyBanner}
    <div class="card">
      <div class="card-hd">
        <div><h2>待办清单</h2>
          <p class="sub">共 ${pending.length} 条未完成${completed.length
            ? ` · ${completed.length} 条已完成` : ""}；勾选左侧方块可直接标记完成。</p></div>
      </div>
      <div class="ddl-filter-bar">
        <div class="seg status" id="ddl-status-filter">${statusPills}</div>
        <select id="ddl-course-filter" title="按课程筛选">${courseOptions}</select>
        <select id="ddl-kind-filter" title="按类型筛选">${kindOptions}</select>
        <span class="spacer"></span>
        <span class="hint">按截止时间排序</span>
      </div>
      <div id="ddl-list">${content}</div>
    </div>`;
  box.querySelectorAll("[data-ddl-status]").forEach(btn=>{
    btn.onclick = ()=>{
      AFFAIRS_FILTER.status = btn.dataset.ddlStatus;
      renderAffairsList(LAST_AFFAIRS || data);
      notifyFilterChanged();
    };
  });
  const courseSelect = box.querySelector("#ddl-course-filter");
  if(courseSelect){
    courseSelect.onchange = ()=>{
      AFFAIRS_FILTER.course = courseSelect.value;
      renderAffairsList(LAST_AFFAIRS || data);
      notifyFilterChanged();
    };
  }
  const kindSelect = box.querySelector("#ddl-kind-filter");
  if(kindSelect){
    kindSelect.onchange = ()=>{
      AFFAIRS_FILTER.kind = kindSelect.value;
      renderAffairsList(LAST_AFFAIRS || data);
      notifyFilterChanged();
    };
  }
  box.querySelectorAll("details.ddl-card").forEach(card=>{
    card.addEventListener("toggle", ()=>{
      if(card.open) SELECTED_DDL_ID = String(card.dataset.ddlId || "");
    });
    card.addEventListener("click", ()=>{
      SELECTED_DDL_ID = String(card.dataset.ddlId || "");
    });
  });
  markCompleteButtons(box, ()=>loadAffairs());
  markReopenButtons(box, ()=>loadAffairs());
  box.querySelectorAll("[data-ddl-edit]").forEach(btn=>{
    btn.onclick = ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      openDdlEdit(btn.dataset.ddlEdit);
    };
  });
  box.querySelectorAll("[data-ddl-confirm]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const ddlId = Number(btn.dataset.ddlConfirm);
      const record = findDdlRecord(ddlId);
      if(!record || !String(record.due || "").trim()){
        openDdlEdit(ddlId);
        return;
      }
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, due_confirmed: true});
        toast("已确认日期");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-notice]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const ddlId = Number(btn.dataset.ddlNotice);
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, kind: "notice"});
        toast("已转为通知");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-unnotice]").forEach(btn=>{
    btn.onclick = async ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const ddlId = Number(btn.dataset.ddlUnnotice);
      btn.disabled = true;
      try{
        await action("ddl.update", {id: ddlId, kind: "assignment"});
        toast("已恢复为待办");
        notifyDdlChanged("host");
        loadToday();
        loadAffairs();
      }catch(err){
        toast(err.message);
        btn.disabled = false;
      }
    };
  });
  box.querySelectorAll("[data-ddl-lecture]").forEach(btn=>{
    btn.onclick = ev=>{
      if(ev){ ev.preventDefault(); ev.stopPropagation(); }
      const spec = btn.dataset.ddlLecture || "";
      const [course, stem] = spec.split("|");
      if(course && stem && hasTab("notes") && window.FolioForge &&
         typeof window.FolioForge.openNotesLecture === "function"){
        window.FolioForge.openNotesLecture(course, stem);
        switchTab("notes");
      }else{
        openLecture(spec);
      }
    };
  });
  box.querySelectorAll("[data-ddl-submit]").forEach(btn=>{
    btn.onclick = ()=>submitDdlAttachment(btn);
  });
  box.querySelectorAll("[data-ddl-preview]").forEach(btn=>{
    btn.onclick=()=>openMaterial(findMaterial(btn.dataset.ddlPreview));
  });
  bindEmptyActions(box);
}

function fileToBase64(file){
  return new Promise((resolve, reject)=>{
    const reader = new FileReader();
    reader.onerror = ()=>reject(new Error("读取文件失败"));
    reader.onload = ()=>{
      const text = String(reader.result||"");
      resolve(text.includes(",") ? text.split(",",2)[1] : text);
    };
    reader.readAsDataURL(file);
  });
}
async function submitDdlAttachment(btn){
  const ddlId = btn.dataset.ddlSubmit;
  const title = btn.dataset.title || "";
  const course = btn.dataset.course || "";
  const picker = document.createElement("input");
  picker.type = "file";
  picker.onchange = async ()=>{
    const file = picker.files && picker.files[0];
    if(!file) return;
    if(file.size > 25 * 1024 * 1024){ toast("附件需在 25MB 以内"); return; }
    if(!window.confirm(`确认把《${title || "该待办"}》的附件「${file.name}」投递给外部系统？`)) return;
    btn.disabled = true; btn.textContent = "投递中…";
    try{
      const filedata_b64 = await fileToBase64(file);
      const data = await api("/api/ddl/submit",{method:"POST",body:JSON.stringify({
        ddl_id: ddlId, course_id: course, title: title,
        filename: file.name, filedata_b64: filedata_b64
      })});
      toast(data.reply || "已投递");
    }catch(err){ toast(err.message); }
    finally{ btn.disabled = false; btn.textContent = "投递附件…"; }
  };
  picker.click();
}

function renderAffairsSideCards(data){
  const sync = data.sync || {entries:[],
    watch:{enabled:false,targets:0,recent_events:0}, hint:""};
  const events = data.events || [];
  const syncBox = $("#monitor-sync-entries");
  if(syncBox){
    syncBox.innerHTML = (sync.entries||[]).map(entry=>`
      <div class="sync-card">
        <div class="sync-card-hd">
          ${badge(entry.status==="ok"?"green":entry.status==="error"?"red":"amber", entry.source)}
          ${whenHtml(entry.last_run_at)}
          ${entry.items_found?badge("blue","新增 "+entry.items_found):""}
        </div>
        <div class="sync-card-sum">${esc(entry.summary||"")}</div>
        ${(entry.highlights||[]).map(text=>`<div class="sync-high">· ${esc(text)}</div>`).join("")}
      </div>`).join("")
      || `<div class="empty">${esc(sync.hint||"暂无外部同步摘要。")}</div>`;
  }
  const watchBox = $("#monitor-watch");
  if(watchBox) watchBox.innerHTML = `
    ${badge(sync.watch.enabled?"green":"slate", sync.watch.enabled?"网页监控已启用":"网页监控未启用")}
    <span class="meta">${sync.watch.targets} 条规则 · 最近事件 ${sync.watch.recent_events} 条</span>`;
  const eventBox = $("#monitor-events");
  if(eventBox){
    eventBox.innerHTML = events.slice(0, 10).map(e=>`
      <div class="side-event ${e.is_new?"event-new":""}">
        <div class="se-main">
          <div class="se-title">${esc(e.title)} ${e.is_new?badge("red","NEW"):""}</div>
          <div class="meta">${esc(e.target||"")} · ${whenHtml(e.detected_at)}
            ${e.due?" · 截止 "+esc(e.due):""} · ${badge("slate",e.status)}</div>
          ${e.url?`<div class="meta"><a href="${esc(e.url)}" target="_blank" rel="noreferrer">来源链接</a></div>`:""}
        </div>
      </div>`).join("")
      || `<div class="empty">暂无监控事件。启用监控规则后，新公告会出现在这里。</div>`;
  }
  const count = $("#monitor-events-count");
  if(count){
    count.textContent = `${events.length} 条` +
      (data.events_new ? ` · ${data.events_new} 条 NEW` : "");
  }
  const readSlot = $("#monitor-read-slot");
  if(readSlot){
    readSlot.innerHTML = "";
    if(data.events_new){
      readSlot.innerHTML = `<button class="btn ghost small" id="events-read">标记已读（${data.events_new}）</button>`;
      const readBtn = readSlot.querySelector("#events-read");
      if(readBtn) readBtn.onclick = async ()=>{
        try{
          await api("/api/v1/affairs/events/read",
            {method:"POST", body:JSON.stringify({all:true})});
          toast("监控事件已标记已读");
          loadAffairs();
        }catch(err){ toast(err.message); }
      };
    }
  }
  const brief = data.brief || {};
  const detail = data.notify_detail || {counts:{},items:[]};
  const briefBox = $("#brief-body");
  if(briefBox){
    briefBox.innerHTML = `
      <h3>今日晨间简报</h3>
      ${brief.exists ? `
        <div class="meta">${esc(brief.name||"")} · 生成于 ${esc(brief.generated_at||"")}</div>
        <div class="brief-text">${esc((brief.markdown||"").slice(0,2400))}</div>`
        : `<div class="empty">${esc(brief.hint||"还没有简报。")}</div>`}
      <h3>通知队列明细流</h3>
      <div class="badges" style="margin-bottom:6px">
        ${badge("slate",`总记录 ${(detail.counts||{}).total||0}`)}
        ${badge("amber",`待发 ${(detail.counts||{}).queued||0}`)}
        ${badge("green",`已发 ${(detail.counts||{}).sent||0}`)}
        ${badge("red",`丢弃 ${(detail.counts||{}).dropped||0}`)}
      </div>
      ${(detail.items||[]).map(item=>`
        <details class="queue-row">
          <summary>${badge(item.bucket==="sent"?"green":item.bucket==="dropped"?"red":item.bucket==="failed"?"amber":"slate", item.status)}
            <span class="meta">${esc(item.updated||item.timestamp||"")}</span>
            <span class="meta">${esc((item.content||"").slice(0,80))}</span></summary>
          <div class="queue-content">${esc(item.content||"")}
            ${item.last_error?`\n错误：${esc(item.last_error)}`:""}</div>
        </details>`).join("")||`<div class="empty">队列为空。</div>`}
      <h3>监控规则</h3>
      <div class="meta">${(data.watch||{}).enabled?"已启用":"未启用"} ·
        ${((data.watch||{}).targets||[]).map(t=>esc(t)).join("、")||"还没有监控规则"}</div>`;
  }
  const briefSummary = $("#brief-acc-summary");
  if(briefSummary){
    briefSummary.textContent = `晨报 ${brief.exists?"已生成":"未生成"} · 待发 ${(detail.counts||{}).queued||0} · 规则 ${((data.watch||{}).targets||[]).length}`;
  }
}

async function loadAffairs(){
  try{
    const data = await api("/api/affairs");
    LAST_AFFAIRS = data;
    AFFAIRS_DATA = data;
    applyAffairsChrome();
    renderAffairsList(data);
    renderAffairsSideCards(data);
    renderAffairsShortcuts();
    loadTimetable();
    if(AFFAIRS_VIEW === "calendar"){
      mountAffairsCalendar(CALENDAR_MOUNT_OPTIONS);
      CALENDAR_MOUNT_OPTIONS = null;
    }
    hideAuthHint(affairsCard());
  }catch(err){
    const body = $("#affairs-body");
    if(isAuthError(err) && hasCachedAffairs()){
      if(!LAST_AFFAIRS && readHomeSnapshot()){
        try{ hydrateHomeFromCache(); }catch(hydrateErr){}
      }
      if(body && !(body.querySelector && body.querySelector(".card")) && LAST_AFFAIRS){
        try{
          AFFAIRS_DATA = LAST_AFFAIRS;
          applyAffairsChrome();
          renderAffairsList(LAST_AFFAIRS);
          renderAffairsSideCards(LAST_AFFAIRS);
          renderAffairsShortcuts();
        }catch(renderErr){}
      }
      showAuthHint(affairsCard(), "affairs");
      return;
    }
    if(isAuthError(err)){
      if(body && !(body.querySelector && body.querySelector(".card"))){
        body.innerHTML = `<div class="card"><div class="card-hd"><div><h2>待办清单</h2>
          <p class="sub">未鉴权，暂无已缓存内容。</p></div></div>
          <div class="empty">请点击右上角「未鉴权 / 点击自动重连」恢复数据。</div></div>`;
      }
      showAuthHint(affairsCard(), "affairs");
      return;
    }
    if(body) body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}
$("#watch-run").onclick = async ()=>{
  try{ const result = await action("watchers.run",{dry_run:true});
    toast(`监控预览：${result.counts.events} 条事件 / ${result.counts.ddls} 条 DDL`);
    loadAffairs(); }catch(err){ toast(err.message); }
};
$("#notify-preview").onclick = async ()=>{
  try{ const result = await action("notifier.flush",{dry_run:true});
    toast(`队列预览：${result.counts.selected} 条待发`); loadAffairs();
  }catch(err){ toast(err.message); }
};
$("#brief-build").onclick = async ()=>{
  try{
    const result = await action("brief.build",{});
    toast("晨间简报已生成：" + (result.date || ""));
    loadAffairs();
  }catch(err){ toast(err.message); }
};

/* ---------- 可视化日历挂载（calendar_sync 插件 + 内置只读降级） ---------- */
function hasTab(id){
  return Boolean(BASE_TABS[id]) ||
    (PLUGIN_META.nav_tabs||[]).some(tab=>tab.id === id);
}
function calendarPlugin(){
  return (PLUGIN_META.plugins||[]).find(plugin =>
    plugin.enabled && plugin.calendar_view &&
    plugin.calendar_view.render) || null;
}
function registerCalendarView(pluginId, mountFn){
  if(pluginId && typeof mountFn === "function"){
    CALENDAR_RENDERERS[pluginId] = mountFn;
  }
}
async function ensureCalendarRenderer(){
  const plugin = calendarPlugin();
  if(!plugin) return null;
  if(CALENDAR_RENDERERS[plugin.id]) return CALENDAR_RENDERERS[plugin.id];
  const ver = pluginAssetVer(plugin.version);
  const src = "/plugin-assets/" + plugin.id + "/" + plugin.calendar_view.render
    + "?v=" + encodeURIComponent(ver);
  try{
    if(!CALENDAR_SCRIPT) CALENDAR_SCRIPT = loadScript(src);
    await CALENDAR_SCRIPT;
  }catch(err){
    toast("日历组件加载失败：" + err.message);
    CALENDAR_SCRIPT = null;
    return null;
  }
  return CALENDAR_RENDERERS[plugin.id] || null;
}
function renderFallbackCalendar(box, options){
  const plugin = (PLUGIN_META.plugins||[]).find(item=>item.id === "calendar_sync");
  const enabled = Boolean(plugin && plugin.enabled);
  const entries = (TIMETABLE && TIMETABLE.entries) || [];
  const week = TIMETABLE && TIMETABLE.today ? TIMETABLE.today.teaching_week : null;
  const days = TT_WEEKDAYS.map((label, index)=>{
    const rows = entries.filter(entry =>
      Number(entry.weekday) === index + 1 &&
      (week === null || week === undefined ||
        (entry.weeks||[]).map(Number).includes(week)));
    return `<div class="cal-fallback-day"><b>${label}</b>
      ${rows.map(row=>`<div class="fc-item">${esc(String(row.start_time||"").slice(0,5))} ${esc(row.title)}</div>`).join("")
      || `<span class="meta">—</span>`}</div>`;
  }).join("");
  box.innerHTML = `<div class="card">
    <div class="card-hd">
      <div><h2>日历视图 · 只读排期</h2>
        <p class="sub">可视化周 / 月日历由 calendar_sync 官方插件提供挂载；${enabled
          ? "插件已启用但组件暂未就绪，以下为内置只读排期。"
          : "插件当前处于停用状态，以下为本学期内置只读排期。"}</p></div>
      <div class="actions" style="margin-left:auto">
        <button class="btn primary small" id="enable-calendar-plugin"
          ${enabled ? "disabled" : ""}>${enabled ? "组件加载中" : "一键启用 calendar_sync"}</button>
        <button class="btn ghost small" id="open-plugin-center-cal">插件中心</button>
      </div>
    </div>
    <div class="cal-fallback-grid">${days}</div>
  </div>`;
  const enable = box.querySelector("#enable-calendar-plugin");
  if(enable && !enabled) enable.onclick = async ()=>{
    enable.disabled = true; enable.textContent = "启用中…";
    try{
      await togglePlugin("calendar_sync", enable);
      CALENDAR_SCRIPT = null;
      AFFAIRS_VIEW = "calendar";
      await mountAffairsCalendar(options);
    }catch(err){
      toast("启用失败：" + err.message);
      enable.disabled = false; enable.textContent = "一键启用 calendar_sync";
    }
  };
  const center = box.querySelector("#open-plugin-center-cal");
  if(center) center.onclick = ()=>openPluginCenter("installed");
}
async function mountAffairsCalendar(options){
  const box = $("#calendar-mount");
  if(!box) return;
  const renderer = await ensureCalendarRenderer();
  if(renderer){
    try{ renderer(box, options || {}); return; }
    catch(err){ toast("日历渲染失败：" + err.message); }
  }
  renderFallbackCalendar(box, options);
}
function openCalendarWeek(){
  AFFAIRS_VIEW = "calendar";
  try{ localStorage.setItem("folioforge.affairs.view", "calendar"); }catch(e){}
  CALENDAR_MOUNT_OPTIONS = {mode:"week"};
  switchTab("affairs");
}
function openAffairsList(){
  AFFAIRS_VIEW = "list";
  try{ localStorage.setItem("folioforge.affairs.view", "list"); }catch(e){}
  switchTab("affairs");
}
function openCalendarSubscribe(){
  const plugin = (PLUGIN_META.plugins||[]).find(item=>item.id === "calendar_sync");
  if(plugin && plugin.enabled && plugin.settings){
    openPluginSettings("calendar_sync");
    return;
  }
  toast("calendar_sync 插件未启用：可在插件中心启用后再配置日历订阅");
  openPluginCenter("installed");
}

/* ---------- 待办起止时间表单（添加 / 编辑共用） ---------- */
function ddlTimeFieldsHtml(prefix, values){
  const v = values || {};
  return `
    <div class="ddl-time-group">
      <div class="ddl-time-group-title">开始时间（可选）<span class="meta" style="font-weight:500">留空表示只设结束 / 截止时间</span></div>
      <div class="parse-row">
        <div class="parse-field"><label>开始日期</label>
          <input id="${prefix}-start-date" type="date" value="${esc(v.startDate||"")}"></div>
        <div class="parse-field"><label>开始时间</label>
          <input id="${prefix}-start-time" type="time" value="${esc(v.startTime||"")}"></div>
      </div>
    </div>
    <div class="ddl-time-group">
      <div class="ddl-time-group-title">结束 / 截止时间</div>
      <div class="parse-row">
        <div class="parse-field"><label>结束日期</label>
          <input id="${prefix}-date" type="date" value="${esc(v.endDate||"")}"></div>
        <div class="parse-field"><label>结束时间</label>
          <input id="${prefix}-time" type="time" value="${esc(v.endTime||"")}"></div>
      </div>
    </div>`;
}
function bindDdlTimeFields(prefix){
  const startDate = $("#" + prefix + "-start-date");
  const endDate = $("#" + prefix + "-date");
  if(!startDate || !endDate) return;
  startDate.addEventListener("change", ()=>{
    if(startDate.value && !endDate.value) endDate.value = startDate.value;
  });
}
function readDdlTimeFields(prefix){
  const value = id => String((($("#" + prefix + id) || {}).value) || "").trim();
  const startDate = value("-start-date");
  const startTime = value("-start-time");
  const endDate = value("-date");
  const endTime = value("-time");
  if(!endDate) return {error: "结束日期不能为空"};
  if(startTime && !startDate) return {error: "填写开始时间前请先选择开始日期"};
  return {
    start_at: joinDdlMoment(startDate, startTime),
    due: joinDdlMoment(endDate, endTime),
  };
}

/* ---------- 快速添加待办（日历空白日期格 / 通用） ---------- */
function openDdlQuickAdd(prefillDate, prefillCourse, prefillTime){
  if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
  const rows = (SPACES||[]).length ? SPACES
    : ((LAST_OVERVIEW && LAST_OVERVIEW.courses) || []);
  const options = [`<option value="">通用 / 未归属</option>`].concat(
    rows.map(space=>`<option value="${esc(space.slug)}"
      ${space.slug === prefillCourse ? "selected" : ""}>${esc(space.name)}</option>`)).join("");
  const initDate = prefillDate || "";
  const initTime = prefillTime || (prefillDate ? "23:59" : "");
  showModal("添加待办", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <details class="ddl-smart-fold" id="quick-ddl-smart-fold">
          <summary>智能文本解析（可选）：粘贴通知自动填表</summary>
          <div class="parse-zone">
            <textarea id="quick-ddl-smart-text"
              placeholder="例如：12月16日 10:10-12:00 提交读书报告"></textarea>
            <div class="actions">
              <button class="btn small" type="button" id="quick-ddl-smart-fill">解析并填入表单</button>
              <span class="meta" id="quick-ddl-smart-msg"></span>
            </div>
          </div>
        </details>
        <div class="field"><label>标题</label>
          <input id="quick-ddl-title" placeholder="例如：提交本周作业"></div>
        ${ddlTimeFieldsHtml("quick-ddl", {endDate: initDate, endTime: initTime})}
        <div class="parse-row" style="margin-top:8px">
          <div class="parse-field"><label>所属空间 / 分类</label>
            <select id="quick-ddl-course">${options}</select></div>
          <div class="parse-field"><label>优先级</label>
            <select id="quick-ddl-priority">
              <option value="normal">普通</option>
              <option value="high">高</option>
              <option value="low">低</option>
            </select></div>
        </div>
        <div class="field"><label>备注（可选）</label>
          <input id="quick-ddl-note"></div>
        <div class="actions">
          <button class="btn primary" id="quick-ddl-save">保存</button>
        </div>
      </section>
    </div>`);
  bindDdlTimeFields("quick-ddl");
  const smartFill = $("#quick-ddl-smart-fill");
  if(smartFill) smartFill.onclick = async ()=>{
    const msg = $("#quick-ddl-smart-msg");
    const text = (($("#quick-ddl-smart-text") || {}).value || "").trim();
    if(!text){ if(msg) msg.textContent = "请先粘贴通知或输入一句话待办"; return; }
    smartFill.disabled = true; smartFill.textContent = "解析中…";
    try{
      const data = await api("/api/v1/affairs/parse",{method:"POST", body:JSON.stringify({text})});
      const f = data.fields || {};
      const titleEl = $("#quick-ddl-title");
      if(titleEl && f.title) titleEl.value = f.title;
      fillDdlMoment(f.start_at, "#quick-ddl-start-date", "#quick-ddl-start-time");
      fillDdlMoment(f.due, "#quick-ddl-date", "#quick-ddl-time");
      const courseEl = $("#quick-ddl-course");
      if(courseEl && f.course) courseEl.value = f.course;
      const noteEl = $("#quick-ddl-note");
      if(noteEl && f.note) noteEl.value = f.note;
      if(msg) msg.textContent = (data.warnings||[]).length
        ? (data.warnings||[]).join("；") : "已填入表单，请核对后保存";
    }catch(err){
      if(msg) msg.textContent = err.message;
    }finally{
      smartFill.disabled = false; smartFill.textContent = "解析并填入表单";
    }
  };
  const save = $("#quick-ddl-save");
  if(!save) return;
  save.onclick = async ()=>{
    const title = $("#quick-ddl-title").value.trim();
    if(!title){ toast("标题不能为空"); return; }
    const times = readDdlTimeFields("quick-ddl");
    if(times.error){ toast(times.error); return; }
    save.disabled = true; save.textContent = "保存中…";
    try{
      await api("/api/action", {method:"POST", body:JSON.stringify({
        action:"ddl.add", args:{
          course: $("#quick-ddl-course").value,
          title, start_at: times.start_at, due: times.due,
          priority: $("#quick-ddl-priority").value,
          note: $("#quick-ddl-note").value.trim(),
          source_label: "web"}})});
      closeModal();
      toast("待办已添加");
      notifyDdlChanged("host");
      const active = document.querySelector("#tabs .tab.active");
      if(active && active.dataset.tab === "today") loadToday();
      if(active && active.dataset.tab === "affairs" && AFFAIRS_VIEW === "list") loadAffairs();
    }catch(err){
      toast(err.message);
      save.disabled = false; save.textContent = "保存";
    }
  };
  setTimeout(()=>{ const target = $("#quick-ddl-title"); if(target) target.focus(); }, 30);
}

/* ---------- 编辑待办（列表卡片 / 查看与修改起止时间） ---------- */
function findDdlRecord(id){
  const data = AFFAIRS_DATA || LAST_AFFAIRS || {};
  const pools = [];
  Object.values(data.ddls || {}).forEach(list=>{
    if(Array.isArray(list)) pools.push(...list);
  });
  pools.push(...(data.pending_ddls || []), ...(data.completed_ddls || []));
  return pools.find(item => item && String(item.id) === String(id)) || null;
}
function openDdlEdit(ddlId){
  if(READ_ONLY()){ toast("历史学期为只读视图，请先切回活跃学期再写入。"); return; }
  SELECTED_DDL_ID = String(ddlId || "");
  const d = findDdlRecord(ddlId);
  if(!d){ toast("未找到该待办，请刷新后重试"); return; }
  const rows = (SPACES||[]).length ? SPACES
    : ((LAST_OVERVIEW && LAST_OVERVIEW.courses) || []);
  const course = String(d.course || "");
  const options = [`<option value="">通用 / 未归属</option>`].concat(
    rows.map(space=>`<option value="${esc(space.slug)}"
      ${space.slug === course ? "selected" : ""}>${esc(space.name)}</option>`));
  if(course && !rows.some(space=>space.slug === course)){
    options.push(`<option value="${esc(course)}" selected>${esc(course)}</option>`);
  }
  const start = ddlMomentParts(d.start_at) || {date:"", time:""};
  const end = ddlMomentParts(d.due) || {date:"", time:""};
  const priority = String(d.priority || "normal");
  const curKind = String(d.kind || "").trim().toLowerCase();
  const baseKinds = [
    ["assignment", "作业 / 待办 (assignment)"],
    ["event", "日程 / 活动 (event)"],
    ["notice", "纯通知 (notice)"],
    ["", "未分类"],
  ];
  if(curKind && !baseKinds.some(([k])=>k===curKind)){
    baseKinds.unshift([curKind, ddlKindLabel(curKind)]);
  }
  const kindSelectOpts = baseKinds.map(([k, label])=>
    `<option value="${esc(k)}" ${curKind===k?"selected":""}>${esc(label)}</option>`
  ).join("");
  showModal("编辑待办", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <div class="field"><label>标题</label>
          <input id="ddl-edit-title" value="${esc(d.title || "")}"></div>
        <div class="field"><label>地点 / 考场（可选）</label>
          <input id="ddl-edit-location" value="${esc(d.location || d.place || "")}"
            placeholder="例如：二教301"></div>
        ${ddlTimeFieldsHtml("ddl-edit", {
          startDate: start.date, startTime: start.time,
          endDate: end.date, endTime: end.time,
        })}
        <div class="parse-row" style="margin-top:8px">
          <div class="parse-field"><label>所属空间 / 分类</label>
            <select id="ddl-edit-course">${options.join("")}</select></div>
          <div class="parse-field"><label>类型</label>
            <select id="ddl-edit-kind">${kindSelectOpts}</select></div>
          <div class="parse-field"><label>优先级</label>
            <select id="ddl-edit-priority">
              <option value="normal" ${priority === "normal" ? "selected" : ""}>普通</option>
              <option value="high" ${priority === "high" ? "selected" : ""}>高</option>
              <option value="low" ${priority === "low" ? "selected" : ""}>低</option>
            </select></div>
        </div>
        <div class="field"><label>备注（可选）</label>
          <input id="ddl-edit-note" value="${esc(d.note || "")}"></div>
        <div class="actions">
          <button class="btn primary" id="ddl-edit-save">保存修改</button>
        </div>
      </section>
    </div>`);
  bindDdlTimeFields("ddl-edit");
  const save = $("#ddl-edit-save");
  if(!save) return;
  save.onclick = async ()=>{
    const title = $("#ddl-edit-title").value.trim();
    if(!title){ toast("标题不能为空"); return; }
    const times = readDdlTimeFields("ddl-edit");
    if(times.error){ toast(times.error); return; }
    save.disabled = true; save.textContent = "保存中…";
    try{
      await action("ddl.update", {
        id: Number(d.id),
        title,
        location: $("#ddl-edit-location").value.trim(),
        course: $("#ddl-edit-course").value,
        kind: $("#ddl-edit-kind").value,
        start_at: times.start_at,
        due: times.due,
        priority: $("#ddl-edit-priority").value,
        note: $("#ddl-edit-note").value.trim(),
      });
      closeModal();
      toast("待办已更新");
      notifyDdlChanged("host");
      const active = document.querySelector("#tabs .tab.active");
      if(active && active.dataset.tab === "today") loadToday();
      if(active && active.dataset.tab !== "today") loadAffairs();
    }catch(err){
      toast(err.message);
      save.disabled = false; save.textContent = "保存修改";
    }
  };
  setTimeout(()=>{ const target = $("#ddl-edit-title"); if(target) target.focus(); }, 30);
}

/* ---------- 周期课表 ---------- */
let TIMETABLE = null;
const TT_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
function ttWeeksText(weeks){
  const ordered = Array.from(new Set((weeks || []).map(Number)
    .filter(w=>w>=1 && w<=30))).sort((a,b)=>a-b);
  const parts = []; let start = null, prev = null;
  ordered.forEach(week=>{
    if(start === null){ start = prev = week; return; }
    if(week === prev + 1){ prev = week; return; }
    parts.push(prev > start ? start + "-" + prev : String(start));
    start = prev = week;
  });
  if(start !== null) parts.push(prev > start ? start + "-" + prev : String(start));
  return parts.join(",");
}
function ttParseWeeks(text){
  const weeks = new Set(); let error = "";
  String(text || "").replace(/[，、]/g, ",").split(",").forEach(part=>{
    part = part.trim(); if(!part) return;
    const range = part.match(/^(\d{1,2})\s*[-–—~至]\s*(\d{1,2})$/);
    if(range){
      let low = Number(range[1]), high = Number(range[2]);
      if(low > high){ const temp = low; low = high; high = temp; }
      for(let w = low; w <= high; w++) weeks.add(w);
      return;
    }
    if(/^\d{1,2}$/.test(part)){ weeks.add(Number(part)); return; }
    error = part;
  });
  if(error) throw new Error("无法识别的教学周写法：" + error);
  return Array.from(weeks).sort((a,b)=>a-b);
}
function ttStatusBadge(status){
  return ({ongoing:badge("green","进行中"), next:badge("blue","下一节"),
    upcoming:badge("slate","稍后"), done:badge("slate","已结束")})[status] || "";
}
function ttNextText(next){
  if(!next || !next.entry) return "";
  const date = String(next.date || "").slice(5);
  const time = String(next.start || "").slice(11, 16);
  const place = next.entry.location ? " @" + next.entry.location : "";
  return `${date} ${time} ${next.entry.title}${place}`;
}
function renderTodayTimetable(){
  const card = $("#today-timetable-card");
  const box = $("#today-timetable");
  if(!card || !box) return;
  const data = TIMETABLE;
  if(!data || !(data.entries || []).length){ card.style.display = "none"; return; }
  card.style.display = "";
  const today = data.today || {};
  const sub = $("#tt-today-sub");
  if(sub){
    sub.textContent = [today.date || "", today.weekday_label || "",
      today.teaching_week ? "第 " + today.teaching_week + " 教学周" : ""]
      .filter(Boolean).join(" · ");
  }
  const items = today.items || [];
  const rows = items.map(row=>{
    const entry = row.entry || {};
    const cls = row.status === "ongoing" ? "tt-now" : row.status === "next" ? "tt-next" : "";
    return `<div class="tt-row ${cls}">
      <span class="tt-time">${esc(String(row.start || "").slice(11,16))}–${esc(String(row.end || "").slice(11,16))}</span>
      <span class="tt-title">${esc(entry.title || "")}</span>
      ${entry.location ? `<span class="tt-loc">@${esc(entry.location)}</span>` : ""}
      ${ttStatusBadge(row.status)}</div>`;
  }).join("");
  const nextHint = (today.next && today.next.date !== today.date)
    ? `<div class="meta" style="margin-top:6px">下一节：${esc(ttNextText(today.next))}</div>` : "";
  box.innerHTML = (rows || `<div class="empty">今天没有课。</div>`) + nextHint;
  renderOverviewKpis();
}
function renderTimetableBody(){
  const box = $("#timetable-body");
  if(!box) return;
  const data = TIMETABLE;
  if(!data){ box.innerHTML = `<div class="empty">加载中…</div>`; return; }
  const entries = data.entries || [];
  const readonly = READ_ONLY();
  const rows = entries.map(entry=>{
    const dates = entry.dates || [];
    const range = dates.length
      ? `${String(dates[0].date).slice(5)} ~ ${String(dates[dates.length-1].date).slice(5)}（${dates.length} 次）`
      : "—";
    return `<div class="tt-manage-row">
      <span class="badge blue">${esc(entry.weekday_label || TT_WEEKDAYS[(entry.weekday||1)-1])}</span>
      <span class="tt-time">${esc(entry.start_time)}–${esc(entry.end_time)}</span>
      <span class="tt-title">${esc(entry.title)}</span>
      <span class="meta">${entry.location ? esc(entry.location) + " · " : ""}第 ${esc(entry.weeks_text || "")} 周 · ${esc(range)}</span>
      <span class="actions">
        <button class="btn small" data-tt-edit="${esc(entry.id)}" ${readonly?"disabled":""}>编辑</button>
        <button class="btn ghost small" data-tt-del="${esc(entry.id)}" ${readonly?"disabled":""}>删除</button>
      </span></div>`;
  }).join("") || `<div class="empty">还没有周期课程；点「新增课程」或导入 JSON / ICS。</div>`;
  const note = !data.start_date
    ? `<div class="parse-warnings">当前学期未配置开学日期：日期与教学周无法计算，可在顶栏「学期」中补充。</div>`
    : "";
  box.innerHTML = `<div class="meta">当前学期 ${esc(data.semester || "")} · 开学日期 ${esc(data.start_date || "未配置")} · 共 ${entries.length} 门固定课程</div>
    ${note}${rows}${readonly ? `<div class="meta" style="margin-top:8px">历史学期为只读视图，切回活跃学期后可编辑。</div>` : ""}`;
  const accSummary = $("#tt-acc-summary");
  if(accSummary){
    const weeks = [];
    entries.forEach(entry => (entry.weeks || []).forEach(week => {
      const value = Number(week);
      if(value >= 1) weeks.push(value);
    }));
    const range = weeks.length
      ? ` · 第 ${Math.min.apply(null, weeks)}–${Math.max.apply(null, weeks)} 周` : "";
    const start = data.start_date ? ` · 开学 ${data.start_date}` : "";
    accSummary.textContent = entries.length
      ? `已配置 ${entries.length} 节固定课${range}${start}`
      : `还没有周期课程${start}`;
  }
  box.querySelectorAll("[data-tt-edit]").forEach(btn=>{
    btn.onclick = ()=>{
      const entry = entries.find(row=>row.id === btn.dataset.ttEdit);
      openTimetableEditor(entry);
    };
  });
  box.querySelectorAll("[data-tt-del]").forEach(btn=>{
    btn.onclick = async ()=>{
      if(!window.confirm("删除这门周期课程？已同步到日历的事件会在下次刷新后消失。")) return;
      try{
        const data2 = await api("/api/timetable/delete",
          {method:"POST", body:JSON.stringify({id:btn.dataset.ttDel})});
        TIMETABLE = data2;
        renderTodayTimetable(); renderTimetableBody();
        toast("已删除周期课程");
      }catch(err){ toast(err.message); }
    };
  });
}
async function loadTimetable(){
  let ok = false;
  try{
    TIMETABLE = await api("/api/timetable");
    ok = true;
  }catch(err){
    TIMETABLE = null;
  }
  if(ok && TIMETABLE) writeHomeSnapshot({timetable: TIMETABLE});
  renderTodayTimetable();
  renderTimetableBody();
  renderOverviewKpis();
}
function openTimetableEditor(entry){
  if(READ_ONLY()){ toast("历史学期为只读视图：请先切回活跃学期"); return; }
  const current = entry || {};
  const spaceOptions = [`<option value="">不关联空间</option>`]
    .concat((SPACES || []).map(space=>`<option value="${esc(space.slug)}"
      ${space.slug === current.space_id ? "selected" : ""}>${esc(space.name)}</option>`)).join("");
  const weekdayOptions = TT_WEEKDAYS.map((label, index)=>
    `<option value="${index+1}" ${Number(current.weekday) === index+1 ? "selected" : ""}>${label}</option>`).join("");
  showModal(entry ? "编辑周期课程" : "新增周期课程", `
    <div class="form-grid" style="grid-template-columns:1fr">
      <section>
        <div class="field"><label>课程名称</label>
          <input id="tt-title" value="${esc(current.title || "")}" placeholder="例如：高等数学（示例）"></div>
        <div class="field"><label>关联空间（可选）</label>
          <select id="tt-space">${spaceOptions}</select></div>
        <div class="parse-row">
          <div class="parse-field"><label>星期</label>
            <select id="tt-weekday">${weekdayOptions}</select></div>
          <div class="parse-field"><label>教学周</label>
            <input id="tt-weeks" value="${esc(ttWeeksText(current.weeks || []))}" placeholder="例如 11-16 或 11,13,15"></div>
        </div>
        <div class="parse-row">
          <div class="parse-field"><label>开始时间</label>
            <input id="tt-start" type="time" value="${esc(current.start_time || "08:00")}"></div>
          <div class="parse-field"><label>结束时间</label>
            <input id="tt-end" type="time" value="${esc(current.end_time || "09:50")}"></div>
        </div>
        <div class="field"><label>地点</label>
          <input id="tt-location" value="${esc(current.location || "")}" placeholder="例如：教一 101"></div>
        <div class="field"><label>备注（可选）</label>
          <input id="tt-note" value="${esc(current.note || "")}"></div>
        <div class="actions"><button class="btn primary" id="tt-save">保存</button></div>
      </section>
    </div>`);
  $("#tt-save").onclick = async ()=>{
    let weeks;
    try{ weeks = ttParseWeeks($("#tt-weeks").value); }
    catch(err){ toast(err.message); return; }
    if(!weeks.length){ toast("教学周不能为空"); return; }
    const payload = {
      id: current.id || "",
      title: $("#tt-title").value.trim(),
      space_id: $("#tt-space").value,
      weekday: Number($("#tt-weekday").value),
      start_time: $("#tt-start").value,
      end_time: $("#tt-end").value,
      location: $("#tt-location").value.trim(),
      weeks,
      note: $("#tt-note").value.trim(),
    };
    if(!payload.title){ toast("课程名称不能为空"); return; }
    try{
      const data = await api("/api/timetable/save",
        {method:"POST", body:JSON.stringify({entry:payload})});
      closeModal();
      TIMETABLE = data;
      renderTodayTimetable(); renderTimetableBody();
      toast("周期课程已保存");
    }catch(err){ toast(err.message); }
  };
}
function openTimetableImport(){
  if(READ_ONLY()){ toast("历史学期为只读视图：请先切回活跃学期"); return; }
  showModal("导入周期课表", `
    <div class="parse-zone">
      <div class="parse-row">
        <div class="parse-field"><label>格式</label>
          <select id="tt-format">
            <option value="json">JSON 条目数组</option>
            <option value="ics">ICS 日历文件</option>
          </select></div>
        <div class="parse-field"><label>选择文件（可选）</label>
          <input type="file" id="tt-file" accept=".json,.ics,application/json,text/calendar"></div>
      </div>
      <div class="parse-field"><label>粘贴内容</label>
        <textarea id="tt-content" placeholder='[{"title":"示例课程","weekday":2,"start_time":"08:00","end_time":"09:50","location":"教一 101","weeks":[11,12,13,14,15,16]}]'></textarea></div>
      <label class="chk"><input type="checkbox" id="tt-replace"> 导入前清空本学期现有课表</label>
      <div class="actions"><button class="btn primary" id="tt-import-run">导入</button></div>
      <p class="meta">ICS 支持每周重复事件（RRULE FREQ=WEEKLY + COUNT/UNTIL），按学期开学日期换算教学周与星期。</p>
    </div>`);
  const fileInput = $("#tt-file");
  fileInput.onchange = async ()=>{
    const file = fileInput.files[0];
    if(!file) return;
    $("#tt-content").value = await file.text();
    if(String(file.name).toLowerCase().endsWith(".ics")) $("#tt-format").value = "ics";
  };
  $("#tt-import-run").onclick = async ()=>{
    const content = $("#tt-content").value.trim();
    if(!content){ toast("请粘贴或选择要导入的内容"); return; }
    try{
      const data = await api("/api/timetable/import", {method:"POST",
        body:JSON.stringify({format: $("#tt-format").value, content,
          replace: $("#tt-replace").checked})});
      closeModal();
      TIMETABLE = data;
      renderTodayTimetable(); renderTimetableBody();
      const info = data.import || {};
      toast(`导入完成：新增 ${info.added || 0} / 更新 ${info.updated || 0}`);
    }catch(err){ toast(err.message); }
  };
}
$("#tt-add").onclick = ()=>openTimetableEditor(null);
$("#tt-import").onclick = openTimetableImport;
const ttCard = $("#timetable-card");
const ttWrap = $("#timetable-wrap");
const ttToggle = $("#timetable-toggle");
if(ttToggle && ttCard){
  ttToggle.onclick = ()=>{ ttCard.open = !ttCard.open; };
}
if(ttCard){
  ttCard.addEventListener("toggle", ()=>{
    if(ttWrap) ttWrap.classList.toggle("is-open", ttCard.open);
    if(ttToggle) ttToggle.setAttribute("aria-expanded", ttCard.open ? "true" : "false");
    if(ttCard.open) renderTimetableBody();
  });
}

/* ---------- 概览 / 事务视图接线 ---------- */
$$("#affairs-view-switch [data-affairs-view]").forEach(btn=>{
  btn.onclick = ()=>setAffairsView(btn.dataset.affairsView);
});
const calendarSubscribeBtn = $("#calendar-subscribe");
if(calendarSubscribeBtn) calendarSubscribeBtn.onclick = openCalendarSubscribe;
const smartParseMenuBtn = $("#smart-parse-menu");
if(smartParseMenuBtn) smartParseMenuBtn.onclick = ()=>{
  closeAffairsMenu();
  openSmartParse();
};
const openWeekBtn = $("#open-week-calendar");
if(openWeekBtn) openWeekBtn.onclick = openCalendarWeek;
const viewAllDdlsBtn = $("#view-all-ddls");
if(viewAllDdlsBtn) viewAllDdlsBtn.onclick = openAffairsList;
const startSprintBtn = $("#start-sprint");
if(startSprintBtn) startSprintBtn.onclick = ()=>{
  if(hasTab("recall")) switchTab("recall");
  else toast("请先在插件中心启用 Study Pack，再开始今日冲刺");
};
const healthCard = $("#overview-health");
if(healthCard) healthCard.onclick = event=>{
  if(event.target.closest("button")) return;
  switchTab("affairs");
};

/* ---------- 聊天（复用 8766 多轮 Agent + 离线本地快捷指令） ---------- */
const chatPanel = $("#chat-panel");
function pluginEnabled(pluginId){
  return (PLUGIN_META.plugins || []).some(plugin=>
    plugin.id === pluginId && plugin.enabled);
}
function appendAssistantNote(html){
  const log = $("#chat-log");
  if(!log) return null;
  const div = document.createElement("div");
  div.className = "bubble assistant";
  div.innerHTML = html;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}
function renderAssistantMeta(){
  const toolsBox = $("#chat-tools");
  const quickBox = $("#chat-quick-actions");
  if(!toolsBox || !quickBox) return;
  const tools = Array.isArray(AI_STATUS.assistant_tools)
    ? AI_STATUS.assistant_tools : [];
  toolsBox.innerHTML = `<div class="chat-tools-hd">本地工具能力目录
      <span class="meta">${tools.length} 项 · 随已启用插件自动更新</span></div>
    <div class="chat-tool-chips">${tools.length ? tools.map(tool=>`
      <span class="chat-tool-chip ${tool.kind === "write" ? "write" : ""}"
        title="${esc(tool.summary || "")}">
        <b>${esc(tool.label || tool.id || "")}</b>
        ${tool.usage && tool.usage !== tool.label ? `<span>${esc(tool.usage)}</span>` : ""}
      </span>`).join("") : `<span class="meta">尚未读取到工具目录，可输入 /help 查看。</span>`}</div>`;
  if(AI_STATUS.llm_enabled){
    quickBox.style.display = "none";
    quickBox.innerHTML = "";
    return;
  }
  quickBox.style.display = "";
  const chips = [
    ["ddl_week", "查看本周到期 DDL"],
    ["feed_unread", "汇总未读信息流"],
    ["recall_10", "开启 10 题抽认卡速刷"],
    ["goto_exam", "前往模拟考试"],
  ];
  quickBox.innerHTML = `<div class="chat-quick-hd">本地离线快捷指令
      <span class="chat-offline-note">未配置外部 LLM · 点击即可本地执行</span></div>
    <div class="chat-quick-chips">${chips.map(([id, label])=>`
      <button type="button" class="chat-quick-chip" data-chat-quick="${id}">${esc(label)}</button>`).join("")}</div>`;
  quickBox.querySelectorAll("[data-chat-quick]").forEach(btn=>{
    btn.onclick = ()=>runAssistantQuickAction(btn.dataset.chatQuick, btn);
  });
}
async function summarizeUnreadFeed(btn){
  if(btn) btn.disabled = true;
  try{
    if(!pluginEnabled("info_feed")){
      appendAssistantNote(`<div>资讯聚合插件尚未启用。</div>
        <div class="bubble-actions"><button class="btn small" data-quick-open-plugins="1">打开插件中心</button></div>`);
      const open = chatPanel.querySelector("[data-quick-open-plugins]");
      if(open) open.onclick = ()=>openPluginCenter();
      return;
    }
    const data = await api("/api/info_feed?filter=all&show_read=0&unread=1");
    const items = data.items || [];
    const unread = Number((data.counts || {}).unread || items.length);
    const top = items.slice(0, 5);
    const note = appendAssistantNote(
      `<div><b>未读资讯汇总：${unread} 条</b></div>` +
      (top.length ? `<ul style="margin:6px 0 0 16px;padding:0">${top.map(item=>`
        <li style="margin:3px 0">${esc(item.title)}
          <span class="meta">${esc(item.source_name || "")}${item.date ? " · " + esc(item.date) : ""}</span>
        </li>`).join("")}</ul>`
        : `<div class="meta">当前没有未读资讯。</div>`) +
      `<div class="bubble-actions"><button class="btn small" data-quick-open-feed="1">打开资讯页</button></div>`);
    if(note){
      const open = note.querySelector("[data-quick-open-feed]");
      if(open) open.onclick = (()=>switchTab("info_feed"));
    }
  }catch(err){
    toast(err.message);
  }finally{
    if(btn) btn.disabled = false;
  }
}
async function startFlashcardDrill(){
  if(!pluginEnabled("study_pack")){
    toast("请先在插件中心启用 Study Pack");
    return;
  }
  try{
    const data = await api("/api/recall");
    const rows = [...(data.due || []), ...(data.upcoming || [])].slice(0, 10);
    if(!rows.length){
      appendAssistantNote(`<div>今天没有到期或待复习卡片。</div>
        <div class="meta">可到「复习」页生成首刷队列。</div>`);
      return;
    }
    let index = 0;
    const showCard = ()=>{
      const row = rows[index];
      showModal(`10 题抽认卡速刷（${index + 1}/${rows.length}）`, `
        <div class="meta">${esc(row.course_name || row.course || "")} · ${esc(row.kind_label || "知识砖")} · ${esc(row.status_label || "未评")}</div>
        <div class="title" style="font-size:15px;font-weight:650;margin:5px 0 8px">${esc(row.title || row.brick_id || "知识砖")}</div>
        <div class="md">${mdToHtml(String(row.body_md || "暂无正文摘要"))}</div>
        <div class="actions" style="margin-top:12px;flex-wrap:wrap">
          <button class="btn small" data-drill-rate="red" style="color:var(--red)">红 · 不会</button>
          <button class="btn small" data-drill-rate="yellow" style="color:var(--amber)">黄 · 模糊</button>
          <button class="btn small" data-drill-rate="green" style="color:var(--green)">绿 · 掌握</button>
          <button class="btn ghost small" data-drill-next="1">${index + 1 >= rows.length ? "完成" : "跳过 →"}</button>
        </div>`);
      const modal = $("#modal");
      const advance = ()=>{
        index += 1;
        if(index >= rows.length){
          toast("10 题抽认卡速刷完成");
          closeModal();
          if(LAST_OVERVIEW) loadToday();
        }else{
          showCard();
        }
      };
      modal.querySelectorAll("[data-drill-rate]").forEach(btn=>{
        btn.onclick = async ()=>{
          btn.disabled = true;
          try{
            await action("bricks.review", {course: row.course,
              brick_id: row.brick_id, rating: btn.dataset.drillRate});
          }catch(err){ toast(err.message); }
          advance();
        };
      });
      const skip = modal.querySelector("[data-drill-next]");
      if(skip) skip.onclick = advance;
    };
    showCard();
  }catch(err){
    toast(err.message);
  }
}
function runAssistantQuickAction(id, btn){
  if(id === "ddl_week"){
    sendChatMessage("/ddl list 7d");
    return;
  }
  if(id === "feed_unread"){
    summarizeUnreadFeed(btn);
    return;
  }
  if(id === "recall_10"){
    startFlashcardDrill();
    return;
  }
  if(id === "goto_exam"){
    if(hasTab("exam")){
      chatPanel.classList.remove("open");
      switchTab("exam");
    }else{
      toast("请先在插件中心启用 Study Pack 后前往模拟考试");
    }
  }
}
$("#chat-toggle").onclick = ()=>{
  const open = chatPanel.classList.toggle("open");
  if(open){
    initChatTraceSwitch();
    renderAssistantMeta();
    checkService();
  }
};
$("#chat-close").onclick = ()=>chatPanel.classList.remove("open");
function askAssistant(text){
  const prompt = String(text || "").trim();
  chatPanel.classList.add("open");
  renderAssistantMeta();
  const input = $("#chat-input");
  if(input){
    input.value = prompt;
    try{ input.focus(); input.setSelectionRange(prompt.length, prompt.length); }
    catch(e){ input.focus(); }
  }
  return true;
}
function appendChatConfirm(log, confirm){
  if(!confirm) return;
  const wrap = document.createElement("div");
  wrap.className = "bubble assistant";
  wrap.innerHTML = `<div>${esc(confirm.summary || "高危操作待确认")}</div>
    <div class="bubble-actions">
      <button class="btn primary small" data-chat-confirm="1">确认</button>
      <button class="btn small" data-chat-confirm="0">取消</button>
    </div>`;
  wrap.querySelectorAll("[data-chat-confirm]").forEach(btn=>{
    btn.onclick = ()=>sendChatMessage(btn.dataset.chatConfirm === "1" ? "确认" : "取消");
  });
  log.appendChild(wrap);
  log.scrollTop = log.scrollHeight;
}
const CHAT_THINKING_TEXT = "正在思考主人的问题喵......";
const CHAT_REQUEST_TIMEOUT_MS = 120000;
const CHAT_STATUS_POLL_MS = 2000;
const CHAT_STATUS_POLL_MAX_MS = 900000;
const CHAT_PENDING_KEY = "folioforge_chat_pending_v1";
const CHAT_TRACE_LEVEL_KEY = "folioforge_chat_trace_level_v1";
let CHAT_TRACE_LEVEL = "compact";
let CHAT_LATEST_LIST_MSG_ID = "";
try{
  const savedTraceLevel = localStorage.getItem(CHAT_TRACE_LEVEL_KEY);
  if(savedTraceLevel === "detail" || savedTraceLevel === "full" || savedTraceLevel === "compact"){
    CHAT_TRACE_LEVEL = savedTraceLevel;
  }
}catch(err){}
function readChatTraceLevel(){ return CHAT_TRACE_LEVEL; }
function syncChatTraceButtons(){
  const sw = $("#chat-trace-switch");
  if(!sw) return;
  sw.querySelectorAll("[data-trace-level]").forEach(btn=>{
    btn.classList.toggle("active", btn.dataset.traceLevel === CHAT_TRACE_LEVEL);
  });
}
function applyChatTraceVisibility(){
  const level = readChatTraceLevel();
  const log = $("#chat-log");
  if(!log) return;
  log.querySelectorAll(".chat-trace-box").forEach(box=>{
    box.hidden = level === "compact";
    box.querySelectorAll(".chat-trace-extra").forEach(el=>{
      el.hidden = level !== "full";
    });
  });
}
function setChatTraceLevel(level){
  const norm = (level === "detail" || level === "full") ? level : "compact";
  CHAT_TRACE_LEVEL = norm;
  try{ localStorage.setItem(CHAT_TRACE_LEVEL_KEY, norm); }catch(err){}
  syncChatTraceButtons();
  applyChatTraceVisibility();
}
function initChatTraceSwitch(){
  const sw = $("#chat-trace-switch");
  if(!sw) return;
  syncChatTraceButtons();
  if(sw.dataset.bound === "1") return;
  sw.dataset.bound = "1";
  sw.querySelectorAll("[data-trace-level]").forEach(btn=>{
    btn.onclick = ()=>setChatTraceLevel(btn.dataset.traceLevel);
  });
}
function buildChatTraceNode(traces){
  const rows = Array.isArray(traces) ? traces.filter(row=>row && typeof row === "object") : [];
  if(!rows.length) return null;
  const details = document.createElement("details");
  details.className = "chat-trace-box";
  details.hidden = CHAT_TRACE_LEVEL === "compact";
  const summary = document.createElement("summary");
  summary.textContent = `工具透视（${rows.length} 步）`;
  details.appendChild(summary);
  rows.forEach(item=>{
    const wrap = document.createElement("div");
    wrap.className = "chat-trace-item";
    const meta = document.createElement("div");
    meta.className = "chat-trace-meta";
    const tier = String(item.write_tier || "read_only");
    const count = Number(item.result_count || 0);
    const status = String(item.status || "ok");
    meta.innerHTML = `<code>${esc(item.tool_name || "chat")}</code>`
      + `<span>结果 ${esc(count)}</span>`
      + `<span>tier=${esc(tier)}</span>`
      + `<span>${esc(status)}</span>`;
    wrap.appendChild(meta);
    if(item.error){
      const errEl = document.createElement("div");
      errEl.className = "meta";
      errEl.textContent = "错误：" + String(item.error);
      wrap.appendChild(errEl);
    }
    const extra = document.createElement("pre");
    extra.className = "chat-trace-extra";
    extra.hidden = CHAT_TRACE_LEVEL !== "full";
    const extraParts = [];
    extraParts.push("args: " + JSON.stringify(item.sanitized_args || {}));
    if(item.diff_summary){
      extraParts.push("diff: " + JSON.stringify(item.diff_summary));
    }
    extra.textContent = extraParts.join("\n");
    wrap.appendChild(extra);
    details.appendChild(wrap);
  });
  return details;
}
function buildChatIndexBadgesNode(msg, isLatest){
  const listMsgId = String((msg && msg.list_message_id) || "").trim();
  const previews = Array.isArray(msg && msg.items_preview) ? msg.items_preview : [];
  if(!listMsgId || !previews.length) return null;
  const bar = document.createElement("div");
  bar.className = "chat-index-list" + (isLatest ? "" : " is-stale");
  bar.setAttribute("data-list-msg-id", listMsgId);
  previews.slice(0, 12).forEach(entry=>{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chat-index-badge";
    btn.disabled = !isLatest;
    btn.title = isLatest ? `点击输入「${entry.index} 完成」` : "列表已刷新，旧序号已失效";
    btn.innerHTML = `<b>[${esc(entry.index)}]</b><span>#${esc(entry.id)}</span>`;
    btn.onclick = ()=>{
      if(!isLatest) return;
      const input = $("#chat-input");
      if(input){
        input.value = `${entry.index} 完成`;
        input.focus();
      }
    };
    bar.appendChild(btn);
  });
  if(!isLatest){
    const staleTag = document.createElement("span");
    staleTag.className = "meta";
    staleTag.textContent = "已刷新失效";
    bar.appendChild(staleTag);
  }
  return bar;
}
let CHAT_SENDING = false;
let CHAT_ATTACHMENTS = [];
let CHAT_UPLOADING = 0;
let MAIL_DRAFT_STATE = null;
let MAIL_DRAFT_BUSY = false;
let CHAT_PULL_WAKE = null;
function normalizeChatSendText(text){
  return String(text == null ? "" : text).trim() || "请查看附件";
}
function newChatMessageId(){
  try{
    if(typeof crypto !== "undefined" && typeof crypto.randomUUID === "function")
      return "msg-" + crypto.randomUUID();
  }catch(err){ /* 非安全上下文回退时间戳 + 随机串 */ }
  return "msg-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
}
function chatStatusPath(messageId, clientId){
  const sid = String(clientId || "");
  return "/api/chat/status?message_id=" + encodeURIComponent(String(messageId || "")) +
    (sid ? ("&client_id=" + encodeURIComponent(sid)) : "");
}
function chatAttachmentPreviewItem(item){
  const name = String((item && item.name) || "附件");
  const mime = String((item && (item.mime || item.type)) || "");
  const isImage = /^image\//.test(mime) || /\.(png|jpe?g|webp|gif|bmp)$/i.test(name);
  const src = String((item && (item.preview_url || item.local_url)) || "");
  const isPdf = !isImage && (/pdf/i.test(mime) || /\.pdf$/i.test(name));
  let pdfLabel = "";
  let pdfHint = "";
  if(isPdf){
    const meta = (item && item.pdf_meta && typeof item.pdf_meta === "object") ? item.pdf_meta : null;
    if(meta){
      pdfHint = String(meta.note || "");
      if(meta.encrypted){ pdfLabel = "PDF · 已加密"; }
      else if(meta.ok === false){ pdfLabel = "PDF · 无法读取"; }
      else if(Number(meta.pages) > 0){
        pdfLabel = "PDF · " + Number(meta.pages) + " 页";
        if(meta.has_text_sample === false){ pdfLabel += " · 无文本层"; }
      }else{ pdfLabel = "PDF"; }
    }else{ pdfLabel = "PDF"; }
  }
  return {name, isImage, src: isImage ? src : "", isPdf, pdfLabel, pdfHint};
}
function chatErrorBubbleText(err){
  let detail = "";
  if(err && typeof err === "object" && err.message != null){
    detail = String(err.message).trim();
  }else if(typeof err === "string"){
    detail = err.trim();
  }
  return "请求失败：" + (detail || "网络异常或服务暂不可用") + "，请稍后重试。";
}
function renderChatAttachments(){
  const strip = $("#chat-attachment-strip");
  if(!strip) return;
  if(!CHAT_ATTACHMENTS.length){ strip.hidden = true; strip.innerHTML = ""; return; }
  strip.hidden = false;
  const previews = CHAT_ATTACHMENTS.map(item=>Object.assign({item}, {preview: chatAttachmentPreviewItem(item)}));
  const pdfCount = previews.filter(entry=>entry.preview.isPdf).length;
  strip.innerHTML = `<span class="chat-att-count">已选 ${CHAT_ATTACHMENTS.length} 个附件</span>` +
    (pdfCount ? `<span class="chat-att-pdf-hint" title="发送后可直接追问 PDF 内容，最多连续 3 轮">PDF 可直接提问 · 追问最多 3 轮</span>` : "") +
    previews.map(({item, preview})=>`
      <div class="chat-att-item" data-chat-att="${esc(item.id)}" title="${esc(preview.pdfHint || item.name || "")}">
        <div class="chat-att-thumb${preview.isPdf ? " chat-att-pdf-thumb" : ""}">${preview.isImage && item.local_url && /^image\//.test(String(item.mime || item.type || ""))
          ? `<img src="${esc(item.local_url)}" alt="${esc(item.name || "")}">`
          : (preview.isPdf ? `<span class="chat-att-pdf-badge">PDF</span>` : "📎")}</div>
        <span class="chat-att-name">${esc(item.name || "")}</span>
        ${preview.isPdf ? `<span class="chat-att-meta">${esc(preview.pdfLabel)}</span>` : ""}
        <button type="button" class="chat-att-remove" data-chat-att-remove="${esc(item.id)}"
          title="移除" aria-label="移除附件">×</button>
      </div>`).join("");
  strip.querySelectorAll("[data-chat-att-remove]").forEach(btn=>{
    btn.onclick = ()=>removeChatAttachment(btn.dataset.chatAttRemove);
  });
}
function removeChatAttachment(id){
  const index = CHAT_ATTACHMENTS.findIndex(item=>String(item.id) === String(id));
  if(index < 0) return;
  const item = CHAT_ATTACHMENTS[index];
  if(item.local_url && String(item.local_url).startsWith("blob:")){
    try{ URL.revokeObjectURL(item.local_url); }catch(err){}
  }
  CHAT_ATTACHMENTS.splice(index, 1);
  renderChatAttachments();
}
function revokeChatAttachmentUrls(list){
  (list || []).forEach(item=>{
    if(item && item.local_url && String(item.local_url).startsWith("blob:")){
      try{ URL.revokeObjectURL(item.local_url); }catch(err){}
    }
  });
}
function clearChatAttachments(options){
  const keepUrls = Boolean(options && options.keepUrls);
  if(!keepUrls) revokeChatAttachmentUrls(CHAT_ATTACHMENTS);
  CHAT_ATTACHMENTS = [];
  renderChatAttachments();
}
async function uploadFilesToServer(files){
  if(!files.length) return [];
  if(files.length > 9){ toast("一次最多添加 9 个附件"); return []; }
  if(files.some(file=>file.size > 15 * 1024 * 1024)){ toast("单个附件需在 15MB 以内"); return []; }
  CHAT_UPLOADING += 1;
  const attachBtn = $("#chat-attach-btn");
  if(attachBtn) attachBtn.disabled = true;
  try{
    const form = new FormData();
    files.forEach((file, idx)=>{
      form.append("file" + idx, file, file.name || ("pasted-" + (idx + 1) + ".png"));
    });
    const res = await bridgeFetch("/api/assistant/attachments", {
      method: "POST", body: form, credentials: "same-origin", timeoutMs: 120000
    });
    let data = null;
    try{ data = await res.json(); }catch(err){ data = null; }
    if(!res.ok || !data || data.ok === false){
      const err = data && data.error;
      throw new Error(typeof err === "string" ? err : (err && err.message) || "附件上传失败");
    }
    return Array.isArray(data.attachments) ? data.attachments : [];
  }catch(err){
    toast((err && err.message) || "附件上传失败");
    return [];
  }finally{
    CHAT_UPLOADING = Math.max(0, CHAT_UPLOADING - 1);
    if(attachBtn) attachBtn.disabled = CHAT_UPLOADING > 0;
  }
}
async function uploadChatFiles(fileList){
  const files = Array.from(fileList || []).filter(file=>file && file.size > 0);
  if(!files.length) return [];
  if(CHAT_ATTACHMENTS.length + files.length > 9){
    toast("一次最多添加 9 个附件");
    return [];
  }
  const uploaded = await uploadFilesToServer(files);
  if(!uploaded.length) return [];
  uploaded.forEach((item, idx)=>{
    const localFile = files[idx] || files[0] || null;
    const isImage = /^image\//.test(String(item.mime || ""));
    CHAT_ATTACHMENTS.push(Object.assign({}, item, {
      local_url: localFile && isImage && window.URL && URL.createObjectURL
        ? URL.createObjectURL(localFile) : ""
    }));
  });
  renderChatAttachments();
  return uploaded;
}
(async function bindChatAttachmentInputs(){
  const input = $("#chat-attach-input");
  const btn = $("#chat-attach-btn");
  if(btn && input) btn.onclick = ()=>{ input.value = ""; input.click(); };
  if(input) input.onchange = async ()=>{
    const files = Array.from(input.files || []);
    input.value = "";
    await uploadChatFiles(files);
  };
  const chatInput = $("#chat-input");
  if(chatInput) chatInput.addEventListener("paste", event=>{
    const items = (event.clipboardData && event.clipboardData.items) || [];
    const files = [];
    for(const item of items){
      if(item && item.kind === "file"){
        const file = item.getAsFile && item.getAsFile();
        if(file) files.push(file);
      }
    }
    if(files.length){
      event.preventDefault();
      uploadChatFiles(files);
    }
  });
  if(chatPanel){
    chatPanel.addEventListener("dragover", event=>{
      const types = event.dataTransfer && Array.from(event.dataTransfer.types || []);
      if(types && types.includes("Files")){
        event.preventDefault();
        chatPanel.classList.add("chat-dragover");
      }
    });
    chatPanel.addEventListener("dragleave", event=>{
      if(event.target === chatPanel) chatPanel.classList.remove("chat-dragover");
    });
    chatPanel.addEventListener("drop", event=>{
      const files = event.dataTransfer && event.dataTransfer.files
        ? Array.from(event.dataTransfer.files) : [];
      if(!files.length) return;
      event.preventDefault();
      chatPanel.classList.remove("chat-dragover");
      uploadChatFiles(files);
    });
  }
})();
function mailDraftNeedsAttachment(draft){
  const body = String((draft && draft.body) || "");
  const attachments = (draft && draft.attachments) || [];
  return /附件|attach/i.test(body) && attachments.length === 0;
}
function removeMailDraftCards(){
  document.querySelectorAll(".mail-draft-card-wrap").forEach(node=>node.remove());
}
function mailDraftAttachmentsHtml(draft){
  const attachments = (draft && draft.attachments) || [];
  if(!attachments.length) return `<span class="meta">尚未绑定附件</span>`;
  return attachments.map(item=>{
    const key = item.id || item.path || item.name || "";
    const isImage = /\.(png|jpe?g|webp|gif|bmp)$/i.test(String(item.name || "")) ||
      /^image\//.test(String(item.mime || ""));
    return `<div class="mail-draft-att" data-md-att="${esc(key)}">
      ${isImage && item.preview_url
        ? `<img src="${esc(item.preview_url)}" alt="${esc(item.name || "")}">`
        : `<span class="md-att-icon">📎</span>`}
      <span class="md-att-name">${esc(item.name || "附件")}</span>
      <button class="btn ghost small" type="button" data-md-remove="${esc(key)}">移除</button>
    </div>`;
  }).join("");
}
function refreshMailDraftCard(card, draft){
  if(!card) return;
  const bodyInput = card.querySelector("[data-md-body]");
  const warning = card.querySelector(".mail-draft-warning");
  const confirmBtn = card.querySelector("[data-md-confirm]");
  const draftNow = Object.assign({}, draft || {}, {
    body: bodyInput ? bodyInput.value : (draft && draft.body) || "",
    attachments: (draft && draft.attachments) || []
  });
  const warn = mailDraftNeedsAttachment(draftNow);
  if(warning){
    warning.hidden = !warn;
    warning.textContent = warn
      ? "正文提到「附件」但附件列表为空，请先添加附件后再确认发送。" : "";
  }
  if(confirmBtn) confirmBtn.disabled = warn || MAIL_DRAFT_BUSY;
}
function mailDraftRequest(action, payload){
  return api("/api/assistant/mail_draft/" + action, {
    method: "POST",
    body: JSON.stringify(Object.assign({client_id: CLIENT_ID}, payload || {}))
  }).catch(err=>{
    if(err && err.payload) return err.payload;
    return {ok: false, message: (err && err.message) || "请求失败"};
  });
}
function bindMailDraftCard(card, draft){
  if(!card) return;
  const bodyInput = card.querySelector("[data-md-body]");
  const toInput = card.querySelector("[data-md-to]");
  const subjectInput = card.querySelector("[data-md-subject]");
  const fileInput = card.querySelector("[data-md-file]");
  const addBtn = card.querySelector("[data-md-add]");
  const currentFields = ()=>({
    to: toInput ? toInput.value.trim() : (draft.to || ""),
    subject: subjectInput ? subjectInput.value.trim() : (draft.subject || ""),
    body: bodyInput ? bodyInput.value : (draft.body || "")
  });
  if(bodyInput) bodyInput.addEventListener("input", ()=>refreshMailDraftCard(card, draft));
  refreshMailDraftCard(card, draft);
  if(addBtn && fileInput){
    addBtn.onclick = ()=>{ fileInput.value = ""; fileInput.click(); };
    fileInput.onchange = async ()=>{
      const files = Array.from(fileInput.files || []).filter(file=>file && file.size > 0);
      if(!files.length) return;
      const existing = ((MAIL_DRAFT_STATE || draft).attachments || []).length;
      if(existing + files.length > 9){ toast("一次最多绑定 9 个附件"); return; }
      const uploaded = await uploadFilesToServer(files);
      if(!uploaded.length) return;
      const result = await mailDraftRequest("update", Object.assign(currentFields(), {
        add_attachment_ids: uploaded.map(item=>item.id)
      }));
      if(result && result.ok && result.mail_draft){
        renderMailDraftCard(result.mail_draft);
        toast("已添加附件");
      }else{ toast((result && result.message) || "添加附件失败"); }
    };
  }
  card.querySelectorAll("[data-md-remove]").forEach(btn=>{
    btn.onclick = async ()=>{
      const key = btn.dataset.mdRemove || "";
      const result = await mailDraftRequest("update", Object.assign(currentFields(), {
        remove_attachment_ids: key ? [key] : []
      }));
      if(result && result.ok && result.mail_draft){
        renderMailDraftCard(result.mail_draft);
        toast("已移除附件");
      }else{ toast((result && result.message) || "移除附件失败"); }
    };
  });
  const saveBtn = card.querySelector("[data-md-save]");
  if(saveBtn) saveBtn.onclick = async ()=>{
    saveBtn.disabled = true;
    const result = await mailDraftRequest("update", currentFields());
    saveBtn.disabled = false;
    if(result && result.ok && result.mail_draft){
      renderMailDraftCard(result.mail_draft);
      toast("邮件草稿已更新");
    }else{ toast((result && result.message) || "更新邮件草稿失败"); }
  };
  const confirmBtn = card.querySelector("[data-md-confirm]");
  if(confirmBtn) confirmBtn.onclick = async ()=>{
    const fields = currentFields();
    const draftNow = Object.assign({}, MAIL_DRAFT_STATE || draft, fields);
    if(mailDraftNeedsAttachment(draftNow)){
      refreshMailDraftCard(card, draftNow);
      toast("正文提到「附件」但附件列表为空，请先添加附件后再确认发送。");
      return;
    }
    MAIL_DRAFT_BUSY = true;
    if(confirmBtn) confirmBtn.disabled = true;
    const result = await mailDraftRequest("confirm", fields);
    MAIL_DRAFT_BUSY = false;
    if(result && result.sent){
      removeMailDraftCards();
      MAIL_DRAFT_STATE = null;
      toast(result.message || "邮件已发送");
      await loadChat();
      return;
    }
    if(result && result.blocked){
      if(result.mail_draft) renderMailDraftCard(result.mail_draft);
      const cardNow = document.querySelector(".mail-draft-card");
      if(cardNow){
        refreshMailDraftCard(cardNow, result.mail_draft || draftNow);
        const warnBox = cardNow.querySelector(".mail-draft-warning");
        if(warnBox){
          warnBox.hidden = false;
          warnBox.textContent = result.message || "请先补充附件后再确认发送。";
        }
      }
      toast(result.message || "请先补充附件后再确认发送。");
      return;
    }
    if(confirmBtn && !MAIL_DRAFT_BUSY) refreshMailDraftCard(card, draftNow);
    toast((result && result.message) || "邮件发送失败");
  };
  const cancelBtn = card.querySelector("[data-md-cancel]");
  if(cancelBtn) cancelBtn.onclick = async ()=>{
    cancelBtn.disabled = true;
    const result = await mailDraftRequest("cancel", {});
    removeMailDraftCards();
    MAIL_DRAFT_STATE = null;
    toast((result && result.message) || "已取消邮件草稿");
    await loadChat();
  };
}
function renderMailDraftCard(draft){
  removeMailDraftCards();
  if(!draft || typeof draft !== "object") return;
  const log = $("#chat-log");
  if(!log) return;
  MAIL_DRAFT_STATE = JSON.parse(JSON.stringify(draft));
  const wrap = document.createElement("div");
  wrap.className = "bubble assistant mail-draft-card-wrap";
  wrap.style.maxWidth = "100%";
  wrap.innerHTML = `<div class="mail-draft-card" data-mail-draft-card="1">
    <div class="md-head"><b>📧 邮件草稿待确认</b>${badge("amber", "待确认")}
      <span class="meta">5 分钟内有效 · 可直接修改</span></div>
    <div class="md-field"><label>收件人</label>
      <input data-md-to value="${esc(draft.to || "")}" placeholder="联系人或邮箱"></div>
    <div class="md-field"><label>主题</label>
      <input data-md-subject value="${esc(draft.subject || "")}" placeholder="邮件主题"></div>
    <div class="md-field"><label>正文</label>
      <textarea data-md-body placeholder="邮件正文">${esc(draft.body || "")}</textarea></div>
    <div class="md-field"><label>已绑定附件</label>
      <div class="mail-draft-attachments">${mailDraftAttachmentsHtml(draft)}</div>
      <div class="actions">
        <button class="btn small" type="button" data-md-add>+ 添加附件</button>
        <input type="file" data-md-file multiple hidden
          accept="image/*,.pdf,.doc,.docx,.txt,.md,.zip,.xlsx,.ppt,.pptx">
      </div>
    </div>
    <div class="mail-draft-warning" hidden></div>
    <div class="md-actions">
      <button class="btn primary small" type="button" data-md-confirm>确认发送</button>
      <button class="btn small" type="button" data-md-save>保存修改</button>
      <button class="btn ghost small" type="button" data-md-cancel>取消</button>
    </div>
  </div>`;
  log.appendChild(wrap);
  log.scrollTop = log.scrollHeight;
  bindMailDraftCard(wrap.querySelector(".mail-draft-card"), draft);
}
function setChatSending(busy){
  CHAT_SENDING = Boolean(busy);
  const btn = $("#chat-send-btn");
  if(btn){
    btn.disabled = CHAT_SENDING;
    btn.setAttribute("aria-busy", CHAT_SENDING ? "true" : "false");
  }
}
function appendChatOptimisticUser(log, text, attachments){
  const wrap = document.createElement("div");
  wrap.className = "bubble user chat-optimistic";
  wrap.setAttribute("data-chat-optimistic", "user");
  const textEl = document.createElement("div");
  textEl.className = "chat-optimistic-text";
  textEl.textContent = text;
  wrap.appendChild(textEl);
  if(attachments && attachments.length){
    const box = document.createElement("div");
    box.className = "chat-msg-attachments";
    attachments.forEach(item=>{
      const preview = chatAttachmentPreviewItem(item);
      const row = document.createElement("div");
      row.className = "chat-msg-att";
      if(preview.isImage && preview.src){
        const img = document.createElement("img");
        img.className = "chat-msg-att-thumb";
        img.src = preview.src;
        img.alt = preview.name;
        row.appendChild(img);
      }else{
        const icon = document.createElement("span");
        icon.className = "chat-msg-att-icon" + (preview.isPdf ? " chat-msg-att-pdf" : "");
        icon.textContent = preview.isPdf ? "PDF" : "📎";
        row.appendChild(icon);
      }
      const name = document.createElement("span");
      name.className = "chat-msg-att-name";
      name.textContent = preview.name;
      row.appendChild(name);
      if(preview.isPdf && preview.pdfLabel){
        const meta = document.createElement("span");
        meta.className = "chat-msg-att-meta";
        meta.textContent = preview.pdfLabel;
        row.appendChild(meta);
      }
      box.appendChild(row);
    });
    wrap.appendChild(box);
  }
  log.appendChild(wrap);
  return wrap;
}
function appendChatThinking(log){
  const wrap = document.createElement("div");
  wrap.className = "bubble assistant chat-thinking";
  wrap.setAttribute("data-chat-optimistic", "assistant");
  wrap.setAttribute("role", "status");
  wrap.textContent = CHAT_THINKING_TEXT;
  log.appendChild(wrap);
  return wrap;
}
function replaceChatPlaceholderError(placeholder, message){
  const text = String(message || chatErrorBubbleText());
  const log = $("#chat-log");
  if(placeholder && placeholder.parentNode){
    placeholder.classList.remove("chat-thinking");
    placeholder.classList.add("chat-error");
    placeholder.removeAttribute("role");
    placeholder.textContent = text;
  }else if(log){
    const div = document.createElement("div");
    div.className = "bubble assistant chat-error";
    div.setAttribute("data-chat-optimistic", "assistant");
    div.textContent = text;
    log.appendChild(div);
  }
  if(log) log.scrollTop = log.scrollHeight;
}
function savePendingChat(messageId){
  try{
    localStorage.setItem(CHAT_PENDING_KEY,
      JSON.stringify({id: String(messageId || ""), at: Date.now()}));
  }catch(err){ /* 隐私模式禁用存储时忽略 */ }
}
function readPendingChat(){
  try{
    const raw = localStorage.getItem(CHAT_PENDING_KEY);
    if(!raw) return null;
    const obj = JSON.parse(raw);
    if(!obj || !obj.id) return null;
    if(Date.now() - Number(obj.at || 0) > CHAT_STATUS_POLL_MAX_MS){
      localStorage.removeItem(CHAT_PENDING_KEY);
      return null;
    }
    return {id: String(obj.id), at: Number(obj.at || 0)};
  }catch(err){ return null; }
}
function clearPendingChat(messageId){
  try{
    if(!messageId){ localStorage.removeItem(CHAT_PENDING_KEY); return; }
    const current = readPendingChat();
    if(!current || current.id === String(messageId))
      localStorage.removeItem(CHAT_PENDING_KEY);
  }catch(err){ /* ignore */ }
}
function wakeChatPull(){
  const fn = CHAT_PULL_WAKE;
  CHAT_PULL_WAKE = null;
  if(typeof fn === "function"){
    try{ fn(); }catch(err){}
  }
}
function sleepChatPoll(ms){
  return new Promise(resolve=>{
    let done = false;
    const finish = ()=>{
      if(done) return;
      done = true;
      try{ clearTimeout(timer); }catch(err){}
      if(CHAT_PULL_WAKE === finish) CHAT_PULL_WAKE = null;
      resolve();
    };
    const timer = setTimeout(finish, Math.max(200, Number(ms) || CHAT_STATUS_POLL_MS));
    CHAT_PULL_WAKE = finish;
  });
}
async function fetchChatStatus(messageId){
  return api(chatStatusPath(messageId, CLIENT_ID), {timeoutMs: 15000});
}
async function waitForChatResult(messageId, options){
  options = options || {};
  const deadline = Date.now() + Math.max(1000, Number(options.maxMs) || CHAT_STATUS_POLL_MAX_MS);
  let lastError = null;
  let sawStatus = false;
  while(true){
    let status = null;
    try{
      status = await fetchChatStatus(messageId);
      sawStatus = true;
    }catch(err){
      lastError = err;
      if(Date.now() >= deadline){
        throw new Error(sawStatus ? "处理仍在后台进行，请稍后刷新查看"
          : "网络异常或服务暂不可用");
      }
      await sleepChatPoll((typeof navigator !== "undefined" && navigator.onLine === false)
        ? 5000 : CHAT_STATUS_POLL_MS);
      continue;
    }
    const state = String((status && status.status) || "");
    if(state === "done" && status.result) return status.result;
    if(state === "error"){
      const info = status.error || {};
      throw new Error(typeof info === "string" ? info
        : (info.message || "对话处理失败"));
    }
    if(state === "missing"){
      if(!sawStatus && lastError) throw lastError;
      throw new Error("未找到这条消息的处理结果");
    }
    if(Date.now() >= deadline){
      throw new Error("处理仍在后台进行，请稍后刷新查看");
    }
    await sleepChatPoll(CHAT_STATUS_POLL_MS);
  }
}
async function finishChatSuccess(data, placeholder, pendingAttachments){
  data = data || {};
  const loaded = await loadChat({fromSend: true});
  if(!loaded && placeholder && placeholder.parentNode){
    placeholder.classList.remove("chat-thinking");
    placeholder.classList.add("chat-assistant-reply");
    placeholder.textContent = "";
    const textEl = document.createElement("div");
    textEl.textContent = String(data.reply || "").trim() || "（无回复）";
    placeholder.appendChild(textEl);
    if(data.list_message_id){
      CHAT_LATEST_LIST_MSG_ID = String(data.list_message_id);
      const logEl = $("#chat-log");
      if(logEl){
        logEl.querySelectorAll(".chat-index-list").forEach(el=>el.classList.add("is-stale"));
      }
    }
    const idxNode = buildChatIndexBadgesNode(data, Boolean(data.list_message_id));
    if(idxNode) placeholder.appendChild(idxNode);
    const traces = Array.isArray(data.traces) ? data.traces
      : (Array.isArray(data.trace) ? data.trace : (data.trace ? [data.trace] : []));
    const traceNode = buildChatTraceNode(traces);
    if(traceNode) placeholder.appendChild(traceNode);
    renderMath(placeholder);
  }
  if(data.mail_draft) renderMailDraftCard(data.mail_draft);
  if(data.confirm) appendChatConfirm($("#chat-log"), data.confirm);
  if(data.response && data.response.result && data.response.result.guidance){
    const tip = document.createElement("div");
    tip.className = "bubble assistant";
    tip.innerHTML = `<button class="btn small" data-open-settings="1">去设置里启用 AI 助手</button>`;
    tip.querySelector("[data-open-settings]").onclick = ()=>{
      chatPanel.classList.remove("open");
      $("#settings-toggle").click();
    };
    const logEl = $("#chat-log");
    if(logEl){
      logEl.appendChild(tip);
      logEl.scrollTop = logEl.scrollHeight;
    }
  }
  if(loaded) revokeChatAttachmentUrls(pendingAttachments);
}
async function resumePendingChatPull(){
  if(CHAT_SENDING) return false;
  const pending = readPendingChat();
  if(!pending) return false;
  setChatSending(true);
  let placeholder = null;
  try{
    const log = $("#chat-log");
    if(log && chatPanel && chatPanel.classList.contains("open")){
      placeholder = appendChatThinking(log);
      log.scrollTop = log.scrollHeight;
    }
    const data = await waitForChatResult(pending.id,
      {maxMs: CHAT_STATUS_POLL_MAX_MS});
    clearPendingChat(pending.id);
    await finishChatSuccess(data, placeholder, []);
    return true;
  }catch(err){
    clearPendingChat(pending.id);
    if(placeholder) replaceChatPlaceholderError(placeholder, chatErrorBubbleText(err));
    return false;
  }finally{
    setChatSending(false);
  }
}
async function loadChat(options){
  options = options || {};
  if(CHAT_SENDING && !options.fromSend) return false;
  try{
    initChatTraceSwitch();
    const data = await api("/api/chat" + chatSessionQuery());
    const log = $("#chat-log"); log.innerHTML = "";
    const msgs = data.messages || [];
    let latestListMsgId = "";
    msgs.forEach(msg=>{
      if(msg && msg.role === "assistant" && msg.list_message_id){
        latestListMsgId = String(msg.list_message_id);
      }
    });
    CHAT_LATEST_LIST_MSG_ID = latestListMsgId;
    msgs.forEach(msg=>{
      const div = document.createElement("div");
      div.className = "bubble " + (msg.role === "user" ? "user" : "assistant");
      if(msg.role === "user"){
        div.textContent = msg.content;
      }else{
        const textEl = document.createElement("div");
        textEl.textContent = msg.content;
        div.appendChild(textEl);
        const isLatest = Boolean(msg.list_message_id && String(msg.list_message_id) === latestListMsgId);
        const idxNode = buildChatIndexBadgesNode(msg, isLatest);
        if(idxNode) div.appendChild(idxNode);
        const traceNode = buildChatTraceNode(msg.traces);
        if(traceNode) div.appendChild(traceNode);
      }
      log.appendChild(div); renderMath(div);
    });
    if(data.mail_draft) renderMailDraftCard(data.mail_draft);
    else { removeMailDraftCards(); MAIL_DRAFT_STATE = null; }
    log.scrollTop = log.scrollHeight;
    return true;
  }catch(err){ /* 聊天历史读取失败不打扰主界面 */ return false; }
}
function collectUiContext(){
  const active = document.querySelector("#tabs .tab.active");
  const activeTab = active && active.dataset ? (active.dataset.tab || "") : "";
  const visible = [];
  document.querySelectorAll("#affairs-body details.ddl-card[data-ddl-id], #calendar-mount [data-ddl-id]")
    .forEach(el=>{
      const id = Number(el.dataset ? el.dataset.ddlId : 0);
      if(Number.isFinite(id) && id > 0 && !visible.includes(id)) visible.push(id);
    });
  const filters = (typeof AFFAIRS_FILTER !== "undefined" && AFFAIRS_FILTER) ? {
    status: AFFAIRS_FILTER.status || "",
    course: AFFAIRS_FILTER.course || "",
    kind: AFFAIRS_FILTER.kind || "",
  } : {};
  return {
    tab: activeTab,
    view: (typeof AFFAIRS_VIEW !== "undefined") ? AFFAIRS_VIEW : "",
    filters: filters,
    selected_ddl_id: (typeof SELECTED_DDL_ID !== "undefined" && SELECTED_DDL_ID)
      ? Number(SELECTED_DDL_ID) : null,
    visible_ddl_ids: visible.slice(0, 20),
    target_message_id: CHAT_LATEST_LIST_MSG_ID || "",
    page: String(location.hash || ""),
  };
}
async function sendChatMessage(message){
  if(CHAT_SENDING) return;
  const rawText = String(message||"").trim();
  const pendingAttachments = CHAT_ATTACHMENTS.map(item=>Object.assign({}, item));
  const attachment_ids = pendingAttachments.map(item=>item.id).filter(Boolean);
  if(!rawText && !attachment_ids.length) return;
  if(CHAT_UPLOADING){ toast("附件上传中，请稍候"); return; }
  const displayText = normalizeChatSendText(rawText);
  const messageId = newChatMessageId();
  setChatSending(true);
  let timer = null;
  let placeholder = null;
  try{
    const log = $("#chat-log");
    const input = $("#chat-input");
    if(input) input.value = "";
    clearChatAttachments({keepUrls: true});
    if(log){
      appendChatOptimisticUser(log, displayText, pendingAttachments);
      placeholder = appendChatThinking(log);
      log.scrollTop = log.scrollHeight;
    }
    savePendingChat(messageId);
    const request = api("/api/chat",{method:"POST", timeoutMs:CHAT_REQUEST_TIMEOUT_MS,
      body:JSON.stringify({message:displayText, client_id:CLIENT_ID,
        message_id:messageId, attachment_ids, ui_context:collectUiContext(),
        debug_trace:readChatTraceLevel() !== "compact"})});
    const timeoutPromise = new Promise((_, reject)=>{
      timer = setTimeout(()=>reject(new Error("请求超时")), CHAT_REQUEST_TIMEOUT_MS);
    });
    let data = null;
    let requestError = null;
    try{
      data = await Promise.race([request, timeoutPromise]);
    }catch(reqErr){
      requestError = reqErr;
      data = null;
    }
    if(timer){ clearTimeout(timer); timer = null; }
    if(!data || data.pending){
      // 断线 / 切网 / 超时 / 服务端仍在处理：按原消息 ID 拉回，绝不重发 POST。
      try{
        data = await waitForChatResult(messageId,
          {maxMs: CHAT_STATUS_POLL_MAX_MS});
      }catch(pullErr){
        const missing = pullErr && pullErr.message === "未找到这条消息的处理结果";
        throw ((missing && requestError) ? requestError : pullErr) || pullErr;
      }
    }
    clearPendingChat(messageId);
    await finishChatSuccess(data, placeholder, pendingAttachments);
  }catch(err){
    clearPendingChat(messageId);
    const logEl = $("#chat-log");
    if(logEl) logEl.scrollTop = logEl.scrollHeight;
    replaceChatPlaceholderError(placeholder, chatErrorBubbleText(err));
  }finally{
    if(timer) clearTimeout(timer);
    setChatSending(false);
  }
}
$("#chat-form").onsubmit = async (event)=>{
  event.preventDefault();
  if(CHAT_SENDING) return;
  const input = $("#chat-input");
  const message = input.value.trim();
  if(!message && !CHAT_ATTACHMENTS.length) return;
  if(CHAT_UPLOADING){ toast("附件上传中，请稍候"); return; }
  await sendChatMessage(message);
};

/* ---------- 插件 JS 接口 ---------- */
window.FolioForge = {
  api, action, toast, esc, badge, renderMath, mdToHtml, mdInline, fmtWhen, fmtSize,
  fmtDdlWindow,
  fmtStatus, STATUS_CLS, KIND_BADGE, LECTURE_BADGE, REPEAT_LABELS,
  switchTab, openDrawer, closeDrawer, openPdf, openMaterial, openArtifact,
  openLecture, openStudio, bindEmptyActions, openPluginCenter,
  openPluginSettings, registerSettings, setTabBadge,
  registerCalendarView, hasTab, notifyDdlChanged,
  openDdlQuickAdd, openCalendarWeek,
  openAffairsUnconfirmed: ()=>{
    AFFAIRS_VIEW = "list";
    AFFAIRS_FILTER.status = "pending";
    AFFAIRS_FILTER.kind = "unconfirmed";
    switchTab("affairs");
    if(LAST_AFFAIRS) renderAffairsList(LAST_AFFAIRS);
  },
  openPairingModal, copyPlainText,
  askAssistant,
  withSemester: semesterized, readOnly: READ_ONLY,
  affairsView: ()=>AFFAIRS_VIEW,
  affairsFilter: ()=>Object.assign({}, AFFAIRS_FILTER),
  selectedDdlId: ()=>SELECTED_DDL_ID,
  refreshOverview: ()=>loadToday(),
  spaces: ()=>SPACES,
  overview: ()=>LAST_OVERVIEW,
  registerTab: (id, render)=>{ TAB_RENDERERS[id] = render; },
  emptyButton: (kind,label,primary)=>
    `<button class="btn ${primary?"primary":""} small" data-empty="${esc(kind)}">${esc(label)}</button>`,
};

/* ---------- 多端伴侣：手机/平板布局、PWA 与 SSE ---------- */
function closeMobileMenu(){
  document.body.classList.remove("sheet-open");
  const sheet = $("#mobile-sheet");
  if(sheet) sheet.classList.remove("open");
  const toggle = $("#mobile-more-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "false");
}
function closeAffairsAside(){
  document.body.classList.remove("aside-open");
  const toggle = $("#affairs-aside-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "false");
}
function closeMobilePanels(){
  closeMobileMenu();
  closeAffairsAside();
}
function mobileMenuItems(){
  const base = [
    {id:"today", label:"今日概览", icon:"⌂"},
    {id:"spaces", label:"空间与资料", icon:"▤"},
    {id:"affairs", label:"事务与监控", icon:"☑"},
  ];
  const plugins = (PLUGIN_META.nav_tabs || []).map(tab=>({
    id:tab.id, label:tab.label || tab.id, icon:tab.icon || "•",
    badge: Math.max(0, Math.floor(Number(tab.badge || 0))),
  }));
  const seen = new Set();
  return base.concat(plugins).filter(item=>{
    if(seen.has(item.id)) return false;
    seen.add(item.id); return true;
  });
}
function openMobileMenu(){
  const body = $("#mobile-sheet-body");
  const sheet = $("#mobile-sheet");
  if(!body || !sheet) return;
  closeAffairsAside();
  const active = (document.querySelector("#tabs .tab.active") || {}).dataset || {};
  const activeId = active.tab || "today";
  const nav = mobileMenuItems().map(item=>`
    <button type="button" class="mobile-sheet-item ${item.id===activeId?"active":""}"
      data-mobile-tab="${esc(item.id)}"><i>${esc(item.icon)}</i><span>${esc(item.label)}${Number(item.badge||0)>0?`<span class="tab-unread">${Number(item.badge)>99?"99+":Number(item.badge)}</span>`:""}</span></button>`).join("");
  body.innerHTML = `
    <div class="mobile-sheet-section">页面</div>
    <div class="mobile-sheet-grid">${nav}</div>
    <div class="mobile-sheet-section">工具</div>
    <div class="mobile-sheet-grid">
      <button type="button" class="mobile-sheet-item" data-mobile-action="search"><i>⌕</i><span>搜索</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="plugins"><i>◎</i><span>插件中心</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="affairs-panel"><i>▤</i><span>监控 / 课表</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="calendar-subscribe"><i>▦</i><span>日历订阅</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="settings"><i>⚙</i><span>设置</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="desktop"><i>▣</i><span>电脑布局</span></button>
    </div>
    <div class="mobile-sheet-section">快捷操作</div>
    <div class="mobile-sheet-grid">
      <button type="button" class="mobile-sheet-item" data-mobile-action="smart-parse"><i>✎</i><span>智能解析待办</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="watch-run"><i>◎</i><span>预览监控</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="notify-preview"><i>✉</i><span>预览通知</span></button>
      <button type="button" class="mobile-sheet-item" data-mobile-action="brief-build"><i>☀</i><span>生成简报</span></button>
    </div>`;
  body.querySelectorAll("[data-mobile-tab]").forEach(btn=>{
    btn.onclick = ()=>{
      closeMobilePanels();
      switchTab(btn.dataset.mobileTab);
    };
  });
  body.querySelectorAll("[data-mobile-action]").forEach(btn=>{
    btn.onclick = ()=>{
      const action = btn.dataset.mobileAction;
      closeMobilePanels();
      if(action === "desktop"){
        try{
          const url = new URL(location.href);
          url.searchParams.set("layout", "desktop");
          location.href = url.href;
        }catch(e){ location.href = "?layout=desktop"; }
        return;
      }
      if(action === "affairs-panel"){
        switchTab("affairs");
        setTimeout(openAffairsAside, 40);
        return;
      }
      const targets = {
        "search":"#global-search", "plugins":"#plugin-center",
        "settings":"#settings-toggle", "calendar-subscribe":"#calendar-subscribe",
        "smart-parse":"#smart-parse-menu", "watch-run":"#watch-run",
        "notify-preview":"#notify-preview", "brief-build":"#brief-build",
      };
      const target = targets[action] && $(targets[action]);
      if(target) target.click();
    };
  });
  document.body.classList.add("sheet-open");
  sheet.classList.add("open");
  const toggle = $("#mobile-more-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "true");
}
function syncMobileNav(name){
  const map = {today:"today", affairs:"affairs", notes:"notes",
               recall:"recall", chat:"chat"};
  $$("#mobile-nav [data-mobile-go]").forEach(btn=>{
    const active = map[btn.dataset.mobileGo] === name;
    btn.classList.toggle("active", active);
    if(active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  closeMobilePanels();
}
function mobileGo(target){
  const map = {today:"today", affairs:"affairs", notes:"notes", recall:"recall",
               chat:"chat"};
  const dest = map[target] || "today";
  closeMobilePanels();
  if(dest === "chat"){
    chatPanel.classList.add("open");
    syncMobileNav("chat");
    return;
  }
  if(dest !== "today" && dest !== "affairs" && !hasTab(dest)){
    toast("该页面需要先在插件中心启用对应插件");
    return;
  }
  switchTab(dest);
}
$$("#mobile-nav [data-mobile-go]").forEach(btn=>{
  btn.onclick = ()=>mobileGo(btn.dataset.mobileGo);
});
const mobileMoreToggle = $("#mobile-more-toggle");
if(mobileMoreToggle) mobileMoreToggle.onclick = openMobileMenu;
const mobileSheetClose = $("#mobile-sheet-close");
if(mobileSheetClose) mobileSheetClose.onclick = closeMobileMenu;
const mobileSheetMask = $("#mobile-sheet-mask");
if(mobileSheetMask) mobileSheetMask.onclick = closeMobileMenu;
const affairsAsideToggle = $("#affairs-aside-toggle");
function openAffairsAside(){
  closeMobileMenu();
  if(typeof AFFAIRS_VIEW !== "undefined" && AFFAIRS_VIEW !== "list"){
    setAffairsView("list");
  }
  document.body.classList.add("aside-open");
  const toggle = $("#affairs-aside-toggle");
  if(toggle) toggle.setAttribute("aria-expanded", "true");
}
if(affairsAsideToggle) affairsAsideToggle.onclick = openAffairsAside;
const affairsAsideClose = $("#affairs-aside-close");
if(affairsAsideClose) affairsAsideClose.onclick = closeAffairsAside;
const affairsAsideMask = $("#affairs-aside-mask");
if(affairsAsideMask) affairsAsideMask.onclick = closeAffairsAside;
document.addEventListener("keydown", event=>{
  if(event.key === "Escape") closeMobilePanels();
});
syncMobileNav("today");

let TABLET_PDF_URL = "";
function selectTabletPdf(url, title){
  TABLET_PDF_URL = String(url || "");
  const frame = $("#tablet-pdf");
  if(frame && TABLET_PDF_URL) frame.src = TABLET_PDF_URL;
  const open = $("#tablet-pdf-open");
  const download = $("#tablet-pdf-download");
  if(open) open.href = TABLET_PDF_URL;
  if(download) download.href = TABLET_PDF_URL;
  const source = $("#tablet-source");
  if(source) source.textContent = title || "已选择 PDF";
  const actions = $("#tablet-pdf-actions");
  if(actions) actions.style.display = TABLET_PDF_URL ? "flex" : "none";
  $$("#tablet-library [data-tablet-pdf]").forEach(btn=>
    btn.classList.toggle("active", btn.dataset.tabletPdf === TABLET_PDF_URL));
}
async function loadTabletLibrary(){
  const wrap = $("#tablet-library");
  if(!wrap) return;
  wrap.innerHTML = `<div class="empty">正在读取合订本与讲义…</div>`;
  const rows = [];
  try{
    const comp = await api("/api/compendiums");
    (comp.entries || []).forEach(entry=>{
      if(entry && entry.pdf_url){
        rows.push({course: entry.space_id || "", title: entry.title || entry.file_name || "合订本",
                   kind: entry.kind_label || "合订本", url: entry.pdf_url});
      }
    });
  }catch(err){ /* 未启用学习插件时跳过 */ }
  try{
    const notes = await api("/api/notes");
    (notes.courses || []).forEach(course=>{
      (course.lectures || []).forEach(lecture=>{
        if(lecture && lecture.pdf && lecture.pdf.url){
          rows.push({course: course.name || course.slug || "",
                     title: lecture.title || lecture.stem || "讲义",
                     kind: lecture.kind_label || "讲义", url: lecture.pdf.url});
        }
      });
    });
  }catch(err){ /* 未启用学习插件时跳过 */ }
  const seen = new Set();
  const unique = rows.filter(row=>{
    if(!row.url || seen.has(row.url)) return false;
    seen.add(row.url); return true;
  }).slice(0, 120);
  if(!unique.length){
    wrap.innerHTML = `<div class="empty">还没有可阅读的 PDF。先在「笔记」页上传合订本或生成讲义。</div>`;
    return;
  }
  wrap.innerHTML = `<div class="tablet-list">${unique.map((row, index)=>`
    <button type="button" data-tablet-pdf="${esc(row.url)}"
      data-tablet-title="${esc(row.course + " · " + row.title)}">
      <b>${esc(row.title)}</b><small>${esc(row.course)} · ${esc(row.kind)}</small>
    </button>`).join("")}</div>`;
  wrap.querySelectorAll("[data-tablet-pdf]").forEach(btn=>{
    btn.onclick = ()=>selectTabletPdf(btn.dataset.tabletPdf, btn.dataset.tabletTitle);
  });
  const first = wrap.querySelector("[data-tablet-pdf]");
  if(first && !TABLET_PDF_URL) selectTabletPdf(first.dataset.tabletPdf, first.dataset.tabletTitle);
}
async function loadTabletCards(){
  const wrap = $("#tablet-cards");
  if(!wrap) return;
  wrap.innerHTML = `<div class="empty">正在读取闪卡…</div>`;
  let rows = [];
  try{
    const recall = await api("/api/recall");
    rows = [...(recall.due || []), ...(recall.upcoming || [])];
  }catch(err){ /* 未启用学习插件时回退看板 */ }
  if(!rows.length){
    try{
      const board = await api("/api/board");
      rows = (board.bricks || []).slice(0, 20);
    }catch(err){ /* 保持空状态 */ }
  }
  if(!rows.length){
    wrap.innerHTML = `<div class="empty">今天没有到期闪卡；启用 Study Pack 后这里会显示知识砖。</div>`;
    return;
  }
  wrap.innerHTML = rows.map(row=>`
    <details class="tablet-card">
      <summary><b>${esc(row.title || row.brick_id || "知识砖")}</b>
        <span class="meta">${esc(row.course_name || row.course || "")} · ${esc(row.kind_label || row.status_label || "知识砖")}</span>
      </summary>
      <div class="md">${mdToHtml(String(row.body_md || "暂无正文，可在看板中查看详情。"))}</div>
    </details>`).join("");
  renderMath(wrap);
}
async function loadTabletWorkspace(){
  if(!TABLET_LAYOUT) return;
  const sub = $("#tablet-sub");
  if(sub) sub.textContent = "左侧选择 PDF 合订本或讲义，右侧对照闪卡与知识砖。";
  await Promise.all([loadTabletLibrary(), loadTabletCards()]);
}
const tabletRefresh = $("#tablet-refresh");
if(tabletRefresh) tabletRefresh.onclick = ()=>loadTabletWorkspace();
const tabletCardsRefresh = $("#tablet-cards-refresh");
if(tabletCardsRefresh) tabletCardsRefresh.onclick = ()=>loadTabletCards();

if(window.BridgeRouterCore){
  const bridgeStore = window.BridgeRouterCore.createIndexedDbStore(window.indexedDB);
  BRIDGE = new window.BridgeRouterCore.BridgeRouter({
    storage: window.localStorage,
    origin: location.origin,
    store: bridgeStore,
    autoListeners: false
  });
  BRIDGE.outbox = new window.BridgeRouterCore.Outbox(bridgeStore, {});
  BRIDGE.persistState();
  if(window.__FOLIO_BOOTSTRAP_TOKEN__) applyBootstrapToken(window.__FOLIO_BOOTSTRAP_TOKEN__);
  window.FOLIOFORGE_BRIDGE = BRIDGE;
  BRIDGE.onForeground(info=>{
    deviceEventRetries = 0;
    wakeChatPull();
    Promise.resolve(resumePendingChatPull()).catch(()=>{});
    if(info && info.online && deviceBridgeEnabled()){
      deviceSseDegraded = false;
      connectDeviceEvents({force: true});
    }
    try{ loadToday(); }catch(err){}
    if(LAST_AFFAIRS) Promise.resolve(loadAffairs()).catch(()=>{});
    try{
      if(chatPanel && chatPanel.classList.contains("open"))
        Promise.resolve(loadChat()).catch(()=>{});
    }catch(err){}
    try{ loadHealth(); }catch(err){}
    if(info && info.replay && info.replay.replayed){
      toast("离线暂存已回放 " + info.replay.replayed + " 条");
    }
  });
}
let deviceEventSource = null;
let deviceEventRetries = 0;
let deviceEventTimer = null;
let deviceEventReadyTimer = null;
let deviceEventWatchdog = null;
let deviceEventLastBeat = 0;
let devicePollTimer = null;
let devicePollInterval = 3000;
let deviceSseProbeTimer = null;
let deviceSseDegraded = false;
let pwaRegistration = null;
let deviceHeartbeatTimer = null;
function deviceBridgeEnabled(){
  return (PLUGIN_META.plugins || []).some(
    plugin=>plugin.id === "device_bridge" && plugin.enabled);
}
async function devicePollTick(){
  if(!deviceBridgeEnabled()){ stopDevicePolling(); return; }
  if(document.visibilityState === "hidden") return;
  wakeChatPull();
  Promise.resolve(resumePendingChatPull()).catch(()=>{});
  try{ await Promise.resolve(loadToday()).catch(()=>{}); }catch(err){}
  if(LAST_AFFAIRS){ try{ await Promise.resolve(loadAffairs()).catch(()=>{}); }catch(err){} }
  try{
    if(chatPanel.classList.contains("open"))
      await Promise.resolve(loadChat()).catch(()=>{});
  }catch(err){}
  try{ loadHealth(); }catch(err){}
}
function scheduleDevicePoll(){
  if(devicePollTimer || !deviceSseDegraded) return;
  devicePollTimer = setTimeout(async ()=>{
    devicePollTimer = null;
    if(!deviceBridgeEnabled() || !deviceSseDegraded){ return; }
    await devicePollTick();
    if(deviceSseDegraded && !devicePollTimer){
      devicePollInterval = Math.min(10000, devicePollInterval + 1500);
      scheduleDevicePoll();
    }
  }, devicePollInterval);
}
function startDevicePolling(){
  if(!deviceBridgeEnabled()) return;
  deviceSseDegraded = true;
  if(!devicePollTimer){
    devicePollInterval = 3000;
    scheduleDevicePoll();
  }
  if(!deviceSseProbeTimer){
    deviceSseProbeTimer = setTimeout(probeDeviceEventsRecovery, 15000);
  }
}
function stopDevicePolling(){
  if(devicePollTimer){ clearTimeout(devicePollTimer); devicePollTimer = null; }
  if(deviceSseProbeTimer){ clearTimeout(deviceSseProbeTimer); deviceSseProbeTimer = null; }
  devicePollInterval = 3000;
  deviceSseDegraded = false;
}
function clearDeviceReadyTimer(){
  if(deviceEventReadyTimer){
    clearTimeout(deviceEventReadyTimer);
    deviceEventReadyTimer = null;
  }
}
function closeDeviceEventSource(){
  clearDeviceReadyTimer();
  if(deviceEventWatchdog){ clearInterval(deviceEventWatchdog); deviceEventWatchdog = null; }
  if(deviceEventSource){ try{ deviceEventSource.close(); }catch(err){} }
  deviceEventSource = null;
}
function disconnectDeviceEvents(){
  if(deviceEventTimer){ clearTimeout(deviceEventTimer); deviceEventTimer = null; }
  closeDeviceEventSource();
  stopDevicePolling();
}
function deviceEventsUrl(){
  let origin = location.origin;
  const base = (BRIDGE && BRIDGE.activeUrl) ? BRIDGE.activeUrl : location.origin;
  try{ origin = new URL(base, location.href).origin; }catch(err){ origin = location.origin; }
  const sameOrigin = origin === location.origin;
  const token = (BRIDGE && BRIDGE.getToken) ? BRIDGE.getToken() : "";
  let url = (sameOrigin ? "" : origin) + "/api/device_bridge/events";
  if(!sameOrigin && token) url += "?token=" + encodeURIComponent(token);
  return url;
}
function downgradeDeviceEvents(reason){
  closeDeviceEventSource();
  deviceSseDegraded = true;
  deviceEventRetries = 3;
  startDevicePolling();
}
function probeDeviceEventsRecovery(){
  deviceSseProbeTimer = null;
  if(!deviceSseDegraded || !deviceBridgeEnabled()) return;
  if(document.visibilityState === "hidden"){
    deviceSseProbeTimer = setTimeout(probeDeviceEventsRecovery, 15000);
    return;
  }
  const probe = (BRIDGE && BRIDGE.race) ? BRIDGE.race() : Promise.resolve();
  Promise.resolve(probe).then(()=>{
    if(!deviceSseDegraded) return;
    connectDeviceEvents({probe: true});
  }).catch(()=>{});
  deviceSseProbeTimer = setTimeout(probeDeviceEventsRecovery, 15000);
}
function connectDeviceEvents(options){
  options = options || {};
  if(!window.EventSource || !deviceBridgeEnabled()){
    if(!window.EventSource) startDevicePolling();
    return;
  }
  if(deviceEventSource && !options.force) return;
  if(deviceEventSource){ closeDeviceEventSource(); }
  if(deviceEventTimer){ clearTimeout(deviceEventTimer); deviceEventTimer = null; }
  try{
    const url = deviceEventsUrl();
    const source = new EventSource(url);
    deviceEventSource = source;
    deviceEventLastBeat = Date.now();
    const beat = ()=>{ deviceEventLastBeat = Date.now(); };
    deviceEventReadyTimer = setTimeout(()=>{
      if(deviceEventSource === source) downgradeDeviceEvents("ready_timeout");
    }, 20000);
    if(deviceEventWatchdog) clearInterval(deviceEventWatchdog);
    deviceEventWatchdog = setInterval(()=>{
      if(deviceEventSource !== source) return;
      if(Date.now() - deviceEventLastBeat > 22000){
        downgradeDeviceEvents("heartbeat_timeout");
      }
    }, 2000);
    source.onopen = ()=>{ beat(); deviceEventRetries = 0; };
    source.addEventListener("ready", ()=>{
      beat();
      clearDeviceReadyTimer();
      deviceEventRetries = 0;
      stopDevicePolling();
      deviceSseDegraded = false;
    });
    source.addEventListener("heartbeat", ()=>{
      beat();
      deviceEventRetries = 0;
    });
    source.addEventListener("ddl_changed", ()=>{
      beat();
      devicePollInterval = 3000;
      loadToday();
      if(LAST_AFFAIRS) loadAffairs();
    });
    source.addEventListener("chat_changed", ()=>{
      beat();
      wakeChatPull();
      if(chatPanel.classList.contains("open")) loadChat();
    });
    source.addEventListener("delivery_changed", ()=>{
      beat();
      if(LAST_AFFAIRS) loadAffairs();
    });
    source.addEventListener("notify_changed", ()=>{ beat(); loadHealth(); });
    source.addEventListener("disabled", ()=>{
      if(deviceEventSource === source) closeDeviceEventSource();
    });
    source.addEventListener("busy", ()=>{
      if(deviceEventSource === source) closeDeviceEventSource();
      startDevicePolling();
    });
    source.onerror = ()=>{
      if(deviceEventSource !== source) return;
      clearDeviceReadyTimer();
      closeDeviceEventSource();
      if(deviceEventRetries >= 3){ startDevicePolling(); return; }
      deviceEventRetries += 1;
      deviceEventTimer = setTimeout(()=>connectDeviceEvents(), 2000 * deviceEventRetries);
    };
  }catch(err){ closeDeviceEventSource(); startDevicePolling(); }
}
function deviceHeartbeatAllowed(){
  const host = String(location.hostname || "").toLowerCase();
  return !["localhost", "127.0.0.1", "::1"].includes(host);
}
function sendDeviceHeartbeat(){
  if(!deviceBridgeEnabled() || !deviceHeartbeatAllowed()) return;
  bridgeFetch("/api/device-bridge/tunnel/heartbeat", {
    method:"POST", credentials:"same-origin",
    headers:{"Content-Type":"application/json"}, body:"{}"
  }).catch(()=>{});
}
function startDeviceHeartbeat(){
  if(!deviceBridgeEnabled() || !deviceHeartbeatAllowed()) return;
  if(deviceHeartbeatTimer) return;
  sendDeviceHeartbeat();
  deviceHeartbeatTimer = setInterval(sendDeviceHeartbeat, 5 * 60 * 1000);
  document.addEventListener("visibilitychange", ()=>{
    if(document.visibilityState === "visible") sendDeviceHeartbeat();
  });
}
function stopDeviceHeartbeat(){
  if(deviceHeartbeatTimer){ clearInterval(deviceHeartbeatTimer); deviceHeartbeatTimer = null; }
}
let SW_UPDATE_DISMISSED = false;
function showSwUpdateBanner(){
  if(SW_UPDATE_DISMISSED) return;
  const bar = $("#sw-update-banner");
  if(!bar) return;
  bar.classList.add("show");
  const reloadBtn = $("#sw-update-reload");
  if(reloadBtn && !reloadBtn._bound){
    reloadBtn._bound = true;
    reloadBtn.onclick = ()=>location.reload();
  }
  const dismissBtn = $("#sw-update-dismiss");
  if(dismissBtn && !dismissBtn._bound){
    dismissBtn._bound = true;
    dismissBtn.onclick = ()=>{
      SW_UPDATE_DISMISSED = true;
      bar.classList.remove("show");
    };
  }
}
function bindServiceWorkerUpdates(reg){
  if(!reg || reg._updateBound) return;
  reg._updateBound = true;
  if(reg.waiting && navigator.serviceWorker && navigator.serviceWorker.controller){
    showSwUpdateBanner();
  }
  reg.addEventListener("updatefound", ()=>{
    const worker = reg.installing;
    if(!worker) return;
    worker.addEventListener("statechange", ()=>{
      if(worker.state === "installed" && navigator.serviceWorker && navigator.serviceWorker.controller){
        showSwUpdateBanner();
      }
    });
  });
}
if("serviceWorker" in navigator && !window.__FOLIO_SW_CTRL_BOUND__){
  window.__FOLIO_SW_CTRL_BOUND__ = true;
  let initialController = navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener("controllerchange", ()=>{
    if(initialController) showSwUpdateBanner();
    initialController = navigator.serviceWorker.controller;
  });
}
function applyDeviceBridgeState(){
  const enabled = deviceBridgeEnabled();
  const pairingBtn = document.getElementById("pairing-toggle");
  if(pairingBtn){
    pairingBtn.style.display = enabled ? "" : "none";
    pairingBtn.setAttribute("aria-hidden", enabled ? "false" : "true");
    pairingBtn.disabled = !enabled;
  }
  if(BRIDGE) BRIDGE.disabled = !enabled;
  if(enabled && BRIDGE && typeof BRIDGE.race === "function" && !document._bridgeRaced){
    document._bridgeRaced = true;
    Promise.resolve(BRIDGE.race()).then(()=>BRIDGE.replayOutbox()).then(result=>{
      if(result && result.replayed) toast("离线暂存已回放 " + result.replayed + " 条");
    }).catch(()=>{});
  }
  let manifest = document.getElementById("folioforge-pwa-manifest");
  if(enabled){
    if(!manifest){
      manifest = document.createElement("link");
      manifest.id = "folioforge-pwa-manifest";
      manifest.rel = "manifest";
      manifest.href = "/manifest.webmanifest";
      document.head.appendChild(manifest);
    }
    const apple = document.createElement("link");
    apple.rel = "apple-touch-icon";
    apple.href = "/plugin-assets/device_bridge/web/icons/icon-192.png";
    if(!document.getElementById("folioforge-apple-icon")){
      apple.id = "folioforge-apple-icon";
      document.head.appendChild(apple);
    }
    if("serviceWorker" in navigator && window.isSecureContext && !pwaRegistration){
      navigator.serviceWorker.register("/sw.js").then(reg=>{
        pwaRegistration = reg;
        bindServiceWorkerUpdates(reg);
      }).catch(()=>{});
    }
    connectDeviceEvents();
    startDeviceHeartbeat();
  }else{
    stopDeviceHeartbeat();
    if(manifest) manifest.remove();
    const apple = document.getElementById("folioforge-apple-icon");
    if(apple) apple.remove();
    disconnectDeviceEvents();
    if("serviceWorker" in navigator){
      navigator.serviceWorker.getRegistrations().then(rows=>{
        rows.forEach(row=>{
          const script = row.active && row.active.scriptURL || "";
          if(script.endsWith("/sw.js")) row.unregister().catch(()=>{});
        });
      }).catch(()=>{});
      pwaRegistration = null;
    }
  }
}


const FOREGROUND_SYNC_DEBOUNCE_MS = 4000;
let FOREGROUND_SYNC = null;
async function refreshInfoFeedUnread(reason){
  const knownPlugins = (PLUGIN_META.plugins || []);
  if(knownPlugins.length && !pluginEnabled("info_feed")) return null;
  const data = await api("/api/info_feed?summary=1");
  applyInfoFeedSummary(data, reason);
  writeHomeSnapshot({info_feed: data});
  return data;
}
function runForegroundInstantSync(reason){
  // 切回前台先用本地快照 0ms 渲染，再并行刷新健康 / 资讯未读 / 守护心跳 / 考前速查 / 概览课表 DDL 与链路复位回放。
  hydrateHomeFromCache();
  wakeChatPull();
  const tasks = [
    checkService(),
    refreshInfoFeedUnread(reason),
    loadDaemonHeartbeats(),
    loadWeaknessSummary(),
    refreshTodayCore(),
    resumePendingChatPull()
  ].map(task=>Promise.resolve(task).catch(()=>null));
  if(BRIDGE && typeof BRIDGE.handleForeground === "function"){
    tasks.push(Promise.resolve().then(()=>BRIDGE.handleForeground(reason)).catch(()=>null));
  }else if(deviceBridgeEnabled()){
    tasks.push(Promise.resolve().then(()=>{
      deviceSseDegraded = false;
      connectDeviceEvents({force: true});
    }).catch(()=>null));
  }
  return Promise.allSettled(tasks);
}
function installForegroundInstantSync(){
  if(FOREGROUND_SYNC) return FOREGROUND_SYNC;
  if(typeof window !== "undefined" && !window.__folioCacheForegroundBound){
    if(document && document.addEventListener){
      document.addEventListener("visibilitychange", ()=>{
        if(document.visibilityState === "visible") hydrateHomeFromCache();
      });
    }
    if(window.addEventListener){
      window.addEventListener("online", ()=>hydrateHomeFromCache());
      window.addEventListener("pageshow", ()=>hydrateHomeFromCache());
    }
    window.__folioCacheForegroundBound = true;
  }
  const core = window.BridgeRouterCore || {};
  if(typeof core.createForegroundSync === "function"){
    FOREGROUND_SYNC = core.createForegroundSync({
      debounceMs: FOREGROUND_SYNC_DEBOUNCE_MS,
      onSync: runForegroundInstantSync
    });
    FOREGROUND_SYNC.install();
    return FOREGROUND_SYNC;
  }
  let lastRunAt = 0;
  let timer = null;
  let pendingReason = "";
  function trigger(reason){
    const now = Date.now();
    if(!timer && now - lastRunAt >= FOREGROUND_SYNC_DEBOUNCE_MS){
      lastRunAt = now;
      Promise.resolve(runForegroundInstantSync(reason)).catch(()=>{});
      return true;
    }
    pendingReason = reason;
    if(timer) return false;
    timer = setTimeout(()=>{
      timer = null;
      lastRunAt = Date.now();
      const nextReason = pendingReason || reason;
      pendingReason = "";
      Promise.resolve(runForegroundInstantSync(nextReason)).catch(()=>{});
    }, Math.max(0, FOREGROUND_SYNC_DEBOUNCE_MS - (now - lastRunAt)));
    return false;
  }
  document.addEventListener("visibilitychange", ()=>{
    if(document.visibilityState === "visible"){
      hydrateHomeFromCache();
      trigger("visibility");
    }
  });
  window.addEventListener("online", ()=>{
    hydrateHomeFromCache();
    trigger("online");
  });
  window.addEventListener("pageshow", ()=>hydrateHomeFromCache());
  FOREGROUND_SYNC = {trigger};
  return FOREGROUND_SYNC;
}

async function checkService(){
  try{
    const health = await api("/api/health");
    if(health && health.asset_version && isDynamicAssetVersion() &&
       String(health.asset_version) !== String(ASSET_VERSION)){
      showSwUpdateBanner();
    }
    DDL_SUBMIT_ENABLED = Boolean(health.ddl_submit);
    AI_STATUS = {
      llm_enabled: Boolean(health.llm_enabled),
      llm_mode: health.llm_mode || "",
      assistant_tools: Array.isArray(health.assistant_tools) ? health.assistant_tools : []
    };
    renderAssistantMeta();
    const statusEl = $("#service-status");
    if(statusEl) statusEl.classList.remove("offline");
    return health;
  }
  catch(err){
    const statusEl = $("#service-status");
    if(statusEl) statusEl.classList.add("offline");
    return null;
  }
}
/* 同步首帧水合：脚本解析到此立即用本地快照渲染，不等待网络请求、插件注册或 BridgeRouter 探测。 */
hydrateHomeFromCache();
document.addEventListener("DOMContentLoaded", async ()=>{
  AFFAIRS_VIEW = readAffairsView();
  hydrateHomeFromCache();
  const coldFast = refreshHomeFastData("cold_start");
  try{
    const calMode = new URLSearchParams(location.search || "").get("cal");
    if(calMode === "month" || calMode === "week"){
      CALENDAR_MOUNT_OPTIONS = {mode: calMode};
    }
  }catch(e){ /* 不支持 URLSearchParams 时忽略深链参数 */ }
  try{ await loadSemesters(); }catch(err){ /* 学期注册表不可用时保持默认值 */ }
  try{ await refreshPlugins(false, true); }catch(err){ /* 插件清单不可用时保持基础三标签 */ }
  hydrateHomeFromCache();
  await Promise.allSettled([coldFast, loadHealth()]);
  loadChat(); bindEmptyActions(document);
  Promise.resolve(resumePendingChatPull()).catch(()=>{});
  refreshImportSpaceSelect(); bindImportHub();
  let initial = (location.hash||"").replace("#","").split("/")[0];
  if(initial === "ddl") initial = "affairs";
  if(initial === "affairs") AFFAIRS_FILTER.status = "pending";
  if(initial && (BASE_TABS[initial] || (PLUGIN_META.nav_tabs||[]).some(t=>t.id===initial)
      || PLUGIN_ROUTE_INFO[initial])){
    switchTab(initial, {skipFetch: initial === "today"});
  }else{
    switchTab("today", {skipFetch: true});
  }
  window.addEventListener("hashchange", ()=>{
    let hashTab = (location.hash||"").replace("#","").split("/")[0];
    if(hashTab === "ddl"){
      AFFAIRS_FILTER.status = "pending";
      hashTab = "affairs";
    }
    if(!hashTab) return;
    if(BASE_TABS[hashTab] || (PLUGIN_META.nav_tabs||[]).some(t=>t.id===hashTab)
       || PLUGIN_ROUTE_INFO[hashTab]){
      switchTab(hashTab);
    }
  });
  maybeShowSetupWizard();
  installForegroundInstantSync();
});
$("#plugin-center").onclick = ()=>openPluginCenter();
</script>
</body>
</html>
"""
