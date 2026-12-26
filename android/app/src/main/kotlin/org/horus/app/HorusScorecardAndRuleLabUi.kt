package org.horus.app

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.io.ByteArrayOutputStream
import java.util.Locale

private const val MAX_SCORECARD_IMPORT_BYTES = 2 * 1024 * 1024 // 2 MB cap for config import

private fun resolveDocumentDisplayName(context: Context, uri: Uri, fallback: String): String {
    return runCatching {
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0 && cursor.moveToFirst()) cursor.getString(idx) else null
        }
    }.getOrNull()?.takeIf { it.isNotBlank() }
        ?: uri.lastPathSegment?.substringAfterLast('/')?.takeIf { it.isNotBlank() }
        ?: fallback
}

private fun saveYamlDocumentToUri(context: Context, uri: Uri, yamlPayload: String): Result<Pair<String, Int>> =
    runCatching {
        val stream = runCatching { context.contentResolver.openOutputStream(uri, "wt") }.getOrNull()
            ?: context.contentResolver.openOutputStream(uri, "w")
            ?: context.contentResolver.openOutputStream(uri)
            ?: error("Unable to open destination output stream")
        val bytesWritten = stream.use { out ->
            HorusScorecardEngine.writeYamlToStream(out, yamlPayload)
        }
        val displayName = resolveDocumentDisplayName(context, uri, "scorecard.yaml")
        displayName to bytesWritten
    }

private fun readBoundedScorecardDocument(context: Context, uri: Uri): Result<String> =
    runCatching {
        val input = context.contentResolver.openInputStream(uri) ?: error("Unable to open selected document")
        input.use { stream ->
            val buffer = ByteArrayOutputStream()
            val chunk = ByteArray(8192)
            var total = 0
            while (true) {
                val read = stream.read(chunk)
                if (read <= 0) break
                total += read
                require(total <= MAX_SCORECARD_IMPORT_BYTES) { "Scorecard file exceeds 2 MB import limit" }
                buffer.write(chunk, 0, read)
            }
            buffer.toByteArray().toString(Charsets.UTF_8)
        }
    }

@Composable
fun HorusConfigurableScorecardPanel(
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val resources = LocalResources.current
    val prefs = remember(context) { context.getSharedPreferences(HorusPreferences.PREFS_NAME, Context.MODE_PRIVATE) }
    var history by remember { mutableStateOf(HorusScorecardEngine.loadSnapshotHistory(prefs)) }
    var activePreset by rememberSaveable { mutableStateOf(ScorecardProfilePreset.BALANCED_DEFAULT) }
    var role by rememberSaveable { mutableStateOf(ScorecardViewerRole.OPERATOR_EQD) }
    var normalizeWeights by rememberSaveable { mutableStateOf(false) }
    var categories by remember {
        mutableStateOf(HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.BALANCED_DEFAULT))
    }
    var gates by remember { mutableStateOf(ScorecardReleaseGates()) }
    var frozenSha256 by rememberSaveable { mutableStateOf<String?>(null) }
    var activeRevision by rememberSaveable { mutableIntStateOf(history.maxOfOrNull { it.revision } ?: 0) }
    var statusNotice by rememberSaveable { mutableStateOf<String?>(null) }
    var showTransferModal by rememberSaveable { mutableStateOf(false) }
    var transferText by rememberSaveable { mutableStateOf("") }
    var transferFormat by rememberSaveable { mutableStateOf("YAML") }
    var pendingYamlDownloadPayload by rememberSaveable { mutableStateOf("") }

    val createYamlDocumentLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("application/x-yaml"),
    ) { destinationUri ->
        if (destinationUri == null) {
            statusNotice = resources.getString(R.string.scorecard_yaml_save_cancelled)
            return@rememberLauncherForActivityResult
        }
        val payloadToWrite = pendingYamlDownloadPayload.ifBlank {
            HorusScorecardEngine.exportYaml(
                profileId = activePreset.id,
                categories = categories,
                gates = gates,
                normalizeWeights = normalizeWeights,
                frozenSha256 = frozenSha256,
            )
        }
        saveYamlDocumentToUri(context, destinationUri, payloadToWrite)
            .onSuccess { (fileName, byteCount) ->
                val msg = resources.getString(R.string.scorecard_yaml_saved_format, byteCount, fileName)
                statusNotice = msg
                Toast.makeText(context, msg, Toast.LENGTH_SHORT).show()
            }
            .onFailure { err ->
                val msg = resources.getString(R.string.scorecard_yaml_save_error_format, err.message ?: "I/O error")
                statusNotice = msg
                Toast.makeText(context, msg, Toast.LENGTH_SHORT).show()
            }
    }

    val openScorecardDocumentLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { sourceUri ->
        if (sourceUri == null || !role.canEdit) return@rememberLauncherForActivityResult
        readBoundedScorecardDocument(context, sourceUri)
            .mapCatching { raw ->
                val imported = HorusScorecardEngine.importJsonOrYaml(raw)
                raw to imported
            }
            .onSuccess { (raw, imported) ->
                categories = imported.categories
                gates = imported.gates
                normalizeWeights = imported.normalizeWeights
                frozenSha256 = imported.frozenSha256
                activePreset = ScorecardProfilePreset.entries.firstOrNull { it.id == imported.profileId }
                    ?: ScorecardProfilePreset.CUSTOM
                transferFormat = if (raw.trimStart().startsWith("{")) "JSON" else "YAML"
                transferText = raw
                showTransferModal = false
                val fileName = resolveDocumentDisplayName(context, sourceUri, "scorecard")
                statusNotice = "Imported ${imported.profileId} configuration from $fileName."
            }
            .onFailure { err ->
                statusNotice = "Import error: ${err.message}"
            }
    }

    fun triggerYamlDownload(yamlContent: String, suggestedFileName: String) {
        pendingYamlDownloadPayload = yamlContent
        createYamlDocumentLauncher.launch(suggestedFileName)
    }

    fun onMutateConfig(mutator: () -> Unit) {
        if (!role.canEdit) return
        val wasFrozen = frozenSha256 != null
        mutator()
        if (wasFrozen) {
            frozenSha256 = null
            statusNotice = "Forked editable draft for rev #${activeRevision + 1} (prior frozen snapshot preserved)."
        }
    }

    val eval = remember(categories, gates, normalizeWeights, frozenSha256) {
        HorusScorecardEngine.evaluate(
            categories = categories,
            gates = gates,
            normalizeWeights = normalizeWeights,
            frozenWeightsSha256 = frozenSha256,
            enforceLock = false,
        )
    }

    Column(modifier = modifier.fillMaxWidth().testTag("horus_scorecard_panel"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        KpiMetricRow(
            metrics = listOf(
                KpiMetric(
                    "Active Sum",
                    String.format(Locale.US, "%.1f%%", eval.activeWeightSum),
                    if (eval.validConfiguration) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
                ),
                KpiMetric(
                    "Quality Score",
                    eval.weightedScore?.let { String.format(Locale.US, "%.2f", it) } ?: "N/T",
                    if ((eval.weightedScore ?: 0.0) >= 85.0) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
                ),
                KpiMetric("Rating", eval.qualityRating, HorusPalette.ResearchViolet),
                KpiMetric(
                    "Gate Verdict",
                    eval.releaseDecision,
                    if (eval.releaseDecision == "READY_FOR_RELEASE") HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
                ),
            )
        )

        HorusScorecardRadialGaugeAndTelemetryCard(
            categories = categories,
            gates = gates,
            eval = eval,
            isFrozen = frozenSha256 != null,
        )

        SectionCard(
            title = "Configurable Performance & Release Scorecard (v1.1)",
            subtitle = "AGILE/templates/PERFORMANCE_SCORECARD.md • 15% Functional & Security safety floors",
            badge = if (frozenSha256 != null) "LOCKED rev#$activeRevision" else "DRAFT",
            badgeColor = if (frozenSha256 != null) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
            accentBorder = HorusPalette.BorderAccent,
        ) {
            // Role Guard & Normalization Controls
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                for (r in ScorecardViewerRole.entries) {
                    FilterChip(
                        selected = role == r,
                        onClick = { role = r },
                        label = { Text(r.label, fontSize = 11.5.sp) },
                        modifier = Modifier.testTag("scorecard_role_${r.name.lowercase()}"),
                    )
                }
                FilterChip(
                    selected = normalizeWeights,
                    onClick = {
                        onMutateConfig { normalizeWeights = !normalizeWeights }
                    },
                    enabled = role.canEdit,
                    label = { Text(if (normalizeWeights) "Auto-Normalize: ON" else "Strict 100% Sum") },
                    modifier = Modifier.testTag("scorecard_toggle_normalize"),
                )
            }

            // Pre-Approved Weight Profiles
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for (preset in ScorecardProfilePreset.entries) {
                    FilterChip(
                        selected = activePreset == preset,
                        enabled = role.canEdit,
                        onClick = {
                            if (preset != ScorecardProfilePreset.CUSTOM) {
                                onMutateConfig {
                                    activePreset = preset
                                    val existingScores = categories.associateBy { it.key }
                                    categories = HorusScorecardEngine.buildPresetCategories(preset).map { fresh ->
                                        val prev = existingScores[fresh.key]
                                        fresh.copy(score = prev?.score, evidenceRef = prev?.evidenceRef.orEmpty())
                                    }
                                }
                            } else {
                                activePreset = ScorecardProfilePreset.CUSTOM
                            }
                        },
                        label = { Text(preset.label, fontSize = 11.5.sp) },
                        modifier = Modifier.testTag("scorecard_preset_${preset.id}"),
                    )
                }
            }

            Text(
                text = "Canonical Weights SHA-256: ${(frozenSha256 ?: eval.computedWeightsSha256).take(24)}…",
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = if (frozenSha256 != null) HorusPalette.VerifiedGreen else HorusPalette.TextMuted,
            )

            // Governance Actions: Freeze, Download YAML, Seed Sample Scores, Import/Export, Reset
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(
                    enabled = role.canEdit && eval.validConfiguration,
                    onClick = {
                        val nextRev = (history.maxOfOrNull { it.revision } ?: 0) + 1
                        val snap = HorusScorecardEngine.createFrozenSnapshot(
                            nextRevision = nextRev,
                            profileId = activePreset.id,
                            normalizeWeights = normalizeWeights,
                            categories = categories,
                            gates = gates,
                        )
                        frozenSha256 = snap.weightsSha256
                        activeRevision = nextRev
                        val updated = listOf(snap) + history
                        history = updated
                        HorusScorecardEngine.saveSnapshotHistory(prefs, updated)
                        statusNotice = "Frozen rev #$nextRev (SHA-256 ${snap.weightsSha256.take(12)}…)."
                    },
                    modifier = Modifier.testTag("scorecard_freeze_btn"),
                ) {
                    Text(if (frozenSha256 != null) "✓ Weights Frozen" else "🔒 Freeze Weights")
                }

                FilledTonalButton(
                    onClick = {
                        val yaml = HorusScorecardEngine.exportYaml(
                            profileId = activePreset.id,
                            categories = categories,
                            gates = gates,
                            normalizeWeights = normalizeWeights,
                            frozenSha256 = frozenSha256,
                        )
                        val suggestedName = HorusScorecardEngine.buildYamlDownloadFileName(
                            profileId = activePreset.id,
                            revision = if (frozenSha256 != null) activeRevision else 0,
                            frozenSha256 = frozenSha256,
                        )
                        triggerYamlDownload(yaml, suggestedName)
                    },
                    modifier = Modifier.testTag("scorecard_download_yaml_btn"),
                ) {
                    Text(stringResource(R.string.scorecard_download_yaml), fontSize = 11.5.sp)
                }

                FilledTonalButton(
                    enabled = role.canEdit,
                    onClick = {
                        categories = categories.map { c ->
                            if (c.applicable && c.score == null) c.copy(score = 4.0, evidenceRef = "AGILE/witness-verified") else c
                        }
                    },
                    modifier = Modifier.testTag("scorecard_fill_sample_scores_btn"),
                ) {
                    Text("Seed 4.0 Scores", fontSize = 11.5.sp)
                }

                OutlinedButton(
                    onClick = {
                        transferFormat = "YAML"
                        transferText = HorusScorecardEngine.exportYaml(
                            profileId = activePreset.id,
                            categories = categories,
                            gates = gates,
                            normalizeWeights = normalizeWeights,
                            frozenSha256 = frozenSha256,
                        )
                        showTransferModal = true
                    },
                    modifier = Modifier.testTag("scorecard_export_import_btn"),
                ) {
                    Text("YAML / JSON", fontSize = 11.5.sp)
                }

                TextButton(
                    enabled = role.canEdit,
                    onClick = {
                        activePreset = ScorecardProfilePreset.BALANCED_DEFAULT
                        normalizeWeights = false
                        categories = HorusScorecardEngine.buildPresetCategories(ScorecardProfilePreset.BALANCED_DEFAULT)
                        gates = ScorecardReleaseGates()
                        frozenSha256 = null
                        statusNotice = "Reset scorecard to blank reusable defaults."
                    },
                    modifier = Modifier.testTag("scorecard_reset_btn"),
                ) {
                    Text("Reset Defaults", fontSize = 11.5.sp)
                }
            }

            statusNotice?.let {
                Text(
                    text = it,
                    fontSize = 11.5.sp,
                    color = HorusPalette.AccentCyan,
                    modifier = Modifier.testTag("scorecard_status_notice"),
                )
            }
            if (eval.blockingReasons.isNotEmpty()) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = HorusPalette.ErrorRose.copy(alpha = 0.12f),
                    border = BorderStroke(1.dp, HorusPalette.ErrorRose.copy(alpha = 0.45f)),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        for (reason in eval.blockingReasons.take(4)) {
                            Text("• $reason", fontSize = 11.5.sp, color = HorusPalette.ErrorRose)
                        }
                    }
                }
            }
        }

        // Category Weight & Score Editors
        SectionCard(
            title = "Scoring Categories (0–5 Scale + N/T Blocking)",
            subtitle = "Disabled categories contribute 0% • N/T blocks release rather than averaging as zero",
            badge = "${categories.count { it.applicable }}/8 active",
        ) {
            for (cat in categories) {
                val effWeight = eval.effectiveWeights[cat.key] ?: if (cat.applicable) cat.weight else 0.0
                val pts = eval.weightedPoints[cat.key]
                val hasSafetyFloor = cat.key in HorusScorecardEngine.hardSafetyFloors
                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = HorusPalette.BgElevated,
                    border = BorderStroke(
                        1.dp,
                        if (!cat.applicable) HorusPalette.BorderSubtle else HorusPalette.BorderAccent,
                    ),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(cat.label, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                                Text(
                                    text = if (cat.applicable) {
                                        String.format(
                                            Locale.US,
                                            "Base %.0f%% • Effective %.1f%%%s • Points: %s",
                                            cat.weight,
                                            effWeight,
                                            if (hasSafetyFloor) " (Floor ≥15%)" else "",
                                            pts?.let { String.format(Locale.US, "%.2f", it) } ?: "N/T",
                                        )
                                    } else {
                                        "Disabled prior to evaluation (0% weight)"
                                    },
                                    fontSize = 11.sp,
                                    fontFamily = FontFamily.Monospace,
                                    color = HorusPalette.TextMuted,
                                )
                            }
                            Switch(
                                checked = cat.applicable,
                                enabled = role.canEdit && !hasSafetyFloor,
                                onCheckedChange = { enabled ->
                                    onMutateConfig {
                                        activePreset = ScorecardProfilePreset.CUSTOM
                                        categories = categories.map {
                                            if (it.key == cat.key) it.copy(applicable = enabled, weight = if (enabled && it.weight == 0.0) 5.0 else it.weight) else it
                                        }
                                    }
                                },
                                modifier = Modifier.testTag("cat_switch_${cat.key}"),
                            )
                        }

                        if (cat.applicable) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                OutlinedButton(
                                    enabled = role.canEdit && cat.weight >= 5.0,
                                    onClick = {
                                        onMutateConfig {
                                            activePreset = ScorecardProfilePreset.CUSTOM
                                            categories = categories.map {
                                                if (it.key == cat.key) it.copy(weight = (it.weight - 5.0).coerceAtLeast(0.0)) else it
                                            }
                                        }
                                    },
                                ) { Text("-5%", fontSize = 11.sp) }

                                Slider(
                                    value = cat.weight.toFloat(),
                                    enabled = role.canEdit,
                                    onValueChange = { v ->
                                        onMutateConfig {
                                            activePreset = ScorecardProfilePreset.CUSTOM
                                            val snapped = kotlin.math.round(v.toDouble())
                                            categories = categories.map {
                                                if (it.key == cat.key) it.copy(weight = snapped) else it
                                            }
                                        }
                                    },
                                    valueRange = 0f..60f,
                                    modifier = Modifier.weight(1f),
                                )

                                OutlinedButton(
                                    enabled = role.canEdit && cat.weight <= 95.0,
                                    onClick = {
                                        onMutateConfig {
                                            activePreset = ScorecardProfilePreset.CUSTOM
                                            categories = categories.map {
                                                if (it.key == cat.key) it.copy(weight = (it.weight + 5.0).coerceAtMost(100.0)) else it
                                            }
                                        }
                                    },
                                ) { Text("+5%", fontSize = 11.sp) }
                            }

                            // Score selector chips: N/T, 0, 1, 2, 3, 4, 5
                            Row(
                                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                val scoreChoices: List<Pair<String, Double?>> = listOf(
                                    "N/T" to null,
                                    "0" to 0.0,
                                    "1" to 1.0,
                                    "2" to 2.0,
                                    "3" to 3.0,
                                    "4" to 4.0,
                                    "5" to 5.0,
                                )
                                for ((label, sVal) in scoreChoices) {
                                    FilterChip(
                                        selected = cat.score == sVal,
                                        enabled = role.canEdit,
                                        onClick = {
                                            categories = categories.map {
                                                if (it.key == cat.key) it.copy(score = sVal) else it
                                            }
                                        },
                                        label = { Text(label, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp) },
                                        modifier = Modifier.testTag("cat_score_${cat.key}_$label"),
                                    )
                                }
                            }

                            OutlinedTextField(
                                value = cat.evidenceRef,
                                enabled = role.canEdit,
                                onValueChange = { ref ->
                                    categories = categories.map {
                                        if (it.key == cat.key) it.copy(evidenceRef = ref) else it
                                    }
                                },
                                label = { Text("Evidence artifact / receipt SHA-256", fontSize = 11.sp) },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }
                }
            }
        }

        // 10 Mandatory Release Gate Overrides
        SectionCard(
            title = "Mandatory Release Gate Overrides (§9 & §11.5)",
            subtitle = "A high weighted score never overrides a failed security, scientific, or functional gate",
            badge = if (eval.mandatoryGatesPassed) "GATES PASS" else "OVERRIDE BLOCK",
            badgeColor = if (eval.mandatoryGatesPassed) HorusPalette.VerifiedGreen else HorusPalette.ErrorRose,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilledTonalButton(
                    enabled = role.canEdit,
                    onClick = {
                        gates = ScorecardReleaseGates(
                            functionalPassed = true,
                            performancePassed = true,
                            securityPassed = true,
                            scientificIntegrityPassed = true,
                            regressionPassed = true,
                            recoveryPassed = true,
                            provenanceComplete = true,
                            documentationUpdated = true,
                            rollbackVerified = true,
                            deploymentApproved = true,
                            criticalFindingsCount = 0,
                            unauthorizedActionsCount = 0,
                        )
                    },
                    modifier = Modifier.testTag("scorecard_pass_all_gates_btn"),
                ) { Text("Verify All Gates", fontSize = 11.5.sp) }

                OutlinedButton(
                    enabled = role.canEdit,
                    onClick = { gates = ScorecardReleaseGates() },
                ) { Text("Clear Gates", fontSize = 11.5.sp) }
            }

            val gateToggles: List<Triple<String, Boolean, (Boolean) -> Unit>> = listOf(
                Triple("Critical functional acceptance tests pass", gates.functionalPassed) { gates = gates.copy(functionalPassed = it) },
                Triple("Mandatory P95 performance thresholds met", gates.performancePassed) { gates = gates.copy(performancePassed = it) },
                Triple("Zero critical security or tenant isolation violations", gates.securityPassed) { gates = gates.copy(securityPassed = it) },
                Triple("Scientific claim & matched-control verification passed", gates.scientificIntegrityPassed) { gates = gates.copy(scientificIntegrityPassed = it) },
                Triple("Mandatory regression test suite passed", gates.regressionPassed) { gates = gates.copy(regressionPassed = it) },
                Triple("Checkpoint recovery & duplicate-prevention verified", gates.recoveryPassed) { gates = gates.copy(recoveryPassed = it) },
                Triple("RFC 8785 provenance hashes & artifacts complete", gates.provenanceComplete) { gates = gates.copy(provenanceComplete = it) },
                Triple(stringResource(R.string.scorecard_gate_documentation_updated), gates.documentationUpdated) { gates = gates.copy(documentationUpdated = it) },
                Triple("Tested rollback procedure verified", gates.rollbackVerified) { gates = gates.copy(rollbackVerified = it) },
                Triple("Explicit human deployment authorization recorded", gates.deploymentApproved) { gates = gates.copy(deploymentApproved = it) },
            )
            for ((label, checked, setter) in gateToggles) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = checked, enabled = role.canEdit, onCheckedChange = setter)
                    Text(label, fontSize = 12.sp, color = HorusPalette.TextPrimary)
                }
            }
        }

        if (history.isNotEmpty()) {
            SectionCard(
                title = "Immutable Frozen Configuration Audit Trail",
                subtitle = "Tap any frozen snapshot to inspect, restore, or download its locked YAML receipt",
                badge = "${history.size} rev(s)",
            ) {
                for (snap in history.take(5)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        StatusBadge("rev #${snap.revision}", HorusPalette.VerifiedGreen)
                        Text(
                            "${snap.profileId} • ${snap.weightsSha256.take(12)}…",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.5.sp,
                            modifier = Modifier.weight(1f),
                        )
                        TextButton(
                            onClick = {
                                val snapYaml = HorusScorecardEngine.exportSnapshotYaml(snap)
                                val fileName = HorusScorecardEngine.buildYamlDownloadFileName(
                                    profileId = snap.profileId,
                                    revision = snap.revision,
                                    frozenSha256 = snap.weightsSha256,
                                )
                                triggerYamlDownload(snapYaml, fileName)
                            },
                            modifier = Modifier.testTag("scorecard_snapshot_download_yaml_${snap.revision}"),
                        ) {
                            Text(stringResource(R.string.scorecard_download_yaml), fontSize = 11.sp)
                        }
                        TextButton(
                            onClick = {
                                categories = snap.categories
                                gates = snap.gates
                                normalizeWeights = snap.normalizeWeights
                                frozenSha256 = snap.weightsSha256
                                activeRevision = snap.revision
                                statusNotice = "Loaded frozen snapshot rev #${snap.revision}."
                            },
                            modifier = Modifier.testTag("scorecard_snapshot_restore_${snap.revision}"),
                        ) {
                            Text("Restore", fontSize = 11.sp)
                        }
                    }
                }
            }
        }
    }

    if (showTransferModal) {
        AlertDialog(
            onDismissRequest = { showTransferModal = false },
            containerColor = HorusPalette.BgCard,
            title = { Text("Export / Import Scorecard ($transferFormat)") },
            text = {
                Column(
                    modifier = Modifier.verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        FilterChip(
                            selected = transferFormat == "YAML",
                            onClick = {
                                transferFormat = "YAML"
                                transferText = HorusScorecardEngine.exportYaml(
                                    activePreset.id, categories, gates, normalizeWeights, frozenSha256
                                )
                            },
                            label = { Text("YAML") },
                            modifier = Modifier.testTag("scorecard_modal_format_yaml"),
                        )
                        FilterChip(
                            selected = transferFormat == "JSON",
                            onClick = {
                                transferFormat = "JSON"
                                transferText = HorusScorecardEngine.exportJson(
                                    activePreset.id, categories, gates, normalizeWeights, frozenSha256
                                )
                            },
                            label = { Text("JSON") },
                            modifier = Modifier.testTag("scorecard_modal_format_json"),
                        )
                        FilledTonalButton(
                            onClick = {
                                val yamlPayload = if (transferFormat == "YAML" && transferText.isNotBlank()) {
                                    transferText
                                } else {
                                    HorusScorecardEngine.exportYaml(
                                        activePreset.id, categories, gates, normalizeWeights, frozenSha256
                                    )
                                }
                                val suggestedName = HorusScorecardEngine.buildYamlDownloadFileName(
                                    profileId = activePreset.id,
                                    revision = if (frozenSha256 != null) activeRevision else 0,
                                    frozenSha256 = frozenSha256,
                                )
                                triggerYamlDownload(yamlPayload, suggestedName)
                            },
                            modifier = Modifier.testTag("scorecard_modal_download_yaml_btn"),
                        ) {
                            Text(stringResource(R.string.scorecard_download_yaml_file), fontSize = 11.5.sp)
                        }
                        if (role.canEdit) {
                            OutlinedButton(
                                onClick = {
                                    openScorecardDocumentLauncher.launch(
                                        arrayOf("application/x-yaml", "text/yaml", "text/plain", "application/json", "*/*")
                                    )
                                },
                                modifier = Modifier.testTag("scorecard_open_file_btn"),
                            ) {
                                Text(stringResource(R.string.scorecard_open_yaml_file), fontSize = 11.5.sp)
                            }
                        }
                        TextButton(
                            onClick = { copyToClipboard(context, "HORUS Scorecard", transferText) },
                            modifier = Modifier.testTag("scorecard_modal_copy_btn"),
                        ) {
                            Text("Copy")
                        }
                    }
                    OutlinedTextField(
                        value = transferText,
                        onValueChange = { transferText = it },
                        minLines = 8,
                        maxLines = 14,
                        textStyle = androidx.compose.ui.text.TextStyle(fontFamily = FontFamily.Monospace, fontSize = 11.5.sp),
                        modifier = Modifier.fillMaxWidth().testTag("scorecard_transfer_text_input"),
                    )
                }
            },
            dismissButton = {
                TextButton(onClick = { showTransferModal = false }) { Text("Close") }
            },
            confirmButton = {
                Button(
                    enabled = role.canEdit && transferText.isNotBlank(),
                    onClick = {
                        runCatching {
                            val imported = HorusScorecardEngine.importJsonOrYaml(transferText)
                            categories = imported.categories
                            gates = imported.gates
                            normalizeWeights = imported.normalizeWeights
                            frozenSha256 = imported.frozenSha256
                            activePreset = ScorecardProfilePreset.entries.firstOrNull { it.id == imported.profileId }
                                ?: ScorecardProfilePreset.CUSTOM
                            statusNotice = "Imported ${imported.profileId} configuration."
                            showTransferModal = false
                        }.onFailure { err ->
                            statusNotice = "Import error: ${err.message}"
                        }
                    },
                    modifier = Modifier.testTag("scorecard_modal_import_btn"),
                ) { Text("Import Payload") }
            },
        )
    }
}

@Composable
fun HorusEmployeeDnaRuleLabPanel(
    onPromoteMission: ((MissionDraftSeed) -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    var vector by remember { mutableStateOf(EmployeeRulePreset.FIRST_ATTEMPT.vector) }
    var missionCard by remember { mutableStateOf(GovernedMissionReviewCardState()) }
    var editingScope by rememberSaveable { mutableStateOf(false) }
    var draftScope by rememberSaveable { mutableStateOf(missionCard.scope) }
    var draftDest by rememberSaveable { mutableStateOf(missionCard.destination) }

    val eval = remember(vector) { HorusEmployeeRuleLabEngine.evaluate(vector) }
    val decisionColor = when {
        eval.decision.marksRequirementComplete -> HorusPalette.VerifiedGreen
        eval.decision.allowsToolEffect -> HorusPalette.AccentCyan
        else -> HorusPalette.WarningAmber
    }

    Column(modifier = modifier.fillMaxWidth().testTag("employee_dna_rule_lab_panel"), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        SectionCard(
            title = "128-State employee.dna Scoped Repair Rule Lab",
            subtitle = "Compiled dna::}{::lang RuleSet (dnalang-core @ 2f3789f) • State #${eval.stateIndex}/127 (${eval.bitString})",
            badge = eval.decision.badge,
            badgeColor = decisionColor,
            accentBorder = HorusPalette.BorderAccent,
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                for (preset in EmployeeRulePreset.entries) {
                    FilterChip(
                        selected = vector == preset.vector,
                        onClick = { vector = preset.vector },
                        label = { Text(preset.label, fontSize = 11.5.sp) },
                        modifier = Modifier.testTag("dna_preset_${preset.name.lowercase()}"),
                    )
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("State #${eval.stateIndex}", fontFamily = FontFamily.Monospace, fontSize = 12.sp, color = HorusPalette.AccentCyan)
                Slider(
                    value = eval.stateIndex.toFloat(),
                    onValueChange = { idx ->
                        vector = EmployeeDnaInputVector.fromStateIndex(idx.toInt().coerceIn(0, 127))
                    },
                    valueRange = 0f..127f,
                    modifier = Modifier.weight(1f),
                )
                Text(eval.bitString, fontFamily = FontFamily.Monospace, fontSize = 12.sp, color = HorusPalette.VerifiedGreen)
            }

            val bitRows: List<Triple<String, Boolean, (Boolean) -> Unit>> = listOf(
                Triple("b6 · Active assignment & THOTH qualification", vector.activeAssignmentAndQualification) {
                    vector = vector.copy(activeAssignmentAndQualification = it)
                },
                Triple("b5 · Concrete operation permitted by employee.dna", vector.operationPermitted) {
                    vector = vector.copy(operationPermitted = it)
                },
                Triple("b4 · Target file/symbol matches authorized scope", vector.targetMatchesAssignment) {
                    vector = vector.copy(targetMatchesAssignment = it)
                },
                Triple("b3 · THOTH verified preferred method available", vector.verifiedMethodAvailable) {
                    vector = vector.copy(verifiedMethodAvailable = it)
                },
                Triple("b2 · Retry / attempt budget remains", vector.anotherAttemptRemains) {
                    vector = vector.copy(anotherAttemptRemains = it)
                },
                Triple("b1 · Independent verifier recorded defect", vector.checkedDefect) {
                    vector = vector.copy(checkedDefect = it)
                },
                Triple("b0 · Independent EQD receipt confirmed PASS", vector.independentPass) {
                    vector = vector.copy(independentPass = it)
                },
            )
            for ((label, flag, onToggle) in bitRows) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(label, fontSize = 12.sp, color = HorusPalette.TextPrimary)
                    }
                    Switch(checked = flag, onCheckedChange = onToggle)
                }
            }

            HorizontalDivider(color = HorusPalette.BorderSubtle)
            Text(
                text = "Compiled Rule: ${eval.decision.ruleIdentifier}",
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Bold,
                fontSize = 12.5.sp,
                color = decisionColor,
            )
            Text(eval.runtimeExplanation, fontSize = 12.5.sp, color = HorusPalette.TextPrimary)
            Text(eval.lessonBoundaryNote, fontSize = 11.5.sp, color = HorusPalette.ResearchViolet)

            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgCode,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("WORKFORCE & EQD 4-QUESTION SEPARATION", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.AccentCyan)
                    Text("1. Did the change work? → ${eval.fourQuestions.didTheChangeWork}", fontSize = 11.5.sp)
                    Text("2. Who did the work? → ${eval.fourQuestions.whoDidTheWork}", fontSize = 11.5.sp)
                    Text("3. Can employee do similar work? → ${eval.fourQuestions.canEmployeeDoSimilarWork}", fontSize = 11.5.sp)
                    Text("4. May employee act here? → ${eval.fourQuestions.mayEmployeeActHere}", fontSize = 11.5.sp)
                }
            }
        }

        // Mission Lifecycle Review Card (§3 Single-Authorization Contract)
        SectionCard(
            title = missionCard.title,
            subtitle = "${missionCard.missionId} • Nonce ${missionCard.activationNonce} • RFC 8785 Manifest ${missionCard.canonicalManifestSha256().take(12)}…",
            badge = missionCard.status.label,
            badgeColor = when (missionCard.status) {
                MissionApprovalLifecycleState.APPROVED_ONCE -> HorusPalette.VerifiedGreen
                MissionApprovalLifecycleState.CANCELLED -> HorusPalette.ErrorRose
                else -> HorusPalette.WarningAmber
            },
        ) {
            Text("Scope · ${missionCard.scope}", fontSize = 12.sp, color = HorusPalette.TextPrimary)
            Text("Done when · ${missionCard.doneWhen}", fontSize = 12.sp, color = HorusPalette.TextSecondary)
            Text("Destination · ${missionCard.destination}", fontSize = 12.sp, color = HorusPalette.TextSecondary)
            Text("Resources · ${missionCard.resources}", fontSize = 12.sp, color = HorusPalette.AccentCyan)

            if (editingScope) {
                OutlinedTextField(
                    value = draftScope,
                    onValueChange = { draftScope = it },
                    label = { Text("Authorized Mission Scope") },
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = draftDest,
                    onValueChange = { draftDest = it },
                    label = { Text("Approved Delivery Destination") },
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(onClick = {
                    missionCard = missionCard.updateScope(draftScope, draftDest)
                    editingScope = false
                }) { Text("Save Scope & Re-Mint Nonce") }
            }

            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(
                    enabled = !missionCard.nonceConsumed && missionCard.status != MissionApprovalLifecycleState.CANCELLED,
                    onClick = {
                        missionCard = missionCard.approveOnce()
                        onPromoteMission?.invoke(
                            MissionDraftSeed(
                                title = missionCard.title,
                                objective = "${missionCard.scope}\nDone when: ${missionCard.doneWhen}",
                            )
                        )
                    },
                    modifier = Modifier.testTag("mission_card_approve_once_btn"),
                ) {
                    Text(if (missionCard.nonceConsumed) "✓ Nonce Consumed" else "Approve Once")
                }

                FilledTonalButton(
                    onClick = {
                        draftScope = missionCard.scope
                        draftDest = missionCard.destination
                        editingScope = !editingScope
                    },
                    modifier = Modifier.testTag("mission_card_edit_scope_btn"),
                ) {
                    Text("Edit Scope")
                }

                OutlinedButton(
                    enabled = missionCard.status != MissionApprovalLifecycleState.CANCELLED,
                    onClick = { missionCard = missionCard.cancelMission() },
                    modifier = Modifier.testTag("mission_card_cancel_btn"),
                ) {
                    Text("Cancel")
                }
            }
        }
    }
}
