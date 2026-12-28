zoompilot 1.0
=============
* openpilot 1.0 and later fixes, and sunnypilot of 2026-12-27. Updating installs a new AGNOS.
* Mazda longitudinal is now the default
  * New installs on CX-5 2022+, CX-8, CX-9 2021+, and Mazda 3 and 6 with a 2022+ EPS. No alpha toggle needed.
  * Already installed? Your setting is kept. On stock MRCC, turn off Use Mazda Cruise to try it. On alpha longitudinal, set radar to active.
  * Uses the new Radar Active, so radar and emergency braking (AEB) stay on. AEB is not validated: don't count on it.
  * If Radar Active keeps faulting on your car, it switches to Radar Disabled, which has no radar AEB.
  * Ready the moment the car starts.
  * Four following distances on the dash's distance bars, tuned to match stock MRCC.
  * Smoother gas and braking, and smoother into and out of Auto Hold.
* Mazda angle steering EPS firmware (experimental, optional)
  * Back up, flash and restore the EPS from Developer settings.
  * V6 for every Mazda with the same EPS: up to 39% more steering torque, mostly 30 to 50 mph.
  * Only V6 steers by angle now. On an older version, update it to V6 from any release. Until then it steers by torque.
  * Steer by angle off steers V6 by torque, at stock torque, with the torque settings.
  * Restore stock before you uninstall or switch forks.
* Mazda fixes
  * The TJA button no longer sets off a front camera malfunction.
  * Fixed a steering fault at startup.
* Slow for Curves no longer brakes for a turn you signal, or right after it.
* Lane turn desire: fewer turns started too early, and steering against one stops it right away.
* Smoked Cheddar is the new default driving model, and it is built in. Updating switches you to it once; you can pick another after.
* Springbock is the default big model on a chestnut, and a chestnut fault that gave wrong model results is fixed.
* New Wi-Fi manager from comma, which scans for networks by itself.
  * Your saved networks are kept. Enterprise Wi-Fi and static IP addresses are no longer supported.
* New Cloud menu
  * Send a Drive: securely send me a drive's logs directly from comma (no video, but they include your VIN and where you drove).
  * Shows a Support Name to give on Discord when you ask for help.
  * zoompilot now reports your version, comma's IDs and car fingerprint to me (no VIN).
  * It also reports drive stats: turns with the blinker on, and on Mazda steering, Radar Active and faults (no video or location).
* New Vehicle page in settings: live values from your car, such as tire pressures, temperatures and gear. What shows depends on the car.
* Menus on the comma 3X run at 60 fps.
* New logo on the boot screen.
* On Mazda, the device goes offroad as soon as you turn the car off.
* jetlink: faster and more reliable model downloads, which keep going while you drive.
* Fixed video freezing for a whole drive.
* Fixed a crash when changing the speed limit source.

zoompilot v2026.12.24
=====================
* Mazda longitudinal is now the default
  * New installs on CX-5 2022+, CX-8, CX-9 2021+, and Mazda 3 and 6 with a 2022+ EPS. No alpha toggle needed.
  * Already installed? Your setting is kept. Turn off Use Mazda Cruise to try it, or turn it on for stock MRCC.
  * Uses Radar Active, so radar and emergency braking (AEB) stay on. AEB is still not validated.
  * If Radar Active keeps faulting on your car, it switches to Radar Disabled, which has no radar AEB.
  * Fewer cruise faults, and Radar Active works on the 2.2 diesel again.
  * Lead car icon on the dash no longer flickers.
* Mazda angle steering EPS firmware (experimental)
  * Flashes angle EPS V6 on the US CX-5: up to 39% more steering torque, mostly 30 to 50 mph. Needs V5.2 first.
  * Other Mazdas stay on V5.2.
  * New EPS firmware page, with faster flashing and restore.
  * Warns you to hold the wheel if the EPS stops steering.
* Mazda angle mode: less drift in highway curves on CX-9, CX-8 and Mazda 3.
* Mazda: fixed a steering fault at startup.
* Lane turn desire: turns in too early less often with a big model.

zoompilot v2026.12.20
=====================
* Mazda angle mode (experimental): less drift in highway curves (refit steer ratio).
* Slow for Curves no longer brakes for a turn you signal, or right after it.
* Lane turn desire
  * No longer plans a second turn mid-turn.
  * Steer against a turn planned too early to stop it.
* Cloud: drive reports include lane turns, to build a replacement for sunnypilot's lane turn desire.

zoompilot v2026.12.19
=====================
* Mazda alpha longitudinal, Radar Active
  * Fewer cruise faults, including the radar dropping cruise on PW67 PCMs.
  * Tapping the gas at a stop no longer creeps toward the car ahead. It brakes right away.
  * A stopped car stays stopped if openpilot disengages while the radar is still in ACC.
  * One bus error no longer pauses Radar Active.
  * Radar Active verified on PYKB PCMs.
  * Radar Active calibrates fresh every drive on SHBT, SH07 and SH08 PCMs (2.2 diesel), since they move their timing each start.
* Mazda alpha longitudinal: dash bars 2 and 3 are both standard personality now, 4 is relaxed.
* Mazda angle steering EPS firmware (experimental)
  * Flashes angle EPS V5.2: holds lane center better at highway speeds.
  * Fewer false "not steering" alerts.
* Cloud: drive list shows your local time and counts bookmarks.

zoompilot v2026.12.17
=====================
* Mazda alpha longitudinal
  * Added calibration for Radar Active to settle cruise faults across PCMs. Only required on the first drive after install.
  * PX2H, PX2D and PW8G PCMs need no calibration.
  * Radar Race Test added to Developer Settings. Results are sent to me to confirm radar support for all Mazdas.
* Mazda angle steering EPS firmware (experimental)
  * You can flash EPS from comma 3X now.
  * Flashing works on cars that don't report a VIN.
  * Steer by angle setting on comma 3X and in sunnylink.
* New Cloud menu: Firehose and sunnylink live here now.
  * Send a Route: securely send me a route (no video) directly from comma.
  * Routes list their faults and alerts.
  * Shows a Support Name to give on Discord when you ask for help.
  * Reports car fingerprint to zoompilot (no VIN or personal info).
  * Mazda drives report steering, Radar Active and fault stats to zoompilot (no video or location).
* Switching from main to develop should be more reliable.

zoompilot v2026.12.15
=====================
* Mazda alpha longitudinal
  * Radar Active toggle indicates if your PCM is untested (let me know if it works for your car)
  * Radar Active tested on various 2018-2025 CX5 PCMs
  * CTS/TJA are disabled when radar active to avoid stock camera malfunction error
  * No false BRAKE! warning when creeping up to a wall.
* Mazda angle steering EPS firmware (experimental)
  * Flashes angle EPS V5.1
  * Improved flashing speeds and UX
* openpilot 1.0
* sunnypilot synced 2026-12-14
  * Toyota: Enhanced Blind Spot Monitoring toggle.
  * Settings backups in sunnylink work again.
  * sunnylink reconnects right away after a network change.

zoompilot v2026.12.13
=====================
* Mazda alpha longitudinal: new Radar Method setting, Radar Active
  * Keeps radar enabled with longitudinal. Radar Disabled stays the default until better tested.
  * Offered on every Mazda with alpha longitudinal, not just a few engine computers.
  * Ready the moment the car starts, no wait to initialize.
  * Four following distances, set with the dash's distance bars and tuned to match stock MRCC.
  * 1 bar is the aggressive personality, 2 standard, 3 and 4 relaxed.
  * Below 7 mph, creeps from openpilot's 6 m stop to MRCC's 4 m behind a stopped car.
  * The radar's collision warning and emergency braking show on the comma screen.
  * Emergency braking (AEB) is not validated yet, but I expect it to work.
  * Syncs dash with openpilot's lead car detection.
* Mazda alpha longitudinal, either radar method
  * Smoother gas and braking, from decoding the engine computer and brake controller firmwares.
  * Smoother into and out of Auto Hold.
  * The camera's Smart City Brake Support (SCBS) warning shows on the comma screen.
  * Alerts when the car drops out of cruise on its own.
* Mazda angle steering EPS firmware (experimental)
  * Developer settings has an EPS firmware page to back up, flash and restore the EPS.
  * Restore puts the stock firmware back.
* Synced with openpilot and sunnypilot of 2026-12-11.
* openpilot
  * Lane change no longer starts on its own when you engage with a hand already pushing the wheel.
  * comma 4: stays on the home screen after a quick restart of the car; home and camera swipe is back to its old speed.
  * comma 3X: driving personality descriptions fixed.
* sunnypilot
  * Holds a stop steadily instead of letting go on a brief blip in the plan.
  * Torque steering options only show on cars that steer by torque.
* jetlink
  * Faster and more reliable model downloads, with better progress display and a cancel button.
  * Models keep downloading while you drive, on Wi-Fi or cellular.

zoompilot v2026.12.09-24
========================
* Synced with openpilot of 2026-12-04 and sunnypilot of 2026-12-03; updating installs AGNOS 20.8.
* openpilot
  * Pulls away sooner when the car ahead leaves a stop.
  * Smoother acceleration toward your set speed.
  * Each driving personality has its own acceleration and following distance.
  * Standard accelerates quicker on a clear road, when Set Speed Assist is off.
  * Sleep warning also shows while disengaged; repeated warnings lock openpilot out until the car is restarted.
  * Slows down harder when the driver does not respond.
  * comma 4: speed dial on stock ACC, personality changes show on screen, snappier swipe between home and camera.
* sunnypilot
  * MADS pause on brake: works even if you engage with the brake held.
  * Neural network steering: no more sudden full steering at walking speed.
  * Volkswagen MQB, PQ and MLB: Intelligent Cruise Button Management.
* zoompilot
  * Lane change: own settings menu, with a new option to require a nudge below a speed you choose.
  * Lane change smoothing: slower levels no longer drift over lane lines.
  * Speed limit prompt waits until you stop pressing + or -, so a tap can't push the set speed past what you chose.
  * Camera offset applies from the start of a drive.
  * comma 4: rainbow path lines up with the lane again.
  * sunnylink: map downloads and SSH work again; Always Offroad and Alpha Longitudinal can be set remotely.
  * jetlink: less delay from camera to big model; can connect over an iPhone hotspot, set over SSH.
* Mazda 2022+ steering, rebuilt on the car's decoded EPS firmware
  * Stronger steering, and sharp turns under 20 mph reach full steering 3x faster.
  * Steering comes back about a second sooner after a stop.
  * At parking speed the wheel stops on target instead of spinning past, and lets go smoothly when you steer against it.
  * Fewer steering faults when pulling away, and fewer false "Steering Assist Temporarily Unavailable" alerts.
* Mazda alpha longitudinal
  * Until openpilot takes over gas and brake, the screen and distance button work like stock cruise.
  * Better wording for status when longitudinal enabling.
  * Brakes let go sooner once openpilot is done braking.
  * Car and distance bars no longer show while parked.
  * Hands-on-wheel message is back on the dash; no more chime with no message on cars without a head-up display.
* Volkswagen ID.4 (MEB)
  * Stock ACC is back and is the default; turn on Alpha Longitudinal for openpilot longitudinal.
  * Speed limit read from the car's sign recognition; Speed Limit Assist works on stock ACC.
  * Driver assist button turns steering on and off.
  * openpilot stops accelerating while the car's emergency braking is active.

zoompilot v2026.11.21-22
========================
* comma 3X: fixed "Low Communication Rate" errors caused by openpilot's UI refactor.
* Synced with openpilot of 2026-11-20.
* openpilot changes
  * New driver monitoring model.
  * Gentle slowdown for upcoming curves.
  * Aggressive personality accelerates quicker again; here only with Set Speed Assist off.
  * Fixed false excessive actuation alerts.
  * comma 4: lane-wide stop bar; the wheel starts centered.
* Slow for Curves
  * zoompilot's curve planning now runs on every openpilot longitudinal car, not only Mazda.
  * Banked curves are taken a little faster, off-camber ones slower.
* Set Speed Assist: gentler pickup when engaging and when returning to your set speed.
* Auto lane change: fixed so it only changes one lane per blinker cycle.

zoompilot v2026.11.19-20
========================
* Synced with openpilot of 2026-11-15 and sunnypilot of 2026-11-14; updating installs AGNOS 20.6.
* New features
  * Curve Speed setting under Slow for Curves: Gentle, Normal or Sporty.
  * Smooth Big Model, on by default: calms big model wiggle on straight roads.
  * Speed Limit source is now Auto, Car or Map; Auto follows the car's sign and fills in from the map.
* Set Speed Assist
  * Smoother, less overshoot; eases off the gas as you near your set speed.
  * Coasts more toward curves and slowing cars.
  * Follows the driving personality: gentler on Relaxed, quicker on Aggressive.
  * No onroad indicator; home and the switch alert show its state.
* Lead Forecast
  * Now covers radar leads, braking earlier behind slowing traffic.
  * Pulls away sooner when the car ahead leaves a stop.
* comma 4
  * Side panel on the left, green wheel when engaged, night mode (openpilot).
  * Stop bar for planned stops with no car ahead, alerts popup (openpilot).
  * Steering-only shows the green wheel and torque bar; cruise-only dims the wheel.
  * Longitudinal icons are hidden unless longitudinal is initialized and active.
* Mazda
  * Sun glare on the stock camera no longer shows "LKAS Fault: Restart the Car".
  * Real power steering faults alert about 5 s sooner.
  * Alpha longitudinal: less throttle lag, quicker launch from a stop.
  * CX-5 diesels with SH56 engine and SH52 transmission firmware recognized.
* Toyota
  * Speed Limit Assist works at any set speed and never exceeds it; tap gas to keep your current speed.
  * Fixed hard braking and stopping short behind a slowing car with Speed Limit Assist on.
* Hyundai and Kia (sunnypilot)
  * New cars: Kona 2024-25, Sonata (Hybrid) 2024-26, Tucson Hybrid 2025-26, Carnival Hybrid 2025-26, Niro Plus EV 2024.
  * CAN FD ccNC/ccIC with camera SCC: alpha longitudinal; fixed cruise buttons on alternate-button cars.
* chestnut and jetlink
  * chestnut tested on hardware; the big model downloads when one connects, and home shows progress.
  * No more ~1 s stall on the small model if the big model fails mid-drive.
  * jetlink uses its own model index; a jetlink cable is no longer mistaken for a chestnut.
* Fixes
  * "TAKE CONTROL IMMEDIATELY: locationd Temporary Error" from a single dropped camera frame.
  * Speed Limit Assist not turning on reliably on some cars.
  * VW ID.4 and Born: Enforce Torque and NNLC removed; they broke steering.
  * Small Model Steer removed; openpilot's low speed lateral has improved.
  * sunnylink: Lane Center Assist can be turned on with the Default model.

zoompilot v2026.11.02-18
========================
* Synced with sunnypilot of 2026-10-29, through openpilot of 2026-10-16.
* Cruise
  * Alpha longitudinal is Experimental only; chill and Dynamic Experimental Control removed (openpilot).
  * New Set Speed Assist feature: assist alpha longitudinal to reach your set speed and follow distance (on by default).
  * Toggle Set Speed Assist: hold the distance button, long press home or tap the onroad button.
  * Alpha longitudinal coasts more, and can be toggled onroad while disengaged.
* Steering
  * New Lane Center Assist feature in Models, helps keep car in lane center.
  * MADS settings renamed to When to Steer, more intuitive naming.
  * Road edge lane change block: new silent option.
* comma 4
  * Alpha longitudinal and Set Speed Assist now live in the Cruise menu.
  * Home shows alpha longitudinal and Set Speed Assist icons, and can show the active model (Display).
  * Models menu adds lane turn desires, steer delay and camera offset toggles
  * On/off toggles were folded into their value pickers, shows grey pill when off.
* comma 3X
  * comma 4 driver monitor and follow distance indicator.
  * Optional confidence ball from comma 4 UI(Visuals).
  * Lane Center Assist offset shown in the developer UI.
* Mazda
  * Steering tuning from reverse engineering work. thx @braind84
  * Alpha longitudinal: smoother acceleration, earlier braking, fewer downshifts, faster launch from stop.
  * Alpha longitudinal: initializes faster after ignition.
  * Easier to override steering, same resistance at all speeds.
  * 2017 Mazda 3 2.5 L and non-US 2026 CX-5 recognized automatically.
* Toyota TSS2: Smooth Longitudinal (alpha).
* jetlink
  * Pick big model on the comma, jetlink or sunnylink.
  * The comma no longer downloads models jetlink already has.
  * A big model picked on the comma stays picked after updating.
  * comma 3X: no reboot when a laptop is plugged in.
  * Use small model lateral below 11 mph (Models).

zoompilot v2026.10.16-16
========================
* Fixes bugs
  * Fixes "sunnypilot unavailable" for AUS/NZ Mazdas.
  * comma 3X: plugging a laptop in for jetlink no longer reboots the comma.

zoompilot v2026.10.15-15
========================
* jetlink support <3
* Cruise
  * The ICBM toggle is no longer needed. ICBM turns on when a feature needs it.
  * Smart Cruise is renamed to Slow for Curves: Vision and Map.
  * Alpha long, Experimental Mode and DEC are now under Cruise.
  * Speed limit assist shows the new speed in the confirmation.
  * Slow for Curves further tuned for Mazda.
* Steering
  * Speed Dependent toggle removed. It is always enabled when self-tune is on.
  * Separate tunes for small and big models.
  * Fixed Lane Change Smoothing.
  * Fixed torque bar not showing amber before steering limit reached (Mazda).
* Startup
  * "Driving Model Loading" shows instead of communication alerts.
  * Fewer Controls Mismatch alerts.
  * comma 3X: a slow boot no longer blocks engaging for the whole drive.
  * Fixed a rare frozen screen at startup.
  * New zoompilot boot logo.
* comma 4
  * Long-press a setting for help.
  * A toggle another setting overrides shows a grey pill.
  * Software says when an update is ready to install.
  * Manage eSIM profiles under Network.
* Mazda
  * Decel Overshoot is gone. Highway curves no longer brake too hard or too early.
  * Smoother curve slowdowns, and your speed comes back sooner.
  * A speed limit prompt no longer stalls a curve slowdown.
  * Reads the speed limit from the nav unit when the camera sees none.
  * Pressing ON in cruise standby turns steering back on.
  * 2022 CX-5: improved steering tune.
  * 2022 CX-5: steering starts from learned values.
  * Older Mazdas, 2012-16 CX-5 included, steer on the stock EPS above 45 kph. Untested, feedback welcome.
* Alpha longitudinal
  * Brakes sooner for a slowing car (openpilot #37824).
  * New, off by default: Experimental Mode Speed Assist. Gets closer to your set speed on a clear road, eases off for curves.
  * New, off by default: Experimental Mode Lead Follow Assist. Holds your following distance, never closer than chill.
  * Reduced creeping at a red light.
  * CX-9 and other Mazdas without Auto Hold: stops release and resume again.
  * Both distance buttons change personality.
  * Fixed auto high beams when using alpha long.
  * Steadier lead car icon on the dash.
  * "Remain parked" shows right away at startup.
  * Cruise settings are kept when you turn alpha long or ICBM off and on.
  * Speed limits: ICBM changes your set speed. Without ICBM, you are asked to set 80 mph.
* TJA button Mazdas
  * Steering stays on after a TJA press.
  * TJA no longer leaves MRCC armed.
  * White wheel on the cluster when steering with cruise off.
  * Restored the cruise and TJA chimes.
* Other cars
  * Toyota, Hyundai, Honda, Rivian and VW learn steering at every speed.
  * Rivian, Tesla: main cruise engages steering again.
  * No "Steering Blocked by Panda Safety" when you re-engage.
  * Chrysler CUSW: no ICBM, the car only accepts cancel and resume.
* Fixes
  * Lane Keep off pauses steering and keeps cruise, with a "Lateral Disabled" alert.
  * No false "Steering Assist Temporarily Unavailable".
  * Turning cruise main off at a stop, on the brake, reliably turns steering off.
  * Pressing cancel on the wheel no longer switches cruise off. RES resumes as normal.
  * Export CX-5 and CX-9 (JM7 VINs) are recognised.
  * NZ/AUS: set speed matches the dash.
  * Fixed sunnylink backup and restore.
  * Alpha long is read-only on sunnylink web.
  * No false Posenet or locationd alerts while the model is not running.
* Upstream
  * sunnypilot: model refresh and clear cache buttons, Models menu freeze and camera offset fixed.
  * openpilot: new alert icons, steering picks up the current curve when it engages.

zoompilot v2026.09.12-14
========================
* adjustments to address LKAS errors.
* On cars with TJA/CTS, zoompilot now switches off TJA fully so it doesn't take over when you disengage zoompilot. This also addresses related "Front Camera System Malfunction" errors.
* Added 2023 CX-8 support and 2012-16 CX-5 alpha longitudinal support with a compatible steering rack swap. Older Mazdas now appear in the car picker.
* You can now change the "TJA button" setting through sunnylink.
* Alpha longitudinal only
  * Fixes for not being able to engage after a restart or force offroad.
  * Change the alpha longitudinal toggle to offroad only to avoid cruise lockouts and dash errors.
  * A new startup alert tells you when alpha longitudinal is ready.
  * If you pull away before setup finishes, it will try to enable again at the next stop.
  * Added support for older G46L radars with a compatible steering rack swap. Lead detection uses the camera.

zoompilot v2026.09.07-13
========================
* Fixes bugs
  * Fixes the install for comma 3X users. Upstream sunnypilot stopped prebuilding the camera warps for the 3X during the Chestnut changes.

zoompilot v2026.09.07-12
========================
* Fixes bugs
  * Enables the full zoompilot steering enhancements for users without a steer-to-zero EPS.
  * Fixes the "Posenet Speed Invalid" error some users had on new installs. This is an upstream sunnypilot bug.
  * Upstream sunnypilot Chestnut fixes.
  * Fixes the "Controls Mismatch: Lateral" error when enabling alpha longitudinal with brake pedal presses.

zoompilot v2026.09.05-11
========================
New steering tune, Smart Cruise reimplemented, Alpha Longitudinal stop-and-go fixed
* Speed-dependent torque tune v2 is the default. Rewritten on the v0 base. It turns in earlier for curves and reduces oscillations and micro-adjustments on the highway. v0 and v1 are unchanged if you prefer them.
* Mazda torque limits in openpilot. The controller follows the EPS's measured torque ceiling at each speed and winds down at the rate the EPS accepts. More torque at low speed, steadier steering on the highway.
* Lane Change Smoothing. New toggle under Steering settings. Lane changes are slower and smoother, with a configurable pace. Off by default.
* Smart Cruise Vision reimplemented. A new solver plans the slowdown for the whole curve from the model path and the map. It slows earlier, reaches the target speed at the apex more accurately, and returns to your set speed sooner. It also corrects the model's under-read of curves far ahead and no longer commits to false slowdowns on highway bends.
* Deceleration Overshoot front-loaded. The extra deceleration is requested at curve entry, where the stock cruise is slowest to respond.
* ICBM restores your set speed sooner. After a curve or a speed zone the dash is walked back within about a second. A press of yours hands control back at once, and a speed limit prompt can no longer bank an overshoot.
* TJA button as the MADS switch. New toggle under Steering, MADS. When on, the wheel's TJA button is the only steering switch and MRCC main only controls cruise. Off by default.
* Fixed the camera's LKAS error. Pushing against the wheel at low speed could get the torque command rejected by the panda until the EPS gave up and the camera faulted. The controller and panda now agree on the limits.
* Fixed steering engaging on its own at startup. MADS armed lateral before the panda did, which also dropped steering for two seconds with an LKAS error. Both arm on the same frame now, steering disengages when MRCC main is turned off, and you get a warning if the panda has not armed.
* Fixed the false "Steering Assist Temporarily Unavailable" on launch. A brisk pull-away from a stop no longer trips the alert.
* Alpha longitudinal only
  * Stop-and-go resumes on its own. Two root causes fixed. The car reported a stock cruise standstill under openpilot longitudinal, which pinned the controller in stopping forever, and the resume pulse carried a bad checksum that faulted the camera every time. The car now pulls away when the lead departs, without the SCBS warnings afterwards.
  * Smoother acceleration. Throttle builds at close to the stock rate, lifts off gently, and uses the same ceiling as stock at each speed. The harsh push-off is gone, and the pull-away from a hold is gentler.
  * Cruise arms on a driver button only. openpilot no longer arms cruise by itself after the radar hand-back.
  * The toggle applies at a standstill. Flipping alpha longitudinal or force offroad while rolling used to take the device offroad under a moving car.
  * Stock camera frames pass through when disengaged. The dash behaves like stock while openpilot is off.
  * Offered on any Mazda with the 2022+ CX-5 EPS. Not just the CX-9 swap. The pre-2021 CX-9 is excluded.
  * A full review of the longitudinal stack: radar hand-back, hold release and fault handling are all more robust.
* Device
  * Fingerprinting is VIN-first. Export VINs fall back to the engine and EPS firmware.
  * Steering Arc and Display Turn Signals are hidden on the comma 4, where they do nothing.
  * Force offroad follows upstream again, and a noisy ignition signal no longer flickers the device on and off road.
  * The torque pickers show the value that is actually set.
  * No more offline update nags.
* Synced sunnypilot as of 2026-09-03. See the sunnypilot docs at https://docs.sunnypilot.ai
  * Initial support for Chestnut and big models. The eGPU's big model downloads and runs next to the on-device model, with a fallback to the small model when the big one is not ready, an alert when it is, and an eGPU icon in the sidebar and on the home screen.
  * Model Selector upgrades. Your selection is kept per catalog when Chestnut is plugged or unplugged.
  * Downloaded maps can be deleted from sunnylink.
  * The sunnylink pill moved and was restyled in comma 4 settings.
  * Scrolling labels run at the right speed on non-60 Hz screens.
  * Two openpilot syncs: UI cleanups and Chestnut power fault logging.

zoompilot v2026.08.25-8
========================
* Fingerprint Mazdas on VIN and EPS. Supports more Mazda models more reliably by using the VIN for fingerprinting. EPS fingerprinting determines whether an EPS-swapped car can steer to zero. By @mzdnick.
* zoompilot branding in the UI. By @mzdnick.
* Speed-limit assist on metric cars. Fixed reading speed limits on cars set to km/h.
* Updated speed-dependent torque seeds. Refreshed the seeds using my latest learned values. Self-tune may converge a little faster now.
* Comma 4 toggles for new sunnypilot features. Screensaver and road edge lane change.
* Synced sunnypilot as of 2026-08-24. See the sunnypilot docs at https://docs.sunnypilot.ai
  * Block lane changes at road edge. Prevents a lane change from activating when the road's edge is detected.
  * Jerk-aware steering. A torque controller that tries to solve for jerky steering. This doesn't seem to improve anything for Mazdas; it hurts performance because speed-dependent torque already solves for this.
  * Support for comma's chestnut eGPU.
  * The driving path changes color with what the car is doing and keeps its width when you override with gas or steering.
  * The "openpilot unavailable" flash at startup is fixed.
  * New screensaver function.
  * Switching models no longer asks to reset calibration.
  * AGNOS 19.6.
* Alpha longitudinal only
  * Improved stop and go, but not totally fixed. Cruise may disengage after stopping for a lead car.
  * The bogus "Cruise Fault: Restart the Car" on a cold start is gone. The fault alert now only fires when the radar genuinely drops out mid-drive.
  * Fixed canceling cruise whilst braking. Thank you @mzdnick.
  * Alpha longitudinal enabled on EPS-swapped models (CX-9).

zoompilot v2026.08.02-5
========================
Alpha longitudinal handoff
* More reliable handoff when you override acceleration with the pedal, and more reliable stop and hold.

zoompilot v2026.08.01-4
========================
First release on the zoompilot channel
* New home, new install URL. The fork lives at zoompilot/zoompilot and installs from zoompilot/main. If you are already running zoompilot you don't need to do anything: your device repoints itself on its next start.
* Prebuilt releases. Every release is built ahead of time on a real comma device, so installing no longer means sitting through the better part of an hour of compiling.
* Alpha longitudinal on the CX-5. openpilot can drive the gas and brakes on the 2022+ CX-5. It shuts the stock radar down, which takes automatic emergency braking and forward collision alerts with it.
* Torque control out of the box. Fresh installs on 22+ EPS Mazdas arrive with torque control, self-tune, and speed-dependent self-tune already on.
* Fresher steering seeds. The CX-5 2022 starting values come straight off my car's learned data, so a new install steers like a tuned car much sooner.
* Cruise buttons, rebuilt. The speed you set is the speed you get back after every curve and speed zone, down to the exact number. Confirming a speed limit is one tap and the answer sticks. Press a button mid-adjustment and zoompilot hands control straight back. Big changes hold the button down the way you would.
* Cruise features under one roof. Speed-limit assist and smart cruise now work the same way whether the stock radar or openpilot has the gas and brakes, and a speed limit prompt no longer nudges your set speed while you are still deciding.
* Latest sunnypilot and openpilot. New alert sounds and softer driver monitoring nags. Lane changes arm right away if your blinker is already on. Map-based curve slowdowns are more accurate, map hiccups no longer trip false warnings, the false NO PANDA flash on screen wake is gone, and you can switch software branches from the device screen.
* Leaner install. Setup no longer downloads a 1.8GB driving model the device never uses.

zoompilot 2026-07-04
========================
Smart cruise and EPS swaps
* Smart cruise decel overshoot. New alpha toggle. The Mazda ECU is slow to obey a lower set speed, so this asks for more than the model wants and gets the deceleration the curve needs.
* ICBM fixes. Fixed set-speed desync with the stock ECU and the target-chasing oscillation. Button presses are suppressed while you press yours, and pacing adapts to how far the target is.
* EPS swap support. 2022+ racks in older Mazdas fingerprint by the rack's firmware and steer to a stop.
* Upstream sync. Merged sunnypilot master and the opendbc upstream into zoompilot.
