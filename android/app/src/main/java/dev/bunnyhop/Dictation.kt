package dev.bunnyhop

import android.content.Context
import android.content.SharedPreferences
import android.view.MotionEvent
import android.view.View
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.Switch
import java.util.UUID

/**
 * The dictate button, which records with Superwhisper on the Mac. A tap starts and finishes a recording, or, with
 * hold to dictate on, a press records until the finger lifts. While a recording runs the button renews it on the
 * Mac, which stops a recording the phone stops renewing.
 */
internal class Dictation(
    context: Context,
    private val prefs: SharedPreferences,
    private val connected: () -> Boolean,
    private val send: (route: String, finished: ((String?) -> Unit)?) -> Unit,
    private val stopQuietly: (route: String) -> Unit,
    private val report: (problem: String) -> Unit,
) {
    val button = context.button("Dictate", context.wine, ::click)
    private var recording: String? = null
    private val hold get() = prefs.getBoolean("holdToDictate", false)
    private val submit get() = prefs.getBoolean("sendDictation", false)
    private val renew = object : Runnable {
        override fun run() {
            val token = recording ?: return
            send("/mic/$token/keep") { problem ->
                if (token == recording) {
                    if (problem == null) button.postDelayed(this, 3500)
                    else { clear(); report(problem) }
                }
            }
        }
    }

    init {
        update()
        button.setOnTouchListener(::touch)
    }

    fun setEnabled(enabled: Boolean) {
        button.isEnabled = enabled; button.alpha = if (enabled) 1f else .45f
    }

    /** Stop a running recording on the Mac without typing its text. */
    fun abandon() {
        val token = recording ?: return
        clear()
        stopQuietly("/mic/$token/stop")
    }

    /** Add the dictation choices to the settings dialog. */
    fun addSettings(body: LinearLayout) {
        val context = body.context
        body.addView(context.label("Dictation", 16, muted))
        val modes = RadioGroup(context)
        for ((title, holds) in listOf("Tap to start and finish" to false, "Hold to dictate" to true)) {
            val choice = RadioButton(context).apply {
                id = View.generateViewId(); text = title
                setOnClickListener {
                    if (holds != hold) abandon()
                    prefs.edit().putBoolean("holdToDictate", holds).apply(); update()
                }
            }
            modes.addView(choice)
            if (holds == hold) modes.check(choice.id)
        }
        body.addView(modes)
        body.addView(Switch(context).apply {
            text = "Press Return after dictation"; minHeight = context.dp(48); isChecked = submit
            setOnCheckedChangeListener { _, checked -> prefs.edit().putBoolean("sendDictation", checked).apply() }
        })
        body.addView(context.label("Uses Superwhisper’s Send shortcut on your Mac.", 14, muted))
    }

    private fun update() {
        button.text = when {
            recording != null -> if (hold) "Release to finish" else "Finish dictation"
            hold -> "Hold to dictate"
            else -> "Dictate"
        }
        button.contentDescription = if (recording != null) "Finish Mac dictation" else
            if (hold) "Hold to dictate · record on the Mac" else "Dictate · toggle the Mac microphone"
    }

    private fun clear() {
        button.removeCallbacks(renew)
        recording = null
        update()
    }

    private fun start() {
        if (!connected() || recording != null) return
        val token = UUID.randomUUID().toString()
        recording = token; update()
        send("/mic/$token/" + if (submit) "start-send" else "start") { failure ->
            if (recording == token) {
                if (failure == null) button.postDelayed(renew, 3500)
                else clear()
            }
            if (failure != null) report(failure)
        }
    }

    private fun finish(typeText: Boolean) {
        val token = recording ?: return
        clear()
        send("/mic/$token/" + if (typeText) "finish" else "stop", null)
    }

    private fun click() {
        if (recording != null) finish(true) else start()
    }

    @Suppress("ClickableViewAccessibility")
    private fun touch(view: View, event: MotionEvent): Boolean {
        if (!hold) return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> { view.isPressed = true; start() }
            MotionEvent.ACTION_UP -> {
                view.isPressed = false
                finish(event.x >= 0 && event.y >= 0 && event.x < view.width && event.y < view.height)
            }
            MotionEvent.ACTION_CANCEL -> { view.isPressed = false; finish(false) }
        }
        return true
    }
}
