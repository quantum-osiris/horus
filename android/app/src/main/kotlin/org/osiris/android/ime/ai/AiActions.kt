package org.osiris.android.ime.ai

/** Where an action sits in the split-gap deck and the ✨ panel. */
enum class AiActionGroup { WRITE, BUILD }

/** What kind of text an action returns; code and circuits are unwrapped from markdown fences. */
enum class AiOutputKind { PROSE, CODE, QASM }

/**
 * What the ✨ panel can do to the selected text. [preset] and [instruction] go to the PC worker's
 * /v1/enhance; [systemPrompt] drives the on-device model when one is installed.
 *
 * [shortLabel] is used where the split gap is narrow; [glyph] where only a few characters fit.
 */
enum class AiAction(
    val label: String,
    val preset: String,
    val instruction: String,
    val shortLabel: String = label,
    val glyph: String = shortLabel.take(4),
    val group: AiActionGroup = AiActionGroup.WRITE,
    val output: AiOutputKind = AiOutputKind.PROSE,
    /** May take recent clips as reference. Edits that must not add anything (Fix, Shorter) never do. */
    val usesContext: Boolean = false
) {
    FIX(
        "Fix grammar", "grounded_sys024",
        "Fix spelling, punctuation and grammar only. Keep the wording, tone and meaning.",
        shortLabel = "Fix", glyph = "Fix"
    ),
    REWRITE(
        "Rewrite", "grounded_sys024", "Rewrite it so it reads clearly and naturally.",
        glyph = "Rew"
    ),
    SHORTER("Shorter", "concise", "", glyph = "Shrt"),
    FORMAL("Professional", "outreach_exec", "", shortLabel = "Formal", glyph = "Pro"),
    PROMPT(
        "As prompt", "grounded_sys024",
        "Turn it into a clear, specific instruction for a coding assistant.",
        glyph = "Inst", group = AiActionGroup.BUILD
    ),
    ADVANCE(
        "Advance", "grounded_sys024",
        "Turn the request into a testable specification. Do not answer the prompt. Identify exactly one " +
            "smallest verifiable next action, the evidence needed and any human approval. If evidence is " +
            "missing ask for it. Return only these plain text fields in order, each with a value: " +
            "Objective: ... Constraints: ... Acceptance Criteria: ... Next check: ...",
        glyph = "Adv", group = AiActionGroup.BUILD, usesContext = true
    ),
    RESEARCH(
        "Research", "grounded_sys024",
        "Transform this content into a falsifiable scientific hypothesis and reproducible DNA-Lang / classical simulator experiment proposal with controls, metric, and disconfirming outcome.",
        glyph = "Rsch", group = AiActionGroup.BUILD
    ),
    ENHANCE_PROMPT(
        "Enhance prompt", "grounded_sys024",
        "Improve this prompt for an AI model. Keep the author's goal. State the task, the relevant " +
            "context, the constraints and the expected output format explicitly. " +
            "Do not answer the prompt. Return only the improved prompt as these plain text fields " +
            "in order, each with a value: Objective: ... Constraints: ... Acceptance Criteria: ...",
        shortLabel = "Prompt+", glyph = "P+", usesContext = true
    ),
    LINKEDIN(
        "LinkedIn post", "grounded_sys024",
        "Rewrite it as a LinkedIn post in the author's own voice: a clear first line, short paragraphs, " +
            "and the concrete details already in the text. Do not invent facts, numbers, names, results " +
            "or claims. End with at most three relevant hashtags. Return only the post.",
        shortLabel = "LinkedIn", glyph = "in", usesContext = true
    ),
    GENERATE_CODE(
        "Generate code", "grounded_sys024",
        "Write the code this text asks for. If the text is already code, complete or fix it. " +
            "Use the language the text names; if it names none, use Python. " +
            "Return only the code, with brief comments where needed.",
        shortLabel = "Code", glyph = "</>", group = AiActionGroup.BUILD, output = AiOutputKind.CODE,
        usesContext = true
    ),
    QUANTUM_CIRCUIT(
        "Quantum circuit", "grounded_sys024",
        "Write an OpenQASM 3 program for the quantum circuit this text describes. Start with " +
            "OPENQASM 3.0; and include \"stdgates.inc\";, declare qubit and bit registers, use only " +
            "standard gates (h, x, y, z, s, t, rx, ry, rz, cx, cz, swap) and measure into the bits. " +
            "If the text is ambiguous, choose the smallest circuit that fits and say so in one comment line. " +
            "Return only the program.",
        shortLabel = "Circuit", glyph = "QC", group = AiActionGroup.BUILD, output = AiOutputKind.QASM
    ),
    /** Works on [ANALYZE_REQUEST] and the repository facts, not on the field's text. */
    ANALYZE_REPO(
        "Analyze repo", "reference_task",
        "Using only the repository facts in the reference material, write three short parts: " +
            "where the repository stands, what looks unfinished or at risk, and one ready-to-use prompt the " +
            "author can give a coding agent for the most useful next step. Name real files, branches, pull " +
            "requests and issues from the facts. Do not claim that anything was run, tested or checked, do " +
            "not invent files or results, and say so when the facts are not enough.",
        shortLabel = "Repo check", glyph = "Repo", group = AiActionGroup.BUILD, usesContext = true
    );

    val systemPrompt: String
        get() {
            val task = instruction.ifEmpty {
                when (this) {
                    SHORTER -> "Shorten the text while keeping its meaning."
                    else -> "Rewrite the text in a clear, professional voice."
                }
            }
            val format = when (output) {
                AiOutputKind.PROSE -> "Output only the resulting text, with no preamble, quotes or markdown."
                AiOutputKind.CODE -> "Output only the code, with no preamble and no markdown fences."
                AiOutputKind.QASM -> "Output only the OpenQASM program, with no preamble and no markdown fences."
            }
            return "$task $format"
        }

    companion object {
        const val ANALYZE_REQUEST = "Look over this repository and tell me what to do next."

        /** Grammar fixes keep line breaks: the worker joins lines, so each line is sent on its own. */
        const val MAX_LINES_SENT_SEPARATELY = 8

        fun splitForLineKeeping(text: String, action: AiAction): List<String> {
            if (action != FIX) return listOf(text)
            val lines = text.split('\n')
            return if (lines.count { it.isNotBlank() } in 2..MAX_LINES_SENT_SEPARATELY) lines else listOf(text)
        }
    }
}
