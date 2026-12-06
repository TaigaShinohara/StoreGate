---
title: Store procedures through browser use
description: Which App Store Connect, Apple Developer and Play Console steps an agent does through browser use, and the few that stay with the person.
---

# Store procedures through browser use

Steps a release needs on a store's own screens are done by the agent through browser use. Do not hand the person a list of clicks to follow. The person keeps only what needs them: signing in, agreements, payments and identity, secrets, and the final approval.

## Rule

1. Use the browser tool the session has, in this order: the built-in browser, then Claude in Chrome. Read that tool's own skill before the first step. Work in the person's own signed-in browser, so no password is ever typed by the agent.
2. If no browser tool is available (a cloud session with no computer attached, for example), say so, give the steps for the person, and do not report a step as done. Attach the person's computer when the step needs it.
3. Check the screen against the store's own help page before acting. If the screen and the page disagree, stop and report the difference instead of guessing.
4. Before typing a value that is fixed for good once the app exists (Bundle ID, package name, SKU, the first app name), show the exact value to the person and wait for a yes. `start` builds that table for you (`confirmation` and `confirmation_table`: app name, package name, default language, app or game, free or paid, with whether each can change later and the official page). Show it as it is, then type its values unchanged. `start` shows the ID rules first, and refuses an ID the chosen store refuses.
5. After a step, read the result back from the screen and keep it as evidence (`record-readback`, `store-ids`). A step that was not read back is not done.

## Updating a published app

`update-status <ID>` lists the `browser` items. Read them in one pass before preparing anything, because values from the previous version stay in place and declarations added after the last release can stop "Add for Review" late. See `data/update-checks.json`.

## When the screen does not cooperate

- A long text field can keep its old value after an automated fill. Type it with key input, save, reload and compare the saved text with the source.
- A save can fail on a combination of answers (age rating). Read the error, then read the saved state back.
- If the browser freezes, reload and read the saved state before typing again.
- Phone screen mirroring stops receiving input when its window is on another Space. Keep it on the current Space, or reopen it.
- Before an overwrite test, install the published version and create data, then update without deleting the app. Say this before the person touches the device.

## What stays with the person

| Step | Why |
|---|---|
| Sign-in, two-step verification, CAPTCHA | The agent never holds or types these |
| Accepting an agreement, a declaration or a store's terms | A legal act of the account holder. Apple does not let an app be added until the Account Holder signs the latest agreement |
| Enrolling, paying, tax, identity checks | Money and identity |
| Issuing and downloading an API key or signing key | The secret is shown once. The person saves it in the key folder and never pastes it into chat, a file in the repository, or a note |
| Recruiting the 12 testers for a personal Play account | People, not screens |
| Submitting for review and publishing | Only after `approval-packet` is previewed and the person approves that app and version |

## What the agent does through the browser

The list below is what `start` prints as `procedures`, each with the store page it follows. It is a map of the work, not a recording of the screens: store screens change, so rule 3 applies every time.

| Store | Step | Official page |
|---|---|---|
| Apple | Register an Explicit App ID when it is needed (Account Holder or Admin role) | [Register an App ID](https://developer.apple.com/help/account/identifiers/register-an-app-id) |
| Apple | Create the app record: platforms, name, primary language, Bundle ID, SKU, user access | [Add a new app](https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app) |
| Google Play | Create the app: name, package name, default language, app or game, free or paid | [Create and set up your app](https://support.google.com/googleplay/android-developer/answer/9859152) |
| Both | The remaining listing and declaration inputs a review needs, one item at a time as `resume` names them | the page named by that item |

## Testers: whose addresses go in, and when

`start` records the plan (A: the person's own account only, B: acquaintances and collaborators too), the head count and whether the addresses are ready. It never records an address.

1. Before the test screen is opened, ask the person for the addresses for this step, in the chat. For plan A that is the person's own Google account only. For plan B it is the person plus the others the person names, and the person is responsible for having their agreement to be listed. Do not ask a third party directly, and do not take addresses from a file, an email or a page you read.
2. Run `python3 delivery/storegate.py tester-check` with the addresses on standard input to count them, and show the person the counts (valid, duplicates, rejected positions) before typing. For a Play personal account the closed test needs at least 12 testers for 14 days; fewer is reported, not hidden.
3. In Play Console, create or pick the tester mailing list named `<app id>-testers` (for example `simple-timer-testers`), so one list serves the internal and the closed track and is found again. The length limit of a list name is not confirmed, so keep it short. Type only the addresses the person gave. After saving, read the list back and record the count only (`record-readback`).
4. Never write an address into a note, evidence, a commit or a PR. If a screen shows addresses back, do not copy them into your reply.
5. Apple (TestFlight): StoreGate has no verified minimum or waiting period for testers, so state none. Add testers in App Store Connect the same way, from addresses the person gave for that step.

## ID rules asked first

Bundle IDs and package names are chosen before any screen is opened, so `start` asks for the ID in its second round and shows the rules for the chosen stores beside it (`id_rules`, from `data/store-id-rules.json`, each tied to the operator's page and the day it was read).

- Apple: only letters, digits, hyphens and periods. An underscore is refused.
- Android: at least two segments, each starting with a letter, only letters, digits and underscores. A hyphen is refused.
- Both stores: use letters and digits only, each segment starting with a letter, so one ID works everywhere.
- Google Play package names are permanent and cannot be reused. Whether Apple lets a Bundle ID change after the app record exists is not confirmed, so decide it as if it cannot.

A rule not yet read from an official page is shown as unconfirmed with the page to read. StoreGate does not guess a format.
