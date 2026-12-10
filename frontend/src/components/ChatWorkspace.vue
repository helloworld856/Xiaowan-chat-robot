<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref} from 'vue';
import ChatComposer from './ChatComposer.vue';
import MusicCard from './MusicCard.vue';
import {useChat} from '../composables/useChat.ts';
import {useMusicPlayer} from '../composables/useMusicPlayer.ts';
import type {ProfileInfo} from '../ts/api.ts';
import {formatChatTimestamp, parseQuotedMessage, shouldShowTimeDivider} from '../ts/chat_format.ts';
import type {ConfirmOptions} from '../ts/dialogs.ts';
import type {Conversation, PersonaInfo, ToolPart} from '../ts/global_config.ts';
import {renderMarkdown} from '../ts/markdown.ts';
import {parseMusicToolPayload} from '../ts/music.ts';
import type {MusicPayload} from '../ts/music.ts';
import type {Preferences} from '../ts/preferences.ts';

const props = defineProps<{
    ready: boolean;
    shortcut: Preferences['send_shortcut'];
    profile: ProfileInfo | null;
    persona: PersonaInfo | null;
    clearingHistory: boolean;
    showAlert: (message: string) => void;
    confirmAction?: (options: ConfirmOptions) => Promise<string | null>;
}>();
const emit = defineEmits<{'busy-change': [busy: boolean]}>();

function isNarrowViewport(): boolean {
    if (typeof globalThis.matchMedia !== 'function') return false;
    return globalThis.matchMedia('(max-width: 900px)').matches;
}

const chatBox = ref<HTMLDivElement | null>(null);
const composerDock = ref<HTMLDivElement | null>(null);
const composer = ref<InstanceType<typeof ChatComposer> | null>(null);
const sidebarToggle = ref<HTMLButtonElement | null>(null);
const sidebarOpen = ref(!isNarrowViewport());
const search = ref('');
const editingId = ref<number | null>(null);
const editingTitle = ref('');
const renamingBusy = ref(false);
const activeBubble = ref('');
const copiedBubble = ref('');
const showBottomButton = ref(false);
const viewRevision = ref(0);
const composerRevision = ref(0);

let copiedTimer: ReturnType<typeof setTimeout> | undefined;
const codeCopyTimers = new Map<HTMLElement, ReturnType<typeof setTimeout>>();
let observer: ResizeObserver | undefined;
let scrollingToBottom = false;

const musicPlayer = useMusicPlayer();

const chatState = useChat({
    canSend: () => props.ready && !props.clearingHistory,
    showAlert: message => props.showAlert(message),
    confirmAction: options => props.confirmAction ? props.confirmAction(options) : Promise.resolve(''),
    onBusyChange: value => emit('busy-change', value),
    onMusicAction: command => musicPlayer.applyMusicAction(command),
    scrollAfterRender,
});

function musicPayloadFor(part: ToolPart): MusicPayload | null {
    if (part.status !== 'ok' || !part.output) return null;
    return parseMusicToolPayload(part.output);
}

const {
    conversations,
    currentConversationId,
    loadingConversation,
    turns,
    busy,
    isTyping,
    draft,
    sendMessage,
    activateFailure,
    loadConversations,
    startNewConversation,
    selectConversation,
    renameConversation,
    deleteConversation,
    clearHistory: clearChatEntries,
    reset: resetChat,
} = chatState;
const quote = chatState.quote ?? ref(null);
const cancellable = chatState.cancellable ?? ref(false);
const deletingConversation = chatState.deletingConversation ?? ref(false);

const locked = computed(() =>
    busy.value || loadingConversation.value || deletingConversation.value || !props.ready || props.clearingHistory
);
const navLocked = computed(() =>
    busy.value || loadingConversation.value || deletingConversation.value || !props.ready || props.clearingHistory
);
const userAvatar = computed(() => props.profile?.avatar_url || props.persona?.USER_AVATAR || undefined);
const userName = computed(() => props.profile?.nickname || '你');
const botName = computed(() => props.persona?.BOT_NAME || '小晚');
const botAvatar = computed(() => props.persona?.BOT_AVATAR || undefined);
const query = computed(() => search.value.trim().toLocaleLowerCase());

const filteredConversations = computed(() => {
    const needle = query.value;
    if (!needle) return conversations.value;
    return conversations.value.filter(item => item.title.toLocaleLowerCase().includes(needle));
});

function userBubbleId(id: string) { return `chat-user-${id}`; }
function replyCardId(id: string) { return `chat-reply-${id}`; }

const timeline = computed(() => {
    let previousAt: number | null | undefined;
    return turns.value.map(turn => {
        const showDivider = shouldShowTimeDivider(turn.createdAt, previousAt);
        const divider = showDivider && typeof turn.createdAt === 'number'
            ? formatChatTimestamp(turn.createdAt)
            : null;
        if (typeof turn.createdAt === 'number' && Number.isFinite(turn.createdAt)) {
            previousAt = turn.createdAt;
        }
        return {
            turn,
            divider,
            parsedUser: parseQuotedMessage(turn.user),
        };
    });
});

function formatToolStatus(status: ToolPart['status']): string {
    if (status === 'running') return '运行中';
    if (status === 'ok') return '已完成';
    return '失败';
}

function formatToolArgs(args: Record<string, unknown>): string {
    try {
        return JSON.stringify(args ?? {}, null, 2);
    } catch {
        return '{}';
    }
}

function prefersInstantScroll(): boolean {
    if (typeof globalThis.matchMedia !== 'function') return true;
    return globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function isNearBottom(distance: number) {
    const box = chatBox.value;
    return !box || box.scrollTop + box.clientHeight >= box.scrollHeight - distance;
}

function updateBottomButton() {
    if (isNearBottom(2)) scrollingToBottom = false;
    showBottomButton.value = !isNearBottom(120);
}

function stopAutoScroll() {
    scrollingToBottom = false;
}

function scrollToBottom() {
    const box = chatBox.value;
    if (!box || typeof box.scrollTo !== 'function') return;
    scrollingToBottom = !isNearBottom(2);
    box.scrollTo({top: box.scrollHeight, behavior: prefersInstantScroll() ? 'instant' : 'smooth'});
    showBottomButton.value = false;
}

function scrollAfterRender(forceBottom: boolean) {
    // 在 Vue 更新消息前记录用户的位置，浏览旧消息时不跟随新回复。
    const follow = forceBottom || scrollingToBottom || isNearBottom(2);
    const revision = viewRevision.value;
    void nextTick(() => {
        if (revision !== viewRevision.value) return;
        if (follow) scrollToBottom();
        else updateBottomButton();
    });
}

function clearCopiedState() {
    clearTimeout(copiedTimer);
    copiedTimer = undefined;
    copiedBubble.value = '';
}

function clearCodeCopyTimers() {
    for (const [button, timer] of codeCopyTimers) {
        clearTimeout(timer);
        button.textContent = '复制代码';
        button.removeAttribute?.('data-copied');
    }
    codeCopyTimers.clear();
}

async function writeClipboard(text: string): Promise<boolean> {
    let copied = false;
    try {
        if (globalThis.navigator?.clipboard?.writeText) {
            await globalThis.navigator.clipboard.writeText(text);
            copied = true;
        }
    } catch {
        copied = false;
    }
    if (!copied && typeof document !== 'undefined' && typeof document.createElement === 'function') {
        try {
            const area = document.createElement('textarea');
            area.value = text;
            area.setAttribute('readonly', '');
            area.className = 'clipboard-fallback-input';
            document.body.appendChild(area);
            area.select();
            copied = document.execCommand('copy');
            area.remove();
        } catch {
            copied = false;
        }
    }
    if (!copied) {
        props.showAlert('复制失败，请手动选中文字复制。');
    }
    return copied;
}

async function copyBubbleText(bubbleId: string, text: string) {
    if (!text) return;
    if (!(await writeClipboard(text))) return;
    clearCopiedState();
    copiedBubble.value = bubbleId;
    copiedTimer = setTimeout(clearCopiedState, 1400);
}

function quoteBubble(speaker: string, text: string) {
    if (!text) return;
    chatState.setQuote?.(speaker, text);
    activeBubble.value = '';
    void nextTick(() => composer.value?.focus?.());
}

function toggleBubbleActions(bubbleId: string) {
    const selection = typeof globalThis.getSelection === 'function' ? globalThis.getSelection()?.toString() : '';
    if (selection) return;
    activeBubble.value = activeBubble.value === bubbleId ? '' : bubbleId;
}

function closestFromTarget(target: EventTarget | null, selector: string): HTMLElement | null {
    if (!target || typeof (target as {closest?: unknown}).closest !== 'function') return null;
    return (target as HTMLElement).closest(selector);
}

async function onChatBoxClick(event: MouseEvent) {
    const copyButton = closestFromTarget(event.target, 'button.md-code-copy');
    if (copyButton) {
        event.stopPropagation();
        const block = copyButton.closest('.md-code-block');
        const codeNode = block?.querySelector('pre code');
        const codeText = codeNode?.textContent ?? '';
        if (await writeClipboard(codeText)) {
            const existingTimer = codeCopyTimers.get(copyButton);
            if (existingTimer) clearTimeout(existingTimer);
            copyButton.textContent = '已复制';
            copyButton.setAttribute('data-copied', 'true');
            const timer = setTimeout(() => {
                copyButton.textContent = '复制代码';
                copyButton.removeAttribute('data-copied');
                codeCopyTimers.delete(copyButton);
            }, 1400);
            codeCopyTimers.set(copyButton, timer);
        }
        return;
    }
    if (!closestFromTarget(event.target, '.bubble-wrap')) {
        activeBubble.value = '';
    }
}

function onAssistantCardClick(event: MouseEvent, cardId: string) {
    if (closestFromTarget(event.target, 'a, button, summary, details')) return;
    toggleBubbleActions(cardId);
}

function maybeCollapseMobileSidebar() {
    if (isNarrowViewport()) sidebarOpen.value = false;
}

function handleNewConversation() {
    if (navLocked.value) return;
    cancelRename();
    if (startNewConversation()) {
        resetViewTransient();
        maybeCollapseMobileSidebar();
        void nextTick(() => composer.value?.focus?.());
    }
}

async function handleSelectConversation(conversationId: number) {
    if (navLocked.value) return;
    cancelRename();
    const switched = await selectConversation(conversationId);
    if (switched) {
        activeBubble.value = '';
        clearCopiedState();
        clearCodeCopyTimers();
        maybeCollapseMobileSidebar();
    }
}

function beginRename(conversation: Conversation) {
    if (navLocked.value) return;
    editingId.value = conversation.id;
    editingTitle.value = conversation.title;
    void nextTick(() => {
        if (typeof document !== 'undefined' && typeof document.getElementById === 'function') {
            const input = document.getElementById(`conv-rename-input-${conversation.id}`) as HTMLInputElement | null;
            input?.focus?.();
            input?.select?.();
        }
    });
}

function cancelRename() {
    if (renamingBusy.value) return;
    editingId.value = null;
    editingTitle.value = '';
}

async function submitRename(conversationId: number) {
    if (renamingBusy.value || editingId.value !== conversationId) return;
    renamingBusy.value = true;
    try {
        const ok = await renameConversation(conversationId, editingTitle.value);
        if (ok) {
            editingId.value = null;
            editingTitle.value = '';
        }
    } finally {
        renamingBusy.value = false;
    }
}

function onRenameKeydown(event: KeyboardEvent, conversationId: number) {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Enter') {
        event.preventDefault();
        void submitRename(conversationId);
    } else if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancelRename();
    }
}

function isAwaitingPostToolReply(turnId: string, parts: readonly {type: string; status?: string}[]): boolean {
    if (!cancellable.value || turns.value[turns.value.length - 1]?.id !== turnId || parts.length === 0) {
        return false;
    }
    const last = parts[parts.length - 1];
    return last.type === 'tool' && last.status !== 'running';
}

async function handleDeleteConversation(conversationId: number) {
    if (navLocked.value) return;
    if (editingId.value === conversationId) cancelRename();
    await deleteConversation(conversationId);
}

function onEscape(event: KeyboardEvent) {
    if (event.defaultPrevented || event.key !== 'Escape' || event.isComposing || event.keyCode === 229) return;
    if (closestFromTarget(event.target, 'dialog[open]')) return;
    if (editingId.value !== null) {
        cancelRename();
        return;
    }
    if (activeBubble.value) {
        activeBubble.value = '';
        return;
    }
    if (sidebarOpen.value && isNarrowViewport()) {
        sidebarOpen.value = false;
        sidebarToggle.value?.focus({preventScroll: true});
    }
}

function resetViewTransient() {
    viewRevision.value++;
    activeBubble.value = '';
    clearCopiedState();
    clearCodeCopyTimers();
    stopAutoScroll();
    showBottomButton.value = false;
}

function clearHistory() {
    clearChatEntries();
    cancelRename();
    search.value = '';
    resetViewTransient();
}

function reset() {
    resetChat();
    cancelRename();
    search.value = '';
    resetViewTransient();
    sidebarOpen.value = !isNarrowViewport();
    // 重建输入框，丢弃尚未写入草稿的输入法文本。
    composerRevision.value++;
}

onMounted(() => {
    window.addEventListener('keydown', onEscape);
    const box = chatBox.value;
    const dock = composerDock.value;
    if (box && dock && typeof ResizeObserver === 'function') {
        observer = new ResizeObserver(changes => {
            const dockSize = changes.find(change => change.target === dock)?.borderBoxSize?.[0];
            if (dockSize && dockSize.blockSize > 0) {
                // 输入栏向上展开时为末条消息留出空间，翻阅历史时保留阅读位置。
                const follow = isNearBottom(2) || scrollingToBottom;
                box.style?.setProperty?.('--composer-height', `${dockSize.blockSize}px`);
                if (follow) box.scrollTo?.({top: box.scrollHeight, behavior: 'instant'});
            }
            updateBottomButton();
        });
        observer.observe(box, {box: 'border-box'});
        observer.observe(dock, {box: 'border-box'});
    }
});

onBeforeUnmount(() => {
    window.removeEventListener('keydown', onEscape);
    observer?.disconnect();
    reset();
});

defineExpose({loadConversations, clearHistory, reset});
</script>

<template>
    <div class="workspace-shell" :class="{'sidebar-open': sidebarOpen}">
        <div id="sidebar-zone" :class="{'is-open': sidebarOpen}">
            <button id="sidebar-toggle" ref="sidebarToggle" class="sidebar-btn" :class="{active: sidebarOpen}"
                type="button" :title="sidebarOpen ? '收起会话列表' : '展开会话列表'"
                :aria-label="sidebarOpen ? '收起会话列表' : '展开会话列表'"
                :aria-expanded="sidebarOpen" aria-controls="conversation-sidebar"
                @click="sidebarOpen = !sidebarOpen">
                <svg class="arrow" viewBox="0 0 512 512" aria-hidden="true">
                    <path d="M233.4 105.4c12.5-12.5 32.8-12.5 45.3 0l192 192c12.5 12.5 12.5 32.8 0 45.3s-32.8 12.5-45.3 0L256 173.3 86.6 342.6c-12.5 12.5-32.8 12.5-45.3 0s-12.5-32.8 0-45.3l192-192z"></path>
                </svg>
            </button>
            <div v-if="sidebarOpen" class="sidebar-backdrop" aria-hidden="true" @click="sidebarOpen = false"></div>
            <aside id="conversation-sidebar" class="sidebar" aria-label="会话列表" :inert="!sidebarOpen">
                <div class="conv-sidebar-layout">
                    <div class="conv-sidebar-top">
                        <button id="new-conversation-btn" type="button" class="new-conv-btn"
                            :disabled="navLocked" @click="handleNewConversation">
                            <span class="new-conv-plus" aria-hidden="true">+</span>
                            <span>新建对话</span>
                        </button>
                        <input :key="viewRevision" id="conversation-search" v-model="search" type="search"
                            aria-label="搜索会话标题" placeholder="搜索会话标题…" autocomplete="off">
                    </div>
                    <div id="conversation-list" class="conv-list" role="list">
                        <p v-if="filteredConversations.length === 0" id="conversation-empty" class="conv-empty">
                            {{ query ? '无匹配会话' : '暂无历史会话' }}
                        </p>
                        <div v-for="conv in filteredConversations" :key="conv.id" :id="`conv-item-${conv.id}`"
                            class="conv-item"
                            :class="{active: currentConversationId === conv.id, 'is-editing': editingId === conv.id}"
                            role="listitem">
                            <div v-if="editingId === conv.id" class="conv-rename-row">
                                <input :id="`conv-rename-input-${conv.id}`" v-model="editingTitle" type="text"
                                    class="conv-rename-input" maxlength="100" aria-label="重命名会话"
                                    :disabled="renamingBusy"
                                    @keydown="onRenameKeydown($event, conv.id)">
                                <button :id="`conv-rename-save-${conv.id}`" type="button" class="conv-icon-btn"
                                    :disabled="renamingBusy" title="保存" aria-label="保存会话标题"
                                    @click.stop="submitRename(conv.id)">✓</button>
                                <button :id="`conv-rename-cancel-${conv.id}`" type="button" class="conv-icon-btn"
                                    :disabled="renamingBusy" title="取消" aria-label="取消重命名"
                                    @click.stop="cancelRename">×</button>
                            </div>
                            <template v-else>
                                <button :id="`conv-select-${conv.id}`" type="button" class="conv-select-btn"
                                    :disabled="navLocked"
                                    :aria-current="currentConversationId === conv.id ? 'true' : undefined"
                                    :title="conv.title"
                                    @click="handleSelectConversation(conv.id)">
                                    <span class="conv-title">{{ conv.title }}</span>
                                </button>
                                <div class="conv-actions">
                                    <button :id="`conv-rename-btn-${conv.id}`" type="button" class="conv-action-btn"
                                        :disabled="navLocked" title="重命名" aria-label="重命名会话"
                                        @click.stop="beginRename(conv)">重命名</button>
                                    <button :id="`conv-delete-btn-${conv.id}`" type="button"
                                        class="conv-action-btn conv-action-danger"
                                        :disabled="navLocked" title="删除" aria-label="删除会话"
                                        @click.stop="handleDeleteConversation(conv.id)">删除</button>
                                </div>
                            </template>
                        </div>
                    </div>
                </div>
            </aside>
        </div>

        <main class="chat-layout" aria-label="Agent 工作台">
            <div id="chat-container">
                <div id="chatBox" ref="chatBox" @scroll.passive="updateBottomButton" @wheel.passive="stopAutoScroll"
                    @pointerdown="stopAutoScroll" @keydown="stopAutoScroll" @click="onChatBoxClick">
                    <div v-if="loadingConversation && turns.length === 0" id="chat-loading-turns"
                        class="chat-empty-state" role="status">
                        <p class="chat-empty-subtitle">正在加载会话…</p>
                    </div>
                    <div v-else-if="turns.length === 0 && !isTyping" id="chat-empty-state" class="chat-empty-state">
                        <div v-if="botAvatar" class="chat-empty-avatar">
                            <img :src="botAvatar" alt="">
                        </div>
                        <h1 id="chat-empty-title" class="chat-empty-title">{{ botName }}</h1>
                        <p class="chat-empty-subtitle">提出你的问题或任务，我可以调用工具、检索信息并输出结构化解答。</p>
                    </div>

                    <template v-for="{turn, divider, parsedUser} in timeline" :key="turn.id">
                        <div v-if="divider" class="chat-time-divider" role="separator" :aria-label="`对话时间 ${divider}`">
                            <span>{{ divider }}</span>
                        </div>

                        <div class="user_message" :data-turn-index="turn.turnIndex">
                            <button v-if="turn.failure" :id="`chat-failed-${turn.id}`" class="chat-send-failed" type="button"
                                :aria-label="turn.failure.retryable ? '发送失败，重试发送' : '发送失败，查看原因'"
                                @click="activateFailure(turn)">!</button>
                            <div class="bubble-wrap user-bubble-wrap"
                                :class="{'actions-visible': activeBubble === userBubbleId(turn.id)}">
                                <div :id="userBubbleId(turn.id)" class="user_bubble"
                                    @click="toggleBubbleActions(userBubbleId(turn.id))">
                                    <div v-if="parsedUser.quote" class="bubble-quote">
                                        <span class="bubble-quote-speaker">{{ parsedUser.quote.speaker }}：</span>{{ parsedUser.quote.text }}
                                    </div>
                                    <span>{{ parsedUser.body }}</span>
                                </div>
                                <div class="bubble-actions user-bubble-actions" role="toolbar" aria-label="消息操作">
                                    <button type="button" class="bubble-action-btn"
                                        @click.stop="copyBubbleText(userBubbleId(turn.id), parsedUser.body)">
                                        {{ copiedBubble === userBubbleId(turn.id) ? '已复制' : '复制' }}
                                    </button>
                                    <button type="button" class="bubble-action-btn" :disabled="locked"
                                        @click.stop="quoteBubble(userName, parsedUser.body)">引用</button>
                                </div>
                            </div>
                            <div class="user_avatar" :title="userName"><img :src="userAvatar" alt="你的头像"></div>
                        </div>

                        <div v-if="turn.parts.length > 0 || turn.streamError" class="assistant_message">
                            <div class="assistant_bag">
                                <div class="assistant_avatar" :title="botName"><img :src="botAvatar" alt="助手头像"></div>
                                <div class="bubble-wrap assistant-bubble-wrap"
                                    :class="{'actions-visible': activeBubble === replyCardId(turn.id)}">
                                    <div :id="replyCardId(turn.id)" class="assistant_card"
                                        @click="onAssistantCardClick($event, replyCardId(turn.id))">
                                        <template v-for="(part, partIndex) in turn.parts"
                                            :key="part.type === 'tool' ? `tool-${part.id}` : `text-${partIndex}`">
                                            <div v-if="part.type === 'text'"
                                                :id="`${replyCardId(turn.id)}-part-${partIndex}`"
                                                class="assistant-markdown md-body"
                                                v-html="renderMarkdown(part.text)"></div>
                                            <template v-else>
                                                <details :id="`tool-card-${turn.id}-${part.id}`"
                                                    class="tool-card" :data-status="part.status">
                                                    <summary class="tool-card-summary">
                                                        <span class="tool-card-chevron" aria-hidden="true"></span>
                                                        <span class="tool-card-title">调用工具 · {{ part.name }}</span>
                                                        <span class="tool-status-badge" :class="`is-${part.status}`">
                                                            <span class="tool-status-dot" aria-hidden="true"></span>
                                                            <span>{{ formatToolStatus(part.status) }}</span>
                                                        </span>
                                                    </summary>
                                                    <div class="tool-card-body">
                                                        <div class="tool-section">
                                                            <div class="tool-section-label">参数</div>
                                                            <pre class="tool-pre">{{ formatToolArgs(part.args) }}</pre>
                                                        </div>
                                                        <div v-if="part.output || part.status !== 'running'" class="tool-section">
                                                            <div class="tool-section-label">输出</div>
                                                            <pre class="tool-pre">{{ part.output || '（无输出）' }}</pre>
                                                        </div>
                                                    </div>
                                                </details>
                                                <MusicCard v-if="musicPayloadFor(part)" :payload="musicPayloadFor(part)!" />
                                            </template>
                                        </template>
                                        <div v-if="isAwaitingPostToolReply(turn.id, turn.parts)"
                                            class="assistant-step-pending" role="status" aria-label="正在根据工具结果生成回复">
                                            <span class="typing-dot"></span>
                                            <span class="typing-dot"></span>
                                            <span class="typing-dot"></span>
                                        </div>
                                        <div v-if="turn.streamError" :id="`chat-error-${turn.id}`"
                                            class="assistant-stream-error" role="alert">
                                            {{ turn.streamError }}
                                        </div>
                                    </div>
                                    <div v-if="turn.answer" class="bubble-actions assistant-bubble-actions"
                                        role="toolbar" aria-label="回复操作">
                                        <button :id="`${replyCardId(turn.id)}-copy`" type="button" class="bubble-action-btn"
                                            @click.stop="copyBubbleText(replyCardId(turn.id), turn.answer)">
                                            {{ copiedBubble === replyCardId(turn.id) ? '已复制' : '复制' }}
                                        </button>
                                        <button :id="`${replyCardId(turn.id)}-quote`" type="button" class="bubble-action-btn"
                                            :disabled="locked"
                                            @click.stop="quoteBubble(botName, turn.answer)">引用</button>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </template>

                    <div v-if="isTyping" id="chat-typing" class="assistant_message" role="status" aria-label="正在思考">
                        <div class="assistant_bag">
                            <div class="assistant_avatar"><img :src="botAvatar" alt=""></div>
                            <div class="assistant_card chat-typing-dots" aria-hidden="true">
                                <span class="typing-dot"></span>
                                <span class="typing-dot"></span>
                                <span class="typing-dot"></span>
                            </div>
                        </div>
                    </div>
                </div>

                <div ref="composerDock" class="chat-dock" @pointerdown="activeBubble = ''">
                    <button id="comeToBottom" type="button" title="回到底部" aria-label="回到底部"
                        :class="{visible: showBottomButton}" @click="scrollToBottom">
                        <img src="/ico/arrow.png" alt="">
                    </button>
                    <ChatComposer :key="composerRevision" ref="composer" v-model="draft" :shortcut="shortcut"
                        :locked="locked" :cancellable="cancellable" :quote="quote"
                        @send="sendMessage" @cancel="chatState.cancelSend?.()" @clear-quote="chatState.clearQuote?.()" />
                </div>
            </div>
        </main>
    </div>
</template>
