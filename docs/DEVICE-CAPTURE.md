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
- Every call is `/usr/bin/xcrun simctl <subcommand> ...` with an argument list, a timeout and no shell. The subcommands are `list`, `io`, `status_bar`, `spawn`, `launch` and `get_app_container` only, and each only in the exact shapes the code makes: a `launch` with another flag (`--console`, `--stdout`), another command after `spawn`, or another container is refused before it runs. `spawn` runs `launchctl list` and, with `--language`, `defaults read NSGlobalDomain AppleLanguages` and `defaults read NSGlobalDomain AppleLocale`, and nothing else: a `defaults write`, another key or another domain is refused. Nothing is written to the simulator's own settings. A device ID, an app ID, a language and a locale are checked against a pattern before they are used.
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
python3 delivery/storegate.py device-capture shot --device <device ID> --app <bundle ID> --language ja-JP --relaunch --out <folder> [--locale ja_JP] [--wait <seconds>] [--require-system-language] [--clean-status-bar]
```

- `--language` needs `--app` and `--relaunch`. `--relaunch` is your word that the app may be stopped and started again; without it nothing is restarted, and `--relaunch`, `--locale` and `--wait` alone are refused.
- The language is a tag such as `ja`, `en-US` or `zh-Hans` and is passed in its standard spelling (`JA-jp` becomes `ja-JP`). `--locale` is the region setting, written `ja_JP`. It is made from the language only when the language names a region and nothing else (`ja-JP`); for `ja` or `zh-Hans` none is passed unless you give one, and the result says so. Dates and numbers keep the simulator's own formats until then.
- `--wait` is the number of seconds between the restart and the shot, 0 to 120, 8 when not given (a real simulator drew a blank screen after 4 seconds and the app's screen from 5). Use a longer time to go by hand to the screen you want after the restart.
- `--require-system-language` stops the run, before anything is changed, when the simulator's own language is not the language of the shot. It needs exactly one `--language`. See "The simulator's own language" below.
- The app must be running, and it must ship the language: before anything is changed, the `.lproj` folders in the installed app are read (`Base` is not a language; `-` and `_` count as the same, so `pt-BR` finds `pt_BR.lproj`, which is how Apple's own apps name it), and so are the languages its Info.plist declares in `CFBundleLocalizations`, which is where an app with only `Base.lproj` names them. A language with neither is refused with the list of what the app has. A language only the declaration has is shot and the result says so (`matched_folder` is null and `matched_declaration` names the declared tag), because a declaration is no promise that the app switches or has translated strings: look at the picture. A folder wins when a language has both. A folder is no promise that its strings are translated, and an old-style folder name such as `Japanese.lproj` is not recognized. A different tag for the same language is not guessed either: `zh-Hans` does not find `zh_CN.lproj`, so give `zh-CN`.
- The order is: check the simulator, the app and the language; read the simulator's own language (and stop here when `--require-system-language` says so); tidy the status bar if asked; restart the app with `-AppleLanguages (<language>)` and `-AppleLocale <locale>`; wait; check that the app is running; take the shot; start the app again without a language; clear the status bar. The last two happen also when something fails or you interrupt the run. If the app cannot be started again, the message and `language.restore_command` carry the command to run by hand.

What this cannot do, and the result says so:

- The picture is of the screen right after the restart. The screen that was open before is gone and does not come back; only the language is put back.
- Only the app's language and region change. The simulator's own language does not, so the keyboard and system dialogs stay in it. The result says what that language is and whether it is the language of the shot (see "The simulator's own language" below).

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

Apple's Internationalization and Localization Guide, "Testing Specific Languages and Regions" (https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPInternational/TestingYourInternationalApp/TestingYourInternationalApp.html, updated 2015-09-16, read on 2026-12-09), says to add `AppleLanguages` and `AppleLocale` launch arguments in the scheme editor, for example `-AppleLanguages "(de)"` and `-AppleLocale "fr_FR"`. It is an archived page and it speaks of Xcode's scheme editor, not of `simctl`. `xcrun simctl help launch` on Xcode 27.2 (read on 2026-12-09) shows that `launch` passes the arguments after the app ID to the app (`[<argv 1> ... <argv n>]`), so this is the same mechanism, but that it takes effect on today's simulator was confirmed on 2026-12-09 (the rows below). The Simulator User Guide's scheme chapter is retired (since Xcode 9) and does not list the arguments. The Internationalization guide above also calls changing the language and region in the simulator's own settings the most accurate test for an iOS app; that is not done here.

Apple's page for `CFBundleLocalizations` (https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundlelocalizations, read on 2026-12-09) calls it "the localizations handled manually by your app"; an app that translates in code, or keeps only `Base.lproj`, names its languages there. That a language declared there takes effect through `-AppleLanguages` was confirmed on one app only (the ImageCrate row below).

## The simulator's own language

`--language` changes the language and region of the app, not of the simulator. The keyboard, the permission dialogs and the other system screens stay in the simulator's own language. This command does not change it. What it does is read it and say so.

- With `--language`, after the checks and before anything is changed, the simulator's own language list and region are read with `xcrun simctl spawn <device> defaults read NSGlobalDomain AppleLanguages` and `... AppleLocale`. Nothing is written. The first entry, the most preferred language, is taken as the language the system is in. The result has `system_language`: `primary`, `languages` (at most 10 entries, only those of the shape of a language tag), `locale`, `requested` (each language of the run, with its `relation`) and `required`. `primary` and `locale` are null when they could not be read, and the run goes on.
- `relation` is judged by the tags as they are written. `same`: one tag is the other with more parts (`ja` and `ja-JP`, `zh-Hans` and `zh-Hans-CN`, `en` and `en-US`). `other_variant`: the same language with another script or region (`en-US` and `en-GB`, `zh-Hans` and `zh-Hant`; `zh-CN` and `zh-Hans-CN` are not known to be the same and are reported so). `different`. `unknown`: the simulator's language could not be read. The region (`locale`) is reported and not compared.
- A note says it in words: for the same language, the system screens should be in it too (look at the picture); for another one, they stay in the simulator's language.
- `--require-system-language` turns that into a stop. When the language is not `same`, or the simulator's language could not be read, nothing is changed and nothing is taken, and the message names both languages. It needs exactly one `--language`, because a simulator has one language. Without it the shot is taken either way.

To get the system screens in the language of the shot, use a simulator that is in that language, one for each language:

1. In that simulator's Settings app, change its language. Apple's guide below names General > Language & Region > iPhone Language for iOS; the names on your iOS version may differ. The simulator restarts SpringBoard and quits the apps that are running, and the language stays after the run, so use a simulator you do not share with other work.
2. Start your app on it and go to the screen.
3. Find its ID with `python3 delivery/storegate.py device-capture list`, and take the shot with that `--device`, a `--language` of the same language, and `--require-system-language`. The run then checks that the simulator is in the language you meant before the app is touched.

Why this command does not change the simulator's language itself. Apple's Internationalization guide ("Reviewing Language and Region Settings", an archived page updated 2015-09-16, https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPInternational/SpecifyingPreferences/SpecifyingPreferences.html, read on 2026-12-09) gives the Settings app as the way, says that on iOS a language change restarts SpringBoard and quits the running apps, and says a region change does not. Its "Testing Your Internationalized App" page (the one linked above) calls changing the language and region in the Simulator's settings the most accurate test of an iOS app. `xcrun simctl help` on Xcode 27.2 (read on 2026-12-09) has no subcommand for the language or the region (`ui` handles appearance, increase_contrast and content_size only). So a change here would be a write to the simulator's settings that Apple does not document, and then a restart of a simulator that this command is told never to start. The change is for the whole simulator and stays after the run: every other app and every other piece of work on it would be in the new language, and a run that was killed could not put it back. The language is therefore left to you, and the command only checks it. A change by command would have to be tried first on a simulator made for the purpose; it was not.

## Checks only a real simulator can answer

Checked on 2026-12-09 with Xcode 27.2 (27B52), an iOS 27.2 simulator (iPhone 18 Pro Max) and Apple's Settings app (`com.apple.Preferences`), which ships 57 language folders. The simulator's own language is Japanese. The checks showed three mistakes, fixed in the same change: `status_bar list` was misread (so `--clean-status-bar` always refused), a language written with a hyphen was not matched to a folder written with an underscore, and the default wait was too short. Nothing was installed on the simulator, and the Mac's load average was near 4 during the run. A second run the same day, on the same simulator, used ImageCrate, a self-made app that was already installed (the last language row).

Run each once on a real simulator and write the date, the Xcode version and what you saw next to it. A check that no app of the kind exists for stays "Not checked".

| Check | What to look at | Recorded |
|---|---|---|
| The process list names a running app as `UIKitApplication:<bundle ID>[`. | `--app` accepts a running app and refuses one that is not running. | Confirmed. `launchctl list` printed `UIKitApplication:com.apple.Preferences[...]`. An installed app that was not running (Safari) and an ID nothing has were both refused before any picture or folder was made. |
| `status_bar list` says nothing is overridden in a form the command accepts. | `--clean-status-bar` runs on a fresh simulator and does not refuse it. If it refuses, note the wording `status_bar list` printed. | Mistake found and fixed. A fresh simulator prints two header lines (`Current Status Bar Overrides:` and a line of `=`) and exits 0, not an empty text, so the tidy was refused as someone's override. Each override then adds a `Key: value` line (`Time: 1:11`). Only the two header lines count as clear now; confirmed on the simulator. |
| `--mask=ignored` gives the full rectangular picture at a size Apple lists. | `size.state` is `listed` for an iPhone of a listed device size. | Confirmed on the iPhone 18 Pro Max only: 1320×2868, listed as "iPhone with Dynamic Island (large display)". Other devices are not checked. The Dynamic Island's black pill was in one picture of the Settings screen and in none of the others; the cause is not known, so look at the pictures. |
| The clear returns the status bar. | The status bar is the simulator's own again after the shot. | Confirmed. `status_bar list` was back to the two header lines after each shot with the tidy. |
| An existing override stops the tidy. | Set an override by hand (`xcrun simctl status_bar <ID> override --time 1:11`), run with `--clean-status-bar`, and see the refusal and that the override is still there. | Confirmed. The run was refused, no folder was made, and `Time: 1:11` was still set afterwards (cleared by hand). |
| `simctl launch ... -AppleLanguages (<language>) -AppleLocale <locale>` changes the app's language and formats. | Shoot an app that ships a second language with `--language`, and look at the picture. | Language confirmed: ja-JP, en-US, fr, en-GB, pt-BR and zh-CN each gave the Settings screen in that language. The formats are not confirmed: the launch accepted `-AppleLocale` (`ja_JP`, `en_US`, `pt_BR`), but the Settings screen shows no date or number, and the status bar belongs to the system. |
| Starting the app again without a language gives the app back its normal language. | After the run, look at the app: it is in the simulator's language, and nothing was saved in the app's settings. | Confirmed. After runs in other languages, a shot without `--language` showed the Settings screen in Japanese. |
| `get_app_container` prints the installed `.app` folder, and the languages are `<language>.lproj` folders directly in it. | `language.app_languages` and `matched_folder` in the result list the languages the app really has. An app that keeps its strings elsewhere would be refused wrongly. | Confirmed for the Settings app: the path ends in `Preferences.app` (inside the simulator runtime) and the folders sit directly in it. Mistake found and fixed: they are written with underscores (`en_GB`, `pt_BR`, `es_419`, `zh_CN`), so `pt-BR` was refused and `en-GB` was matched to `en`. An app with folders such as `zh-Hans.lproj` is not checked; ImageCrate, built in Xcode, has `Base.lproj` only (the row below). |
| An app with only `Base.lproj` that declares its languages in `CFBundleLocalizations` takes `--language`. | `-AppleLanguages (<language>)` changes such an app's language although no `<language>.lproj` exists, and the tool does not refuse it. | Mistake found and fixed. ImageCrate (a self-made Safari-extension host app, version 0.1.0, built in Xcode, already installed; `Base.lproj` only, declares `en` and `ja`) was in English when launched by hand with `-AppleLanguages (en)` and in Japanese without it, yet the tool refused `--language en` ("language folders: none"). With the declaration read, `--language en` and `--language ja --language en` in one run took the pictures, byte-identical to the ones taken by hand; `fr`, which it does not declare, was refused before anything was changed; and a shot without `--language` afterwards showed Japanese. |
| The default wait is enough for the app to show its first screen. | The picture is the app's screen, not a launch screen or a blank. If not, give a longer `--wait` and note the time that worked. | Not enough at 3 seconds: with 4 seconds the picture was a blank white screen (84 KB; the screens are about 367 KB), and 5, 6, 7, 9 and 12 seconds gave the screen. The default is now 8 seconds. The tool does not recognize a blank picture, so look at the pictures. |
| `launch --terminate-running-process` returns once the app is running, and the process list then shows it. | The run does not stop at "起動した状態になっていません" for an app that is on screen. | Confirmed. Every restart in the run returned and passed the process-list check. |
| A second restart with another language changes the language again, and a third without one gives the normal language back. | Run two languages the app ships: the first picture is in the first language, the second in the second, and the app is in the simulator's language afterwards. | Confirmed. `ja-JP`, `en-US` and `fr` in one run gave Japanese, English and French pictures, and the app was in Japanese afterwards. A second run with `en-GB`, `pt-BR` and `zh-CN` gave their three languages. |
| Restarting the app several times in a row works with the app's own state (a login, a first-run screen). | The pictures are not all the same first-run or login screen. If they are, the app needs a state that survives a restart, or the shot is taken by hand. | Not checked. The Settings app has no login or first-run state. It needs an app you install yourself. |
| The warning for identical pictures names a language that did not take effect. | Shoot two languages that one folder serves (for example `fr` and `fr-FR` from `fr.lproj`) on a screen without dates or numbers, and see the warning. | Confirmed with `fr` and `fr-FR`: the two pictures were byte-identical and the warning named both. Languages that did take effect gave no warning. |
| `defaults read NSGlobalDomain AppleLanguages` and `AppleLocale`, through `simctl spawn`, give the simulator's own language. | `system_language.primary` is the language the simulator is set to. | Confirmed on 2026-12-09 on two iOS 27.2 simulators (Xcode 27.2: iPhone 18 Pro Max and iPhone 17), both set to Japanese: exit code 0; `AppleLanguages` prints `(`, then `"ja-JP",` and `"en-JP"` one to a line, then `)`; `AppleLocale` prints `ja_JP`. The read took 2 to 4 seconds on a Mac with a very high load. A simulator set to another language was not available, so the shape of its answer (an entry without quotes, such as `en`) is covered only by the unit tests. Only the first entry being the system's language is confirmed for Japanese. |
| `--require-system-language` stops, before any change, for a language that is not the simulator's. | The run is refused and the app, the status bar and the folder are as they were. | Confirmed on the iPhone 18 Pro Max (Japanese) with Calendar running: `--language en-US --relaunch --require-system-language --clean-status-bar` was refused with the message naming `ja-JP` and `en-US`, exit code 1; no folder was made, `status_bar list` was still the two header lines, and Calendar was still running. |
| The system screens (the keyboard, the permission dialogs) follow when the simulator is in the language of the shot. | A shot with the simulator and `--language` in the same language, with the keyboard or a permission dialog on screen. | Not checked. No simulator was set to another language, and the screens were not looked at. |

## Not covered yet

- A link that opens a given screen after the restart, so that a deep screen can be taken in every language without being there.
- A different locale for each language in one run.
- Android emulators and phones. A physical Android device would be used only when you select it yourself.
- Changing the simulator's own language by command, so that the keyboard and the system dialogs follow. The command only reads it and can stop on a mismatch ("The simulator's own language" above); changing it is left to you in the simulator's Settings app.
- Putting pictures into the store pack or the image manifest.
- Telling a blank or launch-screen picture from the app's screen, and a restart that did not reach the screen in time. A short wait gave a blank picture on a real simulator and nothing in the result said so.
