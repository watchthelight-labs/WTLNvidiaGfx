#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""README.md and NVGFX.md name only files and switches that this revision has.

The docs were carried over from another branch and listed boot-args, sysctls, environment switches and headers that
exist only there, and README.md named a patch file that has another name here. Every repo path in backticks must
exist, every boot-arg and NVMTL_ switch in the NVGFX.md tables must occur in a source file, every debug.nvgfx_ sysctl
named must occur in a source file, and every tool directory must be listed. Switches that are real stay (negative
control: the real ones in the tables must be found, so the search itself is known to work)."""
import os, pathlib, re, sys

root = pathlib.Path(__file__).resolve().parent.parent
files = []
for d, dirs, names in os.walk(root):
    dirs[:] = [x for x in dirs if x != ".git"]
    files += [os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/") for n in names]
docs = {n: (root / n).read_text(encoding="utf8") for n in ("README.md", "NVGFX.md")}
src = ""
for f in files:
    if f.endswith((".md", ".json", ".patch")) or f.startswith(("notes/", "docs/")) or f == "CHANGELOG.md":
        continue
    if os.path.basename(f).startswith("test_"):
        continue  # a switch named only in a test must not hide a doc error
    try:
        src += (root / f).read_text(encoding="utf8", errors="ignore") + "\n"
    except (OSError, UnicodeError):
        pass
# patch files hold the NVK sources, so they count as source for the switches they define
for f in files:
    if f.endswith(".patch"):
        src += (root / f).read_text(encoding="utf8", errors="ignore") + "\n"
fails = []


def arm(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


PREFIX = ("kexts/", "plugin/", "tools/", "build/", "nvk/", "package/", "translator/", "notes/")
for name, text in docs.items():
    for m in sorted(set(re.findall(r"`([^`\n]+)`", text))):
        if m.startswith(PREFIX) and re.fullmatch(r"[\w./-]+", m):
            arm(f"{name}: {m} exists", any(f == m.rstrip("/") or f.startswith(m.rstrip("/") + "/") for f in files))

nv = docs["NVGFX.md"]
seen = 0
for row in re.findall(r"^\| `([^`|]+)` \|", nv, re.M):
    key = row.split("=")[0]
    if re.fullmatch(r"(nv[a-z0-9]+|NVMTL_[A-Z0-9_]+)", key):
        seen += 1
        arm(f"NVGFX.md: {key} occurs in a source file", key in src)
arm("the search saw the tables (negative control)", seen >= 8)
for key in sorted(set(re.findall(r"`(debug\.nvgfx_\w+)\*?`", nv))):
    arm(f"NVGFX.md: sysctl {key} occurs in a source file", key.rstrip("_") in src or key in src)
for d in sorted(p.name for p in (root / "tools").iterdir() if p.is_dir() and p.name.startswith("nvgfx-")):
    arm(f"tools/{d} is listed in NVGFX.md", f"tools/{d}" in nv)
sys.exit(1 if fails else 0)
