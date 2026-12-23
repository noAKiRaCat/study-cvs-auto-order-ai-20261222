# 第一次读 Spring Batch

把批处理理解成“给定一个日期，完整做完一组工作，记下成功或失败，然后退出”。例如晚上 11 点，有一个文件要导入，没人会在屏幕前按 300 次保存。Spring Batch 负责按步骤执行、划分事务、记录进度。我们写的业务代码决定要读哪些列、拒绝哪些数据、最后写到哪里。

## 1. 命令怎样走到 Java 方法

以下是读取代码用的例子。实际执行会连接 PostgreSQL 并写入业务数据，想只读练习请先看第 09 章。

```powershell
java -jar batch/target/cvs-batch.jar --job=sales --target-date=2026-12-31
java -jar batch/target/cvs-batch.jar --job=orders --target-date=2027-01-01
```

- [pom.xml](../batch/pom.xml) 列出 Java 21、Spring Boot 3.5.9、Batch、Jackson、PostgreSQL、DuckDB JDBC 和测试依赖。Maven 按清单编译、测试、打包。`mvnw.cmd` 是仓库提供的 Maven 启动脚本。JAR 是打包好的程序。
- [BatchApplication.main](../batch/src/main/java/local/cvs/batch/BatchApplication.java#L10) 是命令行入口。`SpringApplication.run` 启动容器并装配对象。`try (var context = ...)` 表示结束或抛错时关闭它。Java 的 var 会根据右侧推断变量类型。
- `getRequiredProperty("target-date")` 表示缺少日期就失败。end-date 省略时等于开始日。for 循环包含首尾两天，每一天独立调用一次 runner，遇到未处理异常就停止后续日期。job 默认为 sales。
- [application.properties](../batch/src/main/resources/application.properties) 明确关闭 Web 服务、框架自动跑 Job 和自动建 Batch 表。程序主动选择 Job，避免启动时把销售和发注都跑一遍。默认从当前目录读 .env 和 data，所以从项目根目录执行。
- 首次启动的 [initializeBatchTables](../batch/src/main/java/local/cvs/batch/SalesJobConfig.java#L54) 先取事务锁，再按需运行框架自带的 PostgreSQL 建表脚本和 stage.sql。五张业务表需事先建好。

## 2. 为什么找不到 new DailyRunner()

Spring 容器管理的对象叫 Bean。日常写 Java 需要自己 new 对象、给构造函数传参数。这里 Spring 根据类型寻找依赖并传入，这就是依赖注入。比如 DailyRunner 需要两个类型同为 Job 的对象，靠名字区分。

```java
@Qualifier("dailySalesJob") Job dailySalesJob,
@Qualifier("orderRecommendationJob") Job orderRecommendationJob
```

| 代码标记 | 在项目中的效果 |
| --- | --- |
| @SpringBootApplication | 从入口所在包开始扫描组件，启用自动配置 |
| @Component、@Service | 注册一个交给 Spring 创建的对象，如 ForecastClient、DailyRunner |
| @Configuration、@Bean | 在配置类中定义工厂方法，返回的对象可被其他方法注入 |
| @Value("${cvs.chunk-size}") | 从配置读取参数，当前为 100 |
| @Value("#{jobParameters['target_date']}") | 等某次任务真正运行，才取得它的目标日期 |
| @StepScope | 例如 reader，每次步骤执行各有一份，才能打开当天文件 |
| @JobScope | OrderRun 在同一轮的两个 Step 间共享预测，下一轮重新创建 |

**区分三种写法。** Java 的 `@Bean` 把方法产物登记到容器；Python 的 `@service.post` 把函数登记到 HTTP 路径；Angular 的 `@Component` 声明界面组件。都以 @ 开头，实际由各自框架处理。

## 3. 用本项目理解框架名词

| 概念 | 对应到这次导入 |
| --- | --- |
| Job | 配好的工作流程 dailySalesJob，描述要做什么 |
| JobParameters | target_date 和随机 run_id 等，决定这轮用什么输入 |
| JobInstance | Job 名和用于识别的参数构成的实例。此处 run_id 每次改变，因此重跑会产生新实例 |
| JobExecution | 一次实际执行，有执行 ID、开始和结束时间、状态 |
| Step、StepExecution | 流程中的步骤定义，以及这次运行该步骤留下的计数和状态 |
| Chunk | 一批项目一起提交。stageSales 正常情况下每 100 行写一次暂存 |
| Tasklet | 在一个步骤里直接运行一段逻辑。例如发布整天 SQL，返回 FINISHED 表示完成 |
| JobLauncher | 调用 run(job, params) 发起执行 |
| JobRepository | 框架保存实例、执行、步骤和上下文的位置，通常查看 BATCH_JOB_EXECUTION 等表 |
| JobExecutionListener | 在任务前后执行回调，本项目把摘要写到业务日志表 |

## 4. 框架是如何串起步骤的

[SalesJobConfig.dailySalesJob](../batch/src/main/java/local/cvs/batch/SalesJobConfig.java#L69) 中这两行最关键。点号是连续调用 builder 的方法。build 组装流程，launcher.run 才真正执行。

```java
return new JobBuilder("dailySalesJob", repository).listener(log)
        .start(stageSales).next(publishSales).next(archiveSales).build();
```

按顺序读成“挂上日志监听器 → 暂存 → 发布 → 归档”。中途失败，后面的正常步骤不会继续。[OrderJobConfig](../batch/src/main/java/local/cvs/batch/OrderJobConfig.java) 则是 fetchForecast → publishOrders。框架有两个 Java Job，最初项目计划的 Step 1～5 是开发阶段，DuckDB 特征与训练在 Python 里完成。

## 5. 锁、重跑、日志各负责什么

[DailyRunner](../batch/src/main/java/local/cvs/batch/DailyRunner.java#L33) 的 run(day) 用营业日加锁；runOrders(target) 先减一天，再以该营业日加锁。两个例子都锁住 2026-12-31。`pg_try_advisory_lock` 取不到锁立即返回失败，不让发注读到另一个进程正在替换的当天数据。锁属于独立数据库连接，跨越多个 Chunk 和文件归档；finally 中释放。它只协调使用同一锁约定的调用方。

[ExecutionLog](../batch/src/main/java/local/cvs/batch/ExecutionLog.java#L25) 的 beforeJob 插入 RUNNING，afterJob 汇总已完成发布步骤的 writeCount，写 SUCCESS 或 FAILED、耗时、最多 2000 字符的错误摘要，并清理本轮销售暂存。这解释了三个现象。

- 同一营业日跑两次，历史日志会多一行。run_id 允许从头再跑；业务主键和写入条件保证结果不重复。
- 锁失败或根本连不上数据库，任务可能尚未创建，先看终端。进程被强制结束也可能来不及写结束日志。
- 状态是 FAILED 仍可能有 300 行已发布，因为归档发生在数据库发布之后。

**自测** 把 chunk-size 从 100 改成 50，300 行有效数据会产生 6 个 Job 吗？

**答案** 仍然是一天一个销售 Job。改变的是 stageSales 步骤里装有数据的写入批次，正常为 6 批，最终整日发布仍只做一次。

[返回目录](README.md) · [上一章](01-data.md) · [下一章](03-etl.md)
