# 家庭局域网免密：实现记录

日期：2026-12-04
范围：`reno` 仓库的 `native/windows-bridge`、`native/macos-service`、`plugins/dsh-remote-mac`
设计依据：设计工作区的《家庭局域网免密直连-需求与技术方案-v1.0》（D1–D8）

## 结果

家庭局域网内的免交互解锁已经按设计落到代码，并在本机真实 Mac 服务、Windows 连接桥和 DSH 页面上跑通：

- 连接桥采集 Wi-Fi 指纹（SSID、BSSID、网关 MAC、网段、本机 Wi-Fi 出口），与 Mac 保存的家庭网络基线比较。
- 首次启用需要人工会话：登记本机设备密钥、把当前网络标记为家庭网络；之后都只读。
- 家庭网络内，桥用 DPAPI 保护的 32 字节设备密钥对一次性 nonce 做 HMAC-SHA256，Mac 服务校验后签发 `authMethod=device` 的短期会话。
- 非家庭网络、外部隧道、VPN 出口、非 Wi-Fi 出口、未登记、限速、设备被撤销等情况都回退到 TOTP/Passkey，并给出原因。
- 没有新增监听端口，没有 mDNS，没有自动云端中继，没有放宽 CORS，没有跳过设备身份检查。

## 落地文件

| 文件 | 改动 |
|---|---|
| `native/windows-bridge/lan_identity.py` | 新增：Wi-Fi 指纹采集/比较、`GetAdaptersAddresses` Wi-Fi 出口守卫、路由/ARP/WLAN 解析；`route`/`arp`/`netsh`/`ping` 子进程隐藏控制台 |
| `native/windows-bridge/tests/test_lan_identity.py` | 新增：23 个测试（17 个原型测试 + 4 个 Wi-Fi 守卫 + 1 个命令超时 + 1 个隐藏控制台） |
| `native/windows-bridge/remote_mac_bridge.py` | 新增 DPAPI 设备文件、`/network`、`/device/enroll`、`/baseline`、`/auto-unlock`、`/device/forget`；`/status` 增加 `tunnelOwned`/`deviceEnrolled` |
| `native/windows-bridge/tests/test_device_store.py` | 新增：DPAPI 往返、target 变化、损坏文件、删除幂等 |
| `native/windows-bridge/tests/test_auto_unlock.py` | 新增：自动解锁成功/未持有隧道/无基线/非家庭网络/未登记/损坏密钥/限速、网络结果脱敏、登记、基线 |
| `native/windows-bridge/tests/test_handler.py` | 新增：新路由、Origin/header 拒绝、JSON/体积校验、错误透传 |
| `native/windows-bridge/tests/test_service_contract.py` | 新增：桥对真实临时 Mac 服务的 challenge/HMAC/unlock 和 baseline 契约 |
| `native/windows-bridge/install.ps1` | 安装时复制 `lan_identity.py`；`Stop-Bridge` 先停桥的 `ssh` 子进程，避免遗留隧道占用 8766 |
| `native/macos-service/remote_mac_service.py` | 新增 `devices`/`device_nonces` 表、设备登记/撤销/challenge/unlock、基线读写、`/health` 能力字段；设备管理要求人工会话 |
| `native/macos-service/tests/test_device_auth.py` | 新增：设备/基线 18 个 HTTP 测试 + 2 个旧 TOTP 回归 |
| `plugins/dsh-remote-mac/client.js` | 新增自动解锁、免密卡片、设备列表、原因回退文案、`authMethod` 显示 |
| `plugins/dsh-remote-mac/package.json` | 版本 `0.3.5` → `0.4.0` |

## 协议

### 设备登记

1. 页面用 TOTP/Passkey 解锁，拿到人工会话。
2. 桥生成 32 字节随机密钥；`POST /api/device/register` 发送 `deviceId`、URL-safe Base64 的密钥、标签。
3. Mac 服务只保存 AES-GCM 密文；桥把密钥用 Windows DPAPI（当前用户 + entropy `RemoteMacBridge/device/v1`）写入 `%LOCALAPPDATA%\RemoteMac\device.json`。
4. 文件里的 `target` 必须与当前 `bridge.json` 一致；换 Mac 后旧密钥不会再用。

### 自动解锁

1. 页面打开且没有可用的已存 session，`/health.features` 含 `device-unlock`。
2. 页面调用桥 `POST /auto-unlock`。
3. 桥要求 8766 由自己启动的 SSH 进程持有（`tunnelOwned`），否则返回 `transport_unknown`。
4. 桥读取当前 Wi-Fi 指纹，向 Mac 服务 `GET /api/lan/baseline` 取基线并比较。
5. 匹配后 `POST /api/device/challenge` 取 nonce（60 秒、单次使用、服务端只存 SHA-256）。
6. 桥计算 `HMAC-SHA256(secret, "remote-mac-device-v1\n" + deviceId + "\n" + nonce)`，调用 `POST /api/device/unlock`。
7. Mac 服务校验 nonce 未用过、未过期、HMAC 正确，签发 `authMethod=device` 的短期会话；失败按 `device-unlock:<deviceId>` 限速（5 次/300 秒）。

### 网络判断（D1）

硬条件：

- SSID 大小写不敏感相等。
- 网关 MAC 相等。
- 网段相等（IP 归一化为网络地址，例如 `192.168.50.21/24` → `192.168.50.0/24`）。

提示条件：

- BSSID 只在 `known_bssids` 里出现时提示“检测到新的 AP”，不作为拒绝条件；最多保留 8 个。

不参与判断：本机 IP、目标 Mac IP、网关 IP、DHCP 变化。这样换 DHCP 地址不会误伤，换路由器或换 Wi-Fi 会明确不匹配。

### 基线（D2）

- 保存在 Mac SQLite 的 `meta['lan_baseline']`，AES-GCM 加密，主密钥仍来自 Keychain。
- 只有 TOTP/Passkey 人工会话能写；自动解锁只读。
- 更新时合并 `known_bssids`，不会因为换 AP 就丢掉旧 BSSID。
- 自动解锁失败不会改基线；没有自动云端回退（D6）。

## 错误与回退

| reason | 含义 | 页面行为 |
|---|---|---|
| `transport_unknown` | 8766 不是桥持有的隧道 | 提示后回退 TOTP/Passkey |
| `not_wifi` | 出口不是 Wi-Fi | 提示后回退 |
| `collect_failed` / `collector_unavailable` | 采集失败/模块缺失 | 提示后回退 |
| `no_baseline` | 还没标记家庭网络 | 提示后回退，引导先人工解锁 |
| `not_home` | SSID/网关 MAC/网段不匹配 | 提示原因后回退 |
| `not_enrolled` | 本机没有设备密钥 | 提示后回退，引导启用 |
| `storage_failed` | DPAPI 文件损坏/无法保存 | 提示后回退 |
| `device_rejected` / `nonce_invalid` | HMAC 错误/nonce 无效 | 提示后回退 |
| `rate_limited` | 失败次数过多 | 提示后回退 |
| `session_invalid` / `human_auth_required` | 人工会话缺失/过期 | 提示重新验证 |
| `service_unsupported` / `bridge_unsupported` | 旧版本 | 提示升级 |
| `service_unreachable` | 隧道/服务不可达 | 提示检查隧道 |

## 验证

在 reno 仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s native\windows-bridge\tests -v
.\.venv\Scripts\python.exe -m unittest discover -s native\macos-service\tests -v
node --check plugins\dsh-remote-mac\client.js
```

结果：

- 连接桥测试目录 55 个通过（含 23 个 `lan_identity`、5 个 DPAPI、10 个自动解锁、13 个 HTTP 路由、4 个真实服务契约）。
- Mac 服务测试 20 个通过（18 个设备/基线 + 2 个旧 TOTP 回归）。
- `client.js` 语法检查通过。
- 本机用真实 `bridge.json` 做了一次 `lan_identity.collect()` 冒烟，返回结构有效；没有输出真实 SSID/MAC/IP。
- 本机 DPAPI `protect_bytes`/`unprotect_bytes` 往返通过。

测试边界：

- 宿主机 `.venv` 没有 `cryptography`/`webauthn`，Mac 服务测试仍用可逆测试编解码替换 `encrypt_text`/`decrypt_text`；部署后的 Mac 服务已用真实 AES-GCM 完成设备登记、基线写入和设备解锁，但测试套件本身没有覆盖真实 AES-GCM 分支。
- DPAPI 只在本机当前 Windows 用户下验证；换 Windows 用户或换机器后旧 `device.json` 会失效，需要重新启用。
- 真实 Mac 服务和连接桥已在 2026-12-04 重新部署；`/health` 返回 `features`、`devices=1`、`lanBaseline=true`。
- 真实 DSH 页面已验证：打开「我的Mac」→ 点「立即锁定」→ 切到其他侧栏再返回 → 页面显示“验证方式：家庭局域网免密”和“已通过家庭局域网免密解锁”；卡片同时显示“本机密钥 已保存 / 家庭网络 已标记 / 当前网络 已匹配”。
- API 端到端另外用临时人工会话执行过（未打印 token），依次验证设备登记、标记基线、`/auto-unlock` 返回 `authMethod=device`、`/api/session` 返回 `authMethod=device`，随后锁定会话；TOTP 输入门禁由服务测试和页面 Passkey 流程覆盖。
- 页面上的「启用本机免密」「标记当前网络」「撤销」按钮没有被真实点按；这三条路径由 API/服务测试覆盖，UI 只验证了自动解锁卡片、锁定和状态显示。
- 重启 Mac 服务后 `devices=1`、`lanBaseline=true` 仍然保持，自动解锁再次成功，说明设备和基线落在 SQLite 而不是进程内存。
- 杀掉桥持有的 SSH 隧道后，`/auto-unlock` 返回 `transport_unknown`；重新 `/ensure` 恢复隧道后再次自动解锁成功。
- `install.ps1` 的 `Stop-Bridge` 已补子进程清理，并通过一次重跑验证没有遗留 `ssh.exe`；该脚本没有自动化单元测试。
- `lan_identity` 采集 `route`/`arp`/`netsh`/`ping` 时已加 `CREATE_NO_WINDOW` + `STARTUPINFO(SW_HIDE)`；在真实断开/重连和自动解锁期间用进程窗口采样，没有再出现 `route.exe`/`cmd` 控制台窗口。页面 `.rm-grid` 改为单列，实际页面确认「已解锁」「家庭局域网免密」「密钥与操作」纵向排列。
- 计划任务 `RemoteMacBridge` 已注册并运行，principal 是当前用户、`RunLevel=Limited`、`LogonType=Interactive`，启动文件夹快捷方式已移除；没有注销并重新登录来验证 LogonTrigger 的真实触发，只验证了任务能启动桥并完成自动解锁。
- 真实中文 `netsh` 标签、路由器切换、VPN/睡眠唤醒、24 小时到期、云端中继、iOS/Android、真实 Windows Hello/Touch ID 硬件仍未验证；手机热点回退也没有实机切换验证。

## 部署记录（2026-12-04 已执行）

1. Mac：先把原服务文件备份为 `remote_mac_service.py.bak-20261204-2241`，覆盖新文件，`chmod 600`，再 `launchctl kickstart -k` 重启 LaunchAgent。`init_db()` 自动补建 `devices`/`device_nonces` 表，已有 Passkey/TOTP 和数据库未清空；重启后 `/health` 返回两个新 feature。
2. Windows：非管理员重跑 `native\windows-bridge\install.ps1` 时，计划任务注册被 Task Scheduler 拒绝（`Access is denied`），脚本按既有逻辑回退到启动文件夹快捷方式；安装目录已同时包含 `remote_mac_bridge.py` 和 `lan_identity.py`。
3. 用户在 UAC 提示中授权后，以管理员身份重跑同一安装脚本成功注册计划任务 `RemoteMacBridge`：任务路径 `\`、触发器为当前用户登录、`LogonType=Interactive`、`RunLevel=Limited`，启动文件夹快捷方式已移除。任务运行后桥仍是当前用户、非管理员权限，DPAPI 设备密钥可用。
4. 首次升级时 `Stop-Bridge` 只停了桥进程，遗留了一个子 `ssh.exe`，新桥看到 8766 已被占用，`tunnelOwned=false`。已修改 `install.ps1`：先停桥的 `ssh` 子进程，再停父进程；重跑安装确认没有遗留 `ssh.exe` 或端口占用。新桥启动后仍需调用 `/ensure`（页面点「一键连接」）才建立隧道。
4. 页面完成 UI 验证：点「立即锁定」后用侧栏切换触发页面重新加载，自动解锁成功，验证方式为“家庭局域网免密”；设备列表显示 1 台已登记设备。
5. 重新检查计划任务：`State=Running`、`LastTaskResult=267009`（任务正在运行）；任务动作使用安装目录的 `pythonw.exe`，桥进程和任务都归属当前用户，`RunLevel=Limited`。日志确认自动解锁在任务启动的桥实例上仍然成功。
6. 后续换手机热点时应回退到 TOTP/Passkey；本次只验证了杀隧道后的 `transport_unknown` 回退，没有实机切换热点。

## 已知取舍

- 免密只支持局域网 IPv4；IPv6/主机名解析失败会回退。
- 只有桥持有的 SSH 隧道才尝试，外部手工隧道一律不尝试（D8）。
- `GET /api/lan/baseline` 无会话，只依赖本机回环 + Origin 允许列表；基线包含 SSID/网关 MAC，但不含设备密钥。
- 设备登记上限 5 台；撤销后保留行，不删除审计。
- 撤销设备会删除该设备的 nonce，并删除所有 `auth_method=device` 会话（表里没有按设备关联 session，采用保守做法）；其他设备需要重新免密解锁。
- 自动解锁默认请求 24 小时 session（沿用页面“24 小时内免验证”勾选）；手动锁定会删除本地 session 并阻止本次页面再次自动尝试。
