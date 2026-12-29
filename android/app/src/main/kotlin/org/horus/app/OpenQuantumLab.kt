// SPDX-License-Identifier: Apache-2.0
package org.horus.app

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.horus.dnalang.Compiled
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability

/** Scoped to the current compiled program. Only an explicit upload action may send it. */
@Composable
internal fun OpenQuantumButton(coordinator: HorusWorkstationCoordinator, compiled: Compiled?, initialShots: String) {
    var open by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    var client by remember { mutableStateOf<HorusRuntimeSdk?>(null) }
    var catalog by remember { mutableStateOf<List<OpenQuantumBackend>>(emptyList()) }
    var selected by remember { mutableStateOf<OpenQuantumBackend?>(null) }
    var shots by remember(initialShots) { mutableStateOf(initialShots) }
    var review by remember { mutableStateOf<OpenQuantumReview?>(null) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    fun request(failure: String, action: suspend () -> Unit) {
        if (busy) return
        busy = true
        error = null
        scope.launch {
            try {
                action()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                error = failure // Never display transport errors or credentials.
            } finally {
                busy = false
            }
        }
    }

    OutlinedButton(onClick = { open = true }, modifier = Modifier.testTag("ide_open_quantum")) {
        Text("Open Quantum")
    }
    if (!open) return
    AlertDialog(
        onDismissRequest = { open = false },
        confirmButton = { TextButton(onClick = { open = false }) { Text("Close") } },
        title = { Text("Open Quantum") },
        text = {
            Column(
                Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                if (compiled == null || compiled.qasm.toByteArray().size > 65536) {
                    Text("Compile a flat circuit of at most 64 KiB in the workbench to request a quote.")
                    return@Column
                }
                val sdk = client
                val quote = review
                if (catalog.isEmpty() || sdk == null) {
                    Text("Load available backends through the configured HORUS node. Your circuit stays here.")
                    Button(enabled = !busy, onClick = {
                        request("Catalog unavailable. Check pairing and Open Quantum configuration on the operator node.") {
                            val (node, rows) = withContext(Dispatchers.IO) {
                                val node = coordinator.requireSdk(WorkloadCapability.QUANTUM_SIMULATION)
                                node to OpenQuantumBackend.catalog(node.openQuantumCatalog())
                            }
                            client = node
                            catalog = rows
                            if (rows.isEmpty()) error = "No accepting OpenQASM backends found on the first catalog page."
                        }
                    }) { Text("Load backends") }
                } else if (quote == null) {
                    val target = selected
                    val count = shots.toIntOrNull()?.takeIf { it in 1..4096 }
                    Text("Via ${sdk.endpoint.nodeLabel}", color = HorusPalette.AccentCyan)
                    if (!busy) {
                        HorusPickerChip(
                            label = target?.label ?: "Choose backend",
                            options = catalog.map { it.label },
                            selectedIndex = catalog.indexOf(target),
                            onSelect = { selected = catalog[it]; error = null },
                            testTag = "open_quantum_backend",
                        )
                    }
                    target?.let { Text(it.id, style = MaterialTheme.typography.bodySmall) }
                    OutlinedTextField(
                        value = shots,
                        onValueChange = { shots = it; error = null },
                        singleLine = true, enabled = !busy, isError = count == null,
                        label = { Text("Shots (1–4096)") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    )
                    var expanded by remember { mutableStateOf(false) }
                    TextButton(onClick = { expanded = !expanded }) {
                        Text(if (expanded) "Hide compiled circuit" else "Inspect compiled circuit")
                    }
                    if (expanded) SelectionContainer {
                        Text(compiled.qasm, fontFamily = FontFamily.Monospace, modifier = Modifier.horizontalScroll(rememberScrollState()))
                    }
                    Text("Preview uploads the compiled OpenQASM to Open Quantum through this node. Only your terminal approval can submit a paid job.")
                    Button(enabled = target != null && count != null && !busy, onClick = {
                        if (target != null && count != null) {
                            request("Quote unavailable. The upload may have reached Open Quantum. No job was submitted.") {
                                review = withContext(Dispatchers.IO) {
                                    val data = sdk.openQuantumPreview(target.id, count, compiled.qasm, HorusQuantumEngine.sha256Hex(compiled.source))
                                    OpenQuantumReview.read(data, target, count, HorusQuantumEngine.sha256Hex(compiled.qasm))
                                }
                            }
                        }
                    }) { Text("Upload and preview cost") }
                } else {
                    OpenQuantumQuote(quote, sdk.endpoint.nodeLabel, busy, refresh = {
                        request("Status unavailable. Check the operator terminal before taking further action.") {
                            review = withContext(Dispatchers.IO) { quote.refresh(sdk.openQuantumStatus(quote.id)) }
                        }
                    }, reset = { review = null; client = null; selected = null; error = null })
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                error?.let { Text(it, color = HorusPalette.WarningAmber) }
            }
        },
    )
}

@Composable
private fun OpenQuantumQuote(
    quote: OpenQuantumReview,
    node: String,
    busy: Boolean,
    refresh: () -> Unit,
    reset: () -> Unit,
) {
    val context = LocalContext.current
    val now by produceState(System.currentTimeMillis() / 1000, quote) {
        while (quote.stage == OpenQuantumStage.PREVIEW && value < quote.expiresAt) {
            delay(1000)
            value = System.currentTimeMillis() / 1000
        }
    }
    Text("${quote.credits} Full credits", color = HorusPalette.AccentCyan, style = MaterialTheme.typography.titleLarge)
    Text("${quote.backend.label} · ${quote.shots} shots\nPrivate plan · Standard priority\nPaid with Full credits only.")
    Text("Billing organization\n${quote.organization}", style = MaterialTheme.typography.bodySmall)
    Text(quote.stage.name, color = HorusPalette.WarningAmber)
    Text(quote.stage.message)
    if (quote.stage == OpenQuantumStage.PREVIEW) {
        val seconds = quote.expiresAt - now
        if (seconds > 0) {
            Text("On $node · ${seconds}s left")
            SelectionContainer { Text(quote.command(now).orEmpty(), fontFamily = FontFamily.Monospace) }
            Button(enabled = !busy, onClick = {
                quote.command(System.currentTimeMillis() / 1000)?.let { copyToClipboard(context, "Operator review", it) }
            }) { Text("Copy review command") }
        } else Text("Quote time elapsed. Refresh to check the operator decision.")
    }
    SelectionContainer {
        Column {
            Text("Request\n${quote.id}", style = MaterialTheme.typography.bodySmall)
            Text("Quote SHA-256\n${quote.quoteSha256}", style = MaterialTheme.typography.bodySmall)
            quote.job?.let { Text("Job\n$it") }
            quote.receipt?.let { Text("Neon receipt SHA-256\n$it", style = MaterialTheme.typography.bodySmall) }
        }
    }
    if (quote.pendingSync) Text("Neon outcome sync pending. Check the operator terminal.", color = HorusPalette.WarningAmber)
    OutlinedButton(enabled = !busy, onClick = refresh) { Text("Refresh status") }
    if (quote.stage in setOf(OpenQuantumStage.DECLINED, OpenQuantumStage.EXPIRED, OpenQuantumStage.BLOCKED,
            OpenQuantumStage.CHANGED, OpenQuantumStage.SUBMITTED)) {
        TextButton(onClick = reset, enabled = !busy && !quote.pendingSync) { Text("New quote") }
    }
}
