package dev.bunnyhop

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.Window
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView

/** A list of choices, each with the action it runs. */
internal fun Context.menu(title: String, choices: List<Pair<String, () -> Unit>>) {
    AlertDialog.Builder(this).setTitle(title).setItems(choices.map { it.first }.toTypedArray()) { _, i -> choices[i].second() }
        .setNegativeButton("Cancel", null).show()
}

internal fun Context.message(title: String, value: String) {
    AlertDialog.Builder(this).setTitle(title).setMessage(value).setPositiveButton("OK", null).show()
}

/** Ask for one line of text. The host is the view the editor fits its width to. */
internal fun Activity.input(host: View, title: String, value: String = "", hint: String = "Name", accept: (String) -> Unit) {
    editor(host, title, value, hint) { text, finish -> finish(null); accept(text) }
}

/**
 * Ask for one line of text and save it. saveValue reports a failure, which the editor shows under the field, or
 * null, which closes the editor. The editor fits its width to the host view and moves its buttons beside the
 * title when the window is short.
 */
internal fun Activity.editor(host: View, title: String, initial: String, hint: String,
                             saveValue: (String, (String?) -> Unit) -> Unit) {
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
        // The host view already excludes system bars, cutouts and outer margins.
        val editorWidth = minOf(dp(440), width)
        if (editorWidth > 0 && window.attributes.width != editorWidth) {
            window.setLayout(editorWidth, WindowManager.LayoutParams.WRAP_CONTENT)
        }
        val compact = host.rootView.height in 1 until dp(480) && width >= dp(300)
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
    host.addOnLayoutChangeListener(resizeEditor)
    dialog.setOnDismissListener { host.removeOnLayoutChangeListener(resizeEditor) }
    field.requestFocus()
    dialog.show()
    fit(host.width)
    field.selectAll()
}
