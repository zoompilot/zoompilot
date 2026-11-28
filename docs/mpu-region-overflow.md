# MPU Region Overflow - Build Failure on body_h7

## Error
```
arm-none-eabi-ld: safety_state does not fit in the MPU region
arm-none-eabi-ld: current_copy not in the MPU region
arm-none-eabi-ld: safety_redundancy_fault not in the MPU region
collect2: error: ld returned 1 exit status
scons: *** [panda/board/obj/body_h7/main.elf] Error 1
```

## Root Cause

The `SafetyState` struct in `opendbc/safety/declarations.h` grew too large
for the panda firmware's MPU-protected memory region.

Commit `52bad7d6` (opendbc) added TSS3 signer state totaling ~413 bytes per
copy. The panda keeps **two** redundant copies (`safety_a` + `safety_b`) for
fault detection, so every field costs double. The linker reserves an aligned
region for both copies plus `current_copy` and `safety_redundancy_fault`,
and the MPU (`panda/board/stm32h7/llmpu.h`) protects it at runtime so only
safety code can write it. The region was 2KB; two enlarged copies no longer
fit.

## Fixes Applied

### 1. Trimmed the TSS3 state (opendbc)
`TOYOTA_TSS3_APPROVED_LEN` reduced from 8 to 4 slots. 0x08A runs at 40 Hz
(one frame / 25 ms), so 4 slots cover the full 100 ms approval timeout
window; 8 was 2x margin. This changes three array dimensions in
`declarations.h` (`toyota_tss3_approved`, `_approved_ts`, `_approved_valid`)
and the macro in `toyota.h`. Saves **132 bytes per copy / 264 bytes total**.
Fail-closed semantics: a signer round-trip exceeding 100 ms blocks the
signed frame rather than allowing an unverified one.

### 2. Bumped the MPU region 2KB -> 4KB (panda)
`board/stm32h7/stm32h7x5_flash.ld` (alignment + ASSERTs) and
`board/stm32h7/llmpu.h` (`ARM_MPU_REGION_SIZE_2KB` -> `_4KB`). ARM MPUv7
requires a naturally-aligned power-of-2 region, so 2KB -> 4KB is the only
step up (no 3KB option). DTCMRAM is 128KB, so 4KB is well within budget.

The 4KB bump is kept as a guaranteed-safe margin because the exact overflow
could not be measured without an on-device compile. The trim alone (264
bytes) is unlikely to fit two copies back under 2KB.

## Remaining Optimization (for Codex, once compiling locally)

To revert the region to 2KB, shrink `SafetyState` further and verify
`sizeof` with a local build:

1. **`toyota_tss3_stock_08a[2][28]` -> `[1][28]`** if stock-longitudinal
   passthrough only needs the most recent frame (check
   `toyota_tss3_stock_08a_match`, which currently iterates `_cnt` frames).
   Saves 28 bytes/copy.
2. **`toyota_tss3_stock_0fe[32]`** - only 7 bytes are actually read
   (indices 3,4,6,7). If the ICBM button-mirror check can key off just
   those bytes, store a packed subset. Saves up to ~25 bytes/copy.
3. **Pack the TSS3 booleans** (`_08a_active`, `_stock_pcs`,
   `_stock_0fe_valid`, `_approved_valid[4]`) into a bitfield. ~10 bytes/copy.

Target: cut ~another 60-90 bytes/copy, confirm `2*sizeof(SafetyState) +
overhead <= 2048` via the linker ASSERT, then revert the panda region to
2KB and drop the spanconstant5/panda fork dependency from `.gitmodules`.

## Files Involved
- `opendbc/safety/declarations.h` - SafetyState struct (trimmed)
- `opendbc/safety/modes/toyota.h` - TSS3 safety model + APPROVED_LEN macro
- `panda/board/stm32h7/stm32h7x5_flash.ld` - linker script / MPU region
- `panda/board/stm32h7/llmpu.h` - MPU region size constant
