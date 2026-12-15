export type Sky = 'dawn' | 'day' | 'sunset' | 'stars' | 'rain' | 'snow';
export type Scene = 'off' | Sky;
export type Effect = 'fireworks' | 'petals' | 'meteors' | 'heart';

const commands = new Map<string, Effect>([
    ['/烟花', 'fireworks'], ['/撒花', 'petals'], ['/流星雨', 'meteors'], ['/比心', 'heart'],
    ['小晚，放烟花', 'fireworks'], ['小晚，撒花', 'petals'], ['小晚，来场流星雨', 'meteors'], ['小晚，比心', 'heart'],
]);

export function matchEffect(text: string): Effect | undefined {
    return commands.get(text.trim().replace(',', '，').replace(/[！!。]$/, ''));
}
