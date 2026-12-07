import CryptoKit
import Foundation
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

    func testTrustRequiresExactLeafAndCurrentValidity() throws {
        let der = try XCTUnwrap(Data(base64Encoded: certificate, options: .ignoreUnknownCharacters))
        let hash = SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
        let right = PinnedTransport(host: "192.168.1.30", port: 47832, fingerprint: hash)
        let wrong = PinnedTransport(host: "192.168.1.30", port: 47832, fingerprint: digest)
        let valid = Date(timeIntervalSince1970: 1_830_297_600) // January 2028
        XCTAssertTrue(right.accepts(certificate: der, now: valid))
        XCTAssertFalse(wrong.accepts(certificate: der, now: valid))
        // A phone whose clock runs behind the Mac's still trusts the pinned certificate. An expired one is refused.
        XCTAssertTrue(right.accepts(certificate: der, now: Date(timeIntervalSince1970: 0)))
        XCTAssertFalse(right.accepts(certificate: der, now: Date(timeIntervalSince1970: 2_524_608_000)))
        XCTAssertNil(PinnedTransport.validity(Data(der.prefix(20))))
    }

    func testReplySizeLimitWithAndWithoutContentLength() throws {
        func read(_ head: String, _ parts: [String]) throws -> String? {
            var reader = ReplyReader(maxReply: 8)
            for part in [head + "\r\n"] + parts {
                if let reply = try reader.read(Data(part.utf8)) { return String(decoding: reply.body, as: UTF8.self) }
            }
            return reader.end().map { String(decoding: $0.body, as: UTF8.self) }
        }
        let ok = "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
        XCTAssertEqual(try read(ok + "Content-Length: 8\r\n", ["1234", "5678"]), "12345678")
        XCTAssertEqual(try read(ok, ["1234", "5678"]), "12345678")
        for (head, parts) in [(ok + "Content-Length: 9\r\n", ["1234"]), (ok, ["1234", "56789"])] {
            XCTAssertThrowsError(try read(head, parts)) { error in
                XCTAssertEqual(error.localizedDescription, "The Mac response is too large.")
            }
        }
    }

    func testRepliesKeepTheConnectionOnlyWhenTheMacCan() throws {
        func reader(_ head: String) throws -> ReplyReader {
            var reader = ReplyReader(maxReply: 64)
            XCTAssertNotNil(try reader.read(Data((head + "\r\n{}").utf8)))
            return reader
        }
        XCTAssertTrue(try reader("HTTP/1.1 200 OK\r\nContent-Length: 2\r\n").keepAlive)
        XCTAssertFalse(try reader("HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 2\r\n").keepAlive)
        XCTAssertFalse(try reader("HTTP/1.0 200 OK\r\nContent-Length: 2\r\n").keepAlive)
        var split = ReplyReader(maxReply: 64)
        XCTAssertNil(try split.read(Data("HTTP/1.1 410 Gone\r\nContent-Len".utf8)))
        let reply = try XCTUnwrap(try split.read(Data("gth: 2\r\n\r\n{}".utf8)))
        XCTAssertEqual(reply.status, 410)
        for invalid in ["HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n", "HTTP/2 200\r\n",
                        "HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n", "HTTP/1.1 OK\r\n"] {
            var reader = ReplyReader(maxReply: 64)
            XCTAssertThrowsError(try reader.read(Data((invalid + "\r\n").utf8)), invalid)
        }
    }

    func testFailedRequestsReadAsWhatAPersonCanDo() {
        XCTAssertEqual(describe(URLError(.timedOut)),
                       "Mac unavailable. Check your local Wi-Fi and that your VPN allows local connections.")
        XCTAssertEqual(describe(URLError(.serverCertificateUntrusted)),
                       "Couldn’t verify the Mac’s certificate. Check its address or scan a fresh pairing code.")
        XCTAssertEqual(describe(MacHTTPError(status: 410, errorDescription: "The tmux window is gone.")), "The tmux window is gone.")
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
