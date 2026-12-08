# Remote Mac service（macOS 端）

这个服务把 Remote Mac 的长期 secret 从 DSH 页面搬到 Mac，并把 TOTP/Passkey 校验放到服务端。DSH 页面只拿到短期 session，不拿 access key。

## 能解决与不能解决

能解决：

- 拷走 Windows 浏览器 profile / IndexedDB：里面只有短期 session token，没有 TOTP secret 或 access key。
- 拷走 Mac 的 SQLite 文件：secret 是 AES-GCM 密文，主密钥在登录 Keychain。
- 同源脚本直接解本地保险箱：DSH 页面只调用服务，服务不返回 access key。
- 改插件绕过页面：插件只能调服务 API；是否放行由服务端 TOTP/Passkey 和 session 决定。
- 已标记的家庭 Wi-Fi 内免输入解锁：设备密钥在 Windows 端由 DPAPI 保护，服务端只做 HMAC 校验；换网络仍回退 TOTP/Passkey。

不能解决：

- 完全控制 Mac 用户账户：可以读 Keychain、服务进程内存和本机文件；这是本地服务的边界。
- 完全控制 Windows 用户账户：可以偷短期 token 或操作页面；服务端只能靠短 TTL、锁定和重新验证降低影响。
- 把 access key 显示在页面/剪贴板而页面脚本又可读：任何回到页面的 secret 都不能对同源脚本保密；本服务不提供查看/复制密钥。

## 依赖与平台

- macOS（已在 macOS 27.2.1 / arm64 上检查）
- 系统 Python 3.9+；`install.sh` 会建独立 venv，安装 `cryptography` 和 `webauthn`
- `security`（Keychain CLI）和 `launchctl`
- 不需要局域网开放：服务只监听 `127.0.0.1:8766`

## 安装

```sh
cd native/macos-service
sh install.sh
```

如果不想以后在 Mac 上敲 `launchctl`/`set-token` 命令，可以额外安装菜单栏 app（`native/macos-menubar`）：它显示服务状态、打开配对页、更换上游 Access Token、重启服务和打开日志。它不替代本服务，首次安装/初始化仍按本节执行一次。

首次初始化（会交互式读取 access token，不把 token 写进 shell history）：

```sh
"$HOME/Library/Application Support/RemoteMac/service/venv/bin/python" \
  "$HOME/Library/Application Support/RemoteMac/service/remote_mac_service.py" \
  init --upstream http://127.0.0.1:8765
```

这里的 **access token 是 Mac 服务访问上游 reno 的凭据**（默认请求头 `X-Reno-Token`），不是 Google Authenticator 验证码，也不是 DSH 的登录 session。当前 reno 的 `/api/capabilities` 不校验 token 时直接按 Enter 留空即可；如果以后 reno 开启 token 校验，再通过 `set-token` 或菜单栏 app 填入。

**在 Mac 的 Terminal.app 里运行这一步，不要用 SSH。** SSH 会话里的登录 Keychain 是锁定的，`security` 会报
`User interaction is not allowed`；`launchd` GUI 会话和本地 Terminal 才能写 Keychain。

终端会打印：

```text
http://localhost:8766/pair/<pairing-code>
```

在 Windows 上建立 SSH 本机转发后，用浏览器打开这个地址：

```sh
ssh -L 8766:127.0.0.1:8766 <mac-user>@<mac-host>
```

配对页会显示 Google Authenticator 二维码，并提供 Passkey 注册按钮。扫码/注册 Passkey 后，输入 6 位验证码完成绑定。配对码只使用一次。

## 运行状态

```sh
curl -s http://127.0.0.1:8766/health
launchctl print "gui/$(id -u)/com.remote-mac.service" | head -40
tail -f "$HOME/Library/Logs/RemoteMac/service.error.log"
```

`health` 只返回 `paired`、`passkeys`、`features`、设备数量和基线是否存在等状态，不返回 secret。DSH 侧栏底部每 2.5 秒读取 `/api/system`；该端点需要 session，未解锁时显示 `—`。

## 内存告警

`install.sh` 额外装一个 `com.remote-mac.memwatch` LaunchAgent，每 300 秒跑一次 `memwatch.sh`。它读 `memory_pressure` 的可用内存比例，同时数 `ZCode` 和 `node` 进程，任一超阈值就发一条飞书消息，消息里带当前内存占用最高的 5 个进程（RSS、占物理内存的百分比、进程名），省去再上 Mac 查一遍：

| 变量 | 默认 | 含义 |
|---|---|---|
| `MEMWATCH_FREE_MIN` | 12 | 可用内存低于该百分比告警 |
| `MEMWATCH_ZC_MAX` | 120 | ZCode 进程数达到该值告警 |
| `MEMWATCH_NODE_MAX` | 150 | node 进程数达到该值告警 |
| `MEMWATCH_COOLDOWN` | 3600 | 两次告警的最小间隔（秒） |

消息走云端中转：飞书机器人只放行云服务器出口 IP，Mac 直连会被拒，所以脚本用 `~/.ssh/reno_cloud_relay` 连到云服务器，由那边的 `/usr/local/bin/feishu-notify.py --stdin` 代发。中转地址不进仓库，写在 `~/Library/Application Support/RemoteMac/cloud-relay.conf`：

```
CLOUD_HOST=<服务器地址>
CLOUD_PORT=<ssh 端口>
```

`install.sh` 首次运行会创建这个文件但留空；没填 `CLOUD_HOST` 时脚本只往日志写一行 `skip` 就退出，不会发消息。日志在 `~/Library/Logs/RemoteMac/memwatch.log`，`rc=0` 表示云端返回成功。

## API

DSH 插件使用以下接口。所有 DSH 请求都要求 `Origin` 在允许列表（`dsh-app://app`、本机 web origin、服务自身 origin）；令牌使用 `Authorization: Bearer`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 公开状态；含 `features`、`devices`、`lanBaseline` |
| POST | `/api/unlock` | `{code, remember}` → 短期 token |
| GET | `/api/session` | 校验 token，返回过期时间/验证方式 |
| GET | `/api/system` | 校验 token，返回 CPU/内存/磁盘占用率和全局上下行网速（字节/秒） |
| POST | `/api/lock` | 立即撤销 token |
| POST | `/api/probe` | 仅允许请求上游 `/api/capabilities`，服务端附加 access token |
| POST | `/api/system/restart-zcode` | 校验 token，退出并重新打开 `/Applications/ZCode.app`；返回 `before`（重启前进程数）和 `forced`（是否动用了 SIGKILL） |
| POST | `/api/passkey/start` | 创建 Passkey 验证流程，返回 flow + 一次性 client secret + localhost 验证 URL |
| GET | `/api/passkey/status` | DSH 用 flow + client secret 轮询；成功后拿一次 token |
| POST | `/api/passkey/options` | localhost 验证页取 challenge |
| POST | `/api/passkey/verify` | localhost 验证页提交 assertion |
| GET | `/api/lan/baseline` | 读取家庭网络基线；无会话，供连接桥判断当前网络 |
| POST | `/api/lan/baseline` | 写入/更新家庭网络基线；**仅人工会话**（TOTP/Passkey） |
| GET | `/api/device/list` | 列出未撤销设备；需要任意有效会话 |
| POST | `/api/device/register` | 登记/重登记本机设备密钥密文；**仅人工会话** |
| POST | `/api/device/revoke` | 撤销设备；**仅人工会话** |
| POST | `/api/device/challenge` | 返回一次性 nonce（60 秒、单次使用） |
| POST | `/api/device/unlock` | 校验设备 HMAC 并签发 `authMethod=device` 的短期会话 |

`/api/device/register` 的 `secret` 是连接桥生成的 32 字节随机值，经 URL-safe Base64 传输；服务端只保存 AES-GCM 密文。`/api/device/unlock` 的 `mac` 是 `HMAC-SHA256(secret, "remote-mac-device-v1\n" + deviceId + "\n" + nonce)`。设备会话不能登记/撤销设备或修改基线，管理操作必须重新用 TOTP/Passkey 解锁。

**没有返回 access key 的接口。** 这是有意的。

## 家庭局域网免密的数据

- `devices`：设备 ID、设备密钥密文、标签、登记/最后使用时间、撤销时间；最多 5 台。
- `device_nonces`：只存 nonce 的 SHA-256，60 秒过期，单次使用。
- `meta['lan_baseline']`：家庭网络基线（SSID、网关 MAC、网段、最多 8 个已知 BSSID），AES-GCM 加密；只有人工会话能写入，不会自动更新。
- 设备密钥本身只在 Windows 端，由 DPAPI 保护；Mac 端无法还原明文以外的用途。

## 数据与密钥

- `~/Library/Application Support/RemoteMac/service.sqlite3`：AES-GCM 密文、passkey 公钥、session 哈希、设备密钥密文、nonce 哈希、限速记录。
- 主密钥：Keychain generic password，service `remote-mac-service`，account `master-key`；不在 SQLite。
- TOTP secret / access token：只以密文存 SQLite；解密只在服务进程内。
- Passkey 公钥不是秘密；私钥留在系统 Passkey 验证器。
- 同一 Mac 用户能读 Keychain；OS 账户被完全控制时，这个边界失效。

## Passkey 为什么在 localhost 页面

DSH 桌面页面的 origin 是 `dsh-app://app`，WebAuthn 的 RP ID 不是 `https://`/`localhost`，`app` 又是公共后缀，直接在该页面调用 `navigator.credentials.create()` 通常会被拒绝。因此 Passkey 在服务自己的 `http://localhost:8766` 页面完成，DSH 只负责发起、轮询和接收短期 session。

Passkey 页面使用 RP ID `localhost`，要求 `http://localhost:8766`。不要用 `127.0.0.1:8766` 注册 Passkey，否则 origin/RP ID 不匹配。

## 安全边界

- 服务只应监听 `127.0.0.1`；SSH 转发也只绑定 Windows 回环。不要暴露 8766 到局域网或公网。
- TOTP 有 ±1 步漂移、服务端重放拦截和失败限速；Passkey 要求 user verification。
- 设备解锁用一次性 nonce 的 HMAC-SHA256；replay、过期、错误 MAC 都拒绝，失败按设备 ID 限速。设备密钥只在 Windows 端的 DPAPI 里，服务端只存密文。撤销设备会删除其 nonce 和所有 `auth_method=device` 会话。
- 家庭网络基线只由人工会话写入，自动解锁不会更新它；网络不匹配或设备校验失败时回退到 TOTP/Passkey，不会自动走云端中继。
- 配对码一次性、短期；服务不会把 pairing code 发给 DSH。
- 所有响应 `Cache-Control: no-store`；页面有 CSP；没有第三方脚本或二维码服务。
- 服务端不对上游返回内容做脱敏；上游 API 的权限就是 access token 的权限，部署前确认 allow-list 路径足够。

## 卸载

```sh
launchctl bootout "gui/$(id -u)/com.remote-mac.service" || true
rm -f "$HOME/Library/LaunchAgents/com.remote-mac.service.plist"
rm -rf "$HOME/Library/Application Support/RemoteMac"
```

Keychain item 需要单独删除：

```sh
security delete-generic-password -a master-key -s remote-mac-service
```
