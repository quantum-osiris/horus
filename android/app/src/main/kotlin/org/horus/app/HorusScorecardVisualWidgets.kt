package org.horus.app

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.util.Locale

data class ScorecardGateProgressSummary(
    val passedGates: Int,
    val totalGates: Int,
    val ratio: Float,
)

fun computeMandatoryGateProgress(gates: ScorecardReleaseGates): ScorecardGateProgressSummary {
    val flags = listOf(
        gates.functionalPassed,
        gates.performancePassed,
        gates.securityPassed,
        gates.scientificIntegrityPassed,
        gates.regressionPassed,
        gates.recoveryPassed,
        gates.provenanceComplete,
        gates.documentationUpdated,
        gates.rollbackVerified,
        gates.deploymentApproved,
    )
    val passed = flags.count { it }
    val total = flags.size
    val cleanFindings = gates.criticalFindingsCount == 0 && gates.unauthorizedActionsCount == 0
    val effectivePassed = if (cleanFindings) passed else (passed - 1).coerceAtLeast(0)
    return ScorecardGateProgressSummary(
        passedGates = effectivePassed,
        totalGates = total,
        ratio = (effectivePassed.toFloat() / total.toFloat()).coerceIn(0f, 1f),
    )
}

/**
 * Quantum Obsidian Visual Scorecard Telemetry Card:
 * - Animated Radial Arc Weighted Score Gauge (0-100 or N/T)
 * - Mandatory Release Gate Progress Bar (X/10 Gates + Zero-Findings Guard)
 * - Stacked Category Weight Share Bar with 15% Safety Floor Indicators
 */
@Composable
fun HorusScorecardRadialGaugeAndTelemetryCard(
    categories: List<ScorecardCategoryConfig>,
    gates: ScorecardReleaseGates,
    eval: ScorecardEvaluationResult,
    isFrozen: Boolean,
    modifier: Modifier = Modifier,
) {
    val scoreFloat = (eval.weightedScore?.toFloat() ?: 0f).coerceIn(0f, 100f)
    val animatedScore by animateFloatAsState(
        targetValue = scoreFloat,
        animationSpec = tween(durationMillis = 280, easing = FastOutSlowInEasing),
        label = "scorecard_radial_arc_anim",
    )
    val gateSummary = computeMandatoryGateProgress(gates)
    val animatedGateRatio by animateFloatAsState(
        targetValue = gateSummary.ratio,
        animationSpec = tween(durationMillis = 260, easing = FastOutSlowInEasing),
        label = "scorecard_gate_progress_anim",
    )

    val verdictAccent = when (eval.releaseDecision) {
        "READY_FOR_RELEASE" -> HorusPalette.VerifiedGreen
        "CONDITIONAL_REVIEW" -> HorusPalette.WarningAmber
        else -> if (eval.weightedScore == null) HorusPalette.AccentCyan else HorusPalette.ErrorRose
    }

    Surface(
        shape = RoundedCornerShape(16.dp),
        color = HorusPalette.BgCard,
        border = BorderStroke(1.dp, verdictAccent.copy(alpha = 0.45f)),
        modifier = modifier.fillMaxWidth().testTag("scorecard_visual_gauge_card"),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                // 1. Custom Compose Canvas Radial Arc Quality Gauge
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier.size(108.dp),
                ) {
                    Canvas(Modifier.fillMaxSize()) {
                        val strokePx = 10.dp.toPx()
                        val inset = strokePx / 2f + 4.dp.toPx()
                        val arcSize = Size(size.width - inset * 2f, size.height - inset * 2f)
                        val topLeft = Offset(inset, inset)

                        // Track arc (240 degrees)
                        drawArc(
                            color = HorusPalette.BgInteractive,
                            startAngle = 150f,
                            sweepAngle = 240f,
                            useCenter = false,
                            topLeft = topLeft,
                            size = arcSize,
                            style = Stroke(width = strokePx, cap = StrokeCap.Round),
                        )

                        // 85% release threshold tick mark
                        drawArc(
                            color = HorusPalette.VerifiedGreen.copy(alpha = 0.45f),
                            startAngle = 150f + (240f * 0.85f) - 1.5f,
                            sweepAngle = 3f,
                            useCenter = false,
                            topLeft = topLeft,
                            size = arcSize,
                            style = Stroke(width = strokePx + 4.dp.toPx(), cap = StrokeCap.Butt),
                        )

                        // Live animated score sweep
                        if (eval.weightedScore != null && animatedScore > 0.5f) {
                            drawArc(
                                brush = Brush.sweepGradient(
                                    listOf(
                                        HorusPalette.AccentCyan,
                                        verdictAccent,
                                        HorusPalette.VerifiedGreen,
                                    )
                                ),
                                startAngle = 150f,
                                sweepAngle = 240f * (animatedScore / 100f),
                                useCenter = false,
                                topLeft = topLeft,
                                size = arcSize,
                                style = Stroke(width = strokePx, cap = StrokeCap.Round),
                            )
                        }
                    }

                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(
                            text = eval.weightedScore?.let { String.format(Locale.US, "%.1f", it) } ?: "N/T",
                            fontFamily = HorusFonts.Display,
                            fontWeight = FontWeight.Bold,
                            fontSize = 21.sp,
                            color = verdictAccent,
                        )
                        Text(
                            text = eval.qualityRating,
                            fontFamily = HorusFonts.Mono,
                            fontSize = 9.sp,
                            color = HorusPalette.TextMuted,
                        )
                    }
                }

                // 2. Right Telemetry Column: Gate Progress Bar & Integrity Summary
                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(7.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = eval.qualityAdvisory,
                            fontFamily = HorusFonts.Display,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 14.sp,
                            color = HorusPalette.TextPrimary,
                            modifier = Modifier.weight(1f),
                        )
                        StatusBadge(
                            text = if (isFrozen) "SHA LOCKED" else "DRAFT",
                            color = if (isFrozen) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
                        )
                    }

                    // Mandatory Release Gate Progress Bar
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "Mandatory Release Gates",
                            fontFamily = HorusFonts.Body,
                            fontSize = 11.5.sp,
                            color = HorusPalette.TextSecondary,
                            modifier = Modifier.weight(1f),
                        )
                        Text(
                            text = "${gateSummary.passedGates}/${gateSummary.totalGates}",
                            fontFamily = HorusFonts.Mono,
                            fontWeight = FontWeight.Bold,
                            fontSize = 11.5.sp,
                            color = if (eval.mandatoryGatesPassed) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
                        )
                    }
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(8.dp)
                            .clip(RoundedCornerShape(99.dp))
                            .background(HorusPalette.BgInteractive)
                            .testTag("scorecard_gate_progress_bar"),
                    ) {
                        Box(
                            modifier = Modifier
                                .fillMaxHeight()
                                .fillMaxWidth(animatedGateRatio)
                                .clip(RoundedCornerShape(99.dp))
                                .background(
                                    Brush.horizontalGradient(
                                        listOf(
                                            HorusPalette.AccentCyan,
                                            if (eval.mandatoryGatesPassed) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
                                        )
                                    )
                                ),
                        )
                    }

                    val testedCount = categories.count { it.applicable && it.score != null }
                    val activeCount = categories.count { it.applicable }
                    Text(
                        text = "Tested categories: $testedCount/$activeCount • Floors ≥15% (Func & Sec)",
                        fontFamily = HorusFonts.Mono,
                        fontSize = 10.5.sp,
                        color = HorusPalette.TextMuted,
                    )
                }
            }

            // 3. Stacked Effective Weight Allocation Bar across active categories
            val activeCats = categories.filter { (eval.effectiveWeights[it.key] ?: 0.0) > 0.0 }
            if (activeCats.isNotEmpty()) {
                val paletteCycle = listOf(
                    HorusPalette.AccentCyan,
                    HorusPalette.VerifiedGreen,
                    HorusPalette.ResearchViolet,
                    HorusPalette.WarningAmber,
                    Color(0xFF60A5FA),
                    Color(0xFFF472B6),
                    Color(0xFF2DD4BF),
                    Color(0xFFA3E635),
                )
                Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(7.dp)
                            .clip(RoundedCornerShape(99.dp))
                            .background(HorusPalette.BgInteractive),
                        horizontalArrangement = Arrangement.spacedBy(1.5.dp),
                    ) {
                        activeCats.forEachIndexed { idx, cat ->
                            val share = ((eval.effectiveWeights[cat.key] ?: 0.0) / 100.0).toFloat().coerceAtLeast(0.02f)
                            val c = paletteCycle[idx % paletteCycle.size]
                            Box(
                                Modifier
                                    .weight(share)
                                    .fillMaxHeight()
                                    .background(if (cat.score != null) c else c.copy(alpha = 0.35f)),
                            )
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        activeCats.take(4).forEachIndexed { idx, cat ->
                            val c = paletteCycle[idx % paletteCycle.size]
                            val eff = eval.effectiveWeights[cat.key] ?: 0.0
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                Box(Modifier.size(6.dp).clip(CircleShape).background(c))
                                Text(
                                    text = "${cat.label.substringBefore(' ')} ${eff.toInt()}%",
                                    fontFamily = HorusFonts.Mono,
                                    fontSize = 10.sp,
                                    color = HorusPalette.TextSecondary,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
