package dev.bunnyhop

import android.app.Activity
import android.app.AlertDialog
import android.view.View
import android.widget.ArrayAdapter
import org.json.JSONObject

/**
 * Where a chosen target goes. A button picked again keeps its name, given in keepName, and a new button asks for
 * one. pageSource is the tmux session the page shows, offered first for a tmux window.
 */
internal class Pick(val keepName: String?, val pageSource: TmuxSource,
                    val done: (name: String, kind: String, route: String, tmuxSource: String) -> Unit)

/**
 * Lets a person choose what a button opens: a Mac app or one of its windows, a browser tab, a chat or session, an
 * iTerm tab, a Slack view, or a tmux window. read fetches a Mac route behind a progress dialog, openApps fetches
 * the open Mac apps, and chooseSession picks the tmux session to list windows from.
 */
internal class TargetPicker(
    private val activity: Activity,
    private val surface: View,
    private val mac: () -> MacConnection?,
    private val read: (path: String, source: TmuxSource, ready: (JSONObject) -> Unit) -> Unit,
    private val openApps: (MacConnection, cancelled: () -> Unit, ready: (Result<List<OpenMacApp>>) -> Unit) -> Unit,
    private val chooseSession: (current: TmuxSource, choose: (TmuxSource) -> Unit) -> Unit,
) {
    fun chooseKind(pick: Pick, title: String) = activity.menu(title, listOf(
        "Mac app or window" to { chooseApp(pick) },
        "iTerm tab" to { chooseItermTab(pick) },
        "tmux window" to { chooseSession(pick.pageSource) { chooseTmuxWindow(pick, it) } }))

    /** Choose a new target for a button from the same list it was pinned from. */
    fun pickAgain(entry: JSONObject, pick: Pick) {
        val route = entry.string("route")
        val kind = entry.string("kind")
        val parts = route.split("/")
        val appItem = parts.size == 4 && parts[1] == "apps"
        when {
            route.startsWith("/tab/") -> chooseItermTab(pick)
            route.startsWith("/tmux/") -> chooseSession(pinSource(entry)) { chooseTmuxWindow(pick, it) }
            appItem && parts[3].startsWith("tab_") -> chooseBrowserTab(pick, parts[2], kind.removeSuffix(" tab"))
            appItem -> chooseWindow(pick, parts[2], kind.removeSuffix(" window"))
            else -> chooseKind(pick, "Pick again for " + entry.string("label"))
        }
    }

    private fun load(path: String, ready: (JSONObject) -> Unit) = read(path, TmuxSource(), ready)

    private fun askName(pick: Pick, title: String, suggested: String, done: (String) -> Unit) {
        val kept = pick.keepName
        if (kept != null) done(kept) else activity.input(surface, title, suggested, accept = done)
    }

    private fun chooseItermTab(pick: Pick) = load("/tabs") { data ->
        activity.menu("Choose iTerm tab", data.getJSONArray("tabs").objects().map { tab ->
            tabLabel(tab) to { pick.done(tab.string("name"), "iTerm tab", "/tab/" + tab.string("id"), "") }
        })
    }

    private fun chooseTmuxWindow(pick: Pick, selected: TmuxSource) = read("/state", selected) { data ->
        val windows = data.optJSONArray("windows")?.objects()?.map(::TmuxWindow).orEmpty()
        if (windows.isEmpty()) activity.message("tmux windows", data.string("notice").ifEmpty { "No tmux windows are available." })
        else activity.menu("Choose tmux window", windows.map { window ->
            (window.name + " · " + window.detail) to { pick.done(window.name, "tmux window", window.pinRoute, selected.tabId) }
        })
    }

    private fun chooseApp(pick: Pick) {
        val connection = mac() ?: return
        var apps = emptyList<OpenMacApp>()
        val labels = ArrayAdapter<String>(activity, android.R.layout.simple_list_item_1)
        val picker = AlertDialog.Builder(activity).setTitle("Open Mac apps")
            .setAdapter(labels) { _, i -> if (mac() === connection) appMenu(pick, apps[i]) }
            .setNeutralButton("Refresh", null).setNegativeButton("Cancel", null).show()
        val refresh = picker.getButton(AlertDialog.BUTTON_NEUTRAL)
        fun reload() {
            refresh.isEnabled = false
            picker.setTitle("Loading open apps…")
            openApps(connection, picker::dismiss) { result ->
                if (!picker.isShowing) return@openApps
                refresh.isEnabled = true
                result.onSuccess { latest ->
                    apps = latest
                    labels.clear(); labels.addAll(apps.map { it.name })
                    picker.setTitle(if (apps.isEmpty()) "No open Mac apps" else "Open Mac apps")
                }.onFailure { picker.setTitle("Couldn’t load open apps"); activity.message("Mac apps", errorText(it)) }
            }
        }
        refresh.setOnClickListener { reload() }
        reload()
    }

    private fun appMenu(pick: Pick, app: OpenMacApp) {
        val id = app.id
        val name = app.name
        val route = "/apps/$id"
        val choices = mutableListOf<Pair<String, () -> Unit>>(
            "Pin whole app" to { pick.done(name, "Mac app", route, "") },
            "Choose a window…" to { chooseWindow(pick, id, name) })
        if (app.browserTabs) choices.add("Choose a tab…" to { chooseBrowserTab(pick, id, name) })
        if (id == "com.tinyspeck.slackmacgap") {
            for ((title, view) in listOf("To-dos" to "todos", "unread activity" to "unread-activity",
                                         "unread threads" to "unread-threads")) {
                choices.add("Pin $title" to { pick.done(title.replaceFirstChar(Char::uppercase), "Slack", "/slack/$view", "") })
            }
            for ((title, path) in listOf("Pin current channel…" to "/slack/current",
                                         "Use a copied channel link…" to "/slack/clipboard")) {
                choices.add(title to {
                    load(path) { data ->
                        askName(pick, "Name this button", data.string("name")) { pick.done(it, "Slack channel", data.string("route"), "") }
                    }
                })
            }
        }
        if (id == "com.openai.codex") choices.add("Choose a Codex chat…" to {
            chooseItem(pick, "/chats/codex", "Codex chats", "Chat or project", "No matching chats", "Codex chat", "/chat/codex/")
        })
        if (id == claudeApp) {
            choices.add("Choose a Claude Code session…" to {
                chooseItem(pick, "/chats/claude-code", "Claude Code sessions", "Session or folder", "No matching sessions",
                           "Claude Code session", "/chat/claude-code/")
            })
            choices.add("Choose a chat…" to { copiedChat(pick, "claude", name) })
        }
        if (id == openCodeApp) choices.add("Choose an OpenCode session…" to {
            chooseItem(pick, "/chats/opencode", "OpenCode sessions", "Session or folder", "No matching sessions",
                       "OpenCode session", "/chat/opencode/")
        })
        activity.menu(name, choices)
    }

    private fun chooseWindow(pick: Pick, id: String, name: String) {
        val route = "/apps/$id"
        load(route) { result ->
            val windows = result.getJSONArray("items").objects()
            if (windows.isEmpty()) activity.message(name, "No open windows available.")
            // A browser window's detail gives its tab count and the name it was given, to tell windows apart.
            else activity.menu("Windows in $name", windows.mapIndexed { n, window ->
                ("${n + 1}. ${window.string("name")}" + window.string("detail").let { if (it.isEmpty()) "" else "\n$it" }) to {
                    askName(pick, "Name this window", window.string("name")) {
                        pick.done(it, "$name window", "$route/" + window.string("id"), "")
                    }
                }
            })
        }
    }

    private fun chooseBrowserTab(pick: Pick, id: String, name: String) {
        val route = "/apps/$id"
        load("$route/tabs") { result ->
            val tabs = result.getJSONArray("items").objects()
            // The tabs sit under one heading per window, which names the window.
            activity.searchList("Tabs in $name", "Tab or window", "No matching tabs", tabs, "window", groupKey = "windowID") { tab ->
                askName(pick, "Name this button", tab.string("name")) { pick.done(it, "$name tab", "$route/" + tab.string("id"), "") }
            }
        }
    }

    /** Choose a Codex chat or a Claude Code or OpenCode session, grouped by project. */
    private fun chooseItem(pick: Pick, path: String, title: String, hint: String, empty: String, kind: String, prefix: String) =
        load(path) { result ->
            activity.searchList(title, hint, empty, result.getJSONArray("items").objects(), "project") { item ->
                pick.done(item.string("name"), kind, prefix + item.string("id"), "")
            }
        }

    private fun copiedChat(pick: Pick, app: String, name: String) {
        AlertDialog.Builder(activity).setTitle("Pin a $name chat")
            .setMessage("Copy the conversation link on your Mac, then use it to create this button.")
            .setNegativeButton("Cancel", null).setPositiveButton("Use copied link") { _, _ ->
                load("/chats/clipboard") { data ->
                    if (data.string("app") != app) activity.message("$name chat", "Copy a $name conversation link on your Mac.")
                    else askName(pick, "Name this button", "$name chat") { pick.done(it, "$name chat", "/chat/$app/" + data.string("id"), "") }
                }
            }.show()
    }
}
