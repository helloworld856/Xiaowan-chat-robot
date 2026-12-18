import {nextTick, reactive, ref} from 'vue';
import {
    AuthRequiredError, CancelledRequestError, ChatNotStartedError, UserCancelledChatError,
    cancelChatAPI, chatStreamAPI, deleteConversationAPI, getConversationAPI,
    getRequestGeneration, listConversationsAPI, renameConversationAPI
} from '../ts/api.ts';
import type {ConfirmOptions, ShowAlert} from '../ts/dialogs.ts';
import {inputLimits} from '../ts/global_config.ts';
import type {ChatStreamEvent, Conversation, Part, Turn} from '../ts/global_config.ts';
import type {MusicPlayerCommand, MusicPlayerState} from '../ts/music.ts';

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
    onLocalCommand?: (body: string) => boolean;
    canSend: () => boolean;
    showAlert: ShowAlert;
    confirmAction?: (options: ConfirmOptions) => Promise<string | null>;
    onBusyChange: (busy: boolean) => void;
    onMusicAction?: (command: MusicPlayerCommand) => void;
    getMusicState?: () => MusicPlayerState;
    scrollAfterRender: (forceBottom: boolean) => void;
    focusComposer?: () => void;
}

interface ActiveTurnControl {
    turnId: string;
    state: 'active' | 'cancelled' | 'finished';
    abort: () => void;
}

const firstReplyMetric = 'xiaowan.chat.first-reply';
const maxQuoteSnippetChars = 240;
const maxConversationTitleChars = 100;
const quoteHeaderPattern = /^【引用 ([^：\r\n]{1,40})：([\s\S]+?)】\r?\n([\s\S]+)$/;

function clonePart(part: Part): Part {
    return part.type === 'tool' ? {...part, args: {...part.args}} : {...part};
}

function historyTurn(conversationId: number, item: Turn): ChatTurn {
    return {
        id: `conv-${conversationId}-turn-${item.turn_index}`,
        turnIndex: item.turn_index,
        user: item.user,
        answer: item.answer,
        parts: item.parts.map(clonePart),
        createdAt: item.created_at,
    };
}

// 纯函数：将单条 SSE 事件归并到当前轮次的 parts 列表。
export function reduceStreamParts(parts: readonly Part[], event: ChatStreamEvent): Part[] {
    switch (event.event) {
        case 'token': {
            const delta = event.data.text;
            if (!delta) return [...parts];
            const last = parts[parts.length - 1];
            if (last && last.type === 'text') {
                return [
                    ...parts.slice(0, -1),
                    {type: 'text', text: last.text + delta},
                ];
            }
            return [...parts, {type: 'text', text: delta}];
        }
        case 'tool_start':
            return [
                ...parts,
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
                if (part.type !== 'tool' || part.id !== event.data.id) return part;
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
            return [...parts];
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
    const hasMoreTurns = ref(false);
    const loadingOlderTurns = ref(false);
    const deletingConversation = ref(false);
    const turns = ref<ChatTurn[]>([]);
    const draft = ref('');
    const quote = ref<QuoteDraft | null>(null);
    const drafts = new Map<number | null, {text: string; quote: QuoteDraft | null}>();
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

    function showConversation(id: number | null, history: ChatTurn[] = [], hasMore = false) {
        const previous = currentConversationId.value;
        if (previous !== id) {
            // 只缓存离开的会话。null 是尚未创建的新会话，首次保存时输入框随会话一起保留。
            if (draft.value || quote.value) drafts.set(previous, {text: draft.value, quote: quote.value});
            const saved = drafts.get(id);
            drafts.delete(id);
            draft.value = saved?.text ?? '';
            quote.value = saved?.quote ?? null;
            currentConversationId.value = id;
        }
        turns.value = history;
        hasMoreTurns.value = hasMore && history.length > 0;
        loadingOlderTurns.value = false;
    }

    function forgetConversation(id: number) {
        conversations.value = conversations.value.filter(item => item.id !== id);
        if (currentConversationId.value === id) showConversation(null);
        drafts.delete(id);
    }

    async function loadConversations() {
        const isCurrent = currentViewOperation();
        const data = await listConversationsAPI();
        if (!isCurrent()) return;
        conversations.value = [...data.conversations].sort((first, second) => second.updated_at - first.updated_at);
        showConversation(null);
    }

    function startNewConversation(): boolean {
        if (busy.value || deletingConversation.value) return false;
        viewRevision++;
        loadingConversation.value = false;
        showConversation(null);
        return true;
    }

    async function selectConversation(conversationId: number): Promise<boolean> {
        if (busy.value || deletingConversation.value) return false;
        if (currentConversationId.value === conversationId && !loadingConversation.value) return true;
        viewRevision++;
        const isCurrent = currentViewOperation();
        loadingOlderTurns.value = false;
        loadingConversation.value = true;
        try {
            const data = await getConversationAPI(conversationId);
            if (!isCurrent()) return false;
            showConversation(data.conversation.id,
                data.turns.map(item => historyTurn(data.conversation.id, item)), data.has_more);
            const existingIndex = conversations.value.findIndex(item => item.id === data.conversation.id);
            if (existingIndex >= 0) {
                conversations.value[existingIndex] = data.conversation;
            } else {
                conversations.value = [data.conversation, ...conversations.value]
                    .sort((first, second) => second.updated_at - first.updated_at);
            }
            options.scrollAfterRender(true);
            return true;
        } catch (error) {
            if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) {
                return false;
            }
            if ((error as {status?: number})?.status === 404) {
                forgetConversation(conversationId);
            }
            options.showAlert(error instanceof Error ? error.message : '会话详情加载失败', 'error');
            return false;
        } finally {
            if (isCurrent()) loadingConversation.value = false;
        }
    }

    async function loadOlderTurns(): Promise<boolean> {
        const id = currentConversationId.value;
        const before = turns.value[0]?.turnIndex;
        if (id === null || before == null || !hasMoreTurns.value || loadingOlderTurns.value ||
            loadingConversation.value || deletingConversation.value) return false;

        const sameView = currentViewOperation();
        const isCurrent = () => sameView() && id === currentConversationId.value;
        loadingOlderTurns.value = true;
        try {
            const data = await getConversationAPI(id, before);
            if (!isCurrent()) return false;
            const earlier = data.turns.filter(item => item.turn_index < before).map(item => historyTurn(id, item));
            hasMoreTurns.value = data.has_more && earlier.length > 0;
            if (!earlier.length) return false;
            turns.value = [...earlier, ...turns.value];
            return true;
        } catch (error) {
            if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) {
                return false;
            }
            options.showAlert(error instanceof Error ? error.message : '历史消息加载失败', 'error');
            return false;
        } finally {
            if (isCurrent()) loadingOlderTurns.value = false;
        }
    }

    async function renameConversation(conversationId: number, rawTitle: string): Promise<boolean> {
        const title = rawTitle.trim();
        if (!title) {
            options.showAlert('会话标题不能为空', 'validation');
            return false;
        }
        if ([...title].length > maxConversationTitleChars) {
            options.showAlert(`会话标题最多 ${maxConversationTitleChars} 个字符`, 'validation');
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
            options.showAlert(error instanceof Error ? error.message : '重命名会话失败', 'error');
            return false;
        }
    }

    async function deleteConversation(conversationId: number): Promise<boolean> {
        if (busy.value || deletingConversation.value) {
            if (busy.value) options.showAlert('请等当前回复完成后再删除会话。', 'warning');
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
                if (busy.value) options.showAlert('请等当前回复完成后再删除会话。', 'warning');
                return false;
            }
        }
        deletingConversation.value = true;
        const remove = () => {
            if (currentConversationId.value === conversationId) {
                viewRevision++;
                loadingConversation.value = false;
            }
            forgetConversation(conversationId);
        };
        try {
            await deleteConversationAPI(conversationId);
            if (!isCurrent()) return false;
            remove();
            return true;
        } catch (error) {
            if (!isCurrent() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) {
                return false;
            }
            if ((error as {status?: number})?.status === 404) {
                remove();
            }
            options.showAlert(error instanceof Error ? error.message : '删除会话失败', 'error');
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
        const cancelGate = new Promise<void>(resolve => { settleCancel = resolve; });
        let pendingText = '';
        let frameId: number | undefined;
        const discardTokens = () => {
            if (frameId !== undefined) globalThis.cancelAnimationFrame?.(frameId);
            frameId = undefined;
            pendingText = '';
        };

        const control: ActiveTurnControl = {
            turnId,
            state: 'active',
            abort() {
                if (this.state !== 'active') return;
                this.state = 'cancelled';
                discardTokens();
                controller?.abort();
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

        const flushTokens = (tool?: Extract<ChatStreamEvent, {event: 'tool_start' | 'tool_end'}>) => {
            const text = pendingText;
            discardTokens();
            if (!isCurrent() || control.state !== 'active' || (!text && !tool)) return;
            let parts = turn.parts;
            if (text) {
                parts = reduceStreamParts(parts, {event: 'token', data: {text}});
                turn.answer += text;
            }
            turn.parts = tool ? reduceStreamParts(parts, tool) : parts;
            if (turn.parts.length) {
                isTyping.value = false;
                recordFirstOutput();
            }
            options.scrollAfterRender(false);
        };

        const markStreamError = (message: string) => {
            turn.streamError = message;
            turn.parts = turn.parts.map(part =>
                part.type === 'tool' && part.status === 'running' ? {...part, status: 'error'} : part
            );
            options.scrollAfterRender(false);
        };

        try {
            try {
                const request = chatStreamAPI(turn.user, targetConversationId, {
                    turnId: control.turnId,
                    musicState: options.getMusicState?.(),
                    signal: controller?.signal,
                    onEvent(event) {
                        if (!isCurrent() || activeControl !== control || control.state !== 'active') return;
                        switch (event.event) {
                            case 'start':
                                break;
                            case 'token':
                                pendingText += event.data.text;
                                if (typeof requestAnimationFrame !== 'function') flushTokens();
                                else if (frameId === undefined) {
                                    frameId = requestAnimationFrame(() => {
                                        frameId = undefined;
                                        flushTokens();
                                    });
                                }
                                break;
                            case 'tool_start':
                            case 'tool_end':
                                flushTokens(event);
                                break;
                            case 'music_action':
                                options.onMusicAction?.(event.data);
                                break;
                            case 'done': {
                                // done 包含完整的服务端轮次，未渲染的增量已包含在内。
                                const parts = reduceStreamParts(turn.parts, event);
                                isTyping.value = false;
                                cancellable.value = false;
                                turn.turnIndex = event.data.turn.turn_index;
                                turn.parts = parts;
                                turn.answer = event.data.turn.answer;
                                turn.createdAt = event.data.turn.created_at;
                                discardTokens();
                                control.state = 'finished';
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
                                    options.showAlert('本轮对话未保存，请检查数据库连接。', 'warning');
                                }
                                break;
                            }
                            case 'error': {
                                flushTokens();
                                isTyping.value = false;
                                cancellable.value = false;
                                const message = event.data.message || 'AI 处理失败，请稍后重试';
                                markStreamError(message);
                                control.state = 'finished';
                                break;
                            }
                            case 'cancelled':
                                discardTokens();
                                control.state = 'cancelled';
                                isTyping.value = false;
                                cancellable.value = false;
                                break;
                        }
                    },
                });
                await Promise.race([request, cancelGate]);
            } catch (error) {
                if (!isCurrent() || control.state === 'finished' ||
                    error instanceof AuthRequiredError || error instanceof CancelledRequestError) return;
                isTyping.value = false;
                if (control.state === 'cancelled' || isUserCancelled(error)) {
                    removeAndRestore();
                    return;
                }
                if (error instanceof ChatNotStartedError) {
                    if ((error as {status?: number}).status === 404 && targetConversationId !== null) {
                        forgetConversation(targetConversationId);
                        restoreCancelledDraft(turn.user);
                        options.showAlert('该会话不存在或已在其他窗口删除，已切换到新对话并保留输入内容。', 'warning');
                    } else {
                        turn.failure = error;
                        options.scrollAfterRender(false);
                    }
                } else {
                    flushTokens();
                    const message = error instanceof Error && error.message ? error.message : '聊天请求失败，请稍后重试';
                    if (turn.parts.length > 0) {
                        markStreamError(message);
                    } else {
                        removeAndRestore();
                        options.showAlert(`没能收到回复，消息已放回输入框。\n${message}`, 'error');
                        options.scrollAfterRender(false);
                    }
                }
                return;
            }

            if (isCurrent() && control.state === 'cancelled') {
                removeAndRestore();
            }
        } finally {
            discardTokens();
            if (activeControl === control) {
                activeControl = null;
                cancellable.value = false;
            }
            if (isCurrent()) {
                isTyping.value = false;
                setBusy(false);
                if (turn.failure || turn.streamError) showFailure(turn);
            }
        }
    }

    async function sendMessage() {
        if (busy.value || loadingConversation.value || deletingConversation.value || !options.canSend()) return;
        const body = draft.value.trim();
        if (!body) return;
        if (!quote.value && options.onLocalCommand?.(body)) {
            draft.value = '';
            return;
        }
        const composed = buildQuotedInput(body, quote.value);
        const limit = inputLimits.max_message_chars;
        if (composed.length > limit && [...composed].length > limit) {
            options.showAlert(quote.value ? `聊天消息（含引用内容）最多 ${limit} 个字符` : `聊天消息最多 ${limit} 个字符`, 'validation');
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

    async function cancelSend() {
        const control = activeControl;
        if (!control || !cancellable.value) return;
        cancellable.value = false;
        try {
            const result = await cancelChatAPI(control.turnId);
            // 轮次可能尚未排队，也可能已开始保存。未确认取消时继续等待原请求的终态。
            if (activeControl === control && result.cancelled) control.abort();
        } catch (error) {
            if (activeControl !== control || control.state !== 'active' ||
                error instanceof AuthRequiredError || error instanceof CancelledRequestError) return;
            cancellable.value = true;
            options.showAlert('停止请求失败，仍在等待回复，请重试。', 'error');
        }
    }

    function showFailure(turn: ChatTurn) {
        if (!turn.failure && !turn.streamError) return;
        const message = turn.failure
            ? turn.failure.message.trim() || '消息尚未发送。'
            : `${turn.parts.length ? '回复在这里中断了' : '这次没能收到回复'}。\n${turn.streamError}`;
        const retry = turn.failure?.retryable === true;
        if (!retry && (draft.value || quote.value)) {
            options.showAlert(message, 'error');
            return;
        }

        const current = currentViewOperation();
        options.showAlert(message, 'error', {
            label: retry ? '重新发送' : '重新编辑',
            run() {
                if (!current() || !turns.value.includes(turn) || busy.value || loadingConversation.value ||
                    deletingConversation.value || !options.canSend()) return;
                // 仅在后端确认尚未开始处理时允许重发，避免重复执行工具。
                if (retry) {
                    if (!turn.failure?.retryable) return;
                    turn.createdAt = Date.now();
                    turns.value = turns.value.filter(entry => entry !== turn);
                    turns.value.push(turn);
                    return submitMessage(turn);
                }
                if (draft.value || quote.value) return;
                const parsed = unwrapQuote(turn.user);
                draft.value = parsed.body;
                quote.value = parsed.quote;
                void nextTick(() => options.focusComposer?.());
            },
        });
    }

    function clearHistory() {
        viewRevision++;
        sessionRevision++;
        activeControl?.abort();
        activeControl = null;
        conversations.value = [];
        showConversation(null);
        drafts.clear();
        loadingConversation.value = false;
        deletingConversation.value = false;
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
        hasMoreTurns,
        loadingOlderTurns,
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
        loadOlderTurns,
        renameConversation,
        deleteConversation,
        sendMessage,
        cancelSend,
        showFailure,
        clearHistory,
        reset,
    };
}
