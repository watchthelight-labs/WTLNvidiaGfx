// Two threads in the AGDC kext at once. The kext is the real source, the kernel is agdc_model.h. A case runs once for
// every way its threads can be interleaved with up to so many preemptions; with 0 it is one thread and the answers have
// to be right. "undo" names what the kext has against a fault, as a regular expression and its replacement: with that
// undone the case below it has to fail. AGDC_TRACE=1 prints the failing sequence, AGDC_DEPTH=3 tries more, AGDC_RUNS=1
// counts. The same file tests all copies of the kext: XeGfxAGDC in WTLIntelGfx, NVRMAGDC and the older NVRM/agdc, which
// has no table, in WTLNvidiaGfx. An "undo" with the name of a copy is for that one alone.
// <wtl> fork: nvgfx | author: watchthelight </wtl>
#include "agdc_model.h"

static struct Case { const char *name, *what; void (*body)(); int preemptions; } gCases[24]; static int gCount;
struct Add { Add(const char *n, int p, const char *w, void (*b)()) { gCases[gCount++] = { n, w, b, p }; } };
#define CASE(name, preemptions, what) static void name(); static Add add_##name(#name, preemptions, what, name); static void name()

#pragma pack(push, 1)
struct Reply { uint64_t ports, a, b, c; uint32_t count[4], heads; uint64_t pci, fb[20]; };   // 0x980 as user space gets it
struct Link { int32_t id; uint8_t x[0x28]; uint64_t pixelClock; uint8_t y[0x7c]; };           // 0x921
#pragma pack(pop)
static_assert(sizeof(Reply) == 0xdc && sizeof(Link) == 0xb0, "the sizes Apple asks for");
static const char *const kName[] = { "fb0", "fb1", "fb2", "fb3" };
static IOService *gRoot, *gPci, *gFB[4], *gLoader, *gDC; static bool gIntel, gTable; static const char *gFBClass;
static uint64_t gPlugged; static bool gHad;      // when fb1 came late, and that a reply had it

static IOService *plug(int i) { return gFB[i] = m_nub(kName[i], gFBClass, gPci, i); }
static void load(int heads)      // the kext is loaded and its loader not started, the GPU has that many framebuffers
{
    for (IOService *&f : gFB) f = nullptr;
    gPlugged = 0; gHad = false;
    gRoot = m_nub("IOResources", "IOResources", nullptr, -1); if (!m_load()) m_fault("the kext did not load");
    gLoader = m_new("AGDCLoader"); gLoader->attach(gRoot); gIntel = !strcmp(gLoader->cls, "XeGfxAGDCLoader");
    gFBClass = gIntel ? "IONDRVFramebuffer" : "NVRMNVDAFramebuffer";
    gPci = m_nub("the GPU", "IOPCIDevice", gRoot, gIntel ? 0x8086 : 0x10de); for (int i = 0; i < heads; i++) plug(i);
}
static void boot(int heads)      // the same with the loader started and idle
{
    load(heads); if (!gLoader->start(gRoot)) m_fault("the loader did not start");
    gTable = m_text("_fbmap") != nullptr;      // no table: the one-head copy
}
static void serve()      // the switch is written, the service comes up
{
    m_write("_agdc", 1); m_settle(); gDC = m_service("DeviceControl");
    if (!gDC || m_read("_agdc") != 1) m_fault("the service is not up (state %lld)", m_read("_agdc"));
}
static void up(int heads) { boot(heads); serve(); }
static void stopLoader(void *) { gLoader->stop(gRoot); gLoader->detach(gRoot); gLoader->release(); }
static void down() { m_spawn(stopLoader, nullptr, true); m_join(); m_unload(); }      // IOKit's terminate thread stops the loader

// One 0x980 request. 0 heads: any whole table will do, but a late fb1 has to be in it when it came a second before the
// request, or when a reply before the request had it.
static void look(unsigned heads, unsigned slowMs = 0)
{
    const bool late = gHad || (gPlugged && m_now() >= gPlugged + 1000000000ull);
    Reply r; IOReturn e = m_vendor(gDC, 0x980, nullptr, &r, sizeof r, slowMs); if (e == kIOReturnNotReady) return;
    if (e) { m_fault("0x980 was refused (%#x)", e); return; }
    if (!heads) heads = late || r.heads == 2 ? 2 : 1;
    gHad |= gPlugged && r.heads == 2;
    if (!gTable) heads = 1;
    if (r.heads != heads || r.count[0] != heads || r.count[3] != heads || r.ports != ((1ull << heads) - 1) << 1 || r.pci != gPci->id)
        m_fault("the reply has %u framebuffer(s), ports %#llx: it should have %u", r.heads, (unsigned long long)r.ports, heads);
    for (unsigned i = 0; i < 20; i++) if (r.fb[i] != (i < heads ? gFB[i]->id : 0)) m_fault("entry %u of the reply is not %s", i, i < heads ? kName[i] : "empty");
}
static void link(int i, IOReturn want)      // one link query; want 1: an answer or a refusal
{
    Link l = {}; l.id = i; IOReturn e = m_vendor(gDC, 0x921, &l, &l, sizeof l); if (e == kIOReturnNotReady) return;
    if (want == 1 ? e && e != kIOReturnNotFound && e != kIOReturnBadArgument : e != want) m_fault("the link query for %s gives %#x", kName[i], e);
    if (!e && (l.id != i || l.pixelClock != 600000000u + (unsigned)i)) m_fault("the link query for %s describes another one", kName[i]);
}
static void open() { gDC->refs++; gDC->links++; } static void close() { gDC->links--; if (--gDC->refs <= 0) gDC->free(); }      // a client's connection holds the service
static void client(void *heads) { look((unsigned)(uintptr_t)heads); close(); }      // one that was open before the threads start

// ---- the framebuffer table and 0x980
// undo: IOLock(Lock|Unlock)\( => (void)(
CASE(requests, 3, "two 0x980 requests at once")
{
    up(2); open(); open(); m_spawn(client, (void *)2); m_spawn(client, (void *)2); m_join();
    if (gTable && m_read("_rescans") != 1) m_fault("%lld rescans within a second", m_read("_rescans"));
    down();
}

CASE(late, 0, "a framebuffer that starts late is in the first reply, a later one within a second")
{
    up(1); if (!gTable) { down(); return; }
    plug(1); look(2); plug(2); look(2); m_pass(999); look(2); m_pass(1); look(3); look(3);
    if (m_read("_rescans") != 2) m_fault("%lld rescans for two new framebuffers", m_read("_rescans"));
    down();
}

static void plugLate(unsigned ms) { plug(1); gPlugged = m_now(); m_pass(ms); look(0); }
static void newer(void *) { plugLate(0); }
// undo: dc->fScanned == seen => dc->fScanned >= seen
CASE(stale, 2, "a scan that was held up does not put an older table over a newer one")
{
    up(1); open(); m_spawn(client, (void *)0); m_spawn(newer); m_join(); look(0); down();
}
static void aSecondLater(void *) { plugLate(1000); }
// undo: dc->fScanned = began; => clock_get_uptime(&dc->fScanned);
// undo: if \(!first\) continue; => if (!first) return;
CASE(held, 2, "a framebuffer that came a second before a request is in the reply, although another scan was held up meanwhile")
{
    up(1); open(); m_spawn(client, (void *)0); m_spawn(aSecondLater); m_join(); down();
}

static void unplugOnce(void *) { m_pass(1000); m_remove(gFB[1]); look(0); m_pass(999); look(0); }
// undo: gone = dc->fLast\[1\]; dc->fLast\[1\] = dc->fLast\[0\]; dc->fLast\[0\] = dc->fTable; => gone = dc->fTable;
CASE(reply, 2, "a framebuffer goes away while Apple's code still reads a reply")
{
    up(2); open(); m_spawn(client); m_spawn(unplugOnce); m_join(); down();
}
static void unplugAskTwice(void *) { m_pass(1000); m_remove(gFB[1]); look(0); look(0); }
static void aSecond(void *) { m_pass(1000); }
// undo: gone = dc->fLast\[1\]; dc->fLast\[1\] = dc->fLast\[0\]; => gone = dc->fLast[0];
CASE(kept, 2, "the same when the table is replaced twice at once, because the first scan was held up for a second")
{
    up(2); open(); m_spawn(client); m_spawn(unplugAskTwice); m_spawn(aSecond); m_join(); down();
}

CASE(others, 0, "the framebuffer of another GPU and one behind a hole are left out")
{
    boot(0); plug(0); m_nub("fbX", gFBClass, m_nub("another GPU", "IOPCIDevice", gRoot, 0x1002), 1); plug(2); serve(); look(1); down();
}
CASE(bare, 0, "no framebuffer left: the first one is reported, and still held")
{
    up(2); m_pass(1000); m_remove(gFB[0]); m_remove(gFB[1]); look(1); look(1); down();
}

// ---- the link query (K5)
static void unplugThreeTables(void *) { m_pass(1000); m_remove(gFB[1]); for (int i = 0; i < 3; i++) { look(0); m_pass(1000); } }
static void askLink(void *) { link(1, 1); }
// undo: if \(slot\[i\]\) slot\[i\]->(retain|release)\(\); => ;
CASE(k5, 2, "a framebuffer goes away while a link query reads it")
{
    up(2); m_write("_k5", 1); m_spawn(askLink); m_spawn(unplugThreeTables); m_join(); down();
}

CASE(answers, 0, "the answers, one at a time")
{
    up(2); look(2); look(2); link(0, kIOReturnUnsupported); m_write("_k5", 1);
    link(0, 0); link(1, gTable ? 0 : (int)kIOReturnBadArgument); link(2, kIOReturnBadArgument);
    char t[64]; snprintf(t, sizeof t, "n=2 [0]id %#llx [1]id %#llx", (unsigned long long)gFB[0]->id, (unsigned long long)gFB[1]->id);
    if (gTable && strcmp(t, m_text("_fbmap"))) m_fault("the table reads '%s'", m_text("_fbmap"));
    down();
}

// ---- the service is taken down while a client calls
static void askBoth(void *) { look(0); link(0, 1); close(); }
static void allGone(void *) { stopLoader(nullptr); for (IOService *&f : gFB) if (f) m_remove(f); m_remove(gPci); }
CASE(unload, 2, "the kext is unloaded while a client calls")
{
    up(2); m_write("_k5", 1); open(); m_spawn(askBoth); m_spawn(allGone, nullptr, true); m_join(); m_unload();
}
// undo: d->release\(\); gAgdcState = 2; => OSSafeReleaseNULL(d->fFB); d->release(); gAgdcState = 2;
CASE(unload1, 2, "the same with a framebuffer that has no index, so the reply names the one the service began with")
{
    boot(0); gFB[0] = m_nub("fb0", gFBClass, gPci, -1); serve(); open(); m_spawn(client); m_spawn(allGone, nullptr, true); m_join(); m_unload();
}
static void askSlow(void *) { look(0, 20000); close(); }
static void off(void *) { if (m_write("_agdc", 0)) return; m_settle(); m_remove(gFB[0]); m_remove(gFB[1]); }      // the Intel kext takes no 0
CASE(slow, 2, "a client's call takes longer than terminate waits")
{
    up(2); open(); m_spawn(askSlow); m_spawn(off); m_join(); down();
}

// ---- the switch
CASE(fails, 0, "a start that Apple's class refuses leaves nothing behind, and the next one works")
{
    boot(2); m_failStart = true; m_write("_agdc", 1); m_settle();
    if (m_read("_agdc") != -5 || m_service("DeviceControl")) m_fault("a refused start reads %lld", m_read("_agdc"));
    m_failStart = false; serve(); if (gDC) look(2); down();
}

// undo: agdcBaseSizeOk\(agdcBaseSizeInKernel\(\), sizeof\(AppleGraphicsDeviceControl\)\) => true
CASE(size, 0, "nothing starts when this macOS has Apple's class in another size, or not at all")
{
    boot(2);
    for (int unknown = 0; unknown < 2; unknown++) {
        m_classSize = unknown ? 0 : m_classSize + 8; m_write("_agdc", 1); m_settle();
        if (m_read("_agdc") != -6 || m_service("DeviceControl")) m_fault("with a class of %u bytes the switch reads %lld", m_classSize, m_read("_agdc"));
    }
    down();
}

static void onAndWait(void *) { m_write("_agdc", 1); m_settle(); }
// undo: ( +pci->retain\(\); d->fPci = pci;.*\n)((?:.*\n)*?)( +if \(!d->start\(.*\n) => \2\3\1
// undo: ( +d->fLock = IOLockAlloc.*\n.*\n)((?:.*\n)*?)( +if \(!d->start\(.*\n) => \2\3\1
CASE(early, 2, "a client calls as soon as Apple's start has registered the service, before our start is over")
{
    boot(2); m_onStart = [](IOService *s) { gDC = s; open(); m_spawn(client, (void *)2); }; m_spawn(onAndWait); m_join(); m_onStart = nullptr;
    if (m_read("_agdc") != 1) m_fault("the service is not up");
    down();
}
static void earlyLink(void *) { link(gTable, 0); close(); }      // the one-head copy knows index 0 only
// undo: ( +nvdaAgdcScan\(pci, &d->fTable.*\n)((?:.*\n)*?)( +if \(!d->start\(.*\n) => \2\3\1
// undo NVRM/agdc: ( +pci->retain\(\); d->fPci = pci;.*\n)((?:.*\n)*?)( +if \(!d->start\(.*\n) => \2\3\1
CASE(earlylink, 2, "the same with a link query")
{
    boot(2); m_write("_k5", 1); m_onStart = [](IOService *s) { gDC = s; open(); m_spawn(earlyLink); }; m_spawn(onAndWait); m_join(); m_onStart = nullptr;
    if (m_read("_agdc") != 1) m_fault("the service is not up");
    down();
}
static void startLoader(void *) { if (!gLoader->start(gRoot)) m_fault("the loader did not start"); }
// undo: ( +)(if \(!gAgdcCall\) gAgdcCall = .*\n.*\n +)(nvdaAgdcInstallSysctl\(\);) => \1\3 \2
CASE(earlywrite, 2, "the switch is written as soon as it exists")
{
    load(2); m_spawn(startLoader); m_spawn(onAndWait); m_join(); m_settle(); down();
}

static void on(void *) { m_write("_agdc", 1); }
// undo: THREAD_CALL_OPTIONS_ONCE => 0
CASE(twice, 2, "the switch is written twice at once")
{
    boot(2); m_spawn(on); m_spawn(on); m_join(); m_settle(); int n; m_service("DeviceControl", &n);
    if (n != 1) m_fault("%d services are on the GPU", n);
    down();
}
// undo: if \(thread_call_cancel\(gAgdcCall\)\) OSDecrementAtomic\(&gAgdcBusy\); => thread_call_cancel(gAgdcCall);
CASE(out, 2, "the kext is unloaded right after the switch was written")
{
    boot(2); m_spawn(on); m_spawn(stopLoader, nullptr, true); m_join(); m_unload();
}

CASE(again, 0, "off and on again, while a process keeps the old service open")
{
    up(2); look(2); IOService *was = gDC; was->retain(); int e = m_write("_agdc", 0);
    if (gIntel) { if (e != EPERM) m_fault("0 is accepted on the Intel GPU"); was->release(); down(); return; }
    m_settle(); if (e || m_read("_agdc") != 2 || m_service("DeviceControl")) m_fault("the service is still up");
    serve(); look(2); was->release();
    if (gTable && strncmp(m_text("_fbmap"), "n=2 ", 4)) m_fault("the table reads '%s' while the service is up", m_text("_fbmap"));
    look(2); down();
}
static void closeOld(void *p) { IOService *was = (IOService *)p; was->links--; if (--was->refs <= 0) was->free(); }
// undo NVRMAGDC: nvdaAgdcRelease\(&fTable\); => if (!gAgdc) strlcpy(gAgdcFBMap, "released", sizeof gAgdcFBMap); nvdaAgdcRelease(&fTable);
CASE(map, 2, "that process closes the old service while the new one comes up: the text is the new table's")
{
    up(2); if (gIntel || !gTable) { down(); return; }
    IOService *was = gDC; open(); m_write("_agdc", 0); m_settle(); if (strncmp(m_text("_fbmap"), "released ", 9)) m_fault("the table reads '%s' without a service", m_text("_fbmap"));
    m_spawn(closeOld, was); m_spawn(onAndWait); m_join(); gDC = m_service("DeviceControl");
    if (!gDC || strncmp(m_text("_fbmap"), "n=2 ", 4)) m_fault("the table reads '%s' while the service is up", m_text("_fbmap"));
    down();
}

int main(int argc, char **argv)
{
    int bad = 0, ran = 0;
    for (int c = 0; c < gCount; c++) {
        bool want = argc < 2; for (int i = 1; i < argc; i++) want |= !strcmp(argv[i], gCases[c].name);
        if (want) { ran++; int f = m_case(gCases[c].what, gCases[c].body, gCases[c].preemptions); bad += f; if (!f) printf("ok: %s: %s\n", gCases[c].name, gCases[c].what); }
    }
    if (!ran) printf("FAIL: no such case\n");
    return bad || !ran;
}
