# Quantum Agent Lab (`15bd95e`) & HORUS (`fd7d665`) Reconciled Architecture Blueprint

## 1. Reconciled Multi-Repo Baseline (Dec 21, 2026)

Following your local AGILE and repository reconciliation across Node Beta (`WSL2`), all four core repositories and staged integration bundles map onto a single execution order (`Track 4` $\to$ `Track 1` $\to$ `Track 3` $\to$ `Track 2`):

| Repository / Bundle | Verified Commit / Artifact | Reconciled Role & Required Surgical Action |
| :--- | :--- | :--- |
| **`quantum-osiris/horus`** | `fd7d665` | Owns AGILE kit (`AGILE/plan.py`, `witness.py`), bounded traversal (`W3`), writer fencing (`W5` / `HA-03`), 713-line `aider_reasoning.py`, `HA-10` (`android/keyboard`), Capture Broker (`127.0.0.1:8775`), `HeavyHexMPS`, and `HorusJobCardGate`. |
| **`quantum-osiris/quantum-ide`** | `15bd95e` | Owns Next.js workbench (`/ide-platform/editor`), incoming `/studio` (`QuantumAgentLab_Studio (1).patch` with 4-line conflict at `osiris-top-nav.tsx:39`), `measurement-precision.patch`, BlueQubit BYOK, and `/api/horus/*` loopback proxies. |
| **`quantum-osiris/dnalang-core`** | `f9cf3ba` (`PR #17` + `T1.1`/`T1.2`) | Owns normative `dna::}{::lang` compiler ($539+$ tests passing), PennyLane lowering, 156Q compositional verifier, and offline QPU qualification increments **A1** ($4\text{Q}$ GHZ phase/uncompute) and **E1** ($d \in \{3, 5, 7\}$ repetition syndromes). |
| **`quantum-osiris/osiris-cli`** | `d48ca89d` | Owns archived hardware forensic corpus (`corpus_provenance.py`, dual-layer receipts) and fail-closed simulator/RQC CLI commands. |
| **`HORUS_Integration.zip`** | Staged in `quantum-ide/` | Extract **without** `install.py`. Reconcile BlueQubit BYOK, HORUS Capture UI, `/studio` assets, and stage `ACCOUNT-RLS.sql` + `20261220000001_org_member_role_guard.sql` for review. |

---

## 2. Reconciling the Four Staged Seams Cleanly

### 2.1 Resolving `components/layout/osiris-top-nav.tsx:39` (`/studio` Patch)

When applying `docs/QuantumAgentLab_Studio (1).patch` (`11` files, $+1,327$ lines) onto `quantum-ide` @ `15bd95e`:

* Keep all post-PR `#69` deletions intact (ensure no legacy `/nexus` or Quantinuum nav entry is reintroduced by the patch context).
* Insert the `/studio` navigation entry beside `/ide-platform/editor` (`Workbench`) and `/verify` (`Verify & Ledger`) so Fold 8 inner-display (`821px`) and desktop (`1440px`) viewports render Bloch sphere, shot histograms, and `.dna` source provenance without horizontal clipping.

### 2.2 Staging `HORUS_Integration.zip` Without Executing `install.py`

* Unpack `HORUS_Integration.zip` into `/tmp/horus_integration_stage/` and quarantine `install.py` permanently (`SYS-025`).
* Route browser HORUS Capture requests exclusively through the Next.js server-side loopback proxy (`app/api/horus/inbox/[[...path]]/route.ts` $\to$ `http://127.0.0.1:8775/api/inbox/...`), matching `app/api/horus/sessions/[[...path]]/route.ts` so `HORUS_LOCAL_TOKEN` remains server-only.
* Combine `ACCOUNT-RLS.sql` and `audit/proposed-migrations/20261220000001_org_member_role_guard.sql` into numbered migration files under review before any remote database execution.
* Verify `lib/osiris/providers/ibm-ionq.ts` uses `https://quantum.cloud.ibm.com` rather than the retired `api.quantum-computing.ibm.com` host, and audit all imported `.html`/`.tsx` strings against `SYS-024` retracted constants (`51.843`, `0.97871`, `2.176435e-8`, `negentropy gap`).

### 2.3 `HA-10` Alignment on `horus` (`android/keyboard`) & Capture Broker

* Point `HA-10` in `horus/AGILE/Backlog/roadmap.json` to `horus` (`android/keyboard`).
* Keep `OsirisSmartKeyboardService` (`127.0.0.1:8765`, $\le 64\text{ KiB}$, zero `INTERNET` permission) strictly isolated from `HorusShareIntakeActivity` (`ACTION_PROCESS_TEXT` and `ACTION_SEND` routing to `127.0.0.1:8775` / `8080`), masking `InputType.TYPE_MASK_CLASS` and `InputType.TYPE_MASK_VARIATION` separately in `PrivacyInputFilter.kt` and preserving Fold 8 APK signing certificate `94b33f7cb98c709205b4ae5a86a7bf8d10e09f57377f528e40efadf1a8152f5a`.
* Pipe LLM proposal streams through `ReasoningStreamFilter` (`src/horus/assimilated/aider_reasoning.py`) prior to `dnalang-core` parsing so `<think>` tokens cannot corrupt `.dna` syntax checks.

### 2.4 `A1` + `E1` Qualification & Atomic `HorusJobCardGate`

* **A1 ($4\text{Q}$ GHZ Phase & Uncompute):** Verify both forward state preparation ($|0000\rangle + e^{i\phi}|1111\rangle)/\sqrt{2}$ phase sensitivity under $R_Z(\phi)$ and exact adjoint uncomputation returning $100\%$ population to $|0000\rangle$ (catching silent phase or CNOT-direction bugs that bitstring-only Z-basis GHZ checks miss).
* **E1 ($d \in \{3, 5, 7\}$ Repetition Syndromes):** Verify syndrome bit extraction across all single- and two-qubit data/measurement fault patterns, Gate `G3` exact shot conservation, and monotonic logical error rate suppression ($P_L(d=7) < P_L(d=5) < P_L(d=3)$).
* **`HeavyHexMPS` & `HorusJobCardGate`:** Enforce atomic `"a+b"` `fcntl.LOCK_EX` offset-0 re-reads + `os.fsync()` on single-use nonces, `dataclasses.replace` on card test fixtures, `hardware: False` across all BlueQubit simulator tiers, and `shots: None` on `pps.cpu` Pauli-path receipts.

---

## 3. Server-Side Next.js Loopback Proxy (`app/api/horus/inbox/[[...path]]/route.ts`)

```typescript
// app/api/horus/inbox/[[...path]]/route.ts
import { NextRequest, NextResponse } from "next/server";

const DEFAULT_HORUS_LOOPBACK = "http://127.0.0.1:8775";
const MAX_CAPTURE_BODY_BYTES = 65_536;

function resolveLoopbackBaseUrl(): string {
  const raw = (
    process.env.HORUS_LOOPBACK_URL ??
    process.env.HORUS_API_URL ??
    DEFAULT_HORUS_LOOPBACK
  ).trim();
  const parsed = new URL(raw);
  const allowedHosts = new Set(["127.0.0.1", "localhost", "[::1]"]);
  if (parsed.protocol !== "http:" || !allowedHosts.has(parsed.hostname.toLowerCase())) {
    throw new Error("NON_LOOPBACK_HORUS_TARGET_BLOCKED");
  }
  return parsed.origin;
}

function buildUpstreamHeaders(): HeadersInit {
  const headers: Record<string, string> = {
    Accept: "application/json",
    "Content-Type": "application/json; charset=utf-8",
    "X-Horus-Client-Surface": "quantum-ide-proxy",
  };
  const token = (process.env.HORUS_LOCAL_TOKEN ?? process.env.HORUS_TOKEN ?? "").trim();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

async function forwardToHorus(
  req: NextRequest,
  pathSegments: string[] | undefined
): Promise<NextResponse> {
  let baseUrl: string;
  try {
    baseUrl = resolveLoopbackBaseUrl();
  } catch (err) {
    return NextResponse.json(
      {
        error: "LOOPBACK_POLICY_DENIED",
        detail: err instanceof Error ? err.message : "Invalid loopback URL",
      },
      { status: 500 }
    );
  }

  const subPath = (pathSegments ?? []).map(encodeURIComponent).join("/");
  const upstreamUrl = new URL(
    subPath ? `/api/inbox/${subPath}` : "/api/inbox/captures",
    baseUrl
  );
  req.nextUrl.searchParams.forEach((val, key) => {
    upstreamUrl.searchParams.set(key, val);
  });

  let bodyBytes: Uint8Array | undefined;
  if (req.method !== "GET" && req.method !== "HEAD") {
    const te = req.headers.get("transfer-encoding") ?? "";
    if (te.toLowerCase().includes("chunked")) {
      return NextResponse.json(
        {
          error: "CHUNKED_TRANSFER_REJECTED",
          detail: "SYS-021 intake requires a fixed Content-Length <= 65536 bytes.",
        },
        { status: 411 }
      );
    }
    const buf = new Uint8Array(await req.arrayBuffer());
    if (buf.byteLength > MAX_CAPTURE_BODY_BYTES) {
      return NextResponse.json(
        {
          error: "PAYLOAD_TOO_LARGE",
          detail: `Payload (${buf.byteLength} B) exceeds ${MAX_CAPTURE_BODY_BYTES}-byte cap.`,
        },
        { status: 413 }
      );
    }
    bodyBytes = buf;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15_000);

  try {
    const resp = await fetch(upstreamUrl.toString(), {
      method: req.method,
      headers: buildUpstreamHeaders(),
      body: bodyBytes ? Buffer.from(bodyBytes) : undefined,
      cache: "no-store",
      signal: controller.signal,
    });
    const text = await resp.text();
    return new NextResponse(text, {
      status: resp.status,
      headers: {
        "Cache-Control": "no-store",
        "Content-Type": resp.headers.get("content-type") ?? "application/json",
      },
    });
  } catch {
    return NextResponse.json(
      {
        status: "HORUS_DAEMON_OFFLINE",
        loopback_expected: baseUrl,
        detail: "HORUS loopback daemon unreachable on 127.0.0.1:8775; Tier 1 browser simulation remains active.",
      },
      { status: 503 }
    );
  } finally {
    clearTimeout(timer);
  }
}

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ path?: string[] }> }
): Promise<NextResponse> {
  const { path } = await context.params;
  return forwardToHorus(req, path);
}

export async function POST(
  req: NextRequest,
  context: { params: Promise<{ path?: string[] }> }
): Promise<NextResponse> {
  const { path } = await context.params;
  return forwardToHorus(req, path);
}
```

---

## 4. End-to-End Verification Checklist Across All 4 Tracks

1. **Track 4 (`horus` @ `fd7d665`):**
   * `python3 AGILE/plan.py check` $\to$ exit `0` (`HA-10` bound to `horus` `android/keyboard`).
   * `python3 AGILE/witness.py` $\to$ exit `0`.
   * `pytest` $\to$ `aider_reasoning.py` (`ReasoningStreamFilter`) and `sessions.py` / `service.py` green.
2. **Track 1 (`horus` Capture Broker + `horus/android`):**
   * `POST /api/inbox/captures` strips Trojan Source bidi characters, writes RFC 8785 JCS hash-chained receipts with decimal-string `timestamp_ns` / `monotonic_nonce`, blocks nonce replay (`401`), blocks `UNTRUSTED_EXTERNAL` `mode="advance"` (`403`), and qualifies `.dna` via `dnalang-core`.
   * `PrivacyInputFilter` unit tests pass masked password/OTP/incognito bypass checks; APK signing cert `94b33f7cb98c709205b4ae5a86a7bf8d10e09f57377f528e40efadf1a8152f5a` verified intact.
3. **Track 3 (`dnalang-core` @ `f9cf3ba` + `horus` providers):**
   * Offline QPU qualification tests **A1** ($4\text{Q}$ GHZ phase + uncompute) and **E1** ($d \in \{3, 5, 7\}$ repetition syndromes) pass.
   * `HeavyHexMPS` ($10\text{Q}$ dense parity $\le 10^{-12}$, $32\text{Q}$ split-sample purity) and 4-process `fcntl.LOCK_EX` `HorusJobCardGate` tests pass with zero live cloud calls.
4. **Track 2 (`quantum-ide` @ `15bd95e`):**
   * `measurement-precision.patch` + `/studio` patch (`osiris-top-nav.tsx:39` conflict resolved) + surgical `HORUS_Integration.zip` (`install.py` excluded) pass `npx tsc --noEmit`, `npm test`, and Playwright viewport checks (`1440x900`, `821x986`, `475x1060`).