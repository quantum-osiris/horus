// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * JSON as plain Kotlin values: Map<String, Any?>, List<Any?>, String, Long, Double, Boolean, null.
 *
 * [canonical] writes the RFC 8785 form that HORUS's Python `jcs_dumps` writes, byte for byte, so a
 * receipt made on the phone can be checked on the PC and the other way round.
 */
object Json {
    private const val MAX_DEPTH = 100
    private const val MAX_SAFE = 9007199254740991L

    class Invalid(message: String) : IllegalArgumentException(message)

    fun canonical(v: Any?): String = StringBuilder().also { write(it, v) }.toString()

    fun digest(v: Any?): String = sha256Hex(canonical(v))

    /** Indented, sorted text for files. A Double keeps its fraction ("1.0"), so a strict reader sees a number of the same type. */
    fun pretty(v: Any?): String = StringBuilder().also { indented(it, v, 0) }.append('\n').toString()

    private fun indented(out: StringBuilder, v: Any?, depth: Int) {
        fun line(d: Int) { out.append('\n'); repeat(d) { out.append(' ') } }
        when {
            v is Double -> { if (!v.isFinite()) throw Invalid("JSON has no NaN or infinity"); out.append(FloatText.repr(v)) }
            v is List<*> && v.isNotEmpty() -> {
                out.append('[')
                v.forEachIndexed { i, x -> if (i > 0) out.append(','); line(depth + 1); indented(out, x, depth + 1) }
                line(depth); out.append(']')
            }
            v is Map<*, *> && v.isNotEmpty() -> {
                out.append('{')
                v.keys.map { it as? String ?: throw Invalid("object keys must be strings") }.sorted().forEachIndexed { i, k ->
                    if (i > 0) out.append(',')
                    line(depth + 1); string(out, k); out.append(": "); indented(out, v[k], depth + 1)
                }
                line(depth); out.append('}')
            }
            else -> write(out, v)
        }
    }

    private fun write(out: StringBuilder, v: Any?) {
        when (v) {
            null -> out.append("null")
            is Boolean -> out.append(v)
            is Int -> out.append(v)
            is Long -> {
                if (v > MAX_SAFE || v < -MAX_SAFE) throw Invalid("integer $v is outside the safe JSON range; use a string")
                out.append(v)
            }
            is Double -> {
                if (!v.isFinite()) throw Invalid("JSON has no NaN or infinity")
                out.append(FloatText.jcs(v))
            }
            is String -> string(out, v)
            is List<*> -> {
                out.append('[')
                v.forEachIndexed { i, x -> if (i > 0) out.append(','); write(out, x) }
                out.append(']')
            }
            is Map<*, *> -> {
                out.append('{')
                // String.compareTo orders by UTF-16 code unit, which is the order RFC 8785 asks for.
                v.keys.map { it as? String ?: throw Invalid("object keys must be strings") }.sorted().forEachIndexed { i, k ->
                    if (i > 0) out.append(',')
                    string(out, k); out.append(':'); write(out, v[k])
                }
                out.append('}')
            }
            else -> throw Invalid("cannot write ${v::class.java.name} as JSON")
        }
    }

    private fun string(out: StringBuilder, s: String) {
        out.append('"')
        for (c in s) when {
            c == '"' -> out.append("\\\"")
            c == '\\' -> out.append("\\\\")
            c == '\b' -> out.append("\\b")
            c == '\t' -> out.append("\\t")
            c == '\n' -> out.append("\\n")
            c == '\u000C' -> out.append("\\f")
            c == '\r' -> out.append("\\r")
            // The last three are HORUS's own choice (bridge_receipts._jcs_string); RFC 8785 leaves them as they are.
            c < ' ' || c == '\u0085' || c == '\u2028' || c == '\u2029' -> out.append("\\u").append(c.code.toString(16).padStart(4, '0'))
            else -> out.append(c)
        }
        out.append('"')
    }

    /** Strict reader: no duplicate keys, no NaN, nothing after the value. Integers stay integers. */
    fun parse(text: String): Any? {
        val r = Reader(text)
        val v = r.value(0)
        r.space()
        if (r.i != text.length) r.fail("unexpected text after the value")
        return v
    }

    private class Reader(val s: String) {
        var i = 0

        fun fail(why: String): Nothing = throw Invalid("$why at character $i")
        fun space() { while (i < s.length && s[i] in " \t\r\n") i++ }
        fun take(c: Char): Boolean { space(); if (i < s.length && s[i] == c) { i++; return true }; return false }

        fun value(depth: Int): Any? {
            if (depth > MAX_DEPTH) fail("nested too deeply")
            space()
            if (i >= s.length) fail("unexpected end")
            return when (s[i]) {
                '{' -> {
                    i++
                    val out = linkedMapOf<String, Any?>()
                    if (take('}')) return out
                    do {
                        space()
                        if (i >= s.length || s[i] != '"') fail("expected a key")
                        val k = string()
                        if (k in out) fail("duplicate key")
                        if (!take(':')) fail("expected ':'")
                        out[k] = value(depth + 1)
                    } while (take(','))
                    if (!take('}')) fail("expected '}'")
                    out
                }
                '[' -> {
                    i++
                    val out = mutableListOf<Any?>()
                    if (take(']')) return out
                    do out += value(depth + 1) while (take(','))
                    if (!take(']')) fail("expected ']'")
                    out
                }
                '"' -> string()
                't' -> word("true", true)
                'f' -> word("false", false)
                'n' -> word("null", null)
                else -> number()
            }
        }

        private fun word(w: String, v: Any?): Any? {
            if (!s.startsWith(w, i)) fail("unexpected character")
            i += w.length
            return v
        }

        private fun number(): Any {
            val m = NUMBER.matchAt(s, i) ?: fail("unexpected character")
            i = m.range.last + 1
            if (m.groupValues[1].isEmpty() && m.groupValues[2].isEmpty()) return m.value.toLongOrNull() ?: fail("integer too large")
            return m.value.toDouble().also { if (!it.isFinite()) fail("number too large") }
        }

        private fun string(): String {
            val out = StringBuilder()
            i++
            while (true) {
                if (i >= s.length) fail("unterminated string")
                val c = s[i++]
                if (c == '"') return out.toString()
                if (c < ' ') fail("control character in string")
                if (c != '\\') { out.append(c); continue }
                if (i >= s.length) fail("unterminated string")
                when (val e = s[i++]) {
                    '"', '\\', '/' -> out.append(e)
                    'b' -> out.append('\b')
                    'f' -> out.append('\u000C')
                    'n' -> out.append('\n')
                    'r' -> out.append('\r')
                    't' -> out.append('\t')
                    'u' -> {
                        val hex = s.substring(i, minOf(i + 4, s.length))
                        if (hex.length != 4 || !hex.all { it in "0123456789abcdefABCDEF" }) fail("bad \\u escape")
                        out.append(hex.toInt(16).toChar()); i += 4
                    }
                    else -> fail("bad escape")
                }
            }
        }
    }

    private val NUMBER = Regex("""-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?""")
}
