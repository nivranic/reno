import Foundation

/// reno API 客户端：只读端点 + 追加检查记录。
///
/// 约定：
/// - 令牌只走 `X-Reno-Token` 头，绝不进 URL、绝不进日志。
/// - 所有 snake_case 由 `JSONDecoder` 的 `.convertFromSnakeCase` 统一转换。
/// - 时间字段保持 `String`，不转 `Date`，避免时区与小数秒解码失败。
final class APIClient {
    let baseURL: URL
    private let token: String?
    private let session: URLSession
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder

    init(baseURL: URL, token: String? = nil, session: URLSession = .shared) {
        self.baseURL = baseURL
        self.token = token
        self.session = session

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        self.decoder = decoder

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        self.encoder = encoder
    }

    // MARK: - 端点

    func capabilities() async throws -> Capabilities {
        try await get("/api/capabilities")
    }

    func defaultProject() async throws -> DefaultProjectResponse {
        try await get("/api/projects/default")
    }

    func checklists(projectId: UUID, offset: Int = 0, limit: Int = 30) async throws -> ChecklistListResponse {
        try await get(
            "/api/projects/\(projectId.uuidString.lowercased())/checklists",
            query: [
                URLQueryItem(name: "offset", value: String(offset)),
                URLQueryItem(name: "limit", value: String(limit)),
            ]
        )
    }

    func checklist(instanceId: UUID) async throws -> ChecklistDetailResponse {
        try await get("/api/checklists/\(instanceId.uuidString.lowercased())")
    }

    /// `GET /api/operations/{operation_id}`。404 只表示还查不到，不等于失败。
    func operationReceipt(operationId: UUID) async throws -> OperationReceipt {
        try await get("/api/operations/\(operationId.uuidString.lowercased())")
    }

    /// `POST /api/checklist-items/{item_id}/checks`。
    /// 调用方负责把同一个 `operation_id` 保留到收到明确回执或决定放弃重试。
    func appendCheck(
        itemId: UUID,
        envelope: MutationEnvelope<CheckSubmission>
    ) async throws -> AppendCheckResponse {
        let path = "/api/checklist-items/\(itemId.uuidString.lowercased())/checks"
        let body: Data
        do {
            body = try encoder.encode(envelope)
        } catch {
            throw APIError.encoding(String(describing: error))
        }

        let request = try makeRequest(path: path, method: "POST", body: body)
        return try await send(request)
    }

    /// `POST /api/sources/{source_id}/attachments`，multipart 单文件。
    func uploadAttachment(
        sourceId: String,
        data: Data,
        filename: String,
        mediaType: String,
        operationId: UUID,
        primaryEpoch: Int
    ) async throws -> AttachmentUploadResponse {
        let boundary = "reno-\(UUID().uuidString.lowercased())"
        let safeName = filename.replacingOccurrences(of: "\"", with: "")
        var body = Data()
        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"file\"; filename=\"\(safeName)\"\r\n".utf8))
        body.append(Data("Content-Type: \(mediaType)\r\n\r\n".utf8))
        body.append(data)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))

        var request = try makeRequest(
            path: "/api/sources/\(sourceId)/attachments",
            method: "POST"
        )
        request.timeoutInterval = 30
        request.httpBody = body
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.setValue(operationId.uuidString.lowercased(), forHTTPHeaderField: "X-Operation-Id")
        request.setValue(String(primaryEpoch), forHTTPHeaderField: "X-Primary-Epoch")
#if DEBUG
        if let failToken = ProcessInfo.processInfo.environment["RENO_UI_TEST_UPLOAD_FAIL"],
           !failToken.isEmpty {
            request.setValue(failToken, forHTTPHeaderField: "X-Reno-Test-Fail-Upload")
        }
        if let delay = ProcessInfo.processInfo.environment["RENO_UI_TEST_UPLOAD_DELAY"],
           !delay.isEmpty {
            request.setValue(delay, forHTTPHeaderField: "X-Reno-Test-Delay-Upload")
        }
#endif
        return try await send(request)
    }

    // MARK: - 请求构造（单元测试直接调用）

    func makeRequest(
        path: String,
        query: [URLQueryItem] = [],
        method: String = "GET",
        body: Data? = nil
    ) throws -> URLRequest {
        var request = URLRequest(url: try makeURL(path: path, query: query))
        request.httpMethod = method
        request.timeoutInterval = 15
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token, !token.isEmpty {
            request.setValue(token, forHTTPHeaderField: "X-Reno-Token")
        }
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    func makeURL(path: String, query: [URLQueryItem] = []) throws -> URL {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false),
              components.scheme != nil,
              components.host != nil
        else {
            throw APIError.invalidBaseURL(baseURL.absoluteString)
        }

        var basePath = components.path
        if basePath.hasSuffix("/") { basePath.removeLast() }
        let suffix = path.hasPrefix("/") ? path : "/" + path
        components.path = basePath + suffix
        components.queryItems = query.isEmpty ? nil : query

        guard let url = components.url else {
            throw APIError.invalidBaseURL(baseURL.absoluteString)
        }
        return url
    }

    // MARK: - 执行

    private func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        let request = try makeRequest(path: path, query: query)
        return try await send(request)
    }

    private func send<T: Decodable>(_ request: URLRequest) async throws -> T {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch let error as URLError {
            throw APIError.transport(error)
        } catch {
            throw APIError.transport(URLError(.unknown))
        }

        guard let http = response as? HTTPURLResponse else {
            throw APIError.transport(URLError(.badServerResponse))
        }

        guard (200..<300).contains(http.statusCode) else {
            let body = try? decoder.decode(ErrorBody.self, from: data)
            throw APIError.http(
                status: http.statusCode,
                detail: body?.detail,
                code: body?.code,
                currentRevision: body?.currentRevision
            )
        }

        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decoding(String(describing: error))
        }
    }
}

// MARK: - base URL 规整

extension APIClient {
    /// 把用户在连接页输入的字符串变成可用 URL。
    /// 只补 scheme，不做其它猜测；不合法就报错，不静默替换。
    static func normalizedBaseURL(from raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        let candidate = trimmed.contains("://") ? trimmed : "http://" + trimmed
        guard let url = URL(string: candidate),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host,
              !host.isEmpty
        else {
            return nil
        }
        return url
    }
}
