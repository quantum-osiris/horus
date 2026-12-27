// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import org.horus.dnalang.Fixtures.map
import org.horus.dnalang.Fixtures.refuses
import org.horus.dnalang.Fixtures.text
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The compiler against dnalang-core at the commit in [DnaLang.PORTED_FROM]: digests are equal or the test fails. */
class CompilerConformanceTest {
    private fun same(row: Map<String, Any?>) {
        val id = row.text("id")
        val c = Fixtures.compiled(row.text("dna"))
        assertEquals("$id IR", row["ir"], c.circuit.sha256())
        assertEquals("$id OpenQASM", row["qasm"], sha256Hex(c.qasm))
        assertEquals("$id LCID", row["lcid"], c.lcid)
        assertEquals("$id depth", row["depth"], c.circuit.depth().toLong())
    }

    @Test fun `the 141 library programs compile to dnalang-core's circuits`() {
        val rows = Fixtures.rows("library.json")
        assertEquals(141, rows.size)
        for (row in rows) {
            same(row)
            val warnings = Sema.check(DnaLang.parse(row.text("dna"))).warnings
            assertEquals("${row["id"]} warnings", row["warnings"], warnings)
        }
    }

    @Test fun `the 116 prospective programs reproduce their published digests`() {
        val rows = Fixtures.rows("prospective.json")
        assertEquals(mapOf("P4" to 82, "P5" to 9, "P6" to 25), rows.groupingBy { it.text("id").take(2) }.eachCount())
        for (row in rows) {
            assertEquals(row["source"], sha256Hex(row.text("dna")))
            same(row)
        }
    }

    @Test fun `diagnostics have dnalang-core's words and positions`() {
        for (row in Fixtures.rows("diagnostics.json")) {
            val source = row.text("dna")
            val got = try { Sema.check(DnaLang.parse(source)).let { it.errors to it.warnings } }
            catch (e: DnaError) { listOf(e.message!!) to emptyList<String>() }
            assertEquals(source, row["errors"] to row["warnings"], got)
            // What the editor shows is the same text, and nothing with an error compiles.
            val shown = Workbench.compile(source)
            assertEquals(source, (row["errors"] as List<*>) + (row["warnings"] as List<*>),
                shown.diagnostics.map { (if (it.line == null) "" else "${it.line}:${it.column}: ") + it.message })
            assertEquals(source, (row["errors"] as List<*>).isNotEmpty(), shown.compiled == null)
        }
    }

    @Test fun `a domain error is reported in our own words`() {
        // dnalang-core repeats the Python version's text here, so there is no fixed wording to match.
        val d = Workbench.compile("organism T { gene g() on q { rz(sqrt(-1)) q; } genome { g() @ [0]; } }").diagnostics.single()
        assertEquals("1:33 domain error in 'sqrt': the argument is negative", "${d.line}:${d.column} ${d.message}")
    }

    @Test fun `identifiers match the golden values made with rfc8785`() {
        @Suppress("UNCHECKED_CAST") val g = Fixtures.read("golden.json") as Map<String, Any?>
        for ((name, lcid) in g.map("lcids")) assertEquals(name, lcid, Fixtures.compiled(g.map("sources").text(name)).lcid)

        val bell = g.map("pcid").map("bell_sim_default")
        val org = DnaLang.parse(g.map("sources").text("bell.dna"))
        val c = DnaLang.lower(org)
        val m = Identity.simulatorManifest(org, c, c.toQasm3(), "aer_simulator", compiler = "dnalang", compilerVersion = "0.4.0")
        assertEquals(Json.canonical(bell["manifest"]), Json.canonical(m))
        assertEquals(bell["pcid"], Json.digest(m))
    }

    @Test fun `delays round to clock ticks only when asked, and as dnalang-core does`() {
        @Suppress("UNCHECKED_CAST") val g = Fixtures.read("golden.json") as Map<String, Any?>
        val case = g.map("pcid").map("dd_xy4_ibm_fez_quantized")
        val org = DnaLang.parse(g.map("sources").text("dd_staggered_xy4.dna"))
        val dt = Timing.parseClock("0.000000000222")
        val c = DnaLang.lower(org)
        assertEquals(case["qasm3_sha256"], sha256Hex(c.toQasm3(dt, quantize = true)))
        val m = Identity.simulatorManifest(org, c, "", "sim", dt, quantize = true)
        assertEquals(Json.canonical(case.map("manifest")["timing"]), Json.canonical(m["timing"]))
        refuses<TimingError>("not an exact integer multiple") { c.toQasm3(dt) }
    }

    @Test fun `decoupling parity needs the product of the pulses to be the identity`() {
        fun echoes(axes: String) = Fixtures.compiled("lang dna 0.5; organism T { gene g() on q { h q; ${axes.map { "echo($it) q;" }.joinToString(" ")} h q; cleave q -> c; } genome { g() @ [0]; } }").echoes.single()
        for (ok in listOf("XX", "YY", "XYXY", "XYYX")) assertTrue(ok, echoes(ok).ok)
        for (bad in listOf("X", "XY", "XXXY")) assertFalse(bad, echoes(bad).ok)
        assertEquals('Z', echoes("XY").product)
    }

    @Test fun `OpenQASM reads back exactly and everything outside the subset is refused with its line`() {
        for (row in Fixtures.rows("random_runs.json")) {
            val c = Fixtures.compiled(row.text("qasm"))
            assertEquals(row["qasm"], c.qasm)
            assertNull("the LCID is defined on DNA-Lang only", c.lcid)
        }
        val head = "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\n"
        for (bad in listOf("ccx q[0], q[1], q[1];", "h q[2];", "cx q[0], q[0];", "rx q[0];", "h(1) q[0];", "rz(tau) q[0];", "rz(1e999) q[0];",
            "c[2] = measure q[0];", "nonsense;", "u3(1,2,3) q[0];", "h r[0];", "cx q[0];", "cx q, q[1];", "if (c == 1) x q[0];", "rz(1/0) q[0];",
            "if (c[0] == 1) { x q[0]; z q[0]; }", "gate foo a { h a; }", "h q[0]", "qubit[3] r;", "delay[10ns] q[0]; h q[0];", "/* */", "h q[0]; }")) {
            val d = Workbench.compile(head + "h q[0];\n" + bad + "\n")
            assertNull(bad, d.compiled)
            assertNull(bad, d.dynamic)
            assertEquals(bad, 6, d.diagnostics.single().line)
        }
        for (text in listOf("OPENQASM 4.0;\nqubit[1] q;", "OPENQASM 3.0;\ninclude \"mine.inc\";\nqubit[1] q;\n", "OPENQASM 3.0;")) assertNull(Workbench.compile(text).compiled)
        // The strict reader takes only the emitted form.
        for (text in listOf("OPENQASM 3.0;\nqubit[1] q;\n", head + "h q[0]; h q[1];\n", head + "rz(pi/2) q[0];\n", head + "c[0] = measure q[0];\nc[0] = measure q[1];\n")) {
            refuses<ParseError>("") { Qasm3.read(text) }
        }
    }

    @Test fun `everyday OpenQASM becomes the same flat circuit`() {
        val c = Fixtures.compiled("""
            // comment
            OPENQASM 3.0; include "stdgates.inc";
            qubit[3] q; bit[3] c;
            h q; cx q[0], q[1]; rz(-3*pi/4 + (1 - .5e0)/2) q[2]; sdg q[0]; tdg q[1]; barrier q;
            measure q -> c;
        """.trimIndent())
        assertEquals(listOf("h", "h", "h", "cx", "rz", "rz", "rz", "barrier", "measure", "measure", "measure"), c.circuit.ops.map { it.name })
        assertEquals(-3 * Math.PI / 4 + 0.25, c.circuit.ops[4].param!!, 1e-15)
        assertEquals(listOf(-Math.PI / 2, -Math.PI / 4), c.circuit.ops.subList(5, 7).map { it.param })
        assertEquals(2, Workbench.compile(c.source).diagnostics.count { "global phase" in it.message && !it.error })
        val qasm2 = "OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg a[2];\ncreg b[2];\nh a[0];\ncx a[0],a[1];\nmeasure a -> b;\n"
        assertEquals(mapOf("00" to .5, "11" to .5), Workbench.run(Fixtures.compiled(qasm2), RunSettings(10, 1)).probabilities!!.mapValues { Math.round(it.value * 1e9) / 1e9 })
        for ((v, text) in listOf(Math.PI to "π", 2.0 to "4/2", -1.0 to "1-2", 14.0 to "2+3*4", 2 * Math.PI to "2*pi", 0.0 to "0", -6.0 to "-(1+2)*2", 8.0 to "2--6")) assertEquals(text, v, QasmProgram.angle(text), 1e-15)
        for (bad in listOf("", "p", "2pi", "1e", "--", "(1", "1)", "sin(1)", "1//2", "(".repeat(5000))) refuses<IllegalArgumentException>("angle") { QasmProgram.angle(bad) }
    }

    @Test fun `programs that depend on measured bits are read whole or refused`() {
        val head = "OPENQASM 3.0;\nqubit[3] q;\nbit[2] c;\nc[0] = measure q[0];\n"
        fun read(s: String) = Workbench.compile(head + s).also { assertNull(it.compiled) }
        val p = read("if (c[0] == 1 && c[1] == 0) { x q[1]; } h q[2];\nif (c[0] == 0) z q[2];").dynamic!!
        assertEquals(listOf(listOf(0 to 1, 1 to 0), emptyList(), listOf(0 to 0)), p.ops.drop(1).map { it.condition })
        for ((s, why) in listOf("reset q[1];" to "reset", "ccx q[0], q[1], q[2];" to "ccx", "c[0] = measure q[1];" to "second time")) {
            val r = read(s)
            assertTrue(why in r.diagnostics.single().message && r.dynamic != null && !r.diagnostics.single().error)
        }
    }

    @Test fun `hostile input is refused quickly and never crashes`() {
        val open = "organism T { gene g() on q { rz(" + "(".repeat(100_000)
        for (s in listOf(open, "organism T { gene g() on q { rz(1.0e573842709668) q; } genome { g() @ [0]; } }",
            "organism T { gene g() on q { rz(" + "-".repeat(50_000) + "1) q; } genome { g() @ [0]; } }",
            "organism T { } \uD800", "x".repeat(DnaLang.MAX_SOURCE + 1), "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[99999999999] q;\nbit[1] c;\n")) {
            val r = Workbench.compile(s)
            assertNull(s.take(60), r.compiled)
            assertTrue(r.diagnostics.any { it.error })
        }
    }
}
