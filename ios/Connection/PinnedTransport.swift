import CryptoKit
import Foundation
import Network
import Security

/// Sends HTTP/1.1 requests to the paired Mac over TLS and accepts only the Mac's pinned certificate.
///
/// Network.framework leaves the certificate decision to this class, so no request waits on the system's trust
/// service (trustd). URLSession asks trustd to evaluate every new connection's certificate, even one its delegate
/// accepted, and trustd can stay busy for seconds while it updates its own databases. A connection stays open for
/// the next request after a successful reply, as the Mac keeps it open for 15 seconds.
final class PinnedTransport: @unchecked Sendable {
    struct Reply {
        let status: Int
        let body: Data
    }

    let host: String
    let port: Int
    let fingerprint: String
    private let maxReply: Int
    private let queue = DispatchQueue(label: "dev.bunnyhop.mac-transport")
    // The fields below are read and written on the queue only.
    private var idle: [Channel] = []
    private var closed = false

    init(host: String, port: Int, fingerprint: String, maxReply: Int = 4 * 1024 * 1024) {
        self.maxReply = maxReply
        self.host = host
        self.port = port
        self.fingerprint = fingerprint
    }

    /// Send one request and return the Mac's reply. Header values must be printable ASCII. The request fails with a
    /// URLError when the Mac cannot be reached, its certificate does not match, or no full reply arrives in time.
    func send(_ method: String, _ path: String, headers: [(String, String)], body: Data?,
              timeout: TimeInterval) async throws -> Reply {
        let request = try message(method, path, headers: headers, body: body)
        let attempt = Attempt()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Reply, Error>) in
                queue.async {
                    attempt.continuation = continuation
                    let timer = DispatchWorkItem {
                        attempt.channel?.connection.cancel()
                        attempt.finish(.failure(URLError(.timedOut)))
                    }
                    attempt.timer = timer
                    self.queue.asyncAfter(deadline: .now() + timeout, execute: timer)
                    self.run(attempt, request, reuse: true)
                }
            }
        } onCancel: {
            queue.async {
                attempt.cancelled = true
                attempt.channel?.connection.cancel()
                attempt.finish(.failure(CancellationError()))
            }
        }
    }

    /// Send a POST request whose reply is a stream of lines, and return each line as it arrives, without its line end.
    /// The stream has a connection of its own. It fails with a URLError when the Mac cannot be reached or sends nothing
    /// for `silence` seconds, and with a MacHTTPError when the Mac answers with another status than 200. Ending the
    /// iteration closes the connection.
    func lines(_ path: String, headers: [(String, String)], body: Data, silence: TimeInterval) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { continuation in
            let request: Data
            do { request = try message("POST", path, headers: headers, body: body) }
            catch { return continuation.finish(throwing: error) }
            let listener = Listener(continuation)
            continuation.onTermination = { _ in self.queue.async { listener.finish(nil) } }
            queue.async { self.listen(listener, request, silence: silence) }
        }
    }

    /// Close the connections kept for later requests.
    func close() {
        queue.async {
            self.closed = true
            self.idle.forEach { $0.connection.cancel() }
            self.idle = []
        }
    }

    /// Whether the certificate the Mac sent is the pinned one and has not expired.
    func accepts(certificate der: Data, now: Date = Date()) -> Bool {
        let digest = SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
        // The pinned fingerprint identifies the Mac's exact certificate, and the TLS handshake has checked that the
        // Mac holds its private key, so only expiry remains. A phone whose clock runs behind the Mac's must not
        // reject a certificate the Mac made moments ago, so the start date is not checked.
        guard digest == fingerprint, let validity = Self.validity(der) else { return false }
        return now <= validity.end
    }

    /// One request on its way: the connection it uses and the caller waiting for its reply. Only the queue reads or
    /// writes its fields.
    private final class Attempt: @unchecked Sendable {
        var continuation: CheckedContinuation<Reply, Error>?
        var channel: Channel?
        var timer: DispatchWorkItem?
        var cancelled = false

        func finish(_ result: Result<Reply, Error>) {
            timer?.cancel()
            timer = nil
            continuation?.resume(with: result)
            continuation = nil
        }
    }

    /// One stream on its way: its connection, the caller reading its lines, and the timer that fails a silent Mac.
    /// Only the queue reads or writes its fields.
    private final class Listener: @unchecked Sendable {
        let continuation: AsyncThrowingStream<Data, Error>.Continuation
        var channel: Channel?
        var timer: DispatchWorkItem?
        var done = false

        init(_ continuation: AsyncThrowingStream<Data, Error>.Continuation) { self.continuation = continuation }

        func finish(_ error: Error?) {
            guard !done else { return }
            done = true
            timer?.cancel()
            timer = nil
            channel?.connection.cancel()
            continuation.finish(throwing: error)
        }
    }

    /// A TLS connection to the Mac, and whether its certificate check refused the Mac's certificate.
    private final class Channel {
        var connection: NWConnection!
        var refused = false
        var idleSince = DispatchTime.now()
    }

    private func run(_ attempt: Attempt, _ request: Data, reuse: Bool) {
        guard !attempt.cancelled else { return attempt.finish(.failure(CancellationError())) }
        let reused = reuse ? takeIdle() : nil
        let channel = reused ?? open()
        attempt.channel = channel
        var reader = ReplyReader(maxReply: maxReply)
        var replied = false
        let current = { attempt.continuation != nil && attempt.channel === channel }
        func fail(_ error: Error) {
            channel.connection.cancel()
            // The Mac closes a connection it kept open once it has waited long enough. A request sent on such a
            // connection gets no reply at all, and goes again on a new connection.
            if reused != nil && !replied && !attempt.cancelled { run(attempt, request, reuse: false) }
            else { attempt.finish(.failure(error)) }
        }
        func done(_ reply: Reply) {
            attempt.finish(.success(reply))
            // The Mac closes its side after any reply other than 200.
            if reply.status == 200, reader.keepAlive, !closed { keep(channel) } else { channel.connection.cancel() }
        }
        func receive() {
            channel.connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, ended, error in
                guard current() else { return }
                do {
                    if let data, !data.isEmpty {
                        replied = true
                        if let reply = try reader.read(data) { return done(reply) }
                    }
                    if ended {
                        if let reply = reader.end() { return done(reply) }
                        return fail(URLError(.networkConnectionLost))
                    }
                    if let error { return fail(self.failure(error, channel)) }
                    receive()
                } catch {
                    fail(error)
                }
            }
        }
        func start() {
            channel.connection.send(content: request, completion: .contentProcessed { error in
                if let error, current() { fail(self.failure(error, channel)) }
            })
            receive()
        }
        channel.connection.stateUpdateHandler = { state in
            guard current() else { return }
            switch state {
            case .ready: if reused == nil { start() }
            // A connection that waits has no route to the Mac, which the deck reports at once instead of waiting.
            case .waiting(let error), .failed(let error): fail(self.failure(error, channel))
            case .cancelled: fail(URLError(.networkConnectionLost))
            default: break
            }
        }
        if reused != nil { start() } else { channel.connection.start(queue: queue) }
    }

    /// The bytes of one HTTP/1.1 request. Header values must be printable ASCII.
    private func message(_ method: String, _ path: String, headers: [(String, String)], body: Data?) throws -> Data {
        var head = "\(method) \(path) HTTP/1.1\r\nHost: \(host):\(port)\r\n"
        var fields = headers
        if method == "POST" { fields.append(("Content-Length", String(body?.count ?? 0))) }
        for (name, value) in fields {
            guard value.utf8.allSatisfy({ (32...126).contains($0) }) else { throw ConnectionError("Invalid Mac action.") }
            head += "\(name): \(value)\r\n"
        }
        var request = Data((head + "\r\n").utf8)
        if let body { request.append(body) }
        return request
    }

    private func listen(_ listener: Listener, _ request: Data, silence: TimeInterval) {
        guard !listener.done, !closed else { return listener.finish(CancellationError()) }
        let channel = open()
        listener.channel = channel
        var reader = StreamReader(maxLine: maxReply)
        // Each arrival restarts the timer, which also limits how long connecting and the first line take.
        func wait() {
            listener.timer?.cancel()
            let timer = DispatchWorkItem { listener.finish(URLError(.timedOut)) }
            listener.timer = timer
            queue.asyncAfter(deadline: .now() + silence, execute: timer)
        }
        func receive() {
            channel.connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, ended, error in
                guard !listener.done else { return }
                do {
                    if let data, !data.isEmpty {
                        wait()
                        for line in try reader.read(data) { listener.continuation.yield(line) }
                    }
                    if ended { return listener.finish(reader.end()) }
                    if let error { return listener.finish(self.failure(error, channel)) }
                    receive()
                } catch {
                    listener.finish(error)
                }
            }
        }
        channel.connection.stateUpdateHandler = { state in
            guard !listener.done else { return }
            switch state {
            case .ready:
                channel.connection.send(content: request, completion: .contentProcessed { error in
                    if let error, !listener.done { listener.finish(self.failure(error, channel)) }
                })
                receive()
            case .waiting(let error), .failed(let error): listener.finish(self.failure(error, channel))
            case .cancelled: listener.finish(URLError(.networkConnectionLost))
            default: break
            }
        }
        wait()
        channel.connection.start(queue: queue)
    }

    private func open() -> Channel {
        let tls = NWProtocolTLS.Options()
        let security = tls.securityProtocolOptions
        sec_protocol_options_set_min_tls_protocol_version(security, .TLSv12)
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let channel = Channel()
        sec_protocol_options_set_verify_block(security, { [weak self, weak channel] metadata, _, complete in
            // The certificate the Mac sent comes first in the chain. Reading it does not involve trustd.
            var leaf: Data?
            _ = sec_protocol_metadata_access_peer_certificate_chain(metadata) { certificate in
                if leaf == nil { leaf = SecCertificateCopyData(sec_certificate_copy_ref(certificate).takeRetainedValue()) as Data }
            }
            let accepted = leaf.map { self?.accepts(certificate: $0) ?? false } ?? false
            if !accepted { channel?.refused = true }
            complete(accepted)
        }, queue)
        let parameters = NWParameters(tls: tls, tcp: tcp)
        parameters.prohibitedInterfaceTypes = [.cellular]
        channel.connection = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: UInt16(port)) ?? .https,
                                          using: parameters)
        return channel
    }

    private func keep(_ channel: Channel) {
        channel.idleSince = .now()
        channel.connection.stateUpdateHandler = { [weak self, weak channel] state in
            switch state {
            case .failed, .cancelled: self?.idle.removeAll { $0 === channel }
            default: break
            }
        }
        idle.append(channel)
    }

    /// The most recently used open connection, if one has been idle for under 10 seconds.
    private func takeIdle() -> Channel? {
        let fresh = DispatchTime.now() - 10
        for channel in idle where channel.idleSince < fresh { channel.connection.cancel() }
        idle.removeAll { $0.idleSince < fresh }
        return idle.popLast()
    }

    private func failure(_ error: NWError, _ channel: Channel) -> Error {
        if channel.refused { return URLError(.serverCertificateUntrusted) }
        switch error {
        case .tls: return URLError(.secureConnectionFailed)
        case .posix(.ETIMEDOUT): return URLError(.timedOut)
        case .posix(.ECONNRESET), .posix(.EPIPE), .posix(.ENOTCONN), .posix(.ECONNABORTED), .posix(.ECANCELED):
            return URLError(.networkConnectionLost)
        default: return URLError(.cannotConnectToHost)
        }
    }

    // Security.framework exposes a certificate's dates directly starting in iOS
    // 18. Read only the RFC 5280 TBSCertificate validity field on all versions so
    // a matching leaf must not have expired.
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

/// Reads one HTTP/1.1 reply from the bytes the Mac sends: the status line, the headers, and a body of at most
/// maxReply bytes.
struct ReplyReader {
    let maxReply: Int
    private var buffer = Data()
    private(set) var status = 0
    private var length: Int?
    private(set) var headRead = false
    /// Whether the connection can carry another request after this reply.
    private(set) var keepAlive = false

    init(maxReply: Int) { self.maxReply = maxReply }

    /// Add bytes as they arrive. Return the reply once it is complete.
    mutating func read(_ data: Data) throws -> PinnedTransport.Reply? {
        buffer.append(data)
        if !headRead {
            guard let end = buffer.range(of: Data("\r\n\r\n".utf8)) else {
                if buffer.count > 16_384 { throw ConnectionError("The Mac returned an invalid response.") }
                return nil
            }
            try readHead(String(decoding: buffer[..<end.lowerBound], as: UTF8.self))
            buffer = Data(buffer[end.upperBound...])
            headRead = true
        }
        if buffer.count > maxReply || (length ?? 0) > maxReply { throw ConnectionError("The Mac response is too large.") }
        guard let length, buffer.count >= length else { return nil }
        return PinnedTransport.Reply(status: status, body: Data(buffer.prefix(length)))
    }

    /// The reply when the Mac has closed the connection, which ends a body sent without a length.
    func end() -> PinnedTransport.Reply? {
        headRead && length == nil ? PinnedTransport.Reply(status: status, body: buffer) : nil
    }

    /// The body bytes that arrived after the head.
    var bodySoFar: Data { headRead ? buffer : Data() }

    private mutating func readHead(_ head: String) throws {
        let invalid = ConnectionError("The Mac returned an invalid response.")
        var lines = head.components(separatedBy: "\r\n")
        let start = lines.removeFirst().split(separator: " ", maxSplits: 2)
        guard start.count >= 2, start[0].hasPrefix("HTTP/1."), let code = Int(start[1]), (100...599).contains(code)
        else { throw invalid }
        status = code
        keepAlive = start[0] == "HTTP/1.1"
        for line in lines {
            guard let colon = line.firstIndex(of: ":") else { throw invalid }
            let name = line[..<colon].lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            switch name {
            case "content-length":
                guard length == nil, value.count <= 10, value.allSatisfy(\.isASCII), let count = Int(value), count >= 0
                else { throw invalid }
                length = count
            // The Mac never sends a chunked body.
            case "transfer-encoding": throw invalid
            case "connection": if value.lowercased() == "close" { keepAlive = false }
            default: break
            }
        }
        if length == nil { keepAlive = false }
    }
}

/// Reads a streamed HTTP/1.1 reply from the bytes the Mac sends: the status line and headers, then one line at a time.
/// A reply other than 200 is read whole and thrown as a MacHTTPError.
struct StreamReader {
    let maxLine: Int
    private var head: ReplyReader
    private var rest = Data()
    private var streaming = false

    init(maxLine: Int) {
        self.maxLine = maxLine
        head = ReplyReader(maxReply: maxLine)
    }

    /// Add bytes as they arrive. Return the lines they complete, without their line ends.
    mutating func read(_ data: Data) throws -> [Data] {
        if streaming {
            rest.append(data)
        } else {
            let reply = try head.read(data)
            guard head.headRead else { return [] }
            guard head.status == 200 else {
                if let reply { throw MacHTTPError(reply) }
                return []
            }
            streaming = true
            rest = head.bodySoFar
        }
        var lines: [Data] = []
        while let end = rest.firstIndex(of: UInt8(ascii: "\n")) {
            lines.append(Data(rest[rest.startIndex..<end]))
            rest = Data(rest[rest.index(after: end)...])
        }
        if rest.count > maxLine { throw ConnectionError("The Mac response is too large.") }
        return lines
    }

    /// The error that ends the stream when the Mac closes the connection.
    func end() -> Error {
        if !streaming, let reply = head.end() { return MacHTTPError(reply) }
        return URLError(.networkConnectionLost)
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
