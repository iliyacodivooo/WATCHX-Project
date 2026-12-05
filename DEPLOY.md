# راهنمای دیپلوی سامانه آزمون و پایش هوشمند (Docker + HTTPS)

## ۱. پیش‌نیازهای سرور
- سرور لینوکس (Ubuntu 22.04+ / Debian) با Docker و Docker Compose
- یک دامنه متصل به IP سرور (برای دریافت گواهی SSL و فعال شدن وب‌کم در مرورگرها)

## ۲. تنظیم فایل `.env`
روی سرور از فایل `.env.example` کپی بگیرید و مقادیر امنیتی را تنظیم کنید:
```bash
cp .env.example .env
```
موارد زیر را حتماً در `.env` تغییر دهید:
- `POSTGRES_PASSWORD`: یک رمز قوی و تصادفی
- `JWT_SECRET_KEY`: یک رشته تصادفی طولانی (مثلاً خروجی `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`)
- `DATABASE_URL`: با همان نام کاربری و رمز دیتابیس (در `docker-compose.prod.yml` به‌صورت خودکار به سرویس `db` وصل می‌شود)
- `ALLOWED_ORIGINS`: آدرس دامنه واقعی با `https://` (مثلاً `https://exam.yourdomain.ir`)

## ۳. بالا آوردن سرویس‌ها با Docker
```bash
docker compose -f docker-compose.prod.yml up -d --build
```
برای بررسی وضعیت سلامت کانتینرها:
```bash
docker compose -f docker-compose.prod.yml ps
```

## ۴. راه‌اندازی HTTPS و WebSocket با Nginx
فایل `deploy/nginx.conf` را به `/etc/nginx/sites-available/perio-exam` کپی کنید، نام دامنه را جایگزین کنید، با `certbot` گواهی SSL بگیرید و Nginx را ری‌لود کنید:
```bash
sudo ln -s /etc/nginx/sites-available/perio-exam /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

## ۵. نکات امنیتی پس از راه‌اندازی
- بلافاصله پس از اولین ورود، رمز عبور حساب‌های اولیه (تنظیم‌شده از طریق `SEED_ADMIN_PASSWORD`، `SEED_PROF_PASSWORD` و `SEED_STUDENT_PASSWORD`) را تغییر دهید یا کاربران دمو را غیرفعال کنید.
- برای بکاپ روزانه دیتابیس:
```bash
docker exec perio_exam_postgres pg_dump -U perio_user perio_exam > backup_$(date +%F).sql
```
