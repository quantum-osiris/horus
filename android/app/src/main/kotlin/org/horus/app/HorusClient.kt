package org.horus.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.util.UUID

/** The session API of HORUS, on this phone or on the paired PC. Blocking calls; run them off the main thread. */
class HorusClient(private val context: Context, @Volatile private var endpoint: Endpoint) {

    class Refused(val code: String, message: String) : IOException(message)

    private fun call(path: String, body: JSONObject? = null): JSONObject = try {
        send(path, body)
    } catch (e: ConnectException) {
        retry(path, body, e)
    } catch (e: NoRouteToHostException) {
        retry(path, body, e)
    } catch (e: SocketTimeoutException) {
        retry(path, body, e)
    }

    /** The PC's address changes with the network and the cable; find it again by its certificate. */
    private fun retry(path: String, body: JSONObject?, cause: IOException): JSONObject {
        // A POST that timed out may have arrived. Sending it again could start the work twice.
        val neverSent = cause is ConnectException || cause is NoRouteToHostException
        if (!endpoint.paired || (body != null && !neverSent)) throw cause
        endpoint = rediscover(endpoint)?.also { it.save(context) }
            ?: throw IOException("Cannot reach your PC. Is HORUS running there, with this phone plugged in or on its Wi-Fi?")
        return send(path, body)
    }

    private fun send(path: String, body: JSONObject?): JSONObject {
        val http = endpoint.open("/api/sessions$path")
        try {
            http.readTimeout = 40_000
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
