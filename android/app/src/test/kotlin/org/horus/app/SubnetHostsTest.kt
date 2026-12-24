package org.horus.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.osiris.android.sdk.HorusDiscovery

/** Test-local alias (formerly app Link.kt, which had no app caller). */
private fun subnetHosts(own: String, prefixLength: Int): List<String> = HorusDiscovery.subnetHosts(own, prefixLength)

/** The phone searches its own subnet for the paired PC, so a PC anywhere in it must be tried. */
class SubnetHostsTest {
    @Test
    fun aSlash22CoversAllFourSlash24s() {
        val hosts = subnetHosts("192.168.5.20", 22)
        assertEquals(1021, hosts.size) // 1,022 usable, less the phone itself
        assertTrue("192.168.4.1" in hosts && "192.168.7.254" in hosts)
        assertFalse("192.168.5.20" in hosts)
        assertFalse("192.168.4.0" in hosts || "192.168.7.255" in hosts || "192.168.8.1" in hosts)
    }

    @Test
    fun aSlash24IsUnchanged() {
        val hosts = subnetHosts("10.0.0.7", 24)
        assertEquals(253, hosts.size)
        assertTrue(hosts.first() == "10.0.0.1" && hosts.last() == "10.0.0.254")
    }

    @Test
    fun aVeryLargeNetworkIsCappedAtASlash22() {
        assertEquals(1021, subnetHosts("10.1.2.3", 8).size)
    }
}
