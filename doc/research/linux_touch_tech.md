# Linux touchscreen MPE instrument: technical basis (touch input paths, pressure/contact hardware, MPE/MIDI 2.0 output)

Research date: 2026-12-20. Method: kernel docs, libinput/Wayland protocol docs, and **direct reads of current source code** (Qt `dev` branch, kernel `master`, wlroots/Weston/KWin/Mutter `main`, iptsd `master`), fetched during this session. Claims marked **[unverified]** come from general knowledge and were not checked against a source in this session.

## 1. evdev multitouch protocol B: what the kernel delivers

### Takeaway
Protocol B (slots plus tracking IDs, with only changes sent) is the only MT protocol still in use. Every axis a touch MPE instrument wants is defined: pressure, touch/width ellipse, orientation, distance and tool type. Whether a device fills them in depends on the driver and the controller. Most panels send X/Y, many add TOUCH_MAJOR, and ABS_MT_PRESSURE is much rarer and often fake. A reader must handle SYN_DROPPED by resyncing every slot.

### Cited Findings
- Type A is obsolete: "MT protocol type A is obsolete, all kernel drivers have been converted to use type B." In type B, `input_mt_slot()` emits ABS_MT_SLOT and only changes are sent, so the receiver keeps each contact's full state. Every frame ends with `input_sync()`, which emits SYN_REPORT. — [kernel MT protocol doc](https://docs.kernel.org/input/multi-touch-protocol.html)
- Tracking ID: "A non-negative tracking id is interpreted as a contact, and the value -1 denotes an unused slot." A new ID is a new contact, and lifting a contact sends ABS_MT_TRACKING_ID -1 on its slot. ABS_MT_SLOT's minimum is 0, and drivers advertise only as many slots as the hardware reports. — [kernel MT doc](https://docs.kernel.org/input/multi-touch-protocol.html)
- ABS_MT_TOUCH_MAJOR/MINOR are the contact ellipse axes "in surface units". The maximum is the diagonal sqrt(X²+Y²), and MINOR is omitted for circular contacts. ABS_MT_WIDTH_MAJOR/MINOR is "the size of the tool itself" (the approaching finger). The ratio TOUCH_MAJOR/WIDTH_MAJOR is below 1 and relates to pressure. — [kernel MT doc](https://docs.kernel.org/input/multi-touch-protocol.html)
- ABS_MT_PRESSURE is "The pressure, in arbitrary units, on the contact area". It may replace TOUCH/WIDTH on pressure-based devices. If the resolution field is non-zero, the unit is units/gram; with resolution 0 it is arbitrary. — [kernel MT doc](https://docs.kernel.org/input/multi-touch-protocol.html)
- ABS_MT_ORIENTATION is a signed quarter revolution, with 0 meaning aligned with the Y axis. A device that can only tell the two axes apart uses the range [0,1]. ABS_MT_DISTANCE is 0 when touching and positive when hovering. ABS_MT_TOOL_TYPE takes MT_TOOL_FINGER, MT_TOOL_PEN or MT_TOOL_PALM, but "A lot of kernel drivers cannot distinguish between different tool types". ABS_MT_TOOL_X/Y is the center of the tool. BLOB_ID is a type-A relic. — [kernel MT doc](https://docs.kernel.org/input/multi-touch-protocol.html)
- Event codes 0x2f–0x3d (SLOT, TOUCH_MAJOR/MINOR, WIDTH_MAJOR/MINOR, ORIENTATION, POSITION_X/Y, TOOL_TYPE, BLOB_ID, TRACKING_ID, PRESSURE, DISTANCE, TOOL_X/Y) — [`linux/input-event-codes.h`](https://github.com/torvalds/linux/blob/master/include/uapi/linux/input-event-codes.h), confirmed in the local `/usr/include/linux/input-event-codes.h`
- SYN_DROPPED: the kernel's per-client ring buffer overflowed. The client must drop the partial frame and all events up to the next SYN_REPORT, then resync state through ioctls. For MT, "the client must sync all slots individually", and must check whether ABS_MT_TRACKING_ID changed, since a contact may have ended and restarted during the gap. libevdev does this for you: `libevdev_next_event()` returns `LIBEVDEV_READ_STATUS_SYNC`, and synthetic delta events are then read with `LIBEVDEV_READ_FLAG_SYNC`. — [libevdev SYN_DROPPED doc](https://www.freedesktop.org/software/libevdev/doc/latest/syn_dropped.html)

**Which axes each driver declares** (grep of the kernel `master` sources for the `ABS_MT_*` names, fetched 2026-12-20; a declared axis does not mean every device behind the driver fills it with real data):

| Driver (source) | Typical hardware | PRESSURE | TOUCH_MAJOR | TOUCH_MINOR | WIDTH_MAJOR | ORIENT. | DISTANCE | TOOL_TYPE |
|---|---|---|---|---|---|---|---|---|
| [hid-multitouch.c](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-multitouch.c) | USB and i2c-hid Win8-certified screens, most laptop touchscreens, USB touch monitors | yes (HID_DG_TIPPRESSURE) | yes (HID_DG_WIDTH) | yes (HID_DG_HEIGHT) | – | yes (HID_DG_AZIMUTH) | yes | yes |
| [goodix.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/goodix.c) | GT9xx (tablets, RPi Touch Display 2 per a third-party note) | – | yes | – | yes | – | – | – |
| [edt-ft5x06.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/edt-ft5x06.c) | FocalTech FT5x06/FT5406 (many cheap panels, original RPi 7") | – | – | – | – | – | – | – |
| [raspberrypi-ts.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/raspberrypi-ts.c) | original RPi 7" display (firmware path) | – | – | – | – | – | – | – |
| [elants_i2c.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/elants_i2c.c) | Elan I2C touchscreens (Chromebooks) | yes | yes | – | – | – | – | yes |
| [atmel_mxt_ts.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/atmel_mxt_ts.c) | Atmel/Microchip maXTouch (Chromebooks, Pixel) | yes | yes | – | – | yes | yes | yes |
| [ili210x.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/ili210x.c) | Ilitek ILI210x/251x | yes | – | – | – | – | – | – |
| [ilitek_ts_i2c.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/ilitek_ts_i2c.c) | Ilitek newer I2C | – | – | – | – | – | – | – |
| [egalax_ts.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/egalax_ts.c) | eGalax I2C | yes | – | – | – | – | – | – |
| [usbtouchscreen.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/usbtouchscreen.c) | legacy USB resistive/eGalax-USB etc. | – | yes | yes | – | yes | – | – |
| [novatek-nvt-ts.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/novatek-nvt-ts.c) | Novatek | – | – | – | – | – | – | – |
| [wacom_wac.c](https://github.com/torvalds/linux/blob/master/drivers/hid/wacom_wac.c) | Wacom touch (Intuos/Bamboo/Cintiq touch) | – (MT); pen has ABS_PRESSURE | yes | yes | yes | yes | – | – |
| [bcm5974.c](https://github.com/torvalds/linux/blob/master/drivers/input/mouse/bcm5974.c) | older Apple MacBook trackpads (USB) | – | yes | yes | yes | yes | – | – |
| [hid-magicmouse.c](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-magicmouse.c) | Magic Trackpad 1/2/3, Magic Mouse | yes | yes | yes | – | yes | – | – |
| [elantech.c](https://github.com/torvalds/linux/blob/master/drivers/input/mouse/elantech.c) | Elan PS/2 touchpads | yes | yes | – | – | – | – | – |
| [rmi_2d_sensor.c](https://github.com/torvalds/linux/blob/master/drivers/input/rmi4/rmi_2d_sensor.c) | Synaptics RMI4 touchpads/screens | yes | yes | yes | – | yes | – | yes |

### Inferences
- With hid-multitouch, which covers most modern laptop and USB touchscreens, the driver passes through whatever the HID report descriptor declares. Pressure appears only if the firmware declares Tip Pressure, and Width/Height only if it declares them. You can't know without checking the device: run `evtest`/`libinput record`, or read `EVIOCGABS` and look for a non-zero `max` and changing values.
- FocalTech (edt-ft5x06) and the old RPi firmware touch driver give X/Y only. Goodix gives one size value, mapped to both TOUCH_MAJOR and WIDTH_MAJOR. On those panels, "pressure" can only be faked from contact size, dwell time or velocity.
- The resolution field (`input_absinfo.resolution`) of POSITION_X/Y is in units/mm. Use it for physical sizing (contact size in mm). **[unverified in this session: units/mm for position axes is stated in the kernel `input_absinfo` comment in `linux/input.h`]**

### Gaps
- No per-model survey found of which USB touch monitors (Dell, ViewSonic, iiyama, Asus ZenScreen Touch, etc.) actually populate Tip Pressure or Width/Height. Panels have to be measured.
- EVIOCGMTSLOTS as the exact ioctl for MT resync is not named on the libevdev page. It is defined in `linux/input.h` **[unverified this session]**.

## 2. libinput, Wayland `wl_touch`, and compositors

### Takeaway
Through a normal Wayland session, a touchscreen app gets **only position, slot and time**. libinput's touch API (1.33) exposes no pressure, size or orientation. `wl_touch` v6+ does define `shape` and `orientation` events, but none of the major compositors (wlroots/sway/labwc, Weston, KWin, Mutter) sends them. Qt's Wayland client would ignore them anyway. This is why a native evdev side channel is needed.

### Cited Findings
- The libinput 1.33 touch API is `libinput_event_touch_get_time`/`_time_usec`, `_get_slot`, `_get_seat_slot`, `_get_x`/`_get_y` (mm), `_get_x_transformed`/`_get_y_transformed`, and `_get_base_event`. It has no pressure, major/minor or orientation accessor. — [libinput touch event API](https://wayland.freedesktop.org/libinput/doc/latest/api/group__event__touch.html)
- An ABS_MT_ORIENTATION MR to libinput ("Draft: Add support for ABS_MT_ORIENTATION", !799) was **closed** unmerged. — [libinput MR !799](https://gitlab.freedesktop.org/libinput/libinput/-/merge_requests/799), listed via the GitLab MR API during this session
- Touch major/minor/orientation/pressure accessors existed in an Ubuntu-patched libinput (0.21/0.22 era, for Mir) and never went upstream. — [Launchpad bug 1488064](https://launchpad.net/bugs/1488064), [debian-x list 2015](https://lists.debian.org/debian-x/2015/08/msg00228.html). (Not upstream is an inference from the current upstream API above.)
- libinput uses ABS_MT_PRESSURE and TOUCH_MAJOR on **touchpads** internally, for touch, palm and thumb detection, through quirks such as touch-size ranges. These values are not passed to clients. — [libinput touchpad pressure doc](https://wayland.freedesktop.org/libinput/doc/latest/touchpad-pressure.html), [linux-input thread 2020](https://lore.kernel.org/linux-input/20200907030634.GA13082@jelly/)
- `wl_touch.shape(id, major, minor)` (since v6, surface-local units, describes an ellipse) and `wl_touch.orientation(id, orientation)` (since v6, degrees clockwise from the surface y-axis, -180..180) are sent before `frame`. Each is "only sent by the compositor if the touch device supports shape reports" (or orientation reports). `wl_touch` has no pressure event. — [Wayland protocol, wl_touch](https://wayland.app/protocols/wayland#wl_touch)
- Compositor sources (fetched 2026-12-20) contain no `send_shape` or `send_orientation` call:
  - wlroots [`wlr_seat_touch.c`](https://gitlab.freedesktop.org/wlroots/wlroots/-/blob/master/types/seat/wlr_seat_touch.c) sends down/up/motion/frame only, and [`wlr_seat.c`](https://gitlab.freedesktop.org/wlroots/wlroots/-/blob/master/types/seat/wlr_seat.c) has `SEAT_VERSION 9`.
  - Weston [`libweston/input.c`](https://gitlab.freedesktop.org/wayland/weston/-/blob/main/libweston/input.c) has no shape call.
  - KWin [`src/wayland/touch.cpp`](https://invent.kde.org/plasma/kwin/-/blob/master/src/wayland/touch.cpp) has no shape call; its [`seat.cpp`](https://invent.kde.org/plasma/kwin/-/blob/master/src/wayland/seat.cpp) uses wl_seat version 11.
  - Mutter [`meta-wayland-touch.c`](https://gitlab.gnome.org/GNOME/mutter/-/blob/main/src/wayland/meta-wayland-touch.c) has no shape call, and `META_WL_SEAT_VERSION 10` is set in [`meta-wayland-versions.h`](https://gitlab.gnome.org/GNOME/mutter/-/blob/main/src/wayland/meta-wayland-versions.h).

### Inferences
- labwc, sway, river and Hyprland (wlroots-based or wlroots-derived) inherit wlroots' behaviour. There is nothing to forward anyway, because all of these compositors read touch through libinput, which has no shape data.
- Pen tablets differ: the libinput tablet-tool API and the `zwp_tablet_v2` protocol do carry pressure, tilt, distance and rotation. A Wacom pen, or an Android/stylus device seen as a tablet, therefore reaches Qt with real pressure on Wayland. **[unverified this session: `libinput_event_tablet_tool_get_pressure` / `tablet-unstable-v2` pressure events, both long-standing APIs]**

### Gaps
- Smaller compositors (Hyprland, niri, COSMIC, gamescope) were not checked. They use libinput too, so the same result is expected.

## 3. Qt 6 (PySide6) touch data on Wayland, X11 and eglfs/linuxfb

### Takeaway
On **Wayland**, Qt hard-codes touch `pressure` to 1 (0 on release) and the contact area to an 8×8 rectangle, so `QEventPoint.pressure()` and `ellipseDiameters()` carry no information. On **X11/XInput2**, Qt maps `Abs MT Pressure`, `Abs MT Touch Major/Minor` and `Abs MT Orientation` valuators when the X driver exposes them. On **eglfs/linuxfb with evdevtouch**, Qt reads evdev itself and fills pressure (only when `ABS_PRESSURE` has a range) and area from TOUCH_MAJOR. eglfs needs DRM master, so it can't run inside a Wayland session.

### Cited Findings
- Qt Wayland client (`dev`, now in qtbase at `src/plugins/platforms/wayland/qwaylandinputdevice.cpp`):
  - `tp.area = QRectF(0, 0, 8, 8); ... tp.area.moveCenter(globalPosition);`
  - `tp.pressure = tp.state == QEventPoint::Released ? 0 : 1;`
  - It implements only `touch_down/up/motion/cancel/frame`, with no `touch_shape`/`touch_orientation` handler.
  - It binds wl_seat at `qMin(version, 10)`.
  - Qt 6.8 (`qtwayland/6.8/src/client/qwaylandinputdevice.cpp`) has the same code, with `qMin(version, 9)`.
  - — [qtbase dev qwaylandinputdevice.cpp](https://github.com/qt/qtbase/blob/dev/src/plugins/platforms/wayland/qwaylandinputdevice.cpp), [qtwayland 6.8](https://github.com/qt/qtwayland/blob/6.8/src/client/qwaylandinputdevice.cpp)
- Qt xcb/XInput2 (`qxcbconnection_xi2.cpp`):
  - It recognises valuators `AbsMTPositionX/Y`, `AbsMTTouchMajor`, `AbsMTTouchMinor`, `AbsMTOrientation` and `AbsMTPressure`/`AbsPressure`, and sets `touchPoint.pressure = valuatorNormalized` and the area from major/minor.
  - If no pressure valuator exists, pressure is -1.0 initially.
  - — [qtbase qxcbconnection_xi2.cpp](https://github.com/qt/qtbase/blob/dev/src/plugins/platforms/xcb/qxcbconnection_xi2.cpp)
- Qt evdevtouch (`src/platformsupport/input/evdevtouch/qevdevtouchhandler.cpp`):
  - It handles ABS_MT_TOUCH_MAJOR, which becomes `tp.area = QRectF(0,0,maj,maj)` (circular, no minor or orientation).
  - It handles ABS_MT_PRESSURE/ABS_PRESSURE. The pressure range comes **only from `EVIOCGABS(ABS_PRESSURE)`**. If min and max are both 0, pressure is reported as 1/0, otherwise it is normalised.
  - It recognises the ABS_MT_TOOL_TYPE values finger, pen and palm.
  - Spec options are `rotate=90|180|270`, `invertx` and `inverty`, with the device path in the colon-separated spec.
  - It test-grabs with `EVIOCGRAB` and warns "The device is grabbed by another process. No events will be read." It doesn't hold the grab: it grabs and releases immediately.
  - It uses mtdev when built with it.
  - No SYN_DROPPED handling was found by grep.
  - — [qtbase qevdevtouchhandler.cpp](https://github.com/qt/qtbase/blob/dev/src/platformsupport/input/evdevtouch/qevdevtouchhandler.cpp)

### Inferences
- PySide6 on Wayland never gets real pressure or ellipse data from touchscreens, whatever the hardware. This holds on all major compositors (section 2) and is also blocked in Qt itself.
- evdevtouch's pressure path needs `ABS_PRESSURE` to have a range. Type-B drivers that use `input_mt_report_pointer_emulation()` usually also declare ABS_PRESSURE when they declare ABS_MT_PRESSURE, but a device with only ABS_MT_PRESSURE would show binary pressure in Qt. Inferred from the code above.
- The evdevtouch plugin can in principle be loaded as a generic plugin (`QT_QPA_GENERIC_PLUGINS=evdevtouch:/dev/input/eventN`) under a Wayland platform. It would then produce a second, duplicate touch stream with screen-relative coordinates and no knowledge of the window position. That isn't a clean solution. **[unverified this session: whether the evdevtouch generic plugin works under the wayland QPA]**
- The X11 path only gets pressure and size when the X input driver passes them through as valuators. `xf86-input-evdev` did; `xf86-input-libinput`, the default today, exposes only the libinput data and so has no MT pressure. **[unverified this session]**

### Gaps
- Qt's `QT_QPA_EVDEV_TOUCHSCREEN_PARAMETERS` env-var name and the eglfs docs page were not fetched. The env var is the documented way to pass the spec string parsed above **[unverified]**: https://doc.qt.io/qt-6/embedded-linux.html

## 4. Reading evdev directly alongside a Wayland session

### Takeaway
Run the GUI fullscreen on the touch display. A small native helper then opens `/dev/input/eventN` read-only, without grabbing, parses protocol B (with libevdev, or by hand plus SYN_DROPPED resync), maps device coordinates to the fullscreen surface by normalising against the axis min/max (plus rotation), and pushes contact frames to Python. The GUI should ignore its own Qt touch events over the playing surface, to avoid double input, rather than grab the device. Grabbing blinds the compositor.

### Cited Findings
- Qt evdevtouch treats a grabbed device as unusable ("No events will be read") and so doesn't keep a grab. This confirms that EVIOCGRAB is exclusive to one reader. — [qevdevtouchhandler.cpp](https://github.com/qt/qtbase/blob/dev/src/platformsupport/input/evdevtouch/qevdevtouchhandler.cpp)
- libevdev handles SYN_DROPPED resync, including the per-slot MT state. — [libevdev SYN_DROPPED](https://www.freedesktop.org/software/libevdev/doc/latest/syn_dropped.html)
- python-evdev 2.0.0 was released 2026-08-23 on PyPI ("Bindings to the Linux input handling subsystem"). — [PyPI evdev](https://pypi.org/project/evdev/)
- iptsd (Surface) already shows the uinput-and-MT pattern in userspace. — [iptsd touch.hpp](https://github.com/linux-surface/iptsd/blob/master/src/apps/daemon/touch.hpp)
- Android's `MotionEvent.AXIS_TOUCH_MAJOR` is in display pixels on touch screens, which makes a remote Android surface easier to map than raw evdev. — [Android MotionEvent](https://developer.android.com/reference/android/view/MotionEvent)

### Inferences (design guidance; the facts behind them are **[unverified this session]** unless cited above)
- **Permissions**:
  - `/dev/input/event*` is normally `root:input 0660`. Adding the user to the `input` group gives read access to all input devices, keyboards included, which is a keylogger-class privilege.
  - A narrower option is a udev rule matching the touch device (`ATTRS{name}=="..."` or VID/PID) that sets `TAG+="uaccess"`. systemd-logind then grants the active seat user an ACL. The rule must sort before `73-seat-late.rules`, for example as `70-…rules`.
  - logind's `TakeDevice()` D-Bus call is reserved for the session controller (the compositor), so an app can't use it.
- **EVIOCGRAB**: grabbing (ioctl arg 1) gives one fd exclusive delivery, and the compositor then sees no touch at all. Not grabbing means both the compositor/Qt and the helper see every contact. Keep both, and make the QML playing area ignore Qt touch events (`TouchHandler`/`MultiPointTouchArea` disabled on the playing surface), using Qt input only for UI chrome. libinput itself also grabs nothing by default.
- **Coordinate mapping**:
  - Normalise `(x - min)/(max - min)` from `EVIOCGABS(ABS_MT_POSITION_X/Y)`.
  - Apply the output rotation and the libinput calibration matrix (udev property `LIBINPUT_CALIBRATION_MATRIX`) yourself, because libinput doesn't share them.
  - With several monitors, the compositor maps the touch device to one output (sway `map_to_output`, KWin settings). Your helper must make the same choice.
  - Wayland gives clients no global window position, so run the instrument **fullscreen on the touch output** (`QWindow::showFullScreen()` on the right `QScreen`). Device-normalised coordinates then equal window-normalised ones. With fractional scaling, map to logical surface size, not pixels.
- **Library choice**:
  - libevdev (C, MIT) handles state, SYN_DROPPED and MT slots, and is the safest choice.
  - A raw `read()` of `struct input_event` (24 bytes on 64-bit) is trivial, but you must then do the resync yourself (EVIOCGMTSLOTS per code).
  - python-evdev is fine for prototyping but costs GIL and per-event Python allocation.
  - The Rust crate `evdev` (pure Rust) or a C helper with libevdev are both small. Expose either with a C ABI through ctypes or cffi (no build step from Python), or with PyO3 (needs maturin or a build step).
  - Run the reader in its own thread. On each SYN_REPORT, compute the MPE messages directly in native code and send them to ALSA, so the GIL and the Qt event loop stay off the hot path. Hand only display updates to QML.
- **Latency**: evdev adds nothing beyond the controller's report rate. Many USB HID touchscreens report at about 100–200 Hz, so 5–10 ms is inherent. A native thread writing straight to the ALSA sequencer adds well under 1 ms. Measure with `evtest` timestamps (`input_event.time`) against ALSA output timestamps.

### Gaps
- No primary sources were fetched this session for logind ACL rule ordering, the `uaccess` mechanism, EVIOCGRAB kernel semantics, or concrete touchscreen report rates. These should be cited from the systemd docs (https://www.freedesktop.org/software/systemd/man/latest/sd-login.html, https://github.com/systemd/systemd/blob/main/src/login/70-uaccess.rules.in) and the kernel `evdev.c` before they are relied on.

## 5. Hardware that reports pressure or contact size on Linux

### Takeaway
Real **per-touch contact ellipse** comes from Microsoft Surface (via iptsd: TOUCH_MAJOR/MINOR plus orientation, no pressure), Apple Magic Trackpads (pressure plus major/minor plus orientation), Synaptics RMI4 and Elan touchpads, Wacom touch, and Atmel maXTouch and Elan touchscreens. **Real pressure** on a *screen* is rare. Reliable pressure on Linux comes from **pens** (Wacom, Surface pen) and **force-sensing trackpads** (Magic Trackpad 2/3). An Android phone or tablet as a remote surface gives normalised pressure and size per pointer (often approximated from contact area).

### Cited Findings
- **Surface (IPTS/ITHC, linux-surface)**:
  - The touchscreen sends a heatmap, and userspace `iptsd` runs blob detection on it (threshold "ActivationThreshold", size and orientation stability thresholds).
  - It emits an MT uinput device with ABS_MT_POSITION_X/Y (0..9600/0..7200), **ABS_MT_TOUCH_MAJOR/MINOR** (0..12000 diagonal-scaled), **ABS_MT_ORIENTATION** (0..180) and at most 16 contacts. No ABS_MT_PRESSURE is set up for touch.
  - — [iptsd touch.hpp](https://github.com/linux-surface/iptsd/blob/master/src/apps/daemon/touch.hpp), [iptsd.conf](https://github.com/linux-surface/iptsd/blob/master/etc/iptsd.conf)
- **Apple trackpads**: `hid-magicmouse.c` (Magic Trackpad) declares PRESSURE, TOUCH_MAJOR/MINOR and ORIENTATION. `bcm5974.c` (older built-in MacBook trackpads) declares TOUCH_MAJOR/MINOR, WIDTH_MAJOR and ORIENTATION, with no MT pressure. — [hid-magicmouse.c](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-magicmouse.c), [bcm5974.c](https://github.com/torvalds/linux/blob/master/drivers/input/mouse/bcm5974.c)
- **Laptop touchpads**: Synaptics RMI4 declares PRESSURE, TOUCH_MAJOR/MINOR, ORIENTATION and TOOL_TYPE. Elantech PS/2 declares PRESSURE and TOUCH_MAJOR. libinput documents that most touchpads support only one of pressure or touch size. — [rmi_2d_sensor.c](https://github.com/torvalds/linux/blob/master/drivers/input/rmi4/rmi_2d_sensor.c), [elantech.c](https://github.com/torvalds/linux/blob/master/drivers/input/mouse/elantech.c), [libinput touchpad pressure](https://wayland.freedesktop.org/libinput/doc/latest/touchpad-pressure.html)
- **Wacom**: touch (wacom_wac.c) declares TOUCH_MAJOR/MINOR, WIDTH_MAJOR and ORIENTATION, which covers contact size but not MT pressure. — [wacom_wac.c](https://github.com/torvalds/linux/blob/master/drivers/hid/wacom_wac.c)
- **Chromebook-class touchscreens**: Atmel maXTouch declares PRESSURE, TOUCH_MAJOR, ORIENTATION, DISTANCE and TOOL_TYPE. Elan elants_i2c declares PRESSURE, TOUCH_MAJOR and TOOL_TYPE. — [atmel_mxt_ts.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/atmel_mxt_ts.c), [elants_i2c.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/elants_i2c.c)
- **Raspberry Pi**:
  - The original 7" display uses an FT5406-type controller (edt-ft5x06 or the firmware `raspberrypi-ts` driver), which is X/Y only.
  - Touch Display 2 (5"/7") uses a **Goodix GT911** according to a Microchip app note. Goodix gives TOUCH_MAJOR/WIDTH_MAJOR and no pressure.
  - The 10" Touch Display 2 gets mainline support in Linux 7.4 and uses an Ilitek IL79600A *panel* controller; its touch controller was not confirmed.
  - — [dri-devel 2021 RPi 7" touch](https://lists.freedesktop.org/archives/dri-devel/2021-December/334400.html), [Microchip GT911 note](https://onlinedocs.microchip.com/oxy/GUID-15A5CAD4-306B-48B0-B36B-F854E50EF7D1-en-US-1/GUID-078E56A7-8108-445B-9B74-A920F2740064.html), [Phoronix Linux 7.4](https://www.phoronix.com/news/Linux-74-RPi-10-Touch-Display-2), [RPi Touch Display 2 docs](https://www.raspberrypi.com/documentation/accessories/touch-display-2.html), [goodix.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/goodix.c), [edt-ft5x06.c](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/edt-ft5x06.c)
- **Android as a remote surface**:
  - `AXIS_PRESSURE` is "normalized to a range from 0 (no pressure at all) to 1 (normal pressure), although values higher than 1 may be generated depending on the calibration".
  - `AXIS_SIZE` is "approximate ... normalized ... although it is not a linear scale".
  - `AXIS_TOUCH_MAJOR` is in display pixels, and `AXIS_ORIENTATION` is in radians from -π/2 to π/2.
  - ACTION_MOVE batches samples, which you read with `getHistorical*`.
  - — [Android MotionEvent](https://developer.android.com/reference/android/view/MotionEvent)
- **USB touch monitors**: these are normally hid-multitouch. Pressure and size depend on the HID descriptor (Tip Pressure, Width/Height usages). — [hid-multitouch.c](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-multitouch.c)

### Inferences
- For a touchscreen MPE instrument, **contact size (TOUCH_MAJOR) is the realistic pressure proxy** on Surface, Goodix, Atmel, Elan and many HID panels. A finger flattens as you press harder. Calibrate it per user, from the baseline size at note-on.
- Most Android capacitive phones derive `getPressure()` from contact area, not a force sensor (true force touch was rare and has been dropped). It is still per-pointer and continuous, so it is a practical expressive source over USB (adb reverse/TCP) or Wi-Fi with OSC/UDP. **[unverified this session: "derived from area"]**
- A Magic Trackpad 2 (force-sensing) is probably the best "real pressure plus size plus orientation" multitouch surface on Linux, but it is a trackpad, not a screen.

### Gaps
- Not verified this session:
  - whether the Surface pen has pressure through iptsd/uinput (it is expected to, as a tablet device);
  - how linear and noisy Magic Trackpad pressure on Linux is;
  - concrete USB monitor models that send Tip Pressure.
- No list was found of current Android devices with a true force sensor.

## 6. MPE and MIDI output on Linux

### Takeaway
Use the **ALSA sequencer** from a native thread or through a thin Python binding. It is what PipeWire's MIDI bridge and most Linux synths and DAWs expose. Since kernel 6.5 it also carries UMP (MIDI 2.0), and MIDI 1.0 and 2.0 clients are converted transparently. Use MPE (MIDI 1.0) as the default output: MCM via RPN 6, member channels at ±48 semitones of pitch bend, and per-note pitch bend, channel pressure and CC74. Add MIDI 2.0 per-note pitch/controllers as an optional UMP output. libremidi has MIDI 1 and 2 on ALSA seq, PipeWire and JACK, plus Python bindings. python-alsa-midi and python-rtmidi are MIDI 1.0 options.

### Cited Findings
- **Kernel MIDI 2.0**: Linux 6.5 added CONFIG_SND_UMP, SND_UMP_LEGACY_RAWMIDI, SND_SEQ_UMP, SND_SEQ_UMP_CLIENT and SND_USB_AUDIO_MIDI_V2. UMP MIDI 1.0/2.0 sequencer clients use an extended event record. "MIDI 1.0 and MIDI 2.0 sequencer clients can connect freely, and the events are converted transparently." Later kernels add MIDI-CI support (6.8 docs). — [kernel MIDI 2.0 doc (6.5)](https://www.kernel.org/doc/html/v6.5/sound/designs/midi-2.0.html), [latest](https://docs.kernel.org/sound/designs/midi-2.0.html)
- **PipeWire 1.4.0** (2025-03-06):
  - UMP is the default MIDI container in the graph.
  - The ALSA seq bridge gained MIDI 1.0/2.0 support.
  - 1.4.1 restored compatibility with kernels and alsa-lib versions without UMP, and 1.4.4 added conversion to legacy MIDI in the seq bridge.
  - These come from secondary reports; the primary release notes were not fetched.
  - — [heise](https://heise.de/-10314034), [linuxiac 1.4](https://linuxiac.com/pipewire-1-4-delivers-broad-midi2-and-bluetooth-improvements/), [linuxiac 1.4.4](https://linuxiac.com/?p=170595)
- **libremidi**:
  - MIDI 2 on Linux through the ALSA sequencer API, which "requires kernel 6.5+ and latest libasound". You can send UMP to a MIDI-1 API with automatic conversion.
  - PipeWire and JACK UMP support "requires PipeWire v1.4+".
  - It has a Python binding (`bindings/python`), a network backend (MIDI 1 and UMP over OSC), and compatibility with ni-midi2 and cmidi2.
  - — [libremidi README](https://github.com/celtera/libremidi/blob/master/README.md)
- **python-alsa-midi** (PyPI `alsa-midi`, MIT): latest is 1.0.4 (2026-01-28). It is a "Python interface for ALSA MIDI sequencer" with sync and async clients, queues, direct ALSA API access, and a mido back-end. Its docs index shows no UMP section, so MIDI 1.0 only **[uncertain]**. — [PyPI alsa-midi](https://pypi.org/project/alsa-midi/), [docs](https://python-alsa-midi.readthedocs.io/en/latest/)
- **python-rtmidi** 1.5.8 was last released 2023-11-20 (MIT, RtMidi via Cython). **mido** 1.3.3 was released 2024-10-25. Both are MIDI 1.0 only. — [PyPI python-rtmidi](https://pypi.org/project/python-rtmidi/), [PyPI mido](https://pypi.org/project/mido/)
- **MPE spec v1.0** (MMA/AMEI, March 2018):
  - **Configuration (MCM)**:
    - The MCM is RPN 00 06: `[Bn 64 06] [Bn 65 00] [Bn 06 mm]`. Channel nibble n=0 is the Lower Zone master (ch 1) and n=F the Upper Zone master (ch 16). mm=0 turns MPE off, and mm=1..F is the member channel count.
    - In the Lower Zone, members count up from ch 2. In the Upper Zone, they count down from ch 15.
  - **Pitch bend**:
    - "When a receiver receives an MPE Configuration Message, it must set the Master Pitch Bend Sensitivity to ±2 semitones, and the Pitch Bend Sensitivity of the Member Channels to ±48 semitones."
    - Sensitivity is set with RPN 0, and the last value received on any member applies to all members of the zone.
  - **Pressure and timbre**: per-note pressure is Channel Pressure, and the third dimension is **CC #74**. Receivers must respond to both at the note and zone level.
  - **Note setup**:
    - Send the initial pitch bend, CC74 and pressure *before* Note On (example: `E2 2B 41`, `B2 4A 40`, `D2 00`, `92 3C 38`).
    - Channel Pressure must be set to zero immediately before Note On and Note Off.
    - Per-note control stops after Note Off, which allows fast channel reuse.
  - — [MPE spec v1.0 PDF](https://midimpe.neocities.org/rp53spec.pdf); MIDI 2.0 MPE Profile [M2-120-UM v2.0.3](https://amei-music.github.io/midi2.0-docs/amei-pdf/M2-120-UM_v2-0-3_MIDI_Polyphonic_Expression_Profile.pdf)

### Inferences
- **Which API from Python**: ALSA seq is the natural Linux choice. It has kernel-side routing and timestamping, and PipeWire bridges seq ports into its graph, so JACK/PipeWire-native clients still see them. JACK MIDI is only better when the app must be sample-accurate inside an audio graph, which a controller doesn't need. Sending from the native evdev thread with `snd_seq_event_output_direct()` (no queue) keeps latency low. **[unverified this session: function name, from the alsa-lib seq API]**
- **MIDI 2.0 alternative**:
  - UMP MIDI 2.0 channel voice messages include per-note pitch bend, registered and assignable per-note controllers, and poly pressure (32-bit). Per-note pitch is relative to the note number.
  - This removes MPE's one-note-per-channel juggling and the 7- and 14-bit resolution limits.
  - Few Linux synths consume MIDI 2.0 per-note data today, so ship MPE first. The kernel converts UMP to MIDI 1.0 for legacy clients, but per-note controllers don't map onto MPE automatically.
  - **[unverified this session: the per-note message list comes from the UMP spec M2-104-UM, not fetched]**
- Allocating member channels round-robin (least recently released) and resending the zone's RPN 0 on every member channel at startup gives the most robust behaviour with Surge XT, Vital and Bitwig. **[inference]**

### Gaps
- The official PipeWire 1.4 release notes were not fetched directly.
- No measured latency comparison of ALSA seq, JACK and PipeWire MIDI was found.
- The alsa-lib version that first shipped the UMP seq API (believed 1.2.10) was not verified.
- Whether python-alsa-midi or python-rtmidi gained UMP is unknown. python-rtmidi had no release after 2023-11.
