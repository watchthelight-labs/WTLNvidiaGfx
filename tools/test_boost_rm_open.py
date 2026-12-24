#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""nvgfx-boost's rm_open gives back everything it opened when it fails.

The daemon calls rm_open again every two seconds while the driver is not ready. Each failed call used to leave an
IOKit connection and a descriptor behind (rm_open clears its state on the next call, so the handles were lost), and
launchd's 256 descriptor limit ended the daemon's chance to boost for good. The real nvgfx-boost.c is compiled here
against stub IOKit and RM headers, with an RM whose steps fail one at a time, and the live connections and open
descriptors are counted after 300 calls. The last case (everything works) must still return 0 and keep its
connection until rm_close, so a fix that closes too much fails it."""
import os, pathlib, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "tools" / "nvgfx-boost" / "nvgfx-boost.c"

STUB = r'''#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
typedef int kern_return_t; typedef uint32_t io_connect_t, io_service_t, mach_port_t;
typedef uint64_t mach_vm_size_t, mach_vm_address_t; typedef int sig_atomic_stub;
#define KERN_SUCCESS 0
#define KERN_FAILURE 5
#define kIOMainPortDefault 0
#define mach_task_self() 0
typedef uint32_t NvU32; typedef uint32_t NvHandle;
#define NV_OK 0
#define NV_ERR_GENERIC 0x40
#define NV_ERR_NOT_SUPPORTED 0x56
enum { NV_ESC_CARD_INFO = 0x65, NV_ESC_RM_ALLOC = 0x2B, NV_ESC_RM_FREE = 0x29, NV_ESC_RM_CONTROL = 0x2A,
       NV_ESC_RM_UNMAP_MEMORY = 0x4A };
#define NV01_ROOT_CLIENT 0
#define NV01_DEVICE_0 0x80
#define NV20_SUBDEVICE_0 0x2080
#define NV0000_CTRL_CMD_GPU_GET_ID_INFO_V2 0x205
typedef struct { int valid; NvU32 gpu_id; } nv_ioctl_card_info_t;
typedef struct { NvHandle hRoot, hObjectParent, hObjectNew; NvU32 hClass; void *pAllocParms; NvU32 paramsSize, status; } NVOS21_PARAMETERS;
typedef struct { NvHandle hRoot, hObjectParent, hObjectOld; NvU32 status; } NVOS00_PARAMETERS;
typedef struct { NvHandle hClient, hObject; NvU32 cmd; void *params; NvU32 paramsSize, status; } NVOS54_PARAMETERS;
typedef struct { NvHandle hClient, hDevice, hMemory; NvU32 status; } NVOS34_PARAMETERS;
typedef struct { NvU32 gpuId, deviceInstance, subDeviceInstance; } NV0000_CTRL_GPU_GET_ID_INFO_V2_PARAMS;
typedef struct { NvU32 deviceId; NvHandle hClientShare; } NV0080_ALLOC_PARAMETERS;
typedef struct { NvU32 subDeviceId; } NV2080_ALLOC_PARAMETERS;
typedef struct { NvU32 flags, duration; } NV2080_CTRL_PERF_BOOST_PARAMS;
typedef struct { int unused; } NV00DE_SHARED_DATA;
#define NV2080_CTRL_PERF_BOOST_FLAGS_CMD_BOOST_TO_MAX 1
#define NV2080_CTRL_PERF_BOOST_FLAGS_CMD_CLEAR 2
#define NV2080_CTRL_PERF_BOOST_FLAGS_CUDA_YES 1
#define NV2080_CTRL_PERF_BOOST_DURATION_INFINITE 0xffffffffu
#define NV2080_CTRL_CMD_PERF_BOOST 0x2080200a
enum { CARD_BAD = 1, ROOT_BAD, ID_BAD, DEV_BAD, SUB_BAD, ALL_GOOD };
extern int gMode, gLive;
io_service_t IOServiceGetMatchingService(int, void *);
void *IOServiceMatching(const char *);
kern_return_t IOServiceOpen(io_service_t, int, uint32_t, io_connect_t *);
kern_return_t IOServiceClose(io_connect_t);
kern_return_t IOObjectRelease(io_service_t);
kern_return_t IOConnectCallScalarMethod(io_connect_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);
kern_return_t IOConnectCallMethod(io_connect_t, uint32_t, const uint64_t *, uint32_t, const void *, size_t,
                                  uint64_t *, uint32_t *, void *, size_t *);
kern_return_t IOConnectUnmapMemory64(io_connect_t, uint32_t, int, mach_vm_address_t);
'''

HARNESS = r'''#include "wtl_stub.h"
#include <stdio.h>
#include <fcntl.h>
#include <unistd.h>
int gMode, gLive, gCalls;
io_service_t IOServiceGetMatchingService(int p, void *m) { (void)p; (void)m; return 1; }
void *IOServiceMatching(const char *n) { (void)n; return 0; }
kern_return_t IOServiceOpen(io_service_t s, int t, uint32_t ty, io_connect_t *c) { (void)s; (void)t; (void)ty; *c = 7; gLive++; return KERN_SUCCESS; }
kern_return_t IOServiceClose(io_connect_t c) { (void)c; gLive--; return KERN_SUCCESS; }
kern_return_t IOObjectRelease(io_service_t s) { (void)s; return KERN_SUCCESS; }
kern_return_t IOConnectCallScalarMethod(io_connect_t c, uint32_t s, const uint64_t *i, uint32_t n, uint64_t *o, uint32_t *m) { (void)c; (void)s; (void)i; (void)n; (void)o; (void)m; return KERN_SUCCESS; }
kern_return_t IOConnectUnmapMemory64(io_connect_t c, uint32_t t, int k, mach_vm_address_t a) { (void)c; (void)t; (void)k; (void)a; return KERN_SUCCESS; }
kern_return_t IOConnectCallMethod(io_connect_t c, uint32_t sel, const uint64_t *in, uint32_t nin, const void *ind, size_t indn,
                                  uint64_t *o, uint32_t *on, void *outd, size_t *outn)
{
    (void)c; (void)sel; (void)nin; (void)ind; (void)indn; (void)o; (void)on; (void)outn;
    uint32_t cmd = (uint32_t)in[0];
    if (cmd == NV_ESC_CARD_INFO) { nv_ioctl_card_info_t *ci = outd; ci->valid = gMode != CARD_BAD; ci->gpu_id = 1; return KERN_SUCCESS; }
    if (cmd == NV_ESC_RM_ALLOC) {
        NVOS21_PARAMETERS *p = outd;
        p->status = NV_OK;
        if (p->hClass == NV01_ROOT_CLIENT) { p->hObjectNew = 0xc1; if (gMode == ROOT_BAD) p->status = NV_ERR_GENERIC; }
        if (p->hClass == NV01_DEVICE_0 && gMode == DEV_BAD) p->status = NV_ERR_GENERIC;
        if (p->hClass == NV20_SUBDEVICE_0 && gMode == SUB_BAD) p->status = NV_ERR_GENERIC;
        return KERN_SUCCESS;
    }
    if (cmd == NV_ESC_RM_CONTROL) { NVOS54_PARAMETERS *p = outd; p->status = gMode == ID_BAD ? NV_ERR_GENERIC : NV_OK; return KERN_SUCCESS; }
    if (cmd == NV_ESC_RM_FREE) { ((NVOS00_PARAMETERS *)outd)->status = NV_OK; return KERN_SUCCESS; }
    return KERN_SUCCESS;
}
#define main nvgfx_boost_main
#include "nvgfx-boost.c"
#undef main
static int next_fd(void) { int f = open("/dev/null", O_RDONLY); close(f); return f; }
int main(void)
{
    int bad = 0;
    for (int mode = CARD_BAD; mode <= ALL_GOOD; mode++) {
        gMode = mode; gLive = 0;
        int fd0 = next_fd();
        Rm rm; int rc = 0;
        for (int i = 0; i < 300; i++) rc = rm_open(&rm);
        int live = gLive, fdgrow = next_fd() - fd0;
        if (mode == ALL_GOOD) {
            // one open Rm owns its control connection; the earlier 299 were dropped by the caller's memset, so measure one
            gLive = 0;
            rm_open(&rm);
            int one = gLive;
            rm_close(&rm);
            int after = gLive;
            printf("mode %d: rc %d, live after one open %d, after close %d\n", mode, rc, one, after);
            if (rc != 0 || one != 1 || after != 0) bad++;
        } else {
            printf("mode %d: rc %d, live connections %d, descriptors grown %d\n", mode, rc, live, fdgrow);
            if (rc != -1 || live != 0 || fdgrow != 0) bad++;
        }
    }
    return bad ? 1 : 0;
}
'''


def compiler():
    if shutil.which("xcrun"):
        return ["xcrun", "clang"]
    return [shutil.which("clang") or shutil.which("cc") or "cc"]


with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / "wtl_stub.h").write_text(STUB)
    (t / "harness.c").write_text(HARNESS)
    for name in ["IOKit/IOKitLib.h", "mach/mach.h", "nvtypes.h", "nvmisc.h", "nvos.h", "nvstatus.h", "nv-ioctl.h",
                 "nv-ioctl-numbers.h", "nv_escape.h", "nv-unix-nvos-params-wrappers.h", "class/cl0000.h",
                 "class/cl0080.h", "class/cl2080.h", "class/cl00de.h", "ctrl/ctrl0000/ctrl0000gpu.h",
                 "ctrl/ctrl2080/ctrl2080perf.h", "ctrl/ctrl00de.h"]:
        p = t / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('#include "wtl_stub.h"\n')
    exe = t / "boost_test"
    subprocess.run(compiler() + ["-std=gnu11", "-w", "-I", str(t), "-I", str(SRC.parent), str(t / "harness.c"), "-o", str(exe)],
                   check=True)
    r = subprocess.run([str(exe)], capture_output=True, text=True)
    print(r.stdout, end="")
    if r.returncode:
        print("FAIL: a failed rm_open leaves a connection or a descriptor behind (or a good open was closed)")
        sys.exit(1)
print("PASS: every failed rm_open releases what it opened, and a good one stays open until rm_close")
