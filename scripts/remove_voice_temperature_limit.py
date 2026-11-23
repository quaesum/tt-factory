"""Apply the user's requested change to the existing local Voice Studio."""
from pathlib import Path

STUDIO = Path('/home/max/Documents/Codex/2026-11-20/continuing-from-tiktok-chatgpt-conversation-6aecd9dd/outputs/qwen-studio')
TELEMETRY_ONLY = '''"""Temperature telemetry and cooperative cancellation, without thermal limits."""
import time


class GenerationCancelled(Exception):
    pass


class ThermalControl:
    """Keep the checkpoint API used by the model; never delay for temperature."""

    def __init__(self, stop_event, read_temperature, progress, eco=True):
        self.stop_event = stop_event
        self.read_temperature = read_temperature
        self.progress = progress
        self.eco = eco
        self.last_sample = None
        self.peak = None
        # Preserve the metrics contract consumed by app.py and existing reports.
        self.throttle_seconds = 0.0
        self.cooling_seconds = 0.0
        self.cooling_count = 0

    def check_cancelled(self):
        if self.stop_event.is_set():
            raise GenerationCancelled()

    def sample(self):
        now = time.monotonic()
        if self.last_sample is not None and now - self.last_sample < .5:
            return None
        self.last_sample = now
        value = self.read_temperature()
        if value is not None:
            self.peak = value if self.peak is None else max(self.peak, value)
        return value

    def __call__(self):
        self.check_cancelled()
        self.sample()

    def metrics(self):
        return {
            'peak_cpu_c': self.peak,
            'throttle_seconds': self.throttle_seconds,
            'cooling_seconds': self.cooling_seconds,
            'cooling_count': self.cooling_count,
            'temperature_limit_enabled': False,
        }
'''

if __name__ == '__main__':
    thermal = STUDIO / 'thermal_control.py'
    app = STUDIO / 'app.py'
    code = app.read_text()
    old = 'Плавное снижение нагрузки при нагреве. Пауза при устойчивых 87 °C или сразу при 92 °C. Возобновление после устойчивого охлаждения до 80 °C, отдых минимум 10 секунд. Защита действует в обоих режимах.'
    new = 'Температура отображается для информации. Автоматические температурные паузы и замедление отключены.'
    if old not in code and new not in code:
        raise SystemExit('Voice Studio changed since review; inspect app.py before applying.')
    compile(TELEMETRY_ONLY, str(thermal), 'exec')
    updated = code.replace(old, new)
    compile(updated, str(app), 'exec')
    thermal.write_text(TELEMETRY_ONLY)
    app.write_text(updated)
    print('Removed temperature pauses and throttling; telemetry and cancellation preserved.')
