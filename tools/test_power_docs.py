#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""The power docs say where the AC state comes from and what nvrmphysctl=1 allows. Reads text only, builds nothing.

Since 2.4.1 the AC state is ExternalConnected of the battery service (kexts/NVRM/nv_xnu_power.cpp). The docs, the
comments and a sysctl description still named the ACPI method _PSR, and the lookup of the ACPI adapter was left without a
caller. NVGFX.md may name _PSR once, where it tells the history, and os-xnu2.cpp where it says why firmware methods can
sleep and that the evaluation is gone."""
import pathlib, re, sys

root = pathlib.Path(__file__).resolve().parent.parent


def read(name):
    return (root / name).read_text(encoding="utf8")


fails = []


def arm(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


power, nvgfx = read("notes/power.md"), read("NVGFX.md")
src, xnu2 = read("kexts/NVRM/nvrm_power.cpp"), read("kexts/NVRM/os-xnu2.cpp")
arm("the driver reads ExternalConnected (control)", '"ExternalConnected"' in read("kexts/NVRM/nv_xnu_power.cpp"))
arm("nothing evaluates _PSR (control)", not re.search(r'"_PSR"', src + xnu2))
for name, text in (("notes/power.md", power), ("README.md", read("README.md")), ("nvrm_power.cpp", src)):
    arm(f"{name} does not name _PSR", "_PSR" not in text)
arm("NVGFX.md names _PSR only in its history", nvgfx.count("_PSR") == 1)
arm("os-xnu2.cpp does not say that nvrmtgp polls _PSR", not re.search(r"polls _PSR", xnu2))
arm("notes/power.md names ExternalConnected", "ExternalConnected" in power)
arm("the unused adapter lookup is gone", "nv_xnu_adapter" not in xnu2 and "nv_xnu_adp_dev" not in xnu2)
for name, text in (("notes/power.md", power), ("NVGFX.md", nvgfx)):
    arm(f"{name} says that nvrmphysctl=1 amounts to kernel memory access for root", "read and write kernel memory" in text)
sys.exit(1 if fails else 0)
