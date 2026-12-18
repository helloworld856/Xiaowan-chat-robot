import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ref} from 'vue';
import {compileComponent, compileModule, mountComponent, nextTick} from './vue-harness.mjs';

const workspace = new URL('../src/components/ChatWorkspace.vue', import.meta.url);
const chatFormat = compileModule(readFileSync(new URL('../src/ts/chat_format.ts', import.meta.url), 'utf8'));
const markdown = compileModule(readFileSync(new URL('../src/ts/markdown.ts', import.meta.url), 'utf8'));
const stub = {__esModule: true, default: {render: () => null}};

function turn(i) {
    return {
        id: String(i), turnIndex: i, user: 'question', createdAt: i * 1000,
        answer: 'reply ' + i, parts: [{type: 'text', text: 'reply ' + i}],
    };
}

function mountHistory(t, overrides = {}, composer = stub) {
    const previousWindow = globalThis.window;
    globalThis.window = new EventTarget();
    const rendered = [];
    const state = {
        turns: ref(Array.from({length: 100}, (_, i) => turn(i + 1))),
        currentConversationId: ref(1), conversations: ref([]), draft: ref(''),
        busy: ref(false), isTyping: ref(false), loadingConversation: ref(false),
        hasMoreTurns: ref(true), loadingOlderTurns: ref(false), reset() {}, ...overrides,
    };
    let options;
    const messagePart = compileComponent(new URL('./ChatMessagePart.vue', workspace), {
        './MusicCard.vue': stub,
        '../ts/music.ts': {parseMusicToolPayload: () => null},
        '../ts/markdown.ts': {renderMarkdown: source => {
            rendered.push(source);
            return markdown.renderMarkdown(source);
        }},
    });
    const app = mountComponent(workspace, {
        imports: {
            './ChatComposer.vue': composer, './ChatMessagePart.vue': messagePart,
            '../composables/useChat.ts': {useChat: opts => { options = opts; return state; }},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => ({
                getMusicState: () => ({queue_size: 2, current_track_id: '0123456789abcdef'}),
            })},
            '../ts/chat_format.ts': chatFormat,
        },
        props: {ready: true, shortcut: 'enter', profile: null, persona: null, clearingHistory: false, showAlert() {}},
    });
    t.after(() => {
        app.unmount();
        if (previousWindow === undefined) delete globalThis.window;
        else globalThis.window = previousWindow;
    });
    return {app, state, rendered, options};
}

test('an empty chat greets the current nickname, follows local time and leaves no message', async t => {
    t.mock.timers.enable({apis: ['Date', 'setInterval'], now: new Date(2026, 5, 1, 8, 59).getTime()});
    t.mock.method(Math, 'random', () => 0.2);
    const {app, state} = mountHistory(t, {turns: ref([]), currentConversationId: ref(null)});
    assert.equal(app.element('chat-empty-title').text, '早上好');
    app.update({profile: {nickname: '小鱼'}, persona: {BOT_NAME: '晚晚', BOT_AVATAR: '/avatars/xiaowan.png'}});
    await nextTick();
    assert.equal(app.element('chat-empty-title').text, '早上好，小鱼');
    const welcome = app.element('chat-empty-state');
    assert.equal(welcome.text, '早上好，小鱼');
    assert.equal(welcome.children[0].children[0].props.src, '/avatars/xiaowan.png');
    assert.ok(!welcome.children.some(child => child.tag === 'p'));
    t.mock.timers.tick(60_000);
    await nextTick();
    assert.equal(app.element('chat-empty-title').text, '上午好，小鱼');
    assert.deepEqual(state.turns.value, []);
    state.turns.value = [turn(1)];
    await nextTick();
    assert.throws(() => app.element('chat-empty-title'), /missing element/);
    for (const [hour, text] of [[12, '中午好'], [14, '下午好'], [17, '傍晚好'], [18, '晚上好'], [23, '夜深了'], [3, '夜深了']]) {
        t.mock.timers.setTime(new Date(2026, 5, 2, hour).getTime());
        state.turns.value = [];
        await nextTick();
        assert.equal(app.element('chat-empty-title').text, text + '，小鱼');
        state.turns.value = [turn(1)];
        await nextTick();
    }
});

test('new chats cycle through greetings without changing the text while typing', async t => {
    t.mock.timers.enable({apis: ['Date', 'setInterval'], now: new Date(2026, 5, 6, 10).getTime()});
    const {app, state} = mountHistory(t, {
        turns: ref([]), currentConversationId: ref(null), startNewConversation: () => true,
    });
    app.update({profile: {nickname: '小鱼'}});
    await nextTick();
    const title = () => app.element('chat-empty-title').text;
    const initial = title();
    state.draft.value = '聊点什么';
    t.mock.timers.tick(60_000);
    await nextTick();
    assert.equal(title(), initial);
    const seen = new Set([initial]);
    for (let i = 0; i < 3; i++) {
        await app.act('new-conversation-btn');
        await nextTick();
        assert.ok(!seen.has(title()));
        seen.add(title());
    }
    assert.ok([...seen].every(text => text.includes('小鱼')));
    assert.ok([...seen].some(text => text.includes('周末')));
    assert.deepEqual(state.turns.value, []);
});

test('assistant replies render the persona avatar and name', async t => {
    const {app} = mountHistory(t, {turns: ref([turn(1)])});
    const persona = {BOT_NAME: '小晚', BOT_AVATAR: '/avatars/xiaowan.png'};
    app.update({persona});
    await nextTick();
    const avatar = app.element('chat-reply-1').parent.parent.children[0];
    assert.equal(avatar.props.title, '小晚');
    assert.equal(avatar.children[0].props.src, persona.BOT_AVATAR);
});

test('the waiting bubble keeps one hint per request and varies it on the next request', async t => {
    const {app, state} = mountHistory(t, {turns: ref([])});
    state.isTyping.value = true;
    await nextTick();
    const hint = app.element('chat-typing').text.trim();
    assert.ok(hint, 'the waiting bubble needs a visible text hint');
    assert.equal(app.element('chat-typing').props.role, 'status');
    state.draft.value = '下一条消息';
    await nextTick();
    assert.equal(app.element('chat-typing').text.trim(), hint);
    state.isTyping.value = false;
    await nextTick();
    assert.ok(!app.element('chatBox').text.includes(hint));
    state.isTyping.value = true;
    await nextTick();
    assert.notEqual(app.element('chat-typing').text.trim(), hint);
});

test('only a completed tool awaiting a follow-up shows a progress label', async t => {
    const tool = {type: 'tool', id: 'time', name: 'get_current_time', args: {}, status: 'running', output: ''};
    const {app, state} = mountHistory(t, {
        turns: ref([{...turn(1), answer: '', parts: [tool]}]),
        cancellable: ref(true),
    });
    const reply = app.element('chat-reply-1');
    assert.doesNotMatch(reply.text, /整理/);
    state.turns.value[0].parts[0].status = 'ok';
    await nextTick();
    assert.match(reply.text, /整理/);
    state.turns.value[0].parts.push({type: 'text', text: '下午三点'});
    await nextTick();
    assert.doesNotMatch(reply.text, /整理/);
});

test('failed turns reopen their alert from message actions without adding a notice to chat history', async t => {
    const detail = 'AI 处理失败，请稍后重试';
    const opened = [];
    const {app} = mountHistory(t, {
        turns: ref([
            {...turn(1), user: '【引用 小晚：晚安】\n明天见', answer: '', parts: [], streamError: detail},
            {...turn(2), streamError: '聊天连接已中断'},
            {...turn(3), answer: '', parts: [], failure: {retryable: true, message: '当前聊天较忙'}},
            turn(4),
        ]),
        showFailure: entry => opened.push(entry.id),
    });
    assert.throws(() => app.element('chat-reply-1'), /missing element/);
    assert.doesNotMatch(app.element('chatBox').text, /AI 处理失败|没能收到回复|中断|当前聊天较忙|重新发送|重新编辑/);
    assert.match(app.element('chat-reply-2-part-0').props.innerHTML, /reply 2/);
    assert.deepEqual(opened, []);
    for (const id of [1, 2, 3]) await app.act('chat-user-' + id + '-failure');
    assert.deepEqual(opened, ['1', '2', '3']);
    assert.throws(() => app.element('chat-user-4-failure'), /missing element/);
});

test('typing skips settled Markdown and a streamed edit renders only the changed part', async t => {
    const {app, state, rendered} = mountHistory(t);
    assert.equal(rendered.length, 100);
    rendered.length = 0;
    state.draft.value = 'q';
    await nextTick();
    assert.equal(rendered.length, 0);
    state.turns.value.at(-1).parts[0].text += '**more**';
    await nextTick();
    assert.deepEqual(rendered, ['reply 100**more**']);
    assert.match(app.element('chat-reply-100-part-0').props.innerHTML, /<strong>more<\/strong>/);
});

test('scrolling up prepends older turns without moving the current message on screen', async t => {
    const {app, state, rendered} = mountHistory(t, {
        async loadOlderTurns() {
            state.turns.value.unshift(turn(0));
            state.hasMoreTurns.value = false;
            return true;
        },
    });
    const box = app.element('chatBox');
    const anchor = {get offsetTop() { return state.turns.value.length === 100 ? 50 : 230; }};
    Object.assign(box, {
        scrollTop: 300, clientHeight: 600, scrollHeight: 12000,
        querySelector: () => anchor, contains: item => item === anchor,
        scrollTo({top}) { this.scrollTop = top; },
    });
    box.props.onScrollPassive();
    box.scrollTop = 20;
    await box.props.onScrollPassive();
    await new Promise(setImmediate);
    assert.equal(state.turns.value[0].turnIndex, 0);
    assert.equal(box.scrollTop, 200);
    assert.equal(rendered.length, 101);
});

test('workspace exposes the current playback queue to chat when sending', t => {
    const {options} = mountHistory(t);
    assert.deepEqual(options.getMusicState(), {queue_size: 2, current_track_id: '0123456789abcdef'});
});

test('switching chats drops uncommitted IME input and shows the destination draft', async t => {
    const original = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class { observe() {} disconnect() {} };
    t.after(() => {
        if (original === undefined) delete globalThis.ResizeObserver;
        else globalThis.ResizeObserver = original;
    });
    const composer = compileComponent(new URL('./ChatComposer.vue', workspace), {
        '../ts/preferences.ts': compileModule(readFileSync(new URL('../src/ts/preferences.ts', import.meta.url), 'utf8')),
    });
    const {app, state} = mountHistory(t, {turns: ref([]), draft: ref('会话一')}, composer);
    app.act('userInput', 'compositionstart');
    app.input('userInput', '会话一nihao');
    assert.equal(state.draft.value, '会话一');
    state.currentConversationId.value = 2;
    state.draft.value = '会话二';
    await nextTick();
    assert.equal(app.element('userInput').value, '会话二');
    state.currentConversationId.value = null;
    await nextTick();
    state.busy.value = true;
    const input = app.element('userInput');
    state.currentConversationId.value = 3;
    await nextTick();
    assert.equal(app.element('userInput'), input, 'receiving a new conversation ID must keep input focus');
});
