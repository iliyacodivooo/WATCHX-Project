"""
Launcher script for the Dental Periodontics Exam & AI Proctoring Web System.
Run:
    python run_web.py
"""

import sys
import os

# Set root directory
root_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(root_dir, "web", "backend"))

import uvicorn
from main import app
from database import init_db

if __name__ == "__main__":
    print("=" * 60)
    print("🦷 سامانه جامع آزمون‌های بالینی دندانپزشکی (پریودانتیکس)")
    print("🔒 مجهز به پایشگر هوشمند تقلب تحت وب (Client-Side AI Proctor)")
    print("=" * 60)
    
    # Initialize database
    init_db()
    
    print("\n🚀 سرور در حال راه‌اندازی است...")
    print("🌐 دسترسی محلی (روی این سیستم): http://127.0.0.1:8000")
    print("📡 دسترسی در شبکه: http://0.0.0.0:8000")
    print("🔐 توصیه امنیتی: در محیط عملیاتی رمزهای اولیه آزمایشی را تغییر دهید و JWT_SECRET_KEY را در .env تنظیم نمایید.")
    print("=" * 60 + "\n")

    ssl_certfile = os.environ.get("SSL_CERTFILE") or None
    ssl_keyfile = os.environ.get("SSL_KEYFILE") or None
    uvicorn_kwargs = {"host": "0.0.0.0", "port": 8000, "log_level": "info"}
    if ssl_certfile and ssl_keyfile and os.path.exists(ssl_certfile) and os.path.exists(ssl_keyfile):
        uvicorn_kwargs["ssl_certfile"] = ssl_certfile
        uvicorn_kwargs["ssl_keyfile"] = ssl_keyfile
        print("🔐 رمزنگاری HTTPS/WSS فعال است.")

    uvicorn.run(app, **uvicorn_kwargs)
