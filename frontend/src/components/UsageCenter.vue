<script setup lang="ts">
import {computed, ref, watch} from 'vue';
import AdminPanel from './AdminPanel.vue';
import {AuthRequiredError, CancelledRequestError, getRequestGeneration} from '../ts/api.ts';
import type {ConfirmOptions} from '../ts/dialogs.ts';
import {costLabel, count, modelKey, overviewAPI, summarizeUsage, usageAPI} from '../ts/usage.ts';
import type {Overview, UsageReport} from '../ts/usage.ts';

const props = defineProps<{
    isAdmin: boolean;
    showAlert: (message: string) => void;
    confirmAction: (options: ConfirmOptions) => Promise<string | null>;
}>();

type Tab = 'usage' | 'admin';
const dialog = ref<HTMLDialogElement | null>(null);
const tab = ref<Tab>('usage');
const loading = ref(false);
const saving = ref(false);
const loadError = ref('');
const overview = ref<Overview | null>(null);
const report = ref<UsageReport | null>(null);
const accountId = ref('');
const days = ref(7);
const model = ref('');
const day = ref('');
const dayButtons = ref<HTMLButtonElement[]>([]);
const byDate = ref(false);
let revision = 0;

const modelOptions = computed(() => [...new Map(report.value?.rows.map(row => [modelKey(row), row])).values()]);
const summary = computed(() => report.value && summarizeUsage(report.value, model.value));
const totals = computed(() => summary.value?.totals);
const selectedDay = computed(() => {
    const daily = summary.value?.daily;
    return daily?.find(item => item.date === day.value) ?? daily?.[daily.length - 1];
});
const details = computed(() => {
    if (!summary.value) return [];
    return byDate.value
        ? [...summary.value.daily].reverse().map(item => ({...item, name: item.date, provider: '', key: item.date}))
        : summary.value.models.map(item => ({...item, name: item.model, key: modelKey(item)}));
});

function navigateDay(event: KeyboardEvent, index: number) {
    const daily = summary.value?.daily;
    if (!daily) return;
    const target = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: daily.length - 1};
    if (!(event.key in target)) return;
    event.preventDefault();
    const next = target[event.key as keyof typeof target];
    if (!daily[next]) return;
    day.value = daily[next].date;
    dayButtons.value[next]?.focus();
}

async function load(refreshAccounts = false) {
    const request = ++revision;
    const generation = getRequestGeneration();
    const current = () => request === revision && generation === getRequestGeneration();
    loading.value = true;
    loadError.value = '';
    report.value = null;
    day.value = '';
    try {
        if (tab.value === 'admin') {
            const snapshot = await overviewAPI();
            if (current()) overview.value = snapshot;
        } else {
            const [usage, snapshot] = await Promise.all([
                usageAPI(days.value, props.isAdmin ? accountId.value : ''),
                props.isAdmin && (refreshAccounts || !overview.value) ? overviewAPI() : overview.value,
            ]);
            if (!current()) return;
            report.value = usage;
            overview.value = snapshot;
            if (!modelOptions.value.some(item => modelKey(item) === model.value)) model.value = '';
        }
    } catch (error) {
        if (current() && !(error instanceof AuthRequiredError || error instanceof CancelledRequestError)) {
            loadError.value = error instanceof Error ? error.message : '读取失败，请重试';
        }
    } finally {
        if (current()) loading.value = false;
    }
}

function reset() {
    revision++;
    if (dialog.value?.open) dialog.value.close();
    loading.value = saving.value = false;
    loadError.value = accountId.value = model.value = day.value = '';
    report.value = overview.value = null;
    tab.value = 'usage';
    days.value = 7;
    byDate.value = false;
}

function open(target: Tab = 'usage', id = '') {
    if (!dialog.value || saving.value || (!props.isAdmin && target === 'admin')) return;
    tab.value = target;
    accountId.value = props.isAdmin ? id : '';
    model.value = '';
    if (!dialog.value.open) dialog.value.showModal();
    return load();
}

function setDays(event: Event) {
    days.value = Number((event.target as HTMLSelectElement).value);
    return load();
}

function setAccount(event: Event) {
    accountId.value = (event.target as HTMLSelectElement).value;
    return load();
}

watch(() => props.isAdmin, reset);
defineExpose({open, reset});
</script>

<template>
    <dialog id="usage-center" ref="dialog" aria-labelledby="usage-title" :aria-busy="loading || saving"
        @cancel.prevent="!saving && reset()">
        <header class="uc-heading">
            <h2 id="usage-title">{{ tab === 'usage' ? '用量统计' : '管理员控制台' }}</h2>
            <button v-if="isAdmin" id="usage-admin" type="button" class="uc-link" :disabled="saving"
                @click="open(tab === 'usage' ? 'admin' : 'usage')">
                {{ tab === 'usage' ? '管理员控制台' : '用量统计' }}
            </button>
            <button id="usage-refresh" class="uc-icon" type="button" aria-label="刷新" title="刷新"
                :disabled="loading || saving" @click="load(true)">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10a8 8 0 1 0 0 5M20 4v6h-6"/></svg>
            </button>
            <button id="usage-close" class="uc-icon" type="button" aria-label="关闭" title="关闭"
                :disabled="saving" @click="reset">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>
            </button>
        </header>

        <div class="uc-body">
            <div v-if="tab === 'usage'" class="uc-filters">
                <select id="usage-days" :value="String(days)" aria-label="统计时间" :disabled="loading" @change="setDays">
                    <option value="1">今天</option>
                    <option v-for="n in [7, 30, 90]" :key="n" :value="String(n)">近 {{ n }} 天</option>
                </select>
                <select v-if="isAdmin" id="usage-account" :value="accountId" aria-label="统计账号"
                    :disabled="loading" @change="setAccount">
                    <option value="">我的账号</option>
                    <option value="0">全部账号</option>
                    <option v-for="account in overview?.accounts" :key="account.id" :value="String(account.id)">
                        {{ account.username }}
                    </option>
                </select>
                <select id="usage-model" v-model="model" aria-label="统计模型" :disabled="!modelOptions.length">
                    <option value="">全部模型</option>
                    <option v-for="item in modelOptions" :key="modelKey(item)" :value="modelKey(item)">
                        {{ item.provider }} · {{ item.model }}
                    </option>
                </select>
            </div>

            <p v-if="loading" class="uc-empty" role="status">正在读取…</p>
            <div v-else-if="loadError" class="uc-empty" role="alert">
                {{ loadError }} <button type="button" class="uc-link" @click="load(true)">重试</button>
            </div>
            <AdminPanel v-else-if="tab === 'admin' && isAdmin && overview" :overview="overview"
                :show-alert="showAlert" :confirm-action="confirmAction" @saving="saving = $event"
                @usage="open('usage', String($event))" />
            <template v-else-if="report && summary && totals">
                <div id="usage-quota" class="uc-line uc-muted">
                    <span>今日已用（全部模型） <strong>{{ count(report.used_today) }}</strong>
                        <template v-if="accountId !== '0'"> / {{ report.daily_limit === null ? '不限' : count(report.daily_limit) }}</template>
                        Token
                    </span>
                    <span v-if="report.daily_limit && report.used_today >= report.daily_limit" class="uc-danger">今日额度已用完</span>
                    <span>按北京时间统计</span>
                </div>
                <section id="usage-summary" class="uc-stats" aria-label="用量概览">
                    <div>
                        <span>总 Token</span>
                        <strong>{{ count(totals.total) }}</strong>
                        <small>{{ count(totals.requests) }} 次调用<template v-if="totals.estimated">，其中 {{ count(totals.estimated) }} 次用量为估算</template></small>
                    </div>
                    <div><span class="uc-dot uc-in">输入 Token</span><strong>{{ count(totals.input) }}</strong></div>
                    <div><span class="uc-dot uc-out">输出 Token</span><strong>{{ count(totals.output) }}</strong></div>
                    <div id="usage-cost">
                        <span>预估费用</span>
                        <strong>{{ costLabel(totals) }}</strong>
                        <small v-if="totals.unpriced && totals.unpriced < totals.requests">仅计已定价模型</small>
                    </div>
                </section>
                <p v-if="!totals.requests" class="uc-empty">这段时间暂无用量记录</p>
                <template v-else>
                    <section v-if="selectedDay" class="uc-trend" aria-label="每日 Token 趋势">
                        <div class="uc-line">
                            <h3>每日用量</h3>
                            <span id="usage-day-detail" class="uc-muted">
                                {{ selectedDay.date.slice(5) }} · 输入 {{ count(selectedDay.input) }} · 输出 {{ count(selectedDay.output) }} ·
                                {{ costLabel(selectedDay) }}<template v-if="selectedDay.unpriced && selectedDay.unpriced < selectedDay.requests">（部分）</template>
                            </span>
                        </div>
                        <div class="uc-bars" role="group" aria-label="使用左右方向键切换日期">
                            <button v-for="(item, i) in summary.daily" :id="'usage-day-' + item.date" :key="item.date"
                                ref="dayButtons" type="button" :aria-pressed="selectedDay.date === item.date"
                                :tabindex="selectedDay.date === item.date ? 0 : -1" @keydown="navigateDay($event, i)"
                                :aria-label="item.date + '，' + count(item.total) + ' Token，输入 ' + count(item.input) + '，输出 ' + count(item.output)"
                                @click="day = item.date" @focus="day = item.date" @mouseenter="day = item.date">
                                <span class="uc-out" :style="{height: item.output / summary.peak * 100 + '%'}"></span>
                                <span class="uc-in" :style="{height: item.input / summary.peak * 100 + '%'}"></span>
                            </button>
                        </div>
                        <div class="uc-line uc-muted uc-axis">
                            <span>{{ summary.daily[0].date }}</span>
                            <span v-if="report.days > 1">{{ report.today }}</span>
                        </div>
                    </section>
                    <div class="uc-line">
                        <h3>用量明细</h3>
                        <div class="uc-switch" role="group" aria-label="汇总方式">
                            <button type="button" :aria-pressed="!byDate" @click="byDate = false">按模型</button>
                            <button id="usage-by-date" type="button" :aria-pressed="byDate" @click="byDate = true">按天</button>
                        </div>
                    </div>
                    <div class="uc-table-wrap">
                        <table id="usage-details" aria-label="用量明细">
                            <thead><tr>
                                <th>{{ byDate ? '日期' : '模型' }}</th>
                                <th>调用次数</th><th>输入 Token</th><th>输出 Token</th><th>预估费用</th>
                            </tr></thead>
                            <tbody>
                                <tr v-for="item in details" :key="item.key">
                                    <th scope="row">{{ item.name }}<small v-if="item.provider">{{ item.provider }}</small></th>
                                    <td data-label="调用次数">{{ count(item.requests) }}</td>
                                    <td data-label="输入 Token">{{ count(item.input) }}</td>
                                    <td data-label="输出 Token">{{ count(item.output) }}</td>
                                    <td data-label="预估费用">{{ costLabel(item) }}<small v-if="item.unpriced && item.unpriced < item.requests">部分已定价</small></td>
                                </tr>
                            </tbody>
                        </table>
                    </div>
                    <p class="uc-muted">调用次数包含对话摘要。费用按当前单价回算，未定价的模型不计入费用。</p>
                </template>
            </template>
        </div>
    </dialog>
</template>

<style src="../styles/usage.css"></style>
