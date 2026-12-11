# -*- coding: utf-8 -*-
"""五标签页 Web 控制台页面（单文件、零外部 CDN、离线 KaTeX）。"""
from __future__ import annotations

PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FolioForge · local-study-workbench</title>
<link rel="stylesheet" href="/assets/katex/katex.min.css">
<style>
:root{--bg:#f4f6f9;--card:#fff;--ink:#1f2937;--muted:#6b7280;--line:#d9dee7;
--accent:#2563eb;--red:#dc2626;--yellow:#d97706;--green:#15803d;--gray:#64748b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.55 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{position:sticky;top:0;z-index:20;display:flex;gap:14px;align-items:center;
padding:10px 18px;background:#fff;border-bottom:1px solid var(--line);flex-wrap:wrap}
.brand{font-weight:700;font-size:16px;white-space:nowrap}
.brand span{color:var(--muted);font-weight:400;font-size:12px;margin-left:6px}
nav{display:flex;gap:6px;flex-wrap:wrap}
.tab{border:1px solid var(--line);background:#fff;border-radius:999px;
padding:6px 14px;cursor:pointer;color:var(--ink);font-size:13px}
.tab.active{background:var(--accent);border-color:var(--accent);color:#fff}
.spacer{flex:1}
button.primary{background:var(--accent);color:#fff;border:0;border-radius:8px;
padding:7px 14px;cursor:pointer}
button.ghost{background:#eef2f7;color:var(--ink);border:0;border-radius:8px;
padding:5px 10px;cursor:pointer}
main{padding:16px 18px 60px;max-width:1280px;margin:0 auto}
.panel{display:none}
.panel.active{display:block}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:960px){.grid2{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:14px;box-shadow:0 1px 2px #0000000a;margin-bottom:14px}
.card h2{font-size:15px;margin:0 0 10px}
.card h3{font-size:13px;margin:12px 0 6px;color:#374151}
.toolbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
input,select,textarea{border:1px solid var(--line);border-radius:8px;padding:7px 9px;
background:#fff;color:var(--ink);font:inherit}
input[type=search]{min-width:220px}
textarea{width:100%;min-height:64px}
.pill{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;
border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.pill.red{color:#fff;background:var(--red);border-color:var(--red)}
.pill.yellow{color:#fff;background:var(--yellow);border-color:var(--yellow)}
.pill.green{color:#fff;background:var(--green);border-color:var(--green)}
.pill.unrated{color:#fff;background:var(--gray);border-color:var(--gray)}
.item{border-bottom:1px dashed var(--line);padding:9px 0}
.item:last-child{border-bottom:0}
.item .title{font-weight:600}
.meta{color:var(--muted);font-size:12px;margin-top:2px;word-break:break-all}
.actions{display:flex;gap:5px;margin-top:6px;flex-wrap:wrap}
.actions button{border:1px solid var(--line);background:#fff;border-radius:7px;
padding:2px 9px;font-size:12px;cursor:pointer}
.actions button.red{color:var(--red)}.actions button.yellow{color:var(--yellow)}
.actions button.green{color:var(--green)}
.empty{color:var(--muted);font-size:12px;padding:8px 0}
.heat-row{display:grid;grid-template-columns:minmax(180px,1.6fr) repeat(4,44px);
gap:6px;align-items:center;margin:4px 0;font-size:12px}
.heat-cell{height:22px;border-radius:6px;display:flex;align-items:center;
justify-content:center;color:#fff;font-weight:600}
.heat-cell.red{background:var(--red)}.heat-cell.yellow{background:var(--yellow)}
.heat-cell.green{background:var(--green)}.heat-cell.unrated{background:#cbd5e1;color:#334155}
.heat-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.course-block{border:1px solid var(--line);border-radius:10px;padding:12px;margin-bottom:12px}
.course-block h3{margin:0 0 8px}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px}
.kv div{background:#f8fafc;border-radius:8px;padding:8px}
.kv b{display:block;font-size:12px;color:var(--muted);font-weight:500}
pre.preview{white-space:pre-wrap;word-break:break-word;background:#f8fafc;
border-radius:10px;padding:12px;font:12px/1.6 ui-monospace,Consolas,monospace;
max-height:52vh;overflow:auto}
#chat-panel{position:fixed;top:0;right:0;width:min(420px,100vw);height:100vh;
background:#fff;border-left:1px solid var(--line);box-shadow:-8px 0 24px #0000001a;
transform:translateX(102%);transition:transform .18s ease;z-index:30;
display:flex;flex-direction:column}
#chat-panel.open{transform:none}
#chat-panel header{position:static;border-bottom:1px solid var(--line)}
#chat-log{flex:1;overflow:auto;padding:12px}
.bubble{max-width:88%;margin:6px 0;padding:8px 11px;border-radius:10px;
white-space:pre-wrap;word-break:break-word;font-size:13px}
.bubble.user{margin-left:auto;background:#dbeafe}
.bubble.assistant{background:#f1f5f9}
#chat-form{display:flex;gap:8px;padding:10px;border-top:1px solid var(--line)}
#chat-form textarea{min-height:44px;flex:1}
#modal{position:fixed;inset:0;background:#0f172a99;display:none;z-index:40;
align-items:center;justify-content:center;padding:20px}
#modal.open{display:flex}
.modal-card{background:#fff;border-radius:14px;max-width:900px;width:100%;
max-height:86vh;display:flex;flex-direction:column;padding:16px}
.modal-card .body{overflow:auto;margin-top:10px}
.modal-card h3{margin:0;font-size:16px}
#toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);
background:#111827;color:#fff;border-radius:8px;padding:8px 15px;font-size:13px;
opacity:0;pointer-events:none;transition:opacity .2s;z-index:50}
#toast.show{opacity:.95}
</style>
</head>
<body>
<header>
  <div class="brand">FolioForge<span>local-study-workbench</span></div>
  <nav id="tabs">
    <button class="tab active" data-tab="today">Sprint · Recall</button>
    <button class="tab" data-tab="board">Knowledge Board</button>
    <button class="tab" data-tab="workshop">Workshop</button>
    <button class="tab" data-tab="exam">Mock Exam</button>
    <button class="tab" data-tab="affairs">Affairs</button>
  </nav>
  <div class="spacer"></div>
  <button class="ghost" id="chat-toggle">问答</button>
</header>
<main>
  <section class="panel active" id="tab-today">
    <div class="grid2">
      <div class="card"><h2>Sprint · 今日冲刺</h2><div id="sprint-body"></div></div>
      <div class="card"><h2>Recall · 间隔记忆</h2><div id="recall-body"></div></div>
    </div>
  </section>

  <section class="panel" id="tab-board">
    <div class="toolbar">
      <input type="search" id="board-search" placeholder="搜索标题 / 考点 / brick_id">
      <select id="board-kind">
        <option value="">全部类型</option>
        <option value="definition">定义</option><option value="theorem">定理</option>
        <option value="method">方法</option><option value="pitfall">易错</option>
        <option value="code">代码</option><option value="note">笔记</option>
      </select>
      <button class="ghost" id="board-rebuild">重建砖块库</button>
    </div>
    <div class="card"><h2>Knowledge Board · 热力图</h2><div id="heatmap"></div></div>
    <div class="card"><h2>砖块列表</h2><div id="board-list"></div></div>
  </section>

  <section class="panel" id="tab-workshop">
    <div class="card"><h2>Workshop · 速查表与合订本工坊</h2><div id="workshop-body"></div></div>
  </section>

  <section class="panel" id="tab-exam">
    <div class="card">
      <h2>Mock Exam · 在线笔试 / OJ 限时</h2>
      <div class="toolbar">
        <select id="exam-course"></select>
        <select id="exam-mode">
          <option value="written">笔试</option><option value="oj">OJ 限时</option>
        </select>
        <input type="number" id="exam-count" value="5" min="1" max="30" style="width:80px">
        <input type="number" id="exam-seed" placeholder="seed（可选）" style="width:120px">
        <button class="primary" id="exam-generate">生成试卷</button>
      </div>
      <div id="paper"></div>
    </div>
    <div class="card">
      <h2>图片错题入库</h2>
      <div class="toolbar">
        <select id="ingest-course"></select>
        <input type="file" id="ingest-image" accept="image/*">
        <input id="ingest-bricks" placeholder="关联 brick_id（逗号分隔，可选）" style="min-width:260px">
      </div>
      <textarea id="ingest-text" placeholder="手动题干（无本地 OCR 时必填；有图片时会优先尝试 OCR/视觉钩子）"></textarea>
      <div class="actions"><button class="primary" id="ingest-submit">录入错题</button></div>
    </div>
  </section>

  <section class="panel" id="tab-affairs">
    <div class="card">
      <h2>Affairs · DDL 与监控</h2>
      <div class="toolbar">
        <button class="ghost" id="watch-run">监控预览（dry-run）</button>
        <button class="ghost" id="notify-preview">通知队列预览</button>
      </div>
      <div id="affairs-body"></div>
    </div>
  </section>
</main>

<aside id="chat-panel">
  <header><b>隔离问答</b><span class="spacer"></span>
    <button class="ghost" id="chat-close">×</button></header>
  <div id="chat-log"></div>
  <form id="chat-form">
    <textarea id="chat-input" placeholder="输入问题或 /help（历史独立保存）"></textarea>
    <button class="primary" type="submit">发送</button>
  </form>
</aside>

<div id="modal"><div class="modal-card">
  <div class="toolbar"><h3 id="modal-title"></h3><span class="spacer"></span>
    <button class="ghost" id="modal-close">×</button></div>
  <div class="body" id="modal-body"></div>
</div></div>
<div id="toast"></div>

<script defer src="/assets/katex/katex.min.js"></script>
<script defer src="/assets/katex/contrib/auto-render.min.js"></script>
<script>
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const STATUS_CLS = s => s || "unrated";
const fmtStatus = s => ({"red":"红","yellow":"黄","green":"绿","":"未评"}[s] || "未评");
let BOARD = {bricks: [], courses: [], heatmap: []};
let EXAM = {courses: []};
let CURRENT_PAPER = null;

function toast(text){const t=$("#toast");t.textContent=text;t.classList.add("show");
  clearTimeout(t._timer);t._timer=setTimeout(()=>t.classList.remove("show"),2000);}
function renderMath(node){ if(window.renderMathInElement){ try{
  renderMathInElement(node,{delimiters:[
    {left:"$$",right:"$$",display:true},{left:"$",right:"$",display:false},
    {left:"\\(",right:"\\)",display:false},{left:"\\[",right:"\\]",display:true}
  ],throwOnError:false});}catch(e){} } }
function textWithMath(text){const div=document.createElement("div");
  div.className="bubble assistant";div.textContent=text;renderMath(div);return div;}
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
function switchTab(name){
  $$(".tab").forEach(btn=>btn.classList.toggle("active",btn.dataset.tab===name));
  $$(".panel").forEach(p=>p.classList.toggle("active",p.id==="tab-"+name));
  if(name==="today") loadToday();
  if(name==="board") loadBoard();
  if(name==="workshop") loadWorkshop();
  if(name==="exam") loadExam();
  if(name==="affairs") loadAffairs();
}
$$(".tab").forEach(btn=>btn.onclick=()=>switchTab(btn.dataset.tab));

function markButtons(course,brickId){
  return `<div class="actions">
    <button class="red" data-mark="red" data-course="${esc(course)}" data-brick="${esc(brickId)}">红</button>
    <button class="yellow" data-mark="yellow" data-course="${esc(course)}" data-brick="${esc(brickId)}">黄</button>
    <button class="green" data-mark="green" data-course="${esc(course)}" data-brick="${esc(brickId)}">绿</button>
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
    const data = await api("/api/sprint");
    const sprint = $("#sprint-body");
    sprint.innerHTML = data.courses.map(c=>`
      <div class="course-block"><h3>${esc(c.name)}</h3>
        <div class="meta">红 ${c.counts.red||0} · 黄 ${c.counts.yellow||0} ·
          绿 ${c.counts.green||0} · 未评 ${c.counts.unrated||0}</div>
        ${c.items.length? c.items.map(it=>`
          <div class="item"><div class="title">${esc(it.title)}</div>
            <div class="meta">${esc(it.brick_id)} · ${esc(it.kind_label)} ·
              <span class="pill ${STATUS_CLS(it.status)}">${fmtStatus(it.status)}</span></div>
            ${markButtons(c.slug,it.brick_id)}</div>`).join("")
          : `<div class="empty">${esc(c.warning||"今天没有到期砖块")}</div>`}
      </div>`).join("") || `<div class="empty">尚未构建砖块库</div>`;
    bindMarks(sprint,loadToday);
    const recall = await api("/api/recall");
    const box = $("#recall-body");
    const row = r => `<div class="item"><div class="title">${esc(r.title)}</div>
      <div class="meta">${esc(r.course)} · ${esc(r.brick_id)} ·
        <span class="pill ${STATUS_CLS(r.status)}">${fmtStatus(r.status)}</span>
        ${r.due_at ? " · 到期 "+esc(r.due_at):""}${r.wrong_count? " · 错 "+r.wrong_count:""}</div>
      ${markButtons(r.course,r.brick_id)}</div>`;
    box.innerHTML = `<h3>到期 / 薄弱（${recall.due.length}）</h3>
      ${recall.due.map(row).join("")||`<div class="empty">没有到期砖块</div>`}
      <h3>未来 7 天（${recall.upcoming.length}）</h3>
      ${recall.upcoming.map(row).join("")||`<div class="empty">暂无排期</div>`}`;
    bindMarks(box,loadToday);
  }catch(err){ $("#sprint-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}

async function loadBoard(){
  try{
    BOARD = await api("/api/board");
    const heat = $("#heatmap");
    heat.innerHTML = BOARD.heatmap.map(h=>`
      <div class="heat-row"><div class="heat-label" title="${esc(h.title)}">
        ${esc(h.date)} · ${esc(h.title)}</div>
        ${["red","yellow","green","unrated"].map(k=>`
          <div class="heat-cell ${k}" title="${k}">${h.counts[k]||0}</div>`).join("")}
      </div>`).join("") || `<div class="empty">暂无砖块</div>`;
    renderBoardList();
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
  box.innerHTML = list.map((b,i)=>`
    <div class="item"><div class="title">${esc(b.title)}
      <span class="pill ${STATUS_CLS(b.status)}">${fmtStatus(b.status)}</span></div>
      <div class="meta">${esc(b.course_name)} · ${esc(b.lecture_stem)} ·
        ${esc(b.kind_label)} · ${esc(b.brick_id)}</div>
      <div class="actions">
        <button data-open="${i}">展开</button>
        <button data-lecture="${esc(b.course)}|${esc(b.lecture_stem)}">讲义预览</button>
      </div></div>`).join("") || `<div class="empty">没有匹配砖块</div>`;
  box.querySelectorAll("button[data-open]").forEach(btn=>{
    btn.onclick=()=>openBrick(list[Number(btn.dataset.open)]);
  });
  box.querySelectorAll("button[data-lecture]").forEach(btn=>{
    btn.onclick=()=>openLecture(btn.dataset.lecture);
  });
}
function openBrick(b){
  showModal(b.title, `
    <div class="meta">${esc(b.course_name)} · ${esc(b.lecture_stem)} ·
      ${esc(b.section)} · ${esc(b.kind_label)} · ${esc(b.brick_id)}</div>
    <div class="actions">${markButtons(b.course,b.brick_id)}</div>
    <pre class="preview" id="brick-body"></pre>
    <div class="actions"><button id="brick-lecture">讲义预览</button></div>`);
  const body = $("#brick-body"); body.textContent = b.body_md || "（无正文）";
  renderMath(body);
  bindMarks($("#modal-body"),()=>{loadBoard();});
  $("#brick-lecture").onclick=()=>openLecture(b.course+"|"+b.lecture_stem);
}
$("#board-search").oninput = renderBoardList;
$("#board-kind").onchange = renderBoardList;
$("#board-rebuild").onclick = async()=>{
  try{
    const course = BOARD.courses[0] && BOARD.courses[0].slug;
    if(!course){ toast("没有课程"); return; }
    await action("bricks.build",{course}); toast("砖块库已重建"); loadBoard();
  }catch(err){ toast(err.message); }
};

async function openLecture(spec){
  const [course,stem] = String(spec||"").split("|");
  try{
    const data = await api(`/api/lecture?course=${encodeURIComponent(course)}&stem=${encodeURIComponent(stem)}`);
    showModal(data.title+" · 讲义预览", `<pre class="preview" id="lecture-body"></pre>`);
    const body = $("#lecture-body"); body.textContent = data.markdown;
    renderMath(body);
  }catch(err){ toast(err.message); }
}

async function loadWorkshop(){
  try{
    const data = await api("/api/workshop");
    const box = $("#workshop-body");
    box.innerHTML = data.courses.map(c=>`
      <div class="course-block"><h3>${esc(c.name)}</h3>
        <div class="kv">
          <div><b>速查表 Markdown</b>${c.artifacts.cheatsheet_md.exists? "已生成 · "+esc(c.artifacts.cheatsheet_md.mtime):"未生成"}</div>
          <div><b>速查表 PDF</b>${c.artifacts.cheatsheet_pdf.exists? "已生成":"未生成"}</div>
          <div><b>薄弱点汇编</b>${c.artifacts.weak_md.exists? "已生成":"未生成"}</div>
          <div><b>合订本清单</b>${c.compendium.length? esc(c.compendium[0].prefix)+" · "+esc(c.compendium[0].generated_at):"无"}</div>
        </div>
        <div class="actions">
          <button data-build="${esc(c.slug)}">编译速查表（MD+TeX）</button>
          <button data-sheet="${esc(c.slug)}">预览速查表</button>
          <button data-refresh="${esc(c.slug)}">刷新讲次索引</button>
        </div>
        <h3>讲义（只读预览）</h3>
        ${c.lectures.map(l=>`<div class="item"><div class="title">${esc(l.title)}</div>
          <div class="meta">${esc(l.date)} · ${esc(l.stem)} · ${esc(l.source_kind)}</div>
          <div class="actions"><button data-lecture="${esc(c.slug)}|${esc(l.stem)}">预览</button></div>
          </div>`).join("")||`<div class="empty">暂无讲次</div>`}
      </div>`).join("");
    box.querySelectorAll("button[data-build]").forEach(btn=>btn.onclick=async()=>{
      try{ await action("compendium.build",{course:btn.dataset.build,build_pdf:false});
        toast("速查表已编译"); loadWorkshop(); }catch(err){ toast(err.message); }
    });
    box.querySelectorAll("button[data-sheet]").forEach(btn=>btn.onclick=async()=>{
      try{ const data = await api(`/api/cheatsheet?course=${encodeURIComponent(btn.dataset.sheet)}`);
        showModal("速查表预览", `<pre class="preview" id="sheet-body"></pre>`);
        const body=$("#sheet-body"); body.textContent=data.markdown; renderMath(body);
      }catch(err){ toast(err.message); }
    });
    box.querySelectorAll("button[data-refresh]").forEach(btn=>btn.onclick=async()=>{
      try{ await action("sessions.refresh",{course:btn.dataset.refresh});
        toast("索引已刷新"); loadWorkshop(); }catch(err){ toast(err.message); }
    });
    box.querySelectorAll("button[data-lecture]").forEach(btn=>{
      btn.onclick=()=>openLecture(btn.dataset.lecture);
    });
  }catch(err){ $("#workshop-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}

async function loadExam(){
  try{
    EXAM = await api("/api/exam");
    const options = EXAM.courses.map(c=>`<option value="${esc(c.slug)}">${esc(c.name)}</option>`).join("");
    $("#exam-course").innerHTML = options;
    $("#ingest-course").innerHTML = options;
    $("#paper").innerHTML = EXAM.courses.map(c=>`
      <div class="course-block"><h3>${esc(c.name)}</h3>
        <div class="meta">题库 ${c.questions} 题 · 错题 ${c.wrong_questions} 条 ·
          砖块 ${c.bricks} 块 · 红 ${(c.mastery_counts||{}).red||0} /
          黄 ${(c.mastery_counts||{}).yellow||0}</div>
        ${c.recent_exams.length? `<div class="meta">最近试卷：
          ${c.recent_exams.map(e=>esc(e.exam_id)).join("、")}</div>`:""}
      </div>`).join("");
  }catch(err){ $("#paper").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
}
$("#exam-generate").onclick = async()=>{
  try{
    const result = await action("exam.paper",{
      course:$("#exam-course").value, mode:$("#exam-mode").value,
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
            ${[1,2,3].map(l=>`<button data-hint="${esc(q.question_id)}" data-level="${l}">提示 ${l}</button>`).join("")}
            <button class="red" data-grade="${esc(q.question_id)}" data-result="wrong">答错</button>
            <button class="green" data-grade="${esc(q.question_id)}" data-result="correct">答对</button>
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

async function loadAffairs(){
  try{
    const data = await api("/api/affairs");
    const section = (title,items)=>`<h3>${title}（${items.length}）</h3>` +
      (items.map(d=>`<div class="item"><div class="title">#${d.id} ${esc(d.title)}</div>
        <div class="meta">${esc(d.course||"")} · 截止 ${esc(d.due)} ·
          <span class="pill">${esc(d.status)}</span></div>
        ${d.status==="pending"? `<div class="actions">
          <button data-complete="${d.id}">完成</button></div>`:""}</div>`).join("")
        || `<div class="empty">无</div>`);
    const box = $("#affairs-body");
    box.innerHTML = `
      <div class="grid2">
        <div>${section("已逾期",data.ddls.overdue)}${section("24 小时内",data.ddls.within_24h)}
          ${section("7 天内",data.ddls.within_7d)}</div>
        <div><h3>最新监控事件（${data.events.length}）</h3>
          ${data.events.map(e=>`<div class="item"><div class="title">${esc(e.title)}</div>
            <div class="meta">${esc(e.target)} · ${esc(e.detected_at)}
              ${e.due? " · 截止 "+esc(e.due):""} ·
              <span class="pill">${esc(e.status)}</span></div>
            ${e.url? `<div class="meta"><a href="${esc(e.url)}" target="_blank" rel="noreferrer">来源链接</a></div>`:""}
            </div>`).join("")||`<div class="empty">暂无事件</div>`}
          <h3>通知队列</h3>
          <div class="meta">待发 ${data.notify.counts.queued} · 待确认 ${data.notify.counts.pending}
            · 已发 ${data.notify.counts.sent} · 失败 ${data.notify.counts.failed}</div>
        </div>
      </div>`;
    box.querySelectorAll("button[data-complete]").forEach(btn=>btn.onclick=async()=>{
      try{ await action("ddl.complete",{id:Number(btn.dataset.complete)});
        toast("已完成 DDL #"+btn.dataset.complete); loadAffairs();
      }catch(err){ toast(err.message); }
    });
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
    const data = await api("/api/chat",{method:"POST",body:JSON.stringify({message})});
    loadChat();
  }catch(err){ toast(err.message); }
};

function showModal(title, html){
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").classList.add("open");
}
$("#modal-close").onclick = ()=>$("#modal").classList.remove("open");
$("#modal").onclick = (event)=>{ if(event.target === $("#modal")) $("#modal").classList.remove("open"); };
window.addEventListener("DOMContentLoaded", ()=>{ loadToday(); loadChat(); });
</script>
</body>
</html>
"""
