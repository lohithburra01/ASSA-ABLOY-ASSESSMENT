"""Tests always use the stand-in AI (no network, no cost), even if .env says AI_MODE=real.

Set before app.config loads; python-dotenv does not override a variable that is already set.
"""
import os

os.environ["AI_MODE"] = "stub"
