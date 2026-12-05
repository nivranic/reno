import Combine
import Foundation

@MainActor
final class AppModel: ObservableObject {

    enum ListState: Equatable {
        case idle
        case loading
        case loaded
        case empty
        case failed(String)
    }

    // MARK: - 对外状态

    @Published var showConnect: Bool = true
    @Published var connecting: Bool = false
    @Published var connectError: String?

    @Published var baseURLText: String = ""
    @Published var tokenText: String = ""

    @Published var listState: ListState = .idle
    @Published var checklists: [Checklist] = []
    @Published var projectName: String = ""
    @Published var readOnlyNotice: String?
    @Published var primaryEpoch: Int = 1
    @Published var fieldWritable: Bool = false
    @Published var pendingCount: Int = 0
    @Published var pendingPhotoCount: Int = 0
    @Published var failedCount: Int = 0

    // MARK: - 依赖

    private let keychain: any TokenStoring
    private let defaults: UserDefaults
    private let session: URLSession
    private let pendingStore: any PendingCheckStoring
    private let photoStore: any PendingPhotoStoring
    private let draftStore: any CheckRecordDraftStoring
    private var client: APIClient?
    private var projectId: UUID?
    private var pendingChecks: [PendingCheck] = []
    private var flushingPending = false

    static let baseURLKey = "reno.baseURL"
    /// 一条记录最多一张 8 MB 照片，50 条把最坏本机占用压到约 400 MB。
    static let maxPendingChecks = 50
    /// 照片旁路文件的总字节上限，避免 50 条 × 8 MB 把手机磁盘吃满。
    static let maxPendingPhotoBytes = 200 * 1024 * 1024
    /// 草稿只提示，不自动删；超过任一阈值时在清单页显示清理入口。
    static let draftWarningCount = 30
    static let draftWarningBytes = 50 * 1024 * 1024

    init(
        keychain: any TokenStoring = KeychainStore(),
        defaults: UserDefaults = .standard,
        session: URLSession = .shared,
        pendingStore: any PendingCheckStoring = PendingCheckStore(),
        photoStore: any PendingPhotoStoring = PendingPhotoStore(),
        draftStore: any CheckRecordDraftStoring = CheckRecordDraftStore()
    ) {
        self.keychain = keychain
        self.defaults = defaults
        self.session = session
        self.pendingStore = pendingStore
        self.photoStore = photoStore
        self.draftStore = draftStore
    }

    // MARK: - 启动

    func bootstrap() async {
        let environment = ProcessInfo.processInfo.environment

        // 0) UI 测试可要求清空持久化状态，保证每次从连接页开始。
        if environment["RENO_RESET"] == "1" {
            defaults.removeObject(forKey: Self.baseURLKey)
            keychain.deleteToken()
            try? pendingStore.clear()
            try? photoStore.clear()
            try? draftStore.clear()
            pendingChecks = []
            pendingCount = 0
            pendingPhotoCount = 0
            showConnect = true
        }

        pendingChecks = pendingStore.load()
        pendingCount = 0
        pendingPhotoCount = 0

        // 1) UI 测试预填：只填字段、不自动连接。
        //    这样连接页的 connect.server / connect.token / connect.submit 可被断言，
        //    再由测试点“连接”走真实网络路径。
        if let injected = environment["RENO_BASE_URL"], !injected.isEmpty {
            baseURLText = injected
            tokenText = environment["RENO_TOKEN"] ?? ""
            // 需要一步到位的场景（手工验证、ATS 探针）显式声明，避免被下面的 return 短路。
            if environment["RENO_AUTOCONNECT"] == "1" {
                await connect()
                return
            }
            showConnect = true
            return
        }

        // 1b) 只有自动连接、没有显式地址时，沿用已保存地址。
        if environment["RENO_AUTOCONNECT"] == "1" {
            if baseURLText.isEmpty {
                baseURLText = defaults.string(forKey: Self.baseURLKey) ?? ""
            }
            if tokenText.isEmpty {
                tokenText = keychain.readToken() ?? ""
            }
            await connect()
            return
        }

        // 2) 普通启动：读已保存值
        let saved = defaults.string(forKey: Self.baseURLKey) ?? ""
        baseURLText = saved
        tokenText = keychain.readToken() ?? ""

        guard !saved.isEmpty else {
            showConnect = true
            return
        }

        #if DEBUG
        // 宿主单测会启动真实 App，不要让它去打真实网络。
        if ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] != nil {
            return
        }
        #endif

        await connect()
    }

    // MARK: - 连接

    func connect() async {
        guard !connecting else { return }

        pendingChecks = pendingStore.load()
        refreshPendingCount()

        guard let baseURL = APIClient.normalizedBaseURL(from: baseURLText) else {
            connectError = "服务器地址无效，例如 http://127.0.0.1:8765"
            showConnect = true
            return
        }

        connecting = true
        connectError = nil
        defer { connecting = false }

        let token = tokenText.trimmingCharacters(in: .whitespacesAndNewlines)
        let client = APIClient(baseURL: baseURL, token: token, session: session)
        self.client = client

        do {
            let capabilities = try await client.capabilities()

            primaryEpoch = capabilities.primaryEpoch
            fieldWritable = capabilities.allowsFieldWrite

            if !capabilities.allowsRead {
                let reason = capabilities.personalReason.isEmpty
                    ? "当前节点只读（node_role=\(capabilities.nodeRole)）"
                    : capabilities.personalReason
                readOnlyNotice = reason
            } else if !fieldWritable {
                readOnlyNotice = capabilities.personalReason.isEmpty
                    ? "当前节点只读，不能追加现场记录"
                    : capabilities.personalReason
            } else {
                readOnlyNotice = nil
            }

            let defaultProject = try await client.defaultProject()
            guard defaultProject.enabled, let project = defaultProject.project else {
                connectError = "默认项目未初始化（enabled=\(defaultProject.enabled)）"
                showConnect = true
                listState = .empty
                return
            }

            projectId = project.projectId
            projectName = project.name
            refreshPendingCount()

            // 连接成功才落盘，避免把错的地址记住。
            defaults.set(baseURLText, forKey: Self.baseURLKey)
            keychain.saveToken(token)

            showConnect = false
            await flushPending()
            await reload()
        } catch {
            handle(error, context: .connect)
        }
    }

    /// 系统后台唤醒时使用：App 可能没有跑过 bootstrap，先从 Keychain/UserDefaults
    /// 恢复地址和令牌；还没有连接就补一次 connect()（它内部会 flush），否则直接发。
    func flushPendingInBackground() async {
        if baseURLText.isEmpty {
            baseURLText = defaults.string(forKey: Self.baseURLKey) ?? ""
        }
        if tokenText.isEmpty {
            tokenText = keychain.readToken() ?? ""
        }
        guard !baseURLText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        if client == nil || projectId == nil {
            await connect()
        } else {
            await flushPending()
        }
    }

    /// 查询写操作回执；404 由调用方区分成“还没查到”，不能当成写入失败。
    func operationReceipt(operationId: UUID) async throws -> OperationReceipt {
        guard let client else {
            throw APIError.invalidBaseURL("尚未连接")
        }
        return try await client.operationReceipt(operationId: operationId)
    }

    /// 用户明确清空本机未提交草稿（含草稿照片）；不影响发件箱。
    func discardAllDrafts() {
        try? draftStore.clear()
    }

    func draftSummaries() -> [DraftSummary] {
        draftStore.summaries()
    }

    func draftTotalBytes() -> Int {
        draftStore.totalBytes()
    }

    func discardDraft(itemId: UUID) {
        draftStore.remove(itemId: itemId)
    }

    /// 只提示，不自动删除：草稿是用户还没提交的现场文字/照片。
    func draftUsageNotice() -> String? {
        let summaries = draftStore.summaries()
        let bytes = summaries.reduce(0) { $0 + $1.byteCount }
        guard summaries.count >= Self.draftWarningCount || bytes >= Self.draftWarningBytes else {
            return nil
        }
        let size = ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
        return "本机草稿较多：\(summaries.count) 条，占用 \(size)。可在“更多 → 查看本机草稿”里清理。"
    }

    // MARK: - 列表

    func reload() async {
        guard let client, let projectId else { return }
        listState = .loading
        do {
            let response = try await client.checklists(projectId: projectId, offset: 0, limit: 30)
            checklists = response.checklists
            listState = checklists.isEmpty ? .empty : .loaded
        } catch {
            handle(error, context: .list)
        }
    }

    // MARK: - 详情

    func loadDetail(instanceId: UUID) async throws -> Checklist {
        guard let client else {
            throw APIError.invalidBaseURL("尚未连接")
        }
        let response = try await client.checklist(instanceId: instanceId)
        return response.checklist
    }

    // MARK: - 追加核对记录

    /// 提交一条检查记录。`operationId` 由调用方在表单打开时生成；
    /// 结果未知时用同一个编号重试，改字段后必须换新编号。
    func appendCheck(
        item: ChecklistItem,
        result: String,
        note: String,
        operationId: UUID,
        attachmentRefs: [String] = []
    ) async throws -> AppendCheckResponse {
        guard let client else {
            throw APIError.invalidBaseURL("尚未连接")
        }
        guard fieldWritable else {
            let error = APIError.http(
                status: 403,
                detail: "当前节点只读，不能追加现场记录",
                code: "READ_ONLY",
                currentRevision: nil
            )
            handle(error, context: .write)
            throw error
        }
        guard let criteriaHash = item.criteriaSnapshotHash, !criteriaHash.isEmpty else {
            throw APIError.encoding("清单条目缺少判据哈希，无法提交记录")
        }
        guard let projectId else {
            throw APIError.invalidBaseURL("尚未连接默认项目")
        }

        let changes = CheckSubmission(
            result: result,
            note: note,
            criteriaSnapshotHash: criteriaHash,
            attachmentRefs: attachmentRefs
        )
        let envelope = MutationEnvelope(
            operationId: operationId,
            primaryEpoch: primaryEpoch,
            baseRevision: item.revision,
            changes: changes
        )
        let pending = PendingCheck(
            operationId: operationId,
            itemId: item.itemId,
            baseRevision: item.revision,
            primaryEpoch: primaryEpoch,
            criteriaSnapshotHash: criteriaHash,
            result: result,
            note: note,
            baseURL: client.baseURL.absoluteString,
            projectId: projectId.uuidString.lowercased(),
            attachmentRefs: attachmentRefs
        )

        // 先落盘再发请求：请求结果未知时，重启后仍能用同一信封重放。
        do {
            try enqueue(pending)
        } catch {
            handle(error, context: .write)
            throw error
        }
        // 记录已经进发件箱，表单草稿不再需要，避免重启后被当成第二条未提交记录。
        draftStore.remove(itemId: pending.itemId)

        do {
            let response = try await client.appendCheck(itemId: item.itemId, envelope: envelope)
            removePending(operationId)
            return response
        } catch {
            if !isRetryable(error) {
                markPendingFailed(operationId, message: errorMessage(error))
            }
            handle(error, context: .write)
            throw error
        }
    }

    /// 上传一张已转成 JPEG/PNG 的现场照片；调用方负责在成功后把 id 放进记录信封。
    func uploadAttachment(
        sourceId: String,
        data: Data,
        filename: String,
        mediaType: String,
        operationId: UUID
    ) async throws -> Attachment {
        guard let client else {
            throw APIError.invalidBaseURL("尚未连接")
        }
        guard fieldWritable else {
            throw APIError.http(status: 403, detail: "当前节点不可写", code: "READ_ONLY", currentRevision: nil)
        }
        guard !data.isEmpty else {
            throw APIError.encoding("照片为空")
        }
        do {
            let response = try await client.uploadAttachment(
                sourceId: sourceId,
                data: data,
                filename: filename,
                mediaType: mediaType,
                operationId: operationId,
                primaryEpoch: primaryEpoch
            )
            return response.attachment
        } catch {
            handle(error, context: .write)
            throw error
        }
    }

    /// 上传失败时把记录和照片一起落盘；照片文件按检查操作编号命名，
    /// 重发时先上传照片，再把附件 id 放进检查信封。
    func queuePendingPhotoCheck(
        item: ChecklistItem,
        result: String,
        note: String,
        operationId: UUID,
        sourceId: String,
        photoData: Data,
        filename: String = "photo.jpg",
        mediaType: String = "image/jpeg"
    ) throws {
        guard let client else {
            throw APIError.invalidBaseURL("尚未连接")
        }
        guard let projectId else {
            throw APIError.invalidBaseURL("尚未连接默认项目")
        }
        guard let criteriaHash = item.criteriaSnapshotHash, !criteriaHash.isEmpty else {
            throw APIError.encoding("清单条目缺少判据哈希，无法保存记录")
        }
        guard !sourceId.isEmpty, !photoData.isEmpty else {
            throw APIError.encoding("照片为空，无法保存")
        }
        guard photoData.count <= 8 * 1024 * 1024 else {
            throw APIError.encoding("照片超过 8 MB，未保存到发件箱")
        }
        guard photoStore.totalBytes() + photoData.count <= Self.maxPendingPhotoBytes else {
            throw APIError.encoding("本机待上传照片已满（最多 200 MB），请先发送或清空失败项。")
        }

        let pending = PendingCheck(
            operationId: operationId,
            itemId: item.itemId,
            baseRevision: item.revision,
            primaryEpoch: primaryEpoch,
            criteriaSnapshotHash: criteriaHash,
            result: result,
            note: note,
            baseURL: client.baseURL.absoluteString,
            projectId: projectId.uuidString.lowercased(),
            attachmentRefs: [],
            needsAttachmentUpload: true,
            sourceId: sourceId,
            photoFilename: filename,
            photoMediaType: mediaType,
            attachmentOperationId: UUID()
        )

        do {
            try photoStore.save(photoData, operationId: operationId)
        } catch {
            throw APIError.encoding("无法保存待上传照片：\(error.localizedDescription)")
        }
        do {
            try enqueue(pending)
        } catch {
            photoStore.remove(operationId: operationId)
            throw error
        }
        // 记录已持久化；清掉同条目的表单草稿，防止重启后重复提交。
        draftStore.remove(itemId: pending.itemId)
    }

    /// 附件已上传成功：把附件 id 写回队列并去掉“待上传照片”标记，
    /// 这样即使随后进程被杀，重发也不会重复上传。
    func recordUploadedAttachment(operationId: UUID, attachmentId: String) throws {
        guard let index = pendingChecks.firstIndex(where: { $0.operationId == operationId }) else {
            throw APIError.encoding("待发送记录不存在，无法记录附件")
        }
        var pending = pendingChecks[index]
        pending.attachmentRefs = [attachmentId]
        pending.needsAttachmentUpload = false
        try enqueue(pending)
        photoStore.remove(operationId: operationId)
    }

    /// 非重试的上传错误发生后，丢弃预存的照片记录，回到“只报错、不排队”的行为。
    func discardPending(operationId: UUID) {
        removePending(operationId)
    }

    /// 恢复当前服务器/项目下某条目的未提交草稿；换服务器或项目后不串用。
    func loadDraft(itemId: UUID) -> (CheckRecordDraft, Data?)? {
        guard let client, let projectId else { return nil }
        let baseURL = client.baseURL.absoluteString
        let project = projectId.uuidString.lowercased()
        guard let draft = draftStore.load(itemId: itemId),
              draft.baseURL == baseURL,
              draft.projectId == project else { return nil }
        // 正常终止可能落在“队列已写、草稿未删”的窗口；有可自动重发的同内容记录时，
        // 不再恢复草稿，避免重启后重复提交。
        let normalizedNote = draft.note.trimmingCharacters(in: .whitespacesAndNewlines)
        if pendingChecks.contains(where: {
            $0.itemId == itemId
                && $0.lastError == nil
                && $0.result == draft.result
                && $0.note == normalizedNote
        }) {
            draftStore.remove(itemId: itemId)
            return nil
        }
        let photo = draft.hasPhoto ? draftStore.loadPhoto(itemId: itemId) : nil
        return (draft, photo)
    }

    /// 保存表单草稿。`photoData` 非空时写照片；`hasPhoto=true` 且没传字节时保留已有照片。
    func saveDraft(
        itemId: UUID,
        itemTitle: String,
        result: String,
        note: String,
        hasPhoto: Bool,
        photoData: Data?
    ) {
        guard let client, let projectId else { return }
        let draft = CheckRecordDraft(
            itemId: itemId,
            itemTitle: itemTitle,
            baseURL: client.baseURL.absoluteString,
            projectId: projectId.uuidString.lowercased(),
            result: result,
            note: note,
            hasPhoto: hasPhoto
        )
        try? draftStore.save(draft, photoData: photoData)
    }

    func clearDraft(itemId: UUID) {
        draftStore.remove(itemId: itemId)
    }

    /// 让记录表单判断哪些上传失败可以落盘重试；非重试错误仍直接返回给用户。
    func isRetryableWriteError(_ error: Error) -> Bool {
        isRetryable(error)
    }

    /// 当前服务器和项目下、界面需要展示的发件箱记录（含失败项）。
    var pendingItems: [PendingCheck] {
        guard let baseURL = client?.baseURL.absoluteString,
              let projectId else { return [] }
        let project = projectId.uuidString.lowercased()
        return pendingChecks.filter {
            $0.baseURL == baseURL && $0.projectId == project
        }
    }

    func discardPending(_ operationId: UUID) {
        removePending(operationId)
    }

    /// 清空当前服务器/项目下所有已标记失败的记录。待发送（lastError == nil）
    /// 的记录和别的实例/项目的记录不动；只做一次落盘。
    func discardFailedPending() {
        guard let baseURL = client?.baseURL.absoluteString, let projectId else { return }
        let project = projectId.uuidString.lowercased()
        let removed = pendingChecks.filter {
            $0.baseURL == baseURL && $0.projectId == project && $0.lastError != nil
        }
        guard !removed.isEmpty else { return }
        let remaining = pendingChecks.filter {
            !($0.baseURL == baseURL && $0.projectId == project && $0.lastError != nil)
        }
        for item in removed {
            photoStore.remove(operationId: item.operationId)
        }
        pendingChecks = remaining
        refreshPendingCount()
        try? pendingStore.save(pendingChecks)
    }

    /// 用户明确要求重试当前服务器/项目下的失败项：先清掉 lastError，再走正常发件箱。
    /// 冲突等不可重试错误会在下一次尝试时重新标记失败，不会自动循环。
    func retryFailedPending() async {
        guard let baseURL = client?.baseURL.absoluteString, let projectId else { return }
        let project = projectId.uuidString.lowercased()
        var changed = false
        for index in pendingChecks.indices {
            guard pendingChecks[index].baseURL == baseURL,
                  pendingChecks[index].projectId == project,
                  pendingChecks[index].lastError != nil
            else { continue }
            pendingChecks[index].lastError = nil
            changed = true
        }
        guard changed else { return }
        refreshPendingCount()
        try? pendingStore.save(pendingChecks)
        await flushPending()
    }

    /// 待发送队列里是否有这个操作编号（只算当前服务器和项目）。
    func isPending(_ operationId: UUID) -> Bool {
        pendingItems.contains { $0.operationId == operationId }
    }

    /// 重发本机发件箱。只在可写节点、已连接时执行；失败项保留并跳过，等用户删除。
    /// 前台网络恢复或回到前台时调用；没有连接、只读或没有待发记录时直接返回。
    func connectivityRestored() async {
        guard client != nil, projectId != nil, fieldWritable else { return }
        await flushPending()
    }

    func flushPending() async {
        guard !flushingPending, let client, let projectId, fieldWritable, !pendingChecks.isEmpty else { return }
        flushingPending = true
        defer { flushingPending = false }

        let baseURL = client.baseURL.absoluteString
        let project = projectId.uuidString.lowercased()
        var index = 0
        while index < pendingChecks.count {
            var pending = pendingChecks[index]
            // 发件箱按服务器和项目隔离：切到别的实例/项目时不把旧记录发过去。
            guard pending.baseURL == baseURL, pending.projectId == project else {
                index += 1
                continue
            }
            // 已经失败过的记录不再自动重试，避免每次连接都重复撞同一个 4xx。
            guard pending.lastError == nil else {
                index += 1
                continue
            }

            if pending.needsAttachmentUpload == true {
                guard let sourceId = pending.sourceId, !sourceId.isEmpty,
                      let data = photoStore.load(operationId: pending.operationId)
                else {
                    markPendingFailed(pending.operationId, message: "待上传照片文件缺失")
                    index += 1
                    continue
                }
                let uploadOperationId: UUID
                if let existing = pending.attachmentOperationId {
                    uploadOperationId = existing
                } else {
                    // 旧队列没有幂等键：先生成一个并落盘，再上传。
                    uploadOperationId = UUID()
                    pending.attachmentOperationId = uploadOperationId
                    try? enqueue(pending)
                }
                do {
                    let response = try await client.uploadAttachment(
                        sourceId: sourceId,
                        data: data,
                        filename: pending.photoFilename ?? "photo.jpg",
                        mediaType: pending.photoMediaType ?? "image/jpeg",
                        operationId: uploadOperationId,
                        primaryEpoch: pending.primaryEpoch
                    )
                    pending.attachmentRefs = [response.attachment.attachmentId.uuidString.lowercased()]
                    pending.needsAttachmentUpload = false
                    try enqueue(pending)
                    photoStore.remove(operationId: pending.operationId)
                } catch {
                    if isRetryable(error) {
                        break
                    }
                    markPendingFailed(pending.operationId, message: errorMessage(error))
                    index += 1
                    continue
                }
            }

            do {
                _ = try await client.appendCheck(itemId: pending.itemId, envelope: pending.envelope)
                removePending(pending.operationId)
            } catch {
                if isRetryable(error) {
                    break
                }
                markPendingFailed(pending.operationId, message: errorMessage(error))
                index += 1
            }
        }
    }

    private func enqueue(_ pending: PendingCheck) throws {
        var next = pendingChecks
        if let index = next.firstIndex(where: { $0.operationId == pending.operationId }) {
            next[index] = pending
        } else {
            guard next.count < Self.maxPendingChecks else {
                throw APIError.encoding(
                    "本机待发送记录已满（最多 \(Self.maxPendingChecks) 条），请先发送或清空失败项。"
                )
            }
            next.append(pending)
        }
        do {
            try pendingStore.save(next)
        } catch {
            throw APIError.encoding("无法写入本机发件箱：\(error.localizedDescription)")
        }
        pendingChecks = next
        refreshPendingCount()
    }

    private func removePending(_ operationId: UUID) {
        photoStore.remove(operationId: operationId)
        guard let index = pendingChecks.firstIndex(where: { $0.operationId == operationId }) else { return }
        pendingChecks.remove(at: index)
        refreshPendingCount()
        try? pendingStore.save(pendingChecks)
    }

    private func refreshPendingCount() {
        guard let baseURL = client?.baseURL.absoluteString,
              let projectId else {
            pendingCount = 0
            pendingPhotoCount = 0
            failedCount = 0
            return
        }
        let project = projectId.uuidString.lowercased()
        let visible = pendingChecks.filter {
            $0.baseURL == baseURL && $0.projectId == project
        }
        pendingCount = visible.filter { $0.lastError == nil }.count
        pendingPhotoCount = visible.filter {
            $0.lastError == nil && $0.needsAttachmentUpload == true
        }.count
        failedCount = visible.filter { $0.lastError != nil }.count
    }

    private func markPendingFailed(_ operationId: UUID, message: String) {
        guard let index = pendingChecks.firstIndex(where: { $0.operationId == operationId }) else { return }
        pendingChecks[index].lastError = message
        refreshPendingCount()
        try? pendingStore.save(pendingChecks)
    }

    private func errorMessage(_ error: Error) -> String {
        (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
    }

    private func isRetryable(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        switch apiError {
        case .transport, .decoding:
            return true
        case .http(let status, _, let code, _):
            if status == 409 && code == "OPERATION_IN_PROGRESS" {
                return true
            }
            return status == 401 || status == 408 || status == 429 || status >= 500
        case .invalidBaseURL, .encoding:
            return false
        }
    }

    // MARK: - 错误分流

    private enum Context {
        case connect
        case list
        case write
    }

    private func handle(_ error: Error, context: Context) {
        let apiError = error as? APIError
        let message = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription

        if apiError?.status == 401 {
            // 令牌失效：清 Keychain，回连接页。
            keychain.deleteToken()
            tokenText = ""
            showConnect = true
            connecting = false
            connectError = "令牌无效或未填写"
            listState = .failed("令牌无效或未填写")
            fieldWritable = false
            return
        }

        if apiError?.status == 403 {
            fieldWritable = false
            readOnlyNotice = message
        }

        switch context {
        case .connect:
            showConnect = true
            connectError = message
        case .list:
            listState = .failed(message)
        case .write:
            break
        }
    }

    // MARK: - 退出连接

    func disconnect() {
        showConnect = true
        listState = .idle
        checklists = []
        projectName = ""
        projectId = nil
        readOnlyNotice = nil
        fieldWritable = false
        primaryEpoch = 1
        pendingCount = 0
        pendingPhotoCount = 0
        failedCount = 0
    }
}

// MARK: - 本机发件箱

/// 一条已经落盘、尚未确认的检查记录。重发时字段一律使用入队时的值，
/// 保证同一个 `operation_id` 对应同一个请求体。
struct PendingCheck: Codable, Equatable, Identifiable {
    let operationId: UUID
    let itemId: UUID
    let baseRevision: Int
    let primaryEpoch: Int
    let criteriaSnapshotHash: String
    let result: String
    let note: String
    /// 入队时连接的服务器和项目，避免切换实例/项目后把记录发错地方。
    let baseURL: String
    let projectId: String
    /// 已上传附件的引用；旧队列没有这个字段时为 nil，重放按空数组处理。
    var attachmentRefs: [String]? = nil
    /// 附件尚未上传，重发时要先从照片旁路文件上传。
    var needsAttachmentUpload: Bool? = nil
    /// 上传所需的来源和文件元数据；旧队列没有这些字段。
    var sourceId: String? = nil
    var photoFilename: String? = nil
    var photoMediaType: String? = nil
    /// 照片上传的幂等键。上传成功但回执丢失时，下一次重试用同一个 id，
    /// 避免在服务端生成重复附件；旧队列没有这个字段时补一个再落盘。
    var attachmentOperationId: UUID? = nil
    /// 非重试错误；有值时保留记录但不再自动重发。
    var lastError: String?

    var id: UUID { operationId }

    var envelope: MutationEnvelope<CheckSubmission> {
        MutationEnvelope(
            operationId: operationId,
            primaryEpoch: primaryEpoch,
            baseRevision: baseRevision,
            changes: CheckSubmission(
                result: result,
                note: note,
                criteriaSnapshotHash: criteriaSnapshotHash,
                attachmentRefs: attachmentRefs ?? []
            )
        )
    }
}

protocol PendingCheckStoring {
    func load() -> [PendingCheck]
    func save(_ checks: [PendingCheck]) throws
    func clear() throws
}

/// 文件落盘的发件箱。文本检查记录写 JSON，待上传照片写单独的文件，不保存令牌。
final class PendingCheckStore: PendingCheckStoring {
    static let fileName = "pending-checks.json"

    private let fileURL: URL

    init(fileURL: URL? = nil) {
        self.fileURL = fileURL ?? Self.defaultFileURL()
    }

    static func defaultFileURL() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
        return base
            .appendingPathComponent("Reno", isDirectory: true)
            .appendingPathComponent(fileName)
    }

    func load() -> [PendingCheck] {
        guard let data = try? Data(contentsOf: fileURL) else { return [] }
        return (try? JSONDecoder().decode([PendingCheck].self, from: data)) ?? []
    }

    func save(_ checks: [PendingCheck]) throws {
        if checks.isEmpty {
            try clear()
            return
        }
        try FileManager.default.createDirectory(
            at: fileURL.deletingLastPathComponent(),
            withIntermediateDirectories: true,
            attributes: nil
        )
        let data = try JSONEncoder().encode(checks)
        try data.write(to: fileURL, options: .atomic)
    }

    func clear() throws {
        guard FileManager.default.fileExists(atPath: fileURL.path) else { return }
        try FileManager.default.removeItem(at: fileURL)
    }
}

// MARK: - 照片旁路文件

protocol PendingPhotoStoring {
    func save(_ data: Data, operationId: UUID) throws
    func load(operationId: UUID) -> Data?
    func remove(operationId: UUID)
    func clear() throws
    func totalBytes() -> Int
}

/// 按操作编号保存待上传 JPEG。目录只放发件箱照片，删除记录时一并清理。
final class PendingPhotoStore: PendingPhotoStoring {
    static let directoryName = "pending-photos"

    private let directoryURL: URL

    init(directoryURL: URL? = nil) {
        self.directoryURL = directoryURL ?? Self.defaultDirectoryURL()
    }

    static func defaultDirectoryURL() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
        return base
            .appendingPathComponent("Reno", isDirectory: true)
            .appendingPathComponent(directoryName, isDirectory: true)
    }

    func fileURL(operationId: UUID) -> URL {
        directoryURL.appendingPathComponent("\(operationId.uuidString.lowercased()).jpg")
    }

    func save(_ data: Data, operationId: UUID) throws {
        try FileManager.default.createDirectory(
            at: directoryURL,
            withIntermediateDirectories: true,
            attributes: nil
        )
        try data.write(to: fileURL(operationId: operationId), options: .atomic)
    }

    func load(operationId: UUID) -> Data? {
        try? Data(contentsOf: fileURL(operationId: operationId))
    }

    func remove(operationId: UUID) {
        try? FileManager.default.removeItem(at: fileURL(operationId: operationId))
    }

    func clear() throws {
        guard FileManager.default.fileExists(atPath: directoryURL.path) else { return }
        try FileManager.default.removeItem(at: directoryURL)
    }

    func totalBytes() -> Int {
        guard let files = try? FileManager.default.contentsOfDirectory(
            at: directoryURL,
            includingPropertiesForKeys: [.fileSizeKey],
            options: [.skipsHiddenFiles]
        ) else { return 0 }
        return files
            .filter { $0.pathExtension == "jpg" }
            .compactMap { try? $0.resourceValues(forKeys: [.fileSizeKey]).fileSize }
            .reduce(0, +)
    }
}

// MARK: - 记录表单草稿

/// 未提交的记录表单草稿；按条目保存，恢复时校验服务器和项目。
struct CheckRecordDraft: Codable, Equatable {
    let itemId: UUID
    /// 旧草稿没有标题；只用于本机列表展示，不提交给服务端。
    var itemTitle: String? = nil
    let baseURL: String
    let projectId: String
    var result: String
    var note: String
    var hasPhoto: Bool
}

/// 未提交草稿的展示用摘要；不含令牌或照片字节。
struct DraftSummary: Identifiable, Equatable {
    let itemId: UUID
    let itemTitle: String?
    let result: String
    let note: String
    let updatedAt: Date
    let byteCount: Int
    let hasPhoto: Bool

    var id: UUID { itemId }
}

protocol CheckRecordDraftStoring {
    func load(itemId: UUID) -> CheckRecordDraft?
    func loadPhoto(itemId: UUID) -> Data?
    func save(_ draft: CheckRecordDraft, photoData: Data?) throws
    func remove(itemId: UUID)
    func clear() throws
    func summaries() -> [DraftSummary]
    func totalBytes() -> Int
}

/// 每个条目一个 JSON + 可选 JPEG，放在 Application Support/Reno/drafts。
final class CheckRecordDraftStore: CheckRecordDraftStoring {
    static let directoryName = "drafts"
    static let maxAge: TimeInterval = 30 * 24 * 60 * 60

    private let directoryURL: URL

    init(directoryURL: URL? = nil) {
        self.directoryURL = directoryURL ?? Self.defaultDirectoryURL()
        pruneExpired()
    }

    static func defaultDirectoryURL() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
        return base
            .appendingPathComponent("Reno", isDirectory: true)
            .appendingPathComponent(directoryName, isDirectory: true)
    }

    func fileURL(itemId: UUID) -> URL {
        directoryURL.appendingPathComponent("\(itemId.uuidString.lowercased()).json")
    }

    func photoURL(itemId: UUID) -> URL {
        directoryURL.appendingPathComponent("\(itemId.uuidString.lowercased()).jpg")
    }

    func load(itemId: UUID) -> CheckRecordDraft? {
        guard let data = try? Data(contentsOf: fileURL(itemId: itemId)) else { return nil }
        return try? JSONDecoder().decode(CheckRecordDraft.self, from: data)
    }

    func loadPhoto(itemId: UUID) -> Data? {
        try? Data(contentsOf: photoURL(itemId: itemId))
    }

    func save(_ draft: CheckRecordDraft, photoData: Data?) throws {
        pruneExpired(protecting: draft.itemId)
        try FileManager.default.createDirectory(
            at: directoryURL,
            withIntermediateDirectories: true,
            attributes: nil
        )
        if let photoData {
            try photoData.write(to: photoURL(itemId: draft.itemId), options: .atomic)
        } else if !draft.hasPhoto {
            try? FileManager.default.removeItem(at: photoURL(itemId: draft.itemId))
        }
        let data = try JSONEncoder().encode(draft)
        try data.write(to: fileURL(itemId: draft.itemId), options: .atomic)
    }

    /// 启动和每次保存时清掉超过 30 天的草稿文件（JSON 与同名 JPEG）。
    /// 保存当前条目时保护其两个文件，避免“打开旧草稿改文字”时把仍要用的照片清掉。
    private func pruneExpired(now: Date = Date(), protecting itemId: UUID? = nil) {
        guard let files = try? FileManager.default.contentsOfDirectory(
            at: directoryURL,
            includingPropertiesForKeys: [.contentModificationDateKey],
            options: [.skipsHiddenFiles]
        ) else { return }
        let protected: Set<URL>
        if let itemId {
            protected = Set([fileURL(itemId: itemId), photoURL(itemId: itemId)].map(\.standardizedFileURL))
        } else {
            protected = []
        }
        let cutoff = now.addingTimeInterval(-Self.maxAge)
        for file in files {
            guard file.pathExtension == "json" || file.pathExtension == "jpg",
                  !protected.contains(file.standardizedFileURL),
                  let values = try? file.resourceValues(forKeys: [.contentModificationDateKey]),
                  let modified = values.contentModificationDate,
                  modified < cutoff else { continue }
            try? FileManager.default.removeItem(at: file)
        }
    }

    func remove(itemId: UUID) {
        try? FileManager.default.removeItem(at: fileURL(itemId: itemId))
        try? FileManager.default.removeItem(at: photoURL(itemId: itemId))
    }

    func clear() throws {
        guard FileManager.default.fileExists(atPath: directoryURL.path) else { return }
        try FileManager.default.removeItem(at: directoryURL)
    }

    func summaries() -> [DraftSummary] {
        pruneExpired()
        guard let files = try? FileManager.default.contentsOfDirectory(
            at: directoryURL,
            includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey],
            options: [.skipsHiddenFiles]
        ) else { return [] }
        return files
            .filter { $0.pathExtension == "json" }
            .compactMap { url -> DraftSummary? in
                guard let data = try? Data(contentsOf: url),
                      let draft = try? JSONDecoder().decode(CheckRecordDraft.self, from: data)
                else { return nil }
                let photoURL = self.photoURL(itemId: draft.itemId)
                let jsonSize = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? data.count
                let photoSize = (try? photoURL.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
                let modified = (try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate)
                    ?? .distantPast
                return DraftSummary(
                    itemId: draft.itemId,
                    itemTitle: draft.itemTitle,
                    result: draft.result,
                    note: draft.note,
                    updatedAt: modified,
                    byteCount: jsonSize + photoSize,
                    hasPhoto: draft.hasPhoto && FileManager.default.fileExists(atPath: photoURL.path)
                )
            }
            .sorted { $0.updatedAt > $1.updatedAt }
    }

    func totalBytes() -> Int {
        guard let files = try? FileManager.default.contentsOfDirectory(
            at: directoryURL,
            includingPropertiesForKeys: [.fileSizeKey],
            options: [.skipsHiddenFiles]
        ) else { return 0 }
        return files
            .filter { $0.pathExtension == "json" || $0.pathExtension == "jpg" }
            .reduce(0) { total, url in
                total + ((try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)
            }
    }
}
