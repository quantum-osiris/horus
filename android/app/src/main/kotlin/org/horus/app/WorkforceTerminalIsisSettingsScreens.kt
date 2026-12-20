package org.horus.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings
import android.view.inputmethod.InputMethodManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import org.osiris.android.sdk.SubstrateRoutingMode
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str
import org.osiris.android.sdk.strList

/**
 * Phase F: Workforce Mode (Persistent employees, competencies, THOTH qualifications, EQD reviews, validated lessons).
 */
@Composable
fun WorkforceScreen(coordinator: HorusWorkstationCoordinator) {
    var payload by remember { mutableStateOf<JsonObject?>(null) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var reloadTick by remember { mutableIntStateOf(0) }

    LaunchedEffect(reloadTick) {
        loading = true
        withContext(Dispatchers.IO) {
            runCatching {
                payload = coordinator.requireSdk().workforceOverview()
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

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("HORUS Workforce, THOTH & EQD", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                OutlinedButton(onClick = { reloadTick++ }, enabled = !loading) { Text("Refresh") }
            }
            if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            error?.let { Text(it, color = HorusPalette.WarningAmber, fontSize = 12.sp) }
        }

        item {
            SectionCard(
                title = "Qualified HORUS Employees",
                subtitle = "Persistent identities, responsibilities & competency records",
                badge = "${agents.size} employees",
            ) {
                if (agents.isEmpty()) {
                    Text("No registered workforce agents in the current database.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
                for (ag in agents) {
                    Text(
                        "• ${ag.str("display_name").ifBlank { ag.str("agent_id") }} (${ag.str("role", "engineer")}) — ${ag.str("status", "ready")}",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                    )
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
                    Text("No workforce assignments dispatched yet.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
                for (a in assignments.take(8)) {
                    Text(
                        "• ${a.str("assignment_id").ifBlank { a.str("task_id") }} → ${a.str("agent_id")} [${a.str("status")}]",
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
                for (c in thothCourses.take(5)) {
                    Text("• Course: ${c.str("title").ifBlank { c.str("course_id") }} (${c.str("domain")})", fontSize = 12.5.sp)
                }
                for (l in lessons.take(5)) {
                    Text("✓ Lesson: ${l.str("summary").ifBlank { l.str("title") }}", fontSize = 12.5.sp, color = HorusPalette.VerifiedGreen)
                }
                if (thothCourses.isEmpty() && lessons.isEmpty()) {
                    Text("THOTH qualification tables online and ready for new course completions.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
            }
        }

        item {
            SectionCard(
                title = "EQD Independent Acceptance Evaluations",
                subtitle = "Engineering Quality Directorate receipts (horus.component-review.v1)",
                badge = "${eqdReviews.size} reviews",
                badgeColor = HorusPalette.VerifiedGreen,
            ) {
                if (eqdReviews.isEmpty()) {
                    Text("EQD independent evaluator active; implementing models never self-certify completion.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
                for (r in eqdReviews.take(6)) {
                    Text(
                        "• ${r.str("component_id")}: ${r.str("verdict", r.str("status"))} (${r.str("review_id")})",
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }
    }
}

/**
 * Phase F: Terminal Mode (Termux-backed interactive sessions + remote HORUS session command console & history).
 */
@Composable
fun TerminalScreen(
    coordinator: HorusWorkstationCoordinator,
    activeSessionId: String?,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var repoFolder by rememberSaveable { mutableStateOf(coordinator.prefs.termuxRepoFolder) }
    var command by rememberSaveable { mutableStateOf("") }
    var history by remember { mutableStateOf(coordinator.prefs.loadTerminalHistory()) }
    var feedback by remember { mutableStateOf<String?>(null) }

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            SectionCard(
                title = "Node Alpha Termux Workstation",
                subtitle = "Launch interactive ARM64 shell or local HORUS service on Fold 8",
                badge = "TERMUX",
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
                    }) { Text("Open Termux") }
                    OutlinedButton(onClick = {
                        feedback = startServerInTermux(context, repoFolder) ?: "Dispatched horus serve in Termux."
                    }) { Text("Start Local HORUS") }
                }
            }
        }

        item {
            SectionCard(
                title = "Command Dispatch & Persistent History",
                subtitle = if (activeSessionId != null) "Connected session: $activeSessionId" else "Run in Termux or select a Developer session",
            ) {
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    for (preset in listOf("/checkpoint", "/resume", "horus status", "git status -sb", "pytest -q")) {
                        FilterChip(
                            selected = command == preset,
                            onClick = { command = preset },
                            label = { Text(preset, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp) },
                        )
                    }
                }
                OutlinedTextField(
                    value = command,
                    onValueChange = { command = it },
                    label = { Text("Shell or HORUS slash command") },
                    textStyle = androidx.compose.ui.text.TextStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp),
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        enabled = command.isNotBlank(),
                        onClick = {
                            val cmd = command.trim()
                            coordinator.prefs.recordTerminalCommand(cmd)
                            history = coordinator.prefs.loadTerminalHistory()
                            feedback = openTermuxInteractive(context, repoFolder, cmd) ?: "Sent '$cmd' to Termux."
                        },
                    ) { Text("Run in Termux") }

                    if (activeSessionId != null) {
                        OutlinedButton(
                            enabled = command.isNotBlank(),
                            onClick = {
                                val cmd = command.trim()
                                coordinator.prefs.recordTerminalCommand(cmd)
                                history = coordinator.prefs.loadTerminalHistory()
                                scope.launch {
                                    withContext(Dispatchers.IO) {
                                        runCatching {
                                            coordinator.requireSdk().sendMessage(activeSessionId, cmd, task = !cmd.startsWith("/"))
                                            feedback = "Submitted to HORUS session $activeSessionId."
                                        }.onFailure { feedback = it.message }
                                    }
                                }
                            },
                        ) { Text("Send to Session") }
                    }
                }
                feedback?.let { Text(it, color = HorusPalette.AccentCyan, fontSize = 12.sp) }
            }
        }

        if (history.isNotEmpty()) {
            item {
                SectionCard(title = "Recent Commands", badge = "${history.size}") {
                    for (h in history.take(12)) {
                        TextButton(onClick = { command = h }) {
                            Text(h, fontFamily = FontFamily.Monospace, fontSize = 12.sp, modifier = Modifier.fillMaxWidth())
                        }
                    }
                }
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
    onRouteDraftToTab: (HorusModeTab, String) -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val voiceState by isis.state.collectAsState()
    val scope = rememberCoroutineScope()
    var transcriptDraft by rememberSaveable { mutableStateOf("") }
    var spokenAnswer by rememberSaveable { mutableStateOf("") }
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
                subtitle = "On-device speech recognition & spoken synthesis • Never executes unreviewed mutations",
                badge = if (voiceState.listening) "LISTENING" else if (voiceState.speaking) "SPEAKING" else "READY",
                badgeColor = if (voiceState.listening) HorusPalette.VerifiedGreen else HorusPalette.ResearchViolet,
            ) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = {
                            if (voiceState.listening) {
                                isis.stopListening()
                            } else {
                                micPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
                            }
                        },
                    ) {
                        Text(if (voiceState.listening) "Stop Microphone" else "Tap to Speak (ISIS)")
                    }
                    if (voiceState.speaking) {
                        OutlinedButton(onClick = { isis.stopSpeaking() }) { Text("Stop Audio") }
                    }
                    OutlinedButton(onClick = {
                        scope.launch {
                            val text = withContext(Dispatchers.IO) {
                                val brief = runCatching {
                                    coordinator.requireSdk(WorkloadCapability.DAILY_BRIEF_TELEMETRY).dailyBrief()
                                }.getOrNull() ?: coordinator.prefs.loadCachedBrief().first
                                val cards = brief?.obj("cards") ?: JsonObject(emptyMap())
                                val mCount = cards.obj("missions").arr("items").size
                                val agile = cards.obj("agile_backlog")
                                "HORUS status nominal. $mCount active missions. Sprint progress is ${agile.str("done_count", "0")} of ${agile.str("total_count", "0")} stories completed."
                            }
                            spokenAnswer = text
                            isis.speak(text)
                        }
                    }) { Text("Read Brief") }
                }

                if (voiceState.partialTranscript.isNotBlank()) {
                    Text("Hearing: ${voiceState.partialTranscript}…", color = HorusPalette.AccentCyan, fontSize = 13.sp)
                }
                voiceState.lastError?.let { Text(it, color = HorusPalette.WarningAmber, fontSize = 12.sp) }

                OutlinedTextField(
                    value = transcriptDraft,
                    onValueChange = { transcriptDraft = it },
                    label = { Text("Editable ISIS voice transcript") },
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
                                                systemPrompt = "Answer concisely in 2-4 sentences suitable for spoken engineering readout.",
                                                model = coordinator.prefs.primaryModel,
                                                maxTokens = 320,
                                            )
                                        val ans = res.str("text")
                                        spokenAnswer = ans
                                        if (coordinator.prefs.isisAutoSpeak) {
                                            isis.speak(ans)
                                        }
                                    }.onFailure { spokenAnswer = it.message ?: "Unable to reach local model." }
                                }
                                busy = false
                            }
                        },
                    ) { Text("Ask ISIS") }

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
                    Text(spokenAnswer, fontSize = 13.5.sp)
                }
            }
        }
    }
}

/**
 * Phase F, J & K: Unified Settings for Dual-Substrate Routing, Workstation Pairing, Termux Node Alpha,
 * Local Models, NEXUS Keyboard, Ambient Screen Saver, and Privacy Controls.
 */
@Composable
fun SettingsScreen(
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
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        withContext(Dispatchers.IO) {
            runCatching {
                knownModels = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                    .first?.models()?.strList("models").orEmpty()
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
        item {
            SectionCard(
                title = "Dual-Substrate Routing (Node Alpha ↔ Node Beta)",
                subtitle = connectivity?.activeDecision?.reason ?: "Capability-based local routing • Zero cloud fallback",
                badge = if (connectivity?.betaOnline == true) "BETA ONLINE" else "ALPHA LOCAL",
                badgeColor = if (connectivity?.betaOnline == true) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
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
                )
                if ((connectivity?.offlineQueueCount ?: 0) > 0) {
                    OutlinedButton(onClick = {
                        scope.launch {
                            val synced = withContext(Dispatchers.IO) { coordinator.flushOfflineDrafts() }
                            message = "Synchronized $synced queued offline mission draft(s)."
                            onConnectivityChanged()
                        }
                    }) { Text("Sync Offline Queue Now") }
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
                title = "Local Ollama Model Preferences",
                subtitle = "Default models for Single & Dual Intelligence (never downloads automatically)",
            ) {
                OutlinedTextField(
                    value = primaryModel,
                    onValueChange = {
                        primaryModel = it
                        coordinator.prefs.primaryModel = it
                    },
                    label = { Text("Primary local model (Analyst A)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = secondaryModel,
                    onValueChange = {
                        secondaryModel = it
                        coordinator.prefs.secondaryModel = it
                    },
                    label = { Text("Comparison local model (Analyst B)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                if (knownModels.isNotEmpty()) {
                    Text(
                        "Installed: ${knownModels.take(8).joinToString(", ")}",
                        fontSize = 11.5.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.TextMuted,
                    )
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
