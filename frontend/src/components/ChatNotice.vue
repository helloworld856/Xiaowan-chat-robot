<script setup lang="ts">
import {ref} from 'vue';

defineProps<{id: string; message: string; detail?: string; action?: string; disabled?: boolean}>();
const emit = defineEmits<{action: []; expand: []}>();
const expanded = ref(false);

function toggleDetails() {
    expanded.value = !expanded.value;
    if (expanded.value) emit('expand');
}
</script>

<template>
    <div :id="id" class="chat-notice" role="status">
        <div class="notice-row">
            <div class="notice-label">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M21 12a9 9 0 0 1-9 9 10 10 0 0 1-4.3-1L3 21l1-4.7A9 9 0 0 1 12 3"/>
                    <path d="M16 4l.9.5M19.5 7l.5.9M10 10v4m4-4v4"/>
                </svg>
                <button v-if="detail" :id="id + '-toggle'" type="button" class="notice-toggle"
                    :aria-expanded="expanded" :aria-controls="id + '-detail'"
                    :title="expanded ? '收起详情' : '查看详情'" @click="toggleDetails">
                    {{ message }}
                    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor"
                        stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <path d="m4 6 4 4 4-4"/>
                    </svg>
                </button>
                <span v-else>{{ message }}</span>
            </div>
            <button v-if="action" :id="id + '-action'" type="button" class="notice-action"
                :disabled="disabled" @click="emit('action')">{{ action }}</button>
        </div>
        <p v-if="expanded && detail" :id="id + '-detail'" class="notice-detail">{{ detail }}</p>
    </div>
</template>

<style scoped>
.chat-notice {
    margin: 0 auto 1.35rem;
    max-width: 34rem;
    color: color-mix(in srgb, var(--bot-text) 76%, transparent);
    font-size: max(0.8125rem, calc(var(--chat-font-size, 1rem) * 0.8));
    line-height: 1.55;
    text-align: center;
    overflow-wrap: anywhere;
}

.notice-row, .notice-label, .notice-toggle {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 0.38rem;
}

.notice-row {
    flex-wrap: wrap;
    gap: 0.25rem 0.7rem;
}

svg { flex: none; }

button {
    border: 0;
    border-radius: 0.4rem;
    min-height: 2rem;
    background: transparent;
    color: inherit;
    font: inherit;
    cursor: pointer;
}

.notice-toggle { gap: 0.2rem; }
.notice-toggle:is(:hover, :focus-visible) { color: var(--bot-text); }
.notice-toggle[aria-expanded="true"] svg { transform: rotate(180deg); }
.notice-action {
    border-radius: 1rem;
    padding: 0.2rem 0.75rem;
    color: var(--select-accent);
    background: color-mix(in srgb, currentColor 8%, transparent);
    font-weight: 500;
}

.notice-action:enabled:hover { background: color-mix(in srgb, currentColor 14%, transparent); }
.notice-action:disabled { opacity: 0.55; cursor: default; }
button:focus-visible { outline: 2px solid var(--select-accent); outline-offset: 2px; }

.notice-detail {
    margin-top: 0.25rem;
    font-size: 0.95em;
    white-space: pre-wrap;
}
</style>
