package org.osiris.android.bridge.bluetooth

import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.zip.CRC32

/**
 * Governed Bluetooth Companion Bridge (AVRCP headset gestures, CRC32+SHA256 BLE frames,
 * and Bluetooth PAN `bnep0` fallback status).
 *
 * Invariant: NEVER auto-executes shell or LLM actions; every gesture or peripheral frame
 * produces an explicit [BluetoothCompanionDirective] that stages an intent preview or toggles
 * explicit voice capture inside the IME.
 */
sealed class BluetoothCompanionDirective {
    data object ToggleExplicitVoiceDictation : BluetoothCompanionDirective()
    data class StageCliSlashIntent(val commandLiteral: String) : BluetoothCompanionDirective()
    data object EmergencyRevokeAll : BluetoothCompanionDirective()
    data object Ignored : BluetoothCompanionDirective()
}

data class BluetoothLinkSnapshot(
    val companionPaired: Boolean,
    val panTetherActive: Boolean,
    val panAddressIpv4: String? = null
)

object BluetoothCompanionBridge {

    fun resolveAvrcpTapSequence(tapCount: Int): BluetoothCompanionDirective = when (tapCount) {
        1 -> BluetoothCompanionDirective.ToggleExplicitVoiceDictation
        2 -> BluetoothCompanionDirective.StageCliSlashIntent("/status")
        3 -> BluetoothCompanionDirective.StageCliSlashIntent("/ledger")
        4 -> BluetoothCompanionDirective.EmergencyRevokeAll
        else -> BluetoothCompanionDirective.Ignored
    }

    fun verifyAndDecodeBleCommandFrame(
        payload: ByteArray,
        expectedCrc32: Long,
        expectedSha256: ByteArray
    ): BluetoothCompanionDirective {
        if (payload.isEmpty() || payload.size > 4096) return BluetoothCompanionDirective.Ignored
        val crc = CRC32().apply { update(payload) }
        if (crc.value != expectedCrc32) return BluetoothCompanionDirective.Ignored
        val digest = MessageDigest.getInstance("SHA-256").digest(payload)
        if (!MessageDigest.isEqual(digest, expectedSha256)) return BluetoothCompanionDirective.Ignored

        val cmd = String(payload, StandardCharsets.UTF_8).trim()
        return when {
            cmd == "/halt" || cmd == "/revoke" -> BluetoothCompanionDirective.EmergencyRevokeAll
            cmd.startsWith("/") -> BluetoothCompanionDirective.StageCliSlashIntent(cmd)
            else -> BluetoothCompanionDirective.Ignored
        }
    }
}
