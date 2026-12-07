package dev.bunnyhop

import android.os.Bundle
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.accessibility.AccessibilityNodeInfo
import kotlin.math.abs
import kotlin.math.roundToInt

/** A page tab or a button on a page, as a person moves it. */
internal sealed interface DragItem {
    data class Tab(val index: Int) : DragItem
    data class Hop(val owner: Int, val route: String) : DragItem
}

/**
 * Lets a person reorder page tabs and buttons. The container holds the views an item can be dropped on, neighbour
 * gives the item an offset away for the accessibility actions, and move puts one item in another's place.
 */
internal class Reordering(
    private val container: (DragItem) -> View,
    private val neighbour: (DragItem, Int) -> DragItem?,
    private val move: (DragItem, DragItem) -> Unit,
) {
    private class DragSource(val item: () -> DragItem)

    private fun dropTarget(item: DragItem, x: Float, y: Float): Pair<View, DragItem>? {
        val container = container(item)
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

    /** Hold the view to edit its item, drag it onto another to move it there, or move it with accessibility actions. */
    @Suppress("ClickableViewAccessibility")
    fun attach(view: View, item: () -> DragItem, edit: () -> Unit) {
        view.setTag(R.id.drag_source, DragSource(item))
        view.setOnLongClickListener { edit(); true }
        val slop = ViewConfiguration.get(view.context).scaledTouchSlop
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
                ghost = android.graphics.drawable.BitmapDrawable(view.resources, bitmap).also { it.alpha = 215; root().overlay.add(it) }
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
}
