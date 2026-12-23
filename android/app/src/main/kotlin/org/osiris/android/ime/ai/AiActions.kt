package org.osiris.android.ime.ai

/**
 * What the ✨ panel can do to the selected text. [preset] and [instruction] go to the PC worker's
 * /v1/enhance; [systemPrompt] drives the on-device model when one is installed.
 */
enum class AiAction(val label: String, val preset: String, val instruction: String) {
    FIX(
        "Fix grammar", "grounded_sys024",
        "Fix spelling, punctuation and grammar only. Keep the wording, tone and meaning."
    ),
    REWRITE("Rewrite", "grounded_sys024", "Rewrite it so it reads clearly and naturally."),
    SHORTER("Shorter", "concise", ""),
    FORMAL("Professional", "outreach_exec", ""),
    PROMPT(
        "As prompt", "grounded_sys024",
        "Turn it into a clear, specific instruction for a coding assistant."
    ),
    ADVANCE(
        "Advance", "grounded_sys024",
        "Iteratively advance and tighten this technical objective into an executable HORUS engineering specification with: Objective, Constraints, Scoped Targets, and Testable Acceptance Criteria."
    ),
    RESEARCH(
        "Research", "grounded_sys024",
        "Transform this content into a falsifiable scientific hypothesis and reproducible DNA-Lang / classical simulator experiment proposal with controls, metric, and disconfirming outcome."
    );

    val systemPrompt: String
        get() {
            val task = instruction.ifEmpty {
                when (this) {
                    SHORTER -> "Shorten the text while keeping its meaning."
                    else -> "Rewrite the text in a clear, professional voice."
                }
            }
            return "$task Output only the resulting text, with no preamble, quotes or markdown."
        }

    companion object {
        /** Grammar fixes keep line breaks: the worker joins lines, so each line is sent on its own. */
        const val MAX_LINES_SENT_SEPARATELY = 8

        fun splitForLineKeeping(text: String, action: AiAction): List<String> {
            if (action != FIX) return listOf(text)
            val lines = text.split('\n')
            return if (lines.count { it.isNotBlank() } in 2..MAX_LINES_SENT_SEPARATELY) lines else listOf(text)
        }
    }
}
