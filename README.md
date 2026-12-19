# TinyASR Dictation

**Offline Uzbek voice typing for Windows.** Press a hotkey, speak, and watch your words appear live in a small
overlay. Press the hotkey again, and the text is typed into Telegram or any other app you were writing in.

<p align="center"><img src="docs/overlay.png" alt="The dictation overlay: idle, listening, live text, finishing, error" width="300"></p>

- 🇺🇿 **Uzbek in Latin or Cyrillic.** Also supports mixed Uzbek + Russian, and English.
- ⚡ **Live:** text shows up while you talk, one sentence per line.
- 🔒 **100% offline.** Your voice never leaves your PC. There's no account, no internet connection needed, and no
  tracking.
- 🎯 **Stays out of your way.** The overlay never steals focus from the app you're typing in, and clicks pass through
  it while you dictate.
- ✋ **You stay in control.** The app types the text but **never presses Enter**, so you always send the message
  yourself.

---

## Install

**Requirements:** Windows 10 or 11 (64-bit), a microphone, and about 300 MB of disk space. No other software needed.

1. Go to the [**Releases**](../../releases/latest) page and download **`TinyASRDictation-Setup-x.y.z-x64.exe`**.
2. Run it.
   - Windows may show *"Windows protected your PC"* because the installer isn't code-signed. Click **More info** →
     **Run anyway**.
   - No administrator rights are needed: it installs just for your user account.
3. Follow the wizard. You can choose to add a desktop icon and to **start with Windows** (recommended).
4. When it finishes, a 🎤 microphone icon appears in the system tray, at the bottom-right of the taskbar. Click
   `^` if it's hidden.

The Uzbek speech model is included, so it works right away, even offline.

> **Portable version:** don't want to install? Download `TinyASRDictation-win-x64.zip` instead. Unzip it anywhere
> (e.g. `C:\Apps\TinyASRDictation`) and run `TinyASRDictation.exe`.

### Allow microphone access

If the overlay says *microphone access was denied*, open **Windows Settings → Privacy & security → Microphone** and
turn on both **Microphone access** and **Let desktop apps access your microphone**.

---

## How to use

1. Click into the place where you want to type, for example a Telegram chat.
2. Press **Ctrl + Win + Space** and start speaking. The overlay shows your words as you talk.
3. Press **Ctrl + Win + Space** again when you're done. The text is typed where your cursor is.
4. Check it, then press **Enter** yourself to send.

| Shortcut | What it does |
|---|---|
| **Ctrl + Win + Space** | Start dictating / finish and type the text |
| **Ctrl + Win + Enter** | Also finishes and types the text |
| **Esc** | Cancel while dictating (nothing is typed) |

**Tips**

- Pause briefly between sentences. Each finished sentence moves up a line.
- **Change language:** click the language chip on the overlay (**UZ** → **ЎЗ** → **UZ+RU** → **EN** → **AUTO**).
- **Move the overlay:** drag it. It remembers where you put it.
- **Hide it:** click **✕**. The app keeps running in the tray and wakes up when you press the hotkey.
- **Settings:** click **⚙** on the overlay, or right-click the tray icon. You can change shortcuts, microphone,
  spelling style (`o'` or `oʻ`) and more there.

> **About the shortcuts:** Windows normally uses *Ctrl + Win + Space* to switch the keyboard layout and
> *Ctrl + Win + Enter* for Narrator. While TinyASR Dictation runs, it takes over these two shortcuts. Prefer to keep
> the Windows ones? Pick other keys in **Settings → Hotkeys**, e.g. *Ctrl + Alt + Space*.

---

## Troubleshooting

| Problem | What to do |
|---|---|
| Nothing happens when I press the hotkey | Make sure the 🎤 tray icon is there (start the app from the Start menu). Another program may use the same shortcut: choose a different one in Settings → Hotkeys. |
| "Microphone access was denied" | See [Allow microphone access](#allow-microphone-access) above. |
| "The recording is silent" | The wrong microphone is selected, or it's muted. Pick yours in Settings → Audio. |
| The text wasn't typed | It's on the clipboard: click into the text field and press **Ctrl + V**. If the target app runs *as administrator*, Windows blocks typing into it from normal apps. |
| Letters like ö, ğ, ş appear | Turn on Settings → Recognition → **Standard Uzbek Latin spelling**. |
| Recognition feels slow | Settings → Recognition: lower **beam width** to 1–2. Avoid the **AUTO** language, which tries every language. |

Logs (useful for bug reports) are in `%LOCALAPPDATA%\TinyASRDictation\logs\`. Audio is never saved or logged.

---

## Update or uninstall

- **Update:** download the new installer from [Releases](../../releases) and run it. Your settings are kept.
- **Uninstall:** go to **Windows Settings → Apps → Installed apps → TinyASR Dictation → Uninstall**. It asks whether
  to delete your settings as well.

---

## Privacy

Speech recognition runs entirely on your computer with the [TinyASR](https://github.com/dkaraush/tinyasr) engine.
The app makes no network connections at all, except when you click **Download** in *Model management* to fetch a
speech model.

## For developers

Building from source, architecture and tests: see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). It is built on the
GPL-licensed [TinyASR](https://github.com/dkaraush/tinyasr) engine and its Uzbek model, made with
[kotib.ai](https://kotib.ai/).
