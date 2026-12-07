package dev.bunnyhop

import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * A button tap, a window rename, or a dictation request for the Mac. A tmux window's command names the iTerm tab
 * that shows the window's session, or "". A rename carries the new name. A command with a finished callback reports
 * its outcome there, as null or a problem, rather than on the page.
 */
internal data class Command(val route: String, val sourceTab: String, val name: String?, val finished: ((String?) -> Unit)?)

/**
 * Sends commands to the Mac one at a time, in the order they were made, off the UI thread. A rename checks that
 * tmux kept the new name, and a failed command drops the commands waiting behind it. On the UI thread, report hears
 * each command's outcome unless the queue was cleared while the command was out, and idle runs once the queue empties.
 */
internal class CommandQueue(
    private val mac: () -> MacConnection?,
    private val report: (Command, Throwable?) -> Unit,
    private val idle: () -> Unit,
) {
    private val ui = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val pending = ArrayDeque<Command>()
    private var cleared = 0
    /** Whether a command is out to the Mac. */
    var sending = false
        private set

    fun add(command: Command) {
        pending.addLast(command)
        next()
    }

    /** Drop the waiting commands, telling each it was interrupted, and ignore the outcome of the one out. */
    fun clear() {
        cleared++
        while (pending.isNotEmpty()) pending.removeFirst().finished?.invoke("The request was interrupted. Try again.")
    }

    /** Send a request after the commands before it, and ignore its outcome. */
    fun sendQuietly(route: String) {
        val connection = mac() ?: return
        worker.execute { runCatching { connection.request(route, true) } }
    }

    fun shutdown() { worker.shutdownNow() }

    private fun next() {
        val connection = mac() ?: return
        if (sending || pending.isEmpty()) return
        sending = true
        val command = pending.removeFirst()
        val round = cleared
        worker.execute {
            val result = runCatching {
                val body = command.name?.let { JSONObject().put("name", it) }
                val reply = connection.request(command.route, true, command.sourceTab, body)
                // The Mac replies to a rename with the name tmux kept.
                if (command.name != null && reply.string("name") != command.name) {
                    throw MacError("Couldn’t confirm the window name on your Mac. Try again.", 409)
                }
            }
            ui.post {
                sending = false
                val failure = result.exceptionOrNull()
                if (round == cleared) {
                    if (failure != null) clear()
                    report(command, failure)
                }
                command.finished?.invoke(failure?.let(::errorText))
                if (pending.isNotEmpty()) next() else idle()
            }
        }
    }
}
