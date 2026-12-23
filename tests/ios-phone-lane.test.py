#!/usr/bin/env python3
"""Tests ios-phone-lane and ios-phone-gate together, with stub xtool and pymobiledevice3
that log what they were asked. No phone is touched. Run it from anywhere."""
import importlib.util
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

KIT = pathlib.Path(__file__).resolve().parent.parent
UDID = "00000000-0000000000000AAA"
STUB = r'''#!/usr/bin/env python3
import os, struct, sys, time
a = sys.argv[1:]
with open(os.environ["LOG"], "a") as f:
    print(os.path.basename(sys.argv[0]), *a, file=f)
if os.path.exists(os.environ["LOG"] + ".fail"):
    sys.exit("Device is not connected")
if a[:2] == ["ax.py", "ready"] and os.path.exists(os.environ["LOG"] + ".call"):
    sys.exit("CoreDeviceError: A phone or VoIP call is currently in progress on the device. (code 9022)")
if a[:2] == ["apps", "list"]:
    print('{"XTL-90AB.com.me.App": {}, "com.other.App": {}}')
if a[:2] == ["ax.py", "find"]:
    print(400, 800)
if "process-id-for-bundle-id" in a:
    print(77)
if "screenshot" in a:
    open(a[3], "wb").write(b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + struct.pack(">II", 800, 1600))
if a[1:3] == ["core-device", "user-interface-style"] and a[3] == "--userspace":
    print("light")
if a[:2] == ["dev", "build"]:
    os.makedirs("xtool/App.app", exist_ok=True)
    import plistlib
    plistlib.dump({"CFBundleIdentifier": "com.me.App"}, open("xtool/App.app/Info.plist", "wb"))
'''


class Lane(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t)
        for d in ("bin", "conf/ios-run", "proc", "venv", "app"):
            (self.t / d).mkdir(parents=True)
        for name in ("bin/xtool", "venv/pymobiledevice3", "venv/python3"):
            (self.t / name).write_text(STUB)
            (self.t / name).chmod(0o755)
        self.log = self.t / "log"
        self.log.touch()
        self.config()
        (self.t / "app/xtool.yml").touch()
        self.env = dict(os.environ, LOG=str(self.log), XDG_CONFIG_HOME=str(self.t / "conf"),
                        IOS_PHONE_SOCK=str(self.t / "s"), IOS_PHONE_PROC=str(self.t / "proc"),
                        IOS_PHONE_PMD3=str(self.t / "venv/pymobiledevice3"),
                        IOS_PHONE_XTOOL=str(self.t / "bin/xtool"), IOS_PHONE_AX="ax.py",
                        PATH=f"{self.t}/bin:{os.environ['PATH']}")
        self.gate = None

    def config(self, extra=""):
        (self.t / "conf/ios-run/config").write_text(
            f'PHONE_UDID="{UDID}"\nBUNDLE_PREFIX="com.me"\nPHONE_SCRATCH="scratch.test:11443"\n{extra}')

    def serve(self):
        self.gate = subprocess.Popen([sys.executable, KIT / "bin/ios-phone-gate"], env=self.env,
                                     stdout=subprocess.DEVNULL)
        self.addCleanup(self.gate.wait)
        self.addCleanup(self.gate.terminate)
        self.until(lambda: (self.t / "s").exists())

    def until(self, ok, what="waited too long"):
        for _ in range(200):
            if ok():
                return
            time.sleep(0.05)
        self.fail(what)

    def lane(self, *args, run="one", code=0):
        p = subprocess.run([sys.executable, KIT / "bin/ios-phone-lane", *args], text=True, capture_output=True,
                           env=dict(self.env, IOS_PHONE_LANE_DIR=str(self.t / f"lane-{run}")))
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def take(self, run="one"):
        self.lane("take", "--label", run, run=run)
        self.addCleanup(self.lane, "release", run=run)

    def process(self, pid, *argv, parent=1):
        d = self.t / "proc" / str(pid)
        d.mkdir()
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (d / "stat").write_text(f"{pid} (x) S {parent} 0")
        (d / "cwd").symlink_to("/work/monitor")

    def asked(self):
        return self.log.read_text()

    def test_no_service(self):
        self.assertIn("carry on without the phone", self.lane("take", code=69))

    def test_one_holder_at_a_time(self):
        self.serve()
        self.take("one")
        self.assertIn("busy: held by one", self.lane("take", run="two", code=75))
        self.assertIn("doesn't hold", self.lane("tap", "1", "1", run="two", code=1))
        self.lane("release")
        self.until(lambda: "free" in self.lane("status"))
        self.take("two")

    def test_another_runs_token_is_refused(self):
        self.serve()
        self.take("one")
        (self.t / "lane-two").mkdir()
        (self.t / "lane-two/token").write_text("0" * 32)
        self.assertIn("doesn't hold", self.lane("shot", str(self.t / "x"), run="two", code=1))

    def test_the_hold_ends_with_its_process(self):
        self.serve()
        self.take()
        os.kill(int((self.t / "lane-one/pid").read_text()), 9)
        self.until(lambda: "free" in self.lane("status"))

    def test_an_idle_hold_ends(self):
        self.config("PHONE_IDLE_MIN=0.01\n")
        self.serve()
        self.take()
        self.until(lambda: "free" in self.lane("status"))
        self.assertIn("doesn't hold", self.lane("items", code=1))

    def test_busy_while_a_session_uses_the_phone(self):
        self.process(4242, "/usr/bin/python3", "/v/pymobiledevice3", "developer", "dvt", "launch", "--udid", UDID, "x")
        self.serve()
        self.assertIn("busy: in use by pymobiledevice3 (pid 4242) in /work/monitor", self.lane("take", code=75))
        shutil.rmtree(self.t / "proc/4242")
        self.take()

    def test_busy_while_an_app_has_the_microphone(self):
        call = pathlib.Path(str(self.log) + ".call")
        call.touch()
        self.serve()
        self.assertIn("busy: an app on the phone has a call or the microphone open", self.lane("status"))
        self.assertIn("busy: an app on the phone has a call or the microphone open", self.lane("take", code=75))
        call.unlink()
        self.assertEqual(self.lane("status"), "free\n")
        self.take()

    def test_busy_when_the_phone_does_not_answer(self):
        pathlib.Path(str(self.log) + ".fail").touch()
        self.serve()
        self.assertIn("Device is not connected", self.lane("take", code=75))

    def test_another_phone_or_a_build_is_not_a_user(self):
        self.process(1, "pymobiledevice3", "syslog", "live", "--udid", "00000000-0000000000000BBB")
        self.process(2, "xtool", "dev", "build")
        self.process(3, "pymobiledevice3", "usbmux", "list")
        self.process(4, "vim", "ios-phone.md")
        self.serve()
        self.take()

    def test_run_builds_installs_and_opens(self):
        self.serve()
        self.take()
        self.lane("run", str(self.t / "app"))
        self.assertIn(f"xtool install --udid {UDID} ", self.asked())
        self.assertIn("dvt launch XTL-90AB.com.me.App", self.asked())
        self.lane("launch", "RIG=1")
        self.assertIn("--env RIG=1", self.asked())
        self.lane("release")
        self.until(lambda: "dvt kill 77" in self.asked())

    def test_the_open_app_is_closed_before_an_install(self):
        self.serve()
        self.take()
        self.lane("run", str(self.t / "app"))
        asked = self.asked()
        self.assertIn("dvt kill 77", asked)
        self.assertLess(asked.index("dvt kill 77"), asked.index("xtool install"))

    def test_only_your_own_apps(self):
        app = self.t / "Bad.app"
        app.mkdir()
        (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.bank.App"}))
        self.serve()
        self.take()
        self.assertIn("isn't one of yours", self.lane("install", str(app), code=1))
        self.assertNotIn("xtool install", self.asked())
        self.assertIn("nothing installed", self.lane("launch", code=1))

    def test_points_are_the_screenshots_pixels(self):
        self.serve()
        self.take()
        self.lane("tap", "799", "0")
        self.assertIn("universal-hid-service tap 65535 0", self.asked())
        self.assertIn("off the screen", self.lane("tap", "800", "0", code=2))
        self.lane("tap", "-1", "0", code=2)

    def test_shot_type_press_and_look(self):
        self.serve()
        self.take()
        self.lane("shot", str(self.t / "a.png"))
        self.assertTrue((self.t / "a.png").read_bytes().startswith(b"\x89PNG"))
        self.lane("type", "a:1")
        self.assertIn("python3 ax.py type a:1", self.asked())
        self.lane("type", "--udid", code=2)
        self.lane("press", "Pair")
        self.assertIn("python3 ax.py find Pair", self.asked())
        self.assertIn("universal-hid-service tap 32808 32787", self.asked())
        self.lane("look", "dark")
        self.lane("release")
        self.until(lambda: "user-interface-style light" in self.asked(), "the look wasn't put back")

    def test_the_phones_error_is_said(self):
        self.serve()
        self.take()
        pathlib.Path(str(self.log) + ".fail").touch()
        self.assertIn("Device is not connected", self.lane("items", code=1))

    def test_address(self):
        self.assertEqual(self.lane("address"), "scratch.test:11443\n")


class Highlight(unittest.TestCase):
    """The place of an element, from the screen with and without its highlight. Needs Pillow,
    which pymobiledevice3's Python has; skipped without it."""

    def setUp(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("no Pillow: run it with ~/pymobile3-venv/bin/python3")
        spec = importlib.util.spec_from_file_location("ax", KIT / "share/tools/ios-phone-ax.py")
        self.ax = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ax)
        self.plain = Image.new("RGB", (400, 800), "black")
        self.lit = self.plain.copy()
        self.draw = ImageDraw.Draw(self.lit)

    def test_the_rectangle(self):
        self.draw.rectangle((100, 200, 199, 259), fill="green")
        self.assertEqual(self.ax.highlighted(self.plain, self.lit), (100, 200, 200, 260))

    def test_a_clock_that_ticked_is_not_it(self):
        self.draw.rectangle((100, 200, 199, 259), fill="green")
        self.draw.rectangle((20, 10, 60, 24), fill="white")
        self.assertEqual(self.ax.highlighted(self.plain, self.lit), (100, 200, 200, 260))

    def test_no_highlight(self):
        self.assertIsNone(self.ax.highlighted(self.plain, self.lit))

    def test_labels(self):
        self.assertTrue(self.ax.matches("Pair", "Pair, Button"))
        self.assertFalse(self.ax.matches("Pair", "Pairing code"))


if __name__ == "__main__":
    unittest.main()
