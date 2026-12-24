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
import androidx.compose.material3.Shapes
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Typography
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
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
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

enum class HorusModeTab(
    val id: String,
    val label: String,
    val shortLabel: String,
    val category: String,
    val description: String,
) {
    CHAT("chat", "Chat", "Chat", "Core Workspaces", "Ask HORUS and continue the conversation"),
    WORKSTATION("workstation", "Workspace", "Workspace", "Core Workspaces", "Hinge-adaptive editor, verifier & EQD gates"),
    TERMINAL("terminal", "Linux Terminal", "Term", "Core Workspaces", "Interactive POSIX shell, ANSI output & auto-fix"),
    IDE("ide", "Antigravity IDE", "IDE", "Core Workspaces", "DNA-Lang & OpenQASM 3.0 editor, simulator & research lab"),
    WORKFORCE("workforce", "Workforce & EQD", "EQD", "Core Workspaces", "Release scorecard gauge, 128-state Rule Lab & THOTH"),
    BRIEF("brief", "Daily Brief", "Brief", "Operations & AI", "Mission telemetry, sprint backlog & local node health"),
    INTELLIGENCE("intelligence", "Dual Intelligence", "Intel", "Operations & AI", "Side-by-side Analyst A vs Analyst B local inference"),
    DEVELOPER("developer", "Developer Agent", "Dev", "Operations & AI", "Repository missions, diffs & session checkpoints"),
    ISIS("isis", "ISIS Voice", "ISIS", "Voice & System", "Spoken dictation, readouts & capture"),
    SETTINGS("settings", "Workstation Setup", "Setup", "Voice & System", "Node Alpha/Beta pairing, 12GB models & NEXUS IME");

    companion object {
        /** Chat, Workspace, Terminal, IDE; everything else is under More (both postures). */
        val PRIMARY_COMPACT_TABS: List<HorusModeTab> = listOf(
            CHAT,
            WORKSTATION,
            TERMINAL,
            IDE,
        )

        val SECONDARY_DRAWER_TABS: List<HorusModeTab> = listOf(
            WORKFORCE,
            BRIEF,
            INTELLIGENCE,
            DEVELOPER,
            ISIS,
            SETTINGS,
        )

        fun fromId(raw: String?): HorusModeTab =
            if (raw?.trim().equals("research", ignoreCase = true)) IDE // Research Lab now lives inside the IDE
            else entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) } ?: WORKSTATION
    }
}

object HorusFonts {
    val Display = FontFamily(
        Font(R.font.space_grotesk, FontWeight.Normal),
        Font(R.font.space_grotesk, FontWeight.Medium),
        Font(R.font.space_grotesk, FontWeight.SemiBold),
        Font(R.font.space_grotesk, FontWeight.Bold),
    )

    val Body = FontFamily(
        Font(R.font.plus_jakarta_sans, FontWeight.Normal),
        Font(R.font.plus_jakarta_sans, FontWeight.Medium),
        Font(R.font.plus_jakarta_sans, FontWeight.SemiBold),
        Font(R.font.plus_jakarta_sans, FontWeight.Bold),
    )

    val Mono = FontFamily(
        Font(R.font.jetbrains_mono, FontWeight.Normal),
        Font(R.font.jetbrains_mono, FontWeight.Medium),
        Font(R.font.jetbrains_mono, FontWeight.SemiBold),
        Font(R.font.jetbrains_mono, FontWeight.Bold),
    )
}

object HorusPalette {
    val BgCanvas = Color(0xFF05080E)
    val BgCard = Color(0xFF0B111C)
    val BgElevated = Color(0xFF111A2B)
    val BgInteractive = Color(0xFF17243A)
    val BgCode = Color(0xFF03060A)
    val BorderSubtle = Color(0xFF1E2D45)
    val BorderAccent = Color(0xFF2B527E)
    val KeycapHighlight = Color(0xFF2B4366)
    val KeycapShadow = Color(0xFF020408)
    val AccentCyan = Color(0xFF38BDF8)
    val VerifiedGreen = Color(0xFF34D399)
    val ResearchViolet = Color(0xFFA78BFA)
    val WarningAmber = Color(0xFFF59E0B)
    val ErrorRose = Color(0xFFFB7185)
    val TextPrimary = Color(0xFFEFF4FB)
    val TextSecondary = Color(0xFFBAC7D8)
    val TextMuted = Color(0xFF7B8CA2)
}

private val HorusDarkColorScheme = darkColorScheme(
    primary = HorusPalette.AccentCyan,
    onPrimary = Color(0xFF03131D),
    primaryContainer = Color(0xFF0E2A42),
    onPrimaryContainer = HorusPalette.TextPrimary,
    secondary = HorusPalette.VerifiedGreen,
    onSecondary = Color(0xFF031A12),
    secondaryContainer = Color(0xFF0D2E24),
    onSecondaryContainer = HorusPalette.TextPrimary,
    tertiary = HorusPalette.ResearchViolet,
    onTertiary = Color(0xFF160B2E),
    background = HorusPalette.BgCanvas,
    onBackground = HorusPalette.TextPrimary,
    surface = HorusPalette.BgCanvas,
    onSurface = HorusPalette.TextPrimary,
    surfaceContainer = HorusPalette.BgCard,
    surfaceContainerHigh = HorusPalette.BgElevated,
    surfaceVariant = HorusPalette.BgCard,
    onSurfaceVariant = HorusPalette.TextSecondary,
    outline = HorusPalette.BorderSubtle,
    outlineVariant = HorusPalette.BorderAccent,
    error = HorusPalette.ErrorRose,
)

private val HorusTypography = Typography(
    displayLarge = TextStyle(fontFamily = HorusFonts.Display, fontWeight = FontWeight.Bold, fontSize = 34.sp, lineHeight = 40.sp, letterSpacing = (-0.5).sp),
    displayMedium = TextStyle(fontFamily = HorusFonts.Display, fontWeight = FontWeight.Bold, fontSize = 28.sp, lineHeight = 34.sp, letterSpacing = (-0.25).sp),
    headlineMedium = TextStyle(fontFamily = HorusFonts.Display, fontWeight = FontWeight.SemiBold, fontSize = 22.sp, lineHeight = 28.sp),
    headlineSmall = TextStyle(fontFamily = HorusFonts.Display, fontWeight = FontWeight.SemiBold, fontSize = 18.sp, lineHeight = 24.sp),
    titleLarge = TextStyle(fontFamily = HorusFonts.Display, fontWeight = FontWeight.SemiBold, fontSize = 17.sp, lineHeight = 22.sp),
    titleMedium = TextStyle(fontFamily = HorusFonts.Display, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 20.sp),
    titleSmall = TextStyle(fontFamily = HorusFonts.Body, fontWeight = FontWeight.SemiBold, fontSize = 13.5.sp, lineHeight = 18.sp),
    bodyLarge = TextStyle(fontFamily = HorusFonts.Body, fontWeight = FontWeight.Normal, fontSize = 14.5.sp, lineHeight = 21.sp),
    bodyMedium = TextStyle(fontFamily = HorusFonts.Body, fontWeight = FontWeight.Normal, fontSize = 13.sp, lineHeight = 19.sp),
    bodySmall = TextStyle(fontFamily = HorusFonts.Body, fontWeight = FontWeight.Normal, fontSize = 11.5.sp, lineHeight = 16.sp),
    labelLarge = TextStyle(fontFamily = HorusFonts.Body, fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp, lineHeight = 16.sp),
    labelMedium = TextStyle(fontFamily = HorusFonts.Mono, fontWeight = FontWeight.Medium, fontSize = 11.sp, lineHeight = 15.sp),
    labelSmall = TextStyle(fontFamily = HorusFonts.Mono, fontWeight = FontWeight.Medium, fontSize = 10.sp, lineHeight = 14.sp),
)

private val HorusShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(10.dp),
    medium = RoundedCornerShape(14.dp),
    large = RoundedCornerShape(18.dp),
    extraLarge = RoundedCornerShape(24.dp),
)

@Composable
fun HorusWorkstationTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = HorusDarkColorScheme,
        typography = HorusTypography,
        shapes = HorusShapes,
        content = content,
    )
}

/**
 * Deterministic line/column <-> character-offset mapping for code editors and
 * terminal-to-editor diagnostic jumping.
 */
object EditorLineCursorMetrics {
    data class CursorPosition(
        val line1Based: Int,
        val column1Based: Int,
        val totalLines: Int,
    )

    fun resolveCursor(text: String, offset: Int): CursorPosition {
        val clamped = offset.coerceIn(0, text.length)
        var line = 1
        var lastNewlineIdx = -1
        for (i in 0 until clamped) {
            if (text[i] == '\n') {
                line++
                lastNewlineIdx = i
            }
        }
        val col = clamped - lastNewlineIdx
        val total = text.count { it == '\n' } + 1
        return CursorPosition(line1Based = line, column1Based = col, totalLines = total)
    }

    fun offsetForLineAndColumn(text: String, targetLine1Based: Int, targetCol1Based: Int = 1): Int {
        if (text.isEmpty() || targetLine1Based <= 1) {
            val firstLineEnd = text.indexOf('\n').let { if (it < 0) text.length else it }
            return (targetCol1Based - 1).coerceIn(0, firstLineEnd)
        }
        var currentLine = 1
        var lineStart = 0
        for (i in text.indices) {
            if (text[i] == '\n') {
                currentLine++
                lineStart = i + 1
                if (currentLine == targetLine1Based) break
            }
        }
        if (currentLine < targetLine1Based) return text.length
        val lineEnd = text.indexOf('\n', lineStart).let { if (it < 0) text.length else it }
        return (lineStart + (targetCol1Based - 1).coerceAtLeast(0)).coerceIn(lineStart, lineEnd)
    }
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
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .drawBehind {
                    drawRect(
                        brush = Brush.verticalGradient(
                            colors = listOf(
                                badgeColor.copy(alpha = 0.06f),
                                Color.Transparent,
                            ),
                            startY = 0f,
                            endY = 88f,
                        )
                    )
                    drawLine(
                        brush = Brush.horizontalGradient(
                            colors = listOf(
                                badgeColor.copy(alpha = 0.55f),
                                accentBorder.copy(alpha = 0.25f),
                                Color.Transparent,
                            )
                        ),
                        start = Offset(0f, 0f),
                        end = Offset(size.width * 0.72f, 0f),
                        strokeWidth = 2.5f,
                    )
                }
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(
                        text = title,
                        fontFamily = HorusFonts.Display,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 15.5.sp,
                        color = HorusPalette.TextPrimary,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (subtitle.isNotBlank()) {
                        Text(
                            text = subtitle,
                            fontFamily = HorusFonts.Body,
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
                fontSize = 10.5.sp,
                fontFamily = HorusFonts.Mono,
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
                border = BorderStroke(1.dp, m.accent.copy(alpha = 0.36f)),
            ) {
                Column(
                    modifier = Modifier
                        .drawBehind {
                            drawCircle(
                                color = m.accent.copy(alpha = 0.08f),
                                radius = size.minDimension * 0.7f,
                                center = Offset(size.width * 0.85f, size.height * 0.2f),
                            )
                        }
                        .padding(horizontal = 10.dp, vertical = 9.dp),
                ) {
                    Text(
                        text = m.value,
                        color = m.accent,
                        fontWeight = FontWeight.Bold,
                        fontFamily = HorusFonts.Display,
                        fontSize = 16.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = m.label,
                        color = HorusPalette.TextMuted,
                        fontFamily = HorusFonts.Body,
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
                label = { Text(label, fontFamily = HorusFonts.Body, fontSize = 11.5.sp) },
            )
        }
    }
}

private sealed interface AiTextSegment {
    data class Prose(val text: String) : AiTextSegment
    data class CodeBlock(val language: String, val code: String) : AiTextSegment
}

private fun parseAiSegments(raw: String): List<AiTextSegment> {
    val clean = HorusReasoningFilter.stripAllReasoningBlocks(raw, preserveCodeSpans = true).trim()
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
                                        fontFamily = HorusFonts.Display,
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 14.sp,
                                        color = HorusPalette.AccentCyan,
                                    )
                                    trimmed.startsWith("## ") || trimmed.startsWith("# ") -> Text(
                                        trimmed.trimStart('#', ' '),
                                        fontFamily = HorusFonts.Display,
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 15.sp,
                                        color = HorusPalette.TextPrimary,
                                    )
                                    trimmed.startsWith("- ") || trimmed.startsWith("* ") || trimmed.startsWith("• ") -> {
                                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                            Text("•", color = HorusPalette.AccentCyan, fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                                            Text(
                                                trimmed.drop(2).trim().replace("**", ""),
                                                fontFamily = HorusFonts.Body,
                                                fontSize = 13.5.sp,
                                                lineHeight = 19.sp,
                                                color = HorusPalette.TextPrimary,
                                            )
                                        }
                                    }
                                    else -> Text(
                                        line.replace("**", ""),
                                        fontFamily = HorusFonts.Body,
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
                                        fontFamily = HorusFonts.Mono,
                                        color = HorusPalette.AccentCyan,
                                        modifier = Modifier.weight(1f),
                                    )
                                    TextButton(onClick = { copyToClipboard(context, "HORUS Code", seg.code) }) {
                                        Text("Copy", fontSize = 11.sp)
                                    }
                                }
                                Text(
                                    text = seg.code,
                                    fontFamily = HorusFonts.Mono,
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
        containerColor = HorusPalette.BgCard,
        title = { Text("Promote to HORUS Mission", fontFamily = HorusFonts.Display) },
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
