package org.osiris.android.ime.ai

import org.osiris.android.ime.prefs.AiBackendMode

/**
 * Phase-4 routing decision for the ✨ Enhance pipeline. Pure Kotlin — the broker
 * host, the HUD provenance badge, and unit tests all share this single source of
 * truth. Loopback substrates are strictly 127.0.0.1; off-device requires HTTPS.
 */
enum class ResolvedBackend {
    LITERT_NPU,
    LITERT_GPU,
    LITERT_CPU,
    OLLAMA_11434,
    HORUS_8775,
    BETA_8790,
    CLOUD_HTTPS,
    NONE
}

data class RoutingDecision(
    val backend: ResolvedBackend,
    val provenanceBadge: String
)

object AiBackendRouter {

    const val CONFIGURE_BADGE = "🟡 Tap ⚙️ to configure AI"
    const val OLLAMA_NO_MODEL_BADGE = "🟢 α Ollama :11434 (no .litertlm)"

    fun route(
        mode: AiBackendMode,
        litertlmReady: Boolean,
        accelerator: ActiveAccelerator,
        allowLocalLoopbackFallback: Boolean,
        loopbackReachable: Boolean,
        cloudKeySealed: Boolean
    ): RoutingDecision = when (mode) {
        AiBackendMode.LITERT_LM_ON_DEVICE -> when {
            litertlmReady && accelerator == ActiveAccelerator.NPU_QNN ->
                RoutingDecision(ResolvedBackend.LITERT_NPU, "🟢 α LiteRT • NPU")
            litertlmReady && accelerator == ActiveAccelerator.GPU_OPENCL ->
                RoutingDecision(ResolvedBackend.LITERT_GPU, "🟢 α LiteRT • GPU")
            litertlmReady ->
                RoutingDecision(ResolvedBackend.LITERT_CPU, "🟢 α LiteRT • CPU")
            allowLocalLoopbackFallback && loopbackReachable ->
                RoutingDecision(ResolvedBackend.OLLAMA_11434, OLLAMA_NO_MODEL_BADGE)
            else ->
                RoutingDecision(ResolvedBackend.NONE, CONFIGURE_BADGE)
        }
        AiBackendMode.ALPHA_OLLAMA_11434 ->
            if (loopbackReachable) {
                RoutingDecision(ResolvedBackend.OLLAMA_11434, "🟢 α Ollama :11434")
            } else {
                RoutingDecision(ResolvedBackend.NONE, CONFIGURE_BADGE)
            }
        AiBackendMode.ALPHA_HORUS_8775 ->
            if (loopbackReachable) {
                RoutingDecision(ResolvedBackend.HORUS_8775, "🟢 α Horus :8775")
            } else {
                RoutingDecision(ResolvedBackend.NONE, CONFIGURE_BADGE)
            }
        AiBackendMode.BETA_WORKER_8790 ->
            if (loopbackReachable) {
                RoutingDecision(ResolvedBackend.BETA_8790, "🟡 β Worker :8790")
            } else {
                RoutingDecision(ResolvedBackend.NONE, CONFIGURE_BADGE)
            }
        AiBackendMode.CLOUD_FRONTIER_HTTPS ->
            if (cloudKeySealed) {
                RoutingDecision(ResolvedBackend.CLOUD_HTTPS, "☁ Cloud HTTPS")
            } else {
                RoutingDecision(ResolvedBackend.NONE, CONFIGURE_BADGE)
            }
    }
}
