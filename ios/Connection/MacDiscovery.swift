import Darwin
import Foundation

@MainActor
final class MacDiscovery: NSObject, @preconcurrency NetServiceBrowserDelegate, @preconcurrency NetServiceDelegate {
    private let browser = NetServiceBrowser()
    private var services: [NetService] = []
    private var expectedName = ""
    private var port = 0
    private var found: [String] = []
    private var timeout: Task<Void, Never>?
    private var settled: Task<Void, Never>?
    private var pending: CheckedContinuation<[String], Error>?

    func addresses(fingerprint: String, port: Int) async throws -> [String] {
        try await withTaskCancellationHandler {
            try Task.checkCancellation()
            return try await withCheckedThrowingContinuation { continuation in
                pending = continuation
                expectedName = "bunny-hop-" + fingerprint.prefix(24)
                self.port = port
                browser.delegate = self
                browser.searchForServices(ofType: "_bunny-hop._tcp.", inDomain: "local.")
                timeout = Task {
                    do { try await Task.sleep(nanoseconds: 5_000_000_000) } catch { return }
                    finish(.success(found))
                }
            }
        } onCancel: {
            Task { @MainActor in self.finish(.failure(CancellationError())) }
        }
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        let name = service.name
        let alternate = name.hasPrefix(expectedName + " (") && name.hasSuffix(")") &&
            name.dropFirst(expectedName.count + 2).dropLast().allSatisfy(\.isNumber)
        guard pending != nil, services.count < 8, name == expectedName || alternate else { return }
        services.append(service)
        service.delegate = self
        service.resolve(withTimeout: 3)
    }

    func netServiceDidResolveAddress(_ sender: NetService) {
        guard pending != nil, sender.port == port else { return }
        for data in sender.addresses ?? [] where data.count >= MemoryLayout<sockaddr_in>.size {
            var address = sockaddr_in()
            _ = withUnsafeMutableBytes(of: &address) { data.copyBytes(to: $0) }
            guard address.sin_family == AF_INET else { continue }
            var ip = address.sin_addr
            var text = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            guard inet_ntop(AF_INET, &ip, &text, socklen_t(text.count)) != nil else { continue }
            let host = String(cString: text)
            if PairingInvite.validHost(host), !found.contains(host), found.count < 4 { found.append(host) }
        }
        guard !found.isEmpty, settled == nil else { return }
        settled = Task {
            do { try await Task.sleep(nanoseconds: 150_000_000) } catch { return }
            finish(.success(found))
        }
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didNotSearch errorDict: [String: NSNumber]) {
        finish(.failure(ConnectionError("Local network discovery is unavailable. Check local network access for bunnyhop in Settings.")))
    }

    private func finish(_ result: Result<[String], Error>) {
        guard let continuation = pending else { return }
        pending = nil
        timeout?.cancel(); settled?.cancel()
        browser.delegate = nil; browser.stop()
        for service in services { service.delegate = nil; service.stop() }
        continuation.resume(with: result)
    }
}
