#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""A flip refused because the display is asleep is not counted as a refusal.

Display sleep makes the framebuffer refuse flips (NVKMS answers "pm running"). Three refusals in a row switch the
asynchronous swap off for the rest of the boot, so frames that had nowhere to go must not count. NVRMFB answers
NotReady while the head sleeps or the GPU is in standby; the accelerator maps that to its own outcome, drops the frame
and gives it no strike. Real refusals still count.

The outcome mapping is cut out of kexts/NVRM/accel/nvrm-accel.cpp and compiled with clang++. The framebuffer's two
answers and the accelerator's two consumers are source-checked. Controls: the old mapping, a consumer that counts the
sleeping frame, and a framebuffer that answers IOError while asleep."""
import pathlib, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
ACC = (ROOT / "kexts/NVRM/accel/nvrm-accel.cpp").read_text()
FB = (ROOT / "kexts/NVRMFB/fb/nvrm-fb.cpp").read_text()
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


FIX = r'''
#include <stdio.h>
typedef int IOReturn; enum { kIOReturnSuccess = 0, kIOReturnBusy = 1, kIOReturnNotReady = 2, kIOReturnIOError = 3 };
@@
int main() {
    int run = 0, strikes = 0;
    IOReturn sleepFlips[3] = { kIOReturnNotReady, kIOReturnNotReady, kIOReturnNotReady };
    for (IOReturn r : sleepFlips) if (nvAccelFlipOutcome(r) == kNvFlipRefused) { if (++run >= 3) strikes++; }
    printf("sleep %d %d\n", run, strikes);
    for (int i = 0; i < 3; i++) if (nvAccelFlipOutcome(kIOReturnIOError) == kNvFlipRefused) { if (++run >= 3) strikes++; }
    printf("real %d\n", strikes);
    printf("shown %d kept %d\n", nvAccelFlipOutcome(kIOReturnSuccess) == kNvFlipShown, nvAccelFlipOutcome(kIOReturnBusy) == kNvFlipKept);
    return 0;
}
'''
WANT = ["sleep 0 0", "real 1", "shown 1 kept 1"]


def run(acc):
    a = acc.index("enum { kNvFlipShown"); b = acc.index("\n}\n", acc.index("static int nvAccelFlipOutcome", a)) + 3
    cc = shutil.which("clang++") or shutil.which("g++")
    if not cc: return None
    d = pathlib.Path(tempfile.mkdtemp(prefix="flipasleep"))
    (d / "t.cpp").write_text(FIX.replace("@@", acc[a:b]))
    r = subprocess.run([cc, "-std=c++17", "-w", "-o", str(d / "t"), str(d / "t.cpp")], capture_output=True, text=True)
    if r.returncode: print(r.stderr[:500]); return None
    return subprocess.run([str(d / "t")], capture_output=True, text=True).stdout.split("\n")[:3]


def wired(acc, fb):
    out = []
    if fb.count("(fHeadSlept || !rmGpuReady()) ? kIOReturnNotReady : kIOReturnIOError") != 2: out.append("NVRMFB does not answer NotReady on both flip paths")
    if "outcome == kNvFlipAsleep" not in acc: out.append("the async consumer ignores the new outcome")
    if "nvAccelFlipOutcome(rr) == kNvFlipAsleep) return true" not in acc: out.append("the synchronous flip would copy a sleeping frame")
    a = acc.find("outcome == kNvFlipAsleep")
    if a > 0 and "gCntIopAsyncRefused" in acc[a:acc.find("} else {", a)]: out.append("the sleeping frame is counted as refused")
    return out


check("outcome mapping", run(ACC) == WANT, str(run(ACC)))
check("wiring", not wired(ACC, FB), "; ".join(wired(ACC, FB)))
old = ACC.replace("rr == kIOReturnNotReady ? kNvFlipAsleep : ", "")
check("control: old mapping is caught", run(old) != WANT)
check("control: framebuffer answering IOError is caught", bool(wired(ACC, FB.replace("? kIOReturnNotReady : kIOReturnIOError", "? kIOReturnIOError : kIOReturnIOError"))))
check("control: consumer that counts the sleeping frame is caught", bool(wired(ACC.replace("outcome == kNvFlipAsleep) {\n        ((OSObject *)s)->release();", "outcome == kNvFlipAsleep) {\n        OSAddAtomic64(1, &gCntIopAsyncRefused);"), FB)))
sys.exit(1 if fails else 0)
