// SPDX-License-Identifier: Apache-2.0
package org.horus.app

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.horus.dnalang.Workbench
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class OpenQuantumReviewTest {
    private val id = "11111111-1111-4111-8111-111111111111"
    private val request = "22222222-2222-4222-8222-222222222222"
    private val org = "33333333-3333-4333-8333-333333333333"
    private val backend = OpenQuantumBackend(id, "Test", "qpu")
    private val qasm = "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0],q[1];\nc = measure q;"
    private val compiled = requireNotNull(Workbench.compile(qasm).compiled)
    private val hash = HorusQuantumEngine.sha256Hex(compiled.qasm)
    private val response = buildJsonObject {
        put("requestId", request)
        put("backend", id)
        put("organization", org)
        put("name", backend.name)
        put("type", backend.type)
        put("shots", 256)
        put("plan", "private")
        put("priority", "standard")
        put("stage", "PREVIEW")
        put("qasmSha256", hash)
        put("quoteSha256", "a".repeat(64))
        put("credits", 18)
        put("expiresAt", 1000)
    }

    private fun review(json: JsonObject = response) = OpenQuantumReview.read(json, backend, 256, hash)

    @Test fun labDraftUsesCurrentCompilationAndExactUploadedBytes() {
        assertTrue(QuantumLabPolicy.draft(qasm))
        val state = WorkbenchState(qasm, "shared.qasm", compilation = Workbench.compile(qasm), compiledSource = qasm)
        assertEquals(compiled.qasm, state.current!!.compiled!!.qasm)
        assertNull(state.copy(source = "$qasm\n").current)
        val quote = review()
        assertEquals("horus open-quantum approve $request", quote.command(999))
        assertNull(quote.command(1000))
        assertEquals(18L, quote.credits)
    }

    @Test fun conflictingCatalogRowsAndUntrustedPreviewsAreRejected() {
        val row = buildJsonObject { put("id", id); put("name", backend.name); put("type", backend.type) }
        val catalog = buildJsonObject { put("backends", buildJsonArray { add(row) }) }
        assertEquals(listOf(backend), OpenQuantumBackend.catalog(catalog))
        assertThrows(IllegalArgumentException::class.java) {
            OpenQuantumBackend.catalog(buildJsonObject { put("backends", buildJsonArray { add(row); add(row) }) })
        }
        for ((field, value) in listOf(
            "type" to JsonPrimitive("simulator"), "plan" to JsonPrimitive("public"),
            "priority" to JsonPrimitive("express"), "shots" to JsonPrimitive(512),
            "credits" to JsonPrimitive(-1), "credits" to JsonPrimitive("0"),
            "requestId" to JsonPrimitive("$request && echo unsafe"), "backend" to JsonPrimitive(org),
            "qasmSha256" to JsonPrimitive("c".repeat(64)), "stage" to JsonPrimitive("SUBMITTED"),
        )) {
            assertThrows(IllegalArgumentException::class.java) { review(JsonObject(response + (field to value))) }
        }
    }

    @Test fun statusIsRequestBoundAndReportsUncertainOrUnrecordedOutcomes() {
        val quote = review()
        fun status(stage: String, key: String = request) = buildJsonObject {
            put("stage", stage)
            put("requestId", key)
        }
        assertThrows(IllegalArgumentException::class.java) { quote.refresh(status("SUBMITTED")) }
        assertThrows(IllegalArgumentException::class.java) { quote.refresh(status("DECLINED", id)) }
        assertThrows(IllegalArgumentException::class.java) { quote.refresh(status("COMPLETE")) }
        for (stage in listOf("APPROVED", "UNKNOWN", "DECLINED", "BLOCKED", "EXPIRED", "CHANGED")) {
            assertNull(quote.refresh(status(stage)).command(999))
        }
        assertTrue(quote.refresh(status("UNKNOWN")).pendingSync)
        val result = JsonObject(status("SUBMITTED") + ("jobId" to JsonPrimitive(org)))
        val submitted = quote.refresh(result)
        assertTrue(submitted.pendingSync)
        assertNull(submitted.command(999))
        assertThrows(IllegalArgumentException::class.java) { submitted.refresh(status("PREVIEW")) }
        val synced = submitted.refresh(JsonObject(result + ("receiptSha256" to JsonPrimitive("b".repeat(64)))))
        assertFalse(synced.pendingSync)
        assertEquals(org, synced.job)
    }
}
