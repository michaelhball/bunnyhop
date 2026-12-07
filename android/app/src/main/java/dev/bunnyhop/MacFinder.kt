package dev.bunnyhop

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import java.util.concurrent.Executors

/** What the finder learned at the addresses it checked for the paired Mac. */
internal sealed interface MacSearch {
    /** The paired Mac answered at a new address, with the page's state and the encrypted pairing to store. */
    class Found(val connection: MacConnection, val state: MacState, val pairing: String) : MacSearch
    /** The Mac refused the phone's token, because a person disconnected the phone on the Mac. */
    object Revoked : MacSearch
    /** No address answered as the paired Mac, for the reason given. */
    class Missed(val problem: String) : MacSearch
}

/**
 * Finds the paired Mac again after its address changes. Discovery looks for the Mac's Bonjour service on the local
 * network, and check asks each address the service lists for a page's state until the paired Mac answers. Discovery
 * starts at most every 30 seconds, unless reset allows it again.
 */
internal class MacFinder(context: Context) {
    private val ui = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val discovery = MacDiscovery(context)
    private var discoverAfter = 0L

    /** Look for the Mac's service, and pass on the addresses it lists. */
    fun discover(connection: MacConnection, found: (List<String>) -> Unit) {
        val now = SystemClock.elapsedRealtime()
        if (now < discoverAfter) return
        discoverAfter = now + 30_000
        discovery.start(connection, found)
    }

    fun stop() = discovery.stop()

    /** Stop looking, and allow the next discovery to start at once. */
    fun reset() {
        discovery.stop()
        discoverAfter = 0
    }

    /** Ask each address for the page's state as the paired Mac, and report what answered on the UI thread. */
    fun check(original: MacConnection, addresses: List<String>, selected: TmuxSource, done: (MacSearch) -> Unit) {
        worker.execute {
            var outcome: MacSearch = MacSearch.Missed("Couldn’t reach your paired Mac.")
            for (address in addresses) {
                val result = runCatching {
                    val candidate = original.atAddress(address)
                    val state = candidate.request("/state", source = selected.tabId, tmuxSession = selected.sessionKey.ifEmpty { "auto" })
                    MacSearch.Found(candidate, MacState(state), candidate.encryptedPairing())
                }
                val failure = result.exceptionOrNull()
                outcome = when {
                    failure == null -> result.getOrThrow()
                    failure is MacError && failure.status == 401 -> MacSearch.Revoked
                    else -> MacSearch.Missed(errorText(failure))
                }
                if (outcome !is MacSearch.Missed) break
            }
            val reached = outcome
            ui.post { done(reached) }
        }
    }

    fun shutdown() {
        discovery.stop()
        worker.shutdownNow()
    }
}
