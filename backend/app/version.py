"""
NetLoom Version
===============
Single source of truth for application versioning.
Update VERSION when releasing new versions.
"""

VERSION = "2.1.0"
VERSION_NAME = "NetLoom 2.1 — multi-red, organizaciones, NAT traversal y alta disponibilidad"
BUILD_DATE = "2026-12-14"

# Product versioning: server and clients share MAJOR.MINOR (a 2.1.x client goes with a
# 2.1.x server); the patch number is free in each repo. Clients older than this are told
# to update by GET /api/v1/client/settings. Override with NETLOOM_MIN_CLIENT_VERSION.
MIN_CLIENT_VERSION = "2.0.0"
