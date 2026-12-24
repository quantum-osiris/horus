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
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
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
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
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
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

private enum class CircuitViewTab(val label: String) {
    LAYERED_IR("Parallel Wire Diagram"),
    OPTIMIZED_IR("Pass-Optimized IR"),
    TOPOLOGY_MAP("Heavy-Hex vs QCCD Map"),
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun QuantumCircuitDiagramCard(
    circuit: HorusQuantumEngine.ParsedCircuit,
    rawSource: String = "",
    optimization: HorusQuantumOptimizer.OptimizationReport? = null,
) {
    var tabIdx by rememberSaveable { mutableIntStateOf(0) }
    val activeTab = CircuitViewTab.entries[tabIdx.coerceIn(0, CircuitViewTab.entries.lastIndex)]
    val genes = remember(rawSource) { HorusQuantumOptimizer.extractDnaGenes(rawSource) }
    val optReport = optimization ?: remember(circuit) { HorusQuantumOptimizer.runPassOrderingSearch(circuit) }

    val displayCircuit = remember(activeTab, circuit, optReport) {
        if (activeTab == CircuitViewTab.OPTIMIZED_IR) {
            HorusQuantumEngine.parseOpenQasm3(optReport.searchBest.emittedQasm, "${circuit.name} (Opt)", "Optimized OpenQASM 3.0")
        } else {
            circuit
        }
    }
    val (scheduledOps, parallelDepth) = remember(displayCircuit) {
        HorusQuantumOptimizer.scheduleParallelLayers(displayCircuit)
    }

    SectionCard(
        title = "Circuit & Topology Suite • ${circuit.name}",
        subtitle = "Depth $parallelDepth · ${displayCircuit.numQubits}Q / ${displayCircuit.numClbits}C · ${displayCircuit.ops.size} ops (${displayCircuit.sourceLanguage})",
        badge = if (activeTab == CircuitViewTab.OPTIMIZED_IR) optReport.equivalenceStatus else "DEPTH $parallelDepth",
        badgeColor = if (activeTab == CircuitViewTab.OPTIMIZED_IR) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
        accentBorder = HorusPalette.BorderAccent,
    ) {
        if (genes.isNotEmpty()) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                for (g in genes) {
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = HorusPalette.BgElevated,
                        border = BorderStroke(1.dp, HorusPalette.AccentCyan.copy(alpha = 0.32f)),
                    ) {
                        Text(
                            text = "${g.name} (${g.signatureBadge})",
                            fontSize = 10.5.sp,
                            fontFamily = FontFamily.Monospace,
                            color = HorusPalette.TextSecondary,
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                        )
                    }
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            CircuitViewTab.entries.forEachIndexed { idx, t ->
                FilterChip(
                    selected = idx == tabIdx,
                    onClick = { tabIdx = idx },
                    label = { Text(t.label, fontSize = 11.5.sp) },
                    modifier = Modifier.testTag("circuit_view_${t.name.lowercase(Locale.US)}"),
                )
            }
        }

        if (activeTab == CircuitViewTab.TOPOLOGY_MAP) {
            HardwareCouplingTopologyCanvas(circuit)
        } else {
            val visibleWires = min(displayCircuit.numQubits, 13)
            val maxLayersShown = min(parallelDepth, 32)
            val canvasWidthDp = max(340, 88 + maxLayersShown * 38).dp
            val canvasHeightDp = max(144, 58 + visibleWires * 30).dp

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState()),
            ) {
                Canvas(
                    modifier = Modifier
                        .width(canvasWidthDp)
                        .height(canvasHeightDp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(HorusPalette.BgCode)
                        .semantics { contentDescription = "Layered quantum circuit diagram for ${displayCircuit.name}" },
                ) {
                    val wireCount = visibleWires.coerceAtLeast(1)
                    val topPad = 24.dp.toPx()
                    val classicalBusY = size.height - 16.dp.toPx()
                    val wireAreaHeight = classicalBusY - topPad - 20.dp.toPx()
                    val wireSpacing = (wireAreaHeight / max(wireCount - 1, 1)).coerceAtLeast(22.dp.toPx())
                    val startX = 44.dp.toPx()
                    val endX = size.width - 16.dp.toPx()
                    val colStep = ((endX - startX - 18.dp.toPx()) / max(maxLayersShown, 1)).coerceAtLeast(28.dp.toPx())

                    val wirePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = android.graphics.Color.parseColor("#38BDF8")
                        textSize = 10.dp.toPx()
                        typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
                    }
                    val gateTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                        color = android.graphics.Color.parseColor("#EAF0F7")
                        textSize = 8.5.dp.toPx()
                        textAlign = Paint.Align.CENTER
                        typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
                    }

                    // Alternating time-slice depth columns
                    for (layer in 0 until maxLayersShown) {
                        val lx = startX + 8.dp.toPx() + layer * colStep
                        if (layer % 2 == 0) {
                            drawRoundRect(
                                color = Color.White.copy(alpha = 0.025f),
                                topLeft = Offset(lx - colStep * 0.42f, 6.dp.toPx()),
                                size = Size(colStep * 0.84f, size.height - 12.dp.toPx()),
                                cornerRadius = CornerRadius(4.dp.toPx(), 4.dp.toPx()),
                            )
                        }
                    }

                    fun wireY(w: Int): Float =
                        if (wireCount == 1) topPad + wireAreaHeight * 0.5f else topPad + w.coerceIn(0, wireCount - 1) * wireSpacing

                    // Qubit horizontal rails + q[i] labels
                    for (q in 0 until wireCount) {
                        val y = wireY(q)
                        drawLine(HorusPalette.BorderAccent, Offset(startX, y), Offset(endX, y), strokeWidth = 1.5.dp.toPx())
                        drawContext.canvas.nativeCanvas.drawText("q[$q]", 6.dp.toPx(), y + 3.5.dp.toPx(), wirePaint)
                    }

                    // Classical register double-rail at bottom
                    drawLine(HorusPalette.WarningAmber.copy(alpha = 0.55f), Offset(startX, classicalBusY - 2.dp.toPx()), Offset(endX, classicalBusY - 2.dp.toPx()), strokeWidth = 1.2.dp.toPx())
                    drawLine(HorusPalette.WarningAmber.copy(alpha = 0.55f), Offset(startX, classicalBusY + 2.dp.toPx()), Offset(endX, classicalBusY + 2.dp.toPx()), strokeWidth = 1.2.dp.toPx())
                    wirePaint.color = android.graphics.Color.parseColor("#F59E0B")
                    drawContext.canvas.nativeCanvas.drawText("c[${displayCircuit.numClbits}]", 6.dp.toPx(), classicalBusY + 3.dp.toPx(), wirePaint)

                    val dash = PathEffect.dashPathEffect(floatArrayOf(6f, 5f), 0f)
                    val layerSlotUsed = mutableMapOf<Pair<Int, Int>, Int>()

                    for (sOp in scheduledOps) {
                        if (sOp.layer >= maxLayersShown) continue
                        val op = sOp.op
                        val overlapJitter = layerSlotUsed.getOrDefault(sOp.layer to (op.targets.firstOrNull() ?: 0), 0)
                        layerSlotUsed[sOp.layer to (op.targets.firstOrNull() ?: 0)] = overlapJitter + 1
                        val cx = startX + 14.dp.toPx() + sOp.layer * colStep

                        if (op.condition != null) {
                            val targetY = wireY(op.targets.firstOrNull() ?: 0)
                            drawLine(
                                color = HorusPalette.WarningAmber.copy(alpha = 0.7f),
                                start = Offset(cx, classicalBusY - 3.dp.toPx()),
                                end = Offset(cx, targetY),
                                strokeWidth = 1.4.dp.toPx(),
                                pathEffect = dash,
                            )
                        }

                        val gateColor = when (op.kind) {
                            HorusQuantumEngine.GateKind.H -> HorusPalette.AccentCyan
                            HorusQuantumEngine.GateKind.X, HorusQuantumEngine.GateKind.Y -> HorusPalette.ErrorRose
                            HorusQuantumEngine.GateKind.Z, HorusQuantumEngine.GateKind.S, HorusQuantumEngine.GateKind.SDG, HorusQuantumEngine.GateKind.RZ -> HorusPalette.ResearchViolet
                            HorusQuantumEngine.GateKind.RX, HorusQuantumEngine.GateKind.RY -> HorusPalette.VerifiedGreen
                            HorusQuantumEngine.GateKind.MEASURE -> HorusPalette.WarningAmber
                            HorusQuantumEngine.GateKind.RESET -> HorusPalette.TextSecondary
                            else -> HorusPalette.AccentCyan
                        }

                        when (op.kind) {
                            HorusQuantumEngine.GateKind.CX -> if (op.targets.size >= 2) {
                                val yC = wireY(op.targets[0])
                                val yT = wireY(op.targets[1])
                                drawLine(HorusPalette.AccentCyan, Offset(cx, yC), Offset(cx, yT), strokeWidth = 2.dp.toPx())
                                drawCircle(HorusPalette.AccentCyan, radius = 4.2.dp.toPx(), center = Offset(cx, yC))
                                val r = 8.dp.toPx()
                                drawCircle(HorusPalette.BgCode, radius = r, center = Offset(cx, yT))
                                drawCircle(HorusPalette.AccentCyan, radius = r, center = Offset(cx, yT), style = Stroke(2.dp.toPx()))
                                drawLine(HorusPalette.AccentCyan, Offset(cx - r, yT), Offset(cx + r, yT), strokeWidth = 1.7.dp.toPx())
                                drawLine(HorusPalette.AccentCyan, Offset(cx, yT - r), Offset(cx, yT + r), strokeWidth = 1.7.dp.toPx())
                            }
                            HorusQuantumEngine.GateKind.CZ -> if (op.targets.size >= 2) {
                                val yA = wireY(op.targets[0])
                                val yB = wireY(op.targets[1])
                                drawLine(HorusPalette.ResearchViolet, Offset(cx, yA), Offset(cx, yB), strokeWidth = 2.dp.toPx())
                                drawCircle(HorusPalette.ResearchViolet, radius = 4.8.dp.toPx(), center = Offset(cx, yA))
                                drawCircle(HorusPalette.ResearchViolet, radius = 4.8.dp.toPx(), center = Offset(cx, yB))
                            }
                            HorusQuantumEngine.GateKind.CCX -> if (op.targets.size >= 3) {
                                val y0 = wireY(op.targets[0])
                                val y1 = wireY(op.targets[1])
                                val yT = wireY(op.targets[2])
                                drawLine(HorusPalette.VerifiedGreen, Offset(cx, minOf(y0, y1, yT)), Offset(cx, maxOf(y0, y1, yT)), strokeWidth = 2.2.dp.toPx())
                                drawCircle(HorusPalette.VerifiedGreen, radius = 4.2.dp.toPx(), center = Offset(cx, y0))
                                drawCircle(HorusPalette.VerifiedGreen, radius = 4.2.dp.toPx(), center = Offset(cx, y1))
                                val r = 8.dp.toPx()
                                drawCircle(HorusPalette.BgCode, radius = r, center = Offset(cx, yT))
                                drawCircle(HorusPalette.VerifiedGreen, radius = r, center = Offset(cx, yT), style = Stroke(2.dp.toPx()))
                                drawLine(HorusPalette.VerifiedGreen, Offset(cx - r, yT), Offset(cx + r, yT), strokeWidth = 1.7.dp.toPx())
                                drawLine(HorusPalette.VerifiedGreen, Offset(cx, yT - r), Offset(cx, yT + r), strokeWidth = 1.7.dp.toPx())
                            }
                            else -> {
                                val w = op.targets.firstOrNull() ?: 0
                                if (w < wireCount) {
                                    val y = wireY(w)
                                    val boxW = 20.dp.toPx()
                                    val boxH = 18.dp.toPx()
                                    if (op.kind == HorusQuantumEngine.GateKind.MEASURE) {
                                        drawLine(
                                            color = HorusPalette.WarningAmber.copy(alpha = 0.6f),
                                            start = Offset(cx, y + boxH * 0.5f),
                                            end = Offset(cx, classicalBusY - 2.dp.toPx()),
                                            strokeWidth = 1.3.dp.toPx(),
                                            pathEffect = dash,
                                        )
                                    }
                                    drawRoundRect(
                                        color = HorusPalette.BgCard,
                                        topLeft = Offset(cx - boxW * 0.5f, y - boxH * 0.5f),
                                        size = Size(boxW, boxH),
                                        cornerRadius = CornerRadius(4.dp.toPx(), 4.dp.toPx()),
                                    )
                                    drawRoundRect(
                                        color = gateColor.copy(alpha = 0.28f),
                                        topLeft = Offset(cx - boxW * 0.5f, y - boxH * 0.5f),
                                        size = Size(boxW, boxH),
                                        cornerRadius = CornerRadius(4.dp.toPx(), 4.dp.toPx()),
                                    )
                                    drawRoundRect(
                                        color = gateColor,
                                        topLeft = Offset(cx - boxW * 0.5f, y - boxH * 0.5f),
                                        size = Size(boxW, boxH),
                                        cornerRadius = CornerRadius(4.dp.toPx(), 4.dp.toPx()),
                                        style = Stroke(width = 1.5.dp.toPx()),
                                    )
                                    val shortLbl = when (op.kind) {
                                        HorusQuantumEngine.GateKind.MEASURE -> "M"
                                        HorusQuantumEngine.GateKind.RESET -> "|0⟩"
                                        HorusQuantumEngine.GateKind.SDG -> "S†"
                                        HorusQuantumEngine.GateKind.TDG -> "T†"
                                        else -> op.kind.name
                                    }
                                    drawContext.canvas.nativeCanvas.drawText(shortLbl, cx, y + 3.dp.toPx(), gateTextPaint)
                                }
                            }
                        }
                    }
                }
            }
            if (activeTab == CircuitViewTab.OPTIMIZED_IR) {
                Text(
                    text = "Pass rewrite: Depth ${optReport.baseline.depth} → ${optReport.searchBest.depth} · Ops ${optReport.baseline.totalOps} → ${optReport.searchBest.totalOps} · Fitness ${"%.2f".format(Locale.US, optReport.baseline.fitness)} → ${"%.2f".format(Locale.US, optReport.searchBest.fitness)} (merkle:${optReport.merklePrefix}…)",
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    color = HorusPalette.VerifiedGreen,
                )
            }
        }
    }
}

@Composable
private fun HardwareCouplingTopologyCanvas(circuit: HorusQuantumEngine.ParsedCircuit) {
    val activeQubits = circuit.numQubits.coerceIn(2, 13)
    val hasToffoliOrSkip = circuit.ops.any {
        it.kind == HorusQuantumEngine.GateKind.CCX ||
            (it.targets.size >= 2 && kotlin.math.abs(it.targets[0] - it.targets[1]) > 1)
    }

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .aspectRatio(2f)
                .heightIn(min = 130.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(HorusPalette.BgCode)
                .semantics { contentDescription = "IBM Heron r2 Heavy-Hex versus QCCD All-to-All coupling topology" },
        ) {
            val midX = size.width * 0.52f
            drawLine(HorusPalette.BorderSubtle, Offset(midX, 12.dp.toPx()), Offset(midX, size.height - 12.dp.toPx()), strokeWidth = 1.dp.toPx())

            val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
                color = android.graphics.Color.parseColor("#EAF0F7")
                textSize = 10.dp.toPx()
                typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            }
            drawContext.canvas.nativeCanvas.drawText("IBM Heron r2 (Heavy-Hex)", 12.dp.toPx(), 18.dp.toPx(), titlePaint)
            drawContext.canvas.nativeCanvas.drawText("QCCD Trapped-Ion (All-to-All)", midX + 12.dp.toPx(), 18.dp.toPx(), titlePaint)

            // Left pane: 12-node Heavy-Hex cell patch (2 rows x 5 cols + 2 bridge nodes)
            val hhLeft = 22.dp.toPx()
            val hhSpanX = ((midX - 44.dp.toPx()) / 4f).coerceAtLeast(18.dp.toPx())
            val rowTopY = 58.dp.toPx()
            val rowBotY = 142.dp.toPx()
            val bridgeMidY = (rowTopY + rowBotY) * 0.5f

            val hhNodes = mutableListOf<Offset>()
            for (c in 0..4) hhNodes += Offset(hhLeft + c * hhSpanX, rowTopY) // 0..4
            hhNodes += Offset(hhLeft + 0 * hhSpanX, bridgeMidY)             // 5 (bridge)
            hhNodes += Offset(hhLeft + 2 * hhSpanX, bridgeMidY)             // 6 (bridge)
            hhNodes += Offset(hhLeft + 4 * hhSpanX, bridgeMidY)             // 7 (bridge)
            for (c in 0..4) hhNodes += Offset(hhLeft + c * hhSpanX, rowBotY) // 8..12

            val hhEdges = listOf(
                0 to 1, 1 to 2, 2 to 3, 3 to 4,
                8 to 9, 9 to 10, 10 to 11, 11 to 12,
                0 to 5, 5 to 8,
                2 to 6, 6 to 10,
                4 to 7, 7 to 12,
            )
            for ((u, v) in hhEdges) {
                val bothActive = u < activeQubits && v < activeQubits
                val edgeCol = when {
                    bothActive && hasToffoliOrSkip && (u in 5..7 || v in 5..7) -> HorusPalette.WarningAmber
                    bothActive -> HorusPalette.AccentCyan
                    else -> HorusPalette.BorderSubtle
                }
                drawLine(edgeCol, hhNodes[u], hhNodes[v], strokeWidth = if (bothActive) 2.4.dp.toPx() else 1.2.dp.toPx())
            }
            hhNodes.forEachIndexed { idx, pt ->
                val isMapped = idx < activeQubits
                val fill = if (isMapped) HorusPalette.AccentCyan else HorusPalette.BgElevated
                drawCircle(fill, radius = if (isMapped) 6.5.dp.toPx() else 4.5.dp.toPx(), center = pt)
            }

            // Right pane: QCCD All-to-All circular ion zone
            val qccdCenter = Offset(midX + (size.width - midX) * 0.5f, 102.dp.toPx())
            val ringR = min((size.width - midX) * 0.34f, 54.dp.toPx())
            val nIons = min(activeQubits, 8)
            val ionPts = (0 until nIons).map { i ->
                val ang = (2.0 * PI * i / nIons) - PI / 2.0
                Offset(qccdCenter.x + cos(ang).toFloat() * ringR, qccdCenter.y + sin(ang).toFloat() * ringR)
            }
            drawCircle(HorusPalette.BorderAccent.copy(alpha = 0.35f), radius = ringR + 10.dp.toPx(), center = qccdCenter, style = Stroke(1.2.dp.toPx()))
            // All-to-all entanglement chords
            for (i in 0 until nIons) {
                for (j in (i + 1) until nIons) {
                    drawLine(HorusPalette.VerifiedGreen.copy(alpha = 0.42f), ionPts[i], ionPts[j], strokeWidth = 1.4.dp.toPx())
                }
            }
            ionPts.forEach { pt ->
                drawCircle(HorusPalette.VerifiedGreen, radius = 6.dp.toPx(), center = pt)
            }
        }
        Text(
            text = if (hasToffoliOrSkip) {
                "Amber Heavy-Hex links indicate degree-3 bridge SWAP routing required for non-local 2Q / Toffoli triangles; QCCD executes direct all-to-all chords (0 SWAPs)."
            } else {
                "Linear nearest-neighbor chain embeds onto Heavy-Hex degree-2/3 rails with 0 SWAP overhead."
            },
            fontSize = 11.5.sp,
            color = HorusPalette.TextSecondary,
        )
    }
}

private fun DrawScope.drawBlochSphere3d(
    state: HorusQuantumEngine.QubitBlochState,
    azimuthDeg: Float,
    elevationDeg: Float,
) {
    val center = Offset(size.width * 0.5f, size.height * 0.5f)
    val radius = min(size.width, size.height) * 0.38f
    val dash = PathEffect.dashPathEffect(floatArrayOf(7f, 5f), 0f)
    val az = (azimuthDeg / 180.0) * PI
    val el = (elevationDeg / 180.0) * PI

    fun project3d(x: Double, y: Double, z: Double): Offset {
        // Rotate around Z by az, then tilt by el
        val x1 = -x * sin(az) + y * cos(az)
        val y1 = x * cos(az) + y * sin(az)
        val screenX = x1
        val screenY = -z * cos(el) + y1 * sin(el)
        return Offset(center.x + (screenX * radius).toFloat(), center.y + (screenY * radius).toFloat())
    }

    drawCircle(HorusPalette.BorderAccent, radius = radius, center = center, style = Stroke(1.7.dp.toPx()))
    val eqTilt = abs(sin(el)).toFloat().coerceIn(0.18f, 0.85f)
    drawOval(
        color = HorusPalette.BorderSubtle,
        topLeft = Offset(center.x - radius, center.y - radius * eqTilt),
        size = Size(radius * 2f, radius * 2f * eqTilt),
        style = Stroke(1.1.dp.toPx(), pathEffect = dash),
    )

    // X, Y, Z basis axes
    drawLine(HorusPalette.TextMuted.copy(alpha = 0.4f), project3d(0.0, 0.0, -1.0), project3d(0.0, 0.0, 1.0), strokeWidth = 1.dp.toPx())
    drawLine(HorusPalette.TextMuted.copy(alpha = 0.3f), project3d(-1.0, 0.0, 0.0), project3d(1.0, 0.0, 0.0), strokeWidth = 1.dp.toPx(), pathEffect = dash)
    drawLine(HorusPalette.TextMuted.copy(alpha = 0.3f), project3d(0.0, -1.0, 0.0), project3d(0.0, 1.0, 0.0), strokeWidth = 1.dp.toPx(), pathEffect = dash)

    val tip = project3d(state.rx, state.ry, state.rz)
    drawLine(HorusPalette.AccentCyan, center, tip, strokeWidth = 3.dp.toPx())
    drawCircle(
        color = if (state.purity > 0.98) HorusPalette.VerifiedGreen else HorusPalette.ResearchViolet,
        radius = 5.5.dp.toPx(),
        center = tip,
    )
    drawCircle(HorusPalette.TextPrimary, radius = 2.5.dp.toPx(), center = center)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun BlochSphereVisualizerCard(blochStates: List<HorusQuantumEngine.QubitBlochState>) {
    if (blochStates.isEmpty()) return
    var showAllGrid by rememberSaveable { mutableIntStateOf(0) } // 0 = Interactive 3D Orbit, 1 = Multi-Wire 3D Array
    var selectedWire by rememberSaveable(blochStates.size) { mutableIntStateOf(0) }
    var azimuthDeg by rememberSaveable { mutableFloatStateOf(32f) }
    var elevationDeg by rememberSaveable { mutableFloatStateOf(22f) }
    val safeIndex = selectedWire.coerceIn(0, blochStates.lastIndex)
    val state = blochStates[safeIndex]

    SectionCard(
        title = "3D Reduced Bloch Sphere & Multi-Wire Array",
        subtitle = "Exact partial trace Tr_env(|ψ⟩⟨ψ|) · ${blochStates.size} active wires",
        badge = if (showAllGrid == 1) "${blochStates.size}Q ARRAY" else "Purity ${"%.3f".format(Locale.US, state.purity)}",
        badgeColor = if (state.purity > 0.98) HorusPalette.VerifiedGreen else HorusPalette.ResearchViolet,
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = showAllGrid == 0,
                onClick = { showAllGrid = 0 },
                label = { Text("Interactive 3D Orbit", fontSize = 11.5.sp) },
            )
            FilterChip(
                selected = showAllGrid == 1,
                onClick = { showAllGrid = 1 },
                label = { Text("All-Qubit 3D Array (${blochStates.size}Q)", fontSize = 11.5.sp) },
                modifier = Modifier.testTag("bloch_all_array_chip"),
            )
        }

        if (showAllGrid == 1) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                for (b in blochStates.take(8)) {
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = HorusPalette.BgCode,
                        border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                        modifier = Modifier.width(102.dp),
                    ) {
                        Column(
                            modifier = Modifier.padding(8.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Text("q[${b.qubitIndex}]", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, fontSize = 11.sp, color = HorusPalette.AccentCyan)
                            Canvas(Modifier.size(72.dp)) {
                                drawBlochSphere3d(b, azimuthDeg, elevationDeg)
                            }
                            Text("⟨Z⟩=${"%+.2f".format(Locale.US, b.rz)}", fontFamily = FontFamily.Monospace, fontSize = 10.sp, color = HorusPalette.TextSecondary)
                        }
                    }
                }
            }
        } else {
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                blochStates.forEachIndexed { idx, b ->
                    FilterChip(
                        selected = idx == safeIndex,
                        onClick = { selectedWire = idx },
                        label = { Text("q[${b.qubitIndex}]", fontFamily = FontFamily.Monospace, fontSize = 11.5.sp) },
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Canvas(
                    modifier = Modifier
                        .size(152.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(HorusPalette.BgCode)
                        .semantics { contentDescription = "3D Bloch sphere projection for qubit ${state.qubitIndex}" },
                ) {
                    drawBlochSphere3d(state, azimuthDeg, elevationDeg)
                }

                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    BlochAxisBar("⟨X⟩", state.rx, HorusPalette.AccentCyan)
                    BlochAxisBar("⟨Y⟩", state.ry, HorusPalette.ResearchViolet)
                    BlochAxisBar("⟨Z⟩", state.rz, HorusPalette.VerifiedGreen)
                    Text(
                        text = "P(|1⟩) = ${"%.3f".format(Locale.US, state.p1)} · " +
                            if (state.purity < 0.55) "Maximally entangled" else if (state.purity > 0.99) "Pure state" else "Mixed / entangled",
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        color = HorusPalette.TextSecondary,
                    )
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Azimuth ${azimuthDeg.toInt()}°", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                Slider(value = azimuthDeg, onValueChange = { azimuthDeg = it }, valueRange = 0f..180f, modifier = Modifier.weight(1f))
                Text("Tilt ${elevationDeg.toInt()}°", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                Slider(value = elevationDeg, onValueChange = { elevationDeg = it }, valueRange = 5f..70f, modifier = Modifier.weight(1f))
            }
        }
    }
}

@Composable
private fun BlochAxisBar(axis: String, value: Double, color: Color) {
    val norm = ((value + 1.0) * 0.5).coerceIn(0.0, 1.0).toFloat()
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(axis, fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
            Text("%+.3f".format(Locale.US, value), fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = color, fontWeight = FontWeight.SemiBold)
        }
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(7.dp)
                .clip(RoundedCornerShape(99.dp))
                .background(HorusPalette.BgElevated),
        ) {
            Box(Modifier.fillMaxWidth(norm).fillMaxHeight().background(color))
        }
    }
}

@Composable
fun RoutingAndReceiptCard(result: HorusQuantumEngine.QuantumSimulationResult) {
    val context = LocalContext.current
    val rcpt = result.receipt

    SectionCard(
        title = "Evidence Receipt (RFC 8785 JCS)",
        subtitle = "${rcpt.engine} · ${rcpt.scientificValidity}",
        badge = rcpt.evidenceClass,
        badgeColor = HorusPalette.ResearchViolet,
    ) {
        Surface(
            shape = RoundedCornerShape(10.dp),
            color = HorusPalette.BgCode,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text("receipt_id:     ${rcpt.receiptId}", fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = HorusPalette.AccentCyan)
                Text("source_sha256:  ${rcpt.sourceSha256.take(28)}…", fontFamily = FontFamily.Monospace, fontSize = 10.5.sp, color = HorusPalette.TextMuted)
                Text("qasm_sha256:    ${rcpt.qasmSha256.take(28)}…", fontFamily = FontFamily.Monospace, fontSize = 10.5.sp, color = HorusPalette.TextMuted)
                Text("receipt_sha256: ${rcpt.receiptSha256.take(28)}…", fontFamily = FontFamily.Monospace, fontSize = 10.5.sp, color = HorusPalette.VerifiedGreen)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextButton(onClick = { copyToClipboard(context, "OpenQASM 3.0", result.circuit.openQasm3) }) {
                Text("Copy OpenQASM 3.0", fontSize = 11.5.sp)
            }
            Spacer(Modifier.weight(1f))
            TextButton(onClick = { copyToClipboard(context, "OSIRIS Receipt SHA-256", rcpt.receiptSha256) }) {
                Text("Copy Receipt SHA", fontSize = 11.5.sp)
            }
        }
    }
}
