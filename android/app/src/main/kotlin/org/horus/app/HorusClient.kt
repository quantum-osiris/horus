package org.horus.app

import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.util.UUID

/** The session API of `horus serve --repo`. Blocking calls; run them off the main thread. */
class HorusClient(private val port: Int, private val token: String) {

    class Refused(val code: String, message: String) : IOException(message)

    private fun call(path: String, body: JSONObject? = null): JSONObject {
        // Loopback only, and never through a proxy: the token must not leave the device.
        val http = URL("http://127.0.0.1:$port/api/sessions$path").openConnection(Proxy.NO_PROXY) as HttpURLConnection
        try {
            http.instanceFollowRedirects = false
            http.connectTimeout = 5_000
            http.readTimeout = 40_000
            http.setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                http.requestMethod = "POST"
                http.doOutput = true
                http.setRequestProperty("Content-Type", "application/json")
                http.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val ok = http.responseCode in 200..299
            val text = (if (ok) http.inputStream else http.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            val json = if (text.startsWith("{")) JSONObject(text) else JSONObject()
            if (!ok) throw Refused(json.optString("code"), json.optString("error", "HTTP ${http.responseCode}"))
            return json
        } finally {
            http.disconnect()
        }
    }

    fun sessions(): JSONObject = call("")

    fun create(repo: String): JSONObject = call("", JSONObject().put("repo", repo))

    fun events(session: String, after: Int, live: Int): JSONObject =
        call("/$session/events?after=$after&live=$live&wait=20")

    /** `task` runs the full engineering procedure; otherwise this is one chat turn. */
    fun send(session: String, text: String, task: Boolean): JSONObject = call(
        "/$session/messages",
        JSONObject().put("text", text).put("kind", if (task) "task" else "chat")
            .put("request_id", UUID.randomUUID().toString().replace("-", "")),
    )

    fun cancel(session: String): JSONObject = call("/$session/cancel", JSONObject())

    fun diff(session: String): JSONObject = call("/$session/diff")
}

fun JSONArray.objects(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }
