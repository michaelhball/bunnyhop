package dev.bunnyhop.screen

import android.accessibilityservice.AccessibilityServiceInfo
import android.app.Instrumentation
import android.graphics.Point
import android.graphics.Rect
import android.hardware.display.DisplayManager
import android.net.LocalServerSocket
import android.os.Bundle
import android.os.SystemClock
import android.util.Xml
import android.view.Display
import android.view.accessibility.AccessibilityNodeInfo
import java.io.StringWriter
import org.xmlpull.v1.XmlSerializer

/**
 * Serves the screen's accessibility tree to the emulator UI tests, in the format `uiautomator dump` writes.
 *
 * `uiautomator dump` starts a new process for every read and waits for a second without screen changes, about two
 * seconds a read. This reader stays running for the whole test, so a read waits only for the screen to settle. The
 * tests start it with `am instrument -w dev.bunnyhop.screen/.ScreenServer`, forward a port to the local socket SOCKET,
 * and send one command per connection: "ping" answers "pong", "dump <ms>" waits until the screen has not changed for
 * that many milliseconds and answers the tree, or nothing while no window is active, "type <text>" puts the text into
 * the focused field and answers "typed", and "quit" stops the reader.
 */
class ScreenServer : Instrumentation() {
    @Volatile private var lastEvent = 0L

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        start()
    }

    override fun onStart() {
        val automation = uiAutomation
        // Like uiautomator dump, include the views that accessibility services usually skip.
        automation.serviceInfo = automation.serviceInfo.apply {
            flags = flags or AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS
        }
        automation.setOnAccessibilityEventListener { lastEvent = SystemClock.uptimeMillis() }
        // LocalServerSocket is Closeable only from API 28, so the reader closes it itself.
        val server = LocalServerSocket(SOCKET)
        try {
            while (true) {
                val command = server.accept().use { client ->
                    val command = client.inputStream.bufferedReader().readLine().orEmpty()
                    val reply = when {
                        command == "ping" -> "pong"
                        command.startsWith("dump ") -> dump(command.removePrefix("dump ").toLong())
                        command.startsWith("type ") -> type(command.removePrefix("type "))
                        else -> ""
                    }
                    client.outputStream.write(reply.toByteArray())
                    command
                }
                if (command == "quit") break
            }
        } finally {
            server.close()
        }
        finish(0, Bundle())
    }

    /**
     * Wait until the screen has not changed for the given milliseconds since the request arrived, or at most
     * MOST_WAIT_MS. UiAutomation.waitForIdle counts quiet time from the last change even when that came before the
     * request, so a read right after a tap could return before the tap's menu appeared.
     */
    private fun settle(quiet: Long) {
        val asked = SystemClock.uptimeMillis()
        while (true) {
            val now = SystemClock.uptimeMillis()
            val left = minOf(quiet - (now - maxOf(asked, lastEvent)), asked + MOST_WAIT_MS - now)
            if (left <= 0) return
            Thread.sleep(left)
        }
    }

    private fun dump(settled: Long): String {
        settle(settled)
        val root = uiAutomation.rootInActiveWindow ?: return ""
        val display = context.getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY)
        val size = Point()
        @Suppress("DEPRECATION")
        display.getRealSize(size)
        val text = StringWriter()
        val xml = Xml.newSerializer()
        xml.setOutput(text)
        xml.startDocument("UTF-8", true)
        xml.startTag("", "hierarchy")
        xml.attribute("", "rotation", display.rotation.toString())
        write(xml, root, 0, Rect(0, 0, size.x, size.y))
        xml.endTag("", "hierarchy")
        xml.endDocument()
        return text.toString()
    }

    /**
     * Put the text in place of the focused field's selection, as typing does, and leave the cursor at the end of the
     * field. The keyboard drops keys it receives while it reconnects to a field, as after a rotation, so the text goes
     * to the field directly.
     */
    private fun type(text: String): String {
        val field = uiAutomation.rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return "no field"
        val current = if (field.isShowingHintText) "" else field.text?.toString().orEmpty()
        val start = field.textSelectionStart.takeIf { it in 0..current.length } ?: current.length
        val end = field.textSelectionEnd.takeIf { it in start..current.length } ?: start
        val replaced = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, current.replaceRange(start, end, text))
        }
        return if (field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, replaced)) "typed"
        else "refused by ${field.className} \"$current\""
    }

    private fun write(xml: XmlSerializer, node: AccessibilityNodeInfo, index: Int, screen: Rect) {
        xml.startTag("", "node")
        val whole = Rect()
        node.getBoundsInScreen(whole)
        // Like uiautomator dump, give the part of the node that lies on the screen, or all of it when none does.
        val bounds = Rect(whole).takeIf { it.intersect(screen) } ?: whole
        val attributes = listOf(
            "index" to index, "text" to clean(node.text), "resource-id" to clean(node.viewIdResourceName),
            "class" to clean(node.className), "package" to clean(node.packageName),
            "content-desc" to clean(node.contentDescription), "checkable" to node.isCheckable,
            "checked" to node.isChecked, "clickable" to node.isClickable, "enabled" to node.isEnabled,
            "focusable" to node.isFocusable, "focused" to node.isFocused, "scrollable" to node.isScrollable,
            "long-clickable" to node.isLongClickable, "password" to node.isPassword, "selected" to node.isSelected,
            "bounds" to bounds.toShortString(),
        )
        for ((name, value) in attributes) xml.attribute("", name, value.toString())
        for (i in 0 until node.childCount) {
            val child = node.getChild(i) ?: continue
            if (child.isVisibleToUser) write(xml, child, i, screen)
        }
        xml.endTag("", "node")
    }

    /** A label's text without the control characters XML cannot hold. */
    private fun clean(text: CharSequence?) =
        text?.toString().orEmpty().map { if (it < ' ' && it !in "\t\n\r") '?' else it }.joinToString("")

    private companion object {
        const val SOCKET = "bunnyhop-screen"
        const val MOST_WAIT_MS = 3_000L
    }
}
