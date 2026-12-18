import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileModule, mountComponent, nextTick} from './vue-harness.mjs';

function harness(t, {get, put} = {}) {
    let generation = 0;
    const alerts = [];
    const saved = [];
    const tools = [
        {name: 'calculate', title: '计算器', description: '数学表达式', enabled: true},
        {name: 'get_weather', title: '天气查询', description: '联网查询天气', enabled: false},
    ];
    const api = {
        getRequestGeneration: () => generation,
        AuthRequiredError: class extends Error {},
        CancelledRequestError: class extends Error {},
        async requestJSON(path, {method, body}) {
            assert.equal(path, '/tools');
            if (method === 'GET') return get ? get() : {tools};
            assert.equal(method, 'PUT');
            const payload = JSON.parse(body);
            saved.push(payload);
            if (put) await put(payload);
            for (const item of tools) item.enabled = payload.enabled.includes(item.name);
            return {tools};
        },
    };
    const script = readFileSync(new URL('../src/ts/tools.ts', import.meta.url), 'utf8');
    const view = mountComponent(new URL('../src/components/ToolCenter.vue', import.meta.url), {
        imports: {'../ts/api.ts': api, '../ts/tools.ts': compileModule(script, {'./api.ts': api})},
        props: {showAlert: (...args) => alerts.push(args)},
    });
    t.after(view.unmount);
    return {...view, alerts, saved, signOut() { generation++; view.session.reset(); }};
}

test('tool switches save by registered name and support disabling every tool', async t => {
    const app = harness(t);
    await app.session.open();
    assert.doesNotMatch(app.element('tool-center').text, /选择允许小晚调用的工具|设置仅对当前账号生效/);
    assert.match(app.element('tool-center').text, /计算器.*数学表达式/);
    assert.equal(app.element('tool-calculate').props['aria-checked'], true);
    assert.equal(app.element('tool-get_weather').props['aria-checked'], false);
    app.act('tool-get_weather');
    await app.act('tool-form', 'submit');
    assert.deepEqual(app.saved, [{enabled: ['calculate', 'get_weather']}]);
    assert.deepEqual(app.alerts[0], ['工具设置已保存。', 'success']);
    assert.equal(app.element('tool-center').open, false);
    await app.session.open();
    app.act('tools-toggle-all');
    await app.act('tool-form', 'submit');
    assert.deepEqual(app.saved.at(-1), {enabled: []});
});

test('cancel drops the draft and failed save keeps the selection for retry', async t => {
    const app = harness(t, {put: () => { throw new Error('保存失败'); }});
    await app.session.open();
    app.act('tool-calculate');
    app.act('tools-cancel');
    await app.session.open();
    assert.equal(app.element('tool-calculate').props['aria-checked'], true);
    app.act('tool-calculate');
    await app.act('tool-form', 'submit');
    assert.equal(app.element('tool-center').open, true);
    assert.equal(app.element('tool-calculate').props['aria-checked'], false);
    assert.deepEqual(app.alerts, [['保存失败', 'error']]);
    assert.doesNotMatch(app.element('tool-center').text, /保存失败/);
});

test('failed load cannot overwrite preferences and retry allows recovery', async t => {
    let failed = false;
    const app = harness(t, {get: () => {
        if (!failed) {
            failed = true;
            throw new Error('读取失败');
        }
        return {warning: '请重新选择', tools: [{name: 'calculate', title: '计算器', enabled: false}]};
    }});
    await app.session.open();
    assert.equal(app.element('tools-save').props.disabled, true);
    await app.act('tool-form', 'submit');
    assert.deepEqual(app.saved, []);
    assert.deepEqual(app.alerts[0]?.slice(0, 2), ['读取失败', 'error']);
    assert.doesNotMatch(app.element('tool-center').text, /读取失败/);
    const retry = app.alerts[0][2];
    assert.equal(retry.label, '重试');
    await retry.run();
    assert.deepEqual(app.alerts[1], ['请重新选择', 'warning']);
    assert.doesNotMatch(app.element('tool-center').text, /请重新选择/);
    assert.equal(app.element('tools-save').props.disabled, false);
    await app.act('tool-form', 'submit');
    assert.deepEqual(app.saved, [{enabled: []}]);
});

test('a dismissed read failure closes tool settings and cannot retry for another account', async t => {
    let reads = 0;
    const app = harness(t, {get: () => { reads++; throw new Error('工具加载失败'); }});
    await app.session.open();
    app.alerts[0][2].cancel();
    assert.equal(app.element('tool-center').open, false);
    await app.session.open();
    app.signOut();
    await app.alerts[1][2].run();
    assert.equal(reads, 2);
});

test('signing out suppresses delayed save feedback and clears the draft', async t => {
    let finish;
    const app = harness(t, {put: () => new Promise(resolve => { finish = resolve; })});
    await app.session.open();
    app.act('tool-calculate');
    const pending = app.act('tool-form', 'submit');
    await nextTick();
    assert.equal(app.element('tools-save').props.disabled, true);
    app.signOut();
    finish();
    await pending;
    assert.deepEqual(app.alerts, []);
    assert.doesNotMatch(app.element('tool-center').text, /计算器/);
});
