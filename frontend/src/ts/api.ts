import type {
    ChatStreamEvent, Conversation, InputLimits, ModelInfo, PersonaInfo, Turn
} from './global_config.ts';
import type {MusicPlayerState} from './music.ts';
import type {Preferences} from './preferences.ts';
import {readSSEStream} from './sse.ts';

const base_url = window.location.origin;
let requestGeneration = 0;
let sessionRequests = new AbortController();
let currentUser: AuthUser | undefined;

export class AuthRequiredError extends Error {}
export class CancelledRequestError extends Error {}
export class UserCancelledChatError extends Error {}
export class HttpStatusError extends Error {
    constructor(message: string, readonly status: number) { super(message); }
}
export class ChatNotStartedError extends Error {
    constructor(message: string, readonly retryable = true, readonly status?: number) { super(message); }
}
export function getRequestGeneration() { return requestGeneration; }
// 账号切换时取消旧请求，并用请求代数拦住迟到的响应。
export function invalidateRequests(user?: AuthUser) {
    requestGeneration++;
    sessionRequests.abort();
    sessionRequests = new AbortController();
    currentUser = user;
}

export interface ChatStreamOptions {
    turnId: string;
    musicState?: MusicPlayerState;
    signal?: AbortSignal;
    onEvent: (event: ChatStreamEvent) => void;
}

type RequestMode = 'session' | 'public' | 'logout' | 'session-mutation';
const chatNotStartedStatuses = new Set([403, 404, 409, 422, 429, 503]);
const terminalChatEvents = new Set(['done', 'error', 'cancelled']);

function buildFetchInit(options: RequestInit, mode: RequestMode, userSignal?: AbortSignal): RequestInit {
    // 写会话 Cookie 的请求需要正常结束，界面失效时只取消普通请求。
    const sessionBound = mode === 'session';
    const user = mode !== 'public' ? currentUser : undefined;
    const signals: AbortSignal[] = [];
    if (options.signal) signals.push(options.signal);
    if (userSignal) signals.push(userSignal);
    if (sessionBound) signals.push(sessionRequests.signal);
    return {
        ...options,
        credentials: 'same-origin',
        ...(signals.length ? {signal: signals.length === 1 ? signals[0] : AbortSignal.any(signals)} : {}),
        headers: {
            'Content-Type': 'application/json',
            // 账号头用于发现旧标签页，真正的登录身份由 Cookie 决定。
            ...(user ? {'X-Xiaowan-User': String(user.id)} : {}),
            ...options.headers,
        },
    };
}

function throwClassifiedFailure(
    path: string,
    response: Response,
    body: any,
    mode: RequestMode,
    generation: number,
    fallback: string,
    userSignal?: AbortSignal,
): never {
    const sessionBound = mode === 'session';
    if (sessionBound && generation !== requestGeneration) throw new CancelledRequestError();
    if (userSignal?.aborted || response.status === 499 || body?.detail?.code === 'CHAT_CANCELLED') {
        throw new UserCancelledChatError();
    }
    if (response.status === 401) {
        if ((sessionBound || mode === 'session-mutation') && generation === requestGeneration) {
            window.dispatchEvent(new Event('auth-required'));
        }
        throw new AuthRequiredError(typeof body?.detail === 'string' ? body.detail : '请先登录');
    }
    // 后端明确表示未开始处理时，才给原消息加上失败标记。
    if (path === '/chat/stream' && chatNotStartedStatuses.has(response.status) &&
        body?.detail?.code === 'CHAT_NOT_STARTED') {
        const retryable = response.status !== 422 && response.status !== 404;
        const message = response.status === 403
            ? '请先在设置中配置个人模型和 API Key'
            : response.status === 404
                ? '会话不存在或已删除'
                : retryable ? '消息尚未发送，请重试' : '消息尚未发送，请修改后重新发送';
        throw new ChatNotStartedError(
            typeof body.detail.message === 'string' ? body.detail.message : message,
            retryable,
            response.status,
        );
    }
    throw new HttpStatusError(typeof body?.detail === 'string' ? body.detail : fallback, response.status);
}

function normalizeTransportError(error: unknown): unknown {
    if (error && typeof error === 'object' && (error as {name?: string}).name === 'TimeoutError') {
        return new Error('请求超时，请稍后重试');
    }
    return error;
}

export async function requestJSON<T>(
    path: string,
    options: RequestInit,
    fallback: string,
    mode: RequestMode = 'session',
    userSignal?: AbortSignal,
): Promise<T> {
    const generation = requestGeneration;
    const sessionBound = mode === 'session';
    let response: Response;
    try {
        response = await fetch(`${base_url}${path}`, buildFetchInit(options, mode, userSignal));
    } catch (error) {
        if (sessionBound && generation !== requestGeneration) throw new CancelledRequestError();
        if (userSignal?.aborted) throw new UserCancelledChatError();
        throw normalizeTransportError(error);
    }
    const body = await response.json().catch(() => null);
    if (sessionBound && generation !== requestGeneration) throw new CancelledRequestError();
    if (userSignal?.aborted || response.status === 499 || body?.detail?.code === 'CHAT_CANCELLED') {
        throw new UserCancelledChatError();
    }
    if (!response.ok) {
        throwClassifiedFailure(path, response, body, mode, generation, fallback, userSignal);
    }
    if (body === null) throw new Error(fallback);
    return body as T;
}

export async function chatStreamAPI(
    userInput: string,
    conversationId: number | null,
    options: ChatStreamOptions,
): Promise<void> {
    const path = '/chat/stream';
    const generation = requestGeneration;
    const payload = {
        user_input: userInput,
        conversation_id: conversationId,
        turn_id: options.turnId,
        music_state: options.musicState,
    };
    let response: Response;
    try {
        response = await fetch(`${base_url}${path}`, buildFetchInit({
            method: 'POST',
            signal: AbortSignal.timeout(180000),
            headers: {Accept: 'text/event-stream, application/json'},
            body: JSON.stringify(payload),
        }, 'session', options.signal));
    } catch (error) {
        if (generation !== requestGeneration) throw new CancelledRequestError();
        if (options.signal?.aborted) throw new UserCancelledChatError();
        throw normalizeTransportError(error);
    }

    if (!response.ok) {
        const body = await response.json().catch(() => null);
        throwClassifiedFailure(path, response, body, 'session', generation, '聊天请求失败', options.signal);
    }
    if (generation !== requestGeneration) throw new CancelledRequestError();
    if (options.signal?.aborted) throw new UserCancelledChatError();
    if (!response.body) throw new Error('聊天响应流不可用');

    let terminated = false;
    try {
        await readSSEStream(response.body, frame => {
            if (generation !== requestGeneration) throw new CancelledRequestError();
            if (options.signal?.aborted) throw new UserCancelledChatError();
            let parsed: unknown;
            try {
                parsed = JSON.parse(frame.data);
            } catch {
                throw new Error('聊天响应流数据格式无效');
            }
            terminated = terminalChatEvents.has(frame.event);
            options.onEvent({event: frame.event, data: parsed} as ChatStreamEvent);
            return !terminated;
        });
    } catch (error) {
        if (generation !== requestGeneration) throw new CancelledRequestError();
        if (options.signal?.aborted) throw new UserCancelledChatError();
        throw normalizeTransportError(error);
    }

    if (generation !== requestGeneration) throw new CancelledRequestError();
    if (terminated) return;
    if (options.signal?.aborted) throw new UserCancelledChatError();
    throw new Error('聊天连接已中断，请稍后重试');
}

export function cancelChatAPI(turnId?: string) {
    return requestJSON<{ok: boolean; cancelled: boolean}>('/chat/cancel', {
        method: 'POST', signal: AbortSignal.timeout(10000),
        body: JSON.stringify(turnId ? {turn_id: turnId} : {}),
    }, '取消请求失败');
}

export function listConversationsAPI() {
    return requestJSON<{conversations: Conversation[]}>('/conversations', {
        method: 'GET', signal: AbortSignal.timeout(15000),
    }, '会话列表加载失败');
}

export function getConversationAPI(conversationId: number, beforeTurn?: number) {
    const path = `/conversations/${conversationId}` + (beforeTurn === undefined ? '' : `?before_turn=${beforeTurn}`);
    return requestJSON<{conversation: Conversation; turns: Turn[]; has_more: boolean}>(path, {
        method: 'GET', signal: AbortSignal.timeout(15000),
    }, '会话详情加载失败');
}

export function renameConversationAPI(conversationId: number, title: string) {
    return requestJSON<{conversation: Conversation}>(`/conversations/${conversationId}`, {
        method: 'PATCH', signal: AbortSignal.timeout(15000), body: JSON.stringify({title}),
    }, '重命名会话失败');
}

export function deleteConversationAPI(conversationId: number) {
    return requestJSON<{ok: boolean}>(`/conversations/${conversationId}`, {
        method: 'DELETE', signal: AbortSignal.timeout(15000),
    }, '删除会话失败');
}

export function clearHistoryAPI() {
    return requestJSON<{ok: boolean}>('/conversations', {method: 'DELETE'}, '清空聊天记录失败，请稍后重试');
}

export function deleteAccountAPI(current_password: string) {
    return requestJSON<{ok: boolean}>('/auth/account', {
        method: 'DELETE', body: JSON.stringify({current_password})
    }, '注销账户失败，请稍后重试', 'session-mutation');
}

export function personaAPI() {
    return requestJSON<PersonaInfo>('/persona', {
        method: 'GET', signal: AbortSignal.timeout(15000)
    }, '角色信息加载失败');
}

export function modelAPI(model: ModelInfo, testOnly = false, apiKey?: string, personal = false) {
    const options = {
        model_merchant: model.model_merchant,
        model_name: model.model_name,
        ...(model.base_url === undefined ? {} : {base_url: model.base_url}),
        ...(model.temperature === undefined ? {} : {temperature: model.temperature}),
        ...(model.max_tokens === undefined ? {} : {max_tokens: model.max_tokens}),
        ...(apiKey === undefined ? {} : {api_key: apiKey})
    };
    return requestJSON<{status: boolean; info: string; latency_ms?: number | null}>(`/model${personal ? '/personal' : ''}${testOnly ? '/test' : ''}`, {
        method: 'POST', signal: AbortSignal.timeout(30000),
        body: JSON.stringify(options)
    }, '模型配置请求失败');
}

export interface ModelPriceHint {
    input_price: number;
    output_price: number;
}

export interface ModelOptions {
    default_provider: string;
    providers: Record<string, {
        default_model: string;
        default_address: string;
        default_adapter?: 'openai' | 'dashscope';
        names: string[];
        saved_model: string | null;
        saved_address: string | null;
        saved_temperature?: number;
        saved_max_tokens?: number | null;
        has_saved_key: boolean;
        prices?: Record<string, ModelPriceHint>;
    }>;
}
export interface SavedSettings {
    model: ModelInfo | null;
    model_ready: boolean;
    preferences: Preferences;
    model_options?: ModelOptions;
}
export function settingsAPI(preferences?: Preferences): Promise<SavedSettings> {
    return requestJSON('/settings', {
        method: preferences ? 'POST' : 'GET', signal: AbortSignal.timeout(15000),
        ...(preferences ? {body: JSON.stringify(preferences)} : {})
    }, preferences ? '设置保存失败，请检查后端和配置文件。' : '设置读取失败，请稍后重试。');
}

export function memoryAPI(text?: string) {
    return requestJSON<{text: string}>('/settings/memory', {
        method: text === undefined ? 'GET' : 'PUT', signal: AbortSignal.timeout(15000),
        ...(text === undefined ? {} : {body: JSON.stringify({text})}),
    }, text === undefined ? '读取长期记忆失败，请重试。' : '保存长期记忆失败，请重试。');
}

export interface AuthUser { id: number; username: string; role: 'admin' | 'user'; }
export function loginAPI(username: string, password: string) {
    return requestJSON<{user: AuthUser}>('/auth/login', {
        method: 'POST', signal: AbortSignal.timeout(15000), body: JSON.stringify({username, password})
    }, '登录失败，请检查后端连接', 'public');
}
export function registerAPI(username: string, password: string, confirm_password: string) {
    return requestJSON<{user: AuthUser}>('/auth/register', {
        method: 'POST', signal: AbortSignal.timeout(15000), body: JSON.stringify({username, password, confirm_password})
    }, '注册失败，请检查输入后重试', 'public');
}
export function sessionAPI() {
    return requestJSON<{user: AuthUser | null; limits?: InputLimits}>('/auth/session', {
        method: 'GET', signal: AbortSignal.timeout(15000)
    }, '无法检查登录状态，请检查后端连接', 'public');
}
export function logoutAPI() {
    return requestJSON<{ok: boolean}>('/auth/logout', {
        method: 'POST', signal: AbortSignal.timeout(15000)
    }, '退出失败，请检查后端连接后重试', 'logout');
}

export type AvatarId = 'cat' | 'fox' | 'rabbit' | 'bear' | 'penguin' | 'frog';
export interface ProfileInfo {
    username: string;
    nickname: string;
    avatar_id: AvatarId;
    avatar_url: string;
    avatars: {id: AvatarId; name: string; url: string}[];
    default_avatar_id: AvatarId;
}
export function profileAPI(profile?: {nickname: string; avatar_id: AvatarId}) {
    return requestJSON<ProfileInfo>('/profile', {
        method: profile ? 'POST' : 'GET', signal: AbortSignal.timeout(15000),
        ...(profile ? {body: JSON.stringify(profile)} : {})
    }, profile ? '个人资料保存失败，请重试' : '个人资料读取失败，请重试');
}
export function changePasswordAPI(passwords: {current_password: string; new_password: string; confirm_password: string}) {
    return requestJSON<{ok: boolean}>('/auth/password', {
        method: 'POST', signal: AbortSignal.timeout(15000), body: JSON.stringify(passwords)
    }, '密码修改失败，请重试', 'session-mutation');
}
