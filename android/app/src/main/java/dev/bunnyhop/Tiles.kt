package dev.bunnyhop

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.drawable.RippleDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout

/** A deck button: a card that reads as a button to accessibility services. */
internal open class Tile(context: Context) : LinearLayout(context) {
    init {
        background = RippleDrawable(ColorStateList.valueOf(0x33ffffff), context.background(card), null)
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = context.dp(76)
        setPadding(context.dp(12), context.dp(9), context.dp(12), context.dp(9))
        isFocusable = true
    }
    override fun getAccessibilityClassName(): CharSequence = Button::class.java.name
}

/** A button that shows the status of the coding agent or program behind it. */
internal open class ActivityTile(context: Context, private var provider: String) : Tile(context) {
    private var description = ""
    val activityLabel = context.label("", 13).apply {
        compoundDrawablePadding = context.dp(6)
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
            val dot = context.background(next.color, 4).apply { setBounds(0, 0, context.dp(8), context.dp(8)) }
            activityLabel.setCompoundDrawablesRelative(dot, null, null, null)
            activityLabel.text = next.label
            activityLabel.setTextColor(next.color)
        }
        describe()
    }
    /** Show the agent of a window or tab, or no status for none. */
    fun showAgent(agent: Agent?) = showActivity(agent?.status, agent?.name ?: "Claude")
    private fun describe() {
        contentDescription = description + (activity?.let { ", $provider " + it.label } ?: "")
    }
}

/** A tmux window button: the window's name, a detail line, and its agent's status. */
internal open class TmuxTile(context: Context) : ActivityTile(context, "Claude") {
    private val title = context.tileTitle()
    private val detail = context.label("", 12, muted).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END }
    init {
        orientation = VERTICAL
        addView(title); addView(detail)
        addView(activityLabel, params().apply { topMargin = context.dp(3) })
    }
    fun bind(name: String, subtitle: String) {
        if (title.text != name) title.text = name
        if (detail.text != subtitle) detail.text = subtitle
        describeAs("$name, $subtitle")
    }
}

/** A live tmux window on a page that shows its session's windows, updated from each state reply. */
internal class WindowTile(context: Context, val target: String) : TmuxTile(context) {
    var pinRoute = ""
        private set
    var name = ""
        private set
    fun update(window: TmuxWindow) {
        pinRoute = window.pinRoute
        name = window.name
        bind(name, window.detail)
        showAgent(window.agent)
    }
}
