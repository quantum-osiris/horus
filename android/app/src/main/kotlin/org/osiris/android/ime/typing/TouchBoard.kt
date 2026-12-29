package org.osiris.android.ime.typing

import org.osiris.android.ime.ui.KeyRole
import org.osiris.android.ime.ui.KeySpec
import org.osiris.android.ime.ui.KeyboardLayoutModel

/** Which thumb's half a key is on. The two keyboards of a split layout are fitted separately. */
enum class TouchZone { SPLIT_LEFT, SPLIT_RIGHT, FULL_LEFT, FULL_RIGHT }

/**
 * One key of a [TouchBoard]. Horizontal units are key weights (a plain letter is about 1 wide),
 * vertical units are rows, so nothing here depends on the screen size.
 */
data class TouchKey(
    val spec: KeySpec,
    val row: Int,
    /** Edges of the visible key. */
    val left: Float,
    val right: Float,
    /** Left edge and width of the area that receives its touches (it includes row-end spacers). */
    val touchLeft: Float,
    val touchWidth: Float,
    val zone: TouchZone,
    /** 0 is the space row, 1 the row above it, and so on. */
    val rowFromBottom: Int
) {
    val centerX: Float get() = (left + right) / 2f
    val centerY: Float get() = row + 0.5f
    val isLetter: Boolean get() = spec.role == KeyRole.ALPHA && spec.primary.length == 1 && spec.primary[0] in 'a'..'z'
    val isSpace: Boolean get() = spec.role == KeyRole.SPACE
}

/** Where one tap landed, and the key whose box it landed in. */
data class KeyTouch(val board: TouchBoard, val key: TouchKey, val x: Float, val y: Float)

/** The geometry of one block of letter keys: the whole keyboard, or one half of the split one. */
class TouchBoard(rows: List<List<KeySpec>>, splitSide: TouchZone? = null) {

    private val byRow: List<List<TouchKey>> = rows.mapIndexed { row, specs ->
        val units = specs.sumOf { it.weight.toDouble() }.toFloat()
        var x = 0f
        KeyboardLayoutModel.keySlots(specs).map { slot ->
            val left = x + slot.leading
            val right = left + slot.spec.weight
            val touchLeft = x
            x += slot.touchWeight
            TouchKey(
                spec = slot.spec,
                row = row,
                left = left,
                right = right,
                touchLeft = touchLeft,
                touchWidth = slot.touchWeight,
                zone = splitSide
                    ?: if ((left + right) / 2f < units / 2f) TouchZone.FULL_LEFT else TouchZone.FULL_RIGHT,
                rowFromBottom = rows.lastIndex - row
            )
        }
    }

    /** The keys a tap may be meant for. Shift, delete, enter and punctuation only type when hit. */
    val candidates: List<TouchKey> = byRow.flatten().filter { it.isLetter || it.isSpace }

    val space: TouchKey? = candidates.firstOrNull { it.isSpace }

    fun key(letter: Char): TouchKey? = candidates.firstOrNull { it.isLetter && it.spec.primary[0] == letter }

    /** A tap at a fraction (0..1) of the touch area of the key at [row], [slotIndex]. */
    fun touch(row: Int, slotIndex: Int, fractionX: Float, fractionY: Float): KeyTouch {
        val key = byRow[row][slotIndex]
        return KeyTouch(
            board = this,
            key = key,
            x = key.touchLeft + fractionX.coerceIn(0f, 1f) * key.touchWidth,
            y = row + fractionY.coerceIn(0f, 1f)
        )
    }

    /** The tap at ([x], [y]) in board units, as the row-and-box layout would see it. */
    fun hit(x: Float, y: Float): KeyTouch {
        val row = y.toInt().coerceIn(0, byRow.lastIndex)
        val keys = byRow[row]
        val key = keys.lastOrNull { it.touchLeft <= x } ?: keys.first()
        return KeyTouch(this, key, x, y)
    }
}
