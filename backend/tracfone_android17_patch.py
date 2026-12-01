"""
tracfone_android17_patch.py  --  OPTIONAL ADD-ON (a separate file; no existing file is replaced)

What it fixes (all scenarios except 6, which has no restart):
  1. RESTART  - after a restart the script thought the phone was "fully booted" while it was still on the
                Android "Restarting..." screen (Android 17 stays there longer; adb still answers).  Every
                call of Axon.wait_for_device() now makes sure the phone REALLY rebooted first.  On a phone
                that has already rebooted the extra check costs nothing.
                Covers 2A, 2B, 3, 4, 5, 7, 8, 9A, 9B (they all wait for the reboot through that function).
  2. NOTIFICATION / "Background installation" screenshot - on Android 17 the shade got closed by the
                scroll-swipe (or the expand-tap opened the update page), so the screenshot showed the System
                update page.  The shade is now re-opened when that happens, and the expand-tap uses the right
                edge of the whole notification card when the text box is narrow.
                Covers the Target -> Dummy shade shots and the Source -> Target / Scenario 4
                "Background installation" shot.
  3. The "update complete" notification check no longer crashes on an empty screen read right after a reboot.

ANDROID VERSION: the patch checks the connected phone (adb getprop ro.build.version.release) the first time it
is needed and only works on Android 17 or newer.  On Android 15 / 16 (or older) every patched step simply
runs the ORIGINAL code, exactly as before.  Override for testing:  set TRACFONE_ANDROID17_PATCH=on  (always
patched) or =off  (never patched); default is auto.

How it is loaded: ONE optional line at the end of tracfone_wifi_backend.py (installed by
    python tracfone_android17_patch.py --install
and removed by --uninstall).  Every other scenario file imports tracfone_wifi_backend, so that single line
activates the patch for all of them.  If this file is missing or fails, the line prints a note and the
original behaviour continues unchanged.  Each part below is skipped automatically when the target
file already contains the same fix.
"""
import inspect
import os
import re
import sys
import time
from xml.etree import ElementTree as ET

MARKER_BEGIN = "# --- Android 17 add-on patch (optional separate file; delete this block to remove) ---"
MARKER_LINES = [
    MARKER_BEGIN,
    "try:",
    "    import tracfone_android17_patch as _a17patch; _a17patch.apply(sys.modules[__name__])",
    "except Exception as _a17err:",
    "    print(f\"(Android 17 patch not loaded: {_a17err})\")",
]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _adb_text(ax, cmd):
    try:
        return (ax.adb(cmd).stdout or "")
    except Exception:
        return ""


def _uptime(ax):
    try:
        return float(_adb_text(ax, "shell cat /proc/uptime").split()[0])
    except Exception:
        return None


def _wait_screen_ready(ax, size_timeout=60, prop_timeout=20):
    """After a reboot the first adb answers can be empty for a few seconds."""
    end = time.time() + size_timeout
    while time.time() < end:
        if re.search(r"\d+\s*x\s*\d+", _adb_text(ax, "shell wm size")):
            break
        time.sleep(3)
    end = time.time() + prop_timeout
    while time.time() < end:
        if re.match(r"\d+", _adb_text(ax, "shell getprop ro.build.version.release").strip()):
            break
        time.sleep(2)


# ---------------------------------------------------------------------------
# Android version gate: the patch is ON only for Android 17+
# ---------------------------------------------------------------------------
_VERSION_CACHE = {}          # serial -> True (Android 17+) / False


def _is_android17(ax):
    mode = os.environ.get("TRACFONE_ANDROID17_PATCH", "auto").strip().lower()
    if mode in ("on", "1", "true", "yes"):
        return True
    if mode in ("off", "0", "false", "no"):
        return False
    key = getattr(ax, "TARGET_SERIAL", None) or "_"
    if key in _VERSION_CACHE:
        return _VERSION_CACHE[key]
    rel = _adb_text(ax, "shell getprop ro.build.version.release").strip()
    found = re.match(r"(\d+)", rel)
    if found:
        major = int(found.group(1))
        result = major >= 17
    else:
        sdk = re.match(r"(\d+)", _adb_text(ax, "shell getprop ro.build.version.sdk").strip())
        if not sdk:
            return True              # cannot tell right now (phone busy rebooting): do not cache, keep the fix ON
        major = rel or f"SDK {sdk.group(1)}"
        result = int(sdk.group(1)) >= 37
    _VERSION_CACHE[key] = result
    if result:
        print(f"🩹 Android {major} detected - Android 17 patch is ON for this phone.")
    else:
        print(f"ℹ️ Android {major} detected - Android 17 patch is OFF (original behaviour).")
    return result


def _gate(ax, original, patched):
    """Use the patched step only on Android 17+, otherwise the original one."""
    def wrapper(*a, **k):
        if _is_android17(ax):
            return patched(*a, **k)
        return original(*a, **k)
    wrapper.__name__ = getattr(original, "__name__", "wrapper")
    wrapper.__doc__ = getattr(original, "__doc__", None)
    return wrapper


# ---------------------------------------------------------------------------
# 1) RESTART: make Axon.wait_for_device() wait for the REAL reboot
# ---------------------------------------------------------------------------
def _confirm_real_reboot(ax, orig_wait, state, u0, t0, watch_secs=45, reboot_timeout=420):
    """u0 = phone uptime read when wait_for_device() was called (None = phone already down, nothing to do).

    If the phone is still alive we watch it for up to `watch_secs`: when its shell stops answering (or its
    uptime goes back) it is rebooting, and we wait until it is really back.  If nothing happens it never
    rebooted (or already had) and we carry on."""
    if u0 is None:
        return False
    conf = state.get("confirmed")
    if conf is not None and abs((u0 - conf[1]) - (t0 - conf[0])) < 30:
        return False                                   # same boot session we already confirmed

    prev = u0
    none_run = 0
    seen = False
    end = time.time() + watch_secs
    while time.time() < end:
        up = _uptime(ax)
        if up is None:
            none_run += 1
            if none_run >= 2:
                seen = True
                break
        else:
            none_run = 0
            if up < prev - 5:
                seen = True
                break
            prev = up
        time.sleep(2)
    if not seen:
        return False

    print("⏳ Phone is still restarting - waiting for the real reboot to finish...")
    end = time.time() + reboot_timeout
    up = None
    while time.time() < end:
        up = _uptime(ax)
        if up is not None and up + 15 < u0 + (time.time() - t0):
            break
        time.sleep(3)
    else:
        print("⚠️ Could not confirm the reboot in time - continuing.")
        return False
    orig_wait()                                        # wait for the NEW boot to finish (boot_completed)
    _wait_screen_ready(ax)
    up2 = _uptime(ax)
    state["confirmed"] = (time.time(), up2 if up2 is not None else up)
    return True


def _patch_axon():
    import Axon as ax
    if getattr(ax, "_a17_patched", False):
        return True
    orig = ax.wait_for_device
    state = {"busy": False, "confirmed": None}

    def wait_for_device(*a, **k):
        if state["busy"]:
            return orig(*a, **k)
        state["busy"] = True
        try:
            u0 = _uptime(ax)
            t0 = time.time()
            if u0 is None or not _is_android17(ax):
                return orig(*a, **k)           # phone already down, or not Android 17: original behaviour
            result = orig(*a, **k)
            try:
                _confirm_real_reboot(ax, orig, state, u0, t0)
            except Exception as e:
                print(f"⚠️ (Android 17 restart check skipped: {e})")
            return result
        finally:
            state["busy"] = False

    ax.wait_for_device = wait_for_device
    ax._a17_patched = True
    return True


# ---------------------------------------------------------------------------
# 2) / 3) notification shade + update-complete notification (functions of tracfone_wifi_backend)
# ---------------------------------------------------------------------------
def _has(func, text):
    try:
        return text in inspect.getsource(func)
    except Exception:
        return False


def _patch_wifi_module(m):
    ax = m.ax
    done = []

    # ----- helpers (own copies, so this works whatever the file already contains) -----
    def shade_state():
        out = m._bsh("dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'", 20)
        if "NotificationShade" in out:
            return True
        if "Window{" in out:
            return False
        return None

    def ensure_shade_open(tries=2):
        for _ in range(tries):
            if shade_state() is not False:
                return True
            print("🔔 Notification shade is not open - opening it again...")
            ax.adb("shell cmd statusbar expand-notifications")
            time.sleep(2)
        return shade_state() is not False

    def row_bounds(root, target_node, screen_w, screen_h):
        parent = {c: p for p in root.iter() for c in p}
        cur = parent.get(target_node)
        while cur is not None:
            nums = list(map(int, re.findall(r"\d+", cur.attrib.get("bounds", ""))))
            if len(nums) == 4:
                if nums[3] - nums[1] > screen_h * 0.5:
                    return None
                if nums[2] - nums[0] >= screen_w * 0.8:
                    return nums
            cur = parent.get(cur)
        return None

    def narrow_tap_x(root, target, target_node, default_x):
        try:
            w, h = m.screen_size()
            if (target[2] - target[0]) < w * 0.8:
                row = row_bounds(root, target_node, w, h)
                if row:
                    return max(row[0] + 20, row[2] - 55)
        except Exception:
            pass
        return default_x

    # ----- Target -> Dummy: expand arrow tap -----
    if hasattr(m, "_tap_notification_expand_arrow") and not _has(m._tap_notification_expand_arrow, "_notification_row_bounds") \
            and not _has(m._tap_notification_expand_arrow, "row_bounds"):
        def _tap_notification_expand_arrow(required_text):
            """Expand one notification inline without opening its application."""
            try:
                root = ET.fromstring(ax.dump_ui())
            except ET.ParseError:
                return False
            target = None
            target_node = None
            for node in root.iter():
                text = ax.normalize_text(node.attrib.get("text", ""))
                desc = ax.normalize_text(node.attrib.get("content-desc", ""))
                if required_text and ax.normalize_text(required_text) in (text + " " + desc):
                    nums = list(map(int, re.findall(r"\d+", node.attrib.get("bounds", ""))))
                    if len(nums) == 4:
                        target = nums
                        target_node = node
                        break
            if target is None:
                return False
            for node in root.iter():
                desc = ax.normalize_text(node.attrib.get("content-desc", ""))
                if not any(k in desc for k in ("expand", "show more")):
                    continue
                nums = list(map(int, re.findall(r"\d+", node.attrib.get("bounds", ""))))
                if len(nums) != 4:
                    continue
                cy = (nums[1] + nums[3]) // 2
                if target[1] <= cy <= target[3]:
                    ax.adb(f"shell input tap {(nums[0] + nums[2]) // 2} {cy}")
                    time.sleep(2)
                    return True
            x = narrow_tap_x(root, target, target_node, max(target[0] + 20, target[2] - 55))
            y = (target[1] + target[3]) // 2
            ax.adb(f"shell input tap {x} {y}")
            time.sleep(2)
            return True
        m._tap_notification_expand_arrow = _gate(ax, m._tap_notification_expand_arrow, _tap_notification_expand_arrow)
        done.append("expand-arrow tap")

    # ----- Target -> Dummy: the shade screenshot -----
    if hasattr(m, "shot_shade") and not _has(m.shot_shade, "_ensure_shade_open") and not _has(m.shot_shade, "ensure_shade_open"):
        def shot_shade(label, required_text=None, max_scrolls=3, expand_required=False):
            """Expand notification shade; optionally find and inline-expand one notification."""
            ax.adb("shell cmd statusbar expand-notifications")
            time.sleep(2)
            ensure_shade_open()
            if required_text:
                found = False
                for attempt in range(max_scrolls + 1):
                    if m._find_notification_contains([required_text]):
                        print(f"🔔 Found '{required_text}' in notification shade.")
                        found = True
                        break
                    if attempt < max_scrolls:
                        print(f"↕️ Scrolling notification shade for '{required_text}' ({attempt + 1}/{max_scrolls})...")
                        m._swipe_notification_list_up()
                        ensure_shade_open()          # a swipe can close the shade when the list is short
                if not found:
                    print(f"❌ Required notification '{required_text}' not found in shade.")
                    ensure_shade_open()
                    m.snap(label + " (required notification not found)")
                else:
                    if expand_required:
                        if m._tap_notification_expand_arrow(required_text):
                            print(f"🔽 Expanded '{required_text}' notification inline.")
                        else:
                            print(f"⚠️ Could not locate the expand arrow for '{required_text}'.")
                        ensure_shade_open()
                    m.snap(label)
            else:
                m.snap(label)
            ax.adb("shell cmd statusbar collapse")
            time.sleep(1)
        m.shot_shade = _gate(ax, m.shot_shade, shot_shade)
        done.append("Target->Dummy shade shot")

    # ----- Source -> Target / Scenario 4: "Background installation" shot -----
    if hasattr(m, "shot_background_installation") and hasattr(m, "_expand_notification_in_root") \
            and not _has(m.shot_background_installation, "_ensure_shade_open") \
            and not _has(m.shot_background_installation, "ensure_shade_open"):
        def _expand_notification_in_root(root, needle):
            target = None
            target_node = None
            for n in root.iter("node"):
                if needle in (m._cc_norm(n.attrib.get("text")) + " " + m._cc_norm(n.attrib.get("content-desc"))):
                    nums = list(map(int, re.findall(r"\d+", n.attrib.get("bounds", ""))))
                    if len(nums) == 4:
                        target = nums
                        target_node = n
                        break
            if target is None:
                return False
            for n in root.iter("node"):
                desc = m._cc_norm(n.attrib.get("content-desc"))
                if not any(k in desc for k in ("expand", "show more")):
                    continue
                nums = list(map(int, re.findall(r"\d+", n.attrib.get("bounds", ""))))
                if len(nums) != 4:
                    continue
                cy = (nums[1] + nums[3]) // 2
                if target[1] <= cy <= target[3]:
                    ax.adb(f"shell input tap {(nums[0] + nums[2]) // 2} {cy}")
                    time.sleep(2)
                    return True
            x = narrow_tap_x(root, target, target_node, max(target[0] + 20, target[2] - 55))
            y = (target[1] + target[3]) // 2
            ax.adb(f"shell input tap {x} {y}")
            time.sleep(2)
            return True

        def shot_background_installation(label=m.BACKGROUND_LABEL, max_wait=m.BACKGROUND_WAIT_SECS):
            taken = False
            try:
                end = time.time() + max_wait
                found = False
                root = None
                ui_readable = True
                while True:
                    while time.time() < end and not m._notification_present(m.BACKGROUND_NEEDLE):
                        print("⏳ Waiting for the 'Background installation' notification to appear...")
                        m.wake()
                        time.sleep(3)
                    ax.adb("shell cmd statusbar expand-notifications")
                    time.sleep(2)
                    ensure_shade_open()
                    for attempt in range(4):
                        root = m._fresh_dump(retries=2)
                        if root is None:
                            ui_readable = False
                            break
                        if m._root_contains(root, m.BACKGROUND_NEEDLE):
                            found = True
                            print(f"🔔 Found '{m.BACKGROUND_NEEDLE}' in the notification shade.")
                            break
                        if attempt < 3:
                            print(f"↕️ Scrolling notification shade for '{m.BACKGROUND_NEEDLE}' ({attempt + 1}/3)...")
                            m._swipe_notification_list_up()
                            ensure_shade_open()      # a swipe can close the shade when the list is short
                    if found or not ui_readable or time.time() >= end:
                        break
                    print("   'Background installation' not visible in the shade yet - trying again...")
                    ax.adb("shell cmd statusbar collapse")
                    time.sleep(2)
                if found:
                    if _expand_notification_in_root(root, m.BACKGROUND_NEEDLE):
                        print("🔽 Expanded the 'Background installation' notification inline.")
                    ensure_shade_open()
                    taken = True
                    m.snap(label)
                else:
                    why = "UI could not be read" if not ui_readable else "notification not found"
                    print(f"⚠️ {why} — taking the notification-shade screenshot anyway.")
                    ensure_shade_open()
                    taken = True
                    m.snap(label + " (notification not found)")
            except Exception as e:
                print(f"💥 Background installation step error: {e}")
                if not taken:
                    m.snap(label + " (error)")
            finally:
                try:
                    ax.adb("shell cmd statusbar collapse")
                    time.sleep(1)
                except Exception:
                    pass

        m._expand_notification_in_root = _gate(ax, m._expand_notification_in_root, _expand_notification_in_root)
        m.shot_background_installation = _gate(ax, m.shot_background_installation, shot_background_installation)
        done.append("Background installation shot")

    # ----- update-complete notification: an empty screen read must not crash -----
    if hasattr(m, "wait_update_complete_notification") \
            and not _has(m.wait_update_complete_notification, "broken dump") \
            and _has(m.wait_update_complete_notification, "ET.fromstring(ax.dump_ui())") \
            and "update_done" in inspect.getsource(m.wait_update_complete_notification):
        def wait_update_complete_notification(timeout=1800):
            print("🔔 Watching the notification shade for the update-complete notification...")
            start = time.time()
            while True:
                ax.adb("shell cmd statusbar expand-notifications")
                time.sleep(2)
                try:
                    root = ET.fromstring(ax.dump_ui())
                except Exception:                    # empty / broken dump right after a reboot - try again
                    if time.time() - start > timeout:
                        print("⏰ Update-complete notification never appeared.")
                        m.snap("Update complete (timed out - current screen)")
                        return False
                    time.sleep(10)
                    continue
                for node in root.iter():
                    blob = ax.normalize_text(node.attrib.get("text", "") + " " +
                                             node.attrib.get("content-desc", ""))
                    if any(ax.normalize_text(k) in blob for k in m.K["update_done"]):
                        c = list(map(int, re.findall(r"\d+", node.attrib["bounds"])))
                        ax.adb(f"shell input tap {(c[0] + c[2]) // 2} {(c[1] + c[3]) // 2}")
                        time.sleep(2)
                        m.snap("Update complete")                          # 22
                        return True
                if time.time() - start > timeout:
                    print("⏰ Update-complete notification never appeared.")
                    m.snap("Update complete (timed out - current screen)")
                    return False
                time.sleep(10)
        m.wait_update_complete_notification = _gate(ax, m.wait_update_complete_notification, wait_update_complete_notification)
        done.append("update-complete check")

    # parts that are already built into tracfone_wifi_backend.py (an earlier edited file) work for EVERY Android
    # version - they are not part of this add-on, so they cannot be switched by the version check.
    native = []
    for attr, label in (("shot_shade", "shade shot"), ("shot_background_installation", "Background installation shot"),
                        ("_tap_notification_expand_arrow", "expand-arrow tap")):
        f = getattr(m, attr, None)
        if f is not None and (_has(f, "_ensure_shade_open") or _has(f, "_notification_row_bounds")):
            native.append(label)
    m._a17_native = native
    return done


# ---------------------------------------------------------------------------
# entry point used by the one-line hook in tracfone_wifi_backend.py
# ---------------------------------------------------------------------------
def apply(module=None):
    parts = []
    try:
        if _patch_axon():
            parts.append("restart check")
    except Exception as e:
        print(f"(Android 17 patch: restart part not loaded: {e})")
    if module is not None and not getattr(module, "_a17_patched", False):
        try:
            parts += _patch_wifi_module(module)
            module._a17_patched = True
        except Exception as e:
            print(f"(Android 17 patch: notification part not loaded: {e})")
    if parts:
        print("🩹 Android 17 patch loaded (works only on Android 17+): " + ", ".join(parts))
    native = getattr(module, "_a17_native", None) if module is not None else None
    if native:
        print("ℹ️ Already built into tracfone_wifi_backend.py (applies to all Android versions): " + ", ".join(native))
    return parts


# ---------------------------------------------------------------------------
# installer:  python tracfone_android17_patch.py --install | --uninstall | --check
# ---------------------------------------------------------------------------
def _wifi_backend_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "tracfone_wifi_backend.py")


def _read(path):
    with open(path, "rb") as f:
        raw = f.read()
    return raw.decode("utf-8"), ("\r\n" if b"\r\n" in raw else "\n")


def install():
    path = _wifi_backend_path()
    if not os.path.isfile(path):
        print(f"❌ {path} not found - put this file next to tracfone_wifi_backend.py")
        return 1
    text, nl = _read(path)
    if "tracfone_android17_patch" in text:
        print("✅ Already installed.")
        return 0
    guard = re.search(r'^if __name__ == "__main__":', text, re.M)
    block = nl.join(MARKER_LINES) + nl + nl
    if guard:
        new = text[:guard.start()] + block + text[guard.start():]
    else:
        new = text.rstrip() + nl + nl + block
    with open(path, "wb") as f:
        f.write(new.encode("utf-8"))
    print("✅ Installed: a 5-line block was added at the end of tracfone_wifi_backend.py "
          "(remove it any time with --uninstall, or with git).")
    return 0


def uninstall():
    path = _wifi_backend_path()
    text, nl = _read(path)
    pattern = (re.escape(MARKER_BEGIN) + r"\r?\n"
               r"try:\r?\n[^\n]*\r?\n"
               r"except Exception as _a17err:\r?\n[^\n]*\r?\n"
               r"(?:\r?\n)?")
    new, n = re.subn(pattern, "", text)
    if not n:
        print("Nothing to remove.")
        return 0
    with open(path, "wb") as f:
        f.write(new.encode("utf-8"))
    print("✅ Removed. tracfone_wifi_backend.py is back to how it was.")
    return 0


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "--check"
    if arg == "--install":
        sys.exit(install())
    if arg == "--uninstall":
        sys.exit(uninstall())
    path = _wifi_backend_path()
    ok = os.path.isfile(path) and "tracfone_android17_patch" in _read(path)[0]
    print("Installed." if ok else "Not installed. Run:  python tracfone_android17_patch.py --install")
