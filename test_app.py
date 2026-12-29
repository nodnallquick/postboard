import os, tempfile, copy, unittest, uuid

tmp = tempfile.TemporaryDirectory()
os.environ["LANTERN_HOME"] = tmp.name
import app
import hashlib, io, json
import updates
from unittest.mock import patch


def sample():
    return dict(
        id=str(uuid.uuid4()),
        seat=1,
        date="2026-02-20T21:00:00+00:00",
        deck="Test",
        event="test",
        main={"Island": 60},
        side={"Swamp": 15},
        win=True,
        games=[
            dict(
                play=True,
                win=True,
                boardin={},
                boardout={},
                seen=["A", "B", "C"],
                offers=[["Island"]],
                kept=["Island"],
                frames=[],
            )
        ],
    )


def opposite(x):
    y = copy.deepcopy(x)
    y.update(seat=2, win=False)
    y["games"][0].update(win=False, play=False)
    return y


class Tests(unittest.TestCase):
    def setUp(self):
        with app.conn() as c:
            c.execute("delete from views")
            c.execute("delete from snapshots")
            c.execute("delete from settings")

    def test_both_orders(self):
        for reverse in (True, False):
            self.setUp()
            x = sample()
            y = opposite(x)
            actions = [([x], True, "You"), ([y], False, "Friend")]
            for args in actions[:: (-1 if reverse else 1)]:
                app.ingest(*args)
            self.assertEqual(app.ingest([y], False, "Friend"), {"duplicates": 1})
            rows = app.listing()
            self.assertEqual({r["id"] for r in rows}, {x["id"]})
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[0]["local"])
            self.assertFalse(rows[1]["win"])
            out = app.api("export", dict(ids=[x["id"]], full=False))["matches"]
            self.assertEqual(len(out), 1)
            self.assertFalse(out[0]["games"][0]["kept"])

    def test_collision(self):
        x = sample()
        app.ingest([x], True, "You")
        y = opposite(x)
        y["win"] = True
        with self.assertRaises(ValueError):
            app.ingest([sample(), y], False, "Friend")
        self.assertEqual(len(app.listing()), 1)

    def test_monthly_backfill(self):
        a, b, other = sample(), sample(), sample()
        other["event"] = "HistoricRanked"
        app.ingest([a, b, other], True, "You")
        app.api("correct", dict(b, name="Manual"))
        decks = {"Alpha": [{"a": 4, "b": 4, "c": 4}, {}], "Beta": [{"d": 4}, {}]}
        with patch.object(app.mtgdecks, "download", return_value=decks):
            app.refresh_lock.acquire()
            app.refresh_standard()
        saved = app.api("match", a)
        self.assertEqual(saved["arch"], "Alpha")
        self.assertIn("Last month", saved["read"]["period"])
        self.assertEqual(app.api("match", b)["arch"], "Manual")
        self.assertEqual(app.api("match", other)["arch"], "Pending")
        with patch.object(app.mtgdecks, "download", side_effect=OSError("offline")):
            app.refresh_lock.acquire()
            app.refresh_standard()
        new = sample()
        app.ingest([new], True, "You")
        self.assertEqual(app.api("match", new)["arch"], "Alpha")
        self.assertEqual(app.api("match", a), saved)

    def test_monthly_parser(self):
        m = app.mtgdecks
        row = '<td>4 <a href="/prices/a">Card {}</a></td><td class="">75.50%</td>'
        page = "Average Maindeck" + "".join(row.format(i) for i in range(15))
        page += 'Other cards in main' + row.format(20) + '<div id="sideboard">' + row.format(21)
        main, side = m.average(page)
        self.assertEqual(sum(main.values()), 60)
        self.assertEqual(side, {"card 21": 4})
        with self.assertRaises(ValueError):
            m.average("Unavailable")

    def test_lock(self):
        x = sample()
        app.ingest([x], True, "You")
        for i in range(2):
            d = app.HOME / "References" / "2026-02-07_2026-02-20"
            d.mkdir(exist_ok=True, parents=True)
            for j, k in enumerate(("Alpha", "Beta")):
                (d / (k + ".txt")).write_text(
                    "4 A\n4 B\n4 C\n48 Island" if i == j else "60 Forest"
                )
            app.sync("2026-02-20")

            self.assertEqual(app.listing()[0]["arch"], "Alpha")
        app.api("correct", dict(x, name="Custom"))
        app.ingest([x], True, "You")
        self.assertEqual(app.listing()[0]["arch"], "Custom")


class UpdateTests(unittest.TestCase):
    def setUp(self):
        for name, value in dict(release=None, message="", current=lambda: "0.4.0").items():
            p = patch.object(updates, name, value)
            p.start()
            self.addCleanup(p.stop)

    def found(self, tag="v0.10.0", **asset):
        asset = dict(name=updates.ASSET, browser_download_url="https://example/x",
                     digest="sha256:" + hashlib.sha256(b"new").hexdigest()) | asset
        body = json.dumps(dict(tag_name=tag, assets=[asset])).encode()
        with patch.object(updates, "fetch", return_value=io.BytesIO(body)):
            return app.api("updates", {"check": True})["latest"]

    def test_only_newer_installable_releases(self):
        self.assertEqual(self.found(), "0.10.0")
        self.assertEqual(self.found("v0.4.0"), "")
        self.assertEqual(self.found("v0.3.9"), "")
        self.assertEqual(self.found(name="PostBoard.exe"), "")
        self.assertEqual(self.found(digest=None), "")
        with self.assertRaises(ValueError):
            self.found("nightly")

    def test_no_check_outside_releases(self):
        with patch.object(updates, "current", lambda: ""), self.assertRaises(ValueError):
            updates.check()
        with self.assertRaises(ValueError):
            app.api("update", {})

    def test_bad_download_is_never_run(self):
        self.found()
        for body, runs in ((b"tampered", 0), (b"new", 1)):
            updates.lock.acquire()
            with patch.object(updates, "fetch", return_value=io.BytesIO(body)), patch.object(
                updates, "launch", return_value=1
            ) as launch:
                updates.install(app.HOME, updates.release)
            self.assertEqual(launch.call_count, runs)
            self.assertIn("Update failed", updates.message)
            self.assertFalse(updates.lock.locked())

    def test_installer_environment(self):
        with patch.dict(os.environ, _PYI_ARCHIVE_FILE="x", _MEIPASS2="y", LANTERN_PORT="1"):
            env = updates.child_env()
        self.assertEqual(env["LANTERN_PORT"], "1")
        self.assertFalse({"_PYI_ARCHIVE_FILE", "_MEIPASS2"} & set(env))


if __name__ == "__main__":
    unittest.main()
