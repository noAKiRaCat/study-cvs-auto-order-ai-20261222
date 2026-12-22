# Step 3 · 本地 T+1 销量预测服务

销售日 T 闭店后，以 T 为信息截止日，预测下一自然日的门店 × 商品销量。服务只读 Step 2 的 Parquet 和 Step 1 主数据，无需连接 PostgreSQL。发注量、安全库存与草稿写入由 [Step 4 发注任务](../batch/ORDERS.md) 处理。

## 快速开始

下列命令在项目根目录用 PowerShell 执行。本机已在 Python 3.14 x64 验证。初次安装需要联网，训练、预测和模板解释可以离线运行。

```powershell
cd D:\codex\web\webAI
# 新环境首次准备时执行这两行
python -m venv analytics/.venv
.\analytics\.venv\Scripts\python.exe -m pip install -r analytics/requirements.txt
```

已有虚拟环境时从这里开始。训练完成后可直接复用模型，无需每次重启服务都训练。

```powershell
$py = ".\analytics\.venv\Scripts\python.exe"
& $py -m pytest -q analytics/tests
& $py -m analytics.train
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

在浏览器打开 [FastAPI 交互文档](http://127.0.0.1:8000/docs)，或者在另一个 PowerShell 窗口执行下面的命令。按 Ctrl+C 停止服务。使用单个 worker，避免多进程同时训练同一目录。

### 数据源与模型目录

1. 设置了 `CVS_SALES_DIR` 时，优先使用指定的分区根目录，例如 `$env:CVS_SALES_DIR = 'D:\cvs\lake\sales'`。
2. 否则优先使用 `data/lake/sales`。每个营业日应有一份 `date=YYYY-MM-DD/sales.parquet`。
3. 仅当正式目录不存在时，自动使用 `batch/target/replay-*/lake/sales` 中分区最多的一套回放。不会把多个目录拼起来。回放目录可能随 Maven clean 被删除，重建方法见 [Step 2 完整回放](../batch/README.md)。默认的两天快速回放不足以训练模型。

启动时选定数据源。更换数据目录后请重启、检查 `GET /health` 并重新训练。模型目录为 `data/analytics/<数据源路径摘要>/`。摘要标识路径，不检测文件内容变化。原位置修正历史数据或重生成主数据后也应重新训练。服务不会读取 `evaluation/demand.csv`。

## 在 PowerShell 验证 API

```powershell
$base = 'http://127.0.0.1:8000'
$health = Invoke-RestMethod "$base/health"
$health
Invoke-RestMethod "$base/model" | ConvertTo-Json -Depth 5

# 查看一个门店、一个 SKU 在 T 日闭店后的特征
$one = @{as_of_date=$health.last_date; store_id=1; product_id=1}
Invoke-RestMethod "$base/features" -Method Post -ContentType 'application/json' -Body ($one | ConvertTo-Json)

# 取得 T+1 的销量和中文异常解释
$one.explain = $true
$one.language = 'zh'
$r = Invoke-RestMethod "$base/predict" -Method Post -ContentType 'application/json' -Body ($one | ConvertTo-Json)
$r.target_date
$r.items | Format-List

# 省略门店和商品过滤条件，得到全部 300 个组合
$body = @{as_of_date=$health.last_date} | ConvertTo-Json
$batch = Invoke-RestMethod "$base/predict" -Method Post -ContentType 'application/json' -Body $body
$batch.items.Count
($batch.items | Where-Object anomaly).Count
```

完整两年数据的截止日为 2026-12-31，预测日为 2027-01-01。门店 1、商品 1 的参考结果约为 15.62 件，近 7 日均值为 33.14 件。这里的 2027 年元旦是假日规则推导出的已知日历特征。

| 接口 | 使用方式 |
| --- | --- |
| GET /health | 检查进程、数据路径、分区数、可用模型日期、是否启用 Ollama。进程在线时仍可能需要先训练模型 |
| GET /model | 查看最新模型的训练截止日和验证指标。可带 `?as_of_date=2026-12-31` 指定可用模型的上限 |
| POST /train | JSON 请求体为 `{}` 时使用最新数据和默认 28 天验证集。可指定 `as_of_date` 和 `validation_days` |
| POST /features | 必填 `as_of_date`。可指定 `store_id`、`product_id`、`promo_product_ids` |
| POST /predict | 与特征请求相同，可另设 `explain` 和 `language`。返回 `as_of_date`、`target_date`、`trained_through` 和 `items` |

预测结果中 `ai_predicted_sales` 是非负的期望销售件数，保留三位小数。`closing_stock` 是 T 日扣除销售和废弃后的库存。`change_ratio` 为相对近 7 天均值的变化比例，均值为零时返回 null。每行保留门店、商品 ID 供后续 Spring Batch 关联。

### 预测历史日期与促销情景

模型按训练截止日期保存。预测只使用训练截止日不晚于 T 的最新版本。若仅有 2026-12-31 的模型，预测更早日期会返回 409。需要先单独训练历史版本。例如预测 2026-12-04 时，先训练到 12 月 3 日。

```powershell
$past = @{as_of_date='2026-12-03'; validation_days=28} | ConvertTo-Json
Invoke-RestMethod "$base/train" -Method Post -ContentType 'application/json' -Body $past
$promo = @{as_of_date='2026-12-03'; store_id=1; promo_product_ids=@(1, 15)} | ConvertTo-Json
Invoke-RestMethod "$base/predict" -Method Post -ContentType 'application/json' -Body $promo
```

也可在命令行使用 `& $py -m analytics.train --as-of-date 2026-12-03 --validation-days 28`。同一截止日重训成功后替换模型文件。

- HTTP 409 表示无符合日期的模型、模型不兼容或有另一次训练正在执行。
- HTTP 422 表示请求、主数据编号、分区完整性或历史天数不满足要求。推理需要连续 30 天。训练至少需要 30 天历史、14 天拟合和指定验证天数，默认共 72 天。
- HTTP 503 表示 DuckDB 读取或处理失败，检查主数据和 Parquet 是否可读。

## 特征和评估口径

[features.sql](features.sql) 使用独立的门店、商品时间窗口。加载前限制分区日期不晚于 T，加载后核对每一天的主数据组合、唯一性、分区和营业日。特征文件位于 `features-YYYY-MM-DD.parquet`，包含以 T+1 为目标的历史样本和标签 `actual_sales`。[model.py](model.py) 使用显式特征白名单，模型以 LightGBM 文本和元数据一同保存在 `model-YYYY-MM-DD.json`。

| 字段 | 含义 |
| --- | --- |
| lag_1、lag_7、lag_14 | 相对预测日的 1、7、14 天前销量，lag_1 即 T 日销量 |
| avg_7、avg_30、std_7 | 截止 T 的 7/30 天均值、7 天总体标准差 |
| weekend_coef | 近 30 天周末均销量除以非节假日工作日均销量，缺少样本或分母为零时取 1 |
| stockout_rate_7、stockout_rate_30 | 对应窗口内发生缺货的天数占比 |
| waste_avg_7、closing_stock | 近 7 天平均废弃量及 T 日结余 |
| temp_avg_7、temp_last、rain_rate_7 | 历史温度与降雨。没有 T+1 的预报档案，不使用次日实测值 |
| dow、weekend、holiday、season_sin、season_cos | 目标日日历，假日沿用 Step 1 的简化集合 |
| promo_plan | 假设历史促销已提前排定，用历史促销标记拟合。推理通过 promo_product_ids 提供全店统一计划，未提供时按无促销处理 |

模型使用 CPU、最多 4 个线程和 Poisson 目标。先按目标日期留出最后 28 天，在更早数据上拟合固定模型，逐日用截至前一日的历史计算验证特征。之后在截止日期内的全部有标签数据上重新拟合供服务使用。它评估每天重新获得前一日实绩的 T+1 情景，不能解读为一次预测未来 28 天。

完整默认样本共有 219,000 行，扣除 30 天窗口后得到 210,000 条有标签样本。验证期为 2026-12-04 至 2026-12-31，共 8,400 条。参考结果如下。

| 方法 | MAE（件） | RMSE（件） | WAPE |
| --- | ---: | ---: | ---: |
| 近 7 天均值 | 4.4066 | 5.9407 | 27.32% |
| LightGBM，未提供促销计划 | 2.7775 | 3.9142 | 17.22% |
| LightGBM，假定促销计划已知 | 2.6178 | 3.6718 | 16.23% |

WAPE 为绝对误差总和除以实际销量总和。销量受到历史缺货的限制，预测可能低估潜在需求。评估废弃、缺货成本和 ROI 还需要在相同需求序列上回放两种发注策略。

## Ollama 可选解释

默认禁用 Ollama，预测不会请求任何远程模型。请求 `explain=true` 时仅对异常行生成解释。触发条件为与 7 日均值的绝对差至少 3 件且至少达到该均值的 30%。语言为 `ja`（默认）或 `zh`。

如已安装 Ollama，可在本地准备模型后，设置环境变量并重启 API。首次拉取模型需要联网。

```powershell
ollama pull qwen2.5:1.5b
$env:CVS_OLLAMA = '1'
$env:CVS_OLLAMA_MODEL = 'qwen2.5:1.5b'
& $py -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

服务仅访问 `127.0.0.1:11434/api/generate`。每批最多为绝对变化最大的 3 行并发请求改写，单次限时 3 秒。其余异常、服务离线、超时、模型不存在或返回格式及数字不符时都保留模板。LLM 不参与销量计算。正常行及未请求解释的行返回 `reason_source=none`，异常行可为 `template` 或 `ollama`。通用字段 `reason` 存放所选语言的解释，日语时同时填充 `llm_reason_jp`。
