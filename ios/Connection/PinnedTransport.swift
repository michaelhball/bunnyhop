import CryptoKit
import Foundation
import Security

final class PinnedTransport: NSObject, URLSessionDataDelegate {
    private let maxReply: Int
    private final class Reply {
        let finish: CheckedContinuation<(Data, URLResponse), Error>
        var bytes = Data()
        var response: URLResponse?
        var error: Error?
        init(_ finish: CheckedContinuation<(Data, URLResponse), Error>) { self.finish = finish }
    }
    private let lock = NSLock()
    private var replies: [Int: Reply] = [:]

    let host: String
    let port: Int
    let fingerprint: String

    init(host: String, port: Int, fingerprint: String, maxReply: Int = 4 * 1024 * 1024) {
        self.maxReply = maxReply
        self.host = host
        self.port = port
        self.fingerprint = fingerprint
    }

    func configuration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.waitsForConnectivity = false
        config.allowsCellularAccess = false
        config.tlsMinimumSupportedProtocolVersion = .TLSv12
        config.connectionProxyDictionary = ["HTTPEnable": false, "HTTPSEnable": false, "SOCKSEnable": false,
                                            "ProxyAutoConfigEnable": false, "ProxyAutoDiscoveryEnable": false]
        return config
    }

    func payload(for request: URLRequest, using session: URLSession) async throws -> (Data, URLResponse) {
        let task = session.dataTask(with: request)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { finish in
                lock.lock()
                guard !Task.isCancelled else {
                    lock.unlock(); task.cancel(); finish.resume(throwing: CancellationError()); return
                }
                replies[task.taskIdentifier] = Reply(finish)
                lock.unlock()
                task.resume()
            }
        } onCancel: { task.cancel() }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        lock.lock()
        let reply = replies[dataTask.taskIdentifier]
        let allow = reply != nil && response.expectedContentLength <= maxReply
        reply?.response = response
        if !allow { reply?.error = ConnectionError("The Mac response is too large.") }
        lock.unlock()
        completionHandler(allow ? .allow : .cancel)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock()
        guard let reply = replies[dataTask.taskIdentifier], reply.error == nil else { lock.unlock(); return }
        if data.count > maxReply - reply.bytes.count {
            reply.error = ConnectionError("The Mac response is too large.")
            lock.unlock()
            dataTask.cancel()
        } else {
            reply.bytes.append(data)
            lock.unlock()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        lock.lock()
        let reply = replies.removeValue(forKey: task.taskIdentifier)
        lock.unlock()
        guard let reply else { return }
        if let error = reply.error ?? error { reply.finish.resume(throwing: error) }
        else if let response = reply.response { reply.finish.resume(returning: (reply.bytes, response)) }
        else { reply.finish.resume(throwing: ConnectionError("The Mac returned no response.")) }
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let space = challenge.protectionSpace
        guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust, !space.isProxy(),
              space.host == host, space.port == port, let trust = space.serverTrust, accepts(trust: trust)
        else { completionHandler(.cancelAuthenticationChallenge, nil); return }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func accepts(trust: SecTrust, now: Date = Date()) -> Bool {
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = chain.first else { return false }
        let der = SecCertificateCopyData(leaf) as Data
        let digest = SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
        // The pinned fingerprint identifies the Mac, so only expiry counts. A phone whose clock runs behind the Mac's
        // must not reject a certificate the Mac made moments ago, so the chain is checked as of the certificate's
        // start when the phone's clock is earlier.
        guard digest == fingerprint, let validity = Self.validity(der), now <= validity.end,
              SecTrustSetPolicies(trust, SecPolicyCreateBasicX509()) == errSecSuccess,
              SecTrustSetAnchorCertificates(trust, [leaf] as CFArray) == errSecSuccess,
              SecTrustSetAnchorCertificatesOnly(trust, true) == errSecSuccess,
              SecTrustSetNetworkFetchAllowed(trust, false) == errSecSuccess,
              SecTrustSetVerifyDate(trust, max(now, validity.start) as CFDate) == errSecSuccess else { return false }
        // The companion generates a self-signed identity. Its scanned leaf hash
        // authenticates the peer even when its local network address changes.
        return SecTrustEvaluateWithError(trust, nil)
    }

    // Security.framework exposes a certificate's dates directly starting in iOS
    // 18. Read only the RFC 5280 TBSCertificate validity field on all versions so
    // even a matching, explicitly anchored leaf must not have expired.
    static func validity(_ der: Data) -> (start: Date, end: Date)? {
        var certificate = DER(Array(der)[...])
        guard var outer = certificate.take(0x30), var tbs = outer.take(0x30) else { return nil }
        if tbs.bytes.first == 0xa0, tbs.take(0xa0) == nil { return nil }
        guard tbs.take(0x02) != nil, tbs.take(0x30) != nil, tbs.take(0x30) != nil,
              var validity = tbs.take(0x30), let start = validity.time(), let end = validity.time(),
              validity.bytes.isEmpty, start <= end else { return nil }
        return (start, end)
    }
}

private struct DER {
    var bytes: ArraySlice<UInt8>
    init(_ bytes: ArraySlice<UInt8>) { self.bytes = bytes }

    mutating func take(_ tag: UInt8) -> DER? {
        guard bytes.popFirst() == tag, let first = bytes.popFirst() else { return nil }
        var length = Int(first)
        if first >= 128 {
            let size = Int(first & 0x7f)
            guard (1...4).contains(size), bytes.count >= size, bytes.first != 0 else { return nil }
            length = bytes.prefix(size).reduce(0) { $0 * 256 + Int($1) }
            guard length >= 128 else { return nil }
            bytes = bytes.dropFirst(size)
        }
        guard bytes.count >= length else { return nil }
        let result = DER(bytes.prefix(length))
        bytes = bytes.dropFirst(length)
        return result
    }

    mutating func time() -> Date? {
        guard let tag = bytes.first, tag == 0x17 || tag == 0x18, let field = take(tag),
              field.bytes.count == (tag == 0x17 ? 13 : 15), field.bytes.last == 90,
              field.bytes.dropLast().allSatisfy({ (48...57).contains($0) }) else { return nil }
        var text = String(decoding: field.bytes, as: UTF8.self)
        if tag == 0x17 { text = (text.prefix(2) >= "50" ? "19" : "20") + text }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.dateFormat = "yyyyMMddHHmmss'Z'"
        format.isLenient = false
        guard let date = format.date(from: text), format.string(from: date) == text else { return nil }
        return date
    }
}
