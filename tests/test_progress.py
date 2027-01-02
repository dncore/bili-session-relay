# -*- coding: utf-8 -*-
"""Offline tests for reporting PotPlayer playback progress to Bilibili.

The network side is not exercised here: the heartbeat body is checked field by
field, the state machine is driven by fake positions and a fake clock.
"""
import json
import tempfile
import unittest
from pathlib import Path

from relay import progress
from relay.progress import (
    PLAY_END, PLAY_PAUSE, PLAY_PLAYING, PLAY_RESUME, PLAY_START,
    ProgressReporter, heartbeat_form, parse_video_ref, run_session,
)

COOKIE = "SESSDATA=fake; bili_jct=csrf123; DedeUserID=4242"


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)
        return self.t


def make_reporter(clock, **overrides):
    params = dict(aid=896903581, bvid="BV1Fake00001", cid=729434078, duration=1012, mid="4242",
                  csrf="csrf123", page=1, interval=15.0, now=clock)
    params.update(overrides)
    return ProgressReporter(**params)


class HeartbeatFormTests(unittest.TestCase):
    def test_body_has_the_official_web_heartbeat_fields(self):
        form = heartbeat_form(aid=896903581, bvid="BV1Fake00001", cid=729434078, mid="4242", csrf="csrf123",
                              played_time=142, play_type=PLAY_PLAYING, duration=1012, session="abc",
                              started_at=1000, realtime=2, now=1002, referer="https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(form["aid"], "896903581")
        self.assertEqual(form["bvid"], "BV1Fake00001")
        self.assertEqual(form["cid"], "729434078")
        self.assertEqual(form["mid"], "4242")
        self.assertEqual(form["csrf"], "csrf123")
        self.assertEqual(form["played_time"], "142")
        self.assertEqual(form["type"], "3")
        self.assertEqual(form["dt"], "2")
        self.assertEqual(form["play_type"], "0")
        self.assertEqual(form["video_duration"], "1012")
        self.assertEqual(form["realtime"], "2")
        self.assertEqual(form["real_played_time"], "2")
        self.assertEqual(form["start_ts"], "1000")
        self.assertEqual(form["last_play_progress_time"], "142")
        self.assertEqual(form["max_play_progress_time"], "142")
        self.assertEqual(form["session"], "abc")
        self.assertEqual(form["refer_url"], "https://www.bilibili.com/video/BV1Fake00001")
        self.assertEqual(form["web_location"], "1315873")

    def test_finished_is_minus_one(self):
        form = heartbeat_form(aid=1, bvid="BV1Fake00001", cid=2, mid="3", csrf="c", played_time=-1, play_type=PLAY_END, duration=133)
        self.assertEqual(form["played_time"], "-1")
        self.assertEqual(form["play_type"], "4")
        self.assertEqual(form["last_play_progress_time"], "-1")

    def test_optional_parts_may_be_missing(self):
        form = heartbeat_form(aid=None, bvid="BV1Fake00001", cid=None, mid=None, csrf="c", played_time=0)
        self.assertEqual(form["aid"], "")
        self.assertEqual(form["cid"], "")
        self.assertEqual(form["mid"], "")
        self.assertNotIn("video_duration", form)
        self.assertNotIn("refer_url", form)
        self.assertEqual(form["realtime"], "0")

    def test_cookie_value_reads_one_name(self):
        self.assertEqual(progress.cookie_value(COOKIE, "bili_jct"), "csrf123")
        self.assertEqual(progress.cookie_value(COOKIE, "DedeUserID"), "4242")
        self.assertEqual(progress.cookie_value(COOKIE, "SESSDATA"), "fake")
        self.assertEqual(progress.cookie_value(COOKIE, "nope"), "")
        self.assertEqual(progress.cookie_value("", "bili_jct"), "")


class ParseRefTests(unittest.TestCase):
    def test_plain_and_wrapped_urls(self):
        self.assertEqual(parse_video_ref("https://www.bilibili.com/video/BV1Fake00001"), ("BV1Fake00001", 1))
        self.assertEqual(parse_video_ref("https://www.bilibili.com/video/BV1Fake00001?p=2"), ("BV1Fake00001", 2))
        self.assertEqual(parse_video_ref("https://www.bilibili.com/video/BV1Fake00001?p=2&t=3"), ("BV1Fake00001", 2))
        self.assertEqual(parse_video_ref("potplayer://https://www.bilibili.com/video/BV1Fake00001?p=3"), ("BV1Fake00001", 3))
        self.assertEqual(parse_video_ref("https://www.bilibili.com/video/BV1Fake00001?spm=1&p=9"), ("BV1Fake00001", 9))

    def test_non_video_urls(self):
        self.assertEqual(parse_video_ref("https://b23.tv/abc"), (None, 1))
        self.assertEqual(parse_video_ref(""), (None, 1))
        self.assertEqual(parse_video_ref(None), (None, 1))
        self.assertEqual(parse_video_ref("https://example.com/BV1Fake00001"), ("BV1Fake00001", 1))   # still a bv id
        self.assertEqual(parse_video_ref("https://www.bilibili.com/video/BV1Fake00001?p=x"), ("BV1Fake00001", 1))


class ReporterTests(unittest.TestCase):
    def test_nothing_is_sent_while_the_player_is_still_idle(self):
        clock = FakeClock()
        r = make_reporter(clock)
        for _ in range(5):
            self.assertEqual(r.observe(0, 0), [])
            clock.advance(1)
        self.assertFalse(r.started)

    def test_the_first_position_starts_the_session(self):
        clock = FakeClock(1000.0)
        r = make_reporter(clock)
        forms = r.observe(142000, 1012000)          # resumed at 2:22 by the parser
        self.assertEqual(len(forms), 1)
        f = forms[0]
        self.assertEqual(f["play_type"], str(PLAY_START))
        self.assertEqual(f["played_time"], "142")
        self.assertEqual(f["start_ts"], "1000")
        self.assertEqual(f["realtime"], "0")
        self.assertTrue(r.started)

    def test_a_heartbeat_every_interval_while_playing(self):
        clock = FakeClock()
        r = make_reporter(clock)
        r.observe(142000, 1012000)
        sent = []
        for _ in range(46):                          # 46 s of playback, one sample a second
            clock.advance(1)
            forms = r.observe(142000 + int((clock.t - 1000) * 1000), 1012000)
            sent.extend(forms)
        beats = [f for f in sent if f["play_type"] == str(PLAY_PLAYING)]
        self.assertEqual([f["played_time"] for f in beats], ["157", "172", "187"])
        self.assertEqual(beats[0]["realtime"], "15")
        self.assertEqual(beats[1]["realtime"], "30")
        self.assertEqual(beats[2]["realtime"], "45")
        self.assertEqual(beats[0]["start_ts"], "1000")

    def test_no_beat_before_the_interval_elapsed(self):
        clock = FakeClock()
        r = make_reporter(clock)
        r.observe(10000, 1012000)
        for _ in range(14):
            clock.advance(1)
            self.assertEqual(r.observe(10000 + int((clock.t - 1000) * 1000), 1012000), [])

    def test_pause_and_resume_are_reported_once_each(self):
        clock = FakeClock()
        r = make_reporter(clock)
        r.observe(10000, 1012000)
        clock.advance(1); r.observe(11000, 1012000)  # advancing
        clock.advance(1); self.assertEqual(r.observe(11000, 1012000), [])   # still (1)
        clock.advance(1); forms = r.observe(11000, 1012000)                 # still (2) -> paused
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]["play_type"], str(PLAY_PAUSE))
        self.assertEqual(forms[0]["played_time"], "11")
        for _ in range(20):                         # paused for a while: silence
            clock.advance(1)
            self.assertEqual(r.observe(11000, 1012000), [])
        clock.advance(1); forms = r.observe(12000, 1012000)                 # plays again
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]["play_type"], str(PLAY_RESUME))
        self.assertEqual(forms[0]["played_time"], "12")

    def test_a_seek_is_reported_at_once(self):
        clock = FakeClock()
        r = make_reporter(clock)
        r.observe(10000, 1012000)
        clock.advance(1)
        forms = r.observe(300000, 1012000)          # jumped to 5:00
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]["play_type"], str(PLAY_PLAYING))
        self.assertEqual(forms[0]["played_time"], "300")
        # a small jump (2 s ahead of the clock) is left to the next regular beat
        clock.advance(1)
        self.assertEqual(r.observe(302000, 1012000), [])
        clock.advance(1)
        self.assertEqual(r.observe(303000, 1012000), [])

    def test_double_speed_playback_does_not_look_like_a_seek(self):
        clock = FakeClock()
        r = make_reporter(clock)
        r.observe(10000, 1012000)
        sent = []
        for _ in range(14):                          # 2x: 2 s of video per second
            clock.advance(1)
            sent.extend(r.observe(10000 + int((clock.t - 1000) * 2000), 1012000))
        self.assertEqual(sent, [])                   # no early beat
        clock.advance(1)                             # 15 s after the start: the regular beat
        forms = r.observe(10000 + 30 * 1000, 1012000)
        self.assertEqual([f["played_time"] for f in forms], ["40"])

    def test_reaching_the_end_reports_minus_one_and_finishes(self):
        clock = FakeClock()
        r = make_reporter(clock, duration=133)
        r.observe(130000, 133000)
        clock.advance(1)
        forms = r.observe(132500, 133000)
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]["played_time"], "-1")
        self.assertEqual(forms[0]["play_type"], str(PLAY_END))
        self.assertEqual(forms[0]["video_duration"], "133")
        self.assertTrue(r.finished)
        clock.advance(1)
        self.assertEqual(r.observe(132900, 133000), [])
        self.assertEqual(r.finish(), [])

    def test_a_seek_to_the_end_also_finishes(self):
        clock = FakeClock()
        r = make_reporter(clock, duration=600)
        r.observe(30000, 600000)
        clock.advance(1)
        forms = r.observe(599500, 600000)
        self.assertEqual([f["played_time"] for f in forms], ["-1"])

    def test_finish_midway_sends_the_last_position(self):
        clock = FakeClock()
        r = make_reporter(clock)
        r.observe(142000, 1012000)
        clock.advance(5)
        r.observe(147000, 1012000)
        forms = r.finish()
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]["play_type"], str(PLAY_END))
        self.assertEqual(forms[0]["played_time"], "147")
        self.assertEqual(r.finish(), [])            # only once

    def test_finish_before_anything_played_sends_nothing(self):
        r = make_reporter(FakeClock())
        self.assertEqual(r.finish(), [])
        r.observe(0, 0)
        self.assertEqual(r.finish(), [])

    def test_duration_matching_rejects_another_item(self):
        r = make_reporter(FakeClock(), duration=1012)
        self.assertTrue(r.matches(0))               # player has not reported a total yet
        self.assertTrue(r.matches(1012000))
        self.assertTrue(r.matches(1010000))         # 2 s off: still the same item
        self.assertFalse(r.matches(600000))
        self.assertFalse(r.matches(10120000))
        self.assertTrue(make_reporter(FakeClock(), duration=None).matches(5))


class RunSessionTests(unittest.TestCase):
    def drive(self, samples, *, clock=None, token_ok=None, post=None, **kw):
        """samples: list of (pos_ms, total_ms) / None; consumed at the first call each."""
        clock = clock or FakeClock()
        rest = list(samples)
        events = []

        def read_position():
            return rest.pop(0) if rest else None

        def fake_post(form):
            events.append(form)
            return 0

        def sleep(seconds):
            clock.advance(seconds)

        reporter = make_reporter(clock, duration=kw.pop("duration", 1012))
        summary = run_session(reporter, read_position=read_position, post=post or fake_post,
                              token_ok=token_ok, sleep=sleep, monotonic=lambda: clock.t, poll=1.0, **kw)
        return summary, events

    def test_a_whole_playback_start_beats_end(self):
        s = [None, (0, 0)]
        for i in range(0, 25):                       # 2:22 -> 2:46 of a 2:47 video
            s.append((142000 + i * 1000, 167000))
        clock = FakeClock()
        summary, events = self.drive(s, clock=clock, duration=167)
        self.assertEqual(summary["reason"], "ended")
        self.assertEqual([e["play_type"] for e in events], ["1", "0", "4"])
        self.assertEqual([e["played_time"] for e in events], ["142", "157", "-1"])

    def test_player_closed_midway_sends_the_last_position(self):
        s = [(10000 + i * 1000, 1012000) for i in range(5)] + [None, None, None, None]
        summary, events = self.drive(s)
        self.assertEqual(summary["reason"], "player-closed")
        self.assertEqual(events[-1]["play_type"], "4")
        self.assertEqual(events[-1]["played_time"], "14")

    def test_a_takeover_by_a_newer_play_finishes_the_old_one(self):
        s = [(10000 + i * 1000, 1012000) for i in range(5)]
        alive = [True]

        def read_position():
            return s.pop(0) if s else (0, 0)

        clock = FakeClock()
        events = []

        def token_ok():
            ok = alive[0]
            alive[0] = False
            return ok

        reporter = make_reporter(clock)
        summary = run_session(reporter, read_position=read_position, post=lambda f: events.append(f) or 0,
                              token_ok=token_ok, sleep=lambda sec: clock.advance(sec), monotonic=lambda: clock.t, poll=1.0)
        self.assertEqual(summary["reason"], "takeover")
        self.assertEqual(events[-1]["play_type"], "4")
        self.assertEqual(events[-1]["played_time"], "10")     # the last position actually seen

    def test_another_video_in_the_player_ends_the_session(self):
        s = [(10000, 1012000), (11000, 1012000), (12000, 45000), (13000, 45000)]
        summary, events = self.drive(s)
        self.assertEqual(summary["reason"], "other-video")
        self.assertEqual(events[-1]["played_time"], "11")
        self.assertEqual(events[-1]["play_type"], "4")

    def test_nothing_ever_started(self):
        s = [None] * 3 + [(0, 0)] * 200
        summary, events = self.drive(s, window_wait=10.0)
        self.assertIn(summary["reason"], ("never-started", "no-player"))
        self.assertEqual(events, [])

    def test_a_foreign_item_never_starts_a_session(self):
        s = [(5000, 45000)] * 30               # some 45 s clip, not our 1012 s video
        summary, events = self.drive(s, window_wait=5.0)
        self.assertEqual(summary["reason"], "never-started")
        self.assertEqual(events, [])

    def test_a_failing_post_does_not_end_the_session(self):
        s = [(10000 + i * 1000, 1012000) for i in range(20)]

        def post(form):
            raise OSError("network down")

        summary, events = self.drive(s, post=post)
        self.assertEqual(events, [])            # drive() only records via its own fake; here nothing was sent
        self.assertIn(summary["reason"], ("player-closed", "never-started"))
        # start + one regular beat (15 s) + the closing beat when the window vanished
        self.assertEqual(summary["sent"], 3)

    def test_log_receives_events(self):
        logged = []
        s = [(10000 + i * 1000, 1012000) for i in range(20)] + [None, None, None, None]
        clock = FakeClock()
        reporter = make_reporter(clock)
        rest = list(s)
        run_session(reporter, read_position=lambda: rest.pop(0) if rest else None, post=lambda f: 0,
                    log=lambda event, **kw: logged.append((event, kw)),
                    sleep=lambda sec: clock.advance(sec), monotonic=lambda: clock.t, poll=1.0)
        self.assertEqual([e for e, _ in logged], ["start", "beat", "end"])
        self.assertTrue(all("code" in kw and kw["code"] == 0 for _, kw in logged))


class SpawnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_spawn_writes_the_session_and_starts_the_reporter(self):
        calls = []
        ok = progress.spawn_reporter(self.base, "https://www.bilibili.com/video/BV1Fake00001?p=2",
                                     spawn=lambda cmd, **kw: calls.append((cmd, kw)), now=1700000000)
        self.assertTrue(ok)
        self.assertEqual(len(calls), 1)
        cmd, kw = calls[0]
        self.assertTrue(cmd[1].endswith("tools\\progress_reporter.py") or cmd[1].endswith("tools/progress_reporter.py"))
        self.assertEqual(cmd[cmd.index("--bvid") + 1], "BV1Fake00001")
        self.assertEqual(cmd[cmd.index("--page") + 1], "2")
        self.assertEqual(cmd[cmd.index("--base") + 1], str(self.base))
        token = cmd[cmd.index("--token") + 1]
        self.assertEqual(len(token), 32)
        self.assertTrue(kw["creationflags"] & 0x00000008)
        session = json.loads((self.base / "state" / "progress-session.json").read_text(encoding="utf-8"))
        self.assertEqual(session["token"], token)
        self.assertEqual(session["bvid"], "BV1Fake00001")
        self.assertEqual(session["page"], 2)
        self.assertEqual(session["at"], 1700000000)
        self.assertEqual(progress.read_session_token(self.base), token)

    def test_each_spawn_gets_a_new_token(self):
        seen = []
        for _ in range(2):
            progress.spawn_reporter(self.base, "https://www.bilibili.com/video/BV1Fake00001",
                                    spawn=lambda cmd, **kw: seen.append(cmd[cmd.index("--token") + 1]))
        self.assertEqual(len(set(seen)), 2)
        self.assertEqual(progress.read_session_token(self.base), seen[-1])

    def test_nothing_is_spawned_without_a_bv_id_or_when_switched_off(self):
        calls = []
        spawn = lambda cmd, **kw: calls.append(cmd)
        self.assertFalse(progress.spawn_reporter(self.base, "https://b23.tv/abc", spawn=spawn))
        self.assertFalse(progress.spawn_reporter(self.base, "", spawn=spawn))
        self.assertEqual(calls, [])
        (self.base / "state").mkdir(parents=True, exist_ok=True)
        (self.base / "state" / "browse-prefs.json").write_text(json.dumps({"reportProgress": False}), encoding="utf-8")
        self.assertFalse(progress.spawn_reporter(self.base, "https://www.bilibili.com/video/BV1Fake00001", spawn=spawn))
        self.assertEqual(calls, [])
        self.assertEqual(progress.read_session_token(self.base), "")     # no session file was touched

    def test_a_failing_spawn_is_reported_as_false(self):
        def boom(cmd, **kw):
            raise OSError("no process")
        self.assertFalse(progress.spawn_reporter(self.base, "https://www.bilibili.com/video/BV1Fake00001", spawn=boom))


class ResolveTests(unittest.TestCase):
    def test_picks_the_requested_part(self):
        calls = []

        def fetch(url, cookie):
            calls.append((url, cookie))
            return {"code": 0, "data": {"aid": 500, "bvid": "BV1Fake00001", "pages": [
                {"cid": 9001, "page": 1, "duration": 30}, {"cid": 9002, "page": 2, "duration": 35}]}}

        self.assertEqual(progress.resolve_video("BV1Fake00001", 1, cookie="c", fetch=fetch), {"aid": 500, "cid": 9001, "duration": 30})
        self.assertEqual(progress.resolve_video("BV1Fake00001", 2, cookie="c", fetch=fetch), {"aid": 500, "cid": 9002, "duration": 35})
        self.assertIsNone(progress.resolve_video("BV1Fake00001", 3, cookie="c", fetch=fetch))
        self.assertIn("bvid=BV1Fake00001", calls[0][0])
        self.assertEqual(calls[0][1], "c")

    def test_api_failures_give_none(self):
        self.assertIsNone(progress.resolve_video("BV1Fake00001", 1, cookie="c", fetch=lambda u, c: {"code": -404}))
        self.assertIsNone(progress.resolve_video("BV1Fake00001", 1, cookie="c", fetch=lambda u, c: {"code": 0, "data": {}}))

        def boom(url, cookie):
            raise OSError("offline")

        self.assertIsNone(progress.resolve_video("BV1Fake00001", 1, cookie="c", fetch=boom))


class MainWiringTests(unittest.TestCase):
    """main() with the network / window / vault replaced by fakes."""

    def test_main_runs_a_full_session(self):
        from unittest import mock
        seen = []
        count = [0]

        def fake_post(form, cookie, **kw):
            seen.append((form["play_type"], form["played_time"], form["cid"], cookie))
            return 0

        def read_position():
            count[0] += 1
            if count[0] <= 2:
                return (0, 0)                      # the player is loading
            if count[0] > 16:
                return None                        # the player window is gone
            return (142000, 1012000)               # paused at 2:22 the whole time (a frozen clock)

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            state.mkdir()
            (state / "progress-session.json").write_text(json.dumps({"token": "tok", "bvid": "BV1Fake00001", "page": 1}), encoding="utf-8")
            with mock.patch.object(progress, "vault_cookie", lambda base: COOKIE), \
                 mock.patch.object(progress, "resolve_video", lambda bvid, page, cookie: {"aid": 500, "cid": 9001, "duration": 1012}), \
                 mock.patch.object(progress, "read_player_position", read_position), \
                 mock.patch.object(progress, "post_heartbeat", fake_post):
                code = progress.main(["--base", tmp, "--bvid", "BV1Fake00001", "--token", "tok", "--poll", "0.005"])
            self.assertEqual(code, 0)
            # start at 2:22 -> the frozen position counts as paused -> closing beat when the window vanishes
            self.assertEqual([(p, t) for p, t, _c, _k in seen], [("1", "142"), ("2", "142"), ("4", "142")])
            self.assertTrue(all(c == "9001" and k == COOKIE for _p, _t, c, k in seen))
            rows = [json.loads(line) for line in (Path(tmp) / "logs" / "progress.log").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["event"] for r in rows], ["begin", "start", "pause", "end", "done"])
            self.assertEqual(rows[-1]["reason"], "player-closed")
            self.assertEqual(rows[-1]["sent"], 3)

    def test_main_stops_when_a_newer_play_takes_over(self):
        from unittest import mock
        seen = []
        calls = [0]

        def read_position():
            calls[0] += 1
            if calls[0] > 2:                       # another play rewrites the session token
                (Path(tmp) / "state" / "progress-session.json").write_text(json.dumps({"token": "newer"}), encoding="utf-8")
            return (10000 + calls[0] * 1000, 1012000)

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            state.mkdir()
            (state / "progress-session.json").write_text(json.dumps({"token": "tok"}), encoding="utf-8")
            with mock.patch.object(progress, "vault_cookie", lambda base: COOKIE), \
                 mock.patch.object(progress, "resolve_video", lambda bvid, page, cookie: {"aid": 500, "cid": 9001, "duration": 1012}), \
                 mock.patch.object(progress, "read_player_position", read_position), \
                 mock.patch.object(progress, "post_heartbeat", lambda form, cookie, **kw: seen.append((form["play_type"], form["played_time"])) or 0):
                code = progress.main(["--base", tmp, "--bvid", "BV1Fake00001", "--token", "tok", "--poll", "0.005"])
            self.assertEqual(code, 0)
            self.assertEqual(seen[0], ("1", "11"))
            self.assertEqual(seen[-1][0], "4")     # closing beat for the old video
            rows = [json.loads(line) for line in (Path(tmp) / "logs" / "progress.log").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[-1]["reason"], "takeover")


class MainTests(unittest.TestCase):
    def test_without_a_session_it_exits_quietly_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = progress.main(["--base", tmp, "--bvid", "BV1Fake00001"])
            self.assertEqual(code, 0)
            lines = (Path(tmp) / "logs" / "progress.log").read_text(encoding="utf-8").splitlines()
            row = json.loads(lines[-1])
            self.assertEqual(row["event"], "skip")
            self.assertEqual(row["reason"], "no-session")
            self.assertEqual(row["bvid"], "BV1Fake00001")

    def test_a_bad_bvid_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(progress.main(["--base", tmp, "--bvid", "not-a-bv"]), 0)
            self.assertFalse((Path(tmp) / "logs" / "progress.log").exists())


if __name__ == "__main__":
    unittest.main()
