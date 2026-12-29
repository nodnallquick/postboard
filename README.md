# PostBoard

## Windows 10 or 11 (64-bit x64)

1. Download **[PostBoard-Setup.exe](https://github.com/nodnallquick/postboard/releases/latest/download/PostBoard-Setup.exe)** and run it. It needs no administrator rights or separate Python download. Windows may show a warning because the installer is unsigned.
2. PostBoard opens in your browser. Follow the prompts there.
3. Finish a match with Detailed Logs enabled. The tracker checks every 30 seconds.

Close the tab to keep tracking in the background. Open PostBoard from the Start menu to reopen the dashboard or start tracking again after restarting Windows. To quit, choose **Settings & sharing → Stop PostBoard**.

To skip reopening it after every restart, turn on **Settings & sharing → Start PostBoard when I sign in to Windows**. It is off by default, needs no administrator rights, and starts the tracker in the background without opening a browser tab. Turning it off removes the startup entry.

Between matches, a small PostBoard button sits low on the left of the MTG Arena window, above the friends icon. It hides while you play. Click it to open the dashboard, or drag it to move it along either side. It hides when you switch to another program. Turn it off with **Settings & sharing → Show a PostBoard button over Arena between matches**. To place itself and find an open dashboard, it looks at which windows are open. It never changes Arena.

PostBoard checks this repository's GitHub releases for updates when it starts and every six hours. The check sends no player or match information. When there is a new version, an **Update** button appears at the top of the dashboard. It downloads the installer, checks it against the checksum GitHub publishes, closes PostBoard, updates it and starts it again. You can also check from **Settings & sharing → Updates**, or run a newer PostBoard-Setup.exe yourself while PostBoard is running.

If you used an earlier PostBoard.exe download, run the installer once. It closes the running copy, and your history and settings stay in the original LanternArena data folder. You can then delete the old download. If starting at sign-in is on, it moves to the installed copy.

To uninstall, use Windows **Settings → Apps**. This also removes the sign-in entry. Your match history stays in the LanternArena folder until you delete it.

## Building on Windows

With Python 3.12, run `python -m pip install pyinstaller==6.16.0 truststore==0.10.5` and `python build_windows.py`. The script builds and tests `dist/PostBoard.exe` using temporary data. Stop any running tracker first. To build `dist/PostBoard-Setup.exe` too, install Inno Setup 6 and add a version, as in `python build_windows.py 0.5.0`. Builds without a version don't check for updates.

To release, run the **Windows release** workflow with a new version such as `v0.5.0`. It installs the build over the previous release while that is running, has it update itself, uninstalls it, and publishes only if all of that works. It also stores an expired certificate in Windows and confirms that update checks still work. `check_installer.py` and `check_certificates.py` hold those checks. Run them only on a disposable machine without PostBoard installed.

## Running from source

A local Python 3.11+ tracker for two-player MTG Arena matches. Windows is the target. It needs no other packages. If downloads fail with a certificate error, run `python -m pip install truststore==0.10.5`, which release builds include. Keep Arena Detailed Logs enabled. No Arena log or player information is sent to MTGDecks or Scryfall.

## Run

1. Extract this directory. Double-click Start.bat or run `py -3 app.py` in PowerShell for diagnostics. The interface opens at http://127.0.0.1:8765/ . Closing the browser leaves the process running. Settings & sharing → Stop PostBoard shuts it down. Start it again after a reboot, or turn on starting at sign-in there.
2. Enter your display name without the numeric suffix and your MTGA_Data directory under Settings & sharing. Choose **Start tracking**. The tracker checks local UTC_Log files in Logs recursively every 30 seconds and reads the latest Downloads/Raw/Raw_CardDatabase_*.mtga read-only, picking up a new one while running. Refresh after the first scan. The initial import can take several seconds. It requires both a completed match and the relevant detailed log messages. A missing or unsupported match may be skipped. The status line counts matches that could not be saved.
3. To import archived sessions, use a separate folder named MTGA_Data with Logs and Downloads/Raw subfolders, then return to the live path with the same player. Keep one player per data directory. Local SQLite and references live under %USERPROFILE%\LanternArena. Set LANTERN_HOME to use another folder. To combine that with starting at sign-in, set it as a Windows user environment variable. Back up that folder while stopped. Keep private files outside the source folder.
4. Choose a **Format** at the top. Every page counts only that format, and formats are never combined. PostBoard reads the format from the Arena queue you joined. Direct challenges and special events that don't say are kept under Unknown format, and you can set theirs in a match review. Pick a deck to see its overview, matchups, sideboard plans, matches, hands and list. All versions of a deck count together. To see one version alone, choose it under Deck list. Archetypes shows the same pages with every deck of an archetype combined. To correct a deck's archetype, open the deck and choose Change archetype. Sideboard suggests a plan for each opponent, with how sure PostBoard is, beside the plans you've used, and compares how each card does in game 1 and after sideboarding, with how sure PostBoard is, to help judge your swaps. Early turns shows mana spent against the opponent by turn 4, results by what you cast on turns 1 to 3, and draw odds beside results by copies seen. Hands also shows results by lands kept and which cards were left in hand. Choosing an opponent beside a deck's name shows only that matchup, and its Overview shows what that archetype casts on its first four turns. These read replays, so friends' games count there only if they share hands and replays. Matchup matrix compares your archetypes, or your decks, against every opponent; pick a cell to see that matchup, or type part of a name to total up matching opponents. All matches lists every deck's. Deck and archetype names open their pages, and card names show the card when you point at them. Open a match for each game's hands, sideboarding and replay, or to change the opponent's deck. The dashboard refreshes every 30 seconds outside Settings and match reviews. Match times are shown in your time zone. Files and reference dates use UTC.

## Archetypes and plans

PostBoard uses [MTGDecks Standard](https://mtgdecks.net/Standard) **Last month** averages by default. The first update takes a few minutes. Open Matchups to see progress or update manually. PostBoard requests up to 24 leading archetypes, skips Rogue, and caches results locally for a week. Failed updates keep the previous cache. Sideboard evidence includes cards appearing in at least 10% of lists.

A successful sync reviews pending matches, including older ones, against current data. This is an estimate, not a historical metagame reconstruction. The match review shows the reference date. Only Standard matches are compared with these averages. Opponents in other formats stay Pending until you name them in a match review.

Optional fallback when monthly data is unavailable: put one user-authorized averaged Arena text list per archetype in References/YYYY-MM-DD_YYYY-MM-DD inside the data directory. Use 14 inclusive UTC dates ending on the match's start date. Example folder 2026-12-16_2026-12-29. File name is the archetype. Use Deck, quantity/name lines and optional Sideboard. At least two averages are needed. Sync files manually by end date or let today's folder load at startup and daily rollover.

Your own decks are matched on their full main deck. A list takes the archetype whose average shares the most of its cards, weighted toward cards few archetypes play. It needs a weighted share of at least 35% and a 5 point lead. A list that misses that follows the other lists saved under the same deck name, or keeps its own name. Matches are saved per list, and a name set by hand always wins.

The first assigned labels and evidence are saved per seat. Sync never rewrites them. Pending matches are checked in bulk on sync and can be corrected manually. Unknown and Ambiguous are abstentions. First-game evidence ignores sideboard-only cards. Full reads count sideboard-only hits at quarter weight. Observed cards may include generated cards. The matrix and guide use the saved full-match read, so they can include information learned later. Each guide groups exact swaps vs game one within a matchup, across all versions of the deck or all decks of the archetype. It ranks plans you've tried by (wins + 2)/(games + 4). The suggested plan starts from the one you use most and changes up to three swaps, each only when your games make it at least 90% likely to be right. This is descriptive, not proof of causality. Pending and ambiguous groups do not generate recommendations.

## Card art

PostBoard gets card pictures, colors and mana costs from [Scryfall](https://scryfall.com). It sends only the names of cards in recorded decks and in the replays you open, asks once per card, and keeps the results in the data folder. Without a connection the dashboard works the same, minus the art.

## Sharing

To share with a group, everyone chooses the same synced folder under Settings & sharing, such as one in Google Drive for desktop, OneDrive or Dropbox. Each PostBoard writes one file there with its own matches, and reads the others within about a minute of them syncing. PostBoard never signs in to the drive, so whoever can open the folder can read the matches. Use one folder per group; you can be in several. Opening hands and replays are left out unless you include them. Leaving a group deletes your file from its folder. Matches already copied by friends stay with them.

Use Settings & sharing to export all personal matches or the current personal selection. Review JSON before sharing. This excludes friends' seats, names from the log roster, raw logs, credentials, and by default opening hands and replay frames. It still includes timestamps, UUIDs, deck names, lists, results, labels, opponent cards and swaps. Share only with consent. A full export reveals private card information. Import trusted PostBoard v1 JSON files under 99 MB using stable aliases. Split larger exports using deck/version filters. No sync server is needed.

A match UUID and seat identify one perspective. Shared views can be switched during review. Mine uses your seat. Friends uses imported seats only, optionally filtered by contributor. Everyone picks your seat first, otherwise the lower available seat, before deck filtering. This prevents double counting in all metrics. Choose a contributor explicitly to inspect the other side of a mirror. Opposite outcomes must be complementary. A matching same-seat import can add omitted frames from the same contributor. Reimports otherwise skip duplicates. Your local observation supersedes a previously shared copy of the same seat. A match with only one recorded game, such as an early concession, still counts once.

## Limits

Tested with the supplied Standard BO3 log format. Other queues, client versions, disconnects, incomplete logs, draws and unusual deck formats may have missing or misidentified data. Deck titles are inferred from preceding summaries. Versions are grouped by exact main and side counts. Replay reconstructs logged state changes, not Arena rules or animations. It groups the battlefield by owner, not controller. Tapped cards are recorded for matches saved from this version on. Hidden choices, some tokens, attacks, targets and abilities may be missing. Mulligan offers use observed hand changes. This release does not perform automated strategic reviews. See HANDOFF.md.
