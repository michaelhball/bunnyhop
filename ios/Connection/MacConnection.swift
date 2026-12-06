import Foundation
import Security
import UIKit

private struct Credentials: Codable, Equatable {
    let host: String
    let port: Int
    let fingerprint: String
    let token: String
}

private final class PairingVault {
    static let shared = PairingVault()
    private let lock = NSLock()
    private var generation = UUID()
    private let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "dev.bunnyhop.mac-pairing",
        kSecAttrAccount as String: "mac", kSecAttrSynchronizable as String: false
    ]

    func beginPair() -> UUID {
        lock.lock(); defer { lock.unlock() }
        generation = UUID()
        return generation
    }

    func snapshot() throws -> (Credentials?, UUID) {
        lock.lock(); defer { lock.unlock() }
        var attributes = query
        attributes[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(attributes as CFDictionary, &result)
        if status == errSecItemNotFound { return (nil, generation) }
        guard status == errSecSuccess, let bytes = result as? Data,
              let record = try? JSONDecoder().decode(Credentials.self, from: bytes),
              PairingInvite.validHost(record.host), (1...65535).contains(record.port),
              PairingInvite.validFingerprint(record.fingerprint), PairingInvite.validToken(record.token)
        else { throw ConnectionError("The saved pairing is unavailable. Unlock this device and try again.") }
        return (record, generation)
    }

    func store(_ record: Credentials, generation expected: UUID) throws -> UUID {
        lock.lock(); defer { lock.unlock() }
        try Task.checkCancellation()
        guard generation == expected else { throw CancellationError() }
        let changes: [String: Any] = [kSecValueData as String: try JSONEncoder().encode(record),
                                      kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
        var status = SecItemUpdate(query as CFDictionary, changes as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(query.merging(changes) { _, value in value } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw ConnectionError("This device couldn’t save the pairing in Keychain.") }
        generation = UUID()
        return generation
    }

    func forget() throws {
        lock.lock(); defer { lock.unlock() }
        generation = UUID()
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw ConnectionError("This device couldn’t remove the saved pairing from Keychain.")
        }
    }
}

/// Compares the companion version a Mac reports with the oldest one this app's features need.
enum MacVersion {
    // Raise this when a phone feature needs newer Mac companion behaviour. A Mac that reports no version is older.
    static let required = "0.0.27"

    static func isCurrent(_ reported: String?) -> Bool {
        guard let have = parse(reported), let need = parse(required) else { return false }
        for index in 0..<max(have.count, need.count) {
            let part = index < have.count ? have[index] : 0
            let needed = index < need.count ? need[index] : 0
            if part != needed { return part > needed }
        }
        return true
    }

    private static func parse(_ version: String?) -> [Int]? {
        guard let version, !version.isEmpty else { return nil }
        let parts = version.split(separator: ".", omittingEmptySubsequences: false).map { Int($0) }
        return parts.contains(nil) ? nil : parts.compactMap { $0 }
    }
}

final class MacConnection {
    private let record: Credentials
    private let generation: UUID
    private let transport: PinnedTransport
    private let https: URLSession
    var host: String { record.host }
    var identityFingerprint: String { record.fingerprint }

    private init(_ record: Credentials, generation: UUID) {
        self.record = record
        self.generation = generation
        transport = PinnedTransport(host: record.host, port: record.port, fingerprint: record.fingerprint)
        https = URLSession(configuration: transport.configuration(), delegate: transport, delegateQueue: nil)
    }

    deinit { https.invalidateAndCancel() }

    static func saved() throws -> MacConnection? {
        let (record, generation) = try PairingVault.shared.snapshot()
        return record.map { MacConnection($0, generation: generation) }
    }

    static func forget() throws { try PairingVault.shared.forget() }

    static func pair(_ invite: PairingInvite) async throws -> MacConnection {
        try Task.checkCancellation()
        let generation = PairingVault.shared.beginPair()
        let provisional = Credentials(host: invite.host, port: invite.port, fingerprint: invite.fingerprint, token: invite.invite)
        let client = MacConnection(provisional, generation: generation)
        let result = try await client.send("/pair", post: true, source: nil, session: nil, body: nil, pairing: true)
        guard let token = result["token"] as? String, PairingInvite.validToken(token) else {
            throw ConnectionError("The Mac returned an invalid pairing response.")
        }
        let credentials = Credentials(host: invite.host, port: invite.port, fingerprint: invite.fingerprint, token: token)
        return MacConnection(credentials, generation: try PairingVault.shared.store(credentials, generation: generation))
    }

    func request(_ path: String, post: Bool = false, source: String? = nil, session: String? = nil,
                 body: [String: String]? = nil, codexIDs: [UUID] = [], claudeCodeIDs: [UUID] = [],
                 tabIDs: [UUID] = [], openCodeIDs: [String] = [], focusApps: [String] = []) async throws -> [String: Any] {
        guard path != "/pair" else { throw ConnectionError("Open the pairing screen to pair with a Mac.") }
        return try await send(path, post: post, source: source, session: session, body: body, pairing: false, codexIDs: codexIDs,
                              claudeCodeIDs: claudeCodeIDs, tabIDs: tabIDs, openCodeIDs: openCodeIDs, focusApps: focusApps)
    }

    private func send(_ path: String, post: Bool, source: String?, session: String?, body: [String: String]?,
                      pairing: Bool, codexIDs: [UUID] = [], claudeCodeIDs: [UUID] = [], tabIDs: [UUID] = [],
                      openCodeIDs: [String] = [], focusApps: [String] = []) async throws -> [String: Any] {
        let routes = CharacterSet(charactersIn: "/abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-.@$_:")
        guard PairingInvite.canContactOnLAN(record.host) else {
            throw ConnectionError("Connect this device to your Mac’s local network and try again.")
        }
        guard path.hasPrefix("/"), !path.contains("//"), !path.contains(".."), path.utf8.count <= 1024,
              path.unicodeScalars.allSatisfy(routes.contains), post || body == nil,
              let url = URL(string: "https://\(record.host):\(record.port)\(path)") else {
            throw ConnectionError("Invalid Mac action.")
        }
        var request = URLRequest(url: url)
        request.httpMethod = post ? "POST" : "GET"
        request.timeoutInterval = !post && path.hasPrefix("/apps/") ? 50 : 8
        request.setValue((pairing ? "Pair " : "Bearer ") + record.token, forHTTPHeaderField: "Authorization")
        for (field, value) in [("X-Bunny-Hop-Source", source), ("X-Bunny-Hop-Session", session)] {
            if let value, !value.isEmpty {
                guard value.utf8.count <= 256, value.utf8.allSatisfy({ (33...126).contains($0) }) else {
                    throw ConnectionError("Invalid tmux selection.")
                }
                request.setValue(value, forHTTPHeaderField: field)
            }
        }
        if (path == "/state" || path == "/focus"), !focusApps.isEmpty {
            let ids = focusApps.filter { $0.range(of: #"^[a-zA-Z0-9._-]{1,255}$"#, options: .regularExpression) != nil }
            let value = ids.joined(separator: ",")
            request.setValue(value.utf8.count <= 4096 ? value : "app", forHTTPHeaderField: "X-Bunny-Hop-Focus")
        }
        for (field, ids) in [("X-Bunny-Hop-Codex", codexIDs), ("X-Bunny-Hop-Claude-Code", claudeCodeIDs)]
        where path == "/state" && !ids.isEmpty {
            request.setValue(ids.count > 96 ? "all" : ids.map { $0.uuidString.lowercased() }.joined(separator: ","),
                             forHTTPHeaderField: field)
        }
        if path == "/state", !openCodeIDs.isEmpty {
            request.setValue(openCodeIDs.count > 96 ? "all" : openCodeIDs.joined(separator: ","),
                             forHTTPHeaderField: "X-Bunny-Hop-OpenCode")
        }
        // The Mac reports iTerm tabs only by ID, so a page with more tabs reports its first 96.
        if path == "/state", !tabIDs.isEmpty {
            request.setValue(tabIDs.prefix(96).map { $0.uuidString.lowercased() }.joined(separator: ","),
                             forHTTPHeaderField: "X-Bunny-Hop-Tabs")
        }
        if path == "/pair" || path == "/state" {
            let (name, model) = await MainActor.run { (UIDevice.current.name, UIDevice.current.model) }
            let clean = String(name.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }.prefix(64))
            let encoded = Data((clean.isEmpty ? model : clean).utf8).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
            request.setValue(model, forHTTPHeaderField: "X-Bunny-Hop-Model")
            request.setValue(encoded, forHTTPHeaderField: "X-Bunny-Hop-Device-Name")
        }
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await transport.payload(for: request, using: https)
        guard let http = response as? HTTPURLResponse, http.url == url else {
            throw ConnectionError("The Mac returned an invalid response.")
        }
        let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        guard http.statusCode == 200 else {
            throw MacHTTPError(status: http.statusCode, errorDescription: object?["error"] as? String ?? "The Mac returned HTTP \(http.statusCode).")
        }
        guard let object else { throw ConnectionError("The Mac returned an unreadable response.") }
        return object
    }

    func relocate() async throws -> MacConnection {
        let discovery = await MainActor.run { MacDiscovery() }
        let addresses = try await discovery.addresses(fingerprint: record.fingerprint, port: record.port)
        for candidate in addresses where candidate != host {
            try Task.checkCancellation()
            do { return try await relocate(to: candidate) }
            catch let error as MacHTTPError where error.status == 401 { throw error }
            catch is CancellationError { throw CancellationError() }
            catch { continue }
        }
        try Task.checkCancellation()
        throw ConnectionError("Couldn’t find your paired Mac on this local network.")
    }

    func relocate(to host: String) async throws -> MacConnection {
        try Task.checkCancellation()
        let address = host.trimmingCharacters(in: .whitespacesAndNewlines)
        guard PairingInvite.canContactOnLAN(address) else { throw ConnectionError("Enter the Mac’s local IPv4 address.") }
        let moved = Credentials(host: address, port: record.port, fingerprint: record.fingerprint, token: record.token)
        let connection = MacConnection(moved, generation: generation)
        _ = try await connection.request("/state", session: "auto")
        return MacConnection(moved, generation: try PairingVault.shared.store(moved, generation: generation))
    }
}
