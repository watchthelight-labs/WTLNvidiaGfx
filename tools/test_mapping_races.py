#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""The user client's mapping context is only read or written under its own lock, and a client named by fd is held until RM is done with it.

Before: a bind could free the ranges a map was reading, two binds could free them twice, a map checked one set of
ranges and mapped another, and a client found by fd could be freed while RM wrote its mapping context from another
client's call. Now NVRMUserClient has fMapLock for fMmap alone, clientMemoryForType checks and maps from a private copy
of the ranges, nv_xnu_lookup_fd retains the client under the table lock (nv_put_file_private lets it go), and
nv_add_mapping_context_to_file writes under the target's lock.

The kernel classes cannot run here, so this reads the sources: each rule is checked on the real files, then each rule is
broken on purpose in a copy and the check must catch it (a check that cannot fail proves nothing). Code that must stay
quiet is part of the run: free() releases the ranges without the lock (last reference), and the control-device path
reads only the copy as well."""
import pathlib, re, sys

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
NVRM = (ROOT / "kexts/NVRM/NVRM.cpp").read_text()
OSX2 = (ROOT / "kexts/NVRM/os-xnu2.cpp").read_text()


def body(text, head, end="\n}\n"):
    """The text of the function whose definition line contains `head`, up to its closing brace at column 0."""
    i = text.index(head)
    return text[i:text.index(end, i)]


def problems(nvrm, osx2):
    out = []
    # 1. lookup: refuse a client that is closing, retain the one it returns, both under the table lock
    f = body(nvrm, 'extern "C" nv_file_private_t *nv_xnu_lookup_fd')
    unlock = f.index("IOLockUnlock(gNvClientsLock)")
    if "c->cleaned()" not in f[:unlock]: out.append("lookup does not refuse a client that is closing")
    if "c->retain()" not in f[:unlock]: out.append("lookup does not retain the client under the table lock")
    if "c->retain()" in f and not re.search(r"if \(c && priv\) c->retain\(\);", f): out.append("lookup retains a client that no caller can release when priv is NULL")
    # 2. the other side of the retain: put releases, and the refused-type path of get puts too
    if "nv_xnu_put_client(os_private)" not in body(osx2, "void NV_API_CALL nv_put_file_private", "\n"):
        out.append("nv_put_file_private does not release the client")
    g = body(osx2, "nv_file_private_t *NV_API_CALL nv_get_file_private")
    if "nv_xnu_put_client" not in g[g.index("wanted"):]: out.append("get returns NULL on a wrong client type without letting go of it")
    # 3. nv_add_mapping_context_to_file: every exit after the lookup puts, and the write is under the target's lock
    a = body(osx2, "NV_STATUS NV_API_CALL nv_add_mapping_context_to_file")
    first_ctx = a.index("nv_xnu_mmap_context(priv)")
    guard = a.find("~Done()")
    if guard < 0 or "nv_xnu_mmap_unlock(p); nv_put_file_private(p);" not in a: out.append("add_mapping_context has no put-and-unlock guard")
    if guard >= 0 and not (0 <= a.find("nv_xnu_mmap_lock(priv)") < guard < a.index("c->valid")): out.append("add_mapping_context reads or writes the context before it holds the lock")
    early = [m.start() for m in re.finditer(r"return ", a[first_ctx:guard if guard > 0 else len(a)])]
    if any("nv_put_file_private" not in a[first_ctx:][max(0, e - 80):e + 60] for e in early): out.append("add_mapping_context has a return before the guard that does not put")
    # 4. map: one snapshot under the lock, and nothing after it reads fMmap
    m = body(nvrm, "IOReturn NVRMUserClient::clientMemoryForType")
    lk = m.find("IOLockLock(fMapLock)")
    snap = m.find("snapshot = fMmap")
    ul = m.find("IOLockUnlock(fMapLock)", snap)
    if not (0 <= lk < snap < ul): out.append("map does not copy the context under the lock")
    if re.search(r"\bfMmap\b", m[ul:] if ul > 0 else m): out.append("map reads fMmap after it released the lock")
    if "nv_alloc_mapping_context_t *c = &fMmap" in m: out.append("map works on the live context")
    if "nvu_memcpy(ranges, snapshot.memArea.pRanges" not in m or "FreeRanges" not in m: out.append("map does not copy the ranges it checks")
    # 5. bind: the stale-context clear is under the lock
    b = body(nvrm, "IOReturn NVRMUserClient::sBindFd")
    c = b.find("nvMmapContextClear(&me->fMmap)")
    if not (0 <= b.find("IOLockLock(me->fMapLock)") < c < b.find("IOLockUnlock(me->fMapLock)", c if c > 0 else 0)): out.append("bind clears the context without the lock")
    # 6. close and free
    cl = body(nvrm, "IOReturn NVRMUserClient::clientClose")
    v = cl.find("fMmap.valid = NV_FALSE")
    if not (0 <= cl.find("IOLockLock(fMapLock)") < v < cl.find("IOLockUnlock(fMapLock)", v if v > 0 else 0)): out.append("close marks the context dead without the lock")
    fr = body(nvrm, "void NVRMUserClient::free(void)")
    if "IOLockFree(fMapLock)" not in fr: out.append("the lock is never freed")
    if "fMapLock = IOLockAlloc()" not in nvrm: out.append("the lock is never allocated")
    # 7. nothing else touches fMmap (the accessor, the declaration and free() are the quiet cases)
    seen = {x.group(0) for x in re.finditer(r"[^\n]*\bfMmap\b[^\n]*", nvrm) if not x.group(0).lstrip().startswith("//")}
    stray = [s for s in seen if not any(k in s for k in ("nv_alloc_mapping_context_t fMmap", "return &fMmap", "fMmap.memArea.pRanges", "fMmap.valid", "snapshot = fMmap", "nvMmapContextClear(&me->fMmap)", "me->fMmap.valid"))]
    if stray: out.append("fMmap is used in a place this test does not know: " + stray[0].strip()[:70])
    return out


fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


real = problems(NVRM, OSX2)
check("the sources follow the rules", not real, "; ".join(real))
check("free() still releases the ranges without the lock (quiet case)", "kern_os_free(fMmap.memArea.pRanges)" in NVRM and "fMmap.memArea.pRanges" not in "".join(real))

# each rule, broken on purpose; the check named must be the one that fires
mutations = [
    ("lookup without retain", "c->retain();", "", "retain the client", 0),
    ("lookup retains although priv is NULL", "if (c && priv) c->retain();", "if (c) c->retain();", "priv is NULL", 0),
    ("lookup does not refuse a closing client", "if (c && c->cleaned()) c = NULL;", "", "refuse a client that is closing", 0),
    ("put does nothing", "TRC; nv_xnu_put_client(os_private); }", "TRC; }", "does not release the client", 1),
    ("wrong type returns without put", "        nv_xnu_put_client(os_private ? *os_private : NULL);\n", "", "wrong client type", 1),
    ("map works on the live context", "nv_alloc_mapping_context_t *c = &snapshot;", "nv_alloc_mapping_context_t *c = &fMmap;", "live context", 0),
    ("map keeps no private ranges", "nvu_memcpy(ranges, snapshot.memArea.pRanges, (size_t)(sizeof(MemoryRange) * count));", "ranges = snapshot.memArea.pRanges;", "copy the ranges", 0),
    ("bind clears without the lock", "        IOLockLock(me->fMapLock);\n", "", "bind clears", 0),
    ("close marks dead without the lock", "        IOLockLock(fMapLock);\n        fMmap.valid = NV_FALSE;", "        fMmap.valid = NV_FALSE;", "close marks", 0),
    ("add_mapping without the guard", "nv_xnu_mmap_lock(priv);", "", "lock", 1),
]
for name, old, new, want, which in mutations:
    src = NVRM if which == 0 else OSX2
    assert old in src, name
    p = problems(NVRM.replace(old, new, 1), OSX2) if which == 0 else problems(NVRM, OSX2.replace(old, new, 1))
    check("negative control: " + name, any(want in x for x in p), "; ".join(p)[:90])
print(f"mapping races: {'FAIL' if fails else 'ok'}")
raise SystemExit(1 if fails else 0)
