package org.osiris.android.sdk

import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class OpenQuantumSdkTest {
    private val id = "11111111-1111-4111-8111-111111111111"
    private val qasm = "OPENQASM 3.0;\nqubit[1] q;\n"

    @Test fun onlyCatalogPreviewAndStatusAreAvailableOnThePhone() {
        val methods = HorusRuntimeSdk::class.java.methods.map { it.name }.filter { it.startsWith("openQuantum") }
        assertEquals(setOf("openQuantumCatalog", "openQuantumPreview", "openQuantumStatus"), methods.toSet())
    }

    @Test fun previewSendsOnlyCompiledCircuitAndSelectionToAuthenticatedHorus() {
        val calls = mutableListOf<String>()
        val bodies = mutableListOf<String>()
        val path = "/api/research/open-quantum"
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { exchange ->
            calls += "${exchange.requestMethod} ${exchange.requestURI} ${exchange.requestHeaders.getFirst("Authorization")}"
            bodies += exchange.requestBody.bufferedReader().readText()
            exchange.sendResponseHeaders(200, 2)
            exchange.responseBody.use { it.write("{}".toByteArray()) }
        }
        server.start()
        try {
            val sdk = HorusRuntimeSdk(HorusNodeEndpoint("127.0.0.1", server.address.port, "test"))
            sdk.openQuantumCatalog()
            sdk.openQuantumPreview(id, 256, qasm, "b".repeat(64))
            sdk.openQuantumStatus(id)
            assertEquals(listOf("GET $path Bearer test", "POST $path Bearer test", "GET $path/$id Bearer test"), calls)
            assertEquals(buildJsonObject {
                put("backend", id)
                put("shots", 256)
                put("qasm", qasm)
                put("sourceSha256", "b".repeat(64))
                put("upload", true)
            }, Json.parseToJsonElement(bodies[1]))
        } finally {
            server.stop(0)
        }
    }

    @Test fun invalidRequestsStopBeforeAnyConnection() {
        val sdk = HorusRuntimeSdk(HorusNodeEndpoint("127.0.0.1", 1, ""))
        assertThrows(IllegalArgumentException::class.java) { sdk.openQuantumCatalog() }
        sdk.endpoint = sdk.endpoint.copy(host = "unencrypted.invalid", token = "test")
        assertThrows(IllegalArgumentException::class.java) { sdk.openQuantumCatalog() }
        sdk.endpoint = sdk.endpoint.copy(host = "127.0.0.1")
        assertThrows(IllegalArgumentException::class.java) { sdk.openQuantumStatus("../$id") }
        for (shots in listOf(-1, 0, 4097)) {
            assertThrows(IllegalArgumentException::class.java) { sdk.openQuantumPreview(id, shots, qasm, "b".repeat(64)) }
        }
        assertThrows(IllegalArgumentException::class.java) { sdk.openQuantumPreview(id, 1, "é".repeat(32769), "b".repeat(64)) }
    }
}
