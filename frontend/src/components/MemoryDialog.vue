<script setup lang="ts">
import {computed, ref} from 'vue';
import {getRequestGeneration, memoryAPI} from '../ts/api.ts';
import {openDialog, resetDialog, retryAction, type ConfirmOptions, type ShowAlert} from '../ts/dialogs.ts';
import DialogHeader from './DialogHeader.vue';

const props = defineProps<{
    showAlert: ShowAlert;
    confirmAction: (options: ConfirmOptions) => Promise<string | null>;
}>();

const limit = 500;
const dialog = ref<HTMLDialogElement | null>(null);
const saved = ref<string | null>(null);
const draft = ref('');
const length = computed(() => Array.from(draft.value.trim()).length);
const saving = ref(false);
let addition = '';
let revision = 0;

function reset() {
    revision++;
    if (dialog.value) resetDialog(dialog.value);
    saved.value = null;
    draft.value = addition = '';
    saving.value = false;
}

function captureSession() {
    const id = ++revision;
    const generation = getRequestGeneration();
    return () => id === revision && generation === getRequestGeneration();
}

async function load() {
    const current = captureSession();
    try {
        const {text} = await memoryAPI();
        if (!current()) return;
        saved.value = text;
        draft.value = [text, addition].filter(Boolean).join('\n');
    } catch (reason) {
        if (current()) props.showAlert(reason instanceof Error ? reason.message : '读取长期记忆失败，请重试。',
            'error', retryAction(current, load, reset));
    }
}

function open(note = '') {
    if (!dialog.value || dialog.value.open) return;
    addition = note;
    openDialog(dialog.value);
    return load();
}

async function save(text: string) {
    if (saved.value === null || saving.value || text === saved.value || (text && length.value > limit)) return;
    const current = captureSession();
    saving.value = true;
    try {
        if (!text) {
            const confirmed = await props.confirmAction({
                title: '清空长期记忆？',
                description: '从下一条消息起，所有会话都将停止使用这段记忆。已有聊天记录会保留。',
                action: '清空记忆', destructive: true,
            });
            if (!current() || confirmed === null) return;
        }
        await memoryAPI(text);
        if (!current()) return;
        reset();
        props.showAlert(text ? '长期记忆已保存，下次发送消息时生效。' : '长期记忆已清空。', 'success');
    } catch (reason) {
        if (current()) props.showAlert(reason instanceof Error ? reason.message : '保存长期记忆失败，请重试。', 'error');
    } finally {
        if (current()) saving.value = false;
    }
}

defineExpose({open, reset});
</script>

<template>
    <dialog id="memory-dialog" ref="dialog" class="app-dialog" aria-labelledby="memory-title"
        @cancel.prevent="!saving && reset()">
        <DialogHeader title-id="memory-title" title="长期记忆" close-id="memory-close"
            :disabled="saving" autofocus @close="reset" />
        <form id="memory-form" @submit.prevent="save(draft.trim())">
            <div class="memory-body">
                <template v-if="saved !== null">
                    <div class="memory-label">
                        <label for="memory-text">想让我记住什么？</label>
                        <span id="memory-count" :class="{'over-limit': length > limit}">{{ length }} / {{ limit }}</span>
                    </div>
                    <textarea id="memory-text" v-model="draft" class="ui-field" rows="5" autocomplete="off"
                        placeholder="比如，我不吃辣，喜欢清淡的面食。" :disabled="saving"
                        aria-describedby="memory-info memory-count" :aria-invalid="length > limit"></textarea>
                    <p id="memory-info">仅当前账号可用。每次聊天都会把这段内容发给当前模型，请勿填写密码等敏感信息。</p>
                </template>
                <p v-else role="status">正在读取长期记忆…</p>
            </div>
            <footer v-if="saved !== null" class="dialog-actions">
                <button v-if="saved" id="memory-clear" type="button" class="ui-button ui-danger"
                    :disabled="saving" @click="save('')">清空记忆</button>
                <button id="memory-save" type="submit" class="ui-button ui-primary"
                    :disabled="saving || length > limit || draft.trim() === saved">{{ saving ? '保存中…' : '保存记忆' }}</button>
            </footer>
        </form>
    </dialog>
</template>
