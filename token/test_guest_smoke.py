"""Replay USB/IP readiness failures without running guest PAM on the host."""

import importlib.util
from itertools import repeat
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


spec = importlib.util.spec_from_file_location(
    "guest_smoke", Path(__file__).with_name("guest-smoke.py"),
)
guest_smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guest_smoke)

VHCI_UNAVAILABLE = (
    "usbip: error: open vhci_driver (is vhci_hcd loaded?)\n"
    "usbip: error: list imported devices\n"
)


class UsbipReadinessTest(unittest.TestCase):
    def run_smoke(self, port_replies):
        self.attached = False
        self.commands = []
        replies = iter(port_replies)

        def run(args, *, check, **kwargs):
            self.commands.append(args)
            status, output, error = 0, "", ""
            if args == ("usbip", "port"):
                status, error = next(replies, (0, ""))
                if self.attached:
                    output = "Port 08: <Port in Use>\n    -> usbip://127.0.0.1:3240/1-1\n"
            elif args[:2] == ("usbip", "attach"):
                self.attached = True
            elif args == ("usbip", "detach", "-p", "08"):
                self.attached = False
            elif args[:2] == ("usbip", "list"):
                output = "20a0:42d4\n"
            elif args == ("fido2-token", "-L") and self.attached:
                output = "/dev/hidraw0: vendor=0x1234, product=0x5678\n"
            elif args not in {("fido2-token", "-L"), ("modprobe", "vhci_hcd")}:
                self.fail(f"unexpected command: {args}")
            result = subprocess.CompletedProcess(args, status, output, error)
            if check:
                result.check_returncode()
            return result

        simulator = Mock()
        simulator.poll.return_value = None
        with (
            tempfile.TemporaryDirectory() as scratch,
            patch.object(guest_smoke, "POLKIT_STATE", Path(scratch) / "token"),
            patch.object(Path, "is_socket", return_value=True),
            patch.object(subprocess, "Popen", return_value=simulator),
            patch.object(subprocess, "run", side_effect=run),
        ):
            guest_smoke.smoke(Path("canokey-virtual"), "lab", polkit=True)

    def test_controller_not_ready_before_and_after_attach(self):
        with self.assertRaisesRegex(RuntimeError, "must be the virtual CanoKey"):
            self.run_smoke([(1, VHCI_UNAVAILABLE), (0, ""), (1, VHCI_UNAVAILABLE)])
        self.assertIn(("usbip", "detach", "-p", "08"), self.commands)
        self.assertFalse(self.attached)

    def test_controller_stays_unavailable(self):
        clock = Mock()
        clock.monotonic.side_effect = [0, 1, guest_smoke.VHCI_TIMEOUT]
        with patch.object(guest_smoke, "time", clock):
            with self.assertRaisesRegex(RuntimeError, r"vhci_hcd not ready .*open vhci_driver"):
                self.run_smoke(repeat((1, VHCI_UNAVAILABLE)))
        self.assertGreater(self.commands.count(("usbip", "port")), 1)
        self.assertNotIn(("usbip", "attach", "-r", "127.0.0.1", "-b", "1-1"), self.commands)

    def test_unrelated_port_failure_is_fatal_and_detaches(self):
        permission_error = "usbip: error: permission denied\n"
        with self.assertRaisesRegex(RuntimeError, "usbip port exited 1: .*permission denied"):
            self.run_smoke([(0, ""), (1, permission_error)])
        self.assertEqual(self.commands[-2:], [("usbip", "port"), ("usbip", "detach", "-p", "08")])
        self.assertFalse(self.attached)


if __name__ == "__main__":
    unittest.main()
