package dev.bunnyhop

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.SharedPreferences
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.net.ConnectivityManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.ViewConfiguration
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowInsets
import android.view.Window
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.*
import android.text.Editable
import android.text.TextUtils
import android.text.TextWatcher
import com.google.zxing.client.android.Intents
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.concurrent.Executors
import kotlin.math.abs
import kotlin.math.roundToInt

private const val REVOKED = "Disconnected by Mac. Pair again to reconnect."

class DeckActivity : Activity() {
    private val prefs by lazy { getSharedPreferences("DeckActivity", MODE_PRIVATE) }
    private val deckPrefs by lazy { layoutPreferences(mac?.fingerprint) }
    private val deck by lazy { DeckPages(deckPrefs) }
    private var mac: MacConnection? = null
    private val source get() = deck.source(page)
    private var page = 0
    private var visible = false
    private var connected = false
    private var reading = false
    private var pairingMac = false
    private val discovery by lazy { MacDiscovery(this) }
    private var discoverAfter = 0L
    private var sending = false
    private var generation = 0
    private var revision = 0L
    /** The last state reply whose windows the page shows, and the last reply of all. */
    private var previous: MacState? = null
    private var latest: MacState? = null
    private var actionNotice = ""
    private var tmuxNotice = ""
    private val picker by lazy {
        TargetPicker(this, surface, { mac }, ::load, ::fetchOpenApps) { current, choose ->
            chooseSource(current, acceptSole = true, choose = choose)
        }
    }
    private var macNotice = ""
    private var needsClient = false
    private lateinit var clientPrompt: LinearLayout
    private lateinit var clientMessage: TextView
    private data class Command(val route: String, val source: TmuxSource, val name: String?, val finished: ((String?) -> Unit)?)
    private val pending = ArrayDeque<Command>()
    private val icons by lazy { AppIcons(java.io.File(cacheDir, "app-icons")) }
    private val reader = Executors.newSingleThreadExecutor()
    private val commands = Executors.newSingleThreadExecutor()
    private val config = Executors.newSingleThreadExecutor()
    private val ui = Handler(Looper.getMainLooper())
    private val localNetwork by lazy { LocalNetworkMonitor(getSystemService(ConnectivityManager::class.java), ui, ::onLocalNetworkChanged) }
    private var networkChanged = false
    private var missedHop = false
    private val refresh = Runnable { refreshState() }
    private lateinit var setup: Button
    private lateinit var brandIcon: ImageView
    private lateinit var guide: ScrollView
    private lateinit var guideBody: LinearLayout
    private enum class Guide { PAIR, MAKE, TRY, LATER, NONE }
    private var guideScreen = Guide.NONE
    private var refreshFirstApps: (() -> Unit)? = null
    private var firstHopSending = false
    private lateinit var addButton: Button
    private lateinit var status: TextView
    private lateinit var statusRow: LinearLayout
    private lateinit var retry: Button
    private lateinit var indicator: View
    private lateinit var nav: LinearLayout
    private lateinit var navScroll: HorizontalScrollView
    private lateinit var surface: PageSurface
    private lateinit var pageContent: LinearLayout
    private lateinit var grid: LinearLayout
    private var pinTiles: List<Tile> = emptyList()
    private val windowTiles = mutableMapOf<String, WindowTile>()
    private val pinnedWindows = mutableMapOf<String, TmuxTile>()
    private val pinnedChats = mutableMapOf<String, ActivityTile>()
    private val pinnedSessions = mutableMapOf<String, ActivityTile>()
    private val pinnedTabs = mutableMapOf<String, ActivityTile>()
    private val pinnedOpenCode = mutableMapOf<String, ActivityTile>()
    private lateinit var dictation: Dictation
    private var columns = 1

    private fun layoutPreferences(fingerprint: String?): SharedPreferences {
        val first = prefs.getString("firstDeckMac", null)
        val last = prefs.getString("lastDeckMac", null)
        val owner = fingerprint ?: last
        if (fingerprint != null && (first == null || fingerprint != last)) {
            prefs.edit().apply {
                if (first == null) putString("firstDeckMac", fingerprint)
                putString("lastDeckMac", fingerprint)
            }.apply()
        }
        // The first verified Mac inherits the existing deck, including legacy
        // layouts. Disconnecting leaves the last Mac's deck available offline.
        return if (owner == null || first == null || owner == first) prefs
        else getSharedPreferences("deck-$owner", MODE_PRIVATE)
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        keepScreenOn(prefs.getBoolean("keepScreenOn", false))
        mac = MacConnection.restore(prefs, contentResolver)
        val root = column().apply {
            setBackgroundColor(paper); setPadding(dp(18), dp(12), dp(18), dp(12))
        }
        if (android.os.Build.VERSION.SDK_INT >= 35) {
            root.setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(dp(18) + bars.left, dp(12) + bars.top, dp(18) + bars.right, dp(12) + bars.bottom)
                insets
            }
        }
        setContentView(root)
        val header = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        // Fredoka sets the name bunnyhop and nothing else. Its weight axis gives the brand's semibold.
        val title = label(getString(R.string.app_name), 32).apply {
            typeface = resources.getFont(R.font.fredoka)
            setFontVariationSettings("'wght' 600")
        }
        title.maxLines = 1
        title.ellipsize = TextUtils.TruncateAt.END
        val brand = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        brandIcon = ImageView(this).apply {
            setImageResource(R.mipmap.ic_launcher)
            visibility = View.GONE
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        brand.addView(brandIcon, params(dp(36), dp(36)).apply { marginEnd = dp(8) })
        brand.addView(title, params(-2, -2))
        indicator = View(this).apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES }
        brand.addView(indicator, params(dp(10), dp(10)).apply { marginStart = dp(8) })
        header.addView(brand, LinearLayout.LayoutParams(0, -2, 1f))
        addButton = button("+") { addMenu() }.apply {
            textSize = 30f; contentDescription = "Add a button"; tooltipText = contentDescription
            minimumHeight = dp(76); setTextColor(cream)
            background = RippleDrawable(ColorStateList.valueOf(0x33ffffff), background(paper).apply {
                setStroke(dp(1), muted, dp(5).toFloat(), dp(4).toFloat())
            }, null)
            setPadding(0, 0, 0, 0)
        }
        setup = button(if (mac == null) "Pair Mac" else "Settings") { if (mac == null) pairingMenu() else openSettings() }
        header.addView(setup); root.addView(header)
        statusRow = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL; visibility = View.GONE }
        status = label("", 14, muted).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        statusRow.addView(status, LinearLayout.LayoutParams(0, -2, 1f))
        retry = button("Retry") {
            discoverAfter = 0
            notice("Looking for your Mac…", true)
            retry.isEnabled = false
            mac?.let(::findMac)
            schedule(0)
        }
        statusRow.addView(retry, params(-2, dp(48)).apply { marginStart = dp(8) })
        root.addView(statusRow, params().apply { topMargin = dp(6) })
        guideBody = column().apply { isFocusableInTouchMode = true }
        guide = ScrollView(this).apply { addView(guideBody); visibility = View.GONE }
        root.addView(guide)
        navScroll = object : HorizontalScrollView(this) {
            override fun onInterceptTouchEvent(event: MotionEvent): Boolean {
                // A stationary hold belongs to the tab, even when the first move and
                // the long-press callback reach the UI thread in the same frame.
                if (event.actionMasked == MotionEvent.ACTION_MOVE &&
                    (event.eventTime - event.downTime >= ViewConfiguration.getLongPressTimeout() ||
                        !(canScrollHorizontally(-1) || canScrollHorizontally(1)))) return false
                return super.onInterceptTouchEvent(event)
            }
        }.apply { isHorizontalScrollBarEnabled = false }
        nav = LinearLayout(this); navScroll.addView(nav); root.addView(navScroll, params().apply { topMargin = dp(10) })
        surface = PageSurface(); root.addView(surface, LinearLayout.LayoutParams(-1, 0, 1f).apply {
            topMargin = dp(12); bottomMargin = dp(8)
        })
        pageContent = column()
        grid = column(); pageContent.addView(grid)
        clientPrompt = column().apply { gravity = Gravity.CENTER_HORIZONTAL; visibility = View.GONE }
        clientMessage = label("", 14, muted)
        clientPrompt.addView(clientMessage)
        clientPrompt.addView(button("Choose tmux session") { choosePageSource(page) }, params(-2, dp(48)).apply { topMargin = dp(8) })
        pageContent.addView(clientPrompt, params().apply { topMargin = dp(8) })
        surface.addView(ScrollView(this).apply { addView(pageContent); isFillViewport = true })
        surface.addOnLayoutChangeListener { _, left, _, right, _, _, _, _, _ ->
            val minWidth = dp((300 * resources.configuration.fontScale.coerceAtLeast(1f)).roundToInt())
            val next = if (right - left >= minWidth) 2 else 1
            if (next != columns) {
                columns = next
                layoutPageTiles()
            }
        }
        dictation = Dictation(this, prefs, { connected }, { route, finished -> action(route, finished = finished) },
            { route -> mac?.let { connection -> commands.execute { runCatching { connection.request(route, true) } } } },
            { problem -> if (visible) { actionNotice = problem; notice(problem) } })
        root.addView(dictation.button, params(-1, dp(60)))
        showPage(deckPrefs.getInt("currentPage", 0))
        controls(false)
        localNetwork.start()
        if (state == null && intent.action == Intent.ACTION_VIEW) confirmPair(intent.dataString.orEmpty())
    }

    private fun newPage() {
        fun create(live: Boolean) = input(surface, "Name this page", if (live) "tmux" else "") {
            deck.add(it, live); showPage(deck.count - 1)
            if (live && connected) choosePageSource(page, acceptSole = true)
        }
        menu("Add a page", listOf("Blank page" to { create(false) }, "Live tmux windows" to { create(true) }))
    }
    private fun showPage(index: Int, reload: Boolean = false) {
        val oldPage = page
        page = if (deck.count == 0) -1 else index.coerceIn(0, deck.count - 1)
        if (deckPrefs.getInt("currentPage", -1) != page) deckPrefs.edit().putInt("currentPage", page).apply()
        val refreshPage = oldPage != page || reload
        if (refreshPage) resetPageState()
        updateClientPrompt()
        if (connected) notice(pageNotice())
        (surface.getChildAt(0) as ScrollView).scrollTo(0, 0)
        nav.removeAllViews()
        for (i in 0 until deck.count) {
            val tab = button(deck.title(i), if (i == page) wine else card) { showPage(i) }
            tab.isSelected = i == page
            reordering.attach(tab, { DragItem.Tab(i) }) { editPage(i) }
            nav.addView(tab, params(-2, dp(46)).apply { rightMargin = dp(6) })
            if (i == page) navScroll.post { navScroll.smoothScrollTo(tab.left - dp(6), 0) }
        }
        val newPage = button(if (page < 0) "+  Add your first page" else "+") { newPage() }.apply {
            contentDescription = "Add a page"; tooltipText = contentDescription
        }
        nav.addView(newPage, params(if (page < 0) -2 else dp(48), dp(48)))
        renderPins()
        updateGuide()
        if (refreshPage) schedule(0)
    }

    private fun updateGuide(reloadApps: Boolean = false) {
        val next = when {
            deck.firstHopPaused == null -> Guide.NONE
            deck.firstHopPaused == true -> Guide.LATER
            mac == null -> Guide.PAIR
            deck.count == 0 -> Guide.MAKE
            deck.firstHopPage == page -> Guide.TRY
            else -> Guide.LATER
        }
        if (next == guideScreen) {
            if (reloadApps) refreshFirstApps?.invoke()
            return
        }
        guideScreen = next
        refreshFirstApps = null
        guideBody.removeAllViews()
        val intro = next == Guide.PAIR || next == Guide.MAKE
        for (view in listOf(setup, navScroll, surface, dictation.button)) view.visibility = if (intro) View.GONE else View.VISIBLE
        brandIcon.visibility = if (intro) View.VISIBLE else View.GONE
        if (next == Guide.TRY) {
            guide.removeView(guideBody); pageContent.addView(guideBody, 0, params())
        } else if (guideBody.parent === pageContent) {
            pageContent.removeView(guideBody); guide.addView(guideBody)
        }
        guide.visibility = if (intro || next == Guide.LATER) View.VISIBLE else View.GONE
        guide.layoutParams = (if (intro) LinearLayout.LayoutParams(-1, 0, 1f) else params()).apply { topMargin = dp(8) }
        guide.scrollTo(0, 0)
        when (next) {
            Guide.PAIR -> {
                guideHeading("Pair your Mac", "Use your phone as a shortcut to the apps and windows on your Mac.")
                guideBody.addView(label("Open bunnyhop on your Mac. Click the bunny in the menu bar and choose Pair phone…", 16).apply {
                    background = background(card)
                    setPadding(dp(14), dp(12), dp(14), dp(12))
                }, guideRow())
                guideBody.addView(label("Keep both devices on the same local network.", 14, muted), guideRow())
                guideBody.addView(button("Scan Mac QR code", wine, ::scanMac), guideRow())
                guideBody.addView(button("Paste pairing link") { pastePairingLink() }, guideRow())
                guideBody.addView(button("I need the Mac app") {
                    message("The Mac companion", "Open bunnyhop from Applications on your Mac. If you need a copy, ask the person who invited you to test for the Mac app.")
                }, guideRow())
            }
            Guide.MAKE -> buildFirstButtonForm()
            Guide.TRY -> guideHeading("Try your first hop", "Tap your new button to bring the app forward on your Mac.")
            Guide.LATER -> guideBody.addView(button("Continue setup") {
                deck.pauseFirstHop(false)
                showPage(deck.firstHopPage.takeIf { it >= 0 } ?: page)
            })
            Guide.NONE -> return
        }
        if (next != Guide.LATER) guideBody.addView(button("Set up later") {
            deck.pauseFirstHop(true); updateGuide()
        }.apply { setTextColor(cream); background = background(paper) }, guideRow())
        if (intro) guideBody.addView(button("Privacy policy", paper, ::openPrivacyPolicy), guideRow())
    }

    private fun guideRow() = params().apply { topMargin = dp(8) }
    private fun guideHeading(title: String, description: String) {
        guideBody.addView(label(title, 24).apply { setTypeface(typeface, Typeface.BOLD) }, guideRow())
        guideBody.addView(label(description, 16, muted), guideRow())
    }

    private fun buildFirstButtonForm() {
        guideHeading("Make your first button", "Choose an app that’s open on your Mac.")
        val choices = column()
        guideBody.addView(choices, guideRow())
        val feedback = label("", 14, muted).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        guideBody.addView(feedback, guideRow())
        val refreshApps = button("Refresh open apps") { refreshFirstApps?.invoke() }
        guideBody.addView(refreshApps)
        val name = EditText(this).apply {
            id = View.generateViewId()
            setSingleLine(); imeOptions = EditorInfo.IME_ACTION_DONE
            setTextColor(Color.WHITE); backgroundTintList = ColorStateList.valueOf(cream)
            setText(deck.firstPageName); setSelectAllOnFocus(true)
        }
        guideBody.addView(label("Page name", 15).apply { labelFor = name.id }, guideRow())
        guideBody.addView(name)
        guideBody.addView(label("Pages group your buttons. Swipe between them.", 14, muted))
        var apps = emptyList<OpenMacApp>()
        val create = button("Create page and button", wine) {
            val app = apps.find { it.id == deck.firstAppID } ?: return@button
            if (connected && deck.createFirstButton(name.text.toString(), app)) {
                getSystemService(android.view.inputmethod.InputMethodManager::class.java)?.hideSoftInputFromWindow(name.windowToken, 0)
                showPage(deck.count - 1)
            }
        }
        guideBody.addView(create, guideRow())
        fun validate() {
            create.isEnabled = connected && name.text.isNotBlank() && apps.any { it.id == deck.firstAppID }
            create.alpha = if (create.isEnabled) 1f else .45f
        }
        fun showChoices() {
            choices.removeAllViews()
            val selected = apps.find { it.id == deck.firstAppID }
            val short = apps.take(3).toMutableList()
            if (selected != null && selected !in short) short[short.lastIndex] = selected
            for (app in short) {
                val row = Tile(this).apply {
                    minimumHeight = dp(48)
                    isSelected = app == selected
                    if (isSelected) background = RippleDrawable(ColorStateList.valueOf(0x33ffffff), background(wine), null)
                    contentDescription = app.name
                    setOnClickListener { deck.firstAppID = app.id; showChoices() }
                }
                val icon = ImageView(this).apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }
                row.addView(icon, params(dp(28), dp(28)).apply { marginEnd = dp(9) })
                mac?.let { connection -> icons.load(connection, app.id) { icon.setImageBitmap(it) } }
                row.addView(label(app.name, 16), LinearLayout.LayoutParams(0, -2, 1f))
                if (row.isSelected) row.addView(label("✓", 18, cream))
                choices.addView(row, params().apply { topMargin = dp(3) })
            }
            if (apps.size > short.size) choices.addView(button("More apps…") {
                val offered = apps
                menu("Open Mac apps", offered.map { app ->
                    app.name to { if (guideScreen == Guide.MAKE && offered === apps) { deck.firstAppID = app.id; showChoices() } }
                })
            })
            validate()
        }
        name.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                deck.firstPageName = s.toString(); validate()
            }
            override fun afterTextChanged(s: Editable?) {}
        })
        var request = 0
        refreshFirstApps = {
            val version = ++request
            apps = emptyList(); showChoices()
            refreshApps.isEnabled = false
            feedback.visibility = View.VISIBLE
            feedback.text = if (connected) "Loading open apps…" else "Waiting for your Mac…"
            val connection = mac
            if (connected && connection != null) fetchOpenApps(connection) { result ->
                if (version == request && choices.parent === guideBody) {
                    refreshApps.isEnabled = true
                    result.onSuccess { latest ->
                        apps = latest
                        if (apps.none { it.id == deck.firstAppID }) deck.firstAppID = null
                        feedback.text = "Open an app on your Mac, then refresh."
                        feedback.visibility = if (apps.isEmpty()) View.VISIBLE else View.GONE
                    }.onFailure { feedback.text = errorText(it) }
                    showChoices()
                }
            }
        }
        refreshFirstApps?.invoke()
    }

    private fun resetPageState() {
        revision++; previous = null; tmuxNotice = ""; actionNotice = ""; macNotice = ""; needsClient = false
        focusRoutes = emptyList()
        windowTiles.clear()
    }
    private inner class PageSurface : FrameLayout(this@DeckActivity) {
        private var startX = 0f
        private var startY = 0f
        override fun onInterceptTouchEvent(e: MotionEvent): Boolean {
            if (e.actionMasked == MotionEvent.ACTION_DOWN) { startX = e.x; startY = e.y }
            val dx = abs(e.x - startX)
            return e.actionMasked == MotionEvent.ACTION_MOVE && dx > dp(28) && dx > 1.5 * abs(e.y - startY)
        }
        override fun onTouchEvent(e: MotionEvent): Boolean {
            if (e.actionMasked == MotionEvent.ACTION_UP) {
                val dx = e.x - startX
                if (abs(dx) > dp(44)) showPage(page + if (dx < 0) 1 else -1) else performClick()
            }
            return true
        }
        override fun performClick(): Boolean { super.performClick(); return true }
    }
    private fun layoutTiles(container: LinearLayout, tiles: List<View>) {
        container.removeAllViews()
        val count = columns
        for (group in tiles.chunked(count)) {
            val row = LinearLayout(this).apply { isBaselineAligned = false }
            for (i in 0 until count) {
                val tile = group.getOrNull(i) ?: Space(this)
                (tile.parent as? LinearLayout)?.removeView(tile)
                row.addView(tile, LinearLayout.LayoutParams(0, -1, 1f).apply {
                    if (i > 0) marginStart = dp(7)
                })
            }
            container.addView(row, params().apply { bottomMargin = dp(7) })
        }
    }

    private fun windowTile(target: String) = WindowTile(this, target).apply {
        setOnClickListener { action(pinRoute) }
        reordering.attach(this, { DragItem.Hop(page, pinRoute) }) { renameWindow(pinRoute, name) }
    }

    private fun renderPins() {
        pinnedWindows.clear(); pinnedChats.clear(); pinnedSessions.clear(); pinnedTabs.clear(); pinnedOpenCode.clear()
        pinTiles = if (page < 0) emptyList() else deck.pins(page).objects().mapIndexed { index, entry ->
            val route = entry.string("route")
            val name = entry.string("label")
            val kind = entry.string("kind")
            val chatID = codexChatRoute.matchEntire(route)?.groupValues?.get(1)?.lowercase()
            val sessionID = claudeCodeRoute.matchEntire(route)?.groupValues?.get(1)?.lowercase()
            val tabID = itermTabRoute.matchEntire(route)?.groupValues?.get(1)?.lowercase()
            val openCodeID = openCodeRoute.matchEntire(route)?.groupValues?.get(1)
            val tile = when {
                route.startsWith("/tmux/") -> TmuxTile(this)
                chatID != null -> ActivityTile(this, "Codex")
                sessionID != null -> ActivityTile(this, "Claude")
                tabID != null -> ActivityTile(this, "Claude")
                openCodeID != null -> ActivityTile(this, "OpenCode")
                else -> Tile(this)
            }.apply {
                contentDescription = "$name, $kind"
                setOnClickListener {
                    if (entry.optBoolean("firstHop")) tryFirstHop(entry)
                    else action(route, targetSource = pinSource(entry))
                }
                reordering.attach(this, { DragItem.Hop(page, route) }) { editPin(index) }
                alpha = if (connected) 1f else .65f
            }
            val app = routeApp(route)
            if (tile is TmuxTile) {
                tile.bind(name, kind)
                pinnedWindows[route] = tile
            } else if (app.isNotEmpty()) {
                val icon = ImageView(this).apply {
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                    scaleType = ImageView.ScaleType.FIT_CENTER
                    visibility = View.GONE
                }
                tile.addView(icon, params(dp(36), dp(36)).apply { marginEnd = dp(8) })
                val title = tileTitle().apply { text = name }
                val labels = if (tile is ActivityTile && (chatID ?: sessionID ?: tabID ?: openCodeID) != null) {
                    tile.describeAs("$name, $kind")
                    when {
                        chatID != null -> pinnedChats[chatID] = tile
                        sessionID != null -> pinnedSessions[sessionID] = tile
                        tabID != null -> pinnedTabs[tabID] = tile
                        openCodeID != null -> pinnedOpenCode[openCodeID] = tile
                    }
                    column().apply { addView(title); addView(tile.activityLabel) }
                } else title
                tile.addView(labels, params(0, -2).apply { weight = 1f })
                mac?.let { connection ->
                    icons.load(connection, app) { bitmap ->
                        if (mac === connection) { icon.setImageBitmap(bitmap); icon.visibility = View.VISIBLE }
                    }
                }
            } else {
                tile.orientation = LinearLayout.VERTICAL
                tile.addView(label(kind, 12, cream)); tile.addView(tileTitle().apply { text = name })
            }
            tile
        }
        layoutPageTiles()
        updatePinnedActivity()
    }

    private fun updatePinnedActivity() {
        val state = latest
        for ((id, tile) in pinnedChats) tile.showActivity(state?.codex?.get(id))
        for ((id, tile) in pinnedSessions) tile.showActivity(state?.claudeCode?.get(id))
        for ((id, tile) in pinnedOpenCode) tile.showActivity(state?.openCode?.get(id))
        for ((id, tile) in pinnedTabs) tile.showAgent(state?.tabs?.get(id))
        for ((route, tile) in pinnedWindows) tile.showAgent(state?.pinWindows?.get(route)?.agent)
    }

    private fun tryFirstHop(entry: JSONObject) {
        if (firstHopSending) return
        val session = generation
        firstHopSending = true
        action(entry.string("route"), finished = { failure ->
            firstHopSending = false
            if (visible && session == generation && !isDestroyed) {
                actionNotice = failure ?: if (deck.finishFirstHop(entry)) "First hop complete. Use + to add another button." else ""
                notice(actionNotice)
                updateGuide()
            }
        })
    }

    private fun layoutPageTiles() {
        if (page < 0) { visibleTiles = emptyMap(); visibleRoutes = emptyList(); grid.removeAllViews(); return }
        val tiles = linkedMapOf<String, View>()
        deck.pins(page).objects().zip(pinTiles).forEach { (entry, tile) -> tiles[entry.string("route")] = tile }
        if (deck.live(page)) windowTiles.values.forEach { tiles.putIfAbsent(it.pinRoute, it) }
        visibleTiles = tiles
        updateFocus()
        visibleRoutes = deck.orderedButtons(page, tiles.keys)
        layoutTiles(grid, visibleRoutes.mapNotNull(tiles::get) + addButton)
    }

    private val reordering = Reordering({ if (it is DragItem.Tab) nav else grid }, ::neighbour, ::move)
    private var visibleRoutes = emptyList<String>()
    private var visibleTiles = emptyMap<String, View>()
    private var focusRoutes = emptyList<String>()
    private fun updateFocus() {
        val focused = focusRoutes.firstOrNull(visibleTiles::containsKey)
        for ((route, tile) in visibleTiles) {
            val selected = route == focused
            if (tile.isSelected == selected) continue
            tile.isSelected = selected
            tile.foreground = if (selected) background(Color.TRANSPARENT).apply {
                setStroke(dp(3), Color.rgb(201, 72, 115))
            } else null
        }
    }

    private fun move(from: DragItem, to: DragItem) {
        if (from == to) return
        when {
            from is DragItem.Tab && to is DragItem.Tab -> {
                page = deck.movePage(from.index, to.index, page)
                showPage(page)
            }
            from is DragItem.Hop && to is DragItem.Hop && from.owner == page && to.owner == page -> {
                deck.moveButton(page, from.route, to.route, visibleRoutes)
                layoutPageTiles()
            }
        }
    }

    private fun neighbour(item: DragItem, offset: Int): DragItem? = when (item) {
        is DragItem.Tab -> (item.index + offset).takeIf { it in 0 until deck.count }?.let { DragItem.Tab(it) }
        is DragItem.Hop -> visibleRoutes.indexOf(item.route).takeIf { item.owner == page && it >= 0 }
            ?.let { visibleRoutes.getOrNull(it + offset) }?.let { DragItem.Hop(page, it) }
    }

    private fun editPage(target: Int) {
        val choices = mutableListOf<Pair<String, () -> Unit>>("Rename page" to {
            input(surface, "Rename page", deck.title(target)) { deck.rename(target, it); showPage(page) }
        })
        if (deck.live(target)) choices.add("Choose tmux session" to { choosePageSource(target) })
        choices.add((if (deck.live(target)) "Hide live tmux windows" else "Show live tmux windows") to {
            val live = !deck.live(target)
            deck.setLive(target, live)
            if (page == target) showPage(page, reload = true)
            if (live && connected && deck.source(target) == TmuxSource()) choosePageSource(target, acceptSole = true)
        })
        choices.add("Delete page" to {
            AlertDialog.Builder(this).setTitle("Delete " + deck.title(target) + "?")
                .setMessage("This removes the page and its buttons.").setNegativeButton("Cancel", null)
                .setPositiveButton("Delete") { _, _ ->
                    deck.delete(target); showPage(if (page >= target) page - 1 else page, reload = page == target)
                }.show()
        })
        menu(deck.title(target), choices)
    }

    private fun updateClientPrompt() {
        val unboundOffline = !connected && source == TmuxSource()
        clientPrompt.visibility = if (deck.live(page) && (needsClient || unboundOffline)) View.VISIBLE else View.GONE
        if (unboundOffline) clientMessage.text = "Choose the tmux session for this page."
    }
    private fun choosePageSource(target: Int, acceptSole: Boolean = false) {
        if (mac == null) { pairingMenu(); return }
        chooseSource(deck.source(target), acceptSole, quietWhenEmpty = acceptSole) { selected ->
            deck.setSource(target, selected)
            if (page == target) showPage(page, reload = true)
        }
    }

    private fun chooseSource(current: TmuxSource, acceptSole: Boolean, quietWhenEmpty: Boolean = false, choose: (TmuxSource) -> Unit) {
        load("/tabs", TmuxSource()) { result ->
            val tabs = result.getJSONArray("tabs").objects().filter { it.optBoolean("tmux") }
            val sources = tabs.map { TmuxSource(it.string("id"), it.string("sessionKey")) }
            when {
                tabs.isEmpty() -> if (!quietWhenEmpty) message("No attached tmux sessions", "Attach a session in iTerm, then choose it here.")
                tabs.size == 1 && acceptSole -> choose(sources.first())
                else -> {
                    val exact = sources.indexOfFirst { it.tabId == current.tabId &&
                        (current.sessionKey.isEmpty() || it.sessionKey.isEmpty() || current.sessionKey == it.sessionKey) }
                    val checked = if (exact >= 0) exact else sources.indices.singleOrNull {
                        current.sessionKey.isNotEmpty() && sources[it].sessionKey == current.sessionKey
                    } ?: -1
                    AlertDialog.Builder(this).setTitle("Choose tmux session")
                        .setSingleChoiceItems(tabs.map(::tmuxClientLabel).toTypedArray(), checked) { dialog, index ->
                            dialog.dismiss(); choose(sources[index])
                        }.setNegativeButton("Cancel", null).show()
                }
            }
        }
    }
    private fun openSettings() {
        val body = column().apply { setPadding(dp(22), dp(12), dp(22), dp(8)) }
        dictation.addSettings(body)
        body.addView(label("Display", 16, muted).apply { setPadding(0, dp(18), 0, dp(6)) })
        body.addView(Switch(this).apply {
            text = "Keep screen on while bunnyhop is open"
            minHeight = dp(48)
            isChecked = prefs.getBoolean("keepScreenOn", false)
            setOnCheckedChangeListener { _, checked ->
                prefs.edit().putBoolean("keepScreenOn", checked).apply()
                keepScreenOn(checked)
            }
        })
        body.addView(label("Connection", 16, muted).apply { setPadding(0, dp(18), 0, dp(6)) })
        val dialog = AlertDialog.Builder(this).setTitle("Settings")
            .setView(ScrollView(this).apply { addView(body) }).setPositiveButton("Done", null).create()
        body.addView(button("Pair Mac") { dialog.dismiss(); pairingMenu() })
        if (mac != null) body.addView(button("Connection details") { dialog.dismiss(); connectionDetails() })
        body.addView(button("Privacy policy", click = ::openPrivacyPolicy))
        dialog.show()
    }

    private fun keepScreenOn(enabled: Boolean) {
        if (enabled) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    private fun openPrivacyPolicy() {
        val url = getString(R.string.privacy_policy_url)
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: ActivityNotFoundException) {
            message("Privacy policy", url)
        }
    }
    private fun connectionDetails() {
        val connection = mac ?: return
        AlertDialog.Builder(this).setTitle("Connection details")
            .setMessage("Mac address: ${connection.host}\n${connection.cipherSuite ?: "Waiting for a secure connection"}")
            .setPositiveButton("Done", null)
            .setNeutralButton("Change address…") { _, _ ->
                editor(surface, "Mac address", connection.host, "Address from bunnyhop Settings on Mac") { address, finish ->
                    checkAddresses(connection, listOf(address), finish)
                }
            }.show()
    }


    private fun addMenu() {
        if (mac == null) { pairingMenu(); return }
        val target = page
        picker.chooseKind(Pick(null, deck.source(target)) { name, kind, route, tmuxSource ->
            deck.addPin(target, pin(name, kind, route, tmuxSource)); showPage(target)
        }, "Add to " + deck.title(target))
    }
    /** Choose a new target for a button, from the same list it was pinned from. The button keeps its place and name. */
    private fun pickAgain(index: Int) {
        if (mac == null) { pairingMenu(); return }
        val target = page
        val entry = deck.pins(target).optJSONObject(index) ?: return
        val route = entry.string("route")
        val label = entry.string("label")
        picker.pickAgain(entry, Pick(label, deck.source(target)) { name, kind, chosen, tmuxSource ->
            // A button that changed while the list was open keeps its target, and the choice becomes a new button.
            if (deck.pins(target).optJSONObject(index)?.string("route") != route) {
                deck.addPin(target, pin(name, kind, chosen, tmuxSource))
            } else if (!deck.replacePin(target, index, name, kind, chosen, tmuxSource)) {
                message(label, "Another button on this page already opens that.")
            }
            showPage(target)
        })
    }
    /** Offer to pick a button's target again after the Mac reports that its tab, window, or session is gone. */
    private fun offerPickAgain(route: String, problem: String) {
        val index = deck.pins(page).objects().indexOfFirst { it.string("route") == route }
        if (index < 0) { actionNotice = problem; notice(problem); return }
        AlertDialog.Builder(this).setTitle(deck.pins(page).getJSONObject(index).string("label")).setMessage(problem)
            .setPositiveButton("Pick again") { _, _ -> pickAgain(index) }
            .setNegativeButton("Cancel", null).show()
    }
    private fun fetchOpenApps(connection: MacConnection, cancelled: () -> Unit = {}, ready: (Result<List<OpenMacApp>>) -> Unit) {
        val session = generation
        config.execute {
            val result = runCatching { connection.openApps() }
            ui.post {
                if (!isDestroyed) {
                    if (visible && session == generation && mac === connection) ready(result) else cancelled()
                }
            }
        }
    }
    private fun renameWindow(route: String, name: String, targetSource: TmuxSource = source) {
        val connection = mac
        val originalPage = page
        editor(surface, "Rename tmux window", name, "Window name") { value, finish ->
            when {
                connection !== mac || originalPage != page -> finish("The tmux connection changed. Open the window again.")
                value.codePointCount(0, value.length) > 128 -> finish("Use 128 characters or fewer.")
                else -> action("$route/rename", value, finish, targetSource)
            }
        }
    }
    private fun editPin(index: Int) {
        val entries = deck.pins(page)
        val entry = entries.getJSONObject(index)
        val route = entry.string("route")
        val tmux = route.startsWith("/tmux/")
        val rename = if (tmux) "Rename tmux window" to { renameWindow(route, entry.string("label"), pinSource(entry)) }
            else "Rename" to { input(surface, "Button name", entry.string("label")) { entry.put("label", it); deck.save(); renderPins() } }
        menu(entry.string("label"), listOf(rename, "Pick again…" to { pickAgain(index) },
            "Remove button" to { deck.removePin(page, index); renderPins(); updateGuide() }))
    }
    /** Read a Mac route behind a progress dialog, and pass on its reply while the page and connection stay the same. */
    private fun load(path: String, tmuxSource: TmuxSource, ready: (JSONObject) -> Unit) {
        val connection = mac ?: return
        val session = generation
        val progress = AlertDialog.Builder(this).setMessage("Loading from Mac…").setNegativeButton("Cancel", null).show()
        config.execute {
            val result = runCatching { connection.request(path, source = tmuxSource.tabId,
                tmuxSession = if (path == "/state") tmuxSource.sessionKey.ifEmpty { "auto" } else "") }
            ui.post {
                if (isDestroyed || !progress.isShowing) return@post
                progress.dismiss()
                if (visible && session == generation) result.fold(ready) { message("Couldn’t load from Mac", errorText(it)) }
            }
        }
    }

    private fun pairingMenu() {
        menu("Pair Mac", listOf("Scan Mac QR code" to { scanMac() }, "Paste pairing link" to { pastePairingLink() },
                                "Privacy policy" to { openPrivacyPolicy() }))
    }
    private fun pastePairingLink() = input(surface, "Paste Mac pairing link", hint = "bunnyhop://pair?…") { confirmPair(it) }
    private fun scanMac() = startActivityForResult(Intent(this, PairScannerActivity::class.java).apply {
        action = "com.google.zxing.client.android.SCAN"
        putExtra(Intents.Scan.ORIENTATION_LOCKED, false)
        putExtra("SCAN_FORMATS", "QR_CODE")
        putExtra("PROMPT_MESSAGE", "Scan the QR code in the bunnyhop Mac menu")
    }, 7)
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.action == Intent.ACTION_VIEW) confirmPair(intent.dataString.orEmpty())
    }
    @Deprecated("Platform activity result callback")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 7 && resultCode == RESULT_OK) data?.getStringExtra("SCAN_RESULT")?.let(::confirmPair)
    }
    private fun confirmPair(link: String) {
        if (pairingMac) return
        val pairing = runCatching { Pairing.parse(link) }.getOrNull()
        if (pairing == null) { message("Invalid pairing code", "Use the QR code from the bunnyhop menu on your Mac."); return }
        AlertDialog.Builder(this).setTitle("Pair with Mac?")
            .setMessage("Connect securely to ${pairing.host}. Check that the code came from the bunny in your Mac’s menu bar.")
            .setPositiveButton("Pair") { _, _ -> pair(pairing) }
            .setNegativeButton("Cancel", null).show()
    }
    private fun pair(pairing: Pairing) {
        if (pairingMac) return
        pairingMac = true
        generation++; discovery.stop(); discardPending()
        val progress = AlertDialog.Builder(this).setMessage("Pairing with your Mac…").setCancelable(false).show()
        config.execute {
            val result = runCatching { MacConnection.pair(pairing, prefs, contentResolver) }
            ui.post {
                pairingMac = false
                if (!isDestroyed) {
                    progress.dismiss()
                    result.fold(::useConnection) {
                        // The dialog names only the kind of failure. The log keeps the exact cause for tests.
                        Log.w("bunnyhop", "Pairing failed", it)
                        message("Pairing failed", errorText(it)); schedule(0)
                    }
                }
            }
        }
    }
    private fun useConnection(connection: MacConnection?, state: MacState? = null) {
        discovery.stop(); discoverAfter = 0
        if (connection?.fingerprint != mac?.fingerprint) { missedHop = false; networkChanged = false }
        dictation.abandon()
        generation++; discardPending()
        if (connection != null && layoutPreferences(connection.fingerprint) !== deckPrefs) {
            // Drop views, editors and callbacks tied to the old Mac together.
            mac = null
            recreate()
            return
        }
        mac = connection
        resetPageState(); latest = null; controls(false)
        setup.text = if (mac == null) "Pair Mac" else "Settings"
        notice(""); renderPins()
        if (state == null) refreshState() else { render(state); schedule(1500) }
    }

    private fun findMac(connection: MacConnection) {
        val now = android.os.SystemClock.elapsedRealtime()
        if (now < discoverAfter) return
        discoverAfter = now + 30_000
        discovery.start(connection) { addresses -> checkAddresses(connection, addresses) }
    }

    private fun onLocalNetworkChanged(initial: Boolean) {
        val connection = mac ?: return
        if (isDestroyed || pairingMac) return
        if (!initial) networkChanged = true
        if (!visible) return
        if (initial) {
            if (!connected) schedule(0)
            return
        }
        generation++
        discardPending()
        discovery.stop()
        discoverAfter = 0
        controls(false)
        offlineNotice("Looking for your Mac…")
        findMac(connection)
        schedule(0)
    }

    private fun offlineNotice(detail: String) {
        val message = buildString {
            if (networkChanged) append("Network changed. ")
            append(detail)
            if (missedHop) append(" Tap your button again once connected.")
        }
        notice(message, true)
    }

    private fun checkAddresses(original: MacConnection, addresses: List<String>, finished: ((String?) -> Unit)? = null) {
        val session = generation
        val selected = source
        config.execute {
            var error = "Couldn’t reach your paired Mac."
            for (address in addresses) {
                val result = runCatching {
                    val candidate = original.atAddress(address)
                    val state = candidate.request("/state", source = selected.tabId, tmuxSession = selected.sessionKey.ifEmpty { "auto" })
                    Triple(candidate, MacState(state), candidate.encryptedPairing())
                }
                val verified = result.getOrNull()
                if (verified != null) {
                    ui.post {
                        if (mac === original && generation == session && visible) {
                            prefs.edit().putString("pairedMac", verified.third).apply()
                            useConnection(verified.first, verified.second.takeIf { selected == source })
                            finished?.invoke(null)
                        } else finished?.invoke("The connection changed. Open Connection details again.")
                    }
                    return@execute
                }
                val failure = result.exceptionOrNull() ?: continue
                error = errorText(failure)
                if (failure is MacError && failure.status == 401) {
                    ui.post {
                        if (mac === original && session == generation && visible) forgetRevokedMac()
                        finished?.invoke(REVOKED)
                    }
                    return@execute
                }
            }
            ui.post { finished?.invoke(error) }
        }
    }

    private fun forgetRevokedMac() {
        prefs.edit().remove("pairedMac").apply()
        useConnection(null)
        notice(REVOKED)
    }

    private fun discardPending() {
        while (pending.isNotEmpty()) pending.removeFirst().finished?.invoke("The request was interrupted. Try again.")
    }
    private fun action(route: String, name: String? = null, finished: ((String?) -> Unit)? = null, targetSource: TmuxSource = source) {
        if (!visible || !connected) {
            finished?.invoke("Reconnect to your Mac and try again.")
            if (visible) {
                val connection = mac
                if (connection == null) notice("Pair your Mac to use this button.")
                else {
                    missedHop = true
                    offlineNotice("Looking for your Mac…")
                    findMac(connection)
                    schedule(0)
                }
            }
            return
        }
        val scoped = if (route.startsWith("/tmux/")) targetSource.copy(sessionKey = sessionKey(route)) else TmuxSource()
        pending.addLast(Command(route, scoped, name, finished)); revision++; ui.removeCallbacks(refresh); sendNext()
    }
    private fun sendNext() {
        val connection = mac ?: return
        if (sending || pending.isEmpty()) return
        sending = true
        val command = pending.removeFirst(); val session = generation; val selected = command.source
        commands.execute {
            val result = runCatching {
                val body = command.name?.let { JSONObject().put("name", it) }
                val reply = connection.request(command.route, true, selected.tabId, body, tmuxSession = selected.sessionKey)
                // The Mac replies to a rename with the name tmux kept.
                if (command.name != null && reply.string("name") != command.name) {
                    throw MacError("Couldn’t confirm the window name on your Mac. Try again.", 409)
                }
            }
            ui.post {
                sending = false
                val failure = result.exceptionOrNull()
                if (visible && generation == session) {
                    if (failure != null) discardPending()
                    if (failure == null && command.name != null && command.route.startsWith("/tmux/")) {
                        if (deck.updateWindowNames(mapOf(command.route.removeSuffix("/rename") to command.name))) renderPins()
                    }
                    // The Mac reports 410 when a button's tab, window, or session is gone.
                    val gone = failure is MacError && failure.status == 410 && command.finished == null && command.name == null
                    actionNotice = if (command.finished == null && !gone) failure?.let(::errorText).orEmpty() else ""
                    notice(actionNotice)
                    if (gone) offerPickAgain(command.route, errorText(failure!!))
                }
                command.finished?.invoke(failure?.let(::errorText))
                if (pending.isNotEmpty()) sendNext() else schedule(0)
            }
        }
    }
    private fun schedule(delay: Long) {
        ui.removeCallbacks(refresh)
        if (visible && mac != null) ui.postDelayed(refresh, delay)
    }
    private fun refreshState() {
        val connection = mac ?: return
        if (!visible || reading || sending || pairingMac) return
        reading = true
        val session = generation; val version = revision; val selected = source
        val chats = pinnedChats.keys.toList()
        val sessions = pinnedSessions.keys.toList()
        val tabs = pinnedTabs.keys.toList()
        val openCodeSessions = pinnedOpenCode.keys.toList()
        val focusApps = mutableSetOf("app")
        if (deck.live(page)) focusApps.add("com.googlecode.iterm2")
        visibleRoutes.filter { !it.startsWith("/apps/") || it.count { c -> c == '/' } >= 3 }
            .map(::routeApp).filter(String::isNotEmpty).forEach(focusApps::add)
        reader.execute {
            val result = runCatching {
                MacState(connection.request("/state", source = selected.tabId,
                    tmuxSession = selected.sessionKey.ifEmpty { "auto" }, codexIDs = chats,
                    claudeCodeIDs = sessions, tabIDs = tabs, openCodeIDs = openCodeSessions,
                    focusApps = focusApps.toList()))
            }
            ui.post {
                reading = false
                if (!visible || sending) return@post
                if (session != generation || version != revision) { schedule(0); return@post }
                result.fold(::render) {
                    if (it is MacError && it.status == 401) {
                        forgetRevokedMac()
                    } else {
                        controls(false)
                        offlineNotice(errorText(it))
                        findMac(connection)
                    }
                }
                // Buttons on screen show the Mac's focus outline and activity, so they follow it closely.
                schedule(if (result.isSuccess && (deck.live(page) || visibleRoutes.isNotEmpty())) 350 else 1500)
            }
        }
    }
    private fun render(state: MacState) {
        networkChanged = false
        if (!connected) {
            discovery.stop(); discoverAfter = 0
            if (missedHop) { actionNotice = "Reconnected. Tap your button again."; missedHop = false }
        }
        macNotice = if (MacVersion.isCurrent(state.macVersion)) ""
            else "Update bunnyhop on your Mac to version ${MacVersion.REQUIRED} or later."
        tmuxNotice = state.notice
        needsClient = state.needsClient
        focusRoutes = state.focusRoutes
        updateFocus()
        latest = state
        if (!state.sameWindows(previous)) {
            previous = state
            // The Mac decides which tmux session a live page shows. After tmux or iTerm restarts it follows the
            // page's session to its new key and to the iTerm tab that shows it, so the page keeps what it reports.
            if (deck.live(page)) {
                deck.setSource(page, source.copy(tabId = state.sourceTab.ifEmpty { source.tabId },
                                                 sessionKey = state.sessionKey.ifEmpty { source.sessionKey }))
            }
            val targets = state.windows.map { it.target }
            val changed = windowTiles.keys.toList() != targets ||
                state.windows.any { windowTiles[it.target]?.pinRoute != it.pinRoute }
            val tiles = state.windows.map { window -> (windowTiles[window.target] ?: windowTile(window.target)).apply { update(window) } }
            if (changed) {
                windowTiles.clear(); tiles.associateByTo(windowTiles) { it.target }
                if (deck.live(page)) layoutPageTiles()
            }
            if (deck.updateWindowNames(state.pinWindows.mapValues { it.value.name })) renderPins()
        }
        updatePinnedActivity()
        if (deck.live(page) && windowTiles.isEmpty()) {
            needsClient = true
            if (tmuxNotice.isEmpty()) tmuxNotice = "Choose an attached session for this page."
        }
        if (needsClient) clientMessage.text = tmuxNotice.ifEmpty { "Choose the tmux session for this page." }
        notice(pageNotice())
        if (!connected) renderPins()
        controls(true)
    }
    private fun notice(text: String, retryable: Boolean = false) {
        if (status.text.toString() != text) status.text = text
        statusRow.visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        retry.visibility = if (retryable) View.VISIBLE else View.GONE
        retry.isEnabled = retryable
    }
    private fun pageNotice() =
        actionNotice.ifEmpty { if (deck.live(page) && !needsClient) tmuxNotice else "" }.ifEmpty { macNotice }
    private fun controls(enabled: Boolean) {
        if (!enabled) { focusRoutes = emptyList(); updateFocus() }
        val changed = connected != enabled
        if (!enabled && connected) {
            dictation.abandon()
            previous = null
            latest = null
            windowTiles.values.forEach { it.showActivity(null) }
            updatePinnedActivity()
        }
        connected = enabled
        updateClientPrompt()
        val description = if (enabled) "Connected to Mac" else if (mac == null) "Mac unpaired" else "Mac disconnected"
        if (indicator.contentDescription != description) {
            indicator.contentDescription = description
            indicator.tooltipText = description
            indicator.background = background(if (enabled) Color.rgb(106, 216, 152) else muted, 5)
        }
        dictation.setEnabled(enabled)
        windowTiles.values.forEach { it.alpha = if (enabled) 1f else .65f }
        pinTiles.forEach { it.alpha = if (enabled) 1f else .65f }
        updateGuide(reloadApps = changed)
    }
    override fun onResume() {
        super.onResume(); visible = true; discoverAfter = 0
        if (networkChanged) {
            onLocalNetworkChanged(false)
        } else if (mac != null && !connected) {
            offlineNotice("Connecting to your Mac…")
        }
        if (connected) refreshFirstApps?.invoke()
        refreshState()
    }
    override fun onPause() {
        visible = false
        generation++
        dictation.abandon()
        controls(false)
        discovery.stop()
        discardPending()
        ui.removeCallbacks(refresh)
        super.onPause()
    }
    override fun onDestroy() { localNetwork.stop(); icons.close(); commands.shutdownNow(); reader.shutdownNow(); config.shutdownNow(); super.onDestroy() }
}
