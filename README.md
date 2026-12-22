# CVS 便利店智能发注实验室

Step 1 提供 PostgreSQL 表结构、两年模拟数据和可重复运行的校验。Step 2 的 [Spring Batch ETL 运行指南](batch/README.md) 包含 Java 21 构建、免 Docker 回放、持久化入库、Parquet 归档与故障恢复。Step 3 的 [预测服务指南](analytics/README.md) 说明如何从这些 Parquet 训练、评估模型并调用 T+1 预测接口。

Step 4 的 [智能发注运行指南](batch/ORDERS.md) 覆盖 Spring Batch 调用预测服务、两种发注量计算、草稿幂等写入及联调验证。

Step 5 的 [MiseFlow 管理台指南](console/README.md) 包含 Angular + ECharts 管理台、单品预测曲线、人工审批、Batch 监控和策略回放。若已在本机完成构建，在根目录用下面的命令同时启动管理台和 API，然后打开 [MiseFlow](http://127.0.0.1:8000/)。

```powershell
.\analytics\.venv\Scripts\python.exe -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

## 在 Windows PowerShell 中运行

进入项目根目录。需要 Python 3.10 或更高版本，生成器和校验器都只用标准库。默认输出约 31 MiB，已有同名 CSV 会被覆盖。

```powershell
python scripts/generate.py
python scripts/verify.py
```

已有数据时可直接运行第二条。默认随机种子为 `20250101`。如需做不同种子的对照实验，可另存一份，保留原始输入。

```powershell
python scripts/generate.py --seed 42 --output data/trial42
python scripts/verify.py --data data/trial42
```

### 初始化数据库

启动 Docker Desktop 的 Linux 容器引擎，确保 Docker 可读项目目录。以下命令以默认的 `data/` 为准。首次启动前可修改 `.env` 中的开发密码或端口。示例密码仅供本机练习。

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
docker compose config --quiet
docker compose up -d --wait postgres
docker compose ps
docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/seed.sql
docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/check_sales.sql
```

- 默认连接为 `127.0.0.1:55432`，库名和用户名均为 `cvs`。容器内端口为 `5432`。
- PostgreSQL 首次初始化空卷时执行 `db/schema.sql`。已有卷缺表时可运行 `docker compose exec -T postgres psql -U cvs -d cvs -v ON_ERROR_STOP=1 -f /sql/schema.sql`。此脚本不会改写已有表结构。修改 `.env` 的初始密码也不会更新已有数据库密码。
- `seed.sql` 在事务内导入门店和商品。重复执行按主键更新，保留其他记录。
- `check_sales.sql` 在临时表中检查 CSV 列名、数据类型、主键、业务约束、主数据关联和总行数，末尾的 `ROLLBACK` 是预期行为。Step 2 由 Spring Batch 正式写入销售事实。
- 可用 `docker compose logs postgres` 诊断启动问题。用 `docker compose down` 停止并保留数据卷。

检查五张表和初始数据量。

```powershell
docker compose exec -T postgres psql -U cvs -d cvs -c "\dt"
docker compose exec -T postgres psql -U cvs -d cvs -c "SELECT (SELECT count(*) FROM m_store) AS stores, (SELECT count(*) FROM m_product) AS products, (SELECT count(*) FROM t_daily_sales) AS sales;"
```

在新的数据库上，预期得到 10 家店、30 个 SKU、0 条正式销售事实。默认种子的临时表校验结果应为 730 天、219,000 行、44,365 行缺货、52,957 行有废弃。

## 目录与后续边界

```text
webAI/
├── docker-compose.yml
├── .env.example
├── db/
│   ├── schema.sql                  五张核心表与索引
│   ├── seed.sql                    门店和商品导入
│   └── check_sales.sql             PostgreSQL 导入测试
├── scripts/
│   ├── generate.py                 生成模拟数据
│   ├── verify.py                   逐日检查库存与整体业务规律
│   └── verify_orders.py            复算单日 Rule 和 AI 建议量
├── data/                           本地生成，已加入 .gitignore
│   ├── master/                     m_store.csv、m_product.csv
│   ├── daily/YYYY-MM-DD.csv        每天 300 行，Step 2 唯一销售输入
│   ├── history/t_daily_sales.csv   219,000 行合并文件，供核对使用
│   ├── evaluation/demand.csv       独立的需求与到货真值，仅用于模拟评估
│   ├── rejects/                    数据校验失败的行与原因
│   ├── analytics/                  按数据源保存特征快照和 LightGBM 模型
│   ├── console/                    回放模式的审核副本
│   └── lake/sales/                 按日期归档的 Parquet
├── batch/                          Java 21 / Maven Wrapper / Spring Batch
├── analytics/                      DuckDB / FastAPI / LightGBM / 可选 Ollama
└── console/                        Angular / ECharts 管理台
```

销售数据采用 UTF-8 无 BOM、逗号分隔、首行字段名、ISO 日期与小写 `true/false`。日文件和合并文件内容相同，ETL 只读取日文件。Step 2 使用嵌入式 DuckDB 写入本地 Parquet，后续分析服务可直接读取。

## 模拟与评估口径

- 固定范围为 2025-01-01 至 2026-12-31，营业日按日本当地日期计算。门店、天气、成本和价格均为合成值。节假日采用简化的固定日期集合，未完整覆盖日本法定假日及调休。
- 4 家办公区、4 家住宅区、2 家车站店。三明治归入 `DAILY`。价格单位为日元，温度为摄氏度。`temp_sensitivity` 表示最高气温相对 20°C 每升高 1°C 对需求基数的线性影响，温度乘数下限为 0.28。
- 需求由商圈、星期、节假日、季节温度、降雨、促销和随机噪声共同决定。历史补货参考常年气温、客流和已知促销，存在备货误差。雨伞库存目标为 18 把。历史补货用于构造训练样本，后续比较两种策略时需在同一需求序列上分别回放。
- 开店库存 = 昨日结余 + 今日到货。每日开店前补一次货，日内先进先出，日末仅废弃当日到期的余量。保质期包含到货日，1 天商品不跨日。雨伞用 3650 天近似长期保存。
- 实际销量 = min(开店库存, 真实需求)。只有真实需求超过开店库存时才标为缺货。恰好卖完且无人再购买时不计损失。翌日结余 = 开店库存 − 销量 − 废弃量。
- 缺货行占比 = 缺货的门店商品日数 / 总门店商品日数。未满足需求件数 = 真实需求 − 实际销量。后续可分别按进价和单位毛利估算废弃成本、缺货机会损失。比较 ROI 前还需约定增量投入和评估窗口。
- `evaluation/demand.csv` 通过日期、门店和商品关联，包含 `demand_qty` 和 `received_qty`。校验器按件重建到期日并核对每日结余。此目录不挂载进 PostgreSQL，后续训练和预测也应排除。T+1 实测天气仅用于事后分析，发注时只能使用当时可得的预报或估计。
- `order_date` 约定为目标销售日 T+1。批准时 `human_final_qty` 必填，可为 0。重跑仅更新发生变化的草稿，保留人工审批。每次 Batch 执行使用独立的 `job_execution_id`，业务记录按日期、门店、商品联合主键去重。

### 默认种子验证结果

共售出 3,616,288 件，废弃 238,107 件，未满足需求 151,029 件。缺货行占 20.26%。这些数值仅描述模拟历史，尚不能说明 AI 发注的效果。

| 分组 | 单店单品日均销量（件） |
| --- | ---: |
| 办公区工作日 / 周末，排除节假日 | 20.71 / 6.99 |
| 住宅区工作日 / 周末，排除节假日 | 12.59 / 17.59 |
| 冷饮，高温 / 低温 | 31.55 / 13.14 |
| 热饮，高温 / 低温 | 9.34 / 21.07 |
| 热食，高温 / 低温 | 13.01 / 21.54 |
| 雨伞，雨天 / 非雨天 | 13.71 / 0.96 |
| 除雨伞外，促销 / 非促销 | 21.88 / 16.51 |

高温指当日最高气温 ≥ 28°C，低温指最高气温 ≤ 12°C。分组均值用于核验生成规律，不能直接解释为因果效应。
