# 行道树树池雨后排水巡线

青萝街道市政绿化站的六人巡护班，分管六条喷灌养护路段的纯后端工作流。上一轮降雨结束后巡护员分两次读树池水位并记录道路桩号。手工表只看十分钟残水，漏掉起始水位与消退速度差异，取全线平均又找不到一只可复测的代表树池，同一路反复往返耗去采样时间。把典型工况的真实代表树池和超出典型距离的池子交给养护组，按可用停靠点数量分配复测并按路段桩号排列。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18297/healthz
curl --fail http://127.0.0.1:18297/api/workflow
```

直接访问 API 使用端口 19297，通过网关使用 18297，PostgreSQL 映射至 17797。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `qingluo-tree-basin-rain-K7.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-street-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/tree-basin-drainage-checks` 定位 `qingluo-tree-basin-rain-K7.csv`。自有批次通过 `POST /api/tree-basin-drainage-checks` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 PAM K-medoids 聚类 指标 `holdout_p90_profile_distance`。门槛为 ≤ 0.50，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18297/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-street-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/drain-inspection-rounds?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

上游为一场降雨结束后导出的树池三次读数和街段桩号。养护班在 08:30 导入 `qingluo-tree-basin-rain-K7.csv` 对应的 JSON 批次。排水评估员审批后，领班按停靠额度取走实际池号及代表池号。种子里有三种主要排水工况、六条合成巡护路段和少量偏离主型的池子。

算法把起始水深、篦面覆盖率及十分钟和三十分钟消退比例按拟合行的中位数和四分位距缩放。PAM 首先贪心选出真实观测作为代表，随后交换候选代表以降低总距离。固定顺序与随机种子划分五分之一留出池，实测留出池到代表池欧氏距离 P90；可比较通知阈值前后的复测行。水位逆序、代表类别数超过不同拟合观测数会生成失败作业。一次拟合最多使用 220 个代表候选，所有观测仍会得到距离和归类。

`capacity` 以可停靠的树池数计。优先选非典型池，每轮每个受影响的路段最多入一只，仍有额度再补代表池。最终停靠表按街段和递增桩号排序，路段内桩号跨度用于估计走查长度。该数值只统计各路段内首末停靠点之间的跨度。巡护班安排跨街段交通与实际复测。

验证时可下调停靠容量到 0，确认表为空且候选全部保留待派发；把观察容量调到 4，确认按街段及桩号递增导出；将随访深度增至高于起始值，确认作业失败。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `street_segment` | 类别字符串 |
| `chainage_m` | 0–8000 |
| `initial_water_mm` | 0–350 |
| `water_10min_mm` | 0–350 |
| `water_30min_mm` | 0–350 |
| `grate_cover_pct` | 0–100 |

调优字段为 `profile_count`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
