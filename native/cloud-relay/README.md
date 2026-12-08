# 云端中继（macOS 端）

把 Mac 的服务和 sshd 发布到一台公网服务器的回环地址上，让这台 Mac 在任何网络下都能被找到。跑在 Mac 上。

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

同时把 Mac 的 sshd 发布到云端的 `127.0.0.1:22022`，这样 PC 不在同一局域网也能 SSH 进 Mac 做维护。

## 安装

在 Mac 上：

```sh
sudo mkdir -p /usr/local/lib/reno   # 随便找个位置放源码
sudo cp -R native/cloud-relay /usr/local/lib/reno/
sh /usr/local/lib/reno/cloud-relay/install.sh
```

首次运行会创建 `~/Library/Application Support/RemoteMac/cloud-relay.conf`（空的），填两行再重新跑一次：

```
CLOUD_HOST=<服务器地址>
CLOUD_PORT=<ssh 端口>
```

同一个文件也被 `memwatch.sh` 使用，只需要填一次。

脚本用 `~/.ssh/reno_cloud_relay` 连接，公钥要事先加到服务器的 `root@` authorized_keys。

## 行为

- LaunchAgent `com.reno.cloud-relay`，`RunAtLoad` + `KeepAlive`，登录即启动，被杀由 launchd 拉起。
- 连接断开后脚本自己每 10 秒重试，不需要人工干预。
- 跑在 `caffeinate -s` 下，交流电供电时不让系统睡眠。Mac mini 常插电，所以中继不会因为睡眠断掉；如果你宁愿让它睡，把 plist 里的 `caffeinate` 和 `-s` 两个参数删掉。
- 日志 `~/Library/Logs/Reno/cloud-relay.log`，超过 1 MB 自动截断到 200 行。

## 检查

```sh
launchctl print "gui/$(id -u)/com.reno.cloud-relay" | head -20
tail -5 ~/Library/Logs/Reno/cloud-relay.log
```

在云服务器上应能看到两个监听：

```sh
ss -tlnp | grep -E ':8766|:22022'
```

## 从别的机器 SSH 进 Mac

云端只绑回环，所以要先跳到云服务器：

```sh
ssh -o ProxyCommand="ssh -i ~/.ssh/reno_cloud_jump -p <ssh端口> -W %h:%p root@<服务器>" \
    -p 22022 -i ~/.ssh/reno_mac_ed25519 <mac用户名>@127.0.0.1
```

Windows 上用 `C:\Windows\System32\OpenSSH\ssh.exe`，并把 `-F NUL` 加在两层 ssh 上。
