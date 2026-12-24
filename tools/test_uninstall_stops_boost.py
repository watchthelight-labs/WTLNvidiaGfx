#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""Removing the driver also stops the nvgfx-boost LaunchDaemon.

The daemon's plist has KeepAlive and RunAtLoad. If package/uninstall.sh leaves it running, it asks a driver that is
gone for an RM connection every two seconds and writes a log line each time, for ever. The uninstaller must boot it
out (and tolerate that it was never installed), take its plist away, and do it for nvgfx-boost only: the other jobs
it stops (lastgood, bootguard) stay as they are."""
import pathlib, re, sys

root = pathlib.Path(__file__).resolve().parent.parent
src = (root / "package" / "uninstall.sh").read_text()
plist = (root / "tools" / "nvgfx-boost" / "org.watchthelight.nvgfx-boost.plist").read_text()
label = re.search(r"<key>Label</key>\s*<string>([^<]+)</string>", plist).group(1)
fails = []


def arm(name, ok):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


boot = [l for l in src.splitlines() if "launchctl bootout" in l and label in l]
arm("uninstall.sh boots out " + label, len(boot) == 1)
arm("a daemon that was never installed does not stop the uninstaller", bool(boot) and boot[0].rstrip().endswith("|| true"))
arm("its plist is removed", f"/Library/LaunchDaemons/{label}.plist" in src)
arm("the other jobs are still stopped", "launchctl bootout system/com.nullmoth.lastgood" in src
    and "launchctl bootout system/com.nullmoth.bootguard" in src)
sys.exit(1 if fails else 0)
