export type FeedbackKind = 'info' | 'success' | 'validation' | 'warning' | 'error';
export interface AlertAction {
    label: string;
    run: () => void;
    cancel?: () => void;
}
export type ShowAlert = (message: string, kind?: FeedbackKind, action?: AlertAction) => void;

// 提示可能排队显示，执行时再次检查所属的窗口和账号。
export function retryAction(current: () => boolean, retry: () => void, cancel: () => void): AlertAction {
    return {
        label: '重试',
        run: () => { if (current()) return retry(); },
        cancel: () => { if (current()) cancel(); },
    };
}

export interface ConfirmOptions {
    title: string;
    description: string;
    action: string;
    password?: boolean;
    destructive?: boolean;
    variant?: 'logout';
}

const pendingClosures = new WeakMap<HTMLDialogElement, symbol>();

export function openDialog(dialog: HTMLDialogElement) {
    pendingClosures.delete(dialog);
    dialog.classList.remove('closing');
    dialog.inert = false;
    dialog.classList.add('open');
    if (!dialog.open) dialog.showModal();
}

export function resetDialog(dialog: HTMLDialogElement) {
    pendingClosures.delete(dialog);
    if (dialog.open) dialog.close();
    dialog.classList.remove('open', 'closing');
    dialog.inert = false;
}

export async function closeDialog(dialog: HTMLDialogElement) {
    if (!dialog.open || dialog.classList.contains('closing')) return;
    const operation = Symbol();
    pendingClosures.set(dialog, operation);
    dialog.classList.add('closing');
    dialog.inert = true;
    const animations = [...dialog.getAnimations(), ...Array.from(dialog.children).flatMap(child => child.getAnimations())];
    await Promise.allSettled(animations.map(animation => animation.finished));
    if (pendingClosures.get(dialog) === operation) resetDialog(dialog);
}
