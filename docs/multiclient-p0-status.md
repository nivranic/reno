# 三线客户端拆分 · P0/M0 进度记录（2026-12-01 起）

> 依据：`docs/pre-multiclient-baseline-2026-12-01.md`（下称“基线”）与 `docs/pre-multiclient-review-2026-12-01.md`（下称“证据册”）。两份当前均未提交，结论以它们为准。
> 范围：只推进基线 §8.3 的平台无关 P0 与 §8.4 的 M0；原生端已按 §10 的 F1–F3 回答先做 iOS，Android 未开始。未新建分支、未启用任何代理类工具；除第六轮临时启动的只读 API 和第九轮隔离 QA 写实例（均 `start_worker=False`，已停）外，未启动或改动正在运行的服务。
> 记录原则：只写实际做过的验证；浏览器/设备行为标为未验证，不拿单元测试冒充真机结论。
> 轮次：第一轮完成 P0-2/4/5/6；第二轮完成 P0-3（PWA 最小集）；第三轮完成 P0-7（PR 快速集与文档漂移）；第四轮完成 P0-8（拍照入口减步，真机计时未做）；第五轮完成 M0（契约夹具与回放）；第六轮完成 iOS 原生只读第一切片（独立记录见 `docs/native-ios-status-2026-12-02.md`）；第七轮完成 iOS 401/403 端到端与 AppModel 令牌清理测试；第八轮完成 iOS 追加检查记录的写路径（stub 级）；第九轮完成隔离 QA 真实服务上的 iOS 追加记录联调（重放/409/回执）；第十轮补 iOS 409 冲突 UI 测试；第十一轮完成 iOS 文本发件箱；第十二轮补发件箱 base URL 绑定与自动 flush 测试；第十三轮补项目绑定与当前目标队列计数；第十四轮保留失败项并提供发件箱查看/删除；第十五轮接通附件 multipart 上传与 outbox 附件引用；第十六轮接相册 PhotosPicker 和带照片提交，并补隔离 QA 真实附件上传；第十七轮接相机入口（真机拍摄未验证）；第十八轮接照片发件箱（可重试上传失败入队、重试和模拟器强杀重启恢复）；第十九轮接未提交草稿恢复（文字+照片，模拟器强杀）；第二十轮在隔离 QA 真实服务上跑通照片发件箱成功路径和上传途中强杀恢复；第二十一轮接前台联网恢复自动重试（NWPathMonitor + 回前台刷新）；第二十二轮补 H5 现场照片 IndexedDB 恢复的 Chromium e2e（含恢复后上传、带附件保存和断网回执）；第二十三轮补 PWA 离线外壳 Chromium e2e，并修 `/icons/*` 嵌套静态文件 404、SW 未预缓存入口、懒加载 chunk 未覆盖三个问题，另给构建注入版本化缓存名；第二十四至三十七轮推进 iOS 原生（发件箱容量、草稿过期、失败项清空等）；第三十八轮补采集入口断网重连的 Chromium e2e（8 passed，32.3s）；第四十轮补受控 SW 版本切换 e2e（旧 cache 清理，2 passed，11.2s）；第四十一轮复跑 PR 快速集 568 passed（5:28）并跑 TS 契约解码 5 passed；第五十轮复跑 PR 快速集 568 passed（5:20），并把附件重试改为大写首传/小写同 id 重放；第五十一轮补 iOS 草稿列表和单条删除（61 单测 + 12 UI 测试）；第五十二轮补草稿条目标题；第五十三轮补草稿 30 条/50 MB 提示；第五十四轮把回执查询接入 iOS 发件箱；第五十五轮补 stub 回执端点和 UI 404 查询测试；第五十六轮补待发送查看入口和回执 200 UI 测试；第五十七轮补冲突后手动重读；第五十八轮补 WebKit 26.6 手机宽度 12 路由巡检（12 passed，30.0s），新增可选 `frontend/playwright.webkit.config.ts`；第五十九轮把 H5 待上传照片改为存 ArrayBuffer 字节并跑 WebKit 现场流程（6 passed / 2 skipped）；第六十轮补 IME Enter 的 Chromium e2e（1 passed）；第六十一轮跑 19 个产品 e2e spec（70 passed、1 flaky failed、4 skipped，9.7m），失败项单独复跑 1 passed；第六十二轮补 arrayBuffer 失败回退的单测（8 passed），并核实 WebKit 离线文件读取的三种方式都失败；第六十三轮修 PR 快速集里 150ms 租约测试的竞态（模块 20 passed），但两次全量复跑各有一条不同的 flake，未取得 568 全绿；第六十四轮复跑 iOS 63 单测 + 13 条 XCUITest，0 failures（UI 299.5s）；第六十五轮给 iOS 两份 Info.plist 补 `NSLocalNetworkUsageDescription`，Debug/Release 构建产物均核对到该键；第六十六轮把 iOS 连接失败文案补上“检查 Wi-Fi/地址/端口/本地网络权限”，RenoTests 63 passed；第六十七轮新增 iOS 真机验收交接清单，并修正 H5 交接里过时的“PR 快速集 568 passed”说法；第六十八轮加 `tests/test_ios_plists.py` 锁定本地网络/相机说明和 Debug/Release ATS 差异（4 passed）；第六十九轮加连接失败本地网络提示的 XCUITest，UI 全量 14 tests / 0 failures。

## 状态总表（P0）

| # | §8.3 项 | 状态 | 证据/说明 |
|---|---|---|---|
| 1 | 真 iPhone H5 冒烟（12 项） | **未验证**（需真机） | 12 项清单见文末，可直接照做；本轮未接触 iPhone |
| 2 | 照片持久发件箱（H5） | **代码完成；Chromium e2e 通过、WebKit 照片重载通过，真机未验证** | ArrayBuffer 字节写入 IndexedDB（旧 Blob 记录仍可读）；`lib/pending-attachment-store.ts`；上传成功/手动清除后删除。`tests/e2e/field-checks.spec.ts` 在隔离 QA 真实服务 + Chromium 375×812 触摸上下文验证：同浏览器 reload 恢复现场照片、恢复后上传 201、带附件保存 201；新浏览器上下文无 IndexedDB 时正确要求重选。采集入口自动上传失败后，`online` 事件用同一 operation id 自动重试（组件测试 + 第三十八轮 Chromium e2e）。第五十九轮在 WebKit 26.6 下跑 `field-checks.spec.ts`：6 passed / 2 skipped；同浏览器重载恢复待上传照片、字段和预览通过；跳过的是 WebKit 离线选文件与 multipart 截断两个测试夹具限制，详见 P0-2 补充。真机强杀仍待验收 |
| 3 | PWA 最小集 | **代码完成；Chromium 127.0.0.1 冷启动离线外壳和受控 SW 版本切换通过，真机/HTTPS 未验证** | manifest + 192/512/maskable/apple 图标 + 主题色/apple-* 元标签 + HTTPS 下注册的 SW 外壳 + 决策页 `navigator.share()` + Android GET `share_target` 落到 `/collect`；LAN 明文 HTTP 不注册 SW。第二十三轮修了 `/icons/*` 被 SPA 静态回退 404（`app/main.py` 原先只放行 dist 根文件）和 SW 只缓存 HTML、未缓存入口 JS/CSS 的问题；`tests/e2e/pwa-shell.spec.ts` 验证根 scope 注册、首次断网直开 `/checks` 和 200 外壳；第四十轮 `pwa-update.spec.ts` 用受控静态服务器把 SW 缓存名从 v1 换到 v2，验证新版本激活并删除旧 cache。真机/HTTPS/真实部署升级仍待验证 |
| 4 | 采集入口令牌化 | **书签与文档完成；开关未改** | 书签按当前令牌加 `X-Reno-Token`；`docs/ios-shortcut.md` 改为共享表单 URL + 请求头；`auth_token` 保持原状，未开启 |
| 5 | 修 Safari IME 守卫 | **代码完成；WebKit 引擎手机布局通过，Safari 未验证** | `lib/use-ime-enter.ts` 跟踪 `compositionstart/end`，替换 3 处 `isComposing`；Vitest 覆盖两种事件顺序与 `keyCode 229`。第五十八轮用 Playwright WebKit 26.6 跑手机宽度 12 路由巡检：12 passed（30.0s），无 page error、无横向溢出；只验证布局/渲染；第六十轮补 Chromium e2e：`compositionend` 后 30ms 内的 Enter 不提交、80ms 后的 Enter 提交；WebKit 合成事件会让原生 `isComposing` 卡住，该用例在 WebKit 跳过。仍不等价 iOS Safari |
| 6 | 媒体服务端小改 + 一次实测 | **服务端完成；拖动实测未做** | 视频 `ETag`/`Last-Modified`/`If-Range`/`If-None-Match`/HEAD；附件显式注册 HEAD；帧响应 `ETag` + `Cache-Control` + 304。4 MiB 上限未动（仍待作者确认意图）；无 Android 模拟器实测 |
| 7 | PR 快速集入库 + 修文档漂移 | **代码完成；本机全量复跑不稳定，未取得 568 全绿** | 28 文件清单入库并在本机跑通（2026-12-02 复跑 568 passed，5:20）；新增 PR 快速 workflow；CI frontend 补 lint；§5.4 的 1/3/4/5/6/7/8/9 类文档已改，2 类在上一轮已修，10/11 类为基线自身更正记录 |
| 8 | 现场拍照入口减步 | **代码完成，真机计时未做** | `/checks` 每份未归档清单加「拍照记录」直达；`?capture=1` 自动展开首条未通过项的记录与照片区并滚动到它；预填「现场照片」来源、拍照后自动上传；9 步路径的实体手机计时仍待 |

## M0 状态

**完成。** 唯一表述边界：前端 `lib` 没有通用 DTO 运行时解析器，Vitest 覆盖现有辅助函数与全部响应的结构断言，不冒充“全 DTO 解码”。

- `contracts/cases/`：10 个端点各一条黄金样例 + 变体，共 10 个 case 文件；覆盖 401（缺/错令牌）、403（只读副本，替换本地 node identity）、同信封重放、同 `operation_id` 不同内容 409、旧 `base_revision` 409、缺 `base_revision` 428、判据哈希变化 409、附件重放/不同文件 409/不支持类型 415、回执 404/非法 UUID 400/主实例不可用 503；本地节点忽略读版本头也有变体。
- `contracts/protocol.md`：10 端点表、个人域四键信封、附件头、其余三套幂等机制、可选读版本头、错误分类、回执、令牌/媒体、附件约束、52 条不承诺。
- `tests/contract/`：`conftest.py` 建隔离场景；`test_contract_golden.py` 参数化回放并支持 `CONTRACT_RECORD=1` 重录；`test_contract_scope.py` 守住“恰好 10 条”。
- `frontend/src/lib/contract-golden.test.ts`：读同一批 JSON，覆盖 `checklistShareSelection`、`attachmentReadable`、`ApiError`/`errMessage` 与全部主响应结构。
- 未闭合：原生端已接入四份字段子集 fixture（`native/ios/RenoTests/fixtures/`）、只读路径、单条 `inspection` 写路径（stub 级）、文本发件箱、附件上传协议管道、相册选择 UI、相机入口、照片发件箱和未提交草稿，并在隔离 QA 真实服务上验证过文本写入、附件上传/关联，以及照片发件箱成功路径和上传途中强杀恢复；照片发件箱已在模拟器验证失败入队/重试、重启和上传途中强杀；未提交草稿已验证重启恢复；前台联网恢复重试和 BGTaskScheduler 后台刷新已接（真机唤醒未验证）；生产库写入、真机相机实拍、照片发件箱的后台重试、生产/真机相册上传未接；503 只覆盖“主实例身份缺失”这一条路径，存储/架构升级类 503 仍由既有 pytest 覆盖。

## 本轮实际改动（2026-12-01）

### P0-2 持久发件箱

- 新增 `frontend/src/lib/pending-attachment-store.ts`：按个人数据 scope + 草稿 key 存 Blob、文件名、类型、大小、原始修改时间；`durability: "strict"` 时在界面显示"强杀后可恢复"，否则明确降级提示；配额/打开失败不阻断当前页面内上传。
- `frontend/src/features/sources/attachment-uploader.tsx`：选择文件即入队；重开同一来源自动恢复；上传成功与"清除待上传文件"删除本机副本；写入按点击顺序串行，避免换图/清除的乱序覆盖。采集入口的自动上传失败后，浏览器恢复联网时用同一 `operation_id` 自动重试，用户不必在无信号现场再找按钮。
- 新增 `frontend/src/features/sources/attachment-uploader.test.tsx`、`frontend/src/lib/pending-attachment-store.test.ts`：覆盖重挂载恢复、上传成功删除、手动清除、跨 scope 隔离、同名替换，以及断网失败后 `online` 事件自动重试且两次请求 operation id 相同（组件测试 5 项）。
- 第三十八轮在隔离 QA 真实服务 + 375×812 touch Chromium 上补了重连 e2e：`?capture=1` 自动展开照片区，断网选照片后显示“尚未收到保存回执”，恢复联网触发 `online` 自动重试，POST 201 并显示“附件已就绪”；请求日志确认两次上传用同一个 `x-operation-id`。`field-checks.spec.ts` 8 passed（32.3s）；headless Chromium，不是真机或真实移动网络切换。
- 文案同步：`README.md`、`docs/mobile-h5-checklist.md`、`check-item-card.tsx` 不再声称"刷新后照片必丢"；仍保留"不会自动上传、无回执不算保存"的边界。

### P0-4 采集入口令牌化

- `frontend/src/features/collect/collect-page.tsx`：`bookmarkletCode(origin, token)` 仅在存在令牌时注入 `X-Reno-Token`，用 `JSON.stringify` 转义；页面提示令牌会写入书签代码、换令牌后需重拖。
- `frontend/src/features/collect/collect-page.test.tsx`：新增令牌头注入与转义断言；无令牌时仍只有 `Content-Type`。
- `docs/ios-shortcut.md`：改为"共享表单接收 URL（或剪贴板）→ POST + `X-Reno-Token` 头"；删除过时的"接口无鉴权"说法；列出分享面板只给文本、令牌不自动读取两个未在真机验证的边界。
- `README.md`：快捷指令说明与文档对齐。

### P0-5 Safari IME 守卫

- 新增 `frontend/src/lib/use-ime-enter.ts`：`compositionstart` 置位、`compositionend` 后保留 30ms 守卫、`keyCode === 229` 兼底、失焦复位；覆盖 Safari 先/后派发 `compositionend` 两种顺序。
- 替换 `ask-page.tsx`（问答发送）、`root-layout.tsx`（令牌输入回车）、`knowledge-candidate-picker.tsx`（候选搜索）三处 `nativeEvent.isComposing`。
- 新增 `frontend/src/lib/use-ime-enter.test.tsx`（5 项）。

### P0-5 补充：WebKit 引擎手机宽度巡检（第五十八轮）

- 本机安装 Playwright WebKit 26.6（`npx playwright install webkit`，浏览器缓存不提交）；新增 `frontend/playwright.webkit.config.ts`，只覆盖项目为 webkit，默认 `playwright.config.ts` 仍只跑 Chromium，`npm run test:e2e` 不受影响。
- 用隔离 QA fixture（`%TEMP%` 下的独立 root，端口 18802）跑 `mobile-audit.spec.ts`：412×915、`isMobile/hasTouch`、12 条路由全部通过，`12 passed (30.0s)`；每条断言 `#root` 可见、正文非空、无 page error、`document.scrollWidth <= clientWidth + 1`。
- 结论：WebKit 引擎下手机宽度布局没有横向溢出；这比 Chromium 更接近 iOS 渲染，但仍是桌面 WebKit，不是 iOS Safari，也没有验证 IME composition。
- 新增 `frontend/tests/e2e/ime-enter.spec.ts`：在真实 `/ask` 页面派发 `compositionstart`/`compositionend`，30ms 内 Enter 不发请求，80ms 后 Enter 只发一次；Chromium 1 passed（6.6s），WebKit 1 skipped（Playwright 无法驱动真实 IME，合成事件会让原生 `isComposing` 卡住）。
- QA root 与截图在验证后删除；隔离端口已释放。

### P0-6 媒体响应

- `app/storage_response.py`：视频响应带 `ETag`（资产 sha256）、`Last-Modified`（打开文件的 mtime）、`Cache-Control: private, max-age=86400`；`If-Range` 不匹配时回退 200；`If-None-Match` 弱比较返回 304；`head=True` 返回与 GET 相同头部、空 body，并关闭已打开文件。
- `app/api.py`：`/api/video/{id}/file` 显式注册 GET+HEAD；帧响应加 `ETag`（sha256+ms）与缓存头，命中 `If-None-Match` 时在抽帧前返回 304。
- `app/personal_api.py`：附件下载显式注册 GET+HEAD，HEAD 分支自此可达。
- 测试：`tests/test_storage_response.py`（条件请求、If-Range、HEAD、文件句柄）、`tests/test_frame_cache_api.py`（304 不触发抽帧、ETag 随 ms 变化）、`tests/test_robustness.py`（视频 HEAD/If-Range/304）、`tests/test_source_attachments.py`（附件 HEAD/If-Range）。
- 未做：4 MiB Range 上限未改；未用 API 34 模拟器与 >8 MiB 文件验证拖动后是否停播。

### P0-2 补充：WebKit 引擎照片持久化（第五十九轮）

- WebKit 26.6 探针：IndexedDB 本身可用，但 `store.put(File/Blob)` 返回 `UnknownError: Error preparing Blob/File data to be stored in object store`；同一记录存 `ArrayBuffer` 可以成功写入。
- `frontend/src/lib/pending-attachment-store.ts` 改为写 `bytes: ArrayBuffer`；读取时同时接受新 `bytes` 和旧 `blob`，旧记录不需要迁移；`asArrayBuffer` 兼容 jsdom/fake-indexeddb 的跨 realm ArrayBuffer。`File.arrayBuffer()` 在 WebKit 离线选文件时会抛 `NotReadableError`；`FileReader` 和 `new Response(file)` 也一样失败，属于 WebKit/Playwright 的文件读取限制。代码在 `arrayBuffer` 失败时回退到存 File，不把可暂存的浏览器一刀切掉；该回退不解决 WebKit 的 Blob 克隆限制，所以离线路径的跳过保持不变。
- 单测：`pending-attachment-store.test.ts` 8 项（新增“存 bytes 不存 Blob”“旧 Blob 记录仍可读”“arrayBuffer 失败时回退存 File”），`attachment-uploader.test.tsx` 5 项，共 13 passed；全量 `npx vitest run --maxWorkers=1` 50 文件/395 passed（625.88s），并行跑法一次 386/395、5 文件 9 failed，失败文件串行复跑通过；`npm run typecheck` 通过，`npm run lint` 0 error、1 个既有 warning；`npm run build` 通过。
- Chromium `field-checks.spec.ts`：8 passed（35.5s）。WebKit：6 passed / 2 skipped（39.9s），通过项包含“同浏览器 reload 从 IndexedDB 恢复待上传照片、字段和预览”。
- WebKit 跳过的两条：①“camera and file selection…”用 Chromium 特定的 multipart 截断方式，WebKit 的 body 截断仍被服务端接受，验证不了 400；②“capture entry retries…”在离线上下文选文件会得到 `NotReadableError`，重连路径只在 Chromium 验证。

边界：桌面 WebKit，不是 iOS Safari；两条跳过路径在 WebKit 下未验证；没有真机强杀、没有真实移动网络切换；写测试图片是隔离 QA fixture 的合成样本。

### P0-3 PWA 最小集（第二/二十三/四十轮）

- `frontend/public/manifest.webmanifest`：`standalone`、`start_url`/`scope` 为 `/`、主题色、192/512/maskable 图标、现场核对与采集两个快捷入口；`share_target` 用 GET 把 Android 分享的 `url`/`text` 送到 `/collect`。
- `frontend/public/icons/`：由 `favicon.svg` 同一图形生成 180/192/512 与 maskable-512 PNG。
- `frontend/index.html`：manifest、apple-touch-icon、`apple-mobile-web-app-*`、`mobile-web-app-capable`、明暗两套 `theme-color`。
- `frontend/public/sw.js`：安装时预缓存外壳、manifest 与图标，再读取构建生成的 `/precache-manifest.json`，把全部 `/assets/*`（含懒加载路由 chunk）一次缓存；manifest 缺失时退回解析外壳 HTML 的入口资源。导航网络优先、失败回退缓存的外壳；`/assets/*` 缓存优先；`/api/*` 与跨域请求不拦截；激活时清旧缓存并 `clients.claim()`。构建会把 `CACHE` 替换成 `reno-shell-v3-<assets hash>`；资产变化时 SW 字节也变化，旧 cache 在激活时删除。
- `frontend/vite.config.ts`：build 时生成 `precache-manifest.json`，列出 47 个 `/assets/*` 文件，并把 `dist/sw.js` 的缓存名改成带资产哈希的版本；这样首次离线打开未访问过的 `/checks` 也有路由 chunk，不必先在线预热。
- `app/main.py`：SPA 静态回退原先只放行 dist 根文件，`/icons/*` 这类子目录文件被当成缺失路由返回 404，导致 SW `cache.addAll(PRECACHE)` 安装失败；第二十三轮改为允许 dist 下任意已存在文件（仍做 `..` 与解析后目录边界检查）。
- `frontend/src/lib/pwa.ts`：只在生产构建、`isSecureContext` 且有 `serviceWorker` 时注册；HTTP 局域网静默跳过。
- `frontend/src/lib/share.ts`：决策详情“分享链接”优先 `navigator.share`，取消不报错，不可用时复制链接，再不可用给出手动复制提示；分享前会去掉页面 URL 里的 `?token=`，避免把访问令牌带出去。
- 采集页：读取分享参数，显示“从系统分享收到一条链接”，点“导入这条链接”才提交；`javascript:` 等非 http(s) 输入不会被当成链接。
- 测试：`src/lib/sw.test.ts` 在 VM 里执行真实 `sw.js`（安装/构建资源清单/入口资源回退/激活/API 跳过/静态缓存/离线外壳，7 项）、`pwa-assets.test.ts` 校验 manifest、图标像素尺寸与 index.html 链接、`share.test.ts` 覆盖分享/取消/复制/不可用、采集页测试覆盖分享入口与手动导入；`tests/e2e/pwa-shell.spec.ts` 在隔离 QA 真实服务 + Chromium 上验证根 scope 注册、图标 200、安装后首次断网直开未访问过的 `/checks`（不先在线预热）仍返回 200 且外壳可见；`tests/test_web_ui_fallback.py` 增加嵌套静态文件用例。
- 第四十轮新增 `tests/e2e/pwa-update.spec.ts`：起一个只读静态服务器，先让 SW 用 `reno-shell-v3-v1` 安装并控制页面，再把 `sw.js` 的缓存名改成 `v2`、reload，断言 `v2` cache 出现、`v1` cache 被 activate 清理；`pwa-shell + pwa-update` 2 passed（11.2s）。这验证的是受控静态服务器，不是真实部署或 HTTPS。
- 未验证：HTTPS 环境、实体 iPhone/Android 安装、真机离线外壳、系统分享面板；LAN HTTP 下本来就不会有 SW。Chromium 127.0.0.1 的冷启动离线外壳已在第二十三轮通过（见证据表），受控 SW 版本切换在第四十轮通过；仍不等于真机/HTTPS/真实部署升级。

### P0-7 PR 快速集与文档漂移（第三轮）

- `tests/pr_fast.txt`：证据册 §E.4 的清单，现为 28 个后端文件（本轮加 2 个契约测试）；2026-12-01 Windows 实测 567 passed、414s（6:53），2026-12-02 复跑 568 passed、328.68s（5:28）。
- `.github/workflows/pr-fast.yml`：PR 路径过滤，frontend（typecheck/lint/vitest/build）与 backend-fast（清单文件）两个 job；全量 `ci.yml` 仍是发布门禁。原先 backend 步骤直接 `xargs ... < tests/pr_fast.txt`，会把文件里的 `#` 注释当参数；已改为 `grep -v '^[[:space:]]*#'` 过滤后再 `xargs`，本轮只做 YAML 解析与本地等价命令，未在 GitHub 实跑。
- `.github/workflows/ci.yml` 的 frontend job 补 `npm run lint`，与 P0 要求一致。
- `docs/mobile-h5.md`：底部导航改为 6 项（我的装修/收件箱/知识问答/搜索/争议复核/报告）；显示/隐藏规则改为"除 `/videos/:id`、`/ask`、`/reports?r=` 外显示"；触控尺寸改为 41.25/33.75 并补 `iconSm`；补个人域 6 条路由；说明原方案文件未入库。
- `docs/mobile-h5-test-report.md`、`docs/frontend-testing.md`：加 2026-12-01 现状行（48 文件/379 项、19 个 e2e spec、主包 458.09 kB），历史数字标注为历史，不再当基线。
- `docs/HANDOFF.md`：改为"CI 存在但未当门禁"，并指向 PR 快速集。
- `docs/收藏夹批量导入.md`：入口改为导入弹窗的「批量(一行一条)」标签；实测范围限定为当时的 douyin 预检。
- `scripts/quota_guardian.sh`：注明探针模型是 paas 的 `glm-4.6`、与产品 coding-plan 模型不同；未改行为，未调用 API。
- 基线 §5.4 加 P0-7 处置说明，§9 的"没有 CI"过时注记同步；第 10/11 类是基线自身的更正记录，正文已按证据册 H.7 改过。
- 未改：`glm-4.6` 是否仍可用（未调用 API）；基线第 2 类的书签/快捷指令令牌化在上一轮已完成，本轮只复核。
- 2026-12-03 第一次复跑 28 文件：`567 passed / 1 failed`（23:15），失败是 `tests/test_maintenance_tasks.py::test_daemon_waits_out_an_abandoned_lease_without_another_user_request`。根因在测试自身：`LEASE_MS=150` 会在守护线程 acquire 与第一次 claim 之间到期，加载高时 claim 永远看不到有效租约。改成显式把放弃的租约写成已过期，不再缩短全局 `LEASE_MS`；`tests/test_maintenance_tasks.py` 20 passed（98.43s）。
- 修复后再跑全量：`567 passed / 1 failed`（23:55），这次是 `tests/test_personal_share_preview_api.py::test_summary_sql_reads_fixed_fields_without_project_card_or_reference_private_payloads`；该用例单跑 1 passed（11.38s）。因此本机没有取得 568 全绿的当次记录，不把 flake 写成产品回归，也不把 567/568 写成通过。
- 2026-12-03 第三次复跑：`561 passed / 5 failed / 2 errors`（24:03）；失败集中在 personal projects/share/cloud read、contract golden 和 api read robustness。把涉及模块单独复跑：`95 passed`（7:12），未复现。看起来是全量时序/资源下的跨测试不稳定，不是稳定产品失败；但仍没有全绿证据。

### 全量产品 e2e（第六十一轮）

- 隔离 fixture：`prepare_product_fixture.py --root <TEMP> --port 18805 --reconciliation --derivation --budget-task`；Chromium 默认配置，跑 19 个产品 spec（排除需要独立 sync fixture 的 `sync-chain.spec.ts`、`sync-recovery.spec.ts`）。
- 结果：`70 passed`，`1 failed`，`4 skipped`，耗时 9.7 分钟。失败是 `personal-draft-scope.spec.ts` 的 `/checks keeps unsent text quarantined after an explicit capability transition`，报错为 route callback 里 `route.fetch` 遇到 “Test ended”，不是产品断言失败。
- 该用例单独复跑：`1 passed (5.6s)`（含启动共 30.1s）。因此按全量时序下的 flaky 处理，不写成产品回归已修复，也不把整套写成全绿。
- 4 个 skip 来自 fixture/设备条件（云读、预算、相机指针等），没有为凑绿改断言；sync 套件需要自己的 sync-chain manifest，本轮未跑。

边界：只有 Chromium；不是真机、不是 iOS Safari。全量 e2e 不能替代 PR 快速集的 pytest 结果，本轮也未重跑后端。

### P0-8 现场拍照入口减步（第四轮）

- `frontend/src/features/checks/checks-page.tsx`：每份未归档清单增加「拍照记录」链接，直达 `/checks/:instanceId?capture=1`；卡片主体仍是清单详情链接，归档清单不显示拍照入口。
- `frontend/src/features/checks/check-detail-page.tsx`：读取 `capture=1`，选第一条 `current_result !== "pass"` 或 `needs_recheck` 的条目（全通过时回退第一条），只给该条传 `captureEntry`。
- `frontend/src/features/checks/check-item-card.tsx`：`captureEntry` 为真时自动展开记录表单与「照片与附件」区，并把条目滚到视区中间；「新建现场照片来源」预填类型和当天标题，保存后自动选中该来源。
- `frontend/src/features/sources/attachment-uploader.tsx`：新增 `autoUpload`，拍照入口下选中文件即上传，保留手动「上传所选文件」作为失败后的重试；本机暂存删除顺序仍由串行 store 队列保证。
- `frontend/src/features/sources/source-record-dialog.tsx` / `source-editor-button.tsx`：支持 `preset`，现场照片来源的草稿键与普通新建来源分开，避免两种预填互相污染。
- 测试：`checks-page.test.tsx`（直达链接、归档隐藏）、`check-detail-page.test.tsx`（`?capture=1` 展开记录与照片区）、`check-item-card.test.tsx`（`captureEntry` 展开）、`attachment-uploader.test.tsx`（自动上传）、`source-editor-button.test.tsx`（预填类型/标题并保存）。
- 未解决/未验证：来源记录仍是必要前置，只是从“选类型、起标题”降为“保存预填标题”；9 步路径的实体手机计时未做；相机拉起、滚动定位和自动上传在真实设备上的表现未验证。

### M0 契约冻结（第五轮）

- `contracts/README.md`：目录、黄金样例格式、占位符/归一化规则、录制与校验命令、原生端挂载方式。
- `contracts/protocol.md`：10 端点表、个人域四键信封、附件上传头、其余三套幂等机制、可选读版本头、错误分类表、回执语义、令牌/媒体鉴权、附件类型与 HEIC、52 条不承诺。
- `contracts/cases/`：10 个端点各一条主样例，共 10 个文件；变体覆盖重放、同编号不同内容、旧/缺条目版本、判据哈希变化、401、403、400、404、409、415、428、503，以及本地节点忽略读版本头。
- `tests/contract/conftest.py`：隔离库与标准场景（项目、来源、清单、条目、PNG 附件、一条观察记录）；`test_contract_golden.py` 参数化回放并支持 `CONTRACT_RECORD=1` 重录；`test_contract_scope.py` 断言恰好 10 条且都已录制。
- `frontend/src/lib/contract-golden.test.ts`：同一批 JSON，覆盖 `checklistShareSelection`、`attachmentReadable`、`ApiError`/`errMessage` 与全部主响应结构；不冒充全 DTO 运行时解码。
- `tests/pr_fast.txt` 与 `tests/test_pr_fast_list.py`：把 2 个契约测试加入 PR 快速集，清单守卫从 26 改为 28。
- 未解决/未验证：原生端已接入只读第一切片、单条 `inspection` 写路径（stub + 隔离 QA 真实服务各一次）、文本发件箱、附件上传协议管道、相册选择 UI、相机入口和照片发件箱；隔离 QA 真实服务已验证附件上传/关联，生产/真机上传未跑；相机只有模拟器“无相机”路径，未真机实拍；照片发件箱已覆盖失败入队/重试/删除、模拟器重启和上传途中强杀，未提交草稿已覆盖重启恢复；照片发件箱的隔离 QA 真实服务成功路径和上传途中强杀恢复已跑；前台联网恢复重试已接，后台重试未跑；生产服务写入未跑；503 只覆盖“主实例身份缺失”一条路径；服务端其他 52 条路由明确不承诺。

## 验证记录（实际执行）

| 命令 | 结果 |
|---|---|
| `cd frontend && npm run typecheck` | 通过 |
| `cd frontend && npm run lint` | 0 error；1 条既有 `react-hooks/exhaustive-deps` warning（`use-receipt-mutation.tsx`，本轮未改该逻辑） |
| `cd frontend && npx vitest run src/lib/use-ime-enter.test.tsx ...`（IME/发件箱/书签） | 16 项通过 |
| `cd frontend && npm test`（默认并发） | 新增测试前的一次全量：360 通过、1 个 5s 超时（`import-dialog.test.tsx`，单跑 8/8 通过；既有慢用例，非本轮改动） |
| `cd frontend && npx vitest run --maxWorkers=1`（第一轮，含 IME/发件箱/书签） | 45 文件、362 项全部通过（195s） |
| `cd frontend && npx vitest run --maxWorkers=1`（第二轮，加 PWA/SW/分享） | 48 文件、379 项全部通过（200s） |
| `cd frontend && npx vitest run --maxWorkers=1`（第四轮，加拍照入口） | 49 文件、384 项全部通过（211s） |
| `cd frontend && npx vitest run --maxWorkers=1`（第五轮，加契约回放） | 50 文件、389 项全部通过（236s） |
| `cd frontend && npm run build`（第五轮） | 通过（8.86s；测试文件不进产物） |
| `cd frontend && npm run build`（第四轮） | 通过（8.73s） |
| `cd frontend && npm run build`（第二轮） | 通过（约 9s）；`dist/` 含 manifest、sw.js、4 个图标 |
| `.venv/Scripts/python -m pytest tests/test_storage_response.py tests/test_frame_cache_api.py tests/test_robustness.py -q` | 76 passed（最终代码） |
| `.venv/Scripts/python -m pytest tests/test_storage_response.py tests/test_frame_cache_api.py tests/test_source_attachments.py -q` | 60 passed（最终代码） |
| `.venv/Scripts/python -m pytest tests/test_sync_visibility.py tests/test_sync_agent_http.py tests/test_web_ui_fallback.py tests/test_personal_attachment_lifecycle.py tests/test_personal_attachment_failure_authority.py -q` | 55 passed（320s；在最后 304 头微调之前，微调部分由上面 76 项覆盖） |
| `$files = Get-Content tests\pr_fast.txt \| Where-Object { $_ -and -not $_.StartsWith('#') }; .venv/Scripts/python -m pytest -q @files`（第五轮，28 文件） | 567 passed、2 warnings（414s / 6:53） |
| 同上（第四十一轮复跑，2026-12-02） | 568 passed、2 warnings（328.68s / 5:28）；含 `tests/contract` 的 10 条回放 |
| 同上（第五十轮复跑，2026-12-02） | 568 passed、2 warnings（320.84s / 5:20）；含附件大写首传/小写同 id 重放 |
| `cd frontend && npx vitest run src/lib/contract-golden.test.ts`（第四十一轮） | 5 passed（3.59s），与 pytest 读同一批契约 JSON |
| `.venv/Scripts/python -m pytest -q tests/contract tests/test_pr_fast_list.py`（第五轮） | 13 passed（22s；10 条契约回放 + 2 条范围/录制完整性 + 1 条清单守卫） |
| `CONTRACT_RECORD=1 .venv/Scripts/python -m pytest -q tests/contract`（第五轮录制） | 12 passed（10 条回放 + 2 条范围）；随后无环境变量的校验再次 12 passed |
| `cd frontend && npx vitest run src/lib/contract-golden.test.ts`（第五轮） | 5 passed |
| `.venv/Scripts/python -m pytest tests/test_pr_fast_list.py -q` | 1 passed（清单现指向 28 个存在的文件） |
| `.venv/Scripts/python -c "import yaml; ..."`（两个 workflow） | YAML 解析通过 |
| Mac：`xcodebuild ... -only-testing:RenoTests test`（第七轮） | 35 tests、0 failures |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + `-only-testing:RenoUITests`（第七轮） | 3 UI tests、0 failures（正常路径、401、403；stub 分支日志命中） |
| Mac：`xcodebuild ... -only-testing:RenoTests test`（第八轮） | 38 tests、0 failures |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + `-only-testing:RenoUITests`（第八轮） | 4 UI tests、0 failures（新增追加记录并回读 `current_check.note`） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十轮） | 38 unit + 5 UI tests、0 failures（新增 409 当前版本/提交禁用） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十一轮） | 41 unit + 6 UI tests、0 failures（文本发件箱：文件 store、503 后重发同一 `operation_id`、清单页 banner） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十二轮） | 43 unit + 6 UI tests、0 failures（发件箱绑定 base URL；连接后自动 flush 预置队列；换服务器不发旧队列） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十三轮） | 44 unit + 6 UI tests、0 failures（绑定项目；换项目不发旧队列；待发送数只算当前目标） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十四轮） | 45 unit + 6 UI tests、0 failures（409 失败项保留、不自动重发、可删除；UI 覆盖失败 banner/发件箱） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十五轮） | 46 unit + 6 UI tests、0 failures（附件 multipart 上传/回执解码；outbox 保存 attachment_refs；fixture source ref） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十六轮） | 47 unit + 7 UI tests、0 failures（AppModel 上传；PhotosPicker 区域/入口；Debug 注入照片上传并回读，见 `testAppendCheckWithInjectedPhotoUploadsAndSaves`） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第十八/十九轮） | 52 unit + 11 UI tests、0 failures（照片 store 往返；上传 503 后保留照片且不发检查；重试上传→带附件引用提交；删除待发记录同时删照片；附件 id 写回后不再上传；UI 一次 503 后 banner“含照片”、点重试后回读；重启和上传途中强杀后自动 flush 并回读；未提交草稿强杀后恢复说明和照片） |
| Mac：`RENO_STUB_PORT=18765 python3 Tools/stub_server.py` + full `test`（第二十一轮） | 52 unit + 11 UI tests、0 failures（新增 `connectivityRestored()`：首次 503 入队后重发同一 `operation_id`、请求体一致并清空队列；NWPathMonitor 实际路径变化未做 UI 自动化） |
| 前端组件测试（本轮） | `npx vitest run src/features/sources/attachment-uploader.test.tsx`：5 passed。新增“采集入口自动上传断网失败后，`online` 事件用同一 `operation_id` 自动重试并成功”的用例；不涉及真机，也不能证明真实移动网络切换。 |
| 隔离 QA FastAPI + Chromium Playwright（第二十二轮） | `prepare_product_fixture.py --port 18770` 新 QA 根 + `npx playwright test tests/e2e/field-checks.spec.ts`：7 passed（27.4s）。新增“同浏览器 reload 从 IndexedDB 恢复待上传照片”用例；原照片用例改为等“文件已暂存在本机”后 reload，恢复后直接上传恢复的 Blob（201），保存检查 201 且 `attachment_refs` 含附件 id；新浏览器上下文无 IndexedDB 时显示“已不在本机暂存中，请重新选择；文字草稿已恢复”；保存请求用 `route.abort("failed")` 模拟无回执，reload 后查无回执、同请求重试 201。375×812 touch、headless Chromium，不是真机。另跑 `vitest run` 的 `pending-attachment-store.test.ts` + `attachment-uploader.test.tsx`：9 passed |
| 隔离 QA FastAPI + Chromium Playwright（第二十三轮） | `prepare_product_fixture.py --port 18774` + `npx playwright test tests/e2e/pwa-shell.spec.ts tests/e2e/field-checks.spec.ts`：8 passed（30.8s）。PWA 用例：`/icons/icon-192.png` 200 `image/png`；SW 根 scope 注册并控制页面；构建 `dist/precache-manifest.json` 列出 47 个 `/assets/*`，install 全部预缓存，`dist/sw.js` 的 `CACHE` 为 `reno-shell-v3-4d34f5d3c6`；不先访问 `/checks`，直接 `context.setOffline(true)` 打开 `/checks` 仍返回 200、外壳可见、无动态 import 失败；该用例 `--repeat-each=3` 3 passed（11.6s）。单测 `sw.test.ts` 7 + `pwa-assets.test.ts` 5 = 12 passed；后端 `tests/test_web_ui_fallback.py` 13 passed（新增 `/icons/icon-192.png` 嵌套静态文件用例）。headless Chromium，不是真机或 HTTPS |
| 隔离 QA FastAPI + Chromium Playwright（第三十八轮） | `prepare_product_fixture.py --port 18777` 新 QA 根 + `npx playwright test tests/e2e/field-checks.spec.ts`：8 passed（32.3s）。新增采集入口重连用例：`?capture=1` 自动展开记录与照片区，`context.setOffline(true)` 后选照片，自动上传失败显示“尚未收到保存回执”；`setOffline(false)` 触发 `online`，同一页面自动重试，POST 201，显示“附件已就绪，可用于保存记录。”。`page.on("request")` 记录两次上传的 `x-operation-id`，断言共 2 次且去重后 1 个。375×812 touch、headless Chromium，不是真机或真实移动网络切换 |
| 隔离 QA FastAPI + Chromium Playwright（第四十轮） | `prepare_product_fixture.py --port 18779` + `npx playwright test tests/e2e/pwa-shell.spec.ts tests/e2e/pwa-update.spec.ts`：2 passed（11.2s）。`pwa-update.spec.ts` 起受控静态服务器，先让 SW 以 `reno-shell-v3-v1` 安装并控制页面，再把 `sw.js` 缓存名改为 `v2` 后 reload，轮询到 `v2` cache 出现并确认 `v1` 被删除。`npm run typecheck` 通过，`npm run lint` 0 error、1 条既有 warning。headless Chromium，不是真机、HTTPS 或真实部署升级 |
| 隔离 QA FastAPI + Mac 模拟器（第二十轮） | `prepare_product_fixture.py` 新 QA 根 + `create_app(start_worker=False)`（18768）+ SSH 反向隧道。照片用例：上传/提交 201，回读 `note=iOS 照片发件箱真实服务记录`、`commit_seq=1`，附件 `ready/readable`、1015 bytes、`HEAD` 200。上传途中强杀用例（QA 侧延迟 6s）：重启后自动补传/提交，`note=真实服务上传途中重启`、`commit_seq=2`，当前附件 `ready/readable`；两次检查各 1 个附件，被杀上传没有留下额外附件，本次未观察到重复上传 |
| 隔离 QA FastAPI + Mac 模拟器（第十六轮补） | `POST .../attachments` 201、`POST .../checks` 201；服务端回读 `current_check.note`；附件 `ready/readable`、1015 bytes；`GET /api/attachments/{id}/file` 200 `image/jpeg`，服务端完整性检查通过 |
| Mac + 隔离 QA FastAPI（第九轮，同一用例单独跑） | `testAppendCheckShowsSavedNote` 1 test、0 failures；真实 SQLite 回读 `current_check.note` 成功 |
| 隔离 QA FastAPI 协议回放（第九轮） | 同信封重放 201（同一 `check_id`）；旧 `base_revision` 409 `REVISION_CONFLICT` + `current_revision=1`；同 `operation_id` 不同内容 409 `IDEMPOTENCY_KEY_REUSED`；回执 200 |
| Mac：`xcodebuild ... -configuration Release ... build`（第八轮） | `BUILD SUCCEEDED`（仅编译） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十一轮） | `BUILD SUCCEEDED`（仅编译；文本发件箱） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十二轮） | `BUILD SUCCEEDED`（仅编译；base URL 绑定） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十三轮） | `BUILD SUCCEEDED`（仅编译；项目绑定） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十四轮） | `BUILD SUCCEEDED`（仅编译；失败项保留/发件箱） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十五轮） | `BUILD SUCCEEDED`（仅编译；附件上传管道） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十六轮） | `BUILD SUCCEEDED`（仅编译；相册选择 UI） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十七轮） | `BUILD SUCCEEDED`（仅编译；相机入口 + 两份 Info.plist 的 `NSCameraUsageDescription` 均用 `plutil` 核对；模拟器 UI 用例断言相机入口不存在） |
| Mac：`xcodebuild ... -configuration Release ... build`（第二十一轮） | `BUILD SUCCEEDED`（仅编译；`import Network`、`NWPathMonitor` 和 `ConnectivityMonitor` 进 Release 包，未在真机验证路径回调） |
| Mac：`xcodebuild ... -configuration Release ... build`（第十八/十九轮） | `BUILD SUCCEEDED`（仅编译；照片发件箱、草稿、重启和上传途中强杀；Release 不含测试用上传失败/延迟头） |

未执行（P0/M0 阶段）：真机、`reno serve` 完整 worker 启动、生产服务改动、`auth_token` 变更、任何代理或分支操作。Playwright e2e 已在第二十二/二十三轮用隔离 QA 根跑过 field-checks 7 条和 pwa-shell 1 条（PWA 用例重复 3 次），见上表；未在真机浏览器或 HTTPS 下跑。PR workflow 未在 GitHub 上实跑；只做了 YAML 解析和本地等价 pytest 命令。`glm-4.6` 探针未调用 API 验证。M0 只加了测试与 `contracts/`；第二十三轮前端改动含 `public/sw.js` 与 `vite.config.ts` 的 PWA 缓存修复，已跑生产构建和 PWA 相关 Vitest，未重跑 49 文件全量 Vitest。第六轮的 iOS 模拟器、临时只读 API、SSH 隧道，第九轮的隔离 QA 写实例，第十一至十五轮的文本发件箱/附件管道单测，以及第二十至二十一轮的 iOS 隔离 QA 都是独立验证，见 `docs/native-ios-status-2026-12-02.md`。

## 待用户回答 / 下一轮

1. §10 的 F1–F3 已答（iPhone 18 Pro Max / iOS 27.2、有 Mac、家用 LAN、暂不付费开发者账号）；iOS 已先做只读第一切片，Android 未开始。
2. §10 第 8 问第 ③ 步（HTTPS/`tailscale serve`）仍需你单独同意，本轮未触碰。
3. 4 MiB Range 上限是否放开：需你用 API 34 模拟器 + >8 MiB 真实文件实测拖动行为后再定。
4. 下一轮：真机验证相机权限/拍摄和未提交草稿的强杀恢复；照片发件箱后台刷新已接（前台联网恢复 + BGTaskScheduler，真机唤醒未验证）；再补生产/真机上传和带照片提交的端到端验证；H5 照片发件箱已有 Chromium reload e2e，PWA 离线外壳已有 Chromium localhost e2e，真机强杀和真机 HTTPS/standalone 仍待；iOS 生产实例的非空清单/详情与生产写入、真机项仍待；之后再定 Android。隔离 QA 真实服务写入、重放、409、回执和附件上传/关联已过，照片发件箱成功路径和上传途中强杀也已在 QA 真实服务验证；文本/照片发件箱和草稿已做，照片/草稿模拟器强杀重启已验；生产写入仍未跑；401/403 与模拟器真实 Keychain 清理已通过，真机 Keychain 仍待；P0-8 代码完成，9 步计时等真机；P0-1/3/6 的真机项仍待。

## 附录：真 iPhone H5 冒烟 12 项（照证据册 C.5）

设备/系统/浏览器：__________　服务地址：__________　日期：__________

1. [ ] 中文输入法回车：`/ask` 候选上屏时回车不发送
2. [ ] 连接与令牌：LAN / Tailscale HTTPS 各一遍；令牌输入、401 重入
3. [ ] 草稿：现场输入后强杀再恢复；`tx.durability === "strict"`
4. [ ] 相机：`capture="environment"` 拍照后是否为 JPEG；HEIC 是否 415
5. [ ] 剪贴板：LAN HTTP 下粘贴按钮不出现；HTTPS 下出现
6. [ ] 下载：5 处 Blob 下载的落点与文件名
7. [ ] 打印：`window.print()`，Safari 与主屏幕两种形态
8. [ ] 视频：中后段 seek、连续 seek；抽样视频编码
9. [ ] 视口与键盘：`100svh`/`dvh`、安全区
10. [ ] 切后台再回来：问答中断与轮询恢复
11. [ ] 主屏幕：standalone；7 天后数据是否仍在
12. [ ] 快捷指令：分享面板版能否从 B 站/抖音拿到 URL
