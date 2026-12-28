// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import org.junit.Assert.assertTrue

/** Reference values written by src/test/fixtures/make_fixtures.py, which never runs this code. */
internal object Fixtures {
    fun read(name: String): Any? =
        Json.parse(checkNotNull(javaClass.getResourceAsStream("/dnalang/$name")) { "missing $name" }.use { String(it.readBytes(), Charsets.UTF_8) })

    @Suppress("UNCHECKED_CAST")
    fun rows(name: String) = read(name) as List<Map<String, Any?>>

    @Suppress("UNCHECKED_CAST")
    fun Map<String, Any?>.map(key: String) = getValue(key) as Map<String, Any?>
    fun Map<String, Any?>.text(key: String) = getValue(key) as String
    fun Map<String, Any?>.doubles(key: String) = map(key).mapValues { (it.value as Number).toDouble() }

    fun compiled(source: String): Compiled {
        val c = Workbench.compile(source)
        return checkNotNull(c.compiled) { "did not compile: ${c.diagnostics}" }
    }

    /** Largest difference over the union of outcomes, so an outcome missing on either side counts. */
    fun distance(a: Map<String, Double>, b: Map<String, Double>) =
        (a.keys + b.keys).maxOf { kotlin.math.abs((a[it] ?: 0.0) - (b[it] ?: 0.0)) }

    fun assertClose(what: String, expected: Map<String, Double>, actual: Map<String, Double>?, tolerance: Double) {
        val d = distance(expected, checkNotNull(actual) { "$what: no distribution" })
        assertTrue("$what: probabilities differ by $d", d <= tolerance)
    }

    inline fun <reified T : Throwable> refuses(part: String, block: () -> Unit) {
        try { block() } catch (e: Throwable) {
            assertTrue("expected ${T::class.java.simpleName} about '$part', got $e", e is T && part in e.message.orEmpty())
            return
        }
        throw AssertionError("nothing was refused; expected '$part'")
    }
}
