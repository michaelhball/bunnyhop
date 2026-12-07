package dev.bunnyhop

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DeckPagesTest {
    private val notes = "/apps/com.apple.Notes"
    private val board = "/apps/com.brave.Browser/tab_1"
    private val editor = "/tmux/42-100/\$0:@1"

    private fun workPage(prefs: MemoryPreferences = MemoryPreferences()) = DeckPages(prefs).apply {
        add("Work", live = false)
        addPin(0, pin("Notes", "Mac app", notes))
        addPin(0, pin("Board", "Brave Browser tab", board))
        addPin(0, pin("editor", "tmux window", editor, "TAB-1"))
    }

    private fun DeckPages.labels(page: Int) = pins(page).objects().map { it.string("label") }
    private fun DeckPages.routes(page: Int) = pins(page).objects().map { it.string("route") }

    @Test fun aFirstLaunchSavesAnEmptyLayoutAndOffersTheFirstHop() {
        val prefs = MemoryPreferences()
        val deck = DeckPages(prefs)
        assertEquals(0, deck.count)
        assertEquals(false, deck.firstHopPaused)
        assertEquals(3, prefs.getInt("layoutVersion", 0))
        assertEquals(false, DeckPages(prefs).firstHopPaused)
    }

    @Test fun theFirstButtonMakesItsPageAndItsFirstTapEndsTheFirstHop() {
        val prefs = MemoryPreferences()
        val deck = DeckPages(prefs)
        assertTrue(deck.createFirstButton(" My Mac ", OpenMacApp("com.apple.Notes", "Notes")))
        assertFalse(deck.createFirstButton("Again", OpenMacApp("com.apple.Notes", "Notes")))
        assertEquals("My Mac", deck.title(0))
        assertEquals(listOf(notes), deck.routes(0))
        assertEquals(0, deck.firstHopPage)
        assertTrue(deck.finishFirstHop(deck.pins(0).getJSONObject(0)))
        assertNull(deck.firstHopPaused)
        assertEquals(-1, deck.firstHopPage)
        assertFalse(prefs.contains("firstHopPaused"))
        assertNull(DeckPages(prefs).firstHopPaused)
    }

    @Test fun addingAPageOrDeletingTheFirstHopPageEndsTheFirstHop() {
        val added = DeckPages(MemoryPreferences())
        added.add("Work", live = false)
        assertNull(added.firstHopPaused)
        val deleted = DeckPages(MemoryPreferences())
        deleted.createFirstButton("My Mac", OpenMacApp("com.apple.Notes", "Notes"))
        deleted.delete(0)
        assertNull(deleted.firstHopPaused)
        assertFalse(deleted.createFirstButton("My Mac", OpenMacApp("com.apple.Notes", "Notes")))
    }

    @Test fun aPageAddsEachTargetOnce() {
        val deck = workPage()
        deck.addPin(0, pin("Notes again", "Mac app", notes))
        assertEquals(listOf("Notes", "Board", "editor"), deck.labels(0))
    }

    @Test fun movedButtonsKeepTheirOrderAndNewButtonsFollow() {
        val deck = workPage()
        val visible = deck.routes(0)
        deck.moveButton(0, editor, notes, visible)
        assertEquals(listOf(editor, notes, board), deck.orderedButtons(0, visible))
        val more = "/apps/com.apple.mail"
        assertEquals(listOf(editor, notes, board, more), deck.orderedButtons(0, visible + more))
        assertEquals(listOf(editor, board), deck.orderedButtons(0, listOf(board, editor)))
    }

    @Test fun pickAgainKeepsTheButtonsPlaceAndName() {
        val deck = workPage()
        deck.moveButton(0, editor, notes, deck.routes(0))
        val sprint = "/apps/com.brave.Browser/tab_2"
        assertTrue(deck.replacePin(0, 1, "Sprint board", "Brave Browser tab", sprint, ""))
        assertEquals(listOf("Notes", "Board", "editor"), deck.labels(0))
        assertEquals(listOf(editor, notes, sprint), deck.orderedButtons(0, deck.routes(0)))
    }

    @Test fun pickAgainNamesATmuxButtonAfterItsNewWindow() {
        val deck = workPage()
        val logs = "/tmux/42-100/\$0:@2"
        assertTrue(deck.replacePin(0, 2, "logs", "tmux window", logs, "TAB-2"))
        val entry = deck.pins(0).getJSONObject(2)
        assertEquals(listOf("logs", logs, "TAB-2"), listOf(entry.string("label"), entry.string("route"), entry.string("tmuxSource")))
        assertTrue(deck.replacePin(0, 2, "logs", "Mac app", "/apps/com.apple.mail", ""))
        assertFalse(deck.pins(0).getJSONObject(2).has("tmuxSource"))
    }

    @Test fun pickAgainRefusesATargetAnotherButtonOpens() {
        val deck = workPage()
        assertFalse(deck.replacePin(0, 0, "Board", "Brave Browser tab", board, ""))
        assertFalse(deck.replacePin(0, 5, "Mail", "Mac app", "/apps/com.apple.mail", ""))
        assertEquals(listOf(notes, board, editor), deck.routes(0))
    }

    @Test fun movingAPageKeepsTheSelectedPageSelected() {
        val prefs = MemoryPreferences()
        val deck = DeckPages(prefs)
        for (title in listOf("A", "B", "C")) deck.add(title, live = false)
        assertEquals(0, deck.movePage(0, 2, selected = 1))
        assertEquals(listOf("B", "C", "A"), (0 until deck.count).map(deck::title))
        assertEquals(0, prefs.getInt("currentPage", -1))
        assertEquals(1, deck.movePage(1, 1, selected = 1))
    }

    @Test fun buttonsTakeTheNamesTheMacReportsForTheirWindows() {
        val deck = workPage()
        val reply = listOf(JSONObject().put("pinRoute", editor).put("name", "server"), JSONObject().put("name", "stray"))
        assertTrue(deck.updateWindowNames(reply))
        assertEquals(listOf("Notes", "Board", "server"), deck.labels(0))
        assertFalse(deck.updateWindowNames(reply))
    }

    @Test fun aRelaunchReadsBackPagesSourcesAndOrder() {
        val prefs = MemoryPreferences()
        val deck = workPage(prefs)
        deck.add("tmux", live = true, source = TmuxSource("TAB-1", "42-100/\$0"))
        deck.moveButton(0, board, notes, deck.routes(0))
        deck.rename(0, "Desk")
        deck.setSource(1, TmuxSource("TAB-3", "43-200/\$1"))
        val relaunched = DeckPages(prefs)
        assertEquals(listOf("Desk", "tmux"), (0 until relaunched.count).map(relaunched::title))
        assertEquals(listOf(false, true), (0 until relaunched.count).map(relaunched::live))
        assertEquals(TmuxSource("TAB-3", "43-200/\$1"), relaunched.source(1))
        assertEquals(listOf(board, notes, editor), relaunched.orderedButtons(0, relaunched.routes(0)))
    }
}
