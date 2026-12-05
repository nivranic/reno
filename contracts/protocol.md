# 现场竖切协议（冻结版，M0）

本文件与 `cases/` 一起构成客户端兼容判据。服务端实现现状来自 `docs/pre-multiclient-baseline-2026-12-01.md` §4 与证据册 A/E；**代码行为优先于本文字**，文字与黄金文件冲突时以黄金文件为准并修文档。

## 1. 冻结的 10 个端点

| # | 方法 | 路径 | 鉴权 | 幂等 | 版本 | 成功 |
|---|---|---|---|---|---|---|
| 1 | GET | `/api/capabilities` | 配置了 `auth_token` 时必需 | 天然只读 | — | 200 |
| 2 | GET | `/api/projects/default` | 同上 | 天然只读 | — | 200 |
| 3 | GET | `/api/projects/{project_id}/checklists?offset=&limit=` | 同上 | 天然只读 | 可选读版本头 | 200 |
| 4 | GET | `/api/checklists/{instance_id}` | 同上 | 天然只读 | 可选读版本头 | 200 |
| 5 | GET | `/api/projects/{project_id}/sources?offset=&limit=` | 同上 | 天然只读 | 可选读版本头 | 200 |
| 6 | GET/HEAD | `/api/attachments/{attachment_id}/file` | 同上 | 天然只读 | — | 200（Range 206） |
| 7 | POST | `/api/projects/{project_id}/sources` | 同上 | `operation_id` | — | 201 |
| 8 | POST | `/api/sources/{source_id}/attachments` | 同上 | `X-Operation-Id` + `X-Primary-Epoch` | — | 201 |
| 9 | POST | `/api/checklist-items/{item_id}/checks` | 同上 | `operation_id`，且 `base_revision` 必填 | 条目版本 | 201 |
| 10 | GET | `/api/operations/{operation_id}` | 同上 | 天然只读 | — | 200 |

分页默认 `offset=0`、`limit=30`；`limit` 上限由服务端决定，客户端不要假设能一次取全。

## 2. 写协议

### 2.1 个人域 JSON 信封（端点 7、9，以及未冻结的其余个人域写）

```json
{"operation_id": "<uuid>", "primary_epoch": 1, "base_revision": 1, "changes": {…}}
```

- 只允许这四个键，多一个即 400 `INVALID_REQUEST`；`changes` 必须是对象。
- `operation_id` 必填，必须是 UUID；客户端用 `crypto.getRandomValues` 生成，不依赖 LAN HTTP 下不可用的 `randomUUID`。
- `primary_epoch` 必填且必须等于当前 `capabilities.primary_epoch`；不等或类型不对 → 409 `PRIMARY_CHANGED`（带当前 `primary_epoch`）。
- `base_revision`：PATCH 类与**追加核对记录**必填；缺失 → 428 `REVISION_REQUIRED`；不匹配 → 409 `REVISION_CONFLICT`（带 `current_revision`）。创建类（建来源、建清单）忽略该字段。
- **请求哈希覆盖整个信封**。结果未知时原样保留并重发同一信封；改了任一字段再用同一 `operation_id` → 409 `IDEMPOTENCY_KEY_REUSED`。
- 同键同参**重放原响应体与原状态码**（建来源/追加记录均为 201），不重新执行副作用。
- 失败的写没有回执；回执只能证明已提交。
- 追加核对记录**不改条目 `revision`**；两个设备可并发追加，“当前结果”按 `checked_at` 取末条，手机时钟漂移会改变语义。

### 2.2 附件上传（端点 8）

- 请求头 `X-Operation-Id`（必填 UUID）与 `X-Primary-Epoch`（必填整数）替代 JSON 信封；没有 `base_revision`。
- 同编号同文件重放 → 首次 201；同编号不同文件 → 409 `IDEMPOTENCY_KEY_REUSED`。
- `413` 体积超限；`415` 类型/魔数不符。转码后必须换**新的** `operation_id` 重传。
- multipart 字段名固定为 `file`；`filename` 的扩展名与 part 的 `Content-Type` 必须同时匹配。

### 2.3 其余三套机制（M0 不冻结，原生不要依赖）

| 域 | 键 | 缺键行为 | 冲突 |
|---|---|---|---|
| 导入/任务 `/api/import`、`/import-batch`、`/api/tasks`、`/api/jobs/{id}/retry` | `request_id` 可选 | 服务端生成新 id，重复提交会重复执行 | 409 `IDEMPOTENCY_KEY_REUSED`、`TASK_SCOPE_BUSY`、`TASK_NOT_RETRYABLE` |
| 裁决 `POST /api/decision` | `event_id` 或 `operation_id` 可选 | 重复决定 | 409 `IDEMPOTENCY_KEY_REUSED`、`EVIDENCE_CHANGED` |
| 预算 `/api/config/budget`、`/api/budget/home/pause|resume` | **无幂等键** | 超时同修订重试 → 409，必须重读 | 400/409/413/503 |
| 置位类 pause/resume、`/api/config/model` | 无，天然幂等 | — | 409/400 |

### 2.4 读版本头

- 请求头 `X-Reno-Personal-Read-Version`，可选。
- 只有 cloud 镜像节点读取；非 cloud 节点完全忽略。
- 有头且不是 64 位小写 hex → 400；有头且与当前版本不等 → 409 `VERSION_CHANGED`（cloud 镜像）。
- 非 cloud 节点完全不读该头；`cases/reads/checklist-detail.json` 的 `read-version-header-ignored-on-local` 变体用全零版本头验证仍是 200。
- 读响应同时返回 `personal_read_version` 字段；`response_status`/写响应里为 `null`。
- 原生端可先不发送；要实现离线一致性时再按“发送上次响应里的版本，409 后重读”实现。

## 3. 错误分类

个人域错误体把 `detail`（中文，可直接展示）与 `code` 并列，并带 `personal_read_version: null`：

```json
{"detail": "条目已修订，请保留观察并核对新版本", "code": "REVISION_CONFLICT", "current_revision": 1, "personal_read_version": null}
```

| 状态 | 典型 code | 客户端动作 |
|---|---|---|
| 400 | `INVALID_REQUEST` | 不重试，修请求 |
| 401 | 无 code，`{"detail":"unauthorized"}` | 清本地令牌，回令牌输入门，重试一次 |
| 403 | `PERSONAL_CLOUD_READ_ONLY`、`READ_ONLY_REPLICA`、`CAPABILITY_DISABLED`、`PERSONAL_MIRROR_READ_DISABLED` | 重读 capabilities，禁用对应写/读 UI |
| 404 | `NOT_FOUND` | **回执 404 ≠ 写入失败**：保留原 `operation_id` 重发或延迟再查 |
| 409 | `REVISION_CONFLICT`(+`current_revision`)、`PRIMARY_CHANGED`(+`primary_epoch`)、`EVIDENCE_CHANGED`(+`changed_ref_ids`)、`IDEMPOTENCY_KEY_REUSED`、`OPERATION_IN_PROGRESS`、`CHECKLIST_ARCHIVED`、`VERSION_CHANGED` | 冲突类重读后人工合并，不自动覆盖；编号复用换新 id；进行中延迟重试 |
| 413 | `INVALID_REQUEST`（信封 >256 KiB）、`ATTACHMENT_TOO_LARGE` | 压缩/换小文件 |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | 转 JPEG/PNG/PDF 后用新 `operation_id` |
| 422 | `INVALID_REQUEST`、`CRITERIA_INCOMPLETE` | 不重试，补字段或保留观察 |
| 428 | `REVISION_REQUIRED` | 补 `base_revision`，换新 `operation_id`；视为客户端缺陷 |
| 429 | 无 code，`rate limited, retry in a minute` | 退避 ≥60 s |
| 416 | 无 code，`invalid Range header` | 改整取 |
| 500 | 无 JSON 保证 | 无法判断是否已写：保留原信封重发或查回执 |
| 503 | `SCHEMA_UPGRADE_REQUIRED`、`STORAGE_*`、`FRAME_CACHE_*`、`PERSONAL_PRIMARY_UNAVAILABLE` | 退避重试，保留原 `operation_id` |

黄金文件覆盖：401、403（`READ_ONLY_REPLICA`，替换本地 node identity 模拟只读副本）、404、409（`IDEMPOTENCY_KEY_REUSED`、`REVISION_CONFLICT`、`EVIDENCE_CHANGED`）、428、415、400、503。503 用 `receipts/operation.json` 的 `primary-unavailable` 变体：临时移除本地 `node-identity.json` 后查回执，返回 `PERSONAL_PRIMARY_UNAVAILABLE`；不是存储故障的穷尽覆盖。

## 4. 回执

`GET /api/operations/{operation_id}` →

```json
{"operation_id": "…", "scope": "project:<uuid>:sources:create", "response_status": 201,
 "response": {…首次响应体…}, "created_at": "…", "personal_read_version": null}
```

- 回执无限保留、无清理；`response` 是首次响应体，包含当时的 `personal_read_version: null`。
- 404 只表示“尚未查到”，有歧义：从未提交 vs 还没到达。用原 `operation_id` 重发来区分。
- 非主实例 403 `READ_ONLY_REPLICA`；cloud 写域 403。

## 5. 令牌与媒体鉴权

- 配置了 `auth_token` 时，所有 `/api` 都过门；原生端**只用请求头** `X-Reno-Token`。
- `?token=` 查询参数是为浏览器 `<video>`/`<img>` 无法加头而保留的兼容路径；它会进代理/访问日志，原生端不得使用，也不得把令牌写进 URL、日志或截图。
- 401 的 `detail` 固定为 `unauthorized`；客户端清令牌后重试一次，不做无限循环。
- 媒体文件同样走 `/api` 门；附件下载需要 `X-Reno-Token`。Range/If-Range/HEAD 的行为见 `cases/media/attachment-file.json`。
- 令牌无过期、无设备粒度；这是当前单/家庭自用部署的已知限制，不是 M0 要解决的鉴权体系。

## 6. 附件约束

- 接受 `.jpg`、`.jpeg`、`.png`、`.pdf`；扩展名与 MIME 必须同时匹配，且魔数校验通过。
- 图片 ≤10 MiB，PDF ≤20 MiB；像素总数 >4000 万 → 415。
- HEIC 不接受：iPhone 拍照必须转 JPEG/PNG，错误文案明确写“HEIC 请先转为 JPEG/PNG”。
- 上传成功返回 `state: "ready"`；只有 ready 且 `readable` 的附件才能被检查记录引用。`staging`/`failed` 不可引用。
- 读取附件用 `GET /api/attachments/{attachment_id}/file`；支持 `HEAD`、`Range`、`If-Range`，不匹配的 `If-Range` 返回整文件 200。

## 7. 不承诺的 52 条

按基线 §8.4 的 62 条客户端面路由口径，本目录只冻结 10 条；其余 **52 条不承诺兼容**，不得据此排原生工作量：

- 决策卡、导出、分享预览、证据刷新；
- 搜索、对比、问答、收件箱、报告、工作台、视频/帧/字幕；
- 清单/条目的创建与修订、来源编辑、附件列表/删除；
- 采集助手、模型/预算配置、同步/权威状态、任务与导入。

M2 扩页时，先把要用的端点补进 `cases/`，再改三端；未补之前，服务端可自由改动这些路由。
