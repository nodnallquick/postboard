"""Edge cases for turning Arena logs into matches. Every log here is made up."""
import json, os, tempfile, unittest, uuid
from pathlib import Path

import core
from core import decode, early, segments
from test_app import app  # test_app points LANTERN_HOME at a temporary folder first

ME, FOE = 1, 2
NAMES = {1: "Island", 2: "Bear", 3: "Bolt", 4: "Negate", 5: "Duress", 6: "Goblin"}
MAIN = [1] * 52 + [2] * 4 + [3] * 4
SIDE = [4] * 3 + [5] * 2
# Game 2 swaps two Bolts for two Negates. Game 3 swaps one Bear for one Duress.
MAIN2 = [1] * 52 + [2] * 4 + [3] * 2 + [4] * 2
SIDE2 = [4] + [5] * 2 + [3] * 2
MAIN3 = [1] * 52 + [2] * 3 + [3] * 4 + [5]
SIDE3 = [4] * 3 + [5] + [2]
SWAP2 = ({"Negate": 2}, {"Bolt": 2})
SWAP3 = ({"Duress": 1}, {"Bear": 1})
HAND = [1, 1, 1, 2, 2, 3, 3]
HAND_B = [1, 1, 2, 2, 2, 3, 3]
HAND_C = [1, 1, 1, 1, 2, 3, 3]


def named(cards):
    return [NAMES[c] for c in cards]


def deck(main, side):
    out = dict(deckCards=main)
    if side:  # Arena leaves empty lists out
        out["sideboardCards"] = side
    return out


class Log:
    """Writes the few Arena messages the reader uses, one second apart."""

    def __init__(self, mid=None, main=MAIN, side=SIDE):
        self.mid = mid or str(uuid.uuid4())
        self.main, self.side = main, side
        self.lines = []
        self.ms = 1_771_621_200_000  # 2026-02-20T21:00:00Z
        self.next_id = 100
        self.hand_ids = []
        self.results = []
        self.game = 0

    def line(self, **body):
        self.ms += 1000
        self.lines.append(json.dumps(dict(timestamp=str(self.ms), **body)))

    def gre(self, *messages):
        self.line(greToClientEvent=dict(greToClientMessages=list(messages)))

    def title(self, name):
        self.lines.append(json.dumps(dict(CourseDeckSummary=dict(DeckId="x", Name=name))))
        return self

    def info(self, stage="GameStage_Play"):
        return dict(matchID=self.mid, gameNumber=self.game, stage=stage,
                    results=list(self.results))

    def connect(self, *extra, main=None, side=None):
        """Join or rejoin the match. The server sends the deck list each time."""
        self.lines.append("[UnityCrossThreadLogger]Connecting to matchId " + self.mid)
        players = [dict(playerName="Tester", systemSeatId=ME, teamId=ME, eventId="Test_Bo3"),
                   dict(playerName="Opponent", systemSeatId=FOE, teamId=FOE, eventId="Test_Bo3")]
        self.line(matchGameRoomStateChangedEvent=dict(gameRoomInfo=dict(
            gameRoomConfig=dict(reservedPlayers=players, matchId=self.mid))))
        self.gre(dict(connectResp=dict(deckMessage=deck(
            main or self.main, self.side if side is None else side))), *extra)
        return self

    def start(self):
        self.game += 1
        self.gre(dict(gameStateMessage=dict(gameInfo=self.info("GameStage_Start"))))
        return self

    def hand_state(self, cards, **more):
        self.hand_ids = list(range(self.next_id, self.next_id + len(cards)))
        self.next_id += len(cards)
        objects = [dict(instanceId=i, grpId=c, ownerSeatId=ME, type="GameObjectType_Card")
                   for i, c in zip(self.hand_ids, cards)]
        zone = dict(type="ZoneType_Hand", ownerSeatId=ME, objectInstanceIds=self.hand_ids)
        return dict(gameStateMessage=dict(gameObjects=objects, zones=[zone], **more))

    def offer(self, cards):
        self.gre(self.hand_state(cards), dict(mulliganReq=dict(mulliganType="London")))
        return self

    def bottom(self, count):
        self.hand_ids = self.hand_ids[count:]
        zone = dict(type="ZoneType_Hand", ownerSeatId=ME, objectInstanceIds=self.hand_ids)
        self.gre(dict(gameStateMessage=dict(zones=[zone])))
        return self

    def turn(self, number, active):
        self.gre(dict(gameStateMessage=dict(
            turnInfo=dict(turnNumber=number, activePlayer=active))))
        return self

    def foe_plays(self, card):
        i = self.next_id
        self.next_id += 1
        self.gre(dict(gameStateMessage=dict(
            gameObjects=[dict(instanceId=i, grpId=card, ownerSeatId=FOE,
                              type="GameObjectType_Card")],
            zones=[dict(type="ZoneType_Battlefield", objectInstanceIds=[i])],
            annotations=[dict(type=["AnnotationType_ZoneTransfer"], affectedIds=[i],
                              details=[dict(key="category", valueString=["PlayLand"])])])))
        return self

    def record(self, winner, scope="Game", reason="Game"):
        self.results.append(dict(scope="MatchScope_" + scope, winningTeamId=winner,
                                 result="ResultType_WinLoss", reason="ResultReason_" + reason))

    def over(self, winner, match=None, reason="Game", seen=True):
        """End the game, and the match too when match names its winner."""
        self.record(winner, reason=reason)
        if match:
            self.record(match, "Match", reason)
        if seen:
            self.gre(dict(gameStateMessage=dict(gameInfo=self.info("GameStage_GameOver"))))
        return self

    def ask_deck(self):
        self.gre(dict(submitDeckReq=dict(deck=deck(self.main, self.side))))
        return self

    def submit(self, main, side):
        self.line(payload=dict(submitDeckResp=dict(deck=deck(main, side))))
        return self

    def sideboard(self, main, side):
        return self.ask_deck().submit(main, side)

    def play(self, winner, first=ME, hand=HAND, **end):
        return self.start().offer(hand).turn(1, first).turn(2, 3 - first).over(winner, **end)


class LogTests(unittest.TestCase):
    def read(self, *files):
        """Write each argument to its own log file, oldest first, then read them all."""
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for n, lines in enumerate(files):
                path = Path(folder) / f"UTC_Log - {n}.log"
                path.write_text("\n".join(lines) + "\n", "utf8")
                os.utime(path, (1000 + n, 1000 + n))
                paths.append(path)
            groups, titles = segments(paths)
        return [decode(mid, "".join(parts), titles[mid], "Tester", NAMES)
                for mid, parts in groups.items()]

    def one(self, *files):
        found = self.read(*files)
        self.assertEqual(len(found), 1)
        self.assertIsNotNone(found[0], "The match was dropped")
        app.validate(json.loads(json.dumps(found[0])))  # must also survive sharing
        return found[0]

    def swaps(self, match):
        return [(g["boardin"], g["boardout"]) for g in match["games"]]

    def wins(self, match):
        return [g["win"] for g in match["games"]]


class Basics(LogTests):
    def test_single_game(self):
        log = Log().title("My Deck").connect().start().offer(HAND).turn(1, FOE)
        log.foe_plays(6).over(ME, match=ME)
        x = self.one(log.lines)
        self.assertEqual((x["id"], x["seat"], x["deck"], x["event"], x["win"]),
                         (log.mid, ME, "My Deck", "Test_Bo3", True))
        self.assertEqual(x["date"][:16], "2026-02-20T21:00")
        self.assertEqual(x["main"], {"Island": 52, "Bear": 4, "Bolt": 4})
        self.assertEqual(x["side"], {"Negate": 3, "Duress": 2})
        game, = x["games"]
        self.assertIs(game["play"], False)
        self.assertEqual(game["seen"], ["Goblin"])
        self.assertIn(["PlayLand", "Goblin", 2],
                      [e for f in game["frames"] for e in f["events"]])

    def test_format_comes_from_the_event(self):
        for event, name in {
            "Ladder": "Standard", "Traditional_Play": "Standard", "Constructed_BestOf3": "Standard",
            "Traditional_Historic_Ladder": "Historic", "Explorer_Play": "Pioneer",
            "Timeless_Ladder": "Timeless", "Alchemy_Play": "Alchemy",
            "Play_Brawl": "Standard Brawl", "Play_Brawl_Historic": "Brawl",
            "PremierDraft_ABC_20260101": "Limited", "DirectGameLimited": "Limited",
            "DirectGame": core.UNKNOWN, "Festival_2026": core.UNKNOWN,
        }.items():
            self.assertEqual(core.format_of(event), name, event)

    def test_early_turns_are_each_players_own(self):
        frame = lambda turn, active, *events: dict(turn=turn, active=active, events=list(events))
        got = early(dict(frames=[
            frame(0, 2, ["Draw", "Bear", 1]),
            frame(1, 2, ["CastSpell", "Goblin", 2]),
            frame(2, 1, ["Draw", "Bolt", 1], ["Draw", "?", 0]),
            frame(2, 1, ["CastSpell", "Bear", 1], ["CastSpell", "Duress", 2]),
            *[frame(t, 2 if t % 2 else 1) for t in range(3, 9)],
            frame(8, 1, ["CastSpell", "Negate", 2], ["CastSpell", "Island", 1]),
            dict(frame(9, 2, ["CastSpell", "Bolt", 1]), hand=["Bear", "#12"]),
        ]))
        self.assertEqual(got["turns"], [4, 5])
        self.assertEqual(got["drew"], [[1, "Bolt"]])
        self.assertEqual(got["left"], ["Bear"])
        # Turn 4 ends with the turn: neither player's later reply counts.
        self.assertEqual(got["cast"], [[2, 1, True, "Goblin"], [1, 1, True, "Bear"],
                                       [2, 1, False, "Duress"], [1, 4, True, "Island"]])
        self.assertIsNone(early(dict(frames=[])))

    def test_table_state(self):
        log = Log().connect().start().offer(HAND).turn(1, FOE).foe_plays(6)
        i = log.next_id - 1
        def show(tapped, *more):
            log.gre(dict(gameStateMessage=dict(gameObjects=[
                dict(instanceId=i, grpId=6, ownerSeatId=FOE, type="GameObjectType_Card",
                     **(dict(isTapped=True) if tapped else {})), *more],
                zones=[dict(type="ZoneType_Stack", objectInstanceIds=[m["instanceId"] for m in more])])))
        # Ability numbers overlap card numbers: this one is not a Bolt.
        show(True, dict(instanceId=900, grpId=3, ownerSeatId=FOE,
                        type="GameObjectType_Ability", objectSourceGrpId=6))
        show(False, dict(instanceId=901, grpId=3, ownerSeatId=FOE, type="GameObjectType_Ability"))
        frames = self.one(log.over(ME, match=ME).lines)["games"][0]["frames"]
        self.assertEqual([(f["tapped"], f["stack"]) for f in frames if f["stack"]],
                         [([[], [0]], ["Goblin ability"]), ([[], []], ["#3"])])

    def test_two_matches_in_one_file_stay_separate(self):
        a = Log().title("First").connect().play(ME, match=ME)
        b = Log().title("Second").connect().play(FOE, match=FOE)
        x, y = self.read(a.lines + b.lines)
        self.assertEqual((x["id"], x["deck"], x["win"]), (a.mid, "First", True))
        self.assertEqual((y["id"], y["deck"], y["win"]), (b.mid, "Second", False))

    def test_unfinished_match_is_not_saved(self):
        log = Log().connect().play(ME).sideboard(MAIN2, SIDE2).start().offer(HAND)
        self.assertEqual(self.read(log.lines), [None])


class Sideboarding(LogTests):
    def test_each_game_is_compared_with_game_one(self):
        log = Log().connect().play(ME).sideboard(MAIN2, SIDE2).play(FOE, first=FOE)
        log.sideboard(MAIN3, SIDE3).play(ME, match=ME)
        x = self.one(log.lines)
        self.assertEqual(self.swaps(x), [({}, {}), SWAP2, SWAP3])
        self.assertEqual(self.wins(x), [True, False, True])
        self.assertEqual([g["play"] for g in x["games"]], [True, False, True])
        self.assertEqual(x["main"], {"Island": 52, "Bear": 4, "Bolt": 4})
        self.assertEqual(x["side"], {"Negate": 3, "Duress": 2})

    def test_no_changes(self):
        log = Log().connect().play(FOE).sideboard(MAIN, SIDE).play(FOE, match=FOE)
        x = self.one(log.lines)
        self.assertEqual(self.swaps(x), [({}, {}), ({}, {})])
        self.assertFalse(x["win"])

    def test_deck_without_sideboard(self):
        x = self.one(Log(side=[]).connect().play(ME, match=ME).lines)
        self.assertEqual(x["side"], {})

    def test_missing_deck_submission_is_not_guessed(self):
        log = Log().connect().play(ME).ask_deck().play(ME, match=ME)
        self.assertEqual(self.read(log.lines), [None])


class Mulligans(LogTests):
    def test_keep_seven(self):
        game, = self.one(Log().connect().play(ME, match=ME).lines)["games"]
        self.assertEqual(game["offers"], [named(HAND)])
        self.assertEqual(game["kept"], named(HAND))

    def test_mulligan_to_five(self):
        log = Log().connect().start().offer(HAND).offer(HAND_B).offer(HAND_C)
        log.bottom(2).turn(1, ME).over(FOE, match=FOE)
        game, = self.one(log.lines)["games"]
        self.assertEqual(game["offers"], [named(HAND), named(HAND_B), named(HAND_C)])
        self.assertEqual(game["kept"], named(HAND_C[2:]))

    def test_hands_do_not_carry_into_the_next_game(self):
        log = Log().connect().start().offer(HAND).offer(HAND_B).bottom(1).turn(1, ME)
        log.over(ME).sideboard(MAIN2, SIDE2).play(ME, hand=HAND_C, match=ME)
        first, second = self.one(log.lines)["games"]
        self.assertEqual(len(first["offers"]), 2)
        self.assertEqual(second["offers"], [named(HAND_C)])
        self.assertEqual(second["kept"], named(HAND_C))


class Reconnects(LogTests):
    def rejoin(self, log, **deck_lists):
        """Reconnect mid-game: the server resends the deck and the whole game state."""
        state = dict(gameStateMessage=dict(type="GameStateType_Full", gameInfo=log.info()))
        return log.connect(state, **deck_lists)

    def test_during_game_one(self):
        log = Log().connect().start().offer(HAND).turn(1, ME)
        self.rejoin(log).turn(2, FOE).over(ME)
        log.sideboard(MAIN2, SIDE2).play(FOE).sideboard(MAIN3, SIDE3).play(ME, match=ME)
        x = self.one(log.lines)
        self.assertEqual(self.wins(x), [True, False, True])
        self.assertEqual(self.swaps(x), [({}, {}), SWAP2, SWAP3])
        self.assertEqual(x["games"][0]["kept"], named(HAND))

    def test_during_game_two(self):
        # Whether Arena resends the original or the current list, the swaps hold.
        for lists in ({}, dict(main=MAIN2, side=SIDE2)):
            with self.subTest(resent="current" if lists else "original"):
                log = Log().connect().play(FOE).sideboard(MAIN2, SIDE2)
                log.start().offer(HAND).turn(1, ME)
                self.rejoin(log, **lists).over(ME)
                log.sideboard(MAIN3, SIDE3).play(ME, match=ME)
                x = self.one(log.lines)
                self.assertEqual(self.swaps(x), [({}, {}), SWAP2, SWAP3])
                self.assertEqual(x["main"], {"Island": 52, "Bear": 4, "Bolt": 4})

    def test_during_sideboarding(self):
        log = Log().connect().play(ME).ask_deck().connect()
        log.sideboard(MAIN2, SIDE2).play(ME, match=ME)
        self.assertEqual(self.swaps(self.one(log.lines)), [({}, {}), SWAP2])

    def test_during_mulligans(self):
        log = Log().connect().start().offer(HAND)
        self.rejoin(log).gre(dict(mulliganReq=dict(mulliganType="London")))
        log.turn(1, ME).over(ME, match=ME)
        game, = self.one(log.lines)["games"]
        self.assertEqual(game["offers"], [named(HAND)])

    def test_after_restarting_arena(self):
        # Restarting starts a new log file, and the old one can stop mid-line.
        log = Log().title("My Deck").connect().start().offer(HAND).turn(1, ME)
        before = log.lines + ['{"timestamp": "1", "greToClientEvent": {"greToCl']
        log.lines = []
        self.rejoin(log).turn(2, FOE).over(FOE)
        log.sideboard(MAIN2, SIDE2).play(FOE, match=FOE)
        x = self.one(before, log.lines)
        self.assertEqual((x["deck"], x["win"]), ("My Deck", False))
        self.assertEqual(self.swaps(x), [({}, {}), SWAP2])
        self.assertEqual(x["games"][0]["kept"], named(HAND))

    def test_end_of_game_one_missed(self):
        # The next game's results still say who won it.
        log = Log().connect().start().offer(HAND).turn(1, ME).over(FOE, seen=False)
        log.connect().sideboard(MAIN2, SIDE2).play(ME)
        log.sideboard(MAIN3, SIDE3).play(ME, match=ME)
        x = self.one(log.lines)
        self.assertEqual(self.wins(x), [False, True, True])
        self.assertEqual(self.swaps(x), [({}, {}), SWAP2, SWAP3])

    def test_whole_game_missed_is_not_saved(self):
        # Game 2 never reached the log, so game 3 must not be filed under game 1.
        log = Log().connect().play(ME)
        log.game += 1
        log.over(FOE, seen=False)
        log.connect().sideboard(MAIN3, SIDE3).play(FOE, match=FOE)
        self.assertEqual(self.read(log.lines), [None])


class Concessions(LogTests):
    def test_opponent_concedes_before_hands(self):
        x = self.one(Log().connect().start().over(ME, match=ME, reason="Concede").lines)
        self.assertTrue(x["win"])
        game, = x["games"]
        self.assertEqual((game["play"], game["offers"], game["kept"]), (None, [], []))

    def test_conceding_during_mulligans(self):
        log = Log().connect().start().offer(HAND).offer(HAND_B)
        x = self.one(log.over(FOE, match=FOE, reason="Concede").lines)
        self.assertFalse(x["win"])
        game, = x["games"]
        self.assertEqual(game["offers"], [named(HAND), named(HAND_B)])
        self.assertEqual((game["play"], game["kept"]), (None, []))

    def test_conceding_the_match_in_game_one(self):
        log = Log().connect().start().offer(HAND).turn(1, ME)
        x = self.one(log.over(FOE, match=FOE, reason="Concede").lines)
        self.assertEqual((x["win"], self.wins(x)), (False, [False]))

    def test_conceding_the_match_after_winning_game_one(self):
        log = Log().connect().play(ME).sideboard(MAIN2, SIDE2).start()
        x = self.one(log.over(FOE, match=FOE, reason="Concede").lines)
        self.assertEqual((x["win"], self.wins(x)), (False, [True, False]))
        self.assertEqual(self.swaps(x)[1], SWAP2)

    def test_conceded_match_is_saved_once(self):
        log = Log().connect().start().over(ME, match=ME, reason="Concede")
        app.ingest([self.one(log.lines)], True, "You")
        self.assertEqual(app.ingest([self.one(log.lines)], True, "You"), {"duplicates": 1})
        row, = [r for r in app.listing() if r["id"] == log.mid]
        self.assertTrue(row["win"])


if __name__ == "__main__":
    unittest.main()
