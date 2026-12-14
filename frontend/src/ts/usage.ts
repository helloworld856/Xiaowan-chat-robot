import {requestJSON} from './api.ts';

interface Model {
    provider: string;
    model: string;
}

export interface Price extends Model {
    input_price: number | null;
    output_price: number | null;
}

interface UsageRow extends Model {
    date: string;
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
    requests: number;
    estimated_requests: number;
    cost: number | null;
}

interface Quota {
    daily_limit: number | null;
    used_today: number;
}

export interface UsageReport extends Quota {
    days: number;
    today: string;
    account_id: number;
    rows: UsageRow[];
    prices: Price[];
}

export interface Account extends Quota {
    id: number;
    username: string;
    role: 'admin' | 'user';
    enabled: boolean;
}

export interface Overview {
    uptime_seconds: number;
    running: number;
    waiting: number;
    capacity: number;
    queue_capacity: number;
    accounts: Account[];
    prices: Price[];
}

export function usageAPI(days: number, accountId: string) {
    const query = new URLSearchParams({days: String(days)});
    if (accountId) query.set('account_id', accountId);
    return requestJSON<UsageReport>('/usage?' + query, {method: 'GET'}, '用量读取失败，请重试');
}

export function overviewAPI() {
    return requestJSON<Overview>('/admin/overview', {method: 'GET'}, '管理信息读取失败，请重试');
}

export function updateAccountAPI(id: number, changes: {enabled: boolean} | {daily_limit: number | null}) {
    return requestJSON<Account>('/admin/accounts/' + id, {
        method: 'PATCH', body: JSON.stringify(changes),
    }, '更新账号失败，请重试');
}

export function updatePriceAPI(price: Price) {
    return requestJSON<Price>('/admin/prices', {
        method: 'PUT', body: JSON.stringify(price),
    }, '保存单价失败，请重试');
}

export function modelKey(model: Model) {
    return JSON.stringify([model.provider, model.model]);
}

const integers = new Intl.NumberFormat('zh-CN');
const amounts = new Intl.NumberFormat('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 6});
export const count = (value: number) => integers.format(value);
export const amount = (value: number) => value > 0 && value < 0.000001 ? '< ¥0.000001' : '¥' + amounts.format(value);

function emptyTotals() {
    return {input: 0, output: 0, total: 0, requests: 0, estimated: 0, unpriced: 0, cost: 0};
}

type Totals = ReturnType<typeof emptyTotals>;

export function costLabel(value: Totals) {
    if (!value.requests) return '—';
    if (value.unpriced === value.requests) return '未定价';
    return amount(value.cost);
}

function accumulate(totals: Totals, row: UsageRow) {
    totals.input += row.input_tokens;
    totals.output += row.output_tokens;
    totals.total += row.total_tokens;
    totals.requests += row.requests;
    totals.estimated += row.estimated_requests;
    if (row.cost === null) totals.unpriced += row.requests;
    else totals.cost += row.cost;
}

export function summarizeUsage(report: UsageReport, selectedModel: string) {
    const totals = emptyTotals();
    // 服务端已按北京时间分日。日期运算以 UTC 零点为基准，避免浏览器时区或夏令时改变天数。
    const today = Date.parse(report.today + 'T00:00:00Z');
    const daily = Array.from({length: report.days}, (_, i) => ({
        date: new Date(today - (report.days - i - 1) * 86400000).toISOString().slice(0, 10),
        ...emptyTotals(),
    }));
    const byDate = new Map(daily.map(day => [day.date, day]));
    const byModel = new Map<string, Model & Totals>();
    for (const row of report.rows) {
        const key = modelKey(row);
        const day = byDate.get(row.date);
        if (!day || (selectedModel && key !== selectedModel)) continue;
        const model = byModel.get(key) ?? {provider: row.provider, model: row.model, ...emptyTotals()};
        accumulate(day, row);
        accumulate(model, row);
        accumulate(totals, row);
        byModel.set(key, model);
    }
    const models = [...byModel.values()].sort((a, b) => b.total - a.total);
    const peak = Math.max(1, ...daily.map(day => day.input + day.output));
    return {totals, daily, models, peak};
}
