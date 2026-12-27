"""Offline tests for closing existing PotPlayer instances and launching /new."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import winplayer
from relay.potplayer import launch_potplayer


class CloseLogicTests(unittest.TestCase):
    def test_no_processes_returns_zero(self):
        result = winplayer.close_running_processes('x.exe', same_image=lambda _exe: [])
        self.assertEqual(result, {"found": 0, "closed": 0, "forced": 0})

    def test_graceful_close_waits_until_gone_without_terminate(self):
        state = {"alive": [11, 22], "calls": []}
        def living(pids):
            state["calls"].append(('living', list(pids)))
            return list(state["alive"])
        def close_windows(pids):
            state["calls"].append(('close', set(pids)))
            # first check still sees both alive, after the first wait they are gone
            return 2
        def sleep(_s):
            state["calls"].append(('sleep', None))
            state["alive"] = []
        result = winplayer.close_running_processes(
            'x.exe', timeout=2.0,
            same_image=lambda _exe: [11, 22],
            close_windows=close_windows, living=living, terminate=lambda pid: self.fail('must not terminate'),
            sleep=sleep, clock=lambda: 0.0,
        )
        self.assertEqual(result, {"found": 2, "closed": 2, "forced": 0})
        self.assertEqual(state["calls"][0], ('close', {11, 22}))

    def test_timeout_terminates_only_remaining(self):
        calls = []
        now = {"t": 0.0}
        state = {"alive": [7, 8]}
        def living(pids):
            return list(state["alive"])
        def terminate(pid):
            calls.append(pid)
            state["alive"].remove(pid)
            return True
        def clock():
            now["t"] += 1.5
            return now["t"]
        result = winplayer.close_running_processes(
            'x.exe', timeout=1.0,
            same_image=lambda _exe: [7, 8],
            close_windows=lambda pids: 0, living=living, terminate=terminate,
            sleep=lambda _s: None, clock=clock,
        )
        self.assertEqual(calls, [7, 8])
        self.assertEqual(result["found"], 2)
        self.assertEqual(result["forced"], 2)
        self.assertEqual(result["closed"], 2)

    def test_launch_replace_calls_close_then_uses_new_flag_and_plain_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'PotPlayerMini64.exe'
            exe.write_bytes(b'MZ')
            spawned = []
            with mock.patch('relay.winplayer.close_running_processes', return_value={"found": 1, "closed": 1, "forced": 0}) as closer:
                launch_potplayer('https://www.bilibili.com/video/BV1', executable=exe, spawn=lambda args, **kw: spawned.append((args, kw)), replace_existing=True)
            closer.assert_called_once_with(exe, timeout=3.0)
            self.assertEqual(spawned[0][0], [str(exe), '/new', 'https://www.bilibili.com/video/BV1'])
            self.assertFalse(spawned[0][1]['shell'])

    def test_launch_plain_does_not_close_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'PotPlayerMini64.exe'
            exe.write_bytes(b'MZ')
            spawned = []
            with mock.patch('relay.winplayer.close_running_processes') as closer:
                launch_potplayer('https://example.com/a', executable=exe, spawn=lambda args, **kw: spawned.append(args))
            closer.assert_not_called()
            self.assertEqual(spawned, [[str(exe), 'https://example.com/a']])

    def test_close_failure_does_not_block_new_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'PotPlayerMini64.exe'
            exe.write_bytes(b'MZ')
            spawned = []
            with mock.patch('relay.winplayer.close_running_processes', side_effect=OSError('denied')):
                launch_potplayer('https://www.bilibili.com/video/BV1', executable=exe, spawn=lambda args, **kw: spawned.append(args), replace_existing=True)
            self.assertEqual(spawned, [[str(exe), '/new', 'https://www.bilibili.com/video/BV1']])


if __name__ == '__main__':
    unittest.main()
