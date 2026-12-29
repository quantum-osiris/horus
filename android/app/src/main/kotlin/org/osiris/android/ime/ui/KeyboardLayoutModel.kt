package org.osiris.android.ime.ui

import org.osiris.android.ime.prefs.SplitLayoutMode

/**
 * Phase-2 QWERTY geometry: exact row-weight tables for the unified (10.0f total
 * per row) and unfolded split layouts (0.44/0.12/0.44 pane split implemented by
 * the caller; each pane row totals exactly 5.0f). Pure Kotlin — no Android
 * imports — so the weight invariants are JVM unit-testable.
 */
/** A key and the neighbouring spacer weight its touch area also covers. */
data class KeySlot(val spec: KeySpec, val leading: Float = 0f, val trailing: Float = 0f) {
    val touchWeight: Float get() = leading + spec.weight + trailing
}

enum class EffectiveLayout {
    UNIFIED,
    SPLIT
}

object KeyboardLayoutModel {

    /**
     * Phase-2.4 deduplicated long-press secondary glyphs for letter keys.
     * When the number row is shown, the digits already carry ! @ # $ % ^ & * ( ),
     * so letter keys must NOT re-duplicate [DUPLICATE_FORBIDDEN_ON_LETTERS].
     */
    val LETTER_SECONDARIES: Map<String, String> = linkedMapOf(
        "q" to "`", "w" to "~", "e" to "\\", "r" to "|", "t" to "[",
        "y" to "]", "u" to "{", "i" to "}", "o" to "<", "p" to ">",
        "a" to "@", "s" to "/", "d" to "_", "f" to "-", "g" to "=",
        "h" to "+", "j" to ";", "k" to ":", "l" to "'",
        "z" to "*", "x" to "\"", "c" to "^", "v" to "&", "b" to "%",
        "n" to "!", "m" to "?"
    )

    /** Long-press glyphs on the 1..0 number row. */
    val NUMBER_SECONDARIES: List<String> =
        listOf("!", "@", "#", "$", "%", "^", "&", "*", "(", ")")

    /**
     * Number-row glyphs that must never appear as a letter-key secondary.
     * The Phase-2.4 map itself assigns ! @ % ^ & * to letters (n a b c v z), so
     * the forbidden set is the number-row glyphs the map does NOT use: # $ ( ).
     */
    val DUPLICATE_FORBIDDEN_ON_LETTERS: Set<String> =
        setOf("#", "$", "(", ")")

    const val UNIFIED_ROW_UNITS = 10.0f
    const val SPLIT_PANE_UNITS = 5.0f
    const val WIDE_POSTURE_MIN_WIDTH_DP = 600
    const val SPLIT_EDGE_DP = 4

    /** Reserve 48 dp per QWERTY column before allocating space to the center deck. */
    fun splitGapDp(widthDp: Int, requestedDp: Int): Int {
        val keySpace = (2 * SPLIT_PANE_UNITS * 48).toInt()
        return requestedDp.coerceIn(0, (widthDp - 2 * SPLIT_EDGE_DP - keySpace).coerceAtLeast(0))
    }

    /**
     * Phase-2.1: floating mode or a narrow screen (< 600dp) ALWAYS forces the
     * unified layout — a center split gutter is never rendered inside a floating
     * card or on the cover display.
     */
    fun effectiveLayout(
        splitMode: SplitLayoutMode,
        isWidePosture: Boolean,
        isFloating: Boolean,
        screenWidthDp: Int
    ): EffectiveLayout {
        if (isFloating || screenWidthDp < WIDE_POSTURE_MIN_WIDTH_DP) return EffectiveLayout.UNIFIED
        return when (splitMode) {
            SplitLayoutMode.ALWAYS_UNIFIED -> EffectiveLayout.UNIFIED
            SplitLayoutMode.ALWAYS_SPLIT ->
                if (isWidePosture) EffectiveLayout.SPLIT else EffectiveLayout.UNIFIED
            SplitLayoutMode.AUTO_POSTURE ->
                if (isWidePosture) EffectiveLayout.SPLIT else EffectiveLayout.UNIFIED
        }
    }

    /** Folds spacers into the adjacent keys, so no part of a row ignores a touch. */
    fun keySlots(row: List<KeySpec>): List<KeySlot> {
        val slots = mutableListOf<KeySlot>()
        var leading = 0f
        for (spec in row) {
            if (spec.role == KeyRole.SPACER) {
                val last = slots.lastOrNull()
                if (last == null) {
                    leading += spec.weight
                } else {
                    slots[slots.lastIndex] = last.copy(trailing = last.trailing + spec.weight)
                }
            } else {
                slots += KeySlot(spec, leading = leading)
                leading = 0f
            }
        }
        return slots
    }

    private fun alphaKey(letter: String, weight: Float): KeySpec =
        KeySpec(
            primary = letter,
            secondary = LETTER_SECONDARIES[letter],
            weight = weight,
            role = KeyRole.ALPHA
        )

    private fun spacer(weight: Float): KeySpec =
        KeySpec(primary = "", secondary = null, weight = weight, role = KeyRole.SPACER)

    private fun numberKey(digit: String): KeySpec {
        val idx = if (digit == "0") 9 else digit.toInt() - 1
        return KeySpec(digit, NUMBER_SECONDARIES[idx], 1.0f, KeyRole.NUMBER)
    }

    /**
     * Phase-2.2 unified layout. Every row totals exactly [UNIFIED_ROW_UNITS] (10.0f):
     *  - row 0 (optional number row): 10 × 1.0f
     *  - row 1: q..p, 10 × 1.0f
     *  - row 2: 0.5f spacer + a..l (9 × 1.0f) + 0.5f spacer
     *  - row 3: Shift 1.5f + z..m (7 × 1.0f) + Backspace 1.5f
     *  - row 4: !#1 1.5f + `,` 1.0f + Space 5.0f + `.` 1.0f + Enter 1.5f
     */
    fun unifiedRows(showNumberRow: Boolean, terminalContext: Boolean): List<List<KeySpec>> {
        val rows = mutableListOf<List<KeySpec>>()
        if (showNumberRow) {
            rows += (listOf("1", "2", "3", "4", "5", "6", "7", "8", "9", "0"))
                .map { numberKey(it) }
        }
        rows += "qwertyuiop".map { alphaKey(it.toString(), 1.0f) }
        rows += listOf(spacer(0.5f)) +
            "asdfghjkl".map { alphaKey(it.toString(), 1.0f) } +
            listOf(spacer(0.5f))
        rows += listOf(KeySpec("⇧", null, 1.5f, KeyRole.SHIFT)) +
            "zxcvbnm".map { alphaKey(it.toString(), 1.0f) } +
            listOf(KeySpec("⌫", null, 1.5f, KeyRole.BACKSPACE))
        rows += listOf(
            KeySpec("!#1", null, 1.5f, KeyRole.PAGE_SWITCH),
            KeySpec(",", if (terminalContext) "/" else null, 1.0f, KeyRole.PUNCTUATION),
            KeySpec(" ", null, 5.0f, KeyRole.SPACE),
            KeySpec(".", null, 1.0f, KeyRole.PUNCTUATION),
            KeySpec("↵", null, 1.5f, KeyRole.ENTER)
        )
        return rows
    }

    /**
     * Phase-2.3 unfolded docked split layout. Each pane row totals exactly
     * [SPLIT_PANE_UNITS] (5.0f):
     *  - Left:  [1-5 ×1.0] / [qwert ×1.0] / [0.25 + asdfg ×0.95] /
     *           [Shift 1.36 + zxcv ×0.91] / [!#1 1.35 + `,` 0.95 + Space 2.70]
     *  - Right: [6-0 ×1.0] / [yuiop ×1.0] / [0.15 + hjkl ×1.0 + 0.85 (− or spacer)] /
     *           [bnm ×1.10 + ⌫ 1.70] / [Space 2.45 + `.` 0.95 + Enter 1.60]
     */
    fun splitPanes(
        showNumberRow: Boolean,
        terminalContext: Boolean
    ): Pair<List<List<KeySpec>>, List<List<KeySpec>>> {
        val left = mutableListOf<List<KeySpec>>()
        val right = mutableListOf<List<KeySpec>>()
        if (showNumberRow) {
            left += "12345".map { numberKey(it.toString()) }
            right += "67890".map { numberKey(it.toString()) }
        }
        left += "qwert".map { alphaKey(it.toString(), 1.0f) }
        right += "yuiop".map { alphaKey(it.toString(), 1.0f) }
        left += listOf(spacer(0.25f)) + "asdfg".map { alphaKey(it.toString(), 0.95f) }
        right += listOf(spacer(0.15f)) +
            "hjkl".map { alphaKey(it.toString(), 1.0f) } +
            listOf(
                if (terminalContext) {
                    KeySpec("-", null, 0.85f, KeyRole.PUNCTUATION)
                } else {
                    spacer(0.85f)
                }
            )
        left += listOf(KeySpec("⇧", null, 1.36f, KeyRole.SHIFT)) +
            "zxcv".map { alphaKey(it.toString(), 0.91f) }
        right += "bnm".map { alphaKey(it.toString(), 1.10f) } +
            listOf(KeySpec("⌫", null, 1.70f, KeyRole.BACKSPACE))
        left += listOf(
            KeySpec("!#1", null, 1.35f, KeyRole.PAGE_SWITCH),
            KeySpec(",", if (terminalContext) "/" else null, 0.95f, KeyRole.PUNCTUATION),
            KeySpec(" ", null, 2.70f, KeyRole.SPACE)
        )
        right += listOf(
            KeySpec(" ", null, 2.45f, KeyRole.SPACE),
            KeySpec(".", null, 0.95f, KeyRole.PUNCTUATION),
            KeySpec("↵", null, 1.60f, KeyRole.ENTER)
        )
        return left to right
    }
}
