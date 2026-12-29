package org.osiris.android.ime.typing

/**
 * How far from a key's centre this person's taps usually land, per thumb and row. Averages only:
 * it holds no text, no letters and no history, and it can be cleared in settings.
 */
class TouchFit {

    private class Average(var count: Int = 0, var dx: Float = 0f, var dy: Float = 0f)

    private val averages = Array(TouchZone.entries.size * ROWS) { Average() }

    /** Taps counted so far. */
    val samples: Int get() = averages.sumOf { it.count }

    var changed: Boolean = false
        private set

    private fun slot(key: TouchKey): Average =
        averages[key.zone.ordinal * ROWS + key.rowFromBottom.coerceIn(0, ROWS - 1)]

    fun offsetX(key: TouchKey): Float {
        if (key.isSpace) return 0f // the bar is wide; only its height matters
        val a = slot(key)
        return (a.dx * trust(a)).coerceIn(-MAX_OFFSET, MAX_OFFSET)
    }

    fun offsetY(key: TouchKey): Float {
        val a = slot(key)
        val start = if (key.isSpace) SPACE_START_Y else 0f
        return (start + (a.dy - start) * trust(a)).coerceIn(-MAX_OFFSET, MAX_OFFSET)
    }

    /** A tap at ([x], [y]) turned out to mean [key]. */
    fun learn(key: TouchKey, x: Float, y: Float) {
        val dx = if (key.isSpace) 0f else x - key.centerX
        val dy = y - key.centerY
        if (dx < -FAR || dx > FAR || dy < -FAR || dy > FAR) return // a slip, not a habit
        val a = slot(key)
        a.count = (a.count + 1).coerceAtMost(WINDOW)
        a.dx += (dx - a.dx) / a.count
        a.dy += (dy - a.dy) / a.count
        changed = true
    }

    fun clear() {
        averages.forEach { it.count = 0; it.dx = 0f; it.dy = 0f }
        changed = true
    }

    fun encode(): String {
        changed = false
        return averages.joinToString(";") { "${it.count},${it.dx},${it.dy}" }
    }

    fun restore(saved: String?) {
        val parts = saved?.split(';')?.map { it.split(',') } ?: return
        if (parts.size != averages.size || parts.any { it.size != 3 }) return
        parts.forEachIndexed { i, (count, dx, dy) ->
            val x = dx.toFloatOrNull()?.takeIf { it.isFinite() } ?: return@forEachIndexed
            val y = dy.toFloatOrNull()?.takeIf { it.isFinite() } ?: return@forEachIndexed
            averages[i].count = (count.toIntOrNull() ?: 0).coerceIn(0, WINDOW)
            averages[i].dx = x.coerceIn(-FAR, FAR)
            averages[i].dy = y.coerceIn(-FAR, FAR)
        }
    }

    private fun trust(a: Average): Float = a.count / (a.count + 20f)

    companion object {
        private const val ROWS = 5
        /** Old taps fade once this many newer ones have been counted. */
        private const val WINDOW = 200
        private const val FAR = 1.2f
        /** Below half a key, so a tap on the middle of a key always stays that key's. */
        const val MAX_OFFSET = 0.38f
        /** Thumbs reach the space bar short: before anything is learned, expect its taps a little high. */
        const val SPACE_START_Y = -0.2f
    }
}
