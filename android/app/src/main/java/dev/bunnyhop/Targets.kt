package dev.bunnyhop

import org.json.JSONObject

// What the deck reads from a button's route and from the Mac's replies about the target it names.

private const val UUID = "[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
internal val codexChatRoute = Regex("/chat/codex/($UUID)")
internal val claudeCodeRoute = Regex("/chat/claude-code/($UUID)")
internal val itermTabRoute = Regex("/tab/($UUID)")
// OpenCode session IDs are case-sensitive.
internal val openCodeRoute = Regex("/chat/opencode/(ses_[0-9A-Za-z]{26})")
internal const val openCodeApp = "ai.opencode.desktop"
internal const val claudeApp = "com.anthropic.claudefordesktop"

/** The Mac app a route opens, whose icon its button shows, or "" for none. */
fun routeApp(route: String): String = when {
    route.startsWith("/apps/") -> route.removePrefix("/apps/").substringBefore('/')
    route.startsWith("/slack/") -> "com.tinyspeck.slackmacgap"
    route.startsWith("/chat/codex/") -> "com.openai.codex"
    route.startsWith("/chat/claude/") || route.startsWith("/chat/claude-code/") -> claudeApp
    route.startsWith("/chat/opencode/") -> openCodeApp
    route.startsWith("/tab/") || route.startsWith("/tmux/") -> "com.googlecode.iterm2"
    else -> ""
}

/** The tmux session a tmux window route belongs to, such as 42-100/$0, or "" for other routes. */
fun sessionKey(route: String): String = if (route.startsWith("/tmux/"))
    route.removePrefix("/tmux/").substringBefore(':') else ""

enum class AgentStatus(val label: String, val color: Int) {
    BUSY("Working", 0xff91caff.toInt()),
    WAITING("Needs input", 0xffffcc7c.toInt()),
    IDLE("Ready", 0xffa3d8b2.toInt());

    companion object {
        fun parse(value: String) = when (value) {
            "busy" -> BUSY
            "waiting" -> WAITING
            "idle" -> IDLE
            else -> null
        }
    }
}

/** The tmux session a pinned tmux button's window belongs to, and the iTerm tab it was pinned from. */
fun pinSource(entry: JSONObject) = TmuxSource(entry.string("tmuxSource"), sessionKey(entry.string("route")))

fun tabLabel(tab: JSONObject) = tab.string("name") + " · " + tab.string("location")

/** An iTerm tab that shows tmux, named by its session and its place, such as "work · Window 1 · Tab 2". */
fun tmuxClientLabel(tab: JSONObject): String {
    val sessionName = tab.opt("sessionName") as? String
    val location = (tab.opt("location") as? String).orEmpty()
    if (sessionName.isNullOrBlank()) return location.ifBlank { "iTerm tab" }
    return if (location.isBlank()) sessionName else "$sessionName · $location"
}
