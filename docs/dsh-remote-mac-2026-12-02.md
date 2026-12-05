# 远程Mac DSH 插件：服务端验证版交付与安全演练

日期：2026-12-02
插件目录：`plugins/dsh-remote-mac/`
Mac 服务：`native/macos-service/`
安装 profile：`<DSH_PROFILE>`（本机为 desktop）
当前状态：插件已安装并启用（v0.3.1）；Mac 服务已安装到 `~/Library/Application Support/RemoteMac/service`，`launchd` 运行中，已完成配对（2 个 Passkey，TOTP 可用）。Windows 本机连接桥已安装，通过启动文件夹在登录时自动拉起 reno 和双向 SSH 隧道。Mac 菜单栏 app `RemoteMac.app` 已安装（0.1.0），登录 LaunchAgent 已注册，显示服务状态并提供配对页、换 Token、重启服务和日志入口。测试用的本地服务数据已清理，测试口令没有写进仓库。

## 1. 结论

- 侧边栏入口「我的Mac」、全局灰/绿状态点、详情页、服务地址设置、服务端 TOTP 解锁、Passkey、24 小时 session 和上游代理都已实现。
- **登录 Windows 后自动连接**：本机连接桥拉起 reno 和 SSH 隧道；离线页的「一键连接」调用桥的 `/ensure`，不需要再开终端。
- **访问密钥不再进入浏览器。** 它只以 AES-GCM 密文存在 Mac 服务的 SQLite，主密钥在 macOS 登录 Keychain。DSH 页面只保存短期 session token。
- TOTP 和 Passkey 都由 Mac 服务校验。Passkey 页面是独立的 `http://localhost:8766` 源，因为 `dsh-app://app` 不是适合 WebAuthn 的 origin。
- 已做渗透/逆向视角的检查：CORS 允许列表、TOTP 重放、限速、配对码一次性、session 撤销、CSP、静态路径、上游 SSRF/令牌边界。未发现可直接跨站调用服务 API 的路径；仍存在明确的本地边界（第 6 节）。
- 没有把「页面里输入验证码」包装成密码学门禁。真正的门禁在 Mac 服务进程；能完全控制 Mac 用户或 Windows 用户的人仍可绕过。

## 2. 交付内容

| 文件 | 作用 |
|---|---|
| `plugins/dsh-remote-mac/package.json` | DSH bundle 清单 |
| `plugins/dsh-remote-mac/cordis.patch.yml` | bundle 装配 |
| `plugins/dsh-remote-mac/index.js` | Host 空壳，只负责 `apply(ctx, config)` |
| `plugins/dsh-remote-mac/client.js` | 侧边栏、状态点、服务请求、TOTP/Passkey 发起与轮询、设置/操作区 |
| `plugins/dsh-remote-mac/locale/{zh,en}.json` | 插件标题和描述 |
| `plugins/dsh-remote-mac/icon.svg` | 侧边栏图标 |
| `plugins/dsh-remote-mac/README.md` | 安装、首次使用、边界 |
| `native/macos-service/remote_mac_service.py` | 回环 HTTP 服务、SQLite、AES-GCM、TOTP、Passkey、session、代理 |
| `native/macos-service/static/` | 配对页、Passkey 页、vendored QR、WebAuthn 辅助 |
| `native/macos-service/install.sh` | venv、依赖、LaunchAgent 安装 |
| `native/macos-service/requirements.txt` | `cryptography==43.0.3`、`webauthn==2.5.0` |
| `native/macos-service/README.md` | 部署、API、数据与密钥、卸载 |
| `native/macos-menubar/RemoteMacMenu.swift` | Mac 菜单栏 app：状态、配对页、换 Token、重启服务、日志 |
| `native/macos-menubar/{build.sh,install.sh,uninstall.sh}` | 构建、安装登录项、卸载 |
| `native/macos-menubar/README.md` | 菜单栏 app 的边界与使用 |
| `native/windows-bridge/remote_mac_bridge.py` | Windows 本机连接桥：`127.0.0.1:8767`，启动/保持 reno 与双向 SSH 隧道 |
| `native/windows-bridge/install.ps1` | 复制桥、写本机配置、注册登录启动（计划任务失败时退回启动文件夹） |
| `native/windows-bridge/README.md` | 桥的安装、协议、卸载 |

## 3. 为什么改成 Mac 服务

旧版本把 TOTP secret 和 access key 放在浏览器 IndexedDB，用不可导出的设备密钥加密。问题是：页面同源脚本可以调用解密逻辑；能在这个页面执行代码的人可以绕过 UI 校验。页面拿到的 access key 也无法对同源脚本保密。

新版本的边界：

```text
Windows DSH 页面  --短 session-->  Mac 服务  --access key-->  上游 reno API
        |                              |
        |                              +-- Keychain 主密钥 / SQLite 密文
        +-- 不存 access key、不存 TOTP secret

Windows 本机连接桥 127.0.0.1:8767
        +-- reno 127.0.0.1:8765
        +-- ssh -L 8766:127.0.0.1:8766 -R 8765:127.0.0.1:8765
```

具体做法：

- Mac 服务只监听 `127.0.0.1:8766`；Windows 侧通过 `ssh -L 8766:127.0.0.1:8766` 访问。
- Mac 服务的上游固定为 Mac 自己的 `127.0.0.1:8765`，因此隧道必须同时带 `-R 8765:127.0.0.1:8765`，把 Windows 的 reno 反向映射到 Mac 回环。只做 `-L` 时能连上 Mac 服务，但 `/api/probe` 会 `Connection refused`。
- 本机连接桥是 DSH Client 插件的补充：Client 运行在页面里，不能启动 `ssh.exe`；桥只监听回环，接受 DSH origin + `X-Remote-Mac-Bridge: 1` 的 `/status`、`/ensure` 和 `/disconnect`，不接收命令、主机或路径参数。
- 桥不是 DSH 的子进程：它由登录启动项拉起，DSH 关闭只停掉 UI 和 2 秒轮询，reno 与 SSH 隧道继续运行；重新打开 DSH 后恢复显示。DSH 的 `/ensure` 只能在桥已经运行时补拉 reno/SSH，不能把桥进程本身拉起来。
- 服务首次 `init` 生成 32 字节主密钥，写入登录 Keychain（`remote-mac-service` / `master-key`）；SQLite 只存密文。
- TOTP secret 和 access key 用 AES-GCM 加密，AAD 固定 `remote-mac-service`。
- TOTP 的校验、时间步重放拦截、失败限速都在服务端；浏览器只发 6 位码。
- Passkey 在 `http://localhost:8766` 注册和验证；DSH 发起 flow，轮询一次性结果，不接触私钥。
- 服务只代理 `/api/capabilities`，由服务端附加 access key；页面看不到密钥。

### 3.1 Mac 侧是否需要单独的 DSH 插件

不需要，至少不作为必需组件。DSH 插件是 UI/客户端；Mac 服务必须在 DSH 关闭时仍运行，所以常驻部分只能是 `launchd` 服务。当前分工是：

- Windows DSH 插件：状态、TOTP/Passkey 解锁、发起代理请求；
- Mac 服务：持有 secret、校验、代理、配对页；
- Windows 本机连接桥：启动 reno 和双向隧道。

如果只是给 Windows 提供配套，Mac 侧已经完整。再写一个 Mac DSH 插件会多一个 UI 运行时和一份本地 API 调用路径，但不解决 NAT、隧道、配对或审批问题。

只有在这些具体需求下才值得加 Mac 侧组件：

| 需求 | 更合适的形态 |
|---|---|
| Mac 本机查看服务状态、配对数、上游健康 | 已提供 `native/macos-menubar` 菜单栏 app |
| 在 Mac 上不打开 Terminal 就能换 token / 重启服务 / 看日志 | 已提供菜单栏 app；首次 `init` 仍需 Aqua 会话 |
| 每次 Windows 连接前在 Mac 上点确认 | 菜单栏 app + 服务端 approval，不是 DSH 插件 |
| Mac 上也在 DSH 里看这块面板 | 直接安装同一个 Web 插件，不写 Mac 专用插件 |
| Mac DSH 反向控制 Windows DSH | 需要 Windows 侧服务 + 协议，和「Mac 写个插件」不是同一件事 |


## 4. 接口与安全控制
### 4.1 公开接口

| 方法 | 路径 | 控制 |
|---|---|---|
| GET | `/health` | 公开状态，只返回 `paired/passkeys/totp/origin` |
| POST | `/api/unlock` | `{code, remember}`；TOTP ±1 步、重放拒绝、按 IP 限速 |
| GET | `/api/session` | Bearer session 校验；返回过期时间/验证方式 |
| POST | `/api/lock` | 撤销当前 session |
| POST | `/api/probe` | 需要 session；只请求上游 `/api/capabilities` |
| POST | `/api/passkey/start` | 创建 flow，返回 `flowId`、一次性 client secret、`authUrl` |
| GET | `/api/passkey/status` | flow + client secret 轮询；成功后返回一次 token |
| POST | `/api/passkey/options` | localhost 验证页取 challenge |
| POST | `/api/passkey/verify` | localhost 验证页提交 assertion |

配对接口只在 pairing code 有效时存在，且 pairing code 在激活后立即删除。服务没有返回 access key 或 TOTP secret 的 API。

### 4.2 CORS

允许的来源：

- `dsh-app://app`
- `http://127.0.0.1:61168`、`http://localhost:61168`
- 服务自身 origin `http://localhost:8766`

服务页面的同源请求也带 `Origin: http://localhost:8766`，所以加入自身 origin；其他 localhost 端口、局域网地址和公网来源一律 403。预检只允许 `Authorization, Content-Type`，方法只允许 `GET, POST, OPTIONS`。

### 4.3 会话

- 默认 15 分钟；勾选 24 小时后 24 小时。
- token 只存 SHA-256 哈希；撤销/过期后无法重放。
- 会话 token 可能在解锁后被同源脚本偷走；这是页面脚本边界的剩余风险，服务端用短 TTL 和 `/api/lock` 限制影响。

### 4.4 TOTP 与 Passkey

- TOTP：RFC 6238，SHA-1，6 位，30 秒；服务端记录 `last_totp_step`，同一/更早时间步拒绝。
- 失败限速：同一 IP 300 秒内 5 次失败后 429。
- Passkey：RP ID `localhost`，origin `http://localhost:8766`，`require_user_verification=True`；challenge 存在 flow 表，TTL 180 秒；flow 完成后一次性消费。
- 注册的 credential 公钥存 SQLite；私钥留在系统 Passkey 验证器（Windows Hello / Touch ID）。

### 4.5 页面与静态资源

- 页面 CSP：`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'`。
- `X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、`Cache-Control: no-store`。
- 二维码由 vendored `qrcode-generator 2.0.4` 在本地渲染，不请求第三方服务，不落盘。
- 静态文件路径有白名单；没有目录遍历。

### 4.6 Windows 本机连接桥

- 只监听 `127.0.0.1:8767`；只接受 DSH 页面 origin 和 `X-Remote-Mac-Bridge: 1`。
- 无 Origin、缺标记、恶意 Origin 都返回 403；预检只允许 `GET, POST, OPTIONS` 和 `X-Remote-Mac-Bridge, Content-Type`。
- `/ensure` 和 `/disconnect` 不读取请求体，不接收命令、主机、路径或端口；所有可执行配置只来自 `%LOCALAPPDATA%\RemoteMac\bridge.json`（仓库外）。`/disconnect` 只停止 bridge 自己持有的 SSH 隧道并暂停维护循环，外部已有隧道不会被误杀。
- 子进程用参数数组启动，不经过 shell；`target` 做 `user@host` 正则校验，私钥/Python/reno 目录/ssh 路径必须是已存在的文件或目录。
- SSH 使用 `BatchMode=yes`、`ExitOnForwardFailure=yes`，不关闭 host key 校验；反向转发只绑定 Mac 回环。

## 5. 实际验证

### 5.1 本地 Windows 测试服务

在临时测试 home 用一次性主密钥启动服务，实际执行：

- `/health` 200；配对页二维码渲染；`/api/pair/<code>/info` 返回 `otpauth`。
- 用同一 TOTP 解锁 → 401「验证码已被使用」；下一个时间步解锁 → 200 + token。
- `/api/probe` 无上游时 502；启动 stub 上游后返回 200，上游收到 `X-Reno-Token`。
- OPTIONS 预检返回 204 + `Access-Control-Allow-Origin: dsh-app://app`；`/health` 带 CORS 头。
- **Passkey 端到端**：Playwright + Chromium virtual authenticator 在 `http://localhost:8766/pair/<code>` 注册 Passkey，TOTP 激活，`/api/passkey/start` → localhost 验证页 assertion → `status=complete` + token；`/api/session` 返回 `passkey`。测试脚本和临时 home 已清理。

### 5.2 DSH 界面

- 服务模式 UI 的离线、未绑定、锁定、已解锁四种状态实际渲染。
- 锁定态显示 Passkey 按钮（已注册时）和 TOTP 表单；TOTP 解锁后显示 session 剩余时间、验证方式、Passkey 数量、上游检查和锁定。
- 通过服务代理请求 stub 上游，UI 显示 `HTTP 200 · 2 ms`，页面只显示返回体，没有 access key。
- 侧边栏状态点在服务可达且绑定时为绿，离线时为灰。
- 状态点实时性：状态样式原先由「我的Mac」页面组件注入，切到其他对话后 `<style>` 随页面卸载，点失去尺寸/颜色；绿色 `--rm-green` 又只在 `.rm-page` 作用域内定义。已改为插件加载时向 `document.head` 注入样式，并让绿色点直接使用 `--dsw-alias-state-success-primary`。实测离开页面后点仍可见，停隧道约 3–5 秒变灰，`/ensure` 恢复后约 3–5 秒变绿。
- 轮询从 15 秒改为 2 秒，健康检查超时 2.5 秒，窗口获得焦点/从后台切回立即检查；本地 `load()` 的健康结果也会同步到全局状态，避免等下一轮轮询。
- 真实环境：Passkey 解锁显示 24 小时会话，上游检查返回真实 reno `/api/capabilities`（HTTP 200）。

### 5.3 Mac 真机

- `install.sh` 在 macOS 27.2.1 arm64 / Python 3.9.6 上安装 `cryptography 43.0.3`、`webauthn 2.5.0` 成功。
- 通过 GUI 登录会话的 LaunchAgent 执行 `init`，Keychain 写入成功；SSH 会话里 `security` 会报 `User interaction is not allowed`，所以 **`init` / `set-token` 要在 Mac 的 Terminal.app 或 GUI LaunchAgent 里跑，不要直接走 SSH**。
- `launchd` 服务 `com.remote-mac.service` 运行，`/health` 返回 `{"ok":true,"paired":true,"passkeys":2,"totp":true}`；SQLite 在 `~/Library/Application Support/RemoteMac/service.sqlite3`（`0600`）。
- 用真实服务通过 SSH 隧道执行 TOTP 解锁返回 200，证明 Keychain 主密钥读取和 AES-GCM 解密链路可用；Passkey 由用户在配对页实际注册，DSH 以 Passkey 解锁成功。
- 上游检查最初报 `[Errno 61] Connection refused`，原因是只做了 `-L 8766`，Mac 侧 8765 没有监听；补上 `-R 8765:127.0.0.1:8765` 后返回 200。

### 5.4 Windows 连接桥

- 无 Origin、缺少 `X-Remote-Mac-Bridge`、恶意 Origin 请求 `/status` 或 `/ensure` 均返回 403；受信 `/ensure` 返回 200，`/status` 返回 `reno=true, tunnel=true`。
- 停掉桥、reno 和 ssh 后，`8765/8766/8767` 全部释放；通过启动文件夹快捷方式重新启动后三个端口恢复，说明登录自启动命令可用。
- DSH 离线页实际显示「一键连接」；点击后桥拉起隧道，页面恢复 Passkey 24 小时会话并变绿。
- 当前环境注册计划任务被拒绝（`拒绝访问`），安装脚本按设计退回启动文件夹快捷方式；真实重启后的登录触发未在本轮实际重启验证。

### 5.5 Mac 菜单栏 app

- 在 Mac 上 `swiftc` 构建通过，`--selftest` 返回 `HTTP 200 {"ok": true, "paired": true, "passkeys": 2, ...}`。
- 安装到 `~/Applications/RemoteMac.app`，LaunchAgent `com.remote-mac.menubar` 为 `state = running`，进程存活。
- `~/Library/Logs/RemoteMac/menubar.log` 记录 `started` 和 `status 已连接: Mac 服务可达 · 2 个 Passkey`，说明 2 秒健康轮询在真实 GUI 会话里工作。
- 菜单栏图标的视觉外观和菜单项点击没有做 Accessibility 自动验证：`osascript`/System Events 查询被系统权限拦住，未继续绕过。需要用户在 Mac 菜单栏实际看一眼。
- 菜单栏 app 的「打开配对页面」在已配对状态下曾错误地保持可点，点击后会报「没有找到配对地址」，因为服务在完成绑定时已删除 `pairing-url.txt`（见 `remote_mac_service.py` 的 `meta_delete("pairing_hash")` 和 `unlink`）。现已改为：未配对才可点，已配对显示「已配对（没有待用配对地址）」并禁用。
- 换 Token、重启服务、打开配对页只做了代码路径检查，没有在真实菜单里点击；`set-token` 会改变真实 token，不在验收里操作。

## 6. 威胁模型

| 攻击者能力 | 结果 |
|---|---|
| 只拿到 Windows 浏览器 profile/IndexedDB | 只看到短期 session token；没有 access key / TOTP secret |
| 只拿到 Mac 的 SQLite 文件 | 只看到 AES-GCM 密文、盐/随机数、passkey 公钥；没有主密钥 |
| 只拿到 Mac 的 SQLite + 普通文件读权限 | 仍读不到 Keychain；除非同时拿到 Keychain 访问权 |
| 能读 Mac 服务进程内存 | 可以在解锁窗口内拿到明文 access key；本地进程边界 |
| 完全控制 Mac 用户账户 | 可读 Keychain、进程内存、改服务代码；边界失效 |
| 完全控制 Windows 用户账户 | 可偷短期 token、操作页面；服务端只能靠 TTL/锁定/重新验证限制 |
| 恶意网站跨站调用服务 | 被 CORS/Origin 拒绝；同源 localhost 页面才能读响应 |
| 恶意网站跨站调用本机连接桥 | 被 Origin + `X-Remote-Mac-Bridge` 拒绝；桥不接受命令参数 |
| 本机普通用户进程直接调用桥 | 能触发固定配置的 reno/SSH 启动，不能借此执行任意命令；本机同用户进程本来就能启动 ssh |
| 能操作 Mac 菜单栏 app | 与当前 Mac 用户同权：能换 token、重启服务、打开配对页/日志；app 不展示 secret，也不是新的远程入口 |
| 攻击者拿到 pairing URL | 只能在没有完成绑定前使用；绑定后 pairing code 删除；仍需 TOTP/Passkey |
| 攻击者重放旧 TOTP | 服务端 `last_totp_step` 拒绝 |
| 攻击者暴力猜 TOTP | 每 IP 5 次/300 秒；6 位码空间仍有限，本地服务暴露面受回环限制 |
| 攻击者拿到 session token 后重放 | 可以在 TTL 内使用；短 TTL、`/api/lock`、重新验证降低影响 |

**结论**：这次改动解决了「浏览器本地保险箱可被同源脚本绕过」和「数据库文件明文存 secret」两类问题，并把 TOTP/Passkey 校验移到服务端。它没有把 Mac 变成远程鉴权服务器；完全控制 Mac 账户仍然是终点。

## 7. 部署与回滚

安装：

```sh
cd native/macos-service
sh install.sh
# 在 Mac 的 Terminal.app 中：
"$HOME/Library/Application Support/RemoteMac/service/venv/bin/python" \
  "$HOME/Library/Application Support/RemoteMac/service/remote_mac_service.py" \
  init --upstream http://127.0.0.1:8765
```

配对：

```sh
cat "$HOME/Library/Application Support/RemoteMac/pairing-url.txt"
# 在 Windows：
ssh -L 8766:127.0.0.1:8766 -R 8765:127.0.0.1:8765 <mac-user>@<mac-host>
# 浏览器打开 pairing-url.txt 里的 localhost 链接
```

Windows 自动连接（只做一次）：

```powershell
pwsh -NoProfile -File native/windows-bridge/install.ps1 `
  -Target '<mac-user>@<mac-host>' `
  -IdentityFile "$env:USERPROFILE\.ssh\id_ed25519"
```

如果计划任务被拒绝，脚本会改用启动文件夹快捷方式；两者都在当前机器上实测过启动和重启动。桥的配置在 `%LOCALAPPDATA%\RemoteMac\bridge.json`，日志在 `%LOCALAPPDATA%\RemoteMac\logs\bridge.log`。

Mac 菜单栏 app（不再需要日常 Terminal）：

```sh
cd native/macos-menubar
sh build.sh
sh install.sh
```

安装后菜单栏出现 `● Mac`；换 token、重启服务、打开配对页/日志都在菜单里。

如果需要更新上游 access token，也可以继续用命令行：

```sh
"$HOME/Library/Application Support/RemoteMac/service/venv/bin/python" \
  "$HOME/Library/Application Support/RemoteMac/service/remote_mac_service.py" set-token
```

回滚到旧浏览器 vault 版本需要保留旧 `client.js` 的备份；本仓库不保留该备份，避免旧实现继续被误装。

## 8. 已知限制与后续

- 真实 Windows Hello/Touch ID 硬件没有在本机点选验证；Passkey 用 Chromium virtual authenticator 验证，协议路径相同。
- 24 小时 session 的真实到期没有等待 24 小时；用短 TTL 覆盖逻辑，未做时钟回拨测试。
- 首次 `init` 依赖 GUI Keychain 会话；SSH 下会失败，文档已说明。菜单栏 app 已覆盖日常换 token/重启/日志，但**首次安装/初始化仍是一次性 Terminal 步骤**；要完全零终端，需要再做安装向导或显式 key file 模式（后者更弱）。
- 菜单栏 app 未做 Accessibility 自动点击验证，也没有真实点选换 Token/重启/配对页；只验证了构建、安装、LaunchAgent 运行、2 秒健康轮询和状态日志。首次菜单栏图标的视觉需要用户在 Mac 上确认。
- 当前配对页允许不注册 Passkey 直接激活；如果用户跳过，当前版本没有补注册入口，只能重新配对。已配对后服务会删除配对地址，也没有「新增另一台设备的 Passkey」入口；要换设备或补 Passkey，需要走受控的重置流程，或者后续加一个需要现有 TOTP/Passkey 重新认证的管理页。
- 状态点是 2 秒轮询，不是服务端推送；服务瞬间抖动可能被采样漏掉，最终状态以 `/health` 为准。
- 当前环境注册计划任务被拒绝，实际使用启动文件夹快捷方式；没有在本轮做一次真实 Windows 重启来验证登录触发，只验证了快捷方式命令能重新拉起桥和子进程。
- 连接桥是独立进程，不随 DSH bundle 的 `files` 打包；移动仓库或 `.venv` 后需要重跑 `native/windows-bridge/install.ps1`。桥进程崩溃后，插件按钮只能调用已在运行的桥，不能重新拉起桥本身；启动项负责下一次登录恢复。
- 上游只允许 `/api/capabilities`；真实 reno 的鉴权行为未在本轮用真实 token 验证（当前 reno 的 `/api/capabilities` 无需 token 即返回 200）。
- 未改 `data/`、`media/`，未创建 git 分支，未提交任何 secret。
