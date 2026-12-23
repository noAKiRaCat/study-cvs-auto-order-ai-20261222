# 动手实验与排错

所有命令使用 Windows PowerShell，在项目根目录执行。已有数据时先做实验 A～C，不用重新生成文件。下方结果以默认种子、完整两年历史和元旦发注快照为准。修改过训练时间或输入后，具体数字可能不同。

## A · 不启动任何服务，找出那 7 天

```powershell
Set-Location D:\codex\web\webAI
$py = '.\analytics\.venv\Scripts\python.exe'
$week = 25..31 | ForEach-Object {
  Import-Csv "data/daily/2026-12-$_.csv" -Encoding UTF8 |
    Where-Object { $_.store_id -eq '1' -and $_.product_id -eq '3' }
}
$week | Format-Table sales_date,stock_start_qty,sales_qty,waste_qty,stockout_flag
$week | Measure-Object -Property sales_qty -Average -Sum
```

应有 7 行，合计 134，日均约 19.143。找最后一行的 29、20、0。下一条命令读取 Step 4 快照，不会修改审批。需要已有 orders-* 目录。

```powershell
$csv = Get-ChildItem batch/target/orders-*/orders.csv | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Import-Csv $csv.FullName -Encoding UTF8 | Where-Object { $_.store_id -eq '1' -and $_.product_id -eq '3' }
& $py scripts/verify_orders.py $csv.FullName
```

默认元旦快照中 rule_based_qty=13，ai_predicted_sales=8.889，ai_recommended_qty=1。校验应显示 300 个店品、600 个建议量通过。CSV 里的 DRAFT 反映导出那一刻，后来在管理台做的审批应查 API。

## B · 从浏览器或终端单步调用 Python

先打开 [健康页](http://127.0.0.1:8000/health)。能看到 JSON 就不用再启动。若无法连接并已完成环境准备，在一个窗口运行下方命令，保持该窗口打开。自己启动的前台服务可按 Ctrl+C 结束。

```powershell
Set-Location D:\codex\web\webAI
.\analytics\.venv\Scripts\python.exe -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

另开窗口，先确认 source、partitions、last_date、models，再请求特征和预测。PowerShell 用 ConvertTo-Json 把键值表转换为请求体。

```powershell
$base = 'http://127.0.0.1:8000'
Invoke-RestMethod "$base/health"
$sample = @{as_of_date='2026-12-31';store_id=1;product_id=3}
$features = Invoke-RestMethod "$base/features" -Method Post -ContentType 'application/json' -Body ($sample | ConvertTo-Json)
$features | Select-Object avg_7,std_7,lag_7,closing_stock,holiday
$sample.explain = $true
$sample.language = 'zh'
$reply = Invoke-RestMethod "$base/predict" -Method Post -ContentType 'application/json' -Body ($sample | ConvertTo-Json)
$reply.items | Format-List
```

检查 lag_7 是 25，closing_stock 是 9，holiday 是 1。对照第 05 章的 JSON。尝试只把 language 改成 ja 并重新发预测请求，预测值应保持不变，解释语言随之改变。

## C · 在网页找到请求

打开 [管理台](http://127.0.0.1:8000/#forecast)，按 F12 → Network → Fetch/XHR。选丸の内中央店和梅おにぎり，点击 predict 请求查看 Payload 和 Response。再到发注审核找同一行，观察预测值和最终量。只看详情不会批准。可在上一个窗口核对下列返回值。

```powershell
Invoke-RestMethod "$base/manage/context" | Select-Object mode,source,snapshot,period
$rows = Invoke-RestMethod "$base/manage/orders?day=2027-01-01"
$rows | Group-Object status
Invoke-RestMethod "$base/manage/comparison?days=30&investment=50000" | Select-Object net,roi
```

默认 net=1048415，roi=20.9683。把 investment 改为 0，ROI 应为空。要体验保存和批准又想保留自己的草稿，建议运行下方隔离浏览器测试。直接在管理台批准会持久化，当前 UI 没有撤回按钮。

## D · 用自动化测试练习读代码

需要已有虚拟环境、完整回放、前端构建、Node 和 Chrome。Java 测试使用 JDK 21。测试可能生成构建产物、临时数据库和截图，不会用真实门店下单。

```powershell
Set-Location D:\codex\web\webAI
$py = '.\analytics\.venv\Scripts\python.exe'
& $py -m pytest -q analytics/tests
& $py -m analytics.check_console
.\batch\mvnw.cmd -f batch/pom.xml "-Dtest=OrderPolicyTest" test
```

先读测试的准备数据，再找调用语句，最后读 assert 断言。比如 [test_console](../analytics/tests/test_console.py#L16) 把重复提交、过期版本、保存数量 0和持久化串在一起。[check_console](../analytics/check_console.py) 复制回放 CSV 到临时目录、随机端口启动服务，再由 [e2e.mjs](../console/e2e.mjs) 操作浏览器。测试截图在 console/test-results。

## E · 缺少产物时，按依赖顺序从零回放

仅在需要重建时按顺序使用。生成器会覆盖同名 CSV，训练会替换同日模型，回测会替换同目录结果，新的订单快照会改变下次启动选中的审批副本。保留需要的旧文件。不要运行 Maven clean 清掉 batch/target 下的回放。

- 准备 JDK 21、Python、Node.js、npm 和 Chrome。首次获取依赖需联网。新环境参考根目录和各模块 README。以下使用项目验证过的 Python 3.14 与 Node 26 环境。
- 在根目录执行下方命令。已有输入且想保留时跳过生成器。已有虚拟环境可跳过 venv。Maven Wrapper 使用 JAVA_HOME 或系统 Java。确保未设置指向另一套数据的 CVS_SALES_DIR，且没有优先匹配的正式销售目录。

```powershell
python scripts/generate.py
python scripts/verify.py
.\batch\mvnw.cmd -f batch/pom.xml package
.\batch\mvnw.cmd -f batch/pom.xml "-Dtest=ReplayIT" "-Ddays=730" test
python -m venv analytics/.venv
$py = '.\analytics\.venv\Scripts\python.exe'
& $py -m pip install -r analytics/requirements.txt
& $py -m analytics.train
& $py -m analytics.backtest
npm.cmd --prefix console ci
npm.cmd --prefix console run build
$env:CVS_OLLAMA = '0'
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

- 另一个根目录终端确认 /health 有 730 个分区和模型。此时先让 API 可预测，第一次还没有订单快照，管理台可能暂时报错。再执行以下命令，导出 orders.csv 与 jobs.csv。

```powershell
.\batch\mvnw.cmd -f batch/pom.xml "-Dtest=OrderReplayIT" test
```

- 重启自己启动的 API，再做实验 A～C。ReplayIT 用临时 PostgreSQL 跑 730 天及一次重跑；OrderReplayIT 另开临时库，仅导入最后 7 天并跑两次发注。于是演示有 730 天销售，日志快照只有 9 条。两个回放过程使用不同数据库。

## F · 正式 PostgreSQL 路线

需要 Docker 和 .env，以下操作会修改正式本地业务库及数据湖。使用 [根目录说明](../README.md)、[销售 ETL 指南](../batch/README.md)、[发注运行指南](../batch/ORDERS.md)、[预测服务指南](../analytics/README.md) 与 [管理台指南](../console/README.md) 中的完整命令。先准备数据与主表、JAR、Python 依赖、前端构建，再按下列顺序操作。

```powershell
docker compose up -d --wait postgres
docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/seed.sql
java -jar batch/target/cvs-batch.jar --job=sales --target-date=2025-01-01 --end-date=2026-12-31
$env:CVS_CONSOLE_DB = 'postgres'
$py = '.\analytics\.venv\Scripts\python.exe'
& $py -m analytics.train
& $py -m analytics.backtest
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

确认唯一运行的 API 选择正式数据湖。另一窗口运行发注并只读查询。实时销售表和湖必须来自同一组输入。

```powershell
java -jar batch/target/cvs-batch.jar --job=orders --target-date=2027-01-01
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT * FROM t_order_recommendation WHERE order_date='2027-01-01' AND store_id=1 AND product_id=3;"
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT job_name,target_date,status,records_processed,error_message FROM t_batch_job_log ORDER BY job_execution_id DESC LIMIT 5;"
```

## 常见问题速查

| 症状 | 先检查哪里 | 下一步 |
| --- | --- | --- |
| 端口已占用 | /health 是否属于这个项目 | 可用就复用。切换模式需重启自己的旧进程，避免误停其他程序 |
| 首页 404，健康页正常 | console/dist/browser/index.html | 先 npm 构建再重启服务 |
| /predict 409 | 模型日期、路径、列定义 | 为截止日或更早日期训练模型 |
| /features 422 | detail、连续 30 天、门店商品 ID | 补齐缺失分区，确认请求字段和主数据 |
| /manage/orders 409 | 行可能已保存或批准 | 刷新重新核对，勿原样自动重试 |
| /manage/context 503 | mode、.env、Docker 或回放快照 | 正式模式检查连接，回放模式查看 orders-* 中两个 CSV |
| 策略页面 409 或曲线不同步 | 最新特征日期、backtest.parquet | 确认同一数据源，依次 train、backtest |
| PostgreSQL / FastAPI data mismatch | 同一店品的近 7 日均值、结余、保质期 | 核实 /health 路径并重导不一致日期，避免跳过校验 |
| 发注 SUCCESS 却写 0 条 | 对照前一次执行及已批准数 | 输入相同或已批准时可能完全正常 |

**自测** 只希望学习代码，需要执行 E 或 F 吗？不需要，离线手册已经收录核心代码。若当前工作区仍有默认回放，先做 A，再根据需要打开服务。

[返回目录](README.md) · [上一章](08-evaluation.md) · [下一章](10-code-map.md)
