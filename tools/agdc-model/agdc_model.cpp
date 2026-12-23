// The kernel model of agdc_model.h and the scheduler that tries the interleavings. Compiled without the hooks.
// <wtl> fork: nvgfx | author: watchthelight </wtl>
#include "agdc_model.h"
#include "AppleGraphicsDeviceControl_re.h"
#undef snprintf
#undef memcpy
#include <pthread.h>
#include <stdarg.h>
#include <stdlib.h>
#ifdef __linux__
#include <sched.h>
#endif

// ---- scheduler: a pthread per thread of the case, one of them runs. A plan says at which points another thread goes on;
// everywhere else the running thread keeps going, or the first one that can when it has to wait. An access is a point only
// when two threads of the case touch that word (or object) and one of them changes it: a switch in front of anything else
// is the same as one in front of the next such access. Which words those are is learnt from the runs.
enum { kThreads = 8, kPoints = 8192, kPlan = 64, kStack = 1 << 20, kWait = 15000 };
struct Thread {
    pthread_cond_t cv; char *top; void (*fn)(void *); void *arg; bool busy, terminator; int locks, inKext;
    bool (*ready)(void *); void *readyArg; uint64_t until;
};
struct Pick { int point, thread; };
static Thread T[kThreads]; static pthread_mutex_t gMu = PTHREAD_MUTEX_INITIALIZER; static pthread_cond_t gHome = PTHREAD_COND_INITIALIZER;
static int gTurn = -1, gPlanned, gAt, gPoints; static Pick gPlan[kPlan]; static uint8_t gOthers[kPoints], gStay[kPoints];
static uint64_t gNow; static char gFault[256]; static bool gUnloaded, gShutdown, gRace, gGrew, gHooked; static const char *gCase; static int gTrace;
struct Key { const void *p; uint8_t by, writes; }; static Key gKeys[4096];
static bool shared(const void *p, bool write)
{
    p = (const void *)((uintptr_t)p & ~(uintptr_t)7); size_t h = ((uintptr_t)p >> 3) * 2654435761u % 4096, n = 0;
    while (gKeys[h].p && gKeys[h].p != p) { h = (h + 1) % 4096; if (++n == 4096) { printf("FAIL: the model has too many words\n"); exit(1); } }
    Key &k = gKeys[h]; const bool was = k.writes && (k.by & (k.by - 1)); k.p = p; k.by |= 1u << gTurn; if (write) k.writes |= 1u << gTurn;
    const bool is = k.writes && (k.by & (k.by - 1)); if (is && !was) gGrew = true; return is;
}

static void trace(const char *what, const char *who) { if (gTrace) printf("    %*sT%d %s %s\n", 2 * gTurn, "", gTurn, what, who); }
static void pass(int me, int to)
{
    pthread_mutex_lock(&gMu); gTurn = to; pthread_cond_signal(to < 0 ? &gHome : &T[to].cv);
    while (gTurn != me) pthread_cond_wait(me < 0 ? &gHome : &T[me].cv, &gMu);
    pthread_mutex_unlock(&gMu);
}
static bool ready(int t) { return T[t].busy && (!T[t].ready || T[t].ready(T[t].readyArg) || (T[t].until && gNow >= T[t].until)); }
static void point(bool stay, const void *key = nullptr, bool write = false, const void *key2 = nullptr)
{
    const int me = gTurn; unsigned m; if (stay && !gRace) return;
    if (stay && key) { const bool a = shared(key, write), b = key2 && shared(key2, false); if (!a && !b) return; }
    for (;;) {
        m = 0; for (int t = 0; t < kThreads; t++) if (t != me && ready(t)) m |= 1u << t;
        if (m || stay || ready(me)) break;
        uint64_t next = 0; for (Thread &t : T) if (t.busy && t.until && (!next || t.until < next)) next = t.until;
        if (!next) { printf("FAIL: %s: deadlock%s%s\n", gCase, *gFault ? ", after: " : "", gFault); fflush(stdout); exit(1); }
        gNow = next;      // nobody can run before that
    }
    if (!m) return;       // no choice here
    if (!gRace) { if (!ready(me)) pass(me, __builtin_ctz(m)); return; }      // before and after the race: always the same way
    int go = stay || ready(me) ? me : __builtin_ctz(m); if (!stay && ready(me)) m |= 1u << me;
    if (gAt < gPlanned && gPlan[gAt].point == gPoints) go = gPlan[gAt++].thread;
    if (gPoints >= kPoints || !(go == me || (m >> go & 1))) { printf("FAIL: %s: the model lost its way at point %d\n", gCase, gPoints); exit(1); }
    gOthers[gPoints] = (uint8_t)(m & ~(1u << go)); gStay[gPoints] = stay; gPoints++;
    if (go != me) { if (gTrace) printf("    -- T%d goes on\n", go); pass(me, go); }
}
static bool waitFor(bool (*cond)(void *), void *arg, uint64_t until = 0)      // false: `until` came first
{
    Thread &t = T[gTurn]; bool ok;
    while (!(ok = cond && cond(arg)) && !(until && gNow >= until)) { t.ready = cond ? cond : [](void *) { return false; }; t.readyArg = arg; t.until = until; point(false); }
    t.ready = nullptr; t.until = 0; return ok;
}
static void *loop(void *p)
{
    const int me = (int)(intptr_t)p; char here; T[me].top = &here + 256;
    pthread_mutex_lock(&gMu); while (gTurn != me) pthread_cond_wait(&T[me].cv, &gMu); pthread_mutex_unlock(&gMu);
    for (;;) { T[me].fn(T[me].arg); T[me].busy = false; if (me) point(false); else pass(0, -1); }
}
void m_fault(const char *fmt, ...) { if (*gFault) return; va_list a; va_start(a, fmt); vsnprintf(gFault, sizeof gFault, fmt, a); va_end(a); trace("FAULT", gFault); }
void m_spawn(void (*fn)(void *), void *arg, bool terminator)
{
    for (int t = 1; t < kThreads; t++) if (!T[t].busy) { T[t].fn = fn; T[t].arg = arg; T[t].terminator = terminator; T[t].locks = T[t].inKext = 0; T[t].busy = true; return; }
    printf("FAIL: %s: too many threads\n", gCase); exit(1);
}

// ---- memory: a fresh block for everything, and what the kext writes to its own globals is put back after the run
struct Block { char *p; size_t n; char kind; bool dead; };        // kind: o object, l lock, c thread call
static char gHeap[1 << 18] __attribute__((aligned(16))); static size_t gUsed; static Block B[512]; static int gBlocks;
struct Old { void *p; uint8_t n, b[16]; }; static Old gOld[1 << 14]; static int gOlds;
static void *take(size_t n, char kind) { char *p = gHeap + gUsed; gUsed += (n + 15) & ~(size_t)15; if (gUsed > sizeof gHeap || gBlocks == 512) { printf("FAIL: the model is out of memory\n"); exit(1); } B[gBlocks++] = { p, n, kind, false }; return p; }
static Block *blockOf(const void *p) { for (int i = gBlocks; i--;) if ((char *)p >= B[i].p && (char *)p < B[i].p + B[i].n) return &B[i]; return nullptr; }
static bool ofStack(const void *p) { for (Thread &t : T) if ((char *)p < t.top && (char *)p > t.top - kStack) return true; return false; }
static void keep(void *p, size_t n)
{
    if (ofStack(p) || ((char *)p >= gHeap && (char *)p < gHeap + sizeof gHeap)) return;
    for (size_t i = 0; i < n; i += 16) { if (gOlds == 1 << 14) { printf("FAIL: the model keeps too much\n"); exit(1); } Old &o = gOld[gOlds++]; o.p = (char *)p + i; o.n = (uint8_t)(n - i < 16 ? n - i : 16); memcpy(o.b, o.p, o.n); }
}
static void hook(void *p, size_t n, bool store)
{
    if (gTurn < 0 || ofStack(p)) return;
    gHooked = true;
    if (store) keep(p, n);
    if (gUnloaded) m_fault("the kext still runs after it was unloaded");
    Block *b = blockOf(p); point(true, p, store, b ? &b->p : nullptr);
    if (b) if (b->dead) m_fault("the kext %s %s after it was freed", store ? "writes to" : "reads from", b->kind == 'o' ? ((OSObject *)b->p)->cls : b->kind == 'l' ? "a lock" : "a thread call");
}
extern "C" {
#define HOOKS(n) void __sanitizer_cov_load##n(void *p) { hook(p, n, false); } void __sanitizer_cov_store##n(void *p) { hook(p, n, true); }
HOOKS(1) HOOKS(2) HOOKS(4) HOOKS(8) HOOKS(16)
void __cxa_pure_virtual() { printf("FAIL: %s: a pure virtual function was called\n", gCase); exit(1); }      // no C++ library is linked
}
int m_snprintf(char *d, size_t n, const char *fmt, ...) { keep(d, n); va_list a; va_start(a, fmt); int r = vsnprintf(d, n, fmt, a); va_end(a); return r; }
void *m_copy(void *d, const void *s, size_t n) { keep(d, n); return memcpy(d, s, n); }
void m_zero(void *d, size_t n) { keep(d, n); memset(d, 0, n); }
size_t m_strlcpy(char *d, const char *s, size_t n) { keep(d, n); size_t l = strlen(s); if (n) { size_t c = l < n ? l : n - 1; memcpy(d, s, c); d[c] = 0; } return l; }

// ---- objects. As in xnu, a release that leaves fewer references than collections hold is "has corrupted the registry".
static const char *nameOf(const OSObject *o) { const char *n = o->isA("IOService") ? ((const IOService *)o)->name : "?"; return *n == '?' ? o->cls : n; }
static bool dead(const OSObject *o) { Block *b = blockOf(o); return b && b->dead; }
static void bury(const void *p) { if (Block *b = blockOf(p)) { b->dead = true; if (gRace) shared(&b->p, true); } }
static bool use(const OSObject *o, const char *what, bool change = false)       // a call on a service that others can reach
{
    if (!o) { m_fault("%s on a null pointer: a panic", what); return false; }
    point(true, o, change); trace(what, nameOf(o));
    if (dead(o)) m_fault("%s on %s after it was freed", what, nameOf(o));
    return true;
}
static void outside(const char *what) { if (T[gTurn].locks) m_fault("%s with a lock held", what); }
void *OSObject::operator new(size_t n) noexcept { return take(n, 'o'); }
OSObject *m_cast(const OSObject *o, const char *cls) { return o && o->isA(cls) ? (OSObject *)o : nullptr; }
void OSObject::free() { trace("freed", nameOf(this)); bury(this); }
void OSObject::retain() const { if (this && !isA("IOService")) refs++; else if (use(this, "retain", true)) refs++; }
void OSObject::release() const
{
    if (!this || isA("IOService")) { if (!use(this, "release", true)) return; outside("release of a service"); }
    if (dead(this)) return;
    if (--refs < links) m_fault("%s released once too often: a kext has corrupted the registry", nameOf(this));
    if (refs <= 0) const_cast<OSObject *>(this)->free();
}
static void link(OSObject *o) { o->refs++; o->links++; }
static void unlink(OSObject *o) { o->links--; if (!dead(o) && --o->refs <= 0) o->free(); }
OSDictionary::OSDictionary() { cls = "OSDictionary"; } OSNumber::OSNumber() { cls = "OSNumber"; } OSData::OSData() { cls = "OSData"; }
OSIterator::OSIterator() { cls = "OSIterator"; } IOService::IOService() { cls = "IOService"; id = 0x100000400ull + (uint64_t)gBlocks; }
bool OSNumber::isA(const char *n) const { return !strcmp(n, "OSNumber"); } bool OSData::isA(const char *n) const { return !strcmp(n, "OSData"); }
void OSIterator::free() { for (int i = 0; i < n; i++) unlink(set[i]); OSObject::free(); }
OSObject *OSIterator::getNextObject() { return at < n ? set[at++] : nullptr; }
const OSSymbol *OSSymbol::withCStringNoCopy(const char *s) { OSSymbol *y = new OSSymbol; y->cls = "OSSymbol"; y->s = s; return y; }
unsigned m_classSize; unsigned OSMetaClass::getClassSize() const { return m_classSize; }
const OSMetaClass *OSMetaClass::getMetaClassWithName(const OSSymbol *s) { static OSMetaClass m; return m_classSize && s && !strcmp(s->s, "AppleGraphicsDeviceControl") ? &m : nullptr; }
const IORegistryPlane *gIODTPlane; IORegistryEntry *IORegistryEntry::fromPath(const char *, const IORegistryPlane *) { return nullptr; } OSObject *IORegistryEntry::copyProperty(const char *) const { return nullptr; }

static IOService *S[64]; static int gServices;      // everything that was ever attached in this run
bool IOService::isA(const char *n) const { return !strcmp(n, "IOService") || !strcmp(n, cls); }
IOService *IOService::getProvider() const { return use(this, "getProvider") ? up : nullptr; }
bool IOService::metaCast(const char *n) const { return use(this, "metaCast") && isA(n); }
uint64_t IOService::getRegistryEntryID() const { return use(this, "getRegistryEntryID") ? id : 0; }
static void registry(bool change) { point(true, S, change); }
bool IOService::attach(IOService *p) { use(p, "attach to", true); registry(true); outside("attach"); up = p; link(this); link(p); S[gServices++] = this; return true; }
static void leave(IOService *s) { IOService *p = s->up; s->up = nullptr; if (p) { trace("out of the registry", s->name); unlink(s); unlink(p); } }
void IOService::detach(IOService *) { use(this, "detach", true); registry(true); gone = true; leave(this); }
bool IOService::start(IOService *) { use(this, "start"); outside("start"); return true; }
bool IOService::terminate(IOOptionBits o)
{
    use(this, "terminate", true); outside("terminate"); registry(true); gone = true;
    // xnu gives up on a synchronous terminate after 15 s, and on its own terminate thread it does not wait at all
    if ((o & kIOServiceSynchronous) && !T[gTurn].terminator) waitFor([](void *s) { return !((IOService *)s)->calls; }, this, gNow + kWait * 1000000ull);
    if (!calls) leave(this);
    return true;
}
OSObject *IOService::copyProperty(const char *k) const
{
    if (!use(this, "copyProperty")) return nullptr;
    outside("copyProperty");
    if (!strcmp(k, "IOFBDependentIndex") && index >= 0) { OSNumber *n = new OSNumber; n->v = (UInt32)index; return n; }
    if (!strcmp(k, "NVRMTiming") && index >= 0) {      // 2560x1440 at 144 Hz, and a clock that names the framebuffer
        const uint32_t t[13] = { 0x4b350001, 600000000u + (uint32_t)index, 2560, 2608, 2640, 2720, 1440, 1443, 1448, 1481, 144000, 1, 0 };
        OSData *d = new OSData; d->n = sizeof t; memcpy(d->b, t, sizeof t); return d;
    }
    return nullptr;
}
OSObject *IOService::getProperty(const char *k) const      // properties of the PCI device, which nobody changes: never freed
{
    if (!use(this, "getProperty")) return nullptr;
    static OSData id_[2]; OSData *d = &id_[!strcmp(cls, "IOPCIDevice") && index == 0x8086];
    uint16_t v = (uint16_t)index; if (strcmp(k, "vendor-id")) return nullptr; d->n = 4; memcpy(d->b, &v, 2); return d;
}
OSDictionary *IOService::serviceMatching(const char *c) { OSDictionary *d = new OSDictionary; d->match = c; return d; }
OSIterator *IOService::getMatchingServices(OSDictionary *m)
{
    registry(false); trace("getMatchingServices", m->match); outside("getMatchingServices");
    OSIterator *it = new OSIterator; for (int i = 0; i < gServices; i++) if (!dead(S[i]) && !S[i]->gone && S[i]->up && S[i]->isA(m->match) && it->n < 8) { link(S[i]); it->set[it->n++] = S[i]; }
    return it;
}
IOService *IOService::copyMatchingService(OSDictionary *m) { OSIterator *it = getMatchingServices(m); IOService *s = (IOService *)it->getNextObject(); if (s) s->retain(); it->release(); return s; }

// ---- atomics, locks, time
SInt64 OSAddAtomic64(SInt64 v, volatile SInt64 *p) { keep((void *)p, 8); SInt64 o = *p; *p = o + v; return o; }
UInt32 OSBitOrAtomic(UInt32 v, volatile UInt32 *p) { keep((void *)p, 4); UInt32 o = *p; *p = o | v; return o; }
static SInt32 add(volatile SInt32 *p, int v) { point(true, (const void *)p, true); if (gUnloaded) m_fault("the kext still runs after it was unloaded"); keep((void *)p, 4); SInt32 o = *p; *p = o + v; return o; }
SInt32 OSIncrementAtomic(volatile SInt32 *p) { return add(p, 1); } SInt32 OSDecrementAtomic(volatile SInt32 *p) { return add(p, -1); }
struct IOLock { int owner; };
static void aliveLock(IOLock *l) { if (!l) { printf("FAIL: %s: a lock that was never made\n", gCase); exit(1); } if (Block *b = blockOf(l)) if (b->dead) m_fault("a lock is used after it was freed"); }
IOLock *IOLockAlloc() { return (IOLock *)take(sizeof(IOLock), 'l'); }
void IOLockFree(IOLock *l) { aliveLock(l); if (l->owner) m_fault("a lock is freed while a thread holds it"); bury(l); }
void IOLockLock(IOLock *l)
{
    point(true, l, true); aliveLock(l); if (l->owner == gTurn + 1) { printf("FAIL: %s: a thread takes its own lock again\n", gCase); exit(1); }
    waitFor([](void *p) { return !((IOLock *)p)->owner; }, l); l->owner = gTurn + 1; T[gTurn].locks++;
}
void IOLockUnlock(IOLock *l) { aliveLock(l); if (l->owner != gTurn + 1) m_fault("a lock is let go by a thread that does not hold it"); l->owner = 0; T[gTurn].locks--; }
void IOLog(const char *fmt, ...) { if (gTrace < 2) return; va_list a; va_start(a, fmt); printf("      "); vprintf(fmt, a); va_end(a); }
void IOSleep(unsigned ms) { waitFor(nullptr, nullptr, gNow + ms * 1000000ull); } void m_pass(unsigned ms) { point(true, &gNow, true); gNow += ms * 1000000ull; }
bool PE_parse_boot_argn(const char *, void *, int) { return false; }
uint64_t m_now() { return gNow; } void clock_get_uptime(uint64_t *t) { point(true, &gNow); *t = gNow; } void nanoseconds_to_absolutetime(uint64_t ns, uint64_t *t) { *t = ns; }

// ---- thread calls: two threads serve them, so that a call without ONCE can overtake itself, as in xnu
struct MCall { thread_call_func_t fn; void *p0; bool once, pending, again; int running; };
static MCall *C[8]; static int gCalls;
thread_call_t thread_call_allocate_with_options(thread_call_func_t fn, void *p0, int, int o) { MCall *c = (MCall *)take(sizeof(MCall), 'c'); c->fn = fn; c->p0 = p0; c->once = o & THREAD_CALL_OPTIONS_ONCE; C[gCalls++] = c; return c; }
thread_call_t thread_call_allocate(thread_call_func_t fn, void *p0) { return thread_call_allocate_with_options(fn, p0, 0, 0); }
static void aliveCall(MCall *c) { if (!c) { printf("FAIL: %s: a thread call that was never made\n", gCase); exit(1); } if (blockOf(c)->dead) m_fault("a thread call is used after it was freed"); }
bool thread_call_enter(MCall *c) { point(true, C, true); aliveCall(c); bool &f = c->once && c->running ? c->again : c->pending; bool was = f; f = true; return was; }
bool thread_call_cancel(MCall *c) { point(true, C, true); aliveCall(c); bool was = c->again || c->pending; c->again = c->pending = false; return was; }
bool thread_call_free(MCall *c) { point(true, C, true); aliveCall(c); if (c->pending || c->again) return false; bury(c); return true; }
static MCall *asked() { for (int i = 0; i < gCalls; i++) if (C[i]->pending) return C[i]; return nullptr; }
static void server(void *)
{
    for (;;) {
        waitFor([](void *) { return asked() || gShutdown; }, nullptr); MCall *c = asked(); if (!c) return;
        c->pending = false; c->running++; trace("takes the thread call off the queue", ""); point(true);
        if (gUnloaded) m_fault("a thread call runs after the kext was unloaded");
        T[gTurn].inKext++; c->fn(c->p0, nullptr); T[gTurn].inKext--; c->running--; if (c->again) { c->again = false; c->pending = true; }
    }
}
void m_settle() { waitFor([](void *) { for (int i = 0; i < gCalls; i++) if (C[i]->pending || C[i]->again || C[i]->running) return false; return true; }, nullptr); }

// ---- sysctls
struct Oid { sysctl_oid *o; int running; }; static Oid O[64]; static int gOids;
void sysctl_register_oid(sysctl_oid *o) { O[gOids++] = { o, 0 }; }
void sysctl_unregister_oid(sysctl_oid *o)      // waits for the handlers that run, as xnu does
{
    point(true, O, true);
    for (int i = 0; i < gOids; i++) if (O[i].o == o) { O[i].o = nullptr; waitFor([](void *p) { return !((Oid *)p)->running; }, &O[i]); return; }
}
static Oid *oid(const char *end) { size_t n = strlen(end); for (int i = 0; i < gOids; i++) if (O[i].o) { size_t l = strlen(O[i].o->oid_name); if (l >= n && !strcmp(O[i].o->oid_name + l - n, end)) return &O[i]; } return nullptr; }
int sysctl_handle_int(sysctl_oid *, void *p, int, sysctl_req *r) { r->out = *(int *)p; if (r->newptr) *(int *)p = *r->newptr; return 0; }
int m_write(const char *end, int v)
{
    point(true, O, true); Oid *x = oid(end); if (!x) return ENOENT;
    if (!x->o->handler) { keep(x->o->arg1, 4); *(int *)x->o->arg1 = v; return 0; }
    sysctl_oid *o = x->o; sysctl_req r = { &v, 0 }; trace("writes", o->oid_name); x->running++; int e = o->handler(o, o->arg1, o->size, &r); x->running--; return e;
}
long long m_read(const char *end)
{
    Oid *x = oid(end); if (!x) return -1; if (x->o->handler) { sysctl_req r = { nullptr, 0 }; x->o->handler(x->o, x->o->arg1, x->o->size, &r); return r.out; }
    return x->o->size == 8 ? *(long long *)x->o->arg1 : *(int *)x->o->arg1;
}
const char *m_text(const char *end) { Oid *x = oid(end); return x ? (const char *)x->o->arg1 : nullptr; }

// ---- Apple's base class, and the machine around the kext
AppleGraphicsDeviceControl::AppleGraphicsDeviceControl() { cls = "AppleGraphicsDeviceControl"; }
bool AppleGraphicsDeviceControl::isA(const char *n) const { return !strcmp(n, "AppleGraphicsDeviceControl") || IOService::isA(n); }
bool m_failStart; void (*m_onStart)(IOService *);
bool AppleGraphicsDeviceControl::start(IOService *p) { bool ok = IOService::start(p) && !m_failStart; if (m_onStart) m_onStart(this); return ok; }
void AppleGraphicsDeviceControl::stop(IOService *p) { IOService::stop(p); }
IOReturn AppleGraphicsDeviceControl::message(UInt32 t, IOService *p, void *a) { return IOService::message(t, p, a); }
bool AppleGraphicsDeviceControl::terminate(IOOptionBits o) { return IOService::terminate(o); }
IOReturn AppleGraphicsDeviceControl::newUserClient(task_t t, void *s, UInt32 y, OSDictionary *p, IOUserClient **h) { return IOService::newUserClient(t, s, y, p, h); }
IOReturn AppleGraphicsDeviceControl::vendor_doDeviceAttribute(unsigned, unsigned long *, unsigned long, unsigned long *, unsigned long *, AGDCClientState_t *) { return kIOReturnUnsupported; }
#define R(n) void AppleGraphicsDeviceControl::_RESERVEDAppleGraphicsDeviceControl##n() {}
R(0) R(1) R(2) R(3) R(4) R(5) R(6) R(7)
IOReturn m_vendor(IOService *s, unsigned cmd, void *in, void *out, unsigned long bytes, unsigned slowMs)
{
    AppleGraphicsDeviceControl *dc = (AppleGraphicsDeviceControl *)s; use(dc, "a client calls", true); if (dc->gone) return kIOReturnNotReady;      // its connection is dead by then
    dc->refs++; dc->calls++; T[gTurn].inKext++;
    unsigned long n = bytes; IOReturn r = dc->vendor_doDeviceAttribute(cmd, (unsigned long *)in, in ? bytes : 0, (unsigned long *)out, &n, (IOExternalMethodArguments *)nullptr);
    T[gTurn].inKext--; if (slowMs) IOSleep(slowMs);
    if (!r && cmd == 0x980) {     // Apple's code: every object in the reply gives way to its registry id, after the vendor method has returned
        uint32_t heads; memcpy(&heads, (char *)out + 0x30, 4);
        for (uint32_t i = 0; i <= heads && i <= 20; i++) { char *at = (char *)out + 0x34 + 8 * i; IOService *o; memcpy(&o, at, 8); uint64_t id = o ? o->getRegistryEntryID() : 0; memcpy(at, &id, 8); }
    }
    dc->calls--; if (dc->gone && !dc->calls) leave(dc);
    if (!dead(dc) && --dc->refs <= 0) dc->free();
    return r;
}
static struct { const char *cls; IOService *(*make)(); } gClass[8]; static int gClasses;
MClass::MClass(const char *c, IOService *(*m)()) { gClass[gClasses++] = { c, m }; }
static bool ends(const char *s, const char *e) { size_t a = strlen(s), b = strlen(e); return a >= b && !strcmp(s + a - b, e); }
static bool ofKext(const OSObject *o) { for (int i = 0; i < gClasses; i++) if (!strcmp(o->cls, gClass[i].cls)) return true; return false; }
IOService *m_new(const char *e) { for (int i = 0; i < gClasses; i++) if (ends(gClass[i].cls, e)) { IOService *s = gClass[i].make(); s->name = s->cls; return s; } return nullptr; }
IOService *m_nub(const char *name, const char *cls, IOService *up, int index)
{
    IOService *s = new IOService; s->name = name; s->cls = cls; s->index = index; s->up = up; s->links = 1; if (up) link(up); S[gServices++] = s; return s;
}
void m_remove(IOService *s) { use(s, "its driver terminates", true); registry(true); s->gone = true; leave(s); }
IOService *m_service(const char *e, int *count)
{
    IOService *r = nullptr; int n = 0; for (int i = 0; i < gServices; i++) if (!dead(S[i]) && !S[i]->gone && ends(S[i]->cls, e)) { if (!r) r = S[i]; n++; }
    if (count) *count = n; return r;
}
extern "C" kern_return_t _start(kmod_info_t *, void *), _stop(kmod_info_t *, void *);
bool m_load() { return _start(nullptr, nullptr) == KERN_SUCCESS; }
void m_unload()      // xnu unloads a kext only when none of its classes has an instance left
{
    waitFor([](void *) { for (int i = 0; i < gBlocks; i++) if (B[i].kind == 'o' && !B[i].dead && ofKext((OSObject *)B[i].p)) return false; return true; }, nullptr, gNow + 60000000000ull);
    for (int i = 0; i < gBlocks; i++) if (B[i].kind == 'o' && !B[i].dead && ofKext((OSObject *)B[i].p)) { m_fault("%s was never freed", nameOf((OSObject *)B[i].p)); return; }
    _stop(nullptr, nullptr); gUnloaded = true; trace("the kext is unloaded", "");
    for (Thread &t : T) if (t.busy && t.inKext) m_fault("the kext is unloaded while a thread runs in it");
    for (int i = 0; i < gCalls; i++) if (C[i]->running) m_fault("the kext is unloaded while its thread call runs");
    for (int i = 0; i < gBlocks; i++) if (!B[i].dead) {
        OSObject *o = (OSObject *)B[i].p;
        if (B[i].kind != 'o') m_fault("a %s was never freed", B[i].kind == 'l' ? "lock" : "thread call");
        else if (!o->isA("IOService")) m_fault("an %s was never released", o->cls);
        else if (o->refs != o->links) m_fault("%s keeps %d reference(s) that nobody will release", nameOf(o), o->refs - o->links);
    }
}

// ---- a case: every plan with at most that many preemptions, each one once
static void (*gBody)(); static long gRuns; static char gSeen[8][256]; static int gNSeen;
void m_join() { gRace = true; waitFor([](void *) { for (int t = 3; t < kThreads; t++) if (T[t].busy) return false; return true; }, nullptr); gRace = false; }
static void body(void *)
{
    m_spawn(server); m_spawn(server); waitFor([](void *) { return T[1].ready && T[2].ready; }, nullptr); gBody(); m_join(); gShutdown = true;
    waitFor([](void *) { return !T[1].busy && !T[2].busy; }, nullptr);
}
static void run()
{
    memset(gHeap, 0, gUsed); gUsed = 0; gBlocks = gServices = gCalls = gOids = gAt = gPoints = 0; gNow = 100000000000ull; *gFault = 0; gUnloaded = gShutdown = m_failStart = gRace = false; m_onStart = nullptr; m_classSize = sizeof(AppleGraphicsDeviceControl);
    T[0].fn = body; T[0].busy = true; pass(-1, 0); gRuns++;
    while (gOlds) { Old &o = gOld[--gOlds]; memcpy(o.p, o.b, o.n); }
}
static void explore(int from, int left)
{
    run(); if (gGrew) return;      // a word more counts as shared: the points have moved, start again
    if (*gFault) {
        for (int i = 0; i < gNSeen; i++) if (!strcmp(gSeen[i], gFault)) goto known;
        if (gNSeen < 8) { strcpy(gSeen[gNSeen++], gFault); printf("FAIL: %s: %s\n", gCase, gFault);
            if (getenv("AGDC_TRACE")) { gTrace = atoi(getenv("AGDC_TRACE")); run(); gTrace = 0; } }
    }
known:
    const int n = gPoints; if (gPlanned == kPlan || n <= from) return;
    uint8_t *o = (uint8_t *)malloc((size_t)(n - from) * 2), *s = o + (n - from); memcpy(o, gOthers + from, (size_t)(n - from)); memcpy(s, gStay + from, (size_t)(n - from));
    for (int p = from; p < n; p++) for (int t = 0; t < kThreads; t++) if ((o[p - from] >> t & 1) && s[p - from] <= left) { gPlan[gPlanned++] = { p, t }; explore(p + 1, left - s[p - from]); gPlanned--; if (gGrew) p = n; }
    free(o);
}
int m_case(const char *what, void (*b)(), int preemptions)
{
    static bool up;
#ifdef __linux__      // only one thread runs at a time anyway, and handing over is several times faster on one processor
    if (!up) { cpu_set_t one; CPU_ZERO(&one); CPU_SET(sched_getcpu(), &one); sched_setaffinity(0, sizeof one, &one); }
#endif
    if (!up) { up = true; for (int t = 0; t < kThreads; t++) { pthread_cond_init(&T[t].cv, nullptr); pthread_t h; pthread_attr_t a; pthread_attr_init(&a); pthread_attr_setstacksize(&a, kStack); pthread_create(&h, &a, loop, (void *)(intptr_t)t); } }
    if (const char *d = getenv("AGDC_DEPTH")) if (preemptions) preemptions = atoi(d);
    gCase = what; gBody = b; gRuns = 0; gNSeen = 0; memset(gKeys, 0, sizeof gKeys);
    do { gGrew = false; gPlanned = 0; explore(0, preemptions); } while (gGrew);
    if (getenv("AGDC_RUNS")) printf("      %s: %ld interleavings, %d switch points in the last\n", what, gRuns, gPoints);
    if (!gHooked) { printf("FAIL: the kext was compiled without the hooks\n"); gNSeen++; }
    fflush(stdout); return gNSeen != 0;
}
