#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""Two threads in the AGDC kext at once: requests, a framebuffer that goes away, the start switch, an unload.

WindowServer's requests, `sysctl debug.nvrmfb_agdc` and a kext unload reach nvrm-agdc.cpp on threads of their own. The
framebuffer table was rebuilt in place without a lock (a framebuffer released twice, half a table in the reply), the
link query read framebuffers it did not hold, and stop released them under a call that was still running.

Both copies of the kext, kexts/NVRMAGDC and the older kexts/NVRM/agdc, are compiled whole with clang++ and a hook in
front of every load and store, against a model of the kernel (agdc-model/). The model runs the threads of a case one at
a time and tries the ways they can interleave one by one, so a race shows every time. Controls: each fix is undone
once, and its case has to fail then."""
import os, pathlib, re, subprocess, sys, tempfile

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
MODEL = pathlib.Path(__file__).resolve().parent / "agdc-model"
CXX = os.environ.get("CXX", "clang++")
# no C++ library, and no UBSan where a compiler brings it along by itself
FLAGS = ("-std=c++17 -fno-rtti -fno-exceptions -fno-threadsafe-statics -fno-sanitize=undefined -fno-delete-null-pointer-checks "
         "-Wall -Wno-unused-function -Wno-undefined-bool-conversion -Wno-tautological-undefined-compare").split()
HOOKS = [x for f in ("type=1", "trace-loads", "trace-stores") for x in ("-Xclang", "-fsanitize-coverage-" + f)]
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


def cxx(*args):
    r = subprocess.run([CXX, *FLAGS, *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
    if r.returncode or "warning:" in r.stderr: print("\n".join(r.stderr.splitlines()[:20]))
    if r.returncode: sys.exit("FAIL build")


def bare(text):
    return re.sub(r"(?m)^#include <.*", "", text).encode()      # the model stands in for the kernel's headers


def run(d, text, *case):
    (d / "kext.cpp").write_bytes(bare(text))
    cxx("-O0", *HOOKS, "-include", d / "agdc_model.h", "-I", d, "-c", d / "kext.cpp", "-o", d / "kext.o")
    cxx("-nostdlib++", d / "kext.o", d / "model.o", d / "cases.o", "-lpthread", "-o", d / "t")
    return subprocess.run([str(d / "t"), *case], capture_output=True, text=True)


cases = (MODEL / "agdc_lock_test.cpp").read_text(encoding="utf8")
undo = re.findall(r"(?m)^// undo: (.+) => (.*)\nCASE\((\w+)", cases)
unused = {case for _, _, case in undo}
with tempfile.TemporaryDirectory() as tmp:
    for copy in ("kexts/NVRMAGDC", "kexts/NVRM/agdc"):
        d = pathlib.Path(tmp) / copy.replace("/", "-"); d.mkdir()
        for h in (ROOT / copy).glob("*.h"): (d / h.name).write_bytes(bare(h.read_text(encoding="utf8")))
        (d / "agdc_model.h").write_bytes((MODEL / "agdc_model.h").read_bytes())
        for src, o in (("agdc_model.cpp", "model.o"), ("agdc_lock_test.cpp", "cases.o")): cxx("-O1", "-I", d, "-c", MODEL / src, "-o", d / o)
        text = (ROOT / copy / "nvrm-agdc.cpp").read_text(encoding="utf8")
        r = run(d, text)
        for line in r.stdout.splitlines(): check(copy + ": " + line.partition(": ")[2], line.startswith("ok: "))
        check(copy + ": the cases ran to the end", r.returncode in (0, 1) and r.stdout.count("\n") >= cases.count("\nCASE("))
        for pattern, other, case in undo:
            broken, n = re.subn(pattern, lambda _: other, text)
            if not n: continue      # the older copy has no table
            unused.discard(case)
            r = run(d, broken, case)
            check(f"{copy}: control: {case} fails without its fix", r.returncode == 1 and r.stdout.startswith("FAIL: "))
check("every control found something to undo", undo and not unused, ", ".join(sorted(unused)))
sys.exit(1 if fails else 0)
