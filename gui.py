"""
GUI module for Anti-Cheating Application.
Handles the graphical user interface using CustomTkinter.
"""

import customtkinter as ctk
from PIL import Image, ImageTk
from tkinter import filedialog, Toplevel
import cv2
import time
import threading
from playsound import playsound
from config import *
from logger import log_event, log_error


class AntiCheatingGUI:
    def __init__(self, root, detector):
        self.root = root
        self.detector = detector
        self.root.title(WINDOW_TITLE)
        self.root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
        ctk.set_appearance_mode(APPEARANCE_MODE)

        # State variables
        self.is_monitoring = True
        self.is_calibrating = True  # شروع خودکار کالیبراسیون هنگام باز شدن اپلیکیشن
        self.calibration_timer = time.time()  # زمان‌سنج کالیبراسیون
        self.alarm_is_playing = False
        self.cap = cv2.VideoCapture(0)

        # Setup UI
        self._setup_ui()

        # Start update loop
        self.update_frame()

    def _setup_ui(self):
        """Setup the user interface."""
        self.root.grid_columnconfigure(0, weight=2)
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)

        # Video feed
        self.video_label = ctk.CTkLabel(self.root, text="Loading Video...")
        self.video_label.grid(row=0, column=0, padx=20, pady=20, sticky="nsew")

        # Dashboard
        self.dashboard_frame = ctk.CTkFrame(self.root, corner_radius=15)
        self.dashboard_frame.grid(row=0, column=1, padx=20, pady=20, sticky="nsew")

        self._setup_dashboard()

    def _setup_dashboard(self):
        """Setup dashboard components."""
        self.label_title = ctk.CTkLabel(
            self.dashboard_frame, text="Dashboard",
            font=ctk.CTkFont(size=20, weight="bold")
        )
        self.label_title.grid(row=0, column=0, columnspan=3, padx=20, pady=(20, 10))

        # Controls
        self._setup_controls()

        # Data labels
        self._setup_data_labels()

        # Progress bars
        self._setup_progress_bars()

        # Score section
        self._setup_score_section()

        # Alert section
        self._setup_alert_section()

        # Log section
        self._setup_log_section()

    def _setup_controls(self):
        """Setup control buttons."""
        self.controls_frame = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        self.controls_frame.grid(row=1, column=0, columnspan=3, padx=20, pady=5, sticky="ew")
        self.controls_frame.grid_columnconfigure(0, weight=1)
        self.controls_frame.grid_columnconfigure(1, weight=1)
        self.controls_frame.grid_columnconfigure(2, weight=1)

        self.btn_toggle = ctk.CTkButton(
            self.controls_frame, text="Pause Monitoring",
            command=self.toggle_monitoring
        )
        self.btn_toggle.grid(row=0, column=0, padx=5, pady=5, sticky="ew")

        self.btn_calibrate = ctk.CTkButton(
            self.controls_frame, text="Calibrating... Look Straight!",
            command=self.start_calibration, state="disabled"
        )
        self.btn_calibrate.grid(row=0, column=1, padx=5, pady=5, sticky="ew")

        self.btn_export = ctk.CTkButton(
            self.controls_frame, text="Export Report",
            command=self.export_log, fg_color="#004C99"
        )
        self.btn_export.grid(row=0, column=2, padx=5, pady=5, sticky="ew")

        self.btn_settings = ctk.CTkButton(
            self.controls_frame, text="Settings",
            command=self.open_settings, fg_color="#009900"
        )
        self.btn_settings.grid(row=1, column=0, padx=5, pady=5, sticky="ew")

        self.btn_reset = ctk.CTkButton(
            self.controls_frame, text="Reset Session",
            command=self.reset_session, fg_color="#990000"
        )
        self.btn_reset.grid(row=1, column=1, padx=5, pady=5, sticky="ew")

        self.btn_about = ctk.CTkButton(
            self.controls_frame, text="About",
            command=self.show_about
        )
        self.btn_about.grid(row=1, column=2, padx=5, pady=5, sticky="ew")

    def _setup_data_labels(self):
        """Setup data display labels."""
        self.label_yaw = ctk.CTkLabel(
            self.dashboard_frame, text="Yaw (Net): --",
            font=ctk.CTkFont(size=16)
        )
        self.label_yaw.grid(row=2, column=0, columnspan=3, padx=20, pady=5, sticky="w")

        self.label_pitch = ctk.CTkLabel(
            self.dashboard_frame, text="Pitch (Net): --",
            font=ctk.CTkFont(size=16)
        )
        self.label_pitch.grid(row=3, column=0, columnspan=3, padx=20, pady=5, sticky="w")

        self.label_mouth_ratio = ctk.CTkLabel(
            self.dashboard_frame, text="Mouth Delta: --",
            font=ctk.CTkFont(size=16)
        )
        self.label_mouth_ratio.grid(row=4, column=0, columnspan=3, padx=20, pady=5, sticky="w")

        self.label_gaze = ctk.CTkLabel(
            self.dashboard_frame, text="Gaze (Delta): --",
            font=ctk.CTkFont(size=16)
        )
        self.label_gaze.grid(row=5, column=0, columnspan=3, padx=20, pady=5, sticky="w")

    def _setup_progress_bars(self):
        """Setup progress bars for violations."""
        self.label_progress_head = ctk.CTkLabel(
            self.dashboard_frame, text=f"Head Turn/Pitch Violation ({ALARM_DURATION_SEC}s)"
        )
        self.label_progress_head.grid(row=6, column=0, columnspan=3, padx=20, pady=(10, 0), sticky="w")
        self.progressbar_head = ctk.CTkProgressBar(
            self.dashboard_frame, orientation="horizontal", progress_color="#F08080"
        )
        self.progressbar_head.set(0)
        self.progressbar_head.grid(row=7, column=0, columnspan=3, padx=20, pady=(0, 10), sticky="ew")

        self.label_progress_mouth = ctk.CTkLabel(
            self.dashboard_frame, text=f"Mouth Open Violation ({ALARM_DURATION_SEC}s)"
        )
        self.label_progress_mouth.grid(row=8, column=0, columnspan=3, padx=20, pady=(10, 0), sticky="w")
        self.progressbar_mouth = ctk.CTkProgressBar(
            self.dashboard_frame, orientation="horizontal", progress_color="#F08080"
        )
        self.progressbar_mouth.set(0)
        self.progressbar_mouth.grid(row=9, column=0, columnspan=3, padx=20, pady=(0, 10), sticky="ew")

        self.label_progress_gaze = ctk.CTkLabel(
            self.dashboard_frame, text=f"Gaze Violation ({ALARM_DURATION_SEC}s)"
        )
        self.label_progress_gaze.grid(row=10, column=0, columnspan=3, padx=20, pady=(10, 0), sticky="w")
        self.progressbar_gaze = ctk.CTkProgressBar(
            self.dashboard_frame, orientation="horizontal", progress_color="#F08080"
        )
        self.progressbar_gaze.set(0)
        self.progressbar_gaze.grid(row=11, column=0, columnspan=3, padx=20, pady=(0, 10), sticky="ew")

    def _setup_score_section(self):
        """Setup real-time score display."""
        self.score_frame = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        self.score_frame.grid(row=12, column=0, columnspan=3, padx=20, pady=10, sticky="ew")

        self.score_label = ctk.CTkLabel(
            self.score_frame, text="Real-Time Score",
            font=ctk.CTkFont(size=16, weight="bold")
        )
        self.score_label.pack()

        self.score_head_label = ctk.CTkLabel(
            self.score_frame, text="Head Turn/Pitch Time: 0.0s", text_color="gray"
        )
        self.score_head_label.pack(anchor="w")

        self.score_mouth_label = ctk.CTkLabel(
            self.score_frame, text="Mouth Open Time: 0.0s", text_color="gray"
        )
        self.score_mouth_label.pack(anchor="w")

        self.score_gaze_label = ctk.CTkLabel(
            self.score_frame, text="Gaze Violation Time: 0.0s", text_color="gray"
        )
        self.score_gaze_label.pack(anchor="w")

        self.score_total_label = ctk.CTkLabel(
            self.score_frame, text="Total Violation %: 0.0%",
            font=ctk.CTkFont(size=16)
        )
        self.score_total_label.pack(anchor="w", pady=(5, 0))

    def _setup_alert_section(self):
        """Setup alert display."""
        self.alert_frame = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        self.alert_frame.grid(row=13, column=0, columnspan=3, padx=20, pady=5, sticky="sew")
        self.label_alert = ctk.CTkLabel(
            self.alert_frame, text="", font=ctk.CTkFont(size=22, weight="bold"),
            text_color="#E04040"
        )

    def _setup_log_section(self):
        """Setup event log display."""
        self.log_label = ctk.CTkLabel(
            self.dashboard_frame, text="Event Log",
            font=ctk.CTkFont(size=16, weight="bold")
        )
        self.log_label.grid(row=14, column=0, columnspan=3, padx=20, pady=(10, 0), sticky="w")

        self.log_textbox = ctk.CTkTextbox(
            self.dashboard_frame, height=150, state="disabled",
            font=("Arial", 12)
        )
        self.log_textbox.grid(row=15, column=0, columnspan=3, padx=20, pady=10, sticky="nsew")
        self.dashboard_frame.grid_rowconfigure(15, weight=1)

    def toggle_monitoring(self):
        """Toggle monitoring on/off."""
        self.is_monitoring = not self.is_monitoring
        if self.is_monitoring:
            self.btn_toggle.configure(text="Pause Monitoring", fg_color=None)
            self.detector.last_frame_time = time.time()
        else:
            self.btn_toggle.configure(text="Resume Monitoring", fg_color="gray")
            self.detector.reset_violations()
        self.log_event(f"Monitoring {'resumed' if self.is_monitoring else 'paused'}")

    def start_calibration(self):
        """Start calibration process manually."""
        self.is_calibrating = True
        self.calibration_timer = time.time()  # ریست کردن تایمر
        self.btn_calibrate.configure(text="Calibrating... Look Straight!", state="disabled")
        self.log_event("Calibration started... (Look straight at camera)")

    def export_log(self):
        """Export the event log to a file."""
        file_path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            title="Save Report As..."
        )
        if not file_path:
            self.log_event("Export cancelled.")
            return

        try:
            report_string = self.generate_report_string()
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(report_string)
            self.log_event(f"Report successfully exported to {file_path}")
        except Exception as e:
            log_error(f"ERROR exporting report: {e}")

    def generate_report_string(self):
        """Generate a report string from current data."""
        log_data = self.log_textbox.get("1.0", "end-1c")
        stats = self.detector._get_stats()

        head_percent = (stats['head_time'] / stats['monitoring_time'] * 100) if stats['monitoring_time'] > 0 else 0
        mouth_percent = (stats['mouth_time'] / stats['monitoring_time'] * 100) if stats['monitoring_time'] > 0 else 0
        gaze_percent = (stats['gaze_time'] / stats['monitoring_time'] * 100) if stats['monitoring_time'] > 0 else 0
        total_percent = stats['total_percent']

        summary = (
            f"================================\n"
            f" Proctoring Summary Report\n"
            f"================================\n"
            f"Report Generated on: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"\n"
            f"--- SCORE SUMMARY ---\n"
            f"Total Monitored Time: {stats['monitoring_time']:.2f} seconds\n"
            f"Total Head Turn/Pitch Time: {stats['head_time']:.2f}s ({head_percent:.1f}% of time)\n"
            f"Total Mouth Open Time: {stats['mouth_time']:.2f}s ({mouth_percent:.1f}% of time)\n"
            f"Total Gaze Violation Time: {stats['gaze_time']:.2f}s ({gaze_percent:.1f}% of time)\n"
            f"Total Combined Violation Time: {stats['combined_time']:.2f}s\n"
            f"\n"
            f"FINAL CHEATING SCORE (Violation %): {total_percent:.1f}%\n"
            f"================================\n"
            f"\n"
            f"--- FULL EVENT LOG ---\n"
            f"{log_data}\n"
        )
        return summary

    def log_event(self, event_text):
        """Log an event to the GUI log."""
        timestamp = time.strftime("%H:%M:%S")
        log_entry = f"[{timestamp}] {event_text}\n"
        self.log_textbox.configure(state="normal")
        self.log_textbox.insert("end", log_entry)
        self.log_textbox.see("end")
        self.log_textbox.configure(state="disabled")
        log_event(event_text)

    def _draw_calibration_guide(self, frame):
        """Draw an oval and text to guide user for calibration."""
        img_h, img_w, _ = frame.shape
        center_x, center_y = img_w // 2, img_h // 2
        
        # ابعاد بزرگتر برای بیضی
        axes = (180, 240)  
        cv2.ellipse(frame, (center_x, center_y), axes, 0, 0, 360, (0, 255, 0), 3) 
        
        # رسم خطوط متقاطع ظریف با ابعاد بزرگتر
        cv2.line(frame, (center_x - 15, center_y), (center_x + 15, center_y), (0, 255, 0), 2)
        cv2.line(frame, (center_x, center_y - 15), (center_x, center_y + 15), (0, 255, 0), 2)
        
        # متن راهنما با فونت و ضخامت بزرگتر
        text = "Align your face inside the oval"
        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 1.0 
        thickness = 3    
        text_size = cv2.getTextSize(text, font, font_scale, thickness)[0]
        text_x = (img_w - text_size[0]) // 2
        cv2.putText(frame, text, (text_x, 50), font, font_scale, (0, 255, 255), thickness)
        
        return frame

    def update_frame(self):
        """Main update loop for processing frames."""
        if not self.is_monitoring:
            self.root.after(100, self.update_frame)
            return

        success, frame = self.cap.read()
        if not success:
            self.root.after(15, self.update_frame)
            return

        frame = cv2.flip(frame, 1)
        clean_frame = frame.copy()  # فریم تمیز برای پردازش

        if self.is_calibrating:
            # ۱. رسم خطوط راهنما بزرگتر
            frame = self._draw_calibration_guide(frame)
            
            # ۲. زمان‌سنج ۴ ثانیه‌ای با فونت درشت
            time_left = 4 - int(time.time() - self.calibration_timer)
            
            if time_left > 0:
                cv2.putText(frame, f"Hold still... {time_left}", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 255), 3)
                self._update_video_display(frame)
                self.root.after(15, self.update_frame)
                return
            else:
                # ۳. اتمام زمان و کالیبراسیون
                if self.detector.calibrate(clean_frame):
                    self.is_calibrating = False
                    self.btn_calibrate.configure(text="Calibrate (Done!)", state="normal", fg_color="green")
                    self.log_event("Calibration successful.")
                    self.root.after(2000, lambda: self.btn_calibrate.configure(text="Calibrate Again", fg_color=None))
                else:
                    cv2.putText(frame, "No face detected! Try again.", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)
                    self.calibration_timer = time.time()
                    self._update_video_display(frame)
                    self.root.after(15, self.update_frame)
                    return

        # ارسال فریم تمیز برای تشخیص
        results = self.detector.process_frame(clean_frame)

        if results['detected']:
            self._update_ui_with_results(results)
        else:
            self._update_ui_no_face()

        # نمایش فریم در رابط کاربری
        if self.is_calibrating:
             self._update_video_display(frame) # نمایش فریم با بیضی در صورت نیاز
        else:
             self._update_video_display(clean_frame) # نمایش تصویر خام بدون خطوط

        self.root.after(15, self.update_frame)

    def _update_ui_with_results(self, results):
        """Update UI with detection results."""
        self.label_yaw.configure(text=f"Yaw (Net): {int(results['net_yaw'])}°")
        self.label_pitch.configure(text=f"Pitch (Net): {int(results['net_pitch'])}°")
        self.label_mouth_ratio.configure(text=f"Mouth Delta: {results['mouth_delta']:.2f} (Thresh: {MOUTH_RATIO_DELTA_THRESHOLD:.2f})")
        self.label_gaze.configure(text=f"Gaze (Delta): {results['gaze_delta']:+.2f} (Thresh: {GAZE_DELTA_THRESHOLD:.2f})")

        # Update progress bars
        progress = results['violations']['progress']
        self.progressbar_head.set(progress['head'])
        self.progressbar_mouth.set(progress['mouth'])
        self.progressbar_gaze.set(progress['gaze'])

        # Check for alarms
        triggers = results['violations']['triggers']
        if triggers and not self.alarm_is_playing:
            alarm_text = ""
            if 'head' in triggers:
                alarm_text = "HEAD MOVEMENT!"
            if 'mouth' in triggers:
                alarm_text += " & SPEAKING!" if alarm_text else "SPEAKING!"
            if 'gaze' in triggers:
                alarm_text += " & GAZE!" if alarm_text else "GAZE VIOLATION!"

            self.label_alert.configure(text=alarm_text)
            self.label_alert.pack(pady=(10, 0))
            self.alarm_is_playing = True
            self.log_event(f"ALARM TRIGGERED: {alarm_text}")
            threading.Thread(target=self._play_alarm_sound, daemon=True).start()
            threading.Timer(SOUND_PLAY_COOLDOWN, self._reset_alarm_flag).start()

        # Update scores
        stats = results['stats']
        self.score_head_label.configure(text=f"Head Turn/Pitch Time: {stats['head_time']:.1f}s")
        self.score_mouth_label.configure(text=f"Mouth Open Time: {stats['mouth_time']:.1f}s")
        self.score_gaze_label.configure(text=f"Gaze Violation Time: {stats['gaze_time']:.1f}s")
        self.score_total_label.configure(text=f"Total Violation %: {stats['total_percent']:.1f}%", text_color="yellow")

        # Reset violations if none active
        if not any(results['violations']['current'].values()):
            self.detector.reset_violations()
            if not self.alarm_is_playing:
                self.label_alert.pack_forget()

    def _update_ui_no_face(self):
        """Update UI when no face is detected."""
        self.label_yaw.configure(text="Yaw: (No Face)")
        self.label_pitch.configure(text="Pitch: (No Face)")
        self.label_mouth_ratio.configure(text="Mouth: (No Face)")
        self.label_gaze.configure(text="Gaze (Delta): (No Face)")
        self.detector.reset_violations()
        if not self.alarm_is_playing:
            self.label_alert.pack_forget()

    def _update_video_display(self, frame):
        """Update the video display label."""
        label_width = self.video_label.winfo_width()
        label_height = self.video_label.winfo_height()
        if label_width > 20 and label_height > 20:
            img_h, img_w, _ = frame.shape
            ratio = min(label_width / img_w, label_height / img_h)
            new_w = int(img_w * ratio)
            new_h = int(img_h * ratio)
            if new_w > 0 and new_h > 0:
                frame_resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)
                img_rgb = cv2.cvtColor(frame_resized, cv2.COLOR_BGR2RGB)
                img_pil = Image.fromarray(img_rgb)
                ctk_image = ctk.CTkImage(light_image=img_pil, size=(new_w, new_h))
                self.video_label.configure(image=ctk_image, text="")
                self.video_label.image = ctk_image

    def _play_alarm_sound(self):
        """Play the alarm sound with cross-platform fallback."""
        import sys, subprocess, os
        try:
            if sys.platform == "darwin" and os.path.exists(ALARM_SOUND_FILE):
                subprocess.run(["afplay", ALARM_SOUND_FILE], check=False)
            else:
                playsound(ALARM_SOUND_FILE)
        except Exception as e:
            log_error(f"Error playing sound: {e}")

    def _reset_alarm_flag(self):
        """Reset the alarm playing flag."""
        self.alarm_is_playing = False
        self.label_alert.pack_forget()

    def open_settings(self):
        """Open settings dialog."""
        settings_window = Toplevel(self.root)
        settings_window.title("Settings")
        settings_window.geometry("400x550")
        settings_window.resizable(False, False)

        # Threshold settings
        ctk.CTkLabel(settings_window, text="Threshold Settings", font=ctk.CTkFont(size=16, weight="bold")).pack(pady=10)

        # Yaw threshold
        yaw_frame = ctk.CTkFrame(settings_window)
        yaw_frame.pack(pady=5, padx=20, fill="x")
        ctk.CTkLabel(yaw_frame, text="Yaw Threshold (°):").pack(side="left", padx=10)
        yaw_entry = ctk.CTkEntry(yaw_frame, width=100)
        yaw_entry.pack(side="right", padx=10)
        yaw_entry.insert(0, str(YAW_THRESHOLD))

        # Pitch threshold
        pitch_frame = ctk.CTkFrame(settings_window)
        pitch_frame.pack(pady=5, padx=20, fill="x")
        ctk.CTkLabel(pitch_frame, text="Neck/Pitch Threshold (°):").pack(side="left", padx=10)
        pitch_entry = ctk.CTkEntry(pitch_frame, width=100)
        pitch_entry.pack(side="right", padx=10)
        pitch_entry.insert(0, str(PITCH_THRESHOLD))

        # Mouth threshold
        mouth_frame = ctk.CTkFrame(settings_window)
        mouth_frame.pack(pady=5, padx=20, fill="x")
        ctk.CTkLabel(mouth_frame, text="Mouth Delta Threshold:").pack(side="left", padx=10)
        mouth_entry = ctk.CTkEntry(mouth_frame, width=100)
        mouth_entry.pack(side="right", padx=10)
        mouth_entry.insert(0, str(MOUTH_RATIO_DELTA_THRESHOLD))

        # Gaze threshold
        gaze_frame = ctk.CTkFrame(settings_window)
        gaze_frame.pack(pady=5, padx=20, fill="x")
        ctk.CTkLabel(gaze_frame, text="Gaze Delta Threshold:").pack(side="left", padx=10)
        gaze_entry = ctk.CTkEntry(gaze_frame, width=100)
        gaze_entry.pack(side="right", padx=10)
        gaze_entry.insert(0, str(GAZE_DELTA_THRESHOLD))

        # Alarm duration
        alarm_frame = ctk.CTkFrame(settings_window)
        alarm_frame.pack(pady=5, padx=20, fill="x")
        ctk.CTkLabel(alarm_frame, text="Alarm Duration (s):").pack(side="left", padx=10)
        alarm_entry = ctk.CTkEntry(alarm_frame, width=100)
        alarm_entry.pack(side="right", padx=10)
        alarm_entry.insert(0, str(ALARM_DURATION_SEC))

        # Save button
        def save_settings():
            try:
                global YAW_THRESHOLD, PITCH_THRESHOLD, MOUTH_RATIO_DELTA_THRESHOLD, GAZE_DELTA_THRESHOLD, ALARM_DURATION_SEC
                YAW_THRESHOLD = float(yaw_entry.get())
                PITCH_THRESHOLD = float(pitch_entry.get())
                MOUTH_RATIO_DELTA_THRESHOLD = float(mouth_entry.get())
                GAZE_DELTA_THRESHOLD = float(gaze_entry.get())
                ALARM_DURATION_SEC = float(alarm_entry.get())
                self.log_event("Settings updated successfully")
                settings_window.destroy()
            except ValueError:
                log_error("Invalid settings values")

        ctk.CTkButton(settings_window, text="Save Settings", command=save_settings).pack(pady=20)

    def reset_session(self):
        """Reset the current monitoring session."""
        from detector import FaceDetector
        self.detector = FaceDetector()  
        self.log_event("Session reset - all statistics cleared")
        # Reset UI elements
        self.score_head_label.configure(text="Head Turn/Pitch Time: 0.0s")
        self.score_mouth_label.configure(text="Mouth Open Time: 0.0s")
        self.score_gaze_label.configure(text="Gaze Violation Time: 0.0s")
        self.score_total_label.configure(text="Total Violation %: 0.0%")
        self.progressbar_head.set(0)
        self.progressbar_mouth.set(0)
        self.progressbar_gaze.set(0)
        self.label_alert.pack_forget()

    def show_about(self):
        """Show about dialog."""
        about_window = Toplevel(self.root)
        about_window.title("About")
        about_window.geometry("400x300")
        about_window.resizable(False, False)

        ctk.CTkLabel(about_window, text="Anti-Cheating System v10.0",
                    font=ctk.CTkFont(size=18, weight="bold")).pack(pady=20)

        about_text = """
Professional exam monitoring application using
computer vision and AI to detect cheating behaviors.

Features:
• Real-time face tracking
• Head & Pitch position monitoring
• Mouth opening detection
• Gaze tracking (Horizontal & Vertical)
• Automated violation alerts
• Comprehensive reporting

Built with MediaPipe, OpenCV, and CustomTkinter.
        """

        ctk.CTkLabel(about_window, text=about_text, justify="left").pack(pady=10, padx=20)
        ctk.CTkButton(about_window, text="Close", command=about_window.destroy).pack(pady=10)

    def on_closing(self):
        """Handle application closing."""
        self.log_event("Closing application...")
        self.is_monitoring = False
        self.detector.close()
        self.cap.release()
        self.root.destroy()