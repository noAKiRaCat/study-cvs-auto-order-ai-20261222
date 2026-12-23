# 模拟数据与五张表

**从文件里找出 9 个结余。** 打开 `data/daily/2026-12-31.csv`，首行是列名。第 4 行是我们要追踪的店 1、商品 3。读一行时先定位日期、店、商品，再看数量。

```csv
sales_date,store_id,product_id,sales_qty,stock_start_qty,waste_qty,stockout_flag,weather,temp_max,temp_min,is_weekend,is_holiday,is_promo
2026-12-31,1,3,20,29,0,false,RAIN,7.8,-2.0,false,false,false
```

开店 29 个，卖 20 个，过期丢掉 0 个，闭店剩 9 个。当天最高温 7.8°C，下雨，工作日，无促销。库存列在销量列后面，别把 20 和 29 读反。最后几个布尔值只能表示是或否。

## 1. 生成器的阅读顺序

看 [generate.py](../scripts/generate.py#L134) 的 `generate`，再沿着它调用的函数往上读。Python 中 `def` 定义函数，缩进决定哪几行属于循环；文件底部的 `if __name__ == "__main__"` 只在直接运行脚本时解析参数。回测导入其中的函数不会重写 CSV。

- `STORES` 给出 4 家办公、4 家住宅、2 家车站店。最后一列是模拟专用的客流倍数。`Product` 用 dataclass 定义不可变商品资料。商品 3 保质期 2 天，进价 65、售价 128 日元，基础需求 17。`write_masters` 只输出业务字段。
- `Random(seed)` 使同一环境的同种子实验可重现。最外层循环 730 天，内层 10 店 × 30 品，每天 300 行，共 219,000 行。`inventory[(店,商品)]` 给每种组合单独一条库存队列。
- [traffic](../scripts/generate.py#L103) 让办公店周末或假日的客流因子降到 0.45，住宅店升到 1.28。`HOLIDAYS` 是简化月日集合。共用的天气通过季节曲线和噪声生成，六月、九月雨天概率较高。
- `temperature_effect` 取 max(0.28, 1 + 敏感度 × (最高温 − 20))。例如冷绿茶敏感度 0.031，30°C 时为 1.31。雨天雨伞的乘数为 16，其余为 0.91。普通商品有 8% 机会参与当日促销，需求乘 1.42，再抽样并截断到非负整数。
- `planned` 用常年气温、缓冲系数、促销和误差决定备货目标。它和顾客实际需求分别生成，才有机会同时观察到废弃与缺货。雨伞目标固定 18。这里的历史补货方法和第 06 章用于对照的七日均值法不同。

## 2. 看懂 FIFO 队列

[simulate_sale](../scripts/generate.py#L114) 接受批次队列 lots、营业日序号 index、保质期 life、目标开店量 target 与顾客需求 demand。`deque` 可以从左边取出最早的批次。函数会直接改变传入的队列，并返回开店量、销量、废弃量、实际到货量。

```python
carry = sum(qty for _, qty in lots)
received = max(0, target - carry)
if received:
    lots.append((index + life - 1, received))
opening = carry + received
sold = min(demand, opening)
```

假设今天序号为 10，昨日留了 3 个今天到期的饭团，目标开店量 8，保质 2 天。开店补 5 个，队列为 `[(10,3),(11,5)]`。若只卖 2 个，从头部取出第一批，把余下 1 个放回队首，闭店丢掉它，第二批 5 个留到明天。公式中减 1 是因为到货日已经算第 1 天。

若只有 8 个，恰好有 8 人各买 1 个，卖完但无人落空。若有 11 人，销量仍是 8，缺货为真，损失 3 次销售机会。仅凭收银记录很难区分两种情况。

| 文件 | 写入内容 | 谁使用 |
| --- | --- | --- |
| data/master/m_store.csv、m_product.csv | 门店和商品 | 主数据入库、DuckDB、前端名称 |
| data/daily/日期.csv | 一天的 13 列销售事实 | Java 批处理 |
| data/history/t_daily_sales.csv | 日文件合并结果 | 核对与集成测试 |
| data/evaluation/demand.csv | 潜在需求 demand_qty、到货 received_qty | 独立校验、事后回测，禁止作为模型输入 |

## 3. 表与约束

![五张业务表与暂存表](figures/02-schema.svg)

打开 [schema.sql](../db/schema.sql)。`PRIMARY KEY` 指一行的唯一身份，`REFERENCES` 让商品和门店必须已存在，`CHECK` 拒绝不合理的值。以店 1、商品 3 为例，销售主键包含日期，所以明天可以再记录一次。`BEGIN` 到 `COMMIT` 将这些建表操作组成一次事务。

| 表 | 一行代表什么 | 读字段时注意什么 |
| --- | --- | --- |
| m_store | 一家店 | store_name 为显示名，store_type 决定商圈，region 是地区 |
| m_product | 一种 SKU | category 区分类别，shelf_life_days ≥ 1，cost_price 和 selling_price 用十进制定点数，temp_sensitivity 可为负 |
| t_daily_sales | 某日某店某品 | 13 列对应上方 CSV。销售加废弃不能超过开店量，缺货必须售罄，最高温不低于最低温，周末标志与日期一致 |
| t_order_recommendation | 目标日某店某品的一张建议 | 三个数量列分别存规则、AI 预测、AI 补货。解释可空，草稿可有人工数，批准后人工数必填 |
| t_batch_job_log | 一次执行 | job_execution_id 唯一。job_name、target_date、started_at、status、records_processed、duration_ms、error_message 用于定位运行结果 |

销售主键以日期开头，另有 `idx_sales_store_product_date` 支持指定店和商品查历史。`idx_order_review` 只收录草稿，适合按店与日期找待审核项。日志按目标日期、任务和启动时间建索引。暂存表在 [stage.sql](../batch/src/main/resources/stage.sql) 单独创建。Spring 自己的 BATCH_* 运行表也独立存在。

## 4. Docker 做了什么

[docker-compose.yml](../docker-compose.yml) 配置 PostgreSQL 和挂载目录。主机默认访问 127.0.0.1:55432，容器内是 5432。空数据卷首次启动会建表。[seed.sql](../db/seed.sql) 把两份主数据 CSV 导入并按主键更新。[check_sales.sql](../db/check_sales.sql) 用临时表试读合并 CSV，最后回滚。因此能看到 219,000 行检查通过，而正式销售表仍为 0 行。真正发布发生在第 03 章。

**自测** 如果昨天已经剩下 12 件，今天目标开店量只有 8 件，会产生负到货吗？

**答案** 到货被 max 限制为 0，开店库存为 12。商品只有在卖出或到期时才从队列移除。可用 [verify.py](../scripts/verify.py#L24) 看校验器怎样独立检查每日库存。

[返回目录](README.md) · [上一章](README.md) · [下一章](02-spring.md)
