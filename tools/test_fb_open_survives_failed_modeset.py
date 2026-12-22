#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""A failed boot mode set must not fail enableController.

IOFramebuffer::open() marks a framebuffer whose enableController failed as dead for good, and WindowServer's
IOServiceOpen on it fails. Opened, the head is still there for WindowServer's own setDisplayMode, which tries the mode
set again. A display that appeared after boot is still announced only after a mode set that worked.

enableController is cut out of kexts/NVRMFB/fb/nvrm-fb.cpp, compiled against a stand-in framebuffer and run with the
mode set failing and working. Controls: the old return (Error on a failed mode set) and an announce that no longer
waits for the mode set."""
import pathlib, re, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
SRC = (ROOT / "kexts/NVRMFB/fb/nvrm-fb.cpp").read_text()
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


def cut(text):
    i = text.index("IOReturn NVRMNVDAFramebuffer::enableController()")
    return text[i:text.index("\n}\n", i) + 3]


HARNESS = r'''
#include <stdio.h>
#include <stdint.h>
typedef int IOReturn;
#define kIOReturnSuccess 0
#define kIOReturnError 0xe00002bc
#define FBLOG(...) do { } while (0)
struct NVRMNVDAFramebuffer {
    bool proxy = false, modeOk = true, hotplugBorn = false, connectFired = false;
    int announced = 0, audio = 0; unsigned fIndex = 0;
    bool fProxy;
    bool fHotplugBorn, fConnectFired;
    bool applyMode() { return modeOk; }
    void refreshDisplayAudioProperties() { audio++; }
    void notifyConnectionChanged(int) { announced++; }
    IOReturn enableController();
};
#include "fn.inc"
int main(void) {
    for (int ok = 0; ok < 2; ok++) for (int hp = 0; hp < 2; hp++) {
        NVRMNVDAFramebuffer f; f.modeOk = ok; f.fProxy = false; f.fHotplugBorn = hp; f.fConnectFired = false;
        IOReturn r = f.enableController();
        printf("%d %d %x %d\n", ok, hp, (unsigned)r, f.announced);
    }
    return 0;
}
'''


def run(fn):
    cc = shutil.which("clang++") or shutil.which("g++")
    if not cc: return None
    d = pathlib.Path(tempfile.mkdtemp(prefix="fbopen"))
    (d / "fn.inc").write_text(fn)
    (d / "t.cpp").write_text(HARNESS)
    r = subprocess.run([cc, "-std=c++17", "-w", "-o", str(d / "t"), str(d / "t.cpp")], capture_output=True, text=True)
    if r.returncode: print(r.stderr[:600]); return None
    out = subprocess.run([str(d / "t")], capture_output=True, text=True).stdout.split("\n")
    return [tuple(int(x, 16) if i == 2 else int(x) for i, x in enumerate(l.split())) for l in out if l]


# (modeset ok, hotplug born, return, announced)
WANT = [(0, 0, 0, 0), (0, 1, 0, 0), (1, 0, 0, 0), (1, 1, 0, 1)]
FN = cut(SRC)
check("enableController succeeds and announces only after a good mode set", run(FN) == WANT, str(run(FN)))
def caught(fn):
    got = run(fn)
    return got is not None and got != WANT


old = FN[:FN.rindex("return kIOReturnSuccess;")] + "return ok ? kIOReturnSuccess : kIOReturnError;" + FN[FN.rindex("return kIOReturnSuccess;") + len("return kIOReturnSuccess;"):]
check("control: old return is caught", caught(old))
check("control: announce without a mode set is caught", caught(FN.replace("if (ok && fHotplugBorn", "if (fHotplugBorn")))
check("the failure is logged", "mode set failed" in FN)
sys.exit(1 if fails else 0)
