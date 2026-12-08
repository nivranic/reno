# 云端中继（macOS 端）

把 Mac 的服务发布到一台公网服务器的回环地址上，让这台 Mac 在任何网络下都能被找到。跑在 Mac 上。

## 它解决什么

DSH 面板访问 `http://localhost:8766`。这个端口在 Windows 上由 `dsh-cloud-server` 插件的 cloud-bridge 提供：它用已有的 SSH 传输把本地 8766 转发到云端的 `127.0.0.1:8766`。云端的 8766 由这个脚本的反向隧道填充。

```
DSH 面板 → localhost:8766
         → cloud-bridge PortForwarder（Windows）
         → SSH 传输 → 云端 127.0.0.1:8766
         → cloud-relay.sh 的反向隧道（Mac）
         → Mac 127.0.0.1:8766
```

链路上只有两处依赖：Mac 醒着且这个脚本在跑；Windows 上 cloud-bridge 连得上云端。和两边在哪个网段无关。

## 服务器侧的约束

服务器上 `root` 的 `authorized_keys` 里，中继公钥那一行带了远端监听白名单：

```
no-agent-forwarding,no-X11-forwarding,no-pty,no-user-rc,permitlisten="127.0.0.1:8766"
```

只放行 `127.0.0.1:8766`。这是有意的边界，不是故障。**任何其他监听端口都会被服务器拒绝**，客户端只看到 `remote port forwarding failed for listen port N`。

因为 `ExitOnForwardFailure=yes` 会让被拒的连接整条退出，多个 `-R` 必须**分成独立的 ssh 连接**：否则一个被拒的端口会把本来允许的 8766 一起拖死。脚本就是这么写的。

## 安装

在 Mac 上（源码放哪都行）：

```sh
sh native/cloud-relay/install.sh
```

首次运行会创建 `~/Library/Application Support/RemoteMac/cloud-relay.conf`（空的），填两行再跑一次：

```
CLOUD_HOST=<服务器地址>
CLOUD_PORT=<ssh 端口>
```

同一个文件也被 `memwatch.sh` 使用，只需要填一次。

脚本用 `~/.ssh/reno_cloud_relay` 连接，公钥要事先加到服务器的 `root@` authorized_keys。

## 行为

- LaunchAgent `com.reno.cloud-relay`，`RunAtLoad` + `KeepAlive`，登录即启动，被杀由 launchd 拉起。
- 服务隧道和可选的 sshd 隧道是两条独立的 ssh，各自重连：服务 10 秒一次，sshd 60 秒一次。
- 跑在 `caffeinate -s` 下，交流电供电时不让系统睡眠。Mac 睡了隧道必断，而且 launchd 要等唤醒才重启。不想常亮就把 plist 里的 `caffeinate` 和 `-s` 两个参数删掉。
- 日志 `~/Library/Logs/Reno/cloud-relay.log`，超过 1 MB 自动截断到 200 行。

## 可选的 sshd 发布

想把 Mac 的 sshd 也暴露到云端回环（用于远程维护），需要两边都改：

1. 服务器侧在那一行 `authorized_keys` 里加上第二个白名单项（OpenSSH 9.6 支持同一行写多个 `permitlisten`，取并集）：

   ```
   permitlisten="127.0.0.1:8766",permitlisten="127.0.0.1:22022"
   ```

2. Mac 侧在 `cloud-relay.conf` 里加：

   ```
   RELAY_ADMIN_PORT=22022
   ```

然后 `launchctl kickstart -k gui/$(id -u)/com.reno.cloud-relay`。只改一边不会生效：白名单没放开时那条连接每 60 秒被拒一次，但服务隧道不受影响。

## 检查

```sh
launchctl print "gui/$(id -u)/com.reno.cloud-relay" | head -20
tail -10 ~/Library/Logs/Reno/cloud-relay.log
```

日志里服务隧道应该停在 `service connect` 而不再往下走（ssh 前台挂着就是通着）。连着断的话每 10 秒会出现一对 `service exit` / `service connect`，`rc` 和错误行说明原因。

在云服务器上应能看到监听的端口：

```sh
ss -tlnp | grep -E ':8766|:22022'
```

## 从别的机器 SSH 进 Mac（需要先开 RELAY_ADMIN_PORT）

云端只绑回环，所以要先跳到云服务器：

```sh
ssh -o ProxyCommand="ssh -i ~/.ssh/reno_cloud_jump -p <ssh端口> -W %h:%p root@<服务器>" \
    -p 22022 -i ~/.ssh/reno_mac_ed25519 <mac用户名>@127.0.0.1
```

Windows 上用 `C:\Windows\System32\OpenSSH\ssh.exe`，两层 ssh 都加 `-F NUL`。
