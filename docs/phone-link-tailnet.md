# Phone ↔ PC link off the same Wi-Fi (Tailscale)

1. **Both nodes on one tailnet.** Install Tailscale on Windows (Node Beta) and on the Fold (Node Alpha); sign in with the same account. Note the phone's name (`tailscale status` in PowerShell).
2. **Phone, once:** Developer options → Wireless debugging → on. Then, over USB or the same Wi-Fi, run `adb tcpip 5555` so ADB listens on a fixed port.
3. **PC (WSL):**
   ```bash
   export HORUS_ALPHA_TAILNET=<phone-tailnet-name>
   scripts/horus-link-tailnet.sh          # loops, re-links after Wi-Fi/5G switches
   ```
   It keeps `adb connect` alive over the tailnet and re-applies `adb reverse` for ports 8790 (β worker) and 8775 (HORUS). The keyboard's "β Worker :8790" backend then reaches horus-cli at `127.0.0.1:8790` on the phone.
4. **PowerShell check:** `Test-NetConnection <phone-tailnet-name> -Port 5555`.
5. **Termux check (phone):** `curl -s http://127.0.0.1:8790/health`.

horus-cli and the worker keep binding `127.0.0.1` only. Nothing listens on `0.0.0.0`; Tailscale carries only the ADB connection.
Note: `adb tcpip 5555` resets on phone reboot. Repeat step 2 after a reboot.
