"""
Configuration module for Anti-Cheating Application.
Contains all configurable parameters and settings.
"""

import os

# Thresholds
YAW_THRESHOLD = 16  # Degrees
PITCH_THRESHOLD = 15 # Degrees 
MOUTH_RATIO_DELTA_THRESHOLD = 0.005
GAZE_DELTA_THRESHOLD = 0.1

# Alarm settings
ALARM_SOUND_FILE = 'beep.mp3'
ALARM_DURATION_SEC = 2.0
SOUND_PLAY_COOLDOWN = 2.0

# MediaPipe settings
MAX_NUM_FACES = 1
REFINE_LANDMARKS = True
MIN_DETECTION_CONFIDENCE = 0.5
MIN_TRACKING_CONFIDENCE = 0.5

# GUI settings
WINDOW_TITLE = "Anti-Cheating System v10.0 (Professional)"
WINDOW_WIDTH = 1400
WINDOW_HEIGHT = 900
APPEARANCE_MODE = "dark"

# Logging
LOG_LEVEL = "INFO"
LOG_FILE = "anti_cheating.log"

# Check if sound file exists
if not os.path.exists(ALARM_SOUND_FILE):
    print(f"Warning: Alarm sound file '{ALARM_SOUND_FILE}' not found.")