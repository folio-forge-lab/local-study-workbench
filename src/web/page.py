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
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>FolioForge · 个人事务与空间工作台</title>
<link rel="stylesheet" href="/assets/katex/katex.min.css">
<style>
:root{
  --bg:#f5f7fb;--card:#ffffff;--ink:#1d1d1f;--text:#27272a;
  --muted:#64748b;--faint:#94a3b8;--line:#e6e8ef;--line-2:#d0d5e2;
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
.tabs{display:flex;align-items:center;gap:4px;flex-wrap:nowrap;overflow-x:auto;flex:1;
  min-width:0;scrollbar-width:none;-ms-overflow-style:none;padding:2px}
.tabs::-webkit-scrollbar{display:none}
.tab{flex:none;border:1px solid transparent;background:transparent;color:var(--muted);
  border-radius:9px;padding:7px 12px;font-size:13px;font-weight:550;cursor:pointer;
  white-space:nowrap;display:inline-flex;align-items:center;min-height:34px}
.tab:hover{background:var(--soft);color:var(--text)}
.tab.active{background:#fff;color:var(--blue);border-color:rgba(37,99,235,.18);
  box-shadow:var(--shadow-1);font-weight:650}
.tab .tab-icon{margin-right:4px;font-size:12px;opacity:.85}
.top-actions{display:flex;align-items:center;gap:8px;flex:none}
.svc{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);
  background:var(--soft);border:1px solid var(--line);border-radius:var(--radius-pill);
  padding:4px 10px;white-space:nowrap}
.svc i{width:7px;height:7px;border-radius:50%;background:var(--green);display:inline-block}
.svc.offline i{background:var(--red)}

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
.pdf-frame{width:100%;height:72vh;border:0;border-radius:10px;background:var(--soft)}
.drawer img.preview{max-width:100%;border-radius:10px;box-shadow:var(--shadow)}
#chat-panel{position:fixed;top:0;right:0;width:min(430px,100vw);height:100vh;background:#fff;
  border-left:1px solid var(--line);box-shadow:-8px 0 24px rgba(15,23,42,.12);
  transform:translateX(102%);transition:transform .18s ease;z-index:42;display:flex;flex-direction:column}
#chat-panel.open{transform:none}
#chat-panel header{display:flex;align-items:center;gap:8px;padding:10px 12px;
  border-bottom:1px solid var(--line)}
#chat-log{flex:1;overflow:auto;padding:12px}
.bubble{max-width:90%;margin:6px 0;padding:8px 11px;border-radius:11px;
  white-space:pre-wrap;word-break:break-word;font-size:13px}
.bubble.user{margin-left:auto;background:var(--blue-soft)}
.bubble.assistant{background:var(--soft)}
#chat-form{display:flex;gap:8px;padding:10px;border-top:1px solid var(--line)}
#chat-form textarea{min-height:44px;flex:1}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#111827;
  color:#fff;border-radius:9px;padding:8px 15px;font-size:12.5px;opacity:0;
  pointer-events:none;transition:opacity .2s;z-index:60;max-width:90vw;text-align:center}
#toast.show{opacity:.96}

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
  transition:opacity .18s;z-index:50}
.modal-mask.open{opacity:1;pointer-events:auto}
.modal{position:fixed;left:50%;top:50%;transform:translate(-50%,-46%) scale(.98);opacity:0;
  pointer-events:none;width:min(660px,calc(100vw - 24px));max-height:86vh;overflow:auto;
  background:#fff;border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow-lg);
  z-index:51;transition:opacity .18s,transform .18s}
.modal.open{opacity:1;pointer-events:auto;transform:translate(-50%,-50%) scale(1)}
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

/* ---------- 响应式 ---------- */
@media(max-width:960px){
  .grid2{grid-template-columns:1fr}
  .stat-row{grid-template-columns:repeat(2,1fr);min-width:100%;margin-left:0}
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
    <button class="tab" data-tab="spaces">空间与资料</button>
    <button class="tab" data-tab="affairs">事务与监控</button>
  </nav>
  <div class="top-actions">
    <span class="svc" id="service-status"><i></i>本地</span>
    <button class="btn ghost small" id="plugin-center">插件中心</button>
    <button class="btn ghost small" id="chat-toggle">助手</button>
  </div>
</header>

<main>
  <section class="panel active" id="tab-today">
    <div id="onboarding-slot"></div>
    <div class="card hero">
      <div>
        <h1>今日概览</h1>
        <p class="sub">先清逾期待办，再看活跃空间与监控提醒。</p>
      </div>
      <div class="stat-row" id="overview-stats">
        <div class="stat"><b>—</b><span>活跃空间</span></div>
        <div class="stat"><b>—</b><span>资料文件</span></div>
        <div class="stat"><b>—</b><span>逾期 / 24h 内</span></div>
        <div class="stat"><b>—</b><span>监控提醒</span></div>
      </div>
    </div>
    <div class="grid2">
      <div class="card">
        <div class="card-hd"><h2>今日待办</h2>
          <div class="actions" style="margin-left:auto">
            <button class="btn small" data-empty="ddl">添加待办</button>
            <button class="btn ghost small" data-empty="affairs">全部待办</button>
          </div></div>
        <div id="today-ddls"></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>活跃空间</h2>
          <div class="actions" style="margin-left:auto">
            <button class="btn ghost small" data-empty="spaces">打开空间</button>
          </div></div>
        <div id="today-spaces"></div>
      </div>
    </div>
    <div class="card">
      <div class="card-hd"><h2>监控提醒</h2><span class="sub">网页变动与公告事件</span></div>
      <div id="today-events"></div>
    </div>
    <div class="grid2" id="plugin-widgets" style="display:none"></div>
  </section>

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
    <div id="spaces-body"></div>
  </section>

  <section class="panel" id="tab-affairs">
    <div class="card">
      <div class="card-hd">
        <div><h2>事务与监控</h2>
          <p class="sub">DDL 与周期性琐事、网页变动监控、通知队列与日历导出都在这里。</p></div>
        <div class="actions">
          <a class="btn ghost" href="/api/calendar.ics" download="calendar.ics">导出 .ics</a>
          <button class="btn ghost" id="watch-run">预览监控结果</button>
          <button class="btn ghost" id="notify-preview">预览待发通知</button>
          <button class="btn primary small" data-empty="ddl">添加待办</button>
        </div>
      </div>
      <div id="affairs-body"></div>
    </div>
  </section>
</main>

<div class="drawer-mask" id="drawer-mask"></div>
<aside class="drawer" id="drawer">
  <header>
    <b id="drawer-title">预览</b><span class="spacer"></span>
    <button class="btn ghost small" id="drawer-close">关闭</button>
  </header>
  <div class="drawer-body" id="drawer-body"></div>
</aside>

<aside id="chat-panel">
  <header><b>隔离问答</b><span class="spacer"></span>
    <button class="btn ghost small" id="chat-close">关闭</button></header>
  <div id="chat-log"></div>
  <form id="chat-form">
    <textarea id="chat-input" placeholder="输入问题或 /help（历史独立保存）"></textarea>
    <button class="btn primary" type="submit">发送</button>
  </form>
</aside>

<div id="toast"></div>
<div class="modal-mask" id="modal-mask"></div>
<div class="modal" id="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">
  <header><b id="modal-title"></b><span class="spacer"></span>
    <button class="btn ghost small" id="modal-close">关闭</button></header>
  <div class="modal-body" id="modal-body"></div>
</div>

<script defer src="/assets/katex/katex.min.js"></script>
<script defer src="/assets/katex/contrib/auto-render.min.js"></script>
<script>
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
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
const TAB_RENDERERS = {};
const TAB_SCRIPTS = {};
const BASE_TABS = {today: ()=>loadToday(), spaces: ()=>loadSpaces(), affairs: ()=>loadAffairs()};

function toast(text){const t=$("#toast");t.textContent=text;t.classList.add("show");
  clearTimeout(t._timer);t._timer=setTimeout(()=>t.classList.remove("show"),2200);}
function renderMath(node){ if(window.renderMathInElement){ try{
  renderMathInElement(node,{delimiters:[
    {left:"$$",right:"$$",display:true},{left:"$",right:"$",display:false},
    {left:"\\(",right:"\\)",display:false},{left:"\\[",right:"\\]",display:true}
  ],throwOnError:false});}catch(e){} } }
async function api(path, options){
  const res = await fetch(path, Object.assign({headers:{"Content-Type":"application/json"}},options||{}));
  let data; try{ data = await res.json(); }catch(e){ throw new Error("响应不是 JSON"); }
  if(!res.ok || data.ok === false){
    const err = data.error; throw new Error(typeof err === "string" ? err : (err && err.message) || "请求失败");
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

/* ---------- 弹窗 / 抽屉 ---------- */
function showModal(title, html){
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").classList.add("open");
  $("#modal-mask").classList.add("open");
  renderMath($("#modal-body"));
  const first = $("#modal-body input, #modal-body select, #modal-body button");
  if(first) setTimeout(()=>first.focus(), 30);
}
function closeModal(){
  $("#modal").classList.remove("open");
  $("#modal-mask").classList.remove("open");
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
}
function closeDrawer(){
  $("#drawer").classList.remove("open");
  $("#drawer-mask").classList.remove("open");
  $("#drawer-body").innerHTML = "";
}
$("#drawer-close").onclick = closeDrawer;
$("#drawer-mask").onclick = closeDrawer;
document.addEventListener("keydown", e=>{ if(e.key === "Escape") closeDrawer(); });
function openPdf(url, title){
  openDrawer(title || "PDF 预览", `
    <div class="actions" style="margin:0 0 9px">
      <a class="btn small" href="${esc(url)}" target="_blank" rel="noreferrer">新窗口打开</a>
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
  if(rebuild) rebuildNav();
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
function rebuildNav(){
  $$("#tabs .tab[data-plugin-id]").forEach(el=>el.remove());
  $$("main > .panel[data-plugin-id]").forEach(el=>el.remove());
  (PLUGIN_META.nav_tabs || []).forEach(tab=>{
    const btn = document.createElement("button");
    btn.className = "tab";
    btn.dataset.tab = tab.id;
    btn.dataset.pluginId = tab.plugin_id;
    btn.innerHTML = `${tab.icon?`<span class="tab-icon">${esc(tab.icon)}</span>`:""}${esc(tab.label)}`;
    btn.onclick = ()=>switchTab(tab.id);
    $("#tabs").appendChild(btn);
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
            ? badge(entry.enabled?"green":"slate", entry.enabled?"已安装 · 已启用":"已安装 · 已停用")
            : `<button class="btn primary small" data-market-install="${esc(entry.id)}">安装并启用</button>`}
        </div>
      </div>`).join("") : `<div class="empty">没有符合筛选条件的插件。</div>`;
    list.querySelectorAll("[data-market-install]").forEach(btn=>{
      btn.onclick = ()=>installFromMarket(btn.dataset.marketInstall, btn);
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
  productivity:"效率", other:"其他"};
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
  mask.querySelectorAll("input[type=checkbox]").forEach(box=>{
    box.onchange = ()=>{
      const card = box.closest(".setup-card");
      if(card) card.classList.toggle("on", box.checked);
    };
  });
  mask.querySelector("#setup-skip").onclick = async ()=>{
    try{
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

/* ---------- 标签切换 ---------- */
function switchTab(name){
  const isBase = Boolean(BASE_TABS[name]);
  const pluginTab = (PLUGIN_META.nav_tabs||[]).find(tab=>tab.id === name);
  if(!isBase && !pluginTab) name = "today";
  $$("#tabs .tab").forEach(btn=>btn.classList.toggle("active",btn.dataset.tab===name));
  $$("main > .panel").forEach(panel=>panel.classList.toggle("active",panel.id==="tab-"+name));
  try{ history.replaceState(null,"","#"+name); }catch(e){}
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
      await loadScript("/plugin-assets/" + tab.plugin_id + "/" + tab.render);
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
async function loadDemo(btn){
  if(ONBOARDING_BUSY) return;
  ONBOARDING_BUSY = true;
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在写入演示数据…"; }
  try{
    const data = await api("/api/v1/onboarding/demo/load", {method:"POST", body:"{}"});
    toast(data.already ? "演示数据已经在工作区中" : "演示数据已加载");
    switchTab("today");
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
    switchTab("today");
  }catch(err){
    toast("清空演示数据失败：" + err.message);
  }finally{
    ONBOARDING_BUSY = false;
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}
async function openQuickModal(focus){
  if(!LAST_OVERVIEW){
    try{ LAST_OVERVIEW = await api("/api/overview"); }catch(e){ LAST_OVERVIEW = null; }
  }
  const spaces = (LAST_OVERVIEW && LAST_OVERVIEW.spaces) || [];
  const options = [`<option value="">通用 / 未归属</option>`]
    .concat(spaces.map(s=>`<option value="${esc(s.slug)}">${esc(s.name)}</option>`))
    .join("");
  showModal("新建空间 / 添加待办", `
    <div class="form-grid">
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
        <div class="field"><label>领域 / 标签（可选）</label>
          <input id="new-space-domain" placeholder="生活 / 项目 / 学习…"></div>
        <div class="actions"><button class="btn primary" id="create-space-btn">创建空间</button></div>
      </section>
      <section>
        <h3>添加待办</h3>
        <div class="field"><label>标题</label>
          <input id="new-ddl-title" placeholder="例如：提交周报 / 采购补给"></div>
        <div class="field"><label>截止时间</label>
          <input id="new-ddl-due" placeholder="YYYY-MM-DD HH:MM"></div>
        <div class="field"><label>空间（可选）</label>
          <select id="new-ddl-space">${options}</select></div>
        <div class="field"><label>重复周期</label>
          <select id="new-ddl-repeat">
            <option value="">一次性</option>
            <option value="daily">每天</option>
            <option value="weekly">每周</option>
            <option value="monthly">每月</option>
          </select></div>
        <div class="actions"><button class="btn primary" id="create-ddl-btn">添加待办</button></div>
      </section>
    </div>
    <p class="meta" style="margin-top:10px">创建空间后，可把 PDF / Markdown 资料放进空间的资料目录，或打开 Note Studio 生成结构化笔记。</p>`);
  const createSpace = $("#create-space-btn");
  createSpace.onclick = async ()=>{
    const name = $("#new-space-name").value.trim();
    if(!name){ toast("请填写空间名称"); $("#new-space-name").focus(); return; }
    createSpace.disabled = true; createSpace.textContent = "创建中…";
    try{
      const data = await api("/api/v1/onboarding/course", {method:"POST", body:JSON.stringify({
        name, slug:$("#new-space-slug").value.trim(),
        category:$("#new-space-category").value,
        domain:$("#new-space-domain").value.trim()})});
      closeModal();
      toast("空间已创建：" + data.course.name);
      switchTab("spaces");
      loadToday();
    }catch(err){
      toast("创建空间失败：" + err.message);
      createSpace.disabled = false; createSpace.textContent = "创建空间";
    }
  };
  const createDdl = $("#create-ddl-btn");
  createDdl.onclick = async ()=>{
    const title = $("#new-ddl-title").value.trim();
    const due = $("#new-ddl-due").value.trim();
    if(!title || !due){ toast("请填写待办标题和截止时间"); return; }
    createDdl.disabled = true; createDdl.textContent = "添加中…";
    try{
      await action("ddl.add",{course:$("#new-ddl-space").value, title, due,
        repeat:$("#new-ddl-repeat").value});
      closeModal();
      toast("待办已添加");
      switchTab("affairs");
      loadToday();
    }catch(err){
      toast("添加待办失败：" + err.message);
      createDdl.disabled = false; createDdl.textContent = "添加待办";
    }
  };
  setTimeout(()=>{ const target = focus === "ddl" ? $("#new-ddl-title") : $("#new-space-name"); if(target) target.focus(); }, 30);
}
function bindEmptyActions(root){
  (root || document).querySelectorAll("[data-empty]").forEach(btn=>{
    if(btn._bound) return;
    btn._bound = true;
    btn.onclick = ()=>{
      const kind = btn.dataset.empty;
      if(kind === "studio") openStudio(btn);
      else if(kind === "demo") loadDemo(btn);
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
    slot.innerHTML = `<div class="onboard-card demo-banner">
      <div><div class="onboard-kicker">演示数据</div>
        <h2>${life?"正在体验生活与项目演示空间":"正在体验学习演示空间"}</h2>
        <p>${life?"空间、资料、周期性待办与监控事件都是虚构样例；随时可以清空，回到干净工作区。":"课程、知识砖、资料、题库和待办都是虚构样例；随时可以清空，回到干净工作区。"}</p></div>
      <div class="onboard-actions">
        <button class="btn small" data-empty="spaces">继续探索</button>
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
          <p>为生活、项目或工作建一个空间，把 PDF / Markdown 资料收进手风琴归档。</p>
          <button class="btn small" data-empty="space">新建空间</button>
        </div>
        <div class="onboard-step">
          <div class="step-head"><div class="step-no">3</div><b>加载生活与项目演示数据</b></div>
          <p>一键写入两个虚构空间、周期性待办与监控事件，先看看完整效果。</p>
          <button class="btn small" data-empty="demo">加载演示数据</button>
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
function markCompleteButtons(root, after){
  root.querySelectorAll("button[data-complete]").forEach(btn=>{
    btn.onclick = async ()=>{
      try{
        const data = await action("ddl.complete",{id:Number(btn.dataset.complete)});
        const next = data && data.item && data.item.next;
        toast(next ? "已完成，已顺延下一期：" + next.due : "已完成待办");
        if(after) after();
      }catch(err){ toast(err.message); }
    };
  });
}
function renderDdlRow(item, tone){
  return `<div class="item">
    <div class="title">${esc(item.title)} ${item.repeat?badge("violet",REPEAT_LABELS[item.repeat]||item.repeat):""}</div>
    <div class="meta">${item.course?esc(item.course)+" · ":""}${esc(item.due||"")}
      ${item.place?" · "+esc(item.place):""}</div>
    <div class="actions">${item.status==="pending"?`<button class="btn small" data-complete="${item.id}">标记完成</button>`:""}
      <button class="btn ghost small" data-empty="affairs">查看详情</button></div>
  </div>`;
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
  try{
    const [overview, affairs] = await Promise.all([
      api("/api/overview"), api("/api/affairs")]);
    LAST_OVERVIEW = overview;
    LAST_AFFAIRS = affairs;
    renderOnboarding(overview);
    const totalDue = overview.ddls.overdue + overview.ddls.within_24h;
    $("#overview-stats").innerHTML = `
      <div class="stat"><b>${(overview.spaces||[]).length}</b><span>活跃空间</span></div>
      <div class="stat"><b>${overview.totals.materials||0}</b><span>资料文件</span></div>
      <div class="stat"><b>${totalDue}</b><span>逾期 / 24h 内</span></div>
      <div class="stat"><b>${overview.events||0}</b><span>监控提醒</span></div>`;
    const buckets = affairs.ddls || {};
    const ddlBox = $("#today-ddls");
    const rows = [].concat(
      (buckets.overdue||[]).slice(0,3),
      (buckets.within_24h||[]).slice(0,3),
      (buckets.within_7d||[]).slice(0,2));
    ddlBox.innerHTML = rows.length ? rows.map(item=>renderDdlRow(item)).join("")
      : ONBOARDING_ACTIVE
      ? `<div class="empty">今天没有逾期或临期待办；先按上方三步引导开始。</div>`
      : `<div class="empty">今天没有逾期或临期待办。
        <div class="empty-actions"><button class="btn primary small" data-empty="ddl">添加第一条待办</button></div></div>`;
    markCompleteButtons(ddlBox, loadToday);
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
    bindEmptyActions($("#tab-today"));
  }catch(err){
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

  return `<article class="card space-card" data-space="${esc(space.slug)}">
    <div class="space-hd">
      <div>
        <h2>${esc(space.name)} ${spaceCategoryBadge(space)}</h2>
        <div class="meta">${esc(space.domain||"通用")} · ${esc(space.semester||"当前阶段")} · ${esc(space.slug)}</div>
      </div>
      <div class="badges">
        ${badge("blue",`笔记 ${(space.lectures||[]).length}`)}
        ${badge("amber",`资料 ${(space.items||[]).length}`)}
        ${artifacts?badge(artifacts.cheatsheet_pdf.exists?"green":"slate", artifacts.cheatsheet_pdf.exists?"速查表就绪":"速查表待生成"):""}
      </div>
      <div class="actions">
        <button class="btn primary" data-open-studio="1">Note Studio</button>
        ${artifacts?`<button class="btn small" data-build-sheet="${esc(space.slug)}">生成速查表</button>
        <button class="btn small" data-sheet="${esc(space.slug)}">查看速查表</button>`:""}
        <button class="btn small" data-refresh="${esc(space.slug)}">刷新资料</button>
      </div>
    </div>
    <div class="space-body">
      <h3 class="sec-title">空间资料 <span class="hint">手风琴按类型 / 年份归档；PDF 内嵌预览，状态可切换</span></h3>
      <div class="materials">${groupHtml}</div>
      <h3 class="sec-title">笔记与讲次 <span class="hint">默认折叠；顶部可一键全部展开 / 收起</span></h3>
      <div class="lectures">${lectures}</div>
      ${studyHtml}
    </div>
  </article>`;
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
    renderSpaces();
  }catch(err){ $("#spaces-body").innerHTML = `<div class="card"><div class="empty">${esc(err.message)}</div></div>`; }
}
function applyFold(){
  $$("#spaces-body details").forEach(d=>{ if(!d.closest(".md")) d.open = ALL_OPEN; });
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
  const rows = [
    ["空间", d.course], ["类型", d.kind], ["地点", d.place],
    ["来源", d.source_label || d.source], ["发布时间", d.published_at],
    ["时间精度", d.time_precision],
    ["重复周期", d.repeat ? (REPEAT_LABELS[d.repeat] || d.repeat) : ""],
    ["截止确认", d.due_confirmed === true ? "已确认" : (d.due_confirmed === false ? "待确认" : "")],
    ["完成时间", d.completed_at], ["完成人", d.completed_by],
  ].filter(([k,v])=>v !== undefined && v !== null && String(v).trim() !== "");
  const attach = (d.attachments||[]).length ? `
    <div class="sec-title" style="margin-top:10px">关联资料 <span class="hint">点击预览，PDF 内嵌打开</span></div>
    ${(d.attachments||[]).map(m=>`<div class="attach-row">
      ${badge((CAT_BADGE[m.category]||["slate","其他"])[0],m.category)}
      <span class="a-name">${esc(m.name)}</span>
      <button class="btn small" data-ddl-preview="${esc(m.key)}">预览</button>
      <a class="btn small" href="${esc(m.url)}" target="_blank" rel="noreferrer">新窗口</a>
    </div>`).join("")}` : "";
  const link = d.link ? `<div class="actions"><a class="btn small" href="${esc(d.link)}"
    target="_blank" rel="noreferrer">打开来源链接</a></div>` : "";
  return `<details class="ddl-card ${tone}">
    <summary>
      ${badge(tone==="red"?"red":tone==="amber"?"amber":tone==="blue"?"blue":"slate",
        d.status==="completed"?"已完成":"待办")}
      ${d.repeat?badge("violet",REPEAT_LABELS[d.repeat]||d.repeat):""}
      <span class="d-title">${esc(d.title)}</span>
      <span class="d-due">${esc(d.due)}</span>
      <span class="meta">#${d.id}${d.course?" · "+esc(d.course):""}</span>
    </summary>
    <div class="d-body">
      ${(d.summary||d.note||d.quote)?`<div class="md" style="margin-bottom:8px">${mdToHtml([d.summary,d.note,d.quote].filter(Boolean).join("\n\n"))}</div>`:""}
      ${rows.length?`<div class="meta-grid">${rows.map(([k,v])=>`<div><b>${esc(k)}</b>${esc(v)}</div>`).join("")}</div>`:""}
      ${(d.sources||[]).length?`<div class="meta">来源：${d.sources.map(s=>esc(s)).join(" · ")}</div>`:""}
      ${link}
      ${attach}
      ${d.status==="pending"?`<div class="actions"><button class="btn primary small" data-complete="${d.id}">标记完成</button></div>`:""}
    </div>
  </details>`;
}
async function loadAffairs(){
  try{
    const data = await api("/api/affairs");
    LAST_AFFAIRS = data;
    const hasDdls = Object.values(data.ddls || {}).some(items => (items || []).length > 0);
    const emptyBanner = hasDdls ? "" : `<div class="onboard-card">
      <div><div class="onboard-kicker">事务</div>
        <h2>还没有待办</h2>
        <p>添加第一条待办；也可以回概览页加载生活与项目演示数据，看看完整的 DDL 与周期性提醒。</p></div>
      <div class="onboard-actions">
        <button class="btn primary small" data-empty="ddl">添加待办</button>
        <button class="btn small" data-empty="demo">加载演示数据</button>
        <button class="btn small" data-empty="today">回到概览</button>
      </div></div>`;
    const section = (title,items,tone)=>`<div class="bucket-title">${badge(tone==="red"?"red":tone==="amber"?"amber":tone==="blue"?"blue":"slate",title)}
      <span class="hint">${items.length} 条</span></div>` +
      (items.map(d=>renderDdl(d,tone)).join("") || `<div class="empty">暂无</div>`);
    const box = $("#affairs-body");
    box.innerHTML = `${emptyBanner}
      <div class="grid2">
        <div>
          ${section("已逾期",data.ddls.overdue,"red")}
          ${section("24 小时内",data.ddls.within_24h,"amber")}
          ${section("7 天内",data.ddls.within_7d,"blue")}
          ${section("更晚",data.ddls.later||[],"slate")}
        </div>
        <div>
          <h3>最新监控事件（${data.events.length}）</h3>
          ${data.events.map(e=>`<div class="item"><div class="title">${esc(e.title)}</div>
            <div class="meta">${esc(e.target)} · ${esc(e.detected_at)}
              ${e.due? " · 截止 "+esc(e.due):""} · ${badge("slate",e.status)}</div>
            ${e.url? `<div class="meta"><a href="${esc(e.url)}" target="_blank" rel="noreferrer">来源链接</a></div>`:""}
            </div>`).join("")||`<div class="empty">暂无监控事件。启用监控规则后，新公告会出现在这里。</div>`}
          <h3>通知队列</h3>
          <div class="meta">待发 ${data.notify.counts.queued} · 待确认 ${data.notify.counts.pending}
            · 已发 ${data.notify.counts.sent} · 失败 ${data.notify.counts.failed}</div>
          <h3>监控规则</h3>
          <div class="meta">${data.watch.enabled?"已启用":"未启用"} ·
            ${(data.watch.targets||[]).map(t=>esc(t)).join("、")||"还没有监控规则"}</div>
          <h3>日历导出</h3>
          <div class="meta">把未完成待办与考试日期导出为 .ics：<a href="${esc((data.calendar||{}).url||"/api/calendar.ics")}"
            download="calendar.ics">下载 calendar.ics</a></div>
        </div>
      </div>`;
    markCompleteButtons(box, ()=>{ loadAffairs(); loadToday(); });
    box.querySelectorAll("[data-ddl-preview]").forEach(btn=>{
      btn.onclick=()=>openMaterial(findMaterial(btn.dataset.ddlPreview));
    });
    bindEmptyActions(box);
  }catch(err){ $("#affairs-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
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

/* ---------- 聊天 ---------- */
const chatPanel = $("#chat-panel");
$("#chat-toggle").onclick = ()=>chatPanel.classList.toggle("open");
$("#chat-close").onclick = ()=>chatPanel.classList.remove("open");
async function loadChat(){
  try{
    const data = await api("/api/chat");
    const log = $("#chat-log"); log.innerHTML = "";
    (data.messages||[]).forEach(msg=>{
      const div = document.createElement("div");
      div.className = "bubble " + (msg.role === "user" ? "user" : "assistant");
      div.textContent = msg.content;
      log.appendChild(div); renderMath(div);
    });
    log.scrollTop = log.scrollHeight;
  }catch(err){ /* 聊天历史读取失败不打扰主界面 */ }
}
$("#chat-form").onsubmit = async (event)=>{
  event.preventDefault();
  const input = $("#chat-input");
  const message = input.value.trim();
  if(!message) return;
  input.value = "";
  try{
    await api("/api/chat",{method:"POST",body:JSON.stringify({message})});
    loadChat();
  }catch(err){ toast(err.message); }
};

/* ---------- 插件 JS 接口 ---------- */
window.FolioForge = {
  api, action, toast, esc, badge, renderMath, mdToHtml, fmtSize, fmtStatus,
  STATUS_CLS, KIND_BADGE, LECTURE_BADGE, REPEAT_LABELS,
  switchTab, openDrawer, closeDrawer, openPdf, openMaterial, openArtifact,
  openLecture, openStudio, bindEmptyActions, openPluginCenter,
  refreshOverview: ()=>loadToday(),
  spaces: ()=>SPACES,
  overview: ()=>LAST_OVERVIEW,
  registerTab: (id, render)=>{ TAB_RENDERERS[id] = render; },
  emptyButton: (kind,label,primary)=>
    `<button class="btn ${primary?"primary":""} small" data-empty="${esc(kind)}">${esc(label)}</button>`,
};

/* ---------- 启动 ---------- */
async function checkService(){
  try{ await api("/api/health"); $("#service-status").classList.remove("offline"); }
  catch(err){ $("#service-status").classList.add("offline"); }
}
document.addEventListener("DOMContentLoaded", async ()=>{
  try{ await refreshPlugins(false, true); }catch(err){ /* 插件清单不可用时保持基础三标签 */ }
  checkService(); loadChat(); bindEmptyActions(document);
  const initial = (location.hash||"").replace("#","");
  if(initial && (BASE_TABS[initial] || (PLUGIN_META.nav_tabs||[]).some(t=>t.id===initial))){
    switchTab(initial);
  }else{
    switchTab("today");
  }
  maybeShowSetupWizard();
});
$("#plugin-center").onclick = ()=>openPluginCenter();
</script>
</body>
</html>
"""
