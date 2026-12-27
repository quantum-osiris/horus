import re, subprocess, time, pathlib, sys
S = pathlib.Path("shots"); S.mkdir(exist_ok=True); n = 0
def sh(*a, **k): return subprocess.run(["adb", *a], capture_output=True, timeout=90, **k)
def shell(c): return sh("shell", c).stdout.decode(errors="replace")
def shot(name):
    global n; n += 1
    (S / f"{n:02}_{name}.png").write_bytes(sh("exec-out", "screencap", "-p").stdout)
def nodes():
    for _ in range(4):
        shell("uiautomator dump /sdcard/u.xml"); x = shell("cat /sdcard/u.xml")
        if "<node" in x: break
        time.sleep(1)
    return [(m[1], m[2], [int(m[k]) for k in (3, 4, 5, 6)]) for m in (re.search(r'text="([^"]*)".*?content-desc="([^"]*)".*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', t) for t in re.findall(r"<node[^>]*>", x)) if m]
W, H = 1080, 2400
def size():
    global W, H
    W, H = map(int, re.findall(r"(\d+)x(\d+)", shell("wm size"))[-1])
def find(text, scroll=True, x=None):
    for i in range(14):
        for t, d, b in nodes():
            if (t.strip() == text or d == text) and b[3] > b[1] and b[3] < H - 130: return b
        if not scroll: break
        cx = x or W // 2
        shell(f"input swipe {cx} {int(H*.72)} {cx} {int(H*.42)} 300"); time.sleep(.6)
    return None
def tap(text, **k):
    global H
    b = find(text, **k)
    print("tap", text, b, flush=True)
    if not b: shot("missing_" + re.sub(r"\W", "_", text)); return False
    shell(f"input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}"); time.sleep(1.2); return True
def top(x=None):
    cx = x or W // 2
    for _ in range(8): shell(f"input swipe {cx} {int(H*.35)} {cx} {int(H*.85)} 120")
    time.sleep(.6)
def texts(): return [t for t, _, _ in nodes() if t]
def start(*extra):
    print(sh("shell", "am", "start", "-W", "-n", f"{APP}/org.horus.app.MainActivity", "--es", "horus_target_tab", "ide", *extra).stdout.decode()); time.sleep(5)
apk = next(pathlib.Path("android/app/build/outputs/apk/debug").glob("*.apk"))
APP = sys.argv[1] if len(sys.argv) > 1 else "org.horus.app"
print(sh("install", "-r", "-g", str(apk)).stdout.decode()); size()
shell("settings put global window_animation_scale 0; settings put global transition_animation_scale 0; settings put global animator_duration_scale 0")
sh("logcat", "-c")
start(); shot("open"); print(texts())
tap("Run"); time.sleep(3); shot("after_run"); find("Records"); shot("result"); print(texts())
tap("Show OpenQASM 3"); shot("qasm")
tap("Run again"); time.sleep(3); shot("rerun"); tap("Check"); time.sleep(2); top(); find("Run"); shot("notice"); print(texts())
tap("Noise model off"); tap("Run"); time.sleep(3); shot("noisy"); find("Records"); shot("noisy_result"); print(texts())
top()
b = find("Show")
if b: tap("Show"); time.sleep(4); shot("analysis"); 
for i in range(6): shell(f"input swipe {W//2} {int(H*.8)} {W//2} {int(H*.25)} 300"); time.sleep(.5); shot(f"analysis_{i}")
top(); tap("BellPhiPlus (2Q)", scroll=False); shot("examples"); print(texts())
shell("input keyevent BACK"); time.sleep(1)
top()
for t, d, b in nodes():
    if "organism" in t: shell(f"input tap {b[0]+300} {b[1]+20}"); time.sleep(1); shell("input text 'oops'"); time.sleep(2); shot("typing"); break
else: print("no editor node")
shell("input keyevent BACK"); time.sleep(1); shot("error"); print(texts())
shell("wm size 2200x2000; wm density 380"); time.sleep(4); size(); shot("unfolded"); print(texts())
tap("Run", x=W//4); time.sleep(3); shot("unfolded_run")
log = sh("logcat", "-d", "-b", "crash").stdout.decode(errors="replace"); (S / "crash.txt").write_text(log); 
import base64, io
from PIL import Image
for f in sorted(S.glob("*.png")):
    try:
        im = Image.open(f).convert("RGB"); im.thumbnail((1000, 1200)); b = io.BytesIO(); im.save(b, "WEBP", quality=55)
        print("SHOT", f.stem, base64.b64encode(b.getvalue()).decode())
    except Exception as e: print("SHOTFAIL", f, e)
print("CRASH LOG", len(log), log[:3000])
