"""`alembic upgrade head` says what it does; Alembic called from a program leaves its logging alone.

--sql (offline) writes SQL instead of running it, so no database is needed."""
import subprocess
import sys

from conftest import ROOT


def run(*args):
    result = subprocess.run([sys.executable, *args], cwd=ROOT / "backend", capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result


def test_the_command_prints_each_migration_it_runs():
    result = run("-m", "alembic", "upgrade", "0002", "--sql")
    steps = [line for line in result.stderr.splitlines() if "Running upgrade" in line]
    assert len(steps) == 2 and " -> 0001" in steps[0] and "0001 -> 0002" in steps[1]
    assert "Running upgrade" not in "".join(line for line in result.stdout.splitlines() if not line.startswith("--"))


def test_a_program_that_calls_alembic_keeps_its_own_logging():
    result = run("-c", """if True:
        import io, logging
        from alembic import command
        from alembic.config import Config
        mine = logging.getLogger("app.example")
        def state():
            return [(x.level, x.disabled, list(x.handlers)) for x in (logging.getLogger(), mine, logging.getLogger("alembic"))]
        before = state()
        command.upgrade(Config("alembic.ini", output_buffer=io.StringIO()), "0001", sql=True)
        assert state() == before, state()
    """)
    assert result.stderr == ""
