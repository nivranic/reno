# RemoteMac 菜单栏 App

给 Mac 侧一个不打开 Terminal 的入口。它是 `remote_mac_service.py` 的本地管理界面，不替代服务，也不参与 DSH 的鉴权链路。

## 能做什么

- 菜单栏显示 `● Mac`：绿色表示服务可达且已配对，灰色表示未连接/未绑定。
- 点开后可以：
  - 看服务状态和 Passkey 数量；
  - 打开配对页面（只在尚未配对且 `pairing-url.txt` 仍存在时可用）；
  - 更换上游 Access Token（安全输入框，直接通过 stdin 写给 `set-token`，不落在命令行参数或日志里）；这是 `X-Reno-Token`，不是 Google Authenticator 验证码；
  - 重启 `com.remote-mac.service`；
  - 打开 `service.error.log`；
  - 退出菜单栏 app。

服务完成第一次绑定后会主动删除 `pairing-url.txt` 和 `pairing_hash`，所以已配对状态下菜单项显示「已配对（没有待用配对地址）」并禁用。这不是服务故障，也不能靠重跑 `init` 补出地址（已配对时 `init` 会拒绝覆盖）。

状态每 2 秒检查一次 `http://127.0.0.1:8766/health`，不读取密钥、不访问网络。菜单栏日志在：

```text
~/Library/Logs/RemoteMac/menubar.log
```

只记录启动和状态变化，不记录 token。

## 构建与安装

需要 macOS 13+、Xcode Command Line Tools 的 `swiftc`（`xcode-select --install`）。

```sh
cd native/macos-menubar
sh build.sh
sh install.sh
```

`install.sh` 会：

- 把 app 复制到 `~/Applications/RemoteMac.app`；
- 注册 `~/Library/LaunchAgents/com.remote-mac.menubar.plist`，登录后自动显示菜单栏；
- 启动 app。

卸载：

```sh
sh native/macos-menubar/uninstall.sh
```

## 边界

- app 只管理**已经安装并初始化**的 Mac 服务；首次 `install.sh` / `init` 仍应在 Mac 的 Terminal.app 或 GUI 会话里执行一次，因为 Keychain 只对 Aqua 会话开放。
- 服务地址固定为 `http://127.0.0.1:8766`；不做端口扫描，不连局域网地址。
- 菜单栏 app 不做 TOTP/Passkey 校验，也不查看或保存 access token 明文；它只是本机管理界面。服务本身的鉴权规则不变。
- 如果移动了 `RemoteMac.app`，需要重跑 `install.sh` 更新 LaunchAgent 路径；如果只移动服务目录，菜单栏 app 会显示服务不可达。
- 菜单栏图标可能被 macOS 的菜单栏溢出区域隐藏；这是系统行为，不是服务离线。
