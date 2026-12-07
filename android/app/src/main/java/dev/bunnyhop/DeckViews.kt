package dev.bunnyhop

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.TextUtils
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import kotlin.math.roundToInt

// The deck's colours and the views it builds from them.
internal val paper = Color.rgb(25, 22, 30)
internal val card = Color.rgb(54, 46, 60)
internal val muted = Color.rgb(207, 193, 208)
internal val Context.wine: Int get() = getColor(R.color.hop_wine)
internal val Context.cream: Int get() = getColor(R.color.hop_cream)

internal fun Context.dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()
internal fun Context.column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
internal fun Context.label(value: String, size: Int, color: Int = Color.WHITE) = TextView(this).apply {
    text = value; textSize = size.toFloat(); setTextColor(color)
}
internal fun Context.background(color: Int, radius: Int = 12) = GradientDrawable().apply {
    setColor(color); cornerRadius = dp(radius).toFloat()
}
internal fun Context.button(value: String, color: Int = card, click: () -> Unit) = Button(this).apply {
    text = value; isAllCaps = false; setTextColor(if (color == wine) cream else Color.WHITE)
    minWidth = 0; minimumWidth = 0
    setPadding(dp(13), dp(6), dp(13), dp(6))
    background = RippleDrawable(ColorStateList.valueOf(0x33ffffff), background(color), null)
    setOnClickListener { click() }
}
internal fun Context.tileTitle() = label("", 18).apply {
    setTypeface(typeface, Typeface.BOLD); maxLines = 2; ellipsize = TextUtils.TruncateAt.END
}
internal fun params(w: Int = -1, h: Int = -2) = LinearLayout.LayoutParams(w, h)
