package org.osiris.android.keyboard.layers

import kotlinx.serialization.Serializable
import org.osiris.android.governance.ClaimsFirewallSys024
import org.osiris.android.governance.ProvenanceClass
import org.osiris.android.sdk.CapabilityCryptoSigner

// ---------------------------------------------------------------------------
// 1. ABC Layer: Offline SYS-024 Claims Lens & Grounded Outreach Filter
// ---------------------------------------------------------------------------

@Serializable
data class ClaimsLensWarning(
    val code: String,
    val excerpt: String,
    val message: String
)

@Serializable
data class ClaimsLensScan(
    val isClean: Boolean,
    val warnings: List<ClaimsLensWarning>
) {
    fun ribbonSummaryOrNull(): String? {
        if (isClean || warnings.isEmpty()) return null
        val first = warnings.first().message
        return if (warnings.size == 1) {
            "⚠ Claims Lens: $first"
        } else {
            "⚠ Claims Lens (${warnings.size}): $first"
        }
    }
}

object ClaimsLensSys024 {
    private val UNGROUNDED_ADVANTAGE_PATTERNS: List<Triple<Regex, String, String>> = listOf(
        Triple(
            Regex("""(?i)\bquantum\s+advantage\b"""),
            "UNGROUNDED_ADVANTAGE",
            "Unsupported 'quantum advantage' claim (out of scope per grounding corpus)"
        ),
        Triple(
            Regex("""(?i)\bquantum\s+supremacy\b"""),
            "UNGROUNDED_SUPREMACY",
            "Unsupported 'quantum supremacy' claim (out of scope per grounding corpus)"
        ),
        Triple(
            Regex("""(?i)\bexponential\s+quantum\s+speedup\b"""),
            "UNGROUNDED_SPEEDUP",
            "Unverified exponential speedup claim"
        ),
        Triple(
            Regex("""(?i)\bhardware[_\s-]*attested\b.*\b(?:simulator|statevector|offline)\b"""),
            "PROVENANCE_SUBSTITUTION",
            "Simulator/offline run cannot claim HARDWARE_ATTESTED (SYS-024)"
        )
    )

    fun scanLiveDraft(text: String): ClaimsLensScan {
        if (text.isBlank()) return ClaimsLensScan(isClean = true, warnings = emptyList())
        val warnings = mutableListOf<ClaimsLensWarning>()

        val sys024 = ClaimsFirewallSys024.evaluate(
            content = text,
            declaredProvenance = ProvenanceClass.SIMULATED
        )
        for (v in sys024.violations) {
            warnings += ClaimsLensWarning(
                code = "SYS-024",
                excerpt = v.substringBefore(" (SYS-024)"),
                message = v
            )
        }

        for ((rx, code, msg) in UNGROUNDED_ADVANTAGE_PATTERNS) {
            val m = rx.find(text)
            if (m != null) {
                warnings += ClaimsLensWarning(
                    code = code,
                    excerpt = m.value,
                    message = msg
                )
            }
        }

        return ClaimsLensScan(isClean = warnings.isEmpty(), warnings = warnings)
    }

    /**
     * Drops any sentence containing a refuted SYS-024 constant or unbacked advantage claim
     * and returns `(cleanText, droppedClaims)` so Grounded Enhance always lists what was dropped.
     */
    fun filterGroundedSentences(draft: String): Pair<String, List<String>> {
        if (draft.isBlank()) return "" to emptyList()
        val segments = draft
            .split(Regex("""(?<=[.!?])\s+|\n+"""))
            .map { it.trim() }
            .filter { it.isNotEmpty() }

        val kept = mutableListOf<String>()
        val dropped = mutableListOf<String>()

        for (seg in segments) {
            val scan = scanLiveDraft(seg)
            if (scan.isClean) {
                kept += seg
            } else {
                val reasons = scan.warnings.joinToString("; ") { it.message }
                dropped += "$seg [$reasons]"
            }
        }
        return kept.joinToString(" ") to dropped
    }
}

// ---------------------------------------------------------------------------
// 2. TERM Layer: OSIRIS REPL Command Palette (Literal Text, Zero Auto-Exec)
// ---------------------------------------------------------------------------

@Serializable
data class ReplCommandSpec(
    val chipLabel: String,
    val literalInsert: String,
    val summary: String,
    val isReadOnly: Boolean
)

object TermReplCommandPalette {
    val COMMANDS: List<ReplCommandSpec> = listOf(
        ReplCommandSpec("/status", "/status", "Dual-substrate Alpha/Beta health & model tags", isReadOnly = true),
        ReplCommandSpec("/ledger", "/ledger", "Verify SHA-256 JSONL ledger chain integrity", isReadOnly = true),
        ReplCommandSpec("/runs", "/runs", "List recent verified simulation & benchmark runs", isReadOnly = true),
        ReplCommandSpec("/check", "/check", "Run read-only SYS-024/SYS-025 workspace preflight", isReadOnly = true),
        ReplCommandSpec("/sync", "/sync", "Inspect osiris.sync.v1 pinned node identity & transport", isReadOnly = true),
        ReplCommandSpec("/diff", "/diff", "Summarize modified files across OSIRIS repositories", isReadOnly = true),
        ReplCommandSpec("osiris arch", "osiris architecture --no-probe", "Render offline L0-L8 Architecture Cartographer summary", isReadOnly = true)
    )

    const val TERMUX_EXTRA_KEYS_HINT: String =
        "echo \"extra-keys = []\" >> ~/.termux/termux.properties && termux-reload-settings"
}

// ---------------------------------------------------------------------------
// 3. CODE Layer: Host-Aware `dna::}{::lang` Literal Escaper (Hard Invariant I12)
// ---------------------------------------------------------------------------

@Serializable
enum class HostEscapeContext(val shortLabel: String) {
    RAW_LITERAL("Raw"),
    JSX_EXPRESSION("JSX"),
    PYTHON_FSTRING("Py f\"\""),
    QUOTED_YAML("YAML"),
    POSIX_SHELL("Shell"),
    MARKDOWN_INLINE("MD")
}

object DnaLangContextEscaper {
    const val CANONICAL_LITERAL = "dna::}{::lang"

    fun formatForHost(context: HostEscapeContext): String = when (context) {
        HostEscapeContext.RAW_LITERAL -> CANONICAL_LITERAL
        HostEscapeContext.JSX_EXPRESSION -> "{\"dna::}{::lang\"}"
        HostEscapeContext.PYTHON_FSTRING -> "dna::}}{{::lang"
        HostEscapeContext.QUOTED_YAML -> "\"dna::}{::lang\""
        HostEscapeContext.POSIX_SHELL -> "'dna::}{::lang'"
        HostEscapeContext.MARKDOWN_INLINE -> "`dna::}{::lang`"
    }

    fun inferContext(textBeforeCursor: String, hostPackageName: String = ""): HostEscapeContext {
        val pkg = hostPackageName.lowercase()
        if (pkg.contains("termux") || pkg.contains("ssh")) {
            return HostEscapeContext.POSIX_SHELL
        }
        val tail = textBeforeCursor.takeLast(120)
        val lastLine = tail.substringAfterLast('\n')
        return when {
            Regex("""\bf["'][^"']*$""").containsMatchIn(lastLine) -> HostEscapeContext.PYTHON_FSTRING
            Regex("""<[A-Za-z][A-Za-z0-9.]*[^>]*>[^<]*$""").containsMatchIn(tail) -> HostEscapeContext.JSX_EXPRESSION
            Regex("""^\s*[A-Za-z0-9_-]+\s*:\s*$""").containsMatchIn(lastLine) -> HostEscapeContext.QUOTED_YAML
            else -> HostEscapeContext.RAW_LITERAL
        }
    }
}

// ---------------------------------------------------------------------------
// 4. QASM Layer: Fail-Closed OpenQASM 3 Gate Linter (Hard Invariant I15)
// ---------------------------------------------------------------------------

@Serializable
data class QasmLintDiagnostic(
    val line: Int,
    val token: String,
    val message: String
)

@Serializable
data class QasmLintReport(
    val ok: Boolean,
    val declaredQubits: Int,
    val gateCount: Int,
    val diagnostics: List<QasmLintDiagnostic>
) {
    fun summaryBadge(): String =
        if (ok) {
            "✓ QASM OK ($declaredQubits qubits, $gateCount ops)"
        } else {
            val first = diagnostics.first()
            "✕ QASM L${first.line}: ${first.message}"
        }
}

object FailClosedQasm3Linter {
    val STANDARD_GATES: Set<String> = setOf(
        "id", "p", "x", "y", "z", "h", "s", "sdg", "t", "tdg",
        "rx", "ry", "rz", "sx", "sxdg",
        "cx", "cy", "cz", "cp", "crx", "cry", "crz", "ch", "swap",
        "ccx", "cswap", "cu", "cx", "phase", "cphase",
        "u", "u1", "u2", "u3",
        "rxx", "ryy", "rzz", "rzx", "ecr", "iswap", "dcx",
        "reset", "barrier", "delay"
    )

    private val QUBIT_DECL_V3 = Regex("""^qubit\s*\[\s*(\d+)\s*\]\s*([A-Za-z_][A-Za-z0-9_]*)\s*;$""")
    private val QUBIT_SINGLE_V3 = Regex("""^qubit\s+([A-Za-z_][A-Za-z0-9_]*)\s*;$""")
    private val QREG_DECL_V2 = Regex("""^qreg\s+([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*(\d+)\s*\]\s*;$""")
    private val BIT_DECL_V3 = Regex("""^bit(?:\s*\[\s*\d+\s*\])?\s+[A-Za-z_][A-Za-z0-9_]*\s*;$""")
    private val CREG_DECL_V2 = Regex("""^creg\s+[A-Za-z_][A-Za-z0-9_]*\s*\[\s*\d+\s*\]\s*;$""")
    private val HEADER_RE = Regex("""^OPENQASM\s+[23](?:\.\d+)?\s*;$""", RegexOption.IGNORE_CASE)
    private val INCLUDE_RE = Regex("""^include\s+"[^"]+"\s*;$""")
    private val USER_GATE_HEADER = Regex("""^gate\s+([A-Za-z_][A-Za-z0-9_]*)\b""")
    private val MEASURE_V3_ASSIGN = Regex("""^[A-Za-z_][A-Za-z0-9_]*(?:\[\d+\])?\s*=\s*measure\s+(.+);$""")
    private val MEASURE_STMT = Regex("""^measure\s+([^;]+?)(?:\s*->\s*[^;]+)?\s*;$""")
    private val GATE_CALL_RE = Regex("""^([A-Za-z_][A-Za-z0-9_]*)(?:\s*\(([^)]*)\))?\s+([^;]+)\s*;$""")
    private val INDEXED_ARG_RE = Regex("""^([A-Za-z_][A-Za-z0-9_]*)(?:\[\s*(\d+)\s*\])?$""")

    fun lint(source: String): QasmLintReport {
        if (source.isBlank()) {
            return QasmLintReport(
                ok = false,
                declaredQubits = 0,
                gateCount = 0,
                diagnostics = listOf(QasmLintDiagnostic(1, "", "Empty QASM source"))
            )
        }

        val diagnostics = mutableListOf<QasmLintDiagnostic>()
        val qubitRegisters = LinkedHashMap<String, Int>()
        val userDefinedGates = mutableSetOf<String>()
        var insideGateBlockDepth = 0
        var gateCount = 0

        val strippedBlockComments = source.replace(Regex("""/\*[\s\S]*?\*/"""), "")
        val lines = strippedBlockComments.lines()

        for ((idx, rawLine) in lines.withIndex()) {
            val lineNum = idx + 1
            val clean = rawLine.substringBefore("//").trim()
            if (clean.isEmpty()) continue

            if (insideGateBlockDepth > 0) {
                insideGateBlockDepth += clean.count { it == '{' } - clean.count { it == '}' }
                if (insideGateBlockDepth < 0) insideGateBlockDepth = 0
                continue
            }

            val gateDefMatch = USER_GATE_HEADER.find(clean)
            if (gateDefMatch != null) {
                userDefinedGates += gateDefMatch.groupValues[1].lowercase()
                val delta = clean.count { it == '{' } - clean.count { it == '}' }
                insideGateBlockDepth = if (clean.contains("{")) delta.coerceAtLeast(0) else 1
                continue
            }

            if (HEADER_RE.matches(clean) || INCLUDE_RE.matches(clean) ||
                BIT_DECL_V3.matches(clean) || CREG_DECL_V2.matches(clean)
            ) {
                continue
            }

            QUBIT_DECL_V3.matchEntire(clean)?.let { m ->
                val count = m.groupValues[1].toIntOrNull() ?: 0
                val name = m.groupValues[2]
                if (count <= 0) {
                    diagnostics += QasmLintDiagnostic(lineNum, clean, "Qubit array '$name' size must be >= 1")
                } else {
                    qubitRegisters[name] = count
                }
                continue
            }

            QUBIT_SINGLE_V3.matchEntire(clean)?.let { m ->
                qubitRegisters[m.groupValues[1]] = 1
                continue
            }

            QREG_DECL_V2.matchEntire(clean)?.let { m ->
                val name = m.groupValues[1]
                val count = m.groupValues[2].toIntOrNull() ?: 0
                if (count <= 0) {
                    diagnostics += QasmLintDiagnostic(lineNum, clean, "qreg '$name' size must be >= 1")
                } else {
                    qubitRegisters[name] = count
                }
                continue
            }

            val measureTarget = MEASURE_V3_ASSIGN.matchEntire(clean)?.groupValues?.get(1)
                ?: MEASURE_STMT.matchEntire(clean)?.groupValues?.get(1)
            if (measureTarget != null) {
                validateQubitArgList(measureTarget, qubitRegisters, lineNum, diagnostics)
                gateCount++
                continue
            }

            if (!clean.endsWith(";")) {
                diagnostics += QasmLintDiagnostic(
                    line = lineNum,
                    token = clean.take(32),
                    message = "Missing ';' or unsupported OpenQASM statement (fail-closed I15)"
                )
                continue
            }

            val callMatch = GATE_CALL_RE.matchEntire(clean)
            if (callMatch == null) {
                diagnostics += QasmLintDiagnostic(
                    line = lineNum,
                    token = clean.take(32),
                    message = "Unrecognized OpenQASM instruction '${clean.take(24)}' (fail-closed I15)"
                )
                continue
            }

            val gateNameRaw = callMatch.groupValues[1]
            val gateLower = gateNameRaw.lowercase()
            val isAllowed = gateLower in STANDARD_GATES ||
                gateNameRaw == "CX" ||
                gateLower in userDefinedGates
            if (!isAllowed) {
                diagnostics += QasmLintDiagnostic(
                    line = lineNum,
                    token = gateNameRaw,
                    message = "Unknown gate '$gateNameRaw' rejected fail-closed (I15)"
                )
                continue
            }

            val argsRaw = callMatch.groupValues[3]
            validateQubitArgList(argsRaw, qubitRegisters, lineNum, diagnostics)
            gateCount++
        }

        val totalQubits = qubitRegisters.values.sum()
        if (totalQubits == 0 && diagnostics.isEmpty()) {
            diagnostics += QasmLintDiagnostic(1, "", "No qubit register declared before gate operations")
        }

        return QasmLintReport(
            ok = diagnostics.isEmpty(),
            declaredQubits = totalQubits,
            gateCount = gateCount,
            diagnostics = diagnostics
        )
    }

    private fun validateQubitArgList(
        argsRaw: String,
        registers: Map<String, Int>,
        lineNum: Int,
        diagnostics: MutableList<QasmLintDiagnostic>
    ) {
        if (registers.isEmpty()) return
        for (rawArg in argsRaw.split(",")) {
            val arg = rawArg.trim()
            if (arg.isEmpty()) continue
            val m = INDEXED_ARG_RE.matchEntire(arg)
            if (m == null) {
                diagnostics += QasmLintDiagnostic(lineNum, arg, "Malformed qubit operand '$arg'")
                continue
            }
            val regName = m.groupValues[1]
            val idxStr = m.groupValues[2]
            val size = registers[regName]
            if (size == null) {
                diagnostics += QasmLintDiagnostic(lineNum, regName, "Undeclared qubit register '$regName'")
                continue
            }
            if (idxStr.isNotEmpty()) {
                val idx = idxStr.toIntOrNull() ?: -1
                if (idx < 0 || idx >= size) {
                    diagnostics += QasmLintDiagnostic(
                        lineNum,
                        arg,
                        "Qubit index $arg out of range (0 until $size)"
                    )
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// 5. OPS Layer: Token-Shaped Secret Fingerprint Formatter (NEXUS Invariant 8)
// ---------------------------------------------------------------------------

@Serializable
data class SecretClipFingerprint(
    val kind: String,
    val byteLength: Int,
    val sha256Prefix10: String,
    val capturedAtEpochMs: Long
) {
    fun displayBadge(): String = "$kind · len=$byteLength · sha256:$sha256Prefix10"
}

object SecretFingerprintFormatter {
    private val TOKEN_PATTERNS: List<Pair<String, Regex>> = listOf(
        "PRIVATE_KEY" to Regex("""-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"""),
        "SUPABASE_SECRET" to Regex("""\bsb_secret_[A-Za-z0-9_-]{12,}"""),
        "SUPABASE_PAT" to Regex("""\bsbp_[A-Za-z0-9]{16,}"""),
        "OPENAI_KEY" to Regex("""\bsk-[A-Za-z0-9_-]{16,}"""),
        "GITHUB_TOKEN" to Regex("""\bgh[pousr]_[A-Za-z0-9]{20,}"""),
        "GITHUB_PAT" to Regex("""\bgithub_pat_[A-Za-z0-9_]{20,}"""),
        "VERCEL_TOKEN" to Regex("""\bvcp_[A-Za-z0-9_-]{16,}"""),
        "JWT_BEARER" to Regex("""\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}"""),
        "POSTGRES_URI" to Regex("""\bpostgres(?:ql)?://[^\s]+""")
    )

    fun fingerprintIfSecret(text: String, nowEpochMs: Long = System.currentTimeMillis()): SecretClipFingerprint? {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) return null
        val matchedKind = TOKEN_PATTERNS.firstOrNull { (_, rx) -> rx.containsMatchIn(trimmed) }?.first
            ?: return null
        val bytes = trimmed.toByteArray(Charsets.UTF_8)
        val sha10 = CapabilityCryptoSigner.sha256Hex(trimmed).take(10)
        return SecretClipFingerprint(
            kind = matchedKind,
            byteLength = bytes.size,
            sha256Prefix10 = sha10,
            capturedAtEpochMs = nowEpochMs
        )
    }
}
