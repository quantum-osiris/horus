package org.osiris.android.ime.ui

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.view.KeyEvent
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputConnection
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONArray
import org.json.JSONObject
import org.osiris.android.ime.context.KeyboardContextKind
import org.osiris.android.ime.prefs.ImeLayoutMode
import org.osiris.android.ime.prefs.ImeThemePalette
import org.osiris.android.ime.privacy.PrivacyDecision

enum class NexusDeckTab(val label: String) {
    SUGGEST("Suggest"),
    TERM("Term"),
    CODE("Code"),
    MATH("Math"),
    DNA("DNA"),
    MACRO("Macros"),
    CONTEXT("Context")
}

data class NexusMacro(val label: String, val body: String)

object NexusDeckCatalog {
    val CODE_TOKENS: List<String> = listOf(
        "{", "}", "(", ")", "[", "]", "->", "=>", "::", "==", "!=", "<=", ">=",
        ":=", "_", "`", "\"\"\"", "@", "#", "$", "&", "|", ";", "/"
    )

    val MATH_TOKENS: List<String> = listOf(
        "θ", "Φ", "ψ", "λ", "Δ", "∇", "∑", "∏", "∫", "√", "≈", "≠",
        "≤", "≥", "±", "⊗", "⊕", "†", "⟨", "|0⟩", "|1⟩", "⟩", "ħ", "π", "µ"
    )

    val DNA_TOKENS: List<String> = listOf(
        "dna::}{::lang",
        "lang dna 0.5;\n",
        "organism ",
        "gene ",
        "genome {\n  ",
        "meta { ",
        "cleave ",
        " -> ",
        "wait(",
        "echo(X) ",
        "barrier ",
        "@ [0, 1];",
        "angle",
        "duration",
        "fitness "
    )

    val DEFAULT_COMMAND_HISTORY: List<String> = listOf(
        "horus status",
        "python3 -I AGILE/plan.py next",
        "horus run --procedure ",
        ".venv/bin/python -m pytest -q",
        "git status -sb"
    )

    val DEFAULT_MACROS: List<NexusMacro> = listOf(
        NexusMacro("DNA Bell", "organism Bell {\n  gene entangle() on [q0, q1] {\n    h q0;\n    cx q0, q1;\n    cleave q0 -> c0;\n    cleave q1 -> c1;\n  }\n  genome {\n    entangle @ [0, 1];\n  }\n}"),
        NexusMacro("Pytest Target", ".venv/bin/python -m pytest -q -p no:cacheprovider "),
        NexusMacro("AGILE Brief", "python3 -I AGILE/plan.py brief HA-01"),
        NexusMacro("Git Diff Check", "git diff --check && git status -sb")
    )

    /** Maps a lowercase letter 'a'..'z' to its ASCII KeyEvent code when sticky CTRL is armed. */
    fun asciiLetterToKeyCode(ch: Char): Int? {
        val lower = ch.lowercaseChar()
        return if (lower in 'a'..'z') KeyEvent.KEYCODE_A + (lower - 'a') else null
    }
}

object NexusLocalStore {
    private const val PREFS = "nexus_engineering_decks"
    private const val KEY_MACROS = "user_macros_json"
    private const val KEY_CMD_HISTORY = "cmd_history_json"

    fun loadMacros(context: Context): List<NexusMacro> {
        val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_MACROS, null)
            ?: return NexusDeckCatalog.DEFAULT_MACROS
        return runCatching {
            val arr = JSONArray(raw)
            (0 until arr.length()).mapNotNull { i ->
                val obj = arr.optJSONObject(i) ?: return@mapNotNull null
                val label = obj.optString("label").trim()
                val body = obj.optString("body")
                if (label.isNotEmpty() && body.isNotEmpty()) NexusMacro(label, body) else null
            }.ifEmpty { NexusDeckCatalog.DEFAULT_MACROS }
        }.getOrDefault(NexusDeckCatalog.DEFAULT_MACROS)
    }

    fun saveMacro(context: Context, label: String, body: String): List<NexusMacro> {
        val cleanBody = body.trim().take(2000)
        if (cleanBody.isEmpty()) return loadMacros(context)
        val cleanLabel = label.trim().ifEmpty { cleanBody.take(18) }.take(24)
        val updated = (listOf(NexusMacro(cleanLabel, cleanBody)) +
            loadMacros(context).filterNot { it.label == cleanLabel }).take(24)
        persistMacros(context, updated)
        return updated
    }

    fun removeMacro(context: Context, label: String): List<NexusMacro> {
        val updated = loadMacros(context).filterNot { it.label == label }
        persistMacros(context, updated)
        return updated
    }

    private fun persistMacros(context: Context, list: List<NexusMacro>) {
        val arr = JSONArray()
        list.forEach { m ->
            arr.put(JSONObject().put("label", m.label).put("body", m.body))
        }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_MACROS, arr.toString()).apply()
    }

    fun loadCommandHistory(context: Context): List<String> {
        val raw = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_CMD_HISTORY, null)
            ?: return NexusDeckCatalog.DEFAULT_COMMAND_HISTORY
        return runCatching {
            val arr = JSONArray(raw)
            (0 until arr.length()).mapNotNull { arr.optString(it).trim().takeIf { s -> s.isNotEmpty() } }
                .ifEmpty { NexusDeckCatalog.DEFAULT_COMMAND_HISTORY }
        }.getOrDefault(NexusDeckCatalog.DEFAULT_COMMAND_HISTORY)
    }

    fun recordCommand(context: Context, cmd: String): List<String> {
        val clean = cmd.trim().take(300)
        if (clean.isEmpty()) return loadCommandHistory(context)
        val updated = (listOf(clean) + loadCommandHistory(context).filterNot { it == clean }).take(20)
        val arr = JSONArray()
        updated.forEach { arr.put(it) }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_CMD_HISTORY, arr.toString()).apply()
        return updated
    }
}

object HorusAppHandoff {
    const val HORUS_PACKAGE = "org.horus.app"
    const val HORUS_ACTIVITY = "org.horus.app.MainActivity"
    const val ACTION_INGEST = "org.horus.app.ACTION_INGEST"
    const val EXTRA_TARGET_TAB = "horus_target_tab"
    const val EXTRA_SOURCE_SURFACE = "horus_source_surface"

    fun extractEditorOrSelection(ic: InputConnection?): String {
        if (ic == null) return ""
        val sel = ic.getSelectedText(0)?.toString().orEmpty()
        if (sel.isNotBlank()) return sel.trim()
        return ic.getExtractedText(ExtractedTextRequest(), 0)?.text?.toString().orEmpty().trim()
    }

    fun launch(
        context: Context,
        privacyDecision: PrivacyDecision,
        targetTab: String,
        payloadText: String,
    ): Boolean {
        if (privacyDecision.bypass) return false
        val intent = Intent(ACTION_INGEST).apply {
            component = ComponentName(HORUS_PACKAGE, HORUS_ACTIVITY)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            putExtra(Intent.EXTRA_TEXT, payloadText.take(12_000))
            putExtra(EXTRA_TARGET_TAB, targetTab)
            putExtra(EXTRA_SOURCE_SURFACE, "nexus_keyboard")
        }
        return runCatching {
            context.startActivity(intent)
            true
        }.getOrElse {
            val fallback = context.packageManager.getLaunchIntentForPackage(HORUS_PACKAGE)?.apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                putExtra(Intent.EXTRA_TEXT, payloadText.take(12_000))
                putExtra(EXTRA_TARGET_TAB, targetTab)
                putExtra(EXTRA_SOURCE_SURFACE, "nexus_keyboard")
            } ?: return false
            runCatching { context.startActivity(fallback); true }.getOrDefault(false)
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun NexusEngineeringDeckBar(
    selectedTab: NexusDeckTab,
    onSelectTab: (NexusDeckTab) -> Unit,
    ctrlArmed: Boolean,
    onToggleCtrl: () -> Unit,
    onSendKeyEvent: (Int, Boolean) -> Unit,
    onInsertText: (String) -> Unit,
    privacyDecision: PrivacyDecision,
    contextKind: KeyboardContextKind,
    activeMode: ImeLayoutMode,
    effectiveLayout: EffectiveLayout,
    palette: ImeThemePalette,
    inputConnectionProvider: () -> InputConnection?,
    suggestContent: @Composable () -> Unit,
) {
    val context = LocalContext.current
    var macros by remember { mutableStateOf(NexusLocalStore.loadMacros(context)) }
    var cmdHistory by remember { mutableStateOf(NexusLocalStore.loadCommandHistory(context)) }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(palette.ribbonBackground)
    ) {
        // Compact deck selector pills
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = 6.dp, vertical = 3.dp),
            horizontalArrangement = Arrangement.spacedBy(5.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            NexusDeckTab.entries.forEach { tab ->
                val active = tab == selectedTab
                Surface(
                    shape = RoundedCornerShape(7.dp),
                    color = if (active) palette.actionKeyContainer else palette.modifierKeyContainer.copy(alpha = 0.7f),
                    border = BorderStroke(1.dp, if (active) palette.actionKeyLabel.copy(alpha = 0.4f) else palette.keyBorder),
                    modifier = Modifier.clickable { onSelectTab(tab) }
                ) {
                    Text(
                        text = tab.label,
                        color = if (active) palette.actionKeyLabel else palette.keyLabelSecondary,
                        fontSize = 11.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                        modifier = Modifier.padding(horizontal = 9.dp, vertical = 4.dp)
                    )
                }
            }
        }

        when (selectedTab) {
            NexusDeckTab.SUGGEST -> suggestContent()

            NexusDeckTab.TERM -> {
                Column(verticalArrangement = Arrangement.spacedBy(3.dp), modifier = Modifier.padding(bottom = 4.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp),
                        horizontalArrangement = Arrangement.spacedBy(5.dp)
                    ) {
                        DeckKeyPill("ESC", palette) { onSendKeyEvent(KeyEvent.KEYCODE_ESCAPE, false) }
                        DeckKeyPill("TAB", palette) { onSendKeyEvent(KeyEvent.KEYCODE_TAB, false) }
                        DeckKeyPill(if (ctrlArmed) "CTRL ●" else "CTRL", palette, highlighted = ctrlArmed) { onToggleCtrl() }
                        DeckKeyPill("←", palette) { onSendKeyEvent(KeyEvent.KEYCODE_DPAD_LEFT, false) }
                        DeckKeyPill("↓", palette) { onSendKeyEvent(KeyEvent.KEYCODE_DPAD_DOWN, false) }
                        DeckKeyPill("↑", palette) { onSendKeyEvent(KeyEvent.KEYCODE_DPAD_UP, false) }
                        DeckKeyPill("→", palette) { onSendKeyEvent(KeyEvent.KEYCODE_DPAD_RIGHT, false) }
                        DeckKeyPill("HOME", palette) { onSendKeyEvent(KeyEvent.KEYCODE_MOVE_HOME, false) }
                        DeckKeyPill("END", palette) { onSendKeyEvent(KeyEvent.KEYCODE_MOVE_END, false) }
                        DeckKeyPill("PGUP", palette) { onSendKeyEvent(KeyEvent.KEYCODE_PAGE_UP, false) }
                        DeckKeyPill("PGDN", palette) { onSendKeyEvent(KeyEvent.KEYCODE_PAGE_DOWN, false) }
                        DeckKeyPill("Ctrl+C", palette) { onSendKeyEvent(KeyEvent.KEYCODE_C, true) }
                        listOf("|", ">", "&&", "--", "~/").forEach { tok ->
                            DeckKeyPill(tok, palette) { onInsertText(tok) }
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp),
                        horizontalArrangement = Arrangement.spacedBy(5.dp)
                    ) {
                        DeckKeyPill("+ Save Cmd", palette, highlighted = true) {
                            if (!privacyDecision.bypass) {
                                val txt = HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                                if (txt.isNotBlank()) cmdHistory = NexusLocalStore.recordCommand(context, txt)
                            }
                        }
                        cmdHistory.forEach { cmd ->
                            DeckKeyPill(cmd.take(32), palette) { onInsertText(cmd) }
                        }
                    }
                }
            }

            NexusDeckTab.CODE -> {
                TokenScrollRow(NexusDeckCatalog.CODE_TOKENS, palette, onInsertText)
            }

            NexusDeckTab.MATH -> {
                TokenScrollRow(NexusDeckCatalog.MATH_TOKENS, palette, onInsertText)
            }

            NexusDeckTab.DNA -> {
                TokenScrollRow(NexusDeckCatalog.DNA_TOKENS, palette, onInsertText)
            }

            NexusDeckTab.MACRO -> {
                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp, vertical = 3.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    DeckKeyPill("+ Save Selection", palette, highlighted = true) {
                        if (!privacyDecision.bypass) {
                            val sel = HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                            if (sel.isNotBlank()) {
                                val title = sel.lineSequence().first().trim().take(16)
                                macros = NexusLocalStore.saveMacro(context, title, sel)
                            }
                        }
                    }
                    macros.forEach { macro ->
                        Surface(
                            shape = RoundedCornerShape(7.dp),
                            color = palette.alphaKeyContainer,
                            border = BorderStroke(1.dp, palette.keyBorder),
                            modifier = Modifier.combinedClickable(
                                onClick = { onInsertText(macro.body) },
                                onLongClick = { macros = NexusLocalStore.removeMacro(context, macro.label) }
                            )
                        ) {
                            Text(
                                text = macro.label,
                                color = palette.keyLabelPrimary,
                                fontSize = 12.sp,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp)
                            )
                        }
                    }
                }
            }

            NexusDeckTab.CONTEXT -> {
                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp, vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    val pkg = privacyDecision.targetPackage.ifBlank { "unknown" }
                    Text(
                        text = "App: $pkg · Surface: ${contextKind.name} · Layout: ${effectiveLayout.name}/${activeMode.name}",
                        color = palette.keyLabelSecondary,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace
                    )
                    DeckKeyPill("→ HORUS Brief", palette, highlighted = true) {
                        HorusAppHandoff.launch(context, privacyDecision, "brief", "")
                    }
                    DeckKeyPill("→ HORUS Task", palette) {
                        val txt = HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                        HorusAppHandoff.launch(context, privacyDecision, "missions", txt)
                    }
                    DeckKeyPill("→ ISIS Voice", palette) {
                        val txt = HorusAppHandoff.extractEditorOrSelection(inputConnectionProvider())
                        HorusAppHandoff.launch(context, privacyDecision, "isis", txt)
                    }
                }
            }
        }
    }
}

@Composable
private fun TokenScrollRow(
    tokens: List<String>,
    palette: ImeThemePalette,
    onInsertText: (String) -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .padding(horizontal = 6.dp, vertical = 3.dp),
        horizontalArrangement = Arrangement.spacedBy(5.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        tokens.forEach { tok ->
            val display = tok.replace("\n", "↵").trim().ifEmpty { tok }
            DeckKeyPill(display, palette) { onInsertText(tok) }
        }
    }
}

@Composable
private fun DeckKeyPill(
    label: String,
    palette: ImeThemePalette,
    highlighted: Boolean = false,
    onClick: () -> Unit,
) {
    Surface(
        shape = RoundedCornerShape(7.dp),
        color = if (highlighted) palette.actionKeyContainer else palette.alphaKeyContainer,
        border = BorderStroke(1.dp, palette.keyBorder),
        modifier = Modifier.clickable(onClick = onClick)
    ) {
        Text(
            text = label,
            color = if (highlighted) palette.actionKeyLabel else palette.keyLabelPrimary,
            fontSize = 12.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.padding(horizontal = 9.dp, vertical = 5.dp)
        )
    }
}
