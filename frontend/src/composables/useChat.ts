import {nextTick, reactive, ref} from 'vue';
import {
    AuthRequiredError, CancelledRequestError, ChatNotStartedError, UserCancelledChatError,
    cancelChatAPI, chatStreamAPI, deleteConversationAPI, getConversationAPI,
    getRequestGeneration, listConversationsAPI, renameConversationAPI
} from '../ts/api.ts';
import type {ConfirmOptions} from '../ts/dialogs.ts';
import {inputLimits} from '../ts/global_config.ts';
import type {ChatStreamEvent, Conversation, Part} from '../ts/global_config.ts';
import type {MusicPlayerCommand} from '../ts/music.ts';

export interface QuoteDraft {
    speaker: string;
    text: string;
}

export interface ChatTurn {
    id: string;
    turnIndex: number | null;
    user: string;
    answer: string;
    parts: Part[];
    createdAt: number | null;
    failure?: ChatNotStartedError;
    streamError?: string;
}

interface ChatOptions {
    canSend: () => boolean;
    showAlert: (message: string) => void;
    confirmAction?: (options: ConfirmOptions) => Promise<string | null>;
    onBusyChange: (busy: boolean) => void;
    onMusicAction?: (command: MusicPlayerCommand) => void;
    scrollAfterRender: (forceBottom: boolean) => void;
}

interface ActiveTurnControl {
    turnId: string;
    controller: AbortController | null;
    cancelled: boolean;
    abort: () => void;
}

const firstReplyMetric = 'xiaowan.chat.first-reply';
const maxQuoteSnippetChars = 240;
const maxConversationTitleChars = 100;
const quoteHeaderPattern = /^【引用 ([^：\r\n]{1,40})：([\s\S]+?)】\r?\n([\s\S]+)$/;

function clonePart(part: Part): Part {
    return part.type === 'tool' ? {...part, args: {...part.args}} : {...part};
}

// 纯函数：将单条 SSE 事件归并到当前轮次的 parts 列表。
export function reduceStreamParts(parts: readonly Part[], event: ChatStreamEvent): Part[] {
    switch (event.event) {
        case 'token': {
            const delta = event.data.text;
            if (!delta) return parts.map(clonePart);
            const last = parts[parts.length - 1];
            if (last && last.type === 'text') {
                return [
                    ...parts.slice(0, -1).map(clonePart),
                    {type: 'text', text: last.text + delta},
                ];
            }
            return [...parts.map(clonePart), {type: 'text', text: delta}];
        }
        case 'tool_start':
            return [
                ...parts.map(clonePart),
                {
                    type: 'tool',
                    id: event.data.id,
                    name: event.data.name,
                    args: {...(event.data.args ?? {})},
                    status: 'running',
                    output: '',
                },
            ];
        case 'tool_end':
            return parts.map(part => {
                if (part.type !== 'tool' || part.id !== event.data.id) return clonePart(part);
                return {
                    ...part,
                    args: {...part.args},
                    name: event.data.name || part.name,
                    status: event.data.status,
                    output: event.data.output,
                };
            });
        case 'done':
            return event.data.turn.parts.map(clonePart);
        default:
            return parts.map(clonePart);
    }
}

export function extractAnswerFromParts(parts: readonly Part[]): string {
    return parts.map(part => (part.type === 'text' ? part.text : '')).join('');
}

function unwrapQuote(raw: string): {quote: QuoteDraft | null; body: string} {
    const match = quoteHeaderPattern.exec(raw);
    return match ? {quote: {speaker: match[1], text: match[2]}, body: match[3]} : {quote: null, body: raw};
}

function buildQuotedInput(body: string, quote: QuoteDraft | null): string {
    if (!quote) return body;
    const speaker = quote.speaker.replace(/[【】：\r\n]/g, '').trim() || '消息';
    const compact = unwrapQuote(quote.text).body.replace(/\r\n/g, '\n').trim().replace(/\s*\n+\s*/g, ' ');
    const chars = [...compact];
    const snippet = (chars.length > maxQuoteSnippetChars
        ? chars.slice(0, maxQuoteSnippetChars).join('') + '…'
        : compact).replace(/】/g, '﹞');
    return snippet ? `【引用 ${speaker}：${snippet}】\n${body}` : body;
}

export function useChat(options: ChatOptions) {
    const conversations = ref<Conversation[]>([]);
    const currentConversationId = ref<number | null>(null);
    const loadingConversation = ref(false);
    const deletingConversation = ref(false);
    const turns = ref<ChatTurn[]>([]);
    const draft = ref('');
    const quote = ref<QuoteDraft | null>(null);
    const busy = ref(false);
    const cancellable = ref(false);
    const isTyping = ref(false);

    let nextId = 0;
    let viewRevision = 0;
    let sessionRevision = 0;
    let activeControl: ActiveTurnControl | null = null;

    function currentViewOperation() {
        const startedView = viewRevision;
        const startedSession = sessionRevision;
        const generation = getRequestGeneration();
        return () =>
            startedView === viewRevision &&
            startedSession === sessionRevision &&
            generation === getRequestGeneration();
    }

    function currentSessionOperation() {
        const startedSession = sessionRevision;
        const generation = getRequestGeneration();
        return () => startedSession === sessionRevision && generation === getRequestGeneration();
    }

    function setBusy(value: boolean) {
        if (busy.value === value) return;
        busy.value = value;
        options.onBusyChange(value);
    }

    function isUserCancelled(error: unknown): boolean {
        return typeof UserCancelledChatError === 'function' && error instanceof UserCancelledChatError;
    }

    function makeTurnId(): string {
        return `turn_${++nextId}_${Math.random().toString(36).slice(2, 10)}`;
    }

    function setQuote(speaker: string, text: string) {
        const cleaned = unwrapQuote(text).body.trim();
        if (!cleaned) return;
        quote.value = {speaker, text: cleaned};
    }

    function clearQuote() {
        quote.value = null;
    }

    function promoteConversation(conversation: Conversation) {
        conversations.value = [
            conversation,
            ...conversations.value.filter(item => item.id !== conversation.id),
        ];
    }

    async function loadConversations() {
        const isCurrent = currentViewOperation();
        const data = await listConversationsAPI();
        if (!isCurrent()) return;
        conversations.value = [...data.conversations].sort((first, second) => second.updated_at - first.updated_at);
        currentConversationId.value = null;
        turns.value = [];
    }

    function startNewConversation(): boolean {
        if (busy.value || deletingConversation.value) return false;
        viewRevision++;
        loadingConversation.value = false;
        currentConversationId.value = null;
        turns.value = [];
        quote.value = null;
        draft.value = '';
        return true;
    }

    async function selectConversation(conversationId: number): Promise<boolean> {
        if (busy.value || deletingConversation.value) return false;
        if (currentConversationId.value === conversationId && !loadingConversation.value) return true;
        viewRevision++;
        const isCurrent = currentViewOperation();
        loadingConversation.value = true;
        try {
            const data = await getConversationAPI(conversationId);
            if (!isCurrent()) return false;
            currentConversationId.value = data.conversation.id;
            const existingIndex = conversations.value.findIndex(item => item.id === data.conversation.id);
            if (existingIndex >= 0) {
                conversations.value[existingIndex] = data.conversation;
            } else {
                conversations.value = [data.conversation, ...conversations.value]
                    .sort((first, second) => second.updated_at - first.updated_at);
            }
            turns.value = data.turns.map(item => reactive<ChatTurn>({
                id: `conv-${data.conversation.id}-turn-${item.turn_index}`,
                turnIndex: item.turn_index,
                user: item.user,
                answer: item.answer,
                parts: item.parts.map(clonePart),
                createdAt: item.created_at,
            }));
            quote.value = null;
            options.scrollAfterRender(true);
            return true;
        } catch (error) {
            if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) {
                return false;
            }
            if ((error as {status?: number})?.status === 404) {
                conversations.value = conversations.value.filter(item => item.id !== conversationId);
                if (currentConversationId.value === conversationId) {
                    currentConversationId.value = null;
                    turns.value = [];
                }
            }
            options.showAlert(error instanceof Error ? error.message : '会话详情加载失败');
            return false;
        } finally {
            if (isCurrent()) loadingConversation.value = false;
        }
    }

    async function renameConversation(conversationId: number, rawTitle: string): Promise<boolean> {
        const title = rawTitle.trim();
        if (!title) {
            options.showAlert('会话标题不能为空');
            return false;
        }
        if ([...title].length > maxConversationTitleChars) {
            options.showAlert(`会话标题最多 ${maxConversationTitleChars} 个字符`);
            return false;
        }
        const existing = conversations.value.find(item => item.id === conversationId);
        if (existing && existing.title === title) return true;

        const isCurrent = currentSessionOperation();
        try {
            const result = await renameConversationAPI(conversationId, title);
            if (!isCurrent()) return false;
            const index = conversations.value.findIndex(item => item.id === conversationId);
            if (index >= 0) conversations.value[index] = result.conversation;
            return true;
        } catch (error) {
            if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) {
                return false;
            }
            options.showAlert(error instanceof Error ? error.message : '重命名会话失败');
            return false;
        }
    }

    async function deleteConversation(conversationId: number): Promise<boolean> {
        if (busy.value || deletingConversation.value) {
            if (busy.value) options.showAlert('请等当前回复完成后再删除会话。');
            return false;
        }
        const isCurrent = currentSessionOperation();
        if (options.confirmAction) {
            const target = conversations.value.find(item => item.id === conversationId);
            const label = target?.title ? `「${target.title}」` : '该会话';
            const confirmed = await options.confirmAction({
                title: '确认删除会话？',
                description: `会话${label}及其聊天记录将永久删除，且无法恢复。`,
                action: '删除会话',
                destructive: true,
            });
            if (confirmed === null || !isCurrent()) return false;
            if (busy.value || deletingConversation.value) {
                if (busy.value) options.showAlert('请等当前回复完成后再删除会话。');
                return false;
            }
        }
        deletingConversation.value = true;
        try {
            await deleteConversationAPI(conversationId);
            if (!isCurrent()) return false;
            conversations.value = conversations.value.filter(item => item.id !== conversationId);
            if (currentConversationId.value === conversationId) {
                viewRevision++;
                loadingConversation.value = false;
                currentConversationId.value = null;
                turns.value = [];
                quote.value = null;
            }
            return true;
        } catch (error) {
            if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) {
                return false;
            }
            if ((error as {status?: number})?.status === 404) {
                conversations.value = conversations.value.filter(item => item.id !== conversationId);
                if (currentConversationId.value === conversationId) {
                    viewRevision++;
                    loadingConversation.value = false;
                    currentConversationId.value = null;
                    turns.value = [];
                    quote.value = null;
                }
            }
            options.showAlert(error instanceof Error ? error.message : '删除会话失败');
            return false;
        } finally {
            if (isCurrent()) deletingConversation.value = false;
        }
    }

    function restoreCancelledDraft(rawUserText: string) {
        const parsed = unwrapQuote(rawUserText);
        if (parsed.quote && !quote.value) quote.value = parsed.quote;
        if (!draft.value.trim()) draft.value = parsed.body;
        else if (draft.value !== parsed.body) draft.value = `${parsed.body}\n${draft.value}`;
    }

    async function submitMessage(turn: ChatTurn) {
        const isCurrent = currentViewOperation();
        const startedAt = performance.now();
        const turnId = makeTurnId();
        const targetConversationId = currentConversationId.value;
        const controller = typeof AbortController === 'function' ? new AbortController() : null;
        let settleCancel: (() => void) | undefined;
        const cancelGate = new Promise<never>((_, reject) => {
            settleCancel = () => reject(typeof UserCancelledChatError === 'function'
                ? new UserCancelledChatError() : new Error('cancelled'));
        });
        cancelGate.catch(() => {});

        const control: ActiveTurnControl = {
            turnId,
            controller,
            cancelled: false,
            abort() {
                if (this.cancelled) return;
                this.cancelled = true;
                this.controller?.abort();
                settleCancel?.();
            },
        };
        activeControl = control;
        turn.failure = undefined;
        turn.streamError = undefined;
        turn.parts = [];
        turn.answer = '';
        setBusy(true);
        cancellable.value = true;
        isTyping.value = true;
        options.scrollAfterRender(true);

        let firstOutputRecorded = false;
        let endedByCancelEvent = false;

        const recordFirstOutput = () => {
            if (firstOutputRecorded) return;
            firstOutputRecorded = true;
            void nextTick(() => {
                if (!isCurrent()) return;
                performance.clearMeasures(firstReplyMetric);
                performance.measure(firstReplyMetric, {start: startedAt, end: performance.now()});
            });
        };

        const removeAndRestore = () => {
            turns.value = turns.value.filter(entry => entry !== turn);
            restoreCancelledDraft(turn.user);
        };

        try {
            try {
                const request = chatStreamAPI(turn.user, targetConversationId, {
                    turnId: control.turnId,
                    signal: control.controller?.signal,
                    onEvent(event) {
                        if (!isCurrent() || control.cancelled) return;
                        switch (event.event) {
                            case 'start':
                                break;
                            case 'token':
                            case 'tool_start':
                            case 'tool_end':
                                turn.parts = reduceStreamParts(turn.parts, event);
                                turn.answer = extractAnswerFromParts(turn.parts);
                                if (turn.parts.length > 0) {
                                    isTyping.value = false;
                                    recordFirstOutput();
                                }
                                options.scrollAfterRender(false);
                                break;
                            case 'music_action':
                                options.onMusicAction?.(event.data);
                                break;
                            case 'done': {
                                isTyping.value = false;
                                cancellable.value = false;
                                turn.turnIndex = event.data.turn.turn_index;
                                turn.parts = reduceStreamParts(turn.parts, event);
                                turn.answer = event.data.turn.answer;
                                turn.createdAt = event.data.turn.created_at;
                                recordFirstOutput();
                                if (event.data.conversation) {
                                    currentConversationId.value = event.data.conversation.id;
                                    promoteConversation(event.data.conversation);
                                } else if (targetConversationId !== null && event.data.saved) {
                                    const current = conversations.value.find(item => item.id === targetConversationId);
                                    if (current) {
                                        promoteConversation({
                                            ...current,
                                            updated_at: event.data.turn.created_at || Date.now(),
                                        });
                                    }
                                }
                                options.scrollAfterRender(false);
                                if (!event.data.saved) {
                                    options.showAlert('本轮对话未保存，请检查数据库连接。');
                                }
                                break;
                            }
                            case 'error': {
                                isTyping.value = false;
                                cancellable.value = false;
                                const message = event.data.message || 'AI 处理失败，请稍后重试';
                                turn.streamError = message;
                                turn.parts = turn.parts.map(part =>
                                    part.type === 'tool' && part.status === 'running'
                                        ? {...part, args: {...part.args}, status: 'error'}
                                        : clonePart(part)
                                );
                                options.scrollAfterRender(false);
                                options.showAlert(message);
                                break;
                            }
                            case 'cancelled':
                                endedByCancelEvent = true;
                                isTyping.value = false;
                                cancellable.value = false;
                                break;
                        }
                    },
                });
                await Promise.race([request, cancelGate]);
            } catch (error) {
                if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) return;
                isTyping.value = false;
                if (control.cancelled || isUserCancelled(error)) {
                    removeAndRestore();
                    return;
                }
                if (error instanceof ChatNotStartedError) {
                    if ((error as {status?: number}).status === 404 && targetConversationId !== null) {
                        conversations.value = conversations.value.filter(item => item.id !== targetConversationId);
                        currentConversationId.value = null;
                        turns.value = [];
                        restoreCancelledDraft(turn.user);
                        options.showAlert('该会话不存在或已在其他窗口删除，已切换到新对话并保留输入内容。');
                    } else {
                        turn.failure = error;
                        options.showAlert(error.message);
                    }
                } else {
                    const message = error instanceof Error && error.message ? error.message : '聊天请求失败，请稍后重试';
                    if (turn.parts.length > 0) {
                        turn.streamError = message;
                        turn.parts = turn.parts.map(part =>
                            part.type === 'tool' && part.status === 'running'
                                ? {...part, args: {...part.args}, status: 'error'}
                                : clonePart(part)
                        );
                        options.scrollAfterRender(false);
                    } else {
                        removeAndRestore();
                    }
                    options.showAlert(message);
                }
                return;
            }

            if (isCurrent() && (control.cancelled || endedByCancelEvent)) {
                removeAndRestore();
            }
        } finally {
            if (activeControl === control) {
                activeControl = null;
                cancellable.value = false;
            }
            if (isCurrent()) {
                isTyping.value = false;
                setBusy(false);
            }
        }
    }

    async function sendMessage() {
        if (busy.value || loadingConversation.value || deletingConversation.value || !options.canSend()) return;
        const body = draft.value.trim();
        if (!body) return;
        const composed = buildQuotedInput(body, quote.value);
        const limit = inputLimits.max_message_chars;
        if (composed.length > limit && [...composed].length > limit) {
            options.showAlert(quote.value ? `聊天消息（含引用内容）最多 ${limit} 个字符` : `聊天消息最多 ${limit} 个字符`);
            return;
        }

        draft.value = '';
        quote.value = null;
        const turn = reactive<ChatTurn>({
            id: `local-${++nextId}`,
            turnIndex: null,
            user: composed,
            answer: '',
            parts: [],
            createdAt: Date.now(),
        });
        turns.value.push(turn);
        await submitMessage(turn);
    }

    function cancelSend() {
        const control = activeControl;
        if (!control || !cancellable.value) return;
        control.abort();
        if (typeof cancelChatAPI === 'function') {
            void cancelChatAPI(control.turnId).catch(() => {});
        }
    }

    async function activateFailure(turn: ChatTurn) {
        if (!turn.failure || !turns.value.includes(turn)) return;
        if (!turn.failure.retryable) {
            options.showAlert(turn.failure.message);
            return;
        }
        if (busy.value || loadingConversation.value || deletingConversation.value || !options.canSend()) return;

        turn.failure = undefined;
        turn.createdAt = Date.now();
        turns.value = turns.value.filter(entry => entry !== turn);
        turns.value.push(turn);
        await submitMessage(turn);
    }

    function clearHistory() {
        viewRevision++;
        sessionRevision++;
        activeControl?.abort();
        activeControl = null;
        conversations.value = [];
        currentConversationId.value = null;
        loadingConversation.value = false;
        deletingConversation.value = false;
        turns.value = [];
        quote.value = null;
        cancellable.value = false;
        isTyping.value = false;
        setBusy(false);
    }

    function reset() {
        clearHistory();
        draft.value = '';
        performance.clearMeasures(firstReplyMetric);
    }

    return {
        conversations,
        currentConversationId,
        loadingConversation,
        deletingConversation,
        turns,
        draft,
        quote,
        busy,
        cancellable,
        isTyping,
        setQuote,
        clearQuote,
        loadConversations,
        startNewConversation,
        selectConversation,
        renameConversation,
        deleteConversation,
        sendMessage,
        cancelSend,
        activateFailure,
        clearHistory,
        reset,
    };
}
