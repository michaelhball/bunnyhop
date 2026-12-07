package dev.bunnyhop

import android.app.Activity
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.RippleDrawable
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView

/**
 * The screens that lead a new user to a first hop: pair a Mac, make a first page and button from an app open on the
 * Mac, then tap that button. A person can set the guide aside and continue it later.
 */
internal class FirstHopGuide(private val activity: Activity, private val deck: DeckPages, private val host: Host) {
    interface Host {
        val mac: MacConnection?
        val connected: Boolean
        val page: Int
        /** The views the pairing and first-button screens hide: the header button, page tabs, page, and dictate button. */
        val deckViews: List<View>
        /** The app icon beside the name, which only the pairing and first-button screens show. */
        val brandIcon: View
        /** The page's content, above whose buttons the try-your-first-hop screen sits. */
        val pageContent: LinearLayout
        fun showPage(index: Int)
        fun scanMac()
        fun pastePairingLink()
        fun openPrivacyPolicy()
        fun fetchOpenApps(connection: MacConnection, ready: (Result<List<OpenMacApp>>) -> Unit)
        fun loadIcon(connection: MacConnection, app: String, show: (Bitmap) -> Unit)
    }

    private enum class Screen { PAIR, MAKE, TRY, LATER, NONE }
    private val body = activity.column().apply { isFocusableInTouchMode = true }
    /** The guide's scrolling view, which the activity places below the header. */
    val view = ScrollView(activity).apply { addView(body); visibility = View.GONE }
    private var screen = Screen.NONE
    private var refreshApps: (() -> Unit)? = null

    /** Read the open Mac apps again for the first-button screen. */
    fun reloadApps() { refreshApps?.invoke() }

    /** Show the screen that fits the deck's state, or none. reloadApps reads the open Mac apps again. */
    fun update(reloadApps: Boolean = false): Unit = with(activity) {
        val next = when {
            deck.firstHopPaused == null -> Screen.NONE
            deck.firstHopPaused == true -> Screen.LATER
            host.mac == null -> Screen.PAIR
            deck.count == 0 -> Screen.MAKE
            deck.firstHopPage == host.page -> Screen.TRY
            else -> Screen.LATER
        }
        if (next == screen) {
            if (reloadApps) refreshApps?.invoke()
            return@with
        }
        screen = next
        refreshApps = null
        body.removeAllViews()
        val intro = next == Screen.PAIR || next == Screen.MAKE
        for (view in host.deckViews) view.visibility = if (intro) View.GONE else View.VISIBLE
        host.brandIcon.visibility = if (intro) View.VISIBLE else View.GONE
        if (next == Screen.TRY) {
            view.removeView(body); host.pageContent.addView(body, 0, params())
        } else if (body.parent === host.pageContent) {
            host.pageContent.removeView(body); view.addView(body)
        }
        view.visibility = if (intro || next == Screen.LATER) View.VISIBLE else View.GONE
        view.layoutParams = (if (intro) LinearLayout.LayoutParams(-1, 0, 1f) else params()).apply { topMargin = dp(8) }
        view.scrollTo(0, 0)
        when (next) {
            Screen.PAIR -> {
                heading("Pair your Mac", "Use your phone as a shortcut to the apps and windows on your Mac.")
                body.addView(label("Open bunnyhop on your Mac. Click the bunny in the menu bar and choose Pair phone…", 16).apply {
                    background = background(card)
                    setPadding(dp(14), dp(12), dp(14), dp(12))
                }, row())
                body.addView(label("Keep both devices on the same local network.", 14, muted), row())
                body.addView(button("Scan Mac QR code", wine, host::scanMac), row())
                body.addView(button("Paste pairing link", click = host::pastePairingLink), row())
                body.addView(button("I need the Mac app") {
                    message("The Mac companion", "Open bunnyhop from Applications on your Mac. If you need a copy, ask the person who invited you to test for the Mac app.")
                }, row())
            }
            Screen.MAKE -> buildFirstButtonForm()
            Screen.TRY -> heading("Try your first hop", "Tap your new button to bring the app forward on your Mac.")
            Screen.LATER -> body.addView(button("Continue setup") {
                deck.pauseFirstHop(false)
                host.showPage(deck.firstHopPage.takeIf { it >= 0 } ?: host.page)
            })
            Screen.NONE -> return@with
        }
        if (next != Screen.LATER) body.addView(button("Set up later") {
            deck.pauseFirstHop(true); update()
        }.apply { setTextColor(cream); background = background(paper) }, row())
        if (intro) body.addView(button("Privacy policy", paper, host::openPrivacyPolicy), row())
    }

    private fun row() = params().apply { topMargin = activity.dp(8) }
    private fun heading(title: String, description: String): Unit = with(activity) {
        body.addView(label(title, 24).apply { setTypeface(typeface, Typeface.BOLD) }, row())
        body.addView(label(description, 16, muted), row())
    }

    private fun buildFirstButtonForm(): Unit = with(activity) {
        heading("Make your first button", "Choose an app that’s open on your Mac.")
        val choices = column()
        body.addView(choices, row())
        val feedback = label("", 14, muted).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        body.addView(feedback, row())
        val refreshButton = button("Refresh open apps") { refreshApps?.invoke() }
        body.addView(refreshButton)
        val name = EditText(this).apply {
            id = View.generateViewId()
            setSingleLine(); imeOptions = EditorInfo.IME_ACTION_DONE
            setTextColor(Color.WHITE); backgroundTintList = ColorStateList.valueOf(cream)
            setText(deck.firstPageName); setSelectAllOnFocus(true)
        }
        body.addView(label("Page name", 15).apply { labelFor = name.id }, row())
        body.addView(name)
        body.addView(label("Pages group your buttons. Swipe between them.", 14, muted))
        var apps = emptyList<OpenMacApp>()
        val create = button("Create page and button", wine) {
            val app = apps.find { it.id == deck.firstAppID } ?: return@button
            if (host.connected && deck.createFirstButton(name.text.toString(), app)) {
                getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(name.windowToken, 0)
                host.showPage(deck.count - 1)
            }
        }
        body.addView(create, row())
        fun validate() {
            create.isEnabled = host.connected && name.text.isNotBlank() && apps.any { it.id == deck.firstAppID }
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
                host.mac?.let { connection -> host.loadIcon(connection, app.id) { icon.setImageBitmap(it) } }
                row.addView(label(app.name, 16), LinearLayout.LayoutParams(0, -2, 1f))
                if (row.isSelected) row.addView(label("✓", 18, cream))
                choices.addView(row, params().apply { topMargin = dp(3) })
            }
            if (apps.size > short.size) choices.addView(button("More apps…") {
                val offered = apps
                menu("Open Mac apps", offered.map { app ->
                    app.name to { if (screen == Screen.MAKE && offered === apps) { deck.firstAppID = app.id; showChoices() } }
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
        refreshApps = {
            val version = ++request
            apps = emptyList(); showChoices()
            refreshButton.isEnabled = false
            feedback.visibility = View.VISIBLE
            feedback.text = if (host.connected) "Loading open apps…" else "Waiting for your Mac…"
            val connection = host.mac
            if (host.connected && connection != null) host.fetchOpenApps(connection) { result ->
                if (version == request && choices.parent === body) {
                    refreshButton.isEnabled = true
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
        refreshApps?.invoke()
    }
}
