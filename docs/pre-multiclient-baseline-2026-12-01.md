# reno 三线客户端改造前基线（评审修订版 · 第三轮）

> **用途**：客户端拆分为「Web（PC/移动）+ iOS + Android」三条线之前的**现状冻结与评审资料**，供拍板、排期、风险登记和原生开发交接使用。
> **基线**：代码基线 `git HEAD = 4fc0133`（2026-12-01 09:47 +0800）。评审期间另提交 1 个 CI 修复 `267cbf4`（只改 `reno/sync_client_transport.py` 的 SSL 上下文缓存与一条测试，不影响 API 面，见 §5.2）。文中计数已在该提交上复核，与 `4fc0133` 的差异只有测试函数多 1 个。
> **方法**：三轮。第一轮 = 静态阅读 + 3 个只读子代理调研。第二轮 = 7 个**相互独立**的评审 agent 并行核查（后端契约 / Android / iOS / 安全鉴权 / QA·CI / 产品 / 红队），每条意见带 `路径:行号` 证据，主持人抽检关键结论后收敛。第三轮 = 对第二轮修订稿做**事实核对**（逐条回源）与**红队复审**（专挑标签误用、无推导的数字、被略过的取舍），主持人逐条回到源码复核后处置：提出的 7 处事实更正采纳 6 处、1 处复核后不采纳，明细见证据册 §H.7。各角色的更正表、明细表与证据见 `docs/pre-multiclient-review-2026-12-01.md`（下称"证据册"）。
> **口径**：`[事实]` 可直接从文件/命令确认；`[文档记载]` 只是仓库文档这么写、未在运行时验证；`[推断]` 由事实推导但未实测；`[估算]` 参数化模型、低置信；`[假设]` 待用户确认；`[未验证]` 仓库与文档内无证据。文中所有"建议"均为评审意见，不是已定决策。
> **注意**：`config.local.json` 含密钥，本文件只记录键名是否存在，不含任何值。
> **第二轮改了什么**：更正事实错误近 40 处；**推翻 1 条共识**（"Android 先于 iOS"）、修订 5 条；把 8 个决策题还原为"事实题 + 推荐默认值"；新增"节点拓扑决定离线"这条结构性约束、路线选项对比、参数化工作量模型、PR 级回归分层、8 条新风险；补入第一轮完全遗漏的事实：iPhone 相机 HEIC → 415、Safari `isComposing` 守卫不可靠、classic 页面绕过令牌门、访问日志明文落令牌、写协议其实是四套、读版本头其实是可选。
> **第三轮改了什么**：更正事实 6 处，另修计数、口径与表格转义 10 余处；**撤销两个结论**（"路线 B 推荐"与"主力机平台先做"），改为"先做平台无关的 P0，事实答清后按四格表定端序"；把估算的"三模型收敛"改述为相关样本（约 50–71 人日/端，不熟平台 ×1.5–2）；给"离线"结论补上成立边界（发件箱只覆盖短暂断网）；3 条默认值降级或拆分（先 P0；`tailscale serve` 须你单独同意；通用版本头尚不存在）；修掉 10 余处标签误用；补入附件 HEAD 不可达（实测）、现场拍照 9 步流程、iOS 分发的持续成本与无 Mac 构建路线。

---

## 0. 决策摘要（修订后的 10 条）

1. **现状**：单一 React SPA（15 条路由）+ 单一 FastAPI 后端，**没有任何原生工程**。路由 86 条 = 79 `/api` + 6 classic + 1 SPA，但这是两种 UI 模式的**并集**（react 模式 80 条、classic 模式 85 条）。`[事实]`
2. **三条线共享的是 HTTP 契约**；在"混合"路线下 Web 页面可以直接复用，"Web 代码无法移植"只在全原生路线下成立。`[决策已定 + 判断]`
3. **共享契约没有机器可读定义**：后端 0 个 Pydantic `response_model`、请求体裸 `dict`；前端对响应也只做 `as T` 断言、无运行时校验。`[事实]` "不先固化就会漂移"是预测。`[推断]`
4. **后端是重资产**：`reno/` 262 模块 / 约 13 万行（129,596 非空行）；SQLite schema v17。客户端面 62 条路由里 SPA 实际消费约 56 条 `[估算]`；**现场竖切只需约 10 条**（已列名），现场子集约 21–34 条（红队 21、后端 34，口径不同、都未列名）`[估算]`。`[事实+估算]`
5. **写协议有四套幂等机制，外加一处没有幂等键**：个人域 `operation_id` 信封（必填、整信封哈希、重放原响应）、附件 `X-Operation-Id` 请求头（必填）、导入/任务 `request_id`（**可选**）、裁决 `event_id`（**可选**）；预算只有 CAS 修订号、没有幂等键。可选的两套不带键重试 = 重复写。`[事实]`
6. **读版本头是可选的**：`X-Reno-Personal-Read-Version` 缺头即读最新，只有 cloud 节点比较、不一致 409。`[事实]`
7. **鉴权 fail-open 且有旁路**：`auth_token` 为空则 `/api` 不设防（本机配置无此键）；classic 页面不经令牌门；`?token=` 媒体令牌随访问日志明文落盘；空令牌时 `/api/ask` 限流可伪造绕过。`[事实]`
8. **没有离线协议，而且"离线"首先是拓扑问题**：个人域写只能打到 home/all 主实例，cloud 节点一律 403、切主未实现、服务默认只监听 `127.0.0.1` → 家庭 PC 离线时任何客户端都写不进去。H5 文字草稿只保 24 小时，照片字节只在内存。`[事实]`
9. **测试资产全在 Web/Python 侧**：pytest 430 个文件、5,923 个测试函数（`4fc0133`；CI 修复后 5,924）、CI 收集约 1.55 万条、后端 job 单次 2.5 小时；Vitest 42 文件（最新 348 项）；Playwright 19 个 spec（CI 只跑 4 个）。原生侧从零。`[事实]`
10. **三大风险（修订）**：① 三个事实（主力机平台、有无 Mac、现场是否需要离线拍照）未确认就把一个两周内可在 Web 上验证的假设升级成以月计的双端原生工程；② 现场在线假设不成立，而草稿 24 小时过期、照片不持久被当成"必须 1:1 复刻"的规格；③ CI 全量 2.5 小时、无 PR 级门禁、已出现顺序敏感失败。`[判断]`

---

## 1. 项目全景

### 1.1 产品与运行形态

- **产品**：reno · 装修知识工作台。把 B 站/抖音装修视频转成可追溯的结构化原子知识，支持检索、问答、对比、争议复核、决策卡、现场核对清单与报告。`[事实]`
- **用户**：单人/家庭装修者，PC 为主、手机在工地现场为辅。`[假设]`（第一轮标为 [事实]，但仓库内没有使用数据佐证；需用户确认）
- **运行形态**：设计上由一台 PC 常驻 `python -m reno serve`（默认 `127.0.0.1:8765`，`reno/cli.py:302`；PC 是否真的常开待确认，见 §10 F3），FastAPI 同源托管 SPA 与 `/api`；手机通过 LAN/Tailscale 浏览器访问 `[文档记载]`。仓库文档里的 Tailscale 只是明文 HTTP 的连通手段（`README.md:113`、`docs/ios-shortcut.md:5,10`），没有用到 `tailscale serve`/`cert`。`[事实]`
- **无云依赖**：LLM/ASR/OCR/VLM 由本机调用外部 provider（GLM 系），前端零 CDN、零远程字体。`[事实]`

### 1.2 仓库结构

| 目录 | 内容 | 规模 |
|---|---|---|
| `reno/` | Python 包：ingest→media→asr→ocr→vlm→atomize 流水线、judge、FTS、report、storage/sync/recovery | 262 个 `.py` / 129,596 非空行 |
| `app/` | FastAPI：11 个 API 模块 + SPA 托管 + classic 模板 | 24 文件 |
| `frontend/` | React 19 SPA（Web 与移动 H5 共用） | 138 文件（136 个 ts/tsx/css）/ 14,768 行；dist 49 文件 / 0.96 MB |
| `tests/` | pytest 套件（含 fixtures 与同步/权威子系统测试） | 430 个 `test_*.py`；目录 42.7 MB |
| `docs/` | 现行规范 + 历史交接 + 设计文档 + 截图 | 顶层 26 文件；`plans/` 142；`engineering-snapshots/` 95；截图 19 |
| `scripts/` | 验收夹具、候选包、冒烟、隔离场景脚本 | 155 个跟踪文件 |
| `deploy/` | nginx 反代、TLS、一键部署脚本 | 4 文件 |
| `worker/` | 后台任务入口 | — |

### 1.3 技术栈

| 层 | 选型 | 版本/说明 |
|---|---|---|
| 前端 | React 19.3 + TypeScript 5.9 + Vite 7.3 | 构建 target `es2022`（`frontend/vite.config.ts:24`） |
| 样式 | Tailwind CSS 4.3（CSS-first，无 config 文件） | tokens 在 `frontend/src/styles/global.css` |
| 路由 | React Router 7 Data Mode | 15 条路由全部 `lazy()`（`frontend/src/app/router.tsx:23`） |
| 服务端状态 | TanStack Query 5 | 自适应轮询；`frontend/src/lib/queries.ts` |
| 页面状态 | Zustand 5 | 仅工作台等页面级 store |
| 组件 | 自写 6 个 `ui/` + 11 个 `shared/`，Radix Dialog | 无第三方设计系统包 |
| 后端 | Python 3.12 + FastAPI 0.141 + SQLite(FTS5) | `app/main.py` |
| 流水线 | ffmpeg/抽帧、ASR、OCR、VLM、GLM 原子化 | `reno/` |
| 测试 | Vitest 3 + Testing Library + MSW 2 + Playwright 1.63 | CI 见 §5 |

### 1.4 节点拓扑与功能开关（第二轮新增）

| 项 | 现状 | 位置 |
|---|---|---|
| `node_role` | 取值 `all` / `home` / `cloud`，默认 `all`；本机配置无此键 | `reno/config.py:57,102-103` |
| 个人域写 | 只有 home/all 主实例可写；cloud 节点在解析请求体之前即 403 `PERSONAL_CLOUD_READ_ONLY`；非主实例 403 `READ_ONLY_REPLICA` | `reno/personal.py:146,155-158` |
| 切主 | 尚未实现 | `docs/sync-plan.md:255,292`、`docs/deploy.md:208` |
| `/api/capabilities` | `personal_read` / `personal_write` / `personal_upload` / `field_checks*` / `node_role` / `instance_id` 等，客户端据此启用功能 | `reno/personal.py:50-115` |
| `personal_features_enabled` | 默认 `False`；本机配置**有此键**（值未读） | `reno/config.py:81` |
| `field_checks_enabled` | 默认 `False`；本机配置**有此键**（值未读） | `reno/config.py:88` |
| 服务进程 | 单进程、单 worker 守护线程；个人域写靠 `BEGIN IMMEDIATE` + `revision` CAS 串行化 | `reno/cli.py:927-944`、`reno/worker.py:274-290` |

**含义**：手机在外要写现场记录，只能直连主实例；走云端镜像一律只读。原生 App、PWA、WebView 壳在这一点上没有差别。`[事实]`

---

## 2. 后端与 API 基线

### 2.1 服务拓扑

```
手机浏览器 / PC 浏览器 ──HTTP──▶ FastAPI :8765
                                   ├─ SPA 静态托管（frontend/dist，auto 回退 classic）
                                   ├─ /api/*（JSON；可选 token 门）
                                   ├─ /api/sync/*（服务端到服务端，X-Sync-Token）
                                   ├─ SQLite（data/reno.db，FTS5）
                                   ├─ media/（原片/音频/帧）+ frame_cache
                                   └─ worker（导入/处理/judge/report 队列）
```

- 启动：`python -m reno serve`；`web_ui` 可切 `auto/react/classic`（`app/main.py:160`）。`[事实]`
- SPA 承载：`/assets` 挂载 + catch-all 返回 `index.html`；`/api/*` 未命中返回 JSON 404，带扩展名的缺失静态文件 404。`[事实]`
- 页面路由（classic 回滚 UI）：`/`、`/videos/{id}`、`/conflicts`、`/search`、`/reports`、`/collect` 共 6 条（`app/pages.py`）。`[事实]`
- **86 是并集**：react 模式不挂 `pages.py`，实际注册 80 条；classic 模式无 SPA 兜底，85 条。`app/main.py:174-197` `[事实]`

### 2.2 路由总量与分层

| 模块 | 装饰器数 | 前缀 | 面向 |
|---|---|---|---|
| `api.py` | 19 | `/api` | 客户端 |
| `task_api.py` | 7 | `/api` | 客户端 |
| `budget_api.py` | 4 | `/api` | 客户端 |
| `checklist_api.py` | 8 | `/api` | 客户端 |
| `personal_api.py` | 20 | `/api` | 客户端 |
| `personal_authority_api.py` | 1 | `/api/personal/authority` | 客户端（Web 前端并不消费） |
| `reconciliation_api.py` | 2 | `/api` | 客户端 |
| `sync_api.py` | 14（13 × `/api/sync/*` + 1 × `/api/sync-status`） | `/api` | 同步令牌 / 共享令牌 |
| `personal_mirror_api.py` | 4 | `/api/sync/personal-mirror` | **服务端到服务端** |
| `pages.py` | 6 | 无前缀 | classic 页面（非原生，不过令牌门） |
| `main.py` | 1 | 无前缀 | SPA catch-all |
| **合计** | **86（并集）** | | 79 条 `/api`：62 条共享令牌 + 17 条同步令牌；SPA 实际消费约 56 条 `[估算]` |

完整路径表见附录 A（第二轮逐条比对 86 条，无错）。`/api/sync-status` 刻意不落在 `/api/sync/` 下，走共享令牌门，由采集页消费：home/all 节点只回状态布尔与错误码；cloud 节点会回同步队列，队列项含已排队导入的 `source_host` 与 `source_path[:512]`（`reno/sync_queue.py:542-555`）。它是运维状态面板，原生 MVP 不需要。`[事实]`

### 2.3 鉴权与安全

| 项 | 事实 | 位置 |
|---|---|---|
| 共享令牌（可选） | `auth_token`，头 `X-Reno-Token` 或查询 `?token=`（**走共享令牌门的 62 条 `/api` 路径都接受查询串，不限媒体**；`/api/sync/*` 17 条先过同步门，不接受 `?token=`）；为空则 `/api` 完全不设防（fail-open）；本机配置无此键 | `app/main.py:127-148` |
| classic 页面 | 6 条 classic 页面不在 `/api` 下，**不经令牌门**，服务端直读库渲染；只含公开语料与报告，不含个人域 | `app/main.py:139,196-197`、`app/pages.py:21-115` |
| `/openapi.json` | `docs_url/redoc_url` 已关，但 `openapi_url` 留默认；不在 `/api` 下 → **不过令牌门**；因无模型，内容近乎空壳 | `app/main.py:25,139` |
| 访问日志 | `reno serve` 未关 uvicorn `access_log`，日志行含完整查询串 → 媒体 `?token=` 每次请求明文落盘；nginx 部署模板已关 | `reno/cli.py:939`、`deploy/nginx-reno.conf:10,26` |
| 401 行为 | `{"detail":"unauthorized"}`，**无 `code`、无 `WWW-Authenticate`**；前端触发令牌输入门并 reload | `app/main.py:146-148`、`frontend/src/lib/api.ts:90` |
| 同步令牌 | `X-Sync-Token`，**仅头**、fail-closed；要求 `node_role=cloud` + HTTPS；支持 `sync_previous_token` 轮换宽限 | `reno/sync_access.py:82-107` |
| 个人读版本 | **可选**头：缺头读最新，仅在头存在且与当前版本不等时 409 `PERSONAL_MIRROR_READ_VERSION_CHANGED`；非 cloud 节点不读该头 | `app/personal_read_api.py:52-57`、`reno/personal_mirror_read.py:289` |
| CORS | 默认仅 `douyin.com` / `space.bilibili.com`（无 `www.bilibili.com`），`allow_methods=["POST"]`、无 credentials；**只服务书签脚本**，而书签的 fetch 不带令牌 → 配置 `auth_token` 后必然 401 | `app/main.py:84-89`、`frontend/src/features/collect/collect-page.tsx:22-31` |
| 明文 HTTP | LAN 场景默认 `http://IP:8765`；公网部署另有 nginx/TLS（要求非空 `auth_token`） | `deploy/nginx-reno.conf`、`deploy/deploy_support.py:171-175` |
| 限流 | **仅 `/api/ask`**，桶键取自客户端自报的令牌 → 空令牌时轮换头值即可绕过；nginx 层 `limit_req`（`burst=20 nodelay`）只作用于 `/api/sync/` 区 | `app/api.py:284-301,321-323`、`deploy/deploy_support.py:87` |
| 昂贵/敏感端点 | `/api/import` 单条、`/api/import-batch` 单次最多 200 条 URL（超出部分静默丢弃）并触发全流水线外部 LLM，家庭节点只校验 http(s)、无域名白名单；`/api/config/model`、`/api/config/budget`、`/api/budget/home/*` 能改模型、改预算、恢复付费任务——空令牌时对所有能到达端口者开放 | `app/api.py:144,188-221,489`、`reno/import_tasks.py:32-43`、`app/budget_api.py:160-199` |
| 缺失 | 无 Bearer、无用户/设备、无令牌过期/刷新/吊销、无 HSTS/CSP；`json_body` 不校验请求 Content-Type | `app/api.py:19-28` |

**LAN 多设备接入后最危险的三件事**（按可利用性，证据册 D.3）：① 费用滥用；② 个人域数据（来源、现场照片、清单、决策卡）；③ 任意 URL 下载。

### 2.4 媒体接口

| 接口 | 行为 | 客户端要点 |
|---|---|---|
| `GET /api/video/{id}/file` | 单区间 Range/206，多区间 416；**Range 请求单次响应上限 4 MiB**，无 Range 头则 200 整文件流式；只注册 GET、**无 HEAD**；**无 ETag/Last-Modified/Cache-Control**；`Content-Type` 固定 `video/mp4`（下载侧却用 `bv*` 任意编码，`reno/ingest.py:225-231`）；文件身份变化 → 409。`app/storage_response.py:16,45,75-109` | 播放器（Media3）首开不发 Range、走不限长 200 流；**只有拖动到缓冲外才发 `bytes=N-` 并撞 4 MiB 上限**，此后停播/报错/自动续载取决于 `Mp4Extractor` `[未验证]`；moov 在文件尾或本身 >4 MiB 时更早撞上限；断点续传缺 validator；iOS 编解码兼容 `[未验证]` |
| `GET /api/frame/{id}/{ms}` | 实时抽帧，整块 `image/jpeg`；**不支持 Range、无缓存头**；ms 被 clamp 到 `duration-200`；服务端磁盘 LRU（默认 512 MiB/≤10k 条）；失败返回 400 `FRAME_CACHE_INVALID_ARGUMENT` / 503 `FRAME_CACHE_*` / 507 `FRAME_CACHE_INDEX_FULL` | 证据跳转依赖；需容忍 503 并重试；客户端可按 `frame/{video_id}/{ms}` 做磁盘缓存（**排除 `?token=`**，否则令牌轮换即失效） |
| `GET /api/attachments/{id}/file` | `ETag`（附件 sha256）+ `If-Range`（不匹配回退 200）+ 206/416；处理函数里有 HEAD 分支，但路由只注册 GET——FastAPI 0.141 最小样例实测 GET 路由的 HEAD 返回 405，**该分支不可达** `[实测+推断]`；`private,no-store`、`nosniff`、`Content-Disposition` | 业务附件可条件请求/断点续传；请求走请求头 + `fetch` blob，不用查询串令牌 |
| 鉴权 | 只有视频与帧两类 URL 由前端拼 `?token=` | 原生客户端应只用 `X-Reno-Token` 请求头（服务端全 `/api` 接受），避免令牌进日志 |

**4 MiB 上限该不该动（角色间分歧，主持人裁决）**：无 Range 的 200 路径**已经是**"校验后把已打开的文件对象交给响应、释放保护后再流式发送"；Range 路径则有意在保护内把 ≤4 MiB 读完再返回（`tests/test_storage_response.py:68-85` 的两条测试把它钉死），但代码与测试都没有写理由。把它改成流式在技术上只需几行（`OpenFileResponse` 已支持 `start`/`length`/`status_code`），但这是**对有意设计的变更，需要作者确认意图**。建议顺序：先在 API 34 模拟器用 >8 MiB 真实文件实测拖过后是否停播；有问题再改；ETag / If-Range / HEAD 与帧缓存头无论如何先做。详见证据册 §H.4。

### 2.5 轮询与实时性（无 SSE/WebSocket）

| 数据 | 节奏 | 证据 |
|---|---|---|
| `/api/videos`（收件箱） | 有 pending/running 任务或非终态视频时 3s，否则停止 | `frontend/src/lib/queries.ts:35` |
| `/api/tasks` | 活跃 2s；等待/暂停 15s；无任务停止 | `frontend/src/lib/task-api.ts:50` |
| `/api/reports/meta` | 生成中 2s，否则 15s | `frontend/src/lib/task-api.ts:65` |
| `/api/sync-status` | 恢复中或**同步活跃**（home：pulling/pushing/uploading 等或有待发布；cloud：队列非空）3s，其余 15s；后台不轮询 | `frontend/src/lib/sync-api.ts:55-71` |
| `/api/budget` | 有 in-flight 3s，否则 15s | `frontend/src/lib/budget-api.ts:47-53` |
| `/api/capabilities` | staleTime **30s** | `frontend/src/lib/personal-api.ts:83` |
| 全局默认 | staleTime 15s、聚焦重取、读重试 2 次（4xx 不重试）、写不重试 | `frontend/src/app/providers.tsx:14-23` |

结论：**实时性靠客户端轮询**，没有 SSE/WebSocket。原生端可照搬节奏，无需长连接基础设施；空闲与后台时必须停止轮询，否则耗电/流量不可控。注意 `/api/videos` 每次全量返回最多 500 行且每行两个子查询（`app/api.py:360-366`），手机上不应照搬这条 3s 轮询。`[事实]`

### 2.6 契约强度（关键缺口）

- **0 个 `response_model` / 0 个 Pydantic 模型**；请求体由 `json_body(request)` 解析成裸 `dict`（`app/api.py:19,144`）；部分域另有流式 JSON 上限（personal 256 KiB、budget 512 B/16 KiB）。`[事实]`
- `/openapi.json` 不过令牌门但近乎空壳（见 §2.3）。`[事实]`
- **错误响应不统一**：43 处 `HTTPException(` 全部集中在 `app/api.py`（36）与 `app/storage_response.py`（7），多数只有 `{"detail"}`；`"code":` 字面量 22 处，但个人域/任务/复核经 `exc.code` 动态输出，实际带 code 的响应远多于此；401 无 code；422 只在 personal/reconciliation 被改写。`[事实]`
- **无 `/v1`、无 `Accept` 协商、无统一 `Idempotency-Key` 头**：各域分别使用 `operation_id` / `request_id` / `event_id` / `X-Operation-Id`。`[事实]`
- **分页与包裹形状逐域不同**：`page/page_size` 与 `offset/limit` 并存；响应键有 `{cards}`/`{sources}`/`{checklists}`/`{items}`/裸对象；无 DELETE。决策列表对每行返回完整卡片（内容快照至多 16000 字），渲染只用摘要，响应偏重。`reno/personal.py:573-576` `[事实+推断]`
- 事实上唯一的契约是：前端 **98 个导出 interface/type**（`frontend/src/lib/*.ts`）+ 后端参数校验代码 + pytest；而前端对响应只做 `as T` 断言（`frontend/src/lib/api.ts:145`），**三端都没有运行时契约校验**。`[事实]`

### 2.7 数据模型（SQLite schema v17）

- **51 张实表 + 1 张 FTS5 虚拟表**；`SCHEMA_VERSION = 17`；WAL、`foreign_keys=ON`、30s busy timeout（`reno/migrations.py:19,232,58-60`）。`[事实]`
- 知识一致性信号：`meta(library_id, library_epoch, kb_revision)` 由 **13 个**触发器在事务内自增（`reno/schema/schema.sql:219-280`）。注意：**个人域写不推动 `kb_revision`**，`/api/videos` 也不带版本 → 现场数据没有任何可用的条件缓存键。`[事实]`

| 域 | 关键表 |
|---|---|
| 视频/证据 | `video_asset`（PK `video_id`，`content_sha256` UNIQUE）、`frame`、`transcript_segment`、`ocr_span`、`visual_observation` |
| 原子/知识 | `knowledge_atom`、`evidence_ref`、`atom_fts`（FTS5）、`knowledge_cluster`、`conflict_case`、`processing_run` |
| 复核/决策 | `user_decision`（`event_id` UNIQUE 幂等）、`decision_card`、`personal_evidence_ref`、`personal_revision`、`mutation_receipt`、`renovation_project` |
| 个人资料/现场 | `source_record`、`source_attachment`（`operation_id` UNIQUE）、`checklist_instance`、`checklist_item`、`checklist_check`（`operation_id` UNIQUE、`UNIQUE(item_id,commit_seq)`） |
| 任务/预算 | `job`（`request_id` UNIQUE、`scope_key` 活跃偏唯一）、`task_request`、`budget_operation`、`budget_attempt`、`worker_lease` |
| 同步 | `sync_queue`、`sync_pair`、`sync_session`、`sync_publication`、`sync_publication_fence`、`sync_checkpoint`、`sync_recovery_*` 等约 20 张（客户端不直接访问） |
| 存储 | `storage_artifact`、`storage_gc_operation`、`storage_gc_item`、`home_knowledge_recovery_operation` |

> 注：`reno/_personal_authority_joint_sql_schema_refs.py` 里的 `personal_authority_binding` / `personal_authority_mutation_commit` 是冻结的目录快照，不安装进本库，不应计入当前 schema。`[事实]`

### 2.8 对原生客户端的接口缺口（按重要性，最多 10 条）

| # | 缺口 | 影响 |
|---|---|---|
| 1 | 无机器可读契约（0 Pydantic、裸 dict、OpenAPI 空壳），且三端都无运行时校验 | 无法生成 SDK/DTO，只能照 `frontend/src/lib/*.ts` 手抄 |
| 2 | 写协议是四套并存，其中导入/任务的 `request_id` 与裁决的 `event_id` 都是可选；cloud 节点的 `/api/import` 根本不去重 | 不带键的重试 = 重复写 |
| 3 | 错误码不统一（多数只有 `detail`、401 无 code、422 形态分域） | 客户端无法稳定分支重试/提示 |
| 4 | 鉴权 fail-open 且有旁路（classic、`/openapi.json`、查询串令牌进日志） | 多设备共用一枚静态令牌，泄漏面大 |
| 5 | 无推送通道（无 SSE/WS/长轮询） | 原生需复制 2s/3s/15s 轮询，后台耗电与流量不可控 |
| 6 | 视频无 ETag/Last-Modified/HEAD，附件的 HEAD 分支不可达；`/api/videos` 硬 `LIMIT 500` 且 `stats.videos` 同样被截断 | 断点续传/条件重验证不可行；大库收件箱统计失真 |
| 7 | 个人域写不推动 `kb_revision`，现场数据无可用的条件缓存键 | 只能全量拉取比对，流量随库增长 |
| 8 | 个人域写协议隐藏语义多：四键信封、整信封哈希、409 三码、428、回执 404 歧义、附件两个自定义头 | 不实现就会频繁 428/409/415，或静默重放失败 |
| 9 | 附件只收 jpg/jpeg/png/pdf，**iPhone 默认 HEIC → 415** | iOS 线硬前置：拍照后必须转 JPEG |
| 10 | 响应包裹形状/分页键逐域不同，且无 DELETE | 无法写统一解码层，逐端点适配 |

---

## 3. Web 前端基线

### 3.1 路由与页面（15 条）

| # | 路由 | 页面组件 | 职责 | 移动端 |
|---|---|---|---|---|
| 1 | `/` | 收件箱 | 视频列表 + 统计 + 导入入口 | 底部导航 |
| 2 | `/videos/:videoId` | 工作台 | 播放器/时间轴/证据流/原子面板四联动 | 隐藏底导 |
| 3 | `/search` | 搜索 | FTS 检索 + 筛选 + 高亮 | 底导 |
| 4 | `/compare` | 对比 | 多原子对比 | 抽屉 |
| 5 | `/ask` | 知识问答 | 多轮问答 + 引用深链 | 隐藏底导，`100svh` |
| 6 | `/conflicts` | 争议复核 | A/B 裁决 + 两步提交 | 底导 |
| 7 | `/reconciliation` | 复核对账 | 跨源对账 + 导出 | 抽屉 |
| 8 | `/reports` | 报告 | 5 份 Markdown 报告 + 目录/阅读 | `?r=` 隐藏底导 |
| 9 | `/collect` | 采集助手 | 书签/批量导入/任务状态 | 抽屉 |
| 10 | `/project` | 我的装修 | 项目档案 + 条件 | 底导第 1 位 |
| 11 | `/decisions` | 决策卡列表 | 分页/筛选/多选分享预览 | **显示底导**；入口只在 `/project` |
| 12 | `/decisions/:cardId` | 决策详情 | 证据快照/修订/导出 | **显示底导**；入口只在 `/project` |
| 13 | `/sources` | 来源记录 | 来源 + 附件上传（**无相机入口**） | **显示底导**；入口只在 `/project` |
| 14 | `/checks` | 核对清单列表 | 现场清单 | **显示底导**；入口只在 `/project` |
| 15 | `/checks/:instanceId` | 清单详情 | 条目/判据/记录/拍照 | **显示底导**；相机入口只在这里 |

> 第一轮把 11–15 标成"—"是错的：底导隐藏规则只匹配 `/videos/`、`/ask`、`/reports?r=` 三种情况（`frontend/src/app/root-layout.tsx:186-190`）。但这 5 条既不在底导 6 项也不在抽屉 9 项里，唯一入口是 `/project` 页的三张卡片（`features/project/project-page.tsx:26-28`）——**现场核对的入口埋了三层**。`[事实]`

### 3.2 状态与存储

**Query 键设计**：`queries.ts` 的 `qk` 9 个工厂（videos/videoMeta/events/conflicts/facets/reports/health/search/compare）；`personalKeys` 9 个键（含根前缀 `all`），且 `personalQuery` 统一追加 `"read", read?.scope ?? "legacy-local"` 后缀，使缓存按授权范围隔离（`personal-api.ts:77-91`）。原则：**服务端状态只放 TanStack Query**，不复制进其他 store。

**Zustand 只有 1 个**：`video-workbench/workbench-store.tsx`，按视频实例化、Provider 注入；只存跨面板联动（定位/选中/证据/跟随/模态过滤），播放时间刻意不入 store 以免高频重渲染。

| 存储 | 键/用途 | 位置 |
|---|---|---|
| localStorage | `reno-auth-token`（令牌）、`reno-theme`（主题）、`reno-wb-atoms-w`（工作台面板宽 300–620）、`reno-field-recovery:v1:draft\|confirmed:<scopeKey>:`（草稿恢复备份/回执确认） | `lib/api.ts:50`、`app/theme.tsx:14`、`workbench-page.tsx:37,167-199`、`field-draft-recovery.ts:12-14` |
| sessionStorage | `reno-reading:v1:<origin>:<libraryId>:{ask,compare}`（会话草稿，≤20 条/512 KiB/24h）；字段草稿 `…:field:<itemId>:owner:<scope>` | `reading-session.ts:9-13,62-92`、`use-field-draft.ts:94-95,123-125` |
| IndexedDB | `reno-field-drafts` / `field-records`，`durability:"strict"`，按清单/条目/主任期 | `features/checks/field-draft-indexed-storage.ts:3-7,67,83-90` |
| 内存/URL | 阅读位置、搜索条件、`?t=`/`?r=` 深链；**待上传的照片/附件** | `lib/url-state.ts`、`features/sources/attachment-uploader.tsx:12` |

- **Token 存 localStorage**（私有模式下降级为会话内存）。原生端应改为 Keychain/Keystore。`[事实]`
- **现场草稿的真实规格**：文字草稿有严格事务确认 + localStorage 备份 + 同 `operation_id` 手动重试，但**只保留 24 小时、单份 512 KiB**（`features/checks/use-field-draft.ts:14-15`）；**照片字节只在页面内存**，强杀后只剩文件名要重拍（`attachment-uploader.tsx:12`）。README 已写明"不承诺照片离线保存或自动补写"。`[事实]`
- **对原生端的含义**：不应"1:1 复刻"——那会把 24 小时过期和照片丢失一起复刻。应保留草稿恢复与同信封重试的语义，同时把规格改为"持久发件箱：文字与照片落盘、不过期、联网后原信封重发"。`[判断]`
- **阅读会话**：`reading-session.ts` 维护请求跨路由存活、`session_id/generation/request_id` 三重守卫、`submitting/loading → interrupted/editing` 恢复、命名空间与配额降级、token/实例变化时清空。原生端需用进程级单例重写这些语义。`[事实]`

### 3.3 浏览器能力依赖（原生需替代）

| 能力 | 用法 | 位置 | 原生替代 |
|---|---|---|---|
| `<input capture="environment">` | 现场拍照（**只在清单详情的条目里**） | `features/checks/check-item-card.tsx:80` | CameraX / UIImagePickerController |
| `navigator.clipboard` | 粘贴导入、复制报告、复制书签代码；**只在安全上下文出现**，LAN http 下不渲染 | `features/inbox/import-dialog.tsx:25`、`reports-page.tsx:70`、`collect-page.tsx:61` | 系统剪贴板 API |
| Blob `<a download>` | 5 处导出/下载（附件、决策卡、报告、对账、草稿） | `personal-api.ts:127,273`、`reconciliation-api.ts:73`、`reports-page.tsx:80`、`personal-draft-archive.tsx:12` | Filesystem/Share |
| `window.print()` | 报告打印 | `features/reports/reports-page.tsx:102` | 系统打印/导出 PDF |
| IndexedDB | 草稿 | 见上 | Room / SwiftData |
| `crypto.getRandomValues` | operation_id | `lib/id.ts` | UUID 生成 |
| `isComposing` 守卫 | 三处"回车提交"防中文输入法误发 | `ask-page.tsx:225`、`root-layout.tsx:207`、`knowledge-candidate-picker.tsx:12` | **Safari 上已知不可靠**（WebKit 165004），列为真机冒烟第一优先项 |
| `100svh`/`dvh` | 视口 | `ask-page.tsx:125`、`root-layout.tsx:232` | 原生布局天然无此问题 |
| PWA | **无 manifest、无 Service Worker、无 `apple-mobile-web-app-capable`**，"添加到主屏幕"不会 standalone | `frontend/index.html`、`frontend/public/` | 主屏幕 Web App 需先补这些 |

### 3.4 设计系统与组件

- **tokens**：light/dark 双套 CSS 变量（`--bg/--surface/--acc/--asr/--ocr/--vis`、状态五档、圆角、字体栈），见 `frontend/src/styles/global.css` 与 `docs/frontend-design-system.md`。`[事实]`
- **组件**：`ui/` 6 个（Button/Badge/Field/Dialog/Tabs/Skeleton）、`shared/` 11 个（状态徽章、模态标签、Markdown、Toast、空态/错误态等）。`[事实]`
- **移动规则**：<768px 单列 + 底部导航；主按钮移动端 `h-11` = **41.25px**（根字号 15px），图标 41.25×41.25，桌面回 33.75px；底导条目 ≥56px；弹窗全屏；安全区 `env(safe-area-inset-*)`；底导高度由 `ResizeObserver` 写入 `--reno-bottom-occupy`。`docs/mobile-h5.md:15` 写的 44px 与代码不符。`[事实]`
- **截图基线**：`docs/mobile-h5-screenshots/` 19 张（390/1440、改造前后）。**没有 Figma/Sketch/XD 源文件**。`[事实]`

### 3.5 构建与产物

- `npm run build` → `frontend/dist`：49 文件、**0.96 MB**；入口 JS **446.5 KB**、CSS 44.9 KB、`markdown-view` chunk 154.6 KB、`workbench-page` 52.5 KB，其余按路由/组件切分；无 sourcemap（`vite.config.ts:24-27`）。`[事实]`
- 全站路由**无 SSR、无 loader**，15 条全部 `React.lazy` 代码分割（`router.tsx:7-21`）。`[事实]`
- 生产 TS 约 9.8k 行，其中 `lib/` 全部 1,856 行；竖切 10 个端点真正要移植的协议逻辑约 976 行（含 `features/` 下的几个 hook，清单见证据册 G.2）。SPA 实际消费约 56 个端点 `[估算]`。`[事实+估算]`
- `npm run typecheck / lint / test / test:e2e`；Node ≥ 20.19。`[事实]`

---

## 4. 领域模型与两端协议

### 4.1 核心实体（原生端 DTO 参考）

| 实体 | 关键字段 | 来源 |
|---|---|---|
| 视频 | `video_id/title/author/status/duration_ms/imported_at/source_platform/atoms` | `/api/videos`、`/api/videos/{id}/meta` |
| 证据事件 | `id/ms/end/mod/text`（ASR/OCR/VIS 三模态） | `/api/video/{id}/events` |
| 原子 | 知识卡（主张/依据/维度/空间/阶段/极性/状态） | `/api/search`、工作台 |
| 冲突 | `side_a/side_b/analysis/status/derivation` | `/api/conflicts` |
| 决策卡 | `title/question/context_snapshot/alternatives/evidence_refs/revision/state` | `/api/decision-cards/*` |
| 来源记录 | `source_type/title/publisher/excerpt/validity/attachments` | `/api/sources/*` |
| 核对清单 | `instance_id/items[checks/progress/current_result]` | `/api/checklists/*` |
| 项目 | `project_id/profile/revision` | `/api/projects/*` |
| 任务 | `task_id/job_id/kind/status/payload/wait_mode` | `/api/tasks` |
| 报告 | 5 份 Markdown + 元数据（status/stale/generated_at） | `/api/reports`、`/api/reports/meta` |

### 4.2 写协议：四套幂等机制 + 一处没有幂等键（原生必须都实现）

| 域 | 幂等键 | 缺键/同键重试 | 冲突返回 |
|---|---|---|---|
| 个人域 10 个 JSON 写（PATCH projects；POST/PATCH decision-cards；POST evidence；POST/PATCH sources；POST checklists；PATCH checklists；PATCH checklist-items；POST checks） | `operation_id`（**必填** UUID）+ scope + 请求哈希 | 同键同参**重放原响应体与原状态码**；失败无回执 | 409 `IDEMPOTENCY_KEY_REUSED`；428 `REVISION_REQUIRED`；409 `REVISION_CONFLICT` / `PRIMARY_CHANGED` / `EVIDENCE_CHANGED` |
| 附件上传 `POST /api/sources/{id}/attachments` | 请求头 `X-Operation-Id`（**必填**）+ `X-Primary-Epoch` | 重放 201 | 409 `IDEMPOTENCY_KEY_REUSED` / `OPERATION_IN_PROGRESS`；413；415 |
| 导入与任务（`/api/import`、`/import-batch`、`/api/tasks`、`/api/jobs/{id}/retry`） | `request_id`（**可选**） | 缺键服务端生成新 id → 重复提交；同键重放同一 job 的当前状态（202） | 409 `IDEMPOTENCY_KEY_REUSED`；409 `TASK_SCOPE_BUSY` / `TASK_NOT_RETRYABLE` |
| 裁决 `POST /api/decision` | `event_id` 或 `operation_id`（**可选**） | 缺键 → 重复决定；同键重放 `replayed: true` | 409 `IDEMPOTENCY_KEY_REUSED`；409 `EVIDENCE_CHANGED` |
| 预算（`/api/config/budget`、`/api/budget/home/pause\|resume`） | 无幂等键，`expected_*_revision` CAS | 超时后同修订重试 → 409，需重读 | 400 / 409 `*_CHANGED` / 413 / 503 |
| 置位类（pause/resume、`/api/config/model`） | 无（天然幂等） | 安全 | 409 `TASK_NOT_ACTIVE` / 400 |

"四套"指前四行（个人域信封、附件请求头、导入/任务 `request_id`、裁决 `event_id`）；后两行列出是为了完整——预算没有任何幂等键，置位类天然幂等。逐端点全表见证据册 A.3。要点（`reno/personal.py:207-268`）：`[事实]`

- 信封**只允许** `operation_id / primary_epoch / base_revision / changes` 四键，多一键即 400。
- `primary_epoch` 实际必填（非 int 或不等 → 409 `PRIMARY_CHANGED`）；`base_revision` 对 PATCH 类必填（428），对创建类忽略。
- **请求哈希覆盖整个信封**：重试必须四字段逐一相同——改了 `base_revision` 再用同 `operation_id` 会得到 409 `IDEMPOTENCY_KEY_REUSED`。结果未知时必须原样保留并重发同一信封。
- 幂等键是 `operation_id`；前端 `newOperationId()` 用 `crypto.getRandomValues`（LAN HTTP 下 `randomUUID` 不可用）。
- `REVISION_CONFLICT` 带 `current_revision`，`EVIDENCE_CHANGED` 带 `changed_ref_ids`，是两种错误；现场记录另带 `criteria_snapshot_hash`、`supersedes_check_id`、`commit_seq` 语义。
- 追加核对记录不改条目 `revision`：两设备并发追加都成功，"当前结果"按客户端提供的 `checked_at` 取末条（`reno/checklists.py:202-206`）→ 手机时钟漂移会覆盖较新的观察。

**回执**：`GET /api/operations/{operation_id}` → 200 `{operation_id, scope, response_status, response, created_at, personal_read_version: null}`，原响应体包在 `response` 里；未提交 → 404 `NOT_FOUND`；非主实例 403 `READ_ONLY_REPLICA`；cloud 403。回执**无限保留、无清理**。404 有歧义（从未提交 vs 还没到达）：用原 `operation_id` 重发来区分。`[事实]`

### 4.3 读协议

- `/api/capabilities` 返回 `library_id / primary_epoch / personal_read / personal_write / personal_upload / field_checks* / node_role / personal_read_version / instance_id` 等；客户端据此启用功能。`[事实]`
- 读版本头 `X-Reno-Personal-Read-Version` **可选**：缺头读最新；仅在头存在且与当前版本不等时 409（mirror 模式要求 64 位 hex）。非 cloud 节点完全不读该头。`[事实]`
- 分页：`limit/offset` 或 `page/page_size`（搜索 `page_size ≤ 100`，q ≤ 2000 字符）。`[事实]`
- 时间：毫秒整数（应用内统一）；日期为 ISO 字符串。`[事实]`

### 4.4 错误分类（客户端应做什么）

| 状态码 | body 形状 | 典型 code | 客户端动作 |
|---|---|---|---|
| 400 | `{"detail"}` 无 code（api.py 域）/ `{"detail","code":"INVALID_REQUEST"}`（个人域） | `INVALID_REQUEST`、`INVALID_TASK` | 不重试，修请求 |
| 401 | `{"detail":"unauthorized"}`（无 code） | — | 提示输入令牌后重发 |
| 403 | 带 code | `PERSONAL_CLOUD_READ_ONLY`、`READ_ONLY_REPLICA`、`CAPABILITY_DISABLED` | 重读 `/api/capabilities`，禁用对应 UI |
| 404 | `{"detail":"not found"}`；带 code `NOT_FOUND` | — | **回执 404 ≠ 失败**，用原 `operation_id` 重发 |
| 409 | 总是带 code | `REVISION_CONFLICT`(+`current_revision`)、`PRIMARY_CHANGED`(+`primary_epoch`)、`EVIDENCE_CHANGED`(+`changed_ref_ids`)、`IDEMPOTENCY_KEY_REUSED`、`OPERATION_IN_PROGRESS`、`CHECKLIST_ARCHIVED` | CONFLICT → 重读后人工合并；KEY_REUSED → 换新 id 勿重试；IN_PROGRESS → 延迟重试 |
| 413 | 带 code | `INVALID_REQUEST`（256 KiB）、`ATTACHMENT_TOO_LARGE` | 压缩/分片 |
| 415 | 带 code | `UNSUPPORTED_MEDIA_TYPE` | 转码后用**新** `operation_id` |
| 422 | 个人域：`{"detail":"请求参数无效","code":"INVALID_REQUEST"}`、`CRITERIA_INCOMPLETE`；其余为框架默认 | — | 不重试 |
| 428 | `{"code":"REVISION_REQUIRED"}` | `REVISION_REQUIRED` | 补 `base_revision`，换新 `operation_id`；视为客户端缺陷 |
| 429 | `{"detail":"rate limited, retry in a minute"}`（无 code） | — | 退避 ≥60 s |
| 416 | `{"detail":"invalid Range header"}` | — | 改整取 |
| 500 | 未处理异常无 JSON 保证 `[推断]` | — | 无法区分是否已写 → 同幂等键重试或查回执 |
| 503 | 带 code | `SCHEMA_UPGRADE_REQUIRED`、`STORAGE_*`、`FRAME_CACHE_*`、`PERSONAL_PRIMARY_UNAVAILABLE` | 退避重试，保留原幂等键 |

### 4.5 附件上传约束

- 类型：只收 `.jpg/.jpeg/.png/.pdf`，**扩展名与 MIME 必须同时匹配**；魔数不符、PIL 校验失败、像素 > 4000 万均 415；文案明写"HEIC 请先转为 JPEG/PNG"（`reno/personal_attachments.py:21,161,179,396-397`）。
- 大小：图片 10 MiB、PDF 20 MiB，超限 413（`reno/config.py:89-90`）。
- **iPhone 默认输出 HEIC；只要上传的仍是 HEIC 就 415**（条件必然——是否原样到达服务端取决于上传路径）：原生端拍照后用 `jpegData(compressionQuality:)` 输出 `.jpg` / `image/jpeg`，方向用 ImageIO 归一并限制最长边；相册用 `PHPickerViewController`（官方称无需相册权限）。H5 路径下 Safari 是否自动转 JPEG `[未验证]`，列入真机冒烟。

---

## 5. 质量基线

### 5.1 测试资产

| 层 | 规模 | 覆盖 |
|---|---|---|
| pytest | **430 个 `test_*.py`、5,923 个测试函数**；CI 收集约 1.55 万条（2026-12-01 实测：13,175 passed / 2,352 skipped / 1 failed） | 同步 120 文件 / 1,445 个、个人域 106 文件 / 2,006 个、存储 45、来源 23、home 21、预算 15（分项有重复归类，不可相加） |
| Vitest | 42 个文件（最新记录 **348** 项通过） | features 32、app 壳 1、shared 2、lib 6、mocks 1 |
| Playwright | 19 个 spec | 主流程 5、个人域 3、现场 2、报告/对账 2、同步 3、云镜像 1、预算 1、`mobile-audit` 1、`reading-continuity` 1 |
| 手机专项 | `mobile-audit.spec.ts`（12 路由横向溢出审计）+ `playwright.phone.config.ts`（Pixel 7） | 无自动化引用；HANDOFF 记有两轮手工使用（20 passed / 1 skipped） |
| 已知失败 | 1 条（`test_sync_source_control_scheduler2.py::...admitted_resume_double`，Windows 负载敏感，单次 180–440 秒）；**与 §5.2 CI 上挂的 `test_sync_proxy.py` 用例是两条不同的失败**，后者已修复 | `docs/known-failures.md` |

- 测试隔离：`tests/conftest.py` 在收集前清空全部 `RENO_*`、写空凭据、`RENO_LLM_TESTS=0`，真实模型默认跳过。`[事实]`
- 现行验收口径是"产品面 27 文件"（约 7 分钟），但其命令只存放在被 Git 忽略的 `data/` 下，仓库内无法复现——应入库。`docs/HANDOFF.md:29-30` `[事实]`
- 注意：部分密封/个人域测试绑定当天首次导入或旧修订，**不能把 `tests/` 全树当作验收口径**。`[事实]`

### 5.2 CI（`.github/workflows/ci.yml`，7 个 job）

| job | 内容 | 2026-12-01 现状 |
|---|---|---|
| backend | Python 3.12.10 + nginx + 前端构建 + **全量 pytest**（无 `-x`、无分片、无超时）+ init-db/serve 健康检查 + junit | 见下 |
| frontend | Node 22：typecheck + vitest + build（**无 lint、无 e2e**） | 绿 |
| checkpoint-runtime | Python 3.11 最低版本 + 3 个同步检查点测试文件 | 绿 |
| reconciliation | Playwright 复核对账（真实 API + 合成夹具） | 绿 |
| derivation | Playwright 溯源状态 | 绿 |
| sync-recovery | 同步恢复场景（`run_sync_scenario --recovery`） | 绿 |
| sync-chain | 同步链场景（`run_sync_scenario`） | 绿 |

**现状（更正第一轮的"3 成功/4 失败"——那是 2026-11-07 的旧记录）**：

- 2026-11-29（`13c996b`）全绿；2026-12-01 的 5 次推送全部失败，但**每次只有 backend 一个 job 红、且只挂 1 个用例**：`tests/test_sync_proxy.py::test_tls_client_verifies_certificate_and_nginx_forwards_https`（13,175 过 / 2,352 跳 / 1 败，8,938 秒）。
- 根因 `[已复现并修复]`：提交 `36dcaa1` 在 `reno/sync_client_transport.py` 加了进程级单例 SSL 上下文缓存，缓存不随 `certifi.where()` 变化；该测试用 `monkeypatch` 临时替换 CA 路径，全量跑时上下文早已被别的测试焐热 → **顺序敏感**（单跑能过，全量必挂）。修复提交 `267cbf4`：缓存以 CA 路径为键，并补一条不依赖 nginx 的回归测试。本机复现与回归见证据册 §H.5。CI：修复提交触发的 run 46591075781 已于 2026-12-01 09:01 UTC 全绿（7/7 job；backend 全量 pytest 13,177 passed / 2,352 skipped / 0 failed，8,895.99 秒，job 用时 2 小时 30 分）。
- 准确表述：**CI 是有效的全量后端回归，但不是可用的 PR 门禁**——全量 2.5 小时、无超时分片、每次 push/PR 都触发、无 Windows runner、无 lint、无 nightly；19 个 e2e 只有 4 个进 CI（`ci.yml:108` 只点名了一个文件）；其余 15 个里，12 个**看起来**只要基础夹具 + Chromium `[推断，未逐个试跑]`，1 个要 `--budget-task`、2 个要专用场景 `[事实]`。

**三线改造期间的回归分层**（证据册 E.4）：PR 快速集（产品面 26–27 文件 + 契约黄金回放，目标 ≤15 分钟）→ 夜间全量（加 `--durations=50`，客户端面子集**换序**跑一遍专抓顺序敏感）→ 发布前全量（Windows + Ubuntu 各一次 + 19 个 e2e + 冒烟三件套 + 真机矩阵）。

### 5.3 验证现状

**已验证（手工，均有回执）**：产品面 27 文件 Windows 650 passed/4 skipped（407.70s）、Ubuntu 653/1（419.66s）；浏览器主跑 54 passed/15 skipped；sync-chain 5 passed；sync-recovery 5 passed；**Android API 34（Android 14）模拟器**若干轮手工演练（相机/拼音/强停恢复/IndexedDB 严格事务/断线重试），每轮都注明"实体手机仍待验"。`[事实]`
**未验证**：实体手机（adb 不在 PATH）、iOS/WebKit 全未、safe-area/软键盘/真实媒体/CWV、真实模型调用、VLM 未入流水线、目标机公网 TLS、切主。`[事实]`
**明确未做**：PWA/Service Worker/Web Share/断点续传、10k 证据渲染浸泡、个人主实例切换与可撤销分享 5 项。`[事实]`

### 5.4 文档时效性（已知漂移，第一轮 5 类 + 第二轮 5 类 + 第三轮 1 类）

| 漂移 | 证据 |
|---|---|
| 底部导航文档写 5 项，代码为 6 项（含「我的装修」）；且 `mobile-h5.md:11` 把收件箱 `/` 写成不显示底导（代码显示；`/ask` 的描述与代码一致） | `docs/mobile-h5.md:9,11` vs `frontend/src/app/root-layout.tsx:34-47,186-193` |
| `docs/ios-shortcut.md:20` 写「接口无鉴权」；快捷指令与书签脚本都不带令牌头，配置 `auth_token` 后必然 401——**是功能缺口，不只是文档漂移** | `docs/ios-shortcut.md:8-13`、`frontend/src/features/collect/collect-page.tsx:22-31`、`app/main.py:138-148` |
| CI 描述冲突：`HANDOFF.md:163` 写「没有 CI」，实际存在 7 job 工作流；应改为"CI 存在但未当作门禁" | `.github/workflows/ci.yml`、`docs/HANDOFF.md:158-163` |
| 旧测试数字被当基线：`frontend-testing.md` 写 33 项 Vitest / 7 项 e2e / 主包 386KB，`mobile-h5-test-report.md` 写 40 项 Vitest / 10 项 pytest | 现状 42 文件 / 348 项 / 430 文件 / 19 spec |
| 失效引用：`mobile-h5.md:3`、`mobile-h5-test-report.md:5` 引用的 `reno-mobile-h5-adaptation-plan.md` 全仓不存在；`scripts/quota_guardian.sh:10` 仍用 `glm-4.6` | 全仓 glob 无该文件；README 已是 GLM-5.3-FlashX |
| 触控尺寸文档写"44/36/44×44"，实际 41.25/33.75/41.25，且漏了 `iconSm` 档 | `docs/mobile-h5.md:15` vs `frontend/src/styles/global.css:119-121`、`docs/frontend-style-rules.md:23` |
| `mobile-h5.md` 未收录个人域 6 条路由：显隐规则只列 3 种隐藏情形，页面适配表只有 7 行 | `docs/mobile-h5.md:9-12,19-27` |
| 快捷指令步骤两份文档矛盾（README 多一步"URL 编码"），且与"须开启 auth_token"的准备项冲突 | `README.md:113`、`docs/ios-shortcut.md:8-13,20`、`docs/mobile-h5-checklist.md:28` |
| "首页批量导入文本框"已改为导入弹窗内的标签；"已实测验证"只测了 douyin 预检 | `docs/收藏夹批量导入.md:43,51`、`frontend/src/features/inbox/import-dialog.tsx:145-153` |
| 本基线第一轮自身：`/api/sync/status` 路径、9 个触发器、"读请求必须带版本头"、"4 MiB 上限"、§3.1 个人域路由底导、附录 B 的相机入口与 share-preview | 证据册 A.2、D.2、F.2 |
| 本基线第二轮修订稿自身：`/import` 的 200 条上限、`?token=` 的覆盖范围、`mobile-h5.md:11` 写错的对象、候选包 299→301、`personalKeys` 8→9、sync-status 轮询条件、附件 HEAD；Vitest 分项复核后不改 | 证据册 H.7 |

> 2026-12-01 P0-7 处置（记录见 `docs/multiclient-p0-status.md`）：第 1、3、4、5、6、7、8、9 类的现行文档已按上表修正；第 2 类的书签与快捷指令令牌化已在第一轮完成；第 10、11 类是本基线自身的更正记录，正文已按证据册 H.7 改过。`scripts/quota_guardian.sh` 的探针模型只加了说明，未改行为（未调用 API 验证 `glm-4.6` 是否仍可用）。

### 5.5 发布与候选流程

- 本地可用版：`.venv/Scripts/python -m reno serve`（8765 同源）+ `cd frontend && npm ci && npm run build`。`[事实]`
- 候选包：301 份生产输入（`docs/HANDOFF.md:28`，闸门 301/301）+ 49 份 dist → `scripts/check_release_inputs.py` 闸门 → `data/release-candidates/2026-11-30-head-r57/`（production.tar.gz、frontend-dist.tgz、manifest、result.json、冒烟回执）。`[事实]`
- 冒烟三件套：`smoke_candidate.py`（解包/建库/起服务/401/检索/报告/DB 完整性）、`smoke_import_worker.py`（真实导入 + 同请求重放 + 409 + retry + 租约）、`smoke_ask_relevance.py`。`[事实]`
- `scripts/` git 跟踪 155 个文件，其中 150+ 属历史封存核验，**不应作为现行发布工具**。`[事实]`

---

## 6. 设计交付基线

| 资产 | 状态 |
|---|---|
| 设计 tokens（色/字/圆角/状态色） | ✅ `frontend/src/styles/global.css` + `docs/frontend-design-system.md` |
| 尺寸/弹层/触控规则 | ✅ `docs/frontend-style-rules.md`（触控数字已过时，见 §5.4） |
| 组件清单与行为 | ✅ 代码 + 设计文档 |
| 截图基线 | ✅ 19 张（移动/桌面、改造前后） |
| Figma/Sketch 标注稿 | ❌ 不存在 |
| iOS HIG / Android Material 映射 | ❌ 不存在（现体系是 Web 设计语言） |
| 深色/浅色双主题 | ✅ CSS 变量两套 |
| 无障碍规范 | ⚠️ 有 Web 要点（`docs/frontend-design-system.md §7`），无原生规范 |

**结论**：原生端拿到的是「可运行的 Web 视觉参考 + tokens 表」，不是可量测的设计交付。iOS/Android 需要重新做平台化设计（导航、手势、返回、字体、控件尺寸），不能直接照搬 Tailwind 断点。`[判断]`

---

## 7. 圆桌评审：两轮与裁定

### 7.1 说明

第一轮 §7 是同一模型的角色扮演式自评（7 个角色、8 条共识、4 条分歧），价值在于暴露问题，**不构成独立多方共识**。第二轮由 7 个相互独立的评审 agent 各自带代码证据复核，角色一一对应并新增红队。下表是对第一轮每条共识与分歧的裁定；完整论证见证据册。

### 7.2 第一轮 8 条共识的裁定

| # | 第一轮共识 | 裁定 | 依据 | 修订后表述 |
|---|---|---|---|---|
| 1 | 契约先冻结，再开原生 | **有条件成立** | 62 条里至少 4 条没有任何 Web 消费者；现场竖切只用约 10 条、现场子集约 21–34 条；全量补 Pydantic 是行为可变的重构，要靠 2.5 小时全量 CI 兜底（证据册 A.6、G.1） | 契约**按竖切分批冻结**：先冻 10 条并以此解除阻塞，其余标"不承诺"；契约源 = TS 类型 + 黄金请求/响应样例 + pytest 回放 |
| 2 | Web 保持现状，作为参考实现与降级路径 | **成立（加强）** | Web 是唯一有验证记录的移动路径；iOS 与 Android 的零原生出口都在 Web 线（证据册 C、F） | Web 是**主线**而不是"参考"：照片发件箱、PWA、真机冒烟、采集入口令牌化都先在 Web 做 |
| 3 | Android 先于 iOS | **依据不成立 → 端序结论撤销**（角色分歧：Android 工程师同意；iOS 工程师与红队反对） | 依据"模拟器已存在"与共识 8 自相矛盾。仓库内的移动线索（快捷指令、iPhone 文案）偏向 iOS `[推断]`。两方说的是两件事：**可行性**上 Android 是当前 Windows 开发机唯一能本机构建的原生平台，iOS 原生工程与签名需要 macOS（云 Mac、GitHub Actions macOS runner、Xcode Cloud 可绕行，各有成本与限制，证据册 C.7）；**价值排序**取决于主力机平台。第二轮写"主力机所在平台先做"仍然越位——事实没答清之前不该排端序（证据册 G.1、C.7、B.6、H.4、H.7） | 事实答清前只排**平台无关**的 P0 与 M0；答清后按 §8.2 末尾的四格表定。iOS"验证"必须先于任何原生排期；iOS"原生"排期可以晚 |
| 4 | 原生 MVP 不做 15 页全量，先做现场子集 | **有条件成立** | "不做全量"成立；但收件箱、采集助手、来源、我的装修都不需要原生（证据册 F.3、G.1） | 原生先做**现场核对竖切**；M2 再扩新建清单与条目修订，来源列表与编辑、我的装修按需；搜索、决策详情用 WebView 承载；收件箱、采集助手不做原生。（第二轮在这里加了"系统分享接收"、又写"其余页面用 WebView"，与 §8.5 的 M2 自相矛盾，已按 M2 改回；分享接收见 §7.4 第 4 条） |
| 5 | 三端共享「幂等写 + 版本读 + 令牌 + 媒体 Range」 | **成立（内容修订）** | 幂等是四套机制、读版本头可选（§4）；Media3 首开不发 Range，拖动到缓冲外才撞 4 MiB 上限（moov 在文件尾时首开即触发）| 共享的是：四套写语义、可选读版本头、令牌、媒体 ETag + Range、错误分类表；媒体服务端改动先于任何原生播放器开工 |
| 6 | 测试资产按端重建，预算里必须包含 | **有条件成立** | 服务端 1.55 万用例仍是行为判据，不必重建；协议层可共享（证据册 E.5） | 重建的只是平台 UI 与 harness；协议层用**与平台无关的黄金夹具**共享 |
| 7 | 上架与内部分发是两条成本曲线，必须先拍板 | **成立** | 上架需 ICP 备案、AI 对话备案、隐私政策、账号体系（证据册 C.3） | 默认内部分发；上架另立项 |
| 8 | 真机/多设备验证是硬门槛 | **成立（可度量）** | 现有只有 API 34 模拟器；模拟器指针报告与真机不符（证据册 E.6） | 真机**最低 2 台**起步、发布前补到 5 台矩阵，并写死签收格式；并且**先做不足 1 人日的真 iPhone H5 冒烟** |

### 7.3 第一轮 4 条分歧的收敛

| # | 第一轮分歧 | 收敛结果 | 理由 |
|---|---|---|---|
| 1 | iOS 是否先用 WKWebView 过渡 | **不把壳单独立项**。iOS v0 = 主屏幕 Web App + 分享面板快捷指令；原生竖切之外的页面由 WebView 加载**后端同源 URL** 过渡承载；出现"必须原生入口"的需求时，壳作为同一个 SwiftUI 工程的壳层引入 | 壳相对 PWA 的增量只有分享扩展、Keychain、文件落分享面板（约 7–12 人日），不值得单开一条产品线；自定义 scheme 的壳预计会撞 CORS `[未验证]`，Capacitor 则确定受 CORS 与混合内容限制（见 §8.2 路线 D）。Android 角色提醒：WebView 页面拿不到相机、令牌安全存储、下载、打印——它是过渡件，不是承诺 |
| 2 | 是否引入 KMP 共享 DTO/网络/幂等逻辑 | **默认不上** | 两端不同期做、单人维护；可共享的只有 DTO 和一小段纯幂等逻辑，现有重试状态机与 UI 框架耦合；协议层用黄金夹具共享即可拿到大部分收益，UI 仍要写两遍 |
| 3 | 契约用 Pydantic 生成还是手写 OpenAPI | **都不是**：以 TS 类型 + 录制式黄金样例为契约源 | 0 Pydantic 现状下补模型是高风险重构；手写 OpenAPI 无消费工具；黄金样例三端可直接当测试资源；"生成 DTO"是后续可选项 |
| 4 | 现在是否就做离线队列 | **不做通用离线同步**；任何客户端先做"持久发件箱" | 离线首先是拓扑问题：PC 离线时谁都写不进；服务端幂等重放已支持，客户端只需可靠地稍后重发同一信封。Android 角色的"两级队列"（待上传照片、未确认写）就是发件箱的最小形态。**成立边界（红队复审补）**：发件箱的前提是现场时段主实例可达。PC 常年关机时队列只增不排；带 `base_revision` 的 PATCH 在别处改过之后重发必得 409，需要人工合并；冷启动的**离线读目前不支持**（无 Service Worker、查询缓存仅在内存）——要么给清单加只读快照，要么明示不支持 |

### 7.4 第二轮新共识

1. **先回答事实，再排任何原生工期**：主力手机是 Android 还是 iPhone；有没有 Mac 与付费 Apple 开发者账号；**家里 PC 是否常开、工地能否联网、手机今天实际怎么连上 reno**（第三轮把"现场功能开关是否打开"换下——那是一条配置，查一眼就有答案，不需要拍板）。在事实答清之前，只排平台无关的 P0 与 M0。
2. **现场写入只能直连主实例**（§1.4）。"离线"的真正缺口是读（无 Service Worker、查询缓存仅在内存——冷启动时离线读完全不可用）与照片留存，而不是写协议。
3. **iOS 零验证最便宜的出口不需要 Mac**：真 iPhone H5 冒烟 + 主屏幕 Web App + 分享面板快捷指令。
4. **真正只有原生能给的能力很少——这不是共识**。硬需求只有一项：iOS 的**系统分享接收**（主屏幕 Web App 在 iOS 上进不了分享面板）。相机手感、照片持久化、令牌安全存储是"原生做得更好"：照片持久化在 H5 上用 IndexedDB 就能做，令牌在 Web 上只能到 localStorage/会话内存。其余页面 PWA 或 WebView 即可。
5. **PWA 的硬前提是 HTTPS**：Service Worker 与剪贴板 API 都要求安全上下文，LAN 明文下 PWA 不成立；而 TLS 部署又强制令牌，会同时打断书签和快捷指令——评审团推断 `tailscale serve` 可同时解决两者 `[推断]`（证书只签给 `*.ts.net` 的 MagicDNS 名，`100.x.y.z` 地址拿不到；Windows 主机上的 serve/cert `[未验证]`）。**它是代理类工具，是否启用须由用户单独决定，不随任何建议一并接受。**
6. **任何周期数字都必须带假设**。第一轮的"4–6 周 / 端""3–5 个月 / 端"没有推导；三个角色各自建模，得到"现场子集约 50–71 人日/端"——这是同锚点、同假设、范围不完全相同的**相关样本**，不是独立收敛，只说明数量级一致（§8.5）。
7. **媒体问题在服务端不在客户端**：Media3 首开不发 Range，拖动到缓冲外才撞 4 MiB 上限（moov 在文件尾时更早）；客户端不需要"多次 206 拼接"。该先做的是 ETag / If-Range / HEAD 与帧缓存头，以及一次"拖过 4 MiB 边界"的实测。

---

## 8. 三线拆分蓝图（修订）

### 8.1 目标形态

```
                         ┌──────────────────────────────────────┐
                         │ Web 线（主线，唯一有验证记录的移动路径）│
                         │ 15 页 SPA + 照片发件箱 + PWA 最小集   │
                         └───────────────┬──────────────────────┘
                                         │ 同源加载（WebView）/ HTTP（原生）
                    ┌────────────────────┴─────────────────────┐
                    │  共享契约层（按竖切分批冻结）              │
                    │  TS 类型 + 黄金样例 + 四套写语义 + 错误表  │
                    └───────────┬─────────────────┬────────────┘
                                │                 │
                  原生只做竖切（P0 后按事实定端序）   其余页面 = WebView 承载现有 SPA
                  登录 / 清单 / 拍照记录 /        搜索、决策详情、收件箱、报告…
                  持久发件箱 / 系统分享接收
```

### 8.2 路线选项对比

| 路线 | 成本 `[估算]` | 能拿到的能力 | 最致命缺点 | 适用的用户事实 |
|---|---|---|---|---|
| **A. Web 线收尾（不做原生）** | P0 的 6–10 人日（§8.5；含照片发件箱与 PWA 最小集）`[估算]` | 主屏常驻全屏；Android 的分享目标与后台同步；iOS 16.4+ 主屏 Web Push；照片不丢 | LAN 明文下没有 Service Worker / 剪贴板；iOS 拿不到分享接收；令牌仍在 localStorage | 手机只是辅助：看清单 + 拍照 |
| B. 混合（原生竖切 + WebView） | 首端约 44 人日（竖切，不含分享接收，§8.5）；**在 A 的 P0 之后才谈** | 现场核对的相机、持久草稿、入口直达、系统分享接收、Keychain；其余 15 页零重写 | WebView 页面**继承 H5 的全部限制**（令牌在 localStorage、明文下无剪贴板、下载/打印需宿主桥），是过渡不是承诺；自定义 scheme 预计撞 CORS `[未验证]`，应加载后端同源 URL | 现场高频、主力机明确、且该平台能构建 |
| C. WebView 纯壳（WKWebView / Android WebView 直载） | Android 1–2 天；iOS 7–12 人日 | 全部 15 页 + 桌面图标 + 返回键；iOS 另有 Keychain、分享扩展、文件落分享面板 | 无原生 UI；相机需宿主接线；上架触审核 4.2；iOS 工程与签名一样要 Mac | 只想一两天内要个桌面图标 |
| D. Capacitor 壳 | 与 C 同量级 + 适配 | 成熟插件桥（相机、文件、偏好、后台任务） | origin 是 `https://localhost`，打远端受 CORS 限制（后端只放行抖音/B 站 POST）；https→http 是混合内容，`allowMixedContent` 官方注明非生产用；照片发件箱仍要自写。Android 角色评为性价比最差 | 想要壳但不想自己写桥，且已上 HTTPS |
| E. 全原生 SwiftUI / Compose | 现场子集约 50–71 人日/端（不熟平台 ×1.5–2）；全量约 181 人日/端 | 系统级体验、离线队列、严格持久 | 两套 UI 并行，每个功能双倍成本；单人维护三线 | 已定两端都做且长期投入 |
| F. React Native / Flutter | 低于 E，但无推导；UI 仍要按 RN/Flutter 重写一遍 `[估算]` | 一套代码两端 | UI 全部重写只省第二端；给单人引入第三技术栈 | 两端都做且长期投入 |

**怎么选（红队复审后的口径）**：第二轮把 B 标成"推荐"是越位——B 包含 A（P0 就是 A 的主体），而"哪端做原生"取决于还没回答的事实，两边的成本口径也不可比（A 是人日级、B 是月级）。所以顺序是：**现在做 P0**（平台无关、1–2 周、独立可验收）；P0 做完、事实答清后，再按下表定 B 落在哪一端，或者停在 A。

| | 有 Mac + 付费 Apple 开发者账号 | 无 Mac，或不愿付费 |
|---|---|---|
| **主力机 iPhone** | iOS 原生可行：B 落在 iOS 竖切 | iOS 原生受构建与签名门槛：停在 A（主屏幕 Web App + 快捷指令）；云 Mac / GitHub Actions macOS runner / Xcode Cloud 可绕行，各有成本与限制（证据册 C.7） |
| **主力机 Android** | B 落在 Android 竖切（Windows 开发机即可构建） | 同左；Mac 与否不影响 Android |
| **手机只是低频辅助** | A 即可 | A 即可 |

四格表是主持人的综合，不是评审团投票结果；"主力机"与"有无 Mac"由你回答（§10 的 F1/F2）。

### 8.3 Web 线前置（基本零原生，1–2 周，可独立验收）

1. **真 iPhone H5 冒烟**（12 项，<1 人日，证据册 C.5）：中文输入法回车、LAN 与 Tailscale HTTPS 连接、草稿强杀恢复、相机是否输出 JPEG、Blob 下载、视频 seek、`100svh`/安全区、切后台恢复、主屏幕 standalone。**第一条 iOS 路线工作必须先于任何原生排期。**
2. **照片持久发件箱**（H5）：把待上传照片的 Blob 写入 IndexedDB（现状只在内存，`attachment-uploader.tsx:12`），强杀后可恢复。这是现场 H5 唯一成文的缺口，且在 Web 上两周内可验证。
3. **PWA 最小集**：manifest、图标、`theme-color`、standalone、Service Worker 缓存壳与词表、`navigator.share()` 导出、Android `share_target`。**前提是 HTTPS**。
4. **采集入口令牌化**：书签脚本与快捷指令加 `X-Reno-Token` 请求头；快捷指令改为分享面板接收 URL（零开发）。
5. **修 Safari IME 守卫**：三处 `isComposing` 改为 CompositionEvent 状态跟踪。
6. **媒体服务端小改 + 一次实测**：视频 ETag + If-Range + HEAD、帧缓存头（约 30 行，照抄附件端点已有模式；**附件端点自己也要显式注册 HEAD**，现在的 HEAD 分支不可达，见 §2.4）；API 34 模拟器用 >8 MiB 真实文件拖过 4 MiB 边界，看是否停播。
7. **PR 快速集入库 + 修文档漂移**（§5.4 的 11 类）。
8. **现场拍照入口减步**：现状从底导到上传器要 5 次点击、从拍摄到保存共 9 步，照片还得先选或先建一个"来源记录"（证据册 F.4）。PWA 把人直接带到清单之后，这条路径就是现场体验的主体——至少给清单列表一个直达入口，并在真机冒烟里把 9 步完整走一遍计时。

### 8.4 M0：按竖切冻结契约（3–5 人日 `[估算]`）

- [x] 冻结**竖切的 10 个端点**：`capabilities`、`projects/default`、清单列表、清单详情、来源列表、附件文件；建来源、传附件、追加核对记录；回执查询
- [x] 每个端点录制黄金样例：正常响应 + 关键变体（同 `operation_id` 重放、同 ID 不同内容 409、旧 `base_revision` 409、缺 `base_revision` 428、401；另有 400/404/415，503 用移除本地 node identity 的回执变体录制）
- [x] 协议文档：四套写语义（§4.2）、可选读版本头、错误分类表（§4.4）、附件类型与 HEIC
- [x] pytest 回放测试（`tests/contract/`）+ Vitest 用同一批 JSON 走 `frontend/src/lib/*.ts` 的解析函数
- [x] 令牌/媒体鉴权约定（只用请求头）、401 行为
- [x] 其余 52 条路由标"不承诺"，随 M2 扩页时再冻
- [x] 契约夹具的目录结构与样例见证据册 E.5

> 2026-12-01 M0 落地：`contracts/`（README、protocol、10 条 case）与 `tests/contract/`；pytest 10 条回放 + 2 条范围/录制完整性全绿；Vitest 5 项同批 JSON 回放。TS 侧现有 `lib` 只有 `checklistShareSelection`、`attachmentReadable` 等少数运行期辅助函数，没有通用 DTO 解析器，因此 Vitest 覆盖这些辅助函数与所有错误体，其余响应做字段级结构断言，不冒充“全 DTO 解码”。503 已由回执的 `primary-unavailable` 变体验证（临时移除本地 node identity，响应 `PERSONAL_PRIMARY_UNAVAILABLE`）；403 `READ_ONLY_REPLICA` 用替换 node identity 的变体验证；读版本头在本地节点被忽略也有变体。

### 8.5 里程碑与工作量模型

**先说清估算口径**：第一轮的"4–6 周 / 端""3–5 个月 / 端"没有推导。下表是红队的参数化模型（证据册 G.2），全部 `[估算]`——假设一名**已熟悉该平台工具链**的资深开发、含单元测试与黄金路径测试、不含上架/设计系统移植/后端改动、按仓库现有测试密度；维护者若不熟 Kotlin/Swift 再乘 1.5–2。它的用途是给出数量级与相对关系，不是承诺。

| 阶段 | 内容 | 出口判据 | 量级 `[估算]` |
|---|---|---|---|
| P0 Web 线前置 | §8.3 的 8 项 | 冒烟报告；发件箱在真机强杀后照片不丢；拖动实测有结论 | 6–10 人日 |
| M0 契约（竖切） | §8.4 | pytest 回放绿；TS 侧同批用例解码通过 | 3–5 人日 |
| M1 首端竖切 | 登录 + 清单列表 + 清单详情 + 记录表单 + 相机（转 JPEG）+ 持久发件箱；iOS 另加系统分享接收 | 真机工地过 §8.6 的 7 项 | 约 44 人日（4 屏、10 端点、15 个协议点），**不含分享接收**——它走 `POST /api/import` 或 `/import-batch`（第 11 个端点），工作量未单列 |
| M2 横向扩到现场子集 | 新建清单、条目修订；来源列表与编辑、我的装修按需；搜索/决策详情接 WebView | — | 再约 27 人日 |
| M3 第二平台 | 复用黄金夹具与协议文档 | 同 M1–M2 | 与首端同量级 |
| M4 可选 | 收件箱/报告/问答原生化、后台上传、推送、决策卡 | 按需 | 按需 |

对照：第一轮 MVP 范围（收件箱/核对/采集/来源/项目，含 Range 媒体）在同一模型下约 76 人日（约 15 周）；全量 15 页约 181 人日（约 8–9 个月）。

**口径与交叉核对**：三个角色各自建模——红队（现场子集 71 人日）、iOS（分项合计 49–64，范围含收件箱与播放器）、Android（现场 MVP 50–65）——落在"现场子集约 50–71 人日/端"。这是同锚点、同假设、范围不完全相同的**相关样本**，不是独立收敛，只说明数量级一致。维护者不熟 Kotlin/Swift 时按 ×1.5–2 读：竖切约 66–88 人日、现场子集约 75–140 人日；按每周 5 人日换算，竖切约 9 周、现场子集约 14 周。Android 角色指出：第一轮的"4–6 周"只在剔除测试、分享和上传队列后才成立。

### 8.6 竖切验收标准（建议）

1. 令牌门：首启输入、401 重入、Token 持久化（Keystore/Keychain）、**只走请求头**。
2. 幂等重试：断网后恢复，同 `operation_id` 重发，服务端只写一次，第二次返回与首次相同的响应；同 ID 不同内容得 409；可用回执查询。
3. 草稿与照片恢复：强杀进程后重开，**文字和照片都在**，令牌仍在。
4. 409 / 428：409 提示重读、不自动覆盖，**冲突 UI 本身列入验收**（两台设备并发改同一条目，后者必须看到冲突而不是静默覆盖）；428 视为客户端缺陷上报，不重试。
5. 相机：拍照后上传成功（iOS 必须 JPEG），附件 `state === "ready"` 后才能用于记录。
6. 离开前台后轮询停止。
7. 连到 cloud 节点时只读 UI 正确降级（403 `PERSONAL_CLOUD_READ_ONLY`）。

真机矩阵（最低 2 台起步、发布前 5 台）与每端完整验收清单见证据册 E.6。

**媒体前置实测**（不属竖切，但在任何原生播放之前）：API 34 模拟器 + >8 MiB 真实文件，拖过 4 MiB 边界后 `currentTime` 继续前进；同时给 H5 补一条同样的 Playwright 用例。

### 8.7 每端建议技术栈（参考，非决策）

| 端 | 建议 | 理由 |
|---|---|---|
| Web（主线） | 保持 React 19 现状 + 照片发件箱 + PWA 最小集 + 契约一致性测试 | 它是唯一有验证记录的移动路径，也是其余页面的承载者 |
| Android | Kotlin + Compose + Navigation Compose + OkHttp + kotlinx.serialization + Room + DataStore/Keystore + Media3/ExoPlayer + CameraX；**minSdk 建议 26** `[推断]`（API 28 起默认禁明文、Let's Encrypt 根证书 7.1.1 起受信、Maestro 只支持 29+；以所选 Compose BOM 下限为准 `[未验证]`） | 当前 Windows 开发机即可原生构建；`networkSecurityConfig` 放行 LAN 明文或改用 HTTPS。测试：JVM 单测每次提交跑，模拟器冒烟放 nightly（GitHub Linux runner $0.006/分钟，Free 计划每月约 2,000 分钟；macOS 约 10 倍） |
| iOS | Swift 5 模式起步 + SwiftUI + URLSession/Codable + Core Data（或 iOS 17+ 的 SwiftData）+ Keychain + AVPlayer + PHPicker/相机 + ImageIO 转 JPEG | Swift 6 语言模式是 opt-in，Xcode 26 新工程默认 MainActor 隔离需显式处理；swift-markdown-ui 已进维护模式；BGAppRefreshTask 由系统决定时机、最多 30 秒，不属 MVP |

### 8.8 交接包清单（M0 需交付给原生实现者）

- [ ] 竖切 10 个端点的黄金契约用例与回放命令（证据册 E.5）
- [ ] 现有 TS 类型（98 个）作为字段语义参考；协议层约 976 行 TS 是移植范围
- [ ] 写协议四套机制的文档与黄金样例（创建 / 重放 / 409 三码 / 428 / 回执 404）
- [ ] 错误分类表（§4.4）与附件约束（§4.5，含 HEIC → JPEG 做法）
- [ ] 本地可跑的测试夹具（`scripts/prepare_product_fixture.py` + manifest）
- [ ] 入库后的 PR 快速集清单、已知失败清单与排除命令
- [ ] 设计 tokens 表 + 19 张截图 + 交互规则文档（触控尺寸以代码为准）
- [ ] 示例库/脱敏数据与令牌配置说明（**必须配置非空 `auth_token`**，且要在采集入口令牌化之后再开，见 §10 第 8 条）
- [ ] 真机清单（证据册 E.6 的矩阵：最低 2 台起步、发布前 5 台）与签收表
- [ ] 隐私与数据说明（现场照片、家庭信息、局域网边界、设备备份排除规则）

---

## 9. 风险登记册（修订）

| ID | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | 无 API 契约导致三端漂移 | 中（两个原生端都出厂后升高） | 高 | 按竖切冻结 + 黄金夹具回放 |
| R2 | 幂等写实现错误导致重复记录 | **高**（手写实现） | 高 | 黄金样例 + 断网重试测试；协议点各带测试 |
| R3 | 读版本头/409 误用导致循环 | 中 | 中 | 版本头可选、仅 cloud 生效；专门集成测试 |
| R4 | iOS 零验证/无设备，验收停滞 | `[未验证]`（取决于有无 iPhone） | 高 | **先做真 iPhone H5 冒烟 + 主屏幕 Web App**；Mac + TestFlight 后置 |
| R5 | 把 WebView 壳当成原生，预算错配 | — | — | 路线 B 不再标"推荐"；先做 P0，再按 §8.2 四格表定 |
| R6 | 真机/多设备验证缺失 | 高 | 高 | 最低 2 台真机起步、发布前补到 5 台；模拟器指针报告与真机不符，不能替代 |
| R7 | 测试资产重建被低估 | 中 | 高 | 黄金夹具 + 复用服务端用例作判据 + 分层门禁 |
| R8 | 明文 HTTP / ATS / cleartext 踩坑 | **高**（必然） | 中 | HTTPS（Tailscale 的 `tailscale serve` 是候选之一 `[推断]`，是否启用须用户单独决定）；或窄域例外；iOS 还有本地网络权限弹窗 |
| R9 | 单令牌无设备概念，泄露风险 | **高** | 中 | 非空令牌 + 只走请求头 + 关访问日志；轮换会让全部设备失效且拦不住日志 |
| R10 | 无版本化，旧客户端被服务端变更打断 | 中 | 高 | 新增通用版本头（现状没有）+ 契约测试；侧载/TestFlight 时兼容窗口没有上界 |
| R11 | 后端同步/存储子系统复杂，原生端误触 | 低 | 高 | 客户端只暴露 62 条路由，永不调用 `/api/sync/*` |
| R12 | 上架合规成本（隐私/账号/备案）被忽略 | 中（仅上架时） | 高 | 默认内部分发；上架另立项 |
| R13 | CI 不是 PR 级门禁（全量 2.5h、无超时分片、19 个 e2e 只跑 4 个、无 Windows/lint/nightly） | 已发生 | 高 | PR 快速集 + 夜间全量 + 发布前双平台 |
| R14 | 媒体/读接口缺 ETag、HEAD、分页，原生体验与流量成本被低估；拖动撞 4 MiB 上限后的行为未实测 | 高 | 中 | 先做视频 ETag + If-Range + HEAD 与帧缓存头；API 34 模拟器实测"拖过 4 MiB 边界"；`/api/videos` 分页；是否放开上限待作者确认意图 |
| **R15** | 现场时 PC 休眠、断网或未监听 LAN：手机读写都不通；镜像只读；草稿 24 小时过期、照片必丢 | **高（结构性）** | 高 | 先回答"PC 是否常开、工地能否联网"（§10 F3）；任何客户端先做持久发件箱——**它只覆盖短暂断网**：PC 长期不在线时队列只增不排、PATCH 重发必 409、冷启动离线读不可用，需另做清单只读快照或明示不支持（见 §10 F3） |
| **R16** | 单人维护三线，每个功能放大 2–3 倍 | 高 | 高 | 原生只做竖切，其余留 Web |
| **R17** | 2.5 小时全量 + 顺序敏感（已出现一次）使 CI 无法充当 PR 安全网 | 已发生 | 中 | 产品面快速门禁、全量夜间跑、换序复跑 |
| **R18** | 原生端无法强制升级，服务端须长期兼容首个出厂协议 | 高 | 高 | 黄金契约即兼容下限，首个出厂构建永久进回归 |
| **R19** | 家庭多人共用单令牌：无写入归属；同条目并发**追加记录**都成功并按 `checked_at` 取末条（手机时钟漂移会覆盖较新观察）；并发 **PATCH 条目**则后者 409 | 中 | 中 | MVP 约定一人一条目；409 冲突 UI 列入验收；客户端提交前校时 |
| **R20** | iPhone 默认输出 HEIC，服务端只收 jpg/jpeg/png/pdf，原样上传即 415 | 上传路径不转码则必然 | 中 | 客户端转 JPEG；H5 路径是否自动转 JPEG 需真机确认 |
| **R21** | Safari `isComposing` 守卫不可靠，中文输入法下回车误发 | 高（iOS） | 中 | 改 CompositionEvent 跟踪；真机冒烟首项 |
| **R22** | iOS 线需要 Mac 与付费开发者账号；开发机是 Windows | `[未验证]` | 高 | 作为事实题先确认；v0 用不需要签名的 Web App；云构建可绕行但有成本与限制（证据册 C.7） |
| **R23** | 现场功能默认关闭（`personal_features_enabled` / `field_checks_enabled`），MVP 前提可能不成立 | 中 | 高 | 在真实实例查 `/api/capabilities`；本机两键存在但值未读 |
| **R24** | iOS 内部分发有持续成本：免费 Personal Team 签名 7 天过期、3 台设备、不能用 TestFlight；TestFlight 构建 90 天过期，要定期重装；外部测试的首个构建仍需 Beta App Review；给家人用必须付费账号 | 高（做 iOS 原生时） | 中 | 预算里写上"每 90 天一次重装/续签"；家人用默认走 Web App |

---

## 10. 拍板清单：先回答事实，再确认默认值

第一轮列了 8 个"决策题"。第二轮把它们还原成**用户真正需要回答的事实**，并给出评审团的推荐默认值。**默认值不是整包**：第 1 条第三轮改为"先做 P0"；第 8 条里的 `tailscale serve` 属于代理类工具，必须由你单独决定，不随本条接受。

**三个前置事实（决定一切排序）**

- **F1. 主力手机是 Android 还是 iPhone？** 家人呢？（决定哪端先做；仓库内现有移动线索偏向 iOS `[推断]`）
- **F2. 有没有 Mac？有没有付费 Apple 开发者账号（¥688/年）？**（决定 iOS 原生是否可行；v0 的 Web App 路线不需要。没有 Mac 时云 Mac、GitHub Actions macOS runner、Xcode Cloud 可绕行，各有成本与限制，见证据册 C.7）
- **F3. 家里 PC 是否常开？工地能否联网？手机今天实际是怎么连上 reno 的？**（决定"离线"与发件箱够不够用：发件箱只覆盖短暂断网；PC 常年关机则还要清单只读快照，或接受"现场只拍照、回家再录"）

另需三个影响工期、不影响方向的输入：**原生熟练度**（不熟 Kotlin/Swift 工期 ×1.5–2）、**每周能投入的人日**、**这件事相对"本地可用版与分批验收"的优先级**。

> 第二轮把 F3 写成"现场功能开关是否开启"。那是一条配置，查一眼 `/api/capabilities` 就有答案（本机两键存在、值未读），不需要拍板；已换下。现场功能若实际是关的，仍是开工前的检查项（R23）。

| # | 第一轮问法 | 真正要回答的事实 | 推荐默认值 | 何时重新评估 |
|---|---|---|---|---|
| 1 | 两端范围：全量还是现场子集 | 最近四次去工地，手机上打开 reno 各做了什么？ | **先做 P0**（Web 线前置，§8.3）；P0 之后默认做**现场竖切**（登录 + 清单列表/详情 + 拍照记录），其余 WebView | 竖切验收后按使用情况扩页——目前没有使用埋点，要先加或在冒烟里人工记录 |
| 2 | 分发方式 | F2；家人手机能否装非商店应用？ | **内部分发**：Android 自签 sideload；iOS 先 Web App，原生后 TestFlight（内部测试 100 人免审，但家人须是 App Store Connect 用户；构建 90 天过期）或 Ad Hoc（100 台/年）；不上架。免费 Personal Team 7 天过期、3 台、不能用 TestFlight，给家人用必须付费账号 | 决定上架时另立项 |
| 3 | iOS 是否先用 WKWebView 过渡 | 现在从抖音/B 站 App 把视频弄进 reno 的实际操作、频率、卡点？ | **iOS v0 = 真机 H5 冒烟 + 主屏幕 Web App + 分享面板快捷指令**；原生只做竖切，等出现"必须原生入口"的需求再做 | 出现必须原生入口的需求 |
| 4 | 是否引入 KMP | 两条原生线几个人维护、各投入多少人月？ | **不上**；协议层用黄金夹具共享 | 两端同期开发且 ≥2 人 |
| 5 | 离线是否硬需求 | 工地手机能否联网？家里 PC 是否常开？记录能否回家再补？ | **不做通用离线同步**；任何客户端先做持久发件箱（两级队列：待上传照片、未确认写；不过期）——**只覆盖短暂断网** | PC 无法常开：发件箱只增不排，另做清单只读快照，或接受"回家再录" |
| 6 | 是否现在加 `/api/v1` | 除前端外还有谁在调 `/api`（书签、快捷指令、脚本）？ | **现在不加**：用契约测试 + **一个尚不存在的通用版本头**（现在只有令牌头与个人域读版本头，需新增）+ 黄金夹具；双前缀挂载不是零改动（`PersonalRoute` 硬编码路径） | 首个原生端出厂前 |
| 7 | 是否补后端小改 | 4 MiB 的 Range 上限当初为什么这样设计？ | **做**：视频 ETag + If-Range + HEAD、帧缓存头、`/api/videos` 分页、错误码渐进统一。**不做**：JSON 增量。**待定**：放开 4 MiB（先实测拖动，再由作者确认意图） | 实测证明拖动后停播时 |
| 8 | 认证中长期方案 | 除你之外谁会用（家人/工长），只看还是要写？手机能否常驻 Tailscale？ | **分三步，第 ③ 步须你单独同意**：① 先把采集入口令牌化（书签与快捷指令加 `X-Reno-Token`），**然后**再设非空 `auth_token`——顺序反了会把书签和快捷指令一起打断 ② 保持 `127.0.0.1` bind，关访问日志、媒体只走请求头 ③ HTTPS：候选之一是 Tailscale 的 `tailscale serve` `[推断]`，属代理类工具，**启用与否由你单独决定** | 非 tailnet 设备访问、设备丢失、多人共用 → 设备令牌 |

---

## 附录 A：86 条路由全表

（编译自静态扫描，路径为装饰器原始值；`/api/sync-status` 由 `status_router` 注册，前缀同为 `/api`）

| 模块 | 方法 | 路径 | 行 |
|---|---|---|---|
| api | GET | `/frame/{video_id}/{ms}` | `app/api.py:31` |
| api | GET | `/video/{video_id}/file` | `app/api.py:69` |
| api | GET | `/video/{video_id}/events` | `app/api.py:85` |
| api | POST | `/import` | `app/api.py:144` |
| api | POST | `/import-batch` | `app/api.py:188` |
| api | POST | `/decision` | `app/api.py:228` |
| api | GET | `/reviews` | `app/api.py:252` |
| api | GET | `/capabilities` | `app/api.py:264` |
| api | POST | `/ask` | `app/api.py:304` |
| api | GET | `/videos` | `app/api.py:354` |
| api | GET | `/videos/{video_id}/meta` | `app/api.py:386` |
| api | GET | `/conflicts` | `app/api.py:410` |
| api | GET | `/facets` | `app/api.py:436` |
| api | GET | `/reports` | `app/api.py:451` |
| api | GET | `/health` | `app/api.py:465` |
| api | POST | `/config/model` | `app/api.py:489` |
| api | GET | `/search` | `app/api.py:509` |
| api | POST | `/compare` | `app/api.py:609` |
| api | GET | `/compare` | `app/api.py:629` |
| task | POST | `/tasks` | `app/task_api.py:34` |
| task | GET | `/tasks` | `app/task_api.py:48` |
| task | GET | `/tasks/{job_id}` | `app/task_api.py:59` |
| task | POST | `/jobs/{job_id}/retry` | `app/task_api.py:72` |
| task | POST | `/jobs/{job_id}/pause` | `app/task_api.py:83` |
| task | POST | `/jobs/{job_id}/resume` | `app/task_api.py:93` |
| task | GET | `/reports/meta` | `app/task_api.py:105` |
| budget | GET | `/budget` | `app/budget_api.py:129` |
| budget | POST | `/budget/home/pause` | `app/budget_api.py:173` |
| budget | POST | `/budget/home/resume` | `app/budget_api.py:178` |
| budget | POST | `/config/budget` | `app/budget_api.py:183` |
| checklist | GET | `/projects/{project_id}/checklists` | `app/checklist_api.py:16` |
| checklist | POST | `/projects/{project_id}/checklists` | `app/checklist_api.py:21` |
| checklist | POST | `/projects/{project_id}/checklists/share-preview` | `app/checklist_api.py:26` |
| checklist | GET | `/checklists/{instance_id}` | `app/checklist_api.py:38` |
| checklist | PATCH | `/checklists/{instance_id}` | `app/checklist_api.py:43` |
| checklist | PATCH | `/checklist-items/{item_id}` | `app/checklist_api.py:48` |
| checklist | GET | `/checklist-items/{item_id}/revisions` | `app/checklist_api.py:53` |
| checklist | POST | `/checklist-items/{item_id}/checks` | `app/checklist_api.py:58` |
| personal | GET | `/projects/default` | `app/personal_api.py:68` |
| personal | PATCH | `/projects/{project_id}` | `app/personal_api.py:73` |
| personal | GET | `/projects/{project_id}/decision-cards` | `app/personal_api.py:78` |
| personal | POST | `/projects/{project_id}/decision-cards` | `app/personal_api.py:84` |
| personal | GET | `/decision-cards/{card_id}` | `app/personal_api.py:89` |
| personal | PATCH | `/decision-cards/{card_id}` | `app/personal_api.py:94` |
| personal | GET | `/decision-cards/{card_id}/revisions` | `app/personal_api.py:99` |
| personal | POST | `/decision-cards/{card_id}/evidence` | `app/personal_api.py:104` |
| personal | GET | `/decision-cards/{card_id}/export` | `app/personal_api.py:109` |
| personal | GET | `/decision-cards/{card_id}/export.md` | `app/personal_api.py:110` |
| personal | POST | `/projects/{project_id}/decision-cards/export` | `app/personal_api.py:116` |
| personal | POST | `/projects/{project_id}/decision-cards/share-preview` | `app/personal_api.py:125` |
| personal | GET | `/projects/{project_id}/sources` | `app/personal_api.py:138` |
| personal | POST | `/projects/{project_id}/sources` | `app/personal_api.py:143` |
| personal | GET | `/sources/{source_id}` | `app/personal_api.py:148` |
| personal | PATCH | `/sources/{source_id}` | `app/personal_api.py:153` |
| personal | GET | `/sources/{source_id}/revisions` | `app/personal_api.py:158` |
| personal | POST | `/sources/{source_id}/attachments` | `app/personal_api.py:163` |
| personal | GET | `/attachments/{attachment_id}/file` | `app/personal_api.py:169` |
| personal | GET | `/operations/{operation_id}` | `app/personal_api.py:174` |
| authority | GET | `/status` | `app/personal_authority_api.py:224` |
| mirror | POST | `/prepare` | `app/personal_mirror_api.py:248` |
| mirror | POST | `/commit` | `app/personal_mirror_api.py:253` |
| mirror | POST | `/receipt` | `app/personal_mirror_api.py:258` |
| mirror | POST | `/attachment` | `app/personal_mirror_api.py:298` |
| reconciliation | GET | `/reconciliation` | `app/reconciliation_api.py:36` |
| reconciliation | GET | `/reconciliation/export` | `app/reconciliation_api.py:47` |
| sync | POST | `/source/continuity` | `app/sync_api.py:233` |
| sync | POST | `/source/register` | `app/sync_api.py:244` |
| sync | POST | `/source/dispose` | `app/sync_api.py:250` |
| sync | POST | `/source/readmit` | `app/sync_api.py:261` |
| sync | GET | `/handshake` | `app/sync_api.py:272` |
| sync | POST | `/heartbeat` | `app/sync_api.py:297` |
| sync | POST | `/pull` | `app/sync_api.py:346` |
| sync | POST | `/uploads/prepare` | `app/sync_api.py:401` |
| sync | POST | `/uploads/verify` | `app/sync_api.py:423` |
| sync | POST | `/uploads/abandon` | `app/sync_api.py:437` |
| sync | POST | `/uploads/receipt` | `app/sync_api.py:451` |
| sync | POST | `/push` | `app/sync_api.py:457` |
| sync | POST | `/media` | `app/sync_api.py:511` |
| sync | GET | `/sync-status` | `app/sync_api.py:574` |
| classic | GET | `/` | `app/pages.py:21` |
| classic | GET | `/videos/{video_id}` | `app/pages.py:44` |
| classic | GET | `/conflicts` | `app/pages.py:58` |
| classic | GET | `/search` | `app/pages.py:81` |
| classic | GET | `/reports` | `app/pages.py:107` |
| classic | GET | `/collect` | `app/pages.py:118` |
| main | GET | `/{full_path:path}` | `app/main.py:178` |

## 附录 B：页面 → API 依赖矩阵

> 由前端页面源码与 `lib/` 调用静态推导（未运行时抓包）；全站端点字面量去重约 48 个，计入动态构造后 SPA 实际消费约 56 个端点 `[估算]`。原生实现前以 M0 契约 spec 为准。第二轮已更正采集助手路径、来源页相机入口与决策详情的 share-preview 三处。

| 页面 | 主要 API | 轮询/防抖 | 本地存储 | 媒体 | 移动端行为 |
|---|---|---|---|---|---|
| 收件箱 | `GET /api/videos`、`GET /api/health`；`POST /api/import`、`POST /api/import-batch` | videos 3s 自适应；health 聚焦刷新 | URL（q/status/sort） | — | 导入弹窗 <md 全屏、不自动弹键盘、剪贴板点按才读 |
| 工作台 | `GET /api/videos/{id}/meta`、`GET /api/video/{id}/events`；`GET /api/video/{id}/file`、`GET /api/frame/{id}/{ms}` | 无查询轮询；播放约 4Hz 本地状态 | `reno-wb-atoms-w`；URL `?t=ms` | video + 证据帧 img | <lg Tab 切「知识/证据」、clamp 高度、原子侧栏仅 lg+ |
| 搜索 | `GET /api/search?q&category&space&stage&dimension&page&page_size`、`GET /api/facets` | 350ms 防抖 + `useDeferredValue` + IME 守卫；facets stale 10min | URL 全部筛选 | — | <768 不 autoFocus（防弹键盘） |
| 对比 | `GET /api/compare` 或 `POST /api/compare`（带条件快照） | — | sessionStorage 会话草稿 | — | 单列 |
| 问答 | `POST /api/ask`；`GET /api/videos` | — | sessionStorage 会话草稿（≤20 条/512 KiB/24h） | — | 隐藏底栏；`100svh`；Enter 带 `isComposing` 守卫（**Safari 上已知不可靠**） |
| 争议复核 | `GET /api/conflicts`、`/api/capabilities`、`/api/tasks`、`/api/reviews`；`POST /api/tasks`、`/api/decision` | tasks 2s/15s | — | — | <md A/B 堆叠；主操作 41.25px |
| 复核对账 | `GET /api/reconciliation`、`/api/reconciliation/export` | `keepPreviousData` | URL 筛选 | — | 原因按钮两列、`min-h-11` |
| 报告 | `GET /api/reports`、`/api/reports/meta`、`/api/capabilities`、`/api/tasks`；`POST /api/tasks`、`/api/jobs/{id}/{retry,pause,resume}` | meta 2s/15s；tasks 2s/15s | `?r=` 阅读态 | Markdown 禁远程图；blob `.md` 下载；`window.print()` | 目录/正文按 CSS 断点切换；阅读态隐藏底栏 |
| 采集助手 | `GET /api/health`、`/api/sync-status`、`/api/budget`、`/api/tasks`；`POST /api/config/model`、`/api/config/budget`、`/api/budget/home/{pause,resume}`、`/api/tasks`、`/api/jobs/{id}/*` | sync 3s/15s；budget 3s/15s；tasks 2s/15s | — | — | iPhone/Safari 文案 + 一键复制 |
| 我的装修 | `GET /api/capabilities`、`/api/projects/default`、`/api/projects/{id}/decision-cards`；`PATCH /api/projects/{id}`；`GET /api/operations/{id}` | capabilities 30s + 焦点刷新 | 草稿/回执仅内存 | — | 全屏弹窗、sticky 操作条 |
| 决策列表 | `GET /api/projects/{id}/decision-cards`、`/api/facets`；`POST /api/projects/{id}/decision-cards/export`、`…/share-preview` | — | URL 筛选；选择集内存 | — | 多选、预览弹窗全屏 |
| 决策详情 | `GET /api/decision-cards/{id}`、`/revisions`、`/export`、`/api/projects/{id}/sources`；`PATCH /api/decision-cards/{id}`；`POST /evidence` | — | 草稿内存 | Markdown 禁图；blob `.md` 下载 | 全屏弹窗 + sticky 底栏（分享预览只在列表页） |
| 来源 | `GET /api/projects/{id}/sources`、`/api/sources/{id}`；`POST /api/projects/{id}/sources`、`/api/sources/{id}/attachments`（multipart）；`PATCH /api/sources/{id}`；`GET /api/attachments/{id}/file` | — | File 仅内存 | img blob 预览、JPEG/PNG/PDF 10/20 MiB；**无相机入口** | 相机只在清单详情的条目里 |
| 清单列表 | `GET /api/projects/{id}/checklists`、`/api/search`（候选）、`/api/projects/{id}/sources`；`POST /api/projects/{id}/checklists` | — | — | — | sticky 提交条；全屏弹窗 |
| 清单详情 | `GET /api/checklists/{id}`；`PATCH /api/checklist-items/{id}`、`/api/checklists/{id}`；`POST /api/checklist-items/{id}/checks`、`/share-preview`、`/api/sources/{id}/attachments` | — | sessionStorage 字段草稿 + IndexedDB 严格事务（24h/512 KiB）+ localStorage 恢复备份；照片仅内存 | 相机照片 `capture="environment"` | 全屏弹窗、sticky 操作条 |

## 附录 C：文档索引（现行 / 历史 / 过时）

| 类别 | 文档 |
|---|---|
| 现行规范 | `docs/frontend-design-system.md`、`docs/frontend-style-rules.md`、`docs/mobile-h5.md`、`docs/mobile-h5-checklist.md`、`docs/known-failures.md` |
| 报告/验收 | `docs/mobile-h5-test-report.md`、`docs/frontend-testing.md`（部分过时）、`docs/robustness-report.md` |
| 历史交接 | `docs/AGENT-HANDOFF-2026-11-*.md`、`docs/HANDOFF.md`（320 KB，按需 grep；其中"没有 CI"的表述已于 2026-12-01 改为"CI 存在但未当门禁"） |
| 设计/同步 | `docs/sync-plan.md`（164 KB）、`docs/deploy.md`（82 KB）、`docs/ask-ranking.md` |
| 大计划 | `docs/plans/`（142 个文件，含 2.5 MB 的产品演进文档） |
| 截图 | `docs/mobile-h5-screenshots/`（19 张） |
| 本基线的评审证据 | `docs/pre-multiclient-review-2026-12-01.md`（第二轮 7 个独立角色的更正表、明细表与证据） |

## 附录 D：术语表

- **原子（atom）**：从视频中抽取的一条可追溯知识，带模态、极性、空间/阶段/维度等受控词表。
- **证据事件（event）**：时间轴上的 ASR/OCR/VIS 片段，`ms` 为起点。
- **冲突（conflict）**：两条原子在同一问题上的对立判断，需要人工裁决。
- **决策卡（decision card）**：带证据快照、修订史与分享预览的个人决策记录。
- **核对清单（checklist）**：现场核对条目集合，条目有判据、记录与快照哈希。
- **operation_id**：个人域写操作的幂等键，客户端生成，重试必须复用且信封逐字段相同。
- **primary_epoch**：个人域主库世代，个人域写请求必须携带。
- **personal read version**：个人域读取版本，**可选**请求/响应头；仅 cloud 节点比较，不一致 409。
- **mirror**：个人域的只读镜像模式，云端节点用；对个人域写一律 403。
- **竖切（vertical slice）**：一条端到端可验收的最小功能链路（登录 → 清单 → 拍照记录 → 回执），是第二轮建议的首个原生范围。
- **持久发件箱（outbox）**：客户端把待上传照片与未确认写落盘、不过期，联网后原信封重发的本地队列。

---

*第一轮：2026-12-01 静态基线（未运行产品代码、未改源码）。第二轮：同日 7 个独立评审 agent 复核并修订，主持人为修复 CI 运行了定向 pytest（见证据册 §H.5）。第三轮：同日对修订稿做事实核对与红队复审并处置（证据册 §H.7）。后续如有决策变化，请在本文件上修订并注明日期；各角色的原始证据以证据册为准。*
