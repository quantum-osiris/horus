package org.horus.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

internal const val NEON_ROUTE = "neon/development"

@Serializable
internal data class NeonModel(
    val id: String, val name: String, val input: String, val output: String,
    val free: Boolean, val quote: String,
) {
    val price get() = if (free) "Free" else "USD $input in / $output out per 1M tokens"
}

@Serializable
internal data class GatewayReport(
    val error: String? = null, val connected: Boolean = false,
    val models: List<NeonModel> = emptyList(),
    val calls: Int = 0, val cap: Long = 0, val used: Long = 0, val pending: Int = 0,
    val inputTokens: Long = 0, val outputTokens: Long = 0,
    val provider: String = "", val model: String = "", val text: String = "",
    val micros: Long = 0, val hosted: Boolean = false, val is_fixture: Boolean = true,
) {
    val summary get() = "Today (UTC) · $calls calls · $inputTokens in / $outputTokens out\n" +
        "Estimated ${usd(used)} of ${usd(cap)}" + if (pending > 0) " · $pending pending" else ""
}

internal fun usd(micros: Long): String = String.format(Locale.US, "USD %.6f", micros / 1_000_000.0)

internal fun gatewayPayload(message: String, previous: String?, model: NeonModel): String {
    if (previous != null && previous != NEON_ROUTE) {
        throw ChatUnavailable("Start a new chat before switching from a local node to Neon.")
    }
    return Json.encodeToString(mapOf("op" to "ask", "model" to model.id, "quote" to model.quote, "message" to message))
}

internal fun gatewayReply(report: GatewayReport, selected: NeonModel): ChatReply {
    if (report.provider != "neon" || !report.hosted || report.model != selected.id || report.is_fixture) {
        throw ChatUnavailable("Unexpected gateway response. Refresh models in the picker.")
    }
    return ChatReply(chatAnswer(report.text, false),
        "Neon · ${selected.name} · est. ${usd(report.micros)} · unverified", NEON_ROUTE)
}

private val gatewayJson = Json { ignoreUnknownKeys = true }
private const val NO_CLI = "Sync the CLI in App updates and enable external commands in Termux."

internal fun readGatewayResult(stdout: String, err: Int, exitCode: Int): GatewayReport {
    if (err != -1 || stdout.length !in 2..100_000) throw ChatUnavailable(NO_CLI)
    val reply = try {
        gatewayJson.decodeFromString<GatewayReport>(stdout)
    } catch (_: SerializationException) {
        throw ChatUnavailable(NO_CLI)
    }
    reply.error?.let { throw ChatUnavailable(it.take(240)) }
    if (exitCode != 0) throw ChatUnavailable(NO_CLI)
    return reply
}

/** Each Termux process gets a private, one-use reply address. No public HTTP service or API key in Android. */
internal object NeonGateway {
    private val pending = ConcurrentHashMap<String, CompletableDeferred<Bundle?>>()
    fun finish(id: String, bundle: Bundle?) { pending.remove(id)?.complete(bundle) }

    suspend fun request(context: Context, payload: String): GatewayReport {
        val id = UUID.randomUUID().toString()
        val result = CompletableDeferred<Bundle?>()
        val callback = PendingIntent.getBroadcast(
            context, id.hashCode(), Intent(context, GatewayResultReceiver::class.java).setAction(id),
            PendingIntent.FLAG_ONE_SHOT or PendingIntent.FLAG_MUTABLE,
        )
        pending[id] = result
        try {
            startGatewayRequest(context, payload, callback)?.let { throw ChatUnavailable(it) }
            val bundle = withTimeoutOrNull(125_000L) { result.await() }
                ?: throw ChatUnavailable("No Termux response. Check usage before retrying.")
            return readGatewayResult(bundle.getString("stdout").orEmpty(),
                bundle.getInt("err", 0), bundle.getInt("exitCode", -1))
        } finally {
            pending.remove(id)
            callback.cancel()
        }
    }
}

class GatewayResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        intent.action?.let { NeonGateway.finish(it, intent.getBundleExtra("result")) }
    }
}
