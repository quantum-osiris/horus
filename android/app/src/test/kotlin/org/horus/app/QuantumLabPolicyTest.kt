package org.horus.app

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class QuantumLabPolicyTest {
    @Test fun onlyOfficialDeviceApprovalCanLeaveTheApp() {
        val url = "https://nexus.quantinuum.com/auth/device/browser?otp=Test-%2D_9"
        assertTrue(QuantumLabPolicy.approval(url))
        for (invalid in listOf(
            url.replace("https:", "http:"),
            url.replace(".com/", ".com.attacker.invalid/"),
            url.replace(".com/", ".com@attacker.invalid/"),
            url.replace("/device/", "/../"),
            url.substringBefore("otp=") + "otp=",
            url + "&next=https://example.org",
            url + "#fragment",
            url + "%zz",
            url + "\n",
            "intent://example.org",
        )) assertFalse(invalid, QuantumLabPolicy.approval(invalid))
    }

    @Test fun theLabCanOnlyCallItsOwnApis() {
        val base = "https://horus-edge-lab.vercel.app/api/"
        for (route in listOf("account", "circuits")) {
            for (method in listOf("POST", "OPTIONS")) {
                assertTrue(QuantumLabPolicy.request(base + route, method, mainFrame = false))
                assertFalse(QuantumLabPolicy.request(base + route, method, mainFrame = true))
            }
        }
        for (invalid in listOf("account?key=1", "account/", "account#x", "unrelated", "../")) {
            assertFalse(QuantumLabPolicy.request(base + invalid, "POST", mainFrame = false))
        }
        assertFalse(QuantumLabPolicy.request("file:///android_asset/index.html", "GET", false))
        assertFalse(QuantumLabPolicy.request(base + "account", "DELETE", false))
    }

    @Test fun onlyBoundedCircuitDraftsCanReachTheEditor() {
        val dna = "// Research candidate; ideal reference only.\norganism bell_phi_plus_ZZ {\n}\n"
        val qasm = "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nc = measure q;"
        assertTrue(QuantumLabPolicy.draft(dna))
        assertTrue(QuantumLabPolicy.draft(qasm))
        assertFalse(QuantumLabPolicy.draft(dna + "\u0000"))
        assertFalse(QuantumLabPolicy.draft(qasm + " ".repeat(4096)))
        assertFalse(QuantumLabPolicy.draft("print(1)"))
        assertFalse(QuantumLabPolicy.draft("__COMPILE_DNA__:$dna"))
    }
}
