import logging
import os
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

    def register(self, name, email, password, contact_platform, contact_value):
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
            user_id = _field(created_user, 'id') or _field(created_user, '$id')
            Users(self.client).update_prefs(user_id, {'contact_platform': contact_platform, 'contact_value': contact_value})
            created_session = Account(self.client).create_email_password_session(email, password)
            user_id = _field(created_session, 'user_id') or _field(created_session, 'userId')
            secret = _field(created_session, 'secret')
            return {
                'id': _field(created_user, 'id') or _field(created_user, '$id') or user_id,
                'name': _field(created_user, 'name', '') or name,
                'email': _field(created_user, 'email', '') or email,
                'contact_platform': contact_platform,
                'contact_value': contact_value,
                'session_secret': secret
            }
        except AppwriteException as exc:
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
            user = self._session_account(secret).get()
            return {
                'id': _field(user, 'id') or _field(user, '$id') or '',
                'name': _field(user, 'name', '') or '',
                'email': _field(user, 'email', '') or email,
                'contact_platform': (_field(user, 'prefs', {}) or {}).get('contact_platform', ''),
                'contact_value': (_field(user, 'prefs', {}) or {}).get('contact_value', ''),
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

    def get_user_contact(self, user_id):
        if not self.client or not user_id:
            return {}
        try:
            user = Users(self.client).get(user_id)
            prefs = _field(user, 'prefs', {}) or {}
            return {
                'platform': prefs.get('contact_platform', ''),
                'value': prefs.get('contact_value', '')
            }
        except Exception:
            logger.exception("Could not retrieve idea owner's contact details")
            return {}
