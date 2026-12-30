from pathlib import Path

from data_tools import init_env

TEMPLATE = "# Comment\nSPUR_OLD=1\nSPUR_X_PASSWORD=\nSPUR_NEW_KEY=\n"


def test_missing_settings_are_added_and_old_values_stay(tmp_path: Path) -> None:
    (tmp_path / ".env.example").write_text(TEMPLATE)
    (tmp_path / ".env").write_text("SPUR_OLD=mine\nSPUR_X_PASSWORD=secret")
    init_env.main(tmp_path)
    init_env.main(tmp_path)
    assert (tmp_path / ".env").read_text() == (
        "SPUR_OLD=mine\nSPUR_X_PASSWORD=secret\nSPUR_NEW_KEY=\n"
    )


def test_a_new_file_gets_random_passwords(tmp_path: Path) -> None:
    (tmp_path / ".env.example").write_text(TEMPLATE)
    init_env.main(tmp_path)
    text = (tmp_path / ".env").read_text()
    assert "SPUR_X_PASSWORD=\n" not in text and "SPUR_NEW_KEY=\n" in text
