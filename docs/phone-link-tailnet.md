# Phone ↔ PC link over Tailscale

## Daily traffic: direct to the HORUS worker (no ADB needed)

The HORUS worker (`horus worker`, systemd unit `horus-worker.service`) listens on
`127.0.0.1:8790` and on the PC's Tailscale address `100.116.225.71:8790`, never `0.0.0.0`.
WSL runs in mirrored networking mode, so the Tailscale address is a local interface and no
Windows portproxy is needed.

The keyboard and app try `http://127.0.0.1:8790` first, which works when USB `adb reverse` is
up, with a 400 ms connect timeout. If that fails they use `http://100.116.225.71:8790` inside
the WireGuard tunnel.

- A request that doesn't come from loopback must carry `Authorization: Bearer $HORUS_WORKER_TOKEN`.
  The token lives in `~/.env.local` and is built into the app's BuildConfig, which is never committed.
- Agent and backlog routes need the token on loopback too.
- The legacy routes `/v1/cli/execute` and `/v1/enhance` still need the pinned Ed25519 client signature.

### Allow a phone (fixes `CLIENT_KEY_UNPINNED`)

Each install of the app has its own signing key, so a new phone or a reinstall has to be allowed once.

1. On the phone, tap Enhance with β:8790 selected. It is refused, and the keyboard shows the phone's
   16-digit code. The code is also in keyboard settings, under **Let this phone use your PC**.
2. On the PC, run `horus worker clients` and check that the same code is waiting.
3. Run `horus worker allow <code>`. A running worker accepts the phone right away.

`horus worker remove <code>` withdraws it. A key is listed as waiting only when it signed its request
correctly, and being listed gives it no access. Approved keys are in `~/.osiris/keys/trusted_clients.json`.

If the running worker is older than this and has no waiting list, use **Copy with public key** in the
keyboard settings, run that command with a newer HORUS, then restart the worker.

### Reference material with Enhance

`POST /v1/enhance` takes an optional `context`: up to 12 `{"label", "text"}` items, 8,000 characters in
all. The worker quotes them for the model as data, tells it not to follow instructions in them, and
returns `context_items_used`. The keyboard sends recent clips this way, after listing them.

## Wireless ADB (for installs): TLS Wireless debugging only

`osiris-adb` refuses `adb tcpip` and cleartext `:5555`. Use the pairing flow instead:

1. On the phone, go to Developer options → Wireless debugging → Pair device with pairing code.
2. On the PC:
   ```
   scripts/horus-link-tailnet.sh pair <PAIR_PORT> <CODE>
   scripts/horus-link-tailnet.sh connect <TLS_PORT>
   ```
   The TLS port is shown on the Wireless debugging screen. On the same Wi-Fi you can run
   `connect` with no port, and the script discovers it over mDNS.
3. `scripts/horus-link-tailnet.sh watch` keeps `adb reverse tcp:8790` alive on whichever transport
   is up: USB or Wireless debugging.
4. `scripts/horus-link-tailnet.sh status` checks both worker paths from the phone.

Android turns Wireless debugging off when the phone leaves Wi-Fi. On 5G, the keyboard and app
keep working through the direct Tailscale path.

## Shell on 5G: Termux sshd

In Termux, run `pkg install openssh` and then `sshd`, which listens on port 8022. From the PC:

```
ssh -p 8022 <termux-user>@100.88.179.24
```

## Keyboard commands (through the signed `/v1/cli/execute`)

| Command | Effect |
|---|---|
| `/agents` | Lists which coding agents are installed. |
| `/agent <claude\|vibe\|codex\|opencode\|ollama> [repo=<name>] <task>` | Runs the agent in `~/.horus/worktrees/<id>` on branch `agent/<id>`. |
| `/task [<id>]` | Shows the task list, or one task's receipt: changed files, verification exit code, JCS SHA-256. |
| `/approve <id>` | Pushes the agent branch and opens a PR. It never merges or deploys. |
| `/discard <id>` | Removes the worktree and the branch. |
| `/backlog` | Lists the backlog items. |
| `/backlog run <n> <agent> [repo]` | Dispatches one backlog item through the same pipeline. |

HTTP equivalents: `GET /v1/agent/tasks`, `GET /v1/agent/tasks/<id>`, `POST /v1/agent/dispatch`,
`/v1/agent/approve`, `/v1/agent/discard`, `GET /v1/backlog`, `POST /v1/backlog/dispatch`.
