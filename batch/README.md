# Step 2 · 每日销售 ETL

本页的默认任务为销售 ETL（`--job=sales`）。Step 4 的 `--job=orders` 使用目标销售日作为参数，详见[智能发注运行指南](ORDERS.md)。

以下 PowerShell 命令从仓库根目录执行。需要 Java 21，项目自带 Maven Wrapper。初次构建需要联网下载依赖，后续可用 Maven 的 `-o` 离线运行。测试在本机启动临时 PostgreSQL 17，使用随机端口，测试结束后关闭。

## 1. 构建并测试

如果 JAVA_HOME 已指向 JDK 21，直接执行版本检查。本机可以使用 IntelliJ IDEA 自带的 Java 21，环境变量只在当前终端生效。

```powershell
$env:JAVA_HOME = 'D:\IntelliJ\IntelliJ IDEA 2024.3.3\jbr'
& "$env:JAVA_HOME\bin\java.exe" -version
.\batch\mvnw.cmd -f batch/pom.xml package
```

预期为 15 项测试通过、`BUILD SUCCESS`，生成 `batch/target/cvs-batch.jar`。其他平台可在根目录使用 `sh batch/mvnw -f batch/pom.xml package`。测试用数据库二进制依赖默认覆盖 Windows、Linux、macOS 的 x86-64 平台。

### 没有 Docker 时，直接回放 Step 1 数据

需要已有 `data/master`、`data/daily` 和 `data/history`，首次使用可运行 `python scripts/generate.py`。先完成上面的 package，修改 Java 源码后也需重新打包。选择一种规模运行。

```powershell
# 默认前两天，再单独重跑第一天
.\batch\mvnw.cmd -f batch/pom.xml "-Dtest=ReplayIT" test

# 全部 730 天，再单独重跑第一天
.\batch\mvnw.cmd -f batch/pom.xml "-Dtest=ReplayIT" "-Ddays=730" test
```

`ReplayIT` 使用临时 PostgreSQL 和单独的工作目录，调用打包好的 JAR 两次。测试先执行 Step 1 的建表和主数据脚本，再用 SQL 对比销售表、Parquet 与历史 CSV 的行数和全部 13 个字段。两天回放应得到 600 行、3 次成功执行，全量应得到 219,000 行、731 次成功执行。

日志与分区保留在控制台显示的 `batch/target/replay-*/` 目录，执行 Maven clean 时会一并删除。临时数据库随测试结束关闭。需要保留正式销售表和执行日志时，请运行下一节。

## 2. 连接 Docker PostgreSQL

首次启动前，按[根目录说明](../README.md)生成数据并准备 `.env`。批处理从当前工作目录读取该文件的 POSTGRES_PORT 和 POSTGRES_PASSWORD。默认主机为 127.0.0.1，用户和数据库均为 cvs，端口为 55432。可用环境变量覆盖。

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
docker compose up -d --wait postgres
docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/seed.sql
```

若旧卷缺少核心表，先执行 `docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/schema.sql`，再执行 seed。应用首次启动会创建 Spring Batch 元数据表和 `t_sales_stage` 暂存表。数据库账号需有建表权限。

### 单日导入与重跑

```powershell
$java = "$env:JAVA_HOME\bin\java.exe"
& $java -jar batch/target/cvs-batch.jar --target-date=2025-01-01
& $java -jar batch/target/cvs-batch.jar --target-date=2025-01-01
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT count(*), sum(sales_qty) FROM t_daily_sales WHERE sales_date='2025-01-01';"
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT job_execution_id,target_date,status,records_processed,duration_ms,error_message FROM t_batch_job_log ORDER BY job_execution_id DESC LIMIT 5;"
Get-ChildItem data/lake/sales/date=2025-01-01
```

预期同日仍为 300 行，出现两条不同执行 ID 的 SUCCESS 日志，每次处理 300 行，只有一份 `sales.parquet`。

### 按日期范围导入

```powershell
& $java -jar batch/target/cvs-batch.jar --target-date=2025-01-01 --end-date=2026-12-31
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT count(DISTINCT sales_date) AS days,count(*) AS facts,sum(sales_qty) AS sold,sum(waste_qty) AS waste FROM t_daily_sales;"
(Get-ChildItem data/lake/sales -Recurse -Filter sales.parquet).Count
```

起止日均包含在内。默认种子下，完整数据应有 730 天、219,000 行、3,616,288 件销售、238,107 件废弃、730 份分区文件。批量运行复用同一个 JVM，每天独立启动 Job。某天失败即以非零退出码结束，修复后从失败日期重新执行即可。

### 验证 Parquet

日分区路径为 `data/lake/sales/date=YYYY-MM-DD/sales.parquet`。需要额外分析时，可在 DuckDB 中执行以下 SQL。关闭自动 Hive 分区推断可仅返回文件内原始 13 列，营业日字段为 sales_date。

```sql
SELECT sales_date, count(*) AS rows_per_day, sum(sales_qty) AS sold
FROM read_parquet('data/lake/sales/date=*/sales.parquet', hive_partitioning=false)
GROUP BY sales_date ORDER BY sales_date;
```

## 3. 处理流程和失败语义

`dailySalesJob` 的参数为 `target_date` 和唯一的 `run_id`。每次运行都会重新读取当日文件，数据库审计记录各自保留。PostgreSQL 会话锁阻止两个进程同时导入同一日期。启动前的配置、数据库连接或锁冲突发生在 Job 创建前，错误会输出到终端。

| Step | 处理逻辑 | 失败时的结果 |
| --- | --- | --- |
| stageSales | FlatFileItemReader → SaleProcessor → JdbcBatchItemWriter。默认每 100 行提交到独立执行 ID 的暂存区，可用 `--cvs.chunk-size=50` 调整 | 对暂存写入的瞬时数据库异常最多尝试 3 次，间隔 200、400 毫秒。字段错误跳过并记录，最多 300 行 |
| publishSales | 校验无拒绝行且行数等于门店数 × 商品数。在单个事务中按日期、门店、商品 UPSERT | 文件缺失、表头错误、重复键、任何坏行或数据不全均不会发布当天结果 |
| archiveSales | 从已提交的销售表按门店和商品排序回读。DuckDB JDBC 写 ZSTD Parquet，先写同目录临时文件再原子替换 | 若写盘失败，数据库已提交，作业记为 FAILED，已发布数量仍为 300。解决权限、空间或文件占用问题后重跑同一天 |

- 支持 `--cvs.data-dir=其他目录` 切换 CSV 和归档根目录。输入固定为 `daily/YYYY-MM-DD.csv`。不要把测试输入指向正式数据库进行试写。
- 处理器清除字段两端空格、统一天气和布尔值大小写，检查列数、日期、主数据、非负数量、库存守恒、缺货、天气、温度和周末标识。行级错误会写到 `rejects/日期-执行ID.txt`，包含行号和原因。文件级和数据库错误查看执行日志。
- `t_batch_job_log` 记录 RUNNING、SUCCESS、FAILED，处理数量指已发布的销售行数。可关联 `batch_step_execution` 查看各步的 read_count、write_count、process_skip_count 和 rollback_count。
- 正常结束或捕获到失败后会清理本次暂存记录。强制终止 JVM 或数据库断连可能留下 RUNNING 记录和暂存数据，新执行 ID 会与其隔离。数据库与文件系统没有跨资源事务，归档失败时须在下游分析前重跑修复。
