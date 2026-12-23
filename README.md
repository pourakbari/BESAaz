# BESAaz — بساز

پلتفرم فارسی برای تبدیل ایده به پروژه و پیدا کردن هم‌تیمی، منتور و سرمایه‌گذار.

## Stack
- Python + Flask + Jinja2
- Vanilla HTML/CSS/JavaScript
- Appwrite Account, TablesDB, Storage
- Vercel deployment

## Setup
1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and set Appwrite values.
3. Create the Appwrite database, tables and storage bucket described in `docs/APPWRITE_SETUP.md`.
4. `flask --app app run`

Never commit API keys or secrets. Configure production variables in Vercel.
