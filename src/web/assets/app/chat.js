import {
  state, $, esc, badge, api, action, toast, showModal, closeModal, bridgeFetch,
  switchTab, hasTab, pluginEnabled, openPluginCenter, chatSessionQuery,
  getUiPref, saveUiPref,
} from "./core.js";
import { mdToHtml, renderMath } from "./rich_text.js";
import { loadToday } from "./today.js";

/* ---------- 聊天（复用 8766 多轮 Agent + 离线本地快捷指令） ---------- */
const chatPanel = $("#chat-panel");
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
  const tools = Array.isArray(state.AI_STATUS.assistant_tools)
    ? state.AI_STATUS.assistant_tools : [];
  toolsBox.innerHTML = `<div class="chat-tools-hd">本地工具能力目录
      <span class="meta">${tools.length} 项 · 随已启用插件自动更新</span></div>
    <div class="chat-tool-chips">${tools.length ? tools.map(tool=>`
      <span class="chat-tool-chip ${tool.kind === "write" ? "write" : ""}"
        title="${esc(tool.summary || "")}">
        <b>${esc(tool.label || tool.id || "")}</b>
        ${tool.usage && tool.usage !== tool.label ? `<span>${esc(tool.usage)}</span>` : ""}
      </span>`).join("") : `<span class="meta">尚未读取到工具目录，可输入 /help 查看。</span>`}</div>`;
  if(state.AI_STATUS.llm_enabled){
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
          if(state.LAST_OVERVIEW) loadToday();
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
    state.loaders.checkService();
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
function normalizeUiTraceLevel(level){
  const raw = String(level || "").trim().toLowerCase();
  if(raw === "full") return "full";
  if(raw === "detail" || raw === "detailed") return "detail";
  return "compact";
}
function canonicalPrefTraceLevel(uiLevel){
  if(uiLevel === "full") return "full";
  if(uiLevel === "detail") return "detailed";
  return "concise";
}
try{
  const savedTraceLevel = localStorage.getItem(CHAT_TRACE_LEVEL_KEY);
  if(savedTraceLevel) state.CHAT_TRACE_LEVEL = normalizeUiTraceLevel(savedTraceLevel);
}catch(err){}
function readChatTraceLevel(){ return state.CHAT_TRACE_LEVEL; }
function syncChatTraceButtons(){
  const sw = $("#chat-trace-switch");
  if(!sw) return;
  sw.querySelectorAll("[data-trace-level]").forEach(btn=>{
    btn.classList.toggle("active", btn.dataset.traceLevel === state.CHAT_TRACE_LEVEL);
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
function setChatTraceLevel(level, options){
  const norm = normalizeUiTraceLevel(level);
  state.CHAT_TRACE_LEVEL = norm;
  try{ localStorage.setItem(CHAT_TRACE_LEVEL_KEY, norm); }catch(err){}
  if(!(options && options.skipRemote)){
    saveUiPref({chat_trace_level: canonicalPrefTraceLevel(norm)});
  }
  syncChatTraceButtons();
  applyChatTraceVisibility();
}
function initChatTraceSwitch(){
  if(state.UI_PREFS_LOADED){
    const prefLevel = getUiPref("chat_trace_level", "");
    if(prefLevel){
      state.CHAT_TRACE_LEVEL = normalizeUiTraceLevel(prefLevel);
    }
  }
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
  details.hidden = state.CHAT_TRACE_LEVEL === "compact";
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
    extra.hidden = state.CHAT_TRACE_LEVEL !== "full";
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
    const row = document.createElement("div");
    row.className = "chat-index-row";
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
    row.appendChild(btn);
    const ops = [
      ["完成", `${entry.index} 完成`],
      ["+1天", `${entry.index} +1天`],
      ["转通知", `${entry.index} 转通知`],
    ];
    ops.forEach(([label, cmd])=>{
      const opBtn = document.createElement("button");
      opBtn.type = "button";
      opBtn.className = "chat-index-op-btn";
      opBtn.disabled = !isLatest;
      opBtn.dataset.chatIndexOp = label;
      opBtn.title = isLatest ? `触发确认：${cmd}` : "列表已刷新，旧序号已失效";
      opBtn.textContent = label;
      opBtn.onclick = ()=>{
        if(!isLatest) return;
        sendChatMessage(cmd);
      };
      row.appendChild(opBtn);
    });
    bar.appendChild(row);
  });
  if(!isLatest){
    const staleTag = document.createElement("span");
    staleTag.className = "meta";
    staleTag.textContent = "已刷新失效";
    bar.appendChild(staleTag);
  }
  return bar;
}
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
    body: JSON.stringify(Object.assign({client_id: state.CLIENT_ID}, payload || {}))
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
  state.CHAT_SENDING = Boolean(busy);
  const btn = $("#chat-send-btn");
  if(btn){
    btn.disabled = state.CHAT_SENDING;
    btn.setAttribute("aria-busy", state.CHAT_SENDING ? "true" : "false");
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
  return api(chatStatusPath(messageId, state.CLIENT_ID), {timeoutMs: 15000});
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
      state.CHAT_LATEST_LIST_MSG_ID = String(data.list_message_id);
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
  if(state.CHAT_SENDING) return false;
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
  if(state.CHAT_SENDING && !options.fromSend) return false;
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
    state.CHAT_LATEST_LIST_MSG_ID = latestListMsgId;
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
  const filters = (typeof state.AFFAIRS_FILTER !== "undefined" && state.AFFAIRS_FILTER) ? {
    status: state.AFFAIRS_FILTER.status || "",
    course: state.AFFAIRS_FILTER.course || "",
    kind: state.AFFAIRS_FILTER.kind || "",
  } : {};
  return {
    tab: activeTab,
    view: (typeof state.AFFAIRS_VIEW !== "undefined") ? state.AFFAIRS_VIEW : "",
    filters: filters,
    selected_ddl_id: (typeof state.SELECTED_DDL_ID !== "undefined" && state.SELECTED_DDL_ID)
      ? Number(state.SELECTED_DDL_ID) : null,
    visible_ddl_ids: visible.slice(0, 20),
    target_message_id: state.CHAT_LATEST_LIST_MSG_ID || "",
    page: String(location.hash || ""),
  };
}
async function sendChatMessage(message){
  if(state.CHAT_SENDING) return;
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
      body:JSON.stringify({message:displayText, client_id:state.CLIENT_ID,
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
  if(state.CHAT_SENDING) return;
  const input = $("#chat-input");
  const message = input.value.trim();
  if(!message && !CHAT_ATTACHMENTS.length) return;
  if(CHAT_UPLOADING){ toast("附件上传中，请稍候"); return; }
  await sendChatMessage(message);
};


state.loaders.renderAssistantMeta = renderAssistantMeta;
state.loaders.loadChat = loadChat;
state.loaders.resumePendingChatPull = resumePendingChatPull;
state.loaders.wakeChatPull = wakeChatPull;
state.loaders.askAssistant = askAssistant;
state.loaders.initChatTraceSwitch = initChatTraceSwitch;

export {
  appendAssistantNote, renderAssistantMeta, summarizeUnreadFeed, startFlashcardDrill,
  runAssistantQuickAction, askAssistant, appendChatConfirm,
  CHAT_THINKING_TEXT, CHAT_REQUEST_TIMEOUT_MS, CHAT_STATUS_POLL_MS, CHAT_STATUS_POLL_MAX_MS,
  CHAT_PENDING_KEY, CHAT_TRACE_LEVEL_KEY,
  readChatTraceLevel, syncChatTraceButtons, applyChatTraceVisibility, setChatTraceLevel, initChatTraceSwitch,
  buildChatTraceNode, buildChatIndexBadgesNode,
  normalizeChatSendText, newChatMessageId, chatStatusPath, chatAttachmentPreviewItem, chatErrorBubbleText,
  mailDraftNeedsAttachment, renderChatAttachments, savePendingChat, readPendingChat, clearPendingChat,
  wakeChatPull, fetchChatStatus, waitForChatResult, finishChatSuccess, resumePendingChatPull,
  loadChat, collectUiContext, sendChatMessage,
};
