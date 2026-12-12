"""Exercise the normal CLI without touching a daily agent profile."""

import json
from pathlib import Path
import sys

import pytest


@pytest.fixture
def commands(monkeypatch, capsys, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import hermes_ppt

    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setenv("MEMOPPT_HOME", str(tmp_path / "user-a"))

    def run(*argv, code=0):
        monkeypatch.setattr(sys, "argv", ["memoppt", *map(str, argv)])
        with pytest.raises(SystemExit) as exc:
            hermes_ppt.main()
        out = capsys.readouterr()
        assert exc.value.code == code, out.out + out.err
        assert out.out, out.err
        result = json.loads(out.out)
        return result["metrics"] if code == 0 else result["problems"]

    return run
