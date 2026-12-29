import os, tempfile, copy, unittest, uuid, json, sqlite3, contextlib, runpy
from pathlib import Path

tmp = tempfile.TemporaryDirectory()
os.environ["LANTERN_HOME"] = tmp.name
import app
import hashlib, io, json
import updates
from unittest.mock import patch
import re, socket, threading
from urllib.error import HTTPError
from urllib.request import urlopen


def sample():
    return dict(
        id=str(uuid.uuid4()),
        seat=1,
        date="2026-02-20T21:00:00+00:00",
        deck="Test",
        event="Traditional_Ladder",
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


def match_log(mid, timestamp=True, extra=()):
    """A made-up one-game match: player Me in seat 1 beats a foe showing cards 2 and extra."""

    def line(state):
        obj = {"greToClientEvent": {"greToClientMessages": [{"gameStateMessage": state}]}}
        if timestamp:
            obj["timestamp"] = "1772000000000"
        return json.dumps(obj)

    foes = [
        dict(grpId=g, instanceId=g, ownerSeatId=2, type="GameObjectType_Card")
        for g in (2, *extra)
    ]
    main = ",".join(str(g) for g in [1] * (60 - len(extra)) + list(extra))
    return "\n".join([
        "Connecting to matchId " + mid,
        '"playerName": "Me", "systemSeatId": 1 "eventId": "test"',
        f'"deckCards": [{main}] "sideboardCards": [2]',
        line(dict(
            gameInfo=dict(matchID=mid, gameNumber=1),
            turnInfo=dict(turnNumber=1, activePlayer=1),
            gameObjects=foes,
        )),
        line(dict(gameInfo=dict(
            matchID=mid, gameNumber=1, stage="GameStage_GameOver",
            results=[dict(scope="MatchScope_Game", winningTeamId=1),
                     dict(scope="MatchScope_Match", winningTeamId=1)],
        ))),
    ]) + "\n"


class Arena:
    """A made-up MTGA_Data folder."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.raw = self.folder / "Downloads" / "Raw"
        self.raw.mkdir(parents=True)
        (self.folder / "Logs").mkdir()
        self.clock = 1_772_000_000
        app.put("config", dict(folder=str(self.folder), player="Me"))

    def stamp(self, path):
        self.clock += 60
        os.utime(path, (self.clock, self.clock))

    def cards(self, version, names):
        path = self.raw / f"Raw_CardDatabase_{version}.mtga"
        path.unlink(missing_ok=True)
        c = sqlite3.connect(path)
        c.execute("create table Cards(GrpId integer,TitleId integer)")
        c.execute("create table Localizations_enUS(LocId integer,Loc text)")
        c.executemany("insert into Cards values(?,?)", [(g, g) for g in names])
        c.executemany("insert into Localizations_enUS values(?,?)", names.items())
        c.commit()
        c.close()
        self.stamp(path)
        return path

    def log(self, name, text):
        path = self.folder / "Logs" / f"UTC_Log - {name}.log"
        path.write_text(text, "utf8")
        self.stamp(path)

    def watch(self, *between):
        """Run the real watch loop, calling each step between scans."""

        class Stop(Exception):
            pass

        steps = iter(between)

        def wait(_):
            step = next(steps, None)
            if not step:
                raise Stop
            step()

        with patch.object(app, "wake") as wake, patch.object(app, "start_refresh"):
            wake.wait.side_effect = wait
            try:
                app.watch()
            except Stop:
                pass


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

    def test_own_decks_group_by_archetype(self):
        def play(title, main, event="Ladder"):
            x = sample()
            x.update(deck=title, main=main, side={}, event=event)
            for g in x["games"]:
                g.update(boardin={}, boardout={})
            app.ingest([x], True, "You")
            return x["id"]

        def own():
            return {x["id"]: x["own"] for x in app.api("state", {})["rows"]}

        gears = play("Gears", {"Relic": 4, "Synth": 4, "Island": 20})
        tuned = play("Gears", {"Relic": 1, "Odd": 9, "Island": 18})
        other = play("Relics v2", {"Relic": 4, "Synth": 3, "Island": 21})
        brew = play("Brew", {"Odd": 4, "Strange": 4})
        old = play("Old", {"Relic": 4, "Synth": 4, "Island": 20, "X": 1}, "HistoricRanked")
        self.assertEqual(own()[gears], "Gears")
        decks = {"Artifacts": [{"relic": 4, "synth": 4}, {}], "Burn": [{"bolt": 4}, {}]}
        app.put("standard", dict(day="2026-12-29", fetched=0, decks=decks))
        got = own()
        self.assertEqual([got[i] for i in (gears, tuned, other, brew, old)],
                         ["Artifacts", "Artifacts", "Artifacts", "Brew", "Old"])
        # Later averages don't move decks that already have an archetype.
        app.put("standard", dict(day="2027-01-05", fetched=0, decks={
            "Renamed": decks["Artifacts"], "Burn": decks["Burn"]}))
        self.assertEqual(own(), got)
        change = dict(author="You", deck="Gears", name="Mine")
        self.assertEqual(app.api("archetype", change), "Mine")
        self.assertEqual([own()[i] for i in (gears, tuned, other)], ["Mine", "Mine", "Artifacts"])
        self.assertEqual(app.api("archetype", dict(change, name=" ")), "Artifacts")

    def test_formats_stay_apart(self):
        rows = {}
        for event in ("Traditional_Ladder", "Traditional_Explorer_Ladder", "DirectGame", "Festival_2026"):
            for n in range(2):
                x = sample()
                x.update(event=event)
                rows[event, n] = x
        decks = {"Alpha": [{"a": 4, "b": 4, "c": 4}, {}], "Beta": [{"d": 4}, {}]}
        app.put("standard", dict(day="2026-12-29", fetched=0, decks=decks))
        app.ingest(list(rows.values()), True, "You")

        def look(field):
            saved = {x["id"]: x[field] for x in app.api("state", {})["rows"]}
            return [saved[x["id"]] for x in rows.values()]

        self.assertEqual(look("format"), ["Standard"] * 2 + ["Pioneer"] * 2 + ["Unknown format"] * 4)
        # Only Standard matches are compared with Standard averages.
        self.assertEqual(look("arch"), ["Alpha"] * 2 + ["Pending"] * 6)
        # A challenge is set one match at a time, and an event all at once.
        app.api("format", dict(rows["DirectGame", 0], name="Standard"))
        app.api("format", dict(rows["Festival_2026", 0], name="Historic"))
        self.assertEqual(look("format")[4:], ["Standard", "Unknown format", "Historic", "Historic"])
        self.assertEqual(look("arch")[4:], ["Alpha"] + ["Pending"] * 3)
        with self.assertRaises(ValueError):
            app.api("format", dict(rows["DirectGame", 1], name="Made up"))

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

    def arena(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Arena(Path(folder.name) / "MTGA_Data")

    def test_new_card_database_while_running(self):
        arena = self.arena()
        old, new = str(uuid.uuid4()), str(uuid.uuid4())
        arena.cards("old", {1: "Island", 2: "Bear"})
        arena.log("1", match_log(old))

        def update():
            arena.cards("new", {1: "Island", 2: "Bear", 3: "New Card"})
            arena.log("2", match_log(new, extra=[3]))

        arena.watch(update)
        rows = {r["id"]: r for r in app.listing()}
        self.assertEqual(set(rows), {old, new})
        self.assertEqual(rows[new]["main"], {"Island": 59, "New Card": 1})
        self.assertEqual(rows[new]["games"][0]["seen"], ["Bear", "New Card"])

    def test_card_database_replaced_or_incomplete(self):
        arena = self.arena()
        mid = str(uuid.uuid4())
        path = arena.cards("same", {1: "Island", 2: "Bear"})
        arena.log("1", match_log(str(uuid.uuid4())))

        def partial():
            path.write_bytes(b"")
            arena.stamp(path)
            arena.log("2", match_log(mid, extra=[3]))

        def complete():
            # Nothing is saved with outdated names while the update is unreadable.
            self.assertNotIn(mid, {r["id"] for r in app.listing()})
            self.assertIn("Check setup", app.status)
            arena.cards("same", {1: "Island", 2: "Bear", 3: "New Card"})

        arena.watch(partial, complete)
        row = next(r for r in app.listing() if r["id"] == mid)
        self.assertEqual(row["games"][0]["seen"], ["Bear", "New Card"])

    def test_missing_timestamp_does_not_block_others(self):
        arena = self.arena()
        before, bad, after, later = (str(uuid.uuid4()) for _ in range(4))
        arena.cards("1", {1: "Island", 2: "Bear"})
        text = match_log(before) + match_log(bad, timestamp=False) + match_log(after)
        arena.log("1", text)
        arena.watch(lambda: arena.log("1", text + match_log(later)))
        self.assertEqual({r["id"] for r in app.listing()}, {before, after, later})
        self.assertIn("could not be saved: 1", app.status)

    def test_conflicting_match_does_not_block_others(self):
        arena = self.arena()
        clash, good = str(uuid.uuid4()), str(uuid.uuid4())
        shared = opposite(sample())
        shared.update(id=clash, win=True)
        shared["games"][0]["win"] = True
        app.ingest([shared], False, "Friend")
        arena.cards("1", {1: "Island", 2: "Bear"})
        arena.log("1", match_log(clash) + match_log(good))
        arena.watch()
        self.assertEqual({r["id"] for r in app.listing() if r["local"]}, {good})
        self.assertEqual({r["id"] for r in app.listing() if not r["local"]}, {clash})

    def test_database_failure_is_retried(self):
        arena = self.arena()
        mid = str(uuid.uuid4())
        arena.cards("1", {1: "Island", 2: "Bear"})
        arena.log("1", match_log(mid))
        ingest, calls = app.ingest, []

        def locked_once(*args):
            calls.append(args)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return ingest(*args)

        with patch.object(app, "ingest", locked_once):
            arena.watch(lambda: None)
        self.assertEqual({r["id"] for r in app.listing()}, {mid})


class FakeRegistry:
    """Just enough of winreg to run the startup tests off Windows."""

    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = "HKCU", 2, 1

    def __init__(self):
        self.keys = {}

    def CreateKeyEx(self, root, key, reserved=0, access=0):
        self.keys.setdefault(key, {})
        return self.OpenKey(root, key)

    def OpenKey(self, root, key, reserved=0, access=0):
        if root != self.HKEY_CURRENT_USER or key not in self.keys:
            raise FileNotFoundError(key)
        return contextlib.nullcontext(self.keys[key])

    def QueryValueEx(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        return key[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        key[name] = value

    def DeleteValue(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        del key[name]


class StartupTests(unittest.TestCase):
    def setUp(self):
        with app.conn() as c:
            c.execute("delete from settings")
        self.registry = FakeRegistry()
        self.use(app.startup, "winreg", self.registry)

    def use(self, *args, **kwargs):
        p = patch.object(*args, **kwargs)
        p.start()
        self.addCleanup(p.stop)

    def run_as(self, path):
        self.use(app.startup.sys, "frozen", True, create=True)
        self.use(app.startup.sys, "executable", path)

    def entry(self):
        return app.startup.read(app.startup.RUN)

    def test_off_by_default_then_on_and_off(self):
        self.run_as(r"C:\My Apps\PostBoard.exe")
        self.assertFalse(app.api("state", {})["startup"]["on"])
        app.repair_startup()
        self.assertIsNone(self.entry())
        self.assertTrue(app.api("startup", {"on": True})["on"])
        self.assertEqual(self.entry(), r'"C:\My Apps\PostBoard.exe" --silent')
        for _ in range(2):
            self.assertFalse(app.api("startup", {"on": False})["on"])
            self.assertIsNone(self.entry())

    def test_update_moves_entry(self):
        self.run_as(r"C:\Old\PostBoard.exe")
        app.api("startup", {"on": True})
        self.run_as(r"C:\New\PostBoard.exe")
        app.repair_startup()
        self.assertEqual(self.entry(), r'"C:\New\PostBoard.exe" --silent')
        # Removed outside PostBoard: stay removed.
        app.startup.disable()
        app.repair_startup()
        self.assertIsNone(self.entry())

    def test_other_data_folder_leaves_entry(self):
        self.run_as(r"C:\Old\PostBoard.exe")
        app.startup.enable()
        self.run_as(r"C:\Temp\PostBoard.exe")
        app.repair_startup()
        self.assertEqual(self.entry(), r'"C:\Old\PostBoard.exe" --silent')

    def test_switched_off_in_windows(self):
        app.startup.enable()
        for first, blocked in ((2, False), (3, True)):
            self.registry.keys[app.startup.APPROVED] = {"PostBoard": bytes([first] + [0] * 11)}
            self.assertEqual(app.startup.state()["blocked"], blocked)

    def test_long_path_rejected(self):
        self.run_as("C:\\" + "a" * 260 + "\\PostBoard.exe")
        with self.assertRaises(ValueError):
            app.api("startup", {"on": True})
        self.assertIsNone(self.entry())
        self.assertFalse(app.get("startup"))

    def test_source_command(self):
        line = app.startup.command()
        self.assertIn('app.py" --silent', line)

    def test_unsupported(self):
        self.use(app.startup, "winreg", None)
        self.assertFalse(app.startup.state()["supported"])
        with self.assertRaises(ValueError):
            app.startup.enable()

    def test_page_files_are_served(self):
        with app.Server(("127.0.0.1", 0), app.Handler) as server:
            host = "127.0.0.1:%d" % server.server_port
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            self.use(app, "HOST", host)
            with urlopen("http://" + host + "/") as r:
                page = r.read().decode()
            self.assertIn(app.TOKEN, page)
            linked = set(re.findall(r'(?:href|src)="(/[^"]+)"', page))
            self.assertEqual(linked, set(app.ASSETS))
            for path in linked:
                with urlopen("http://" + host + path) as r:
                    self.assertTrue(r.headers["Content-Type"].startswith(app.ASSETS[path]))
                    self.assertTrue(r.read())
            with self.assertRaises(HTTPError):
                urlopen("http://" + host + "/app.py")
            server.shutdown()

    def test_second_copy_exits(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with app.Server(("127.0.0.1", port), app.Handler):
            with self.assertRaises(OSError):
                app.Server(("127.0.0.1", port), app.Handler)
            # A quiet second copy leaves without a browser tab.
            with patch.dict(os.environ, LANTERN_PORT=str(port)), patch.object(
                app.sys, "argv", ["app.py", "--silent"]
            ), patch.object(app.webbrowser, "open") as browser:
                with self.assertRaises(SystemExit):
                    runpy.run_path(app.__file__, run_name="__main__")
            browser.assert_not_called()


class ShareTests(unittest.TestCase):
    """Two players' copies are two data folders sharing one synced folder."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for name in ("a", "b", "group", "other"):
            (Path(self.dir.name) / name).mkdir()
        self.schema = "\n".join(r[0] + ";" for r in self.read_schema())
        for who in ("a", "b"):
            with contextlib.closing(sqlite3.connect(self.at(who) / "matches.sqlite")) as c:
                c.executescript(self.schema)

    def read_schema(self):
        with app.conn() as c:
            return c.execute("select sql from sqlite_master where sql is not null").fetchall()

    def at(self, name):
        return Path(self.dir.name) / name

    @contextlib.contextmanager
    def player(self, who):
        fresh = dict(HOME=self.at(who), share_seen={}, share_wrote={}, share_state={})
        with patch.multiple(app, **fresh):
            yield

    def join(self, name, folder="group", full=False):
        return app.api("share", dict(name=name, folder=str(self.at(folder)), full=full))

    def test_matches_reach_the_group_and_only_the_group(self):
        ours, theirs = sample(), sample()
        with self.player("a"):
            app.ingest([ours], True, "You")
            self.assertEqual(self.join("Ann")["groups"][0]["people"], [])
            self.join("Ann", "other")
        with self.player("b"):
            app.ingest([theirs, opposite(ours)], True, "You")
            self.assertEqual(self.join("Bob")["groups"][0]["people"], ["Ann"])
            got = {(x["id"], x["seat"]): x["author"] for x in app.listing()}
            self.assertEqual(got[ours["id"], 1], "Ann")
            self.assertEqual(len(got), 3)
        with self.player("a"):
            app.share_now()
            self.assertEqual({x["author"] for x in app.listing()}, {"You", "Bob"})
        # Only my own seat goes out, never a friend's matches.
        for p in self.at("other").iterdir():
            self.assertEqual([x["id"] for x in app.share.read(p)["matches"]], [ours["id"]])

    def test_hands_stay_out_until_included(self):
        x = sample()
        x["games"][0]["frames"] = [dict(turn=1, active=1, life=[20, 20], hand=["Island"], foe=7,
                                        board=[[], []], stack=[], events=[], ms=0)]
        with self.player("a"):
            app.ingest([x], True, "You")
            self.join("Ann")
        with self.player("b"):
            self.join("Bob")
            self.assertEqual(app.api("match", x)["games"][0]["kept"], [])
        with self.player("a"):
            self.join("Ann", full=True)
        with self.player("b"):
            app.share_now()
            self.assertEqual(app.api("match", x)["games"][0]["kept"], ["Island"])

    def test_bad_files_do_not_block_good_ones(self):
        good, bad = sample(), dict(sample(), main={"Island": "<b>"})
        app.share.write(self.at("group"), "Ann", "a" * 12, dict(
            version=1, name="Ann", full=False, matches=[bad, "junk", good]))
        (self.at("group") / f"PostBoard-Cy-{'c' * 12}.postboard").write_bytes(b"half a file")
        app.share.write(self.at("group"), "Ann", "d" * 12, dict(
            version=1, name="Ann", full=False, matches=[sample()]))
        with self.player("b"):
            group, = self.join("Bob")["groups"]
            self.assertEqual(group["people"], ["Ann", "Ann 2"])
            self.assertIn("can't be read yet", group["problem"])
            self.assertEqual(len(app.listing()), 2)

    def test_leaving_removes_my_file_and_offline_folders_wait(self):
        with self.player("a"):
            app.ingest([sample()], True, "You")
            self.join("Ann")
            self.join("Annie")
            self.assertEqual(len(list(self.at("group").iterdir())), 1)
            self.at("group").rename(self.at("away"))
            app.share_now()
            self.assertIn("can't open", app.share_view()["groups"][0]["problem"])
            self.at("away").rename(self.at("group"))
            app.share_now()
            self.assertEqual(app.share_view()["groups"][0]["problem"], "")
            self.assertTrue(app.api("unshare", dict(folder=str(self.at("group"))))["removed"])
            self.assertEqual(list(self.at("group").iterdir()), [])
            with self.assertRaises(ValueError):
                app.api("share", dict(name="Ann", folder="relative", full=False))


class CardTests(unittest.TestCase):
    CARD = dict(name="Made Up // Other Half", colors=["U"], mana_cost="{1}{U} // {2}",
                cmc=2.0, type_line="Creature", rarity="rare", artist="Someone",
                image_uris=dict(art_crop=app.cards.IMAGES + "a.jpg"))

    def answer(self, *cards):
        return patch.object(app.cards, "urlopen", side_effect=lambda *a, **k: io.BytesIO(
            json.dumps(dict(data=list(cards))).encode()))

    def test_details_are_asked_for_once(self):
        with self.answer(self.CARD) as web:
            first = app.card_details(["Made Up", "Not A Card", "#123"])
            again = app.card_details(["Made Up", "Not A Card"])
        self.assertEqual(first, again)
        self.assertEqual(web.call_count, 1)
        sent = json.loads(web.call_args.args[0].data)
        self.assertEqual(sent, {"identifiers": [{"name": "Made Up"}, {"name": "Not A Card"}]})
        self.assertEqual(list(first), ["Made Up"])
        self.assertEqual((first["Made Up"]["cost"], first["Made Up"]["colors"]), ("{1}{U}", ["U"]))
        self.assertNotIn("url", first["Made Up"])

    def test_a_name_on_the_back_keeps_its_own_side(self):
        side = lambda name, kind: dict(name=name, type_line=kind, image_uris=dict(
            normal=app.cards.IMAGES + kind + ".jpg"))
        card = dict(name="Day // Night", card_faces=[side("Day", "Saga"), side("Night", "Creature")])
        with self.answer(card):
            got = app.cards.lookup(["Day", "Night"])
        self.assertEqual({n: (c["type"], c["scan"][-12:]) for n, c in got.items()},
                         {"Day": ("Saga", got["Day"]["scan"][-12:]), "Night": ("Creature", "Creature.jpg")})
        self.assertTrue(got["Day"]["scan"].endswith("Saga.jpg"))

    def test_art_is_kept_and_only_from_scryfall(self):
        with self.answer(self.CARD | dict(name="Pictured")):
            art = app.card_details(["Pictured"])["Pictured"]["art"]
        with patch.object(app.cards, "urlopen", side_effect=lambda *a, **k: io.BytesIO(b"\xff\xd8x")) as web:
            self.assertEqual(app.card_art(art), app.card_art(art))
        self.assertEqual(web.call_count, 1)
        with self.assertRaises(ValueError):
            app.card_art("../matches")
        elsewhere = app.cards.describe(self.CARD | dict(image_uris=dict(art_crop="http://127.0.0.1/a.jpg")))
        self.assertEqual(elsewhere["url"], "")
        with self.assertRaises(ValueError):
            app.cards.picture("http://127.0.0.1/a.jpg")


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


class OverlayTests(unittest.TestCase):
    def test_pictures_cover_every_scale_side_and_state(self):
        o = app.overlay
        rows = o.pictures((app.ROOT / "overlay.png").read_bytes())
        for scale in o.SCALES:
            for side in ("left", "right"):
                for state in o.STATES:
                    data, wide, high = o.pixels(rows, scale, side, state)
                    self.assertEqual(len(data), wide * high * 4)
                    middle = (high // 2 * wide + wide // 2) * 4
                    self.assertEqual(data[middle + 3], 255)
        x, y, wide, high = o.spot(o.SCALES[-1], "right", o.STATES[-1])
        self.assertEqual((len(rows), len(rows[0])), (y + high, (x + wide) * 4))

    def test_the_button_knows_when_a_match_is_being_played(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = Path(folder) / "Logs" / "Logs"
            logs.mkdir(parents=True)
            matches = app.overlay.Matches(lambda: folder)
            first = logs / "UTC_Log - 1.log"

            def after(text, path=first):
                with open(path, "ab") as f:
                    f.write(text)
                matches.check()
                return matches.playing

            start = b"[UnityCrossThreadLogger]Connecting to matchId x\n"
            end = b'[UnityCrossThreadLogger]Client.SceneChange {"fromSceneName":"None","toSceneName":"Home"}\n'
            self.assertFalse(after(b"menus\n"))
            self.assertTrue(after(start))
            self.assertTrue(after(b"a game ends, sideboarding\n" * 10))
            self.assertTrue(after(b'"stateType": "MatchGameRoomStateType_MatchCompleted"\n'))
            self.assertTrue(after(end[:30]))
            self.assertFalse(after(end[30:]))
            self.assertFalse(after(start + end))
            self.assertTrue(after(end + start))
            # Arena was closed mid-match and starts a new log.
            second = logs / "UTC_Log - 2.log"
            second.write_bytes(b"")
            os.utime(second, (first.stat().st_mtime + 60,) * 2)
            matches.check()
            self.assertFalse(matches.playing)
        self.assertIsNone(app.overlay.Matches(lambda: None).check())

    def test_the_button_starts_clear_of_untapped_tabs_and_the_friends_icon(self):
        o = app.overlay
        # Measured on Arena at 2560x1440: tabs end at 33% and the icon starts at 92.5%.
        for height, scale in ((720, 1), (1080, 1), (1080, 1.5), (1440, 1), (1440, 1.5), (2160, 2)):
            high = round(o.HEIGHT * scale)
            _, top = o.place((0, 0, height * 16 // 9, height), o.DEFAULT["side"], o.DEFAULT["y"], 44, high)
            self.assertGreater(top, height * 0.35)
            self.assertLess(top + high, height * 0.925)

    def test_a_drag_lands_where_it_was_dropped_and_stays_on_screen(self):
        o, area = app.overlay, (100, 50, 1100, 650)
        self.assertEqual(o.place(area, "right", 1, 44, 44), (1056, 606))
        side, y = o.dropped(area, 900, 300, 44)
        self.assertEqual((side, o.place(area, side, y, 44, 44)), ("right", (1056, 300)))
        self.assertEqual(o.dropped(area, 0, -500, 44), ("left", 0))
        self.assertEqual(o.dropped(area, 0, 5000, 44), ("left", 1))

    def test_display_scaling_uses_the_closest_picture(self):
        self.assertEqual([app.overlay.nearest_scale(d) for d in (96, 120, 144, 192, 480)],
                         [1, 1.25, 1.5, 2, 3])

    def test_only_a_browser_showing_postboard_is_brought_back(self):
        found = app.overlay.dashboard
        for title, program in (
            ("Decks · PostBoard - Google Chrome", "chrome.exe"),
            ("Rocks, Matchups · PostBoard — Mozilla Firefox", "firefox.exe"),
            ("Decks · PostBoard and 3 more pages - Personal - Microsoft\u200b Edge", "msedge.exe"),
        ):
            self.assertTrue(found(title, program), title)
        for title, program in (
            ("PostBoard - Claude Code - Google Chrome", "chrome.exe"),
            ("Fix it · PostBoard - Claude - Google Chrome", "chrome.exe"),
            ("nodnallquick/postboard: PostBoard tracker - Google Chrome", "chrome.exe"),
            ("Decks · PostBoard - Google Chrome", "code.exe"),
        ):
            self.assertFalse(found(title, program), title)

    def test_the_setting_is_saved_and_keeps_the_position(self):
        self.addCleanup(app.button.update, dict(app.overlay.DEFAULT))
        app.button.update(side="right", y=0.5)
        self.assertFalse(app.api("overlay", {"on": False})["on"])
        self.assertFalse(app.api("state", {})["overlay"]["on"])
        self.assertEqual(app.get("overlay"), dict(on=False, side="right", y=0.5))
        with self.assertRaises(ValueError):
            app.api("overlay", {"on": "yes"})


if __name__ == "__main__":
    unittest.main()
