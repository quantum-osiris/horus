// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * CPython's `random.Random(seed).random()` (MT19937), so the same seed samples the same outcomes here and
 * in HORUS's Python simulator. A simulation seed, never a source of secrets.
 */
class PyRandom(seed: Long) {
    private val mt = IntArray(N)
    private var next = N

    init {
        require(seed >= 0) { "seed must not be negative" }
        val key = if (seed ushr 32 == 0L) intArrayOf(seed.toInt()) else intArrayOf(seed.toInt(), (seed ushr 32).toInt())
        mt[0] = 19650218
        for (i in 1 until N) mt[i] = 1812433253 * (mt[i - 1] xor (mt[i - 1] ushr 30)) + i
        var i = 1
        var j = 0
        repeat(N) {
            mt[i] = (mt[i] xor ((mt[i - 1] xor (mt[i - 1] ushr 30)) * 1664525)) + key[j] + j
            if (++i >= N) { mt[0] = mt[N - 1]; i = 1 }
            if (++j >= key.size) j = 0
        }
        repeat(N - 1) {
            mt[i] = (mt[i] xor ((mt[i - 1] xor (mt[i - 1] ushr 30)) * 1566083941)) - i
            if (++i >= N) { mt[0] = mt[N - 1]; i = 1 }
        }
        mt[0] = Int.MIN_VALUE
    }

    private fun word(): Int {
        if (next >= N) {
            for (k in 0 until N) {
                val y = (mt[k] and Int.MIN_VALUE) or (mt[(k + 1) % N] and Int.MAX_VALUE)
                mt[k] = mt[(k + M) % N] xor (y ushr 1) xor (if (y and 1 != 0) -0x66f74f21 else 0)
            }
            next = 0
        }
        var y = mt[next++]
        y = y xor (y ushr 11)
        y = y xor ((y shl 7) and -0x62d3a980)
        y = y xor ((y shl 15) and -0x103a0000)
        return y xor (y ushr 18)
    }

    /** Uniform in [0, 1) with 53 random bits. */
    fun nextDouble(): Double {
        val a = (word() ushr 5).toLong()
        val b = (word() ushr 6).toLong()
        return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0)
    }

    private companion object {
        const val N = 624
        const val M = 397
    }
}
