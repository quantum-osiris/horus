// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.math.BigDecimal
import java.math.BigInteger

/** Exact durations and their conversion to clock ticks. Ported from dnalang-core `dnalang/timing.py`. */
object Timing {
    private val UNITS = listOf(
        "ns" to Rational.of(1, 1_000_000_000), "us" to Rational.of(1, 1_000_000),
        "ms" to Rational.of(1, 1_000), "s" to Rational.ONE,
    )
    private val BILLION = Rational.of(1_000_000_000)
    /** A numeral outside 10^-1000..10^400 is refused: it is a typo, and exact arithmetic on it can exhaust memory. */
    private val EXPONENTS = -1000..400

    private fun decimal(stem: String, raw: String): Rational {
        // Python's Decimal also reads other scripts' digits (the strict language version refuses them in the lexer).
        val ascii = stem.map { if (it.isDigit()) '0' + Character.digit(it, 10) else it }.joinToString("")
        val d = ascii.toBigDecimalOrNull() ?: throw TimingError("Invalid numeric literal ${PyText.repr(raw)}")
        if (d.signum() == 0) return Rational.ZERO
        if (d.precision().toLong() - d.scale() !in EXPONENTS) throw TimingError("numeric literal ${PyText.repr(raw)} is out of range")
        return Rational.of(d)
    }

    fun parseNumber(raw: String): Pair<Rational, Dim> {
        for ((unit, factor) in UNITS) {
            if (!raw.endsWith(unit)) continue
            val stem = raw.dropLast(unit.length)
            if (stem.isNotEmpty() && stem.last() !in "eE+-") return decimal(stem, raw) * factor to Dim.DURATION
        }
        val v = decimal(raw, raw)
        return v to (if (v.isZero) Dim.ZERO else Dim.SCALAR)
    }

    /** A clock period such as `4ns`, `1/4500000000` or `0.000000004` (seconds when no unit is given). */
    fun parseClock(text: String): Rational {
        val parts = text.trim().split("/")
        val value = when (parts.size) {
            1 -> parseNumber(parts[0]).first
            2 -> {
                val d = parts[1].trim().toBigIntegerOrNull()
                val n = parts[0].trim().toBigIntegerOrNull()
                if (n == null || d == null || d.signum() == 0) throw TimingError("Invalid numeric literal ${PyText.repr(text)}")
                Rational.of(n, d)
            }
            else -> throw TimingError("Invalid numeric literal ${PyText.repr(text)}")
        }
        if (value.signum() <= 0) throw TimingError("Target clock period 'dt' must be > 0 (got ${canonical(value)} s)")
        return value
    }

    /** `0.000001`, or `1/3000000` when no finite decimal is exact. */
    fun canonical(d: Rational): String {
        if (d.isZero) return "0"
        var rest = d.den
        val five = BigInteger.valueOf(5)
        while (!rest.testBit(0)) rest = rest.shiftRight(1)
        while (rest.mod(five).signum() == 0) rest /= five
        if (rest != BigInteger.ONE) return d.toString()
        return BigDecimal(d.num).divide(BigDecimal(d.den)).stripTrailingZeros().toPlainString()
    }

    fun qasmNanoseconds(d: Rational): String {
        val ns = canonical(d * BILLION)
        if ('/' in ns) throw TimingError(
            "Delay duration ${canonical(d)} s has no exact OpenQASM 3 physical-unit literal (it is $ns ns, a " +
                "non-terminating decimal in every unit); pass a dt that divides it to emit integer ticks, or " +
                "timing_policy='quantize' with dt to round explicitly"
        )
        return "${ns}ns"
    }

    data class Ticks(val opIndex: Int, val requested: Rational, val effective: Rational, val ticks: BigInteger) {
        val adjustment: Rational get() = effective - requested
    }

    fun resolve(duration: Rational, dt: Rational, quantize: Boolean, opIndex: Int): Ticks {
        val ratio = duration / dt
        val ticks = if (quantize) {
            // Nearest tick, ties up.
            (ratio.num.shiftLeft(1) + ratio.den) / ratio.den.shiftLeft(1)
        } else {
            if (!ratio.isInteger) {
                val floor = ratio.num / ratio.den
                throw TimingError(
                    "Delay duration ${canonical(duration)} s at op #$opIndex is not an exact integer multiple of " +
                        "dt=${canonical(dt)} s (ratio=${ratio.num}/${ratio.den} ticks, between ${floor}dt and " +
                        "${floor + BigInteger.ONE}dt); pass timing_policy='quantize' to allow explicit tick quantization"
                )
            }
            ratio.num
        }
        return Ticks(opIndex, duration, Rational.of(ticks, BigInteger.ONE) * dt, ticks)
    }
}
