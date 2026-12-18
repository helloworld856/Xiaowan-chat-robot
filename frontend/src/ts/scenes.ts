export type Sky = 'dawn' | 'day' | 'sunset' | 'stars' | 'rain' | 'snow';
export type Scene = 'off' | Sky;
export const effectCommands = [
    {key: 'fireworks', command: '/烟花', hint: '点亮夜空', phrase: '小晚，放烟花',
        icon: 'M12 2v4m0 12v4M2 12h4m12 0h4M5 5l3 3m8 8 3 3m0-14-3 3m-8 8-3 3M12 10v4m-2-2h4'},
    {key: 'petals', command: '/撒花', hint: '花瓣飘落', phrase: '小晚，撒花',
        icon: 'M9 7a3 3 0 1 1 6 0 3.2 3.2 0 1 1 3 5 3.2 3.2 0 1 1-4 5 3.2 3.2 0 1 1-6 0 3.2 3.2 0 1 1-2-6 3.2 3.2 0 1 1 3-4ZM14 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0'},
    {key: 'meteors', command: '/流星雨', hint: '流星划过夜空', phrase: '小晚，来场流星雨',
        icon: 'M14 3 9 8m12-5-8 8m8-1-5 5M7 11l1.7 3.3L12 16l-3.3 1.7L7 21l-1.7-3.3L2 16l3.3-1.7Z'},
    {key: 'heart', command: '/比心', hint: '送你一颗花瓣爱心', phrase: '小晚，比心',
        icon: 'M12 21 3.8 13a5.5 5.5 0 0 1 7.8-7.8l.4.4.4-.4a5.5 5.5 0 0 1 7.8 7.8Z'},
] as const;

export type Effect = typeof effectCommands[number]['key'];

export function matchEffect(text: string): Effect | undefined {
    const input = text.trim().replace(',', '，').replace(/[！!。]$/, '');
    return effectCommands.find(item => input === item.command || input === item.phrase)?.key;
}
