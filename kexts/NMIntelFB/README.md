# NMIntelFB on this branch

<!-- <wtl> fork: nvgfx | author: watchthelight </wtl> -->

This folder is NullMoth's NMIntelFB 0.1, unchanged. It maps the surface write-combined from `start()` and scans out
through BAR2 plus the plane's surface offset. On Arrow Lake (display version 14, the Legion 5 15IAX10) that hung the
machine twice: CPU access to the display's stolen memory stalls there (i915 workaround Wa_22018444074).

Do not use this copy on a display 14 laptop. The fixed driver (scan out at the boot console's address, map the surface
only when the accelerator asks for it, and a boot guard that backs off after a hang) lives on the
[`xe-2.6.2` branch](https://github.com/watchthelight-labs/WTLNvidiaGfx/tree/xe-2.6.2) and is not on this one.
