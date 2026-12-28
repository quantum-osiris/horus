// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import org.horus.dnalang.Fixtures.compiled
import org.horus.dnalang.Fixtures.map
import org.horus.dnalang.Fixtures.refuses
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.time.Instant

class ExperimentsTest {
    @get:Rule val folder = TemporaryFolder()
    private lateinit var store: ExperimentStore
    private val host = Host("0.0.0-test", "test")
    private val bell = "lang dna 0.5;\n// π ≠ 3\norganism Bell {\n  gene g() on a, b { helix a; wait(1us) b; bond a, b; barrier a, b; cleave a -> x; cleave b -> y; }\n  genome { g() @ [0, 1]; }\n}\n"

    @Before fun open() { store = ExperimentStore(File(folder.root, "experiments")) }

    private fun record(source: String = bell, settings: RunSettings = RunSettings(1000, 7), parent: Map<String, Any?>? = null, id: String? = null): Map<String, Any?> {
        val c = compiled(source)
        val now = Instant.parse("2026-12-27T04:00:00Z")
        return Experiments.create(c, settings, Workbench.run(c, settings), host, "bell.dna", "Is it a Bell pair?", now, id ?: Experiments.newId(now), parent)
    }

    @Suppress("UNCHECKED_CAST")
    private fun edited(m: Map<String, Any?>, vararg path: String, change: (Any?) -> Any?): Map<String, Any?> =
        if (path.size == 1) m + (path[0] to change(m[path[0]]))
        else m + (path[0] to edited(m[path[0]] as Map<String, Any?>, *path.drop(1).toTypedArray(), change = change))

    /** A careful forger recomputes every digest, so each check has to hold without the receipt's help. */
    private fun resealed(m: Map<String, Any?>): Map<String, Any?> {
        val a = m + ("execution_identity_sha256" to Experiments.identity(m))
        return a + ("receipt_sha256" to Experiments.receipt(a))
    }

    @Test fun `a record survives the file and says what it is`() {
        val m = record()
        store.save(m)
        val back = store.load(m["experiment_id"] as String)
        assertEquals(m, back)
        assertEquals("CLASSICAL_SIMULATION", back["execution_mode"])
        assertEquals("IDEAL SIM", back["execution_tier"])
        assertEquals(false, back.map("execution_environment")["hardware"])
        // The same circuit, shots and seed on the PC give these counts too.
        assertEquals(mapOf("00" to 537L, "11" to 463L), back.map("results")["counts"])
        val s = store.list().single()
        assertNull(s.problem)
        assertEquals("00", s.top)
        assertEquals(back["receipt_sha256"], Experiments.receipt(back))

        val noisy = record(settings = RunSettings(1000, 7, noise = NoiseModel("0.001", "0.01", "0.02")))
        assertEquals("NOISY SIM", noisy["execution_tier"])
        store.save(noisy)
        assertEquals(setOf("IDEAL SIM", "NOISY SIM"), store.list().map { it.tier }.toSet())
    }

    @Test fun `a rerun reproduces, and any difference in what was run is a new comparison`() {
        val parent = record().also(store::save)
        val again = Experiments.rerun(parent, host).also(store::save)
        assertEquals("REPRODUCED", again["replay_status"])
        assertEquals(true, again["reproduced"])
        assertNotEquals(parent["experiment_id"], again["experiment_id"])
        store.load(again["experiment_id"] as String)

        for (other in listOf(RunSettings(1000, 8), RunSettings(999, 7), RunSettings(1000, 7, Engine.STABILIZER), RunSettings(1000, 7, noise = NoiseModel("0", "0", "0.1")))) {
            assertEquals("$other", "NEW_COMPARISON", record(settings = other, parent = parent)["replay_status"])
        }
        assertEquals("NEW_COMPARISON", record(bell.replace("1us", "2us"), parent = parent)["replay_status"])
        assertEquals("NEW_COMPARISON", Experiments.rerun(parent, host.copy(horusVersion = "9"))["replay_status"])

        val noisy = record(settings = RunSettings(300, 5, noise = NoiseModel("0.01", "0.02", "0.03"))).also(store::save)
        assertEquals("REPRODUCED", Experiments.rerun(noisy, host)["replay_status"])
        val qasm = record(compiled(bell).qasm).also(store::save)
        assertEquals("REPRODUCED", Experiments.rerun(qasm, host)["replay_status"])
    }

    @Test fun `false replay matches are refused`() {
        val parent = record().also(store::save)
        val other = record(settings = RunSettings(1000, 8), parent = parent)
        fun claim(m: Map<String, Any?>) = resealed(m + mapOf("replay_status" to "REPRODUCED", "reproduced" to true))
        fun stored(m: Map<String, Any?>): String { store.save(m); return m["experiment_id"] as String }
        refuses<InvalidEvidence>("not what the two records show") { store.load(stored(claim(other))) }

        // Same identity but different counts must say so.
        val counts = mapOf("00" to 500L, "11" to 500L)
        val forged = resealed(edited(record(parent = parent), "results") {
            mapOf("counts" to counts, "counts_sha256" to Json.digest(counts), "total_shots" to 1000L, "probabilities" to mapOf("00" to .5, "11" to .5))
        })
        assertEquals("COUNTS_DIFFER", Experiments.replayStatus(forged, parent))
        refuses<InvalidEvidence>("not what the two records show") { store.load(stored(forged)) }

        // A parent that is gone or edited after the rerun breaks the claim.
        val child = stored(Experiments.rerun(parent, host))
        store.load(child)
        val file = File(folder.root, "experiments/${parent["experiment_id"]}.json")
        file.writeText(file.readText().replace("Is it a Bell pair?", "Is it a Bell pair!"))
        refuses<InvalidEvidence>("fails its check") { store.load(child) }
        file.delete()
        refuses<InvalidEvidence>("fails its check") { store.load(child) }
        assertTrue(store.list().first { it.id == child }.problem != null)
    }

    @Test fun `an edited record is refused even when its digests are recomputed`() {
        val m = record()
        refuses<InvalidEvidence>("receipt") { Experiments.validate(m + ("research_question" to "other")) }
        val edits = listOf(
            "hardware" to edited(m, "execution_environment", "hardware") { true },
            "mode" to edited(m, "execution_mode") { "PHYSICAL_QPU" },
            "tier" to edited(m, "execution_tier") { "HARDWARE" },
            "tier dropped to noisy" to edited(m, "execution_tier") { "NOISY SIM" },
            "noise hidden" to (record(settings = RunSettings(1000, 7, noise = NoiseModel("0", "0", "0.1"))) + ("execution_tier" to "IDEAL SIM")),
            "noise invalid" to edited(record(settings = RunSettings(1000, 7, noise = NoiseModel("0", "0", "0.1"))), "execution_environment", "noise", "readout_flip") { "0.9" },
            "counts" to edited(m, "results", "counts") { mapOf("00" to 1000L) },
            "count sum" to edited(m, "results") { r -> (r as Map<*, *>).mapKeys { it.key as String } + mapOf("counts" to mapOf("00" to 1L), "counts_sha256" to Json.digest(mapOf("00" to 1L))) },
            "width" to edited(m, "results") { r -> (r as Map<*, *>).mapKeys { it.key as String } + mapOf("counts" to mapOf("0" to 1000L), "counts_sha256" to Json.digest(mapOf("0" to 1000L))) },
            "count type" to edited(m, "results", "counts") { mapOf("00" to "1000") },
            "probabilities" to edited(m, "results", "probabilities") { mapOf("00" to 1.0) },
            "source" to edited(m, "artifacts", "source") { bell.replace("helix", "h") },
            "qasm" to edited(m, "artifacts", "openqasm3") { (it as String).replace("h q[0]", "x q[0]") },
            "schedule" to edited(m, "dataset_provenance", "circuit_profile", "schedule") { emptyList<Any>() },
            "shots" to edited(m, "shots") { 10L },
            "seed" to edited(m, "seed") { 8L },
            "status" to edited(m, "status") { "failed" },
            "replay without parent" to (m + mapOf("reproduced" to true, "replay_status" to "REPRODUCED")),
            "missing part" to (m - "artifacts"),
        )
        for ((what, bad) in edits) {
            try { Experiments.validate(resealed(bad)); throw AssertionError("accepted: $what") } catch (_: InvalidEvidence) { }
        }
        Experiments.validate(resealed(m))
    }

    @Test fun `files are never replaced, and bad files are listed as bad`() {
        val m = record(id = "exp_20261227040000_aaaaaa")
        store.save(m)
        val file = File(folder.root, "experiments/exp_20261227040000_aaaaaa.json")
        val before = file.readText()
        refuses<IOException>("already exists") { store.save(record(settings = RunSettings(10, 1), id = "exp_20261227040000_aaaaaa")) }
        assertEquals(before, file.readText())
        assertEquals("only the record is left", listOf(file.name), file.parentFile.list()!!.toList())

        File(file.parentFile, "exp_20261227040001_bbbbbb.json").writeText(before)
        File(file.parentFile, "exp_20261227040002_cccccc.json").writeText("{\"a\":1,\"a\":2}")
        File(file.parentFile, "exp_20261227040003_dddddd.json").writeText("[".repeat(100_000))
        File(file.parentFile, "notes.json").writeText("{}")
        val list = store.list()
        assertEquals(listOf("dddddd", "cccccc", "bbbbbb", "aaaaaa"), list.map { it.id.takeLast(6) })
        assertEquals(listOf(false, false, false, true), list.map { it.problem == null })
        for (id in listOf("../secret", "exp_1", "")) refuses<InvalidEvidence>("not a record ID") { store.load(id) }
    }

    @Test fun `the source pin names the code that is here`() {
        val root = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, SourcePin.ROOT) }.first { it.isDirectory }
        val files = root.listFiles()!!.filter { it.extension == "kt" && it.name != "SourcePin.kt" }
        assertTrue(files.size >= 20)
        assertEquals("SourcePin.SHA256 is stale: set it to this value", Json.digest(files.associate { it.name to sha256Hex(it.readBytes()) }), SourcePin.SHA256)
    }

    /** CI hands these files to HORUS's Python checker (tests/test_android_dnalang_records.py). */
    @Test fun `records for the Python check`() {
        val out = System.getenv("HORUS_ANDROID_RECORDS")?.let(::File) ?: return
        val shared = ExperimentStore(out)
        val a = record(id = "exp_20261227040000_000001").also(shared::save)
        shared.save(record(parent = a, id = "exp_20261227040000_000002"))
        shared.save(record(settings = RunSettings(2000, 11, noise = NoiseModel("0.001", "0.01", "0.02")), id = "exp_20261227040000_000003"))
        shared.save(record(compiled(bell).qasm, id = "exp_20261227040000_000004"))
        val angles = "lang dna 0.5; organism A { gene g(t: angle) on a, b { rx(t) a; swap a, b; rz(pi()/7) a; ry(1e-7) b; wait(0.25ns) a; cleave b -> x; } genome { g(-0.1) @ [2, 0]; } }"
        shared.save(record(angles, RunSettings(77, 9007199254740991), id = "exp_20261227040000_000005"))
    }
}
