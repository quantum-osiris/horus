# Open Quantum in HORUS Quantum Agent Lab

The Android workbench can list eligible backends and request a price. The operator reviews the exact circuit and authorizes one job at the workstation. Submission spends [Full credits](https://docs.openquantum.com/concepts/credits/) when the quote is positive. HORUS uses the **Private** plan and **Standard** priority. There is no automatic switch to a public plan, a different organization or a different device.

## Configure a workstation

Use one trusted workstation and one private `HORUS_HOME` per billing organization. Run the service and operator CLI under the same OS user with the same home. Keep credentials in the operator's secret manager. Use Python 3.12 or later in a dedicated environment.

```bash
python -m pip install -e '.[openquantum-lab]'
horus open-quantum --help
```

1. Configure the service and operator environment with `HORUS_OPEN_QUANTUM=1`, `OPENQUANTUM_ORGANIZATION_ID` (explicit billing UUID), and the [SDK key](https://www.openquantum.com/settings/keys) as `OPENQUANTUM_CLIENT_ID` and `OPENQUANTUM_CLIENT_SECRET`. Alternatively use `OPENQUANTUM_SDK_KEY_JSON` when both variables are absent. Keep keys out of the app, source tree, command line and chat.
2. Run `horus open-quantum catalog`. This authenticates and lists online, accepting OpenQASM QPUs and simulators from the first 20 classes. An empty list means no eligible targets on that page. The existing `horus backends` command stays offline.
3. Run `horus open-quantum upload-host` for an unused storage ticket. The command only displays the candidate DNS name. Verify ownership with the provider before setting `OPENQUANTUM_UPLOAD_HOST` to that exact lowercase hostname. The command sends no circuit. A changed destination blocks upload.
4. On a separate Neon development branch, have a migration owner apply [the migration](../scripts/open-quantum-receipts.sql) once. Grant the resulting `horus_oq_writer` role to a dedicated non-owner application login without other grants. Give **only the operator CLI** its standard PostgreSQL URI in `HORUS_OQ_NEON_URL`. Use the Neon hostname ending in `.neon.tech`, username, password and database. The driver requires verified TLS with system roots and channel binding. The writer can append through the function and has no direct table access.
5. Start HORUS with a repository and the configured service environment. For a paired Fold use the [phone link](../android/README.md) and the same workstation for review. Restart any already-running service with the new environment. No browser, model, phone or HTTP endpoint receives the Neon password or approval authority.

## Review one job

In **Quantum Agent Lab → Source**, choose **OpenQASM 3 → Open in IDE**. Compile the draft in the workbench, then select **Open Quantum → Load backends**. Select a target, enter 1–4,096 shots and inspect the program (up to 64 KiB). **Upload and preview cost** sends the exact compiled bytes to Open Quantum for [preparation and pricing](https://docs.openquantum.com/core-sdk/job-submission/). The provider may retain uploaded data even when you decline. Do not upload sensitive circuits.

A workstation-only preview is also available. Replace the shell variables with a catalog ID and a local circuit path. This command uploads the file.

```bash
horus open-quantum preview "$QASM_FILE" --backend "$BACKEND_ID" --shots 256 --upload
```

Use **Copy review command** or run `horus open-quantum approve "$REQUEST_ID"` locally. Check the quote SHA-256 against the phone, the displayed program, organization, QPU or simulator, shots, priority and Full credits. A quote lasts five minutes. Choosing a new circuit does not change an earlier preparation. Decline any obsolete request. Type the displayed phrase only if you intend to submit. Any other input declines. There is no unattended approval flag.

HORUS rechecks the backend and exact preparation, consumes the local request and commits the approval receipt before a single create attempt. The provider accepts preparation, organization, plan and priority IDs. Its API has no separate maximum-price parameter. Treat the figure as a quote. The provider determines the final charge. Check billing in the provider portal.

For paid jobs, the first authorized balance sets the local budget. Quotes may consume at most 25% of remaining whole Full credits and 70% cumulatively, preserving 30% of the initial balance. HORUS conservatively counts submitted quotes and the latest available balance. This local guard cannot coordinate other workstations or external spending.

## Status and recovery

Use **Refresh status** or `horus open-quantum status "$REQUEST_ID"`. The CLI also shows the provider preparation ID for manual review. A submission receipt establishes acceptance by the scheduler. Completion, hardware execution and scientific results require separate evidence.

| State | Action |
| --- | --- |
| PREVIEW | Review within five minutes or decline. |
| DECLINED, EXPIRED, CHANGED or BLOCKED | No create was authorized for dispatch. Inspect the reason before requesting another quote. |
| APPROVED or UNKNOWN | Check the provider portal before any further action. Never retry job creation after an uncertain response. |
| SUBMITTED | Check the job ID in the portal. |
| Missing Neon outcome hash | Run `horus open-quantum sync "$REQUEST_ID"`. This retries only the saved outcome. |

If the portal shows an existing job for an unresolved preparation, run `horus open-quantum reconcile "$REQUEST_ID" "$JOB_ID"`. HORUS reads that job, verifies its identity, preparation, plan and priority, and appends the evidence. An existing UNKNOWN receipt stays in the chain. Unresolved paid requests and missing outcome receipts hold further paid submissions for that organization. Without a positive match, preserve the journal and investigate with the provider. There is no override that assumes a lost response meant failure.

The private SQLite journal under `$HORUS_HOME/open-quantum` retains the program for operator review. It clears the program when consumed or declined, or on the next journal access after expiration. It retains the quote and recovery records. Neon receives only versioned metadata, timestamps, IDs, quoted credits, shots and hashes. The source digest is supplied by the client. HORUS independently hashes the uploaded QASM. The operator digest identifies a local OS account and host. RFC 8785 SHA-256 links detect changes but do not prove a human identity or a hardware result.

To disable, unset `HORUS_OPEN_QUANTUM` and restart the service. Preserve both journals. Revoke the writer grant if retiring the integration.

## Offline verification

Run these tests as an unprivileged user. They exercise the pinned SDK against mocked HTTP, the paired TLS link and a temporary local PostgreSQL cluster. Without the test-only `pgserver` dependency, the PostgreSQL cases skip.

```bash
python -m pip install -e '.[dev,openquantum-lab]' pgserver==0.1.4
python -B -m pytest -p no:cacheprovider -rs tests/test_oq_*.py tests/test_backend_review.py tests/test_link.py
```
