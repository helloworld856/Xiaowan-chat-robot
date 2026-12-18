import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {compileComponent, compileModule, mountComponent, nextTick} from './vue-harness.mjs';

globalThis.window = {location: {origin: 'https://local-test'}, dispatchEvent: () => true};
const source = file => new URL('../src/' + file, import.meta.url);
const load = (file, imports) => compileModule(readFileSync(source('ts/' + file), 'utf8'), imports);
const api = load('api.ts', {'./sse.ts': load('sse.ts')});
const prices = [
    {provider: '甲', model: 'chat', input_price: 1, output_price: 4},
    {provider: '乙', model: 'chat', input_price: null, output_price: null},
];
const accounts = [
    {id: 1, username: 'manager', role: 'admin', enabled: true, daily_limit: null, used_today: 0},
    {id: 7, username: 'Alice', role: 'user', enabled: true, daily_limit: 5000, used_today: 1600},
];
const overview = {uptime_seconds: 90060, running: 2, waiting: 3, capacity: 8, queue_capacity: 16, accounts, prices};
const report = {
    days: 7, today: '2026-01-02', account_id: 7, daily_limit: 5000, used_today: 1600, prices,
    rows: [
        {date: '2025-12-31', provider: '甲', model: 'chat', input_tokens: 1000, output_tokens: 500,
            total_tokens: 1500, requests: 3, estimated_requests: 0, cost: 0.003},
        {date: '2026-01-02', provider: '甲', model: 'chat', input_tokens: 1000, output_tokens: 250,
            total_tokens: 1250, requests: 2, estimated_requests: 1, cost: 0.002},
        {date: '2026-01-02', provider: '乙', model: 'chat', input_tokens: 300, output_tokens: 50,
            total_tokens: 350, requests: 1, estimated_requests: 0, cost: null},
    ],
};

function setup(t, {admin = false, confirm = async () => '', readUsage = () => report, readOverview = () => overview} = {}) {
    const requests = [];
    const alerts = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const {pathname, search} = new URL(url);
        const payload = options.body && JSON.parse(options.body);
        const method = options.method ?? 'GET';
        requests.push([method, pathname + search, payload]);
        if (method === 'GET' && pathname === '/usage') return Response.json(await readUsage(search));
        if (method === 'GET' && pathname === '/admin/overview') return Response.json(readOverview());
        if (method === 'PATCH' && pathname.startsWith('/admin/accounts/')) {
            const account = accounts.find(item => item.id === Number(pathname.split('/').at(-1)));
            return Response.json({...account, ...payload});
        }
        if (method === 'PUT' && pathname === '/admin/prices') return Response.json(payload);
        return Response.json({detail: '未知请求'}, {status: 404});
    });
    const imports = {'../ts/usage.ts': load('usage.ts', {'./api.ts': api}), '../ts/api.ts': api};
    const view = mountComponent(source('components/UsageCenter.vue'), {
        imports: {...imports, './AdminPanel.vue': compileComponent(source('components/AdminPanel.vue'), imports)},
        props: {isAdmin: admin, showAlert: (...args) => alerts.push(args), confirmAction: confirm},
    });
    t.after(view.unmount);
    return {...view, requests, alerts};
}

test('regular accounts only load their own usage and cannot open the admin panel', async t => {
    const app = setup(t);
    await app.session.open('admin');
    assert.equal(app.requests.length, 0);
    await app.session.open();
    assert.deepEqual(app.requests, [['GET', '/usage?days=7', undefined]]);
    assert.throws(() => app.element('usage-account'), /missing element/);
    assert.throws(() => app.element('usage-admin'), /missing element/);
    assert.match(app.element('usage-quota').text, /1,600.*5,000/);
    assert.match(app.element('usage-summary').text, /2,300.*800/);
    assert.match(app.element('usage-summary').text, /6.*1.*估算/);
    assert.match(app.element('usage-cost').text, /0\.005.*已定价/);
});

test('usage aggregates dates across a year boundary and separates identically named models by provider', async t => {
    const app = setup(t);
    await app.session.open();
    assert.match(app.element('usage-details').text, /甲.*2,000.*750.*乙.*300.*50.*未定价/);
    assert.match(app.element('usage-day-2025-12-27').props['aria-label'], /0 Token/);
    assert.match(app.element('usage-day-2026-01-02').props['aria-label'], /1,600 Token/);
    app.act('usage-day-2025-12-31');
    await nextTick();
    assert.match(app.element('usage-day-detail').text, /12-31.*1,000.*500.*0\.003/);
    app.act('usage-by-date');
    await nextTick();
    assert.match(app.element('usage-details').text, /2026-01-02.*1,300.*300.*0\.002.*部分.*2026-01-01.*2025-12-31/);
    const models = app.element('usage-model').options;
    app.select('usage-model', models.find(option => option.text.includes('乙')).value);
    await nextTick();
    assert.match(app.element('usage-cost').text, /未定价/);
    assert.doesNotMatch(app.element('usage-cost').text, /0\.00/);
    assert.doesNotMatch(app.element('usage-details').text, /甲/);
    assert.match(app.element('usage-summary').text, /300.*50/);
    assert.match(app.element('usage-quota').text, /1,600.*5,000/);
    assert.equal(app.requests.length, 1);
});

test('zero cost is distinct from an unpriced model and tiny positive amounts remain visible', async t => {
    const app = setup(t, {readUsage: () => ({...report, rows: [
        {...report.rows[0], cost: 0}, {...report.rows[2], cost: 0.000000001}
    ]})});
    await app.session.open();
    assert.match(app.element('usage-details').text, /0\.00.*<\s*¥?0\.000001/);
    assert.doesNotMatch(app.element('usage-details').text, /未定价/);
});

test('the daily chart has a single tab stop and arrow keys can focus a day without usage', async t => {
    const app = setup(t);
    await app.session.open();
    const today = app.element('usage-day-2026-01-02');
    const yesterday = app.element('usage-day-2026-01-01');
    assert.equal(today.props.tabindex, 0);
    assert.equal(yesterday.props.tabindex, -1);
    app.act('usage-day-2026-01-02', 'keydown', {key: 'ArrowLeft'});
    await nextTick();
    assert.equal(yesterday.focused, true);
    assert.equal(yesterday.props.tabindex, 0);
    assert.equal(today.props.tabindex, -1);
    assert.match(app.element('usage-day-detail').text, /01-01.*0.*0.*—/);
});

test('admin filters query all accounts or one account for the selected range, with an empty state', async t => {
    const app = setup(t, {admin: true, readUsage: search => ({
        ...report, days: Number(new URLSearchParams(search).get('days')), rows: [],
    })});
    await app.session.open();
    assert.doesNotMatch(app.element('usage-center').text, /管理员控制台/);
    assert.match(app.element('usage-account').text, /Alice/);
    await app.select('usage-account', '0');
    assert.equal(app.requests.at(-1)[1], '/usage?days=7&account_id=0');
    assert.match(app.element('usage-center').text, /暂无/);
    await app.select('usage-days', '30');
    assert.equal(app.requests.at(-1)[1], '/usage?days=30&account_id=0');
    await app.select('usage-account', '7');
    assert.equal(app.requests.at(-1)[1], '/usage?days=30&account_id=7');
});

test('refresh also picks up newly created accounts for admin usage filters', async t => {
    let snapshot = overview;
    const app = setup(t, {admin: true, readOverview: () => snapshot});
    await app.session.open();
    snapshot = {...overview, accounts: [...accounts, {...accounts[1], id: 9, username: 'Bob'}]};
    await app.act('usage-refresh');
    assert.match(app.element('usage-account').text, /Bob/);
});

test('a failed load can be retried and a response arriving after signout stays hidden', async t => {
    let finish;
    let attempt = 0;
    const app = setup(t, {readUsage() {
        if (!attempt++) throw new Error('读取用量失败');
        return new Promise(resolve => { finish = resolve; });
    }});
    await app.session.open();
    assert.deepEqual(app.alerts[0]?.slice(0, 2), ['读取用量失败', 'error']);
    assert.doesNotMatch(app.element('usage-center').text, /读取用量失败/);
    const retry = app.alerts[0][2];
    assert.equal(retry.label, '重试');
    const pending = retry.run();
    await nextTick();
    app.session.reset();
    finish(report);
    await pending;
    assert.equal(app.element('usage-center').open, false);
    assert.doesNotMatch(app.element('usage-center').text, /1,600|读取用量失败/);
    assert.equal(app.alerts.length, 1);
});

test('retrying an admin load error reopens the same view without an inline message', async t => {
    let offline = true;
    const app = setup(t, {admin: true, readOverview() {
        if (offline) throw new Error('控制台读取失败');
        return overview;
    }});
    await app.session.open('admin');
    assert.deepEqual(app.alerts[0]?.slice(0, 2), ['控制台读取失败', 'error']);
    assert.doesNotMatch(app.element('usage-center').text, /控制台读取失败/);
    offline = false;
    await app.alerts[0][2].run();
    assert.match(app.element('usage-center').text, /Alice/);
});

test('admin shows live capacity, filters accounts, and confirms before disabling a regular user', async t => {
    let answer = null;
    let options;
    const app = setup(t, {admin: true, confirm: async input => { options = input; return answer; }});
    await app.session.open('admin');
    assert.deepEqual(app.requests, [['GET', '/admin/overview', undefined]]);
    assert.doesNotMatch(app.element('usage-center').text, /用量统计/);
    assert.doesNotMatch(app.element('admin-accounts').text, /用量/);
    assert.match(app.element('admin-status').text, /1 天.*2\s*\/\s*8.*3\s*\/\s*16/);
    assert.throws(() => app.element('admin-toggle-1'), /missing element/);
    app.input('admin-search', 'ali');
    await nextTick();
    assert.doesNotMatch(app.element('admin-accounts').text, /manager/);
    await app.act('admin-toggle-7');
    assert.equal(options.destructive, true);
    assert.match(options.title + options.description, /Alice/);
    assert.equal(app.requests.length, 1);
    answer = '';
    await app.act('admin-toggle-7');
    assert.deepEqual(app.requests.at(-1), ['PATCH', '/admin/accounts/7', {enabled: false}]);
    assert.match(app.element('admin-toggle-7').text, /启用/);
    assert.deepEqual(app.alerts.at(-1), ['Alice 已停用', 'success']);
    assert.doesNotMatch(app.element('usage-center').text, /Alice 已停用/);
    await app.act('admin-toggle-7');
    assert.deepEqual(app.requests.at(-1), ['PATCH', '/admin/accounts/7', {enabled: true}]);
    assert.deepEqual(app.alerts.at(-1), ['Alice 已启用', 'success']);
    assert.doesNotMatch(app.element('usage-center').text, /Alice 已启用/);
});

test('the daily limit must be a positive integer or explicitly cleared, including for admins', async t => {
    const app = setup(t, {admin: true});
    await app.session.open('admin');
    app.act('admin-edit-1');
    await nextTick();
    assert.equal(app.element('admin-limit').focused, true);
    for (const value of ['0', '1.5', '-1', '1000000001']) {
        app.input('admin-limit', value);
        await app.act('admin-limit-form', 'submit');
        assert.equal(app.requests.length, 1);
    }
    app.input('admin-limit', '12345');
    await app.act('admin-limit-form', 'submit');
    assert.deepEqual(app.requests.at(-1), ['PATCH', '/admin/accounts/1', {daily_limit: 12345}]);
    assert.match(app.element('admin-accounts').text, /12,345/);
    assert.deepEqual(app.alerts.at(-1), ['manager 的每日额度已更新', 'success']);
    assert.doesNotMatch(app.element('usage-center').text, /每日额度已更新/);
    app.act('admin-edit-7');
    await nextTick();
    app.input('admin-limit', '');
    await app.act('admin-limit-form', 'submit');
    assert.deepEqual(app.requests.at(-1), ['PATCH', '/admin/accounts/7', {daily_limit: null}]);
    assert.deepEqual(app.alerts.at(-1), ['Alice 的每日额度已更新', 'success']);
});

test('model pricing requires a valid pair and clears both values together', async t => {
    const app = setup(t, {admin: true});
    await app.session.open('admin');
    app.act('admin-prices');
    await nextTick();
    app.act('admin-price-edit-1');
    await nextTick();
    assert.equal(app.element('admin-input-price').focused, true);
    app.input('admin-input-price', '0');
    for (const value of ['', '0.0000001', '-1', '1000001']) {
        app.input('admin-output-price', value);
        await app.act('admin-price-form', 'submit');
        assert.equal(app.requests.length, 1);
    }
    app.input('admin-output-price', '0.000001');
    await app.act('admin-price-form', 'submit');
    assert.deepEqual(app.requests.at(-1), ['PUT', '/admin/prices',
        {provider: '乙', model: 'chat', input_price: 0, output_price: 0.000001}]);
    assert.match(app.element('admin-price-list').text, /0\.000001/);
    assert.deepEqual(app.alerts.at(-1), ['乙 · chat 的单价已更新', 'success']);
    app.act('admin-price-edit-1');
    await nextTick();
    await app.act('admin-price-clear');
    assert.deepEqual(app.requests.at(-1), ['PUT', '/admin/prices',
        {provider: '乙', model: 'chat', input_price: null, output_price: null}]);
    assert.match(app.element('admin-price-list').text, /未定价/);
    assert.deepEqual(app.alerts.at(-1), ['乙 · chat 已取消定价', 'success']);
});
