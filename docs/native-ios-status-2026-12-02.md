# Reno iOS 客户端 · 状态记录（2026-12-02）

> 范围：`native/ios` 的竖切：连接设置 → `/api/capabilities` → 默认项目 → 清单列表 → 清单详情 → 追加一条检查记录（`POST /api/checklist-items/{id}/checks`），文本/照片记录落盘发件箱（§4.7），未提交表单草稿可恢复（§4.8）。
> 不做：登录账号体系、真机安装、生产库写入；照片发件箱已接失败入队/重试和模拟器强杀恢复（§4.7），后台重试未验证；相机入口已接但未真机实拍，见 §4.6；附件协议管道和相册选择已接，见 §4.3、§4.4；隔离 QA 真实服务上传见 §4.5，隔离 QA 服务的真实写入见 §4.1。
> 记录原则：只写实际执行过的验证；stub 结果和真实 Windows 服务结果分开写。

## 1. 结论

第一切片已从 Mac 工作区取回并纳入本仓库 `native/ios`，并补了单条检查记录的写路径。在 Mac 上：

- Debug 构建通过；
- Release 构建通过（`BUILD SUCCEEDED`，仅验证编译，不验证 Release 的局域网 ATS）；
- 63 个单测 + 14 条 XCUITest 通过（连本机 stub；2026-12-03 复跑 63 + 14，0 failures，UI 366.8s）；401/403、追加记录、409 冲突、文本发件箱、照片失败入队/重试/强杀恢复、未提交草稿重启恢复和 30 天过期、前台联网恢复重试、失败发件箱批量清空（含确认/空状态 UI）和手动重试、发件箱 50 条 + 200 MB 照片容量上限、相机入口隐藏和模拟器真实 Keychain 清理已覆盖，真机 Keychain 仍待。
- 另在隔离 QA 实例上跑通一次真实 FastAPI + SQLite 的 iOS UI 追加记录：独立 `RENO_DATA_DIR`、不碰仓库 `data/reno.db`，回读说明成功；同信封重放 201、旧 `base_revision` 409（带 `current_revision`）、同 `operation_id` 不同内容 409 `IDEMPOTENCY_KEY_REUSED`、回执 200。第二十轮又在新的隔离 QA 根上跑通照片发件箱成功路径和上传途中强杀恢复，见 §4.9。
- 通过 SSH 反向隧道连真实 Windows API（生产默认项目），`/api/capabilities`、`/api/projects/default`、清单列表均返回 200；
- 生产默认项目当前没有清单，所以生产服务只验证到“空列表”，非空列表/详情仍只有 stub 级验证；生产库写入未跑。

没有做真机、Release 的局域网 ATS、生产 Windows 服务器的 401/403、真机 Keychain 清理、生产库写入、真机相机实拍/权限、照片发件箱的后台重试、生产/真机相册上传。照片发件箱和未提交草稿的模拟器强杀/重启恢复已跑，见 §4.7、§4.8；隔离 QA 真实服务上的照片发件箱成功路径和上传途中强杀恢复见 §4.9。

## 2. 代码位置与结构

```text
native/ios/
  Reno.xcodeproj/          手写工程，objectVersion 56，app + unit test + UI test
  Reno/App/                RenoApp.swift, AppModel.swift
  Reno/Core/               APIClient.swift, APIError.swift, KeychainStore.swift, Models.swift
  Reno/Features/           Connect, ChecklistList, ChecklistDetail
  RenoTests/               63 个单测 + 四份契约字段子集 fixture
  RenoUITests/             14 条 UI 测试（连接→列表→详情、401、403、追加记录、409 冲突、发件箱、照片失败重试、照片重启恢复、上传途中强杀、草稿清空）
  Tools/stub_server.py     只读 + 单条检查写回显 stub，默认 127.0.0.1:18765
  debug/                   截图（gitignore）
```

- 部署目标 iOS 17.0，Swift 5 语言模式，无第三方依赖。
- 令牌只走 `X-Reno-Token` 请求头，存 Keychain；base URL 存 `UserDefaults`。
- Debug 用 `Info-Debug.plist`（含 `NSAllowsArbitraryLoads`）；Release 用 `Info.plist`（仅 `NSAllowsLocalNetworking`）。
- 本切片没有新增服务端路由，`app/`、`reno/` 未改。

## 3. Windows 侧改动

从 Mac 取回代码后，Windows 侧审阅并改了以下内容：

1. `Capabilities` 的 `library_id` / `instance_id` / `personal_primary_id` 改为可选，`library_epoch` / `kb_revision` 也改为可选。cloud 或未初始化节点返回 null 时，原实现会在解码阶段失败。
2. `AppModel.bootstrap()`：`RENO_AUTOCONNECT=1` 但没有 `RENO_BASE_URL` 时，先读已保存的 base URL 和 Keychain 令牌，再连接；原实现会拿空地址直接连接。
3. 新增 cloud 节点 null ID 的解码测试；补 `native/ios/.gitignore`，README 单测数改为 30。
4. 令牌存储抽成 `TokenStoring` 协议，`AppModel` 可注入内存实现；新增 4 个 AppModel 状态测试（401 清 token、列表 401 回连接页、403 detail、cloud 只读提示）。
5. stub 默认端口改为 18765，避免被 Windows `-R 8765` 反向隧道占用；新增 `bad-token`→401、`readonly-token`→403 测试分支和 2 条 UI 测试。
6. 新增追加检查记录的写路径：`Models.swift` 的 `MutationEnvelope`/`CheckSubmission`/`AppendCheckResponse`，`APIClient.appendCheck`，`AppModel.appendCheck`，详情页的“记录”表单与 `CheckRecordSheet`；stub 增加 `POST /api/checklist-items/{id}/checks` 回显。单测覆盖信封、201 解码、409/428；UI 测试覆盖填写说明并回读 `current_check.note`。

## 4. Mac 验证

环境：macOS 27.2.1，Xcode 27.2，iOS 27.2 模拟器，iPhone 18 Pro Max UDID `F72E01FC-3E93-4424-AD1C-31635B92F3F1`。

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
xcodebuild -project Reno.xcodeproj -scheme Reno -configuration Debug \
  -destination "platform=iOS Simulator,id=F72E01FC-3E93-4424-AD1C-31635B92F3F1" \
  -derivedDataPath /tmp/reno-dd \
  -resultBundlePath /tmp/reno-dd/result2.xcresult test
```

结果：

```text
RenoTests: 52 tests, 0 failures
RenoUITests: 12 tests, 0 failures
** TEST SUCCEEDED **
TEST_EXIT=0
```

UI 测试连的是 Mac 本机 stub（`127.0.0.1:18765`，避开 Windows `-R 8765`），正常路径四段读请求都是 200；401 用例走 `bad-token` 回到连接页并显示「令牌无效或未填写」；403 用例走 `readonly-token` 显示服务端 detail「当前节点只读」；追加记录用例从详情打开“记录”表单，填写说明后提交，再回读详情里的 `current_check.note`；409 用例让 stub 返回 `REVISION_CONFLICT`，断言提示带当前版本且提交按钮被禁用；发件箱用例让 stub 返回 503，断言表单提示、取消返回清单后的 banner 和重试按钮。stub 日志确认对应分支命中。

AppModel 单测用内存 `TokenStoring` 断言 401 确实清掉令牌、列表 401 回连接页、403 保留服务端 detail、cloud 只读提示不阻断可读列表；另有一条模拟器测试把唯一 service 写入真实 `KeychainStore`，走 401 后断言 `readToken()` 为空，覆盖了 `SecItemDelete` 路径（真机 Keychain 未验证）。

写的单测覆盖 `POST /api/checklist-items/{id}/checks` 的完整信封（UUID、`primary_epoch`、`base_revision`、snake_case `changes`）、201 回执解码，以及 409 `REVISION_CONFLICT`/428 `REVISION_REQUIRED` 的错误映射和 `current_revision` 透出。UI 对 409 显示当前版本并阻止继续提交，对 `IDEMPOTENCY_KEY_REUSED` 换新编号，对 `OPERATION_IN_PROGRESS` 提示稍后重试；409 的提示/禁用提交已有 UI 自动化，`IDEMPOTENCY_KEY_REUSED` 和 `OPERATION_IN_PROGRESS` 仍只有实现没有自动化 UI 测试。iOS 自动化没有覆盖 409 后的自动重读和回执查询；隔离 QA 实例上用 API 手工验证了回执查询（§4.1）。

本轮改动后再次跑 Release 编译：`xcodebuild ... -configuration Release -destination "generic/platform=iOS Simulator" build` → `BUILD SUCCEEDED`（仅编译，不验证 Release 的局域网 ATS）。

### 4.1 隔离 QA 服务写联调（第九轮）

为不碰仓库 `data/reno.db`，在仓库外新建临时 QA 根：独立 `RENO_QA_ROOT` / `RENO_CONFIG_FILE` / `RENO_DATA_DIR`，开启个人域和现场检查，`node_role=all`，不启用 `auth_token`。Windows 侧用 `create_app(start_worker=False)` 起 FastAPI（临时端口），通过 SSH 反向隧道给 Mac 访问；没有启动流水线 worker，也没有改生产配置。

- 先用 API 在隔离库建一个清单和一个条目，再用 iOS UI 测试 `testAppendCheckShowsSavedNote` 连这个实例：连接 → 列表 → 详情 → 填写「iOS 合同样例记录」→ 提交。测试通过，服务端回读 `current_check.note` 为该文本，`current_result=unable_to_verify`，`commit_seq=1`。
- 同一信封重发：201，返回同一 `check_id`，没有新增第二条记录。
- 旧 `base_revision=0`：409 `REVISION_CONFLICT`，`current_revision=1`。
- 同 `operation_id`、改 `note`：409 `IDEMPOTENCY_KEY_REUSED`。
- 回执查询 `GET /api/operations/{operation_id}`：200，内含首次 201 响应体。

这证明 iOS 的写路径不只对 stub 有效；但它仍是隔离的合成数据 + 模拟器，不等于生产库、真机或现场网络已验证。

### 4.2 文本发件箱（第十一轮）

`PendingCheck` 只保存一条文本检查记录所需的字段：`operation_id`、条目、入队时的条目版本、`primary_epoch`、判据哈希、结果、说明，以及入队时的服务器 base URL 和项目 ID。`AppModel.appendCheck` 在发请求前先把它写入 Application Support 下的 JSON 文件；201 后删除，传输错误/5xx/408/429/401/解码失败/409 `OPERATION_IN_PROGRESS` 保留并可自动重发，其余 4xx 也保留但写入 `lastError`、不再自动重发。下次连接成功且节点可写时 `flushPending()` 只重发 base URL、项目都匹配且没有 `lastError` 的记录；清单页的“N 条记录待发送”只统计当前目标，另有“发送失败”入口查看/删除失败项。

实测（Mac 模拟器，内存发件箱 + `StubURLProtocol`）：首次 `POST` 返回 503 后队列保留，`flushPending()` 再次发送同一 `operation_id` 并收到 201，队列清空；连接成功后自动 flush 预置队列的记录；换 base URL 或项目时不会向新目标发送旧队列；409 后记录保留为失败项，不再自动重发，可逐条删除或按当前服务器/项目批量清空（§4.11）。另有文件 store 的写入/读回/清空测试。UI 测试覆盖 503 后的表单提示、清单 banner/重试按钮，409 后的失败 banner、发件箱条目及其说明，带 source ref 条目的照片区域和相册入口，以及 Debug 注入照片后的上传+提交回读。完整结果 56 个单测 + 11 条 UI 测试全过。

边界：文本检查仍是主体；照片失败入队见 §4.7，发件箱有 50 条和 200 MB 照片上限（§4.12），但没有后台任务；失败项会一直留在本机，直到逐条删除或按当前服务器/项目批量清空（§4.11）；UI 测试没有点重试按钮触发真正的 flush（由单测覆盖，照片路径另有 UI 重试用例）；队列按 base URL 和项目绑定，切换服务器或项目时旧队列保留但不会发给新目标，清单页也不显示旧队列数量；没有在真机上做“强杀后重启恢复”，只有文件 store 的读写测试；503 重试也是 stub，不是真实断网。前台联网恢复重试见 §4.10。保存文件损坏时 `load()` 返回空队列，没有恢复或告警。

### 4.3 附件上传管道（第十五轮）

为照片路径先接通协议和模型，相册 UI 见 §4.4：

- `ChecklistItem.refs` / `ItemRef` 解码条目绑定的来源；详情 fixture 带一个 `source` ref，单测断言 `target_kind`/`target_id`。
- `CheckSubmission.attachmentRefs` 可随检查记录提交；`PendingCheck.attachmentRefs` 可选保存同一组 id，旧队列缺字段时按空数组重放，保证同 `operation_id` 的请求内容不变（服务端按 canonical JSON 比较）。
- `APIClient.uploadAttachment` 发 `POST /api/sources/{source_id}/attachments`，multipart 单文件，带 `X-Operation-Id` / `X-Primary-Epoch`；`AppModel.uploadAttachment` 只允许可写节点并拒绝空数据。
- 单测验证 multipart `boundary`、`filename`、`Content-Type`、令牌头、操作头、请求体和 201 附件解码；没有跑真实 FastAPI 上传，UI 见 §4.4。

边界：第十五轮时还没有相机和照片发件箱；§4.7 已补上传失败本地保留，相机仍只有入口（§4.6）；`source_id` 只从条目 refs 取，条目没有 source ref 时没有可用的上传入口；服务端附件列表/展示未接；上传成功但记录提交失败会留下孤儿附件，未做清理。

### 4.4 相册选择 UI（第十六轮）

- `CheckRecordSheet` 在条目有 `source` ref 时显示「现场照片」；`PhotosPicker` 只选图片，读取后转 JPEG（质量 0.8），显示预览和大小。
- 提交时先上传，成功后才把 `attachment_id` 放进 `appendCheck` 的 `attachmentRefs`；同一次表单重试复用已上传 id，不重复上传。第十八轮起上传前会先把照片和检查字段预存到发件箱，成功后写回附件 id 再提交（§4.7）。
- 上传失败只显示 `record.photo.error`，不提交检查记录；没选照片时行为与上一轮一致。可重试的上传失败从第十八轮起改为连同照片存入发件箱（§4.7）。
- UI 测试在 `testAppendCheckShowsSavedNote` 断言 `record.photo.section` 和 `record.photo.pick` 存在；另有一条 `testAppendCheckWithInjectedPhotoUploadsAndSaves`，在 Debug 下用 `RENO_UI_TEST_PHOTO=1` 注入 32×32 内存 JPEG，覆盖上传、带 `attachment_refs` 提交和回读说明。系统相册选择本身仍没有自动化。

边界：截至第十六轮相机未接（§4.6 已补入口）；正常流程照片字节只在内存，可重试上传失败从 §4.7 起落盘到照片发件箱；测试注入只在 Debug 且需显式环境变量；上传成功后记录提交失败会留下孤儿附件；上传成功但回执丢失后重试会重新上传，服务端可能多一个附件；没有裁剪/缩放，只做 JPEG 压缩，大图可能触发 413；上传期间不能取消。

### 4.5 隔离 QA 真实附件上传（第十六轮补充）

- 外部 QA 根 + 独立 `RENO_QA_ROOT`/`RENO_CONFIG_FILE`/`RENO_DATA_DIR`；`storage_admin.setup()` 后以 `create_app(start_worker=False)` 起 FastAPI，监听 Windows `127.0.0.1:18768`；Mac 通过 SSH 反向隧道访问同一端口。
- 先用 API 建来源和一条带 `source` ref 的清单/条目；再让 Debug 模拟器用注入照片运行带照片 UI 用例，客户端 base URL 临时指向隧道（跑完还原为 stub）。
- 结果：`POST /api/sources/{id}/attachments` 201，`POST /api/checklist-items/{id}/checks` 201；服务端回读 `current_check.note` 为用例文字；附件 `state=ready`、`readable=true`、1015 bytes；`current_check.attachment_refs` 含该附件 id；`GET /api/attachments/{id}/file` 200 `image/jpeg`，文件可读（服务端完整性检查通过）。
- 只验证 Debug 模拟器 + 隧道，不是生产服务、不是真机，也不是系统相册选择；QA 实例和临时根已停用删除。

### 4.6 相机入口（第十七轮）

- 照片区域增加「拍照/重新拍照」按钮，仅在 `UIImagePickerController.isSourceTypeAvailable(.camera)` 为真时显示；模拟器没有相机，`testAppendCheckShowsSavedNote` 用 `XCTAssertFalse` 断言 `record.photo.camera` 不存在；当时 7 条 UI 测试全过，第十八、十九轮扩到 11 条。
- `CameraPicker` 包装 `UIImagePickerController`（`.photo`、`public.image`），拍摄后取 `.originalImage`，走与相册相同的 JPEG 转换和“先上传、再提交”路径。
- `Info.plist` 和 `Info-Debug.plist` 都加了 `NSCameraUsageDescription`；构建产物里已用 `plutil` 核对 Debug/Release 都带该字符串。
- 未在真机上验证相机权限弹窗、拍摄方向、取消和低光/对焦；模拟器只能验证相机入口被隐藏、原有流程无回归。

### 4.7 照片发件箱（第十八轮）

- `PendingCheck` 增加可选的 `needsAttachmentUpload`、`sourceId`、`photoFilename`、`photoMediaType`；旧队列没有这些字段时按“不需要补传照片”处理。
- 表单提交时**先**把检查字段、来源 id 和 JPEG 字节一起落盘，再开始上传：照片写到 Application Support/`Reno`/`pending-photos/<operation_id>.jpg`，JSON 发件箱仍写 `pending-checks.json`；单张上限 8 MB。清单页 banner 显示“（含照片）”，发件箱条目显示“含照片，重试时先上传”。
- 上传成功后先把附件 id 写回 JSON、把 `needsAttachmentUpload` 置为 false 并删掉照片文件，再提交检查；上传遇到可重试错误则保留照片并回到清单，非重试错误（如 415）丢弃预存记录、只报错。这样上传途中被杀也能在重启后补传，上传成功后被杀则只补提交、不会重复上传。
- `flushPending()` 对 `needsAttachmentUpload=true` 的记录先读旁路文件并上传，拿到附件 id 后立刻写回 JSON、删除照片文件，再提交检查；上传仍失败则保留照片，提交失败但上传成功则保留附件引用、不再重复上传。照片文件缺失时把记录标成失败，不静默改发空引用。
- 照片上传使用独立的 `attachmentOperationId`：入队时生成，上传重试复用同一个值；上传成功但回执在写回 JSON 前丢失时，重试不会换成新的幂等键（§4.17）。
- 单测覆盖：照片 store 的写入/读回/删除/清空；入队后 `flushPending()` 首次上传 503 保留照片且不发检查、第二次上传 201 后按附件引用提交；删除待发记录同时删照片；`recordUploadedAttachment` 写回附件 id 后 flush 不再上传，直接带该引用提交。UI 测试 `testPhotoUploadFailureQueuesAndRetryUploads` 用 stub 的一次性 503（仅 Debug 的 `RENO_UI_TEST_UPLOAD_FAIL` 会带测试头）验证：上传失败后回到清单显示“含照片”，点重试后完成上传+提交并在详情回读说明。
- `testPhotoOutboxSurvivesRelaunch` 验证进程重启：第一次启动让上传 503、照片入队；`app.terminate()` 后重新启动（不重置），重新连接时 `connect()` 自动 `flushPending()`，上传成功并提交，清单待发送条消失，详情回读“照片重启恢复”。
- `testPhotoOutboxSurvivesKillDuringUpload` 验证上传途中强杀：stub 把上传延迟 6 秒（仅 Debug 的 `RENO_UI_TEST_UPLOAD_DELAY` 带测试头），提交后 1 秒 `app.terminate()`；重启并重新连接时用预存的照片补传、提交，详情回读“上传途中重启”。
- 当时完整结果 52 个单测 + 11 条 UI 测试全过。

边界：非重试上传错误不排队；上传成功后、附件 id 写回 JSON 前的极短窗口被杀，重试会复用同一个上传幂等键，但服务端是否按该键去重仍取决于服务端实现，未在隔离 QA/真机验证；没有后台任务或自动重试计时；前台联网恢复重试见 §4.10；重启恢复验证的是模拟器正常终止后重启 + 重新连接，不是任意崩溃点；队列 JSON 损坏会让 `load()` 返回空队列，旁路照片可能成为无引用文件，没有清理；没有在真机或真实服务上跑过照片发件箱。

### 4.8 未提交草稿恢复（第十九轮）

- 记录表单打开时按条目加载草稿：`Application Support/Reno/drafts/<item_id>.json` 存结果、说明、是否有照片、服务器 base URL 和项目 ID，`<item_id>.jpg` 存 JPEG；不保存令牌。恢复时校验 base URL 和项目，换服务器/项目不会串用。
- 说明和结果变化时写 JSON；照片只在首次选图/拍照或更换时写字节，纯文字更新保留已有照片。取消、提交成功、或记录写入发件箱时删除草稿；非重试上传错误丢弃队列后重新保存草稿；409 等表单内错误保留草稿，便于改后重试。恢复时如果存在同条目、同说明且没有 `lastError` 的队列记录，会删掉草稿并跳过恢复，避免“队列已写、草稿未删”的窗口导致重复提交。`RENO_RESET=1` 会清空草稿目录。
- 单测覆盖草稿 store 的文字+照片往返、文字更新保留照片、`hasPhoto=false` 删除照片、删除条目。UI 测试 `testDraftSurvivesKillBeforeSubmit`：注入照片、输入“未提交草稿”后直接 `app.terminate()`；重启并重新连接，再次打开同一条目，说明和照片预览都恢复。
- 当时完整结果 52 个单测 + 11 条 UI 测试全过。

边界：草稿只按条目保存一份，没有多草稿或版本；不会检查条目是否已在别处变化，恢复后提交仍按打开详情时的 `base_revision`，冲突走原有 409；取消会直接删草稿，没有确认；队列写入和草稿删除不是原子操作，靠“同内容队列记录”抑制恢复，极窄窗口仍有重复提交可能；已有 30 天过期（§4.13），但仍没有草稿容量上限、清理提示或 UI；草稿照片不加密（依赖 iOS 文件保护），也没有单独 8 MB 上限，提交时仍受发件箱 8 MB 限制；没有在真机或真实服务上验证。

### 4.9 隔离 QA 真实服务照片发件箱（第二十轮）

- 用 `scripts/prepare_product_fixture.py` 在仓库外新建临时 QA 根（端口 18768，个人域和现场检查开启，只在一次性 QA 配置里清空 `auth_token`），用 `create_app(start_worker=False)` 起 FastAPI；再通过 API 建默认项目、一个来源和一条带 `source` ref 的清单/条目。没有读写生产配置、仓库 `data/` 或生产库。
- Mac 侧用 SSH 反向隧道把 `127.0.0.1:18768` 转到 Windows QA 服务；临时把两个 UI 用例的 base URL 指向该端口，跑完恢复为 stub，仓库里没有留下 QA 地址或令牌。
- `testAppendCheckWithInjectedPhotoUploadsAndSaves` 通过（19.568s）：注入照片 → 提交 → 服务端回读 `current_check.note=iOS 照片发件箱真实服务记录`、`result=unable_to_verify`、`commit_seq=1`、`attachment_refs` 含附件 id；附件 `state=ready`、`readable=true`、1015 bytes、`image/jpeg`；`HEAD /api/attachments/{id}/file` 200、`Content-Type: image/jpeg`、`Content-Length: 1015`。
- `testPhotoOutboxSurvivesKillDuringUpload` 通过（28.094s）：QA 侧加一个只认 Debug `X-Reno-Test-Delay-Upload` 的延迟中间件，上传延迟 6 秒；提交 1 秒后终止 App，重启并重新连接时自动补传、提交。服务端回读 `current_check.note=真实服务上传途中重启`、`commit_seq=2`，当前附件 `ready/readable`、1015 bytes，`HEAD` 200。
- 这次终止后服务端共有 2 个附件，对应两次检查、每个检查各 1 个；被杀的那次上传没有留下额外附件，本次未观察到重复上传。但“上传成功、回执丢失后重试再传一次”的边界仍存在，只是这次没有触发。
- QA 服务、隧道和临时根已清理；只验证 Debug 模拟器 + 合成数据，不是生产服务、真机或系统相册选择；延迟中间件只在 QA 根，没有进产品代码。

### 4.10 前台联网恢复自动重试（第二十一轮）

- `RenoApp.swift` 增加 `ConnectivityMonitor`：用 `NWPathMonitor` 监听路径，`unsatisfied` 之后变回 `satisfied` 时调用 `AppModel.connectivityRestored()`；`RootView` 回到 `.active` 时再调用一次 `refresh()`，补掉 App 在后台期间可能错过的路径回调。不注册后台任务、不申请后台传输。
- `connectivityRestored()` 只在已连接、有项目、节点可写时调用现有 `flushPending()`；base URL/项目绑定、`lastError` 跳过、照片先上传再提交等逻辑都不变。
- 单测 `testAppendCheckQueuesRetryableFailureAndConnectivityRestoreFlushesWithSameOperation`：首次追加 503 入队，调用 `connectivityRestored()` 后重发同一 `operation_id`、请求体一致并清空队列。当时完整结果仍是 52 个单测 + 11 条 UI 测试全过；后续到 56 + 11，见 §4.12。

边界：只测了 `connectivityRestored()` 方法，`NWPathMonitor` 的真实路径变化和 `.active` 刷新没有 UI 自动化；只在 App 前台运行，App 被挂起/杀死后没有后台重试；没有退避计时或重试上限；没有在真机或真实断网上验证。

### 4.11 失败发件箱批量清理（第三十四轮）

- `AppModel.discardFailedPending()`：只删除当前服务器/项目下 `lastError != nil` 的记录；待发送记录和其他实例/项目的记录保留，同时删除失败项的照片旁路文件，最后一次性落盘。逐条 `discardPending` 保持不变。
- `OutboxView` 工具栏增加“清空失败项”，二次确认文案写明“只删除发送失败的记录，不会重发；待发送记录和其他服务器/项目的记录会保留”。
- 单测 `testDiscardFailedPendingClearsOnlyCurrentProjectFailures`：构造当前项目一条失败、另一项目一条失败，并给两条都放照片；清除后当前项目失败数为 0、照片文件删除，另一项目记录和照片仍在。
- UI 测试 `testAppendConflictShowsCurrentRevisionAndBlocksSubmit` 扩到清空路径：打开发件箱看到失败条目后，点“清空失败项”、确认“删除 1 条失败记录”，断言条目消失并出现“发件箱是空的”。
- Mac 模拟器 Debug：`RenoTests` 56 tests / 0 failures；`RenoUITests` 11 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：没有真机、没有生产服务；只清空失败项，不重试；发件箱容量上限见 §4.12。

### 4.12 发件箱 50 条和 200 MB 照片上限（第三十五、三十七轮）

- `AppModel.maxPendingChecks = 50`；`enqueue` 只在新增 `operation_id` 时检查上限，已有记录更新（例如照片上传后写回附件 id）不占新名额。超限抛 `APIError.encoding`：“本机待发送记录已满（最多 50 条），请先发送或清空失败项。”
- `AppModel.maxPendingPhotoBytes = 200 MB`；`queuePendingPhotoCheck` 在写入照片文件前读取 `PendingPhotoStore.totalBytes()`，已用字节加新照片超过上限时拒绝，提示“本机待上传照片已满（最多 200 MB），请先发送或清空失败项。”单条照片在入队前已按 8 MB 限制。
- 条数和字节上限分别兜底：50 条限制记录数，200 MB 限制照片旁路目录；不是 50 × 8 MB 的理论值。
- 单测 `testEnqueueRejectsWhenPendingLimitReached`（第 51 条拒绝且不发 POST）和 `testQueueRejectsWhenPendingPhotoBytesExceeded`（预置接近 200 MB，2 MB 照片被拒、照片目录和发件箱都不写入）。
- Mac 模拟器 Debug：`RenoTests` 56 tests / 0 failures；`RenoUITests` 11 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：`totalBytes()` 扫描目录失败时按 0 处理，属尽力而为；超限只拒绝新记录，不自动淘汰旧记录；没有真机或生产服务验证。

### 4.13 草稿 30 天过期（第三十六轮）

- `CheckRecordDraftStore.maxAge = 30 天`；启动和每次保存时扫草稿目录，删除修改时间早于截止点的 `.json` 和同名 `.jpg`。
- 保存当前条目时保护它的两个文件，避免“打开超过 30 天的草稿只改文字、不重选照片”时把仍要用的照片清掉。
- 单测 `testPrunesDraftsOlderThanMaxAgeOnSave`：旧草稿的 JSON/JPEG 置为 31 天前，保存另一条新草稿后旧文件消失、新草稿仍在；再把一条带照片的旧草稿改文字后保存，照片仍在。
- Mac 模拟器 Debug：`RenoTests` 56 tests / 0 failures；`RenoUITests` 11 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：按文件修改时间判断，只在启动和保存时清理；正在打开但从不保存的旧草稿不会被清；没有草稿数量/字节上限，也没有清理提示或 UI；没有真机验证。

### 4.14 失败项手动重试（第四十三轮）

- `AppModel.retryFailedPending()`：只清掉当前服务器/项目下失败项的 `lastError`，落盘一次后调用正常 `flushPending()`。冲突等不可重试错误会在这次尝试后重新标记失败，不会自动循环。
- 发件箱顶部在 `failedCount > 0` 时显示“重试 N 条失败项”，不弹确认；下方说明只重试当前服务器/项目的失败记录。
- 单测 `testRetryFailedPendingClearsErrorAndSendsAgain`：预置一条失败记录，`connect()` 不重发；调用后 POST 201，失败计数归零、发件箱清空。XCUITest 在 409 冲突用例里点“重试 1 条失败项”，确认仍返回 409 时失败项和重试按钮都保留，再走清空流程。
- Mac 模拟器 Debug：`RenoTests` 57 tests / 0 failures；`RenoUITests` 11 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：这是用户明确触发的重试，不改变“失败项不自动重试”的规则；没有退避或按错误类型筛选；后台刷新见 §4.15，但没有真机或生产服务验证。

### 4.15 系统后台刷新（第四十四轮）

- `RenoApp` 在启动时用 `BGTaskScheduler` 注册 `com.reno.app.refresh`，App 进入后台时预约一次；系统唤醒后调用 `AppModel.flushPendingInBackground()`：先从 UserDefaults/Keychain 恢复地址和令牌，没连接就补一次 `connect()`，否则直接走现有 `flushPending()`；完成后再预约下一次。没有另写发送路径。
- 单测 `testBackgroundFlushRestoresStoredConnectionAndSendsPending`：模型不跑 `bootstrap()`、`baseURLText` 为空，只预置 UserDefaults 地址、Keychain 令牌和一条待发记录；调用后恢复地址、POST 201、发件箱清空。
- `Info.plist` 和 `Info-Debug.plist` 都加了 `UIBackgroundModes = fetch` 与 `BGTaskSchedulerPermittedIdentifiers = [com.reno.app.refresh]`。注册失败或系统拒绝调度时静默跳过，不影响前台。
- `plutil -lint` 两份 plist 均 OK；Release 模拟器构建通过，构建产物 Info.plist 含上述两个键。
- Mac 模拟器 Debug：`RenoTests` 58 tests / 0 failures；`RenoUITests` 11 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。这台模拟器只验证了 App 启动和 UI 不回归；没有直接断言 `register` 返回 true，`BGTaskScheduler` 实际唤醒时机、后台执行时长、过期取消和真机行为也都没有验证。

边界：后台刷新不是“强杀后仍发送”；用户强制结束 App 后系统不会再唤醒。没有退避计时，也不会绕过失败项的手动重试规则；没有真机验证。
### 4.16 清空本机草稿入口（第四十六轮）

- `AppModel.discardAllDrafts()` 清空 `CheckRecordDraftStore`（JSON 和草稿照片），不动发件箱。
- 清单页左上角菜单加“清空本机草稿”，带确认框，提示只删除未提交文字和草稿照片；没有按条预览或选择。
- 单测 `testDiscardAllDraftsRemovesTextAndPhotos`：两条带照片草稿，调用后两份 JSON 和两张 JPEG 都不存在。
- XCUITest `testClearLocalDraftsFromMenu`：输入草稿后强杀重启，从清单页菜单清空并确认，再打开条目确认说明没有被恢复。
- Mac 模拟器 Debug：`RenoTests` 59 tests / 0 failures；`RenoUITests` 12 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：这是全量清空，单条查看/删除见 §4.18；没有容量上限或占用提示；正在打开的草稿表单不会自动关闭，之后继续编辑会重新写入草稿；没有真机验证。
### 4.17 照片上传幂等键（第四十八轮）

- `PendingCheck` 增加可选 `attachmentOperationId`。新入队时生成；旧队列没有该字段时，上传前补生成并落盘，再上传。
- `flushPending()` 重试照片上传时复用同一个 id，不再每次 `UUID()`；上传成功但附件 id 未写回就被杀，下一次重试仍用原键。
- 单测 `testPhotoUploadRetryReusesAttachmentOperationId`：第一次上传模拟连接断开，第二次成功；两次 `x-operation-id` 相同，最终只提交一条检查并清空照片旁路文件。
- 后端 `test_ready_upload_sha_download_and_exact_retry` 改用大写 UUID 首传、小写同 id 重试，确认响应一致并只落一条附件（targeted pytest 1 passed，3.9s）。
- Mac 模拟器 Debug：`RenoTests` 60 tests / 0 failures；`RenoUITests` 12 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：客户端只保证同一个待发记录复用同一上传键；服务端会把 UUID 归一化后精确重放（`tests/test_source_attachments.py` 用大写首传、小写重试验证过），但去重窗口、保留时长和真机/隔离 QA 路径仍未验证。旧队列第一次补键仍可能和更早的未知上传不匹配。
### 4.18 草稿列表与单条删除（第五十一轮）

- `CheckRecordDraftStore` 新增 `summaries()` 和 `totalBytes()`：读取草稿 JSON 和同名 JPEG，返回条目标识、标题、结果、说明摘要、修改时间、占用字节和是否有照片，按修改时间倒序；读取前仍清理超过 30 天的草稿。
- `CheckRecordDraft` 增加可选 `itemTitle`；表单保存草稿时写入 `item.title`，旧草稿没有标题时列表显示“未命名条目”。标题只在本机展示，不提交给服务端。
- `AppModel` 暴露 `draftSummaries()`、`draftTotalBytes()` 和 `discardDraft(itemId:)`。清单页菜单新增“查看本机草稿”，sheet 内显示条数/总占用，左滑可删单条；原有“清空本机草稿”保留。
- 单测 `testDraftSummariesAndTotalBytes`：两条草稿（一条带 512 字节照片），摘要数量/标题/说明/照片标记和总占用正确；删一条后列表和占用都下降。
- XCUITest `testClearLocalDraftsFromMenu` 扩展为先打开草稿列表、断言说明摘要出现，再关闭并走全量清空。
- Mac 模拟器 Debug：`RenoTests` 63 tests / 0 failures；`RenoUITests` 12 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：列表显示条目标题和说明摘要，但没有来源名；有 30 条/50 MB 提示（§4.19），仍没有硬上限、排序切换或多选批量删除；删除立即生效且没有撤销；sheet 打开期间新建的草稿不会自动刷新；旧草稿没有标题时显示“未命名条目”；没有真机验证。
### 4.19 草稿容量提示（第五十三轮）

- `AppModel` 增加 `draftWarningCount = 30`、`draftWarningBytes = 50 MB`；`draftUsageNotice()` 汇总条数和总占用，超过任一阈值时返回提示，**不自动删除**。
- 清单页在提示存在时显示橙色 banner，带“查看”按钮打开草稿列表；列表关闭、页面出现或全量清空后重新计算。
- 单测 `testDraftUsageNoticeWarnsAtCountThreshold`：保存 30 条小草稿后提示出现；删掉一条回到 29 条后提示消失。
- Mac 模拟器 Debug：`RenoTests` 63 tests / 0 failures；`RenoUITests` 12 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：只是提示，没有硬上限，也不会自动清理；阈值是 30 条或 50 MB，按字节而非磁盘块；banner 不是实时观察者，页面重新出现/草稿列表关闭才刷新；没有用 30 条草稿跑 UI 测试；没有真机验证。
### 4.20 回执查询入口（第五十四轮）

- `APIClient` 增加 `GET /api/operations/{operation_id}`，解析 `operation_id`、`scope`、`response_status`，不解析 `response` 业务体；snake_case 由现有解码器统一转换。
- 发件箱每条待发送/失败记录增加“查询回执”：200 显示“服务器已有回执（HTTP N），本机记录可以删除”并出现“删除本机记录”；404 显示“尚未查到回执；可能还在发送，稍后再查”；其他错误显示错误描述。
- 待发送 banner 增加“查看”按钮（`checklists.pendingReview`），只有待发送项时也能打开发件箱。
- 单测 `testOperationReceiptDecodesStatusAndScope` 覆盖 URL 与字段解码；stub 新增 `/api/operations/{id}`（成功的追加会登记回执，未知 id 返回 404 `NOT_FOUND`）。`testAppendConflictShowsCurrentRevisionAndBlocksSubmit` 在失败项上点“查询回执”，断言出现“尚未查到回执”。
- `testReceiptLookupConfirmsAppliedOperationAndAllowsRemoving`：stub 的 `receipt-after-queue` 先登记 201 回执再返回 503，客户端入队后从待发送 banner 打开发件箱，查询到 200 回执并删除本机记录。
- Mac 模拟器 Debug：`RenoTests` 63 tests / 0 failures；`RenoUITests` 13 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：回执存在只说明服务端记录过这个操作，不能证明返回的业务体与本地草稿一致；200 回执由 stub 模拟“服务端已写入但响应丢失”，不是真实网络故障；没有自动轮询/定时查询，删除本机记录是手动动作；没有真实服务/真机点击验证。
### 4.21 冲突后手动重新读取（第五十七轮）

- 表单把条目改成 `@State`（初始值来自详情），并接收 `instanceId`；收到 `REVISION_CONFLICT`/`REVISION_REQUIRED` 后显示“重新读取最新版本”（`record.refresh`）。
- 重新读取走 `model.loadDetail`，按 `itemId` 取最新条目，更新 revision 和判据哈希，换新 append `operationId`，解除 blocked；已填说明、结果和照片保留。
- 条目已不存在或最新条目缺判据哈希时保持 blocked 并提示。
- XCUITest `testAppendConflictShowsCurrentRevisionAndBlocksSubmit` 在冲突后点重新读取，断言提交按钮重新可用、旧错误消失。
- Mac 模拟器 Debug：`RenoTests` 63 tests / 0 failures；`RenoUITests` 13 tests / 0 failures（stub 在 18765，全量 UI 测试通过）。

边界：手动重读，不自动合并；不展示判据具体变化；保留的说明/结果/照片可能与新判据不再匹配；只换 append 的 operationId，不重置已上传附件；stub 的 conflict 仍返回 revision 1，重读拿到同一版本，没有模拟真实 v2；没有真机/真实服务验证。







```text
GET /api/capabilities 200
GET /api/projects/default 200
GET /api/projects/<id>/checklists?offset=0&limit=30 200
GET /api/checklists/<id> 200
```

### 4.22 连接失败的本地网络提示（第六十六轮）

- `Reno/Core/APIError.swift`：`.cannotConnectToHost`、`.cannotFindHost`、`.networkConnectionLost`、`.notConnectedToInternet` 和 `.timedOut` 的文案改为先查 Wi-Fi、地址和端口，并提示首次连接允许“本地网络”权限。
- 不改错误分类或重试规则；连接页、列表和详情页继续只消费 `LocalizedError.errorDescription`。
- `testTransportErrorIsMapped` 增加断言：`.cannotConnectToHost` 的文案必须包含“本地网络”。模拟器 `RenoTests` 63 passed / 0 failures。
- `tests/test_ios_plists.py` 增加静态配置回归：两份 plist 都必须有本地网络/相机用途说明；Release 不得出现 `NSAllowsArbitraryLoads`，Debug 保留它供本地 stub。4 passed。

边界：只是错误文案，不能替代真机权限弹窗；没有真机验证 Local Network 允许/拒绝。

### 4.23 连接失败本地网络提示的 UI 回归（第六十九轮）

- 新增 `testConnectFailureExplainsLocalNetworkPermission`：用未监听的 `http://127.0.0.1:1` 触发 transport 失败，点击连接后断言 `connect.error` 包含“本地网络”。
- 全量 `RenoUITests` 14 tests / 0 failures（366.8s，stub 在 18765）；`RenoTests` 仍 63 tests。
- 边界：模拟器的连接拒绝，不是真机 Local Network 拒绝；没有真机权限弹窗结果。

## 5. 生产 Windows 服务只读联调

Windows 侧启动临时 API（不启动流水线 worker）：

```powershell
.venv\Scripts\python -c "import uvicorn; from app.main import create_app; uvicorn.run(create_app(start_worker=False), host='127.0.0.1', port=8765)"
```

Mac 侧建立反向隧道，把 Mac 的 `127.0.0.1:8765` 转到 Windows：

```bash
ssh -R 8765:127.0.0.1:8765 <mac-user>@<mac-host>
```

实测：

```text
Mac -> 127.0.0.1:8765 /api/capabilities       200  638 bytes
Mac -> 127.0.0.1:8765 /api/projects/default   200  328 bytes
Mac -> 127.0.0.1:8765 /api/projects/<id>/checklists 200 78 bytes
```

默认项目是「我的装修」，`checklists: []`、`total: 0`。App 截图显示项目名和空状态：

`debug/ios-real-checklists.png`

因此生产实例验证到：

- 连接设置、capabilities、默认项目、空清单列表；
- 未验证生产非空列表、生产详情、生产令牌拒绝、生产库写入、附件。

非空列表、详情、401/403 只在 stub 的 XCUITest 里验证过；生产实例的令牌拒绝和写入未跑。追加记录另有隔离 QA 真实服务联调，见 §4.1。

## 6. 未验证 / 边界

- **真机**：未安装、未跑 12 项冒烟、未做 4 MiB Range 拖动、未做 9 步计时。
- **iOS 17**：只有 iOS 27.2 模拟器；target 17 只代表能编译。
- **局域网 ATS/权限**：真实联调走 SSH 回环，没有验证 `http://192.168.2.x:8765` 的直连 ATS；2026-12-03 在 `Reno/Info.plist` 与 `Reno/Info-Debug.plist` 都加了 `NSLocalNetworkUsageDescription`，Debug/Release 构建产物均能读到该键。真机 Local Network 弹窗、允许/拒绝后的连接行为仍未验证。
- **Release ATS**：Release 仍只有 `NSAllowsLocalNetworking`；本轮 Release 编译通过，但没有验证 Release 下的局域网 ATS。
- **401/403**：模拟器 + stub 已端到端验证（401 回连接页、403 显示 detail）；真实 `KeychainStore` 的 401 清空也已在模拟器单测跑过。真机 Keychain、真实 Windows 服务器的 401/403 未跑。
- **写入**：只实现了 `inspection` 一条检查记录的提交；已在隔离 QA 服务完成一次真实 FastAPI + SQLite 的 iOS 联调（§4.1），并在新的 QA 根上跑通照片发件箱成功路径和上传途中强杀恢复（§4.9），生产库未写；409 只显示 `current_revision` 并阻止继续提交，不自动合并；用户可手动重新读取最新条目版本（§4.21）；文本发件箱见 §4.2，照片发件箱见 §4.7。
- **相机/照片发件箱/附件**：附件上传协议、相册选择 UI、隔离 QA 真实服务上传、照片失败入队/重试、模拟器重启和上传途中强杀恢复已验证（§4.3–§4.5、§4.7、§4.9）；相机入口已接但模拟器没有相机、未真机实拍（§4.6）；照片发件箱的后台刷新已接线（§4.15），但系统实际唤醒、生产/真机上传未验证。
- **照片发件箱/草稿**：照片失败入队、重试、模拟器重启和上传途中强杀恢复见 §4.7；隔离 QA 真实服务的成功路径和强杀恢复见 §4.9；未提交草稿的文字和照片恢复见 §4.8。草稿已有 30 天过期（§4.13）和全量清空入口（§4.16），但还没有在真机或真实服务上验证，也没有容量上限或按条清理。
- **文本发件箱**：只覆盖文字检查记录，不含照片字节；照片旁路发件箱见 §4.7。前台联网恢复重试见 §4.10，系统后台刷新已接线但未真机验证见 §4.15；无退避计时或容量上限；不可重试错误会保留为失败项，可在“待发送记录”里手动重试、逐条删除或按当前服务器/项目批量清空（§4.11、§4.14），但不会自动修复或自动重发。
- **真实数据**：默认项目没有清单，所以没有用真实服务验证详情页字段。

## 7. 下一步

1. 在生产实例上找一个非空清单，或建一个只读测试清单，验证生产列表/详情；隔离 QA 的真实追加记录和回执已过，生产库仍未写。
2. 真机安装后跑一次 401 Keychain 清空和局域网 ATS；stub 的 401/403 分支与模拟器 UI 测试已过。具体步骤和回填格式见 [`ios-device-handoff-2026-12-03.md`](ios-device-handoff-2026-12-03.md)。
3. 决定是否启用 `auth_token`；启用前先确认书签/快捷指令的令牌迁移。
4. 再开下一片：真机验证相机权限/拍摄，真机验证后台刷新（`BGTaskScheduler` 实际唤醒，§4.15）；草稿已有 30 天过期、全量清空、列表、按条清理和 30 条/50 MB 提示（§4.13、§4.16、§4.18、§4.19），仍缺硬上限；发件箱已有 50 条和 200 MB 上限（§4.12）；再补生产/真机上传和带照片提交的端到端验证；冲突后可手动重新读取（§4.21），仍缺自动合并；回执查询已接入 UI（§4.20）。文本发件箱已做，失败项展示、批量清空和双上限也有。
