package org.horus.app

import android.Manifest
import android.content.pm.PackageManager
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Security
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import java.util.Locale

@Composable
fun AntigravityIdeScreen(
    coordinator: HorusWorkstationCoordinator,
    isis: IsisVoiceController,
    incomingDraft: String,
    onConsumeIncomingDraft: () -> Unit,
    onPromoteSeed: (MissionDraftSeed) -> Unit,
    jumpTarget: EditorJumpTarget? = null,
) {
    val starterList = HorusQuantumEngine.STARTER_CIRCUITS
    var activePane by rememberSaveable { mutableStateOf(IdeWorkspacePane.WORKBENCH) }
    var selectedTemplateId by rememberSaveable { mutableStateOf(starterList.first().id) }
    var editorSource by rememberSaveable { mutableStateOf(starterList.first().source) }
    var cursorOffset by rememberSaveable { mutableIntStateOf(0) }
    var highlightedFaultLine by rememberSaveable { mutableIntStateOf(0) }
    var shotsInput by rememberSaveable { mutableStateOf("1024") }
    var seedInput by rememberSaveable { mutableStateOf("42") }
    var tierIdx by rememberSaveable { mutableIntStateOf(0) }
    var targetIdx by rememberSaveable { mutableIntStateOf(0) }
    val activeTier = QuantumBarModel.pick(QuantumExecutionTier.entries, tierIdx)
    val activeTarget = QuantumBarModel.pick(QuantumBackendTarget.entries, targetIdx)
    var simResult by remember {
        mutableStateOf(
            HorusQuantumEngine.simulate(
                rawSource = starterList.first().source,
                shots = 1024,
                seed = 42,
                circuitName = starterList.first().id,
            )
        )
    }

    val captureGuard = remember { HorusCaptureGovernanceGuard() }
    val watchdog = remember { HorusPowerAndLinkWatchdog() }
    var heronP2 by rememberSaveable { mutableFloatStateOf(0.006f) }

    val optReport = remember(simResult.circuit) {
        HorusQuantumOptimizer.runPassOrderingSearch(simResult.circuit)
    }
    val decisionMatrix = remember(simResult, heronP2) {
        HorusQuantumOptimizer.computeDecisionMatrix(simResult, heronP2 = heronP2.toDouble())
    }
    val selectTemplate: (HorusQuantumEngine.StarterCircuitTemplate) -> Unit = { tmpl ->
        selectedTemplateId = tmpl.id
        editorSource = tmpl.source
        cursorOffset = 0
        highlightedFaultLine = 0
        simResult = HorusQuantumEngine.simulate(
            tmpl.source,
            shotsInput.toIntOrNull() ?: 1024,
            seedInput.toIntOrNull() ?: 42,
            tmpl.id,
        )
    }
    val forkOptimizedToEditor: (String) -> Unit = { optimizedQasm ->
        editorSource = optimizedQasm
        cursorOffset = 0
        highlightedFaultLine = 0
        simResult = HorusQuantumEngine.simulate(
            rawSource = optimizedQasm,
            shots = shotsInput.toIntOrNull() ?: 1024,
            seed = seedInput.toIntOrNull() ?: 42,
            circuitName = "${simResult.circuit.name}_opt",
        )
    }

    LaunchedEffect(jumpTarget?.revision) {
        val jt = jumpTarget ?: return@LaunchedEffect
        if (jt.revision > 0) {
            activePane = IdeWorkspacePane.WORKBENCH
            highlightedFaultLine = jt.line1Based.coerceAtLeast(1)
            cursorOffset = EditorLineCursorMetrics.offsetForLineAndColumn(editorSource, jt.line1Based, jt.col1Based)
        }
    }

    LaunchedEffect(incomingDraft) {
        if (incomingDraft.isNotBlank()) {
            val cleaned = incomingDraft.removePrefix("__COMPILE_DNA__:").trim()
            val lower = cleaned.lowercase(Locale.US)
            if ("openqasm" in lower || "organism " in lower || "qubit[" in lower || "helix " in lower) {
                editorSource = cleaned
                cursorOffset = 0
                simResult = HorusQuantumEngine.simulate(cleaned, 1024, 42, "CapturedCircuit")
                activePane = IdeWorkspacePane.WORKBENCH
            } else {
                captureGuard.submitCapture(cleaned, "inbox/shared_capture.md", "OPERATOR_LOCAL", "stage")
                activePane = IdeWorkspacePane.CAPTURE
            }
            onConsumeIncomingDraft()
        }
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
                    // One bar for every choice the screen used to stack as chip rows: the pane, and in
                    // the IDE the starter circuit, the execution tier and the backend target.
                    for (picker in QuantumBarModel.pickersFor(activePane)) {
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
                                val current = templates.indexOfFirst { it.id == selectedTemplateId }
                                HorusPickerChip(
                                    label = templates.getOrNull(current)?.let { "${it.id} (${it.qubits}Q)" } ?: "Circuit",
                                    options = templates.map { "${it.category}: ${it.id} (${it.qubits}Q)" },
                                    selectedIndex = current,
                                    onSelect = { selectTemplate(templates[it]) },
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
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxHeight()
                            .verticalScroll(rememberScrollState())
                            .padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        ExecutionTierAndCapsuleBar(simResult, optReport, decisionMatrix, activeTier, activeTarget)
                        WorkbenchEditorSection(
                            selectedTemplateId = selectedTemplateId,
                            editorSource = editorSource,
                            cursorOffset = cursorOffset,
                            faultLine = highlightedFaultLine.takeIf { it > 0 },
                            simResult = simResult,
                            shotsInput = shotsInput,
                            seedInput = seedInput,
                            onSourceAndCursorChange = { src, cur ->
                                editorSource = src
                                cursorOffset = cur
                            },
                            onShotsChange = { shotsInput = it },
                            onSeedChange = { seedInput = it },
                            onRunSim = {
                                simResult = HorusQuantumEngine.simulate(
                                    editorSource,
                                    shotsInput.toIntOrNull() ?: 1024,
                                    seedInput.toIntOrNull() ?: 42,
                                    selectedTemplateId,
                                )
                            },
                            onPromote = {
                                onPromoteSeed(
                                    MissionDraftSeed(
                                        title = "Quantum Circuit Verification: ${simResult.circuit.name}",
                                        objective = "Verify ${simResult.circuit.name} (${simResult.circuit.numQubits}Q) receipt ${simResult.receipt.receiptId}\n\n${simResult.circuit.openQasm3}",
                                        kind = "research",
                                    )
                                )
                            },
                        )
                        FaultInjectionVsControlCard(simResult.circuit)
                        PassOrderingOptimizerCard(optReport, onForkOptimizedQasm = forkOptimizedToEditor)
                    }
                    VerticalDivider(color = HorusPalette.BorderSubtle)
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxHeight()
                            .verticalScroll(rememberScrollState())
                            .padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        QuantumCircuitDiagramCard(simResult.circuit, editorSource, optReport)
                        Quantum3dHistogramSuiteCard(simResult, decisionMatrix)
                        BlochSphereVisualizerCard(simResult.blochStates)
                        ThreeColumnDecisionMatrixCard(
                            result = simResult,
                            heronP2 = heronP2,
                            onHeronP2Change = { heronP2 = it },
                            matrix = decisionMatrix,
                        )
                        RoutingAndReceiptCard(simResult)
                    }
                }
            } else {
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .verticalScroll(rememberScrollState())
                        .padding(14.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        when (activePane) {
                            IdeWorkspacePane.WORKBENCH -> {
                                ExecutionTierAndCapsuleBar(simResult, optReport, decisionMatrix, activeTier, activeTarget)
                                WorkbenchEditorSection(
                                    selectedTemplateId = selectedTemplateId,
                                    editorSource = editorSource,
                                    cursorOffset = cursorOffset,
                                    faultLine = highlightedFaultLine.takeIf { it > 0 },
                                    simResult = simResult,
                                    shotsInput = shotsInput,
                                    seedInput = seedInput,
                                    onSourceAndCursorChange = { src, cur ->
                                        editorSource = src
                                        cursorOffset = cur
                                    },
                                    onShotsChange = { shotsInput = it },
                                    onSeedChange = { seedInput = it },
                                    onRunSim = {
                                        simResult = HorusQuantumEngine.simulate(
                                            editorSource,
                                            shotsInput.toIntOrNull() ?: 1024,
                                            seedInput.toIntOrNull() ?: 42,
                                            selectedTemplateId,
                                        )
                                    },
                                    onPromote = {
                                        onPromoteSeed(
                                            MissionDraftSeed(
                                                title = "Quantum Circuit Verification: ${simResult.circuit.name}",
                                                objective = "Verify ${simResult.circuit.name} (${simResult.circuit.numQubits}Q) receipt ${simResult.receipt.receiptId}",
                                                kind = "research",
                                            )
                                        )
                                    },
                                )
                                QuantumCircuitDiagramCard(simResult.circuit, editorSource, optReport)
                                Quantum3dHistogramSuiteCard(simResult, decisionMatrix)
                                BlochSphereVisualizerCard(simResult.blochStates)
                                FaultInjectionVsControlCard(simResult.circuit)
                                PassOrderingOptimizerCard(optReport, onForkOptimizedQasm = forkOptimizedToEditor)
                                ThreeColumnDecisionMatrixCard(
                                    result = simResult,
                                    heronP2 = heronP2,
                                    onHeronP2Change = { heronP2 = it },
                                    matrix = decisionMatrix,
                                )
                                RoutingAndReceiptCard(simResult)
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
}

@Composable
private fun WorkbenchEditorSection(
    selectedTemplateId: String,
    editorSource: String,
    cursorOffset: Int,
    faultLine: Int?,
    simResult: HorusQuantumEngine.QuantumSimulationResult,
    shotsInput: String,
    seedInput: String,
    onSourceAndCursorChange: (String, Int) -> Unit,
    onShotsChange: (String) -> Unit,
    onSeedChange: (String) -> Unit,
    onRunSim: () -> Unit,
    onPromote: () -> Unit,
) {
    var tfValue by remember(editorSource, cursorOffset) {
        val safe = cursorOffset.coerceIn(0, editorSource.length)
        mutableStateOf(TextFieldValue(text = editorSource, selection = TextRange(safe)))
    }
    val cursorMetrics = remember(tfValue.text, tfValue.selection.end) {
        EditorLineCursorMetrics.resolveCursor(tfValue.text, tfValue.selection.end)
    }

    SectionCard(
        title = "Antigravity DNA-Lang & OpenQASM 3.0 Workbench",
        subtitle = "Deterministic Mulberry32 statevector & projective QEC branch engine (<=13Q local)",
        badge = if (faultLine != null) "DIAG Ln $faultLine" else "OFFLINE READY",
        badgeColor = if (faultLine != null) HorusPalette.ErrorRose else HorusPalette.VerifiedGreen,
    ) {
        // The starter circuit is picked in the screen's top bar.
        HorusQuantumEngine.STARTER_CIRCUITS.firstOrNull { it.id == selectedTemplateId }?.let { tmpl ->
            Text(tmpl.summary, fontSize = 12.sp, color = HorusPalette.TextSecondary)
        }

        // Line-Numbered Quantum Source Editor + Live Status HUD
        Surface(
            shape = RoundedCornerShape(10.dp),
            color = HorusPalette.BgCode,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column {
                val totalLines = cursorMetrics.totalLines.coerceAtLeast(1)
                Row(Modifier.fillMaxWidth().padding(10.dp)) {
                    Column(
                        modifier = Modifier.padding(end = 10.dp),
                        horizontalAlignment = Alignment.End,
                    ) {
                        for (ln in 1..totalLines) {
                            val isFault = faultLine == ln
                            val isActive = cursorMetrics.line1Based == ln
                            val prefix = when {
                                isFault -> "● "
                                isActive -> "› "
                                else -> "  "
                            }
                            Text(
                                text = "$prefix${ln.toString().padStart(2, ' ')}",
                                fontFamily = HorusFonts.Mono,
                                fontWeight = if (isFault || isActive) FontWeight.Bold else FontWeight.Normal,
                                fontSize = 12.sp,
                                lineHeight = 18.sp,
                                textAlign = TextAlign.End,
                                color = when {
                                    isFault -> HorusPalette.ErrorRose
                                    isActive -> HorusPalette.AccentCyan
                                    else -> HorusPalette.TextMuted
                                },
                            )
                        }
                    }

                    Box(
                        Modifier
                            .width(1.dp)
                            .height((totalLines * 18).coerceAtLeast(126).dp)
                            .background(HorusPalette.BorderSubtle),
                    )
                    androidx.compose.foundation.layout.Spacer(Modifier.width(10.dp))

                    BasicTextField(
                        value = tfValue,
                        onValueChange = { next ->
                            tfValue = next
                            onSourceAndCursorChange(next.text, next.selection.end)
                        },
                        textStyle = TextStyle(
                            fontFamily = HorusFonts.Mono,
                            fontSize = 12.sp,
                            lineHeight = 18.sp,
                            color = HorusPalette.VerifiedGreen,
                        ),
                        cursorBrush = SolidColor(HorusPalette.AccentCyan),
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 126.dp)
                            .testTag("ide_source_editor"),
                    )
                }

                HorizontalDivider(color = HorusPalette.BorderSubtle)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(HorusPalette.BgElevated.copy(alpha = 0.72f))
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = 10.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "Ln ${cursorMetrics.line1Based}, Col ${cursorMetrics.column1Based}",
                        fontFamily = HorusFonts.Mono,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 10.5.sp,
                        color = HorusPalette.AccentCyan,
                    )
                    Text(
                        text = "${simResult.circuit.numQubits}Q • ${simResult.circuit.ops.size} ops",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = HorusPalette.VerifiedGreen,
                    )
                    Text(
                        text = simResult.receipt.evidenceClass,
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = HorusPalette.ResearchViolet,
                    )
                    Text(
                        text = "JCS ${simResult.receipt.receiptSha256.take(10)}",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = HorusPalette.TextMuted,
                    )
                }
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            OutlinedTextField(
                value = shotsInput,
                onValueChange = onShotsChange,
                label = { Text("Shots") },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
            OutlinedTextField(
                value = seedInput,
                onValueChange = onSeedChange,
                label = { Text("PRNG Seed") },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Button(
                onClick = onRunSim,
                modifier = Modifier.testTag("ide_run_simulation_button"),
            ) {
                Icon(Icons.Default.PlayArrow, contentDescription = "Run Classical Simulation")
                Text(" Run Classical Sim", fontWeight = FontWeight.SemiBold)
            }
            FilledTonalButton(onClick = onPromote) {
                Text("Promote Mission")
            }
        }
    }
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
