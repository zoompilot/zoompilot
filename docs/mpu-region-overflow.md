# MPU Region Overflow - Build Failure on body_h7 (RESOLVED)

## Error (original)
```
arm-none-eabi-ld: safety_state does not fit in the MPU region
arm-none-eabi-ld: current_copy not in the MPU region
arm-none-eabi-ld: safety_redundancy_fault not in the MPU region
collect2: error: ld returned 1 exit status
scons: *** [panda/board/obj/body_h7/main.elf] Error 1
```

## Root Cause
Commit `52bad7d6` (opendbc) added TSS3 signer state to the `SafetyState`
struct in `opendbc/safety/declarations.h`. The panda keeps **two** redundant
copies (`safety_a` + `safety_b`, each a `SafetyCopy` = `SafetyState` +
`SafetySetup`) in a 2 KB MPU-protected region, plus `current_copy` (pointer)
and `safety_redundancy_fault` (bool). The enlarged struct pushed two copies
over 2048 bytes.

## Fix (final)
Reduced `TOYOTA_TSS3_APPROVED_LEN` from 8 to 4 slots. 0x08A runs at 40 Hz
(one frame / 25 ms), so 4 slots cover the full 100 ms approval timeout
window; 8 was 2x margin. Fail-closed if a signer round-trip exceeds the
window (the signed frame is blocked, not passed unverified).

This trim alone brings the region back under 2 KB, so **no panda change is
needed** - the submodule stays on stock `zoompilot/panda` and the region
stays at 2 KB.

## Verified by compile (arm-none-eabi-gcc 13.2.1, cortex-m7)
Measured struct sizes under the real ARM EABI:
```
sizeof(SafetyState) = 828 bytes
sizeof(SafetySetup) =  92 bytes
sizeof(SafetyCopy)  = 920 bytes
```
Linked the real symbols against the real `stm32h7x5_flash.ld` at 2 KB; the
linker's own region ASSERT passed. Actual layout:
```
safety_start = 0x20000000  (+0)
safety_a     = 0x20000000  (+0)
safety_b     = 0x20000398  (+920)
current_copy = 0x20000730  (+1840)
redundancy   = 0x20000734  (+1844)
USED = 1845 / 2048 bytes  (203 bytes headroom)
```
Before the trim the region was ~2109 bytes (approved[8] added 264 bytes
across both copies), which is why it failed.

## Budget for future TSS3 state
There are 203 bytes of headroom (~25 bytes per added field after the 2x
copy cost). If more TSS3 state is needed and it would exceed that, either
trim another buffer (`toyota_tss3_stock_08a[2]` -> `[1]` saves 28 bytes/copy;
packing the booleans saves ~10) or bump the panda MPU region to 4 KB
(`stm32h7x5_flash.ld` alignment/ASSERTs + `ARM_MPU_REGION_SIZE_2KB` ->
`_4KB` in `llmpu.h`). DTCMRAM is 128 KB, so 4 KB is affordable, but the
trim keeps it at the stock 2 KB.

## Files
- `opendbc/safety/declarations.h` - SafetyState struct (approved buffer 8->4)
- `opendbc/safety/modes/toyota.h` - TOYOTA_TSS3_APPROVED_LEN macro
