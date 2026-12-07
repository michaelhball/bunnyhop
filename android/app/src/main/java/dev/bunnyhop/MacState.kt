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

/** The Mac's reply to a state request, read once when it arrives. */
class MacState(json: JSONObject) {
    /** The windows of the tmux session a live page shows. */
    val windows = json.getJSONArray("windows").objects().map(::TmuxWindow)
    /** The tmux windows the page's buttons open, by pin route. */
    val pinWindows = json.getJSONArray("pinWindows").objects().map(::TmuxWindow).associateBy { it.pinRoute }
    /** Why the live page shows no windows, or "". */
    val notice = json.string("notice")
    /** Whether the live page needs a person to choose its tmux session. */
    val needsClient = json.optBoolean("needsTmuxClient")
    /** The session and iTerm tab the Mac follows for the live page, after tmux or iTerm restarts. */
    val sessionKey = json.string("sessionKey")
    val sourceTab = json.string("sourceTab")
    val macVersion = json.string("macVersion")
    /** The routes of the buttons whose target is in front on the Mac. */
    val focusRoutes = json.optJSONArray("focusRoutes")?.let { routes -> (0 until routes.length()).map(routes::optString) }.orEmpty()
    /** The status of each pinned Codex chat, Claude Code session, and OpenCode session, by ID. */
    val codex = statuses(json.optJSONObject("codexActivity"))
    val claudeCode = statuses(json.optJSONObject("claudeCodeActivity"))
    val openCode = statuses(json.optJSONObject("openCodeActivity"))
    /** The agent in each pinned iTerm tab, by tab ID. */
    val tabs = json.optJSONObject("tabActivity")?.let { tabs ->
        tabs.keys().asSequence().associateWith { Agent.of(tabs.optJSONObject(it), "status") }
    }.orEmpty()

    /** Whether the other reply shows the same tmux windows, pinned windows, and session. */
    fun sameWindows(other: MacState?) =
        other != null && windows == other.windows && pinWindows == other.pinWindows && sessionKey == other.sessionKey

    private fun statuses(byID: JSONObject?) = byID?.let { statuses ->
        statuses.keys().asSequence().mapNotNull { id -> AgentStatus.parse(statuses.optString(id))?.let { id to it } }.toMap()
    }.orEmpty()
}
