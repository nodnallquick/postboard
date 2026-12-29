"""Look up card colors, costs and art on Scryfall. Only card names are sent."""
import hashlib
import json
import time
from urllib.request import Request

from core import key
from net import urlopen

API = "https://api.scryfall.com/cards/collection"
IMAGES = "https://cards.scryfall.io/"
HEADERS = {"User-Agent": "PostBoard/0.5 (MTG Arena tracker)", "Accept": "application/json"}
BATCH = 75  # Scryfall's limit for one request.
LIMIT = 3_000_000


def ident(name):
    return hashlib.sha256(name.encode()).hexdigest()[:20]


def describe(card, face=None):
    """Details to keep. face is the side that carries the name, if not the front."""
    face = face or (card.get("card_faces") or [{}])[0]
    images = card.get("image_uris") or face.get("image_uris") or {}
    art, scan = images.get("art_crop", ""), images.get("normal", "")
    return dict(
        colors=card.get("colors") or face.get("colors") or [],
        cost=(card.get("mana_cost") or face.get("mana_cost") or "").split(" // ")[0],
        cmc=card.get("cmc", 0),
        type=face.get("type_line") or card.get("type_line", ""),
        rarity=card.get("rarity", ""),
        artist=card.get("artist", ""),
        url=art if art.startswith(IMAGES) else "",
        scan=scan if scan.startswith(IMAGES) else "",
    )


def lookup(names):
    """Return {name: details}, with None for names Scryfall doesn't know."""
    found = dict.fromkeys(names)
    for start in range(0, len(names), BATCH):
        if start:
            time.sleep(0.1)
        batch = names[start:start + BATCH]
        body = json.dumps(dict(identifiers=[dict(name=n.split(" // ")[0]) for n in batch]))
        request = Request(API, body.encode(), HEADERS | {"Content-Type": "application/json"})
        with urlopen(request, timeout=15) as response:
            data = json.loads(response.read(20_000_000))["data"]
        known = {}
        for card in data:
            for x in [card, *card.get("card_faces", [])]:
                for field in ("name", "printed_name", "flavor_name"):
                    if x.get(field):
                        known.setdefault(key(x[field]), (card, x if x is not card else None))
        for name in batch:
            if key(name) in known:
                found[name] = describe(*known[key(name)])
    return found


def picture(url):
    if not url.startswith(IMAGES):
        raise ValueError("Unexpected card image address")
    with urlopen(Request(url, headers=HEADERS | {"Accept": "image/*"}), timeout=15) as response:
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT or not data.startswith(b"\xff\xd8"):
        raise ValueError("Unexpected card image")
    return data
