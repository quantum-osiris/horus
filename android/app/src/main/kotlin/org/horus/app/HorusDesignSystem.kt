package org.horus.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.str

enum class HorusModeTab(val id: String, val label: String, val shortLabel: String) {
    BRIEF("brief", "Daily Brief", "Brief"),
    INTELLIGENCE("intelligence", "Intelligence", "Intel"),
    DEVELOPER("developer", "Developer", "Dev"),
    RESEARCH("research", "Research Lab", "Lab"),
    WORKFORCE("workforce", "Workforce & EQD", "Team"),
    TERMINAL("terminal", "Terminal", "Term"),
    ISIS("isis", "ISIS Voice", "ISIS"),
    SETTINGS("settings", "Workstation Setup", "Setup");

    companion object {
        fun fromId(raw: String?): HorusModeTab =
            entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) } ?: BRIEF
    }
}

object HorusPalette {
    val BgCanvas = Color(0xFF070B11)
    val BgCard = Color(0xFF0F1622)
    val BgElevated = Color(0xFF162032)
    val BgCode = Color(0xFF05080D)
    val BorderSubtle = Color(0xFF213047)
    val BorderAccent = Color(0xFF2A4A6E)
    val AccentCyan = Color(0xFF38BDF8)
    val VerifiedGreen = Color(0xFF34D399)
    val ResearchViolet = Color(0xFFA78BFA)
    val WarningAmber = Color(0xFFF59E0B)
    val ErrorRose = Color(0xFFFB7185)
    val TextPrimary = Color(0xFFEAF0F7)
    val TextSecondary = Color(0xFFB8C4D4)
    val TextMuted = Color(0xFF7D8B9D)
}

private val HorusDarkColorScheme = darkColorScheme(
    primary = HorusPalette.AccentCyan,
    onPrimary = Color(0xFF04131D),
    secondary = HorusPalette.VerifiedGreen,
    tertiary = HorusPalette.ResearchViolet,
    background = HorusPalette.BgCanvas,
    onBackground = HorusPalette.TextPrimary,
    surface = HorusPalette.BgCanvas,
    onSurface = HorusPalette.TextPrimary,
    surfaceVariant = HorusPalette.BgCard,
    onSurfaceVariant = HorusPalette.TextSecondary,
    error = HorusPalette.ErrorRose,
)

@Composable
fun HorusWorkstationTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = HorusDarkColorScheme, content = content)
}

fun copyToClipboard(context: Context, label: String, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText(label, text))
    Toast.makeText(context, "Copied to clipboard", Toast.LENGTH_SHORT).show()
}

@Composable
fun SectionCard(
    title: String,
    subtitle: String = "",
    badge: String = "",
    badgeColor: Color = HorusPalette.AccentCyan,
    accentBorder: Color = HorusPalette.BorderSubtle,
    modifier: Modifier = Modifier,
    trailing: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    Card(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = HorusPalette.BgCard),
        border = BorderStroke(1.dp, accentBorder),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        text = title,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 15.sp,
                        color = HorusPalette.TextPrimary,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (subtitle.isNotBlank()) {
                        Text(
                            text = subtitle,
                            fontSize = 11.5.sp,
                            color = HorusPalette.TextMuted,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                if (badge.isNotBlank()) {
                    Spacer(Modifier.width(6.dp))
                    StatusBadge(badge, badgeColor)
                }
                if (trailing != null) {
                    Spacer(Modifier.width(6.dp))
                    trailing()
                }
            }
            content()
        }
    }
}

@Composable
fun StatusBadge(text: String, color: Color = HorusPalette.AccentCyan, showDot: Boolean = false) {
    Surface(
        shape = RoundedCornerShape(999.dp),
        color = color.copy(alpha = 0.14f),
        border = BorderStroke(1.dp, color.copy(alpha = 0.48f)),
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(5.dp),
            modifier = Modifier.padding(horizontal = 9.dp, vertical = 3.5.dp),
        ) {
            if (showDot) {
                Box(
                    Modifier
                        .size(6.dp)
                        .clip(CircleShape)
                        .background(color),
                )
            }
            Text(
                text = text,
                color = color,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.SemiBold,
            )
        }
    }
}

data class KpiMetric(
    val label: String,
    val value: String,
    val accent: Color = HorusPalette.AccentCyan,
)

@Composable
fun KpiMetricRow(metrics: List<KpiMetric>, modifier: Modifier = Modifier) {
    Row(
        modifier = modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        for (m in metrics) {
            Surface(
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(14.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, m.accent.copy(alpha = 0.32f)),
            ) {
                Column(Modifier.padding(horizontal = 10.dp, vertical = 9.dp)) {
                    Text(
                        text = m.value,
                        color = m.accent,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 16.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = m.label,
                        color = HorusPalette.TextMuted,
                        fontSize = 10.5.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

@Composable
fun QuickPromptRow(prompts: List<Pair<String, String>>, onSelect: (String) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        for ((label, fullPrompt) in prompts) {
            AssistChip(
                onClick = { onSelect(fullPrompt) },
                label = { Text(label, fontSize = 11.5.sp) },
            )
        }
    }
}

private sealed interface AiTextSegment {
    data class Prose(val text: String) : AiTextSegment
    data class CodeBlock(val language: String, val code: String) : AiTextSegment
}

private fun parseAiSegments(raw: String): List<AiTextSegment> {
    val clean = raw.replace(Regex("<think>[\\s\\S]*?</think>", RegexOption.IGNORE_CASE), "").trim()
        .ifBlank { raw.trim() }
    val regex = Regex("```([A-Za-z0-9_+-]*)\\s*\\n?([\\s\\S]*?)```")
    val out = mutableListOf<AiTextSegment>()
    var cursor = 0
    for (match in regex.findAll(clean)) {
        if (match.range.first > cursor) {
            val before = clean.substring(cursor, match.range.first).trim()
            if (before.isNotEmpty()) out.add(AiTextSegment.Prose(before))
        }
        out.add(AiTextSegment.CodeBlock(match.groupValues[1].trim(), match.groupValues[2].trimEnd()))
        cursor = match.range.last + 1
    }
    if (cursor < clean.length) {
        val tail = clean.substring(cursor).trim()
        if (tail.isNotEmpty()) out.add(AiTextSegment.Prose(tail))
    }
    return if (out.isEmpty()) listOf(AiTextSegment.Prose(clean)) else out
}

/**
 * Structured AI response renderer supporting Markdown headings, bullet lists, and
 * copyable dark monospace code blocks instead of raw walls of text.
 */
@Composable
fun FormattedAiMessage(text: String, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val segments = parseAiSegments(text)
    SelectionContainer(modifier) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (seg in segments) {
                when (seg) {
                    is AiTextSegment.Prose -> {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            for (line in seg.text.lines()) {
                                val trimmed = line.trim()
                                when {
                                    trimmed.isEmpty() -> Spacer(Modifier.height(2.dp))
                                    trimmed.startsWith("### ") -> Text(
                                        trimmed.removePrefix("### "),
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 14.sp,
                                        color = HorusPalette.AccentCyan,
                                    )
                                    trimmed.startsWith("## ") || trimmed.startsWith("# ") -> Text(
                                        trimmed.trimStart('#', ' '),
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 15.sp,
                                        color = HorusPalette.TextPrimary,
                                    )
                                    trimmed.startsWith("- ") || trimmed.startsWith("* ") || trimmed.startsWith("• ") -> {
                                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                            Text("•", color = HorusPalette.AccentCyan, fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                                            Text(
                                                trimmed.drop(2).trim().replace("**", ""),
                                                fontSize = 13.5.sp,
                                                lineHeight = 19.sp,
                                                color = HorusPalette.TextPrimary,
                                            )
                                        }
                                    }
                                    else -> Text(
                                        line.replace("**", ""),
                                        fontSize = 13.5.sp,
                                        lineHeight = 19.5.sp,
                                        color = HorusPalette.TextPrimary,
                                    )
                                }
                            }
                        }
                    }

                    is AiTextSegment.CodeBlock -> {
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = HorusPalette.BgCode,
                            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        text = seg.language.ifBlank { "code" }.uppercase(),
                                        fontSize = 10.5.sp,
                                        fontFamily = FontFamily.Monospace,
                                        color = HorusPalette.AccentCyan,
                                        modifier = Modifier.weight(1f),
                                    )
                                    TextButton(onClick = { copyToClipboard(context, "HORUS Code", seg.code) }) {
                                        Text("Copy", fontSize = 11.sp)
                                    }
                                }
                                Text(
                                    text = seg.code,
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 12.sp,
                                    lineHeight = 17.sp,
                                    color = HorusPalette.VerifiedGreen,
                                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

data class MissionDraftSeed(
    val title: String,
    val objective: String,
    val kind: String = "engineering",
    val originSessionId: String = "",
    val repo: String = "",
)

@Composable
fun MissionPromoteDialog(
    seed: MissionDraftSeed,
    coordinator: HorusWorkstationCoordinator,
    onDismiss: () -> Unit,
    onCreated: (String) -> Unit,
) {
    var title by rememberSaveable(seed.title) { mutableStateOf(seed.title) }
    var objective by rememberSaveable(seed.objective) { mutableStateOf(seed.objective) }
    var kind by rememberSaveable(seed.kind) { mutableStateOf(seed.kind) }
    var constraintsRaw by rememberSaveable { mutableStateOf("Preserve user edits\nLocal Ollama only (no cloud)") }
    var criteriaRaw by rememberSaveable { mutableStateOf("All relevant tests pass with independent EQD receipt") }
    var executeNow by rememberSaveable { mutableStateOf(true) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text("Promote to HORUS Mission") },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(
                        selected = kind == "engineering",
                        onClick = { kind = "engineering" },
                        label = { Text("Engineering") },
                    )
                    FilterChip(
                        selected = kind == "research",
                        onClick = { kind = "research" },
                        label = { Text("Research (Read-Only)") },
                    )
                }
                OutlinedTextField(
                    value = title,
                    onValueChange = { title = it },
                    label = { Text("Mission title") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = objective,
                    onValueChange = { objective = it },
                    label = { Text("Refined specification & objective") },
                    minLines = 3,
                    maxLines = 6,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = constraintsRaw,
                    onValueChange = { constraintsRaw = it },
                    label = { Text("Constraints (one per line)") },
                    minLines = 2,
                    maxLines = 4,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = criteriaRaw,
                    onValueChange = { criteriaRaw = it },
                    label = { Text("EQD acceptance criteria (one per line)") },
                    minLines = 2,
                    maxLines = 4,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = executeNow, onCheckedChange = { executeNow = it })
                    Text("Dispatch execution session immediately", fontSize = 13.sp)
                }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !busy) { Text("Cancel") }
        },
        confirmButton = {
            Button(
                enabled = !busy && objective.isNotBlank(),
                onClick = {
                    busy = true
                    error = null
                    val constraints = constraintsRaw.lines().map { it.trim() }.filter { it.isNotEmpty() }
                    val criteria = criteriaRaw.lines().map { it.trim() }.filter { it.isNotEmpty() }
                    scope.launch {
                        val msg = withContext(Dispatchers.IO) {
                            val (sdk, _) = coordinator.sdkFor(WorkloadCapability.REPOSITORY_ENGINEERING)
                            if (sdk != null) {
                                runCatching {
                                    val res = sdk.promoteMission(
                                        title = title.ifBlank { objective.take(64) },
                                        objective = objective,
                                        kind = kind,
                                        sourceSurface = "horus_android",
                                        originSessionId = seed.originSessionId,
                                        repo = seed.repo,
                                        constraints = constraints,
                                        acceptanceCriteria = criteria,
                                        executeNow = executeNow,
                                    )
                                    val mid = res.str("mission_id").ifBlank { res.str("task_id") }
                                    if (executeNow) "Mission $mid dispatched to HORUS." else "Mission $mid queued in HORUS."
                                }.getOrElse {
                                    val draft = coordinator.prefs.enqueueOfflineDraft(
                                        title = title,
                                        objective = objective,
                                        kind = kind,
                                        sourceSurface = "horus_android_offline",
                                        constraints = constraints,
                                        acceptanceCriteria = criteria,
                                    )
                                    "HORUS unreachable — saved offline mission draft (${draft.draftId.takeLast(6)})."
                                }
                            } else {
                                val draft = coordinator.prefs.enqueueOfflineDraft(
                                    title = title,
                                    objective = objective,
                                    kind = kind,
                                    sourceSurface = "horus_android_offline",
                                    constraints = constraints,
                                    acceptanceCriteria = criteria,
                                )
                                "Saved offline mission draft (${draft.draftId.takeLast(6)}); will sync on reconnect."
                            }
                        }
                        busy = false
                        onCreated(msg)
                    }
                },
            ) {
                Text(if (busy) "Saving…" else "Launch Mission")
            }
        },
    )
}
