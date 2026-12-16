<script setup lang="ts">
import FeedbackIcon from './FeedbackIcon.vue';
import type {FeedbackKind} from '../ts/dialogs.ts';

defineProps<{kind: FeedbackKind}>();
</script>

<template>
    <div class="inline-notice" :data-kind="kind" :role="kind === 'error' ? 'alert' : 'status'">
        <FeedbackIcon :kind="kind"/>
        <div><slot/></div>
    </div>
</template>
