<script setup lang="ts">
import DialogHeader from './DialogHeader.vue';
import {computed, nextTick, onBeforeUnmount, ref, watch} from 'vue';
import {clearHistoryAPI, getRequestGeneration, modelAPI, settingsAPI} from '../ts/api.ts';
import type {ModelOptions, SavedSettings} from '../ts/api.ts';
import {closeDialog, openDialog, resetDialog} from '../ts/dialogs.ts';
import type {ConfirmOptions, ShowAlert} from '../ts/dialogs.ts';
import type {ModelInfo} from '../ts/global_config.ts';
import type {Preferences} from '../ts/preferences.ts';

const props = defineProps<{
    isAdmin: boolean;
    preferences: Preferences;
    chatBusy: boolean;
    showAlert: ShowAlert;
    confirmAction: (options: ConfirmOptions) => Promise<string | null>;
}>();
const emit = defineEmits<{
    'preferences-change': [preferences: Preferences];
    'history-cleared': [];
    'clearing-history': [busy: boolean];
}>();

const settingsDialog = ref<HTMLDialogElement | null>(null);
const modelDialog = ref<HTMLDialogElement | null>(null);
const modelForm = ref<HTMLFormElement | null>(null);
const addressInput = ref<HTMLInputElement | null>(null);
const keyInput = ref<HTMLInputElement | null>(null);
const autofillSelector = ':is(:autofill, :-webkit-autofill)';

const preferenceDraft = ref<Preferences>({...props.preferences});
const preferencesDisabled = ref(true);
const modelOptions = ref<ModelOptions>();
const activeModel = ref<ModelInfo | null>(null);
const modelReady = ref(false);
const merchant = ref('deepseek');
const modelName = ref('');
const address = ref('');
const keyVisible = ref(false);
const modelOperation = ref<'test' | 'save' | null>(null);
const modelBusy = computed(() => modelOperation.value !== null);
const historyOperation = ref<'idle' | 'confirming' | 'clearing'>('idle');

let resetRevision = 0;
let modelRevision = 0;
let settingsLoadFailed = false;
let loadedAddress = '';
let typedApiKey = '';

const modelAction = computed(() => props.isAdmin ? '修改模型配置' : '配置个人模型');
const provider = computed(() => modelOptions.value?.providers[merchant.value]);
const hasSavedKey = computed(() => provider.value?.has_saved_key === true);
const activeAddress = computed(() => {
    const model = activeModel.value;
    return model?.base_url || (model && modelOptions.value?.providers[model.model_merchant]?.default_address) || '未配置';
});

function captureSession() {
    const generation = getRequestGeneration();
    const revision = resetRevision;
    return () => generation === getRequestGeneration() && revision === resetRevision;
}

function resetApiKey() {
    if (keyInput.value) keyInput.value.value = '';
    typedApiKey = '';
    keyVisible.value = false;
}

function discardAutofilledApiKey() {
    const input = keyInput.value;
    if (input && (input.value !== typedApiKey || input.matches(autofillSelector))) resetApiKey();
}

function trackApiKey(event: Event) {
    const {isTrusted, inputType} = event as InputEvent;
    const input = keyInput.value;
    // 浏览器填充的登录密码不能显示，也不能提交给模型接口。
    if (input && isTrusted && inputType && inputType !== 'insertReplacementText' && !input.matches(autofillSelector)) {
        typedApiKey = input.value;
    } else {
        resetApiKey();
    }
}

function toggleApiKey() {
    discardAutofilledApiKey();
    keyVisible.value = !keyVisible.value && Boolean(keyInput.value?.value);
}

function setProvider(preferredModel = '') {
    const selected = provider.value;
    const preferred = preferredModel || selected?.saved_model;
    modelName.value = preferred && selected?.names.includes(preferred) ? preferred : selected?.default_model || '';
    loadedAddress = selected?.saved_address || selected?.default_address || '';
    address.value = loadedAddress;
    resetApiKey();
}

function showAddressHelp() {
    const rule = props.isAdmin
        ? '自定义地址须经服务器批准，并兼容 OpenAI 接口。'
        : '自定义地址须使用公网 HTTPS，并兼容 OpenAI 接口。';
    props.showAlert(`${rule}\n清空接口地址可恢复厂商默认地址。更换或恢复地址时，请重新填写 API Key。`);
}

function applySettings(saved: SavedSettings, requestedModelRevision: number) {
    preferenceDraft.value = {...saved.preferences};
    emit('preferences-change', {...saved.preferences});
    // 迟到的读取可更新偏好，但不能覆盖用户刚切换的模型。
    if (requestedModelRevision === modelRevision) {
        modelOptions.value = saved.model_options;
        activeModel.value = saved.model;
        modelReady.value = saved.model_ready;
    }
}

async function open() {
    preferenceDraft.value = {...props.preferences};
    if (settingsDialog.value) openDialog(settingsDialog.value);
    if (!settingsLoadFailed) return;
    const isCurrent = captureSession();
    try {
        await load();
    } catch (error) {
        if (isCurrent()) props.showAlert(error instanceof Error ? error.message : '读取设置失败，请关闭后重试。', 'error');
    }
}

function closeSettings() {
    if (settingsDialog.value) return closeDialog(settingsDialog.value);
}

async function openModel() {
    const catalog = modelOptions.value;
    if (!catalog || modelBusy.value) return;
    const isCurrent = captureSession();
    const model = activeModel.value;
    const activeProvider = model && catalog.providers[model.model_merchant];
    merchant.value = activeProvider ? model.model_merchant : catalog.default_provider;
    setProvider(activeProvider ? model.model_name : undefined);
    await nextTick();
    if (isCurrent() && modelDialog.value) openDialog(modelDialog.value);
}

function closeModel() {
    if (modelBusy.value || !modelDialog.value) return;
    resetApiKey();
    return closeDialog(modelDialog.value);
}

async function load() {
    const isCurrent = captureSession();
    const requestedModelRevision = modelRevision;
    preferencesDisabled.value = true;
    settingsLoadFailed = false;
    try {
        const saved = await settingsAPI();
        if (!isCurrent()) return;
        applySettings(saved, requestedModelRevision);
        preferencesDisabled.value = false;
    } catch (error) {
        if (isCurrent()) settingsLoadFailed = true;
        throw error;
    }
}

async function savePreferences() {
    if (preferencesDisabled.value) return;
    const isCurrent = captureSession();
    const requestedModelRevision = modelRevision;
    preferencesDisabled.value = true;
    let success = false;
    try {
        const saved = await settingsAPI({...preferenceDraft.value});
        if (!isCurrent()) return;
        applySettings(saved, requestedModelRevision);
        success = true;
    } catch {
        if (!isCurrent()) return;
    } finally {
        if (isCurrent()) preferencesDisabled.value = false;
    }
    props.showAlert(success ? '偏好保存成功。' : '偏好保存失败，请重试。', success ? 'success' : 'error');
}

async function configureModel(testOnly: boolean) {
    if (modelBusy.value || !modelForm.value) return;
    discardAutofilledApiKey();
    const key = keyInput.value?.value.trim() || undefined;
    keyVisible.value = false;
    if (!key && !hasSavedKey.value) {
        keyInput.value?.focus();
        props.showAlert('请填写此厂商的 API Key', 'validation');
        return;
    }
    if (!modelName.value.trim()) {
        props.showAlert('请选择模型', 'validation');
        return;
    }
    if (addressInput.value?.validity?.typeMismatch) {
        addressInput.value.focus();
        props.showAlert('请输入有效的接口地址。', 'validation');
        return;
    }
    const isCurrent = captureSession();
    const selected = provider.value;
    const enteredAddress = address.value.trim();
    // 地址未改动时沿用服务端记录，清空或选回默认地址时恢复厂商协议。
    const base_url = enteredAddress === loadedAddress ? undefined
        : enteredAddress === selected?.default_address ? '' : enteredAddress;
    const model = {model_merchant: merchant.value, model_name: modelName.value.trim(), base_url};
    modelOperation.value = testOnly ? 'test' : 'save';
    let feedback: string;
    let success = false;
    try {
        const result = await modelAPI(model, testOnly, key, !props.isAdmin);
        if (!isCurrent()) return;
        success = result.status;
        feedback = result.info || (success ? (testOnly ? '模型连接正常。' : '模型配置已保存。') : '连接失败，请检查模型配置。');
        if (result.status && !testOnly) {
            modelRevision++;
            const savedProvider = modelOptions.value?.providers[model.model_merchant];
            const effectiveAddress = enteredAddress || savedProvider?.default_address || '';
            if (savedProvider) {
                savedProvider.saved_model = model.model_name;
                savedProvider.has_saved_key = true;
                savedProvider.saved_address = effectiveAddress;
            }
            activeModel.value = {...model, base_url: effectiveAddress};
            modelReady.value = true;
            resetApiKey();
            if (modelDialog.value) await closeDialog(modelDialog.value);
        }
    } catch {
        success = false;
        feedback = '请求失败或超时，请检查后端、接口地址和模型配置。';
    } finally {
        if (isCurrent()) modelOperation.value = null;
    }
    if (isCurrent()) props.showAlert(feedback, success ? 'success' : 'error');
}

async function clearHistory() {
    if (historyOperation.value !== 'idle') return;
    const busyMessage = '请等当前回复完成后再清空聊天记录。';
    if (props.chatBusy) {
        props.showAlert(busyMessage, 'warning');
        return;
    }
    const isCurrent = captureSession();
    historyOperation.value = 'confirming';
    try {
        const confirmed = await props.confirmAction({
            title: '确认清空聊天记录？',
            description: '此账户的所有聊天记录和聊天摘要将永久删除，且无法恢复。',
            action: '清空聊天记录',
            destructive: true
        });
        if (confirmed === null || !isCurrent()) return;
        if (props.chatBusy) {
            props.showAlert(busyMessage, 'warning');
            return;
        }

        historyOperation.value = 'clearing';
        emit('clearing-history', true);
        const result = await clearHistoryAPI();
        if (!isCurrent()) return;
        if (!result.ok) throw new Error('清空聊天记录失败，请稍后重试');
        emit('history-cleared');
        props.showAlert('聊天记录已清空。', 'success');
    } catch (error) {
        if (isCurrent()) {
            props.showAlert(error instanceof Error ? error.message : '清空聊天记录失败，请稍后重试', 'error');
        }
    } finally {
        if (isCurrent()) {
            if (historyOperation.value === 'clearing') emit('clearing-history', false);
            historyOperation.value = 'idle';
        }
    }
}

function reset() {
    resetRevision++;
    settingsLoadFailed = false;
    if (modelDialog.value) resetDialog(modelDialog.value);
    if (settingsDialog.value) resetDialog(settingsDialog.value);
    activeModel.value = null;
    modelOptions.value = undefined;
    modelReady.value = false;
    modelOperation.value = null;
    merchant.value = 'deepseek';
    setProvider();
    preferenceDraft.value = {
        send_shortcut: 'enter', theme: 'theme0', chat_font_size: 'standard', scene: 'off', emotion_mode: 'off',
    };
    preferencesDisabled.value = true;
    if (historyOperation.value === 'clearing') emit('clearing-history', false);
    historyOperation.value = 'idle';
}

watch(() => props.isAdmin, resetApiKey);
onBeforeUnmount(reset);
defineExpose({open, load, reset});
</script>

<template>
    <dialog id="setting-container" ref="settingsDialog" class="app-dialog" aria-labelledby="settings-title" @cancel.prevent="closeSettings">
        <DialogHeader title-id="settings-title" title="设置" close-id="settings-close" autofocus @close="closeSettings"/>
        <div class="setting-content">
            <div id="model-info-view">
                <h3>模型连接</h3>
                <div class="info-item">
                    <span>接口地址</span>
                    <span id="display-base-url">{{ activeAddress }}</span>
                </div>
                <div class="info-item">
                    <span>模型厂商</span>
                    <span id="display-merchant">{{ activeModel?.model_merchant || '未配置' }}</span>
                </div>
                <div class="info-item">
                    <span>模型名称</span>
                    <span id="display-model">{{ activeModel?.model_name || '未配置' }}</span>
                </div>
                <div class="info-item">
                    <span>模型状态</span>
                    <span id="display-model-status" :class="{ready: modelReady}">{{ modelReady ? '可用' : '未就绪' }}</span>
                </div>
                <button type="button" id="open-modify-btn" class="ui-button"
                    :disabled="!modelOptions" @click="openModel">
                    {{ modelAction }}
                </button>
            </div>

            <section id="preferences-panel">
                <form id="preferences-form" @submit.prevent="savePreferences">
                    <fieldset id="preferences-fields" :disabled="preferencesDisabled">
                        <legend>偏好</legend>
                        <div class="preference-row">
                            <span id="theme-label">主题</span>
                            <select id="theme-select" v-model="preferenceDraft.theme" class="settings-select ui-field" aria-labelledby="theme-label">
                                <option value="theme0">默认白</option>
                                <option value="theme1">海阔天空</option>
                                <option value="theme2">夏日海岸</option>
                                <option value="theme3">樱雨绵绵</option>
                                <option value="theme4">晚风夜色</option>
                            </select>
                        </div>
                        <div class="preference-row">
                            <span id="scene-label">背景动效</span>
                            <select id="scene-select" v-model="preferenceDraft.scene" class="settings-select ui-field" aria-labelledby="scene-label">
                                <option value="off">关闭</option>
                                <option value="dawn">花瓣</option>
                                <option value="day">浮光</option>
                                <option value="sunset">流萤</option>
                                <option value="stars">星光</option>
                                <option value="rain">细雨</option>
                                <option value="snow">飘雪</option>
                            </select>
                        </div>
                        <div class="preference-row">
                            <span id="emotion-mode-label">情绪表现</span>
                            <select id="emotion-mode" v-model="preferenceDraft.emotion_mode" class="settings-select ui-field" aria-labelledby="emotion-mode-label">
                                <option value="off">关闭</option>
                                <option value="avatar">仅表情</option>
                                <option value="full">完整情绪</option>
                            </select>
                        </div>
                        <div class="preference-row">
                            <span id="chat-font-size-label">聊天字号</span>
                            <select id="chat-font-size" v-model="preferenceDraft.chat_font_size" class="settings-select ui-field" aria-labelledby="chat-font-size-label">
                                <option value="small">小</option>
                                <option value="standard">标准</option>
                                <option value="large">大</option>
                            </select>
                        </div>
                        <div class="preference-row">
                            <span id="send-shortcut-label">发送快捷键</span>
                            <select id="send-shortcut" v-model="preferenceDraft.send_shortcut" class="settings-select ui-field" aria-labelledby="send-shortcut-label">
                                <option value="enter">Enter 发送</option>
                                <option value="ctrl_enter">Ctrl+Enter 发送</option>
                            </select>
                        </div>
                        <button type="submit" id="save-preferences" class="ui-button ui-primary">保存偏好</button>
                    </fieldset>
                </form>
            </section>

            <section id="chat-settings-panel" aria-labelledby="chat-settings-title">
                <h3 id="chat-settings-title">聊天设置</h3>
                <button id="clear-chat-history" class="ui-button ui-danger"
                    type="button" :disabled="historyOperation === 'clearing'" @click="clearHistory">
                    {{ historyOperation === 'clearing' ? '正在清空…' : '清空聊天记录' }}
                </button>
            </section>
        </div>
        <dialog id="model-edit-modal" ref="modelDialog" class="app-dialog" aria-labelledby="model-title" @cancel.prevent="closeModel">
            <DialogHeader title-id="model-title" :title="modelAction" close-id="model-close" :disabled="modelBusy" @close="closeModel"/>
            <form id="model-config-form" ref="modelForm" autocomplete="off" novalidate
                :aria-busy="modelBusy" @submit.prevent="configureModel(false)">
                <div class="form-group">
                    <label for="modelSelect">选择模型厂商</label>
                    <select id="modelSelect" v-model="merchant" class="settings-select ui-field" autofocus
                        :disabled="modelBusy" @change="setProvider()">
                        <option v-if="modelOptions?.providers.deepseek" value="deepseek">deepseek</option>
                        <option v-if="modelOptions?.providers.tongyi" value="tongyi">通义千问</option>
                    </select>
                </div>
                <div class="form-group">
                    <label for="modelName">模型名</label>
                    <select id="modelName" v-model="modelName" class="settings-select ui-field" required :disabled="modelBusy">
                        <option v-for="name in provider?.names" :key="name" :value="name">{{ name }}</option>
                    </select>
                </div>
                <div class="form-group">
                    <div class="model-address-heading">
                        <label for="model-base-url">接口地址</label>
                        <button id="model-address-help" type="button" class="ui-link"
                            :disabled="modelBusy" @click="showAddressHelp">地址说明</button>
                    </div>
                    <input id="model-base-url" class="ui-field" ref="addressInput" v-model="address" type="url" autocomplete="off"
                        spellcheck="false" :disabled="modelBusy">
                </div>
                <div class="form-group">
                    <label for="model-api-key">API Key</label>
                    <div class="model-key-field">
                        <input id="model-api-key" class="ui-field" ref="keyInput" :type="keyVisible ? 'text' : 'password'"
                            maxlength="1024" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"
                            :required="!hasSavedKey" :placeholder="hasSavedKey ? '********' : ''"
                            :disabled="modelBusy" @beforeinput="discardAutofilledApiKey" @input="trackApiKey">
                        <button type="button" id="toggle-model-key" class="ui-button"
                            aria-controls="model-api-key" :aria-label="keyVisible ? '隐藏 API Key' : '显示 API Key'"
                            :disabled="modelBusy" @click="toggleApiKey">
                            {{ keyVisible ? '隐藏' : '显示' }}
                        </button>
                    </div>
                </div>
                <div class="dialog-actions">
                    <button type="button" id="cancel-modify-btn" class="ui-button" :disabled="modelBusy" @click="closeModel">取消</button>
                    <button type="button" id="test-model-btn" class="ui-button" :disabled="modelBusy" @click="configureModel(true)">
                        {{ modelOperation === 'test' ? '正在测试…' : '测试连接' }}
                    </button>
                    <button type="submit" id="submit-model-btn" class="ui-button ui-primary" :disabled="modelBusy">
                        {{ modelOperation === 'save' ? '正在验证并保存…' : isAdmin ? '保存并切换' : '保存模型' }}
                    </button>
                </div>
            </form>
        </dialog>
    </dialog>
</template>
