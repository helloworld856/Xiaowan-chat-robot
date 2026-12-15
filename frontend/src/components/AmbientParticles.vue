<script setup lang="ts">
import type {Sky} from '../ts/scenes.ts';

defineProps<{sky: Sky; paused: boolean}>();

// 固定各粒子的相位和轨迹。切换主题时直接继承新配色，不重启动画。
const particles = Array.from({length: 56}, (_, i) => ({
    left: ((i * 75.488 + 8) % 100) + '%',
    '--y': ((i * 56.984 + 2) % 100) + '%',
    '--phase': -((i * 0.61803 + 0.2) % 1),
    '--speed': 0.8 + (i % 9) / 12,
    '--drift': (i % 2 ? -1 : 1) * (10 + i % 29) + 'px',
    '--size': 0.55 + (i % 7) / 12,
}));
</script>

<template>
    <div class="ambient" :class="{paused}" :data-sky="sky" aria-hidden="true">
        <i v-for="(style, index) in particles" :key="index" :style="style"></i>
    </div>
</template>

<style>
.ambient {
    position: fixed;
    inset: 0;
    pointer-events: none;
    overflow: hidden;
    color: var(--select-accent);
    --period: 7s;
    --motion: ambient-float;
    --strength: 0.42;
}
html:is(.theme1, .theme2, .theme3) .ambient-outside { color: #fff; --strength: 0.65; }
/* 白色主题的聊天面板不透明，单独把粒子放在面板背景和消息内容之间。 */
#chat-container:has(> .ambient-inside) { isolation: isolate; }
.ambient-inside {
    position: absolute;
    z-index: -1;
    mask-image: radial-gradient(ellipse at center, transparent 12%, #0007 45%, #000 80%);
}
.ambient i {
    position: absolute;
    top: var(--y);
    display: block;
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: currentColor;
    opacity: var(--strength);
    scale: var(--size);
    animation: var(--motion) calc(var(--speed) * var(--period)) linear infinite;
    animation-delay: calc(var(--phase) * var(--speed) * var(--period));
}
.ambient i:nth-child(3n) { --strength: 0.24; }
.ambient[data-sky="stars"] { --motion: ambient-twinkle; --period: 4s; --strength: 0.59; }
.ambient[data-sky="stars"] i:nth-child(odd) {
    width: 10px;
    height: 10px;
    clip-path: polygon(50% 0, 61% 39%, 100% 50%, 61% 61%, 50% 100%, 39% 61%, 0 50%, 39% 39%);
}
.ambient[data-sky="stars"] i:nth-child(even) { width: 3px; height: 3px; }
.ambient[data-sky="day"] i {
    width: 8px;
    height: 8px;
    background: radial-gradient(circle, currentColor, transparent 70%);
}
.ambient[data-sky="sunset"] { --period: 6s; --strength: 0.65; }
.ambient[data-sky="sunset"] i {
    color: color-mix(in srgb, #ffae20 78%, currentColor);
    box-shadow: 0 0 7px 2px #ffc341a3;
}
.ambient:is([data-sky="rain"], [data-sky="snow"], [data-sky="dawn"]) i { top: -28px; }
.ambient[data-sky="rain"] { --motion: ambient-rain; --period: 1.85s; }
.ambient[data-sky="rain"] i {
    width: 1.4px;
    height: 24px;
    background: linear-gradient(transparent, currentColor);
    border-radius: 1px;
}
.ambient[data-sky="snow"] { --motion: ambient-fall; --period: 12s; }
.ambient[data-sky="snow"] i {
    color: color-mix(in srgb, #7eb3e0 66%, currentColor);
    box-shadow: 0 0 3px currentColor;
}
html.theme4 .ambient[data-sky="snow"] i, html:is(.theme1, .theme2, .theme3) .ambient-outside[data-sky="snow"] i { color: white; }
.ambient[data-sky="dawn"] { --motion: ambient-fall; --period: 15s; }
.ambient[data-sky="dawn"] i {
    width: 8px;
    height: 13px;
    border-radius: 100% 0 100% 35%;
    color: color-mix(in srgb, #ff85b0 82%, currentColor);
}
.ambient.paused i { animation-play-state: paused; }
@keyframes ambient-twinkle {
    0%, 100% { opacity: 0.06; transform: scale(0.55); }
    50% { opacity: var(--strength); transform: scale(1.12); }
}
@keyframes ambient-float {
    0% { opacity: 0; transform: translate(0, 32px); }
    45% { opacity: var(--strength); }
    65% { transform: translate(var(--drift), -14px); }
    100% { opacity: 0; transform: translate(0, -52px); }
}
@keyframes ambient-rain {
    from { transform: translate(6vh, 0) rotate(7deg); }
    to { transform: translate(-6vh, calc(100vh + 36px)) rotate(7deg); }
}
@keyframes ambient-fall {
    0% { transform: translate(0, 0) rotate(0); }
    30% { transform: translate(var(--drift), 30vh) rotate(120deg); }
    70% { transform: translate(calc(-1 * var(--drift)), 70vh) rotate(260deg); }
    100% { transform: translate(0, calc(100vh + 36px)) rotate(360deg); }
}
@media (max-width: 900px) {
    .ambient-outside, .ambient-inside i:nth-child(n + 37) { display: none; }
}
@media (prefers-reduced-motion: reduce) {
    .ambient i { animation-play-state: paused; }
}
</style>
