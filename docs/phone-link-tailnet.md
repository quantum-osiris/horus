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
