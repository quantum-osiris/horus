package org.horus.app

/** The JavaScript interface belongs exclusively to HORUS's packaged, single-document lab. */
internal object QuantumLabPolicy {
    private const val API = "https://horus-edge-lab.vercel.app/api/"
    private val approvalUrl = Regex(
        """https://nexus\.quantinuum\.com/auth/device/browser\?otp=(?:[A-Za-z0-9._~-]|%[A-Fa-f0-9]{2}){1,256}""",
    )

    fun approval(url: String): Boolean = approvalUrl.matches(url)

    fun request(url: String, method: String, mainFrame: Boolean): Boolean =
        !mainFrame && (method == "POST" || method == "OPTIONS") &&
            (url == "${API}account" || url == "${API}circuits")

    // Only draft text crosses into the IDE. Its normal compiler still validates the entire program.
    fun draft(source: String): Boolean =
        source.length <= 4096 &&
            (source.startsWith("// Research candidate; ideal reference only.\norganism bell_") ||
                source.startsWith("OPENQASM 3.0;\n")) &&
            source.all { it == '\n' || it in ' '..'~' }
}
