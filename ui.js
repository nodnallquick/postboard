"use strict";

/* Helpers --------------------------------------------------------------- */

const $ = (id) => document.getElementById(id),
  E = (x) =>
    String(x ?? "").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";"),
  plural = (n, one, many = one + "s") =>
    n.toLocaleString() + " " + (n === 1 ? one : many),
  icon = (name) => `<svg aria-hidden="true"><use href="#i-${name}" /></svg>`,
  distinct = (a) => [...new Set(a)],
  groups = (a, k) => {
    const m = new Map();
    for (const x of a) {
      const y = k(x);
      if (!m.has(y)) m.set(y, []);
      m.get(y).push(x);
    }
    return [...m].sort((a, b) => b[1].length - a[1].length);
  };

async function api(path, body = {}) {
  let r;
  try {
    r = await fetch("/" + path, {
      method: "POST",
      headers: HEADERS,
      body: JSON.stringify(body),
    });
  } catch {
    throw Error("PostBoard isn't running. Open it from the Start menu.");
  }
  // A page left open across a restart has an old token and gets a plain 403.
  if (r.status === 403) throw Error("PostBoard restarted. Reload this page.");
  const x = await r.json();
  if (!r.ok) throw Error(x);
  return x;
}

/* State ----------------------------------------------------------------- */

const PAGES = {
    decks: "Decks",
    archetypes: "Archetypes",
    matrix: "Matchup matrix",
    all: "All matches",
    settings: "Settings & sharing",
  },
  // These only make sense for one deck, so they open inside it.
  DECK = {
    overview: "Overview",
    matchups: "Matchups",
    sideboard: "Sideboard",
    early: "Early turns",
    matches: "Matches",
    hands: "Hands",
    list: "Deck list",
  },
  TABS = { ...PAGES, ...DECK },
  ALL = {
    author: "All contributors",
    deck: "All decks",
    version: "All versions",
    opp: "All opponents",
  },
  SCOPES = { Personal: "Mine", Shared: "Friends", Combined: "Everyone" },
  UNREAD = ["Pending", "Unknown", "Ambiguous", "Awaiting averages"],
  PAGE = 100;

let state,
  shown = "", // What the current view was drawn from, to skip idle redraws.
  tab = "decks",
  scope = "Personal",
  format = "", // Every page counts one format at a time. There is no way to mix them.
  pick = { ...ALL },
  seat = "Either",
  plan = "", // The matchup open under Sideboard.
  search = "",
  by = "deck", // What pages group your matches by: "deck" or "archetype".
  across = "archetype", // The same choice for the matchup matrix.
  order = "recent", // How Decks is sorted.
  measure = "match", // What the matchup matrix counts.
  early = null, // First turns of every game, by match and seat.
  by3 = { turn: 2, seat: "all", seen: 3, open: "", cards: "", plans: "", plan: "" }, // Choices on Early turns.
  arrive = null, // Filters to apply when the next page opens.
  info = {}, // Card details by name.
  limit = PAGE,
  sorts = {},
  pool = [],
  build = [], // The same matches before the Against filter.
  current,
  clock,
  updating = false;

const sig = (x) =>
  JSON.stringify([x.main, x.side].map((d) => Object.entries(d).sort()));

// One observation per match, chosen before any other filter.
const choose = (rows, scope, author) =>
  seen(rows, scope, author).filter((x) => x.format === format);
// Every match in scope once, whatever its format.
function seen(rows, scope, author) {
  const picked = new Map();
  for (const x of rows) {
    if (
      (scope === "Personal" && !x.local) ||
      (scope === "Shared" &&
        (x.local || (author !== ALL.author && x.author !== author)))
    )
      continue;
    const prior = picked.get(x.id);
    if (
      !prior ||
      (x.local && !prior.local) ||
      (x.local === prior.local && x.seat < prior.seat)
    )
      picked.set(x.id, x);
  }
  return [...picked.values()].sort((a, b) => b.date.localeCompare(a.date));
}

// Pages that already set every opponent side by side, so one can't be filtered to.
const EVERYONE = ["matchups", "sideboard", "list"];
const UNKNOWN = "Unknown format";
// Starts on the format played last, and leaves a format that has no matches here.
function pickFormat() {
  const all = groups(seen(state.rows, scope, pick.author), (x) => x.format).sort(
      (a, b) => (a[0] === UNKNOWN) - (b[0] === UNKNOWN),
    );
  if (all.length && !all.some(([f]) => f === format))
    format = newest((all[0][0] === UNKNOWN ? all : all.filter(([f]) => f !== UNKNOWN)).flatMap(([, a]) => a)).format;
  $("format").hidden = !all.length;
  $("f-format").innerHTML = all
    .map(([f, a]) => `<option value="${E(f)}"${f === format ? " selected" : ""}>${E(f)} (${a.length.toLocaleString()})</option>`)
    .join("");
}
function select() {
  pickFormat();
  const all = choose(state.rows, scope, pick.author),
    decks = [ALL.deck, ...distinct(all.map((x) => x.deck))];
  if (!decks.includes(pick.deck)) pick.deck = ALL.deck;
  const inDeck = all.filter(
      (x) => pick.deck === ALL.deck || x.deck === pick.deck,
    ),
    versions = [
      ALL.version,
      ...distinct(inDeck.map((x) => x.ver)).sort((a, b) => a.localeCompare(b, undefined, { numeric: true })),
    ];
  if (pick.deck === ALL.deck || !versions.includes(pick.version))
    pick.version = ALL.version;
  const inBuild = inDeck.filter(
      (x) => pick.version === ALL.version || x.ver === pick.version,
    ),
    opps = [ALL.opp, ...distinct(inBuild.map((x) => x.arch)).sort()];
  if (!opps.includes(pick.opp)) pick.opp = ALL.opp;
  build = inBuild;
  pool = inBuild.filter((x) => EVERYONE.includes(tab) || pick.opp === ALL.opp || x.arch === pick.opp);
  return { decks, versions, opps };
}

// Filters the reader set, not counting the deck they opened.
const filtered = () =>
  (tab in DECK ? ["version", "opp"] : ["author", "deck", "version", "opp"]).some(
    (k) => pick[k] !== ALL[k],
  ) ||
  (!(tab in DECK) && scope !== "Personal");

// Colors, costs and art fill in once known. Without them the page still works.
let asking = false;
async function loadCards() {
  const got = await learn(
    groups(state.rows, (x) => x.list).flatMap(([, a]) => {
      const x = newest(a);
      return [...Object.keys(x.main), ...Object.keys(x.side)];
    }),
  );
  if (got && tab !== "settings" && !$("dlg").open) render();
}
async function learn(cards) {
  const names = distinct(cards)
    .filter((n) => !(n in info) && !/^[#?]/.test(n))
    .slice(0, 1000);
  if (!names.length || asking) return false;
  asking = true;
  try {
    const got = await api("cards", { names });
    for (const n of names) info[n] = got[n] || null;
    return true;
  } catch {
    // Offline or refused: the next refresh asks again.
    return false;
  } finally {
    asking = false;
  }
}

async function load(auto = false) {
  let next;
  try {
    next = await api("state");
  } catch (e) {
    if (!updating) alertBar(e.message, "refresh", "Try again");
    if (!state) $("view").innerHTML = "";
    if (auto || !state) return;
    throw e;
  }
  showStatus(next.status);
  showUpdate(next.update);
  // Leave forms and an open review alone while they are in use.
  const busy = auto && (tab === "settings" || $("dlg").open || $("player")),
    data = JSON.stringify([next.rows, next.config, next.meta]);
  if (auto && state && data === shown) loadCards();
  if (busy || (auto && data === shown)) return;
  shown = data;
  state = next;
  const versions = new Map();
  state.rows.forEach((x, i) => (x.i = i));
  for (const x of [...state.rows].sort((a, b) => a.date.localeCompare(b.date))) {
    // The deck as saved in Arena, and the archetype it plays as.
    x.title = x.deck;
    x.list = x.title + (x.local ? "" : ` (${x.author})`);
    x.kind = x.own || x.title;
    if (!versions.has(x.list)) versions.set(x.list, []);
    const vs = versions.get(x.list),
      k = sig(x);
    if (!vs.includes(k)) vs.push(k);
    x.v = vs.indexOf(k) + 1;
    x.ver = `${x.list}, version ${x.v}`;
  }
  group(by);
  render();
  loadCards();
}
// Every page reads x.deck, so the same views serve one deck or a whole archetype.
function group(next) {
  by = next;
  for (const x of state?.rows || []) x.deck = by === "archetype" ? x.kind : x.list;
}
const newest = (a) => a.reduce((x, y) => (y.date > x.date ? y : x));

/* Records and marks ----------------------------------------------------- */

const games = (a) => a.flatMap((x) => x.games.map((g, i) => ({ ...g, n: i + 1, x }))),
  game1 = (a) => a.filter((g) => g.n === 1),
  postboard = (a) => a.filter((g) => g.n > 1),
  onPlay = (a) => a.filter((g) => g.play === true),
  onDraw = (a) => a.filter((g) => g.play === false),
  wins = (a) => a.filter((x) => x.win).length,
  rate = (a) => (a.length ? wins(a) / a.length : null),
  pct = (a) => (a.length ? Math.round(100 * rate(a)) + "%" : "–"),
  rec = (a) => wins(a) + "–" + (a.length - wins(a)),
  THIN = 5;

const rateHtml = (a) =>
    a.length
      ? `<span class="rate${a.length < THIN ? " thin" : ""}"><b class="${verdict(a)}">${pct(a)}</b><span>${rec(a)}</span></span>`
      : `<span class="quiet">–<span class="sr">No games</span></span>`,
  rateCol = (label, of) => ({
    label,
    cls: "num",
    sort: (r) => rate(of(r)),
    html: (r) => rateHtml(of(r)),
  });

const heatHtml = (a) =>
  a.length
    ? `<b>${pct(a)}</b><span>${rec(a)}</span>`
    : '<span aria-hidden="true">–</span><span class="sr">No games</span>';
// The tint uses the same careful estimate as sideboard plans: a few games stay near even.
function heatStyle(a) {
  if (!a.length) return "";
  const lean = (wins(a) + 2) / (a.length + 4) - 0.5;
  return ` style="--tint:var(--${lean < 0 ? "bad" : "good"}-cell);--much:${Math.min(100, Math.round(Math.abs(lean) * 400))}%"`;
}

function shift(g1, post) {
  const a = rate(g1),
    b = rate(post),
    at = (v) => (v * 100).toFixed(1) + "%",
    label = [a !== null && "Game 1 " + pct(g1), b !== null && "postboard " + pct(post)]
      .filter(Boolean)
      .join(", ");
  return `<span class="shift" role="img" aria-label="${label || "No games"}">${
    a !== null && b !== null
      ? `<i class="${b > a ? "up" : "down"}" style="left:${at(Math.min(a, b))};width:${at(Math.abs(a - b))}"></i>`
      : ""
  }${a !== null ? `<span class="mark" style="left:${at(a)}"></span>` : ""}${
    b !== null ? `<span class="mark post" style="left:${at(b)}"></span>` : ""
  }</span>`;
}

const shiftCol = (of) => ({
    label: '<span class="axis" aria-hidden="true"><span>0%</span><span>Even</span><span>100%</span></span><span class="sr">Game 1 to postboard</span>',
    help: "Game 1 to postboard",
    html: (r) => shift(game1(of(r)), postboard(of(r))),
  }),
  KEY1 = '<span class="key">Game 1</span>',
  KEY2 = '<span class="key post">Postboard</span>';

const strip = (list) =>
    `<span class="strip" role="img" aria-label="${list
      .map((g, i) => `Game ${i + 1} ${g.win ? "won" : "lost"}`)
      .join(", ")}">${list.map(tile).join("")}</span>`,
  tile = (g, i) =>
    `<span class="tile${i ? "" : " first"}${g.win ? " won" : ""}" aria-hidden="true">${g.win ? "W" : "L"}</span>`,
  result = (x) => {
    const w = wins(x.games);
    return `${x.win ? "Won" : "Lost"} ${w}–${x.games.length - w}`;
  };


function when(iso, long = false) {
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    year:
      long || d.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined,
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
const day = (iso) => {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, {
    year: d.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined,
    month: "short",
    day: "numeric",
  });
};

function cards(list) {
  if (!list.length) return '<span class="quiet">None</span>';
  const n = new Map();
  for (const c of list) n.set(c, (n.get(c) || 0) + 1);
  return `<ul class="cards">${[...n]
    .map(
      ([c, k]) =>
        `<li class="card">${cardName(c)}${k > 1 ? ` <b>×${k}</b>` : ""}</li>`,
    )
    .join("")}</ul>`;
}

/* Explanations ---------------------------------------------------------- */

// What each number means, in plain words. Tables look up their column labels here,
// as "table.Label" first and then "Label", so a stat reads the same everywhere.
const HELP = {
  "Match win rate": "Out of every 100 matches, how many you'd win at this pace. Best-of-three counts once, whoever wins the most games. The small number is wins, then losses.",
  "Match wins": "The share of whole matches you won. The small number is wins, then losses. 50% is even.",
  "Game 1": "How often you win the first game, before anyone changes their deck. It shows how your main deck does on its own.",
  Postboard: "How often you win games 2 and 3, after both players swap in sideboard cards. Higher than game 1 means your sideboarding is helping.",
  "Game 1 to postboard": "Your win rate before and after sideboarding on one line, from 0% on the left to 100% on the right. The round mark is game 1 and the diamond is games 2 and 3. Diamond further right is good.",
  "Recent matches": "Your latest matches, newest on the right. A green bar above the line is a win. A red bar below it is a loss.",
  Play: "Your win rate in the games where you took the first turn.",
  Draw: "Your win rate in the games where your opponent went first and you drew the extra card.",
  "On the play": "Your win rate in the games where you took the first turn.",
  "On the draw": "Your win rate in the games where your opponent went first and you drew the extra card.",
  All: "Your win rate across all of these games, whoever went first.",
  "All decks": "Your win rate against this opponent with all your decks added together.",
  "All archetypes": "Your win rate against this opponent with all your archetypes added together.",
  Matches: "How many matches this row is based on. The more there are, the more you can trust it.",
  Games: "How many games this row is based on. The more there are, the more you can trust it.",
  "phases.Games": "Game 1 is before sideboarding. Postboard is games 2 and 3, after it.",
  "recent.Games": "Each square is one game, in order. W is a win and L is a loss.",
  "matches.Games": "Each square is one game, in order. W is a win and L is a loss.",
  Wins: "The share of these games you won. The small number is wins, then losses.",
  suggested: "Starts from the plan you usually play here and changes it only when your games against this deck back a swap at 90% sure or more, with at least 10 games on each side. Weaker signs from all your matchups are listed as ideas to test. 50% sure means it can't tell.",
  right: "How likely this swap is right, from how you've done in games where you drew the card by turn 5 against games where you didn't. Higher is better in both lists. 50% means it can't tell, and 80% or more is a good sign. A low number is a swap to question, but the plan only changes once your games are 90% sure of something better.",
  "Played more": "Cards this plan kept in the deck, or brought in more of, compared with the plan above.",
  "Played fewer": "Cards this plan took out, or brought in fewer of, compared with the plan above.",
  plan: "Each plan is the exact set of cards you swapped after game 1. The best one has won most often, with short lucky runs held back: it ranks by (wins + 2) ÷ (games + 4). These are your results, not proof the plan caused them.",
  impact: "For each card, how you do when you've drawn it by turn 5 against when it's still in your deck, in game 1 and again after sideboarding. It's a hint, not proof: your opponent swaps cards too, and with this many cards one or two will stand out by luck.",
  "What it suggests": "What the two records say about swapping this card. It leans on the games after sideboarding, then checks whether game 1 agrees. When both agree, trust it more.",
  "Your swaps": "How often you took this card out, or put more of it in, across your games after sideboarding.",
  "impact.Game 1": "How sure PostBoard is that drawing this card helps in the first game, before anyone swaps cards. You haven't chosen what to cut yet, so it's the fairest read on the card itself.",
  "impact.Postboard": "How sure PostBoard is that drawing this card helps in games 2 and 3. It needs 10 games where you drew it and 10 where you didn't, and gives no verdict under 80% sure. 50% would be a coin flip.",
  "Drew it": "Your win rate when you had this card by your turn 5.",
  "Didn't draw it": "Your win rate when it was in your deck but hadn't turned up by your turn 5.",
  "Win rate": "The share of these games you won, then wins and losses. Green or red means clearly above or below your usual win rate here. Sorting goes easy on small numbers, so 3–0 doesn't jump to the top.",
  "Likely range": "A few games can mislead, so this shows where your real win rate probably sits. The dot is your record so far, the bar is the likely range, and the thin line is your usual win rate here. A shorter bar means a surer answer.",
  Evidence: "How seriously to take the row. Too early: fewer than 20 games. No clear difference: about your usual win rate. Worth watching: a gap that could still be luck. Strong: 50 or more games and unlikely to be luck.",
  mana: "Adds up the printed cost of every spell each player cast through their own turn 4, then compares the two. Ahead usually means you used your turns better. Free, discounted and X spells count at their printed cost, so those can be off.",
  first: "How your games went depending on what you did that turn. Open a row to see the exact cards. A play that wins often may just come from good hands, so treat it as a hint.",
  seen: "For each card, the chance of having it by that turn, beside how you did in games where you had none, one, or two or more. Drawing cards is luck, so this shows which cards you win with, not what to do.",
  "In deck": "Copies in your latest main deck. Side means it's only in the sideboard. Cut means you no longer play it.",
  "1+ on the play": "The chance of having at least one copy by that turn when you go first. It's exact math from your deck list: seven cards, then one draw a turn, with no mulligans.",
  "1+ on the draw": "The chance of having at least one copy by that turn when you go second, which gives you one more card.",
  "2+ on the play": "The chance of having two or more copies by that turn when you go first. Useful for cards you only want one of.",
  "Won with none": "Your win rate in games where you hadn't seen this card by that turn, though it was in your deck.",
  "With 1": "Your win rate in games where you'd seen exactly one copy by that turn.",
  "With 2+": "Your win rate in games where you'd seen two or more copies by that turn. Lower than With 1 can mean extra copies are weak.",
  theirs: "What this deck tends to do on each of its first four turns, from the games you've recorded. Use it to plan which answers to keep.",
  "theirs.turn": "How often they cast this card on that turn, out of the games that got that far. 4 of 12 means it happened in 4 of 12 games.",
  "sizes.Kept": "How many cards you started with. Each mulligan costs you one card.",
  lands: "How you did with each number of lands in a seven-card hand you kept. It helps you judge which hands are worth keeping.",
  "cards.Kept": "How many games you started with this card in hand.",
  "Wins with": "Your win rate when this card was in your starting hand.",
  "Wins without": "Your win rate when you started without it.",
  Difference: "Win rate with the card in your starting hand, minus without it. +10 means you won 10 more games in every 100 with it. Small samples swing a lot.",
  "In first seven": "Your win rate when this card was in the first seven cards you were dealt, whether you kept them or not.",
  left: "How often each card was still in your hand when the game ended. A high number can mean it's too slow, too situational, or one copy too many.",
  Drawn: "How many copies you drew across all of these games, starting hands included.",
  "Left in hand": "Copies you never used, out of all you drew. 28 of 90 means 28 of the 90 you drew were still in hand at the end.",
  "In wins": "The same count, only in games you won. Cards left over here often just weren't needed.",
  "In losses": "The same count, only in games you lost. High here is the warning sign: the card was stuck when you needed help.",
  "measure.match": "Each cell is the share of whole matches you won with that deck against that opponent.",
  "measure.game1": "Each cell is how often you won the first game, before sideboarding.",
  "measure.post": "Each cell is how often you won games 2 and 3, after sideboarding.",
  "measure.play": "Each cell is your win rate in games where you went first.",
  "measure.draw": "Each cell is your win rate in games where your opponent went first.",
};
// A question mark that explains the stat beside it on hover, focus or tap.
const tip = (key, name = key, id = key) =>
    HELP[key]
      ? `<button type="button" class="tip" id="tip-${E(id).replace(/\W+/g, "-")}" data-tip="${E(key)}" aria-label="What ${E(name)} means"><span aria-hidden="true">?</span></button>`
      : "",
  words = (html) => html.replace(/<[^>]*>/g, " ").trim(),
  titled = (title, key) => `<div class="titled"><h2>${title}</h2>${tip(key, words(title))}</div>`;

const edge = 8; // Closest a popover gets to the window.
let tipFor = null,
  tipWait = 0;
function showTip(at) {
  clearTimeout(tipWait);
  if (tipFor === at) return;
  hideTip();
  const box = $("tip");
  tipFor = at;
  box.textContent = HELP[at.dataset.tip];
  at.setAttribute("aria-describedby", "tip");
  box.showPopover();
  const a = at.getBoundingClientRect(),
    b = box.getBoundingClientRect(),
    left = Math.max(edge, Math.min(a.left + a.width / 2 - b.width / 2, document.documentElement.clientWidth - b.width - edge)),
    above = a.top - b.height - 4;
  box.style.left = left + "px";
  box.style.top = (above >= edge ? above : a.bottom + 4) + "px";
}
function hideTip() {
  clearTimeout(tipWait);
  if (!tipFor) return;
  tipFor.removeAttribute("aria-describedby");
  tipFor = null;
  $("tip").hidePopover();
}
document.addEventListener("pointerover", (e) => {
  const at = e.target.closest?.(".tip");
  if (at && e.pointerType === "mouse") showTip(at);
  else if (tipFor && e.target.closest?.("#tip")) clearTimeout(tipWait);
  else if (tipFor && e.pointerType === "mouse") {
    // Long enough to move the pointer onto the explanation.
    clearTimeout(tipWait);
    tipWait = setTimeout(() => document.activeElement !== tipFor && hideTip(), 150);
  }
});
document.addEventListener("focusin", (e) => (e.target.matches(".tip:focus-visible") ? showTip(e.target) : hideTip()));
document.addEventListener("click", (e) => {
  const at = e.target.closest?.(".tip");
  if (at) showTip(at);
  else if (!e.target.closest?.("#tip")) hideTip();
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !tipFor) return;
  e.preventDefault();
  hideTip();
});
document.addEventListener("scroll", hideTip, true);

/* Names of decks and archetypes lead to their pages: your own to its results, an
   opponent's to the matchup. Opponents nobody could name have no page. */
const deckLink = (name, kind = "deck") =>
    `<button class="text" data-act="deck" data-by="${kind}" data-deck="${E(name)}">${E(name)}</button>`,
  foeLink = (name, deck) =>
    UNREAD.includes(name)
      ? E(name)
      : `<button class="text" data-act="${deck ? "dig" : "against"}" ${deck ? `data-deck="${E(deck)}" ` : ""}data-opp="${E(name)}">${E(name)}</button>`,
  // Results for an opponent whatever you played.
  anyLink = (name) => `<button class="text" data-act="digAll" data-opp="${E(name)}">${E(name)}</button>`;

/* A card's name shows the card itself on hover, focus or tap. One name in each list
   takes the Tab key and the arrow keys move between the rest, so long tables don't
   become long tab trails. */
const cardName = (c) =>
  /^[#?]/.test(c) ? E(c) : `<span class="cardname" data-peek="${E(c)}" tabindex="-1">${E(c)}</span>`,
  LISTS = "table, ul, ol, p";
let peekFor = null,
  peekWait = 0;
function rove(root) {
  const seen = new Set();
  for (const el of root.querySelectorAll(".cardname")) {
    const list = el.closest(LISTS);
    if (!seen.has(list)) el.tabIndex = 0;
    seen.add(list);
  }
}
async function showPeek(at) {
  clearTimeout(peekWait);
  if (peekFor === at) return;
  hidePeek();
  peekFor = at;
  const c = at.dataset.peek;
  if (!(c in info)) await learn([c]);
  // The pointer may have moved on while Scryfall answered.
  if (peekFor !== at || !at.isConnected || !scan(c)) return;
  const box = $("peek");
  box.innerHTML = `<span>${E(c)}</span><img src="${scan(c)}" alt="" />`;
  box.showPopover();
  const a = at.getBoundingClientRect(),
    b = box.getBoundingClientRect(),
    wide = document.documentElement.clientWidth,
    right = a.right + 12,
    left = right + b.width + edge <= wide ? right : a.left - b.width - 12,
    beside = left >= edge,
    under = a.bottom + 8 + b.height + edge <= innerHeight ? a.bottom + 8 : a.top - b.height - 8;
  box.style.left = (beside ? left : Math.max(edge, Math.min(a.left, wide - b.width - edge))) + "px";
  box.style.top = (beside ? Math.max(edge, Math.min(a.top + a.height / 2 - b.height / 2, innerHeight - b.height - edge)) : Math.max(edge, under)) + "px";
}
function hidePeek() {
  clearTimeout(peekWait);
  if (!peekFor) return;
  peekFor = null;
  $("peek").hidePopover();
}
document.addEventListener("pointerover", (e) => {
  if (e.pointerType !== "mouse") return;
  const at = e.target.closest?.("[data-peek]");
  clearTimeout(peekWait);
  // A short wait keeps cards from flashing as the pointer crosses a table.
  if (at) peekWait = setTimeout(showPeek, peekFor ? 40 : 120, at);
  else if (peekFor && !e.target.closest?.("#peek")) peekWait = setTimeout(hidePeek, 120);
});
document.documentElement.addEventListener("pointerleave", hidePeek);
document.addEventListener("focusin", (e) => (e.target.matches(".cardname:focus-visible") ? showPeek(e.target) : hidePeek()));
document.addEventListener("click", (e) => {
  const at = e.target.closest?.(".cardname");
  if (at) showPeek(at);
  else hidePeek();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && peekFor) {
    e.preventDefault();
    return hidePeek();
  }
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (!step || !e.target.matches?.(".cardname")) return;
  const all = [...e.target.closest(LISTS).querySelectorAll(".cardname")],
    next = all[all.indexOf(e.target) + step];
  e.preventDefault();
  if (!next) return;
  e.target.tabIndex = -1;
  next.tabIndex = 0;
  next.focus();
});
document.addEventListener("scroll", (e) => e.target !== $("peek") && hidePeek(), true);

/* Tables ---------------------------------------------------------------- */

// cols: {label, html(row), sort?(row), cls?, asc?}. The first is the row header.
// foot is one more row, always last.
function table({ id, label, cols, rows, sort, foot, cls = "", max = Infinity }) {
  const s = sorts[id] || sort,
    c = s && cols[s.col];
  if (c?.sort) {
    const flip = s.asc ? 1 : -1;
    rows = [...rows].sort((a, b) => {
      const x = c.sort(a),
        y = c.sort(b);
      // Opponents nobody could name aren't one matchup, so they come last.
      const p = UNREAD.includes(a[0]),
        q = UNREAD.includes(b[0]);
      if (p !== q) return p - q;
      // Nothing recorded is not a zero, so it stays at the end either way.
      if (x === null || y === null) return (x === null) - (y === null);
      return flip * (typeof x === "string" ? x.localeCompare(y) : x - y);
    });
  }
  const help = (c, i) => {
    const name = words(c.label),
      key = c.help || (`${id}.${name}` in HELP ? `${id}.${name}` : name);
    return tip(key, name, `${id}-${i}`);
  };
  const line = (r) =>
    `<tr${r.open ? ' class="on"' : ""}>${cols
      .map((c, i) =>
        i
          ? `<td class="${c.cls || ""}"${c.tone ? heatStyle(c.tone(r)) : ""}>${c.html(r)}</td>`
          : `<th scope="row" class="${c.cls || ""}">${c.html(r)}</th>`,
      )
      .join("")}</tr>${r.below ? `<tr class="below"><td colspan="${cols.length}">${r.below}</td></tr>` : ""}`;
  return `<div class="scroll ${cls}"><table aria-label="${E(label)}"><thead><tr>${cols
    .map(
      (c, i) =>
        `<th scope="col" class="${c.cls || ""}"${
          s && i === s.col ? ` aria-sort="${s.asc ? "ascending" : "descending"}"` : ""
        }>${
          c.go
            ? `${c.go}<button class="sort-only" id="sort-${id}-${i}" data-act="sort" data-table="${id}" data-col="${i}" data-asc="${
                s && i === s.col ? !s.asc : !!c.asc
              }" aria-label="Sort by ${c.label}"></button>`
            : c.sort
            ? `<button id="sort-${id}-${i}" data-act="sort" data-table="${id}" data-col="${i}" data-asc="${
                s && i === s.col ? !s.asc : !!c.asc
              }">${c.label}</button>`
            : c.label
        }${c.cls?.includes("deckcol") ? "" : help(c, i)}</th>`,
    )
    .join("")}</tr></thead><tbody>${rows.slice(0, max).map(line).join("")}</tbody>${
    foot ? `<tfoot>${line(foot)}</tfoot>` : ""
  }</table></div>`;
}

function matchTable(id, rows, max) {
  const cols = [
    {
      label: "Opponent",
      asc: true,
      sort: (x) => x.arch,
      html: (x) =>
        // Already on this matchup, the name has nowhere else to go.
        pick.opp === x.arch && tab in DECK ? E(x.arch) : foeLink(x.arch, tab in DECK ? "" : x.deck),
    },
    {
      label: "Games",
      html: (x) =>
        `<button class="open" id="${id}-${x.id}" data-act="open" data-i="${x.i}" aria-label="Review match against ${E(x.arch)}, ${result(x)}">${strip(x.games)}</button>`,
    },
    { label: "Result", sort: (x) => +x.win, html: (x) => `<span class="${x.win ? "good" : "bad"}">${result(x)}</span>` },
    ...(tab === "all"
      ? [{ label: "Deck", asc: true, cls: "c-deck", sort: (x) => x.list, html: (x) => deckLink(x.list) + (x.kind === x.list ? "" : `, ${deckLink(x.kind, "archetype")}`) }]
      : []),
    ...(scope === "Personal"
      ? []
      : [
          {
            label: "Played by",
            asc: true,
            cls: "c-by",
            sort: (x) => x.author,
            html: (x) => E(x.author),
          },
        ]),
    {
      label: "Played",
      cls: "num c-date",
      sort: (x) => x.date,
      html: (x) => `<time datetime="${E(x.date)}">${when(x.date)}</time>`,
    },
  ];
  return table({
    id,
    label: "Matches",
    cls: "rows",
    cols: id === "recent" ? cols.map((c) => ({ ...c, sort: undefined })) : cols,
    rows,
    max,
    sort: id === "recent" ? undefined : { col: cols.length - 1, asc: false },
  });
}

/* Views ----------------------------------------------------------------- */

const views = { decks, archetypes: decks, matrix, all: matches, overview, matches, matchups, sideboard, early: earlyTurns, hands, list: deckList };

function render() {
  if (!state) return;
  // Redrawing replaces the focused control, so put focus back afterwards.
  const at = document.activeElement,
    id = at?.id,
    caret = at?.type === "search" ? at.selectionStart : null,
    label = (box) => box.firstElementChild.getAttribute("aria-label"),
    // Wide tables also keep their place when they are sorted or refreshed.
    places = Object.fromEntries([...$("view").querySelectorAll(".scroll")].map((b) => [label(b), [b.scrollLeft, b.scrollTop]]));
  const options = select(),
    fresh = !state.config.player && !state.rows.length;
  // A deck view with no deck, such as an old bookmark, has nothing to show.
  if (tab in DECK && pick.deck === ALL.deck) {
    tab = by + "s";
    history.replaceState(null, "", "#" + tab);
  }
  const inDeck = tab in DECK;
  document.title = (inDeck ? pick.deck + ", " : "") + TABS[tab] + " · PostBoard";
  $("nav").innerHTML = links(PAGES, inDeck ? by + "s" : tab);
  $("bar").innerHTML =
    inDeck || (fresh && tab === "decks")
      ? ""
      : `<h1>${E(TABS[tab])}${tab === "all" && pick.opp !== ALL.opp ? " against " + E(pick.opp) : ""}${(tab === "all" || tab === "matrix") && pool.length ? `<span>${count(pool)}</span>` : ""}</h1>${
          tab !== "settings" && state.rows.length ? filterBar(options) : ""
        }`;
  $("view").innerHTML =
    tab === "settings"
      ? settings()
      : fresh && tab === "decks"
        ? setup()
        : !state.rows.length
          ? waiting()
          : inDeck
            ? deckView(options)
            : pool.length
              ? views[tab]()
              : noMatch();
  if (format === UNKNOWN && pool.length && tab !== "settings")
    $("view").insertAdjacentHTML(
      inDeck ? "beforeend" : "afterbegin",
      '<p class="note">Arena\'s logs don\'t say which format these matches were, so they are kept out of every other format. Open a match to set it.</p>',
    );
  for (const b of $("view").querySelectorAll(".scroll")) [b.scrollLeft, b.scrollTop] = places[label(b)] || [0, 0];
  // On narrow windows tabs scroll sideways, so keep the current one in view.
  for (const strip of document.querySelectorAll("nav")) {
    const here = strip.querySelector("[aria-current]");
    if (here)
      strip.scrollLeft =
        here.offsetLeft - strip.offsetLeft - (strip.clientWidth - here.offsetWidth) / 2;
  }
  reach();
  span();
  stick();
  rove($("view"));
  if (peekFor && !peekFor.isConnected) hidePeek();
  if (tipFor && !tipFor.isConnected) hideTip();
  if (id && at !== document.body && !at.isConnected && $(id)) {
    $(id).focus({ preventScroll: true });
    if (caret !== null) $(id).setSelectionRange(caret, caret);
  }
}

const links = (tabs, now) =>
    Object.entries(tabs)
      .map(
        ([k, label]) =>
          `<a id="nav-${k}" href="#${k}"${k === now ? ' aria-current="page"' : ""}>${E(label)}</a>`,
      )
      .join(""),
  count = (a) => `${format === UNKNOWN ? plural(a.length, "match", "matches") : plural(a.length, `${format} match`, `${format} matches`)}, ${plural(games(a).length, "game")}`;

// A table wider than its window needs to be scrollable from the keyboard.
function reach() {
  for (const el of document.querySelectorAll(".scroll"))
    if (el.scrollWidth > el.clientWidth) el.tabIndex = 0;
    else el.removeAttribute("tabindex");
}
addEventListener("resize", reach);

// Says which of the matrix's decks are on screen, and pages sideways through the rest.
function span() {
  const box = document.querySelector(".matrix .scroll"),
    at = $("span");
  if (!at) return;
  const cols = box ? [...box.querySelectorAll("thead .deckcol")] : [],
    { left, right } = box ? box.getBoundingClientRect() : {},
    from = box && left + box.querySelector("thead th").offsetWidth,
    // A column counts once most of it can be seen.
    seen = cols.flatMap((c, i) => {
      const r = c.getBoundingClientRect();
      return Math.min(r.right, right) - Math.max(r.left, from) > r.width * 0.6 ? [i] : [];
    });
  at.hidden = !box || box.scrollWidth <= box.clientWidth + 1;
  if (at.hidden) return;
  const text = `${seen.length ? `${seen[0] + 1}${seen.length > 1 ? `–${seen.at(-1) + 1}` : ""} of ` : ""}${cols.length} ${across}s`;
  if ($("spanText").textContent !== text) $("spanText").textContent = text;
  $("spanBack").setAttribute("aria-disabled", box.scrollLeft < 2);
  $("spanOn").setAttribute("aria-disabled", box.scrollLeft + box.clientWidth > box.scrollWidth - 2);
}
document.addEventListener("scroll", (e) => e.target.matches?.(".matrix .scroll") && span(), true);
addEventListener("resize", span);

function filterBar({ decks, versions, opps }) {
  const field = (key, label, values, value) =>
    `<label class="filter"><span>${label}</span><select id="f-${key}" data-change="filter" data-key="${key}">${values
      .map((v) => {
        const [k, text] = Array.isArray(v) ? v : [v, v];
        return `<option value="${E(k)}"${k === value ? " selected" : ""}>${E(text)}</option>`;
      })
      .join("")}</select></label>`;
  const who =
      field("scope", "Show", Object.entries(SCOPES), scope) +
      (scope === "Shared"
        ? field(
            "author",
            "From",
            [
              ALL.author,
              ...distinct(state.rows.filter((x) => !x.local).map((x) => x.author)),
            ],
            pick.author,
          )
        : ""),
    against = field("opp", "Against", opps, pick.opp),
    clear = filtered() ? '<button class="text" data-act="clear">Clear filters</button>' : "";
  return `<div class="filters">${
    tab === "matrix"
      ? who + field("across", "Your", [["archetype", "Archetypes"], ["deck", "Decks"]], across)
      : tab === "decks" || tab === "archetypes"
      ? who + field("order", "Sort by", Object.entries(ORDERS).map(([k, o]) => [k, o.label]), order)
      : tab === "all"
        ? who + field("deck", "Deck", decks, pick.deck) + against + clear
        : (pick.version === ALL.version
            ? ""
            : field("version", "Only", versions.map((v) => [v, v === ALL.version ? v : "Version " + v.split(" ").at(-1)]), pick.version))
  }</div>`;
}

/* Decks ----------------------------------------------------------------- */

const COLORS = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green" },
  RARITY = ["common", "uncommon", "rare", "mythic"],
  land = (c) => !!info[c]?.type.split(" // ")[0].includes("Land"),
  art = (c) => (info[c]?.art ? `/art/${info[c].art}` : ""),
  ORDERS = {
    recent: { label: "Last played", by: (a) => Date.parse(newest(a).date) },
    most: { label: "Matches", by: (a) => a.length },
    // Ranked like sideboard plans, so one lucky match doesn't lead.
    best: { label: "Win rate", by: (a) => (wins(a) + 2) / (a.length + 4) },
  };

function ago(iso) {
  const s = (Date.now() - Date.parse(iso)) / 1000,
    f = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  for (const [unit, n] of [["month", 2629800], ["day", 86400], ["hour", 3600], ["minute", 60]])
    if (s >= n) return f.format(-Math.floor(s / n), unit);
  return "just now";
}

// How many of each color's cards a deck plays, in the game's order.
const deckColors = (x) =>
  Object.keys(COLORS)
    .map((k) => [
      k,
      Object.entries(x.main).reduce((n, [c, v]) => n + (info[c]?.colors.includes(k) ? v : 0), 0),
    ])
    .filter(([, n]) => n);

const colorBar = (x) =>
    `<span class="colors" aria-hidden="true">${deckColors(x)
      .map(([k, n]) => `<i style="flex:${n};background:var(--mana-${k})"></i>`)
      .join("")}</span>`,
  pip = (k) => `<i class="pip" style="background:var(--mana-${k})"><svg><use href="#i-${k}" /></svg></i>`,
  pips = (x) => {
    const has = deckColors(x).map(([k]) => k);
    return has.length
      ? `<span class="pips" role="img" aria-label="${has.map((k) => COLORS[k]).join(", ")}">${has.map(pip).join("")}</span>`
      : "";
  };

// A deck's signature cards: its rarest spells, most copies first.
const keyCards = (x) =>
  Object.entries(x.main)
    .filter(([c]) => art(c) && !land(c))
    .sort(
      ([a, n], [b, m]) =>
        RARITY.indexOf(info[b].rarity) * 2 + m - RARITY.indexOf(info[a].rarity) * 2 - n ||
        info[b].cmc - info[a].cmc,
    )
    .map(([c]) => c);

// Style for a win rate shown as a verdict. Too few games stay neutral.
const verdict = (a) =>
  a.length < THIN ? "" : rate(a) >= 0.55 ? " good" : rate(a) < 0.45 ? " bad" : "";

function decks() {
  return `${rows(groups(pool, (x) => x.deck))}${credit()}`;
}

// Decks or archetypes on shared columns, so they compare straight down the page.
function rows(list, kind = by) {
  return `<div class="legend-row"><span>Recent matches${tip("Recent matches")}</span><span class="ends">${KEY1}<span>${KEY2}${tip("Game 1 to postboard")}</span></span><span>Match wins${tip("Match wins")}</span></div>
  <ul class="decks">${[...list]
    .sort((a, b) => ORDERS[order].by(b[1]) - ORDERS[order].by(a[1]))
    .map(([name, a], i) => {
      const x = newest(a),
        gs = games(a),
        cover = keyCards(x)[0];
      return `<li>
        <span class="cover">${cover ? `<img src="${art(cover)}" alt="" />` : ""}</span>
        <div class="who"><h2><button class="open" id="deck-${i}" data-act="deck" data-by="${kind}" data-deck="${E(name)}">${E(name)}</button></h2>
          <p>${pips(x)}${kind === "archetype" ? made(a, name) : x.kind === name ? "" : `<span>${deckLink(x.kind, "archetype")}</span>`}<span>Played ${ago(x.date)}</span></p></div>
        ${form(a, 20)}
        <div class="trend">${shift(game1(gs), postboard(gs))}<span class="ends"><span>${pct(game1(gs))}</span><span>${pct(postboard(gs))}</span></span></div>
        <p class="verdict"><b class="${verdict(a)}">${pct(a)}</b><span>${rec(a)}</span></p></li>`;
    })
    .join("")}</ul>`;
}
// How many decks an archetype combines, or which one.
const made = (a, name) => {
  const lists = distinct(a.map((x) => x.list));
  return lists[0] === name && lists.length === 1
    ? ""
    : `<span>${lists.length > 1 ? lists.length + " decks" : deckLink(lists[0])}</span>`;
};
// Wins stand above the line and losses hang below it, oldest first.
const form = (a, n) => {
  const last = a.slice(0, n).reverse();
  return `<div class="form" role="img" aria-label="Last ${last.length} matches, oldest first: ${wins(last)} won, ${last.length - wins(last)} lost">${last
    .map((x) => `<i${x.win ? ' class="won"' : ""}></i>`)
    .join("")}</div>`;
};
const form30 = (a) =>
  `Last ${plural(a.length, "match", "matches")}: <b class="good">${wins(a)} won</b>, <b class="bad">${a.length - wins(a)} lost</b>. Newest on the right.`;
const credit = () =>
  Object.values(info).some((c) => c?.art)
    ? '<p class="note">Card art and details come from <a href="https://scryfall.com" target="_blank" rel="noreferrer">Scryfall</a>. Art belongs to Wizards of the Coast and its artists.</p>'
    : "";

function cost(c) {
  const parts = info[c]?.cost.match(/[^{}]+/g) || [];
  return parts.length
    ? `<span class="cost" role="img" aria-label="Costs ${E(parts.join(" "))}">${parts
        .map((p) => {
          const k = p.split("/").filter((q) => q in COLORS);
          return k.length === 1 && p.length === 1
            ? pip(p)
            : k.length
              ? `<i class="pip" style="background:linear-gradient(135deg,var(--mana-${k[0]}) 50%,var(--mana-${k[1] || "C"}) 50%)"></i>`
              : `<i class="pip">${E(p)}</i>`;
        })
        .join("")}</span>`
    : "";
}

const inCurve = (d) =>
    Object.entries(d).sort(
      ([a], [b]) =>
        land(a) - land(b) || (info[a]?.cmc ?? 99) - (info[b]?.cmc ?? 99) || a.localeCompare(b),
    ),
  size = (d) => Object.values(d).reduce((n, v) => n + v, 0),
  // This deck's matches before any opponent filter.
  deckRows = () => choose(state.rows, scope, pick.author).filter((x) => x.deck === pick.deck);

// The matchup is part of the page's title, so it's always clear who you're looking at.
const versus = (opps) =>
    `<div class="against"><span>against</span><label class="filter"><span class="sr">Opponent</span><select id="f-opp" data-change="filter" data-key="opp">${opps
      .map((o) => `<option value="${E(o)}"${o === pick.opp ? " selected" : ""}>${o === ALL.opp ? "all opponents" : E(o)}</option>`)
      .join("")}</select></label>${pick.opp === ALL.opp ? "" : '<button class="text" data-act="clear">Show all opponents</button>'}</div>`,
  // How many games each of an opponent's cards turned up in.
  showed = (a) => {
    const n = {};
    for (const g of games(a)) for (const c of new Set(g.seen)) n[c] = (n[c] || 0) + 1;
    return n;
  };
// The tabs stay in reach while scrolling, and then name the matchup themselves.
const stick = () => {
  const bar = document.querySelector(".local");
  bar?.classList.toggle("stuck", bar.getBoundingClientRect().top <= 0);
};
addEventListener("scroll", stick, { passive: true });
function deckView(options) {
  const mine = deckRows(),
    x = newest(mine),
    foe = EVERYONE.includes(tab) || pick.opp === ALL.opp ? "" : pick.opp,
    // Against one opponent, their most telling card stands beside yours.
    pictures = [keyCards(x)[0], foe && keyCards({ main: showed(pool) })[0]].filter(Boolean);
  return `<header class="banner${foe ? " facing" : ""}">${pictures.length ? `<div class="art">${pictures.map((c) => `<img src="${art(c)}" alt="" />`).join("")}</div>` : ""}
      <a class="back" href="#${by}s">${icon("prev")}${TABS[by + "s"]}</a>
      <div class="versus"><h1>${E(x.deck)}<span class="sr">${foe ? ` against ${E(foe)}` : ""}</span></h1>
        ${EVERYONE.includes(tab) ? "" : versus(options.opps)}</div>
      <p>${pips(x)}${by === "archetype" ? made(mine, x.kind) : ""}<span>${
        foe ? `${count(pool)} in this matchup, out of ${plural(mine.length, "match", "matches")}` : `${count(mine)}, last played ${ago(x.date)}`
      }</span></p>
      ${
        by === "deck"
          ? `<div class="kin">${x.kind === x.list ? "<span>No archetype matched</span>" : `<button class="text" data-act="deck" data-by="archetype" data-deck="${E(x.kind)}">All ${E(x.kind)} results</button>`}
            <button class="text" id="archetype" data-act="archetype" data-i="${x.i}">Change archetype</button></div>`
          : ""
      }</header>
    <div class="local"><nav aria-label="${E(x.deck)}">${links(by === "archetype" ? { ...DECK, list: "Decks" } : DECK, tab)}</nav>${
      foe ? `<p class="stuck-note">Against <b>${E(foe)}</b><button class="text" data-act="clear">Show all opponents</button></p>` : ""
    }${tab === "list" || pick.version === ALL.version ? "" : filterBar(options)}</div>
    ${tab === "list" ? deckList() : pool.length ? views[tab]() : noMatch()}`;
}

// The list as written on paper: grouped by what the cards are, sideboard last.
const KINDS = [
  ["Creatures", /Creature/],
  ["Planeswalkers", /Planeswalker/],
  ["Instants and sorceries", /Instant|Sorcery/],
  ["Artifacts", /Artifact/],
  ["Enchantments", /Enchantment/],
  ["Other", /./],
];
function byKind(d) {
  const kind = (c) => {
      const type = (info[c]?.type || "").split(" // ")[0];
      return !type ? "Cards" : type.includes("Land") ? "Lands" : KINDS.find(([, t]) => t.test(type))[0];
    },
    order = [...KINDS.map(([k]) => k), "Cards", "Lands"];
  return groups(inCurve(d), ([c]) => kind(c)).sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
}
const sheet = (title, rows) =>
  `<section><h3>${title} <span class="quiet">${rows.reduce((n, [, v]) => n + v, 0)}</span></h3><ul>${rows
    .map(([c, n]) => `<li><b>${n}</b><span>${cardName(c)}</span>${cost(c)}</li>`)
    .join("")}</ul></section>`;

// Cards gained and lost since the version before.
function changed(x, before) {
  const diff = (a, b) =>
      Object.fromEntries(
        Object.entries(a)
          .map(([c, n]) => [c, n - (b[c] || 0)])
          .filter(([, n]) => n > 0),
      ),
    line = (label, k) => {
      const added = diff(x[k], before[k]),
        gone = diff(before[k], x[k]);
      return size(added) + size(gone)
        ? `<p><span class="quiet">${label}:</span> ${[
            size(added) && "added " + inline(added),
            size(gone) && "removed " + inline(gone),
          ]
            .filter(Boolean)
            .join("; ")}</p>`
        : "";
    };
  return line("Main deck", "main") + line("Sideboard", "side");
}

function deckList() {
  const mine = deckRows();
  if (by === "archetype")
    return `<p class="quiet lead-in">This page combines these decks. Open one to see its own results and list.</p>
    ${rows(groups(mine, (x) => x.list), "deck")}${credit()}`;
  const versions = groups(mine, (x) => x.ver).sort((a, b) => b[1][0].v - a[1][0].v),
    one = pick.version !== ALL.version,
    x = newest(one ? mine.filter((y) => y.ver === pick.version) : mine);
  return `<div class="paper"><div class="head"><h2>${
      one ? "Version " + x.v : versions.length > 1 ? "Latest list" : "Main deck and sideboard"
    }</h2><button data-act="copyDeck" data-i="${x.i}">Copy deck for Arena</button></div>
    <div class="sheet"><div class="main">${byKind(x.main)
      .map(([k, rows]) => sheet(k, rows))
      .join("")}</div>
      <div class="side-list">${Object.keys(x.side).length ? sheet("Sideboard", inCurve(x.side)) : ""}</div></div></div>
    ${
      versions.length > 1
        ? `<div class="block"><h2>Versions</h2>
      <p class="quiet">Results combine every version unless you pick one here.</p>
      <ol class="versions">${versions
        .map(([key, a], i) => {
          const on = pick.version === key;
          return `<li><div><h3>Version ${a[0].v}</h3><span class="quiet">From ${day(a.at(-1).date)}</span></div>
          <div>${versions[i + 1] ? changed(a[0], versions[i + 1][1][0]) : '<p class="quiet">First recorded list</p>'}</div>
          <p>${rateHtml(a)}</p>
          <button id="v-${a[0].v}" data-act="version" data-v="${E(key)}" aria-pressed="${on}">${on ? "Show all versions" : "Show only this"}</button></li>`;
        })
        .join("")}</ol></div>`
        : ""
    }${credit()}`;
}

function setup() {
  return `<div class="setup">
    <h1>Set up PostBoard</h1>
    <p class="quiet">Your matches stay on this computer unless you share them.</p>
    <form data-submit="configure">
      <ol class="steps">
        <li><h2>Turn on detailed logs</h2>
          <p>In Arena, open Options, then Account, and turn on Detailed Logs (Plugin Support).</p></li>
        <li class="stack"><h2>Enter your Arena name</h2>
          <label class="field"><span>Display name</span>
            <input id="player" required maxlength="200" autocomplete="off" spellcheck="false" />
            <small>Leave off the number after #.</small></label>
          ${
            state.detected
              ? `<details><summary>Arena folder found. Check or change it</summary>${folderField(state.detected)}</details>`
              : folderField("")
          }
          <p id="configError" class="problem" role="alert"></p>
          <button class="primary">Start tracking</button></li>
      </ol>
    </form>
    <p class="note">Only looking at a friend's matches? <a href="#settings">Import their file</a>.</p>
  </div>`;
}
const folderField = (value) => `<label class="field"><span>Arena folder</span>
  <input id="folder" autocomplete="off" spellcheck="false" value="${E(value)}" placeholder="C:\\Program Files\\Wizards of the Coast\\MTGA" />
  <small>The folder that holds MTGA.exe. On Steam, use Manage, then Browse local files.</small></label>`;

const waiting = () =>
    state.config.player
      ? `<div class="empty"><h2>Waiting for your first match</h2>
      <p>Finish a match as ${E(state.config.player)} with Detailed Logs on. PostBoard checks every 30 seconds.</p>
      <p class="quiet">You can close this tab and keep playing. Open PostBoard from the Start menu to come back.</p></div>`
      : `<div class="empty"><h2>No matches yet</h2>
      <p><a href="#decks">Set up tracking</a> to record your own, or <a href="#settings">import a friend's file</a>.</p></div>`,
  noMatch = () =>
    scope === "Shared" && !state.rows.some((x) => !x.local)
      ? `<div class="empty"><h2>No matches from friends yet</h2>
        <p>Import a file they exported from their own PostBoard.</p>
        <div class="actions"><a href="#settings">Import a file</a><button class="text" data-act="clear">Back to my matches</button></div></div>`
      : `<div class="empty"><h2>No matches fit these filters</h2>
        <button data-act="clear">Clear filters</button></div>`;

function headline(g1, post) {
  if (!post.length) return "No postboard games yet";
  if (!g1.length) return `You win ${pct(post)} after sideboarding`;
  const d = Math.round(100 * rate(post)) - Math.round(100 * rate(g1)),
    who = scope === "Personal" ? "You win" : "Win rate is";
  return d
    ? `${who} ${pct(post)} after sideboarding, ${plural(Math.abs(d), "point")} ${d > 0 ? "above" : "below"} game 1`
    : `${who} ${pct(post)} after sideboarding, the same as game 1`;
}

function overview() {
  const gs = games(pool),
    g1 = game1(gs),
    post = postboard(gs),
    foe = pick.opp === ALL.opp ? "" : pick.opp,
    cell = (a) => `<td class="num">${rateHtml(a)}</td>`,
    row = (name, a, marks) =>
      `<tr><th scope="row">${name}</th><td>${marks}</td>${cell(a)}${cell(onPlay(a))}${cell(onDraw(a))}</tr>`,
    of = ([, a]) => games(a);
  return `<div class="lead">
      <div>${titled("Match win rate", "Match win rate")}
        <b class="figure${verdict(pool)}">${pct(pool)}</b>
        <span>${rec(pool)} in ${plural(pool.length, "match", "matches")}</span>
        ${form(pool, 30)}
        <span class="small quiet">${form30(pool.slice(0, 30))}</span>
      </div>
      <div class="phases"><h2>${headline(g1, post)}</h2>
        <div class="scroll"><table aria-label="Game win rate by phase and seat">
          <thead><tr><th scope="col">Games${tip("phases.Games", "Games")}</th><th scope="col">${shiftCol().label}${tip("Game 1 to postboard", undefined, "phases-shift")}</th>
            ${["All", "On the play", "On the draw"].map((k) => `<th scope="col" class="num">${k}${tip(k, k, "phases-" + k)}</th>`).join("")}</tr></thead>
          <tbody>${row(KEY1, g1, shift(g1, []))}${row(KEY2, post, shift([], post))}${row("All games", gs, "")}</tbody>
        </table></div>
      </div>
    </div>
    ${
      foe
        ? (post.length && !UNREAD.includes(foe)
            ? planPanel(planFor(foe, postboard(games(build))), rankPlans(post).top, '<p><a href="#sideboard">Compare your plans</a></p>')
            : "") + (UNREAD.includes(foe) ? "" : theirPlays(foe)) + `<div class="block"><h2>Matches</h2>${matchTable("recent", pool)}</div>`
        : `<div class="block"><div class="head"><h2>Most played matchups</h2><a href="#matchups">All matchups</a></div>${table({
      id: "top",
      label: "Most played matchups",
      rows: groups(pool.filter((x) => !UNREAD.includes(x.arch)), (x) => x.arch).slice(0, 5),
      cols: [
        { label: "Opponent", html: ([k]) => foeLink(k) },
        { ...matchCount, sort: undefined },
        { ...rateCol("Match wins", ([, a]) => a), sort: undefined },
        shiftCol(of),
        { ...rateCol(KEY1, (r) => game1(of(r))), sort: undefined },
        { ...rateCol(KEY2, (r) => postboard(of(r))), sort: undefined },
      ],
    })}</div>
    <div class="block"><div class="head"><h2>Recent matches</h2><a href="#matches">All matches</a></div>${matchTable("recent", pool.slice(0, 5))}</div>`
    }`;
}
const matchCount = {
  label: "Matches",
  cls: "num",
  sort: ([, a]) => a.length,
  html: ([, a]) => a.length.toLocaleString(),
};

function matches() {
  return (
    matchTable("matches", pool, limit) +
    (pool.length > limit
      ? `<p class="note">Showing ${limit} of ${pool.length}. <button id="more" class="text" data-act="more">Show ${Math.min(PAGE, pool.length - limit)} more</button></p>`
      : "")
  );
}


// What the full matrix can count. Each takes matches and returns results to tally.
const MEASURES = {
  match: ["Match wins", (a) => a],
  game1: ["Game 1", (a) => game1(games(a))],
  post: ["Postboard", (a) => postboard(games(a))],
  play: ["On the play", (a) => onPlay(games(a))],
  draw: ["On the draw", (a) => onDraw(games(a))],
};
const EVERY = "All opponents",
  // A heat cell that opens what is behind it.
  dig = (a, matches, act, data, label) =>
    matches.length
      ? `<button class="open" data-act="${act}" ${data} aria-label="${E(`${label}, ${a.length ? `${pct(a)}, ${rec(a)}` : "no games"}`)}">${heatHtml(a)}</button>`
      : heatHtml(a);

// Finds opponents by any part of their name, so "dimir" adds up every Dimir deck.
const matching = (name) =>
    search.toLocaleLowerCase().split(/\s+/).every((w) => name.toLocaleLowerCase().includes(w)),
  findFoe = () =>
    `<label class="filter find"><span>Find</span><input id="search" type="search" data-input="search" value="${E(search)}" placeholder="Opponent" aria-label="Find an opponent" autocomplete="off" /></label>`,
  noFoe = () => `<p class="empty">No opponent matches “${E(search)}”.</p>`,
  // The total row adds up only the opponents listed.
  totalName = (n) => (search.trim() ? plural(n, "matching opponent") : EVERY);

function matrix() {
  const [name, of] = MEASURES[measure],
    found = pool.filter((x) => matching(x.arch)),
    foes = groups(found, (x) => x.arch),
    decks = groups(found, (x) => x.deck),
    seat = (r, deck) => r[1].filter((x) => x.deck === deck);
  return `<div class="tools"><div class="asked"><div class="segmented" role="group" aria-label="Show">${Object.entries(MEASURES)
    .map(
      ([k, [label]]) =>
        `<button id="measure-${k}" data-act="measure" data-measure="${k}" aria-pressed="${measure === k}">${label}</button>`,
    )
    .join("")}</div>${tip("measure." + measure, name, "measure")}</div><div class="asked across"><div id="span" class="span" role="group" aria-label="Move across the matrix" hidden><span id="spanText"></span>${[["Back", "prev", "Earlier"], ["On", "next", "More"]]
    .map(([k, icon, word]) => `<button class="icon" id="span${k}" data-act="across" data-way="${k === "On" ? 1 : -1}" aria-label="${word} ${across}s" title="${word} ${across}s"><svg aria-hidden="true"><use href="#i-${icon}" /></svg></button>`)
    .join("")}</div>${findFoe()}</div></div>
  <div class="matrix">${!foes.length ? noFoe() : table({
    id: "matrix",
    label: name + " by opponent and deck",
    cls: "grid",
    rows: foes,
    foot: [EVERY, found],
    sort: { col: 1, asc: false },
    cols: [
      { label: "Opponent", asc: true, sort: ([k]) => k, html: ([k]) => (k === EVERY ? totalName(foes.length) : anyLink(k)) },
      matchCount,
      ...(decks.length > 1
        ? [
            {
              label: across === "deck" ? "All decks" : "All archetypes",
              cls: "heat",
              sort: (r) => rate(of(r[1])),
              tone: (r) => of(r[1]),
              html: (r) =>
                r[0] === EVERY
                  ? heatHtml(of(r[1]))
                  : dig(of(r[1]), r[1], "digAll", `data-opp="${E(r[0])}"`, `Everything against ${r[0]}`),
            },
          ]
        : []),
      ...decks.map(([deck], i) => ({
        label: E(deck),
        go: deckLink(deck, across),
        cls: "heat deckcol" + (i || decks.length === 1 ? "" : " split"),
        sort: (r) => rate(of(seat(r, deck))),
        tone: (r) => of(seat(r, deck)),
        html: (r) =>
          dig(
            of(seat(r, deck)),
            seat(r, deck),
            "dig",
            `data-deck="${E(deck)}" data-opp="${E(r[0])}"`,
            `${deck} against ${r[0]}`,
          ),
      })),
    ],
  })}</div>
  <p class="note">Your ${across === "deck" ? "decks" : "archetypes"} run across and your opponents' run down. Pick a cell to see that matchup. ${TINT}</p>`;
}
const TINT =
  "Green is above even and red is below. The color gets stronger with more games, so a 1–0 stays pale.";

function matchups() {
  const of = ([, a]) => games(a),
    found = pool.filter((x) => matching(x.arch)),
    rows = groups(found, (x) => x.arch),
    heat = (label, get, more = {}) => ({
      label,
      cls: "heat",
      sort: (r) => rate(get(r)),
      tone: (r) => get(r),
      html: (r) =>
        r[0] === EVERY
          ? heatHtml(get(r))
          : dig(get(r), r[1], "against", `data-opp="${E(r[0])}"`, `Against ${r[0]}`),
      ...more,
    });
  return `<div class="finder">${findFoe()}</div>${!rows.length ? noFoe() : table({
    id: "matchups",
    label: "Win rates by opponent",
    cls: "grid",
    rows,
    foot: [EVERY, found],
    sort: { col: 1, asc: false },
    cols: [
      {
        label: "Opponent",
        asc: true,
        sort: ([k]) => k,
        html: (r) =>
          r[0] === EVERY
            ? totalName(rows.length)
            : `<button class="text" data-act="against" data-opp="${E(r[0])}" title="Show this matchup">${E(r[0])}</button>`,
      },
      matchCount,
      heat("Match wins", ([, a]) => a),
      heat(KEY1, (r) => game1(of(r)), { cls: "heat split" }),
      heat("Play", (r) => onPlay(game1(of(r)))),
      heat("Draw", (r) => onDraw(game1(of(r)))),
      heat(KEY2, (r) => postboard(of(r)), { cls: "heat split" }),
      heat("Play", (r) => onPlay(postboard(of(r)))),
      heat("Draw", (r) => onDraw(postboard(of(r)))),
    ],
  })}
  <p class="note">Pick a cell to see that matchup. ${TINT}</p>
  <div class="block"><div class="head"><h2>How opponents are named</h2>${format === "Standard" ? metaButton() : ""}</div>
    ${
      format === "Standard"
        ? `<p id="metaStatus" class="quiet" role="status">${E(metaStatus(state.meta))}</p>`
        : `<p class="quiet">Only Standard opponents are named for you. ${format === UNKNOWN ? "These" : `${E(format)} opponents`} stay Pending until you name them.</p>`
    }
    <p class="note">Pending means not compared yet. Unknown means too few cards were seen. Ambiguous means more than one deck fits. You can name any of them in a match review.</p></div>`;
}

const entries = (d) => Object.entries(d).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])),
  inline = (d) => entries(d).map(([k, v]) => `${v} ${cardName(k)}`).join(", ") || "Nothing",
  swapList = (title, d) =>
    `<div><h3>${title}</h3><ul>${
      entries(d)
        .map(([k, v]) => `<li><b>${v}</b><span>${cardName(k)}</span></li>`)
        .join("") || '<li class="quiet">Nothing</li>'
    }</ul></div>`,
  swap = (g) =>
    `<div class="swap">${swapList("Bring in", g.boardin)}${swapList("Take out", g.boardout)}</div>`;

// The exact swaps tried in these postboard games, most promising first.
function rankPlans(list) {
  const plans = groups(list, (g) =>
    JSON.stringify([g.boardin, g.boardout].map((z) => Object.entries(z).sort())),
  ).map(([, b]) => ({
    g: b[0],
    b,
    n: distinct(b.map((g) => g.x.id)).length,
    score: (wins(b) + 2) / (b.length + 4),
  }));
  plans.sort((a, b) => b.score - a.score);
  const best = plans.find((p) => p.n >= 3),
    top = best || plans[0];
  return { best, top, rest: plans.filter((p) => p !== top) };
}
/* A plan suggested by the data. It starts from the usual plan against this opponent and
   changes it only on strong evidence from this matchup. Weaker evidence from every
   matchup is offered as an idea to test, never applied. */
const TRADES = 3;
const chance = (z) => {
  // The normal curve's area up to z (Abramowitz and Stegun 26.2.17).
  const t = 1 / (1 + 0.2316419 * Math.abs(z)),
    tail =
      (Math.exp((-z * z) / 2) / Math.sqrt(2 * Math.PI)) *
      t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  return z > 0 ? 1 - tail : tail;
};
function suggest(foe, post) {
  const { main, side } = newest(pool),
    inMatch = post.filter((g) => g.x.arch === foe),
    fits = (part, of) => Object.entries(part).every(([c, n]) => (of[c] || 0) >= n),
    apart = (a, b) =>
      ["boardin", "boardout"].reduce(
        (n, k) => distinct([...Object.keys(a[k]), ...Object.keys(b[k])]).reduce((m, c) => m + Math.abs((a[k][c] || 0) - (b[k][c] || 0)), n),
        0,
      );
  // The usual plan is the one closest to all the others. Ties go to the latest.
  let usual = null,
    least = Infinity;
  for (const g of inMatch) {
    if (!fits(g.boardin, side) || !fits(g.boardout, main)) continue;
    const far = inMatch.reduce((n, h) => n + apart(g, h), 0);
    if (far < least) [usual, least] = [g, far];
  }

  // What drawing a card by turn 5 changes. Every matchup sets a starting point worth 25
  // games, and this matchup's own games move it from there.
  const K = 25,
    r = rate(post),
    seen = post
      .filter((g) => earlyOf(g)?.turns[0] >= 5 && g.kept.length)
      .map((g) => ({
        g,
        here: g.x.arch === foe,
        had: new Set([...g.kept, ...earlyOf(g).drew.filter(([k]) => k <= 5).map((d) => d[1])]),
        has: (c) => (g.x.main[c] || 0) - (g.boardout[c] || 0) + (g.boardin[c] || 0) > 0,
      })),
    lean = (a, m) => {
      const x = wins(a) + K * m,
        y = a.length - wins(a) + K * (1 - m),
        p = x / (x + y);
      return [p, (p * (1 - p)) / (x + y + 1)];
    },
    inside = (v) => Math.min(0.95, Math.max(0.05, v)),
    centre = lean(inMatch, r)[0],
    memo = new Map(),
    effect = (c) => {
      if (memo.has(c)) return memo.get(c);
      const pick4 = (here, had) => seen.filter((s) => s.here === here && s.has(c) && s.had.has(c) === had).map((s) => s.g),
        [od, on, md, mn] = [pick4(false, true), pick4(false, false), pick4(true, true), pick4(true, false)],
        [p1, v1] = lean(od, r),
        [p2, v2] = lean(on, r),
        d = p1 - p2,
        [q1, u1] = lean(md, inside(centre + d / 2)),
        [q2, u2] = lean(mn, inside(centre - d / 2)),
        f1 = K / (K + md.length),
        f2 = K / (K + mn.length),
        e = {
          by: q1 - q2,
          // Doubt about the starting point carries through.
          var: u1 + u2 + ((v1 + v2) / 4) * (f1 * f1 + f2 * f2 + 2 * f1 * f2),
          drew: [...od, ...md],
          not: [...on, ...mn],
          level:
            Math.min(md.length, mn.length) >= NEED ? "matchup" : Math.min(od.length + md.length, on.length + mn.length) >= NEED ? "all" : "early",
        };
      e.helps = chance(e.by / Math.sqrt(e.var));
      memo.set(c, e);
      return e;
    },
    movable = (c) => info[c] && !isLand(c),
    trades = (bar, ok) => {
      const deck = new Map(Object.entries(main)),
        bench = new Map(Object.entries(side)),
        move = (from, to, c, n = 1) => {
          from.set(c, from.get(c) - n);
          to.set(c, (to.get(c) || 0) + n);
        },
        made = [];
      for (const [c, n] of Object.entries(usual.boardin)) move(bench, deck, c, n);
      for (const [c, n] of Object.entries(usual.boardout)) move(deck, bench, c, n);
      while (made.length < TRADES) {
        let best = null;
        for (const [i, a] of bench)
          for (const [o, b] of deck) {
            if (!a || !b || i === o || !movable(i) || !movable(o) || !ok(effect(i)) || !ok(effect(o))) continue;
            if (made.some((t) => o === t.i || i === t.o)) continue;
            const x = effect(i),
              y = effect(o),
              sure = chance((x.by - y.by) / Math.sqrt(x.var + y.var));
            if (sure >= bar && (!best || sure > best.sure)) best = { i, o, sure };
          }
        if (!best) break;
        made.push(best);
        move(bench, deck, best.i);
        move(deck, bench, best.o);
      }
      return { made, deck };
    },
    total = (part, f) => Object.entries(part).reduce((m, [c, n]) => m + f(n, effect(c)), 0),
    // How likely a plan's cards coming in do more than its cards going out.
    sureOf = ({ boardin, boardout }) => {
      const doubt = total(boardin, (n, e) => n * n * e.var) + total(boardout, (n, e) => n * n * e.var);
      return doubt ? chance((total(boardin, (n, e) => n * e.by) - total(boardout, (n, e) => n * e.by)) / Math.sqrt(doubt)) : null;
    };
  if (!usual) return { g: null, made: [], ideas: [], effect, sureOf };
  const { made, deck } = trades(0.9, (e) => e.level === "matchup"),
    boardin = {},
    boardout = {};
  for (const c of distinct([...deck.keys(), ...Object.keys(main)])) {
    const n = (deck.get(c) || 0) - (main[c] || 0);
    if (n > 0) boardin[c] = n;
    if (n < 0) boardout[c] = -n;
  }
  // Undoing something you did every time isn't an idea, it's an argument.
  const settled = (t) => inMatch.length >= 2 && (inMatch.every((g) => g.boardout[t.i]) || inMatch.every((g) => g.boardin[t.o]));
  return {
    g: { boardin, boardout },
    made,
    ideas: trades(0.8, (e) => e.level !== "early").made.filter((t) => !settled(t) && !made.some((m) => m.i === t.i && m.o === t.o)),
    effect,
    sureOf,
  };
}
const surePct = (p) => Math.min(99, Math.max(1, Math.round(100 * p))) + "%",
  trade = (t) => `1 more ${cardName(t.i)}, 1 fewer ${cardName(t.o)}`;

/* The plan to follow against one opponent: what goes in, what comes out, and how sure
   the games are about each swap. One scale for both lists, where higher is better. */
const seated = (a) => a.filter((g) => seat === "Either" || g.play === (seat === "Play")),
  // Learned from every matchup, even when the page shows one.
  planFor = (foe, gs) => early && suggest(foe, gs);
// One plan in full. The suggested plan and every plan tried are shown this way.
function planLists(g, data, key) {
  const { boardin, boardout } = g,
    lines = (title, part, coming) => {
      const list = entries(part);
      return `<div><h3><span>${title}</span>${list.length ? `<span>Right call${tip("right", "Right call", `right-${key}-${title}`)}</span>` : ""}</h3><ul>${
        list
          .map(([c, n]) => {
            const e = !isLand(c) && data.effect(c),
              p = e && (coming ? e.helps : 1 - e.helps);
            return `<li><b>${n}</b><span>${cardName(c)}</span>${
              e
                ? `<span class="odds${e.level === "early" ? " thin" : p >= 0.8 ? " good" : p <= 0.2 ? " bad" : ""}"><i aria-hidden="true"><i style="width:${100 * p}%"></i></i>${surePct(p)}${e.level === "early" ? '<span class="sr">, too few games to trust</span>' : ""}</span>`
                : ""
            }</li>`;
          })
          .join("") || '<li class="quiet">Nothing</li>'
      }</ul></div>`;
    },
    thin = [...Object.keys(boardin), ...Object.keys(boardout)].some((c) => !isLand(c) && data.effect(c).level === "early");
  return `<div class="swap">${lines("Bring in", boardin, true)}${lines("Take out", boardout, false)}</div>
    ${thin ? `<p class="quiet small">Faded numbers come from fewer than ${NEED} games with the card or without it.</p>` : ""}`;
}
const sureHtml = (g, data) => {
  const p = data.sureOf(g);
  return p === null ? "" : `<p class="sure"><b>${surePct(p)} sure</b><span>the cards going in beat the ones coming out</span></p>`;
};
function planPanel(data, top, foot = "") {
  loadEarly();
  if (!early) return earlyWait();
  const g = data.g || top.g,
    swaps = (list) => list.map((t) => `${trade(t)} (${surePct(t.sure)} sure)`).join("; ");
  return `<section class="plan"><div class="head"><div>${titled(data.g ? "Suggested plan" : "Your best plan so far", data.g ? "suggested" : "plan")}
      <p class="quiet">${
        !data.g
          ? `None of your plans here fits your current list, so this is the one that went best: ${rec(top.b)} in ${plural(top.n, "match", "matches")}.`
          : data.made.length
            ? `Your usual plan, changed where your games support it: ${swaps(data.made)}.`
            : "Your usual plan. Your games don't support changing it yet."
      }</p></div>${sureHtml(g, data)}</div>
    ${planLists(g, data, "main")}
    ${data.ideas.length ? `<p class="idea"><b>${data.ideas.length > 1 ? "Ideas" : "Idea"} to test:</b> ${swaps(data.ideas)}. Based on all your matchups.</p>` : ""}${foot}</section>`;
}

// Every plan tried, told as how its deck differed from the one above.
const PLANS = 5;
function otherPlans(data, top, rest) {
  if (!early) return "";
  const lead = data.g || top.g,
    all = [top, ...rest],
    shown = by3.plans === "all" ? all : all.slice(0, PLANS),
    net = (g, c) => (g.boardin[c] || 0) - (g.boardout[c] || 0),
    differs = (p, way) =>
      distinct([p.g, lead].flatMap((g) => [...Object.keys(g.boardin), ...Object.keys(g.boardout)]))
        .map((c) => [c, way * (net(p.g, c) - net(lead, c))])
        .filter(([, n]) => n > 0)
        .map(([c, n]) => `<span class="line">${n} ${cardName(c)}</span>`)
        .join(""),
    rows = shown.map((p, i) => {
      // Named by its swaps, so it stays open when new matches reorder the list.
      const key = JSON.stringify([p.g.boardin, p.g.boardout].map((d) => Object.entries(d).sort())),
        open = by3.plan === key;
      return {
        p, i, key, open,
        more: differs(p, 1),
        fewer: differs(p, -1),
        below: open && `<div class="plan"><div class="head"><p>${i ? `Plan ${i + 1}` : "Best so far"}: ${rec(p.b)} in ${plural(p.n, "match", "matches")}</p>${sureHtml(p.g, data)}</div>${planLists(p.g, data, "tried")}</div>`,
      };
    });
  return `<section class="block">${titled("Plans you've tried", "plan")}
    <p class="quiet">Best first, and how each differed from the ${data.g ? "suggested plan" : "plan above"}. Pick one to see it in full.</p>
    ${table({
      id: "plans",
      label: "Plans you've tried",
      cls: "folds",
      rows,
      cols: [
        { label: "Plan", html: ({ i, key, open }) =>
            `<button class="fold" id="tried-${i}" data-act="early" data-key="plan" data-v="${open ? "" : E(key)}" aria-expanded="${open}">${i ? `Plan ${i + 1}` : "Best so far"}</button>` },
        { label: "Wins", cls: "num", html: ({ p }) => rateHtml(p.b) },
        { label: "Matches", cls: "num", html: ({ p }) => p.n },
        { label: "Played more", cls: "split", html: (r) => r.more || `<span class="quiet">${r.fewer ? "Nothing" : "Same plan"}</span>` },
        { label: "Played fewer", html: (r) => r.fewer || (r.more ? '<span class="quiet">Nothing</span>' : "") },
      ],
    })}
    ${all.length > PLANS ? `<p class="note"><button id="e-plans" class="text" data-act="early" data-key="plans" data-v="${by3.plans === "all" ? "" : "all"}">${by3.plans === "all" ? "Show fewer plans" : `Show all ${all.length} plans`}</button></p>` : ""}</section>`;
}

// Chance that the first group's true win rate beats the second's. Each starts at the
// overall rate as if from 25 games, and both curves are summed over a fine grid.
function surer(a, b, base) {
  const STEPS = 4000,
    curve = (g) => {
      const x = wins(g) + 25 * base - 1,
        y = g.length - wins(g) + 25 * (1 - base) - 1,
        logs = Array.from({ length: STEPS }, (_, i) => {
          const p = (i + 0.5) / STEPS;
          return x * Math.log(p) + y * Math.log(1 - p);
        }),
        top = logs.reduce((m, v) => Math.max(m, v), -Infinity),
        d = logs.map((v) => Math.exp(v - top)),
        sum = d.reduce((m, v) => m + v, 0);
      return d.map((v) => v / sum);
    },
    one = curve(a),
    two = curve(b);
  let below = 0,
    p = 0;
  for (let i = 0; i < STEPS; i++) {
    p += one[i] * (below + two[i] / 2);
    below += two[i];
  }
  return p;
}

/* How each card does in game 1 and after sideboarding. In each phase, games where it
   had turned up by your turn 5 are set against games where it was in the deck but
   hadn't. The phases stay apart: opponents sideboard too, so a card can really change. */
const NEED = 10;
function phase(gs) {
  const by = new Map(),
    base = rate(gs);
  for (const g of gs) {
    const e = earlyOf(g);
    if (!e || e.turns[0] < 5 || !g.kept.length) continue;
    const had = new Set([...g.kept, ...e.drew.filter(([k]) => k <= 5).map((d) => d[1])]);
    for (const c of new Set([...Object.keys(g.x.main), ...Object.keys(g.boardin)])) {
      if (isLand(c) || (g.x.main[c] || 0) - (g.boardout[c] || 0) + (g.boardin[c] || 0) <= 0) continue;
      if (!by.has(c)) by.set(c, { drew: [], not: [] });
      by.get(c)[had.has(c) ? "drew" : "not"].push(g);
    }
  }
  for (const r of by.values()) {
    r.short = Math.min(r.drew.length, r.not.length) < NEED;
    r.p = r.short || !(base > 0 && base < 1) ? null : surer(r.drew, r.not, base);
    r.sure = r.p === null ? null : Math.max(r.p, 1 - r.p);
    // 1 helps, -1 hurts, 0 no clear difference.
    r.way = r.sure === null || r.sure < 0.8 ? 0 : r.p > 0.5 ? 1 : -1;
  }
  return by;
}

// What a card's record says about swapping it, or nothing when it says too little.
function advice({ side, cut, one, post }) {
  const now = post?.way || 0,
    was = one?.way || 0;
  if (now) {
    const what = side
      ? now > 0
        ? "Keep bringing it in"
        : "Consider leaving it out"
      : now > 0
        ? cut
          ? "Think twice before cutting it"
          : "Keep it in"
        : "Consider cutting it";
    return [
      what,
      side ? "" : !one || one.short ? "Too few game 1s to back it up" : was === now ? "Game 1 agrees" : was ? "Game 1 says the opposite" : "Game 1 doesn't back it up",
    ];
  }
  if (was > 0 && cut) return ["Check you need to cut it", "It does well in game 1"];
  if (was < 0) return ["A card you could cut", "It does badly in game 1"];
  return null;
}

function impact(post, first, foe) {
  loadEarly();
  const head = titled("Are your swaps right?", "impact");
  if (!early) return `<section class="block">${head}${earlyWait()}</section>`;
  const only = (a) => a.filter((g) => g.x.arch === foe),
    several = foe && post.some((g) => g.x.arch !== foe),
    ready = several && [...phase(only(post)).values()].some((r) => !r.short),
    one = several && (by3.cards === "one" || (by3.cards === "" && ready)),
    after = one ? only(post) : post,
    before = one ? only(first) : first,
    A = phase(before),
    B = phase(after),
    times = (c, key) => after.filter((g) => g[key][c]).length,
    rows = distinct([...A.keys(), ...B.keys()])
      .map((c) => {
        const r = { c, one: A.get(c), post: B.get(c), side: !before.some((g) => g.x.main[c]), cut: times(c, "boardout"), brought: times(c, "boardin") };
        // Swapped out every time, or never in, is different from no games to judge by.
        r.away = { one: r.side, post: r.side ? !r.brought : r.cut === after.length };
        r.says = advice(r);
        return r;
      })
      .sort((a, b) => b.cut + b.brought - a.cut - a.brought || a.c.localeCompare(b.c)),
    verdictHtml = (r, away) =>
      !r
        ? `<span class="quiet">${away ? "Not in the deck" : "Too early"}</span>`
        : r.short
          ? '<span class="quiet">Too early</span>'
          : !r.way
            ? '<span class="quiet">No clear difference</span>'
            : `<span class="says"><b class="${r.way > 0 ? "good" : "bad"}">${r.sure >= 0.95 ? "Very likely" : "Probably"} ${r.way > 0 ? "helps" : "hurts"}</b><span class="quiet small">${Math.min(99, Math.round(100 * r.sure))}% sure</span></span>`,
    result = (label, f) => ({
      label,
      cls: "num",
      sort: (r) => rate(f(r)),
      html: (r) => {
        const a = f(r);
        return a.length ? `<span class="rate${a.length < NEED ? " thin" : ""}"><b>${pct(a)}</b><span>${rec(a)}</span></span>` : rateHtml(a);
      },
    }),
    columns = (label, key) => [
      { label, cls: "split", sort: (r) => r[key]?.sure ?? null, html: (r) => verdictHtml(r[key], r.away[key]) },
      result("Drew it", (r) => r[key]?.drew || []),
      result("Didn't draw it", (r) => r[key]?.not || []),
    ];
  return `<section class="block"><div class="head">${head}${
    several
      ? `<div class="actions">${seg("Matchups", "cards", [
          ["all", "All matchups"],
          ["one", E(foe)],
        ]).replace(`data-v="${one ? "one" : "all"}" aria-pressed="false"`, `data-v="${one ? "one" : "all"}" aria-pressed="true"`)}</div>`
      : ""
  }</div>
    <p class="quiet">${
      one && !ready
        ? `Not enough games against ${E(foe)} yet. All matchups gives a better answer for now.`
        : `Win rates count games that reached your turn 5. Swaps are out of ${plural(after.length, "game")} after sideboarding. A card that helps in both phases is the surest sign.`
    }</p>
    ${
      rows.length
        ? table({
            id: "impact",
            label: "Each card in game 1 and after sideboarding",
            rows,
            // Rows that say something come first, the surest at the top.
            sort: { col: 1, asc: false },
            cols: [
              { label: "Card", asc: true, sort: (r) => r.c, html: (r) => cardName(r.c) },
              {
                label: "What it suggests",
                sort: (r) => (r.says ? ((r.post?.way ? 1 : 0) + ((r.post?.way ? r.post : r.one)?.sure || 0)) : null),
                html: (r) => (r.says ? `<span class="says">${r.says[0]}${r.says[1] ? `<span class="quiet small">${r.says[1]}</span>` : ""}</span>` : '<span class="quiet">Nothing yet</span>'),
              },
              {
                label: "Your swaps",
                sort: (r) => r.cut + r.brought,
                html: (r) =>
                  [r.cut && `Cut in ${r.cut}`, r.brought && `Added in ${r.brought}`].filter(Boolean).map((t) => `<span class="line">${t}</span>`).join("") ||
                  '<span class="quiet">Never swapped</span>',
              },
              ...columns(KEY1, "one"),
              ...columns(KEY2, "post"),
            ],
          })
        : '<p class="empty">No game with a replay reached turn 5 yet.</p>'
    }</section>`;
}

function sideboard() {
  const seats = `<div class="segmented" role="group" aria-label="Seat">${[
      ["Either", "Play or draw"],
      ["Play", "On the play"],
      ["Draw", "On the draw"],
    ]
      .map(
        ([k, label]) =>
          `<button id="seat-${k}" data-act="seat" data-seat="${k}" aria-pressed="${seat === k}">${label}</button>`,
      )
      .join("")}</div>`,
    post = postboard(games(pool)).filter(
      (g) => seat === "Either" || g.play === (seat === "Play"),
    ),
    known = groups(
      post.filter((g) => !UNREAD.includes(g.x.arch)),
      (g) => g.x.arch,
    ),
    unread = post.length - known.reduce((n, [, b]) => n + b.length, 0),
    left = unread
      ? `<p class="note">${plural(unread, "game")} left out because the opponent's deck isn't known. Name it in a match review to include it.</p>`
      : "",
    // Plans are per opponent, and this section can follow the one being looked at.
    cards = (foe) =>
      post.length ? impact(post, game1(games(pool)).filter((g) => seat === "Either" || g.play === (seat === "Play")), foe) : "";
  if (!known.length && unread)
    return `<div class="empty"><h2>Your opponents' decks aren't named yet</h2>
      <p>Sideboard plans are compared by opponent. PostBoard can name decks from the cards you saw, or you can name them yourself in a <a href="#matches">match review</a>.</p>
      <p id="metaStatus" class="quiet" role="status">${E(metaStatus(state.meta))}</p>${metaButton()}</div>${cards("")}`;
  if (!known.length)
    return `${seats}<div class="empty"><h2>No sideboard plans to compare</h2><p>Plans appear here after game 2 against a named deck.</p></div>${left}`;
  if (!known.some(([k]) => k === plan)) plan = known[0][0];
  const list = known.find(([k]) => k === plan)[1],
    { x } = list[0],
    before = pool.filter((m) => m.arch === x.arch),
    first = game1(games(before)),
    { top, rest } = rankPlans(list),
    data = planFor(x.arch, seated(postboard(games(build))));
  return `<div class="guide">
    <div class="picker">${findFoe()}
    <ul class="index" aria-label="Matchups">${known
      .filter(([k]) => matching(k))
      .map(
        ([k, b], i) =>
          `<li><button id="plan-${i}" data-act="plan" data-plan="${E(k)}" aria-pressed="${k === plan}">${E(b[0].x.arch)}<span>${pct(b)}</span><span>${plural(b.length, "game")}</span><span>${rec(b)}</span></button></li>`,
      )
      .join("")}</ul>${known.some(([k]) => matching(k)) ? "" : noFoe()}</div>
    <div>
      <div class="head"><h2>Against ${foeLink(x.arch)}</h2>${seats}</div>
      <div class="phase-pair">
        ${[[KEY1, "Game 1", first], [KEY2, "Postboard", list]]
          .map(
            ([label, key, a]) =>
              `<div><span>${label}${tip(key, key, "guide-" + key)}</span><b class="${verdict(a)}">${pct(a)}</b><span>${a.length ? rec(a) : "No games"}</span></div>`,
          )
          .join("")}
        <p>${headline(first, list)}</p>
      </div>
      ${planPanel(data, top)}${otherPlans(data, top, rest)}
      ${left}
    </div></div>
  ${cards(x.arch)}`;
}

/* Early turns ----------------------------------------------------------- */

const ENOUGH = 20, // Fewer games than this say very little.
  // Where the true rate probably lies: a 95% Wilson interval.
  range = (a) => {
    const n = a.length,
      p = wins(a) / n,
      z = 1.96,
      mid = (p + (z * z) / (2 * n)) / (1 + (z * z) / n),
      half = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / (1 + (z * z) / n);
    return [Math.max(0, mid - half), Math.min(1, mid + half)];
  },
  // Pulled toward the deck's own rate as if by 25 more games, so 3–0 doesn't lead.
  careful = (a, base) => (a.length ? (wins(a) + 25 * base) / (a.length + 25) : null),
  evidence = (a, base) => {
    if (a.length < ENOUGH) return "Too early";
    const [low, high] = range(a);
    if (a.length >= 50 && (low > base || high < base)) return "Strong";
    return Math.abs(careful(a, base) - base) >= 0.04 ? "Worth watching" : "No clear difference";
  },
  // Colored only against the overall rate, and only once a gap is worth a look.
  gapHtml = (a, base) =>
    !a.length
      ? rateHtml(a)
      : `<span class="rate${a.length < ENOUGH ? " thin" : ""}"><b class="${
          /Strong|Worth/.test(evidence(a, base)) ? (rate(a) > base ? "good" : "bad") : ""
        }">${pct(a)}</b><span>${rec(a)}</span></span>`,
  rangeHtml = (a, base) => {
    if (!a.length) return "";
    const [low, high] = range(a).map((v) => Math.round(100 * v));
    return `<span class="range"><span class="band" aria-hidden="true"><i style="left:${low}%;width:${high - low}%"></i><b style="left:${100 * rate(a)}%"></b><u style="left:${100 * base}%"></u></span>${low}–${high}%</span>`;
  },
  // Results with the doubt shown: how many games, the likely range and a plain label.
  evidenceCols = (of, base) => [
    { label: "Games", cls: "num", sort: (r) => of(r).length, html: (r) => of(r).length },
    { label: "Win rate", cls: "num", sort: (r) => careful(of(r), base), html: (r) => gapHtml(of(r), base) },
    { label: "Likely range", html: (r) => rangeHtml(of(r), base) },
    { label: "Evidence", html: (r) => (of(r).length ? `<span class="${evidence(of(r), base) === "Strong" ? "" : "quiet"}">${evidence(of(r), base)}</span>` : "") },
  ],
  // Chance of at least k copies among the cards seen.
  odds = (copies, deck, seen, k) => {
    let miss = 0;
    for (let i = 0; i < k; i++) {
      let p = 1;
      // P(exactly i): choose(copies, i) * choose(deck - copies, seen - i) / choose(deck, seen)
      for (let j = 0; j < i; j++) p *= ((copies - j) / (j + 1)) * (seen - j);
      for (let j = 0; j < copies; j++) p *= j < copies - i ? (deck - seen - j) : 1;
      for (let j = 0; j < copies; j++) p /= deck - j;
      if (i <= copies) miss += Math.max(0, p);
    }
    return copies >= k ? 1 - miss : 0;
  },
  seg = (label, key, options) =>
    `<div class="segmented" role="group" aria-label="${label}">${options
      .map(
        ([v, text]) =>
          `<button id="e-${key}-${v}" data-act="early" data-key="${key}" data-v="${v}" aria-pressed="${String(by3[key]) === String(v)}">${text}</button>`,
      )
      .join("")}</div>`;

// Replays are read once per change in the data. Until the new answer arrives, pages
// keep showing the last one.
let earlyFor = null,
  earlyError = "";
async function loadEarly() {
  if (earlyFor === shown) return;
  const from = (earlyFor = shown),
    again = () => ["early", "hands", "overview", "sideboard"].includes(tab) && !$("dlg").open && render();
  try {
    const got = await api("early");
    if (from !== shown) return;
    early = got;
    earlyError = "";
  } catch (e) {
    earlyError = e.message;
  }
  again();
  if (!early) return;
  while (asking) await new Promise((done) => setTimeout(done, 200));
  const names = [
    ...Object.values(early).flatMap((m) => m.flatMap((g) => (g ? [...g.cast.map((c) => c[3]), ...g.left] : []))),
    ...state.rows.flatMap((x) => x.games.flatMap((g) => g.kept)),
  ];
  if (await learn(names)) again();
}
const earlyOf = (g) => early?.[`${g.x.id}/${g.x.seat}`]?.[g.n - 1],
  earlyWait = () =>
    earlyError
      ? `<div class="empty" role="alert"><p>PostBoard couldn't read your replays. ${E(earlyError)}</p><button id="earlyRetry" data-act="earlyRetry">Try again</button></div>`
      : '<p class="empty" role="status">Reading your replays…</p>',
  isLand = (c) => /\bLand\b/.test(info[c]?.type || "");

/* What this archetype casts on each of its own first turns. It counts every match
   against it, whichever deck you played, because the question is about them. */
function theirPlays(foe) {
  loadEarly();
  const gs = games(choose(state.rows, scope, pick.author).filter((x) => x.arch === foe)),
    title = titled(`What ${E(foe)} casts early`, "theirs");
  if (!early) return `<section class="block">${title}${earlyWait()}</section>`;
  const seen = gs.map(earlyOf).filter(Boolean),
    TURNS = [1, 2, 3, 4],
    reached = TURNS.map((t) => seen.filter((e) => e.turns[1] >= t).length),
    by = new Map();
  for (const e of seen)
    for (const t of TURNS)
      for (const c of new Set(e.cast.filter(([w, k, own]) => w === 2 && k === t && own).map((x) => x[3]))) {
        if (!by.has(c)) by.set(c, { c, n: [0, 0, 0, 0] });
        by.get(c).n[t - 1]++;
      }
  const rows = [...by.values()],
    sum = (r) => r.n.reduce((a, b) => a + b, 0);
  rows.sort((a, b) => sum(b) - sum(a) || a.c.localeCompare(b.c));
  return `<section class="block">${title}
    <p class="quiet">Share of ${plural(seen.length, "game")} with a replay in which they cast the card on that turn. Counts every deck you played against them.</p>
    ${
      rows.length
        ? table({
            id: "theirs",
            label: `What ${foe} casts on its first turns`,
            rows,
            max: 12,
            cols: [
              { label: "Card", asc: true, sort: (r) => r.c, html: (r) => cardName(r.c) },
              ...TURNS.map((t, i) => ({
                label: `Turn ${t}`,
                help: "theirs.turn",
                cls: "num",
                sort: (r) => (reached[i] ? r.n[i] / reached[i] : null),
                html: (r) =>
                  r.n[i]
                    ? `<span class="rate${reached[i] < ENOUGH ? " thin" : ""}"><b>${Math.round((100 * r.n[i]) / reached[i])}%</b><span>${r.n[i]} of ${reached[i]}</span></span>`
                    : rateHtml([]),
              })),
            ],
          }) + (rows.length > 12 ? `<p class="note">Showing 12 of ${rows.length} cards. Sort by a turn to see its most common plays.</p>` : "")
        : '<p class="empty">No replay shows them casting a spell this early.</p>'
    }</section>`;
}

// Land counts of the seven-card hands that were kept.
function landHands(kept) {
  const seven = kept.filter((g) => g.kept.length === 7 && g.offers.length < 2),
    known = seven.filter((g) => g.kept.every((c) => info[c])),
    base = rate(known);
  if (!seven.length) return "";
  return `<section class="block">${titled("Lands in seven-card hands you kept", "lands")}${
    known.length
      ? table({
          id: "lands",
          label: "Results by lands in the opening seven",
          rows: groups(known, (g) => g.kept.filter(isLand).length).sort((a, b) => a[0] - b[0]),
          cols: [
            { label: "Lands", html: ([k]) => plural(k, "land") },
            ...evidenceCols(([, a]) => a, base).map(({ sort, ...c }) => c),
            { label: "On the play", cls: "num split", html: ([, a]) => gapHtml(onPlay(a), base) },
            { label: "On the draw", cls: "num", html: ([, a]) => gapHtml(onDraw(a), base) },
          ],
        }) + (known.length < seven.length ? `<p class="note">${plural(seven.length - known.length, "hand")} left out, because Scryfall doesn't know a card in them.</p>` : "")
      : '<p class="empty">Card types come from Scryfall, which hasn\'t answered yet.</p>'
  }</section>`;
}

// Copies still in hand when the game ended, out of every copy drawn.
function leftInHand(kept) {
  if (!early) return `<section class="block"><h2>Cards left in hand</h2>${earlyWait()}</section>`;
  const by = new Map();
  for (const g of kept) {
    const e = earlyOf(g);
    if (!e) continue;
    const add = (c, i) => {
      if (isLand(c)) return;
      if (!by.has(c)) by.set(c, { c, n: [[0, 0], [0, 0]] });
      by.get(c).n[g.win ? 0 : 1][i]++;
    };
    for (const c of [...g.kept, ...e.drew.map((d) => d[1])]) add(c, 1);
    for (const c of e.left) add(c, 0);
  }
  const both = (r) => [r.n[0][0] + r.n[1][0], r.n[0][1] + r.n[1][1]],
    // Cards made or returned during play can be held without having been drawn.
    share = ([a, b]) => (b ? Math.min(1, a / b) : null),
    col = (label, f, cls = "num") => ({
      label,
      cls,
      sort: (r) => share(f(r)),
      html: (r) => {
        const [a, b] = f(r);
        return b
          ? `<span class="rate${b < ENOUGH ? " thin" : ""}"><b>${Math.round(100 * share([a, b]))}%</b><span>${a} of ${b}</span></span>`
          : rateHtml([]);
      },
    }),
    q = search.trim().toLocaleLowerCase(),
    rows = [...by.values()].filter((r) => both(r)[1] && r.c.toLocaleLowerCase().includes(q));
  if (!by.size) return "";
  return `<section class="block">${titled("Cards left in hand", "left")}
    <p class="quiet">Copies you still held when the game ended, out of all you drew. Late draws and games you had already won count too, so compare cards with each other. Lands are left out.</p>
    ${
      rows.length
        ? table({
            id: "left",
            label: "Cards left in hand when the game ended",
            rows,
            sort: { col: 1, asc: false },
            cols: [
              { label: "Card", asc: true, sort: (r) => r.c, html: (r) => cardName(r.c) },
              { label: "Drawn", cls: "num", sort: (r) => both(r)[1], html: (r) => both(r)[1] },
              col("Left in hand", both),
              col("In wins", (r) => r.n[0], "num split"),
              col("In losses", (r) => r.n[1]),
            ],
          })
        : `<p class="empty">No card matches “${E(search)}”.</p>`
    }</section>`;
}

function earlyTurns() {
  loadEarly();
  if (!early) return earlyWait();
  const all = games(pool).map((g) => ({ ...g, e: earlyOf(g) })),
    played = all.filter((g) => g.e);
  if (!played.length)
    return `<div class="empty"><h2>No replays for these games</h2><p>This page reads the first turns from replays. Files from friends leave them out unless they include opening hands and replays.</p></div>`;
  const base = rate(played),
    mana = (g, who) => g.e.cast.reduce((n, [w, , , c]) => n + (w === who ? (info[c]?.cmc ?? 0) : 0), 0),
    race = played.filter((g) => g.e.turns[0] >= 4 && g.e.turns[1] >= 4),
    known = race.length && race.some((g) => g.e.cast.some(([, , , c]) => info[c])),
    lead = groups(race, (g) => {
      const d = mana(g, 1) - mana(g, 2);
      return d >= 2 ? 0 : d <= -2 ? 2 : 1;
    }).sort((a, b) => a[0] - b[0]),
    LEAD = ["You spent 2 or more extra", "About even", "They spent 2 or more extra"];
  return `<p class="lead-in">${played.length === all.length ? plural(played.length, "game") : `${played.length} of ${plural(all.length, "game")} have replays`}, ${pct(played)} won. These show what happened together, not what caused it. Early on, most gaps are luck.</p>
  <section>${titled("Mana spent by turn 4", "mana")}
    <p class="quiet">Mana value of the spells each player cast through their own fourth turn.</p>
    ${
      known
        ? table({
            id: "race",
            label: "Results by mana spent by turn 4",
            rows: lead,
            cols: [{ label: "By turn 4", html: ([k]) => LEAD[k] }, ...evidenceCols(([, a]) => a, base)],
          })
        : `<p class="empty">${race.length ? "Card costs come from Scryfall, which hasn't answered yet." : "No game here reached turn 4 for both players."}</p>`
    }</section>
  ${firstPlays(played, base)}
  ${seenBy(played)}`;
}

// What the reader cast on one of their own first turns, by cost and then by card.
function firstPlays(played, base) {
  const t = +by3.turn,
    from = played.filter((g) => g.e.turns[0] >= t && (by3.seat === "all" || g.play === (by3.seat === "play"))),
    cast = (g) => g.e.cast.filter(([w, k, own]) => w === 1 && k === t && own).map((c) => c[3]),
    kind = (g) => {
      const c = cast(g);
      return !c.length ? "No spell" : c.length > 1 ? "Two or more spells" : info[c[0]] ? `${info[c[0]].cmc}-mana spell` : "One spell";
    },
    rows = groups(from, kind).sort((a, b) => careful(b[1], base) - careful(a[1], base)).flatMap(([k, a]) => [
      { k, a, more: k !== "No spell" },
      ...(by3.open === k
        ? groups(a, (g) => JSON.stringify(cast(g).sort()))
            .sort((p, q) => q[1].length - p[1].length)
            .map(([c, b]) => ({ k: JSON.parse(c), a: b, sub: true }))
        : []),
    ]);
  return `<section class="block"><div class="head">${titled(`What you cast on turn ${t}`, "first")}<div class="actions">${seg("Turn", "turn", [
    [1, "Turn 1"],
    [2, "Turn 2"],
    [3, "Turn 3"],
  ])}${seg("Seat", "seat", [
    ["all", "Play or draw"],
    ["play", "On the play"],
    ["draw", "On the draw"],
  ])}</div></div>${
    rows.length
      ? table({
          id: "first",
          label: `Results by what you cast on turn ${t}`,
          rows,
          cols: [
            {
              label: `Turn ${t}`,
              html: (r) =>
                r.sub
                  ? `<span class="sub">${r.k.map(cardName).join(" and ")}</span>`
                  : r.more
                    ? `<button class="text" id="line-${E(r.k)}" data-act="early" data-key="open" data-v="${E(by3.open === r.k ? "" : r.k)}" aria-expanded="${by3.open === r.k}">${E(r.k)}</button>`
                    : E(r.k),
            },
            ...evidenceCols((r) => r.a, base).map(({ sort, ...c }) => c),
          ],
        })
      : '<p class="empty">No games here reached that turn.</p>'
  }</section>`;
}

// Draw odds for the latest list beside what happened with 0, 1 or 2+ copies.
function seenBy(played) {
  const t = +by3.seen,
    list = newest(pool).main,
    deck = size(list),
    from = played.filter((g) => g.e.turns[0] >= t && g.kept.length),
    q = search.trim().toLocaleLowerCase(),
    rows = new Map(Object.entries(list).map(([c, n]) => [c, { c, n, by: [[], [], []] }]));
  for (const g of from) {
    const had = new Map();
    for (const c of [...g.kept, ...g.e.drew.filter(([k]) => k <= t).map((d) => d[1])]) had.set(c, (had.get(c) || 0) + 1);
    // Only games where the card was in the deck after sideboarding.
    for (const c of new Set([...Object.keys(g.x.main), ...Object.keys(g.boardin)]))
      if ((g.x.main[c] || 0) - (g.boardout[c] || 0) + (g.boardin[c] || 0) > 0) {
        if (!rows.has(c)) rows.set(c, { c, n: 0, by: [[], [], []] });
        rows.get(c).by[Math.min(2, had.get(c) || 0)].push(g);
      }
  }
  const where = (c) => (newest(pool).side[c] ? "Side" : "Cut"),
    found = [...rows.values()].filter((r) => r.c.toLocaleLowerCase().includes(q)),
    drawOdds = (label, seen, k) => ({
      label,
      cls: "num",
      sort: (r) => (r.n ? odds(r.n, deck, seen, k) : null),
      html: (r) => (r.n ? Math.round(100 * odds(r.n, deck, seen, k)) + "%" : '<span class="quiet">–</span>'),
    }),
    result = (label, i) => ({
      label,
      cls: "num" + (i ? "" : " split"),
      sort: (r) => (r.by[i].length ? careful(r.by[i], rate(from)) : null),
      html: (r) => gapHtml(r.by[i], rate(from)),
    });
  return `<section class="block"><div class="head">${titled(`Cards seen by turn ${t}`, "seen")}<div class="actions">${seg(
    "By turn",
    "seen",
    [2, 3, 4, 5].map((n) => [n, "Turn " + n]),
  )}<label class="filter"><span>Find</span><input id="search" type="search" data-input="search" value="${E(search)}" placeholder="Card name" autocomplete="off" /></label></div></div>
    <p class="quiet">The odds are exact for your latest main deck. The win rates are your games so far.</p>
    ${
      found.length
        ? table({
            id: "seen",
            label: `Draw odds and results by copies seen by turn ${t}`,
            rows: found,
            sort: { col: 1, asc: false },
            cols: [
              { label: "Card", asc: true, sort: (r) => r.c, html: (r) => cardName(r.c) },
              { label: "In deck", cls: "num", sort: (r) => r.n, html: (r) => r.n || `<span class="quiet">${where(r.c)}</span>` },
              drawOdds("1+ on the play", 6 + t, 1),
              drawOdds("1+ on the draw", 7 + t, 1),
              drawOdds("2+ on the play", 6 + t, 2),
              result("Won with none", 0),
              result("With 1", 1),
              result("With 2+", 2),
            ],
          })
        : `<p class="empty">No card matches “${E(search)}”.</p>`
    }</section>`;
}

function hands() {
  const kept = games(pool).filter((g) => g.kept.length);
  if (!kept.length)
    return `<div class="empty"><h2>No opening hands recorded</h2><p>Files from friends leave hands out unless they choose to include them.</p></div>`;
  loadEarly();
  const by = new Map(),
    total = [kept.length, wins(kept)],
    tally = (n, w) => ({ length: n, w });
  for (const g of kept) {
    for (const c of new Set(g.offers.flat().concat(g.kept)))
      if (!by.has(c)) by.set(c, { c, n: 0, w: 0, fn: 0, fw: 0 });
    for (const c of new Set(g.kept)) {
      by.get(c).n++;
      by.get(c).w += g.win;
    }
    for (const c of new Set(g.offers[0])) {
      by.get(c).fn++;
      by.get(c).fw += g.win;
    }
  }
  // Counted once above, so these cells take totals instead of lists of games.
  const share = (n, w) => (n ? w / n : null),
    cell = (n, w) =>
      n
        ? `<span class="rate${n < THIN ? " thin" : ""}"><b>${Math.round((100 * w) / n)}%</b><span>${w}–${n - w}</span></span>`
        : rateHtml([]),
    col = (label, f) => ({
      label,
      cls: "num",
      sort: (r) => share(...f(r)),
      html: (r) => cell(...f(r)),
    }),
    gap = (r) => {
      const a = share(r.n, r.w),
        b = share(total[0] - r.n, total[1] - r.w);
      return a === null || b === null ? null : Math.round(100 * a) - Math.round(100 * b);
    },
    q = search.trim().toLocaleLowerCase(),
    rows = [...by.values()].filter((r) => r.c.toLocaleLowerCase().includes(q));
  return `<div class="sizes">${table({
    id: "sizes",
    label: "Results by opening hand size",
    rows: groups(kept, (g) => g.kept.length),
    sort: { col: 0, asc: false },
    cols: [
      {
        label: "Kept",
        sort: ([k]) => k,
        // Each mulligan costs a card, so the size already says how many there were.
        html: ([k, a]) =>
          `${plural(k, "card")}<span class="quiet">, ${a[0].offers.length > 1 ? plural(a[0].offers.length - 1, "mulligan") : "no mulligan"}</span>`,
      },
      { label: "Games", cls: "num", sort: ([, a]) => a.length, html: ([, a]) => a.length.toLocaleString() },
      rateCol("Wins", ([, a]) => a),
      rateCol("On the play", ([, a]) => onPlay(a)),
      rateCol("On the draw", ([, a]) => onDraw(a)),
    ],
  })}</div>
  ${landHands(kept)}
  <div class="block"><div class="head"><h2>Cards in the hands you kept</h2>
    <label class="filter"><span>Find</span><input id="search" type="search" data-input="search" value="${E(search)}" placeholder="Card name" autocomplete="off" /></label></div>
  ${
    rows.length
      ? table({
          id: "cards",
          label: "Results by card in opening hand",
          rows,
          sort: { col: 1, asc: false },
          cols: [
            { label: "Card", asc: true, sort: (r) => r.c, html: (r) => cardName(r.c) },
            { label: "Kept", cls: "num", sort: (r) => r.n, html: (r) => r.n },
            col("Wins with", (r) => [r.n, r.w]),
            col("Wins without", (r) => [total[0] - r.n, total[1] - r.w]),
            {
              label: "Difference",
              cls: "num",
              sort: gap,
              html: (r) => {
                const d = gap(r);
                return d === null
                  ? "–"
                  : `<span${r.n < THIN ? ' class="thin"' : ""}>${d > 0 ? "+" : d < 0 ? "−" : ""}${Math.abs(d)}</span>`;
              },
            },
            col("In first seven", (r) => [r.fn, r.fw]),
          ],
        })
      : `<p class="empty">No card matches “${E(search)}”.</p>`
  }
  <p class="note">Each game counts once, however many copies you held. Dimmed win rates come from fewer than ${THIN} games.</p></div>
  ${leftInHand(kept)}`;
}

/* Settings and sharing -------------------------------------------------- */

const metaStatus = (m) =>
    [
      m.day
        ? `${plural(m.names.length, "average deck")} from MTGDecks, updated ${m.day}.`
        : "No average decks saved yet.",
      m.message,
    ]
      .filter(Boolean)
      .join(" "),
  metaButton = () =>
    `<button id="updateMeta" data-act="refreshMeta"${state.meta.busy ? " disabled" : ""}>${state.meta.busy ? "Updating decks…" : "Update decks"}</button>`;

function settings() {
  const mine = state.rows.filter((x) => x.local).length,
    chosen = pool.filter((x) => x.local).length,
    s = state.startup,
    section = (title, body, lead = "") =>
      `<section class="setting"><div><h2>${title}</h2>${lead ? `<p class="quiet">${lead}</p>` : ""}</div><div class="stack">${body}</div></section>`,
    what = [
      pick.deck !== ALL.deck && E(pick.deck) + (pick.version !== ALL.version ? ", only version " + pick.version.split(" ").at(-1) : ""),
      pick.opp !== ALL.opp && "against " + E(pick.opp),
    ].filter(Boolean);
  return (
    section(
      "Tracking",
      `<form class="stack" style="width:100%" data-submit="configure">
        <label class="field"><span>Arena display name</span>
          <input id="player" required maxlength="200" autocomplete="off" spellcheck="false" value="${E(state.config.player)}" /></label>
        ${folderField(state.config.folder || state.detected)}
        <p id="configError" class="problem" role="alert"></p>
        <button>${state.config.player ? "Save tracking settings" : "Start tracking"}</button></form>
      ${
        s.supported
          ? `<label class="check"><input id="startup" type="checkbox" data-change="startup"${s.on ? " checked" : ""} /> Start PostBoard when I sign in to Windows</label>${
              s.on && s.blocked
                ? '<p class="problem">Windows is blocking this. Open Windows Settings, then Apps, then Startup, and turn on PostBoard.</p>'
                : ""
            }`
          : ""
      }${
        state.overlay.supported
          ? `<label class="check"><input id="overlay" type="checkbox" data-change="overlay"${state.overlay.on ? " checked" : ""} /> Show a PostBoard button over Arena between matches</label>
            <p class="quiet small">Drag the button to move it along either side of the Arena window.</p>`
          : ""
      }`,
      "One Arena account per PostBoard folder.",
    ) +
    section(
      "Share with a group",
      groupsHtml(state.share),
      "Everyone picks the same synced folder, and new matches show up for the whole group.",
    ) +
    section(
      "Import a friend's matches",
      `<form class="stack" style="width:100%" data-submit="receive">
        <label class="field"><span>Friend's name</span><input id="alias" required maxlength="200" autocomplete="off" />
          <small>Use the same name each time so their matches stay together.</small></label>
        <label class="field"><span>Their PostBoard file</span><input id="file" type="file" accept=".json" required /></label>
        <p id="importError" class="problem" role="alert"></p>
        <button>Import matches</button></form>`,
      "If you played each other, the match still counts once.",
    ) +
    section(
      "Export my matches",
      `<p>The file holds deck lists, results, sideboarding and the cards opponents showed. Check it before you share it.</p>
      <label class="check"><input id="full" type="checkbox" /> Include opening hands and replays</label>
      <div class="actions"><button data-act="exportAll"${mine ? "" : " disabled"}>Export all ${plural(mine, "match", "matches")}</button>
        ${filtered() && chosen ? `<button data-act="exportSome">Export ${plural(chosen, "filtered match", "filtered matches")}</button>` : ""}</div>
      ${filtered() && chosen && what.length ? `<p class="quiet small">Filtered to ${what.join(" ")}.</p>` : ""}`,
      "Only your own seat is included.",
    ) +
    section(
      "Archetypes",
      `<p id="metaStatus" role="status">${E(metaStatus(state.meta))}</p>${metaButton()}
      <details><summary>Decks included</summary><p id="metaNames" class="quiet">${E(state.meta.names.join(", ") || "None yet")}</p></details>
      <details><summary>Use your own average decks</summary><form class="stack" data-submit="syncNow">
        <p>PostBoard uses these when MTGDecks data is missing. Save one Arena deck list per archetype as a text file, in a folder named for the 14 days it covers, in UTC:</p>
        <p><code>${E(state.home)}/References/YYYY-MM-DD_YYYY-MM-DD</code></p>
        <label class="field"><span>Last day covered</span><input type="date" id="day" required value="${new Date().toISOString().slice(0, 10)}" /></label>
        <p id="syncError" class="problem" role="alert"></p>
        <button>Load deck files</button>
        <p class="quiet">Loaded so far: ${E(state.dates.join(", ") || "none")}</p></form></details>`,
      'Your decks, and the cards opponents show, are compared with <a href="https://mtgdecks.net/Standard" target="_blank" rel="noreferrer">MTGDecks</a> Standard averages. PostBoard updates them weekly. Names already saved don\'t change.',
    ) +
    section(
      "Updates",
      `<p id="updateStatus" role="status">${E(updateStatus(state.update))}</p><p id="updateError" class="problem" role="alert"></p>${
        state.update.version ? '<button data-act="checkUpdate">Check for updates</button>' : ""
      }`,
    ) +
    section(
      "Stop PostBoard",
      `<p>Tracking ends until you open PostBoard again. Your matches are kept.</p><button class="danger" data-act="shutdown">Stop PostBoard…</button>`,
    )
  );
}

// Folders stay the reader's own: PostBoard only reads and writes files in them.
const groupsHtml = (s) => `${
  s.groups.length
    ? `<ul class="groups">${s.groups
        .map(
          (g, i) => `<li><div><h3>${E(g.folder.split(/[\\/]/).filter(Boolean).at(-1))}</h3>
            <p class="quiet small path">${E(g.folder)}</p>
            ${
              g.problem
                ? `<p class="problem">${E(g.problem)}</p>`
                : `<p>${g.people.length ? "Sharing with " + E(g.people.join(", ")) : "Nobody else has shared here yet"}${g.at ? `<span class="quiet">, checked ${ago(new Date(g.at * 1000).toISOString())}</span>` : ""}</p>`
            }</div>
            <button data-act="unshare" data-i="${i}">Leave…</button></li>`,
        )
        .join("")}</ul>`
    : ""
}<form class="stack" style="width:100%" data-submit="share">
    <label class="field"><span>Your name</span><input id="shareName" required maxlength="200" autocomplete="off" value="${E(s.name || state.config.player || "")}" />
      <small>Friends see your matches under this name.</small></label>
    <label class="field"><span>${s.groups.length ? "Add another group's folder" : "Shared folder"}</span><input id="shareFolder"${s.groups.length ? "" : " required"} autocomplete="off" spellcheck="false" placeholder="G:\\My Drive\\PostBoard" /></label>
    <label class="check"><input id="shareFull" type="checkbox"${s.full ? " checked" : ""} /> Include my opening hands and replays</label>
    <p class="quiet small">Your games only count on friends' Early turns and Hands pages if you include them.</p>
    <p class="quiet small">Anyone who can open the folder can see your deck lists, results, sideboarding and the cards opponents showed.</p>
    <p id="shareError" class="problem" role="alert"></p>
    <button>${s.groups.length ? "Save sharing settings" : "Start sharing"}</button></form>
  <details><summary>Set up a folder in Google Drive</summary><ol class="how">
    <li>One person makes a folder in Google Drive and shares it with the group as Editors.</li>
    <li>Everyone else opens it on drive.google.com and chooses Organize, then Add shortcut, then My Drive.</li>
    <li>Everyone installs <a href="https://www.google.com/drive/download/" target="_blank" rel="noreferrer">Google Drive for desktop</a> and signs in.</li>
    <li>Open the folder in File Explorer, copy the path from the address bar, and paste it above.</li>
  </ol><p>OneDrive, Dropbox and network folders work the same way. Use a separate folder for each group.</p></details>`;

async function pollMeta() {
  if (updating || !state || !$("metaStatus")) return;
  const active = state.meta.busy,
    m = await api("meta").catch(() => null);
  if (!m) return;
  state.meta = m;
  if (!$("metaStatus")) return;
  if ($("metaStatus").textContent !== metaStatus(m)) $("metaStatus").textContent = metaStatus(m);
  if ($("metaNames")) $("metaNames").textContent = m.names.join(", ") || "None yet";
  $("updateMeta").disabled = m.busy;
  $("updateMeta").textContent = m.busy ? "Updating decks…" : "Update decks";
  if (active && !m.busy && tab !== "settings" && !$("dlg").open) await load();
}

/* Feedback -------------------------------------------------------------- */

let timer;
function note(message) {
  clearTimeout(timer);
  // Anything outside an open dialog is inert, so the message moves inside it.
  const toast = $("toast"),
    home = $("ask").open ? $("ask") : $("dlg").open ? $("dlg") : document.body;
  if (toast.parentNode !== home) home.append(toast);
  toast.textContent = message;
  timer = setTimeout(() => (toast.textContent = ""), Math.max(5000, message.length * 70));
}

function alertBar(message, act, label) {
  $("alert").hidden = !message;
  const html = message
    ? `<span>${E(message)}</span><button data-act="${act}">${label}</button>`
    : "";
  if ($("alert").dataset.html !== html) {
    $("alert").dataset.html = html;
    $("alert").innerHTML = html;
  }
}

// The tracker reports one line of text; problems move to the bar below the header.
function showStatus(text) {
  const setupProblem = text.match(/^Check setup: (.*)/s),
    lost = text.match(/could not be saved: (\d+)/);
  $("status").textContent = setupProblem
    ? "Not tracking"
    : text.split(" · ").slice(0, 2).join(", ") +
      (lost ? `, ${plural(+lost[1], "match", "matches")} not saved` : "");
  $("status").title = text;
  if (setupProblem)
    alertBar("PostBoard can't read your Arena matches. " + setupProblem[1], "goSettings", "Open settings");
  else alertBar("");
}

function ask({ title, body = "", action, danger }) {
  const d = $("ask");
  d.innerHTML = `<form method="dialog" class="stack"><h2 id="askTitle">${title}</h2>${body}
    <div class="actions"><button value="" formnovalidate>Cancel</button><button value="yes" class="${danger ? "danger" : "primary"}">${action}</button></div></form>`;
  d.returnValue = "";
  d.showModal();
  d.querySelector("input")?.select();
  return new Promise((done) => {
    d.onclose = () => {
      if ($("toast").parentNode === d) document.body.append($("toast"));
      done(d.returnValue === "yes");
    };
  });
}

// Runs one action, locks its button, and puts any problem where it happened.
async function run(el, fn, slot) {
  if (el?.getAttribute("aria-busy")) return;
  const place = slot && $(slot);
  if (place) place.textContent = "";
  el?.setAttribute("aria-busy", "true");
  try {
    await fn(el);
  } catch (e) {
    if (slot && $(slot)) $(slot).textContent = e.message;
    else note(e.message);
  } finally {
    el?.removeAttribute("aria-busy");
  }
}

/* Updates --------------------------------------------------------------- */

function showUpdate(u) {
  if (state) state.update = u;
  const busy = u.busy || updating;
  $("updateNow").hidden = !u.latest;
  $("updateNow").disabled = busy;
  $("updateNow").textContent = busy ? "Updating…" : "Update to " + u.latest;
  if ($("updateStatus")) $("updateStatus").textContent = updateStatus(u);
}
function updateStatus(u) {
  if (!u.version)
    return "This copy wasn't built from a release, so it doesn't check for updates.";
  return `Version ${u.version}. ${
    u.message ||
    (u.latest
      ? `PostBoard ${u.latest} is available.`
      : "PostBoard checks for updates every six hours.")
  }`;
}
async function installUpdate() {
  if (updating) return;
  updating = true;
  const end = Date.now() + 600000;
  try {
    showUpdate(await api("update"));
    // PostBoard goes away and comes back with a new token when it is done.
    while (Date.now() < end) {
      await new Promise((r) => setTimeout(r, 1500));
      let page;
      try {
        page = await (await fetch("/", { cache: "no-store" })).text();
      } catch {
        $("status").textContent = "Restarting PostBoard…";
        continue;
      }
      if (!page.includes(TOKEN)) return location.reload();
      const u = await api("updates").catch(() => null);
      if (!u) continue;
      state.update = u;
      $("status").textContent = u.message;
      if (!u.busy) throw Error(u.message);
    }
    throw Error("The update didn't finish. Open PostBoard from the Start menu.");
  } finally {
    updating = false;
    showUpdate({ ...state.update, busy: false });
  }
}

/* Match review ---------------------------------------------------------- */

async function openMatch(i) {
  clearInterval(clock);
  const x = state.rows[i],
    seats = state.rows.filter((y) => y.id === x.id);
  current = await api("match", { id: x.id, seat: x.seat });
  const read = x.read,
    changes = current.changes || [];
  $("detail").innerHTML = `<header>
      <div><h2 id="dlgTitle">${result(x)}${UNREAD.includes(x.arch) ? ", opponent's deck " + E(x.arch.toLowerCase()) : " against " + foeLink(x.arch, x.deck)}</h2>
        <span class="quiet">${deckLink(x.list)}${x.kind === x.list ? "" : ", " + deckLink(x.kind, "archetype")}, ${E(x.format)}, ${when(x.date, true)}</span></div>
      <button class="icon" data-act="close" aria-label="Close review" title="Close">${icon("close")}</button></header>
    <div class="body">
      ${
        seats.length > 1
          ? `<div class="actions" style="margin-bottom:var(--s4)"><span class="quiet">Seen from</span><div class="segmented" role="group" aria-label="Seen from">${seats
              .map(
                (y) =>
                  `<button data-act="open" data-i="${y.i}" aria-pressed="${x === y}">${y.local ? "Your seat" : E(y.author) + "'s seat"}</button>`,
              )
              .join("")}</div></div>`
          : ""
      }
      <div class="head"><div class="segmented" role="group" aria-label="Game">${current.games
        .map(
          (g, n) =>
            `<button id="game-${n}" data-act="game" data-n="${n}" aria-pressed="false">${tile(g, n)}<span>Game ${n + 1}<span class="sr"> ${g.win ? "won" : "lost"}</span>, ${
              g.play === null ? "seat unknown" : g.play ? "on the play" : "on the draw"
            }</span></button>`,
        )
        .join("")}</div>
        <div class="actions">${
          x.arch === "Pending" ? '<button data-act="assign">Name from saved decks</button>' : ""
        }<button id="rename" data-act="rename">Change opponent's deck</button><button id="reformat" data-act="reformat">${x.format === UNKNOWN ? "Set the format" : "Change format"}</button></div></div>
      <p id="nameError" class="problem" role="alert"></p>
      <div id="game"></div>
      <details class="block"><summary>Deck list and how the opponent was named</summary><div class="evidence">
        <div><h3>Main deck</h3>${deckLines(current.main)}</div>
        <div><h3>Sideboard</h3>${deckLines(current.side)}</div>
        <div><h3>Opponent's deck</h3><ul class="plain"><li>After game 1: ${E(x.first)}</li><li>After the match: ${E(x.arch)}</li></ul>${
          read?.scores?.length
            ? `<h3 style="margin-top:var(--s4)">Closest decks</h3><ul class="plain">${read.scores
                .slice(0, 3)
                .map((t) => `<li>${E(t[1])}, ${Number(t[0]).toFixed(2)} points</li>`)
                .join("")}</ul><p class="note">${E(read.period.split(" · ").join(", "))}</p>`
            : ""
        }${
          changes.length
            ? `<h3 style="margin-top:var(--s4)">Your changes</h3><ul class="plain">${changes
                .map(([at, from, to]) => `<li>${day(at)}: ${E(from)} to ${E(to)}</li>`)
                .join("")}</ul>`
            : ""
        }</div>
        <div><h3>Match</h3><ul class="plain"><li>Event: ${E(x.event)}</li><li>Deck: ${E(x.ver)}</li><li class="quiet small">${E(x.id)}</li></ul></div>
      </div></details>
    </div>`;
  if (!$("dlg").open) $("dlg").showModal();
  $("dlg").scrollTop = 0;
  showGame(0);
}
const deckLines = (d) =>
  `<ul class="decklist">${
    entries(d)
      .map(([k, v]) => `<li><b>${v}</b><span>${cardName(k)}</span></li>`)
      .join("") || "<li>None</li>"
  }</ul>`;

const nameList = (names) =>
  `<datalist id="names">${names.map((n) => `<option value="${E(n)}"></option>`).join("")}</datalist>`;

async function rename(assign) {
  const x = state.rows.find((y) => y.id === current.id && y.seat === current.seat);
  let name = "";
  if (!assign) {
    const names = distinct([
      ...(x.format === "Standard" ? state.meta.names : []),
      ...state.rows.filter((y) => y.format === x.format).map((y) => y.arch).filter((a) => !UNREAD.includes(a)),
    ]).sort();
    const ok = await ask({
      title: "Change opponent's deck",
      body: `<label class="field"><span>Deck name</span><input id="newName" list="names" required maxlength="200" autocomplete="off" value="${E(x.arch)}" /></label>${nameList(names)}`,
      action: "Save name",
    });
    name = $("newName").value.trim();
    if (!ok || !name || name === x.arch) return;
  }
  const saved = await api(assign ? "assign" : "correct", { name, id: x.id, seat: x.seat });
  await load();
  await openMatch(state.rows.findIndex((y) => y.id === x.id && y.seat === x.seat));
  $("rename").focus();
  note("Opponent's deck saved as " + saved);
}

async function reformat() {
  const x = state.rows.find((y) => y.id === current.id && y.seat === current.seat),
    // The same rule as format_key() in app.py.
    alone = /^(direct|unknown$)/i.test(x.event),
    same = distinct(state.rows.filter((y) => y.event === x.event).map((y) => y.id));
  const ok = await ask({
    title: "Which format was this?",
    body: `<label class="field"><span>Format</span><select id="newFormat">${x.format === UNKNOWN ? '<option value="">Choose a format</option>' : ""}${state.formats
      .map((f) => `<option${f === x.format ? " selected" : ""}>${f}</option>`)
      .join("")}</select>
      <small>${
        alone
          ? "This changes only this match, because Arena doesn't say which format a direct challenge used."
          : `This changes every match from the same Arena event, ${E(x.event)}${same.length > 1 ? `: ${same.length.toLocaleString()} matches` : ""}.`
      }</small></label>`,
    action: "Save format",
  });
  const name = $("newFormat").value;
  if (!ok || !name || name === x.format) return;
  await api("format", { name, id: x.id, seat: x.seat });
  showFormat(name);
  await load();
  await openMatch(state.rows.findIndex((y) => y.id === x.id && y.seat === x.seat));
  $("reformat").focus();
  note("Format saved as " + name);
}

/* Replay ---------------------------------------------------------------- */

// What the card's owner did, and what happened to a card whoever caused it.
const DID = {
    CastSpell: "cast",
    PlayLand: "played",
    Draw: "drew",
    Discard: "discarded",
    Mill: "milled",
    Sacrifice: "sacrificed",
    Surveil: "surveilled",
    Warp: "warped in",
  },
  BEFELL = {
    Resolve: "resolved",
    Destroy: "was destroyed",
    Exile: "was exiled",
    Countered: "was countered",
    Return: "was returned",
    Put: "was moved by an effect",
    SBA_Damage: "died to damage",
    SBA_Deathtouch: "died to deathtouch",
    SBA_ZeroToughness: "died with no toughness",
    SBA_ZeroLoyalty: "ran out of loyalty",
    SBA_LegendRule: "was lost to the legend rule",
    SBA_UnattachedAura: "fell off",
  };
function eventText([action, card, owner], n = 1) {
  const hidden = /^[#?]/.test(card),
    many = n > 1 ? ` ×${n}` : "";
  // Only the opponent's draws are hidden from this seat.
  if (hidden)
    return action === "Draw" ? `Opponent drew ${n > 1 ? n + " cards" : "a card"}` : "";
  return owner && DID[action]
    ? `${owner === 1 ? "You" : "Opponent"} ${DID[action]} <b data-peek="${E(card)}">${E(card)}</b>${many}`
    : `<b data-peek="${E(card)}">${E(card)}</b>${many} ${E(
        BEFELL[action] || action.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ").toLowerCase(),
      )}`;
}

// The game as steps worth looking at. Arena also logs moments where nothing visible changes.
function steps(frames) {
  const cast = new Set(),
    out = [];
  for (const f of frames) {
    for (const [action, c] of f.events) if (action === "CastSpell" || action === "Warp") cast.add(c);
    for (const c of cast) if (!f.stack.includes(c)) cast.delete(c);
    // Older recordings gave abilities another card's name, so only trust spells that were cast.
    const stack = f.stack.map((c) =>
        cast.has(c) ? { c } : { c: (c.match(/^(.*) ability$/) || [])[1] || "", ability: true },
      ),
      last = out.at(-1),
      look = JSON.stringify([f.turn, f.active, f.life, f.hand, f.foe, f.board]);
    if (last && !f.events.length && look === last.look) {
      if (f.tapped) last.tapped = f.tapped;
      continue;
    }
    if (!last && !f.hand.length && !f.events.length && frames.length > 1) continue;
    const said = groups(f.events, (e) => JSON.stringify(e))
        .map(([, a]) => eventText(a[0], a.length))
        .filter(Boolean),
      swing = last ? f.life.map((v, i) => v - last.life[i]) : [0, 0];
    swing.forEach((d, i) => {
      if (d) said.push(`${i ? "Opponent" : "You"} ${d < 0 ? "lost" : "gained"} ${Math.abs(d)} life`);
    });
    if (!said.length && last) {
      const fresh = f.board.flatMap((b, i) => extra(b, last.board[i]));
      if (fresh.length) said.push("Now in play: " + distinct(fresh).map(E).join(", "));
    }
    // The cast is already listed, so a plain "resolved" adds nothing to the log.
    out.push({ ...f, stack, look, swing, said, log: said.filter((t) => !t.endsWith("</b> resolved")) });
  }
  return out;
}
// Cards in a that b doesn't have as many of.
function extra(a, b) {
  const left = [...b];
  return a.filter((c) => {
    const i = left.indexOf(c);
    if (i >= 0) left.splice(i, 1);
    return i < 0;
  });
}

const scan = (c) => (info[c]?.scan ? `/card/${info[c].scan}` : ""),
  // One spot on the table. Copies of a card lie on each other, as they would in play.
  spot = (c, { n = 1, live, tapped, tag } = {}) =>
    `<li class="spot${live ? " live" : ""}${tapped ? " tapped" : ""}" style="--more:${Math.min(n, 4) - 1}"><button data-card="${E(c)}" aria-label="${E((c || "Unknown card") + (n > 1 ? `, ${n} copies` : "") + (tapped ? ", tapped" : ""))}">${Array.from(
      { length: Math.min(n, 4) },
      (_, k) =>
        `<span class="face" style="--k:${k}"><span>${E(c || tag)}</span>${scan(c) ? `<img src="${scan(c)}" alt="" />` : ""}</span>`,
    ).join("")}${n > 1 ? `<b class="n">${n}</b>` : ""}${tag ? `<b class="tag">${tag}</b>` : ""}</button></li>`,
  spread = (list, live = []) =>
    list.length
      ? `<ul class="spread">${groups(list, (c) => c)
          .map(([c, a]) => spot(c, { n: a.length, live: live.includes(c) }))
          .join("")}</ul>`
      : '<p class="quiet">None</p>',
  // Tokens Scryfall can't place are nearly always creatures, apart from these.
  THING = /^(Treasure|Clue|Food|Blood|Map|Gold|Junk|Powerstone|Lander|Mutagen)$/,
  rowOf = (c) => {
    const type = info[c]?.type.split(" // ")[0] || (THING.test(c) ? "Artifact" : "Creature");
    return type.includes("Creature") ? "front" : type.includes("Land") ? "land" : "rest";
  };

function lifeChart(frames) {
  const n = Math.max(1, frames.length - 1),
    top = Math.max(20, ...frames.flatMap((f) => f.life)),
    y = (v) => (100 - (100 * Math.max(0, v)) / top).toFixed(1),
    path = (who) =>
      frames.map((f, i) => (i ? `H${i}V${y(f.life[who])}` : `M0 ${y(f.life[who])}`)).join(""),
    turns = frames.flatMap((f, i) => (i && f.turn !== frames[i - 1].turn ? [i] : []));
  return `<svg viewBox="0 0 ${n} 100" preserveAspectRatio="none" role="img" aria-label="Life totals through the game">${turns
    .map((i) => `<line x1="${i}" x2="${i}" y1="0" y2="100" />`)
    .join("")}<path class="foe" d="${path(1)}" /><path d="${path(0)}" /><line id="now" y1="0" y2="100" x1="0" x2="0" /></svg>`;
}

function showGame(n) {
  clearInterval(clock);
  const g = current.games[n],
    frames = steps(g.frames),
    names = distinct([
      ...g.seen,
      ...g.kept,
      ...g.offers.flat(),
      ...frames.flatMap((f) => [...f.hand, ...f.board.flat(), ...f.stack.map((s) => s.c)]),
    ]).filter(Boolean);
  document
    .querySelectorAll("[data-act=game]")
    .forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.n === n)));
  const swapped = Object.keys(g.boardin).length + Object.keys(g.boardout).length;
  $("game").innerHTML = `${
    frames.length
      ? `<div class="replay"><div class="play">
        <div id="table" class="stage"></div>
        <div class="scrub">${lifeChart(frames)}
          <input type="range" id="slider" min="0" max="${frames.length - 1}" value="0" aria-label="Position in the game" /></div>
        <div class="transport"><button id="prev" class="icon" aria-label="Previous step" title="Previous step">${icon("prev")}</button><button id="play">Play</button><button id="next" class="icon" aria-label="Next step" title="Next step">${icon("next")}</button>
          <span id="frame"></span>
          <div class="legend" aria-hidden="true"><span>Your life</span><span class="foe">Opponent's life</span></div></div></div>
        <aside><h3>Play by play</h3><ol id="log" class="log" tabindex="0" aria-label="Play by play">${frames
          .map((f, i) => {
            const turn = f.turn !== frames[i - 1]?.turn;
            return `${
              turn
                ? `<li class="turn"><button data-step="${i}">${f.turn ? `Turn ${f.turn}, ${f.active === 1 ? "you" : "opponent"}` : "Opening hands"}</button></li>`
                : ""
            }${f.log.length ? `<li><button data-step="${i}">${f.log.join("<br />")}</button></li>` : ""}`;
          })
          .join("")}</ol></aside></div>
        <p class="note">Rebuilt from what your seat could see. Cards sit with their owner, even when the other player controls them. Point at a card to read it.</p>`
      : `<div class="empty"><h3>No replay for this game</h3><p class="quiet">Shared files leave out hands and replays unless your friend includes them.</p></div>`
  }<div class="game">
      ${n ? `<section><h3>Sideboarding</h3>${swapped ? swap(g) : '<p class="quiet">No sideboard changes.</p>'}</section>` : ""}
      <section id="opening"></section>
      <section id="shown"></section></div>
    <div id="zoom" class="zoom" hidden></div>`;
  const extras = () => {
    $("opening").innerHTML = g.kept.length
      ? `<h3>Opening hand</h3>${g.offers
          .slice(0, -1)
          .map((a, i) => `<p class="quiet">${i ? "Mulligan " + i : "First seven"}, sent back</p>${spread(a)}`)
          .join("")}${g.offers.length > 1 ? `<p class="quiet">Kept ${g.kept.length}</p>` : ""}${spread(g.kept)}`
      : "";
    $("shown").innerHTML = `<h3>Cards the opponent showed</h3>${spread(g.seen)}`;
  };
  let paint = () => {};
  extras();
  learn(names).then((got) => {
    if (!$("table") && !$("shown")) return;
    // Fetch the pictures now, so cards don't pop in while it plays.
    for (const c of names) if (scan(c)) new Image().src = scan(c);
    if (got && current.games[n] === g) {
      extras();
      paint();
    }
  });
  if (!frames.length) return;
  const s = $("slider"),
    b = $("play"),
    log = $("log"),
    // Permanents keep their place: first to arrive stays leftmost.
    place = new Map(),
    stop = () => {
      clearInterval(clock);
      b.textContent = "Play";
    };
  for (const f of frames) for (const c of [...f.board[0], ...f.board[1]]) if (!place.has(c)) place.set(c, place.size);
  const permanents = (f, who, live) => {
    const all = f.board[who].map((c, i) => ({ c, tapped: !!f.tapped?.[who].includes(i) })),
      row = (kind) =>
        `<ul class="row ${kind}">${groups(
          all.filter((p) => rowOf(p.c) === kind).sort((p, q) => place.get(p.c) - place.get(q.c) || p.tapped - q.tapped),
          (p) => p.c + p.tapped,
        )
          .map(([, a]) => spot(a[0].c, { n: a.length, live: live.includes(a[0].c), tapped: a[0].tapped }))
          .join("")}</ul>`,
      back = `<div class="back-row">${row("land")}${row("rest")}</div>`;
    return who ? back + row("front") : row("front") + back;
  };
  paint = () => {
    const i = +s.value,
      f = frames[i],
      live = f.events.map((e) => e[1]),
      seat = (who, name) =>
        `<div class="seat${f.active === who + 1 ? " active" : ""}"><span>${name}</span><b>${E(f.life[who])}<span class="sr"> life</span></b>${
          f.swing[who]
            ? `<i class="${f.swing[who] < 0 ? "bad" : "good"}">${f.swing[who] < 0 ? "−" : "+"}${Math.abs(f.swing[who])}</i>`
            : ""
        }</div>`;
    s.setAttribute("aria-valuetext", `Turn ${f.turn}, step ${i + 1} of ${frames.length}`);
    $("now").setAttribute("x1", i);
    $("now").setAttribute("x2", i);
    $("frame").textContent = `${f.turn ? `Turn ${f.turn}, ${f.active === 1 ? "yours" : "opponent's"}` : "Opening hands"}. Step ${i + 1} of ${frames.length}`;
    $("table").innerHTML = `<div class="half foe${f.active === 2 ? " active" : ""}">${seat(1, "Opponent")}
        <div class="hand backs" role="img" aria-label="${plural(f.foe, "card")} in the opponent's hand">${"<i></i>".repeat(Math.min(f.foe, 12))}</div>
        ${permanents(f, 1, live)}</div>
      <p class="call"><span>${f.said.join(". ") || (i && f.turn !== frames[i - 1].turn ? `Turn ${f.turn} begins` : i ? "" : "Opening hands")}</span></p>
      <div class="half${f.active === 1 ? " active" : ""}">${permanents(f, 0, live)}${seat(0, "You")}
        <ul class="hand" aria-label="Your hand">${f.hand.map((c) => spot(c, { live: live.includes(c) })).join("")}</ul></div>
      ${
        f.stack.length
          ? `<ul class="onstack" aria-label="On the stack">${groups(f.stack, (x) => x.c + !!x.ability)
              .map(([, [x, ...more]]) =>
                x.c
                  ? spot(x.c, { n: more.length + 1, live: true, tag: x.ability ? "Ability" : "" })
                  : `<li>${more.length ? more.length + 1 + " abilities" : "Ability"} on the stack</li>`,
              )
              .join("")}</ul>`
          : ""
      }`;
    const now = [...log.querySelectorAll("[data-step]")].filter((x) => +x.dataset.step <= i).at(-1);
    log.querySelector("[aria-current]")?.removeAttribute("aria-current");
    if (now) {
      now.setAttribute("aria-current", "step");
      const top = now.offsetTop - log.offsetTop;
      if (top < log.scrollTop || top + now.offsetHeight > log.scrollTop + log.clientHeight)
        log.scrollTop = top - log.clientHeight / 2;
    }
    $("prev").disabled = i === 0;
    $("next").disabled = i === frames.length - 1;
    if (i === frames.length - 1) stop();
  };
  const step = (by) => {
    s.value = +s.value + by;
    paint();
  };
  s.oninput = paint;
  $("prev").onclick = () => step(-1);
  $("next").onclick = () => step(1);
  log.onclick = (e) => {
    const to = e.target.closest("[data-step]");
    if (!to) return;
    stop();
    s.value = to.dataset.step;
    paint();
  };
  b.onclick = () => {
    if (b.textContent === "Pause") return stop();
    if (+s.value === frames.length - 1) s.value = 0;
    b.textContent = "Pause";
    paint();
    clock = setInterval(() => step(1), 1000);
  };
  paint();
}

// A card under the pointer or keyboard focus is shown large enough to read.
function zoom(el) {
  const box = $("zoom"),
    c = el?.dataset.card;
  if (!box) return;
  box.hidden = !c || !scan(c);
  if (box.hidden) return;
  box.innerHTML = `<img src="${scan(c)}" alt="" />`;
  // Keep clear of the card itself.
  const at = el.getBoundingClientRect();
  box.classList.toggle("left", at.left > innerWidth / 2);
}
for (const [on, off] of [
  ["pointerover", "pointerout"],
  ["focusin", "focusout"],
]) {
  $("dlg").addEventListener(on, (e) => {
    const el = e.target.closest?.("[data-card]");
    if (el && (on !== "focusin" || el.matches(":focus-visible"))) zoom(el);
  });
  $("dlg").addEventListener(off, (e) => e.target.closest?.("[data-card]") && zoom());
}
new MutationObserver(() => rove($("dlg"))).observe($("dlg"), { childList: true, subtree: true });
// A picture that can't load leaves the card's name showing.
document.addEventListener("error", (e) => e.target.matches?.(".face img, .peek img") && e.target.remove(), true);

/* Actions --------------------------------------------------------------- */

async function send(rows) {
  const ids = rows.filter((x) => x.local).map((x) => x.id),
    x = await api("export", { ids, full: $("full").checked }),
    el = document.createElement("a");
  el.href = URL.createObjectURL(new Blob([JSON.stringify(x)], { type: "application/json" }));
  el.download = "PostBoard-" + ids.length + "-matches.json";
  el.click();
  setTimeout(() => URL.revokeObjectURL(el.href), 5000);
  note("Exported " + plural(ids.length, "match", "matches"));
}

const actions = {
  skip: () => $("view").focus(),
  refresh: () => load(),
  goSettings: () => (location.hash = "settings"),
  open: (el) => openMatch(+el.dataset.i),
  close: () => $("dlg").close(),
  game: (el) => showGame(+el.dataset.n),
  rename: () => rename(false),
  reformat,
  assign: () => rename(true),
  installUpdate,
  async unshare(el) {
    const g = state.share.groups[+el.dataset.i];
    const ok = await ask({
      title: "Leave this group?",
      body: "<p>PostBoard removes your matches from the folder and stops reading it. Friends keep the matches they already have, and you keep theirs.</p>",
      action: "Leave group",
      danger: true,
    });
    if (!ok) return;
    const r = await api("unshare", { folder: g.folder });
    await load();
    note(r.removed ? "You left the group" : "You left the group, but the folder couldn't be opened. Delete your PostBoard file from it yourself.");
  },
  exportAll: () => send(state.rows),
  exportSome: () => send(pool),
  sort(el) {
    const { table, col, asc } = el.dataset;
    sorts[table] = { col: +col, asc: asc === "true" };
    render();
  },
  more() {
    limit += PAGE;
    render();
  },
  clear() {
    if (tab in DECK) pick = { ...pick, version: ALL.version, opp: ALL.opp };
    else {
      scope = "Personal";
      pick = { ...ALL };
    }
    render();
    $(tab in DECK ? "f-opp" : "f-scope")?.focus();
  },
  deck(el) {
    openDeck(el.dataset.deck, el.dataset.by);
    go("overview");
  },
  async archetype(el) {
    const x = state.rows[+el.dataset.i],
      names = distinct([
        ...(x.format === "Standard" ? state.meta.names : []),
        ...state.rows.filter((y) => y.format === x.format).flatMap((y) => [y.arch, y.own]).filter((a) => a && !UNREAD.includes(a)),
      ]).sort();
    const ok = await ask({
      title: "Change archetype for " + E(x.list),
      body: `<label class="field"><span>Archetype</span><input id="newName" list="names" maxlength="200" autocomplete="off" value="${E(x.kind)}" />
        <small>Decks with the same archetype are combined under Archetypes. Leave this empty to match the deck with MTGDecks.</small></label>${nameList(names)}`,
      action: "Save archetype",
    });
    if (!ok) return;
    const saved = await api("archetype", { author: x.author, deck: x.title, name: $("newName").value });
    await load();
    $("archetype")?.focus();
    note(`${x.list} now counts as ${saved}`);
  },
  version(el) {
    pick.version = pick.version === el.dataset.v ? ALL.version : el.dataset.v;
    pick.opp = ALL.opp;
    render();
  },
  async copyDeck(el) {
    const x = state.rows[+el.dataset.i],
      lines = (d) => inCurve(d).map(([c, n]) => `${n} ${c}`);
    await navigator.clipboard.writeText(
      ["Deck", ...lines(x.main), "", "Sideboard", ...lines(x.side)].join("\n"),
    );
    note("Deck copied. In Arena, open Decks and choose Import.");
  },
  against(el) {
    pick.opp = el.dataset.opp;
    go("overview");
  },
  across(el) {
    const box = document.querySelector(".matrix .scroll"),
      // Leaves the last column in view, so you can see where you were.
      step = box.clientWidth - box.querySelector("thead th").offsetWidth - 80;
    box.scrollBy({
      left: el.dataset.way * Math.max(step, 80),
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
  },
  measure(el) {
    measure = el.dataset.measure;
    render();
  },
  dig(el) {
    const { deck, opp } = el.dataset;
    openDeck(deck);
    if (opp !== EVERY) pick.opp = opp;
    go(opp === EVERY ? "matchups" : "overview");
  },
  digAll(el) {
    arrive = { opp: el.dataset.opp };
    location.hash = "all";
  },
  earlyRetry() {
    earlyFor = null;
    earlyError = "";
    render();
  },
  early(el) {
    by3[el.dataset.key] = el.dataset.v;
    if (el.dataset.key === "turn") by3.open = "";
    render();
  },
  seat(el) {
    seat = el.dataset.seat;
    render();
  },
  plan(el) {
    plan = el.dataset.plan;
    if (pick.opp !== ALL.opp) pick.opp = plan;
    render();
  },
  async refreshMeta() {
    $("updateMeta").disabled = true;
    try {
      await api("refresh");
      await pollMeta();
    } catch (e) {
      if ($("updateMeta")) $("updateMeta").disabled = false;
      throw e;
    }
  },
  async checkUpdate() {
    try {
      showUpdate(await api("updates", { check: true }));
    } catch (e) {
      throw Error("Couldn't check for updates. " + e.message);
    }
  },
  async shutdown() {
    const ok = await ask({
      title: "Stop PostBoard?",
      body: "<p>Matches you play while it's stopped are picked up next time, if Arena still has their logs.</p>",
      action: "Stop PostBoard",
      danger: true,
    });
    if (!ok) return;
    await api("stop");
    clearInterval(auto);
    clearInterval(meta);
    document.body.innerHTML = `<main><div class="setup"><h1>PostBoard is stopped</h1><p class="quiet">Open it from the Start menu to track matches again. You can close this tab.</p></div></main>`;
  },
};

const changes = {
  filter(el) {
    const { key } = el.dataset;
    if (key === "scope") scope = el.value;
    else if (key === "format") showFormat(el.value);
    else if (key === "across") group((across = el.value));
    else if (key === "order") order = el.value;
    else pick[key] = el.value;
    if (key === "deck") pick.version = ALL.version;
    limit = PAGE;
    render();
  },
  async startup(el) {
    try {
      state.startup = await api("startup", { on: el.checked });
    } catch (e) {
      el.checked = !el.checked;
      throw e;
    }
    note(
      state.startup.on
        ? "PostBoard will start when you sign in"
        : "PostBoard will no longer start when you sign in",
    );
    if (state.startup.on && state.startup.blocked) render();
  },
  async overlay(el) {
    try {
      state.overlay = await api("overlay", { on: el.checked });
    } catch (e) {
      el.checked = !el.checked;
      throw e;
    }
    note(state.overlay.on ? "The button shows while Arena is in front, between matches" : "The button over Arena is off");
  },
};

const submits = {
  configure: [
    "configError",
    async () => {
      const first = !state.config.player;
      await api("config", {
        player: $("player").value.trim().replace(/#\d+$/, ""),
        folder: $("folder").value,
      });
      if (first && tab !== "decks") location.hash = "decks";
      await load();
      note(first ? "Tracking started" : "Tracking settings saved");
    },
  ],
  syncNow: [
    "syncError",
    async () => {
      const message = await api("sync", { day: $("day").value });
      await load();
      note(message);
    },
  ],
  share: [
    "shareError",
    async () => {
      const before = state.share.groups.length;
      state.share = await api("share", {
        name: $("shareName").value,
        folder: $("shareFolder").value,
        full: $("shareFull").checked,
      });
      await load();
      note(state.share.groups.length > before ? "Sharing with this group" : "Sharing settings saved");
    },
  ],
  receive: [
    "importError",
    async () => {
      const f = $("file").files[0];
      if (f.size >= 99000000)
        throw Error("That file is over 99 MB. Ask for a smaller export, one deck at a time.");
      let data;
      try {
        data = JSON.parse(await f.text());
      } catch {
        throw Error("That file isn't a PostBoard export. Choose the .json file your friend exported.");
      }
      const r = await api("import", { data, author: $("alias").value }),
        added = (r["new matches"] || 0) + (r["added or upgraded perspectives"] || 0),
        parts = [
          plural(added, "match", "matches") + " imported",
          r["replay upgrades"] && plural(r["replay upgrades"], "replay") + " added",
          r.duplicates && r.duplicates + " already here",
        ].filter(Boolean);
      await load();
      note(parts.join(", "));
    },
  ],
};

const SLOTS = { checkUpdate: "updateError", assign: "nameError", rename: "nameError" };

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-act]");
  if (!el) return;
  if (el.dataset.act === "skip") e.preventDefault();
  run(el, actions[el.dataset.act], SLOTS[el.dataset.act]);
});
document.addEventListener("change", (e) => {
  const act = changes[e.target.dataset.change];
  if (act) run(e.target, act);
});
document.addEventListener("input", (e) => {
  if (e.target.dataset.input !== "search") return;
  search = e.target.value;
  render();
});
document.addEventListener("submit", (e) => {
  const form = e.target.dataset.submit;
  if (!form) return;
  e.preventDefault();
  const [slot, fn] = submits[form];
  run(e.submitter, fn, slot);
});

function route() {
  const next = location.hash.slice(1);
  // What was typed on one page means nothing on the next.
  if (next !== tab) search = "";
  tab = next in TABS ? next : "decks";
  if (tab === "matrix") group(across);
  else if (tab === "archetypes") group("archetype");
  else if (tab in PAGES && tab !== "settings") group("deck");
  if (tab in PAGES && tab !== "settings") pick = { ...ALL, author: pick.author };
  if (arrive) pick = { ...pick, ...arrive };
  arrive = null;
  // Sideboard opens on the matchup you were looking at.
  if (tab === "sideboard" && pick.opp !== ALL.opp) plan = pick.opp;
  limit = PAGE;
  render();
  scrollTo(0, 0);
}
addEventListener("hashchange", route);
$("dlg").onclose = () => {
  clearInterval(clock);
  // Renaming redraws the list, so find the row again rather than trust the browser.
  $((tab === "overview" ? "recent-" : "matches-") + current.id)?.focus();
  if ($("toast").parentNode === $("dlg")) document.body.append($("toast"));
};

// Remember the open deck across a reload.
const DECK_KEY = "postboard-deck";
// Opens a page, even the one already showing.
function go(page) {
  if (location.hash === "#" + page) route();
  else location.hash = page;
}
const FORMAT_KEY = "postboard-format";
function showFormat(f) {
  format = f;
  try {
    sessionStorage.setItem(FORMAT_KEY, f);
  } catch {}
}
try {
  format = sessionStorage.getItem(FORMAT_KEY) || "";
} catch {}
function openDeck(name, kind = by) {
  if ($("dlg").open) $("dlg").close();
  group(kind);
  pick = { ...pick, deck: name, version: ALL.version, opp: ALL.opp };
  try {
    sessionStorage.setItem(DECK_KEY, JSON.stringify([kind, name]));
  } catch {}
}
try {
  [by, pick.deck] = JSON.parse(sessionStorage.getItem(DECK_KEY)) || [by, ALL.deck];
} catch {}

route();
load().catch((e) => note(e.message));
const auto = setInterval(() => !updating && load(true), 30000),
  meta = setInterval(pollMeta, 4000);
