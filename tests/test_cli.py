import pytest
import yaml

from gcstorage.cli import build_parser, main
from tests.helpers import REPO_ROOT


def test_help_documents_every_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--help"])
    text = capsys.readouterr().out
    for command in ("smoke", "download", "curtailment", "reconcile", "last-day"):
        assert command in text


def test_smoke_runs_end_to_end_on_sample(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = yaml.safe_load((REPO_ROOT / "configs" / "smoke.yaml").read_text())
    config["output_dir"] = str(tmp_path / "out")
    config["data"]["cache_dir"] = str(REPO_ROOT / "data" / "sample")
    path = tmp_path / "smoke.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    figure = tmp_path / "fig.png"
    assert main(["smoke", "--config", str(path), "--figure", str(figure)]) == 0
    assert (tmp_path / "out" / "curtailment_annual.csv").is_file()
    assert (tmp_path / "out" / "run.json").is_file()
    assert (tmp_path / "out" / "headline.csv").is_file()
    assert figure.is_file()


def test_missing_cache_exits_with_message(tmp_path, caplog: pytest.LogCaptureFixture) -> None:
    config = yaml.safe_load((REPO_ROOT / "configs" / "smoke.yaml").read_text())
    config["output_dir"] = str(tmp_path / "out")
    config["data"]["cache_dir"] = str(tmp_path / "empty")
    path = tmp_path / "smoke.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert main(["smoke", "--config", str(path)]) == 1
    assert "gcstorage download" in caplog.text
