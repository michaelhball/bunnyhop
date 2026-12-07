import Foundation

/// The changes a person makes to the deck's pages and buttons. The store saves each change and reads the page afresh
/// when the change selects another page or changes what the selected page shows.
extension DeckLayout {
    var page: DeckPage? { pages.first { $0.id == selected } }

    mutating func select(_ id: UUID?) {
        guard pages.contains(where: { $0.id == id }) else { return }
        selected = id
    }

    mutating func addPage(_ name: String, live: Bool) {
        if pages.isEmpty { firstHop = nil }
        let page = DeckPage(name: name, live: live)
        pages.append(page)
        selected = page.id
    }

    /// Continue the first-hop guide on the page that holds its button.
    mutating func resumeFirstHop() {
        firstHop?.paused = false
        if let id = firstHop?.pinID, let owner = pages.first(where: { $0.pins.contains { $0.id == id } }) { selected = owner.id }
    }

    /// Make the first page with one button for the app the guide chose, and point the guide at that button.
    mutating func createFirstButton(_ app: MacEntry) {
        guard let guide = firstHop, !guide.paused, pages.isEmpty, guide.appID == app.id,
              app.running != false, safeID(app.id) else { return }
        let name = guide.pageName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return }
        let pin = DeckPin(name: app.name, kind: "Mac app", route: "/apps/" + app.id)
        let page = DeckPage(name: name, live: false, pins: [pin])
        pages.append(page)
        selected = page.id
        firstHop?.pinID = pin.id
    }

    mutating func movePage(_ from: UUID, to: UUID) {
        guard from != to, let source = pages.firstIndex(where: { $0.id == from }),
              let destination = pages.firstIndex(where: { $0.id == to }) else { return }
        pages.insert(pages.remove(at: source), at: destination)
    }

    /// Move a button to another button's place among the buttons the page shows, given by route in visible.
    mutating func moveButton(_ from: String, to: String, on id: UUID, visible: [String]) {
        guard from != to, visible.contains(from), visible.contains(to) else { return }
        changePage(id) { page in
            var seen = Set<String>()
            var order = ((page.buttonOrder ?? []) + visible).filter { seen.insert($0).inserted }
            guard let source = order.firstIndex(of: from), let destination = order.firstIndex(of: to) else { return }
            order.remove(at: source)
            order.insert(from, at: destination)
            page.buttonOrder = order
        }
    }

    mutating func renamePage(_ id: UUID, to value: String) { changePage(id) { $0.name = value } }
    mutating func setLive(_ id: UUID, _ live: Bool) { changePage(id) { $0.live = live } }
    mutating func setSource(_ id: UUID, _ source: TmuxSource) { changePage(id) { $0.source = source } }

    /// Delete a page. When it was selected, the page that takes its place is selected.
    mutating func deletePage(_ id: UUID) {
        guard let i = pages.firstIndex(where: { $0.id == id }) else { return }
        if pages[i].pins.contains(where: { $0.id == firstHop?.pinID }) { firstHop = nil }
        pages.remove(at: i)
        if selected == id { selected = pages.isEmpty ? nil : pages[min(i, pages.count - 1)].id }
    }

    /// Add a button unless the page already has one that opens the same route.
    mutating func addPin(_ pin: DeckPin, to id: UUID) {
        changePage(id) { if !($0.pins.contains { $0.route == pin.route }) { $0.pins.append(pin) } }
    }

    /// Point a button at a new target and keep its place. A tmux window button shows its window's name, so it takes
    /// the new window's name. Other buttons keep theirs. Refuse a target another button on the page has.
    @discardableResult
    mutating func replacePin(_ pin: UUID, on page: UUID, with target: DeckPin) -> Bool {
        var replaced = false
        changePage(page) { value in
            guard let index = value.pins.firstIndex(where: { $0.id == pin }),
                  !value.pins.contains(where: { $0.id != pin && $0.route == target.route }) else { return }
            let old = value.pins[index]
            let name = target.route.hasPrefix("/tmux/") ? target.name : old.name
            value.pins[index] = DeckPin(id: old.id, name: name, kind: target.kind, route: target.route, source: target.source)
            // The saved order names buttons by route, so the new route takes the old one's place.
            value.buttonOrder = value.buttonOrder?.filter { $0 != target.route }.map { $0 == old.route ? target.route : $0 }
            replaced = true
        }
        return replaced
    }

    mutating func renamePin(_ pin: UUID, on page: UUID, to name: String) {
        changePage(page) { value in
            guard let index = value.pins.firstIndex(where: { $0.id == pin }) else { return }
            value.pins[index].name = name
        }
    }

    mutating func removePin(_ pin: UUID, from page: UUID) {
        if firstHop?.pinID == pin { firstHop = nil }
        changePage(page) { $0.pins.removeAll { $0.id == pin } }
    }

    /// Whether the other layout selects another page, or shows the selected page from another source.
    func showsAnotherPage(than other: DeckLayout) -> Bool {
        selected != other.selected || page?.live != other.page?.live || page?.source != other.page?.source
    }

    private mutating func changePage(_ id: UUID, _ edit: (inout DeckPage) -> Void) {
        guard let i = pages.firstIndex(where: { $0.id == id }) else { return }
        edit(&pages[i])
    }
}
