# 客渡跳板潮相标定

芦港短渡运营站靠泊班的纯后端工作流。靠泊时记录潮相分钟和跳板高度。同一个潮周期首尾在原表中相距最远，风浪会留下孤立摆动，轮班人员难以按潮相核对跳板量程。向靠泊交班程序提供周期特征、基准高度、观测残差和过量程复查名单。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18252/healthz
curl --fail http://127.0.0.1:18252/api/workflow
```

直接访问 API 使用端口 19252，通过网关使用 18252，PostgreSQL 映射至 17752。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `ramp-calibration-pier2.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-ramp-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/ramp-cycles` 定位 `ramp-calibration-pier2.csv`，列表只展示每批的最新版本。自有批次通过 `POST /api/ramp-cycles` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/ramp-cycles/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。只能针对最新版本提交；已过期快照返回 409。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 傅里叶谐波编码 指标 `holdout_mae_cm`。门槛为 ≤ 8.5，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18252/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-ramp-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一；重复上传与当前版本相同的内容返回同一版本 ID，不重复建批。

## 观测版本与重算

批次排队后仍可能收到补录或更正。每次导入按内容生成不可变版本：内容不变返回当前版本，内容变化生成下一版本。`GET /api/ramp-cycles/{id}/versions` 列出该批全部历史版本，旧版本始终可按 ID 回读。

运行始终绑定提交时的观测快照，计算与报告不随后续更正改变。新版本入库时，旧版本上仍在排队、运行或待审核的运行挂起为 `superseded`，并按原参数自动在新版本上重算；新数据不会静默拼进旧报告。已审核（无论批准或拒绝）和已失败的结果不再变动。同一更正重试不会重复生成版本、批次或重算记录。

发布清单回读运行绑定的观测快照，返回 `dataset_version` 与 `snapshot` 校验块（版本、SHA-256、行数），并与报告记录交叉核对；校验依据缺失或不一致时拒绝发布，避免历史数据静默丢失。

## 下游接口

批准后可从 `GET /api/runs/{id}/release/feature-vector` 获取可选列特征投影。下游可按 `mode=all|routine|review` 筛选，并以 `limit` 和 `offset` 分页。每次分页都返回发布批次 SHA-256。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `tide_minute` | 0–744 |
| `ramp_height_cm` | 0–400 |

调优字段为 `harmonics`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
