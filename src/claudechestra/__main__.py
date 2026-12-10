"""``python -m claudechestra``: the same CLI as the ``claudechestra`` script."""

from claudechestra.cli import app

if __name__ == "__main__":
    app(prog_name="claudechestra")
