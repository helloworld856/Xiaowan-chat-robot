import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {compileModule, mountComponent, nextTick} from './vue-harness.mjs';

const chatFormat = compileModule(fs.readFileSync(new URL('../src/ts/chat_format.ts', import.meta.url), 'utf8'));
const markdown = compileModule(fs.readFileSync(new URL('../src/ts/markdown.ts', import.meta.url), 'utf8'));
const musicModule = compileModule(fs.readFileSync(new URL('../src/ts/music.ts', import.meta.url), 'utf8'));
const useChatSource = fs.readFileSync(new URL('../src/composables/useChat.ts', import.meta.url), 'utf8');
const flushAsync = () => new Promise(setImmediate);

class AuthRequiredError extends Error {}
class CancelledRequestError extends Error {}
class UserCancelledChatError extends Error {}
class ChatNotStartedError extends Error {
    constructor(message, retryable = true, status = undefined) {
        super(message);
        this.retryable = retryable;
        this.status = status;
    }
}

function createChatHarness({
    chatStreamAPI = async () => {},
    cancelChatAPI = async () => ({ok: true, cancelled: true}),
    listConversationsAPI = async () => ({conversations: []}),
    getConversationAPI = async id => ({
        conversation: {id, title: `会话 ${id}`, created_at: 1000, updated_at: 2000},
        turns: [],
    }),
    renameConversationAPI = async (id, title) => ({
        conversation: {id, title, created_at: 1000, updated_at: 2000},
    }),
    deleteConversationAPI = async () => ({ok: true}),
    confirmAction = async () => '',
    maxMessageChars = 8000,
} = {}) {
    let generation = 0;
    const alerts = [];
    const locks = [];
    const mod = compileModule(useChatSource, {
        '../ts/api.ts': {
            AuthRequiredError,
            CancelledRequestError,
            UserCancelledChatError,
            ChatNotStartedError,
            getRequestGeneration: () => generation,
            chatStreamAPI,
            cancelChatAPI,
            listConversationsAPI,
            getConversationAPI,
            renameConversationAPI,
            deleteConversationAPI,
        },
        '../ts/global_config.ts': {inputLimits: {max_message_chars: maxMessageChars}},
    });

    const state = mod.useChat({
        canSend: () => true,
        showAlert: msg => alerts.push(msg),
        confirmAction,
        onBusyChange: val => locks.push(val),
        scrollAfterRender() {},
    });
    return {
        ...state,
        mod,
        alerts,
        locks,
        nextAccount() {
            generation++;
            state.reset();
        },
    };
}

test('streaming events interleave text and tool parts, clear typing on first part, and promote new conversation', async () => {
    let streamControls;
    const app = createChatHarness({
        chatStreamAPI: (_text, convId, options) => new Promise(resolve => {
            assert.equal(convId, null);
            streamControls = {options, resolve};
        }),
    });

    app.draft.value = '查杭州天气并给建议';
    const pending = app.sendMessage();
    await flushAsync();
    assert.equal(app.busy.value, true);
    assert.equal(app.isTyping.value, true);
    assert.equal(app.turns.value.length, 1);

    streamControls.options.onEvent({event: 'start', data: {conversation_id: null, turn_id: streamControls.options.turnId}});
    assert.equal(app.isTyping.value, true);

    streamControls.options.onEvent({event: 'token', data: {text: '正在查询天气…\n'}});
    assert.equal(app.isTyping.value, false);
    assert.deepEqual(app.turns.value[0].parts, [{type: 'text', text: '正在查询天气…\n'}]);

    streamControls.options.onEvent({
        event: 'tool_start',
        data: {id: 'call_1', name: 'get_weather', args: {city: '杭州'}},
    });
    assert.equal(app.turns.value[0].parts[1].status, 'running');

    streamControls.options.onEvent({
        event: 'tool_end',
        data: {id: 'call_1', name: 'get_weather', status: 'ok', output: '晴 22°C'},
    });
    assert.equal(app.turns.value[0].parts[1].status, 'ok');
    assert.equal(app.turns.value[0].parts[1].output, '晴 22°C');

    streamControls.options.onEvent({event: 'token', data: {text: '建议穿薄外套。'}});
    assert.equal(app.turns.value[0].answer, '正在查询天气…\n建议穿薄外套。');

    const authoritativeParts = [
        {type: 'text', text: '正在查询天气…\n'},
        {type: 'tool', id: 'call_1', name: 'get_weather', args: {city: '杭州'}, status: 'ok', output: '晴 22°C'},
        {type: 'text', text: '建议穿薄外套。'},
    ];
    streamControls.options.onEvent({
        event: 'done',
        data: {
            saved: true,
            conversation: {id: 42, title: '查杭州天气并给建议', created_at: 1000, updated_at: 2000},
            turn: {
                turn_index: 0,
                user: '查杭州天气并给建议',
                answer: '正在查询天气…\n建议穿薄外套。',
                parts: authoritativeParts,
                created_at: 2000,
            },
        },
    });
    streamControls.resolve();
    await pending;

    assert.equal(app.busy.value, false);
    assert.equal(app.currentConversationId.value, 42);
    assert.equal(app.conversations.value[0].id, 42);
    assert.equal(app.turns.value[0].turnIndex, 0);
    assert.deepEqual(app.turns.value[0].parts, authoritativeParts);
    assert.deepEqual(app.alerts, []);
});

test('the chat limit counts Unicode characters and preserves an oversized draft', async () => {
    const sent = [];
    const app = createChatHarness({
        maxMessageChars: 3,
        async chatStreamAPI(text, _cid, options) {
            sent.push(text);
            options.onEvent({
                event: 'done',
                data: {
                    saved: true,
                    conversation: {id: 1, title: text, created_at: 1, updated_at: 1},
                    turn: {turn_index: 0, user: text, answer: 'ok', parts: [{type: 'text', text: 'ok'}], created_at: 1},
                },
            });
        },
    });
    const valid = '🙂🙂🙂';
    app.draft.value = valid + '好';
    await app.sendMessage();
    assert.deepEqual(sent, []);
    assert.equal(app.draft.value, valid + '好');
    assert.match(app.alerts[0], /3/);

    app.draft.value = valid;
    await app.sendMessage();
    assert.deepEqual(sent, [valid]);
});

test('retryable ChatNotStartedError resends on activateFailure, while permanent rejection never resends', async () => {
    const sent = [];
    const missingKeyMsg = '请先在设置中配置个人模型和 API Key';
    const app = createChatHarness({
        async chatStreamAPI(text, _cid, options) {
            sent.push(text);
            if (sent.length === 1) throw new ChatNotStartedError(missingKeyMsg, true);
            if (sent.length === 2) {
                options.onEvent({
                    event: 'done',
                    data: {
                        saved: true,
                        conversation: {id: 9, title: text, created_at: 10, updated_at: 10},
                        turn: {
                            turn_index: 0,
                            user: text,
                            answer: '配置成功回复',
                            parts: [{type: 'text', text: '配置成功回复'}],
                            created_at: 10,
                        },
                    },
                });
                return;
            }
            throw new ChatNotStartedError('会话不存在或已删除', false);
        },
    });

    app.draft.value = '首条消息';
    await app.sendMessage();
    const firstTurn = app.turns.value[0];
    assert.equal(firstTurn.failure.retryable, true);
    assert.deepEqual(app.alerts, [missingKeyMsg]);

    app.draft.value = '保留的新草稿';
    await app.activateFailure(firstTurn);
    assert.equal(firstTurn.failure, undefined);
    assert.equal(firstTurn.answer, '配置成功回复');
    assert.equal(app.draft.value, '保留的新草稿');
    assert.deepEqual(sent, ['首条消息', '首条消息']);

    // 不可重试错误点击仅提示原因，不重新请求
    await app.sendMessage();
    const permanentTurn = app.turns.value[1];
    assert.equal(permanentTurn.failure.retryable, false);
    await app.activateFailure(permanentTurn);
    assert.equal(sent.length, 3);
    assert.equal(app.alerts.at(-1), '会话不存在或已删除');
});

test('stream error event marks running tools failed, and unsaved done alerts user', async () => {
    let round = 0;
    const app = createChatHarness({
        async chatStreamAPI(text, _cid, options) {
            round++;
            if (round === 1) {
                options.onEvent({event: 'tool_start', data: {id: 't1', name: 'get_weather', args: {city: '北京'}}});
                options.onEvent({event: 'error', data: {message: '上游模型连接中断'}});
                return;
            }
            options.onEvent({
                event: 'done',
                data: {
                    saved: false,
                    conversation: null,
                    turn: {turn_index: 0, user: text, answer: '临时回复', parts: [{type: 'text', text: '临时回复'}], created_at: 5},
                },
            });
        },
    });

    app.draft.value = '第一问';
    await app.sendMessage();
    assert.equal(app.turns.value[0].streamError, '上游模型连接中断');
    assert.equal(app.turns.value[0].parts[0].status, 'error');
    assert.equal(app.alerts[0], '上游模型连接中断');

    app.draft.value = '第二问';
    await app.sendMessage();
    assert.equal(app.turns.value[1].answer, '临时回复');
    assert.match(app.alerts[1], /未保存/);
});

test('conversation list supports loading, switching, renaming, deleting current conversation, and clearing', async () => {
    const deletedIds = [];
    const app = createChatHarness({
        async listConversationsAPI() {
            return {
                conversations: [
                    {id: 1, title: '旧会话', created_at: 100, updated_at: 100},
                    {id: 2, title: '较新会话', created_at: 200, updated_at: 300},
                ],
            };
        },
        async getConversationAPI(id) {
            return {
                conversation: {id, title: id === 2 ? '较新会话' : '旧会话', created_at: 200, updated_at: 300},
                turns: [{
                    turn_index: 0,
                    user: '历史问题',
                    answer: '历史回答',
                    parts: [{type: 'text', text: '历史回答'}],
                    created_at: 250,
                }],
            };
        },
        async renameConversationAPI(id, title) {
            return {conversation: {id, title, created_at: 200, updated_at: 300}};
        },
        async deleteConversationAPI(id) {
            deletedIds.push(id);
            return {ok: true};
        },
    });

    await app.loadConversations();
    assert.deepEqual(app.conversations.value.map(c => c.id), [2, 1]);
    assert.equal(app.currentConversationId.value, null);

    await app.selectConversation(2);
    assert.equal(app.currentConversationId.value, 2);
    assert.equal(app.turns.value.length, 1);
    assert.equal(app.turns.value[0].answer, '历史回答');

    assert.equal(await app.renameConversation(2, '   '), false);
    assert.equal(await app.renameConversation(2, '重命名后的会话'), true);
    assert.equal(app.conversations.value.find(c => c.id === 2).title, '重命名后的会话');

    assert.equal(await app.deleteConversation(2), true);
    assert.deepEqual(deletedIds, [2]);
    assert.equal(app.currentConversationId.value, null);
    assert.equal(app.turns.value.length, 0);

    app.draft.value = '保留草稿';
    app.clearHistory();
    assert.equal(app.conversations.value.length, 0);
    assert.equal(app.draft.value, '保留草稿');

    app.nextAccount();
    assert.equal(app.draft.value, '');
});

test('mid-stream disconnect preserves streamed parts while 404 stale conversation self-heals to new chat', async () => {
    let call = 0;
    const app = createChatHarness({
        async listConversationsAPI() {
            return {conversations: [{id: 88, title: '已被另一标签页删除', created_at: 1, updated_at: 2}]};
        },
        async getConversationAPI(id) {
            return {conversation: {id, title: '已被另一标签页删除', created_at: 1, updated_at: 2}, turns: []};
        },
        async chatStreamAPI(_text, _cid, options) {
            call++;
            if (call === 1) {
                throw new ChatNotStartedError('会话不存在或已删除', false, 404);
            }
            options.onEvent({event: 'token', data: {text: '已生成的一半代码'}});
            options.onEvent({event: 'tool_start', data: {id: 'c1', name: 'get_weather', args: {city: '上海'}}});
            throw new Error('聊天连接已中断，请稍后重试');
        },
    });

    await app.loadConversations();
    await app.selectConversation(88);
    assert.equal(app.currentConversationId.value, 88);

    // 1. 发送时发现会话已在其他窗口被删（404）：自动移除失效会话、切回新对话并保留原输入
    app.draft.value = '继续分析';
    await app.sendMessage();
    assert.equal(app.currentConversationId.value, null);
    assert.deepEqual(app.conversations.value, []);
    assert.equal(app.draft.value, '继续分析');

    // 2. 在新对话流式输出中途断网：保留已上屏的文本与工具卡片，并标记错误而非清空
    await app.sendMessage();
    assert.equal(app.turns.value.length, 1);
    assert.equal(app.turns.value[0].answer, '已生成的一半代码');
    assert.equal(app.turns.value[0].parts[1].status, 'error');
    assert.equal(app.turns.value[0].streamError, '聊天连接已中断，请稍后重试');
    assert.equal(app.draft.value, '');
});

test('inline conversation rename ignores Enter during IME composition and submits on committed Enter', async t => {
    const {ref} = await import('vue');
    const renamed = [];
    const globals = {
        window: new EventTarget(),
        document: {body: {}, activeElement: null, getElementById: () => null},
        ResizeObserver: class { observe() {} disconnect() {} },
        matchMedia: () => ({matches: false, addEventListener() {}, removeEventListener() {}}),
    };
    const originals = new Map();
    for (const [name, value] of Object.entries(globals)) {
        originals.set(name, Object.getOwnPropertyDescriptor(globalThis, name));
        Object.defineProperty(globalThis, name, {configurable: true, value});
    }
    let app;
    t.after(() => {
        app?.unmount();
        for (const [name, original] of originals) {
            if (original) Object.defineProperty(globalThis, name, original);
            else delete globalThis[name];
        }
    });

    app = mountComponent(new URL('../src/components/ChatWorkspace.vue', import.meta.url), {
        imports: {
            './ChatComposer.vue': {__esModule: true, default: {render: () => null}},
            './MusicCard.vue': {__esModule: true, default: {render: () => null}},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => ({applyMusicAction() {}})},
            '../ts/music.ts': musicModule,
            '../composables/useChat.ts': {
                useChat: () => ({
                    conversations: ref([{id: 5, title: '旧标题', created_at: 1, updated_at: 1}]),
                    currentConversationId: ref(5),
                    loadingConversation: ref(false),
                    deletingConversation: ref(false),
                    turns: ref([]),
                    draft: ref(''),
                    quote: ref(null),
                    busy: ref(false),
                    cancellable: ref(false),
                    isTyping: ref(false),
                    loadConversations: async () => {},
                    startNewConversation: () => true,
                    selectConversation: async () => true,
                    renameConversation: async (id, title) => { renamed.push([id, title]); return true; },
                    deleteConversation: async () => true,
                    sendMessage: async () => {},
                    cancelSend() {},
                    activateFailure: async () => {},
                    clearHistory() {},
                    reset() {},
                }),
            },
            '../ts/chat_format.ts': chatFormat,
            '../ts/markdown.ts': markdown,
        },
        props: {ready: true, shortcut: 'enter', profile: null, persona: null, clearingHistory: false, showAlert() {}},
    });

    app.act('conv-rename-btn-5');
    await nextTick();
    app.input('conv-rename-input-5', '中文标题');
    // 输入法候选确认回车（isComposing 或 keyCode 229）不应提前提交
    app.act('conv-rename-input-5', 'keydown', {key: 'Enter', isComposing: true});
    app.act('conv-rename-input-5', 'keydown', {key: 'Enter', isComposing: false, keyCode: 229});
    await nextTick();
    assert.deepEqual(renamed, []);

    // 正常回车提交重命名
    app.act('conv-rename-input-5', 'keydown', {key: 'Enter', isComposing: false, keyCode: 13});
    await flushAsync();
    assert.deepEqual(renamed, [[5, '中文标题']]);
});

test('Escape in a modal leaves the conversation sidebar open', async t => {
    const {ref} = await import('vue');
    const globals = {
        window: new EventTarget(),
        document: {body: {}, activeElement: null},
        ResizeObserver: class { observe() {} disconnect() {} },
        matchMedia: query => ({matches: query.includes('max-width'), addEventListener() {}, removeEventListener() {}}),
    };
    const originals = new Map();
    for (const [name, value] of Object.entries(globals)) {
        originals.set(name, Object.getOwnPropertyDescriptor(globalThis, name));
        Object.defineProperty(globalThis, name, {configurable: true, value});
    }
    let app;
    t.after(() => {
        app?.unmount();
        for (const [name, original] of originals) {
            if (original) Object.defineProperty(globalThis, name, original);
            else delete globalThis[name];
        }
    });

    app = mountComponent(new URL('../src/components/ChatWorkspace.vue', import.meta.url), {
        imports: {
            './ChatComposer.vue': {__esModule: true, default: {render: () => null}},
            './MusicCard.vue': {__esModule: true, default: {render: () => null}},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => ({applyMusicAction() {}})},
            '../ts/music.ts': musicModule,
            '../composables/useChat.ts': {
                useChat: () => ({
                    conversations: ref([]),
                    currentConversationId: ref(null),
                    loadingConversation: ref(false),
                    turns: ref([]),
                    draft: ref(''),
                    quote: ref(null),
                    busy: ref(false),
                    cancellable: ref(false),
                    isTyping: ref(false),
                    loadConversations: async () => {},
                    startNewConversation: () => true,
                    selectConversation: async () => true,
                    renameConversation: async () => true,
                    deleteConversation: async () => true,
                    sendMessage: async () => {},
                    cancelSend() {},
                    activateFailure: async () => {},
                    clearHistory() {},
                    reset() {},
                }),
            },
            '../ts/chat_format.ts': chatFormat,
            '../ts/markdown.ts': markdown,
        },
        props: {ready: true, shortcut: 'enter', profile: null, persona: null, clearingHistory: false, showAlert() {}},
    });

    // 窄屏默认收起，先点击展开
    const toggle = app.element('sidebar-toggle');
    assert.equal(toggle.props['aria-expanded'], false);
    app.act('sidebar-toggle');
    await nextTick();
    assert.equal(toggle.props['aria-expanded'], true);

    // 弹窗内的 Escape 不应收起侧栏
    const modalTarget = {closest: selector => (selector === 'dialog[open]' ? {} : null)};
    const escapeInModal = Object.assign(new Event('keydown', {cancelable: true, bubbles: true}), {key: 'Escape'});
    Object.defineProperty(escapeInModal, 'target', {value: modalTarget});
    globals.window.dispatchEvent(escapeInModal);
    await nextTick();
    assert.equal(toggle.props['aria-expanded'], true);

    // 非弹窗的 Escape 在窄屏下收起侧栏
    const escapeOutside = Object.assign(new Event('keydown', {cancelable: true, bubbles: true}), {key: 'Escape'});
    Object.defineProperty(escapeOutside, 'target', {value: {closest: () => null}});
    globals.window.dispatchEvent(escapeOutside);
    await nextTick();
    assert.equal(toggle.props['aria-expanded'], false);
});
