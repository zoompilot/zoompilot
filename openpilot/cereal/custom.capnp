using Cxx = import "/include/c++.capnp";
$Cxx.namespace("cereal");

@0xb526ba661d550a59;

# custom.capnp: a home for empty structs reserved for custom forks
# These structs are guaranteed to remain reserved and empty in mainline
# cereal, so use these if you want custom events in your fork.

# DO rename the structs
# DON'T change the identifier (e.g. @0x81c2f05a394cf4af)

struct ModularAssistiveDrivingSystem {
  state @0 :ModularAssistiveDrivingSystemState;
  enabled @1 :Bool;
  active @2 :Bool;
  available @3 :Bool;

  enum ModularAssistiveDrivingSystemState {
    disabled @0;
    paused @1;
    enabled @2;
    softDisabling @3;
    overriding @4;
  }
}

struct IntelligentCruiseButtonManagement {
  state @0 :IntelligentCruiseButtonManagementState;
  sendButton @1 :SendButtonState;
  vTarget @2 :Float32;

  enum IntelligentCruiseButtonManagementState {
    inactive @0;      # No button press or default state
    preActive @1;     # Pre-active state before transitioning to increasing or decreasing
    increasing @2;    # Increasing speed
    decreasing @3;    # Decreasing speed
    holding @4;       # Holding steady speed
  }

  enum SendButtonState {
    none @0;
    increase @1;
    decrease @2;
  }
}

# Same struct as Log.RadarState.LeadData
struct LeadData {
  dRel @0 :Float32;
  yRel @1 :Float32;
  vRel @2 :Float32;
  aRel @3 :Float32;
  vLead @4 :Float32;
  dPath @6 :Float32;
  vLat @7 :Float32;
  vLeadK @8 :Float32;
  aLeadK @9 :Float32;
  fcw @10 :Bool;
  status @11 :Bool;
  aLeadTau @12 :Float32;
  modelProb @13 :Float32;
  radar @14 :Bool;
  radarTrackId @15 :Int32 = -1;

  aLeadDEPRECATED @5 :Float32;
}

struct SelfdriveStateSP @0x81c2f05a394cf4af {
  mads @0 :ModularAssistiveDrivingSystem;
  intelligentCruiseButtonManagement @1 :IntelligentCruiseButtonManagement;
  buttonsPressed @2 :UInt16;
  buttonsReleaseToggle @3 :UInt16;
  zoompilot @4 :SelfdriveStateZP;

  enum AudibleAlert {
    none @0;

    engage @1;
    disengage @2;
    refuse @3;

    warningSoft @4;
    warningImmediateSystem @5;

    prompt @6;
    promptRepeat @7;
    promptDistracted @8;

    # unused, these are reserved for upstream events so we don't collide
    reserved9 @9;
    reserved10 @10;
    warningImmediateUser @11;
    reserved12 @12;
    reserved13 @13;
    reserved14 @14;
    reserved15 @15;
    reserved16 @16;
    reserved17 @17;
    reserved18 @18;
    reserved19 @19;
    reserved20 @20;
    reserved21 @21;
    reserved22 @22;
    reserved23 @23;
    reserved24 @24;
    reserved25 @25;
    reserved26 @26;
    reserved27 @27;
    reserved28 @28;
    reserved29 @29;
    reserved30 @30;

    promptSingleLow @31;
    promptSingleHigh @32;
  }
}

struct ModelManagerSP @0xaedffd8f31e7b55d {
  activeBundle @0 :ModelBundle;
  selectedBundle @1 :ModelBundle;
  availableBundles @2 :List(ModelBundle);

  struct DownloadUri {
    uri @0 :Text;
    sha256 @1 :Text;
  }

  enum DownloadStatus {
    notDownloading @0;
    downloading @1;
    downloaded @2;
    cached @3;
    failed @4;
    verifying @5;
  }

  struct DownloadProgress {
    status @0 :DownloadStatus;
    progress @1 :Float32;
    eta @2 :UInt32;
    speed @3 :Float32;
    canceling @4 :Bool;
    resuming @5 :Bool;
  }

  struct Chunk {
    fileName @0 :Text;
    sha256 @1 :Text;
  }

  struct Artifact {
    fileName @0 :Text;
    downloadUri @1 :DownloadUri;
    downloadProgress @2 :DownloadProgress;
    chunks @3 :List(Chunk);
  }

  struct Model {
    type @0 :Type;
    artifact @1 :Artifact;  # Main artifact
    metadata @2 :Artifact;  # Metadata artifact

    enum Type {
      supercombo @0;
      navigation @1;
      vision @2;
      policy @3;
      offPolicy @4;
      onPolicy @5;
      chunked @6;
    }
  }

  enum Runner {
    snpe @0;
    tinygrad @1;
    stock @2;
  }

  struct Override {
    key @0 :Text;
    value @1 :Text;
  }

  struct ModelBundle {
    index @0 :UInt32;
    internalName @1 :Text;
    displayName @2 :Text;
    models @3 :List(Model);
    status @4 :DownloadStatus;
    generation @5 :UInt32;
    environment @6 :Text;
    runner @7 :Runner;
    is20hz @8 :Bool;
    ref @9 :Text;
    minimumSelectorVersion @10 :UInt32;
    overrides @11 :List(Override);
  }
}

struct LongitudinalPlanSP @0xf35cc4560bbf6ec2 {
  longitudinalPlanSource @1 :LongitudinalPlanSource;
  smartCruiseControl @2 :SmartCruiseControl;
  speedLimit @3 :SpeedLimit;
  vTarget @4 :Float32;
  aTarget @5 :Float32;
  events @6 :List(OnroadEventSP.Event);
  e2eAlerts @7 :E2eAlerts;
  zoompilot @8 :LongitudinalPlanZP;

  deprecated :group {
    dec @0 :DynamicExperimentalControlDEPRECATED;
  }

  struct DynamicExperimentalControlDEPRECATED {
    state @0 :DynamicExperimentalControlState;
    enabled @1 :Bool;
    active @2 :Bool;

    enum DynamicExperimentalControlState {
      acc @0;
      blended @1;
    }
  }

  struct SmartCruiseControl {
    vision @0 :Vision;
    map @1 :Map;

    struct Vision {
      state @0 :VisionState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      currentLateralAccel @3 :Float32;
      maxPredictedLateralAccel @4 :Float32;
      enabled @5 :Bool;
      active @6 :Bool;
    }

    struct Map {
      state @0 :MapState;
      vTarget @1 :Float32;
      aTarget @2 :Float32;
      enabled @3 :Bool;
      active @4 :Bool;
    }

    enum VisionState {
      disabled @0; # System disabled or inactive.
      enabled @1; # No predicted substantial turn on vision range.
      entering @2; # A substantial turn is predicted ahead, adapting speed to turn comfort levels.
      turning @3; # Actively turning. Managing acceleration to provide a roll on turn feeling.
      leaving @4; # Road ahead straightens. Start to allow positive acceleration.
      overriding @5; # System overriding with manual control.
    }

    enum MapState {
      disabled @0; # System disabled or inactive.
      enabled @1; # No predicted substantial turn on map range.
      turning @2; # Actively turning. Managing acceleration to provide a roll on turn feeling.
      overriding @3; # System overriding with manual control.
    }
  }

  struct SpeedLimit {
    resolver @0 :Resolver;
    assist @1 :Assist;

    struct Resolver {
      speedLimit @0 :Float32;
      distToSpeedLimit @1 :Float32;
      source @2 :Source;
      speedLimitOffset @3 :Float32;
      speedLimitLast @4 :Float32;
      speedLimitFinal @5 :Float32;
      speedLimitFinalLast @6 :Float32;
      speedLimitValid @7 :Bool;
      speedLimitLastValid @8 :Bool;
    }

    struct Assist {
      state @0 :AssistState;
      enabled @1 :Bool;
      active @2 :Bool;
      vTarget @3 :Float32;
      aTarget @4 :Float32;
    }

    enum Source {
      none @0;
      car @1;
      map @2;
    }

    enum AssistState {
      disabled @0;
      inactive @1; # No speed limit set or not enabled by parameter.
      preActive @2;
      pending @3; # Awaiting new speed limit.
      adapting @4; # Reducing speed to match new speed limit.
      active @5; # Cruising at speed limit.
    }
  }

  enum LongitudinalPlanSource {
    cruise @0;
    sccVision @1;
    sccMap @2;
    speedLimitAssist @3;
  }

  struct E2eAlerts {
    greenLightAlert @0 :Bool;
    leadDepartAlert @1 :Bool;
  }
}

struct OnroadEventSP @0xda96579883444c35 {
  events @0 :List(Event);
  zoompilot @1 :OnroadEventZP;

  struct Event {
    name @0 :EventName;

    # event types
    enable @1 :Bool;
    noEntry @2 :Bool;
    warning @3 :Bool;   # alerts presented only when  enabled or soft disabling
    userDisable @4 :Bool;
    softDisable @5 :Bool;
    immediateDisable @6 :Bool;
    preEnable @7 :Bool;
    permanent @8 :Bool; # alerts presented regardless of openpilot state
    overrideLateral @10 :Bool;
    overrideLongitudinal @9 :Bool;
  }

  enum EventName {
    lkasEnable @0;
    lkasDisable @1;
    manualSteeringRequired @2;
    manualLongitudinalRequired @3;
    silentLkasEnable @4;
    silentLkasDisable @5;
    silentBrakeHold @6;
    silentWrongGear @7;
    silentReverseGear @8;
    silentDoorOpen @9;
    silentSeatbeltNotLatched @10;
    silentParkBrake @11;
    controlsMismatchLateral @12;
    hyundaiRadarTracksConfirmed @13;
    experimentalModeSwitchedDEPRECATED @14;
    wrongCarModeAlertOnly @15;
    pedalPressedAlertOnly @16;
    laneTurnLeft @17;
    laneTurnRight @18;
    speedLimitPreActive @19;
    speedLimitActive @20;
    speedLimitChanged @21;
    speedLimitPending @22;
    e2eChime @23;
    laneChangeRoadEdge @24;
    bigModelReady @25;
  }
}

struct CarParamsSP @0x80ae746ee2596b11 {
  flags @0 :UInt32;        # flags for car specific quirks in sunnypilot
  safetyParam @1 : Int16;  # flags for sunnypilot's custom safety flags
  pcmCruiseSpeed @3 :Bool;
  intelligentCruiseButtonManagementAvailable @4 :Bool;
  enableGasInterceptor @5 :Bool;
  zoompilot @6 :CarParamsZP;

  neuralNetworkLateralControl @2 :NeuralNetworkLateralControl;

  struct NeuralNetworkLateralControl {
    model @0 :Model;
    fuzzyFingerprint @1 :Bool;

    struct Model {
      path @0 :Text;
      name @1 :Text;
    }
  }
}

struct CarControlSP @0xa5cd762cd951a455 {
  mads @0 :ModularAssistiveDrivingSystem;
  params @1 :List(Param);
  leadOne @2 :LeadData;
  leadTwo @3 :LeadData;
  intelligentCruiseButtonManagement @4 :IntelligentCruiseButtonManagement;
  zoompilot @5 :CarControlZP;

  struct Param {
    key @0 :Text;
    type @2 :ParamType;
    value @3 :Data;

    valueDEPRECATED @1 :Text; # The data type change may cause issues with backwards compatibility.
  }

  enum ParamType {
    string @0;
    bool @1;
    int @2;
    float @3;
    time @4;
    json @5;
    bytes @6;
  }
}

struct BackupManagerSP @0xf98d843bfd7004a3 {
  backupStatus @0 :Status;
  restoreStatus @1 :Status;
  backupProgress @2 :Float32;
  restoreProgress @3 :Float32;
  lastError @4 :Text;
  currentBackup @5 :BackupInfo;
  backupHistory @6 :List(BackupInfo);

  enum Status {
    idle @0;
    inProgress @1;
    completed @2;
    failed @3;
  }

  struct Version {
    major @0 :UInt16;
    minor @1 :UInt16;
    patch @2 :UInt16;
    build @3 :UInt16;
    branch @4 :Text;
  }

  struct MetadataEntry {
    key @0 :Text;
    value @1 :Text;
    tags @2 :List(Text);
  }

  struct BackupInfo {
    deviceId @0 :Text;
    version @1 :UInt32;
    config @2 :Text;
    isEncrypted @3 :Bool;
    createdAt @4 :Text;  # ISO timestamp
    updatedAt @5 :Text;  # ISO timestamp
    sunnypilotVersion @6 :Version;
    backupMetadata @7 :List(MetadataEntry);
  }
}

struct CarStateSP @0xb86e6369214c01c8 {
  speedLimit @0 :Float32;
  zoompilot @1 :CarStateZP;
}

struct LiveMapDataSP @0xf416ec09499d9d19 {
  speedLimitValid @0 :Bool;
  speedLimit @1 :Float32;
  speedLimitAheadValid @2 :Bool;
  speedLimitAhead @3 :Float32;
  speedLimitAheadDistance @4 :Float32;
  roadName @5 :Text;
}

struct ModelDataV2SP @0xa1680744031fdb2d {
  laneTurnDirection @0 :TurnDirection;
  leftLaneChangeEdgeBlock @1 :Bool;
  rightLaneChangeEdgeBlock @2 :Bool;
  blendfulCurvature @3 :Float32;
  blendfulTrust @4 :Float32;
  modelCurvature @5 :Float32;
  blendfulGoingAround @6 :Bool;
  blendfulLeftProb @7 :Float32;
  blendfulRightProb @8 :Float32;
  blendfulLaneWidth @9 :Float32;
  zoompilot @10 :ModelDataV2ZP;

  enum TurnDirection {
    none @0;
    turnLeft @1;
    turnRight @2;
  }
}

struct GpsLocationSP @0xcb9fd56c7057593a {
  latitude @0 :Float64;
  longitude @1 :Float64;
  speed @2 :Float32;
  bearingDeg @3 :Float32;
  horizontalAccuracy @4 :Float32;  # m
  bearingAccuracyDeg @5 :Float32;
  hasFix @6 :Bool;
  gpsOK @7 :Bool;  # a raw fix arrived in the last 2 s
  fused @8 :Bool;  # false while passing the raw fix through
}

struct CustomReserved11 @0xc2243c65e0340384 {
}

struct CustomReserved12 @0x9ccdc8676701b412 {
}

struct CustomReserved13 @0xcd96dafb67a082d0 {
}

struct CustomReserved14 @0xb057204d7deadf3f {
}

struct CustomReserved15 @0xbd443b539493bc68 {
}

struct CustomReserved16 @0xfc6241ed8877b611 {
}

struct CustomReserved17 @0xa30662f84033036c {
}

# zoompilot: the vehicle page's live readings (sunnypilot/selfdrive/car/vehicle_info), on a reserved slot like
# CustomReserved19 below. The service is customReserved18. Display only: nothing here goes back into control.
struct CustomReserved18 @0xc86a3d38d13eb3ef {
  values @0 :List(Value);

  struct Value {
    key @0 :Text;      # opendbc VehicleInfoItem.key
    value @1 :Float32; # in the item's unit
    valid @2 :Bool;    # read recently
  }
}

# zoompilot: the liveTorqueParametersSP message (torqued_ext), on the last of sunnypilot's
# reserved slots so log.capnp's Event union stays untouched. The service is customReserved19.
struct CustomReserved19 @0xa4f1eb3323f5f582 {
  version @0 :Int32;               # torqued VERSION, keys the cache restore with the cached CarParams
  speedBinCenters @1 :List(Float32);
  speedBinLatAccelFactors @2 :List(Float32);
  speedBinFrictions @3 :List(Float32);
  speedBinValid @4 :List(Bool);
  # cache-only: empty on the published message; the per-bin buckets are thousands of
  # points and only the restore path reads them (LiveTorqueParametersSP param)
  speedBinPoints @5 :List(List(List(Float32)));
  seedVersion @6 :Int32;           # speed_dependent.toml seed_version the bins were learned under; 0 before the field existed
  # cache-only, empty on the published message and in a cache from before 2026-10-21
  speedBinDecays @7 :List(Float32);  # per-bin filter decay
  speedBinLearned @8 :List(Bool);    # the bin has been fit since its last reseed, whatever its points now
  # cache-only: what speedBinPoints held until 2026-12-26, one little-endian Float32 [steer, lateral accel] array per bin.
  # As lists of lists a full cache took a quarter of a second to write. speedBinPoints is still read, never written
  speedBinPointsPacked @9 :List(Data);
}

# ---- zoompilot -----------------------------------------------------------------------------
# Fork structs. A sunnypilot struct above that zoompilot extends carries exactly one fork field,
# a `zoompilot` nest at its next ordinal, defined here; no sunnypilot enum carries a fork
# enumerant. An upstream append to such a struct then renumbers only our nest's line (logs from
# before a renumber read with zoompilot-research tools/legacy_schema). CustomReserved19 is the
# one reserved struct zoompilot fills whole.

struct SelfdriveStateZP @0xde02074862680d1d {
  # MADS enabled but held off by the car's own lane keep (switched off, or the EPS re-arming
  # after it came back on): the UI shows lateral as off rather than paused or active.
  madsLateralHeld @0 :Bool;
  # ICBM's sendButton as a sustained stream at the message's native rate: the fast walk for
  # large moves (interleaved with the wheel's own frames it registers as paced presses, never
  # as a held button). sendButton keeps the direction.
  icbmHold @1 :Bool;
  # The retired ExperimentalMode param (chill mode went 2026-11); older logs only.
  experimentalModeDEPRECATED @2 :Bool = true;
}

struct CarParamsZP @0x89825c62ea259087 {
  minimumSetSpeed @0 :Float32;  # m/s, lowest set speed the stock cruise accepts; 0 = 20 mph / 30 km/h
}

struct ModelDataV2ZP @0xb99ad9cc1f2c3736 {
  # Runtime state of an off-board accelerator (sunnypilot/jetlink_adapter). Offroad
  # progress stays in the AcceleratorProgress param; telemetry waits for a customReserved slot.
  acceleratorState @0 :AcceleratorState;

  enum AcceleratorState {
    none @0;
    joining @1;
    running @2;
    retrying @3;
    unavailable @4;
    ready @5;      # link up, engine loaded, waiting for a window to switch
  }

  # The turn the blinker asks for, timed from the model's own forecast
  # (sunnypilot/selfdrive/controls/lib/lane_turn_planner.py). Logged whether or not Lane Turn
  # Desire is on, and not yet what DesireHelper sends: laneTurnDirection is.
  laneTurn @1 :LaneTurnPlan;

  struct LaneTurnPlan {
    state @0 :State;
    direction @1 :ModelDataV2SP.TurnDirection;  # the blinker's side unless state is off
    trigger @2 :Trigger;                        # what fired it
    turnProb @3 :Float32;        # the model's forecast of a turn to the blinker's side, 2 s ahead
    laneChangeProb @4 :Float32;  # and of a lane change to that side
    headingDeg @5 :Float32;      # heading gained toward the turn since arming
    overridden @6 :Bool;         # Lane Turn Desire on and the driver's torque turned this side down (lane_turn_guard.py)

    enum State {
      off @0;
      armed @1;  # blinker on under the speed setting: nothing sent
      fired @2;  # the pulse goes to the model
      done @3;   # the turn is made: nothing more until the blinker goes off
    }

    enum Trigger {
      none @0;
      forecast @1;  # the model sees the turn coming
      waiting @2;   # stopped or creeping with no queue ahead
    }
  }
}

# zoompilot's own onroad events, raised and logged by selfdrived beside sunnypilot's
# (onroadEventsSP.zoompilot.events). Event has OnroadEventSP.Event's fields.
struct OnroadEventZP @0xeff60a9f4d5cb12f {
  events @0 :List(Event);

  struct Event {
    name @0 :EventName;

    # event types
    enable @1 :Bool;
    noEntry @2 :Bool;
    warning @3 :Bool;   # alerts presented only when  enabled or soft disabling
    userDisable @4 :Bool;
    softDisable @5 :Bool;
    immediateDisable @6 :Bool;
    preEnable @7 :Bool;
    permanent @8 :Bool; # alerts presented regardless of openpilot state
    overrideLateral @10 :Bool;
    overrideLongitudinal @9 :Bool;
  }

  enum EventName {
    controlsMismatchLateralWarning @0;
    silentPedalPressed @1;
    stockEcuNotReady @2;
    stockEcuInitializing @3;
    stockEcuReady @4;
    bigModelAvailable @5;
    bigModelLinkLost @6;
    stockLkasOff @7;
    longitudinalEnableChime @8;
    longitudinalDisableChime @9;
    stockLkasArming @10;
    stockCruiseFailed @11;
    speedAssistSwitched @12;
    angleEpsRestartRequired @13;
    angleEpsTracking @14;
    angleEpsNotSteering @15;
    angleEpsStateFault @16;
    angleEpsBuildOld @17;
    angleEpsBuildNew @18;
    angleEpsCalUnknown @19;
    angleEpsCalInvalid @20;
    angleEpsProtocol @21;
    angleEpsFlashLocked @22;
    angleEpsAtLimit @23;
    raceReadReady @24;
    raceOff @25;
    raceLost @26;
    angleEpsLawSuspect @27;
    angleEpsLawSuspectHeld @28;
    angleEpsLawSuspectHolding @29;
    angleEpsLawSuspectRestart @30;
    angleEpsUnaskedTorque @31;
    angleEpsUnaskedTorqueRestart @32;
    angleEpsAngleModeOff @33;   # retired 2026-12-28, older logs only
    angleEpsEnded @34;
    angleEpsEndedRestart @35;
  }
}

struct CarStateZP @0xc879af11c43cb400 {
  cruiseSession @0 :CruiseSession;
  # The stock ECU transition contract (opendbc/sunnypilot/car/stock_ecu.py), written by card
  # at carState rate: the driver's view of the ECU openpilot stands in for. ready is the
  # vehicle's own silence guard, never a session acknowledgement.
  stockEcu @1 :StockEcuState;
  # The wheel's "farther" distance button, level. Upstream's one gapAdjustCruise button type
  # cycles the personality one way; selfdrived steps it the other way on this release.
  distanceFarther @2 :Bool;
  # The car's own lane keep is back on after the driver switched it off, and the EPS has not
  # applied torque since. MADS keeps the driver told lateral is disabled until it does.
  lkasArming @3 :Bool;
  # Whether ICBM drives the set speed this frame, decided by card alone (icbm_latch.py); every
  # other process reads it here instead of CarParamsSP.pcmCruiseSpeed. unset is a log from
  # before the field: readers fall back to that boot flag.
  icbmActivation @4 :IcbmActivation;
  # An EPS that steers by angle behind a mode handshake (the Mazda angle EPS, opendbc
  # car/mazda/angle.py), on the brands whose carstate has one. Default on every other car.
  angleEps @5 :AngleEps;

  struct AngleEps {
    # why the car side is not sending a steering angle while lateral is active (the controller's
    # AngleSender.cause): none while steering or while lateral is inactive; in between it holds
    # the reason the last DRIVE ended until DRIVE resumes
    cause @0 :Cause;
    # the EPS's own reason code from its latest feedback frame (the EPS protocol's REASON),
    # raw, so codes added by a later EPS revision are logged before this side names them
    epsReason @1 :UInt8;
    # the EPS has been at its torque limit for about 0.3 s (0x6B3 AT_LIMIT, layout 5; was the always-0 AUTH_CLIP)
    atLimit @2 :Bool;
    # why DRIVE would not be available on the feedback's side alone (AngleFeedback.cause),
    # whether lateral is active or not: cause goes to none as soon as a steer fault drops
    # latActive, this one stays (noTelemetry while the EPS is in its stock mode)
    feedbackCause @3 :Cause;
    # the car side's steerFaultTemporary from the angle path rests only on a cause the EPS clears by
    # itself (opendbc CarState.angle_fault_self_clearing: a call gap or a state fault, under 5 s):
    # the only angle fault the silent banner may carry
    faultSelfClearing @4 :Bool;
    # the EPS's engage-seed count (page LAW's SEEDS, low byte, AngleFeedback.seeds); 0 until the
    # first LAW page of the drive
    seeds @5 :UInt8;
    # the steering delay of the EPS firmware the IDENT page names (opendbc
    # AngleFeedback.steer_actuator_delay), s; 0 while unknown: before the first IDENT page, on a
    # firmware this side refuses or has no number for, after a permanent fault. lagd starts from it
    # in place of CarParams.steerActuatorDelay, the longest of them, and keys its cache on the firmware
    steerActuatorDelay @6 :Float32;
    # that firmware: the BUILD and CAL_ID of the latest IDENT page whose pair this side accepts, 0
    # until the first one
    firmwareBuild @7 :UInt8;
    firmwareCalId @8 :UInt16;
    # The EPS's latest 0x6B3 flags and pages (opendbc angle.py decode_slow), for logs (zoomlink's lateral feature):
    # D_SAT and STOCK_CLIP, the EPS's own clips; TGT_CLAMP, the target it was sent clamped; LAW's AUTH; MOTOR's
    # demand (EPS native units and sign), HANDS (3 while latched), ASSIST (the driver helping in the direction of
    # travel) and DRV_OPPOSE (counter-torque). Untouched (zero) before the first frame of each.
    dSat @9 :Bool;
    stockClip @10 :Bool;
    targetClamp @11 :Bool;
    authority @12 :UInt8;
    motor @13 :Int16;
    hands @14 :UInt8;
    driverAssist @15 :Bool;
    driverOppose @16 :Bool;
    # The THETA trim the EPS learned (0x6B3 page TRIM; opendbc AngleFeedback.trim_deg), deg, sign of 0x082:
    # 0x082 minus the EPS's raw angle, at most 1 deg either way; 0 before the first TRIM page of the ignition. Learn: that
    # page came from a learning tick (>= 20 km/h, AngleFeedback.trim_learn), false once it is older than two of its periods.
    thetaTrim @17 :Float32;
    thetaTrimLearn @18 :Bool;
    # The EPS's measurement pages (opendbc AngleFeedback, measurement pages on page TRIM's slot, SET 11-14), raw as
    # sent, latest value of each, for logs (zoomlink's angle report). hasMeasurement: at least one measurement page this
    # ignition; until then the others are untouched (zero). coarseOffset: the coarse latch's offset (M_OFFSET, 1/16 deg,
    # motor sign: M_REL minus it is the coarse-only absolute angle). coarseConf: its confidence word (ABS_OK_W).
    # lagSample: SAS minus the coarse angle on the page's own tick, 1/16 deg, saturated at +-127, -128 while the SAS was
    # invalid (and before the first sample). absOkB / fineBad: the flag bytes the lag pages carry (ABS_OK_B on LAG_A,
    # FINE_BAD on LAG_F). passTimer: the cave's pass timer (SET 15, EPS rc4 on), TCNT_1 counts of 0.8 us from the main
    # tick's start to the page's build (a 4 ms tick is 5000), 0 before the first such page. An EPS may send it alone: hasMeasurement
    # stays false then.
    hasMeasurement @19 :Bool;
    coarseOffset @20 :Int16;
    coarseConf @21 :UInt16;
    lagSample @22 :Int8;
    absOkB @23 :UInt8;
    fineBad @24 :UInt8;
    passTimer @25 :UInt16;
    # The largest pass timer this ignition (AngleFeedback.pass_timer_max, counts as passTimer; D05 M10), 0 before the first.
    passTimerMax @26 :UInt16;
    # EPS build 0x16 (V6; opendbc AngleFeedback.limit and angle_v6.LimitWatch), for logs only (zoomlink's angle report):
    # nothing on the car side acts on any of it. hasLimit: at least one LIMIT page (0x6B3 page 6, on the TRIM slot's
    # sub-pages 3 and 5) this ignition; until then the four after it are untouched (zero). limitSetId: the assist set the EPS
    # decoded; limitEnvK: its envelope gain env_k (sent >> 2, so 273 reads 272; 0 envelope off); limitFlags: the page's byte 6
    # as sent (bit 0 RAISED, 1 C6_OK, 2 ZONE, 3 TWIN, 5:4 REL_X, 6 RATE). limitPages: LIMIT pages this ignition; zonePages,
    # twinPages, ratePages: those with each flag; flagPagesHandsOff: those with any of the three while no hand was on the wheel.
    hasLimit @27 :Bool;
    limitSetId @28 :UInt8;
    limitEnvK @29 :UInt16;
    limitFlags @30 :UInt8;
    limitPages @31 :UInt32;
    zonePages @32 :UInt32;
    twinPages @33 :UInt32;
    ratePages @34 :UInt32;
    flagPagesHandsOff @35 :UInt32;
    # The ceiling (u, the EPS table's unit) and slew (0x241 counts/s) a V6 image applies at the SPEED page's speed, from its
    # CAL_ID's D03 rows and RAISED (angle_v6.applied_limit, applied_slew); 0 while unknown (no SPEED page, not a V6 image).
    appliedLimit @36 :UInt16;
    appliedSlew @37 :UInt16;
    # The EPS's speed (SPEED page SPD_USED) minus carState vEgoRaw, km/h, at the latest SPEED page, and the largest |value| this
    # ignition: a cross-check, any build; hasSpeedCheck false (both zero) before the first SPEED page.
    hasSpeedCheck @38 :Bool;
    epsSpeedDiff @39 :Float32;
    epsSpeedDiffMax @40 :Float32;
    # The wheel rate (0x082 over 50 ms) while the EPS steers, against 1.5 x rate_row(v) + 5 deg/s (D02 section 5): excursions
    # above it this ignition, those with no hand on the wheel, and the largest rate as a share of that line (1.0 = on it).
    wheelRateExcursions @41 :UInt32;
    wheelRateExcursionsHandsOff @42 :UInt32;
    wheelRateRatioMax @43 :Float32;
    # 0x241's applied command against the ceiling, frame by frame (D11 H2): frames whose step (LKAS_EFFECTIVE / 4) is beyond
    # the applied limit as the EPS quantizes it ((L + 1) x 5912 >> 15), at the lower of the last two SPEED pages' speeds,
    # while the EPS steers and in the 0.9 s release tail; and the largest excess in raw steps. V6 images only.
    ceilingOverFrames @44 :UInt32;
    ceilingOverMax @45 :Int16;
    # The wheel-rate excursions above D02 section 10's stop line, 1.5 x rate_row(v) with no offset, with no hand on the wheel
    # (D11 H3); same window and excursion logic as wheelRateExcursions.
    wheelRateStopExcursionsHandsOff @46 :UInt32;
    # EPS build 0x16: the EPS said that its own steering law is suspect while it goes on steering (0x6B3 page SPEED, LAW_SUSPECT;
    # opendbc AngleFeedback.law_suspect). lawFault: it ended steering on its own tracking check (TRACK_FAULT). Both stay for the
    # rest of the drive, and either refuses a new engagement and keeps steering off once it has ended by itself at a stop. lawWarning: what the driver gets while openpilot steers
    # (angle_v6.LawWatch): takeControl with the sound, takeControlHeld without it while he holds against the law, holding the
    # calm text because he already was when it came.
    lawSuspect @47 :Bool;
    lawFault @48 :Bool;
    lawWarning @49 :LawWarning;
    # any build: 0x241 shows steering torque though for 0.9 s nobody asked for any, neither openpilot nor the car's own lane keeping (opendbc
    # unasked_torque.py). Until it is gone; Seen: for the rest of the drive, and refuses a new engagement.
    unaskedTorque @50 :Bool;
    unaskedTorqueSeen @51 :Bool;

    enum LawWarning {
      off @0;
      takeControl @1;
      takeControlHeld @2;
      holding @3;
    }

    # opendbc angle.Cause, mapped by name (card_ext.py); a cause this schema does not name yet
    # (a later EPS revision) is logged as other; the EPS's own code is in epsReason either way
    enum Cause {
      none @0;
      noTelemetry @1;
      build @2;
      epsFault @3;
      angleInvalid @4;
      speedInvalid @5;
      speedUnknown @6;
      speedMismatch @7;
      refPending @8;
      refCheck @9;
      targetClamp @10;
      pandaRefused @11;
      notRunning @12;
      other @13;
      callGap @14;
      stateFault @15;
      calUnknown @16;
      tracking @17;
      buildOld @18;
      buildNew @19;
      calInvalid @20;
      protocol @21;
      plausibility @22;
      yawCheck @23;
      senderCheck @24;
      # why the EPS handed steering back (page TRIM / MOTOR flags)
      authLost @25;
      motorMode @26;
      service @27;
      setInvalid @28;
      angleModeOff @29;   # retired 2026-12-28 (V6 with "steer by angle" off steers by torque again), older logs only
    }
  }

  # The stock cruise's own distance setting in dash bars (1 closest), where it follows the wheel's
  # distance buttons itself while openpilot drives (Mazda's live radar under the radar race); 0
  # where it does not, or while it shows none. selfdrived sets the personality from it.
  stockGapBars @6 :UInt8;
  # The PCM's coast line on a car whose carstate models it (Mazda under the radar race, opendbc
  # car/mazda/coast.py). Logged only: nothing reads it on the car yet. Default on every other car.
  coastModel @7 :CoastModel;
  # The radar race's wait for the panda to measure where the PCM reads the radar's frame (race_read.py):
  # waiting on a car with no earlier drive's read to race on, measured from the frame that wait ends by
  # measuring. While waiting, stockEcu carries what the driver has to do; this says why, for the wording.
  # linking: an earlier drive's read is there and only the panda's first word is not, which takes up to a second.
  raceRead @8 :RaceRead;
  # Why the radar race's monitor (Mazda carstate update_race) says the race is lost, while it does: the PCM's
  # radar-cruise inhibit, its echo showing the radar's command, or a frozen echo. none otherwise and on other cars.
  raceLost @9 :RaceLost;
  # The car's own front camera, on the brands whose carstate reads it (Mazda 0x440, opendbc CAM_LANEINFO), from its
  # latest frame and logged only (zoomlink's lateral report). cameraFaultClass: 0 none, 1 a vehicle or EPS frame fault
  # (follows the EPS's LKAS_FAULT), 2 a passing condition, 3 sun, glare or fog, 4 internal, 5 blocked, dark, blurred or
  # out of focus, 7 any other.
  # cameraViewMonitor: the camera's view monitor has tripped, which class 5 follows. Both 0 on every other car.
  cameraFaultClass @10 :UInt8;
  cameraViewMonitor @11 :Bool;
  # The car has reported key-off (Mazda: 0x9E left the run state). Nothing raised from then until the device is
  # offroad is a fault: selfdrived drops it.
  keyOff @12 :Bool;

  struct CoastModel {
    # a known gear: the line below means something
    valid @0 :Bool;
    # coasting accel in this gear on a level road, before the low-speed fade and the filter, m/s2
    coastFlat @1 :Float32;
    # the PCM's disturbance term as modelled: the accelerometer less the wheel accel, low-passed and
    # held through braking and shifts; subtracted from the coast (positive uphill), m/s2
    grade @2 :Float32;
    # the accel the car makes coasting on this road: the line, m/s2
    coast @3 :Float32;
    # the cruise request under which the PCM asks the DSC to brake (coast less 0.15), m/s2
    brakeLine @4 :Float32;
    gear @5 :UInt8;
    fuelCut @6 :Bool;
    observerFrozen @7 :Bool;
  }

  enum IcbmActivation {
    unset @0;
    passive @1;
    active @2;
  }

  enum RaceRead {
    none @0;
    waiting @1;
    measured @2;
    linking @3;
  }

  enum RaceLost {
    none @0;
    inhibit @1;
    radarTaken @2;
    frozen @3;
  }

  enum StockEcuState {
    notNeeded @0;
    starting @1;
    parkToTakeOver @2;
    stockCruiseOn @3;
    ready @4;
    restoring @5;
    restored @6;
    failed @7;
    handedBack @8;
  }

  # The card-side cruise arbiter's session, published at carState rate. On non-pcm
  # cars this is the authoritative SLA session: plannerd mirrors it into
  # longitudinalPlanSP.speedLimit.assist for the UI, and the ICBM servo freezes while
  # a confirm prompt is pending. announceCounter lets 20 Hz consumers see 100 Hz
  # alert-worthy transitions without sampling loss.
  struct CruiseSession {
    state @0 :LongitudinalPlanSP.SpeedLimit.AssistState;
    # plan cap in m/s: the session target while active, the frozen hold while
    # prompting, V_CRUISE_UNSET (255) otherwise
    vCap @1 :Float32;
    lastIntent @2 :CruiseIntent;
    announceCounter @3 :UInt32;     # bumps when an activation must raise the alert

    enum CruiseIntent {
      none @0;
      increment @1;
      decrement @2;
      confirm @3;
      decline @4;
      dismiss @5;
    }
  }
}

struct CarControlZP @0xaadf9bc39b7bd41e {
  laneChangeSmoothing @0 :LaneChangeSmoothing;
  icbmHold @1 :Bool;  # SelfdriveStateZP.icbmHold, for the car's button sender
  planAccel @2 :Float32;  # longitudinalPlan.aTarget, for a car that keeps commanding while the driver's gas overrides

  struct LaneChangeSmoothing {
    jerkFactor @0 :Float32;
  }
}

struct LongitudinalPlanZP @0xc3b0556e1118c2db {
  e2eSetSpeed @0 :E2ESetSpeed;
  leadForecast @1 :LeadForecast;
  e2eLeadGap @2 :E2ELeadGap;  # retired 2026-10-27, folded into e2eSetSpeed; older logs only
  # lowest planned speed on the model horizon, m/s (smart cruise control vision); 0 = no
  # lookahead (feature off, long disabled, or no model), 255 caps "nothing binding ahead"
  sccVAheadMin @3 :Float32;
  # stock_gap: the follow time handed to the solver from the stock cruise's distance setting, s (0 = the
  # personality's), and the m of STOP_DISTANCE given back behind leads radar and camera agree on
  stockGapTFollow @4 :Float32;
  stockGapRoom @5 :Float32;
  # radar_stop: the m under STOP_DISTANCE leadOne has earned
  radarStopRoom @6 :Float32;
  rollIn @7 :RollIn;

  # roll_in: the lead MPC as the floor under the model's request for the last metres behind a stopped lead
  struct RollIn {
    authority @0 :Float32;  # 0..1; what it would take while roll_in.ENGAGED is off
    release @1 :Release;    # why the model has the stop back
    planGap @2 :Float32;    # m between the lead and where the model's plan stops, 0 = not rolling in

    enum Release {
      none @0;
      modelBrake @1;   # the model's acceleration fell in a step
      stopPoint @2;    # the model's planned stop pulled back from the lead
      standstill @3;   # the car is down to a standstill
    }
  }

  stopSign @8 :StopSign;  # @4 on SSA builds before the 2026-12-24 develop merge

  # Stop Sign Assist (StopSignAssist toggle): a full stop where the model plans a rolling one
  struct StopSign {
    enabled @0 :Bool;       # toggle on and the car has openpilot longitudinal (engaged or not)
    state @1 :UInt8;        # 0 idle, 1 tracking a remembered stop, 2 holding at the line, 3 cooldown
    active @2 :Bool;        # tracking or holding
    dipVisible @3 :Bool;    # the model's plan shows a stop-like dip this frame
    distance @4 :Float32;   # m left to the remembered stop point (0 when not active)
    aTarget @5 :Float32;    # m/s^2 this feature asks for (0 when it asks for nothing)
    shouldStop @6 :Bool;
    kind @7 :UInt8;         # 0 stop sign (rolling stop, remembered), 1 red light (full stop, let go when it plans to go)
    softening @8 :Bool;     # the model's own braking may be eased toward this stop's curve this frame
    softenLocked @9 :Bool;  # the model braked for something other than this stop: no easing for the rest of it
  }

  # Experimental mode's follow-distance assist, retired 2026-10-27 (Set Speed Assist lifts toward the
  # lead MPC too): what it added to the model's acceleration behind a lead and, when nothing, why.
  struct E2ELeadGap {
    authority @0 :Float32;     # 0..1, rate-limited
    gain @1 :Float32;          # 0..1 from the model's own acceleration
    weight @2 :Float32;        # 0..1 from the gap excess and ego speed
    gapExcess @3 :Float32;     # m beyond long_mpc's gap for this personality
    boost @4 :Float32;         # m/s^2 added to the model's acceleration
    inhibit @5 :Inhibit;

    enum Inhibit {
      disabled @0;      # the ExperimentalModeLeadGap toggle is off (and logs from before it)
      none @1;
      inactive @2;      # not e2e, or long control reset
      decActive @3;     # retired 2026-10, older logs only
      invalid @4;
      hold @5;          # a trip cleared less than the hold time ago
      fcw @6;
      hardBrake @7;
      forceDecel @8;
      stop @9;
      driver @10;       # gas or brake pressed
      modelBraking @11;
      planSlowing @12;
      lateral @13;
      coast @14;        # allow_throttle false
      laneChange @15;
      lowSpeed @16;
      noLead @17;
      leadUncertain @18;
      leadSlow @19;
      leadBraking @20;  # braking now, or its forecast slows
      leadChanged @21;  # the lead jumped: cut-in, swap, new car
    }
  }

  # The model's lead forecast as the long MPC obstacle: how much of each lead the MPC took from the
  # forecast, and the trajectory it got. Not written since 2026-12-02 (upstream's model lead fusion,
  # openpilot#39445, replaced it); kept for older logs.
  struct LeadForecast {
    leadOne @0 :Lead;
    leadTwo @1 :Lead;

    struct Lead {
      weight @0 :Float32;      # 0 upstream extrapolation .. 1 forecast, rate-limited
      inhibit @1 :Inhibit;
      x @2 :List(Float32);     # m, the MPC's lead position at its T_IDXS
      v @3 :List(Float32);     # m/s
    }

    enum Inhibit {
      disabled @0;      # the LeadForecast toggle is off (and logs from before it)
      none @1;
      noLead @2;
      radar @3;         # a radar track with LeadForecastRadar off: keeps upstream's extrapolation
      invalid @4;
      mismatch @5;      # radarState's lead is not the model's lead (radar: off the track's range or speed)
    }
  }

  # Experimental mode's Set Speed Assist (sunnypilot/selfdrive/controls/lib/e2e_set_speed):
  # what it added to the model's acceleration and, when nothing, why.
  struct E2ESetSpeed {
    authority @0 :Float32;     # retired 2026-10-27; 1, or 0 while a hazard held the boost off
    gain @1 :Float32;          # 0..1 from the model's own acceleration and throttle probability, and speed
    floor @2 :Float32;         # m/s^2 the lift pulls toward: chill's answer, min(lead MPC, cruise)
    boost @3 :Float32;         # m/s^2 added to the model's acceleration, never negative since 2026-10-27
    inhibit @4 :Inhibit;
    bound @5 :Float32;         # retired 2026-10-27; m/s^2 the speed envelope allowed
    added @6 :Float32;         # retired 2026-10-27; m/s the envelope had put on the car
    fade @7 :Float32;          # 0..1 from the bend ahead at the current speed
    planFade @8 :Float32;      # 0..1 from the slowdown the plan or a closing lead sets over 10 s; caps gain
    launch @9 :Float32;        # 0..1: a radar lead is driving off, the lift is let in under walking pace; 0 from 8 m/s up

    enum Inhibit {
      disabled @0;      # the ExperimentalModeSetSpeed toggle is off (and logs from before it)
      none @1;
      inactive @2;      # not e2e, or long control reset
      decActive @3;     # retired 2026-10, older logs only
      invalid @4;
      hold @5;          # retired 2026-10-27, older logs only
      fcw @6;           # retired 2026-10-27, older logs only
      hardBrake @7;     # retired 2026-10-27, older logs only
      forceDecel @8;    # retired 2026-10-27, older logs only
      stop @9;          # retired 2026-10, older logs only (the envelope covers stops)
      lead @10;         # retired 2026-10-27, older logs only
      driver @11;       # retired 2026-10-27, older logs only
      modelBraking @12; # retired 2026-10-27, older logs only
      planSlowing @13;  # retired 2026-10-27, older logs only
      lateral @14;      # retired 2026-10, older logs only
      coast @15;        # retired 2026-10, older logs only
      laneChange @16;
      lowSpeed @17;     # retired 2026-10, older logs only
    }
  }
}
