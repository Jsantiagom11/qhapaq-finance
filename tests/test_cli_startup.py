import subprocess
import sys


def test_root_help_defers_command_dependencies() -> None:
    program = """
import sys
from qhapaq_finance.cli import main

try:
    main(["--help"])
except SystemExit as exc:
    assert exc.code == 0
else:
    raise AssertionError("expected argparse to exit")

assert "pandas" not in sys.modules
assert "matplotlib" not in sys.modules
assert "qhapaq_finance.analysis" not in sys.modules
assert "qhapaq_finance.diamond.cli" not in sys.modules
"""
    result = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "Run the documented Qhapaq Finance baseline" in result.stdout
