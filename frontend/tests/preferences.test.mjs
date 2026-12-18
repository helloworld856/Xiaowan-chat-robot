import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import ts from 'typescript';
import {mountComponent, nextTick} from './vue-harness.mjs';

const sourcePath = new URL('../src/ts/preferences.ts', import.meta.url);
let prefs;
try {
    const source = fs.readFileSync(sourcePath, 'utf8');
    const compiled = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext}}).outputText;
    prefs = await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'));
} catch (error) {
    prefs = {loadError: error};
}

test('Enter sends, Shift+Enter and IME confirmation preserve input', () => {
    assert.equal(typeof prefs.shouldSendMessage, 'function', 'keyboard preferences not implemented');
    const enter = {key: 'Enter', shiftKey: false, ctrlKey: false, metaKey: false, altKey: false, isComposing: false, keyCode: 13};
    assert.equal(prefs.shouldSendMessage(enter, 'enter'), true);
    assert.equal(prefs.shouldSendMessage({...enter, shiftKey: true}, 'enter'), false);
    assert.equal(prefs.shouldSendMessage({...enter, isComposing: true}, 'enter'), false);
    assert.equal(prefs.shouldSendMessage({...enter, keyCode: 229}, 'enter'), false);
    assert.equal(prefs.shouldSendMessage({...enter, key: 'a'}, 'enter'), false);
});

test('Ctrl+Enter mode leaves ordinary Enter for newlines', () => {
    assert.equal(typeof prefs.shouldSendMessage, 'function');
    const enter = {key: 'Enter', shiftKey: false, ctrlKey: false, metaKey: false, altKey: false, isComposing: false, keyCode: 13};
    assert.equal(prefs.shouldSendMessage(enter, 'ctrl_enter'), false);
    assert.equal(prefs.shouldSendMessage({...enter, ctrlKey: true}, 'ctrl_enter'), true);
    assert.equal(prefs.shouldSendMessage({...enter, metaKey: true}, 'ctrl_enter'), true);
    assert.equal(prefs.shouldSendMessage({...enter, ctrlKey: true, shiftKey: true}, 'ctrl_enter'), false);
});

function commandComposer(t, options = {}) {
    const original = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class { observe() {} disconnect() {} };
    const sent = [];
    let draft = '';
    const app = mountComponent(new URL('../src/components/ChatComposer.vue', import.meta.url), {
        imports: {'../ts/preferences.ts': prefs},
        props: {
            locked: false, shortcut: 'enter', modelValue: '', ...options,
            'onUpdate:modelValue': value => { draft = value; app.update({modelValue: value}); },
            onSend: () => sent.push(draft),
        },
    });
    t.after(() => {
        app.unmount();
        if (original === undefined) delete globalThis.ResizeObserver;
        else globalThis.ResizeObserver = original;
    });
    const input = app.element('userInput');
    input.dispatchEvent = event => app.act('userInput', event.type);
    app.act('userInput', 'focus');
    const key = (key, modifiers = {}) => app.act('userInput', 'keydown', {key, ...modifiers});
    const type = async text => { app.input('userInput', text); await nextTick(); };
    return {app, input, key, sent, type};
}

test('disabling quick commands hides suggestions and keeps slash text unchanged', async t => {
    const {app, input, type, key, sent} = commandComposer(t);
    await type('/歌');
    assert.ok(input.props['aria-activedescendant']);
    app.update({quickCommands: false});
    await nextTick();
    assert.doesNotMatch(input.props.placeholder, /指令/);
    assert.equal(input.props['aria-activedescendant'], undefined);
    await type('/');
    assert.equal(app.element('chat-submit-btn').text.trim(), '发送');
    key('Enter');
    assert.deepEqual(sent, ['/']);
    app.update({quickCommands: true});
    await type('/歌');
    key('Enter');
    assert.deepEqual(sent, ['/', '/歌单']);
});

test('slash offers effects and common actions, arrows select a command and Enter sends the full command', async t => {
    const {app, input, type, key, sent} = commandComposer(t);
    await type('/');
    for (const name of ['/烟花', '/撒花', '/流星雨', '/比心', '/记住', '/歌单', '/工具', '/用量', '/设置']) {
        assert.ok(app.element('inputArea').text.includes(name), 'missing ' + name);
    }
    key('ArrowDown');
    await nextTick();
    assert.match(app.element(input.props['aria-activedescendant']).text, /\/撒花/);
    key('Enter');
    await nextTick();
    assert.deepEqual(sent, ['/撒花']);
    assert.equal(input.props['aria-activedescendant'], undefined);
});

test('filtering resets the selection and tapping an option sends it immediately', async t => {
    const {app, input, type, key, sent} = commandComposer(t);
    await type('/');
    key('ArrowUp');
    await nextTick();
    assert.match(app.element(input.props['aria-activedescendant']).text, /\/设置/);
    await type('/流');
    assert.doesNotMatch(app.element('inputArea').text, /\/烟花/);
    const id = input.props['aria-activedescendant'];
    assert.match(app.element(id).text, /\/流星雨/);
    app.act(id);
    await nextTick();
    assert.deepEqual(sent, ['/流星雨']);
});

test('Escape and blur dismiss suggestions without losing the draft or intercepting normal messages', async t => {
    const {app, input, type, key, sent} = commandComposer(t);
    await type('/设');
    assert.match(app.element('inputArea').text, /\/设置/);
    app.act('chat-composer', 'keydown', {key: 'Escape'});
    await nextTick();
    assert.equal(input.value, '/设');
    assert.equal(input.props['aria-activedescendant'], undefined);
    await type('/工');
    app.act('userInput', 'blur');
    await nextTick();
    assert.equal(input.props['aria-activedescendant'], undefined);
    app.act('userInput', 'focus');
    const messages = ['/usr/bin', '示例 /设置', '/烟花 帮我解释', '/歌单\n第二行'];
    for (const text of messages) {
        await type(text);
        assert.equal(input.props['aria-activedescendant'], undefined);
        key('Enter');
    }
    assert.deepEqual(sent, messages);
});

test('command selection respects IME, the send shortcut, quotes and the stop button', async t => {
    const {app, input, type, key, sent} = commandComposer(t, {shortcut: 'ctrl_enter'});
    await type('/');
    app.act('userInput', 'compositionstart');
    await type('/ge');
    key('Enter', {ctrlKey: true});
    assert.equal(input.props['aria-activedescendant'], undefined);
    await type('/歌');
    app.act('userInput', 'compositionend');
    await nextTick();
    key('Enter', {ctrlKey: true, keyCode: 229});
    key('Enter', {shiftKey: true});
    key('Enter');
    assert.deepEqual(sent, []);
    key('Enter', {ctrlKey: true});
    assert.deepEqual(sent, ['/歌单']);
    app.update({quote: {speaker: '小晚', text: 'hi'}});
    await type('/歌');
    assert.equal(input.props['aria-activedescendant'], undefined);
    key('Enter', {ctrlKey: true});
    assert.deepEqual(sent, ['/歌单', '/歌']);
    app.update({quote: null, locked: true, cancellable: true});
    await type('/');
    assert.equal(input.props['aria-activedescendant'], undefined);
    assert.equal(app.element('chat-submit-btn').text.trim(), '停止');
});

test('the composer keeps unfinished IME text in the input until it is committed', async () => {
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class { observe() {} disconnect() {} };
    let app;
    try {
        let draft = '你好';
        const sent = [];
        app = mountComponent(new URL('../src/components/ChatComposer.vue', import.meta.url), {
            imports: {'../ts/preferences.ts': prefs},
            props: {
                locked: false, shortcut: 'enter', modelValue: draft,
                'onUpdate:modelValue': value => {
                    draft = value;
                    app.update({modelValue: value});
                },
                onSend: () => sent.push(draft)
            }
        });
        const input = app.element('userInput');
        input.dispatchEvent = event => app.act('userInput', event.type);
        input.clientHeight = 24;
        input.scrollHeight = 48;
        const toggle = app.element('chat-input-toggle');
        const sendButton = app.element('inputArea').children.find(child => child.tag === 'button');
        const pressEnter = () => app.act('userInput', 'keydown', {
            key: 'Enter', keyCode: 13, isComposing: false
        });
        app.act('userInput', 'compositionstart');
        app.input('userInput', '你好，小晚');
        await nextTick();
        assert.equal(toggle.props.hidden, false, 'unfinished text can overflow the collapsed input');
        app.act('chat-input-toggle');
        await nextTick();
        let escapeBubbled = true;
        app.act('chat-composer', 'keydown', {
            key: 'Escape', keyCode: 27, isComposing: false,
            stopPropagation() { escapeBubbled = false; }
        });
        assert.equal(escapeBubbled, false, 'Escape handled by the IME should stay inside the composer');
        assert.equal(toggle.props['aria-expanded'], true);
        pressEnter();
        sendButton.props.onClick();
        assert.deepEqual(sent, []);
        assert.equal(input.value, '你好，小晚');

        app.act('userInput', 'compositionend');
        await nextTick();
        pressEnter();
        assert.deepEqual(sent, ['你好，小晚']);
    } finally {
        app?.unmount();
        if (originalResizeObserver === undefined) delete globalThis.ResizeObserver;
        else globalThis.ResizeObserver = originalResizeObserver;
    }
});
