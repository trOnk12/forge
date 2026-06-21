#!/usr/bin/env python3
"""Launcher — lets android-ai run from any directory."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent / "tools" / "android_ai"))
sys.path.insert(0, str(Path(__file__).parent / "src"))
from android_ai import app
app()
