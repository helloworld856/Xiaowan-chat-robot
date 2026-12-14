<script setup lang="ts">
import {computed, ref} from 'vue';
import {AuthRequiredError, CancelledRequestError, getRequestGeneration} from '../ts/api.ts';
import {toolsAPI, type ChatTool} from '../ts/tools.ts';

const props = defineProps<{showAlert: (message: string) => void}>();
const dialog = ref<HTMLDialogElement | null>(null);
const tools = ref<ChatTool[]>([]);
const loading = ref(false);
const saving = ref(false);
const error = ref('');
const warning = ref('');
const enabled = computed(() => tools.value.filter(item => item.enabled).map(item => item.name));
const allEnabled = computed(() => enabled.value.length === tools.value.length);
const changed = computed(() => !!warning.value || tools.value.some(item => item.enabled !== initial.value.has(item.name)));
const initial = ref(new Set<string>());
let revision = 0;

const icons: Record<string, string> = {
    get_current_time: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
    get_weather: 'M6 19a4 4 0 1 1 0-8 6 6 0 0 1 11.7 1A3.5 3.5 0 0 1 18 19ZM15 6a4 4 0 0 1 6 4',
    calculate: 'M6 3h12q1 0 1 1v16q0 1-1 1H6q-1 0-1-1V4q0-1 1-1ZM8 7h8M8 12h.3M12 12h.3M16 12h.3M8 16.5h.3M12 16.5h.3M16 16.5h.3',
    search_music: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6',
    play_music: 'M9 17V6l11-2v11M9 17a3 2.5 0 1 1-6 0 3 2.5 0 1 1 6 0ZM20 15a3 2.5 0 1 1-6 0 3 2.5 0 1 1 6 0Z',
    create_playlist: 'M3 5h16M3 11h10M3 17h7M17 13v8M13 17h8',
    control_player: 'M5 5l10 7-10 7ZM19 5v14',
};

function reset() {
    revision++;
    if (dialog.value?.open) dialog.value.close();
    loading.value = saving.value = false;
    tools.value = [];
    initial.value = new Set();
    warning.value = error.value = '';
}

async function request(selection?: string[]) {
    const id = ++revision;
    const generation = getRequestGeneration();
    const current = () => id === revision && generation === getRequestGeneration();
    const pending = selection === undefined ? loading : saving;
    pending.value = true;
    error.value = '';
    try {
        const settings = await toolsAPI(selection);
        if (!current()) return;
        if (selection === undefined) {
            tools.value = settings.tools.map(item => ({...item}));
            initial.value = new Set(enabled.value);
            warning.value = settings.warning ?? '';
        } else {
            reset();
            props.showAlert('工具设置已保存。');
        }
    } catch (reason) {
        if (current() && !(reason instanceof AuthRequiredError || reason instanceof CancelledRequestError)) {
            error.value = reason instanceof Error ? reason.message : '请求失败，请重试';
        }
    } finally {
        if (current()) pending.value = false;
    }
}

function open() {
    if (!dialog.value || dialog.value.open) return;
    dialog.value.showModal();
    return request();
}

function toggleAll() {
    const target = !allEnabled.value;
    for (const item of tools.value) item.enabled = target;
}

function save() {
    if (loading.value || saving.value || !changed.value) return;
    return request(enabled.value);
}

defineExpose({open, reset});
</script>

<template>
    <dialog id="tool-center" ref="dialog" aria-labelledby="tools-title" :aria-busy="loading || saving"
        @cancel.prevent="!saving && reset()">
        <form id="tool-form" @submit.prevent="save">
            <header class="tools-head">
                <h2 id="tools-title">工具管理中心</h2>
                <button class="tools-close" type="button" aria-label="关闭" :disabled="saving" @click="reset">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>
                </button>
            </header>
            <div class="tools-body">
                <p class="tools-intro">选择允许小晚调用的工具。设置仅对当前账号生效。</p>
                <p v-if="loading" role="status" class="tools-status">正在读取工具设置…</p>
                <template v-else-if="tools.length">
                    <p v-if="warning" role="alert" class="tools-status">{{ warning }}</p>
                    <div class="tools-summary">
                        <span aria-live="polite">已开启 {{ enabled.length }} / {{ tools.length }}</span>
                        <button id="tools-toggle-all" type="button" :disabled="saving" @click="toggleAll">
                            {{ allEnabled ? '全部关闭' : '全部开启' }}
                        </button>
                    </div>
                    <button v-for="item in tools" :key="item.name" :id="'tool-' + item.name" class="tools-item"
                        type="button" role="switch" :aria-checked="item.enabled" :aria-label="item.title"
                        :aria-describedby="'tool-description-' + item.name" :disabled="saving" @click="item.enabled = !item.enabled">
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons[item.name] || icons.calculate"/></svg>
                        <span>
                            <strong>{{ item.title }}</strong>
                            <small :id="'tool-description-' + item.name">{{ item.description }}</small>
                        </span>
                        <span class="tools-switch" aria-hidden="true"></span>
                    </button>
                </template>
            </div>
            <p v-if="error" class="tools-error" role="alert">
                {{ error }}
                <button v-if="!tools.length" id="tools-retry" type="button" @click="request()">重试</button>
            </p>
            <footer class="tools-actions">
                <button type="button" id="tools-cancel" :disabled="saving" @click="reset">取消</button>
                <button type="submit" id="tools-save" :disabled="loading || saving || !changed">
                    {{ saving ? '保存中…' : '保存' }}
                </button>
            </footer>
        </form>
    </dialog>
</template>

<style src="../styles/tool-center.css"></style>
