"""
Face detection and analysis module for Anti-Cheating Application.
Handles MediaPipe face mesh processing and violation detection.
"""

import cv2
import mediapipe as mp
import numpy as np
import math
import time
from config import *


class FaceDetector:
    def __init__(self):
        # Initialize MediaPipe Face Mesh
        self.mp_face_mesh = mp.solutions.face_mesh
        self.face_mesh = self.mp_face_mesh.FaceMesh(
            max_num_faces=MAX_NUM_FACES,
            refine_landmarks=REFINE_LANDMARKS,
            min_detection_confidence=MIN_DETECTION_CONFIDENCE,
            min_tracking_confidence=MIN_TRACKING_CONFIDENCE
        )

        # Calibration values
        self.neutral_yaw = 0
        self.neutral_pitch = 0
        self.neutral_mouth_ratio = 0.1
        self.neutral_gaze_h = 0.5
        self.neutral_gaze_v = 0.5

        # Violation tracking
        self.head_violation_start_time = None
        self.mouth_violation_start_time = None
        self.gaze_violation_start_time = None

        # Statistics
        self.total_monitoring_time = 0.0
        self.total_head_violation_time = 0.0
        self.total_mouth_violation_time = 0.0
        self.total_gaze_violation_time = 0.0
        self.total_combined_violation_time = 0.0
        self.last_frame_time = time.time()

    def process_frame(self, frame):
        """Process a single frame and return detection results."""
        current_time = time.time()
        delta_time = current_time - self.last_frame_time
        self.last_frame_time = current_time

        img_h, img_w, _ = frame.shape
        image_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results = self.face_mesh.process(image_rgb)

        if results.multi_face_landmarks:
            self.total_monitoring_time += delta_time
            face_landmarks_list = results.multi_face_landmarks[0].landmark

            # Calculate angles and ratios
            yaw, pitch = self._calculate_head_pose(face_landmarks_list, img_w, img_h)
            mouth_ratio = self._calculate_mouth_ratio(face_landmarks_list, img_w, img_h)
            gaze_h, gaze_v = self.get_gaze_ratio(face_landmarks_list)

            # Calculate net values
            net_yaw = yaw - self.neutral_yaw
            net_pitch = pitch - self.neutral_pitch
            mouth_delta = mouth_ratio - self.neutral_mouth_ratio
            
            h_delta = gaze_h - self.neutral_gaze_h
            v_delta = gaze_v - self.neutral_gaze_v
            # انتخاب بزرگترین انحراف (چه نگاه به بالا/پایین چه چپ/راست)
            gaze_delta = max(abs(h_delta), abs(v_delta))

            # Check violations
            violations = self._check_violations(net_yaw, net_pitch, mouth_delta, gaze_delta, current_time, delta_time)

            return {
                'detected': True,
                'yaw': yaw, 'pitch': pitch,
                'net_yaw': net_yaw, 'net_pitch': net_pitch,
                'mouth_ratio': mouth_ratio, 'mouth_delta': mouth_delta,
                'gaze_ratio': (gaze_h, gaze_v), 'gaze_delta': gaze_delta,
                'violations': violations,
                'stats': self._get_stats()
            }
        else:
            return {'detected': False}

    def calibrate(self, frame):
        """Calibrate neutral positions from current frame."""
        img_h, img_w, _ = frame.shape
        image_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        results = self.face_mesh.process(image_rgb)

        if results.multi_face_landmarks:
            face_landmarks_list = results.multi_face_landmarks[0].landmark
            self.neutral_yaw, self.neutral_pitch = self._calculate_head_pose(face_landmarks_list, img_w, img_h)
            self.neutral_mouth_ratio = self._calculate_mouth_ratio(face_landmarks_list, img_w, img_h)
            self.neutral_gaze_h, self.neutral_gaze_v = self.get_gaze_ratio(face_landmarks_list)
            return True
        return False

    def reset_violations(self):
        """Reset all violation timers."""
        self.head_violation_start_time = None
        self.mouth_violation_start_time = None
        self.gaze_violation_start_time = None

    def _calculate_head_pose(self, face_landmarks_list, img_w, img_h):
        """Calculate yaw and pitch angles using solvePnP."""
        image_points = np.array([
            (face_landmarks_list[1].x * img_w, face_landmarks_list[1].y * img_h),
            (face_landmarks_list[152].x * img_w, face_landmarks_list[152].y * img_h),
            (face_landmarks_list[263].x * img_w, face_landmarks_list[263].y * img_h),
            (face_landmarks_list[33].x * img_w, face_landmarks_list[33].y * img_h),
            (face_landmarks_list[287].x * img_w, face_landmarks_list[287].y * img_h),
            (face_landmarks_list[57].x * img_w, face_landmarks_list[57].y * img_h)
        ], dtype="double")

        model_points = np.array([
            (0.0, 0.0, 0.0),
            (0.0, -330.0, -65.0),
            (-225.0, 170.0, -135.0),
            (225.0, 170.0, -135.0),
            (-150.0, -150.0, -125.0),
            (150.0, -150.0, -125.0)
        ], dtype="double")

        focal_length = img_w
        center = (img_w / 2, img_h / 2)
        camera_matrix = np.array([
            [focal_length, 0, center[0]],
            [0, focal_length, center[1]],
            [0, 0, 1]
        ], dtype="double")
        dist_coeffs = np.zeros((4, 1))

        success, rotation_vector, translation_vector = cv2.solvePnP(
            model_points, image_points, camera_matrix, dist_coeffs, flags=cv2.SOLVEPNP_ITERATIVE
        )

        rotation_matrix, _ = cv2.Rodrigues(rotation_vector)
        sy = math.sqrt(rotation_matrix[0, 0]**2 + rotation_matrix[1, 0]**2)

        if sy >= 1e-6:
            pitch = math.degrees(math.atan2(rotation_matrix[2, 1], rotation_matrix[2, 2]))
            yaw = math.degrees(math.atan2(-rotation_matrix[2, 0], sy))
        else:
            pitch = math.degrees(math.atan2(-rotation_matrix[1, 2], rotation_matrix[1, 1]))
            yaw = math.degrees(math.atan2(-rotation_matrix[2, 0], sy))

        return yaw, pitch

    def _calculate_mouth_ratio(self, face_landmarks_list, img_w, img_h):
        """Calculate mouth opening ratio."""
        lip_top_y = face_landmarks_list[13].y * img_h
        lip_bottom_y = face_landmarks_list[14].y * img_h
        eye_left_x = face_landmarks_list[263].x * img_w
        eye_right_x = face_landmarks_list[33].x * img_w

        mouth_dist_px = abs(lip_bottom_y - lip_top_y)
        eye_dist_px = abs(eye_left_x - eye_right_x)
        return mouth_dist_px / eye_dist_px if eye_dist_px > 0 else 0

    def get_gaze_ratio(self, face_landmarks_list):
        """Calculate both horizontal and vertical gaze ratios."""
        try:
            # === چشم اول (راست) ===
            # محور افقی
            pt1_x = face_landmarks_list[33].x
            pt2_x = face_landmarks_list[133].x
            iris1_x = face_landmarks_list[473].x
            min_x1, max_x1 = min(pt1_x, pt2_x), max(pt1_x, pt2_x)
            span_x1 = max_x1 - min_x1
            ratio_h1 = (iris1_x - min_x1) / span_x1 if span_x1 > 0 else 0.5

            # محور عمودی (نقاط بالا و پایین پلک)
            pt1_top_y = face_landmarks_list[159].y
            pt1_bottom_y = face_landmarks_list[145].y
            iris1_y = face_landmarks_list[473].y
            min_y1, max_y1 = min(pt1_top_y, pt1_bottom_y), max(pt1_top_y, pt1_bottom_y)
            span_y1 = max_y1 - min_y1
            ratio_v1 = (iris1_y - min_y1) / span_y1 if span_y1 > 0 else 0.5

            # === چشم دوم (چپ) ===
            # محور افقی
            pt3_x = face_landmarks_list[362].x
            pt4_x = face_landmarks_list[263].x
            iris2_x = face_landmarks_list[468].x
            min_x2, max_x2 = min(pt3_x, pt4_x), max(pt3_x, pt4_x)
            span_x2 = max_x2 - min_x2
            ratio_h2 = (iris2_x - min_x2) / span_x2 if span_x2 > 0 else 0.5

            # محور عمودی
            pt2_top_y = face_landmarks_list[386].y
            pt2_bottom_y = face_landmarks_list[374].y
            iris2_y = face_landmarks_list[468].y
            min_y2, max_y2 = min(pt2_top_y, pt2_bottom_y), max(pt2_top_y, pt2_bottom_y)
            span_y2 = max_y2 - min_y2
            ratio_v2 = (iris2_y - min_y2) / span_y2 if span_y2 > 0 else 0.5

            # میانگین دو چشم
            avg_h = (ratio_h1 + ratio_h2) / 2
            avg_v = (ratio_v1 + ratio_v2) / 2
            
            return avg_h, avg_v
            
        except (ZeroDivisionError, IndexError):
            return 0.5, 0.5


    def _check_violations(self, net_yaw, net_pitch, mouth_delta, gaze_delta, current_time, delta_time):
        """Check for violations and update statistics."""
        violations = {
            'head': abs(net_yaw) > YAW_THRESHOLD or abs(net_pitch) > PITCH_THRESHOLD,
            'mouth': mouth_delta > MOUTH_RATIO_DELTA_THRESHOLD,
            'gaze': abs(gaze_delta) > GAZE_DELTA_THRESHOLD
        }

        # Update violation times
        if violations['head']:
            self.total_head_violation_time += delta_time
        if violations['mouth']:
            self.total_mouth_violation_time += delta_time
        if violations['gaze']:
            self.total_gaze_violation_time += delta_time
        if any(violations.values()):
            self.total_combined_violation_time += delta_time

        # Update violation start times
        alarm_triggers = {}

        if violations['head']:
            if self.head_violation_start_time is None:
                self.head_violation_start_time = current_time
            elapsed = current_time - self.head_violation_start_time
            if elapsed > ALARM_DURATION_SEC:
                alarm_triggers['head'] = True
        else:
            self.head_violation_start_time = None

        if violations['mouth']:
            if self.mouth_violation_start_time is None:
                self.mouth_violation_start_time = current_time
            elapsed = current_time - self.mouth_violation_start_time
            if elapsed > ALARM_DURATION_SEC:
                alarm_triggers['mouth'] = True
        else:
            self.mouth_violation_start_time = None

        if violations['gaze']:
            if self.gaze_violation_start_time is None:
                self.gaze_violation_start_time = current_time
            elapsed = current_time - self.gaze_violation_start_time
            if elapsed > ALARM_DURATION_SEC:
                alarm_triggers['gaze'] = True
        else:
            self.gaze_violation_start_time = None

        return {
            'current': violations,
            'triggers': alarm_triggers,
            'progress': {
                'head': min((current_time - (self.head_violation_start_time or current_time)) / ALARM_DURATION_SEC, 1.0) if violations['head'] else 0,
                'mouth': min((current_time - (self.mouth_violation_start_time or current_time)) / ALARM_DURATION_SEC, 1.0) if violations['mouth'] else 0,
                'gaze': min((current_time - (self.gaze_violation_start_time or current_time)) / ALARM_DURATION_SEC, 1.0) if violations['gaze'] else 0
            }
        }

    def _get_stats(self):
        """Get current statistics."""
        total_percent = (self.total_combined_violation_time / self.total_monitoring_time * 100) if self.total_monitoring_time > 0 else 0
        return {
            'monitoring_time': self.total_monitoring_time,
            'head_time': self.total_head_violation_time,
            'mouth_time': self.total_mouth_violation_time,
            'gaze_time': self.total_gaze_violation_time,
            'combined_time': self.total_combined_violation_time,
            'total_percent': total_percent
        }

    def close(self):
        """Clean up resources."""
        if self.face_mesh:
            self.face_mesh.close()