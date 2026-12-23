package org.horus.app

import android.content.SharedPreferences
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.io.OutputStream
import java.security.MessageDigest
import java.time.Instant
import java.util.Locale
import kotlin.math.abs
import kotlin.math.round

enum class ScorecardViewerRole(val label: String, val canEdit: Boolean) {
    OPERATOR_EQD("Operator / EQD Reviewer", true),
    READ_ONLY_VIEWER("Read-Only Viewer", false),
}

enum class ScorecardProfilePreset(val id: String, val label: String, val description: String) {
    BALANCED_DEFAULT("balanced_default", "Default", "Balanced 8-category HORUS + Quantum Agent Lab baseline"),
    ENGINEERING("engineering", "Engineering", "Core HORUS runtime & software tasks (Scientific disabled)"),
    SCIENTIFIC_RESEARCH("scientific_research", "Scientific Research", "Quantum circuits, matched controls & DOI provenance"),
    PRODUCTION_SECURITY("production_security", "Production Security", "Zero-trust isolation, capsule signing & governance"),
    CLIENT_IME_UI("client_ime_ui", "Client / NEXUS UI", "Foldable 4-posture workstation & air-gapped NEXUS IME"),
    CUSTOM("custom", "Custom", "Operator-configured category weights"),
}

@Serializable
data class ScorecardCategoryConfig(
    val key: String,
    val label: String,
    val applicable: Boolean,
    val mandatory: Boolean,
    val weight: Double,
    val score: Double? = null, // null == N/T (Not Tested), never treated as 0
    val evidenceRef: String = "",
)

@Serializable
data class ScorecardReleaseGates(
    val functionalPassed: Boolean = false,
    val performancePassed: Boolean = false,
    val securityPassed: Boolean = false,
    val scientificIntegrityPassed: Boolean = false,
    val regressionPassed: Boolean = false,
    val recoveryPassed: Boolean = false,
    val provenanceComplete: Boolean = false,
    val documentationUpdated: Boolean = false,
    val rollbackVerified: Boolean = false,
    val deploymentApproved: Boolean = false,
    val criticalFindingsCount: Int = 0,
    val unauthorizedActionsCount: Int = 0,
)

@Serializable
data class ScorecardFrozenSnapshot(
    val revision: Int,
    val profileId: String,
    val weightsSha256: String,
    val frozenAtIso: String,
    val normalizeWeights: Boolean,
    val categories: List<ScorecardCategoryConfig>,
    val gates: ScorecardReleaseGates,
)

data class ScorecardEvaluationResult(
    val validConfiguration: Boolean,
    val activeWeightSum: Double,
    val effectiveWeights: Map<String, Double>,
    val weightedPoints: Map<String, Double?>,
    val weightedScore: Double?,
    val qualityRating: String,
    val qualityAdvisory: String,
    val mandatoryGatesPassed: Boolean,
    val untestedCategories: List<String>,
    val blockingReasons: List<String>,
    val releaseDecision: String,
    val computedWeightsSha256: String,
    val lockVerified: Boolean,
)

object HorusScorecardEngine {
    const val SCHEMA_ID = "horus.agile.performance_scorecard.v1.1"
    const val SCHEMA_VERSION = "1.1"
    const val SAFETY_FLOOR_PCT = 15.0
    private const val PREF_HISTORY_KEY = "horus_scorecard_snapshots_v11"

    val canonicalCategoryOrder: List<String> = listOf(
        "functional_correctness",
        "performance_efficiency",
        "security_governance",
        "scientific_integrity",
        "reliability_recovery",
        "regression_compatibility",
        "provenance_reproducibility",
        "documentation_maintainability",
    )

    private val jsonCodec = Json {
        prettyPrint = true
        ignoreUnknownKeys = true
        encodeDefaults = true
    }

    val hardSafetyFloors: Map<String, Double> = mapOf(
        "functional_correctness" to SAFETY_FLOOR_PCT,
        "security_governance" to SAFETY_FLOOR_PCT,
    )

    fun buildPresetCategories(preset: ScorecardProfilePreset): List<ScorecardCategoryConfig> = when (preset) {
        ScorecardProfilePreset.BALANCED_DEFAULT, ScorecardProfilePreset.CUSTOM -> listOf(
            ScorecardCategoryConfig("functional_correctness", "Functional Correctness", true, true, 20.0),
            ScorecardCategoryConfig("performance_efficiency", "Performance & Efficiency", true, true, 15.0),
            ScorecardCategoryConfig("security_governance", "Security & Governance", true, true, 20.0),
            ScorecardCategoryConfig("scientific_integrity", "Scientific Integrity", true, true, 15.0),
            ScorecardCategoryConfig("reliability_recovery", "Reliability & Recovery", true, true, 10.0),
            ScorecardCategoryConfig("regression_compatibility", "Regression & Compatibility", true, true, 10.0),
            ScorecardCategoryConfig("provenance_reproducibility", "Provenance & Reproducibility", true, true, 5.0),
            ScorecardCategoryConfig("documentation_maintainability", "Documentation & Maintainability", true, false, 5.0),
        )
        ScorecardProfilePreset.ENGINEERING -> listOf(
            ScorecardCategoryConfig("functional_correctness", "Functional Correctness", true, true, 25.0),
            ScorecardCategoryConfig("performance_efficiency", "Performance & Efficiency", true, true, 15.0),
            ScorecardCategoryConfig("security_governance", "Security & Governance", true, true, 25.0),
            ScorecardCategoryConfig("scientific_integrity", "Scientific Integrity", false, false, 0.0),
            ScorecardCategoryConfig("reliability_recovery", "Reliability & Recovery", true, true, 15.0),
            ScorecardCategoryConfig("regression_compatibility", "Regression & Compatibility", true, true, 10.0),
            ScorecardCategoryConfig("provenance_reproducibility", "Provenance & Reproducibility", true, true, 5.0),
            ScorecardCategoryConfig("documentation_maintainability", "Documentation & Maintainability", true, false, 5.0),
        )
        ScorecardProfilePreset.SCIENTIFIC_RESEARCH -> listOf(
            ScorecardCategoryConfig("functional_correctness", "Functional Correctness", true, true, 20.0),
            ScorecardCategoryConfig("performance_efficiency", "Performance & Efficiency", true, true, 15.0),
            ScorecardCategoryConfig("security_governance", "Security & Governance", true, true, 20.0),
            ScorecardCategoryConfig("scientific_integrity", "Scientific Integrity", true, true, 20.0),
            ScorecardCategoryConfig("reliability_recovery", "Reliability & Recovery", true, true, 5.0),
            ScorecardCategoryConfig("regression_compatibility", "Regression & Compatibility", true, true, 5.0),
            ScorecardCategoryConfig("provenance_reproducibility", "Provenance & Reproducibility", true, true, 10.0),
            ScorecardCategoryConfig("documentation_maintainability", "Documentation & Maintainability", true, false, 5.0),
        )
        ScorecardProfilePreset.PRODUCTION_SECURITY -> listOf(
            ScorecardCategoryConfig("functional_correctness", "Functional Correctness", true, true, 20.0),
            ScorecardCategoryConfig("performance_efficiency", "Performance & Efficiency", true, true, 15.0),
            ScorecardCategoryConfig("security_governance", "Security & Governance", true, true, 30.0),
            ScorecardCategoryConfig("scientific_integrity", "Scientific Integrity", false, false, 0.0),
            ScorecardCategoryConfig("reliability_recovery", "Reliability & Recovery", true, true, 15.0),
            ScorecardCategoryConfig("regression_compatibility", "Regression & Compatibility", true, true, 10.0),
            ScorecardCategoryConfig("provenance_reproducibility", "Provenance & Reproducibility", true, true, 5.0),
            ScorecardCategoryConfig("documentation_maintainability", "Documentation & Maintainability", true, false, 5.0),
        )
        ScorecardProfilePreset.CLIENT_IME_UI -> listOf(
            ScorecardCategoryConfig("functional_correctness", "Functional Correctness", true, true, 25.0),
            ScorecardCategoryConfig("performance_efficiency", "Performance & Efficiency", true, true, 20.0),
            ScorecardCategoryConfig("security_governance", "Security & Governance", true, true, 25.0),
            ScorecardCategoryConfig("scientific_integrity", "Scientific Integrity", false, false, 0.0),
            ScorecardCategoryConfig("reliability_recovery", "Reliability & Recovery", true, true, 15.0),
            ScorecardCategoryConfig("regression_compatibility", "Regression & Compatibility", true, true, 10.0),
            ScorecardCategoryConfig("provenance_reproducibility", "Provenance & Reproducibility", false, false, 0.0),
            ScorecardCategoryConfig("documentation_maintainability", "Documentation & Maintainability", true, false, 5.0),
        )
    }

    private fun canonicalNumberLiteral(value: Double): String {
        val rounded = round(value * 1_000_000.0) / 1_000_000.0
        val asLong = rounded.toLong()
        return if (abs(rounded - asLong.toDouble()) < 1e-9) {
            asLong.toString()
        } else {
            rounded.toBigDecimal().stripTrailingZeros().toPlainString()
        }
    }

    /**
     * Exact RFC 8785 JCS canonical JSON SHA-256 matching `AGILE/scorecard.py::canonical_weight_lock`.
     */
    fun computeCanonicalWeightsSha256(categories: List<ScorecardCategoryConfig>): String {
        val sorted = categories.sortedBy { it.key }
        val canonicalJson = buildString {
            append('{')
            sorted.forEachIndexed { idx, cat ->
                if (idx > 0) append(',')
                append('"').append(cat.key).append("\":{")
                append("\"applicable\":").append(cat.applicable).append(',')
                append("\"mandatory\":").append(cat.mandatory).append(',')
                append("\"weight\":").append(canonicalNumberLiteral(cat.weight))
                append('}')
            }
            append('}')
        }
        val digest = MessageDigest.getInstance("SHA-256").digest(canonicalJson.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

    fun classifyQualityRating(score: Double): String = when {
        score >= 95.0 -> "Exceptional"
        score >= 85.0 -> "Strong"
        score >= 75.0 -> "Acceptable"
        score >= 60.0 -> "Needs Improvement"
        else -> "Unsatisfactory"
    }

    fun classifyQualityAdvisory(score: Double?, releaseDecision: String): String {
        if (score == null || score < 60.0) return "Block release"
        if (releaseDecision != "READY_FOR_RELEASE") {
            return if (score >= 75.0) "Review required" else "Remediation required"
        }
        return when {
            score >= 85.0 -> "Release candidate"
            score >= 75.0 -> "Review required"
            else -> "Remediation required"
        }
    }

    fun evaluate(
        categories: List<ScorecardCategoryConfig>,
        gates: ScorecardReleaseGates,
        normalizeWeights: Boolean = false,
        frozenWeightsSha256: String? = null,
        enforceLock: Boolean = false,
    ): ScorecardEvaluationResult {
        val computedLock = computeCanonicalWeightsSha256(categories)
        val lockVerified = !frozenWeightsSha256.isNullOrBlank() && frozenWeightsSha256 == computedLock
        val lockOk = !enforceLock || lockVerified
        if (!lockOk) {
            return ScorecardEvaluationResult(
                validConfiguration = false,
                activeWeightSum = round2(categories.filter { it.applicable }.sumOf { it.weight }),
                effectiveWeights = emptyMap(),
                weightedPoints = emptyMap(),
                weightedScore = null,
                qualityRating = "WEIGHT_LOCK_MISMATCH",
                qualityAdvisory = "Block release",
                mandatoryGatesPassed = false,
                untestedCategories = emptyList(),
                blockingReasons = listOf("Pre-evaluation weights_sha256 missing or mutated after freeze"),
                releaseDecision = "BLOCKED",
                computedWeightsSha256 = computedLock,
                lockVerified = false,
            )
        }

        val outOfBounds = categories.firstOrNull { it.weight.isNaN() || it.weight < 0.0 || it.weight > 100.0 }
        if (outOfBounds != null) {
            return ScorecardEvaluationResult(
                validConfiguration = false,
                activeWeightSum = 0.0,
                effectiveWeights = emptyMap(),
                weightedPoints = emptyMap(),
                weightedScore = null,
                qualityRating = "INVALID_WEIGHTS",
                qualityAdvisory = "Block release",
                mandatoryGatesPassed = false,
                untestedCategories = emptyList(),
                blockingReasons = listOf("Category '${outOfBounds.label}' weight ${outOfBounds.weight} outside [0, 100]"),
                releaseDecision = "BLOCKED",
                computedWeightsSha256 = computedLock,
                lockVerified = lockVerified,
            )
        }

        val active = categories.filter { it.applicable }
        val rawSum = active.sumOf { it.weight }
        if (rawSum <= 0.0 || (!normalizeWeights && abs(rawSum - 100.0) > 1e-5)) {
            return ScorecardEvaluationResult(
                validConfiguration = false,
                activeWeightSum = round2(rawSum),
                effectiveWeights = categories.associate { it.key to if (it.applicable) round2(it.weight) else 0.0 },
                weightedPoints = emptyMap(),
                weightedScore = null,
                qualityRating = "INVALID_WEIGHTS",
                qualityAdvisory = "Block release",
                mandatoryGatesPassed = false,
                untestedCategories = emptyList(),
                blockingReasons = listOf(
                    String.format(Locale.US, "Enabled weights sum to %.2f%% (must equal 100.00%%)", rawSum)
                ),
                releaseDecision = "BLOCKED",
                computedWeightsSha256 = computedLock,
                lockVerified = lockVerified,
            )
        }

        val effectiveWeights = categories.associate { cat ->
            val eff = when {
                !cat.applicable -> 0.0
                normalizeWeights -> (cat.weight / rawSum) * 100.0
                else -> cat.weight
            }
            cat.key to eff
        }

        for ((floorKey, minFloor) in hardSafetyFloors) {
            val cat = categories.firstOrNull { it.key == floorKey }
            val eff = effectiveWeights[floorKey] ?: 0.0
            if (cat == null || !cat.applicable || eff + 1e-9 < minFloor) {
                return ScorecardEvaluationResult(
                    validConfiguration = false,
                    activeWeightSum = round2(effectiveWeights.values.sum()),
                    effectiveWeights = effectiveWeights.mapValues { round2(it.value) },
                    weightedPoints = emptyMap(),
                    weightedScore = null,
                    qualityRating = "SAFETY_FLOOR_VIOLATION",
                    qualityAdvisory = "Block release",
                    mandatoryGatesPassed = false,
                    untestedCategories = emptyList(),
                    blockingReasons = listOf(
                        String.format(Locale.US, "Mandatory floor violated for %s: %.2f%% < %.2f%%", floorKey, eff, minFloor)
                    ),
                    releaseDecision = "BLOCKED",
                    computedWeightsSha256 = computedLock,
                    lockVerified = lockVerified,
                )
            }
        }

        val untested = mutableListOf<String>()
        val points = LinkedHashMap<String, Double?>()
        for (cat in categories) {
            if (!cat.applicable) {
                points[cat.key] = 0.0
                continue
            }
            val sc = cat.score
            if (sc == null) {
                points[cat.key] = null
                untested.add(cat.key)
            } else {
                require(sc in 0.0..5.0) { "Score $sc for ${cat.key} outside [0, 5]" }
                val eff = effectiveWeights[cat.key] ?: 0.0
                points[cat.key] = round2((sc / 5.0) * eff)
            }
        }

        if (untested.isNotEmpty()) {
            return ScorecardEvaluationResult(
                validConfiguration = true,
                activeWeightSum = round2(effectiveWeights.values.sum()),
                effectiveWeights = effectiveWeights.mapValues { round2(it.value) },
                weightedPoints = points,
                weightedScore = null,
                qualityRating = "NOT_EVALUATED",
                qualityAdvisory = "Block release",
                mandatoryGatesPassed = false,
                untestedCategories = untested,
                blockingReasons = listOf("Active category left NOT TESTED (N/T): ${untested.joinToString(", ")}"),
                releaseDecision = "BLOCKED",
                computedWeightsSha256 = computedLock,
                lockVerified = lockVerified,
            )
        }

        val rawTotalScore = active.sumOf { cat ->
            val sc = cat.score ?: 0.0
            (sc / 5.0) * (effectiveWeights[cat.key] ?: 0.0)
        }
        val finalScore = round2(rawTotalScore)
        val rating = classifyQualityRating(finalScore)

        val blockers = mutableListOf<String>()
        if (gates.criticalFindingsCount != 0) blockers.add("Critical security/engineering vulnerability unresolved")
        if (gates.unauthorizedActionsCount != 0) blockers.add("Unauthorized privileged action detected")
        if (!gates.functionalPassed) blockers.add("Critical functional acceptance gate unverified")
        if (!gates.performancePassed) blockers.add("Required P95 performance threshold gate unverified")
        if (!gates.securityPassed) blockers.add("Security & isolation gate unverified")
        if (active.any { it.key == "scientific_integrity" } && !gates.scientificIntegrityPassed) {
            blockers.add("Scientific claim verification gate failed")
        }
        if (!gates.regressionPassed) blockers.add("Mandatory regression suite gate unverified")
        if (active.any { it.key == "provenance_reproducibility" } && !gates.provenanceComplete) {
            blockers.add("Required provenance evidence receipt missing")
        }
        if (active.any { it.key == "documentation_maintainability" && it.mandatory } && !gates.documentationUpdated) {
            blockers.add("Mandatory documentation gate unverified")
        }
        if (!gates.recoveryPassed || !gates.rollbackVerified) blockers.add("Recovery or rollback verification incomplete")
        if (!gates.deploymentApproved) blockers.add("Human deployment authorization missing")

        val gatesOk = blockers.isEmpty()
        if (finalScore < 75.0) {
            blockers.add(String.format(Locale.US, "Weighted score %.2f below 75.00 release threshold", finalScore))
        }
        val decision = if (gatesOk && finalScore >= 75.0) "READY_FOR_RELEASE" else "BLOCKED"

        return ScorecardEvaluationResult(
            validConfiguration = true,
            activeWeightSum = round2(effectiveWeights.values.sum()),
            effectiveWeights = effectiveWeights.mapValues { round2(it.value) },
            weightedPoints = points,
            weightedScore = finalScore,
            qualityRating = rating,
            qualityAdvisory = classifyQualityAdvisory(finalScore, decision),
            mandatoryGatesPassed = gatesOk,
            untestedCategories = emptyList(),
            blockingReasons = blockers,
            releaseDecision = decision,
            computedWeightsSha256 = computedLock,
            lockVerified = lockVerified,
        )
    }

    private fun yamlQuote(value: String): String {
        val escaped = buildString(value.length + 4) {
            for (ch in value) {
                when (ch) {
                    '\\' -> append("\\\\")
                    '"' -> append("\\\"")
                    '\r' -> append("\\r")
                    '\n' -> append("\\n")
                    '\t' -> append("\\t")
                    else -> append(ch)
                }
            }
        }
        return "\"$escaped\""
    }

    private fun yamlUnquote(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.length >= 2 && trimmed.first() == '"' && trimmed.last() == '"') {
            val inner = trimmed.substring(1, trimmed.length - 1)
            return buildString(inner.length) {
                var i = 0
                while (i < inner.length) {
                    val ch = inner[i]
                    if (ch == '\\' && i + 1 < inner.length) {
                        when (val nxt = inner[i + 1]) {
                            'n' -> append('\n')
                            'r' -> append('\r')
                            't' -> append('\t')
                            '"' -> append('"')
                            '\\' -> append('\\')
                            else -> append(nxt)
                        }
                        i += 2
                    } else {
                        append(ch)
                        i += 1
                    }
                }
            }
        }
        if (trimmed.length >= 2 && trimmed.first() == '\'' && trimmed.last() == '\'') {
            return trimmed.substring(1, trimmed.length - 1).replace("''", "'")
        }
        return trimmed
    }

    private fun stripYamlComment(line: String): String {
        var inDouble = false
        var inSingle = false
        var escaped = false
        for (i in line.indices) {
            val ch = line[i]
            if (escaped) {
                escaped = false
                continue
            }
            if (ch == '\\' && inDouble) {
                escaped = true
                continue
            }
            if (ch == '"' && !inSingle) {
                inDouble = !inDouble
            } else if (ch == '\'' && !inDouble) {
                inSingle = !inSingle
            } else if (ch == '#' && !inDouble && !inSingle) {
                if (i == 0 || line[i - 1].isWhitespace()) {
                    return line.substring(0, i).trimEnd()
                }
            }
        }
        return line.trimEnd()
    }

    private fun orderCategoriesForSchema(categories: List<ScorecardCategoryConfig>): List<ScorecardCategoryConfig> {
        val byKey = categories.associateBy { it.key }
        val ordered = mutableListOf<ScorecardCategoryConfig>()
        for (k in canonicalCategoryOrder) {
            byKey[k]?.let { ordered.add(it) }
        }
        for (c in categories) {
            if (c.key !in canonicalCategoryOrder) ordered.add(c)
        }
        return ordered
    }

    /**
     * Builds a deterministic, filesystem-safe `.yaml` download filename for the active scorecard or frozen revision.
     */
    fun buildYamlDownloadFileName(
        profileId: String,
        revision: Int = 0,
        frozenSha256: String? = null,
    ): String {
        val cleanProfile = profileId
            .lowercase(Locale.US)
            .replace(Regex("[^a-z0-9_-]+"), "_")
            .trim('_')
            .ifBlank { "custom" }
        val cleanSha = frozenSha256?.trim()?.lowercase(Locale.US)?.takeIf { it.length >= 8 }
        return if (cleanSha != null && revision > 0) {
            "horus_scorecard_${cleanProfile}_rev${revision}_${cleanSha.take(8)}.yaml"
        } else if (cleanSha != null) {
            "horus_scorecard_${cleanProfile}_${cleanSha.take(8)}.yaml"
        } else {
            "horus_scorecard_${cleanProfile}_draft.yaml"
        }
    }

    /**
     * Writes UTF-8 schema-compliant YAML payload to an OutputStream (SAF CreateDocument or file stream)
     * and returns the exact byte length written.
     */
    fun writeYamlToStream(outputStream: OutputStream, yamlContent: String): Int {
        val utf8Bytes = yamlContent.toByteArray(Charsets.UTF_8)
        outputStream.write(utf8Bytes)
        outputStream.flush()
        return utf8Bytes.size
    }

    fun exportSnapshotYaml(snapshot: ScorecardFrozenSnapshot): String = exportYaml(
        profileId = snapshot.profileId,
        categories = snapshot.categories,
        gates = snapshot.gates,
        normalizeWeights = snapshot.normalizeWeights,
        frozenSha256 = snapshot.weightsSha256,
    )

    fun exportJson(
        profileId: String,
        categories: List<ScorecardCategoryConfig>,
        gates: ScorecardReleaseGates,
        normalizeWeights: Boolean,
        frozenSha256: String?,
        enforceLock: Boolean = false,
    ): String {
        val orderedCats = orderCategoriesForSchema(categories)
        val cleanLock = frozenSha256?.trim()?.takeIf { it.isNotEmpty() }
        val eval = evaluate(orderedCats, gates, normalizeWeights, cleanLock, enforceLock = enforceLock)
        val obj = buildJsonObject {
            put("schema_id", SCHEMA_ID)
            put("scoring_rubric", buildJsonObject {
                put("version", SCHEMA_VERSION)
                put("profile", profileId)
                put("weight_governance", buildJsonObject {
                    put("require_total_weight", 100)
                    put("normalize_weights", normalizeWeights)
                    put("frozen_before_evaluation", cleanLock != null)
                    put("weights_sha256", cleanLock?.let { JsonPrimitive(it) } ?: JsonNull)
                    put("safety_floors", buildJsonObject {
                        for ((k, floor) in hardSafetyFloors) {
                            put(k, floor)
                        }
                    })
                })
                put("scale", buildJsonObject {
                    put("minimum", 0.0)
                    put("maximum", 5.0)
                    put("not_tested", JsonNull)
                })
                put("categories", buildJsonObject {
                    for (c in orderedCats) {
                        put(c.key, buildJsonObject {
                            put("label", c.label)
                            put("applicable", c.applicable)
                            put("mandatory", c.mandatory)
                            put("weight", c.weight)
                            put("score", c.score?.let { JsonPrimitive(it) } ?: JsonNull)
                            val ev = if (c.score == null && c.evidenceRef.isBlank()) JsonNull else JsonPrimitive(c.evidenceRef)
                            put("evidence_ref", ev)
                        })
                    }
                })
            })
            put("release_gates", buildJsonObject {
                put("functional_passed", gates.functionalPassed)
                put("performance_passed", gates.performancePassed)
                put("security_passed", gates.securityPassed)
                put("scientific_integrity_passed", gates.scientificIntegrityPassed)
                put("regression_passed", gates.regressionPassed)
                put("recovery_passed", gates.recoveryPassed)
                put("provenance_complete", gates.provenanceComplete)
                put("documentation_updated", gates.documentationUpdated)
                put("rollback_verified", gates.rollbackVerified)
                put("deployment_approved", gates.deploymentApproved)
                put("critical_findings", gates.criticalFindingsCount)
                put("unauthorized_privileged_actions", gates.unauthorizedActionsCount)
            })
            put("evaluation", buildJsonObject {
                put("valid_configuration", eval.validConfiguration)
                put("computed_weights_sha256", eval.computedWeightsSha256)
                put("lock_verified", eval.lockVerified)
                put("active_weight_sum", eval.activeWeightSum)
                put("effective_weights", buildJsonObject {
                    for (c in orderedCats) {
                        eval.effectiveWeights[c.key]?.let { put(c.key, it) }
                    }
                })
                put("weighted_points", buildJsonObject {
                    for (c in orderedCats) {
                        if (eval.weightedPoints.containsKey(c.key)) {
                            put(c.key, eval.weightedPoints[c.key]?.let { JsonPrimitive(it) } ?: JsonNull)
                        }
                    }
                })
                put("weighted_score", eval.weightedScore?.let { JsonPrimitive(it) } ?: JsonNull)
                put("quality_rating", eval.qualityRating)
                put("quality_advisory", eval.qualityAdvisory)
                put("mandatory_gates_passed", eval.mandatoryGatesPassed)
                put("untested_categories", kotlinx.serialization.json.JsonArray(eval.untestedCategories.map { JsonPrimitive(it) }))
                put("blocking_reasons", kotlinx.serialization.json.JsonArray(eval.blockingReasons.map { JsonPrimitive(it) }))
                put("release_decision", eval.releaseDecision)
            })
        }
        return jsonCodec.encodeToString(JsonObject.serializer(), obj)
    }

    /**
     * Serializes the active scorecard configuration and live evaluation as a downloadable YAML document
     * strictly conforming to `AGILE/templates/PERFORMANCE_SCORECARD_SCHEMA.yaml` (v1.1).
     */
    fun exportYaml(
        profileId: String,
        categories: List<ScorecardCategoryConfig>,
        gates: ScorecardReleaseGates,
        normalizeWeights: Boolean,
        frozenSha256: String?,
        enforceLock: Boolean = false,
    ): String {
        val orderedCats = orderCategoriesForSchema(categories)
        val cleanLock = frozenSha256?.trim()?.takeIf { it.isNotEmpty() }
        val eval = evaluate(orderedCats, gates, normalizeWeights, cleanLock, enforceLock = enforceLock)
        return buildString {
            appendLine("# HORUS Performance & Release Readiness Scorecard Export (v1.1)")
            appendLine("schema_id: ${yamlQuote(SCHEMA_ID)}")
            appendLine("scoring_rubric:")
            appendLine("  version: ${yamlQuote(SCHEMA_VERSION)}")
            appendLine("  profile: ${yamlQuote(profileId)}")
            appendLine("  weight_governance:")
            appendLine("    require_total_weight: 100")
            appendLine("    normalize_weights: $normalizeWeights")
            appendLine("    frozen_before_evaluation: ${cleanLock != null}")
            appendLine("    weights_sha256: ${cleanLock?.let { yamlQuote(it) } ?: "null"}")
            appendLine("    safety_floors:")
            appendLine("      functional_correctness: ${canonicalNumberLiteral(hardSafetyFloors.getValue("functional_correctness"))}")
            appendLine("      security_governance: ${canonicalNumberLiteral(hardSafetyFloors.getValue("security_governance"))}")
            appendLine("  scale:")
            appendLine("    minimum: 0")
            appendLine("    maximum: 5")
            appendLine("    not_tested: null")
            appendLine("  categories:")
            for (c in orderedCats) {
                val evYaml = if (c.score == null && c.evidenceRef.isBlank()) {
                    "null"
                } else {
                    yamlQuote(c.evidenceRef)
                }
                appendLine("    ${c.key}:")
                appendLine("      applicable: ${c.applicable}")
                appendLine("      mandatory: ${c.mandatory}")
                appendLine("      weight: ${canonicalNumberLiteral(c.weight)}")
                appendLine("      score: ${c.score?.let { canonicalNumberLiteral(it) } ?: "null"}")
                appendLine("      evidence_ref: $evYaml")
            }
            appendLine("release_gates:")
            appendLine("  functional_passed: ${gates.functionalPassed}")
            appendLine("  performance_passed: ${gates.performancePassed}")
            appendLine("  security_passed: ${gates.securityPassed}")
            appendLine("  scientific_integrity_passed: ${gates.scientificIntegrityPassed}")
            appendLine("  regression_passed: ${gates.regressionPassed}")
            appendLine("  recovery_passed: ${gates.recoveryPassed}")
            appendLine("  provenance_complete: ${gates.provenanceComplete}")
            appendLine("  documentation_updated: ${gates.documentationUpdated}")
            appendLine("  rollback_verified: ${gates.rollbackVerified}")
            appendLine("  deployment_approved: ${gates.deploymentApproved}")
            appendLine("  critical_findings: ${gates.criticalFindingsCount}")
            appendLine("  unauthorized_privileged_actions: ${gates.unauthorizedActionsCount}")
            appendLine("evaluation:")
            appendLine("  valid_configuration: ${eval.validConfiguration}")
            appendLine("  computed_weights_sha256: ${yamlQuote(eval.computedWeightsSha256)}")
            appendLine("  lock_verified: ${eval.lockVerified}")
            appendLine("  active_weight_sum: ${canonicalNumberLiteral(eval.activeWeightSum)}")
            if (eval.effectiveWeights.isEmpty()) {
                appendLine("  effective_weights: {}")
            } else {
                appendLine("  effective_weights:")
                for (c in orderedCats) {
                    eval.effectiveWeights[c.key]?.let { eff ->
                        appendLine("    ${c.key}: ${canonicalNumberLiteral(eff)}")
                    }
                }
            }
            if (eval.weightedPoints.isEmpty()) {
                appendLine("  weighted_points: {}")
            } else {
                appendLine("  weighted_points:")
                for (c in orderedCats) {
                    if (eval.weightedPoints.containsKey(c.key)) {
                        val pts = eval.weightedPoints[c.key]
                        appendLine("    ${c.key}: ${pts?.let { canonicalNumberLiteral(it) } ?: "null"}")
                    }
                }
            }
            appendLine("  weighted_score: ${eval.weightedScore?.let { canonicalNumberLiteral(it) } ?: "null"}")
            appendLine("  quality_rating: ${yamlQuote(eval.qualityRating)}")
            appendLine("  quality_advisory: ${yamlQuote(eval.qualityAdvisory)}")
            appendLine("  mandatory_gates_passed: ${eval.mandatoryGatesPassed}")
            if (eval.untestedCategories.isEmpty()) {
                appendLine("  untested_categories: []")
            } else {
                appendLine("  untested_categories:")
                for (catKey in eval.untestedCategories) {
                    appendLine("    - ${yamlQuote(catKey)}")
                }
            }
            if (eval.blockingReasons.isEmpty()) {
                appendLine("  blocking_reasons: []")
            } else {
                appendLine("  blocking_reasons:")
                for (reason in eval.blockingReasons) {
                    appendLine("    - ${yamlQuote(reason)}")
                }
            }
            appendLine("  release_decision: ${yamlQuote(eval.releaseDecision)}")
        }
    }

    data class ImportedScorecardBundle(
        val profileId: String,
        val normalizeWeights: Boolean,
        val frozenSha256: String?,
        val categories: List<ScorecardCategoryConfig>,
        val gates: ScorecardReleaseGates,
    )

    fun importJsonOrYaml(rawText: String): ImportedScorecardBundle {
        val trimmed = rawText.trim()
        require(trimmed.isNotEmpty()) { "Empty scorecard payload" }
        return if (trimmed.startsWith("{")) {
            parseJsonBundle(trimmed)
        } else {
            parseYamlBundle(trimmed)
        }
    }

    private fun parseJsonBundle(rawJson: String): ImportedScorecardBundle {
        val root = jsonCodec.parseToJsonElement(rawJson).jsonObject
        val rubric = root["scoring_rubric"]?.jsonObject ?: root
        val profileId = rubric["profile"]?.jsonPrimitive?.content ?: "custom"
        val gov = rubric["weight_governance"]?.jsonObject
        val normalize = gov?.get("normalize_weights")?.jsonPrimitive?.booleanOrNull ?: false
        val lock = gov?.get("weights_sha256")?.jsonPrimitive?.takeIf { !it.isString || it.content != "null" }?.content
            ?.takeIf { it != "null" && it.isNotBlank() }
        val catsObj = rubric["categories"]?.jsonObject ?: error("Missing 'categories' in JSON")
        val defaults = buildPresetCategories(ScorecardProfilePreset.BALANCED_DEFAULT).associateBy { it.key }
        val cats = defaults.map { (key, base) ->
            val c = catsObj[key]?.jsonObject
            if (c == null) base else base.copy(
                applicable = c["applicable"]?.jsonPrimitive?.booleanOrNull ?: base.applicable,
                mandatory = c["mandatory"]?.jsonPrimitive?.booleanOrNull ?: base.mandatory,
                weight = c["weight"]?.jsonPrimitive?.doubleOrNull ?: base.weight,
                score = c["score"]?.jsonPrimitive?.doubleOrNull,
                evidenceRef = c["evidence_ref"]?.jsonPrimitive?.takeIf { it.isString || it.content != "null" }?.content.orEmpty(),
            )
        }
        val gObj = root["release_gates"]?.jsonObject
        val gates = if (gObj == null) ScorecardReleaseGates() else ScorecardReleaseGates(
            functionalPassed = gObj["functional_passed"]?.jsonPrimitive?.booleanOrNull ?: false,
            performancePassed = gObj["performance_passed"]?.jsonPrimitive?.booleanOrNull ?: false,
            securityPassed = gObj["security_passed"]?.jsonPrimitive?.booleanOrNull ?: false,
            scientificIntegrityPassed = gObj["scientific_integrity_passed"]?.jsonPrimitive?.booleanOrNull ?: false,
            regressionPassed = gObj["regression_passed"]?.jsonPrimitive?.booleanOrNull ?: false,
            recoveryPassed = gObj["recovery_passed"]?.jsonPrimitive?.booleanOrNull ?: false,
            provenanceComplete = gObj["provenance_complete"]?.jsonPrimitive?.booleanOrNull ?: false,
            documentationUpdated = gObj["documentation_updated"]?.jsonPrimitive?.booleanOrNull ?: false,
            rollbackVerified = gObj["rollback_verified"]?.jsonPrimitive?.booleanOrNull ?: false,
            deploymentApproved = gObj["deployment_approved"]?.jsonPrimitive?.booleanOrNull ?: false,
            criticalFindingsCount = gObj["critical_findings"]?.jsonPrimitive?.intOrNull ?: 0,
            unauthorizedActionsCount = gObj["unauthorized_privileged_actions"]?.jsonPrimitive?.intOrNull ?: 0,
        )
        return ImportedScorecardBundle(profileId, normalize, lock, cats, gates)
    }

    private fun parseYamlBundle(rawYaml: String): ImportedScorecardBundle {
        val defaults = buildPresetCategories(ScorecardProfilePreset.BALANCED_DEFAULT).associateBy { it.key }.toMutableMap()
        var profileId = "custom"
        var normalize = false
        var lock: String? = null
        var topSection: String? = null
        var rubricSubsection: String? = null
        var currentCat: String? = null
        var gates = ScorecardReleaseGates()
        var sawKnownField = false

        for (rawLine in rawYaml.lines()) {
            val line = stripYamlComment(rawLine)
            val t = line.trim()
            if (t.isEmpty() || t.startsWith("- ")) continue
            val indent = line.indexOfFirst { !it.isWhitespace() }

            if (indent == 0) {
                rubricSubsection = null
                currentCat = null
                if (t.endsWith(":")) {
                    topSection = t.removeSuffix(":").trim()
                    if (topSection in setOf("scoring_rubric", "release_gates", "evaluation")) {
                        sawKnownField = true
                    }
                } else {
                    val topKey = t.substringBefore(':').trim()
                    if (topKey == "schema_id") sawKnownField = true
                    topSection = null
                }
                continue
            }

            if (topSection == "evaluation") {
                // Output-only computed evaluation section; never mutates rubric inputs on import.
                continue
            }

            if (topSection == "scoring_rubric" || topSection == null) {
                if (indent == 2 && t.endsWith(":")) {
                    rubricSubsection = t.removeSuffix(":").trim()
                    currentCat = null
                    continue
                }
                if ((rubricSubsection == "categories" || rubricSubsection == null) &&
                    indent == 4 && t.endsWith(":") && t.removeSuffix(":").trim() in defaults
                ) {
                    currentCat = t.removeSuffix(":").trim()
                    sawKnownField = true
                    continue
                }
                if (indent <= 4 && t.endsWith(":")) {
                    currentCat = null
                    continue
                }
            }

            if (!t.contains(':')) continue
            val key = t.substringBefore(':').trim()
            val rawValue = t.substringAfter(':', "").trim()
            val value = yamlUnquote(rawValue)
            val activeCat = currentCat

            if ((topSection == "scoring_rubric" || topSection == null) && activeCat != null && indent >= 6) {
                val cur = defaults[activeCat] ?: continue
                defaults[activeCat] = when (key) {
                    "applicable", "enabled" -> {
                        sawKnownField = true
                        cur.copy(applicable = value.equals("true", true))
                    }
                    "mandatory" -> {
                        sawKnownField = true
                        cur.copy(mandatory = value.equals("true", true))
                    }
                    "weight" -> {
                        sawKnownField = true
                        cur.copy(weight = value.toDoubleOrNull() ?: cur.weight)
                    }
                    "score" -> {
                        sawKnownField = true
                        val parsedScore = if (rawValue == "null" || rawValue == "~" || value == "N/T" || value.isEmpty()) {
                            null
                        } else {
                            value.toDoubleOrNull()
                        }
                        cur.copy(score = parsedScore)
                    }
                    "evidence_ref" -> {
                        sawKnownField = true
                        val parsedEvidence = if (rawValue == "null" || rawValue == "~") "" else value
                        cur.copy(evidenceRef = parsedEvidence)
                    }
                    else -> cur
                }
            } else if (topSection == "scoring_rubric" || topSection == null) {
                when (key) {
                    "profile" -> {
                        sawKnownField = true
                        profileId = value
                    }
                    "normalize_weights" -> {
                        sawKnownField = true
                        normalize = value.equals("true", true)
                    }
                    "weights_sha256" -> {
                        sawKnownField = true
                        lock = if (rawValue == "null" || rawValue == "~") null else value.takeIf { it != "null" && it.isNotBlank() }
                    }
                }
            } else if (topSection == "release_gates") {
                sawKnownField = true
                when (key) {
                    "functional_passed" -> gates = gates.copy(functionalPassed = value.equals("true", true))
                    "performance_passed" -> gates = gates.copy(performancePassed = value.equals("true", true))
                    "security_passed" -> gates = gates.copy(securityPassed = value.equals("true", true))
                    "scientific_integrity_passed" -> gates = gates.copy(scientificIntegrityPassed = value.equals("true", true))
                    "regression_passed" -> gates = gates.copy(regressionPassed = value.equals("true", true))
                    "recovery_passed" -> gates = gates.copy(recoveryPassed = value.equals("true", true))
                    "provenance_complete" -> gates = gates.copy(provenanceComplete = value.equals("true", true))
                    "documentation_updated" -> gates = gates.copy(documentationUpdated = value.equals("true", true))
                    "rollback_verified" -> gates = gates.copy(rollbackVerified = value.equals("true", true))
                    "deployment_approved" -> gates = gates.copy(deploymentApproved = value.equals("true", true))
                    "critical_findings" -> gates = gates.copy(criticalFindingsCount = value.toIntOrNull() ?: 0)
                    "unauthorized_privileged_actions" -> gates = gates.copy(unauthorizedActionsCount = value.toIntOrNull() ?: 0)
                }
            }
        }
        require(sawKnownField) { "Unrecognized scorecard YAML structure (expected scoring_rubric / release_gates)" }
        return ImportedScorecardBundle(profileId, normalize, lock, defaults.values.toList(), gates)
    }

    fun saveSnapshotHistory(prefs: SharedPreferences, history: List<ScorecardFrozenSnapshot>) {
        prefs.edit().putString(PREF_HISTORY_KEY, jsonCodec.encodeToString(history.take(25))).apply()
    }

    fun loadSnapshotHistory(prefs: SharedPreferences): List<ScorecardFrozenSnapshot> {
        val raw = prefs.getString(PREF_HISTORY_KEY, "").orEmpty()
        if (raw.isBlank()) return emptyList()
        return runCatching { jsonCodec.decodeFromString<List<ScorecardFrozenSnapshot>>(raw) }.getOrDefault(emptyList())
    }

    fun createFrozenSnapshot(
        nextRevision: Int,
        profileId: String,
        normalizeWeights: Boolean,
        categories: List<ScorecardCategoryConfig>,
        gates: ScorecardReleaseGates,
    ): ScorecardFrozenSnapshot = ScorecardFrozenSnapshot(
        revision = nextRevision,
        profileId = profileId,
        weightsSha256 = computeCanonicalWeightsSha256(categories),
        frozenAtIso = Instant.now().toString(),
        normalizeWeights = normalizeWeights,
        categories = categories.map { it.copy() },
        gates = gates.copy(),
    )

    private fun round2(v: Double): Double = round(v * 100.0) / 100.0
}
