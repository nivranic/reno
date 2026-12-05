import XCTest
@testable import Reno

/// 四份契约 fixture 的解码测试。
/// fixture 作为资源打进 RenoTests bundle（见 project.pbxproj 的 Resources phase）。
final class FixtureDecodingTests: XCTestCase {

    private var bundle: Bundle { Bundle(for: FixtureDecodingTests.self) }

    private var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func data(_ name: String) throws -> Data {
        let url = try XCTUnwrap(
            bundle.url(forResource: name, withExtension: "json"),
            "fixture \(name).json 未打进 RenoTests bundle"
        )
        return try Data(contentsOf: url)
    }

    // MARK: - capabilities

    func testDecodeCapabilities() throws {
        let value = try decoder.decode(Capabilities.self, from: data("capabilities"))

        XCTAssertEqual(value.nodeRole, "all")
        XCTAssertTrue(value.processing)
        XCTAssertTrue(value.personalRead)
        XCTAssertEqual(value.personalMode, "local")
        XCTAssertEqual(value.primaryEpoch, 1)
        XCTAssertEqual(value.kbRevision, 0)
        XCTAssertNil(value.personalReadVersion)
        XCTAssertEqual(
            value.libraryId,
            UUID(uuidString: "55555555-5555-4555-8555-555555555555")
        )
        XCTAssertTrue(value.allowsRead)
    }

    func testDecodeCloudCapabilitiesWithNullIDs() throws {
        // cloud / 未初始化节点：三个 id 为 null，library_epoch / kb_revision 可能缺省。
        let json = #"""
        {
          "node_role": "cloud",
          "processing": false,
          "model_write": false,
          "tasks": false,
          "task_reason": "云端节点",
          "library_id": null,
          "instance_id": null,
          "personal_primary_id": null,
          "primary_epoch": 0,
          "personal_read": false,
          "personal_write": false,
          "personal_upload": false,
          "personal_integrity_ok": false,
          "field_checks": false,
          "field_checks_read": false,
          "field_checks_write": false,
          "personal_cloud_read_enabled": true,
          "personal_read_version": null,
          "personal_mode": "disabled",
          "personal_reason": "云端个人镜像读取尚未启用"
        }
        """#
        let value = try decoder.decode(Capabilities.self, from: Data(json.utf8))

        XCTAssertNil(value.libraryId)
        XCTAssertNil(value.instanceId)
        XCTAssertNil(value.personalPrimaryId)
        XCTAssertNil(value.libraryEpoch)
        XCTAssertNil(value.kbRevision)
        XCTAssertFalse(value.allowsRead)
    }

    // MARK: - projects/default

    func testDecodeDefaultProject() throws {
        let value = try decoder.decode(DefaultProjectResponse.self, from: data("project-default"))

        XCTAssertTrue(value.enabled)
        XCTAssertTrue(value.isInitialized)
        let project = try XCTUnwrap(value.project)
        XCTAssertEqual(project.name, "我的装修")
        XCTAssertEqual(project.revision, 1)
        XCTAssertNil(project.archivedAt)
        XCTAssertEqual(
            project.projectId,
            UUID(uuidString: "11111111-1111-4111-8111-111111111111")
        )
    }

    // MARK: - checklists 列表

    func testDecodeChecklistList() throws {
        let value = try decoder.decode(ChecklistListResponse.self, from: data("checklists-list"))

        XCTAssertEqual(value.total, 1)
        XCTAssertEqual(value.offset, 0)
        XCTAssertEqual(value.limit, 30)
        XCTAssertEqual(value.checklists.count, 1)

        let checklist = try XCTUnwrap(value.checklists.first)
        XCTAssertEqual(checklist.title, "合同样例清单")
        XCTAssertEqual(checklist.space, "卫生间")
        XCTAssertEqual(checklist.stage, "泥瓦")
        XCTAssertEqual(checklist.basisKbRevision, 0)
        XCTAssertEqual(checklist.lifecycleState, "active")
        XCTAssertEqual(checklist.items.count, 1)
        // 列表响应没有 progress，回落到 items.count
        XCTAssertEqual(checklist.itemCount, 1)
        XCTAssertNil(checklist.progress)
        XCTAssertNil(checklist.state)

        let item = try XCTUnwrap(checklist.items.first)
        XCTAssertEqual(item.position, 0)
        XCTAssertEqual(item.criteriaState, "needs_verification")
        XCTAssertEqual(item.currentResult, "unable_to_verify")
        XCTAssertEqual(item.methodText, "目视并拍照记录")
        XCTAssertNil(item.currentCheck)
        XCTAssertEqual(item.passEligibility?.label, "待核实")
        XCTAssertEqual(item.passEligibility?.allowed, false)
        XCTAssertEqual(item.passEligibility?.reasons, ["需要明确判据和检查方法"])
    }

    // MARK: - checklists 详情

    func testDecodeChecklistDetail() throws {
        let value = try decoder.decode(ChecklistDetailResponse.self, from: data("checklist-detail"))

        let checklist = value.checklist
        XCTAssertEqual(checklist.state, "active")
        XCTAssertEqual(checklist.progress?.total, 1)
        XCTAssertEqual(checklist.progress?.complete, 0)
        XCTAssertEqual(checklist.itemCount, 1)

        let item = try XCTUnwrap(checklist.items.first)
        let check = try XCTUnwrap(item.currentCheck)
        XCTAssertEqual(item.refs?.first?.targetKind, "source")
        XCTAssertEqual(item.refs?.first?.targetId, "77777777-7777-4777-8777-777777777777")
        XCTAssertEqual(check.recordKind, "inspection")
        XCTAssertEqual(check.result, "unable_to_verify")
        XCTAssertEqual(check.note, "合同样例观察")
        XCTAssertEqual(check.currentVersion, true)
        XCTAssertEqual(check.voided, false)
        XCTAssertEqual(
            check.checkId,
            UUID(uuidString: "44444444-4444-4444-8444-444444444444")
        )
    }

    // MARK: - 未知字段与时间字段

    func testUnknownFieldsAreIgnored() throws {
        var object = try XCTUnwrap(
            try JSONSerialization.jsonObject(with: data("checklists-list")) as? [String: Any]
        )
        object["brand_new_field"] = ["nested": true]
        var checklist = try XCTUnwrap((object["checklists"] as? [[String: Any]])?.first)
        checklist["future_field"] = 42
        object["checklists"] = [checklist]

        let mutated = try JSONSerialization.data(withJSONObject: object)
        let value = try decoder.decode(ChecklistListResponse.self, from: mutated)
        XCTAssertEqual(value.checklists.count, 1)
    }

    func testTimestampsStayStrings() throws {
        // 带小数秒 + 偏移的时间也必须能解，因为字段类型是 String。
        let raw = try data("project-default")
        let text = String(decoding: raw, as: UTF8.self)
            .replacingOccurrences(of: "2026-12-01T10:00:00Z", with: "2026-12-01T10:00:00.123456+08:00")

        let value = try decoder.decode(
            DefaultProjectResponse.self,
            from: Data(text.utf8)
        )
        XCTAssertEqual(value.project?.createdAt, "2026-12-01T10:00:00.123456+08:00")
    }

    // MARK: - 契约错误

    func testInvalidUUIDFailsLoudly() throws {
        let raw = try data("project-default")
        let text = String(decoding: raw, as: UTF8.self)
            .replacingOccurrences(
                of: "11111111-1111-4111-8111-111111111111",
                with: "not-a-uuid"
            )

        XCTAssertThrowsError(
            try decoder.decode(DefaultProjectResponse.self, from: Data(text.utf8))
        ) { error in
            guard case DecodingError.dataCorrupted = error else {
                return XCTFail("期望 DecodingError.dataCorrupted，实际 \(error)")
            }
        }
    }

    // MARK: - 错误体

    func testDecodeErrorBody() throws {
        let json = #"""
        {"detail":"条目已修订，请保留观察并核对新版本","code":"REVISION_CONFLICT","current_revision":1,"personal_read_version":null}
        """#
        let value = try decoder.decode(ErrorBody.self, from: Data(json.utf8))
        XCTAssertEqual(value.code, "REVISION_CONFLICT")
        XCTAssertEqual(value.detail, "条目已修订，请保留观察并核对新版本")
        XCTAssertEqual(value.currentRevision, 1)
    }

    func testDecodeUnauthorizedErrorBody() throws {
        let json = #"{"detail":"unauthorized"}"#
        let value = try decoder.decode(ErrorBody.self, from: Data(json.utf8))
        XCTAssertEqual(value.detail, "unauthorized")
        XCTAssertNil(value.code)
        XCTAssertNil(value.currentRevision)
    }
}
