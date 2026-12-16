import type {MusicPlayerCommand} from './music.ts';

export interface ModelInfo {
    model_name: string;
    model_merchant: string;
    base_url?: string;
    temperature?: number;
    max_tokens?: number | null;
}

export interface PersonaInfo {
    BOT_AVATAR: string;
    BOT_NAME: string;
    USER_AVATAR: string;
}

export interface Conversation {
    id: number;
    title: string;
    created_at: number;
    updated_at: number;
}

export interface TextPart {
    type: 'text';
    text: string;
}

export interface ToolPart {
    type: 'tool';
    id: string;
    name: string;
    args: Record<string, unknown>;
    status: 'running' | 'ok' | 'error';
    output: string;
}

export type Part = TextPart | ToolPart;
export type Emotion = 'calm' | 'happy' | 'shy' | 'angry' | 'hurt' | 'sleepy' | 'surprised' | 'caring';

export interface Turn {
    turn_index: number;
    emotion?: Emotion;
    user: string;
    answer: string;
    parts: Part[];
    created_at: number;
}

export type ChatStreamEvent =
    | {event: 'start'; data: {conversation_id: number | null; turn_id: string}}
    | {event: 'emotion'; data: {emotion: Emotion}}
    | {event: 'token'; data: {text: string}}
    | {event: 'tool_start'; data: {id: string; name: string; args: Record<string, unknown>}}
    | {event: 'tool_end'; data: {id: string; name: string; status: 'ok' | 'error'; output: string}}
    | {event: 'music_action'; data: MusicPlayerCommand}
    | {event: 'done'; data: {saved: boolean; conversation: Conversation | null; turn: Turn}}
    | {event: 'error'; data: {message: string}}
    | {event: 'cancelled'; data: Record<string, unknown>};

export interface InputLimits {
    password_min_length: number;
    password_max_length: number;
    max_nickname_chars: number;
    max_message_chars: number;
}

// 首次会话检查会应用服务端配置，兼容未返回限制的旧后端。
export const inputLimits: InputLimits = {
    password_min_length: 6,
    password_max_length: 15,
    max_nickname_chars: 32,
    max_message_chars: 8000
};
