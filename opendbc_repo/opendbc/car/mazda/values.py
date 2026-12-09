from dataclasses import dataclass, field
from functools import cache
from enum import Enum, IntFlag, StrEnum

from opendbc.car import Bus, CarSpecs, DbcDict, DT_CTRL, PlatformConfig, Platforms
from opendbc.car.carlog import carlog
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.structs import CarParams
from opendbc.car.docs_definitions import CarFootnote, CarHarness, CarDocs, CarParts, Column
from opendbc.car.fw_query_definitions import FwQueryConfig, Request, StdQueries
from opendbc.car.mazda.eps_model import PLATEAU_REQUEST, SLEW_COUNTS_PER_S, ceiling_lookup, flat_span, small_signal_gain
from opendbc.car.vin import Vin, is_valid_vin

Ecu = CarParams.Ecu


# Steer torque limits

class CarControllerParams:
  # The controller commands delivered torque (eps_model.py): actuators.torque x STEER_MAX is the
  # LKAS_EFFECTIVE it wants, and the carcontroller inverts the EPS's map into the 0x243 request.
  # Evidence for every constant: the Constants tables in docs/zoompilot/mazda-lateral.md.
  STEER_MAX = 1200                # delivered counts per unit torque: the scale every tune is on
  # The request envelope, mazda.h's MAZDA_EPS_HW_STEERING_LIMITS: the panda's safety tests take
  # their numbers from here.
  EPS_STEER_MAX = PLATEAU_REQUEST # the map's plateau below 40 km/h; theoretical max_steer 2047
  STEER_DELTA_UP = 10             # request increase per refresh
  STEER_DELTA_DOWN = 10           # request decrease per refresh
  # Between the map's knee and its plateau a request count moves the delivered torque a fifth to
  # a quarter as far, so a step there counts 2/7: 35 a frame inside it, which is the same 9 or so
  # delivered counts a frame as 10 gives below the knee. request_deltas() and mazda.h's
  # mazda_flat_span() are the two copies of this rule.
  STEER_DELTA_FLAT_NUM = 5        # counts added to a step ...
  STEER_DELTA_FLAT_DEN = 7        # ... per this many of its counts in that zone
  STEER_RT_DELTA = 320            # the panda's 250 ms allowance, widened by the same rule
  STEER_DRIVER_ALLOWANCE = 15     # allowed driver torque before start limiting
  STEER_DRIVER_MULTIPLIER = 15    # weight driver torque, tuned for the 2022 EPS
  STEER_DRIVER_FACTOR = 1         # from dbc
  # The EPS's own slew on delivered torque, per refresh: the command never leads what it applies.
  EPS_SLEW = SLEW_COUNTS_PER_S * DT_CTRL
  # The share of the command given up to a driver pushing against it, the same at every speed. The
  # EPS drops LKAS for 3 s once its filtered driver torque (0x240 reports it x 10/256) exceeds 768,
  # i.e. 30 counts here, against its own LKAS torque for 1.5 s; all of it is given up before that.
  STEER_OVERRIDE_BP = [STEER_DRIVER_ALLOWANCE, 27]  # opposing driver torque, counts
  STEER_OVERRIDE_V = [1., 0.]                       # fraction of the command kept
  STEER_STEP = 1  # 100 Hz
  # params.toml's tunes and the manual torque override are on upstream's STEER_MAX in request
  # counts. TUNE_STEER_MAX requested is gain x that delivered, the map's gain from 50 km/h (0.94)
  # where those single-number tunes are fitted; the speed-dep seeds carry the rest of the range.
  TUNE_STEER_MAX = 800
  TUNE_SCALE = STEER_MAX / (TUNE_STEER_MAX * small_signal_gain(100.))
  # Upstream's proportional gain is a constant ~90 delivered counts per degree of wheel error at
  # every speed. At a crawl this wheel sticks until ~450 counts and then slips at 50-70 deg/s,
  # and the EPS's slew takes 0.5-1 s to back off: the command limit-cycles. This scale on the
  # torque controller's kp ends it on the fitted plant (docs/zoompilot/mazda-lateral.md, "Crawl");
  # below 2 m/s it gives back gain, or the wheel stays stuck short of a parking-speed target.
  LOW_SPEED_KP_SCALE_LOOKUP = ([2., 3., 7.5], [0.6, 0.4, 1.])  # m/s, factor
  # The wheel-stop prediction's plant (WheelStopModel in opendbc/sunnypilot/car/lateral_tune.py),
  # fitted on the CX-5 2022 behind KSD5-3210X-C and used behind every steer-to-zero EPS: the slew
  # is the firmware's, the spring each car's own tune. docs/zoompilot/mazda-lateral.md,
  # "Stopping the wheel on target".
  WHEEL_STOP_DAMPING_LOOKUP = ([0.75, 1.6], [4.5, 2.5])  # m/s, delivered counts per deg/s of wheel rate
  WHEEL_STOP_LAG = 0.1                                   # s: the firmware answers a reversal in 12 to 40 ms; the rest is the loop
  WHEEL_STOP_SPRING_MIN = 3.5                            # delivered counts per deg: tyre scrub, what is left at a crawl
  WHEEL_STOP_SPEED_FADE = ([3., 4.5], [1., 0.])          # m/s, factor: above it the tunes' own damping does as well or better
  # The delivered ceiling by speed: the map's plateau, then the speed limit (1117 counts to 30 km/h,
  # 995 at 40, 622 from 50). controlsd sees saturation there. Legacy firmware shares the tune and
  # adds only the 45 kph floor.
  EPS_CEILING_LOOKUP = ceiling_lookup()

  ACCEL_MAX = 2.0   # m/s2
  ACCEL_MIN = -3.5  # m/s2
  # CRZ_INFO.ACCEL_CMD resolution: stock's holds sit at raw -1024 and -410, i.e. -1.0 and -0.4 m/s2.
  ACCEL_CMD_LSB = 1 / 1024  # m/s2 per count

  # Longitudinal message periods in 100 Hz control frames.
  LONG_STEP = 2        # CRZ_INFO/CRZ_CTRL at 50 Hz, matching stock
  RADAR_STEP = 10      # radar static + track frames at 10 Hz

  FSC_SETTLE_T = 1.0           # two CAM_LANEINFO frames past the camera's boot marker before the teardown may start
  STOCK_RADAR_ALIVE_T = 0.05   # a normal CRZ_INFO gap; it does not establish ownership
  STOCK_RADAR_GUARD_T = 1.27   # silence before ownership is trusted, ~12x the longest stock gap
  STOCK_RADAR_ACK_GUARD_T = 0.25  # the same once the radar acknowledged our programming request
  CAM_LANEINFO_FRESH_T = 1.5   # longer than one ~2 Hz CAM_LANEINFO period

  # The steer-to-zero EPS engaged but refusing torque (LKAS_BLOCK without TRACK_STATE) this long at
  # road speed, with torque asked for during it, is a lost steering stream: the steerFaultTemporary
  # banner. 63 h of drives: 5 such, every one a real dropout; lateral switched off never arms it.
  STEER_REFUSED_ALERT_T = 1.0
  STEER_REFUSED_ALERT_MIN_SPEED = 12. * CV.MPH_TO_MS

  # The car's lane keep back on, the EPS holds LKAS_BLOCK for ~3 s whatever it is sent.
  LKAS_REARM_T = 3.0           # no lift of the block counts before this
  LKAS_REARM_FAULT_T = 4.0     # the block it raises is not a fault for this long

  # Both PEDALS cruise bits low this many samples (100 Hz) is a main-off; mazda.h's MAZDA_MAIN_OFF_DEBOUNCE.
  MAIN_OFF_DEBOUNCE_SAMPLES = 10
  CANCEL_SETTLE_T = 0.2       # s a cancel request must hold before the first press; the car answers its own inside it

  # Relax the command after the body ECU takes ownership of the brake hold.
  ACCEL_HOLD_LATCHED = -ACCEL_CMD_LSB  # m/s2, raw -1

  # Match stock's ACCEL_CMD ceiling during a latched release pulse.
  ACCEL_RESUME_PULSE_MAX = 250 * ACCEL_CMD_LSB  # m/s2, raw 250, latched releases only

  # Match stock's one-frame relaxation and subsequent release ramp.
  ACCEL_RELEASE_BAND = -260 * ACCEL_CMD_LSB  # m/s2, raw -260, the one-frame relax target at a never-latched release
  ACCEL_RELEASE_RAMP = 25 * ACCEL_CMD_LSB * 50  # m/s3, stock's release ramp (+25 raw per 50 Hz frame)

  # Permit a bounded breakaway ramp because Mazda longitudinal control has no integrator.
  ACCEL_BREAKAWAY_MAX = 1.45  # m/s2, ceiling for the still-stopped release ramp
  ACCEL_BREAKAWAY_OVERSHOOT = 0.75  # m/s2 above the plan the still-stopped ramp may climb
  ACCEL_BREAKAWAY_RAMP = 2.5  # m/s3, the still-stopped climb once past stock's release frames

  # Positive command ceiling and build rate by speed. In town the plan already limits jerk, so the
  # build matches the 3-4 m/s3 other ports send and the ceiling only binds from 11 m/s. At highway
  # speed both follow stock MRCC (ceiling under stock's 1.05 from 14 m/s, build stock's 0.6 from
  # 20) to hold the gear. Positive commands only, so braking is never held longer than the plan asks.
  ACCEL_CEILING_BP = [11., 14., 18., 25.]  # m/s
  ACCEL_CEILING_V = [ACCEL_MAX, 0.95, 0.85, 0.65]  # m/s2
  ACCEL_BUILD_BP = [12., 16., 20.]   # m/s
  ACCEL_BUILD_V = [3.0, 0.8, 0.6]  # m/s3
  # Stock's throttle lift rate, while the plan is still >= 0; a brake request skips it.
  ACCEL_LIFT_LIMIT = -2.0  # m/s3
  # Once the DSC brakes for the cruise request the PCM holds the engine at fuel cut until the
  # command passes its release threshold, coasting accel plus ~0.3 (0.15 to 0.2 on the flat, up to
  # 0.45 in the low gears). A plan back at zero or above walks the command up to at most this,
  # at this rate, for no longer than this, until the DSC lets go.
  ACCEL_BRAKE_RELEASE_MAX = 0.45   # m/s2
  ACCEL_BRAKE_RELEASE_RAMP = 1.5   # m/s3
  ACCEL_BRAKE_RELEASE_T = 0.75     # s
  # Limit upward plan-command slew in the brake region without delaying braking response.
  ACCEL_WINDUP_LIMIT = 4.0 * DT_CTRL     # m/s2 per frame
  ACCEL_WINDDOWN_LIMIT = -10.0 * DT_CTRL  # m/s2 per frame, clips only the p99.9+ steps

  @classmethod
  def request_delta(cls, last: int, new: int) -> int:
    """The step the panda allows from one request to the next: mazda_tx_hook's rate."""
    return (cls.STEER_DELTA_UP * cls.STEER_DELTA_FLAT_DEN + cls.STEER_DELTA_FLAT_NUM * flat_span(last, new)) // cls.STEER_DELTA_FLAT_DEN

  @classmethod
  @cache  # every frame; `last` is bounded by EPS_STEER_MAX
  def request_deltas(cls, last: int) -> tuple[int, int]:
    """(up, down): the largest steps from `last` away from zero and toward it that the panda
    allows. Every smaller step in the same direction is allowed too: a step's allowance grows
    by at most 5/7 of a count per count."""
    def largest(sign: int) -> int:
      step = cls.STEER_DELTA_UP
      while cls.request_delta(last, last + sign * (step + 1)) >= step + 1:
        step += 1
      return step
    away = 1 if last >= 0 else -1
    return largest(away), largest(-away)

  def __init__(self, CP):
    # Use a sample window and margin to stay inside panda's fresher driver-torque envelope.
    self.STEER_DRIVER_SAMPLES = 10
    self.STEER_DRIVER_MARGIN = 2


@dataclass
class MazdaCarDocs(CarDocs):
  package: str = "All"
  car_parts: CarParts = field(default_factory=CarParts.common([CarHarness.mazda]))
  footnotes: list[Enum] = field(default_factory=lambda: [Footnote.COMMA_POWER_REQUIRED])
  requires_comma_power: bool = True


class Footnote(Enum):
  COMMA_POWER_REQUIRED = CarFootnote(
    "Mazda vehicles <b>require</b> comma power installation.",
    Column.MAKE, setup_note=True)


@dataclass(frozen=True, kw_only=True)
class MazdaCarSpecs(CarSpecs):
  tireStiffnessFactor: float = 0.7  # not optimized yet


@dataclass(frozen=True, kw_only=True)
class MazdaCX5_2022CarSpecs(CarSpecs):
  tireStiffnessFactor: float = 1.0


class MazdaFlags(IntFlag):
  # GEN1 platforms share CAN messages and camera hardware.
  GEN1 = 1

  # EPS firmware that steers to zero: no speed floor, the 1200-count low-speed scale, and
  # LKAS_TRACK_STATE standby semantics.
  STEER_TO_ZERO_EPS = 2
  # Every other gen1 Mazda EPS: the same hardware on firmware that keeps the 45 kph floor. Same
  # envelope and tune; the floor, the start-up hold, the refusal alert and alpha long stay with
  # steer-to-zero.
  LEGACY_FW_EPS = 4
  # Everything keyed on the measured hardware rather than on what the firmware permits.
  EPS_HW = STEER_TO_ZERO_EPS | LEGACY_FW_EPS

  # The G46L radar's dialect bit; see G46L_RADAR_FW below.
  G46L_RADAR = 8

  # Blind spot frame 0x477 present. 16 was the moving radar takeover until 2026-10: do not reuse
  # it, older logs carry it.
  HAS_BSM = 32


class MazdaSafetyFlags(IntFlag):
  LONG = 1
  # Selects the measured EPS envelope in panda safety; the interface sets it on every gen1 EPS.
  # 4 was the legacy-firmware copy of this bit until 2026-10: do not reuse it, an older car side
  # may still send it.
  EPS_HW = 2


class WMI(StrEnum):
  JAPAN_PASSENGER = "JM1"   # Japan-built passenger cars
  JAPAN_CROSSOVER = "JM3"   # Japan-built crossovers, North America
  EXPORT_CROSSOVER = "JM7"  # Japan-built crossovers, export markets; same chassis and year fields
  MEXICO_PASSENGER = "3MZ"  # Mazda de Mexico (Mazda 3)
  # Export VINs without a model-year field use the EPS-swap fallback.
  OCEANIA_EXPORT = "JM0"


@dataclass
class MazdaPlatformConfig(PlatformConfig):
  dbc_dict: DbcDict = field(default_factory=lambda: {Bus.pt: 'mazda_2017', Bus.radar: 'mazda_2017'})
  flags: int = MazdaFlags.GEN1
  wmis: set[WMI] = field(default_factory=set)
  chassis_codes: set[str] = field(default_factory=set)
  years: set[str] = field(default_factory=set)


class CAR(Platforms):
  MAZDA_CX5_KE = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda CX-5 2012-16")],
    MazdaCarSpecs(wheelbase=2.7, steerRatio=18.1),  # steer ratio from the 2022 CX-5: same rack hardware
    # This radar does not publish 0x361-0x366 tracks on bus 0.
    dbc_dict={Bus.pt: 'mazda_2017'},
    wmis={WMI.JAPAN_CROSSOVER, WMI.EXPORT_CROSSOVER}, chassis_codes={'KE'}, years={'C', 'D', 'E', 'F', 'G'},  # 2012-16
  )
  MAZDA_CX5 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda CX-5 2017-21")],
    MazdaCarSpecs(wheelbase=2.7, steerRatio=18.1),  # steer ratio from the 2022 CX-5: same rack hardware
    wmis={WMI.JAPAN_CROSSOVER, WMI.EXPORT_CROSSOVER}, chassis_codes={'KF'}, years={'H', 'J', 'K', 'L', 'M'},  # 2017-21
  )
  MAZDA_CX9 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda CX-9 2016-20")],
    MazdaCarSpecs(wheelbase=2.93, steerRatio=17.6),
    # This radar does not publish 0x361-0x366 tracks on bus 0.
    dbc_dict={Bus.pt: 'mazda_2017'},
    wmis={WMI.JAPAN_CROSSOVER, WMI.EXPORT_CROSSOVER}, chassis_codes={'TC'}, years={'G', 'H', 'J', 'K', 'L'},  # 2016-20
  )
  MAZDA_3 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda 3 2017-18")],
    MazdaCarSpecs(wheelbase=2.7, steerRatio=14.0),
    wmis={WMI.JAPAN_PASSENGER, WMI.MEXICO_PASSENGER}, chassis_codes={'BN'}, years={'H', 'J'},  # 2017-18
  )
  MAZDA_6 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda 6 2017-20")],
    MazdaCarSpecs(wheelbase=2.83, steerRatio=15.5),
    wmis={WMI.JAPAN_PASSENGER}, chassis_codes={'GL'}, years={'H', 'J', 'K', 'L', 'M'},  # 2017-21
  )
  MAZDA_CX9_2021 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda CX-9 2021-23", video="https://youtu.be/dA3duO4a0O4")],
    MazdaCarSpecs(wheelbase=2.93, steerRatio=17.6),
    # 2021-23 in North America; export markets kept the TC through 2025 (a JM7 TC S VIN attested)
    wmis={WMI.JAPAN_CROSSOVER, WMI.EXPORT_CROSSOVER}, chassis_codes={'TC'}, years={'M', 'N', 'P', 'S'},
  )
  MAZDA_CX5_2022 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda CX-5 2022-25")],
    MazdaCX5_2022CarSpecs(wheelbase=2.698, steerRatio=18.1),  # learned; factory spec 15.5
    wmis={WMI.JAPAN_CROSSOVER, WMI.EXPORT_CROSSOVER}, chassis_codes={'KF'}, years={'N', 'P', 'R', 'S', 'T'},  # 2022-26; NA 2026 is KM
  )
  MAZDA_CX8_2023 = MazdaPlatformConfig(
    [MazdaCarDocs("Mazda CX-8 2023")],
    # Three-row CX-5 derivative on the CX-9 wheelbase (chassis KG): the CX-9 specs stand in. It has no
    # VIN year field to decode, so it fingerprints by firmware alone (docs/zoompilot/mazda-fingerprinting.md).
    MAZDA_CX9_2021.specs,
  )


class LKAS_LIMITS:
  STEER_THRESHOLD = 15
  DISABLE_SPEED = 45    # kph
  ENABLE_SPEED = 52     # kph


# (latAccelFactor, friction) on params.toml's scale for a platform whose params.toml entry is
# borrowed: the CX-5 2022's own learned values, not the CX-9 2021's (docs/zoompilot/lateral-tune.md).
TORQUE_TUNES = {
  CAR.MAZDA_CX5_2022: (1.222, 0.154),
}


# Keep steer-to-zero firmware synchronized with the STEER_TO_ZERO_PLATFORMS EPS entries in fingerprints.py.
STEER_TO_ZERO_EPS_FW = {
  b'K0A1-3210X-A-00\x00\x00\x00\x00\x00\x00\x00\x00\x00',  # CX-8 2023 (Japan)
  b'KBST-3210X-A-00\x00\x00\x00\x00\x00\x00\x00\x00\x00',
  b'KSD5-3210X-C-00\x00\x00\x00\x00\x00\x00\x00\x00\x00',
}

# Platforms that ship the steer-to-zero EPS from the factory: what an unread EPS falls back to.
STEER_TO_ZERO_PLATFORMS = frozenset({CAR.MAZDA_CX5_2022, CAR.MAZDA_CX8_2023})

# The 2016.5-era radar an EPS-swapped older body can keep: no tracks on bus 0, one static frame
# (docs/zoompilot/mazda-longitudinal.md). Stored unpadded and matched with nulls stripped.
G46L_RADAR_FW = {
  b'G46L-67XA1-C',
}


class Buttons:
  NONE = 0
  SET_PLUS = 1
  SET_MINUS = 2
  RESUME = 3
  CANCEL = 4


def platform_from_vin(vin: str) -> str | None:
  """The one platform the VIN's fields identify, or None when the VIN is unknown to
  every platform or ambiguous.

  Shared by the fuzzy firmware fallback and the selected-car/VIN mismatch warning.
  """
  if not is_valid_vin(vin):
    return None

  vin_obj = Vin(vin)
  chassis_code = vin_obj.vds[0:2]
  year = vin_obj.vis[0]

  candidates = {platform for platform in CAR
                if vin_obj.wmi in platform.config.wmis and chassis_code in platform.config.chassis_codes
                and year in platform.config.years}
  return str(next(iter(candidates))) if len(candidates) == 1 else None


def match_fw_to_car_fuzzy(live_fw_versions, vin, offline_fw_versions) -> set[str]:
  # After firmware matching fails, require VIN fields to identify one chassis platform.
  platform = platform_from_vin(vin)
  if platform is not None:
    carlog.error(f"Fingerprinted {platform} by VIN")
    return {platform}

  # Only export VINs without model-year data continue to the EPS-swap fallback.
  if not is_valid_vin(vin) or Vin(vin).wmi != WMI.OCEANIA_EXPORT:
    return set()

  # Export-car swaps require a recognized EPS and an engine that identifies one platform.
  eps_fw = live_fw_versions.get((0x730, None), set())
  if not eps_fw & STEER_TO_ZERO_EPS_FW:
    return set()

  engine_fw = live_fw_versions.get((0x7e0, None), set())
  candidates = {platform for platform, ecus in offline_fw_versions.items()
                if engine_fw & set(ecus.get((Ecu.engine, 0x7e0, None), []))}
  if len(candidates) != 1:
    return set()

  carlog.error(f"Fingerprinted {next(iter(candidates))} by engine firmware behind a steer-to-zero EPS swap")
  return {str(c) for c in candidates}

FW_QUERY_CONFIG = FwQueryConfig(
  fw_version_regex=br"[A-Z0-9-]{11,16}\x00{8,13}",
  requests=[
    # TODO: check data to ensure ABS does not skip ISO-TP frames on bus 0
    Request(
      [StdQueries.MANUFACTURER_SOFTWARE_VERSION_REQUEST],
      [StdQueries.MANUFACTURER_SOFTWARE_VERSION_RESPONSE],
      bus=0,
    ),
  ],
  match_fw_to_car_fuzzy=match_fw_to_car_fuzzy,
)

DBC = CAR.create_dbc_map()
