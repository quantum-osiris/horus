package org.horus.app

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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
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

    LazyColumn(
        modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            SectionCard(
                title = "HORUS ${activePeriod.replaceFirstChar { it.uppercase() }} Brief",
                subtitle = if (generatedAt.isNotBlank()) "Deterministic state • Freshness: $generatedAt" else "Cached local snapshot",
                badge = coordinator.prefs.routingMode.name.replace("NODE_", "").replace("_", " "),
                badgeColor = HorusPalette.VerifiedGreen,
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
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { reloadTick++ }, enabled = !loading) {
                        Text(if (loading) "Refreshing…" else "Refresh")
                    }
                    Button(
                        enabled = !summarizing,
                        onClick = {
                            summarizing = true
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    runCatching {
                                        val (sdk, _) = coordinator.sdkFor(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
                                        if (sdk != null) {
                                            val res = sdk.summarizeBrief(period, coordinator.prefs.primaryModel)
                                            summaryText = res.str("summary")
                                            summaryModel = res.str("model")
                                        }
                                    }.onFailure { error = it.message }
                                }
                                summarizing = false
                            }
                        },
                    ) {
                        Text(if (summarizing) "Summarizing…" else "Local Synthesis")
                    }
                    if (summaryText.isNotBlank()) {
                        TextButton(onClick = { isis.speak(summaryText) }) { Text("Read Aloud") }
                    }
                }
                if (loading || summarizing) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                }
                error?.let { Text(it, color = HorusPalette.WarningAmber, fontSize = 12.sp) }
                if (summaryText.isNotBlank()) {
                    HorizontalDivider(color = HorusPalette.BorderSubtle)
                    Text(
                        "Local Ollama Synthesis ($summaryModel)",
                        fontSize = 11.5.sp,
                        color = HorusPalette.AccentCyan,
                        fontWeight = FontWeight.SemiBold,
                    )
                    SelectionContainer {
                        Text(summaryText, fontSize = 13.5.sp, color = HorusPalette.TextPrimary)
                    }
                }
            }
        }

        // 1. Node Alpha & Beta Health + Local Models
        item {
            val health = cards.obj("node_health")
            val models = cards.obj("local_models")
            val modelNames = models.strList("models")
            SectionCard(
                title = "Node Alpha & Beta Health • Local Models",
                subtitle = "Source: ${health.str("source", "substrate_probe")} • Load: ${health.str("load_avg", "nominal")}",
                badge = "${models.int("count")} models",
                badgeColor = HorusPalette.VerifiedGreen,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.SETTINGS) }) { Text("Nodes") } },
            ) {
                Text(
                    "Host: ${health.str("hostname", "workstation")} (${health.str("arch", "local")}) • " +
                        "RAM Free: ${health.str("mem_available_mb", "?")} / ${health.str("mem_total_mb", "?")} MB • " +
                        "Sandbox bwrap: ${if (health.obj("sandbox").bool("available", true)) "READY" else "degraded"}",
                    fontSize = 12.5.sp,
                )
                if (modelNames.isNotEmpty()) {
                    Text(
                        "Ollama tags: ${modelNames.take(6).joinToString(", ")}${if (modelNames.size > 6) " (+${modelNames.size - 6})" else ""}",
                        fontSize = 12.sp,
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
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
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
                        Text(
                            text = note.str("title"),
                            modifier = Modifier.weight(1f),
                            fontSize = 13.sp,
                            color = if (done) HorusPalette.TextMuted else HorusPalette.TextPrimary,
                        )
                        TextButton(onClick = {
                            onPromoteSeed(MissionDraftSeed(title = note.str("title"), objective = note.str("title")))
                        }) { Text("→Mission", fontSize = 11.sp) }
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
            val agile = cards.obj("agile_backlog")
            val stories = agile.arr("ready_stories")
            SectionCard(
                title = "Engineering Sprint & AGILE Backlog",
                subtitle = "Source: AGILE/Backlog/roadmap.json",
                badge = "${agile.int("done_count")}/${agile.int("total_count")} done",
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
                                "Priority: ${story.str("priority", "P1")} • Scope: ${story.strList("files").take(2).joinToString(", ")}",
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
                title = "Active Repositories, Git & Verification State",
                subtitle = "Source: registered HORUS repositories",
                badge = "${projects.size} repos",
            ) {
                for (proj in projects) {
                    Text(
                        "${proj.str("name")} (${proj.str("branch")} @ ${proj.str("head_sha")}) • " +
                            "${if (proj.bool("dirty")) "${proj.int("changed_count")} modified" else "clean"}",
                        fontSize = 12.5.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }
        }

        // 5. Active, Completed & Failed Missions + Pending Decisions
        item {
            val missions = cards.obj("missions").arr("items")
            val pending = cards.obj("pending_decisions")
            val workforce = cards.obj("workforce")
            SectionCard(
                title = "Missions, Workforce & Pending Decisions",
                subtitle = "Source: HORUS mission ledger & workforce dispatcher",
                badge = "${pending.int("total_pending")} pending",
                badgeColor = if (pending.int("total_pending") > 0) HorusPalette.WarningAmber else HorusPalette.VerifiedGreen,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.WORKFORCE) }) { Text("Workforce") } },
            ) {
                Text(
                    "Workforce: ${workforce.int("agent_count")} qualified agents • " +
                        "${workforce.int("running_count")} running • ${workforce.int("completed_count")} completed • " +
                        "${workforce.int("failed_count")} failed",
                    fontSize = 12.5.sp,
                )
                for (m in missions.take(5)) {
                    Text(
                        "• [${m.str("status").uppercase()}] ${m.str("title")} (${m.str("mission_id").ifBlank { m.str("task_id") }})",
                        fontSize = 12.5.sp,
                    )
                }
            }
        }

        // 6. Quantum Research & Literature
        item {
            val quantum = cards.obj("quantum_research")
            val exps = quantum.arr("recent_experiments")
            SectionCard(
                title = "Research Campaigns & Quantum Experiments",
                subtitle = "Source: horus.experiment.v1 • CLASSICAL_SIMULATION",
                badge = "${exps.size} receipts",
                badgeColor = HorusPalette.ResearchViolet,
                trailing = { TextButton(onClick = { onNavigate(HorusModeTab.RESEARCH) }) { Text("Open Lab") } },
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
    val dualResult: JsonObject? = null,
)

/**
 * Phase F & G: Single Intelligence & Dual Intelligence (with explicit visible disagreements
 * and 1-tap promotion into an executable HORUS mission).
 */
@Composable
fun IntelligenceScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val scope = rememberCoroutineScope()
    var dualMode by rememberSaveable { mutableStateOf(false) }
    var availableModels by remember { mutableStateOf(listOf<String>()) }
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
            val remoteModels = runCatching {
                coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT).first?.models()?.strList("models").orEmpty()
            }.getOrDefault(emptyList())
            val alphaModels = HorusRuntimeSdk.localAlphaOllamaTags()
            val merged = (remoteModels + alphaModels).distinct()
            availableModels = merged
            if (modelA.isBlank() && merged.isNotEmpty()) modelA = merged.first()
            if (modelB.isBlank() && merged.size >= 2) modelB = merged[1] else if (modelB.isBlank() && merged.isNotEmpty()) modelB = merged.first()
        }
    }

    Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = !dualMode,
                onClick = { dualMode = false },
                label = { Text("Single Intelligence") },
            )
            FilterChip(
                selected = dualMode,
                onClick = { dualMode = true },
                label = { Text("Dual Intelligence (A vs B)") },
            )
        }

        if (availableModels.isNotEmpty()) {
            Row(
                modifier = Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for (m in availableModels.take(8)) {
                    val selected = if (!dualMode) m == modelA else (m == modelA || m == modelB)
                    val prefix = when {
                        dualMode && m == modelA && m == modelB -> "[A+B] "
                        dualMode && m == modelA -> "[A] "
                        dualMode && m == modelB -> "[B] "
                        else -> ""
                    }
                    FilterChip(
                        selected = selected,
                        onClick = {
                            if (!dualMode) {
                                modelA = m
                                coordinator.prefs.primaryModel = m
                            } else if (m != modelA) {
                                modelB = modelA
                                modelA = m
                                coordinator.prefs.primaryModel = modelA
                                coordinator.prefs.secondaryModel = modelB
                            }
                        },
                        label = { Text("$prefix$m", fontSize = 11.5.sp) },
                    )
                }
            }
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (exchanges.isEmpty()) {
                item {
                    SectionCard(
                        title = if (dualMode) "Dual-Model Independent Analysis" else "Local Conversational Intelligence",
                        subtitle = "Powered strictly by local Ollama inference • Zero cloud calls",
                    ) {
                        Text(
                            if (dualMode) {
                                "Two local models analyze your objective independently. Explicit disagreements remain visible alongside a consolidated engineering proposal."
                            } else {
                                "Ask architectural, scientific, or coding questions locally. Promote any refined conclusion into an executable HORUS mission."
                            },
                            fontSize = 13.sp,
                            color = HorusPalette.TextMuted,
                        )
                    }
                }
            }
            items(exchanges) { ex ->
                SectionCard(
                    title = ex.prompt,
                    subtitle = if (ex.dualResult != null) "Dual Analysis" else "Model: ${ex.modelUsed}",
                    badge = if (ex.dualResult != null) "A vs B" else "LOCAL",
                ) {
                    if (ex.singleReply != null) {
                        SelectionContainer {
                            Text(ex.singleReply, fontSize = 13.5.sp)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            TextButton(onClick = { isis.speak(ex.singleReply) }) { Text("Speak") }
                            TextButton(onClick = {
                                onPromoteSeed(
                                    MissionDraftSeed(
                                        title = ex.prompt.take(64),
                                        objective = "${ex.prompt}\n\nRefined specification:\n${ex.singleReply}",
                                    )
                                )
                            }) { Text("Promote to Mission") }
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

                        Text("Analyst A (${a.str("model")})", fontWeight = FontWeight.SemiBold, color = HorusPalette.AccentCyan, fontSize = 12.5.sp)
                        SelectionContainer { Text(a.str("response"), fontSize = 13.sp) }
                        Spacer(Modifier.height(4.dp))
                        Text("Analyst B (${b.str("model")})", fontWeight = FontWeight.SemiBold, color = HorusPalette.ResearchViolet, fontSize = 12.5.sp)
                        SelectionContainer { Text(b.str("response"), fontSize = 13.sp) }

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
                            Text("Consolidated Proposal", fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp)
                            SelectionContainer { Text(consolidated, fontSize = 13.sp) }
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                TextButton(onClick = { isis.speak(consolidated) }) { Text("Speak Proposal") }
                                Button(onClick = {
                                    onPromoteSeed(
                                        MissionDraftSeed(
                                            title = ex.prompt.take(64),
                                            objective = consolidated,
                                        )
                                    )
                                }) { Text("Promote Consolidated Mission") }
                            }
                        }
                    }
                }
            }
        }

        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }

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
                onClick = {
                    val asked = prompt.trim()
                    prompt = ""
                    busy = true
                    error = null
                    scope.launch {
                        withContext(Dispatchers.IO) {
                            runCatching {
                                if (dualMode) {
                                    val sdk = coordinator.requireSdk(WorkloadCapability.DUAL_MODEL_ANALYSIS)
                                    val res = sdk.dualInfer(prompt = asked, modelA = modelA, modelB = modelB)
                                    exchanges.add(IntelExchange(prompt = asked, dualResult = res))
                                } else {
                                    val (sdk, decision) = coordinator.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
                                    if (sdk != null) {
                                        val res = sdk.infer(prompt = asked, model = modelA, maxTokens = 800)
                                        val txt = res.str("text")
                                        exchanges.add(IntelExchange(prompt = asked, singleReply = txt, modelUsed = res.str("model", modelA)))
                                    } else if (decision.useDirectLocalOllama) {
                                        val txt = HorusRuntimeSdk.localAlphaOllamaGenerate(prompt = asked, model = modelA)
                                        exchanges.add(IntelExchange(prompt = asked, singleReply = txt, modelUsed = "alpha:$modelA"))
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
                },
            ) {
                Text(if (dualMode) "Compare" else "Ask")
            }
        }
    }
}
