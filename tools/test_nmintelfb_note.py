#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""The unfixed NMIntelFB on this branch says so.

kexts/NMIntelFB here is upstream's 0.1, which scans out through BAR2 and hung display 14 machines. The fix is on the
xe-2.6.2 branch. Until the source carries the fix (the 'Scan out at the boot console' comment), the folder must have a
README that names display 14, the hang, and the branch with the fix."""
import pathlib, sys

d = pathlib.Path(__file__).resolve().parent.parent / "kexts" / "NMIntelFB"
src = (d / "intelfb.cpp").read_text(encoding="utf8", errors="ignore")
if "Scan out at the boot console" in src:
    print("PASS: the source carries the console-address scanout fix")
    sys.exit(0)
note = d / "README.md"
text = note.read_text(encoding="utf8") if note.exists() else ""
need = ["display 14", "hung", "xe-2.6.2", "Do not use"]
miss = [n for n in need if n not in text]
if miss:
    print("FAIL: the unfixed driver has no warning; missing in kexts/NMIntelFB/README.md:", ", ".join(miss))
    sys.exit(1)
print("PASS: the unfixed driver is marked as unsafe on display 14 and points at xe-2.6.2")
