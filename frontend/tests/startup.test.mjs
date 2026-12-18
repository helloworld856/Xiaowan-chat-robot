import test from 'node:test';
import assert from 'node:assert/strict';
import {defineComponent, h, ref} from 'vue';
import {mountComponent, nextTick} from './vue-harness.mjs';

const account = {id: 1, username: 'member', role: 'user'};
const profile = {nickname: 'Saved nickname', avatar_url: '/avatars/system/fox.png'};
const persona = {BOT_NAME: '小晚', BOT_AVATAR: '/avatars/xiaowan.png', USER_AVATAR: '/avatars/system/cat.png'};
const preferences = {theme: 'theme3', send_shortcut: 'ctrl_enter', chat_font_size: 'large'};

test('account menu exposes personal features and reserves the console for admins', async t => {
    const original = globalThis.document;
    globalThis.document = {addEventListener() {}, removeEventListener() {}};
    t.after(() => { globalThis.document = original; });
    const actions = [];
    const menu = mountComponent(new URL('../src/components/AccountMenu.vue', import.meta.url), {
        props: {
            displayName: 'member', logoutBusy: false, loggingOut: false, isAdmin: false,
            onMusic: () => actions.push('music'), onTools: () => actions.push('tools'),
            onUsage: () => actions.push('usage'), onAdmin: () => actions.push('admin')
        }
    });
    try {
        assert.doesNotMatch(menu.element('menu').text, /管理员控制台/);
        for (const item of ['music', 'tools', 'usage', 'admin']) {
            if (item === 'admin') menu.update({isAdmin: true});
            menu.act('menuBtn');
            await nextTick();
            menu.act('menu-' + item);
            await nextTick();
            assert.equal(menu.element('menuBtn').props['aria-expanded'], false);
        }
        assert.deepEqual(actions, ['music', 'tools', 'usage', 'admin']);
    } finally {
        menu.unmount();
    }
});

function startupHarness(t, loadPersona = async () => persona, savedPreferences = preferences) {
    const document = {documentElement: {className: 'theme0'}, title: ''};
    const originalDocument = globalThis.document;
    const originalStorage = globalThis.localStorage;
    globalThis.document = document;
    const calls = [];
    let storageAccesses = 0;
    globalThis.localStorage = {
        getItem() { storageAccesses++; },
        setItem() { storageAccesses++; }
    };
    let generation = 0;
    let handlers;
    const user = ref(null);
    const starting = ref(false);
    const component = (id, methods, render) => defineComponent({
        props: ['ready', 'profile', 'persona', 'displayName', 'shortcut'],
        emits: ['profile-change', 'preferences-change'],
        setup(props, {emit, expose, slots}) {
            expose(methods(emit));
            return () => h('div', {id}, [render?.(props), slots.music?.()]);
        }
    });
    const empty = () => ({});
    const reset = () => ({reset() {}});
    const panel = name => ({...reset(), open() { calls.push(name); }});
    const app = mountComponent(new URL('../src/App.vue', import.meta.url), {
        imports: {
            './components/AccountMenu.vue': {__esModule: true, default: component('test-menu', reset, props => props.displayName)},
            './components/MusicCenter.vue': {__esModule: true, default: component('test-music', () => panel('music'))},
            './components/SceneLayer.vue': {__esModule: true, default: component('test-scene', () => ({
                trigger(text) { return text === '/烟花' || text === '小晚，放烟花'; },
            }))},
            './components/ToolCenter.vue': {__esModule: true, default: component('test-tools', () => panel('tools'))},
            './components/UsageCenter.vue': {__esModule: true, default: component('test-usage', () => panel('usage'))},
            './components/AppDialogs.vue': {__esModule: true, default: component('test-alerts', () => ({
                reset() {},
                showAlert() {},
                async confirmAction() { return null; },
            }))},
            './components/AuthScreen.vue': {__esModule: true, default: component('test-login', empty)},
            './components/ChatWorkspace.vue': {__esModule: true, default: component('test-chat', () => ({
                async loadConversations() { calls.push('conversations'); },
                reset() { calls.push('reset-chat'); }
            }), props => [String(props.ready), props.profile?.avatar_url, props.persona?.BOT_AVATAR, props.shortcut].join('|'))},
            './composables/useMusicPlayer.ts': {
                useMusicPlayer: () => ({
                    reset() {},
                }),
            },
            './components/ProfileDialog.vue': {__esModule: true, default: component('test-profile', emit => ({
                async load() { calls.push('profile'); emit('profile-change', profile); },
                reset() {}
            }))},
            './components/SettingsDialog.vue': {__esModule: true, default: component('test-settings', emit => ({
                async load() { calls.push('settings'); emit('preferences-change', savedPreferences); },
                openMemory(note) { calls.push(['memory', note]); },
                ...panel('settings'),
            }))},
            './composables/useSession.ts': {useSession(options) {
                handlers = options;
                return {user, starting, sessionHidden: ref(false), loggingOut: ref(false), busy: ref(false)};
            }},
            './ts/api.ts': {
                AuthRequiredError: class extends Error {},
                CancelledRequestError: class extends Error {},
                getRequestGeneration: () => generation,
                async personaAPI() { calls.push('persona'); return loadPersona(); }
            }
        }
    });
    t.after(() => {
        app.unmount();
        if (originalDocument === undefined) delete globalThis.document;
        else globalThis.document = originalDocument;
        if (originalStorage === undefined) delete globalThis.localStorage;
        else globalThis.localStorage = originalStorage;
    });
    return {
        ...app, document, calls, storageAccesses: () => storageAccesses,
        login() { user.value = account; generation++; return handlers.onAuthenticated(account); },
        logout() { user.value = null; generation++; handlers.onSignedOut(); }
    };
}

test('only exact panel commands open a dialog locally and effects still work', async t => {
    const app = startupHarness(t);
    await app.login();
    await nextTick();
    app.calls.length = 0;
    const handle = app.element('test-chat').props['handle-command'];
    for (const text of ['/歌单', '/工具', '/用量', '/设置', '/烟花']) assert.equal(handle(text), true, text);
    for (const text of ['/设置 帮助', '/管理员', '/未知']) assert.equal(handle(text), false, text);
    assert.deepEqual(app.calls, ['music', 'tools', 'usage', 'settings']);
});

test('the memory command opens a local draft and leaves ordinary chat alone', async t => {
    const app = startupHarness(t);
    await app.login();
    await nextTick();
    app.calls.length = 0;
    const handle = app.element('test-chat').props['handle-command'];
    assert.equal(handle('/记住'), true);
    assert.equal(handle('/记住  我喜欢面食'), true);
    assert.equal(handle('/记住：不吃辣'), true);
    assert.equal(handle('/记住我'), false);
    assert.equal(handle('记住这个例子'), false);
    assert.deepEqual(app.calls, [['memory', ''], ['memory', '我喜欢面食'], ['memory', '不吃辣']]);
});

test('an account can disable local slash commands without disabling spoken effects', async t => {
    const app = startupHarness(t, undefined, {...preferences, quick_commands: false});
    await app.login();
    await nextTick();
    const chat = app.element('test-chat').props;
    assert.equal(chat['quick-commands'], false);
    assert.equal(chat['handle-command']('/歌单'), false);
    assert.equal(chat['handle-command']('/记住 我喜欢面食'), false);
    assert.equal(chat['handle-command']('/烟花'), false);
    assert.equal(chat['handle-command']('小晚，放烟花'), true);
    app.logout();
    await nextTick();
    assert.equal(app.element('test-chat').props['quick-commands'], true);
});

test('startup loads profile before persona and applies server preferences without browser storage', async t => {
    const app = startupHarness(t);
    assert.equal(app.element('app-shell').props.hidden, true);
    await app.login();
    await nextTick();
    assert.deepEqual(app.calls, ['profile', 'persona', 'settings', 'conversations']);
    assert.equal(app.element('test-menu').text, 'Saved nickname');
    assert.equal(app.element('test-chat').text, 'true|/avatars/system/fox.png|/avatars/xiaowan.png|ctrl_enter');
    assert.equal(app.document.title, '小晚');
    assert.equal(app.document.documentElement.className, 'theme3');
    assert.equal(app.element('app-shell').props['data-chat-font-size'], 'large');
    assert.equal(app.storageAccesses(), 0);
});

test('signout clears account data and ignores a late persona response', async t => {
    let resolvePersona;
    const app = startupHarness(t, () => new Promise(resolve => { resolvePersona = resolve; }));
    const login = app.login();
    await nextTick();
    assert.equal(app.element('test-menu').text, 'Saved nickname');
    app.logout();
    resolvePersona(persona);
    await login;
    await nextTick();
    assert.deepEqual(app.calls, ['profile', 'persona', 'reset-chat']);
    assert.equal(app.element('app-shell').props.hidden, true);
    assert.equal(app.element('test-menu').text, '');
    assert.equal(app.element('test-chat').text, 'false|||enter');
    assert.equal(app.document.documentElement.className, 'theme0');
    assert.equal(app.element('app-shell').props['data-chat-font-size'], 'standard');
});

test('the dark theme applies on login and resets to default light on signout', async t => {
    const app = startupHarness(t, async () => persona, {...preferences, theme: 'theme4'});
    await app.login();
    await nextTick();
    assert.equal(app.document.documentElement.className, 'theme4');
    app.logout();
    assert.equal(app.document.documentElement.className, 'theme0');
});
