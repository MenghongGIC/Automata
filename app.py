"""
app.py — Entry point for the Robot Automata Simulator

Usage:
    python3 app.py
    # or, if the above fails with "CustomTkinter not found":
    python3 -m pip install customtkinter
    python3 app.py
"""

import sys


def main() -> None:
    try:
        import customtkinter  # noqa: F40source venv/bin/activate1
    except ImportError as e:
        print(
            f"CustomTkinter not found ({e}).\n"
            f"\nInstall it for THIS Python interpreter:\n"
            f"  {sys.executable} -m pip install customtkinter\n"
        )
        sys.exit(1)

    from gui import App

    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()