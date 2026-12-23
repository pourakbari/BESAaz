import os
from flask import Flask, render_template, request, redirect, url_for, flash, session, make_response
from dotenv import load_dotenv
from services.appwrite_service import AppwriteService

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv('FLASK_SECRET_KEY') or os.urandom(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=True, SESSION_COOKIE_SAMESITE='Lax')
APPWRITE_COOKIE = 'a_session_' + os.getenv('APPWRITE_PROJECT_ID', 'project')
app.config['MAX_CONTENT_LENGTH'] = 12 * 1024 * 1024
appwrite = AppwriteService()


@app.context_processor
def inject_globals():
    return {'current_user': session.get('user'), 'app_name': 'بساز'}


@app.get('/')
def home():
    ideas = appwrite.list_ideas(limit=8)
    return render_template('home.html', ideas=ideas)


@app.get('/ideas')
def ideas():
    q = request.args.get('q', '').strip()
    category = request.args.get('category', '').strip()
    items = appwrite.list_ideas(limit=50, search=q, category=category)
    return render_template('ideas.html', ideas=items, q=q, category=category)


@app.get('/ideas/<idea_id>')
def idea_detail(idea_id):
    idea = appwrite.get_idea(idea_id)
    if not idea:
        flash('این ایده پیدا نشد.', 'error')
        return redirect(url_for('ideas'))
    contact = appwrite.get_user_contact(idea.get('owner_id'))
    value = (contact.get('value') or '').strip().lstrip('@')
    platform = contact.get('platform', '')
    contact_url = ''
    if value and platform == 'telegram':
        contact_url = 'https://t.me/' + value
    elif value and platform == 'bale':
        contact_url = 'https://ble.ir/' + value
    elif value and platform == 'whatsapp':
        contact_url = 'https://wa.me/' + ''.join(ch for ch in value if ch.isdigit() or ch == '+')
    elif value and platform == 'instagram':
        contact_url = 'https://instagram.com/' + value
    return render_template('idea_detail.html', idea=idea, contact=contact, contact_url=contact_url)


@app.route('/ideas/new', methods=['GET', 'POST'])
def new_idea():
    if not session.get('user'):
        flash('برای ثبت ایده ابتدا وارد حساب خود شوید.', 'error')
        return redirect(url_for('login', next=url_for('new_idea')))
    if request.method == 'POST':
        data = {k: request.form.get(k, '').strip() for k in ('title','summary','description','category','stage','looking_for')}
        if not data['title'] or not data['summary'] or not data['description']:
            flash('عنوان، خلاصه و توضیحات ایده ضروری هستند.', 'error')
            return render_template('idea_form.html', data=data)
        result = appwrite.create_idea(data, session['user'])
        if result:
            flash('ایده با موفقیت ثبت و منتشر شد.', 'success')
            return redirect(url_for('idea_detail', idea_id=result.get('$id') or result.get('id')))
        flash('ثبت ایده انجام نشد؛ اتصال Appwrite را بررسی کنید.', 'error')
    return render_template('idea_form.html', data={})


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')
        contact_platform = request.form.get('contact_platform', '').strip()
        contact_value = request.form.get('contact_value', '').strip()
        if not name or not email or not password or not contact_platform or not contact_value:
            flash('همه فیلدها را کامل کنید.', 'error')
        elif len(password) < 8:
            flash('رمز عبور باید حداقل ۸ نویسه باشد.', 'error')
        else:
            user = appwrite.register(name, email, password, contact_platform, contact_value)
            if user:
                secret = user.pop('session_secret', '')
                session['user'] = {
                    'id': user.get('id') or user.get('$id'),
                    'name': user.get('name') or name,
                    'email': user.get('email') or email,
                    'contact_platform': user.get('contact_platform', contact_platform),
                    'contact_value': user.get('contact_value', contact_value)
                }
                response = make_response(redirect(url_for('home')))
                if secret:
                    response.set_cookie(APPWRITE_COOKIE, secret, httponly=True, secure=True, samesite='Strict', path='/')
                flash('حساب کاربری ساخته شد.', 'success')
                return response
            flash('ثبت‌نام انجام نشد؛ ممکن است ایمیل قبلاً ثبت شده باشد یا تنظیمات Appwrite نیاز به بررسی داشته باشد.', 'error')
    return render_template('auth.html', mode='register')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        user = appwrite.login(request.form.get('email', '').strip(), request.form.get('password', ''))
        if user:
            secret = user.pop('session_secret', '')
            session['user'] = {
                'id': user.get('id') or user.get('$id'),
                'name': user.get('name', ''),
                'email': user.get('email', ''),
                'contact_platform': user.get('contact_platform', ''),
                'contact_value': user.get('contact_value', '')
            }
            response = make_response(redirect(request.args.get('next') or url_for('home')))
            if secret:
                response.set_cookie(APPWRITE_COOKIE, secret, httponly=True, secure=True, samesite='Strict', path='/')
            return response
        flash('ورود ناموفق بود. اطلاعات را بررسی کنید.', 'error')
    return render_template('auth.html', mode='login')


@app.get('/logout')
def logout():
    appwrite.logout(request.cookies.get(APPWRITE_COOKIE))
    session.clear()
    response = make_response(redirect(url_for('home')))
    response.delete_cookie(APPWRITE_COOKIE, path='/', secure=True, httponly=True, samesite='Strict')
    return response


@app.get('/health')
def health():
    return {'status': 'ok', 'appwrite_configured': appwrite.configured}


@app.errorhandler(413)
def too_large(_):
    flash('حجم فایل بیش از حد مجاز است.', 'error')
    return redirect(request.referrer or url_for('home'))


if __name__ == '__main__':
    app.run(debug=os.getenv('FLASK_DEBUG') == '1')
