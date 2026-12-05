import XCTest
@testable import BunnyHop

final class DeckPresentationTests: XCTestCase {
    private func layout(_ width: CGFloat, _ height: CGFloat, tablet: Bool = true,
                        accessible: Bool = false, tileWidth: CGFloat = 178) -> DeckPresentation {
        DeckPresentation(size: CGSize(width: width, height: height), tablet: tablet,
                         accessibleText: accessible, preferredTileWidth: tileWidth)
    }

    func testMiniPortraitLandscapeAndLargeIPad() {
        let mini = layout(744, 1090)
        XCTAssertFalse(mini.usesSidebar)
        XCTAssertEqual(mini.columns, 3)
        let rotated = layout(1090, 744)
        XCTAssertTrue(rotated.usesSidebar)
        XCTAssertEqual(rotated.columns, 4)
        XCTAssertEqual(layout(1366, 1024).columns, 5)
    }

    func testNarrowWindowsAndLargerTextKeepTilesReadable() {
        XCTAssertEqual(layout(320, 700).columns, 2)
        XCTAssertEqual(layout(300, 700).columns, 1)
        XCTAssertFalse(layout(744, 700).usesSidebar)
        XCTAssertEqual(layout(744, 700, tileWidth: 250).columns, 2)
        XCTAssertEqual(layout(1024, 800, accessible: true).columns, 1)
        XCTAssertFalse(layout(1024, 800, accessible: true).usesSidebar)
        XCTAssertFalse(layout(1024, 350).usesSidebar)
        XCTAssertEqual(layout(850, 390, tablet: false).columns, 2)
    }
}
