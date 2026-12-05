import Foundation

// MARK: - GET /api/capabilities

struct Capabilities: Decodable, Equatable {
    let nodeRole: String
    let processing: Bool
    let modelWrite: Bool
    let tasks: Bool
    let taskReason: String
    /// cloud / 未初始化节点会返回 null；本切片不做写入，只用于展示与只读判定。
    let libraryId: UUID?
    let instanceId: UUID?
    let personalPrimaryId: UUID?
    let primaryEpoch: Int
    let personalRead: Bool
    let personalWrite: Bool
    let personalUpload: Bool
    let personalIntegrityOk: Bool
    let fieldChecks: Bool
    let fieldChecksRead: Bool
    let fieldChecksWrite: Bool
    let personalCloudReadEnabled: Bool
    let personalReadVersion: String?
    let personalMode: String
    let personalReason: String
    let libraryEpoch: Int?
    let kbRevision: Int?

    /// 本切片只读判定：节点为 cloud 或 personal_read 为 false 时禁读。
    var allowsRead: Bool {
        nodeRole != "cloud" && personalRead
    }

    /// 现场写入需要主实例、个人写、检查写与完整性同时成立。
    var allowsFieldWrite: Bool {
        nodeRole != "cloud" && personalRead && personalWrite && fieldChecksWrite && personalIntegrityOk
    }
}

// MARK: - GET /api/projects/default

struct ProjectSummary: Decodable, Equatable {
    let projectId: UUID
    let name: String
    let revision: Int
    let createdAt: String
    let updatedAt: String
    let archivedAt: String?
}

struct DefaultProjectResponse: Decodable, Equatable {
    let enabled: Bool
    let project: ProjectSummary?
    let personalReadVersion: String?

    var isInitialized: Bool {
        enabled && project != nil
    }
}

// MARK: - Checklist

struct PassEligibility: Decodable, Equatable {
    let allowed: Bool
    let reasons: [String]
    let label: String
}

struct CurrentCheck: Decodable, Equatable {
    let checkId: UUID
    let itemId: UUID?
    let recordKind: String?
    let result: String?
    let note: String?
    let checkedAt: String?
    let voided: Bool?
    let currentVersion: Bool?
}

struct ItemRef: Decodable, Equatable, Identifiable {
    let targetKind: String
    let targetId: String
    let bindingStatus: String?

    var id: String { "\(targetKind):\(targetId)" }
}

struct ChecklistItem: Decodable, Equatable, Identifiable {
    let itemId: UUID
    let title: String
    let methodText: String?
    let criteriaState: String?
    let position: Int
    let revision: Int
    let currentResult: String?
    let currentCheck: CurrentCheck?
    let criteriaSnapshotHash: String?
    let passEligibility: PassEligibility?
    let needsRecheck: Bool?
    /// 条目绑定的来源/附件等依据；详情接口才返回。
    let refs: [ItemRef]?

    var id: UUID { itemId }
}

/// 写操作回执。只取确认写入所需的状态，不解析 `response` 里的业务对象。
struct OperationReceipt: Decodable, Equatable {
    let operationId: String
    let scope: String?
    let responseStatus: Int?
}

struct ChecklistProgress: Decodable, Equatable {
    let total: Int
    let complete: Int
}

struct Checklist: Decodable, Equatable, Identifiable {
    let instanceId: UUID
    let projectId: UUID
    let title: String
    let space: String
    let stage: String
    let basisKbRevision: Int?
    let lifecycleState: String?
    let revision: Int
    let createdAt: String?
    let updatedAt: String?
    let archivedAt: String?
    let items: [ChecklistItem]
    /// 只出现在详情响应里。
    let state: String?
    /// 只出现在详情响应里。
    let progress: ChecklistProgress?

    var id: UUID { instanceId }

    var itemCount: Int {
        progress?.total ?? items.count
    }
}

struct ChecklistListResponse: Decodable, Equatable {
    let checklists: [Checklist]
    let total: Int
    let offset: Int
    let limit: Int
    let personalReadVersion: String?
}

struct ChecklistDetailResponse: Decodable, Equatable {
    let checklist: Checklist
    let personalReadVersion: String?
}

// MARK: - 追加核对记录（写协议）

/// 个人域写信封；编码器统一转 snake_case，UUID 编码为字符串。
struct MutationEnvelope<Changes: Encodable>: Encodable {
    let operationId: UUID
    let primaryEpoch: Int
    let baseRevision: Int
    let changes: Changes
}

struct CheckSubmission: Encodable, Equatable {
    let recordKind: String
    let result: String
    let measurements: [String]
    let note: String
    let attachmentRefs: [String]
    let criteriaSnapshotHash: String

    init(
        recordKind: String = "inspection",
        result: String,
        note: String,
        criteriaSnapshotHash: String,
        attachmentRefs: [String] = []
    ) {
        self.recordKind = recordKind
        self.result = result
        self.measurements = []
        self.note = note
        self.attachmentRefs = attachmentRefs
        self.criteriaSnapshotHash = criteriaSnapshotHash
    }
}

struct Attachment: Decodable, Equatable, Identifiable {
    let attachmentId: UUID
    let mediaType: String
    let originalName: String
    let byteSize: Int?
    let state: String?

    var id: UUID { attachmentId }
}

struct AttachmentUploadResponse: Decodable, Equatable {
    let attachment: Attachment
}

/// 写入回执只解码展示所需字段；未列出的响应字段由解码器忽略。
struct CheckEvent: Decodable, Equatable, Identifiable {
    let checkId: UUID
    let itemId: UUID?
    let itemRevision: Int
    let criteriaSnapshotHash: String?
    let operationId: UUID?
    let commitSeq: Int
    let recordKind: String
    let result: String?
    let note: String?
    let checkedAt: String?
    let createdAt: String?
    let supersedesCheckId: UUID?
    let voided: Bool?
    let currentVersion: Bool?

    var id: UUID { checkId }
}

struct AppendCheckResponse: Decodable, Equatable {
    let check: CheckEvent
    let item: ChecklistItem
    let checklist: Checklist
}

// MARK: - 错误体

struct ErrorBody: Decodable, Equatable {
    let detail: String?
    let code: String?
    let currentRevision: Int?
}
