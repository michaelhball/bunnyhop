package dev.bunnyhop

import org.json.JSONObject

/** Who works in a tmux window or iTerm tab, such as Claude, Codex, or python3, and what it is doing. */
data class Agent(val name: String, val status: AgentStatus?) {
    companion object {
        /** The agent of a window or tab the Mac reports, whose status sits under statusKey. */
        fun of(entry: JSONObject?, statusKey: String) = Agent(
            when (entry?.string("agent")) {
                "codex" -> "Codex"
                "opencode" -> "OpenCode"
                "program" -> entry.string("program").ifEmpty { "Program" }
                else -> "Claude"
            },
            AgentStatus.parse(entry?.string(statusKey).orEmpty()))
    }
}

/** A tmux window the Mac reports. A button for the window opens its pin route. */
data class TmuxWindow(val target: String, val name: String, val detail: String, val pinRoute: String, val agent: Agent) {
    constructor(json: JSONObject) : this(json.string("target"), json.string("name"), json.string("detail"),
                                         json.string("pinRoute"), Agent.of(json, "agentStatus"))
}

/** The state the Mac's stream reports for the page on screen, read once when it arrives. */
class MacState(json: JSONObject) {
    private val page = json.optJSONObject("page") ?: JSONObject()
    /** The windows of the tmux session a live page shows. */
    val windows = page.optJSONArray("windows")?.objects()?.map(::TmuxWindow).orEmpty()
    /** Why the live page shows no windows, or "". */
    val notice = page.string("notice")
    /** Whether the live page needs a person to choose its tmux session. */
    val needsClient = page.optBoolean("needsTmuxClient")
    /** The session and iTerm tab the Mac follows for the live page, after tmux or iTerm restarts. */
    val sessionKey = page.string("sessionKey")
    val sourceTab = page.string("sourceTab")
    val macVersion = json.string("macVersion")
    /** The routes of the buttons whose target is in front on the Mac. */
    val focusRoutes = json.optJSONArray("focus")?.let { routes -> (0 until routes.length()).map(routes::optString) }.orEmpty()
    private val buttons = json.optJSONObject("buttons")?.let { buttons ->
        buttons.keys().asSequence().mapNotNull { route -> buttons.optJSONObject(route)?.let { route to it } }.toMap()
    }.orEmpty()
    /** The names of the tmux windows the page's buttons open, by route. */
    val windowNames = buttons.filterKeys { it.startsWith("/tmux/") }.mapValues { it.value.string("name") }.filterValues { it.isNotEmpty() }
    /** The agent or program working in each pinned tmux window or iTerm tab, by route. */
    private val agents = buttons.filterValues { it.has("agent") }.mapValues { Agent.of(it.value, "status") }
    /** The status of each pinned Codex chat and Claude Code or OpenCode session, by route. */
    private val statuses = buttons.mapNotNull { (route, entry) -> AgentStatus.parse(entry.string("status"))?.let { route to it } }.toMap()

    /** The agent working in a pinned window or tab, or null. A chat or session reports its status alone. */
    fun agent(route: String): Agent? = agents[route]
    fun status(route: String): AgentStatus? = statuses[route]

    /** Whether the other state shows the same tmux windows, pinned window names, and session. */
    fun sameWindows(other: MacState?) =
        other != null && windows == other.windows && windowNames == other.windowNames && sessionKey == other.sessionKey
}

/** Merge a line of the Mac's stream into the state so far. The first line is the full state. Later lines replace
 *  the page and focus whole, and each changed button's status by route, where null means the button has none. */
fun mergeChange(state: JSONObject?, change: JSONObject): JSONObject {
    if (state == null) return change
    for (key in change.keys()) {
        if (key != "buttons") { state.put(key, change.get(key)); continue }
        val buttons = state.optJSONObject("buttons") ?: JSONObject().also { state.put("buttons", it) }
        val changed = change.getJSONObject("buttons")
        for (route in changed.keys()) {
            if (changed.isNull(route)) buttons.remove(route) else buttons.put(route, changed.get(route))
        }
    }
    return state
}
