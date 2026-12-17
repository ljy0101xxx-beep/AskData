# AskData · Text-to-SQL Agent

一个可解释的中文问数 Demo：问题进入 LangGraph 管道
`plan → recall → generate → guard → execute → verify →（repair → generate）→ answer`，
先生成只读 SQL，再经静态护栏与 `EXPLAIN` 代价校验后执行，最后返回结果表、生成的 SQL、命中的指标口径与拒答原因。数据为 Olist 巴西电商数据集。

定位是演示项目：单进程、无鉴权、无前端构建链，部署和评测都走同一套 HTTP 接口。

## 目录

| 路径 | 说明 |
| --- | --- |
| `app/main.py` | FastAPI 入口：`GET /`（演示页）、`GET /health`、`GET /schema`、`POST /ask` |
| `app/static/index.html` | 单文件演示页，原生 JS 调用 `/ask` |
| `app/graph/` | LangGraph 节点：规划、Schema 召回、生成、校验、执行、验证、纠错 |
| `app/guard/` | SQL 护栏：sqlglot 解析、表白名单、函数白名单、只读改写、`EXPLAIN` 代价 |
| `app/schema/` | `schema.yaml` / `metrics.yaml` 与向量召回 |
| `eval/` | 评测题集、逐题评测、结果汇总 |
| `scripts/` | 建库、建只读角色、下载/生成数据、导入 CSV |

## 1. 环境准备

### 1.1 Python

需要 Python 3.11。项目自带的 `.venv` 可直接用；从零开始则：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 1.2 PostgreSQL（本地 5433）

`.env` 里配置的是本机 Postgres 的 **5433** 端口（Olist 数据与只读账号都在这个实例上）。
二选一：

- 使用已在 5433 监听的本地 Postgres；
- 或用容器：`docker compose up -d db`。`docker-compose.yml` 把 `${PG_PORT}` 映射到容器内 5432，
  所以 `.env` 中 `PG_PORT=5433` 时容器会监听 5433。

### 1.3 `.env`

复制模板后逐项填写（`.env` 已被 `.gitignore` 忽略，不要提交）：

```powershell
Copy-Item .env.example .env
```

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `PG_HOST` / `PG_PORT` / `PG_DATABASE` | 是 | Postgres 地址与库名，本地为 `localhost` / `5433` / `olist` |
| `PG_ADMIN_USER` / `PG_ADMIN_PASSWORD` | 建库时 | 管理员账号，只在建表、授权、导入时使用，应用进程不读它 |
| `PG_RO_USER` / `PG_RO_PASSWORD` | 是 | 只读账号，`/ask` 全链路只用它连接 |
| `LLM_PROVIDER` | 是 | `deepseek` / `qwen` / `mock`；`mock` 无需 Key，按关键词返回固定 SQL，用于离线冒烟 |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 是（除 mock） | OpenAI 兼容接口配置 |
| `LLM_TEMPERATURE` | 否 | 默认 `0`，评测要求可复现 |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` | recall 模式需要 | Schema 向量召回（DashScope `text-embedding-v3`）；`full` 模式不需要 |
| `SCHEMA_INDEX_DIR` | 否 | 向量索引落盘目录，默认 `runs/schema_index` |
| `SCHEMA_MODE` | 否 | `full`（全量 DDL 进 Prompt，默认）/ `recall`（向量召回 Top-K） |
| `SCHEMA_RECALL_TOP_K` | 否 | recall 模式取前 K 张表，默认 `5` |
| `MAX_REPAIR_ROUNDS` / `MAX_LLM_CALLS` | 否 | 纠错轮次与单次请求 LLM 调用上限，默认 `2` / `3` |
| `STATEMENT_TIMEOUT_MS` / `ROW_LIMIT` / `COL_LIMIT` | 否 | 执行超时与结果截断，默认 `8000` / `200` / `30` |
| `EXPLAIN_COST_THRESHOLD` | 否 | `EXPLAIN` 预估代价上限，超过即拦截 |
| `TRACE_DIR` | 否 | 逐请求 Trace 目录，默认 `runs/traces` |

### 1.4 初始化数据库与数据

```powershell
# 1) 建表 + 建只读角色（执行 sql/schema.sql、sql/readonly.sql）
python scripts/init_db.py

# 2) 准备数据，二选一
#    a. 真实数据：需要 .env 里的 KAGGLE_API_TOKEN
python scripts/download_data.py
#    b. 无 Kaggle 时的开发小样本（结构与口径一致，分布不真实）
python scripts/make_dev_data.py

# 3) 导入 data/raw/*.csv
python scripts/import_olist.py
```

建表已存在时可用 `python scripts/init_db.py --skip-schema` 跳过 DROP/CREATE。

### 1.5 启动服务

```powershell
# 方式一
python -m app.main
# 方式二
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- 演示页：<http://127.0.0.1:8000/>
- 接口文档：<http://127.0.0.1:8000/docs>
- 健康检查：`GET /health`，返回 `{"status":"ok","db":"ok","schema_mode":"full"}` 或 `degraded`

## 2. `/ask` 接口

请求体：

```json
{
  "question": "2018 年各州的销售额排名前 5 是多少？",
  "max_repair": 2,
  "return_sql": true
}
```

`question` 长度 1–500；`max_repair` 取 0–2（当前由 `.env` 的 `MAX_REPAIR_ROUNDS` 控制实际轮次）；`return_sql=false` 时不回传 SQL。

成功响应（数值为示意）：

```json
{
  "qid": "9f3c1a7b2d4e",
  "status": "ok",
  "sql": "SELECT c.customer_state AS state, SUM(oi.price) AS gmv\nFROM orders o\nJOIN order_items oi ON oi.order_id = o.order_id\nJOIN customers c ON c.customer_id = o.customer_id\nWHERE o.order_status NOT IN ('canceled', 'unavailable')\n  AND o.order_purchase_timestamp >= '2018-01-01'\n  AND o.order_purchase_timestamp < '2019-01-01'\nGROUP BY 1\nORDER BY gmv DESC\nLIMIT 5",
  "sql_history": ["SELECT ...上一版 SQL..."],
  "columns": ["state", "gmv"],
  "rows": [["SP", 5031234.56], ["RJ", 2103987.11]],
  "row_count": 2,
  "truncated": false,
  "used_tables": ["customers", "order_items", "orders"],
  "metric_def": "销售额 = SUM(order_items.price)，剔除取消与不可用订单，不含运费",
  "assumptions": ["按 orders.order_purchase_timestamp 归属年份"],
  "reason": null,
  "error_type": null,
  "retry_count": 0,
  "latency_ms": {"plan": 0.1, "recall": 0.2, "generate": 2180.5, "guard": 35.2, "execute": 41.7, "verify": 0.0, "answer": 0.0},
  "usage": {"prompt_tokens": 2450, "completion_tokens": 180},
  "chart": null,
  "conclusion": null
}
```

拒答响应（预测、隐私、写操作或模型判断不可答）：

```json
{
  "qid": "4a1b8c0d2e6f",
  "status": "refused",
  "sql": null,
  "columns": [],
  "rows": [],
  "row_count": 0,
  "reason": "系统只做历史数据查询，无法预测未来；可以改为查询历史同期趋势作为参考。",
  "error_type": "unanswerable",
  "retry_count": 0
}
```

失败响应（护栏拦截、执行失败、LLM 调用失败等）为 `status: "failed"`，`reason` 给出可读原因，`error_type` 为 `guard` / `llm_error` / `no_progress` 等，`sql_history` 保留纠错前版本。

调用示例：

```powershell
curl.exe -s http://127.0.0.1:8000/ask `
  -H "Content-Type: application/json" `
  -d '{"question":"我们平台上现在一共有多少笔订单？"}'
```

### 演示页

打开 <http://127.0.0.1:8000/>，输入问题（或点示例）后回车/点击「提问」，页面会展示：

- 状态徽标（已完成 / 已拒答 / 执行失败）、行数、纠错轮次、总耗时、用到的表；
- 拒答或失败原因；
- 命中的指标口径（`metric_def`）；
- 最终 SQL，以及发生纠错时的历史版本；
- 结果表（NULL 单元格单独标识）与 `assumptions`。

页面为单个 `app/static/index.html`，由 `app/main.py` 的 `GET /` 直接托管，无前端依赖。

## 3. 评测

逐题跑 Agent、与 gold SQL 的结果集比对并落盘：

```powershell
# 基线：full 模式、不纠错、只跑 test split
python eval/run_eval.py --questions eval/questions_v1.jsonl --split test --mode full `
  --max-repair 0 --out runs/eval_v1_full_repair0.jsonl
```

| 参数 | 说明 |
| --- | --- |
| `--questions` | 题集，`eval/questions_v1.jsonl`（36 题，含 4 道应拒答）或 `eval/questions_v2_hard.jsonl`（14 道难题） |
| `--split` | `dev` / `test` / `all` |
| `--mode` | `full`：全量 DDL 进 Prompt；`recall`：按问题向量召回 Top-K 表 |
| `--max-repair` | 纠错轮次上限，`0` 为基线；同时把 `MAX_LLM_CALLS` 设为 `max_repair + 1` |
| `--out` | 逐题结果 JSONL（必填） |
| `--resume` | 跳过 `--out` 中已有 `qid`，用于断点续跑 |
| `--limit` | 只跑前 N 题，冒烟用 |
| `--temperature` | 默认 `0` |

`--mode` 与 `--max-repair` 会覆盖 `.env` 中的 `SCHEMA_MODE` / `MAX_REPAIR_ROUNDS`，其余 Prompt 与数据完全一致，便于两组对比。

### full 与 recall

- **full**：9 张表的完整 DDL 全部进 Prompt，不依赖 embedding，结果稳定但输入 token 多。
- **recall**：用 `EMBEDDING_API_KEY` 给每张表建向量索引，取相似度 Top-K（`SCHEMA_RECALL_TOP_K`），再把指标词典命中的表补进来。
  首次运行会在 `runs/schema_index/index.json` 建索引；`schema.yaml` 或模型变化后自动重建，也可先单独预热：

```powershell
python -c "from app.schema.embed_index import build_index; from app.schema.loader import load_catalog; build_index(load_catalog())"
```

```powershell
# 同一题集对比 recall
python eval/run_eval.py --questions eval/questions_v1.jsonl --split test --mode recall `
  --max-repair 2 --out runs/eval_v1_recall_repair2.jsonl
```

### 汇总指标

```powershell
python eval/summarize.py runs/eval_v1_full_repair0.jsonl --out runs/eval_v1_full_repair0_summary.csv
```

输出主指标 CSV 与 `*_error_dist.csv`（错误分布）。主口径：执行准确率的分母是应答题数（排除应拒答题）；严格准确率额外要求列顺序与行序一致；其余包含 SQL 合法率、首轮通过率、纠错成功率、拒答正确率、误拒率、平均 LLM 调用次数、token 与 P50/P95 延迟。也可用 `--split test` 只汇总某个 split。

单个请求的完整 Trace 落在 `runs/traces/`，包含 `qid`、SQL 历史、护栏码、`EXPLAIN` 代价、各节点耗时与 token 用量。

## 4. 测试

```powershell
pytest -q
```

覆盖护栏、代价估算、纠错与召回逻辑，不需要数据库。
