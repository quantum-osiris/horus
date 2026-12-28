// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.util.Locale

internal enum class Tok { IDENT, NUMBER, STRING, KEYWORD, SYM, ARROW, EOF }

internal data class Token(val kind: Tok, val text: String, val pos: Pos)

/** Ported from dnalang-core `dnalang/lexer.py`. Columns count code points, as Python's do. */
internal object Lexer {
    val KEYWORDS = setOf(
        "organism", "meta", "gene", "on", "genome", "fitness", "wait", "echo", "cleave", "barrier",
        "angle", "duration", "int", "dna", "metrics", "true", "false",
    )

    /** Biological spellings and plain names, both accepted everywhere, to the IR gate name. */
    val GATE_ALIASES = mapOf(
        "helix" to "h", "bond" to "cx", "twist" to "rz", "fold" to "ry", "splice" to "rx",
        "h" to "h", "x" to "x", "y" to "y", "z" to "z", "s" to "s", "t" to "t", "sx" to "sx",
        "rx" to "rx", "ry" to "ry", "rz" to "rz", "cx" to "cx", "cz" to "cz", "swap" to "swap",
    )

    private const val SYMBOLS = "{}()[],:;@+-*/="
    private val UNITS = setOf("ns", "us", "ms", "s")
    private val ESCAPES = mapOf('"'.code to "\"", '\\'.code to "\\", 'n'.code to "\n", 'r'.code to "\r", 't'.code to "\t")

    /** Python's `str.isdigit()`, which also takes superscript and subscript digits (they then fail as numerals). */
    fun isDigit(cp: Int) = Character.isDigit(cp) || cp == 0xB2 || cp == 0xB3 || cp == 0xB9 ||
        cp == 0x2070 || cp in 0x2074..0x2079 || cp in 0x2080..0x2089

    /** `str.isidentifier()` for a name this lexer produced. */
    fun isIdentifier(name: String) = name.codePoints().allMatch { !isDigit(it) || Character.isDigit(it) }

    fun tokenize(source: String, strict: Boolean = false, maxTokens: Int = Int.MAX_VALUE): List<Token> {
        val s = source.codePoints().toArray()
        val n = s.size
        val out = ArrayList<Token>()
        var i = 0
        var line = 1
        var col = 1

        fun text(from: Int, to: Int) = String(s, from, to - from)
        fun at(k: Int, c: Char) = k < n && s[k] == c.code
        fun digit(k: Int) = k < n && isDigit(s[k])
        fun emit(kind: Tok, t: String) { out += Token(kind, t, Pos(line, col)) }
        fun fail(message: String, c: Int = col): Nothing = throw LexError("$line:$c: $message")
        fun strictFail(c: Int, message: String): Nothing =
            fail("$message (an error under a strict language version)", c)
        fun charName(cp: Int) = "non-ASCII character ${PyText.repr(String(Character.toChars(cp)))} (U+%04X)".format(Locale.ROOT, cp)

        while (i < n) {
            if (out.size >= maxTokens) return out
            val ch = s[i]
            if (ch == '\n'.code) { i++; line++; col = 1; continue }
            if (ch == ' '.code || ch == '\t'.code || ch == '\r'.code) { i++; col++; continue }
            if (at(i, '/') && at(i + 1, '/')) {
                while (i < n && s[i] != '\n'.code) i++
                continue
            }
            if (at(i, '/') && at(i + 1, '*')) {
                var j = i + 2
                while (j < n && !(at(j, '*') && at(j + 1, '/'))) j++
                if (j >= n) fail("unterminated block comment")
                for (k in i until j + 2) if (s[k] == '\n'.code) { line++; col = 1 } else col++
                i = j + 2
                continue
            }
            if (at(i, '-') && at(i + 1, '>')) { emit(Tok.ARROW, "->"); i += 2; col += 2; continue }
            if (ch < 128 && ch.toChar() in SYMBOLS) { emit(Tok.SYM, ch.toChar().toString()); i++; col++; continue }
            if (ch == '"'.code) {
                val buf = StringBuilder()
                var j = i + 1
                while (j < n && s[j] != '"'.code) {
                    if (s[j] == '\n'.code) fail("newline in string")
                    if (strict && s[j] == '\\'.code) {
                        val here = col + (j - i)
                        val e = if (j + 1 < n) s[j + 1] else -1
                        val plain = ESCAPES[e]
                        if (plain != null) { buf.append(plain); j += 2; continue }
                        if (e == 'u'.code) {
                            val hex = text(minOf(j + 2, n), minOf(j + 6, n))
                            if (hex.length == 4 && hex.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' }) {
                                buf.append(hex.toInt(16).toChar()); j += 6; continue
                            }
                            strictFail(here, "\\u needs exactly four hex digits")
                        }
                        strictFail(here, if (e >= 0) "unknown escape \\${text(j + 1, j + 2)}" else "unterminated string")
                    }
                    buf.appendCodePoint(s[j]); j++
                }
                if (j >= n) fail("unterminated string")
                emit(Tok.STRING, buf.toString())
                col += j + 1 - i; i = j + 1
                continue
            }
            if (strict && ch > 127 && (isDigit(ch) || Character.isLetter(ch))) {
                strictFail(col, "${charName(ch)} in an identifier or number")
            }
            if (isDigit(ch) || (ch == '.'.code && digit(i + 1))) {
                var j = i
                fun exponentSign() = (at(j, '+') || at(j, '-')) && j > 0 && (at(j - 1, 'e') || at(j - 1, 'E'))
                while (j < n && (digit(j) || at(j, '.') || at(j, 'e') || at(j, 'E') || exponentSign())) j++
                var k = j
                while (k < n && Character.isLetter(s[k])) k++
                if (strict) for (m in i until k) if (s[m] > 127) strictFail(col + (m - i), "${charName(s[m])} in a number")
                val unit = text(j, k)
                if (unit.isNotEmpty() && unit !in UNITS) fail("unknown unit '$unit'")
                emit(Tok.NUMBER, text(i, k))
                col += k - i; i = k
                continue
            }
            if (Character.isLetter(ch) || ch == '_'.code) {
                var j = i
                while (j < n && (Character.isLetter(s[j]) || isDigit(s[j]) || s[j] == '_'.code)) j++
                val word = text(i, j)
                if (strict) for (m in i until j) if (s[m] > 127) {
                    strictFail(col + (m - i), "${charName(s[m])} in identifier ${PyText.repr(word)}")
                }
                val low = word.lowercase(Locale.ROOT)
                if (low in KEYWORDS) emit(Tok.KEYWORD, low) else emit(Tok.IDENT, word)
                col += j - i; i = j
                continue
            }
            fail("unexpected character ${PyText.repr(text(i, i + 1))}")
        }
        emit(Tok.EOF, "")
        return out
    }
}
