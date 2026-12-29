// 离线富文本与公式渲染底座（Zero-CDN）：XSS 转义、代码保护、货币防误判、KaTeX 数学与时间戳装饰

const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function isLikelyMathExpr(inner, after){
  const body = String(inner == null ? "" : inner);
  if(!body || body.includes("\n")) return false;
  if(/^\s|\s$/.test(body)) return false;
  if(after && /^\d/.test(after)) return false;
  if(/[\u4e00-\u9fff]/.test(body) && !body.includes("\\")) return false;
  if(/^\d/.test(body) && !/[\\^_{}=+\-*/()<>]/.test(body)) return false;
  return true;
}

function mdInline(text){
  const source = String(text == null ? "" : text);
  const tokens = [];
  const stash = html => {
    const key = `\u0000RT${tokens.length}\u0000`;
    tokens.push(html);
    return key;
  };
  let work = source.replace(/`([^`\n]+)`/g, (m, code)=>stash(`<code>${esc(code)}</code>`));
  work = work.replace(/\\\(([^\n]+?)\\\)/g, m=>stash(esc(m)));

  // 保护真行内 $...$（免受 * 斜体破坏）并隔离货币 $10 至 $20 避免被 KaTeX 误配对
  let dollarOut = "";
  let i = 0;
  while(i < work.length){
    if(work[i] === "\\" && i + 1 < work.length && work[i + 1] === "$"){
      dollarOut += stash('<span class="nt-currency">$</span>');
      i += 2;
      continue;
    }
    if(work[i] !== "$"){
      dollarOut += work[i];
      i += 1;
      continue;
    }
    const closeIdx = work.indexOf("$", i + 1);
    if(closeIdx > i + 1){
      const inner = work.slice(i + 1, closeIdx);
      const after = work.slice(closeIdx + 1);
      const isMath = !(/^\s|\s$/.test(inner)) && !inner.includes("\n") &&
        !(after && /^\d/.test(after)) &&
        !(/[\u4e00-\u9fff]/.test(inner) && !inner.includes("\\")) &&
        !(/^\d/.test(inner) && !/[\\^_{}=+\-*/()<>]/.test(inner));
      if(isMath){
        dollarOut += stash(esc("$" + inner + "$"));
        i = closeIdx + 1;
        continue;
      }
    }
    dollarOut += stash('<span class="nt-currency">$</span>');
    i += 1;
  }
  work = dollarOut;

  // 独立于公式界定符外的 \boxed{...} 自动包入 $...$ 以交由 KaTeX 渲染
  let boxedOut = "";
  let pos = 0;
  while(pos < work.length){
    const hit = work.indexOf("\\boxed{", pos);
    if(hit < 0){
      boxedOut += work.slice(pos);
      break;
    }
    boxedOut += work.slice(pos, hit);
    let cursor = hit + 7;
    let depth = 1;
    while(cursor < work.length && depth > 0){
      if(work[cursor] === "\\" && cursor + 1 < work.length){ cursor += 2; continue; }
      if(work[cursor] === "{") depth += 1;
      else if(work[cursor] === "}") depth -= 1;
      cursor += 1;
    }
    if(depth === 0){
      boxedOut += stash(esc("$" + work.slice(hit, cursor) + "$"));
      pos = cursor;
    }else{
      boxedOut += work.slice(hit, hit + 7);
      pos = hit + 7;
    }
  }
  work = boxedOut;

  let out = esc(work);
  out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[^*])\*([^*\n]+)\*/g, (m, p, c)=>`${p}<em>${c}</em>`);
  out = out.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
  for(let idx = tokens.length - 1; idx >= 0; idx -= 1){
    out = out.split(`\u0000RT${idx}\u0000`).join(tokens[idx]);
  }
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
    if(/^\s*\\\[/.test(line)){
      const first = line.replace(/^\s*\\\[/, "");
      if(first.includes("\\]")){
        out.push(`<div class="math-block">$$\n${esc(first.split("\\]")[0])}\n$$</div>`);
        i++; continue;
      }
      const buf = [first];
      i++;
      while(i < lines.length){
        if(lines[i].includes("\\]")){
          buf.push(lines[i].split("\\]")[0]);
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
      !/^(#{1,6})\s|^\s*```|^\s*\$\$|^\s*\\\[|^\s*>|^\s*([-*+]|\d+\.)\s/.test(lines[i]) &&
      !rawTag(lines[i]) &&
      !(lines[i].includes("|") && i+1<lines.length && isSep(lines[i+1]))){
      buf.push(lines[i]); i++; }
    out.push(`<p>${mdInline(buf.join(" "))}</p>`);
  }
  return unescapeTags(out.join("\n"));
}

function renderMath(node){
  if(!node || typeof window === "undefined") return;
  if(window.renderMathInElement){
    try{
      window.renderMathInElement(node, {
        delimiters:[
          {left:"$$", right:"$$", display:true},
          {left:"$", right:"$", display:false},
          {left:"\\(", right:"\\)", display:false},
          {left:"\\[", right:"\\]", display:true},
        ],
        ignoredTags:["script","noscript","style","textarea","pre","code","option"],
        ignoredClasses:["nt-currency"],
        throwOnError:false,
      });
    }catch(e){}
  }
}

function parseClockSeconds(text){
  const parts = String(text || "").trim().split(":").map(Number);
  if(parts.some(n=>!isFinite(n))) return null;
  if(parts.length === 2) return parts[0] * 60 + parts[1];
  if(parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

function decorateTimestamps(container, options){
  if(!container || typeof document === "undefined" || !document.createTreeWalker) return;
  const bareTs = Boolean(options && options.bareTimestamps);
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, null);
  const textNodes = [];
  while(walker.nextNode()) textNodes.push(walker.currentNode);
  const bracketTest = bareTs
    ? /(?:\[(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*[-–—~]\s*(\d{1,2}:\d{2}(?::\d{2})?))?\]|(?:^|\s)(\d{1,2}:[0-5]\d(?::[0-5]\d)?)(?=\s|$|[，。,.、：:]))/
    : /\[(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*[-–—~]\s*(\d{1,2}:\d{2}(?::\d{2})?))?\]/;
  const bracketRe = new RegExp(bracketTest.source, "g");
  textNodes.forEach(node=>{
    const parent = node.parentNode;
    if(!parent || (parent.closest && parent.closest("pre, code, script, style, .nt-ts, .katex"))) return;
    const text = node.nodeValue || "";
    if(!bracketTest.test(text)) return;
    bracketRe.lastIndex = 0;
    const frag = document.createDocumentFragment();
    let last = 0, match;
    while((match = bracketRe.exec(text))){
      const isBare = bareTs && !match[1] && match[3];
      let matchStart = match.index;
      let labelText = "";
      let start = null;
      let end = null;
      if(isBare){
        const lead = match[0].slice(0, match[0].length - match[3].length);
        matchStart += lead.length;
        labelText = match[3];
        start = parseClockSeconds(match[3]);
      }else{
        labelText = match[0].slice(1, -1);
        start = parseClockSeconds(match[1]);
        if(match[2] != null) end = parseClockSeconds(match[2]);
      }
      if(matchStart > last){
        frag.appendChild(document.createTextNode(text.slice(last, matchStart)));
      }
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nt-ts";
      btn.dataset.ts = String(start == null ? 0 : start);
      if(end != null) btn.dataset.tsEnd = String(end);
      btn.textContent = labelText;
      frag.appendChild(btn);
      last = bracketRe.lastIndex;
    }
    if(last < text.length){
      frag.appendChild(document.createTextNode(text.slice(last)));
    }
    parent.replaceChild(frag, node);
  });
}

export {
  esc,
  isLikelyMathExpr,
  mdInline,
  mdToHtml,
  renderMath,
  parseClockSeconds,
  decorateTimestamps,
};
