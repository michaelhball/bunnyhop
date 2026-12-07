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
        val state = reply("state")
        val windows = state.getJSONArray("windows").objects()
        assertEquals(listOf("editor", "api", "review", "tests"), windows.map { it.string("name") })
        assertEquals("work · window 0 · zsh", windows[0].string("detail"))
        assertEquals(listOf(null, AgentStatus.WAITING, AgentStatus.WAITING, AgentStatus.BUSY), windows.map(::agentStatus))
        assertEquals(listOf("Codex", "python3"), windows.drop(2).map(::agentName))
        assertEquals(setOf(state.string("sessionKey")), windows.map { sessionKey(it.string("pinRoute")) }.toSet())
        assertEquals(5, state.getJSONArray("pinWindows").length())
        assertEquals("/tmux/42-100/\$0:@1", state.getJSONArray("focusRoutes").getString(0))
        assertTrue(MacVersion.isCurrent(state.string("macVersion")))
        assertFalse(state.optBoolean("needsTmuxClient"))
    }

    @Test fun buttonsShowTheirChatsSessionsAndTabsStatus() {
        val state = reply("state")
        assertEquals("busy", state.getJSONObject("codexActivity").string("cccccccc-1111-4111-8111-0123456789ab"))
        assertEquals("waiting", state.getJSONObject("claudeCodeActivity").string("dddddddd-2222-4222-8222-0123456789ab"))
        assertEquals("idle", state.getJSONObject("openCodeActivity").string("ses_Op3nC0deOp3nC0deOp3nC0deAb"))
        val tab = state.getJSONObject("tabActivity").getJSONObject("aaaaaaaa-0000-4000-8000-000000000003")
        assertEquals(AgentStatus.BUSY to "python3", AgentStatus.parse(tab.string("status")) to agentName(tab))
    }

    @Test fun aPageWithoutASessionAsksForOne() {
        val state = reply("chooseSession")
        assertTrue(state.optBoolean("needsTmuxClient"))
        assertEquals(0, state.getJSONArray("windows").length())
        assertTrue(state.string("notice").isNotEmpty())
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
