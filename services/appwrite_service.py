import logging
import os
import smtplib
from email.message import EmailMessage
from appwrite.client import Client
from appwrite.id import ID
from appwrite.services.account import Account
from appwrite.services.users import Users
from appwrite.services.tables_db import TablesDB
from appwrite.exception import AppwriteException

logger = logging.getLogger(__name__)


def _normal_key(value):
    return ''.join(ch for ch in str(value).casefold() if ch.isalnum())


def _field(value, name, default=None):
    """Read fields from dicts and Appwrite Pydantic models, including aliases."""
    if value is None:
        return default
    wanted = _normal_key(name)
    if isinstance(value, dict):
        if name in value:
            return value[name]
        for key, item in value.items():
            if _normal_key(key) == wanted:
                return item
        return default
    for candidate in (name, wanted):
        try:
            result = getattr(value, candidate)
            if result is not None:
                return result
        except (AttributeError, TypeError):
            pass
    if hasattr(value, 'model_dump'):
        try:
            return _field(value.model_dump(by_alias=True), name, default)
        except Exception:
            pass
    if hasattr(value, 'to_dict'):
        try:
            return _field(value.to_dict(), name, default)
        except Exception:
            pass
    return default


def _as_dict(value):
    """Flatten Appwrite row data while preserving system metadata."""
    if value is None:
        return {}
    if isinstance(value, dict):
        result = dict(value)
    elif hasattr(value, 'model_dump'):
        result = value.model_dump(by_alias=True)
    elif hasattr(value, 'to_dict'):
        result = value.to_dict()
    else:
        result = {}
    nested = result.pop('data', None) if isinstance(result, dict) else None
    if isinstance(nested, dict):
        result.update(nested)
    elif nested is not None:
        try:
            result.update(nested.model_dump(by_alias=True))
        except Exception:
            pass
    if not any(key in result for key in ('title', 'summary', 'description', 'owner_id', 'idea_id')):
        row_data = getattr(value, 'data', None)
        if isinstance(row_data, dict):
            result.update(row_data)
    return result


class AppwriteService:
    def __init__(self):
        self.endpoint = os.getenv('APPWRITE_ENDPOINT', '')
        self.project = os.getenv('APPWRITE_PROJECT_ID', '')
        self.key = os.getenv('APPWRITE_API_KEY', '')
        self.db = os.getenv('APPWRITE_DATABASE_ID', 'besaaz')
        self.ideas_table = os.getenv('APPWRITE_IDEAS_TABLE_ID', 'ideas')
        self.requests_table = os.getenv('APPWRITE_REQUESTS_TABLE_ID', 'collaboration_requests')
        self.configured = bool(self.endpoint and self.project and self.key)
        self.client = Client().set_endpoint(self.endpoint).set_project(self.project).set_key(self.key) if self.configured else None
        self.tables = TablesDB(self.client) if self.client else None

    def _session_account(self, secret):
        client = Client().set_endpoint(self.endpoint).set_project(self.project).set_session(secret)
        return Account(client)

    def register(self, name, email, password):
        """Create the account and immediately establish a session for it."""
        if not self.client:
            logger.error("Appwrite registration unavailable: missing server configuration")
            return None
        try:
            created_user = Users(self.client).create(
                user_id=ID.unique(),
                email=email,
                password=password,
                name=name
            )
            # Create the session directly here. Avoid a second Users.get() request:
            # the created user object already contains the public profile fields.
            created_session = Account(self.client).create_email_password_session(email, password)
            user_id = _field(created_session, 'user_id') or _field(created_session, 'userId')
            secret = _field(created_session, 'secret')
            return {
                'id': _field(created_user, 'id') or _field(created_user, '$id') or user_id,
                'name': _field(created_user, 'name', '') or name,
                'email': _field(created_user, 'email', '') or email,
                'session_secret': secret
            }
        except AppwriteException as exc:
            # If a previous attempt created the account but failed before the
            # browser received its session cookie, allow retrying signup to log in
            # with the same credentials. Appwrite still verifies the password.
            if getattr(exc, "type", None) == "user_already_exists":
                logger.info("Registration retry for existing account; attempting credential login")
                return self.login(email, password)
            logger.error("Appwrite registration failed: code=%s type=%s message=%s",
                         getattr(exc, "code", None), getattr(exc, "type", None), str(exc))
            return None
        except Exception:
            logger.exception("Unexpected registration failure")
            return None

    def login(self, email, password):
        if not self.client:
            logger.error("Appwrite login unavailable: missing server configuration")
            return None
        try:
            auth_session = Account(self.client).create_email_password_session(email, password)
            secret = _field(auth_session, 'secret')
            if not secret:
                logger.error("Appwrite created a session but did not return its secret")
                return None

            # Authenticate a separate client with the returned session, then ask
            # Account.get() for the profile. This avoids brittle userId field parsing.
            user = self._session_account(secret).get()
            return {
                'id': _field(user, 'id') or _field(user, '$id') or '',
                'name': _field(user, 'name', '') or '',
                'email': _field(user, 'email', '') or email,
                'session_secret': secret
            }
        except AppwriteException as exc:
            logger.error("Appwrite login failed: code=%s type=%s message=%s",
                         getattr(exc, "code", None), getattr(exc, "type", None), str(exc))
            return None
        except Exception:
            logger.exception("Unexpected login failure")
            return None

    def logout(self, secret):
        if not secret:
            return
        try:
            self._session_account(secret).delete_session('current')
        except AppwriteException:
            pass

    def list_ideas(self, limit=20, search='', category=''):
        if not self.tables:
            return []
        try:
            from appwrite.query import Query
            queries = [Query.order_desc('$createdAt'), Query.limit(limit)]
            if category:
                queries.append(Query.equal('category', category))
            result = self.tables.list_rows(self.db, self.ideas_table, queries)
            rows = _field(result, 'rows', []) or []
            rows = [_as_dict(row) for row in rows]
            if search:
                term = search.casefold()
                rows = [x for x in rows if term in (str(x.get('title', '')) + ' ' + str(x.get('summary', ''))).casefold()]
            return rows
        except AppwriteException as exc:
            logger.error("Appwrite list ideas failed: %s", str(exc))
            return []

    def get_idea(self, idea_id):
        if not self.tables:
            return None
        try:
            row = _as_dict(self.tables.get_row(self.db, self.ideas_table, idea_id))
            return row or None
        except AppwriteException as exc:
            logger.error("Appwrite get idea failed: %s", str(exc))
            return None

    def create_idea(self, data, user):
        if not self.tables:
            return None
        try:
            row = self.tables.create_row(self.db, self.ideas_table, ID.unique(), {
                **data, 'owner_id': user['id'], 'owner_name': user.get('name', ''), 'status': 'approved'
            })
            return _as_dict(row)
        except AppwriteException as exc:
            logger.error("Appwrite create idea failed: %s", str(exc))
            return None

    def create_request(self, idea_id, message, user):
        if not self.tables:
            return None
        try:
            idea = self.get_idea(idea_id)
            if not idea:
                logger.warning("Collaboration request rejected: idea not found")
                return None
            row = self.tables.create_row(self.db, self.requests_table, ID.unique(), {
                'idea_id': idea_id,
                'user_id': user['id'],
                'user_name': user.get('name', ''),
                'message': message,
                'status': 'pending'
            })
            request_data = _as_dict(row)

            # Resolve the idea owner's email from Appwrite Auth; no extra table column is needed.
            owner_id = idea.get('owner_id')
            owner = Users(self.client).get(owner_id) if owner_id else None
            owner_email = _field(owner, 'email', '') if owner else ''
            email_sent = False
            if owner_email:
                email_sent = self._send_collaboration_email(
                    owner_email=owner_email,
                    idea_title=idea.get('title', 'ایده شما'),
                    requester_name=user.get('name', 'کاربر بساز'),
                    requester_email=user.get('email', ''),
                    message=message
                )
            else:
                logger.warning("Collaboration request saved but owner email could not be resolved")
            request_data['email_sent'] = email_sent
            return request_data
        except AppwriteException as exc:
            logger.error("Appwrite create request failed: %s", str(exc))
            return None
        except Exception:
            logger.exception("Unexpected collaboration request failure")
            return None

    def _send_collaboration_email(self, owner_email, idea_title, requester_name, requester_email, message):
        host = os.getenv('SMTP_HOST', '')
        username = os.getenv('SMTP_USER', '')
        password = os.getenv('SMTP_PASSWORD', '')
        sender = os.getenv('SMTP_FROM', username)
        if not all((host, username, password, sender)):
            logger.warning("Collaboration request saved; SMTP settings are not configured")
            return False
        email = EmailMessage()
        email['Subject'] = f'درخواست همکاری جدید برای ایده «{idea_title}»'
        email['From'] = sender
        email['To'] = owner_email
        email.set_content(
            f"سلام،\n\n{requester_name} با ایمیل {requester_email} برای ایده «{idea_title}» درخواست همکاری فرستاده است.\n\nپیام درخواست:\n{message}\n\n— تیم بساز"
        )
        try:
            port = int(os.getenv('SMTP_PORT', '587'))
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.starttls()
                server.login(username, password)
                server.send_message(email)
            return True
        except Exception:
            logger.exception("Failed to send collaboration notification email")
            return False
, ''), wanted):
        try:
            result = getattr(value, candidate)
            if result is not None:
                return result
        except (AttributeError, TypeError):
            pass
    if hasattr(value, 'model_dump'):
        try:
            return _field(value.model_dump(by_alias=True), name, default)
        except Exception:
            pass
    if hasattr(value, 'to_dict'):
        try:
            return _field(value.to_dict(), name, default)
        except Exception:
            pass
    return default


def _as_dict(value):
    """Flatten Appwrite row data while preserving system metadata such as $id."""
    if value is None:
        return {}
    if isinstance(value, dict):
        result = dict(value)
    elif hasattr(value, 'model_dump'):
        result = value.model_dump(by_alias=True)
    elif hasattr(value, 'to_dict'):
        result = value.to_dict()
    else:
        result = {}
    nested = result.pop('data', None) if isinstance(result, dict) else None
    if isinstance(nested, dict):
        result.update(nested)
    elif nested is not None:
        try:
            result.update(nested.model_dump(by_alias=True))
        except Exception:
            pass
    if not any(key in result for key in ('title', 'summary', 'description', 'owner_id', 'idea_id')):
        row_data = getattr(value, 'data', None)
        if isinstance(row_data, dict):
            result.update(row_data)
    return result


class AppwriteService:
    def __init__(self):
        self.endpoint = os.getenv('APPWRITE_ENDPOINT', '')
        self.project = os.getenv('APPWRITE_PROJECT_ID', '')
        self.key = os.getenv('APPWRITE_API_KEY', '')
        self.db = os.getenv('APPWRITE_DATABASE_ID', 'besaaz')
        self.ideas_table = os.getenv('APPWRITE_IDEAS_TABLE_ID', 'ideas')
        self.requests_table = os.getenv('APPWRITE_REQUESTS_TABLE_ID', 'collaboration_requests')
        self.configured = bool(self.endpoint and self.project and self.key)
        self.client = Client().set_endpoint(self.endpoint).set_project(self.project).set_key(self.key) if self.configured else None
        self.tables = TablesDB(self.client) if self.client else None

    def _session_account(self, secret):
        client = Client().set_endpoint(self.endpoint).set_project(self.project).set_session(secret)
        return Account(client)

    def register(self, name, email, password):
        """Create the account and immediately establish a session for it."""
        if not self.client:
            logger.error("Appwrite registration unavailable: missing server configuration")
            return None
        try:
            created_user = Users(self.client).create(
                user_id=ID.unique(),
                email=email,
                password=password,
                name=name
            )
            # Create the session directly here. Avoid a second Users.get() request:
            # the created user object already contains the public profile fields.
            created_session = Account(self.client).create_email_password_session(email, password)
            user_id = _field(created_session, 'user_id') or _field(created_session, 'userId')
            secret = _field(created_session, 'secret')
            return {
                'id': _field(created_user, 'id') or _field(created_user, '$id') or user_id,
                'name': _field(created_user, 'name', '') or name,
                'email': _field(created_user, 'email', '') or email,
                'session_secret': secret
            }
        except AppwriteException as exc:
            logger.error("Appwrite registration failed: code=%s type=%s message=%s",
                         getattr(exc, "code", None), getattr(exc, "type", None), str(exc))
            return None
        except Exception:
            logger.exception("Unexpected registration failure")
            return None

    def login(self, email, password):
        if not self.client:
            logger.error("Appwrite login unavailable: missing server configuration")
            return None
        try:
            session = Account(self.client).create_email_password_session(email, password)
            user_id = _field(session, 'user_id') or _field(session, 'userId')
            secret = _field(session, 'secret')
            user = Users(self.client).get(user_id)
            return {
                'id': _field(user, 'id') or _field(user, '$id') or user_id,
                'name': _field(user, 'name', '') or '',
                'email': _field(user, 'email', '') or email,
                'session_secret': secret
            }
        except AppwriteException as exc:
            logger.error("Appwrite login failed: code=%s type=%s message=%s",
                         getattr(exc, "code", None), getattr(exc, "type", None), str(exc))
            return None
        except Exception:
            logger.exception("Unexpected login failure")
            return None

    def logout(self, secret):
        if not secret:
            return
        try:
            self._session_account(secret).delete_session('current')
        except AppwriteException:
            pass

    def list_ideas(self, limit=20, search='', category=''):
        if not self.tables:
            return []
        try:
            from appwrite.query import Query
            queries = [Query.equal('status', 'approved'), Query.order_desc('$createdAt'), Query.limit(limit)]
            if category:
                queries.append(Query.equal('category', category))
            result = self.tables.list_rows(self.db, self.ideas_table, queries)
            rows = _field(result, 'rows', []) or []
            rows = [_as_dict(row) for row in rows]
            if search:
                term = search.casefold()
                rows = [x for x in rows if term in (str(x.get('title', '')) + ' ' + str(x.get('summary', ''))).casefold()]
            return rows
        except AppwriteException as exc:
            logger.error("Appwrite list ideas failed: %s", str(exc))
            return []

    def get_idea(self, idea_id):
        if not self.tables:
            return None
        try:
            row = _as_dict(self.tables.get_row(self.db, self.ideas_table, idea_id))
            return row if row.get('status') == 'approved' else None
        except AppwriteException as exc:
            logger.error("Appwrite get idea failed: %s", str(exc))
            return None

    def create_idea(self, data, user):
        if not self.tables:
            return None
        try:
            row = self.tables.create_row(self.db, self.ideas_table, ID.unique(), {
                **data, 'owner_id': user['id'], 'owner_name': user.get('name', ''), 'status': 'approved'
            })
            return _as_dict(row)
        except AppwriteException as exc:
            logger.error("Appwrite create idea failed: %s", str(exc))
            return None

    def create_request(self, idea_id, message, user):
        if not self.tables:
            return None
        try:
            idea = self.get_idea(idea_id)
            if not idea:
                logger.warning("Collaboration request rejected: idea not found")
                return None
            row = self.tables.create_row(self.db, self.requests_table, ID.unique(), {
                'idea_id': idea_id,
                'user_id': user['id'],
                'user_name': user.get('name', ''),
                'message': message,
                'status': 'pending'
            })
            request_data = _as_dict(row)

            # Resolve the idea owner's email from Appwrite Auth; no extra table column is needed.
            owner_id = idea.get('owner_id')
            owner = Users(self.client).get(owner_id) if owner_id else None
            owner_email = _field(owner, 'email', '') if owner else ''
            email_sent = False
            if owner_email:
                email_sent = self._send_collaboration_email(
                    owner_email=owner_email,
                    idea_title=idea.get('title', 'ایده شما'),
                    requester_name=user.get('name', 'کاربر بساز'),
                    requester_email=user.get('email', ''),
                    message=message
                )
            else:
                logger.warning("Collaboration request saved but owner email could not be resolved")
            request_data['email_sent'] = email_sent
            return request_data
        except AppwriteException as exc:
            logger.error("Appwrite create request failed: %s", str(exc))
            return None
        except Exception:
            logger.exception("Unexpected collaboration request failure")
            return None

    def _send_collaboration_email(self, owner_email, idea_title, requester_name, requester_email, message):
        host = os.getenv('SMTP_HOST', '')
        username = os.getenv('SMTP_USER', '')
        password = os.getenv('SMTP_PASSWORD', '')
        sender = os.getenv('SMTP_FROM', username)
        if not all((host, username, password, sender)):
            logger.warning("Collaboration request saved; SMTP settings are not configured")
            return False
        email = EmailMessage()
        email['Subject'] = f'درخواست همکاری جدید برای ایده «{idea_title}»'
        email['From'] = sender
        email['To'] = owner_email
        email.set_content(
            f"سلام،\n\n{requester_name} با ایمیل {requester_email} برای ایده «{idea_title}» درخواست همکاری فرستاده است.\n\nپیام درخواست:\n{message}\n\n— تیم بساز"
        )
        try:
            port = int(os.getenv('SMTP_PORT', '587'))
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.starttls()
                server.login(username, password)
                server.send_message(email)
            return True
        except Exception:
            logger.exception("Failed to send collaboration notification email")
            return False
