<script setup lang="ts">
import {onBeforeUnmount, onMounted, ref} from 'vue';
import {matchEffect, type Effect, type Scene} from '../ts/scenes.ts';
import AmbientParticles from './AmbientParticles.vue';
import {drawEffect} from '../ts/celebrations.ts';

withDefaults(defineProps<{scene?: Scene}>(), {scene: 'off'});
const paused = ref(document.hidden);
const celebration = ref<HTMLCanvasElement>();
const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
const messages = {fireworks: '烟花绽放', petals: '花瓣飘落', meteors: '流星划过夜空', heart: '小晚给你比心'};
const effect = ref<Effect>();
let stopCelebration = () => {};

function prepare(canvas: HTMLCanvasElement) {
    const width = window.innerWidth;
    const height = window.innerHeight;
    const ratio = Math.min(2, window.devicePixelRatio, Math.sqrt(3_500_000 / Math.max(1, width * height)));
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    const ctx = canvas.getContext('2d');
    ctx?.scale(ratio, ratio);
    return {ctx, width, height};
}

// 只有用户主动触发的短时彩蛋使用全屏画布。
function animate(canvas: HTMLCanvasElement, kind: Effect) {
    const {ctx, width, height} = prepare(canvas);
    if (!ctx) {
        endEffect();
        return () => {};
    }
    let frame = 0;
    let timer = 0;
    let last = -Infinity;
    const start = performance.now();
    function tick(now: number) {
        const t = (now - start) / 1000;
        if (t >= 5.3) return endEffect();
        if (now - last >= 16) {
            ctx!.clearRect(0, 0, width, height);
            drawEffect(ctx!, width, height, t, kind);
            last = now;
        }
        frame = requestAnimationFrame(tick);
    }
    if (motion.matches) {
        drawEffect(ctx, width, height, 2.25, kind);
        timer = window.setTimeout(endEffect, 1600);
    } else tick(start);
    return () => {
        cancelAnimationFrame(frame);
        window.clearTimeout(timer);
    };
}

function endEffect() {
    stopCelebration();
    effect.value = undefined;
    if (celebration.value) celebration.value.width = 1;
}

function playEffect(kind: Effect) {
    if (!celebration.value) return;
    endEffect();
    effect.value = kind;
    stopCelebration = animate(celebration.value, kind);
}

function trigger(text: string) {
    const kind = matchEffect(text);
    if (!kind) return false;
    playEffect(kind);
    return true;
}

function visibilityChanged() {
    paused.value = document.hidden;
    if (document.hidden) endEffect();
}

function motionChanged() {
    if (effect.value) playEffect(effect.value);
}

function escape(event: KeyboardEvent) {
    if (effect.value && event.key === 'Escape' && !event.isComposing) endEffect();
}

onMounted(() => {
    motion.addEventListener('change', motionChanged);
    document.addEventListener('visibilitychange', visibilityChanged);
    document.addEventListener('keydown', escape);
});
onBeforeUnmount(() => {
    endEffect();
    motion.removeEventListener('change', motionChanged);
    document.removeEventListener('visibilitychange', visibilityChanged);
    document.removeEventListener('keydown', escape);
});
defineExpose({trigger});
</script>

<template>
    <template v-if="scene !== 'off'">
        <AmbientParticles class="ambient-outside" :sky="scene" :paused="paused" />
        <Teleport defer to="#chat-container">
            <AmbientParticles class="ambient-inside" :sky="scene" :paused="paused" />
        </Teleport>
    </template>
    <canvas v-show="effect" id="chat-effect" ref="celebration" :data-effect="effect" aria-hidden="true"></canvas>
    <span class="scene-feedback" role="status">{{ effect ? messages[effect] : '' }}</span>
</template>

<style>
#chat-effect {
    position: fixed;
    inset: 0;
    z-index: 90;
    width: 100%;
    height: 100%;
    pointer-events: none;
}
.scene-feedback { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
