from core import (FORMATS, database, latest_database, decode, early, format_of, nearest, rank,
                  window, parse, segments)
from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone, date
from pathlib import Path
import hashlib, sqlite3, json, uuid
import cards
import mtgdecks
import overlay
import share
import updates
import startup
import http.server, os, re, threading, time, webbrowser, secrets, zlib, sys

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get("LANTERN_HOME", Path.home() / "LanternArena")).resolve()
HOME.mkdir(exist_ok=True, parents=True)
PORT = int(os.getenv("LANTERN_PORT", "8765"))
HOST = f"127.0.0.1:{PORT}"
TOKEN = secrets.token_hex(24)
# The dashboard's files. Each one must also be listed in build_windows.py.
ASSETS = {
    "/styles.css": "text/css",
    "/ui.js": "text/javascript",
    "/PostBoard.svg": "image/svg+xml",
    "/Archivo.woff2": "font/woff2",
}
status = "Waiting for Arena folder"
wake = threading.Event()


@contextmanager
def conn():
    # Leaving "with sqlite3.connect()" commits but does not close the file.
    with closing(sqlite3.connect(HOME / "matches.sqlite", timeout=20)) as c:
        c.execute("pragma foreign_keys=ON")
        with c:
            yield c


with conn() as db:
    db.executescript("""
 CREATE TABLE IF NOT EXISTS views(mid TEXT,seat INTEGER,local INTEGER,author TEXT,summary TEXT,payload BLOB,PRIMARY KEY(mid,seat));
 CREATE UNIQUE INDEX IF NOT EXISTS own ON views(mid) WHERE local=1;
 CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
 CREATE TABLE IF NOT EXISTS snapshots(day TEXT PRIMARY KEY,body TEXT);
 CREATE TABLE IF NOT EXISTS cards(id TEXT PRIMARY KEY,name TEXT,body TEXT,at REAL);
 """)


def get(k, default=None):
    with conn() as c:
        r = c.execute("select v from settings where k=?", (k,)).fetchone()
    return json.loads(r[0]) if r else default


def put(k, v):
    with conn() as c:
        c.execute("insert or replace into settings values(?,?)", (k, json.dumps(v)))


def require(cond):
    if not cond:
        raise ValueError("Invalid PostBoard data or conflicting perspective")


def label(x):
    require(type(x) == str and 0 < len(x.strip()) <= 200 and x.isprintable())
    return x.strip()


def pack(x):
    return zlib.compress(json.dumps(x, separators=(",", ":")).encode(), 2)


def unpack(x):
    return json.loads(zlib.decompress(x))


def summary(x):
    return {
        **x,
        "games": [{k: v for k, v in g.items() if k != "frames"} for g in x["games"]],
    }


def counts(d):
    require(type(d) == dict and len(d) <= 300)
    for k, n in d.items():
        label(k)
        require(type(n) == int and 0 < n <= 300)
    return Counter(d)


def strings(a):
    require(type(a) == list and len(a) <= 1000)
    for s in a:
        label(s)


def validate(x):
    x["id"] = str(uuid.UUID(x["id"]))
    require(type(x["seat"]) == int and x["seat"] in (1, 2) and type(x["win"]) == bool)
    label(x["deck"])
    label(x["event"])
    datetime.fromisoformat(x["date"])
    main, side = counts(x["main"]), counts(x["side"])
    require(type(x["games"]) == list and 1 <= len(x["games"]) <= 5)
    for g in x["games"]:
        require(type(g["win"]) == bool and type(g["play"]) in (bool, type(None)))
        require(counts(g["boardout"]) <= main and counts(g["boardin"]) <= side)
        strings(g["seen"])
        strings(g["kept"])
        require(type(g["offers"]) == list and type(g["frames"]) == list)
        for a in g["offers"]:
            strings(a)
        for f in g["frames"]:
            require(
                type(f["turn"]) == int
                and f["active"] in (1, 2)
                and len(f["life"]) == 2
                and len(f["board"]) == 2
                and type(f["events"]) == list
                and type(f["foe"]) == int
                and all(type(n) == int for n in f["life"])
            )
            for a in f.get("tapped", []):
                require(type(a) == list and len(a) <= 1000 and all(type(i) == int for i in a))
            for a in [f["hand"], f["stack"], *f["board"]]:
                strings(a)
            for action, name, owner in f["events"]:
                label(action)
                label(name)
                require(owner in (0, 1, 2))


def format_key(x):
    """What a format set by hand applies to: the event, or one match if events say little."""
    return x["id"] if re.match("direct|unknown$", x["event"], re.I) else x["event"]


def formats(c):
    row = c.execute("select v from settings where k='formats'").fetchone()
    chosen = json.loads(row[0]) if row else {}
    return lambda x: chosen.get(format_key(x)) or format_of(x["event"])


def averages(c, x):
    """The archetype averages that apply to a match, and where they are from."""
    day = x["date"][:10]
    cached = c.execute("select v from settings where k='standard'").fetchone()
    if cached and formats(c)(x) == "Standard":
        data = json.loads(cached[0])
        idx = data["decks"]
        return idx, "MTGDecks · Standard · Last month · fetched " + data["day"]
    row = c.execute("select body from snapshots where day=?", (day,)).fetchone()
    if row:
        return json.loads(row[0]), window(date.fromisoformat(day))
    return None


def classify(c, x):
    found = averages(c, x)
    if not found:
        return
    idx, period = found
    games = x["games"]
    first = rank(games[0]["seen"], idx, True)
    full = rank(set(k for g in games for k in g["seen"]), idx, False)
    x.update(
        arch=full[0],
        first=first[0],
        read=dict(
            period=period,
            at=datetime.now(timezone.utc).isoformat(),
            scores=full[1],
            opening=first[1],
        ),
    )


def write(c, x, local, author):
    c.execute(
        "insert or replace into views values(?,?,?,?,?,?)",
        (x["id"], x["seat"], int(local), author, json.dumps(summary(x)), pack(x)),
    )


def ingest(rows, local, author):
    result = Counter()
    with conn() as c:
        c.execute("begin immediate")
        for x in rows:
            if not local:
                validate(x)
            mid = x["id"]
            seat = x["seat"]
            prior = c.execute(
                "select seat,local,summary from views where mid=?", (mid,)
            ).fetchall()
            same = next((r for r in prior if r[0] == seat), None)
            if same and (same[1] or not local):
                if not same[1] and not local:
                    old, _, source = fetch(c, mid, seat)
                    if (
                        len(old["games"]) == len(x["games"])
                        and old["win"] == x["win"]
                        and old["main"] == x["main"]
                        and old["side"] == x["side"]
                        and source == author
                        and not any(g["frames"] for g in old["games"])
                        and any(g["frames"] for g in x["games"])
                    ):
                        for a, b in zip(old["games"], x["games"]):
                            require(
                                a["win"] == b["win"]
                                and a["boardin"] == b["boardin"]
                                and a["boardout"] == b["boardout"]
                            )
                            for k in ("frames", "kept", "offers"):
                                a[k] = b[k]
                        write(c, old, False, source)
                        result["replay upgrades"] += 1
                        continue
                result["duplicates"] += 1
                continue
            for n, own, body in prior:
                if n == seat:
                    continue
                y = json.loads(body)
                require(
                    y["win"] != x["win"]
                    and [g["win"] for g in y["games"]]
                    == [not g["win"] for g in x["games"]]
                )
            if not local:
                for k in ("arch", "first"):
                    x[k] = label(x.get(k, "Pending"))
                x.pop("read", None)
                x.pop("changes", None)
            else:
                x.update(arch="Pending", first="Pending")
            if x["arch"] == "Pending":
                classify(c, x)
            write(c, x, local, author)
            result[
                "new matches" if not prior else "added or upgraded perspectives"
            ] += 1
    return dict(result)


def listing():
    with conn() as c:
        rows = [
            dict(json.loads(body), local=bool(own), author=a)
            for own, a, body in c.execute(
                "select local,author,summary from views order by local desc,seat,mid"
            )
        ]
        played = formats(c)
    for x in rows:
        x["format"] = played(x)
    return rows


early_cache = {}


def early_turns():
    """The first turns of every recorded game, read from replays once and kept."""
    out = {}
    with conn() as c:
        for mid, seat, size in c.execute("select mid,seat,length(payload) from views").fetchall():
            key = (mid, seat, size)
            if key not in early_cache:
                x, _, _ = fetch(c, mid, seat)
                early_cache[key] = [early(g) for g in x["games"]]
            out[f"{mid}/{seat}"] = early_cache[key]
    return out


def archetypes(rows):
    """Add the archetype each player's own deck belongs to, as "own".

    A list keeps the archetype it first matched, so results don't move between
    decks when the averages change. Names set by hand always win.
    """
    chosen, known = get("archetypes", {}), get("lists", {})
    learned, last, ids = {}, {}, {}
    with conn() as c:
        for x in sorted(rows, key=lambda x: x["date"], reverse=True):
            deck = (x["author"], x["deck"], x["format"])
            cards_in = json.dumps(sorted(x["main"].items()))
            if cards_in not in ids:
                ident = ids[cards_in] = hashlib.sha256(cards_in.encode()).hexdigest()[:20]
                if ident not in known:
                    found = averages(c, x)
                    name = nearest(x["main"], found[0]) if found else None
                    if name:
                        known[ident] = learned[ident] = name
            name = known.get(ids[cards_in])
            if name:
                last.setdefault(deck, name)
    if learned:
        put("lists", get("lists", {}) | learned)
    for x in rows:
        deck = (x["author"], x["deck"], x["format"])
        ident = ids[json.dumps(sorted(x["main"].items()))]
        # A list too unusual to match follows the deck's other lists.
        x["own"] = (chosen.get(deck[0], {}).get(deck[1])
                    or known.get(ident) or last.get(deck) or x["deck"])
    return rows


def fetch(c, mid, seat):
    r = c.execute(
        "select payload,local,author from views where mid=? and seat=?", (mid, seat)
    ).fetchone()
    if not r:
        raise ValueError("Unknown match")
    return unpack(r[0]), r[1], r[2]


def backfill(c):
    count = 0
    pending = c.execute("""select mid,seat from views
        where json_extract(summary,'$.arch')='Pending'""").fetchall()
    for mid, seat in pending:
        x, own, author = fetch(c, mid, seat)
        if x.get("changes"):
            continue
        classify(c, x)
        if x["arch"] != "Pending":
            write(c, x, own, author)
            count += 1
    return count


card_lock = threading.Lock()


def card_details(names):
    """Details for these cards, asking Scryfall only about new ones."""
    require(type(names) == list and len(names) <= 1000)
    names = sorted({label(n) for n in names if not str(n).startswith("#")})

    def saved():
        with conn() as c:
            rows = c.execute("select name,body,at from cards").fetchall()
        # A card Scryfall didn't know may be a new one, so ask again next week.
        return {n: json.loads(b) for n, b, at in rows
                if b != "null" or at > time.time() - 7 * 86400}

    with card_lock:
        known = saved()
        missing = [n for n in names if n not in known]
        if missing:
            found = cards.lookup(missing)
            with conn() as c:
                c.executemany(
                    "insert or replace into cards values(?,?,?,?)",
                    [(cards.ident(n), n, json.dumps(x), time.time()) for n, x in found.items()],
                )
            known |= found
    return {
        n: {k: v for k, v in known[n].items() if k not in ("url", "scan")}
        | dict(art=cards.ident(n) if known[n]["url"] else "",
               scan=cards.ident(n) if known[n].get("scan") else "")
        for n in names if known[n]
    }


def card_art(ident, field="url"):
    """A card's art, or its whole face with field="scan". Kept once downloaded."""
    with conn() as c:
        row = c.execute("select body from cards where id=?", (ident,)).fetchone()
    if not row or not json.loads(row[0]):
        raise ValueError("Unknown card")
    path = HOME / "Art" / (ident + ("-card" if field == "scan" else "") + ".jpg")
    if not path.exists():
        data = cards.picture(json.loads(row[0]).get(field, ""))
        path.parent.mkdir(exist_ok=True)
        part = path.with_suffix(f".{threading.get_ident()}.part")
        part.write_bytes(data)
        part.replace(path)
    return path.read_bytes()


refresh_lock = threading.Lock()
refresh_message = ""
next_check = 0


def progress(message):
    global refresh_message
    refresh_message = message


def refresh_standard():
    global next_check
    try:
        decks = mtgdecks.download(progress)
        data = dict(day=datetime.now(timezone.utc).date().isoformat(),
                    fetched=time.time(), decks=decks)
        with conn() as c:
            c.execute("insert or replace into settings values('standard',?)",
                      (json.dumps(data),))
            count = backfill(c)
        progress(f"Pending match views reviewed: {count}.")
        next_check = time.time() + 7 * 86400
    except Exception as error:
        progress(f"MTGDecks update failed ({error}). Saved data retained.")
        next_check = time.time() + 3600
    finally:
        refresh_lock.release()


def start_refresh(manual=False):
    global next_check
    if not manual and time.time() < next_check:
        return
    if not refresh_lock.acquire(blocking=False):
        return
    try:
        if not manual:
            next_check = get("standard", {}).get("fetched", 0) + 7 * 86400
            if time.time() < next_check:
                refresh_lock.release()
                return
        progress("Loading MTGDecks Standard averages…")
        threading.Thread(target=refresh_standard, daemon=True).start()
    except Exception:
        refresh_lock.release()
        raise


share_lock = threading.Lock()
share_wake = threading.Event()
share_seen = {}  # File signatures already read since PostBoard started.
share_wrote = {}  # What was last written to each folder.
share_state = {}  # What Settings shows about each folder.


def shared():
    """Sharing settings: who I am to friends, and the folders I share with."""
    s = get("share", {})
    return dict(id=s.get("id") or uuid.uuid4().hex[:12], name=s.get("name", ""),
                full=s.get("full", False), folders=s.get("folders", []),
                people=s.get("people", {}))


def share_view():
    s = shared()
    return dict(name=s["name"], full=s["full"], groups=[
        dict(folder=f, **share_state.get(f, dict(people=[], problem="", at=None)))
        for f in s["folders"]])


def take(sender, data, s):
    """Save a friend's new matches. One bad match doesn't block the others."""
    known = s["people"].get(sender)
    if not known:
        # The first name a friend uses sticks, so their matches stay together.
        name, taken = label(data["name"]), {p["name"] for p in s["people"].values()} | {"You"}
        n = 1
        while (author := name if n == 1 else f"{name} {n}") in taken:
            n += 1
        known = s["people"][sender] = dict(name=author, full=False)
    full = data.get("full") is True
    with conn() as c:
        have = set(c.execute("select mid,seat from views"))
    for x in data["matches"]:
        try:
            # Once replays are included, go through old matches again to add them.
            if (x["id"], x["seat"]) not in have or (full and not known["full"]):
                ingest([x], False, known["name"])
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            pass
    known["full"] = full


def share_folder(path, s):
    root, problems = share.folder(path), []
    with conn() as c:
        rows = c.execute("select mid,summary from views where local=1 order by mid").fetchall()
    # Summaries change with every correction, so they show when to write again.
    now = hashlib.sha256(json.dumps([s["name"], s["full"], rows]).encode()).hexdigest()
    if share_wrote.get(path) != now or not share.mine(root, s["id"]):
        data = exported([mid for mid, _ in rows], s["full"])
        share.write(root, s["name"], s["id"], dict(data, name=s["name"], full=s["full"]))
        share_wrote[path] = now
    people = []
    for sender, file, sig in share.others(root, s["id"]):
        if share_seen.get(str(file)) != sig:
            try:
                take(sender, share.read(file), s)
                share_seen[str(file)] = sig
            except ValueError as e:
                problems.append(str(e))
        if sender in s["people"]:
            people.append(s["people"][sender]["name"])
    return dict(people=people, problem=". ".join(problems), at=time.time())


def share_now():
    with share_lock:
        s = shared()
        for path in s["folders"]:
            try:
                share_state[path] = share_folder(path, s)
            except (OSError, ValueError) as e:
                # A drive that is offline keeps what was read before.
                old = share_state.get(path, dict(people=[], at=None))
                share_state[path] = old | dict(problem=str(e) if type(e) == ValueError
                                               else "PostBoard can't write to that folder. Ask its owner for edit access.")
        if s["folders"]:
            put("share", s)


def share_watch():
    while True:
        try:
            share_now()
        except Exception:
            pass  # Retried next time; the folder's own problems are shown in Settings.
        share_wake.wait(60)
        share_wake.clear()


def sync(day):
    end = date.fromisoformat(day)
    require(end <= datetime.now(timezone.utc).date() and end.isoformat() == day)
    folder = HOME / "References" / window(end)
    folder.mkdir(parents=True, exist_ok=True)
    d = {p.stem: parse(p.read_text("utf-8-sig")) for p in sorted(folder.glob("*.txt"))}
    if len(d) < 2:
        raise ValueError("Need 2+ average deck files in " + str(folder))
    with conn() as c:
        c.execute("insert or replace into snapshots values(?,?)", (day, json.dumps(d)))
        count = backfill(c)
    return f"{len(d)} averages loaded. Reviewed {count} pending perspectives."


def watch():
    global status
    filesig = None
    lastday = ""
    cardsig = None
    names = None
    skipped = set()
    lastsync = ""
    while True:
        try:
            day = datetime.now(timezone.utc).date().isoformat()
            if day != lastday:
                lastday = day
                try:
                    lastsync = sync(day)
                except ValueError as e:
                    lastsync = str(e)
            cfg = get("config")
            if time.time() >= next_check:
                with conn() as c:
                    if cfg or c.execute("select 1 from views limit 1").fetchone():
                        start_refresh()
            if cfg:
                folder = Path(cfg["folder"])
                files = list((folder / "Logs").rglob("UTC_Log*.log"))
                if not files:
                    raise ValueError("No UTC logs found under MTGA_Data/Logs")
                sig = (
                    cfg["player"],
                    {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in files},
                )
                # Arena can add or replace its card database while we are running.
                # If the new one can't be read yet, stop here and retry next scan:
                # saving with the old one would lose the new cards for good.
                source = latest_database(folder)
                info = source.stat()
                newsig = (str(source), info.st_size, info.st_mtime_ns)
                if cardsig != newsig:
                    names = database(source)
                    cardsig = newsig
                if filesig != sig:
                    status = "Reading Arena logs…"
                    # Only re-read changed sessions and the preceding file for a reconnect.
                    ordered = sorted(files, key=lambda p: p.stat().st_mtime)
                    changed = [
                        i
                        for i, p in enumerate(ordered)
                        if not filesig
                        or filesig[0] != cfg["player"]
                        or filesig[1].get(str(p)) != sig[1][str(p)]
                    ]
                    batch = [
                        ordered[i]
                        for i in sorted(
                            {j for i in changed for j in (i - 1, i) if j >= 0}
                        )
                    ]
                    groups, titles = segments(batch)
                    with conn() as c:
                        known = {
                            r[0]
                            for r in c.execute("select mid from views where local=1")
                        }
                    for mid, parts in groups.items():
                        if mid in known:
                            continue
                        # One bad match must not block the others. Database errors
                        # are not about the match, so they still retry the scan.
                        try:
                            x = decode(
                                mid, "".join(parts), titles[mid], cfg["player"], names
                            )
                            if x:
                                ingest([x], True, "You")
                                share_wake.set()
                            skipped.discard(mid)
                        except sqlite3.Error:
                            raise
                        except Exception:
                            skipped.add(mid)
                    filesig = sig
                status = "Watching Arena · " + time.strftime("%H:%M")
                if skipped:
                    status += f" · Matches that could not be saved: {len(skipped)}"
        except Exception as e:
            status = "Check setup: " + (str(e) or "Missing Arena card database")
        wake.wait(30)
        wake.clear()


# Shared with the button over Arena, which reads it while it runs.
button = overlay.DEFAULT | get("overlay", {})
page_seen = False  # Whether a dashboard page has talked to this run.


def find_arena():
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if not os.getenv(variable):
            continue
        for location in ("Wizards of the Coast/MTGA", "Steam/steamapps/common/MTGA",
                         "Epic Games/MagicTheGathering"):
            folder = Path(os.environ[variable]) / location / "MTGA_Data"
            if (folder / "Logs").is_dir():
                return str(folder)
    return ""


def exported(ids, full):
    """My own seat's matches, as the file friends import."""
    ids = set(ids)
    with conn() as c:
        rows = []
        for mid, raw in c.execute("select mid,payload from views where local=1 order by mid"):
            if mid not in ids:
                continue
            x = unpack(raw)
            x.pop("changes", None)
            x.pop("read", None)
            if not full:
                for g in x["games"]:
                    g.update(offers=[], kept=[], frames=[])
            rows.append(x)
    return dict(version=1, matches=rows)


def api(path, q):
    if path == "cards":
        return card_details(q["names"])
    if path == "early":
        return early_turns()
    if path == "stop":
        threading.Thread(target=server.shutdown, daemon=True).start()
        return "Tracker stopped"
    if path == "updates":
        return updates.check() if q.get("check") else updates.state()
    if path == "update":
        return updates.start(HOME)
    if path == "refresh":
        start_refresh(True)
        return "Updating Standard archetypes…"
    if path == "meta" or path == "state":
        data = get("standard", {})
        meta = dict(day=data.get("day"), names=list(data.get("decks", {})),
                    message=refresh_message, busy=refresh_lock.locked())
        if path == "meta":
            return meta
        with conn() as c:
            dates = [a for (a,) in c.execute("select day from snapshots")]
        return dict(
            rows=archetypes(listing()), meta=meta, formats=FORMATS,
            config=get("config", {}),
            detected="" if get("config") else find_arena(),
            status=status,
            update=updates.state(),
            startup=startup.state(),
            overlay=dict(supported=overlay.SUPPORTED, on=button["on"]),
            share=share_view(),
            home=str(HOME),
            dates=dates,
        )
    if path == "config":
        if not q["player"].strip():
            raise ValueError("Enter your Arena display name first.")
        folder = Path(q["folder"].strip().strip('"'))
        if not folder.is_absolute() or str(folder).startswith(("\\", "//")):
            raise ValueError("Paste the full path to your Arena folder from File Explorer.")
        if folder.name.lower() != "mtga_data":
            folder = folder / "MTGA_Data"
        if not (folder / "Logs").is_dir():
            raise ValueError("No Arena logs folder here. Open Arena, enable Detailed Logs and check the folder.")
        cfg = get("config", {})
        if cfg and cfg["player"].casefold() != q["player"].strip().casefold():
            raise ValueError("Use a separate LANTERN_HOME for a different player.")
        put("config", dict(folder=str(folder), player=label(q["player"])))
        wake.set()
        return "Watching enabled"
    if path == "startup":
        require(type(q["on"]) == bool)
        if q["on"]:
            startup.enable()
        else:
            startup.disable()
        put("startup", q["on"])
        return startup.state()
    if path == "overlay":
        require(type(q["on"]) == bool)
        button["on"] = q["on"]
        put("overlay", button)
        return dict(supported=overlay.SUPPORTED, on=button["on"])
    if path == "archetype":
        author, deck = label(q["author"]), label(q["deck"])
        chosen = get("archetypes", {})
        if q["name"].strip():
            chosen.setdefault(author, {})[deck] = label(q["name"])
        else:
            chosen.get(author, {}).pop(deck, None)
        put("archetypes", chosen)
        return next((x["own"] for x in archetypes(listing())
                     if (x["author"], x["deck"]) == (author, deck)), "")
    if path == "sync":
        return sync(q["day"])
    if path == "import":
        require(q["data"]["version"] == 1 and type(q["data"]["matches"]) == list)
        author = label(q["author"])
        require(author != "You")
        return ingest(q["data"]["matches"], False, author)
    if path == "export":
        return exported(q["ids"], q["full"])
    if path == "share":
        require(type(q["full"]) == bool)
        name = label(q["name"])
        if name == "You":
            raise ValueError("Use the name your friends know you by.")
        root = str(share.folder(q["folder"])) if q["folder"].strip() else None
        with share_lock:
            s = shared()
            s.update(name=name, full=q["full"])
            if root and root not in s["folders"]:
                s["folders"].append(root)
            put("share", s)
        share_now()
        return share_view()
    if path == "unshare":
        with share_lock:
            s = shared()
            require(q["folder"] in s["folders"])
            s["folders"].remove(q["folder"])
            put("share", s)
            share_wrote.pop(q["folder"], None)
            share_state.pop(q["folder"], None)
            try:
                share.remove(Path(q["folder"]), s["id"])
            except OSError:
                pass
            left = Path(q["folder"]).is_dir() and not share.mine(Path(q["folder"]), s["id"])
        return dict(share_view(), removed=left)
    with conn() as c:
        c.execute("begin immediate")
        x, own, a = fetch(c, q["id"], q["seat"])
        if path == "match":
            return x
        if path == "format":
            require(q["name"] in FORMATS)
            row = c.execute("select v from settings where k='formats'").fetchone()
            chosen = json.loads(row[0]) if row else {}
            chosen[format_key(x)] = q["name"]
            c.execute("insert or replace into settings values('formats',?)", (json.dumps(chosen),))
            # Opponents left unnamed can be compared once their format is known.
            backfill(c)
            return q["name"]
        if path == "correct":
            new = label(q["name"])
            x.setdefault("changes", []).append(
                [datetime.now(timezone.utc).isoformat(), x["arch"], new]
            )
            x["arch"] = new
        elif path == "assign":
            require(x["arch"] == "Pending" and not x.get("changes"))
            classify(c, x)
            if x["arch"] == "Pending":
                raise ValueError("No eligible averages. Check Matchups or add a local reference for " + x["date"][:10])
        else:
            raise ValueError("Unknown operation")
        write(c, x, own, a)
        return x["arch"]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, b, mime="application/json", code=200, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", cache)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.send_error(404)
        if self.path in ASSETS:
            return self.respond(
                (ROOT / self.path[1:]).read_bytes(), ASSETS[self.path]
            )
        if self.path.startswith(("/art/", "/card/")):
            kind, ident = self.path[1:].split("/", 1)
            try:
                picture = card_art(ident, "scan" if kind == "card" else "url")
            except Exception:  # Offline or unknown: the page shows the card without art.
                return self.send_error(404)
            return self.respond(picture, "image/jpeg", cache="max-age=604800")
        if self.path != "/":
            return self.send_error(404)
        self.respond(
            (ROOT / "index.html").read_bytes().replace(b"__TOKEN__", TOKEN.encode()),
            "text/html",
        )

    def do_POST(self):
        if (
            self.headers.get("Host") != HOST
            or self.headers.get("Origin") != "http://" + HOST
            or self.headers.get("X-Lantern") != TOKEN
        ):
            return self.send_error(403)
        global page_seen
        page_seen = True
        try:
            n = int(self.headers["Content-Length"])
            require(0 < n < 100_000_000)
            out = api(self.path[1:], json.loads(self.rfile.read(n)))
            b = json.dumps(out, allow_nan=False).encode()
        except Exception as e:
            return self.respond(json.dumps(str(e)[:300]).encode(), code=400)
        self.respond(b)


class Server(http.server.ThreadingHTTPServer):
    # On Windows, address reuse would let a second copy share the port.
    allow_reuse_address = os.name != "nt"


def repair_startup():
    # Only the data folder that turned startup on may move the entry, so a
    # copy using another LANTERN_HOME (such as the build test) leaves it alone.
    try:
        if get("startup"):
            startup.repair()
    except (OSError, ValueError):
        pass


if __name__ == "__main__":
    url = "http://" + HOST + "/"
    silent = "--silent" in sys.argv
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        if not silent:
            webbrowser.open(url)
        sys.exit()
    repair_startup()
    threading.Thread(target=watch, daemon=True).start()
    threading.Thread(target=updates.watch, daemon=True).start()
    threading.Thread(target=share_watch, daemon=True).start()
    if not silent:
        webbrowser.open(url)
    arena_button = overlay.start(url, button, lambda x: put("overlay", x), lambda: page_seen,
                                 lambda: get("config", {}).get("folder"))
    server.serve_forever()
    if arena_button:
        arena_button.stop()
