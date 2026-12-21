# Display Match for Windows

Display Match puts the same grayscale and color strips on two screens so you can use either screen as the reference. It lets you preview adjustments on the other screen while you compare them by eye.

## Start

Double-click **Start Display Match.cmd**, or run `py -3 display_match.py` from this folder. It uses Python 3.11 or later with Tkinter. There are no third-party Python dependencies.

1. In Windows, set multiple displays to **Extend**.
2. Pick the **Reference screen** and **Screen to adjust**. Use **Swap** to reverse them.
3. Choose **Show test patterns** to put one comparison strip near the bottom of each screen. **Read brightness** shows both panel levels and starts the target slider at its current level.
4. Start with panel brightness and the white and gray swatches. Enable **Adjust panel brightness in the preview**, set the brightness, and click **Preview for 15 seconds**. Color controls are available in supported Windows display modes.
5. Click **Keep for this session** to leave the adjustment active while the app runs. Click **Restore** or press Esc to go back. The app also attempts restoration on normal exit. Unconfirmed previews time out. If the target disconnects during an adjustment, reconnect it and click **Restore** to retry. Display Match matches the display identity before it writes.
6. Save the adjustment in the **Day** or **Night** slot. Presets are stored locally for the selected pair and direction. When you load one, click **Preview for 15 seconds** to apply it.

## What the controls do

- Panel brightness uses Windows laptop brightness controls or DDC/CI on a compatible external monitor. These are settings in each display's own range. A given percentage can have a different visual brightness on another display.
- Color preview uses an SDR-only driver color ramp when all active desktops are in standard SDR. In some setups an external SDR monitor exposes direct RGB gain instead. Drivers and monitors can reject adjustments. The app checks readback.
- An HDR or Windows advanced-color setup can restrict color adjustment. Brightness and the side-by-side patterns still work where the hardware supports them. **Display settings** opens Windows display controls for checking the selected mode.
- Comparisons are visual. A colorimeter and individually measured color profiles are needed for precise calibration across different panels. Windows Night Light, auto brightness, HDR, and display firmware can change how the panels look over time.

The app works locally. Presets are kept in `%LOCALAPPDATA%\Display Match\presets.json`. It does not change Windows modes or install color profiles.

```powershell
py -3 display_match.py --detect
py -3 display_match.py --detect --json
py -3 -m unittest discover -v
```

`--detect` reads active display modes and brightness. It does not preview or apply an adjustment.

Add `--json` to print an array with each display's `name`, `primary`, `color_mode` and
`brightness_percent`. An unavailable brightness reading is `null`, distinct from a measured
`0`. The JSON omits device paths and instance identifiers. Without `--json`, output stays plain text.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the local test and review workflow.
