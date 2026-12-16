<script setup lang="ts">
import type {FeedbackKind} from '../ts/dialogs.ts';

defineProps<{kind: FeedbackKind}>();
const paths = {
    success: 'm7.5 12 3 3 6-6',
    info: 'M12 11v5m0-9v.2',
    warning: 'M12 7v6m0 3v.2',
    validation: 'M12 7v6m0 3v.2',
    error: 'm9 9 6 6m0-6-6 6',
};
</script>

<template>
    <svg class="feedback-icon" :data-kind="kind" viewBox="0 0 24 24" aria-hidden="true" fill="none"
        stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="9.5"/>
        <path :d="paths[kind]"/>
    </svg>
</template>
