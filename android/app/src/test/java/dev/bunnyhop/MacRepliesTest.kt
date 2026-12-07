package dev.bunnyhop

import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The companion's replies to the phone's requests, written by mac/tests/phone_replies.py from the real Deck on the
 *  stand-in Mac. A Mac test fails while the file differs from what the companion sends. */
class MacRepliesTest {
    // Gradle runs unit tests in android/app.
    private val replies = JSONObject(File("../../mac/tests/fixtures/mac_replies.json").readText())
    private fun reply(name: String) = replies.getJSONObject(name).getJSONObject("reply")
    private fun status(name: String) = replies.getJSONObject(name).getInt("status")

    @Test fun aLivePageShowsItsSessionsWindowsAndTheirAgents() {
        val state = MacState(reply("state"))
        assertEquals(listOf("editor", "api", "review", "tests"), state.windows.map { it.name })
        assertEquals("work · window 0 · zsh", state.windows[0].detail)
        assertEquals(listOf(null, AgentStatus.WAITING, AgentStatus.WAITING, AgentStatus.BUSY), state.windows.map { it.agent.status })
        assertEquals(listOf("Codex", "python3"), state.windows.drop(2).map { it.agent.name })
        assertEquals(setOf(state.sessionKey), state.windows.map { sessionKey(it.pinRoute) }.toSet())
        assertEquals(5, state.pinWindows.size)
        assertEquals("editor", state.pinWindows.getValue("/tmux/42-100/\$0:@1").name)
        assertEquals(listOf("/tmux/42-100/\$0:@1"), state.focusRoutes)
        assertTrue(MacVersion.isCurrent(state.macVersion))
        assertFalse(state.needsClient)
        assertTrue(state.sameWindows(MacState(reply("state"))))
        assertFalse(state.sameWindows(MacState(reply("chooseSession"))))
    }

    @Test fun buttonsShowTheirChatsSessionsAndTabsStatus() {
        val state = MacState(reply("state"))
        assertEquals(AgentStatus.BUSY, state.codex["cccccccc-1111-4111-8111-0123456789ab"])
        assertEquals(AgentStatus.WAITING, state.claudeCode["dddddddd-2222-4222-8222-0123456789ab"])
        assertEquals(AgentStatus.IDLE, state.openCode["ses_Op3nC0deOp3nC0deOp3nC0deAb"])
        assertEquals(Agent("python3", AgentStatus.BUSY), state.tabs["aaaaaaaa-0000-4000-8000-000000000003"])
    }

    @Test fun aPageWithoutASessionAsksForOne() {
        val state = MacState(reply("chooseSession"))
        assertTrue(state.needsClient)
        assertTrue(state.windows.isEmpty())
        assertTrue(state.notice.isNotEmpty())
    }

    @Test fun iTermTabsNameTheirTmuxSessions() {
        val tabs = reply("tabs").getJSONArray("tabs").objects()
        assertEquals(listOf(true, true, false), tabs.map { it.optBoolean("tmux") })
        assertEquals(listOf("work · Window 1 · Tab 1", "play · Window 1 · Tab 2", "Window 1 · Tab 3"), tabs.map(::tmuxClientLabel))
        assertEquals("42-100/\$0", tabs[0].string("sessionKey"))
    }

    @Test fun focusRenameAndGoneTargets() {
        assertEquals("server", reply("rename").string("name"))
        assertEquals(200, status("hop"))
        for (name in listOf("missingWindow", "missingTab")) {
            // The phone offers Pick again for a 410 and shows the Mac's reason.
            assertEquals(410, status(name))
            assertTrue(reply(name).string("error").isNotEmpty())
        }
    }
}
