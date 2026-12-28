package org.osiris.android.ime.clipboard

/**
 * Spots text that is obviously a secret, so it is never saved to the clip history or sent as
 * context. Pure Kotlin.
 *
 * Password managers mark their copies as sensitive, and those are skipped before this runs. This
 * catches what arrives unmarked: keys copied from a console, .env lines, one-time codes, card
 * numbers. It recognises known shapes, so it can miss a secret that looks like ordinary words.
 */
object ClipSecretFilter {

    private val PRIVATE_KEY = Regex("""-----BEGIN [A-Z0-9 ]*PRIVATE KEY""")
    private val KNOWN_TOKEN = Regex(
        """\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}""" +
            """|sk-[A-Za-z0-9_-]{20,}|sk_(live|test)_[A-Za-z0-9]{16,}|rk_live_[A-Za-z0-9]{16,}""" +
            """|AIza[0-9A-Za-z_-]{30,}|ya29\.[0-9A-Za-z_-]{20,}|(AKIA|ASIA)[0-9A-Z]{16}""" +
            """|xox[abprs]-[A-Za-z0-9-]{10,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{30,}|npg_[A-Za-z0-9]{10,}""" +
            """|sb_(secret|publishable)_[A-Za-z0-9_-]{16,}|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.)"""
    )

    /** FOO_TOKEN=abc123…, "api_key": "…": a value with a digit in it, not a variable or a call. */
    private val ASSIGNED_KEY = Regex(
        """(?i)[A-Z0-9_.-]*(api[_-]?key|secret|token|access[_-]?key|private[_-]?key)["']?\s*[:=]\s*["']?""" +
            """(?=[^\s"'()$<{]*\d)[^\s"'()$<{]{8,}"""
    )
    private val ASSIGNED_PASSWORD = Regex("""(?i)\b(password|passwd|pwd|passphrase)["']?\s*[:=]\s*["']?[^\s"'()$<{]{6,}""")
    private val BEARER = Regex("""(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}""")
    private val URL_WITH_LOGIN = Regex("""\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@""", RegexOption.IGNORE_CASE)
    private val URL_WITH_TOKEN = Regex(
        """(?i)[?&#](access_token|id_token|token|api_?key|key|secret|password|sig|signature|auth|code)=[^&\s]{12,}"""
    )
    private val ONE_TIME_CODE = Regex("""\d{3}[ -]?\d{3}|\d{4,8}|[A-Z]-\d{4,8}""")
    private val CODE_MESSAGE = Regex(
        """(?i)\b(code|otp|passcode|pin)\b[^0-9\n]{0,20}\b(\d{3}[ -]\d{3}|\d{4,8})\b|\b(\d{3}[ -]\d{3}|\d{4,8})\b.{0,40}\b(code|otp|passcode)\b"""
    )
    private val CODE_PURPOSE = Regex(
        """(?i)\b(verif\w+|security code|one[- ]?time|log ?in|sign[- ]?in|otp|2fa|passcode|confirm\w*)\b"""
    )
    private val SSN = Regex("""\b\d{3}-\d{2}-\d{4}\b""")
    private val CARD = Regex("""(?<![\d.])\d(?:[ -]?\d){12,18}(?![\d.])""")
    private val HEX = Regex("""[0-9a-fA-F]+""")

    /** Why this text is not saved, in the operator's words; null when nothing looks secret. */
    fun reason(text: String): String? {
        val t = text.trim()
        return when {
            PRIVATE_KEY.containsMatchIn(t) -> "a private key"
            KNOWN_TOKEN.containsMatchIn(t) || BEARER.containsMatchIn(t) || ASSIGNED_KEY.containsMatchIn(t) ||
                URL_WITH_TOKEN.containsMatchIn(t) -> "an access key"
            ASSIGNED_PASSWORD.containsMatchIn(t) || URL_WITH_LOGIN.containsMatchIn(t) -> "a password"
            ONE_TIME_CODE.matches(t) -> "a one-time code"
            t.length <= 300 && CODE_MESSAGE.containsMatchIn(t) && CODE_PURPOSE.containsMatchIn(t) -> "a one-time code"
            SSN.containsMatchIn(t) -> "an ID number"
            CARD.findAll(t).any { isCardNumber(it.value) } -> "a card number"
            looksRandom(t) -> "an access key"
            else -> null
        }
    }

    private fun isCardNumber(raw: String): Boolean {
        val digits = raw.filter { it.isDigit() }
        if (digits.length !in 13..19 || digits[0] !in "3456") return false
        val sum = digits.reversed().mapIndexed { i, c ->
            val d = c.digitToInt()
            if (i % 2 == 0) d else (d * 2).let { if (it > 9) it - 9 else it }
        }.sum()
        return sum % 10 == 0
    }

    /**
     * One long unbroken word that keeps switching between capitals, small letters and digits.
     * Hex (a commit, a checksum) is fine, and so are camelCase names, which switch less often.
     */
    private fun looksRandom(t: String): Boolean {
        if (t.length !in 24..512 || HEX.matches(t)) return false
        if (t.any { it.isWhitespace() || it in "/:\\.()[]{}@" }) return false
        if (t.count { it.isDigit() } < 3 || t.none { it.isUpperCase() } || t.none { it.isLowerCase() }) return false
        fun kind(c: Char) = if (c.isDigit()) 0 else if (c.isUpperCase()) 1 else if (c.isLowerCase()) 2 else 3
        return t.zipWithNext().count { (a, b) -> kind(a) != kind(b) } >= t.length * 0.45
    }
}
