// 只有标有 command 的入口会出现在聊天快捷指令里。
export const accountEntries = [
    {key: 'profile', label: '个人资料', icon: 'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2'},
    {key: 'music', label: '我的歌单', command: '/歌单', hint: '播放和管理歌单',
        icon: 'M3 5h10M3 10h10M3 15h6m8 2V4l5 2M17 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'},
    {key: 'tools', label: '工具管理', command: '/工具', hint: '选择可用工具',
        icon: 'M3 6h6m4 0h8M3 18h10m4 0h4M13 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm4 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z'},
    {key: 'usage', label: '用量统计', command: '/用量', hint: '查看用量与费用',
        icon: 'M3 3v18h18M8 16v-5m5 5V5m5 11V8'},
    {key: 'admin', label: '管理员控制台', icon: 'M12 2 4 5v6q0 7 8 11 8-4 8-11V5ZM8 12l3 3 5-6'},
    {key: 'settings', label: '设置', command: '/设置', hint: '模型与偏好',
        icon: 'M9 5l1-3h4l1 3 3 1 2 4-2 2 2 2-2 4-3 1-1 3h-4l-1-3-3-1-2-4 2-2-2-2 2-4z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0'},
] as const;

export const panelCommands = accountEntries.filter(entry => 'command' in entry);

export const memoryCommand = {
    key: 'memory', command: '/记住', hint: '查看或添加长期记忆',
    icon: 'M6 3h12a2 2 0 0 1 2 2v16l-8-5-8 5V5a2 2 0 0 1 2-2Z M9 9h6m-3-3v6',
} as const;

// 单独输入指令时只打开编辑器，后面跟空格或冒号才附加草稿。
export function memoryDraftFor(text: string): string | null {
    if (!text.startsWith(memoryCommand.command)) return null;
    const rest = text.slice(memoryCommand.command.length);
    if (!rest) return '';
    return /^[\s：:]/.test(rest) ? rest.slice(1).trim() : null;
}
