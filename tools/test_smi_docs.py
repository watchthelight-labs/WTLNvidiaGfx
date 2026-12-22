#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""The docs do not call nvgfx-smi read-only while the tool can send raw controls.

nvgfx-smi has --ctrl (any RM control, SETs included) and --phys (kernel privilege, root, boot-arg nvrmphysctl=1). Its
README, the root README and NVGFX.md said "read-only" and "only GET controls" for the whole tool. Every option the
source accepts must be in the usage text and in the tool's README, and the three docs must not make the claim for
the whole tool any more. The telemetry-only wording stays allowed where it says the telemetry modes."""
import pathlib, re, sys

root = pathlib.Path(__file__).resolve().parent.parent
c = (root / "tools/nvgfx-smi/nvgfx-smi.c").read_text()
readme = (root / "tools/nvgfx-smi/README.md").read_text()
docs = {"README.md": (root / "README.md").read_text(), "NVGFX.md": (root / "NVGFX.md").read_text(),
        "tools/nvgfx-smi/README.md": readme}
fails = []


def arm(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


opts = sorted(set(re.findall(r'!strcmp\(argv\[i\], "(--[a-z]+)"\)', c)) - {"--help"})
usage = c[c.index("static void usage"):c.index("int main")]
arm("the source has the options this test expects", {"--ctrl", "--phys", "--client", "--watch"} <= set(opts))
for o in opts:
    arm(f"{o} is in the usage text", o in usage)
    arm(f"{o} is in the tool's README", o in readme)
arm("the tool's README does not say 'Read-only GPU telemetry'", "Read-only GPU telemetry" not in readme)
arm("the tool's README does not say 'Only GET controls are sent'", "Only GET controls are sent" not in readme)
arm("the tool's README says --phys needs root and nvrmphysctl", "nvrmphysctl=1" in readme and "root" in readme)
arm("the source header does not claim read-only for the whole tool", "nvgfx-smi: read-only" not in c)
for name in ("README.md", "NVGFX.md"):
    arm(f"{name} does not call nvgfx-smi read-only", not re.search(r"nvgfx-smi`?:? read-only", docs[name]))
sys.exit(1 if fails else 0)
