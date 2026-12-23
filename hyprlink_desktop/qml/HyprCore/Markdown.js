.pragma library

// Markdown -> blocks for the assistant. `t` is the Theme singleton (colours and fonts).
// Block types: rich (html), quote (html), code (lang, code, html), table (header, rows, raw), divider.

function escapeHtml(s) {
    return String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function plain(s) {
    return String(s || "").replace(/`([^`]+)`/g, "$1").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/(\*\*|__|~~|\*|_)/g, "").trim();
}

function inline(raw, t) {
    let text = String(raw || "").replace(/\u0000/g, "");
    const stash = [];
    const keep = html => "\u0000" + (stash.push(html) - 1) + "\u0000";

    text = text.replace(/``([^`]+)``|`([^`\n]+)`/g, (_, a, b) =>
        keep(`<span style="font-family:'${t.fontMono}'; color:${t.tertiary};">${escapeHtml(a !== undefined ? a : b)}</span>`));
    text = text.replace(/\[([^\]]+)\]\(((?:https?|mailto):[^\s)]+)\)/g, (_, label, url) =>
        keep(`<a href="${escapeHtml(url)}" style="color:${t.primary}; text-decoration:none;">${escapeHtml(label)}</a>`));
    text = escapeHtml(text)
        .replace(/\*\*\*([^\n*]+)\*\*\*/g, "<b><i>$1</i></b>")
        .replace(/\*\*([^\n*]+)\*\*|__([^\n_]+)__/g, (_, a, b) => `<b>${a || b}</b>`)
        .replace(/~~([^\n~]+)~~/g, "<s>$1</s>")
        .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<i>$2</i>")
        .replace(/(^|[\s(])_([^_\n]+)_($|[\s).,!?:;])/g, "$1<i>$2</i>$3");
    return text.replace(/\u0000(\d+)\u0000/g, (_, i) => stash[Number(i)]);
}

function highlight(code, t) {
    const re = /(#[^\n]*|\/\/[^\n]*|\/\*[\s\S]*?\*\/)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(true|false|null|None|True|False|\d+(?:\.\d+)?)\b|\b(sudo|pacman|yay|systemctl|hyprctl|git|cd|ls|cat|grep|rg|find|echo|export|return|def|class|import|from|if|elif|else|for|while|try|except|with|as|async|await|function|const|let|var|fi|done|then|do)\b/g;
    const colors = [t.outline, t.secondary, t.tertiary, t.primary];
    let out = "", last = 0, m;
    while ((m = re.exec(code)) !== null) {
        out += escapeHtml(code.slice(last, m.index));
        const kind = [1, 2, 3, 4].find(i => m[i] !== undefined);
        out += `<span style="color:${colors[kind - 1]};">${escapeHtml(m[0])}</span>`;
        last = re.lastIndex;
    }
    out += escapeHtml(code.slice(last));
    return `<pre style="margin:0; font-family:'${t.fontMono}'; font-size:12px;">${out}</pre>`;
}

function richLines(lines, t) {
    const parts = [];
    let para = [];
    const flush = () => {
        if (para.length) parts.push(`<p style="margin:0 0 6px 0; line-height:1.25;">${para.join("<br/>")}</p>`);
        para = [];
    };
    for (const line of lines) {
        if (!line.trim()) { flush(); continue; }
        let m = line.match(/^\s*(#{1,6})\s+(.+)$/);
        if (m) {
            flush();
            const size = [16, 15, 14, 13, 13, 13][m[1].length - 1];
            parts.push(`<p style="margin:8px 0 4px 0; font-size:${size}px; font-weight:600;">${inline(m[2], t)}</p>`);
            continue;
        }
        m = line.match(/^(\s*)(?:([-*+])(?:\s+\[([ xX])\])?|(\d+)[.)])\s+(.+)$/);
        if (m) {
            flush();
            const indent = 4 + Math.min(4, Math.floor(m[1].length / 2)) * 14;
            const marker = m[4] ? m[4] + "." : m[3] !== undefined ? (m[3].trim() ? "☑" : "☐") : "•";
            parts.push(`<p style="margin:1px 0 1px ${indent}px;"><span style="color:${t.textDim};">${marker}</span>&nbsp; ${inline(m[5], t)}</p>`);
            continue;
        }
        para.push(inline(line, t));
    }
    flush();
    // No gap below the last paragraph
    if (parts.length) parts.push(parts.pop().replace("margin:0 0 6px 0", "margin:0"));
    return parts.join("");
}

// Qt's JS engine has no regex lookbehind: escaped pipes are swapped out before splitting.
function cells(line) {
    const s = line.trim().replace(/\\\|/g, "\u0001").replace(/^\|/, "").replace(/\|$/, "");
    return s.split("|").map(c => c.replace(/\u0001/g, "|").trim());
}

function isSeparator(line) {
    return /^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)+\|?$/.test((line || "").trim());
}

function parse(raw, t) {
    const lines = String(raw || "").replace(/\r\n/g, "\n").split("\n");
    const blocks = [];
    let rich = [];
    const flush = () => {
        if (rich.length) {
            const html = richLines(rich, t);
            if (html) blocks.push({ type: "rich", html: html });
        }
        rich = [];
    };
    for (let i = 0; i < lines.length; i++) {
        const line = lines[i], trimmed = line.trim();
        const fence = trimmed.match(/^(`{3,}|~{3,})\s*([^\s`~]*)/);
        if (fence) {
            flush();
            const body = [];
            while (++i < lines.length && !lines[i].trim().startsWith(fence[1])) body.push(lines[i]);
            const code = body.join("\n");
            blocks.push({ type: "code", lang: fence[2] || "", code: code, html: highlight(code, t) });
            continue;
        }
        if (line.includes("|") && isSeparator(lines[i + 1]) && cells(line).length >= 2) {
            flush();
            const header = cells(line), rows = [], raw = [line, lines[i + 1]];
            i += 1;
            while (i + 1 < lines.length && lines[i + 1].includes("|") && lines[i + 1].trim()) {
                i++;
                raw.push(lines[i]);
                if (!isSeparator(lines[i])) rows.push(header.map((_, c) => inline(cells(lines[i])[c] || "", t)));
            }
            blocks.push({ type: "table", header: header.map(h => inline(h, t)), rows: rows, raw: raw.join("\n") });
            continue;
        }
        if (/^(\*{3,}|-{3,}|_{3,})$/.test(trimmed)) {
            flush();
            blocks.push({ type: "divider" });
            continue;
        }
        if (/^\s*>/.test(line)) {
            flush();
            const quote = [];
            for (; i < lines.length && /^\s*>/.test(lines[i]); i++) quote.push(lines[i].replace(/^\s*>\s?/, ""));
            i--;
            blocks.push({ type: "quote", html: richLines(quote, t) });
            continue;
        }
        rich.push(line);
    }
    flush();
    return blocks;
}
