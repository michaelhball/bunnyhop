import XCTest
@testable import BunnyHop

/// The companion's replies to the phone's requests, written by mac/tests/phone_replies.py from the real Deck on the
/// stand-in Mac. A Mac test fails while the file differs from what the companion sends.
final class MacRepliesTests: XCTestCase {
    private let workTab = "AAAAAAAA-0000-4000-8000-000000000001"
    private let logsTab = "AAAAAAAA-0000-4000-8000-000000000003"

    private func entry(_ name: String) throws -> [String: Any] {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("mac/tests/fixtures/mac_replies.json")
        let replies = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any])
        return try XCTUnwrap(replies[name] as? [String: Any])
    }
    private func reply(_ name: String) throws -> [String: Any] { try XCTUnwrap(entry(name)["reply"] as? [String: Any]) }

    func testALivePageShowsItsSessionsWindowsAndTheirAgents() throws {
        let state = try decodePayload(DeckSnapshot.self, reply("state"))
        XCTAssertEqual(state.sessionKey, "42-100/$0")
        XCTAssertEqual(state.windows.map(\.name), ["editor", "api", "review", "tests"])
        XCTAssertEqual(state.windows.first?.detail, "work · window 0 · zsh")
        XCTAssertEqual(state.windows.map(\.activity), [nil, AgentActivity(agent: "claude", status: "waiting"),
            AgentActivity(agent: "codex", status: "waiting"), AgentActivity(agent: "program", status: "busy", program: "python3")])
        XCTAssertEqual(Set(state.windows.map { TmuxSource.sessionKey(from: $0.pinRoute) }), [state.sessionKey])
        XCTAssertEqual(state.pinWindows?.map(\.name), ["editor", "api", "review", "tests", "notes"])
        XCTAssertEqual(state.focusedButton(on: ["/apps/com.apple.Notes", "/tmux/42-100/$0:@1"]), "/tmux/42-100/$0:@1")
        XCTAssertTrue(MacVersion.isCurrent(state.macVersion))
        XCTAssertFalse(state.chooseSource)
    }

    func testButtonsShowTheirChatsSessionsAndTabsStatus() throws {
        let state = try decodePayload(DeckSnapshot.self, reply("state"))
        XCTAssertEqual(state.codexActivity?["cccccccc-1111-4111-8111-0123456789ab"], "busy")
        XCTAssertEqual(state.claudeCodeActivity?["dddddddd-2222-4222-8222-0123456789ab"], "waiting")
        XCTAssertEqual(state.openCodeActivity?["ses_Op3nC0deOp3nC0deOp3nC0deAb"], "idle")
        XCTAssertEqual(state.tabActivity?[logsTab.lowercased()]?.activity,
                       AgentActivity(agent: "program", status: "busy", program: "python3"))
    }

    func testAPageWithoutASessionAsksForOne() throws {
        let state = try decodePayload(DeckSnapshot.self, reply("chooseSession"))
        XCTAssertTrue(state.chooseSource)
        XCTAssertTrue(state.windows.isEmpty)
        XCTAssertFalse(state.notice?.isEmpty ?? true)
    }

    func testITermTabsNameTheirTmuxSessions() throws {
        let tabs = try decodePayload([MacEntry].self, try XCTUnwrap(reply("tabs")["tabs"]))
        XCTAssertEqual(tabs.map(\.tmux), [true, true, false])
        XCTAssertEqual(tabs.map(\.sessionName), ["work", "play", nil])
        XCTAssertEqual(tabs.first?.source, TmuxSource(tab: workTab, session: "42-100/$0"))
    }

    func testFocusRenameAndGoneTargets() throws {
        XCTAssertEqual(try reply("focus")["focusRoutes"] as? [String], ["/tmux/42-100/$0:@1"])
        XCTAssertEqual(try reply("rename")["name"] as? String, "server")
        XCTAssertEqual(try entry("hop")["status"] as? Int, 200)
        for name in ["missingWindow", "missingTab"] {
            // The phone offers Pick again for a 410 and shows the Mac's reason.
            XCTAssertEqual(try entry(name)["status"] as? Int, 410)
            XCTAssertFalse((try reply(name)["error"] as? String ?? "").isEmpty)
        }
    }
}
