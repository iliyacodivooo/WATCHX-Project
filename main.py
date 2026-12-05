"""
Main entry point for the Anti-Cheating Application.
Professional version with modular architecture.
"""

import customtkinter as ctk
from detector import FaceDetector
from gui import AntiCheatingGUI
from logger import log_event

def main():
    """Main application entry point."""
    log_event("Starting Anti-Cheating Application v10.0")

    # Initialize components
    detector = FaceDetector()

    # Create GUI
    root = ctk.CTk()
    app = AntiCheatingGUI(root, detector)

    # Setup window close handler
    root.protocol("WM_DELETE_WINDOW", app.on_closing)

    # Start the application
    root.mainloop()

if __name__ == "__main__":
    main()