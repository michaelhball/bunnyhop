# bunnyhop on Google Play

The Android listing uses `com.agiantbunny.hop`. The app’s name is **bunnyhop**.

## Build a signed bundle

On the release Mac, increment Android’s version code and the last part of the version name in `android/app/build.gradle`. Run from the repository root.

```sh
python3 android/play/sign_bundle.py build --out-dir ~/Downloads/bunnyhop
```

The command builds the release AAB, signs it with the upload key and verifies its signature. The encrypted keystore lives in `~/Library/Application Support/bunnyhop-release/play-upload.p12`. Its password is in the Mac Keychain under `dev.bunnyhop.play-upload`. Preserve the keystore and its Keychain entry in an encrypted backup. The `init-key` command provisions these once on a new app.

## First internal release

In Play Console, open **Testing → Internal testing**, select a tester list containing your Google account, and create a release. Keep Google’s default Play App Signing key. Upload the signed AAB and roll it out to internal testing. Open the tester opt-in link on the phone with the same account and install from Google Play.

If the Mac menu still shows the sideloaded phone pairing, choose **Disconnect…**, then **Pair phone…** and scan the code using the Play copy.

## Tagged internal updates

Increment Android’s version code and the last part of the version name. Add tester-facing release notes for the new version code to `fastlane/metadata/android/en-US/changelogs/VERSION_CODE.txt` (for example `21.txt`) in the same commit, in English, up to 500 characters. Push the change to `main` and wait for CI. Tag that commit with the Android version, for example `android-v0.0.19`, and push the tag.

Android CI checks the tag and release notes with `fastlane android check_release`, builds the bundle, and runs its emulator tests. The `play-internal` environment signs the tested bundle, and `fastlane android internal` publishes it with those notes to Google Play’s internal track. The same Play edit (a set of changes that Google Play publishes all together or not at all) carries the store listing, so a listing that Google Play refuses also holds back the app. A push to `main` runs tests only. A rerun of an already published version keeps the existing release.

The environment signs in to Google with GitHub OIDC as an app-scoped Google Play publisher. The `google-github-actions/auth` step writes a federated credentials file, which holds no private key, and fastlane reads it. The environment holds the Play upload keystore and its password as encrypted environment secrets. Google Play delivers updates to opted-in accounts. [Google Play internal testing](https://support.google.com/googleplay/android-developer/answer/9845334?hl=en)

## Store listing

`fastlane/metadata/android/en-US` holds the English listing: `title.txt`, `short_description.txt`, `full_description.txt`, the icon and feature graphic in `images`, and the screenshots in `images/phoneScreenshots`, `images/sevenInchScreenshots`, and `images/tenInchScreenshots`. Google Play shows the screenshots in file name order. `listing-guide.md`, beside this file, gives suggested alt text for each image.

Each tagged Android release uploads the listing. An upload replaces every screenshot of a size with the files in that folder, and sends an image only when it changed. The Play Console account behind the release needs the **Manage store presence** permission for the app. While Play Console lists the app as a draft, which lasts until its first closed testing or production release, the account also needs **Edit and delete draft apps**: without it, Google Play refuses the listing with “The caller does not have permission”. Android CI checks the listing against Google Play’s limits on every push, so a listing that Google Play would refuse fails before a release is tagged.

To run fastlane on the Mac, install its gems once with Homebrew’s Ruby: `PATH=/opt/homebrew/opt/ruby/bin:$PATH bundle install`, then run lanes with `bundle exec fastlane android <lane>`.

## Screenshots

The **Play listing screenshots** workflow photographs the shipping Android UI on an emulator at phone, 7-inch, and 10-inch sizes and saves the screenshots as a run artifact. To refresh them locally, start a disposable emulator and run `ANDROID_SERIAL=emulator-5554 python3 -m android.tests.capture_listing` from the repository root. The script rewrites the three screenshot folders in `fastlane/metadata/android/en-US/images`.

## Feature graphic

`fastlane/metadata/android/en-US/images/featureGraphic.png` is the store listing’s feature graphic. Google Play takes a 1024 × 500 px JPEG or PNG without transparency. To change the tagline or layout, edit `android/play/generate-feature-graphic.swift` and run it from the repository root with `xcrun swift android/play/generate-feature-graphic.swift`. The script rewrites the PNG, and its all-vector SVG source in `android/play/listing`, from the bunny in `design/icons/lift-off.svg`, with the name set in Fredoka and the tagline in DM Sans, both from `design/fonts`.
