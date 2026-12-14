<script setup lang="ts">
import {onBeforeUnmount, onMounted, ref} from 'vue';

defineProps<{displayName: string; logoutBusy: boolean; loggingOut: boolean; isAdmin: boolean}>();
const emit = defineEmits(['profile', 'music', 'tools', 'usage', 'admin', 'settings', 'logout']);
const entries = [
    {key: 'music', label: '我的歌单', icon: 'M3 5h10M3 10h10M3 15h6m8 2V4l5 2M17 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'},
    {key: 'tools', label: '工具管理', icon: 'M3 6h6m4 0h8M3 18h10m4 0h4M13 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm4 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z'},
    {key: 'usage', label: '用量统计', icon: 'M3 3v18h18M8 16v-5m5 5V5m5 11V8'},
    {key: 'admin', label: '管理员控制台', icon: 'M12 2 4 5v6q0 7 8 11 8-4 8-11V5ZM8 12l3 3 5-6'},
] as const;
const zone = ref<HTMLElement | null>(null);
const trigger = ref<HTMLButtonElement | null>(null);
const expanded = ref(false);

function focus() {
    trigger.value?.focus();
}

function reset() {
    expanded.value = false;
}

function choose(action: 'profile' | 'settings' | 'logout' | typeof entries[number]['key']) {
    if (action !== 'logout') {
        reset();
        focus();
    }
    emit(action);
}

function handleClick(event: MouseEvent) {
    if (expanded.value && event.target instanceof Node && !zone.value?.contains(event.target)) reset();
}

function handleEscape(event: KeyboardEvent) {
    if (event.defaultPrevented || event.key !== 'Escape' || event.isComposing || event.keyCode === 229 ||
        !expanded.value || !zone.value?.contains(document.activeElement)) return;
    event.preventDefault();
    reset();
    focus();
}

onMounted(() => {
    document.addEventListener('click', handleClick);
    document.addEventListener('keydown', handleEscape);
});
onBeforeUnmount(() => {
    document.removeEventListener('click', handleClick);
    document.removeEventListener('keydown', handleEscape);
});

defineExpose({focus, reset});
</script>

<template>
    <div id="menu-zone" ref="zone">
        <button id="menuBtn" ref="trigger" type="button" title="菜单" aria-label="账户与设置" :aria-expanded="expanded" aria-controls="menu" :class="{active: expanded}" @click="expanded = !expanded">
            <svg viewBox="0 0 24 24" aria-hidden="true">
                <circle cx="12" cy="6" r="2"/>
                <circle cx="12" cy="12" r="2"/>
                <circle cx="12" cy="18" r="2"/>
            </svg>
        </button>
        <div id="menu" :inert="!expanded">
            <div class="account-info">当前账户：<span id="current-username">{{ displayName }}</span></div>
            <button class="value value1" type="button" @click="choose('profile')">
                <svg viewBox="0 0 16 16"><path d="m1.5 13v1a.5.5 0 0 0 .3379.4731 18.9718 18.9718 0 0 0 6.1621 1.0269 18.9629 18.9629 0 0 0 6.1621-1.0269.5.5 0 0 0 .3379-.4731v-1a6.5083 6.5083 0 0 0 -4.461-6.1676 3.5 3.5 0 1 0 -4.078 0 6.5083 6.5083 0 0 0 -4.461 6.1676zm4-9a2.5 2.5 0 1 1 2.5 2.5 2.5026 2.5026 0 0 1 -2.5-2.5zm2.5 3.5a5.5066 5.5066 0 0 1 5.5 5.5v.6392a18.08 18.08 0 0 1 -11 0v-.6392a5.5066 5.5066 0 0 1 5.5-5.5z" fill="currentColor"></path></svg>
                <span>个人资料</span>
            </button>
            <template v-for="entry in entries" :key="entry.key">
                <button v-if="entry.key !== 'admin' || isAdmin" :id="'menu-' + entry.key"
                    class="value" type="button" @click="choose(entry.key)">
                    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"
                        stroke-linecap="round" stroke-linejoin="round"><path :d="entry.icon" /></svg>
                    <span>{{ entry.label }}</span>
                </button>
            </template>
            <button class="value value2" type="button" @click="choose('settings')">
                <svg viewBox="0 0 32 32"><path d="m17.074 30h-2.148c-1.038 0-1.914-.811-1.994-1.846l-.125-1.635c-.687-.208-1.351-.484-1.985-.824l-1.246 1.067c-.788.677-1.98.631-2.715-.104l-1.52-1.52c-.734-.734-.78-1.927-.104-2.715l1.067-1.246c-.34-.635-.616-1.299-.824-1.985l-1.634-.125c-1.035-.079-1.846-.955-1.846-1.993v-2.148c0-1.038.811-1.914 1.846-1.994l1.635-.125c.208-.687.484-1.351.824-1.985l-1.068-1.247c-.676-.788-.631-1.98.104-2.715l1.52-1.52c.734-.734 1.927-.779 2.715-.104l1.246 1.067c.635-.34 1.299-.616 1.985-.824l.125-1.634c.08-1.034.956-1.845 1.994-1.845h2.148c1.038 0 1.914.811 1.994 1.846l.125 1.635c.687.208 1.351.484 1.985.824l1.246-1.067c.787-.676 1.98-.631 2.715.104l1.52 1.52c.734.734.78 1.927.104 2.715l-1.067 1.246c.34.635.616 1.299.824 1.985l1.634.125c1.035.079 1.846.955 1.846 1.993v2.148c0 1.038-.811 1.914-1.846 1.994l-1.635.125c-.208.687-.484 1.351-.824 1.985l1.067 1.246c.677.788.631 1.98-.104 2.715l-1.52 1.52c-.734.734-1.928.78-2.715.104l-1.246-1.067c-.635.34-1.299.616-1.985.824l-.125 1.634c-.079 1.035-.955 1.846-1.993 1.846zm-5.835-6.373c.848.53 1.768.912 2.734 1.135.426.099.739.462.772.898l.18 2.341 2.149-.001.18-2.34c.033-.437.347-.8.772-.898.967-.223 1.887-.604 2.734-1.135.371-.232.849-.197 1.181.089l1.784 1.529 1.52-1.52-1.529-1.784c-.285-.332-.321-.811-.089-1.181.53-.848.912-1.768 1.135-2.734.099-.426.462-.739.898-.772l2.341-.18h-.001v-2.148l-2.34-.18c-.437-.033-.8-.347-.898-.772-.223-.967-.604-1.887-1.135-2.734-.232-.37-.196-.849.089-1.181l1.529-1.784-1.52-1.52-1.784 1.529c-.332.286-.81.321-1.181.089-.848-.53-1.768-.912-2.734-1.135-.426-.099-.739-.462-.772-.898l-.18-2.341-2.148.001-.18 2.34c-.033.437-.347.8-.772.898-.967.223-1.887.604-2.734 1.135-.37.232-.849.197-1.181-.089l-1.785-1.529-1.52 1.52 1.529 1.784c.285.332.321.811.089 1.181-.53.848-.912 1.768-1.135 2.734-.099.426-.462.739-.898.772l-2.341.18.002 2.148 2.34.18c.437.033.8.347.898.772.223.967.604 1.887 1.135 2.734.232.37.196.849-.089 1.181l-1.529 1.784 1.52 1.52 1.784-1.529c.332-.287.813-.32 1.18-.089z" id="XMLID_1646_" fill="currentColor"></path><path d="m16 23c-3.859 0-7-3.141-7-7s3.141-7 7-7 7 3.141 7 7-3.141 7-7 7zm0-12c-2.757 0-5 2.243-5 5s2.243 5 5 5 5-2.243 5-5-2.243-5-5-5z" fill="currentColor" id="XMLID_1645_"></path></svg>
                <span>设置</span>
            </button>

            <button id="logout-btn" class="value" type="button" :disabled="logoutBusy" @click="choose('logout')">{{ loggingOut ? '退出中…' : '退出登录' }}</button>
        </div>
    </div>
</template>
