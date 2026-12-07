import Foundation

struct TmuxSource: Codable, Equatable, Hashable {
    var tab: String?
    var session: String?

    var wireSession: String { session ?? "auto" }
    static func sessionKey(from route: String?) -> String? {
        guard let route, route.range(of: #"^/tmux/[0-9]+-[0-9]+/\$[0-9]+:@[0-9]+$"#, options: .regularExpression) != nil else { return nil }
        let parts = route.split(separator: "/")
        return String(parts[1]) + "/" + String(parts[2].prefix { $0 != ":" })
    }
}

struct DeckPin: Codable, Identifiable, Equatable {
    var id = UUID()
    var name: String
    let kind: String
    let route: String
    var source: TmuxSource?

    var codexChatID: UUID? { routeID("/chat/codex/") }
    var claudeCodeSessionID: UUID? { routeID("/chat/claude-code/") }
    var itermTabID: UUID? { routeID("/tab/") }
    /// OpenCode session IDs are case-sensitive, such as ses_ followed by 26 letters and digits.
    var openCodeSessionID: String? {
        guard route.hasPrefix("/chat/opencode/") else { return nil }
        let id = String(route.dropFirst("/chat/opencode/".count))
        return Self.isOpenCodeSession(id) ? id : nil
    }
    static func isOpenCodeSession(_ id: String) -> Bool {
        id.range(of: "^ses_[0-9A-Za-z]{26}$", options: .regularExpression) != nil
    }
    private func routeID(_ prefix: String) -> UUID? {
        guard route.hasPrefix(prefix) else { return nil }
        return UUID(uuidString: String(route.dropFirst(prefix.count)))
    }
    var isTmux: Bool { route.hasPrefix("/tmux/") }
    var appID: String? {
        let parts = route.split(separator: "/")
        switch parts.first {
        case "apps" where parts.count >= 2: return String(parts[1])
        case "chat" where parts.count == 3:
            switch parts[1] {
            case "codex": return "com.openai.codex"
            case "opencode": return "ai.opencode.desktop"
            default: return "com.anthropic.claudefordesktop"
            }
        case "slack": return "com.tinyspeck.slackmacgap"
        case "tab": return "com.googlecode.iterm2"
        default: return nil
        }
    }
}

struct DeckPage: Codable, Identifiable, Equatable {
    var id = UUID()
    var name: String
    var live: Bool
    var source = TmuxSource()
    var pins: [DeckPin] = []
    // Missing on existing layouts until a button is moved.
    var buttonOrder: [String]?

    func buttons(liveWindows: [LiveWindow]) -> [DeckButton] {
        let pinned = Set(pins.map(\.route))
        let buttons = pins.map(DeckButton.pin) + liveWindows.filter { !pinned.contains($0.id) }.map(DeckButton.window)
        guard let buttonOrder, !buttonOrder.isEmpty else { return buttons }
        var remaining = Dictionary(buttons.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        return buttonOrder.compactMap { remaining.removeValue(forKey: $0) }
            + buttons.compactMap { remaining.removeValue(forKey: $0.id) }
    }
}

enum DeckButton: Identifiable {
    case pin(DeckPin)
    case window(LiveWindow)

    var id: String {
        switch self {
        case .pin(let pin): return pin.route
        case .window(let window): return window.id
        }
    }
}

struct DeckLayout: Codable, Equatable {
    var pages: [DeckPage] = []
    var selected: UUID?
    // Absent on existing decks and after the first successful hop.
    var firstHop: FirstHop?
}

struct FirstHop: Codable, Equatable {
    var paused = false
    var pageName = "My Mac"
    var appID: String?
    var pinID: UUID?
}

struct LiveWindow: Decodable, Equatable, Identifiable {
    let target: String
    let pinRoute: String
    let name: String
    let detail: String
    let active: Bool
    let agentStatus: String?
    let agent: String?
    let program: String?
    var id: String { pinRoute }
    var activity: AgentActivity? { AgentActivity(agent: agent, status: agentStatus, program: program) }
}

/// What the Mac reports for one of a page's buttons: a pinned tmux window's name, the agent or program working in a
/// window or iTerm tab, or a chat's or session's status.
struct ButtonState: Decodable, Equatable {
    let name: String?
    let status: String?
    let agent: String?
    let program: String?
    var activity: AgentActivity? { AgentActivity(agent: agent, status: status, program: program) }
}

/// A coding agent's state, or a running program's, in a terminal or a chat. A program other than an agent is
/// named by its command, such as python3.
struct AgentActivity: Equatable {
    let agent: String
    let status: String
    init?(agent: String?, status: String?, program: String? = nil) {
        guard let status else { return nil }
        switch agent {
        case "codex": self.agent = "Codex"
        case "opencode": self.agent = "OpenCode"
        case "program": self.agent = program.flatMap { $0.isEmpty ? nil : $0 } ?? "Program"
        default: self.agent = "Claude"
        }
        self.status = status
    }
}

/// What a live page shows: the windows of its tmux session, or why it shows none.
struct PageState: Decodable, Equatable {
    var windows: [LiveWindow] = []
    var notice: String?
    var needsTmuxClient: Bool?
    var sessionKey: String?
    /// The iTerm tab that shows the page's tmux session now, when it differs from the one the page sent.
    var sourceTab: String?

    init() {}
    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        windows = try fields.decodeIfPresent([LiveWindow].self, forKey: .windows) ?? []
        notice = try fields.decodeIfPresent(String.self, forKey: .notice)
        needsTmuxClient = try fields.decodeIfPresent(Bool.self, forKey: .needsTmuxClient)
        sessionKey = try fields.decodeIfPresent(String.self, forKey: .sessionKey)
        sourceTab = try fields.decodeIfPresent(String.self, forKey: .sourceTab)
    }
    private enum CodingKeys: String, CodingKey { case windows, notice, needsTmuxClient, sessionKey, sourceTab }
}

/// The state the Mac's stream reports for the page on screen: the live page's windows, each button's status by
/// route, and the routes of what is in front.
struct DeckSnapshot: Decodable, Equatable {
    var page = PageState()
    var buttons: [String: ButtonState] = [:]
    var focusRoutes: [String]?
    var macVersion: String?

    var windows: [LiveWindow] { page.windows }
    var notice: String? { page.notice }
    var sessionKey: String? { page.sessionKey }
    var sourceTab: String? { page.sourceTab }
    var chooseSource: Bool { page.needsTmuxClient == true }

    init() {}
    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        page = try fields.decodeIfPresent(PageState.self, forKey: .page) ?? PageState()
        // A button whose status the Mac cannot read has no entry, or null in a change.
        buttons = (try fields.decodeIfPresent([String: ButtonState?].self, forKey: .buttons) ?? [:]).compactMapValues { $0 }
        focusRoutes = try fields.decodeIfPresent([String].self, forKey: .focus)
        macVersion = try fields.decodeIfPresent(String.self, forKey: .macVersion)
    }
    private enum CodingKeys: String, CodingKey { case page, buttons, focus, macVersion }

    func focusedButton(on routes: [String]) -> String? {
        let visible = Dictionary(routes.map { (Self.focusKey($0), $0) }, uniquingKeysWith: { first, _ in first })
        return focusRoutes?.lazy.compactMap { visible[Self.focusKey($0)] }.first
    }

    static func focusKey(_ route: String) -> String {
        route.hasPrefix("/chat/") ? route.lowercased() : route
    }

    /// Merge a line of the Mac's stream into the state so far. The first line is the full state. Later lines replace
    /// the page and focus whole, and each changed button's status by route, where null means the button has none.
    static func merge(_ state: [String: Any]?, _ change: [String: Any]) -> [String: Any] {
        guard var state else { return change }
        for (key, value) in change {
            guard key == "buttons", let changed = value as? [String: Any] else { state[key] = value; continue }
            var buttons = state["buttons"] as? [String: Any] ?? [:]
            for (route, entry) in changed {
                if entry is NSNull { buttons.removeValue(forKey: route) } else { buttons[route] = entry }
            }
            state["buttons"] = buttons
        }
        return state
    }
}

/// A tapped button whose tab, window, or session the Mac no longer finds, with the Mac's reason.
struct MissingTarget: Identifiable {
    let id = UUID()
    let page: UUID
    let pin: DeckPin
    let problem: String
}

struct MacEntry: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    var project: String? = nil
    var pinned: Bool? = nil
    var pinnedProjectID: String? = nil
    var browserTabs: Bool? = nil
    /// A browser window's tab count and given name, or a browser tab's window heading and window ID.
    var detail: String? = nil
    var window: String? = nil
    var windowID: String? = nil
    let running: Bool?
    let location: String?
    let tmux: Bool?
    let sessionName: String?
    let sessionKey: String?

    var source: TmuxSource { TmuxSource(tab: id, session: sessionKey) }
}

struct DeckFailure: LocalizedError {
    let text: String
    init(_ text: String) { self.text = text }
    var errorDescription: String? { text }
}

func decodePayload<T: Decodable>(_ type: T.Type, _ json: Any) throws -> T {
    guard JSONSerialization.isValidJSONObject(json) else { throw DeckFailure("The Mac returned an unreadable response.") }
    let data = try JSONSerialization.data(withJSONObject: json)
    do { return try JSONDecoder().decode(type, from: data) }
    catch { throw DeckFailure("The Mac returned an unexpected response. Check its bunnyhop version.") }
}
