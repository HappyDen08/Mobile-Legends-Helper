package app.mlbot

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.StyleSpan
import android.util.Log
import android.view.View
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import java.io.IOException
import kotlin.concurrent.thread
import org.json.JSONException
import org.json.JSONObject

const val EXTRA_GAME = "game"

// The user's own row among the ten players.
private val OWN_ROW = Color.argb(0x40, 0x2E, 0x6B, 0xE6)

/** One match: the user's line, both teams, the bans, what the user bought when, and the model's review on request. */
class GameActivity : Activity() {
    private val icons = Icons(this)
    private var id = 0
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_game)
        id = intent.getIntExtra(EXTRA_GAME, 0)
        status = findViewById(R.id.status)
        status.setText(R.string.stats_loading)
        ask({ server, token -> Api.game(server, token, id) }) { show(it) }
        findViewById<Button>(R.id.review_ask).setOnClickListener { button ->
            button.isEnabled = false
            findViewById<TextView>(R.id.review).setText(R.string.review_wait)
            ask({ server, token -> Api.review(server, token, id) }, onError = { button.isEnabled = true }) { showReview(it) }
        }
    }

    /** Runs the call off the main thread; [done] gets a 2xx body, anything else goes to the status line in words. */
    private fun ask(call: (String, String) -> Reply, onError: () -> Unit = {}, done: (JSONObject) -> Unit) {
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        thread {
            val (body, error) = try {
                val token = TokenStore.load(prefs)
                val reply = token?.let { call(prefs.getString(KEY_SERVER, "")!!, it) }
                when (reply?.status) {
                    null -> null to getString(R.string.stats_not_registered)
                    200, 201 -> reply.body to null
                    404 -> null to getString(R.string.game_not_found)
                    429 -> null to getString(R.string.review_rate)
                    // The server says in words why the review failed.
                    503 -> null to (reply.detail ?: getString(R.string.error_server, 503))
                    else -> {
                        if (reply.status == 401) TokenStore.clear(prefs)
                        null to describe(this, reply)
                    }
                }
            } catch (e: IOException) {
                Log.w(TAG, "game not loaded", e)
                null to getString(R.string.error_no_connection)
            } catch (e: JSONException) {
                Log.w(TAG, "game answered with something else", e)
                null to getString(R.string.error_answer)
            }
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                if (body != null) {
                    status.visibility = View.GONE
                    done(body)
                } else {
                    status.visibility = View.VISIBLE
                    status.text = error
                    findViewById<TextView>(R.id.review).text = ""
                    onError()
                }
            }
        }
    }

    private fun show(game: JSONObject) {
        findViewById<View>(R.id.header).visibility = View.VISIBLE
        val (text, colour) = result(this, game)
        findViewById<TextView>(R.id.result).apply { this.text = text; setTextColor(colour) }
        icons.show(findViewById(R.id.hero), "heroes", game.getString("hero"))
        icons.show(findViewById(R.id.lane), "lanes", game.text("lane")?.lowercase())
        findViewById<TextView>(R.id.meta).text = getString(R.string.game_meta, game.getString("hero"), local(game.getString("started_at"), "dd.MM HH:mm"))
        icons.score(findViewById(R.id.score), game)

        findViewById<View>(R.id.review_card).visibility = View.VISIBLE
        game.optJSONObject("review")?.let(::showReview)

        val sections = findViewById<LinearLayout>(R.id.sections)
        sections.removeAllViews()
        val bans = game.getJSONArray("bans").strings()
        if (bans.isNotEmpty()) {
            sections.addView(title(R.string.game_bans))
            sections.addView(LinearLayout(this).also { icons.row(it, "heroes", bans, 30) })
        }
        val players = game.getJSONArray("players").objects()
        val you = game.optInt("you", -1)
        listOf(false to R.string.game_team, true to R.string.game_enemies).forEach { (enemy, name) ->
            sections.addView(title(name))
            players.withIndex().filter { it.value.getBoolean("enemy") == enemy }.forEach { (index, player) ->
                sections.addView(player(player, index == you))
            }
        }
        val buys = buys(game.getJSONArray("timeline").objects())
        if (buys.isNotEmpty()) {
            sections.addView(title(R.string.game_buys))
            buys.forEach(sections::addView)
        }
    }

    private fun player(player: JSONObject, own: Boolean): View = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        setPadding(icons.dp(8), icons.dp(6), icons.dp(8), icons.dp(6))
        if (own) setBackgroundColor(OWN_ROW)
        addView(ImageView(this@GameActivity).also { icons.show(it, "heroes", player.getString("hero")) }, icons.dp(40), icons.dp(40))
        addView(LinearLayout(this@GameActivity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(icons.dp(10), 0, 0, 0)
            addView(LinearLayout(this@GameActivity).apply { gravity = android.view.Gravity.CENTER_VERTICAL }.also { icons.score(it, player, 12f) })
            addView(LinearLayout(this@GameActivity).apply { setPadding(0, icons.dp(4), 0, 0) }.also {
                icons.row(it, "items", player.getJSONArray("items").strings(), 22)
            })
        })
    }

    /** The frames where the user's items changed: when, the gold then, and the items that were new. */
    private fun buys(timeline: List<JSONObject>): List<View> {
        var had = emptyList<String>()
        return timeline.mapNotNull { frame ->
            val items = frame.getJSONArray("items").strings()
            // A second copy of an item counts as new too.
            val new = items.toMutableList().apply { had.forEach { remove(it) } }
            had = items
            if (new.isEmpty()) return@mapNotNull null
            LinearLayout(this).apply {
                gravity = android.view.Gravity.CENTER_VERTICAL
                setPadding(icons.dp(8), icons.dp(4), 0, icons.dp(4))
                addView(icons.label(local(frame.getString("at"), "HH:mm"), Color.WHITE).apply { minWidth = icons.dp(48) })
                addView(LinearLayout(this@GameActivity).also { icons.score(it, frame, 12f) })
                addView(LinearLayout(this@GameActivity).also { icons.row(it, "items", new, 24) })
            }
        }
    }

    private fun showReview(review: JSONObject) {
        findViewById<View>(R.id.review_ask).visibility = View.GONE
        val text = SpannableStringBuilder()
        fun heading(name: Int) {
            if (text.isNotEmpty()) text.append("\n\n")
            val start = text.length
            text.append(getString(name))
            text.setSpan(StyleSpan(Typeface.BOLD), start, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            text.append("\n")
        }
        listOf("summary" to R.string.review_summary, "draft" to R.string.review_draft, "build" to R.string.review_build, "play" to R.string.review_play)
            .forEach { (key, name) -> heading(name); text.append(review.getString(key)) }
        heading(R.string.review_tips)
        text.append(review.getJSONArray("tips").strings().joinToString("\n") { "• $it" })
        findViewById<TextView>(R.id.review).text = text
    }

    private fun title(name: Int) = TextView(this).apply {
        setText(name)
        setTextColor(Color.WHITE)
        textSize = 16f
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, icons.dp(18), 0, icons.dp(6))
    }
}
