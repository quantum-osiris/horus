package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.sizeIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.util.Locale
import org.horus.dnalang.Circuit
import org.horus.dnalang.Engine
import org.horus.dnalang.RecordSummary
import org.horus.dnalang.SimulationResult
import org.horus.dnalang.ZzKernel

@Composable
private fun Mono(text: String, modifier: Modifier = Modifier, muted: Boolean = false) = Text(
    text, modifier, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp,
    color = if (muted) HorusPalette.TextMuted else HorusPalette.TextSecondary,
)

/** The program, what the compiler says about it, and the run controls. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun WorkbenchEditorCard(
    state: WorkbenchState,
    editor: TextFieldValue,
    onEdit: (TextFieldValue) -> Unit,
    jumpLine: Int?,
    onJump: (line: Int, column: Int) -> Unit,
    onForm: (WorkbenchForm) -> Unit,
    onRun: () -> Unit,
    onStop: () -> Unit,
    onOpenFile: () -> Unit,
    onSaveFile: () -> Unit,
    onKernel: (source: String) -> Unit,
    onPromote: (() -> Unit)?,
) {
    var kernelOpen by remember { mutableStateOf(false) }
    if (kernelOpen) KernelDialog(onDismiss = { kernelOpen = false }) { kernelOpen = false; onKernel(it) }
    val compilation = state.current
    val diagnostics = compilation?.diagnostics.orEmpty()
    val errors = diagnostics.count { it.error }
    SectionCard(
        title = state.fileName,
        subtitle = "DNA-Lang or OpenQASM 3, compiled and simulated on this device",
        badge = when {
            compilation == null -> "CHECKING"
            errors > 0 -> if (errors == 1) "1 ERROR" else "$errors ERRORS"
            else -> "COMPILES"
        },
        badgeColor = when {
            compilation == null -> HorusPalette.TextMuted
            errors > 0 -> HorusPalette.ErrorRose
            else -> HorusPalette.VerifiedGreen
        },
    ) {
        SourceEditor(editor, onEdit, diagnostics.filter { it.error }.mapNotNull { it.line }.toSet() + setOfNotNull(jumpLine))

        for (d in diagnostics.take(20)) {
            val color = if (d.error) HorusPalette.ErrorRose else HorusPalette.WarningAmber
            val line = d.line
            Row(
                Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(8.dp))
                    .background(color.copy(alpha = 0.10f))
                    .clickable(enabled = line != null) { if (line != null) onJump(line, d.column ?: 1) }
                    .padding(horizontal = 10.dp, vertical = 7.dp)
                    .testTag(if (d.error) "ide_error" else "ide_warning"),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(if (line != null) "Line $line" else if (d.error) "Error" else "Note", fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = color)
                Text(d.message, fontSize = 12.sp, color = HorusPalette.TextPrimary, modifier = Modifier.weight(1f))
            }
        }
        if (diagnostics.size > 20) Text("${diagnostics.size - 20} more messages", fontSize = 11.5.sp, color = HorusPalette.TextMuted)

        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            if (state.busy == null) {
                Button(
                    onClick = onRun,
                    enabled = compilation != null && (compilation.compiled != null || compilation.dynamic != null),
                    modifier = Modifier.testTag("ide_run_simulation_button"),
                ) {
                    Icon(Icons.Default.PlayArrow, contentDescription = null)
                    Text(" Run", fontWeight = FontWeight.SemiBold)
                }
            } else {
                OutlinedButton(onClick = onStop, modifier = Modifier.testTag("ide_stop_button")) { Text("Stop") }
                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                Text("${state.busy}…", fontSize = 12.sp, color = HorusPalette.TextSecondary)
            }
        }
        state.notice?.takeIf { it.record == null }?.let {
            Text(it.text, fontSize = 12.5.sp, color = if (it.error) HorusPalette.ErrorRose else HorusPalette.TextPrimary, modifier = Modifier.testTag("ide_notice"))
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            TextButton(onClick = onOpenFile, modifier = Modifier.testTag("ide_open_file")) { Text("Open file", fontSize = 12.sp) }
            TextButton(onClick = onSaveFile, modifier = Modifier.testTag("ide_save_file")) { Text("Save file", fontSize = 12.sp) }
            TextButton(onClick = { kernelOpen = true }, modifier = Modifier.testTag("ide_new_kernel")) { Text("New ZZ kernel", fontSize = 12.sp) }
            if (onPromote != null) TextButton(onClick = onPromote) { Text("Make a mission", fontSize = 12.sp) }
        }
        HorizontalDivider(color = HorusPalette.BorderSubtle)
        RunControls(state, onForm)
    }
}

/** Writes the program for one kernel entry. The program then compiles, runs and saves like any other. */
@Composable
private fun KernelDialog(onDismiss: () -> Unit, onCreate: (String) -> Unit) {
    var x by rememberSaveable { mutableStateOf("0.4, 1.1") }
    var y by rememberSaveable { mutableStateOf("0.5, 0.9") }
    var reps by rememberSaveable { mutableStateOf("2") }
    var problem by remember { mutableStateOf<String?>(null) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("ZZ feature map kernel") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("How alike two data points are to the feature map, from 0 to 1. It is the probability of reading all zeros.", fontSize = 13.sp)
                OutlinedTextField(x, { x = it }, label = { Text("First point") }, singleLine = true, modifier = Modifier.testTag("ide_kernel_x"))
                OutlinedTextField(y, { y = it }, label = { Text("Second point") }, singleLine = true, modifier = Modifier.testTag("ide_kernel_y"))
                OutlinedTextField(reps, { reps = it }, label = { Text("Repetitions (1 to 4)") }, singleLine = true)
                problem?.let { Text(it, fontSize = 12.sp, color = HorusPalette.ErrorRose) }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                try {
                    fun point(text: String) = text.split(",").map { it.trim().toDoubleOrNull() ?: throw IllegalArgumentException("separate the numbers with commas") }
                    onCreate(ZzKernel.source(point(x), point(y), reps.trim().toIntOrNull() ?: throw IllegalArgumentException("use 1 to 4 repetitions")))
                } catch (e: IllegalArgumentException) { problem = WorkbenchSession.sentence(e.message) }
            }) { Text("Write program") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

@Composable
private fun SourceEditor(value: TextFieldValue, onEdit: (TextFieldValue) -> Unit, marked: Set<Int>) {
    val cursor = remember(value.text, value.selection.end) { EditorLineCursorMetrics.resolveCursor(value.text, value.selection.end) }
    val lines = cursor.totalLines.coerceAtLeast(1)
    val gutter = remember(lines, marked, cursor.line1Based) {
        // One text for the whole gutter: a composable per line would make long programs slow to type in.
        buildAnnotatedString {
            for (n in 1..lines) {
                val color = when { n in marked -> HorusPalette.ErrorRose; n == cursor.line1Based -> HorusPalette.AccentCyan; else -> HorusPalette.TextMuted }
                pushStyle(SpanStyle(color = color))
                append((if (n in marked) "●" else " ") + n.toString().padStart(3))
                pop()
                if (n < lines) append('\n')
            }
        }
    }
    val style = TextStyle(fontFamily = HorusFonts.Mono, fontSize = 12.sp, lineHeight = 18.sp)
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = HorusPalette.BgCode,
        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column {
            Row(Modifier.fillMaxWidth().heightIn(min = 126.dp, max = 460.dp).verticalScroll(rememberScrollState()).padding(10.dp)) {
                Text(gutter, style = style, textAlign = TextAlign.End, softWrap = false, modifier = Modifier.padding(end = 10.dp))
                // Lines do not wrap, so they stay level with their numbers.
                Box(Modifier.weight(1f).horizontalScroll(rememberScrollState())) {
                    BasicTextField(
                        value = value,
                        onValueChange = onEdit,
                        textStyle = style.copy(color = HorusPalette.VerifiedGreen),
                        cursorBrush = SolidColor(HorusPalette.AccentCyan),
                        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, keyboardType = KeyboardType.Ascii),
                        modifier = Modifier.sizeIn(minWidth = 260.dp, minHeight = 106.dp).testTag("ide_source_editor"),
                    )
                }
            }
            HorizontalDivider(color = HorusPalette.BorderSubtle)
            Mono("Line ${cursor.line1Based}, column ${cursor.column1Based}", Modifier.padding(horizontal = 10.dp, vertical = 5.dp), muted = true)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RunControls(state: WorkbenchState, onForm: (WorkbenchForm) -> Unit) {
    val form = state.form
    @Composable
    fun field(label: String, value: String, tag: String, modifier: Modifier, decimal: Boolean = false, change: (String) -> WorkbenchForm) = OutlinedTextField(
        value = value, onValueChange = { onForm(change(it)) }, label = { Text(label, fontSize = 12.sp) }, singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = if (decimal) KeyboardType.Decimal else KeyboardType.Number), modifier = modifier.testTag(tag),
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
        field("Shots", form.shots, "ide_shots", Modifier.weight(1f)) { form.copy(shots = it) }
        field("Seed", form.seed, "ide_seed", Modifier.weight(1f)) { form.copy(seed = it) }
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (!form.noisy) {
            val choices = listOf(null, Engine.STATEVECTOR, Engine.STABILIZER)
            HorusPickerChip(
                label = form.engine?.title ?: "Engine: automatic",
                options = choices.map { it?.title ?: "Automatic" },
                selectedIndex = choices.indexOf(form.engine),
                onSelect = { onForm(form.copy(engine = choices[it])) },
                testTag = "ide_engine_picker",
            )
        }
        FilterChip(
            selected = form.noisy, onClick = { onForm(form.copy(noisy = !form.noisy)) },
            label = { Text(if (form.noisy) "Noise model on" else "Noise model off", fontSize = 12.sp) }, modifier = Modifier.testTag("ide_noise_toggle"),
        )
    }
    if (form.noisy) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            field("1-qubit error", form.oneQubit, "ide_noise_1q", Modifier.weight(1f), true) { form.copy(oneQubit = it) }
            field("2-qubit error", form.twoQubit, "ide_noise_2q", Modifier.weight(1f), true) { form.copy(twoQubit = it) }
            field("Readout flip", form.readout, "ide_noise_ro", Modifier.weight(1f), true) { form.copy(readout = it) }
        }
        Text(
            "Random Pauli errors after each gate and flipped readouts, with the probabilities you set. It is not a model of a named device, and waits add no noise.",
            fontSize = 11.5.sp, color = HorusPalette.TextMuted,
        )
    }
    OutlinedTextField(
        value = form.question, onValueChange = { onForm(form.copy(question = it.take(500))) }, singleLine = true,
        label = { Text("What are you testing? (optional, kept in the record)", fontSize = 12.sp) }, modifier = Modifier.fillMaxWidth().testTag("ide_question"),
    )
}

/** One finished run. The label comes from the run itself, not from the current settings. */
@Composable
fun WorkbenchResultCard(run: WorkbenchRun, stale: Boolean) {
    val context = LocalContext.current
    var all by rememberSaveable(run.recordId, run.seed, run.source.hashCode()) { mutableStateOf(false) }
    val ideal = run.tier == SimulationResult.IDEAL
    val rows = remember(run) {
        (run.counts.keys + run.probabilities.orEmpty().filterValues { it >= 5e-5 }.keys)
            .sortedWith(compareByDescending<String> { run.counts[it] ?: 0 }.thenByDescending { run.probabilities?.get(it) ?: 0.0 }.thenBy { it })
    }
    SectionCard(
        title = "Result: ${run.name}",
        subtitle = "${run.shots} shots, seed ${run.seed}, ${run.engine}",
        badge = run.tier,
        badgeColor = if (ideal) HorusPalette.AccentCyan else HorusPalette.WarningAmber,
        accentBorder = HorusPalette.BorderAccent,
    ) {
        if (stale) Text("The program has changed since this run.", fontSize = 12.sp, color = HorusPalette.WarningAmber)
        for (bits in rows.take(if (all) 256 else 8)) {
            val count = run.counts[bits] ?: 0
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(
                        if (bits.length <= 24) bits else "${bits.take(10)}…${bits.takeLast(10)}",
                        fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 12.5.sp, color = HorusPalette.TextPrimary,
                    )
                    Mono("$count  (${percent(count.toDouble() / run.shots)}" + (run.probabilities?.let { ", exact ${percent(it[bits] ?: 0.0)}" } ?: "") + ")")
                }
                Box(Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(99.dp)).background(HorusPalette.BgElevated)) {
                    Box(Modifier.fillMaxWidth((count.toFloat() / run.shots).coerceIn(0f, 1f)).fillMaxHeight().background(if (ideal) HorusPalette.AccentCyan else HorusPalette.WarningAmber))
                }
            }
        }
        if (rows.size > 8) {
            TextButton(onClick = { all = !all }) { Text(if (all) "Show fewer" else "Show ${minOf(rows.size, 256)} of ${rows.size} outcomes", fontSize = 12.sp) }
        }
        Text(run.order, fontSize = 11.5.sp, color = HorusPalette.TextMuted)
        if (run.probabilities == null) Text("There are too many possible outcomes to list their exact probabilities.", fontSize = 11.5.sp, color = HorusPalette.TextMuted)
        Text(
            if (run.recordId != null) "Local simulation, saved as ${run.recordId}." else "Local simulation. Not saved: ${run.notSaved}",
            fontSize = 12.sp, color = if (run.recordId != null) HorusPalette.TextSecondary else HorusPalette.WarningAmber,
        )
        TextButton(onClick = {
            copyToClipboard(context, "Counts", run.counts.entries.joinToString("\n", "outcome,count\n") { "${it.key},${it.value}" })
        }) { Text("Copy counts", fontSize = 12.sp) }
    }
}

private fun percent(p: Double) = "%.2f%%".format(Locale.US, p * 100)

/** What the compiler produced: size, identity and the OpenQASM text that a run uses. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun WorkbenchCircuitCard(state: WorkbenchState) {
    val c = state.current?.compiled ?: return
    val context = LocalContext.current
    var open by rememberSaveable { mutableStateOf(false) }
    SectionCard(title = "Compiled circuit: ${c.name}", subtitle = "Checked by reading the OpenQASM back") {
        val circuit = c.circuit
        Mono("${circuit.numQubits} qubits, ${circuit.numCbits} classical bits, depth ${circuit.depth()}")
        Mono("${circuit.ops.count { it.name !in Circuit.IDLE }} operations, ${circuit.twoQubitCount} on two qubits")
        c.lcid?.let { Mono("Circuit ID (LCID) ${it.take(16)}…", muted = true) }
        for (e in c.echoes.filter { !it.ok }) {
            Text("The echo pulses on qubit ${e.qubit} (${e.axes.take(24)}) do not cancel: together they act as ${e.product}.", fontSize = 12.sp, color = HorusPalette.WarningAmber)
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            TextButton(onClick = { open = !open }, modifier = Modifier.testTag("ide_qasm_toggle")) { Text(if (open) "Hide OpenQASM 3" else "Show OpenQASM 3", fontSize = 12.sp) }
            TextButton(onClick = { copyToClipboard(context, "OpenQASM 3", c.qasm) }) { Text("Copy OpenQASM 3", fontSize = 12.sp) }
            c.lcid?.let { id -> TextButton(onClick = { copyToClipboard(context, "LCID", id) }) { Text("Copy LCID", fontSize = 12.sp) } }
        }
        if (open) {
            val shown = remember(c.qasm) { if (c.qasm.length <= MAX_SHOWN) c.qasm else c.qasm.take(MAX_SHOWN) + "\n(cut here; Copy gives all of it)" }
            Surface(shape = RoundedCornerShape(10.dp), color = HorusPalette.BgCode, modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp)) {
                Text(
                    shown, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp, color = HorusPalette.VerifiedGreen,
                    modifier = Modifier.verticalScroll(rememberScrollState()).horizontalScroll(rememberScrollState()).padding(10.dp).testTag("ide_qasm_text"),
                )
            }
        }
    }
}

private const val MAX_SHOWN = 20_000

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun WorkbenchRecordsCard(
    records: List<RecordSummary>,
    busy: Boolean,
    notice: WorkbenchNotice?,
    onCheck: (String) -> Unit,
    onRerun: (String) -> Unit,
    onOpen: (String) -> Unit,
    onExport: (String) -> Unit,
) {
    var all by rememberSaveable { mutableStateOf(false) }
    SectionCard(title = "Records", subtitle = "Every finished run is kept on this phone and checked when it is read") {
        if (records.isEmpty()) Text("No runs yet.", fontSize = 12.sp, color = HorusPalette.TextMuted)
        for (r in records.take(if (all) records.size else 4)) {
            Surface(shape = RoundedCornerShape(10.dp), color = HorusPalette.BgElevated, border = BorderStroke(1.dp, HorusPalette.BorderSubtle), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(horizontal = 10.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    val problem = r.problem
                    if (problem != null) {
                        Text("Fails its check", fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = HorusPalette.ErrorRose)
                        Text(WorkbenchSession.sentence(problem), fontSize = 12.sp, color = HorusPalette.TextSecondary)
                    } else {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(r.circuit, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = HorusPalette.TextPrimary, maxLines = 1, modifier = Modifier.weight(1f))
                            StatusBadge(r.tier, if (r.tier == SimulationResult.IDEAL) HorusPalette.AccentCyan else HorusPalette.WarningAmber)
                        }
                        Mono("${r.shots} shots, seed ${r.seed}, most often ${if (r.top.length <= 20) r.top else r.top.take(18) + "…"}")
                        when (r.replayStatus) {
                            "REPRODUCED" -> Text("Reproduced an earlier run exactly", fontSize = 11.5.sp, color = HorusPalette.VerifiedGreen)
                            "COUNTS_DIFFER" -> Text("Did not reproduce the earlier run", fontSize = 11.5.sp, color = HorusPalette.ErrorRose)
                            "NEW_COMPARISON" -> Text("Compared with an earlier run under another app or Android version", fontSize = 11.5.sp, color = HorusPalette.WarningAmber)
                        }
                    }
                    Mono(r.id, muted = true)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                        TextButton(onClick = { onCheck(r.id) }, enabled = !busy) { Text("Check", fontSize = 12.sp) }
                        if (problem == null) {
                            TextButton(onClick = { onRerun(r.id) }, enabled = !busy) { Text("Run again", fontSize = 12.sp) }
                            TextButton(onClick = { onOpen(r.id) }, enabled = !busy) { Text("Open", fontSize = 12.sp) }
                        }
                        TextButton(onClick = { onExport(r.id) }) { Text("Export", fontSize = 12.sp) }
                    }
                    notice?.takeIf { it.record == r.id }?.let {
                        Text(it.text, fontSize = 12.sp, color = if (it.error) HorusPalette.ErrorRose else HorusPalette.VerifiedGreen, modifier = Modifier.testTag("ide_record_notice"))
                    }
                }
            }
        }
        if (records.size > 4) {
            TextButton(onClick = { all = !all }) { Text(if (all) "Show fewer" else "Show ${records.size} records", fontSize = 12.sp) }
        }
    }
}
