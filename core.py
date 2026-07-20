import numpy as np
import scipy.signal as signal
import sounddevice as sd
import keyboard
import webbrowser
import threading
import time
import json
import os
from typing import Optional, Dict, List

FS = 44100
BLOCK_SIZE = 1024
BUFFER_SIZE = 2048

HPF_CUTOFF = 2500.0
HPF_ORDER = 4

CALIBRATION_TIME = 3.0
ONSET_MULTIPLIER = 5.5

GESTURE_WINDOW = 0.65         
TRANSIENT_COOLDOWN = 0.15     

PROFILE_FILE = "gesture_profile.json"
SETTINGS_FILE = "settings.json"

ACTION_OPTIONS = ["None", "Play/Pause Media", "Previous Track", "Next Track", "Open URL"]

DEFAULT_SETTINGS = {
    "minimize_to_tray": True,
    "actions": {
        "snap_1": {"type": "Open URL", "val": "https://chatgpt.com"},
        "tap_1": {"type": "Play/Pause Media", "val": ""},
        "tap_2": {"type": "Previous Track", "val": ""},
        "tap_3": {"type": "Next Track", "val": ""},
        "tap_4": {"type": "Open URL", "val": "https://youtube.com"}
    }
}


class SettingsManager:
    def __init__(self):
        self.config = DEFAULT_SETTINGS.copy()
        self.load_settings()
        self._migrate_legacy_settings()

    def load_settings(self):
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, 'r') as f:
                    data = json.load(f)
                    if "actions" in data:
                        self.config["actions"] = data["actions"]
                    if "minimize_to_tray" in data:
                        self.config["minimize_to_tray"] = data["minimize_to_tray"]
            except Exception as e:
                print(f"Error loading settings: {e}")

    def _migrate_legacy_settings(self):
        actions = self.config["actions"]
        if "snap" in actions:
            actions["snap_1"] = actions.pop("snap")
            self.save_settings()

    def save_settings(self):
        try:
            with open(SETTINGS_FILE, 'w') as f:
                json.dump(self.config, f, indent=4)
        except Exception as e:
            print(f"Error saving settings: {e}")


class GestureController:
    def __init__(self, settings_manager: SettingsManager):
        self.settings_manager = settings_manager
        self.tap_count = 0
        self.snap_count = 0
        self.tap_timer = None
        self.snap_timer = None

    def _execute_action(self, gesture_key: str):
        action = self.settings_manager.config["actions"].get(gesture_key)
        
        if not action or action["type"] == "None":
            print(f"[{gesture_key.upper()}] -> No action bound.")
            return

        act_type = action["type"]
        val = action["val"]

        print(f"[{gesture_key.upper()}] -> Executing: {act_type} {f'({val})' if val else ''}")
        
        try:
            if act_type == "Open URL":
                url = val if val.startswith("http") else f"https://{val}"
                threading.Thread(target=lambda: webbrowser.open(url), daemon=True).start()
            elif act_type == "Play/Pause Media":
                keyboard.send('play/pause media')
            elif act_type == "Previous Track":
                keyboard.send('previous track')
            elif act_type == "Next Track":
                keyboard.send('next track')
        except Exception as e:
            print(f"Action failed: {e}")

    def register_snap(self):
        self.snap_count += 1
        if self.snap_timer is not None:
            self.snap_timer.cancel()
        self.snap_timer = threading.Timer(GESTURE_WINDOW, self._evaluate_snaps)
        self.snap_timer.start()

    def _evaluate_snaps(self):
        count = self.snap_count
        self.snap_count = 0
        self.snap_timer = None
        print("\n" + "="*40)
        self._execute_action(f"snap_{count}")
        print("="*40 + "\n")

    def register_tap(self):
        self.tap_count += 1
        if self.tap_timer is not None:
            self.tap_timer.cancel()
        self.tap_timer = threading.Timer(GESTURE_WINDOW, self._evaluate_taps)
        self.tap_timer.start()

    def _evaluate_taps(self):
        count = self.tap_count
        self.tap_count = 0
        self.tap_timer = None
        print("\n" + "="*40)
        self._execute_action(f"tap_{count}")
        print("="*40 + "\n")


class AudioDSP:
    def __init__(self, controller: GestureController):
        self.controller = controller
        
        nyquist = 0.5 * FS
        norm_cutoff = HPF_CUTOFF / nyquist
        self.b, self.a = signal.butter(HPF_ORDER, norm_cutoff, btype='high')
        self.zi = signal.lfilter_zi(self.b, self.a)
        
        self.raw_buffer = np.zeros(BUFFER_SIZE)
        self.filt_buffer = np.zeros(BUFFER_SIZE)
        
        self.baseline_rms = 0.0
        self.onset_threshold = 0.0
        self.cooldown_blocks = 0
        self.in_transient = False
        self.transient_blocks = 0
        
        self.profile = {}
        self.calibration_mode = None
        self.temp_features = []
        
        self.stream = None
        self.is_running = False

    def load_profile(self):
        if os.path.exists(PROFILE_FILE):
            try:
                with open(PROFILE_FILE, 'r') as f:
                    self.profile = json.load(f)
                
                required_keys = ['baseline_rms', 'onset_threshold', 'snap_profile', 'tap_profile']
                if not all(key in self.profile for key in required_keys):
                    print("Profile is incomplete or corrupted. Please click 'Recalibrate'.")
                    self.profile = {} 
                    return False
                
                self.baseline_rms = self.profile['baseline_rms']
                self.onset_threshold = self.baseline_rms * ONSET_MULTIPLIER
                print(f"Loaded existing profile from '{PROFILE_FILE}'.")
                return True
            except Exception as e:
                print(f"Error loading profile: {e}")
                self.profile = {}
        return False

    def start_stream(self):
        if self.is_running: return
        if not self.profile:
            print("Cannot start: No calibration profile found. Please calibrate first.")
            return
            
        self.is_running = True
        self.stream = sd.InputStream(samplerate=FS, channels=1, blocksize=BLOCK_SIZE, callback=self.audio_callback)
        self.stream.start()
        print("\n▶ Engine Started. Listening for gestures...")

    def stop_stream(self):
        if not self.is_running: return
        self.is_running = False
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        print("\n⏹ Engine Stopped.")

    def run_full_calibration(self):
        was_running = self.is_running
        if was_running: self.stop_stream()
        
        print("\n=== STARTING CALIBRATION ===")
        print(f"\nStep 1/3: Calibrating background noise for {CALIBRATION_TIME} seconds...")
        print("Please remain quiet...")
        rms_list = []
        
        def bg_callback(indata, frames, time_info, status):
            audio = indata[:, 0]
            filtered, self.zi = signal.lfilter(self.b, self.a, audio, zi=self.zi)
            rms = np.sqrt(np.mean(filtered**2) + 1e-12)
            rms_list.append(rms)

        with sd.InputStream(samplerate=FS, channels=1, blocksize=BLOCK_SIZE, callback=bg_callback):
            time.sleep(CALIBRATION_TIME)

        self.baseline_rms = float(np.mean(rms_list))
        self.onset_threshold = self.baseline_rms * ONSET_MULTIPLIER
        print(f"-> Baseline RMS: {self.baseline_rms:.6f}")
        print(f"-> Onset Threshold: {self.onset_threshold:.6f}")

        self.profile = {'baseline_rms': self.baseline_rms, 'onset_threshold': self.onset_threshold}
        self._record_gesture_profile("snap", 3)
        self._record_gesture_profile("tap", 3)

        with open(PROFILE_FILE, 'w') as f:
            json.dump(self.profile, f, indent=4)
        print(f"\nCalibration saved to '{PROFILE_FILE}'.")
        
        if was_running:
            self.start_stream()

    def _record_gesture_profile(self, gesture_name: str, count: int):
        print(f"\nStep {2 if gesture_name == 'snap' else 3}/3: Calibrating {gesture_name.upper()}S")
        self.temp_features = []
        self.calibration_mode = gesture_name

        with sd.InputStream(samplerate=FS, channels=1, blocksize=BLOCK_SIZE, callback=self.audio_callback):
            for i in range(count):
                print(f"Please {gesture_name} ({i+1}/{count})...")
                start_len = len(self.temp_features)
                while len(self.temp_features) == start_len:
                    time.sleep(0.05)
                print("Got it!")
                time.sleep(0.5)

        self.calibration_mode = None
        
        avg_features = {}
        for key in self.temp_features[0].keys():
            avg_features[key] = sum(f[key] for f in self.temp_features) / count
            
        self.profile[f"{gesture_name}_profile"] = avg_features
        print(f"-> Saved {gesture_name.upper()} profile.")

    def audio_callback(self, indata, frames, time_info, status):
        audio = indata[:, 0]
        filtered, self.zi = signal.lfilter(self.b, self.a, audio, zi=self.zi)
        
        self.raw_buffer = np.roll(self.raw_buffer, -frames)
        self.raw_buffer[-frames:] = audio
        self.filt_buffer = np.roll(self.filt_buffer, -frames)
        self.filt_buffer[-frames:] = filtered

        if self.cooldown_blocks > 0:
            self.cooldown_blocks -= 1
            return

        f_rms = np.sqrt(np.mean(filtered**2) + 1e-12)

        if f_rms > self.onset_threshold:
            self.transient_blocks += 1
            if not self.in_transient:
                self.in_transient = True
                self.extract_and_classify()
        else:
            if self.in_transient:
                self.in_transient = False
                self.transient_blocks = 0
                self.cooldown_blocks = int((FS / BLOCK_SIZE) * TRANSIENT_COOLDOWN)

    def extract_and_classify(self):
        raw = self.raw_buffer
        filt = self.filt_buffer
        
        rms_val = np.sqrt(np.mean(filt**2) + 1e-12)
        peak_val = np.max(np.abs(filt))
        crest_factor = peak_val / rms_val
        zcr = np.sum(np.abs(np.diff(np.sign(raw)))) / (2.0 * len(raw))

        window = np.hanning(len(raw))
        windowed = raw * window
        fft_mag = np.abs(np.fft.rfft(windowed))
        energy = fft_mag ** 2
        sum_energy = np.sum(energy) + 1e-12
        freqs = np.fft.rfftfreq(len(raw), 1/FS)

        centroid = np.sum(freqs * energy) / sum_energy
        hf_energy = np.sum(energy[freqs > 4000])
        hf_ratio = hf_energy / sum_energy
        
        cum_energy = np.cumsum(energy)
        rolloff_idx = np.where(cum_energy >= 0.85 * sum_energy)[0]
        rolloff = freqs[rolloff_idx[0]] if len(rolloff_idx) > 0 else 0.0

        features = {
            "centroid": float(centroid),
            "crest": float(crest_factor),
            "hf_ratio": float(hf_ratio),
            "zcr": float(zcr),
            "rolloff": float(rolloff)
        }

        if self.calibration_mode is not None:
            self.temp_features.append(features)
        else:
            self.score_and_trigger(features, rms_val)

    def _calculate_distance(self, current, target):
        weights = {"hf_ratio": 2.5, "crest": 2.0, "centroid": 1.0, "rolloff": 0.5, "zcr": 0.2}
        floors = {"hf_ratio": 0.05, "crest": 5.0, "centroid": 500.0, "rolloff": 500.0, "zcr": 0.02}

        error = 0.0
        total_weight = 0.0
        
        for key in target.keys():
            weight = weights.get(key, 1.0)
            floor = floors.get(key, 0.1)
            denominator = max(target[key], floor)
            diff = abs(current[key] - target[key]) / denominator
            error += diff * weight
            total_weight += weight
            
        return error / total_weight

    def score_and_trigger(self, features, rms):
        snap_error = self._calculate_distance(features, self.profile["snap_profile"])
        tap_error = self._calculate_distance(features, self.profile["tap_profile"])

        MAX_ALLOWED_ERROR = 0.80 
        CONFIDENCE_MARGIN = 0.15 

        if snap_error < tap_error:
            if snap_error < MAX_ALLOWED_ERROR and (tap_error - snap_error) >= CONFIDENCE_MARGIN:
                self.controller.register_snap()
        else:
            if tap_error < MAX_ALLOWED_ERROR and (snap_error - tap_error) >= CONFIDENCE_MARGIN:
                self.controller.register_tap()