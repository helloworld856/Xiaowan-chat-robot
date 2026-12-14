import {requestJSON} from './api.ts';

export interface ChatTool {
    name: string;
    title: string;
    description: string;
    enabled: boolean;
}

interface ToolSettings {
    tools: ChatTool[];
    warning?: string;
}

export function toolsAPI(enabled?: string[]) {
    return requestJSON<ToolSettings>('/tools', {
        method: enabled === undefined ? 'GET' : 'PUT',
        signal: AbortSignal.timeout(15000),
        ...(enabled === undefined ? {} : {body: JSON.stringify({enabled})}),
    }, enabled === undefined ? '无法读取工具设置，请重试' : '工具设置保存失败，请重试');
}
