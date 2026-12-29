package org.horus.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings
import android.view.inputmethod.InputMethodManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.HORUS_LOCAL_PORT
import org.osiris.android.sdk.HorusDiscovery
import org.osiris.android.sdk.HorusNodeEndpoint
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.SubstrateRoutingMode
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str
import org.osiris.android.sdk.strList

/**
 * Phase F: Workforce Mode (Persistent employees, competencies, THOTH qualifications, EQD reviews, validated lessons).
 */
@Composable
fun WorkforceScreen(
    coordinator: HorusWorkstationCoordinator,
    initialSection: String = "roster",
    onPromoteSeed: ((MissionDraftSeed) -> Unit)? = null,
) {
    val scope = rememberCoroutineScope()
    var activeSection by rememberSaveable(initialSection) { mutableStateOf(initialSection) }
    var payload by remember { mutableStateOf<JsonObject?>(null) }
    var missions by remember { mutableStateOf(listOf<JsonObject>()) }
    var loading by remember { mutableStateOf(false) }
    var actionBusy by remember { mutableStateOf(false) }
    var actionFeedback by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reloadTick by remember { mutableIntStateOf(0) }

    LaunchedEffect(reloadTick) {
        loading = true
        withContext(Dispatchers.IO) {
            runCatching {
                val sdk = coordinator.requireSdk()
                payload = sdk.workforceOverview()
                missions = sdk.missions().arr("missions")
                error = null
            }.onFailure { error = it.message }
        }
        loading = false
    }

    val agents = payload?.arr("agents").orEmpty()
    val assignments = payload?.arr("assignments").orEmpty()
    val thothCourses = payload?.obj("thoth")?.arr("courses").orEmpty()
    val eqdReviews = payload?.obj("eqd")?.arr("component_reviews").orEmpty()
    val lessons = payload?.arr("validated_lessons").orEmpty()
    val openMissions = missions.filter { it.str("status") in setOf("queued", "claimed", "running", "paused") }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                for ((secId, secLabel) in listOf(
                    "roster" to "Roster & THOTH",
                    "scorecard" to "Release Scorecard (v1.1)",
                    "rule_lab" to "128-State employee.dna Lab",
                    "copilot_radar" to "Copilot 2.0 & Radar",
                )) {
                    FilterChip(
                        selected = activeSection == secId,
                        onClick = { activeSection = secId },
                        label = { Text(secLabel, fontWeight = FontWeight.SemiBold, fontSize = 12.sp) },
                    )
                }
            }
        }

        if (activeSection == "scorecard") {
            item {
                HorusConfigurableScorecardPanel()
            }
            return@LazyColumn
        }

        if (activeSection == "rule_lab") {
            item {
                HorusEmployeeDnaRuleLabPanel(onPromoteMission = onPromoteSeed)
            }
            return@LazyColumn
        }

        if (activeSection == "copilot_radar") {
            item {
                HorusCopilotResearchWorkbenchPanel(
                    coordinator = coordinator,
                    onPromoteMission = onPromoteSeed,
                )
            }
            return@LazyColumn
        }

        item {
            KpiMetricRow(
                metrics = listOf(
                    KpiMetric("Specialists", "${agents.size}", HorusPalette.AccentCyan),
                    KpiMetric("Assignments", "${assignments.size}", HorusPalette.WarningAmber),
                    KpiMetric("THOTH Courses", "${thothCourses.size}", HorusPalette.ResearchViolet),
                    KpiMetric("EQD Reviews", "${eqdReviews.size}", HorusPalette.VerifiedGreen),
                )
            )
        }

        item {
            SectionCard(
                title = "HORUS Workforce, THOTH & EQD Operations",
                subtitle = "Recruit local specialists, seed THOTH courses & run independent EQD checks",
                badge = if (actionBusy || loading) "SYNCING" else "ONLINE",
                badgeColor = HorusPalette.VerifiedGreen,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        enabled = !actionBusy,
                        onClick = {
                            actionBusy = true
                            error = null
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val res = coordinator.requireSdk().workforceAction("bootstrap")
                                        payload = res.obj("overview")
                                        val added = res.strList("created_agents").size
                                        actionFeedback = if (added > 0) {
                                            "Recruited $added local HORUS specialist(s) and seeded THOTH courses."
                                        } else {
                                            "Workforce roster & THOTH catalog verified up to date."
                                        }
                                    }.onFailure { error = it.message }
                                }
                                actionBusy = false
                            }
                        },
                    ) {
                        Text(if (agents.isEmpty()) "⚡ Initialize Workforce & THOTH" else "Sync Roster & THOTH")
                    }

                    OutlinedButton(
                        enabled = !actionBusy,
                        onClick = {
                            actionBusy = true
                            error = null
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val res = coordinator.requireSdk().workforceAction("eqd_check")
                                        payload = res.obj("overview")
                                        val checks = res.obj("checks")
                                        actionFeedback = "EQD Verdict: ${res.str("verdict").uppercase()} • " +
                                            "${checks.int("py_file_count")} Python files scanned • " +
                                            "${checks.int("passed_tests")} tests passed"
                                    }.onFailure { error = it.message }
                                }
                                actionBusy = false
                            }
                        },
                    ) { Text("✓ Run Independent EQD Check") }

                    TextButton(onClick = { reloadTick++ }, enabled = !loading && !actionBusy) { Text("Refresh") }
                }
                if (loading || actionBusy) LinearProgressIndicator(Modifier.fillMaxWidth())
                actionFeedback?.let { Text(it, color = HorusPalette.VerifiedGreen, fontSize = 12.sp) }
                error?.let { Text(it, color = HorusPalette.ErrorRose, fontSize = 12.sp) }
            }
        }

        item {
            SectionCard(
                title = "Qualified HORUS Employees",
                subtitle = "Persistent local identities bound to on-device Ollama models",
                badge = "${agents.size} employees",
            ) {
                if (agents.isEmpty()) {
                    Text(
                        "Tap 'Initialize Workforce & THOTH' above to enlist HORUS-Architect, HORUS-Implementer, HORUS-QCA-Verifier, and HORUS-Quantum-Analyst.",
                        fontSize = 12.5.sp,
                        color = HorusPalette.TextSecondary,
                    )
                }
                for (ag in agents) {
                    val agId = ag.str("agent_id")
                    val targetMission = openMissions.firstOrNull()
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = HorusPalette.BgElevated,
                        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    ag.str("display_name").ifBlank { agId },
                                    fontSize = 13.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    modifier = Modifier.weight(1f),
                                )
                                StatusBadge(ag.str("status", "ready").uppercase(), HorusPalette.AccentCyan)
                            }
                            Text(
                                "${ag.str("role", "engineer")} • Model: ${ag.str("base_model", "local")}",
                                fontSize = 11.5.sp,
                                fontFamily = FontFamily.Monospace,
                                color = HorusPalette.TextMuted,
                            )
                            if (targetMission != null) {
                                val tid = targetMission.str("task_id")
                                TextButton(
                                    enabled = !actionBusy,
                                    onClick = {
                                        actionBusy = true
                                        scope.launch {
                                            withContext(Dispatchers.IO) {
                                                runCatching {
                                                    val res = coordinator.requireSdk().workforceAction(
                                                        action = "assign_mission",
                                                        agentId = agId,
                                                        taskId = tid,
                                                    )
                                                    payload = res.obj("overview")
                                                    actionFeedback = "Assigned ${targetMission.str("title")} to ${ag.str("display_name")}."
                                                }.onFailure { error = it.message }
                                            }
                                            actionBusy = false
                                        }
                                    },
                                ) {
                                    Text("Assign: ${targetMission.str("title").take(38)}", fontSize = 11.5.sp)
                                }
                            }
                        }
                    }
                }
            }
        }

        item {
            SectionCard(
                title = "Active & Historical Mission Assignments",
                subtitle = "Workforce dispatcher execution ledger",
                badge = "${assignments.size} records",
            ) {
                if (assignments.isEmpty()) {
                    Text("No mission assignments recorded yet.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
                for (a in assignments.take(8)) {
                    Text(
                        "• ${a.str("task_description").ifBlank { a.str("task_id") }} → ${a.str("agent_id")} [${a.str("status").uppercase()}]",
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }

        item {
            SectionCard(
                title = "THOTH Qualification & Validated Lessons",
                subtitle = "Institutional memory retained across sessions",
                badge = "${thothCourses.size} courses • ${lessons.size} lessons",
                badgeColor = HorusPalette.ResearchViolet,
            ) {
                for (c in thothCourses.take(6)) {
                    Text("• ${c.str("title").ifBlank { c.str("slug") }} (${c.str("slug")})", fontSize = 12.5.sp)
                }
                for (l in lessons.take(5)) {
                    Text("✓ Lesson: ${l.str("summary").ifBlank { l.str("title") }}", fontSize = 12.5.sp, color = HorusPalette.VerifiedGreen)
                }
                if (thothCourses.isEmpty() && lessons.isEmpty()) {
                    Text("Initialize Workforce & THOTH above to seed HORUS-PQE, HORUS-QCA, and Python Foundations courses.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
            }
        }

        item {
            SectionCard(
                title = "EQD Independent Acceptance Evaluations",
                subtitle = "Engineering Quality Directorate receipts (implementing models never self-certify)",
                badge = "${eqdReviews.size} reviews",
                badgeColor = HorusPalette.VerifiedGreen,
            ) {
                if (eqdReviews.isEmpty()) {
                    Text("Tap 'Run Independent EQD Check' above to verify workspace AST, secret hygiene, and regression tests.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
                for (r in eqdReviews.take(6)) {
                    val v = r.str("verdict", r.str("status")).uppercase()
                    val vCol = if (v == "ACCEPTED") HorusPalette.VerifiedGreen else HorusPalette.WarningAmber
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        StatusBadge(v, vCol)
                        Text(
                            "${r.str("component_id")} @ ${r.str("source_revision").take(8)} (${r.str("review_id").takeLast(8)})",
                            fontSize = 12.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }
            }
        }
    }
}

/**
 * Phase F: Terminal Mode (Interactive HORUS Intelligent Linux Terminal + Termux ARM64 shell launcher).
 */
@Composable
fun TerminalScreen(
    coordinator: HorusWorkstationCoordinator,
    activeSessionId: String?,
    workspaceBuffers: Map<String, String> = emptyMap(),
    onJumpToEditorLocation: ((filePath: String, line1Based: Int, col1Based: Int) -> Unit)? = null,
    onPromoteSeed: ((MissionDraftSeed) -> Unit)? = null,
) {
    val context = LocalContext.current
    var repoFolder by rememberSaveable { mutableStateOf(coordinator.prefs.termuxRepoFolder) }
    var feedback by remember { mutableStateOf<String?>(null) }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            SectionCard(
                title = "HORUS Intelligent Linux Terminal",
                subtitle = "Streaming POSIX sh + HORUS runtime • ANSI SGR • Automated Error Diagnostics & Auto-Fix",
                badge = if (activeSessionId != null) "SESSION BOUND" else "SANDBOX READY",
                badgeColor = HorusPalette.VerifiedGreen,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                HorusIntelligentTerminalPanel(
                    coordinator = coordinator,
                    activeSessionId = activeSessionId,
                    workspaceBuffers = workspaceBuffers,
                    compactPane = false,
                    onJumpToEditorLocation = onJumpToEditorLocation,
                    onPromoteMission = onPromoteSeed,
                )
            }
        }

        item {
            SectionCard(
                title = "Node Alpha Termux ARM64 Shell (Fold 8)",
                subtitle = "Launch external Termux interactive shell or background local HORUS daemon",
                badge = "TERMUX BRIDGE",
                badgeColor = HorusPalette.AccentCyan,
            ) {
                OutlinedTextField(
                    value = repoFolder,
                    onValueChange = {
                        repoFolder = it
                        coordinator.prefs.termuxRepoFolder = it
                    },
                    label = { Text("Termux workspace directory (under ~/)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        feedback = openTermuxInteractive(context, repoFolder) ?: "Opened Termux."
                    }) { Text("Open Termux App") }
                    OutlinedButton(onClick = {
                        feedback = startServerInTermux(context, repoFolder) ?: "Dispatched horus serve in Termux."
                    }) { Text("Start Local HORUS") }
                }
                feedback?.let { Text(it, color = HorusPalette.AccentCyan, fontSize = 12.sp) }
            }
        }
    }
}

/**
 * ISIS Voice Interface (On-device speech dictation + spoken engineering briefings).
 */
@Composable
fun IsisScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onRouteDraftToTab: (HorusModeTab, String) -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val context = LocalContext.current
    val voiceState by isis.state.collectAsState()
    val scope = rememberCoroutineScope()
    var transcriptDraft by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            transcriptDraft = (transcriptDraft + "\n" + incomingDraft).trim()
            onConsumeIncomingDraft()
        }
    }
    var spokenAnswer by rememberSaveable { mutableStateOf("") }
    var answerModel by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }

    val micPermLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            isis.startListening { recognized ->
                transcriptDraft = if (transcriptDraft.isBlank()) recognized else "$transcriptDraft $recognized"
            }
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            SectionCard(
                title = "ISIS Spoken Engineering Interface",
                subtitle = "On-device speech recognition & local Ollama synthesis • Never executes unreviewed edits",
                badge = if (voiceState.listening) "LISTENING" else if (voiceState.speaking) "SPEAKING" else "READY",
                badgeColor = if (voiceState.listening) HorusPalette.VerifiedGreen else HorusPalette.ResearchViolet,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        onClick = {
                            if (voiceState.listening) {
                                isis.stopListening()
                            } else {
                                micPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
                            }
                        },
                    ) {
                        Text(if (voiceState.listening) "■ Stop Microphone" else "🎤 Tap to Speak")
                    }
                    if (voiceState.speaking) {
                        OutlinedButton(onClick = { isis.stopSpeaking() }) { Text("Mute Audio") }
                    }
                    OutlinedButton(onClick = {
                        scope.launch {
                            val text = withContext(Dispatchers.IO) {
                                val brief = runCatching {
                                    coordinator.requireSdk(WorkloadCapability.DAILY_BRIEF_TELEMETRY).dailyBrief()
                                }.getOrNull() ?: coordinator.prefs.loadCachedBrief().first
                                val cards = brief?.obj("cards") ?: JsonObject(emptyMap())
                                val mCount = cards.obj("missions").arr("items").size
                                val modelsCount = cards.obj("local_models").int("count")
                                val agile = agileBriefStatus(cards.obj("agile_backlog"))
                                "HORUS workstation nominal with $modelsCount local Ollama models online. $mCount tracked missions. ${agile.summary}. ${agile.focus}."
                            }
                            spokenAnswer = text
                            answerModel = "deterministic-brief"
                            isis.speak(text)
                        }
                    }) { Text("🔊 Read Operations Brief") }
                }

                QuickPromptRow(
                    prompts = listOf(
                        "Status summary" to "Give me a 3-sentence spoken status briefing on dual-substrate Node Alpha and Node Beta capabilities.",
                        "Explain bwrap" to "Explain in 3 concise spoken sentences how HORUS isolates tool execution using bubblewrap.",
                        "Bell circuit check" to "State in 3 spoken sentences what a 1,000-shot Bell pair parity histogram verifies.",
                    ),
                    onSelect = { transcriptDraft = it },
                )

                if (voiceState.partialTranscript.isNotBlank()) {
                    Text("Hearing: ${voiceState.partialTranscript}…", color = HorusPalette.AccentCyan, fontSize = 13.sp)
                }
                voiceState.lastError?.let { Text(it, color = HorusPalette.WarningAmber, fontSize = 12.sp) }

                OutlinedTextField(
                    value = transcriptDraft,
                    onValueChange = { transcriptDraft = it },
                    label = { Text("Editable ISIS voice transcript or question") },
                    minLines = 3,
                    maxLines = 6,
                    modifier = Modifier.fillMaxWidth(),
                )

                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        enabled = !busy && transcriptDraft.isNotBlank(),
                        onClick = {
                            val q = transcriptDraft.trim()
                            busy = true
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val res = coordinator.requireSdk(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                                            .infer(
                                                prompt = q,
                                                systemPrompt = "Answer concisely in 2-4 clear sentences suitable for spoken engineering readout.",
                                                model = coordinator.prefs.primaryModel,
                                                maxTokens = 320,
                                            )
                                        val ans = res.str("text")
                                        spokenAnswer = ans
                                        answerModel = res.str("model")
                                        if (coordinator.prefs.isisAutoSpeak) {
                                            isis.speak(ans)
                                        }
                                    }.onFailure { spokenAnswer = it.message ?: "Unable to reach local model." }
                                }
                                busy = false
                            }
                        },
                    ) { Text(if (busy) "Thinking…" else "✨ Ask ISIS") }

                    OutlinedButton(
                        enabled = transcriptDraft.isNotBlank(),
                        onClick = {
                            val d = transcriptDraft
                            transcriptDraft = ""
                            onRouteDraftToTab(HorusModeTab.INTELLIGENCE, d)
                        },
                    ) { Text("→ Intelligence") }

                    OutlinedButton(
                        enabled = transcriptDraft.isNotBlank(),
                        onClick = {
                            val d = transcriptDraft
                            transcriptDraft = ""
                            onRouteDraftToTab(HorusModeTab.DEVELOPER, d)
                        },
                    ) { Text("→ Developer") }

                    OutlinedButton(
                        enabled = transcriptDraft.isNotBlank(),
                        onClick = {
                            onPromoteSeed(MissionDraftSeed(title = transcriptDraft.take(56), objective = transcriptDraft))
                        },
                    ) { Text("→ Mission") }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                if (spokenAnswer.isNotBlank()) {
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        if (answerModel.isNotBlank()) {
                            StatusBadge("ISIS • $answerModel", HorusPalette.ResearchViolet)
                        }
                        Spacer(Modifier.weight(1f))
                        TextButton(onClick = { isis.speak(spokenAnswer) }) { Text("Replay Audio") }
                        TextButton(onClick = { copyToClipboard(context, "ISIS Reply", spokenAnswer) }) { Text("Copy") }
                    }
                    FormattedAiMessage(spokenAnswer)
                }
            }
        }
    }
}

/**
 * Phase F, J & K: Unified Settings for Dual-Substrate Routing, Workstation Pairing, Termux Node Alpha,
 * Safe Chip-Based Local Model Selection, Live AI Self-Test, NEXUS Keyboard, and Ambient Display.
 */
@Composable
internal fun SettingsScreen(
    updateLauncher: AndroidUpdateLauncher,
    coordinator: HorusWorkstationCoordinator,
    connectivity: NodeConnectivitySnapshot?,
    onConnectivityChanged: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var routingMode by remember { mutableStateOf(coordinator.prefs.routingMode) }
    var pairCode by rememberSaveable { mutableStateOf("") }
    var pairHost by rememberSaveable { mutableStateOf("") }
    var alphaToken by rememberSaveable { mutableStateOf(coordinator.prefs.loadAlphaEndpoint()?.token.orEmpty()) }
    var primaryModel by rememberSaveable { mutableStateOf(coordinator.prefs.primaryModel) }
    var secondaryModel by rememberSaveable { mutableStateOf(coordinator.prefs.secondaryModel) }
    var redactAmbient by remember { mutableStateOf(coordinator.prefs.ambientPrivacyRedact) }
    var liveNotif by remember { mutableStateOf(coordinator.prefs.liveMissionNotification) }
    var autoSpeak by remember { mutableStateOf(coordinator.prefs.isisAutoSpeak) }
    var knownModels by remember { mutableStateOf(listOf<String>()) }
    var recommendedPair by remember { mutableStateOf(listOf<String>()) }
    var busy by remember { mutableStateOf(false) }
    var testingAi by remember { mutableStateOf(false) }
    var aiTestReport by remember { mutableStateOf<String?>(null) }
    var message by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        withContext(Dispatchers.IO) {
            runCatching {
                val res = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT).first?.models()
                knownModels = res?.strList("models").orEmpty()
                recommendedPair = res?.strList("recommended_dual_pair").orEmpty()
                if (knownModels.isNotEmpty()) {
                    if (primaryModel.isBlank() || primaryModel !in knownModels) {
                        primaryModel = recommendedPair.firstOrNull() ?: knownModels.first()
                        coordinator.prefs.primaryModel = primaryModel
                    }
                    if (secondaryModel.isBlank() || secondaryModel !in knownModels) {
                        secondaryModel = recommendedPair.getOrNull(1) ?: knownModels.first()
                        coordinator.prefs.secondaryModel = secondaryModel
                    }
                }
            }
        }
    }

    fun executePairing() {
        busy = true
        message = null
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    val ep = HorusDiscovery.pairWithWorkstation(pairCode, pairHost, Build.MODEL)
                    coordinator.prefs.saveBetaEndpoint(ep)
                    message = "Paired with Node Beta at ${ep.host}:${ep.port}."
                    pairCode = ""
                }.onFailure { message = it.message }
            }
            busy = false
            onConnectivityChanged()
        }
    }

    val localNetPerm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) executePairing() else message = "Local network permission is needed for Wi-Fi workstation discovery."
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item(key = "quantum-agent-lab") {
            Button(
                modifier = Modifier.fillMaxWidth(),
                onClick = { QuantumLabActivity.open(context, account = true) },
            ) { Text("Quantum Agent Lab · Sign in to Nexus") }
        }
        item(key = "app-updates") { AndroidUpdateCard(updateLauncher) }
        item(key = "neon-gateway") { NeonSetupCard() }
        item {
            SectionCard(
                title = "Dual-Substrate Routing & Live AI Self-Test",
                subtitle = connectivity?.activeDecision?.reason ?: "Capability-based local routing • Zero cloud fallback",
                badge = if (connectivity?.betaOnline == true) "BETA ONLINE" else "ALPHA LOCAL",
                badgeColor = if (connectivity?.betaOnline == true) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    for ((mode, label) in listOf(
                        SubstrateRoutingMode.AUTO_CAPABILITY to "Auto Capability",
                        SubstrateRoutingMode.NODE_BETA_WORKSTATION to "Node Beta (PC)",
                        SubstrateRoutingMode.NODE_ALPHA_LOCAL_ONLY to "Node Alpha Only",
                    )) {
                        FilterChip(
                            selected = routingMode == mode,
                            onClick = {
                                routingMode = mode
                                coordinator.prefs.routingMode = mode
                                onConnectivityChanged()
                            },
                            label = { Text(label) },
                        )
                    }
                }
                Text(
                    "Node Beta: ${connectivity?.betaHost ?: "unpaired"} (${if (connectivity?.betaOnline == true) "reachable" else "offline"})\n" +
                        "Node Alpha Ollama: ${if (connectivity?.alphaOllamaOnline == true) "online" else "standby"} • " +
                        "Offline queue: ${connectivity?.offlineQueueCount ?: 0} draft(s)",
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                    color = HorusPalette.TextSecondary,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        enabled = !testingAi,
                        onClick = {
                            testingAi = true
                            aiTestReport = null
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val res = coordinator.requireSdk(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                                            .infer(
                                                prompt = "Reply with exact text: HORUS LOCAL AI READY.",
                                                model = primaryModel,
                                                maxTokens = 32,
                                            )
                                        aiTestReport = "✓ Verified ${res.str("model")} (${res.int("latency_ms")} ms • ${res.str("capability_class")}) → ${res.str("text").take(80)}"
                                    }.onFailure { err ->
                                        aiTestReport = "✗ Failed: ${err.message}"
                                    }
                                }
                                testingAi = false
                            }
                        },
                    ) { Text(if (testingAi) "Pinging Local Ollama…" else "⚡ Test Local AI Now") }

                    if ((connectivity?.offlineQueueCount ?: 0) > 0) {
                        OutlinedButton(onClick = {
                            scope.launch {
                                val synced = withContext(Dispatchers.IO) { coordinator.flushOfflineDrafts() }
                                message = "Synchronized $synced queued offline mission draft(s)."
                                onConnectivityChanged()
                            }
                        }) { Text("Sync Queue") }
                    }
                }
                if (testingAi) LinearProgressIndicator(Modifier.fillMaxWidth())
                aiTestReport?.let { rep ->
                    Text(
                        rep,
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                        color = if (rep.startsWith("✓")) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
                    )
                }
            }
        }

        item {
            SectionCard(
                title = "Local Ollama Model Selection (12 GB VRAM Optimized)",
                subtitle = "Tap chips to pin Analyst A & Analyst B • Never downloads automatically",
                trailing = {
                    if (recommendedPair.isNotEmpty()) {
                        TextButton(onClick = {
                            primaryModel = recommendedPair.first()
                            secondaryModel = recommendedPair.getOrElse(1) { primaryModel }
                            coordinator.prefs.primaryModel = primaryModel
                            coordinator.prefs.secondaryModel = secondaryModel
                            message = "Pinned recommended 12GB pair: $primaryModel + $secondaryModel"
                        }) { Text("Reset Pair") }
                    }
                },
            ) {
                Text("Primary Model (Analyst A & Keyboard Assist): ${primaryModel.ifBlank { "auto" }}", fontSize = 12.5.sp, color = HorusPalette.AccentCyan)
                if (knownModels.isNotEmpty()) {
                    Row(
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        for (m in knownModels) {
                            FilterChip(
                                selected = m == primaryModel,
                                onClick = {
                                    primaryModel = m
                                    coordinator.prefs.primaryModel = m
                                },
                                label = { Text(m, fontSize = 11.sp) },
                            )
                        }
                    }
                }
                Text("Comparison Model (Analyst B): ${secondaryModel.ifBlank { "auto" }}", fontSize = 12.5.sp, color = HorusPalette.ResearchViolet)
                if (knownModels.isNotEmpty()) {
                    Row(
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        for (m in knownModels) {
                            FilterChip(
                                selected = m == secondaryModel,
                                onClick = {
                                    secondaryModel = m
                                    coordinator.prefs.secondaryModel = m
                                },
                                label = { Text(m, fontSize = 11.sp) },
                            )
                        }
                    }
                }
            }
        }

        item {
            SectionCard(
                title = "Pair with Node Beta Workstation",
                subtitle = "Run /pair in HORUS on your PC or plug in USB with horus up --phone",
            ) {
                OutlinedTextField(
                    value = pairCode,
                    onValueChange = { pairCode = it.uppercase() },
                    label = { Text("12-character /pair code") },
                    singleLine = true,
                    textStyle = androidx.compose.ui.text.TextStyle(fontFamily = FontFamily.Monospace, fontSize = 18.sp),
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = pairHost,
                    onValueChange = { pairHost = it.trim() },
                    label = { Text("PC host (leave blank for USB 127.0.0.1 / Wi-Fi scan)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(
                    enabled = !busy && pairCode.count(Char::isLetterOrDigit) == 12,
                    onClick = {
                        if (Build.VERSION.SDK_INT >= 37 && pairHost != "127.0.0.1") {
                            localNetPerm.launch("android.permission.ACCESS_LOCAL_NETWORK")
                        } else {
                            executePairing()
                        }
                    },
                ) { Text(if (busy) "Pairing…" else "Pair Workstation") }
                message?.let { Text(it, color = HorusPalette.AccentCyan, fontSize = 12.sp) }
            }
        }

        item {
            SectionCard(
                title = "Node Alpha Local HORUS (Termux)",
                subtitle = "Token from Termux: cat ~/.horus/serve.token",
            ) {
                OutlinedTextField(
                    value = alphaToken,
                    onValueChange = { alphaToken = it.trim() },
                    label = { Text("Local Termux serve.token") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        enabled = alphaToken.length >= 24,
                        onClick = {
                            coordinator.prefs.saveAlphaEndpoint(
                                HorusNodeEndpoint("127.0.0.1", HORUS_LOCAL_PORT, alphaToken, null)
                            )
                            message = "Saved Node Alpha Termux HORUS endpoint."
                            onConnectivityChanged()
                        },
                    ) { Text("Save Phone Token") }
                    OutlinedButton(onClick = {
                        message = startServerInTermux(context, coordinator.prefs.termuxRepoFolder)
                            ?: "Started HORUS server in Termux."
                    }) { Text("Start in Termux") }
                }
            }
        }

        item {
            SectionCard(
                title = "Android System Integrations, Privacy & Ambient Display",
                subtitle = "Supported Android 17 / Galaxy Z Fold 8 surfaces",
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(
                        checked = redactAmbient,
                        onCheckedChange = {
                            redactAmbient = it
                            coordinator.prefs.ambientPrivacyRedact = it
                            HorusBriefWidgetProvider.refreshAll(context)
                        },
                    )
                    Text("Redact mission titles on Ambient Screen Saver, Lock Screen & Widget", fontSize = 13.sp)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(
                        checked = liveNotif,
                        onCheckedChange = {
                            liveNotif = it
                            coordinator.prefs.liveMissionNotification = it
                        },
                    )
                    Text("Show active mission status pill on Lock Screen / Now Bar", fontSize = 13.sp)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(
                        checked = autoSpeak,
                        onCheckedChange = {
                            autoSpeak = it
                            coordinator.prefs.isisAutoSpeak = it
                        },
                    )
                    Text("ISIS auto-speak spoken query replies", fontSize = 13.sp)
                }
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(onClick = {
                        val imm = context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager
                        imm.showInputMethodPicker()
                    }) { Text("Switch Keyboard (NEXUS)") }

                    OutlinedButton(onClick = {
                        runCatching {
                            context.startActivity(Intent(Settings.ACTION_INPUT_METHOD_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                        }
                    }) { Text("Enable Keyboards") }

                    OutlinedButton(onClick = {
                        runCatching {
                            context.startActivity(Intent(Settings.ACTION_DREAM_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                        }
                    }) { Text("Screen Saver (HORUS Ambient)") }
                }
            }
        }
    }
}
