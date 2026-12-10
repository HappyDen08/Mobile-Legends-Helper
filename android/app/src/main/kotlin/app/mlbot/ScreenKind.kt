package app.mlbot

import android.media.Image

enum class Kind { DRAFT, SCOREBOARD }

/**
 * Which of the two screens worth sending the frame looks like, from 256 of its pixels; null for any other.
 * The rules were measured on 43 drafts, 8 scoreboards and 4 statistics pages, 1280-2772 px wide, about 2.2:1:
 * - the scoreboard's header band, 15-20% down, is blue on the left (blue minus red 71-73) and red on the
 *   right (-41..-46); drafts give +3..+50 on the right there, statistics +70..+74;
 * - a draft's top 5% is bluer on the left than on the right by 18-122; scoreboards -13..+4, statistics -27..-9.
 * Three 4:3 pictures among the drafts came out as neither. Other screens (lobby, loading, the match itself)
 * were not measured: a wrong DRAFT or SCOREBOARD costs one frame the server answers "unknown".
 */
fun Image.kind(): Kind? = when {
    blueMinusRed(0.1f, 0.15f, 0.4f, 0.2f) >= 50 && blueMinusRed(0.6f, 0.15f, 0.9f, 0.2f) <= -20 -> Kind.SCOREBOARD
    blueMinusRed(0f, 0f, 0.3f, 0.05f) - blueMinusRed(0.7f, 0f, 1f, 0.05f) >= 15 -> Kind.DRAFT
    else -> null
}

/** Blue minus red, averaged over 16 x 4 points of the area given in fractions of the frame. RGBA_8888. */
private fun Image.blueMinusRed(x0: Float, y0: Float, x1: Float, y1: Float): Int {
    val plane = planes[0]
    var sum = 0
    for (j in 0 until 4) for (i in 0 until 16) {
        val x = ((x0 + (i + 0.5f) * (x1 - x0) / 16) * width).toInt()
        val y = ((y0 + (j + 0.5f) * (y1 - y0) / 4) * height).toInt()
        val at = y * plane.rowStride + x * plane.pixelStride
        sum += (plane.buffer.get(at + 2).toInt() and 0xFF) - (plane.buffer.get(at).toInt() and 0xFF)
    }
    return sum / 64
}
