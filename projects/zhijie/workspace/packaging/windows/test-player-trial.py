"""试用包入口的隔离测试。使用临时文件和模拟构建，不安装、不访问公网。"""

from email.message import Message
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import player_trial as trial


ORIGIN = "https://control.trial.weavora.net"
RELAY = "10.20.30.40:40000"
NAME = "relay.trial.weavora.net"


def response(content, mime="text/html"):
    stream = BytesIO(content)
    stream.status = 200
    stream.headers = Message()
    stream.headers["Content-Type"] = mime
    return stream


class PlayerTrialTests(unittest.TestCase):
    def setUp(self):
        self.env = trial.settings(ORIGIN, RELAY, NAME)

    def test_canonical_origin_and_public_configuration_only(self):
        self.assertEqual(set(self.env.values()), {ORIGIN, RELAY, NAME})
        self.assertEqual(trial.settings(ORIGIN + ":8443", RELAY, NAME)[
            "ZHIJIE_PACKAGED_CONTROL_PLANE_ORIGIN"], ORIGIN + ":8443")
        for origin in ("", "http://127.0.0.1:8080", "https://127.0.0.1", "https://127.1",
                       "https://user@host.dev", "https://control.example.test", ORIGIN.upper(),
                       ORIGIN + "/", ORIGIN + ":443", ORIGIN + ":99999", ORIGIN + "?query",
                       ORIGIN + "#fragment", ORIGIN + "/join/index.html"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                trial.settings(origin, RELAY, NAME)

    def test_rejects_unusable_relay_pairs(self):
        for address in ("", "1.2.3.4:0", "127.0.0.1:99", "203.0.113.9:33",
                        "169.254.1.1:33", "10.0.0.2:0001", "relay:80", "224.0.0.1:22"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                trial.settings(ORIGIN, address, NAME)
        for name in ("", "localhost", NAME + ".", NAME + ":80", "10.0.0.2", "bad-.net"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                trial.settings(ORIGIN, RELAY, name)

    @patch.object(trial, "build_opener")
    def test_only_reads_the_two_public_resources(self, builder):
        index = (trial.JOIN / "index.html").read_bytes()
        script = (trial.JOIN / "invite-page.js").read_bytes()
        opener = builder.return_value
        opener.open.side_effect = [response(index), response(script, "application/javascript")]
        trial.check_invites(ORIGIN)
        self.assertIsInstance(builder.call_args.args[0], trial.NoRedirect)
        self.assertEqual([c.args[0] for c in opener.open.call_args_list],
                         [ORIGIN + "/join/index.html", ORIGIN + "/join/invite-page.js"])

    @patch.object(trial, "build_opener")
    def test_stale_mistyped_and_redirected_assets_fail(self, builder):
        index = (trial.JOIN / "index.html").read_bytes()
        for stream in (response(index + b"x"), response(index, "text/plain"),
                       trial.HTTPError(ORIGIN, 302, "Found", {}, BytesIO())):
            builder.return_value.open.side_effect = [stream]
            with self.assertRaises(ValueError):
                trial.check_invites(ORIGIN)

    @patch.object(trial, "check_builder")
    @patch.object(trial, "check_invites", side_effect=ValueError("wrong resource"))
    @patch.object(trial, "build")
    def test_failed_check_cannot_launch_build(self, build, _check, _doctor):
        with patch.object(trial.sys, "argv", ["trial", "build", "--origin", ORIGIN, "--relay", RELAY,
                                             "--relay-name", NAME]), patch("sys.stderr"):
            with self.assertRaises(SystemExit) as error:
                trial.main()
            self.assertEqual(error.exception.code, 1)
        build.assert_not_called()


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = trial.settings(ORIGIN, RELAY, NAME)
        self.installer = self.root / "target/release/bundle/nsis/织界_0.1.0_x64-setup.exe"
        self.installer.parent.mkdir(parents=True)
        self.installer.write_bytes(b"simulated NSIS fixture")
        self.sha = trial.digest(self.installer)
        self.report = {"sha256": self.sha, "productFiles": {}}
        self.output = self.root / "target/player-trials"
        self.output.mkdir()

    def test_archive_only_shares_the_installer_and_preserves_both_records(self):
        kit = trial.stage(self.installer, self.config, self.report, self.output)
        self.assertEqual(kit.name, self.sha)
        self.assertEqual([p.name for p in (kit / "player").iterdir()], [self.installer.name])
        self.assertEqual(trial.digest(kit / "player" / self.installer.name), self.sha)
        self.assertEqual(json.loads((kit / "organizer.json").read_text("utf-8"))["publicEndpoints"],
                         self.config)
        for group in "AB":
            form = kit / f"group-{group}.md"
            self.assertIn(self.sha, form.read_text("utf-8"))
            self.assertIn(f"组别 {group}", form.read_text("utf-8"))
        form.write_text("现场记录", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            trial.stage(self.installer, self.config, self.report, self.output)
        self.assertEqual(form.read_text("utf-8"), "现场记录")

    def test_replaced_installer_does_not_produce_a_kit(self):
        self.installer.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            trial.stage(self.installer, self.config, self.report, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    @patch.object(subprocess, "run")
    def test_stale_embedded_configuration_rejected_even_if_payload_matches(self, run):
        with patch.object(trial, "ROOT", self.root):
            for name, data in (("zhijie-shell.exe", ORIGIN), ("zhijie-helper.exe", RELAY + NAME)):
                binary = self.root / "target/release" / name
                binary.write_bytes(data.encode())
                self.report["productFiles"][name] = trial.digest(binary)
            run.return_value.stdout = json.dumps(self.report)
            self.assertEqual(trial.verify_payload(self.installer, self.config), self.report)
            for settings in (trial.settings(ORIGIN + ":8443", RELAY, NAME),
                             trial.settings(ORIGIN, RELAY[:-1] + "1", NAME),
                             trial.settings(ORIGIN, RELAY, "other.weavora.net")):
                with self.assertRaises(ValueError):
                    trial.verify_payload(self.installer, settings)

    @patch.object(subprocess, "run")
    def test_build_refuses_stale_installer_and_propagates_failure(self, run):
        conf = self.root / "desktop/shell/tauri.conf.json"
        conf.parent.mkdir(parents=True)
        conf.write_text('{"productName":"织界","version":"0.1.0"}', encoding="utf-8")
        with patch.object(trial, "ROOT", self.root), patch.object(trial, "BUNDLE", self.installer.parent), \
                patch.dict(os.environ, {"SystemRoot": str(self.root)}):
            with self.assertRaises(FileExistsError):
                trial.build(self.config)
            run.assert_not_called()
            self.installer.unlink()
            run.side_effect = subprocess.CalledProcessError(1, "mock build")
            with self.assertRaises(subprocess.CalledProcessError):
                trial.build(self.config)
            for key, value in self.config.items():
                self.assertEqual(run.call_args.kwargs["env"][key], value)
            self.assertFalse(list(self.output.iterdir()))


if __name__ == "__main__":
    unittest.main()
