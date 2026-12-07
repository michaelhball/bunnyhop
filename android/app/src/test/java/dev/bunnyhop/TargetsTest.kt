package dev.bunnyhop

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TargetsTest {
    @Test fun eachRouteShowsTheIconOfTheAppItOpens() {
        val expected = mapOf(
            "/apps/com.brave.Browser/tab_1" to "com.brave.Browser",
            "/apps/com.apple.Notes" to "com.apple.Notes",
            "/slack/unread-threads" to "com.tinyspeck.slackmacgap",
            "/chat/codex/cccccccc-1111-4111-8111-0123456789ab" to "com.openai.codex",
            "/chat/claude-code/dddddddd-2222-4222-8222-0123456789ab" to claudeApp,
            "/chat/opencode/ses_Op3nC0deOp3nC0deOp3nC0deAb" to openCodeApp,
            "/tab/AAAAAAAA-0000-4000-8000-000000000001" to "com.googlecode.iterm2",
            "/tmux/42-100/\$0:@1" to "com.googlecode.iterm2",
            "/mic/start" to "",
        )
        for ((route, app) in expected) assertEquals(route, app, routeApp(route))
    }

    @Test fun aTmuxRouteNamesItsSession() {
        assertEquals("42-100/\$0", sessionKey("/tmux/42-100/\$0:@1"))
        assertEquals("42-100/\$0", sessionKey("/tmux/42-100/\$0:@1/rename"))
        assertEquals("", sessionKey("/apps/com.apple.Notes"))
    }

    @Test fun routesNameTheirChatSessionOrTab() {
        val uuid = "CCCCCCCC-1111-4111-8111-0123456789AB"
        assertEquals(uuid, codexChatRoute.matchEntire("/chat/codex/$uuid")?.groupValues?.get(1))
        assertNull(codexChatRoute.matchEntire("/chat/codex/$uuid/extra"))
        assertEquals("ses_Op3nC0deOp3nC0deOp3nC0deAb",
            openCodeRoute.matchEntire("/chat/opencode/ses_Op3nC0deOp3nC0deOp3nC0deAb")?.groupValues?.get(1))
        assertNull(itermTabRoute.matchEntire("/tab/not-a-uuid"))
    }

    @Test fun windowsShowTheStatusAndAgentTheMacReports() {
        val window = JSONObject().put("agentStatus", "waiting").put("agent", "codex")
        assertEquals(AgentStatus.WAITING, agentStatus(window))
        assertEquals("Codex", agentName(window))
        assertEquals("Claude", agentName(JSONObject().put("agentStatus", "busy")))
        assertEquals("python3", agentName(JSONObject().put("agent", "program").put("program", "python3")))
        assertEquals("Program", agentName(JSONObject().put("agent", "program")))
        assertNull(agentStatus(JSONObject().put("agentStatus", "sleeping")))
        assertNull(agentStatus(null))
    }

    @Test fun tmuxTabsAreNamedBySessionAndPlace() {
        val tab = JSONObject().put("name", "tmux attach").put("location", "Window 2 · Tab 3")
        assertEquals("tmux attach · Window 2 · Tab 3", tabLabel(tab))
        assertEquals("Window 2 · Tab 3", tmuxClientLabel(tab))
        assertEquals("work · Window 2 · Tab 3", tmuxClientLabel(JSONObject(tab.toString()).put("sessionName", "work")))
        assertEquals("work", tmuxClientLabel(JSONObject().put("sessionName", "work")))
        assertEquals("iTerm tab", tmuxClientLabel(JSONObject()))
    }
}
