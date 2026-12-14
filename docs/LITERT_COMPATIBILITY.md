# LiteRT-LM Compatibility Investigation (Node Alpha vs. Node Beta)

**Date:** 2026-12-14  
**Scope:** Static & read-only compatibility assessment across Node Beta (`x86_64` Linux/WSL2) and Node Alpha (`Android / ARM64`), grounded in host inspection and read-only inspection of `osiris-edge-bridge` and `osiris-android`.  
**Constraints Respected:** Zero model weights downloaded; zero Android APKs installed; zero modifications to existing OSIRIS repositories.

---

## 1. Executive Summary

| Dimension | Node Beta (`WSL2 / x86_64`) | Node Alpha (`Android / ARM64`) |
| :--- | :--- | :--- |
| **Observed Hardware / OS** | Linux `x86_64` (WSL2), CUDA RTX 5070 Ti 12 GiB | Samsung Galaxy Z Fold 8 (`SM-F971U1` / `h8q`), Snapdragon 8 Elite Gen 5 (`SM8850`), Android 17 |
| **Primary Inference Runtime** | **Ollama** (`127.0.0.1:11434`, CUDA) | **Google AI Edge LiteRT-LM** (intended primary native runtime, subject to device qualification) with Termux Ollama (`127.0.0.1:11434`) fallback |
| **`litert_lm` Python Module** | Not installed (`importlib.util.find_spec("litert_lm") -> None`) | Android integration uses Kotlin/JNI Maven artifact `com.google.ai.edge.litertlm:litertlm-android:0.6.0` (not Python `litert_lm` inside Termux) |
| **Bundle Format** | N/A on current host | `.litertlm` / `.task` bundles (e.g., `gemma3-1b-it-int4`) |
| **HORUS `LiteRTLMProvider` Status** | Reports `available=False`, `capability_class="unverified"` cleanly | Probes `litert_lm` + `HORUS_LITERT_MODEL_PATH`; when native runtime or bundle is absent, reports `available=False`, `capability_class="unverified"` |

---

## 2. Read-Only Evidence from OSIRIS Node Alpha Repositories

Inspection of `/home/osiris/src/quantum-osiris/osiris-edge-bridge` (read-only) establishes the existing Node Alpha contract:

1. **Pinned Android Library (`osiris-edge-bridge/gradle/libs.versions.toml` & `app/build.gradle.kts`):**
   - Artifact: `com.google.ai.edge.litertlm:litertlm-android:0.6.0` (`compileOnly`, reflection-loaded at runtime).
   - NDK ABI filters: `arm64-v8a`, `x86_64`.
   - ProGuard rules (`app/proguard-rules.pro`) preserve `com.google.ai.edge.litertlm.**` JNI entrypoints.
2. **Engine Initialization Contract (`LiteRtLmBridgeService.kt` & `ModelChoice.kt`):**
   - Scans `files/models/` for `.litertlm` or `.task` files.
   - Instantiates `com.google.ai.edge.litertlm.EngineConfig(modelPath, Backend.GPU, cacheDir)` and `com.google.ai.edge.litertlm.Engine(config)`, preferring `LiteRT-LM GPU (Adreno / OpenCL)` over Termux Ollama (`127.0.0.1:11434`) when a `.litertlm` bundle is staged.
   - Fails closed when neither a staged `.litertlm`/`.task` bundle nor a local Ollama model is present (never spoofs echo output as model inference).
3. **Loopback IPC Boundary:**
   - `osiris-edge-bridge` exposes loopback HTTP/SSE on `127.0.0.1:8080`.
   - HORUS's local HTTP API (`horus serve`) binds `127.0.0.1:8775` by default to avoid port collisions with `osiris-edge-bridge` (`8080`), OSIRIS `ide_api.py` (`8765`), and Ollama (`11434`).

---

## 3. Compatibility Findings for HORUS `LiteRTLMProvider` (`src/horus/inference/litert.py`)

1. **No Python Wheel on Current `x86_64` Host (Python `3.14.4`):**
   - Verified via `importlib.util.find_spec("litert_lm")` returning `None`.
   - Pre-built `litert_lm` Python wheels primarily target standard CPython releases (`3.10`–`3.12`/`3.13`) and specific native C++ toolchains; Python `3.14.4` on Node Beta has no `litert_lm` runtime installed, and Node Beta's primary CUDA inference engine is already Ollama.
2. **Termux (`aarch64`) vs. Android App Process Boundary on Node Alpha:**
   - On Android, `litertlm-android` (`0.6.0`) runs inside the Android APK JVM/NDK process (`com.osiris.edge.bridge`) with direct access to Adreno OpenCL GPU / Hexagon NPU delegates, whereas Termux Python processes run in an unprivileged user-space POSIX sandbox without direct Android Java/JNI binder context.
   - Consequently, on Node Alpha:
     - Direct Python `LiteRTLMProvider` execution is `available=True` **only** if a native `litert_lm` Python package is built/installed for the active Python ABI AND `HORUS_LITERT_MODEL_PATH` points to an existing `.litertlm` or `.task` bundle.
     - Otherwise, Python CLI tools on Node Alpha should either route via Termux/local Ollama (`127.0.0.1:11434`) or communicate with an authorized Android loopback bridge (future H6+ transport adapter), while `LiteRTLMProvider` continues to report `available=False`, `capability_class="unverified"` honestly.
3. **Zero-Fabrication Guarantee:**
   - `LiteRTLMProvider.health()` checks both `importlib.util.find_spec("litert_lm")` and existence of `HORUS_LITERT_MODEL_PATH` on disk.
   - `LiteRTLMProvider.infer()` raises `ProviderUnavailableError` whenever either prerequisite is missing. It never simulates or falls back silently to fixtures.

---

## 4. Recommended Next Steps (Deferred to H6+ / Post-Qualification)

1. Validate `google-ai-edge/LiteRT-LM` C++ / Python wheel availability for `aarch64` Linux/Termux and Python `3.12+` without disturbing Node Beta's active campaign.
2. When Node Alpha device qualification is scheduled, add an explicit HTTP/SSE loopback bridge adapter (talking to `127.0.0.1:8080` with Ed25519 signing) as an attested mobile transport only after on-device measurement receipts are collected.
