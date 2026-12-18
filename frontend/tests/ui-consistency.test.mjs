import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {ref} from 'vue';
import {compileModule, mountComponent, nextTick} from './vue-harness.mjs';

const components = new URL('../src/components/', import.meta.url);
const dialogs = compileModule(readFileSync(new URL('../ts/dialogs.ts', components), 'utf8'));

test('queued alerts keep the title, icon and text together across dismissal', async t => {
    const view = mountComponent(new URL('AppDialogs.vue', components), {imports: {'../ts/dialogs.ts': dialogs}});
    t.after(view.unmount);
    const entries = [
        ['validation', '请检查输入', '请输入昵称'],
        ['success', '操作成功', '个人资料已保存。'],
        ['error', '操作未完成', '请求超时，请稍后重试'],
        ['warning', '请注意', '本轮对话未保存'],
        [undefined, '提示', '第一行\n第二行'],
    ];
    for (const [kind, , message] of entries) view.session.showAlert(message, kind);
    for (const [kind, title, message] of entries) {
        await nextTick();
        const heading = view.element('alert-window-title');
        assert.equal(heading.text, title);
        assert.equal(heading.children[0].props['data-kind'], kind ?? 'info');
        assert.equal(view.element('alert-window-message').text, message);
        await view.act('alert-window-container', 'cancel');
    }
    assert.equal(view.element('alert-window-container').open, false);
});

test('alert actions stay with their message, run once after closing and never run after reset', async t => {
    const view = mountComponent(new URL('AppDialogs.vue', components), {imports: {'../ts/dialogs.ts': dialogs}});
    t.after(view.unmount);
    const events = [];
    const action = {
        label: '重试',
        run: () => events.push(['retry', view.element('alert-window-container').open]),
        cancel: () => events.push(['cancel']),
    };
    view.session.showAlert('读取失败', 'error', action);
    view.session.showAlert('已保存', 'success');
    await nextTick();
    assert.equal(view.element('alert-window-action').text, '重试');
    assert.equal(view.element('alert-window-dismiss').text, '取消');
    await Promise.all([view.act('alert-window-action'), view.act('alert-window-action')]);
    await nextTick();
    assert.deepEqual(events, [['retry', false]]);
    assert.equal(view.element('alert-window-message').text, '已保存');
    assert.equal(view.element('alert-window-dismiss').text, '确定');
    assert.throws(() => view.element('alert-window-action'), /missing element/);
    await view.act('alert-window-dismiss');
    view.session.showAlert('读取失败', 'error', action);
    await nextTick();
    await view.act('alert-window-container', 'cancel');
    assert.deepEqual(events, [['retry', false], ['cancel']]);
    view.session.showAlert('读取失败', 'error', action);
    await nextTick();
    const closing = view.act('alert-window-action');
    view.session.reset();
    await closing;
    assert.deepEqual(events, [['retry', false], ['cancel']]);
});

test('password confirmation keeps its controls and uses a distinct destructive action', async t => {
    const view = mountComponent(new URL('AppDialogs.vue', components), {imports: {'../ts/dialogs.ts': dialogs}});
    t.after(view.unmount);
    const result = view.session.confirmAction({
        title: '注销账户', description: '记录无法恢复', action: '注销', password: true, destructive: true,
    });
    await nextTick();
    assert.match(view.element('data-confirm-submit').props.class, /ui-destructive/);
    assert.equal(view.element('data-confirm-cancel').props.autofocus, '');
    view.act('data-confirm-form', 'submit');
    await nextTick();
    assert.equal(view.element('alert-window-title').text, '请检查输入');
    await view.act('alert-window-container', 'cancel');
    assert.equal(view.element('data-confirm-dialog').open, true);
    view.act('data-confirm-cancel');
    assert.equal(await result, null);
});

test('playlist edits survive backdrop clicks and cancellation during a save', async t => {
    let rejectSave;
    const alerts = [];
    const player = {currentTrack: ref(null), playlistRequest: ref(null), notice: ref('')};
    const view = mountComponent(new URL('MusicCenter.vue', components), {
        imports: {
            '../ts/dialogs.ts': dialogs,
            '../ts/music.ts': {},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => player},
            '../ts/playlists.ts': {
                listPlaylists: async () => [],
                savePlaylist: () => new Promise((_, reject) => { rejectSave = reject; }),
            },
        },
        props: {showAlert: (...args) => alerts.push(args), confirmAction: async () => null},
    });
    t.after(view.unmount);
    const opening = view.session.open();
    await nextTick();
    assert.equal(view.element('music-close').props.disabled, false);
    await opening;
    view.act('playlist-new');
    await nextTick();
    view.input('playlist-title', '周末');
    view.act('music-dialog');
    await nextTick();
    assert.equal(view.element('music-dialog').open, true);
    assert.equal(view.element('playlist-title').value, '周末');
    assert.equal(view.element('music-close').props['aria-label'], '关闭新建歌单');
    const saving = view.act('playlist-save');
    await nextTick();
    assert.equal(view.element('music-close').props.disabled, true);
    view.act('music-dialog', 'cancel');
    assert.equal(view.element('music-dialog').open, true);
    rejectSave(new Error('保存失败'));
    await saving;
    await nextTick();
    assert.deepEqual(alerts, [['保存失败', 'error']]);
    assert.equal(view.element('playlist-title').value, '周末');
    assert.equal(view.element('music-close').props.disabled, false);
    view.act('music-close');
    assert.equal(view.element('music-dialog').open, false);
});

test('both message sides share copy feedback and the quote lock', () => {
    for (const bubbleId of ['chat-user-1', 'chat-reply-1']) {
        const events = [];
        const view = mountComponent(new URL('MessageActions.vue', components), {
            props: {bubbleId, label: '操作', copied: false, locked: false,
                onCopy: () => events.push('copy'), onQuote: () => events.push('quote')},
        });
        view.act(bubbleId + '-copy');
        view.act(bubbleId + '-quote');
        assert.deepEqual(events, ['copy', 'quote']);
        view.update({copied: true, locked: true});
        assert.equal(view.element(bubbleId + '-copy').text, '已复制');
        assert.equal(view.element(bubbleId + '-quote').props.disabled, true);
        view.unmount();
    }
});

test('resizing to a phone closes the drawer and keeps the desktop preference separate', async t => {
    const previous = {window: globalThis.window, matchMedia: globalThis.matchMedia};
    const viewport = Object.assign(new EventTarget(), {matches: false});
    globalThis.window = new EventTarget();
    globalThis.matchMedia = () => viewport;
    let view;
    t.after(() => {
        view?.unmount();
        for (const [key, value] of Object.entries(previous)) {
            if (value === undefined) delete globalThis[key];
            else globalThis[key] = value;
        }
    });
    const stub = {__esModule: true, default: {render: () => null}};
    view = mountComponent(new URL('ChatWorkspace.vue', components), {
        imports: {
            './ChatComposer.vue': stub, './ChatMessagePart.vue': stub,
            '../ts/chat_format.ts': {},
            '../composables/useMusicPlayer.ts': {useMusicPlayer: () => ({})},
            '../composables/useChat.ts': {useChat: () => ({
                currentConversationId: ref(null), turns: ref([]), conversations: ref([]), draft: ref(''),
                busy: ref(false), isTyping: ref(false), loadingConversation: ref(false), reset() {},
            })},
        },
        props: {ready: true, shortcut: 'enter', profile: null, persona: null, clearingHistory: false, showAlert() {}},
    });
    const resize = async matches => {
        viewport.matches = matches;
        viewport.dispatchEvent(Object.assign(new Event('change'), {matches}));
        await nextTick();
    };
    const toggle = view.element('sidebar-toggle');
    const main = view.element('chat-container').parent;
    assert.equal(toggle.props['aria-expanded'], true);
    await resize(true);
    assert.equal(toggle.props['aria-expanded'], false);
    view.act('sidebar-toggle');
    await nextTick();
    assert.equal(main.props.inert, true);
    globalThis.window.dispatchEvent(Object.assign(new Event('keydown'), {key: 'Escape'}));
    await nextTick();
    assert.equal(main.props.inert, false);
    assert.equal(toggle.focused, true);
    await resize(false);
    assert.equal(toggle.props['aria-expanded'], true);
    view.act('sidebar-toggle');
    await resize(true);
    await resize(false);
    assert.equal(toggle.props['aria-expanded'], false);
});
