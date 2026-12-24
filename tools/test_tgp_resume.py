#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""The TGP mode manager (kexts/NVRM/nvrm_power.cpp) sends the control again after a sleep.

Reading RM, sleep unloads GSP-RM and the next resume boots it again with the TGP mode back at the VBIOS default (not
measured on a machine; the test only checks that the manager sends the control again). The manager sent
the control only when its wanted state differed from the last one it sent, and nothing told it about the resume, so on
AC the GPU would stay at 50 W while debug.nvgfx_tgp_state still read 1. NVRM::gpuResume now calls nvgfx_power_resume(),
which forgets what was sent and re-arms the poll (also after the manager gave up). The real nvrm_power.cpp is compiled
here against stub kernel headers; the tick function the manager registers is called by hand, with the power source and
the RM control stubbed. Cases that must stay quiet: no resume means no second control, a resume with no manager running
does nothing, and a resume while on battery sends one 'off' and no more."""
import pathlib, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEXT = ROOT / "kexts" / "NVRM"

STUB_NV = r'''#pragma once
#include <stdint.h>
#include <stddef.h>
typedef uint32_t NvU32; typedef uint8_t NvU8; typedef uint32_t NV_STATUS; typedef int32_t SInt32;
#define NV_OK 0u
typedef struct { int dummy; } nv_state_t;
extern "C" NV_STATUS nv_acpi_get_powersource(NvU32 *plugged);
extern "C" int PE_parse_boot_argn(const char *, void *, int);
extern "C" void kprintf(const char *, ...);
extern "C" void OSIncrementAtomic(volatile SInt32 *); extern "C" void OSDecrementAtomic(volatile SInt32 *);
extern "C" int OSCompareAndSwap(SInt32, SInt32, volatile SInt32 *);
typedef void *thread_call_param_t; typedef struct tc *thread_call_t;
typedef void (*thread_call_func_t)(thread_call_param_t, thread_call_param_t);
extern "C" thread_call_t thread_call_allocate(thread_call_func_t, thread_call_param_t);
extern "C" int thread_call_enter_delayed(thread_call_t, uint64_t);
extern "C" int thread_call_cancel(thread_call_t); extern "C" int thread_call_free(thread_call_t);
#define kMillisecondScale 1000000
extern "C" void clock_interval_to_deadline(uint32_t, uint32_t, uint64_t *);
extern "C" void IOSleep(unsigned); extern "C" void IOLog(const char *, ...);
struct sysctl_oid { const char *name; int *ptr; };
#define _debug 0
#define OID_AUTO 0
#define CTLFLAG_RW 1
#define CTLFLAG_RD 2
#define CTLFLAG_LOCKED 4
#define SYSCTL_INT(parent, nbr, name, flags, ptr, val, desc) static struct sysctl_oid sysctl_##parent##_##name = { #name, ptr }
extern "C" void sysctl_register_oid(struct sysctl_oid *); extern "C" void sysctl_unregister_oid(struct sysctl_oid *);
'''

HARNESS = r'''#include "nv-xnu.h"
#include <stdio.h>
#include <string.h>
#include <set>
// the real file, with SYSCTL_INT naming as the kernel header does
#define sysctl__debug_nvgfx_tgp_enable sysctl__debug_nvgfx_tgp_enable
#include "nvrm_power.cpp"
#pragma weak nvgfx_power_resume
extern "C" void nvgfx_power_resume(void);

static int gBootArg = 1, gAc = 1, gSends, gLastBit = -1, gSendStatus = 0, gAllocFail, gArms, gArmed;
static thread_call_func_t gFn;
static std::set<sysctl_oid *> gOids; static int gDupes;
extern "C" {
NV_STATUS nv_acpi_get_powersource(NvU32 *p) { *p = gAc; return NV_OK; }
void nv_xnu_power_refresh(void) {}
int PE_parse_boot_argn(const char *n, void *v, int) { if (strcmp(n, "nvrmtgp")) return 0; *(int *)v = gBootArg; return gBootArg != 0; }
void kprintf(const char *, ...) {} void IOLog(const char *, ...) {} void IOSleep(unsigned) {}
void OSIncrementAtomic(volatile SInt32 *p) { (*p)++; } void OSDecrementAtomic(volatile SInt32 *p) { (*p)--; }
int OSCompareAndSwap(SInt32 a, SInt32 b, volatile SInt32 *p) { if (*p != a) return 0; *p = b; return 1; }
thread_call_t thread_call_allocate(thread_call_func_t f, thread_call_param_t) { if (gAllocFail) return 0; gFn = f; return (thread_call_t)&gFn; }
int thread_call_enter_delayed(thread_call_t, uint64_t) { gArms++; gArmed = 1; return 0; }
int thread_call_cancel(thread_call_t) { gArmed = 0; return 0; } int thread_call_free(thread_call_t) { return 1; }
void clock_interval_to_deadline(uint32_t, uint32_t, uint64_t *d) { *d = 0; }
void sysctl_register_oid(sysctl_oid *o) { if (!gOids.insert(o).second) gDupes++; }
void sysctl_unregister_oid(sysctl_oid *o) { gOids.erase(o); }
NV_STATUS rm_nvgfx_phys_control(nv_state_t *, NvU32, NvU32, NvU32, NvU32 cmd, void *p, NvU32) { gSends++; gLastBit = *(NvU8 *)p; return gSendStatus; }
}
static int bad;
#define CHECK(c, what) do { int ok_ = (c); printf("%s %s\n", ok_ ? "ok  " : "FAIL", what); if (!ok_) bad++; } while (0)
static nv_state_t nv;
static void tick(void) { gArmed = 0; gFn(0, 0); }
static void resume(void) { if (nvgfx_power_resume) nvgfx_power_resume(); }
static void fresh(void) { gSends = 0; gLastBit = -1; gSendStatus = 0; gAc = 1; gBootArg = 1; gAllocFail = 0; }

int main(void)
{
    // 1. on AC: one control, quiet while nothing changes, sent again after a resume
    fresh(); nvgfx_power_start(&nv);
    tick(); CHECK(gSends == 1 && gTgpState == 1 && gLastBit == 1, "AC: the first tick sends TGP on once");
    tick(); tick(); CHECK(gSends == 1, "AC: later ticks stay quiet (no resume, no second control)");
    resume(); tick();
    CHECK(gSends == 2 && gTgpState == 1 && gLastBit == 1, "AC: after a resume the next tick sends TGP on again");
    tick(); CHECK(gSends == 2, "AC: and then it is quiet again");
    CHECK(gArmed, "the poll is still armed after the resume");
    // 2. on battery: the resume costs one 'off', then quiet
    nvgfx_power_stop(); fresh(); gAc = 0; nvgfx_power_start(&nv);
    tick(); CHECK(gSends == 1 && gLastBit == 0, "battery: the first tick sends TGP off");
    resume(); tick(); tick(); CHECK(gSends == 2 && gLastBit == 0, "battery: a resume sends 'off' once more, no more");
    // 3. a manager that gave up (five failures, no re-arm) works again after a resume
    nvgfx_power_stop(); fresh(); gSendStatus = 0x40; nvgfx_power_start(&nv);
    for (int i = 0; i < 6 && gArmed; i++) tick();
    CHECK(!gArmed && gSends == 5, "five failed controls: the manager gives up and stops polling");
    gSendStatus = 0; resume();
    CHECK(gArmed, "a resume re-arms a manager that gave up");
    tick(); CHECK(gTgpState == 1 && gLastBit == 1, "and the control goes through now");
    // 4. no manager: a resume does nothing
    nvgfx_power_stop(); fresh(); gBootArg = 0; nvgfx_power_start(&nv); gArms = 0;
    resume(); tick_ok: CHECK(!gArmed && gArms == 0 && gSends == 0, "boot-arg off: a resume starts nothing");
    return bad ? 1 : 0;
}
'''


def compiler():
    return [shutil.which("clang++") or shutil.which("c++") or "c++"]


with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / "nv-xnu.h").write_text(STUB_NV)
    for h in ("kern/thread_call.h", "kern/clock.h", "sys/sysctl.h", "IOKit/IOLib.h"):
        (t / h).parent.mkdir(parents=True, exist_ok=True)
        (t / h).write_text('#include "nv-xnu.h"\n')
    shutil.copy(KEXT / "nvrm_power.cpp", t / "nvrm_power.cpp")
    shutil.copy(KEXT / "nvrm_physctl_abi.h", t / "nvrm_physctl_abi.h")
    (t / "harness.cpp").write_text(HARNESS.replace("tick_ok: ", ""))
    exe = t / "tgp_test"
    subprocess.run(compiler() + ["-std=c++17", "-w", "-I", str(t), str(t / "harness.cpp"), "-o", str(exe)], check=True)
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    print(r.stdout, end="")
    if r.returncode:
        print("FAIL")
        sys.exit(1)
# the glue: gpuResume must call it, and only once the RM resume worked (a lost GPU would fail five controls and give up)
glue = (KEXT / "NVRM.cpp").read_text(encoding="utf8")
body = glue[glue.index("void NVRM::gpuResume()"):]
body = body[:body.index("\n}\n")]
call = "if (ok) nvgfx_power_resume();"
if call not in body or body.index(call) < body.index("NV_PM_ACTION_RESUME"):
    print("FAIL: NVRM::gpuResume does not call nvgfx_power_resume() after a good RM resume")
    sys.exit(1)
print("ok   NVRM::gpuResume calls nvgfx_power_resume() after a good RM resume")
print("PASS: the TGP manager sends the control again after a resume")
