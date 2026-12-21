package org.osiris.android.sdk

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HorusUnifiedSdkTest {

    @Test
    fun `auto capability routes heavy engineering and simulation to Beta when online`() {
        val beta = HorusNodeEndpoint("127.0.0.1", 8776, "tok_beta", "fp_1234")
        val alpha = HorusNodeEndpoint("127.0.0.1", 8775, "tok_alpha", null)

        val engDecision = HorusSubstrateRouter.decide(
            mode = SubstrateRoutingMode.AUTO_CAPABILITY,
            capability = WorkloadCapability.REPOSITORY_ENGINEERING,
            betaEndpoint = beta,
            betaReachable = true,
            alphaHorusEndpoint = alpha,
            alphaHorusReachable = true,
            alphaOllamaReachable = true,
        )
        assertEquals(ExecutionAdapterType.NODE_BETA_REMOTE, engDecision.target)
        assertEquals(beta, engDecision.endpoint)
        assertFalse(engDecision.queuedOffline)

        val chatDecision = HorusSubstrateRouter.decide(
            mode = SubstrateRoutingMode.AUTO_CAPABILITY,
            capability = WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT,
            betaEndpoint = beta,
            betaReachable = true,
            alphaHorusEndpoint = alpha,
            alphaHorusReachable = true,
            alphaOllamaReachable = true,
        )
        assertEquals(ExecutionAdapterType.NODE_ALPHA_LOCAL, chatDecision.target)
        assertEquals(alpha, chatDecision.endpoint)
    }

    @Test
    fun `disconnection queues offline draft without cloud fallback`() {
        val beta = HorusNodeEndpoint("127.0.0.1", 8776, "tok_beta", "fp_1234")
        val offline = HorusSubstrateRouter.decide(
            mode = SubstrateRoutingMode.AUTO_CAPABILITY,
            capability = WorkloadCapability.REPOSITORY_ENGINEERING,
            betaEndpoint = beta,
            betaReachable = false,
            alphaHorusEndpoint = null,
            alphaHorusReachable = false,
            alphaOllamaReachable = false,
        )
        assertTrue(offline.queuedOffline)

        val drafts = listOf(
            OfflineMissionDraft(
                draftId = "d1",
                dedupKey = "k1",
                title = "Repair parser",
                objective = "Preserve user edits across reconnect",
                createdAtEpochMs = 1700000000L,
            )
        )
        val encoded = OfflineDraftCodec.encodeList(drafts)
        val decoded = OfflineDraftCodec.decodeList(encoded)
        assertEquals(1, decoded.size)
        assertEquals("Repair parser", decoded.first().title)
    }

    @Test
    fun `local only policy never selects Node Beta even when Beta is online`() {
        val beta = HorusNodeEndpoint("127.0.0.1", 8776, "tok_beta", "fp_1234")
        val localOllama = HorusSubstrateRouter.decide(
            mode = SubstrateRoutingMode.NODE_ALPHA_LOCAL_ONLY,
            capability = WorkloadCapability.LIGHTWEIGHT_TEXT_OR_CHAT,
            betaEndpoint = beta,
            betaReachable = true,
            alphaHorusEndpoint = null,
            alphaHorusReachable = false,
            alphaOllamaReachable = true,
        )
        assertEquals(ExecutionAdapterType.NODE_ALPHA_LOCAL, localOllama.target)
        assertTrue(localOllama.useDirectLocalOllama)
    }

    @Test
    fun `subnetHosts caps scan range at slash 22 and excludes own address`() {
        val hosts = HorusDiscovery.subnetHosts("192.168.1.42", 24)
        assertEquals(253, hosts.size)
        assertFalse("192.168.1.42" in hosts)
        assertNotNull(hosts.firstOrNull { it == "192.168.1.1" })

        val capped = HorusDiscovery.subnetHosts("10.0.0.5", 16)
        assertEquals(1021, capped.size)
    }
}
