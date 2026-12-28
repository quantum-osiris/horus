package org.osiris.android.ime.ui

import org.osiris.android.ime.ai.AiAction
import org.osiris.android.ime.context.EnhanceSurface
import org.osiris.android.ime.context.KeyboardContextKind

/**
 * The deck that fills the gap between the two halves of the split keyboard.
 * Pure Kotlin, JVM unit-testable: which deck fits the gap, what it offers in this field,
 * and the words it shows. The Compose side is [CenterDeck].
 *
 * Where the COMPACT or FULL deck fits, the gap first shows a short strip (✨, the field's top two
 * AI actions and a Decks toggle); the tabbed deck opens only when Decks is tapped. See [showsStrip].
 *
 * - [CenterDeckMode.FULL]: tabs, labelled tiles and the review card inside the gap.
 * - [CenterDeckMode.COMPACT]: tabs and short labels; the review card opens above the keys.
 * - [CenterDeckMode.RAIL]: a column of a few short buttons; ✨ opens the panel above the keys.
 * - [CenterDeckMode.HIDDEN]: the gap stays empty (unsplit, one-handed, floating, narrow gap,
 *   clipboard open, or turned off in settings); the ✨ toolbar button still opens the panel.
 */
enum class CenterDeckMode { HIDDEN, RAIL, COMPACT, FULL }

enum class CenterDeckPage(val label: String) {
    AI("AI"),
    EDIT("Edit"),
    SEND("HORUS")
}

/** Editing buttons. They act through the field's own commands, not by reading its text. */
enum class DeckTool(val label: String, val glyph: String) {
    CURSOR_LEFT("◀ Left", "◀"),
    CURSOR_RIGHT("Right ▶", "▶"),
    SELECT_ALL("Select all", "All"),
    COPY("Copy", "Copy"),
    CUT("Cut", "Cut"),
    PASTE("Paste", "Pst"),
    UNDO("Undo", "Undo")
}

/** Hand the selection, or the review card's text, to the HORUS app. */
enum class DeckHandoff(val label: String, val targetTab: String) {
    TASK("→ Task", "missions"),
    RESEARCH("→ Research", "research"),
    ISIS("→ ISIS", "isis")
}

/** Selection indices as the system reports them (-1 when no field is focused). Never the text. */
data class SelectionSpan(val start: Int = -1, val end: Int = -1)

/** One button on the narrow rail: either the ✨ opener or an editing tool. */
sealed class RailItem(val glyph: String) {
    object OpenAiPanel : RailItem("✨")
    data class Tool(val tool: DeckTool) : RailItem(tool.glyph)
}

object CenterDeckModel {

    /** Gap widths, in dp, where each deck starts to fit. */
    const val RAIL_MIN_DP = 56
    const val COMPACT_MIN_DP = 120
    const val FULL_MIN_DP = 200

    /** From this gap width the FULL deck lays its tiles out in two columns. */
    const val TWO_COLUMN_MIN_DP = 260

    fun modeFor(
        enabled: Boolean,
        isSplit: Boolean,
        gutterDp: Int,
        oneHandedOrFloating: Boolean,
        clipboardOpen: Boolean
    ): CenterDeckMode = when {
        !enabled || !isSplit || oneHandedOrFloating || clipboardOpen -> CenterDeckMode.HIDDEN
        gutterDp >= FULL_MIN_DP -> CenterDeckMode.FULL
        gutterDp >= COMPACT_MIN_DP -> CenterDeckMode.COMPACT
        gutterDp >= RAIL_MIN_DP -> CenterDeckMode.RAIL
        else -> CenterDeckMode.HIDDEN
    }

    /** The FULL deck shows the result for review in the gap; narrower decks show it above the keys. */
    fun reviewInsideDeck(mode: CenterDeckMode): Boolean = mode == CenterDeckMode.FULL

    /** AI actions the short strip shows between ✨ and the Decks toggle. */
    const val STRIP_ACTION_COUNT = 2
    const val STRIP_AI_PANEL_LABEL = "✨ All AI"
    const val DECKS_OPEN_LABEL = "Decks ▾"
    const val DECKS_CLOSE_LABEL = "Less ▴"

    /**
     * True while the gap shows the short strip instead of the tabbed deck: the COMPACT or FULL deck
     * fits, and Decks has not been tapped. The RAIL is already short, so it never folds further.
     */
    fun showsStrip(mode: CenterDeckMode, decksOpen: Boolean): Boolean =
        !decksOpen && (mode == CenterDeckMode.COMPACT || mode == CenterDeckMode.FULL)

    /** The field's top actions, in the order [actionsFor] ranks them. */
    fun stripActions(
        context: KeyboardContextKind,
        surface: EnhanceSurface = EnhanceSurface.CHATBOT
    ): List<AiAction> = actionsFor(context, surface).take(STRIP_ACTION_COUNT)

    /** The same actions, with the one that fits this app first. */
    fun actionsFor(context: KeyboardContextKind, surface: EnhanceSurface): List<AiAction> {
        val actions = actionsFor(context)
        if (context == KeyboardContextKind.TERMINAL || surface.action !in actions) return actions
        return listOf(surface.action) + (actions - surface.action)
    }

    /** Results are reviewed above the keys unless the open FULL deck can show them in the gap. */
    fun reviewAboveKeys(mode: CenterDeckMode, decksOpen: Boolean): Boolean =
        mode == CenterDeckMode.COMPACT || mode == CenterDeckMode.RAIL || showsStrip(mode, decksOpen)

    fun columnsFor(mode: CenterDeckMode, gutterDp: Int): Int =
        if (mode == CenterDeckMode.FULL && gutterDp >= TWO_COLUMN_MIN_DP) 2 else 1

    /** AI actions in the order this kind of field most likely wants them. */
    fun actionsFor(context: KeyboardContextKind): List<AiAction> = when (context) {
        KeyboardContextKind.PROSE -> listOf(
            AiAction.ENHANCE_PROMPT,
            AiAction.LINKEDIN,
            AiAction.FIX,
            AiAction.REWRITE,
            AiAction.SHORTER,
            AiAction.FORMAL,
            AiAction.GENERATE_CODE,
            AiAction.QUANTUM_CIRCUIT,
            AiAction.PROMPT,
            AiAction.ADVANCE,
            AiAction.RESEARCH,
            AiAction.ANALYZE_REPO
        )
        KeyboardContextKind.TERMINAL -> listOf(
            AiAction.GENERATE_CODE,
            AiAction.ANALYZE_REPO,
            AiAction.ENHANCE_PROMPT,
            AiAction.PROMPT,
            AiAction.ADVANCE,
            AiAction.QUANTUM_CIRCUIT,
            AiAction.RESEARCH,
            AiAction.FIX
        )
    }

    /**
     * Terminals get cursor keys only: select-all, copy, cut and undo mean nothing at a shell
     * prompt, and a paste that carries a newline would run the line.
     */
    fun toolsFor(context: KeyboardContextKind): List<DeckTool> = when (context) {
        KeyboardContextKind.PROSE -> DeckTool.entries.toList()
        KeyboardContextKind.TERMINAL -> listOf(DeckTool.CURSOR_LEFT, DeckTool.CURSOR_RIGHT)
    }

    fun railItems(context: KeyboardContextKind): List<RailItem> = buildList {
        add(RailItem.OpenAiPanel)
        val tools = when (context) {
            KeyboardContextKind.PROSE -> listOf(
                DeckTool.CURSOR_LEFT, DeckTool.CURSOR_RIGHT, DeckTool.SELECT_ALL,
                DeckTool.PASTE, DeckTool.UNDO
            )
            KeyboardContextKind.TERMINAL -> toolsFor(context)
        }
        tools.forEach { add(RailItem.Tool(it)) }
    }

    fun label(action: AiAction, mode: CenterDeckMode): String = when (mode) {
        CenterDeckMode.FULL -> action.label
        CenterDeckMode.COMPACT -> action.shortLabel
        CenterDeckMode.RAIL, CenterDeckMode.HIDDEN -> action.glyph
    }

    fun label(tool: DeckTool, mode: CenterDeckMode): String = when (mode) {
        CenterDeckMode.FULL, CenterDeckMode.COMPACT -> tool.label
        CenterDeckMode.RAIL, CenterDeckMode.HIDDEN -> tool.glyph
    }

    /**
     * Built from the selection indices the system reports (onUpdateSelection), never from
     * reading the field's text, so showing it reads nothing from the app.
     */
    fun selectionSummary(selectionStart: Int, selectionEnd: Int): String {
        if (selectionStart < 0 || selectionEnd < 0) return "No text field"
        val count = kotlin.math.abs(selectionEnd - selectionStart)
        return when (count) {
            0 -> "Nothing selected, so actions use the whole field"
            1 -> "1 character selected"
            else -> "$count characters selected"
        }
    }

    /** Says where the text goes before anything is sent. */
    fun destinationNote(onDeviceModelReady: Boolean): String =
        if (onDeviceModelReady) {
            "Runs on this phone. The text stays here."
        } else {
            "Sends the text to your PC (β:8790) after a second tap."
        }

    /** Shown in sensitive fields instead of any button. */
    const val PRIVATE_FIELD_NOTE = "Private field. AI and tools are off here."
}
