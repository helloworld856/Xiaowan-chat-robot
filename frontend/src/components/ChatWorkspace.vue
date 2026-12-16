<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import ChatComposer from './ChatComposer.vue';
import ChatMessagePart from './ChatMessagePart.vue';
import MessageActions from './MessageActions.vue';
import ChatNotice from './ChatNotice.vue';
import AssistantAvatar from './AssistantAvatar.vue';
import {useChat, type ChatTurn} from '../composables/useChat.ts';
import {useMusicPlayer} from '../composables/useMusicPlayer.ts';
import type {ProfileInfo} from '../ts/api.ts';
import {formatChatTimestamp, inferReplyEmotion, parseQuotedMessage, shouldShowTimeDivider} from '../ts/chat_format.ts';
import type {ConfirmOptions, ShowAlert} from '../ts/dialogs.ts';
import type {Conversation, PersonaInfo} from '../ts/global_config.ts';
import type {Preferences} from '../ts/preferences.ts';

const props = defineProps<{
    ready: boolean;
    handleCommand?: (text: string) => boolean;
    shortcut: Preferences['send_shortcut'];
    emotionMode?: Preferences['emotion_mode'];
    profile: ProfileInfo | null;
    persona: PersonaInfo | null;
    clearingHistory: boolean;
    showAlert: ShowAlert;
    confirmAction?: (options: ConfirmOptions) => Promise<string | null>;
}>();
const emit = defineEmits<{'busy-change': [busy: boolean]}>();

const viewport = globalThis.matchMedia?.('(max-width: 900px)');
const narrow = ref(viewport?.matches ?? false);
const desktopSidebar = ref(true);
const mobileDrawerOpen = ref(false);
const sidebarOpen = computed({
    get: () => narrow.value ? mobileDrawerOpen.value : desktopSidebar.value,
    set(open: boolean) {
        if (narrow.value) mobileDrawerOpen.value = open;
        else desktopSidebar.value = open;
    },
});

function viewportChanged(event: MediaQueryListEvent) {
    narrow.value = event.matches;
    mobileDrawerOpen.value = false;
}

const chatBox = ref<HTMLDivElement | null>(null);
const composerDock = ref<HTMLDivElement | null>(null);
const composer = ref<InstanceType<typeof ChatComposer> | null>(null);
const sidebarToggle = ref<HTMLButtonElement | null>(null);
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
let lastScrollTop = 0;

const musicPlayer = useMusicPlayer();

const chatState = useChat({
    onLocalCommand: text => props.handleCommand?.(text) ?? false,
    canSend: () => props.ready && !props.clearingHistory,
    showAlert: (message, kind) => props.showAlert(message, kind),
    confirmAction: options => props.confirmAction ? props.confirmAction(options) : Promise.resolve(''),
    onBusyChange: value => emit('busy-change', value),
    onMusicAction: command => musicPlayer.applyMusicAction(command),
    getMusicState: () => musicPlayer.getMusicState(),
    scrollAfterRender,
});

const {
    conversations,
    currentConversationId,
    loadingConversation,
    hasMoreTurns,
    loadingOlderTurns,
    turns,
    busy,
    isTyping,
    draft,
    draftError,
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

// 切换会话时丢弃输入法尚未提交的文本。首轮保存获得会话 ID 时，输入框仍属于同一会话。
watch(currentConversationId, (id, previous) => {
    if (previous === null && id !== null && busy.value) return;
    composerRevision.value++;
    lastScrollTop = 0;
}, {flush: 'sync'});

const locked = computed(() =>
    busy.value || loadingConversation.value || deletingConversation.value || !props.ready || props.clearingHistory
);
const userAvatar = computed(() => props.profile?.avatar_url || props.persona?.USER_AVATAR || undefined);
const userName = computed(() => props.profile?.nickname || '你');
const botName = computed(() => props.persona?.BOT_NAME || '小晚');
const botAvatar = computed(() => props.persona?.BOT_AVATAR || undefined);
const showEmotions = computed(() => props.emotionMode === 'avatar' || props.emotionMode === 'full');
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
        const parsedUser = parseQuotedMessage(turn.user);
        let emotion;
        if (showEmotions.value && !turn.streamError) {
            emotion = turn.emotion;
            if (!emotion && turn.turnIndex !== null) {
                emotion = inferReplyEmotion(turn.answer, parsedUser.body);
            }
        }
        return {turn, divider, parsedUser, emotion};
    });
});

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

async function loadEarlierMessages() {
    const box = chatBox.value;
    if (!box || !hasMoreTurns.value || loadingOlderTurns.value || loadingConversation.value) return;
    // 记录原首条消息的位置。流式回复同时增长时，用总高度差会让阅读位置跳动。
    const anchor = box.querySelector<HTMLElement>('.user_message');
    if (!anchor) return;
    stopAutoScroll();
    lastScrollTop = box.scrollTop;
    const offset = anchor.offsetTop;
    if (!await chatState.loadOlderTurns()) return;
    await nextTick();
    if (box !== chatBox.value || !box.contains(anchor)) return;
    box.scrollTo({top: lastScrollTop + anchor.offsetTop - offset, behavior: 'instant'});
    lastScrollTop = box.scrollTop;
    updateBottomButton();
}

function handleChatScroll() {
    const box = chatBox.value;
    if (!box) return;
    const upwards = box.scrollTop < lastScrollTop;
    lastScrollTop = box.scrollTop;
    updateBottomButton();
    if (upwards && !scrollingToBottom && box.scrollTop < 72 && hasMoreTurns.value) {
        void loadEarlierMessages();
    }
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
        props.showAlert('复制失败，请手动选中文字复制。', 'error');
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

function handleNoticeAction(turn: ChatTurn) {
    if (locked.value) return;
    // 只有后端确认尚未开始处理的消息才能直接重发，避免重复执行工具。
    if (turn.failure?.retryable) return activateFailure(turn);
    if (draft.value || quote.value) return;
    const parsed = parseQuotedMessage(turn.user);
    draft.value = parsed.body;
    quote.value = parsed.quote;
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

function toggleSidebar() {
    activeBubble.value = '';
    sidebarOpen.value = !sidebarOpen.value;
}

function closeMobileDrawer() {
    if (!mobileDrawerOpen.value) return;
    mobileDrawerOpen.value = false;
    sidebarToggle.value?.focus({preventScroll: true});
}

function handleNewConversation() {
    if (locked.value) return;
    cancelRename();
    if (startNewConversation()) {
        resetViewTransient();
        closeMobileDrawer();
        void nextTick(() => composer.value?.focus?.());
    }
}

async function handleSelectConversation(conversationId: number) {
    if (locked.value) return;
    cancelRename();
    const switched = await selectConversation(conversationId);
    if (switched) {
        activeBubble.value = '';
        clearCopiedState();
        clearCodeCopyTimers();
        closeMobileDrawer();
    }
}

function beginRename(conversation: Conversation) {
    if (locked.value) return;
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
    if (locked.value) return;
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
    closeMobileDrawer();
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
    desktopSidebar.value = true;
    mobileDrawerOpen.value = false;
    // 重建输入框，丢弃尚未写入草稿的输入法文本。
    composerRevision.value++;
}

onMounted(() => {
    viewport?.addEventListener?.('change', viewportChanged);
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
    viewport?.removeEventListener?.('change', viewportChanged);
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
                @click="toggleSidebar">
                <svg class="sidebar-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"
                    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <rect x="3" y="4" width="18" height="16" rx="3.5"/>
                    <path class="sidebar-divider" d="M9.5 4v16"/>
                    <path class="sidebar-lines" d="M5.75 8.5h1.5M5.75 11.5h1.5"/>
                </svg>
            </button>
            <div class="sidebar-backdrop" aria-hidden="true" @click="closeMobileDrawer"></div>
            <aside id="conversation-sidebar" class="sidebar" aria-label="会话列表" :inert="!sidebarOpen">
                <div class="conv-sidebar-layout">
                    <div class="conv-sidebar-top">
                        <button id="new-conversation-btn" type="button" class="new-conv-btn ui-button ui-primary"
                            :disabled="locked" @click="handleNewConversation">
                            <span class="new-conv-plus" aria-hidden="true">+</span>
                            <span>新建对话</span>
                        </button>
                        <input :key="viewRevision" id="conversation-search" class="ui-field" v-model="search" type="search"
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
                                    @click.stop="submitRename(conv.id)">
                                    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"
                                        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                        <path d="m4.5 10.5 3.5 3.5 7.5-8"/>
                                    </svg>
                                </button>
                                <button :id="`conv-rename-cancel-${conv.id}`" type="button" class="conv-icon-btn"
                                    :disabled="renamingBusy" title="取消" aria-label="取消重命名"
                                    @click.stop="cancelRename">
                                    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"
                                        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                        <path d="m5.5 5.5 9 9M14.5 5.5l-9 9"/>
                                    </svg>
                                </button>
                            </div>
                            <template v-else>
                                <button :id="`conv-select-${conv.id}`" type="button" class="conv-select-btn"
                                    :disabled="locked"
                                    :aria-current="currentConversationId === conv.id ? 'true' : undefined"
                                    :title="conv.title"
                                    @click="handleSelectConversation(conv.id)">
                                    <span class="conv-title">{{ conv.title }}</span>
                                </button>
                                <div class="conv-actions">
                                    <button :id="`conv-rename-btn-${conv.id}`" type="button" class="conv-action-btn"
                                        :disabled="locked" title="重命名" aria-label="重命名会话"
                                        @click.stop="beginRename(conv)">
                                        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.65"
                                            stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                            <path d="M13.8 3.6a1.8 1.8 0 0 1 2.6 2.6L7.2 15.4l-3.6.9.9-3.6Z"/>
                                        </svg>
                                    </button>
                                    <button :id="`conv-delete-btn-${conv.id}`" type="button"
                                        class="conv-action-btn conv-action-danger"
                                        :disabled="locked" title="删除" aria-label="删除会话"
                                        @click.stop="handleDeleteConversation(conv.id)">
                                        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.65"
                                            stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                            <path d="M4.5 5.8h11M8 5.8V4.2a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v1.6m-5.5 0 .6 9.5a1.2 1.2 0 0 0 1.2 1.1h3.4a1.2 1.2 0 0 0 1.2-1.1l.6-9.5"/>
                                        </svg>
                                    </button>
                                </div>
                            </template>
                        </div>
                    </div>
                </div>
            </aside>
        </div>

        <main class="chat-layout" :inert="mobileDrawerOpen" aria-label="聊天">
            <div id="chat-container">
                <div id="chatBox" ref="chatBox" @scroll.passive="handleChatScroll" @wheel.passive="stopAutoScroll"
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
                        <p class="chat-empty-subtitle">我在呢，今天想聊点什么？</p>
                    </div>

                    <button v-if="hasMoreTurns" id="load-older-turns" type="button"
                        :disabled="loadingOlderTurns || loadingConversation" @click="loadEarlierMessages">
                        {{ loadingOlderTurns ? '正在加载…' : '加载更早的消息' }}
                    </button>
                    <template v-for="{turn, divider, parsedUser, emotion} in timeline" :key="turn.id">
                        <div v-if="divider" class="chat-time-divider" role="separator" :aria-label="`对话时间 ${divider}`">
                            <span>{{ divider }}</span>
                        </div>

                        <div class="user_message" :data-turn-index="turn.turnIndex">
                            <div class="bubble-wrap user-bubble-wrap"
                                :class="{'actions-visible': activeBubble === userBubbleId(turn.id)}">
                                <div :id="userBubbleId(turn.id)" class="user_bubble"
                                    @click="toggleBubbleActions(userBubbleId(turn.id))">
                                    <div v-if="parsedUser.quote" class="bubble-quote">
                                        <span class="bubble-quote-speaker">{{ parsedUser.quote.speaker }}：</span>{{ parsedUser.quote.text }}
                                    </div>
                                    <span>{{ parsedUser.body }}</span>
                                </div>
                                <MessageActions :bubble-id="userBubbleId(turn.id)" label="消息操作"
                                    :copied="copiedBubble === userBubbleId(turn.id)" :locked="locked"
                                    @copy="copyBubbleText(userBubbleId(turn.id), parsedUser.body)"
                                    @quote="quoteBubble(userName, parsedUser.body)"/>
                            </div>
                            <div class="user_avatar" :title="userName"><img :src="userAvatar" alt="你的头像"></div>
                        </div>

                        <div v-if="turn.parts.length > 0" class="assistant_message">
                            <div class="assistant_bag">
                                <AssistantAvatar :name="botName" :src="botAvatar" :emotion="emotion"
                                    :animate="!turn.fromHistory && turn === turns[turns.length - 1]" />
                                <div class="bubble-wrap assistant-bubble-wrap"
                                    :class="{'actions-visible': activeBubble === replyCardId(turn.id)}">
                                    <div :id="replyCardId(turn.id)" class="assistant_card"
                                        @click="onAssistantCardClick($event, replyCardId(turn.id))">
                                        <ChatMessagePart v-for="(part, partIndex) in turn.parts"
                                            :key="part.type === 'tool' ? `tool-${part.id}` : `text-${partIndex}`"
                                            :turn-index="turn.turnIndex"
                                            :part="part" :part-id="part.type === 'tool'
                                                ? `tool-card-${turn.id}-${part.id}`
                                                : `${replyCardId(turn.id)}-part-${partIndex}`" />
                                        <div v-if="isAwaitingPostToolReply(turn.id, turn.parts)"
                                            class="assistant-step-pending" role="status" aria-label="正在根据工具结果生成回复">
                                            <span class="typing-dot"></span>
                                            <span class="typing-dot"></span>
                                            <span class="typing-dot"></span>
                                        </div>
                                    </div>
                                    <MessageActions v-if="turn.answer" :bubble-id="replyCardId(turn.id)" label="回复操作"
                                        :copied="copiedBubble === replyCardId(turn.id)" :locked="locked"
                                        @copy="copyBubbleText(replyCardId(turn.id), turn.answer)"
                                        @quote="quoteBubble(botName, turn.answer)"/>
                                </div>
                            </div>
                        </div>
                        <ChatNotice v-if="turn.streamError || turn.failure" :id="`chat-error-${turn.id}`"
                            :message="turn.failure?.message || (turn.parts.length ? '回复在这里中断了' : '这次没能收到回复')"
                            :detail="turn.streamError" :disabled="locked"
                            :action="turn.failure?.retryable ? '重新发送' : draft || quote ? undefined : '重新编辑'"
                            @action="handleNoticeAction(turn)" @expand="scrollAfterRender(false)" />
                    </template>

                    <ChatNotice v-if="draftError" id="chat-draft-error" message="没能收到回复，消息已放回输入框"
                        :detail="draftError" @expand="scrollAfterRender(false)" />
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
                        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
                            stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                            <path d="M12 5v13m0 0-5.5-5.5M12 18l5.5-5.5"/>
                        </svg>
                    </button>
                    <slot name="music" />
                    <ChatComposer :key="composerRevision" ref="composer" v-model="draft" :shortcut="shortcut"
                        :locked="locked" :cancellable="cancellable" :quote="quote"
                        @send="sendMessage" @cancel="chatState.cancelSend?.()" @clear-quote="chatState.clearQuote?.()" />
                </div>
            </div>
        </main>
    </div>
</template>
