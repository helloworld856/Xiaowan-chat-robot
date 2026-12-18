import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compileModule, mountComponent, nextTick as tick} from './vue-harness.mjs';

const file = new URL('../src/components/SettingsDialog.vue', import.meta.url);
const dialogs = compileModule(readFileSync(new URL('../src/ts/dialogs.ts', import.meta.url), 'utf8'));
const defaults = {send_shortcut: 'enter', theme: 'theme0', chat_font_size: 'standard', scene: 'off', quick_commands: true};

function mount(api = {}, props = {}) {
    const preferences = {...defaults};
    const alerts = [];
    return {
        ...mountComponent(file, {
            imports: {'../ts/api.ts': {getRequestGeneration: () => 1, ...api}, '../ts/dialogs.ts': dialogs},
            props: {
                isAdmin: true, chatBusy: false, preferences, showAlert: message => alerts.push(message),
                confirmAction: async () => null, onPreferencesChange: next => Object.assign(preferences, next), ...props
            }
        }),
        preferences,
        alerts
    };
}

const catalog = {
    default_provider: 'tongyi',
    providers: {
        tongyi: {
            default_model: 'server-selected-model', default_address: 'https://default.example/v1',
            names: ['server-selected-model', 'saved-model'], saved_model: 'server-selected-model',
            saved_address: 'https://saved-address.example/v1', has_saved_key: true
        },
        deepseek: {
            default_model: 'new-model', default_address: 'https://deepseek.example/v1',
            names: ['new-model'], saved_model: null, saved_address: null, has_saved_key: false
        }
    }
};

function saved(preferences = defaults, model = null) {
    return {preferences, model, model_ready: Boolean(model), model_options: structuredClone(catalog)};
}

const pending = () => Promise.withResolvers();

test('memory drafts append to saved text, require an explicit save and clear separately from history', async () => {
    let stored = '我爱看科幻小说';
    let confirmed = false;
    const writes = [];
    const view = mount({
        memoryAPI: async text => {
            if (text !== undefined) writes.push(stored = text);
            return {text: stored};
        },
    }, {confirmAction: async options => {
        assert.equal(options.destructive, true);
        return confirmed ? '' : null;
    }});
    await view.session.openMemory('不吃辣');
    await tick();
    assert.equal(view.element('memory-text').value, '我爱看科幻小说\n不吃辣');
    assert.deepEqual(writes, []);
    await view.act('memory-form', 'submit');
    assert.deepEqual(writes, ['我爱看科幻小说\n不吃辣']);
    assert.equal(view.element('memory-dialog').open, false);
    await view.session.open();
    await view.act('open-memory-btn');
    await tick();
    assert.equal(view.element('memory-text').value, stored);
    assert.equal(view.element('memory-save').props.disabled, true);
    view.input('memory-text', '喜欢清淡的菜');
    await view.act('memory-form', 'submit');
    assert.equal(stored, '喜欢清淡的菜');
    await view.act('open-memory-btn');
    await view.act('memory-clear');
    assert.equal(stored, '喜欢清淡的菜');
    confirmed = true;
    await view.act('memory-clear');
    assert.equal(stored, '');
    assert.equal(view.element('setting-container').open, true);
});

test('the memory editor protects old data after failed reads, resets and overlong drafts', async () => {
    const previous = pending();
    const writes = [];
    const alerts = [];
    let reads = 0;
    const view = mount({memoryAPI: async text => {
        if (text !== undefined) {
            writes.push(text);
            throw new Error('保存失败');
        }
        if (++reads === 1) return previous.promise;
        if (reads === 2) throw new Error('读取失败');
        return {text: '新账号'};
    }}, {showAlert: (...args) => alerts.push(args)});
    const loading = view.session.openMemory('旧草稿');
    view.session.reset();
    await view.session.openMemory('新草稿');
    await tick();
    assert.deepEqual(alerts[0]?.slice(0, 2), ['读取失败', 'error']);
    assert.doesNotMatch(view.element('memory-dialog').text, /读取失败/);
    await view.act('memory-form', 'submit');
    assert.deepEqual(writes, []);
    assert.equal(alerts[0][2].label, '重试');
    await alerts[0][2].run();
    previous.resolve({text: '旧账号'});
    await loading;
    await tick();
    assert.equal(view.element('memory-text').value, '新账号\n新草稿');
    view.input('memory-text', '字'.repeat(501));
    await tick();
    assert.equal(view.element('memory-save').props.disabled, true);
    await view.act('memory-form', 'submit');
    assert.deepEqual(writes, []);
    const note = '🌸'.repeat(500);
    view.input('memory-text', note);
    await view.act('memory-form', 'submit');
    await tick();
    assert.deepEqual(writes, [note]);
    assert.equal(view.element('memory-text').value, note);
    assert.deepEqual(alerts[1], ['保存失败', 'error']);
    assert.doesNotMatch(view.element('memory-dialog').text, /保存失败/);
});

test('quick commands start enabled for old preferences and only change after saving', async () => {
    const legacy = {...defaults, theme: 'theme2'};
    delete legacy.quick_commands;
    let stored = legacy;
    const {session, element, act, preferences} = mount({settingsAPI: async value => {
        if (value) stored = {...value};
        return saved(stored);
    }});
    await session.load();
    await session.open();
    await tick();
    assert.equal(preferences.quick_commands, true);
    const toggle = element('quick-commands');
    assert.equal(toggle.props.role, 'switch');
    assert.equal(toggle.props['aria-checked'], true);
    act('quick-commands');
    await tick();
    assert.equal(toggle.props['aria-checked'], false);
    assert.equal(preferences.quick_commands, true);
    assert.equal(stored, legacy);
    await act('preferences-form', 'submit');
    assert.deepEqual(stored, {...legacy, quick_commands: false});
    assert.equal(preferences.quick_commands, false);
    await act('setting-container', 'cancel');
    await session.open();
    await tick();
    assert.equal(toggle.props['aria-checked'], false);
    act('quick-commands');
    await act('preferences-form', 'submit');
    assert.equal(preferences.quick_commands, true);
});

test('theme colours and background effects can be changed independently', async () => {
    let savedPreferences = {...defaults, theme: 'theme3', scene: 'stars'};
    const {session, act, element, select} = mount({settingsAPI: async value => {
        if (value) savedPreferences = value;
        return saved(savedPreferences);
    }});
    await session.load();
    await session.open();
    await tick();
    assert.equal(element('theme-select').options[0].text, '朗朗白日');
    assert.match(element('preferences-form').text, /背景动效/);
    assert.equal(element('scene-select').value, 'stars');
    select('scene-select', 'rain');
    await act('preferences-form', 'submit');
    assert.equal(savedPreferences.theme, 'theme3');
    assert.equal(savedPreferences.scene, 'rain');
    select('theme-select', 'theme4');
    await act('preferences-form', 'submit');
    assert.equal(savedPreferences.theme, 'theme4');
    assert.equal(savedPreferences.scene, 'rain');
    select('scene-select', 'off');
    await act('preferences-form', 'submit');
    assert.deepEqual(savedPreferences, {...defaults, theme: 'theme4'});
});

test('the background picker only offers off and the six manual effects', () => {
    const {element} = mount();
    assert.deepEqual(element('scene-select').options.map(option => option.value),
        ['off', 'dawn', 'day', 'sunset', 'stars', 'rain', 'snow']);
    assert.doesNotMatch(element('preferences-form').text, /自动切换|天气城市/);
});

test('preference controls keep accessible names without making the whole row clickable', () => {
    const {element} = mount();
    for (const [id, text] of [['theme-select', '主题'], ['scene-select', '背景动效'],
        ['chat-font-size', '聊天字号'], ['send-shortcut', '发送快捷键'], ['quick-commands', '快捷指令']]) {
        const control = element(id);
        assert.notEqual(control.parent.tag, 'label');
        assert.equal(element(control.props['aria-labelledby']).text, text);
    }
});

test('preference drafts apply only after a successful save and reopen from the committed values', async () => {
    const saves = [];
    const loaded = {...defaults, send_shortcut: 'ctrl_enter', theme: 'theme3', chat_font_size: 'large'};
    const {element, act, select, session, preferences, alerts} = mount({
        settingsAPI: value => {
            if (!value) return Promise.resolve(saved(loaded));
            const request = pending();
            saves.push({...request, value: {...value}});
            return request.promise;
        }
    });
    await session.load();
    session.open();
    await tick();
    assert.deepEqual(preferences, loaded);
    assert.equal(element('theme-select').value, 'theme3');
    assert.equal(element('chat-font-size').value, 'large');

    select('theme-select', 'theme2');
    select('chat-font-size', 'small');
    select('send-shortcut', 'enter');
    assert.equal(saves.length, 0);
    assert.deepEqual(preferences, loaded);

    const submitted = act('preferences-form', 'submit');
    await tick();
    assert.equal(element('preferences-fields').props.disabled, true);
    assert.deepEqual(saves.map(save => save.value), [{...defaults, theme: 'theme2', send_shortcut: 'enter', chat_font_size: 'small'}]);
    await act('preferences-form', 'submit');
    assert.equal(saves.length, 1);
    saves[0].resolve(saved(saves[0].value));
    await submitted;
    assert.deepEqual(preferences, saves[0].value);
    assert.match(alerts.at(-1), /保存成功/);

    select('theme-select', 'theme1');
    select('chat-font-size', 'standard');
    select('send-shortcut', 'ctrl_enter');
    const failed = act('preferences-form', 'submit');
    saves[1].reject(new Error('测试保存失败'));
    await failed;
    assert.equal(element('theme-select').value, 'theme1');
    assert.equal(element('send-shortcut').value, 'ctrl_enter');
    assert.deepEqual(preferences, saves[0].value);
    assert.match(alerts.at(-1), /保存失败/);

    await act('setting-container', 'cancel');
    session.open();
    await tick();
    assert.equal(element('theme-select').value, 'theme2');
    assert.equal(element('chat-font-size').value, 'small');
    assert.equal(element('send-shortcut').value, 'enter');
    session.reset();
    await tick();
    assert.equal(element('setting-container').open, false);
    assert.equal(element('theme-select').value, 'theme0');
    assert.equal(element('chat-font-size').value, 'standard');
    assert.equal(element('preferences-fields').props.disabled, true);
});

test('a late settings read can apply preferences without undoing a model switch', async () => {
    let next = Promise.resolve(saved());
    const {element, act, session, preferences} = mount({
        settingsAPI: () => next,
        modelAPI: async () => ({status: true})
    });
    await session.load();
    const delayed = pending();
    next = delayed.promise;
    const loading = session.load();

    await act('open-modify-btn');
    assert.equal(element('modelSelect').value, 'tongyi');
    assert.equal(element('modelName').value, 'server-selected-model');
    await act('model-config-form', 'submit');
    assert.equal(element('display-model').text, 'server-selected-model');
    assert.equal(element('display-model-status').text, '可用');

    delayed.resolve(saved({...defaults, theme: 'theme1'},
        {model_merchant: 'deepseek', model_name: 'new-model'}));
    await loading;
    assert.equal(element('display-model').text, 'server-selected-model');
    assert.equal(preferences.theme, 'theme1');
});

test('opening settings retries an initial read failure and restores the saved controls', async () => {
    const loaded = {...defaults, send_shortcut: 'ctrl_enter', theme: 'theme3', chat_font_size: 'small'};
    let reads = 0;
    const {element, act, session, preferences, alerts} = mount({
        settingsAPI: async () => {
            if (++reads < 3) throw new Error('读取设置失败，请稍后重试');
            return saved(loaded);
        }
    });
    await assert.rejects(session.load(), /读取设置失败/);
    assert.equal(element('preferences-fields').props.disabled, true);
    assert.equal(element('open-modify-btn').props.disabled, true);

    await session.open();
    await tick();
    assert.equal(element('setting-container').open, true);
    assert.equal(element('preferences-fields').props.disabled, true);
    assert.match(alerts.at(-1), /读取设置失败/);

    await act('setting-container', 'cancel');
    await session.open();
    await tick();
    assert.equal(reads, 3);
    assert.equal(element('preferences-fields').props.disabled, false);
    assert.equal(element('open-modify-btn').props.disabled, false);
    assert.equal(element('theme-select').value, 'theme3');
    assert.deepEqual(preferences, loaded);
});

test('the model editor offers only providers in the configured catalog', async () => {
    const available = saved();
    delete available.model_options.providers.deepseek;
    const {element, act, session} = mount({settingsAPI: async () => available});
    await session.load();
    await act('open-modify-btn');
    assert.deepEqual(element('modelSelect').options.map(option => option.value), ['tongyi']);
});

test('the model editor masks API keys, clears autofill, and preserves provider address semantics', async () => {
    const calls = [];
    const {element, act, select, session, update, alerts} = mount({
        settingsAPI: async () => saved(),
        modelAPI: async (model, testOnly, key, personal) => {
            calls.push({...model, testOnly, key, personal});
            return {status: true, info: '验证通过'};
        }
    });
    await session.load();
    await act('open-modify-btn');
    const key = element('model-api-key');
    const toggle = element('toggle-model-key');
    const address = element('model-base-url');
    assert.equal(key.props.type, 'password');
    assert.equal(key.props.autocomplete, 'off');
    assert.equal(toggle.props.type, 'button');
    assert.equal(toggle.props['aria-controls'], 'model-api-key');
    assert.equal(key.props.required, false);
    assert.equal(key.props.placeholder, '********');
    assert.equal(key.value, '');
    await act('model-address-help');
    assert.match(alerts.at(-1), /服务器批准/);
    assert.equal(address.value, 'https://saved-address.example/v1');
    assert.deepEqual(element('modelName').options.map(option => option.value), catalog.providers.tongyi.names);

    key.value = 'browser-login-password';
    await act('toggle-model-key');
    assert.equal(key.props.type, 'password');
    assert.equal(key.value, '');
    key.value = 'browser-login-password';
    await act('test-model-btn');
    assert.deepEqual(calls.at(-1), {
        model_merchant: 'tongyi', model_name: 'server-selected-model',
        base_url: undefined, key: undefined, testOnly: true, personal: false
    });
    assert.equal(element('display-model-status').text, '未就绪');
    assert.equal(alerts.at(-1), '验证通过');
    assert.doesNotMatch(element('model-config-form').text, /验证通过/);

    update({isAdmin: false});
    await act('open-modify-btn');
    assert.equal(element('open-modify-btn').text, '配置个人模型');
    assert.equal(element('submit-model-btn').text, '保存模型');
    await act('model-address-help');
    assert.match(alerts.at(-1), /公网 HTTPS/);
    assert.match(alerts.at(-1), /更换或恢复地址时，请重新填写 API Key/);
    const change = () => act('model-base-url', 'input');
    address.validity = {typeMismatch: true};
    address.value = 'invalid address';
    change();
    await act('test-model-btn');
    assert.equal(calls.length, 1);
    assert.equal(address.focused, true);
    assert.match(alerts.at(-1), /有效的接口地址/);
    address.validity = {typeMismatch: false};
    address.value = catalog.providers.tongyi.default_address;
    change();
    await act('test-model-btn');
    assert.deepEqual(calls.at(-1), {
        model_merchant: 'tongyi', model_name: 'server-selected-model',
        base_url: '', key: undefined, testOnly: true, personal: true
    });

    select('modelSelect', 'deepseek');
    await tick();
    assert.equal(key.props.required, true);
    assert.equal(key.props.placeholder, '');
    assert.equal(address.value, catalog.providers.deepseek.default_address);
    key.value = 'browser-login-password';
    await act('test-model-btn');
    assert.equal(calls.length, 2);
    assert.equal(key.value, '');
    assert.equal(key.focused, true);
    assert.match(alerts.at(-1), /请填写此厂商的 API Key/);

    key.value = 'browser-login-password';
    act('model-api-key', 'beforeinput', {isTrusted: true, inputType: 'insertText'});
    assert.equal(key.value, '');
    key.value = 'typed-api-key';
    act('model-api-key', 'input', {isTrusted: true, inputType: 'insertText'});
    await act('toggle-model-key');
    assert.equal(key.props.type, 'text');
    assert.equal(key.value, 'typed-api-key');

    key.autofilled = true;
    key.value = 'browser-login-password';
    await act('model-api-key', 'input', {isTrusted: true, inputType: 'insertText'});
    assert.equal(key.props.type, 'password');
    assert.equal(key.value, '');
    key.autofilled = false;

    key.value = 'typed-api-key';
    act('model-api-key', 'input', {isTrusted: true, inputType: 'insertText'});
    await act('toggle-model-key');
    address.value = 'https://custom.example/v1';
    change();
    await act('test-model-btn');
    assert.equal(key.props.type, 'password');
    assert.deepEqual(calls.at(-1), {
        model_merchant: 'deepseek', model_name: 'new-model',
        base_url: 'https://custom.example/v1', key: 'typed-api-key', testOnly: true, personal: true
    });
    await act('toggle-model-key');
    await act('cancel-modify-btn');
    assert.equal(key.props.type, 'password');
    assert.equal(key.value, '');
});

test('connection and save failures open the shared error dialog and keep the model draft editable', async t => {
    const popup = mountComponent(new URL('./AppDialogs.vue', file), {imports: {'../ts/dialogs.ts': dialogs}});
    t.after(popup.unmount);
    const view = mount({
        settingsAPI: async () => saved(),
        modelAPI: async (_, testOnly) => {
            if (testOnly) return {status: false, info: '模型连接失败'};
            throw new Error('timeout');
        },
    }, {showAlert: popup.session.showAlert});
    t.after(view.unmount);
    await view.session.load();
    await view.act('open-modify-btn');
    view.select('modelName', 'saved-model');
    for (const [id, event, message] of [
        ['test-model-btn', 'click', /模型连接失败/],
        ['model-config-form', 'submit', /请求失败或超时/],
    ]) {
        await view.act(id, event);
        await tick();
        assert.equal(popup.element('alert-window-container').open, true);
        assert.equal(popup.element('alert-window-title').text, '操作未完成');
        assert.match(popup.element('alert-window-message').text, message);
        assert.doesNotMatch(view.element('model-config-form').text, message);
        await popup.act('alert-window-container', 'cancel');
        assert.equal(view.element('model-config-form').props.hidden, false);
        assert.equal(view.element('modelName').value, 'saved-model');
        assert.equal(view.element('test-model-btn').props.disabled, false);
    }
});

test('clearing history requires confirmation and emits completion after the server succeeds', async () => {
    const confirmation = pending();
    const deletion = pending();
    const events = [];
    const {act, element, update, alerts} = mount({
        clearHistoryAPI: () => {
            events.push('delete');
            return deletion.promise;
        }
    }, {
        chatBusy: true,
        confirmAction: options => {
            assert.equal(options.destructive, true);
            assert.match(options.description, /所有聊天记录和聊天摘要/);
            events.push('confirm');
            return confirmation.promise;
        },
        onClearingHistory: busy => events.push(busy),
        onHistoryCleared: () => events.push('cleared')
    });

    await act('clear-chat-history');
    assert.match(alerts.at(-1), /当前回复完成/);
    assert.deepEqual(events, []);
    update({chatBusy: false});
    const operation = act('clear-chat-history');
    assert.deepEqual(events, ['confirm']);
    confirmation.resolve('');
    await tick();
    assert.deepEqual(events, ['confirm', true, 'delete']);
    assert.equal(alerts.length, 1);
    deletion.resolve({ok: true});
    await operation;
    assert.deepEqual(events, ['confirm', true, 'delete', 'cleared', false]);
    assert.match(alerts.at(-1), /聊天记录已清空/);
});

test('same-window push navigation, segmented providers, latency dialog, address reset, inline prices, and generation parameters work together', async () => {
    const calls = [];
    const richCatalog = structuredClone(catalog);
    richCatalog.providers.tongyi.prices = {
        'server-selected-model': {input_price: 2, output_price: 8},
        'saved-model': {input_price: 0, output_price: 0},
    };
    const {element, act, input, select, session, alerts} = mount({
        settingsAPI: async () => ({
            preferences: defaults,
            model: {model_merchant: 'tongyi', model_name: 'server-selected-model', base_url: 'https://saved-address.example/v1'},
            model_ready: true,
            model_options: structuredClone(richCatalog),
        }),
        modelAPI: async (model, testOnly, key, personal) => {
            calls.push({...model, testOnly, key, personal});
            return {status: true, info: testOnly ? '连接测试通过' : '已切换模型', latency_ms: 218};
        },
    });
    await session.load();
    await session.open();
    await tick();

    // 概览页保持清爽四行信息，无冗余标签
    assert.equal(element('display-merchant').text, '通义千问');
    assert.equal(element('model-config-form').props.hidden, true);

    // 同窗推页进入模型编辑，ESC 先退回设置概览而不直接关闭整个弹窗
    await act('open-modify-btn');
    assert.equal(element('model-config-form').props.hidden, false);
    assert.equal(element('provider-card-tongyi').props['aria-checked'], true);
    assert.match(element('model-price-hint').text, /输入 ¥2 \/ 输出 ¥8/);
    select('modelName', 'saved-model');
    await tick();
    assert.equal(element('model-price-hint').text.trim(), '免费');

    await act('setting-container', 'cancel');
    assert.equal(element('setting-container').open, true);
    assert.equal(element('model-config-form').props.hidden, true);

    // 再次进入编辑，检查地址重置、生成参数和连接耗时弹窗
    await act('open-modify-btn');
    await act('model-address-reset');
    assert.equal(element('model-base-url').value, richCatalog.providers.tongyi.default_address);

    input('model-temperature', '0.7');
    await tick();
    assert.equal(element('temperature-value').text, '0.7');
    select('model-max-tokens', '4096');
    element('model-api-key').value = 'fresh-key';
    act('model-api-key', 'input', {isTrusted: true, inputType: 'insertText'});
    await act('test-model-btn');
    assert.deepEqual(calls.at(-1), {
        model_merchant: 'tongyi',
        model_name: 'server-selected-model',
        base_url: '',
        temperature: 0.7,
        max_tokens: 4096,
        key: 'fresh-key',
        testOnly: true,
        personal: false,
    });
    assert.match(alerts.at(-1), /连接测试通过.*218 ms/s);
    assert.doesNotMatch(element('model-config-form').text, /连接测试通过|218 ms/);
    assert.equal(element('model-config-form').props.hidden, false);

    // 切换至无单价数据的 DeepSeek：价格小字完全不渲染；保存后自动返回概览页并持久化参数
    await act('provider-card-deepseek');
    assert.equal(element('modelSelect').value, 'deepseek');
    assert.throws(() => element('model-price-hint'));
    input('model-temperature', '0.1');
    select('model-max-tokens', '2048');
    element('model-api-key').value = 'deepseek-key';
    act('model-api-key', 'input', {isTrusted: true, inputType: 'insertText'});
    await act('model-config-form', 'submit');

    assert.equal(alerts.at(-1), '已切换模型');
    assert.equal(element('model-config-form').props.hidden, true);
    assert.equal(element('display-merchant').text, 'DeepSeek');
    assert.equal(element('display-model').text, 'new-model');
    assert.equal(element('display-model-status').text, '可用');

    await act('open-modify-btn');
    assert.equal(element('temperature-value').text, '0.1');
    assert.equal(element('model-max-tokens').value, '2048');
    assert.equal(element('model-api-key').props.placeholder, '********');

    await act('provider-card-tongyi');
    assert.equal(element('model-api-key').props.placeholder, '********');
    await act('provider-card-deepseek');
    assert.equal(element('model-api-key').props.placeholder, '********');
});
