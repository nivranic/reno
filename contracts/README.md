# 跨端契约夹具（M0）

这里冻结 reno 现场竖切（M1）的 **10 个端点**，供 Web、iOS、Android 共用。目录与样例沿用证据册 E.5；代码不引入 Pydantic，`app/` 不改。

## 目录

```
contracts/
  README.md                 本文件：目录、格式、录制/校验方法
  protocol.md               协议正文：10 端点、写语义、错误表、鉴权、附件
  cases/<domain>/<name>.json 每条：请求 + 黄金响应 + 变体
tests/contract/
  conftest.py               隔离库与标准场景（项目、来源、清单、条目、附件、一条记录）
  test_contract_golden.py   参数化回放；录制模式重写黄金文件
  test_contract_scope.py    冻结范围与录制完整性
frontend/src/lib/contract-golden.test.ts
                            Vitest 读同一批 JSON，走现有 DTO 辅助函数
```

## 黄金样例格式

```json
{
  "id": "writes.create-source",
  "description": "给人读的语义说明",
  "method": "POST",
  "path": "/api/projects/<project_id>/sources",
  "request": {
    "headers": {"Content-Type": "application/json"},
    "body": {"operation_id": "aaaa…", "primary_epoch": "<epoch>", "changes": {"title": "…"}}
  },
  "expected": {"status": 201, "headers": {"content-type": "application/json"}, "body": {"source": {"source_id": "<uuid>"}}},
  "variants": [
    {"name": "same-envelope-replay", "request": {…}, "expected": {"same_as": "main"}},
    {"name": "stale-base-revision", "request": {…}, "expected": {"status": 409, "body": {"code": "REVISION_CONFLICT"}}}
  ]
}
```

- **占位符**：`<project_id>`、`<source_id>`、`<checklist_id>`、`<item_id>`、`<item_criteria_hash>`、`<attachment_id>`、`<epoch>`、`<source_operation_id>` 等由 `tests/contract/conftest.py` 建场景后替换。请求与路径都可使用。
- **已归一化的值**：UUID → `<uuid>`，ISO 时间 → `<timestamp>`，64 位十六进制 → `<sha256>`，`vN:<64hex>` 指纹 → `<fingerprint>`，`personal_read_version` → `<personal_read_version>`，`ETag`/`Content-Length` → `<etag>`/`<length>`。因此同一份黄金文件可在不同临时库重复回放。
- **二进制响应**（附件文件）记录 `body_sha256` 与 `byte_size`，不把图片塞进 JSON；`expected.binary: true` 标记。
- `expected.same_as: "main"` 表示重放必须与首次响应体、状态码完全相同；头部仍单独比对。
- 只记录与客户端兼容有关的响应头（`content-type`、`cache-control`、`etag`、`accept-ranges`、`content-length`、`content-range`），不承诺其余头部。

## 录制与校验

```bash
# 校验（CI / PR）
.venv/Scripts/python -m pytest -q tests/contract

# 重新录制；产物 diff 进评审，不要只看测试绿
CONTRACT_RECORD=1 .venv/Scripts/python -m pytest -q tests/contract
# PowerShell 写法：
$env:CONTRACT_RECORD="1"; .venv\Scripts\python -m pytest -q tests/contract

# TS 侧同批回放（在 frontend 目录）
npx vitest run src/lib/contract-golden.test.ts
```

`CONTRACT_RECORD` 不是 `RENO_*`，因为 `tests/conftest.py` 会清理所有 `RENO_*` 环境变量。

录制用的是 `TestClient` 对真实 FastAPI 应用，不是另写一套假响应。标准场景在 `conftest.py` 里固定：默认项目、一个 `site_photo` 来源、一份含单条目的清单、一张 4×4 PNG 附件、一条 `unable_to_verify` 记录。

## 原生端怎么用

- 把 `contracts/` 挂为测试资源；按 `expected.status`/`expected.body` 解码，`volatile` 占位符之外必须全等。
- 变体就是协议行为测试：同信封重放、同编号不同内容、旧条目版本、缺版本、401、404、415。
- 不要求每个原生客户端复制 Python 场景；只要求它们的请求体与 `request` 一致，响应解码与 `expected.body` 一致。
- 新增/修改端点时先改黄金文件，再改三端实现；**未列入 `cases/` 的路由不承诺兼容**（见 `protocol.md` 末节）。
