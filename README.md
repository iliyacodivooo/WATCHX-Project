# Anti-Cheating System v10.0 - Professional Edition

A professional computer vision-based exam monitoring application that detects cheating behaviors in real-time using advanced AI and machine learning techniques.

## Features

### Real-Time Detection
- **Head Position Tracking**: Monitors head yaw and pitch to detect turning away from the screen
- **Mouth Opening Detection**: Identifies speaking or mouthing answers
- **Gaze Tracking**: Tracks eye movement to detect looking away from the exam area
- **Multi-Violation Monitoring**: Simultaneously tracks multiple cheating indicators

### Professional UI
- Modern, dark-themed interface using CustomTkinter
- Real-time dashboard with live statistics
- Configurable thresholds and settings
- Comprehensive event logging
- Progress bars for violation build-up
- Exportable reports in text format

### Advanced Features
- **Calibration System**: Personalizes detection for individual users
- **Violation Timing**: 2-second grace period before triggering alarms
- **Audio Alerts**: Sound notifications for detected violations
- **Session Management**: Reset functionality for new exam sessions
- **Comprehensive Reporting**: Detailed statistics and event logs

## Installation

### Prerequisites
- Python 3.8 or higher
- Webcam/camera device
- Speakers for audio alerts

### Setup
1. Clone or download the project files
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Ensure `beep.mp3` sound file is in the same directory
4. Run the application:
   ```bash
   python main.py
   ```

## Usage

### Getting Started
1. Launch the application
2. Click "Calibrate" and look straight at the camera for a few seconds
3. Click "Calibrate (Done!)" when calibration completes
4. The system will begin monitoring automatically

### Controls
- **Pause/Resume Monitoring**: Temporarily stop/start detection
- **Calibrate**: Reset baseline measurements for current user
- **Settings**: Adjust detection thresholds and parameters
- **Reset Session**: Clear all statistics and start fresh
- **Export Report**: Save session data to a text file

### Understanding the Dashboard
- **Yaw/Pitch**: Head rotation angles (net values after calibration)
- **Mouth Delta**: Mouth opening measurement
- **Gaze Delta**: Eye position deviation
- **Progress Bars**: Build-up to alarm triggers (2-second delay)
- **Real-Time Score**: Live violation statistics
- **Event Log**: Timestamped detection events

## Configuration

Modify `config.py` to adjust:
- Detection thresholds (YAW_THRESHOLD, MOUTH_RATIO_DELTA_THRESHOLD, etc.)
- Alarm settings (duration, sound file)
- MediaPipe parameters
- GUI appearance

## Architecture

### Modular Design
- **config.py**: Centralized configuration management
- **detector.py**: Face detection and analysis logic
- **gui.py**: User interface components
- **logger.py**: Logging and event management
- **main.py**: Application entry point

### Key Classes
- **FaceDetector**: Handles MediaPipe processing and violation detection
- **AntiCheatingGUI**: Manages the graphical interface and user interactions

## Testing

Run unit tests:
```bash
python -m pytest test_detector.py -v
```

## Technical Details

### Computer Vision Pipeline
1. **Face Detection**: MediaPipe Face Mesh for landmark extraction
2. **Pose Estimation**: solvePnP for 3D head pose calculation
3. **Feature Analysis**: Mouth ratio and iris position calculations
4. **Violation Logic**: Threshold-based detection with timing delays
5. **Statistics Tracking**: Real-time accumulation of violation metrics

### Detection Algorithms
- **Head Pose**: Uses facial landmarks to estimate 3D orientation
- **Mouth Opening**: Ratio of lip distance to eye width
- **Gaze Tracking**: Iris position relative to eye corners

## License

This project is for educational and professional monitoring purposes. Ensure compliance with local privacy laws and regulations.

## Version History

- **v10.0**: Complete professional refactor with modular architecture
- Added gaze tracking, settings dialog, session management
- Improved UI/UX and error handling
- Comprehensive testing and documentation

## Support

For issues or questions, please check the event log for detailed error messages and ensure all dependencies are properly installed.