import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {compileModule, mountComponent} from './vue-harness.mjs';

const chatFormat = compileModule(fs.readFileSync(new URL('../src/ts/chat_format.ts', import.meta.url), 'utf8'));
const prefs = compileModule(fs.readFileSync(new URL('../src/ts/preferences.ts', import.meta.url), 'utf8'));
const sse = compileModule(fs.readFileSync(new URL('../src/ts/sse.ts', import.meta.url), 'utf8'));
const markdown = compileModule(fs.readFileSync(new URL('../src/ts/markdown.ts', import.meta.url), 'utf8'));
const flushAsync = () => new Promise(setImmediate);

test('time divider helper separates first turn, 5+ minute gaps, and day boundaries while ignoring legacy nulls', () => {
    const base = new Date(2026, 10, 26, 14, 20, 0).getTime();
    assert.equal(chatFormat.shouldShowTimeDivider(null, null), false);
    assert.equal(chatFormat.shouldShowTimeDivider(undefined, base), false);
    assert.equal(chatFormat.shouldShowTimeDivider(base, null), true);
    assert.equal(chatFormat.shouldShowTimeDivider(base + 4 * 60 * 1000, base), false);
    assert.equal(chatFormat.shouldShowTimeDivider(base + 5 * 60 * 1000, base), true);

    const beforeMidnight = new Date(2026, 10, 25, 23, 59, 0).getTime();
    const afterMidnight = new Date(2026, 10, 26, 0, 1, 0).getTime();
    assert.equal(chatFormat.shouldShowTimeDivider(afterMidnight, beforeMidnight), true);

    const now = new Date(2026, 10, 26, 18, 0, 0);
    assert.equal(chatFormat.formatChatTimestamp(base, now), '今天 14:20');
    assert.equal(chatFormat.formatChatTimestamp(beforeMidnight, now), '昨天 23:59');
    assert.equal(chatFormat.formatChatTimestamp(new Date(2026, 9, 5, 9, 5).getTime(), now), '10月5日 09:05');
    assert.equal(chatFormat.formatChatTimestamp(new Date(2025, 11, 31, 8, 30).getTime(), now), '2025年12月31日 08:30');
});

test('quote helpers compose, unwrap nested quotes, and parse cleanly', () => {
    const composed = chatFormat.composeQuotedMessage('明天要带伞吗？', {
        speaker: '小晚',
        text: '杭州今天有小雨\n记得穿暖和一点',
    });
    assert.equal(composed, '【引用 小晚：杭州今天有小雨 记得穿暖和一点】\n明天要带伞吗？');
    const parsed = chatFormat.parseQuotedMessage(composed);
    assert.deepEqual(parsed, {
        quote: {speaker: '小晚', text: '杭州今天有小雨 记得穿暖和一点'},
        body: '明天要带伞吗？',
    });
    const nested = chatFormat.composeQuotedMessage('我也觉得', {speaker: '你', text: composed});
    assert.equal(nested, '【引用 你：明天要带伞吗？】\n我也觉得');
});

test('untagged replies reflect the speaker’s reaction, falling back to calm for ambiguous text', () => {
    for (const [answer, user, expected] of [
        ['哼，又被你骗到了！', '逗你玩呢', 'angry'],
        ['呜呜，我好委屈。', '这首又跳过啦', 'hurt'],
        ['天哪，真的？', '我拿到第一名了', 'surprised'],
        ['晚安，明天见。', '我喜欢你', 'sleepy'],
        ['恭喜你！', '拿到证了', 'happy'],
        ['嗯，我在听。', '我今天不开心', 'caring'],
        ['你好像很累。', '我好累', 'caring'],
        ['嗯？', '小晚，你真可爱', 'shy'],
        ['唔……你突然这样夸我，我都不知道怎么接了。', '小晚，你今天真可爱。', 'shy'],
        ['嗯。', '我不喜欢你', 'calm'],
        ['> 恭喜你！\n这段话可以改写。', '润色一下', 'calm'],
        ['```js\nconsole.log("晚安")\n```', '写一段代码', 'calm'],
        ['4', '2+2', 'calm'],
    ]) {
        assert.equal(chatFormat.inferReplyEmotion(answer, user), expected, answer);
    }
});

test('SSE parser handles cross-chunk splitting, CRLF, comments, and multi-line data', async () => {
    const frames = [];
    const encoder = new TextEncoder();
    const chunks = [
        ': heartbeat\r\nevent: start\r\nda',
        'ta: {"turn_id":"t_1"}\r',
        '\n\r\nevent: token\ndata: 第一行\ndata: 第二行\n\n',
        'data: 默认事件\n\n',
    ];
    const stream = new ReadableStream({
        start(controller) {
            for (const piece of chunks) controller.enqueue(encoder.encode(piece));
            controller.close();
        },
    });
    await sse.readSSEStream(stream, frame => frames.push(frame));
    assert.deepEqual(frames, [
        {event: 'start', data: '{"turn_id":"t_1"}'},
        {event: 'token', data: '第一行\n第二行'},
        {event: 'message', data: '默认事件'},
    ]);
});

test('markdown renderer escapes raw HTML, blocks unsafe schemes, highlights code, and obeys CSP without inline styles', () => {
    const html = markdown.renderMarkdown([
        '<script>alert(1)</script>',
        '[安全链接](https://example.com) 与 [危险链接](javascript:alert(1)) 与 [Data链接](data:text/html;base64,PHNjcmlwdD4=)',
        '',
        '| 左对齐 | 居中 | 右对齐 |',
        '| :--- | :---: | ---: |',
        '| A | B | C |',
        '',
        '![外部架构图](https://example.com/arch.png)',
        '![本地头像](/avatars/xiaowan.png)',
        '',
        '```python',
        'def greet(name: str) -> str:',
        '    return f"hi {name}"',
        '```',
    ].join('\n'));

    assert.ok(html.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
    assert.ok(!html.includes('<script>'));
    assert.ok(html.includes('href="https://example.com"'));
    assert.ok(html.includes('target="_blank"'));
    assert.ok(html.includes('rel="noopener noreferrer"'));
    assert.ok(!html.includes('href="javascript:'));
    assert.ok(!html.includes('href="data:'));
    assert.ok(html.includes('class="md-align-center"'));
    assert.ok(!/\sstyle="/i.test(html), 'rendered HTML must not contain inline style attributes');
    assert.ok(!html.includes('<img src="https://example.com/arch.png"'), 'external images must not violate img-src self');
    assert.ok(html.includes('class="md-image-link"'));
    assert.ok(html.includes('<img src="/avatars/xiaowan.png" alt="本地头像">'));
    assert.ok(html.includes('language-python'));
    assert.ok(html.includes('data-copy-code="true"'));
});

test('reduceStreamParts merges consecutive tokens and interleaves tool calls cleanly', () => {
    const useChatModule = compileModule(fs.readFileSync(new URL('../src/composables/useChat.ts', import.meta.url), 'utf8'), {
        '../ts/api.ts': {getRequestGeneration: () => 0},
        '../ts/global_config.ts': {inputLimits: {max_message_chars: 8000}},
    });
    const {reduceStreamParts, extractAnswerFromParts} = useChatModule;

    let parts = [];
    parts = reduceStreamParts(parts, {event: 'token', data: {text: '你好，'}});
    parts = reduceStreamParts(parts, {event: 'token', data: {text: '正在查时间。'}});
    parts = reduceStreamParts(parts, {event: 'tool_start', data: {id: 'c1', name: 'get_current_time', args: {}}});
    parts = reduceStreamParts(parts, {event: 'tool_end', data: {id: 'c1', name: 'get_current_time', status: 'ok', output: '12:00'}});
    parts = reduceStreamParts(parts, {event: 'token', data: {text: '现在是中午 12 点。'}});

    assert.deepEqual(parts, [
        {type: 'text', text: '你好，正在查时间。'},
        {type: 'tool', id: 'c1', name: 'get_current_time', args: {}, status: 'ok', output: '12:00'},
        {type: 'text', text: '现在是中午 12 点。'},
    ]);
    assert.equal(extractAnswerFromParts(parts), '你好，正在查时间。现在是中午 12 点。');
});

test('useChat cancels in-flight streams back to draft/quote and completes normal streamed sends', async () => {
    const canceledIds = [];
    let streamHandler;

    class AuthRequiredError extends Error {}
    class CancelledRequestError extends Error {}
    class UserCancelledChatError extends Error {}
    class ChatNotStartedError extends Error {
        constructor(message, retryable = true) { super(message); this.retryable = retryable; }
    }

    const useChatModule = compileModule(fs.readFileSync(new URL('../src/composables/useChat.ts', import.meta.url), 'utf8'), {
        '../ts/api.ts': {
            AuthRequiredError,
            CancelledRequestError,
            UserCancelledChatError,
            ChatNotStartedError,
            getRequestGeneration: () => 0,
            chatStreamAPI: (text, convId, options) => streamHandler(text, convId, options),
            cancelChatAPI: async turnId => { canceledIds.push(turnId); return {ok: true, cancelled: true}; },
            listConversationsAPI: async () => ({conversations: []}),
            getConversationAPI: async () => ({conversation: null, turns: []}),
            renameConversationAPI: async () => ({conversation: null}),
            deleteConversationAPI: async () => ({ok: true}),
        },
        '../ts/global_config.ts': {inputLimits: {max_message_chars: 8000}},
    });

    const alerts = [];
    const state = useChatModule.useChat({
        canSend: () => true,
        showAlert: msg => alerts.push(msg),
        onBusyChange() {},
        scrollAfterRender() {},
    });

    // 1. Quote + cancel restores quote and draft without leaving a turn
    let capturedOptions;
    streamHandler = (_text, _cid, options) => new Promise(() => { capturedOptions = options; });
    state.setQuote('小晚', '今天18°C');
    state.draft.value = '明天呢？';
    const pendingSend = state.sendMessage();
    await flushAsync();
    assert.equal(state.cancellable.value, true);
    assert.equal(state.turns.value.length, 1);
    assert.ok(capturedOptions.turnId);

    state.cancelSend();
    await pendingSend;
    assert.equal(state.turns.value.length, 0);
    assert.equal(state.cancellable.value, false);
    assert.equal(state.busy.value, false);
    assert.equal(state.draft.value, '明天呢？');
    assert.deepEqual(state.quote.value, {speaker: '小晚', text: '今天18°C'});
    assert.deepEqual(canceledIds, [capturedOptions.turnId]);

    // 2. Normal streamed send succeeds and updates conversation + turn
    streamHandler = async (text, _cid, options) => {
        options.onEvent({event: 'start', data: {conversation_id: null, turn_id: options.turnId}});
        options.onEvent({event: 'token', data: {text: '明天晴，20°C。'}});
        options.onEvent({
            event: 'done',
            data: {
                saved: true,
                conversation: {id: 7, title: '明天呢？', created_at: 1764150000000, updated_at: 1764150000000},
                turn: {
                    turn_index: 0,
                    user: text,
                    answer: '明天晴，20°C。',
                    parts: [{type: 'text', text: '明天晴，20°C。'}],
                    created_at: 1764150000000,
                },
            },
        });
    };
    await state.sendMessage();
    assert.equal(state.currentConversationId.value, 7);
    assert.equal(state.turns.value.length, 1);
    assert.equal(state.turns.value[0].turnIndex, 0);
    assert.equal(state.turns.value[0].answer, '明天晴，20°C。');
    assert.equal(state.turns.value[0].createdAt, 1764150000000);
    assert.deepEqual(alerts, []);
});

test('ChatComposer switches between send and stop, and displays/clears quote bar', async () => {
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class { observe() {} disconnect() {} };
    let app;
    try {
        let cancelled = 0;
        let quoteCleared = 0;
        app = mountComponent(new URL('../src/components/ChatComposer.vue', import.meta.url), {
            imports: {'../ts/preferences.ts': prefs},
            props: {
                locked: true,
                cancellable: true,
                shortcut: 'enter',
                quote: {speaker: '小晚', text: '杭州晴 18°C'},
                modelValue: '',
                'onUpdate:modelValue'() {},
                onCancel: () => { cancelled++; },
                onClearQuote: () => { quoteCleared++; },
            },
        });
        assert.ok(app.element('chat-quote-bar').text.includes('引用 小晚：'));
        const submit = app.element('chat-submit-btn');
        assert.equal(submit.text.trim(), '停止');
        assert.equal(submit.props.disabled, false);
        app.act('chat-submit-btn');
        assert.equal(cancelled, 1);
        app.act('chat-quote-clear');
        assert.equal(quoteCleared, 1);
    } finally {
        app?.unmount();
        if (originalResizeObserver === undefined) delete globalThis.ResizeObserver;
        else globalThis.ResizeObserver = originalResizeObserver;
    }
});
