import json, re, hashlib, sqlite3, uuid, math
from pathlib import Path
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone, timedelta, date


def key(x):
    return x.split(" // ")[0].replace("’", "'").strip().casefold()


basics = set("forest plains island mountain swamp wastes".split())


UNKNOWN = "Unknown format"
FORMATS = ["Standard", "Alchemy", "Pioneer", "Historic", "Timeless", "Standard Brawl",
           "Brawl", "Gladiator", "Pauper", "Artisan", "Limited"]


def format_of(event):
    """The format behind an Arena event name such as Traditional_Ladder.

    Standard's own queues don't name it. Anything else that names no format, such as
    a direct challenge or a special event, is unknown rather than assumed Standard.
    """
    e = event.casefold()
    if re.search(r"draft|sealed|limited|cube|jump_?in", e):
        return "Limited"
    if "brawl" in e:
        return "Standard Brawl" if "standard" in e or e == "play_brawl" else "Brawl"
    for word, name in (("pauper", "Pauper"), ("artisan", "Artisan"), ("gladiator", "Gladiator"),
                       ("timeless", "Timeless"), ("explorer", "Pioneer"), ("pioneer", "Pioneer"),
                       ("alchemy", "Alchemy"), ("historic", "Historic"), ("standard", "Standard")):
        if word in e:
            return name
    if re.fullmatch(r"(traditional_)?(ladder|play)|constructed_bestof[13]", e):
        return "Standard"
    return UNKNOWN


def parse(text):
    main = Counter()
    side = Counter()
    dest = main
    for line in text.splitlines():
        t = line.strip()
        if t.lower() in ("deck", "mainboard", "maindeck"):
            dest = main
            continue
        if t.lower().startswith("sideboard") or (not t and sum(main.values()) >= 60):
            dest = side
            continue
        m = re.match(
            r"^(SB:\s*)?(\d+)x?\s+(.+?)(?:\s+\([A-Za-z0-9]+\)\s+\S+)?$", t, re.I
        )
        if m:
            (side if m[1] else dest)[key(m[3])] += int(m[2])
    if not 60 <= sum(main.values()) <= 250 or sum(side.values()) > 15:
        raise ValueError(
            "Expected a Standard deck with 60+ main and up to 15 sideboard cards"
        )
    return [dict(main), dict(side)]


def window(end):
    return (end - timedelta(days=13)).isoformat() + "_" + end.isoformat()


def rank(cards, index, first):
    obs = {key(x) for x in cards} - basics
    freq = Counter(k for a, b in index.values() for k in a)

    def wt(k):
        return 0.15 + math.log((len(index) + 1) / (1 + freq[k]))

    scores = []
    for group, (a, b) in index.items():
        hits = obs & set(a)
        extra = set() if first else (obs - set(a)) & set(b)
        score = sum(wt(k) * (0.5 + 0.125 * min(4, a[k])) for k in hits) + 0.25 * sum(
            wt(k) for k in extra
        )
        scores.append((score, group, group, sorted(hits), sorted(extra)))
    scores.sort(reverse=True)
    if len(scores) < 2:
        return "Awaiting averages", scores
    top, second = scores[:2]
    if len(top[3]) < 3 or top[0] < 1.0:
        return "Unknown", scores
    if top[0] - second[0] < max(0.5, 0.15 * top[0]) or not set(top[3]) - set(second[3]):
        return "Ambiguous", scores
    return top[1], scores


def nearest(main, index):
    """The archetype whose average list shares the most of this full deck."""
    deck = Counter()
    for name, n in main.items():
        if key(name) not in basics:
            deck[key(name)] += n
    freq = Counter(k for a, b in index.values() for k in a)
    # Lands and staples that many archetypes play say little.
    wt = {k: 0.15 + math.log((len(index) + 1) / (1 + freq[k])) for k in deck}
    whole = sum(wt[k] * n for k, n in deck.items())
    if not whole or len(index) < 2:
        return None
    (best, name), (second, _) = sorted(
        ((sum(wt[k] * min(n, a.get(k, 0)) for k, n in deck.items()) / whole, group)
         for group, (a, b) in index.items()),
        reverse=True,
    )[:2]
    return name if best >= 0.35 and best - second >= 0.05 else None


def early(g):
    """What each side did in its first turns, my draws and my final hand, or None.

    Turns are each player's own: my turn 2 is the second turn I take. A spell cast
    on the other player's turn belongs to the turn its caster took last.
    """
    turns, last, cast, drew = [0, 0], 0, [], []
    for f in g["frames"]:
        if f["turn"] and f["turn"] != last:
            last = f["turn"]
            turns[f["active"] - 1] += 1
        for action, name, owner in f["events"]:
            if not last or owner not in (1, 2) or name[0] in "#?":
                continue
            k = turns[owner - 1]
            own = f["active"] == owner
            # "Through turn 4" ends with that turn.
            if action == "CastSpell" and 1 <= k <= 4 and (own or k < 4):
                cast.append([owner, k, own, name])
            elif action == "Draw" and owner == 1:
                drew.append([max(k, 1), name])
    if not last:
        return None
    left = [c for c in g["frames"][-1]["hand"] if c[0] not in "#?"]
    return dict(turns=turns, cast=cast, drew=drew, left=left)


def latest_database(folder):
    return max(
        (folder / "Downloads" / "Raw").glob("Raw_CardDatabase_*.mtga"),
        key=lambda x: x.stat().st_mtime,
    )


def database(path):
    # Close it promptly: Windows can't replace a file that is still open.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return dict(
            db.execute(
                "select GrpId,Loc from Cards join Localizations_enUS on LocId=TitleId"
            )
        )


def segments(files):
    groups = defaultdict(list)
    decks = {}
    title = ""
    for f in sorted(files, key=lambda x: x.stat().st_mtime):
        chunks = f.read_text("utf8", errors="replace").split("Connecting to matchId ")
        for i, chunk in enumerate(chunks):
            if i:
                try:
                    mid = str(uuid.UUID(chunk[:36]))
                except ValueError:
                    continue
                if mid not in groups:
                    decks[mid] = title
                groups[mid].append(chunk)
            for n in re.finditer(
                r'"(?:CourseDeckSummary|Summary)":\s*\{.{0,105}?"Name":\s*"([^"]+)"',
                chunk,
            ):
                title = n[1]
    return groups, decks


def decode(mid, m, deck, player, names):
    if "MatchScope_Match" not in m:
        return
    seat = re.search(
        r'"playerName":\s*"' + re.escape(player) + r'",\s*"systemSeatId": (.)', m, re.I
    )
    if not seat:
        return
    me = int(seat[1])
    event = re.search(r'"eventId":\s*"([^"]+)"', m)

    def card(k):
        return names.get(k, "#" + str(k))

    def cards(s):
        return Counter(card(int(k)) for k in re.findall(r"\d+", s))

    # Each deck list with its position, to tell which game it was sent for.
    decks = [
        (d.start(), cards(d[1]))
        for d in re.finditer(r'"deckCards":\s*\[([^\]]+)\]', m)
    ]
    if not decks:
        return
    main = decks[0][1]
    # Arena omits an empty sideboard, so only look next to the first deck list.
    stop = decks[1][0] if len(decks) > 1 else len(m)
    side = re.compile(r'"sideboardCards":\s*\[([^\]]+)\]').search(m, decks[0][0], stop)
    side = cards(side[1]) if side else Counter()
    games = []
    seen = set()
    start = None
    winner = None
    g = None
    end = gamestart = 0
    for line in m.splitlines(keepends=True):
        begin, end = end, end + len(line)
        if '"greToClientEvent"' not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        for msg in obj.get("greToClientEvent", {}).get("greToClientMessages", []):
            st = msg.get("gameStateMessage", {})
            info = st.get("gameInfo", {})
            if info.get("matchID", mid).lower() != mid:
                continue
            num = info.get("gameNumber", len(games))
            if games and num > len(games) + 1:
                return  # A whole game is missing from the log
            if num == len(games) + 1:
                if not start:
                    start = int(obj["timestamp"])
                deck_now = main
                if games:
                    # Between games the server asks for a deck, then the player
                    # submits one. Reconnecting resends lists, so use the latest.
                    sent = [d for at, d in decks if gamestart <= at < begin]
                    if len(sent) < 2:
                        return
                    deck_now = sent[-1]
                gamestart = end
                g = dict(
                    play=None,
                    win=None,
                    offers=[],
                    kept=[],
                    frames=[],
                    seen=[],
                    boardin=dict(deck_now - main),
                    boardout=dict(main - deck_now),
                )
                games.append(g)
                ids = {}
                tapped = set()
                zones = {}
                hand = []
                turn = active = 0
                life = [20, 20]
                last = None
                seen = set()
            if not g:
                continue
            if (
                "mulliganReq" in msg
                and hand
                and not turn
                and (not g["offers"] or hand != g["offers"][-1])
            ):
                g["offers"].append(hand)
            if not st:
                continue
            for r in info.get("results", []):
                if r.get("scope") == "MatchScope_Match":
                    winner = r.get("winningTeamId")
            if info.get("stage") == "GameStage_GameOver":
                wins = [
                    r.get("winningTeamId")
                    for r in info.get("results", [])
                    if r.get("scope") == "MatchScope_Game"
                ]
                # Earlier results fill in a game whose ending was missed.
                for x, team in zip(games, wins):
                    if team:
                        x["win"] = team == me
            for o in st.get("gameObjects", []):
                if o.get("grpId") and o.get("instanceId"):
                    name = card(o["grpId"])
                    if o.get("type") == "GameObjectType_Ability":
                        # Ability numbers overlap card numbers, so name the source.
                        source = names.get(o.get("objectSourceGrpId"))
                        name = source + " ability" if source else f"#{o['grpId']}"
                    ids[o["instanceId"]] = (name, o.get("ownerSeatId"))
                    (tapped.add if o.get("isTapped") else tapped.discard)(o["instanceId"])
                    if (
                        o.get("ownerSeatId") == 3 - me
                        and o.get("type") == "GameObjectType_Card"
                        and not name.startswith("#")
                    ):
                        seen.add(name)
            g["seen"] = sorted(seen)
            for z in st.get("zones", []):
                typ = z.get("type", "").replace("ZoneType_", "")
                if typ in ("Hand", "Battlefield", "Stack", "Graveyard"):
                    zones[typ, z.get("ownerSeatId")] = z.get("objectInstanceIds", [])

            def lookup(i):
                return ids.get(i, ("?", None))

            hand = [lookup(i)[0] for i in zones.get(("Hand", me), [])]
            for p in st.get("players", []):
                if p.get("systemSeatNumber") in (1, 2) and "lifeTotal" in p:
                    life[int(p["systemSeatNumber"] != me)] = p["lifeTotal"]
            t = st.get("turnInfo", {})
            turn = t.get("turnNumber", turn)
            active = t.get("activePlayer", active)
            if turn == 1 and g["play"] is None and active:
                g["play"] = active == me
                g["kept"] = hand
            events = []
            for a in st.get("annotations", []):
                if "AnnotationType_ZoneTransfer" not in a.get("type", []):
                    continue
                cat = next(
                    (
                        d["valueString"][0]
                        for d in a.get("details", [])
                        if d.get("key") == "category" and d.get("valueString")
                    ),
                    None,
                )
                if cat:
                    for i in a.get("affectedIds", []):
                        n, owner = lookup(i)
                        events.append(
                            [cat, n, 0 if not owner else 1 if owner == me else 2]
                        )
            board = [
                [
                    i
                    for (kind, _), lst in zones.items()
                    if kind == "Battlefield"
                    for i in lst
                    if lookup(i)[1] == seat
                ]
                for seat in (me, 3 - me)
            ]
            state = dict(
                turn=turn,
                active=1 if active == me else 2,
                life=life[:],
                hand=hand,
                foe=len(zones.get(("Hand", 3 - me), [])),
                board=[[lookup(i)[0] for i in side] for side in board],
                # Positions in each side's board that are turned sideways.
                tapped=[[n for n, i in enumerate(side) if i in tapped] for side in board],
                stack=[
                    lookup(i)[0]
                    for (kind, _), lst in zones.items()
                    if kind == "Stack"
                    for i in lst
                ],
            )
            if events or state != last:
                g["frames"].append(
                    dict(
                        **state,
                        events=events,
                        ms=int(obj.get("timestamp", start)) - start,
                    )
                )
                last = state
    if not winner or not games or any(x["win"] is None for x in games):
        return
    for x in games:
        if not x["offers"] and x["kept"]:
            x["offers"] = [x["kept"]]
    return dict(
        id=mid,
        seat=me,
        date=datetime.fromtimestamp(start / 1000, timezone.utc).isoformat(),
        deck=deck or "Unnamed deck",
        event=event[1] if event else "Unknown",
        main=dict(main),
        side=dict(side),
        win=winner == me,
        games=games,
    )
