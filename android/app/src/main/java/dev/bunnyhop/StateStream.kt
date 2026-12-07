package dev.bunnyhop

import android.os.Handler
import org.json.JSONObject

/** Keeps the Mac's stream open for the page on screen, on a thread of its own. The stream opens again when the page
 *  or the Mac changes, and a few seconds after it fails. Each state and each failure reaches the activity on the UI
 *  thread, unless the page or Mac changed while it was on its way. */
internal class StateStream(private val ui: Handler, private val deliver: (MacState) -> Unit,
                           private val failed: (Throwable) -> Unit) {
    private val lock = Object()
    private var connection: MacConnection? = null
    private var subscription = ""
    private var generation = 0
    private var open: MacStream? = null
    private var worker: Thread? = null
    private var shutDown = false

    /** Show the page this subscription names, from this Mac. An open stream for the same page and Mac stays open
     *  unless restart is true. */
    fun follow(mac: MacConnection, page: JSONObject, restart: Boolean = false) = synchronized(lock) {
        val text = page.toString()
        if (!restart && connection === mac && subscription == text) return@synchronized
        connection = mac; subscription = text; generation++
        open?.close()
        if (worker == null && !shutDown) worker = Thread(::run, "mac-stream").apply { isDaemon = true; start() }
        lock.notifyAll()
    }

    /** Close the stream, as when the deck leaves the screen. */
    fun stop() = synchronized(lock) {
        connection = null; generation++
        open?.close()
        lock.notifyAll()
    }

    /** Close the stream and end its thread. */
    fun shutdown() = synchronized(lock) { shutDown = true; stop() }

    private fun current(session: Int) = synchronized(lock) { session == generation && connection != null }

    private fun run() {
        var failures = 0
        while (true) {
            val (session, mac, page) = synchronized(lock) {
                while (connection == null && !shutDown) lock.wait()
                if (shutDown) return
                Triple(generation, connection!!, subscription)
            }
            try {
                mac.stream(JSONObject(page)).use { stream ->
                    synchronized(lock) { if (session == generation) open = stream else return@use }
                    var state: JSONObject? = null
                    while (true) {
                        val change = stream.next()
                        // An empty line only says the Mac is still there.
                        if (state != null && change.length() == 0) continue
                        state = mergeChange(state, change)
                        val parsed = MacState(state)
                        failures = 0
                        ui.post { if (current(session)) deliver(parsed) }
                    }
                }
            } catch (failure: Exception) {
                synchronized(lock) { open = null }
                if (!current(session)) continue
                ui.post { if (current(session)) failed(failure) }
                failures++
                // Wait before opening the stream again, unless the page or Mac changes meanwhile.
                synchronized(lock) { if (session == generation) lock.wait(if (failures == 1) 1000L else 3000L) }
            }
        }
    }
}
