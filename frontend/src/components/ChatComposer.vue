<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import {memoryCommand, memoryDraftFor, panelCommands} from '../ts/account_menu.ts';
import {effectCommands} from '../ts/scenes.ts';
import {shouldSendMessage} from '../ts/preferences.ts';
import type {Preferences} from '../ts/preferences.ts';

const props = withDefaults(defineProps<{
    locked: boolean;
    quickCommands?: boolean;
    cancellable?: boolean;
    quote?: {speaker: string; text: string} | null;
    shortcut: Preferences['send_shortcut'];
}>(), {
    cancellable: false,
    quickCommands: true,
    quote: null,
});
const emit = defineEmits<{send: []; cancel: []; 'clear-quote': []}>();
const draft = defineModel<string>({required: true});

const input = ref<HTMLTextAreaElement | null>(null);
const expanded = ref(false);
const overflow = ref(false);
const composing = ref(false);
const toggleLabel = computed(() => expanded.value ? '收起输入框' : '展开输入框');
let observer: ResizeObserver | undefined;

const commands = [...effectCommands, memoryCommand, ...panelCommands];
const commandList = ref<HTMLElement | null>(null);
const suggest = ref(false);
const selected = ref(0);
const matches = computed(() => {
    if (!props.quickCommands || !suggest.value || props.locked || props.quote || composing.value ||
        !draft.value.startsWith('/')) return [];
    return commands.filter(item => item.command.startsWith(draft.value));
});
const activeCommand = computed(() => matches.value[selected.value]);
const isMemoryCommand = computed(() => props.quickCommands && !props.quote && memoryDraftFor(draft.value.trim()) !== null);

function showSuggestions() {
    suggest.value = true;
    selected.value = 0;
}

function onInput() {
    showSuggestions();
    if (composing.value) measureOverflow();
}

function measureOverflow() {
    const element = input.value;
    overflow.value = Boolean(element && element.value && element.scrollHeight > element.clientHeight);
}

watch(draft, value => {
    if (!value) expanded.value = false;
    void nextTick(measureOverflow);
});

function focus() {
    input.value?.focus({preventScroll: true});
}

function setExpanded(value: boolean) {
    expanded.value = value;
    focus();
    void nextTick(measureOverflow);
}

function preserveInputFocus(event: PointerEvent) {
    if (event.button === 0 && document.activeElement === input.value) event.preventDefault();
}

function send(command = activeCommand.value) {
    if (composing.value || props.locked) return;
    if (command) {
        suggest.value = false;
        // 补全后走同一个发送入口，沿用本地指令识别和草稿清理。
        draft.value = command.command;
    }
    emit('send');
}

function onPrimaryAction() {
    if (props.cancellable) emit('cancel');
    else send();
}

function onInputKey(event: KeyboardEvent) {
    if (composing.value || event.isComposing || event.keyCode === 229) return;
    if (matches.value.length && !event.shiftKey && !event.altKey && !event.ctrlKey && !event.metaKey &&
        (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
        event.preventDefault();
        const count = matches.value.length;
        const step = event.key === 'ArrowDown' ? 1 : -1;
        selected.value = (selected.value + step + count) % count;
        commandList.value?.children[selected.value]?.scrollIntoView?.({block: 'nearest'});
        return;
    }
    if (!shouldSendMessage(event, props.shortcut)) return;
    event.preventDefault();
    send();
}

function onEscape(event: KeyboardEvent) {
    if (composing.value || event.isComposing || event.keyCode === 229) {
        event.stopPropagation();
        return;
    }
    if (matches.value.length) {
        event.preventDefault();
        event.stopPropagation();
        suggest.value = false;
        return;
    }
    if (expanded.value) {
        event.preventDefault();
        event.stopPropagation();
        setExpanded(false);
        return;
    }
    if (props.quote) {
        event.preventDefault();
        event.stopPropagation();
        emit('clear-quote');
    }
}

onMounted(() => {
    if (input.value) {
        observer = new ResizeObserver(measureOverflow);
        observer.observe(input.value);
    }
    measureOverflow();
});
onBeforeUnmount(() => observer?.disconnect());
defineExpose({focus});
</script>

<template>
    <div v-if="quote" id="chat-quote-bar" role="region" aria-label="引用消息">
        <span class="chat-quote-text" :title="`${quote.speaker}：${quote.text}`">
            <strong>引用 {{ quote.speaker }}：</strong>{{ quote.text }}
        </span>
        <button id="chat-quote-clear" type="button" aria-label="取消引用" title="取消引用"
            @pointerdown="preserveInputFocus" @click="emit('clear-quote')">×</button>
    </div>
    <div id="inputArea">
        <div v-if="matches.length" class="command-menu" @pointerdown.prevent>
            <div class="command-heading" aria-hidden="true">快捷指令</div>
            <div id="chat-commands" ref="commandList" role="listbox" aria-label="快捷指令">
                <div v-for="(item, index) in matches" :id="`command-${item.key}`" :key="item.key"
                    role="option" :aria-selected="selected === index"
                    @pointermove="$event.pointerType === 'mouse' && (selected = index)" @click="send(item)">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"
                        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="item.icon" /></svg>
                    <span class="command-name">{{ item.command }}</span>
                    <span class="command-label">{{ item.hint }}</span>
                </div>
            </div>
        </div>
        <div id="chat-composer" :class="{'is-expanded': expanded}" @keydown.esc="onEscape">
            <textarea id="userInput" ref="input" v-model="draft" autocomplete="off" rows="1"
                aria-label="聊天消息" :placeholder="quickCommands ? '输入消息，按 / 查看指令' : '说点什么吧~'" @keydown="onInputKey"
                :aria-autocomplete="quickCommands ? 'list' : undefined" :aria-controls="matches.length ? 'chat-commands' : undefined"
                :aria-activedescendant="activeCommand ? `command-${activeCommand.key}` : undefined"
                @focus="showSuggestions" @blur="suggest = false"
                @compositionstart="composing = true" @compositionend="composing = false"
                @change="composing = false" @input="onInput"></textarea>
            <button id="chat-input-toggle" type="button" :aria-label="toggleLabel" aria-controls="userInput"
                :aria-expanded="expanded" :title="toggleLabel" :hidden="!expanded && !overflow"
                @pointerdown="preserveInputFocus" @click="setExpanded(!expanded)"></button>
        </div>
        <button id="chat-submit-btn" class="sendbtn" :class="{'is-stop': cancellable}" type="button"
            :disabled="locked && !cancellable" :aria-label="cancellable ? '停止生成' : undefined"
            @pointerdown="activeCommand && preserveInputFocus($event)"
            @click="onPrimaryAction">
            {{ cancellable ? '停止' : locked ? '等待中' : activeCommand || isMemoryCommand ? '执行' : '发送' }}
        </button>
    </div>
</template>
