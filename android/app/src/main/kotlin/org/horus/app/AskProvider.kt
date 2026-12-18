package org.horus.app

import android.content.ContentProvider
import android.content.ContentValues
import android.net.Uri
import android.os.Bundle
import org.json.JSONObject
import java.net.ConnectException

/**
 * Lets the HORUS keyboard, which has no network access, ask the local server.
 * The manifest admits only apps signed with this app's key. The token stays here.
 */
class AskProvider : ContentProvider() {
    override fun call(method: String, arg: String?, extras: Bundle?): Bundle {
        val text = arg.orEmpty().take(4000)
        val system = when (method) {
            "ask" -> "Answer briefly and plainly. Reply with the answer only."
            "fix" -> "Correct spelling, grammar and punctuation. Keep the meaning, tone, code and commands. Reply with the corrected text only."
            else -> return reply(error = "Unknown request")
        }
        val endpoint = Endpoint.load(requireNotNull(context))
            ?: return reply(error = "Open the HORUS app and connect first")
        return try {
            val http = endpoint.open("/api/infer")
            http.readTimeout = 120_000
            http.requestMethod = "POST"
            http.doOutput = true
            http.setRequestProperty("Content-Type", "application/json")
            val body = JSONObject().put("prompt", text).put("system_prompt", system).put("max_tokens", 400)
            http.outputStream.use { it.write(body.toString().toByteArray()) }
            val ok = http.responseCode in 200..299
            val raw = (if (ok) http.inputStream else http.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            val json = if (raw.startsWith("{")) JSONObject(raw) else JSONObject()
            http.disconnect()
            when {
                !ok -> reply(error = json.optString("error", "HORUS answered HTTP ${http.responseCode}"))
                // A fixture is a canned stand-in, not a model's answer.
                json.optBoolean("is_fixture") -> reply(error = "No model is running for HORUS")
                json.optString("text").isBlank() -> reply(error = "The model returned nothing")
                else -> reply(text = json.getString("text").trim())
            }
        } catch (e: ConnectException) {
            reply(error = if (endpoint.paired) "Cannot reach your PC. Open the HORUS app once." else "HORUS is not running on this phone")
        } catch (e: Exception) {
            reply(error = e.message ?: e.javaClass.simpleName)
        }
    }

    private fun reply(text: String? = null, error: String? = null) =
        Bundle().apply { putString("text", text); putString("error", error) }

    override fun onCreate() = true
    override fun query(uri: Uri, p: Array<out String>?, s: String?, a: Array<out String>?, o: String?) = null
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
}
