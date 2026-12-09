import MarkdownIt from 'markdown-it';
import type {Token} from 'markdown-it';
import hljs from 'highlight.js/lib/core';
import bash from 'highlight.js/lib/languages/bash';
import cpp from 'highlight.js/lib/languages/cpp';
import css from 'highlight.js/lib/languages/css';
import go from 'highlight.js/lib/languages/go';
import java from 'highlight.js/lib/languages/java';
import javascript from 'highlight.js/lib/languages/javascript';
import json from 'highlight.js/lib/languages/json';
import markdown from 'highlight.js/lib/languages/markdown';
import python from 'highlight.js/lib/languages/python';
import rust from 'highlight.js/lib/languages/rust';
import sql from 'highlight.js/lib/languages/sql';
import typescript from 'highlight.js/lib/languages/typescript';
import xml from 'highlight.js/lib/languages/xml';
import yaml from 'highlight.js/lib/languages/yaml';

hljs.registerLanguage('javascript', javascript);
hljs.registerLanguage('typescript', typescript);
hljs.registerLanguage('python', python);
hljs.registerLanguage('json', json);
hljs.registerLanguage('bash', bash);
hljs.registerLanguage('sql', sql);
hljs.registerLanguage('xml', xml);
hljs.registerLanguage('css', css);
hljs.registerLanguage('java', java);
hljs.registerLanguage('go', go);
hljs.registerLanguage('cpp', cpp);
hljs.registerLanguage('rust', rust);
hljs.registerLanguage('yaml', yaml);
hljs.registerLanguage('markdown', markdown);

hljs.registerAliases(['js', 'jsx', 'mjs', 'cjs'], {languageName: 'javascript'});
hljs.registerAliases(['ts', 'tsx'], {languageName: 'typescript'});
hljs.registerAliases(['py'], {languageName: 'python'});
hljs.registerAliases(['sh', 'shell', 'zsh'], {languageName: 'bash'});
hljs.registerAliases(['html', 'vue', 'svg'], {languageName: 'xml'});
hljs.registerAliases(['golang'], {languageName: 'go'});
hljs.registerAliases(['c', 'cc', 'cxx', 'h', 'hpp'], {languageName: 'cpp'});
hljs.registerAliases(['rs'], {languageName: 'rust'});
hljs.registerAliases(['yml'], {languageName: 'yaml'});
hljs.registerAliases(['md'], {languageName: 'markdown'});

const forbiddenProtocolPattern = /^(?:javascript|vbscript|data|file):/i;
const allowedProtocolPattern = /^(?:https?:|mailto:)/i;
const schemePattern = /^[a-zA-Z][a-zA-Z0-9+.-]*:/;

export function escapeHtml(raw: string): string {
    return raw
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

export function isSafeLinkUrl(url: string): boolean {
    const normalized = url.trim().replace(/[\u0000-\u001f\u007f-\u009f\s]+/g, '');
    if (!normalized || forbiddenProtocolPattern.test(normalized)) return false;
    if (schemePattern.test(normalized)) return allowedProtocolPattern.test(normalized);
    return true;
}

function renderCodeBlock(code: string, rawInfo: string): string {
    const rawLang = rawInfo.trim().split(/\s+/)[0] ?? '';
    const lowerLang = rawLang.toLowerCase();
    const matchedLang = lowerLang && hljs.getLanguage(lowerLang) ? lowerLang : '';
    const highlighted = matchedLang
        ? hljs.highlight(code, {language: matchedLang, ignoreIllegals: true}).value
        : escapeHtml(code);
    const label = escapeHtml(lowerLang || 'text');
    const codeClass = matchedLang ? `hljs language-${escapeHtml(matchedLang)}` : 'hljs';
    return (
        `<div class="md-code-block">` +
        `<div class="md-code-header">` +
        `<span class="md-code-lang">${label}</span>` +
        `<button type="button" class="md-code-copy" data-copy-code="true">复制代码</button>` +
        `</div>` +
        `<pre class="md-code-pre"><code class="${codeClass}">${highlighted}</code></pre>` +
        `</div>`
    );
}

// 将表格对齐的 style 属性转为类名，避免违反 CSP style-src 'self'。
function replaceTableCellAlignStyle(token: Token) {
    const rawStyle = token.attrGet('style');
    if (rawStyle === null) return;
    const style = String(rawStyle);
    const match = /text-align\s*:\s*(left|center|right)/i.exec(style);
    if (token.attrs) {
        token.attrs = token.attrs.filter(([name]) => name !== 'style');
    }
    if (match) {
        token.attrJoin('class', `md-align-${match[1].toLowerCase()}`);
    }
}

const md = new MarkdownIt({
    html: false,
    linkify: true,
    breaks: true,
});

md.validateLink = isSafeLinkUrl;

const defaultLinkOpen = md.renderer.rules.link_open;
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
    const token = tokens[idx];
    const rawHref = token.attrGet('href');
    const href = rawHref === null ? '' : String(rawHref);
    if (!href.startsWith('#')) {
        token.attrSet('target', '_blank');
        token.attrSet('rel', 'noopener noreferrer');
    }
    return defaultLinkOpen ? defaultLinkOpen(tokens, idx, options, env, self) : self.renderToken(tokens, idx, options);
};

const defaultThOpen = md.renderer.rules.th_open;
md.renderer.rules.th_open = (tokens, idx, options, env, self) => {
    replaceTableCellAlignStyle(tokens[idx]);
    return defaultThOpen ? defaultThOpen(tokens, idx, options, env, self) : self.renderToken(tokens, idx, options);
};

const defaultTdOpen = md.renderer.rules.td_open;
md.renderer.rules.td_open = (tokens, idx, options, env, self) => {
    replaceTableCellAlignStyle(tokens[idx]);
    return defaultTdOpen ? defaultTdOpen(tokens, idx, options, env, self) : self.renderToken(tokens, idx, options);
};

md.renderer.rules.table_open = () => '<div class="md-table-wrap"><table>';
md.renderer.rules.table_close = () => '</table></div>';

// 页面 CSP 限定 img-src 'self'，外部图片转为安全外链，避免破损图标与第三方追踪泄露。
md.renderer.rules.image = (tokens, idx, options, env, self) => {
    const token = tokens[idx];
    const rawSrc = token.attrGet('src');
    const src = rawSrc === null ? '' : String(rawSrc).trim();
    const alt = self.renderInlineAsText(token.children ?? [], options, env).trim() || '查看图片';
    if (src.startsWith('/') && !src.startsWith('//')) {
        return `<img src="${escapeHtml(src)}" alt="${escapeHtml(alt)}">`;
    }
    if (isSafeLinkUrl(src)) {
        return `<a href="${escapeHtml(src)}" target="_blank" rel="noopener noreferrer" class="md-image-link">${escapeHtml(alt)}</a>`;
    }
    return escapeHtml(`[${alt}]`);
};

md.renderer.rules.fence = (tokens, idx) => {
    const token = tokens[idx];
    return renderCodeBlock(token.content, token.info);
};

md.renderer.rules.code_block = (tokens, idx) => {
    const token = tokens[idx];
    return renderCodeBlock(token.content, '');
};

export function renderMarkdown(source: string): string {
    if (!source) return '';
    return md.render(source);
}
