<script setup lang="ts">
import {computed, ref} from 'vue';
import type {Emotion} from '../ts/global_config.ts';

const props = defineProps<{name: string; src?: string; emotion?: Emotion; animate: boolean}>();
const labels: Record<Emotion, string> = {
    calm: '平静', happy: '开心', shy: '害羞', angry: '生气',
    hurt: '委屈', sleepy: '困倦', surprised: '惊讶', caring: '关心',
};
const emotion = computed(() => {
    const key = props.emotion;
    return key && Object.prototype.hasOwnProperty.call(labels, key) ? key : undefined;
});
const title = computed(() => emotion.value ? `${props.name} · ${labels[emotion.value]}` : props.name);
const failed = ref(false);
const played = ref(false);
const image = computed(() => {
    // 表情图只匹配内置小晚头像。自定义人设仍使用自己的头像。
    if (failed.value || !emotion.value || !props.src?.endsWith('/avatars/xiaowan.png')) return props.src;
    return `/avatars/emotions/${emotion.value}.jpg`;
});
</script>

<template>
    <div class="assistant_avatar" :title="title" :data-emotion="emotion"
        :class="{reacting: animate && emotion && !played}" @animationend="played = true">
        <img :src="image" :alt="emotion ? title : '助手头像'" @error="failed = true">
    </div>
</template>

<style scoped>
/* 小尺寸圆框内优先保留眼睛和嘴部；自定义头像沿用原来的取景。 */
img[src^="/avatars/emotions/"] {
    transform: scale(1.35);
    transform-origin: 50% 56%;
}
@media (prefers-reduced-motion: no-preference) {
    .reacting { transform-origin: 50% 85%; animation: avatarNod 0.6s ease-in-out; }
    .reacting[data-emotion="happy"] { animation-name: avatarBounce; }
    .reacting[data-emotion="shy"] { animation: avatarSway 0.8s ease-in-out; }
    .reacting[data-emotion="angry"] { animation: avatarShake 0.38s ease-in-out; }
    .reacting[data-emotion="hurt"] { animation: avatarDip 0.72s ease-in-out; }
    .reacting[data-emotion="sleepy"] { animation: avatarDip 1.2s ease-in-out; }
    .reacting[data-emotion="surprised"] { animation: avatarPop 0.45s ease-out; }
    .reacting[data-emotion="caring"] { animation: avatarLean 0.85s ease-in-out; }
}
@keyframes avatarNod { 50% { transform: translateY(1px) scaleY(0.96); } }
@keyframes avatarBounce {
    30% { transform: translateY(-5px); }
    55% { transform: scale(1.04, 0.96); }
    75% { transform: translateY(-2px); }
}
@keyframes avatarSway {
    25% { transform: rotate(-9deg); }
    60% { transform: rotate(7deg); }
    82% { transform: rotate(-3deg); }
}
@keyframes avatarShake {
    15%, 55% { transform: translateX(-2px) rotate(-4deg); }
    35%, 75% { transform: translateX(2px) rotate(4deg); }
}
@keyframes avatarDip { 55% { transform: translateY(3px) rotate(-8deg); } }
@keyframes avatarPop {
    35% { transform: translateY(-3px) scale(1.13); }
    70% { transform: scale(0.96); }
}
@keyframes avatarLean { 45%, 65% { transform: rotate(9deg); } }
</style>
