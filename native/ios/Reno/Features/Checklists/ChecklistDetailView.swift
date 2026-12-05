import PhotosUI
import SwiftUI
import UIKit

struct ChecklistDetailView: View {
    let instanceId: UUID

    @EnvironmentObject private var model: AppModel
    @State private var checklist: Checklist?
    @State private var errorMessage: String?
    @State private var loading = true
    @State private var recordingItem: ChecklistItem?

    var body: some View {
        Group {
            if loading {
                ProgressView("加载中…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage {
                VStack(spacing: 12) {
                    Text(errorMessage)
                        .multilineTextAlignment(.center)
                        .foregroundStyle(.red)
                        .accessibilityIdentifier("detail.error")
                    Button("重试") { Task { await load() } }
                        .buttonStyle(.bordered)
                }
                .padding()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let checklist {
                content(checklist)
            }
        }
        .navigationTitle("清单详情")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .sheet(item: $recordingItem) { item in
            CheckRecordSheet(item: item, instanceId: instanceId) {
                Task { await load() }
            }
        }
    }

    @ViewBuilder
    private func content(_ checklist: Checklist) -> some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text(checklist.title)
                        .font(.title3.bold())
                        .accessibilityIdentifier("detail.title")
                    Text("\(checklist.space) · \(checklist.stage)")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    if let progress = checklist.progress {
                        Text("已完成 \(progress.complete) / \(progress.total)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 4)
            }

            if !model.fieldWritable {
                Section {
                    Text("当前节点只读，不能追加现场记录。")
                        .font(.footnote)
                        .foregroundStyle(.orange)
                        .accessibilityIdentifier("detail.readonly")
                }
            }

            Section("条目（\(checklist.items.count)）") {
                if checklist.items.isEmpty {
                    Text("暂无条目")
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(checklist.items) { item in
                        itemRow(item)
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .accessibilityIdentifier("detail.list")
    }

    private func itemRow(_ item: ChecklistItem) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(item.title)
                    .font(.headline)
                    .accessibilityIdentifier("detail.item.\(item.itemId.uuidString.lowercased())")
                Spacer()
                if model.fieldWritable {
                    Button("记录") { recordingItem = item }
                        .font(.caption)
                        .accessibilityIdentifier("detail.record.\(item.itemId.uuidString.lowercased())")
                }
            }

            if let method = item.methodText, !method.isEmpty {
                Text(method)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            HStack(spacing: 6) {
                Text(item.currentResult ?? "无结果")
                    .font(.caption2)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Color.secondary.opacity(0.15), in: Capsule())

                if let label = item.passEligibility?.label {
                    Text(label)
                        .font(.caption2)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.orange.opacity(0.15), in: Capsule())
                }
            }

            if let note = item.currentCheck?.note, !note.isEmpty {
                Text(note)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .accessibilityIdentifier("detail.note.\(item.itemId.uuidString.lowercased())")
            }

            if let reasons = item.passEligibility?.reasons, !reasons.isEmpty {
                Text(reasons.joined(separator: "；"))
                    .font(.caption2)
                    .foregroundStyle(.orange)
            }
        }
        .padding(.vertical, 4)
    }

    private func load() async {
        loading = true
        errorMessage = nil
        do {
            checklist = try await model.loadDetail(instanceId: instanceId)
        } catch {
            errorMessage = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
        }
        loading = false
    }
}

private struct CheckRecordSheet: View {
    @State private var item: ChecklistItem
    let instanceId: UUID
    let onSaved: () -> Void

    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    init(item: ChecklistItem, instanceId: UUID, onSaved: @escaping () -> Void) {
        _item = State(initialValue: item)
        self.instanceId = instanceId
        self.onSaved = onSaved
    }

    @State private var result = "unable_to_verify"
    @State private var note = ""
    @State private var operationId = UUID()
    @State private var submitting = false
    @State private var refreshingItem = false
    @State private var blocked = false
    @State private var errorMessage: String?

    @State private var selectedPhoto: PhotosPickerItem?
    @State private var photoData: Data?
    @State private var photoLoading = false
    @State private var uploadingPhoto = false
    @State private var uploadedAttachmentId: String?
    @State private var photoError: String?
    @State private var showCamera = false
    @State private var draftLoaded = false
    @State private var photoNeedsSave = false

    /// 条目必须已绑定来源才可上传照片；没有 refs 的条目只保留文本记录。
    private var sourceId: String? {
        item.refs?.first(where: { $0.targetKind == "source" })?.targetId
    }

    private var resultOptions: [(value: String, label: String)] {
        var options: [(String, String)] = [
            ("unable_to_verify", "待核实"),
            ("fail", "不符合本项"),
            ("not_applicable", "不适用"),
        ]
        if item.passEligibility?.allowed == true {
            options.insert(("pass", item.passEligibility?.label ?? "符合本项"), at: 1)
        }
        return options
    }

    private var canSubmit: Bool {
        !submitting && !blocked && !photoLoading
            && !(result != "unable_to_verify" && note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("本项") {
                    Text(item.title)
                        .font(.headline)
                    if let method = item.methodText, !method.isEmpty {
                        Text("方法：\(method)")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    Text("条目版本 \(item.revision)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if let reasons = item.passEligibility?.reasons, !reasons.isEmpty {
                        Text(reasons.joined(separator: "；"))
                            .font(.caption)
                            .foregroundStyle(.orange)
                    }
                }

                Section("本次记录") {
                    Picker("结果", selection: $result) {
                        ForEach(resultOptions, id: \.value) { option in
                            Text(option.label).tag(option.value)
                        }
                    }
                    .accessibilityIdentifier("record.result")

                    TextEditor(text: $note)
                        .frame(minHeight: 90)
                        .accessibilityIdentifier("record.note")
                    Text("说明会随记录保存；非“待核实”结果需要填写说明。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if sourceId != nil {
                    Section("现场照片") {
                        Text("现场照片（可选）")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .accessibilityIdentifier("record.photo.section")

                        PhotosPicker(
                            selection: $selectedPhoto,
                            matching: .images,
                            photoLibrary: .shared()
                        ) {
                            Label(
                                photoData == nil ? "从相册选择照片" : "更换照片",
                                systemImage: "photo.on.rectangle"
                            )
                        }
                        .accessibilityIdentifier("record.photo.pick")
                        .disabled(submitting || uploadingPhoto || photoLoading)

                        if UIImagePickerController.isSourceTypeAvailable(.camera) {
                            Button {
                                showCamera = true
                            } label: {
                                Label(
                                    photoData == nil ? "拍照" : "重新拍照",
                                    systemImage: "camera"
                                )
                            }
                            .accessibilityIdentifier("record.photo.camera")
                            .disabled(submitting || uploadingPhoto || photoLoading)
                        }

                        if let photoData, let image = UIImage(data: photoData) {
                            Image(uiImage: image)
                                .resizable()
                                .scaledToFill()
                                .frame(maxWidth: .infinity)
                                .frame(height: 120)
                                .clipped()
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                                .accessibilityIdentifier("record.photo.preview")
                            Text("\(max(1, photoData.count / 1024)) KB")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                                .accessibilityIdentifier("record.photo.size")
                        }

                        if photoLoading {
                            ProgressView("读取照片…")
                        }
                        if uploadingPhoto {
                            ProgressView("上传照片…")
                                .accessibilityIdentifier("record.photo.uploading")
                        } else if let uploadedAttachmentId {
                            Label("照片已上传", systemImage: "checkmark.circle")
                                .font(.caption)
                                .foregroundStyle(.green)
                                .accessibilityIdentifier("record.photo.uploaded")
                            Text(String(uploadedAttachmentId.prefix(8)))
                                .font(.caption2.monospaced())
                                .foregroundStyle(.secondary)
                        }
                        if let photoError {
                            Text(photoError)
                                .font(.caption)
                                .foregroundStyle(.red)
                                .accessibilityIdentifier("record.photo.error")
                        }
                    }
                }

                if let errorMessage {
                    Section {
                        Text(errorMessage)
                            .foregroundStyle(.red)
                            .accessibilityIdentifier("record.error")
                        if blocked {
                            Button(refreshingItem ? "读取中…" : "重新读取最新版本") {
                                Task { await refreshItem() }
                            }
                            .disabled(refreshingItem || submitting)
                            .accessibilityIdentifier("record.refresh")
                        }
                    }
                }
            }
            .navigationTitle("追加核对记录")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") {
                        model.clearDraft(itemId: item.itemId)
                        dismiss()
                    }
                    .disabled(submitting || uploadingPhoto || photoLoading)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(submitting ? "提交中…" : "提交") {
                        Task { await submit() }
                    }
                    .disabled(!canSubmit)
                    .accessibilityIdentifier("record.submit")
                }
            }
            .interactiveDismissDisabled(submitting || uploadingPhoto || photoLoading)
            .onChange(of: result) { _, _ in
                operationId = UUID()
                persistDraft()
            }
            .onChange(of: note) { _, _ in
                operationId = UUID()
                persistDraft()
            }
            .onChange(of: selectedPhoto) { _, newValue in
                Task { await loadPhoto(newValue) }
            }
            .onAppear {
                restoreDraftIfNeeded()
                injectUITestPhotoIfNeeded()
            }
            .sheet(isPresented: $showCamera) {
                CameraPicker(
                    onImage: { image in
                        applyPickedImage(image)
                    },
                    onClose: { showCamera = false }
                )
            }
        }
    }

    private func restoreDraftIfNeeded() {
        guard !draftLoaded else { return }
        draftLoaded = true
        guard let (draft, photo) = model.loadDraft(itemId: item.itemId) else { return }
        result = draft.result
        note = draft.note
        if let photo {
            photoData = photo
            photoNeedsSave = false
        }
    }

    private func persistDraft() {
        guard draftLoaded else { return }
        model.saveDraft(
            itemId: item.itemId,
            itemTitle: item.title,
            result: result,
            note: note,
            hasPhoto: photoData != nil,
            photoData: photoNeedsSave ? photoData : nil
        )
        photoNeedsSave = false
    }

    /// UI 测试无法操作系统相册；只在 Debug 且显式开启时注入一张内存 JPEG，
    /// 用来覆盖“上传 → 提交带 attachment_refs”的路径，不写相册。
    private func injectUITestPhotoIfNeeded() {
#if DEBUG
        guard ProcessInfo.processInfo.environment["RENO_UI_TEST_PHOTO"] == "1",
              photoData == nil,
              sourceId != nil
        else { return }

        let renderer = UIGraphicsImageRenderer(size: CGSize(width: 32, height: 32))
        let image = renderer.image { context in
            UIColor.systemTeal.setFill()
            context.fill(CGRect(x: 0, y: 0, width: 32, height: 32))
        }
        photoData = image.jpegData(compressionQuality: 0.8)
        operationId = UUID()
        photoNeedsSave = true
        persistDraft()
#endif
    }

    private func applyPickedImage(_ image: UIImage) {
        guard let jpeg = image.jpegData(compressionQuality: 0.8) else {
            photoError = "照片无法转换为 JPEG"
            return
        }
        photoData = jpeg
        uploadedAttachmentId = nil
        photoError = nil
        operationId = UUID()
        photoNeedsSave = true
        persistDraft()
    }

    private func loadPhoto(_ pickerItem: PhotosPickerItem?) async {
        guard let pickerItem else { return }
        photoLoading = true
        photoData = nil
        uploadedAttachmentId = nil
        photoError = nil
        defer { photoLoading = false }

        do {
            guard let data = try await pickerItem.loadTransferable(type: Data.self) else {
                photoError = "无法读取所选照片"
                return
            }
            guard let image = UIImage(data: data) else {
                photoError = "所选照片无法解码"
                return
            }
            applyPickedImage(image)
        } catch {
            photoError = "读取照片失败：\(error.localizedDescription)"
        }
    }

    private func uploadPhotoIfNeeded() async throws -> [String] {
        if let uploadedAttachmentId {
            return [uploadedAttachmentId]
        }
        guard let sourceId, let photoData else { return [] }

        uploadingPhoto = true
        defer { uploadingPhoto = false }
        let attachment = try await model.uploadAttachment(
            sourceId: sourceId,
            data: photoData,
            filename: "photo.jpg",
            mediaType: "image/jpeg",
            operationId: UUID()
        )
        let id = attachment.attachmentId.uuidString.lowercased()
        uploadedAttachmentId = id
        return [id]
    }

    private func refreshItem() async {
        refreshingItem = true
        defer { refreshingItem = false }
        do {
            let checklist = try await model.loadDetail(instanceId: instanceId)
            guard let latest = checklist.items.first(where: { $0.itemId == item.itemId }) else {
                errorMessage = "清单里已找不到这个条目，请关闭本页重新打开详情。"
                blocked = true
                return
            }
            guard latest.criteriaSnapshotHash?.isEmpty == false else {
                errorMessage = "最新条目缺少判据哈希，暂时不能提交。"
                blocked = true
                return
            }
            item = latest
            operationId = UUID()
            blocked = false
            errorMessage = nil
        } catch {
            errorMessage = (error as? LocalizedError)?.errorDescription ?? "重新读取条目失败，请稍后重试。"
        }
    }

    private func submit() async {
        submitting = true
        errorMessage = nil
        photoError = nil
        defer { submitting = false }

        let trimmedNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        var queuedPhoto = false
        var uploadedPhoto = false

        do {
            // 先把照片和检查字段落盘，再开始上传：上传途中被杀也能在重启后补传。
            if uploadedAttachmentId == nil, let sourceId, let photoData {
                try model.queuePendingPhotoCheck(
                    item: item,
                    result: result,
                    note: trimmedNote,
                    operationId: operationId,
                    sourceId: sourceId,
                    photoData: photoData
                )
                queuedPhoto = true
            }

            let attachmentRefs = try await uploadPhotoIfNeeded()
            if queuedPhoto {
                uploadedPhoto = true
                if let uploadedAttachmentId {
                    try? model.recordUploadedAttachment(
                        operationId: operationId,
                        attachmentId: uploadedAttachmentId
                    )
                }
            }

            _ = try await model.appendCheck(
                item: item,
                result: result,
                note: trimmedNote,
                operationId: operationId,
                attachmentRefs: attachmentRefs
            )
            model.clearDraft(itemId: item.itemId)
            onSaved()
            dismiss()
        } catch {
            if queuedPhoto && !uploadedPhoto {
                if model.isRetryableWriteError(error) {
                    model.clearDraft(itemId: item.itemId)
                    onSaved()
                    dismiss()
                    return
                }
                // 非重试错误（例如 415）保留原来的“只报错、不排队”行为。
                model.discardPending(operationId: operationId)
                photoNeedsSave = photoData != nil
                persistDraft()
            }
            present(error)
        }
    }

    private func present(_ error: Error) {
        guard let apiError = error as? APIError else {
            errorMessage = (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
            return
        }

        switch apiError.code ?? "" {
        case "REVISION_CONFLICT":
            let revision = apiError.currentRevision.map { String($0) } ?? "未知"
            blocked = true
            errorMessage = "条目已更新到版本 \(revision)，请关闭本页重新打开清单详情后再提交；本次说明没有提交。"
        case "IDEMPOTENCY_KEY_REUSED":
            operationId = UUID()
            errorMessage = "该操作编号已被其他内容占用，已换新编号；请再提交一次。"
        case "OPERATION_IN_PROGRESS":
            errorMessage = "上一次提交仍在处理中，请稍后重试；重试会沿用同一编号。"
        case "REVISION_REQUIRED":
            blocked = true
            errorMessage = "客户端缺少条目版本（REVISION_REQUIRED），请关闭并重新打开表单。"
        case "READ_ONLY":
            blocked = true
            errorMessage = apiError.errorDescription ?? "当前节点只读，不能追加现场记录"
        default:
            var message = apiError.errorDescription ?? "提交失败，请稍后重试。"
            if model.isPending(operationId) {
                message += "\n记录已保存在本机发件箱，返回清单后可重试。"
            }
            errorMessage = message
        }
    }
}

/// 相机只在真实设备可用；模拟器上 `isSourceTypeAvailable(.camera)` 为 false，
/// 照片区域只显示相册入口。未在真机验证过相机权限和拍摄。
private struct CameraPicker: UIViewControllerRepresentable {
    let onImage: (UIImage) -> Void
    let onClose: () -> Void

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.cameraCaptureMode = .photo
        picker.mediaTypes = ["public.image"]
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ controller: UIImagePickerController, context: Context) {}

    func makeCoordinator() -> Coordinator {
        Coordinator(onImage: onImage, onClose: onClose)
    }

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        private let onImage: (UIImage) -> Void
        private let onClose: () -> Void

        init(onImage: @escaping (UIImage) -> Void, onClose: @escaping () -> Void) {
            self.onImage = onImage
            self.onClose = onClose
        }

        func imagePickerController(
            _ picker: UIImagePickerController,
            didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
        ) {
            if let image = info[.originalImage] as? UIImage {
                onImage(image)
            }
            onClose()
            picker.dismiss(animated: true)
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            onClose()
            picker.dismiss(animated: true)
        }
    }
}
