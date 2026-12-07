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

    /** The state after each line of a stream, as the phone merges them. */
    private fun streamed(name: String): List<MacState> {
        var state: JSONObject? = null
        return replies.getJSONObject(name).getJSONArray("reply").objects().map { line ->
            state = mergeChange(state, JSONObject(line.toString()))
            MacState(JSONObject(state.toString()))
        }
    }

    @Test fun aLivePageShowsItsSessionsWindowsAndTheirAgents() {
        val state = streamed("stream").first()
        assertEquals(listOf("editor", "api", "review", "tests"), state.windows.map { it.name })
        assertEquals("work · window 0 · zsh", state.windows[0].detail)
        assertEquals(listOf(null, AgentStatus.WAITING, AgentStatus.WAITING, AgentStatus.BUSY), state.windows.map { it.agent.status })
        assertEquals(listOf("Codex", "python3"), state.windows.drop(2).map { it.agent.name })
        assertEquals(setOf(state.sessionKey), state.windows.map { sessionKey(it.pinRoute) }.toSet())
        assertEquals(mapOf("/tmux/42-100/\$0:@2" to "api", "/tmux/42-100/\$1:@5" to "notes"), state.windowNames)
        assertEquals(listOf("/tmux/42-100/\$0:@1"), state.focusRoutes)
        assertTrue(MacVersion.isCurrent(state.macVersion))
        assertFalse(state.needsClient)
        assertTrue(state.sameWindows(streamed("stream").first()))
        assertFalse(state.sameWindows(streamed("streamChooseSession").first()))
    }

    @Test fun buttonsShowTheirChatsSessionsAndTabsStatus() {
        val state = streamed("stream").first()
        assertEquals(Agent("Claude", AgentStatus.WAITING), state.agent("/tmux/42-100/\$0:@2"))
        assertEquals(null, state.agent("/tmux/42-100/\$1:@5"))
        assertEquals(AgentStatus.BUSY, state.status("/chat/codex/cccccccc-1111-4111-8111-0123456789ab"))
        assertEquals(AgentStatus.WAITING, state.status("/chat/claude-code/dddddddd-2222-4222-8222-0123456789ab"))
        assertEquals(AgentStatus.IDLE, state.status("/chat/opencode/ses_Op3nC0deOp3nC0deOp3nC0deAb"))
        assertEquals(Agent("python3", AgentStatus.BUSY), state.agent("/tab/AAAAAAAA-0000-4000-8000-000000000003"))
        assertEquals(null, state.status("/apps/com.apple.Notes"))
    }

    @Test fun aStreamLineChangesOnlyWhatItCarries() {
        val (first, next) = streamed("stream")
        assertEquals(Agent("Claude", AgentStatus.BUSY), next.agent("/tmux/42-100/\$0:@2"))
        assertEquals(AgentStatus.BUSY, next.windows[1].agent.status)
        assertEquals(first.focusRoutes, next.focusRoutes)
        assertEquals(first.status("/chat/codex/cccccccc-1111-4111-8111-0123456789ab"),
                     next.status("/chat/codex/cccccccc-1111-4111-8111-0123456789ab"))
        val gone = mergeChange(JSONObject(replies.getJSONObject("stream").getJSONArray("reply").getJSONObject(0).toString()),
            JSONObject().put("buttons", JSONObject().put("/tab/AAAAAAAA-0000-4000-8000-000000000003", JSONObject.NULL)))
        assertEquals(null, MacState(gone).agent("/tab/AAAAAAAA-0000-4000-8000-000000000003"))
    }

    @Test fun aPageWithoutASessionAsksForOne() {
        val state = streamed("streamChooseSession").first()
        assertTrue(state.needsClient)
        assertTrue(state.windows.isEmpty())
        assertTrue(state.notice.isNotEmpty())
        // The window picker reads the windows of the page's session once.
        assertEquals(4, reply("state").getJSONArray("windows").length())
        assertTrue(reply("chooseSession").string("notice").isNotEmpty())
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
