import threading
import types
import unittest
from unittest.mock import Mock, patch

from scripts.remove_voice_temperature_limit import STUDIO, TELEMETRY_ONLY


class VoiceStudioTemperatureTests(unittest.TestCase):
    def setUp(self):
        self.module=types.ModuleType('temperature_test')
        exec(compile(TELEMETRY_ONLY,'thermal_control.py','exec'), self.module.__dict__)

    def test_high_temperature_never_waits_or_requests_cooling(self):
        stop=Mock()
        stop.is_set.return_value=False
        stop.wait.side_effect=AssertionError('Temperature control must not wait')
        progress=Mock()
        control=self.module.ThermalControl(stop,lambda:105,progress,eco=True)
        control()
        stop.wait.assert_not_called()
        progress.assert_not_called()
        self.assertEqual(control.metrics()['peak_cpu_c'],105)
        self.assertEqual(control.metrics()['cooling_seconds'],0)
        self.assertEqual(control.metrics()['throttle_seconds'],0)
        self.assertFalse(control.metrics()['temperature_limit_enabled'])

    def test_stop_button_still_cancels_generation(self):
        stop=threading.Event();stop.set()
        control=self.module.ThermalControl(stop,lambda:30,Mock())
        with self.assertRaises(self.module.GenerationCancelled): control()

    def test_missing_temperature_sensor_does_not_block(self):
        control=self.module.ThermalControl(threading.Event(),lambda:None,Mock())
        control()
        self.assertIsNone(control.metrics()['peak_cpu_c'])

    def test_written_voice_studio_module_matches_reviewed_change(self):
        path=STUDIO/'thermal_control.py'
        if not path.exists(): self.skipTest('Voice Studio not installed on this machine')
        self.assertEqual(path.read_text(),TELEMETRY_ONLY)
        self.assertIn('Автоматические температурные паузы и замедление отключены.',(STUDIO/'app.py').read_text())


if __name__=='__main__': unittest.main()
