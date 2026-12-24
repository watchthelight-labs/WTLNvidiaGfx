#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""The trace ID of an app's object is handed out under a private lock, not @synchronized on the object.

The object is the app's (a command buffer, an encoder). An app that holds @synchronized on it while it waits for the
scheduled handler deadlocks against the Metal HUD, which asks for the ID from that handler (a Unity game hung on a
black screen at start). The plugin cannot be built here, so this reads the source: nvmtl_global_trace_id uses an
os_unfair_lock held across the read and the store of the associated number, releases it on the one path out, and has no
@synchronized. Controls: the old form, a lock that is never released, a lock that does not cover the store, and a
lock declared per call."""
import pathlib, re, sys

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
SRC = (ROOT / "plugin/NVMTLObjects.m").read_text()
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


def problems(t):
    out = []
    i = t.find("static unsigned long long nvmtl_global_trace_id(id o) {")
    if i < 0: return ["function not found"]
    body = t[i:t.index("\n}\n", i)]
    if "@synchronized" in body: out.append("still @synchronized on the app's object")
    if not re.search(r"static os_unfair_lock \w+ = OS_UNFAIR_LOCK_INIT;", body): out.append("no static private lock")
    lock = body.find("os_unfair_lock_lock(&"); unlock = body.find("os_unfair_lock_unlock(&")
    if lock < 0 or unlock < 0 or unlock < lock: out.append("the lock is not taken and released")
    get = body.find("objc_getAssociatedObject"); setp = body.find("objc_setAssociatedObject")
    if not (lock < get < setp < unlock): out.append("the lock does not cover the read and the store")
    if body.count("return") != 1 or body.find("return") < unlock: out.append("a return before the unlock")
    if "#include <os/lock.h>" not in t[:i] and "#import <os/lock.h>" not in t[:i]: out.append("os/lock.h is not included before use")
    return out


p = problems(SRC)
check("private lock", not p, "; ".join(p))
check("control: @synchronized is caught", bool(problems(SRC.replace("os_unfair_lock_lock(&", "@synchronized (o) { os_unfair_lock_lock(&", 1))))
check("control: missing unlock is caught", bool(problems(SRC.replace("os_unfair_lock_unlock(&", "(void)(&", 1))))
check("control: lock released before the store is caught", bool(problems(SRC.replace("os_unfair_lock_unlock(&", "os_unfair_lock_unlock(&", 1).replace("    NSNumber *n = objc_getAssociatedObject(o, &key);\n    if (!n) {", "    NSNumber *n = objc_getAssociatedObject(o, &key);\n    os_unfair_lock_unlock(&lock);\n    if (!n) {"))))
sys.exit(1 if fails else 0)
