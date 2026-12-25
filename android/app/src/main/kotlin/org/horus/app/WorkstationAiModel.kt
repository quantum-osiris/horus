package org.horus.app

import org.osiris.android.ime.ai.GeneratedResultTools
import org.osiris.android.ime.ai.QasmStructureCheck

/**
 * The workstation's AI tools: what each one asks for, what it sends, and how its answer can be used
 * in the editor. Pure Kotlin, JVM unit-testable. The Compose panel and the network call live in
 * WorkstationAiPanel.kt.
 *
 * Nothing here runs, compiles or tests the code a model returns. Results are shown for review first;
 * the editor changes only when the user taps Replace, Insert below or New file.
 */
enum class WorkstationAiRole(val id: String, val label: String, val duty: String) {
    HORUS(
        "horus", "HORUS",
        "You are HORUS, a careful software engineer working in the user's editor.",
    ),
    THOTH(
        "thoth", "THOTH",
        "You are THOTH, an engineering teacher. Explain so that a capable student learns the idea, " +
            "then end with one short question that checks understanding.",
    ),
    EQD(
        "eqd", "EQD",
        "You are an independent reviewer from the Engineering Quality Directorate. You did not write " +
            "this code. Separate what you can confirm by reading it from what still needs a test or a run. " +
            "Never claim that anything was run or tested.",
    ),
}

enum class WorkstationAiOutput { PROSE, CODE, QASM }

enum class WorkstationAiAction(
    val id: String,
    val label: String,
    val instruction: String,
    val output: WorkstationAiOutput,
    val defaultRole: WorkstationAiRole = WorkstationAiRole.HORUS,
    /** Needs text in the box: the error for Fix, the question for Ask. */
    val needsPrompt: Boolean = false,
) {
    EXPLAIN(
        "explain", "Explain",
        "Explain what this code does, its inputs and outputs, and the edge cases that matter.",
        WorkstationAiOutput.PROSE, defaultRole = WorkstationAiRole.THOTH,
    ),
    REVIEW(
        "review", "Find bugs",
        "Review this code for real defects: wrong logic, unhandled cases, resource leaks and security " +
            "problems. List each one with its line number and a one-line fix. If you find none, say so plainly.",
        WorkstationAiOutput.PROSE, defaultRole = WorkstationAiRole.EQD,
    ),
    TESTS(
        "tests", "Write tests",
        "Write focused unit tests for this code, in the same language and its usual test framework " +
            "(pytest for Python). Cover normal cases, edge cases and one failure case. Return only the test file.",
        WorkstationAiOutput.CODE,
    ),
    REFACTOR(
        "refactor", "Refactor",
        "Refactor this code for readability without changing its behaviour or its public names. " +
            "Return only the code.",
        WorkstationAiOutput.CODE,
    ),
    DOCUMENT(
        "document", "Add docs",
        "Add docstrings or doc comments, and brief inline comments where the intent is not obvious. " +
            "Do not change any logic. Return only the code.",
        WorkstationAiOutput.CODE,
    ),
    FIX(
        "fix", "Fix error",
        "Fix this code so the problem described below no longer happens. Change as little as possible. " +
            "Return only the corrected code.",
        WorkstationAiOutput.CODE, needsPrompt = true,
    ),
    QASM(
        "qasm", "To OpenQASM",
        "Write an OpenQASM 3 program for the circuit this text or code describes. Start with " +
            "OPENQASM 3.0; and include \"stdgates.inc\";, declare qubit and bit registers, use only standard " +
            "gates and measure into the bits. If it is ambiguous, choose the smallest circuit that fits and " +
            "say so in one comment line. Return only the program.",
        WorkstationAiOutput.QASM,
    ),
    ASK(
        "ask", "Ask",
        "Answer the question below about this code.",
        WorkstationAiOutput.PROSE, needsPrompt = true,
    );

    companion object {
        fun fromId(raw: String?): WorkstationAiAction? = entries.firstOrNull { it.id == raw }
    }
}

/** Which machine answered, from the app's existing local routing. There is no cloud route. */
enum class WorkstationAiRoute(val label: String) {
    PC_HORUS("PC · HORUS on Node Beta"),
    PHONE_HORUS("Phone · HORUS in Termux"),
    PHONE_OLLAMA("Phone · Ollama in Termux"),
    NONE("No local model reachable");

    val leavesPhone: Boolean get() = this == PC_HORUS

    companion object {
        fun from(hasEndpoint: Boolean, targetIsBeta: Boolean, useDirectLocalOllama: Boolean): WorkstationAiRoute = when {
            hasEndpoint && targetIsBeta -> PC_HORUS
            hasEndpoint -> PHONE_HORUS
            useDirectLocalOllama -> PHONE_OLLAMA
            else -> NONE
        }
    }
}

/** One request, frozen at the moment it was asked, so the answer can be checked against the file later. */
data class WorkstationAiRequest(
    val action: WorkstationAiAction,
    val role: WorkstationAiRole,
    val filePath: String,
    val language: String,
    val prompt: String,
    val sourceText: String,
    val selectionStart: Int,
    val selectionEnd: Int,
    val context: String,
    val truncated: Boolean,
) {
    val usesSelection: Boolean get() = selectionEnd > selectionStart

    val systemPrompt: String
        get() {
            val format = when (action.output) {
                WorkstationAiOutput.PROSE ->
                    "Use plain text and short lists. Do not invent results, test runs, numbers or citations."
                WorkstationAiOutput.CODE -> "Output only the code, with no preamble and no markdown fences."
                WorkstationAiOutput.QASM -> "Output only the OpenQASM program, with no preamble and no markdown fences."
            }
            return "${role.duty} ${action.instruction} $format"
        }

    val userPrompt: String
        get() = buildString {
            append("File: ").append(filePath).append(" (").append(language).append(")\n")
            if (usesSelection) {
                val firstLine = lineOf(sourceText, selectionStart)
                val lastLine = lineOf(sourceText, (selectionEnd - 1).coerceAtLeast(selectionStart))
                append(if (firstLine == lastLine) "Selected line $firstLine" else "Selected lines $firstLine-$lastLine")
            } else {
                append("Whole file")
            }
            if (truncated) append(", first ${WorkstationAiPlanner.MAX_CONTEXT_CHARS} characters only")
            append("\n---\n").append(context).append("\n---")
            val extra = prompt.trim()
            if (extra.isNotEmpty()) {
                val heading = when (action) {
                    WorkstationAiAction.FIX -> "Problem"
                    WorkstationAiAction.ASK -> "Question"
                    else -> "Extra instructions"
                }
                append("\n").append(heading).append(":\n").append(extra)
            }
        }

    companion object {
        fun lineOf(text: String, offset: Int): Int {
            val end = offset.coerceIn(0, text.length)
            var line = 1
            for (i in 0 until end) if (text[i] == '\n') line++
            return line
        }
    }
}

sealed interface WorkstationAiPlan {
    data class Ready(val request: WorkstationAiRequest) : WorkstationAiPlan
    data class Blocked(val reason: String) : WorkstationAiPlan
}

object WorkstationAiPlanner {
    /** Small local models on 12 GB of VRAM do better with a focused context than with a whole repository. */
    const val MAX_CONTEXT_CHARS = 6000

    fun plan(
        action: WorkstationAiAction,
        role: WorkstationAiRole,
        filePath: String,
        language: String,
        buffer: String,
        selectionStart: Int,
        selectionEnd: Int,
        prompt: String,
    ): WorkstationAiPlan {
        if (action.needsPrompt && prompt.isBlank()) {
            return WorkstationAiPlan.Blocked(
                if (action == WorkstationAiAction.FIX) "Paste the error or describe the problem in the box first."
                else "Type your question in the box first."
            )
        }
        val start = minOf(selectionStart, selectionEnd).coerceIn(0, buffer.length)
        val end = maxOf(selectionStart, selectionEnd).coerceIn(start, buffer.length)
        val raw = if (end > start) buffer.substring(start, end) else buffer
        if (raw.isBlank() && prompt.isBlank()) {
            return WorkstationAiPlan.Blocked("The file is empty. Type what you want in the box first.")
        }
        val truncated = raw.length > MAX_CONTEXT_CHARS
        return WorkstationAiPlan.Ready(
            WorkstationAiRequest(
                action = action,
                role = role,
                filePath = filePath,
                language = language,
                prompt = prompt,
                sourceText = buffer,
                selectionStart = start,
                selectionEnd = end,
                context = if (truncated) raw.take(MAX_CONTEXT_CHARS) else raw,
                truncated = truncated,
            )
        )
    }
}

data class WorkstationAiResult(
    val request: WorkstationAiRequest,
    val text: String,
    val note: String?,
    val route: WorkstationAiRoute,
)

/** An edited buffer and where the cursor goes. */
data class WorkstationBufferEdit(val text: String, val cursor: Int)

object WorkstationAiResults {
    private val THINK_BLOCK = Regex("<think>[\\s\\S]*?</think>", RegexOption.IGNORE_CASE)

    /** Drops reasoning blocks (qwen3 and similar), then markdown fences around code and circuits. */
    fun clean(action: WorkstationAiAction, raw: String): String {
        val withoutThinking = raw.replace(THINK_BLOCK, "").trim()
        return when (action.output) {
            WorkstationAiOutput.PROSE -> withoutThinking
            WorkstationAiOutput.CODE, WorkstationAiOutput.QASM -> GeneratedResultTools.stripCodeFences(withoutThinking)
        }
    }

    fun note(action: WorkstationAiAction, cleaned: String, truncated: Boolean): String? {
        val base = when (action.output) {
            WorkstationAiOutput.PROSE -> null
            WorkstationAiOutput.CODE -> "Generated code, not run or tested."
            WorkstationAiOutput.QASM -> QasmStructureCheck.check(cleaned).summary()
        }
        val cut = if (truncated) "The model saw only the first ${WorkstationAiPlanner.MAX_CONTEXT_CHARS} characters." else null
        return listOfNotNull(base, cut).joinToString(" ").ifBlank { null }
    }

    /** Code and circuits can go into the editor. Prose stays in the card. */
    fun canEditBuffer(action: WorkstationAiAction): Boolean = action.output != WorkstationAiOutput.PROSE

    /** Tests and circuits belong in a file of their own rather than over the source. */
    fun prefersNewFile(action: WorkstationAiAction): Boolean =
        action == WorkstationAiAction.TESTS || action == WorkstationAiAction.QASM

    /** Replace and Insert below work only on the text the model saw. Any later edit makes the answer stale. */
    fun isStale(request: WorkstationAiRequest, currentText: String): Boolean = currentText != request.sourceText

    fun replaceLabel(request: WorkstationAiRequest): String =
        if (request.usesSelection) "Replace selection" else "Replace file"

    /** Replaces the selection, or the whole file when nothing was selected. Null when stale. */
    fun replace(request: WorkstationAiRequest, currentText: String, result: String): WorkstationBufferEdit? {
        if (isStale(request, currentText)) return null
        return if (request.usesSelection) {
            val updated = currentText.substring(0, request.selectionStart) + result + currentText.substring(request.selectionEnd)
            WorkstationBufferEdit(updated, request.selectionStart + result.length)
        } else {
            WorkstationBufferEdit(result, result.length)
        }
    }

    /** Inserts the result on new lines after the selection's last line (or the end of the file). Null when stale. */
    fun insertBelow(request: WorkstationAiRequest, currentText: String, result: String): WorkstationBufferEdit? {
        if (isStale(request, currentText)) return null
        val anchor = if (request.usesSelection) request.selectionEnd else currentText.length
        val lineEnd = currentText.indexOf('\n', anchor.coerceIn(0, currentText.length)).let { if (it < 0) currentText.length else it }
        val block = "\n" + result.trimEnd('\n')
        val updated = currentText.substring(0, lineEnd) + block + currentText.substring(lineEnd)
        return WorkstationBufferEdit(updated, lineEnd + block.length)
    }

    /** A path for opening the result as a new buffer, never one that already exists. */
    fun newFilePath(request: WorkstationAiRequest, existingPaths: Collection<String>): String {
        val path = request.filePath
        val dir = path.substringBeforeLast('/', "")
        val name = path.substringAfterLast('/')
        val stem = name.substringBeforeLast('.', name).ifBlank { "buffer" }
        val ext = name.substringAfterLast('.', "").ifBlank { "txt" }
        val base = when (request.action) {
            WorkstationAiAction.TESTS -> when (ext) {
                "py" -> "tests/test_${stem.removePrefix("test_")}.py"
                "rs" -> "tests/${stem}_test.rs"
                "ts", "tsx", "js", "jsx" -> (if (dir.isEmpty()) "" else "$dir/") + "$stem.test.$ext"
                else -> "tests/${stem}_test.$ext"
            }
            WorkstationAiAction.QASM -> "circuits/$stem.qasm"
            else -> (if (dir.isEmpty()) "" else "$dir/") + "${stem}_ai.$ext"
        }
        if (base !in existingPaths) return base
        val baseStem = base.substringBeforeLast('.')
        val baseExt = base.substringAfterLast('.')
        var n = 2
        while ("$baseStem-$n.$baseExt" in existingPaths) n++
        return "$baseStem-$n.$baseExt"
    }
}
