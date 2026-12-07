import XCTest

final class DeckUITests: XCTestCase {
    func testFirstHopThenCreateLivePageRelaunchAndEditFromPage() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launch()
        let firstPage: String?
        if let invite = ProcessInfo.processInfo.environment["BUNNYHOP_UI_INVITE"] {
            firstPage = try exerciseFirstHop(app, invite: invite)
        } else {
            firstPage = nil
            if app.buttons["Set up later"].exists { app.buttons["Set up later"].tap() }
        }
        let suffix = String(UUID().uuidString.prefix(5))
        let initial = "Live " + suffix

        app.buttons["add-page"].tap()
        let name = app.textFields["Page name"]
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        try enableSwitch(app.switches["Live tmux windows"])
        name.tap()
        name.typeText(initial)
        app.buttons["Add"].tap()
        XCTAssertTrue(app.buttons[initial].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["add-button"].exists)

        app.terminate()
        app.launch()
        let page = app.buttons[initial]
        XCTAssertTrue(page.waitForExistence(timeout: 5))
        if let firstPage {
            let first = app.buttons[firstPage]
            XCTAssertTrue(appearsBefore(first, page))
            hold(page, thenDragTo: first)
            XCTAssertTrue(appearsBefore(page, first))
            app.terminate(); app.launch()
            XCTAssertTrue(page.waitForExistence(timeout: 5))
            XCTAssertTrue(appearsBefore(page, first))
        }
        hold(page)
        let rename = app.buttons["Rename page"]
        XCTAssertTrue(rename.waitForExistence(timeout: 5))
        rename.tap()
        let field = app.textFields["Name"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText(" Work")
        let renamed = try XCTUnwrap(field.value as? String)
        XCTAssertNotEqual(initial, renamed)
        app.buttons["Save"].tap()
        let saved = app.buttons[renamed]
        XCTAssertTrue(saved.waitForExistence(timeout: 5))
        hold(saved)
        app.buttons["Delete page"].tap()
        let confirm = app.alerts.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@", "confirm-delete", "Delete")).firstMatch
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        let removed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: saved)
        XCTAssertEqual(XCTWaiter.wait(for: [removed], timeout: 8), .completed)
        app.terminate(); app.launch()
        XCTAssertFalse(saved.exists)
    }

    private func appearsBefore(_ first: XCUIElement, _ second: XCUIElement) -> Bool {
        if abs(first.frame.midY - second.frame.midY) < 3 {
            return first.frame.midX < second.frame.midX
        }
        return first.frame.midY < second.frame.midY
    }

    func testTabletDeckReflowsAcrossRotation() throws {
        guard UIDevice.current.userInterfaceIdiom == .pad else { throw XCTSkip("iPad layout") }
        continueAfterFailure = false
        let titles = ["API server", "Mobile client", "Review queue", "Build output", "Companion", "UI tests",
                      "Release notes", "Shell", "Design system", "Docs preview", "Web client", "Local services"]
        let pins = titles.enumerated().map { index, title in
            ["id": UUID().uuidString, "name": title, "kind": "tmux window", "route": "/tmux/741-900/$0:@\(index)"]
        }
        let workspace = UUID().uuidString
        let pages: [[String: Any]] = ["Workspace", "Live terminals", "Personal", "Reading"].enumerated().map { i, name in
            ["id": i == 0 ? workspace : UUID().uuidString, "name": name, "live": i == 1,
             "source": [:], "pins": i == 0 ? pins : []]
        }
        let data = try JSONSerialization.data(withJSONObject: ["pages": pages, "selected": workspace])
        // Supply a saved deck through Foundation's argument domain, just for this launch.
        let app = XCUIApplication()
        let hex = data.map { String(format: "%02x", $0) }.joined()
        app.launchArguments = ["-dev.bunnyhop.deck.v1", "<" + hex + ">"]
        app.launch()
        defer { XCUIDevice.shared.orientation = .portrait }

        let page = app.buttons["Workspace"], mic = app.buttons["dictate"]
        let tiles = pins.map { app.buttons["pin-" + $0["id"]!] }
        for orientation in [UIDeviceOrientation.portrait, .landscapeLeft] {
            XCUIDevice.shared.orientation = orientation
            XCTAssertTrue(tiles[0].waitForExistence(timeout: 5))
            XCTAssertTrue(page.isSelected)
            let boardLabels = app.staticTexts.matching(identifier: "Workspace").allElementsBoundByIndex
            XCTAssertTrue(boardLabels.allSatisfy { page.frame.intersects($0.frame) },
                          "The board name should appear only in its navigation button.")
            let width = app.windows.firstMatch.frame.width
            if width >= 940 {
                XCTAssertLessThan(page.frame.maxX, tiles[0].frame.minX)
                XCTAssertLessThan(mic.frame.maxX, tiles[0].frame.minX)
            } else {
                XCTAssertLessThan(page.frame.maxY, tiles[0].frame.minY)
                XCTAssertGreaterThan(mic.frame.minY, tiles[0].frame.maxY)
            }
            if width >= 700 {
                XCTAssertEqual(tiles[0].frame.midY, tiles[2].frame.midY, accuracy: 2)
                XCTAssertLessThan(tiles[0].frame.maxX, tiles[1].frame.minX)
            }
            XCTAssertTrue(app.buttons["add-button"].exists)
            capture(orientation == .portrait ? "iPad portrait deck" : "iPad landscape deck")
        }
        let personal = app.buttons["Personal"], reading = app.buttons["Reading"]
        hold(personal, thenDragTo: reading)
        XCTAssertTrue(appearsBefore(reading, personal))
        personal.tap()
        XCTAssertTrue(personal.isSelected)
        XCTAssertTrue(app.buttons["add-button"].isHittable)
        page.tap()
        XCTAssertTrue(tiles[0].isHittable)
    }

    private func exerciseFirstHop(_ app: XCUIApplication, invite: String) throws -> String {
        XCTAssertTrue(app.staticTexts["Pair your Mac"].waitForExistence(timeout: 8))
        capture("Pair your Mac")
        app.buttons["Set up later"].tap()
        let resume = app.buttons["Continue setup"]
        XCTAssertTrue(resume.waitForExistence(timeout: 10))
        app.terminate(); app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 10))
        let ready = XCTNSPredicateExpectation(predicate: NSPredicate(format: "hittable == true"), object: resume)
        XCTAssertEqual(XCTWaiter.wait(for: [ready], timeout: 10), .completed)
        resume.tap()
        let paste = app.buttons["Paste pairing link"]
        XCTAssertTrue(paste.waitForExistence(timeout: 15), "Resuming setup should show the pairing screen.")
        paste.tap()
        let link = app.secureTextFields["Paste pairing link"]
        XCTAssertTrue(link.waitForExistence(timeout: 5))
        link.tap(); link.typeText(invite + "\n")
        app.buttons["Pair with this Mac"].tap()

        let choose = app.buttons["Notes"], create = app.buttons["Create page and button"]
        XCTAssertTrue(choose.waitForExistence(timeout: 20))
        XCTAssertFalse(app.buttons["Closed app"].exists)
        XCTAssertFalse(create.isEnabled)
        choose.tap()
        let name = app.textFields["Page name"]
        name.tap()
        name.typeText(" deck")
        // The simulator can publish intermediate accessibility values even after
        // typeText returns. Wait for the complete edit before using it as the
        // expected persisted page name.
        let typed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value CONTAINS %@", "deck"), object: name)
        XCTAssertEqual(XCTWaiter.wait(for: [typed], timeout: 10), .completed, name.debugDescription)
        name.typeText("\n")
        let pageName = try XCTUnwrap(name.value as? String).trimmingCharacters(in: .whitespacesAndNewlines)
        XCTAssertTrue(pageName.contains("deck"))
        capture("Make your first button")
        create.tap()
        XCTAssertTrue(app.staticTexts["Try your first hop"].waitForExistence(timeout: 5))
        app.terminate(); app.launch()
        XCTAssertTrue(app.buttons[pageName].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Try your first hop"].exists)
        waitUntilConnected(app)
        capture("Try your first hop")
        let pin = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pin-'")).firstMatch
        pin.tap()
        XCTAssertTrue(app.staticTexts["Open Notes on your Mac and try again."].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Try your first hop"].exists)
        pin.tap()
        let notice = app.staticTexts["First hop complete. Use + to add another button."]
        XCTAssertTrue(notice.waitForExistence(timeout: 10))
        let dismiss = app.buttons["dismiss-notice"]
        XCTAssertTrue(dismiss.isHittable)
        XCTAssertGreaterThanOrEqual(dismiss.frame.width, 44)
        XCTAssertGreaterThanOrEqual(dismiss.frame.height, 44)
        XCTAssertEqual(dismiss.frame.minX, notice.frame.maxX, accuracy: 10)
        dismiss.tap()
        XCTAssertFalse(notice.exists)
        XCTAssertTrue(pin.exists)
        app.terminate(); app.launch()
        XCTAssertTrue(pin.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Try your first hop"].exists)
        XCTAssertFalse(app.buttons["Continue setup"].exists)
        waitUntilConnected(app)
        hold(pin)
        let rename = app.buttons["Rename button"]
        XCTAssertTrue(rename.waitForExistence(timeout: 5))
        rename.tap()
        let field = app.textFields["Name"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        XCTAssertEqual(field.value as? String, "Notes")
        field.tap(); field.typeText(" draft")
        XCUIDevice.shared.orientation = .landscapeLeft
        XCTAssertEqual(field.value as? String, "Notes draft")
        XCUIDevice.shared.orientation = .portrait
        XCTAssertEqual(field.value as? String, "Notes draft")
        app.buttons["Cancel"].tap()
        XCTAssertTrue(field.waitForNonExistence(timeout: 5), "Cancel should close the rename editor.")
        try exerciseChatAndDictation(app)
        app.buttons["setup"].tap()
        app.buttons["Disconnect"].tap()
        app.alerts.buttons["Disconnect"].tap()
        app.buttons["Done"].tap()
        return pageName
    }

    private func exerciseChatAndDictation(_ app: XCUIApplication) throws {
        app.buttons["add-button"].tap()
        app.buttons["Mac app or window"].tap()
        app.buttons["Refresh"].tap()
        let codex = app.buttons["Codex"]
        XCTAssertTrue(codex.waitForExistence(timeout: 20), "The Mac app list should finish loading after a refresh.")
        codex.tap()
        app.buttons["Choose a Codex chat"].tap()
        let choice = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Design review")).firstMatch
        XCTAssertTrue(choice.waitForExistence(timeout: 8))
        choice.tap()
        let notes = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pin-' AND label == 'Notes'")).firstMatch
        let chat = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'pin-' AND label CONTAINS 'Design review'")).firstMatch
        func waitLabel(_ element: XCUIElement, _ value: String) {
            let expectation = XCTNSPredicateExpectation(predicate: NSPredicate(format: "label CONTAINS %@", value), object: element)
            XCTAssertEqual(XCTWaiter.wait(for: [expectation], timeout: 12), .completed, value)
        }
        waitLabel(chat, "Codex Working")
        chat.tap()
        waitLabel(chat, "Codex Ready")
        XCTAssertGreaterThan(chat.frame.midX, notes.frame.midX)
        hold(chat, thenDragTo: notes)
        XCTAssertLessThan(chat.frame.midX, notes.frame.midX)
        app.terminate(); app.launch()
        XCTAssertTrue(chat.waitForExistence(timeout: 8))
        waitLabel(chat, "Codex Ready")
        XCTAssertLessThan(chat.frame.midX, notes.frame.midX)

        let mic = app.buttons["dictate"]
        mic.tap(); waitLabel(mic, "Finish dictation")
        mic.tap(); waitLabel(mic, "Dictate")
        app.buttons["setup"].tap()
        let mode = app.descendants(matching: .any).matching(identifier: "dictation-mode").firstMatch
        if !mode.isHittable { app.swipeUp() }
        mode.tap()
        app.buttons["Hold to dictate"].tap()
        let send = app.switches["dictation-return"]
        if !send.isHittable { app.swipeUp() }
        try enableSwitch(send)
        app.buttons["Done"].tap()
        waitLabel(mic, "Hold to dictate")
        mic.press(forDuration: 0.8)
        waitLabel(mic, "Hold to dictate")
    }

    private func enableSwitch(_ control: XCUIElement) throws {
        XCTAssertEqual(try XCTUnwrap(control.value as? String), "0")
        // Depending on the OS, SwiftUI exposes either a UISwitch or a form
        // row containing one. Let XCTest hit-test the control before trying
        // the trailing toggle on layouts where the label itself isn't tappable.
        let inner = control.descendants(matching: .switch).firstMatch
        let target = inner.exists && inner.isHittable ? inner : control
        XCTAssertTrue(target.isHittable, "The switch is covered: " + control.debugDescription)
        target.tap()
        let isOn = NSPredicate(format: "value == '1'")
        if XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: isOn, object: control)], timeout: 3) == .completed { return }
        guard control.value as? String == "0" else {
            return XCTFail("Unexpected switch state: " + control.debugDescription)
        }
        control.coordinate(withNormalizedOffset: CGVector(dx: 1, dy: 0.5))
            .withOffset(CGVector(dx: -25, dy: 0)).tap()
        let enabled = XCTNSPredicateExpectation(predicate: isOn, object: control)
        XCTAssertEqual(XCTWaiter.wait(for: [enabled], timeout: 8), .completed, control.debugDescription)
    }

    /// Hold a button until its menu opens, or drag it once the hold starts. The app opens the menu after a 0.45 s hold,
    /// and a busy simulator can deliver the press late, so the test holds well past that.
    private func hold(_ button: XCUIElement, thenDragTo target: XCUIElement? = nil) {
        if let target { button.press(forDuration: 1.5, thenDragTo: target) } else { button.press(forDuration: 1.5) }
    }

    /// Wait until the app has connected to the Mac and shown its first reply, which enables the dictate button.
    private func waitUntilConnected(_ app: XCUIApplication) {
        let online = XCTNSPredicateExpectation(predicate: NSPredicate(format: "enabled == true"), object: app.buttons["dictate"])
        XCTAssertEqual(XCTWaiter.wait(for: [online], timeout: 15), .completed)
    }

    private func capture(_ name: String) {
        let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        image.name = name; image.lifetime = .keepAlways; add(image)
    }
}
