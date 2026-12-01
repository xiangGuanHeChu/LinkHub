# LinkHub · 多系统接口集成与数据同步平台

把异构外部系统（ERP / CRM / 第三方服务）统一收口成一套标准内部 API 与定时同步通道。
**新增一个外部系统只填一份配置，不改代码。**

技术栈：FastAPI（async）· MySQL 8 · Redis 7 · APScheduler 级自研调度 · Vue3 + Vite + Pinia + Element Plus + TypeScript + UnoCSS（基于 soybean-admin-element-plus 模板）

---

## 一、它解决什么问题

企业内部常见局面：ERP 一套接口、CRM 一套接口，鉴权方式不同、分页方式不同、字段命名不同，
每个业务系统对接一次就要写一遍胶水代码，还要各自处理超时、重试、去重、对账。

LinkHub 把这些共性抽成平台能力：

| 能力 | 做法 |
| --- | --- |
| 接入新系统 | 数据源 + 接口定义两条配置：鉴权方式、字段映射、分页策略、重试策略 |
| 数据拉取 | 全量 / 增量；增量按 `update_time` 水位 + 主键游标分页（keyset） |
| 中断恢复 | 运行态（水位、游标、计数）持久化到 `sync_run`，进程重启后按水位+游标续跑 |
| 重复数据 | Redis 内容指纹前置去重 + MySQL 唯一索引兜底 + 内容哈希比对，三道防线 |
| 坏数据 | 单条失败落 `sync_fail_record` 死信表，不阻塞整批；支持一键重放（按主键回源重取） |
| 上游抖动 | Redis Lua 令牌桶限流（默认 10 QPS）+ 3s 超时快速失败 + 降级读 Redis 页缓存 |
| 可观测 | 全链路 `request_id` 贯穿日志与库表；成功率、P95 耗时、对账差异看板 |

---

## 二、五分钟跑起来

### 依赖
- MySQL 8（默认 `root` 空密码，可在 `backend/.env` 覆盖）
- Redis 7
- Python 3.11+、Node 20+、pnpm

```bash
# 1. 一键启动（自动建库、灌配置、起三个服务）
./start.sh

# 2. 打开管理台
open http://localhost:9527        # admin / admin123
```

手动启动：

```bash
# 后端
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/seed.py                 # 建表 + 灌演示配置
.venv/bin/uvicorn app.main:app --port 8000       # API 文档 /docs

# Mock 上游（模拟 ERP/CRM，带故障注入）
cd mock_erp && ../backend/.venv/bin/uvicorn app:app --port 8100

# 前端
cd frontend && pnpm install && pnpm dev          # http://localhost:9527
```

Docker 方式：`docker compose up -d`（MySQL / Redis / Mock / 后端 / 前端一起起）。

---

## 三、实测数据（10 万条客户主数据，本机 MySQL + Redis）

| 场景 | 结果 |
| --- | --- |
| 首次全量 100,015 条（201 页，500/页） | **19.1 s**，写入 99,985 条，约 5,200 条/秒 |
| 二次全量（幂等验证） | **插入 0 条**，100,025 条全部判重跳过，耗时 19.1 s |
| 增量：上游新增 10 + 变更 300 | **1 页 / 1.2 s**，插入 10、更新 290 |
| 增量：上游无变更 | **41 ms**（300 条全部命中 Redis 内容指纹） |
| 脏数据（30 条缺必填字段） | 整批不中断，30 条落死信；记录级成功率 **99.97%** |
| 一键重放（上游修数后） | 回源重取 + 重写本地，**30/30 成功**，成功率 → **100%** |
| 注入 429 限流（全部请求被拒） | 重试 3 次后降级读缓存，201 页全部走缓存跑完，同步链路不中断（耗时 135.7 s） |
| 注入 4s 慢响应（超时 3s） | 3 s 快速失败 → 降级缓存续跑，全量仍跑完；调用 P95 恰好卡在 3.0 s 超时线 |

复现脚本见 `backend/scripts/`，接口调用与失败明细可在管理台「调用日志」「运行记录」页查看。

---

## 四、核心设计

### 1. 配置化适配层（新增系统 0 行代码）

`GenericHttpAdapter` 不认识 ERP 也不认识 CRM，只认识配置：

```
integration_source  →  base_url / auth_type(auth_config) / headers / timeout / 限流参数
interface_def       →  path / pagination / response_parser / field_mapping / watermark / retry_policy
```

字段映射支持嵌套取值、类型转换、常量、默认值、链式 transform：

```json
[
  {"target": "customerCode", "source": "customer_code", "type": "str", "required": true},
  {"target": "phone", "source": "contact.phone"},
  {"target": "creditLimit", "source": "credit_limit", "type": "decimal"},
  {"target": "enabled", "source": "status", "type": "bool"},
  {"target": "sourceSystem", "const": "ERP"},
  {"target": "updateTime", "source": "update_time", "type": "datetime"}
]
```

分页策略同样是配置：`offset` / `page` / `cursor` / `keyset`，各自只需声明参数名。

### 2. 增量同步与断点续跑

- 水位上界取「本次运行起点时间」，回退 `overlap_seconds` 作为下界，覆盖上游事务延迟提交
- keyset 分页用主键游标前进，深翻页不随偏移变慢，也不受上游插数影响
- 每页把 `cursor / fetched / inserted / updated / failed` 写回 `sync_run` 后提交
- 进程被杀后重新触发，检测到 `status=running` 的 run 就复用它的水位与游标继续跑

### 3. 幂等三件套

1. **Redis 内容指纹**：key = `dedup:{interface}:{ext_id}:{content_hash[:16]}`，内容变了就是新 key，不会把正常更新误判成重复
2. **MySQL 唯一索引**：`(interface_code, ext_id)` 兜底，Redis 挂掉也进不来脏数据
3. **内容哈希比对**：哈希一致直接跳过，不做无意义的 UPDATE

> 标记在**写库提交成功之后**才打。早期版本是「先 SETNX 占位、失败再释放」，进程被杀时释放不掉，
> 下一轮同步会把这条当成已处理跳过 —— 那是真丢数据。这个坑在 README 最后一节有记录。

### 4. 死信与一键重放

- 单条失败不影响整批：`stage` 区分 `map` / `validate` / `write`，附原始 payload 便于排查
- 同一 `(interface_code, ext_id, stage)` 的 pending 记录只保留一条，避免每轮同步重复堆积
- 重放时若失败发生在映射/校验阶段，按 `detail_path` **回源重取最新数据**再映射；
  上游把脏数据修好之后重放才能真正成功，否则用旧 payload 重放永远失败

### 5. 限流与降级

- Redis Lua 令牌桶，按数据源维度控制 QPS（默认 10）与突发量，多实例共享
- 单请求超时 3s，429/5xx 走指数退避重试（带抖动），重试打光后**降级读 Redis 页缓存**
- 降级命中会在 `api_call_log` 里留 `cache_hit=true` 与 `degraded: ...` 原因，不是悄悄吞掉

### 6. 可观测性

- 每个请求生成 `request_id`，贯穿运行记录、调用日志、死信与业务库表
- 按任务统计成功率、P95/平均耗时；按时间桶统计调用量与调用 P95
- 对账任务比对「源条数 vs 目标条数」，差异告警

---

## 五、表结构

| 表 | 作用 |
| --- | --- |
| `integration_source` | 外部系统：地址、鉴权、超时、限流参数 |
| `interface_def` | 接口定义：路径、分页、响应解析、字段映射、重试、水位 |
| `sync_task` | 同步任务：模式、cron、批量、水位回退、状态 |
| `sync_run` | 每次运行：水位、游标、页数、拉取/写入/去重/失败、耗时 |
| `sync_fail_record` | 死信：失败阶段、错误类型、原始 payload、重放状态 |
| `api_call_log` | 对外调用：request_id、状态码、耗时、重试次数、缓存命中 |
| `sync_record` | 落地的标准数据：`(interface_code, ext_id)` 唯一、内容指纹、水位值 |

---

## 六、管理台

| 页面 | 内容 |
| --- | --- |
| 总览 | 落地总量、记录级成功率、P95 耗时、待重放死信、任务成功率、最近运行 |
| 数据源 | 新增/编辑/连通性测试/限流令牌余量 |
| 接口定义 | 分页、响应解析、字段映射、重试策略的 JSON 化配置；一键预览「上游原始 → 标准结构」 |
| 同步任务 | 增量/全量手动触发、启用停用、对账 |
| 运行记录 | 水位、游标、页数、失败数；抽屉里看失败明细与接口调用链路 |
| 死信重放 | 阶段分布、原始 payload、一键重放 |
| 调用日志 | request_id 检索、成功率、P95、降级缓存命中 |
| 落地数据 | 标准结构、内容指纹、水位值 |

---

## 七、目录结构

```
linkhub/
├── backend/
│   ├── app/
│   │   ├── adapters/     # 配置化适配层：auth / pagination / mapping / http_adapter
│   │   ├── api/          # auth / sources / interfaces / tasks / runs / deadletters / calls / records / dashboard
│   │   ├── core/         # 配置、DB、Redis、日志、统一响应、时间水位工具
│   │   ├── models/       # 7 张表的 ORM 定义
│   │   ├── services/     # sync_service / writer / idempotent / deadletter / ratelimit / reconcile / metrics
│   │   └── workers/      # 调度器：cron 扫描 + 分布式锁 + 对账循环
│   └── scripts/seed.py   # 建表 + 演示配置
├── mock_erp/             # 模拟上游：两套鉴权、两套分页、可注入 429/超时/重复/脏数据
├── frontend/             # 管理台（soybean-admin-element-plus）
├── docker-compose.yml
└── start.sh
```

---

## 八、踩坑记录（都是真实修过的）

| 问题 | 现象 | 处理 |
| --- | --- | --- |
| 去重标记泄漏 | 写库失败后 Redis 标记残留，后续同步把新数据当重复跳过 → 丢 5 条 | 改为「写成功后再打标记」，标记失败只降级性能不影响正确性 |
| 整会话 rollback | 单条写失败触发 `session.rollback()`，ORM 对象过期，之后读 `run.fetched` 抛 `MissingGreenlet` | 写路径全部改用 savepoint，计数走本地变量再落库 |
| 批量更新报错 | `bulk synchronize of persistent objects not supported` 导致每次更新退化为逐条 | `update().execution_options(synchronize_session=False)` |
| 429 不降级 | 可重试状态码在最后一次仍直接抛错，绕过缓存降级 | 重试打光后按可重试错误处理，落到降级分支 |
| 全量后增量从零开始 | 全量运行不写水位上界，下一次增量又拉一遍全量 | 全量也记录运行起点时间作为下一次增量的基线 |
| 死信重复堆积 | 同一批脏数据每轮同步都新增 30 行 | 同 `(interface, ext_id, stage)` 的 pending 只更新不新增 |

---

## 九、怎么现场演示（curl 版）

```bash
T="Authorization: Bearer linkhub-admin-token"

# 1) 全量同步 10 万条
curl -X POST "http://127.0.0.1:8000/api/v1/tasks/1/run?full=true" -H "$T"

# 2) 再跑一次验证幂等：插入 0，全部判重跳过
curl -X POST "http://127.0.0.1:8000/api/v1/tasks/1/run?full=true" -H "$T"

# 3) 增量：上游新增 10 条、变更 300 条
curl -X POST "http://127.0.0.1:8100/api/erp/append?count=10"
curl -X POST "http://127.0.0.1:8100/api/erp/update?count=300"
curl -X POST "http://127.0.0.1:8000/api/v1/tasks/1/run" -H "$T"

# 4) 死信：注入 5 条脏数据 -> 全量 -> 死信表出现 5 条 pending
curl -X POST "http://127.0.0.1:8100/admin/make-dirty?count=5"
curl -X POST "http://127.0.0.1:8000/api/v1/tasks/1/run?full=true" -H "$T"

# 5) 上游修好数据 -> 一键重放（会自动回源重取）
curl -X POST "http://127.0.0.1:8100/admin/fix-dirty"
curl -X POST "http://127.0.0.1:8000/api/v1/deadletters/replay" -H "$T" \
  -H "Content-Type: application/json" -d '{"task_code":"erp_customer_sync","limit":500}'

# 6) 故障演练：429 限流 / 4s 慢响应，观察降级读缓存
curl -X POST "http://127.0.0.1:8100/admin/chaos?rate_limit=true"
curl -X POST "http://127.0.0.1:8100/admin/chaos?rate_limit=false&slow_ms=4000"
curl -X POST "http://127.0.0.1:8100/admin/chaos?slow_ms=0"      # 演示完记得复位
```
