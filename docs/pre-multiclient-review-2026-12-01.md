# reno 三线客户端基线 · 第二轮独立评审证据（2026-12-01）

> **配套文档**：`docs/pre-multiclient-baseline-2026-12-01.md`（评审修订版正文）。本文件只保存第二轮评审的证据与明细表，供核对与追溯；结论与拍板清单以正文为准。
> **方法**：主持人（主会话）先做零成本核对，再派 7 个**相互独立**的评审 agent 并行工作（彼此看不到对方输出），每个角色只读代码并按 `路径:行号` 举证；主持人抽检关键结论后收敛；修订稿再交一轮事实核对与红队复审，处置见 §H.7。与第一轮的区别：第一轮 §7 是同一模型的角色扮演式自评，不是独立多方共识；本轮每条意见都对应一次独立执行的核查。
> **边界**：评审 agent 全程只读静态核对，未启动服务、未运行产品代码或构建、未访问 `data/`、`media/`、`cache_hf/`、`frames_cache/`，未读取任何密钥值。主持人另行运行了少量与 CI 修复直接相关的 pytest（见 §H）。外部平台规则以 2026-12-01 查询到的官方文档为准，查不到的一律标 `[未验证]`。
> **标签**：`[已核实]` 有路径:行或官方 URL；`[推断]` 由事实推导未实测；`[未验证]` 仓库与文档内无证据。

---

## A. 后端 / API 契约架构师

### A.1 结论

1. `[已核实]` 路由数字成立：86 = 79 `/api` + 6 classic + 1 SPA；62 共享令牌 / 17 同步令牌；附录 A 的 85 条路径、方法、行号逐条比对无错。但 86 是两种 UI 模式的**并集**：react 模式不挂 `pages.py`（实际 80 条），classic 模式无 SPA 兜底（85 条），运行时不存在"86 条同时注册"的状态。`app/main.py:174-197`
2. `[已核实]` 幂等不是一套协议而是四套：个人域 `operation_id` 信封（必填、严格、重放原响应）；任务/导入 `request_id`（**可选**）；裁决 `event_id`（**可选**）；预算 CAS（无幂等键）。基线"写操作是幂等协议"对 `/api/import`、`/api/tasks`、`/api/decision` 只在客户端主动带键时成立。
3. `[已核实]` `X-Reno-Personal-Read-Version` 是**可选**头：缺头直接读最新，仅在头存在且与当前版本不等时 409；非 cloud 节点完全不读该头。
4. `[已核实]` `reno serve` 单进程、单 worker 守护线程；个人域写靠 `BEGIN IMMEDIATE` + `revision` CAS 串行化。PC 与手机同时追加核对记录不会冲突，两条都落库，"当前结果"按客户端提供的 `checked_at` 排序取胜。
5. `[已核实]` `node_role ∈ {all, home, cloud}`。连到 cloud 的个人域写请求在解析请求体之前即 403 `PERSONAL_CLOUD_READ_ONLY`，不是 428、也不排队；切主尚未实现。
6. `[已核实]` `/api/v1` 双前缀技术上可行（FastAPI 0.141.1 的 `include_router(prefix=)`），但 `PersonalRoute` 硬编码了 `/api/...` 路径，原样再挂会让 share-preview 绕过功能开关、在 cloud 上误变 403——不是零改动。
7. `[已核实]` 限流只覆盖 `/api/ask`，桶键取自客户端自报的令牌；`auth_token` 为空时轮换 `X-Reno-Token` 即可绕过。`/api/import`、`/api/tasks`、`/api/config/*`、`/api/budget/home/*` 在应用层与 nginx 层都无限流。
8. `[推断]` M0 不必冻结 62 条：按基线自己的"现场子集"五页（附录 B 取并集）实际消费 **34 条**（19 个写方法 / 15 个读）。

### A.2 对第一轮基线的更正

| # | 原文 | 实际 | 证据 |
|---|---|---|---|
| 1 | §2.5 `/api/sync/status` | 路径是 `/api/sync-status`（写成斜杠会落入同步门并返回 401） | `app/sync_api.py:574`、`frontend/src/lib/sync-api.ts:67` |
| 2 | §2.7 "9 个触发器" | 13 个 `kb_*` 触发器 | `reno/schema/schema.sql:219-280` |
| 3 | §2.8#9、§4.3 "读请求必须带版本头" | 可选；`expected_read_version is not None` 才比较；非 cloud 走 `_ordinary_read` 不读该头 | `reno/personal_mirror_read.py:289`、`app/personal_read_api.py:52-57` |
| 4 | §2.4 "单次响应上限 4 MiB" | 仅 Range 请求受限；无 Range 头的整文件请求流式全量返回；只注册 GET、无 HEAD | `app/storage_response.py:75-109`、`app/api.py:69` |
| 5 | §2.6 "约 43 / 约 22" | 精确 43 处 `HTTPException(`（`api.py` 36 + `storage_response.py` 7），全部集中在两个文件；`"code":` 字面量恰 22 处，但个人域/任务/复核经 `exc.code` 动态输出，实际带 code 的响应远多于 22 | grep 计数 |
| 6 | §2.3 限流位置 `nginx-reno.conf:4` | 第 4 行只是 zone 定义，实际 `limit_req` 在模板 `burst=20 nodelay`，且只作用于 `/api/sync/` 区 | `deploy/deploy_support.py:87` |
| 7 | §4.2 "冲突错误携带 current_revision 与 changed_ref_ids" | 是两种错误：`REVISION_CONFLICT` 带 `current_revision`，`EVIDENCE_CHANGED` 带 `changed_ref_ids` | `reno/personal.py:308-309,430-431` |
| 8 | §2.2 "86 条已注册路由" | 两 UI 模式的并集，见结论 1 | `app/main.py:174-197` |

`/api/sync-status` 归"客户端面"的依据：它挂在 `status_router`（前缀 `/api`，`app/sync_api.py:67`），刻意不落在 `/api/sync/` 下，故不命中同步门，落入共享令牌门（`app/main.py:138-148`），由采集页消费。暴露内容：home/all 节点返回白名单状态投影（不含 URL/令牌/路径，`reno/sync_home_status.py:109-148`）；cloud 节点返回同步摘要与分页队列，队列项含 `source_host` 与 `source_path[:512]`（`reno/sync_queue.py:542-555`）。语义是运维状态面板，原生 MVP 不需要。

### A.3 写端点 × 幂等机制

| 端点 | 幂等键 | 缺键/同键重试 | 冲突返回 |
|---|---|---|---|
| `POST /api/import` | `request_id`（可选 UUID） | 缺键服务端生成新 id → 重复提交，仅同 URL 活跃任务期间靠 scope 去重；同键同参重放同一 job 的**当前状态**（202） | 409 `IDEMPOTENCY_KEY_REUSED`；409 `TASK_SCOPE_BUSY` |
| `POST /api/import-batch` | `request_id`（可选） | 回执存 `meta`，重放同一组 `task_ids` | 409 `IDEMPOTENCY_KEY_REUSED` / `IMPORT_RECOVERY_INVALID` |
| `POST /api/tasks`、`POST /api/jobs/{id}/retry` | `request_id`（可选） | 同 import | 同上；retry 非 failed → 409 `TASK_NOT_RETRYABLE` |
| `POST /api/jobs/{id}/pause`、`resume` | 无（置位语义，天然幂等） | 安全 | 409 `TASK_NOT_ACTIVE` |
| `POST /api/decision` | `event_id` 或 `operation_id`（可选） | 缺键 → 重复决定；同键重放 `replayed: true` | 409 `IDEMPOTENCY_KEY_REUSED`；409 `EVIDENCE_CHANGED` |
| `POST /api/config/model` | 无（按值置位） | 安全，后写覆盖 | 403 cloud / 400 |
| `POST /api/config/budget` | `expected_settings_revision`（CAS） | 超时后同修订重试 → 409，需重读 | 400 / 409 `BUDGET_SETTINGS_CHANGED` / 413 / 503 |
| `POST /api/budget/home/pause`、`resume` | `expected_control_revision`（CAS） | 同上 | 400 / 409 `BUDGET_HOME_CONTROL_CHANGED` / 403 |
| 个人域 10 个 JSON 写（PATCH projects；POST/PATCH decision-cards；POST evidence；POST/PATCH sources；POST checklists；PATCH checklists；PATCH checklist-items；POST checks） | `operation_id`（必填 UUID）+ scope + 请求哈希 | 同键同参重放**原响应体与原状态码**；失败无回执 | 409 `IDEMPOTENCY_KEY_REUSED`；428 `REVISION_REQUIRED`；409 `REVISION_CONFLICT` / `PRIMARY_CHANGED` / `EVIDENCE_CHANGED` |
| `POST /api/sources/{id}/attachments` | 请求头 `X-Operation-Id`（必填）+ `X-Primary-Epoch` | 重放 201 | 409 `IDEMPOTENCY_KEY_REUSED` / `OPERATION_IN_PROGRESS`；413；415 |
| `POST /api/ask` | 无（无写入） | 重复计费 | 429 |
| 三个只读 POST（多选 export、两个 share-preview）、`POST /api/compare` | 无 | 安全 | 400 / 403 |

**信封细节**（`reno/personal.py:207-268`）：只允许 `operation_id / primary_epoch / base_revision / changes` 四键，多一键即 400；`primary_epoch` 实际必填（非 int 或不等 → 409 `PRIMARY_CHANGED`）；`base_revision` 对 PATCH 类必填（428），对创建类忽略。**请求哈希覆盖整个信封**，重试必须四字段逐一相同——改了 `base_revision` 再用同 `operation_id` 会得到 409 `IDEMPOTENCY_KEY_REUSED`。

**回执**：`GET /api/operations/{id}` 返回 200 `{operation_id, scope, response_status, response, created_at, personal_read_version: null}`，原响应体包在 `response` 里、原状态码在 `response_status`；未提交 → 404 `NOT_FOUND`；非主实例 403 `READ_ONLY_REPLICA`；cloud 403。全仓无任何 `DELETE FROM mutation_receipt / task_request / user_decision`，即**无限保留、无清理**。回执 404 有歧义：既可能是"从未提交"，也可能是"提交还没到达"——客户端必须用原 `operation_id` 重发来区分。

**cloud 节点的 `/api/import` 完全不读 `request_id`**，队列插入不去重（`app/api.py:164-172`、`reno/sync_queue.py:299-303`），每次调用新增一行。

### A.4 错误分类表

| 状态码 | body 形状 | 典型 code | 客户端动作 |
|---|---|---|---|
| 400 | `{"detail"}` 无 code（api.py 域）/ `{"detail","code":"INVALID_REQUEST"}`（个人域） | `INVALID_REQUEST`、`INVALID_TASK`、`SYNC_*` | 不重试，修请求 |
| 401 | `{"detail":"unauthorized"}`（无 code，`app/main.py:147`） | — | 提示输入令牌后重发 |
| 403 | 带 code | `PERSONAL_CLOUD_READ_ONLY`、`READ_ONLY_REPLICA`、`CAPABILITY_DISABLED`、`LOCAL_EXECUTION_UNAVAILABLE`、`*_ROLE_FORBIDDEN`、`SYNC_CLOUD_REQUIRED` | 重读 `/api/capabilities`，禁用对应 UI |
| 404 | `{"detail":"not found"}`（SPA 兜底）；`{"detail": null}`（`app/api.py:77`）`[推断]`；带 code `NOT_FOUND` | — | **回执 404 ≠ 失败**，用原 `operation_id` 重发 |
| 409 | 总是带 code | `REVISION_CONFLICT`(+`current_revision`)、`PRIMARY_CHANGED`(+`primary_epoch`)、`EVIDENCE_CHANGED`(+`changed_ref_ids`)、`IDEMPOTENCY_KEY_REUSED`、`OPERATION_IN_PROGRESS`、`*_CHANGED`、`CHECKLIST_ARCHIVED` | CONFLICT → 重读后人工合并；KEY_REUSED → 换新 id 勿重试；IN_PROGRESS → 延迟重试 |
| 413 | 带 code | `INVALID_REQUEST`（256 KiB）、`ATTACHMENT_TOO_LARGE`、`BUDGET_SETTINGS_REQUEST_TOO_LARGE` | 压缩/分片 |
| 415 | 带 code | `UNSUPPORTED_MEDIA_TYPE` | 转码后用**新** `operation_id` |
| 422 | 个人域：`{"detail":"请求参数无效","code":"INVALID_REQUEST"}`、`CRITERIA_INCOMPLETE`；其余端点为框架默认 `{"detail":[{loc,msg,type}]}` | — | 不重试 |
| 428 | `{"detail":"修改必须提供 base_revision","code":"REVISION_REQUIRED"}` | `REVISION_REQUIRED` | 补 `base_revision`，换新 `operation_id` |
| 429 | `{"detail":"rate limited, retry in a minute"}`（无 code）；nginx 层 `{"code":"SYNC_BUSY"}` + `Retry-After: 60` | — | 退避 ≥60 s |
| 416 | `{"detail":"invalid Range header"}` + `Content-Range: bytes */size` | — | 改整取 |
| 500 | 未处理异常无 JSON 保证 `[推断]` | — | 无法区分是否已写 → 同幂等键重试或查回执 |
| 503 | 带 code | `SCHEMA_UPGRADE_REQUIRED`、`STORAGE_*`、`FRAME_CACHE_*`、`PERSONAL_PRIMARY_UNAVAILABLE`、`OBSERVATION_FAILED`、`*_UNAVAILABLE` | 退避重试，保留原幂等键 |
| 504（nginx） | `{"code":"SYNC_UPLOAD_TIMEOUT"}` | — | 仅同步面 |

### A.5 第一轮遗漏的要点

1. **iPhone 默认 HEIC 会被 415 拒绝**：`TYPES` 仅 `.jpg/.jpeg/.png/.pdf`，错误文案明写"HEIC 请先转为 JPEG/PNG"（`reno/personal_attachments.py:21,397`）；像素 > 4000 万也 415（`:179-183`）。iOS 线的硬前置。
2. 重试必须信封逐字段相同（含 `base_revision`、`primary_epoch`），否则 409 `IDEMPOTENCY_KEY_REUSED`。
3. 回执形状与原响应不同、无限保留、失败无回执 → 404 歧义。
4. `/api/videos` 在非 cloud 节点的 `stats.videos = len(rows)`，同样被 500 截断（`app/api.py:366,372-373`），大库收件箱统计失真。
5. 追加核对记录不改条目 `revision`；两设备并发追加都成功，`current` 按 `checked_at, commit_seq` 取末条（`reno/checklists.py:202-206`）→ 手机时钟漂移会覆盖较新的观察。
6. 个人域写不推动 `kb_revision`（触发器只在知识表）；`kb_revision` 只由 `/api/search`、`/api/compare`、`/api/health`、`/api/capabilities` 返回，`/api/videos` 不带版本 → 现场数据没有任何可用的条件缓存键。`library_epoch` 变更点未追到 `[未验证]`。
7. 镜像读版本是含 `kb_revision` 的 sha256（`reno/personal_mirror_read.py:236-239`）→ cloud 上任何知识同步都会让个人域缓存失效。
8. `/api/personal/authority/status` 在 `frontend/src/lib` 零命中，Web 端不消费，却被计入"客户端面 62"，且有专用中间件分支（`app/main.py:126,152-157`）。
9. `/openapi.json`：`app/main.py:25` 未改 `openapi_url`，中间件只拦 `/api` 前缀 → 不过令牌门（安全角色已核实，见 §D）。

### A.6 对开放问题的意见

- **共识 1（契约先冻结）——有条件同意。** 范围：62 条里 1 条前端不消费、约 10 条属于 M2 才做的搜索/对比/报告；真正阻塞 M1 的是 34 条。手段：在 0 `response_model`、CI backend 为红的现状下，给几十个端点补 Pydantic 本身就是高风险改造；更省的是把 `frontend/src/lib/*.ts` 类型 + 一组黄金样例（请求/响应/错误 JSON）定为唯一契约源，加 pytest 快照测试防漂移。
- **Q6 `/api/v1`——反对现在做。** 障碍：(a) `PersonalRoute` 用 `self.path == "/api/projects/.../share-preview"` 硬编码（`app/personal_api.py:24,26`）；(b) `app/main.py:126` 的 authority 路径精确匹配失效；(c) 同步门按 `/api/sync/` 前缀（`app/main.py:127`）；(d) nginx 的 sync 专用 location 都是精确/`^~` 匹配；(e) 重复 route name 使 `url_path_for` 歧义。原生客户端尚不存在，版本化收益现在为零。
- **Q7 后端小改——有条件同意，按性价比排序。** (1) 视频 ETag + If-Range：`asset["content_sha256"]` 在 `app/api.py:75` 已在手，`media_response` 加约 15–25 行，再补 HEAD 与 304 约 +15 行；(2) `/api/videos` 分页约 10 行，但需同步前端类型与测试；(3) 统一错误码不作 M0 前置；(4) JSON 增量不建议。**4 MiB 上限**：`RANGE_MAX_BYTES` 无注释说明理由（`app/storage_response.py:16`）；`[推断]` Range 路径是在持有存储共享保护的前提下把整段读进内存再返回，上限同时约束"单请求内存 × 并发"和"持锁时长"，放大会阻塞需要排他保护的 GC/备份；对客户端无害（播放器本就按 206 拼接），建议不动。
- **Q5 离线——取决于手机连哪个节点。** 直连 home/all 节点时弱网可靠已有服务端幂等兜底；一旦手机连 cloud，个人域全部只读，现场核对在云端拓扑下**没有写通路**。佐证：`docs/sync-plan.md:30,255,274,292`（"所有个人写入仍拒绝；主实例切换尚未实现"）、`docs/deploy.md:10,208`。

---

## B. Android 平台工程师

### B.1 结论

1. `[已核实]` 4 MiB 截断只作用于带 Range 头的请求，无 Range 的首请求是不限长的 200 流；第一轮"单次响应上限 4 MiB"需更正。`app/storage_response.py:75-76,94,107-109`
2. `[已核实+未验证]` Media3 起播不发 Range，拖动后按新位置发 `bytes=N-`，到 4 MiB 处数据源干净地报"输入结束"；此后是停播、报错还是自动续载取决于 `Mp4Extractor` 的返回值，该源码未取到，**必须在 API 34 模拟器用 >8 MiB 真实文件实测**。
3. `[推断]` 第一轮"播放器/断点续传复杂度被低估"只部分成立：客户端不需要"多次 206 拼接"，比第一轮写的简单；真正的缺口在服务端。
4. `[已核实]` 分享入口可行，`POST /api/import` 在非 cloud 节点接受任意 http(s) 链接；相机链路受三条服务端硬约束（JPEG/PNG、10 MiB、4000 万像素），高像素手机必须先降采样。
5. `[推断]` WebView 直载只在"一两天内要桌面图标和返回键"时值得做过渡件，拿不到相机、令牌安全存储、下载和打印；Capacitor 会被 CORS 与混合内容卡住。现场 MVP 应直接原生。
6. `[推断]` KMP 不上：可共享的只有 DTO 和一小段纯幂等逻辑，现有重试状态机与 UI 框架耦合；改用同一契约 spec 生成两端 DTO 加共享 JSON 夹具。
7. `[推断]` 第一轮"4–6 周 / 3–5 个月"没有推导；含测试的现场 MVP 约 33 个单位，约为不含测试、分享和上传队列时的 1.6 倍；MVP 页面集合应去掉收件箱整页与采集助手、加入分享入口。

抓取通道间歇超时，以下未取到、相关结论均按 `[未验证]` 或 `[推断]` 处理：`Mp4Extractor` 源码、Compose 测试、WorkManager 配额、前台服务超时、Gradle Managed Devices、runner 镜像 KVM、AndroidX 各库 minSdk、WebView 文件选择与 DOM storage、Coil、KMP。

### B.2 对第一轮基线的更正

| # | 原文 | 实际 | 证据 |
|---|---|---|---|
| 1 | §2.4 与 §2.8#5 "单次响应上限 4 MiB（超长自动截断）" | 仅 Range 分支截断，无 Range 分支是 200 且不限长 | `app/storage_response.py:75-76,94,107-109` |
| 2 | §2.4 "播放器需支持多次 206 拼接" | Media3 自行按位置重开发 Range，首开不带 Range，没有拼接代码 | Media3 `HttpUtil.java`（`buildRangeRequestHeader`、`getContentLength`） |
| 3 | §7.2 以"媒体 Range 已支持"为可行性依据 | 不完整：seek 后的 206 是短响应，且无 ETag 使 Media3 自带的 ETag 续载空闲 | `app/storage_response.py:94-106`；Media3 `ProgressiveMediaPeriod.java`（`ExtractingLoadable.load` 读取 `HttpHeaders.ETAG`） |
| 4 | §2.4 帧"失败返回 503" | 还有 400 `FRAME_CACHE_INVALID_ARGUMENT` 和 507 `FRAME_CACHE_INDEX_FULL` | `reno/frame_cache.py:499,507` |
| 5 | §2.5 把 `/api/videos` 3s 轮询列为"原生可照搬" | 该接口全量返回最多 500 行且每行两个子查询，手机上不应照搬 | `app/api.py:360-366` |
| 6 | §3.3 把剪贴板列为"原生需替代" | 粘贴按钮只在安全上下文渲染，LAN 明文下 H5 本来就没有 | `frontend/src/features/inbox/import-dialog.tsx:23-25` |
| 7 | §8.4 验收 5 "视频 Range 播放、抽帧跳转" | 与 §8.1 的 MVP 页面集合（不含工作台）自相矛盾 | 同左 |
| 8 | §8.3 的 M1 含"采集" | 采集助手不在手机底导，是 PC 运维页 | `frontend/src/app/root-layout.tsx:34-47` |
| 9 | §0#10 与 §5.3 "Android 仅模拟器" | 应读作"仅 API 34 模拟器上的手工演练，无真机" | 见 §H |

### B.3 媒体行为结论

- **播放**：首开 position=0 且长度未知，不带 Range，服务端走 200 分支，一条流读到底。没有独立的探测或 HEAD 请求。容器由抽取器按内容嗅探，固定的 `video/mp4` 不影响选路。
- **moov**：yt-dlp 下载不重封装，本地导入原样复制且一律命名为 `video.mp4`（`reno/ingest.py:230-231,263-272`），moov 位置完全取决于来源。moov 在尾部时抽取器要跳到文件尾，触发 Range 并落入 4 MiB 路径；moov 本身超过 4 MiB 时 prepare 会失败 `[推断]`。第一轮对 moov 只字未提。
- **拖动**：缓冲内拖动无请求；缓冲外重开连接 `bytes=<偏移>-`，得到不超过 4 MiB 的 206。
- **截断**：数据源在恰好 4 MiB 后返回 `RESULT_END_OF_INPUT`，不抛异常。之后三种结局（提前停播、加载错误、自动续载）只有一种无感 `[未验证]`。建议同时给 H5 补一条 Playwright 用例：拖过 4 MiB 边界后断言 `currentTime` 继续前进。
- **断点**：无 validator 时续传无法验证前半段。本仓库因文件不可变加 dev/inode/size 核对（不符返回 409）而风险有限，但等长原地改写不会被发现 `[推断]`。
- **帧缓存 key**：服务端键是 sha256(video_id, content_sha, ms)，客户端应显式用 `frame/{video_id}/{ms}` 并排除 `?token=`，否则令牌轮换即失效，令牌还会写进缓存索引 `[推断]`。
- **最小服务端改动**：① 开放 Range 改为走现有 `OpenFileResponse` 流式 206（`app/storage_response.py:94-106`，约十行；是否改见 §H 的裁决）；② 视频响应加 `ETag: "<content_sha256>"` 并处理 `If-Range`，照抄附件端点（`app/personal_attachment_response.py:71-81`）；③ 帧端点加 ETag 与 `Cache-Control: private, max-age=…`（`app/api.py:66`）。

### B.4 混合方案对比

| 维度 | WebView 直载 | Capacitor | 全原生 |
|---|---|---|---|
| 首版成本 | 极低，1–2 天 | 低到中：壳加插件，再加 CORS/混合内容处理 | 高，见 B.5 |
| 路由 | SPA catch-all 使深链可用；返回键需宿主接线 `[未验证]` | origin 是 `https://localhost`；打远端时受 CORS 限制 | Navigation Compose |
| 令牌 | localStorage 明文，注入靠脚本 `[推断]`，不满足"Keystore"验收 | 同左或走插件桥 | Keystore |
| 媒体 `?token=` | 同源，直接可用 | https 到 http 是混合内容，需开 `allowMixedContent`（官方注明非生产用）或上 HTTPS | 头鉴权，URL 不带令牌 |
| 相机 | 需实现 `onShowFileChooser` `[未验证]` | Camera 插件 | CameraX |
| IndexedDB strict | Chromium WebView 可用；非 strict 时代码自动降级 | 同左 | Room |
| 剪贴板/下载/打印 | 明文下无 clipboard；Blob 下载与 print 需宿主桥 `[未验证]` | 插件可补 | 系统剪贴板/Share/打印 |
| 结论 | 只做过渡件 | 性价比最差 | 现场竖切推荐 |

Capacitor 的 CORS 障碍来自服务端：只放行抖音/B 站书签来源且仅 POST（`app/main.py:84-89`），而 SPA 的读写都带自定义头。`CapacitorHttp` 官方只说它用原生实现覆盖 `fetch`/XHR，"绕过 CORS"是推断。

### B.5 工作量分解（`[推断]`）

单位 S 约等于一个简单列表或详情屏。假设一名熟手加 AI 辅助、契约已冻结、不做上架。

| 屏 / 能力 | 量 | 说明 |
|---|---|---|
| 基座：工程、导航壳、主题 tokens、服务器地址、令牌门、401 重入 | 3 | |
| 网络层：拦截器、错误归一、读版本头、幂等封装、回执查询 | 3 | 核心风险 |
| 生命周期感知轮询（2s/3s/15s 自适应，后台停） | 1 | |
| 现场核对：列表 + 条目表单/修订/作废/历史 | 5 | |
| 草稿（Room）：版本链、分支选择、回执确认 | 3 | |
| 相机与上传：降采样、multipart、幂等重试、上传队列 | 3 | |
| 来源记录与附件预览 | 3 | 复用上传组件 |
| 我的装修：项目档案、条件、决策卡列表/详情/分享预览 | 4–6 | |
| 分享入口：确认页加 `POST /api/import` | 1 | |
| 测试：JVM 单测、契约夹具、模拟器冒烟、真机清单 | 6–8 | 约上面的 25% |
| **现场 MVP 合计** | **约 33** | 不含收件箱 |
| 收件箱整页 | 3 | 建议移出 MVP |
| 工作台（播放器、时间轴、证据流、原子面板） | 8–10 | 最重，且依赖服务端媒体改动 |
| 搜索、问答、对比、争议、对账、报告 | 各 2–4 | |
| **全量合计** | **约 60–65** | |

若 1 S 约合 1.5–2 人日 `[推断]`，现场 MVP 约 50–65 人日。第一轮的 4–6 周只在剔除测试、分享和上传队列后才成立。收件箱在手机上不是现场高频 `[推断]`：它的现场价值是"把 B 站/抖音链接收进来"，分享入口一个确认页就够了。真正可能高频的是"这个工艺对不对"的搜索，它在底导里却不在 MVP 集合中。

### B.6 对共识 / 开放问题的意见

- **共识 1、2、7、8**：同意。**共识 3**：同意 Android 先做，但依据应改为"Android 是当前 Windows 开发机上唯一可原生构建的平台；且只有 API 34 模拟器演练，无真机"。**共识 4**：同意"不追求全量"，集合改为核对、来源、我的装修、分享入口，收件箱与采集助手后置。**共识 5**："媒体 Range"应改为"媒体 ETag 加不截断的开放 Range"，先于 Android 开工落地。**共识 6**：有条件；重建的是执行层，契约夹具和场景定义三端共享。
- **验收**：最低四项之外加"seek 跨 4 MiB 边界后持续播放"。
- **分歧 2 / Q4（KMP）**：不上。待 iOS 用 SwiftUI 交付 MVP 后再评估。
- **分歧 4 / Q5（离线）**：有条件。只做"待上传照片"和"未确认写"两级队列，不做通用离线编辑和合并；是否硬需求先问用户。
- **minSdk** `[推断]`：建议 26，并以建工程时所选 Compose BOM 的下限为准 `[未验证]`。依据三条已核实事实：API 28 起默认禁明文、Let's Encrypt 根证书 7.1.1 起受信、Maestro 只支持 29 以上。
- **Tailscale** `[已核实]`：`100.x.y.z` 拿不到证书，DNS 名限定在 `*.ts.net`；应使用 MagicDNS 全名加 `tailscale serve`，它自动签发并续期，但需在管理台启用 HTTPS，且机器名会进入公开 CT 日志。Windows 主机上的 serve/cert `[未验证]`。
- **国内 ROM 后台限制** `[未验证]`：无官方文档可引。设计上应假定后台不可执行，补传在下次打开 App 时触发，轮询只在前台。
- **CI 成本** `[已核实]`：Linux 2 核 $0.006/分钟，Free 计划每月 $12 约 2,000 分钟，macOS 约为 Linux 的 10 倍。建议 JVM 单测每次提交跑，模拟器冒烟 nightly 加手动触发，不进阻塞路径。hosted runner 的 KVM `[未验证]`。Maestro 最低支持 API 29，自带模拟器，输出 JUnit。

### B.7 证据表（节选）

| 结论 | 证据 | 置信度 |
|---|---|---|
| 4 MiB 仅作用于 Range 分支；无 Range 为不限长 200 | `app/storage_response.py:16,75-76,94,107-109` | 高 |
| 固定 `video/mp4`、无 ETag/缓存头；导入不重封装 | 同文件 `:45,76,100,106`；`reno/ingest.py:230-231,263-272` | 高 |
| Media3 首开不发 Range；短响应在 Content-Length 处干净 EOF | Media3 `HttpUtil.java`、`DefaultHttpDataSource.java`（androidx/media release 分支） | 高 |
| 截断后抽取器返回值 | `Mp4Extractor.java` 未取到 | 未验证 |
| 附件端点已有 ETag 加 If-Range 模式 | `app/personal_attachment_response.py:71-81` | 高 |
| 导入接受任意 http(s)；分享接收官方做法 | `app/api.py:144-185`、`reno/import_tasks.py:32-43`；`developer.android.com/training/sharing/receive` | 高 |
| 附件仅 JPEG/PNG/PDF、40 MP 上限 | `reno/personal_attachments.py:21,179,396-397`；`reno/config.py:89-90` | 高 |
| `/api/videos` 全量带子查询 | `app/api.py:360-366` | 高 |
| 草稿键、24h/512 KiB、strict 降级 | `features/checks/field-draft-indexed-storage.ts:3-7,67,73`、`use-field-draft.ts:14-15`；MDN `IDBDatabase.transaction()` | 高 |
| 28 起默认禁明文 | `developer.android.com/privacy-and-security/security-config` | 高 |
| 证书仅限 `*.ts.net`；serve 自动续期 | `tailscale.com/kb/1153/enabling-https`、`tailscale.com/kb/1312/serve`；`letsencrypt.org/docs/certificate-compatibility/` | 高（Windows 主机未验证） |
| CORS 仅书签来源；SPA catch-all；底导六项 | `app/main.py:84-89,178-194`、`frontend/src/app/root-layout.tsx:34-47` | 高 |
| Capacitor origin `https://localhost`；混合内容非生产用 | `capacitorjs.com/docs/config` | 高 |
| runner 单价与额度；Maestro API ≥ 29 | `docs.github.com/en/billing/managing-billing-for-your-products/about-billing-for-github-actions`；`docs.maestro.dev/platform-support/android` | 高（API 29 为中） |

---

## C. iOS 平台工程师

### C.1 结论

1. `[已核实]` iOS 零验证最便宜的风险出口不是"Mac + 证书 + TestFlight"，而是"真 iPhone H5 冒烟 + 主屏幕 Web App + 分享面板快捷指令"，三者都不需要 Mac、签名、付费或审核。
2. `[已核实]` Personal Team 的硬限额是 7 天（App ID、设备、描述文件）、3 台设备、每台 3 个 App，且不能用 TestFlight / App Store Connect / Xcode Cloud；给家人用必须付费（中国大陆 ¥688/年）。
3. `[已核实]` iOS 17 起 ATS 默认拦截 IP 地址明文 HTTP；LAN 直连需要 `NSAllowsLocalNetworking`（或 IP/CIDR 例外域），原生 URLSession 直连 LAN 还会触发"本地网络"权限弹窗。Tailscale HTTPS 可整体免除 ATS 例外 `[推断]`。
4. `[已核实]` Safari 上 `isComposing` 守卫已知不可靠（WebKit 165004，2026-07 在 Safari 26.3 仍可复现），reno 三处"回车提交"在中文输入法下可能误发，应列为冒烟第一优先项。
5. `[已核实]` 书签脚本与快捷指令都不带令牌，开启 `auth_token` 后必然 401；快捷指令可零开发改成分享面板接收 URL 并加请求头。
6. `[已核实]` 云端镜像对个人域一律 403，外出时的写场景只有直连主实例（Tailscale）一条路，原生 App、PWA、WKWebView 壳在这一点上没有差别。
7. `[推断]` iOS 原生"现场子集"按屏估算约 49–64 人日（含测试；C.6 分项相加。第三轮更正，原写 50–65），约为第一轮"4–6 周"的 2 倍；不建议 SwiftUI 全量 15 页，也不建议把 WKWebView 壳单独立项。

### C.2 对第一轮基线的更正

| # | 原文 | 实际 | 证据 |
|---|---|---|---|
| 1 | §7.3 / R8 "ATS 默认禁明文 HTTP，例外或 HTTPS" | 不完整：iOS 17+ 默认不再放行 IP 地址；`NSAllowsLocalNetworking` 只覆盖无后缀主机名、`.local`、IP 字面量；WKWebView 与 AV Foundation 各有独立开关；**本地网络权限弹窗基线完全未提** | Apple `NSAllowsLocalNetworking`、TN3179 |
| 2 | §7.3 / R4 "先解决 Mac + 证书 + TestFlight" | 顺序错：主屏幕 Web App 与快捷指令不需要任何签名；Personal Team 7 天 / 3 台与 TestFlight 90 天过期均未写 | Apple 账户概览、TestFlight 概览、`webkit.org/blog/13878/` |
| 3 | §3.3 与附录 B "Enter 带 isComposing 守卫" | 该守卫在 Safari 上已知不可靠。代码：`features/ask/ask-page.tsx:225`、`app/root-layout.tsx:207`、`features/checks/knowledge-candidate-picker.tsx:12` | `bugs.webkit.org/show_bug.cgi?id=165004`、BCD issue 29998 |
| 4 | §8.5 "Swift 6 + SwiftData（或 CoreData）" | 未写版本与模式：SwiftData 最低 iOS 17.0；Swift 6 语言模式 opt-in，新工程默认仍是 Swift 5 模式；Xcode 26 新工程默认启用 MainActor 默认隔离 | SwiftData 文档、Adopting Swift 6、WWDC25-268 |
| 5 | §8.5 "MarkdownUI" | gonzalezreal/swift-markdown-ui 2.4.1 已处于维护模式，新开发转到 Textual | Swift Package Index |
| 6 | §8.5 "BackgroundTasks"、§7.3 "URLSession 后台下载策略" | BGAppRefreshTask 由系统决定启动时机、最多 30 秒；reno 无推送通道，上传上限 20 MiB，两者都不属于 MVP | Apple 后台策略文档、`attachment-uploader.tsx:25` |
| 7 | §2.4 媒体 | 漏三点：只接受单区间，多区间 416（`app/storage_response.py:81`）；无 Range 时 200 整文件流式（`:107`）；Content-Type 固定 `video/mp4`（`:45,106`），而下载用 `bv*` 任意编码（`reno/ingest.py:225-231`），iOS 编解码兼容是未登记风险 `[未验证]` | 同左 |
| 8 | §5.4 把 ios-shortcut.md "接口无鉴权"只记为文档漂移 | 实际是功能缺口（本人核实）：令牌门 `app/main.py:138-148`；书签 `features/collect/collect-page.tsx:22-31`；快捷指令 `docs/ios-shortcut.md:8-13` | 同左 |
| 9 | §5.3 "未做 PWA" | 准确，但应补：现状"添加到主屏幕"不会 standalone。`frontend/index.html:1-24` 无 manifest 与 `apple-mobile-web-app-capable`，`frontend/public` 仅有 `favicon.svg` | `webkit.org/blog/13878/` |
| 10 | §7.6 / §10.2 把"iOS TestFlight"当作无审核内部分发 | 外部测试首个构建仍需 Beta App Review；内部测试要求家人是 App Store Connect 用户 | TestFlight 文档 |
| 11 | 附件与云节点（主持人补充，本人读码核实） | 附件仅 jpg/jpeg/png/pdf 且扩展名与 MIME 都要匹配，否则 415（`reno/personal_attachments.py:21,395-397`）；云端镜像个人域只读 403（`reno/personal.py:155-158`，调用点 `app/personal_api.py:32,176`） | 同左 |

### C.3 分发通道对比

| 通道 | 费用 | 名额 / 有效期 | 审核 | 适用场景 | 来源 |
|---|---|---|---|---|---|
| Personal Team（免费） | 0 | 10 个 App ID、3 台设备，均 7 天过期；每台 3 个 App | 无 | 仅本人 1 台机的原型，每周用 Xcode 重签重装；需 Mac | `developer.apple.com/help/account/basics/about-your-developer-account/` |
| 付费 + TestFlight 内部 | ¥688/年 | 100 名 App Store Connect 用户 | 不需要 | 家人可被加为团队用户 | `developer.apple.com/testflight/` |
| 付费 + TestFlight 外部 | 同上 | 10,000 人；每个构建 90 天后不可用 | 首个构建需 Beta App Review | 家人少、无法收 UDID | `developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview` |
| 付费 + Ad Hoc | 同上 | 每产品类别 100 台 / 年 | 无 | 几台固定 iPhone，可逐台登记 UDID | `developer.apple.com/help/account/register-devices/devices-overview`、TN3125 |
| App Store | 同上 | 无 | 4.2 最低功能；2.1(a) 需可用后端；5.1.1 隐私政策 | 不适合本项目 | `developer.apple.com/app-store/review/guidelines/` |
| 主屏幕 Web App + 快捷指令（参照） | 0 | 无 | 无 | 个人自用与家庭的 v0 | `webkit.org/blog/13878/` |

- 年费来源：`developer.apple.com/cn/help/account/membership/enrolling-in-the-app`（"以每年 ¥688 续订"）。
- 审核 4.2 要点："elevate it beyond a repackaged website""web clippings"。
- 中国大陆上架：需 ICP 备案号；`/api/ask` 属 AI 对话，须提供 LLM / 算法备案信息。
- Personal Team 不可用能力：官方只点名 Siri、Apple Pay、iCloud 与分发渠道；App Groups / Keychain Sharing 是否可用 `[未验证]`。
- **推荐**：v0 用 Web App；本人原型用 Personal Team；家庭分发用付费 + TestFlight（接受 90 天续传）或 Ad Hoc（零审核但要收 UDID）；不上架。

### C.4 路线对比

| | WKWebView 壳 | SwiftUI 原生 | PWA（主屏幕 Web App） |
|---|---|---|---|
| 成本 `[推断]` | 7–12 人日（含分享扩展 3–4） | 现场子集 50–65 人日 | 3–4 人日 |
| 覆盖 | 全部 15 页 + 原生入口 | 按屏重写 | 全部 15 页 |
| 能力 | Keychain、分享扩展、文件落到分享面板 | 相机、草稿严格持久、离线队列、系统体验 | standalone；iOS 16.4+ 主屏幕 Web App 支持 Web Push（仅 HTTPS）；相机可用 |
| 坑 | 无原生 UI；纯壳上架触 4.2；工程与签名仍需 Mac 或云 Mac | 两套 UI 并行；每个功能双倍成本；需付费签名 | LAN HTTP 下无 Service Worker / 推送 / 剪贴板 API；令牌需重输（独立存储）`[推断]`；无原生分享扩展 |

- 存储清理：Safari 的 7 天清理覆盖 IndexedDB、LocalStorage、SessionStorage、Service Worker 注册；主屏幕 Web App 有独立的使用计数，官方称不应被清（`webkit.org/blog/10218/`）。
- `capture="environment"`：iOS 13+ 支持并直接拉起相机（社区来源，未取到 Apple 原文）`[未验证]`。
- 共同约束：云端镜像只读，三条路线都必须直连主实例才可写。

### C.5 真 iPhone H5 冒烟清单

必须先做：三条 iOS 路线都依赖同一套 WebKit 行为，且成本不足 1 人日。

1. 中文输入法回车：`/ask` 候选上屏时回车不得发送（`ask-page.tsx:225`）。预期 Safari ≤26.3 会误发 `[推断]`。
2. 连接与令牌：LAN 与 Tailscale HTTPS 各一遍；令牌输入、401 重入（`root-layout.tsx:192-228`）。
3. 草稿：现场输入后强杀再恢复；确认 `tx.durability === "strict"` 成立（`field-draft-indexed-storage.ts:67,73`）。
4. 相机：`capture="environment"` 拍照后文件是否为 JPEG（`attachment-uploader.tsx:23-29`）；Safari 是否自动转 JPEG `[未验证]`，否则 415。
5. 剪贴板：LAN HTTP 下粘贴按钮应不出现（`import-dialog.tsx:25`）；HTTPS 下出现"Paste"提示。
6. 下载：5 处 Blob 下载的落点与文件名。
7. 打印：`window.print()`（`reports-page.tsx:102`），Safari 与主屏幕两种形态。
8. 视频：中后段 seek、连续 seek（`workbench-page.tsx:281-282`）；抽样库内视频编码 `[未验证]`。
9. 视口与键盘：`100svh`、`h-dvh`、安全区；iOS 15.4+ 才支持 svh/dvh。
10. 切后台再回来：问答中断与轮询恢复（`root-layout.tsx:156-158`）。
11. 主屏幕：是否 standalone；7 天后数据是否仍在。
12. 快捷指令：分享面板版能否从 B 站 / 抖音拿到 URL（可能只给文本）`[未验证]`。

### C.6 工作量分解（`[推断]` 人日，单人、含测试）

| 项 | 人日 |
|---|---|
| Web 线前置（manifest、图标、standalone、IME 修复、采集入口令牌化、快捷指令实测） | 3–4 |
| WKWebView 壳（工程与签名 CI 3–5、ATS 与本地网络 1–2、Keychain 1–2、下载与深链 2） | 7–12 |
| 原生：工程与分发脚手架 | 3–5 |
| 原生：DTO 与中间件（令牌头、读版本头、401/409/428） | 5–7 |
| 原生：设置与令牌门 | 2 |
| 原生：收件箱 | 3–4 |
| 原生：现场核对（两步提交、幂等重试、回执） | 8–10 |
| 原生：现场草稿（版本、墓碑、分支恢复、强杀恢复） | 5–6 |
| 原生：相机与上传（含 HEIC 转 JPEG） | 3–4 |
| 原生：来源记录 / 我的装修 / 采集入口 | 8–11 |
| 原生：AVPlayer 与证据流 | 4–5 |
| 原生：测试与真机验收 | 8–10 |

原生合计 49–64 人日（分项相加。第三轮更正，原写 50–67；范围含收件箱、AVPlayer 与采集入口，比红队的"现场子集"宽）；搜索、决策卡、报告（Markdown 渲染）另需 7–9 人日。

**拍照后转 JPEG 的做法**（Apple 文档已查）：

- 相机只需 `NSCameraUsageDescription`；`UIImagePickerController` 类未弃用，仅 `.photoLibrary` / `.savedPhotosAlbum` 两个来源已弃用。
- 拿到 `UIImage` 后用 `jpegData(compressionQuality:)`，命名 `.jpg`、类型 `image/jpeg`，同时满足服务端的扩展名与 MIME 双重匹配。
- 方向归一用 ImageIO 的 `kCGImageSourceCreateThumbnailWithTransform`（按朝向旋转），该 API 同时可限制最长边以守住 10 MiB 上限。
- 相册用 `PHPickerViewController`，官方称无需相册权限，所以不要配 `NSPhotoLibraryUsageDescription`。
- `AssetRepresentationMode` 各 case 原文未取到 `[未验证]`；统一在客户端用 ImageIO 判型后转码。

### C.7 对共识 / 分歧 / 开放问题的意见

- **共识 3"Android 先于 iOS"**：反对以"模拟器已存在"为依据，它与共识 8"不能用模拟器替代真机"自相矛盾。应改为"按真机在手情况加冒烟结果排序"。iOS 应先做或并行的条件：家庭真机以 iPhone 为主 `[推断]`；冒烟暴露的缺陷本就属于 Web 线，可与 Android 并行且几乎零成本。**iOS"原生"排期可以晚于 Android，但 iOS"验证"必须先于任何原生排期。**
- **分歧 1（WKWebView 过渡）**：不把壳单独立项为过渡产品，iOS v0 就是主屏幕 Web App 加分享面板快捷指令。壳相对 PWA 的增量只有分享扩展、Keychain、文件落分享面板，不值得单开一条产品线。出现"必须原生入口"的需求时，壳应作为后续 SwiftUI 同一工程的壳层引入；不做"壳 + 另起 SwiftUI 重写 15 页"的双轨。
- **R4**：缓解项改为"真机 H5 冒烟 + PWA"，"Mac + TestFlight"后置。
- **采集入口**：原生分享扩展不值得替代快捷指令，零开发即可补齐。原生价值在现场核对、草稿、相机。
- **AVPlayer**：Apple 要求服务端支持 byte-range，reno 满足。对"单次 4 MiB 截断且无 ETag"的容忍度 `[未验证]`；冒烟第 8 项可作间接证据 `[推断]`。
- **无 Mac 路线与限制**：云 Mac（AWS EC2 Mac 为专用主机，最短 24 小时分配，原因是 Apple 的 macOS 许可）；GitHub Actions macOS runner（公开仓库免费；签名需导入付费账号的 P12；免费账号的描述文件只在 Xcode 内管理，无法上云签名 `[推断]`）；Xcode Cloud（需付费会员，含 25 小时/月）。免费账号加云 Mac 给真机签名 `[未验证]`。

---

## D. 安全 / 鉴权 / 网络架构师

### D.1 结论

1. `[已核实]` 令牌门是 fail-open：`auth_token` 为空时 `/api/*` 完全无鉴权，而 `/api/sync/*` 为 fail-closed，两者不对称。`app/main.py:127-148`、`reno/sync_access.py:82-107`
2. `[已核实]` 配置令牌后仍有一处绕过：classic 页面（`web_ui=classic` 或 `auto` 回退）不经令牌门，服务端直读库渲染。只泄露公开语料与报告，不含个人域。`app/main.py:139,196-197`、`app/pages.py:21-115`
3. `[已核实-静态]` `reno serve` 的 uvicorn 访问日志默认开启，且记录完整查询串，媒体 `?token=` 每次请求都明文落日志；nginx 部署已关日志规避，直连部署没有。`reno/cli.py:939`；`deploy/nginx-reno.conf:10,26`
4. `[已核实]` 空令牌时 `/api/ask` 限流可绕过：限流键取自客户端自报的 `X-Reno-Token`。`app/api.py:284-301,321-323`
5. `[推断-基于官方文档]` 现有 Tailscale 用法只解决"可达"，不解决 ATS、应用层明文和设备身份；改用 `tailscale serve` 并保持 `127.0.0.1` bind 后，可同时解决传输加密、ATS 和节点级设备身份，设备令牌/账号体系可推迟。
6. `[未验证]` 自定义 scheme 的 WebView 壳会被 CORS 挡住（未抓取 WebKit 原文）；原生 URLSession/OkHttp 不实现 CORS。
7. `[未验证]` 用户网络对 Tailscale 控制面与 DERP 的可达性未测（约束禁止测试代理）——这是方案成立的关键前提。

### D.2 对第一轮基线的更正

| # | 原文 | 实际 | 证据 |
|---|---|---|---|
| 1 | §2.6 "`/openapi.json` 大概率存在、不过门" `[推断]` | 成立：`docs_url/redoc_url` 关闭，`openapi_url` 留默认 `/openapi.json`，不在 `/api` 下 | `app/main.py:25,139` |
| 2 | §2.5 前端轮询 `/api/sync/status` | 实际是 `/api/sync-status` | `frontend/src/lib/sync-api.ts:67` |
| 3 | §2.3 表未提 classic 页面 | classic 六页不在 `/api` 下，直读库渲染，令牌门不覆盖 | `app/main.py:139,196-197` |
| 4 | §2.3 限流"按 token 滑动窗口" | 属实，但空令牌时任意伪造头值即得独立桶；且仅 `/api/ask` 调用 | `app/api.py:284-301,321-323` |
| 5 | §2.3/§7.6 未提访问日志 | `reno serve` 未关 `access_log`，日志行含查询串 | `reno/cli.py:939` |
| 6 | §2.4 "媒体 URL 由前端拼 `?token=`" | 仅 frame 与 video 两处；附件走请求头 + `fetch` blob | `frontend/src/lib/api.ts:336-340`、`personal-api.ts:122` |
| 7 | §5.4 `ios-shortcut.md:20` "接口无鉴权"过时 | 还应补：快捷指令步骤只带 `Content-Type`，配置令牌后必然 401 | `docs/ios-shortcut.md:13` |
| 8 | §7.6 "仅内部分发可接受现状+传输加密" | 过宽：现状含明文日志落令牌、classic 绕过、SSRF 面与浏览器跨站写 | 见 D.3 |
| 9 | §10 第 8 问 "单令牌 + Tailscale" | 仓库文档中 Tailscale 仅作明文 HTTP 的连通手段，无 `serve`/`cert`/ACL 用法 | `README.md:113`、`docs/ios-shortcut.md:5,10` |

### D.3 暴露面清单

| 端点/路径 | 受门保护 | 风险 | 证据 |
|---|---|---|---|
| `/api/*` 62 条（空令牌） | 否 | 全部数据可读、可写 | `app/main.py:139` |
| `/api/*`（配置令牌） | 是，头或 `?token=` 均可，不限媒体 | 查询串令牌进日志 | `app/main.py:140-141` |
| `/api/sync/*` 17 条 | 同步令牌，仅头，需 HTTPS 与 cloud 角色 | 空同步令牌时关闭 | `reno/sync_access.py:89-107` |
| `/api/sync-status` | 共享门 | 家庭节点只回状态布尔、时间戳、错误码，不回 URL 或凭据 | `reno/sync_home_status.py:107-160` |
| classic 六页 | **否** | 回退模式下无令牌可读公开语料、报告、搜索 | `app/pages.py:21-115` |
| `/openapi.json` | 否 | 泄露全部路由清单 | `app/main.py:25` |
| `/assets/*`、`/static/*`、SPA 壳 | 否（有意） | 无数据 | `app/main.py:78,176,178` |
| `POST /api/import`、`/import-batch` | 共享门 | 单次最多 200 条 URL，触发全流水线外部 LLM；家庭节点只校验 http(s)，无域名白名单（SSRF 面）`[推断]` | `app/api.py:158,217`、`reno/import_tasks.py:32-43` |
| `POST /api/config/budget`、`/budget/home/resume`、`/config/model`、`/tasks` | 共享门 | 改预算上限、恢复付费任务、换模型、入队 | `app/budget_api.py:160-166,183-199`、`app/api.py:502`、`app/task_api.py:41` |
| `POST /api/ask` | 共享门 + 限流 | 空令牌时限流可绕过 | `app/api.py:321-322` |
| 所有 `json_body` 端点 | — | `request.json()` 不查 Content-Type，空令牌时浏览器跨站 `text/plain` 简单请求可写 `[推断]` | `app/api.py:23` |
| 附件 `GET /api/attachments/{id}/file` | 共享门 | 有 ETag、`nosniff`、强制 `attachment` 下载；目录未被静态挂载 | `app/personal_attachment_response.py:76-78` |

**LAN 多设备接入后最危险的三件事**（按可利用性）：

1. 费用滥用。`collect.html:31` 自述每视频约 1–2 万 token，批量和预算改写都没有二次门槛。
2. 个人域数据。来源、现场照片、清单、决策卡全开。
3. 任意 URL 下载。

**附件上传**：415 条件 = 扩展名不在 pdf/jpg/jpeg/png、扩展名与 MIME 不一致、魔数不符、PIL 校验失败或像素超过 4000 万；超限返回 413（图片 10 MiB、PDF 20 MiB）；落盘在 `data/personal-attachments/files/<uuid5>.<ext>`，暂存于 `.staging`。`reno/personal_attachments.py:21-28,160-183,392-408`、`reno/config.py:89-90`

### D.4 鉴权方案对比

| 方案 | 成本 | 解决什么 | 不解决什么 | 适用情形 |
|---|---|---|---|---|
| (a) 共享令牌 + 传输加密 | 低：配置非空令牌，`tailscale serve` 或 `tailscale cert` + 反代 | 机密性、ATS、节点级准入（tailnet 成员才能连） | 令牌无过期与吊销；日志与复制地址泄漏；无设备粒度；书签脚本和快捷指令需补令牌头 | 单人或家庭自用，不上架 |
| (b) 设备令牌 | 中：签发、存储、吊销、capabilities，约 62 条路由的鉴权中间件改造 | 按设备吊销、最小权限、审计归因 | 传输加密仍需 HTTPS；账号找回 | 多人共享、丢失设备风险上升时 |
| (c) 账号体系 | 高：注册、登录、找回、会话、CSRF、合规 | 身份、找回、多租户 | 隐私政策与数据删除仍要另做 | 上架或对外提供服务 |

**Tailscale 评估**（官方文档，2026-12-01）：

- 能解决：`tailscale serve` 为 tailnet 域名自动签 TLS，可把 `127.0.0.1:端口` 代理给 tailnet，并注入 `Tailscale-User-Login` 等身份头；隧道本身是 WireGuard 加密。`tailscale cert` 用 Let's Encrypt，证书 90 天。
- 不能解决或附带约束：仅做连通时应用层仍是明文，ATS 照拦；ACL 不影响本地网络流量，所以不能用 `--host 0.0.0.0`；新 tailnet 默认 allow-all；iOS 和 Android 同时只能跑一个 VPN；机器名会进证书透明公共账本。
- 来源：`tailscale.com/kb/1312/serve`、`tailscale.com/kb/1153/enhttps-in-tailscale-fqdn`、`tailscale.com/kb/1018/acls`、`tailscale.com/kb/1105/other-vpns`。

### D.5 原生端令牌处理规范

- 令牌只存 Keychain（iOS，`ThisDeviceOnly`）或 Android Keystore 加密后的偏好。
- 只走 `X-Reno-Token` 请求头；服务端在全部 `/api` 路径接受该头，媒体也可用（`app/main.py:140`）。
- 不进 URL、不进日志、不进崩溃上报、不进剪贴板。
- 401 响应体只有 `{"detail":"unauthorized"}`，无 `code`、无 `WWW-Authenticate`，原生端必须按状态码分支（`app/main.py:146-148`）。
- 永不调用 `/api/sync/*` 17 条路由，只读 `/api/sync-status`。
- Android：`allowBackup` 默认 true，会把文件与数据库备份到 Google Drive；须用 `dataExtractionRules` 把令牌相关与现场照片排除出 `cloud-backup`。API 28+ 默认禁明文，需 HTTPS 或窄域 `networkSecurityConfig`。
- iOS：Documents 默认进 iCloud 备份，现场照片目录设 `isExcludedFromBackup` `[未验证]`。

### D.6 修订意见

- **§7.6**："可接受现状"应改为四个必要条件同时成立：① `auth_token` 非空；② HTTPS；③ 不 bind `0.0.0.0`；④ 关闭 `access_log` 或媒体改走请求头。
- **R8** 概率由"中"改"高"（ATS 与 Android 默认都阻止明文，必然踩坑）；**R9** 概率改"高"（轮换会让全部设备失效且拦不住日志）。
- **Q2 默认**：Android 自签 sideload + iOS TestFlight，不上架，因此设备令牌、账号与隐私政策都不触发。用户须补充：有无付费 Apple 开发者账号；是否只给本人或家人用；有无 Mac。
- **Q8 默认**：(a) + `tailscale serve`；出现以下任一触发条件再做 (b)：需给非 tailnet 设备访问、设备丢失、多人共用。用户须补充：手机能否常驻 Tailscale（是否与其他 VPN 冲突）；所在网络对 Tailscale 控制面与 DERP 的可达性；是否接受机器名进公共证书账本。

---

## E. QA / 测试与 CI 工程师

### E.1 结论

1. `[已核实]` 仓库只有一个工作流，触发仅 `push: main` 和 `pull_request`；没有 nightly、手工触发、`timeout-minutes`、路径过滤或 concurrency。backend 串行跑全量，依赖里只有 pytest，没有 xdist 或 timeout 插件。`.github/workflows/ci.yml:3-37`、`requirements.txt:24`
2. `[已核实]` 15 个 spec 不进 CI 的原因**不是**"需要服务/浏览器/太慢"。Playwright job 本来就装 Chromium 并拉起真实服务，16 个 spec 主跑只要 142.6 秒。真正原因见 E.2 第 9 条。
3. `[已核实]` §0 第 9 条和 §5.1 的数字过时或归类有误：vitest 最新记录是 348 而不是 341；"个人域 5"实为 3；分项之和 450 大于 430。
4. `[推断]` 2.5 小时是 1.55 万条串行集成测试的体量问题（均值约 0.56 秒/条），不是少数离群点。最重的一簇是 `test_sync_source_*`（61 个文件），唯一实测点是 3 条用例 437–440 秒。CI 逐用例耗时 `[未验证]`。
5. `[已核实]` 现行验收口径是"产品面 27 文件"，约 7 分钟。但其命令只存放在被 Git 忽略的 `data/` 下，仓库内无法复现，应入库。`docs/HANDOFF.md:29-30`
6. `[已核实]` 最小侵入契约夹具的原料齐备：隔离夹具、幂等重放/CAS/旧任期用例、读写健壮性参数化、隔离 QA 根脚本、MSW handlers、JSON 夹具先例。
7. `[未验证]` 真机为零。Android 17 和 iOS 27 的机型兼容清单只来自搜索摘要。

### E.2 对第一轮基线的更正

| # | 原文 | 实际 | 证据 |
|---|---|---|---|
| 1 | §0-9、§5.1 "430 个 pytest 文件…最新记录 341 项" | 430 是文件数；静态 `def test_` 5,923 个，CI 收集约 1.55 万条（13,175 过 / 2,352 跳 / 1 败）；vitest 最新记录 348 | `docs/HANDOFF.md:180,300` |
| 2 | §5.1 Playwright "个人域 5" | 个人域 3 个；`mobile-audit` 是 12 路由横向溢出审计，`reading-continuity` 是问答/对比阅读会话 | `mobile-audit.spec.ts:2`、`reading-continuity.spec.ts:14` |
| 3 | §5.1 "phone 配置全仓无任何引用" | 没有自动化引用（`package.json`、`ci.yml`、`scripts/` 均无），但 HANDOFF 记了两轮手工使用（20 passed / 1 skipped） | `playwright.phone.config.ts:7`、`HANDOFF.md:180` |
| 4 | §5.1 分项 "同步 120、个人域 106、存储 45…" | 同步 120 文件 / 1,445 个、个人域 106 文件 / 2,006 个已复核；分项之和 450 > 430，有重复归类 | Grep 计数 |
| 5 | §5.2 "CI 不是可信门禁…3 成功/4 失败" | 那是 2026-11-07 的记录；2026-12-01 现状 6 绿 1 红（见 §H） | `docs/closeout/2026-11-07-ci-remote-result.json:7,9-10` |
| 6 | §5.2 指出 `HANDOFF.md:163` 写"没有 CI" | 属实；应改为"CI 存在但未当作门禁，回归以手工为主" | `HANDOFF.md:158-163` |
| 7 | §2.8-8 "CAS 428" | 428 是 `REVISION_REQUIRED`（缺 base_revision）。CAS 冲突、旧任期、幂等键复用都是 409 | `reno/personal.py:148,248,294,308` |
| 8 | §5.2 "15 个不在 CI"（未说明原因） | 12 个只要基础夹具加 Chromium，reconciliation job 已备好条件，但 `ci.yml:108` 只点名一个文件；1 个要 `--budget-task`；2 个要专用场景 | `budget-controls.spec.ts:71`、`sync-status.spec.ts:32`、`cloud-personal-read.spec.ts:16` |
| 9 | §8.4-5 媒体验收只写"Range 播放、抽帧跳转、附件预览" | 应补：抽帧 503 重试、媒体 409（文件变化）、iOS 拍照转 JPEG | `app/storage_response.py:71,104,113`、`reno/personal_attachments.py:397` |

`docs/known-failures.md` 现在只登记 1 条：`test_sync_source_control_scheduler2.py::…[admitted_resume_double]`，Windows 负载敏感，单次 180–440 秒。让 CI 转红的用例没有登记（它不是负载敏感，是顺序敏感，见 §H）。

### E.3 CI 现状表

| job | 做什么 | 2026-12-01 现状 | 耗时量级 | 证据 |
|---|---|---|---|---|
| backend | Ubuntu 24.04 + Py 3.12.10 + nginx + 前端构建 + 全量 pytest（无 `-x`、无分片、无超时）+ 起服务健康检查 + junit | 红（1 个顺序敏感用例，修复见 §H） | 8,938 秒 | `ci.yml:9-51` |
| frontend | Node 22：typecheck + vitest + build；无 lint、无 e2e | 绿 | — | `ci.yml:53-68`、`frontend/package.json:13` |
| checkpoint-runtime | Py 3.11 跑 3 个检查点文件 | 绿 | 分钟级 | `ci.yml:70-80` |
| reconciliation | 夹具 `--reconciliation` + 1 个 spec | 绿 | 浏览器段分钟级 | `ci.yml:82-117` |
| derivation | 夹具 `--derivation` + 1 个 spec | 绿 | 分钟级 | `ci.yml:119-155` |
| sync-recovery / sync-chain | `run_sync_scenario` 起隔离 home/cloud + 各 1 个 spec | 绿 | 分钟级 | `ci.yml:156-236` |

### E.4 回归分层建议

**快速集（PR，目标 ≤ 15 分钟）**

- 前端：typecheck、lint（现在缺）、vitest、build。
- 后端 26 个文件（静态 351 个 `def test_`，与"产品面 27 文件 / 约 7 分钟"同量级）：
  - 入口与媒体：`test_web_ui_fallback`、`test_storage_response`、`test_frame_cache_api`
  - 读接口：`test_robustness`、`test_enhancements`、`test_multidim`、`test_api_read_robustness`、`test_product_retrieval`
  - 写入与任务：`test_import_tasks`、`test_maintenance_tasks`、`test_budget_tasks`
  - 预算：`test_budget_api`、`test_budget_home_api`、`test_budget_home_api17`
  - 个人域：`test_personal_projects`、`test_checklist_instances`、`test_api_write_robustness`、`test_personal_share_preview_api`、`test_personal_checklist_share_preview_api`、`test_personal_authority_read_api`、`test_personal_cloud_read_api`
  - 来源：`test_source_attachments`、`test_source_resolution`
  - 溯源与对账：`test_derivation`、`test_derivation_consumers`、`test_reconciliation`
- 新增契约黄金回放（见 E.5）。
- e2e 基础 job：夹具带三个开关跑默认配置，可覆盖 15 个 spec。`[推断]` 三个开关从未一起跑过，`[未验证]`。
- 触发规则：只有改 `reno/`、`app/`、`tests/`、`requirements.txt` 才跑后端快速集；改 `frontend/` 才跑前端。
- 这份清单是按文件名重建的，需与 `data/` 里的 27 文件清单对齐。建议入库为 pytest 标记或清单文件。

**夜间集**：全量 pytest 加 `--durations=50`（用实测数据替换推断）；sync-chain、sync-recovery 场景；客户端面子集**换序**跑一遍，专抓单例缓存类的顺序敏感问题；phone 项目跑触屏相关 spec。

**发布前集**：夜间集全部内容，在 Windows 本机和 Ubuntu 各跑一次；19 个 e2e 全跑；三件套冒烟（`smoke_candidate`、`smoke_import_worker`、`smoke_ask_relevance`）；真机矩阵逐项签收。

### E.5 跨端契约夹具设计

**目录（建议新增，不改 `app/`，不引入 Pydantic）**

```
contracts/
  cases/<domain>/<name>.json     # 每条：请求 + 预期响应 + 变体
tests/contract/test_contract_golden.py
```

**一条样例**（语义已由现有用例证实；错误体是否把 `code` 放顶层，以录制结果为准）

```json
{"id":"personal.update-card.replay",
 "endpoint":{"method":"PATCH","path":"/api/decision-cards/{card_id}"},
 "setup":{"fixture":"personal_env","seed":["personal.create-card"]},
 "request":{"body":{"operation_id":"<op>","primary_epoch":1,"base_revision":1,
                    "changes":{"decision_reason":"最初理由"}}},
 "expected":{"status":200,"body":"<与首次响应完全相同>"},
 "variants":[
   {"name":"same-op-different-changes","expected":{"status":409,"code":"IDEMPOTENCY_KEY_REUSED"}},
   {"name":"stale-base-revision","expected":{"status":409,"code":"REVISION_CONFLICT"}},
   {"name":"missing-base-revision","expected":{"status":428,"code":"REVISION_REQUIRED"}}],
 "volatile":["card_id","operation_id","revision"]}
```

**三端怎么用**

- pytest：参数化扫描 `contracts/cases/**`，用 `personal_env` 同款夹具建隔离库，按 `seed` 回放前置用例后发请求；status、headers、body 全等比对，`volatile` 字段替换为占位符。录制模式生成或更新黄金文件，diff 进 PR 评审。
- TS：Vitest 读同一批 JSON，走 `frontend/src/lib/*.ts` 现有解析函数；MSW handlers 可改为由黄金文件生成。
- Kotlin / Swift：把 `contracts/` 挂为测试资源，用 kotlinx.serialization / Codable 解码每条 `expected.body`，断言 `volatile` 以外的字段。
- 联调：用 `scripts/prepare_product_fixture.py` 起隔离实例，按同一批 case 发真实 HTTP。

**可复用资产**：`tests/conftest.py:43-55,69-99,92-96`（隔离与拒绝未打桩的模型 HTTP）；`tests/test_personal_projects.py:15,22,148-197`（`envelope()`、`personal_env`、旧任期/幂等重放/并发 CAS）；`tests/test_api_read_robustness.py:40-41`、`tests/test_api_write_robustness.py:46,58`；`scripts/prepare_product_fixture.py:25-41,129-135`；`frontend/src/mocks/handlers.ts:30`、`fixtures.ts:1-3`；JSON 夹具先例 `tests/fixtures/product_questions.json`。

### E.6 每端最低验收清单 + 真机矩阵

1. 黄金路径：首启输入令牌 → capabilities → 清单列表 → 清单详情 → 提交一条记录 → 来源加附件。
2. 幂等重试：断网后恢复，同 `operation_id` 重发，服务端只写一次，第二次返回与首次相同的响应；同 ID 不同内容得 409；可用 `GET /api/operations/{id}` 取回执。
3. 草稿恢复：强杀进程后重开，草稿和未上传附件引用恢复，令牌仍在 Keystore / Keychain。
4. 409 / 428 / 503 / 403：409（`REVISION_CONFLICT`、`PRIMARY_CHANGED`、`IDEMPOTENCY_KEY_REUSED`）提示重读，不自动覆盖，**冲突 UI 本身列入验收**；428 视为客户端缺陷上报，不重试；503（`PERSONAL_PRIMARY_UNAVAILABLE`、`SCHEMA_UPGRADE_REQUIRED`、`STORAGE_*`）退避重试并保留原幂等键；403（`PERSONAL_CLOUD_READ_ONLY` / `READ_ONLY_REPLICA`）只读降级。
5. 401 重入：任意请求 401 后清令牌、回输入门、重试一次。
6. 媒体：视频 seek（服务端单次 206 响应上限 4 MiB、无 ETag；>8 MiB 文件拖动到缓冲外会撞上限，实测结论待出，见 §H.4——不需要"多次 206 拼接"）；抽帧 503 退避重试且不阻塞界面；文件变化 409 后重新请求；附件 206 / If-Range（HEAD 分支目前不可达，需显式注册）。iOS 拍照须转 JPEG，否则 415。
7. 退到后台后轮询停止。
8. 发件箱边界（第三轮补）：PC 关机期间拍照与写操作入队，恢复后原信封重发；带 `base_revision` 的写若期间在别处改过，必须看到 409 而不是静默覆盖。

**最低门槛 2 台**：主力平台的常用真机 1 台 + 该平台最受限机型 1 台（下表第 1 或 3 行、第 4 行）。单人内部分发不必一次备齐 5 台，其余 3 台在发布前补齐。

| 端 | 机型 | 目的 |
|---|---|---|
| Android | 停在所定最低版本的旧机或低内存机 | 明文 HTTP、后台被杀、低内存恢复 |
| Android | 一台主流国产 ROM（HyperOS / OriginOS / ColorOS / One UI 任一） | 相机与后台策略差异 |
| Android | 最新系统新机 | 最新系统 |
| iOS | 最小屏机型（iPhone SE 第 3 代一级） | 安全区、软键盘、底导遮挡 |
| iOS | 刘海或灵动岛机型，跑最新 iOS | 主流形态 |

- 现有基础只有 Android API 34 模拟器和 Pixel 7 描述文件（`HANDOFF.md:134`、`docs/mobile-h5-checklist.md:8`）。模拟器的指针报告与真机不符（`HANDOFF.md:284`），不能替代真机。
- 外部事实：iOS 27 已发布、已更新到 27.2.1（`support.apple.com/en-us/149076`，查询 2026-12-01）。Android 17 稳定版日期与 API 级别、iOS 27 的机型清单 `[未验证]`（developer.android.com 直连超时，仅搜索摘要）。

### E.7 修订意见

- **§7.5**："CI 不跑手机用例"应扩写为：CI 不跑 15/19 个 e2e，无 Windows runner、无 lint、无超时；backend 全量 2.5 小时，原生开发期间没人会在 PR 上跑完。
- **共识 6**："测试资产需按端重建"过重。服务端用例可继续当行为判据，要重建的是客户端侧 harness 和真机实验室；共享黄金夹具是降本手段。
- **共识 8**：同意是硬门槛，但要可度量：写死签收证据格式；真机最低 2 台起步（单人内部分发的现实门槛），发布前补到 5 台矩阵。
- **R13**：改为"CI 是有效的全量后端回归，但不是可用的 PR 门禁"。缺口：全量无超时无分片、每次 push 都触发、19 个 e2e 只跑 4 个、无 nightly、无 Windows、无 lint。
- **§8.6 交接包补充**：黄金契约用例与回放命令；入库后的快速集清单；已知失败清单与排除命令；真机矩阵与签收表。

---

## F. 产品负责人 / 现场体验设计师

### F.1 结论

1. `[推断]`（无使用埋点，依据入口与交互代码）原生 MVP 应收敛为「现场清单详情（原生）+ 搜索/决策详情（WebView）+ 系统分享接收（原生动作）」；基线 M1 以"收件箱"打头不符合现场使用——手机上导入视频、看处理状态是沙发/通勤行为，而现场核对的入口埋在"我的装修"下三层。
2. `[已核实]` 现场 H5 的真实短板是照片而不是文字：文字草稿有 IndexedDB 严格事务 + localStorage 备份和同 operation_id 重试；照片字节只在内存，强杀后只剩文件名要重拍，且一张照片走完要 9 步。
3. `[已核实 + 推断]` "分享进库"链路两头不通：书签脚本不带令牌、只抓收藏页链接；从 HTTPS 页面请求局域网明文属可拦截混合内容；快捷指令文档同为明文且无令牌头；TLS 部署又强制令牌。
4. `[已核实]` 多人只读现在不存在：两个 share-preview 端点只返回带哈希的摘要快照，对话框明写"尚未生成分享链接"，没有分享或复制按钮；"单用户 + 单令牌"假设未被打破。
5. `[推断]` "先把 H5 收尾成 PWA"值得做，但前置是一个事实：手机能否以 HTTPS 访问 reno。Android 能拿到分享目标、离线和后台同步；iOS 只能拿到主屏全屏与系统分享面板，拿不到分享接收。
6. `[推断]` M1 应改成"现场核对竖切先在真机工地验收，再横向扩页"。
7. `[已核实]` 基线 §5.4 所列 5 类漂移中可复核的 4 类成立，但基线自身有 3 处事实错误（见 F.2），另有 5 类新漂移（见 F.5）。

### F.2 对第一轮基线的更正

| 原文 | 实际 | 证据 |
|---|---|---|
| §3.1：`/decisions`、`/decisions/:cardId`、`/sources`、`/checks`、`/checks/:instanceId` 移动端列为"—" | 这 5 条都显示底导（隐藏规则只匹配 `/videos/`、`/ask`、`/reports?r=`）；它们既不在抽屉 9 项也不在底导 6 项里，唯一入口是 `/project` 页三张卡片 | `frontend/src/app/root-layout.tsx:34-47,186-190`、`features/project/project-page.tsx:26-28` |
| 附录 B"来源"行有 `capture="environment"` 相机入口 | 相机输入只在清单详情的条目里；来源页的上传器不传 `capturePhoto`，没有拍照入口 | `features/checks/check-item-card.tsx:80`、`features/sources/sources-page.tsx:26` |
| 附录 B"决策详情"行列了 `…/share-preview` | 分享预览只在决策列表页（多选后），详情页只有"导出 Markdown" | `features/decisions/decisions-page.tsx:48`、`decision-detail-page.tsx:77` |
| §2.3"CORS 只服务书签脚本" | 属实但不完整：书签的 fetch 不带任何令牌（开启 auth_token 即 401）；白名单没有 `www.bilibili.com`，单个视频页用不了 | `features/collect/collect-page.tsx:24-28`、`app/main.py:84-89,138-148` |
| §0.8"无离线协议" | 属实，但漏了三个验收关键量：草稿 24 小时过期、单份 512 KiB、照片字节不入草稿 | `features/checks/use-field-draft.ts:14-15`、`field-draft-indexed-storage.ts:5,67` |
| §3.3 clipboard 位置 | 漏了"复制书签代码" | `features/collect/collect-page.tsx:61` |

### F.3 15 路由分类

| 路由 | 移动端频率 | 是否需原生 | 建议 |
|---|---|---|---|
| `/checks/:instanceId` | 高（现场核对/拍照） | 是（相机、照片留存、入口直达） | 原生 |
| `/search` | 高（现场查知识） | 否（纯文本） | WebView，M1 就要有 |
| `/decisions/:cardId` | 高（现场看决定、给工长看） | 否 | WebView + 系统分享出口 |
| `/checks` | 中（入口页） | 否 | WebView |
| `/decisions` | 低到中（多选分享预览在这页） | 否 | WebView |
| `/ask` | 中（沙发；现场弱网不可用） | 否 | WebView |
| `/` 收件箱 | 低（沙发：贴链接、看状态） | 否 | WebView；原生只留"分享→导入"动作 |
| `/project` | 低（入口页） | 否 | WebView |
| `/reports` | 低（沙发阅读） | 否 | WebView |
| `/conflicts` | 低（沙发裁决） | 否 | WebView |
| `/sources` | 低（核对页内已能上传） | 否 | WebView |
| `/collect` | 低（管理面板） | 否 | 不做原生 |
| `/videos/:id` 工作台 | 极低（四联动是 PC 行为） | 否 | 不做 |
| `/compare`、`/reconciliation` | PC 专属 | 否 | 不做 |

与第一轮子集的对比：基线"收件箱/核对/采集/来源/我的装修"里只有"核对"需要原生。"收件箱"和"采集"应合并为一个"分享→导入"动作；"来源"降为 WebView；"我的装修"是入口页，WebView 即可；应补上"搜索"和"决策详情"。问答不进 MVP，因为它必须联网等模型。

### F.4 三场景走查

**A 工地拍照记录（弱网、强杀）**

- 入口：底导"我的装修"→"现场核对"卡片→清单→展开"填写核对…记录"→展开"照片与附件"，5 次点击后才见上传器；照片还要先选或先建一个"来源记录"。之后拍摄→"上传所选文件"→"保存本次记录"，共 9 步（`check-item-card.tsx:69,78-84`）。
- 格式：按文件名白名单 JPEG/PNG/PDF，HEIC 明确拒绝；图片 10 MiB、PDF 20 MiB（`attachment-uploader.tsx:23-25`）。
- 弱网：写请求 `networkMode: "always"` 且不自动重试，断网进入"尚未收到保存回执"，只能手动"查询提交结果"或"使用同一请求重试"（`use-receipt-mutation.tsx:145,217-220`）。
- 强杀：文字在请求发出前已写入严格事务，24 小时内可恢复；照片只剩文件名，提示重新选择（`check-item-card.tsx:79`；`tests/e2e/field-checks.spec.ts:199` 已固化为 e2e）。
- 409：`REVISION_CONFLICT` 保留草稿并提示重读；判据版本变化时"保留文字并按新版重新核对"会清空观察值。
- 前置：个人功能与现场记录默认关闭（`reno/config.py:81,88`），需两个配置开关（`README.md:81`）。

**B 在 App 里看到视频想收藏**

- 书签脚本只抓当前页 `/video/` 链接，面向收藏页；fetch 无令牌头（`collect-page.tsx:22-31`）。App 内用不了书签。
- 局域网明文下书签会被混合内容拦截，采集页 FAQ 的 iPhone 提示与此冲突。`[推断]`
- iOS 快捷指令：获取剪贴板→POST `/api/import`，明文、无令牌头、无 request_id；流程是"App 分享→复制链接→跑快捷指令"。README 版多一步"URL 编码"，与快捷指令文档矛盾（`app/api.py:155-159`）。
- Android：仓库内没有任何接收方案文档。
- H5 导入弹窗不接收外部 URL（无 share target、无 `?url=` 参数）；粘贴按钮只在安全上下文出现，局域网 http 下不渲染（`import-dialog.tsx:25`）。

**C 材料市场查知识/决定**

- 搜索结果纯文本，不取帧不取图，每页默认 30 条（`search-page.tsx:30`）。服务端每次全库内存检索，响应小、时延随库增长 `[未实测]`（`app/api.py:523-533`）。
- 决策详情单请求返回整卡，含依据快照和至多 16000 字的内容快照；Markdown 懒加载；不加载远程图片。可写模式下页面是编辑表单，不是阅读视图（`decision-detail-page.tsx:48,80-91`）。
- 决策列表对每行返回完整卡片，30 张的全文一起下发，渲染只用摘要，响应偏重 `[推断，未测量]`（`reno/personal.py:573-576`）。
- 问答页还会拉整份 `/api/videos`（上限 500 条），只为显示"N 个视频"（`ask-page.tsx:103`；`app/api.py:366`）。
- 共性：没有 Service Worker，查询缓存仅在内存，断网即不可用。现场"离线可查"的真实缺口在**读**，而不只在写。

### F.5 "原生 vs PWA"能力对照

| 能力 | 代码现状 | PWA/主屏能否解决 | iOS 约束 | 判定 |
|---|---|---|---|---|
| 相机质量与元数据 | 系统相机 input capture；观察时间手填，不读 EXIF | 与现状相同 | capture 属性非 Baseline；相册 HEIC 多被转为 JPEG（二手来源） | 现场够用，原生可选 |
| 照片跨强杀留存 | 仅内存 | H5 自身可做（Blob 入 IndexedDB），无需原生 | Safari 标签页存储 7 天不用即清；主屏 Web App 例外 | 不必原生 |
| 系统分享入口（接收） | 无 | Android 可以（需已安装 PWA） | Safari/iOS 不支持 Web Share Target | iOS 原生唯一硬需求 |
| 分享出口（给工长看） | Blob 下载 | `navigator.share()` 可解 | 需 HTTPS | PWA 可解 |
| 后台上传 | 无队列，手动同请求重试 | Android 可用后台同步 | 本次未查证 | 非必需 |
| 主屏常驻与全屏 | 无 manifest、无 apple meta | 可以（manifest display standalone） | 16.4+ 支持主屏 Web App | PWA 可解 |
| 离线 | 无 | Service Worker 可解 | 需 HTTPS | PWA 可解 |
| 推送 | 仅轮询 | iOS 16.4+ 主屏 Web App 支持 Web Push | 需 SW、授权和服务端推送设施 | 非必需 |
| 令牌安全存储 | localStorage | 不能 | — | 原生优势，中期再做 |
| 性能 | 入口 446.5 KB（基线数据，未复测），文本页轻 | 相同 | — | 不是原生理由 |

**建议**：PWA 收尾值得做，时间盒 1–2 周，按以下顺序。① 先确认手机能以 HTTPS 访问 reno（Service Worker 和剪贴板都要求安全上下文，局域网明文下 PWA 不成立；而 TLS 部署强制令牌，会同时打断书签和现有快捷指令文档）。② 最小集：manifest、图标、theme-color、Service Worker 缓存壳与词表、`navigator.share()` 导出、Android share_target。③ 原生范围由此收敛：iOS 只做分享扩展加现场相机/照片留存，其余 WebView 承载；Android 在 PWA 真机验收通过后，原生降为可选。

### F.6 文档漂移补充（第一轮 5 类之外）

| # | 漂移 | 证据 |
|---|---|---|
| 1 | 触控尺寸写"44/36/44×44，桌面 32/36"；实际 41.25/33.75/41.25，桌面 33.75/30，且漏了 `iconSm` 档 | `docs/mobile-h5.md:15` vs `frontend/src/styles/global.css:119-121`、`components/ui/button.tsx:18-24`、`docs/frontend-style-rules.md:23` |
| 2 | `mobile-h5.md` 未收录个人域 6 条路由：显隐规则只列 3 种隐藏情形，页面适配表只有 7 行 | `docs/mobile-h5.md:9-12,19-27` |
| 3 | 快捷指令步骤两份文档矛盾；两处都无令牌头，却与"须开启 auth_token"的准备项冲突 | `README.md:113`、`docs/ios-shortcut.md:8-13,20`、`docs/mobile-h5-checklist.md:28` |
| 4 | "首页批量导入文本框"已改为导入弹窗内的标签；"已实测验证"只测了 douyin 预检 | `docs/收藏夹批量导入.md:43,51`、`features/inbox/import-dialog.tsx:145-153` |
| 5 | 旧数字：主包 386KB、e2e 7 项、pytest 10 项、底导"5 项" | `docs/frontend-testing.md:13,16,17,32`、`docs/mobile-h5-test-report.md:13,22`、`docs/mobile-h5-checklist.md:12` |

### F.7 把 8 个决策题还原成事实题

1. **两端范围**：最近四次去工地，你手机上打开 reno 各做了什么（核对、拍照、查知识、导视频）？
2. **分发方式**：你有没有 Mac 和 Apple 开发者账号？家人手机是否允许安装非商店应用？
3. **WKWebView 过渡**：现在从抖音或 B 站 App 把一个视频弄进 reno，你实际怎么操作、每周几次、卡在哪一步？
4. **KMP**：原生两条线由几个人维护、各投入几个人月？
5. **离线**：工地现场手机能否打开一个普通网页？记录能否等回家 Wi-Fi 再补（现有草稿只保 24 小时）？
6. **`/api/v1`**：除前端外还有谁在调 `/api`（书签、快捷指令、同步节点、脚本），改路径会打断哪些？
7. **后端能力**：家里 PC 是否常开、手机在外能否连上？`/api/videos` 现在实际有多少条？
8. **鉴权**：除你之外谁会用（家人、工长、设计师），只看还是要写？手机走局域网明文还是 HTTPS？

---

## G. 反方 / 红队

### G.1 判定表

| # | 攻击面 | 判定 | 理由与证据 |
|---|---|---|---|
| 1 | 共识 1 契约先冻结 | **有条件成立** | 原则对；"全量 62 条 + 1–2 周"无依据。现场竖切只用约 10 条，现场子集约 21 条。62 条里至少 4 条没有任何 Web 消费者，冻结它们等于凭空写规格。后端 0 个 Pydantic 模型，补 `response_model` 是行为可变的重构，要靠 2.5 小时全量 CI 兜底。`app/personal_authority_api.py:224`、`app/personal_api.py:148,158`、`app/checklist_api.py:53` 在 `frontend/src` 零引用 |
| 2 | 共识 3 Android 先于 iOS | **不成立** | 这是一道被写成共识的事实题。依据"模拟器已存在"是测试环境产物。仓库里所有移动端线索都指向 iOS（`README.md:111-113`、`docs/ios-shortcut.md:1,5`、`features/collect/collect-page.tsx:167,224`）。开发机是 Windows 只说明 iOS 原生在硬件上被阻塞，是可行性约束，不是价值排序 |
| 3 | 共识 4 MVP 不做全量 | **有条件成立** | "不做全量"成立，子集不成立。采集助手是浏览器书签脚本、模型切换和三个管理面板，约 12 条端点、698 行，项目自己在手机底导里排除了它（`root-layout.tsx:45-47`）。收件箱是 500 条上限的视频列表加粘贴导入，现场价值低。另外验收第 5 条要求视频 Range 播放与抽帧，但 M1 范围不含工作台 |
| 4 | 共识 6 测试按端重建 | **有条件成立** | UI 层和平台 API 测试确实要重建，协议层不必。幂等、冲突、回执、版本头可写成与平台无关的场景表加黄金请求响应文件，每端只写一个驱动。Web 端自己也没有运行时契约校验（`frontend/src/lib/api.ts:145` 响应只做 `as T` 断言） |
| 5 | 估算 | **不成立** | 所有周期数字都没有推导和假设，且互相矛盾。同一范围按代码规模反推约 12–19 周，见 G.2 |
| 6 | 被忽略的选项 | 基线缺失 | 壳、PWA、RN/Flutter、"不做原生"都没被当作选项。PWA 在项目里是"可选增强、被推迟"，不是被否决（`docs/mobile-h5.md:36`；`frontend/index.html:1-24` 无 manifest、无 apple-touch-icon） |
| 7 | 被忽略的风险 | 基线缺失，且是最重的一条 | 现场写入在结构上只能打到家庭主实例。PC 休眠或断网时原生端同样写不进去，原生能改善的只有本地排队和照片不丢。`reno/personal.py:51-60,86,145-146,155-158`、`app/personal_api.py:29-32,174-189`、`reno/cli.py:302`、`README.md:127` |
| 8 | §0 标签 | 10 条中 6 条误标 | 见 G.3 |
| 9 | §9 评级 | 4 条失准，至少 8 条缺失 | 见 G.4 |

攻击面 7 展开：云节点对个人域写入一律 403 `PERSONAL_CLOUD_READ_ONLY`，非主实例 403 `READ_ONLY_REPLICA`，回执只能在主实例查询。前端同样只在 local 模式可写（`features/checks/check-item-card.tsx:21`、`features/project/use-receipt-mutation.tsx:60`）。`reno serve` 默认只监听 127.0.0.1。文字草稿寿命 24 小时（`features/checks/use-field-draft.ts:15,41`、`field-draft-indexed-storage.ts:5,92-101`），照片只在页面内存。README 已写明"不承诺照片离线保存或自动补写"。**第一轮 §3.2 要求原生"1:1 复刻"草稿语义，照做会把 24 小时过期和照片丢失一起复刻，这是错误规格。**

### G.2 反方估算（参数化模型，全部 `[推断]`）

假设：一名已熟悉该平台工具链的资深开发；含单元测试与黄金路径测试；不含上架、设计系统移植、后端改动；按仓库现有测试密度（Web 整体 0.52、现场切片 0.81）；周按 5 人日。单位工时：脚手架、签名、密钥库、CI 共 5 人日；协议点每个 1 人日；简单屏 1.5、中等屏 3、复杂屏 5 人日；相机加持久照片发件箱 4 人日；草稿持久化简化 2、完整对等 5 人日。合计乘 1.25 风险系数。维护者若不熟 Kotlin/Swift，再乘 1.5 到 2。

协议点定义：每端必须独立实现并各带测试的横切语义——P1 令牌与 401；P2 读版本头；P3 版本变化 409；P4 写信封；P5 结果未知时保留原信封；P6 回执查询；P7 同 `operation_id` 重放；P8 `REVISION_CONFLICT`；P9 428；P10 主实例类错误码；P11 访问范围准入状态机；P12 multipart 加两个自定义头；P13 附件可读状态；P14 空闲停轮询；P15 草稿持久化；P16 `criteria_snapshot_hash`、作废与 `commit_seq`；P17 Range 媒体；P18 问答与对比会话守卫。

| 档位 | 范围 | 屏数 | 端点 | 协议点 | 反方估算 | 第一轮说法 |
|---|---|---|---|---|---|---|
| 最小竖切 | 登录、清单列表、清单详情加记录表单、相机上传 | 4 | 10（6 读、3 写、1 回执） | 15 | 约 44 人日，约 9 周（不含系统分享接收） | 无对应 |
| 现场子集 | 竖切加新建清单、条目修订、来源列表与编辑、我的装修 | 9 | 21 | 16 | 约 71 人日，约 14 周 | 无对应 |
| 第一轮 MVP | 收件箱、核对、采集、来源、项目，含 Range 媒体 | 约 13 | 约 33 | 17 | 约 76 人日，约 15 周 | 4–6 周 |
| 全量 | 15 路由加约 10 个弹层 | 约 25 | 约 56 | 18 | 约 181 人日，约 8–9 个月 | 3–5 个月 |

周数与月数按假设里的"周 = 5 人日"换算（44÷5≈9、71÷5≈14、76÷5≈15、181÷21.7≈8.3）。初稿写的 7–11 周等区间没有推导，第三轮更正。

竖切的 10 个端点：`capabilities`、`projects/default`、清单列表、清单详情、来源列表、附件文件；建来源、传附件、追加核对记录；回执查询。需移植的协议逻辑约 976 行 TS（`use-personal-project`、`use-receipt-mutation`、`use-personal-draft`、`use-field-draft` 及两个草稿存储文件）。M0 若只冻结竖切子集，用录制式黄金夹具约 3–5 人日；全量 62 条走 Pydantic 约 3–6 周 `[推断]`。

### G.3 第一轮 §0 的标签误用

| 条目 | 原标签 | 实际性质 | 说明 |
|---|---|---|---|
| §0.1 | [事实] | 成立 | 无原生工程属实 |
| §0.2 | [事实] | [决策+判断] | "三线拆分 = …"是方案；"Web 代码无法直接移植"在壳方案下不成立 |
| §0.3 | [事实] | [事实+判断] | 0 个 `response_model` 属实；"否则必然漂移"是预测 |
| §0.4 | [事实] | [事实+判断] | 数字属实；"只需消费 62 条"是范围判断，SPA 实际约 56 条（§3.5 又写 48） |
| §0.5 | [事实] | 过度概括 | 信封只适用于个人域写；导入用 `request_id`、裁决用 `event_id` |
| §0.6 | [事实] | 过度概括 | 读版本头只用于个人域读，且可选 |
| §0.8 | [事实] | 不完整 | 漏掉草稿 24 小时过期与照片仅内存 |
| §1.1 | [事实] | [假设] | "单人/家庭装修者，PC 为主"无仓库证据 |
| §5.3 | 陈述 | 歧义 | "Android 34"是 API 级别，被主持人误读成 34 项（见 §H） |
| §7.8 | 共识 | 单模型自评倾向 | §7 开头说明为角色扮演，不是独立多方共识 |

### G.4 风险评级修正与缺失风险

评级修正：R13 概率应由高降为中（证据停在 2026-11-07，现况 6 绿 1 红，见 §H）。R4 的概率不可评，应改为 `[未验证]`，且其缓解"WKWebView 过渡"与 R5 自相矛盾。R5 应从风险改为决策：未评估壳方案就把它排除了。R1 只在两个原生端都出厂后才是高。R2 在各端手写实现的前提下应为高。R10 应补一句：侧载或 TestFlight 时兼容窗口没有上界。

| ID | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R15 | 现场时 PC 休眠、断网或未监听 LAN，手机读写都不通；镜像只读；草稿 24 小时过期，照片必丢 | 高，结构性 | 高 | 先回答"现场是否需要离线拍照"；任何客户端先做持久发件箱，服务端重放已支持（`reno/personal.py:245-250`） |
| R16 | 单人维护三线，每个功能放大 2–3 倍 | 高 | 高 | 原生只做竖切，其余留 H5 |
| R17 | CI 全量 2.5 小时，单进程无分片无超时；单个用例 6–7 分钟、单文件超 35 分钟（`HANDOFF.md:45,82`） | 已发生 | 中 | 产品面 27 文件快门禁，全量夜间跑；契约测试独立快 job |
| R18 | 原生端无法强制升级，服务端须长期兼容首个出厂协议；上架则叠加审核尾延迟 `[未验证]` | 高 | 高 | 黄金契约即兼容下限，首个出厂构建永久进回归 |
| R19 | 家庭多人共用单令牌，无写入归属；同条目并发必 409，每端都要做冲突 UI | 中 | 中 | MVP 约定一人一条目，冲突 UI 列入验收 |
| R20 | iPhone 默认 HEIC，服务端 415 拒绝（`reno/personal_attachments.py:396-397`） | iOS 必然 | 中 | 客户端转 JPEG；H5 路径需真机确认 `[推断]` |
| R21 | 现场功能默认关闭，前提可能不成立 | 见 §H | 高 | 在真实实例查 `/api/capabilities` |
| R22 | 开发机是 Windows，iOS 线需要 Mac 与开发者账号 | `[未验证]` | 高 | 作为事实题先确认 |

### G.5 最可能的失败原因

在主力机型号、有无 Mac、现场是否真需要离线拍照这三个事实都没确认，且唯一维护者已被未闭合工程项占满的前提下，把一个约两周就能在 Web 上验证的假设（照片离线发件箱）直接升级成以月计的双端原生工程，结果新线还没出可用的竖切，后端与 Web 的积压同时回来，三线一起停摆。

支撑：① 维护者余量已尽（`HANDOFF.md:9,101`：切主、可撤销分享、生产云验收仍未完成）；② 投入产出错位——原生解决不了"PC 不在线"，它多出来的只有桌面图标、相机手感和照片持久化，而后者在 Web 上也能做；③ 排期与排序都没有推导。

---

## H. 主持人抽检、更正与裁决

### H.1 主持人自己做的核对（命令级）

- **计数**：`find tests -name 'test_*.py'` = 430（全部 git 跟踪）；`grep -rhoE "^\s*(async )?def test_"` = 5,923（`4fc0133`；CI 修复提交 `267cbf4` 起 5,924）；Vitest `*.test.ts(x)` = 42；Playwright `*.spec.ts` = 19。
- **CI**：`gh run list` 最近 12 次运行。2026-12-01 五次全部 failure（`4fc0133` / `ba5d756` / `06754d9` / `2d7100f` / `093fe87`）；上一次全绿是 2026-11-29 run 46295713725（`13c996b`）。HEAD run 46556133858 的 7 个 job = 6 绿 + backend 红；`--log-failed` 显示 13,175 passed / 2,352 skipped / 1 failed，8,938.39 秒。
- **配置键名**（只查存在性，未读任何值）：`personal_features_enabled`、`field_checks_enabled` 存在；`auth_token`、`sync_token`、`node_role`、`web_ui` 不存在 → 默认 `node_role=all`、`/api` 不设防，与第一轮推断一致。
- `.gitignore` 只忽略 `data/`、`media/` 等，**没有 `debug/` 规则**。

### H.2 关键结论抽检（6 条，全部命中）

| 结论 | 抽检位置 | 结果 |
|---|---|---|
| cloud 节点个人域写 403 | `reno/personal.py:146,158` | 命中 |
| 默认 bind `127.0.0.1`，`access_log` 未关 | `reno/cli.py:302,939` | 命中 |
| 草稿 24 小时 / 512 KiB | `frontend/src/features/checks/use-field-draft.ts:14-15` | 命中 |
| 照片仅在内存 | `frontend/src/features/sources/attachment-uploader.tsx:12`（文案"文件仅在内存保留"） | 命中 |
| HEIC → 415 | `reno/personal_attachments.py:21,179,396-397` | 命中 |
| 底导隐藏规则只匹配三种情况 | `frontend/src/app/root-layout.tsx:187-190` | 命中 |

### H.3 主持人自身的更正

主持人在派发时把第一轮 §5.3 的"Android 34 模拟器"读成了"H5 在模拟器上通过 34 项测试"，并写进了给 Android 与红队角色的种子事实。红队独立发现并纠正；主持人随即向仍在运行的两个角色发出更正。正解：**API 级别 34（Android 14）的模拟器上的若干轮手工演练，实体手机仍待验**。本文档与修订版正文一律按正解表述。

### H.4 角色间分歧与裁决

| 分歧 | 各方立场 | 裁决 |
|---|---|---|
| **4 MiB 上限是否放开** | 后端：不动（持锁时长、内存 × 并发）；Android：约十行改成流式，且 Media3 首开不发 Range、只有拖动才撞上限 | 主持人读了 `app/storage_response.py` 与 `tests/test_storage_response.py`：无 Range 的 200 路径**已经是**"校验后把已打开的文件对象交给响应、释放保护后再流式发送"；Range 路径则有意在保护内把 ≤4 MiB 读完再返回（`test_explicit_start_response_has_exact_four_mib_window`、`test_large_suffix_is_bounded_and_range_owns_bytes_before_unlock` 把它钉死），但代码与测试都没有写理由。Android 的改法在技术上成立（`OpenFileResponse` 已支持 `start`/`length`/`status_code`），后端的顾虑可由同样走流式消除；**但这是对有意设计的变更，需要作者确认意图**（可能是为了限制播放器频繁 seek 造成的长寿命句柄）。→ 先实测（API 34 模拟器 + >8 MiB 真实文件，拖过后是否停播），有问题再改；ETag / If-Range / HEAD 与帧缓存头无论如何先做。 |
| **"Android 先于 iOS"** | Android 工程师：同意（Windows 开发机可原生构建）；iOS 工程师、红队：不成立（是事实题，依据与共识 8 自相矛盾） | 两方都对，但说的是两件事：**可行性**上，Android 是当前开发机唯一可原生构建的平台；**价值排序**取决于主力机平台。（第三轮更正：结论只到"端序撤销"为止，不应再写成"主力机平台先做"；iOS 的云构建绕行路线见 C.7。）评审团无法替用户回答 → 改写为事实题（正文 §10 的 F1/F2）。分歧本身证明它不是共识。 |
| **WebView 承载其余页面算不算正式方案** | 产品、红队、iOS、安全：可以（加载后端同源 URL，作为过渡）；Android：只做过渡件，拿不到相机、令牌安全存储、下载、打印 | 收敛为路线 B，并明确标注：WebView 页面**继承 H5 的全部限制**，是过渡而非承诺；何时原生化由使用数据决定。自定义 scheme 的壳不做（预计撞 CORS `[未验证]`）。 |
| **离线** | 产品、红队：拓扑问题优先；Android：只做"待上传照片"和"未确认写"两级队列 | 一致：不做通用离线同步；"持久发件箱"就是这两级队列。第三轮补成立边界：发件箱只覆盖短暂断网，前提是现场时段主实例可达；PC 长期不在线时队列只增不排、PATCH 重发必 409，冷启动离线读不可用。 |
| **估算** | 红队：竖切 44 人日、现场子集 71；iOS：现场子集 50–67；Android：现场 MVP 50–65 | 三个独立模型在"现场子集 50–70 人日"上收敛；第一轮"4–6 周"只在剔除测试、分享与上传队列后成立。（第三轮更正：iOS 的 C.6 分项相加是 49–64；三者是同锚点、同假设、范围不完全相同的**相关样本**，不是独立收敛，只说明数量级一致。） |
| **契约手段** | 后端：TS 类型 + 黄金样例；红队：录制式黄金夹具；QA：`contracts/` 目录设计；Android：同一 spec 生成两端 DTO | 一致：以录制式黄金样例为契约源；"生成 DTO"是后续可选项，不是前置。 |

### H.5 CI 修复记录

- **复现**：本机 PATH 上有 nginx 1.26.3 与 openssl，集成测试不必跳过。同进程先跑 `tests/test_sync_client_transport.py::test_configured_private_dns_is_allowed_and_preserves_original_tls_hostname`（把缓存焐热），再跑 `tests/test_sync_proxy.py::test_tls_client_verifies_certificate_and_nginx_forwards_https` → 1 failed（7.57 秒），失败签名与 CI 完全一致。
- **证伪旧代码**：对 `git show HEAD:reno/sync_client_transport.py` 取出的旧模块做"换 CA 路径后是否返回新上下文"→ `False`（返回陈旧上下文），说明新增的回归测试对旧代码必红。
- **修复**：`reno/sync_client_transport.py` 的 `_client_ssl_context()` 缓存键改为 CA 路径（`(cafile, context)` 单槽；生产环境路径恒定，仍只建一次）；`tests/test_sync_client_transport.py` 新增 `test_client_tls_context_follows_a_changed_certifi_bundle`（不依赖 nginx，各平台都能跑）。
- **验证**：`tests/test_sync_client_transport.py` 16 passed（7.49 秒）；原始复现对 2 passed（7.73 秒）；39 个同步客户端相关测试文件单进程回归：1083 passed / 16 skipped / 10 errors。10 个 error 全部在 `tests/test_home_legacy_pending_dependencies17.py` 的 setup 阶段（`Unexpected physical network or model call in the isolated mapped producer`）；用去掉修复的 HEAD 版本做对照，同样 10 个 error，说明是本机既有环境问题、与本改动无关（推断依据：此前 CI 全量只挂另一个文件里的 1 个用例）。
- **事故与恢复**：做"带/不带修复"对照的脚本先删了暂存目录，再执行 EXIT trap 里的还原，导致工作区的 `reno/sync_client_transport.py` 被留成 HEAD 旧版本（测试文件未受影响）。发现后重新应用修复，复验 `tests/test_sync_client_transport.py` + 原始复现用例 = 17 passed（11.89 秒），并确认 `git diff` 两个文件齐全后才提交。
- **提交**：`267cbf4`（`fix(sync): key the shared TLS context cache by CA bundle`，已推送 main）；CI：修复提交触发的 run 46591075781 已于 2026-12-01 09:01 UTC 全绿（7/7 job；backend 全量 pytest 13,177 passed / 2,352 skipped / 0 failed，8,895.99 秒，job 用时 2 小时 30 分）。。
- **未做**：未在 WSL/Linux 本机复跑（Windows + nginx 已能真实复现）；未在本机跑全量 1.55 万用例。两项都由 CI 覆盖：run 46591075781 全绿，backend 13,177 passed / 2,352 skipped（比修复前多出的 2 个通过 = 原先挂掉的 1 个 + 新增的回归测试 1 个）。

### H.6 本轮没有做的事

- 未启动 `reno serve`、未对运行中的实例抓包；所有运行行为来自源码、CI 日志与上述定向测试。
- 未在真机或模拟器上验证任何 iOS/Android 行为；平台规则来自官方文档，标 `[未验证]` 的条目未取到原文。
- 未读取 `config.local.json` 的任何值。
- 除 CI 修复的两个文件外未修改任何代码；未改 `data/`、`media/`、`frontend/dist/`。

### H.7 第三轮：事实核对与红队复审（针对第二轮修订稿）

修订稿完成后，交两个新的只读 agent 复核：一个逐条回源核对引用与陈述，一个专挑标签误用、无推导的数字与被略过的取舍。主持人把每条意见回到源码复核后再处置。

**事实核对：提出 7 处更正，采纳 6 处**

| # | 修订稿原文 | 实际 | 证据 | 处置 |
|---|---|---|---|---|
| 1 | `/api/import` 单次最多 200 条 URL | 200 条上限在 `/api/import-batch`；`/api/import` 是单条 | `app/api.py:144,188-221` | 已改（正文 §2.3） |
| 2 | 所有 `/api` 路径都接受查询串令牌 | 只有走共享令牌门的 62 条；`/api/sync/*` 17 条先过同步门就返回了 | `app/main.py:127-148` | 已改（正文 §2.3） |
| 3 | `mobile-h5.md:11` 把显隐规则写反（代码是隐藏 `/ask`） | 该文档对 `/ask` 的描述与代码一致；写错的是把收件箱 `/` 列进"不显示底导" | `docs/mobile-h5.md:11` vs `frontend/src/app/root-layout.tsx:186-190` | 已改（正文 §5.4） |
| 4 | 候选包 299 份生产输入 | 301 份（闸门 301/301） | `docs/HANDOFF.md:28` | 已改（正文 §5.5） |
| 5 | Vitest 分项 features 32 / lib 6 | 核对员称 features 31 / lib 7 | 主持人按 `git ls-files` 目录归类：app 1、components 2、features 32、lib 6、mocks 1，合计 42 | **不采纳**，原文正确 |
| 6 | `personalKeys` 8 组前缀 | 9 个键（含根前缀 `all`） | `frontend/src/lib/personal-api.ts:77-82` | 已改（正文 §3.2） |
| 7 | `/api/sync-status` 恢复中才 3s | 同步活跃时也 3s（home：pulling/pushing/uploading 等；cloud：队列非空） | `frontend/src/lib/sync-api.ts:55-62` | 已改（正文 §2.5） |

另按复核更新的计数：`reno/` 262 个 `.py` / 129,596 非空行（原写 260 / 129,492）；测试函数 5,923（`4fc0133`）→ 5,924（含本次新增）；附录 A 是 86 行（正文误写 85）。

**一致性修正**：正文"四套写协议"与 §4.2 的 6 行表对不上（原 §0 把预算算进四套、漏了附件请求头）——统一为四套幂等机制 + 预算无幂等键；"协议层 1,856 行"与"移植范围 976 行"口径不同——前者是 `lib/` 全部，后者是竖切涉及的协议文件；两处"1 条失败"（known-failures 的 scheduler2 与 CI 的 sync_proxy）加了交叉说明；表内两处未转义的管道符已转义；R13 的"15 个 e2e 缺席"与正文"19 个只跑 4 个"统一。

**主持人自己的一处新发现**：附件端点的处理函数有 HEAD 分支，但路由只注册 GET；用 FastAPI 0.141.1 做最小样例实测，GET 路由的 HEAD 请求返回 405，**HEAD 分支不可达**。正文 §2.4 原写"206/416 + HEAD"，已改；"补 HEAD"的建议对视频和附件都成立（显式注册）。

**红队复审：采纳的意见与处置**

| 意见 | 处置 |
|---|---|
| 路线 B 在事实未知时不该标"推荐"；B 包含 A，P0 就是 A 的主体；"发件箱 2–4 人日""E × 0.6"无出处 | 正文 §8.2 去掉"推荐"，改为"现在做 P0，P0 后按 F1×F2 四格表定"；两处无出处的数字已删或标 `[估算]` |
| 共识 3 应撤销端序结论，"主力机平台先做"仍是越位 | 正文 §7.2 第 3 行改写；§8.1 图同步 |
| 分歧 4 只在"PC 常开、工地弱网"下成立；没有离线读的工作项 | 正文 §7.3 第 4 行、R15、§10 第 5 条补成立边界；E.6 加发件箱边界验收项 |
| 共识 4 与 M2 自相矛盾；"必须原生三项"不是共识 | 正文 §7.2 第 4 行按 M2 改回；§7.4 第 4 条改写，硬需求只留 iOS 分享接收 |
| "三模型收敛"是相关样本；iOS 分项合计 49–64 而非 50–67；"7–11 周"无推导；竖切 44 不含分享接收而 M1 含 | 正文 §7.4 第 6 条、§8.5 与本册 G.2 表、C.1/C.6、H.4 全部改述；周数按 5 人日/周重算 |
| F3 一分钟就能查，不该占"前置事实"；缺熟练度、每周人日、优先级 | 正文 §10 换成"PC 常开？工地联网？今天真机怎么连"，并补三个工期输入 |
| 默认值第 1 条越位、第 8 条把 `tailscale serve` 捆进整包、第 6 条的"版本头"现状不存在 | 正文 §10 引言声明"默认值不是整包"；第 1 条改"先做 P0"；第 8 条拆三步并注明 `tailscale serve` 须单独同意、先令牌化采集入口再开 `auth_token`；第 6 条注明版本头需新增 |
| 标签误用：LAN/Tailscale 是文档记载；HEIC"必然"是条件必然；"12 个 e2e 只要基础夹具"是推断；"移动线索指向 iOS"是推断；自定义 scheme 撞 CORS 未验证；`tailscale serve` 是推断；"按使用情况扩页"没有埋点；"34 条"与红队 21 条不一致 | 逐处改标签；"34 条"改为"21–34 条，口径不同、都未列名" `[估算]`；新增 `[文档记载]` 口径 |
| 取舍损失：现场拍照 9 步、TestFlight 90 天与 Beta 审核、无 Mac 构建路线没进正文 | 正文 §8.3 加第 8 项；§10 第 2 条补 TestFlight/Ad Hoc 约束并新增 R24；F2 与 §7.2 补三条云构建路线 |
| E.6 留着"206 拼接"、缺写路径的 409/503；R19 丢了"冲突 UI 列入验收"；5 台矩阵对单人内部分发门槛错配 | E.6 第 4、6 条已改；正文 R19 与 §8.6 第 4 条补回；矩阵改为"最低 2 台、发布前 5 台" |

**仍未闭合**：端序、离线范围、`tailscale serve`、4 MiB 上限的原始意图——都等用户回答或作者确认，评审团不替答。
---
