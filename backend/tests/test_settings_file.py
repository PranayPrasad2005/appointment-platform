"""The tests never read backend/.env: a developer's own settings cannot change a result."""
import os
import subprocess
import sys

from app.config import Settings
from conftest import ROOT

SHOW = "from app.config import settings; print(settings.silence_alarm_grace_minutes, settings.operator_email)"


def show(folder, env):
    """The settings of a program started in `folder`, as the tests start alembic and the servers."""
    result = subprocess.run([sys.executable, "-c", SHOW], cwd=folder, capture_output=True, text=True, timeout=60,
                            env={**env, "PYTHONPATH": str(ROOT / "backend")})
    assert result.returncode == 0, result.stderr
    return result.stdout.split()


def test_a_personal_env_file_changes_nothing_in_the_tests(tmp_path):
    (tmp_path / ".env").write_text("SILENCE_ALARM_GRACE_MINUTES=0\nOPERATOR_EMAIL=me@example.com\n", encoding="utf-8")
    ours = {k: v for k, v in os.environ.items() if k not in ("SILENCE_ALARM_GRACE_MINUTES", "OPERATOR_EMAIL")}
    assert show(tmp_path, ours) == ["20", "operator@localhost"]
    # Outside the tests the same file is read, so the line above proves something.
    normal = {k: v for k, v in ours.items() if k != "SETTINGS_FILE"}
    assert show(tmp_path, normal) == ["0", "me@example.com"]


def test_this_process_has_no_settings_file():
    assert Settings.model_config["env_file"] is None
