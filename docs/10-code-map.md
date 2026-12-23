# 源码地图与术语

从“想改变哪个结果”反向找文件。网页内点击文件名可打开带行号的项目源码快照，查找这里列出的方法名。若已经编辑过项目代码，以磁盘当前版本为准。自动生成的锁文件、依赖和二进制产物无需逐行读。

## 数据与基础设施

| 源文件 | 从哪个位置读 | 你能在这里改什么 |
| --- | --- | --- |
| [docker-compose.yml](../docker-compose.yml) | ports、volumes、healthcheck | PostgreSQL 端口、空卷初始化与数据挂载。真实密码放本机 .env |
| [schema.sql](../db/schema.sql) | CREATE TABLE 和 CHECK | 五表结构与业务约束。IF NOT EXISTS 不会自动迁移旧表 |
| [seed.sql](../db/seed.sql)、[check_sales.sql](../db/check_sales.sql) | COPY、ON CONFLICT、ROLLBACK | 主数据导入、合并销售文件完整性预检 |
| [generate.py](../scripts/generate.py) | STORES、PRODUCTS、traffic、simulate_sale、generate | 增加 SKU、调客流和季节模拟。增加商品后也要看固定 219000 行等测试假设 |
| [verify.py](../scripts/verify.py)、[verify_orders.py](../scripts/verify_orders.py) | verify | 独立交叉核对库存与发注量，无需启动 API |

## Java 批处理

| 源文件 | 入口与作用 |
| --- | --- |
| [pom.xml](../batch/pom.xml)、[application.properties](../batch/src/main/resources/application.properties) | 构建依赖与运行配置。更改数据库、chunk 数量、预测 URL 和超时先看这里 |
| [BatchApplication](../batch/src/main/java/local/cvs/batch/BatchApplication.java)、[DailyRunner](../batch/src/main/java/local/cvs/batch/DailyRunner.java) | main 分派日期 → run 或 runOrders → launch → launcher.run。查为什么启动失败 |
| [ExecutionLog](../batch/src/main/java/local/cvs/batch/ExecutionLog.java) | beforeJob → afterJob。查为何计数为 0、错误信息从哪来 |
| [SalesJobConfig](../batch/src/main/java/local/cvs/batch/SalesJobConfig.java#L69)、[stage.sql](../batch/src/main/resources/stage.sql) | 定义步骤、Reader、Writer、跳过与重试、暂存表。加列还要同步发布 SQL |
| [Sale](../batch/src/main/java/local/cvs/batch/Sale.java)、[SaleProcessor](../batch/src/main/java/local/cvs/batch/SaleProcessor.java) | record、COLUMNS、process、temperature、flag。改输入列、规则、格式 |
| [ParquetArchive](../batch/src/main/java/local/cvs/batch/ParquetArchive.java) | export → write。调分区路径、DuckDB 列类型和压缩方式 |
| [OrderJobConfig](../batch/src/main/java/local/cvs/batch/OrderJobConfig.java)、[OrderRun](../batch/src/main/java/local/cvs/batch/OrderRun.java) | 预测事务边界、FACTS 查询、publish 校验、UPSERT 草稿保护 |
| [ForecastClient](../batch/src/main/java/local/cvs/batch/ForecastClient.java)、[OrderPolicy](../batch/src/main/java/local/cvs/batch/OrderPolicy.java) | fetch → send 做 HTTP 适配，quantity 只算数量。预测和补货分开调试 |

## Python 分析服务

| 源文件 | 入口与作用 |
| --- | --- |
| [config.py](../analytics/config.py)、[requirements.txt](../analytics/requirements.txt) | 数据目录、模型目录、Ollama 设置与固定依赖版本 |
| [features.py](../analytics/features.py)、[features.sql](../analytics/features.sql) | partitions → features → next_day。增加窗口特征先改 SQL，再核对 LOOKBACK 和 COLUMNS |
| [train.py](../analytics/train.py)、[model.py](../analytics/model.py) | 命令行 → train → _train → fit → metrics。线上 predict 走 load_model 和 next_day |
| [api.py](../analytics/api.py)、[explain.py](../analytics/explain.py) | 请求模型、路由、异常映射，template 与 generate 负责可选文字 |
| [dashboard.py](../analytics/dashboard.py)、[operations.py](../analytics/operations.py) | /manage 聚合查询，Operations 做 PostgreSQL 或 SQLite 读写与审批 |
| [backtest.py](../analytics/backtest.py) | replay 负责留出、预测、恢复批次、模拟与输出。order_qty 对齐 Java 策略 |

## Angular 页面

| 源文件 | 入口与作用 |
| --- | --- |
| [package.json](../console/package.json)、[angular.json](../console/angular.json) | npm 脚本、依赖及构建选项。package-lock.json 由 npm 锁定实际版本 |
| [tsconfig.json](../console/tsconfig.json)、[proxy.json](../console/proxy.json) | TypeScript 检查、4200 开发站点到 8000 的代理 |
| [index.html](../console/src/index.html)、[main.ts](../console/src/main.ts) | 宿主标签、App 状态、路由、api、load、submit、export |
| [app.html](../console/src/app.html) | 搜 page === 2 找预测页、3 发注、4 对比、5 监控。底部有弹窗 |
| [charts.ts](../console/src/charts.ts)、[styles.css](../console/src/styles.css) | Plot 和图表样式、界面布局与媒体查询。商品图标在 console/public 下 |

## 测试也是使用说明

| 文件 | 关注的场景 |
| --- | --- |
| [DailyJobTest](../batch/src/test/java/local/cvs/batch/DailyJobTest.java)、[ReplayIT](../batch/src/test/java/local/cvs/batch/ReplayIT.java) | 坏行、重跑、归档失败修复、同日互斥、短暂故障；打包后整套销售回放 |
| [OrderPolicyTest](../batch/src/test/java/local/cvs/batch/OrderPolicyTest.java)、[OrderJobTest](../batch/src/test/java/local/cvs/batch/OrderJobTest.java)、[OrderReplayIT](../batch/src/test/java/local/cvs/batch/OrderReplayIT.java) | 数量边界、HTTP 重试与超时、整批回滚；真实 FastAPI 联调 |
| [test_pipeline.py](../analytics/tests/test_pipeline.py)、[test_explain.py](../analytics/tests/test_explain.py) | 时间泄漏、缺日、训练与预测；解释服务的预算和降级 |
| [test_console.py](../analytics/tests/test_console.py)、[check_console.py](../analytics/check_console.py)、[e2e.mjs](../console/e2e.mjs) | 审批冲突、ROI 分母、需求隔离；临时回放副本与浏览器操作 |

## 常见术语

| 名词 | 在本项目中可以怎样理解 |
| --- | --- |
| SKU / 店品日 | 可独立管理库存的商品单位；某店某种商品的某一天是一条日事实 |
| 発注 / 欠品 / 廃棄 | 订货 / 有需求但无货 / 过期丢弃 |
| OLTP / OLAP | 逐条可靠保存业务变动，如审批；批量读取历史做分析，如均值与看板 |
| CSV / Parquet | 逗号分隔的文本表；带类型的列式文件，方便选列压缩扫描 |
| JDBC / psycopg | 分别让 Java 或 Python 连接关系数据库的接口或驱动 |
| 事务 / 回滚 | 一组写操作一起确认；若失败则撤销这组尚未提交的变更 |
| 幂等 / 重试 / 重跑 | 相同输入重复应用仍得到一致业务结果；自动再试一次操作；重新发起一次任务 |
| JSON / API | 传输结构化数据的文本格式；程序间约定好的入口和参数 |
| 特征 / 标签 / 推理 | 已知信息 / 历史答案 / 用训练好的模型估计新样本 |
| 留出期 / 数据泄漏 | 训练时预留的评估日期；把决策当时不可得的信息用于预测 |
| 安全库存 / FIFO | 为波动额外准备的量；先到先卖，本项目按批次剔除过期品 |

**最后一道练习** 如果想在一张订单上解释“为什么只补 1 件”，找出三个证据。销售行给出 T 日余额 9，预测接口给出 8.889，OrderPolicy 给出 0.8889 缓冲与向上取整。能独立从这三处复核结果，就已经走通这条业务主线。

[返回目录](README.md) · [上一章](09-lab.md)
