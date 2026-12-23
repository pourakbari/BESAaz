import logging
import os
from appwrite.client import Client
from appwrite.id import ID
from appwrite.services.account import Account
from appwrite.services.users import Users
from appwrite.services.tables_db import TablesDB
from appwrite.exception import AppwriteException

logger = logging.getLogger(__name__)


def _field(value, name, default=None):
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _as_dict(value):
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return {}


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
            row = self.tables.create_row(self.db, self.requests_table, ID.unique(), {
                'idea_id': idea_id, 'user_id': user['id'], 'user_name': user.get('name', ''),
                'message': message, 'status': 'pending'
            })
            return _as_dict(row)
        except AppwriteException as exc:
            logger.error("Appwrite create request failed: %s", str(exc))
            return None
