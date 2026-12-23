import os
from appwrite.client import Client
from appwrite.id import ID
from appwrite.services.account import Account
from appwrite.services.users import Users
from appwrite.services.tables_db import TablesDB
from appwrite.exception import AppwriteException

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
        try:
            Account(self.client).create(ID.unique(), email, password, name)
            return self.login(email, password)
        except AppwriteException:
            return None

    def login(self, email, password):
        try:
            result = Account(self.client).create_email_password_session(email, password)
            user = Users(self.client).get(result['userId'])
            return {'id': user['$id'], 'name': user.get('name', ''), 'email': user.get('email', ''), 'session_secret': result['secret']}
        except AppwriteException:
            return None

    def logout(self, secret):
        if not secret: return
        try: self._session_account(secret).delete_session('current')
        except AppwriteException: pass

    def list_ideas(self, limit=20, search='', category=''):
        if not self.tables: return []
        try:
            from appwrite.query import Query
            queries = [Query.equal('status', 'approved'), Query.order_desc('$createdAt'), Query.limit(limit)]
            if category: queries.append(Query.equal('category', category))
            rows = self.tables.list_rows(self.db, self.ideas_table, queries).get('rows', [])
            if search:
                term = search.casefold()
                rows = [x for x in rows if term in (x.get('title','') + ' ' + x.get('summary','')).casefold()]
            return rows
        except AppwriteException:
            return []

    def get_idea(self, idea_id):
        if not self.tables: return None
        try:
            row = self.tables.get_row(self.db, self.ideas_table, idea_id)
            return row if row.get('status') == 'approved' else None
        except AppwriteException: return None

    def create_idea(self, data, user):
        if not self.tables: return None
        try:
            return self.tables.create_row(self.db, self.ideas_table, ID.unique(), {
                **data, 'owner_id': user['id'], 'owner_name': user.get('name',''), 'status': 'pending'
            })
        except AppwriteException: return None

    def create_request(self, idea_id, message, user):
        if not self.tables: return None
        try:
            return self.tables.create_row(self.db, self.requests_table, ID.unique(), {
                'idea_id': idea_id, 'user_id': user['id'], 'user_name': user.get('name',''), 'message': message, 'status': 'pending'
            })
        except AppwriteException: return None
