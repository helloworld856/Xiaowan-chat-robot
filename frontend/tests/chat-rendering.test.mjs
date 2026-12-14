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
