<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref} from 'vue';

const props = defineProps<{nickname?: string; botAvatar?: string; sequence: number}>();

function greetingsAt(date: Date) {
    const h = date.getHours();
    const weekend = date.getDay() === 0 || date.getDay() === 6;
    if (h < 5 || h >= 23) return ['夜深了', '还醒着呀', '睡前聊聊吗？', '我还在呢'];
    if (h < 9) return ['早上好', '早安', '昨晚睡得好吗？', weekend ? '周末早安' : '早呀'];
    if (h < 11) return ['上午好', '今天还顺利吗？', '见到你真好', weekend ? '周末愉快' : '上午好呀'];
    if (h < 14) return ['中午好', '午安', '午饭吃了吗？', weekend ? '周末午安' : '午间歇一会儿吧'];
    if (h < 17) return ['下午好', '来杯下午茶吗？', '下午过得怎么样？', weekend ? '周末愉快' : '来歇一会儿吧'];
    if (h < 18) return ['傍晚好', '快到晚饭时间啦', '今天过得怎么样？', weekend ? '周末过得好吗？' : '傍晚好呀'];
    return ['晚上好', '今天辛苦啦', '晚饭吃了吗？', weekend ? '周末过得怎么样？' : '今晚心情如何？'];
}

const now = ref(new Date());
const greeting = computed(() => {
    const choices = greetingsAt(now.value);
    const index = props.sequence % choices.length;
    const text = choices[index];
    const name = props.nickname?.trim();
    if (!name) return text;
    return index === 0 ? text + '，' + name : name + '，' + text;
});

let timer: ReturnType<typeof setInterval>;
onMounted(() => {
    timer = setInterval(() => { now.value = new Date(); }, 60_000);
});
onBeforeUnmount(() => clearInterval(timer));
</script>

<template>
    <div id="chat-empty-state" class="chat-empty-state">
        <div v-if="botAvatar" class="chat-empty-avatar">
            <img :src="botAvatar" alt="">
        </div>
        <h1 id="chat-empty-title" :key="greeting" class="chat-empty-title">{{ greeting }}</h1>
    </div>
</template>
