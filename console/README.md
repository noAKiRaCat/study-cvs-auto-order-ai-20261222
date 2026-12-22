# Step 5 · MiseFlow 便利店运营管理台

管理台包含经营概览、销售与库存、AI 销量预测、发注审核、策略对比和 Batch 监控。Angular 22 生产包由 FastAPI 同源提供，图表、图标与字体都使用本地资源。

## 在当前电脑上启动

在 Windows PowerShell 进入项目根目录。当前工作区已有虚拟环境、模型、回放和前端产物。

```powershell
cd D:\codex\web\webAI
$py = '.\analytics\.venv\Scripts\python.exe'
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

访问 [经营概览](http://127.0.0.1:8000/)、[发注审核](http://127.0.0.1:8000/#orders)、[策略对比](http://127.0.0.1:8000/#compare) 或 [API 文档](http://127.0.0.1:8000/docs)。Ctrl+C 停止。已有旧版服务时请先停止再运行，静态资源目录在启动时挂载。管理台面向单机练习，未实现登录与权限分级，请仅绑定本机。

### 数据模式

左侧导航底部显示运行模式，点击可查看来源、分区和评估日期。

- **本地回放**。当 Step 3 使用 Step 2 的 replay 目录时自动选择。首次使用会把最近一份完整的 `batch/target/orders-*/orders.csv` 和 `jobs.csv` 导入独立的 `data/console/orders-*.sqlite3`。审批保存在该副本中，不改原文件或 PostgreSQL。Batch 页只显示快照中的任务。新生成的 Step 4 回放在重启后使用新的独立副本。避免在需要这些文件时执行 Maven clean。
- **PostgreSQL**。默认用于正式数据湖或自定义数据目录，直接查询 `t_batch_job_log`、`t_order_recommendation` 并写入人工数量及状态。采用 Step 1 的 .env 或 POSTGRES_HOST、POSTGRES_PORT、POSTGRES_PASSWORD 环境变量，用户和库名均为 cvs。数据库不可用时显示错误，不切换到副本。
- 用 `$env:CVS_CONSOLE_DB = 'replay'` 或 `$env:CVS_CONSOLE_DB = 'postgres'` 可明确指定模式，并在同一个终端启动 FastAPI。需要恢复自动选择时执行 `Remove-Item Env:CVS_CONSOLE_DB -ErrorAction SilentlyContinue`。销售、库存、历史预测来自 Parquet，商品及门店名称来自主数据 CSV。切换到正式库时请保证批处理、Parquet 和主数据来源一致。

### 首次安装或重新构建

本机验证环境为 Node.js 26、npm 12、Python 3.14、Chrome。首次安装依赖需联网。先按根目录文档完成 [Step 1](../README.md)、[Step 2](../batch/README.md)、[Step 3](../analytics/README.md) 和 [Step 4](../batch/ORDERS.md)。回放模式需要完整的 730 天销售回放、Step 4 联调输出，以及同一种子生成的 `data/evaluation/demand.csv`。若只需更新 UI，可以仅执行 npm 两条命令。

```powershell
$py = '.\analytics\.venv\Scripts\python.exe'
& $py -m pip install -r analytics/requirements.txt
npm.cmd --prefix console ci
npm.cmd --prefix console run build
& $py -m analytics.train
& $py -m analytics.backtest
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

生成的页面位于 `console/dist/browser/`。开发时也可另开终端运行 `npm.cmd --prefix console start`，访问 http://127.0.0.1:4200/，代理会将 /manage 和 /predict 请求转发至 8000 端口。修改历史数据、增加销售分区或更换数据源后，请重新训练、运行 backtest 并重启服务。训练和回测均不会在审核页面自动触发。

## 功能与验证

| 页面 | 推荐验证操作 |
| --- | --- |
| 经营概览 | 选择门店、截止日和周期，核对销售额、销量、闭店结余、废弃率。较上期按前一等长时段比较。下方发注和任务显示各自最新数据 |
| 销售与库存 | 按门店及 SKU 筛选，比较期初、销量和闭店库存，导出当前区间每日 CSV。商品表结余为期末当天值 |
| AI 销量预测 | 选择单一门店和商品，查看历史实际销量、留出集预测、MAE 与曲线最后一天的 T+1 预测。全部门店切换到单品页时默认选择门店 1。次日值取自 /predict，默认无促销计划 |
| 发注审核 | 选择发注日，在最终发注量栏输入非负整数，保存后刷新。可以直接批准，也可勾选多条批量批准。全选覆盖当前筛选结果的全部分页。导出文件只含已保存数据 |
| 策略对比 | 切换 7、14、30、90 天并修改增量投入。将投入改成 0，ROI 应显示为无定义。可点击“回放与指标口径”查看解释 |
| Batch 监控 | 点击状态卡和任务选择器，检查执行 ID、营业日、耗时、处理行数与错误详情。最近 1,000 条记录，每 15 秒刷新。发注任务重跑成功但变更 0 行是正常结果 |

审批按原主键和页面读取时的版本进行核对，PostgreSQL 会逐行加锁。同一批次中任何一行版本过期或已批准，整个提交返回 HTTP 409 并回滚。刷新后重新核对再提交。最终数量可以为 0。批准将状态改为 APPROVED，Step 4 重跑保留已批准记录。模拟系统不会向供应商发送订单。

## 回测方法和边界

[backtest.py](../analytics/backtest.py) 从 Step 3 的特征快照截取最后 90 天作为留出期，使用更早的标签拟合固定 LightGBM，预测阶段将次日促销计划设为 0。默认训练截止日为 2026-10-02，回放覆盖 2026-10-03 至 2026-12-31。每个策略各有 27,000 个门店商品日，合计 54,000 行。结果保存在按数据源隔离的 `data/analytics/<路径摘要>/backtest.parquet`。

- 先固定预测，再读取模拟器的真实需求和到货文件。使用历史到货批次及销售还原回放起点的库存年龄，两个策略从相同库存开始。Java Step 4 的安全库存算法在 Python 中复算，分别扣除两条路径的结余，按 FIFO 销售并日末废弃。
- Rule 使用历史近 7 天均值，AI 使用当时能观测到的历史特征。两者共用原始的销售历史、波动度与潜在需求，各自结转模拟库存。模拟销量不反馈给下一天的模型。短周期筛选是完整回放的尾段，不会重置库存。
- 历史曲线比较预测和观察到的销量，缺货成本评估使用独立的潜在需求。最新 T+1 点复用 Step 3 服务的可用模型，未参与上述历史统计。
- 废弃率 = 废弃量 ÷（售出量 + 废弃量）。缺货率 = 需求未能全部满足的门店商品日数 ÷ 门店商品日总数。
- 经营损失 = 废弃量 × 进价 + 缺货件数 ×（售价 − 进价）。每日曲线是经营损失。总成本只统计上述两类损失和本期增量投入，不含房租、工资等共同成本。
- AI 增量投入是所选门店及周期的合计假设，切换范围后可自行调整，未自动按店日分摊。净节省 = Rule 总成本 − AI 总成本。ROI = 净节省 ÷ AI 增量投入。零投入没有可定义的 ROI。合成回放仅供 PoC，不能据此推断实际店铺收益。

默认全部门店最近 30 天为 2026-12-02 至 2026-12-31，模拟投入 ¥50,000。Rule 总成本 ¥3,625,261，AI 总成本 ¥2,576,846，净节省 ¥1,048,415。废弃率分别为 7.54% 和 4.50%，缺货率分别为 35.71% 和 29.90%。

## 自动验证

```powershell
& $py -m pytest -q analytics/tests
& $py -m analytics.check_console
```

浏览器测试需要本机 Chrome、已构建的 Angular 产物、完整回放和已生成的模型。可设置 `$env:BROWSER_CHANNEL = 'msedge'` 使用 Edge。脚本启动随机本地端口和一次性的发注副本，操作 6 个页面，验证筛选、0 件保存、单条与批量批准、刷新持久化和移动端导航。测试结束自动关闭浏览器及服务，不写正式库。截图位于 `console/test-results/`。
