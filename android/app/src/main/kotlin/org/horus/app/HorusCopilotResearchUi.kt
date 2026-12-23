package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun HorusCopilotResearchWorkbenchPanel(
    coordinator: HorusWorkstationCoordinator,
    activeContextTarget: String = "quantum/adaptive_qec.dna",
    onPromoteMission: ((MissionDraftSeed) -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    // 1. Recursive Auto-Enhance & Auto-Advance state
    var rawIntent by rememberSaveable {
        mutableStateOf("Optimize adaptive_qec dnalng Toffoli lowering for ibmfez Heronr2 and verify scorcard")
    }
    var iteration by rememberSaveable { mutableIntStateOf(1) }
    var refining by remember { mutableStateOf(false) }
    var refined by remember {
        mutableStateOf(
            HorusCopilotResearchEngine.autoEnhanceAndAdvance(
                rawIntent = "Optimize adaptive_qec dnalng Toffoli lowering for ibmfez Heronr2 and verify scorcard",
                activeFileOrCircuit = activeContextTarget,
                iteration = 1,
                coordinator = null,
            )
        )
    }

    // 2. AC-001 Evidence Graph & RFC 8785 Bell Golden Vector state
    val graphNodes = remember { HorusCopilotResearchEngine.defaultEvidenceGraphNodes() }
    var selectedNodeId by rememberSaveable { mutableStateOf(graphNodes.first().nodeId) }
    var tamperedShotDelta by rememberSaveable { mutableIntStateOf(0) }
    val receiptCheck = remember(tamperedShotDelta) {
        HorusCopilotResearchEngine.verifyHistogramReceiptJcs(
            counts = mapOf("00" to (494 + tamperedShotDelta), "11" to (530 - tamperedShotDelta)),
        )
    }

    // 3. AC-002 Scientific Claim Verifier & SYS-024 Claims Firewall state
    var claimDraft by rememberSaveable {
        mutableStateOf("Eight AIDEN_BELL_STATE_PROD V3 records exhibit 97.821% even parity (16,027 / 16,384 shots).")
    }
    var requestedLabel by rememberSaveable { mutableStateOf(ScientificClaimClassification.VERIFIED) }
    var execClass by rememberSaveable { mutableStateOf(ExecutionEvidenceClass.ARCHIVED_HARDWARE) }
    var hasReceipt by rememberSaveable { mutableStateOf(true) }
    var hasControl by rememberSaveable { mutableStateOf(true) }
    var attemptsDeploy by rememberSaveable { mutableStateOf(false) }
    val claimVerdict = remember(claimDraft, requestedLabel, execClass, hasReceipt, hasControl, attemptsDeploy) {
        HorusCopilotResearchEngine.verifyScientificClaim(
            claimText = claimDraft,
            requestedLabel = requestedLabel,
            executionClass = execClass,
            hasLinkedArtifactReceipt = hasReceipt,
            hasMatchedControl = hasControl,
            attemptsDeploymentAuthorization = attemptsDeploy,
        )
    }

    // 4. AC-004 Live Zenodo & arXiv Research Radar state
    var radarQuery by rememberSaveable { mutableStateOf("heavy hex quantum error correction toric code") }
    var radarLoading by remember { mutableStateOf(false) }
    var radarError by remember { mutableStateOf<String?>(null) }
    var radarResults by remember { mutableStateOf<List<ResearchOpportunityCard>>(emptyList()) }

    Column(modifier = modifier.fillMaxWidth().testTag("copilot_research_workbench"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        // Panel A: ✨ Auto-Enhance & ≫ Auto-Advance Recursive Specification Compiler
        SectionCard(
            title = "✨ Auto-Enhance & ≫ Auto-Advance Spec Compiler",
            subtitle = "Recursive intent normalization, capability-gap gate & SHA-256 action fingerprint",
            badge = "ITER #$iteration · ${refined.disposition.badge}",
            badgeColor = if (refined.disposition.readyToStage) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
            accentBorder = HorusPalette.BorderAccent,
        ) {
            OutlinedTextField(
                value = rawIntent,
                onValueChange = { rawIntent = it },
                label = { Text("Operator intent (domain typos auto-recovered)") },
                minLines = 2,
                maxLines = 4,
                modifier = Modifier.fillMaxWidth().testTag("auto_enhance_intent_input"),
            )
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(
                    enabled = !refining,
                    onClick = {
                        refining = true
                        scope.launch {
                            refined = withContext(Dispatchers.IO) {
                                HorusCopilotResearchEngine.autoEnhanceAndAdvance(
                                    rawIntent = rawIntent,
                                    activeFileOrCircuit = activeContextTarget,
                                    iteration = iteration,
                                    coordinator = coordinator,
                                )
                            }
                            rawIntent = refined.normalizedIntent
                            refining = false
                        }
                    },
                    modifier = Modifier.testTag("btn_auto_enhance"),
                ) { Text("✨ Auto-Enhance") }

                FilledTonalButton(
                    enabled = !refining,
                    onClick = {
                        refining = true
                        val nextIter = iteration + 1
                        iteration = nextIter
                        scope.launch {
                            refined = withContext(Dispatchers.IO) {
                                HorusCopilotResearchEngine.autoEnhanceAndAdvance(
                                    rawIntent = rawIntent,
                                    activeFileOrCircuit = activeContextTarget,
                                    iteration = nextIter,
                                    coordinator = coordinator,
                                )
                            }
                            rawIntent = refined.normalizedIntent
                            refining = false
                        }
                    },
                    modifier = Modifier.testTag("btn_auto_advance"),
                ) { Text("≫ Auto-Advance (Iter #${iteration + 1})") }

                if (onPromoteMission != null && refined.disposition.readyToStage) {
                    OutlinedButton(
                        onClick = {
                            onPromoteMission(
                                MissionDraftSeed(
                                    title = refined.normalizedIntent.take(58),
                                    objective = "${refined.objectiveBlock}\nConstraints: ${refined.executionConstraintsBlock}",
                                )
                            )
                        },
                    ) { Text("→ Stage Mission") }
                }
            }
            if (refining) LinearProgressIndicator(Modifier.fillMaxWidth())

            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgCode,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("Substrate: ${refined.substrateSource}", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.AccentCyan)
                    Text("1. Objective: ${refined.objectiveBlock}", fontSize = 12.sp)
                    Text("2. Context: ${refined.astAndProvenanceContext}", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextSecondary)
                    Text("3. Constraints: ${refined.executionConstraintsBlock}", fontSize = 11.5.sp, color = HorusPalette.TextSecondary)
                    Text("4. Next Advance: ${refined.nextAdvanceStep}", fontSize = 12.sp, color = HorusPalette.VerifiedGreen, fontWeight = FontWeight.SemiBold)
                }
            }
        }

        // Panel B: AC-001 Research Evidence Graph & RFC 8785 Bell Golden Vector Verifier
        SectionCard(
            title = "AC-001 · Research Evidence Graph & RFC 8785 Verifier",
            subtitle = "Dual source + QASM SHA-256 provenance • Campaign lock ${HorusCopilotResearchEngine.FROZEN_CAMPAIGN_SHA256.take(12)}…",
            badge = receiptCheck.verdict,
            badgeColor = if (receiptCheck.verified) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for (node in graphNodes) {
                    FilterChip(
                        selected = selectedNodeId == node.nodeId,
                        onClick = { selectedNodeId = node.nodeId },
                        label = { Text("${node.circuitName} (${node.qubitWidth}Q)", fontSize = 11.5.sp) },
                    )
                }
            }

            val activeNode = graphNodes.first { it.nodeId == selectedNodeId }
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("${activeNode.project} • ${activeNode.executionClass.label}", fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp, color = HorusPalette.AccentCyan)
                    Text("Hypothesis: ${activeNode.hypothesis}", fontSize = 12.sp)
                    Text(
                        "original_source_sha256: ${activeNode.originalSourceSha256.take(22)}…\n" +
                            "compiled_qasm_sha256:   ${activeNode.compiledQasmSha256.take(22)}…\n" +
                            "job_id: ${activeNode.jobId} • DOI: ${activeNode.publicationDoi ?: "pre-publication"}",
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.TextMuted,
                    )
                    if (activeNode.requiresWideCircuitBackendRouting) {
                        StatusBadge(
                            "WIDTH GUARD: ${activeNode.qubitWidth}Q > 12Q Statevector Limit → Routed to Archived Counts / MPS",
                            HorusPalette.WarningAmber,
                        )
                    }
                    Text("Evidence Summary: ${activeNode.claimSummary}", fontSize = 11.5.sp, color = HorusPalette.VerifiedGreen)
                }
            }

            HorizontalDivider(color = HorusPalette.BorderSubtle)
            Text("RFC 8785 JCS Bell Golden Vector Tamper Check", fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp)
            Text(
                "JCS: ${receiptCheck.canonicalJcsPayload}\nSHA-256: ${receiptCheck.computedSha256.take(28)}…",
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = if (receiptCheck.verified) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    onClick = { tamperedShotDelta = if (tamperedShotDelta == 0) 1 else 0 },
                    modifier = Modifier.testTag("ac001_toggle_tamper_btn"),
                ) {
                    Text(if (tamperedShotDelta == 0) "Simulate +1 Shot Tamper" else "Restore Golden Counts (494/530)", fontSize = 11.5.sp)
                }
            }
        }

        // Panel C: AC-002 Scientific Claim Verifier & SYS-024 Claims Firewall
        SectionCard(
            title = "AC-002 · Scientific Claim Verifier & SYS-024 Firewall",
            subtitle = "Enforces VERIFIED / REPORTED / INFERRED / HYPOTHETICAL / UNSUPPORTED & Science ⊬ Deployment",
            badge = claimVerdict.classification.label,
            badgeColor = if (claimVerdict.classification == ScientificClaimClassification.VERIFIED) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                FilterChip(
                    selected = false,
                    onClick = {
                        claimDraft = "Eight AIDEN_BELL_STATE_PROD V3 records exhibit 97.821% even parity (16,027 / 16,384 shots)."
                        requestedLabel = ScientificClaimClassification.VERIFIED
                        execClass = ExecutionEvidenceClass.ARCHIVED_HARDWARE
                        hasReceipt = true
                        hasControl = true
                        attemptsDeploy = false
                    },
                    label = { Text("Bell V3 Parity (Valid)", fontSize = 11.sp) },
                )
                FilterChip(
                    selected = false,
                    onClick = {
                        claimDraft = "ibm_fez hardware verified universal memory lock at theta=51.843° with 1.81× improvement."
                        requestedLabel = ScientificClaimClassification.VERIFIED
                        execClass = ExecutionEvidenceClass.IDEAL_SIM
                        hasReceipt = true
                        hasControl = false
                        attemptsDeploy = false
                    },
                    label = { Text("Quarantined τ-Phase Claim", fontSize = 11.sp) },
                )
                FilterChip(
                    selected = false,
                    onClick = {
                        claimDraft = "Simulator pass authorizes production deployment bypass."
                        requestedLabel = ScientificClaimClassification.VERIFIED
                        execClass = ExecutionEvidenceClass.IDEAL_SIM
                        hasReceipt = true
                        hasControl = true
                        attemptsDeploy = true
                    },
                    label = { Text("SYS-024 Cross-Plane Test", fontSize = 11.sp) },
                )
            }

            OutlinedTextField(
                value = claimDraft,
                onValueChange = { claimDraft = it },
                label = { Text("Scientific claim statement") },
                minLines = 2,
                modifier = Modifier.fillMaxWidth(),
            )

            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = hasReceipt, onCheckedChange = { hasReceipt = it })
                    Text("SHA-256 Receipt", fontSize = 11.5.sp)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = hasControl, onCheckedChange = { hasControl = it })
                    Text("Matched Control", fontSize = 11.5.sp)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(
                        checked = execClass.isPhysicalHardware,
                        onCheckedChange = { hw ->
                            execClass = if (hw) ExecutionEvidenceClass.ARCHIVED_HARDWARE else ExecutionEvidenceClass.IDEAL_SIM
                        },
                    )
                    Text("Hardware Provenance", fontSize = 11.5.sp)
                }
            }

            Text(
                text = claimVerdict.rationale,
                fontSize = 12.sp,
                color = if (claimVerdict.classification == ScientificClaimClassification.VERIFIED) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
            )
        }

        // Panel D: AC-004 Live Zenodo & arXiv Research Radar
        SectionCard(
            title = "AC-004 · Live Zenodo & arXiv Research Radar",
            subtitle = "Federated HTTPS literature scan with DOI/arXiv deduplication & retrieval timestamps",
            badge = "${radarResults.size} cards",
            badgeColor = HorusPalette.ResearchViolet,
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for (topic in listOf(
                    "heavy hex quantum error correction",
                    "toric code kicked ising",
                    "fault tolerant toffoli syndrome",
                )) {
                    FilterChip(
                        selected = radarQuery == topic,
                        onClick = { radarQuery = topic },
                        label = { Text(topic, fontSize = 11.sp) },
                    )
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = radarQuery,
                    onValueChange = { radarQuery = it },
                    label = { Text("Zenodo + arXiv query") },
                    singleLine = true,
                    modifier = Modifier.weight(1f).testTag("ac004_radar_query_input"),
                )
                Button(
                    enabled = !radarLoading && radarQuery.isNotBlank(),
                    onClick = {
                        radarLoading = true
                        radarError = null
                        scope.launch {
                            runCatching {
                                withContext(Dispatchers.IO) {
                                    HorusCopilotResearchEngine.queryLiveZenodoAndArxivRadar(radarQuery)
                                }
                            }.onSuccess { cards ->
                                radarResults = cards
                                if (cards.isEmpty()) radarError = "No matching public records returned."
                            }.onFailure { err ->
                                radarError = "Radar network error: ${err.message}"
                            }
                            radarLoading = false
                        }
                    },
                    modifier = Modifier.testTag("ac004_scan_radar_btn"),
                ) { Text(if (radarLoading) "Scanning…" else "Scan Live") }
            }
            if (radarLoading) LinearProgressIndicator(Modifier.fillMaxWidth())
            radarError?.let { Text(it, fontSize = 11.5.sp, color = HorusPalette.WarningAmber) }

            if (radarResults.isEmpty() && !radarLoading && radarError == null) {
                Text(
                    "Tap 'Scan Live' to query https://zenodo.org/api/records and https://export.arxiv.org/api/query with automatic DOI deduplication.",
                    fontSize = 12.sp,
                    color = HorusPalette.TextMuted,
                )
            }

            for (card in radarResults) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = HorusPalette.BgElevated,
                    border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            StatusBadge(card.source, if (card.source == "ZENODO") HorusPalette.AccentCyan else HorusPalette.ResearchViolet)
                            Text(
                                card.doiOrArxivId,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 11.sp,
                                color = HorusPalette.VerifiedGreen,
                                modifier = Modifier.weight(1f),
                            )
                            TextButton(onClick = {
                                copyToClipboard(context, "Citation", "${card.title} (${card.doiOrArxivId}) ${card.url}")
                            }) { Text("Copy", fontSize = 11.sp) }
                        }
                        Text(card.title, fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp)
                        Text("${card.authorsSummary} • Published ${card.publishedDate} • Retrieved ${card.retrievedAtIso.take(19)}Z", fontSize = 11.sp, color = HorusPalette.TextMuted)
                        Text(card.noveltyNote, fontSize = 11.sp, color = HorusPalette.WarningAmber)
                    }
                }
            }
        }
    }
}
