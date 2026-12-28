package org.osiris.android.ime.context

import kotlinx.coroutines.flow.StateFlow

/**
 * What the HUD needs from whatever reads screenshots, files and Termux. Kept apart from the Android
 * side so the timing rules can be tested.
 */
interface ContextSources {
    val shelf: StateFlow<ShelfState>

    /** What may be offered right now. */
    fun items(): List<ContextItem>

    /** Something should be read before this tap goes on. [repoAsked]: the action is about the repo. */
    fun due(surface: EnhanceSurface, repoAsked: Boolean): Boolean

    /** Reads it. Returns when done or out of time, and never throws for a source that fails. */
    suspend fun refresh(surface: EnhanceSurface, repoAsked: Boolean)

    /** An "Add" button: reads that source, or takes it off again. */
    fun toggle(slot: ShelfSlot)
}

/** When a source is read by itself. Pure Kotlin. */
class RefreshRule(private val clock: () -> Long = System::currentTimeMillis) {
    private val lastTry = mutableMapOf<ShelfSlot, Long>()

    /** Marked before reading, so a source that fails is not tried again on the very next tap. */
    fun tried(slot: ShelfSlot) { lastTry[slot] = clock() }

    /** The operator asked for it, so an earlier failure doesn't hold it back. */
    fun reset() = lastTry.clear()

    fun slotsDue(
        surface: EnhanceSurface,
        repoAsked: Boolean,
        mayReadScreenshots: Boolean,
        mayReadRepo: Boolean,
        state: ShelfState
    ): List<ShelfSlot> = buildList {
        if (mayReadScreenshots && !repoAsked && ShelfSlot.SCREENSHOT !in state.off &&
            elapsed(ShelfSlot.SCREENSHOT) >= SCREENSHOT_EVERY_MS
        ) add(ShelfSlot.SCREENSHOT)
        val repoWanted = repoAsked || (surface == EnhanceSurface.TERMINAL && mayReadRepo && ShelfSlot.WORK !in state.off)
        if (repoWanted && elapsed(ShelfSlot.WORK) >= REPO_EVERY_MS) add(ShelfSlot.WORK)
    }

    private fun elapsed(slot: ShelfSlot): Long = lastTry[slot]?.let { clock() - it } ?: Long.MAX_VALUE

    companion object {
        const val SCREENSHOT_EVERY_MS = 20_000L
        const val REPO_EVERY_MS = 60_000L
    }
}
