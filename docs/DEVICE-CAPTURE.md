---
title: Device capture by hand
description: How to take a store screenshot from a running iOS Simulator with device-capture, in the simulator's own language, in another one, or in several languages in one run, and the checks only a real simulator can answer.
---

# Device capture by hand

`device-capture` takes a PNG from an iOS Simulator that is already running, into a folder you name. One picture per run, or, with `--language` and `--relaunch`, the app is restarted in another language first (stage 2), and with `--language` given more than once, one picture per language in one run (stage 3). Android is not covered.

The unit tests mock `xcrun simctl`, so they prove the shape of every call and what is put back after a failure. They cannot prove how a real simulator answers. The checks below are the ones only a real simulator can settle. Until one is recorded here, treat it as unconfirmed.

## What it does and does not do

- It lists the simulators that are running, and takes one screenshot of one of them. It reads the simulator's own process list to see whether an app is running.
- It never boots a simulator and never installs, deletes or erases anything. If the simulator or the app is not running, it says so and stops. It stops and starts an app only for `--language`, only with `--relaunch`, and only for an app that was running.
- Every call is `/usr/bin/xcrun simctl <subcommand> ...` with an argument list, a timeout and no shell. The subcommands are `list`, `io`, `status_bar`, `spawn`, `launch` and `get_app_container` only, and each only in the exact shapes the code makes: a `launch` with another flag (`--console`, `--stdout`), a command after `spawn`, or another container is refused before it runs. A device ID, an app ID, a language and a locale are checked against a pattern before they are used.
- With `--clean-status-bar` it sets the status bar to 9:41 with full signal and battery for the shot and clears it afterwards, also when the shot fails. If the clear fails, the message carries the command to run by hand. It refuses to change a status bar that already has overrides, because clearing would erase them.
- The pictures go only to the folder you give with `--out`: outside the StoreGate workspace and repository, and not inside a store pack (`07_submission`, `02_images`). A file is never replaced; the name counts up (`01.png`, `02.png`, ...). With several languages each language has its own folder under `--out` and counts on its own. Nothing the command took is ever deleted. Put a picture into the pack yourself once you have looked at it.
- Nothing is saved in StoreGate and nothing is sent. The result names the path, size, pixel size and hash.

## Steps

1. Start the simulator in Xcode, run your app on it, and go to the screen you want.
2. List what is running:

   ```bash
   python3 delivery/storegate.py device-capture list
   ```

3. Take the shot with the device ID from the list:

   ```bash
   python3 delivery/storegate.py device-capture shot --device <device ID> --app <bundle ID> --out <folder> --clean-status-bar
   ```

   `--app` and `--clean-status-bar` are optional. Without `--app` the result says the app was not checked.
4. Open the picture. Read `size` in the result: it says which Apple device size the pixel size can be treated as, from `data/store-screenshot-sizes.json`, or that Apple's page does not list it. A size that is not listed is not guessed; take the shot again on another simulator.
5. If `status_bar.restored` is `false`, run the command in `restore_command`.

## A shot in another language

```bash
python3 delivery/storegate.py device-capture shot --device <device ID> --app <bundle ID> --language ja-JP --relaunch --out <folder> [--locale ja_JP] [--wait <seconds>] [--clean-status-bar]
```

- `--language` needs `--app` and `--relaunch`. `--relaunch` is your word that the app may be stopped and started again; without it nothing is restarted, and `--relaunch`, `--locale` and `--wait` alone are refused.
- The language is a tag such as `ja`, `en-US` or `zh-Hans` and is passed in its standard spelling (`JA-jp` becomes `ja-JP`). `--locale` is the region setting, written `ja_JP`. It is made from the language only when the language names a region and nothing else (`ja-JP`); for `ja` or `zh-Hans` none is passed unless you give one, and the result says so. Dates and numbers keep the simulator's own formats until then.
- `--wait` is the number of seconds between the restart and the shot, 0 to 120, 3 when not given. Use a longer time to go by hand to the screen you want after the restart.
- The app must be running, and it must ship the language: before anything is changed, the `.lproj` folders in the installed app are read (`Base` is not a language), and a language with no folder is refused with the list of what the app has. A folder is no promise that its strings are translated, and an old-style folder name such as `Japanese.lproj` is not recognized.
- The order is: check the simulator, the app and the language; tidy the status bar if asked; restart the app with `-AppleLanguages (<language>)` and `-AppleLocale <locale>`; wait; check that the app is running; take the shot; start the app again without a language; clear the status bar. The last two happen also when something fails or you interrupt the run. If the app cannot be started again, the message and `language.restore_command` carry the command to run by hand.

What this cannot do, and the result says so:

- The picture is of the screen right after the restart. The screen that was open before is gone and does not come back; only the language is put back.
- Only the app's language and region change. The simulator's own language does not, so the keyboard and system dialogs stay in it.

## Several languages in one run

```bash
python3 delivery/storegate.py device-capture shot --device <device ID> --app <bundle ID> --language ja-JP --language en-US --relaunch --out <folder> [--wait <seconds>] [--clean-status-bar]
```

- Give `--language` once for each language, up to 10 in a run. Each language is restarted, waited for (`--wait` is per language) and shot in turn, and the app is started again without a language once, at the end. The status bar is tidied once before the first language and cleared once after the last.
- The pictures go to `<folder>/<language>/01.png`, one folder per language, named by the language's standard spelling. A folder that exists keeps what is in it; the next number is used.
- Everything is checked before the first change: every tag, the same language twice (`ja-JP` and `ja-jp` count as one), the limit of 10, and that the app ships every language. A language the app does not ship is named, with all the others that are missing, and nothing is touched. A language folder under `--out` that is a link or a file, or that already holds 99 pictures, is refused for the same reason: a link could lead into a store pack.
- `--locale` is not accepted with more than one language, because it would not say which language it belongs to. Each language that names a region and nothing else (`ja-JP`, `en-US`) gets its locale (`ja_JP`, `en_US`); the others (`ja`, `zh-Hans`) get none, and the result lists them.
- If a language fails (the restart, the wait, the shot), the run stops there: the app is started again once and the status bar is cleared, the pictures already taken stay where they are, and the message names the language that stopped and the files that were kept. An interrupt (Ctrl+C) does the same, but cannot print the list; the pictures are in the folder.
- With one `--language`, the result is the same as in the stage 2 section above (`file` and `language`). With several it has `files` (each with its `language`, path, size, pixel size and hash) and `languages` (`items` with the requested language, locale and matched folder, then `app_languages`, `wait_seconds`, `relaunched`, `restored`, and `restore_command` when the app could not be started again). `size` is judged once, from the first picture, and a note says if the pixel size differs between languages.
- Two warnings are in the notes: pictures of different languages that are identical byte for byte (`languages.identical`), which is what a language that did not take effect looks like, though a screen without text is the same in every language; and languages that the app serves from the same folder (`en-US` and `en-GB` from `en.lproj`), whose text is the same.
- Each language is a restart, so the picture is again the app's first screen in that language. To photograph a screen deeper in the app, use a long `--wait` and go there by hand during each wait, which means being at the simulator for languages times seconds. A link that opens a screen is not part of this command.

### Where the launch arguments come from

Apple's Internationalization and Localization Guide, "Testing Specific Languages and Regions" (https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPInternational/TestingYourInternationalApp/TestingYourInternationalApp.html, updated 2015-09-16, read on 2026-12-09), says to add `AppleLanguages` and `AppleLocale` launch arguments in the scheme editor, for example `-AppleLanguages "(de)"` and `-AppleLocale "fr_FR"`. It is an archived page and it speaks of Xcode's scheme editor, not of `simctl`. `xcrun simctl help launch` on Xcode 27.2 (read on 2026-12-09) shows that `launch` passes the arguments after the app ID to the app (`[<argv 1> ... <argv n>]`), so this is the same mechanism, but that it takes effect on today's simulator is unconfirmed (the first row below). The Simulator User Guide's scheme chapter is retired (since Xcode 9) and does not list the arguments. The Internationalization guide above also calls changing the language and region in the simulator's own settings the most accurate test for an iOS app; that is not done here.

## Checks only a real simulator can answer

Run each once on a real simulator and write the date, the Xcode version and what you saw next to it.

| Check | What to look at | Recorded |
|---|---|---|
| The process list names a running app as `UIKitApplication:<bundle ID>[`. | `--app` accepts a running app and refuses one that is not running. | Not checked |
| `status_bar list` says nothing is overridden in a form the command accepts. | `--clean-status-bar` runs on a fresh simulator and does not refuse it. If it refuses, note the wording `status_bar list` printed. | Not checked |
| `--mask=ignored` gives the full rectangular picture at a size Apple lists. | `size.state` is `listed` for an iPhone of a listed device size. | Not checked |
| The clear returns the status bar. | The status bar is the simulator's own again after the shot. | Not checked |
| An existing override stops the tidy. | Set an override by hand (`xcrun simctl status_bar <ID> override --time 1:11`), run with `--clean-status-bar`, and see the refusal and that the override is still there. | Not checked |
| `simctl launch ... -AppleLanguages (<language>) -AppleLocale <locale>` changes the app's language and formats. | Shoot an app that ships a second language with `--language`, and look at the picture. | Not checked |
| Starting the app again without a language gives the app back its normal language. | After the run, look at the app: it is in the simulator's language, and nothing was saved in the app's settings. | Not checked |
| `get_app_container` prints the installed `.app` folder, and the languages are `<language>.lproj` folders directly in it. | `language.app_languages` and `matched_folder` in the result list the languages the app really has. An app that keeps its strings elsewhere would be refused wrongly. | Not checked |
| The default wait of 3 seconds is enough for the app to show its first screen. | The picture is the app's screen, not a launch screen or a blank. If not, give a longer `--wait` and note the time that worked. | Not checked |
| `launch --terminate-running-process` returns once the app is running, and the process list then shows it. | The run does not stop at "起動した状態になっていません" for an app that is on screen. | Not checked |
| A second restart with another language changes the language again, and a third without one gives the normal language back. | Run two languages the app ships: the first picture is in the first language, the second in the second, and the app is in the simulator's language afterwards. | Not checked |
| Restarting the app several times in a row works with the app's own state (a login, a first-run screen). | The pictures are not all the same first-run or login screen. If they are, the app needs a state that survives a restart, or the shot is taken by hand. | Not checked |
| The warning for identical pictures names a language that did not take effect. | Shoot two languages that one folder serves (`en-US` and `en-GB` from `en.lproj`) on a screen without dates or numbers, and see the warning. | Not checked |

## Not covered yet

- A link that opens a given screen after the restart, so that a deep screen can be taken in every language without being there.
- A different locale for each language in one run.
- Android emulators and phones. A physical Android device would be used only when you select it yourself.
- Changing the simulator's own language, so that the keyboard and the system dialogs follow.
- Putting pictures into the store pack or the image manifest.
