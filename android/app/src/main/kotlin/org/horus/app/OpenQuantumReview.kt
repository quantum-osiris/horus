// SPDX-License-Identifier: Apache-2.0
package org.horus.app

import java.util.UUID
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long

private val digest = Regex("[0-9a-f]{64}")
private fun JsonObject.text(key: String): String =
    getValue(key).jsonPrimitive.also { require(it.isString) }.content

private fun JsonObject.uuid(key: String): String =
    text(key).also { require(UUID.fromString(it).toString() == it) }

private fun JsonObject.number(key: String): Long =
    getValue(key).jsonPrimitive.also { require(!it.isString) }.long

internal data class OpenQuantumBackend(val id: String, val name: String, val type: String) {
    val label get() = "${if (type == "qpu") "QPU" else "Simulator"} · $name"

    companion object {
        fun catalog(response: JsonObject): List<OpenQuantumBackend> {
            val entries = response.getValue("backends").jsonArray.map {
                val row = it.jsonObject
                val name = row.text("name")
                val type = row.text("type")
                require(name.isNotBlank() && name.none(Char::isISOControl) && type in setOf("qpu", "simulator"))
                OpenQuantumBackend(row.uuid("id"), name, type)
            }
            require(entries.distinctBy { it.id }.size == entries.size)
            return entries
        }
    }
}

internal enum class OpenQuantumStage(val message: String) {
    PREVIEW("Compare the quote hash, circuit and cost in the operator terminal. Refresh here after the decision."),
    EXPIRED("The quote expired. Prepare a fresh quote to continue."),
    APPROVED("Approved. Submission is pending. Refresh this request and avoid resubmitting."),
    SUBMITTED("Job submitted. Completion and measurement results are unverified."),
    UNKNOWN("Submission outcome unknown. Check the provider job list before any further action."),
    DECLINED("The operator declined this request."),
    CHANGED("The quote changed. Review a fresh preview."),
    BLOCKED("Submission blocked. Check the operator terminal for details."),
}

internal data class OpenQuantumReview(
    val id: String,
    val backend: OpenQuantumBackend,
    val organization: String,
    val shots: Int,
    val credits: Long,
    val quoteSha256: String,
    val expiresAt: Long,
    val stage: OpenQuantumStage = OpenQuantumStage.PREVIEW,
    val job: String? = null,
    val receipt: String? = null,
) {
    val pendingSync get() = receipt == null && stage in setOf(OpenQuantumStage.SUBMITTED, OpenQuantumStage.UNKNOWN)

    // Never copy an arbitrary command from a remote response. Only the canonical UUID is interpolated.
    fun command(now: Long): String? = if (stage == OpenQuantumStage.PREVIEW && now < expiresAt)
        "horus open-quantum approve $id" else null

    fun refresh(response: JsonObject): OpenQuantumReview {
        require(response.uuid("requestId") == id)
        val next = OpenQuantumStage.valueOf(response.text("stage"))
        val job = response["jobId"]?.takeUnless { it == JsonNull }?.let { response.uuid("jobId") }
        val receipt = response["receiptSha256"]?.takeUnless { it == JsonNull }?.let { response.text("receiptSha256") }
        require((next == OpenQuantumStage.SUBMITTED) == (job != null))
        require(receipt == null || digest.matches(receipt))
        require(stage == OpenQuantumStage.PREVIEW || next != OpenQuantumStage.PREVIEW)
        return copy(stage = next, job = job, receipt = receipt)
    }

    companion object {
        fun read(response: JsonObject, selected: OpenQuantumBackend, shots: Int, qasmHash: String): OpenQuantumReview {
            require(response.text("stage") == "PREVIEW" && response.uuid("backend") == selected.id)
            require(response.text("name") == selected.name && response.text("type") == selected.type)
            require(response.text("plan") == "private" && response.text("priority") == "standard")
            require(response.text("qasmSha256") == qasmHash && response.number("shots") == shots.toLong())
            val credits = response.number("credits")
            val hash = response.text("quoteSha256")
            require(credits in 0..9007199254740991L && digest.matches(hash))
            return OpenQuantumReview(response.uuid("requestId"), selected, response.uuid("organization"),
                shots, credits, hash, response.number("expiresAt"))
        }
    }
}
