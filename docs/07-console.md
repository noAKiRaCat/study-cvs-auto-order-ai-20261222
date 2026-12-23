# Angular、ECharts 与人工审批

网页有三类代码。HTML 描述显示哪些按钮和表格，TypeScript 负责状态、事件和接口，CSS 负责颜色、位置和手机布局。Angular 将三者连接，ECharts 负责把数据画出来。

## 1. 浏览器打开页面后发生什么

- [index.html](../console/src/index.html) 提供 app-root 宿主。构建工具打包的脚本运行 [main.ts](../console/src/main.ts#L93) 底部的 bootstrapApplication(App)，创建 App 组件。组件的 templateUrl 指向 [app.html](../console/src/app.html)。
- ngOnInit 读取地址里的 #orders 等片段。nav 改变 location.hash，HostListener 监听 hashchange 并调用 route。切换页面时只更新当前组件。pages 数组的下标对应模板里的 page 数字。
- [refresh](../console/src/main.ts#L204) 先请求 /manage/context 获得主数据、日期、运行模式和回测区间，然后 Promise.all 并行请求订单和日志，再调用 load。ChangeDetectorRef 的 markForCheck 通知 Angular 检查画面。sequence 用于忽略部分已过期的异步响应。
- [api](../console/src/main.ts#L76) 封装浏览器 fetch。无 body 时 GET，有 body 时 POST，带 JSON 与 X-CVS-Console 请求头。非成功响应读 detail 报错。这里的请求头只做来源约定，不构成用户认证。

| 页面 | 请求与后端位置 | 数据如何到屏幕 |
| --- | --- | --- |
| 0 经营概览、1 销售与库存 | GET /manage/sales，end、days、store_id、product_id | dashboard.sales 读 Parquet 和价格表，返回本期与上期。App.sales 算销售额、件数、最后一日结余和废弃率 |
| 2 AI 预测 | GET /manage/prediction 加 POST /predict | 历史曲线来自回测，最后一个点来自在线模型。实际销量末尾填 null，避免画成 0 |
| 3 发注审核 | GET /manage/orders?day=日期，再 POST /manage/orders | loadOrders 构建可编辑的本地对象，submit 成功后重读 |
| 4 策略对比 | GET /manage/comparison，days、store_id、investment | 后端聚合两种策略，界面将日损失和总成本拆成两张图 |
| 5 Batch 监控 | GET /manage/jobs | Operations.jobs 取执行 ID 倒序最近 1,000 条；在该页开启自动刷新且没有加载或对话框时每 15 秒查询 |

在 [dashboard.py](../analytics/dashboard.py) 中所有 /manage 接口共用前缀。销售筛选编号 0 表示全部，单品预测必须指定门店，所以处于全部门店时默认选店 1。预测页若发现回测最后一天和预测截止日不同，会要求重建回测。

## 2. 先读懂模板里的几个符号

```html
<plot class="trend tall" [options]="chart" />
<button class="light" [disabled]="saving" (click)="submit([o], 'approve')">
```

| 写法 | 含义 |
| --- | --- |
| {{ o.ai_recommended_qty }} | 插值，把对象的一个属性放到文本里 |
| [disabled]="saving" | 属性绑定，提交时禁用按钮 |
| (click)="submit([o], 'approve')" | 事件绑定。把当前行装成长度 1 的数组，复用批量函数 |
| [(ngModel)]="o.qty" | 双向绑定。输入框和本地对象一起变化，此时还没写库 |
| @if、@for | 按条件显示、按集合生成多行。track 提供每行的标识 |

[charts.ts](../console/src/charts.ts#L105) 的 Plot 是独立子组件。父组件把 options 传进去，ngAfterViewInit 等容器存在再 ec.init，使用 SVG 渲染。ngOnChanges 调 setOption，ResizeObserver 处理尺寸变化，ngOnDestroy 断开监听并 dispose。spark、lines、donut、costs 分别生成小趋势图、折线、圆环和成本图配置。图空白时先查响应数组、options，再查 CSS 容器高度。

## 3. 按下批准后到底改了什么

![页面编辑、版本冲突、事务提交与草稿状态](figures/06-review.svg)

[loadOrders](../console/src/main.ts#L239) 的 `qty: o.human_final_qty ?? o.ai_recommended_qty` 特别重要。双问号只在左边为空时取默认值。人工填 0 代表不订货，如果写成双竖线，0 也会被替换掉。

[模板输入框](../console/src/app.html#L436) 修改 qty。点击保存送 action=save，批准送 approve。[submit](../console/src/main.ts#L489) 校验非负整数，防止重复点击。全选作用于筛选后的所有分页，批量审批前务必核对数量。下方是请求结构示意，版本必须来自刚读到的行。

```json
{
  "order_date": "2027-01-01",
  "action": "approve",
  "items": [{"store_id": 1, "product_id": 3, "qty": 0, "version": "读取时的版本"}]
}
```

[operations.py](../analytics/operations.py) 中 Edit 和 OrderChange 约束一次 1～500 项，qty 为 0 到 2147483647 的整数。Operations.change 先按店品排序并拒绝重复键。数据库连接上下文管理器在成功后 commit，异常则 rollback，最后 close。PostgreSQL 用 SELECT FOR UPDATE 锁行，SQLite 写事务用 BEGIN IMMEDIATE。

举例：A 和 B 同时读到版本 v1。A 将最终量保存为 0，记录内容改变。B 还拿 v1 批准 5 条，后端重新读这一行，版本不符就返回 409，整批回滚，包括之前已更新的行。刷新核对后重新提交。这里 version 由行内容生成，用来比对快照，没有新增数据库列。

## 4. 为什么有时看不到新的 Batch 日志

| 运行方式 | 审批和监控的数据来源 | 如何识别 |
| --- | --- | --- |
| replay | 最新的完整 orders-* 目录中的两份 CSV 首次导入 data/console 下独立 SQLite，之后沿用同名副本 | /manage/context 的 mode 和 snapshot。刷新只能读快照，不能看到其他库的新作业 |
| postgres | 直接读写 t_order_recommendation，查询 t_batch_job_log | 依赖 .env 和本地数据库。连接失败报 503，不暗中换库 |

配置 CVS_CONSOLE_DB 会覆盖自动选择。`/health` 的 source 表示销售分区来源，和 mode 可以不同。两种模式的销售和模型仍来自文件。回放审批不会写回 CSV 或 PostgreSQL；批准也不会自动改写历史回测。

**自测** 修改输入框后立刻导出 CSV，会看到刚输入的数字吗？

**答案** 导出排除临时 qty、selected、version。先保存并检查 human_final_qty，再导出。未保存的编辑刷新后会丢失。

[返回目录](README.md) · [上一章](06-orders.md) · [下一章](08-evaluation.md)
