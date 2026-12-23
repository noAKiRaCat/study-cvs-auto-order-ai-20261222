# DuckDB 特征与 LightGBM 训练

预测的问题是“给定截至今晚看到的资料，明天可能卖多少件”。把资料整理成数字列的过程叫特征工程。历史上明天实际卖出的数量是这条样本的标签，也就是训练时要学会预测的答案。

![特征、验证模型、上线模型与预测](figures/04-model.svg)

## 1. 文件是怎么被找到的

[Settings.load](../analytics/config.py#L20) 先看环境变量 CVS_SALES_DIR，其次看 data/lake/sales。仅当后者不存在时，才去 batch/target/replay-*/lake/sales 里选择分区最多的一套。不会将两个来源拼起来。即使正式目录是空的，也会优先选择它。`GET /health` 会告诉你当前进程选了哪套。

`data/analytics/<路径摘要>/` 的目录名由销售目录路径生成，换路径通常也会切换模型目录。同一路径下修改内容不会自动通知模型，修正历史后要重新训练、回测。Config 还会读取 CVS_OLLAMA 和 CVS_OLLAMA_MODEL。

[features.py](../analytics/features.py#L33) 里的 `@contextmanager` 允许调用方写 `with features(...) as db:`。在 yield 前打开 DuckDB、检查分区和主数据、创建临时表；调用方在 with 中写 SQL；退出时关闭连接。推理只加载 T−29 到 T，训练从最早分区加载到截止日。缺日、重复店品、日期与目录名不符都会被拒绝。

## 2. 在七行数据上亲手运行一个窗口

[features.sql](../analytics/features.sql#L4) 里 history 是刚读入的 Parquet。先用 PARTITION BY 把各家店的商品分开，再按营业日排序。下面是把源码中的命名窗口展开后的等价写法。

```sql
SELECT sales_date, sales_qty,
       avg(sales_qty) OVER (
         PARTITION BY store_id, product_id ORDER BY sales_date
         ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
       ) AS avg_7
FROM history;
```

| 营业日（12 月） | 25 | 26 | 27 | 28 | 29 | 30 | 31 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 店 1 商品 3 销量 | 25 | 8 | 7 | 22 | 24 | 28 | 20 |
| 是否缺货 | 是 | 否 | 否 | 否 | 是 | 是 | 否 |

以 31 日为当前行，往前 6 行再加自己，合计 134 件。avg_7 = 134 ÷ 7 ≈ 19.143。std_7 是总体标准差约 7.717，表示上周销量围绕均值波动的程度。布尔转整数后求均值，stockout_rate_7 = 3 ÷ 7 ≈ 42.86%。若少 1 天，前 6 行就可能跨越更多日历天，所以先验证连续性。

**lag_7 为什么写 lag(sales_qty, 6)？** 我们要预测 1 月 1 日，提前 7 天是 12 月 25 日。从当前行 12 月 31 日只需退 6 行。lag_1 直接用当前行的 20，lag_14 同理退 13 行。

## 3. 27 个输入列与模型看不到的字段

| 组 | model.COLUMNS 中的字段 | 业务含义 |
| --- | --- | --- |
| 店品 | store_id、product_id、office、residential、shelf_life_days、temp_sensitivity | 区分门店、商品和对气温的反应。车站店两个商圈指示都为 0 |
| 目标日 | dow、weekend、holiday、season_sin、season_cos、promo_plan | 已知星期与节假日，正余弦编码让年末和年初在周期上接近。促销计划由请求提供 |
| 历史销量 | lag_1、lag_7、lag_14、avg_7、avg_30、std_7、weekend_coef | 短期、月度、周末变化。周末系数用 30 天内周末均值除以非假日工作日均值，无有效分母或缺样本取 1 |
| 供给 | stockout_rate_7、stockout_rate_30、waste_avg_7、closing_stock | 缺货次数比例、平均废弃和今晚剩余 |
| 历史环境 | temp_avg_7、rain_rate_7、temp_last、promo_last | 过去 7 天温度与雨天比例、今天最高温和促销标记 |

SQL 还返回商品名、品类等用于展示的字段。模型只取 [COLUMNS](../analytics/model.py#L16) 的白名单。尤其不能把 actual_sales、模拟器潜在需求或目标日实测天气放进输入。训练暂时假设历史促销可提前获知，线上不传计划时一律取 0。

## 4. 从一条命令到可用模型

- [train.py](../analytics/train.py) 解析命令行，调用 [model.train](../analytics/model.py#L47)。它用进程内 Lock 阻止同一进程同时训练两次，优先在临时目录构建文件。建议本机单 worker。
- `_train` 将 f.target_date 与历史中的 t.sales_date 对齐，同时按店和商品匹配。从 t 取标签 actual_sales 和计划促销。前 30 天用于形成窗口，最后一天的次日没有已知答案，最终有 (730 − 30) × 300 = 210,000 条带标签样本。第一个标签日为 2025-01-31。
- DuckDB 的 fetchnumpy 取出列，NumPy 的 column_stack 按白名单顺序拼成矩阵 x，每行一个样本。y 是一列销量。`holdout` 是布尔数组，真表示留到验证时再用，`~holdout` 取相反部分。
- [fit](../analytics/model.py#L31) 用 LightGBM 拟合。可以把一棵树想成一串问题，例如“明天是假日吗”“这里是办公店吗”。一轮轮添加树来修正之前的误差。Poisson 目标用于非负计数，学习率 0.08，140 轮，每棵至多 48 个叶子，店、商品和星期按类别处理，最多用 4 个 CPU 线程。
- 默认将最后 28 天留出，先用较早的 201,600 行训练，逐日验证 8,400 行。比较七日均值、已知计划和不传计划。然后用全部有标签样本重新训练服务模型。验证成绩来自第一轮模型。
- 最终保存特征快照 features-日期.parquet 和模型 model-日期.json。JSON 包含 meta、columns 和模型文本 booster。`load_model` 选训练截止日不晚于 T 的最近版本，检查列顺序和日期，`predict` 重建模型后按同一列顺序输入，输出非负三位小数。

## 5. 怎么读误差

假设两天实际销量为 8、12，预测为 10、11。绝对误差分别是 2、1。MAE = (2 + 1) ÷ 2 = 1.5 件；RMSE = √((4 + 1) ÷ 2) ≈ 1.58 件，大偏差权重更大；WAPE = 3 ÷ 20 = 15%，实际销量合计为零时返回空。预测误差变小不必然意味着少丢钱，见第 08 章。

**自测** 如果只有训练至 12 月 31 日的模型，能用它预测 12 月 10 日吗？

**答案** 不能。它已经接触过该日答案。要预测 12 月 10 日，应将 as_of_date 设为 12 月 9 日并保证存在截止到当日或更早的模型。默认训练至少需要 30 + 14 + 28 = 72 天连续数据。

[返回目录](README.md) · [上一章](03-etl.md) · [下一章](05-fastapi.md)
