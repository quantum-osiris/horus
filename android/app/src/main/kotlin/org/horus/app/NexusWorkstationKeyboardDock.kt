package org.horus.app

import android.content.Context
import android.view.inputmethod.InputMethodManager
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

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

@Composable
fun NexusWorkstationKeyboardDock(
    postureMode: HorusFoldPostureMode,
    activeProfile: WorkstationNexusProfile,
    onSelectProfile: (WorkstationNexusProfile) -> Unit,
    explicitAiConsent: Boolean,
    onToggleAiConsent: () -> Unit,
    onInsertLiteral: (String) -> Unit,
    onInsertPair: (String, String) -> Unit,
    onBackspace: () -> Unit,
    onMoveCursor: (Int) -> Unit,
    onMoveLineEdge: (Boolean) -> Unit,
    onSuggestAction: (String) -> Unit,
    onExecuteGovernedAction: (String) -> Unit,
    onApprovePendingGate: () -> Unit,
    onVoiceTrigger: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    var oneHandAlignment by rememberSaveable { mutableStateOf("FULL") } // FULL, LEFT, RIGHT
    var showFunctionBar by rememberSaveable { mutableStateOf(true) }
    var showTerminalCodingRow by rememberSaveable { mutableStateOf(true) }
    var ctrlLatched by rememberSaveable { mutableStateOf(false) }

    fun dispatchKeyToken(raw: String) {
        if (ctrlLatched) {
            ctrlLatched = false
            when (raw.lowercase()) {
                "a" -> onMoveLineEdge(true)
                "e" -> onMoveLineEdge(false)
                "c" -> onInsertLiteral("^C")
                "d" -> onInsertLiteral("^D")
                "z" -> onInsertLiteral("^Z")
                "l" -> onInsertLiteral("clear")
                else -> onInsertLiteral("^${raw.uppercase()}")
            }
        } else {
            onInsertLiteral(raw)
        }
    }

    Surface(
        modifier = modifier.fillMaxWidth().testTag("nexus_workstation_dock"),
        shape = RoundedCornerShape(topStart = 18.dp, topEnd = 18.dp),
        color = HorusPalette.BgCard,
        border = BorderStroke(1.dp, HorusPalette.BorderAccent),
    ) {
        Column(
            modifier = Modifier
                .background(
                    Brush.verticalGradient(
                        colors = listOf(
                            HorusPalette.BgElevated.copy(alpha = 0.65f),
                            HorusPalette.BgCard,
                            HorusPalette.BgCanvas,
                        )
                    )
                )
                .padding(horizontal = 10.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            // Quick-Action Toolbar: Posture badge, Terminal Strip toggle, Profile switcher, Consent Guard, System IME picker
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                val deckTitle = when (postureMode) {
                    HorusFoldPostureMode.FOLDED_COMPACT -> "NEXUS | Dev"
                    HorusFoldPostureMode.BOOK_DUAL_PANE -> "NEXUS | Split Dev Keyboard"
                    HorusFoldPostureMode.TABLETOP_CONTROL_DECK -> "NEXUS | Control Keyboard"
                    HorusFoldPostureMode.EXPANDED_WORKSTATION -> "NEXUS | Programmable Keyboard"
                }
                StatusBadge(deckTitle, HorusPalette.AccentCyan, showDot = true)

                if (ctrlLatched) {
                    StatusBadge("CTRL LATCHED", HorusPalette.WarningAmber, showDot = true)
                }

                FilterChip(
                    selected = showTerminalCodingRow,
                    onClick = { showTerminalCodingRow = !showTerminalCodingRow },
                    label = { Text(">_ POSIX", fontSize = 10.5.sp, fontFamily = HorusFonts.Mono) },
                    colors = FilterChipDefaults.filterChipColors(
                        selectedContainerColor = HorusPalette.AccentCyan.copy(alpha = 0.18f),
                        selectedLabelColor = HorusPalette.AccentCyan,
                    ),
                    modifier = Modifier.testTag("nexus_terminal_strip_toggle"),
                )

                for (profile in WorkstationNexusProfile.entries) {
                    FilterChip(
                        selected = activeProfile == profile,
                        onClick = { onSelectProfile(profile) },
                        label = { Text(profile.shortChip, fontSize = 11.sp, fontFamily = HorusFonts.Mono) },
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = HorusPalette.AccentCyan.copy(alpha = 0.2f),
                            selectedLabelColor = HorusPalette.TextPrimary,
                        ),
                        modifier = Modifier.testTag("nexus_profile_${profile.id}"),
                    )
                }

                FilterChip(
                    selected = explicitAiConsent,
                    onClick = onToggleAiConsent,
                    label = {
                        Text(
                            if (explicitAiConsent) "AI Consent: Explicit ✓" else "AI Locked (Offline Only)",
                            fontSize = 10.5.sp,
                            fontFamily = HorusFonts.Body,
                        )
                    },
                    colors = FilterChipDefaults.filterChipColors(
                        selectedContainerColor = HorusPalette.VerifiedGreen.copy(alpha = 0.18f),
                        selectedLabelColor = HorusPalette.VerifiedGreen,
                    ),
                    modifier = Modifier.testTag("nexus_ai_consent_toggle"),
                )

                if (postureMode == HorusFoldPostureMode.FOLDED_COMPACT) {
                    TextButton(
                        onClick = {
                            oneHandAlignment = when (oneHandAlignment) {
                                "FULL" -> "RIGHT"
                                "RIGHT" -> "LEFT"
                                else -> "FULL"
                            }
                        },
                        modifier = Modifier.testTag("nexus_one_handed_toggle"),
                    ) {
                        Text("Hand: $oneHandAlignment", fontSize = 11.sp, fontFamily = HorusFonts.Mono)
                    }
                }

                if (postureMode == HorusFoldPostureMode.EXPANDED_WORKSTATION || postureMode == HorusFoldPostureMode.BOOK_DUAL_PANE) {
                    TextButton(onClick = { showFunctionBar = !showFunctionBar }) {
                        Text(
                            if (showFunctionBar) "Fn F1–F12 ▾" else "Fn F1–F12 ▸",
                            fontSize = 11.sp,
                            fontFamily = HorusFonts.Mono,
                        )
                    }
                }

                TextButton(
                    onClick = {
                        val imm = context.getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
                        imm?.showInputMethodPicker()
                    },
                ) {
                    Text("System IME", fontSize = 11.sp, fontFamily = HorusFonts.Body, color = HorusPalette.TextMuted)
                }
            }

            // High-Density Terminal & Coding Row (Ctrl, Esc, Tab, pipes, flags, redirects, paths, arrows)
            if (showTerminalCodingRow) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState())
                        .testTag("nexus_terminal_coding_row"),
                    horizontalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    NexusKeyButton(
                        label = if (ctrlLatched) "Ctrl ●" else "Ctrl",
                        spokenDesc = "Sticky Control modifier",
                        accent = if (ctrlLatched) HorusPalette.BgCanvas else HorusPalette.WarningAmber,
                        latched = ctrlLatched,
                        modifier = Modifier.testTag("nexus_sticky_ctrl"),
                    ) {
                        ctrlLatched = !ctrlLatched
                    }
                    NexusKeyButton("Esc", "Escape key", HorusPalette.TextSecondary) {
                        ctrlLatched = false
                    }
                    NexusKeyButton("Tab", "Insert 4-space tab", HorusPalette.AccentCyan) {
                        onInsertLiteral("    ")
                    }
                    for ((sym, literal) in listOf(
                        "|" to " | ",
                        "&&" to " && ",
                        "||" to " || ",
                        "--" to "--",
                        "-v" to "-v ",
                        "2>&1" to " 2>&1",
                        "./" to "./",
                        "~/" to "~/",
                        "$()" to "\$()",
                    )) {
                        NexusKeyButton(sym, "Insert $sym", HorusPalette.VerifiedGreen) {
                            onInsertLiteral(literal)
                        }
                    }
                    NexusKeyButton("◀", "Move cursor left", HorusPalette.TextPrimary) { onMoveCursor(-1) }
                    NexusKeyButton("▶", "Move cursor right", HorusPalette.TextPrimary) { onMoveCursor(1) }
                    NexusKeyButton("Home", "Move cursor to start of line", HorusPalette.TextSecondary) { onMoveLineEdge(true) }
                    NexusKeyButton("End", "Move cursor to end of line", HorusPalette.TextSecondary) { onMoveLineEdge(false) }
                }
            }

            // Active profile specialized token strip
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                NexusKeyButton("{ }", "Insert curly braces", HorusPalette.AccentCyan) { onInsertPair("{", "}") }
                NexusKeyButton("( )", "Insert parentheses", HorusPalette.AccentCyan) { onInsertPair("(", ")") }
                NexusKeyButton("[ ]", "Insert brackets", HorusPalette.AccentCyan) { onInsertPair("[", "]") }
                NexusKeyButton("\" \"", "Insert double quotes", HorusPalette.AccentCyan) { onInsertPair("\"", "\"") }
                for (tok in activeProfile.primaryTokens) {
                    NexusKeyButton(tok.trim().ifEmpty { "⇥ 4sp" }, "Insert literal $tok") {
                        onInsertLiteral(tok)
                    }
                }
            }

            // Expanded / Book optional Esc + F1-F12 + Navigation Cluster
            if (showFunctionBar && (postureMode == HorusFoldPostureMode.EXPANDED_WORKSTATION || postureMode == HorusFoldPostureMode.BOOK_DUAL_PANE)) {
                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    for (fn in listOf("Esc", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12")) {
                        NexusKeyButton(fn, "Function key $fn", HorusPalette.TextSecondary) {
                            when (fn) {
                                "F5" -> onExecuteGovernedAction("Run ${activeProfile.label} target")
                                "F9" -> onSuggestAction("Explain active selection (${activeProfile.label})")
                                else -> {}
                            }
                        }
                    }
                    Spacer(Modifier.width(6.dp))
                    NexusKeyButton("Home", "Move cursor to line start") { onMoveLineEdge(true) }
                    NexusKeyButton("End", "Move cursor to line end") { onMoveLineEdge(false) }
                    NexusKeyButton("⌫", "Backspace") { onBackspace() }
                }
            }

            HorizontalDivider(color = HorusPalette.BorderSubtle)

            // Posture-adaptive main keyboard deck
            when (postureMode) {
                HorusFoldPostureMode.FOLDED_COMPACT -> {
                    val align = when (oneHandAlignment) {
                        "LEFT" -> Alignment.CenterStart
                        "RIGHT" -> Alignment.CenterEnd
                        else -> Alignment.Center
                    }
                    Box(Modifier.fillMaxWidth(), contentAlignment = align) {
                        val widthFraction = if (oneHandAlignment == "FULL") 1f else 0.84f
                        Column(Modifier.fillMaxWidth(widthFraction), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            CompactAlphaRow(listOf("q", "w", "e", "r", "t", "y", "u", "i", "o", "p"), ::dispatchKeyToken)
                            CompactAlphaRow(listOf("a", "s", "d", "f", "g", "h", "j", "k", "l"), ::dispatchKeyToken)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                NexusActionPill("⤵ Snippet", WorkstationActionKind.INSERT, Modifier.weight(1.2f)) {
                                    onInsertLiteral(activeProfile.snippetTemplate)
                                }
                                NexusKeyButton("Space • ${activeProfile.shortChip}", "Insert space", modifier = Modifier.weight(2.2f)) {
                                    onInsertLiteral(" ")
                                }
                                NexusKeyButton("🎤", "ISIS Voice input", HorusPalette.AccentCyan) { onVoiceTrigger() }
                                NexusKeyButton("⌫", "Backspace") { onBackspace() }
                            }
                        }
                    }
                }

                HorusFoldPostureMode.BOOK_DUAL_PANE -> {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        // Left Ergonomic Thumb Cluster
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            CompactAlphaRow(listOf("q", "w", "e", "r", "t"), ::dispatchKeyToken)
                            CompactAlphaRow(listOf("a", "s", "d", "f", "g"), ::dispatchKeyToken)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                NexusKeyButton("Tab", "Insert 4-space tab", HorusPalette.AccentCyan, modifier = Modifier.weight(1f)) {
                                    onInsertLiteral("    ")
                                }
                                NexusKeyButton("Space (L)", "Left split spacebar", modifier = Modifier.weight(2f)) {
                                    onInsertLiteral(" ")
                                }
                            }
                        }

                        // Center Ergonomic Arrow Diamond Cluster (matching Wireframe ②)
                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = HorusPalette.BgCode,
                            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                        ) {
                            Column(
                                modifier = Modifier.padding(6.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(2.dp),
                            ) {
                                NexusKeyButton("▲", "Cursor up") { onMoveLineEdge(true) }
                                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                    NexusKeyButton("◀", "Cursor left") { onMoveCursor(-1) }
                                    NexusKeyButton("▶", "Cursor right") { onMoveCursor(1) }
                                }
                                NexusKeyButton("▼", "Cursor down") { onMoveLineEdge(false) }
                            }
                        }

                        // Right Ergonomic Thumb Cluster
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            CompactAlphaRow(listOf("y", "u", "i", "o", "p"), ::dispatchKeyToken)
                            CompactAlphaRow(listOf("h", "j", "k", "l", ";"), ::dispatchKeyToken)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                NexusKeyButton("Space (R)", "Right split spacebar", modifier = Modifier.weight(2f)) {
                                    onInsertLiteral(" ")
                                }
                                NexusKeyButton("⌫", "Backspace", modifier = Modifier.weight(1f)) { onBackspace() }
                            }
                        }

                        // Right Semantic Action Stack (Insert vs Suggest vs Execute)
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            NexusActionPill("</> Snippet", WorkstationActionKind.INSERT) {
                                onInsertLiteral(activeProfile.snippetTemplate)
                            }
                            NexusActionPill("☆ Explain", WorkstationActionKind.SUGGEST, enabled = explicitAiConsent) {
                                onSuggestAction("Explain ${activeProfile.label} module & edge cases")
                            }
                            NexusActionPill("⚡ Run", WorkstationActionKind.EXECUTE, enabled = explicitAiConsent) {
                                onExecuteGovernedAction("Run ${activeProfile.label} workspace target")
                            }
                            NexusActionPill("☑ Test", WorkstationActionKind.EXECUTE, enabled = explicitAiConsent) {
                                onExecuteGovernedAction("Execute regression test suite (${activeProfile.label})")
                            }
                        }
                    }
                }

                HorusFoldPostureMode.TABLETOP_CONTROL_DECK -> {
                    // Lower Hinged Tactile Control Deck + Command Entry Bar (matching Wireframe ③)
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            NexusActionPill("🚀 Missions", WorkstationActionKind.SUGGEST, Modifier.weight(1f), enabled = explicitAiConsent) {
                                onSuggestAction("Summarize active HORUS mission milestones")
                            }
                            NexusActionPill("⚡ Run", WorkstationActionKind.EXECUTE, Modifier.weight(1f), enabled = explicitAiConsent) {
                                onExecuteGovernedAction("horus mission run --profile ${activeProfile.id}")
                            }
                            NexusActionPill("☑ Test", WorkstationActionKind.EXECUTE, Modifier.weight(1f), enabled = explicitAiConsent) {
                                onExecuteGovernedAction("pytest -q tests/test_validator.py")
                            }
                            NexusActionPill("🛡 Verify", WorkstationActionKind.EXECUTE, Modifier.weight(1f), enabled = explicitAiConsent) {
                                onExecuteGovernedAction("horus verify --jcs-receipt")
                            }
                            NexusActionPill("✓ Approve", WorkstationActionKind.APPROVE, Modifier.weight(1f)) {
                                onApprovePendingGate()
                            }
                        }
                        CompactAlphaRow(listOf("1", "2", "3", "4", "5", "6", "7", "8", "9", "0"), ::dispatchKeyToken)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            NexusKeyButton("Ctrl+C", "Insert interrupt hint", HorusPalette.WarningAmber) { onInsertLiteral("^C") }
                            NexusKeyButton("Tab", "Insert indent", HorusPalette.AccentCyan) { onInsertLiteral("    ") }
                            NexusKeyButton("HORUS Command Entry (${activeProfile.shortChip})", "Insert space", modifier = Modifier.weight(1f)) {
                                onInsertLiteral(" ")
                            }
                            NexusKeyButton("◀", "Cursor left") { onMoveCursor(-1) }
                            NexusKeyButton("▶", "Cursor right") { onMoveCursor(1) }
                            NexusKeyButton("⌫", "Backspace") { onBackspace() }
                        }
                    }
                }

                HorusFoldPostureMode.EXPANDED_WORKSTATION -> {
                    // Wide Programmable Keyboard + Navigation Island + 5-Mode Action Rail (matching Wireframe ④)
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            CompactAlphaRow(listOf("q", "w", "e", "r", "t", "y", "u", "i", "o", "p"), ::dispatchKeyToken)
                            CompactAlphaRow(listOf("a", "s", "d", "f", "g", "h", "j", "k", "l", ":"), ::dispatchKeyToken)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                NexusKeyButton("Tab", "Tab indent", HorusPalette.AccentCyan, modifier = Modifier.weight(1f)) {
                                    onInsertLiteral("    ")
                                }
                                NexusKeyButton("::}{::", "DNA-Lang operator", HorusPalette.ResearchViolet, modifier = Modifier.weight(1.2f)) {
                                    onInsertLiteral("::}{::")
                                }
                                NexusKeyButton("NEXUS Programmable Spacebar", "Spacebar", modifier = Modifier.weight(3.2f)) {
                                    onInsertLiteral(" ")
                                }
                                NexusKeyButton("◀", "Left") { onMoveCursor(-1) }
                                NexusKeyButton("▶", "Right") { onMoveCursor(1) }
                                NexusKeyButton("⌫", "Backspace") { onBackspace() }
                            }
                        }

                        // Right 5-Action Programmable Rail
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            NexusActionPill("</> Code", WorkstationActionKind.INSERT) {
                                onInsertLiteral(activeProfile.snippetTemplate)
                            }
                            NexusActionPill(">_ Command", WorkstationActionKind.INSERT) {
                                onInsertLiteral("horus status --json")
                            }
                            NexusActionPill("⚡ Agent", WorkstationActionKind.SUGGEST, enabled = explicitAiConsent) {
                                onSuggestAction("Inspect & refactor ${activeProfile.label} buffer")
                            }
                            NexusActionPill("🎤 Voice", WorkstationActionKind.INSERT) {
                                onVoiceTrigger()
                            }
                            NexusActionPill("✦ DNA::}{::", WorkstationActionKind.INSERT) {
                                onSelectProfile(WorkstationNexusProfile.DNALANG)
                                onInsertLiteral("dna::}{::lang")
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CompactAlphaRow(keys: List<String>, onInsert: (String) -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        for (k in keys) {
            NexusKeyButton(k, "Key $k", modifier = Modifier.weight(1f)) { onInsert(k) }
        }
    }
}

/**
 * Tactile 3D beveled workstation keycap with recessed base shadow, top specular highlight,
 * responsive press depression, and full 48dp accessible touch target.
 */
@Composable
private fun NexusKeyButton(
    label: String,
    spokenDesc: String,
    accent: Color = HorusPalette.TextPrimary,
    latched: Boolean = false,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    val interactionSource = remember { MutableInteractionSource() }
    val isPressed by interactionSource.collectIsPressedAsState()
    val depressed = isPressed || latched
    val faceColor = when {
        latched -> HorusPalette.WarningAmber
        isPressed -> HorusPalette.BgInteractive
        else -> HorusPalette.BgElevated
    }
    val borderColor = when {
        latched -> HorusPalette.WarningAmber
        isPressed -> HorusPalette.AccentCyan
        else -> HorusPalette.KeycapHighlight
    }
    val textColor = when {
        latched -> HorusPalette.BgCanvas
        isPressed -> HorusPalette.AccentCyan
        else -> accent
    }

    Box(
        modifier = modifier
            .minimumInteractiveComponentSize()
            .semantics { contentDescription = spokenDesc }
            .clickable(
                interactionSource = interactionSource,
                indication = null,
                onClick = onClick,
            )
            .drawBehind {
                val cornerPx = 8.dp.toPx()
                val shadowDrop = if (depressed) 0.5.dp.toPx() else 2.2.dp.toPx()
                drawRoundRect(
                    color = HorusPalette.KeycapShadow,
                    topLeft = Offset(0f, shadowDrop),
                    size = Size(size.width, (size.height - shadowDrop).coerceAtLeast(0f)),
                    cornerRadius = CornerRadius(cornerPx, cornerPx),
                )
            }
            .padding(bottom = if (depressed) 0.dp else 2.dp)
            .offset(y = if (depressed) 1.dp else 0.dp),
    ) {
        Surface(
            shape = RoundedCornerShape(8.dp),
            color = faceColor,
            border = BorderStroke(1.dp, borderColor),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier
                    .drawBehind {
                        if (!depressed) {
                            drawLine(
                                color = Color.White.copy(alpha = 0.08f),
                                start = Offset(6.dp.toPx(), 1.dp.toPx()),
                                end = Offset((size.width - 6.dp.toPx()).coerceAtLeast(6.dp.toPx()), 1.dp.toPx()),
                                strokeWidth = 1.dp.toPx(),
                            )
                        }
                    }
                    .padding(horizontal = 9.dp, vertical = 8.5.dp),
            ) {
                Text(
                    text = label,
                    color = textColor,
                    fontSize = 12.sp,
                    fontFamily = HorusFonts.Mono,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun NexusActionPill(
    label: String,
    kind: WorkstationActionKind,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    val interactionSource = remember { MutableInteractionSource() }
    val isPressed by interactionSource.collectIsPressedAsState()
    val tint = if (enabled) kind.accent else HorusPalette.TextMuted
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = tint.copy(alpha = if (!enabled) 0.06f else if (isPressed) 0.26f else 0.15f),
        border = BorderStroke(1.dp, tint.copy(alpha = if (!enabled) 0.25f else if (isPressed) 0.85f else 0.55f)),
        modifier = modifier
            .minimumInteractiveComponentSize()
            .semantics { contentDescription = "${kind.badge}: $label" }
            .clickable(
                interactionSource = interactionSource,
                indication = null,
                enabled = enabled,
                onClick = onClick,
            )
            .offset(y = if (isPressed && enabled) 1.dp else 0.dp),
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.Center,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
        ) {
            Text(
                text = "$label · ${kind.badge}",
                color = tint,
                fontSize = 11.sp,
                fontFamily = HorusFonts.Mono,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
