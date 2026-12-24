package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.ui.platform.testTag
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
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
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str
import org.osiris.android.sdk.strList

/**
 * Phase D: HORUS Daily Brief.
 * Deterministic HORUS telemetry aggregation first; optional local Ollama executive summary second.
 */
@Composable
fun DailyBriefScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    onNavigate: (HorusModeTab) -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var period by rememberSaveable { mutableStateOf("") }
    var brief by remember { mutableStateOf(coordinator.prefs.loadCachedBrief().first) }
    var summaryText by rememberSaveable { mutableStateOf("") }
    var summaryModel by rememberSaveable { mutableStateOf("") }
    var summaryLatencyMs by rememberSaveable { mutableIntStateOf(0) }
    var loading by remember { mutableStateOf(false) }
    var summarizing by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var newNoteTitle by rememberSaveable { mutableStateOf("") }
    var reloadTick by remember { mutableIntStateOf(0) }

    LaunchedEffect(period, reloadTick) {
        loading = true
        error = null
        withContext(Dispatchers.IO) {
            runCatching {
                coordinator.flushOfflineDrafts()
                val (sdk, decision) = coordinator.sdkFor(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                if (sdk != null) {
                    val fresh = sdk.dailyBrief(period)
                    coordinator.prefs.cacheBriefSnapshot(fresh.toString())
                    HorusBriefWidgetProvider.refreshAll(context)
                    HorusLiveMissionNotifier.syncFromBrief(context, fresh)
                    brief = fresh
                } else {
                    error = decision.reason
                }
            }.onFailure { err ->
                error = err.message
            }
        }
        loading = false
    }

    val cards = brief?.obj("cards") ?: JsonObject(emptyMap())
    val generatedAt = brief?.str("generated_at").orEmpty()
    val activePeriod = brief?.str("period")?.ifBlank { "daily" }.orEmpty()
    val modelsCard = cards.obj("local_models")
    val agileCard = cards.obj("agile_backlog")
    val missionsList = cards.obj("missions").arr("items")
    val quantumCard = cards.obj("quantum_research")

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            KpiMetricRow(
                metrics = listOf(
                    KpiMetric("Local Models", "${modelsCard.int("count")}", HorusPalette.VerifiedGreen),
                    KpiMetric("Sprint", "${agileCard.int("done_count")}/${agileCard.int("total_count")}", HorusPalette.AccentCyan),
                    KpiMetric("Missions", "${missionsList.size}", HorusPalette.WarningAmber),
                    KpiMetric("Quantum Lab", "${quantumCard.arr("recent_experiments").size}", HorusPalette.ResearchViolet),
                )
            )
        }

        item {
            SectionCard(
                title = "HORUS ${activePeriod.replaceFirstChar { it.uppercase() }} Operations Brief",
                subtitle = if (generatedAt.isNotBlank()) "Deterministic state • Freshness: $generatedAt" else "Cached local snapshot",
                badge = coordinator.prefs.routingMode.name.replace("NODE_", "").replace("_", " "),
                badgeColor = HorusPalette.VerifiedGreen,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    for ((id, label) in listOf(
                        "" to "Auto",
                        "morning" to "Morning",
                        "midday" to "Midday",
                        "evening" to "Evening",
                        "late_night" to "Late Night",
                    )) {
                        FilterChip(
                            selected = period == id,
                            onClick = { period = id },
                            label = { Text(label, fontSize = 12.sp) },
                        )
                    }
                }
                Row(
                    modifier = Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(onClick = { reloadTick++ }, enabled = !loading) {
                        Text(if (loading) "Refreshing…" else "Refresh")
                    }
                    Button(
                        enabled = !summarizing,
                        onClick = {
                            summarizing = true
                            error = null
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val (sdk, decision) = coordinator.sdkFor(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                                        if (sdk != null) {
                                            val res = sdk.summarizeBrief(period, coordinator.prefs.primaryModel)
                                            summaryText = res.str("summary")
                                            summaryModel = res.str("model")
                                            summaryLatencyMs = res.int("latency_ms")
                                        } else {
                                            throw IllegalStateException(decision.reason)
                                        }
                                    }.onFailure { error = it.message }
                                }
                                summarizing = false
                            }
                        },
                    ) {
                        Text(if (summarizing) "Synthesizing locally…" else "✨ Local AI Synthesis")
                    }
                    if (summaryText.isNotBlank()) {
                        TextButton(onClick = { isis.speak(summaryText) }) { Text("Read Aloud") }
                        TextButton(onClick = { copyToClipboard(context, "HORUS Brief", summaryText) }) { Text("Copy") }
                    }
                }
                if (loading || summarizing) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                }
                error?.let {
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = HorusPalette.ErrorRose.copy(alpha = 0.12f),
                        border = BorderStroke(1.dp, HorusPalette.ErrorRose.copy(alpha = 0.4f)),
                    ) {
                        Text(it, color = HorusPalette.ErrorRose, fontSize = 12.sp, modifier = Modifier.padding(10.dp))
                    }
                }
                if (summaryText.isNotBlank()) {
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        StatusBadge("LOCAL OLLAMA • $summaryModel", HorusPalette.AccentCyan)
                        if (summaryLatencyMs > 0) {
                            Text("${summaryLatencyMs}ms", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                        }
                    }
                    FormattedAiMessage(summaryText)
                }
            }
        }

        // 1. Node Alpha & Beta Health + Local Models
        item {
            val health = cards.obj("node_health")
            val modelNames = modelsCard.strList("models")
            val residentNames = modelsCard.strList("resident_models")
            SectionCard(
                title = "Dual-Substrate Nodes & Local Models",
                subtitle = "Source: ${health.str("source", "substrate_probe")} • Load: ${health.str("load_avg", "nominal")}",
                badge = "${modelsCard.int("count")} models",
                badgeColor = HorusPalette.VerifiedGreen,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.SETTINGS) }) { Text("Configure") } },
            ) {
                Text(
                    "Host: ${health.str("hostname", "workstation")} (${health.str("arch", "local")}) • " +
                        "RAM Free: ${health.str("mem_available_mb", "?")} / ${health.str("mem_total_mb", "?")} MB • " +
                        "Sandbox bwrap: ${if (health.obj("sandbox").bool("available", true)) "READY" else "degraded"}",
                    fontSize = 12.5.sp,
                    color = HorusPalette.TextSecondary,
                )
                if (residentNames.isNotEmpty()) {
                    Text(
                        "VRAM Resident: ${residentNames.joinToString(", ")}",
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.VerifiedGreen,
                    )
                }
                if (modelNames.isNotEmpty()) {
                    Text(
                        "Ready tags: ${modelNames.take(6).joinToString(", ")}${if (modelNames.size > 6) " (+${modelNames.size - 6})" else ""}",
                        fontSize = 11.5.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.TextMuted,
                    )
                }
            }
        }

        // 2. Personalized Daily Priorities & Reminders
        item {
            val priorities = cards.obj("daily_priorities").arr("items")
            SectionCard(
                title = "Daily Engineering Priorities & Reminders",
                subtitle = "Source: operator_brief_notes • Persistent across nodes",
                badge = "${priorities.count { !it.bool("done") }} open",
            ) {
                for (note in priorities) {
                    val nid = note.str("id")
                    val done = note.bool("done")
                    val isPersistedNote = !nid.startsWith("auto_")
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                        if (isPersistedNote) {
                            Checkbox(
                                checked = done,
                                onCheckedChange = { checked ->
                                    scope.launch {
                                        withContext(Dispatchers.IO) {
                                            runCatching {
                                                coordinator.requireSdk(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                                                    .upsertBriefNote(
                                                        id = nid,
                                                        title = note.str("title"),
                                                        kind = note.str("kind", "priority"),
                                                        due = note.str("due"),
                                                        done = checked,
                                                    )
                                            }
                                        }
                                        reloadTick++
                                    }
                                },
                            )
                        }
                        Text(
                            text = note.str("title"),
                            modifier = Modifier.weight(1f).padding(start = if (isPersistedNote) 0.dp else 4.dp),
                            fontSize = 13.sp,
                            color = if (done) HorusPalette.TextMuted else HorusPalette.TextPrimary,
                        )
                        TextButton(onClick = {
                            onPromoteSeed(MissionDraftSeed(title = note.str("title").take(64), objective = note.str("title")))
                        }) { Text("→Mission", fontSize = 11.sp) }
                        if (isPersistedNote) {
                            TextButton(onClick = {
                                scope.launch {
                                    withContext(Dispatchers.IO) {
                                        runCatching {
                                            coordinator.requireSdk(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                                                .deleteBriefNote(nid)
                                        }
                                    }
                                    reloadTick++
                                }
                            }) { Text("✕", fontSize = 11.sp) }
                        }
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = newNoteTitle,
                        onValueChange = { newNoteTitle = it },
                        placeholder = { Text("Add priority or reminder…") },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    Button(
                        enabled = newNoteTitle.isNotBlank(),
                        onClick = {
                            val title = newNoteTitle.trim()
                            newNoteTitle = ""
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        coordinator.requireSdk(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                                            .upsertBriefNote(title = title)
                                    }
                                }
                                reloadTick++
                            }
                        },
                    ) { Text("Add") }
                }
            }
        }

        // 3. Engineering Sprint & AGILE Backlog
        item {
            val stories = agileCard.arr("ready_stories")
            SectionCard(
                title = "Engineering Sprint & AGILE Backlog",
                subtitle = "Source: AGILE/Backlog/roadmap.json",
                badge = "${agileCard.int("done_count")}/${agileCard.int("total_count")} done",
                badgeColor = HorusPalette.AccentCyan,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.DEVELOPER) }) { Text("Open Dev") } },
            ) {
                if (stories.isEmpty()) {
                    Text("No ready backlog stories found.", fontSize = 12.5.sp, color = HorusPalette.TextMuted)
                }
                for (story in stories.take(5)) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.weight(1f)) {
                            Text(
                                "${story.str("id")} • ${story.str("title")}",
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Medium,
                            )
                            Text(
                                "Priority: ${story.str("priority", "P1")} • Repo: ${story.strList("files").take(2).joinToString(", ")}",
                                fontSize = 11.5.sp,
                                color = HorusPalette.TextMuted,
                            )
                        }
                        TextButton(onClick = {
                            onPromoteSeed(
                                MissionDraftSeed(
                                    title = "${story.str("id")}: ${story.str("title")}",
                                    objective = "Implement AGILE story ${story.str("id")} (${story.str("title")}) with regression tests.",
                                )
                            )
                        }) { Text("Promote") }
                    }
                }
            }
        }

        // 4. Active Projects, Git & Test State
        item {
            val projects = cards.obj("active_projects").arr("items")
            SectionCard(
                title = "Active Repositories & Git State",
                subtitle = "Source: registered HORUS repositories",
                badge = "${projects.size} repos",
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.TERMINAL) }) { Text("Console") } },
            ) {
                for (proj in projects) {
                    val dirty = proj.bool("dirty")
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                        Text(
                            "${proj.str("name")} (${proj.str("branch")} @ ${proj.str("head_sha")})",
                            fontSize = 12.5.sp,
                            fontFamily = FontFamily.Monospace,
                            modifier = Modifier.weight(1f),
                        )
                        StatusBadge(
                            text = if (dirty) "${proj.int("changed_count")} Δ" else "CLEAN",
                            color = if (dirty) HorusPalette.WarningAmber else HorusPalette.VerifiedGreen,
                        )
                    }
                }
            }
        }

        // 5. Missions & Workforce
        item {
            val pending = cards.obj("pending_decisions")
            val workforce = cards.obj("workforce")
            SectionCard(
                title = "Missions, Workforce & Governance",
                subtitle = "Source: HORUS mission ledger & EQD",
                badge = "${missionsList.size} missions",
                badgeColor = if (pending.int("total_pending") > 0) HorusPalette.WarningAmber else HorusPalette.VerifiedGreen,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.DEVELOPER) }) { Text("Missions") } },
            ) {
                Text(
                    "Workforce: ${workforce.int("agent_count")} specialists • " +
                        "${workforce.int("completed_count")} completed • ${workforce.int("failed_count")} failed",
                    fontSize = 12.5.sp,
                    color = HorusPalette.TextSecondary,
                )
                for (m in missionsList.take(5)) {
                    val disp = m.str("display_status").ifBlank { m.str("status").uppercase() }
                    val col = when (disp) {
                        "VERIFIED", "COMPLETED" -> HorusPalette.VerifiedGreen
                        "RUNNING" -> HorusPalette.AccentCyan
                        "FAILED" -> HorusPalette.ErrorRose
                        else -> HorusPalette.WarningAmber
                    }
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        StatusBadge(disp, col)
                        Text(m.str("title"), fontSize = 12.5.sp, maxLines = 1, modifier = Modifier.weight(1f))
                    }
                }
            }
        }

        // 6. Quantum Research
        item {
            val exps = quantumCard.arr("recent_experiments")
            SectionCard(
                title = "Research Campaigns & Quantum Experiments",
                subtitle = "Source: horus.experiment.v1 • CLASSICAL_SIMULATION",
                badge = "${exps.size} receipts",
                badgeColor = HorusPalette.ResearchViolet,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.IDE) }) { Text("Open Lab (IDE)") } },
            ) {
                if (exps.isEmpty()) {
                    Text("No saved experiment receipts yet. Tap Open Lab to simulate a DNA-Lang circuit.", fontSize = 12.5.sp)
                }
                for (e in exps.take(4)) {
                    Text(
                        "• ${e.str("experiment_id")}: ${e.str("circuit")} (${e.int("shots")} shots) — ${if (e.bool("ok", true)) "VERIFIED" else "CHECK"}",
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }
    }
}

data class IntelExchange(
    val prompt: String,
    val singleReply: String? = null,
    val modelUsed: String = "",
    val latencyMs: Int = 0,
    val receiptId: String = "",
    val dualResult: JsonObject? = null,
)

private fun isHeavyModelName(name: String): Boolean {
    val low = name.lowercase()
    return listOf("70b", "34b", "32b", "27b", "22b", "14b").any { it in low }
}

/**
 * Phase F & G: Single Intelligence & Dual Intelligence (with 12GB-VRAM-aware model selector,
 * explicit visible disagreements, Markdown/code formatting, and 1-tap mission promotion).
 */
@Composable
fun IntelligenceScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var dualMode by rememberSaveable { mutableStateOf(false) }
    var copilotMode by rememberSaveable { mutableStateOf(false) } // Copilot 2.0, moved here from the Workspace strip
    var availableModels by remember { mutableStateOf(listOf<String>()) }
    var residentModels by remember { mutableStateOf(setOf<String>()) }
    var recommendedPair by remember { mutableStateOf(listOf<String>()) }
    var modelA by rememberSaveable { mutableStateOf(coordinator.prefs.primaryModel) }
    var modelB by rememberSaveable { mutableStateOf(coordinator.prefs.secondaryModel) }
    var prompt by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val exchanges = remember { mutableStateListOf<IntelExchange>() }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            prompt = if (prompt.isBlank()) incomingDraft else "$prompt\n$incomingDraft"
            onConsumeIncomingDraft()
        }
    }

    LaunchedEffect(Unit) {
        withContext(Dispatchers.IO) {
            val modelsPayload = runCatching {
                coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT).first?.models()
            }.getOrNull()
            val remoteModels = modelsPayload?.strList("models").orEmpty()
            val recPair = modelsPayload?.strList("recommended_dual_pair").orEmpty()
            val resSet = modelsPayload?.strList("resident_models").orEmpty().toSet()
            val alphaModels = HorusRuntimeSdk.localAlphaOllamaTags()
            val merged = (remoteModels + alphaModels).filter { "embed" !in it.lowercase() }.distinct()

            availableModels = merged
            residentModels = resSet
            recommendedPair = recPair

            if (merged.isNotEmpty()) {
                val safeA = HorusRuntimeSdk.sanitizeModelTag(modelA)
                if (safeA.isBlank() || safeA !in merged) {
                    modelA = recPair.firstOrNull { it in merged } ?: merged.first()
                    coordinator.prefs.primaryModel = modelA
                }
                val safeB = HorusRuntimeSdk.sanitizeModelTag(modelB)
                if (safeB.isBlank() || safeB !in merged || (merged.size > 1 && safeB == modelA)) {
                    modelB = recPair.getOrNull(1)?.takeIf { it in merged && it != modelA }
                        ?: merged.firstOrNull { it != modelA && !isHeavyModelName(it) }
                        ?: merged.firstOrNull { it != modelA }
                        ?: modelA
                    coordinator.prefs.secondaryModel = modelB
                }
            }
        }
    }

    fun submitQuery(queryText: String) {
        val asked = queryText.trim()
        if (asked.isBlank() || busy) return
        prompt = ""
        busy = true
        error = null
        scope.launch {
            withContext(Dispatchers.IO) {
                runCatching {
                    if (dualMode) {
                        val sdk = coordinator.requireSdk(WorkloadCapability.DUAL_MODEL_ANALYSIS)
                        val res = sdk.dualInfer(prompt = asked, modelA = modelA, modelB = modelB)
                        exchanges.add(0, IntelExchange(prompt = asked, dualResult = res))
                    } else {
                        val (sdk, decision) = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                        if (sdk != null) {
                            val res = sdk.infer(
                                prompt = asked,
                                systemPrompt = "You are HORUS, a senior systems, software, and quantum engineering assistant running locally. Answer clearly with concrete technical substance and concise markdown structure.",
                                model = modelA,
                                maxTokens = 900,
                            )
                            val txt = res.str("text")
                            exchanges.add(
                                0,
                                IntelExchange(
                                    prompt = asked,
                                    singleReply = txt,
                                    modelUsed = res.str("model", modelA),
                                    latencyMs = res.int("latency_ms"),
                                    receiptId = res.str("receipt_id"),
                                )
                            )
                        } else if (decision.useDirectLocalOllama) {
                            val txt = HorusRuntimeSdk.localAlphaOllamaGenerate(prompt = asked, model = modelA)
                            exchanges.add(0, IntelExchange(prompt = asked, singleReply = txt, modelUsed = "alpha:$modelA"))
                        } else {
                            throw IllegalStateException(decision.reason)
                        }
                    }
                }.onFailure { err ->
                    prompt = asked
                    error = err.message
                }
            }
            busy = false
        }
    }

    Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = !dualMode && !copilotMode,
                onClick = { dualMode = false; copilotMode = false },
                label = { Text("Single Intelligence") },
            )
            FilterChip(
                selected = dualMode && !copilotMode,
                onClick = { dualMode = true; copilotMode = false },
                label = { Text("Dual Intelligence (A vs B)") },
            )
            FilterChip(
                selected = copilotMode,
                onClick = { copilotMode = true },
                label = { Text("Copilot 2.0") },
                modifier = Modifier.testTag("intel_copilot_mode"),
            )
            Spacer(Modifier.weight(1f))
            if (exchanges.isNotEmpty() && !copilotMode) {
                TextButton(onClick = { exchanges.clear() }) { Text("Clear", fontSize = 12.sp) }
            }
        }

        if (copilotMode) {
            Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
                HorusCopilotResearchWorkbenchPanel(
                    coordinator = coordinator,
                    onPromoteMission = onPromoteSeed,
                )
            }
            return@Column
        }

        if (availableModels.isNotEmpty()) {
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = HorusPalette.BgCard,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            ) {
                Column(Modifier.padding(horizontal = 10.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = if (dualMode) "Analyst A: $modelA" else "Active Model: $modelA",
                            fontSize = 11.5.sp,
                            fontFamily = FontFamily.Monospace,
                            color = HorusPalette.AccentCyan,
                            modifier = Modifier.weight(1f),
                        )
                        if (dualMode && recommendedPair.size >= 2) {
                            TextButton(onClick = {
                                modelA = recommendedPair[0]
                                modelB = recommendedPair[1]
                                coordinator.prefs.primaryModel = modelA
                                coordinator.prefs.secondaryModel = modelB
                            }) { Text("⚡ 12GB Pair", fontSize = 11.sp) }
                        }
                    }
                    Row(
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        for (m in availableModels) {
                            val resDot = if (m in residentModels) "● " else ""
                            val tierTag = if (isHeavyModelName(m)) " (Heavy)" else ""
                            FilterChip(
                                selected = m == modelA,
                                onClick = {
                                    modelA = m
                                    coordinator.prefs.primaryModel = m
                                },
                                label = { Text("$resDot$m$tierTag", fontSize = 11.sp) },
                            )
                        }
                    }
                    if (dualMode) {
                        Text(
                            text = "Analyst B (Independent Comparison): $modelB",
                            fontSize = 11.5.sp,
                            fontFamily = FontFamily.Monospace,
                            color = HorusPalette.ResearchViolet,
                        )
                        Row(
                            modifier = Modifier.horizontalScroll(rememberScrollState()),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            for (m in availableModels) {
                                val resDot = if (m in residentModels) "● " else ""
                                val tierTag = if (isHeavyModelName(m)) " (Heavy)" else ""
                                FilterChip(
                                    selected = m == modelB,
                                    onClick = {
                                        modelB = m
                                        coordinator.prefs.secondaryModel = m
                                    },
                                    label = { Text("$resDot$m$tierTag", fontSize = 11.sp) },
                                )
                            }
                        }
                    }
                }
            }
        }

        QuickPromptRow(
            prompts = listOf(
                "Audit sprint priorities" to "Summarize the highest-leverage engineering priorities and key architectural invariants for HORUS dual-substrate execution.",
                "Fencing & worklocks" to "Compare optimistic generation fencing vs file worklocks for concurrent Android + TUI session safety.",
                "Bell parity receipt" to "Outline a reproducible 1,000-shot Qiskit-Aer Bell state verification plan with deterministic replay gates.",
                "Kotlin IME latency" to "List the top 4 techniques to keep an Android InputMethodService key-commit path under 2ms while supporting async local LLM assist.",
            ),
            onSelect = { selected -> prompt = selected },
        )

        if (busy) {
            SectionCard(
                title = if (dualMode) "Running Dual Local Ollama Comparison…" else "Generating Local Response…",
                subtitle = if (dualMode) "Analyst A ($modelA) → Analyst B ($modelB) • Zero cloud calls" else "Model: $modelA • Loopback local inference",
                badge = "WORKING",
                badgeColor = HorusPalette.AccentCyan,
                accentBorder = HorusPalette.BorderAccent,
            ) {
                LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        }

        error?.let { errText ->
            SectionCard(
                title = "Local Inference Issue",
                subtitle = "Verified fail-closed • No silent cloud fallback",
                badge = "CHECK",
                badgeColor = HorusPalette.ErrorRose,
                accentBorder = HorusPalette.ErrorRose.copy(alpha = 0.5f),
            ) {
                Text(errText, color = HorusPalette.ErrorRose, fontSize = 12.5.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (availableModels.isNotEmpty()) {
                        OutlinedButton(onClick = {
                            val fast = availableModels.firstOrNull { !isHeavyModelName(it) } ?: availableModels.first()
                            modelA = fast
                            coordinator.prefs.primaryModel = fast
                            error = null
                        }) { Text("Switch to Fast Model") }
                    }
                    if (prompt.isNotBlank()) {
                        Button(onClick = { submitQuery(prompt) }) { Text("Retry") }
                    }
                }
            }
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (exchanges.isEmpty() && !busy) {
                item {
                    SectionCard(
                        title = if (dualMode) "Dual-Model Independent Analysis" else "Local Conversational Intelligence",
                        subtitle = "Powered strictly by local Ollama inference • Zero cloud calls",
                    ) {
                        Text(
                            if (dualMode) {
                                "Two independent local models analyze your objective sequentially. Convergent conclusions and explicit divergences remain visible side-by-side before you promote a consolidated HORUS mission."
                            } else {
                                "Tap any quick prompt chip above or ask an architectural, coding, or scientific question. Any answer can be spoken via ISIS, copied, or promoted directly into an executable HORUS mission."
                            },
                            fontSize = 13.sp,
                            color = HorusPalette.TextSecondary,
                        )
                    }
                }
            }
            items(exchanges) { ex ->
                SectionCard(
                    title = ex.prompt,
                    subtitle = if (ex.dualResult != null) {
                        "Dual Analysis • ${ex.dualResult.int("elapsed_ms")} ms total"
                    } else {
                        buildString {
                            append("Model: ${ex.modelUsed}")
                            if (ex.latencyMs > 0) append(" • ${ex.latencyMs} ms")
                            if (ex.receiptId.isNotBlank()) append(" • ${ex.receiptId.takeLast(8)}")
                        }
                    },
                    badge = if (ex.dualResult != null) "A vs B" else "VERIFIED LOCAL",
                    badgeColor = if (ex.dualResult != null) HorusPalette.ResearchViolet else HorusPalette.VerifiedGreen,
                    accentBorder = HorusPalette.BorderAccent,
                ) {
                    if (ex.singleReply != null) {
                        FormattedAiMessage(ex.singleReply)
                        Row(
                            modifier = Modifier.horizontalScroll(rememberScrollState()),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            TextButton(onClick = { copyToClipboard(context, "HORUS Response", ex.singleReply) }) { Text("Copy") }
                            TextButton(onClick = { isis.speak(ex.singleReply) }) { Text("Speak") }
                            TextButton(onClick = { submitQuery(ex.prompt) }) { Text("Re-run") }
                            Button(onClick = {
                                onPromoteSeed(
                                    MissionDraftSeed(
                                        title = ex.prompt.lineSequence().firstOrNull()?.take(64).orEmpty(),
                                        objective = "${ex.prompt}\n\nRefined specification:\n${ex.singleReply}",
                                    )
                                )
                            }) { Text("→ Promote Mission") }
                        }
                    }
                    ex.dualResult?.let { dual ->
                        val a = dual.obj("analyst_a")
                        val b = dual.obj("analyst_b")
                        val disagreements = dual.strList("disagreement_lines").ifEmpty {
                            dual.arr("disagreements").map { "[${it.str("analyst")}] ${it.str("position")}" }
                        }
                        val agreements = dual.strList("agreements")
                        val consolidated = dual.str("consolidated_proposal")

                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = HorusPalette.BgElevated,
                            border = BorderStroke(1.dp, HorusPalette.AccentCyan.copy(alpha = 0.35f)),
                        ) {
                            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                StatusBadge("Analyst A • ${a.str("model")} (${a.int("latency_ms")} ms)", HorusPalette.AccentCyan)
                                FormattedAiMessage(a.str("response"))
                            }
                        }

                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = HorusPalette.BgElevated,
                            border = BorderStroke(1.dp, HorusPalette.ResearchViolet.copy(alpha = 0.35f)),
                        ) {
                            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                StatusBadge("Analyst B • ${b.str("model")} (${b.int("latency_ms")} ms)", HorusPalette.ResearchViolet)
                                FormattedAiMessage(b.str("response"))
                            }
                        }

                        if (disagreements.isNotEmpty()) {
                            HorizontalDivider(color = HorusPalette.BorderSubtle)
                            Text("Explicit Disagreements & Divergences", fontWeight = FontWeight.Bold, color = HorusPalette.WarningAmber, fontSize = 12.5.sp)
                            for (d in disagreements) {
                                Text("• $d", fontSize = 12.5.sp, color = HorusPalette.WarningAmber)
                            }
                        }
                        if (agreements.isNotEmpty()) {
                            Text("Convergent Points", fontWeight = FontWeight.SemiBold, color = HorusPalette.VerifiedGreen, fontSize = 12.5.sp)
                            for (ag in agreements) {
                                Text("✓ $ag", fontSize = 12.5.sp, color = HorusPalette.VerifiedGreen)
                            }
                        }
                        if (consolidated.isNotBlank()) {
                            HorizontalDivider(color = HorusPalette.BorderSubtle)
                            Row(
                                modifier = Modifier.horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                TextButton(onClick = { copyToClipboard(context, "Dual Proposal", consolidated) }) { Text("Copy Proposal") }
                                TextButton(onClick = { isis.speak(consolidated) }) { Text("Speak Proposal") }
                                Button(onClick = {
                                    onPromoteSeed(
                                        MissionDraftSeed(
                                            title = ex.prompt.lineSequence().firstOrNull()?.take(64).orEmpty(),
                                            objective = consolidated,
                                        )
                                    )
                                }) { Text("→ Promote Consolidated Mission") }
                            }
                        }
                    }
                }
            }
        }

        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = prompt,
                onValueChange = { prompt = it },
                placeholder = { Text(if (dualMode) "Objective for independent dual-model review…" else "Ask local intelligence…") },
                maxLines = 5,
                modifier = Modifier.weight(1f),
            )
            Button(
                enabled = !busy && prompt.isNotBlank(),
                onClick = { submitQuery(prompt) },
            ) {
                Text(if (dualMode) "Compare" else "Ask")
            }
        }
    }
}
