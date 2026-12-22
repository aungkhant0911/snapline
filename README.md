# Snapline

![Snapline banner](assets/banner.png)

**Draw a rectangle. Press F9. Keep the good part.**  
A tiny Windows screen recorder with Snipping Tool speed and an instant trim editor.

![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows&logoColor=white) ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white) ![PySide6](https://img.shields.io/badge/UI-PySide6-41CD52?style=flat-square&logo=qt&logoColor=white) ![MIT license](https://img.shields.io/badge/License-MIT-2EA44F?style=flat-square)

Snapline is a deliberately small screen recorder. Draw a rectangle around any part of your desktop, press **F9** when you are done, trim the start and end on the spot, and save. Optional system sound is captured through Windows loopback, and can be kept or dropped at save time.

No accounts. No settings maze. No tray icon. No clip library. One job, done cleanly.

![Snapline trim editor](docs/screenshots/editor.png)

## The whole workflow

1. **Draw** — click **New recording** or press `Ctrl+Shift+R`, then drag the area to capture.
2. **Record** — an optional **Record system sound** switch sits on the home screen, ticked by default when a playback device is available.
3. **Stop** — press `F9` (or click **Stop**) to open the editor, or **Cancel** to throw the recording away.
4. **Trim and save** — drag the blue IN / OUT handles, then save with **Include sound** on or off.

Saving an untrimmed clip is an instant, lossless copy. A trimmed clip is re-encoded for clean cuts.

## Screenshots

| Home | Draw a region |
| :---: | :---: |
| ![Home screen](docs/screenshots/home.png) | ![Drawing a recording region](docs/screenshots/select.png) |
| **Recording** | **Sound-aware saving** |
| ![Recording pill and region frame](docs/screenshots/record.png) | ![Include sound toggle states](docs/screenshots/sound-toggle.png) |

## Why it feels different

- **Selection first.** The desktop dims, a magnifier follows the pointer, and the chosen rectangle is shown in real pixels.
- **F9 ends it from anywhere.** A system-wide hotkey stops the recording even while the app you are recording has focus.
- **Trim immediately.** The editor opens with a filmstrip, draggable IN / OUT handles, a playhead, and a silent preview of the kept range.
- **Sound on your terms.** Record what this PC plays, then uncheck **Include sound** to export a video-only file.
- **Cancel is one click.** The recording pill can discard a take and clean up its draft without opening the editor.
- **Quiet by design.** 30 fps H.264 MP4, pointer captured, no microphone, no telemetry.

## Run it

**Requirements:** Windows 10/11 (64-bit) and Python 3.12.

```powershell
git clone https://github.com/aungkhant0911/snapline.git
cd snapline
```

Then double-click **`run.bat`**. It creates `.venv`, installs the dependencies, and launches Snapline.

### Manual setup

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python app.py
```

## Sound

- **Record system sound** records the Windows loopback of the current default playback device — speakers or headphones, meaning what you hear, not the microphone.
- If no playback device exists, the option stays unticked and Home shows a short status message. If audio fails mid-recording, Snapline finishes a video-only clip and warns you in the editor.
- **Include sound** in the editor probes the actual draft MP4 with FFmpeg. It is **checked and enabled** when the file contains an audio stream, and **unchecked and disabled** when the clip is silent.
- Unchecking it exports a video-only MP4. Audio is AAC stereo at 48 kHz when included.
- The preview is intentionally silent; the saved file follows the **Include sound** toggle.

## Output

- H.264 MP4 at 30 fps, with AAC system audio when included.
- The mouse pointer is included; the microphone is not recorded.
- The Save dialog opens in `Videos\Snapline` by default.
- Temporary drafts live in `%LOCALAPPDATA%\Snapline\drafts` and are removed after saving, cancelling, discarding, or 24 hours.
- `Ctrl+Shift+R` and `F9` are system-wide while Snapline is running.
- The recording pill is excluded from capture on Windows 10 2004+; otherwise it sits outside the selected area.

## Built with

| Piece | Role |
| --- | --- |
| [PySide6 Essentials](https://doc.qt.io/qtforpython-6/) | Frameless windows, custom-painted UI, timeline and preview |
| [mss](https://github.com/BoboTiG/python-mss) | Fast region screen capture with cursor |
| [OpenCV](https://opencv.org/) | Clip metadata, frame scrubbing and filmstrip thumbnails |
| [FFmpeg](https://ffmpeg.org/) via [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) | H.264 / AAC encoding, audio muxing and clean exports |
| [SoundCard](https://github.com/bastibe/SoundCard) | Windows WASAPI loopback capture of system sound |

## Project layout

```text
snapline/
  app.py            App orchestration, hotkeys, main workflow
  snapline/
    capture.py      Selection overlay, region border, recording pill
    recorder.py     Screen + loopback capture, FFmpeg mux/export, audio probe
    editor.py       Preview, trim timeline, native Save flow
    home.py         Compact home screen and sound toggle
    dialogs.py      In-window discard and save-progress sheets
    widgets.py      Custom frameless window, buttons, checkbox chip, toast
    theme.py        Single light design system and Qt stylesheet
    winutil.py      DPI, monitor bounds, capture exclusion, global hotkeys
    icons.py        Inline SVG icons and app mark
    config.py       Draft/output paths
    utils.py        Time and filename formatting
  docs/screenshots/ README images
  assets/           App icon and README banner
  run.bat           One-click setup and launch
```

## Notes and limits

- Windows 10/11 only.
- 30 fps capture; no microphone track.
- Preview playback is video-only.
- Core workflow is deliberately small; issues and focused pull requests are welcome.

## License

[MIT](LICENSE)
