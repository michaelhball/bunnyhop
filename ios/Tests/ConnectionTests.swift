import CryptoKit
import Foundation
import Security
import XCTest
@testable import BunnyHop

final class ConnectionTests: XCTestCase {
    let token = String(repeating: "a", count: 43)
    let digest = String(repeating: "f", count: 64)
    var code: String { "bunnyhop://pair?host=192.168.1.30&port=47832&fp=\(digest)&invite=\(token)" }

    func testParsesExactPairingFieldsOnly() throws {
        let invite = try PairingInvite.parse(code)
        XCTAssertEqual(invite.host, "192.168.1.30")
        XCTAssertEqual(invite.port, 47832)
        XCTAssertEqual(invite.fingerprint, digest)
        XCTAssertEqual(invite.invite, token)
        for invalid in [code + "&host=192.168.1.30", code + "#fragment", code + "&other=a",
                        code.replacingOccurrences(of: "192.168.1.30", with: "127.0.0.1"),
                        code.replacingOccurrences(of: "192.168.1.30", with: "local.example"),
                        code.replacingOccurrences(of: "192.168.1.30", with: "192.168.01.30"),
                        code.replacingOccurrences(of: "47832", with: "65536"),
                        code.replacingOccurrences(of: "pair?", with: "user@pair?"),
                        code.replacingOccurrences(of: "&fp=", with: "&fp=%20"),
                        String(code.dropLast())] {
            XCTAssertThrowsError(try PairingInvite.parse(invalid))
        }
    }

    func testMacVersionCheckAcceptsTheRequiredVersionAndNewerOnly() {
        for current in [MacVersion.required, "0.0.100", "0.1", "1.0.0"] {
            XCTAssertTrue(MacVersion.isCurrent(current), current)
        }
        for outdated in ["0.0.22", "0.0.9", "", "0.0.x", "0..23", nil] as [String?] {
            XCTAssertFalse(MacVersion.isCurrent(outdated), outdated ?? "nil")
        }
    }

    func testTrustRequiresExactLeafAndCurrentValidity() async throws {
        let der = try XCTUnwrap(Data(base64Encoded: certificate, options: .ignoreUnknownCharacters))
        let cert = try XCTUnwrap(SecCertificateCreateWithData(nil, der as CFData))
        var result: SecTrust?
        XCTAssertEqual(SecTrustCreateWithCertificates(cert, SecPolicyCreateBasicX509(), &result), errSecSuccess)
        let trust = try XCTUnwrap(result)
        let hash = SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
        let right = PinnedTransport(host: "192.168.1.30", port: 47832, fingerprint: hash)
        let wrong = PinnedTransport(host: "192.168.1.30", port: 47832, fingerprint: digest)
        let valid = Date(timeIntervalSince1970: 1_830_297_600) // January 2028
        XCTAssertTrue(right.accepts(trust: trust, now: valid))
        XCTAssertFalse(wrong.accepts(trust: trust, now: valid))
        // A phone whose clock runs behind the Mac's still trusts the pinned certificate. An expired one is refused.
        XCTAssertTrue(right.accepts(trust: trust, now: Date(timeIntervalSince1970: 0)))
        XCTAssertFalse(right.accepts(trust: trust, now: Date(timeIntervalSince1970: 2_524_608_000)))
        XCTAssertNil(PinnedTransport.validity(Data(der.prefix(20))))
        XCTAssertNil(right.configuration().urlCredentialStorage)
        XCTAssertNil(right.configuration().httpCookieStorage)
        XCTAssertFalse(right.configuration().httpShouldSetCookies)
        XCTAssertFalse(right.configuration().allowsCellularAccess)
    }

    func testReplySizeLimitWithAndWithoutContentLength() async throws {
        let transport = PinnedTransport(host: "fixture.invalid", port: 443, fingerprint: digest, maxReply: 8)
        let config = transport.configuration()
        config.protocolClasses = [SizeFixture.self]
        let session = URLSession(configuration: config, delegate: transport, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        for path in ["announced", "streamed", "fits"] {
            let url = try XCTUnwrap(URL(string: "https://fixture.invalid/" + path))
            do {
                let (data, _) = try await transport.payload(for: URLRequest(url: url), using: session)
                XCTAssertEqual(path, "fits")
                XCTAssertEqual(String(decoding: data, as: UTF8.self), "12345678")
            } catch {
                XCTAssertNotEqual(path, "fits")
                XCTAssertEqual(error.localizedDescription, "The Mac response is too large.")
            }
        }
    }

    // Public, self-signed test certificate. No private key is part of the fixture.
    private let certificate = """
MIICwjCCAaoCCQCdNYRjiTr/SjANBgkqhkiG9w0BAQsFADAjMSEwHwYDVQQDDBhidW5ueS1ob3At
dHJhbnNwb3J0LXRlc3QwHhcNMjYxMjAzMTkxMDI3WhcNMzYxMTMwMTkxMDI3WjAjMSEwHwYDVQQD
DBhidW5ueS1ob3AtdHJhbnNwb3J0LXRlc3QwggEiMA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIB
AQDazH1FCpVc3KtqvF8CxaXtfTkjzAwHaZI9+IILD5qWpAzA8WgNjDM/UKNqcLOusoUQ9jORTFkJ
OaXzLw9bylhNawJAO/449mEoCuiaLjrlC57rGYbr9kUGItHhJOWUiQRL28AycOD0ix8GwRgKVvx+
rSq7vOOn/raA9QpcMYscMCpFkxSIKuCWNUa+x4l86Ch/5l1TalFlaCjWEVndEoXONwPfmDr4ZHWX
XNNEXwT28lHezedX3jkE7zJjxSh2Pqrn3QN5fNEhCbxMhETzG7PN9a+/v9SOFsD9cOOWmDR0+IOJ
xXxl1K7x2CXW64vn/XiACYYXvf6MaCYIx+o++sfxAgMBAAEwDQYJKoZIhvcNAQELBQADggEBAKfv
+LZwgO62uqUgaZXEasznYAZHhfzLqdipxe6oDLTPS9/bYTVQ/7rgAqnV4SDzWbTrsiiZc5WC4iqI
h+Exqf+Q3T/S7Re+9ES+HGIsLr3knK15LEismE/Lh4jMH0nK+qKFAbhQkmuz/JqzrRj2mzr/2TuU
g/gPwIU3dAt2Z802KaDQNZ6YXkJYZJ6Wu93qdHHnhee/AGrCSL2i4aKT501rbjYvueyVt/AQDxTv
YAVfmDG+uQy22zhL3/MT9hbgpKgY93FaXQvZ8YBhbib9YXxhEnh/MZ2/qCqgoJrf1fnADIosclJ1
XW0pD4BDYskay7XX1LE5letjgHlZapo5umU=
"""
}

// In-memory replies exercise URLSession's delegate callbacks using at most nine bytes.
private final class SizeFixture: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { request.url?.host == "fixture.invalid" }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        guard let url = request.url else { return }
        let length: Int = switch url.lastPathComponent { case "announced": 9; case "fits": 8; default: -1 }
        let response = URLResponse(url: url, mimeType: "text/plain", expectedContentLength: length, textEncodingName: "utf-8")
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data("1234".utf8))
        client?.urlProtocol(self, didLoad: Data((url.lastPathComponent == "fits" ? "5678" : "56789").utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
