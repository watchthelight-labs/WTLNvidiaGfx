#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""Drawables are presented on a serial queue of their own, with an escape that survives release builds.

-[CAMetalDrawable present] takes the layer's lock, which -[CAMetalLayer nextDrawable] holds on the app's thread. The
Metal HUD creates its font texture inside nextDrawable and waits for a command buffer queued behind the one that is
presenting: deadlock. Presents keep their order on one serial queue ("nvmtl.present"); NVMTL_PRESENT_INLINE=1 runs them
inline again, and release builds, which clear every NVMTL_ variable at load, keep that one.

The plugin cannot be built here, so this reads the source of NVMTLEventSync.m and NVMTLObjects.m. Controls: inline
presents, a concurrent queue, a snapshot that is not taken before the list is emptied, no escape, and an escape that
release builds strip."""
import pathlib, re, sys

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
SYNC = (ROOT / "plugin/NVMTLEventSync.m").read_text()
OBJ = (ROOT / "plugin/NVMTLObjects.m").read_text()
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


def problems(sync, obj):
    out = []
    i = sync.find("if (!error && _presentations.count) {")
    if i < 0: return ["the present step is not guarded by a non-empty list"]
    j = sync.find("[_presentations removeAllObjects]", i)
    step = sync[i:j]
    if 'dispatch_queue_create("nvmtl.present"' not in step: out.append("no queue named nvmtl.present")
    if "DISPATCH_QUEUE_SERIAL" not in step or "DISPATCH_QUEUE_CONCURRENT" in step: out.append("the queue is not serial")
    if "dispatch_once" not in step: out.append("the queue is not made once")
    if 'getenv("NVMTL_PRESENT_INLINE")' not in step: out.append("no inline escape")
    if "[_presentations copy]" not in step: out.append("the list is not copied before it is emptied")
    if "dispatch_async(presentQ" not in step: out.append("presents are not queued")
    if sync.count("for (dispatch_block_t action in _presentations) action();") != 1: out.append("inline path count is not exactly the escape")
    k = obj.find("NVMTL_PRESENT_INLINE=")
    if k < 0 or "continue;" not in obj[k:k + 80]: out.append("release builds strip the escape")
    elif obj.find("unsetenv(names[i])") < k: out.append("the keep comes after the strip")
    return out


p = problems(SYNC, OBJ)
check("present queue", not p, "; ".join(p))
check("control: inline presents", bool(problems(SYNC.replace("if (!error && _presentations.count) {", "if (!error) {"), OBJ)))
check("control: concurrent queue", bool(problems(SYNC.replace("DISPATCH_QUEUE_SERIAL", "DISPATCH_QUEUE_CONCURRENT"), OBJ)))
check("control: list not copied", bool(problems(SYNC.replace("[_presentations copy]", "_presentations"), OBJ)))
check("control: no escape", bool(problems(SYNC.replace('getenv("NVMTL_PRESENT_INLINE")', 'getenv("NVMTL_X")'), OBJ)))
check("control: escape stripped in release", bool(problems(SYNC, OBJ.replace("NVMTL_PRESENT_INLINE=", "NVMTL_PRESENT_Z="))))
sys.exit(1 if fails else 0)
