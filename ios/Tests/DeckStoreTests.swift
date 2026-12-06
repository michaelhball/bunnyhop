import XCTest
@testable import BunnyHop

final class DeckStoreTests: XCTestCase {
    func testWindowsNameTheirAgent() throws {
        let json = """
        [{"target": "$1:@1", "pinRoute": "/tmux/1-1/$1:@1", "name": "api", "detail": "", "active": false,
          "agentStatus": "waiting", "agent": "codex"},
         {"target": "$1:@2", "pinRoute": "/tmux/1-1/$1:@2", "name": "web", "detail": "", "active": false,
          "agentStatus": "busy", "agent": "claude"},
         {"target": "$1:@3", "pinRoute": "/tmux/1-1/$1:@3", "name": "job", "detail": "", "active": false,
          "agentStatus": "busy", "agent": "program", "program": "python3"},
         {"target": "$1:@4", "pinRoute": "/tmux/1-1/$1:@4", "name": "shell", "detail": "", "active": false}]
        """
        let windows = try JSONDecoder().decode([LiveWindow].self, from: Data(json.utf8))
        XCTAssertEqual(windows.map(\.activity), [AgentActivity(agent: "codex", status: "waiting"),
            AgentActivity(agent: "claude", status: "busy"), AgentActivity(agent: "program", status: "busy", program: "python3"), nil])
        XCTAssertEqual(windows.compactMap(\.activity?.agent), ["Codex", "Claude", "python3"])
    }

    @MainActor
    func testFirstHopDraftAndLegacyEmptyDeck() throws {
        let suite = "bunny-hop-onboarding-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let fresh = DeckStore(defaults: defaults)
        XCTAssertEqual(fresh.layout.firstHop, FirstHop())
        fresh.editFirstHop { $0.paused = true; $0.pageName = "Studio"; $0.appID = "org.example.Notes" }
        let resumed = DeckStore(defaults: defaults)
        XCTAssertEqual(resumed.layout.firstHop, fresh.layout.firstHop)
        resumed.resumeFirstHop()
        XCTAssertEqual(resumed.layout.firstHop?.paused, false)
        XCTAssertTrue(resumed.layout.pages.isEmpty)
        resumed.addPage("My own layout", live: false)
        XCTAssertNil(DeckStore(defaults: defaults).layout.firstHop)
        defaults.set(Data(#"{"pages":[]}"#.utf8), forKey: "dev.bunnyhop.deck.v1")
        XCTAssertNil(DeckStore(defaults: defaults).layout.firstHop)
    }

    @MainActor
    func testOrderAndDictationSettingsSurviveRelaunch() throws {
        let suite = "bunnyhop-order-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = DeckStore(defaults: defaults)
        store.addPage("Work", live: true)
        let work = try XCTUnwrap(store.page?.id)
        store.addPage("Home", live: false)
        let home = try XCTUnwrap(store.page?.id)
        store.movePage(home, to: work)
        store.addPin(DeckPin(name: "Finder", kind: "app", route: "/apps/Finder"), to: work)
        let window = try decodePayload(LiveWindow.self, ["target": "$1:@2", "name": "Build", "detail": "", "active": false, "pinRoute": "/tmux/1-2/$1:@2"])
        store.moveButton(window.id, to: "/apps/Finder", on: work, visible: ["/apps/Finder", window.id])
        store.holdToDictate = true; store.sendDictation = true
        let reopened = DeckStore(defaults: defaults)
        XCTAssertEqual(reopened.layout.pages.map(\.id), [home, work])
        XCTAssertEqual(reopened.page?.id, home)
        let page = try XCTUnwrap(reopened.layout.pages.last)
        XCTAssertEqual(page.buttons(liveWindows: []).map(\.id), ["/apps/Finder"])
        XCTAssertEqual(page.buttons(liveWindows: [window]).map(\.id), [window.id, "/apps/Finder"])
        XCTAssertTrue(reopened.holdToDictate && reopened.sendDictation)
    }

    @MainActor
    func testIndependentPagesAndPinSourcesSurviveRelaunch() throws {
        let suite = "bunny-hop-tests-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DeckStore(defaults: defaults)
        XCTAssertTrue(store.layout.pages.isEmpty)
        let work = TmuxSource(tab: UUID().uuidString, session: "42-100/$0")
        let personal = TmuxSource(tab: UUID().uuidString, session: "42-100/$1")
        store.addPage("Work", live: true)
        let workPage = try XCTUnwrap(store.page?.id)
        store.setSource(workPage, work)
        store.addPage("Personal", live: true)
        let otherPage = try XCTUnwrap(store.page?.id)
        store.setSource(otherPage, personal)

        let window = DeckPin(name: "Build", kind: "tmux window", route: "/tmux/42-100/$1:@2", source: personal)
        store.addPin(window, to: workPage)
        store.addPin(window, to: workPage)
        store.addPin(DeckPin(name: "Vara", kind: "Brave window", route: "/apps/com.brave.Browser/window/25"), to: workPage)
        store.select(workPage)
        store.renamePage(workPage, to: "Work 🐇")
        let restored = DeckStore(defaults: defaults)
        XCTAssertEqual(restored.page?.source, work)
        XCTAssertEqual(restored.page?.pins.count, 2)
        XCTAssertEqual(restored.page?.pins.first?.source, personal)
        XCTAssertEqual(restored.page?.pins.last?.appID, "com.brave.Browser")
        XCTAssertEqual(restored.layout, store.layout)
        restored.deletePage(workPage)
        XCTAssertEqual(DeckStore(defaults: defaults).page?.id, otherPage)
    }

    @MainActor
    func testPickAgainKeepsTheButtonNameAndPlaceAndRefusesADuplicate() throws {
        let suite = "bunny-hop-tests-" + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DeckStore(defaults: defaults)
        store.addPage("Work", live: false)
        let page = try XCTUnwrap(store.page?.id)
        let tab = DeckPin(name: "Docs", kind: "Brave Browser tab", route: "/apps/com.brave.Browser/tab_42_123.000_7")
        let other = DeckPin(name: "Mail", kind: "Brave Browser tab", route: "/apps/com.brave.Browser/tab_42_123.000_8")
        store.addPin(tab, to: page)
        store.addPin(other, to: page)
        // The person moved Mail before Docs.
        store.moveButton(other.route, to: tab.route, on: page, visible: [tab.route, other.route])
        let picked = DeckPin(name: "Picked title", kind: "Brave Browser tab", route: "/apps/com.brave.Browser/tab_77_456.000_3")
        XCTAssertTrue(store.replacePin(tab.id, on: page, with: picked))
        XCTAssertEqual(store.page?.buttonOrder, [other.route, picked.route])
        let replaced = try XCTUnwrap(DeckStore(defaults: defaults).page?.pins.first)
        XCTAssertEqual([replaced.id.uuidString, replaced.name, replaced.route], [tab.id.uuidString, "Docs", picked.route])
        XCTAssertFalse(store.replacePin(tab.id, on: page, with: other))
        XCTAssertEqual(store.page?.pins.map(\.route), [picked.route, other.route])
        // A tmux window button shows its window's name, so it takes the picked window's name.
        let window = DeckPin(name: "logs", kind: "tmux window", route: "/tmux/77-456/$4:@8")
        XCTAssertTrue(store.replacePin(other.id, on: page, with: window))
        XCTAssertEqual(store.page?.pins.last?.name, "logs")
    }
}
