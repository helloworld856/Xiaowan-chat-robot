import type {Emotion} from './global_config.ts';

export interface QuoteTarget {
    speaker: string;
    text: string;
}

export const TIME_DIVIDER_GAP_MS = 5 * 60 * 1000;
const MAX_QUOTE_SNIPPET_CHARS = 240;
const QUOTE_HEADER_PATTERN = /^【引用 ([^：\r\n]{1,40})：([\s\S]+?)】\r?\n([\s\S]+)$/;

function pad2(value: number): string {
    return String(value).padStart(2, '0');
}

function isSameLocalDay(first: Date, second: Date): boolean {
    return first.getFullYear() === second.getFullYear()
        && first.getMonth() === second.getMonth()
        && first.getDate() === second.getDate();
}

export function shouldShowTimeDivider(currentAt: number | null | undefined,
                                      previousAt: number | null | undefined): boolean {
    if (typeof currentAt !== 'number' || !Number.isFinite(currentAt)) return false;
    if (typeof previousAt !== 'number' || !Number.isFinite(previousAt)) return true;
    if (Math.abs(currentAt - previousAt) >= TIME_DIVIDER_GAP_MS) return true;
    return !isSameLocalDay(new Date(currentAt), new Date(previousAt));
}

export function formatChatTimestamp(timestamp: number, now: Date = new Date()): string {
    const target = new Date(timestamp);
    const timePart = `${pad2(target.getHours())}:${pad2(target.getMinutes())}`;
    if (isSameLocalDay(target, now)) return `今天 ${timePart}`;

    const yesterday = new Date(now);
    yesterday.setDate(now.getDate() - 1);
    if (isSameLocalDay(target, yesterday)) return `昨天 ${timePart}`;

    const monthDay = `${target.getMonth() + 1}月${target.getDate()}日`;
    if (target.getFullYear() === now.getFullYear()) return `${monthDay} ${timePart}`;
    return `${target.getFullYear()}年${monthDay} ${timePart}`;
}

export function parseQuotedMessage(raw: string): {quote: QuoteTarget | null; body: string} {
    const match = QUOTE_HEADER_PATTERN.exec(raw);
    if (!match) return {quote: null, body: raw};
    return {
        quote: {speaker: match[1], text: match[2]},
        body: match[3],
    };
}

// 只为没有模型标记的已完成回复选头像。看开场语气，避开引用、代码和长文中的例句。
export function inferReplyEmotion(answer: string, userBody: string): Emotion {
    const opening = answer.slice(0, 100).trimStart().split('\n', 1)[0];
    if (!opening || /^[>`#|]/.test(opening)) return 'calm';
    if (/晚安|好梦|我也?困了|🥱|😴/.test(opening)) return 'sleepy';
    if (/抱抱|辛苦[啦了]|心疼|别担心|别难过|我陪你|🫂/.test(opening)) return 'caring';
    if (/害羞|脸红|不好意思了|别夸|夸我|谢谢夸奖|🙈|😳/.test(opening)) return 'shy';
    if (/^(哼[，！。~～]|气死我了)|我可要生气了|😤/.test(opening)) return 'angry';
    if (/^呜呜|我好委屈|我有点委屈|🥺/.test(opening)) return 'hurt';
    if (/^(天哪|天呐|居然|没想到|真的假的)|😲|😮/.test(opening)) return 'surprised';
    if (/哈哈|太好[了啦]|好开心|真开心|恭喜|[😊😄🎉]/u.test(opening)) return 'happy';

    const question = userBody.trim();
    if (question.length <= 48) {
        if (/好累|难过|不开心|好难受|失眠|心情不好/.test(question)) return 'caring';
        if (/(你|小晚)(今天)?(真|好|太|很|这么)可爱|我(好|很|真)?喜欢你|夸夸你/.test(question)) return 'shy';
        if (/^晚安/.test(question)) return 'sleepy';
    }
    return /^(你好([呀啊哦，。！？,.!?~～\s]|$)|嗨|早安|hello\b|hi\b)/i.test(opening) ? 'happy' : 'calm';
}

export function normalizeQuoteSnippet(raw: string): string {
    const unwrapped = parseQuotedMessage(raw).body.replace(/\r\n/g, '\n').trim();
    const compact = unwrapped.replace(/\s*\n+\s*/g, ' ');
    const chars = [...compact];
    return chars.length > MAX_QUOTE_SNIPPET_CHARS
        ? chars.slice(0, MAX_QUOTE_SNIPPET_CHARS).join('') + '…'
        : compact;
}

export function composeQuotedMessage(body: string, quote: QuoteTarget | null): string {
    if (!quote) return body;
    const speaker = quote.speaker.replace(/[【】：\r\n]/g, '').trim() || '消息';
    const snippet = normalizeQuoteSnippet(quote.text).replace(/】/g, '﹞');
    if (!snippet) return body;
    return `【引用 ${speaker}：${snippet}】\n${body}`;
}
