# reno iOS 客户端（只读 + 追加核对记录 + 文本/照片发件箱 + 草稿）

SwiftUI + URLSession 的现场客户端切片。覆盖：连接设置 → `GET /api/capabilities` →
`GET /api/projects/default` → 清单列表 → 清单详情 → `POST /api/checklist-items/{id}/checks`
追加一条检查记录；文本记录先落盘到本机发件箱，失败后可用同一信封重发。相册、相机入口、附件上传、照片发件箱、未提交草稿和前台联网恢复重试已接；照片失败入队/重试/模拟器强杀重启、草稿重启恢复，以及隔离 QA 真实服务上的照片成功路径和上传途中强杀恢复已验。**没有登录账号体系、真机安装和生产库写入；写路径在 stub 和隔离 QA 真实服务上验证过，生产服务尚未验证。**

## 环境事实

| 项 | 值 |
|---|---|
| Xcode | 27.2 (27B52) |
| iOS SDK | 27.2 |
| Swift | 6.4.2，语言模式 **Swift 5**（`SWIFT_VERSION = 5.0`，`SWIFT_STRICT_CONCURRENCY = minimal`） |
| 部署目标 | iOS **17.0** |
| 工程格式 | 手写 `project.pbxproj`，`objectVersion = 56`，经典 `PBXGroup` + 显式 `PBXBuildFile` |
| 第三方依赖 | 无（仅 Foundation / SwiftUI / Security / XCTest） |

> `xcode-select -p` 目前指向 `/Library/Developer/CommandLineTools`，所以**每条命令前都要加**：
>
> ```bash
> export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
> ```

## 目录

```text
Reno.xcodeproj/          手写工程（app + 单测 + UI 测试，三个 target）
Reno/
  App/                   RenoApp.swift, AppModel.swift
  Core/                  APIClient.swift, APIError.swift, KeychainStore.swift, Models.swift
  Features/Connect/      ConnectView.swift
  Features/Checklists/   ChecklistListView.swift, ChecklistDetailView.swift
  Info.plist             Release 用：只有 NSAllowsLocalNetworking
  Info-Debug.plist       Debug 用：额外加 NSAllowsArbitraryLoads
RenoTests/               52 个单测（fixture 解码 + APIClient + AppModel 401/403 + 写信封 + 文本/照片发件箱 + 附件 multipart）
  fixtures/              四份契约字段子集 fixture（不是完整黄金文件）
RenoUITests/             11 条端到端 UI 测试（连接→列表→详情、401、403、追加记录、409 冲突、发件箱、照片失败重试、照片重启恢复、上传途中强杀）
Tools/stub_server.py     读 + 追加写 + 附件上传 stub，默认 127.0.0.1:18765（避开 Windows 的 `-R 8765`）
debug/                   截图产物
```

## 构建 / 测试 / 运行

固定的模拟器 UDID（iPhone 18 Pro Max，iOS 27.2 `24B8117`）：

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
UDID=F72E01FC-3E93-4424-AD1C-31635B92F3F1
```

```bash
# 构建
xcodebuild -project Reno.xcodeproj -scheme Reno -configuration Debug \
  -destination "platform=iOS Simulator,id=$UDID" -derivedDataPath /tmp/reno-dd build

# 单测 + UI 测试（UI 测试需要 stub 在 18765 跑）
python3 Tools/stub_server.py &
xcodebuild -project Reno.xcodeproj -scheme Reno -configuration Debug \
  -destination "platform=iOS Simulator,id=$UDID" -derivedDataPath /tmp/reno-dd \
  -resultBundlePath /tmp/reno-dd/result.xcresult test
```

运行（`RENO_AUTOCONNECT=1` 会跳过连接页直接进列表）：

```bash
xcrun simctl boot "$UDID" 2>/dev/null || true
xcrun simctl bootstatus "$UDID" -b
xcrun simctl install "$UDID" /tmp/reno-dd/Build/Products/Debug-iphonesimulator/Reno.app
SIMCTL_CHILD_RENO_BASE_URL=http://127.0.0.1:8765 \
SIMCTL_CHILD_RENO_AUTOCONNECT=1 \
  xcrun simctl launch "$UDID" com.reno.app

xcrun simctl io "$UDID" screenshot debug/run.png
xcrun simctl spawn "$UDID" log show --style compact --last 2m --predicate 'process == "Reno"'
```

## stub

```bash
python3 Tools/stub_server.py       # http://127.0.0.1:18765
```

只实现 4 个读端点、1 个追加检查写端点 + 404；写路径只改内存并回显，不写库、不连 Windows。**UI 连的是 stub，不是 Windows 实例。**
`X-Reno-Token: bad-token` 返回 401，`readonly-token` 返回 403，用于 UI 端到端测试；写端点校验 `operation_id`、`base_revision` 和 `criteria_snapshot_hash`，不是生产幂等实现。

## 启动环境变量（仅开发钩子）

| 变量 | 作用 |
|---|---|
| `RENO_BASE_URL` | 预填服务器地址（不自动连接） |
| `RENO_AUTOCONNECT=1` | 启动后直接连接 |
| `RENO_RESET=1` | 清掉已保存的 base URL 与 Keychain 令牌 |
| `RENO_TOKEN` | 预填令牌 |

## ATS

- 回环 `http://127.0.0.1:8765`：**已实测**在 Release 配置（只有 `NSAllowsLocalNetworking`）下可直连，不需要 `NSAllowsArbitraryLoads`。
- 局域网 IP（如 `http://192.168.2.x:8765`）：**未验证**。本机应用防火墙开启，无法在 Mac 上起一个可被 LAN IP 访问的测试服务来验证。

## 验证记录（2026-12-02）

Mac 上已实际执行：

```text
RenoTests:   52 tests, 0 failures
RenoUITests:  11 tests, 0 failures
** TEST SUCCEEDED **

Release build: ** BUILD SUCCEEDED **（仅编译）
```

UI 测试连本机 stub（`127.0.0.1:18765`）：正常路径四段请求均为 200；`bad-token` 走 401 并回到连接页显示「令牌无效或未填写」；`readonly-token` 走 403 并显示服务端 detail「当前节点只读」；追加记录用例从详情打开表单、填写说明、`POST /api/checklist-items/{id}/checks`，再回读详情里的 `current_check.note`；409 用例让 stub 返回 `REVISION_CONFLICT`，断言提示带当前版本且提交按钮被禁用。AppModel 单测另覆盖 401 清空注入的 token 存储、列表 401 回连接页、以及 cloud/`personal_read=false` 时只读提示仍能加载可读列表。

追加记录的写协议在 `APIClient` 单测里覆盖了完整信封（UUID、`primary_epoch`、`base_revision`、snake_case 的 `changes`）、201 回执解码，以及 409/428 的错误映射；stub 只是内存回显。

另在隔离 QA 服务上跑通一次真实 FastAPI + SQLite 的 iOS UI 写入：独立 `RENO_DATA_DIR`、不碰仓库 `data/reno.db`，提交后回读 `current_check.note` 成功。同一信封重放 201；旧 `base_revision` 409 带 `current_revision`；同 `operation_id` 不同内容 409 `IDEMPOTENCY_KEY_REUSED`；回执查询 200。这仍不是生产库、真机或现场网络。

真实 `KeychainStore` 的 401 清空在模拟器单测里跑过（唯一 service 的 `SecItemAdd` → 401 → `SecItemDelete`），真机 Keychain 未验证。

另通过 SSH 反向隧道连真实 Windows API（不启动 worker）：

```text
/api/capabilities                 200  638 bytes
/api/projects/default             200  328 bytes
/api/projects/<id>/checklists     200   78 bytes（checklists: [], total: 0）
```

生产默认项目当前没有清单，所以生产实例只验证到空列表；非空列表和详情仍是 stub 级验证。截图见 `debug/ios-real-checklists.png`。

没有验证：真机、局域网 IP 的 ATS、Release 的局域网行为、生产库写入、真机相机实拍/权限、照片发件箱的后台重试、生产/真机相册上传。前台联网恢复重试已接，见下文；后台任务和真实断网仍未验证。

## 文本发件箱

`PendingCheck` 保存 `operation_id`、条目、入队时的条目版本、`primary_epoch`、判据哈希、结果、说明、服务器 base URL 和项目 ID；`AppModel.appendCheck` 在发请求前写入 Application Support 下的 JSON 文件，201 后删除。传输错误、5xx、408、429、401、解码失败和 409 `OPERATION_IN_PROGRESS` 保留并可自动重发；其他 4xx 也保留，但写入 `lastError` 并停止自动重发。下次连接成功且节点可写时 `flushPending()` 只重发 base URL、项目都匹配且没有 `lastError` 的记录，清单页的待发送数量也只统计当前目标。

单测覆盖：503 后队列保留、`flushPending()` 重发同一 `operation_id` 并收到 201、队列清空；连接成功后自动 flush 预置队列；换 base URL 或项目不向新目标发送旧队列；409 后保留失败项、不自动重发、可删除；文件 store 的写入/读回/清空。文本发件箱的 UI 测试覆盖 503 后的表单提示、清单 banner/重试按钮，以及 409 后的失败 banner、发件箱条目及其说明；文本 UI 用例没有点重试，照片路径另有 `testPhotoUploadFailureQueuesAndRetryUploads` 点重试并回读。前台联网恢复重试见下节；文本发件箱仍无后台任务、退避计时、容量上限或批量清理；失败项会一直留到手动删除；队列按 base URL 和项目绑定，切换目标时旧队列保留但不在当前清单计数；没有做真机强杀重启恢复。

## 前台联网恢复重试

`RenoApp.swift` 的 `ConnectivityMonitor` 用 `NWPathMonitor` 监听路径：从不可用变回可用时调用 `AppModel.connectivityRestored()`；`RootView` 回到 `.active` 时再 `refresh()` 一次，补掉 App 在后台期间可能错过的回调。`connectivityRestored()` 只在已连接、有项目、节点可写时调用现有 `flushPending()`，base URL/项目绑定、失败项跳过和照片先上传再提交都不变。单测 `testAppendCheckQueuesRetryableFailureAndConnectivityRestoreFlushesWithSameOperation` 验证首次 503 入队后由恢复回调重发同一 `operation_id`、请求体一致并清空队列。

边界：只测了 `connectivityRestored()` 方法，`NWPathMonitor` 的真实路径变化和 `.active` 刷新没有 UI 自动化；只在 App 前台运行，App 被挂起/杀死后没有后台重试；没有退避计时或重试上限；没有真机或真实断网验证。

## 照片发件箱

上传前先把检查字段、来源 id 和 JPEG 一起落盘：照片存 Application Support/`Reno`/`pending-photos/<operation_id>.jpg`，JSON 仍走 `pending-checks.json`。清单页 banner 会标“（含照片）”，发件箱条目显示“含照片，重试时先上传”。上传成功后把附件 id 写回队列、删掉照片文件，再提交检查；提交失败则保留附件引用，不重复上传。上传遇到可重试错误时保留照片并回清单；非重试错误丢弃预存记录、只报错。单张上限 8 MB。

单测覆盖照片 store 的写入/读回/删除/清空，入队后首次上传 503 保留照片且不发检查、第二次上传 201 后带附件引用提交，删除待发记录同时删照片，以及 `recordUploadedAttachment` 写回附件 id 后 flush 不再上传、直接带引用提交。UI 测试 `testPhotoUploadFailureQueuesAndRetryUploads` 用 stub 的一次性 503（仅 Debug 的 `RENO_UI_TEST_UPLOAD_FAIL` 带测试头）验证清单 banner 和重试后的详情回读；`testPhotoOutboxSurvivesRelaunch` 验证入队后终止 App、重启并重新连接时自动 flush；`testPhotoOutboxSurvivesKillDuringUpload` 用 6 秒上传延迟，在提交 1 秒后终止 App，验证重启后补传并回读。第二十轮在隔离 QA 真实 FastAPI 上重跑这两条：成功路径 19.568s，服务端回读说明、`commit_seq=1`、附件 `ready/readable`、1015 bytes；上传途中强杀 28.094s，重启后自动补传并回读“真实服务上传途中重启”、`commit_seq=2`；两次检查各 1 个附件，被杀上传没有留下额外附件，本次未观察到重复上传。边界：非重试上传错误不排队；上传成功后、附件 id 写回前的极短窗口被杀仍可能重复上传；没有后台任务、联网监听或自动重试；队列 JSON 损坏会让旁路照片成为无引用文件，没有清理；没有真机/生产服务验证。

## 未提交草稿

记录表单按条目保存未提交草稿：`Application Support/Reno/drafts/<item_id>.json` 存结果、说明、是否有照片、服务器 base URL 和项目 ID，`<item_id>.jpg` 存 JPEG，不保存令牌。恢复时校验 base URL 和项目，换服务器/项目不会串用。说明和结果变化时写 JSON；照片只在首次选图/拍照或更换时写字节，纯文字更新保留已有照片。取消、提交成功或记录写入发件箱时删除草稿；非重试上传错误丢弃队列后重新保存；409 等表单内错误保留。恢复时若存在同条目、同说明且可自动重发的队列记录，会删草稿并跳过恢复，避免重复提交。

单测覆盖草稿 store 的文字+照片往返、文字更新保留照片、`hasPhoto=false` 删除照片和删除条目。UI 测试 `testDraftSurvivesKillBeforeSubmit` 在注入照片、输入说明后直接终止 App，重启并重新连接后再次打开同一条目，说明和照片预览都恢复。边界：每条目只保存一份草稿，没有多草稿/版本；不检查条目是否已在别处变化，提交仍按打开详情时的版本走原有 409；取消直接删草稿，没有确认；队列写入和草稿删除不是原子操作，极窄窗口仍有重复提交可能；没有过期、容量上限或清理 UI；照片不加密（依赖 iOS 文件保护），也没有单独 8 MB 上限。

## 附件上传、相册与相机

- `ChecklistItem.refs` 解码条目的来源引用；详情 fixture 带一个 `source` ref。
- `CheckSubmission.attachmentRefs` 可随记录提交；`PendingCheck.attachmentRefs` 保存同一组 id，旧队列缺字段时按空数组重放，重放请求与服务端 canonical JSON 哈希保持一致。
- `APIClient.uploadAttachment` 向 `POST /api/sources/{source_id}/attachments` 发 multipart 单文件，带令牌、`X-Operation-Id`、`X-Primary-Epoch`；`AppModel.uploadAttachment` 拒绝空数据和只读节点。
- 单测验证 multipart 头/体、令牌头、操作头和 201 回执解码；`AppModel` 层验证连接后可上传并返回附件 id。第十五轮时还没有相机和照片发件箱，照片发件箱一节已补上传失败本地保留；上传成功但记录提交失败会留下孤儿附件。
- 记录表单在条目带 `source` ref 时显示「现场照片」；`PhotosPicker` 选图后转 JPEG（质量 0.8），提交时先把字段和照片预存到发件箱，再上传，成功后才把附件 id 放进检查记录。同一次表单重试复用已上传 id。
- UI 测试断言 `record.photo.section`/`record.photo.pick` 存在；另有 Debug 下 `RENO_UI_TEST_PHOTO=1` 注入 32×32 内存 JPEG 的用例，覆盖上传、带附件引用提交和回读说明。系统相册选择本身没有自动化，测试注入不写相册。正常情况下照片字节只在内存；提交时会把照片写入发件箱，上传成功后再删除，上传成功但回执丢失后重试可能生成重复附件；没有裁剪/缩放，大图可能 413。
- 隔离 QA 真实 FastAPI 联调：外部 QA 根 + 无 worker；API 建来源和带 source ref 的条目；Debug 模拟器经 SSH 反向隧道上传注入照片。`POST .../attachments` 201、`POST .../checks` 201，服务端回读说明成功，附件 `ready/readable`、1015 bytes，`GET /api/attachments/{id}/file` 200 `image/jpeg` 且服务端完整性检查通过。仍不是生产/真机，也不是系统相册选择；QA 实例已停并删除。
- 相机按钮只在 `UIImagePickerController.isSourceTypeAvailable(.camera)` 为真时显示；`CameraPicker` 用 `UIImagePickerController` 拍完取原图，走与相册相同的 JPEG/上传路径。模拟器 UI 用例用 `XCTAssertFalse` 断言 `record.photo.camera` 不存在；真机权限、拍摄方向和取消未验证。Debug/Release 的 Info.plist 都已带 `NSCameraUsageDescription`，并用 `plutil` 在构建产物里核对过。

## 隔离 QA 写联调

仓库外临时 QA 根 + 独立 `RENO_QA_ROOT` / `RENO_CONFIG_FILE` / `RENO_DATA_DIR`，Windows 侧 `create_app(start_worker=False)` 起临时 FastAPI，Mac 通过 SSH 反向隧道访问。先用 API 建清单/条目，再跑 `testAppendCheckShowsSavedNote`；服务端回读说明成功。随后验证了同信封重放、旧版本 409、同编号不同内容 409 和回执 200。临时实例和隧道已停，未改生产配置或 `data/`。

## 已知限制

- 只在 iOS 27.2 模拟器验证过；**iOS 17/18 行为没有验证**（本机没有老 runtime）。
- 真机、真机相机实拍未验证；相机入口已接但只有模拟器“无相机”路径；照片发件箱已接失败入队/重试、模拟器重启和上传途中强杀，并在隔离 QA 真实服务上跑通成功路径和上传途中强杀恢复，未提交草稿可重启恢复；前台联网恢复已接，两者后台重试/过期清理未验证；相册选择已接到上传协议，stub 下带照片提交和隔离 QA 真实上传已验证，生产/真机和系统相册选择未验证；文本发件箱已实现；写路径覆盖 `inspection` 的 stub 回显和隔离 QA 真实服务联调，生产库写入未验证。
