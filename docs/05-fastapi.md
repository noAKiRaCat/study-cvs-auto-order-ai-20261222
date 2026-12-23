# FastAPI 与日文解释

FastAPI 是把 Python 函数变成网络接口的框架。Uvicorn 是负责监听端口、接收请求的服务器。HTTP 说清楚要做什么和去哪个路径，JSON 把数据组织成键值对。Java 和浏览器只要遵守同一份约定，就可以使用相同的预测服务。

![Java 请求预测及发布草稿的时序图](figures/05-request.svg)

## 1. 拆开启动命令

```powershell
.\analytics\.venv\Scripts\python.exe -m uvicorn analytics.api:app --host 127.0.0.1 --port 8000
```

第一段选择安装了依赖的 Python。`-m uvicorn` 运行该模块，`analytics.api:app` 表示导入 analytics/api.py 并找名为 app 的对象。127.0.0.1 只监听本机。打开 [api.py](../analytics/api.py) 从最下面的 `app = create_app(Settings.load())` 开始看。

`create_app` 先建 FastAPI 对象，再登记异常处理器和接口。include_router 接入 dashboard.py 的 /manage 路由。最后若发现 console/dist/browser/index.html，才把网站挂到根路径。于是 /health 能访问但首页 404 时，应先查构建结果和启动顺序。

## 2. 跟着一次 POST 请求走

在服务运行时打开 [交互文档](http://127.0.0.1:8000/docs)，找到 POST /predict，选择 Try it out，填下方内容再执行。只预测一件商品不会产生订单。

```json
{
  "as_of_date": "2026-12-31",
  "store_id": 1,
  "product_id": 3,
  "promo_product_ids": [],
  "explain": true,
  "language": "ja"
}
```

- [PredictRequest](../analytics/api.py#L34) 继承 FeatureRequest。Pydantic 将日期字符串转成 date，校验店号、品号为正整数，语言只接受 ja 或 zh。extra="forbid" 会拒绝拼错的多余字段。省略店品范围就是整批预测。
- `@service.post("/predict", response_model=ForecastBatch)` 将路径与 forecast 函数绑定，同时声明返回结构。预测批次外层带截止日、目标日、训练截止日和 items 数组。
- `async def` 声明可等待的异步函数。`await run_in_threadpool(predict, ...)` 把同步计算交给线程池，等待时事件循环还能处理其他请求。它复用已训练文件，每次请求不重新训练。
- [model.predict](../analytics/model.py) 调 `next_day` 取截至 T 的数据，计算预测与异常标记。`explain=true` 才调用解释层。返回字典经过响应模型检查后变成 JSON。

以下是默认样例截取的字段，省略了其他键。读预测要同时核对三个日期。

```json
{
  "as_of_date": "2026-12-31",
  "target_date": "2027-01-01",
  "trained_through": "2026-12-31",
  "items": [{
    "store_id": 1, "product_id": 3, "shelf_life_days": 2,
    "closing_stock": 9, "avg_7": 19.143,
    "ai_predicted_sales": 8.889, "anomaly": true,
    "reason_source": "template"
  }]
}
```

## 3. 一个接口对应哪段代码

| 方法和路径 | 参数 | 结果及用途 |
| --- | --- | --- |
| GET /health | 无 | 分区数、来源、模型日期和 Ollama 开关；进程健康不等于已有模型 |
| GET /model | 可选 as_of_date | 最近符合截止日的模型元信息和验证指标 |
| POST /features | as_of_date、可选店品及促销清单 | 调 next_day，返回特征行，排查某个均值很有用 |
| POST /train | 可传空对象，或 as_of_date 和 validation_days | 会训练并替换同日文件，非只读 |
| POST /predict | 特征参数再加 explain、language | 预测销量和可选解释，Java 与网页共用 |

GET 通常在 URL 的问号后带参数，POST 在请求体发送 JSON。POST 仅是 HTTP 方法，是否修改业务表要看函数。这里真正写发注单的是 Java 的 publishOrders，人工变更则是 POST /manage/orders。

## 4. 为什么关掉 Ollama 仍有日文

[explain.py](../analytics/explain.py#L15) 只负责文字。异常要求 |预测 − 近 7 日均值| ≥ max(3, 0.3 × 均值)。本例差约 10.254，阈值约 5.743，所以触发。若历史均值为 0，变化比例为空，绝对差仍可触发异常。

`template` 先生成确定性文案，依次考虑促销、假日、周末、平日。默认样例为：

> 明日は祝日。販売予測は8.9個、直近7日平均は19.1個です。廃棄を抑えるため、在庫を確認してください。

只有显式开启 CVS_OLLAMA=1 才会将绝对差最大的最多 3 条异常并发交给本机 11434 端口改写。每次默认限时 3 秒。`generate` 会检查文本长度、数字及语言字符。离线、超时、模型缺失、数字被改等情形保留模板。日语时另填 llm_reason_jp，中文读 reason。reason_source 为 none、template 或 ollama。文案提到假日只说明已知日历背景，不能据此断言因果。

## 5. Java 端如何区分故障

[ForecastClient.fetch](../batch/src/main/java/local/cvs/batch/ForecastClient.java#L60) 在一次 POST 中提交全店品，language=ja，explain=true。Jackson 将 ai_predicted_sales 映射到 aiPredictedSales，`@JsonProperty("avg_7")` 显式处理特殊名称。响应可多出展示字段，但关键字段缺失、类型错误或非法日期会失败。Map 的 Key 是店号和商品号，重复键会被拒绝。

| 结果 | Java 行为 |
| --- | --- |
| HTTP 200 | 读完响应后再解析 JSON，核实日期、模型上限、促销、库存、预测精度和重复项 |
| 网络异常、408、429、5xx | 最多共 3 次尝试，等待 250ms、500ms，连接限时 2 秒，完整响应默认每次 10 秒 |
| 409、422、其他不可重试状态 | 报错停止。先检查模型、请求值或销售历史 |
| 200 但 JSON 坏掉或校验失败 | 解析在重试块外，直接失败，保护旧草稿 |

**自测** FastAPI 返回 503 和 Ollama 连接失败，哪个会阻止写单？

**答案** 前者重试耗尽时停止发注。后者有模板兜底，数值预测可正常发布。两个服务在系统里的职责不同。

[返回目录](README.md) · [上一章](04-features.md) · [下一章](06-orders.md)
