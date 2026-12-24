// <wtl> fork: nvgfx | author: watchthelight </wtl>
// Who may map the card's register space through the user client. Pure functions, no kernel headers, so a host
// test can compile them.
//
// Register space (every bar but the framebuffer aperture) is the command and copy engines. Root and WindowServer
// (uid 88, CoreDisplay maps part of bar0 from there) are the callers known to need it. Any other caller that gets
// a range beyond the framebuffer is "unprivileged". The Vulkan driver (NVK) in an ordinary process also maps the
// usermode doorbell page of bar0, so refusing it is opt-in (boot-arg nvrmbarmap=1); by default it is only counted
// and logged (PHYSMAP BAR-MAP-UNPRIV).
#pragma once
#include <stdint.h>

#define NVRM_UID_ROOT          0u
#define NVRM_UID_WINDOWSERVER  88u

static inline int nvrm_uid_privileged(uint32_t uid) { return uid == NVRM_UID_ROOT || uid == NVRM_UID_WINDOWSERVER; }

// 1 when the range is card memory beyond the framebuffer aperture and the caller is not privileged.
static inline int nvrm_bar_map_unpriv(int inAnyBar, int inFbBar, int privileged)
{
    return inAnyBar && !inFbBar && !privileged;
}

// 1 when the mapping may go ahead. With enforce off an unprivileged mapping is still allowed (the caller counts it).
static inline int nvrm_bar_map_admit(int inAnyBar, int inFbBar, int privileged, int enforce)
{
    return !nvrm_bar_map_unpriv(inAnyBar, inFbBar, privileged) || !enforce;
}
