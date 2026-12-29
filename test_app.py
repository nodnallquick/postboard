import os, tempfile, copy, unittest, uuid

tmp = tempfile.TemporaryDirectory()
os.environ["LANTERN_HOME"] = tmp.name
import app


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
            if not i:
                app.api("assign", x)
            self.assertEqual(app.listing()[0]["arch"], "Alpha")
        app.api("correct", dict(x, name="Custom"))
        app.ingest([x], True, "You")
        self.assertEqual(app.listing()[0]["arch"], "Custom")


if __name__ == "__main__":
    unittest.main()
