// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * Which compiler and simulator code made a record: the SHA-256 of the canonical JSON object that maps each
 * Kotlin file of this package, except this one, to the SHA-256 of its bytes. SourcePinTest and
 * tests/test_android_dnalang_records.py recompute it from the source tree, so a stale value fails the build.
 */
object SourcePin {
    const val ROOT = "android/dnalang-adapter/src/main/kotlin/org/horus/dnalang"
    const val SHA256 = "a1fd0827002583a281c58b8c35c0a0f8c60f461709609dce37ce7d6f127539e0"
}
