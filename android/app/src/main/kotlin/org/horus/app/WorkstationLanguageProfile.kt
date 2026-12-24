package org.horus.app

import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue

/**
 * Workstation representation of the 7 NEXUS-IME-001 Developer Profiles.
 * Synchronizes seamlessly with active file extensions and never auto-appends submission newlines.
 */
enum class WorkstationNexusProfile(
    val id: String,
    val label: String,
    val shortChip: String,
    val extensions: Set<String>,
    val primaryTokens: List<String>,
    val snippetTemplate: String,
) {
    PYTHON(
        id = "python",
        label = "Python",
        shortChip = "Python",
        extensions = setOf("py", "pyi"),
        primaryTokens = listOf("    ", "def ", "self", "->", ":", "async ", "await ", "pytest -q"),
        snippetTemplate = "def validate_ast(source: str) -> bool:\n    return len(source.strip()) > 0",
    ),
    RUST(
        id = "rust",
        label = "Rust",
        shortChip = "Rust",
        extensions = setOf("rs", "toml"),
        primaryTokens = listOf("fn ", "let mut ", "&mut ", "impl ", "match ", "::", "->", "Result<T, E>"),
        snippetTemplate = "pub fn verify_receipt(digest: &str) -> Result<bool, HorusError> { Ok(!digest.is_empty()) }",
    ),
    TYPESCRIPT(
        id = "typescript",
        label = "TypeScript",
        shortChip = "TS",
        extensions = setOf("ts", "tsx", "js", "jsx"),
        primaryTokens = listOf("const ", "async ", "=>", "interface ", "===", "?.", "??", "export "),
        snippetTemplate = "export const verifySession = async (id: string): Promise<boolean> => id.length > 0;",
    ),
    BASH(
        id = "bash",
        label = "Bash",
        shortChip = "Bash",
        extensions = setOf("sh", "bash"),
        primaryTokens = listOf(" | ", " && ", "2>&1", "\${}", "set -euo pipefail", "horus status", "./gradlew test"),
        snippetTemplate = "horus status --json | jq '.verified'",
    ),
    POWERSHELL(
        id = "powershell",
        label = "PowerShell",
        shortChip = "PS1",
        extensions = setOf("ps1", "psm1"),
        primaryTokens = listOf("\$_", "\$env:", " | ", "Where-Object ", "@{}", "-ErrorAction Stop"),
        snippetTemplate = "Get-ChildItem -Filter *.dna | Select-Object Name, Length",
    ),
    QUANTUM(
        id = "quantum",
        label = "Quantum QASM3",
        shortChip = "Quantum",
        extensions = setOf("qasm", "qasm3"),
        primaryTokens = listOf("OPENQASM 3.0;", "qubit[5] q;", "h q[0];", "cx q[0], q[1];", "ccx ", "measure ", "|ψ⟩"),
        snippetTemplate = "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0], q[1];\nc = measure q;",
    ),
    DNALANG(
        id = "dnalang",
        label = "dna::}{::lang",
        shortChip = "DNA::}{::",
        extensions = setOf("dna", "dnalang"),
        primaryTokens = listOf("dna::}{::lang", "::}{::", "organism ", "gene ", "helix ", "bond ", "toffoli ", "cleave "),
        snippetTemplate = "gene zcheck() on d, a {\n  helix a;\n  cz d, a;\n  helix a;\n}",
    );

    companion object {
        fun inferFromFileName(fileName: String?): WorkstationNexusProfile? {
            val ext = fileName?.substringAfterLast('.', "")?.trim()?.lowercase().orEmpty()
            if (ext.isEmpty()) return null
            return entries.firstOrNull { ext in it.extensions }
        }
    }
}

object NexusBufferEditOps {
    fun insertLiteral(current: TextFieldValue, literal: String): TextFieldValue {
        val clean = literal.trimEnd('\r', '\n')
        val text = current.text
        val start = current.selection.min.coerceIn(0, text.length)
        val end = current.selection.max.coerceIn(start, text.length)
        val updated = buildString(text.length + clean.length) {
            append(text, 0, start)
            append(clean)
            append(text, end, text.length)
        }
        val nextCursor = (start + clean.length).coerceIn(0, updated.length)
        return current.copy(text = updated, selection = TextRange(nextCursor))
    }

    fun insertSymmetricPair(current: TextFieldValue, open: String, close: String): TextFieldValue {
        val text = current.text
        val start = current.selection.min.coerceIn(0, text.length)
        val end = current.selection.max.coerceIn(start, text.length)
        val selected = text.substring(start, end)
        val insertion = open + selected + close
        val updated = buildString(text.length + insertion.length) {
            append(text, 0, start)
            append(insertion)
            append(text, end, text.length)
        }
        val cursorInside = (start + open.length + selected.length).coerceIn(0, updated.length)
        return current.copy(text = updated, selection = TextRange(cursorInside))
    }

    fun backspace(current: TextFieldValue): TextFieldValue {
        val text = current.text
        if (text.isEmpty()) return current
        val start = current.selection.min.coerceIn(0, text.length)
        val end = current.selection.max.coerceIn(start, text.length)
        return if (end > start) {
            val updated = text.removeRange(start, end)
            current.copy(text = updated, selection = TextRange(start))
        } else if (start > 0) {
            val updated = text.removeRange(start - 1, start)
            current.copy(text = updated, selection = TextRange(start - 1))
        } else {
            current
        }
    }

    fun moveCursor(current: TextFieldValue, delta: Int): TextFieldValue {
        val next = (current.selection.end + delta).coerceIn(0, current.text.length)
        return current.copy(selection = TextRange(next))
    }

    fun moveHomeOrEnd(current: TextFieldValue, toHome: Boolean): TextFieldValue {
        val text = current.text
        val pos = current.selection.end.coerceIn(0, text.length)
        return if (toHome) {
            val lineStart = text.lastIndexOf('\n', (pos - 1).coerceAtLeast(0)).let { if (it < 0) 0 else it + 1 }
            current.copy(selection = TextRange(lineStart))
        } else {
            val lineEnd = text.indexOf('\n', pos).let { if (it < 0) text.length else it }
            current.copy(selection = TextRange(lineEnd))
        }
    }
}
