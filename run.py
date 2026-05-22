#!/usr/bin/env python3
"""NameY launcher.

Run this file to start NameY:

    python run.py

It makes sure the required packages are installed and then opens the app.
"""

import os
import sys


def _ensure_on_path() -> None:
    """Make sure this folder is importable no matter where run.py is called from."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)


def _check_dependencies() -> None:
    """Verify the required packages are available; give a clear hint if not."""
    # (import name, pip name) - some packages import under a different name.
    required = [
        ("PySide6", "PySide6"),
        ("pypdf", "pypdf"),
        ("fitz", "PyMuPDF"),
        ("rapidocr_onnxruntime", "rapidocr-onnxruntime"),
    ]
    missing = []
    for import_name, pip_name in required:
        try:
            __import__(import_name)
        except ImportError:
            missing.append(pip_name)

    if missing:
        names = " and ".join(missing)
        print("NameY is missing required package(s): " + names)
        print()
        print("Install everything it needs with:")
        print()
        print("    pip install -r requirements.txt")
        print()
        print("or directly:")
        print()
        print("    pip install " + " ".join(missing))
        sys.exit(1)


def main() -> int:
    _ensure_on_path()
    _check_dependencies()
    from app import main as app_main
    return app_main()


if __name__ == "__main__":
    raise SystemExit(main())
