# Step 4 · 智能发注

从项目根目录运行。原有销售任务仍然是默认任务。指定 `--job=orders` 时，`--target-date` 是订单对应的销售日 T+1，同时作为 `t_batch_job_log.target_date`。例如给 2027-01-01 发注，Batch 会用 2026-12-31 作为 FastAPI 的 `as_of_date`。

## 本机快速验证，无需 Docker

前提为 Step 1 的主数据和每日 CSV、Step 2 的 Parquet、Step 3 的虚拟环境和已训练模型。在这台机器上运行过完整的两年回放，可以直接使用现有模型。若缺少 Parquet，先按 [Step 2](README.md) 运行 730 天回放，再按 [Step 3](../analytics/README.md) 训练。使用回放数据时请避免 Maven clean，它会删除 `batch/target` 下的回放目录。

第一个 PowerShell 窗口启动预测服务。联调测试关闭 Ollama，确保重复请求的日文模板固定。

```powershell
cd D:\codex\web\webAI
$env:CVS_OLLAMA = '0'
.\analytics\.venv\Scripts\python.exe -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

第二个 PowerShell 窗口运行构建及联调。JAVA_HOME 可以换成其他 JDK 21。

```powershell
cd D:\codex\web\webAI
$env:JAVA_HOME = 'D:\IntelliJ\IntelliJ IDEA 2024.3.3\jbr'
Invoke-RestMethod 'http://127.0.0.1:8000/health'
.\batch\mvnw.cmd -f batch/pom.xml package
.\batch\mvnw.cmd -f batch/pom.xml "-Dtest=OrderReplayIT" test
```

默认构建包含 15 项测试，使用临时 PostgreSQL 17 和模拟 HTTP 服务。独立的 `OrderReplayIT` 调用正在运行的真实 FastAPI。它会在另一套临时 PostgreSQL 中建表、导入主数据、用打包的 JAR 跑最后 7 天 ETL、两次执行元旦发注任务，然后导出结果并关闭测试库。Python 服务读取原有完整的数据湖。可加 `"-DasOf=2026-12-03"` 改变截止日，需先训练相应历史模型。

测试成功后，查看最新输出并独立复算所有建议量。

```powershell
$csv = Get-ChildItem batch/target/orders-*/orders.csv | Sort-Object LastWriteTime -Descending | Select-Object -First 1
python scripts/verify_orders.py $csv.FullName
Import-Csv $csv.FullName -Encoding UTF8 | Select-Object -First 5 | Format-Table
Import-Csv (Join-Path $csv.DirectoryName 'jobs.csv') | Select-Object -Last 2 | Format-Table
```

预期看到 `300 unique combinations, 600 quantities checked`。校验器用 Step 1 的原始日文件、保质期和导出的预测值复算 Rule 和 AI 两种发注量。默认数据与模型下，2027-01-01 共有 300 条 DRAFT，Rule 合计 4,479 件，AI 合计 3,420 件，108 条日文模板解释。两次执行均为 SUCCESS，实际写入数依次为 300、0。差异仅代表补货数量不同，不能据此推算节省金额或 ROI。

## 持久化运行

先按 [Step 2](README.md) 初始化 Docker PostgreSQL、导入主数据和销售记录。确保 PostgreSQL 与 FastAPI 的数据来自同一份模拟输入。若已完成全量入库和正式数据源训练，可跳过下方的导入和训练。

以下是从已初始化且主数据齐全的空销售表开始的示例。转换数据源后先停止原 API，再执行这些命令。

```powershell
$env:JAVA_HOME = 'D:\IntelliJ\IntelliJ IDEA 2024.3.3\jbr'
$java = "$env:JAVA_HOME\bin\java.exe"
$py = '.\analytics\.venv\Scripts\python.exe'
docker compose up -d --wait postgres
docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/seed.sql
& $java -jar batch/target/cvs-batch.jar --job=sales --target-date=2025-01-01 --end-date=2026-12-31
& $py -m analytics.train
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

另开 PowerShell，在项目根目录执行。默认不设促销，整个商圈的促销计划可用逗号分隔的 SKU 编号传入。

```powershell
$java = 'D:\IntelliJ\IntelliJ IDEA 2024.3.3\jbr\bin\java.exe'
& $java -jar batch/target/cvs-batch.jar --job=orders --target-date=2027-01-01
& $java -jar batch/target/cvs-batch.jar --job=orders --target-date=2027-01-01
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT order_date,status,count(*),sum(rule_based_qty),sum(ai_recommended_qty),count(llm_reason_jp) FROM t_order_recommendation WHERE order_date='2027-01-01' GROUP BY order_date,status;"
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT job_execution_id,target_date,status,records_processed,duration_ms,error_message FROM t_batch_job_log WHERE job_name='orderRecommendationJob' ORDER BY job_execution_id DESC LIMIT 5;"
```

如需改变促销计划，可执行以下命令。它会更新同日发生变化的草稿。

```powershell
& $java -jar batch/target/cvs-batch.jar --job=orders --target-date=2027-01-01 "--promo-product-ids=1,15"
```

可用 `--end-date` 执行连续多日。每个目标日期单独提交。促销列表应用于整个日期范围的所有门店。FastAPI 要求 T 及之前连续 30 天的分区和训练截止日不晚于 T 的模型。PostgreSQL 要求 T 及之前 7 天的完整销售记录。默认接口为 `http://127.0.0.1:8000/predict`，可通过 `CVS_PREDICT_URL` 或 `--cvs.predict-url` 覆盖。

## 计算口径

假设每天开店前到货一次。两种方法共用同一套库存策略，便于后续比较预测方法对发注的影响。以下参数是 PoC 的保守初始值，尚未根据成本或服务水平优化。

1. Rule 需求取 T−6 至 T 的销售均值。AI 需求取接口返回的 `ai_predicted_sales`。
2. 波动量取同一窗口的总体标准差 σ。安全库存取 `min(0.5 × σ, 需求 × 上限比例)`。保质期 1 天、2 天、3 天及以上分别按 5%、10%、20% 封顶。
3. 可结转库存为 T 日期初库存减销量减废弃量。保质期 1 天时不能跨日，直接按 0 处理。多日商品使用闭店时已扣除过期废弃的余量。
4. 建议量为 `max(0, ceil(需求 + 安全库存 − 可结转库存))`。向上取整前保留 9 位小数消除均值除法造成的尾差。原始 AI 销量预测独立保存，精度为 3 位小数。

例如门店 1、商品 3（梅おにぎり）保质期 2 天，T 日结余 9 件，近 7 天日均 19.14 件、总体标准差 7.72 件，AI 预测 8.889 件。安全库存受 10% 上限约束，Rule 建议 13 件，AI 建议 1 件。

## 事务、重试与人工审核

- `orderRecommendationJob` 共享销售日 T 的 PostgreSQL 会话锁，避免与当天 ETL 或另一份同日发注同时运行。
- `fetchForecast` 在数据库写事务之外批量请求 `POST /predict`，携带 `explain=true` 和日语选项。连接超时 2 秒，完整响应默认限时 10 秒，可用 `--cvs.predict-timeout=15s` 调整。网络异常、HTTP 408、429 和 5xx 最多尝试 3 次，重试前分别等待 250 和 500 毫秒。其他 4xx、无效 JSON 和业务校验错误直接失败。
- Ollama 不可用时 Step 3 返回日文模板。FastAPI 不可用时停止发布，避免将规则值当作 AI 预测落库。HTTP 409 通常意味着没有合适的模型，422 需检查历史分区和促销编号。
- `publishOrders` 核对预测日期、模型时间上限、门店与商品覆盖、库存、保质期和 7 日均值。全部通过后按日期、门店、商品执行单事务批量 UPSERT。任意一行写入失败会回滚当天的整个批次。
- 新记录状态为 DRAFT。只更新内容变化的 DRAFT，保留草稿中已有的 `human_final_qty`。APPROVED 的预测、解释和人工数量全部保留。启用 Ollama 后若文本发生变化，相应草稿也会计入更新。
- 每次运行生成独立执行 ID。业务日志记录 RUNNING、SUCCESS 或 FAILED，`records_processed` 统计实际新增和更新的行。相同输入与响应重跑时应为 0。失败退出码非零，修复原因后重跑同一命令即可。连接数据库失败或未取得锁时 Job 尚未创建，请查看终端输出。
