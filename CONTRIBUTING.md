# Contributing to Display Match

Start with the [open beginner issues](https://github.com/Foxy9795/display-match/labels/good%20first%20issue). Scope the change to the issue and check for an existing PR before starting.

Run `py -3 -m unittest discover -v` on Windows. The tests use simulated displays and can run without a second monitor. For an app bug, describe the connector, display mode and which screen was the reference. Share only the useful lines from `py -3 display_match.py --detect`.

For a hardware change, test with a small adjustment on the selected display and verify restoration on the same device. Keep monitor identifiers and private presets out of committed test data. For UI changes, attach a screenshot with synthetic or generic display information if it helps the reviewer understand the change.
