<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, ref} from 'vue';
import {AuthRequiredError, CancelledRequestError, getRequestGeneration} from '../ts/api.ts';
import type {ConfirmOptions} from '../ts/dialogs.ts';
import {amount, count, modelKey, updateAccountAPI, updatePriceAPI} from '../ts/usage.ts';
import type {Account, Overview, Price} from '../ts/usage.ts';

const props = defineProps<{
    overview: Overview;
    showAlert: (message: string) => void;
    confirmAction: (options: ConfirmOptions) => Promise<string | null>;
}>();
const emit = defineEmits<{saving: [value: boolean]; usage: [accountId: number]}>();
const accounts = ref([...props.overview.accounts]);
const prices = ref([...props.overview.prices]);
const pricing = ref(false);
const search = ref('');
const editing = ref<Account | Price | null>(null);
const limit = ref('');
const inputPrice = ref('');
const outputPrice = ref('');
const firstInput = ref<HTMLInputElement[]>([]);
const busy = ref(false);
const notice = ref('');
const enabledCount = computed(() => accounts.value.filter(account => account.enabled).length);
const matches = (text: string) => text.toLowerCase().includes(search.value.trim().toLowerCase());
const accountList = computed(() => accounts.value.filter(account => matches(account.username)));
const priceList = computed(() => prices.value.filter(price => matches(price.provider + ' ' + price.model)));
const uptime = computed(() => {
    const time = props.overview.uptime_seconds;
    if (time < 60) return Math.floor(time) + ' 秒';
    const days = Math.floor(time / 86400);
    const hours = Math.floor(time / 3600) % 24;
    if (days) return count(days) + ' 天 ' + hours + ' 小时';
    return (hours ? hours + ' 小时 ' : '') + Math.floor(time / 60) % 60 + ' 分钟';
});

function selectPanel(next: boolean) {
    pricing.value = next;
    search.value = notice.value = '';
    editing.value = null;
}

function edit(item: Account | Price) {
    editing.value = item;
    notice.value = '';
    if ('id' in item) {
        limit.value = String(item.daily_limit ?? '');
    } else {
        inputPrice.value = String(item.input_price ?? '');
        outputPrice.value = String(item.output_price ?? '');
    }
    void nextTick(() => firstInput.value[0]?.focus());
}

let mounted = true;
onBeforeUnmount(() => { mounted = false; });

async function save(action: () => Promise<string>, confirmation?: ConfirmOptions) {
    if (busy.value) return;
    const generation = getRequestGeneration();
    const current = () => mounted && generation === getRequestGeneration();
    busy.value = true;
    emit('saving', true);
    notice.value = '';
    try {
        if (confirmation && (await props.confirmAction(confirmation) === null || !current())) return;
        const message = await action();
        if (!current()) return;
        editing.value = null;
        notice.value = message;
    } catch (error) {
        if (current() && !(error instanceof AuthRequiredError || error instanceof CancelledRequestError)) {
            props.showAlert(error instanceof Error ? error.message : '保存失败，请重试');
        }
    } finally {
        if (current()) {
            busy.value = false;
            emit('saving', false);
        }
    }
}

function toggle(account: Account) {
    if (account.role === 'admin') return;
    const action = account.enabled ? '停用' : '启用';
    return save(async () => {
        const updated = await updateAccountAPI(account.id, {enabled: !account.enabled});
        accounts.value[accounts.value.indexOf(account)] = updated;
        return updated.username + ' 已' + action;
    }, account.enabled ? {
        title: '停用账号 ' + account.username + '？',
        description: '此账号将无法登录，可在控制台重新启用。',
        action,
        destructive: true,
    } : undefined);
}

function saveLimit(account: Account) {
    const value = limit.value.trim();
    const daily_limit = value ? Number(value) : null;
    if (daily_limit !== null && (!/^\d+$/.test(value) || daily_limit < 1 || daily_limit > 1_000_000_000)) {
        props.showAlert('每日额度须为 1 至 1,000,000,000 的整数。留空表示不限。');
        return;
    }
    return save(async () => {
        const updated = await updateAccountAPI(account.id, {daily_limit});
        accounts.value[accounts.value.indexOf(account)] = updated;
        return updated.username + ' 的每日额度已更新';
    });
}

function savePrice(price: Price, clear = false) {
    const input = inputPrice.value.trim();
    const output = outputPrice.value.trim();
    const valid = (value: string) => /^(?:\d+|\d*\.\d{1,6})$/.test(value) && Number(value) <= 1_000_000;
    if (!clear && (!valid(input) || !valid(output))) {
        props.showAlert('请填写输入和输出单价，范围为 0 至 1,000,000 元，最多 6 位小数。');
        return;
    }
    const name = price.provider + ' · ' + price.model;
    return save(async () => {
        const updated = await updatePriceAPI({
            provider: price.provider, model: price.model,
            input_price: clear ? null : Number(input),
            output_price: clear ? null : Number(output),
        });
        prices.value[prices.value.indexOf(price)] = updated;
        return name + (clear ? ' 已取消定价' : ' 的单价已更新');
    }, clear ? {
        title: '取消定价？',
        description: name + ' 的历史用量将不再计入预估费用。',
        action: '取消定价',
        destructive: true,
    } : undefined);
}
</script>

<template>
    <section id="admin-status" class="uc-stats" aria-label="运行状态">
        <div><span>已启用 / 总账号</span><strong>{{ count(enabledCount) }} / {{ count(accounts.length) }}</strong></div>
        <div><span>连续运行</span><strong>{{ uptime }}</strong></div>
        <div><span>运行中 / 并发上限</span><strong>{{ count(overview.running) }} / {{ count(overview.capacity) }}</strong></div>
        <div><span>等待中 / 队列上限</span><strong>{{ count(overview.waiting) }} / {{ count(overview.queue_capacity) }}</strong></div>
    </section>
    <div class="uc-line uc-admin-tools">
        <div class="uc-switch" role="group" aria-label="管理选项">
            <button type="button" :aria-pressed="!pricing" :disabled="busy" @click="selectPanel(false)">账号管理</button>
            <button id="admin-prices" type="button" :aria-pressed="pricing" :disabled="busy" @click="selectPanel(true)">模型单价</button>
        </div>
        <input id="admin-search" v-model="search" type="search" :disabled="busy"
            :placeholder="pricing ? '搜索厂商或模型' : '搜索账号'" :aria-label="pricing ? '搜索厂商或模型' : '搜索账号'"
            @input="editing = null; notice = ''">
    </div>
    <p v-if="notice" class="uc-success" role="status">{{ notice }}</p>
    <template v-if="!pricing">
        <p class="uc-muted">输入和输出 Token 合并计算，北京时间 0 点重置。达到额度后暂停后续调用，已开始的调用可能超出额度。</p>
        <ul id="admin-accounts" class="uc-list" aria-label="账号列表">
            <li v-for="account in accountList" :key="account.id">
                <div class="uc-admin-row">
                    <div>
                        <strong>{{ account.username }}</strong>
                        <small :class="account.enabled ? 'uc-success' : 'uc-danger'">
                            {{ account.role === 'admin' ? '管理员' : '普通用户' }} · {{ account.enabled ? '已启用' : '已停用' }}
                        </small>
                    </div>
                    <div>
                        {{ count(account.used_today) }} / {{ account.daily_limit === null ? '不限' : count(account.daily_limit) }}
                        <small>今日已用 / 每日额度</small>
                    </div>
                    <div class="uc-actions">
                        <button type="button" class="uc-link" :disabled="busy" @click="emit('usage', account.id)">用量</button>
                        <button :id="'admin-edit-' + account.id" type="button" class="uc-link" :disabled="busy"
                            @click="edit(account)">设置额度</button>
                        <button v-if="account.role !== 'admin'" :id="'admin-toggle-' + account.id" type="button"
                            class="uc-link" :class="account.enabled ? 'uc-danger' : 'uc-success'" :disabled="busy"
                            @click="toggle(account)">{{ account.enabled ? '停用' : '启用' }}</button>
                    </div>
                </div>
                <form v-if="editing === account" id="admin-limit-form" class="uc-editor" @submit.prevent="saveLimit(account)">
                    <label>每日 Token 额度
                        <input id="admin-limit" ref="firstInput" v-model="limit" inputmode="numeric"
                            type="text" placeholder="留空表示不限" :disabled="busy" autocomplete="off">
                    </label>
                    <div class="uc-actions">
                        <button type="button" :disabled="busy" @click="editing = null">取消</button>
                        <button type="submit" class="uc-primary" :disabled="busy">保存</button>
                    </div>
                </form>
            </li>
        </ul>
        <p v-if="!accountList.length" class="uc-empty">没有匹配的账号</p>
    </template>
    <template v-else>
        <p class="uc-muted">每百万 Token 的人民币单价。更改单价后，历史用量的预估费用也会更新。</p>
        <ul id="admin-price-list" class="uc-list" aria-label="模型单价列表">
            <li v-for="(price, index) in priceList" :key="modelKey(price)">
                <div class="uc-admin-row uc-price">
                    <div><strong>{{ price.model }}</strong><small>{{ price.provider }}</small></div>
                    <div v-if="price.input_price !== null && price.output_price !== null">
                        输入 {{ amount(price.input_price) }}<small>输出 {{ amount(price.output_price) }}</small>
                    </div>
                    <span v-else class="uc-muted">未定价</span>
                    <button :id="'admin-price-edit-' + index" type="button" class="uc-link" :disabled="busy"
                        @click="edit(price)">设置单价</button>
                </div>
                <form v-if="editing === price" id="admin-price-form" class="uc-editor" @submit.prevent="savePrice(price)">
                    <label>输入单价（元）
                        <input id="admin-input-price" ref="firstInput" v-model="inputPrice" inputmode="decimal"
                            type="text" :disabled="busy" autocomplete="off">
                    </label>
                    <label>输出单价（元）
                        <input id="admin-output-price" v-model="outputPrice" inputmode="decimal"
                            type="text" :disabled="busy" autocomplete="off">
                    </label>
                    <div class="uc-actions">
                        <button v-if="price.input_price !== null" id="admin-price-clear" type="button"
                            class="uc-link uc-danger" :disabled="busy" @click="savePrice(price, true)">取消定价</button>
                        <button type="button" :disabled="busy" @click="editing = null">取消</button>
                        <button type="submit" class="uc-primary" :disabled="busy">保存</button>
                    </div>
                </form>
            </li>
        </ul>
        <p v-if="!priceList.length" class="uc-empty">暂无匹配模型</p>
    </template>
</template>
