package app.mlbot

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.BitmapDrawable
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ImageSpan
import android.util.LruCache
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import org.json.JSONArray
import org.json.JSONObject

val VICTORY = Color.rgb(0x4C, 0xAF, 0x50)
val DEFEAT = Color.rgb(0xE5, 0x39, 0x35)
val UNREAD = Color.rgb(0x75, 0x75, 0x75)
private val GOLD = Color.rgb(0xFF, 0xC1, 0x07)

// Glyphs cut from the game's own scoreboard header, tinted here.
private val STATS = listOf(
    Triple("kills", R.drawable.stat_kills, Color.WHITE),
    Triple("deaths", R.drawable.stat_deaths, DEFEAT),
    Triple("assists", R.drawable.stat_assists, Color.WHITE),
    Triple("gold", R.drawable.stat_gold, GOLD),
)

/** Hero, item and lane icons shipped in the APK (see build.gradle.kts): heroes/, items/, lanes/, named as the server names them. */
class Icons(private val context: Context) {
    private val cache = object : LruCache<String, Bitmap>(4 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }
    private val shipped by lazy { listOf("heroes", "items", "lanes").associateWith { context.assets.list(it)!!.toSet() } }

    /** A row of icons, with a name in words where the APK has no icon for it (a hero or item newer than the build). */
    fun row(row: LinearLayout, folder: String, names: List<String>, sizeDp: Int, caption: String? = null) {
        row.removeAllViews()
        row.visibility = if (names.isEmpty()) View.GONE else View.VISIBLE
        caption?.let { row.addView(label(it, UNREAD).apply { minWidth = dp(52) }) }
        names.forEach { name ->
            val view = if (bitmap(folder, name) == null) label(name, Color.WHITE)
            else ImageView(context).also { show(it, folder, name) }
            row.addView(view, LinearLayout.LayoutParams(if (view is ImageView) dp(sizeDp) else ViewGroup.LayoutParams.WRAP_CONTENT, dp(sizeDp)).apply { marginEnd = dp(4) })
        }
    }

    fun show(view: ImageView, folder: String, name: String?) {
        val bitmap = name?.let { bitmap(folder, it) }
        view.setImageBitmap(bitmap)
        view.visibility = if (bitmap == null) View.GONE else View.VISIBLE
    }

    /** Kills, deaths, assists and gold of a player (or a game) as glyphs and numbers; gold left out when unread. */
    fun score(row: LinearLayout, player: JSONObject, textSp: Float = 14f) {
        row.removeAllViews()
        STATS.forEach { (key, glyph, colour) ->
            if (key == "gold" && player.isNull(key)) return@forEach
            row.addView(ImageView(context).apply { setImageResource(glyph); setColorFilter(colour) }, dp(textSp.toInt() + 2), dp(textSp.toInt() + 2))
            val value = if (key == "gold") context.getString(R.string.game_gold, player.getInt(key)) else player.text(key) ?: "?"
            row.addView(label(value, Color.WHITE).apply { textSize = textSp; setPadding(dp(3), 0, dp(10), 0) })
        }
    }

    fun label(text: String, colour: Int) = TextView(context).apply {
        this.text = text
        textSize = 12f
        setTextColor(colour)
        gravity = Gravity.CENTER_VERTICAL
    }

    fun dp(value: Int) = (value * context.resources.displayMetrics.density).toInt()

    /** [text] with a small icon before every hero and item name in it, the model's own words included. */
    fun inline(text: String, sizePx: Int): CharSequence {
        val spans = SpannableStringBuilder(text)
        // From the end, so the places of the earlier names do not move.
        names.findAll(text).toList().asReversed().forEach { match ->
            val folder = if ("${match.value}.png" in shipped.getValue("heroes")) "heroes" else "items"
            val icon = BitmapDrawable(context.resources, bitmap(folder, match.value)).apply { setBounds(0, 0, sizePx, sizePx) }
            spans.insert(match.range.first, "\uFFFC ")
            spans.setSpan(ImageSpan(icon, ImageSpan.ALIGN_CENTER), match.range.first, match.range.first + 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        return spans
    }

    // Every shipped name as a whole word; the longer first, so "Arcane Boots" wins over "Boots".
    private val names by lazy {
        val all = (shipped.getValue("heroes") + shipped.getValue("items")).map { it.removeSuffix(".png") }.sortedByDescending { it.length }
        Regex("(?<![\\p{L}\\d])(?:" + all.joinToString("|", transform = Regex::escape) + ")(?![\\p{L}\\d])")
    }

    private fun bitmap(folder: String, name: String): Bitmap? {
        val file = "$name.png"
        if (file !in shipped.getValue(folder)) return null
        val key = "$folder/$file"
        return cache[key] ?: context.assets.open(key).use(BitmapFactory::decodeStream).also { cache.put(key, it) }
    }
}

/** The words and the colour for a game's result. */
fun result(context: Context, game: JSONObject): Pair<String, Int> = when (game.opt("result")) {
    "victory" -> context.getString(R.string.victory) to VICTORY
    "defeat" -> context.getString(R.string.defeat) to DEFEAT
    else -> context.getString(R.string.result_unread) to UNREAD
}

/** A time the server sends: UTC without a zone, shown in the phone's zone. */
fun local(utc: String, pattern: String): String =
    LocalDateTime.parse(utc).atOffset(ZoneOffset.UTC).atZoneSameInstant(ZoneId.systemDefault()).format(DateTimeFormatter.ofPattern(pattern))

fun JSONObject.text(key: String): String? = if (isNull(key)) null else get(key).toString()

fun JSONArray.strings(): List<String> = List(length(), ::getString)
