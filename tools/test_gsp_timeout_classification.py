#!/usr/bin/env python3
# <wtl> fork: nvgfx | author: watchthelight </wtl>
"""RM is told to classify GSP timeouts before it starts, and a boot-arg can still turn it off.

With RmGspTimeoutClassification off (RM's default) a wedged GSP is not failed until the same RPC has timed out three
times at 6 s each, while WindowServer polls inside it. With it on, a timeout while the GSP heartbeat is dead fails the
GPU at the first one; a live but slow GSP keeps the count of three. NVRM::go writes the key right after ResmanDebugLevel
and before nvregdwords is parsed, so nvregdwords=RmGspTimeoutClassification=0 still wins (rm_parse_option_string writes
the registry later and the last write is the one RM reads when GSP starts).

Source check: the write is there, once, with value 1, in the one-time RM setup block, between the debug level and the
parse. The key name is also checked against the RM headers when the reference tree is next to the repo."""
import os
import pathlib, sys

ROOT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
SRC = (ROOT / "kexts/NVRM/NVRM.cpp").read_text()
WRITE = 'rm_write_registry_dword(NULL, NULL, "RmGspTimeoutClassification", 1);'


def problems(text):
    out = []
    n = text.count('"RmGspTimeoutClassification"')
    if n != 1: out.append(f"the key is written {n} times, not once")
    if WRITE not in text: out.append("the key is not set to 1")
    else:
        w = text.index(WRITE)
        if w < text.index('rm_write_registry_dword(NULL, NULL, "ResmanDebugLevel", 0);'): out.append("it is written before the RM setup block starts")
        if w > text.index("rm_parse_option_string(NULL, regdw)"): out.append("it is written after nvregdwords, so the boot-arg cannot override it")
    if "rm_parse_option_string(NULL, regdw)" not in text: out.append("nvregdwords is not parsed at all")
    return out


fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    fails += not ok


check("the key is set once, to 1, before the boot-arg options are parsed", not problems(SRC), "; ".join(problems(SRC)))
check("the boot-arg override is still parsed (quiet case)", "rm_parse_option_string(NULL, regdw)" in SRC and 'PE_parse_boot_argn("nvregdwords"' in SRC)
none = SRC.replace(WRITE, "")
check("negative control: no write is caught", any("not set" in p or "not once" in p for p in problems(none)), "; ".join(problems(none)))
late = SRC.replace(WRITE, "").replace("rm_parse_option_string(NULL, regdw);", "rm_parse_option_string(NULL, regdw);\n" + WRITE, 1)
check("negative control: a write after the parse is caught", any("cannot override" in p for p in problems(late)), "; ".join(problems(late)))
off = SRC.replace(WRITE, WRITE.replace(", 1);", ", 0);"))
check("negative control: value 0 is caught", any("not set to 1" in p for p in problems(off)), "; ".join(problems(off)))
# optional: NVRM_REGISTRY_H names a checkout's src/nvidia/interface/nvrm_registry.h; without it this check is skipped
rm = pathlib.Path(os.environ["NVRM_REGISTRY_H"]) if os.environ.get("NVRM_REGISTRY_H") else None
if rm and rm.exists():
    check("RM's header names the key and its default is off", '"RmGspTimeoutClassification"' in rm.read_text() and "CLASSIFICATION_DEFAULT         NV_REG_STR_RM_GSP_TIMEOUT_CLASSIFICATION_DISABLE" in rm.read_text())
raise SystemExit(1 if fails else 0)
