package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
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
    RESEARCH("research", "Research", "Lab"),
    WORKFORCE("workforce", "Workforce", "Team"),
    TERMINAL("terminal", "Terminal", "Term"),
    ISIS("isis", "ISIS Voice", "ISIS"),
    SETTINGS("settings", "Settings", "Setup");

    companion object {
        fun fromId(raw: String?): HorusModeTab =
            entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) } ?: BRIEF
    }
}

object HorusPalette {
    val BgCanvas = Color(0xFF090D13)
    val BgCard = Color(0xFF111722)
    val BgElevated = Color(0xFF182130)
    val BorderSubtle = Color(0xFF233044)
    val AccentCyan = Color(0xFF38BDF8)
    val VerifiedGreen = Color(0xFF34D399)
    val ResearchViolet = Color(0xFFA78BFA)
    val WarningAmber = Color(0xFFF59E0B)
    val ErrorRose = Color(0xFFFB7185)
    val TextPrimary = Color(0xFFE6EDF3)
    val TextMuted = Color(0xFF8B949E)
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
    onSurfaceVariant = HorusPalette.TextMuted,
    error = HorusPalette.ErrorRose,
)

@Composable
fun HorusWorkstationTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = HorusDarkColorScheme, content = content)
}

@Composable
fun SectionCard(
    title: String,
    subtitle: String = "",
    badge: String = "",
    badgeColor: Color = HorusPalette.AccentCyan,
    modifier: Modifier = Modifier,
    trailing: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    Card(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = HorusPalette.BgCard),
        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(title, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, color = HorusPalette.TextPrimary)
                    if (subtitle.isNotBlank()) {
                        Text(subtitle, fontSize = 11.5.sp, color = HorusPalette.TextMuted)
                    }
                }
                if (badge.isNotBlank()) {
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
fun StatusBadge(text: String, color: Color = HorusPalette.AccentCyan) {
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = color.copy(alpha = 0.14f),
        border = BorderStroke(1.dp, color.copy(alpha = 0.45f)),
    ) {
        Text(
            text = text,
            color = color,
            fontSize = 11.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
        )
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
    var executeNow by rememberSaveable { mutableStateOf(false) }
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
                        label = { Text("Research") },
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
                    Text("Start execution session immediately", fontSize = 13.sp)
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
                                    "Mission $mid registered in HORUS."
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
                Text(if (busy) "Saving…" else "Create Mission")
            }
        },
    )
}
