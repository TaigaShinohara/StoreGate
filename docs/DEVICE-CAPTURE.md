---
title: Device capture by hand
description: How to take a store screenshot from a running iOS Simulator with device-capture, and the checks only a real simulator can answer.
---

# Device capture by hand

`device-capture` takes a PNG from an iOS Simulator that is already running, into a folder you name. This is stage 1: one picture per run. Switching languages and taking several languages in one run are planned and are not in this command yet. Android is not covered.

The unit tests mock `xcrun simctl`, so they prove the shape of every call and what is put back after a failure. They cannot prove how a real simulator answers. The checks below are the ones only a real simulator can settle. Until one is recorded here, treat it as unconfirmed.

## What it does and does not do

- It lists the simulators that are running, and takes one screenshot of one of them. It reads the simulator's own process list to see whether an app is running.
- It never boots a simulator, never starts or stops an app, and never installs, deletes or erases anything. If the simulator or the app is not running, it says so and stops.
- Every call is `/usr/bin/xcrun simctl <subcommand> ...` with an argument list, a timeout and no shell. The subcommands are `list`, `io`, `status_bar` and `spawn` only. A device ID and an app ID are checked against a pattern before they are used.
- With `--clean-status-bar` it sets the status bar to 9:41 with full signal and battery for the shot and clears it afterwards, also when the shot fails. If the clear fails, the message carries the command to run by hand. It refuses to change a status bar that already has overrides, because clearing would erase them.
- The pictures go only to the folder you give with `--out`: outside the StoreGate workspace and repository, and not inside a store pack (`07_submission`, `02_images`). A file is never replaced; the name counts up (`01.png`, `02.png`, ...). Put a picture into the pack yourself once you have looked at it.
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

## Checks only a real simulator can answer

Run each once on a real simulator and write the date, the Xcode version and what you saw next to it.

| Check | What to look at | Recorded |
|---|---|---|
| The process list names a running app as `UIKitApplication:<bundle ID>[`. | `--app` accepts a running app and refuses one that is not running. | Not checked |
| `status_bar list` says nothing is overridden in a form the command accepts. | `--clean-status-bar` runs on a fresh simulator and does not refuse it. If it refuses, note the wording `status_bar list` printed. | Not checked |
| `--mask=ignored` gives the full rectangular picture at a size Apple lists. | `size.state` is `listed` for an iPhone of a listed device size. | Not checked |
| The clear returns the status bar. | The status bar is the simulator's own again after the shot. | Not checked |
| An existing override stops the tidy. | Set an override by hand (`xcrun simctl status_bar <ID> override --time 1:11`), run with `--clean-status-bar`, and see the refusal and that the override is still there. | Not checked |

## Not covered yet

- Switching the app's language, and taking each language in one run. The plan relaunches the app with `-AppleLanguages` only when you ask for it with `--relaunch`. That launch argument is not documented on an Apple page read for this project, so it stays unconfirmed until it is tried on a real simulator.
- Android emulators and phones. A physical Android device would be used only when you select it yourself.
- Putting pictures into the store pack or the image manifest.
