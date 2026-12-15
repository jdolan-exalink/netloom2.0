"""Prepares a throwaway NetLoom for the provider's acceptance tests: migrations, the default
admin and server config, and a personal API token printed on stdout.

Run from backend/ with NETLOOM_DB_PATH pointing at an empty database (never a real one).
"""
from app.database import SessionLocal
from app.models.user import User
from app.services import api_token_service
from app.services.auth_service import create_admin_user, create_server_config, create_vpn_server_peer

db = SessionLocal()
create_admin_user(db)
create_server_config(db)
create_vpn_server_peer(db)
admin = db.query(User).filter(User.username == "admin").one()
admin.must_change_password = False  # throwaway server: nobody logs in to the dashboard
admin.onboarding_completed = True
db.commit()
_, raw = api_token_service.create_token(db, admin.id, "terraform-acc", None)
db.close()
print(raw)
