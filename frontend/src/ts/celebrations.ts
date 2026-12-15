import type {Effect} from './scenes.ts';

type Brush = CanvasRenderingContext2D;
const tau = Math.PI * 2;
const colors = ['#ff668f', '#ffbf57', '#95f5e6', '#b39bff', '#ff9561', '#8dd5ff'];
const sparks = Array.from({length: 144}, () => ({
    phase: Math.random(), speed: 0.62 + Math.random() * 0.38, x: Math.random(), y: Math.random(),
}));

function streak(ctx: Brush, x: number, y: number, dx: number, dy: number, color: string, size: number) {
    const trail = ctx.createLinearGradient(x, y, x + dx, y + dy);
    trail.addColorStop(0, color);
    trail.addColorStop(1, color + '00');
    ctx.strokeStyle = trail;
    ctx.lineWidth = size;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + dx, y + dy);
    ctx.stroke();
    ctx.fillStyle = '#fffaf0';
    ctx.beginPath();
    ctx.arc(x, y, size * 0.9, 0, tau);
    ctx.fill();
}

function fireworks(ctx: Brush, w: number, h: number, t: number) {
    const scale = Math.min(w, h, 840);
    for (let i = 0; i < 7; i++) {
        const elapsed = t - i * 0.48;
        if (elapsed < 0 || elapsed > 2.25) continue;
        const cx = [0.24, 0.75, 0.46, 0.15, 0.66, 0.88, 0.4][i] * w;
        const cy = [0.38, 0.33, 0.24, 0.5, 0.45, 0.28, 0.38][i] * h;
        const color = colors[i % colors.length];
        const age = elapsed - 0.52;
        ctx.globalAlpha = 1;
        if (age < 0) {
            streak(ctx, cx, cy + (h - cy) * (age / 0.52) ** 2, 0, 80, color, 3);
            continue;
        }
        const radius = scale * (0.19 + (i % 3) * 0.045);
        const travel = (time: number) => radius * (1 - Math.exp(-2.7 * time));
        const fall = (time: number) => scale * 0.088 * time ** 2;
        for (const spark of sparks) {
            ctx.globalAlpha = Math.min(1, Math.max(0, (1.73 * spark.speed - age) * 1.8));
            if (!ctx.globalAlpha) continue;
            const vx = Math.cos(spark.phase * tau) * spark.speed;
            const vy = Math.sin(spark.phase * tau) * spark.speed;
            const prev = Math.max(0, age - 0.14);
            const tail = travel(prev) - travel(age);
            streak(ctx, cx + vx * travel(age), cy + vy * travel(age) + fall(age),
                vx * tail, vy * tail + fall(prev) - fall(age), spark.x < 0.25 ? '#fff2c8' : color, 1 + spark.y * 1.6);
        }
    }
}

function meteors(ctx: Brush, w: number, h: number, t: number) {
    for (const [i, spark] of sparks.entries()) {
        const progress = (t - spark.phase * 4) / spark.speed;
        if (progress < 0 || progress > 1) continue;
        ctx.globalAlpha = Math.sin(progress * Math.PI);
        const dx = Math.min(240, w * 0.3) * spark.speed;
        streak(ctx, w * (spark.x * 1.4 - progress * 0.7), h * (spark.y - 0.32 + progress * 0.81),
            dx, -dx * 0.79, i % 4 ? '#b0e6ff' : '#ffd697', 1.2 + spark.speed);
    }
}

function petals(ctx: Brush, w: number, h: number, t: number, heart: boolean) {
    const scale = Math.min(w, h, 780);
    for (const [i, spark] of sparks.entries()) {
        const age = t - spark.phase * (heart ? 0.8 : 2.2);
        if (age < 0) continue;
        const a = tau * i / sparks.length;
        const flutter = Math.sin(age * 3 + spark.phase * 10);
        let x = w * spark.x + flutter * 50;
        let y = h * (age * 0.45 * spark.speed - 0.05);
        if (heart) {
            // 花瓣从外围聚成心形，短暂停留后飘散。
            const progress = Math.min(1, age / 1.45);
            const scatter = Math.max(0, age - 2.6) ** 2;
            const radius = scale * (0.015 + Math.sin(t * 6) * 0.00055) * (0.88 + spark.speed * 0.14);
            const targetX = w / 2 + radius * 16 * Math.sin(a) ** 3;
            const targetY = h * 0.42 - radius * (13 * Math.cos(a) - 5 * Math.cos(2*a) - 2 * Math.cos(3*a) - Math.cos(4*a));
            x = targetX + (spark.x - 0.5) * w * ((1 - progress) ** 2 + scatter);
            y = targetY + (spark.y - 0.5) * h * (1 - progress) ** 2 + scale * scatter * spark.speed * 0.42;
        }
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(spark.phase * tau + age * 2);
        ctx.scale((0.45 + 0.55 * Math.abs(flutter)) * spark.speed, spark.speed);
        ctx.fillStyle = ['#f45183', '#ff8fb5', '#ffc0d1', '#ff7599'][i % 4];
        ctx.beginPath();
        ctx.moveTo(0, 9);
        ctx.bezierCurveTo(-16, -1, -6, -13, 0, -7);
        ctx.bezierCurveTo(6, -13, 16, -1, 0, 9);
        ctx.fill();
        ctx.restore();
    }
}

export function drawEffect(ctx: Brush, width: number, height: number, t: number, kind: Effect) {
    const fade = Math.max(0, Math.min(1, (5.3 - t) * 1.6));
    ctx.save();
    if (kind === 'fireworks' || kind === 'meteors') {
        ctx.fillStyle = 'rgb(9 13 45 / 66%)';
        ctx.globalAlpha = Math.min(t * 3, fade);
        ctx.fillRect(0, 0, width, height);
        if (kind === 'fireworks') fireworks(ctx, width, height, t);
        else meteors(ctx, width, height, t);
    } else {
        ctx.globalAlpha = fade;
        petals(ctx, width, height, t, kind === 'heart');
    }
    ctx.restore();
}
