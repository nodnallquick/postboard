import os, tempfile, copy, unittest, uuid

tmp = tempfile.TemporaryDirectory()
os.environ["LANTERN_HOME"] = tmp.name
import app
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


if __name__ == "__main__":
    unittest.main()
