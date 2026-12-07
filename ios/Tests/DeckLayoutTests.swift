import XCTest
@testable import BunnyHop

final class DeckLayoutTests: XCTestCase {
    private func pin(_ name: String) -> DeckPin { DeckPin(name: name, kind: "Mac app", route: "/apps/" + name) }
    private let safari = MacEntry(id: "com.apple.Safari", name: "Safari", running: true, location: nil, tmux: nil,
                                  sessionName: nil, sessionKey: nil)

    func testDeletingTheSelectedPageSelectsThePageThatTakesItsPlace() {
        var layout = DeckLayout()
        layout.addPage("One", live: false)
        layout.addPage("Two", live: false)
        layout.addPage("Three", live: false)
        let ids = layout.pages.map(\.id)
        layout.select(ids[1])
        layout.deletePage(ids[1])
        XCTAssertEqual(layout.selected, ids[2])
        layout.deletePage(ids[2])
        XCTAssertEqual(layout.selected, ids[0])
        layout.deletePage(ids[0])
        XCTAssertNil(layout.selected)
    }

    func testRemovingTheGuidesButtonOrPageEndsTheGuide() throws {
        var layout = DeckLayout(firstHop: FirstHop(appID: "com.apple.Safari"))
        layout.createFirstButton(safari)
        let page = try XCTUnwrap(layout.page)
        XCTAssertEqual(layout.firstHop?.pinID, page.pins.first?.id)
        layout.removePin(page.pins[0].id, from: page.id)
        XCTAssertNil(layout.firstHop)

        var other = DeckLayout(firstHop: FirstHop(appID: "com.apple.Safari"))
        other.createFirstButton(safari)
        other.deletePage(other.pages[0].id)
        XCTAssertNil(other.firstHop)
    }

    func testAMovedButtonTakesTheOtherButtonsPlaceAmongTheVisibleOnes() {
        var layout = DeckLayout()
        layout.addPage("Apps", live: false)
        let id = layout.pages[0].id
        for name in ["a", "b", "c"] { layout.addPin(pin(name), to: id) }
        let visible = layout.pages[0].buttons(liveWindows: []).map(\.id)
        layout.moveButton("/apps/c", to: "/apps/a", on: id, visible: visible)
        XCTAssertEqual(layout.pages[0].buttons(liveWindows: []).map(\.id), ["/apps/c", "/apps/a", "/apps/b"])
        layout.addPin(pin("a"), to: id)
        XCTAssertEqual(layout.pages[0].pins.count, 3, "A second button for the same route is refused")
    }

    func testOnlyChangesToWhatTheSelectedPageShowsReadThePageAfresh() {
        var layout = DeckLayout()
        layout.addPage("One", live: true)
        layout.addPage("Two", live: false)
        let ids = layout.pages.map(\.id)
        var next = layout
        next.renamePage(ids[1], to: "Renamed")
        next.setSource(ids[0], TmuxSource(tab: nil, session: "work"))
        XCTAssertFalse(next.showsAnotherPage(than: layout))
        next.setLive(ids[1], true)
        XCTAssertTrue(next.showsAnotherPage(than: layout))
        next = layout
        next.select(ids[0])
        XCTAssertTrue(next.showsAnotherPage(than: layout))
    }
}
