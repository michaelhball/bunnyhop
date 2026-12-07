import Foundation
import Darwin

struct ConnectionError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct MacHTTPError: LocalizedError {
    let status: Int
    let errorDescription: String?
}

extension MacHTTPError {
    /// The Mac's refusal, with the reason its reply gives.
    init(_ reply: PinnedTransport.Reply) {
        let object = (try? JSONSerialization.jsonObject(with: reply.body)) as? [String: Any]
        self.init(status: reply.status, errorDescription: object?["error"] as? String ?? "The Mac returned HTTP \(reply.status).")
    }
}

struct PairingInvite {
    let host: String
    let port: Int
    let fingerprint: String
    let invite: String

    static func parse(_ raw: String) throws -> Self {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let prefix = "bunnyhop://pair?"
        let invalid = ConnectionError("Use the pairing code shown by bunnyhop on your Mac.")
        guard text.utf8.count <= 512, text.hasPrefix(prefix) else { throw invalid }
        let pairs = text.dropFirst(prefix.count).split(separator: "&", omittingEmptySubsequences: false)
        var fields: [String: String] = [:]
        for pair in pairs {
            let parts = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard parts.count == 2, fields.updateValue(String(parts[1]), forKey: String(parts[0])) == nil else { throw invalid }
        }
        guard fields.count == 4, let host = fields["host"], validHost(host),
              let number = fields["port"], number.utf8.allSatisfy({ (48...57).contains($0) }),
              let port = Int(number), (1...65535).contains(port),
              let fingerprint = fields["fp"], validFingerprint(fingerprint), let invite = fields["invite"],
              validToken(invite) else { throw invalid }
        return Self(host: host, port: port, fingerprint: fingerprint, invite: invite)
    }

    static func validHost(_ host: String) -> Bool {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return false }
        let bytes = parts.compactMap { part -> UInt8? in
            guard let byte = UInt8(part), String(byte) == part else { return nil }
            return byte
        }
        return bytes.count == 4 && (1...223).contains(bytes[0]) && bytes[0] != 127
    }

    static func validFingerprint(_ value: String) -> Bool {
        value.utf8.count == 64 && value.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    static func canContactOnLAN(_ host: String) -> Bool {
        guard validHost(host) else { return false }
        let parts = host.split(separator: ".").compactMap { UInt8($0) }
        if parts[0] == 10 || (parts[0] == 172 && (16...31).contains(parts[1])) ||
            (parts[0] == 192 && parts[1] == 168) || (parts[0] == 169 && parts[1] == 254) ||
            (parts[0] == 100 && (64...127).contains(parts[1])) { return true }
        // Some managed LANs use publicly numbered addresses. Accept them only
        // when they share an active Wi-Fi/Ethernet interface's actual subnet.
        var target = in_addr(), interfaces: UnsafeMutablePointer<ifaddrs>?
        guard inet_pton(AF_INET, host, &target) == 1, getifaddrs(&interfaces) == 0 else { return false }
        defer { freeifaddrs(interfaces) }
        var cursor = interfaces
        while let entry = cursor?.pointee {
            cursor = entry.ifa_next
            let name = String(cString: entry.ifa_name)
            guard name.hasPrefix("en") || name.hasPrefix("bridge"), entry.ifa_flags & UInt32(IFF_UP) != 0,
                  let sock = entry.ifa_addr, sock.pointee.sa_family == AF_INET, let mask = entry.ifa_netmask else { continue }
            let addr = UnsafeRawPointer(sock).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            let bits = UnsafeRawPointer(mask).assumingMemoryBound(to: sockaddr_in.self).pointee.sin_addr.s_addr
            if bits != 0, (addr & bits) == (target.s_addr & bits) { return true }
        }
        return false
    }

    static func validToken(_ value: String) -> Bool {
        value.utf8.count == 43 && value.utf8.allSatisfy {
            (48...57).contains($0) || (65...90).contains($0) || (97...122).contains($0) || $0 == 45 || $0 == 95
        }
    }
}
