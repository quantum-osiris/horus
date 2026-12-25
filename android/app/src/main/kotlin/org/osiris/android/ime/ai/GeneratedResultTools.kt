package org.osiris.android.ime.ai

/**
 * Clean-up and a structural look at what an AI action returned, before it is shown for review.
 * Pure Kotlin, JVM unit-testable. Nothing here compiles, runs or simulates the result.
 */
object GeneratedResultTools {

    private val FENCE = Regex("```[^\\n`]*\\n(.*?)\\n?```", RegexOption.DOT_MATCHES_ALL)

    /** The first fenced block's body when the model wrapped its answer in ``` fences; otherwise the text. */
    fun stripCodeFences(text: String): String {
        val trimmed = text.trim()
        val match = FENCE.find(trimmed) ?: return trimmed
        return match.groupValues[1].trimEnd()
    }

    /** What goes into the review card: code and circuits lose markdown fences, prose is trimmed. */
    fun cleanForReview(action: AiAction, text: String): String = when (action.output) {
        AiOutputKind.PROSE -> text.trim()
        AiOutputKind.CODE, AiOutputKind.QASM -> stripCodeFences(text)
    }

    /** One line for the review card, or null when the action has nothing to check. */
    fun reviewNote(action: AiAction, cleaned: String): String? = when (action.output) {
        AiOutputKind.PROSE -> null
        AiOutputKind.CODE -> "Generated code, not run or tested."
        AiOutputKind.QASM -> QasmStructureCheck.check(cleaned).summary()
    }
}

/** Counts and problems found by reading an OpenQASM program's text. */
data class QasmReport(
    val version: String?,
    val qubits: Int,
    val bits: Int,
    val measurements: Int,
    val gatesUsed: Set<String>,
    val unknownGates: Set<String>
) {
    val problems: List<String>
        get() = buildList {
            if (version == null) add("no OPENQASM header")
            if (qubits == 0) add("no qubits declared")
            if (measurements == 0) add("no measurement")
            if (unknownGates.isNotEmpty()) add("unknown gates: ${unknownGates.sorted().joinToString(", ")}")
        }

    /** Says plainly that this is a reading of the text, not a compile or simulation. */
    fun summary(): String {
        val head = "Structure check only, not compiled or simulated"
        return if (problems.isEmpty()) {
            "$head: OpenQASM $version, $qubits qubit${if (qubits == 1) "" else "s"}, " +
                "$measurements measurement${if (measurements == 1) "" else "s"}."
        } else {
            "$head. Problems: ${problems.joinToString("; ")}."
        }
    }
}

/**
 * Reads OpenQASM 2 or 3 text for the things a reviewer checks first: the header, declared
 * registers, measurements, and gate names outside the standard library.
 */
object QasmStructureCheck {

    val STANDARD_GATES: Set<String> = setOf(
        "h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "id", "u", "u1", "u2", "u3", "p", "phase",
        "rx", "ry", "rz", "cx", "cnot", "cy", "cz", "ch", "cp", "crx", "cry", "crz", "cu", "swap",
        "ccx", "cswap", "rxx", "ryy", "rzz", "U", "CX", "gphase"
    )

    /** Statements that are not gate applications. */
    private val KEYWORDS: Set<String> = setOf(
        "OPENQASM", "include", "qubit", "bit", "qreg", "creg", "measure", "reset", "barrier",
        "gate", "def", "if", "else", "for", "while", "let", "const", "input", "output", "return",
        "int", "uint", "float", "angle", "bool", "complex", "duration", "stretch", "delay", "box",
        "array", "end", "break", "continue", "ctrl", "inv", "pow", "negctrl", "cal", "defcal"
    )

    private val VERSION = Regex("""^\s*OPENQASM\s+([0-9]+(?:\.[0-9]+)?)\s*;""", RegexOption.MULTILINE)
    private val QUBIT_V3 = Regex("""\bqubit\s*(?:\[\s*(\d+)\s*\])?\s+[A-Za-z_]\w*\s*;""")
    private val QREG_V2 = Regex("""\bqreg\s+[A-Za-z_]\w*\s*\[\s*(\d+)\s*\]\s*;""")
    private val BIT_V3 = Regex("""\bbit\s*(?:\[\s*(\d+)\s*\])?\s+[A-Za-z_]\w*\s*(?:=|;)""")
    private val CREG_V2 = Regex("""\bcreg\s+[A-Za-z_]\w*\s*\[\s*(\d+)\s*\]\s*;""")
    private val MEASURE = Regex("""\bmeasure\b""")
    private val GATE_DEF = Regex("""\bgate\s+([A-Za-z_]\w*)""")
    private val STATEMENT_HEAD = Regex("""^\s*([A-Za-z_]\w*)""")

    fun check(program: String): QasmReport {
        val code = stripComments(program)
        val version = VERSION.find(code)?.groupValues?.get(1)
        val qubits = QUBIT_V3.findAll(code).sumOf { it.groupValues[1].ifEmpty { "1" }.toInt() } +
            QREG_V2.findAll(code).sumOf { it.groupValues[1].toInt() }
        val bits = BIT_V3.findAll(code).sumOf { it.groupValues[1].ifEmpty { "1" }.toInt() } +
            CREG_V2.findAll(code).sumOf { it.groupValues[1].toInt() }
        val measurements = MEASURE.findAll(code).count()
        val defined = GATE_DEF.findAll(code).map { it.groupValues[1] }.toSet()

        val used = mutableSetOf<String>()
        // Braces end statements too, so gate calls inside or after a block are seen.
        code.replace('{', ';').replace('}', ';').split(';').forEach { statement ->
            val head = STATEMENT_HEAD.find(statement)?.groupValues?.get(1) ?: return@forEach
            if (head in KEYWORDS) return@forEach
            // "c[0] = measure q[0]" style assignments are not gate calls.
            if (Regex("""^\s*[A-Za-z_]\w*\s*(\[[^\]]*\])?\s*=""").containsMatchIn(statement)) return@forEach
            used += head
        }
        val unknown = used.filterTo(mutableSetOf()) { it !in STANDARD_GATES && it !in defined }
        return QasmReport(version, qubits, bits, measurements, used, unknown)
    }

    private fun stripComments(text: String): String =
        text.replace(Regex("""/\*.*?\*/""", RegexOption.DOT_MATCHES_ALL), " ")
            .lines()
            .joinToString("\n") { it.substringBefore("//") }
}
