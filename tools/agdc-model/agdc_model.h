// The part of the kernel that nvrm-agdc.cpp uses, as a model for host tests: objects with xnu's reference counts, a
// registry, thread calls, sysctls, a mutex and a clock. The threads of a case run one at a time, and agdc_model.cpp tries
// their interleavings one by one. A switch can come in front of every load and store of the kext, because the test
// compiles it with a hook there, and in every call below. Memory is never handed out twice, so a use after free is seen
// every time.
// <wtl> fork: nvgfx | author: watchthelight </wtl>
#pragma once
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef int IOReturn; typedef int kern_return_t; typedef uint8_t UInt8; typedef uint32_t UInt32; typedef uint32_t IOOptionBits;
typedef int32_t SInt32; typedef long long SInt64; typedef struct kmod_info kmod_info_t; typedef struct task *task_t;
enum : int { KERN_SUCCESS = 0, KERN_RESOURCE_SHORTAGE = 6, kIOReturnSuccess = 0, kIOReturnBadArgument = (int)0xe00002c2,
             kIOReturnUnsupported = (int)0xe00002c7, kIOReturnNotReady = (int)0xe00002d8, kIOReturnNotFound = (int)0xe00002f0 };
enum : IOOptionBits { kIOServiceRequired = 1, kIOServiceSynchronous = 2 };

// ---- libkern and IOKit, as far as the kext goes
#define _start kext_start      // the C library has a _start of its own
#define _stop  kext_stop
#define KMOD_EXPLICIT_DECL(...)
#define APPLE_KEXT_OVERRIDE override
#define OSDynamicCast(T, o) ((T *)m_cast((o), #T))
#define OSSafeReleaseNULL(o) do { if (o) (o)->release(); (o) = nullptr; } while (0)
#define OSTypeAlloc(T) (new T)
#define OSDeclareDefaultStructors(c) public: c(); bool isA(const char *n) const override;
#define OSDefineMetaClassAndStructors(c, s) M_CLASS(c, s)
#define M_CLASS(c, s) c::c() { cls = #c; } bool c::isA(const char *n) const { return !strcmp(n, #c) || s::isA(n); } \
                      static MClass m_class_##c(#c, []() -> IOService * { return new c; });
class OSObject {
public:
    const char *cls = "OSObject"; mutable int refs = 1, links = 0;     // links: the references that collections hold
    void *operator new(size_t n) noexcept; void operator delete(void *) {}
    virtual bool isA(const char *n) const { return !strcmp(n, "OSObject"); }
    virtual void free(); void retain() const; void release() const;
};
OSObject *m_cast(const OSObject *o, const char *cls);
class OSDictionary : public OSObject { public: const char *match = nullptr; OSDictionary(); };
class OSNumber : public OSObject { public: UInt32 v = 0; OSNumber(); bool isA(const char *n) const override; UInt32 unsigned32BitValue() const { return v; } };
class OSData : public OSObject {
public:
    unsigned n = 0; UInt8 b[64] = {}; OSData(); bool isA(const char *n) const override;
    unsigned getLength() const { return n; } const void *getBytesNoCopy() const { return b; }
};
class OSSymbol : public OSObject { public: const char *s = nullptr; static const OSSymbol *withCStringNoCopy(const char *s); };
class OSMetaClass { public: static const OSMetaClass *getMetaClassWithName(const OSSymbol *); unsigned getClassSize() const; };
class OSIterator : public OSObject { public: OSObject *set[8] = {}; int n = 0, at = 0; OSIterator(); void free() override; OSObject *getNextObject(); };
class IOUserClient; class IORegistryPlane; extern const IORegistryPlane *gIODTPlane;
class IORegistryEntry : public OSObject { public: static IORegistryEntry *fromPath(const char *, const IORegistryPlane *); OSObject *copyProperty(const char *) const; };
class IOService : public IORegistryEntry {
public:
    const char *name = "?"; IOService *up = nullptr; uint64_t id = 0; int calls = 0, index = -1; bool gone = false;
    IOService(); bool isA(const char *n) const override;
    virtual bool init(OSDictionary * = nullptr) { return true; }
    virtual bool attach(IOService *); virtual void detach(IOService *);
    virtual bool start(IOService *); virtual void stop(IOService *) {}
    virtual bool terminate(IOOptionBits = 0); virtual IOReturn message(UInt32, IOService *, void * = nullptr) { return 0; }
    virtual IOReturn newUserClient(task_t, void *, UInt32, OSDictionary *, IOUserClient **) { return kIOReturnUnsupported; }
    IOService *getProvider() const; bool metaCast(const char *) const; uint64_t getRegistryEntryID() const; const char *getName() const { return name; }
    OSObject *getProperty(const char *) const; OSObject *copyProperty(const char *) const;
    static OSDictionary *serviceMatching(const char *); static OSIterator *getMatchingServices(OSDictionary *);
    static IOService *copyMatchingService(OSDictionary *);
};
SInt64 OSAddAtomic64(SInt64, volatile SInt64 *); UInt32 OSBitOrAtomic(UInt32, volatile UInt32 *);
SInt32 OSIncrementAtomic(volatile SInt32 *), OSDecrementAtomic(volatile SInt32 *);
struct IOLock; IOLock *IOLockAlloc(); void IOLockFree(IOLock *), IOLockLock(IOLock *), IOLockUnlock(IOLock *);
void IOLog(const char *, ...), IOSleep(unsigned ms); bool PE_parse_boot_argn(const char *, void *, int);
void clock_get_uptime(uint64_t *), nanoseconds_to_absolutetime(uint64_t, uint64_t *);

// ---- thread calls and sysctls
typedef struct MCall *thread_call_t; typedef void *thread_call_param_t; typedef void (*thread_call_func_t)(thread_call_param_t, thread_call_param_t);
enum { THREAD_CALL_PRIORITY_HIGH = 0, THREAD_CALL_OPTIONS_ONCE = 1 };
thread_call_t thread_call_allocate(thread_call_func_t, void *), thread_call_allocate_with_options(thread_call_func_t, void *, int, int);
bool thread_call_enter(thread_call_t), thread_call_cancel(thread_call_t), thread_call_free(thread_call_t);
struct sysctl_req { const int *newptr; int out; };
struct sysctl_oid { const char *oid_name; int (*handler)(sysctl_oid *, void *, int, sysctl_req *); void *arg1; int size; };
#define SYSCTL_HANDLER_ARGS (struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)
#define M_OID(parent, name, h, p, n) struct sysctl_oid sysctl_##parent##_##name = { #name, h, (void *)(p), (int)(n) };
#define SYSCTL_PROC(parent, nbr, name, kind, p, n, h, f, d) M_OID(parent, name, h, p, n)
#define SYSCTL_INT(parent, nbr, name, kind, p, n, d)        M_OID(parent, name, nullptr, p, 4)
#define SYSCTL_QUAD(parent, nbr, name, kind, p, d)          M_OID(parent, name, nullptr, p, 8)
#define SYSCTL_STRING(parent, nbr, name, kind, p, n, d)     M_OID(parent, name, nullptr, p, n)
void sysctl_register_oid(sysctl_oid *), sysctl_unregister_oid(sysctl_oid *); int sysctl_handle_int(sysctl_oid *, void *, int, sysctl_req *);

// ---- what writes memory on behalf of the kext: the model notes it, so that every run starts from the same state
int m_snprintf(char *, size_t, const char *, ...); void *m_copy(void *, const void *, size_t); void m_zero(void *, size_t); size_t m_strlcpy(char *, const char *, size_t);
#undef snprintf
#undef memcpy
#undef bzero
#undef strlcpy
#define snprintf m_snprintf
#define memcpy m_copy
#define bzero m_zero
#define strlcpy m_strlcpy

// ---- for the cases
struct MClass { MClass(const char *cls, IOService *(*make)()); };
void m_fault(const char *fmt, ...);                             // this run went wrong; the run goes on, the first fault counts
void m_spawn(void (*fn)(void *), void *arg = nullptr, bool terminator = false);   // terminator: IOKit's terminate thread
void m_join();                                                  // waits for the spawned threads
void m_pass(unsigned ms), m_settle();                           // time goes by; the thread calls that were asked for have run
IOService *m_new(const char *clsEnd);                           // one of the kext's own classes, by the end of its name
IOService *m_nub(const char *name, const char *cls, IOService *up, int index);    // published, held by the registry only
void m_remove(IOService *);                                     // terminated by its driver: the registry lets go of it
IOService *m_service(const char *clsEnd, int *count = nullptr); // the active service of that class, and how many there are
IOReturn m_vendor(IOService *dc, unsigned cmd, void *in, void *out, unsigned long bytes, unsigned slowMs = 0);   // as Apple's base class calls it
int m_write(const char *end, int v); long long m_read(const char *end); const char *m_text(const char *end);   // sysctls, by the end of the name
bool m_load(); void m_unload();                                 // the kext; unload also looks for everything it left behind
uint64_t m_now();                                               // the time, for the case only: no switch point
extern unsigned m_classSize;                                    // what this macOS says Apple's class has; 0: it does not know it
extern bool m_failStart; extern void (*m_onStart)(IOService *);   // when Apple's start has registered the service: clients can come
int m_case(const char *what, void (*body)(), int preemptions);  // every interleaving with that many preemptions; 1 when one went wrong
