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
    var host: String { record.host }
    var identityFingerprint: String { record.fingerprint }

    private init(_ record: Credentials, generation: UUID) {
        self.record = record
        self.generation = generation
        transport = PinnedTransport(host: record.host, port: record.port, fingerprint: record.fingerprint)
    }

    deinit { transport.close() }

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
        let reply = try await client.send("/pair", post: true, source: nil, session: nil, body: nil, pairing: true)
        let result = (try? JSONSerialization.jsonObject(with: reply)) as? [String: Any]
        guard let token = result?["token"] as? String, PairingInvite.validToken(token) else {
            throw ConnectionError("The Mac returned an invalid pairing response.")
        }
        let credentials = Credentials(host: invite.host, port: invite.port, fingerprint: invite.fingerprint, token: token)
        return MacConnection(credentials, generation: try PairingVault.shared.store(credentials, generation: generation))
    }

    func request(_ path: String, post: Bool = false, source: String? = nil, session: String? = nil,
                 body: [String: String]? = nil, codexIDs: [UUID] = [], claudeCodeIDs: [UUID] = [],
                 tabIDs: [UUID] = [], openCodeIDs: [String] = [], focusApps: [String] = []) async throws -> [String: Any] {
        guard path != "/pair" else { throw ConnectionError("Open the pairing screen to pair with a Mac.") }
        let reply = try await send(path, post: post, source: source, session: session, body: body, pairing: false, codexIDs: codexIDs,
                                   claudeCodeIDs: claudeCodeIDs, tabIDs: tabIDs, openCodeIDs: openCodeIDs, focusApps: focusApps)
        guard let object = (try? JSONSerialization.jsonObject(with: reply)) as? [String: Any] else {
            throw ConnectionError("The Mac returned an unreadable response.")
        }
        return object
    }

    /// The Mac's state for a page, decoded from the reply's bytes as the given type.
    func state<State: Decodable>(_ type: State.Type, source: String? = nil, session: String? = nil, codexIDs: [UUID] = [],
                                 claudeCodeIDs: [UUID] = [], tabIDs: [UUID] = [], openCodeIDs: [String] = [],
                                 focusApps: [String] = []) async throws -> State {
        let reply = try await send("/state", post: false, source: source, session: session, body: nil, pairing: false,
                                   codexIDs: codexIDs, claudeCodeIDs: claudeCodeIDs, tabIDs: tabIDs, openCodeIDs: openCodeIDs,
                                   focusApps: focusApps)
        do { return try JSONDecoder().decode(type, from: reply) }
        catch { throw ConnectionError("The Mac returned an unexpected response. Check its bunnyhop version.") }
    }

    private func send(_ path: String, post: Bool, source: String?, session: String?, body: [String: String]?,
                      pairing: Bool, codexIDs: [UUID] = [], claudeCodeIDs: [UUID] = [], tabIDs: [UUID] = [],
                      openCodeIDs: [String] = [], focusApps: [String] = []) async throws -> Data {
        let routes = CharacterSet(charactersIn: "/abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-.@$_:")
        guard PairingInvite.canContactOnLAN(record.host) else {
            throw ConnectionError("Connect this device to your Mac’s local network and try again.")
        }
        guard path.hasPrefix("/"), !path.contains("//"), !path.contains(".."), path.utf8.count <= 1024,
              path.unicodeScalars.allSatisfy(routes.contains), post || body == nil else {
            throw ConnectionError("Invalid Mac action.")
        }
        var headers = [("Authorization", (pairing ? "Pair " : "Bearer ") + record.token)]
        for (field, value) in [("X-Bunny-Hop-Source", source), ("X-Bunny-Hop-Session", session)] {
            if let value, !value.isEmpty {
                guard value.utf8.count <= 256, value.utf8.allSatisfy({ (33...126).contains($0) }) else {
                    throw ConnectionError("Invalid tmux selection.")
                }
                headers.append((field, value))
            }
        }
        if (path == "/state" || path == "/focus"), !focusApps.isEmpty {
            let ids = focusApps.filter { $0.range(of: #"^[a-zA-Z0-9._-]{1,255}$"#, options: .regularExpression) != nil }
            let value = ids.joined(separator: ",")
            headers.append(("X-Bunny-Hop-Focus", value.utf8.count <= 4096 ? value : "app"))
        }
        for (field, ids) in [("X-Bunny-Hop-Codex", codexIDs), ("X-Bunny-Hop-Claude-Code", claudeCodeIDs)]
        where path == "/state" && !ids.isEmpty {
            headers.append((field, ids.count > 96 ? "all" : ids.map { $0.uuidString.lowercased() }.joined(separator: ",")))
        }
        if path == "/state", !openCodeIDs.isEmpty {
            headers.append(("X-Bunny-Hop-OpenCode", openCodeIDs.count > 96 ? "all" : openCodeIDs.joined(separator: ",")))
        }
        // The Mac reports iTerm tabs only by ID, so a page with more tabs reports its first 96.
        if path == "/state", !tabIDs.isEmpty {
            headers.append(("X-Bunny-Hop-Tabs", tabIDs.prefix(96).map { $0.uuidString.lowercased() }.joined(separator: ",")))
        }
        if path == "/pair" || path == "/state" {
            let (name, model) = await MainActor.run { (UIDevice.current.name, UIDevice.current.model) }
            let clean = String(name.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }.prefix(64))
            let encoded = Data((clean.isEmpty ? model : clean).utf8).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
            headers.append(("X-Bunny-Hop-Model", model))
            headers.append(("X-Bunny-Hop-Device-Name", encoded))
        }
        var data: Data?
        if let body {
            data = try JSONSerialization.data(withJSONObject: body)
            headers.append(("Content-Type", "application/json"))
        }
        let reply = try await transport.send(post ? "POST" : "GET", path, headers: headers, body: data,
                                             timeout: !post && path.hasPrefix("/apps/") ? 50 : 8)
        guard reply.status == 200 else {
            let object = (try? JSONSerialization.jsonObject(with: reply.body)) as? [String: Any]
            throw MacHTTPError(status: reply.status, errorDescription: object?["error"] as? String ?? "The Mac returned HTTP \(reply.status).")
        }
        return reply.body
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

/// The text a person sees for a failed Mac request.
func describe(_ error: Error) -> String {
    guard let error = error as? URLError else { return error.localizedDescription }
    switch error.code {
    case .cannotConnectToHost, .cannotFindHost, .networkConnectionLost, .notConnectedToInternet, .timedOut:
        return "Mac unavailable. Check your local Wi-Fi and that your VPN allows local connections."
    case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate:
        return "Couldn’t verify the Mac’s certificate. Check its address or scan a fresh pairing code."
    default: return error.localizedDescription
    }
}
