# -*- coding: utf-8 -*-
"""FolioForge 微内核 Web 控制台页面（原生 ES Modules、零外部 CDN、离线 KaTeX）。

宿主固定三个通用标签：概览 / 空间与资料 / 事务与监控；
前端样式与脚本按职责拆分为 ``assets/styles/*.css`` 与 ``assets/app/*.js``，
由浏览器原生 ``<script type="module">`` 加载，无需额外构建链。
"""
from __future__ import annotations

import re
from pathlib import Path

_WEB_DIR = Path(__file__).resolve().parent
_STYLES_DIR = _WEB_DIR / "assets" / "styles"
_APP_DIR = _WEB_DIR / "assets" / "app"

STYLE_FILES = (
    "base.css",
    "layout.css",
    "reader.css",
    "mobile.css",
)
APP_MODULE_FILES = (
    "rich_text.js",
    "core.js",
    "modal.js",
    "semesters_nav.js",
    "home_snapshot.js",
    "search_ui.js",
    "today.js",
    "spaces.js",
    "affairs.js",
    "chat.js",
    "main.js",
)

PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#ffffff">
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
    window.__FOLIO_RUNTIME_ASSET_V__ = "__FOLIO_ASSET_V__";
    var savedTheme = "light";
    try{
      var rawTheme = localStorage.getItem("folioforge_theme");
      if(rawTheme === "dark" || rawTheme === "light") savedTheme = rawTheme;
    }catch(err){}
    if(typeof document !== "undefined"){
      if(document.documentElement && document.documentElement.dataset){
        document.documentElement.dataset.theme = savedTheme;
      }
      var metaTheme = typeof document.querySelector === "function"
        ? document.querySelector('meta[name="theme-color"]') : null;
      if(metaTheme) metaTheme.setAttribute("content", savedTheme === "dark" ? "#0e0e10" : "#ffffff");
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
<link rel="stylesheet" href="/assets/styles/base.css?v=__FOLIO_ASSET_V__">
<link rel="stylesheet" href="/assets/styles/layout.css?v=__FOLIO_ASSET_V__">
<link rel="stylesheet" href="/assets/styles/reader.css?v=__FOLIO_ASSET_V__">
<link rel="stylesheet" href="/assets/styles/mobile.css?v=__FOLIO_ASSET_V__">
</head>
<body>
<header class="topbar">
  <div class="brand topbar-brand">
    <div class="logo">F</div>
    <div><b>FolioForge</b></div>
  </div>
  <div class="top-actions" id="top-actions">
    <select class="semester-select" id="semester-select" title="切换学期（历史学期只读）"></select>
    <span class="badge blue week-badge" id="teaching-week" style="display:none"></span>
    <button class="btn ghost small" id="semester-config" title="配置开学日期 / 活跃学期">学期</button>
    <button class="svc" id="service-status" title="点击查看系统健康监控"><i></i><span id="service-status-text">本地</span></button>
    <button class="btn ghost small pairing-entry" id="pairing-toggle" type="button"
      style="display:none" aria-hidden="true"
      title="手机访问 / 配对码" aria-label="手机访问 / 配对码">
      <span class="pairing-ico" aria-hidden="true"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="2" width="12" height="20" rx="2.5"/><path d="M10 18h4"/></svg></span>
      <span class="pairing-long">手机配对</span>
      <span class="pairing-short">配对</span>
    </button>
    <button class="btn ghost small" id="chat-toggle"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>助手</button>
    <button class="btn ghost small mobile-more-btn" id="mobile-more-toggle"
      aria-label="全部功能" aria-controls="mobile-sheet"
      aria-expanded="false"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16"/></svg></button>
  </div>
</header>
<aside class="sidebar" id="app-sidebar" aria-label="主导航">
  <div class="brand sidebar-brand">
    <div class="logo">F</div>
    <div><b>FolioForge</b></div>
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
  <div class="sidebar-footer" id="sidebar-footer">
    <button class="btn ghost small" id="global-search"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>搜索</button>
    <span id="sidebar-pairing-slot" hidden></span>
    <button class="btn ghost small" id="plugin-center"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2 3 7l9 5 9-5-9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 17 9 5 9-5"/></svg>插件中心</button>
    <button class="btn ghost small" id="settings-toggle"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/></svg>设置</button>
    <button class="btn ghost small" id="theme-toggle" type="button" title="切换浅色 / 深色主题" aria-label="切换浅色 / 深色主题"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg><span id="theme-toggle-label">深色模式</span></button>
  </div>
</aside>
<div class="readonly-banner" id="readonly-banner" style="display:none"></div>

<main>
  <section class="panel active" id="tab-today">
    <div id="onboarding-slot"></div>
    <div class="today-hero">
      <div class="today-hero-head">
        <div>
          <h1>今日概览</h1>
          <p class="sub" id="today-summary-line">先清逾期待办，再看今日课表、冲刺进度与后台动态。</p>
        </div>
        <div class="today-hero-right">
          <div class="kpi-strip" id="overview-stats">
            <div class="kpi-pill"><b>—</b><span>待办 DDL</span></div>
          </div>
          <button class="btn primary small" id="start-sprint">开始今日冲刺</button>
        </div>
      </div>
    </div>
    <div id="today-focus-exam"></div>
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
          <div class="summary-sub-hd">
            <div><b>复习摘要</b><span class="sub" id="sprint-sub" style="margin-left:8px"></span></div>
          </div>
          <div id="sprint-bars"></div>
          <div id="first-pass-guide"></div>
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
  <button data-mobile-go="today"><i><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m3 10 9-7 9 7v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 22V12h6v10"/></svg></i>今日概览</button>
  <button data-mobile-go="affairs"><i><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="17" rx="2"/><path d="M8 2v4M16 2v4M3 9h18"/><path d="m9 15 2 2 4-4"/></svg></i>DDL</button>
  <button data-mobile-go="notes"><i><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 5a2 2 0 0 1 2-2h6a3 3 0 0 1 3 3v14a2 2 0 0 0-2-2H4a2 2 0 0 1-2-2V5Z"/><path d="M22 5a2 2 0 0 0-2-2h-6a3 3 0 0 0-3 3v14a2 2 0 0 1 2-2h7a2 2 0 0 0 2-2V5Z"/></svg></i>合订本</button>
  <button data-mobile-go="recall"><i><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg></i>闪卡</button>
  <button data-mobile-go="chat"><i><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg></i>助手</button>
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
      aria-label="添加图片或文件"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg></button>
    <textarea id="chat-input" placeholder="直接聊天、问答或 /help；支持点击附件图标、拖拽文件或 Ctrl+V 粘贴图片"></textarea>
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
<script type="module" src="/assets/app/main.js?v=__FOLIO_ASSET_V__"></script>
</body>
</html>
"""

_IMPORT_BLOCK_RE = re.compile(r"(?ms)^import\b[\s\S]*?;\s*\n?")
_EXPORT_BLOCK_RE = re.compile(r"(?ms)^export\s*\{[\s\S]*?\};\s*\n?")


def _strip_module_syntax(source: str) -> str:
    cleaned = _IMPORT_BLOCK_RE.sub("", source)
    cleaned = _EXPORT_BLOCK_RE.sub("", cleaned)
    return cleaned.strip()


def combined_page_source() -> str:
    """合并 HTML 骨架与静态 CSS/ES Module 源码（仅供测试与只读体检拼接）。"""
    css_bundle = "\n".join(
        (_STYLES_DIR / name).read_text(encoding="utf-8")
        for name in STYLE_FILES
    )
    js_bundle = "\n\n".join(
        _strip_module_syntax((_APP_DIR / name).read_text(encoding="utf-8"))
        for name in APP_MODULE_FILES
    )
    html = PAGE.replace(
        "</head>",
        f"<style>\n{css_bundle}\n</style>\n</head>",
        1,
    )
    html = html.replace(
        "</body>",
        f"<script>\n{js_bundle}\n</script>\n</body>",
        1,
    )
    return html
