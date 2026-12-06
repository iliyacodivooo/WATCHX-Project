# WATCHX: AI Exam Proctoring

![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)
![OpenCV](https://img.shields.io/badge/OpenCV-computer%20vision-5C3EE8?logo=opencv&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-web%20platform-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)

WATCHX monitors online exams with computer vision. It detects suspicious behavior in real time (head turning, looking away from the screen, mouth movement) and gives institutions a clear record of each session.

It comes in two parts:

- **Desktop app** (`main.py`): a real-time proctoring dashboard built with CustomTkinter.
- **Web platform** (`run_web.py`): a FastAPI system with separate panels for students, professors and administrators, and a client-side AI proctor that runs in the browser.

<!-- TODO: add a short demo GIF and a screenshot, then uncomment:
![Dashboard](docs/dashboard.png)
![Demo](docs/demo.gif)
-->

## How detection works

```mermaid
flowchart LR
    A[Webcam frame] --> B[MediaPipe Face Mesh<br/>facial landmarks]
    B --> C[Head pose<br/>solvePnP: yaw, pitch]
    B --> D[Mouth opening<br/>lip distance / eye width]
    B --> E[Gaze<br/>iris vs. eye corners]
    C --> F[Threshold logic<br/>2 s grace period]
    D --> F
    E --> F
    F --> G[Audio alert]
    F --> H[Event log + statistics]
    H --> I[Exportable report]
```

## Features

- **Head position tracking:** yaw and pitch to detect turning away from the screen.
- **Mouth opening detection:** flags speaking or mouthing answers.
- **Gaze tracking:** iris position relative to the eye corners.
- **Calibration:** personalizes the baseline for each user.
- **Grace period:** a violation must persist for 2 seconds before an alarm triggers.
- **Reporting:** live dashboard, timestamped event log and text report export.
- **Web platform:** role-based panels (student, professor, administrator), WebSockets, PostgreSQL storage, Docker deployment with Nginx and HTTPS.

## Tech stack

| Area | Tools |
| --- | --- |
| Vision | Python, OpenCV, MediaPipe, NumPy |
| Desktop UI | CustomTkinter, Pillow |
| Web backend | FastAPI, Uvicorn, WebSockets, PostgreSQL (psycopg) |
| Deployment | Docker, Docker Compose, Nginx |
| Testing | pytest |

## Quick start

### Desktop app

```bash
pip install -r requirements.txt
python main.py
```

Needs Python 3.8+, a webcam and speakers. Click **Calibrate**, look straight at the camera for a few seconds, and monitoring starts automatically.

### Web platform

```bash
pip install -r requirements-web.txt
python run_web.py
```

For a production setup with Docker and HTTPS, see [`DEPLOY.md`](DEPLOY.md) (Persian). The user guide for students, professors and administrators is in [`SITE_GUIDE.md`](SITE_GUIDE.md) (Persian).

## Configuration

Edit `config.py` to tune detection thresholds (for example `YAW_THRESHOLD`, `MOUTH_RATIO_DELTA_THRESHOLD`), alarm settings, MediaPipe parameters and the UI.

## Project structure

```
config.py      thresholds and settings
detector.py    face detection and violation logic
gui.py         desktop interface
logger.py      event logging
main.py        desktop entry point
run_web.py     web platform entry point
web/           backend and frontend of the web platform
deploy/        Nginx configuration
```

## Tests

```bash
python -m pytest test_detector.py -v
```

## Responsible use

Automated detection can produce false positives, so use it to support a human reviewer, not to decide outcomes on its own. Tell test-takers what is monitored and make sure you comply with local privacy laws and regulations.

## License

This project is for educational and professional monitoring purposes.

## Version history

- **v10.0:** professional refactor with a modular architecture, gaze tracking, settings dialog, session management and tests.

## Author

Iliya, Computer Engineering student. GitHub: [iliyacodivooo](https://github.com/iliyacodivooo) · Telegram: [@iliya_sarkani](https://t.me/iliya_sarkani)
