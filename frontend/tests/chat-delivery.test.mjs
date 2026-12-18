import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {compileModule, mountComponent, nextTick} from './vue-harness.mjs';

const chatFormat = compileModule(fs.readFileSync(new URL('../src/ts/chat_format.ts', import.meta.url), 'utf8'));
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
    onLocalCommand,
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
    getMusicState,
    scrollAfterRender = () => {},
    maxMessageChars = 8000,
} = {}) {
    let generation = 0;
    const alerts = [];
    const alertActions = [];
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
        onLocalCommand,
        canSend: () => true,
        showAlert: (msg, kind, action) => {
            alerts.push(msg);
            alertActions.push(action);
        },
        confirmAction,
        getMusicState,
        onBusyChange: val => locks.push(val),
        scrollAfterRender,
    });
    return {
        ...state,
        mod,
        alerts,
        alertActions,
        locks,
        nextAccount() {
            generation++;
            state.reset();
        },
    };
}

test('local effects clear the draft without sending or saving, quoted commands remain messages', async () => {
    const sent = [];
    const chat = createChatHarness({
        onLocalCommand: text => text === '/烟花',
        chatStreamAPI: async text => sent.push(text),
    });
    chat.draft.value = ' /烟花 ';
    await chat.sendMessage();
    assert.equal(chat.draft.value, '');
    assert.equal(chat.turns.value.length, 0);
    assert.equal(sent.length, 0);
    chat.quote.value = {speaker: '小晚', text: '你想聊什么？'};
    chat.draft.value = '/烟花';
    await chat.sendMessage();
    assert.equal(sent.length, 1);
    assert.match(sent[0], /你想聊什么/);
});

function page(id, indices, has_more = false) {
    return {
        conversation: {id, title: `会话 ${id}`, created_at: 1, updated_at: 2},
        turns: indices.map(index => ({
            turn_index: index, user: `问${index}`, answer: `答${index}`,
            parts: [{type: 'text', text: `答${index}`}], created_at: index + 1,
        })),
        has_more,
    };
}

function startStream(options = {}) {
    const stream = Promise.withResolvers();
    let request;
    const app = createChatHarness({
        ...options,
        chatStreamAPI(_text, _id, opts) {
            request = opts;
            return stream.promise;
        },
    });
    app.draft.value = '问0';
    const pending = app.sendMessage();
    return {app, request, pending, ...stream};
}

function doneEvent() {
    const {conversation, turns} = page(42, [0]);
    return {event: 'done', data: {saved: true, conversation, turn: turns[0]}};
}

test('a refused cancellation leaves the stream open for a committed reply', async () => {
    const cancellation = Promise.withResolvers();
    const ids = [];
    const {app, request, pending, resolve} = startStream({
        cancelChatAPI(id) { ids.push(id); return cancellation.promise; },
    });
    request.onEvent({event: 'token', data: {text: '答'}});
    app.cancelSend();
    app.cancelSend();
    assert.deepEqual(ids, [request.turnId]);
    assert.equal(request.signal.aborted, false);
    cancellation.resolve({ok: true, cancelled: false});
    await flushAsync();
    assert.equal(app.busy.value, true);
    assert.equal(app.draft.value, '');
    assert.equal(app.turns.value[0].answer, '答');
    request.onEvent(doneEvent());
    resolve();
    await pending;
    assert.equal(app.currentConversationId.value, 42);
    assert.equal(app.turns.value[0].answer, '答0');
    assert.equal(app.draft.value, '');
    assert.deepEqual(app.alerts, []);
});

test('stopping before the stream opens waits for HTTP 499 and preserves newer input', async () => {
    const {app, request, pending, reject} = startStream({
        cancelChatAPI: async () => ({ok: true, cancelled: false}),
    });
    app.cancelSend();
    await flushAsync();
    assert.equal(request.signal.aborted, false);
    app.draft.value = '下一问';
    reject(new UserCancelledChatError());
    await pending;
    assert.deepEqual(app.turns.value, []);
    assert.equal(app.draft.value, '问0\n下一问');
    assert.deepEqual(app.alerts, []);
});

test('cancel request failure keeps the stream live and allows another stop', async () => {
    let attempts = 0;
    const {app, request, pending} = startStream({
        async cancelChatAPI() {
            if (++attempts === 1) throw new Error('network');
            return {ok: true, cancelled: true};
        },
    });
    app.cancelSend();
    await flushAsync();
    assert.equal(request.signal.aborted, false);
    assert.equal(app.cancellable.value, true);
    assert.match(app.alerts[0], /停止|取消/);
    app.cancelSend();
    await pending;
    assert.equal(request.signal.aborted, true);
    assert.deepEqual(app.turns.value, []);
    assert.equal(app.draft.value, '问0');
});

test('a cancellation response arriving after done cannot undo a committed turn', async () => {
    const cancellation = Promise.withResolvers();
    const {app, request, pending, resolve} = startStream({cancelChatAPI: () => cancellation.promise});
    app.cancelSend();
    request.onEvent(doneEvent());
    cancellation.resolve({ok: true, cancelled: true});
    await flushAsync();
    resolve();
    await pending;
    assert.equal(app.turns.value[0]?.answer, '答0');
    assert.equal(app.draft.value, '');
    assert.equal(request.signal.aborted, false);
});

test('a transport error reported after done does not mark the saved reply as failed', async () => {
    const {app, request, pending, reject} = startStream();
    request.onEvent(doneEvent());
    reject(new Error('连接关闭'));
    await pending;
    assert.equal(app.turns.value[0].answer, '答0');
    assert.equal(app.turns.value[0].streamError, undefined);
    assert.deepEqual(app.alerts, []);
});

test('an old cancellation response cannot cancel the next account’s turn', async () => {
    const cancellation = Promise.withResolvers();
    const streams = [];
    const app = createChatHarness({
        cancelChatAPI: () => cancellation.promise,
        chatStreamAPI(_text, _cid, request) {
            return new Promise(resolve => streams.push({request, resolve}));
        },
    });
    app.draft.value = '上个账号';
    const first = app.sendMessage();
    app.cancelSend();
    app.nextAccount();
    await first;
    app.draft.value = '问0';
    const second = app.sendMessage();
    cancellation.resolve({ok: true, cancelled: true});
    await flushAsync();
    assert.equal(app.cancellable.value, true);
    assert.equal(streams[1].request.signal.aborted, false);
    streams[1].request.onEvent(doneEvent());
    streams[1].resolve();
    await second;
    assert.equal(app.turns.value[0].answer, '答0');
    assert.equal(app.draft.value, '');
});

test('each send reads the latest player state', async () => {
    const snapshots = [];
    let state = {queue_size: 0, current_track_id: null};
    const app = createChatHarness({
        getMusicState: () => state,
        async chatStreamAPI(_text, _id, options) {
            snapshots.push(options.musicState);
            options.onEvent({event: 'cancelled', data: {}});
        },
    });
    app.draft.value = '播放';
    await app.sendMessage();
    state = {queue_size: 1, current_track_id: 'track-1'};
    await app.sendMessage();
    assert.deepEqual(snapshots, [{queue_size: 0, current_track_id: null}, state]);
});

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

function controlFrames(t) {
    let nextId = 0;
    const frames = new Map();
    for (const [name, callback] of Object.entries({
        requestAnimationFrame(fn) { frames.set(++nextId, fn); return nextId; },
        cancelAnimationFrame(id) { frames.delete(id); },
    })) {
        const original = Object.getOwnPropertyDescriptor(globalThis, name);
        Object.defineProperty(globalThis, name, {configurable: true, value: callback});
        t.after(() => {
            if (original) Object.defineProperty(globalThis, name, original);
            else delete globalThis[name];
        });
    }
    return frames;
}

test('unchanged stream parts retain their identity for rendering', () => {
    const {reduceStreamParts} = createChatHarness().mod;
    const first = {type: 'text', text: '开头'};
    const started = reduceStreamParts([first], {
        event: 'tool_start', data: {name: 'time', id: 'one', args: {}},
    });
    assert.equal(started[0], first);
    const ended = reduceStreamParts(started, {
        event: 'tool_end', data: {name: 'time', id: 'one', status: 'ok', output: '10:00'},
    });
    assert.equal(ended[0], first);
    assert.equal(started[1].status, 'running');
    const reply = reduceStreamParts(ended, {event: 'token', data: {text: '时间'}});
    const more = reduceStreamParts(reply, {event: 'token', data: {text: '是'}});
    assert.equal(more[1], ended[1]);
    assert.equal(reply[2].text, '时间');
});

test('pending tokens survive an unexpected transport failure', async t => {
    const frames = controlFrames(t);
    const {app, request, reject, pending} = startStream();
    request.onEvent({event: 'token', data: {text: '部分回答'}});
    assert.equal(frames.size, 1);
    reject(new Error('连接中断'));
    await pending;
    assert.equal(frames.size, 0);
    assert.equal(app.turns.value[0].answer, '部分回答');
    assert.equal(app.turns.value[0].streamError, '连接中断');
    assert.match(app.alerts[0], /回复在这里中断了.*连接中断/s);
    assert.equal(app.alertActions[0].label, '重新编辑');
    app.draft.value = '新草稿';
    app.alertActions[0].run();
    assert.equal(app.draft.value, '新草稿');
});

test('a failed reply without tokens releases the composer and reports the interruption only once', async () => {
    const {app, request, resolve, pending} = startStream();
    request.onEvent({event: 'error', data: {message: 'AI 处理失败，请稍后重试'}});
    resolve();
    await pending;
    assert.equal(app.turns.value[0].streamError, 'AI 处理失败，请稍后重试');
    assert.deepEqual(app.turns.value[0].parts, []);
    assert.equal(app.isTyping.value, false);
    assert.equal(app.busy.value, false);
    assert.equal(app.alerts.length, 1);
    assert.match(app.alerts[0], /没能收到回复.*AI 处理失败/s);
    assert.equal(app.alertActions[0].label, '重新编辑');
    app.nextAccount();
    app.alertActions[0].run();
    assert.equal(app.draft.value, '');
});

test('a disconnected request restores the draft and explains it once in an alert', async () => {
    const {app, reject, pending} = startStream();
    reject(new TypeError('Failed to fetch'));
    await pending;
    assert.equal(app.draft.value, '问0');
    assert.deepEqual(app.turns.value, []);
    assert.match(app.alerts[0], /消息已放回输入框.*Failed to fetch/s);
    assert.equal(app.alertActions[0], undefined);
    await app.selectConversation(42);
    assert.equal(app.alerts.length, 1);
});

test('reopening an interrupted reply alert restores the original message and quote only on explicit edit', async () => {
    const app = createChatHarness({
        async chatStreamAPI(text, id, options) {
            options.onEvent({event: 'error', data: {message: '连接中断'}});
        },
    });
    app.quote.value = {speaker: '小晚', text: '晚安'};
    app.draft.value = '明天见';
    await app.sendMessage();
    assert.equal(app.draft.value, '');
    assert.equal(app.quote.value, null);
    const turn = app.turns.value[0];
    app.showFailure(turn);
    assert.equal(app.alerts[1], app.alerts[0]);
    assert.equal(app.alertActions[1].label, '重新编辑');
    app.alertActions[1].run();
    assert.equal(app.draft.value, '明天见');
    assert.deepEqual(app.quote.value, {speaker: '小晚', text: '晚安'});
    app.showFailure(turn);
    assert.equal(app.alertActions[2], undefined);
    assert.equal(app.turns.value.length, 1);
});

test('tokens render once per frame and flush before tools and stream errors', async t => {
    const frames = controlFrames(t);
    const scrolls = [];
    const {app, request, pending, resolve} = startStream({scrollAfterRender: force => scrolls.push(force)});
    const token = text => request.onEvent({event: 'token', data: {text}});
    token('你');
    token('好');
    assert.equal(frames.size, 1);
    assert.deepEqual(scrolls, [true]);
    const [id, render] = frames.entries().next().value;
    frames.delete(id);
    render();
    const turn = app.turns.value[0];
    assert.equal(turn.answer, '你好');
    assert.deepEqual(scrolls, [true, false]);
    token('！');
    request.onEvent({event: 'tool_start', data: {id: 'one', name: 'time', args: {}}});
    assert.equal(frames.size, 0);
    assert.equal(turn.parts[0].text, '你好！');
    assert.equal(turn.parts[1].status, 'running');
    token('部分回复');
    request.onEvent({event: 'error', data: {message: '中断'}});
    assert.equal(turn.answer, '你好！部分回复');
    assert.equal(turn.parts[1].status, 'error');
    assert.equal(frames.size, 0);
    resolve();
    await pending;
});

test('pending tokens never appear after done, cancellation or account reset', async t => {
    const frames = controlFrames(t);
    for (const action of ['done', 'cancel', 'reset']) {
        const {app, request, pending, resolve} = startStream();
        request.onEvent({event: 'token', data: {text: '未显示'}});
        assert.equal(frames.size, 1);
        if (action === 'done') {
            request.onEvent(doneEvent());
            resolve();
        } else if (action === 'cancel') app.cancelSend();
        else app.nextAccount();
        await pending;
        assert.equal(frames.size, 0);
        assert.deepEqual(app.turns.value.map(t => t.answer), action === 'done' ? ['答0'] : []);
    }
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

test('the error dialog offers resend only for a retryable ChatNotStartedError', async () => {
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
    assert.equal(firstTurn.failure.message, missingKeyMsg);
    assert.deepEqual(app.alerts, [missingKeyMsg]);
    assert.equal(app.alertActions[0].label, '重新发送');

    app.draft.value = '保留的新草稿';
    await app.alertActions[0].run();
    assert.equal(firstTurn.failure, undefined);
    assert.equal(firstTurn.answer, '配置成功回复');
    assert.equal(app.draft.value, '保留的新草稿');
    assert.deepEqual(sent, ['首条消息', '首条消息']);

    // 永久拒绝只允许恢复编辑，不直接重发。
    await app.sendMessage();
    const permanentTurn = app.turns.value[1];
    assert.equal(permanentTurn.failure.retryable, false);
    assert.equal(app.alertActions[1].label, '重新编辑');
    await app.alertActions[1].run();
    assert.equal(sent.length, 3);
    assert.equal(app.draft.value, '保留的新草稿');
    assert.equal(permanentTurn.failure.message, '会话不存在或已删除');
    assert.deepEqual(app.alerts, [missingKeyMsg, '会话不存在或已删除']);
});

test('a rejected message without a server explanation still gets a readable alert', async () => {
    const app = createChatHarness({
        async chatStreamAPI() { throw new ChatNotStartedError('', true); },
    });
    app.draft.value = '你好';
    await app.sendMessage();
    assert.match(app.alerts[0], /未发送/);
    assert.doesNotMatch(app.alerts[0], /undefined/);
    assert.equal(app.alertActions[0].label, '重新发送');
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
    assert.match(app.alerts[0], /上游模型连接中断/);
    assert.equal(app.alertActions[0].label, '重新编辑');

    app.draft.value = '第二问';
    await app.sendMessage();
    assert.equal(app.turns.value[1].answer, '临时回复');
    assert.match(app.alerts[1], /未保存/);
});

test('paging prepends earlier turns once, preserving visible turns and scroll position', async () => {
    const earlier = Promise.withResolvers();
    const scrolls = [];
    const calls = [];
    const app = createChatHarness({
        getConversationAPI(id, before) {
            calls.push([id, before]);
            return before === undefined ? page(id, [2, 3], true) : earlier.promise;
        },
        scrollAfterRender: force => scrolls.push(force),
    });
    await app.selectConversation(2);
    const visible = app.turns.value[0];
    assert.equal(app.hasMoreTurns.value, true);
    const pending = app.loadOlderTurns();
    assert.equal(app.loadingOlderTurns.value, true);
    assert.equal(await app.loadOlderTurns(), false);
    earlier.resolve(page(2, [0, 1]));
    assert.equal(await pending, true);
    assert.equal(app.loadingOlderTurns.value, false);
    assert.equal(app.hasMoreTurns.value, false);
    assert.deepEqual(app.turns.value.map(turn => turn.turnIndex), [0, 1, 2, 3]);
    assert.equal(app.turns.value[2], visible);
    assert.deepEqual(scrolls, [true]);
    assert.equal(await app.loadOlderTurns(), false);
    assert.deepEqual(calls, [[2, undefined], [2, 2]]);
});

test('a stale page cannot affect another conversation or unlock its pending page', async () => {
    const first = Promise.withResolvers();
    const second = Promise.withResolvers();
    const app = createChatHarness({
        getConversationAPI(id, before) {
            if (before === undefined) return page(id, [id], true);
            return id === 1 ? first.promise : second.promise;
        },
    });
    await app.selectConversation(1);
    const oldRequest = app.loadOlderTurns();
    await app.selectConversation(2);
    assert.equal(app.loadingOlderTurns.value, false);
    const currentRequest = app.loadOlderTurns();
    first.resolve(page(1, [0]));
    assert.equal(await oldRequest, false);
    assert.equal(app.loadingOlderTurns.value, true);
    assert.deepEqual(app.turns.value.map(turn => turn.turnIndex), [2]);
    second.reject(new Error('分页加载失败'));
    assert.equal(await currentRequest, false);
    assert.equal(app.loadingOlderTurns.value, false);
    assert.equal(app.hasMoreTurns.value, true);
    assert.deepEqual(app.alerts, ['分页加载失败']);
    app.startNewConversation();
    assert.equal(app.hasMoreTurns.value, false);
});

test('drafts and quotes stay with their conversation, including the unsaved chat', async () => {
    const app = createChatHarness();
    app.draft.value = '新会话草稿';
    app.setQuote('小晚', '新会话引用');
    await app.selectConversation(1);
    assert.equal(app.draft.value, '');
    assert.equal(app.quote.value, null);
    app.draft.value = '会话一';
    app.setQuote('你', '引用一');
    await app.selectConversation(2);
    assert.equal(app.draft.value, '');
    assert.equal(app.quote.value, null);
    app.draft.value = '会话二';
    await app.selectConversation(1);
    assert.equal(app.draft.value, '会话一');
    assert.deepEqual(app.quote.value, {speaker: '你', text: '引用一'});
    await app.deleteConversation(2);
    await app.deleteConversation(1);
    assert.equal(app.draft.value, '新会话草稿');
    assert.deepEqual(app.quote.value, {speaker: '小晚', text: '新会话引用'});
    for (const id of [1, 2]) {
        await app.selectConversation(id);
        assert.equal(app.draft.value, '');
        assert.equal(app.quote.value, null);
    }
    app.draft.value = '不应跨账号';
    app.setQuote('你', '私有引用');
    app.startNewConversation();
    assert.equal(app.draft.value, '新会话草稿');
    app.nextAccount();
    assert.equal(app.draft.value, '');
    await app.selectConversation(2);
    assert.equal(app.draft.value, '');
    assert.equal(app.quote.value, null);
});

test('a draft typed during the first reply follows the newly saved conversation', async () => {
    const {app, request, pending, resolve} = startStream();
    app.draft.value = '下一条消息';
    request.onEvent(doneEvent());
    resolve();
    await pending;
    assert.equal(app.draft.value, '下一条消息');
    app.startNewConversation();
    assert.equal(app.draft.value, '');
    await app.selectConversation(42);
    assert.equal(app.draft.value, '下一条消息');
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
            './ChatMessagePart.vue': {__esModule: true, default: {render: () => null}},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => ({applyMusicAction() {}})},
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
                    clearHistory() {},
                    reset() {},
                }),
            },
            '../ts/chat_format.ts': chatFormat,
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
            './ChatMessagePart.vue': {__esModule: true, default: {render: () => null}},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => ({applyMusicAction() {}})},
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
                    clearHistory() {},
                    reset() {},
                }),
            },
            '../ts/chat_format.ts': chatFormat,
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
