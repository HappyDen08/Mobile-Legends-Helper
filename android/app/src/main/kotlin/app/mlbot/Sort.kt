package app.mlbot

import android.graphics.Color
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

/** A field a list sorts by: [falling] puts the most first on the first tap; rows without a value go last either way. */
class Field(val falling: Boolean, val value: (JSONObject) -> Comparable<*>?)

/** Sorted by [field] (null: the order as it came), turned round when [reversed]. */
fun List<JSONObject>.ordered(field: Field?, reversed: Boolean): List<JSONObject> {
    if (field == null) return if (reversed) asReversed() else this
    val (valued, empty) = partition { field.value(it) != null }
    val rising = valued.sortedWith(compareBy(field.value))
    return (if (field.falling != reversed) rising.asReversed() else rising) + empty
}

/**
 * A row of chips, one per name in the [labels] string array. A tap sorts by that chip; a second tap on the
 * chosen one turns the order round. [changed] gets the chip's index and whether the order is turned round.
 */
fun LinearLayout.sortChips(labels: Int, choice: Int, reversed: Boolean, changed: (Int, Boolean) -> Unit) {
    removeAllViews()
    val dp = resources.displayMetrics.density
    resources.getStringArray(labels).forEachIndexed { index, label ->
        val chosen = index == choice
        addView(TextView(context).apply {
            text = if (chosen) "$label ${if (reversed) "↑" else "↓"}" else label
            isSelected = chosen
            setBackgroundResource(R.drawable.chip)
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding((14 * dp).toInt(), (8 * dp).toInt(), (14 * dp).toInt(), (8 * dp).toInt())
            setOnClickListener {
                val turned = chosen && !reversed
                sortChips(labels, index, turned, changed)
                changed(index, turned)
            }
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
            marginEnd = (8 * dp).toInt()
        })
    }
}
