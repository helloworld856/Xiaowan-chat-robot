<script setup lang="ts">
import {onBeforeUnmount, onMounted, ref} from 'vue';
import {accountEntries as entries} from '../ts/account_menu.ts';

defineProps<{displayName: string; logoutBusy: boolean; loggingOut: boolean; isAdmin: boolean}>();
const emit = defineEmits(['profile', 'music', 'tools', 'usage', 'admin', 'settings', 'logout']);
const zone = ref<HTMLElement | null>(null);
const trigger = ref<HTMLButtonElement | null>(null);
const expanded = ref(false);

function focus() {
    trigger.value?.focus();
}

function reset() {
    expanded.value = false;
}

function closeOnFocusOut(event: FocusEvent) {
    if (event.relatedTarget instanceof Node && !zone.value?.contains(event.relatedTarget)) reset();
}

function choose(action: 'logout' | typeof entries[number]['key']) {
    reset();
    focus();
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
    <div id="menu-zone" ref="zone" @focusout="closeOnFocusOut">
        <button id="menuBtn" ref="trigger" type="button" title="账户与设置" aria-label="账户与设置" :aria-expanded="expanded" aria-controls="menu" :class="{active: expanded}" @click="expanded = !expanded">
            <svg viewBox="0 0 24 24" aria-hidden="true">
                <circle cx="12" cy="6" r="2"/>
                <circle cx="12" cy="12" r="2"/>
                <circle cx="12" cy="18" r="2"/>
            </svg>
        </button>
        <div id="menu" :inert="!expanded">
            <div class="account-info">当前账户：<span id="current-username">{{ displayName }}</span></div>
            <template v-for="entry in entries" :key="entry.key">
                <button v-if="entry.key !== 'admin' || isAdmin" :id="'menu-' + entry.key"
                    class="value" type="button" @click="choose(entry.key)">
                    <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"
                        stroke-linecap="round" stroke-linejoin="round"><path :d="entry.icon" /></svg>
                    <span>{{ entry.label }}</span>
                </button>
            </template>
            <button id="logout-btn" class="value" type="button" :disabled="logoutBusy" @click="choose('logout')">
                <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"
                    stroke-linecap="round" stroke-linejoin="round"><path d="M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h5m6-14 5 5-5 5m5-5H9"/></svg>
                {{ loggingOut ? '退出中…' : '退出登录' }}
            </button>
        </div>
    </div>
</template>
