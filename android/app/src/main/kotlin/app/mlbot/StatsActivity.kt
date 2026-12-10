package app.mlbot

import android.app.Activity
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.util.Log
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.TextView
import java.io.IOException
import kotlin.concurrent.thread
import org.json.JSONException
import org.json.JSONObject

private val WON = Color.rgb(0x4C, 0xAF, 0x50)
private val LOST = Color.rgb(0xE5, 0x39, 0x35)
private val MUTED = Color.rgb(0x9A, 0xA3, 0xB2)

// In the order of R.array.sort_stats; null keeps the game's order. Zero games means no value: those go last.
private val STAT_SORTS: List<Field?> = listOf(
    null,
    Field(true) { it.getInt("season_matches").takeIf { n -> n > 0 } },
    Field(true) { it.getInt("matches").takeIf { n -> n > 0 } },
    Field(true) { if (it.getInt("season_matches") > 0) it.getDouble("season_winrate") else null },
    Field(true) { if (it.getInt("matches") > 0) it.getDouble("winrate") else null },
    Field(false) { it.getString("hero") },
)

/** The hero statistics the server keeps for this installation, in the order the game lists them. */
class StatsActivity : Activity() {
    // Hero icons ship in the APK (see build.gradle.kts), named as the server names the heroes.
    private val shipped by lazy { assets.list("heroes")!!.toSet() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_stats)
        val summary = findViewById<TextView>(R.id.summary)
        val heroes = findViewById<ListView>(R.id.heroes)
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        summary.setText(R.string.stats_loading)
        thread {
            val (text, rows) = load(prefs)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                summary.text = text
                var shown = rows
                fun sort(choice: Int, reversed: Boolean) {
                    shown = rows.ordered(STAT_SORTS[choice], reversed)
                    heroes.adapter = Rows(shown)
                }
                sort(0, false)
                findViewById<LinearLayout>(R.id.sort).sortChips(R.array.sort_stats, 0, false, ::sort)
                heroes.setOnItemClickListener { _, _, position, _ ->
                    startActivity(Intent(this, GamesActivity::class.java).putExtra(EXTRA_HERO, shown[position].getString("hero")))
                }
            }
        }
    }

    /** The line above the list and the rows of the list; without rows the line says why. */
    private fun load(prefs: SharedPreferences): Pair<String, List<JSONObject>> = try {
        val token = TokenStore.load(prefs)
        val reply = token?.let { Api.heroStats(prefs.getString(KEY_SERVER, "")!!, it) }
        when (reply?.status) {
            null -> getString(R.string.stats_not_registered) to emptyList()
            200 -> {
                val rows = reply.body!!.getJSONArray("items").objects()
                val total = reply.body.getInt("total")
                val text = when {
                    total == 0 -> getString(R.string.stats_empty)
                    total > rows.size -> getString(R.string.stats_partial, rows.size, total)
                    else -> getString(R.string.stats_total, total)
                }
                text to rows
            }
            else -> {
                if (reply.status == 401) TokenStore.clear(prefs)
                describe(this, reply) to emptyList()
            }
        }
    } catch (e: IOException) {
        Log.w(TAG, "statistics not loaded", e)
        getString(R.string.error_no_connection) to emptyList()
    } catch (e: JSONException) {
        Log.w(TAG, "statistics answered with something else", e)
        getString(R.string.error_answer) to emptyList()
    }

    private fun bind(view: View, hero: JSONObject) {
        val name = hero.getString("hero")
        view.findViewById<ImageView>(R.id.hero).setImageBitmap(
            if ("$name.png" in shipped) assets.open("heroes/$name.png").use(BitmapFactory::decodeStream) else null,
        )
        view.findViewById<TextView>(R.id.name).text = name
        val matches = hero.getInt("matches")
        val season = hero.getInt("season_matches")
        // A hero met only in the season table has no all-time numbers: zeros there mean "not read".
        column(view.findViewById(R.id.all), view.findViewById(R.id.all_numbers), matches > 0 || season == 0, matches, hero.getDouble("winrate"))
        column(view.findViewById(R.id.season), view.findViewById(R.id.season_numbers), season > 0, season, hero.getDouble("season_winrate"))
    }

    private fun column(column: View, numbers: TextView, shown: Boolean, games: Int, winrate: Double) {
        column.visibility = if (shown) View.VISIBLE else View.GONE
        if (!shown) return
        numbers.text = SpannableStringBuilder()
            .append(getString(R.string.stats_winrate, winrate))
            .apply {
                setSpan(ForegroundColorSpan(if (winrate >= 50) WON else LOST), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                setSpan(StyleSpan(Typeface.BOLD), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                val start = length
                append(getString(R.string.stats_games, games))
                setSpan(ForegroundColorSpan(MUTED), start, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
    }

    private inner class Rows(val rows: List<JSONObject>) : BaseAdapter() {
        override fun getCount() = rows.size
        override fun getItem(position: Int) = rows[position]
        override fun getItemId(position: Int) = position.toLong()
        override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
            (convertView ?: LayoutInflater.from(parent.context).inflate(R.layout.item_stat, parent, false)).also { bind(it, rows[position]) }
    }
}
