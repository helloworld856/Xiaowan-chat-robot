<script setup lang="ts">
import {computed} from 'vue';
import MusicCard from './MusicCard.vue';
import type {Part, ToolPart} from '../ts/global_config.ts';
import {renderMarkdown} from '../ts/markdown.ts';
import {parseMusicToolPayload} from '../ts/music.ts';

const props = defineProps<{partId: string; part: Part; turnIndex: number | null}>();
const musicPayload = computed(() => {
    const part = props.part;
    return part.type === 'tool' && part.status === 'ok' && part.output
        ? parseMusicToolPayload(part.output)
        : null;
});

function formatToolStatus(status: ToolPart['status']): string {
    if (status === 'running') return '运行中';
    if (status === 'ok') return '已完成';
    return '失败';
}

function formatToolArgs(args: Record<string, unknown>): string {
    try {
        return JSON.stringify(args ?? {}, null, 2);
    } catch {
        return '{}';
    }
}
</script>

<template>
    <div v-if="part.type === 'text'"
        :id="partId"
        class="assistant-markdown md-body"
        v-html="renderMarkdown(part.text)"></div>
    <template v-else>
        <details :id="partId"
            class="tool-card" :data-status="part.status">
            <summary class="tool-card-summary">
                <span class="tool-card-chevron" aria-hidden="true"></span>
                <span class="tool-card-title">调用工具 · {{ part.name }}</span>
                <span class="tool-status-badge" :class="`is-${part.status}`">
                    <span class="tool-status-dot" aria-hidden="true"></span>
                    <span>{{ formatToolStatus(part.status) }}</span>
                </span>
            </summary>
            <div class="tool-card-body">
                <div class="tool-section">
                    <div class="tool-section-label">参数</div>
                    <pre class="tool-pre">{{ formatToolArgs(part.args) }}</pre>
                </div>
                <div v-if="part.output || part.status !== 'running'" class="tool-section">
                    <div class="tool-section-label">输出</div>
                    <pre class="tool-pre">{{ part.output || '（无输出）' }}</pre>
                </div>
            </div>
        </details>
        <MusicCard v-if="musicPayload" :payload="musicPayload" :turn-index="turnIndex" />
    </template>
</template>
