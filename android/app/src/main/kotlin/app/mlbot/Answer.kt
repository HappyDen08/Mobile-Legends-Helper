package app.mlbot

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** The text of the card for a server answer. Throws JSONException when the answer is not what the API promises. */
fun describe(context: Context, reply: Reply): String = when (reply.status) {
    200, 201 -> answer(context, reply.body!!)
    401 -> context.getString(R.string.error_unauthorized)
    403 -> context.getString(R.string.error_blocked)
    413, 422 -> context.getString(R.string.error_image)
    429 -> context.getString(R.string.error_rate)
    else -> context.getString(R.string.error_server, reply.status)
}

private fun answer(context: Context, body: JSONObject): String = when (body.getString("screen")) {
    // No result for a scoreboard: the player's own row was not found, or the hero has no builds.
    "scoreboard" -> body.optJSONObject("result")?.let { scoreboard(context, it) }
        ?: context.getString(R.string.scoreboard_no_advice)
    "draft" -> draft(context, body.getJSONObject("result"))
    "stats" -> stats(context, body.getJSONObject("result"))
    // The end-of-match table: stored for the match history, no advice.
    "result" -> context.getString(if (body.getJSONObject("data").getString("result") == "victory") R.string.result_victory else R.string.result_defeat)
    else -> context.getString(R.string.screen_unknown)
}

private fun scoreboard(context: Context, result: JSONObject): String = buildString {
    // The server says here when the model did not answer and the advice is the formula's.
    if (!result.isNull("note")) appendLine(result.getString("note"))
    val next = result.optJSONObject("next")
    if (next == null) {
        appendLine(context.getString(R.string.nothing_to_buy))
    } else {
        appendLine(context.getString(R.string.next_item, next.getString("name")))
        // Set only when all six slots are taken: what to sell to make room.
        result.optJSONObject("sell")?.let { appendLine(context.getString(R.string.sell_item, it.getString("name"), it.getString("reason"))) }
        // The model gives several reasons, the formula only "reason".
        val reasons = next.optJSONArray("reasons")
        if (reasons == null) appendLine(next.getString("reason")) else List(reasons.length(), reasons::getString).forEach { appendLine("• $it") }
        appendLine(next.getString("effect"))
    }
    // Pairs of item name and whether it is already bought.
    val full = result.getJSONArray("full").let { pairs -> List(pairs.length(), pairs::getJSONArray) }
    appendLine()
    appendLine(context.getString(R.string.full_build, full.joinToString { (if (it.getBoolean(1)) "✓ " else "") + it.getString(0) }))
    if (!result.isNull("toughness")) {
        appendLine()
        appendLine(result.getString("toughness"))
    }
    val situational = result.getJSONArray("situational").objects()
    if (situational.isNotEmpty()) {
        appendLine()
        appendLine(context.getString(R.string.situational))
        situational.forEach { appendLine("• ${it.getString("name")}: ${it.getString("reason")}") }
    }
}.trimEnd()

private fun draft(context: Context, result: JSONObject): String = buildString {
    appendLine(context.getString(R.string.pick, result.getString("recommended_hero")))
    // The lane read off the user's slot in the draft; absent from servers before it was read there.
    if (!result.isNull("your_lane")) appendLine(context.getString(R.string.your_lane, result.getString("your_lane")))
    val reasons = result.getJSONArray("reasons").let { List(it.length(), it::getString) }
    // Without recommendations the server explains itself in "reason" only.
    if (reasons.isEmpty()) appendLine(result.getString("reason"))
    reasons.forEach { appendLine("• $it") }
    val alternatives = result.getJSONArray("alternatives").objects()
    if (alternatives.isNotEmpty()) {
        appendLine(context.getString(R.string.alternatives, alternatives.joinToString { it.getString("hero_name") }))
    }
}.trimEnd()

private fun stats(context: Context, result: JSONObject): String = buildString {
    val saved = result.getJSONArray("saved").objects()
    appendLine(context.getString(R.string.stats_saved, saved.size))
    saved.forEach { appendLine("${it.getString("hero")}: ${it.getInt("matches")} · ${it.getDouble("winrate")}%") }
}.trimEnd()

internal fun JSONArray.objects(): List<JSONObject> = List(length(), ::getJSONObject)
