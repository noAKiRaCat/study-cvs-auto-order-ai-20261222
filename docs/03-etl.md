# 销售 ETL 与失败恢复

ETL 是 Extract、Transform、Load 的缩写。这里从日文件提取文本，把它转为可信的销售记录，再加载到数据库。归档要在正式数据发布后做，否则分析层可能看到一份尚未通过检查的文件。

![从日文件到 Parquet 的正常与失败路径](figures/03-sales.svg)

## 1. 顺着一行数据读代码

打开 [SalesJobConfig](../batch/src/main/java/local/cvs/batch/SalesJobConfig.java)。先在文件中找 `stageSales(`，将下面的类型读成“输入 Line，输出 Sale”。reader 每次返回一行，processor 做转换，writer 接收一批处理过的对象。

```java
.<Line, Sale>chunk(chunkSize, transactions)
.reader(reader).processor(processor).writer(writer)
.faultTolerant()
.retry(TransientDataAccessException.class).retryLimit(3).backOffPolicy(backoff)
.skip(InvalidSale.class).skipLimit(300).listener(rejects)
```

| 方法 | 输入与处理 | 输出或失败 |
| --- | --- | --- |
| salesReader | 用 root/daily/日期.csv，UTF-8 读取。略过首行前会去掉 BOM 和首尾空格，与 Sale.COLUMNS 比较 | Line(number, text) 带原始行号。缺文件或表头不符时直接失败 |
| saleProcessor 工厂 | 先查询门店和商品 ID 并转成集合，避免每行查库 | 主数据为空提示执行 seed.sql |
| SaleProcessor.process | tokenizer 按列解析，FieldSet 从下标 0 取日期，1、2 取店和商品，3～5 取销量、期初、废弃 | 转为带 executionId 的 Sale。失败包装成 InvalidSale |
| stageWriter | 将 :storeId 等命名参数映射到 Sale 的属性，JDBC 批量写 | 暂存表按本次执行隔离。重复主键属于数据库错误 |
| rejects.onSkipInProcess | 记录行号、原因、原始行 | data/rejects/日期-执行ID.txt，方便回到原 CSV 定位 |

[Sale.java](../batch/src/main/java/local/cvs/batch/Sale.java) 是一个 Java record，适合只携带数据的对象。它额外带有本次运行 ID，`COLUMNS` 仍只列 13 个业务字段。[SaleProcessor.process](../batch/src/main/java/local/cvs/batch/SaleProcessor.java#L35) 对天气转大写，只接受 RAIN、SUNNY、CLOUDY；布尔值忽略大小写，只接受 true/false；温度最多一位小数。周末标志由日期复核，节假日标志在这里仅校验布尔格式。

**试着代入。** 29 件开店，20 售出，0 废弃，校验通过。若将废弃改成 10，20 + 10 超过 29，会得到 invalid inventory。若仍剩 9 件却标记缺货，会得到 stockout with unsold units。先转 long 再相加可避免两个很大的 int 相加溢出。

## 2. 为什么既允许跳过又不允许发布

假设前 200 行两个 Chunk 已经提交，第 300 行数量为负。跳过使程序可以尽量收集更多错误行。此时暂存可能有 299 行，正式表还没动。`publishSales` 要求跳过数为 0、期望数大于 0，且当前执行的暂存数等于门店数 × 商品数。

```sql
SELECT count(*) FROM m_store CROSS JOIN m_product;
SELECT count(*) FROM t_sales_stage WHERE execution_id = ?;
```

CROSS JOIN 枚举所有店品组合。单看总行数难以发现“缺一个、重复一个”，所以 [stage.sql](../batch/src/main/resources/stage.sql) 还有主键和外键。就算额外附带一行错误、其余 300 行都正确，跳过数也会阻止发布。任务正常进入 afterJob 后还会清理暂存，事后排错优先看拒绝文件和日志。

通过检查后，单个事务执行 `INSERT ... SELECT ... ON CONFLICT ... DO UPDATE`。冲突时用 EXCLUDED 中的新数据更新原行。对同一份 CSV 重跑，正式表仍有 300 条，销售任务的写入数通常还是 300。第 06 章的发注 SQL 额外比较字段，重跑计数会不同。

## 3. 哪些错值得重试

| 情况 | 程序反应 | 人怎么处理 |
| --- | --- | --- |
| 短暂数据库故障 | 暂存阶段匹配 TransientDataAccessException，retryLimit 为 3，退避从 200ms 起翻倍 | 若仍失败先查数据库，恢复后重跑 |
| 非法日期、库存或编号 | 处理器抛 InvalidSale，最多跳过 300 行并记录，整日不能通过发布 | 按拒绝文件修复输入，再跑该日 |
| 缺文件、表头错、重复主键 | 不属于上述可跳过的行错误，任务失败 | 核实路径、列顺序、联合主键 |
| 缺少整行但没有脏行 | 暂存数量不足，发布时报 Incomplete day | 按主数据组合找漏掉的行 |
| 写文件失败 | 可能已有正式库记录，日志标失败 | 检查路径、磁盘空间、权限后重跑同日 |

## 4. 为什么先写 .part 文件

[ParquetArchive.export](../batch/src/main/java/local/cvs/batch/ParquetArchive.java#L23) 按营业日在分区目录建临时文件。write 从 PostgreSQL 读已发布的 13 列，按店与商品排序，用 `jdbc:duckdb:` 打开进程内数据库，建表并批量插入，再用 COPY 输出 ZSTD 压缩的列式文件。

```text
data/lake/sales/date=2026-12-31/sales-随机值.part
                 ↓ 同目录原子移动
data/lake/sales/date=2026-12-31/sales.parquet
```

读者只找最终文件名，正常情况下不会读到写了一半的文件。临时文件在 finally 清理。数据库提交和文件移动分属两个步骤，无法由同一个数据库事务一起撤销。若归档失败，先停止依赖当天分区的预测，再用同一输入重跑。核对数据库和 Parquet 行数、销量后才继续。

**自测** 想知道上面两个失败情景是否真的覆盖，在 [DailyJobTest](../batch/src/test/java/local/cvs/batch/DailyJobTest.java#L122) 中读 `invalidLateRowPreservesPreviousDayVersion` 和 `archiveFailureReportsCommittedRowsAndCanBeRepaired`。前者保护原有版本，后者验证已经提交的行数与重跑修复。

[返回目录](README.md) · [上一章](02-spring.md) · [下一章](04-features.md)
