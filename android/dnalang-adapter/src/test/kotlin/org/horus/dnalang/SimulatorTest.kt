// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import org.horus.dnalang.Fixtures.assertClose
import org.horus.dnalang.Fixtures.compiled
import org.horus.dnalang.Fixtures.doubles
import org.horus.dnalang.Fixtures.refuses
import org.horus.dnalang.Fixtures.text
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The simulators against values computed without them. [TOLERANCE] is the accepted error of one outcome's probability. */
class SimulatorTest {
    private companion object { const val TOLERANCE = 1e-11 }

    private fun counts(r: SimulationResult) = Json.digest(r.counts)

    @Test fun `library circuits have dnalang-core's exact distributions and Python's counts`() {
        for (row in Fixtures.rows("library.json")) {
            val r = Workbench.run(compiled(row.text("dna")), RunSettings(1000, 7, Engine.STATEVECTOR))
            assertEquals(SimulationResult.IDEAL, r.tier)
            assertClose(row.text("id"), row.doubles("probabilities"), r.probabilities, TOLERANCE)
            assertEquals("${row["id"]} counts for seed 7", row["counts"], counts(r))
        }
    }

    /** Independent of any simulator: the outcome each family must give, from its algebra. */
    private fun expected(id: String, width: Int): Map<String, Double> {
        val (program, arm, basis) = id.split("_")
        if (program == "P4") return if (basis == "X") mapOf("00" to .5, "11" to .5) else mapOf("01" to .5, "10" to .5)
        if (program == "P5") return mapOf("0".repeat(width) to 1.0)
        val zeros = "0".repeat(width)
        val ones = "1".repeat(width)
        if (basis == "Z") return when (arm) { "zero" -> mapOf(zeros to 1.0); "one" -> mapOf(ones to 1.0); else -> mapOf(zeros to .5, ones to .5) }
        // Reading a product state across its axis is uniform; a GHZ state has one parity, uniform within it.
        val parity = if (arm == "zero" || arm == "one") null else if (arm == "minus" || basis.toInt() % 2 == 1) 1 else 0
        val all = (0 until (1 shl width)).filter { parity == null || Integer.bitCount(it) % 2 == parity }
        return all.associate { it.toString(2).padStart(width, '0') to 1.0 / all.size }
    }

    @Test fun `the 116 prospective circuits give the outcomes their algebra predicts`() {
        val clifford = mutableListOf<String>()
        for (row in Fixtures.rows("prospective.json")) {
            val id = row.text("id")
            val c = compiled(row.text("dna")).circuit
            val want = expected(id, c.numCbits)
            assertClose(id, want, Simulator.run(c, 64, 420, Engine.STATEVECTOR, maxListed = 1 shl 18).probabilities, TOLERANCE)
            if (Stabilizer.firstNonClifford(c) == null) {
                clifford += id
                val s = Simulator.run(c, 64, 420, Engine.STABILIZER, maxListed = 1 shl 18)
                assertClose("$id on the stabilizer", want, s.probabilities, 0.0)
            } else {
                refuses<SimulatorLimit>("Clifford") { Simulator.run(c, 64, 420, Engine.STABILIZER) }
            }
        }
        assertEquals("nine idle/decoupling circuits and nine GHZ checks", 18, clifford.size)
        assertEquals(9, clifford.count { it.startsWith("P5") })
    }

    @Test fun `random circuits with mid-circuit measurement agree with matrix products, and the engines with each other`() {
        for ((k, row) in Fixtures.rows("random_runs.json").withIndex()) {
            val c = compiled(row.text("qasm"))
            val seed = row.text("seed").toLong()
            val r = Workbench.run(c, RunSettings(500, seed, Engine.STATEVECTOR))
            assertClose("circuit $k", row.doubles("probabilities"), r.probabilities, TOLERANCE)
            assertEquals("circuit $k counts", row["counts"], counts(r))
            if (row["clifford"] == true) {
                val s = Workbench.run(c, RunSettings(500, seed, Engine.STABILIZER))
                assertClose("circuit $k on the stabilizer", row.doubles("probabilities"), s.probabilities, TOLERANCE)
            }
        }
    }

    @Test fun `noisy runs match the Kraus sum and never carry the ideal label`() {
        for ((k, row) in Fixtures.rows("noisy_runs.json").withIndex()) {
            val (a, b, f) = (row["noise"] as List<*>).map { it as String }
            val r = Workbench.run(compiled(row.text("qasm")), RunSettings(200, 1, noise = NoiseModel(a, b, f)))
            assertEquals(SimulationResult.NOISY, r.tier)
            assertEquals(Engine.DENSITY_MATRIX, r.engine)
            assertClose("noisy circuit $k", row.doubles("probabilities"), r.probabilities, TOLERANCE)
        }
        val bell = compiled("lang dna 0.5; organism B { gene g() on a, b { helix a; bond a, b; cleave a -> x; cleave b -> y; } genome { g() @ [0, 1]; } }")
        // One gate error of probability p2 = 0.15 on a Bell pair: 8 of the 15 Pauli pairs flip the parity.
        val r = Workbench.run(bell, RunSettings(100, 1, noise = NoiseModel("0", "0.15", "0")))
        assertClose("Bell pair", mapOf("00" to .46, "11" to .46, "01" to .04, "10" to .04), r.probabilities, 1e-14)
        refuses<SimulatorLimit>("no noise model") { Workbench.run(bell, RunSettings(100, 1, Engine.STATEVECTOR, NoiseModel("0.1", "0", "0"))) }
        refuses<SimulatorLimit>("needs a noise model") { Workbench.run(bell, RunSettings(100, 1, Engine.DENSITY_MATRIX)) }
        for (bad in listOf("-0.1", "0.76", "1e-3", "NaN", "", "0,1")) refuses<IllegalArgumentException>("one-qubit") { NoiseModel(bad, "0", "0") }
        refuses<IllegalArgumentException>("above 0") { NoiseModel("0", "0.0", "0") }
    }

    @Test fun `wide Clifford circuits run on the stabilizer and stay correlated`() {
        val n = 200
        val ghz = "lang dna 0.5; organism G { gene s() on q { helix q; } gene b() on p, q { bond p, q; } gene m() on q { cleave q -> c; } genome { s() @ [0]; " +
            (1 until n).joinToString(" ") { "b() @ [${it - 1}, $it];" } + (0 until n).joinToString(" ") { "m() @ [$it];" } + " } }"
        val r = Workbench.run(compiled(ghz), RunSettings(400, 3))
        assertEquals(Engine.STABILIZER, r.engine)
        assertEquals(setOf("0".repeat(n), "1".repeat(n)), r.counts.keys)
        assertEquals(mapOf("0".repeat(n) to .5, "1".repeat(n) to .5), r.probabilities)
    }

    @Test fun `what does not fit is refused, not approximated`() {
        val n = 24
        val wide = "lang dna 0.5; organism W { gene s() on q { rx(0.3) q; } gene b() on p, q { bond p, q; } gene m() on q { cleave q -> c; } genome { s() @ [0]; " +
            (1 until n).joinToString(" ") { "b() @ [${it - 1}, $it];" } + " m() @ [0]; } }"
        refuses<SimulatorLimit>("qubits") { Workbench.run(compiled(wide), RunSettings(10, 1)) }
        val silent = compiled("lang dna 0.5; organism S { gene s() on q { h q; } genome { s() @ [0]; } }")
        refuses<SimulatorLimit>("nothing is measured") { Workbench.run(silent, RunSettings(10, 1)) }
        val one = compiled("lang dna 0.5; organism S { gene s() on q { h q; cleave q -> c; } genome { s() @ [0]; } }")
        for (shots in listOf(0, -1, Simulator.MAX_SHOTS + 1)) refuses<IllegalArgumentException>("shots") { Workbench.run(one, RunSettings(shots, 1)) }
        for (seed in listOf(-1L, 1L shl 53)) refuses<IllegalArgumentException>("seed") { Workbench.run(one, RunSettings(1, seed)) }
        refuses<java.util.concurrent.CancellationException>("cancelled") { Workbench.run(one, RunSettings(1, 1)) { true } }
    }

    @Test fun `a changed gate, angle, seed or result is noticed`() {
        fun p(body: String) = Workbench.run(compiled("lang dna 0.5; organism S { gene s() on a, b { $body cleave a -> c; cleave b -> d; } genome { s() @ [0, 1]; } }"), RunSettings(200, 1))
        val base = p("h a; rx(0.3) b; cx a, b;")
        for (other in listOf("h a; rx(0.3001) b; cx a, b;", "h a; ry(0.3) a; cx a, b;", "h a; rx(0.3) b; cx b, a;")) {
            assertTrue(other, Fixtures.distance(base.probabilities!!, p(other).probabilities!!) > 1e-6)
        }
        assertNotEquals(PyRandom(1).nextDouble(), PyRandom(2).nextDouble(), 0.0)

        ResultGuard.counts(mapOf("01" to 3, "10" to 1), 2, 4)
        for ((bad, why) in listOf(
            emptyMap<String, Any>() to "empty", mapOf("0" to 4) to "digits", mapOf("0 " to 4) to "digits", mapOf("02" to 4) to "digits",
            mapOf("01" to 5) to "outside", mapOf("01" to -1, "10" to 5) to "outside", mapOf("01" to 3) to "add up", mapOf("01" to 4.0) to "whole",
        )) refuses<InvalidEvidence>(why) { ResultGuard.counts(bad, 2, 4) }
        ResultGuard.distribution(mapOf("0" to .25, "1" to .75), 1)
        for ((bad, why) in listOf(
            mapOf("0" to -1e-9, "1" to 1.0) to "outside", mapOf("0" to 1.5) to "outside", mapOf("0" to Double.NaN) to "outside",
            mapOf("0" to .5) to "add up", mapOf("00" to 1.0) to "digits", emptyMap<String, Double>() to "empty",
        )) refuses<InvalidEvidence>(why) { ResultGuard.distribution(bad, 1) }
        val impossible = SimulationResult(Engine.STATEVECTOR, null, mapOf("1" to 4), mapOf("0" to 1.0))
        refuses<InvalidEvidence>("probability 0") { ResultGuard.check(impossible, 1, 4) }
    }

    @Test fun `ZZ kernel programs give the closed-form kernel`() {
        for (row in Fixtures.rows("kernels.json")) {
            fun v(k: String) = (row[k] as List<*>).map { (it as Number).toDouble() }
            val c = compiled(ZzKernel.source(v("x"), v("y"), (row["reps"] as Long).toInt()))
            assertTrue(Workbench.compile(c.source).diagnostics.isEmpty())
            val r = Workbench.run(c, RunSettings(10, 1))
            val zero = "0".repeat(v("x").size)
            assertEquals("$row", (row["kernel"] as Number).toDouble(), r.probabilities!![zero] ?: 0.0, TOLERANCE)
            val self = Workbench.run(compiled(ZzKernel.source(v("x"), v("x"))), RunSettings(10, 1))
            assertEquals(1.0, self.probabilities!!.getValue(zero), TOLERANCE)
        }
        refuses<IllegalArgumentException>("same number") { ZzKernel.source(listOf(1.0), listOf(1.0, 2.0)) }
        refuses<IllegalArgumentException>("between") { ZzKernel.source(listOf(Double.NaN), listOf(1.0)) }
    }

    @Test fun `exact lists that are too long are left out, not cut`() {
        val n = 13
        val s = "lang dna 0.5; organism U { gene s() on q { h q; cleave q -> c; } genome { " + (0 until n).joinToString(" ") { "s() @ [$it];" } + " } }"
        val r = Workbench.run(compiled(s), RunSettings(100, 1))
        assertNull(r.probabilities)
        assertEquals(100, r.counts.values.sum())
    }
}
