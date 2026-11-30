"""Unit and template tests never need production credentials or a live database."""
import os

os.environ.setdefault('DATABASE_URL', 'postgresql://test:test@localhost/test')
os.environ.setdefault('JWT_SECRET_KEY', 'local-test-only')
