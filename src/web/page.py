# -*- coding: utf-8 -*-
"""五标签页 Web 控制台页面（单文件、零外部 CDN、离线 KaTeX）。

设计目标：
* 统一 Design Tokens：卡片圆角、柔和阴影、字体字重层级、语义色徽章；
* 单讲笔记默认折叠，支持全局展开/收起与按需懒加载；
* 课程资料按类型/年份折叠成手风琴，支持做题状态与 PDF 内嵌预览；
* DDL 可展开完整元数据，并通过右侧抽屉预览关联资料；
* 窄屏下导航不折行、卡片单列、触控按钮留足间距。
"""
from __future__ import annotations

PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>FolioForge · 学习工作台</title>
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
.course-block{border:1px solid var(--line);border-radius:12px;padding:12px;margin-bottom:12px;
  background:#fcfdff}
.course-block h3{margin:0 0 6px;font-size:13.5px}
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

/* ---------- 工坊：课程 / 资料 / 单讲 ---------- */
.course-card{padding:0;overflow:hidden}
.course-hd{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap;
  padding:15px 16px 12px;background:linear-gradient(180deg,rgba(37,99,235,.05),transparent)}
.course-hd h2{font-size:16px;letter-spacing:-.01em}
.course-hd .actions{margin-left:auto}
.course-body{padding:0 16px 16px}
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

/* ---------- 新手引导 / 弹窗 ---------- */
.onboard-card{background:linear-gradient(135deg,rgba(37,99,235,.10),rgba(124,58,237,.07)),#fff;
  border:1px solid rgba(37,99,235,.18);border-radius:16px;padding:18px 20px;margin-bottom:14px;
  box-shadow:var(--shadow)}
.onboard-kicker{font-size:11px;font-weight:700;letter-spacing:.14em;color:var(--blue);text-transform:uppercase}
.onboard-card h2{font-size:20px;letter-spacing:-.02em;margin:3px 0 4px}
.onboard-card p{color:var(--muted);font-size:12.5px}
.onboard-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:14px}
.onboard-step{display:flex;gap:10px;background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px}
.onboard-step .step-no{width:26px;height:26px;border-radius:50%;background:var(--blue);color:#fff;
  font-weight:800;display:flex;align-items:center;justify-content:center;flex:none;font-size:12px}
.onboard-step b{display:block;font-size:13px;margin-bottom:2px}
.onboard-step p{font-size:11.5px;color:var(--muted);margin:0 0 8px}
.onboard-step .btn{width:100%}
.onboard-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
.demo-banner{display:flex;justify-content:space-between;gap:12px;align-items:center;flex-wrap:wrap;
  background:linear-gradient(135deg,rgba(22,101,52,.08),rgba(37,99,235,.06)),#fff;
  border-color:rgba(22,101,52,.2)}
.demo-banner h2{font-size:16px}
.empty-actions{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.modal-mask{position:fixed;inset:0;background:rgba(15,23,42,.46);opacity:0;pointer-events:none;
  transition:opacity .18s;z-index:50}
.modal-mask.open{opacity:1;pointer-events:auto}
.modal{position:fixed;left:50%;top:50%;transform:translate(-50%,-46%) scale(.98);opacity:0;
  pointer-events:none;width:min(620px,calc(100vw - 24px));max-height:86vh;overflow:auto;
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
  .course-hd{padding:12px 12px 9px}
  .course-hd .actions{margin-left:0;width:100%}
  .course-body{padding:0 12px 12px}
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
    <div><b>FolioForge</b><small>学习工作台</small></div>
  </div>
  <nav class="tabs" id="tabs">
    <button class="tab active" data-tab="today">冲刺</button>
    <button class="tab" data-tab="board">看板</button>
    <button class="tab" data-tab="workshop">工坊</button>
    <button class="tab" data-tab="exam">考试</button>
    <button class="tab" data-tab="affairs">事务</button>
  </nav>
  <div class="top-actions">
    <span class="svc" id="service-status"><i></i>本地</span>
    <button class="btn ghost small" id="chat-toggle">助手</button>
  </div>
</header>

<main>
  <section class="panel active" id="tab-today">
    <div id="onboarding-slot"></div>
    <div class="card hero">
      <div>
        <h1>今日冲刺</h1>
        <p class="sub">先清红色砖块，再处理到期复习与临近 DDL。</p>
      </div>
      <div class="stat-row" id="overview-stats">
        <div class="stat"><b>—</b><span>课程</span></div>
        <div class="stat"><b>—</b><span>砖块</span></div>
        <div class="stat"><b>—</b><span>待复习</span></div>
        <div class="stat"><b>—</b><span>7 天内 DDL</span></div>
      </div>
    </div>
    <div class="grid2">
      <div class="card">
        <div class="card-hd"><h2>Sprint · 今日拆包</h2><span class="badge blue">优先红/黄</span></div>
        <div id="sprint-body"></div>
      </div>
      <div class="card">
        <div class="card-hd"><h2>Recall · 间隔记忆</h2><span class="badge">到期优先</span></div>
        <div id="recall-body"></div>
      </div>
    </div>
  </section>

  <section class="panel" id="tab-board">
    <div class="card">
      <div class="card-hd"><h2>Knowledge Board · 热力图</h2>
        <span class="sub">按讲次统计红 / 黄 / 绿 / 未评</span></div>
      <div id="heatmap"></div>
    </div>
    <div class="card">
      <div class="card-hd"><h2>砖块列表</h2></div>
      <div class="toolbar">
        <input type="search" id="board-search" placeholder="搜索标题 / 考点 / brick_id">
        <select id="board-kind">
          <option value="">全部类型</option>
          <option value="definition">定义</option><option value="theorem">定理</option>
          <option value="method">方法</option><option value="pitfall">易错</option>
          <option value="code">代码</option><option value="note">笔记</option>
        </select>
        <button class="btn ghost" id="board-rebuild">刷新知识砖</button>
      </div>
      <div id="board-list"></div>
    </div>
  </section>

  <section class="panel" id="tab-workshop">
    <div class="card">
      <div class="card-hd">
        <div>
          <h2>笔记工坊</h2>
          <p class="sub">讲义默认折叠；课程资料按类型 / 年份收进手风琴，PDF 直接内嵌预览。</p>
        </div>
        <div class="actions">
          <button class="btn primary" id="open-studio">新建 / 生成笔记</button>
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
    <div id="workshop-body"></div>
  </section>

  <section class="panel" id="tab-exam">
    <div class="card">
      <div class="card-hd"><h2>Mock Exam · 在线笔试 / OJ 限时</h2></div>
      <div class="toolbar">
        <select id="exam-course"></select>
        <select id="exam-mode">
          <option value="written">笔试</option><option value="oj">OJ 限时</option>
        </select>
        <input type="number" id="exam-count" value="5" min="1" max="30" style="width:84px">
        <input type="number" id="exam-seed" placeholder="随机种子（可选）" style="width:130px">
        <button class="btn primary" id="exam-generate">生成试卷</button>
      </div>
      <div id="paper"></div>
    </div>
    <div class="card">
      <div class="card-hd"><h2>图片错题入库</h2><span class="sub">支持 OCR / 视觉钩子，失败时手动补题干</span></div>
      <div class="toolbar">
        <select id="ingest-course"></select>
        <input type="file" id="ingest-image" accept="image/*">
        <input id="ingest-bricks" placeholder="关联知识点（可选，逗号分隔）" style="min-width:260px">
      </div>
      <textarea id="ingest-text" placeholder="手动题干（无本地 OCR 时必填；有图片时优先尝试 OCR/视觉钩子）"></textarea>
      <div class="actions"><button class="btn primary" id="ingest-submit">录入错题</button></div>
    </div>
  </section>

  <section class="panel" id="tab-affairs">
    <div class="card">
      <div class="card-hd">
        <div><h2>DDL 事务中心</h2>
          <p class="sub">点击条目展开完整正文与元数据；关联 PDF 在右侧抽屉内嵌预览。</p></div>
        <div class="actions">
          <button class="btn ghost" id="watch-run">预览监控结果</button>
          <button class="btn ghost" id="notify-preview">预览待发通知</button>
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
const LECTURE_BADGE = {lecture:["blue","讲义"],recitation:["amber","习题课"],
  summary:["green","摘要"],exam:["violet","真题"]};
const CAT_BADGE = {"真题":["red","真题"],"讲义":["blue","讲义"],
  "复习资料":["green","复习资料"],"导入笔记":["violet","导入笔记"],"其他":["slate","其他"]};
let BOARD = {bricks: [], courses: [], heatmap: []};
let WORK = {courses: []};
let MAT = {courses: [], status_labels: {}};
let FILTER = {q:"", category:"", year:"", status:""};
let ALL_OPEN = false;
let CURRENT_PAPER = null;
let LAST_AFFAIRS = null;
let LAST_OVERVIEW = null;
let ONBOARDING_BUSY = false;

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
  const data = await api("/api/action",{method:"POST",body:JSON.stringify({action:name,args:args||{}})});
  return data.result;
}
function fmtSize(bytes){const n=Number(bytes||0); if(!n) return "";
  if(n<1024) return n+" B"; if(n<1048576) return (n/1024).toFixed(1)+" KB";
  return (n/1048576).toFixed(1)+" MB";}
function badge(cls,text){return `<span class="badge ${cls}">${esc(text)}</span>`;}

/* ---------- 新手引导 / Note Studio / 弹窗 ---------- */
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

function showStudioGuide(data){
  const message = (data && data.message) || "Note Studio 暂时不可用。";
  const help = (data && data.help) ||
    "如果已安装 local-study-core，请把它放在本工作台同级目录；也可以直接在工坊导入 PDF / Markdown 讲义。";
  const url = data && data.url ? String(data.url) : "";
  showModal("打开 Note Studio", `
    <p>${esc(message)}</p>
    <p class="meta" style="margin-top:8px">${esc(help)}</p>
    <div class="actions">
      ${url ? `<a class="btn" href="${esc(url)}" target="_blank" rel="noreferrer">打开 Note Studio</a>` : ""}
      <button class="btn primary" id="studio-retry">重试</button>
      <button class="btn" id="studio-workshop">去工坊导入资料</button>
    </div>`);
  const retry = $("#studio-retry");
  if(retry) retry.onclick = ()=>{ closeModal(); openStudio(); };
  const workshop = $("#studio-workshop");
  if(workshop) workshop.onclick = ()=>{ closeModal(); switchTab("workshop"); };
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

async function loadDemo(btn){
  if(ONBOARDING_BUSY) return;
  ONBOARDING_BUSY = true;
  const old = btn ? btn.textContent : "";
  if(btn){ btn.disabled = true; btn.textContent = "正在写入演示课程…"; }
  try{
    const data = await api("/api/v1/onboarding/demo/load", {method:"POST", body:"{}"});
    toast(data.already ? "演示课程已经在工作区中" : "演示课程已加载，开始体验吧");
    switchTab("today");
  }catch(err){
    toast("加载演示课程失败：" + err.message);
  }finally{
    ONBOARDING_BUSY = false;
    if(btn){ btn.disabled = false; btn.textContent = old; }
  }
}

async function clearDemo(btn){
  if(!window.confirm("清空演示课程及其中的知识砖、讲义和演示待办？你在演示课程里新增的内容也会一起删除；你后来独立创建的课程和待办会保留。")) return;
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

async function openCourseModal(focus){
  if(!LAST_OVERVIEW){
    try{ LAST_OVERVIEW = await api("/api/overview"); }catch(e){ LAST_OVERVIEW = null; }
  }
  const courses = (LAST_OVERVIEW && LAST_OVERVIEW.courses) || [];
  const options = [`<option value="">通用 / 未归属</option>`]
    .concat(courses.map(c=>`<option value="${esc(c.slug)}">${esc(c.name)}</option>`))
    .join("");
  showModal("新建课程 / 添加待办", `
    <div class="form-grid">
      <section>
        <h3>新建课程</h3>
        <div class="field"><label>课程名称</label>
          <input id="new-course-name" placeholder="例如：高等数学 / 心理学导论"></div>
        <div class="field"><label>课程标识（可选）</label>
          <input id="new-course-slug" placeholder="留空自动生成 course-1"></div>
        <div class="field"><label>学科（可选）</label>
          <input id="new-course-domain" placeholder="math / cs / 人文"></div>
        <div class="actions"><button class="btn primary" id="create-course-btn">创建课程</button></div>
      </section>
      <section>
        <h3>添加待办</h3>
        <div class="field"><label>标题</label>
          <input id="new-ddl-title" placeholder="例如：提交第一次作业"></div>
        <div class="field"><label>截止时间</label>
          <input id="new-ddl-due" placeholder="YYYY-MM-DD HH:MM"></div>
        <div class="field"><label>课程（可选）</label>
          <select id="new-ddl-course">${options}</select></div>
        <div class="actions"><button class="btn primary" id="create-ddl-btn">添加待办</button></div>
      </section>
    </div>
    <p class="meta" style="margin-top:10px">课程创建后，可在工坊把 PDF / Markdown 放进课程收件箱，或打开 Note Studio 生成笔记。</p>`);
  const createCourse = $("#create-course-btn");
  createCourse.onclick = async ()=>{
    const name = $("#new-course-name").value.trim();
    if(!name){ toast("请填写课程名称"); $("#new-course-name").focus(); return; }
    createCourse.disabled = true; createCourse.textContent = "创建中…";
    try{
      const data = await api("/api/v1/onboarding/course", {method:"POST", body:JSON.stringify({
        name, slug:$("#new-course-slug").value.trim(),
        domain:$("#new-course-domain").value.trim()})});
      closeModal();
      toast("课程已创建：" + data.course.name);
      switchTab("workshop");
      loadToday();
    }catch(err){
      toast("创建课程失败：" + err.message);
      createCourse.disabled = false; createCourse.textContent = "创建课程";
    }
  };
  const createDdl = $("#create-ddl-btn");
  createDdl.onclick = async ()=>{
    const title = $("#new-ddl-title").value.trim();
    const due = $("#new-ddl-due").value.trim();
    if(!title || !due){ toast("请填写待办标题和截止时间"); return; }
    createDdl.disabled = true; createDdl.textContent = "添加中…";
    try{
      await action("ddl.add",{course:$("#new-ddl-course").value, title, due});
      closeModal();
      toast("待办已添加");
      switchTab("affairs");
      loadToday();
    }catch(err){
      toast("添加待办失败：" + err.message);
      createDdl.disabled = false; createDdl.textContent = "添加待办";
    }
  };
  setTimeout(()=>{ const target = focus === "ddl" ? $("#new-ddl-title") : $("#new-course-name"); if(target) target.focus(); }, 30);
}

function bindEmptyActions(root){
  (root || document).querySelectorAll("[data-empty]").forEach(btn=>{
    btn.onclick = ()=>{
      const kind = btn.dataset.empty;
      if(kind === "studio") openStudio(btn);
      else if(kind === "demo") loadDemo(btn);
      else if(kind === "clear-demo") clearDemo(btn);
      else if(kind === "course") openCourseModal("course");
      else if(kind === "ddl") openCourseModal("ddl");
      else if(kind === "workshop") switchTab("workshop");
      else if(kind === "today") switchTab("today");
      else if(kind === "build"){
        const course = btn.dataset.course ||
          (LAST_OVERVIEW && LAST_OVERVIEW.courses[0] && LAST_OVERVIEW.courses[0].slug) ||
          (BOARD.courses[0] && BOARD.courses[0].slug);
        if(!course){ toast("请先新建课程"); return; }
        btn.disabled = true;
        action("bricks.build",{course}).then(()=>{toast("知识砖已生成"); switchTab("board");})
          .catch(err=>toast(err.message)).finally(()=>{btn.disabled = false;});
      }
    };
  });
}

function renderOnboarding(overview){
  LAST_OVERVIEW = overview;
  const slot = $("#onboarding-slot");
  if(!slot) return;
  const demo = overview.demo || {};
  const empty = !(overview.courses || []).length;
  if(demo.loaded){
    slot.innerHTML = `<div class="onboard-card demo-banner">
      <div><div class="onboard-kicker">演示课程</div>
        <h2>正在体验演示课程</h2>
        <p>课程、知识砖、讲义、题库和待办都是虚构样例；随时可以清空，回到干净工作区。</p></div>
      <div class="onboard-actions">
        <button class="btn small" data-empty="workshop">继续探索</button>
        <button class="btn ghost small" data-empty="clear-demo">清空演示数据</button>
      </div></div>`;
  }else if(empty){
    slot.innerHTML = `<div class="onboard-card">
      <div class="onboard-kicker">欢迎使用 FolioForge</div>
      <h2>三步快速上手</h2>
      <p>先导入一份讲义或加载演示课程，工作台会自动整理知识砖、复习计划和待办。</p>
      <div class="onboard-steps">
        <div class="onboard-step"><div class="step-no">1</div><div>
          <b>导入视频 / 讲义生成笔记</b>
          <p>打开 Note Studio，把视频、PDF 或 Markdown 变成结构化笔记。</p>
          <button class="btn primary small" data-empty="studio">打开 Note Studio</button>
        </div></div>
        <div class="onboard-step"><div class="step-no">2</div><div>
          <b>加载演示课程体验</b>
          <p>一键写入内置的示例课程、知识砖、讲义和待办，先看看完整效果。</p>
          <button class="btn small" data-empty="demo">加载演示课程</button>
        </div></div>
        <div class="onboard-step"><div class="step-no">3</div><div>
          <b>新建课程 / 添加待办</b>
          <p>直接填写课程名称和截止时间，不用手写任何配置文件。</p>
          <button class="btn small" data-empty="course">新建课程 / 添加待办</button>
        </div></div>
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

/* ---------- 抽屉 ---------- */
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

/* ---------- 标签切换 ---------- */
function switchTab(name){
  $$(".tab").forEach(btn=>btn.classList.toggle("active",btn.dataset.tab===name));
  $$(".panel").forEach(p=>p.classList.toggle("active",p.id==="tab-"+name));
  try{ history.replaceState(null,"","#"+name); }catch(e){}
  if(name==="today") loadToday();
  if(name==="board") loadBoard();
  if(name==="workshop") loadWorkshop();
  if(name==="exam") loadExam();
  if(name==="affairs") loadAffairs();
}
$$(".tab").forEach(btn=>btn.onclick=()=>switchTab(btn.dataset.tab));

/* ---------- 今日 ---------- */
function markButtons(course,brickId){
  return `<div class="actions">
    <button class="btn small" data-mark="red" data-course="${esc(course)}" data-brick="${esc(brickId)}" style="color:var(--red)">红</button>
    <button class="btn small" data-mark="yellow" data-course="${esc(course)}" data-brick="${esc(brickId)}" style="color:var(--amber)">黄</button>
    <button class="btn small" data-mark="green" data-course="${esc(course)}" data-brick="${esc(brickId)}" style="color:var(--green)">绿</button>
  </div>`;
}
function bindMarks(root,after){
  root.querySelectorAll("button[data-mark]").forEach(btn=>{
    btn.onclick=async()=>{
      try{ await action("bricks.review",{course:btn.dataset.course,
        brick_id:btn.dataset.brick,rating:btn.dataset.mark});
        toast("已标记："+btn.dataset.brick); if(after) after(); }
      catch(err){ toast(err.message); }
    };
  });
}
async function loadToday(){
  try{
    const overview = await api("/api/overview");
    renderOnboarding(overview);
    const totalDue = overview.ddls.overdue + overview.ddls.within_24h;
    $("#overview-stats").innerHTML = `
      <div class="stat"><b>${overview.courses.length}</b><span>课程</span></div>
      <div class="stat"><b>${overview.totals.bricks}</b><span>砖块</span></div>
      <div class="stat"><b>${totalDue}</b><span>逾期 / 24h 内</span></div>
      <div class="stat"><b>${overview.ddls.within_7d}</b><span>7 天内 DDL</span></div>`;
    const data = await api("/api/sprint");
    const hasCourses = (overview.courses || []).length > 0;
    const emptySprint = hasCourses
      ? `<div class="empty">这些课程还没有知识砖。把讲义放进课程收件箱，或打开 Note Studio 生成笔记。<div class="empty-actions"><button class="btn small" data-empty="workshop">去工坊导入讲义</button><button class="btn small" data-empty="build">生成知识砖</button></div></div>`
      : `<div class="empty">还没有课程。先导入讲义、加载演示课程，或新建一门课程。<div class="empty-actions"><button class="btn primary small" data-empty="studio">打开 Note Studio</button><button class="btn small" data-empty="demo">加载演示课程</button><button class="btn small" data-empty="course">新建课程</button></div></div>`;
    const courseEmpty = c => {
      const counts = c.counts || {};
      const noBricks = !counts.red && !counts.yellow && !counts.green && !counts.unrated;
      return `<div class="empty">${esc(c.warning || "今天没有到期砖块")}${noBricks ? `
        <div class="empty-actions">
          <button class="btn small" data-empty="workshop">去工坊导入讲义</button>
          <button class="btn small" data-empty="build" data-course="${esc(c.slug)}">生成知识砖</button>
        </div>` : ""}</div>`;
    };
    const sprint = $("#sprint-body");
    sprint.innerHTML = data.courses.map(c=>`
      <div class="course-block"><h3>${esc(c.name)}</h3>
        <div class="meta">红 ${c.counts.red||0} · 黄 ${c.counts.yellow||0} ·
          绿 ${c.counts.green||0} · 未评 ${c.counts.unrated||0}</div>
        ${c.items.length? c.items.map(it=>`
          <div class="item"><div class="title">${esc(it.title)}</div>
            <div class="meta">${esc(it.brick_id)} · ${esc(it.kind_label)} ·
              ${badge(STATUS_CLS(it.status),fmtStatus(it.status))}</div>
            ${markButtons(c.slug,it.brick_id)}</div>`).join("")
          : courseEmpty(c)}
      </div>`).join("") || emptySprint;
    bindMarks(sprint,loadToday);
    const recall = await api("/api/recall");
    const box = $("#recall-body");
    const row = r => `<div class="item"><div class="title">${esc(r.title)}</div>
      <div class="meta">${esc(r.course)} · ${esc(r.brick_id)} ·
        ${badge(STATUS_CLS(r.status),fmtStatus(r.status))}
        ${r.due_at ? " · 到期 "+esc(r.due_at):""}${r.wrong_count? " · 错 "+r.wrong_count:""}</div>
      ${markButtons(r.course,r.brick_id)}</div>`;
    const recallEmpty = hasCourses
      ? `<div class="empty">没有到期砖块</div>`
      : `<div class="empty">还没有复习安排。<div class="empty-actions"><button class="btn small" data-empty="demo">加载演示课程</button></div></div>`;
    box.innerHTML = `<h3>到期 / 薄弱（${recall.due.length}）</h3>
      ${recall.due.map(row).join("")||recallEmpty}
      <h3>未来 7 天（${recall.upcoming.length}）</h3>
      ${recall.upcoming.map(row).join("")||`<div class="empty">暂无排期</div>`}`;
    bindMarks(box,loadToday);
    bindEmptyActions($("#tab-today"));
  }catch(err){ $("#sprint-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}

/* ---------- 看板 ---------- */
async function loadBoard(){
  try{
    BOARD = await api("/api/board");
    const heat = $("#heatmap");
    const hasCourses = (BOARD.courses || []).length > 0;
    const hasBricks = (BOARD.bricks || []).length > 0;
    if(!hasCourses){
      heat.innerHTML = `<div class="empty">还没有课程。先导入讲义、加载演示课程，或新建一门课程。
        <div class="empty-actions">
          <button class="btn primary small" data-empty="studio">打开 Note Studio</button>
          <button class="btn small" data-empty="demo">加载演示课程</button>
          <button class="btn small" data-empty="course">新建课程</button>
        </div></div>`;
    }else if(!hasBricks){
      heat.innerHTML = `<div class="empty">课程还没有知识砖。把讲义放进课程收件箱，或打开 Note Studio 生成笔记。
        <div class="empty-actions">
          <button class="btn small" data-empty="workshop">去工坊导入讲义</button>
          <button class="btn small" data-empty="build">生成知识砖</button>
          <button class="btn small" data-empty="studio">打开 Note Studio</button>
        </div></div>`;
    }else{
      heat.innerHTML = BOARD.heatmap.map(h=>`
        <div class="heat-row"><div class="heat-label" title="${esc(h.title)}">
          ${esc(h.date)} · ${esc(h.title)}</div>
          ${["red","yellow","green","unrated"].map(k=>`
            <div class="heat-cell ${k==='yellow'?'amber':k}" title="${k}">${h.counts[k]||0}</div>`).join("")}
        </div>`).join("");
    }
    renderBoardList();
    $("#board-rebuild").disabled = !hasCourses;
    bindEmptyActions($("#tab-board"));
  }catch(err){ $("#board-list").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}
function renderBoardList(){
  const q = $("#board-search").value.trim().toLowerCase();
  const kind = $("#board-kind").value;
  const list = BOARD.bricks.filter(b=>{
    if(kind && b.kind !== kind) return false;
    if(!q) return true;
    return [b.title,b.brick_id,b.section,(b.kp_hints||[]).join(" ")]
      .join(" ").toLowerCase().includes(q);
  });
  const box = $("#board-list");
  const noBricks = !(BOARD.bricks || []).length;
  box.innerHTML = list.map((b,i)=>{
    const kb = KIND_BADGE[b.kind] || ["slate",b.kind_label || "砖块"];
    return `<div class="item"><div class="title">${esc(b.title)}
      ${badge(STATUS_CLS(b.status),fmtStatus(b.status))} ${badge(kb[0],kb[1])}</div>
      <div class="meta">${esc(b.course_name)} · ${esc(b.lecture_stem)} ·
        ${esc(b.section)} · ${esc(b.brick_id)}</div>
      <div class="actions">
        <button class="btn small" data-open="${i}">展开</button>
        <button class="btn small" data-lecture="${esc(b.course)}|${esc(b.lecture_stem)}">讲义预览</button>
      </div></div>`;}).join("") ||
    `<div class="empty">${noBricks
      ? ((BOARD.courses || []).length
          ? "还没有知识砖。先去工坊导入讲义，或点「生成知识砖」。"
          : "还没有课程。先新建课程或加载演示课程。")
      : "没有匹配砖块"}</div>`;
  box.querySelectorAll("button[data-open]").forEach(btn=>{
    btn.onclick=()=>openBrick(list[Number(btn.dataset.open)]);
  });
  box.querySelectorAll("button[data-lecture]").forEach(btn=>{
    btn.onclick=()=>openLecture(btn.dataset.lecture);
  });
}
function openBrick(b){
  const kb = KIND_BADGE[b.kind] || ["slate",b.kind_label || "砖块"];
  openDrawer(b.title, `
    <div class="meta">${esc(b.course_name)} · ${esc(b.lecture_stem)} ·
      ${esc(b.section)} · ${esc(b.brick_id)} ${badge(kb[0],kb[1])}</div>
    <div class="actions">${markButtons(b.course,b.brick_id)}</div>
    <div class="md" id="brick-body"></div>
    <div class="actions"><button class="btn small" id="brick-lecture">讲义预览</button></div>`);
  const body = $("#brick-body"); body.innerHTML = mdToHtml(b.body_md || "（无正文）");
  renderMath(body);
  bindMarks($("#drawer-body"),()=>loadBoard());
  $("#brick-lecture").onclick=()=>openLecture(b.course+"|"+b.lecture_stem);
}
$("#board-search").oninput = renderBoardList;
$("#board-kind").onchange = renderBoardList;
$("#board-rebuild").onclick = async()=>{
  try{
    const course = BOARD.courses[0] && BOARD.courses[0].slug;
    if(!course){ toast("请先新建课程或加载演示课程"); return; }
    await action("bricks.build",{course}); toast("知识砖已刷新"); loadBoard();
  }catch(err){ toast(err.message); }
};

async function openLecture(spec){
  const [course,stem] = String(spec||"").split("|");
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    let lecture = null;
    const wc = (WORK.courses||[]).find(c=>c.slug===course);
    if(wc) lecture = (wc.lectures||[]).find(l=>String(l.stem)===String(stem));
    const pdf = lecture && lecture.pdf;
    openDrawer(data.title+" · 讲义", `
      <div class="meta">${esc(data.date||"")} · ${esc(data.course)}</div>
      <div class="actions">${pdf?`<button class="btn small" id="lec-pdf">PDF 预览</button>`:""}</div>
      <div class="md" id="lecture-body"></div>`);
    const body = $("#lecture-body"); body.innerHTML = mdToHtml(data.markdown);
    renderMath(body);
    if(pdf) $("#lec-pdf").onclick=()=>openPdf(pdf.url, pdf.name);
  }catch(err){ toast(err.message); }
}

/* ---------- 工坊 ---------- */
async function loadWorkshop(){
  try{
    const [work, mats] = await Promise.all([api("/api/workshop"), api("/api/materials")]);
    WORK = work; MAT = mats;
    const categories = new Set();
    const years = new Set();
    (MAT.courses||[]).forEach(c=>(c.items||[]).forEach(m=>{
      categories.add(m.category); if(m.year) years.add(m.year);
    }));
    $("#mat-category").innerHTML = `<option value="">全部类型</option>` +
      Array.from(categories).map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join("");
    $("#mat-year").innerHTML = `<option value="">全部年份</option>` +
      Array.from(years).sort().reverse().map(y=>`<option value="${esc(y)}">${esc(y)}</option>`).join("");
    renderWorkshop();
  }catch(err){ $("#workshop-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}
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
function renderWorkshopCourse(course){
  const courseMats = (MAT.courses||[]).find(c=>c.slug===course.slug) || {items:[]};
  const mats = (courseMats.items||[]).filter(materialMatches);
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
    }).join("") || `<div class="empty">这个课程还没有资料。把 PDF / 图片 / Markdown 放进课程收件箱，或打开 Note Studio 生成笔记。
      <div class="empty-actions"><button class="btn small" data-empty="studio">打开 Note Studio</button></div></div>`;

  const artifact = (key,label)=>{
    const a = course.artifacts[key];
    return `<div class="artifact">
      <div><div class="a-name">${esc(label)}</div>
      <div class="a-sub">${a.exists?`已生成 · ${fmtSize(a.size)} · ${esc(a.mtime.replace("T"," ").slice(0,16))}`:"未生成"}</div></div>
      ${a.exists && a.url?`<button class="btn small" data-pdf-url="${esc(a.url)}" data-pdf-title="${esc(label)}">预览</button>`:""}
    </div>`;
  };

  const lectures = (course.lectures||[]).map(l=>{
    const lb = LECTURE_BADGE[l.kind] || ["blue","讲义"];
    return `<details class="lecture" data-course="${esc(course.slug)}" data-stem="${esc(l.stem)}">
      <summary>
        <span class="lec-date">${esc(l.date||"—")}</span>
        ${badge(lb[0],lb[1])}
        <span class="lec-title">${esc(l.title||l.stem)}</span>
        ${l.brick_count?`<span class="badge">${l.brick_count} 砖</span>`:""}
        <span class="meta">${esc(l.stem)}</span>
      </summary>
      <div class="lec-body" data-body="1">
        <div class="lec-tools">
          ${l.pdf?`<button class="btn small" data-pdf-url="${esc(l.pdf.url)}" data-pdf-title="${esc(l.pdf.name)}">PDF 预览</button>`:""}
          <span class="meta">展开后加载讲义</span>
        </div>
        <div class="empty">展开后加载讲义…</div>
      </div>
    </details>`;
  }).join("") || `<div class="empty">还没有讲义。把 PDF / Markdown 放进课程收件箱，或打开 Note Studio 生成笔记。
    <div class="empty-actions"><button class="btn small" data-empty="studio">打开 Note Studio</button></div></div>`;

  const compHtml = (course.compendium||[]).length ? `
    <details class="compendium">
      <summary><b>跨讲合订本</b>
        <span class="meta">${esc(course.compendium[0].prefix||"")} · ${esc(course.compendium[0].generated_at||"")}</span>
      </summary>
      <div style="padding:0 12px 12px">
        <div class="meta">清单：${esc(course.compendium[0].manifest_path||"")}</div>
        ${course.compendium[0].pdf_url?`<div class="actions"><button class="btn small"
          data-pdf-url="${esc(course.compendium[0].pdf_url)}"
          data-pdf-title="合订本">PDF 预览</button></div>`:""}
      </div>
    </details>` : "";

  return `<article class="card course-card" data-course="${esc(course.slug)}">
    <div class="course-hd">
      <div>
        <h2>${esc(course.name)}</h2>
        <div class="meta">${esc(course.domain||"通用")} · ${esc(course.semester||"当前学期")} · ${esc(course.slug)}</div>
      </div>
      <div class="badges">
        ${badge("blue",`讲义 ${course.lectures.length}`)}
        ${badge("amber",`资料 ${(courseMats.items||[]).length}`)}
        ${course.artifacts.cheatsheet_pdf.exists?badge("green","速查表 PDF 就绪"):badge("slate","速查表待生成")}
      </div>
      <div class="actions">
        <button class="btn primary" data-open-studio="1">新建 / 生成笔记</button>
        <button class="btn small" data-build="${esc(course.slug)}">生成速查表</button>
        <button class="btn small" data-sheet="${esc(course.slug)}">查看速查表</button>
        <button class="btn small" data-refresh="${esc(course.slug)}">刷新讲义</button>
      </div>
    </div>
    <div class="course-body">
      <h3 class="sec-title">课程资料 <span class="hint">手风琴按类型 / 年份归档；PDF 内嵌预览，状态可切换</span></h3>
      <div class="materials">${groupHtml}</div>
      <h3 class="sec-title">单讲笔记 <span class="hint">默认折叠；顶部可一键全部展开 / 收起</span></h3>
      <div class="lectures">${lectures}</div>
      <h3 class="sec-title">速查表与合订本</h3>
      <div class="artifact-row">
        ${artifact("cheatsheet_md","速查表 Markdown")}
        ${artifact("cheatsheet_pdf","速查表 PDF")}
        ${artifact("weak_md","薄弱点汇编")}
        ${artifact("weak_pdf","薄弱点 PDF")}
      </div>
      ${compHtml}
    </div>
  </article>`;
}
function renderWorkshop(){
  const box = $("#workshop-body");
  if(!(WORK.courses||[]).length){
    box.innerHTML = `<div class="card"><div class="empty">还没有课程。先导入讲义、加载演示课程，或新建一门课程。
      <div class="empty-actions">
        <button class="btn primary small" data-empty="studio">打开 Note Studio</button>
        <button class="btn small" data-empty="demo">加载演示课程</button>
        <button class="btn small" data-empty="course">新建课程</button>
      </div></div></div>`;
    bindEmptyActions(box);
    applyFold();
    return;
  }
  box.innerHTML = (WORK.courses||[]).map(renderWorkshopCourse).join("");
  renderMath(box);

  box.querySelectorAll("details.lecture").forEach(det=>{
    det.addEventListener("toggle", ()=>{
      if(det.open) ensureLecture(det); });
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
  box.querySelectorAll("[data-open-studio]").forEach(btn=>{
    btn.onclick=()=>openStudio(btn);
  });
  box.querySelectorAll("button[data-build]").forEach(btn=>btn.onclick=async()=>{
    try{ await action("compendium.build",{course:btn.dataset.build,build_pdf:false});
      toast("速查表已生成"); loadWorkshop(); }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("button[data-sheet]").forEach(btn=>btn.onclick=async()=>{
    try{ const data = await api(`/api/cheatsheet?course=${encodeURIComponent(btn.dataset.sheet)}`);
      openDrawer("速查表预览", `<div class="md">${mdToHtml(data.markdown)}</div>`);
      renderMath($("#drawer-body"));
    }catch(err){ toast(err.message); }
  });
  box.querySelectorAll("button[data-refresh]").forEach(btn=>btn.onclick=async()=>{
    try{ await action("sessions.refresh",{course:btn.dataset.refresh});
      toast("讲义已刷新"); loadWorkshop(); }catch(err){ toast(err.message); }
  });
  bindEmptyActions(box);
  applyFold();
}
function findMaterial(key){
  for(const course of MAT.courses||[]){
    const hit = (course.items||[]).find(m=>m.key===key);
    if(hit) return hit;
  }
  return null;
}
async function ensureLecture(det){
  if(det.dataset.loaded === "1") return;
  det.dataset.loaded = "1";
  const body = det.querySelector(".lec-body");
  const course = det.dataset.course, stem = det.dataset.stem;
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    body.innerHTML = `<div class="lec-tools">
      ${det.querySelector("[data-pdf-url]") ? det.querySelector("[data-pdf-url]").outerHTML : ""}
      </div><div class="md">${mdToHtml(data.markdown)}</div>`;
    body.querySelectorAll("[data-pdf-url]").forEach(btn=>{
      btn.onclick=()=>openPdf(btn.dataset.pdfUrl, btn.dataset.pdfTitle||"PDF 预览");
    });
    renderMath(body);
  }catch(err){
    det.dataset.loaded = "";
    body.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  }
}
function applyFold(){
  $$("#workshop-body details").forEach(d=>{ if(!d.closest(".md")) d.open = ALL_OPEN; });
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
    if(WORK && WORK.courses) renderWorkshop();
  });
});
$("#open-studio").onclick = ()=>openStudio($("#open-studio"));

/* ---------- 考试 ---------- */
async function loadExam(){
  try{
    const data = await api("/api/exam");
    const hasCourses = (data.courses || []).length > 0;
    const options = data.courses.map(c=>`<option value="${esc(c.slug)}">${esc(c.name)}</option>`).join("");
    $("#exam-course").innerHTML = options;
    $("#ingest-course").innerHTML = options;
    $("#exam-generate").disabled = !hasCourses;
    $("#ingest-submit").disabled = !hasCourses;
    if(!hasCourses){
      $("#paper").innerHTML = `<div class="empty">还没有课程。先导入讲义、加载演示课程，或新建一门课程。
        <div class="empty-actions">
          <button class="btn primary small" data-empty="studio">打开 Note Studio</button>
          <button class="btn small" data-empty="demo">加载演示课程</button>
          <button class="btn small" data-empty="course">新建课程</button>
        </div></div>`;
      bindEmptyActions($("#tab-exam"));
      return;
    }
    const anyQuestions = data.courses.some(c=>Number(c.questions||0) > 0);
    if(!anyQuestions){
      $("#paper").innerHTML = `<div class="empty">这些课程还没有题目。到工坊导入题库，或打开 Note Studio 生成笔记后再组卷。
        <div class="empty-actions">
          <button class="btn small" data-empty="workshop">去工坊</button>
          <button class="btn small" data-empty="studio">打开 Note Studio</button>
        </div></div>`;
      bindEmptyActions($("#tab-exam"));
      return;
    }
    $("#paper").innerHTML = data.courses.map(c=>`
      <div class="course-block"><h3>${esc(c.name)}</h3>
        <div class="meta">题库 ${c.questions} 题 · 错题 ${c.wrong_questions} 条 ·
          砖块 ${c.bricks} 块 · 红 ${(c.mastery_counts||{}).red||0} /
          黄 ${(c.mastery_counts||{}).yellow||0}</div>
        ${c.recent_exams.length? `<div class="meta">最近试卷：
          ${c.recent_exams.map(e=>esc(e.exam_id)).join("、")}</div>`:""}
        ${(c.questions_list||[]).length?`<details class="lecture"><summary>
          <span class="badge blue">题库</span><span class="lec-title">题目索引（前 ${c.questions_list.length} 题）</span>
          </summary><div class="lec-body">
          ${c.questions_list.map(q=>`<div class="item"><div class="title">${esc(q.title)}</div>
            <div class="meta">${esc(q.question_id)} · ${esc(q.chapter||"")} ·
              难度 ${q.difficulty} ${(q.tags||[]).map(t=>badge("slate",t)).join(" ")}</div></div>`).join("")}
          </div></details>`:""}
      </div>`).join("");
  }catch(err){ $("#paper").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}
$("#exam-generate").onclick = async()=>{
  try{
    const course = $("#exam-course").value;
    if(!course){ toast("请先新建课程或加载演示课程"); return; }
    const result = await action("exam.paper",{
      course, mode:$("#exam-mode").value,
      limit:Number($("#exam-count").value)||5,
      seed:$("#exam-seed").value ? Number($("#exam-seed").value) : null});
    CURRENT_PAPER = result.paper;
    const paper = result.paper;
    $("#paper").innerHTML = `<h3>${esc(paper.exam_id)} · 限时 ${paper.duration_min} 分钟</h3>
      ${paper.questions.map((q,i)=>`
        <div class="item" data-qid="${esc(q.question_id)}">
          <div class="title">${i+1}. ${esc(q.title)}（${q.points} 分）</div>
          <div class="meta">${esc(q.question_id)} · ${esc(q.chapter||"")} · 难度 ${q.difficulty}</div>
          <div class="actions">
            ${[1,2,3].map(l=>`<button class="btn small" data-hint="${esc(q.question_id)}" data-level="${l}">提示 ${l}</button>`).join("")}
            <button class="btn small" data-grade="${esc(q.question_id)}" data-result="wrong" style="color:var(--red)">答错</button>
            <button class="btn small" data-grade="${esc(q.question_id)}" data-result="correct" style="color:var(--green)">答对</button>
          </div>
          <div class="meta" id="hint-${esc(q.question_id)}"></div>
        </div>`).join("")}`;
    $("#paper").querySelectorAll("button[data-hint]").forEach(btn=>btn.onclick=async()=>{
      try{ const data = await action("exam.hint",{course:paper.course_slug,
          question_id:btn.dataset.hint, level:Number(btn.dataset.level)});
        const target = $("#hint-"+CSS.escape(btn.dataset.hint));
        target.textContent = `提示 ${data.level}/3：${data.hint || "（空）"}`;
        renderMath(target);
      }catch(err){ toast(err.message); }
    });
    $("#paper").querySelectorAll("button[data-grade]").forEach(btn=>btn.onclick=async()=>{
      try{ await action("exam.grade",{course:paper.course_slug,
          question_id:btn.dataset.grade,result:btn.dataset.result});
        toast("已记录答题结果"); loadExam();
      }catch(err){ toast(err.message); }
    });
  }catch(err){ toast(err.message); }
};
$("#ingest-submit").onclick = async()=>{
  try{
    const course = $("#ingest-course").value;
    if(!course){ toast("请先新建课程或加载演示课程"); return; }
    const file = $("#ingest-image").files[0];
    let image_b64 = "";
    if(file){
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = ""; bytes.forEach(b=>binary += String.fromCharCode(b));
      image_b64 = btoa(binary);
    }
    const brickIds = $("#ingest-bricks").value.split(",").map(s=>s.trim()).filter(Boolean);
    const data = await api("/api/ingest/wrong-image",{method:"POST",body:JSON.stringify({
      course:$("#ingest-course").value, image_base64:image_b64,
      text:$("#ingest-text").value, brick_ids:brickIds})});
    if(data.status === "needs_text"){ toast(data.error||"需要手动题干"); return; }
    toast("已录入错题："+data.question_id); loadExam();
  }catch(err){ toast(err.message); }
};

/* ---------- 事务 ---------- */
function renderDdl(d, tone){
  const rows = [
    ["课程", d.course], ["类型", d.kind], ["地点", d.place],
    ["来源", d.source_label || d.source], ["发布时间", d.published_at],
    ["时间精度", d.time_precision], ["截止确认", d.due_confirmed === true ? "已确认" : (d.due_confirmed === false ? "待确认" : "")],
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
        <p>添加第一条待办；也可以回到冲刺页加载演示课程，看看完整的 DDL 管理。</p></div>
      <div class="onboard-actions">
        <button class="btn primary small" data-empty="ddl">添加待办</button>
        <button class="btn small" data-empty="today">回到冲刺</button>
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
        </div>
      </div>`;
    box.querySelectorAll("button[data-complete]").forEach(btn=>btn.onclick=async()=>{
      try{ await action("ddl.complete",{id:Number(btn.dataset.complete)});
        toast("已完成 DDL #"+btn.dataset.complete); loadAffairs();
      }catch(err){ toast(err.message); }
    });
    box.querySelectorAll("[data-ddl-preview]").forEach(btn=>{
      btn.onclick=()=>openMaterial(findMaterial(btn.dataset.ddlPreview));
    });
    bindEmptyActions(box);
  }catch(err){ $("#affairs-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}
$("#watch-run").onclick = async()=>{
  try{ const result = await action("watchers.run",{dry_run:true});
    toast(`监控预览：${result.counts.events} 条事件 / ${result.counts.ddls} 条 DDL`);
    loadAffairs(); }catch(err){ toast(err.message); }
};
$("#notify-preview").onclick = async()=>{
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

/* ---------- 启动 ---------- */
async function checkService(){
  try{ await api("/api/health"); $("#service-status").classList.remove("offline"); }
  catch(err){ $("#service-status").classList.add("offline"); }
}
window.addEventListener("DOMContentLoaded", ()=>{
  checkService(); loadToday(); loadChat(); loadWorkshop();
  const initial = (location.hash||"").replace("#","");
  if(["today","board","workshop","exam","affairs"].includes(initial)) switchTab(initial);
});
</script>
</body>
</html>
"""
