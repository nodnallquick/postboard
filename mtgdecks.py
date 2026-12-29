"""Read public Standard archetype averages. No player information is sent."""
import base64
import html
import re
import time
from urllib.request import Request

from core import key
from net import urlopen

BASE = "https://mtgdecks.net/Standard"


def page(path):
    request = Request(BASE + path, headers={"User-Agent": "PostBoard/0.3 (MTG Arena tracker)"})
    with urlopen(request, timeout=12) as response:
        return response.read(3_000_000).decode("utf-8")


def archetypes(text):
    links = re.findall(r'<a href="https://mtgdecks.net/Standard/([a-z0-9-]+)" class="text-uppercase">([^<]+)</a>', text)
    return {html.unescape(name.strip()): slug for slug, name in links if slug != "rogue"}


def average_url(text, slug):
    match = re.search(r'goto="([A-Za-z0-9_+/=-]+)"[^>]*>Average Deck</span>', text)
    if not match:
        raise ValueError("Missing average deck link")
    path = base64.urlsafe_b64decode(match[1] + "===").decode()
    if not re.fullmatch(r"/Standard/" + re.escape(slug) + r"-analysis-\d+/all", path):
        raise ValueError("Unexpected average deck link")
    return path[len("/Standard"):-3] + "month"


def average(text):
    main, marker, rest = text.partition("Average Maindeck")
    if not marker or 'id="sideboard"' not in rest:
        raise ValueError("Missing average deck")
    body, side = rest.split('id="sideboard"', 1)
    def cards(section, minimum):
        rows = re.findall(r'(\d+)\s+<a href="/prices/[^>]*>([^<]+)</a>\s*</td>\s*<td[^>]*>([\d.]+)%', section)
        return {key(html.unescape(name)): int(n) for n, name, pct in rows
                if int(n) and float(pct) >= minimum}
    deck = cards(body.split("Other cards in main")[0], 0)
    if not 55 <= sum(deck.values()) <= 250 or len(deck) < 6:
        raise ValueError("Incomplete average deck")
    return [deck, cards(side, 10)]


def download(progress):
    targets = list(archetypes(page("")).items())[:24]
    if len(targets) < 8:
        raise ValueError("Could not read the MTGDecks Standard rankings")
    result = {}
    for number, (name, slug) in enumerate(targets, 1):
        progress(f"MTGDecks · {number}/{len(targets)} · {name}")
        try:
            time.sleep(1)
            path = average_url(page("/" + slug), slug)
            time.sleep(1)
            result[name] = average(page(path))
        except (ValueError, OSError) as error:
            if getattr(error, "code", None) in (403, 429):
                raise
            if number >= 4 and not result:
                raise
    if len(result) < len(targets) * 0.75:
        raise ValueError(f"Only {len(result)} of {len(targets)} averages available")
    return result
