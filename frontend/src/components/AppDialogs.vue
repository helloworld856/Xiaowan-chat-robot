<script setup lang="ts">
import {nextTick, onBeforeUnmount, ref} from 'vue';
import {closeDialog, openDialog, resetDialog} from '../ts/dialogs.ts';
import FeedbackIcon from './FeedbackIcon.vue';
import type {AlertAction, ConfirmOptions, FeedbackKind} from '../ts/dialogs.ts';

const emit = defineEmits<{'alert-closed': []}>();
const logout = ref<HTMLDialogElement | null>(null);
const confirmation = ref<HTMLDialogElement | null>(null);
const alert = ref<HTMLDialogElement | null>(null);
const password = ref<HTMLInputElement | null>(null);
const options = ref<ConfirmOptions | null>(null);
const titles: Record<FeedbackKind, string> = {
    info: '提示', success: '操作成功', validation: '请检查输入', warning: '请注意', error: '操作未完成',
};
type AlertMessage = {text: string; kind: FeedbackKind; action?: AlertAction};
const activeAlert = ref<AlertMessage | null>(null);
const alertQueue: AlertMessage[] = [];
let pending: {dialog: HTMLDialogElement; resolve: (value: string | null) => void} | null = null;
let alertRevision = 0;

function clearPassword() {
    if (password.value) password.value.value = '';
}

function finishConfirmation(result: string | null) {
    if (!pending) return;
    const {dialog, resolve} = pending;
    pending = null;
    if (dialog.open) dialog.close();
    clearPassword();
    options.value = null;
    resolve(result);
}

function submitConfirmation() {
    const requiresPassword = options.value?.password;
    const currentPassword = requiresPassword ? password.value?.value ?? '' : '';
    if (requiresPassword && !currentPassword) {
        password.value?.focus();
        showAlert('请输入当前密码', 'validation');
        return;
    }
    finishConfirmation(currentPassword);
}

function confirmAction(next: ConfirmOptions) {
    const dialog = next.variant === 'logout' ? logout.value : confirmation.value;
    if (pending || !dialog) return Promise.resolve(null);
    clearPassword();
    options.value = next;
    return new Promise<string | null>(resolve => {
        const request = {dialog, resolve};
        pending = request;
        void nextTick(() => {
            if (pending === request) dialog.showModal();
        });
    });
}

function presentAlert() {
    activeAlert.value = alertQueue[0];
    const revision = ++alertRevision;
    void nextTick(() => {
        if (alert.value && revision === alertRevision) openDialog(alert.value);
    });
}

function showAlert(text: string, kind: FeedbackKind = 'info', action?: AlertAction) {
    alertQueue.push({text, kind, action});
    if (alertQueue.length === 1) presentAlert();
}

async function dismissAlert(accepted = false) {
    const dialog = alert.value;
    if (!dialog?.open || dialog.classList.contains('closing')) return;
    const revision = alertRevision;
    await closeDialog(dialog);
    if (revision !== alertRevision || dialog.open) return;
    const action = alertQueue.shift()?.action;
    if (alertQueue.length) presentAlert();
    else {
        activeAlert.value = null;
        emit('alert-closed');
    }
    if (accepted) return action?.run();
    action?.cancel?.();
}

function reset() {
    finishConfirmation(null);
    alertRevision++;
    alertQueue.length = 0;
    activeAlert.value = null;
    if (alert.value) resetDialog(alert.value);
}

onBeforeUnmount(reset);
defineExpose({confirmAction, showAlert, reset});
</script>

<template>
    <dialog id="logout-dialog" ref="logout" class="app-dialog confirm-dialog" role="alertdialog"
        aria-labelledby="logout-title" aria-describedby="logout-description" @cancel.prevent="finishConfirmation(null)">
        <h2 id="logout-title"><FeedbackIcon kind="info"/>{{ options?.title }}</h2>
        <p id="logout-description">{{ options?.description }}</p>
        <div class="dialog-actions">
            <button id="logout-cancel" class="ui-button" type="button" autofocus @click="finishConfirmation(null)">取消</button>
            <button id="logout-confirm" class="ui-button ui-primary" type="button" @click="finishConfirmation('')">{{ options?.action }}</button>
        </div>
    </dialog>
    <dialog id="data-confirm-dialog" ref="confirmation" class="app-dialog confirm-dialog" role="alertdialog"
        aria-labelledby="data-confirm-title" aria-describedby="data-confirm-description" @cancel.prevent="finishConfirmation(null)">
        <h2 id="data-confirm-title"><FeedbackIcon :kind="options?.destructive ? 'warning' : 'info'"/>{{ options?.title }}</h2>
        <p id="data-confirm-description">{{ options?.description }}</p>
        <form id="data-confirm-form" method="dialog" novalidate @submit.prevent="submitConfirmation">
            <label id="data-confirm-password-field" :hidden="!options?.password">
                <span>当前密码</span>
                <input id="data-confirm-password" ref="password" class="ui-field" name="current_password" type="password"
                    autocomplete="current-password" maxlength="512" required :disabled="!options?.password">
            </label>
            <div class="dialog-actions">
                <button id="data-confirm-cancel" class="ui-button" type="button" autofocus @click="finishConfirmation(null)">取消</button>
                <button id="data-confirm-submit" class="ui-button ui-primary" :class="{'ui-destructive': options?.destructive}"
                    type="submit" value="confirm">{{ options?.action }}</button>
            </div>
        </form>
    </dialog>
    <dialog id="alert-window-container" class="app-dialog confirm-dialog" ref="alert" role="alertdialog" aria-labelledby="alert-window-title"
        aria-describedby="alert-window-message" @cancel.prevent="dismissAlert()">
        <h2 id="alert-window-title"><FeedbackIcon :kind="activeAlert?.kind ?? 'info'"/>{{ titles[activeAlert?.kind ?? 'info'] }}</h2>
        <p id="alert-window-message">{{ activeAlert?.text }}</p>
        <div class="dialog-actions">
            <button id="alert-window-dismiss" type="button" class="ui-button" :class="{'ui-primary': !activeAlert?.action}"
                autofocus @click="dismissAlert()">{{ activeAlert?.action ? '取消' : '确定' }}</button>
            <button v-if="activeAlert?.action" id="alert-window-action" type="button" class="ui-button ui-primary"
                @click="dismissAlert(true)">{{ activeAlert.action.label }}</button>
        </div>
    </dialog>
</template>
