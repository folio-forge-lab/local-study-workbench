// 离线富文本与公式渲染底座（Zero-CDN）：XSS 转义、代码保护、货币防误判、KaTeX 数学与时间戳装饰

const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function isLikelyMathExpr(inner, after){
  const raw = String(inner == null ? "" : inner);
  const body = raw.trim();
  if(!body || raw.includes("\n")) return false;
  if(after && /^\d/.test(after)) return false;
  if(/[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/.test(body) && !body.includes("\\")) return false;
  if(/^\d/.test(body) && /[+\-*/=<>]$/.test(body) && !/\^[+-]$/.test(body)) return false;
  if(/^\d+(?:[.,]\d+)?$/.test(body) && after && /^\s*\d/.test(after)) return false;
  if(/^\d/.test(body) && /(?:^|\s)(?:and|or|to|usd|cny|rmb|dollars?|yuan)(?=\s|$)/i.test(body)) return false;
  return true;
}

function findClosingDollar(str, start){
  let pos = start;
  while(pos < str.length){
    const idx = str.indexOf("$", pos);
    if(idx < 0) return -1;
    let slashes = 0;
    for(let k = idx - 1; k >= 0 && str[k] === "\\"; k -= 1) slashes += 1;
    if(slashes % 2 === 0) return idx;
    pos = idx + 1;
  }
  return -1;
}

function protectCodeSpans(src){
  const slots = [];
  const stash = raw => {
    const token = `\u0001RTCODE${slots.length}\u0001`;
    slots.push(raw);
    return token;
  };
  let work = String(src == null ? "" : src).replace(/\r\n?/g, "\n");
  work = work.replace(/```[\s\S]*?```/g, m=>stash(m));
  work = work.replace(/`([^`\n]+)`/g, m=>stash(m));
  return {
    text: work,
    restore: s => {
      let out = String(s == null ? "" : s);
      for(let i = slots.length - 1; i >= 0; i -= 1){
        out = out.split(`\u0001RTCODE${i}\u0001`).join(slots[i]);
      }
      return out;
    },
  };
}

function extractBoxedAll(inner){
  let text = String(inner || "");
  const contents = [];
  let guard = 0;
  while(guard++ < 20){
    const idx = text.indexOf("\\boxed");
    if(idx < 0) break;
    let pos = idx + "\\boxed".length;
    while(pos < text.length && /\s/.test(text[pos])) pos++;
    if(text[pos] !== "{"){ text = text.slice(0, idx) + text.slice(idx + 6); continue; }
    let depth = 0, end = -1;
    for(let i = pos; i < text.length; i++){
      const ch = text[i];
      if(ch === "\\" && i + 1 < text.length){ i += 1; continue; }
      if(ch === "{") depth++;
      else if(ch === "}"){
        depth--;
        if(depth === 0){ end = i; break; }
      }
    }
    if(end < 0) break;
    const content = text.slice(pos + 1, end).trim();
    contents.push(content);
    text = text.slice(0, idx) + content + text.slice(end + 1);
  }
  return {text: text.trim(), contents: contents};
}

function sanitizeMathText(text){
  const guarded = protectCodeSpans(text);
  let s = guarded.text;
  const displays = [];
  s = s.replace(/\$\$([\s\S]*?)\$\$/g, (match, inner)=>{
    if(!inner.trim()) return " ";
    const idx = displays.push(inner) - 1;
    return " \u0001RTDISP" + idx + "\u0001 ";
  });
  s = s.replace(/\$\$/g, " ");
  s = s.split("\n").map(line=>{
    let out = "";
    let i = 0;
    while(i < line.length){
      if(line[i] === "\\" && i + 1 < line.length){
        out += line.slice(i, i + 2);
        i += 2;
        continue;
      }
      if(line[i] !== "$"){
        out += line[i];
        i += 1;
        continue;
      }
      const closeIdx = findClosingDollar(line, i + 1);
      if(closeIdx > i + 1){
        const inner = line.slice(i + 1, closeIdx);
        const after = line.slice(closeIdx + 1);
        if(isLikelyMathExpr(inner, after)){
          let depth = 0;
          for(let k = 0; k < inner.length; k++){
            const ch = inner[k];
            if(ch === "\\" && k + 1 < inner.length){ k += 1; continue; }
            if(ch === "{") depth++;
            else if(ch === "}") depth--;
          }
          out += depth === 0 ? "$" + inner.trim() + "$" : `\\$${inner}\\$`;
          i = closeIdx + 1;
          continue;
        }
      }
      out += line[i];
      i += 1;
    }
    return out;
  }).join("\n");
  s = s.replace(/\u0001RTDISP(\d+)\u0001/g, (m, idx)=>"$$" + displays[Number(idx)] + "$$");
  return guarded.restore(s);
}

function normalizeDisplayBlocks(md){
  const guarded = protectCodeSpans(md);
  const lines = guarded.text.split("\n");
  const out = [];
  let inDisplay = false;
  for(const raw of lines){
    const trimmed = raw.trim();
    if(!inDisplay && trimmed.startsWith("$$")){
      if(out.length && out[out.length - 1].trim() !== "") out.push("");
      out.push(raw);
      if(!trimmed.slice(2).includes("$$")) inDisplay = true;
      continue;
    }
    if(inDisplay){
      out.push(raw);
      if(trimmed.includes("$$")) inDisplay = false;
      continue;
    }
    out.push(raw);
  }
  return guarded.restore(out.join("\n"));
}

function promoteDisplayStyle(md){
  const guarded = protectCodeSpans(md);
  const parts = guarded.text.split("$$");
  const promoted = parts.map((seg, idx)=>{
    if(idx % 2 === 1) return seg;
    return seg.split("\n").map(line=>{
      let out = "";
      let i = 0;
      while(i < line.length){
        if(line[i] === "\\" && i + 1 < line.length){
          out += line.slice(i, i + 2);
          i += 2;
          continue;
        }
        if(line[i] !== "$"){
          out += line[i];
          i += 1;
          continue;
        }
        const closeIdx = findClosingDollar(line, i + 1);
        if(closeIdx > i + 1){
          const inner = line.slice(i + 1, closeIdx);
          const after = line.slice(closeIdx + 1);
          if(isLikelyMathExpr(inner, after)){
            if(!/\\displaystyle/.test(inner) &&
               /\\(frac|dfrac|lim|sum|int|prod|oint)\b/.test(inner)){
              out += "$\\displaystyle " + inner.trim() + "$";
            }else{
              out += "$" + inner.trim() + "$";
            }
            i = closeIdx + 1;
            continue;
          }
        }
        out += line[i];
        i += 1;
      }
      return out;
    }).join("\n");
  }).join("$$");
  return guarded.restore(promoted);
}

function mathBoxedPreprocess(md){
  const guarded = protectCodeSpans(md);
  const boxes = [];
  const mathRe = /\$\$([\s\S]*?)\$\$|\\\[([\s\S]*?)\\\]|\\\(([^\n]+?)\\\)|\$([^$\n]+?)\$/g;
  let out = guarded.text.replace(mathRe, (match, disp, bracket, paren, inline, offset)=>{
    const inner = disp !== undefined ? disp
      : (bracket !== undefined ? bracket
      : (paren !== undefined ? paren : inline));
    if(inline !== undefined){
      const after = guarded.text.slice(offset + match.length);
      if(!isLikelyMathExpr(inline, after)) return match;
    }
    if(!inner || inner.indexOf("\\boxed") < 0) return match;
    const extracted = extractBoxedAll(inner);
    const content = extracted.text.trim() || (extracted.contents[0] || "");
    if(!content) return "";
    const idx = boxes.push(content) - 1;
    return `@@RTCONCL${idx}@@`;
  });
  if(out.indexOf("\\boxed") >= 0){
    const extracted = extractBoxedAll(out);
    out = extracted.text;
  }
  out = out.replace(/(@@RTCONCL\d+@@)[。．.；;]+/g, "$1");
  return {md: guarded.restore(out), boxes: boxes};
}

function renderRichMd(el, md, options){
  if(!el) return;
  const opts = options || {};
  const cls = String(opts.conclusionClass || "rt-conclusion");
  let work = String(md == null ? "" : md);
  if(opts.sanitize !== false) work = sanitizeMathText(work);
  if(opts.promoteDisplay !== false) work = promoteDisplayStyle(work);
  const processed = mathBoxedPreprocess(work);
  const mdInput = opts.normalizeBlocks !== false
    ? normalizeDisplayBlocks(processed.md) : processed.md;
  let html = mdToHtml(mdInput);
  processed.boxes.forEach((content, idx)=>{
    const token = `@@RTCONCL${idx}@@`;
    const boxHtml = `<span class="${esc(cls)}" role="note"><span class="${esc(cls)}-tag">结论</span><span class="${esc(cls)}-math">$$${esc(content)}$$</span></span>`;
    html = html.split(token).join(boxHtml);
  });
  el.innerHTML = html;
  renderMath(el);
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
    const closeIdx = findClosingDollar(work, i + 1);
    if(closeIdx > i + 1){
      const inner = work.slice(i + 1, closeIdx);
      const after = work.slice(closeIdx + 1);
      if(isLikelyMathExpr(inner, after)){
        dollarOut += stash(esc("$" + inner.trim() + "$"));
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
  const cells = s => {
    const out = []; let cur = "";
    let code = false, dd = false, d = false, paren = false, bracket = false;
    for(let k = 0; k < s.length; k++){
      const ch = s[k];
      if(ch === "\\" && k + 1 < s.length){
        const nx = s[k + 1];
        if(nx === "(") paren = true;
        else if(nx === ")") paren = false;
        else if(nx === "[") bracket = true;
        else if(nx === "]") bracket = false;
        cur += ch + nx; k += 1; continue;
      }
      if(ch === "`"){ code = !code; cur += ch; continue; }
      if(!code && ch === "$"){
        if(s[k + 1] === "$" && !d){ dd = !dd; cur += "$$"; k += 1; continue; }
        if(!dd) d = !d;
        cur += ch; continue;
      }
      if(!code && ch === "|" && !d && !dd && !paren && !bracket){
        out.push(cur); cur = ""; continue;
      }
      cur += ch;
    }
    out.push(cur);
    return out.map(x=>x.trim())
      .filter((x,idx,arr)=>!(idx===0&&x==="")&&!(idx===arr.length-1&&x===""));
  };
  const quoteHtml = arr => {
    const parts = []; const text = [];
    const flushText = ()=>{
      if(text.length){ parts.push(text.map(mdInline).join("<br>")); text.length = 0; }
    };
    let j = 0;
    while(j < arr.length){
      const row = arr[j];
      if(/^\s*\$\$/.test(row)){
        flushText();
        const first = row.replace(/^\s*\$\$/, "");
        if(first.includes("$$")){
          parts.push(`<div class="math-block">$$\n${esc(first.split("$$")[0])}\n$$</div>`);
          j += 1; continue;
        }
        const dbuf = [first]; j += 1;
        while(j < arr.length){
          if(arr[j].includes("$$")){ dbuf.push(arr[j].split("$$")[0]); j += 1; break; }
          dbuf.push(arr[j]); j += 1;
        }
        parts.push(`<div class="math-block">$$\n${esc(dbuf.join("\n"))}\n$$</div>`);
        continue;
      }
      if(/^\s*\\\[/.test(row)){
        flushText();
        const first = row.replace(/^\s*\\\[/, "");
        if(first.includes("\\]")){
          parts.push(`<div class="math-block">$$\n${esc(first.split("\\]")[0])}\n$$</div>`);
          j += 1; continue;
        }
        const dbuf = [first]; j += 1;
        while(j < arr.length){
          if(arr[j].includes("\\]")){ dbuf.push(arr[j].split("\\]")[0]); j += 1; break; }
          dbuf.push(arr[j]); j += 1;
        }
        parts.push(`<div class="math-block">$$\n${esc(dbuf.join("\n"))}\n$$</div>`);
        continue;
      }
      text.push(row); j += 1;
    }
    flushText();
    return parts.join("");
  };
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
      out.push(`<blockquote>${quoteHtml(buf)}</blockquote>`); continue;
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
  protectCodeSpans,
  extractBoxedAll,
  sanitizeMathText,
  normalizeDisplayBlocks,
  promoteDisplayStyle,
  mathBoxedPreprocess,
  mdInline,
  mdToHtml,
  renderMath,
  renderRichMd,
  parseClockSeconds,
  decorateTimestamps,
};
