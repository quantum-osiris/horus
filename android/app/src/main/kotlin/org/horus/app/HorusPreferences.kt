package org.horus.app

import android.content.Context
import android.content.SharedPreferences
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.osiris.android.sdk.HORUS_LINK_PORT
import org.osiris.android.sdk.HORUS_LOCAL_PORT
import org.osiris.android.sdk.HorusDiscovery
import org.osiris.android.sdk.HorusNodeEndpoint
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.HorusSubstrateRouter
import org.osiris.android.sdk.OLLAMA_LOCAL_PORT
import org.osiris.android.sdk.OfflineDraftCodec
import org.osiris.android.sdk.OfflineMissionDraft
import org.osiris.android.sdk.SubstrateRouteDecision
import org.osiris.android.sdk.SubstrateRoutingMode
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.str
import java.io.IOException
import java.util.UUID

/**
 * Unified local persistence and substrate coordinator for HORUS on Node Alpha (Fold 8).
 *
 * Preserves backwards compatibility with existing `"horus"` SharedPreferences (`host`, `port`,
 * `token`, `fingerprint`) so existing workstation pairings survive upgrades with zero data loss,
 * while tracking both Node Beta (PC) and Node Alpha (Termux) endpoints, capability-based routing,
 * offline mission draft queueing, and cached Daily Brief telemetry for zero-inference ambient views.
 */
class HorusPreferences(private val prefs: SharedPreferences) {

    constructor(context: Context) : this(
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    )

    fun loadBetaEndpoint(): HorusNodeEndpoint? {
        val explicitToken = prefs.getString("beta_token", "").orEmpty()
        val explicitFp = prefs.getString("beta_fp", null)?.takeIf { it.isNotBlank() }
        if (explicitToken.isNotBlank() && explicitFp != null) {
            val host = prefs.getString("beta_host", "127.0.0.1") ?: "127.0.0.1"
            val port = prefs.getInt("beta_port", HORUS_LINK_PORT)
            return HorusNodeEndpoint(host, port, explicitToken, explicitFp, "Node Beta ($host)")
        }
        // Backwards-compatible migration from legacy Endpoint keys
        val legacyToken = prefs.getString("token", "").orEmpty()
        val legacyFp = prefs.getString("fingerprint", null)?.takeIf { it.isNotBlank() }
        if (legacyToken.isNotBlank() && legacyFp != null) {
            val host = prefs.getString("host", "127.0.0.1") ?: "127.0.0.1"
            val port = prefs.getInt("port", HORUS_LINK_PORT)
            return HorusNodeEndpoint(host, port, legacyToken, legacyFp, "Node Beta ($host)")
        }
        return null
    }

    fun saveBetaEndpoint(ep: HorusNodeEndpoint) {
        prefs.edit()
            .putString("beta_host", ep.host)
            .putInt("beta_port", ep.port)
            .putString("beta_token", ep.token)
            .putString("beta_fp", ep.fingerprint)
            // Keep legacy keys synchronized
            .putString("host", ep.host)
            .putInt("port", ep.port)
            .putString("token", ep.token)
            .putString("fingerprint", ep.fingerprint)
            .apply()
    }

    fun loadAlphaEndpoint(): HorusNodeEndpoint? {
        val alphaToken = prefs.getString("alpha_token", "").orEmpty()
        if (alphaToken.isNotBlank()) {
            val host = prefs.getString("alpha_host", "127.0.0.1") ?: "127.0.0.1"
            val port = prefs.getInt("alpha_port", HORUS_LOCAL_PORT)
            return HorusNodeEndpoint(host, port, alphaToken, null, "Node Alpha (Phone)")
        }
        val legacyToken = prefs.getString("token", "").orEmpty()
        val legacyFp = prefs.getString("fingerprint", null)
        if (legacyToken.isNotBlank() && legacyFp.isNullOrBlank()) {
            val host = prefs.getString("host", "127.0.0.1") ?: "127.0.0.1"
            val port = prefs.getInt("port", HORUS_LOCAL_PORT)
            return HorusNodeEndpoint(host, port, legacyToken, null, "Node Alpha (Phone)")
        }
        return null
    }

    fun saveAlphaEndpoint(ep: HorusNodeEndpoint) {
        val edit = prefs.edit()
            .putString("alpha_host", ep.host)
            .putInt("alpha_port", ep.port)
            .putString("alpha_token", ep.token)
        if (loadBetaEndpoint() == null) {
            edit.putString("host", ep.host)
                .putInt("port", ep.port)
                .putString("token", ep.token)
                .remove("fingerprint")
        }
        edit.apply()
    }

    var routingMode: SubstrateRoutingMode
        get() = runCatching {
            SubstrateRoutingMode.valueOf(
                prefs.getString("routing_mode", SubstrateRoutingMode.AUTO_CAPABILITY.name)!!
            )
        }.getOrDefault(SubstrateRoutingMode.AUTO_CAPABILITY)
        set(value) = prefs.edit().putString("routing_mode", value.name).apply()

    var primaryModel: String
        get() {
            val raw = prefs.getString("primary_model", "").orEmpty()
            val clean = HorusRuntimeSdk.sanitizeModelTag(raw)
            if (raw.isNotBlank() && clean.isEmpty()) {
                prefs.edit().putString("primary_model", "").apply()
            }
            return clean
        }
        set(value) = prefs.edit().putString("primary_model", HorusRuntimeSdk.sanitizeModelTag(value)).apply()

    var secondaryModel: String
        get() {
            val raw = prefs.getString("secondary_model", "").orEmpty()
            val clean = HorusRuntimeSdk.sanitizeModelTag(raw)
            if (raw.isNotBlank() && clean.isEmpty()) {
                prefs.edit().putString("secondary_model", "").apply()
            }
            return clean
        }
        set(value) = prefs.edit().putString("secondary_model", HorusRuntimeSdk.sanitizeModelTag(value)).apply()

    var termuxRepoFolder: String
        get() = prefs.getString("termux_repo_folder", "horus") ?: "horus"
        set(value) = prefs.edit().putString("termux_repo_folder", value.trim().ifBlank { "horus" }).apply()

    var ambientPrivacyRedact: Boolean
        get() = prefs.getBoolean("ambient_privacy_redact", false)
        set(value) = prefs.edit().putBoolean("ambient_privacy_redact", value).apply()

    var liveMissionNotification: Boolean
        get() = prefs.getBoolean("live_mission_notification", true)
        set(value) = prefs.edit().putBoolean("live_mission_notification", value).apply()

    var isisAutoSpeak: Boolean
        get() = prefs.getBoolean("isis_auto_speak", true)
        set(value) = prefs.edit().putBoolean("isis_auto_speak", value).apply()

    fun loadOfflineDrafts(): List<OfflineMissionDraft> =
        OfflineDraftCodec.decodeList(prefs.getString("offline_drafts_json", "").orEmpty())

    fun enqueueOfflineDraft(
        title: String,
        objective: String,
        kind: String = "engineering",
        sourceSurface: String = "android",
        constraints: List<String> = emptyList(),
        acceptanceCriteria: List<String> = emptyList(),
    ): OfflineMissionDraft {
        val current = loadOfflineDrafts().toMutableList()
        val id = "draft_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(6)}"
        val draft = OfflineMissionDraft(
            draftId = id,
            dedupKey = "offline_$id",
            title = title.ifBlank { objective.take(64) },
            objective = objective,
            kind = kind,
            sourceSurface = sourceSurface,
            constraints = constraints,
            acceptanceCriteria = acceptanceCriteria,
            createdAtEpochMs = System.currentTimeMillis(),
        )
        current.add(0, draft)
        prefs.edit().putString("offline_drafts_json", OfflineDraftCodec.encodeList(current.take(50))).apply()
        return draft
    }

    fun removeOfflineDraft(draftId: String) {
        val next = loadOfflineDrafts().filterNot { it.draftId == draftId }
        prefs.edit().putString("offline_drafts_json", OfflineDraftCodec.encodeList(next)).apply()
    }

    fun cacheBriefSnapshot(rawJson: String) {
        if (rawJson.isBlank()) return
        prefs.edit()
            .putString("cached_brief_json", rawJson)
            .putLong("cached_brief_ts", System.currentTimeMillis())
            .apply()
    }

    fun loadCachedBrief(): Pair<JsonObject?, Long> {
        val raw = prefs.getString("cached_brief_json", "").orEmpty()
        val ts = prefs.getLong("cached_brief_ts", 0L)
        if (raw.isBlank()) return null to ts
        val obj = runCatching { jsonParser.parseToJsonElement(raw) as? JsonObject }.getOrNull()
        return obj to ts
    }

    fun loadTerminalHistory(): List<String> =
        prefs.getString("terminal_cmd_history", "")
            .orEmpty()
            .lines()
            .map { it.trim() }
            .filter { it.isNotEmpty() }

    fun recordTerminalCommand(cmd: String) {
        val clean = cmd.trim()
        if (clean.isEmpty()) return
        val next = (listOf(clean) + loadTerminalHistory().filterNot { it == clean }).take(30)
        prefs.edit().putString("terminal_cmd_history", next.joinToString("\n")).apply()
    }

    companion object {
        const val PREFS_NAME = "horus"
        private val jsonParser = Json { ignoreUnknownKeys = true }
    }
}

data class NodeConnectivitySnapshot(
    val betaConfigured: Boolean,
    val betaOnline: Boolean,
    val betaHost: String,
    val alphaHorusConfigured: Boolean,
    val alphaHorusOnline: Boolean,
    val alphaOllamaOnline: Boolean,
    val alphaOllamaModels: List<String>,
    val activeDecision: SubstrateRouteDecision,
    val offlineQueueCount: Int,
)

/**
 * Coordinates capability-based Alpha/Beta routing, endpoint rediscovery, and offline queue replay.
 * Blocking calls; invoke from Dispatchers.IO or worker threads.
 */
class HorusWorkstationCoordinator(private val context: Context) {
    val prefs = HorusPreferences(context)

    fun probeConnectivity(
        capability: WorkloadCapability = WorkloadCapability.REPOSITORY_ENGINEERING,
    ): NodeConnectivitySnapshot {
        var beta = prefs.loadBetaEndpoint()
        var betaOnline = beta != null && HorusDiscovery.isTcpOpen(beta.host, beta.port, timeoutMs = 550)
        if (beta != null && !betaOnline && beta.paired) {
            HorusDiscovery.rediscoverPairedEndpoint(beta)?.let { found ->
                prefs.saveBetaEndpoint(found)
                beta = found
                betaOnline = true
            }
        }
        val alpha = prefs.loadAlphaEndpoint()
        val alphaOnline = alpha != null && HorusDiscovery.isTcpOpen(alpha.host, alpha.port, timeoutMs = 350)
        val alphaModels = HorusRuntimeSdk.localAlphaOllamaTags(OLLAMA_LOCAL_PORT)
        val alphaOllamaOnline = alphaModels.isNotEmpty() || HorusDiscovery.isTcpOpen("127.0.0.1", OLLAMA_LOCAL_PORT, 300)

        val decision = HorusSubstrateRouter.decide(
            mode = prefs.routingMode,
            capability = capability,
            betaEndpoint = beta,
            betaReachable = betaOnline,
            alphaHorusEndpoint = alpha,
            alphaHorusReachable = alphaOnline,
            alphaOllamaReachable = alphaOllamaOnline,
        )
        return NodeConnectivitySnapshot(
            betaConfigured = beta != null,
            betaOnline = betaOnline,
            betaHost = beta?.let { "${it.host}:${it.port}" } ?: "unpaired",
            alphaHorusConfigured = alpha != null,
            alphaHorusOnline = alphaOnline,
            alphaOllamaOnline = alphaOllamaOnline,
            alphaOllamaModels = alphaModels,
            activeDecision = decision,
            offlineQueueCount = prefs.loadOfflineDrafts().size,
        )
    }

    fun sdkFor(capability: WorkloadCapability): Pair<HorusRuntimeSdk?, SubstrateRouteDecision> {
        val snap = probeConnectivity(capability)
        val ep = snap.activeDecision.endpoint ?: return null to snap.activeDecision
        val sdk = HorusRuntimeSdk(ep) { rediscovered ->
            if (rediscovered.paired) prefs.saveBetaEndpoint(rediscovered) else prefs.saveAlphaEndpoint(rediscovered)
        }
        return sdk to snap.activeDecision
    }

    fun requireSdk(capability: WorkloadCapability = WorkloadCapability.REPOSITORY_ENGINEERING): HorusRuntimeSdk {
        val (sdk, decision) = sdkFor(capability)
        return sdk ?: throw IOException(decision.reason)
    }

    /** Replays queued offline mission drafts idempotently via `dedup_key` when a HORUS runtime reconnects. */
    fun flushOfflineDrafts(): Int {
        val (sdk, _) = sdkFor(WorkloadCapability.REPOSITORY_ENGINEERING)
        if (sdk == null) return 0
        var synced = 0
        for (draft in prefs.loadOfflineDrafts()) {
            val ok = runCatching {
                val res = sdk.promoteMission(
                    title = draft.title,
                    objective = draft.objective,
                    kind = draft.kind,
                    sourceSurface = draft.sourceSurface,
                    constraints = draft.constraints,
                    acceptanceCriteria = draft.acceptanceCriteria,
                    dedupKey = draft.dedupKey,
                    executeNow = false,
                )
                res.str("mission_id").isNotBlank() || res.str("task_id").isNotBlank()
            }.getOrDefault(false)
            if (ok) {
                prefs.removeOfflineDraft(draft.draftId)
                synced++
            }
        }
        return synced
    }
}
