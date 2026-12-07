# 远程Mac

在 DSH 左侧边栏增加「我的Mac」入口，用一个全局状态点显示 Mac 服务是否可达：灰色为未连接/未验证，绿色为已连接。点开后是服务地址、Mac 端 TOTP/Passkey 验证、连接检查和操作区。

**访问密钥不在这个插件里。** 它只存在于 Mac 服务的加密存储中，页面拿不到；DSH 页面只保存短期 session token。旧版本把 TOTP secret 和访问密钥放在浏览器 IndexedDB，这个版本已经移除那条路径。

## 它能做什么

- **全局状态**：每 2 秒轮询 Mac 服务的 `/health`，窗口重新获得焦点或从后台切回时立即检查。状态样式在插件加载时注入到页面，切到其他对话后侧边栏的点仍然可见；绿色表示服务可达且已绑定。
- **一键连接 / 开机自动连接**：Windows 本机连接桥在登录时启动 reno 和 SSH 隧道；离线页的「一键连接」调用桥的 `/ensure`，不需要再开终端。
- **连接不依赖 DSH 常驻**：桥是独立的 `pythonw` 进程，不是 DSH 的子进程；关闭 DSH 只停止页面和状态轮询，reno 与 SSH 隧道继续运行。重新打开 DSH 后 2 秒内恢复状态显示。
- **服务端验证**：Google Authenticator（TOTP）和 Passkey 都由 Mac 服务校验；DSH 页面只负责发起请求和显示结果。
- **Passkey**：在 Mac 服务的 localhost 配对页注册；DSH 页面发起验证时打开 localhost 验证页，轮询完成后拿短期 session。原因是 `dsh-app://app` 这个 origin 不适合直接做 WebAuthn。
- **24 小时内免验证**：由 Mac 服务签发 24 小时 session；session token 存在浏览器 IndexedDB，但访问密钥和 TOTP secret 不在那里。
- **家庭局域网免密**：在 Mac 上人工标记家庭网络后，连接桥用 Windows DPAPI 保护的本机设备密钥自动换短期会话。只在桥自己持有 SSH 隧道、当前出口是 Wi-Fi 且 SSID/网关 MAC/网段匹配时尝试；其他网络、外部隧道、VPN 出口都会回退到 TOTP/Passkey。设备登记/撤销和基线修改需要 TOTP/Passkey 人工会话。
- **连接检查**：通过 Mac 服务代理请求上游 `/api/capabilities`；服务端附加 access key，页面只看到状态和返回结果。
- **操作区**：复制 SSH 隧道命令、复制服务地址、立即锁定、断开 SSH 隧道。断开只停止 bridge 持有的隧道并暂停自动重连；在线页和离线页都能停止重试，点「一键连接」可恢复。
- **重启 ZCode**：解锁后操作区多一个「重启 ZCode」，点一次变成「确认重启」，再点才执行。Mac 服务先 `pkill -x ZCode`，4 秒内没退就 SIGKILL，然后 `open -a /Applications/ZCode.app`。用来清掉 ZCode 会话堆积的进程。服务 `/health` 的 `features` 里带 `restart-zcode` 时按钮才可点，旧服务显示为禁用并提示版本过旧。
- **服务地址设置**：只接受 `localhost` / `127.0.0.1` / `::1` 的 `http(s)` 地址，拒绝带路径、查询或凭据的 URL。
- **侧栏底部指标**：已解锁时每 2.5 秒读取 Mac 服务的 `/api/system`，在 Settings 上方显示 CPU、内存、磁盘占用率和系统全局上下行网速；锁定、未配对或服务旧版本没有该端点时显示 `—`。

## 依赖

- DSH desktop（客户端插件，`platform: web`）。
- Mac 端服务：`native/macos-service`，监听 `127.0.0.1:8766`。侧栏指标需要该服务的 `/api/system` 端点；家庭局域网免密需要 `/api/lan/baseline` 和 `/api/device/*`。旧安装需要更新 `remote_mac_service.py` 并重启 LaunchAgent。
- Windows 本机连接桥：`native/windows-bridge`，监听 `127.0.0.1:8767`。它负责启动 reno 和双向 SSH 隧道，并提供 `/network`、`/device/enroll`、`/baseline`、`/auto-unlock`。旧安装需要重跑 `install.ps1`，把 `lan_identity.py` 一并复制过去。等价的隧道命令：

```sh
ssh -L 8766:127.0.0.1:8766 -R 8765:127.0.0.1:8765 <mac-user>@<mac-host>
```

## 安装

```text
plugin_manager install_bundle <本目录绝对路径>
```

安装后刷新 DSH 页面。侧边栏出现「我的Mac」；如果没有出现，先确认 bundle 已启用。

Windows 本机连接桥（只做一次）：

```powershell
pwsh -NoProfile -File native/windows-bridge/install.ps1 `
  -Target '<mac-user>@<mac-host>' `
  -IdentityFile "$env:USERPROFILE\.ssh\id_ed25519"
```

安装脚本把桥复制到 `%LOCALAPPDATA%\RemoteMac\bridge`，写本机配置，并注册登录启动。当前环境已注册计划任务 `RemoteMacBridge`（当前用户、`Interactive`、`Limited`），启动文件夹快捷方式已移除；早期非管理员安装曾因 `Access is denied` 回退到快捷方式，后经 UAC 授权完成注册。详见 `native/windows-bridge/README.md`。

## 首次使用

1. 在 Mac 上安装并初始化服务（见 `native/macos-service/README.md`）。初始化会打印配对链接，也会写入 `~/Library/Application Support/RemoteMac/pairing-url.txt`（`0600`）。
2. 在 Windows 运行上面的连接桥安装命令，建立隧道，打开配对链接。用 Google Authenticator 扫描二维码；如果要使用 Passkey，点「注册 Passkey」并在 Windows Hello / Touch ID 中确认。
3. 输入 6 位验证码完成绑定。配对码一次性使用。
4. 回到 DSH 的「我的Mac」，点「刷新」；状态变绿后输入验证码或点 Passkey 验证解锁。
5. 如需家庭局域网免密：解锁后打开「家庭局域网免密」卡片，先点「启用本机免密」，再点「标记当前网络」。之后在已标记的家庭 Wi-Fi 上打开页面会自动尝试；失败会显示原因并回退到验证码/Passkey。

之后每次登录 Windows，连接桥会自动启动；如果 DSH 打开时服务还没就绪，离线页会自动尝试一次「一键连接」，也可以手动点。

如果配对时跳过了 Passkey，当前版本不会自动补注册；需要重新配对并在配对页注册。TOTP 路径仍然可用。

## 已验证

2026-12-02 在本机（Windows 前端 + Windows 测试服务 + Mac 真机服务）做过：

- 服务模式 UI 的离线、未绑定、锁定、已解锁状态；侧边栏状态点从灰变绿。
- 状态点实时性：离开「我的Mac」到其他对话后，绿/灰点仍可见；停掉隧道后约 2–5 秒变灰，恢复后同样变绿。之前状态点的样式由页面组件注入，页面卸载后点会失去样式；已改为插件加载时全局注入，并修正了绿色变量只在 `.rm-page` 作用域内的问题。
- TOTP 绑定、错误码拒绝、重放拒绝、下一时间步解锁、24 小时 session。
- Passkey 端到端：Chromium virtual authenticator 在 `http://localhost:8766` 完成注册和 assertion，服务返回 session；DSH 侧轮询代码路径与同一 API 一致。
- 通过服务代理 `/api/capabilities`，上游确实收到 access token header，页面返回体中没有密钥。
- Mac 真机：`launchd` 服务、Keychain 主密钥、SQLite 密文、TOTP 解锁和 `/health` 通过 SSH 隧道验证。
- Mac 服务的 CORS 允许列表、TOTP 重放/限速、CSP、pairing code 一次性使用等做过检查；详见 `native/macos-service/README.md`。
- Windows 连接桥：无 Origin、缺少 `X-Remote-Mac-Bridge`、恶意 Origin 都返回 403；受信请求 `/ensure` 返回 200；杀掉桥和子进程后通过启动机制重新拉起，`8765/8766/8767` 全部恢复；DSH 离线页点「一键连接」后变绿并恢复 Passkey 24 小时会话。新增的 `/disconnect` 尚未在真实 DSH 页面点按验证；纯逻辑测试确认断开后 `paused=true`，维护循环不会自动重连。

2026-12-04 家庭局域网免密的本地验证（Windows 测试环境）：

- `lan_identity` 的 23 个单元测试通过（含真实 `netsh`/`route`/`arp` 解析、Wi-Fi 出口守卫、多网卡/VPN 选择、BSSID 提示、命令超时和隐藏控制台）；在本机用真实配置做了一次采集冒烟，确认返回结构有效，未输出 SSID/MAC/IP。
- Mac 服务的 20 个 HTTP 测试通过：设备登记/撤销、撤销后旧设备会话失效、nonce 单次使用和过期、错误 HMAC、5 次失败限速、设备数量上限、人工会话限制、基线加密/合并/校验，以及旧 TOTP 解锁/锁定回归；测试环境缺 `cryptography`，加解密用可逆测试编解码替代。部署后的真实 Mac 服务已经用真实 AES-GCM 完成设备登记、基线写入和自动解锁。
- 连接桥测试目录共 55 个通过，其中 23 个是 `lan_identity`；其余覆盖 DPAPI 写入/读取/删除、target 改变后拒绝旧密钥、自动解锁仅在桥持有隧道时尝试、非家庭网络/无基线/未登记/限速/坏密钥的分支、请求体上限、Origin/header 拒绝，以及连接桥对真实临时 Mac 服务的 challenge/HMAC/unlock 和 baseline 契约。DPAPI 只在本机当前 Windows 用户下验证。
- `node --check plugins/dsh-remote-mac/client.js` 通过。

2026-12-04 深夜在本机真实 Mac 服务、Windows 连接桥和 DSH 页面上完成：

- Mac 服务覆盖新文件并重启 LaunchAgent；`/health` 返回 `features`、`devices=1`、`lanBaseline=true`，已有 Passkey/TOTP 未受影响。
- Windows 非管理员重跑 `install.ps1` 时计划任务被系统拒绝并回退到启动文件夹快捷方式；用户 UAC 授权后以管理员身份重跑成功注册 `RemoteMacBridge`，启动项快捷方式已移除。首次重装还发现旧桥遗留 `ssh.exe`，已给 `install.ps1` 补上先停子进程再停父进程的清理。新桥建立隧道仍需 `/ensure`（页面「一键连接」）。
- API 端到端：设备登记 → 标记当前网络 → `/auto-unlock` 返回 `authMethod=device` → `/api/session` 返回 `authMethod=device`；测试用临时人工会话，未打印 token，完成后已锁定。
- DSH 页面：点「立即锁定」，切到其他侧栏再返回「我的Mac」，页面自动解锁，显示“验证方式：家庭局域网免密”和“已通过家庭局域网免密解锁”；卡片显示本机密钥已保存、家庭网络已标记、当前网络已匹配。
- 杀掉桥持有的 SSH 隧道后 `/auto-unlock` 返回 `transport_unknown`；重新 `/ensure` 恢复后自动解锁成功。
- 重启 Mac 服务后设备数和基线仍在，自动解锁再次成功，确认状态持久化在 SQLite。
- 修复断开/重连时控制台窗口闪现：`lan_identity` 的 `route`/`arp`/`netsh`/`ping` 子进程加了 `CREATE_NO_WINDOW` 和 `STARTUPINFO(SW_HIDE)`；进程窗口采样确认不再出现 `route.exe`/`cmd` 窗口。页面卡片改为单列纵向排列。

仍未验证：页面上的「启用本机免密」「标记当前网络」「撤销」按钮没有真实点按（对应 API 已跑通）；计划任务的登录触发没有通过注销/重新登录验证，只验证了任务运行和手动启动路径；真实中文 `netsh` 标签、手机热点切换、路由器更换、VPN/睡眠唤醒、24 小时真实到期（用短 TTL 逻辑覆盖，未等待 24 小时）、云端中继、iOS/Android 客户端、真实 Windows Hello/Touch ID 硬件、上游真实 reno 服务的鉴权行为（测试用 stub）。

2026-12-07 「重启 ZCode」按钮和内存告警：

- Mac 服务新增 `POST /api/system/restart-zcode`（需有效 session）；部署后 `/health` 的 `features` 为 `["device-unlock","lan-baseline","restart-zcode"]`，无 session 直接 POST 返回 403。
- 在真机上 `_zcode_process_count()` 返回 1，`/Applications/ZCode.app` 存在，`node --check client.js` 和 `py_compile` 通过。
- 内存告警端到端跑通：`MEMWATCH_FREE_MIN=100` 强制触发一次，云端返回 `{"code":0,"msg":"success"}`，日志记 `rc=0`；恢复阈值后空跑无消息。
- **未验证**：点按按钮后的真实 kill + relaunch（会打断正在使用的 ZCode，留给页面手动点一次），以及页面上按钮的实际渲染和二次确认状态。

## 安全模型与边界

- TOTP secret 和 access key 只以 AES-GCM 密文存在 Mac 服务的 SQLite；主密钥在 macOS 登录 Keychain，不在数据库文件里。
- DSH 页面只拿短期 session token；没有返回 access key 的 API。
- TOTP 服务端校验 ±1 步漂移、重放拦截、按 IP 限速；Passkey 要求 user verification，RP ID 固定 `localhost`、origin 固定 `http://localhost:8766`。
- 家庭局域网免密不跳过设备校验：Windows DPAPI 设备密钥 → Mac 用一次性 nonce 校验 HMAC-SHA256；设备密钥明文只在 Windows 端，Mac 只存 AES-GCM 密文。设备登记/撤销/基线写入要求 TOTP/Passkey 人工会话。
- 只有在连接桥自己持有 SSH 隧道时才尝试免密；外部隧道、VPN、非 Wi-Fi 出口和网络不匹配都会回退。自动解锁失败不会自动更新基线，也不会自动改走云端中继。
- 服务只监听回环地址；SSH 隧道也只绑定 Windows 回环。不要暴露 8766。
- **仍不能防**：完全控制 Mac 用户账户（可读 Keychain、服务进程内存）、完全控制 Windows 用户账户（可偷短期 token 或操作页面）、以及能改插件代码并重新加载的人。它把「拷走浏览器数据」和「只读数据库文件」这两类风险降下来了，不是远程服务器鉴权。
- 同源脚本在解锁后仍可窃取 session token；服务端只能靠短 TTL、锁定和重新验证限制影响。access key 不会因为同源脚本而泄露。

## 文件

- `client.js`：侧边栏入口、全局状态、服务请求、TOTP/Passkey 页面、一键连接、设置和操作区、侧栏底部系统指标。
- `index.js`：Host 空壳，用于 bundle 装配。
- `locale/*.json`：插件列表里的标题和说明。
- `cordis.patch.yml`：bundle 装配补丁。
- `icon.svg`：插件图标。
- `native/windows-bridge/`：本机连接桥（Python 控制端点 + PowerShell 安装脚本），不属于 DSH bundle 的 `files`，由安装脚本单独部署。`lan_identity.py` 负责 Wi-Fi/路由/ARP 指纹采集；`device.json` 由 DPAPI 保护，位于 `%LOCALAPPDATA%\RemoteMac`。
- `LICENSES/qrcode-generator-MIT.txt`：历史本地二维码生成器的 MIT 许可；服务模式二维码在 Mac 服务里生成。
