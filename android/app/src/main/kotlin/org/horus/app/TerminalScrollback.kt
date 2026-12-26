package org.horus.app

/**
 * The terminal's list of finished commands. Pure Kotlin, JVM unit-testable.
 *
 * A run that printed exactly what an earlier run of the same command printed, with the same exit
 * code, takes that earlier card's place at the bottom instead of adding a second identical card,
 * and the card counts the runs. Running `horus status` five times shows one card that ran 5 times.
 * A run whose output differs in any way gets its own card, so nothing that changed is hidden.
 */
object TerminalScrollback {
    const val MAX_BLOCKS = 30

    fun <T> append(
        blocks: List<T>,
        next: T,
        sameRun: (earlier: T, next: T) -> Boolean,
        runsOf: (T) -> Int,
        withRuns: (T, Int) -> T,
        maxBlocks: Int = MAX_BLOCKS,
    ): List<T> {
        val repeatIndex = blocks.indexOfLast { sameRun(it, next) }
        val merged = if (repeatIndex >= 0) {
            val earlier = blocks[repeatIndex]
            blocks.filterIndexed { i, _ -> i != repeatIndex } + withRuns(next, runsOf(earlier) + runsOf(next))
        } else {
            blocks + next
        }
        return if (merged.size > maxBlocks) merged.takeLast(maxBlocks) else merged
    }
}
