# bunnyhop

Turn an Android phone, iPhone, or iPad into a deck of buttons for your Mac. Tap a button to bring a particular window, browser tab, or coding session to the front. Make separate pages for work and personal projects, and drag buttons into the order you want.

## Your first hop

1. Open the bunnyhop companion on your Mac. From the bunny menu in the menu bar, choose the pairing option.
2. Connect your phone or iPad to the same local network. Open bunnyhop and scan the QR code on the Mac.
3. Follow the first-hop guide to pin an open app and try its button. Use **+** beside the page names to create a page, or **+** inside a page to add a destination.

The Mac keeps every paired phone and iPad, so a device that is offline stays paired while another one pairs. The bunny menu lists each paired device with whether it is connected, and **Disconnect** removes one device at a time. Pages and buttons stay on each device. A different Mac gets its own deck. When the same Mac changes Wi-Fi, bunnyhop looks for its new address on the local network.

## What you can pin

- An open Mac app, a particular window, or an individual tab in Safari or a Chromium browser such as Chrome, Brave, Edge, or Vivaldi. A Chromium tab button follows its tab when the tab moves between windows. A Safari tab button finds its tab by the page address it showed when pinned, and falls back to the tab's position in its window. Closing a tab or restarting the browser requires a new pin.
- An iTerm tab or an individual tmux window. A live tmux page lists the windows in the session you choose.
- Codex project chats, Claude Code sessions in the Claude app, OpenCode sessions, Claude chat links, and Slack channels, To-dos, unread activity, or unread threads.

On the deck, a wine-colored outline follows the most specific visible button the Mac can identify. Activity dots show whether a Claude Code, Codex, or OpenCode session is working, needs input, or is ready, in its app or in a terminal. A tmux window or iTerm tab running any other program, such as a build or a script, shows Working until the shell prompt returns. The Dictate button controls Superwhisper on the Mac, which records and inserts the transcription into the focused app.

## Run the development build

| Component | Requirements and build |
| --- | --- |
| Mac companion | macOS 13 or later with Xcode command-line tools. Run `bash mac/build.sh`, then open `mac/build/bunnyhop.app`. The app bundles its Python runtime. Turn on Open at login in its Settings to start it when you log in. |
| Android | Android 8 or later. Internal testers can install via Google Play. To build locally, use JDK 17 and Android SDK 36, then run `cd android && ./gradlew assembleDebug`. |
| iPhone and iPad | iOS or iPadOS 15 or later. Open `ios/BunnyHop.xcodeproj` in Xcode and run the BunnyHop scheme. Select your development team for a physical device. |

The companion uses local TLS with a certificate fingerprint from the pairing code. Window and app-specific controls may need macOS Accessibility or Automation permission. Dictation requires Superwhisper, and tmux destinations require an attached tmux client. The companion restarts its bridge, the part that serves phones, if the bridge stops, and writes the bridge's errors to `~/Library/Logs/bunnyhop/companion.log`. After a stop, the bunny menu offers **Open Log…**.

See the [device testing guide](TESTING.md) and [privacy policy](https://michaelhball.github.io/bunnyhop/privacy/).
