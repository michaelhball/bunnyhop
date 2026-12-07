import Foundation
import Combine
import UIKit

@MainActor
final class DeckStore: ObservableObject {
    @Published private(set) var layout = DeckLayout()
    @Published private(set) var snapshot = DeckSnapshot()
    @Published private(set) var connected = false
    @Published private(set) var host: String?
    @Published private(set) var connectionID = 0
    @Published private(set) var connectionNotice = ""
    @Published var actionNotice = ""
    /// A tapped button whose tab, window, or session the Mac no longer finds. The deck offers to pick it again.
    @Published var missingTarget: MissingTarget?
    @Published private(set) var macNotice = ""

    @Published var holdToDictate: Bool {
        didSet { defaults.set(holdToDictate, forKey: "holdToDictate"); abandonDictation() }
    }
    @Published var sendDictation: Bool {
        didSet { defaults.set(sendDictation, forKey: "sendDictation") }
    }
    @Published private(set) var recording: String?
    private var keepRecording: Task<Void, Never>?

    func dictateTap() {
        if recording != nil { finishDictation() } else { startDictation() }
    }
    func startDictation() {
        guard active, connected, recording == nil else { return }
        let token = UUID().uuidString.lowercased()
        recording = token
        let verb = sendDictation ? "start-send" : "start"
        enqueue("/mic/\(token)/\(verb)", source: nil, name: nil) { [weak self] result in
            guard let self else { return }
            if case .failure(let failure) = result {
                if self.recording == token { self.clearRecording() }
                if self.active { self.actionNotice = describe(failure) }
            } else if self.recording == token { self.scheduleKeep(token) }
        }
    }
    private func scheduleKeep(_ token: String) {
        keepRecording = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 3_500_000_000) } catch { return }
            guard let self, self.recording == token, self.active else { return }
            self.enqueue("/mic/\(token)/keep", source: nil, name: nil) { [weak self] result in
                guard let self, self.recording == token else { return }
                if case .failure(let problem) = result { self.clearRecording(); self.actionNotice = describe(problem) }
                else { self.scheduleKeep(token) }
            }
        }
    }
    private func clearRecording() { keepRecording?.cancel(); keepRecording = nil; recording = nil }
    func finishDictation(submit: Bool = true) {
        guard let token = recording else { return }
        clearRecording()
        tap("/mic/\(token)/" + (submit ? "finish" : "stop"))
    }
    private func abandonDictation() {
        guard let token = recording else { return }
        clearRecording()
        if let mac { Task { _ = try? await mac.request("/mic/\(token)/stop", post: true) } }
    }


    private let defaults: UserDefaults
    private var layoutKey = "dev.bunnyhop.deck.v1"
    private var mac: MacConnection?
    private var active = false
    private var stream: Task<Void, Never>?
    /// The page the open stream reports, and a state that arrived while a tap was on its way to the Mac.
    private var streaming: Subscription?
    private var held: DeckSnapshot?
    private var revision = 0
    /// The button just tapped, whose outline waits until the Mac reports its target in front or the deadline passes.
    private var awaitingFocus: String?
    private var focusDeadline: TimeInterval = 0
    private var observedFocus: [String]?
    private var focusCheck: Task<Void, Never>?
    private var nextDiscovery = Date.distantPast
    private var sending = false
    private var commandEpoch = 0
    private var changingAddress = false
    private var pairing = false
    private var firstHopSending = false
    private let icons = MacIcons()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        holdToDictate = defaults.bool(forKey: "holdToDictate")
        sendDictation = defaults.bool(forKey: "sendDictation")
        do {
            mac = try MacConnection.saved()
            host = mac?.host
        } catch { connectionNotice = describe(error) }
        openDeck(for: mac?.identityFingerprint)
    }

    var page: DeckPage? { layout.page }
    var paired: Bool { host != nil }

    private func openDeck(for fingerprint: String?) {
        let base = "dev.bunnyhop.deck.v1"
        let first = defaults.string(forKey: "firstDeckMac")
        let owner = fingerprint ?? defaults.string(forKey: "lastDeckMac")
        // Keep the existing layout in place for the first verified Mac, including
        // pages created before pairing. Other Macs each get their own layout.
        if let fingerprint {
            if first == nil { defaults.set(fingerprint, forKey: "firstDeckMac") }
            defaults.set(fingerprint, forKey: "lastDeckMac")
        }
        layoutKey = base
        if let first, let owner, owner != first { layoutKey = base + "." + owner }
        let data = defaults.data(forKey: layoutKey)
        var saved = data.flatMap { try? JSONDecoder().decode(DeckLayout.self, from: $0) }
            ?? DeckLayout(firstHop: FirstHop())
        if !saved.pages.contains(where: { $0.id == saved.selected }) { saved.selected = saved.pages.first?.id }
        layout = saved
        if data == nil { persist() }
    }

    private func persist() {
        if let data = try? JSONEncoder().encode(layout) { defaults.set(data, forKey: layoutKey) }
    }
    /// Apply a person's change to the layout and save it. A change that selects another page, or changes what the
    /// selected page shows, clears the page's state and reads it afresh.
    private func edit(_ change: (inout DeckLayout) -> Void) {
        var next = layout
        change(&next)
        guard next != layout else { return }
        let anotherPage = next.showsAnotherPage(than: layout)
        layout = next; persist()
        if anotherPage { changedPage() } else { followSubscription() }
    }
    func select(_ id: UUID?) { edit { $0.select(id) } }
    func addPage(_ name: String, live: Bool) { edit { $0.addPage(name, live: live) } }
    func editFirstHop(_ change: (inout FirstHop) -> Void) {
        edit { layout in
            guard var guide = layout.firstHop else { return }
            change(&guide)
            layout.firstHop = guide
        }
    }
    func resumeFirstHop() { edit { $0.resumeFirstHop() } }
    func createFirstButton(_ app: MacEntry) {
        guard connected else { return }
        edit { $0.createFirstButton(app) }
    }
    func movePage(_ from: UUID, to: UUID) { edit { $0.movePage(from, to: to) } }
    func moveButton(_ from: String, to: String, on id: UUID, visible: [String]) {
        edit { $0.moveButton(from, to: to, on: id, visible: visible) }
    }
    func renamePage(_ id: UUID, to value: String) { edit { $0.renamePage(id, to: value) } }
    func setLive(_ id: UUID, _ live: Bool) { edit { $0.setLive(id, live) } }
    func setSource(_ id: UUID, _ source: TmuxSource) { edit { $0.setSource(id, source) } }
    func deletePage(_ id: UUID) { edit { $0.deletePage(id) } }
    func addPin(_ pin: DeckPin, to id: UUID) { edit { $0.addPin(pin, to: id) } }
    /// Point a button at a new target and keep its place, unless another button on the page opens that target.
    func replacePin(_ pin: UUID, on page: UUID, with target: DeckPin) -> Bool {
        var replaced = false
        edit { replaced = $0.replacePin(pin, on: page, with: target) }
        return replaced
    }
    func renamePin(_ pin: UUID, on page: UUID, to name: String) { edit { $0.renamePin(pin, on: page, to: name) } }
    func removePin(_ pin: UUID, from page: UUID) { edit { $0.removePin(pin, from: page) } }
    private func changedPage() {
        awaitingFocus = nil
        snapshot = DeckSnapshot(); actionNotice = ""; restartStream()
    }

    func setActive(_ value: Bool) {
        guard value != active else { return }
        active = value
        if !value {
            abandonDictation()
            connected = false; commandEpoch += 1
            clearQueue()
        }
        restartStream()
    }
    func retry() { actionNotice = ""; nextDiscovery = .distantPast; restartStream() }
    func changeAddress(_ host: String) async throws {
        guard let connection = mac else { throw DeckFailure("Pair your Mac to change its address.") }
        let id = connectionID
        changingAddress = true; restartStream()
        defer { changingAddress = false; restartStream() }
        do {
            let moved = try await connection.relocate(to: host)
            guard id == connectionID else { throw DeckFailure("The Mac connection changed. Open Settings again.") }
            mac = moved; self.host = moved.host; connectionNotice = ""; nextDiscovery = .distantPast
        } catch {
            if id == connectionID, (error as? MacHTTPError)?.status == 401 { revoked() }
            throw error
        }
    }
    func pair(_ invite: PairingInvite) async throws {
        guard !pairing else { throw DeckFailure("Pairing is already in progress.") }
        // A 401 from the previous pairing must never revoke newly issued credentials.
        pairing = true; connected = false; connectionID += 1; commandEpoch += 1
        clearQueue(); restartStream()
        defer { pairing = false; restartStream() }
        do {
            let established = try await MacConnection.pair(invite)
            replace(established)
        } catch {
            if let restored = try? MacConnection.saved() {
                mac = restored; host = restored.host
                openDeck(for: restored.identityFingerprint)
            }
            throw error
        }
    }
    func forget() throws { try MacConnection.forget(); replace(nil) }
    private func replace(_ connection: MacConnection?) {
        abandonDictation()
        connectionID += 1; commandEpoch += 1; mac = connection; host = connection?.host
        if let connection { openDeck(for: connection.identityFingerprint) }
        clearQueue()
        icons.reset(); snapshot = DeckSnapshot()
        connected = false; connectionNotice = ""; actionNotice = ""; macNotice = ""; nextDiscovery = .distantPast
        restartStream()
    }
    private func revoked() {
        do { try forget(); connectionNotice = "Disconnected by your Mac. Pair again to reconnect." }
        catch { replace(nil); connectionNotice = describe(error) }
    }
    /// What the Mac's stream reports: the page's iTerm tab and tmux session, whether it is live, and its buttons.
    private struct Subscription: Encodable, Equatable {
        let source: String?
        let session: String
        let live: Bool
        let routes: [String]
    }
    private var subscription: Subscription {
        let routes = page?.pins.map(\.route) ?? []
        var unique = Set<String>()
        return Subscription(source: page?.source.tab, session: page?.source.wireSession ?? "auto", live: page?.live ?? false,
                            routes: Array(routes.filter { unique.insert($0).inserted }.prefix(96)))
    }
    /// Open a new stream when the page's buttons or source no longer match the open stream's.
    private func followSubscription() {
        if streaming != nil, streaming != subscription { restartStream() }
    }

    /// Keep the Mac's stream open for the page on screen, ending the one before. The stream opens again a few seconds
    /// after it fails. A state that arrives while a tap is on its way waits for the tap to finish.
    private func restartStream() {
        revision += 1; let version = revision
        stream?.cancel(); stream = nil; streaming = nil; held = nil
        guard active, !changingAddress, !pairing, mac != nil else { return }
        streaming = subscription
        stream = Task { [weak self] in
            var failures = 0
            while !Task.isCancelled {
                guard let self, self.revision == version, let connection = self.mac else { return }
                do {
                    var state: [String: Any]?
                    let subscription = self.subscription
                    self.streaming = subscription
                    for try await line in try await connection.stream(subscription) {
                        guard !Task.isCancelled, self.revision == version else { return }
                        guard let change = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else {
                            throw ConnectionError("The Mac returned an unreadable response.")
                        }
                        // An empty line only says the Mac is still there.
                        if state != nil && change.isEmpty { continue }
                        let merged = DeckSnapshot.merge(state, change)
                        state = merged
                        let next = try decodePayload(DeckSnapshot.self, merged)
                        failures = 0
                        if self.sending { self.held = next } else { self.apply(next) }
                    }
                    throw URLError(.networkConnectionLost)
                } catch {
                    guard !Task.isCancelled, self.revision == version else { return }
                    if (error as? MacHTTPError)?.status == 401 { self.revoked(); return }
                    self.awaitingFocus = nil; self.held = nil
                    self.abandonDictation(); self.connected = false
                    self.connectionNotice = describe(error)
                    if self.nextDiscovery <= Date(), !(error is MacHTTPError) {
                        self.nextDiscovery = Date().addingTimeInterval(30)
                        do {
                            let moved = try await connection.relocate()
                            guard !Task.isCancelled, self.revision == version else { return }
                            self.mac = moved; self.host = moved.host
                            continue
                        } catch {
                            guard !Task.isCancelled, self.revision == version else { return }
                            if (error as? MacHTTPError)?.status == 401 { self.revoked(); return }
                        }
                    }
                }
                failures += 1
                do { try await Task.sleep(nanoseconds: failures == 1 ? 1_000_000_000 : 3_000_000_000) }
                catch { return }
            }
        }
    }

    private func confirmedFocus(_ observed: [String]?) -> [String]? {
        guard let awaitingFocus else { return observed }
        if let observed, ProcessInfo.processInfo.systemUptime < focusDeadline,
           !observed.contains(where: { DeckSnapshot.focusKey($0) == awaitingFocus }) {
            return []
        }
        self.awaitingFocus = nil
        return observed
    }
    /// Show what the Mac reports in front once the tapped button's deadline passes, even if nothing changes on the Mac.
    private func checkFocusAtDeadline() {
        focusCheck?.cancel()
        focusCheck = Task { [weak self] in
            while true {
                guard let self, self.awaitingFocus != nil else { return }
                let wait = self.focusDeadline - ProcessInfo.processInfo.systemUptime
                if wait <= 0 { break }
                do { try await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000) + 10_000_000) } catch { return }
            }
            guard let self, self.connected, self.awaitingFocus != nil else { return }
            let routes = self.confirmedFocus(self.observedFocus)
            if self.snapshot.focusRoutes != routes { self.snapshot.focusRoutes = routes }
        }
    }

    private func apply(_ state: DeckSnapshot) {
        let update = MacVersion.isCurrent(state.macVersion) ? "" : "Update bunnyhop on your Mac to version \(MacVersion.required) or later."
        if macNotice != update { macNotice = update }
        if !connected { connected = true }
        if !connectionNotice.isEmpty { connectionNotice = "" }
        let byRoute = state.buttons.compactMapValues { $0.name }.filter { TmuxSource.sessionKey(from: $0.key) != nil }
        var next = layout
        var display = state
        observedFocus = state.focusRoutes
        display.focusRoutes = confirmedFocus(state.focusRoutes)
        if let i = next.pages.firstIndex(where: { $0.id == next.selected }), next.pages[i].live {
            // The Mac decides which tmux session a live page shows. After tmux or iTerm restarts it follows the page's
            // session to its new key and to the iTerm tab that shows it, so the page keeps what it reports.
            if let key = state.sessionKey { next.pages[i].source.session = key }
            if let tab = state.sourceTab { next.pages[i].source.tab = tab }
        }
        if snapshot != display { snapshot = display }
        for i in next.pages.indices {
            for j in next.pages[i].pins.indices {
                if let name = byRoute[next.pages[i].pins[j].route], name != next.pages[i].pins[j].name {
                    next.pages[i].pins[j].name = name
                }
            }
        }
        if next != layout { layout = next; persist(); followSubscription() }
    }
    func activity(for pin: DeckPin) -> AgentActivity? {
        guard connected, let state = snapshot.buttons[pin.route] else { return nil }
        // The Mac reports a chat's or session's status alone. The route names its app.
        if pin.codexChatID != nil { return AgentActivity(agent: "codex", status: state.status) }
        if pin.claudeCodeSessionID != nil { return AgentActivity(agent: "claude", status: state.status) }
        if pin.openCodeSessionID != nil { return AgentActivity(agent: "opencode", status: state.status) }
        return pin.isTmux || pin.itermTabID != nil ? state.activity : nil
    }
    func request(_ path: String, source: TmuxSource? = nil) async throws -> [String: Any] {
        guard let connection = mac else { throw DeckFailure("Pair your Mac to continue.") }
        let id = connectionID
        do {
            let result = try await connection.request(path, source: source?.tab, session: source?.wireSession)
            try Task.checkCancellation()
            guard id == connectionID else { throw DeckFailure("The Mac connection changed. Open the picker again.") }
            return result
        } catch {
            if id == connectionID, (error as? MacHTTPError)?.status == 401 { revoked() }
            throw error
        }
    }
    func entries(_ path: String, key: String = "items") async throws -> [MacEntry] {
        let result = try await request(path)
        return try decodePayload([MacEntry].self, result[key] ?? NSNull())
    }
    func loadWindows(_ source: TmuxSource) async throws -> PageState {
        try decodePayload(PageState.self, await request("/state", source: source))
    }
    func tap(_ route: String, source: TmuxSource? = nil, pinID: UUID? = nil) {
        // Enqueue synchronously on tap so an immediate Dictate follows the window hop.
        guard active, connected else {
            if paired {
                actionNotice = ""
                connectionNotice = "Reconnect to your Mac and try again."
            } else {
                actionNotice = "Pair your Mac to use this button."
            }
            return
        }
        let epoch = commandEpoch
        let guided = pinID != nil && pinID == layout.firstHop?.pinID
        if guided {
            guard !firstHopSending else { return }
            firstHopSending = true
        }
        if !route.hasPrefix("/mic/") {
            awaitingFocus = DeckSnapshot.focusKey(route)
            focusDeadline = ProcessInfo.processInfo.systemUptime + 1.2
            snapshot.focusRoutes = confirmedFocus(snapshot.focusRoutes)
            checkFocusAtDeadline()
        }
        enqueue(route, source: source, name: nil) { [weak self] result in
            guard let self else { return }
            if guided { self.firstHopSending = false }
            guard self.commandEpoch == epoch else { return }
            switch result {
            case .failure(let failure):
                // The Mac reports 410 when the button's tab, window, or session is gone.
                if (failure as? MacHTTPError)?.status == 410, let pinID,
                   let page = self.layout.pages.first(where: { $0.pins.contains { $0.id == pinID } }),
                   let pin = page.pins.first(where: { $0.id == pinID }) {
                    self.actionNotice = ""
                    self.missingTarget = MissingTarget(page: page.id, pin: pin, problem: describe(failure))
                } else {
                    self.actionNotice = describe(failure)
                }
            case .success where guided && self.layout.firstHop?.pinID == pinID:
                self.edit { $0.firstHop = nil }
                self.actionNotice = "First hop complete. Use + to add another button."
            case .success: break
            }
        }
    }
    func renameWindow(_ route: String, to name: String, source: TmuxSource) async throws {
        guard !name.isEmpty, name.unicodeScalars.count <= 128 else { throw DeckFailure("Use between 1 and 128 characters.") }
        guard active, connected else { throw DeckFailure("Reconnect to your Mac and try again.") }
        try await withCheckedThrowingContinuation { (end: CheckedContinuation<Void, Error>) in
            enqueue(route + "/rename", source: source, name: name) { end.resume(with: $0) }
        }
    }
    private struct QueuedCommand {
        let route: String
        let source: TmuxSource?
        let name: String?
        let finish: (Result<Void, Error>) -> Void
    }
    private var pending: [QueuedCommand] = []
    private func enqueue(_ route: String, source: TmuxSource?, name: String?, finish: @escaping (Result<Void, Error>) -> Void) {
        actionNotice = ""
        pending.append(QueuedCommand(route: route, source: source, name: name, finish: finish))
        if !sending {
            sending = true
            Task { await drain() }
        }
    }
    private func clearQueue() {
        awaitingFocus = nil
        let discarded = pending; pending.removeAll()
        discarded.forEach { $0.finish(.failure(DeckFailure("The request was interrupted. Try again."))) }
    }
    private func drain() async {
        defer {
            sending = false
            if let held { self.held = nil; apply(held) }
        }
        while active, let connection = mac, !pending.isEmpty {
            let command = pending.removeFirst(), epoch = commandEpoch
            do {
                let reply = try await connection.request(command.route, post: true, source: command.source?.tab,
                                                         session: command.source?.wireSession, body: command.name.map { ["name": $0] })
                guard epoch == commandEpoch, active else { throw DeckFailure("The connection changed during the request.") }
                // The Mac replies to a rename with the name tmux kept.
                if let expected = command.name, reply["name"] as? String != expected {
                    throw DeckFailure("Couldn’t confirm the window name. Try again.")
                }
                if awaitingFocus == DeckSnapshot.focusKey(command.route) {
                    focusDeadline = ProcessInfo.processInfo.systemUptime + 1.2
                }
                command.finish(.success(()))
            } catch {
                guard epoch == commandEpoch else { command.finish(.failure(error)); continue }
                // In particular, don't start dictation in the previous app after a failed hop.
                clearQueue()
                command.finish(.failure(error))
                if (error as? MacHTTPError)?.status == 401 { revoked() }
                if !(error is MacHTTPError) { connected = false; connectionNotice = describe(error) }
                return
            }
        }
    }

    /// The icon of a Mac app on the paired Mac, from the caches or, while connected, from the Mac.
    func icon(for app: String) async -> UIImage? {
        guard let mac else { return nil }
        return await icons.icon(for: app, from: mac, connected: connected)
    }
}
