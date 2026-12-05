import Foundation

enum APIError: Error, Equatable {
    /// base URL 无法解析成合法请求。
    case invalidBaseURL(String)
    /// URLSession 层面的失败（DNS、超时、拒绝连接、ATS 拦截等）。
    case transport(URLError)
    /// 非 2xx。detail/code 来自服务端错误体，可能为空；409 可能带当前条目版本。
    case http(status: Int, detail: String?, code: String?, currentRevision: Int?)
    /// 2xx 但响应体不符合契约。
    case decoding(String)
    /// 请求体无法编码（正常路径不应发生）。
    case encoding(String)

    var status: Int? {
        if case .http(let status, _, _, _) = self { return status }
        return nil
    }

    var currentRevision: Int? {
        if case .http(_, _, _, let currentRevision) = self { return currentRevision }
        return nil
    }

    var code: String? {
        if case .http(_, _, let code, _) = self { return code }
        return nil
    }
}

extension APIError: LocalizedError {
    var errorDescription: String? {
        switch self {
        case .invalidBaseURL(let raw):
            return "服务器地址无效：\(raw)"
        case .transport(let error):
            return "网络错误：\(Self.describe(error))"
        case .http(let status, let detail, let code, _):
            switch status {
            case 401:
                return "令牌无效或未填写"
            case 403:
                return detail ?? "当前节点只读"
            case 404:
                return detail ?? "资源不存在"
            default:
                if let detail, !detail.isEmpty { return detail }
                if let code, !code.isEmpty { return "\(code)（HTTP \(status)）" }
                return "服务端返回 HTTP \(status)"
            }
        case .decoding(let message):
            return "响应解析失败：\(message)"
        case .encoding(let message):
            return "请求编码失败：\(message)"
        }
    }

    private static func describe(_ error: URLError) -> String {
        switch error.code {
        case .appTransportSecurityRequiresSecureConnection:
            return "连接被 ATS 拦截，明文 HTTP 未被允许（\(error.localizedDescription)）"
        case .timedOut:
            return "连接超时，请检查 Wi-Fi、地址和端口；首次连接请允许“本地网络”权限（\(error.localizedDescription)）"
        case .cannotConnectToHost, .cannotFindHost, .networkConnectionLost, .notConnectedToInternet:
            return "无法连接服务器，请检查 Wi-Fi、地址和端口；首次连接请允许“本地网络”权限（\(error.localizedDescription)）"
        default:
            return error.localizedDescription
        }
    }
}
