#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""os_acquire_spinlock hands the saved interrupt state to the caller and os_release_spinlock takes it back from the caller.

NVIDIA's contract is in the signatures: acquire returns the state, release is given it as `old`. The driver stored the
state inside the lock object (a 16-byte allocation, state at offset 8) and returned 0, so the write landed after the
lock was taken, and a lock freed in that window was written to after the free (the kalloc.type.varN.16 "element modified
after free" panic from portSyncSpinlockCreate). The real functions are cut out of os-xnu.cpp and compiled against stubs
of the IOKit calls. Cases: the lock object holds nothing but the lock pointer; acquire returns the state it got and
touches the object after the lock is taken in no way; release unlocks with the state it is given. The ordinary
acquire/release pair with the state passed through stays quiet. The negative control is the previous source (state in the
lock), which must fail the same checks."""
import pathlib, subprocess, sys, tempfile

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
SRC = (ROOT / "kexts/NVRM/os-xnu.cpp").read_text()

PREV = '''struct nv_xnu_spin { IOSimpleLock *l; IOInterruptState s; };
NV_STATUS NV_API_CALL os_alloc_spinlock(void **pp)
{ NV_XNU_TRC;
    nv_xnu_spin *sp = (nv_xnu_spin *)kern_os_malloc(sizeof *sp);
    if (!sp) return NV_ERR_NO_MEMORY;
    sp->l = IOSimpleLockAlloc(); sp->s = 0;
    if (!sp->l) { kern_os_free(sp); return NV_ERR_NO_MEMORY; }
    *pp = sp; return NV_OK;
}
void  NV_API_CALL os_free_spinlock(void *p) { NV_XNU_TRC; nv_xnu_spin *sp = (nv_xnu_spin *)p; if (sp) { IOSimpleLockFree(sp->l); kern_os_free(sp); } }
NvU64 NV_API_CALL os_acquire_spinlock(void *p) { NV_XNU_TRC; nv_xnu_spin *sp = (nv_xnu_spin *)p; sp->s = IOSimpleLockLockDisableInterrupt(sp->l); return 0; }
void  NV_API_CALL os_release_spinlock(void *p, NvU64 old) { NV_XNU_TRC; nv_xnu_spin *sp = (nv_xnu_spin *)p; IOSimpleLockUnlockEnableInterrupt(sp->l, sp->s); }
'''


def cut(text):
    a = text.index("struct nv_xnu_spin")
    b = text.index("\n", text.index("void  NV_API_CALL os_release_spinlock")) + 1
    return text[a:b]


HARNESS = r'''
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
typedef uint64_t NvU64; typedef int NV_STATUS; typedef int IOInterruptState;
#define NV_OK 0
#define NV_ERR_NO_MEMORY 1
#define NV_API_CALL
#define NV_XNU_TRC do {} while (0)
struct IOSimpleLock { int dummy; };
static IOSimpleLock gLock;
static IOInterruptState gNextState = 5, gLastUnlockState = -1;
static void *gWatched; static size_t gWatchedSize; static int gFreeInsideLock;
static size_t gAllocSize;
static void *kern_os_malloc(size_t n) { gAllocSize = n; return calloc(1, n < 64 ? 64 : n); }
static void kern_os_free(void *p) { free(p); }
static IOSimpleLock *IOSimpleLockAlloc() { return &gLock; }
static void IOSimpleLockFree(IOSimpleLock *) {}
static unsigned char *gPoison;
static IOInterruptState IOSimpleLockLockDisableInterrupt(IOSimpleLock *) {
    if (gFreeInsideLock && gWatched) {          // another thread frees the lock object while this one is taking the lock
        memset(gWatched, 0xA5, gWatchedSize); gPoison = (unsigned char *)gWatched; }
    return gNextState++;
}
static void IOSimpleLockUnlockEnableInterrupt(IOSimpleLock *, IOInterruptState s) { gLastUnlockState = s; }
''' + '@@CUT@@' + r'''
static int fails;
static void check(const char *n, bool ok) { printf("%s %s\n", ok ? "ok  " : "FAIL", n); fails += !ok; }
int main() {
    void *p = nullptr;
    check("alloc succeeds", os_alloc_spinlock(&p) == NV_OK && p);
    check("the lock object is one pointer, no state field", gAllocSize == sizeof(void *));
    gNextState = 5;
    NvU64 st = os_acquire_spinlock(p);
    check("acquire returns the state the kernel gave", st == 5);
    os_release_spinlock(p, st);
    check("release unlocks with the state it is given back", gLastUnlockState == 5);
    // two locks held at once, released in the other order: each release gets its own state from the caller
    void *q = nullptr; os_alloc_spinlock(&q);
    gNextState = 20; NvU64 a = os_acquire_spinlock(p), b = os_acquire_spinlock(q);
    os_release_spinlock(q, b); const int first = gLastUnlockState;
    os_release_spinlock(p, a);
    check("two locks, nested: states come from the caller", first == 21 && gLastUnlockState == 20);
    // the caller's value is what counts, not anything stored in the lock
    gNextState = 30; NvU64 c = os_acquire_spinlock(p);
    os_release_spinlock(p, c + 100);
    check("release uses its argument", gLastUnlockState == 130);
    // a lock freed while another thread is between "lock taken" and "acquire returned" must not be written to
    void *r = nullptr; os_alloc_spinlock(&r);
    gWatched = r; gWatchedSize = gAllocSize; gFreeInsideLock = 1; gPoison = nullptr;
    (void)os_acquire_spinlock(r);
    bool intact = true; for (size_t i = 0; i < gWatchedSize; i++) if (gPoison && gPoison[i] != 0xA5) intact = false;
    check("acquire does not write to the lock object after the lock is taken", gPoison && intact);
    printf("spinlock state: %s\n", fails ? "FAIL" : "ok");
    return fails ? 1 : 0;
}
'''


def run(cut_src, show=True):
    d = tempfile.mkdtemp()
    s = pathlib.Path(d, "s.cpp")
    s.write_text(HARNESS.replace("@@CUT@@", cut_src))
    exe = pathlib.Path(d, "s")
    r = subprocess.run(["clang++", "-std=c++17", "-Wno-unused-function", "-Wno-unused-variable", "-o", str(exe), str(s)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    if show:
        sys.stdout.write(r.stdout)
    return r.returncode, r.stdout


rc, out = run(cut(SRC))
fails = rc != 0
# negative control: the previous source must fail (the harness would not catch the bug otherwise)
rc2, out2 = run(PREV, False)
bad = [l for l in out2.splitlines() if l.startswith("FAIL")]
print(("ok   " if len(bad) >= 3 else "FAIL ") + f"negative control: the old lock layout fails {len(bad)} checks")
fails |= len(bad) < 3
raise SystemExit(1 if fails else 0)
