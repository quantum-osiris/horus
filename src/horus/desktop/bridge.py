# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Authenticated pipe-only WSL2 <-> Windows UIA desktop automation bridge."""

from __future__ import annotations

import base64
import json
import secrets
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from horus.browser.cdp import wsl_to_windows_path
from horus.security import SafePathError, SafePathGuard


class DesktopPolicyError(PermissionError):
    """Raised when an unauthorized application, PID, save path, or stop state blocks an action."""


class DesktopBridgeError(RuntimeError):
    """Raised when the Windows desktop bridge fails or times out."""


@dataclass(frozen=True)
class DesktopPolicy:
    allowed_processes: tuple[str, ...] = ("notepad", "notepad.exe")
    allowed_save_dir: Path | None = None
    max_actions: int = 50
    timeout_s: float = 15.0


def _ps_encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _escape_sendkeys(text: str) -> str:
    # Escape SendKeys special characters: + ^ % ~ ( ) { } [ ]
    out: list[str] = []
    for ch in text:
        if ch == "\n":
            out.append("{ENTER}")
        elif ch == "\t":
            out.append("{TAB}")
        elif ch in ("+", "^", "%", "~", "(", ")", "{", "}", "[", "]"):
            out.append("{" + ch + "}")
        else:
            out.append(ch)
    return "".join(out)


_PS_DESKTOP_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms,System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class HorusWin32 {
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
}
"@

$EXPECTED_TOKEN = '__TOKEN__'

function Get-WindowBounds([IntPtr]$hwnd) {
    $r = New-Object HorusWin32+RECT
    [void][HorusWin32]::GetWindowRect($hwnd, [ref]$r)
    return [ordered]@{
        left = $r.Left; top = $r.Top;
        width = ($r.Right - $r.Left); height = ($r.Bottom - $r.Top)
    }
}

function Walk-UiaTree($elem, [int]$depth, [int]$maxDepth, [int]$maxNodes, [System.Collections.ArrayList]$acc) {
    if ($null -eq $elem -or $acc.Count -ge $maxNodes) { return }
    $cur = $elem.Current
    [void]$acc.Add([ordered]@{
        depth = $depth
        control_type = $cur.ControlType.ProgrammaticName
        name = ([string]$cur.Name)
        automation_id = ([string]$cur.AutomationId)
        class_name = ([string]$cur.ClassName)
    })
    if ($depth -ge $maxDepth -or $acc.Count -ge $maxNodes) { return }
    try {
        $children = $elem.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
        foreach ($c in $children) {
            if ($acc.Count -ge $maxNodes) { break }
            Walk-UiaTree $c ($depth + 1) $maxDepth $maxNodes $acc
        }
    } catch {}
}

function Find-DocTabs([string]$procName, [string]$docTitle) {
    # Tabbed Notepad hosts documents of many unrelated sessions in shared processes.
    # A document is identified ONLY by its exact (unique) tab name: "<title>. Unmodified." / "<title>. Modified."
    $hits = @()
    $pids = @(Get-Process -Name $procName -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    if ($pids.Count -eq 0 -or -not $docTitle) { return $hits }
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $tabCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)
    foreach ($procId in $pids) {
        $pc = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $procId)
        foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $pc)) {
            foreach ($t in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $tabCond)) {
                $n = [string]$t.Current.Name
                if ($n -eq ($docTitle + '. Unmodified.') -or $n -eq ($docTitle + '. Modified.')) {
                    $hits += ,@{ tab = $t; win = $w; pid = $procId; modified = $n.EndsWith('. Modified.') }
                }
            }
        }
    }
    return $hits
}

function Use-DocWindow($p, $req) {
    # Select the caller's own document tab (if one is bound) and return the window handle to drive.
    if ($req.doc_title) {
        $m = @(Find-DocTabs ([string]$req.process_name) ([string]$req.doc_title))
        if ($m.Count -ne 1) { throw "doc_tab_not_unique_or_missing:$($m.Count)" }
        $sel = $m[0].tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
        $sel.Select()
        Start-Sleep -Milliseconds 120
        return [IntPtr][int64]$m[0].win.Current.NativeWindowHandle
    }
    return $p.MainWindowHandle
}

function Find-TargetProcess([int]$targetPid) {
    $p = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if ($null -eq $p) { return $null }
    if ($p.MainWindowHandle -ne [IntPtr]::Zero) { return $p }
    $byName = Get-Process -Name $p.ProcessName -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } | Select-Object -First 1
    return $byName
}

Write-Output (@{ok=$true; ready=$true} | ConvertTo-Json -Compress)

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if (-not $line.Trim()) { continue }
    try {
        $req = $line | ConvertFrom-Json
        if ($req.token -ne $EXPECTED_TOKEN) {
            Write-Output (@{ok=$false; error='unauthorized_session_token'} | ConvertTo-Json -Compress)
            continue
        }
        $op = [string]$req.op
        if ($op -eq 'probe') {
            $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
            $v = [System.Windows.Forms.SystemInformation]::VirtualScreen
            Write-Output (@{
                ok=$true
                available=$true
                uia_available=$true
                screen_width=$b.Width
                screen_height=$b.Height
                virtual_width=$v.Width
                virtual_height=$v.Height
                dpi_aware_note='Windows primary & virtual screen reported via System.Windows.Forms'
            } | ConvertTo-Json -Compress)
        } elseif ($op -eq 'list_windows') {
            $lim = [int]$req.limit
            $wins = New-Object System.Collections.ArrayList
            $procs = Get-Process | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero -and $_.MainWindowTitle }
            foreach ($p in $procs) {
                [void]$wins.Add([ordered]@{
                    pid = $p.Id
                    process_name = $p.ProcessName
                    title = $p.MainWindowTitle
                    hwnd = $p.MainWindowHandle.ToInt64()
                    bounds = (Get-WindowBounds $p.MainWindowHandle)
                })
                if ($wins.Count -ge $lim) { break }
            }
            Write-Output (@{ok=$true; windows=@($wins.ToArray())} | ConvertTo-Json -Compress -Depth 6)
        } elseif ($op -eq 'screenshot') {
            $vb = [System.Windows.Forms.SystemInformation]::VirtualScreen
            $bmp = New-Object System.Drawing.Bitmap($vb.Width, $vb.Height)
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            $g.CopyFromScreen($vb.Left, $vb.Top, 0, 0, $bmp.Size)
            $ms = New-Object System.IO.MemoryStream
            $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
            $b64 = [Convert]::ToBase64String($ms.ToArray())
            $g.Dispose(); $bmp.Dispose(); $ms.Dispose()
            Write-Output (@{ok=$true; width=$vb.Width; height=$vb.Height; png_base64=$b64} | ConvertTo-Json -Compress)
        } elseif ($op -eq 'launch') {
            $exe = [string]$req.executable
            $argList = @($req.args)
            $beforeIds = @(Get-Process | Where-Object { $_.ProcessName -match ([System.IO.Path]::GetFileNameWithoutExtension($exe)) } | ForEach-Object { $_.Id })
            $docTitle = ''
            if ($argList.Count -gt 0) { $docTitle = [System.IO.Path]::GetFileName([string]$argList[$argList.Count - 1]) }
            $procBase = [System.IO.Path]::GetFileNameWithoutExtension($exe)
            if ($docTitle -and (@(Find-DocTabs $procBase $docTitle)).Count -gt 0) {
                Write-Output (@{ok=$false; error="document already open: $docTitle (refusing to adopt a tab not created by this launch)"} | ConvertTo-Json -Compress)
                continue
            }
            if ($argList.Count -gt 0) {
                $p = Start-Process -FilePath $exe -ArgumentList $argList -PassThru
            } else {
                $p = Start-Process -FilePath $exe -PassThru
            }
            $winProc = $null
            $sharedWin = $null
            $deadline = (Get-Date).AddSeconds(12)
            while ((Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 150
                $pCheck = Get-Process -Id $p.Id -ErrorAction SilentlyContinue
                if ($pCheck -and $pCheck.MainWindowHandle -ne [IntPtr]::Zero) { $winProc = $pCheck; break }
                $base = [System.IO.Path]::GetFileNameWithoutExtension($exe)
                $fresh = Get-Process -Name $base -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero -and ($beforeIds -notcontains $_.Id) } | Select-Object -First 1
                if ($fresh) { $winProc = $fresh; break }
                if ($docTitle) {
                    # Tabbed host: the file opened as a new tab inside an already-running (user-owned) process.
                    $m = @(Find-DocTabs $base $docTitle)
                    if ($m.Count -eq 1) {
                        $sharedWin = $m[0].win
                        $winProc = Get-Process -Id $m[0].pid -ErrorAction SilentlyContinue
                        if ($winProc) { break }
                    }
                }
            }
            if ($null -eq $winProc) {
                try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } catch {}
                Write-Output (@{ok=$false; error="Timed out waiting for launched application window ($exe)"} | ConvertTo-Json -Compress)
            } else {
                $isShared = ($null -ne $sharedWin) -or ($beforeIds -contains $winProc.Id)
                $outHwnd = $winProc.MainWindowHandle.ToInt64()
                if ($null -ne $sharedWin) { $outHwnd = [int64]$sharedWin.Current.NativeWindowHandle }
                Write-Output (@{
                    ok=$true; pid=$winProc.Id; spawned_pid=$p.Id; process_name=$winProc.ProcessName;
                    title=$winProc.MainWindowTitle; hwnd=$outHwnd; shared=$isShared; doc_title=$docTitle
                } | ConvertTo-Json -Compress)
            }
        } elseif ($op -eq 'inspect_tree') {
            $tpid = [int]$req.pid
            $p = Find-TargetProcess $tpid
            if ($null -eq $p) {
                Write-Output (@{ok=$false; error="Window not found for pid=$tpid"} | ConvertTo-Json -Compress)
                continue
            }
            $root = [System.Windows.Automation.AutomationElement]::FromHandle((Use-DocWindow $p $req))
            $nodes = New-Object System.Collections.ArrayList
            Walk-UiaTree $root 0 ([int]$req.max_depth) ([int]$req.max_nodes) $nodes
            Write-Output (@{
                ok=$true; pid=$p.Id; process_name=$p.ProcessName; title=$p.MainWindowTitle;
                nodes=@($nodes.ToArray())
            } | ConvertTo-Json -Compress -Depth 6)
        } elseif ($op -eq 'type_text') {
            $tpid = [int]$req.pid
            $p = Find-TargetProcess $tpid
            if ($null -eq $p) {
                Write-Output (@{ok=$false; error="Window not found for pid=$tpid"} | ConvertTo-Json -Compress)
                continue
            }
            [void][HorusWin32]::ShowWindowAsync((Use-DocWindow $p $req), 9)
            [void][HorusWin32]::SetForegroundWindow((Use-DocWindow $p $req))
            Start-Sleep -Milliseconds 150
            $root = [System.Windows.Automation.AutomationElement]::FromHandle((Use-DocWindow $p $req))
            $docCond = New-Object System.Windows.Automation.OrCondition(
                (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document)),
                (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit))
            )
            $targetElem = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $docCond)
            $usedPattern = 'sendkeys'
            if ($null -ne $targetElem) {
                try { $targetElem.SetFocus() } catch {}
                $vp = $null
                if ($targetElem.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                    $vp.SetValue([string]$req.raw_text)
                    $usedPattern = 'uia_value_pattern'
                } else {
                    [System.Windows.Forms.SendKeys]::SendWait([string]$req.escaped_keys)
                }
            } else {
                [System.Windows.Forms.SendKeys]::SendWait([string]$req.escaped_keys)
            }
            Start-Sleep -Milliseconds 150
            Write-Output (@{ok=$true; pid=$p.Id; method=$usedPattern} | ConvertTo-Json -Compress)
        } elseif ($op -eq 'get_text') {
            $tpid = [int]$req.pid
            $p = Find-TargetProcess $tpid
            if ($null -eq $p) {
                Write-Output (@{ok=$false; error="Window not found for pid=$tpid"} | ConvertTo-Json -Compress)
                continue
            }
            $root = [System.Windows.Automation.AutomationElement]::FromHandle((Use-DocWindow $p $req))
            $docCond = New-Object System.Windows.Automation.OrCondition(
                (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document)),
                (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit))
            )
            $targetElem = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $docCond)
            $extracted = ''
            if ($null -ne $targetElem) {
                $tp = $null; $vp = $null
                if ($targetElem.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
                    $extracted = $tp.DocumentRange.GetText(-1)
                } elseif ($targetElem.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                    $extracted = $vp.Current.Value
                }
            }
            Write-Output (@{ok=$true; pid=$p.Id; text=[string]$extracted} | ConvertTo-Json -Compress)
        } elseif ($op -eq 'send_keys') {
            $tpid = [int]$req.pid
            $p = Find-TargetProcess $tpid
            if ($null -eq $p) {
                Write-Output (@{ok=$false; error="Window not found for pid=$tpid"} | ConvertTo-Json -Compress)
                continue
            }
            [void][HorusWin32]::SetForegroundWindow((Use-DocWindow $p $req))
            Start-Sleep -Milliseconds 120
            [System.Windows.Forms.SendKeys]::SendWait([string]$req.keys)
            Start-Sleep -Milliseconds 200
            Write-Output (@{ok=$true; pid=$p.Id} | ConvertTo-Json -Compress)
        } elseif ($op -eq 'save_dialog_or_ctrl_s') {
            $tpid = [int]$req.pid
            $destWin = [string]$req.dest_win
            $p = Find-TargetProcess $tpid
            if ($null -eq $p) {
                Write-Output (@{ok=$false; error="Window not found for pid=$tpid"} | ConvertTo-Json -Compress)
                continue
            }
            [void][HorusWin32]::SetForegroundWindow((Use-DocWindow $p $req))
            Start-Sleep -Milliseconds 150
            [System.Windows.Forms.SendKeys]::SendWait('^s')
            Start-Sleep -Milliseconds 900
            $root = [System.Windows.Automation.AutomationElement]::FromHandle((Use-DocWindow $p $req))
            $dlg = $root.FindFirst(
                [System.Windows.Automation.TreeScope]::Children,
                (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, '#32770'))
            )
            $dialogUsed = $false
            if ($null -eq $dlg) {
                # Also inspect desktop root for Save dialogs owned by same PID.
                $pidCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
                $wins = [System.Windows.Automation.AutomationElement]::RootElement.FindAll([System.Windows.Automation.TreeScope]::Children, $pidCond)
                foreach ($w in $wins) {
                    if ($w.Current.ClassName -eq '#32770') { $dlg = $w; break }
                }
            }
            if ($null -ne $dlg) {
                $dialogUsed = $true
                [System.Windows.Forms.SendKeys]::SendWait([string]$req.escaped_dest + '{ENTER}')
                Start-Sleep -Milliseconds 700
                # Handle confirm-overwrite dialog if target pre-existed.
                [System.Windows.Forms.SendKeys]::SendWait('%y')
                Start-Sleep -Milliseconds 300
            }
            Write-Output (@{ok=$true; pid=$p.Id; dialog_used=$dialogUsed; dest_win=$destWin} | ConvertTo-Json -Compress)
        } elseif ($op -eq 'close_doc') {
            # Close exactly one document tab (matched by its exact unique name); never kills a process.
            $m = @(Find-DocTabs ([string]$req.process_name) ([string]$req.doc_title))
            if ($m.Count -eq 0) {
                Write-Output (@{ok=$true; closed=$false; reason='absent'} | ConvertTo-Json -Compress)
                continue
            }
            if ($m.Count -gt 1) {
                Write-Output (@{ok=$false; error="doc_tab_not_unique:$($m.Count)"} | ConvertTo-Json -Compress)
                continue
            }
            $win = $m[0].win
            $hwnd = [IntPtr][int64]$win.Current.NativeWindowHandle
            $sel = $m[0].tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)
            $sel.Select()
            [void][HorusWin32]::ShowWindowAsync($hwnd, 9)
            [void][HorusWin32]::SetForegroundWindow($hwnd)
            Start-Sleep -Milliseconds 250
            if (-not $sel.Current.IsSelected -or [HorusWin32]::GetForegroundWindow() -ne $hwnd) {
                Write-Output (@{ok=$false; error='doc_tab_not_foreground_refusing_keystroke'} | ConvertTo-Json -Compress)
                continue
            }
            [System.Windows.Forms.SendKeys]::SendWait('^w')
            $discarded = $false
            $btnCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, "Don't save")
            $deadline = (Get-Date).AddSeconds(4)
            while ((Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 200
                if (@(Find-DocTabs ([string]$req.process_name) ([string]$req.doc_title)).Count -eq 0) { break }
                $btn = $win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
                if ($btn -and [bool]$req.discard) {
                    $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
                    $discarded = $true
                }
            }
            $left = @(Find-DocTabs ([string]$req.process_name) ([string]$req.doc_title)).Count
            if ($left -ne 0) {
                Write-Output (@{ok=$false; error="doc_tab_still_open"} | ConvertTo-Json -Compress)
            } else {
                Write-Output (@{ok=$true; closed=$true; discarded_unsaved=$discarded} | ConvertTo-Json -Compress)
            }
        } elseif ($op -eq 'close_pid') {
            $tpid = [int]$req.pid
            Stop-Process -Id $tpid -Force -ErrorAction SilentlyContinue
            Write-Output (@{ok=$true; closed_pid=$tpid} | ConvertTo-Json -Compress)
        } elseif ($op -eq 'close') {
            Write-Output (@{ok=$true; closed=$true} | ConvertTo-Json -Compress)
            break
        } else {
            Write-Output (@{ok=$false; error="unknown_op:$op"} | ConvertTo-Json -Compress)
        }
    } catch {
        Write-Output (@{ok=$false; error=[string]$_.Exception.Message} | ConvertTo-Json -Compress)
    }
}
"""


class WindowsDesktopBridge:
    """Scoped authenticated stdin/stdout pipe bridge to native Windows UIA & Forms."""

    def __init__(self, policy: DesktopPolicy | None = None) -> None:
        self.policy = policy or DesktopPolicy()
        self._token = secrets.token_hex(32)
        self._proc: subprocess.Popen[str] | None = None
        self._script_path: Path | None = None
        self._launched_pids: dict[int, str] = {}  # processes THIS bridge created (killable)
        self._docs: dict[int, dict[str, Any]] = {}  # pid -> bound document tab (hwnd/title/process)
        self._owned_shared: dict[int, str] = {}  # shared (user) processes holding one of OUR tabs; control-only
        self._stopped: bool = False
        self._actions: int = 0

    def _ensure_ready(self) -> None:
        if self._stopped:
            raise DesktopPolicyError("WindowsDesktopBridge halted by emergency_stop()")
        self._actions += 1
        if self._actions > self.policy.max_actions:
            raise DesktopPolicyError(
                f"Exceeded desktop bridge max_actions ({self.policy.max_actions})"
            )
        if self._proc is None:
            if not shutil.which("powershell.exe"):
                raise DesktopBridgeError("powershell.exe not found; Windows desktop bridge unavailable")
            script = _PS_DESKTOP_SCRIPT.replace("__TOKEN__", self._token)
            sp = Path(tempfile.gettempdir()) / f"horus_desk_{secrets.token_hex(6)}.ps1"
            sp.write_text(script, encoding="utf-8")
            self._script_path = sp
            win_script = wsl_to_windows_path(sp)
            self._proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    win_script,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            assert self._proc.stdout is not None
            line = self._proc.stdout.readline()
            if not line:
                err = self._proc.stderr.read() if self._proc.stderr else ""
                self.close()
                raise DesktopBridgeError(f"Desktop bridge exited on startup: {err.strip()}")
            boot = json.loads(line)
            if not boot.get("ok"):
                self.close()
                raise DesktopBridgeError(str(boot.get("error") or "Desktop bridge failed startup"))

    def _rpc(self, op: str, **params: Any) -> dict[str, Any]:
        self._ensure_ready()
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        payload = {"token": self._token, "op": op, **params}
        self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()
        raw = self._proc.stdout.readline()
        if not raw:
            raise DesktopBridgeError("Desktop bridge closed stdout unexpectedly")
        resp = json.loads(raw)
        if not resp.get("ok"):
            raise DesktopBridgeError(str(resp.get("error") or f"Desktop op {op!r} failed"))
        return resp

    def _allowed_proc_set(self) -> set[str]:
        out: set[str] = set()
        for item in self.policy.allowed_processes:
            clean = item.strip().lower()
            out.add(clean)
            if clean.endswith(".exe"):
                out.add(clean[:-4])
            else:
                out.add(f"{clean}.exe")
        return out

    def probe_windows_host(self) -> dict[str, Any]:
        if not shutil.which("powershell.exe"):
            return {"available": False, "uia_available": False, "reason": "powershell.exe missing"}
        res = self._rpc("probe")
        res.pop("ok", None)
        return res

    def list_windows(self, *, limit: int = 40) -> list[dict[str, Any]]:
        res = self._rpc("list_windows", limit=int(limit))
        wins = res.get("windows")
        return wins if isinstance(wins, list) else []

    def screenshot_desktop(self, out_path: str | Path) -> dict[str, Any]:
        res = self._rpc("screenshot")
        raw = base64.b64decode(str(res.get("png_base64") or ""))
        dest = Path(out_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        return {
            "out_path": str(dest),
            "bytes": len(raw),
            "width": res.get("width"),
            "height": res.get("height"),
            "png_valid": raw[:8] == b"\x89PNG\r\n\x1a\n",
        }

    def launch_app(self, executable: str, args: list[str] | None = None) -> dict[str, Any]:
        base = Path(executable.strip()).name.lower()
        if base not in self._allowed_proc_set():
            raise DesktopPolicyError(
                f"Blocked launch of unauthorized executable {executable!r}; allowed: {sorted(self.policy.allowed_processes)}"
            )
        win_args = [
            wsl_to_windows_path(a) if isinstance(a, str) and a.startswith("/") else str(a)
            for a in (args or [])
        ]
        res = self._rpc("launch", executable=executable, args=win_args)
        pid = int(res["pid"])
        proc_name = str(res.get("process_name") or base)
        shared = bool(res.get("shared"))
        doc_title = str(res.get("doc_title") or "")
        if shared:
            # The document lives in a pre-existing process we do not own: never kill it.
            self._docs[pid] = {"hwnd": res.get("hwnd"), "doc_title": doc_title, "process_name": proc_name, "shared": True}
            self._owned_shared[pid] = proc_name
        else:
            self._launched_pids[pid] = proc_name
            spawned_pid = res.get("spawned_pid")
            if spawned_pid and int(spawned_pid) != pid:
                self._launched_pids[int(spawned_pid)] = proc_name
            if doc_title:
                self._docs[pid] = {"hwnd": res.get("hwnd"), "doc_title": doc_title, "process_name": proc_name, "shared": False}
        return {
            "pid": pid,
            "process_name": proc_name,
            "title": res.get("title"),
            "hwnd": res.get("hwnd"),
            "shared": shared,
            "doc_title": doc_title,
        }

    def _doc_ctx(self, pid: int) -> dict[str, Any]:
        d = self._docs.get(int(pid))
        if not d:
            return {}
        return {"doc_title": d["doc_title"], "process_name": d["process_name"], "hwnd": d.get("hwnd")}

    def close_document(self, pid: int, *, discard: bool = True) -> dict[str, Any]:
        """Close only the document tab this bridge launched (never a process it does not own)."""
        pid = int(pid)
        self._require_allowed_pid(pid, require_owned=True)
        d = self._docs.get(pid)
        if not d:
            raise DesktopPolicyError(f"PID {pid} has no bridge-launched document to close")
        res = self._rpc(
            "close_doc",
            doc_title=d["doc_title"],
            process_name=d["process_name"],
            discard=bool(discard),
        )
        self._docs.pop(pid, None)
        res.pop("ok", None)
        return res

    def _require_allowed_pid(self, pid: int, *, require_owned: bool = False) -> None:
        if pid in self._launched_pids or pid in self._owned_shared:
            return
        if require_owned:
            raise DesktopPolicyError(
                f"Refusing control of unowned PID {pid}; owned launched PIDs: {sorted(self._launched_pids)}"
            )
        wins = self.list_windows(limit=60)
        allowed = self._allowed_proc_set()
        for w in wins:
            if int(w.get("pid") or -1) == pid:
                pname = str(w.get("process_name") or "").lower()
                if pname in allowed:
                    return
                raise DesktopPolicyError(
                    f"PID {pid} belongs to unauthorized process {pname!r}"
                )
        raise DesktopPolicyError(f"PID {pid} not found among allowed processes")

    def inspect_accessibility_tree(
        self,
        pid: int,
        *,
        max_depth: int = 3,
        max_nodes: int = 80,
    ) -> dict[str, Any]:
        self._require_allowed_pid(int(pid), require_owned=False)
        res = self._rpc("inspect_tree", pid=int(pid), max_depth=int(max_depth), max_nodes=int(max_nodes), **self._doc_ctx(pid))
        res.pop("ok", None)
        return res

    def type_text(self, pid: int, text: str) -> dict[str, Any]:
        self._require_allowed_pid(int(pid), require_owned=True)
        res = self._rpc("type_text", pid=int(pid), raw_text=text, escaped_keys=_escape_sendkeys(text), **self._doc_ctx(pid))
        res.pop("ok", None)
        return res

    def get_window_text(self, pid: int) -> dict[str, Any]:
        self._require_allowed_pid(int(pid), require_owned=True)
        res = self._rpc("get_text", pid=int(pid), **self._doc_ctx(pid))
        res.pop("ok", None)
        return res

    def send_keys(self, pid: int, keys: str) -> dict[str, Any]:
        self._require_allowed_pid(int(pid), require_owned=True)
        res = self._rpc("send_keys", pid=int(pid), keys=keys, **self._doc_ctx(pid))
        res.pop("ok", None)
        return res

    def save_document_text(self, pid: int, filename: str) -> dict[str, Any]:
        self._require_allowed_pid(int(pid), require_owned=True)
        if self.policy.allowed_save_dir is None:
            raise DesktopPolicyError("save_document_text requires DesktopPolicy.allowed_save_dir")
        guard = SafePathGuard(self.policy.allowed_save_dir)
        try:
            dest = guard.resolve_safe(filename, allow_nonexistent=True)
        except SafePathError as exc:
            raise DesktopPolicyError(str(exc)) from exc
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest_win = wsl_to_windows_path(dest)
        res = self._rpc(
            "save_dialog_or_ctrl_s",
            pid=int(pid),
            dest_win=dest_win,
            escaped_dest=_escape_sendkeys(dest_win),
            **self._doc_ctx(pid),
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not dest.is_file():
            time.sleep(0.15)
        return {
            "saved_path": str(dest),
            "exists": dest.is_file(),
            "dialog_used": bool(res.get("dialog_used")),
        }

    def close_launched_app(self, pid: int) -> dict[str, Any]:
        self._require_allowed_pid(int(pid), require_owned=True)
        if int(pid) in self._owned_shared:
            # Tab inside a process we do not own (e.g. the user's Notepad): close that tab only.
            res = self.close_document(int(pid), discard=True)
            self._owned_shared.pop(int(pid), None)
            res["shared"] = True
            return res
        if int(pid) in self._docs:
            try:
                self.close_document(int(pid), discard=True)
            except DesktopBridgeError:
                pass
        target_proc = self._launched_pids.get(int(pid), "").lower()
        res = self._rpc("close_pid", pid=int(pid))
        self._launched_pids.pop(int(pid), None)
        if target_proc and self._launched_pids:
            live_pids: set[int] | None = None
            try:
                live_pids = {int(w.get("pid") or -1) for w in self.list_windows(limit=100)}
            except Exception:
                live_pids = None
            if live_pids is not None:
                for other_pid in list(self._launched_pids):
                    if (
                        self._launched_pids.get(other_pid, "").lower() == target_proc
                        and other_pid not in live_pids
                    ):
                        self._launched_pids.pop(other_pid, None)
        res.pop("ok", None)
        return res

    def emergency_stop(self) -> dict[str, Any]:
        """Halt bridge immediately, kill only HORUS-launched PIDs, and lock further actions."""
        self._stopped = True
        killed: list[int] = []
        for pid in sorted(list(self._launched_pids)):
            try:
                if self._proc is not None and self._proc.stdin and self._proc.poll() is None:
                    self._proc.stdin.write(
                        json.dumps({"token": self._token, "op": "close_pid", "pid": pid}) + "\n"
                    )
                    self._proc.stdin.flush()
                    self._proc.stdout.readline()  # type: ignore[union-attr]
                killed.append(pid)
            except Exception:
                pass
        self._launched_pids.clear()
        self.close()
        return {"stopped": True, "killed_pids": killed}

    def close(self) -> None:
        # Best-effort teardown: drop any document tab we still own (never kill a process we do not own).
        if self._docs and self._proc is not None and self._proc.poll() is None:
            for pid, d in list(self._docs.items()):
                try:
                    self._proc.stdin.write(  # type: ignore[union-attr]
                        json.dumps(
                            {
                                "token": self._token,
                                "op": "close_doc",
                                "doc_title": d["doc_title"],
                                "process_name": d["process_name"],
                                "discard": True,
                            }
                        )
                        + "\n"
                    )
                    self._proc.stdin.flush()  # type: ignore[union-attr]
                    self._proc.stdout.readline()  # type: ignore[union-attr]
                except Exception:
                    pass
            self._docs.clear()
            self._owned_shared.clear()
        if self._launched_pids and self._proc is not None and self._proc.poll() is None:
            for pid in list(self._launched_pids):
                try:
                    self._proc.stdin.write(  # type: ignore[union-attr]
                        json.dumps({"token": self._token, "op": "close_pid", "pid": pid}) + "\n"
                    )
                    self._proc.stdin.flush()  # type: ignore[union-attr]
                    self._proc.stdout.readline()  # type: ignore[union-attr]
                except Exception:
                    pass
            self._launched_pids.clear()
        if self._proc is not None:
            try:
                if self._proc.stdin and self._proc.poll() is None:
                    self._proc.stdin.write(json.dumps({"token": self._token, "op": "close"}) + "\n")
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=4)
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None
        if self._script_path is not None:
            try:
                self._script_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._script_path = None

    def __enter__(self) -> "WindowsDesktopBridge":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def register_desktop_tools(toolbox: Any, bridge: WindowsDesktopBridge) -> None:
    """Register scoped Windows desktop UIA tools onto the shared HORUS Toolbox."""
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_probe",
                "description": "Probe Windows desktop UIA & screen resolution.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: json.dumps(bridge.probe_windows_host(), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_list_windows",
                "description": "List visible Windows top-level application windows.",
                "parameters": {
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "default": 25}},
                    "required": [],
                },
            },
        },
        lambda args: json.dumps(bridge.list_windows(limit=int(args.get("limit", 25))), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_launch_app",
                "description": "Launch an allowlisted Windows application with optional path args (returns PID).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "executable": {"type": "string"},
                        "args": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["executable"],
                },
            },
        },
        lambda args: json.dumps(bridge.launch_app(args["executable"], args=args.get("args")), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_inspect_tree",
                "description": "Inspect Windows UI Automation tree for an allowed application PID.",
                "parameters": {
                    "type": "object",
                    "properties": {"pid": {"type": "integer"}},
                    "required": ["pid"],
                },
            },
        },
        lambda args: json.dumps(bridge.inspect_accessibility_tree(int(args["pid"])), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_type_text",
                "description": "Type nonsecret text into a HORUS-launched Windows application.",
                "parameters": {
                    "type": "object",
                    "properties": {"pid": {"type": "integer"}, "text": {"type": "string"}},
                    "required": ["pid", "text"],
                },
            },
        },
        lambda args: json.dumps(bridge.type_text(int(args["pid"]), args["text"]), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_get_text",
                "description": "Read document/editor text via UIA from a HORUS-launched Windows application.",
                "parameters": {
                    "type": "object",
                    "properties": {"pid": {"type": "integer"}},
                    "required": ["pid"],
                },
            },
        },
        lambda args: json.dumps(bridge.get_window_text(int(args["pid"])), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_save_document",
                "description": "Save active document in a HORUS-launched app into an authorized filename.",
                "parameters": {
                    "type": "object",
                    "properties": {"pid": {"type": "integer"}, "filename": {"type": "string"}},
                    "required": ["pid", "filename"],
                },
            },
        },
        lambda args: json.dumps(bridge.save_document_text(int(args["pid"]), args["filename"]), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_close_app",
                "description": "Close an owned HORUS-launched Windows application PID cleanly.",
                "parameters": {
                    "type": "object",
                    "properties": {"pid": {"type": "integer"}},
                    "required": ["pid"],
                },
            },
        },
        lambda args: json.dumps(bridge.close_launched_app(int(args["pid"])), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "desktop_screenshot",
                "description": "Capture native Windows desktop screenshot PNG.",
                "parameters": {
                    "type": "object",
                    "properties": {"out_path": {"type": "string"}},
                    "required": ["out_path"],
                },
            },
        },
        lambda args: json.dumps(bridge.screenshot_desktop(args["out_path"]), sort_keys=True),
    )
