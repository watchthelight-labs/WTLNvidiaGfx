// The driver stays off when the boot picker's "1401: Remove NVIDIA driver" tool asked for it.
// The tool writes -nvoff to boot-args and sets the NVRAM flag nullmoth-remove. OpenCore rewrites boot-args at every
// start (the install lists it under NVRAM Delete), so -nvoff only reached macOS when the user picked macOS in the same
// picker session; anyone who restarted instead got the driver back and the same failed start. The flag is not rewritten
// and stays set until the recover daemon has removed the driver, so it is read too.
//
// Boot guard: a driver that cannot bring its display up must not leave the Mac on a black screen until someone types
// -nvoff. NVRM counts each start in the NVRAM variable nullmoth-nv-starts; NVRMFB clears it the moment the display path
// is up (its first head is lit, or there is no display on this card to light). Two starts in a row that never got that
// far turn the driver off on the next start, exactly like -nvoff: the firmware's framebuffer gives a desktop, and the
// install's recovery puts the previous driver back. Every check is a read, so all parts of the driver agree within a
// boot; only NVRM's start counts. A variable that cannot be written (NVRAM not native) only means the guard never trips.
#pragma once
#include <IOKit/IORegistryEntry.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSBoolean.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSString.h>
#include <pexpert/pexpert.h>

#define NVRM_GUARD_VAR "nullmoth-nv-starts"
// <wtl>
// Writes to /options stay in the kernel's copy of NVRAM until macOS syncs it (normally at shutdown). A panic never gets
// there, so a boot that panicked lost its increment and every panicking boot read "start 1": the guard never tripped.
// Every change of the counter asks for the sync at once. IODTNVRAM takes the sync keys only with an OSString value (a
// boolean is refused), and the plain SyncNow key is limited to one sync per 15 minutes, so the ForceSyncNow key is used
// (IOKitKeysPrivate.h, not in the kext SDK: the literal). Port of d00fccca by
// NullMoth Systems, nvidia-macos-driver (PolyForm Noncommercial 1.0.0).
static inline void nvrm_guard_sync(IORegistryEntry *options)
{
    if (!options) return;
    if (OSString *v = OSString::withCString("1")) { options->setProperty("IONVRAM-FORCESYNCNOW-PROPERTY", v); v->release(); }
}
// </wtl>
#define NVRM_GUARD_OK_VAR "nullmoth-nv-ok"
#define NVRM_GUARD_LIMIT 2

static inline unsigned nvrm_guard_starts(IORegistryEntry *options)
{
    OSObject *o = options->copyProperty(NVRM_GUARD_VAR);
    OSData *d = OSDynamicCast(OSData, o);
    unsigned n = (d && d->getLength() >= 1) ? *(const unsigned char *)d->getBytesNoCopy() : 0;
    if (o) o->release();
    return n;
}

// <wtl>
// The guard's answer is decided once per boot, by the first driver that asks (NVRM, before it counts its own start),
// and kept in the registry root, which every kext sees and which does not survive a restart. NVRM raises the NVRAM
// count when it starts, so on "start 2" the accelerator and the framebuffer read 2 after NVRM had brought the card up,
// and refused without a word: no accelerator and no framebuffer, and the boot counted as a failed start. Port of
// d06c1bef by NullMoth Systems, nvidia-macos-driver (PolyForm Noncommercial 1.0.0).
#define NVRM_GUARD_BOOT_KEY "nullmoth-guard-off-this-boot"
static inline bool nvrm_guard_latched(bool now)
{
    IORegistryEntry *root = IORegistryEntry::getRegistryRoot();
    if (!root)
        return now;
    if (OSObject *o = root->copyProperty(NVRM_GUARD_BOOT_KEY)) {
        const bool off = (o == kOSBooleanTrue);
        o->release();
        return off;
    }
    root->setProperty(NVRM_GUARD_BOOT_KEY, now ? kOSBooleanTrue : kOSBooleanFalse);
    return now;
}
// </wtl>

static inline bool nvrm_driver_off(void)
{
    char arg[8];
    if (PE_parse_boot_argn("-nvoff", arg, sizeof arg))
        return true;
    IORegistryEntry *options = IORegistryEntry::fromPath("/options", gIODTPlane);
    if (!options)
        return false;  // NVRAM not published yet: the boot-arg alone decides, as before
    OSObject *flag = options->copyProperty("nullmoth-remove");
    const bool guard = nvrm_guard_latched(nvrm_guard_starts(options) >= NVRM_GUARD_LIMIT);
    options->release();
    if (flag) { flag->release(); return true; }
    return guard;
}

// NVRM's start, once per boot: one more start that has not reached its display yet.
static inline void nvrm_guard_count_start(void)
{
    static bool counted;
    if (counted) return;
    counted = true;
    IORegistryEntry *options = IORegistryEntry::fromPath("/options", gIODTPlane);
    if (!options) return;
    unsigned char n = (unsigned char)(nvrm_guard_starts(options) + 1);
    if (OSData *d = OSData::withBytes(&n, 1)) { options->setProperty(NVRM_GUARD_VAR, d); d->release(); }
    nvrm_guard_sync(options);
    options->release();
    IOLog("NVRM: boot guard: start %u without a display so far (the driver turns itself off after %u)\n", n, NVRM_GUARD_LIMIT);
}

// NVRMFB, once the display path is up: this start counts as good, and the install's trial is over.
static inline void nvrm_guard_display_up(const char *why)
{
    static bool cleared;
    if (cleared) return;
    cleared = true;
    IORegistryEntry *options = IORegistryEntry::fromPath("/options", gIODTPlane);
    if (!options) return;
    options->removeProperty(NVRM_GUARD_VAR);
    nvrm_guard_sync(options);
    OSObject *ok = options->copyProperty(NVRM_GUARD_OK_VAR);
    if (ok) ok->release();
    else if (OSData *d = OSData::withBytes("1", 1)) { options->setProperty(NVRM_GUARD_OK_VAR, d); d->release(); }
    options->release();
    IOLog("NVRM: boot guard cleared: %s\n", why);
}
