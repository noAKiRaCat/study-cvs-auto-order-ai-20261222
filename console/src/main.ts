import { Component, ChangeDetectorRef, HostListener, OnDestroy, OnInit } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { FormsModule } from '@angular/forms';
import { Icon, Plot, spark, lines, donut, costs, green, blue, amber, purple, colors } from './charts';

type Order = {
  store_id: number;
  product_id: number;
  order_date: string;
  ai_predicted_sales: number;
  ai_recommended_qty: number;
  rule_based_qty: number;
  human_final_qty: number | null;
  status: 'DRAFT' | 'APPROVED';
  llm_reason_jp: string | null;
  version: string;
  qty: number | null;
  selected: boolean;
};
type Daily = {
  day: string;
  revenue: number;
  opening: number;
  remaining: number;
  sold: number;
  waste: number;
  stockout_rate: number;
};
type Product = { product_id: number; product_name: string; category: string; shelf_life_days: number };
type Store = { store_id: number; store_name: string; store_type: string; region: string };
type Job = {
  job_execution_id: number;
  job_name: string;
  target_date: string;
  status: string;
  records_processed: number;
  duration_ms: number | null;
  error_message: string | null;
  started_at: string;
};
type Metric = {
  title: string;
  amount: string;
  icon: string;
  color: string;
  delta: number | null;
  plot: any;
};
const pages = [
  ['home', '经营概览', 'LayoutDashboard'],
  ['stock', '销售与库存', 'Boxes'],
  ['forecast', 'AI 销量预测', 'ChartNoAxesCombined'],
  ['orders', '发注审核', 'ClipboardCheck'],
  ['compare', '策略对比', 'GitCompareArrows'],
  ['jobs', 'Batch 监控', 'Activity'],
];
const category: Record<string, string> = {
  ONIGIRI: '饭团',
  BEVERAGE: '饮品',
  BENTO: '便当',
  HOT_SNACK: '热食',
  DAILY: '日配与日用',
};
const sum = (a: any[], field: string) => a.reduce((s, v) => s + Number(v[field]), 0);
const num = (n: number) => Number(n).toLocaleString('en-US', { maximumFractionDigits: 2 });
const pct = (n: number) => (n > 0 && n < 0.0005 ? '<0.05%' : Number(n * 100).toFixed(1) + '%');
const money = (n: number) => '¥' + num(n);
const dateShort = (iso: string) => iso?.replaceAll('-', '.');
const status: Record<string, string> = {
  APPROVED: '已批准',
  DRAFT: '待审核',
  RUNNING: '运行中',
  SUCCESS: '成功',
  FAILED: '失败',
};
async function api(url: string, body?: any) {
  const result = await fetch(
    url,
    body
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CVS-Console': '1' },
          body: JSON.stringify(body),
        }
      : {},
  );
  const data = await result.json();
  if (!result.ok)
    throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请检查输入和数据源');
  return data;
}

@Component({ selector: 'app-root', imports: [FormsModule, Icon, Plot], templateUrl: './app.html' })
export class App implements OnInit, OnDestroy {
  pages = pages;
  page = 0;
  mobile = false;
  title = '';
  ctx: any;
  stores: Store[] = [];
  products: Product[] = [];
  stock: any[] = [];
  metrics: Metric[] = [];
  daily: Daily[] = [];
  mix: any[] = [];
  mixTotal = 0;
  chart: any;
  ring: any;
  costChart: any;
  comparison: any;
  forecast: any;
  history: any[] = [];
  jobs: Job[] = [];
  orders: Order[] = [];
  preview: Order[] = [];
  store = 0;
  sku = 1;
  filterProduct = 0;
  end = '';
  day = '';
  range = 14;
  horizon = 30;
  fee: number | null = 50000;
  loading = true;
  saving = false;
  error = '';
  toast = '';
  dialog = '';
  selectedOrder?: Order;
  job?: Job;
  query = '';
  tab = 'ALL';
  batchType = '';
  index = 0;
  size = 10;
  auto = true;
  private tick?: number;
  private sequence = 0;
  private toastTimer?: number;
  private orderSearch = '';
  num = num;
  pct = pct;
  money = money;
  dateShort = dateShort;
  category = category;
  status = status;
  colors = colors;
  constructor(private cd: ChangeDetectorRef) {}
  ngOnInit() {
    this.restorePage();
    this.refresh();
    this.tick = window.setInterval(() => {
      if (this.page === 5 && this.auto && !this.loading && !this.dialog) this.loadJobs();
    }, 15000);
  }
  ngOnDestroy() {
    clearInterval(this.tick);
    clearTimeout(this.toastTimer);
  }
  @HostListener('window:hashchange') route() {
    this.restorePage();
    this.resetFilters();
    if (this.page === 3) this.query = this.orderSearch;
    this.orderSearch = '';
    if (this.ctx) this.load();
  }
  reviewProduct() {
    this.store = this.store || 1;
    this.orderSearch = this.forecast.product_name;
    this.nav(3);
  }
  @HostListener('document:keydown.escape') close() {
    this.dialog = '';
    this.mobile = false;
  }
  restorePage() {
    this.page = Math.max(
      0,
      pages.findIndex((p) => p[0] === location.hash.slice(1)),
    );
    this.title = pages[this.page][1];
    document.title = this.title + ' · MiseFlow';
  }
  nav(i: number) {
    this.close();
    if (this.page !== i) location.hash = pages[i][0];
  }
  resetFilters() {
    this.tab = 'ALL';
    this.query = '';
    this.index = 0;
    this.batchType = '';
    this.error = '';
    this.close();
  }
  note(message: string) {
    this.toast = message;
    clearTimeout(this.toastTimer);
    this.toastTimer = window.setTimeout(() => {
      this.toast = '';
      this.cd.markForCheck();
    }, 3200);
  }
  async refresh() {
    this.loading = true;
    this.error = '';
    this.cd.markForCheck();
    try {
      const ctx = await api('/manage/context');
      if (!ctx.dates.length) throw Error('找不到销售分区，请先运行销售 ETL');
      this.ctx = ctx;
      this.stores = ctx.stores;
      this.products = ctx.products;
      this.end = ctx.dates.includes(this.end) ? this.end : ctx.dates.at(-1);
      this.day = ctx.order_dates.includes(this.day) ? this.day : ctx.order_dates[0] || '';
      await Promise.all([this.loadOrders(), this.loadJobs()]);
      await this.load();
    } catch (e) {
      this.fail(e);
    } finally {
      this.loading = false;
      this.cd.markForCheck();
    }
  }
  fail(e: unknown) {
    this.error = e instanceof Error ? e.message : '请求失败';
    this.cd.markForCheck();
  }
  async loadJobs() {
    try {
      this.jobs = await api('/manage/jobs');
      if (this.page === 5) this.error = '';
    } catch (e) {
      this.fail(e);
    } finally {
      this.cd.markForCheck();
    }
  }
  async loadOrders() {
    const date = this.day;
    const data = date ? await api('/manage/orders?day=' + date) : [];
    if (date !== this.day) return;
    this.orders = data.map((o: Order) => ({
      ...o,
      qty: o.human_final_qty ?? o.ai_recommended_qty,
      selected: false,
    }));
    this.updatePreview();
    this.index = 0;
  }
  updatePreview() {
    this.preview = this.scope.filter((o) => o.status === 'DRAFT').slice(0, 5);
  }
  async changeDay() {
    this.loading = true;
    this.error = '';
    this.orders = [];
    this.resetFilters();
    try {
      await this.loadOrders();
    } catch (e) {
      this.fail(e);
    } finally {
      this.loading = false;
      this.cd.markForCheck();
    }
  }
  async load() {
    const seq = ++this.sequence;
    this.error = '';
    this.loading = true;
    this.index = 0;
    this.updatePreview();
    this.cd.markForCheck();
    try {
      if (this.page === 0 || this.page === 1) {
        const data = await api(
          '/manage/sales?end=' +
            this.end +
            '&days=' +
            this.range +
            '&store_id=' +
            this.store +
            '&product_id=' +
            (this.page === 1 ? this.filterProduct : 0),
        );
        if (seq === this.sequence) this.sales(data);
      } else if (this.page === 2) {
        const store = this.store || 1;
        const [history, future] = await Promise.all([
          api('/manage/prediction?store_id=' + store + '&product_id=' + this.sku + '&days=' + this.horizon),
          api('/predict', {
            as_of_date: this.ctx.dates.at(-1),
            store_id: store,
            product_id: this.sku,
            explain: true,
            language: 'zh',
          }),
        ]);
        if (seq !== this.sequence) return;
        if (!history.length || history.at(-1).day !== future.as_of_date)
          throw Error('回测与最新分区不同步，请重新运行 analytics.backtest');
        this.history = history;
        this.forecast = { ...future.items[0], day: future.target_date, model: future.trained_through };
        this.chart = lines(
          [...history.map((r: any) => r.day), this.forecast.day],
          [
            { name: '实际销量', data: [...history.map((r: any) => r.observed), null], color: green },
            {
              name: 'AI 预测',
              data: [...history.map((r: any) => +r.forecast.toFixed(2)), this.forecast.ai_predicted_sales],
              color: purple,
              dash: true,
            },
          ],
        );
      } else if (this.page === 4) {
        if (this.fee === null || !Number.isInteger(this.fee) || this.fee < 0 || this.fee > 100000000) {
          this.fee = this.comparison?.investment ?? 50000;
          this.note('请输入 0 至 100,000,000 之间的整数投入金额');
          return;
        }
        const result = await api(
          '/manage/comparison?days=' + this.horizon + '&store_id=' + this.store + '&investment=' + this.fee,
        );
        if (seq !== this.sequence) return;
        this.comparison = result;
        const daily = (p: string) => result.daily.filter((r: any) => r.policy === p);
        this.chart = lines(
          daily('AI').map((r: any) => r.day),
          ['AI', 'Rule'].map((p, i) => ({
            name: p,
            data: daily(p).map((r: any) => r.waste_cost + r.lost_cost),
            color: i ? blue : green,
          })),
          '¥',
        );
        this.costChart = costs(result.policy.Rule, result.policy.AI, result.investment);
      }
    } catch (e) {
      if (seq === this.sequence) this.fail(e);
    } finally {
      if (seq === this.sequence) {
        this.loading = false;
        this.cd.markForCheck();
      }
    }
  }
  sales(data: any) {
    this.daily = data.daily.filter((v: Daily) => v.day >= data.first);
    const prev = data.daily.filter((v: Daily) => v.day < data.first);
    this.stock = data.products;
    const last = (arr: Daily[]) => arr.at(-1)?.remaining || 0;
    const waste = (arr: Daily[]) => sum(arr, 'waste') / Math.max(1, sum(arr, 'sold') + sum(arr, 'waste'));
    const make = (
      title: string,
      icon: string,
      color: string,
      val: (a: Daily[]) => number,
      format: (n: number) => string,
    ): Metric => {
      const v = val(this.daily),
        before = val(prev);
      return {
        title,
        icon,
        color,
        amount: format(v),
        delta: before && prev.length === this.range ? (v - before) / before : null,
        plot: spark(
          this.daily.map((d) => val([d])),
          color,
        ),
      };
    };
    this.metrics = [
      make('销售额', 'JapaneseYen', green, (a) => sum(a, 'revenue'), money),
      make('销售件数', 'ShoppingBasket', blue, (a) => sum(a, 'sold'), num),
      make('闭店库存', 'Boxes', purple, last, num),
      make('废弃率', 'Trash2', amber, waste, pct),
    ];
    const series = [
      { name: '销售量', data: this.daily.map((r) => r.sold), color: green },
      { name: '期初库存', data: this.daily.map((r) => r.opening), color: blue },
    ];
    if (this.page === 1)
      series.push({ name: '闭店库存', data: this.daily.map((r) => r.remaining), color: purple });
    this.chart = lines(
      this.daily.map((r) => r.day),
      series,
    );
    this.mix = Object.keys(category)
      .map((k) => ({
        name: category[k],
        value: sum(
          this.stock.filter((r) => r.category === k),
          'sold',
        ),
      }))
      .filter((x) => x.value)
      .sort((a, b) => b.value - a.value);
    this.mixTotal = sum(this.mix, 'value');
    this.ring = donut(this.mix);
  }
  get currentPeriod() {
    return dateShort(this.daily[0]?.day) + ' – ' + dateShort(this.daily.at(-1)?.day || '');
  }
  get scope() {
    return this.orders.filter((o) => !this.store || o.store_id === this.store);
  }
  get drafts() {
    return this.scope.filter((o) => o.status === 'DRAFT').length;
  }
  product(id: number) {
    return this.products.find((p) => +p.product_id === id)!;
  }
  shop(id: number) {
    return this.stores.find((s) => +s.store_id === id)?.store_name || '门店 ' + id;
  }
  productIcon(id: number) {
    return (
      (
        {
          ONIGIRI: 'rice',
          BEVERAGE: 'drink',
          BENTO: 'bento',
          HOT_SNACK: 'snack',
          DAILY: 'daily',
        } as Record<string, string>
      )[this.product(id)?.category] || 'daily'
    );
  }
  get filtered() {
    const q = this.query.trim().toLowerCase();
    return this.scope.filter(
      (o) =>
        (this.tab === 'ALL' || o.status === this.tab) &&
        (this.product(o.product_id).product_name + ' ' + this.shop(o.store_id) + ' ' + o.product_id)
          .toLowerCase()
          .includes(q),
    );
  }
  get jobList() {
    return this.jobs.filter(
      (j) =>
        (this.tab === 'ALL' || j.status === this.tab) && (!this.batchType || j.job_name === this.batchType),
    );
  }
  get selected() {
    return this.filtered.filter((o) => o.selected && o.status === 'DRAFT');
  }
  get allChecked() {
    const drafts = this.filtered.filter((o) => o.status === 'DRAFT');
    return drafts.length > 0 && drafts.every((o) => o.selected);
  }
  checkAll(value: boolean) {
    this.filtered.forEach((o) => (o.selected = value && o.status === 'DRAFT'));
  }
  get total() {
    return this.page === 5
      ? this.jobList.length
      : this.page === 1
        ? this.stock.length
        : this.filtered.length;
  }
  slice<T>(data: T[]) {
    return data.slice(this.index * this.size, (this.index + 1) * this.size);
  }
  get lastPage() {
    return Math.max(1, Math.ceil(this.total / this.size));
  }
  onStore() {
    this.orders.forEach((o) => (o.selected = false));
    this.load();
  }
  chooseTab(key: string) {
    this.tab = key;
    this.index = 0;
  }
  setRange(value: number) {
    if (this.page === 2 || this.page === 4) this.horizon = value;
    else this.range = value;
    this.load();
  }
  details(o: Order) {
    this.selectedOrder = o;
    this.dialog = 'order';
  }
  async submit(rows: Order[], action: 'approve' | 'save') {
    if (this.saving || !rows.length) return;
    if (rows.some((r) => r.qty === null || !Number.isInteger(r.qty) || r.qty < 0 || r.qty > 2147483647)) {
      this.note('请输入有效的非负整数');
      return;
    }
    this.saving = true;
    try {
      const items = rows.map(({ store_id, product_id, version, qty }) => ({
        store_id,
        product_id,
        version,
        qty,
      }));
      await api('/manage/orders', { order_date: rows[0].order_date, action, items });
      this.close();
      this.note((action === 'approve' ? '已批准 ' : '已保存 ') + items.length + ' 条发注建议');
      const data: Order[] = await api('/manage/orders?day=' + this.day);
      this.orders = data.map((o) => {
        const prior = this.orders.find((r) => r.store_id === o.store_id && r.product_id === o.product_id);
        if (prior && !rows.includes(prior) && prior.version === o.version) return prior;
        return { ...o, qty: o.human_final_qty ?? o.ai_recommended_qty, selected: false };
      });
      this.index = Math.min(this.index, this.lastPage - 1);
      this.updatePreview();
    } catch (e) {
      this.note(e instanceof Error ? e.message : '提交失败');
    } finally {
      this.saving = false;
      this.cd.markForCheck();
    }
  }
  jobName(j: Job) {
    return j.job_name === 'dailySalesJob'
      ? '销售数据导入'
      : j.job_name === 'orderRecommendationJob'
        ? '智能发注生成'
        : j.job_name;
  }
  countJobs(status: string) {
    return this.jobs.filter((j) => j.status === status).length;
  }
  showJob(j: Job) {
    this.job = j;
    this.dialog = 'job';
  }
  abs = Math.abs;
  get mae() {
    return this.history.reduce((s, r) => s + Math.abs(r.observed - r.forecast), 0) / this.history.length;
  }
  numberId(n: number) {
    return String(n).padStart(3, '0');
  }
  export(rows: any[], filename: string) {
    if (!rows.length) return;
    const cols = Object.keys(rows[0]).filter((c) => !['version', 'qty', 'selected'].includes(c));
    const cell = (x: any) =>
      '"' +
      String(x ?? '')
        .replace(/^[=+@-]/, "'$&")
        .replaceAll('"', '""') +
      '"';
    const csv = [cols.join(','), ...rows.map((row) => cols.map((k) => cell(row[k])).join(','))].join(
      '\r\n',
    );
    const url = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' }));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename + '.csv';
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
bootstrapApplication(App).catch(console.error);
