package org.osiris.android.keyboard.decks

import android.view.KeyEvent
import kotlinx.serialization.Serializable
import org.osiris.android.sdk.OsirisContractException
import org.osiris.android.sdk.OsirisErrorCode

@Serializable
enum class DeckId(val shortLabel: String, val bypassAutocorrect: Boolean) {
    CONSUMER("ABC", bypassAutocorrect = false),
    TERMINAL("TERM", bypassAutocorrect = true),
    PROGRAMMING("CODE", bypassAutocorrect = true),
    QUANTUM("QASM", bypassAutocorrect = true),
    DNALANG("DNA", bypassAutocorrect = true),
    AGENT("AGENT", bypassAutocorrect = true),
    DEVOPS("OPS", bypassAutocorrect = true)
}

@Serializable
sealed class DeckKeySpec {
    abstract val label: String
    abstract val spokenDescription: String

    /** Inserts exact literal code units with zero newline, zero interpolation, zero smart-punctuation. */
    @Serializable
    data class LiteralToken(
        override val label: String,
        val rawText: String = label,
        override val spokenDescription: String = label
    ) : DeckKeySpec()

    /** Inserts symmetric delimiter pair (e.g. `{}`) and places cursor between open & close. */
    @Serializable
    data class SymmetricPair(
        override val label: String,
        val open: String,
        val close: String,
        override val spokenDescription: String = "Pair $open $close"
    ) : DeckKeySpec()

    /** Emits real Android KeyEvent (`ESC`, `TAB`, arrows, `Ctrl+C`, etc.) via InputConnection. */
    @Serializable
    data class HardwareKeyChord(
        override val label: String,
        val keyCode: Int,
        val ctrl: Boolean = false,
        val alt: Boolean = false,
        val shift: Boolean = false,
        override val spokenDescription: String = label
    ) : DeckKeySpec() {
        fun metaState(): Int {
            var meta = 0
            if (ctrl) meta = meta or KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_LEFT_ON
            if (alt) meta = meta or KeyEvent.META_ALT_ON or KeyEvent.META_ALT_LEFT_ON
            if (shift) meta = meta or KeyEvent.META_SHIFT_ON or KeyEvent.META_SHIFT_LEFT_ON
            return meta
        }
    }

    /** Latches sticky `CTRL` or `ALT` modifier for the next key press on Terminal deck. */
    @Serializable
    data class StickyModifier(
        override val label: String,
        val modifier: ModifierKind,
        override val spokenDescription: String = "$label sticky modifier"
    ) : DeckKeySpec()

    /** Explicit non-auto-executing OSIRIS control action on the Agent deck. */
    @Serializable
    data class GovernedControlAction(
        override val label: String,
        val actionId: AgentDeckAction,
        override val spokenDescription: String = label
    ) : DeckKeySpec()

    /** Stages an OSIRIS CLI slash command into the two-tap Intent Preview Gate (never auto-executes). */
    @Serializable
    data class StageCliSlashCommand(
        override val label: String,
        val slashCommand: String,
        val requiresSelectionOrDraft: Boolean = false,
        override val spokenDescription: String = "Stage OSIRIS CLI $slashCommand"
    ) : DeckKeySpec()
}

@Serializable
enum class ModifierKind {
    CTRL,
    ALT
}

@Serializable
enum class AgentDeckAction {
    STAGE_SELECTION_AS_INTENT,
    CONFIRM_STAGED_INTENT,
    DISMISS_STAGED_INTENT,
    TOGGLE_SUBSTRATE_TARGET,
    PROBE_SANDBOX_AND_MODELS,
    INSERT_VERIFIED_RESULT,
    EMERGENCY_REVOKE_ALL_GRANTS
}

/**
 * Literal Identifier Fidelity Guard (Requirement 5).
 * Ensures identifiers like `dna::}{::lang`, `$OSIRIS_HOME`, `` `backticks` ``, `--dry-run`,
 * quotes, and Dirac kets `|ψ⟩` are never smart-quoted, em-dashed, normalized, escaped,
 * interpolated, or suffixed with `\n` / `\r`.
 */
object LiteralIdentifierGuard {

    fun sanitizeNoAutoNewline(raw: String, stripTrailingNewlines: Boolean = true): String {
        return if (stripTrailingNewlines) {
            raw.trimEnd('\r', '\n')
        } else {
            raw
        }
    }

    fun assertExactLiteralPreserved(intendedRaw: String, actualCommitted: String) {
        if (intendedRaw.length != actualCommitted.length || intendedRaw != actualCommitted) {
            throw OsirisContractException(
                OsirisErrorCode.ERR_AST_VALIDATION_FAILED,
                "Literal identifier preservation violated: intended(${intendedRaw.length} chars) != committed(${actualCommitted.length} chars)"
            )
        }
    }

    fun containsTrailingSubmissionNewline(text: String): Boolean =
        text.endsWith("\n") || text.endsWith("\r")
}

/**
 * Catalog of dedicated engineering decks (Requirement 4).
 * Invariant: Zero snippet or DevOps command contains a trailing `\n` or triggers `performEditorAction`.
 */
object EngineeringDeckCatalog {

    val TERMINAL_ROWS: List<List<DeckKeySpec>> = listOf(
        listOf(
            DeckKeySpec.HardwareKeyChord("ESC", KeyEvent.KEYCODE_ESCAPE, spokenDescription = "Escape"),
            DeckKeySpec.HardwareKeyChord("TAB", KeyEvent.KEYCODE_TAB, spokenDescription = "Tab"),
            DeckKeySpec.StickyModifier("CTRL", ModifierKind.CTRL),
            DeckKeySpec.StickyModifier("ALT", ModifierKind.ALT),
            DeckKeySpec.HardwareKeyChord("↑", KeyEvent.KEYCODE_DPAD_UP, spokenDescription = "Up arrow"),
            DeckKeySpec.HardwareKeyChord("↓", KeyEvent.KEYCODE_DPAD_DOWN, spokenDescription = "Down arrow"),
            DeckKeySpec.HardwareKeyChord("←", KeyEvent.KEYCODE_DPAD_LEFT, spokenDescription = "Left arrow"),
            DeckKeySpec.HardwareKeyChord("→", KeyEvent.KEYCODE_DPAD_RIGHT, spokenDescription = "Right arrow")
        ),
        listOf(
            DeckKeySpec.HardwareKeyChord("Ctrl+C", KeyEvent.KEYCODE_C, ctrl = true, spokenDescription = "Control C interrupt"),
            DeckKeySpec.HardwareKeyChord("Ctrl+D", KeyEvent.KEYCODE_D, ctrl = true, spokenDescription = "Control D end of input"),
            DeckKeySpec.HardwareKeyChord("Ctrl+Z", KeyEvent.KEYCODE_Z, ctrl = true, spokenDescription = "Control Z suspend"),
            DeckKeySpec.HardwareKeyChord("Ctrl+R", KeyEvent.KEYCODE_R, ctrl = true, spokenDescription = "Control R reverse search"),
            DeckKeySpec.HardwareKeyChord("Ctrl+L", KeyEvent.KEYCODE_L, ctrl = true, spokenDescription = "Control L clear screen"),
            DeckKeySpec.HardwareKeyChord("tmux ^B", KeyEvent.KEYCODE_B, ctrl = true, spokenDescription = "tmux prefix Control B"),
            DeckKeySpec.HardwareKeyChord("HOME", KeyEvent.KEYCODE_MOVE_HOME, spokenDescription = "Move Home"),
            DeckKeySpec.HardwareKeyChord("END", KeyEvent.KEYCODE_MOVE_END, spokenDescription = "Move End")
        ),
        listOf(
            DeckKeySpec.LiteralToken("~/"),
            DeckKeySpec.LiteralToken("./"),
            DeckKeySpec.LiteralToken("../"),
            DeckKeySpec.LiteralToken(" | "),
            DeckKeySpec.LiteralToken(" && "),
            DeckKeySpec.LiteralToken(" || "),
            DeckKeySpec.LiteralToken(" --"),
            DeckKeySpec.LiteralToken("2>&1"),
            DeckKeySpec.LiteralToken("\$"),
            DeckKeySpec.HardwareKeyChord("PGUP", KeyEvent.KEYCODE_PAGE_UP, spokenDescription = "Page Up"),
            DeckKeySpec.HardwareKeyChord("PGDN", KeyEvent.KEYCODE_PAGE_DOWN, spokenDescription = "Page Down")
        )
    )

    val PROGRAMMING_ROWS: List<List<DeckKeySpec>> = listOf(
        listOf(
            DeckKeySpec.SymmetricPair("{}", "{", "}"),
            DeckKeySpec.SymmetricPair("[]", "[", "]"),
            DeckKeySpec.SymmetricPair("()", "(", ")"),
            DeckKeySpec.SymmetricPair("\"\"", "\"", "\""),
            DeckKeySpec.SymmetricPair("''", "'", "'"),
            DeckKeySpec.SymmetricPair("``", "`", "`"),
            DeckKeySpec.SymmetricPair("<>", "<", ">"),
            DeckKeySpec.LiteralToken("    ", "    ", "Four space indent")
        ),
        listOf(
            DeckKeySpec.LiteralToken("->"),
            DeckKeySpec.LiteralToken("=>"),
            DeckKeySpec.LiteralToken("::"),
            DeckKeySpec.LiteralToken("=="),
            DeckKeySpec.LiteralToken("!="),
            DeckKeySpec.LiteralToken("<="),
            DeckKeySpec.LiteralToken(">="),
            DeckKeySpec.LiteralToken("?:"),
            DeckKeySpec.LiteralToken("?."),
            DeckKeySpec.LiteralToken("|>")
        ),
        listOf(
            DeckKeySpec.LiteralToken("_"),
            DeckKeySpec.LiteralToken(":"),
            DeckKeySpec.LiteralToken(";"),
            DeckKeySpec.LiteralToken("="),
            DeckKeySpec.LiteralToken("+"),
            DeckKeySpec.LiteralToken("-"),
            DeckKeySpec.LiteralToken("*"),
            DeckKeySpec.LiteralToken("/"),
            DeckKeySpec.LiteralToken("\\"),
            DeckKeySpec.LiteralToken("@"),
            DeckKeySpec.LiteralToken("#"),
            DeckKeySpec.LiteralToken("\$")
        )
    )

    val QUANTUM_ROWS: List<List<DeckKeySpec>> = listOf(
        listOf(
            DeckKeySpec.LiteralToken("OPENQASM 3.0;"),
            DeckKeySpec.LiteralToken("include \"stdgates.inc\";"),
            DeckKeySpec.SymmetricPair("qubit[n]", "qubit[", "] q;"),
            DeckKeySpec.SymmetricPair("bit[n]", "bit[", "] c;")
        ),
        listOf(
            DeckKeySpec.LiteralToken("h q["),
            DeckKeySpec.LiteralToken("x q["),
            DeckKeySpec.LiteralToken("cx q["),
            DeckKeySpec.LiteralToken("cz q["),
            DeckKeySpec.LiteralToken("ccx q["),
            DeckKeySpec.SymmetricPair("rx(θ)", "rx(", ") "),
            DeckKeySpec.SymmetricPair("ry(θ)", "ry(", ") "),
            DeckKeySpec.SymmetricPair("rz(θ)", "rz(", ") "),
            DeckKeySpec.SymmetricPair("rzz(θ)", "rzz(", ") ")
        ),
        listOf(
            DeckKeySpec.LiteralToken("pi/2"),
            DeckKeySpec.LiteralToken("pi/3"),
            DeckKeySpec.LiteralToken("pi/4"),
            DeckKeySpec.LiteralToken("measure q["),
            DeckKeySpec.LiteralToken("|0⟩"),
            DeckKeySpec.LiteralToken("|1⟩"),
            DeckKeySpec.LiteralToken("|+⟩"),
            DeckKeySpec.LiteralToken("|ψ⟩"),
            DeckKeySpec.LiteralToken("⊗"),
            DeckKeySpec.LiteralToken("†")
        )
    )

    val DNALANG_ROWS: List<List<DeckKeySpec>> = listOf(
        listOf(
            DeckKeySpec.LiteralToken("dna::}{::lang", "dna::}{::lang", "DNA-Lang canonical identifier"),
            DeckKeySpec.LiteralToken("::}{::", "::}{::", "DNA-Lang operator"),
            DeckKeySpec.LiteralToken("osiris::}{> ", "osiris::}{> ", "OSIRIS prompt literal"),
            DeckKeySpec.SymmetricPair("organism {}", "organism ", " {\n  \n}")
        ),
        listOf(
            DeckKeySpec.LiteralToken("gene "),
            DeckKeySpec.SymmetricPair("genome {}", "genome {\n  ", "\n}"),
            DeckKeySpec.SymmetricPair("fold(θ)", "fold(", ") "),
            DeckKeySpec.LiteralToken("bond "),
            DeckKeySpec.LiteralToken("helix "),
            DeckKeySpec.LiteralToken("flip "),
            DeckKeySpec.LiteralToken("cz "),
            DeckKeySpec.LiteralToken("toffoli ")
        ),
        listOf(
            DeckKeySpec.LiteralToken("cleave "),
            DeckKeySpec.LiteralToken(" -> "),
            DeckKeySpec.SymmetricPair("@ [q]", " @ [", "];"),
            DeckKeySpec.LiteralToken(" on "),
            DeckKeySpec.LiteralToken("d0, d1, d2"),
            DeckKeySpec.LiteralToken("a0, a1"),
            DeckKeySpec.LiteralToken("pi/3")
        )
    )

    val AGENT_ROWS: List<List<DeckKeySpec>> = listOf(
        listOf(
            DeckKeySpec.StageCliSlashCommand("✨ /enhance", "/enhance", requiresSelectionOrDraft = true),
            DeckKeySpec.StageCliSlashCommand("💬 /ask", "/ask", requiresSelectionOrDraft = true),
            DeckKeySpec.StageCliSlashCommand("📡 /status", "/status"),
            DeckKeySpec.StageCliSlashCommand("🌿 /diff", "/diff"),
            DeckKeySpec.StageCliSlashCommand("⛓ /ledger", "/ledger"),
            DeckKeySpec.StageCliSlashCommand("🔄 /sync", "/sync")
        ),
        listOf(
            DeckKeySpec.GovernedControlAction("Stage Selection", AgentDeckAction.STAGE_SELECTION_AS_INTENT),
            DeckKeySpec.GovernedControlAction("✓ Confirm & Run", AgentDeckAction.CONFIRM_STAGED_INTENT),
            DeckKeySpec.GovernedControlAction("⤵ Insert Result", AgentDeckAction.INSERT_VERIFIED_RESULT),
            DeckKeySpec.GovernedControlAction("✕ Dismiss", AgentDeckAction.DISMISS_STAGED_INTENT)
        ),
        listOf(
            DeckKeySpec.GovernedControlAction("Route: @Alpha/@Beta", AgentDeckAction.TOGGLE_SUBSTRATE_TARGET),
            DeckKeySpec.GovernedControlAction("Probe Nodes & Models", AgentDeckAction.PROBE_SANDBOX_AND_MODELS),
            DeckKeySpec.GovernedControlAction("REVOKE & KILL", AgentDeckAction.EMERGENCY_REVOKE_ALL_GRANTS)
        )
    )

    /**
     * DevOps templates NEVER end in `\n` or `\r`: they insert editable command text into the
     * active composition target so a human always inspects and presses Enter deliberately.
     */
    val DEVOPS_ROWS: List<List<DeckKeySpec>> = listOf(
        listOf(
            DeckKeySpec.LiteralToken("git status", "git status --short --branch"),
            DeckKeySpec.LiteralToken("git diff --check", "git diff --check"),
            DeckKeySpec.LiteralToken("pytest -q", "pytest -o cache_dir=/tmp/osiris_pytest_cache -q tests/"),
            DeckKeySpec.LiteralToken("gradlew test", "./gradlew test --no-daemon")
        ),
        listOf(
            DeckKeySpec.LiteralToken("osiris ledger", "osiris ledger verify"),
            DeckKeySpec.LiteralToken("osiris verify", "osiris verify --target H2-1SC --dry-run "),
            DeckKeySpec.LiteralToken("adb devices", "adb devices -l"),
            DeckKeySpec.LiteralToken("ollama ps", "ollama ps"),
            DeckKeySpec.LiteralToken("sha256sum", "sha256sum ")
        )
    )

    fun rowsForDeck(deck: DeckId): List<List<DeckKeySpec>> = when (deck) {
        DeckId.CONSUMER -> emptyList()
        DeckId.TERMINAL -> TERMINAL_ROWS
        DeckId.PROGRAMMING -> PROGRAMMING_ROWS
        DeckId.QUANTUM -> QUANTUM_ROWS
        DeckId.DNALANG -> DNALANG_ROWS
        DeckId.AGENT -> AGENT_ROWS
        DeckId.DEVOPS -> DEVOPS_ROWS
    }

    fun allLiteralSnippets(): List<String> =
        listOf(TERMINAL_ROWS, PROGRAMMING_ROWS, QUANTUM_ROWS, DNALANG_ROWS, DEVOPS_ROWS)
            .flatten()
            .flatten()
            .filterIsInstance<DeckKeySpec.LiteralToken>()
            .map { it.rawText }
}
