package app.mlbot

import android.app.Activity
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Color
import android.os.Bundle
import android.util.Log
import android.view.View
import android.view.ViewGroup
import android.widget.AbsListView
import android.widget.BaseAdapter
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.RadioGroup
import android.widget.TextView
import java.io.IOException
import kotlin.concurrent.thread
import org.json.JSONException
import org.json.JSONObject

// In the order of R.array.sort_games: the server's sort values for the first tap; "-" is falling.
private val GAME_SORTS = listOf("-started_at", "-kills", "deaths", "-assists", "-gold")

// In the order of R.array.sort_heroes. A winrate needs a game whose end was read.
private val HERO_SORTS: List<Field> = listOf(
    Field(true) { it.getInt("games") },
    Field(true) { it.getInt("wins") },
    Field(true) {
        val finished = it.getInt("wins") + it.getInt("losses")
        if (finished == 0) null else it.getInt("wins").toDouble() / finished
    },
    Field(false) { it.getString("hero") },
)

/**
 * The matches the server put together from this installation's frames, newest first, and the same by hero.
 * With [EXTRA_HERO] only that hero's matches, without the tabs. Matches load a page at a time while scrolling.
 */
class GamesActivity : Activity() {
    private class Page(val summary: String, val rows: List<JSONObject>, val total: Int = 0)

    private var hero: String? = null
    private val games = mutableListOf<JSONObject>()
    private var gamesTotal = 0
    private var loading = false
    private var failed = false
    private var gameSort = 0
    private var gameReversed = false
    // Bumped when the order changes: a page asked for in the old order is dropped when it comes.
    private var generation = 0

    private val icons = Icons(this)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_games)
        val summary = findViewById<TextView>(R.id.summary)
        val list = findViewById<ListView>(R.id.rows)
        val tabs = findViewById<RadioGroup>(R.id.tabs)
        val sort = findViewById<LinearLayout>(R.id.sort)
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        hero = intent.getStringExtra(EXTRA_HERO)
        val gameRows = Rows(games, R.layout.item_game, ::bindGame)
        var gamesSummary = getString(R.string.stats_loading)

        fun more() {
            if (loading || failed || (games.isNotEmpty() && games.size >= gamesTotal)) return
            loading = true
            val asked = generation
            val order = GAME_SORTS[gameSort].let { if (!gameReversed) it else if (it.startsWith("-")) it.drop(1) else "-$it" }
            val offset = games.size
            thread {
                val page = load(prefs, { server, token -> Api.games(server, token, hero, order, offset) }, ::gamesPage)
                runOnUiThread {
                    if (isDestroyed || asked != generation) return@runOnUiThread
                    loading = false
                    gamesSummary = page.summary
                    // An error, or no games at all: no more asking until the screen is reopened; what is shown stays.
                    failed = page.total == 0
                    games += page.rows
                    if (!failed) gamesTotal = page.total
                    gameRows.notifyDataSetChanged()
                    if (list.adapter === gameRows) summary.text = gamesSummary
                }
            }
        }
        fun sortGames(choice: Int, reversed: Boolean) {
            gameSort = choice
            gameReversed = reversed
            generation++
            games.clear()
            gamesTotal = 0
            loading = false
            failed = false
            gameRows.notifyDataSetChanged()
            gamesSummary = getString(R.string.stats_loading)
            summary.text = gamesSummary
            more()
        }
        list.setOnScrollListener(object : AbsListView.OnScrollListener {
            override fun onScrollStateChanged(view: AbsListView, state: Int) = Unit
            override fun onScroll(view: AbsListView, first: Int, visible: Int, count: Int) {
                if (list.adapter === gameRows && first + visible >= count - 5) more()
            }
        })

        if (hero != null) {
            list.setOnItemClickListener { _, _, position, _ -> openGame(position) }
            tabs.visibility = View.GONE
            sort.sortChips(R.array.sort_games, gameSort, gameReversed, ::sortGames)
            list.adapter = gameRows
            summary.text = gamesSummary
            more()
            return
        }
        var heroes: Page? = null
        var heroRows = emptyList<JSONObject>()
        var heroSort = 0
        var heroReversed = false
        fun showHeroes() {
            val page = heroes ?: return summary.setText(R.string.stats_loading)
            heroRows = page.rows.ordered(HERO_SORTS[heroSort], heroReversed)
            list.adapter = Rows(heroRows, R.layout.item_hero, ::bindHero)
            summary.text = page.summary
        }
        fun show(gamesTab: Boolean) {
            if (gamesTab) {
                sort.sortChips(R.array.sort_games, gameSort, gameReversed, ::sortGames)
                list.adapter = gameRows
                summary.text = gamesSummary
                return more()
            }
            sort.sortChips(R.array.sort_heroes, heroSort, heroReversed) { choice, reversed ->
                heroSort = choice
                heroReversed = reversed
                showHeroes()
            }
            showHeroes()
        }
        // The hero list is short: it comes whole, once.
        thread {
            val page = load(prefs, Api::heroGames, ::heroesPage)
            runOnUiThread {
                if (isDestroyed) return@runOnUiThread
                heroes = page
                if (tabs.checkedRadioButtonId == R.id.tab_heroes) showHeroes()
            }
        }
        list.setOnItemClickListener { _, _, position, _ ->
            if (list.adapter === gameRows) return@setOnItemClickListener openGame(position)
            val name = heroRows[position].getString("hero")
            startActivity(Intent(this, GamesActivity::class.java).putExtra(EXTRA_HERO, name))
        }
        show(tabs.checkedRadioButtonId == R.id.tab_games)
        tabs.setOnCheckedChangeListener { _, id -> show(id == R.id.tab_games) }
    }

    private fun openGame(position: Int) {
        startActivity(Intent(this, GameActivity::class.java).putExtra(EXTRA_GAME, games[position].getInt("id")))
    }

    /** Blocks: not for the main thread. Without rows the summary says why. */
    private fun load(prefs: SharedPreferences, request: (String, String) -> Reply, page: (JSONObject) -> Page): Page = try {
        val token = TokenStore.load(prefs)
        val reply = token?.let { request(prefs.getString(KEY_SERVER, "")!!, it) }
        when (reply?.status) {
            null -> Page(getString(R.string.stats_not_registered), emptyList())
            200 -> page(reply.body!!)
            else -> {
                if (reply.status == 401) TokenStore.clear(prefs)
                Page(describe(this, reply), emptyList())
            }
        }
    } catch (e: IOException) {
        Log.w(TAG, "history not loaded", e)
        Page(getString(R.string.error_no_connection), emptyList())
    } catch (e: JSONException) {
        Log.w(TAG, "history answered with something else", e)
        Page(getString(R.string.error_answer), emptyList())
    }

    private fun gamesPage(body: JSONObject): Page {
        val total = body.getInt("total")
        val summary = when {
            total == 0 -> getString(R.string.games_empty)
            hero != null -> getString(R.string.hero_games_total, hero, total)
            else -> getString(R.string.games_total, total)
        }
        return Page(summary, body.getJSONArray("items").objects(), total)
    }

    private fun heroesPage(body: JSONObject): Page {
        val heroes = body.getJSONArray("items").objects()
        val summary = if (heroes.isEmpty()) getString(R.string.games_empty) else getString(R.string.games_total, heroes.sumOf { it.getInt("games") })
        return Page(summary, heroes)
    }

    private fun bindGame(view: View, game: JSONObject) {
        val (text, colour) = result(this, game)
        view.findViewById<View>(R.id.bar).setBackgroundColor(colour)
        view.findViewById<TextView>(R.id.result).apply { this.text = text; setTextColor(colour) }
        icons.show(view.findViewById(R.id.hero), "heroes", game.getString("hero"))
        icons.show(view.findViewById(R.id.lane), "lanes", game.text("lane")?.lowercase())
        val started = local(game.getString("started_at"), "dd.MM HH:mm")
        view.findViewById<TextView>(R.id.meta).text = getString(R.string.game_meta, game.getString("hero"), started)
        icons.score(view.findViewById(R.id.score), game)
        icons.row(view.findViewById(R.id.items), "items", game.getJSONArray("items").strings(), 30)
        icons.row(view.findViewById(R.id.allies), "heroes", game.getJSONArray("allies").strings(), 26, getString(R.string.game_with))
        icons.row(view.findViewById(R.id.enemies), "heroes", game.getJSONArray("enemies").strings(), 26, getString(R.string.game_vs))
    }

    private fun bindHero(view: View, hero: JSONObject) {
        val name = hero.getString("hero")
        icons.show(view.findViewById(R.id.hero), "heroes", name)
        view.findViewById<TextView>(R.id.name).text = name
        val games = hero.getInt("games")
        val wins = hero.getInt("wins")
        val losses = hero.getInt("losses")
        view.findViewById<TextView>(R.id.record).apply {
            text = if (wins + losses == 0) getString(R.string.hero_record, games, wins, losses)
            else getString(R.string.hero_winrate, games, wins, losses, wins * 100 / (wins + losses))
            setTextColor(if (wins + losses == 0) UNREAD else if (wins >= losses) VICTORY else DEFEAT)
        }
        val lanes = view.findViewById<LinearLayout>(R.id.lanes)
        lanes.removeAllViews()
        hero.getJSONObject("lanes").let { counts ->
            counts.keys().forEach { lane ->
                lanes.addView(ImageView(this).also { icons.show(it, "lanes", lane.lowercase()) }, icons.dp(18), icons.dp(18))
                lanes.addView(icons.label("${counts.getInt(lane)}", Color.WHITE).apply { setPadding(icons.dp(4), 0, icons.dp(12), 0) })
            }
        }
        icons.row(view.findViewById(R.id.items), "items", hero.getJSONObject("items").keys().asSequence().toList(), 30)
    }

    private class Rows(val rows: List<JSONObject>, val layout: Int, val bind: (View, JSONObject) -> Unit) : BaseAdapter() {
        override fun getCount() = rows.size
        override fun getItem(position: Int) = rows[position]
        override fun getItemId(position: Int) = position.toLong()
        override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
            (convertView ?: android.view.LayoutInflater.from(parent.context).inflate(layout, parent, false)).also { bind(it, rows[position]) }
    }
}

const val EXTRA_HERO = "hero"
