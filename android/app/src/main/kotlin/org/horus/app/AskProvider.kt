package org.horus.app

import android.content.ContentProvider
import android.content.ContentValues
import android.net.Uri
import android.os.Bundle
import org.osiris.android.sdk.HorusRuntimeSdk
import org.osiris.android.sdk.WorkloadCapability
import org.osiris.android.sdk.arr
import org.osiris.android.sdk.bool
import org.osiris.android.sdk.int
import org.osiris.android.sdk.obj
import org.osiris.android.sdk.str
import java.net.ConnectException

/**
 * Signature-protected ContentProvider (`content://org.horus.app.ask`) for `org.horus.keyboard`.
 *
 * Supports Phase E keyboard actions:
 * - `fix` (Enhance): polishes prose, code, prompts, or commands while preserving intent.
 * - `advance` (Advance): recursive technical objective analysis, constraints & acceptance gates.
 * - `ask` (Ask HORUS): concise engineering answer.
 * - `task` (Task): promotes selected text directly into a persistent HORUS mission (queues offline if disconnected).
 * - `research` (Research): structures text into a falsifiable hypothesis & reproducible DNA-Lang experiment plan.
 * - `context` (Context): summarizes live Alpha/Beta nodes, active repo, sessions, and sprint focus.
 */
class AskProvider : ContentProvider() {

    override fun call(method: String, arg: String?, extras: Bundle?): Bundle {
        val ctx = requireNotNull(context)
        val coord = HorusWorkstationCoordinator(ctx)
        val text = arg.orEmpty().take(4000).trim()
        val iteration = extras?.getInt("iteration", 1) ?: 1

        if (method == "context") {
            return handleContext(coord)
        }
        if (text.isBlank()) {
            return reply(error = "Type or select text first")
        }
        if (method == "task") {
            return handleTaskPromotion(coord, text)
        }
        if (method == "compile_dna") {
            return handleCompileDna(coord, text)
        }

        val preset = extras?.getString("preset").orEmpty().lowercase()
        val instruction = extras?.getString("instruction").orEmpty().trim()
        val extraDir = if (instruction.isNotBlank()) " Additional direction: $instruction" else ""

        val systemPrompt = when (method) {
            "ask" ->
                "Answer concisely and accurately for an engineer. Reply with the answer only.$extraDir"
            "fix" -> when (preset) {
                "grammar_fix" ->
                    "Fix spelling, punctuation, and grammar while preserving original tone, technical terms, and identifiers. Reply with the corrected text only.$extraDir"
                "concise", "concise_technical" ->
                    "Tighten and shorten this text for maximum technical clarity while preserving all facts and identifiers. Reply with the concise text only.$extraDir"
                "outreach_exec" ->
                    "Polish into clear, executive-ready professional prose without exaggerated claims. Reply with the polished text only.$extraDir"
                "code_qasm_dna" ->
                    "Refine this code, shell command, OpenQASM 3, or DNA-Lang snippet while preserving exact identifiers and valid syntax. Reply with the code/text only.$extraDir"
                else ->
                    "Refine spelling, grammar, clarity, code, or shell commands while strictly preserving intent, identifiers, and technical meaning. Reply with the refined text only.$extraDir"
            }
            "advance" ->
                "Recursively advance this technical objective (Pass $iteration): tighten architectural scope, explicit constraints, edge cases, and verifiable acceptance criteria. Reply with the refined specification only.$extraDir"
            "research" ->
                "Transform this text into a concise, falsifiable scientific research objective with hypothesis, control/simulation parameters (CLASSICAL_SIMULATION), and measurable acceptance metric. Reply with the structured proposal only.$extraDir"
            else -> return reply(error = "Unknown keyboard action: $method")
        }

        val (sdk, decision) = coord.sdkFor(WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT)
        return try {
            if (sdk != null) {
                val res = sdk.infer(
                    prompt = text,
                    systemPrompt = systemPrompt,
                    model = coord.prefs.primaryModel,
                    maxTokens = 520,
                )
                val cleaned = stripReasoningBlocks(res.str("text"))
                when {
                    res.bool("is_fixture") -> reply(error = "No local Ollama model is active on HORUS")
                    cleaned.isBlank() -> reply(error = "Local model returned an empty response")
                    else -> Bundle().apply {
                        putString("text", cleaned)
                        putString("model", res.str("model"))
                        putString("receipt_id", res.str("receipt_id"))
                    }
                }
            } else if (decision.useDirectLocalOllama) {
                val out = stripReasoningBlocks(
                    HorusRuntimeSdk.localAlphaOllamaGenerate(
                        prompt = text,
                        systemPrompt = systemPrompt,
                        model = coord.prefs.primaryModel,
                    )
                )
                if (out.isBlank()) reply(error = "Local Termux Ollama returned nothing") else reply(text = out)
            } else {
                reply(error = decision.reason)
            }
        } catch (e: ConnectException) {
            reply(error = "Cannot reach local HORUS or Termux Ollama. Open HORUS to connect.")
        } catch (e: Exception) {
            reply(error = e.message ?: e.javaClass.simpleName)
        }
    }

    private fun stripReasoningBlocks(raw: String): String {
        val stripped = raw.replace(Regex("<think>[\\s\\S]*?</think>", RegexOption.IGNORE_CASE), "").trim()
        return stripped.ifBlank { raw.trim() }
    }

    private fun handleCompileDna(coord: HorusWorkstationCoordinator, text: String): Bundle {
        val (sdk, _) = coord.sdkFor(WorkloadCapability.QUANTUM_SIMULATION)
        if (sdk != null) {
            val resolved = runCatching {
                sdk.resolveCapture(
                    text = text,
                    targetMode = "dna_circuit",
                    sourceSurface = "nexus_keyboard",
                    simulate = false,
                    model = coord.prefs.primaryModel,
                )
            }.getOrNull()
            val dna = resolved?.str("source_dna").orEmpty()
            if (dna.isNotBlank()) {
                val comp = resolved?.obj("compile")
                val qubits = comp?.int("qubits", 0) ?: 0
                val gates = comp?.int("gates", 0) ?: 0
                val capId = resolved?.str("capture_id").orEmpty()
                val header = if (comp?.bool("ok") == true) {
                    "// OpenQASM 3 verified (${qubits}Q, $gates gates) • capture=$capId\n"
                } else {
                    ""
                }
                return Bundle().apply {
                    putString("text", "$header$dna")
                    putString("capture_id", capId)
                }
            }
        }
        val offlineDna = HorusRuntimeSdk.offlineSynthesizeDna(text)
        return reply(text = offlineDna)
    }

    private fun handleTaskPromotion(coord: HorusWorkstationCoordinator, text: String): Bundle {
        val title = text.lineSequence().firstOrNull()?.take(72)?.ifBlank { "NEXUS Keyboard Mission" } ?: "NEXUS Keyboard Mission"
        val (sdk, _) = coord.sdkFor(WorkloadCapability.REPOSITORY_ENGINEERING)
        if (sdk != null) {
            val created = runCatching {
                sdk.promoteMission(
                    title = title,
                    objective = text,
                    kind = "engineering",
                    sourceSurface = "nexus_keyboard",
                    executeNow = false,
                )
            }
            created.getOrNull()?.let { res ->
                val mid = res.str("mission_id").ifBlank { res.str("task_id") }
                return reply(
                    text = "Mission $mid created in HORUS: $title",
                    missionId = mid,
                )
            }
        }
        val draft = coord.prefs.enqueueOfflineDraft(
            title = title,
            objective = text,
            kind = "engineering",
            sourceSurface = "nexus_keyboard_offline",
        )
        return reply(
            text = "Queued offline mission (${draft.draftId.takeLast(6)}): syncs automatically when HORUS reconnects.",
            missionId = draft.draftId,
        )
    }

    private fun handleContext(coord: HorusWorkstationCoordinator): Bundle {
        val snap = coord.probeConnectivity(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
        val (sdk, _) = coord.sdkFor(WorkloadCapability.DAILY_BRIEF_TELEMETRY)
        val brief = runCatching { sdk?.dailyBrief() }.getOrNull() ?: coord.prefs.loadCachedBrief().first
        val summary = buildString {
            append("Route: ${coord.prefs.routingMode.name} • ")
            append("Beta: ${if (snap.betaOnline) "ONLINE (${snap.betaHost})" else "offline"} • ")
            append("Alpha Ollama: ${if (snap.alphaOllamaOnline) "ONLINE" else "offline"}")
            if (snap.offlineQueueCount > 0) append(" • Queued drafts: ${snap.offlineQueueCount}")
            if (brief != null) {
                val agile = brief.obj("cards").obj("agile_backlog")
                val missions = brief.obj("cards").obj("missions").arr("items")
                val topStory = agile.arr("ready_stories").firstOrNull()?.str("id").orEmpty()
                if (topStory.isNotBlank()) append("\nAGILE focus: $topStory (${agile.int("done_count")}/${agile.int("total_count")} done)")
                append(" • Active missions: ${missions.size}")
            }
        }
        return reply(text = summary)
    }

    private fun reply(text: String? = null, error: String? = null, missionId: String? = null) =
        Bundle().apply {
            putString("text", text)
            putString("error", error)
            if (missionId != null) putString("mission_id", missionId)
        }

    override fun onCreate() = true
    override fun query(uri: Uri, p: Array<out String>?, s: String?, a: Array<out String>?, o: String?) = null
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
}
