import AppKit
import Foundation

private struct Health: Decodable {
    let ok: Bool?
    let paired: Bool?
    let passkeys: Int?
    let totp: Bool?
}

private enum Tone {
    case checking
    case connected
    case unpaired
    case offline
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    private let serviceBase = URL(string: "http://127.0.0.1:8766")!
    private let home = FileManager.default.homeDirectoryForCurrentUser

    private var statusItem: NSStatusItem!
    private var timer: Timer?
    private var checking = false
    private var health: Health?
    private var lastError: String?
    private var tone: Tone = .checking
    private var lastUIKey = ""

    private var statusMenuItem: NSMenuItem!
    private var pairMenuItem: NSMenuItem!
    private var tokenMenuItem: NSMenuItem!
    private var restartMenuItem: NSMenuItem!

    private var appSupport: URL {
        home.appendingPathComponent("Library/Application Support/RemoteMac")
    }

    private var pairingFile: URL {
        appSupport.appendingPathComponent("pairing-url.txt")
    }

    private var serviceScript: URL {
        appSupport.appendingPathComponent("service/remote_mac_service.py")
    }

    private var servicePython: URL {
        appSupport.appendingPathComponent("service/venv/bin/python")
    }

    private var errorLog: URL {
        home.appendingPathComponent("Library/Logs/RemoteMac/service.error.log")
    }

    private var logsDirectory: URL {
        home.appendingPathComponent("Library/Logs/RemoteMac")
    }

    private var menubarLog: URL {
        logsDirectory.appendingPathComponent("menubar.log")
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        writeLog("started")
        buildStatusItem()
        startPolling()
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        timer = nil
    }

    private func buildStatusItem() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.font = NSFont.systemFont(ofSize: 12, weight: .medium)
            button.imagePosition = .noImage
        }

        let menu = NSMenu()
        statusMenuItem = NSMenuItem(title: "正在检查…", action: nil, keyEquivalent: "")
        statusMenuItem.isEnabled = false
        menu.addItem(statusMenuItem)
        menu.addItem(NSMenuItem.separator())

        let refreshItem = NSMenuItem(title: "重新检查", action: #selector(refreshNow), keyEquivalent: "r")
        refreshItem.target = self
        menu.addItem(refreshItem)

        pairMenuItem = NSMenuItem(title: "打开配对页面", action: #selector(openPairingPage), keyEquivalent: "p")
        pairMenuItem.target = self
        menu.addItem(pairMenuItem)

        tokenMenuItem = NSMenuItem(title: "更换上游 Access Token…", action: #selector(changeToken), keyEquivalent: "t")
        tokenMenuItem.target = self
        menu.addItem(tokenMenuItem)

        menu.addItem(NSMenuItem.separator())

        restartMenuItem = NSMenuItem(title: "重启 Mac 服务", action: #selector(restartService), keyEquivalent: "")
        restartMenuItem.target = self
        menu.addItem(restartMenuItem)

        let logsItem = NSMenuItem(title: "打开错误日志", action: #selector(openLogs), keyEquivalent: "l")
        logsItem.target = self
        menu.addItem(logsItem)

        menu.addItem(NSMenuItem.separator())
        let quitItem = NSMenuItem(title: "退出 RemoteMac", action: #selector(quit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem.menu = menu
        updateUI()
    }

    private func startPolling() {
        let pollTimer = Timer(timeInterval: 2.0, repeats: true) { [weak self] _ in
            self?.refresh()
        }
        pollTimer.tolerance = 0.4
        RunLoop.main.add(pollTimer, forMode: .common)
        timer = pollTimer
        refresh()
    }

    @objc private func refreshNow() {
        refresh()
    }

    private func refresh() {
        guard !checking else { return }
        checking = true
        var request = URLRequest(url: serviceBase.appendingPathComponent("health"))
        request.timeoutInterval = 2.0
        request.cachePolicy = .reloadIgnoringLocalCacheData
        URLSession.shared.dataTask(with: request) { [weak self] data, response, error in
            DispatchQueue.main.async {
                guard let self else { return }
                self.checking = false
                self.consume(data: data, response: response, error: error)
            }
        }.resume()
    }

    private func consume(data: Data?, response: URLResponse?, error: Error?) {
        guard error == nil,
              let http = response as? HTTPURLResponse,
              http.statusCode == 200,
              let data,
              let decoded = try? JSONDecoder().decode(Health.self, from: data) else {
            health = nil
            lastError = error?.localizedDescription ?? "Mac 服务不可达"
            tone = .offline
            updateUI()
            return
        }

        health = decoded
        lastError = nil
        tone = decoded.paired == true ? .connected : .unpaired
        updateUI()
    }

    private func updateUI() {
        let dotColor: NSColor
        let label: String
        let detail: String

        switch tone {
        case .checking:
            dotColor = .systemGray
            label = "检查中"
            detail = "正在检查 Mac 服务"
        case .connected:
            dotColor = .systemGreen
            label = "已连接"
            let passkeys = health?.passkeys ?? 0
            detail = "Mac 服务可达 · \(passkeys) 个 Passkey"
        case .unpaired:
            dotColor = .systemGray
            label = "未绑定"
            detail = "Mac 服务可达，但还没有完成配对"
        case .offline:
            dotColor = .systemGray
            label = "未连接"
            detail = lastError ?? "Mac 服务不可达"
        }

        let statusKey = "\(label)|\(detail)"
        if statusKey != lastUIKey {
            lastUIKey = statusKey
            writeLog("status \(label): \(detail)")
        }

        let dot = NSAttributedString(string: "● ", attributes: [            .foregroundColor: dotColor,
            .font: NSFont.systemFont(ofSize: 10, weight: .bold),
        ])
        let text = NSAttributedString(string: "Mac", attributes: [
            .foregroundColor: NSColor.labelColor,
            .font: NSFont.systemFont(ofSize: 12, weight: .medium),
        ])
        let title = NSMutableAttributedString()
        title.append(dot)
        title.append(text)
        statusItem.button?.attributedTitle = title
        statusItem.button?.toolTip = "Remote Mac：\(label)\n\(detail)"

        statusMenuItem.title = "服务：\(label) — \(detail)"
        tokenMenuItem.isEnabled = tone != .offline

        switch tone {
        case .unpaired:
            pairMenuItem.title = "打开配对页面"
            pairMenuItem.isEnabled = FileManager.default.fileExists(atPath: pairingFile.path)
            pairMenuItem.toolTip = "配对成功后服务会删除配对地址；新增设备需要重新配对"
        case .connected:
            pairMenuItem.title = "已配对（没有待用配对地址）"
            pairMenuItem.isEnabled = false
            pairMenuItem.toolTip = "配对码在完成绑定后已删除，这是服务端的安全行为"
        default:
            pairMenuItem.title = "打开配对页面"
            pairMenuItem.isEnabled = false
            pairMenuItem.toolTip = "服务不可达或尚未初始化"
        }
    }

    @objc private func openPairingPage() {
        guard let raw = try? String(contentsOf: pairingFile, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines),
            !raw.isEmpty,
            let url = URL(string: raw) else {
            showAlert("没有找到配对地址",
                      "服务尚未初始化，或配对地址已经在完成绑定后被删除。已配对的服务不会保留配对页；要新增设备需要重新配对。")
            return
        }
        NSWorkspace.shared.open(url)
    }

    @objc private func changeToken() {
        let alert = NSAlert()
        alert.messageText = "更换上游 Access Token"
        alert.informativeText = "这是 Mac 服务访问 reno（127.0.0.1:8765）时附加的 X-Reno-Token，不是 Google Authenticator 验证码，也不是 DSH 登录 session。留空表示清除。"
        alert.addButton(withTitle: "保存")
        alert.addButton(withTitle: "取消")
        alert.alertStyle = .informational

        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 340, height: 24))
        field.placeholderString = "新的 access token"
        alert.accessoryView = field

        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let token = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        if token.contains("\n") {
            showAlert("Token 不合法", "Token 不能包含换行。")
            return
        }
        writeToken(token)
    }

    private func writeToken(_ token: String) {
        guard FileManager.default.fileExists(atPath: servicePython.path),
              FileManager.default.fileExists(atPath: serviceScript.path) else {
            showAlert("找不到 Mac 服务", "服务没有安装到预期位置；先运行一次 install.sh。")
            return
        }

        let process = Process()
        process.executableURL = servicePython
        process.arguments = [serviceScript.path, "set-token", "--token-stdin"]
        let input = Pipe()
        let output = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = output

        do {
            try process.run()
            input.fileHandleForWriting.write(Data((token + "\n").utf8))
            try input.fileHandleForWriting.close()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            let text = String(data: data, encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if process.terminationStatus == 0 {
                showAlert("Token 已更新", "新的 token 已写入 Mac 服务。")
                refresh()
            } else {
                showAlert("更新 Token 失败", text.isEmpty ? "set-token 退出码 \(process.terminationStatus)" : text)
            }
        } catch {
            showAlert("无法启动 set-token", error.localizedDescription)
        }
    }

    @objc private func restartService() {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = ["kickstart", "-k", "gui/\(getuid())/com.remote-mac.service"]
        let output = Pipe()
        process.standardOutput = output
        process.standardError = output

        do {
            try process.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            let text = String(data: data, encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if process.terminationStatus == 0 {
                showAlert("Mac 服务已重启", "状态通常会在 2 秒内恢复。")
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                    self?.refresh()
                }
            } else {
                showAlert("重启失败", text.isEmpty ? "launchctl 退出码 \(process.terminationStatus)" : text)
            }
        } catch {
            showAlert("无法启动 launchctl", error.localizedDescription)
        }
    }

    @objc private func openLogs() {
        if FileManager.default.fileExists(atPath: errorLog.path) {
            NSWorkspace.shared.open(errorLog)
        } else if FileManager.default.fileExists(atPath: logsDirectory.path) {
            NSWorkspace.shared.activateFileViewerSelecting([logsDirectory])
        } else {
            showAlert("还没有日志", "服务尚未运行，或日志目录还不存在。")
        }
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }

    private func showAlert(_ title: String, _ message: String) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = .informational
        alert.addButton(withTitle: "好")
        alert.runModal()
    }

    private func writeLog(_ message: String) {
        let formatter = ISO8601DateFormatter()
        let line = "\(formatter.string(from: Date())) \(message)\n"
        guard let data = line.data(using: .utf8) else { return }
        do {
            try FileManager.default.createDirectory(at: logsDirectory, withIntermediateDirectories: true)
            if !FileManager.default.fileExists(atPath: menubarLog.path) {
                FileManager.default.createFile(atPath: menubarLog.path, contents: nil)
            }
            let handle = try FileHandle(forWritingTo: menubarLog)
            try handle.seekToEnd()
            try handle.write(contentsOf: data)
            try handle.close()
        } catch {
            // Logging must never take the menu bar app down.
        }
    }
}

private func runSelfTest() -> Never {
    let semaphore = DispatchSemaphore(value: 0)
    var request = URLRequest(url: URL(string: "http://127.0.0.1:8766/health")!)
    request.timeoutInterval = 3
    var result = "unreachable"
    URLSession.shared.dataTask(with: request) { data, response, error in
        if let error {
            result = "error: \(error.localizedDescription)"
        } else if let http = response as? HTTPURLResponse, let data {
            result = "HTTP \(http.statusCode) \(String(data: data, encoding: .utf8) ?? "")"
        }
        semaphore.signal()
    }.resume()
    if semaphore.wait(timeout: .now() + 6) == .timedOut {
        print("timeout")
        exit(2)
    }
    print(result)
    exit(result.hasPrefix("HTTP 200") ? 0 : 1)
}

if CommandLine.arguments.contains("--selftest") {
    runSelfTest()
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
