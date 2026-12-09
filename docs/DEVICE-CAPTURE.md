---
title: Device capture by hand
description: How to take a store screenshot from a running iOS Simulator with device-capture, in the simulator's own language, in another one, or in several languages in one run, how to put the pictures into a registered release's store pack after looking at them, and the checks only a real simulator can answer.
---

# Device capture by hand

`device-capture` takes a PNG from an iOS Simulator that is already running, into a folder you name. One picture per run, or, with `--language` and `--relaunch`, the app is restarted in another language first (stage 2), and with `--language` given more than once, one picture per language in one run (stage 3). `device-capture import` then puts the pictures you have looked at into a registered iOS release's store pack and image manifest (stage 4). Android is not covered.

The unit tests mock `xcrun simctl`, so they prove the shape of every call and what is put back after a failure. They cannot prove how a real simulator answers. The checks below are the ones only a real simulator can settle. Until one is recorded here, treat it as unconfirmed.

## What it does and does not do

- It lists the simulators that are running, and takes one screenshot of one of them. It reads the simulator's own process list to see whether an app is running.
- It never boots a simulator and never installs, deletes or erases anything. If the simulator or the app is not running, it says so and stops. It stops and starts an app only for `--language`, only with `--relaunch`, and only for an app that was running.
- Every call is `/usr/bin/xcrun simctl <subcommand> ...` with an argument list, a timeout and no shell. The subcommands are `list`, `io`, `status_bar`, `spawn`, `launch` and `get_app_container` only, and each only in the exact shapes the code makes: a `launch` with another flag (`--console`, `--stdout`), a command after `spawn`, or another container is refused before it runs. A device ID, an app ID, a language and a locale are checked against a pattern before they are used.
- With `--clean-status-bar` it sets the status bar to 9:41 with full signal and battery for the shot and clears it afterwards, also when the shot fails. If the clear fails, the message carries the command to run by hand. It refuses to change a status bar that already has overrides, because clearing would erase them.
- The pictures go only to the folder you give with `--out`: outside the StoreGate workspace and repository, and not inside a store pack (`07_submission`, `02_images`). A file is never replaced; the name counts up (`01.png`, `02.png`, ...). With several languages each language has its own folder under `--out` and counts on its own. Nothing the command took is ever deleted. `shot` never writes into a pack: once you have looked at the pictures, put them there with `device-capture import` (see "Putting the pictures into the store pack").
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
6. When the pictures are the ones you want, put them into the release's store pack with `device-capture import` (below).

## A shot in another language

```bash
python3 delivery/storegate.py device-capture shot --device <device ID> --app <bundle ID> --language ja-JP --relaunch --out <folder> [--locale ja_JP] [--wait <seconds>] [--clean-status-bar]
```

- `--language` needs `--app` and `--relaunch`. `--relaunch` is your word that the app may be stopped and started again; without it nothing is restarted, and `--relaunch`, `--locale` and `--wait` alone are refused.
- The language is a tag such as `ja`, `en-US` or `zh-Hans` and is passed in its standard spelling (`JA-jp` becomes `ja-JP`). `--locale` is the region setting, written `ja_JP`. It is made from the language only when the language names a region and nothing else (`ja-JP`); for `ja` or `zh-Hans` none is passed unless you give one, and the result says so. Dates and numbers keep the simulator's own formats until then.
- `--wait` is the number of seconds between the restart and the shot, 0 to 120, 8 when not given (a real simulator drew a blank screen after 4 seconds and the app's screen from 5). Use a longer time to go by hand to the screen you want after the restart.
- The app must be running, and it must ship the language: before anything is changed, the `.lproj` folders in the installed app are read (`Base` is not a language; `-` and `_` count as the same, so `pt-BR` finds `pt_BR.lproj`, which is how Apple's own apps name it), and so are the languages its Info.plist declares in `CFBundleLocalizations`, which is where an app with only `Base.lproj` names them. A language with neither is refused with the list of what the app has. A language only the declaration has is shot and the result says so (`matched_folder` is null and `matched_declaration` names the declared tag), because a declaration is no promise that the app switches or has translated strings: look at the picture. A folder wins when a language has both. A folder is no promise that its strings are translated, and an old-style folder name such as `Japanese.lproj` is not recognized. A different tag for the same language is not guessed either: `zh-Hans` does not find `zh_CN.lproj`, so give `zh-CN`.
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

Apple's Internationalization and Localization Guide, "Testing Specific Languages and Regions" (https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPInternational/TestingYourInternationalApp/TestingYourInternationalApp.html, updated 2015-09-16, read on 2026-12-09), says to add `AppleLanguages` and `AppleLocale` launch arguments in the scheme editor, for example `-AppleLanguages "(de)"` and `-AppleLocale "fr_FR"`. It is an archived page and it speaks of Xcode's scheme editor, not of `simctl`. `xcrun simctl help launch` on Xcode 27.2 (read on 2026-12-09) shows that `launch` passes the arguments after the app ID to the app (`[<argv 1> ... <argv n>]`), so this is the same mechanism, but that it takes effect on today's simulator was confirmed on 2026-12-09 (the rows below). The Simulator User Guide's scheme chapter is retired (since Xcode 9) and does not list the arguments. The Internationalization guide above also calls changing the language and region in the simulator's own settings the most accurate test for an iOS app; that is not done here.

Apple's page for `CFBundleLocalizations` (https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundlelocalizations, read on 2026-12-09) calls it "the localizations handled manually by your app"; an app that translates in code, or keeps only `Base.lproj`, names its languages there. That a language declared there takes effect through `-AppleLanguages` was confirmed on one app only (the ImageCrate row below).

## Putting the pictures into the store pack

Stage 4. `shot` never writes into a pack. `import` copies the pictures you have looked at into the pack of a registered iOS release and adds them to its image manifest, in two calls:

```bash
python3 delivery/storegate.py device-capture import <release ID> --from <the --out folder of shot> [--locale ja] [--locale-map fr=fr-FR] [--slot iphone] [--pick 01 03]
python3 delivery/storegate.py device-capture import <release ID> --from <the --out folder of shot> [the same options] --reviewed <value>
```

- **The first call only reads.** The pack and the listing languages are the ones registered for that release (`<release ID>`, for example `simple-timer/ios/1.0.0/1/production`), not paths you type. It prints a plan and writes nothing: for each picture its path and hash, pixel size and the Apple device size that lists it, the folder (`slot`), the language, the order, the file it would be written as, and whether the alpha channel would be dropped. `review.paths` lists the files to open and `review.value` is the value for the second call.
- **It takes a few seconds a picture.** Every pixel's alpha is checked, in the plan and again in the import, so a plan of several full-size pictures is not instant.
- **You look at the pictures; the tool does not.** Whether a picture shows the screen you wanted, and not a blank, a launch screen, someone's data or a test account, is not judged. Open each one, then pass the value. The value is a hash of the plan (every source picture, the file each would be written as, the pack and the release), so a picture, a pack or a registration that changed after the plan gives another value and nothing is written. Pass it only after you have looked.
- **What is written is a copy.** The capture folder is not touched. A picture becomes `02_images/screenshots/apple/<slot>/<language>/shot-NN.png` and gets an entry with `locale` and `order` in `07_submission/image-manifest.json`. A file is created exclusively and never replaces one (also one the manifest does not list); a name or order already taken is skipped, up to 10 in a language and folder. Other keys of the manifest stay, `count` is updated only when it had one, and the old manifest is kept beside it as `image-manifest.json.<12 hex digits of its hash>.bak`. A manifest that cannot be read, or a link inside the pack (a folder on the way, `07_submission`, the manifest), is refused instead of followed or overwritten.
- **The pack's own check has the last word.** After writing, `assets.inspect_images` runs on the pack, and if it does not return an imported picture as it was planned, everything written is removed and the old manifest restored (also on an interrupt). The result then shows that check's `pack_check.problems` (for example a count still short of the target's `slots`), `size_classes` and `required_sizes` as information; they do not decide whether the import happened.
- **Which pictures.** `NN.png` in the folder (then `--locale` says the language), or one folder per language as `shot` writes them (not both). Everything else is listed in `notes` and not read, a link included. `--pick 01 03` takes only those numbers. If any chosen picture is refused, the plan gives no value; fix it or pick the others.
- **Which folder.** From the pixel size, with Apple's list (`data/store-screenshot-sizes.json`): the Dynamic Island large display sizes go to `iphone`, the medium ones to `iphone-medium`, iPad sizes to `ipad`. This split is StoreGate's own convention (the profile template), not an Apple value. An iPhone size that no Dynamic Island entry lists (Face ID, Home Button, Duo) goes nowhere until you name the folder with `--slot`; `--slot` still needs the size to be one Apple lists for that kind of device.
- **Which language.** A language folder is mapped through `data/store-locales.json` (`ja-JP` becomes `ja`, `en-US` stays). A language with no entry for one of the target's languages (`fr`, `de`) is refused until you name it: `--locale-map fr=fr-FR`, and the locale must be one the target has. Two folders that end up in one language are refused. `--locale` is for a folder without language folders and `--locale-map` for one with them.
- **Refused, and never rounded, resized or guessed:** a size Apple's page does not list (the nearest listed sizes are named), a size of another kind of device (Mac, Apple TV), a picture that is not an 8-bit RGB or RGBA PNG without interlacing, one over 8 MiB, one with any pixel that is not fully opaque, a picture already in the pack for that language and folder (the same bytes after the alpha channel is dropped), and an eleventh picture in a language and folder.
- **The alpha channel.** A simulator picture is RGBA with every pixel opaque. Apple's Screenshot specifications (https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications, read on 2026-12-09) say images can't include alpha channels or transparencies, and the pack check refuses them. A picture whose pixels are all opaque is therefore copied without its alpha channel: the compressed colour bytes are kept as they are (a PNG filter works inside one channel, so dropping the fourth byte of each pixel leaves the others valid), the colour chunks (`sRGB`, `gAMA`, `cHRM`, `iCCP`) are kept, and EXIF and text are not. A picture with any transparent or translucent pixel is refused: no background is made up. An RGB picture is copied byte for byte.
- iOS releases only. Nothing is sent to a store, and nothing is saved in StoreGate's database.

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
| A picture from a real simulator can be put into a pack and passes the pack's check. | `import` on a picture taken with `shot`: the plan names `iphone` for a large display, the import is accepted by `inspect_images`, and the colours match the original. | Confirmed on 2026-12-09 with a 1320×2868 picture of the iPhone 18 Pro Max taken by `shot` (Xcode 27.2, iOS 27.2). It was RGBA (colour type 6, 8 bits, no interlacing, chunks `sRGB` and `eXIf`) with every alpha byte 255, and put in the pack as it was it was refused by `inspect_images`. `import` wrote an RGB picture of 386,630 bytes (the original is 626,470) in about 4 seconds, kept `sRGB`, dropped `eXIf`, and the pack check accepted it; Pillow read both and all 3,785,760 pixels were equal in R, G and B. The same picture in two language folders (`ja-JP`, `en-US`) went to `ja` and `en-US`, a second run refused it as already in the pack, and `required_sizes` reported that no Dynamic Island medium picture was there. The picture's content was not judged. |

## Not covered yet

- A link that opens a given screen after the restart, so that a deep screen can be taken in every language without being there.
- A different locale for each language in one run.
- Android emulators and phones. A physical Android device would be used only when you select it yourself.
- Changing the simulator's own language, so that the keyboard and the system dialogs follow.
- Putting pictures into the pack for Android, or into the Mac slot, and putting pictures that are not the output of `shot` (other file names, edited or framed pictures) into the pack. A picture with any transparent pixel is refused rather than flattened.
- Telling a blank or launch-screen picture from the app's screen, and a restart that did not reach the screen in time. A short wait gave a blank picture on a real simulator and nothing in the result said so.
