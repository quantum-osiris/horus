// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * Which compiler and simulator code made a record: the SHA-256 of the canonical JSON object that maps each
 * Kotlin file of this package, except this one, to the SHA-256 of its bytes. SourcePinTest and
 * tests/test_android_dnalang_records.py recompute it from the source tree, so a stale value fails the build.
 */
object SourcePin {
    const val ROOT = "android/dnalang-adapter/src/main/kotlin/org/horus/dnalang"
    const val SHA256 = "be913f7c274e534489927fa1254d0d7d51a94d8ca85310f430a1fc73c8a5dcb1"
}
