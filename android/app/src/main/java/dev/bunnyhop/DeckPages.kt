package dev.bunnyhop

import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject

fun JSONObject.string(key: String): String = optString(key)
fun JSONArray.objects() = (0 until length()).mapNotNull { optJSONObject(it) }
data class TmuxSource(val tabId: String = "", val sessionKey: String = "")
fun pin(label: String, kind: String, route: String, tmuxSource: String = "") = JSONObject()
    .put("label", label).put("kind", kind).put("route", route).apply {
        if (tmuxSource.isNotEmpty()) put("tmuxSource", tmuxSource)
    }

class DeckPages(private val prefs: SharedPreferences) {
    private fun savedList(key: String) = JSONArray(prefs.getString(key, "[]"))
    private val pages: JSONArray
    // Older installs already have a saved layout, including an intentionally empty one.
    var firstHopPaused: Boolean? = when {
        prefs.contains("firstHopPaused") -> prefs.getBoolean("firstHopPaused", false)
        listOf("layoutVersion", "deckPages", "tmuxPins", "pins", "pairedMac").any(prefs::contains) -> null
        else -> false
    }
        private set
    var firstPageName: String
        get() = prefs.getString("firstPageName", "My Mac") ?: "My Mac"
        set(value) { prefs.edit().putString("firstPageName", value).apply() }
    var firstAppID: String?
        get() = prefs.getString("firstAppID", null)
        set(value) { prefs.edit().putString("firstAppID", value).apply() }

    init {
        val version = prefs.getInt("layoutVersion", 0)
        if (version >= 2) {
            pages = savedList("deckPages")
        } else {
            pages = JSONArray()
            // The first page in the old layout was implicit, so preserve it at
            // index zero. Existing selected-page indices continue to match.
            if (prefs.contains("deckPages") || prefs.contains("tmuxPins") || prefs.contains("pins")) {
                pages.put(page("tmux", true, savedList("tmuxPins")))
                if (prefs.contains("deckPages")) {
                    for (entry in savedList("deckPages").objects()) pages.put(entry)
                } else {
                    val oldPins = savedList("pins").objects().map {
                        pin(it.string("name") + " · " + it.string("location"), "iTerm tab", "/tab/" + it.string("id"))
                    }
                    pages.put(page("Work", false, JSONArray(oldPins)))
                    pages.put(page("Personal", false))
                }
            }
        }
        if (version < 3) {
            val oldSource = prefs.getString("tmuxSource", "").orEmpty()
            if (oldSource.isNotEmpty()) for (entry in pages.objects()) {
                if (entry.optBoolean("liveTmux")) entry.put("tmuxSource", oldSource)
                for (shortcut in entry.getJSONArray("pins").objects()) {
                    if (shortcut.string("route").startsWith("/tmux/")) shortcut.put("tmuxSource", oldSource)
                }
            }
            save()
        }
    }

    private fun page(title: String, live: Boolean, pins: JSONArray = JSONArray()) =
        JSONObject().put("title", title).put("liveTmux", live).put("pins", pins)

    val count get() = pages.length()
    fun title(index: Int): String = pages.getJSONObject(index).getString("title")
    fun pins(index: Int): JSONArray = pages.getJSONObject(index).getJSONArray("pins")
    fun live(index: Int): Boolean = pages.optJSONObject(index)?.optBoolean("liveTmux") == true
    fun source(index: Int): TmuxSource {
        val entry = pages.optJSONObject(index) ?: return TmuxSource()
        return TmuxSource(entry.string("tmuxSource"), entry.string("tmuxSession"))
    }
    private fun JSONObject.writeSource(source: TmuxSource) {
        put("tmuxSource", source.tabId.takeIf { it.isNotEmpty() })
        put("tmuxSession", source.sessionKey.takeIf { it.isNotEmpty() })
    }
    fun setSource(index: Int, source: TmuxSource) {
        if (this.source(index) == source) return
        pages.getJSONObject(index).writeSource(source)
        save()
    }
    fun add(name: String, live: Boolean, source: TmuxSource = TmuxSource()) {
        if (count == 0) firstHopPaused = null
        pages.put(page(name, live).apply { writeSource(source) })
        save()
    }
    val firstHopPage: Int get() = if (firstHopPaused == null) -1 else
        (0 until count).firstOrNull { i -> pins(i).objects().any { it.optBoolean("firstHop") } } ?: -1

    fun pauseFirstHop(paused: Boolean) {
        if (firstHopPaused == null) return
        firstHopPaused = paused
        prefs.edit().putBoolean("firstHopPaused", paused).apply()
    }
    fun createFirstButton(name: String, app: OpenMacApp): Boolean {
        if (count != 0 || firstHopPaused != false || name.isBlank()) return false
        val button = pin(app.name, "Mac app", "/apps/" + app.id).put("firstHop", true)
        pages.put(page(name.trim(), false, JSONArray().put(button)))
        save()
        return true
    }
    fun finishFirstHop(entry: JSONObject): Boolean {
        val index = firstHopPage
        if (index < 0 || pins(index).objects().none { it === entry && it.optBoolean("firstHop") }) return false
        entry.remove("firstHop"); firstHopPaused = null; save()
        return true
    }
    fun movePage(from: Int, to: Int, selected: Int): Int {
        if (from == to || from !in 0 until count || to !in 0 until count) return selected
        val current = pages.optJSONObject(selected)
        val items = pages.objects().toMutableList()
        items.add(to, items.removeAt(from))
        items.forEachIndexed { index, item -> pages.put(index, item) }
        val next = items.indexOfFirst { it === current }
        save(selectedPage = next, flush = true)
        return next
    }

    private fun savedOrder(page: Int): List<String> {
        val array = pages.optJSONObject(page)?.optJSONArray("buttonOrder") ?: return emptyList()
        return (0 until array.length()).mapNotNull { array.opt(it) as? String }
    }

    fun orderedButtons(page: Int, visible: Collection<String>): List<String> {
        val remaining = visible.toMutableSet()
        return savedOrder(page).filter(remaining::remove) + remaining
    }

    fun moveButton(page: Int, from: String, to: String, visible: Collection<String>) {
        if (from == to || from !in visible || to !in visible || page !in 0 until count) return
        val order = (savedOrder(page) + visible).distinct().toMutableList()
        val destination = order.indexOf(to)
        order.remove(from)
        order.add(destination, from)
        pages.getJSONObject(page).put("buttonOrder", JSONArray(order))
        save(flush = true)
    }

    fun setLive(index: Int, live: Boolean) { pages.getJSONObject(index).put("liveTmux", live); save() }
    fun rename(index: Int, name: String) { pages.getJSONObject(index).put("title", name); save() }
    fun delete(index: Int) {
        require(index in 0 until count)
        if (index == firstHopPage) firstHopPaused = null
        pages.remove(index); save()
    }
    fun removePin(page: Int, index: Int) {
        if (pins(page).getJSONObject(index).optBoolean("firstHop")) firstHopPaused = null
        pins(page).remove(index); save()
    }
    /** Point an existing button at a new target and keep its place. A tmux window button shows its window's name,
     *  so it takes the new window's name. Other buttons keep theirs. Refuse a target another button has. */
    fun replacePin(page: Int, index: Int, name: String, kind: String, route: String, tmuxSource: String): Boolean {
        val entries = pins(page)
        if (index !in 0 until entries.length()) return false
        if (entries.objects().withIndex().any { (i, entry) -> i != index && entry.string("route") == route }) return false
        val entry = entries.getJSONObject(index)
        val old = entry.string("route")
        entry.put("kind", kind).put("route", route)
        if (route.startsWith("/tmux/")) entry.put("label", name)
        if (tmuxSource.isNotEmpty()) entry.put("tmuxSource", tmuxSource) else entry.remove("tmuxSource")
        // The saved order names buttons by route, so the new route takes the old one's place.
        val order = savedOrder(page)
        if (order.isNotEmpty()) {
            pages.getJSONObject(page).put("buttonOrder", JSONArray(order.filter { it != route }.map { if (it == old) route else it }))
        }
        save(); return true
    }
    fun addPin(page: Int, entry: JSONObject) {
        if (pins(page).objects().none { it.string("route") == entry.string("route") }) {
            pins(page).put(entry); save()
        }
    }
    fun updateWindowNames(windows: List<JSONObject>): Boolean {
        val names = windows.filter { it.has("pinRoute") && it.has("name") }
            .associate { it.string("pinRoute") to it.string("name") }
        var changed = false
        for (page in 0 until count) for (entry in pins(page).objects()) {
            val name = names[entry.string("route")] ?: continue
            if (name != entry.string("label")) { entry.put("label", name); changed = true }
        }
        if (changed) save()
        return changed
    }
    fun save(selectedPage: Int? = null, flush: Boolean = false) {
        val edit = prefs.edit().putInt("layoutVersion", 3).putString("deckPages", pages.toString())
            .remove("pins").remove("tmuxPins").remove("tmuxSource")
        if (selectedPage != null) edit.putInt("currentPage", selectedPage)
        val paused = firstHopPaused
        if (paused == null) edit.remove("firstHopPaused").remove("firstPageName").remove("firstAppID")
        else edit.putBoolean("firstHopPaused", paused)
        // A drop is a completed user edit, including if Android kills the process immediately after it.
        if (flush) edit.commit() else edit.apply()
    }
}
