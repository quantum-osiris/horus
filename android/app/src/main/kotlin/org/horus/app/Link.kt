package org.horus.app

import android.content.Context
import android.os.Build
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Proxy
import java.net.Socket
import java.net.URL
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.Executors
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager

const val LINK_PORT = 8776
private const val USB_HOST = "127.0.0.1"

/** Where HORUS is: a server on this phone (no fingerprint), or a paired PC (pinned certificate). */
data class Endpoint(val host: String, val port: Int, val token: String, val fingerprint: String?) {
    val paired get() = fingerprint != null

    fun open(path: String): HttpURLConnection {
        val url = URL("${if (paired) "https" else "http"}://$host:$port$path")
        val http = url.openConnection(Proxy.NO_PROXY) as HttpURLConnection
        if (http is HttpsURLConnection) {
            http.sslSocketFactory = pinned(fingerprint!!).socketFactory
            // The pinned certificate is the PC's identity; its address changes with the network.
            http.setHostnameVerifier { _, _ -> true }
        }
        http.instanceFollowRedirects = false
        http.connectTimeout = 5_000
        http.setRequestProperty("Authorization", "Bearer $token")
        return http
    }

    fun save(context: Context) = context.getSharedPreferences("horus", Context.MODE_PRIVATE).edit()
        .putString("host", host).putInt("port", port).putString("token", token)
        .putString("fingerprint", fingerprint).apply()

    companion object {
        fun load(context: Context): Endpoint? {
            val p = context.getSharedPreferences("horus", Context.MODE_PRIVATE)
            val token = p.getString("token", "").orEmpty()
            if (token.isEmpty()) return null
            return Endpoint(p.getString("host", "127.0.0.1")!!, p.getInt("port", 8775), token, p.getString("fingerprint", null))
        }
    }
}

private fun sha256(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).hex()
private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }

private fun pinned(fingerprint: String): SSLContext {
    val trust = object : X509TrustManager {
        override fun checkServerTrusted(chain: Array<out X509Certificate>, type: String) {
            if (sha256(chain.first().encoded) != fingerprint) throw CertificateException("Not the paired PC")
        }
        override fun checkClientTrusted(chain: Array<out X509Certificate>, type: String) = throw CertificateException()
        override fun getAcceptedIssuers() = emptyArray<X509Certificate>()
    }
    return SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
}

/**
 * The fingerprint a host presents, used only to start pairing. Nothing secret is sent on this
 * connection: the pairing code then proves both ends saw this same certificate.
 */
@Suppress("CustomX509TrustManager", "TrustAllX509TrustManager")
private fun presentedBy(host: String, port: Int): String? {
    val look = object : X509TrustManager {
        override fun checkServerTrusted(chain: Array<out X509Certificate>, type: String) {}
        override fun checkClientTrusted(chain: Array<out X509Certificate>, type: String) = throw CertificateException()
        override fun getAcceptedIssuers() = emptyArray<X509Certificate>()
    }
    return runCatching {
        val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf(look), null) }
        Socket().use { raw ->
            raw.connect(InetSocketAddress(host, port), 1_500)
            raw.soTimeout = 4_000
            (context.socketFactory.createSocket(raw, host, port, true) as SSLSocket).use {
                it.startHandshake()
                sha256((it.session.peerCertificates.first() as X509Certificate).encoded)
            }
        }
    }.getOrNull()
}

/** Every other host in [own]'s IPv4 subnet, capped at a /22 (1,022 hosts) so a scan stays short. */
fun subnetHosts(own: String, prefixLength: Int): List<String> {
    val bits = prefixLength.coerceIn(22, 30)
    val address = own.split('.').fold(0L) { total, part -> (total shl 8) or part.toLong() }
    val mask = (0xFFFFFFFFL shl (32 - bits)) and 0xFFFFFFFFL
    val network = address and mask
    val broadcast = network or (mask xor 0xFFFFFFFFL)
    return (network + 1 until broadcast).filter { it != address }
        .map { "${it shr 24 and 255}.${it shr 16 and 255}.${it shr 8 and 255}.${it and 255}" }
}

/** Hosts on the phone's own networks (its Wi-Fi and its hotspot) that answer on the link port. */
fun nearby(port: Int = LINK_PORT): List<String> {
    val mine = NetworkInterface.getNetworkInterfaces().asSequence()
        .filter { it.isUp && !it.isLoopback && (it.name.startsWith("wlan") || it.name.startsWith("swlan") || it.name.startsWith("ap")) }
        .flatMap { it.interfaceAddresses.asSequence() }
        .filter { it.address is Inet4Address && it.address.isSiteLocalAddress }
        .mapNotNull { own -> own.address.hostAddress?.let { it to own.networkPrefixLength.toInt() } }.toList()
    val pool = Executors.newFixedThreadPool(64)
    try {
        return mine.flatMap { (own, prefixLength) -> subnetHosts(own, prefixLength) }.distinct().map { host ->
            host to pool.submit<Boolean> {
                runCatching { Socket().use { it.connect(InetSocketAddress(host, port), 500) }; true }.getOrDefault(false)
            }
        }.filter { it.second.get() }.map { it.first }
    } finally {
        pool.shutdown()
    }
}

/** Pairs with the PC showing [code]. Blocking; run off the main thread. */
fun pair(code: String, address: String): Endpoint {
    val plain = code.uppercase().filter { it.isLetterOrDigit() }
    fun proof(side: String, nonce: String, fingerprint: String) = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(plain.toByteArray(), "HmacSHA256"))
        doFinal("$side|$nonce|$fingerprint".toByteArray()).hex()
    }
    val hosts = if (address.isBlank()) candidates(LINK_PORT) else sequenceOf(address.trim())
    var problem = "No PC found. Is HORUS open with /pair showing, and did windows-link run on the PC?"
    for (host in hosts) {
        val fingerprint = presentedBy(host, LINK_PORT) ?: continue
        val nonce = ByteArray(16).also { SecureRandom().nextBytes(it) }.hex()
        val http = Endpoint(host, LINK_PORT, "", fingerprint).open("/pair")
        try {
            http.requestMethod = "POST"
            http.doOutput = true
            http.readTimeout = 10_000
            val body = JSONObject().put("nonce", nonce).put("name", Build.MODEL)
                .put("proof", proof("client", nonce, fingerprint))
            http.outputStream.use { it.write(body.toString().toByteArray()) }
            val ok = http.responseCode == 200
            val text = (if (ok) http.inputStream else http.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            val reply = JSONObject(text.ifBlank { "{}" })
            if (!ok) {
                problem = reply.optString("error", "HTTP ${http.responseCode}")
            } else if (reply.optString("proof") != proof("server", nonce, fingerprint)) {
                problem = "That computer does not know the code. Not paired."
            } else {
                return Endpoint(host, LINK_PORT, reply.getString("token"), fingerprint)
            }
        } finally {
            http.disconnect()
        }
    }
    throw IOException(problem)
}

/** The USB cable first (the PC forwards the port to the phone with `adb reverse`), then the network. */
private fun candidates(port: Int): Sequence<String> = sequenceOf(USB_HOST) + sequence { yieldAll(nearby(port)) }

/** The same PC at a new address, after the network changed. Only the pinned certificate counts. */
fun rediscover(old: Endpoint): Endpoint? =
    candidates(old.port).firstOrNull { presentedBy(it, old.port) == old.fingerprint }?.let { old.copy(host = it) }
