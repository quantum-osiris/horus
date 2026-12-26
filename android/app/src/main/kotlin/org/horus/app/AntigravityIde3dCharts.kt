package org.horus.app

import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.aspectRatio
import android.graphics.Paint
import android.graphics.Typeface
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.util.Locale
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

private enum class HistogramViewMode(val label: String) {
    CITYSCAPE_3D("3D Backend Cityscape"),
    PHASE_TOWERS_3D("3D Phase Towers"),
    BARS_2D("2D Shot Bars"),
}

private fun phaseToColor(phaseRad: Double): Color {
    // Map [-PI, PI] -> [0f, 360f] hue with high saturation/value in neon quantum palette
    var deg = ((phaseRad / PI) * 180.0 + 195.0) % 360.0
    if (deg < 0) deg += 360.0
    return Color.hsv(deg.toFloat(), 0.78f, 0.96f)
}

private fun DrawScope.drawIsometricPrism(
    originX: Float,
    originY: Float,
    dxRight: Offset,
    dyDepth: Offset,
    heightPx: Float,
    baseColor: Color,
) {
    val h = max(heightPx, 2.5f)
    val b0 = Offset(originX, originY)
    val b1 = b0 + dxRight
    val b2 = b1 + dyDepth
    val b3 = b0 + dyDepth

    val up = Offset(0f, -h)
    val t0 = b0 + up
    val t1 = b1 + up
    val t2 = b2 + up
    val t3 = b3 + up

    // Front-left visible face (b3 -> b0 -> t0 -> t3) or (b0 -> b1 -> t1 -> t0) depending on isometric axes:
    // With dxRight going (+x, +y) and dyDepth going (-x, +y), b2 is the front-most bottom corner!
    // Left-front face: b3 -> b2 -> t2 -> t3
    val leftFace = Path().apply {
        moveTo(b3.x, b3.y)
        lineTo(b2.x, b2.y)
        lineTo(t2.x, t2.y)
        lineTo(t3.x, t3.y)
        close()
    }
    // Right-front face: b2 -> b1 -> t1 -> t2
    val rightFace = Path().apply {
        moveTo(b2.x, b2.y)
        lineTo(b1.x, b1.y)
        lineTo(t1.x, t1.y)
        lineTo(t2.x, t2.y)
        close()
    }
    // Top sunlit face: t0 -> t1 -> t2 -> t3
    val topFace = Path().apply {
        moveTo(t0.x, t0.y)
        lineTo(t1.x, t1.y)
        lineTo(t2.x, t2.y)
        lineTo(t3.x, t3.y)
        close()
    }

    drawPath(leftFace, baseColor.copy(alpha = 0.82f))
    drawPath(
        rightFace,
        Color(
            red = (baseColor.red * 0.58f).coerceIn(0f, 1f),
            green = (baseColor.green * 0.58f).coerceIn(0f, 1f),
            blue = (baseColor.blue * 0.64f).coerceIn(0f, 1f),
            alpha = 0.92f,
        )
    )
    drawPath(
        topFace,
        Color(
            red = min(1f, baseColor.red * 1.18f + 0.10f),
            green = min(1f, baseColor.green * 1.18f + 0.10f),
            blue = min(1f, baseColor.blue * 1.18f + 0.10f),
            alpha = 0.98f,
        )
    )
    val edgeColor = Color.White.copy(alpha = 0.34f)
    drawPath(topFace, edgeColor, style = Stroke(width = 1.1.dp.toPx()))
    drawPath(leftFace, baseColor.copy(alpha = 0.45f), style = Stroke(width = 0.9.dp.toPx()))
    drawPath(rightFace, baseColor.copy(alpha = 0.35f), style = Stroke(width = 0.9.dp.toPx()))
}

@Composable
fun Quantum3dHistogramSuiteCard(
    result: HorusQuantumEngine.QuantumSimulationResult,
    matrix: HorusQuantumOptimizer.BackendMatrixComparison,
) {
    val context = LocalContext.current
    val handoff = result.capsuleHandoff
    if (handoff != null) {
        SectionCard(
            title = "Execution Capsule Handoff (> ${HorusQuantumEngine.MAX_LOCAL_QUBITS}Q Guard)",
            subtitle = handoff.reason,
            badge = "${handoff.numQubits} QUBITS",
            badgeColor = HorusPalette.WarningAmber,
            accentBorder = HorusPalette.WarningAmber.copy(alpha = 0.5f),
        ) {
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgCode,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(handoff.cliCommand, fontFamily = FontFamily.Monospace, fontSize = 12.sp, color = HorusPalette.VerifiedGreen)
                    Text("Capsule SHA-256: ${handoff.capsuleSha256.take(32)}…", fontFamily = FontFamily.Monospace, fontSize = 10.5.sp, color = HorusPalette.TextMuted)
                }
            }
            TextButton(
                onClick = { copyToClipboard(context, "OSIRIS Capsule Command", handoff.cliCommand) },
                modifier = Modifier.testTag("ide_copy_capsule_cmd"),
            ) {
                Text("Copy Node Beta Capsule CLI Command")
            }
        }
        return
    }

    var mode by rememberSaveable { mutableIntStateOf(0) }
    val activeMode = HistogramViewMode.entries[mode.coerceIn(0, HistogramViewMode.entries.lastIndex)]
    var yawDeg by rememberSaveable { mutableFloatStateOf(36f) }
    var selectedBarIdx by rememberSaveable(result.receipt.outputSha256) { mutableIntStateOf(0) }

    val bitstrings = remember(result, matrix) {
        val merged = linkedSetOf<String>()
        result.probabilities.keys.take(6).forEach { merged += it }
        matrix.heronNoisyProbs.entries.sortedByDescending { it.value }.take(5).forEach { merged += it.key }
        merged.take(6).toList()
    }
    val phaseTowers = remember(result) { HorusQuantumOptimizer.computeAmplitudePhaseTowers(result) }

    SectionCard(
        title = "3D Quantum Measurement & Statevector Histogram",
        subtitle = "${result.receipt.shots} shots · bitstrings q[${result.circuit.numQubits - 1}]…q[0] · H = ${"%.3f".format(Locale.US, result.entropyBits)} bits",
        badge = "SIMULATOR_MEASURED",
        badgeColor = HorusPalette.AccentCyan,
        accentBorder = HorusPalette.BorderAccent,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            HistogramViewMode.entries.forEachIndexed { idx, m ->
                FilterChip(
                    selected = idx == mode,
                    onClick = { mode = idx },
                    label = { Text(m.label, fontSize = 11.5.sp) },
                    modifier = Modifier.testTag("hist_mode_${m.name.lowercase(Locale.US)}"),
                )
            }
        }

        when (activeMode) {
            HistogramViewMode.CITYSCAPE_3D -> {
                val safeSel = selectedBarIdx.coerceIn(0, (bitstrings.size - 1).coerceAtLeast(0))
                Canvas(
                    modifier = Modifier
                        .fillMaxWidth()
                        .aspectRatio(1.6f)
                        .heightIn(min = 160.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(HorusPalette.BgCode)
                        .semantics { contentDescription = "3D isometric multi-backend quantum measurement cityscape" },
                ) {
                    val cols = bitstrings.size.coerceAtLeast(1)
                    val rows = 3 // 0: Heron r2 (back), 1: QCCD (mid), 2: Ideal Statevector (front)
                    val yawRad = (yawDeg / 180f) * PI.toFloat()

                    val cellSpan = min(size.width / (cols + rows + 1.8f), 42.dp.toPx())
                    val stepCol = Offset(cos(yawRad) * cellSpan, sin(yawRad) * 0.48f * cellSpan)
                    val stepRow = Offset(-sin(yawRad) * 0.82f * cellSpan, cos(yawRad) * 0.46f * cellSpan)
                    val maxBarH = size.height * 0.48f

                    val totalGridVec = stepCol * cols.toFloat() + stepRow * rows.toFloat()
                    val topOriginX = (size.width - totalGridVec.x) * 0.5f + (stepRow.x * -0.15f)
                    val topOriginY = size.height * 0.54f - totalGridVec.y * 0.45f

                    // Draw isometric floor grid
                    val gridColor = HorusPalette.BorderSubtle.copy(alpha = 0.85f)
                    for (c in 0..cols) {
                        val pStart = Offset(topOriginX, topOriginY) + stepCol * c.toFloat()
                        val pEnd = pStart + stepRow * rows.toFloat()
                        drawLine(gridColor, pStart, pEnd, strokeWidth = 1.dp.toPx())
                    }
                    for (r in 0..rows) {
                        val pStart = Offset(topOriginX, topOriginY) + stepRow * r.toFloat()
                        val pEnd = pStart + stepCol * cols.toFloat()
                        drawLine(gridColor, pStart, pEnd, strokeWidth = 1.dp.toPx())
                    }

                    // Back elevation guide lines (50%, 100%)
                    for (frac in listOf(0.5f, 1.0f)) {
                        val yOff = Offset(0f, -maxBarH * frac)
                        val g0 = Offset(topOriginX, topOriginY) + yOff
                        val g1 = g0 + stepCol * cols.toFloat()
                        drawLine(HorusPalette.BorderAccent.copy(alpha = 0.4f), g0, g1, strokeWidth = 1.dp.toPx())
                    }

                    val laneColors = listOf(
                        HorusPalette.ResearchViolet, // Back row: Heron r2 Heavy-Hex
                        HorusPalette.VerifiedGreen,  // Middle row: QCCD Trapped-Ion
                        HorusPalette.AccentCyan,     // Front row: Statevector Ideal
                    )
                    val laneDists = listOf(
                        matrix.heronNoisyProbs,
                        matrix.qccdNoisyProbs,
                        result.probabilities,
                    )

                    val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = android.graphics.Color.parseColor("#B8C4D4")
                        textSize = 9.5.dp.toPx()
                        typeface = Typeface.MONOSPACE
                    }

                    // Painter's algorithm: draw from back (r=0, c=0) to front (r=rows-1, c=cols-1)
                    for (r in 0 until rows) {
                        for (c in 0 until cols) {
                            val key = bitstrings[c]
                            val prob = (laneDists[r][key] ?: 0.0).coerceIn(0.0, 1.0).toFloat()
                            val cellOrigin = Offset(topOriginX, topOriginY) +
                                stepCol * (c + 0.14f) +
                                stepRow * (r + 0.14f)
                            val barH = max(prob * maxBarH, 3.dp.toPx())
                            val colColor = if (c == safeSel) laneColors[r] else laneColors[r].copy(alpha = 0.84f)
                            drawIsometricPrism(
                                originX = cellOrigin.x,
                                originY = cellOrigin.y,
                                dxRight = stepCol * 0.68f,
                                dyDepth = stepRow * 0.68f,
                                heightPx = barH,
                                baseColor = colColor,
                            )
                            if (r == rows - 1) {
                                val frontTip = Offset(topOriginX, topOriginY) + stepCol * (c + 0.35f) + stepRow * (rows + 0.38f)
                                drawContext.canvas.nativeCanvas.drawText(
                                    "|$key⟩",
                                    frontTip.x - 16.dp.toPx(),
                                    frontTip.y + 10.dp.toPx(),
                                    labelPaint,
                                )
                            }
                        }
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text("3D Orbit ${yawDeg.toInt()}°", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                    Slider(
                        value = yawDeg,
                        onValueChange = { yawDeg = it },
                        valueRange = 20f..62f,
                        modifier = Modifier.weight(1f).testTag("hist_3d_orbit_slider"),
                    )
                }

                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    bitstrings.forEachIndexed { idx, key ->
                        FilterChip(
                            selected = idx == safeSel,
                            onClick = { selectedBarIdx = idx },
                            label = { Text("|$key⟩", fontFamily = FontFamily.Monospace, fontSize = 11.sp) },
                        )
                    }
                }

                if (bitstrings.isNotEmpty()) {
                    val focusKey = bitstrings[safeSel]
                    val pIdeal = (result.probabilities[focusKey] ?: 0.0) * 100.0
                    val pQccd = (matrix.qccdNoisyProbs[focusKey] ?: 0.0) * 100.0
                    val pHeron = (matrix.heronNoisyProbs[focusKey] ?: 0.0) * 100.0
                    KpiMetricRow(
                        listOf(
                            KpiMetric("Ideal |$focusKey⟩", "${"%.1f".format(Locale.US, pIdeal)}%", HorusPalette.AccentCyan),
                            KpiMetric("QCCD Noisy", "${"%.1f".format(Locale.US, pQccd)}%", HorusPalette.VerifiedGreen),
                            KpiMetric("Heron Heavy-Hex", "${"%.1f".format(Locale.US, pHeron)}%", HorusPalette.ResearchViolet),
                        )
                    )
                }
            }

            HistogramViewMode.PHASE_TOWERS_3D -> {
                Canvas(
                    modifier = Modifier
                        .fillMaxWidth()
                        .aspectRatio(1.7f)
                        .heightIn(min = 150.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(HorusPalette.BgCode)
                        .semantics { contentDescription = "3D complex statevector amplitude and phase towers" },
                ) {
                    val cols = phaseTowers.size.coerceAtLeast(1)
                    val yawRad = (yawDeg / 180f) * PI.toFloat()
                    val cellSpan = min(size.width / (cols + 2.4f), 46.dp.toPx())
                    val stepCol = Offset(cos(yawRad) * cellSpan, sin(yawRad) * 0.42f * cellSpan)
                    val stepDepth = Offset(-sin(yawRad) * 0.75f * cellSpan, cos(yawRad) * 0.42f * cellSpan)
                    val maxH = size.height * 0.54f

                    val startX = (size.width - (stepCol.x * cols + stepDepth.x)) * 0.5f
                    val startY = size.height * 0.64f - (stepCol.y * cols) * 0.5f

                    for (c in 0..cols) {
                        val p0 = Offset(startX, startY) + stepCol * c.toFloat()
                        drawLine(HorusPalette.BorderSubtle, p0, p0 + stepDepth, strokeWidth = 1.dp.toPx())
                    }
                    drawLine(HorusPalette.BorderSubtle, Offset(startX, startY), Offset(startX, startY) + stepCol * cols.toFloat(), strokeWidth = 1.dp.toPx())
                    drawLine(HorusPalette.BorderSubtle, Offset(startX, startY) + stepDepth, Offset(startX, startY) + stepDepth + stepCol * cols.toFloat(), strokeWidth = 1.dp.toPx())

                    val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = android.graphics.Color.parseColor("#EAF0F7")
                        textSize = 9.5.dp.toPx()
                        typeface = Typeface.MONOSPACE
                    }

                    phaseTowers.forEachIndexed { idx, tower ->
                        val colColor = phaseToColor(tower.phaseRadians)
                        val origin = Offset(startX, startY) + stepCol * (idx + 0.15f) + stepDepth * 0.15f
                        val h = max((tower.probability * maxH).toFloat(), 4.dp.toPx())
                        drawIsometricPrism(
                            originX = origin.x,
                            originY = origin.y,
                            dxRight = stepCol * 0.68f,
                            dyDepth = stepDepth * 0.70f,
                            heightPx = h,
                            baseColor = colColor,
                        )
                        val lblPos = origin + stepDepth * 0.95f
                        drawContext.canvas.nativeCanvas.drawText(
                            "|${tower.bitstring}⟩",
                            lblPos.x - 8.dp.toPx(),
                            lblPos.y + 12.dp.toPx(),
                            textPaint,
                        )
                    }

                    // Quantum Phase Compass Wheel in top-right corner
                    val wheelCenter = Offset(size.width - 36.dp.toPx(), 36.dp.toPx())
                    val wheelR = 20.dp.toPx()
                    for (deg in 0 until 360 step 15) {
                        val rad = (deg / 180.0) * PI - PI
                        val segColor = phaseToColor(rad)
                        val pEnd = Offset(
                            wheelCenter.x + cos(rad).toFloat() * wheelR,
                            wheelCenter.y + sin(rad).toFloat() * wheelR,
                        )
                        drawLine(segColor, wheelCenter, pEnd, strokeWidth = 4.dp.toPx())
                    }
                    drawCircle(HorusPalette.BgCode, radius = wheelR * 0.45f, center = wheelCenter)
                }

                for (t in phaseTowers.take(4)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(
                            "|${t.bitstring}⟩ · |ψ|=${"%.3f".format(Locale.US, t.magnitude)}",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.5.sp,
                            color = HorusPalette.TextPrimary,
                        )
                        Text(
                            "P=${"%.1f".format(Locale.US, t.probability * 100)}% · φ=${"%+.2f".format(Locale.US, t.phaseRadians)} rad",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.5.sp,
                            color = phaseToColor(t.phaseRadians),
                        )
                    }
                }
            }

            HistogramViewMode.BARS_2D -> {
                for ((bitstring, prob) in result.probabilities.entries.take(8)) {
                    val shotsHit = result.counts[bitstring] ?: 0
                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("|$bitstring⟩", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 12.5.sp, color = HorusPalette.TextPrimary)
                            Text("${"%.1f".format(Locale.US, prob * 100.0)}% ($shotsHit/${result.receipt.shots})", fontFamily = FontFamily.Monospace, fontSize = 11.5.sp, color = HorusPalette.AccentCyan)
                        }
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(10.dp)
                                .clip(RoundedCornerShape(99.dp))
                                .background(HorusPalette.BgElevated),
                        ) {
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth(prob.coerceIn(0.0, 1.0).toFloat())
                                    .fillMaxHeight()
                                    .background(HorusPalette.AccentCyan),
                            )
                        }
                    }
                }
            }
        }
        Text(
            text = "output_sha256: ${result.receipt.outputSha256.take(24)}… · hardware=false",
            fontFamily = FontFamily.Monospace,
            fontSize = 10.5.sp,
            color = HorusPalette.TextMuted,
        )
    }
}
