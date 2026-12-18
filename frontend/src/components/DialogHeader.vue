<script setup lang="ts">
defineProps<{
    title: string;
    titleId: string;
    closeId?: string;
    disabled?: boolean;
    autofocus?: boolean;
}>();
defineEmits<{close: []}>();
</script>

<template>
    <header class="dialog-header">
        <slot name="leading"/>
        <h2 :id="titleId" :tabindex="autofocus ? -1 : undefined" :autofocus="autofocus">{{ title }}</h2>
        <slot/>
        <button :id="closeId" class="dialog-icon" type="button" :aria-label="'关闭' + title" title="关闭"
            :disabled="disabled" @click="$emit('close')">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>
        </button>
    </header>
</template>
