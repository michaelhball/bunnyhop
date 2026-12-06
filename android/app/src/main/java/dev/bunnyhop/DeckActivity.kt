package dev.bunnyhop

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.SharedPreferences
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.net.ConnectivityManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.KeyEvent
import android.view.ViewConfiguration
import android.view.accessibility.AccessibilityNodeInfo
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
import org.json.JSONArray
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.concurrent.Executors
import kotlin.math.abs
import kotlin.math.roundToInt

private val codexChatRoute = Regex("/chat/codex/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})")
private val claudeCodeRoute = Regex("/chat/claude-code/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})")
private val itermTabRoute = Regex("/tab/([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})")
// OpenCode session IDs are case-sensitive.
private val openCodeRoute = Regex("/chat/opencode/(ses_[0-9A-Za-z]{26})")
private const val openCodeApp = "ai.opencode.desktop"
private const val claudeApp = "com.anthropic.claudefordesktop"
private const val claudeCodeChoice = "Choose a Claude Code session…"

class DeckActivity : Activity() {
    private val paper = Color.rgb(25, 22, 30)
    private val card = Color.rgb(54, 46, 60)
    private val wine by lazy { getColor(R.color.hop_wine) }
    private val cream by lazy { getColor(R.color.hop_cream) }
    private val muted = Color.rgb(207, 193, 208)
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
    private var previous = ""
    private var actionNotice = ""
    private var tmuxNotice = ""
    /** A button whose target is being picked again: its page, place, route, and name. */
    private data class Replacement(val page: Int, val index: Int, val route: String, val label: String)
    private var replacing: Replacement? = null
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
    private var pinState: Map<String, JSONObject> = emptyMap()
    private val windowTiles = mutableMapOf<String, WindowTile>()
    private val pinnedWindows = mutableMapOf<String, TmuxTile>()
    private val pinnedChats = mutableMapOf<String, ActivityTile>()
    private val pinnedSessions = mutableMapOf<String, ActivityTile>()
    private val pinnedTabs = mutableMapOf<String, ActivityTile>()
    private val pinnedOpenCode = mutableMapOf<String, ActivityTile>()
    private var chatStates: JSONObject? = null
    private var sessionStates: JSONObject? = null
    private var tabStates: JSONObject? = null
    private var openCodeStates: JSONObject? = null
    private lateinit var dictate: Button
    private var columns = 1
    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()
    private fun column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun label(value: String, size: Int, color: Int = Color.WHITE) = TextView(this).apply {
        text = value; textSize = size.toFloat(); setTextColor(color)
    }
    private fun background(color: Int, radius: Int = 12) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat()
    }
    private fun button(value: String, color: Int = card, click: () -> Unit) = Button(this).apply {
        text = value; isAllCaps = false; setTextColor(if (color == wine) cream else Color.WHITE)
        minWidth = 0; minimumWidth = 0
        setPadding(dp(13), dp(6), dp(13), dp(6))
        background = RippleDrawable(ColorStateList.valueOf(0x33ffffff), background(color), null)
        setOnClickListener { click() }
    }
    private fun params(w: Int = -1, h: Int = -2) = LinearLayout.LayoutParams(w, h)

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
        dictate = button("Dictate", wine, ::dictateClick)
        configureDictate()
        root.addView(dictate, params(-1, dp(60)))
        showPage(deckPrefs.getInt("currentPage", 0))
        controls(false)
        localNetwork.start()
        if (state == null && intent.action == Intent.ACTION_VIEW) confirmPair(intent.dataString.orEmpty())
    }

    private fun newPage() {
        menu("Add a page", listOf("Blank page", "Live tmux windows")) { choice ->
            val live = choice == 1
            input("Name this page", if (live) "tmux" else "") {
                deck.add(it, live); showPage(deck.count - 1)
                if (live && connected) choosePageSource(page, acceptSole = true)
            }
        }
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
            reorderable(tab, { DragItem.Tab(i) }) { editPage(i) }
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
        for (view in listOf(setup, navScroll, surface, dictate)) view.visibility = if (intro) View.GONE else View.VISIBLE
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
                val row = Tile().apply {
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
                menu("Open Mac apps", offered.map { it.name }) { i ->
                    if (guideScreen == Guide.MAKE && offered === apps) {
                        deck.firstAppID = offered[i].id; showChoices()
                    }
                }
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
        revision++; previous = ""; tmuxNotice = ""; actionNotice = ""; macNotice = ""; needsClient = false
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

    private open inner class Tile : LinearLayout(this@DeckActivity) {
        init {
            background = RippleDrawable(ColorStateList.valueOf(0x33ffffff), background(card), null)
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(76)
            setPadding(dp(12), dp(9), dp(12), dp(9))
            isFocusable = true
        }
        override fun getAccessibilityClassName(): CharSequence = Button::class.java.name
    }

    private fun tileTitle() = label("", 18).apply {
        setTypeface(typeface, Typeface.BOLD); maxLines = 2; ellipsize = TextUtils.TruncateAt.END
    }

    private enum class AgentStatus(val label: String, val color: Int) {
        BUSY("Working", 0xff91caff.toInt()),
        WAITING("Needs input", 0xffffcc7c.toInt()),
        IDLE("Ready", 0xffa3d8b2.toInt());

        companion object {
            fun parse(value: String) = when (value) {
                "busy" -> BUSY
                "waiting" -> WAITING
                "idle" -> IDLE
                else -> null
            }
        }
    }

    private open inner class ActivityTile(private var provider: String) : Tile() {
        private var description = ""
        val activityLabel = label("", 13).apply {
            compoundDrawablePadding = dp(6)
            visibility = View.GONE
        }
        var activity: AgentStatus? = null
            private set
        fun describeAs(base: String) {
            description = base
            describe()
        }
        fun showActivity(next: AgentStatus?, agent: String = provider) {
            if (activity == next && provider == agent) return
            activity = next
            provider = agent
            activityLabel.visibility = if (next == null) View.GONE else View.VISIBLE
            if (next != null) {
                val dot = background(next.color, 4).apply { setBounds(0, 0, dp(8), dp(8)) }
                activityLabel.setCompoundDrawablesRelative(dot, null, null, null)
                activityLabel.text = next.label
                activityLabel.setTextColor(next.color)
            }
            describe()
        }
        private fun describe() {
            contentDescription = description + (activity?.let { ", $provider " + it.label } ?: "")
        }
    }

    private open inner class TmuxTile : ActivityTile("Claude") {
        private val title = tileTitle()
        private val detail = label("", 12, muted).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END }
        init {
            orientation = LinearLayout.VERTICAL
            addView(title); addView(detail)
            addView(activityLabel, params().apply { topMargin = dp(3) })
        }
        fun bind(name: String, subtitle: String) {
            if (title.text != name) title.text = name
            if (detail.text != subtitle) detail.text = subtitle
            describeAs("$name, $subtitle")
        }
    }

    private inner class WindowTile(val target: String) : TmuxTile() {
        var pinRoute = ""
            private set
        private var name = ""
        fun route() = pinRoute.ifEmpty { "/window/$target" }
        init {
            setOnClickListener { action(route()) }
            reorderable(this, { DragItem.Hop(page, route()) }) { renameWindow(route(), name) }
        }
        fun update(window: JSONObject) {
            pinRoute = window.string("pinRoute")
            name = window.string("name")
            bind(name, window.string("detail"))
            showActivity(agentStatus(window), agentName(window))
        }
    }

    private fun routeApp(route: String): String = when {
        route.startsWith("/apps/") -> route.removePrefix("/apps/").substringBefore('/')
        route.startsWith("/slack/") -> "com.tinyspeck.slackmacgap"
        route.startsWith("/chat/codex/") -> "com.openai.codex"
        route.startsWith("/chat/claude/") || route.startsWith("/chat/claude-code/") -> claudeApp
        route.startsWith("/chat/opencode/") -> openCodeApp
        route.startsWith("/tab/") || route.startsWith("/tmux/") -> "com.googlecode.iterm2"
        else -> ""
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
                route.startsWith("/tmux/") -> TmuxTile()
                chatID != null -> ActivityTile("Codex")
                sessionID != null -> ActivityTile("Claude")
                tabID != null -> ActivityTile("Claude")
                openCodeID != null -> ActivityTile("OpenCode")
                else -> Tile()
            }.apply {
                contentDescription = "$name, $kind"
                setOnClickListener {
                    if (entry.optBoolean("firstHop")) tryFirstHop(entry)
                    else action(route, targetSource = pinSource(entry))
                }
                reorderable(this, { DragItem.Hop(page, route) }) { editPin(index) }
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
        for ((id, tile) in pinnedChats) {
            tile.showActivity(AgentStatus.parse(chatStates?.string(id).orEmpty()))
        }
        for ((id, tile) in pinnedSessions) {
            tile.showActivity(AgentStatus.parse(sessionStates?.string(id).orEmpty()))
        }
        for ((id, tile) in pinnedOpenCode) {
            tile.showActivity(AgentStatus.parse(openCodeStates?.string(id).orEmpty()))
        }
        for ((id, tile) in pinnedTabs) {
            val tab = tabStates?.optJSONObject(id)
            tile.showActivity(AgentStatus.parse(tab?.string("status").orEmpty()), agentName(tab))
        }
        for ((route, tile) in pinnedWindows) {
            tile.showActivity(agentStatus(pinState[route]), agentName(pinState[route]))
        }
    }

    // A Mac that predates the agent field reports only Claude Code's status, as claudeStatus.
    private fun agentStatus(window: JSONObject?) =
        AgentStatus.parse(window?.string("agentStatus").orEmpty().ifEmpty { window?.string("claudeStatus").orEmpty() })
    // A program other than an agent is named by its command, such as python3.
    private fun agentName(window: JSONObject?) = when (window?.string("agent")) {
        "codex" -> "Codex"
        "opencode" -> "OpenCode"
        "program" -> window?.string("program").orEmpty().ifEmpty { "Program" }
        else -> "Claude"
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
        if (deck.live(page)) windowTiles.values.forEach { tiles.putIfAbsent(it.route(), it) }
        visibleTiles = tiles
        updateFocus()
        visibleRoutes = deck.orderedButtons(page, tiles.keys)
        layoutTiles(grid, visibleRoutes.mapNotNull(tiles::get) + addButton)
    }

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
    private sealed interface DragItem {
        data class Tab(val index: Int) : DragItem
        data class Hop(val owner: Int, val route: String) : DragItem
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

    private class DragSource(val item: () -> DragItem)
    private fun dropTarget(item: DragItem, x: Float, y: Float): Pair<View, DragItem>? {
        val container = if (item is DragItem.Tab) nav else grid
        val point = IntArray(2)
        fun hit(view: View): Pair<View, DragItem>? {
            val source = view.getTag(R.id.drag_source) as? DragSource
            if (source != null && view.isShown) {
                view.getLocationOnScreen(point)
                if (x >= point[0] && x < point[0] + view.width && y >= point[1] && y < point[1] + view.height)
                    return view to source.item()
            } else if (view is android.view.ViewGroup) {
                for (i in 0 until view.childCount) hit(view.getChildAt(i))?.let { return it }
            }
            return null
        }
        return hit(container)
    }

    @Suppress("ClickableViewAccessibility")
    private fun reorderable(view: View, item: () -> DragItem, edit: () -> Unit) {
        view.setTag(R.id.drag_source, DragSource(item))
        view.setOnLongClickListener { edit(); true }
        val slop = ViewConfiguration.get(this).scaledTouchSlop
        val timeout = ViewConfiguration.getLongPressTimeout().toLong()
        var held = false
        var moved = false
        var x = 0f
        var y = 0f
        var hovered: View? = null
        var ghost: android.graphics.drawable.BitmapDrawable? = null
        fun root() = view.rootView
        fun arm() {
            if (held || !view.isAttachedToWindow) return
            held = true
            view.performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS)
            view.parent?.requestDisallowInterceptTouchEvent(true)
        }
        val hold = Runnable { arm() }
        fun highlight(target: View?) {
            if (target === hovered) return
            hovered?.scaleX = 1f; hovered?.scaleY = 1f
            hovered = target
            target?.scaleX = .94f; target?.scaleY = .94f
        }
        fun preview(event: MotionEvent) {
            if (ghost == null && view.width > 0 && view.height > 0) {
                val bitmap = android.graphics.Bitmap.createBitmap(view.width, view.height, android.graphics.Bitmap.Config.ARGB_8888)
                view.draw(android.graphics.Canvas(bitmap))
                ghost = android.graphics.drawable.BitmapDrawable(resources, bitmap).also { it.alpha = 215; root().overlay.add(it) }
            }
            val position = IntArray(2)
            view.getLocationOnScreen(position)
            val rootPosition = IntArray(2)
            root().getLocationOnScreen(rootPosition)
            val left = (position[0] - rootPosition[0] + event.rawX - x).roundToInt()
            val top = (position[1] - rootPosition[1] + event.rawY - y).roundToInt()
            ghost?.setBounds(left, top, left + view.width, top + view.height)
            highlight(dropTarget(item(), event.rawX, event.rawY)?.first?.takeUnless { it === view })
        }
        fun finish() {
            view.removeCallbacks(hold)
            ghost?.let { root().overlay.remove(it) }; ghost = null
            highlight(null); view.isPressed = false
            view.parent?.requestDisallowInterceptTouchEvent(false)
            held = false; moved = false
        }
        view.setOnTouchListener { _, event ->
            val outsideSlop = abs(event.rawX - x) > slop || abs(event.rawY - y) > slop
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    x = event.rawX; y = event.rawY; held = false; moved = false; view.isPressed = true
                    view.postDelayed(hold, timeout)
                }
                MotionEvent.ACTION_MOVE -> if (outsideSlop || moved) {
                    if (!held && !moved && event.eventTime - event.downTime >= timeout) arm()
                    moved = true; view.isPressed = false
                    if (held) preview(event) else view.removeCallbacks(hold)
                }
                MotionEvent.ACTION_UP -> {
                    val longPress = held || (!moved && event.eventTime - event.downTime >= timeout)
                    val from = item()
                    val dragging = longPress && (moved || outsideSlop)
                    val tap = !longPress && !moved && !outsideSlop
                    val to = if (dragging) dropTarget(from, event.rawX, event.rawY)?.second else null
                    finish()
                    when {
                        to != null -> move(from, to)
                        longPress && !dragging -> view.performLongClick()
                        tap -> view.performClick()
                    }
                }
                MotionEvent.ACTION_CANCEL -> finish()
            }
            true
        }

        view.accessibilityDelegate = object : View.AccessibilityDelegate() {
            override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                super.onInitializeAccessibilityNodeInfo(host, info)
                if (neighbour(item(), -1) != null) info.addAction(AccessibilityNodeInfo.AccessibilityAction(R.id.move_earlier, "Move earlier"))
                if (neighbour(item(), 1) != null) info.addAction(AccessibilityNodeInfo.AccessibilityAction(R.id.move_later, "Move later"))
            }
            override fun performAccessibilityAction(host: View, action: Int, args: Bundle?): Boolean {
                val offset = when (action) {
                    R.id.move_earlier -> -1
                    R.id.move_later -> 1
                    else -> return super.performAccessibilityAction(host, action, args)
                }
                val from = item()
                val to = neighbour(from, offset) ?: return false
                move(from, to)
                return true
            }
        }
    }

    private fun editPage(target: Int) {
        val toggle = if (deck.live(target)) "Hide live tmux windows" else "Show live tmux windows"
        val choices = mutableListOf("Rename page")
        if (deck.live(target)) choices.add("Choose tmux session")
        choices.addAll(listOf(toggle, "Delete page"))
        menu(deck.title(target), choices) { index ->
            when (choices[index]) {
                "Rename page" -> input("Rename page", deck.title(target)) { deck.rename(target, it); showPage(page) }
                "Choose tmux session" -> choosePageSource(target)
                toggle -> {
                    val live = !deck.live(target)
                    deck.setLive(target, live)
                    if (page == target) showPage(page, reload = true)
                    if (live && connected && deck.source(target) == TmuxSource()) choosePageSource(target, acceptSole = true)
                }
                else -> AlertDialog.Builder(this).setTitle("Delete " + deck.title(target) + "?")
                    .setMessage("This removes the page and its buttons.").setNegativeButton("Cancel", null)
                    .setPositiveButton("Delete") { _, _ ->
                        deck.delete(target); showPage(if (page >= target) page - 1 else page, reload = page == target)
                    }.show()
            }
        }
    }

    private fun menu(title: String, choices: List<String>, choose: (Int) -> Unit) {
        AlertDialog.Builder(this).setTitle(title).setItems(choices.toTypedArray()) { _, i -> choose(i) }
            .setNegativeButton("Cancel", null).show()
    }
    private fun message(title: String, value: String) {
        AlertDialog.Builder(this).setTitle(title).setMessage(value).setPositiveButton("OK", null).show()
    }
    private fun input(title: String, value: String = "", hint: String = "Name", accept: (String) -> Unit) {
        editor(title, value, hint) { text, finish -> finish(null); accept(text) }
    }

    private fun editor(title: String, initial: String, hint: String, saveValue: (String, (String?) -> Unit) -> Unit) {
        val dialog = Dialog(this).apply { requestWindowFeature(Window.FEATURE_NO_TITLE); setTitle(title) }
        val panel = column().apply { background = background(Color.rgb(38, 32, 43), 22) }
        val heading = LinearLayout(this).apply { gravity = Gravity.CENTER_VERTICAL }
        val titleView = label(title, 23).apply { setTypeface(typeface, Typeface.BOLD) }
        heading.addView(titleView, LinearLayout.LayoutParams(0, -2, 1f))
        panel.addView(heading)
        val field = EditText(this).apply {
            setSingleLine()
            imeOptions = EditorInfo.IME_ACTION_DONE or EditorInfo.IME_FLAG_NO_EXTRACT_UI or
                EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            this.hint = hint
            textSize = 19f; setTextColor(Color.WHITE); setHintTextColor(muted)
            setPadding(dp(14), dp(12), dp(14), dp(12)); minimumHeight = dp(54)
            fun outline(focused: Boolean) = background(paper).apply {
                setStroke(dp(if (focused) 2 else 1), if (focused) cream else muted)
            }
            background = outline(false)
            setOnFocusChangeListener { _, focused -> background = outline(focused) }
            setText(initial)
        }
        panel.addView(field, params())
        val feedback = label("", 14, Color.rgb(255, 178, 169)).apply {
            visibility = View.GONE; accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        panel.addView(feedback, params().apply { topMargin = dp(8) })
        field.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { feedback.visibility = View.GONE }
            override fun afterTextChanged(s: Editable?) {}
        })
        val actions = LinearLayout(this).apply { gravity = Gravity.END }
        val cancel = button("Cancel") { dialog.dismiss() }
        val save = button("Save", wine) {}
        for (control in listOf(cancel, save)) {
            control.minHeight = dp(48)
            actions.addView(control, params(-2, -2).apply { marginStart = dp(8) })
        }
        dialog.setContentView(ScrollView(this).apply { addView(panel); isVerticalScrollBarEnabled = false })
        val window = requireNotNull(dialog.window)
        window.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE or
            WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        fun error(message: String) {
            feedback.text = message; feedback.visibility = View.VISIBLE
            field.requestFocus()
        }
        fun busy(saving: Boolean) {
            save.isEnabled = !saving; cancel.isEnabled = !saving
            dialog.setCancelable(!saving)
            save.text = if (saving) "Saving…" else "Save"
        }
        fun submit() {
            if (!dialog.isShowing || !save.isEnabled) return
            val text = field.text.toString().trim()
            if (text.isEmpty()) { error("Enter a value to save."); return }
            busy(true)
            saveValue(text) { failure ->
                if (dialog.isShowing && !isDestroyed) {
                    if (failure == null && field.text.toString().trim() == text) dialog.dismiss()
                    else { busy(false); if (failure != null) error(failure) }
                }
            }
        }
        save.setOnClickListener { submit() }
        field.setOnEditorActionListener { _, action, event ->
            val enter = event?.keyCode == KeyEvent.KEYCODE_ENTER || event?.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER
            if (action == EditorInfo.IME_ACTION_DONE || enter) {
                if (event == null || (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0)) submit()
                true
            } else false
        }
        var compactLayout: Boolean? = null
        fun fit(width: Int) {
            // The deck surface already excludes system bars, cutouts and outer margins.
            val editorWidth = minOf(dp(440), width)
            if (editorWidth > 0 && window.attributes.width != editorWidth) {
                window.setLayout(editorWidth, WindowManager.LayoutParams.WRAP_CONTENT)
            }
            val compact = surface.rootView.height in 1 until dp(480) && width >= dp(300)
            if (compact == compactLayout) return
            compactLayout = compact
            (actions.parent as? LinearLayout)?.removeView(actions)
            val side = dp(if (compact) 14 else 22)
            panel.setPadding(side, dp(if (compact) 8 else 22), side, dp(if (compact) 10 else 18))
            titleView.textSize = if (compact) 20f else 23f
            field.layoutParams = params().apply { topMargin = dp(if (compact) 6 else 18) }
            if (compact) heading.addView(actions, params(-2, -2))
            else panel.addView(actions, params().apply { topMargin = dp(18) })
        }
        val resizeEditor = View.OnLayoutChangeListener { _, left, _, right, _, _, _, _, _ -> fit(right - left) }
        surface.addOnLayoutChangeListener(resizeEditor)
        dialog.setOnDismissListener { surface.removeOnLayoutChangeListener(resizeEditor) }
        field.requestFocus()
        dialog.show()
        fit(surface.width)
        field.selectAll()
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
        load("/tabs") { result ->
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
    private var dictationControl = false
    private var recording: String? = null
    private val holdToDictate get() = prefs.getBoolean("holdToDictate", false)
    private val sendDictation get() = prefs.getBoolean("sendDictation", false)
    private val keepRecording = object : Runnable {
        override fun run() {
            val token = recording ?: return
            action("/mic/$token/keep", finished = { problem ->
                if (token == recording) {
                    if (problem == null) ui.postDelayed(this, 3500)
                    else { clearRecording(); actionNotice = problem; notice(problem) }
                }
            })
        }
    }
    private fun updateDictate() {
        dictate.text = when {
            recording != null -> if (holdToDictate) "Release to finish" else "Finish dictation"
            holdToDictate -> "Hold to dictate"
            else -> "Dictate"
        }
        dictate.contentDescription = if (recording != null) "Finish Mac dictation" else
            if (holdToDictate) "Hold to dictate · record on the Mac" else "Dictate · toggle the Mac microphone"
    }
    private fun clearRecording() {
        ui.removeCallbacks(keepRecording)
        recording = null
        updateDictate()
    }
    private fun startDictation() {
        if (!connected || recording != null) return
        if (!dictationControl) {
            actionNotice = "Update bunnyhop on your Mac to use dictation settings."
            notice(actionNotice); return
        }
        val token = java.util.UUID.randomUUID().toString()
        recording = token; updateDictate()
        val verb = if (sendDictation) "start-send" else "start"
        action("/mic/$token/$verb", finished = { failure ->
            if (recording == token) {
                if (failure == null) ui.postDelayed(keepRecording, 3500)
                else clearRecording()
            }
            if (failure != null && visible) { actionNotice = failure; notice(failure) }
        })
    }
    private fun finishDictation(submit: Boolean) {
        val token = recording ?: return
        clearRecording()
        action("/mic/$token/" + if (submit) "finish" else "stop")
    }
    private fun abandonDictation() {
        val token = recording ?: return
        clearRecording()
        val connection = mac ?: return
        commands.execute { runCatching { connection.request("/mic/$token/stop", true) } }
    }
    private fun dictateClick() {
        if (recording != null) finishDictation(true)
        else if (!dictationControl && !holdToDictate && !sendDictation) action("/mic")
        else startDictation()
    }
    @Suppress("ClickableViewAccessibility")
    private fun configureDictate() {
        updateDictate()
        dictate.setOnTouchListener { view, event ->
            if (!holdToDictate) return@setOnTouchListener false
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> { view.isPressed = true; startDictation() }
                MotionEvent.ACTION_UP -> {
                    view.isPressed = false
                    finishDictation(event.x >= 0 && event.y >= 0 && event.x < view.width && event.y < view.height)
                }
                MotionEvent.ACTION_CANCEL -> { view.isPressed = false; finishDictation(false) }
            }
            true
        }
    }
    private fun openSettings() {
        val body = column().apply { setPadding(dp(22), dp(12), dp(22), dp(8)) }
        body.addView(label("Dictation", 16, muted))
        val modes = RadioGroup(this)
        for ((title, hold) in listOf("Tap to start and finish" to false, "Hold to dictate" to true)) {
            val choice = RadioButton(this).apply {
                id = View.generateViewId(); text = title
                setOnClickListener {
                    if (hold != holdToDictate) abandonDictation()
                    prefs.edit().putBoolean("holdToDictate", hold).apply(); updateDictate()
                }
            }
            modes.addView(choice)
            if (hold == holdToDictate) modes.check(choice.id)
        }
        body.addView(modes)
        body.addView(Switch(this).apply {
            text = "Press Return after dictation"; minHeight = dp(48); isChecked = sendDictation
            setOnCheckedChangeListener { _, checked -> prefs.edit().putBoolean("sendDictation", checked).apply() }
        })
        body.addView(label("Uses Superwhisper’s Send shortcut on your Mac.", 14, muted))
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
                editor("Mac address", connection.host, "Address from bunnyhop Settings on Mac") { address, finish ->
                    checkAddresses(connection, listOf(address), finish)
                }
            }.show()
    }


    private fun addMenu() {
        if (mac == null) { pairingMenu(); return }
        replacing = null
        chooseKind(page, "Add to " + deck.title(page))
    }
    private fun chooseKind(target: Int, title: String) {
        val choices = listOf("Mac app or window", "iTerm tab", "tmux window")
        menu(title, choices) { choice ->
            when (choice) {
                0 -> chooseApp(target)
                1 -> chooseItermTab(target)
                2 -> chooseSource(deck.source(target), acceptSole = true) { selected ->
                    chooseTmuxWindow(target, selected)
                }
            }
        }
    }
    private fun chooseItermTab(target: Int) = load("/tabs") { data ->
        val tabs = data.getJSONArray("tabs").objects()
        menu("Choose iTerm tab", tabs.map(::tabLabel)) { i ->
            add(target, tabs[i].string("name"), "iTerm tab", "/tab/" + tabs[i].string("id"))
        }
    }

    /** Choose a new target for a button, from the same list it was pinned from. The button keeps its place. */
    private fun pickAgain(index: Int) {
        if (mac == null) { pairingMenu(); return }
        val target = page
        val entry = deck.pins(target).optJSONObject(index) ?: return
        val route = entry.string("route")
        val kind = entry.string("kind")
        replacing = Replacement(target, index, route, entry.string("label"))
        val parts = route.split("/")
        val appItem = parts.size == 4 && parts[1] == "apps"
        when {
            route.startsWith("/tab/") -> chooseItermTab(target)
            route.startsWith("/tmux/") -> chooseSource(pinSource(entry), acceptSole = true) { selected ->
                chooseTmuxWindow(target, selected)
            }
            appItem && parts[3].startsWith("tab_") -> chooseBrowserTab(target, parts[2], kind.removeSuffix(" tab"))
            appItem -> chooseWindow(target, parts[2], kind.removeSuffix(" window"))
            else -> chooseKind(target, "Pick again for " + entry.string("label"))
        }
    }
    /** Offer to pick a button's target again after the Mac reports that its tab, window, or session is gone. */
    private fun offerPickAgain(route: String, problem: String) {
        val index = deck.pins(page).objects().indexOfFirst { it.string("route") == route }
        if (index < 0) { actionNotice = problem; notice(problem); return }
        AlertDialog.Builder(this).setTitle(deck.pins(page).getJSONObject(index).string("label")).setMessage(problem)
            .setPositiveButton("Pick again") { _, _ -> pickAgain(index) }
            .setNegativeButton("Cancel", null).show()
    }
    /** Ask for a new button's name. A button picked again keeps its own name. */
    private fun nameButton(title: String, suggested: String, done: (String) -> Unit) {
        val replacement = replacing
        if (replacement != null) done(replacement.label) else input(title, suggested, accept = done)
    }

    private fun chooseTmuxWindow(target: Int, selected: TmuxSource) {
        load("/state", selected) { data ->
            val windows = data.getJSONArray("windows").objects()
            if (windows.isEmpty()) {
                message("tmux windows", data.string("notice").ifEmpty { "No tmux windows are available." })
                return@load
            }
            val labels = windows.map { it.string("name") + " · " + it.string("detail") }
            menu("Choose tmux window", labels) { index ->
                val window = windows[index]
                val route = window.string("pinRoute")
                if (route.isEmpty()) message("Update bunnyhop on your Mac", "Update the Mac companion to pin individual tmux windows.")
                else add(target, window.string("name"), "tmux window", route, selected.tabId)
            }
        }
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
    private fun chooseApp(target: Int) {
        val connection = mac ?: return
        var apps = emptyList<OpenMacApp>()
        val labels = ArrayAdapter<String>(this, android.R.layout.simple_list_item_1)
        val picker = AlertDialog.Builder(this).setTitle("Open Mac apps")
            .setAdapter(labels) { _, i -> if (mac === connection) appMenu(target, apps[i]) }
            .setNeutralButton("Refresh", null).setNegativeButton("Cancel", null).show()
        val refreshButton = picker.getButton(AlertDialog.BUTTON_NEUTRAL)
        fun reload() {
            refreshButton.isEnabled = false
            picker.setTitle("Loading open apps…")
            fetchOpenApps(connection, picker::dismiss) { result ->
                if (!picker.isShowing) return@fetchOpenApps
                refreshButton.isEnabled = true
                result.onSuccess { latest ->
                    apps = latest
                    labels.clear(); labels.addAll(apps.map { it.name })
                    picker.setTitle(if (apps.isEmpty()) "No open Mac apps" else "Open Mac apps")
                }.onFailure { picker.setTitle("Couldn’t load open apps"); message("Mac apps", errorText(it)) }
            }
        }
        refreshButton.setOnClickListener { reload() }
        reload()
    }

    private fun appMenu(target: Int, app: OpenMacApp) {
        val id = app.id
        val name = app.name
        val route = "/apps/$id"
        val choices = mutableListOf("Pin whole app", "Choose a window…")
        if (app.browserTabs) choices.add("Choose a tab…")
        val slackViews = buildList {
            add("To-dos" to "todos")
            if (app.slackActivity) {
                add("unread activity" to "unread-activity")
                add("unread threads" to "unread-threads")
            }
        }
        if (id == "com.tinyspeck.slackmacgap") {
            choices.addAll(slackViews.map { "Pin " + it.first })
            choices.addAll(listOf("Pin current channel…", "Use a copied channel link…"))
        }
        if (id == "com.openai.codex") choices.add("Choose a Codex chat…")
        if (id == claudeApp) choices.addAll(listOf(claudeCodeChoice, "Choose a chat…"))
        if (id == openCodeApp) choices.add("Choose an OpenCode session…")
        menu(name, choices) { i -> when (i) {
            0 -> add(target, name, "Mac app", route)
            1 -> chooseWindow(target, id, name)
            else -> when {
                app.browserTabs && i == 2 -> chooseBrowserTab(target, id, name)
                id == "com.openai.codex" -> codexChats(target)
                choices[i] == claudeCodeChoice -> claudeCodeSessions(target)
                id == openCodeApp -> openCodeSessions(target)
                id == "com.tinyspeck.slackmacgap" -> {
                    val view = slackViews.getOrNull(i - 2)
                    if (view != null) add(target, view.first.replaceFirstChar(Char::uppercase), "Slack", "/slack/" + view.second)
                    else load(if (i == choices.lastIndex) "/slack/clipboard" else "/slack/current") { data ->
                        nameButton("Name this button", data.string("name")) { label -> add(target, label, "Slack channel", data.string("route")) }
                    }
                }
                else -> copiedChat(target, "claude", name)
            }
        } }
    }

    private fun chooseWindow(target: Int, id: String, name: String) {
        val route = "/apps/$id"
        load(route) { result ->
            val wins = result.getJSONArray("items").objects()
            if (wins.isEmpty()) message(name, "No open windows available.")
            // A browser window's detail gives its tab count and the name it was given, to tell windows apart.
            else menu("Windows in $name", wins.mapIndexed { n, w ->
                "${n + 1}. ${w.string("name")}" + w.string("detail").let { if (it.isEmpty()) "" else "\n$it" }
            }) { n ->
                val w = wins[n]
                nameButton("Name this window", w.string("name")) { add(target, it, "$name window", "$route/" + w.string("id")) }
            }
        }
    }
    private fun chooseBrowserTab(target: Int, id: String, name: String) {
        val route = "/apps/$id"
        load("$route/tabs") { result ->
            val tabs = result.getJSONArray("items").objects()
            // Newer Mac companions name each tab's window, so the tabs sit under one heading per window.
            val grouped = tabs.any { it.has("windowID") }
            searchableTargets("Tabs in $name", "Tab or window", "No matching tabs", tabs,
                if (grouped) "window" else "location", groupKey = "windowID") { tab ->
                nameButton("Name this button", tab.string("name")) { label ->
                    add(target, label, "$name tab", "$route/" + tab.string("id"))
                }
            }
        }
    }

    private fun codexChats(target: Int) = load("/chats/codex") { result ->
        searchableTargets("Codex chats", "Chat or project", "No matching chats",
            result.getJSONArray("items").objects(), "project") { chat ->
            add(target, chat.string("name"), "Codex chat", "/chat/codex/" + chat.string("id"))
        }
    }

    private fun claudeCodeSessions(target: Int) = load("/chats/claude-code") { result ->
        searchableTargets("Claude Code sessions", "Session or folder", "No matching sessions",
            result.getJSONArray("items").objects(), "project") { session ->
            add(target, session.string("name"), "Claude Code session", "/chat/claude-code/" + session.string("id"))
        }
    }

    private fun openCodeSessions(target: Int) = load("/chats/opencode") { result ->
        searchableTargets("OpenCode sessions", "Session or folder", "No matching sessions",
            result.getJSONArray("items").objects(), "project") { session ->
            add(target, session.string("name"), "OpenCode session", "/chat/opencode/" + session.string("id"))
        }
    }

    /** A searchable list. Rows that share a groupKey value sit under a heading that shows their detailKey value. */
    private fun searchableTargets(title: String, hint: String, emptyText: String, entries: List<JSONObject>,
                                  detailKey: String, groupKey: String = "pinnedProjectID", pick: (JSONObject) -> Unit) {
        val body = column().apply { setPadding(dp(18), 0, dp(18), 0) }
        // Expanding the field by default, rather than opening it, keeps the keyboard hidden until the field is tapped.
        val search = SearchView(this).apply { setIconifiedByDefault(false); queryHint = hint }
        body.addView(search)
        val list = ListView(this)
        body.addView(list)
        val empty = label(emptyText, 16, muted)
        body.addView(empty); list.emptyView = empty
        var shown = entries
        val adapter = object : BaseAdapter() {
            override fun getCount() = shown.size
            override fun getItem(position: Int) = shown[position]
            override fun getItemId(position: Int) = position.toLong()
            override fun getView(position: Int, recycled: View?, parent: android.view.ViewGroup): View {
                val entry = getItem(position)
                val group = entry.string(groupKey)
                val detailText = entry.string(detailKey)
                return column().apply {
                    setPadding(dp(6), dp(8), dp(6), dp(8))
                    if (group.isNotEmpty() && shown.getOrNull(position - 1)?.string(groupKey) != group)
                        addView(label(detailText, 14, muted).apply { setTypeface(typeface, Typeface.BOLD) })
                    addView(label(entry.string("name"), 17).apply { if (group.isNotEmpty()) setPadding(dp(18), 0, 0, 0) })
                    if (group.isEmpty()) {
                        val detail = listOf(if (entry.optBoolean("pinned")) "Pinned" else "", detailText)
                            .filter(String::isNotBlank).joinToString(" · ")
                        if (detail.isNotEmpty()) addView(label(detail, 13, muted))
                    }
                }
            }
        }
        list.adapter = adapter
        val picker = AlertDialog.Builder(this).setTitle(title).setView(body)
            .setNegativeButton("Cancel", null).create()
        list.setOnItemClickListener { _, _, index, _ ->
            picker.dismiss()
            pick(shown[index])
        }
        search.setOnQueryTextListener(object : SearchView.OnQueryTextListener {
            override fun onQueryTextSubmit(query: String?): Boolean { search.clearFocus(); return true }
            override fun onQueryTextChange(value: String?): Boolean {
                val query = value.orEmpty().trim()
                shown = entries.filter { it.string("name").contains(query, true) || it.string(detailKey).contains(query, true) }
                adapter.notifyDataSetChanged()
                return true
            }
        })
        picker.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN)
        picker.show()
    }


    private fun copiedChat(target: Int, app: String, name: String) {
        AlertDialog.Builder(this).setTitle("Pin a $name chat")
            .setMessage("Copy the conversation link on your Mac, then use it to create this button.")
            .setNegativeButton("Cancel", null).setPositiveButton("Use copied link") { _, _ ->
                load("/chats/clipboard") { data ->
                    if (data.string("app") != app) message("$name chat", "Copy a $name conversation link on your Mac.")
                    else input("Name this button", "$name chat") { add(target, it, "$name chat", "/chat/$app/" + data.string("id")) }
                }
            }.show()
    }

    private fun tabLabel(tab: JSONObject) = tab.string("name") + " · " + tab.string("location")
    private fun tmuxClientLabel(tab: JSONObject): String {
        val sessionName = tab.opt("sessionName") as? String
        val location = (tab.opt("location") as? String).orEmpty()
        if (sessionName.isNullOrBlank()) return location.ifBlank { "iTerm tab" }
        return if (location.isBlank()) sessionName else "$sessionName · $location"
    }

    private fun add(target: Int, name: String, kind: String, route: String, tmuxSource: String = "") {
        val replacement = replacing?.takeIf {
            it.page == target && deck.pins(target).optJSONObject(it.index)?.string("route") == it.route
        }
        replacing = null
        if (replacement != null) {
            if (!deck.replacePin(target, replacement.index, name, kind, route, tmuxSource)) {
                message(replacement.label, "Another button on this page already opens that.")
            }
            showPage(target); return
        }
        deck.addPin(target, pin(name, kind, route, tmuxSource)); showPage(target)
    }
    private fun sessionKey(route: String): String = if (route.startsWith("/tmux/"))
        route.removePrefix("/tmux/").substringBefore(':') else ""

    private fun pinSource(entry: JSONObject) = TmuxSource(entry.string("tmuxSource"), sessionKey(entry.string("route")))

    private fun renameWindow(route: String, name: String, targetSource: TmuxSource = source) {
        val connection = mac
        val originalPage = page
        editor("Rename tmux window", name, "Window name") { value, finish ->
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
        menu(entry.string("label"), listOf(if (tmux) "Rename tmux window" else "Rename", "Pick again…", "Remove button")) { i ->
            if (i == 0 && tmux) renameWindow(route, entry.string("label"), pinSource(entry))
            else if (i == 0) input("Button name", entry.string("label")) {
                entry.put("label", it); deck.save(); renderPins()
            } else if (i == 1) pickAgain(index)
            else { deck.removePin(page, index); renderPins(); updateGuide() }
        }
    }
    private fun load(path: String, tmuxSource: TmuxSource = TmuxSource(), ready: (JSONObject) -> Unit) {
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
        menu("Pair Mac", listOf("Scan Mac QR code", "Paste pairing link", "Privacy policy")) { i ->
            when (i) {
                0 -> scanMac()
                1 -> pastePairingLink()
                2 -> openPrivacyPolicy()
            }
        }
    }
    private fun pastePairingLink() = input("Paste Mac pairing link", hint = "bunnyhop://pair?…") { confirmPair(it) }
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
    private fun useConnection(connection: MacConnection?, state: JSONObject? = null) {
        discovery.stop(); discoverAfter = 0
        if (connection?.fingerprint != mac?.fingerprint) { missedHop = false; networkChanged = false }
        abandonDictation(); dictationControl = false
        generation++; discardPending()
        if (connection != null && layoutPreferences(connection.fingerprint) !== deckPrefs) {
            // Drop views, editors and callbacks tied to the old Mac together.
            mac = null
            recreate()
            return
        }
        mac = connection
        resetPageState(); pinState = emptyMap(); controls(false)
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
                    Triple(candidate, state, candidate.encryptedPairing())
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
                error = if (failure is MacError && failure.status == 401) "This Mac has disconnected your phone. Pair again." else errorText(failure)
                if (failure is MacError && failure.status == 401) {
                    ui.post {
                        if (mac === original && session == generation && visible) forgetRevokedMac()
                        finished?.invoke("This Mac has disconnected your phone. Pair again.")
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
        notice("Disconnected by Mac. Pair again to reconnect.")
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
        val scoped = if (route.startsWith("/tmux/")) targetSource.copy(sessionKey = sessionKey(route))
            else if (route.startsWith("/window/")) targetSource else TmuxSource()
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
                if (command.name != null) {
                    // Older companions acknowledge the edit with {}. Read their
                    // list once so both versions confirm the real tmux name.
                    val actual = if (reply.has("name")) reply.string("name") else {
                        val route = command.route.removeSuffix("/rename")
                        connection.request("/state", source = selected.tabId, tmuxSession = selected.sessionKey.ifEmpty { "auto" }).getJSONArray("windows").objects()
                            .firstOrNull { it.string("pinRoute") == route || "/window/" + it.string("target") == route }
                            ?.string("name")
                    }
                    if (actual != command.name) throw MacError("Couldn’t confirm the window name on your Mac. Try again.", 409)
                }
            }
            ui.post {
                sending = false
                val failure = result.exceptionOrNull()
                if (visible && generation == session) {
                    if (failure != null) discardPending()
                    if (failure == null && command.name != null && command.route.startsWith("/tmux/")) {
                        val renamed = JSONObject().put("pinRoute", command.route.removeSuffix("/rename")).put("name", command.name)
                        if (deck.updateWindowNames(listOf(renamed))) renderPins()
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
                connection.request("/state", source = selected.tabId,
                    tmuxSession = selected.sessionKey.ifEmpty { "auto" }, codexIDs = chats,
                    claudeCodeIDs = sessions, tabIDs = tabs, openCodeIDs = openCodeSessions,
                    focusApps = focusApps.toList())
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
                        val detail = when (it) {
                            is javax.net.ssl.SSLException -> "Couldn’t verify the Mac at its saved address. Looking for your paired Mac…"
                            is MacError -> errorText(it)
                            is java.io.IOException -> "Mac unavailable. Check that both devices are on the same Wi-Fi and your VPN allows local access."
                            else -> errorText(it)
                        }
                        offlineNotice(detail)
                        findMac(connection)
                    }
                }
                // Buttons on screen show the Mac's focus outline and activity, so they follow it closely.
                schedule(if (result.isSuccess && (deck.live(page) || visibleRoutes.isNotEmpty())) 350 else 1500)
            }
        }
    }
    private fun errorText(error: Throwable) = when (error) {
        is MacError -> error.message ?: "Mac request failed"
        is javax.net.ssl.SSLException -> "Mac identity could not be verified. Scan the Mac’s QR code again."
        is java.io.IOException -> "Mac unavailable · check the local network and VPN local access."
        else -> error.message ?: "Mac request failed"
    }
    private fun render(data: JSONObject) {
        networkChanged = false
        if (!connected) {
            discovery.stop(); discoverAfter = 0
            if (missedHop) { actionNotice = "Reconnected. Tap your button again."; missedHop = false }
        }
        dictationControl = data.optBoolean("dictationControl")
        macNotice = if (MacVersion.isCurrent(data.string("macVersion"))) ""
            else "Update bunnyhop on your Mac to version ${MacVersion.REQUIRED} or later."
        tmuxNotice = data.string("notice")
        needsClient = data.optBoolean("needsTmuxClient") || tmuxNotice.startsWith("Multiple tmux clients are attached.")
        val list = data.getJSONArray("windows")
        val pinWindows = data.optJSONArray("pinWindows")
        val reportedKey = data.string("sessionKey")
        val focus = data.optJSONArray("focusRoutes")
        focusRoutes = if (focus == null) emptyList() else (0 until focus.length()).map(focus::optString)
        updateFocus()
        chatStates = data.optJSONObject("codexActivity")
        sessionStates = data.optJSONObject("claudeCodeActivity")
        tabStates = data.optJSONObject("tabActivity")
        openCodeStates = data.optJSONObject("openCodeActivity")
        val snapshot = list.toString() + (pinWindows?.toString() ?: "") + reportedKey
        if (previous != snapshot) {
            previous = snapshot
            val reported = list.objects()
            val activeKey = reportedKey.ifEmpty {
                reported.firstOrNull { it.optBoolean("active") }?.let { sessionKey(it.string("pinRoute")) }.orEmpty()
            }
            if (deck.live(page) && source.sessionKey.isEmpty() && activeKey.isNotEmpty()) {
                deck.setSource(page, source.copy(sessionKey = activeKey))
            }
            val wanted = source.sessionKey
            val entries = if (wanted.isEmpty()) reported else reported.filter {
                !it.has("pinRoute") || sessionKey(it.string("pinRoute")) == wanted
            }
            val targets = entries.map { it.string("target") }
            val changed = windowTiles.keys.toList() != targets ||
                entries.any { windowTiles[it.string("target")]?.pinRoute != it.string("pinRoute") }
            val tiles = entries.map { window ->
                val target = window.string("target")
                (windowTiles[target] ?: WindowTile(target)).apply { update(window) }
            }
            if (changed) {
                windowTiles.clear(); tiles.associateByTo(windowTiles) { it.target }
                if (deck.live(page)) layoutPageTiles()
            }
            val metadata = pinWindows?.objects() ?: reported
            pinState = metadata.associateBy { it.string("pinRoute") }
            if (deck.updateWindowNames(metadata)) renderPins()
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
            abandonDictation()
            previous = ""
            pinState = emptyMap()
            chatStates = null
            sessionStates = null
            tabStates = null
            openCodeStates = null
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
        dictate.isEnabled = enabled; dictate.alpha = if (enabled) 1f else .45f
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
        abandonDictation()
        controls(false)
        discovery.stop()
        discardPending()
        ui.removeCallbacks(refresh)
        super.onPause()
    }
    override fun onDestroy() { localNetwork.stop(); icons.close(); commands.shutdownNow(); reader.shutdownNow(); config.shutdownNow(); super.onDestroy() }
}
