import Foundation
import Combine
import CryptoKit
import ImageIO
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
    private var dictationControl = false
    private var keepRecording: Task<Void, Never>?

    func dictateTap() {
        if recording != nil { finishDictation() }
        else if !dictationControl && !holdToDictate && !sendDictation { tap("/mic") }
        else { startDictation() }
    }
    func startDictation() {
        guard active, connected, recording == nil else { return }
        guard dictationControl else { actionNotice = "Update bunnyhop on your Mac to use dictation settings."; return }
        let token = UUID().uuidString.lowercased()
        recording = token
        let verb = sendDictation ? "start-send" : "start"
        enqueue("/mic/\(token)/\(verb)", source: nil, name: nil) { [weak self] result in
            guard let self else { return }
            if case .failure(let failure) = result {
                if self.recording == token { self.clearRecording() }
                if self.active { self.actionNotice = failure.localizedDescription }
            } else if self.recording == token { self.scheduleKeep(token) }
        }
    }
    private func scheduleKeep(_ token: String) {
        keepRecording = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 3_500_000_000) } catch { return }
            guard let self, self.recording == token, self.active else { return }
            self.enqueue("/mic/\(token)/keep", source: nil, name: nil) { [weak self] result in
                guard let self, self.recording == token else { return }
                if case .failure(let problem) = result { self.clearRecording(); self.actionNotice = problem.localizedDescription }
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
    private var poll: Task<Void, Never>?
    private var revision = 0
    private var awaitingFocus: String?
    private var focusDeadline: TimeInterval = 0
    private var nextDiscovery = Date.distantPast
    private var sending = false
    private var commandEpoch = 0
    private var changingAddress = false
    private var pairing = false
    private var firstHopSending = false
    private let icons = NSCache<NSString, UIImage>()
    private var iconLoads: [String: Task<UIImage?, Never>] = [:]

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        holdToDictate = defaults.bool(forKey: "holdToDictate")
        sendDictation = defaults.bool(forKey: "sendDictation")
        do {
            mac = try MacConnection.saved()
            host = mac?.host
        } catch { connectionNotice = error.localizedDescription }
        openDeck(for: mac?.identityFingerprint)
        icons.countLimit = 64
    }

    var page: DeckPage? { layout.pages.first { $0.id == layout.selected } }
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
    func select(_ id: UUID?) {
        guard layout.selected != id, layout.pages.contains(where: { $0.id == id }) else { return }
        layout.selected = id; persist(); changedPage()
    }
    func addPage(_ name: String, live: Bool) {
        if layout.pages.isEmpty { layout.firstHop = nil }
        let page = DeckPage(name: name, live: live)
        layout.pages.append(page); layout.selected = page.id; persist(); changedPage()
    }
    func editFirstHop(_ edit: (inout FirstHop) -> Void) {
        guard var guide = layout.firstHop else { return }
        edit(&guide)
        guard guide != layout.firstHop else { return }
        layout.firstHop = guide; persist()
    }
    func resumeFirstHop() {
        editFirstHop { $0.paused = false }
        if let id = layout.firstHop?.pinID,
           let owner = layout.pages.first(where: { $0.pins.contains { $0.id == id } }) { select(owner.id) }
    }
    func createFirstButton(_ app: MacEntry) {
        guard let guide = layout.firstHop, !guide.paused, layout.pages.isEmpty, connected,
              guide.appID == app.id, app.running != false, safeID(app.id) else { return }
        let name = guide.pageName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return }
        let pin = DeckPin(name: app.name, kind: "Mac app", route: "/apps/" + app.id)
        let page = DeckPage(name: name, live: false, pins: [pin])
        layout.pages.append(page); layout.selected = page.id; layout.firstHop?.pinID = pin.id
        persist(); changedPage()
    }
    private func changePage(_ id: UUID, _ edit: (inout DeckPage) -> Void) {
        guard let i = layout.pages.firstIndex(where: { $0.id == id }) else { return }
        edit(&layout.pages[i]); persist()
    }
    func movePage(_ from: UUID, to: UUID) {
        guard from != to, let source = layout.pages.firstIndex(where: { $0.id == from }),
              let destination = layout.pages.firstIndex(where: { $0.id == to }) else { return }
        let page = layout.pages.remove(at: source)
        layout.pages.insert(page, at: destination)
        persist()
    }

    func moveButton(_ from: String, to: String, on id: UUID, visible: [String]) {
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

    func renamePage(_ id: UUID, to value: String) { changePage(id) { $0.name = value } }
    func setLive(_ id: UUID, _ live: Bool) {
        changePage(id) { $0.live = live }
        if id == layout.selected { changedPage() }
    }
    func setSource(_ id: UUID, _ source: TmuxSource) {
        changePage(id) { $0.source = source }
        if id == layout.selected { changedPage() }
    }
    func deletePage(_ id: UUID) {
        guard let i = layout.pages.firstIndex(where: { $0.id == id }) else { return }
        if layout.pages[i].pins.contains(where: { $0.id == layout.firstHop?.pinID }) { layout.firstHop = nil }
        layout.pages.remove(at: i)
        if layout.selected == id {
            layout.selected = layout.pages.isEmpty ? nil : layout.pages[min(i, layout.pages.count - 1)].id
            changedPage()
        }
        persist()
    }
    func addPin(_ pin: DeckPin, to id: UUID) {
        changePage(id) { if !($0.pins.contains { $0.route == pin.route }) { $0.pins.append(pin) } }
    }
    /// Point a button at a new target and keep its place. A tmux window button shows its window's name, so it takes
    /// the new window's name. Other buttons keep theirs. Refuse a target another button on the page has.
    func replacePin(_ pin: UUID, on page: UUID, with target: DeckPin) -> Bool {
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
    func renamePin(_ pin: UUID, on page: UUID, to name: String) {
        changePage(page) { value in
            guard let index = value.pins.firstIndex(where: { $0.id == pin }) else { return }
            value.pins[index].name = name
        }
    }
    func removePin(_ pin: UUID, from page: UUID) {
        if layout.firstHop?.pinID == pin { layout.firstHop = nil }
        changePage(page) { $0.pins.removeAll { $0.id == pin } }
    }
    private func changedPage() {
        awaitingFocus = nil
        snapshot = DeckSnapshot(); actionNotice = ""; restartPoll()
    }

    func setActive(_ value: Bool) {
        guard value != active else { return }
        active = value
        if !value {
            abandonDictation()
            connected = false; commandEpoch += 1
            clearQueue()
        }
        restartPoll()
    }
    func retry() { actionNotice = ""; nextDiscovery = .distantPast; restartPoll() }
    func changeAddress(_ host: String) async throws {
        guard let connection = mac else { throw DeckFailure("Pair your Mac to change its address.") }
        let id = connectionID
        changingAddress = true; restartPoll()
        defer { changingAddress = false; restartPoll() }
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
        clearQueue(); restartPoll()
        defer { pairing = false; restartPoll() }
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
        abandonDictation(); dictationControl = false
        connectionID += 1; commandEpoch += 1; mac = connection; host = connection?.host
        if let connection { openDeck(for: connection.identityFingerprint) }
        clearQueue()
        for load in iconLoads.values { load.cancel() }
        iconLoads.removeAll(); icons.removeAllObjects(); snapshot = DeckSnapshot()
        connected = false; connectionNotice = ""; actionNotice = ""; macNotice = ""; nextDiscovery = .distantPast
        restartPoll()
    }
    private func revoked() {
        do { try forget(); connectionNotice = "Disconnected by your Mac. Pair again to reconnect." }
        catch { replace(nil); connectionNotice = error.localizedDescription }
    }
    private func restartPoll() {
        revision += 1; let version = revision
        poll?.cancel(); poll = nil
        guard active, !sending, !changingAddress, !pairing, mac != nil else { return }
        poll = Task { [weak self] in
            var nextFullState: TimeInterval = 0
            while !Task.isCancelled {
                guard let self, self.revision == version, let connection = self.mac else { return }
                let source = self.page?.source ?? TmuxSource()
                do {
                    if self.connected && self.snapshot.focusPolling == true && ProcessInfo.processInfo.systemUptime < nextFullState {
                        let response = try await connection.request("/focus", focusApps: self.focusApps)
                        guard !Task.isCancelled, self.revision == version else { return }
                        let routes = self.confirmedFocus(response["focusRoutes"] as? [String])
                        if self.snapshot.focusRoutes != routes { self.snapshot.focusRoutes = routes }
                    } else {
                        let state = try await self.readState(connection, source)
                        guard !Task.isCancelled, self.revision == version else { return }
                        self.apply(state)
                        nextFullState = ProcessInfo.processInfo.systemUptime + 1.5
                    }
                } catch {
                    guard !Task.isCancelled, self.revision == version else { return }
                    if (error as? MacHTTPError)?.status == 401 { self.revoked(); return }
                    self.awaitingFocus = nil
                    self.abandonDictation(); self.connected = false
                    self.connectionNotice = self.connectionMessage(error)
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
                let delay: UInt64
                if !self.connected { delay = 3_000_000_000 }
                else if self.awaitingFocus != nil { delay = 90_000_000 }
                else if self.snapshot.focusPolling == true && self.page.map({ $0.live || !$0.pins.isEmpty }) == true {
                    delay = 350_000_000
                } else { delay = 1_500_000_000 }
                do { try await Task.sleep(nanoseconds: delay) }
                catch { return }
            }
        }
    }
    private func connectionMessage(_ error: Error) -> String {
        guard let error = error as? URLError else { return error.localizedDescription }
        switch error.code {
        case .cannotConnectToHost, .cannotFindHost, .networkConnectionLost, .notConnectedToInternet, .timedOut:
            return "Mac unavailable. Check your local Wi-Fi and that your VPN allows local connections."
        case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate:
            return "Couldn’t verify the Mac’s certificate. Check its address or scan a fresh pairing code."
        default: return error.localizedDescription
        }
    }
    private var focusApps: [String] {
        guard let page, page.live || !page.pins.isEmpty else { return [] }
        var details = Set<String>()
        for pin in page.pins {
            if pin.isTmux { details.formUnion(["com.googlecode.iterm2", "tmux"]) }
            else if pin.route.split(separator: "/").count >= 3 || pin.route.hasPrefix("/tab/"),
                    let app = pin.appID { details.insert(app) }
        }
        if page.live { details.formUnion(["com.googlecode.iterm2", "tmux"]) }
        return ["app"] + details.sorted()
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

    private func readState(_ connection: MacConnection, _ source: TmuxSource) async throws -> DeckSnapshot {
        let chats = page?.pins.compactMap(\.codexChatID) ?? []
        let sessions = page?.pins.compactMap(\.claudeCodeSessionID) ?? []
        let tabs = page?.pins.compactMap(\.itermTabID) ?? []
        let openCode = page?.pins.compactMap(\.openCodeSessionID) ?? []
        let response = try await connection.request("/state", source: source.tab, session: source.wireSession,
                                                    codexIDs: chats, claudeCodeIDs: sessions, tabIDs: tabs,
                                                    openCodeIDs: openCode, focusApps: focusApps)
        return try decodePayload(DeckSnapshot.self, response)
    }
    private func apply(_ state: DeckSnapshot) {
        dictationControl = state.dictationControl == true
        let update = MacVersion.isCurrent(state.macVersion) ? "" : "Update bunnyhop on your Mac to version \(MacVersion.required) or later."
        if macNotice != update { macNotice = update }
        if !connected { connected = true }
        if !connectionNotice.isEmpty { connectionNotice = "" }
        let names = state.pinWindows?.map { ($0.pinRoute, $0.name) } ?? state.windows.compactMap { w in w.pinRoute.map { ($0, w.name) } }
        let byRoute = Dictionary(names, uniquingKeysWith: { first, _ in first })
        var next = layout
        var display = state
        display.focusRoutes = confirmedFocus(state.focusRoutes)
        if let i = next.pages.firstIndex(where: { $0.id == next.selected }), next.pages[i].live {
            let activeKey = state.sessionKey ?? TmuxSource.sessionKey(from: state.windows.first { $0.active }?.pinRoute)
            if next.pages[i].source.session == nil { next.pages[i].source.session = activeKey }
            if let wanted = next.pages[i].source.session {
                display.windows = state.windows.filter { $0.pinRoute == nil || TmuxSource.sessionKey(from: $0.pinRoute) == wanted }
            }
        }
        if snapshot != display { snapshot = display }
        for i in next.pages.indices {
            for j in next.pages[i].pins.indices {
                if let name = byRoute[next.pages[i].pins[j].route], name != next.pages[i].pins[j].name {
                    next.pages[i].pins[j].name = name
                }
            }
        }
        if next != layout { layout = next; persist() }
    }
    func activity(for pin: DeckPin) -> AgentActivity? {
        guard connected else { return nil }
        if let id = pin.codexChatID {
            return AgentActivity(agent: "codex", status: snapshot.codexActivity?[id.uuidString.lowercased()])
        }
        if let id = pin.claudeCodeSessionID {
            return AgentActivity(agent: "claude", status: snapshot.claudeCodeActivity?[id.uuidString.lowercased()])
        }
        if let id = pin.openCodeSessionID {
            return AgentActivity(agent: "opencode", status: snapshot.openCodeActivity?[id])
        }
        if let id = pin.itermTabID {
            return snapshot.tabActivity?[id.uuidString.lowercased()]?.activity
        }
        guard pin.isTmux else { return nil }
        return snapshot.pinWindows?.first { $0.pinRoute == pin.route }?.activity ??
            snapshot.windows.first { $0.pinRoute == pin.route }?.activity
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
    func loadWindows(_ source: TmuxSource) async throws -> DeckSnapshot {
        try decodePayload(DeckSnapshot.self, await request("/state", source: source))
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
        if route != "/mic" && !route.hasPrefix("/mic/") {
            awaitingFocus = DeckSnapshot.focusKey(route)
            focusDeadline = ProcessInfo.processInfo.systemUptime + 1.2
            snapshot.focusRoutes = confirmedFocus(snapshot.focusRoutes)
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
                    self.missingTarget = MissingTarget(page: page.id, pin: pin, problem: failure.localizedDescription)
                } else {
                    self.actionNotice = failure.localizedDescription
                }
            case .success where guided && self.layout.firstHop?.pinID == pinID:
                self.layout.firstHop = nil; self.persist()
                self.actionNotice = "First hop complete. Use + to add another button."
            case .success: break
            }
        }
    }
    func renameWindow(_ route: String, to name: String, source: TmuxSource) async throws {
        guard !name.isEmpty, name.unicodeScalars.count <= 128 else { throw DeckFailure("Use between 1 and 128 characters.") }
        guard TmuxSource.sessionKey(from: route) != nil else { throw DeckFailure("Update bunnyhop on your Mac to confirm which window you’re renaming.") }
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
            sending = true; restartPoll()
            Task { await drain() }
        }
    }
    private func clearQueue() {
        awaitingFocus = nil
        let discarded = pending; pending.removeAll()
        discarded.forEach { $0.finish(.failure(DeckFailure("The request was interrupted. Try again."))) }
    }
    private func drain() async {
        defer { sending = false; restartPoll() }
        while active, let connection = mac, !pending.isEmpty {
            let command = pending.removeFirst(), epoch = commandEpoch
            do {
                let reply = try await connection.request(command.route, post: true, source: command.source?.tab,
                                                         session: command.source?.wireSession, body: command.name.map { ["name": $0] })
                guard epoch == commandEpoch, active else { throw DeckFailure("The connection changed during the request.") }
                if let expected = command.name {
                    let route = String(command.route.dropLast("/rename".count))
                    var observed = reply["name"] as? String
                    if observed == nil {
                        let confirmed = try await readState(connection, command.source ?? TmuxSource())
                        observed = confirmed.windows.first { $0.id == route }?.name ?? confirmed.pinWindows?.first { $0.pinRoute == route }?.name
                    }
                    guard epoch == commandEpoch, observed == expected else { throw DeckFailure("Couldn’t confirm the window name. Try again.") }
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
                if !(error is MacHTTPError) { connected = false; connectionNotice = connectionMessage(error) }
                return
            }
        }
    }

    func icon(for app: String) async -> UIImage? {
        guard let connection = mac else { return nil }
        if let image = icons.object(forKey: app as NSString) { return image }
        let id = connectionID
        let files = MacIconFiles.shared, fingerprint = connection.identityFingerprint
        if !connected {
            guard let data = await files.read(app, fingerprint: fingerprint), id == connectionID, let image = Self.decodeIcon(data) else { return nil }
            icons.setObject(image, forKey: app as NSString); return image
        }
        if let load = iconLoads[app] {
            let image = await load.value
            return id == connectionID ? image : nil
        }
        let load = Task { () -> UIImage? in
            if let data = await files.read(app, fingerprint: fingerprint), let image = Self.decodeIcon(data) { return image }
            guard !Task.isCancelled else { return nil }
            guard let result = try? await connection.request("/icons/" + app), let png = result["png"] as? String,
                  png.utf8.count <= 90_000, let bytes = Data(base64Encoded: png), let image = Self.decodeIcon(bytes) else { return nil }
            await files.write(bytes, app: app, fingerprint: fingerprint)
            return image
        }
        iconLoads[app] = load
        let image = await load.value
        guard id == connectionID else { return nil }
        iconLoads[app] = nil
        if let image { icons.setObject(image, forKey: app as NSString) }
        return image
    }
    private static func decodeIcon(_ bytes: Data) -> UIImage? {
        guard bytes.count <= 65_536,
              let src = CGImageSourceCreateWithData(bytes as CFData, nil), CGImageSourceGetType(src) as String? == "public.png",
              let spec = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
              spec[kCGImagePropertyPixelWidth] as? Int == 96, spec[kCGImagePropertyPixelHeight] as? Int == 96,
              let image = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
        return UIImage(cgImage: image)
    }
}

private actor MacIconFiles {
    static let shared = MacIconFiles()
    private let directory = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?.appendingPathComponent("MacIcons", isDirectory: true)
    private func file(_ app: String, _ fingerprint: String) -> URL? {
        let digest = SHA256.hash(data: Data((fingerprint + "/" + app).utf8))
        return directory?.appendingPathComponent(digest.map { String(format: "%02x", $0) }.joined())
    }
    func read(_ app: String, fingerprint: String) -> Data? {
        guard let url = file(app, fingerprint), let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize,
              (1...65_536).contains(size) else { return nil }
        return try? Data(contentsOf: url)
    }
    func write(_ data: Data, app: String, fingerprint: String) {
        guard let directory, let url = file(app, fingerprint) else { return }
        let manager = FileManager.default
        do {
            try manager.createDirectory(at: directory, withIntermediateDirectories: true)
            try data.write(to: url, options: [.atomic, .completeFileProtection])
            let files = try manager.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.contentModificationDateKey], options: .skipsHiddenFiles)
            if files.count > 96 {
                let oldest = files.sorted {
                    ((try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) <
                    ((try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast)
                }
                for stale in oldest.prefix(files.count - 96) { try? manager.removeItem(at: stale) }
            }
        } catch { /* The in-memory icon is still available when disk caching is unavailable. */ }
    }
}
