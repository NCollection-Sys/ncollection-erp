/** @odoo-module **/
// MODEL OUTPUT IS UNTRUSTED DATA. Everything is escaped first; a deliberately small markdown subset (bold, inline code,
// "- " and "1. " lists, paragraphs) is then rebuilt out of the escaped text. No path leads from an answer to raw HTML.
import { markup } from "@odoo/owl";

function escapeHtml(text) {
    return String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#x27;");
}

function inline(escaped) {
    return escaped
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
}

export function renderMarkdownSubset(text) {
    const parts = [];
    let list = null;
    const flush = () => {
        if (list) {
            parts.push(`<${list.tag}><li>${list.items.join("</li><li>")}</li></${list.tag}>`);
            list = null;
        }
    };
    for (const line of String(text || "").split(/\r?\n/)) {
        const escaped = escapeHtml(line);
        const item = escaped.match(/^\s*(-|•|\d+[.)])\s+(.*)$/);
        if (item) {
            const tag = /\d/.test(item[1]) ? "ol" : "ul";
            if (!list || list.tag !== tag) {
                flush();
                list = { tag, items: [] };
            }
            list.items.push(inline(item[2]));
            continue;
        }
        flush();
        if (escaped.trim()) {
            parts.push(`<p dir="auto">${inline(escaped.replace(/^#+\s*/, ""))}</p>`);
        }
    }
    flush();
    // Safe because of the escape-first construction above.
    return markup(parts.join(""));
}
