package org.horus.app

import android.Manifest
import android.app.Application
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Security
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.horus.dnalang.DnaLang
import org.horus.dnalang.ExperimentStore
import org.horus.dnalang.Host

/** Keeps the workbench across navigation, folding and rotation. */
class WorkbenchViewModel(app: Application) : AndroidViewModel(app) {
    val session = HorusQuantumEngine.STARTER_CIRCUITS.first().let { first ->
        WorkbenchSession(
            viewModelScope, ExperimentStore(File(app.filesDir, "experiments")),
            Host(BuildConfig.VERSION_NAME, "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT}), ${Build.SUPPORTED_ABIS.first()}"),
            Dispatchers.Default, first.source, first.fileName,
        )
    }
}

@Composable
fun AntigravityIdeScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
    jumpTarget: EditorJumpTarget? = null,
    workbench: WorkbenchViewModel = viewModel(),
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val session = workbench.session
    val state by session.state.collectAsState()
    var activePane by rememberSaveable { mutableStateOf(IdeWorkspacePane.WORKBENCH) }
    var tierIdx by rememberSaveable { mutableIntStateOf(0) }
    var targetIdx by rememberSaveable { mutableIntStateOf(0) }
    var analysisOpen by rememberSaveable { mutableStateOf(false) }
    var jumpLine by remember { mutableStateOf<Int?>(null) }
    val activeTier = QuantumBarModel.pick(QuantumExecutionTier.entries, tierIdx)
    val activeTarget = QuantumBarModel.pick(QuantumBackendTarget.entries, targetIdx)
    val captureGuard = remember { HorusCaptureGovernanceGuard() }
    val watchdog = remember { HorusPowerAndLinkWatchdog() }

    // The field owns the text while someone types. It is replaced only when a program is loaded.
    var editor by remember(state.loaded) { mutableStateOf(TextFieldValue(state.source)) }
    // Survives the system closing the app in the background. Long programs would not fit in saved state.
    var kept by rememberSaveable { mutableStateOf<List<String>?>(null) }
    LaunchedEffect(Unit) {
        kept?.let { (source, name) -> if (session.state.value.loaded == 0 && session.state.value.source != source) session.load(source, name) }
    }
    LaunchedEffect(state.source, state.fileName) {
        kept = if (state.source.length <= 50_000) listOf(state.source, state.fileName) else null
    }
    fun moveTo(line: Int, column: Int) {
        editor = editor.copy(selection = TextRange(EditorLineCursorMetrics.offsetForLineAndColumn(editor.text, line, column)))
    }

    val openFile = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) scope.launch {
            try {
                val (name, text) = withContext(Dispatchers.IO) { WorkbenchFiles.read(context, uri) }
                session.load(text, name)
            } catch (e: IOException) {
                session.say("The file could not be opened: ${e.message}", error = true)
            } catch (e: SecurityException) {
                session.say("Android did not allow opening that file.", error = true)
            }
        }
    }
    var toWrite by remember { mutableStateOf<String?>(null) }
    val saveFile = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/octet-stream")) { uri ->
        val text = toWrite
        toWrite = null
        if (uri != null && text != null) scope.launch {
            try {
                withContext(Dispatchers.IO) { WorkbenchFiles.write(context, uri, text) }
                session.say("Saved.")
            } catch (e: IOException) {
                session.say("The file could not be saved: ${e.message}", error = true)
            } catch (e: SecurityException) {
                session.say("Android did not allow saving there.", error = true)
            }
        }
    }

    LaunchedEffect(jumpTarget?.revision) {
        val jt = jumpTarget ?: return@LaunchedEffect
        if (jt.revision > 0) {
            activePane = IdeWorkspacePane.WORKBENCH
            jumpLine = jt.line1Based.coerceAtLeast(1)
            moveTo(jt.line1Based, jt.col1Based)
        }
    }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            // Keep the archived lab source byte-for-byte, including the trailing LF used by its SHA-256.
            val cleaned = if (QuantumLabPolicy.draft(incomingDraft)) incomingDraft
                else incomingDraft.removePrefix("__COMPILE_DNA__:").trim()
            val lower = cleaned.lowercase(Locale.US)
            if ("openqasm" in lower || "organism " in lower || "qubit[" in lower || "helix " in lower) {
                session.load(cleaned, if ("openqasm" in lower) "shared.qasm" else "shared.dna")
                activePane = IdeWorkspacePane.WORKBENCH
            } else {
                captureGuard.submitCapture(cleaned, "inbox/shared_capture.md", "OPERATOR_LOCAL", "stage")
                activePane = IdeWorkspacePane.CAPTURE
            }
            onConsumeIncomingDraft()
        }
    }

    val editorCard: @Composable () -> Unit = {
        WorkbenchEditorCard(
            state = state,
            editor = editor,
            onEdit = { next ->
                if (next.text != editor.text) jumpLine = null
                editor = next
                session.edit(next.text)
            },
            jumpLine = jumpLine,
            onJump = ::moveTo,
            onForm = session::setForm,
            onRun = session::run,
            onStop = session::stop,
            onOpenFile = { openFile.launch(arrayOf("*/*")) },
            onSaveFile = { toWrite = state.source; saveFile.launch(state.fileName) },
            onKernel = { session.load(it, "ZzKernel.dna") },
            onPromote = state.run?.recordId?.let { id ->
                {
                    val run = state.run!!
                    onPromoteSeed(
                        MissionDraftSeed(
                            title = "Review circuit ${run.name}",
                            objective = "Review the local simulation ${run.name} (${run.tier}, ${run.shots} shots, seed ${run.seed}), record $id.\n\n${run.source.take(20_000)}",
                            kind = "research",
                        )
                    )
                }
            },
        )
    }
    val resultCards: @Composable () -> Unit = {
        state.run?.let { WorkbenchResultCard(it, stale = it.source != state.source) }
        WorkbenchCircuitCard(state)
        WorkbenchRecordsCard(
            records = state.records,
            busy = state.busy != null,
            notice = state.notice,
            onCheck = session::check,
            onRerun = session::rerun,
            onOpen = session::openRecord,
            onExport = { id ->
                scope.launch {
                    try {
                        toWrite = session.recordText(id)
                        saveFile.launch("$id.json")
                    } catch (e: IllegalArgumentException) {
                        session.say(WorkbenchSession.sentence(e.message), error = true, record = id)
                    } catch (e: IOException) {
                        session.say(WorkbenchSession.sentence(e.message), error = true, record = id)
                    }
                }
            },
        )
        CircuitAnalysisSection(
            source = state.current?.let { c -> c.compiled?.qasm ?: c.dynamic?.let { state.source } },
            dna = state.source,
            name = state.current?.compiled?.name?.takeIf { it != "circuit" } ?: state.fileName,
            open = analysisOpen,
            onToggle = { analysisOpen = !analysisOpen },
            tier = activeTier,
            target = activeTarget,
            onFork = { qasm -> session.load(qasm, "optimized.qasm") },
        )
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wideSplit = maxWidth >= 840.dp

        Column(Modifier.fillMaxSize()) {
            Surface(color = HorusPalette.BgElevated) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    FilledTonalButton(
                        modifier = Modifier.testTag("ide_quantum_agent_lab"),
                        onClick = { QuantumLabActivity.open(context) },
                    ) { Text("Quantum Agent Lab") }
                    if (activePane == IdeWorkspacePane.WORKBENCH) {
                        // A new draft invalidates the old quote and cancels its pending UI updates.
                        key(state.current?.compiled, state.loaded) {
                            OpenQuantumButton(coordinator, state.current?.compiled, state.form.shots)
                        }
                    }
                    // One bar for every choice the screen used to stack as chip rows: the pane, and in
                    // the IDE the example circuit and, with the analysis open, the execution tier and the backend target.
                    for (picker in QuantumBarModel.pickersFor(activePane, analysisOpen)) {
                        when (picker) {
                            QuantumBarPicker.PANE -> HorusPickerChip(
                                label = activePane.label,
                                options = IdeWorkspacePane.entries.map { it.label },
                                selectedIndex = activePane.ordinal,
                                onSelect = { activePane = IdeWorkspacePane.entries[it] },
                                testTag = "ide_pane_picker",
                            )
                            QuantumBarPicker.CIRCUIT -> {
                                val templates = HorusQuantumEngine.STARTER_CIRCUITS
                                val current = templates.indexOfFirst { it.source == state.source }
                                HorusPickerChip(
                                    label = templates.getOrNull(current)?.let { "${it.id} (${it.qubits}Q)" } ?: "Examples",
                                    options = templates.map { "${it.category}: ${it.id} (${it.qubits}Q)" },
                                    selectedIndex = current,
                                    onSelect = { session.load(templates[it].source, templates[it].fileName) },
                                    testTag = "ide_circuit_picker",
                                )
                            }
                            QuantumBarPicker.TIER -> HorusPickerChip(
                                label = activeTier.badge,
                                options = QuantumExecutionTier.entries.map { it.badge },
                                selectedIndex = activeTier.ordinal,
                                onSelect = { tierIdx = it },
                                testTag = "ide_tier_picker",
                            )
                            QuantumBarPicker.TARGET -> HorusPickerChip(
                                label = activeTarget.shortTitle,
                                options = QuantumBackendTarget.entries.map { it.title },
                                selectedIndex = activeTarget.ordinal,
                                onSelect = { targetIdx = it },
                                testTag = "ide_target_picker",
                            )
                        }
                    }
                }
            }
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(2.dp)
                    .background(
                        Brush.horizontalGradient(
                            listOf(
                                HorusPalette.AccentCyan,
                                HorusPalette.VerifiedGreen,
                                HorusPalette.ResearchViolet,
                            )
                        )
                    ),
            )

            if (wideSplit && activePane == IdeWorkspacePane.WORKBENCH) {
                Row(Modifier.fillMaxSize()) {
                    Column(
                        modifier = Modifier.weight(1f).fillMaxHeight().verticalScroll(rememberScrollState()).padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) { editorCard() }
                    VerticalDivider(color = HorusPalette.BorderSubtle)
                    Column(
                        modifier = Modifier.weight(1f).fillMaxHeight().verticalScroll(rememberScrollState()).padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) { resultCards() }
                }
            } else {
                Column(
                    modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    when (activePane) {
                        IdeWorkspacePane.WORKBENCH -> {
                            editorCard()
                            resultCards()
                        }
                        IdeWorkspacePane.CAPTURE -> CaptureAndVoicePane(captureGuard, isis, coordinator, onPromoteSeed)
                        IdeWorkspacePane.POWER_VAULT -> PowerAndVaultPane(watchdog)
                        IdeWorkspacePane.EVIDENCE -> EvidenceAndQualificationPane()
                    }
                }
            }
        }
    }
}

/** Files the user picks in Android's own dialog. Nothing else on the phone is read or written. */
private object WorkbenchFiles {
    fun read(context: Context, uri: Uri): Pair<String, String> {
        val name = context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
        val limit = DnaLang.MAX_SOURCE
        val bytes = (context.contentResolver.openInputStream(uri) ?: throw IOException("it is not available")).use { input ->
            val out = ByteArrayOutputStream()
            val part = ByteArray(65_536)
            while (true) {
                val n = input.read(part)
                if (n < 0) break
                out.write(part, 0, n)
                if (out.size() > limit) throw IOException("it is larger than a program can be")
            }
            out.toByteArray()
        }
        val text = try {
            Charsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString()
        } catch (e: CharacterCodingException) {
            throw IOException("it is not a text file", e)
        }
        return (name ?: "opened.dna") to text.removePrefix("\uFEFF").replace("\r\n", "\n")
    }

    fun write(context: Context, uri: Uri, text: String) {
        // "wt" cuts off what is left of a longer file.
        (context.contentResolver.openOutputStream(uri, "wt") ?: throw IOException("the place is not available")).use { it.write(text.toByteArray(Charsets.UTF_8)) }
    }
}

private class CircuitAnalysis(val sim: HorusQuantumEngine.QuantumSimulationResult, val opt: HorusQuantumOptimizer.OptimizationReport)

/** The diagram, optimizer and backend estimates. Worked out only when opened, and never part of a record. */
@Composable
private fun CircuitAnalysisSection(
    source: String?,
    dna: String,
    name: String,
    open: Boolean,
    onToggle: () -> Unit,
    tier: QuantumExecutionTier,
    target: QuantumBackendTarget,
    onFork: (String) -> Unit,
) {
    var heronP2 by rememberSaveable { mutableFloatStateOf(0.006f) }
    val analysis by produceState<Pair<CircuitAnalysis?, String?>>(null to null, source, open) {
        value = null to null
        if (!open) return@produceState
        value = if (source == null) null to "Fix the errors in the program first." else try {
            withContext(Dispatchers.Default) {
                val circuit = HorusQuantumEngine.parseOpenQasm3(source)
                require(circuit.numQubits <= HorusQuantumEngine.MAX_LOCAL_QUBITS && circuit.ops.size <= 2_000) {
                    "The analysis covers up to ${HorusQuantumEngine.MAX_LOCAL_QUBITS} qubits and 2000 gates."
                }
                val sim = HorusQuantumEngine.simulate(source, circuitName = name)
                CircuitAnalysis(sim, HorusQuantumOptimizer.runPassOrderingSearch(sim.circuit)) to null
            }
        } catch (e: IllegalArgumentException) {
            null to WorkbenchSession.sentence(e.message)
        }
    }
    SectionCard(
        title = "Circuit analysis",
        subtitle = "Diagram, optimizer and rough hardware estimates",
        trailing = { TextButton(onClick = onToggle, modifier = Modifier.testTag("ide_analysis_toggle")) { Text(if (open) "Hide" else "Show", fontSize = 12.sp) } },
    ) {
        if (open) {
            Text(
                "The hardware numbers come from gate counts and assumed error rates. They are not measurements, and delays are ignored.",
                fontSize = 12.sp, color = HorusPalette.TextSecondary,
            )
            analysis.second?.let { Text(it, fontSize = 12.sp, color = HorusPalette.WarningAmber) }
            if (analysis.first == null && analysis.second == null) Text("Working…", fontSize = 12.sp, color = HorusPalette.TextMuted)
        }
    }
    val a = analysis.first ?: return
    val matrix = remember(a, heronP2) { HorusQuantumOptimizer.computeDecisionMatrix(a.sim, heronP2 = heronP2.toDouble()) }
    ExecutionTierAndCapsuleBar(a.sim, a.opt, matrix, tier, target)
    QuantumCircuitDiagramCard(a.sim.circuit, dna, a.opt)
    Quantum3dHistogramSuiteCard(a.sim, matrix)
    BlochSphereVisualizerCard(a.sim.blochStates)
    FaultInjectionVsControlCard(a.sim.circuit)
    PassOrderingOptimizerCard(a.opt, onForkOptimizedQasm = onFork)
    ThreeColumnDecisionMatrixCard(result = a.sim, heronP2 = heronP2, onHeronP2Change = { heronP2 = it }, matrix = matrix)
}

@Composable
private fun CaptureAndVoicePane(
    guard: HorusCaptureGovernanceGuard,
    isis: IsisVoiceController,
    coordinator: HorusWorkstationCoordinator,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
) {
    val context = LocalContext.current
    val voiceState by isis.state.collectAsState()
    var draftText by rememberSaveable { mutableStateOf("") }
    var targetPath by rememberSaveable { mutableStateOf("inbox/quantum_note.md") }
    var trustClass by rememberSaveable { mutableStateOf("OPERATOR_LOCAL") }
    var mode by rememberSaveable { mutableStateOf("stage") }
    var statusBanner by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var ledgerTick by remember { mutableIntStateOf(0) }

    val micPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            isis.startListening { transcript ->
                draftText = if (draftText.isBlank()) transcript else "$draftText\n$transcript"
            }
        } else {
            statusBanner = "Microphone permission denied — type note manually below." to false
        }
    }

    SectionCard(
        title = "Hash-Chained Capture Inbox & ISIS Voice Dictation",
        subtitle = "Trojan Source bidi scrub · SafePathGuard · decimal-string JCS nonce · training_eligible=false",
        badge = if (guard.verifyChainIntegrity()) "CHAIN VERIFIED" else "CHAIN ERROR",
        badgeColor = HorusPalette.VerifiedGreen,
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            FilterChip(
                selected = trustClass == "OPERATOR_LOCAL",
                onClick = { trustClass = "OPERATOR_LOCAL" },
                label = { Text("OPERATOR_LOCAL") },
            )
            FilterChip(
                selected = trustClass == "UNTRUSTED_EXTERNAL",
                onClick = { trustClass = "UNTRUSTED_EXTERNAL" },
                label = { Text("UNTRUSTED_EXTERNAL") },
            )
            FilterChip(
                selected = mode == "advance",
                onClick = { mode = if (mode == "stage") "advance" else "stage" },
                label = { Text("Mode: $mode") },
            )
        }

        OutlinedTextField(
            value = targetPath,
            onValueChange = { targetPath = it },
            label = { Text("Target workspace path (SafePathGuard checked)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth().testTag("ide_capture_path_input"),
        )

        OutlinedTextField(
            value = draftText,
            onValueChange = { draftText = it },
            label = {
                Text(
                    if (voiceState.listening) "Listening… ${voiceState.partialTranscript}"
                    else "Capture research note, bug report, or DNA-Lang snippet"
                )
            },
            minLines = 4,
            maxLines = 8,
            modifier = Modifier.fillMaxWidth().testTag("ide_capture_body_input"),
        )

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            FilledTonalButton(
                onClick = {
                    if (voiceState.listening) {
                        isis.stopListening()
                    } else {
                        val hasPerm = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
                        if (hasPerm) {
                            isis.startListening { transcript ->
                                draftText = if (draftText.isBlank()) transcript else "$draftText\n$transcript"
                            }
                        } else {
                            micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                        }
                    }
                },
                modifier = Modifier.testTag("ide_voice_dictate_button"),
            ) {
                Icon(Icons.Default.Mic, contentDescription = "Toggle ISIS Voice Dictation")
                Text(if (voiceState.listening) " Stop Mic" else " Dictate (ISIS)")
            }

            Button(
                onClick = {
                    when (val res = guard.submitCapture(draftText, targetPath, trustClass, mode)) {
                        is HorusCaptureGovernanceGuard.CaptureDecision.Accepted -> {
                            val warnSuffix = if (res.entry.sys024Warnings.isNotEmpty()) {
                                " • Quarantined flags: ${res.entry.sys024Warnings.joinToString()}"
                            } else ""
                            statusBanner = "Receipt #${res.entry.sequence} minted (${res.entry.entryHashSha256.take(16)}…)$warnSuffix" to true
                            coordinator.prefs.enqueueOfflineDraft(
                                title = "IDE Capture #${res.entry.sequence} (${res.entry.targetPath})",
                                objective = res.entry.sanitizedText,
                                kind = "research",
                                sourceSurface = "antigravity_capture_ledger",
                            )
                            draftText = ""
                            ledgerTick++
                        }
                        is HorusCaptureGovernanceGuard.CaptureDecision.Rejected -> {
                            statusBanner = "HTTP ${res.httpStatus} ${res.code}: ${res.reason}" to false
                        }
                    }
                },
                modifier = Modifier.testTag("ide_commit_capture_button"),
            ) {
                Text("Commit Receipt")
            }

            OutlinedButton(
                onClick = {
                    val res = guard.submitCapture("Attempt secret write", ".env.local", "UNTRUSTED_EXTERNAL", "advance")
                    if (res is HorusCaptureGovernanceGuard.CaptureDecision.Rejected) {
                        statusBanner = "Verified Fail-Closed -> HTTP ${res.httpStatus} ${res.code}: ${res.reason}" to false
                    }
                },
                modifier = Modifier.testTag("ide_test_safepath_403_button"),
            ) {
                Icon(Icons.Default.Security, contentDescription = "Test 403 SafePathGuard")
                Text(" Test .env 403")
            }
        }

        statusBanner?.let { (msg, ok) ->
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = (if (ok) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose).copy(alpha = 0.14f),
                border = BorderStroke(1.dp, if (ok) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(
                    text = msg,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                    color = if (ok) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
                    modifier = Modifier.padding(10.dp),
                )
            }
        }

        val entries = remember(ledgerTick) { guard.ledger().reversed() }
        for (entry in entries.take(6)) {
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(
                            "#${entry.sequence} • ${entry.targetPath} • nonce=${entry.monotonicNonceDecimal}",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp,
                            color = HorusPalette.AccentCyan,
                        )
                        StatusBadge("training=false", HorusPalette.ResearchViolet)
                    }
                    Text(entry.sanitizedText, fontSize = 12.5.sp, color = HorusPalette.TextPrimary, maxLines = 3)
                    if (entry.sys024Warnings.isNotEmpty()) {
                        Text(
                            "SYS-024 Quarantine: ${entry.sys024Warnings.joinToString("; ")}",
                            fontSize = 11.sp,
                            color = HorusPalette.WarningAmber,
                        )
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            "prev ${entry.prevHashSha256.take(10)}… -> sha ${entry.entryHashSha256.take(14)}…",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 10.5.sp,
                            color = HorusPalette.TextMuted,
                            modifier = Modifier.weight(1f),
                        )
                        TextButton(onClick = {
                            onPromoteSeed(MissionDraftSeed("Capture #${entry.sequence}", entry.sanitizedText, "engineering"))
                        }) {
                            Text("Promote", fontSize = 11.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PowerAndVaultPane(watchdog: HorusPowerAndLinkWatchdog) {
    val context = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    val events = remember(tick) { watchdog.events().reversed() }
    val prof = watchdog.profile

    SectionCard(
        title = "Node Beta Power & S3/S4 Link Watchdog (HA-02)",
        subtitle = "BIOS ${prof.biosVersion} · Win ${prof.windowsVersion} · USB Limit ${prof.usbChargeLimit}% · credentials_earned=${prof.credentialsEarned}",
        badge = "S3 Wakes: ${watchdog.s3WakeCount}",
        badgeColor = HorusPalette.AccentCyan,
    ) {
        KpiMetricRow(
            listOf(
                KpiMetric("WSL vEthernet", if ("REBOUND" in watchdog.wslBridgeState) "REBOUND" else "REBIND", HorusPalette.WarningAmber),
                KpiMetric("ADB Reverse", "8776->8777", HorusPalette.VerifiedGreen),
                KpiMetric("Ring Buffer", "${events.size}/${HorusPowerAndLinkWatchdog.RING_BUFFER_CAPACITY}", HorusPalette.AccentCyan),
            )
        )

        for (adapter in watchdog.adapters) {
            Surface(
                shape = RoundedCornerShape(12.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(adapter.name, fontWeight = FontWeight.SemiBold, fontSize = 13.sp, color = HorusPalette.TextPrimary)
                        Text(adapter.ipv4, fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = HorusPalette.AccentCyan)
                    }
                    Text("${adapter.description} · MAC ${adapter.macAddress}", fontSize = 11.sp, color = HorusPalette.TextMuted)
                    Text(adapter.status, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.WarningAmber)
                    Text(adapter.profileAdvisory, fontSize = 11.5.sp, color = HorusPalette.TextSecondary)
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Button(
                onClick = {
                    watchdog.recordHeartbeatTick(deltaMs = 14_850L, autoHeal = true)
                    tick++
                },
                modifier = Modifier.testTag("ide_simulate_s3_wake_button"),
            ) {
                Icon(Icons.Default.Refresh, contentDescription = "Simulate S3/S4 Sleep Wake Rebind")
                Text(" Simulate S3/S4 Wake & Rebind")
            }
            OutlinedButton(onClick = { copyToClipboard(context, "HORUS ADB Rebind", watchdog.recoveryScriptSnippet()) }) {
                Text("Copy adb reverse")
            }
            OutlinedButton(onClick = { copyToClipboard(context, "HORUS Wake Task", watchdog.powerShellWakeTaskSnippet()) }) {
                Text("Copy Wake Task PS1")
            }
        }

        Text(
            text = "HA-02 USER_PROCESS_INIT SHA-256: ${watchdog.sessionInitSha256.take(32)}…",
            fontFamily = FontFamily.Monospace,
            fontSize = 10.5.sp,
            color = HorusPalette.VerifiedGreen,
        )

        for (ev in events.take(4)) {
            Text(
                text = "[#${ev.sequence} ${ev.kind}] ${ev.detail}",
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = HorusPalette.TextSecondary,
            )
        }
    }

    SectionCard(
        title = "Read-Only Vault Readiness (${HorusVaultAndEvidenceRepository.WORKSPACE_OWNER})",
        subtitle = "Workspace ${HorusVaultAndEvidenceRepository.WORKSPACE_ID} · Zero secret input fields",
        badge = "6 ACTIVE · 1 STORED",
        badgeColor = HorusPalette.VerifiedGreen,
    ) {
        Text(
            text = HorusVaultAndEvidenceRepository.ENCRYPTION_SPEC,
            fontSize = 11.5.sp,
            fontFamily = FontFamily.Monospace,
            color = HorusPalette.AccentCyan,
        )
        for (item in HorusVaultAndEvidenceRepository.VAULT_PROVIDERS) {
            val badgeCol = when (item.status) {
                "ACTIVE" -> HorusPalette.VerifiedGreen
                "STORED_ONLY" -> HorusPalette.WarningAmber
                else -> HorusPalette.TextMuted
            }
            Row(
                modifier = Modifier.fillMaxWidth().padding(vertical = 3.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Column(Modifier.weight(1f)) {
                    Text("${item.provider} (${item.authKind})", fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp, color = HorusPalette.TextPrimary)
                    Text("${item.endpointOrNote} · fp:${item.fingerprintPrefix}", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                }
                StatusBadge(item.status, badgeCol)
            }
        }
    }
}

@Composable
private fun EvidenceAndQualificationPane() {
    var query by rememberSaveable { mutableStateOf("") }
    var filter by rememberSaveable { mutableStateOf("ALL") }
    val hits = remember(query, filter) { HorusVaultAndEvidenceRepository.semanticSearch(query, filter) }

    var pairsInput by rememberSaveable { mutableStateOf("56") }
    var candWinsInput by rememberSaveable { mutableStateOf("36") }
    var baseWinsInput by rememberSaveable { mutableStateOf("20") }
    var gainInput by rememberSaveable { mutableStateOf("7.5") }

    val qual = remember(pairsInput, candWinsInput, baseWinsInput, gainInput) {
        val gain = gainInput.toDoubleOrNull() ?: 0.0
        HorusVaultAndEvidenceRepository.evaluateComponentQualification(
            matchedPairs = pairsInput.toIntOrNull() ?: 0,
            candidateWins = candWinsInput.toIntOrNull() ?: 0,
            baselineWins = baseWinsInput.toIntOrNull() ?: 0,
            baselineCompletionPct = 70.0,
            candidateCompletionPct = 70.0 + gain,
            baselineInterventions = 10.0,
            candidateInterventions = 7.5,
            baselineRecurrence = 8.0,
            candidateRecurrence = 5.5,
        )
    }

    SectionCard(
        title = "OSIRIS Audited Evidence Index & TF-IDF Semantic Search",
        subtitle = "HP004-B & HP004B-B VERIFIED · τ-Phase & SYS-024 quarantined claims separated",
        badge = "${hits.size} HITS",
        badgeColor = HorusPalette.AccentCyan,
    ) {
        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            label = { Text("Semantic TF-IDF search (e.g., ibm_fez, Ramsey, Laflamme, tau phase)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth().testTag("ide_evidence_search_input"),
        )
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            for (st in listOf("ALL", "VERIFIED", "REPORTED-UNVERIFIED", "CONTRADICTED", "REFUTED-BY-OWN-DATA", "SIMULATED")) {
                FilterChip(
                    selected = filter == st,
                    onClick = { filter = st },
                    label = { Text(st, fontSize = 11.sp) },
                )
            }
        }
        for (hit in hits) {
            val col = when (hit.status) {
                "VERIFIED" -> HorusPalette.VerifiedGreen
                "CLASSICAL_SIMULATION" -> HorusPalette.AccentCyan
                "REPORTED-UNVERIFIED" -> HorusPalette.WarningAmber
                else -> HorusPalette.ErrorRose
            }
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, col.copy(alpha = 0.36f)),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            "${hit.id} • ${hit.title}",
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 12.5.sp,
                            color = HorusPalette.TextPrimary,
                            modifier = Modifier.weight(1f),
                        )
                        StatusBadge(hit.status, col)
                    }
                    Text(hit.snippet, fontSize = 11.5.sp, color = HorusPalette.TextSecondary)
                    if (query.isNotBlank()) {
                        Text(
                            "TF-IDF cosine similarity: ${"%.3f".format(Locale.US, hit.cosineScore)}",
                            fontSize = 10.5.sp,
                            fontFamily = FontFamily.Monospace,
                            color = HorusPalette.TextMuted,
                        )
                    }
                }
            }
        }
    }

    SectionCard(
        title = "HORUS Component Qualification Gate",
        subtitle = ">= 50 matched pairs · +5 pp completion / -20% intervention / -25% recurrence · one-sided sign-test p < 0.05",
        badge = if (qual.qualified) "QUALIFIED" else "HOLD",
        badgeColor = if (qual.qualified) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            OutlinedTextField(pairsInput, { pairsInput = it }, label = { Text("Pairs") }, singleLine = true, modifier = Modifier.weight(1f))
            OutlinedTextField(candWinsInput, { candWinsInput = it }, label = { Text("Cand Wins") }, singleLine = true, modifier = Modifier.weight(1f))
            OutlinedTextField(baseWinsInput, { baseWinsInput = it }, label = { Text("Base Wins") }, singleLine = true, modifier = Modifier.weight(1f))
            OutlinedTextField(gainInput, { gainInput = it }, label = { Text("+pp Gain") }, singleLine = true, modifier = Modifier.weight(1f))
        }
        Text(
            text = qual.verdict,
            fontFamily = FontFamily.Monospace,
            fontSize = 12.sp,
            color = if (qual.qualified) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
        )
    }
}
