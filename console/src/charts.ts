import { Component, ElementRef, Input, OnDestroy, AfterViewInit, OnChanges } from '@angular/core';
import * as ec from 'echarts/core';
import { LineChart, PieChart, BarChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components';
import { SVGRenderer } from 'echarts/renderers';
import {
  createElement,
  LayoutDashboard,
  Boxes,
  ChartNoAxesCombined,
  ClipboardCheck,
  GitCompareArrows,
  Activity,
  Store,
  CalendarDays,
  RefreshCw,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ArrowRight,
  Menu,
  TrendingUp,
  TrendingDown,
  ShoppingBasket,
  Box,
  Trash2,
  JapaneseYen,
  CircleCheck,
  Database,
  Clock3,
  ArrowUpRight,
  ArrowDownRight,
  Search,
  Sparkles,
  X,
  Check,
  CircleHelp,
  Download,
  SlidersHorizontal,
  TriangleAlert,
  PackageCheck,
  PackageOpen,
  Layers,
  Info,
  CircleX,
  Save,
  FileText,
} from 'lucide';

const icons = {
  LayoutDashboard,
  Boxes,
  ChartNoAxesCombined,
  ClipboardCheck,
  GitCompareArrows,
  Activity,
  Store,
  CalendarDays,
  RefreshCw,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ArrowRight,
  Menu,
  TrendingUp,
  TrendingDown,
  ShoppingBasket,
  Box,
  Trash2,
  JapaneseYen,
  CircleCheck,
  Database,
  Clock3,
  ArrowUpRight,
  ArrowDownRight,
  Search,
  Sparkles,
  X,
  Check,
  CircleHelp,
  Download,
  SlidersHorizontal,
  TriangleAlert,
  PackageCheck,
  PackageOpen,
  Layers,
  Info,
  CircleX,
  Save,
  FileText,
};

@Component({ selector: 'ico', template: '' })
export class Icon implements OnChanges {
  @Input() name = '';
  constructor(private host: ElementRef<HTMLElement>) {}
  ngOnChanges() {
    const svg = createElement(icons[this.name as keyof typeof icons]);
    svg.setAttribute('aria-hidden', 'true');
    this.host.nativeElement.replaceChildren(svg);
  }
}

ec.use([SVGRenderer, LineChart, PieChart, BarChart, GridComponent, TooltipComponent, LegendComponent]);
@Component({ selector: 'plot', template: '' })
export class Plot implements OnChanges, AfterViewInit, OnDestroy {
  @Input() options: any;
  private chart?: ec.ECharts;
  private observer = new ResizeObserver(() => this.chart?.resize());
  constructor(private host: ElementRef<HTMLElement>) {}
  ngAfterViewInit() {
    this.chart = ec.init(this.host.nativeElement, undefined, { renderer: 'svg' });
    this.observer.observe(this.host.nativeElement);
    this.ngOnChanges();
  }
  ngOnChanges() {
    if (this.options) this.chart?.setOption(this.options, true);
  }
  ngOnDestroy() {
    this.observer.disconnect();
    this.chart?.dispose();
  }
}

export const green = '#079875',
  blue = '#5485ee',
  amber = '#f5a241',
  purple = '#9273df';
export const colors = [green, blue, amber, purple, '#ef8274'];
const font = 'Inter Variable, Microsoft YaHei, sans-serif';
const tip = {
  trigger: 'axis',
  confine: true,
  borderWidth: 0,
  padding: 12,
  backgroundColor: '#132e30ed',
  textStyle: { fontFamily: font, color: '#fff', fontSize: 12 },
  axisPointer: { lineStyle: { color: '#b7c4c4' } },
};
function fade(color: string, opacity = '.26') {
  return new ec.graphic.LinearGradient(0, 0, 0, 1, [
    {
      offset: 0,
      color:
        color +
        Math.round(Number(opacity) * 255)
          .toString(16)
          .padStart(2, '0'),
    },
    { offset: 1, color: color + '03' },
  ]);
}
export function spark(data: number[], color: string) {
  return {
    animation: false,
    grid: { left: 1, right: 1, top: 4, bottom: 0 },
    xAxis: { type: 'category', show: false, boundaryGap: false },
    yAxis: { type: 'value', show: false, scale: true },
    series: [
      {
        type: 'line',
        data,
        smooth: 0.32,
        showSymbol: false,
        lineStyle: { width: 1.8, color },
        areaStyle: { color: fade(color) },
        silent: true,
      },
    ],
  };
}
export function lines(
  dates: string[],
  series: { name: string; data: (number | null)[]; color: string; dash?: boolean }[],
  unit = '件',
) {
  return {
    animationDuration: 350,
    textStyle: { fontFamily: font },
    tooltip: tip,
    legend: {
      top: 2,
      left: 0,
      itemWidth: 10,
      itemHeight: 10,
      itemGap: 20,
      icon: 'circle',
      textStyle: { color: '#536365', fontSize: 12 },
    },
    grid: { left: 4, right: 15, top: 47, bottom: 4, containLabel: true },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: dates.map((d) => d.slice(5).replace('-', '/')),
      axisLabel: { fontSize: 11, color: '#7c8a90', margin: 14, hideOverlap: true },
      axisTick: { show: false },
      axisLine: { show: false },
    },
    yAxis: {
      type: 'value',
      splitNumber: 4,
      minInterval: 1,
      axisLabel: {
        color: '#7c8a90',
        fontSize: 11,
        margin: 12,
        formatter: (n: number) =>
          unit === '¥' && n >= 10000
            ? '¥' + Number((n / 10000).toFixed(1)) + '万'
            : n.toLocaleString('en-US'),
      },
      splitLine: { lineStyle: { color: '#e6ecec', type: 'dashed' } },
    },
    series: series.map((s, i) => ({
      name: s.name,
      type: 'line',
      data: s.data,
      color: s.color,
      smooth: 0.27,
      showSymbol: false,
      symbol: 'circle',
      symbolSize: 7,
      lineStyle: { width: 2.6, type: s.dash ? 'dashed' : 'solid' },
      areaStyle: i === 0 ? { color: fade(s.color, '.2') } : undefined,
    })),
  };
}
export function donut(data: { name: string; value: number }[]) {
  return {
    color: colors,
    animationDuration: 380,
    tooltip: { ...tip, trigger: 'item', formatter: '{b} · {d}%' },
    series: [
      {
        type: 'pie',
        radius: ['70%', '94%'],
        padAngle: 2.1,
        itemStyle: { borderRadius: 4 },
        label: { show: false },
        emphasis: { scaleSize: 3 },
        data,
      },
    ],
  };
}
export function costs(rule: any, ai: any, fee: number) {
  const option: any = lines(['Rule', 'AI'], []);
  option.xAxis = {
    type: 'value',
    splitLine: { lineStyle: { color: '#edf0f0' } },
    axisLabel: {
      color: '#7c8a90',
      hideOverlap: true,
      formatter: (n: number) => (n >= 10000 ? Number((n / 10000).toFixed(1)) + '万' : n),
    },
  };
  option.yAxis = {
    type: 'category',
    data: ['AI', 'Rule'],
    axisLine: { show: false },
    axisTick: { show: false },
  };
  option.series = ['废弃成本', '缺货损失', 'AI 投入'].map((name, i) => ({
    name,
    type: 'bar',
    stack: 'cost',
    barWidth: 26,
    data: [
      [ai.waste_cost, rule.waste_cost],
      [ai.lost_cost, rule.lost_cost],
      [fee, 0],
    ][i],
    color: [green, blue, amber][i],
  }));
  return option;
}
