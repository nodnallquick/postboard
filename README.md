# PostBoard

## Windows 10 or 11 (64-bit x64)

1. Download **[PostBoard.exe](https://github.com/nodnallquick/postboard/releases/latest/download/PostBoard.exe)**. No installer or separate Python download is needed.
2. Double-click **PostBoard.exe**. Follow the prompts in your browser.
3. Finish a match with Detailed Logs enabled. The tracker checks every 30 seconds.

Close the tab to keep tracking in the background. Double-click PostBoard.exe to reopen the dashboard or start tracking again after restarting Windows. To quit, choose **Settings & sharing → Stop tracker**.

To skip reopening it after every restart, turn on **Settings & sharing → Start PostBoard when I sign in to Windows**. It is off by default, needs no administrator rights, and starts the tracker in the background without opening a browser tab. Turning it off removes the startup entry.

To upgrade, stop the previous tracker first, then open the new PostBoard.exe once. If starting at sign-in is on, that also points it at the new file. Do the same if you move PostBoard.exe. Your history and settings stay in the original LanternArena data folder. Windows may show a warning because the executable is unsigned.

To uninstall, turn off starting at sign-in, stop the tracker, then delete PostBoard.exe. PostBoard has no uninstaller, so deleting the file first leaves an unused entry in Windows' startup list. To remove that entry, run `reg delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v PostBoard /f` in Command Prompt.

## Building on Windows

With Python 3.12, run `python -m pip install pyinstaller==6.16.0` and `python build_windows.py`. The script builds and tests `dist/PostBoard.exe` using temporary data. Stop any running tracker first.

## Running from source

A local, dependency-free Python 3.11+ tracker for two-player MTG Arena matches. Windows is the target. Keep Arena Detailed Logs enabled. No Arena log or player information is sent to MTGDecks.

## Run

1. Extract this directory. Double-click Start.bat or run `py -3 app.py` in PowerShell for diagnostics. The interface opens at http://127.0.0.1:8765/ . Closing the browser leaves the process running. Settings & sharing → Stop tracker shuts it down. Start it again after a reboot, or turn on starting at sign-in there.
2. Enter your display name without the numeric suffix and your MTGA_Data directory under Settings & sharing. Save & watch. The tracker checks local UTC_Log files in Logs recursively every 30 seconds and reads the latest Downloads/Raw/Raw_CardDatabase_*.mtga read-only, picking up a new one while running. Refresh after the first scan. The initial import can take several seconds. It requires both a completed match and the relevant detailed log messages. A missing or unsupported match may be skipped. The status line counts matches that could not be saved.
3. To import archived sessions, use a separate folder named MTGA_Data with Logs and Downloads/Raw subfolders, then return to the live path with the same player. Keep one player per data directory. Local SQLite and references live under %USERPROFILE%\LanternArena. Set LANTERN_HOME to use another folder. To combine that with starting at sign-in, set it as a Windows user environment variable. Back up that folder while stopped. Keep private files outside the source folder.
4. Use Matches → Review for each game's hands, sideboarding, event replay and manual corrections. The dashboard refreshes every 30 seconds outside Settings and Review. Times are UTC.

## Archetypes and plans

PostBoard uses [MTGDecks Standard](https://mtgdecks.net/Standard) **Last month** averages by default. The first update takes a few minutes. Open Matchups to see progress or update manually. PostBoard requests up to 24 leading archetypes, skips Rogue, and caches results locally for a week. Failed updates keep the previous cache. Sideboard evidence includes cards appearing in at least 10% of lists.

A successful sync reviews pending matches, including older ones, against current data. This is an estimate, not a historical metagame reconstruction. Review shows the reference date. Use Standard games for reliable results. Known non-Standard event names are skipped for online averages, but generic queue names can’t reliably identify format.

Optional fallback when monthly data is unavailable: put one user-authorized averaged Arena text list per archetype in References/YYYY-MM-DD_YYYY-MM-DD inside the data directory. Use 14 inclusive UTC dates ending on the match's start date. Example folder 2026-12-16_2026-12-29. File name is the archetype. Use Deck, quantity/name lines and optional Sideboard. At least two averages are needed. Sync files manually by end date or let today's folder load at startup and daily rollover.

The first assigned labels and evidence are saved per seat. Sync never rewrites them. Pending matches are checked in bulk on sync and can be corrected manually. Unknown and Ambiguous are abstentions. First-game evidence ignores sideboard-only cards. Full reads count sideboard-only hits at quarter weight. Observed cards may include generated cards. The matrix and guide use the saved full-match read, so they can include information learned later. Each guide groups exact swaps vs game one within a single build and matchup. It ranks plans by (wins + 2)/(games + 4) and suggests only plans seen in at least three unique matches. This is descriptive, not proof of causality. Pending and ambiguous groups do not generate recommendations.

## Sharing

Use Settings & sharing to export all personal matches or the current personal selection. Review JSON before sharing. This excludes friends' seats, names from the log roster, raw logs, credentials, and by default opening hands and replay frames. It still includes timestamps, UUIDs, deck names, lists, results, labels, opponent cards and swaps. Share only with consent. A full export reveals private card information. Import trusted PostBoard v1 JSON files under 99 MB using stable aliases. Split larger exports using deck/version filters. No sync server is needed.

A match UUID and seat identify one perspective. Shared views can be switched during review. Personal uses your seat. Shared uses imported seats only, optionally filtered by contributor. Combined picks your seat first, otherwise the lower available seat, before deck filtering. This prevents double counting in all metrics. Choose a contributor explicitly to inspect the other side of a mirror. Opposite outcomes must be complementary. A matching same-seat import can add omitted frames from the same contributor. Reimports otherwise skip duplicates. Your local observation supersedes a previously shared copy of the same seat. A match with only one recorded game, such as an early concession, still counts once.

## Limits

Tested with the supplied Standard BO3 log format. Other queues, client versions, disconnects, incomplete logs, draws and unusual deck formats may have missing or misidentified data. Deck titles are inferred from preceding summaries. Versions are grouped by exact main and side counts. Replay reconstructs logged state changes, not Arena rules or animations. It groups the battlefield by owner, not controller. Hidden choices, some tokens, attacks, targets and abilities may be missing. Mulligan offers use observed hand changes. This release does not perform automated strategic reviews. See HANDOFF.md.
