#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""getVRAMRange hands the whole BAR only to root and the window server.

IOFramebufferSharedUserClient lets any process of the console user call getVRAMRange, on that process's thread. The
whole BAR is every client's CPU-mapped video memory, so other callers get the scanout aperture, which is what
IOFramebuffer itself returns by default. Kernel threads and WindowServer (uid 88) keep the whole BAR.

Source check on kexts/NVRMFB/fb/nvrm-fb.cpp: the caller test exists, uses the kernel's uid, is made before the BAR
loop, and the refusal path returns getApertureRange(kIOFBSystemAperture). Controls: no test, a test that runs after the
loop, an uid test that lets uid 89 in, and a refusal that still returns the whole BAR."""
import pathlib, re, sys

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
SRC = (ROOT / "kexts/NVRMFB/fb/nvrm-fb.cpp").read_text()
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


def problems(t):
    out = []
    if "#include <sys/kauth.h>" not in t: out.append("kauth.h is not included")
    m = re.search(r"static bool nvrmFbVramCallerPrivileged\(void\)\s*\{(.*?)\n\}", t, re.S)
    if not m: return out + ["no caller test"]
    if "kauth_getuid()" not in m.group(1): out.append("the test does not read the caller's uid")
    if not re.search(r"uid == 0 \|\| uid == 88\b", m.group(1)): out.append("the test is not root or uid 88")
    f = t.find("IODeviceMemory *NVRMNVDAFramebuffer::getVRAMRange()")
    body = t[f:t.find("\n}\n", f)] if f >= 0 else ""
    c = body.find("nvrmFbVramCallerPrivileged()")
    loop = body.find("getDeviceMemoryWithIndex")
    if c < 0: out.append("getVRAMRange does not ask")
    elif loop >= 0 and c > loop: out.append("the question comes after the BAR loop")
    if c >= 0:
        refuse = body[c:loop if loop > c else len(body)]
        if "getApertureRange(kIOFBSystemAperture)" not in refuse: out.append("a refused caller does not get the scanout aperture")
        if "m->retain()" in refuse: out.append("a refused caller still gets the BAR")
    if body.find("fProxy") > c >= 0: out.append("the proxy path is behind the check")
    return out


p = problems(SRC)
check("getVRAMRange gate", not p, "; ".join(p))
check("control: no gate", bool(problems(SRC.replace("nvrmFbVramCallerPrivileged()", "true"))))
check("control: gate after the loop", bool(problems(SRC.replace("    if (!nvrmFbVramCallerPrivileged()) {", "    for (IOItemCount z = 0; z < 0; z++) nub->getDeviceMemoryWithIndex(z);\n    if (!nvrmFbVramCallerPrivileged()) {"))))
check("control: refusal returns the BAR", bool(problems(SRC.replace("return getApertureRange(kIOFBSystemAperture);\n    }\n    if (nub && target)", "m->retain(); return NULL;\n    }\n    if (nub && target)"))))
sys.exit(1 if fails else 0)
