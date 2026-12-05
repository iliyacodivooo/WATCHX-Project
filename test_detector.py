"""
Unit tests for the FaceDetector class.
"""

import unittest
import numpy as np
from detector import FaceDetector

class TestFaceDetector(unittest.TestCase):
    def setUp(self):
        """Set up test fixtures."""
        self.detector = FaceDetector()

    def test_initialization(self):
        """Test detector initialization."""
        self.assertIsNotNone(self.detector.face_mesh)
        self.assertEqual(self.detector.neutral_yaw, 0)
        self.assertEqual(self.detector.neutral_pitch, 0)
        self.assertEqual(self.detector.neutral_mouth_ratio, 0.1)
        self.assertEqual(self.detector.neutral_gaze_ratio, 0.5)

    def test_get_horizontal_gaze_ratio(self):
        """Test gaze ratio calculation."""
        # Mock face landmarks
        mock_landmarks = [
            type('obj', (object,), {'x': 0.5, 'y': 0.5}) for _ in range(500)
        ]
        # Set specific values for iris and eye corners
        mock_landmarks[133] = type('obj', (object,), {'x': 0.4, 'y': 0.5})  # left eye inner
        mock_landmarks[33] = type('obj', (object,), {'x': 0.6, 'y': 0.5})   # left eye outer
        mock_landmarks[473] = type('obj', (object,), {'x': 0.5, 'y': 0.5})  # left iris
        mock_landmarks[263] = type('obj', (object,), {'x': 0.4, 'y': 0.5})  # right eye inner
        mock_landmarks[362] = type('obj', (object,), {'x': 0.6, 'y': 0.5})  # right eye outer
        mock_landmarks[468] = type('obj', (object,), {'x': 0.5, 'y': 0.5})  # right iris

        ratio = self.detector.get_horizontal_gaze_ratio(mock_landmarks)
        self.assertIsInstance(ratio, float)
        self.assertGreaterEqual(ratio, 0.0)
        self.assertLessEqual(ratio, 1.0)

    def test_process_frame_no_face(self):
        """Test processing frame with no face detected."""
        # Create a dummy frame
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        result = self.detector.process_frame(frame)
        self.assertFalse(result['detected'])

    def test_reset_violations(self):
        """Test resetting violations."""
        self.detector.head_violation_start_time = 100
        self.detector.mouth_violation_start_time = 200
        self.detector.gaze_violation_start_time = 300

        self.detector.reset_violations()

        self.assertIsNone(self.detector.head_violation_start_time)
        self.assertIsNone(self.detector.mouth_violation_start_time)
        self.assertIsNone(self.detector.gaze_violation_start_time)

    def tearDown(self):
        """Clean up after tests."""
        self.detector.close()

if __name__ == '__main__':
    unittest.main()