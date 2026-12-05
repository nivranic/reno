# Windows 本地连接桥

DSH 的 Client 插件运行在页面里，不能直接启动 `ssh.exe` 或 Python。这个桥接进程承担两件事：

- 启动/保持本地 reno API：`127.0.0.1:8765`
- 启动/保持 SSH 隧道：
  - `-L 8766:127.0.0.1:8766`：DSH → Mac 服务
  - `-R 8765:127.0.0.1:8765`：Mac 服务 → 本机 reno

桥只监听 `127.0.0.1:8767`，只提供：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/status` | 返回 reno/隧道端口是否就绪、隧道是否由桥持有、本机是否已登记设备 |
| GET | `/network` | 采集当前 Wi-Fi 指纹并与 Mac 保存的家庭网络基线比较；不返回 SSID/BSSID |
| POST | `/ensure` | 缺什么启动什么，返回最终状态；清除暂停标记 |
| POST | `/disconnect` | 停止 bridge 自己持有的 SSH 隧道并暂停自动重连；下次 `/ensure` 恢复 |
| POST | `/device/enroll` | 用 Mac 人工会话登记本机设备密钥；密钥由 DPAPI 加密后写入本机 |
| POST | `/baseline` | 用 Mac 人工会话把当前网络标记为家庭网络 |
| POST | `/auto-unlock` | 仅当桥持有 SSH 隧道且当前网络匹配时，用设备密钥换短期会话 |
| POST | `/device/forget` | 删除本机 DPAPI 设备密钥；不撤销 Mac 端登记 |

请求必须带 DSH 页面 Origin 和 `X-Remote-Mac-Bridge: 1` 头。桥不接收命令、路径或主机参数，所有可执行配置只来自本机的 `bridge.json`。新接口只读写固定路径，请求体上限 8 KiB。

## 家庭局域网免密

- 设备密钥是 32 字节随机值，保存在 `%LOCALAPPDATA%\RemoteMac\device.json`，只以 DPAPI（当前 Windows 用户 + entropy `RemoteMacBridge/device/v1`）密文形式落盘；文件里的 `target` 必须与当前 `bridge.json` 一致，换 Mac 后需要重新登记。
- `/auto-unlock` 只有在 `_tunnel_owned()` 为真（8766 由桥自己启动的 SSH 进程持有）时才尝试。外部手工隧道、端口被别的进程占用、VPN 出口、非 Wi-Fi 出口都会返回 `transport_unknown` / `not_wifi` 等明确原因，不会猜。
- 网络判断用 SSID + 网关 MAC + 网段；BSSID 只作为提示，不作为硬条件。Mac 端保存基线；桥不缓存、也不自动更新基线。
- 失败一律返回 `{ok:false, reason, message}`，由页面回退到 TOTP/Passkey；不会自动改走云端中继。
- 安装脚本会把 `lan_identity.py` 一并复制到安装目录；升级时重跑 `install.ps1`。`Stop-Bridge` 先停桥的 `ssh` 子进程再停父进程，避免遗留隧道占着 8766；新桥起来后仍需在 DSH 里点「一键连接」或调用 `/ensure` 才建立隧道。

反向 `8765` 只绑定 Mac 回环，但 Mac 上的其他本机进程也能访问它；这条边界的信任单位是 Mac 本地用户。不要把 `GatewayPorts` 打开，也不要把 8765 暴露到局域网。

## 安装

在仓库根目录用 PowerShell 7 执行：

```powershell
pwsh -NoProfile -File native/windows-bridge/install.ps1 `
  -Target '<mac-user>@<mac-host>' `
  -IdentityFile "$env:USERPROFILE\.ssh\id_ed25519"
```

`-RenoDir` 默认是仓库根目录，`-Python` 默认是 `<RenoDir>\.venv\Scripts\python.exe`，`-Ssh` 默认是系统 OpenSSH。安装脚本会：

1. 把桥和 `lan_identity.py` 复制到 `%LOCALAPPDATA%\RemoteMac\bridge\`；
2. 写 `%LOCALAPPDATA%\RemoteMac\bridge.json`；
3. 注册当前用户的登录计划任务 `RemoteMacBridge`（注册失败时退回启动文件夹快捷方式）；注册根目录任务需要管理员权限，非管理员安装会回退快捷方式。从管理员终端重跑可注册计划任务，但任务仍以当前用户、`Limited` 权限运行，桥不会获得管理员权限；
4. 立即启动桥并检查 `8767`。

配置和日志都不在仓库里。日志：`%LOCALAPPDATA%\RemoteMac\logs\bridge.log`。

## 使用

登录 Windows 后桥自动启动，DSH「我的Mac」可以在离线时点「一键连接」，桥会拉起 reno 和隧道。当前 DSH 页面不需要知道 Mac 账号、私钥或 reno 路径。

「我的Mac」页头的「断开」调用 `/disconnect`：只停止 bridge 自己启动的 SSH 隧道，不会杀掉外部已有的隧道，也不会停止 reno；断开后维护循环不会在 15 秒后偷偷重连，点「一键连接」才恢复。连接尝试失败也会暂停自动重试，避免 Mac 不可达时每 15 秒重复握手。

Mac 的 IP/主机名变化、仓库移动或 `.venv` 重建后，重跑一次 `install.ps1` 更新 `bridge.json` 和登录项；桥本身不会猜新地址。

## 卸载

```powershell
pwsh -NoProfile -File native/windows-bridge/install.ps1 -Uninstall
```

该命令停止桥、删除登录任务/启动快捷方式和安装副本，保留 `bridge.json`，避免误删本机配置。需要时手动删除 `%LOCALAPPDATA%\RemoteMac\bridge.json`。
