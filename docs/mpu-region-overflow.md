# MPU Region Overflow — Build Failure on body_h7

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

The commit `52bad7d6` (opendbc) added TSS3 signer state fields totaling ~400
bytes per copy:

```c
// Biggest offenders in SafetyState:
uint8_t toyota_tss3_approved[8][28];       // 224 bytes (8 ring-buffer slots)
uint8_t toyota_tss3_stock_08a[2][28];      // 56 bytes
uint8_t toyota_tss3_stock_0fe[32];         // 32 bytes
uint8_t toyota_tss3_request[28];           // 28 bytes
// + 11 more fields (timestamps, booleans, indices): ~60 bytes
// Total new state: ~400 bytes
```

The panda linker script (`panda/board/stm32h7/stm32h7x5_flash.ld`) reserves
an aligned region for two redundant copies of `SafetyState` (`safety_a` +
`safety_b`), plus `current_copy` and `safety_redundancy_fault`. The MPU
(`panda/board/stm32h7/llmpu.h`) protects this region at runtime so only
safety code can write it.

The region was 2KB (2048 bytes). With two copies of the enlarged struct,
the total exceeded 2048 bytes.

## Quick Fix Applied (this commit)

Bumped the MPU region from 2KB to 4KB in two files in `panda/`:

1. **`board/stm32h7/stm32h7x5_flash.ld`**: Changed all `2048` references
   in the safety region to `4096` (alignment, ASSERT size check, boundary
   checks for each symbol).

2. **`board/stm32h7/llmpu.h`**: Changed `ARM_MPU_REGION_SIZE_2KB` to
   `ARM_MPU_REGION_SIZE_4KB` in `mpu_safety_rasr()`.

DTCMRAM is 128KB, so 4KB is well within budget. This is a correct fix
but it papers over the size growth.

## Proper Long-Term Fix (for Codex)

The TSS3 state should be shrunk to fit back in 2KB (or close to it).
Options, in order of impact:

1. **Reduce `toyota_tss3_approved` ring buffer from 8 to 2 slots.**
   The oracle signer produces one approved payload per control cycle.
   8 slots was chosen for buffering but 2 (double-buffer) is sufficient
   for the panda's check-and-forward flow. Saves **168 bytes**.

2. **Reduce `toyota_tss3_stock_08a` from 2×28 to 1×28.**
   The stock 0x08A capture only needs the most recent frame for
   passthrough validation. Saves **28 bytes**.

3. **Drop `toyota_tss3_stock_0fe[32]`** if 0xFE monitoring can be
   done in the Python layer instead of in the safety model. Saves
   **32 bytes**.

4. **Pack booleans into a bitfield.** The 5+ boolean fields
   (`toyota_tss3_08a_active`, `toyota_tss3_stock_pcs`,
   `toyota_tss3_approved_valid[8]`, `toyota_tss3_stock_0fe_valid`)
   could be packed into a single `uint16_t`. Saves **~12 bytes**.

Combined, options 1-3 save ~228 bytes, bringing the struct back
under the 2KB limit and allowing the MPU region to be reverted to 2KB.

## Files Involved

- `opendbc/safety/declarations.h` — SafetyState struct definition
- `panda/board/stm32h7/stm32h7x5_flash.ld` — linker script with MPU region
- `panda/board/stm32h7/llmpu.h` — MPU configuration (region size constant)
- `opendbc/safety/modes/toyota.h` — Toyota safety model (uses the TSS3 fields)

## Why This Matters

Every field added to `SafetyState` costs **double** in the MPU region
because the panda maintains two redundant copies (`safety_a`, `safety_b`)
for fault detection. The body_h7 build includes all safety models even
though it only uses the body safety model — the struct is shared.
