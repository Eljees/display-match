import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import display_match
from brightness import Brightness
from match_state import Adjustment, BacklightAdjustment, MonitorColorAdjustment, Presets, Settings, transform
from windows_display import Display, DisplayError


REFERENCE = Display("reference", "ref", "Reference", (0, 0, 100, 100), True, False)
TARGET = Display("target", "target", "Target", (100, 0, 200, 100), False, False)
LINEAR = tuple(i * 257 for i in range(256)) * 3


class SimulatedDisplays:
    def __init__(self):
        self.screens = [REFERENCE, TARGET]
        self.ramps = {"ref": LINEAR, "target": LINEAR}
        self.levels = {"ref": 50, "target": 72}
        self.mirror = False
        self.ignore = False

    def displays(self):
        return self.screens

    def read(self, screen):
        return self.ramps[screen.source]

    def write(self, screen, ramp):
        if not self.ignore:
            self.ramps[screen.source] = ramp
        if self.mirror:
            self.ramps["ref"] = ramp


class SimulatedPanels:
    def __init__(self, displays):
        self.displays = displays

    def read(self, screen):
        return Brightness(0, self.displays.levels[screen.source], 100)

    def write(self, screen, value):
        self.displays.levels[screen.source] = value


class DetectTests(unittest.TestCase):
    def run_detect(self, *args):
        output = io.StringIO()
        with patch.object(display_match, "WindowsDisplays") as backend, \
                patch.object(display_match, "PanelBrightness") as panel, redirect_stdout(output):
            backend.return_value.displays.return_value = [REFERENCE, TARGET]
            panel.return_value.read.side_effect = [Brightness(0, 0, 100), DisplayError("missing target")]
            self.assertEqual(display_match.main(["--detect", *args]), 0)
        return output.getvalue()

    def test_detect_json_keeps_zero_distinct_from_unavailable(self):
        self.assertEqual(json.loads(self.run_detect("--json")), [
            {"name": "Reference", "primary": True, "color_mode": "SDR", "brightness_percent": 0},
            {"name": "Target", "primary": False, "color_mode": "SDR", "brightness_percent": None},
        ])

    def test_detect_keeps_text_by_default(self):
        self.assertEqual(self.run_detect(),
                         "ref  Reference (primary) | SDR | 0% panel brightness\n"
                         "target  Target | SDR | missing target\n")

    def test_json_requires_detect(self):
        with patch.object(display_match, "WindowsDisplays") as backend, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                display_match.main(["--json"])
            self.assertEqual(result.exception.code, 2)
            backend.assert_not_called()


class DisplayMatchTests(unittest.TestCase):
    def setUp(self):
        self.backend = SimulatedDisplays()
        self.adjustment = Adjustment(self.backend)

    def test_neutral_preserves_the_existing_curve(self):
        custom = tuple(reversed(LINEAR))
        self.assertEqual(transform(custom, Settings(brightness=55)), custom)

    def test_warmth_and_tint_adjust_the_expected_channels(self):
        warm = transform(LINEAR, Settings(warmth=15))
        green = transform(LINEAR, Settings(tint=15))
        self.assertGreater(warm[255], warm[767])
        self.assertGreater(green[511], green[255])
        self.assertGreater(green[511], green[767])
        with self.assertRaises(ValueError):
            Settings(brightness=0)

    def test_applies_only_to_the_target_and_restores(self):
        self.assertTrue(self.adjustment.apply(REFERENCE, TARGET, Settings(white=85)))
        self.assertEqual(self.backend.ramps["ref"], LINEAR)
        self.assertNotEqual(self.backend.ramps["target"], LINEAR)
        self.adjustment.restore()
        self.assertEqual(self.backend.ramps["target"], LINEAR)

    def test_recovers_when_the_driver_mirrors_a_write(self):
        self.backend.mirror = True
        with self.assertRaisesRegex(DisplayError, "another screen"):
            self.adjustment.apply(REFERENCE, TARGET, Settings(warmth=10))
        self.assertEqual(self.backend.ramps, {"ref": LINEAR, "target": LINEAR})

    def test_detects_a_silent_driver_no_op(self):
        self.backend.ignore = True
        with self.assertRaisesRegex(DisplayError, "did not retain"):
            self.adjustment.apply(REFERENCE, TARGET, Settings(warmth=10))

    def test_advanced_color_is_rejected_before_any_write(self):
        self.backend.screens[0] = Display("reference", "ref", "Reference", (0, 0, 100, 100), True, True)
        with self.assertRaisesRegex(DisplayError, "extended SDR"):
            self.adjustment.apply(REFERENCE, TARGET, Settings(warmth=10))
        self.assertEqual(self.backend.ramps["target"], LINEAR)

    def test_brightness_changes_only_target_and_restores(self):
        power = BacklightAdjustment(self.backend, SimulatedPanels(self.backend))
        self.assertTrue(power.apply(TARGET, 60))
        self.assertEqual(self.backend.levels, {"ref": 50, "target": 60})
        power.restore()
        self.assertEqual(self.backend.levels, {"ref": 50, "target": 72})

    def test_restore_preserves_a_brightness_change_made_elsewhere(self):
        power = BacklightAdjustment(self.backend, SimulatedPanels(self.backend))
        power.apply(TARGET, 60)
        self.backend.levels["target"] = 63
        with self.assertRaisesRegex(DisplayError, "outside Display Match"):
            power.restore()
        self.assertEqual(self.backend.levels["target"], 63)

    def test_external_rgb_gains_are_relative_and_reversible(self):
        class RgbPanel:
            def __init__(self):
                self.gains = {0: 55, 1: 60, 2: 65}

            def read_color(self, _display):
                return tuple(Brightness(0, native, 100) for native in self.gains.values())

            def write_color(self, _display, changes):
                self.gains.update(changes)

        panel = RgbPanel()
        color = MonitorColorAdjustment(self.backend, panel)
        self.assertTrue(color.apply(TARGET, Settings(warmth=20)))
        self.assertEqual(panel.gains, {0: 55, 1: 60, 2: 52})
        color.restore()
        self.assertEqual(panel.gains, {0: 55, 1: 60, 2: 65})

    def test_gamma_restore_waits_for_the_same_display_to_reconnect(self):
        self.adjustment.apply(REFERENCE, TARGET, Settings(white=88))
        replacement = Display("replacement", "target", "Replacement", TARGET.area, False, False)
        self.backend.screens = [REFERENCE, replacement]
        with self.assertRaisesRegex(DisplayError, "reconnecting"):
            self.adjustment.restore()
        self.assertNotEqual(self.backend.ramps["target"], LINEAR)
        self.backend.screens = [REFERENCE, TARGET]
        self.adjustment.restore()
        self.assertEqual(self.backend.ramps["target"], LINEAR)

    def test_brightness_restore_retries_after_a_failed_write(self):
        class UnstablePanel(SimulatedPanels):
            fail = False

            def write(self, screen, value):
                if self.fail:
                    raise DisplayError("Monitor is busy.")
                super().write(screen, value)

        panel = UnstablePanel(self.backend)
        power = BacklightAdjustment(self.backend, panel)
        self.assertTrue(power.apply(TARGET, 60))
        panel.fail = True
        with self.assertRaisesRegex(DisplayError, "Monitor is busy"):
            power.restore()
        self.assertEqual(self.backend.levels["target"], 60)
        panel.fail = False
        power.restore()
        self.assertEqual(self.backend.levels["target"], 72)

    def test_brightness_restore_does_not_follow_a_reused_display_index(self):
        power = BacklightAdjustment(self.backend, SimulatedPanels(self.backend))
        power.apply(TARGET, 60)
        replacement = Display("replacement", "target", "Replacement", TARGET.area, False, False)
        self.backend.screens = [REFERENCE, replacement]
        with self.assertRaisesRegex(DisplayError, "disconnected"):
            power.restore()
        self.assertEqual(self.backend.levels["target"], 60)
        self.backend.screens = [REFERENCE, TARGET]
        power.restore()
        self.assertEqual(self.backend.levels["target"], 72)

    def test_presets_belong_to_direction_and_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            presets = Presets(Path(directory, "presets.json"))
            settings = Settings(white=82, brightness=60)
            presets.put(REFERENCE, TARGET, "Day", settings)
            self.assertEqual(presets.get(REFERENCE, TARGET, "Day"), settings)
            self.assertIsNone(presets.get(TARGET, REFERENCE, "Day"))
            self.assertIsNone(presets.get(REFERENCE, TARGET, "Night"))


if __name__ == "__main__":
    unittest.main()
