import BackgroundTasks
import Network
import SwiftUI

/// 系统后台刷新：只负责在 App 进入后台时预约一次，由系统择机唤醒。
/// 真正发送仍走 AppModel.flushPending()；模拟器不保证实际唤醒。
enum BackgroundRefresh {
    static let identifier = "com.reno.app.refresh"

    static func register(onRefresh: @escaping (@escaping (Bool) -> Void) -> Void) {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: nil) { task in
            guard let refresh = task as? BGAppRefreshTask else {
                task.setTaskCompleted(success: false)
                return
            }
            var finished = false
            func finish(_ success: Bool) {
                guard !finished else { return }
                finished = true
                refresh.setTaskCompleted(success: success)
            }
            refresh.expirationHandler = { finish(false) }
            onRefresh { finish($0) }
        }
    }

    static func schedule() {
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? BGTaskScheduler.shared.submit(request)
    }
}

@main
struct RenoApp: App {
    @StateObject private var model: AppModel

    init() {
        let model = AppModel()
        _model = StateObject(wrappedValue: model)
        BackgroundRefresh.register { completion in
            Task { @MainActor in
                await model.flushPendingInBackground()
                BackgroundRefresh.schedule()
                completion(true)
            }
        }
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
        }
    }
}

/// 前台网络恢复监听：只在 App 运行且路径从不可用变为可用时触发；后台刷新见 BackgroundRefresh。
final class ConnectivityMonitor {
    private let monitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "app.reno.connectivity")
    private let onRestore: () -> Void
    private var wasOffline = false
    private var started = false

    init(onRestore: @escaping () -> Void) {
        self.onRestore = onRestore
    }

    func start() {
        guard !started else { return }
        started = true
        monitor.pathUpdateHandler = { [weak self] path in
            let online = path.status == .satisfied
            DispatchQueue.main.async {
                self?.pathChanged(online)
            }
        }
        monitor.start(queue: queue)
    }

    /// 回到前台时补一次；NWPathMonitor 在后台可能没有回调。
    func refresh() {
        guard started, monitor.currentPath.status == .satisfied else { return }
        onRestore()
    }

    private func pathChanged(_ online: Bool) {
        let wasOffline = self.wasOffline
        self.wasOffline = !online
        guard online, wasOffline else { return }
        onRestore()
    }

    deinit {
        monitor.cancel()
    }
}

struct RootView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var bootstrapped = false
    @State private var connectivity: ConnectivityMonitor?

    var body: some View {
        Group {
            if model.showConnect {
                ConnectView()
            } else {
                NavigationStack {
                    ChecklistListView()
                }
            }
        }
        .task {
            guard !bootstrapped else { return }
            bootstrapped = true
            await model.bootstrap()
            if connectivity == nil {
                let monitor = ConnectivityMonitor {
                    Task { await model.connectivityRestored() }
                }
                connectivity = monitor
                monitor.start()
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                connectivity?.refresh()
            } else if phase == .background {
                BackgroundRefresh.schedule()
            }
        }
    }
}
