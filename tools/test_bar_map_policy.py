#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""Register space is counted for ordinary callers and refused only when the boot-arg asks for it.

The policy header is compiled and run for every caller kind (root, WindowServer, ordinary) and range kind
(framebuffer aperture, register bar, not card memory). The wiring is checked in the source: both device-range
branches of clientMemoryForType go through nv_pm_bar_map_admit, which reads the caller's uid, counts what it lets
through, and refuses only when nvrmbarmap=1 is set. Negative controls: a gate that ignores the uid, one that
refuses by default, and a wiring that skips the multi-range branch."""
import pathlib, subprocess, sys, tempfile, os, shutil

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
HDR = (ROOT / "kexts/NVRM/nvrm_caller_policy.h").read_text()
CLI = (ROOT / "kexts/NVRM/NVRM.cpp").read_text()
OS2 = (ROOT / "kexts/NVRM/os-xnu2.cpp").read_text()
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


HARNESS = r'''
#include <stdio.h>
#include "policy.h"
int main(void) {
    struct { const char *n; unsigned uid; int any, fb; } cases[] = {
        {"root-reg", 0, 1, 0}, {"ws-reg", 88, 1, 0}, {"user-reg", 501, 1, 0}, {"user-fb", 501, 1, 1},
        {"user-ram", 501, 0, 0}, {"other-sys-uid", 89, 1, 0}, {"root-fb", 0, 1, 1},
    };
    for (unsigned i = 0; i < sizeof cases / sizeof *cases; i++) {
        int p = nvrm_uid_privileged(cases[i].uid);
        printf("%s %d %d %d\n", cases[i].n, nvrm_bar_map_unpriv(cases[i].any, cases[i].fb, p),
               nvrm_bar_map_admit(cases[i].any, cases[i].fb, p, 0), nvrm_bar_map_admit(cases[i].any, cases[i].fb, p, 1));
    }
    return 0;
}
'''


def run_policy(hdr):
    d = pathlib.Path(tempfile.mkdtemp(prefix="barpol"))
    (d / "policy.h").write_text(hdr)
    (d / "t.c").write_text(HARNESS)
    cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if not cc: return None
    r = subprocess.run([cc, "-o", str(d / "t"), str(d / "t.c")], capture_output=True, text=True)
    if r.returncode: print(r.stderr); return None
    out = subprocess.run([str(d / "t")], capture_output=True, text=True).stdout.split("\n")
    return {l.split()[0]: tuple(int(x) for x in l.split()[1:]) for l in out if l}


# name -> (unpriv, admit when not enforcing, admit when enforcing)
WANT = {"root-reg": (0, 1, 1), "ws-reg": (0, 1, 1), "user-reg": (1, 1, 0), "user-fb": (0, 1, 1),
        "user-ram": (0, 1, 1), "other-sys-uid": (1, 1, 0), "root-fb": (0, 1, 1)}


def policy_ok(hdr):
    got = run_policy(hdr)
    return got is not None and got == WANT


check("policy matrix", policy_ok(HDR))
check("control: gate that ignores the uid is caught", not policy_ok(HDR.replace("return inAnyBar && !inFbBar && !privileged;", "return inAnyBar && !inFbBar;")))
check("control: gate that refuses by default is caught", not policy_ok(HDR.replace("|| !enforce;", ";")))
check("control: uid 89 privileged is caught", not policy_ok(HDR.replace("uid == NVRM_UID_ROOT ||", "uid == NVRM_UID_ROOT || uid == 89 ||")))


def wired(cli, os2):
    out = []
    a = cli.find("} else if (n == 1) {", cli.find("nv_pm_ram_submd(c->memArea.pRanges[0]"))
    b = cli.find("kprintf(\"NVRM-xnu: map fd %d: device", a)
    body = cli[a:b] if a > 0 and b > a else ""
    if body.count("nv_pm_bar_map_admit(") < 2: out.append("not both device-range branches call nv_pm_bar_map_admit")
    if "return kIOReturnNotPermitted" not in body: out.append("a refusal does not return NotPermitted")
    if "bool nv_pm_bar_map_admit(NvU64, NvU64, int)" not in cli: out.append("the gate is not declared in NVRM.cpp")
    f = os2.find("extern \"C\" bool nv_pm_bar_map_admit")
    fb = os2[f:f + 900] if f > 0 else ""
    if "kauth_getuid()" not in fb: out.append("the gate does not read the caller's uid")
    if "nvrm_bar_map_admit(inAny, inFb, priv, nv_pm_bar_enforce_on())" not in fb: out.append("the gate does not use the enforce switch")
    if "nv_pm_note(10," not in fb: out.append("an unprivileged mapping is not noted")
    if "OSIncrementAtomic64((volatile SInt64 *)&nv_pm_bar_unpriv_n) < 8) nv_pm_note(10," not in fb: out.append("every unprivileged mapping logs a line, not only the first few")
    if '"nvrmbarmap"' not in os2: out.append("boot-arg nvrmbarmap is not read")
    if 'v = 0' not in os2[os2.find("nv_pm_bar_enforce_on"):os2.find("nv_pm_bar_enforce_on") + 400]: out.append("enforcement is not off by default")
    if '#include "nvrm_caller_policy.h"' not in os2: out.append("the policy header is not included")
    return out


p = wired(CLI, OS2)
check("wiring", not p, "; ".join(p))
multi = CLI.replace("for (NvU64 i = 0; i < n; i++) if (!nv_pm_bar_map_admit(", "for (NvU64 i = 0; i < n; i++) if (!nv_pm_is_gpu(")
check("control: multi-range branch not gated is caught", bool(wired(multi, OS2)))
check("control: a line for every unprivileged mapping is caught", bool(wired(CLI, OS2.replace("nv_pm_bar_unpriv_n) < 8) nv_pm_note(10,", "nv_pm_bar_unpriv_n) >= 0) nv_pm_note(10,"))))
check("control: default-on enforcement is caught", bool(wired(CLI, OS2.replace("v = 0;", "v = 1;"))))
sys.exit(1 if fails else 0)
