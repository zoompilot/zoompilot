# Steering wheel menu

Hold the **distance button** for half a second and a menu of your favorite settings opens over the camera view. Up and down move through it, the distance button picks, and it closes after 4 s with no press. It's built to be used without looking away from the road for long: the panel is see-through, the text is large, and every state reads at a glance.

**Settings:**
- Toggles → **Steering Wheel Menu** on the comma 3X, the comma four and sunnylink. It's off by default.
- The favorites are picked in sunnylink: Toggles → Steering Wheel Menu → **Wheel Menu Favorites**. There are 8 slots. Slots 1–4 start as Set Speed Assist, Rainbow mode, Model on home and Drop a bookmark, and 5–8 start as None.
- It needs openpilot longitudinal control.

## What it does

- **Opening:** hold the distance button 0.5 s. A short press still steps the follow distance as before.
- **Moving:** up (accel/resume) and down (decel/set) move the highlight and wrap at the ends. At most 4 rows show; more favorites scroll, with a short bar at the panel's top or bottom edge where there are more.
- **Picking:** a distance press picks the highlighted row.
  - **A toggle** switches, and a note shows its new state for 1.5 s.
  - **Drop a bookmark** drops a bookmark, the same as the screen's bookmark button.
  - **A slider or option list** opens for adjusting. The value's pill turns white with "up/down change, distance saves" under the panel. Up raises it and down lowers it, stopping at its limits rather than wrapping. A distance press saves it. Nothing is written until then.
- **Closing:** 4 s with nothing pressed, or cancel. A value being adjusted is dropped, not saved.
- **State pills:** green "on", gray "off", blue for a value ("Normal", "0.05 m"), white for the unsaved value being adjusted.
- **None:** a slot set to None is left out. The rows below move up with no gap. With every slot None, the menu acts as if it were off.

## What can be a favorite

Only settings sunnylink lets you change while driving: nothing with an `offroad_only` or `not_engaged` rule anywhere in its enablement, no `needs_onroad_cycle`, nothing blocked, no info rows. A test fails if a favorite ever stops meeting that.

Some settings that pass that test are left out by hand, because no one changes them from the wheel:
- the menu's own toggle (picking it would close the menu for good);
- device and service settings (boot mode, uploads, offroad time, runners);
- display, blind spot, blinker, nudge and button-step settings;
- personality, which the distance button already sets.

The pickers list the rest by group, "Group · name": Driving, Speed limit, Lanes, Alerts, Screen. sunnylink's option lists have no headers, so the group leads each name. The menu shows just the name.

## How it works

| Part | File | What it does |
|---|---|---|
| Buttons | `sunnypilot/selfdrive/car/wheel_menu.py` | Runs in card at 100 Hz, before `VCruiseHelper` sees the buttons. While the menu is open, speed-button presses and their releases are taken out of `CarState.buttonEvents`, so the set speed never moves and a press can't engage. A release of a press made before the menu opened still goes through, so the cruise helper's hold timers never stick. The distance button reaches selfdrived only as a short press (press and release in one frame) when it wasn't the menu's, so selfdrived's own long-press never fires. It writes the setting in its own param type (an INT setting gets an int, a FLOAT one a float). |
| Catalog | `sunnypilot/selfdrive/car/wheel_menu_catalog.py` | Every favorite has a fixed id, stored in `WheelMenuFavorite1`–`8`. Ids are never reused; 6–8 are kept for Stop Sign Assist's settings, a Stop signs group, if it merges. Labels, options, ranges, steps and units come from sunnylink's `settings_ui.json`. The favorite list is never changed while the menu is open. An id that isn't a favorite (anymore) takes its slot's default. |
| Overlay | `selfdrive/ui/sunnypilot/onroad/wheel_menu.py` | Draws what card publishes in `CarStateZP.wheelMenu` on both onroad views. It only reads; the one thing it sends is the bookmark, since the UI owns `userBookmark`. Text is 13% of the view's height, shrunk only to fit. Its size comes from the 4 rows on screen and the widest favorite, so scrolling never resizes it. |
| Settings | `common/params_keys.h`, sunnylink `toggles.yaml` | `WheelMenu` (bool, off) and `WheelMenuFavorite1`–`8` (catalog ids; 0 is None). |

**It always comes last.** The menu hides for any openpilot alert, stays hidden 0.8 s after one ends (the comma four's alerts take about that to fade out), and hides while Speed Limit Assist asks for + or −. On the comma 3X that prompt is drawn by the speed limit sign rather than sent as an alert. While the prompt is up, card also closes the menu and won't let a hold open it, so the presses reach Speed Limit Assist. A press the menu already took still has its release swallowed, so it can't arrive on its own as a speed change.

**It never stops card.** A fault while building or running the menu turns it off for the drive and puts the button events back exactly as the car sent them. A fault in the overlay turns the overlay off and leaves the onroad view alone.

**Only where it's safe to take the buttons.** It runs only with openpilot longitudinal and with no stock cruise still reading the buttons (Mazda's, before the radar takeover). On a car whose own cruise reads the buttons, that cruise would still see the presses.

## Bugs worth knowing about

- **Up and down stopped changing the set speed, even with the menu closed** (drive 00000051). card's `CS` is a capnp builder. Assigning `CS.buttonEvents` a list made of its own elements blanks them to "unknown, released", so every press was lost. The menu now always assigns fresh copies, the fault fallback included. Replaying the drive's CAN through card passed all 12 up presses and all 3 set presses, and new capnp tests fail on the old code.
- **A picked toggle's note showed the old state** (Rainbow mode switched on read "off"). card writes the setting in the background, so on the pick's first frames the overlay still read the old value, and with the menu closed it never read again. It now re-reads while the note shows.
- **The menu showed over Speed Limit Assist's message,** and kept taking up/down while hidden, so a "Press + for 35" could be answered by an invisible menu. See "It always comes last" above.
- **The text clashed with Set Speed Assist's alert, and the on/off state was hard to read** (drive feedback). The menu now steps aside for alerts, and states sit on solid pills.
- **Text too small at a glance** (drive 0000004f). It's now 2.6 times the first size.
- **A crash at card's startup,** caught in testing before any drive: the first favorites version read its settings before its state existed. Building the menu is now guarded too.

## Testing

- `sunnypilot/selfdrive/car/tests/test_wheel_menu.py`: opening, moving, picking, the 4 s close, cancel, adjusting (limits, idle drop, cancel drop, float vs int), None slots, 8 favorites, retired ids, Speed Limit Assist's prompt, faults, and capnp `CarState`s.
- `sunnypilot/selfdrive/car/tests/test_wheel_menu_catalog.py`: every favorite is changeable while driving by sunnylink's rules, the pickers offer exactly the catalog in group order, retired ids are never reused, and values read and step correctly.
- `selfdrive/ui/sunnypilot/tests/test_wheel_menu_overlay.py`: at the comma 3X's and comma four's sizes, the text fits and never overlaps for any mix of favorites; it scrolls to keep the selection on screen without resizing; it steps aside for alerts and the prompt; the pick note shows the new value; a bookmark is sent once; a broken message or a fault draws nothing.
- `selfdrive/car/tests/test_card_smoke.py`: card runs the menu, and with the menu closed a decel press reaches the cruise helper.
- **On the road:** a VW ID.4 with a comma four (drives 0000004f, 00000051 and later).
