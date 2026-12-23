#!/usr/bin/env python3
"""What is on an iPhone's screen, by label, through its accessibility inspector.

  ios-phone-ax.py list           one label a line
  ios-phone-ax.py find LABEL     "X Y", the middle of the element with that label, in a
                                 screenshot's pixels; the phone scrolls to it if it must
  ios-phone-ax.py type TEXT      type TEXT into the focused field
  ios-phone-ax.py ready          fail, with why, unless the phone takes touches now

ios-phone-gate runs it with pymobiledevice3's own Python; PYMOBILEDEVICE3_UDID names the
phone. The inspector gives no position and its "activate" does nothing in an app xtool
installed (iOS 27), so `find` has the phone highlight the element, and compares the screen
with and without the highlight.
"""
import asyncio
import os
import sys
import tempfile


def label(e):
    return (e.caption or e.spoken_description or "").replace("\n", " ").strip()


def matches(want, have):
    """A label as given, or followed by what VoiceOver adds after a comma ("Pair, Button")."""
    return have == want or have.startswith(want + ",")


def highlighted(plain, lit):
    """The rectangle (x0, y0, x1, y1) that differs between two pictures of a screen; None
    when there is none. The highlight changes every pixel of its rectangle, so each of its
    rows has one unbroken run of the same extent. Anything else that moved (a clock, a
    spinner) is smaller than that."""
    from PIL import ImageChops
    diff = ImageChops.difference(plain.convert("RGB"), lit.convert("RGB")).convert("L").point(lambda v: 255 * (v > 6))
    w, h = diff.size
    data, runs = diff.tobytes(), {}
    for y in range(h):
        row, best, x = data[y * w:(y + 1) * w], (0, 0), 0
        while (x := row.find(b"\xff", x)) >= 0:
            end = row.find(b"\0", x)
            end = w if end < 0 else end
            if end - x > best[1] - best[0]:
                best = (x, end)
            x = end
        if best[1] - best[0] >= 12:
            runs.setdefault(best, []).append(y)
    if not runs:
        return None
    (x0, x1), rows = max(runs.items(), key=lambda r: (r[0][1] - r[0][0]) * len(r[1]))
    return (x0, rows[0], x1, rows[-1] + 1) if len(rows) >= 6 else None


async def picture():
    from PIL import Image
    with tempfile.TemporaryDirectory(prefix="ios-phone-") as d:
        p = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "pymobiledevice3", "developer", "dvt", "screenshot", f"{d}/s.png", "--userspace",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        if await p.wait():
            sys.exit("the phone gave no screenshot")
        with Image.open(f"{d}/s.png") as i:
            i.load()
            return i


async def type_text(text):
    """As pymobiledevice3's own `type`, but Shift goes down before its key: pressed together,
    iOS drops the Shift and types "3" for "#"."""
    from pymobiledevice3.remote.core_device.hid_service import ASCII_TO_HID, KEY_LEFT_SHIFT, touch_session
    from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
    async with UserspaceRsdTunnel(serial=os.environ["PYMOBILEDEVICE3_UDID"]) as rsd, touch_session(rsd) as hid:
        keyboard = await hid.create_keyboard_service()
        await asyncio.sleep(0.5)             # iOS drops keys while it takes the keyboard in
        for ch in text:
            usage, shift = ASCII_TO_HID[ch]
            held = (KEY_LEFT_SHIFT,) if shift else ()
            for keys in (*([held] if shift else []), (*held, usage), *([held] if shift else []), ()):
                await hid.send_keyboard(keyboard, keys)
                await asyncio.sleep(0.04)
        await asyncio.sleep(0.5)             # and the last ones when it goes at once
    await asyncio.sleep(1)                   # the on-screen keyboard comes back


async def ready():
    """Open what a touch needs, and touch nothing. iOS refuses it while an app has a call or
    the microphone open."""
    from pymobiledevice3.remote.core_device.hid_service import touch_session
    from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
    try:
        async with UserspaceRsdTunnel(serial=os.environ["PYMOBILEDEVICE3_UDID"]) as rsd, touch_session(rsd):
            pass
    except Exception as e:
        sys.exit(f"{type(e).__name__}: {e}")


async def walk(audit, want):
    """The labels on the screen, and the place of the one wanted: None when it isn't there,
    "" when it is and showed no place."""
    seen = []
    await audit.set_show_visuals(want is not None)
    try:
        async for e in audit.iter_elements():
            seen.append(label(e))
            if want is not None and matches(want, seen[-1]):
                await asyncio.sleep(0.5)         # a scroll to it settles
                lit = await picture()
                await audit.set_show_visuals(False)
                await asyncio.sleep(0.3)
                box = highlighted(await picture(), lit)
                return seen, f"{(box[0] + box[2]) // 2} {(box[1] + box[3]) // 2}" if box else ""
    except TimeoutError:
        pass
    finally:
        await audit.set_show_visuals(False)
        await asyncio.sleep(0.1)
    return seen, None


async def main():
    if sys.argv[1:2] == ["type"] and len(sys.argv) == 3:
        return await type_text(sys.argv[2])
    if sys.argv[1:] == ["ready"]:
        return await ready()
    want = sys.argv[2] if sys.argv[1:2] == ["find"] and len(sys.argv) == 3 else None
    if want is None and sys.argv[1:] != ["list"]:
        sys.exit(__doc__)
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.accessibilityaudit import AccessibilityAudit
    lockdown = await create_using_usbmux(serial=os.environ["PYMOBILEDEVICE3_UDID"])
    # A sheet that is still sliding in, or a list being filled, is read again.
    for _ in range(3):
        async with AccessibilityAudit(lockdown) as audit:
            seen, at = await walk(audit, want)
        if at or (want is None and seen):
            break
        await asyncio.sleep(1)
    if not seen:
        sys.exit("the phone lists nothing on its screen")
    if want is None:
        print("\n".join(seen))
    elif at:
        print(at)
    elif at == "":
        sys.exit(f"{want!r} is there, but the phone showed no place for it")
    else:
        sys.exit(f"nothing labelled {want!r} on the screen; it has: {'; '.join(x for x in seen if x)}"[:1500])


if __name__ == "__main__":
    asyncio.run(main())
