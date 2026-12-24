"""No update commands or password dialogs are launched by these tests."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("app_updates", Path(__file__).with_name("updater.py"))
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.temp.cleanup)
        directory = Path(self.temp.name) / "state"
        self.paths = patch.multiple(up, STATE_DIR=directory, STATE_FILE=directory / "job.json",
                                    LOCK_FILE=directory / "job.lock", LOG_FILE=directory / "update.log")
        self.paths.start()
        self.addCleanup(self.paths.stop)
        # finish() would otherwise post real desktop notifications.
        notifier = patch.object(up, "notify")
        self.notify = notifier.start()
        self.addCleanup(notifier.stop)

    def fake_tool(self, name, body):
        tool = Path(self.temp.name) / name
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o755)
        return str(tool)

    def quiet_system(self, updater_body, sudo_body="exit 0", **extra):
        """Patch the real command paths with fakes; nothing privileged runs."""
        native = Path(self.temp.name) / "native.log"
        fakes = {"SUDO": self.fake_tool("fake-sudo", 'echo "$@" > "$(dirname "$0")/sudo-args"\n' + sudo_body),
                 "OMARCHY_UPDATE": [self.fake_tool("fake-omarchy-update", updater_body)],
                 "NATIVE_LOG": native}
        fakes.update(extra)
        return patch.multiple(up, **fakes)

    def test_system_command_is_omarchys_own_update(self):
        self.assertEqual(up.job_commands("system", "", ""), [["/usr/share/omarchy/bin/omarchy-update"]])

    def test_flatpak_command_argv_not_shell(self):
        self.assertEqual(up.job_commands("flatpak", "user", "org.example.App"),
                         [["/usr/bin/flatpak", "update", "--noninteractive", "-y", "--user", "org.example.App"]])

    def test_aur_single_package_noninteractive(self):
        argv = up.job_commands("aur", "", "brave-bin")[0]
        self.assertEqual(argv[:3], ["/usr/bin/yay", "-S", "--needed"])
        self.assertIn("--noconfirm", argv)
        self.assertEqual(argv[-1], "brave-bin")

    def test_all_runs_system_then_both_flatpak_installations(self):
        with patch.object(up, "FLATPAK", Path("/bin/sh")):
            cmds = up.job_commands("all", "", "")
        self.assertEqual(cmds[0], ["/usr/share/omarchy/bin/omarchy-update"])
        self.assertEqual([c[-1] for c in cmds[1:]], ["--user", "--system"])

    def test_reject_bad_actions_and_ids(self):
        for params in [("system", "user", ""), ("system", "", "vim"), ("flatpak", "root", "x.y"),
                       ("flatpak", "user", "x;touch /tmp/no"), ("flatpak", "user", "-weird"),
                       ("aur", "", "-Syu"), ("aur", "", "a b"), ("aur", "user", "brave-bin"),
                       ("aur", "", ""), ("all", "", "x"), ("pacman", "", "")]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                up.job_commands(*params)

    def test_start_rejects_non_aur_package_without_launch(self):
        with patch.object(up, "call", return_value=(1, "", "")) as mock:
            with self.assertRaisesRegex(ValueError, "AUR"):
                up.start("aur", "", "vim")
            self.assertEqual(mock.call_args.args[0], ["/usr/bin/pacman", "-Qmq", "vim"])

    def test_multi_step_job_stops_at_first_failure(self):
        marker = Path(self.temp.name) / "second-ran"
        cmds = [["/bin/sh", "-c", "exit 3"], ["/bin/sh", "-c", "touch " + str(marker)]]
        with patch.object(up, "job_commands", return_value=cmds):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 3)
        self.assertFalse(marker.exists())
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_empty_scans_not_errors(self):
        with patch.object(up, "call", side_effect=[(2, "", ""), (1, "", ""), (0, "[]", ""), (0, "[]", "")]):
            self.assertEqual(up.scan(), {"rows": [], "errors": [], "failed": [], "truncated": False})

    def test_system_scan_retries_once_with_private_db(self):
        with patch.object(up, "RETRY_DELAY", 0), \
                patch.object(up, "call", side_effect=[(1, "", "Cannot fetch updates"), (0, "vim 1 -> 2\n", ""),
                                                      (1, "", ""), (0, "[]", ""), (0, "[]", "")]) as mock:
            result = up.scan()
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["rows"][0]["name"], "vim")
        env = mock.call_args_list[0].args[2]
        self.assertEqual(env["CHECKUPDATES_DB"], str(up.STATE_DIR / "checkup-db"))

    def test_partial_scan_reports_failures(self):
        with patch.object(up, "RETRY_DELAY", 0), \
                patch.object(up, "call", side_effect=[(124, "", "Timed out"), (124, "", "Timed out"), (1, "", "AUR offline"),
                                                  (0, "{", ""), (0, "[]", "")]):
            result = up.scan()
        self.assertEqual(len(result["errors"]), 3)
        self.assertEqual(result["failed"], ["System", "AUR", "Flatpak user"])
        self.assertEqual(result["rows"], [])

    def test_mixed_scan_parses_safely(self):
        with patch.object(up, "call", side_effect=[(0, "vim 1 -> 2\nmalformed\n", ""),
                                                  (0, "brave-bin 1 -> 2 [10h]\n", ""),
                                                  (0, json.dumps([{"application_id": "org.example.App", "name": "Sample"},
                                                                  {"application_id": "bad;command"}]), ""),
                                                  (0, "[]", "")]):
            result = up.scan()
        self.assertEqual([r["source"] for r in result["rows"]], ["System", "AUR", "Flatpak user"])
        self.assertEqual(result["errors"], [])

    def test_start_rejects_unknown_flatpak_without_launch(self):
        with patch.object(up, "call", return_value=(1, "", "not installed")) as mock:
            with self.assertRaisesRegex(ValueError, "not installed"):
                up.start("flatpak", "user", "org.example.App")
            mock.assert_called_once()

    def test_start_does_not_launch_if_active(self):
        with patch.object(up, "unit_active", return_value=True), \
                patch.object(up, "call", return_value=(0, "", "")) as mock:
            self.assertIn("already running", up.start("flatpak", "user", "org.example.App")["error"])
            self.assertEqual(mock.call_count, 1)

    def test_flatpak_start_launches_user_service_without_terminal(self):
        with patch.object(up, "unit_active", return_value=False), patch.object(up, "call", return_value=(0, "ok", "")) as mock:
            self.assertTrue(up.start("flatpak", "user", "org.example.App")["started"])
        argv = mock.call_args.args[0]
        self.assertEqual(argv[0], "/usr/bin/systemd-run")
        self.assertIn("--user", argv)
        self.assertNotIn("--pty", argv)
        self.assertEqual(up.get_state()["phase"], "starting")

    def test_failed_launch_is_not_reported_as_running(self):
        with patch.object(up, "unit_active", return_value=False), \
                patch.object(up, "call", side_effect=[(0, "", ""), (1, "", "no bus")]):
            self.assertIn("no bus", up.start("flatpak", "user", "org.example.App")["error"])
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_password_jobs_start_in_the_background_not_a_terminal(self):
        with patch.object(up, "unit_active", return_value=False), \
                patch.object(up, "call", return_value=(0, "", "")) as mock:
            reply = up.start("system", "", "")
        self.assertEqual(reply, {"started": True, "message": "Starting background update…"})
        self.assertEqual(mock.call_args.args[0][0], "/usr/bin/systemd-run")
        self.assertEqual(up.get_state()["phase"], "starting")

    def test_quiet_steps_ask_once_then_run_omarchys_unattended_update(self):
        step, rest = up.quiet_steps("system", "", "")
        self.assertEqual(step[:2], ["/usr/bin/script", "-qefc"])
        self.assertEqual(step[2], "/usr/bin/sudo -A /usr/bin/true || exit 90; exec /usr/bin/env "
                                  "OMARCHY_UPDATE_LOGGED=1 /usr/share/omarchy/bin/omarchy-update -y")
        self.assertEqual(step[3], "/tmp/omarchy-update.log")
        self.assertEqual(rest, [])
        step, _ = up.quiet_steps("aur", "", "brave-bin")
        self.assertTrue(step[2].endswith("--removemake brave-bin --sudoloop"))
        self.assertEqual(step[3], "/dev/null")
        with patch.object(up, "FLATPAK", Path("/bin/sh")):
            _, rest = up.quiet_steps("all", "", "")
        self.assertEqual([c[-1] for c in rest], ["--user", "--system"])
        self.assertEqual(up.quiet_steps("flatpak", "user", "org.example.App")[0], None)

    def test_password_step_runs_once_then_update_on_a_hidden_terminal(self):
        probe = '[ -t 0 ] && echo TTY; echo "logged=$OMARCHY_UPDATE_LOGGED askpass=$SUDO_ASKPASS args=$*"'
        with self.quiet_system(probe):
            self.assertEqual(up.run("system", "-", "-"), 0)
            native = up.NATIVE_LOG.read_text()
        log = up.LOG_FILE.read_text()
        self.assertIn("TTY", log)
        self.assertIn("logged=1 askpass=" + str(up.ASKPASS) + " args=-y", log)
        self.assertIn("args=-y", native)
        self.assertEqual((Path(self.temp.name) / "sudo-args").read_text(), "-A /usr/bin/true\n")
        self.assertEqual(up.get_state()["phase"], "complete")
        self.assertEqual(self.notify.call_args.args[0], "Updates installed")

    def test_cancelled_password_changes_nothing(self):
        marker = Path(self.temp.name) / "updater-ran"
        with self.quiet_system("touch " + str(marker), sudo_body="exit 1"):
            self.assertEqual(up.run("system", "-", "-"), up.NO_PASSWORD)
        self.assertFalse(marker.exists())
        state = up.get_state()
        self.assertIn("password was not entered", state["message"])
        self.assertNotIn("terminal", state)
        self.assertEqual(self.notify.call_args.args[0], "Update cancelled")

    def test_failed_update_names_the_error_and_offers_the_terminal(self):
        nvidia = ("echo ':: installing nvidia-utils (620.85.02-2) breaks dependency "
                  "'\\''nvidia-utils=620.73.04'\\'' required by nvidia-open'\n"
                  "echo 'error: failed to prepare transaction (could not satisfy dependencies)'\nexit 1")
        with self.quiet_system(nvidia):
            self.assertEqual(up.run("system", "-", "-"), 1)
            expected_terminal = up.terminal_command("system", "", "")
        state = up.get_state()
        self.assertIn("breaks dependency 'nvidia-utils=620.73.04' required by nvidia-open", state["message"])
        self.assertEqual(state["terminal"], expected_terminal)
        headline, body, terminal = self.notify.call_args.args
        self.assertEqual((headline, terminal), ("Update failed", expected_terminal))
        self.assertTrue(body.startswith(":: installing nvidia-utils"))

    def test_unanswerable_question_is_ended_not_waited_on(self):
        gum = Path(self.temp.name) / "gum"
        gum.symlink_to("/usr/bin/sleep")
        body = f'{gum} 60; echo "question rc=$?"'
        started = time.monotonic()
        with self.quiet_system(body, GUM_GRACE=0.5, WATCH_INTERVAL=0.2):
            self.assertEqual(up.run("system", "-", "-"), 0)
        self.assertLess(time.monotonic() - started, 20)
        log = up.LOG_FILE.read_text()
        self.assertIn("counted as no", log)
        self.assertIn("question rc=143", log)
        self.assertIn("skipped", up.get_state()["message"])

    def test_second_password_request_fails_instead_of_hanging(self):
        sudo = Path(self.temp.name) / "sudo"
        sudo.symlink_to("/usr/bin/sleep")
        started = time.monotonic()
        with self.quiet_system(f"set -e; {sudo} 60; echo continued", SUDO_GRACE=0.5, WATCH_INTERVAL=0.2):
            self.assertNotEqual(up.run("system", "-", "-"), 0)
        self.assertLess(time.monotonic() - started, 20)
        log = up.LOG_FILE.read_text()
        self.assertIn("asked for the password again", log)
        self.assertNotIn("continued", log)
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_refuses_a_planted_native_log(self):
        marker = Path(self.temp.name) / "updater-ran"
        target = Path(self.temp.name) / "elsewhere"
        with self.quiet_system("touch " + str(marker)):
            up.NATIVE_LOG.symlink_to(target)
            self.assertEqual(up.run("system", "-", "-"), 1)
        self.assertFalse(marker.exists())
        self.assertFalse(target.exists())
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_status_says_when_the_password_dialog_is_waiting(self):
        up.save_state({"phase": "running", "started": int(time.time())})
        with patch.object(up, "unit_active", return_value=True), \
                patch.object(up, "waiting_for_password", return_value=True), \
                patch.object(up, "call", return_value=(1, "", "")):
            state = up.status()
        self.assertEqual(state["waiting"], "password")
        self.assertIn("password in the dialog", state["message"])

    def test_terminal_command_quotes_every_argument(self):
        with patch.object(up, "job_commands", return_value=[["/usr/bin/yay", "-S", "a b;touch x"]]):
            self.assertEqual(up.terminal_command("aur", "", "ignored"), "/usr/bin/yay -S 'a b;touch x'")

    def test_password_reaches_only_sudo_and_the_dialog_times_out(self):
        here = Path(__file__).parent
        for name in ("bin/sudo", "bin/pkexec"):
            self.assertFalse((here / name).exists(), name)
        askpass = here / "askpass.sh"
        self.assertTrue(os.access(askpass, os.X_OK))
        text = askpass.read_text()
        self.assertIn("exec /usr/bin/zenity --password --timeout=120 ", text)
        self.assertNotIn(">", text.split("exec", 1)[1].replace("2>/dev/null", ""))
        source = (here / "updater.py").read_text()
        self.assertNotIn("zenity", source.split("PROMPT_COMMS")[0])
        self.assertNotIn('PLUGIN / "bin"', source)
        panel = (here / "Panel.qml").read_text()
        self.assertIn('"/usr/share/omarchy/bin/omarchy-launch-floating-terminal-with-presentation"', panel)

    def test_flatpak_job_has_no_tty_and_private_log(self):
        probe = ["/bin/sh", "-c", "[ -t 0 ] && echo TTY || echo NO-TTY"]
        with patch.object(up, "job_commands", return_value=[probe]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 0)
        self.assertEqual(up.LOG_FILE.read_text(), "NO-TTY\n")
        self.assertEqual(up.get_state()["phase"], "complete")
        self.assertEqual(up.STATE_DIR.stat().st_mode & 0o777, 0o700)
        self.assertEqual(up.STATE_FILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(up.LOG_FILE.stat().st_mode & 0o777, 0o600)

    def test_failed_job_is_not_reported_success(self):
        with patch.object(up, "job_commands", return_value=[["/bin/sh", "-c", "exit 42"]]):
            self.assertEqual(up.run("flatpak", "user", "org.example.App"), 42)
        self.assertEqual(up.get_state()["phase"], "failed")

    def test_reboot_reason_kernel_flag_and_clean(self):
        modules = Path(self.temp.name) / "modules"
        flag = Path(self.temp.name) / "reboot-required"
        owned = {"rc": 0}

        def fake_call(argv, timeout, env=None):
            if argv[0] == "/usr/bin/pacman":
                return owned["rc"], "", ""
            return 1, "", ""  # pgrep: no Hyprland

        with patch.object(up, "MODULES", modules), patch.object(up, "REBOOT_FLAG", flag), \
                patch.object(up, "call", side_effect=fake_call):
            self.assertIn("kernel", up.reboot_reason())
            running = modules / os.uname().release
            running.mkdir(parents=True)
            (running / "modules.builtin").write_text("")
            self.assertEqual(up.reboot_reason(), "")
            # The folder Omarchy keeps for the old running kernel: present, but no package owns it.
            owned["rc"] = 1
            (running / "vmlinuz").write_text("")
            self.assertIn("kernel", up.reboot_reason())
            owned["rc"] = 0
            flag.write_text("")
            self.assertIn("require a reboot", up.reboot_reason())

    def test_status_reports_reboot_only_after_completion(self):
        with patch.object(up, "reboot_reason", return_value="Linux kernel was updated"):
            up.save_state({"phase": "complete"})
            self.assertIn("reboot to finish", up.status()["reboot"])
            up.save_state({"phase": "failed"})
            with patch.object(up, "unit_active", return_value=False):
                self.assertNotIn("reboot", up.status())

    def test_interrupted_job_detected(self):
        up.save_state({"phase": "running", "started": 1})
        with patch.object(up, "unit_active", return_value=False):
            self.assertEqual(up.status()["phase"], "interrupted")

    def test_missing_flatpak_is_not_a_scan_error(self):
        replies = [(0, "", ""), (1, "", "")]
        with patch.object(up, "FLATPAK", Path(self.temp.name) / "no-flatpak"), \
                patch.object(up, "call", side_effect=replies) as call:
            result = up.scan()
        self.assertEqual(result["errors"], [])
        self.assertEqual(call.call_count, 2)

    def test_call_kills_a_tool_past_the_output_cap(self):
        rc, out, err = up.call(["/usr/bin/yes"], 10, limit=4096)
        self.assertEqual((rc, out, err), (125, "", "Output too large"))

    def test_call_kills_a_tool_past_the_deadline(self):
        started = time.monotonic()
        rc, _, err = up.call(["/usr/bin/sleep", "30"], 0.5)
        self.assertEqual((rc, err), (124, "Timed out"))
        self.assertLess(time.monotonic() - started, 5)

    def test_call_returns_both_streams(self):
        rc, out, err = up.call(["/bin/sh", "-c", "echo out; echo err >&2; exit 3"], 5)
        self.assertEqual((rc, out, err), (3, "out\n", "err\n"))

    def test_tools_get_a_fixed_path_and_no_other_environment(self):
        with patch.dict(os.environ, {"LD_PRELOAD": "/tmp/x.so", "PATH": "/tmp/evil", "HOME": "/home/u"}, clear=True):
            env = up.child_env({"CHECKUPDATES_DB": "/db"})
        self.assertEqual(env, {"HOME": "/home/u", "PATH": "/usr/bin:/usr/sbin", "CHECKUPDATES_DB": "/db"})

    def test_oversized_reply_and_state_are_refused(self):
        with patch("builtins.print") as printed:
            up.output({"rows": ["x" * (up.OUTPUT_LIMIT + 1)]})
        self.assertIn("too large", printed.call_args[0][0])
        up.private_dir()
        up.STATE_FILE.write_bytes(b" " * (up.STATE_LIMIT + 1))
        self.assertEqual(up.get_state(), {})

    def test_panel_helpers_are_isolated_and_deadlined(self):
        text = Path(__file__).with_name("Panel.qml").read_text()
        processes = text.count("  Process {")
        self.assertEqual(processes, 3)
        self.assertEqual(text.count("clearEnvironment: true"), processes)
        self.assertEqual(text.count("environment: root.childEnv"), processes)
        self.assertEqual(text.count('["/usr/bin/python3", "-I", "-S", helper'), processes)
        self.assertEqual(text.count("onTriggered: scanProc.running = false"), 1)
        self.assertEqual(text.count("Text {"), text.count("textFormat: Text.PlainText"))
        source = Path(__file__).with_name("updater.py").read_text()
        self.assertNotIn("subprocess.run(", source)
        self.assertNotIn("capture_output", source)

    def test_stale_start_detected(self):
        up.save_state({"phase": "starting", "started": 1})
        with patch.object(up, "unit_active", return_value=False):
            self.assertEqual(up.status()["phase"], "interrupted")



if __name__ == "__main__":
    unittest.main()
