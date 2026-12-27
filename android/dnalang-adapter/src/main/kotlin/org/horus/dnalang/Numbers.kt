// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.math.BigDecimal
import java.math.BigInteger
import java.math.MathContext
import java.math.RoundingMode

/** Exact rational, always reduced with a positive denominator. Durations never pass through a float. */
class Rational private constructor(val num: BigInteger, val den: BigInteger) : Comparable<Rational> {
    val isZero: Boolean get() = num.signum() == 0
    val isInteger: Boolean get() = den == BigInteger.ONE

    operator fun plus(o: Rational) = of(num * o.den + o.num * den, den * o.den)
    operator fun minus(o: Rational) = of(num * o.den - o.num * den, den * o.den)
    operator fun times(o: Rational) = of(num * o.num, den * o.den)
    operator fun div(o: Rational) = of(num * o.den, den * o.num)
    fun abs() = Rational(num.abs(), den)
    fun signum() = num.signum()

    override fun compareTo(other: Rational) = (num * other.den).compareTo(other.num * den)
    override fun equals(other: Any?) = other is Rational && num == other.num && den == other.den
    override fun hashCode() = 31 * num.hashCode() + den.hashCode()

    /** "n" or "n/d", as Python prints a Fraction. */
    override fun toString() = if (isInteger) "$num" else "$num/$den"

    /** The nearest double, ties to even (what Python's `float(Fraction)` returns). */
    fun toDouble(): Double {
        if (isZero) return 0.0
        val n = num.abs()
        // Scale so the quotient has at least 55 bits, then round it to 53 by hand.
        val shift = 55 - (n.bitLength() - den.bitLength())
        val scaled = if (shift >= 0) n.shiftLeft(shift) else n
        val divisor = if (shift >= 0) den else den.shiftLeft(-shift)
        val (q, r) = scaled.divideAndRemainder(divisor)
        val exponent = q.bitLength() - 1 - shift
        val value = when {
            exponent > 1023 -> Double.POSITIVE_INFINITY
            exponent < -1021 -> BigDecimal(n).divide(BigDecimal(den), MathContext(800)).toDouble()
            else -> {
                val drop = q.bitLength() - 53
                var kept = q.shiftRight(drop).toLong()
                val rest = q.and(BigInteger.ONE.shiftLeft(drop) - BigInteger.ONE)
                val half = BigInteger.ONE.shiftLeft(drop - 1)
                val c = rest.compareTo(half)
                if (c > 0 || (c == 0 && (r.signum() != 0 || kept and 1L == 1L))) kept += 1
                Math.scalb(kept.toDouble(), drop - shift)
            }
        }
        return if (num.signum() < 0) -value else value
    }

    companion object {
        val ZERO = Rational(BigInteger.ZERO, BigInteger.ONE)
        val ONE = Rational(BigInteger.ONE, BigInteger.ONE)

        fun of(num: BigInteger, den: BigInteger): Rational {
            require(den.signum() != 0) { "zero denominator" }
            val g = num.gcd(den).let { if (den.signum() < 0) it.negate() else it }
            return Rational(num / g, den / g)
        }

        fun of(num: Long, den: Long = 1) = of(BigInteger.valueOf(num), BigInteger.valueOf(den))

        fun of(d: BigDecimal): Rational =
            if (d.scale() <= 0) of(d.toBigIntegerExact(), BigInteger.ONE)
            else of(d.unscaledValue(), BigInteger.TEN.pow(d.scale()))

        /** The decimal a double prints as, exactly (Python's `Fraction(Decimal(repr(x)))`). */
        fun ofShortest(x: Double): Rational = of(BigDecimal(FloatText.repr(x)))
    }
}

/** Float text that is byte-identical to CPython's, because circuit digests are taken over it. */
object FloatText {
    /** Shortest decimal digits that read back as [x], and the power of ten of the first digit. */
    private fun shortest(x: Double): Pair<String, Int> {
        val exact = BigDecimal(x)
        for (precision in 1..17) {
            var best: BigDecimal? = null
            // The nearest value at this precision may miss while a neighbour still reads back as x.
            for (mode in arrayOf(RoundingMode.HALF_EVEN, RoundingMode.DOWN, RoundingMode.UP)) {
                val c = exact.round(MathContext(precision, mode))
                if (c.toString().toDouble() != x) continue
                if (best == null || (c - exact).abs() < (best - exact).abs()) best = c
            }
            if (best != null) {
                val digits = best.unscaledValue().toString()
                val first = digits.length - 1 - best.scale()
                return digits.trimEnd('0').ifEmpty { "0" } to first
            }
        }
        error("17 digits always identify a double")
    }

    /** Python's `repr(float)`. */
    fun repr(x: Double): String {
        if (x.isNaN()) return "nan"
        if (x.isInfinite()) return if (x > 0) "inf" else "-inf"
        val sign = if (x < 0 || 1 / x < 0) "-" else ""
        if (x == 0.0) return sign + "0.0"
        val (d, exp) = shortest(Math.abs(x))
        return sign + when {
            exp < -4 || exp >= 16 -> {
                val mantissa = if (d.length == 1) d else d[0] + "." + d.substring(1)
                val e = Math.abs(exp).toString().padStart(2, '0')
                mantissa + (if (exp < 0) "e-" else "e+") + e
            }
            exp < 0 -> "0." + "0".repeat(-exp - 1) + d
            d.length <= exp + 1 -> d + "0".repeat(exp + 1 - d.length) + ".0"
            else -> d.substring(0, exp + 1) + "." + d.substring(exp + 1)
        }
    }

    /** ECMAScript number text, which RFC 8785 requires. */
    fun jcs(x: Double): String {
        require(!x.isNaN() && !x.isInfinite()) { "JSON has no NaN or infinity" }
        if (x == 0.0) return "0"
        val sign = if (x < 0) "-" else ""
        val (d, exp) = shortest(Math.abs(x))
        return sign + when {
            exp in 0..20 && d.length <= exp + 1 -> d + "0".repeat(exp + 1 - d.length)
            exp in 0..20 -> d.substring(0, exp + 1) + "." + d.substring(exp + 1)
            exp in -6..-1 -> "0." + "0".repeat(-exp - 1) + d
            else -> (if (d.length == 1) d else d[0] + "." + d.substring(1)) + (if (exp < 0) "e-" else "e+") + Math.abs(exp)
        }
    }

    /** Python's `round(x, 12)`: the exact binary value rounded half-even at 12 decimals. */
    fun round12(x: Double): Double {
        val r = BigDecimal(x).setScale(12, RoundingMode.HALF_EVEN).toString().toDouble()
        return if (r == 0.0 && (x < 0 || 1 / x < 0)) -0.0 else r
    }

    /** Python's `float.hex()`: the exact bits, so two angles match only when they are the same double. */
    fun hex(x: Double): String {
        require(!x.isNaN() && !x.isInfinite())
        val bits = java.lang.Double.doubleToRawLongBits(x)
        val sign = if (bits < 0) "-" else ""
        val exp = ((bits ushr 52) and 0x7FF).toInt()
        val frac = bits and 0xFFFFFFFFFFFFFL
        if (exp == 0 && frac == 0L) return sign + "0x0.0p+0"
        val e = if (exp == 0) -1022 else exp - 1023
        val digits = java.lang.Long.toHexString(frac).padStart(13, '0')
        return sign + "0x" + (if (exp == 0) "0" else "1") + "." + digits + "p" + (if (e < 0) "-" else "+") + Math.abs(e)
    }
}

/** Python's `repr(str)` and `str(value)`, used so messages and ids match dnalang-core word for word. */
internal object PyText {
    fun repr(s: String): String {
        val quote = if ('\'' in s && '"' !in s) '"' else '\''
        val out = StringBuilder().append(quote)
        var i = 0
        while (i < s.length) {
            val cp = s.codePointAt(i)
            i += Character.charCount(cp)
            when {
                cp == quote.code || cp == '\\'.code -> out.append('\\').appendCodePoint(cp)
                cp == '\n'.code -> out.append("\\n")
                cp == '\r'.code -> out.append("\\r")
                cp == '\t'.code -> out.append("\\t")
                cp < 0x20 || cp == 0x7F -> out.append("\\x").append(cp.toString(16).padStart(2, '0'))
                cp < 0x7F || printable(cp) -> out.appendCodePoint(cp)
                cp <= 0xFF -> out.append("\\x").append(cp.toString(16).padStart(2, '0'))
                cp <= 0xFFFF -> out.append("\\u").append(cp.toString(16).padStart(4, '0'))
                else -> out.append("\\U").append(cp.toString(16).padStart(8, '0'))
            }
        }
        return out.append(quote).toString()
    }

    private fun printable(cp: Int): Boolean = when (Character.getType(cp).toByte()) {
        Character.CONTROL, Character.FORMAT, Character.SURROGATE, Character.PRIVATE_USE, Character.UNASSIGNED,
        Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR, Character.SPACE_SEPARATOR -> false
        else -> true
    }

    /** `str(value)` for the values a key-value block can hold. */
    fun str(v: Any?): String = when (v) {
        is String -> v
        else -> reprValue(v)
    }

    private fun reprValue(v: Any?): String = when (v) {
        null -> "None"
        is String -> repr(v)
        is Boolean -> if (v) "True" else "False"
        is Double -> FloatText.repr(v)
        is List<*> -> v.joinToString(", ", "[", "]") { reprValue(it) }
        else -> v.toString()
    }
}
