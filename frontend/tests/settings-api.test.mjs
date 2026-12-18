import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {compileModule} from './vue-harness.mjs';

globalThis.window = {location: {origin: 'http://local-test'}, dispatchEvent: () => true};
const sse = compileModule(fs.readFileSync(new URL('../src/ts/sse.ts', import.meta.url), 'utf8'));
const api = compileModule(fs.readFileSync(new URL('../src/ts/api.ts', import.meta.url), 'utf8'), {
    './sse.ts': sse,
});

test('long-term memory is requested separately and an empty string explicitly clears it', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push([url, options.method, options.body && JSON.parse(options.body)]);
        return Response.json({text: ''});
    });
    await api.memoryAPI();
    await api.memoryAPI('简短回答');
    await api.memoryAPI('');
    assert.deepEqual(calls, [
        ['http://local-test/settings/memory', 'GET', undefined],
        ['http://local-test/settings/memory', 'PUT', {text: '简短回答'}],
        ['http://local-test/settings/memory', 'PUT', {text: ''}],
    ]);
});

test('custom model address and case survive both connection-test and save requests', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, payload: JSON.parse(options.body)});
        return new Response(JSON.stringify({status: true, info: 'ok'}));
    });
    const model = {model_merchant: 'deepseek', model_name: 'Custom-V2', base_url: 'https://example.com/v1'};
    await api.modelAPI(model, true);
    await api.modelAPI(model);
    assert.deepEqual(calls, [
        {url: 'http://local-test/model/test', payload: model},
        {url: 'http://local-test/model', payload: model},
    ]);
});

test('a personal API key is sent only to the personal model endpoints', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, payload: JSON.parse(options.body)});
        return new Response(JSON.stringify({status: true}));
    });
    const model = {model_merchant: 'deepseek', model_name: 'User-Model', base_url: 'https://example.com/v1'};
    const payload = {...model, api_key: 'test-personal-placeholder'};
    await api.modelAPI(model, true, payload.api_key, true);
    await api.modelAPI(model, false, payload.api_key, true);
    assert.deepEqual(calls, [
        {url: 'http://local-test/model/personal/test', payload},
        {url: 'http://local-test/model/personal', payload},
    ]);
});

test('an administrator can submit an optional key to the admin endpoint', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, payload: JSON.parse(options.body)});
        return new Response(JSON.stringify({status: true}));
    });
    const model = {model_merchant: 'deepseek', model_name: 'Admin-Model', base_url: ''};
    await api.modelAPI(model, false, 'test-admin-key', false);
    assert.deepEqual(calls, [{url: 'http://local-test/model', payload: {...model, api_key: 'test-admin-key'}}]);
});

test('private 401 requests return to login; wrong login passwords do not fire a second expiry event', async t => {
    const events = [];
    t.mock.method(window, 'dispatchEvent', event => { events.push(event.type); return true; });
    t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({detail: '请先登录'}), {status: 401}));
    await assert.rejects(api.listConversationsAPI(), error => error instanceof api.AuthRequiredError);
    assert.deepEqual(events, ['auth-required']);
    events.length = 0;
    await assert.rejects(api.loginAPI('admin', 'wrong'), error => error instanceof api.AuthRequiredError);
    assert.deepEqual(events, []);
});

test('responses arriving after logout cannot be used by the previous authenticated page', async t => {
    let resolve;
    t.mock.method(globalThis, 'fetch', () => new Promise(done => { resolve = done; }));
    const pending = api.listConversationsAPI();
    api.invalidateRequests();
    resolve(new Response(JSON.stringify({conversations: [{id: 1, title: 'old'}]})));
    await assert.rejects(pending, error => error instanceof api.CancelledRequestError);
});

test('credential requests keep their original account and complete after the current view is reset', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', (url, options) => new Promise(resolve => calls.push({url, options, resolve})));
    const account = {id: 7, username: 'member', role: 'user'};
    api.invalidateRequests(account);
    const pendingChange = api.changePasswordAPI({current_password: 'old', new_password: 'new', confirm_password: 'new'});
    const pendingDeletion = api.deleteAccountAPI('old');
    api.invalidateRequests();
    const requestState = calls.map(({options}) => [options.headers['X-Xiaowan-User'], options.signal?.aborted ?? false]);
    for (const call of calls) call.resolve(new Response(JSON.stringify({ok: true})));
    const result = await Promise.allSettled([pendingChange, pendingDeletion]);
    assert.deepEqual(requestState, [['7', false], ['7', false]]);
    assert.deepEqual(result, [
        {status: 'fulfilled', value: {ok: true}},
        {status: 'fulfilled', value: {ok: true}},
    ]);
});

test('a stale credential 401 does not expire a new login', async t => {
    const events = [];
    let resolve;
    t.mock.method(window, 'dispatchEvent', event => { events.push(event.type); return true; });
    t.mock.method(globalThis, 'fetch', () => new Promise(done => { resolve = done; }));
    api.invalidateRequests({id: 7, username: 'member', role: 'user'});
    try {
        const deletion = api.deleteAccountAPI('old');
        api.invalidateRequests({id: 8, username: 'another_user', role: 'user'});
        resolve(new Response(JSON.stringify({detail: '请先登录'}), {status: 401}));
        await assert.rejects(deletion, error => error instanceof api.AuthRequiredError);
        assert.deepEqual(events, []);
    } finally {
        api.invalidateRequests();
    }
});

test('login/session/logout use same-origin cookies and send credentials only to login', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, method: options.method, credentials: options.credentials, body: options.body});
        return new Response(JSON.stringify({user: {username: 'admin'}}));
    });
    await api.loginAPI('admin', '123456');
    await api.sessionAPI();
    await api.logoutAPI();
    assert.deepEqual(calls.map(call => call.url), [
        'http://local-test/auth/login',
        'http://local-test/auth/session',
        'http://local-test/auth/logout',
    ]);
    assert.ok(calls.every(call => call.credentials === 'same-origin'));
    assert.deepEqual(JSON.parse(calls[0].body), {username: 'admin', password: '123456'});
    assert.equal(calls[1].body, undefined);
    assert.equal(calls[2].body, undefined);
});

test('a normal signed-out session response is returned without an auth failure event', async t => {
    const events = [];
    t.mock.method(window, 'dispatchEvent', event => { events.push(event.type); return true; });
    t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({user: null}), {status: 200}));
    assert.deepEqual(await api.sessionAPI(), {user: null});
    assert.deepEqual(events, []);
});

test('registration uses its own endpoint without the current account header', async t => {
    const calls = [];
    const user = {id: 7, username: 'new_user', role: 'user'};
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, ...options});
        return new Response(JSON.stringify({user}), {status: 201});
    });
    assert.deepEqual(await api.registerAPI('new_user', 'long-test-password', 'long-test-password'), {user});
    assert.equal(calls[0].url, 'http://local-test/auth/register');
    assert.equal(calls[0].headers['X-Xiaowan-User'], undefined);
});

test('chatStreamAPI classifies pre-execution rejections and streams SSE frames', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push([url, options.headers['X-Xiaowan-User'], JSON.parse(options.body || 'null')]);
        if (calls.length === 1) {
            return new Response(
                JSON.stringify({detail: {code: 'CHAT_NOT_STARTED', message: '当前聊天较忙'}}),
                {status: 503},
            );
        }
        if (calls.length === 2) {
            return new Response(
                JSON.stringify({detail: {code: 'CHAT_NOT_STARTED', message: '会话不存在或已删除'}}),
                {status: 404},
            );
        }
        const ssePayload = [
            'event: start\ndata: {"conversation_id":null,"turn_id":"t3"}\n\n',
            'event: token\ndata: {"text":"你好"}\n\n',
            'event: done\ndata: {"saved":true,"conversation":{"id":5,"title":"问候","created_at":1,"updated_at":1},"turn":{"turn_index":0,"user":"hi","answer":"你好","parts":[{"type":"text","text":"你好"}],"created_at":1}}\n\n',
        ].join('');
        return new Response(ssePayload, {status: 200, headers: {'Content-Type': 'text/event-stream'}});
    });

    api.invalidateRequests({id: 7, username: 'new_user', role: 'user'});
    try {
        await assert.rejects(
            api.chatStreamAPI('消息', null, {turnId: 't1', onEvent() {}}),
            error => error instanceof api.ChatNotStartedError && error.retryable === true && error.message === '当前聊天较忙',
        );
        await assert.rejects(
            api.chatStreamAPI('消息', 99, {turnId: 't2', onEvent() {}}),
            error => error instanceof api.ChatNotStartedError && error.retryable === false && error.message === '会话不存在或已删除',
        );
        const received = [];
        await api.chatStreamAPI('hi', null, {turnId: 't3', onEvent: ev => received.push(ev.event)});
        assert.deepEqual(received, ['start', 'token', 'done']);
    } finally {
        api.invalidateRequests();
    }
    assert.equal(calls[0][0], 'http://local-test/chat/stream');
    assert.equal(calls[0][1], '7');
});

test('chatStreamAPI includes the optional player snapshot only when supplied', async t => {
    const payloads = [];
    t.mock.method(globalThis, 'fetch', async (_url, options) => {
        payloads.push(JSON.parse(options.body));
        return new Response('event: cancelled\ndata: {}\n\n');
    });
    const options = {turnId: 't1', onEvent() {}};
    await api.chatStreamAPI('消息', null, options);
    const musicState = {queue_size: 3, current_track_id: 'track-7'};
    await api.chatStreamAPI('下一首', 2, {...options, musicState});
    assert.equal('music_state' in payloads[0], false);
    assert.deepEqual(payloads[1].music_state, musicState);
});

test('the first terminal SSE frame ends the request even if the connection stays open', async t => {
    for (const terminal of ['done', 'cancelled', 'error']) {
        const received = [];
        let cancelled = false;
        const body = new ReadableStream({
            start(controller) {
                const payload = `event: ${terminal}\ndata: {}\n\nevent: token\ndata: {"text":"late"}\n\ndata: invalid\n\n`;
                controller.enqueue(new TextEncoder().encode(payload));
            },
            cancel() {
                cancelled = true;
                return new Promise(() => {}); // Network cleanup must not delay the chat UI.
            },
        });
        t.mock.method(globalThis, 'fetch', async () => new Response(body));
        const pending = api.chatStreamAPI('消息', null, {
            turnId: 't1', onEvent: frame => received.push(frame.event),
        });
        const result = await Promise.race([pending.then(() => 'finished'), new Promise(setImmediate)]);
        assert.deepEqual(received, [terminal]);
        assert.equal(result, 'finished');
        assert.equal(cancelled, true);
        assert.equal(body.locked, false);
    }
});

test('chatStreamAPI reports a dropped stream without a terminal event', async t => {
    t.mock.method(globalThis, 'fetch', async () => new Response('event: token\ndata: {"text":"hi"}\n\n'));
    await assert.rejects(api.chatStreamAPI('消息', null, {turnId: 't1', onEvent() {}}), /中断/);
});

test('a late abort cannot change an already delivered terminal frame', async t => {
    const controller = new AbortController();
    t.mock.method(globalThis, 'fetch', async () => new Response('event: cancelled\ndata: {}\n\n'));
    await api.chatStreamAPI('消息', null, {
        turnId: 't1',
        signal: controller.signal,
        onEvent() { controller.abort(); },
    });
    assert.equal(controller.signal.aborted, true);
});

test('server validation 422 is non-retryable and missing personal model 403 is retryable', async t => {
    t.mock.method(globalThis, 'fetch', async () => new Response(
        JSON.stringify({detail: {code: 'CHAT_NOT_STARTED', message: '聊天消息最多 8000 个字符'}}),
        {status: 422},
    ));
    await assert.rejects(
        api.chatStreamAPI('消息', null, {turnId: 't1', onEvent() {}}),
        error => error instanceof api.ChatNotStartedError && error.retryable === false,
    );

    const message = '请先在设置中配置个人模型和 API Key';
    globalThis.fetch = async () => new Response(
        JSON.stringify({detail: {code: 'CHAT_NOT_STARTED', message}}),
        {status: 403},
    );
    await assert.rejects(
        api.chatStreamAPI('消息', null, {turnId: 't2', onEvent() {}}),
        error => error instanceof api.ChatNotStartedError && error.retryable === true && error.message === message,
    );
});

test('conversation CRUD and clearHistoryAPI hit /conversations endpoints', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, method: options.method, body: options.body && JSON.parse(options.body)});
        return new Response(JSON.stringify({ok: true, conversations: [], conversation: {id: 3, title: '新名'}, turns: []}));
    });
    await api.listConversationsAPI();
    await api.getConversationAPI(3);
    await api.getConversationAPI(3, 25);
    await api.renameConversationAPI(3, '新名');
    await api.deleteConversationAPI(3);
    await api.clearHistoryAPI();
    assert.deepEqual(calls, [
        {url: 'http://local-test/conversations', method: 'GET', body: undefined},
        {url: 'http://local-test/conversations/3', method: 'GET', body: undefined},
        {url: 'http://local-test/conversations/3?before_turn=25', method: 'GET', body: undefined},
        {url: 'http://local-test/conversations/3', method: 'PATCH', body: {title: '新名'}},
        {url: 'http://local-test/conversations/3', method: 'DELETE', body: undefined},
        {url: 'http://local-test/conversations', method: 'DELETE', body: undefined},
    ]);
});

test('profile saves only nickname and system avatar ID; password change goes to its own endpoint', async t => {
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, method: options.method, body: options.body && JSON.parse(options.body)});
        return new Response(JSON.stringify({ok: true}));
    });
    await api.profileAPI();
    await api.profileAPI({nickname: '小林', avatar_id: 'fox'});
    await api.changePasswordAPI({current_password: 'old-password', new_password: 'new-password', confirm_password: 'new-password'});
    assert.deepEqual(calls, [
        {url: 'http://local-test/profile', method: 'GET', body: undefined},
        {url: 'http://local-test/profile', method: 'POST', body: {nickname: '小林', avatar_id: 'fox'}},
        {url: 'http://local-test/auth/password', method: 'POST', body: {current_password: 'old-password', new_password: 'new-password', confirm_password: 'new-password'}},
    ]);
});

test('settings are loaded/saved through backend and save failures are reported', async t => {
    const preferences = {send_shortcut: 'ctrl_enter', theme: 'theme2'};
    const calls = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        calls.push({url, method: options.method, body: options.body});
        return new Response(JSON.stringify({model: null, preferences}));
    });
    assert.deepEqual((await api.settingsAPI()).preferences, preferences);
    assert.deepEqual((await api.settingsAPI(preferences)).preferences, preferences);
    assert.equal(calls[0].method, 'GET');
    assert.equal(calls[1].method, 'POST');
    assert.equal(calls[1].url, 'http://local-test/settings');
    assert.deepEqual(JSON.parse(calls[1].body), preferences);
    globalThis.fetch = async () => new Response('{}', {status: 500});
    await assert.rejects(api.settingsAPI(preferences), /设置保存失败/);
});
