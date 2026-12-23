# 从预测销量到建议发注

预测回答明天可能卖多少，发注回答还需要补多少。门店可以卖掉今天剩下的货，也可能因波动需要多备几件。两个问题之间的业务规则集中在很短的 [OrderPolicy.quantity](../batch/src/main/java/local/cvs/batch/OrderPolicy.java#L10)，适合作为第一段真正读懂的 Java 代码。

## 1. 先用纸笔算出 13 和 1

今天卖掉 20 件、开店 29 件、废弃 0 件。保质期 2 天，扣过到期废弃后可结转 9 件。七天销量为 25、8、7、22、24、28、20。两种策略都用总体标准差 σ ≈ 7.71693。Rule 用七天日均销量，AI 用模型预测销量。将两者分别代入同一个计算器。

```text
安全库存 = min(0.5 × σ, 预计销量 × 保质期上限比例)
可结转 = 保质期为 1 天时取 0，否则取闭店库存
建议量 = 向上取整(max(0, 预计销量 + 安全库存 − 可结转))
```

| 步骤 | Rule | AI |
| --- | --- | --- |
| 预计销量 | 134 / 7 ≈ 19.142857 | 8.889 |
| 波动缓冲 0.5 × σ | 3.858465 | 3.858465 |
| 两天商品的上限 10% | 1.914286 | 0.8889 |
| 取较小值，再加到预计销量 | 21.057143 | 9.7779 |
| 减去 9 个结余 | 12.057143 | 0.7779 |
| 向上取整 | 13 | 1 |

**关键一步**是 AI 预测 8.889 件时，9 件结余已经覆盖期望销量，却未覆盖加上缓冲后的 9.7779 件。因此还要 1 件。两种建议差了 12 件，并不能直接叫作节省了 12 件成本，还要看明天的需求与到期情况。

## 2. 动手试算

在离线网页本章下方修改输入，计算只发生在本页。Markdown 读者也可以按上面的公式复算。先把闭店库存改成 10，AI 建议变为 0。再把保质期改为 1 天，结余不再抵扣，AI 需要 ceil(8.889 × 1.05) = 10 件。

## 3. 对照 Java 的每一步

```java
int capPercent = switch (shelfLifeDays) {
    case 1 -> 5;
    case 2 -> 10;
    default -> 20;
};
BigDecimal cap = demand.multiply(BigDecimal.valueOf(capPercent, 2));
BigDecimal safety = stddev.multiply(BigDecimal.valueOf(5, 1)).min(cap);
int carry = shelfLifeDays == 1 ? 0 : closingStock;
```

- switch 表达式直接返回百分数。1 天取 5%，2 天取 10%，其余取 20%。短保商品隔天难卖，所以限制缓冲。它们是 PoC 参数，尚未证明最优。
- BigDecimal 是十进制数，`valueOf(10, 2)` 表示 0.10，`valueOf(5, 1)` 表示 0.5。`multiply` 返回新的值，`min` 取较小者。问号表达式表示条件成立取前值，否则取后值。
- 最后先加缓冲再减可结转，负数截到 0。`setScale(9, HALF_UP)` 清除除法尾差，再 `setScale(0, CEILING)` 向上取整，intValueExact 转为精确整数。若 80 ÷ 7 再乘 1.05 得到 12.00000000000000003，直接向上取整会多订 1 件。

## 4. 两个步骤怎么交接

[OrderJobConfig](../batch/src/main/java/local/cvs/batch/OrderJobConfig.java#L18) 为 fetchForecast 设置 PROPAGATION_NOT_SUPPORTED，让等待 HTTP 的过程不占用写入事务。自定义 rollbackOn 让检查型异常也向外传播，避免框架在客户端重试之外反复执行。当天的会话锁此时仍在。`@JobScope` 的 [OrderRun](../batch/src/main/java/local/cvs/batch/OrderRun.java) 用 forecasts 字段暂存响应。进程退出后重跑会重新请求。

`publishOrders` 在事务中调用 publish。先读 FACTS 查询。WITH recent 只读 T−6 到 T，按店品汇总天数、均值、stddev_pop；FILTER 只选 T 的结余。m_store CROSS JOIN m_product 再 LEFT JOIN 汇总结果，哪怕某店某品完全没有历史也能被发现。

Java 检查响应数、每个键和足够的 7 天历史。库里的结余、保质期必须与预测端相同；均值允许 0.0005 的差，因为 Python 返回三位小数。Rule 使用数据库算出的均值。任一组合不合格则不发布整天，其余情况将所有参数交给 jdbc.batchUpdate，写入时任一行失败则整体回滚。

## 5. 看懂幂等 UPSERT

[OrderRun.UPSERT](../batch/src/main/java/local/cvs/batch/OrderRun.java#L36) 的 ON CONFLICT 以 order_date、store_id、product_id 为准。old 是库里的原值，excluded 是本次准备写的值。IS DISTINCT FROM 能正确区分 NULL 与字符串。参与比较的是规则量、预测值、AI 建议量、日文解释。

| 当前行 | 相同日期再运行 | 计入 records_processed |
| --- | --- | --- |
| 不存在 | 新建 DRAFT，人工量空 | 1 |
| DRAFT 且四项均相同 | 无需更新 | 0 |
| DRAFT 且任一变化 | 更新四项，保留已填的人工量 | 1 |
| APPROVED | 整行保留，包括原建议 | 0 |

默认回放的第一次为 300 条，第二次同输入同输出为 0。开启语言模型后，即便数值相同，文字改变也可能计入草稿更新。可用 [verify_orders.py](../scripts/verify_orders.py#L23) 按原始 CSV、保质期与导出的预测值独立复算两列建议量。它不验证模型预测得准不准。

**自测** 若要把 2 天商品的比例改成 8%，除了 OrderPolicy 还要查什么？

**答案** 同步 [backtest.order_qty](../analytics/backtest.py#L18) 和 [verify_orders.verify](../scripts/verify_orders.py)，补 [OrderPolicyTest](../batch/src/test/java/local/cvs/batch/OrderPolicyTest.java) 与 [test_console.py](../analytics/tests/test_console.py#L67) 的边界案例，重新打包、回测并核对草稿。这里的网页教学试算与说明也要更新。已批准订单继续保留。

[返回目录](README.md) · [上一章](05-fastapi.md) · [下一章](07-console.md)
