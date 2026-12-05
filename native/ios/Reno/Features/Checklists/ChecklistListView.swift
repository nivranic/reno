import SwiftUI

struct ChecklistListView: View {
    @EnvironmentObject private var model: AppModel
    @State private var showingOutbox = false
    @State private var showingDrafts = false
    @State private var confirmingClearDrafts = false
    @State private var draftNotice: String?

    var body: some View {
        content
            .navigationTitle(model.projectName.isEmpty ? "清单" : model.projectName)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Menu {
                        Button("查看本机草稿") {
                            showingDrafts = true
                        }
                        .accessibilityIdentifier("checklists.drafts")
                        Button("清空本机草稿", role: .destructive) {
                            confirmingClearDrafts = true
                        }
                        .accessibilityIdentifier("checklists.clearDrafts")
                    } label: {
                        Image(systemName: "ellipsis.circle")
                    }
                    .accessibilityIdentifier("checklists.more")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("连接设置") { model.disconnect() }
                        .accessibilityIdentifier("checklists.settings")
                }
            }
            .confirmationDialog(
                "删除所有未提交草稿？",
                isPresented: $confirmingClearDrafts,
                titleVisibility: .visible
            ) {
                Button("清空本机草稿", role: .destructive) {
                    model.discardAllDrafts()
                    draftNotice = model.draftUsageNotice()
                }
                Button("取消", role: .cancel) {}
            } message: {
                Text("会删除所有条目的未提交文字和草稿照片；已进入发件箱的记录不受影响。")
            }
            .navigationDestination(for: UUID.self) { instanceId in
                ChecklistDetailView(instanceId: instanceId)
            }
            .sheet(isPresented: $showingOutbox) {
                OutboxView(model: model)
            }
            .sheet(isPresented: $showingDrafts) {
                DraftListView(model: model)
            }
            .onAppear { draftNotice = model.draftUsageNotice() }
            .onChange(of: showingDrafts) { _, _ in
                draftNotice = model.draftUsageNotice()
            }
    }

    @ViewBuilder
    private var content: some View {
        VStack(spacing: 0) {
            if let notice = model.readOnlyNotice {
                Text(notice)
                    .font(.footnote)
                    .foregroundStyle(.orange)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal)
                    .padding(.top, 8)
            }

            if let notice = draftNotice {
                HStack(spacing: 8) {
                    Label(notice, systemImage: "doc.text")
                        .accessibilityIdentifier("checklists.draftNotice")
                    Spacer()
                    Button("查看") { showingDrafts = true }
                        .buttonStyle(.bordered)
                }
                .font(.footnote)
                .foregroundStyle(.orange)
                .padding(.horizontal)
                .padding(.top, 8)
            }

            if model.pendingCount > 0 {
                HStack(spacing: 8) {
                    Label(
                        model.pendingPhotoCount > 0
                            ? "\(model.pendingCount) 条记录待发送（含照片）"
                            : "\(model.pendingCount) 条记录待发送",
                        systemImage: "tray.and.arrow.up"
                    )
                        .accessibilityIdentifier("checklists.pending")
                    Spacer()
                    Button("查看") { showingOutbox = true }
                        .buttonStyle(.bordered)
                        .accessibilityIdentifier("checklists.pendingReview")
                    Button("重试") {
                        Task {
                            await model.flushPending()
                            await model.reload()
                        }
                    }
                    .buttonStyle(.bordered)
                    .accessibilityIdentifier("checklists.pendingRetry")
                }
                .font(.footnote)
                .padding(.horizontal)
                .padding(.top, 8)
            }

            if model.failedCount > 0 {
                HStack(spacing: 8) {
                    Label("\(model.failedCount) 条记录发送失败", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.red)
                        .accessibilityIdentifier("checklists.failed")
                    Spacer()
                    Button("查看") { showingOutbox = true }
                        .buttonStyle(.bordered)
                        .accessibilityIdentifier("checklists.failedReview")
                }
                .font(.footnote)
                .padding(.horizontal)
                .padding(.top, 8)
            }

            switch model.listState {
            case .idle, .loading:
                ProgressView("加载中…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .accessibilityIdentifier("checklists.loading")

            case .empty:
                ContentUnavailableView(
                    "没有清单",
                    systemImage: "tray",
                    description: Text("默认项目里还没有清单。")
                )
                .accessibilityIdentifier("checklists.empty")

            case .failed(let message):
                VStack(spacing: 12) {
                    Text(message)
                        .multilineTextAlignment(.center)
                        .foregroundStyle(.red)
                        .accessibilityIdentifier("checklists.error")
                    Button("重试") {
                        Task { await model.reload() }
                    }
                    .buttonStyle(.bordered)
                    .accessibilityIdentifier("checklists.retry")
                }
                .padding()
                .frame(maxWidth: .infinity, maxHeight: .infinity)

            case .loaded:
                List(model.checklists) { checklist in
                    NavigationLink(value: checklist.instanceId) {
                        row(checklist)
                    }
                    .accessibilityIdentifier("checklist.row.\(checklist.instanceId.uuidString.lowercased())")
                }
                .listStyle(.plain)
                .accessibilityIdentifier("checklists.list")
            }
        }
    }

    private func row(_ checklist: Checklist) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(checklist.title)
                .font(.headline)
            HStack(spacing: 8) {
                Text(checklist.space)
                Text("·")
                Text(checklist.stage)
                Text("·")
                Text("\(checklist.itemCount) 项")
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
        .padding(.vertical, 4)
    }
}

/// 发件箱明细：显示本机保留的记录和失败原因，允许逐条删除。
struct OutboxView: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var confirmingClearFailed = false
    @State private var receiptMessages: [UUID: String] = [:]
    @State private var receiptConfirmed: Set<UUID> = []
    @State private var checkingReceipt: UUID?

    var body: some View {
        NavigationStack {
            List {
                if model.failedCount > 0 {
                    Section {
                        Button("重试 \(model.failedCount) 条失败项") {
                            Task { await model.retryFailedPending() }
                        }
                        .accessibilityIdentifier("outbox.retryFailed")
                    } footer: {
                        Text("只重试当前服务器/项目的失败记录；仍不可重试的错误会再次保留。")
                    }
                }
                if model.pendingItems.isEmpty {
                    ContentUnavailableView("发件箱是空的", systemImage: "tray")
                } else {
                    ForEach(model.pendingItems) { item in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.note.isEmpty ? "（无说明）" : item.note)
                                .font(.body)
                            Text(item.result)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            if item.needsAttachmentUpload == true {
                                Label("含照片，重试时先上传", systemImage: "photo")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            if let error = item.lastError {
                                Text(error)
                                    .font(.caption)
                                    .foregroundStyle(.red)
                            }
                            if let message = receiptMessages[item.operationId] {
                                Text(message)
                                    .font(.caption)
                                    .foregroundStyle(
                                        receiptConfirmed.contains(item.operationId) ? Color.green : Color.secondary
                                    )
                                    .accessibilityIdentifier("outbox.receiptResult.\(item.operationId.uuidString.lowercased())")
                                if receiptConfirmed.contains(item.operationId) {
                                    Button("删除本机记录") {
                                        model.discardPending(item.operationId)
                                    }
                                    .font(.caption)
                                    .buttonStyle(.borderless)
                                    .accessibilityIdentifier("outbox.removeConfirmed.\(item.operationId.uuidString.lowercased())")
                                }
                            } else {
                                Button(checkingReceipt == item.operationId ? "查询中…" : "查询回执") {
                                    Task { await queryReceipt(item) }
                                }
                                .font(.caption)
                                .buttonStyle(.borderless)
                                .disabled(checkingReceipt != nil)
                                .accessibilityIdentifier("outbox.receipt.\(item.operationId.uuidString.lowercased())")
                            }
                        }
                        .padding(.vertical, 2)
                        .accessibilityIdentifier("outbox.item.\(item.operationId.uuidString.lowercased())")
                        .swipeActions {
                            Button("删除", role: .destructive) {
                                model.discardPending(item.operationId)
                            }
                        }
                    }
                }
            }
            .confirmationDialog(
                "删除全部失败项？",
                isPresented: $confirmingClearFailed,
                titleVisibility: .visible
            ) {
                Button("删除 \(model.failedCount) 条失败记录", role: .destructive) {
                    model.discardFailedPending()
                }
                Button("取消", role: .cancel) {}
            } message: {
                Text("只删除发送失败的记录，不会重发；待发送记录和其他服务器/项目的记录会保留。")
            }
            .navigationTitle("待发送记录")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if model.failedCount > 0 {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("清空失败项") { confirmingClearFailed = true }
                            .accessibilityIdentifier("outbox.clearFailed")
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("关闭") { dismiss() }
                        .accessibilityIdentifier("outbox.close")
                }
            }
        }
    }

    private func queryReceipt(_ item: PendingCheck) async {
        checkingReceipt = item.operationId
        defer { checkingReceipt = nil }
        do {
            let receipt = try await model.operationReceipt(operationId: item.operationId)
            let status = receipt.responseStatus.map { "HTTP \($0)" } ?? "已记录"
            receiptMessages[item.operationId] = "服务器已有回执（\(status)），本机记录可以删除。"
            receiptConfirmed.insert(item.operationId)
        } catch let error as APIError where error.status == 404 {
            receiptMessages[item.operationId] = "尚未查到回执；可能还在发送，稍后再查。"
        } catch {
            receiptMessages[item.operationId] =
                (error as? LocalizedError)?.errorDescription ?? "查询回执失败，请稍后重试。"
        }
    }
}

/// 本机未提交草稿：只显示说明摘要、结果、时间和占用，可逐条删除。
private struct DraftListView: View {
    let model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var drafts: [DraftSummary] = []

    var body: some View {
        NavigationStack {
            List {
                if drafts.isEmpty {
                    ContentUnavailableView("没有未提交草稿", systemImage: "doc.text")
                        .accessibilityIdentifier("drafts.empty")
                } else {
                    Section {
                        ForEach(drafts) { draft in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(draft.itemTitle.flatMap { $0.isEmpty ? nil : $0 } ?? "未命名条目")
                                    .font(.headline)
                                    .lineLimit(1)
                                Text(draft.note.isEmpty ? "（无说明）" : draft.note)
                                    .font(.body)
                                    .lineLimit(2)
                                HStack(spacing: 8) {
                                    Text(draft.result)
                                    Text(formatBytes(draft.byteCount))
                                    if draft.hasPhoto {
                                        Label("含照片", systemImage: "photo")
                                    }
                                    Spacer()
                                    Text(draft.updatedAt.formatted(date: .abbreviated, time: .shortened))
                                }
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            }
                            .padding(.vertical, 2)
                            .accessibilityIdentifier("drafts.item.\(draft.itemId.uuidString.lowercased())")
                            .swipeActions {
                                Button("删除", role: .destructive) {
                                    model.discardDraft(itemId: draft.itemId)
                                    reload()
                                }
                            }
                        }
                    } footer: {
                        Text("共 \(drafts.count) 条，占用 \(formatBytes(drafts.reduce(0) { $0 + $1.byteCount }))；删除草稿不会影响发件箱。")
                    }
                }
            }
            .navigationTitle("本机草稿")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("关闭") { dismiss() }
                        .accessibilityIdentifier("drafts.close")
                }
            }
            .task { reload() }
        }
    }

    private func reload() {
        drafts = model.draftSummaries()
    }

    private func formatBytes(_ count: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(count), countStyle: .file)
    }
}
