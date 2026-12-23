# 一份梅子饭团的发注旅程

在 2026 年 12 月 31 日闭店时，丸の内中央店还剩 9 个梅子饭团。明天是元旦。系统预计能卖 8.889 个，最后却建议再订 1 个。为什么库存看起来够了，还要补货？为什么另一种方法要订 13 个？

这份手册沿用项目默认种子与现有回放。只记住三个编号就能跟完全程。门店 `store_id=1`，商品 `product_id=3`，目标销售日 `order_date=2027-01-01`。文中“发注”指向供应商订货，本项目只走到内部审批。

> 双击本目录的 [index.html](index.html) 离线阅读。可以搜关键词、查看带行号的源码快照、放大流程图、试算发注量。无需启动 Docker 或网站。Markdown 版可直接用编辑器阅读，源码链接指向项目文件。

![项目全流程](figures/01-system.svg)

## 先弄清谁在什么时候运行

| 角色 | 启动方式 | 工作结束后 |
| --- | --- | --- |
| Python 生成脚本 | python scripts/generate.py | 写出模拟文件后退出，平时无需重跑 |
| Java 批处理 | java -jar，选择 sales 或 orders | 按参数处理一天或多天，结束后退出 |
| DuckDB | Java 或 Python 在进程内调用 | 读写文件，无需另开服务 |
| 模型训练与历史回测 | python -m analytics.train 或 analytics.backtest | 分别保存模型、特征和评估文件后退出 |
| FastAPI | Uvicorn 启动 analytics.api:app | 持续监听 8000，响应 Java 和浏览器 |
| Angular + ECharts | 打开网页，代码在浏览器运行 | 用户操作触发读取或审批请求 |
| PostgreSQL | Docker 常驻或测试时临时启动 | 正式模式保存业务记录，回放测试导出后关库 |

**日常顺序**是闭店、导入当天销售、读取已训练模型预测次日、生成草稿、人工审核。首次需要准备历史和训练模型。项目没有配置每天定时执行的调度器，也没有将网页批准接到真实供应商。图里的箭头表示数据依赖，单独启动网页不会自动跑完所有步骤。

## 选一条适合自己的阅读路线

| 章节 | 读完能回答的问题 |
| --- | --- |
| [01 · 模拟数据与五张表](01-data.md) | 卖完为什么不一定缺货？保质期如何进入代码？ |
| [02 · 第一次读 Spring Batch](02-spring.md) | Java 从哪里启动？谁在调用那些没有 main 的方法？ |
| [03 · 销售 ETL 与失败恢复](03-etl.md) | 一天分三次写，最后一行错了怎么办？ |
| [04 · DuckDB 与 LightGBM](04-features.md) | 为何 lag_7 偏移 6 行？怎样避免偷看明天？ |
| [05 · FastAPI 与日文解释](05-fastapi.md) | 一段 JSON 如何走进 Python 又回到 Java？ |
| [06 · 从预测到发注](06-orders.md) | 为什么分别订 13 和 1 个？重复执行安全吗？ |
| [07 · Angular、ECharts 与审批](07-console.md) | 点击批准改了哪一行？两个人同时审批会怎样？ |
| [08 · 历史回测与 ROI](08-evaluation.md) | 如何验证补货策略？哪些结论不能写进研究计划？ |
| [09 · 动手实验与排错](09-lab.md) | 先只读验证，再独立复现整条链路 |
| [10 · 源码地图与术语](10-code-map.md) | 想改一个规则，该打开哪个文件、跑哪个测试？ |

第一次接触这些技术，可以先读 01、06，再回到 02～05 了解实现。想先看到运行结果，到 09 做前两个只读实验。每章末尾都有一道可以用代码验证的问题。

## 一张表区分四个容易混淆的量

| 名称 | 本例 | 来自哪里 |
| --- | --- | --- |
| 今日销量 sales_qty | 20 | 实际卖出去的数量，受库存限制 |
| 明日预计销量 ai_predicted_sales | 8.889 | LightGBM 对销量期望的估计，允许小数 |
| 明日建议补货 ai_recommended_qty | 1 | Java 加安全库存再扣结余，向上取整 |
| 人工最终量 human_final_qty | 初始为空 | 审核人保存或批准后才写入，0 表示决定不订 |

**日期要跟着调用方读。** T 是 12 月 31 日，T+1 是 1 月 1 日。sales 的 target-date 填 T，orders 的 target-date 填 T+1，发给 Python 的 as_of_date 又回到 T。回放使用模拟营业日，无需调整电脑时钟。

## 图集

[全局流程](figures/01-system.svg) · [数据表关系](figures/02-schema.svg) · [销售 ETL](figures/03-sales.svg) · [训练和预测](figures/04-model.svg) · [跨服务时序](figures/05-request.svg) · [人工审批](figures/06-review.svg) · [两条策略回测](figures/07-replay.svg)

## 更新离线版

网页内的源码是生成文档时的快照。改动程序或 Markdown 后，在项目根目录执行 `python docs/build.py` 可重新生成 index.html。脚本只用 Python 标准库，读取章节、SVG、模板和文中链接的源文件，不读取 .env 或业务数据库。若代码行号或业务规则已变化，请同步更新相应章节和例子。维护网页样式与试算逻辑时编辑 reader.html.in，直接修改 index.html 会在下次生成时被覆盖。
