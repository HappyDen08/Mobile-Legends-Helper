package app.mlbot

import java.net.HttpURLConnection
import java.net.MalformedURLException
import java.net.URL
import java.net.URLEncoder
import org.json.JSONObject

// Games are loaded a page at a time as the list is scrolled.
const val GAMES_PAGE = 20

/** A server answer: `body` is the JSON of a 2xx answer, null otherwise; `detail` the server's own words on an error, when it gave them. */
class Reply(val status: Int, val body: JSONObject?, val detail: String? = null)

/** The calls of the server API. All block, and throw IOException when the server is not reached. */
object Api {
    fun register(server: String): Reply = send("POST", "$server/api/devices", ByteArray(0), emptyMap())

    /** [auto]: sent without a tap; the server then advises on a draft only when it is the user's pick. */
    fun sendFrame(server: String, token: String, lanes: Set<String>, auto: Boolean, jpeg: ByteArray): Reply {
        val params = lanes.map { "lanes=$it" } + if (auto) listOf("auto=true") else emptyList()
        val query = if (params.isEmpty()) "" else "?" + params.joinToString("&")
        return send(
            "POST", "$server/api/frames$query", jpeg,
            mapOf("Authorization" to "Bearer $token", "Content-Type" to "image/jpeg"),
        )
    }

    // 200 is the most the server gives at once, and more than there are heroes.
    fun heroStats(server: String, token: String): Reply =
        send("GET", "$server/api/hero-stats?limit=200", null, mapOf("Authorization" to "Bearer $token"))

    /** [hero]: only the games on this hero. [sort]: one of the server's values, as in GAME_SORTS. */
    fun games(server: String, token: String, hero: String?, sort: String, offset: Int): Reply {
        val filter = hero?.let { "&hero=" + URLEncoder.encode(it, "UTF-8") } ?: ""
        return send("GET", "$server/api/games?limit=$GAMES_PAGE&offset=$offset&sort=$sort$filter", null, mapOf("Authorization" to "Bearer $token"))
    }

    fun heroGames(server: String, token: String): Reply =
        send("GET", "$server/api/hero-games?limit=200", null, mapOf("Authorization" to "Bearer $token"))

    fun game(server: String, token: String, id: Int): Reply =
        send("GET", "$server/api/games/$id", null, mapOf("Authorization" to "Bearer $token"))

    /** The model's review of a game: 10-30 s when it is made now, at once when the server has it already. */
    fun review(server: String, token: String, id: Int): Reply =
        send("POST", "$server/api/games/$id/review", ByteArray(0), mapOf("Authorization" to "Bearer $token"), timeout = 120_000)

    private fun send(method: String, url: String, body: ByteArray?, headers: Map<String, String>, timeout: Int = 40_000): Reply {
        // The address is typed by the user: anything but http(s) is refused here.
        val connection = URL(url).openConnection() as? HttpURLConnection ?: throw MalformedURLException(url)
        try {
            connection.requestMethod = method
            connection.connectTimeout = 5_000
            // A draft frame takes about 9 s: 2-4 s to read it, then the model. The server gives
            // the model up to 20 s before answering by formula, and that answer must still arrive.
            connection.readTimeout = timeout
            // The API never redirects; the token must not follow one to another host.
            connection.instanceFollowRedirects = false
            headers.forEach(connection::setRequestProperty)
            if (body != null) {
                connection.doOutput = true
                connection.outputStream.use { it.write(body) }
            }
            val status = connection.responseCode
            if (status in 200..299) return Reply(status, JSONObject(connection.inputStream.bufferedReader().use { it.readText() }))
            // Some errors carry the server's words ({"detail": ...}); anything else in an error body is not ours to read.
            val error = connection.errorStream?.bufferedReader()?.use { it.readText() }
            val detail = error?.takeIf { it.trimStart().startsWith("{") }?.let { JSONObject(it).optString("detail").ifEmpty { null } }
            return Reply(status, null, detail)
        } finally {
            connection.disconnect()
        }
    }
}
