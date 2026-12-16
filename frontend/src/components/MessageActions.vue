<script setup lang="ts">
defineProps<{bubbleId: string; copied: boolean; locked: boolean; label: string}>();
defineEmits<{copy: []; quote: []}>();
</script>

<template>
    <div class="bubble-actions" role="group" :aria-label="label">
        <button :id="bubbleId + '-copy'" type="button" class="bubble-action-btn" aria-live="polite"
            :data-copied="copied" @click.stop="$emit('copy')">{{ copied ? '已复制' : '复制' }}</button>
        <button :id="bubbleId + '-quote'" type="button" class="bubble-action-btn"
            :disabled="locked" @click.stop="$emit('quote')">引用</button>
    </div>
</template>
