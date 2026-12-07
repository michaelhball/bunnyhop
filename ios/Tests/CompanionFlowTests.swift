import Foundation
import XCTest
@testable import BunnyHop

final class CompanionFlowTests: XCTestCase {
    func testFocusSelectsTheMostSpecificVisibleButton() throws {
        let routes = ["/apps/demo/tab_42", "/apps/demo/browser_8", "/apps/demo"]
        let snapshot = try decodePayload(DeckSnapshot.self, ["page": [:], "buttons": [:], "focus": routes])
        XCTAssertEqual(snapshot.focusedButton(on: routes.reversed()), routes[0])
        XCTAssertEqual(snapshot.focusedButton(on: [routes[2], routes[1]]), routes[1])
        XCTAssertEqual(snapshot.focusedButton(on: [routes[2]]), routes[2])
        XCTAssertNil(snapshot.focusedButton(on: ["/apps/other"]))
        XCTAssertNil(DeckSnapshot().focusedButton(on: routes))
    }

    @MainActor
    func testPinnedPairingAndOrderedCrossSessionHop() async throws {
        #if targetEnvironment(simulator)
        guard let link = ProcessInfo.processInfo.environment["BUNNYHOP_FIXTURE_INVITE"] else {
            throw XCTSkip("Run ios/test_simulator.py with a disposable iPhone simulator to exercise the TLS companion.")
        }
        guard try MacConnection.saved() == nil else {
            XCTFail("The simulator already has a pairing. Use an unpaired test simulator.")
            return
        }
        let invite = try PairingInvite.parse(link)
        let mismatched = (invite.fingerprint.first == "0" ? "1" : "0") + invite.fingerprint.dropFirst()
        let wrong = PairingInvite(host: invite.host, port: invite.port, fingerprint: String(mismatched), invite: invite.invite)
        defer { try? MacConnection.forget() }
        var rejected = false
        do { _ = try await MacConnection.pair(wrong) }
        catch { rejected = true }
        XCTAssertTrue(rejected, "An incorrect certificate pin must fail before the invite is sent.")
        XCTAssertNil(try MacConnection.saved())

        let suite = "bunny-hop-fixture-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let legacyPage = DeckPage(name: "Existing deck", live: false)
        let legacy = DeckLayout(pages: [legacyPage], selected: legacyPage.id)
        defaults.set(try JSONEncoder().encode(legacy), forKey: "dev.bunnyhop.deck.v1")
        let store = DeckStore(defaults: defaults)
        try await store.pair(invite)
        XCTAssertEqual(store.layout, legacy)
        do {
            _ = try await MacConnection.pair(invite)
            XCTFail("The Mac accepted an already redeemed pairing invite.")
        } catch let error as MacHTTPError {
            XCTAssertEqual(error.status, 401)
        }
        let keychainMac = try XCTUnwrap(MacConnection.saved())
        XCTAssertEqual(keychainMac.identityFingerprint, invite.fingerprint)
        let entries = try await store.entries("/tabs", key: "tabs")
        let work = try XCTUnwrap(entries.first { $0.sessionName == "Work" }?.source)
        let other = try XCTUnwrap(entries.first { $0.sessionName == "Personal" }?.source)
        XCTAssertNotEqual(work, other)
        let available = try await store.loadWindows(other)
        let target = try XCTUnwrap(available.windows.first?.pinRoute)
        let pin = DeckPin(name: "Other window", kind: "tmux window", route: target, source: other)

        store.addPage("Work deck", live: true)
        let page = try XCTUnwrap(store.page?.id)
        store.setSource(page, work)
        store.addPin(pin, to: page)
        let chat = DeckPin(name: "Design review", kind: "Codex chat", route: "/chat/codex/CAFECAFE-1111-4111-8111-0123456789AB")
        store.addPin(chat, to: page)
        let session = DeckPin(name: "Release notes", kind: "Claude Code session",
                              route: "/chat/claude-code/C0DEC0DE-2222-4222-8222-0123456789AB")
        store.addPin(session, to: page)
        let tab = DeckPin(name: "Training", kind: "iTerm tab", route: "/tab/7AB7AB7A-3333-4333-8333-0123456789AB")
        store.addPin(tab, to: page)
        let openCode = DeckPin(name: "Refactor parser", kind: "OpenCode session",
                               route: "/chat/opencode/ses_Op3nC0deOp3nC0deOp3nC0deAb")
        store.addPin(openCode, to: page)
        // A fresh store uses both the Keychain credentials and the saved mixed page.
        let reopened = DeckStore(defaults: defaults)
        XCTAssertEqual(reopened.page?.source, work)
        XCTAssertEqual(reopened.page?.pins.first, pin)
        reopened.setActive(true)
        defer { reopened.setActive(false) }
        try await waitUntil { reopened.connected && reopened.snapshot.sessionKey == work.session }
        XCTAssertEqual(reopened.snapshot.focusRoutes, [target])
        XCTAssertEqual(reopened.snapshot.windows.map(\.name), ["Work window"])
        XCTAssertEqual(reopened.activity(for: pin), AgentActivity(agent: "claude", status: "waiting"))
        XCTAssertEqual(reopened.activity(for: chat), AgentActivity(agent: "codex", status: "busy"))
        XCTAssertEqual(chat.appID, "com.openai.codex")
        XCTAssertEqual(reopened.activity(for: session), AgentActivity(agent: "claude", status: "waiting"))
        XCTAssertEqual(session.appID, "com.anthropic.claudefordesktop")
        XCTAssertEqual(reopened.activity(for: tab), AgentActivity(agent: "program", status: "busy", program: "python3"))
        XCTAssertEqual(reopened.activity(for: tab)?.agent, "python3")
        XCTAssertEqual(reopened.activity(for: openCode), AgentActivity(agent: "opencode", status: "busy"))
        XCTAssertEqual(openCode.appID, "ai.opencode.desktop")
        reopened.tap(pin.route, source: pin.source)
        reopened.dictateTap()
        try await waitUntil { reopened.snapshot.notice == "Fixture hop then dictate complete." }
        reopened.dictateTap()
        XCTAssertTrue(reopened.actionNotice.isEmpty)
        XCTAssertEqual(reopened.activity(for: chat)?.status, "idle")
        // The companion acknowledges the chat hop, then reports its old focus
        // twice before the new title arrives. The old ring must never reappear.
        var seen: [[String]] = []
        let watch = reopened.$snapshot.sink { seen.append($0.focusRoutes ?? []) }
        defer { watch.cancel() }
        reopened.tap(chat.route.lowercased())
        XCTAssertEqual(reopened.snapshot.focusRoutes, [])
        try await waitUntil { reopened.snapshot.focusedButton(on: [chat.route]) == chat.route }
        XCTAssertFalse(seen.dropFirst().contains(where: { $0.contains(target) }))
        #else
        throw XCTSkip("This test uses an isolated simulator Keychain.")
        #endif
    }

    @MainActor
    func testOfflineRecoveryStaleWindowAndRevokedPhone() async throws {
        guard let link = ProcessInfo.processInfo.environment["BUNNYHOP_RECOVERY_INVITE"] else {
            throw XCTSkip("Requires the disposable companion fixture.")
        }
        let invite = try PairingInvite.parse(link)
        let suite = "bunnyhop-recovery-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite); try? MacConnection.forget() }
        let store = DeckStore(defaults: defaults)
        try await store.pair(invite)
        let control = try XCTUnwrap(MacConnection.saved())
        let tabs = try await store.entries("/tabs", key: "tabs")
        let other = try XCTUnwrap(tabs.first { $0.sessionName == "Personal" }?.source)
        let available = try await store.loadWindows(other)
        let route = try XCTUnwrap(available.windows.first?.pinRoute)
        store.addPage("Mixed", live: false)
        let page = try XCTUnwrap(store.page?.id)
        let pin = DeckPin(name: "Other window", kind: "tmux window", route: route, source: other)
        store.addPin(pin, to: page)
        store.setActive(true)
        defer { store.setActive(false) }
        try await waitUntil { store.connected && store.activity(for: pin)?.status == "waiting" }
        _ = try await control.request("/fixture/offline", post: true)
        store.retry()
        try await waitUntil { !store.connected && store.connectionNotice.contains("unavailable") }
        XCTAssertNil(store.activity(for: pin))
        do {
            try await store.renameWindow(route, to: "Offline draft", source: other)
            XCTFail("An offline edit was accepted.")
        } catch { XCTAssertTrue(error.localizedDescription.contains("Reconnect")) }
        store.tap(route, source: other)
        XCTAssertTrue(store.connectionNotice.contains("Reconnect"))
        _ = try await control.request("/fixture/online", post: true)
        try await waitUntil { store.connected }
        XCTAssertTrue(store.connectionNotice.isEmpty)
        XCTAssertTrue(store.actionNotice.isEmpty)
        XCTAssertEqual(store.page?.pins.first?.name, "Other window")

        _ = try await control.request("/fixture/stale", post: true)
        do {
            try await store.renameWindow(route, to: "Preserve draft", source: other)
            XCTFail("A closed window was renamed.")
        } catch { XCTAssertTrue(error.localizedDescription.contains("closed")) }
        _ = try await control.request("/fixture/restore", post: true)
        let renamed = "Build #2 🐇"
        try await store.renameWindow(route, to: renamed, source: other)
        try await waitUntil { store.page?.pins.first?.name == renamed }
        store.setActive(false)
        XCTAssertNil(store.activity(for: pin))
        store.setActive(true)
        try await waitUntil { store.connected && store.activity(for: pin)?.status == "waiting" }

        // If a target closes, a queued Dictate must never start in the previous app.
        store.tap("/apps/org.example.Notes")
        store.dictateTap()
        try await waitUntil { store.actionNotice.contains("Open Notes") && store.recording == nil }
        let events = try await control.request("/fixture/events")
        XCTAssertEqual(events["recording"] as? [String], [])

        store.sendDictation = true
        store.startDictation()
        let deadline = Date().addingTimeInterval(10)
        while try await control.request("/fixture/events")["recording"] as? [String] != ["prepareSend", "start"] {
            guard Date() < deadline else { throw DeckFailure("Recording never started.") }
            try await Task.sleep(nanoseconds: 80_000_000)
        }
        store.setActive(false)
        store.setActive(true)
        try await waitUntil { store.connected }
        let stopDeadline = Date().addingTimeInterval(10)
        while try await control.request("/fixture/events")["recording"] as? [String] != ["prepareSend", "start", "stop"] {
            guard Date() < stopDeadline else { throw DeckFailure("Backgrounding must stop without sending Return.") }
            try await Task.sleep(nanoseconds: 80_000_000)
        }

        let next = try await control.request("/fixture/revoke", post: true)
        store.retry()
        try await waitUntil { !store.paired && !store.connected }
        XCTAssertNil(try MacConnection.saved())
        XCTAssertEqual(store.page?.pins.first?.name, renamed)
        do {
            _ = try await control.request("/state")
            XCTFail("Revoked credentials were accepted.")
        } catch let error as MacHTTPError { XCTAssertEqual(error.status, 401) }
        let fresh = PairingInvite(host: invite.host, port: invite.port, fingerprint: invite.fingerprint,
                                  invite: try XCTUnwrap(next["invite"] as? String))
        let firstDeck = store.layout
        let second = try PairingInvite.parse(XCTUnwrap(ProcessInfo.processInfo.environment["BUNNYHOP_SECOND_MAC_INVITE"]))
        XCTAssertEqual(second.host, invite.host)
        XCTAssertNotEqual(second.fingerprint, invite.fingerprint)
        try await store.pair(second)
        XCTAssertTrue(store.layout.pages.isEmpty)
        store.addPage("Personal laptop", live: false)
        let personalPage = try XCTUnwrap(store.page?.id)
        store.addPin(DeckPin(name: "Finder", kind: "app", route: "/apps/com.apple.finder"), to: personalPage)
        store.addPage("Reading", live: false)
        store.select(personalPage)
        let personalDeck = store.layout
        let secondMac = try XCTUnwrap(MacConnection.saved())
        let newCode = try await secondMac.request("/fixture/revoke", post: true)
        try store.forget()
        XCTAssertEqual(DeckStore(defaults: defaults).layout, personalDeck)
        try await store.pair(fresh)
        try await waitUntil { store.connected }
        XCTAssertEqual(store.layout, firstDeck)
        XCTAssertEqual(store.page?.id, page)
        XCTAssertEqual(store.page?.pins.first?.route, route)
        do {
            try await store.pair(second)
            XCTFail("An expired invitation switched decks.")
        } catch let error as MacHTTPError { XCTAssertEqual(error.status, 401) }
        XCTAssertEqual(store.layout, firstDeck)
        XCTAssertEqual(DeckStore(defaults: defaults).layout, firstDeck)
        let secondAgain = PairingInvite(host: second.host, port: second.port, fingerprint: second.fingerprint,
                                        invite: try XCTUnwrap(newCode["invite"] as? String))
        try await store.pair(secondAgain)
        XCTAssertEqual(store.layout, personalDeck)
        XCTAssertEqual(DeckStore(defaults: defaults).layout, personalDeck)
    }

    @MainActor private func waitUntil(_ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(18)
        while !condition() {
            guard Date() < deadline else { throw DeckFailure("Timed out waiting for the fixture's verified state.") }
            try await Task.sleep(nanoseconds: 80_000_000)
        }
    }
}
