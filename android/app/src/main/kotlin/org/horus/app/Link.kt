package org.horus.app

import org.osiris.android.sdk.HorusDiscovery

/** Delegates subnet scanning helper to the shared HORUS Android SDK. */
fun subnetHosts(own: String, prefixLength: Int): List<String> =
    HorusDiscovery.subnetHosts(own, prefixLength)
