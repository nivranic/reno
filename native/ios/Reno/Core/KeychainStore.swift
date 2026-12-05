import Foundation
import Security

/// AppModel 只需要读写令牌，测试可以注入内存实现，避免碰真实 Keychain。
protocol TokenStoring {
    func readToken() -> String?
    @discardableResult func saveToken(_ token: String?) -> Bool
    @discardableResult func deleteToken() -> Bool
}

/// 令牌只落 Keychain。Base URL 走 UserDefaults（见 `AppModel`）。
struct KeychainStore: TokenStoring {
    static let service = "com.reno.app"
    static let account = "api-token"

    var service: String = KeychainStore.service
    var account: String = KeychainStore.account

    // MARK: - 读

    func readToken() -> String? {
        var query = baseQuery()
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne

        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess,
              let data = item as? Data,
              let token = String(data: data, encoding: .utf8)
        else {
            return nil
        }
        return token
    }

    // MARK: - 写

    /// 传 nil 或空串等价于删除。
    @discardableResult
    func saveToken(_ token: String?) -> Bool {
        let trimmed = token?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !trimmed.isEmpty else {
            deleteToken()
            return true
        }
        guard let data = trimmed.data(using: .utf8) else { return false }

        // 先删后写，避免 duplicate item。
        deleteToken()

        var attributes = baseQuery()
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

        return SecItemAdd(attributes as CFDictionary, nil) == errSecSuccess
    }

    // MARK: - 删

    @discardableResult
    func deleteToken() -> Bool {
        let status = SecItemDelete(baseQuery() as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }

    private func baseQuery() -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }
}
