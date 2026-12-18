package org.osiris.android.keyboard.broker

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Binder
import android.os.IBinder
import android.os.Parcel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.osiris.android.sdk.BrokerAdvanceResult
import org.osiris.android.sdk.BrokerAdvanceStepOutcome
import org.osiris.android.sdk.BrokerAdvanceStepSpec
import org.osiris.android.sdk.BrokerBellSelfTestResult
import org.osiris.android.sdk.BrokerClipLearnOutcome
import org.osiris.android.sdk.BrokerEnhanceRequest
import org.osiris.android.sdk.BrokerEnhanceResult
import org.osiris.android.sdk.BrokerGapDisposition
import org.osiris.android.sdk.BrokerSurfaceTrust
import org.osiris.android.sdk.DispatchOutcome
import org.osiris.android.sdk.DualNodeProbeSnapshot
import org.osiris.android.sdk.ExecutionClassLabel
import org.osiris.android.sdk.OsirisBrokerGateway
import org.osiris.android.sdk.OsirisErrorCode
import org.osiris.android.sdk.OsirisTaskIntent
import org.osiris.android.sdk.QalBenchmarkCitation
import org.osiris.android.sdk.QalSimulatorDispatchResult
import org.osiris.android.sdk.RouteHealthSnapshot

/**
 * IPC Parcel transaction codes shared between `:keyboard` (`KeyboardBrokerBinderClient`) and
 * `:app` (`OsirisBrokerService`). Works seamlessly both in-process (`LocalBrokerBinder`) and
 * across an OS process/APK boundary (`android:process=":ime"` or separate no-INTERNET IME APK).
 *
 * Contains ZERO `java.net.*`, socket, or HTTP imports (NEXUS Invariant 1).
 */
object BrokerBinderProtocol {
    const val DESCRIPTOR = "org.osiris.android.broker.IOsirisBrokerV1"
    const val TX_ENHANCE = IBinder.FIRST_CALL_TRANSACTION + 1
    const val TX_AUTO_ADVANCE = IBinder.FIRST_CALL_TRANSACTION + 2
    const val TX_CLIP_LEARN = IBinder.FIRST_CALL_TRANSACTION + 3
    const val TX_ROUTE_HEALTH = IBinder.FIRST_CALL_TRANSACTION + 4
    const val TX_BELL_SELFTEST = IBinder.FIRST_CALL_TRANSACTION + 5
    const val TX_DISPATCH_CLI = IBinder.FIRST_CALL_TRANSACTION + 6
    const val TX_PROBE_DUAL_NODES = IBinder.FIRST_CALL_TRANSACTION + 7
    const val TX_CANCEL_IN_FLIGHT = IBinder.FIRST_CALL_TRANSACTION + 8
    const val TX_QAL_BENCHMARKS = IBinder.FIRST_CALL_TRANSACTION + 9
    const val TX_QAL_SIMULATOR = IBinder.FIRST_CALL_TRANSACTION + 10

    val json: Json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
    }
}

@Serializable
data class ParcelAdvanceEnvelope(
    val proposedSteps: List<BrokerAdvanceStepSpec>,
    val surfaceTrust: BrokerSurfaceTrust,
    val preferBetaTunnel: Boolean,
    val allowUnpinnedBetaPerRequest: Boolean = false,
    val targetPackage: String = "org.osiris.android"
)

@Serializable
data class ParcelClipLearnEnvelope(
    val rawClipText: String,
    val isExtraSensitiveFlagSet: Boolean,
    val isCurrentFieldSensitive: Boolean,
    val consentGranted: Boolean,
    val targetPackage: String
)

@Serializable
data class ParcelCliDispatchEnvelope(
    val intent: OsirisTaskIntent,
    val intentDigestSha256: String,
    val hmacKeyHex: String
)

@Serializable
data class ParcelQalBenchmarksEnvelope(
    val orgId: String,
    val bearerJwt: String
)

@Serializable
data class ParcelQalSimEnvelope(
    val qasmSource: String,
    val shots: Int,
    val seed: Int,
    val explicitUserTap: Boolean,
    val isRedactedSensitiveField: Boolean
)

/** Fast in-process IBinder wrapper used when service & client share a VM, while supporting raw Parcel transact too. */
interface LocalBrokerBinder : IBinder {
    val localGateway: OsirisBrokerGateway
}

class KeyboardBrokerBinderClient(
    private val hostPackageOverride: String = "org.osiris.android"
) : OsirisBrokerGateway {

    @Volatile
    private var boundBinder: IBinder? = null

    @Volatile
    private var directOverrideGateway: OsirisBrokerGateway? = null

    @Volatile
    var latestRouteHealth: RouteHealthSnapshot = RouteHealthSnapshot()
        private set

    private var isBoundRegistered = false

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
            boundBinder = service
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            boundBinder = null
        }
    }

    fun setTestGatewayOverride(gateway: OsirisBrokerGateway?) {
        directOverrideGateway = gateway
    }

    fun bind(context: Context): Boolean {
        val targetPkg = if (context.packageName.startsWith("org.osiris.android")) {
            "org.osiris.android"
        } else {
            hostPackageOverride
        }
        val intent = Intent(OsirisBrokerGateway.ACTION_BIND_BROKER).apply {
            setPackage(targetPkg)
        }
        return runCatching {
            val ok = context.bindService(intent, connection, Context.BIND_AUTO_CREATE)
            isBoundRegistered = ok
            ok
        }.getOrDefault(false)
    }

    fun unbind(context: Context) {
        if (isBoundRegistered) {
            runCatching { context.unbindService(connection) }
            isBoundRegistered = false
        }
        boundBinder = null
    }

    private fun activeLocalGatewayOrNull(): OsirisBrokerGateway? {
        directOverrideGateway?.let { return it }
        (boundBinder as? LocalBrokerBinder)?.let { return it.localGateway }
        return null
    }

    private fun transactJson(txCode: Int, requestJson: String): String? {
        val binder = boundBinder ?: return null
        val data = Parcel.obtain()
        val reply = Parcel.obtain()
        return try {
            data.writeInterfaceToken(BrokerBinderProtocol.DESCRIPTOR)
            data.writeString(requestJson)
            val ok = binder.transact(txCode, data, reply, 0)
            if (!ok) return null
            reply.readException()
            reply.readString()
        } catch (_: Throwable) {
            null
        } finally {
            reply.recycle()
            data.recycle()
        }
    }

    override suspend fun enhance(request: BrokerEnhanceRequest): BrokerEnhanceResult {
        if (request.isRedactedSensitiveField) {
            return BrokerEnhanceResult(
                succeeded = false,
                reviewedInsertText = "",
                failureSummary = "Blocked: sensitive/password field stays dark (NEXUS Invariant 2)"
            )
        }
        activeLocalGatewayOrNull()?.let { gw ->
            return gw.enhance(request)
        }
        return withContext(Dispatchers.IO) {
            val rawReply = transactJson(
                BrokerBinderProtocol.TX_ENHANCE,
                BrokerBinderProtocol.json.encodeToString(request)
            )
            if (rawReply != null) {
                runCatching {
                    BrokerBinderProtocol.json.decodeFromString<BrokerEnhanceResult>(rawReply)
                }.getOrElse { err ->
                    BrokerEnhanceResult(
                        succeeded = false,
                        reviewedInsertText = "",
                        failureSummary = "Broker IPC decode error: ${err.message}"
                    )
                }
            } else {
                BrokerEnhanceResult(
                    succeeded = false,
                    reviewedInsertText = "",
                    failureSummary = "OSIRIS Broker service unbound — open OSIRIS app to initialize signature-guarded broker"
                )
            }
        }
    }

    override suspend fun runBoundedAutoAdvance(
        proposedSteps: List<BrokerAdvanceStepSpec>,
        surfaceTrust: BrokerSurfaceTrust,
        preferBetaTunnel: Boolean,
        allowUnpinnedBetaPerRequest: Boolean,
        targetPackage: String,
        onStepProgress: (BrokerAdvanceStepOutcome, Int) -> Unit
    ): BrokerAdvanceResult {
        activeLocalGatewayOrNull()?.let { gw ->
            return gw.runBoundedAutoAdvance(
                proposedSteps = proposedSteps,
                surfaceTrust = surfaceTrust,
                preferBetaTunnel = preferBetaTunnel,
                allowUnpinnedBetaPerRequest = allowUnpinnedBetaPerRequest,
                targetPackage = targetPackage,
                onStepProgress = onStepProgress
            )
        }
        return withContext(Dispatchers.IO) {
            val env = ParcelAdvanceEnvelope(
                proposedSteps = proposedSteps,
                surfaceTrust = surfaceTrust,
                preferBetaTunnel = preferBetaTunnel,
                allowUnpinnedBetaPerRequest = allowUnpinnedBetaPerRequest,
                targetPackage = targetPackage
            )
            val rawReply = transactJson(
                BrokerBinderProtocol.TX_AUTO_ADVANCE,
                BrokerBinderProtocol.json.encodeToString(env)
            )
            if (rawReply != null) {
                runCatching {
                    val res = BrokerBinderProtocol.json.decodeFromString<BrokerAdvanceResult>(rawReply)
                    res.steps.forEach { st -> onStepProgress(st, 0) }
                    res
                }.getOrElse { err ->
                    BrokerAdvanceResult(
                        succeeded = false,
                        reviewedInsertText = "",
                        steps = emptyList(),
                        haltReason = "BROKER_IPC_ERROR:${err.message}"
                    )
                }
            } else {
                BrokerAdvanceResult(
                    succeeded = false,
                    reviewedInsertText = "",
                    steps = listOf(
                        BrokerAdvanceStepOutcome(
                            index = 1,
                            label = "Broker Bind",
                            disposition = BrokerGapDisposition.BLOCKED,
                            actionFingerprint = "",
                            eventHash = "",
                            outputText = "",
                            routedSubstrate = "unbound"
                        )
                    ),
                    haltReason = "OSIRIS_BROKER_UNBOUND"
                )
            }
        }
    }

    override fun submitExplicitClipForLearning(
        rawClipText: String,
        isExtraSensitiveFlagSet: Boolean,
        isCurrentFieldSensitive: Boolean,
        consentGranted: Boolean,
        targetPackage: String
    ): BrokerClipLearnOutcome {
        if (!consentGranted || isExtraSensitiveFlagSet || isCurrentFieldSensitive) {
            return BrokerClipLearnOutcome(
                accepted = false,
                statusLabel = "REJECTED_NO_CONSENT_OR_SENSITIVE"
            )
        }
        activeLocalGatewayOrNull()?.let { gw ->
            return gw.submitExplicitClipForLearning(
                rawClipText,
                isExtraSensitiveFlagSet,
                isCurrentFieldSensitive,
                consentGranted,
                targetPackage
            )
        }
        val env = ParcelClipLearnEnvelope(
            rawClipText = rawClipText,
            isExtraSensitiveFlagSet = isExtraSensitiveFlagSet,
            isCurrentFieldSensitive = isCurrentFieldSensitive,
            consentGranted = consentGranted,
            targetPackage = targetPackage
        )
        val rawReply = transactJson(
            BrokerBinderProtocol.TX_CLIP_LEARN,
            BrokerBinderProtocol.json.encodeToString(env)
        ) ?: return BrokerClipLearnOutcome(accepted = false, statusLabel = "BROKER_UNBOUND")
        return runCatching {
            BrokerBinderProtocol.json.decodeFromString<BrokerClipLearnOutcome>(rawReply)
        }.getOrDefault(BrokerClipLearnOutcome(accepted = false, statusLabel = "IPC_DECODE_FAILED"))
    }

    override suspend fun probeRouteHealth(forceBetaChallenge: Boolean): RouteHealthSnapshot {
        val snap = activeLocalGatewayOrNull()?.probeRouteHealth(forceBetaChallenge)
            ?: withContext(Dispatchers.IO) {
                val raw = transactJson(
                    BrokerBinderProtocol.TX_ROUTE_HEALTH,
                    if (forceBetaChallenge) "true" else "false"
                )
                raw?.let {
                    runCatching { BrokerBinderProtocol.json.decodeFromString<RouteHealthSnapshot>(it) }.getOrNull()
                } ?: RouteHealthSnapshot(checkedAtEpochMs = System.currentTimeMillis())
            }
        latestRouteHealth = snap
        return snap
    }

    override suspend fun runBellParitySelfTest(): BrokerBellSelfTestResult {
        activeLocalGatewayOrNull()?.let { return it.runBellParitySelfTest() }
        return withContext(Dispatchers.IO) {
            val raw = transactJson(BrokerBinderProtocol.TX_BELL_SELFTEST, "{}")
            raw?.let {
                runCatching { BrokerBinderProtocol.json.decodeFromString<BrokerBellSelfTestResult>(it) }.getOrNull()
            } ?: BrokerBellSelfTestResult(ok = false, errorSummary = "OSIRIS Broker unbound")
        }
    }

    override suspend fun fetchRecentQalBenchmarks(orgId: String, bearerJwt: String): List<QalBenchmarkCitation> {
        activeLocalGatewayOrNull()?.let { return it.fetchRecentQalBenchmarks(orgId, bearerJwt) }
        return withContext(Dispatchers.IO) {
            val env = ParcelQalBenchmarksEnvelope(orgId = orgId, bearerJwt = bearerJwt)
            val raw = transactJson(
                BrokerBinderProtocol.TX_QAL_BENCHMARKS,
                BrokerBinderProtocol.json.encodeToString(env)
            )
            raw?.let {
                runCatching { BrokerBinderProtocol.json.decodeFromString<List<QalBenchmarkCitation>>(it) }.getOrNull()
            }.orEmpty()
        }
    }

    override suspend fun runQasmOnQalSimulator(
        qasmSource: String,
        shots: Int,
        seed: Int,
        explicitUserTap: Boolean,
        isRedactedSensitiveField: Boolean
    ): QalSimulatorDispatchResult {
        if (!explicitUserTap || isRedactedSensitiveField) {
            return QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorCode = OsirisErrorCode.ERR_PRIVACY_REDACTED_FIELD,
                errorSummary = "Explicit user tap on a non-sensitive field is required"
            )
        }
        activeLocalGatewayOrNull()?.let {
            return it.runQasmOnQalSimulator(qasmSource, shots, seed, explicitUserTap, isRedactedSensitiveField)
        }
        return withContext(Dispatchers.IO) {
            val env = ParcelQalSimEnvelope(qasmSource, shots, seed, explicitUserTap, isRedactedSensitiveField)
            val raw = transactJson(
                BrokerBinderProtocol.TX_QAL_SIMULATOR,
                BrokerBinderProtocol.json.encodeToString(env)
            )
            raw?.let {
                runCatching { BrokerBinderProtocol.json.decodeFromString<QalSimulatorDispatchResult>(it) }.getOrNull()
            } ?: QalSimulatorDispatchResult(
                ok = false,
                mode = "sim",
                errorSummary = "OSIRIS Broker unbound"
            )
        }
    }

    override fun probeDualNodeStatus(): DualNodeProbeSnapshot {
        activeLocalGatewayOrNull()?.let { return it.probeDualNodeStatus() }
        val raw = transactJson(BrokerBinderProtocol.TX_PROBE_DUAL_NODES, "{}") ?: return DualNodeProbeSnapshot(
            checkedAtEpochMs = System.currentTimeMillis()
        )
        return runCatching {
            BrokerBinderProtocol.json.decodeFromString<DualNodeProbeSnapshot>(raw)
        }.getOrDefault(DualNodeProbeSnapshot(checkedAtEpochMs = System.currentTimeMillis()))
    }

    override fun dispatchConfirmedIntent(
        intent: OsirisTaskIntent,
        intentDigestSha256: String,
        hmacKey: ByteArray
    ): DispatchOutcome {
        activeLocalGatewayOrNull()?.let { return it.dispatchConfirmedIntent(intent, intentDigestSha256, hmacKey) }
        val hexKey = hmacKey.joinToString("") { "%02x".format(it) }
        val env = ParcelCliDispatchEnvelope(intent, intentDigestSha256, hexKey)
        val raw = transactJson(
            BrokerBinderProtocol.TX_DISPATCH_CLI,
            BrokerBinderProtocol.json.encodeToString(env)
        ) ?: return DispatchOutcome(
            ok = false,
            queuedOffline = true,
            errorSummary = "OSIRIS Broker unbound"
        )
        return runCatching {
            BrokerBinderProtocol.json.decodeFromString<DispatchOutcome>(raw)
        }.getOrElse { err ->
            DispatchOutcome(ok = false, errorSummary = "Broker IPC decode error: ${err.message}")
        }
    }

    override fun cancelInFlight(taskId: String): Boolean {
        activeLocalGatewayOrNull()?.let { return it.cancelInFlight(taskId) }
        return transactJson(BrokerBinderProtocol.TX_CANCEL_IN_FLIGHT, taskId) == "true"
    }
}
