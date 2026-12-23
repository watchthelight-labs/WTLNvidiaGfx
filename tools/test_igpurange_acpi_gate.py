#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""IGPUConsoleRange's debug.wtlacpi (evaluates any ACPI method as root) exists only with boot-arg wtlacpi=1.

The kext is OSBundleRequired Root, so an oid registered in _start exists on every boot. Static check of the source (the
kext cannot be run here): debug.wtlacpi is registered only inside a wtlacpi boot-arg test, the read-only trace oid is
registered without one, every oid that is registered is unregistered in _stop, and no registry path lookup is cast
without releasing the entry when the cast fails (the retained entry used to leak)."""
import pathlib, re, sys

src = (pathlib.Path(__file__).resolve().parent.parent / "kexts/IGPUConsoleRange/igpurange.cpp").read_text()
fails = []


def arm(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


def body(name):
    i = src.index(name)
    j = src.index("{", i)
    depth, k = 0, j
    while True:
        depth += src[k] == "{"
        depth -= src[k] == "}"
        k += 1
        if depth == 0:
            return src[j:k]


reg = body("static void wtlSysctlRegister()\n") if "static void wtlSysctlRegister()\n{" in src else body("static void wtlSysctlRegister() {")
unreg = body("static void wtlSysctlUnregister()\n") if "static void wtlSysctlUnregister()\n{" in src else body("static void wtlSysctlUnregister() {")
m = re.search(r"if \(([^\n]*wtlacpi[^\n]*)\)[^\n]*sysctl_register_oid\(&sysctl__debug_wtlacpi\)", reg)
arm("debug.wtlacpi is registered only under the wtlacpi boot-arg", bool(m) and "PE_parse_boot_argn" in m.group(1))
arm("the boot-arg test is the only way to register it", reg.count("sysctl__debug_wtlacpi)") == 1)
arm("the read-only trace oid is registered with no boot-arg", re.search(r"^\s*sysctl_register_oid\(&sysctl__debug_wtlacpi_log\);", reg, re.M) is not None)
arm("_stop unregisters both, and debug.wtlacpi only if it was registered",
    "sysctl_unregister_oid(&sysctl__debug_wtlacpi_log)" in unreg and re.search(r"if \(\w+\) sysctl_unregister_oid\(&sysctl__debug_wtlacpi\)", unreg) is not None)
arm("no OSDynamicCast around a fromPath call (the entry leaks when the cast fails)",
    re.search(r"OSDynamicCast\([^;]*IORegistryEntry::fromPath", src) is None)
arm("the cast helper releases the entry of another class", re.search(r"if \(e && !d\) e->release\(\)", src) is not None)
sys.exit(1 if fails else 0)
