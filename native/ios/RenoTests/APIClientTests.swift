import XCTest
@testable import Reno

/// 拦截 URLSession 的桩，不访问真实网络。
final class StubURLProtocol: URLProtocol {
    nonisolated(unsafe) static var handler: ((URLRequest) throws -> (HTTPURLResponse, Data))?
    nonisolated(unsafe) static var captured: [URLRequest] = []

    static func reset() {
        handler = nil
        captured = []
    }

    override class func canInit(with request: URLRequest) -> Bool { true }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.captured.append(request)
        guard let handler = Self.handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.unknown))
            return
        }
        do {
            let (response, data) = try handler(request)
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}

final class APIClientTests: XCTestCase {

    private var session: URLSession!

    override func setUp() {
        super.setUp()
        StubURLProtocol.reset()
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubURLProtocol.self]
        session = URLSession(configuration: configuration)
    }

    override func tearDown() {
        StubURLProtocol.reset()
        session = nil
        super.tearDown()
    }

    // MARK: - 工具

    private var baseURL: URL { URL(string: "http://127.0.0.1:8765")! }

    private func respond(status: Int, json: String) {
        StubURLProtocol.handler = { request in
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: status,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            return (response, Data(json.utf8))
        }
    }

    private func fixture(_ name: String) throws -> String {
        let bundle = Bundle(for: APIClientTests.self)
        let url = try XCTUnwrap(bundle.url(forResource: name, withExtension: "json"))
        return try String(contentsOf: url, encoding: .utf8)
    }

    // MARK: - URL 拼接

    func testCapabilitiesURL() throws {
        let client = APIClient(baseURL: baseURL, session: session)
        let request = try client.makeRequest(path: "/api/capabilities")
        XCTAssertEqual(request.url?.absoluteString, "http://127.0.0.1:8765/api/capabilities")
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Accept"), "application/json")
        XCTAssertEqual(request.timeoutInterval, 15)
    }

    func testOperationReceiptDecodesStatusAndScope() async throws {
        let operationId = UUID(uuidString: "abababab-abab-4bab-8bab-abababababab")!
        StubURLProtocol.handler = { request in
            XCTAssertEqual(
                request.url?.absoluteString,
                "http://127.0.0.1:8765/api/operations/abababab-abab-4bab-8bab-abababababab"
            )
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 200,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            let body = #"{"operation_id":"abababab-abab-4bab-8bab-abababababab","scope":"checklist-item:checks","response_status":201,"response":{}}"#
            return (response, Data(body.utf8))
        }
        let client = APIClient(baseURL: baseURL, session: session)

        let receipt = try await client.operationReceipt(operationId: operationId)

        XCTAssertEqual(receipt.operationId, operationId.uuidString.lowercased())
        XCTAssertEqual(receipt.scope, "checklist-item:checks")
        XCTAssertEqual(receipt.responseStatus, 201)
    }

    func testDefaultProjectURL() throws {
        let client = APIClient(baseURL: baseURL, session: session)
        let request = try client.makeRequest(path: "/api/projects/default")
        XCTAssertEqual(request.url?.absoluteString, "http://127.0.0.1:8765/api/projects/default")
    }

    func testChecklistsURLHasOffsetAndLimit() throws {
        let client = APIClient(baseURL: baseURL, session: session)
        let projectId = UUID(uuidString: "11111111-1111-4111-8111-111111111111")!
        let request = try client.makeRequest(
            path: "/api/projects/\(projectId.uuidString.lowercased())/checklists",
            query: [
                URLQueryItem(name: "offset", value: "0"),
                URLQueryItem(name: "limit", value: "30"),
            ]
        )

        let components = try XCTUnwrap(URLComponents(url: try XCTUnwrap(request.url), resolvingAgainstBaseURL: false))
        XCTAssertEqual(
            components.path,
            "/api/projects/11111111-1111-4111-8111-111111111111/checklists"
        )
        let items = try XCTUnwrap(components.queryItems)
        XCTAssertEqual(items.first(where: { $0.name == "offset" })?.value, "0")
        XCTAssertEqual(items.first(where: { $0.name == "limit" })?.value, "30")
    }

    func testBaseURLWithTrailingSlashDoesNotDoubleSlash() throws {
        let client = APIClient(baseURL: URL(string: "http://127.0.0.1:8765/")!, session: session)
        let request = try client.makeRequest(path: "/api/capabilities")
        XCTAssertEqual(request.url?.absoluteString, "http://127.0.0.1:8765/api/capabilities")
    }

    func testBaseURLWithPathPrefixIsPreserved() throws {
        let client = APIClient(baseURL: URL(string: "http://192.168.2.46:8765/reno")!, session: session)
        let request = try client.makeRequest(path: "/api/capabilities")
        XCTAssertEqual(request.url?.absoluteString, "http://192.168.2.46:8765/reno/api/capabilities")
    }

    // MARK: - 令牌头

    func testTokenHeaderPresentWhenTokenIsSet() throws {
        let client = APIClient(baseURL: baseURL, token: "s3cret", session: session)
        let request = try client.makeRequest(path: "/api/capabilities")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Reno-Token"), "s3cret")
    }

    func testTokenHeaderAbsentWhenTokenIsEmpty() throws {
        let client = APIClient(baseURL: baseURL, token: "", session: session)
        let request = try client.makeRequest(path: "/api/capabilities")
        XCTAssertNil(request.value(forHTTPHeaderField: "X-Reno-Token"))
    }

    func testTokenNeverAppearsInURL() throws {
        let client = APIClient(baseURL: baseURL, token: "s3cret", session: session)
        let request = try client.makeRequest(path: "/api/capabilities")
        let url = try XCTUnwrap(request.url?.absoluteString)
        XCTAssertFalse(url.contains("s3cret"))
        XCTAssertFalse(url.contains("token"))
    }

    // MARK: - base URL 规整

    func testNormalizedBaseURLAcceptsHostPort() {
        XCTAssertEqual(
            APIClient.normalizedBaseURL(from: "192.168.2.46:8765")?.absoluteString,
            "http://192.168.2.46:8765"
        )
    }

    func testNormalizedBaseURLKeepsHTTPS() {
        XCTAssertEqual(
            APIClient.normalizedBaseURL(from: "https://reno.example")?.absoluteString,
            "https://reno.example"
        )
    }

    func testNormalizedBaseURLRejectsGarbage() {
        XCTAssertNil(APIClient.normalizedBaseURL(from: ""))
        XCTAssertNil(APIClient.normalizedBaseURL(from: "   "))
        XCTAssertNil(APIClient.normalizedBaseURL(from: "ftp://host"))
    }

    // MARK: - 成功解码

    func testCapabilitiesSuccess() async throws {
        respond(status: 200, json: try fixture("capabilities"))
        let client = APIClient(baseURL: baseURL, session: session)
        let value = try await client.capabilities()
        XCTAssertEqual(value.nodeRole, "all")
        XCTAssertTrue(value.allowsRead)
        XCTAssertEqual(StubURLProtocol.captured.count, 1)
    }

    func testChecklistDetailSuccess() async throws {
        respond(status: 200, json: try fixture("checklist-detail"))
        let client = APIClient(baseURL: baseURL, session: session)
        let value = try await client.checklist(
            instanceId: UUID(uuidString: "22222222-2222-4222-8222-222222222222")!
        )
        XCTAssertEqual(value.checklist.items.count, 1)
        XCTAssertEqual(value.checklist.progress?.complete, 0)
    }

    // MARK: - 错误映射

    func testUnauthorizedMapsTo401() async {
        respond(status: 401, json: #"{"detail":"unauthorized"}"#)
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.capabilities()
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 401)
            XCTAssertEqual(error.errorDescription, "令牌无效或未填写")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    func testForbiddenCarriesDetail() async {
        respond(status: 403, json: #"{"detail":"当前节点只读"}"#)
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.capabilities()
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 403)
            XCTAssertEqual(error.errorDescription, "当前节点只读")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    func testNotFoundCarriesDetail() async {
        respond(status: 404, json: #"{"detail":"清单不存在"}"#)
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.checklist(instanceId: UUID())
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 404)
            XCTAssertEqual(error.errorDescription, "清单不存在")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    func testRevisionConflictKeepsDetail() async {
        respond(
            status: 409,
            json: #"{"detail":"条目已修订，请保留观察并核对新版本","code":"REVISION_CONFLICT","current_revision":1}"#
        )
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.capabilities()
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 409)
            XCTAssertEqual(error.errorDescription, "条目已修订，请保留观察并核对新版本")
            XCTAssertEqual(error.currentRevision, 1)
            if case .http(_, _, let code, _) = error {
                XCTAssertEqual(code, "REVISION_CONFLICT")
            } else {
                XCTFail("期望 .http")
            }
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    func testTransportErrorIsMapped() async {
        StubURLProtocol.handler = { _ in
            throw URLError(.cannotConnectToHost)
        }
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.capabilities()
            XCTFail("应当抛错")
        } catch let error as APIError {
            guard case .transport(let urlError) = error else {
                return XCTFail("期望 .transport，实际 \(error)")
            }
            XCTAssertEqual(urlError.code, .cannotConnectToHost)
            XCTAssertNil(error.status)
            XCTAssertTrue(error.errorDescription?.contains("本地网络") == true, "连接失败应提示本地网络权限")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    func testMalformedPayloadIsDecodingError() async {
        respond(status: 200, json: #"{"node_role":"all"}"#)
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.capabilities()
            XCTFail("应当抛错")
        } catch let error as APIError {
            guard case .decoding = error else {
                return XCTFail("期望 .decoding，实际 \(error)")
            }
            XCTAssertTrue(error.errorDescription?.hasPrefix("响应解析失败") == true)
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    func testNonJSONErrorBodyStillYieldsStatus() async {
        respond(status: 503, json: "upstream unavailable")
        let client = APIClient(baseURL: baseURL, session: session)

        do {
            _ = try await client.capabilities()
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 503)
            XCTAssertEqual(error.errorDescription, "服务端返回 HTTP 503")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }

    // MARK: - 追加核对记录

    private func appendCheckResponse(itemId: UUID, checklistId: UUID) throws -> Data {
        let fixtureData = try XCTUnwrap(
            Bundle(for: APIClientTests.self).url(forResource: "checklists-list", withExtension: "json")
        )
        let fixtureObject = try JSONSerialization.jsonObject(with: Data(contentsOf: fixtureData))
        let root = try XCTUnwrap(fixtureObject as? [String: Any])
        let checklist = try XCTUnwrap((root["checklists"] as? [[String: Any]])?.first)
        let item = try XCTUnwrap((checklist["items"] as? [[String: Any]])?.first)
        XCTAssertEqual(item["item_id"] as? String, itemId.uuidString.lowercased())

        let check: [String: Any] = [
            "check_id": "99999999-9999-4999-8999-999999999999",
            "item_id": itemId.uuidString.lowercased(),
            "item_revision": 1,
            "commit_seq": 2,
            "record_kind": "inspection",
            "result": "unable_to_verify",
            "note": "现场观察",
            "checked_at": "2026-12-02T10:00:00Z",
            "created_at": "2026-12-02T10:00:00Z",
        ]
        return try JSONSerialization.data(withJSONObject: [
            "check": check,
            "item": item,
            "checklist": checklist,
            "operation_id": "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        ])
    }

    /// URLSession 可能把 httpBody 转成 httpBodyStream 再交给 URLProtocol。
    private func bodyData(from request: URLRequest) throws -> Data {
        if let body = request.httpBody {
            return body
        }
        let stream = try XCTUnwrap(request.httpBodyStream, "请求没有 body 或 body stream")
        stream.open()
        defer { stream.close() }

        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while true {
            let read = stream.read(&buffer, maxLength: buffer.count)
            if read <= 0 { break }
            data.append(buffer, count: read)
        }
        return data
    }

    func testAppendCheckEncodesSnakeCaseEnvelopeAndDecodesReceipt() async throws {
        let itemId = UUID(uuidString: "33333333-3333-4333-8333-333333333333")!
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        let client = APIClient(baseURL: baseURL, token: "secret-token", session: session)
        var captured: URLRequest?

        let responseData = try appendCheckResponse(itemId: itemId, checklistId: UUID())
        StubURLProtocol.handler = { request in
            captured = request
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 201,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            return (response, responseData)
        }

        let envelope = MutationEnvelope(
            operationId: operationId,
            primaryEpoch: 7,
            baseRevision: 3,
            changes: CheckSubmission(
                result: "unable_to_verify",
                note: "现场观察",
                criteriaSnapshotHash: "hash"
            )
        )
        let receipt = try await client.appendCheck(itemId: itemId, envelope: envelope)

        let request = try XCTUnwrap(captured)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/checklist-items/33333333-3333-4333-8333-333333333333/checks")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Reno-Token"), "secret-token")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Accept"), "application/json")

        let bodyData = try bodyData(from: request)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: bodyData) as? [String: Any])
        XCTAssertEqual(UUID(uuidString: body["operation_id"] as? String ?? ""), operationId)
        XCTAssertEqual(body["primary_epoch"] as? Int, 7)
        XCTAssertEqual(body["base_revision"] as? Int, 3)
        let changes = try XCTUnwrap(body["changes"] as? [String: Any])
        XCTAssertEqual(changes["record_kind"] as? String, "inspection")
        XCTAssertEqual(changes["result"] as? String, "unable_to_verify")
        XCTAssertEqual(changes["note"] as? String, "现场观察")
        XCTAssertEqual(changes["criteria_snapshot_hash"] as? String, "hash")
        XCTAssertNotNil(changes["measurements"])
        XCTAssertNotNil(changes["attachment_refs"])

        XCTAssertEqual(receipt.check.itemId, itemId)
        XCTAssertEqual(receipt.check.commitSeq, 2)
        XCTAssertEqual(receipt.item.itemId, itemId)
        XCTAssertEqual(receipt.checklist.instanceId, UUID(uuidString: "22222222-2222-4222-8222-222222222222"))
    }

    func testUploadAttachmentBuildsMultipartAndDecodesReceipt() async throws {
        let client = APIClient(baseURL: baseURL, token: "secret-token", session: session)
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        let photo = Data([0xFF, 0xD8, 0xFF, 0xD9])
        var captured: URLRequest?

        let responseData = Data(#"{"attachment":{"attachment_id":"66666666-6666-4666-8666-666666666666","media_type":"image/jpeg","original_name":"photo.jpg","byte_size":4,"state":"ready"}}"#.utf8)
        StubURLProtocol.handler = { request in
            captured = request
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 201,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            return (response, responseData)
        }

        let receipt = try await client.uploadAttachment(
            sourceId: "77777777-7777-4777-8777-777777777777",
            data: photo,
            filename: "photo.jpg",
            mediaType: "image/jpeg",
            operationId: operationId,
            primaryEpoch: 3
        )

        let request = try XCTUnwrap(captured)
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.path, "/api/sources/77777777-7777-4777-8777-777777777777/attachments")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Reno-Token"), "secret-token")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Operation-Id"), operationId.uuidString.lowercased())
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Primary-Epoch"), "3")
        let contentType = try XCTUnwrap(request.value(forHTTPHeaderField: "Content-Type"))
        XCTAssertTrue(contentType.hasPrefix("multipart/form-data; boundary="))

        let bodyData = try bodyData(from: request)
        let body = String(decoding: bodyData, as: UTF8.self)
        XCTAssertTrue(body.contains("name=\"file\""))
        XCTAssertTrue(body.contains("filename=\"photo.jpg\""))
        XCTAssertTrue(body.contains("Content-Type: image/jpeg"))
        XCTAssertTrue(bodyData.contains(photo))

        XCTAssertEqual(receipt.attachment.attachmentId, UUID(uuidString: "66666666-6666-4666-8666-666666666666"))
        XCTAssertEqual(receipt.attachment.mediaType, "image/jpeg")
        XCTAssertEqual(receipt.attachment.originalName, "photo.jpg")
        XCTAssertEqual(receipt.attachment.state, "ready")
    }

    func testAppendCheckMapsRevisionConflictWithoutRetrying() async {
        let itemId = UUID(uuidString: "33333333-3333-4333-8333-333333333333")!
        let client = APIClient(baseURL: baseURL, session: session)
        respond(
            status: 409,
            json: #"{"detail":"条目已修订，请保留观察并核对新版本","code":"REVISION_CONFLICT","current_revision":1}"#
        )

        do {
            _ = try await client.appendCheck(itemId: itemId, envelope: MutationEnvelope(
                operationId: UUID(),
                primaryEpoch: 1,
                baseRevision: 0,
                changes: CheckSubmission(result: "unable_to_verify", note: "旧版本", criteriaSnapshotHash: "hash")
            ))
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 409)
            XCTAssertEqual(error.currentRevision, 1)
            XCTAssertEqual(error.code, "REVISION_CONFLICT")
            XCTAssertEqual(error.errorDescription, "条目已修订，请保留观察并核对新版本")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
        XCTAssertEqual(StubURLProtocol.captured.count, 1, "409 不应自动重试")
    }

    func testAppendCheckMapsMissingBaseRevision() async {
        let itemId = UUID(uuidString: "33333333-3333-4333-8333-333333333333")!
        let client = APIClient(baseURL: baseURL, session: session)
        respond(status: 428, json: #"{"detail":"必须提供条目版本","code":"REVISION_REQUIRED"}"#)

        do {
            _ = try await client.appendCheck(itemId: itemId, envelope: MutationEnvelope(
                operationId: UUID(),
                primaryEpoch: 1,
                baseRevision: 1,
                changes: CheckSubmission(result: "unable_to_verify", note: "", criteriaSnapshotHash: "hash")
            ))
            XCTFail("应当抛错")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 428)
            XCTAssertEqual(error.errorDescription, "必须提供条目版本")
        } catch {
            XCTFail("期望 APIError，实际 \(error)")
        }
    }
}

// MARK: - AppModel 状态与令牌清理

/// 内存令牌存储，避免 AppModel 测试碰真实 Keychain。
private final class MemoryTokenStore: TokenStoring {
    var token: String?

    init(token: String? = nil) {
        self.token = token
    }

    func readToken() -> String? { token }

    @discardableResult
    func saveToken(_ token: String?) -> Bool {
        self.token = token?.trimmingCharacters(in: .whitespacesAndNewlines)
        return true
    }

    @discardableResult
    func deleteToken() -> Bool {
        token = nil
        return true
    }
}

final class MemoryPendingCheckStore: PendingCheckStoring {
    var checks: [PendingCheck] = []

    func load() -> [PendingCheck] { checks }
    func save(_ checks: [PendingCheck]) throws { self.checks = checks }
    func clear() throws { checks = [] }
}

final class MemoryPendingPhotoStore: PendingPhotoStoring {
    var files: [UUID: Data] = [:]
    var totalBytesOverride: Int?

    func save(_ data: Data, operationId: UUID) throws {
        files[operationId] = data
    }

    func load(operationId: UUID) -> Data? {
        files[operationId]
    }

    func remove(operationId: UUID) {
        files.removeValue(forKey: operationId)
    }

    func clear() throws {
        files.removeAll()
    }

    func totalBytes() -> Int {
        totalBytesOverride ?? files.values.reduce(0) { $0 + $1.count }
    }
}

final class PendingPhotoStoreTests: XCTestCase {

    func testRoundTripKeepsDataPerOperation() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-photos-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = PendingPhotoStore(directoryURL: directory)
        let first = UUID()
        let second = UUID()
        let bytes = Data([0xFF, 0xD8, 0xFF, 0xD9])

        try store.save(bytes, operationId: first)
        try store.save(Data([1, 2, 3]), operationId: second)

        XCTAssertEqual(store.load(operationId: first), bytes)
        XCTAssertEqual(store.load(operationId: second), Data([1, 2, 3]))
        XCTAssertEqual(store.totalBytes(), bytes.count + 3)
        XCTAssertNil(store.load(operationId: UUID()))

        store.remove(operationId: first)
        XCTAssertNil(store.load(operationId: first))
        XCTAssertEqual(store.load(operationId: second), Data([1, 2, 3]))
        XCTAssertEqual(store.totalBytes(), 3)

        try store.clear()
        XCTAssertNil(store.load(operationId: second))
        XCTAssertEqual(store.totalBytes(), 0)
    }
}

final class CheckRecordDraftStoreTests: XCTestCase {

    func testRoundTripTextAndPhotoUpdatesAndRemoval() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-drafts-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CheckRecordDraftStore(directoryURL: directory)
        let itemId = UUID()
        let photo = Data([0xFF, 0xD8, 0xFF, 0xD9])
        var draft = CheckRecordDraft(
            itemId: itemId,
            baseURL: "http://127.0.0.1:8765",
            projectId: "11111111-1111-4111-8111-111111111111",
            result: "unable_to_verify",
            note: "未提交草稿",
            hasPhoto: true
        )

        try store.save(draft, photoData: photo)
        XCTAssertEqual(store.load(itemId: itemId), draft)
        XCTAssertEqual(store.loadPhoto(itemId: itemId), photo)

        // 文字更新时只传 nil，已有照片应保留。
        draft.note = "更新后的草稿"
        try store.save(draft, photoData: nil)
        XCTAssertEqual(store.load(itemId: itemId)?.note, "更新后的草稿")
        XCTAssertEqual(store.loadPhoto(itemId: itemId), photo)

        draft.hasPhoto = false
        try store.save(draft, photoData: nil)
        XCTAssertNil(store.loadPhoto(itemId: itemId))
        XCTAssertEqual(store.load(itemId: itemId)?.hasPhoto, false)

        store.remove(itemId: itemId)
        XCTAssertNil(store.load(itemId: itemId))
        XCTAssertNil(store.loadPhoto(itemId: itemId))
    }

    @MainActor
    func testDiscardAllDraftsRemovesTextAndPhotos() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-drafts-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CheckRecordDraftStore(directoryURL: directory)
        let firstId = UUID()
        let secondId = UUID()
        let photo = Data([0xFF, 0xD8, 0xFF, 0xD9])
        for (itemId, note) in [(firstId, "第一条草稿"), (secondId, "第二条草稿")] {
            try store.save(
                CheckRecordDraft(
                    itemId: itemId,
                    baseURL: "http://127.0.0.1:8765",
                    projectId: "11111111-1111-4111-8111-111111111111",
                    result: "unable_to_verify",
                    note: note,
                    hasPhoto: true
                ),
                photoData: photo
            )
        }
        let suiteName = "reno.tests.drafts.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }
        let model = AppModel(
            keychain: MemoryTokenStore(),
            defaults: defaults,
            session: URLSession(configuration: .ephemeral),
            draftStore: store
        )

        model.discardAllDrafts()

        XCTAssertNil(store.load(itemId: firstId))
        XCTAssertNil(store.load(itemId: secondId))
        XCTAssertNil(store.loadPhoto(itemId: firstId))
        XCTAssertNil(store.loadPhoto(itemId: secondId))
    }

    func testDraftSummariesAndTotalBytes() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-drafts-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CheckRecordDraftStore(directoryURL: directory)
        let firstId = UUID()
        let secondId = UUID()
        let photo = Data(repeating: 0x41, count: 512)
        try store.save(
            CheckRecordDraft(
                itemId: firstId,
                itemTitle: "墙面空鼓",
                baseURL: "http://127.0.0.1:8765",
                projectId: "11111111-1111-4111-8111-111111111111",
                result: "pass",
                note: "第一条",
                hasPhoto: true
            ),
            photoData: photo
        )
        try store.save(
            CheckRecordDraft(
                itemId: secondId,
                itemTitle: "地漏坡度",
                baseURL: "http://127.0.0.1:8765",
                projectId: "11111111-1111-4111-8111-111111111111",
                result: "unable_to_verify",
                note: "第二条",
                hasPhoto: false
            ),
            photoData: nil
        )

        let summaries = store.summaries()
        XCTAssertEqual(summaries.count, 2)
        XCTAssertEqual(Set(summaries.map(\.itemId)), Set([firstId, secondId]))
        XCTAssertEqual(summaries.first(where: { $0.itemId == firstId })?.hasPhoto, true)
        XCTAssertEqual(summaries.first(where: { $0.itemId == firstId })?.itemTitle, "墙面空鼓")
        XCTAssertEqual(summaries.first(where: { $0.itemId == firstId })?.note, "第一条")
        XCTAssertGreaterThan(store.totalBytes(), photo.count)
        let before = store.totalBytes()

        store.remove(itemId: firstId)

        XCTAssertEqual(store.summaries().map(\.itemId), [secondId])
        XCTAssertLessThan(store.totalBytes(), before)
    }

    @MainActor
    func testDraftUsageNoticeWarnsAtCountThreshold() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-drafts-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CheckRecordDraftStore(directoryURL: directory)
        var itemIds: [UUID] = []
        for index in 0..<AppModel.draftWarningCount {
            let itemId = UUID()
            itemIds.append(itemId)
            try store.save(
                CheckRecordDraft(
                    itemId: itemId,
                    itemTitle: "条目 \(index)",
                    baseURL: "http://127.0.0.1:8765",
                    projectId: "11111111-1111-4111-8111-111111111111",
                    result: "pass",
                    note: "草稿 \(index)",
                    hasPhoto: false
                ),
                photoData: nil
            )
        }
        let suiteName = "reno.tests.draftnotice.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }
        let model = AppModel(
            keychain: MemoryTokenStore(),
            defaults: defaults,
            session: URLSession(configuration: .ephemeral),
            draftStore: store
        )

        XCTAssertNotNil(model.draftUsageNotice())

        model.discardDraft(itemId: itemIds[0])

        XCTAssertNil(model.draftUsageNotice())
    }

    func testPrunesDraftsOlderThanMaxAgeOnSave() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-drafts-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = CheckRecordDraftStore(directoryURL: directory)
        let oldId = UUID()
        let freshId = UUID()
        let photo = Data([0xFF, 0xD8, 0xFF, 0xD9])
        let oldDraft = CheckRecordDraft(
            itemId: oldId,
            baseURL: "http://127.0.0.1:8765",
            projectId: "11111111-1111-4111-8111-111111111111",
            result: "unable_to_verify",
            note: "旧草稿",
            hasPhoto: true
        )
        let freshDraft = CheckRecordDraft(
            itemId: freshId,
            baseURL: "http://127.0.0.1:8765",
            projectId: "11111111-1111-4111-8111-111111111111",
            result: "pass",
            note: "新草稿",
            hasPhoto: false
        )

        try store.save(oldDraft, photoData: photo)
        let oldDate = Date().addingTimeInterval(-CheckRecordDraftStore.maxAge - 3600)
        for url in [store.fileURL(itemId: oldId), store.photoURL(itemId: oldId)] {
            try FileManager.default.setAttributes([.modificationDate: oldDate], ofItemAtPath: url.path)
        }

        try store.save(freshDraft, photoData: nil)

        XCTAssertNil(store.load(itemId: oldId))
        XCTAssertNil(store.loadPhoto(itemId: oldId))
        XCTAssertEqual(store.load(itemId: freshId)?.note, "新草稿")

        // 打开超过 30 天的草稿改文字、不重选照片时，保存不能清掉同条目的旧照片。
        let editedId = UUID()
        var edited = CheckRecordDraft(
            itemId: editedId,
            baseURL: "http://127.0.0.1:8765",
            projectId: "11111111-1111-4111-8111-111111111111",
            result: "unable_to_verify",
            note: "旧说明",
            hasPhoto: true
        )
        try store.save(edited, photoData: photo)
        let oldEditDate = Date().addingTimeInterval(-CheckRecordDraftStore.maxAge - 3600)
        for url in [store.fileURL(itemId: editedId), store.photoURL(itemId: editedId)] {
            try FileManager.default.setAttributes([.modificationDate: oldEditDate], ofItemAtPath: url.path)
        }
        edited.note = "改过的说明"
        try store.save(edited, photoData: nil)
        XCTAssertEqual(store.load(itemId: editedId)?.note, "改过的说明")
        XCTAssertEqual(store.loadPhoto(itemId: editedId), photo)
    }
}

final class PendingCheckStoreTests: XCTestCase {

    func testRoundTripAndClear() throws {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("reno-outbox-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = PendingCheckStore(fileURL: directory.appendingPathComponent("pending.json"))
        XCTAssertTrue(store.load().isEmpty)

        let pending = PendingCheck(
            operationId: UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!,
            itemId: UUID(uuidString: "33333333-3333-4333-8333-333333333333")!,
            baseRevision: 3,
            primaryEpoch: 7,
            criteriaSnapshotHash: "hash",
            result: "unable_to_verify",
            note: "现场观察",
            baseURL: "http://127.0.0.1:8765",
            projectId: "11111111-1111-4111-8111-111111111111"
        )
        try store.save([pending])
        XCTAssertEqual(store.load(), [pending])

        try store.clear()
        XCTAssertTrue(store.load().isEmpty)
    }

    func testEnvelopeUsesStoredFields() {
        let operationId = UUID()
        let itemId = UUID()
        let pending = PendingCheck(
            operationId: operationId,
            itemId: itemId,
            baseRevision: 3,
            primaryEpoch: 7,
            criteriaSnapshotHash: "hash",
            result: "fail",
            note: "note",
            baseURL: "http://127.0.0.1:8765",
            projectId: "11111111-1111-4111-8111-111111111111"
        )
        let envelope = pending.envelope
        XCTAssertEqual(envelope.operationId, operationId)
        XCTAssertEqual(envelope.primaryEpoch, 7)
        XCTAssertEqual(envelope.baseRevision, 3)
        XCTAssertEqual(envelope.changes.result, "fail")
        XCTAssertEqual(envelope.changes.note, "note")
        XCTAssertEqual(envelope.changes.criteriaSnapshotHash, "hash")
    }
}

final class AppModelTests: XCTestCase {

    private var suiteName: String!
    private var defaults: UserDefaults!
    private var session: URLSession!

    override func setUp() {
        super.setUp()
        suiteName = "reno.tests.appmodel.\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suiteName)
        defaults.removePersistentDomain(forName: suiteName)

        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubURLProtocol.self]
        session = URLSession(configuration: configuration)
        StubURLProtocol.reset()
    }

    override func tearDown() {
        StubURLProtocol.reset()
        defaults.removePersistentDomain(forName: suiteName)
        defaults = nil
        suiteName = nil
        session = nil
        super.tearDown()
    }

    // MARK: - 工具

    @MainActor
    private func makeModel(store: MemoryTokenStore) -> AppModel {
        AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: MemoryPendingCheckStore()
        )
    }

    private func fixture(_ name: String) throws -> String {
        let bundle = Bundle(for: AppModelTests.self)
        let url = try XCTUnwrap(bundle.url(forResource: name, withExtension: "json"))
        return try String(contentsOf: url, encoding: .utf8)
    }

    private func respond(_ status: Int, _ json: String, for path: String? = nil) {
        StubURLProtocol.handler = { request in
            if let path, request.url?.path != path {
                throw URLError(.badURL)
            }
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: status,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            return (response, Data(json.utf8))
        }
    }

    private func respondByPath(_ responses: [String: (Int, String)]) {
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            guard let (status, json) = responses[path] else {
                throw URLError(.badURL)
            }
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: status,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            return (response, Data(json.utf8))
        }
    }

    // MARK: - 401

    @MainActor
    func testConnect401ClearsStoredTokenAndReturnsToConnect() async throws {
        let store = MemoryTokenStore(token: "old-token")
        let model = makeModel(store: store)
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = "bad-token"
        respond(401, #"{"detail":"unauthorized"}"#)

        await model.connect()

        XCTAssertTrue(model.showConnect)
        XCTAssertEqual(model.connectError, "令牌无效或未填写")
        XCTAssertNil(store.token)
        XCTAssertEqual(model.tokenText, "")
    }

    @MainActor
    func testConnect401ClearsRealKeychainToken() async throws {
        let service = "reno.tests.keychain.\(UUID().uuidString)"
        let store = KeychainStore(service: service, account: "api-token")
        defer { store.deleteToken() }

        let saved = store.saveToken("old-token")
        guard saved, store.readToken() == "old-token" else {
            throw XCTSkip("模拟器 Keychain 不可用，跳过真实 SecItem 路径")
        }

        let model = AppModel(keychain: store, defaults: defaults, session: session)
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = "bad-token"
        respond(401, #"{"detail":"unauthorized"}"#)

        await model.connect()

        XCTAssertTrue(model.showConnect)
        XCTAssertNil(store.readToken(), "401 后真实 Keychain 令牌应被删除")
    }

    @MainActor
    func testList401ClearsTokenAndReturnsToConnect() async throws {
        let store = MemoryTokenStore(token: "stale-token")
        let model = makeModel(store: store)
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = "bad-token"
        respondByPath([
            "/api/capabilities": (200, try fixture("capabilities")),
            "/api/projects/default": (200, try fixture("project-default")),
            "/api/projects/11111111-1111-4111-8111-111111111111/checklists": (401, #"{"detail":"unauthorized"}"#),
        ])

        await model.connect()

        XCTAssertTrue(model.showConnect)
        XCTAssertNil(store.token)
        XCTAssertEqual(model.tokenText, "")
        if case .failed(let message) = model.listState {
            XCTAssertEqual(message, "令牌无效或未填写")
        } else {
            XCTFail("期望 listState.failed，实际 \(model.listState)")
        }
    }

    // MARK: - 403 / 只读

    @MainActor
    func testConnect403ShowsServerDetailAndStaysOnConnect() async throws {
        let store = MemoryTokenStore()
        let model = makeModel(store: store)
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        respond(403, #"{"detail":"当前节点只读","code":"PERSONAL_CLOUD_READ_ONLY"}"#)

        await model.connect()

        XCTAssertTrue(model.showConnect)
        XCTAssertEqual(model.connectError, "当前节点只读")
        XCTAssertNil(store.token)
    }

    @MainActor
    func testReadOnlyCapabilitiesShowsNoticeAndStillLoadsReadableList() async throws {
        let store = MemoryTokenStore()
        let model = makeModel(store: store)
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        let readOnlyCapabilities = try fixture("capabilities")
            .replacingOccurrences(of: "\"node_role\": \"all\"", with: "\"node_role\": \"cloud\"")
            .replacingOccurrences(of: "\"personal_read\": true", with: "\"personal_read\": false")
        respondByPath([
            "/api/capabilities": (200, readOnlyCapabilities),
            "/api/projects/default": (200, try fixture("project-default")),
            "/api/projects/11111111-1111-4111-8111-111111111111/checklists": (200, try fixture("checklists-list")),
        ])

        await model.connect()

        XCTAssertFalse(model.showConnect)
        XCTAssertNotNil(model.readOnlyNotice)
        XCTAssertTrue(model.readOnlyNotice?.contains("cloud") == true)
        XCTAssertFalse(model.fieldWritable)
        XCTAssertEqual(model.listState, .loaded)
        XCTAssertEqual(model.checklists.count, 1)
    }

    // MARK: - 本机发件箱

    @MainActor
    func testUploadAttachmentUsesConnectedClientAndReturnsAttachment() async throws {
        let store = MemoryTokenStore()
        let model = makeModel(store: store)
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        let sourceId = "77777777-7777-4777-8777-777777777777"

        respondByPath([
            "/api/capabilities": (200, try fixture("capabilities")),
            "/api/projects/default": (200, try fixture("project-default")),
            "/api/projects/11111111-1111-4111-8111-111111111111/checklists": (200, try fixture("checklists-list")),
            "/api/sources/\(sourceId)/attachments": (201, #"{"attachment":{"attachment_id":"66666666-6666-4666-8666-666666666666","media_type":"image/jpeg","original_name":"photo.jpg","byte_size":4,"state":"ready"}}"#),
        ])
        await model.connect()

        let attachment = try await model.uploadAttachment(
            sourceId: sourceId,
            data: Data([0xFF, 0xD8, 0xFF, 0xD9]),
            filename: "photo.jpg",
            mediaType: "image/jpeg",
            operationId: UUID()
        )

        XCTAssertEqual(attachment.attachmentId, UUID(uuidString: "66666666-6666-4666-8666-666666666666"))
        XCTAssertEqual(attachment.mediaType, "image/jpeg")
        XCTAssertEqual(attachment.originalName, "photo.jpg")
        XCTAssertEqual(model.pendingCount, 0)
    }

    @MainActor
    func testAppendCheckQueuesRetryableFailureAndConnectivityRestoreFlushesWithSameOperation() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        let item = try checklistItem()
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        var postCount = 0
        var posts: [URLRequest] = []

        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                posts.append(request)
                if postCount == 1 {
                    return try Self.response(
                        status: 503,
                        body: #"{"detail":"暂时不可用"}"#,
                        request: request
                    )
                }
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()
        XCTAssertTrue(model.fieldWritable)

        do {
            _ = try await model.appendCheck(
                item: item,
                result: "unable_to_verify",
                note: "离线记录",
                operationId: operationId,
                attachmentRefs: ["66666666-6666-4666-8666-666666666666"]
            )
            XCTFail("503 应当抛错")
        } catch {
            XCTAssertEqual((error as? APIError)?.status, 503)
        }

        XCTAssertEqual(model.pendingCount, 1)
        XCTAssertEqual(outbox.checks.count, 1)
        XCTAssertEqual(outbox.checks.first?.operationId, operationId)
        XCTAssertEqual(outbox.checks.first?.baseURL, "http://127.0.0.1:8765")
        XCTAssertEqual(outbox.checks.first?.projectId, "11111111-1111-4111-8111-111111111111")
        XCTAssertEqual(
            outbox.checks.first?.attachmentRefs,
            ["66666666-6666-4666-8666-666666666666"]
        )
        XCTAssertTrue(model.isPending(operationId))

        await model.connectivityRestored()

        XCTAssertEqual(postCount, 2)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertTrue(outbox.checks.isEmpty)
        XCTAssertFalse(model.isPending(operationId))

        let firstBody = try bodyData(from: posts[0])
        let secondBody = try bodyData(from: posts[1])
        let firstObject = try JSONSerialization.jsonObject(with: firstBody) as? NSDictionary
        let secondObject = try JSONSerialization.jsonObject(with: secondBody) as? NSDictionary
        XCTAssertEqual(
            firstObject,
            secondObject,
            "重试必须和首次请求语义一致，否则会触发 IDEMPOTENCY_KEY_REUSED"
        )
        let payload = try XCTUnwrap(firstObject as? [String: Any])
        let changes = try XCTUnwrap(payload["changes"] as? [String: Any])
        XCTAssertEqual(
            changes["attachment_refs"] as? [String],
            ["66666666-6666-4666-8666-666666666666"]
        )
    }

    @MainActor
    func testPhotoOutboxUploadsBeforeAppendAndKeepsPhotoOnRetryableFailure() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let photos = MemoryPendingPhotoStore()
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox,
            photoStore: photos
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        let item = try checklistItem()
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        let sourceId = "77777777-7777-4777-8777-777777777777"
        let photo = Data([0xFF, 0xD8, 0xFF, 0xD9])
        var uploadCount = 0
        var postCount = 0
        var uploadFails = true
        var posts: [URLRequest] = []

        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/sources/\(sourceId)/attachments" {
                uploadCount += 1
                if uploadFails {
                    return try Self.response(
                        status: 503,
                        body: #"{"detail":"暂时不可用"}"#,
                        request: request
                    )
                }
                return try Self.response(
                    status: 201,
                    body: #"{"attachment":{"attachment_id":"66666666-6666-4666-8666-666666666666","media_type":"image/jpeg","original_name":"photo.jpg","byte_size":4,"state":"ready"}}"#,
                    request: request
                )
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                posts.append(request)
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()
        XCTAssertTrue(model.fieldWritable)

        try model.queuePendingPhotoCheck(
            item: item,
            result: "unable_to_verify",
            note: "照片离线记录",
            operationId: operationId,
            sourceId: sourceId,
            photoData: photo
        )

        XCTAssertEqual(uploadCount, 0, "入队不应发网络请求")
        XCTAssertEqual(model.pendingCount, 1)
        XCTAssertEqual(model.pendingPhotoCount, 1)
        XCTAssertEqual(outbox.checks.first?.needsAttachmentUpload, true)
        XCTAssertEqual(outbox.checks.first?.sourceId, sourceId)
        XCTAssertEqual(photos.load(operationId: operationId), photo)

        await model.flushPending()

        XCTAssertEqual(uploadCount, 1)
        XCTAssertEqual(postCount, 0, "照片上传失败时不能先发检查")
        XCTAssertEqual(model.pendingCount, 1)
        XCTAssertEqual(model.pendingPhotoCount, 1)
        XCTAssertEqual(photos.load(operationId: operationId), photo)

        uploadFails = false
        await model.flushPending()

        XCTAssertEqual(uploadCount, 2)
        XCTAssertEqual(postCount, 1)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertEqual(model.pendingPhotoCount, 0)
        XCTAssertTrue(outbox.checks.isEmpty)
        XCTAssertNil(photos.load(operationId: operationId))

        let body = try bodyData(from: posts[0])
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? NSDictionary)
        let payload = try XCTUnwrap(object as? [String: Any])
        let changes = try XCTUnwrap(payload["changes"] as? [String: Any])
        XCTAssertEqual(
            changes["attachment_refs"] as? [String],
            ["66666666-6666-4666-8666-666666666666"]
        )
    }

    @MainActor
    func testRecordUploadedAttachmentMarksPendingAndSkipsSecondUpload() async throws {
        let outbox = MemoryPendingCheckStore()
        let photos = MemoryPendingPhotoStore()
        let model = AppModel(
            keychain: MemoryTokenStore(),
            defaults: defaults,
            session: session,
            pendingStore: outbox,
            photoStore: photos
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        let item = try checklistItem()
        let operationId = UUID(uuidString: "dddddddd-dddd-4ddd-8ddd-dddddddddddd")!
        let sourceId = "77777777-7777-4777-8777-777777777777"
        let attachmentId = "66666666-6666-4666-8666-666666666666"
        let photo = Data([0xFF, 0xD8, 0xFF, 0xD9])
        var uploadCount = 0
        var postCount = 0
        var posts: [URLRequest] = []

        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/sources/\(sourceId)/attachments" {
                uploadCount += 1
                throw URLError(.badServerResponse)
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                posts.append(request)
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()
        try model.queuePendingPhotoCheck(
            item: item,
            result: "unable_to_verify",
            note: "照片已传",
            operationId: operationId,
            sourceId: sourceId,
            photoData: photo
        )
        try model.recordUploadedAttachment(operationId: operationId, attachmentId: attachmentId)

        XCTAssertEqual(outbox.checks.first?.needsAttachmentUpload, false)
        XCTAssertEqual(outbox.checks.first?.attachmentRefs, [attachmentId])
        XCTAssertNil(photos.load(operationId: operationId))

        await model.flushPending()

        XCTAssertEqual(uploadCount, 0, "附件已记录时不应再次上传")
        XCTAssertEqual(postCount, 1)
        XCTAssertEqual(model.pendingCount, 0)
        let body = try bodyData(from: posts[0])
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? NSDictionary)
        let changes = try XCTUnwrap((object as? [String: Any])?["changes"] as? [String: Any])
        XCTAssertEqual(changes["attachment_refs"] as? [String], [attachmentId])
    }

    @MainActor
    func testPhotoUploadRetryReusesAttachmentOperationId() async throws {
        let outbox = MemoryPendingCheckStore()
        let photos = MemoryPendingPhotoStore()
        let item = try checklistItem()
        let operationId = UUID(uuidString: "a1a1a1a1-a1a1-4a1a-8a1a-a1a1a1a1a1a1")!
        let attachmentOperationId = UUID(uuidString: "b2b2b2b2-b2b2-4b2b-8b2b-b2b2b2b2b2b2")!
        let sourceId = "55555555-5555-4555-8555-555555555555"
        var pending = makePending(item: item, operationId: operationId, baseURL: "http://127.0.0.1:8765")
        pending.needsAttachmentUpload = true
        pending.sourceId = sourceId
        pending.photoFilename = "photo.jpg"
        pending.photoMediaType = "image/jpeg"
        pending.attachmentOperationId = attachmentOperationId
        outbox.checks = [pending]
        photos.files[operationId] = Data([0xFF, 0xD8, 0xFF, 0xD9])
        let model = AppModel(
            keychain: MemoryTokenStore(),
            defaults: defaults,
            session: session,
            pendingStore: outbox,
            photoStore: photos
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        var uploadCount = 0
        var uploadIds: [String] = []
        var postCount = 0
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/sources/\(sourceId)/attachments" {
                uploadCount += 1
                uploadIds.append(request.value(forHTTPHeaderField: "x-operation-id") ?? "")
                if uploadCount == 1 {
                    throw URLError(.networkConnectionLost)
                }
                return try Self.response(
                    status: 201,
                    body: #"{"attachment":{"attachment_id":"66666666-6666-4666-8666-666666666666","media_type":"image/jpeg","original_name":"photo.jpg","byte_size":4,"state":"ready"}}"#,
                    request: request
                )
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()
        XCTAssertEqual(uploadCount, 1)
        XCTAssertEqual(postCount, 0)

        await model.flushPending()

        XCTAssertEqual(uploadCount, 2)
        XCTAssertEqual(uploadIds, [attachmentOperationId.uuidString.lowercased(), attachmentOperationId.uuidString.lowercased()])
        XCTAssertEqual(postCount, 1)
        XCTAssertTrue(outbox.checks.isEmpty)
        XCTAssertNil(photos.files[operationId])
    }

    @MainActor
    func testDiscardPhotoPendingRemovesSidecar() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let photos = MemoryPendingPhotoStore()
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox,
            photoStore: photos
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        let item = try checklistItem()
        let operationId = UUID()
        let sourceId = "77777777-7777-4777-8777-777777777777"

        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            throw URLError(.badURL)
        }

        await model.connect()
        try model.queuePendingPhotoCheck(
            item: item,
            result: "unable_to_verify",
            note: "待删除照片",
            operationId: operationId,
            sourceId: sourceId,
            photoData: Data([9, 8, 7])
        )
        XCTAssertNotNil(photos.load(operationId: operationId))

        model.discardPending(operationId)

        XCTAssertTrue(outbox.checks.isEmpty)
        XCTAssertNil(photos.load(operationId: operationId))
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertEqual(model.pendingPhotoCount, 0)
    }

    @MainActor
    func testConflictKeepsFailedItemForOutboxReview() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        let item = try checklistItem()
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        var postCount = 0

        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                return try Self.response(
                    status: 409,
                    body: #"{"detail":"条目已修订，请保留观察并核对新版本","code":"REVISION_CONFLICT","current_revision":2}"#,
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()

        do {
            _ = try await model.appendCheck(
                item: item,
                result: "unable_to_verify",
                note: "冲突记录",
                operationId: operationId
            )
            XCTFail("409 应当抛错")
        } catch {
            XCTAssertEqual((error as? APIError)?.status, 409)
        }

        XCTAssertEqual(postCount, 1)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertEqual(model.failedCount, 1)
        XCTAssertEqual(model.pendingItems.count, 1)
        XCTAssertTrue(model.pendingItems.first?.lastError?.contains("版本") == true)
        XCTAssertTrue(model.isPending(operationId))
        XCTAssertEqual(outbox.checks.count, 1)

        // 失败项不随重试/连接自动重发，避免反复撞同一个 4xx。
        await model.flushPending()
        XCTAssertEqual(postCount, 1)

        model.discardPending(operationId)
        XCTAssertEqual(model.failedCount, 0)
        XCTAssertTrue(model.pendingItems.isEmpty)
        XCTAssertTrue(outbox.checks.isEmpty)
    }

    @MainActor
    func testDiscardFailedPendingClearsOnlyCurrentProjectFailures() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        let currentProject = "11111111-1111-4111-8111-111111111111"
        let otherProject = "22222222-2222-4222-8222-222222222222"
        let currentId = UUID(uuidString: "dddddddd-dddd-4ddd-8ddd-dddddddddddd")!
        let otherId = UUID(uuidString: "cccccccc-cccc-4ccc-8ccc-cccccccccccc")!
        outbox.checks = [
            makePending(item: item, operationId: currentId, baseURL: "http://127.0.0.1:8765",
                        projectId: currentProject, lastError: "条目已修订"),
            makePending(item: item, operationId: otherId, baseURL: "http://127.0.0.1:8765",
                        projectId: otherProject, lastError: "另一个项目"),
        ]
        let photos = MemoryPendingPhotoStore()
        photos.files[currentId] = Data([1, 2, 3])
        photos.files[otherId] = Data([4, 5, 6])
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox,
            photoStore: photos
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        let capabilities = try fixture("capabilities")
        let project = try fixture("project-default")
        let checklists = try fixture("checklists-list")
        respondByPath([
            "/api/capabilities": (200, capabilities),
            "/api/projects/default": (200, project),
            "/api/projects/\(currentProject)/checklists": (200, checklists),
        ])

        await model.connect()
        XCTAssertEqual(model.failedCount, 1)
        XCTAssertEqual(model.pendingItems.count, 1)

        model.discardFailedPending()
        XCTAssertEqual(model.failedCount, 0)
        XCTAssertTrue(model.pendingItems.isEmpty)
        XCTAssertEqual(outbox.checks.map(\.operationId), [otherId])
        XCTAssertNil(photos.files[currentId])
        XCTAssertEqual(photos.files[otherId], Data([4, 5, 6]))
    }

    @MainActor
    func testRetryFailedPendingClearsErrorAndSendsAgain() async throws {
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        let operationId = UUID(uuidString: "abababab-abab-4bab-8bab-abababababab")!
        outbox.checks = [
            makePending(item: item, operationId: operationId, baseURL: "http://127.0.0.1:8765",
                        lastError: "暂时连不上服务器"),
        ]
        let model = AppModel(
            keychain: MemoryTokenStore(),
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        var postCount = 0
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()
        XCTAssertEqual(postCount, 0)
        XCTAssertEqual(model.failedCount, 1)

        await model.retryFailedPending()

        XCTAssertEqual(postCount, 1)
        XCTAssertEqual(model.failedCount, 0)
        XCTAssertFalse(model.isPending(operationId))
        XCTAssertTrue(outbox.checks.isEmpty)
    }

    @MainActor
    func testBackgroundFlushRestoresStoredConnectionAndSendsPending() async throws {
        let keychain = MemoryTokenStore()
        _ = keychain.saveToken("stored-token")
        defaults.set("http://127.0.0.1:8765", forKey: AppModel.baseURLKey)
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        let operationId = UUID(uuidString: "cdcdcdcd-cdcd-4dcd-8dcd-cdcdcdcdcdcd")!
        outbox.checks = [
            makePending(item: item, operationId: operationId, baseURL: "http://127.0.0.1:8765"),
        ]
        let model = AppModel(
            keychain: keychain,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        var postCount = 0
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.flushPendingInBackground()

        XCTAssertEqual(model.baseURLText, "http://127.0.0.1:8765")
        XCTAssertEqual(postCount, 1)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertTrue(outbox.checks.isEmpty)
    }

    @MainActor
    func testEnqueueRejectsWhenPendingLimitReached() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        outbox.checks = (0..<AppModel.maxPendingChecks).map { index in
            makePending(
                item: item,
                operationId: UUID(),
                baseURL: "http://127.0.0.1:8765",
                lastError: "失败 \(index)"
            )
        }
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        let capabilities = try fixture("capabilities")
        let project = try fixture("project-default")
        let checklists = try fixture("checklists-list")
        respondByPath([
            "/api/capabilities": (200, capabilities),
            "/api/projects/default": (200, project),
            "/api/projects/11111111-1111-4111-8111-111111111111/checklists": (200, checklists),
        ])

        await model.connect()
        do {
            _ = try await model.appendCheck(
                item: item,
                result: "unable_to_verify",
                note: "第 51 条",
                operationId: UUID()
            )
            XCTFail("发件箱已满时不应继续入队")
        } catch {
            XCTAssertTrue(
                (error as? APIError)?.errorDescription?.contains("最多 50 条") == true,
                "错误不是容量上限：\(error)"
            )
        }
        XCTAssertEqual(outbox.checks.count, AppModel.maxPendingChecks)
    }

    @MainActor
    func testQueueRejectsWhenPendingPhotoBytesExceeded() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let photos = MemoryPendingPhotoStore()
        photos.totalBytesOverride = AppModel.maxPendingPhotoBytes - 1024 * 1024
        let item = try checklistItem()
        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox,
            photoStore: photos
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""
        let capabilities = try fixture("capabilities")
        let project = try fixture("project-default")
        let checklists = try fixture("checklists-list")
        respondByPath([
            "/api/capabilities": (200, capabilities),
            "/api/projects/default": (200, project),
            "/api/projects/11111111-1111-4111-8111-111111111111/checklists": (200, checklists),
        ])
        await model.connect()

        do {
            try model.queuePendingPhotoCheck(
                item: item,
                result: "unable_to_verify",
                note: "照片超限",
                operationId: UUID(),
                sourceId: "source-1",
                photoData: Data(repeating: 0, count: 2 * 1024 * 1024)
            )
            XCTFail("照片旁路超过 200 MB 时不应入队")
        } catch {
            XCTAssertTrue(
                (error as? APIError)?.errorDescription?.contains("最多 200 MB") == true,
                "错误不是照片容量上限：\(error)"
            )
        }
        XCTAssertTrue(photos.files.isEmpty)
        XCTAssertTrue(outbox.checks.isEmpty)
    }

    @MainActor
    func testConnectFlushesPendingForMatchingBaseURL() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        outbox.checks = [
            makePending(item: item, operationId: operationId, baseURL: "http://127.0.0.1:8765"),
        ]

        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        var postCount = 0
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path == "/api/checklist-items/\(item.itemId.uuidString.lowercased())/checks" {
                postCount += 1
                return try Self.response(
                    status: 201,
                    body: "",
                    data: self.appendResponse(itemId: item.itemId, operationId: operationId),
                    request: request
                )
            }
            throw URLError(.badURL)
        }

        await model.connect()

        XCTAssertEqual(postCount, 1)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertTrue(outbox.checks.isEmpty)
    }

    @MainActor
    func testFlushSkipsPendingForOtherBaseURL() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        outbox.checks = [
            makePending(item: item, operationId: operationId, baseURL: "http://old.example:8765"),
        ]

        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        var postCount = 0
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path.hasSuffix("/checks") {
                postCount += 1
                throw URLError(.badURL)
            }
            throw URLError(.badURL)
        }

        await model.connect()

        XCTAssertEqual(postCount, 0)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertEqual(outbox.checks.count, 1)
    }

    @MainActor
    func testFlushSkipsPendingForOtherProject() async throws {
        let store = MemoryTokenStore()
        let outbox = MemoryPendingCheckStore()
        let item = try checklistItem()
        let operationId = UUID(uuidString: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")!
        outbox.checks = [
            makePending(
                item: item,
                operationId: operationId,
                baseURL: "http://127.0.0.1:8765",
                projectId: "22222222-2222-4222-8222-222222222222"
            ),
        ]

        let model = AppModel(
            keychain: store,
            defaults: defaults,
            session: session,
            pendingStore: outbox
        )
        model.baseURLText = "http://127.0.0.1:8765"
        model.tokenText = ""

        var postCount = 0
        StubURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path == "/api/capabilities" {
                return try Self.response(status: 200, body: self.fixture("capabilities"), request: request)
            }
            if path == "/api/projects/default" {
                return try Self.response(status: 200, body: self.fixture("project-default"), request: request)
            }
            if path == "/api/projects/11111111-1111-4111-8111-111111111111/checklists" {
                return try Self.response(status: 200, body: self.fixture("checklists-list"), request: request)
            }
            if path.hasSuffix("/checks") {
                postCount += 1
                throw URLError(.badURL)
            }
            throw URLError(.badURL)
        }

        await model.connect()

        XCTAssertEqual(postCount, 0)
        XCTAssertEqual(model.pendingCount, 0)
        XCTAssertEqual(outbox.checks.count, 1)
    }

    private func bodyData(from request: URLRequest) throws -> Data {
        if let body = request.httpBody {
            return body
        }
        let stream = try XCTUnwrap(request.httpBodyStream, "请求没有 body 或 body stream")
        stream.open()
        defer { stream.close() }

        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while true {
            let read = stream.read(&buffer, maxLength: buffer.count)
            if read <= 0 { break }
            data.append(buffer, count: read)
        }
        return data
    }

    private func makePending(
        item: ChecklistItem,
        operationId: UUID,
        baseURL: String,
        projectId: String = "11111111-1111-4111-8111-111111111111",
        lastError: String? = nil
    ) -> PendingCheck {
        PendingCheck(
            operationId: operationId,
            itemId: item.itemId,
            baseRevision: item.revision,
            primaryEpoch: 1,
            criteriaSnapshotHash: item.criteriaSnapshotHash ?? "hash",
            result: "unable_to_verify",
            note: "恢复记录",
            baseURL: baseURL,
            projectId: projectId,
            lastError: lastError
        )
    }

    private func checklistItem() throws -> ChecklistItem {
        let url = try XCTUnwrap(Bundle(for: AppModelTests.self).url(forResource: "checklist-detail", withExtension: "json"))
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let detail = try decoder.decode(ChecklistDetailResponse.self, from: Data(contentsOf: url))
        return try XCTUnwrap(detail.checklist.items.first)
    }

    private func appendResponse(itemId: UUID, operationId: UUID) throws -> Data {
        let root = try XCTUnwrap(
            JSONSerialization.jsonObject(with: Data(try fixture("checklists-list").utf8)) as? [String: Any]
        )
        let list = try XCTUnwrap(root["checklists"] as? [[String: Any]])
        var checklist = try XCTUnwrap(list.first)
        var item = try XCTUnwrap((checklist["items"] as? [[String: Any]])?.first)
        let check: [String: Any] = [
            "check_id": UUID().uuidString.lowercased(),
            "item_id": itemId.uuidString.lowercased(),
            "item_revision": 1,
            "criteria_snapshot_hash": "hash",
            "operation_id": operationId.uuidString.lowercased(),
            "commit_seq": 1,
            "record_kind": "inspection",
            "result": "unable_to_verify",
            "note": "离线记录",
            "checked_at": "2026-12-02T10:00:00Z",
            "created_at": "2026-12-02T10:00:00Z",
            "supersedes_check_id": NSNull(),
            "measurements": [],
            "attachment_refs": [],
            "voided": false,
            "current_version": true,
            "attachment_issues": [],
        ]
        item["checks"] = [check]
        item["current_check"] = check
        item["current_result"] = "unable_to_verify"
        checklist["items"] = [item]
        return try JSONSerialization.data(withJSONObject: [
            "check": check,
            "item": item,
            "checklist": checklist,
        ])
    }

    private static func response(
        status: Int,
        body: String,
        data: Data? = nil,
        request: URLRequest
    ) throws -> (HTTPURLResponse, Data) {
        let response = try XCTUnwrap(
            HTTPURLResponse(
                url: try XCTUnwrap(request.url),
                statusCode: status,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )
        )
        return (response, data ?? Data(body.utf8))
    }
}
